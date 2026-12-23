"""Step 2 앱 내부 실행기: 외부 Terminal 창을 띄우지 않고 앱 내부에서 Claude Code 또는 Gemini로
1차 편집안(edl_{preset}.json) + Final Cut Pro 타임라인(.fcpxml) + 스토리보드(storyboard_{preset}_*.jpg)를
원클릭으로 일괄 생성한다.

지원 기능:
- --engine claude | gemini
- --continue-chat "답변 내용" : 직전 Claude 세션 문맥을 그대로 이어받아 답변/추가 지시 전달 (-c 옵션)
- --bgm "Hisaishi Joe 음악/02. Summer.mp3" : 사용자가 직접 고른 BGM 고정 적용
- --apply-bgm-only : 이미 만들어진 EDL에 BGM만 즉시 교체하고 파컷 파일(.fcpxml) 재생성
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import common  # noqa: E402
import gemini_vision  # noqa: E402
from common import MANIFEST, WS, load_json, preset, save_json, tc, use_project  # noqa: E402

PRESET_KO = {
    "vlog": "브이로그",
    "highlight": "하이라이트",
    "wedding": "웨딩본식",
    "pre_wedding": "식전영상",
}


def find_claude_bin():
    for candidate in [
        Path.home() / ".local" / "bin" / "claude",
        Path("/opt/homebrew/bin/claude"),
        Path("/usr/local/bin/claude"),
    ]:
        if candidate.exists():
            return str(candidate)
    return shutil.which("claude")


def build_prompt(project, preset_name, user_note="", chosen_bgm=""):
    ws = ROOT / "workspace" / project
    edl_rel = f"workspace/{project}/edl_{preset_name}.json"
    ctx_rel = f"workspace/{project}/context_{preset_name}.md"
    memo_file = ws / "스토리보드_수정메모.md"

    has_gemini = (ws / "gemini_scenes").exists() and any((ws / "gemini_scenes").glob("*.json"))
    gemini_hint = (
        f"({ctx_rel} 안에 이미 ✨ Gemini 시각·표정 분석 요약과 ★추천점수, 안정 구간 sweet_spot·★best_moment가 모두 들어 있으니 "
        f"크레딧 절약을 위해 contact_sheets/*.jpg 이미지들을 일일이 열지 말고 텍스트 정보만으로 빠르게 구성해 줘.)"
        if has_gemini
        else ""
    )

    bgm_hint = (
        f"\n\n[사용자 지정 BGM 필수 적용]\n반드시 edl JSON 최상단 \"bgm\" 필드를 \"{chosen_bgm}\" 로 지정해 줘."
        if chosen_bgm.strip()
        else ""
    )

    memo_hint = ""
    if memo_file.exists():
        memo_txt = memo_file.read_text(encoding="utf-8", errors="ignore").strip()
        if memo_txt:
            memo_hint = f"\n\n[사용자가 스토리보드에 남긴 수정 메모]\n{memo_txt}\n위 스토리보드 수정 메모도 반드시 반영해 줘."

    note_hint = f"\n\n[사용자 추가 요청사항]\n{user_note.strip()}" if user_note.strip() else ""

    return (
        f"취향_프로필.md 와 {ctx_rel} 를 읽고 프로젝트 '{project}'의 {preset_name} 1차 편집 구성안({edl_rel})을 바로 작성해 줘. "
        f"중간에 질문하며 멈추지 말고 끝까지 {edl_rel} 파일을 완성한 뒤, 고민되거나 나에게 물어보고 싶은 선택 사항이 있으면 마지막 요약 메시지에 적어 줘. "
        f"{gemini_hint}"
        f"\n규칙 요약: 오프닝 프리뷰 25~30초(박자 컷 0.75~1.5초), 본편 현장음 7~8초 / B-roll 4초 내외, 날짜가 바뀔 때만 페이드, "
        f"바람 심한 구간 피하기, 안정 구간(sweet_spot)과 좋은 순간(★best_moment) 안에서 in/out 잡기."
        f"{bgm_hint}{memo_hint}{note_hint}"
    )


def run_claude_streaming(project, preset_name, user_note="", chosen_bgm="", continue_reply=""):
    claude_bin = find_claude_bin()
    if not claude_bin:
        raise SystemExit("Claude CLI를 찾을 수 없습니다 (~/.local/bin/claude). Gemini 엔진으로 실행하거나 Claude Code를 확인하세요.")

    if continue_reply.strip():
        prompt = (
            f"프로젝트 '{project}' ({preset_name}) 편집에 대한 내 답변/추가 지시사항이야: {continue_reply.strip()}\n"
            f"이 내용을 반영해서 workspace/{project}/edl_{preset_name}.json 파일을 즉시 업데이트해 줘."
            + (f" (BGM은 '{chosen_bgm}' 고정)" if chosen_bgm.strip() else "")
        )
        print(f"▶ [1/3] Claude에게 답변 전달 및 이어서 편집 중: \"{continue_reply.strip()}\"", flush=True)
    else:
        prompt = build_prompt(project, preset_name, user_note, chosen_bgm)
        print(f"▶ [1/3] 앱 내부에서 Claude AI 편집 엔진 시작 (프로젝트: {project}, 프리셋: {preset_name})", flush=True)

    env = os.environ.copy()
    env["PATH"] = f"{Path.home() / '.local/bin'}:/opt/homebrew/bin:/usr/local/bin:" + env.get("PATH", "")

    cmd = [claude_bin]
    if continue_reply.strip():
        cmd.append("-c")
    cmd += [
        "-p",
        "--output-format", "stream-json",
        "--verbose",
        "--permission-mode", "auto",
        "--allowedTools", "Bash,Read,Write,Edit,Glob,Grep,Skill",
        prompt,
    ]

    proc = subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
    )

    t0 = time.time()
    last_assistant_messages = []
    for raw_line in proc.stdout:
        line = raw_line.strip()
        if not line:
            continue
        if not line.startswith("{"):
            print(f"  {line}", flush=True)
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue

        ev_type = ev.get("type", "")
        if ev_type == "assistant":
            msg = ev.get("message", {})
            for content in msg.get("content", []):
                ctype = content.get("type")
                if ctype == "text":
                    txt = content.get("text", "").strip()
                    if txt:
                        last_assistant_messages.append(txt)
                        for ln in txt.splitlines():
                            if ln.strip():
                                print(f"  💬 Claude: {ln.strip()}", flush=True)
                elif ctype == "tool_use":
                    tname = content.get("name", "")
                    tinput = content.get("input", {})
                    elapsed = int(time.time() - t0)
                    if tname == "Read":
                        fp = Path(str(tinput.get("file_path", ""))).name
                        print(f"  [{elapsed}초] 📖 파일 읽는 중: {fp}", flush=True)
                    elif tname in ("Write", "Edit"):
                        fp = Path(str(tinput.get("file_path", ""))).name
                        print(f"  [{elapsed}초] ✍️ 편집 파일 작성 중: {fp}", flush=True)
                    elif tname == "Bash":
                        desc = tinput.get("description") or str(tinput.get("command", ""))[:70]
                        print(f"  [{elapsed}초] ⚙️ 명령 실행 중: {desc}", flush=True)
                    elif tname == "Skill":
                        print(f"  [{elapsed}초] 🎯 편집 스킬 로드: {tinput.get('skill', '')}", flush=True)
                    else:
                        print(f"  [{elapsed}초] 🔧 작업 중 ({tname})...", flush=True)
        elif ev_type == "result":
            cost = ev.get("total_cost_usd")
            dur = ev.get("duration_ms", 0) / 1000.0
            cost_str = f", 예상 토큰 비용 ${cost:.3f}" if isinstance(cost, (int, float)) else ""
            print(f"  ✓ Claude 응답 완료 ({dur:.0f}초 소요{cost_str})", flush=True)

    ret = proc.wait()
    # 마지막 Claude 메시지를 파일로도 저장해 앱 UI에서 깔끔한 말풍선으로 보여줄 수 있게 함
    if last_assistant_messages:
        msg_file = ROOT / "workspace" / project / ".last_ai_message.txt"
        msg_file.write_text("\n\n".join(last_assistant_messages[-2:]), encoding="utf-8")
    if ret != 0:
        print(f"  ! Claude 종료 코드 {ret}", flush=True)


def sanitize_edl(edl_obj, project, preset_name, chosen_bgm=""):
    """AI가 생성한 EDL의 클립 ID, in/out 시간을 manifest.json 기준으로 안전하게 검증·보정."""
    ws = ROOT / "workspace" / project
    m = load_json(ws / "manifest.json", {})
    clips_by_id = {c["id"]: c for c in m.get("clips", [])}
    clips_by_name = {c["name"]: c for c in m.get("clips", [])}

    valid_clips = []
    for item in edl_obj.get("clips", []):
        if not isinstance(item, dict):
            continue
        cid = str(item.get("clip_id", "")).strip()
        c = clips_by_id.get(cid) or clips_by_name.get(cid)
        if not c:
            # 부분 일치 검색
            matches = [v for k, v in clips_by_id.items() if cid and (cid in k or k in cid)]
            c = matches[0] if matches else None
        if not c:
            continue
        dur = float(c.get("duration", 10.0))
        try:
            in_t = max(0.0, float(item.get("in", 0.0)))
            out_t = min(dur, float(item.get("out", min(dur, in_t + 4.0))))
        except (TypeError, ValueError):
            in_t, out_t = 0.0, min(dur, 4.0)
        if out_t - in_t < 0.7:
            out_t = min(dur, in_t + 3.5)
        if out_t - in_t < 0.5:
            continue
        cleaned = {
            "clip_id": c["id"],
            "in": round(in_t, 2),
            "out": round(out_t, 2),
            "rate": item.get("rate"),
            "volume_db": item.get("volume_db"),
            "reason": str(item.get("reason") or "AI 추천 컷"),
        }
        for opt_key in ("chapter", "bgm", "sfx", "title"):
            if item.get(opt_key):
                cleaned[opt_key] = item[opt_key]
        valid_clips.append(cleaned)

    edl_obj["preset"] = preset_name
    edl_obj["clips"] = valid_clips
    if chosen_bgm.strip():
        edl_obj["bgm"] = chosen_bgm.strip()
        edl_obj["bgm_reason"] = "사용자가 앱에서 직접 선택한 배경음악"
    return edl_obj


def run_gemini_edl_generator(project, preset_name, user_note="", chosen_bgm=""):
    """Claude 크레딧을 전혀 쓰지 않고 Gemini 3.5 Flash로 직접 edl_{preset}.json을 생성하는 초고속 모드."""
    api_key = gemini_vision.load_api_key()
    if not api_key:
        raise SystemExit("GEMINI_API_KEY가 등록되어 있지 않습니다. 먼저 1단계에서 Gemini 무료 API 키를 등록해 주세요.")

    ws = ROOT / "workspace" / project
    ctx_file = ws / f"context_{preset_name}.md"
    if not ctx_file.exists():
        subprocess.run([sys.executable, str(ROOT / "2_extract_context.py"), "--project", project, "--preset", preset_name, "--no-transcribe"], check=True)

    taste_txt = (ROOT / "취향_프로필.md").read_text(encoding="utf-8", errors="ignore")
    ctx_txt = ctx_file.read_text(encoding="utf-8", errors="ignore")
    memo_file = ws / "스토리보드_수정메모.md"
    memo_txt = memo_file.read_text(encoding="utf-8", errors="ignore").strip() if memo_file.exists() else ""

    p_cfg = preset(preset_name)

    print(f"▶ [1/3] Gemini ({gemini_vision.GEMINI_MODEL})로 '{project}' ({preset_name}) 1차 편집안 생성 중 (Claude 크레딧 0원)...", flush=True)

    bgm_instruction = (
        f'반드시 최상단 "bgm" 필드에 "{chosen_bgm}" 를 그대로 넣으세요.'
        if chosen_bgm.strip()
        else '최상단 "bgm" 필드는 컨텍스트의 BGM 라이브러리 표에 있는 실제 곡 경로(예: "Your Name OST/.../10. デート.flac") 중 가장 어울리는 곡을 고르세요.'
    )

    if preset_name == "vlog":
        duration_rule = """1. [브이로그 필수 규칙 - V-05, V-06, V-10]:
   - 억지로 5분이나 10분으로 줄이지 마세요! 하이라이트가 아닙니다.
   - 여행/나들이의 시작부터 끝까지 모든 장소와 활동, 대화 맥락이 끊기지 않도록 원본 18개 클립의 흐름을 빠짐없이 길게 살려 15~25분 내외(최대 30분)로 풍부하게 구성하세요.
   - 대화·현장음 컷은 말을 중간에 자르지 말고 맥락이 이어지게 충분히(6~18초) 잡고, B-roll/풍경은 3.5~6초로 구성하세요.
   - 모든 클립의 유효 구간과 주요 대화를 버리지 말고 시간 순서(V-07)대로 모두 담으세요."""
    elif preset_name == "highlight":
        duration_rule = """1. [하이라이트 필수 규칙 - H-01~H-06]:
   - 곡 하나 길이(2~4분 이내)에 맞춰 음악 박자에 맞게 1.5~3.5초 위주로 빠르고 경쾌하게 구성하세요.
   - 대화는 원칙적으로 넣지 않고 아기 웃음이나 환호 소리만 살짝 살리세요."""
    else:
        lo_dur, hi_dur = p_cfg.get("target_duration", [180, 600])
        duration_rule = f"1. 목표 총 길이: {lo_dur}~{hi_dur}초 내외로 장르에 맞게 구성하세요."

    prompt = f"""당신은 개인 맞춤형 영상 편집 엔진입니다. 아래 [취향_프로필.md]와 [편집 컨텍스트]를 꼼꼼히 읽고
