"""Step 2. AI 편집용 경량 컨텍스트 추출.

모든 결과는 workspace/{프로젝트}/ 아래:
- mlx-whisper 대본 → transcripts/{clip_id}.json (파일마다 따로 실행, 시간 제한 → 한 번 재시도 → 그래도 안 되면 건너뜀)
- Step 1 썸네일 → 4x4 Contact Sheet (타임코드+파일명 스탬프) → contact_sheets/
- 오디오 피크(웃음/환호/박수) → audio_peaks/{clip_id}.json
- 위 내용을 한 문서로 요약 → context_{preset}.md (Claude가 읽고 edl_{preset}.json 작성), 분석보고.md
실패한 파일은 failures.json과 분석보고.md에 남는다. 다시 실행하면 끝난 파일은 건너뛰고 이어서 한다.
"""
import argparse
import collections
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import bgm_library
import color
import gemini_vision
import moments
import subs
import common
from common import (MANIFEST, WS, Stalled, ffmpeg_stream, media, load_json, preset, run_limited, save_failures, save_json, tc,
                    use_project)

WHISPER_MODEL = "mlx-community/whisper-large-v3-turbo"
SHEET_DIR = WS / "contact_sheets"
TR_DIR = WS / "transcripts"
PEAK_DIR = WS / "audio_peaks"
WIND_DIR = WS / "wind"
# 바람 소리(1초 창): 200Hz 아래 에너지 비율이 WIND_LOW 이상이고 음량이 WIND_DB 이상. shortcut: 귀로 보정 전 대략치
# (차량·손 떨림 소리도 잡힘). wind_samples로 들어 보고 조정
WIND_LOW, WIND_DB = 0.6, -35
PEAK_DB = 10      # 주변 10초 중앙값보다 이만큼(dB) 커지면 피크
PEAK_MIN = -35    # 절대 레벨(dBFS) 하한 — 조용한 클립의 미세한 소리 무시
FONT = ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", 15)
# Whisper 파일당 제한 시간(초) = max(이 값, 클립 길이). M3 실측은 길이의 약 0.4배라 3배쯤 여유.
# 오키나와 밤샘 때 9분 클립이 30분간 멈췄다가 다시 하니 111초에 끝남 → 넘으면 한 번 재시도
WHISPER_MIN_LIMIT = 600


def whisper_one(c, lang):
    """클립 하나 대본 (transcribe가 자식 프로세스로 실행: 멈추면 그 프로세스만 종료)."""
    import mlx_whisper  # 무거운 import는 필요할 때만
    t0 = time.time()
    r = mlx_whisper.transcribe(media(c), path_or_hf_repo=WHISPER_MODEL, language=lang,
                                   word_timestamps=True, condition_on_previous_text=False, verbose=None,
                                   initial_prompt=subs.whisper_prompt())  # 공통+프로젝트 glossary 고유명사 힌트
        # 무음/소음 구간 환각 제거: 낮은 신뢰도, 클립 밖 타임스탬프, 비정상적으로 느린 발화(글자/초 < 1)
    segs = []
    for s in r["segments"]:
        if not (s["text"].strip() and s["no_speech_prob"] < 0.6 and s["avg_logprob"] > -1.0
                and s["end"] <= c["duration"] + 0.5 and len(s["text"].strip()) >= s["end"] - s["start"]):
            continue
        ws = [[round(float(w["start"]), 2), round(float(w["end"]), 2), w["word"].strip()]
              for w in s.get("words", []) if w.get("word", "").strip()]
        st = round(max(float(s["start"]), ws[0][0] - 0.15), 2) if ws else round(s["start"], 2)
        en = round(min(float(s["end"]), ws[-1][1] + 0.05), 2) if ws else round(s["end"], 2)
        segs.append({"start": st, "end": max(en, round(st + 0.2, 2)), "text": s["text"].strip(),
                     "no_speech_prob": round(s["no_speech_prob"], 3), "avg_logprob": round(s["avg_logprob"], 3),
                     **({"words": ws} if ws else {})})
    out = TR_DIR / f"{c['id']}.json"
    tmp = out.with_suffix(".tmp")
    save_json(tmp, segs)
    tmp.rename(out)  # 중간에 끊겨도 반쪽 파일이 '끝난 파일'로 보이지 않게
    print(f"      끝 ({time.time() - t0:.0f}초, 문장 {len(segs)}개)", flush=True)


