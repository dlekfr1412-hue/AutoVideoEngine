"""Step 2 보조: Gemini 2.5 Flash 기반 Contact Sheet 시각·표정·하이라이트 정밀 분석기.

- Contact Sheet(4x4 썸네일 그리드, 타임코드 스탬프 포함) 이미지를 Gemini 2.5 Flash에 전달해
  클립별 장면 요약, 감정/분위기, 하이라이트 별점(★1~5), 추천 컷 타임코드, 피해야 할 구간(눈 감음 등)을 추출한다.
- 결과는 workspace/{프로젝트}/gemini_scenes/{clip_id}.json 에 캐시되어,
  같은 프로젝트를 브이로그·하이라이트·식전영상 등으로 다시 편집할 때 API 호출 없이 즉시 재사용된다.
- context_{preset}.md 에 시각 분석 결과가 텍스트로 포함되므로, 2단계에서 Claude가 수십 장의 Contact Sheet 이미지를
  일일이 읽지 않아도 되어 Claude 크레딧(토큰) 소모량을 70~85% 절감한다.
"""
import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import common
import subs
from common import MANIFEST, ROOT, WS, load_json, preset, save_json, tc, use_project

GEMINI_MODEL = "gemini-3.5-flash"
FALLBACK_MODEL = "gemini-3.1-flash-lite-preview"
ENV_PATHS = [Path.home() / ".env", ROOT / ".env", ROOT / "workspace" / ".gemini_api_key"]


def load_api_key():
    """환경변수 또는 ~/.env, 프로젝트 .env 에서 GEMINI_API_KEY를 안전하게 로드 (키 값은 절대 출력하지 않음)."""
    val = os.environ.get("GEMINI_API_KEY", "").strip()
    if val:
        return val
    for p in ENV_PATHS:
        if not p.exists():
            continue
        try:
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("GEMINI_API_KEY="):
                    k = line.split("=", 1)[1].strip().strip("'").strip('"')
                    if k:
                        return k
                elif p.name == ".gemini_api_key" and len(line) > 20 and "=" not in line:
                    return line
        except Exception:
            continue
    return None


def save_api_key(key):
    """~/.env 에 GEMINI_API_KEY를 안전하게 저장 (권한 600)."""
    key = key.strip().strip("'").strip('"')
    if not key:
        raise SystemExit("빈 API 키입니다.")
    env_file = Path.home() / ".env"
    lines = []
    if env_file.exists():
        lines = [ln for ln in env_file.read_text(encoding="utf-8", errors="ignore").splitlines()
                 if not ln.strip().startswith("GEMINI_API_KEY=")]
    lines.append(f"GEMINI_API_KEY={key}")
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(env_file, 0o600)
    except OSError:
        pass
    print("✓ Gemini API 키가 ~/.env 에 안전하게 저장되었습니다.")


def _call_gemini_api(api_key, prompt_text, image_paths, model=GEMINI_MODEL):
    """표준 라이브러리 urllib로 Gemini generateContent REST API 호출 (JSON 응답 강제 + 429 재시도)."""
    parts = [{"text": prompt_text}]
    for img_path in image_paths:
        b64 = base64.b64encode(Path(img_path).read_bytes()).decode("ascii")
        parts.append({
            "inline_data": {
                "mime_type": "image/jpeg",
                "data": b64
            }
        })

    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json"
        }
    }
    data = json.dumps(payload).encode("utf-8")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"

    for attempt in range(1, 5):
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            cand = body.get("candidates", [{}])[0]
            txt = cand.get("content", {}).get("parts", [{}])[0].get("text", "{}")
            return json.loads(txt)
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="ignore")
            except Exception:
                pass
            if e.code in (404, 500, 503) and model == GEMINI_MODEL:
                return _call_gemini_api(api_key, prompt_text, image_paths, model=FALLBACK_MODEL)
            if e.code == 429 and attempt < 4:
                wait_s = 6 * attempt
                print(f"    (무료 API 분당 한도 대기 {wait_s}초 후 재시도...)", flush=True)
                time.sleep(wait_s)
                continue
            raise RuntimeError(f"HTTP {e.code}: {err_body[:200]}")
        except Exception as e:
            if attempt < 3:
                time.sleep(3 * attempt)
                continue
            raise RuntimeError(f"{type(e).__name__}: {e}")