`workspace/{project}/edl_{preset_name}.json` 에 저장할 JSON 객체만 출력하세요.

[핵심 편집 지침]
{duration_rule}
2. 각 클립의 '유효 구간' 및 '안정 구간(sweet_spot) ★best_moment' 안에서만 in/out 초(소수점 숫자)를 잡으세요 (제외 구간/바람 심함 구간 피하기).
3. {bgm_instruction}
4. 새 장소나 시간대가 시작되는 첫 컷에는 "chapter": "장소/상황 제목"을 넣으세요.
5. 클립마다 "reason"에 선정 이유와 화면/대사 내용을 구체적으로 한국어로 적으세요.
6. JSON 최상단에 "ai_comment": "이번 편집에서 중점을 둔 부분과 사용자에게 제안하고 싶은 점 2~3문장" 필드를 함께 넣어주세요.
{f'[스토리보드 수정 메모 반영 필수]: {memo_txt}' if memo_txt else ''}
{f'[사용자 추가 요청사항 반영 필수]: {user_note}' if user_note else ''}

[취향_프로필.md 핵심 규칙]
{taste_txt[:12000]}

[편집 컨텍스트 ({ctx_file.name})]
{ctx_txt[:85000]}
"""

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.25,
            "responseMimeType": "application/json",
        },
    }
    data = json.dumps(payload).encode("utf-8")

    edl_obj = None
    last_err = None
    for model_name in (gemini_vision.GEMINI_MODEL, gemini_vision.FALLBACK_MODEL):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            txt = body["candidates"][0]["content"]["parts"][0]["text"]
            edl_obj = json.loads(txt)
            break
        except Exception as e:
            last_err = e
            print(f"  ! {model_name} 호출 재시도 ({e})...", flush=True)

    if not isinstance(edl_obj, dict) or "clips" not in edl_obj:
        raise SystemExit(f"Gemini EDL 생성 실패: {last_err}")

    ai_comment = str(edl_obj.pop("ai_comment", "")).strip()
    if ai_comment:
        print(f"  💬 Gemini 편집 코멘트: {ai_comment}", flush=True)
        (ws / ".last_ai_message.txt").write_text(ai_comment, encoding="utf-8")

    edl_obj = sanitize_edl(edl_obj, project, preset_name, chosen_bgm)
    edl_path = ws / f"edl_{preset_name}.json"
    save_json(edl_path, edl_obj)
    total_dur = sum(c["out"] - c["in"] for c in edl_obj["clips"])
    print(f"  ✓ Gemini EDL 작성 완료: {len(edl_obj['clips'])}개 컷 (약 {tc(total_dur)}), BGM: {edl_obj.get('bgm', '자동 선곡')} → {edl_path.name}", flush=True)


def apply_chosen_bgm_to_edl(project, preset_name, chosen_bgm):
    ws = ROOT / "workspace" / project
    edl_path = ws / f"edl_{preset_name}.json"
    if not edl_path.exists():
        return
    edl_obj = load_json(edl_path, {})
    if not isinstance(edl_obj, dict):
        return
    if chosen_bgm.strip():
        edl_obj["bgm"] = chosen_bgm.strip()
        edl_obj["bgm_reason"] = "사용자가 앱에서 직접 선택한 배경음악"
    else:
        edl_obj.pop("bgm", None)
    save_json(edl_path, edl_obj)
    print(f"  🎵 배경음악 설정 반영됨: {chosen_bgm or 'AI 자동 선곡'}", flush=True)


def ensure_fcp_and_storyboard(project, preset_name, chosen_bgm=""):
    """edl_{preset}.json 이 준비되었으면 Final Cut Pro용 .fcpxml 과 스토리보드 이미지를 반드시 생성한다."""
    ws = ROOT / "workspace" / project
    edl_path = ws / f"edl_{preset_name}.json"
    if not edl_path.exists():
        raise SystemExit(f"EDL 파일({edl_path.name})이 생성되지 않았습니다.")

    if chosen_bgm.strip():
        apply_chosen_bgm_to_edl(project, preset_name, chosen_bgm)

    ko_badge = PRESET_KO.get(preset_name, preset_name)
    suffix = "" if preset_name == "vlog" else f"_{ko_badge}"
    fcp_dir = ws / "fcp"
    fcp_dir.mkdir(parents=True, exist_ok=True)
    fcp_out = fcp_dir / f"{project}{suffix}.fcpxml"
    fcp_proj_name = f"{project}_{ko_badge}"

    print(f"\n▶ [2/3] Final Cut Pro 타임라인 파일 생성 중 ({fcp_out.name})...", flush=True)
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "3_build_output.py"),
            "--project", project,
            "--preset", preset_name,
            "--no-preview",
            "--order-ok",
            "--fps-ok",
            "--fcp", str(fcp_out),
            "--fcp-name", fcp_proj_name,
        ],
        cwd=str(ROOT),
        check=True,
    )

    print(f"\n▶ [3/3] 스토리보드 이미지 생성 중 (storyboard_{preset_name}_*.jpg)...", flush=True)
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "make_storyboard.py"),
            "--project", project,
            "--preset", preset_name,
        ],
        cwd=str(ROOT),
        check=True,
    )
    print(f"\n🎉 모든 2단계 작업 완료! 이제 바로 [Final Cut Pro로 열기] 또는 [스토리보드 크게 보기]를 누르세요.", flush=True)


def prepare_antigravity_handoff(project, preset_name, user_note="", chosen_bgm="", continue_reply="", mode="edit"):
    """Claude Code 대신 Antigravity에서 바로 이어받아 편집·빌드·렌더링할 수 있도록 작업 지시서를 생성하고 클립보드에 복사."""
    ws = ROOT / "workspace" / project
    ws.mkdir(parents=True, exist_ok=True)
    ctx_file = ws / f"context_{preset_name}.md"
    edl_file = ws / f"edl_{preset_name}.json"
    memo_file = ws / "스토리보드_수정메모.md"
    memo_txt = memo_file.read_text(encoding="utf-8", errors="ignore").strip() if memo_file.exists() else ""

    if chosen_bgm.strip() and edl_file.exists():
        apply_chosen_bgm_to_edl(project, preset_name, chosen_bgm)
        ensure_fcp_and_storyboard(project, preset_name, chosen_bgm)

    ko_badge = PRESET_KO.get(preset_name, preset_name)
    has_edl = edl_file.exists()
    effective_note = (continue_reply or user_note).strip()

    task_md = f"""# 🚀 Antigravity 편집·렌더링 연동 작업 지시서