def transcribe(clips, lang):
    """대본이 없는 클립만(이어 하기). 파일마다 자식 프로세스 + 제한 시간, 실패하면 한 번 재시도 후 건너뜀."""
    TR_DIR.mkdir(exist_ok=True)
    todo = [c for c in clips if c["has_audio"] and c["duration"] >= 0.5 and not (TR_DIR / f"{c['id']}.json").exists()]
    if len(todo) < len(clips):
        print(f"  대본이 이미 있거나 오디오 없는 클립 {len(clips) - len(todo)}개 건너뜀")
    fails = []
    for i, c in enumerate(todo, 1):
        limit = max(WHISPER_MIN_LIMIT, int(c["duration"]))
        for attempt in (1, 2):
            print(f"  [{i}/{len(todo)}] 대본 {c['name']} ({tc(c['duration'])}) 시작 {time.strftime('%H:%M:%S')}"
                  + (" — 재시도" if attempt == 2 else ""), flush=True)
            err = run_limited([sys.executable, __file__, "--project", common.PROJECT, "--whisper-one", c["id"],
                               "--lang", lang], limit)
            if not err:
                break
            print(f"  ! 대본 {c['name']}: {err}", flush=True)
        else:
            fails.append((c["name"], f"{err} (재시도 후에도 실패)"))
    save_failures("대본", fails)