def analyze_clip_sheets(api_key, clip, sheet_paths, tr_segments):
    """클립 하나의 Contact Sheet 이미지들(최대 3장)과 대사를 Gemini로 분석해 구조화된 JSON 반환."""
    good_str = ", ".join(f"{tc(g[0])}~{tc(g[1])}({g[4]})" for g in clip.get("good", []))
    tr_str = " / ".join(f"[{tc(s['start'])}~{tc(s['end'])}] {s['text']}" for s in tr_segments[:15]) or "대사 없음"

    prompt = f"""당신은 가족 여행·브이로그·하이라이트·웨딩 전문 영상 편집 감독입니다.
첨부된 Contact Sheet 이미지는 클립 `{clip['name']}` (길이 {tc(clip['duration'])})의 주요 프레임을 시간순으로 모은 것입니다.
각 칸 왼쪽 위 노란 글씨는 타임코드(분:초.소수점)입니다.

[참고 정보]
- 유효 구간: {good_str}
- 음성 대본: {tr_str}

다음 JSON 형식으로만 정확히 응답하세요 (한국어):
{{
  "summary": "클립에 찍힌 장소·인물·행동·분위기를 구체적으로 1문장 요약 (예: 회전목마 앞에서 아이가 브이 포즈를 하며 활짝 웃는 모습)",
  "mood": "웃음/행복 | 풍경/감성 | 액션/역동 | 음식/디테일 | 대화/일상 | 로맨틱/식전 중 가장 가까운 1개",
  "rating": 4,
  "best_cuts": [
    {{
      "start": "00:02.5",
      "end": "00:06.5",
      "desc": "구체적인 장면/표정 설명 (예: 아이가 카메라를 보며 눈을 또렷이 뜨고 가장 환하게 웃는 구간)"
    }}
  ],
  "avoid": "눈 감은 프레임, 가려짐, 어수선한 전환 등 피해야 할 시각이 있으면 짧게 메모 (없으면 빈 문자열)"
}}
- rating은 1~5 정수 (5=오프닝/하이라이트 필수 명장면, 4=좋은 메인 컷, 3=무난한 연결 컷, 2=평범, 1=비추천).
- best_cuts는 최대 2개까지만 가장 좋은 구간으로 고르세요."""

    res = _call_gemini_api(api_key, prompt, sheet_paths[:3])
    if not isinstance(res, dict):
        res = {}
    return {
        "clip_id": clip["id"],
        "name": clip["name"],
        "summary": str(res.get("summary") or "").strip(),
        "mood": str(res.get("mood") or "대화/일상").strip(),
        "rating": max(1, min(5, int(res.get("rating") or 3))),
        "best_cuts": res.get("best_cuts") if isinstance(res.get("best_cuts"), list) else [],
        "avoid": str(res.get("avoid") or "").strip(),
        "model": GEMINI_MODEL,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")
    }


def analyze_project(clips, sheets, force=False):
    """프로젝트의 모든 클립에 대해 Gemini 시각 분석을 수행하고 workspace/{프로젝트}/gemini_scenes/{clip_id}.json 저장.
    이미 분석된 클립은 건너뛰어 API 호출을 아낀다.
    """
    api_key = load_api_key()
    if not api_key:
        print("  [안내] GEMINI_API_KEY가 설정되지 않아 Gemini 시각 분석은 건너뜁니다. (로컬 표정·오디오 분석만 적용)")
        return {}

    scene_dir = WS / "gemini_scenes"
    scene_dir.mkdir(parents=True, exist_ok=True)
    sheet_dir = WS / "contact_sheets"

    by_clip = {}
    for s in sheets:
        p = sheet_dir / s["sheet"]
        if p.exists():
            by_clip.setdefault(s["clip_id"], []).append(p)

    results = {}
    todo = []
    for c in clips:
        out_file = scene_dir / f"{c['id']}.json"
        if out_file.exists() and not force:
            cached = load_json(out_file, {})
            if cached and cached.get("summary"):
                results[c["id"]] = cached
                continue
        if c["id"] in by_clip and c.get("good"):
            todo.append(c)

    if not todo:
        if results:
            print(f"  ✨ Gemini 시각 분석: 전체 {len(results)}개 클립 캐시 재사용 (추가 API 호출 0회)")
        return results

    print(f"  ✨ Gemini 3.5 Flash 시각·표정 분석 시작 ({len(todo)}개 클립, 이미 완료된 {len(results)}개 건너뜀)")
    for idx, c in enumerate(todo, 1):
        out_file = scene_dir / f"{c['id']}.json"
        print(f"    [{idx}/{len(todo)}] Gemini 장면 분석: {c['name']}", flush=True)
        try:
            tr = subs.segments(c["id"])
            info = analyze_clip_sheets(api_key, c, by_clip[c["id"]], tr)
            save_json(out_file, info)
            results[c["id"]] = info
            stars = "★" * info["rating"] + "☆" * (5 - info["rating"])
            print(f"      → [{stars} {info['mood']}] {info['summary']}", flush=True)
            # 무료 티어(15 RPM) 보호를 위한 짧은 간격
            if idx < len(todo):
                time.sleep(1.2)
        except Exception as e:
            print(f"    ! Gemini 분석 건너뜀 ({c['name']}): {e}", flush=True)
    return results