- **작업 시각**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
- **프로젝트**: `{project}`
- **프리셋(구도)**: `{preset_name}` ({ko_badge})
- **작업 종류**: `{mode}` ({'기존 EDL 수정/재편집' if has_edl else '신규 1차 편집 EDL 생성'})
- **지정 배경음악(BGM)**: `{chosen_bgm if chosen_bgm.strip() else 'AI 자동 선곡 (취향_프로필 및 컨텍스트 기준)'}`
- **사용자 요청 / 답변**: `{effective_note if effective_note else '(특별한 추가 메모 없음 — 취향_프로필.md 기준 최적 편집)'}`

## 📂 참고 및 입출력 파일 경로
1. **편집 취향 규칙**: `취향_프로필.md`
2. **장면·대사·Gemini 분석 컨텍스트**: `workspace/{project}/context_{preset_name}.md`
3. **스토리보드 수정 메모**: `workspace/{project}/스토리보드_수정메모.md`
   {f'> 메모 내용: {memo_txt}' if memo_txt else '> (등록된 스토리보드 수정 메모 없음)'}
4. **작성/수정할 EDL 파일**: `workspace/{project}/edl_{preset_name}.json`
5. **앱 화면에 표시할 AI 코멘트 파일**: `workspace/{project}/.last_ai_message.txt`