def audio_peaks(c):
    """RMS가 주변보다 순간적으로 커지는 구간 → [시작, 끝, 최대dB, 상승dB, 종류].
    16kHz 모노를 0.1초씩 스트리밍하며 저역 충격음(<250Hz 덜컹거림/문 닫는 소리)은 거르고
    사람 목소리 포먼트 대역(300~3500Hz)과 진폭 리듬으로 박수/환호/웃음소리를 정밀 구분한다.
    """
    from scipy.ndimage import median_filter
    win = 1600
    freqs = np.fft.rfftfreq(win, 1 / 16000)
    low_band = (freqs >= 20) & (freqs < 250)
    vocal_band = (freqs >= 300) & (freqs <= 3500)
    proc, watch = ffmpeg_stream(["-v", "error", "-i", media(c), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"])
    rms, flat, low_share, vocal_share = [], [], [], []
    while (buf := proc.stdout.read(win * 4)) and len(buf) == win * 4:
        watch.tick()
        x = np.frombuffer(buf, np.float32)
        rms.append(10 * np.log10(np.mean(x ** 2) + 1e-10))
        spec = np.abs(np.fft.rfft(x * np.hanning(win))) + 1e-9
        pwr = spec ** 2
        total_pwr = pwr[freqs >= 20].sum() + 1e-12
        flat.append(np.exp(np.mean(np.log(spec))) / np.mean(spec))  # 스펙트럼 평탄도: 박수(잡음성)↑, 목소리↓
        low_share.append(float(pwr[low_band].sum() / total_pwr))
        vocal_share.append(float(pwr[vocal_band].sum() / total_pwr))
    proc.wait()
    if watch.stalled:  # 빈 결과로 저장하면 '끝난 파일'이 돼 버리므로 실패로 올림 → 다음 실행 때 다시
        raise Stalled(f"{c['name']} 오디오 읽기가 5분간 멈춤")
    if not rms:
        return []
    rms = np.array(rms)
    flat = np.array(flat)
    low_share = np.array(low_share)
    vocal_share = np.array(vocal_share)
    rise = rms - np.maximum(median_filter(rms, size=101, mode="nearest"), -50)  # 완전 무음 바탕은 -50dB로 간주
    hot = np.flatnonzero((rise > PEAK_DB) & (rms > PEAK_MIN))
    runs = []
    for i in hot:  # 0.4초 이내 간격은 한 구간으로
        if runs and i - runs[-1][1] <= 4:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    out = []
    for a, b in runs:
        if b - a + 1 >= 3:  # 0.3초 이상
            sl = slice(a, b + 1)
            # 둔탁한 충격음·기계음·바람 터짐(저주파 비율 과다 & 목소리 대역 빈약)은 피크에서 제외
            if low_share[sl].mean() > 0.68 and vocal_share[sl].mean() < 0.22:
                continue
            if flat[sl].mean() > 0.3:
                kind = "박수/환호"
            else:
                # 웃음소리는 0.1초 단위 에너지 오르내림(하하하 리듬)이 크고 목소리 대역 비중이 높음
                env_mod = float(np.std(np.diff(rms[sl]))) if (b - a) >= 3 else 0.0
                kind = "웃음소리" if (env_mod >= 2.2 and vocal_share[sl].mean() >= 0.35) else "웃음/감탄"
            out.append([round(a / 10, 1), round((b + 1) / 10, 1), round(float(rms[sl].max()), 1),
                        round(float(rise[sl].max()), 1), kind])
    return out


def wind_profile(c):
    """1초마다 바람 정도(0~1, 200Hz 아래 에너지 비율. 음량이 WIND_DB보다 작으면 0) → 리스트. 16kHz 모노 스트리밍."""
    sr = 16000
    proc, watch = ffmpeg_stream(["-v", "error", "-i", media(c), "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"])
    freqs = np.fft.rfftfreq(sr, 1 / sr)
    low, band = (freqs >= 20) & (freqs < 200), freqs >= 20
    out = []
    while (buf := proc.stdout.read(sr * 4)) and len(buf) == sr * 4:
        watch.tick()
        x = np.frombuffer(buf, np.float32)
        spec = np.abs(np.fft.rfft(x * np.hanning(sr))) ** 2
        ratio = spec[low].sum() / (spec[band].sum() + 1e-12)
        out.append(round(float(ratio), 2) if 10 * np.log10(np.mean(x ** 2) + 1e-10) >= WIND_DB else 0.0)
    proc.wait()
    if watch.stalled:
        raise Stalled(f"{c['name']} 오디오 읽기가 5분간 멈춤")
    return out


def wind_share(wind, s, e):
    """[s, e)초 중 바람(WIND_LOW 이상) 비율."""
    w = wind[int(s):max(int(s) + 1, int(np.ceil(e - 0.05)))]
    return sum(v >= WIND_LOW for v in w) / len(w) if w else 0.0


def wind_label(share):
    return "" if share < 0.1 else "바람 약함" if share < 0.3 else "바람 중간" if share < 0.6 else "바람 심함"


def find_wind(clips):
    WIND_DIR.mkdir(exist_ok=True)
    fails = []
    for i, c in enumerate(clips, 1):
        out = WIND_DIR / f"{c['id']}.json"
        if c["has_audio"] and not out.exists():
            print(f"  [{i}/{len(clips)}] 바람 소리 {c['name']}", flush=True)
            try:
                save_json(out, wind_profile(c))
            except Exception as e:
                print(f"  ! 바람 소리 {c['name']}: {type(e).__name__}: {e} → 건너뜀", flush=True)
                fails.append((c["name"], f"{type(e).__name__}: {e}"))
    save_failures("바람 소리", fails)


def find_peaks(clips):
    PEAK_DIR.mkdir(exist_ok=True)
    fails = []
    for i, c in enumerate(clips, 1):
        out = PEAK_DIR / f"{c['id']}.json"
        if c["has_audio"] and not out.exists():
            print(f"  [{i}/{len(clips)}] 오디오 피크 {c['name']}", flush=True)
            try:
                save_json(out, audio_peaks(c))
            except Exception as e:  # 멈춤 포함: 그 파일만 건너뜀
                print(f"  ! 오디오 피크 {c['name']}: {type(e).__name__}: {e} → 건너뜀", flush=True)
                fails.append((c["name"], f"{type(e).__name__}: {e}"))
    save_failures("오디오 피크", fails)


def contact_sheets(clips, max_sheets):
    SHEET_DIR.mkdir(exist_ok=True)
    for old in SHEET_DIR.glob("*.jpg"):
        old.unlink()
    index, fails = [], []
    for n, c in enumerate(clips):
        try:
            index += clip_sheets(n, c, max_sheets)
        except Exception as e:
            print(f"  ! Contact Sheet {c['name']}: {type(e).__name__}: {e} → 건너뜀", flush=True)
            fails.append((c["name"], f"{type(e).__name__}: {e}"))
    save_failures("Contact Sheet", fails)
    return index


def clip_sheets(n, c, max_sheets):
    index = []
    thumbs = sorted((WS / "thumbs" / c["id"]).glob("*.jpg"))
    cells = [(int(p.stem) / 100, p) for p in thumbs]
    cells = [(t, p) for t, p in cells if any(s <= t < e for s, e, *_ in c["good"])]
    if len(cells) > 16 * max_sheets:  # 긴 클립은 간격을 넓혀 시트 수 제한
        cells = [cells[i] for i in np.linspace(0, len(cells) - 1, 16 * max_sheets).astype(int)]
    for k in range(0, len(cells), 16):
        chunk = cells[k:k + 16]
        cw, ch = Image.open(chunk[0][1]).size
        sheet = Image.new("RGB", (cw * 4, ch * -(-len(chunk) // 4)), "black")
        draw = ImageDraw.Draw(sheet)
        for j, (t, p) in enumerate(chunk):
            x, y = j % 4 * cw, j // 4 * ch
            sheet.paste(Image.open(p), (x, y))
            label = f"{tc(t)}\n{c['name']}"
            box = draw.multiline_textbbox((x + 4, y + 3), label, font=FONT)
            draw.rectangle(box, fill="black")
            draw.multiline_text((x + 4, y + 3), label, font=FONT, fill="yellow")
        name = f"{n:03d}_{c['id']}_{k // 16:02d}.jpg"
        sheet.save(SHEET_DIR / name, quality=70)
        index.append({"sheet": name, "clip_id": c["id"], "times": [round(t, 2) for t, _ in chunk]})
    return index


def write_context(name, p, clips, sheets, lib):
    L = [f"# 편집 컨텍스트: {name}", "", f"프리셋 규칙: {p['edit_guide']}",
         f"목표 길이 {p['target_duration'][0]}~{p['target_duration'][1]}초, 컷 {p['cut_len'][0]}~{p['cut_len'][1]}초",
         "", f"## edl 형식 (workspace/{common.PROJECT}/edl_{name}.json)", "```json",
         json.dumps({"preset": name, "bgm": "분위기/곡.mp3 (지정하면 항상 우선. 생략하면 빌드가 라이브러리에서 자동 선곡)",
                     "bgm_reason": "(선택) 직접 고른 이유 → cut_list.md 맨 위", "bgm_start": 0,
                     "clips": [{"clip_id": "...", "in": 12.3, "out": 16.0, "rate": None, "volume_db": None,
                                "reason": "선정 이유", "chapter": "(선택) 새 장소/시간대 첫 컷: 장소 타이틀 문구",
                                "bgm": "(선택, chapter 컷에서) 이 챕터부터 바꿀 곡",
                                "sfx": "(선택) transition|text_pop|highlight",
                                "title": "(선택) 하이라이트 중앙 타이포그래피",
                                "split": "(선택) [{clip_id, in}, ...] 1~2개 → 폴라로이드 분할 화면"}],
                     "titles": {"open": "시작 타이틀(줄바꿈은 \n)", "close": "끝 타이틀"}}, ensure_ascii=False, indent=1),
         "```", "in/out은 원본 초. rate/volume_db를 null로 두면 프리셋 기본값(슬로우모션/음소거 등) 적용.",
         "슬로우는 '슬로우 가능' 클립만(59.94p→0.4, 119.88p→0.4/0.2). '정배속만' 클립은 rate를 줘도 빌드가 1.0으로 고정하고, "
         "50p 파일 안의 중복 프레임(업컨버트) 장면도 정배속으로 바꾼다.",
         "titles는 생략하면 프리셋 기본 문구. 오디오 피크(웃음/박수)는 short/wedding에서 현장음을 살릴 컷 후보.",
         "빌드가 자동 처리: 챕터 첫 컷이 Wide B-roll이 아니면 근처 Wide 설정 샷 삽입, 같은 클립 점프컷은 컷어웨이(lane 2)"
         " 또는 1.15배 펀치인, 이웃 B-roll 이동/시선 방향 충돌은 자리 바꿈(180도), J/L컷.",
         "편집 문법: 이동 방향(pan_left↔pan_right)·시선(looking_left↔looking_right)이 반대인 컷을 바로 붙이지 말 것. "
         "챕터당 한 곡(2~4분), 곡은 챕터 경계에서만 바꿈.",
         "바람 소리: 유효 구간·대본 줄 끝의 '바람 약함/중간/심함'은 그 구간 중 바람(저역 잡음)이 섞인 비율(10% 미만은 표시 없음). "
         "같은 내용이면 바람이 덜한 구간·클립을 고르고, 현장음을 살리는 대화 컷은 '바람 심함'을 피할 것.", "",
         "## BGM 라이브러리 (bgm/library.json)", "",
         "선곡 규칙: 사용자 지정 곡 우선 / vlog는 chill·emotional·funny, highlight upbeat는 upbeat, cinematic·wedding·"
         "pre_wedding은 emotional 중심 / 대화가 많으면 보컬 없는 곡 우선 / pre_wedding·fit_to_bgm은 목표 길이에 맞는 곡 / "
         "최근 다른 영상에 쓴 곡은 피함(bgm/usage.json). epic(웅장)은 자동 선곡하지 않음 — 사용자가 지정할 때만. "
         "보컬은 음원 분리(Demucs) 결과, '모름'은 분리로도 애매한 곡.", "",
         "| 곡 | 분위기 | BPM | 길이 | 보컬 |", "|---|---|---|---|---|"]
    voc = {True: "있음", False: "없음", None: "모름"}
    L += [f"| {k} | {v['mood']} | {v.get('bpm', '-')} | {v['duration']:.0f}초 | {voc[v.get('vocal')]} |"
          for k, v in sorted(lib.items(), key=lambda kv: (kv[1]["mood"], kv[0]))
          if v["duration"] < bgm_library.PLAYLIST_MIN] or ["| 없음 | | | | |"]
    target = sum(p["target_duration"]) / 2 if name == "pre_wedding" or p.get("fit_to_bgm") else None
    L += ["", "자동 선곡 미리보기: " + " — ".join(map(str, bgm_library.pick(name, None, target)))]
    L += ["", "## 카메라·색", "| 카메라 | 파일 | Log 파일 | Log → Rec.709 LUT |", "|---|---|---|---|"]
    L += [f"| {k} | {n} | {lg} | {lut} |" for k, n, lg, lut in color.lut_table(clips)]
    L += ["", "## 클립 (촬영 시간순, 대본은 glossary 교정·환청 제거 후)"]
    by_clip = {}
    for s in sheets:
        by_clip.setdefault(s["clip_id"], []).append(s["sheet"])
    for c in clips:
        L += ["", f"### {c['id']}  ({c['name']}, {c['camera']}, {c.get('time', c['created'])}, {c['fps']}fps {'슬로우 가능' if c.get('can_slow') else '정배속만'}, {tc(c['duration'])}"
              f"{', LOG' if c['is_log'] else ''})"]
        wind = load_json(WIND_DIR / f"{c['id']}.json", [])
        wl = lambda s, e: (lambda t: f" ({t})" if t else "")(wind_label(wind_share(wind, s, e)))
        L.append("유효 구간 [시작~끝 점수 모션량 샷크기 이동 시선 (바람)]: "
                 + ", ".join(f"{tc(g[0])}~{tc(g[1])} {g[2]} {g[3]} {' '.join(g[4:])}{wl(g[0], g[1])}" for g in c["good"]))
        mm = moments.load(c["id"])
        if mm:  # 컷 in/out은 안정 구간 안에서
            sp = [(g[0], *moments.spot(*mm, g[0], g[1])) for g in c["good"]]
            L.append("안정 구간·좋은 순간 [유효 구간 시작 → sweet_spot ★best_moment]: " + ", ".join(
                f"{tc(g)} → {f'{tc(a)}~{tc(b)}' if a is not None else '흔들림'} ★{tc(t)}" for g, a, b, t in sp))
        if c["bad"]:
            L.append(f"제외 구간 {len(c['bad'])}개: " + ", ".join(f"{tc(s)}~{tc(e)} {r}" for s, e, r in c["bad"][:20]))
        g_line = gemini_vision.format_clip_gemini_line(c["id"])
        if g_line:
            L.append(g_line)
        L.append("Contact Sheets: " + ", ".join(by_clip.get(c["id"], [])))
        tr = subs.segments(c["id"])
        peaks = load_json(PEAK_DIR / f"{c['id']}.json", [])
        if peaks:
            talk = lambda s, e: " (대화 중)" if any(t["start"] < e and t["end"] > s for t in tr) else ""
            L.append(f"오디오 피크 {len(peaks)}개: " + ", ".join(f"{tc(s)}~{tc(e)} {k} +{r}dB{talk(s, e)}"
                                                           for s, e, _, r, k in peaks[:30]))
        for s in tr:
            L.append(f"- [{tc(s['start'])}~{tc(s['end'])}] {s['text']}{' (확인 필요: 환청 문구)' if s.get('check') else ''}"
                     f"{wl(s['start'], s['end'])}")
    fails = failure_lines()
    if fails:
        L += ["", "## 처리 실패 (이 파일들은 위 목록에서 빠졌거나 대본·피크가 없음)", *fails]
    out = WS / f"context_{name}.md"
    out.write_text("\n".join(L))
    return out


def failure_lines():
    return [f"- {step}: {f['file']} — {f['reason']}" for step, fs in load_json(WS / "failures.json", {}).items() for f in fs]


def write_report(clips, t0):
    """분석보고.md: 처리한 파일, 실패와 이유, 카메라별 분량·유효 구간, 대본 분량."""
    by = collections.defaultdict(lambda: {"n": 0, "dur": 0.0, "good": 0.0, "segs": 0, "bad": 0, "tr": 0, "chars": 0,
                                          "speech": 0.0, "notr": 0, "shots": collections.Counter(), "fps": collections.Counter(),
                                          "log": 0})
    for c in clips:
        g = by[f"{c['camera']} ({Path(c['path']).parent.name})"]
        g["n"] += 1
        g["dur"] += c["duration"]
        g["good"] += sum(x[1] - x[0] for x in c["good"])
        g["segs"] += len(c["good"])
        g["bad"] += len(c["bad"])
        g["shots"].update(x[4] for x in c["good"] if len(x) > 4)
        g["fps"][f"{c['fps']:g}"] += 1
        g["log"] += bool(c["is_log"])
        tr = load_json(TR_DIR / f"{c['id']}.json")
        if tr is None:
            g["notr"] += c["has_audio"]
            continue
        g["tr"] += len(tr)
        g["chars"] += sum(len(x["text"]) for x in tr)
        g["speech"] += sum(x["end"] - x["start"] for x in tr)
    m = load_json(MANIFEST, {})
    L = [f"# 분석 보고: {common.PROJECT}", "", f"- 원본: `{m.get('source')}`" + (f" (작업 복사본 `{m['local']}`)" if m.get("local") else ""),
         f"- 이번 2단계 실행 {time.strftime('%Y-%m-%d %H:%M', time.localtime(t0))}, {tc(time.time() - t0)}",
         f"- 처리한 파일 {len(clips)}개", "", "## 실패한 파일과 이유", *(failure_lines() or ["없음"]), "",
         "## 카메라별 분량과 유효 구간",
         "| 카메라 | 파일 | fps | Log | 분량 | 유효 구간 | 비율 | 유효 구간 수 | 제외 구간 수 | 샷 크기 |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for k, g in sorted(by.items()):
        L.append(f"| {k} | {g['n']} | {', '.join(f'{f}×{n}' for f, n in g['fps'].most_common())} | {g['log']} | {tc(g['dur'])} "
                 f"| {tc(g['good'])} | {g['good'] / max(g['dur'], 1):.0%} | {g['segs']} | {g['bad']} "
                 f"| {', '.join(f'{x} {n}' for x, n in g['shots'].most_common())} |")
    L += ["", "## 대본 분량", "| 카메라 | 문장 | 글자 | 말한 시간 | 대본 없음(오디오 있음) |", "|---|---|---|---|---|"]
    L += [f"| {k} | {g['tr']} | {g['chars']:,} | {tc(g['speech'])} | {g['notr']} |" for k, g in sorted(by.items())]
    src = {"user": "Log수정.txt", "meta": "메타데이터로 확인", "estimate": "화면 분석으로 추정", "ambiguous": "**애매**"}
    L += ["", "## Log 판정 (파일별)", "우선순위: Log수정.txt > 메타데이터 > 화면 분석. 애매한 파일은 log_check.jpg를 보고 Log수정.txt에 적는다.",
          "", "| 파일 | 카메라 | 판정 | 근거 종류 | 근거 |", "|---|---|---|---|---|"]
    L += [f"| {c['name']} | {c['camera']} | {'log' if c['is_log'] else '일반'} | {src.get(c.get('log_source'), '-')} "
          f"| {c.get('log_basis', '-')} |" for c in clips]
    out = WS / "분석보고.md"
    out.write_text("\n".join(L) + "\n")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset")
    ap.add_argument("--project", help="프로젝트 (생략하면 마지막에 쓴 프로젝트)")
    ap.add_argument("--lang", default="ko")
    ap.add_argument("--no-transcribe", action="store_true")
    ap.add_argument("--no-gemini", action="store_true", help="Gemini 시각 분석 건너뛰기")
    ap.add_argument("--max-sheets", type=int, default=6, help="클립당 Contact Sheet 최대 장수")
    ap.add_argument("--whisper-one", help=argparse.SUPPRESS)  # transcribe()가 파일마다 부르는 내부용
    args = ap.parse_args()
    if args.whisper_one:
        return whisper_one(next(c for c in load_json(MANIFEST)["clips"] if c["id"] == args.whisper_one), args.lang)
    if not args.preset:
        ap.error("--preset 필요")
    use_project()
    t0 = time.time()
    p = preset(args.preset)
    m = load_json(MANIFEST)
    if not m:
        raise SystemExit(f"manifest.json 없음: 먼저 1_scan_and_filter.py 실행 ({MANIFEST})")
    clips = m["clips"]
    if p["transcribe"] and not args.no_transcribe:
        print("대본 추출 (mlx-whisper)")
        transcribe(clips, args.lang)
    print("오디오 피크 감지")
    find_peaks(clips)
    print("바람 소리 감지")
    find_wind(clips)
    print("Contact Sheet 생성")
    sheets = contact_sheets(clips, args.max_sheets)
    save_json(WS / "contact_sheets.json", sheets)
    if not args.no_gemini:
        gemini_vision.analyze_project(clips, sheets)
    lib, _ = bgm_library.scan()  # bgm/ 바로 아래 새 곡이 있으면 분류
    out = write_context(args.preset, p, clips, sheets, lib)
    report = write_report(clips, t0)
    if not list(WS.glob("장면시트_*.jpg")):
        try:
            import subprocess
            subprocess.run([sys.executable, str(common.ROOT / "tools" / "scene_list.py"), "--project", common.PROJECT], check=False)
        except Exception:
            pass
    fails = failure_lines()
    print(f"완료: 시트 {len(sheets)}장, BGM {len(lib)}곡 → {out}\n보고서: {report}"
          + (f"\n실패 {len(fails)}개 (건너뜀):\n" + "\n".join(fails) if fails else ""))


if __name__ == "__main__":
    main()