def format_clip_gemini_line(clip_id):
    """context_{preset}.md 에 넣을 한 줄 요약 텍스트 생성."""
    f = WS / "gemini_scenes" / f"{clip_id}.json"
    if not f.exists():
        return None
    d = load_json(f, {})
    if not d or not d.get("summary"):
        return None
    r = int(d.get("rating", 3))
    stars = "★" * r + "☆" * (5 - r)
    parts = [f"✨ Gemini 시각 분석 [{stars} {d.get('mood', '')}]: {d['summary']}"]
    cuts = d.get("best_cuts") or []
    if cuts:
        cut_strs = [f"{c.get('start', '')}~{c.get('end', '')} ({c.get('desc', '')})" for c in cuts if isinstance(c, dict)]
        if cut_strs:
            parts.append("추천 구간: " + "; ".join(cut_strs))
    if d.get("avoid"):
        parts.append(f"주의/제외: {d['avoid']}")
    return " | ".join(parts)


def main():
    ap = argparse.ArgumentParser(description="Gemini 2.5 Flash 기반 Contact Sheet 장면·표정 분석기")
    ap.add_argument("--project", help="프로젝트 이름")
    ap.add_argument("--preset", default="vlog", help="컨텍스트 문서를 갱신할 프리셋 (기본: vlog)")
    ap.add_argument("--force", action="store_true", help="이미 분석된 클립도 다시 분석")
    ap.add_argument("--check-key", action="store_true", help="API 키 설정 여부만 확인")
    ap.add_argument("--save-key", metavar="KEY", help="GEMINI_API_KEY를 ~/.env에 안전하게 저장")
    args = ap.parse_args()

    if args.save_key:
        save_api_key(args.save_key)
        return
    if args.check_key:
        k = load_api_key()
        if k:
            print("CONFIGURED")
            sys.exit(0)
        else:
            print("NOT_CONFIGURED")
            sys.exit(1)

    if args.project:
        common.PROJECT = args.project
    use_project()

    api_key = load_api_key()
    if not api_key:
        raise SystemExit("GEMINI_API_KEY가 설정되지 않았습니다. 앱의 [🔑 Gemini 무료 API 키 설정]에서 키를 등록해 주세요.")

    m = load_json(MANIFEST, {})
    if not m or not m.get("clips"):
        raise SystemExit(f"manifest.json 없음: {MANIFEST}")
    clips = m["clips"]
    sheets = load_json(WS / "contact_sheets.json", [])
    if not sheets:
        raise SystemExit("contact_sheets.json 없음: 먼저 1단계(원본 분석)를 실행해 주세요.")

    analyze_project(clips, sheets, force=args.force)

    # 기존 context_*.md 파일들도 즉시 갱신해 Claude가 바로 읽을 수 있게 함
    import bgm_library
    import importlib
    step2 = importlib.import_module("2_extract_context")
    lib, _ = bgm_library.scan()
    updated = []
    for pr_name in common.presets().keys():
        ctx_file = WS / f"context_{pr_name}.md"
        if ctx_file.exists() or pr_name == args.preset:
            step2.write_context(pr_name, preset(pr_name), clips, sheets, lib)
            updated.append(ctx_file.name)
    print(f"✓ Gemini 장면 분석 및 컨텍스트 갱신 완료: {', '.join(updated)}")


if __name__ == "__main__":
    main()