## ⚡ Antigravity 실행 순서 (순서대로 수행)
1. `취향_프로필.md`와 `workspace/{project}/context_{preset_name}.md`{f', 그리고 기존 `workspace/{project}/edl_{preset_name}.json`' if has_edl else ''}을 확인하세요.
2. 사용자 요청(`{effective_note or '기본 1차 편집'}`)과 배경음악(`{chosen_bgm or '자동 선곡'}`)을 반영하여 `workspace/{project}/edl_{preset_name}.json`을 작성/업데이트하세요.
3. 편집 의도나 질문·안내 사항을 2~3문장으로 `workspace/{project}/.last_ai_message.txt`에 저장하세요 (앱 화면에 즉시 표시됩니다).
4. 아래 명령어로 Final Cut Pro 타임라인(`.fcpxml`)과 스토리보드(`storyboard/*.jpg`)를 즉시 빌드하세요:
   ```zsh
   .venv/bin/python tools/run_claude_in_app.py --project "{project}" --preset {preset_name} --build-only
   ```
5. (선택) 미리보기 영상(리뷰본) 렌더링이 필요하면:
   ```zsh
   .venv/bin/python auto_edit.py --project "{project}" --preset {preset_name} --order-ok --fps-ok
   ```
6. (선택) 최종 완성본(마스터+공유용) 렌더링이 필요하면:
   ```zsh
   .venv/bin/python auto_edit.py --project "{project}" --preset {preset_name} --final --order-ok --fps-ok
   ```
"""
    task_path = ROOT / "workspace" / "ANTIGRAVITY_TASK.md"
    proj_task_path = ws / "antigravity_request.md"
    clip_path = ROOT / "workspace" / ".antigravity_clip.txt"
    task_path.write_text(task_md, encoding="utf-8")
    proj_task_path.write_text(task_md, encoding="utf-8")

    bgm_label = Path(chosen_bgm).name if chosen_bgm.strip() else "AI 자동 선곡"
    short_clip = f"workspace/ANTIGRAVITY_TASK.md 읽고 '{project}' ({ko_badge}, BGM: {bgm_label}) 편집·파컷파일·스토리보드 작업 바로 실행해줘."
    if effective_note:
        short_clip += f" 요청사항: {effective_note}"
    clip_path.write_text(short_clip, encoding="utf-8")
    try:
        env = {**os.environ, "LANG": "ko_KR.UTF-8", "LC_ALL": "ko_KR.UTF-8"}
        p = subprocess.Popen(["/usr/bin/pbcopy"], stdin=subprocess.PIPE, env=env)
        p.communicate(input=short_clip.encode("utf-8"))
    except Exception:
        pass

    msg = (
        f"🚀 Antigravity 연동 작업서(workspace/ANTIGRAVITY_TASK.md)가 준비되었고 클립보드에 명령어가 복사되었습니다!\n"
        f"👉 Antigravity 채팅창에 바로 붙여넣기(⌘V) 후 Enter를 누르시면 제가 즉시 이어받아 EDL·파컷 파일·스토리보드·렌더링을 처리합니다.\n"
        f"   (복사된 문구: \"{short_clip}\")"
    )
    print("\n" + msg, flush=True)
    (ws / ".last_ai_message.txt").write_text(msg, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="앱 내부 2단계 AI 편집 + FCPXML + 스토리보드 일괄 실행기")
    ap.add_argument("--project", required=True)
    ap.add_argument("--preset", required=True)
    ap.add_argument("--engine", choices=["claude", "gemini", "antigravity"], default="claude")
    ap.add_argument("--note", default="", help="사용자 추가 편집 메모")
    ap.add_argument("--bgm", default="", help="사용자가 직접 선택한 BGM 상대경로 (예: Hisaishi Joe 음악/02. Summer.mp3)")
    ap.add_argument("--continue-chat", default="", help="직전 AI 세션에 이어서 답변/추가 지시 전달")
    ap.add_argument("--apply-bgm-only", action="store_true", help="기존 EDL에 BGM만 변경 후 파컷/스토리보드 갱신")
    ap.add_argument("--build-only", action="store_true", help="AI 호출 없이 기존 edl_{preset}.json으로 파컷 XML + 스토리보드만 즉시 빌드")
    args = ap.parse_args()

    common.PROJECT = args.project
    use_project()

    ws = ROOT / "workspace" / args.project

    if args.apply_bgm_only or args.build_only:
        if args.bgm.strip():
            apply_chosen_bgm_to_edl(args.project, args.preset, args.bgm)
        ensure_fcp_and_storyboard(args.project, args.preset, args.bgm)
        return

    # 컨텍스트 파일이 아직 없으면 먼저 생성
    if not (ws / f"context_{args.preset}.md").exists():
        print(f"▶ 컨텍스트 준비 중 (context_{args.preset}.md)...", flush=True)
        subprocess.run(
            [sys.executable, str(ROOT / "2_extract_context.py"), "--project", args.project, "--preset", args.preset],
            cwd=str(ROOT),
            check=True,
        )

    if args.engine == "antigravity":
        prepare_antigravity_handoff(
            args.project,
            args.preset,
            user_note=args.note,
            chosen_bgm=args.bgm,
            continue_reply=args.continue_chat,
            mode="reply" if args.continue_chat.strip() else "edit",
        )
        return

    if args.continue_chat.strip():
        if args.engine == "gemini":
            run_gemini_edl_generator(args.project, args.preset, args.continue_chat, args.bgm)
        else:
            run_claude_streaming(args.project, args.preset, user_note="", chosen_bgm=args.bgm, continue_reply=args.continue_chat)
    elif args.engine == "gemini":
        run_gemini_edl_generator(args.project, args.preset, args.note, args.bgm)
    else:
        run_claude_streaming(args.project, args.preset, args.note, args.bgm)
        if not (ws / f"edl_{args.preset}.json").exists() and gemini_vision.load_api_key():
            print("  ! Claude가 EDL 파일을 남기지 않아 Gemini 엔진으로 자동 보완합니다...", flush=True)
            run_gemini_edl_generator(args.project, args.preset, args.note, args.bgm)

    ensure_fcp_and_storyboard(args.project, args.preset, args.bgm)


if __name__ == "__main__":
    main()
