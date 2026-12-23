"""Step 3. edl_{preset}.json → Final Cut Pro 타임라인(.fcpxml v1.11) + 자막(.srt) + 프리뷰(.mp4).

타임라인: 3840x2160, 출력 fps는 주 카메라(정배속 분량이 가장 많은 카메라) 계열 (50p→25, 59.94p→29.97, 24→24, 23.976→23.976).
모든 시간은 Fraction으로 정확히 계산.
원본은 file:// 절대경로로 링크만 하고, 프리뷰는 선정 구간만 잘라 1080p로 인코딩(h264_videotoolbox).

편집 문법(프리셋에서 켬): 챕터 첫 컷 앞 Wide 설정 샷, 점프컷(30도 법칙) → 컷어웨이 또는 1.15배 펀치인,
이웃 B-roll 이동/시선 방향 충돌(180도 법칙) → 자리 바꿈, A-roll/B-roll 경계 J/L컷.
연출: minimal(vlog: 좌하단 작은 장소 텍스트) / cinematic(웨딩류: 2.35:1 레터박스, 켄 번즈, 자간이 벌어지는 중앙
타이포, 폴라로이드 분할 화면, 챕터 전환 화이트 플래시/웜 글로우).

FCPXML 레인: 분할 화면 1~3 / 컷어웨이 2 / 폴라로이드 프레임 4 / 레터박스 5 / 자막 6 / 타이틀 7 / 플래시 8
            BGM -1(크로스페이드 다음 곡 -3) / 효과음 -2.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import bgm_library
import color
import fcpxml_io
import framecheck
import subs
from common import MANIFEST, OUT, SFX_DIR, VERSION, WS, use_project, bgm_path, ffprobe, duration, ffmpeg, hwdec, load_json, media, preset, rotation_opts, tc
from common import shoot_day as common_shoot_day

FRAME = Fraction(1001, 24000)  # 출력 1프레임 길이. main()이 set_output_fps()로 주 카메라 기준으로 바꿈
BASE_RATES = (Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001), Fraction(30))
MUTE_DB = -96  # FCP의 -inf
DUCK_IN, DUCK_OUT = Fraction(3, 2), Fraction(2)  # 덕킹: 대사 전 1.5초 동안 내려가고, 대사 뒤 2초 동안 천천히 올라옴
DUCK_HOLD = Fraction(1)     # 두 대사 사이가 (내려감+올라옴+이 값)보다 짧으면 음악을 다시 올리지 않음 (문장 사이 들썩임 방지)
BGM_XF = Fraction(4)        # 곡이 바뀌거나 반복될 때 크로스페이드(초). 바뀌는 지점은 대사가 없는 곳으로 옮김
BGM_END_FADE = 3.5          # 영상 끝 등에서 곡을 끝내야 할 때 페이드아웃 최소 길이(초)
QUIET_SEARCH = 45           # 곡이 바뀌는 지점을 대사 없는 곳으로 옮길 때 찾는 범위(초)
MIN_BGM = 10                # 이보다 짧거나 읽을 수 없는 곡은 반복하지 않고 건너뜀 (반복 무한 대기 방지)
MUSIC_IN = Fraction(3, 2)   # 현장음 뒤에 음악이 들어올 때(본편 시작 등) 페이드인(초)
MUSIC_DELAY = 4             # 미리보기 뒤 본편: 현장음만 이 초 → 음악 진입 (EDL "music_delay")
PREVIEW_LEN = (15, 30)      # R5 오프닝 미리보기 길이 범위(초). 곡의 마디 경계에 맞춤 (EDL "preview": {"length": 초})
DAY_DIP = Fraction(2, 5)    # R7 날짜가 바뀌는 곳: 앞 컷 끝 0.4초 + 뒤 컷 처음 0.4초 페이드 투 블랙
SEAM_DIP = Fraction(1, 4)   # 오프닝 → 본편 이음새: 오프닝 끝 0.25초 어두워짐 + 본편 처음 0.25초 밝아짐(현장음도 함께)
SEAM_BAR_FADE = Fraction(3, 10)    # 오프닝 음악이 소절 끝에서 끝날 때 페이드아웃(틱 방지)
SEAM_MIDBAR_FADE = Fraction(3, 2)  # 오프닝을 소절 중간에서 잘랐을 때 자연스럽게 빠지는 페이드아웃
SEAM_GAIN_MAX = 6.0         # 오프닝·본편 음량 맞춤 한도(dB)
ESTABLISH_LATE = 600        # 설정 컷(장소 외관·전경)은 도착 뒤 이 초 안에 찍은 것까지 전환 앞에 쓸 수 있음
LONG_BROLL = 8              # 이보다 긴 B-roll은 reason에 '길게: 이유'가 없으면 빌드 전 경고
BLOCK_OUT = Fraction(5, 2)  # 음악 블록이 끝날 때(다음 장면 대사 전) 페이드아웃(초)
FIT_MAX = 180               # fit_to_bgm: 곡이 이보다 길면 120초~이 길이 사이 마디 경계 중 소리가 가장 작은 곳(후렴 뒤)에서 끝냄
WARNED = set()


def warn(msg):
    """같은 경고는 한 번만 (bgm_tracks처럼 두 번 불리는 곳)."""
    if msg not in WARNED:
        WARNED.add(msg)
        print(f"  ! {msg}")
MICRO_FADE = 2              # 현장음 컷 앞뒤 페이드(프레임, ≈0.1초) → 컷 전환 '틱' 방지
EST_LEN = Fraction(5, 2)    # 설정 샷 길이(초)
CUT_LEN = Fraction(12, 5)   # 컷어웨이 길이(초), 점프컷 경계 중앙
NEAR = 300                  # 설정 샷을 찾는 범위(촬영 시각 ±초). 설정 샷은 챕터 첫 컷보다 앞에서 찍은 것만
CUTAWAY_NEAR = 120          # 점프컷 컷어웨이는 같은 장소·시간대에서만 (±2분)
JUMP_HAMMING = 10           # pHash 해밍 거리 이하 = 같은 구도 → 점프컷
PUNCH = 1.15
FLASH = (Fraction(3, 10), Fraction(9, 20), 0.85)  # 플래시 올라가는/내려가는 시간, 최대 불투명도
LANE = {"cutaway": 2, "frame": 4, "letterbox": 5, "sub": 6, "title": 7, "flash": 8}  # 분할 화면 패널은 1~3
SFX_SYNTH = {  # sfx/{종류}/ 에 다른 파일이 없을 때만 기본음 합성. 직접 넣은 파일이 우선
    "transition": ("whoosh", "anoisesrc=d=1.0:c=pink:r=48000:a=0.9,bandpass=f=1500:width_type=o:w=2.5,"
                   "afade=t=in:d=0.5:curve=qsin,afade=t=out:st=0.5:d=0.5:curve=qsin,aphaser=speed=1.5,volume=18dB"),
    "text_pop": ("pop", "aevalsrc='0.7*sin(2*PI*(280*t+12*(1-exp(-50*t))))*exp(-28*t)':d=0.18:s=48000"),
    "highlight": ("shutter", "anoisesrc=d=0.22:c=white:r=48000:a=0.9,"
                  "aeval='val(0)*(exp(-120*t)+0.8*gte(t,0.09)*exp(-140*(t-0.09)))',highpass=f=1800,lowpass=f=9000"),
}
SFX_ALIAS = {"whoosh": "transition", "pop": "text_pop", "shutter": "highlight"}  # v2 EDL 호환
DISSOLVE_UID = "FxPlug:4731E73A-8DAC-4113-9A30-AE85B1761265"
TITLE_UID = ".../Titles.localized/Bumper:Opener.localized/Basic Title.localized/Basic Title.moti"
FONT = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
CONFORM_RATES = {23.976: "23.98", 24.0: "24", 25.0: "25", 29.97: "29.97", 30.0: "30",
                 47.952: "47.95", 48.0: "48", 50.0: "50", 59.94: "59.94", 60.0: "60"}


def base_fps(fps):
    """원본 fps → 같은 계열의 출력 fps (50→25, 100→25, 59.94→29.97, 119.88→29.97, 48→24, 240→30). 모르면 23.976."""
    f = Fraction(fps)
    return next((f / k for k in range(1, 11) if f / k in BASE_RATES), Fraction(24000, 1001))


def set_output_fps(fps):
    global FRAME
    FRAME = 1 / Fraction(fps)


def out_fps():
    """ffmpeg용 출력 fps 문자열 (예: 25/1, 24000/1001)."""
    f = 1 / FRAME
    return f"{f.numerator}/{f.denominator}"


def main_camera_fps(edl, p, clips):
    """주 카메라 = 정배속 분량(EDL 기준)이 가장 많은 카메라. 그 카메라에서 가장 많이 쓴 fps의 계열이 출력 fps.
    모든 컷이 슬로우면 전체 분량 기준. → (카메라, 원본 fps, 출력 fps)"""
    normal, every = {}, {}
    for e in edl["clips"]:
        c = clips[e["clip_id"]]
        req = e.get("rate") if e.get("rate") is not None else (p["slowmo"]["rate"] if p["slowmo"] else 1)
        is_normal = req >= 1 or e.get("split") or not c.get("can_slow", c["fps"] >= 50)
        cam = f"{c.get('camera', 'unknown')} {c.get('model', '')}".strip()
        for pool, ok in ((normal, is_normal), (every, True)):
            if ok:
                pool.setdefault(cam, {})
                pool[cam][c["fps_frac"]] = pool[cam].get(c["fps_frac"], 0) + e["out"] - e["in"]
    pool = normal or every
    cam = max(pool, key=lambda k: sum(pool[k].values()))
    src = Fraction(max(pool[cam], key=pool[cam].get))
    return cam, src, base_fps(src)


def fps_report(items):
    """원본 fps가 출력 fps와 정확히 맞지 않는(정수배가 아닌) 컷 → [(설명, 컷 번호들)]."""
    out, groups = 1 / FRAME, {}
    for it in items:
        src = Fraction(it["c"]["fps_frac"])
        step = src * it["rate"] / out  # 출력 1프레임 동안 지나가는 원본 프레임 수
        if step.denominator == 1 or it.get("still"):  # 저프레임 슬로우는 정지 화면으로 렌더
            continue
        lead = f"{float(src):g}fps → 출력 {float(out):g}fps"
        drift = abs(float(step) - round(float(step)))
        if round(float(step)) and drift < 0.005:  # 24↔23.976처럼 0.1% 차이
            per = 1 / (drift * float(out))
            why = f"{lead}: 약 {per:.0f}초마다 원본 1프레임 {'생략' if step > round(float(step)) else '중복'} (거의 티 안 남)"
        else:
            n = abs(float(src * it["rate"]) - round(float(step)) * float(out))
            why = f"{lead}: 초당 원본 {n:.1f}프레임 {'생략' if step > round(float(step)) else '중복'} (움직임이 미세하게 덜컥일 수 있음)"
        groups.setdefault(why, []).append(it["n"])
    return sorted(groups.items())


def ft(x):
    """Fraction → FCPXML 시간 문자열."""
    x = Fraction(x)
    return f"{x.numerator}s" if x.denominator == 1 else f"{x.numerator}/{x.denominator}s"


def frames(sec):
    return round(Fraction(sec) / FRAME)


def on_grid(t):
    """타임라인 프레임 경계로 반올림(Fraction 초). FCP는 연결 항목 offset이 편집 프레임 경계에 있어야 함 —
    원본 fps가 다른 클립(59.94p 등) 안의 로컬 시간도 타임라인 프레임 단위로 맞춘다."""
    return Fraction(frames(t)) * FRAME


def tc_to_sec(tcode, fps):
    """'HH:MM:SS:FF' (또는 ';' 드롭프레임) → 초(Fraction). FCP는 원본 타임코드를 asset start로 쓴다."""
    if not tcode:
        return Fraction(0)
    h, m, s, f = map(int, tcode.replace(";", ":").split(":"))
    nom = round(float(fps))
    n = ((h * 60 + m) * 60 + s) * nom + f
    if ";" in tcode and nom in (30, 60):
        mins = h * 60 + m
        n -= nom // 15 * (mins - mins // 10)
    return n / fps


def slow_rate(rate, c):
    """슬로우는 can_slow(50fps 이상) 원본만 허용하고, 타임라인 1프레임 = 원본 정수 n프레임이 되는 속도로 스냅
    (59.94p→0.4, 119.88p→0.4/0.2, 50p→0.4795). 24/25/30p는 무조건 정배속."""
    rate = Fraction(rate).limit_denominator(1000)
    if rate >= 1:
        return rate
    if not c.get("can_slow", c["fps"] >= 50):
        return Fraction(1)
    step = Fraction(c["fps_frac"]) * FRAME  # 타임라인 1프레임 동안의 원본 프레임 수
    return min((n / step for n in range(1, int(step / 2) + 1)), key=lambda r: abs(r - rate), default=Fraction(1))


def real_fps(c, a, b):
    """실제로 서로 다른 프레임 수/초. 편집 출력본은 50p 파일 안에 24/30p 장면(중복 프레임)이 섞여 있다."""
    d = min(b - a, 2.0)
    r = ffmpeg(["-hide_banner", *hwdec(c["codec"]), "-ss", f"{a:.3f}", "-t", f"{d:.3f}", "-i", media(c),
                "-an", "-vf", "scale=320:-2,mpdecimate,showinfo", "-f", "null", "-"], check=False)
    if r.returncode:
        raise SystemExit(f"원본 읽기 실패(외장하드 연결 확인): {c['path']}\n{r.stderr[-500:]}")
    return r.stderr.count(" pts_time:") / d


def seg_of(c, t):
    """t초가 속한 유효 구간 [s, e, 점수, 모션량, 샷크기, 이동, 시선] (없으면 None)."""
    return next((g for g in c.get("good", []) if g[0] - 0.05 <= t < g[1]), None)


def tag(it, k):
    """k: 'scale' | 'motion' | 'gaze'. 비전 태그가 없는(v3 이전 스캔) manifest면 None."""
    g = it["seg"]
    return g[{"scale": 4, "motion": 5, "gaze": 6}[k]] if g and len(g) > 6 else None


def item(c, t, d, rate=Fraction(1), vol=MUTE_DB, **kw):
    """타임라인 컷 하나. t: 원본 시작초, d: 길이(프레임)."""
    t = Fraction(t).limit_denominator(100000)
    return {"c": c, "in": t, "rate": rate, "vol": vol, "dur": d, "reason": "", "chapter": None, "sfx": None,
            "bgm": None, "title": None, "split": None, "seg": seg_of(c, float(t)), "lead": 0, "tail": 0,
            "punch": None, "kb": None, "n": "", "vol_set": True, "gain": 0.0, "wind": 0.0, **kw}


def resolve(edl, p, clips):
    """EDL 항목에 프리셋 기본값(속도/볼륨)을 채우고 프레임 단위로 정규화."""
    items, main = [], False
    for n, e in enumerate(edl["clips"], 1):
        if e.get("preview") and edl.get("preview") is False:
            continue  # EDL "preview": false → 미리보기 끔
        if e.get("preview") and main:
            raise SystemExit(f"#{n} 미리보기 컷(preview)은 clips 맨 앞에 이어서 있어야 합니다")
        main = main or not e.get("preview")
        c = clips.get(e["clip_id"])
        if c is None:
            raise SystemExit(f"manifest에 없는 clip_id: {e['clip_id']}")
        if c["duration"] < 0.1:
            warn(f"#{n} 건너뜀: 원본 길이 0 (깨진 파일?) {c['name']}")
            continue
        if not 0 <= e["in"] < e["out"] <= c["duration"] + 0.05:
            raise SystemExit(f"잘못된 구간 {e['clip_id']} {e['in']}~{e['out']} (길이 {c['duration']})")
        rate = e.get("rate")
        if rate is None:
            rate = p["slowmo"]["rate"] if p["slowmo"] else 1.0
        rate = Fraction(1) if e.get("split") else slow_rate(rate, c)  # 분할 화면은 정배속
        if rate < 1 and real_fps(c, e["in"], e["out"]) < 0.8 * c["fps"]:
            print(f"  ! {c['name']} {tc(e['in'])} 중복 프레임(저프레임 업컨버트) → 정배속")
            rate = Fraction(1)
        vol = e.get("volume_db")
        vol_set = vol is not None or bool(e.get("peak"))  # 직접 지정한 볼륨은 대화 음량 자동 맞춤에서 제외
        if vol is None and e.get("peak") and rate == 1:   # 웃음·환호 순간: 현장음을 살짝 살림
            vol = p.get("peak_volume_db", -8)
        if vol is None:
            vol = p["clip_volume_db"] if rate == 1 else MUTE_DB  # 슬로우 구간 현장음은 기본 음소거
        if e.get("preview"):
            vol = MUTE_DB  # 미리보기는 대사 없이 음악만
        split = None
        if e.get("split"):
            split = [{"c": clips[s["clip_id"]], "in": Fraction(s["in"]).limit_denominator(100000)} for s in e["split"][:2]]
        d = Fraction(e["out"]).limit_denominator(100000) - Fraction(e["in"]).limit_denominator(100000)
        items.append(item(c, e["in"], frames(d / rate), rate, vol, reason=e.get("reason", ""), chapter=e.get("chapter"),
                          sfx=SFX_ALIAS.get(e.get("sfx"), e.get("sfx")), bgm=e.get("bgm"), title=e.get("title"),
                          split=split, n=str(n), vol_set=vol_set, preview=bool(e.get("preview")),
                          music=bool(e.get("music")), bgm_start=e.get("bgm_start"), establish=bool(e.get("establish")),
                          flash=bool(e.get("flash")), punch=e.get("punch"),
                          cover=(clips[e["cover"]["clip_id"]], e["cover"]["in"]) if e.get("cover") else None))
    return items


def preview_plan(edl, items):
    """R5 오프닝 미리보기: 맨 앞 "preview": true 컷들의 끝을 곡의 마디 경계(4박)에 맞춤(마지막 컷 길이 조정).
    곡: EDL preview.bgm > 재생 목록 첫 곡, 시작: preview.bgm_start(그 뒤 첫 박) > 라이브러리 곡 시작.
    → {"path", "start"(곡 안 초), "end"(타임라인 프레임)} 또는 None"""
    pv = [it for it in items if it.get("preview")]
    if not pv:
        return None
    cfg = edl.get("preview") if isinstance(edl.get("preview"), dict) else {}
    names = edl.get("bgm") or []
    name = cfg.get("bgm") or (names if isinstance(names, str) else (names or [None])[0])
    if not name:
        warn("미리보기 곡이 없어 마디 맞춤 없이 그대로 (EDL bgm 또는 preview.bgm)")
        return {"path": None, "start": 0, "end": sum(it["dur"] for it in pv)}
    path = bgm_path(name)
    lib = bgm_library.load(bgm_library.LIB, {}).get(bgm_library.rel(path), {})
    s0 = cfg.get("bgm_start", lib.get("start") or 0)
    beats = [Fraction(b).limit_denominator(48000) for b in beats_for(path) if b >= s0]
    start = beats[0] if beats else Fraction(s0).limit_denominator(48000)
    # shortcut: 4/4박, 첫 박을 마디 첫 박으로 봄. 다운비트 검출이 필요하면 librosa 대신 전용 모델
    bars = [b - start for b in beats[::4]]
    lo, hi = (0, 1e9) if cfg.get("length") else PREVIEW_LEN
    want = Fraction(cfg["length"]) if cfg.get("length") else sum(it["dur"] for it in pv) * FRAME
    have, last = sum(it["dur"] for it in pv[:-1]), pv[-1]
    ok = [b for b in bars if lo <= b <= hi and frames(1) <= frames(b) - have <= max_dur(last)]
    if ok:
        last["dur"] = frames(min(ok, key=lambda b: abs(b - want))) - have
    else:
        warn(f"미리보기 끝을 마디에 맞출 수 없음(컷 길이 합 {float(want):.1f}초) → 그대로")
    return {"path": path, "start": start, "end": sum(it["dur"] for it in pv)}


def locked_part(e, p, clips, prefix="", opening=False):
    """Final Cut에서 가져온 고정 EDL(tools/fcp_import.py, "locked": true) → (items, tracks, layers, titles).
    컷·연결 클립·음악 위치·자막은 사용자가 FCP에서 정한 그대로(설정 샷·J/L·점프컷·박 맞춤 같은 자동 편집 없음)."""
    F_ = lambda v: Fraction(str(v))
    items = []
    for k, x in enumerate(e["clips"], 1):
        c = clips.get(x["clip_id"])
        if c is None:
            raise SystemExit(f"manifest에 없는 clip_id: {x['clip_id']}")
        vol = x.get("volume_db")
        rate = F_(x.get("rate", 1))  # FCP에서 지정한 슬로우: 고속 원본은 정수 프레임 배수로, 저프레임 원본은 마지막 프레임 정지 + 줌인
        low = rate < 1 and not c.get("can_slow", c["fps"] >= 50)
        rate = rate if low else slow_rate(rate, c)
        it = item(c, F_(x["in"]), frames((F_(x["out"]) - F_(x["in"])) / rate), rate, p["clip_volume_db"] if vol is None else vol,
                  reason=x.get("reason", ""), n=f"{prefix}{x.get('n') or k}", vol_set=vol is not None,
                  music=bool(x.get("music")), opening=bool(prefix) or opening, **({"still": True, "kb": 1.06} if low else {}))
        it["lead"], it["tail"] = int(x.get("lead", 0)), int(x.get("tail", 0))
        if x.get("fcp_color"):
            it["fcp_color"] = x["fcp_color"]
        items.append(it)
    # A-04: FCP 타임라인의 'B-roll 묶음 → 본 영상(현장음)' 구조 유지 (같은 장소 60분 이내 촬영분이면 시간 역행 경고 제외)
    times = [abs_time(it["c"], float(it["in"])) for it in items]
    live_idx = [i for i, it in enumerate(items) if it["vol"] > -60]
    for i, it in enumerate(items):
        if it["vol"] <= -60:
            nxt = next((j for j in live_idx if j > i), None)
            prv = next((j for j in reversed(live_idx) if j < i), None)
            lo = times[prv] - 1 if prv is not None else float("-inf")
            if nxt is not None and lo <= times[i] <= times[nxt] + 3600:
                it["broll_lead"] = True
    tracks = [(bgm_path(m["song"]), F_(m["start"]), F_(m["dur"]), F_(m["at"])) for m in e.get("music_tracks", [])]
    layers = [{"kind": "clip", "lane": LANE["cutaway"], "t": frames(F_(l["t"])), "d": frames(F_(l["d"])), "c": clips[l["clip_id"]],
               "in": F_(l["in"]), "name": "연결 클립"} for l in e.get("layers", [])]
    titles = [(float(t["start"]), float(t["end"]), t["text"], t["kind"]) for t in e.get("texts", [])]
    return items, tracks, layers, titles


def join_opening(op, mn):
    """오프닝 + 본편 → 하나의 타임라인. 이음새: 오프닝 음악은 영상 끝(소절 끝이면 짧게, 중간이면 1.5초 페이드)에서 끝나고,
    0.25초 어두워졌다가 본편이 현장음과 함께 0.25초 밝아짐. → (items, tracks, layers, titles, 이음새 초, 알림)"""
    oi, ot, ol, otx = op
    mi, mt, ml, mtx = mn
    L = sum(it["dur"] for it in oi)
    S, notes = L * FRAME, []
    if ot:
        k = max(range(len(ot)), key=lambda i: ot[i][3] + ot[i][2])
        path, st, d, at = ot[k]
        d = min(at + d, S) - at
        ot[k] = (path, st, d, at)
        bars = [Fraction(b).limit_denominator(48000) for b in beats_for(path)[::4]]
        end = st + d
        on_bar = any(abs(b - end) <= Fraction(1, 10) for b in bars)
        TRACK_FADE_OUT[(str(path), at)] = SEAM_BAR_FADE if on_bar else SEAM_MIDBAR_FADE
        notes.append(f"오프닝 음악 {path.stem}: " + (f"소절 끝({tc(float(end))})에서 끝남" if on_bar else
                     f"소절 중간({tc(float(end))})에서 끝나 {float(SEAM_MIDBAR_FADE):g}초 페이드아웃으로 자연스럽게"))
    if not any(k_ == "center" for *_, k_ in otx):
        notes.append("! 오프닝에 중앙 타이틀이 없음 (마지막 장면 위 'OKINAWA …' 타이틀을 FCP에서 넣었는지 확인)")
    oi[-1]["dip_out"], mi[0]["dip_in"], mi[0]["seam_in"] = SEAM_DIP, SEAM_DIP, True
    return (oi + mi, ot + [(pth, st, d, at + S) for pth, st, d, at in mt], ol + [{**l, "t": l["t"] + L} for l in ml],
            otx + [(s + float(S), e + float(S), t, k_) for s, e, t, k_ in mtx], S, notes)


def shoot_day(it):
    return common_shoot_day(it["c"], float(it["in"]))


def mark_day_fades(items):
    """R7: 촬영 날짜가 바뀌는 컷 경계(미리보기 제외)에 페이드 투 블랙 표시. → 표시한 곳 수
    shortcut: 클립 시각을 맥의 시간대로 읽음(오키나와·한국은 같음). 시차 있는 여행이면 EDL "day_fade": false 후 직접"""
    main = [it for it in items if not it.get("preview") and not it.get("opening")]
    n = 0
    for a, b in zip(main, main[1:]):
        if shoot_day(a) != shoot_day(b):
            a["dip_out"] = b["dip_in"] = True
            b["auto"] = (b.get("auto", "") + " 날짜 전환 페이드").strip()
            n += 1
    return n


def plan_warnings(items, blocks=False):
    """빌드 전 경고(멈추지 않음): 장소 전환(챕터)에 음악 블록이 없는 곳(음악 블록 모드), 이유 없이 8초 넘는 B-roll,
    미리보기와 본편이 같은 순간."""
    out, main = [], [it for it in items if not it.get("preview")]
    broll = lambda it: it["vol"] <= -60
    for k, it in enumerate(main):
        if blocks and it["chapter"] and k and not (it.get("music") or main[k - 1].get("music")):
            out.append(f"장소 전환에 음악 블록 없음: #{it['n']} {it['chapter']} (새 장소 B-roll이 없어 그냥 컷이면 무시)")
        if broll(it) and it["dur"] * FRAME > LONG_BROLL and "길게" not in it["reason"]:
            out.append(f"{LONG_BROLL}초 넘는 B-roll({float(it['dur'] * FRAME):.1f}초)인데 reason에 '길게: 이유' 없음: #{it['n']}")
    for x in (it for it in items if it.get("preview")):
        for y in main:
            if x["c"]["id"] == y["c"]["id"] and x["in"] < src_out(y) and y["in"] < src_out(x):
                out.append(f"미리보기 #{x['n']}가 본편 #{y['n']}과 같은 순간 — 되도록 다른 순간으로")
    return out


def max_dur(it):
    return frames((Fraction(it["c"]["duration"]).limit_denominator(100000) - it["in"]) / it["rate"]) - 1


def src_out(it):
    return it["in"] + it["dur"] * FRAME * it["rate"]


def positions(items):
    """각 컷의 타임라인 시작 프레임."""
    out, pos = [], 0
    for it in items:
        out.append(pos)
        pos += it["dur"]
    return out


# ---------------------------------------------------------------- 편집 문법

def used_ranges(items):
    used = {}
    for it in items:
        used.setdefault(it["c"]["id"], []).append((float(it["in"]), float(src_out(it))))
        for s in it["split"] or []:
            used.setdefault(s["c"]["id"], []).append((float(s["in"]), float(s["in"]) + float(it["dur"] * FRAME)))
    return used


def abs_time(c, t):
    try:
        return datetime.fromisoformat(c.get("time") or c["created"]).timestamp() + t
    except (KeyError, ValueError):
        return t


def broll_near(clips, c, t, used, need, scales, faceless=False, before=False, near=NEAR):
    """촬영 시각 t(클립 c 기준) 근처 ±near초에서 샷 크기가 맞고 아직 안 쓴 유효 구간 → (클립, 시작초) 또는 None.
    유효 구간 안에서 t에 가장 가까운 자리를 고른다(구간 가운데가 아님 — 긴 구간의 가운데는 몇 분 뒤 장면일 수 있음).
    before=True면 t보다 앞에서 찍은 것만(끝이 t 이전) — 설정 샷이 촬영 시간을 거꾸로 가지 않게."""
    t0, best = abs_time(c, t), None
    for cc in clips:
        base = abs_time(cc, 0)
        for g in cc.get("good", []):
            if len(g) < 7 or g[4] not in scales or g[2] < 0.3 or g[1] - g[0] < need + 0.4:
                continue
            if faceless and g[6] != "none":
                continue
            s = min(max(t0 - base - (need if before else need / 2), g[0] + 0.2), g[1] - need - 0.2)
            if before and base + s + need > t0 + 1e-6:
                continue
            dist = abs(base + s + need / 2 - t0)
            if dist > near or any(a < s + need and s < b for a, b in used.get(cc["id"], [])):
                continue
            if best is None or dist < best[0]:
                best = (dist, cc, s)
    return best and best[1:]


def add_establishing(items, clips, used):
    """챕터 첫 컷이 Wide B-roll이 아니면 근처 Wide 샷(설정 샷)을 EST_LEN초 앞에 넣고 챕터/곡 표시를 옮긴다."""
    out = []
    for it in items:
        if it["chapter"] and not (it["vol"] <= -60 and tag(it, "scale") == "Wide"):
            hit = broll_near(clips, it["c"], float(it["in"]), used, float(EST_LEN), ("Wide",), before=True)
            if hit:
                cc, s = hit
                out.append(item(cc, s, frames(EST_LEN), reason=f"설정 샷(자동): {it['chapter']}",
                                chapter=it["chapter"], bgm=it["bgm"], n=f"{it['n']}a"))
                used.setdefault(cc["id"], []).append((s, s + float(EST_LEN)))
                it["chapter"] = it["bgm"] = None
            else:
                print(f"  ! 설정 샷 후보 없음: {it['chapter']} ({it['c']['name']} {tc(float(it['in']))})")
        out.append(it)
    return out


OPPOSITE = {("pan_left", "pan_right"), ("pan_right", "pan_left"),
            ("looking_left", "looking_right"), ("looking_right", "looking_left")}


def clash(a, b):
    return (tag(a, "motion"), tag(b, "motion")) in OPPOSITE or (tag(a, "gaze"), tag(b, "gaze")) in OPPOSITE


def fix_direction(items, reorder=True):
    """180도 법칙: 이웃 컷의 이동/시선 방향이 반대면, 뒤 컷이 움직여도 되는 B-roll일 때 2컷 안의 다른 B-roll과 자리를 바꾼다.
    reorder=False(시간순 프리셋)면 순서를 바꾸지 않고 cut_list 비고에 '방향 충돌'로만 남긴다 — 촬영 시간이 거꾸로 가지 않게."""
    movable = lambda it: it["vol"] <= -60 and not it["chapter"] and not it["split"]
    if not reorder:
        for a, b_ in zip(items, items[1:]):
            if clash(a, b_):
                b_["auto"] = "방향 충돌(180도) — 순서는 그대로, EDL에서 확인"
        left = sum(clash(a, b_) for a, b_ in zip(items, items[1:]))
        if left:
            print(f"  ! 방향 충돌 {left}곳 (시간순 프리셋이라 자리를 바꾸지 않음 — cut_list 비고 참고)")
        return
    for i in range(len(items) - 1):
        if not clash(items[i], items[i + 1]) or not movable(items[i + 1]):
            continue
        for j in (i + 2, i + 3):
            if j < len(items) and movable(items[j]) and not clash(items[i], items[j]) \
                    and not any(x["chapter"] for x in items[i + 1:j + 1]):
                items[i + 1], items[j] = items[j], items[i + 1]
                items[i + 1]["auto"] = items[j]["auto"] = "자동 자리 바꿈(180도)"
                break
    left = sum(clash(a, b) for a, b in zip(items, items[1:]))
    if left:
        print(f"  ! 방향 충돌 {left}곳은 대화 순서 때문에 그대로 둠")


def split_edits(items, j_sec, l_sec):
    """J/L컷: A-roll(현장음)과 B-roll 경계에서 화면 경계만 옮기고 소리는 제자리 → 소리가 화면보다 먼저/늦게."""
    lim = lambda it: (it["seg"][0], it["seg"][1]) if it["seg"] else (0, it["c"]["duration"])
    for a, b in zip(items, items[1:]):
        if a["rate"] != 1 or b["rate"] != 1 or a["split"] or b["split"] or a.get("preview") or b.get("preview"):
            continue  # 미리보기는 음악만 (현장음이 새어 들지 않게)
        if a["vol"] > -60 >= b["vol"]:    # L컷: 대화 마지막 l초를 다음 풍경 화면이 덮음
            n = frames(l_sec)
            if a["dur"] - n >= frames(1.5) and b["in"] - n * FRAME >= lim(b)[0]:
                a["dur"] -= n
                a["tail"] += n
                b["in"] -= n * FRAME
                b["dur"] += n
        elif b["vol"] > -60 >= a["vol"]:  # J컷: 풍경이 끝나기 j초 전부터 다음 대화 소리
            n = frames(j_sec)
            if b["dur"] - n >= frames(1.5) and src_out(a) + n * FRAME <= lim(a)[1]:
                a["dur"] += n
                b["in"] += n * FRAME
                b["dur"] -= n
                b["lead"] += n


def phash_at(c, t):
    h, fps = c.get("phash"), c.get("phash_fps", 4)
    if not h:
        return None
    i = max(0, min(int(t * fps), len(h) // 16 - 1))
    return int(h[16 * i:16 * i + 16], 16)


def is_jump(a, b):
    """같은 클립에서 중간을 잘라내 붙였는데 구도가 거의 같음(30도 법칙 위반)."""
    if a["c"]["id"] != b["c"]["id"] or a["split"] or b["split"] or b["in"] <= src_out(a) + Fraction(1, 10) \
            or a.get("preview") or b.get("preview"):
        return False
    h1, h2 = phash_at(a["c"], float(src_out(a)) - 0.1), phash_at(b["c"], float(b["in"]) + 0.1)
    return h1 is not None and h2 is not None and bin(h1 ^ h2).count("1") <= JUMP_HAMMING


def order_check(items, chronological):
    """빌드 전 검사(EDL 컷 기준) → 문제 목록. 시간순 프리셋에서 촬영 시각이 거꾸로 가는 곳(1초 이상),
    그리고 같은 구도가 두 번 나오는 곳(이어 붙인 같은 클립 대화 조각은 제외, 둘 중 하나는 B-roll, 촬영 10분 안, pHash 비슷).
    오프닝 미리보기 컷은 검사하지 않는다(여행 전체에서 고른 장면)."""
    out, mids = [], []
    items = [it for it in items if not it.get("preview") and not it.get("opening")]  # 미리보기·오프닝은 시간순 검사 예외
    for k, it in enumerate(items):
        mid = float(it["in"] + it["dur"] * FRAME * it["rate"] / 2)
        mids.append((abs_time(it["c"], float(it["in"])), phash_at(it["c"], mid)))
    # 설정 컷("establish": 장소 외관·전경) 및 FCP B-roll 선행 구성("broll_lead", A-04)은 본 영상 앞에 와도 됨 → 순서 검사에서 빼고 따로 확인
    main = [k for k, it in enumerate(items) if not it.get("establish") and not it.get("broll_lead")]
    for a, b_ in zip(main, main[1:]):
        if chronological and mids[b_][0] < mids[a][0] - 1:
            out.append(f"시간 역행: #{items[a]['n']} {items[a]['c']['name']} {tc(float(items[a]['in']))} → "
                       f"#{items[b_]['n']} {items[b_]['c']['name']} {tc(float(items[b_]['in']))}")
    for k, it in enumerate(items):
        nxt = next((j for j in main if j > k), None)
        prv = next((j for j in reversed(main) if j < k), None)
        lo = mids[prv][0] - 1 if prv is not None else float("-inf")
        if it.get("establish") and nxt is not None and not lo <= mids[k][0] <= mids[nxt][0] + ESTABLISH_LATE:
            out.append(f"설정 컷이 그 장소 도착 {ESTABLISH_LATE // 60}분 안에 찍은 것이 아님: #{it['n']} {it['c']['name']} → #{items[nxt]['n']}")
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            a, b_ = items[i], items[j]
            if abs(mids[i][0] - mids[j][0]) > 600 or (a["vol"] > -60 and b_["vol"] > -60):
                continue
            if a["c"]["id"] == b_["c"]["id"] and abs(float(b_["in"] - src_out(a))) < 0.2:
                continue  # 이어 붙인 조각
            h1, h2 = mids[i][1], mids[j][1]
            if h1 is not None and h2 is not None and bin(h1 ^ h2).count("1") <= JUMP_HAMMING:
                out.append(f"같은 구도 반복: #{a['n']} {a['c']['name']} {tc(float(a['in']))} ↔ #{b_['n']} {b_['c']['name']} {tc(float(b_['in']))}")
    return out


def cover_layers(items):
    """EDL "cover": 대사는 좋은데 화면이 아쉬운 컷 — 소리는 그대로, 화면만 다른 컷(같은 장소·시간대 B-roll)으로 덮음.
    → 컷어웨이 레이어(lane 2, 화면만). 덮는 길이는 그 컷의 화면 길이 전체"""
    out = []
    for it, pos in zip(items, positions(items)):
        if it.get("cover"):
            cc, s = it["cover"]
            if s + float(it["dur"] * FRAME) > cc["duration"] + 0.05:
                raise SystemExit(f"#{it['n']} cover가 원본 길이를 넘음: {cc['name']} {s}초 + {float(it['dur'] * FRAME):.1f}초")
            out.append({"kind": "clip", "lane": LANE["cutaway"], "t": pos, "d": it["dur"], "c": cc,
                        "in": Fraction(s).limit_denominator(100000), "name": f"화면 덮기 {cc['name']}"})
            it["auto"] = (it.get("auto", "") + f" 화면 덮기 {cc['name']} {tc(s)}").strip()
    return out


def framing_check(items):
    """다른 클립이라도 앞 컷 끝과 뒷 컷 시작의 구도가 거의 같으면(삼각대로 같은 자리) → 문제 목록 (빌드 전 멈춤)."""
    out = []
    for a, b_ in zip(items, items[1:]):
        if a["c"]["id"] == b_["c"]["id"] or a.get("preview") or b_.get("preview"):
            continue  # 같은 클립 조각은 점프컷 보정이 처리
        ta = framecheck.cut_times(float(a["in"]), float(src_out(a)))[2]
        tb = framecheck.cut_times(float(b_["in"]), float(src_out(b_)))[0]
        same, s = framecheck.same_framing(framecheck.frame(a["c"], ta), framecheck.frame(b_["c"], tb))
        if same:
            out.append(f"같은 화각 연속({s:.2f}): #{a['n']} {a['c']['name']} → #{b_['n']} {b_['c']['name']}")
    return out


def match_exposure(items, window=2):
    """하얗게 날아가거나 너무 어두운 컷(Log 아닌 파일)을 앞뒤 컷 밝기(중앙값)에 맞춤 → it["expo"](eq brightness). → 맞춘 컷 수"""
    br = [float(np.median([s["bright"] for s in framecheck.cut_stats(it["c"], float(it["in"]), float(src_out(it)))]))
          for it in items]
    n = 0
    for k, it in enumerate(items):
        ref = float(np.median([br[j] for j in range(max(0, k - window), min(len(items), k + window + 1)) if j != k] or [br[k]]))
        bad = br[k] > framecheck.BRIGHT or br[k] < framecheck.DARK
        if not it["c"].get("is_log") and not it.get("fcp_color") and bad and abs(ref - br[k]) > 30:
            it["expo"] = float(np.clip((ref - br[k]) / 255 * 0.8, -0.15, 0.15))
            it["auto"] = (it.get("auto", "") + f" 밝기 맞춤 {it['expo']:+.2f}").strip()
            n += 1
    return n


def fix_jumps(items, clips, used):
    """점프컷 → 경계에 현장 B-roll 컷어웨이(lane 2, 화면만), 후보가 없으면 뒤 컷을 1.15배 펀치인. → 레이어 목록"""
    layers, pos = [], positions(items)
    for i in range(len(items) - 1):
        a, b = items[i], items[i + 1]
        if not is_jump(a, b):
            continue
        hit = broll_near(clips, a["c"], float(src_out(a)), used, float(CUT_LEN), ("Wide", "Close-up"), faceless=True,
                         near=CUTAWAY_NEAR)
        if hit:
            cc, s = hit
            half = frames(CUT_LEN) // 2
            t0 = max(pos[i + 1] - half, pos[i])
            t1 = min(pos[i + 1] + half, pos[i + 1] + b["dur"])
            layers.append({"kind": "clip", "lane": LANE["cutaway"], "t": t0, "d": t1 - t0, "c": cc,
                           "in": Fraction(s).limit_denominator(100000), "name": f"컷어웨이 {a['reason']}"})
            b["auto"] = f"자동 컷어웨이 {cc['name']} {tc(s)}"
            used.setdefault(cc["id"], []).append((s, s + float(CUT_LEN)))
        else:
            b["punch"] = PUNCH
    return layers


# ---------------------------------------------------------------- 모션그래픽 레이어

def letterbox_h(W, H, ratio):
    """레터박스 바 하나의 높이(화면 높이 비율)."""
    return max(0.0, (1 - W / H / ratio) / 2)


def polaroid_boxes(n, W, H, lb):
    """분할 화면 창 n개 [(cx, cy, w, h)]: 화면 높이 단위, 화면 중심 기준, y는 위쪽 +. 9:16 창 + 폴라로이드 여백."""
    h = (1 - 2 * lb) * 0.72
    w, border, chin, gap = h * 9 / 16, 0.018, 0.06, 0.05
    card = w + 2 * border
    x0 = -(n * card + (n - 1) * gap) / 2 + card / 2
    cy = (chin - border) / 2  # 아래 여백이 더 두꺼우니 창을 살짝 올려 카드 전체를 가운데로
    return [(x0 + k * (card + gap), cy, w, h) for k in range(n)]


def gfx_images(W, H, p, d):
    """FCPXML과 프리뷰가 같이 쓰는 PNG(d 폴더): 레터박스, 폴라로이드 프레임(2/3장), 화이트 플래시, 웜 글로우."""
    d.mkdir(parents=True, exist_ok=True)
    out = {}
    lb = letterbox_h(W, H, p["letterbox"]) if p.get("letterbox") else 0.0
    if lb:
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        dr.rectangle([0, 0, W, round(lb * H) - 1], fill=(0, 0, 0, 255))
        dr.rectangle([0, H - round(lb * H), W, H], fill=(0, 0, 0, 255))
        out["letterbox"] = d / f"letterbox_{W}x{H}.png"
        im.save(out["letterbox"])
    for n in (2, 3):
        im = Image.new("RGBA", (W, H), (0, 0, 0, 150))  # 배경 화면을 어둡게
        dr = ImageDraw.Draw(im)
        for cx, cy, w, h in polaroid_boxes(n, W, H, lb):
            x, y = W / 2 + (cx - w / 2) * H, H / 2 - (cy + h / 2) * H
            dr.rectangle([x - 0.018 * H, y - 0.018 * H, x + (w + 0.018) * H, y + (h + 0.06) * H], fill=(250, 248, 242, 255))
            dr.rectangle([x, y, x + w * H, y + h * H], fill=(0, 0, 0, 0))
        out[f"polaroid{n}"] = d / f"polaroid{n}_{W}x{H}.png"
        im.save(out[f"polaroid{n}"])
    out["flash_white"] = d / f"flash_white_{W}x{H}.png"
    Image.new("RGBA", (W, H), (255, 255, 255, 255)).save(out["flash_white"])
    yy, xx = np.mgrid[0:H, 0:W]
    r = np.hypot((xx - W / 2) / (W / 2), (yy - H / 2) / (H / 2)) / np.sqrt(2)
    glow = np.zeros((H, W, 4), np.uint8)
    glow[..., :3] = (255, 196, 128)
    glow[..., 3] = (255 * np.clip(1 - r, 0, 1) ** 0.7).astype(np.uint8)  # 가운데가 밝게 번짐
    out["flash_warm"] = d / f"flash_warm_{W}x{H}.png"
    Image.fromarray(glow).save(out["flash_warm"])
    return out


def motion_layers(p, items, total, W, H, gfx):
    """프리셋 연출 레이어: 레터박스(전체), 분할 화면 패널+폴라로이드 프레임, 챕터 전환 플래시. 켄 번즈 표시도 여기서."""
    layers, pos = [], positions(items)
    if p.get("letterbox"):
        layers.append({"kind": "image", "lane": LANE["letterbox"], "t": 0, "d": total, "path": gfx["letterbox"],
                       "name": "Letterbox 2.35"})
    lb = letterbox_h(W, H, p["letterbox"]) if p.get("letterbox") else 0.0
    flashes = 0
    for i, it in enumerate(items):
        if it["split"]:
            panels = [{"c": it["c"], "in": it["in"]}] + it["split"]
            for k, (pnl, box) in enumerate(zip(panels, polaroid_boxes(len(panels), W, H, lb))):
                if pnl["in"] + it["dur"] * FRAME > pnl["c"]["duration"]:
                    raise SystemExit(f"분할 화면 패널 원본이 짧음: {pnl['c']['name']} {pnl['in']}")
                layers.append({"kind": "clip", "lane": 1 + k, "t": pos[i], "d": it["dur"], "c": pnl["c"],
                               "in": pnl["in"], "box": box, "name": f"분할 {k + 1}"})
            layers.append({"kind": "image", "lane": LANE["frame"], "t": pos[i], "d": it["dur"],
                           "path": gfx[f"polaroid{len(panels)}"], "name": "Polaroid frame"})
        elif p.get("ken_burns") and not it["punch"] and tag(it, "motion") == "static":
            it["kb"] = p["ken_burns"]
        if (p.get("chapter_flash") and it["chapter"] or it.get("flash")) and i:  # EDL 컷 "flash": 후렴 히트 등
            up, down, peak = FLASH
            t = max(pos[i] - frames(up), 0)
            layers.append({"kind": "image", "lane": LANE["flash"], "t": t, "d": frames(up + down),
                           "path": gfx["flash_warm" if flashes % 2 else "flash_white"],
                           "fade": (up, peak, down), "name": "Warm glow" if flashes % 2 else "White flash"})
            flashes += 1
    return layers


# ---------------------------------------------------------------- 오디오

def beats_for(path):
    """곡의 비트(초) — 처음 쓸 때만 전체 곡을 분석해 workspace/beat_grid.json에 캐시 (라이브러리 전체를 미리 분석하지 않음)."""
    import librosa
    cache_path = WS / "beat_grid.json"
    grid = load_json(cache_path, {})
    key = unicodedata.normalize("NFC", path.name)
    st = path.stat()
    sig_ = f"{st.st_size}-{int(st.st_mtime)}"
    if grid.get(key, {}).get("key") != sig_:
        print(f"  비트 분석 {path.name}", flush=True)
        y = np.frombuffer(ffmpeg(["-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "22050", "-f", "f32le", "-"],
                                 binary=True, label=f"비트 분석 {path.name}").stdout, np.float32)
        _, fr = librosa.beat.beat_track(y=y, sr=22050) if len(y) else (0, [])
        grid[key] = {"key": sig_, "beats": [round(float(b), 3) for b in librosa.frames_to_time(fr, sr=22050)]}
        cache_path.write_text(json.dumps(grid))
    return grid[key]["beats"]


def quiet_time(t, speech, lo, hi, w):
    """[lo, hi] 안에서 t에 가장 가까운 시각 x — [x-w/2, x+w/2]가 대사(현장음) 구간과 겹치지 않는 곳. 없으면 None."""
    cands = {t, lo, hi} | {s - w / 2 for s, _ in speech} | {e + w / 2 for _, e in speech}
    for x in sorted(cands, key=lambda x: abs(x - t)):
        if lo <= x <= hi and all(e <= x - w / 2 or s >= x + w / 2 for s, e in speech):
            return x
    return None


def track_fades(tracks, k, T, fade=None):
    """곡 k의 (페이드인, 페이드아웃) 초. 들어올 때: 앞 곡과 겹치면 크로스페이드 BGM_XF, 현장음 뒤면 MUSIC_IN,
    영상 처음이면 프리셋 fade. 나갈 때: 다음 곡과 겹치면 BGM_XF, 영상 끝까지면 None(끝 페이드는 따로), 그 밖(음악 블록 끝) BLOCK_OUT."""
    path, _, d, at = tracks[k]
    fin = BGM_XF if k and tracks[k - 1][3] + tracks[k - 1][2] > at else MUSIC_IN if at > 0 else (fade["in"] if fade else 0)
    if k + 1 < len(tracks) and tracks[k + 1][3] < at + d:
        fout = BGM_XF
    elif at + d >= T - FRAME:
        fout = None
    else:
        fout = BLOCK_OUT
    fout = TRACK_FADE_OUT.get((str(path), at), fout)  # 오프닝 이음새에서 정한 페이드
    return min(fin, d / 2), (min(fout, d / 2) if fout is not None else None)


TRACK_FADE_OUT = {}  # {(곡 경로, 타임라인 시작초): 페이드아웃초} — join_opening이 채움


def music_blocks(items):
    """음악 블록: "music": true 컷이 이어진 구간 → [[첫 인덱스, 끝 인덱스+1]] (미리보기 제외)."""
    out = []
    for i, it in enumerate(items):
        if it.get("music") and not it.get("preview"):
            if out and out[-1][1] == i:
                out[-1][1] = i + 1
            else:
                out.append([i, i + 1])
    return out


def block_song_check(edl, items, tracks):
    """음악 블록 모드: 블록마다 들어간 곡이 그 블록 촬영 날짜의 곡(맨 위 bgm 리스트의 날짜 순서)인지 → 문제 목록."""
    names = edl.get("bgm") or []
    names = [names] if isinstance(names, str) else names
    days = list(dict.fromkeys(shoot_day(it) for it in items if not it.get("preview")))
    pos, out = positions(items), []
    for a, b_ in music_blocks(items):
        first = items[a]
        want = first["bgm"] or (names[min(days.index(shoot_day(first)), len(names) - 1)] if names else None)
        S, E = pos[a] * FRAME, (pos[b_ - 1] + items[b_ - 1]["dur"]) * FRAME
        got = [t[0] for t in tracks if S <= t[3] < E]
        if want and got and any(Path(g).name != Path(want).name for g in got):
            out.append(f"#{first['n']} 음악 블록({shoot_day(first)}) 곡이 그 날짜 곡이 아님: {Path(got[0]).name} ≠ {Path(want).name}")
    return out


def live_ranges(items, skip=()):
    """현장음 구간(타임라인 초, 병합 없음). skip: 뺄 컷 인덱스(음악 블록 안 짧은 감탄 등)."""
    out = []
    for i, (it, pos) in enumerate(zip(items, positions(items))):
        if it["vol"] > -60 and i not in skip:
            _, a_pos, a_len = audio_span(it, pos)
            out.append((max(a_pos * FRAME, Fraction(0)), (a_pos + a_len) * FRAME))
    return out


def fade_overlaps(tracks, speech, T):
    """음악 페이드(들어옴·나감)가 대사(현장음 구간)와 겹치는 곳 → ["시작~끝초 곡"]. 영상 처음·끝 페이드는 제외."""
    out = []
    for k, (path, _, d, at) in enumerate(tracks):
        fin, fout = track_fades(tracks, k, T)
        wins = ([(at, at + fin)] if fin and at > 0 else []) + ([(at + d - fout, at + d)] if fout else [])
        for a, b in wins:
            if any(s < b and a < e for s, e in speech):
                out.append(f"{float(a):.1f}~{float(b):.1f}초 {path.name}")
    return out


def song_end(path, start, longest=FIT_MAX):
    """fit_to_bgm에서 긴 곡을 끝낼 곳(곡 안 초): 곡 시작 뒤 120초~longest초 사이 마디 경계 중 앞뒤 소리가 가장 작은 곳.
    shortcut: 후렴을 따로 찾지 않고 '소리가 잦아드는 마디 경계'를 후렴 뒤 자연스러운 지점으로 봄"""
    env = bgm_library.envelope(path)
    bars = [b for b in beats_for(path)[::4] if 120 <= b - start <= longest]
    if not bars or not len(env):
        return start + longest
    level = lambda b: float(np.mean(env[max(int((b - 0.3) * 10), 0):int((b + 0.5) * 10) + 1]))
    return min(bars, key=level)


def bgm_tracks(edl, items, grid=None, speech=(), preview=None):
    """곡 구간: EDL 맨 위 bgm(문자열/리스트 = 재생 목록, 영상 처음부터) + 컷의 "bgm"(그 컷부터 다른 곡, 챕터 단위).
    곡은 길이에 맞춰 자르지 않고 끝까지 흐르다 다음 곡으로 BGM_XF초 크로스페이드(리스트 끝이면 같은 곡 반복).
    곡이 바뀌는 지점(곡 끝·챕터 경계)은 대사(speech, 타임라인 초 구간) 한가운데가 아니게 가까운 조용한 곳으로 옮긴다.
    preview(preview_plan 결과)가 있으면 미리보기 곡이 미리보기 끝까지 흐르고 BGM_XF초 동안 줄어들며(타이틀 위),
    본편 재생 목록은 미리보기 끝 + music_delay초(현장음만)에 MUSIC_IN초 페이드인. EDL "music_delay"는 미리보기가 없어도 씀.
    EDL "music": "blocks"(vlog 기본)면 재생 목록 대신 음악 블록("music": true 컷이 이어진 곳)에만 곡을 넣는다(날짜마다 한 곡, 블록마다 다른 소절).
    → 트랙 [(경로, 파일 내 시작초, 길이초, 타임라인 시작초)], 타임라인 비트, 마디 첫 박"""
    names = edl.get("bgm") or []
    names = [names] if isinstance(names, str) else names
    pos, total = positions(items), sum(it["dur"] for it in items) * FRAME
    tracks, beats, bars, durs, heads = [], [], [], {}, {}
    S0 = Fraction(0)
    if preview:
        P = preview["end"] * FRAME
        if preview["path"]:
            path, st = preview["path"], preview["start"]
            bt = [Fraction(b).limit_denominator(48000) - st for b in beats_for(path) if st <= b < st + P + BGM_XF]
            tracks.append((path, st, min(P + BGM_XF, total), Fraction(0)))
            beats += bt
            bars += bt[::4]
        S0 = P + Fraction(edl.get("music_delay", MUSIC_DELAY))
    elif edl.get("music_delay"):
        S0 = Fraction(edl["music_delay"])
    lib = bgm_library.load(bgm_library.LIB, {})

    def load_song(name):
        """없는 곡·깨진 곡·너무 짧은 곡은 경고하고 None → 작업은 계속"""
        try:
            path = bgm_path(name)
        except SystemExit as e:
            warn(f"BGM 건너뜀: {e}")
            return None
        if path not in durs:  # 라이브러리에 기록된 실제 곡 구간(앞뒤 무음·잡음 제외)만 씀. 원본 파일은 그대로
            e_ = lib.get(bgm_library.rel(path), {})
            end_ = (edl.get("bgm_end") if names and name == names[0] else None) or e_.get("end") or duration(path)
            durs[path] = Fraction(end_).limit_denominator(48000)
            heads[path] = Fraction(e_.get("start") or 0).limit_denominator(48000)
        if durs[path] - heads[path] < MIN_BGM:
            warn(f"BGM 건너뜀(길이 {float(durs[path]):.1f}초 — 읽을 수 없거나 {MIN_BGM}초 미만): {path.name}")
            return None
        return path

    if edl.get("music") == "blocks":
        cursor = {tracks[0][0]: tracks[0][1] + tracks[0][2]} if tracks else {}  # 미리보기에 쓴 소절 다음부터
        days = list(dict.fromkeys(shoot_day(it) for it in items if not it.get("preview")))
        live = live_ranges(items, skip={i for a, b in music_blocks(items) for i in range(a, b)})
        for a, b in music_blocks(items):
            first = items[a]
            name = first["bgm"] or (names[min(days.index(shoot_day(first)), len(names) - 1)] if names else None)
            path = load_song(name) if name else None
            if path is None:
                warn(f"#{first['n']} 음악 블록에 쓸 곡이 없어 음악 없이 (EDL bgm: 날짜마다 한 곡)")
                continue
            S, E = pos[a] * FRAME, (pos[b - 1] + items[b - 1]["dur"]) * FRAME
            mid = (S + E) / 2  # 블록 밖 대사: 앞쪽에 걸치면 그 뒤에 들어오고, 뒤쪽에 걸치면 그 전에 다 빠짐
            s0 = max([S] + [y for x, y in live if x < mid and y > S])
            e0 = min([E] + [x for x, y in live if mid <= x < E])
            if e0 - s0 < 2:
                warn(f"#{first['n']} 음악 블록이 앞뒤 대사 사이에 들어갈 자리가 없어 음악 없이")
                continue
            want = Fraction(first["bgm_start"]) if first.get("bgm_start") is not None else cursor.get(path)
            if want is None:
                start = heads[path]  # 곡을 처음 쓸 때는 곡의 처음부터
            else:  # 그다음은 다른 소절: want 뒤 첫 마디 경계
                start = next((Fraction(x).limit_denominator(48000) for x in beats_for(path)[::4] if x >= want), want)
            d = e0 - s0
            if start + d > durs[path]:
                start = heads[path]
            # 노래 가사가 단어 중간에 끊기지 않게: 곡 안에서 마디 경계에서 끝남(페이드아웃이 마디 끝에서 0). 블록이 2마디도 안 되면 그대로
            ends = [x for x in beats_for(path)[::4] if start + 2 <= x <= start + d]
            if ends:
                d = Fraction(max(ends)).limit_denominator(48000) - start
            bt = [s0 + Fraction(x).limit_denominator(48000) - start for x in beats_for(path) if start <= x < start + d]
            beats += bt
            bars += bt[::4]
            tracks.append((path, start, min(d, durs[path] - start), s0))
            cursor[path] = start + d
        return tracks, beats, bars
    parts = ([(S0, names)] if names else []) + \
        [(pos[i] * FRAME, [it["bgm"]]) for i, it in enumerate(items) if it["bgm"] and pos[i] * FRAME > S0]
    speech = [(Fraction(a), Fraction(b)) for a, b in speech]
    # 챕터 경계의 곡 바뀜도 대사 없는 곳으로 (±20초)
    bnd = [S if k == 0 else (quiet_time(S, speech, S - 20, S + 20, BGM_XF) or S) for k, (S, _) in enumerate(parts)]
    for k, (S, songs) in enumerate(parts):
        E = bnd[k + 1] + BGM_XF / 2 if k + 1 < len(parts) else total
        at, n = (bnd[k] - BGM_XF / 2 if k else S), 0
        usable = [x for x in map(load_song, songs) if x]
        if not usable:
            warn(f"{float(S):.0f}초부터 쓸 수 있는 BGM이 없어 BGM 없이 진행")
            continue
        while at < E:
            path = usable[min(n, len(usable) - 1)]
            start = (Fraction(edl["bgm_start"]).limit_denominator(48000)  # EDL에서 정한 시작이 우선
                     if k == 0 and n == 0 and edl.get("bgm_start") else heads[path])
            if durs[path] - start < MIN_BGM:
                warn(f"bgm_start {float(start)}초가 곡 길이에 비해 커서 곡 시작부터 재생: {path.name}")
                start = heads[path]
            d = min(durs[path] - start, E - at)
            if at + d < E and speech:  # 곡이 자연스럽게 끝나는 곳이 대사 중이면 조금 앞당겨 조용한 곳에서 넘김
                x = quiet_time(at + d - BGM_XF / 2, speech, max(at + MIN_BGM, at + d - QUIET_SEARCH), at + d - BGM_XF / 2,
                               BGM_XF)
                if x is not None:
                    d = x + BGM_XF / 2 - at
            bt = [at + Fraction(b).limit_denominator(48000) - start for b in beats_for(path) if start <= b < start + d]
            beats += bt
            bars += bt[::4]  # shortcut: 4/4박, 곡 구간의 첫 박을 마디 첫 박으로 봄
            tracks.append((path, start, d, at))
            at, n = at + d - BGM_XF, n + 1
            if at + BGM_XF >= E:
                break
    return tracks, beats, bars


def snap_to_beats(items, beats, cut_min, cut_max):
    """각 컷의 끝점을 컷 길이 범위 안에서 가장 가까운 비트로 이동."""
    beat_f = [frames(b) for b in beats]
    pos = 0
    for it in items:
        lo, hi = pos + frames(cut_min), pos + min(frames(cut_max), max_dur(it))
        cands = [b for b in beat_f if lo <= b <= hi]
        if cands:
            it["dur"] = min(cands, key=lambda b: abs(b - pos - it["dur"])) - pos
        pos += it["dur"]


def snap_music_cuts(items, beats, bars=(), tol=Fraction(3, 4), min_len=Fraction(3, 2)):
    """앞뒤 컷 모두 현장음이 없는(음악만 나오는) 컷 지점을 ±tol초 안의 박으로 옮김 — 마디 첫 박(bars)이 있으면 그쪽 우선(R8).
    미리보기 끝(마디에 맞춘 자리)은 옮기지 않음. → 옮긴 컷 수"""
    beat_f, bar_f, pos, n = sorted({frames(b) for b in beats}), sorted({frames(b) for b in bars}), 0, 0
    for i, it in enumerate(items):
        end = pos + it["dur"]
        if i + 1 < len(items) and it["vol"] <= -60 and items[i + 1]["vol"] <= -60 \
                and not (it.get("preview") and not items[i + 1].get("preview")):
            near = lambda grid: [b for b in grid if abs(b - end) <= frames(tol) and frames(min_len) <= b - pos <= max_dur(it)]
            cands = near(bar_f) or near(beat_f)
            if cands:
                it["dur"] = min(cands, key=lambda b: abs(b - end)) - pos
                n += 1
        pos += it["dur"]
    return n


def audio_span(it, pos):
    """현장음 구간: (원본 시작초, 타임라인 시작 프레임, 길이 프레임). J/L컷이면 화면보다 넓음."""
    return it["in"] - it["lead"] * FRAME * it["rate"], pos - it["lead"], it["dur"] + it["lead"] + it["tail"]


SUB_LOG = []  # 이번 빌드의 사전 교정·환청 제거 기록 (빌드 로그용)


def classify_audio(x, sr=16000):
    """대본 구간 소리 → 'music' | 'silence' | None(말소리).
    말은 음절 사이 쉼이 많고(쉼 비율 0.3 이상) 3~8Hz로 출렁인다. 음악은 소리가 이어짐(쉼 비율 0.05 미만).
    shortcut: 실측 몇 개(말 0.30~0.37, 음악 0.01~0.04)로 정한 규칙. 틀려도 버린 자막은 subtitle_review.md에 남는다."""
    hop = sr // 100
    if len(x) < sr // 2:
        return None
    env = np.sqrt(np.mean(x[:len(x) // hop * hop].reshape(-1, hop) ** 2, 1)) + 1e-9
    if 20 * np.log10(env.mean()) < -50:
        return "silence"
    pauses = float(np.mean(env < 0.5 * env.mean()))
    spec = np.abs(np.fft.rfft(env - env.mean())) ** 2
    f = np.fft.rfftfreq(len(env), 1 / 100)
    syllable = spec[(f >= 3) & (f <= 8)].sum() / (spec[(f >= 0.5) & (f <= 20)].sum() + 1e-12)
    return "music" if pauses < 0.15 and syllable < 0.35 else None


def audio_kind(c):
    """subs.segments에 넘길 판정 함수 (환청 문구 구간만 원본 소리를 조금 읽음, 결과는 캐시)."""
    path = CACHE / "audio_kind.json"

    def f(s):
        known = load_json(path, {})
        k = f"{c['id']}@{s['start']:.2f}"
        if k not in known:
            a = max(0.0, s["start"] - 0.3)
            r = ffmpeg(["-v", "error", "-ss", f"{a:.3f}", "-t", f"{s['end'] - a + 0.3:.3f}", "-i", media(c),
                        "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], binary=True, check=False)
            known[k] = classify_audio(np.frombuffer(r.stdout, np.float32))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(known))
        return known[k]
    return f


def speech_segments(items, meta=False):
    """현장음이 살아있는 컷의 대본 → 타임라인 초 [(s, e, text)] (소리 구간으로 잘림).
    대본은 subs.segments(): 사용자 SRT 수정 > glossary 교정, 환청은 음악·무음 구간에서만 뺌.
    meta=True면 (남긴 것 [(s, e, text, clip_id, 대본 키, 확인 필요 이유)], 버린 것 [(s, e, text, clip_id, 대본 키, 이유)])."""
    out, gone, cache = [], [], {}
    for it, pos in zip(items, positions(items)):
        if it["vol"] > -60:
            cid = it["c"]["id"]
            if cid not in cache:
                dropped = []
                cache[cid] = (subs.segments(cid, log=SUB_LOG, music=audio_kind(it["c"]), dropped=dropped), dropped)
            a_in, a_pos, a_len = audio_span(it, pos)
            a, b, base = float(a_in), float(a_in + a_len * FRAME * it["rate"]), float(a_pos * FRAME)
            for rows, segs, extra in ((out, cache[cid][0], "check"), (gone, cache[cid][1], "why")):
                for s in segs:
                    if s["end"] > a and s["start"] < b:
                        ws = [w for w in s.get("words", []) if w[1] > a and w[0] < b]
                        st = max(a, ws[0][0] - 0.15) if ws else max(s["start"], a)
                        en = min(b, max(ws[-1][1] + 0.05, st + 0.2)) if ws else min(s["end"], b)
                        row = (base + (st - a) / float(it["rate"]),
                               base + (en - a) / float(it["rate"]), s["text"])
                        rows.append(row + (cid, f"{s['start']:.2f}", s.get(extra)) if meta else row)
    return (out, gone) if meta else out


def aroll_ranges(items):
    """현장음 구간(A-roll, J/L 포함) → 타임라인 초 [(s, e)] (BGM 덕킹용). 램프끼리 겹치지 않게 가까우면 병합."""
    out = []
    for it, pos in zip(items, positions(items)):
        if it["vol"] > -60:
            _, a_pos, a_len = audio_span(it, pos)
            s, e = a_pos * FRAME, (a_pos + a_len) * FRAME
            if out and s - out[-1][1] < DUCK_IN + DUCK_OUT + DUCK_HOLD:
                out[-1][1] = max(out[-1][1], e)
            else:
                out.append([max(s, Fraction(0)), e])
    return out


def sfx_file(kind):
    """sfx/{종류}/ 의 사용자 파일 우선, 없으면 기본음 합성."""
    if kind not in SFX_SYNTH:
        raise SystemExit(f"알 수 없는 효과음 종류: {kind} (가능: {', '.join(SFX_SYNTH)})")
    name, expr = SFX_SYNTH[kind]
    files = sorted(f for f in (SFX_DIR / kind).glob("*") if f.suffix.lower() in (".wav", ".mp3", ".m4a", ".aif", ".aiff"))
    own = [f for f in files if f.stem != name and duration(f) > 0]  # 깨진 사용자 파일은 무시하고 기본음
    if own:
        return own[0]
    path = SFX_DIR / kind / f"{name}.wav"
    if not path.exists():
        run(["-y", "-v", "error", "-f", "lavfi", "-i", expr, "-ac", "2", "-ar", "48000", str(path)])
    return path


def sfx_events(p, items, titles):
    """[(타임라인 시작초, 파일, 길이초)]: 챕터 전환 transition(컷 지점이 소리 한가운데), 장소/중앙 타이틀 text_pop,
    EDL에서 "sfx"를 지정한 컷. 프리셋에 sfx_volume_db가 없으면 효과음 없음."""
    if p.get("sfx_volume_db") is None:
        return []
    ev = []
    for i, (it, pos) in enumerate(zip(items, positions(items))):
        if it["chapter"] and i:
            ev.append((pos * FRAME, "transition"))
        if it["sfx"]:
            ev.append((pos * FRAME, it["sfx"]))
    ev += [(Fraction(s).limit_denominator(1000), "text_pop") for s, _, _, kind in titles if not is_sub(kind)]
    out = []
    for t, kind in sorted(ev):
        path = sfx_file(kind)
        d = Fraction(duration(path)).limit_denominator(48000)
        if d <= 0:
            warn(f"효과음 건너뜀(읽을 수 없거나 길이 0): {path}")
            continue
        out.append((max(t - (d / 2 if kind == "transition" else 0), Fraction(0)), path, d))
    return out


# ---------------------------------------------------------------- 자막/타이틀

def is_sub(kind):
    return str(kind).startswith("sub")


def sub_pos(kind):
    """A-03: 자막 위치(FCP 좌표 %). 기본 '0 -38', 화자 구분('sub:left' / 'sub:right') 또는 FCP 사용자 지정('sub:X Y')."""
    if kind == "sub:left":
        return "-22 -38"
    if kind == "sub:right":
        return "22 -38"
    if str(kind).startswith("sub:") and " " in str(kind)[4:]:
        return str(kind)[4:]
    return "0 -38"


def wrap(text, n=16):
    """R9: 한 줄 15자 안팎 — 그보다 긴 자막은 가운데에 가까운 공백에서 두 줄로."""
    if len(text) <= n or " " not in text:
        return text
    i = min((i for i, ch in enumerate(text) if ch == " "), key=lambda i: abs(i - len(text) // 2))
    return text[:i] + "\n" + text[i + 1:]


def title_events(p, edl, items, total):
    """[(시작초, 끝초, 문구, 'sub'|'center'|'place')]: 대본 자막 + 챕터 장소 타이틀 + 컷 "title"(하이라이트)
    + 시작/끝 중앙 타이틀(EDL titles로 덮어쓰기)."""
    ev = [(s, e, wrap(t), "sub") for s, e, t in speech_segments(items)] if p.get("subtitles") else []
    T = float(total * FRAME)
    for it, pos in zip(items, positions(items)):
        P = float(pos * FRAME)
        if it.get("chapter"):
            ev.append((P + 0.3, min(P + 3.3, T), it["chapter"], "place"))
        if it.get("title"):
            ev.append((P + 0.3, min(P + 4.0, T), it["title"], "center"))
    t = {**(p.get("titles") or {}), **(edl.get("titles") or {})}
    d = min(t.get("duration", 5), T / 2)
    P = float(sum(it["dur"] for it in items if it.get("preview")) * FRAME)  # 미리보기 → 타이틀 → 본편
    if t.get("open"):
        ev.append((P, min(P + d, T), t["open"], "center"))
    if t.get("close"):
        ev.append((T - d, T, t["close"], "center"))
    return ev


def write_srt(titles, path, items=None):
    """편집 타임라인 기준 대본 자막 → .srt (FCP/다빈치에 드래그해 자막 트랙으로 수정).
    items를 주면 *.map.json도 저장: 고친 SRT를 --srt로 넣으면 이 매핑으로 대본 문장 단위 수정이 된다."""
    def t(x):
        ms = round(x * 1000)
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    rows = [(s, e, text) for s, e, text, kind in titles if is_sub(kind)]
    path.write_text("".join(f"{i}\n{t(s)} --> {t(e)}\n{text}\n\n" for i, (s, e, text) in enumerate(rows, 1)))
    if items is not None:
        kept, gone = speech_segments(items, meta=True)  # kept는 title_events의 자막과 같은 순서
        path.with_suffix(".map.json").write_text(json.dumps(
            [{"start": round(s, 3), "end": round(e, 3), "text": text, "clip_id": cid, "seg": seg}
             for (s, e, text), (*_, cid, seg, _check) in zip(rows, kept)] +
            [{"start": round(s, 3), "end": round(e, 3), "text": text, "clip_id": cid, "seg": seg, "dropped": True}
             for s, e, text, cid, seg, _why in gone], ensure_ascii=False, indent=0))
    return len(rows)


def subtitle_review(items, path):
    """subtitle_review.md: 확인 필요(환청 문구지만 남김), 버린 자막(음악·무음 구간), 사전 교정 기록."""
    kept, gone = speech_segments(items, meta=True)
    L = ["# 자막 확인", "", "SRT를 고친 뒤 `--srt <파일>`로 다시 빌드하면 반영된다. 버린 자막을 되살리려면 SRT의 같은 시각에 다시 적는다.", ""]
    check = [r for r in kept if r[5]]
    L += [f"## 확인 필요 ({len(check)})", ""] + [f"- [ ] {tc(s)} `{text}` — {why}" for s, e, text, cid, seg, why in check]
    L += ["", f"## 버린 자막 ({len(gone)})", ""] + [f"- {tc(s)} `{text}` — {why}" for s, e, text, cid, seg, why in gone]
    fixes = [l for l in dict.fromkeys(SUB_LOG) if l.startswith("사전 교정")]
    L += ["", f"## 사전 교정 ({len(fixes)})", ""] + [f"- {l}" for l in fixes]
    path.write_text("\n".join(L) + "\n")
    return len(check), len(gone)


def title_look(p, kind):
    """'sub' | 'minimal'(좌하단 작은 장소 텍스트) | 'cinematic'(자간이 벌어지는 중앙 타이포) | 'plain'(중앙)."""
    if is_sub(kind):
        return "sub"
    if p.get("motion") == "cinematic":
        return "cinematic"
    return "minimal" if kind == "place" else "plain"


def text_width(text, size):
    """1080p 기준 픽셀 폭(가장 긴 줄)."""
    font = ImageFont.truetype(FONT, size)
    return max(font.getlength(line) for line in text.split("\n"))


# ---------------------------------------------------------------- FCPXML

def E(parent, tag_, **attrs):
    return ET.SubElement(parent, tag_, {k.rstrip("_"): str(v) for k, v in attrs.items()})


def keys(parent, name, pts):
    """<param name=..><keyframeAnimation> [(시각, 값)]."""
    ka = E(E(parent, "param", name=name), "keyframeAnimation")
    for t, v in pts:
        E(ka, "keyframe", time=ft(t), value=v)


def fmt_name(w, h, fps):
    rc = {23.976: "2398", 29.97: "2997", 59.94: "5994", 119.88: "11988"}.get(fps, f"{fps:g}")
    size = {(1920, 1080): "1080", (1280, 720): "720"}.get((w, h), f"{w}x{h}")
    return f"FFVideoFormat{size}p{rc}"


def proxy_media(c):
    """편집용 사본(tools/make_proxies.py) → (경로, 폭, 높이). 없거나 검증 실패면 멈춤."""
    rec = c.get("proxy") or {}
    path = WS / rec.get("path", "-")
    if not (rec.get("ok") and path.exists()):
        raise SystemExit(f"편집용 사본 없음: {c['name']} — 먼저 tools/make_proxies.py")
    v = next(s for s in ffprobe(path)["streams"] if s["codec_type"] == "video")
    return path, int(v["width"]), int(v["height"])


def fcp_snapshot(path, name, preset_, edl_path, items, tracks, layers, titles):
    """편집용 FCPXML로 내보낸 상태 → {프로젝트}.export.json. tools/fcp_import.py가 사용자 편집과 비교하는 기준."""
    snap = {"project": name, "preset": preset_, "edl": str(edl_path), "frame": str(FRAME),
            "cuts": [{"n": it["n"], "clip_id": it["c"]["id"], "in": float(it["in"]), "out": float(it["in"] + it["dur"] * FRAME * it["rate"]),
                      "t": float(p_ * FRAME), "dur": it["dur"], "vol": it["vol"], "vol_set": it["vol_set"], "lead": it["lead"],
                      "tail": it["tail"], "music": bool(it.get("music")), "reason": it["reason"], "chapter": it.get("chapter"),
                      "rate": float(it["rate"])} for it, p_ in zip(items, positions(items))],
            "music_tracks": [{"song": bgm_library.rel(pth), "start": float(st), "dur": float(d), "at": float(at)}
                             for pth, st, d, at in tracks],
            "layers": [{"clip_id": l["c"]["id"], "in": float(l["in"]), "t": float(l["t"] * FRAME), "d": float(l["d"] * FRAME)}
                       for l in layers if l["kind"] == "clip"],
            "texts": [{"start": float(s_), "end": float(e_), "text": t_, "kind": k_} for s_, e_, t_, k_ in titles
                      if frames(e_) > frames(s_)]}  # 1프레임도 안 되는 자막은 FCPXML에도 없음
    Path(path).write_text(json.dumps(snap, ensure_ascii=False, indent=1))


def build_fcpxml(name, p, items, tracks, ducks, titles, sfx, layers, total, out_path, img_dir=None,
                 proxies=False, event_clips=(), project_name=None, event_name="AutoEdit"):
    """proxies: 영상이 편집용 사본을 가리킴(1080p 타임라인). event_clips: 이벤트에 넣을 클립 전부(아무 장면이나 가져다 쓰게).
    컷마다 이름 '#번호 원본이름'과 노트 'cut=번호 clip=clip_id' — fcp_import가 다시 읽을 때 추적용."""
    root = ET.Element("fcpxml", version="1.11")
    res = E(root, "resources")
    W, H = p.get("canvas") or ((1920, 1080) if proxies else (3840, 2160))
    seq_fmt = dict(id="r0", frameDuration=ft(FRAME), width=W, height=H, colorSpace="1-1-1 (Rec. 709)")
    if not p.get("canvas"):  # 세로 등 커스텀 해상도는 FCP 표준 포맷 이름이 없어 속성만으로 정의
        seq_fmt["name"] = fmt_name(W, H, round(float(1 / FRAME), 3))
    E(res, "format", **seq_fmt)
    ids, formats, fkeys = {}, {}, {}
    for c in [it["c"] for it in items] + [l["c"] for l in layers if l["kind"] == "clip"] + list(event_clips):
        if c["id"] in ids or c["duration"] < 0.1:
            continue
        fps = Fraction(c["fps_frac"])
        if proxies:
            src, w, h = proxy_media(c)
        else:
            loc = Path(c["local"]) if c.get("local") else None
            src, w, h = (loc if loc and loc.exists() else Path(c["path"])), c["width"], c["height"]
        fkey = fkeys[c["id"]] = (w, h, c["fps_frac"])
        if fkey not in formats:
            formats[fkey] = f"r{len(formats) + 1}"
            E(res, "format", id=formats[fkey], name=fmt_name(w, h, c["fps"]), frameDuration=ft(1 / fps), width=w, height=h)
        aid = ids[c["id"]] = f"a{len(ids) + 1}"
        c["_start"] = tc_to_sec(c["timecode"], fps)
        attrs = dict(id=aid, name=Path(c["name"]).stem if proxies else c["name"], start=ft(c["_start"]),
                     duration=ft(int(c["duration"] * fps) / fps), hasVideo=1, videoSources=1, format=formats[fkey])
        if c["has_audio"]:
            attrs.update(hasAudio=1, audioSources=1, audioChannels=c["audio_channels"], audioRate=c["audio_rate"])
        if c.get("color_transfer") in ("arib-std-b67", "smpte2084") or c.get("color_primaries") == "bt2020":
            attrs["colorSpaceOverride"] = "1-1-1 (Rec. 709)"
        E(E(res, "asset", **attrs), "media-rep", kind="original-media", src=src.resolve().as_uri())
    fmt_of = lambda c: formats[fkeys[c["id"]]]
    mids = {}  # 같은 곡 반복 시 asset은 하나만
    for path in [t[0] for t in tracks] + [x[1] for x in sfx]:
        if path in mids:
            continue
        mids[path] = f"m{len(mids)}"
        a = next(s for s in ffprobe(path)["streams"] if s["codec_type"] == "audio")
        sr = int(a["sample_rate"])
        E(E(res, "asset", id=mids[path], name=path.stem, start="0s",
            duration=ft(Fraction(ffprobe(path)["format"]["duration"]).limit_denominator(sr)),
            hasAudio=1, audioSources=1, audioChannels=a["channels"], audioRate=sr),
          "media-rep", kind="original-media", src=path.resolve().as_uri())
    imgs = {}
    for l in layers:
        if l["kind"] == "image" and l["path"] not in imgs:
            if not imgs:
                E(res, "format", id="rI", name="FFVideoFormatRateUndefined", width=W, height=H)
            imgs[l["path"]] = f"i{len(imgs)}"
            E(E(res, "asset", id=imgs[l["path"]], name=l["path"].stem, start="0s", duration="0s",
                hasVideo=1, videoSources=1, format="rI"),
              "media-rep", kind="original-media", src=((img_dir or l["path"].parent) / l["path"].name).resolve().as_uri())
    trans = p["transition"]
    fade = p["fade"]
    if trans or fade:
        E(res, "effect", id="fx0", name="Cross Dissolve", uid=DISSOLVE_UID)
    if titles:
        E(res, "effect", id="tx0", name="Basic Title", uid=TITLE_UID)

    event = E(root, "event", name=event_name)
    for c in event_clips:  # 이벤트 브라우저: 원본(사본) 전부
        if c["id"] in ids:
            fps = Fraction(c["fps_frac"])
            E(E(event, "asset-clip", ref=ids[c["id"]], name=Path(c["name"]).stem, start=ft(c["_start"]),
                duration=ft(int(c["duration"] * fps) / fps), format=fmt_of(c), tcFormat="DF" if ";" in (c["timecode"] or "") else "NDF"),
              "note").text = f"clip={c['id']}"
    project = E(event, "project", name=project_name or f"{name}_auto")
    seq = E(project, "sequence", format="r0", duration=ft(total * FRAME), tcStart="0s", tcFormat="NDF",
            audioLayout="stereo", audioRate="48k")
    spine = E(seq, "spine")

    def transition(offset, dur):
        E(E(spine, "transition", name="Cross Dissolve", offset=ft(offset), duration=ft(dur)),
          "filter-video", ref="fx0", name="Cross Dissolve")

    def conform(clip, c):
        if Fraction(c["fps_frac"]) != 1 / FRAME and round(c["fps"], 3) in CONFORM_RATES:
            # scaleEnabled=0: FCP 자동 레이트 컨폼(예: 50p→47.95p, 약 4% 느려짐) 끔. 속도는 timeMap으로만
            E(clip, "conform-rate", scaleEnabled=0, srcFrameRate=CONFORM_RATES[round(c["fps"], 3)])

    if fade:
        transition(0, frames(fade["in"]) * FRAME)
    pos, first, anchors = 0, None, []
    for i, it in enumerate(items):
        c, rate = it["c"], it["rate"]
        fps = Fraction(c["fps_frac"])
        A = c["_start"]
        src_in = Fraction(round(it["in"] * fps)) / fps  # 원본 프레임 경계
        start = on_grid(A + src_in if rate == 1 else A + src_in / rate)
        attrs = dict(ref=ids[c["id"]], offset=ft(pos * FRAME), name=f"#{it['n']} {Path(c['name']).stem}", start=ft(start),
                     duration=ft(it["dur"] * FRAME), format=fmt_of(c))
        if it["lead"] or it["tail"]:  # J/L컷: 소리만 화면 앞뒤로 확장
            attrs.update(audioStart=ft(start - it["lead"] * FRAME), audioDuration=ft((it["dur"] + it["lead"] + it["tail"]) * FRAME))
        clip = E(spine, "asset-clip", **attrs)
        E(clip, "note").text = f"cut={it['n']} clip={c['id']}"
        clip.append(ET.Comment(f" {it['reason']} "[:200].replace("--", "-")))
        conform(clip, c)
        if rate != 1:
            # 로컬 시간 = A + (원본시간 - A) / rate. slow_rate가 정수 프레임 배수로 맞췄으므로 보간 없이 floor
            tm = E(clip, "timeMap", frameSampling="optical-flow" if it.get("still") else "floor", preservesPitch=1)  # FCP에서는 FCP 보간으로
            end = Fraction(int(c["duration"] * fps)) / fps
            E(tm, "timept", time=ft(A), value=ft(A), interp="linear")
            E(tm, "timept", time=ft(A + end / rate), value=ft(A + end), interp="linear")
        if p.get("canvas"):
            E(clip, "adjust-conform", type="fill")  # 캔버스 비율이 다르면 중앙 크롭으로 꽉 채움
        if it["punch"]:  # 30도 법칙 보정: 디지털 펀치인
            E(clip, "adjust-transform", scale=f"{it['punch']} {it['punch']}")
        elif it["kb"]:   # 켄 번즈: 컷 길이 동안 1.0 → kb 줌인
            keys(E(clip, "adjust-transform"), "scale",
                 [(start, "1 1"), (start + it["dur"] * FRAME, f"{it['kb']} {it['kb']}")])
        if it["vol"] > -60:  # 현장음 컷: 앞뒤 마이크로 페이드
            prm = E(E(clip, "adjust-volume", amount=f"{it['vol']}dB"), "param", name="amount")
            E(prm, "fadeIn", type="easeIn", duration=ft(MICRO_FADE * FRAME))
            E(prm, "fadeOut", type="easeOut", duration=ft(MICRO_FADE * FRAME))
        elif it["vol"] != 0:
            E(clip, "adjust-volume", amount=f"{it['vol']}dB")
        if first is None:
            first = (clip, start)
        anchors.append((clip, start, pos))
        if trans and i + 1 < len(items):
            d = frames(trans["duration"])
            nxt = items[i + 1]
            # 디졸브는 양쪽 클립에 d/2 핸들(여분 미디어)이 있어야 함
            if max_dur(it) - it["dur"] >= d // 2 + 1 and nxt["in"] >= (d // 2 + 1) * FRAME * nxt["rate"]:
                pending = (pos + it["dur"] - d // 2, d)
            else:
                pending = None
        else:
            pending = None
        pos += it["dur"]
        if pending:
            transition(pending[0] * FRAME, pending[1] * FRAME)
    if fade:
        transition((total - frames(fade["out"])) * FRAME, frames(fade["out"]) * FRAME)

    def anchor(f):
        """타임라인 프레임 f가 속한 스파인 클립과 그 클립 로컬 시간."""
        clip, cstart, cpos = next(a for a in reversed(anchors) if a[2] <= f)
        return clip, cstart + (f - cpos) * FRAME

    # BGM: 첫 클립에 연결된 곡 단위 긴 트랙(lane -1, 크로스페이드로 겹치는 다음 곡은 -3). offset은 부모 클립 로컬 시간
    parent, pstart = first
    base = p["bgm_volume_db"]
    for k, (path, fstart, fdur, at) in enumerate(tracks):
        a0 = frames(at)
        d = min(frames(fdur), total - a0)
        if d <= 0:
            break
        clip_start = Fraction(round(fstart / FRAME)) * FRAME
        bg = E(parent, "asset-clip", ref=mids[path], lane=-1 - 2 * (k % 2), offset=ft(pstart + a0 * FRAME), name=path.stem,
               start=ft(clip_start), duration=ft(d * FRAME), audioRole="music")
        E(bg, "note").text = f"music={bgm_library.rel(path)}"
        prm = E(E(bg, "adjust-volume", amount=f"{base}dB"), "param", name="amount")
        fin, fout = track_fades(tracks, k, total * FRAME, fade)
        if fin:
            E(prm, "fadeIn", type="easeIn", duration=ft(frames(fin) * FRAME))
        fout = fout if fout is not None else max(fade["out"] if fade else 0, BGM_END_FADE)
        E(prm, "fadeOut", type="easeOut", duration=ft(frames(fout) * FRAME))
        local = [(s, e) for s, e in ducks if e > at and s < at + d * FRAME]
        if local and p["duck_db"]:
            ka = E(prm, "keyframeAnimation")
            kf = {}  # 같은 시각이면 나중 값(덕킹 쪽)만 남김
            for s, e in local:
                for t, v in ((s - DUCK_IN, base), (s, base + p["duck_db"]), (e, base + p["duck_db"]), (e + DUCK_OUT, base)):
                    kf[min(max(frames(t - at), 0), d)] = v
            for f, v in sorted(kf.items()):
                E(ka, "keyframe", time=ft(clip_start + f * FRAME), value=f"{v}dB")

    # 효과음(lane -2): 지우거나 옮기기 쉽게 개별 클립
    for t, path, d in sfx:
        sf = frames(t)
        if sf >= total:
            continue
        clip, off = anchor(sf)
        sc = E(clip, "asset-clip", ref=mids[path], lane=-2, offset=ft(off), name=path.stem, start="0s",
               duration=ft(min(frames(d), total - sf) * FRAME), audioRole="effects")
        E(sc, "adjust-volume", amount=f"{p['sfx_volume_db']}dB")

    # 영상 레이어: 컷어웨이·분할 화면 패널(asset-clip, 화면만) / 레터박스·폴라로이드·플래시(PNG still)
    for l in sorted(layers, key=lambda l: l["lane"]):
        clip, off = anchor(l["t"])
        if l["kind"] == "clip":
            c = l["c"]
            fps = Fraction(c["fps_frac"])
            v = E(clip, "asset-clip", ref=ids[c["id"]], lane=l["lane"], offset=ft(off), name=l["name"],
                  start=ft(on_grid(c["_start"] + Fraction(round(l["in"] * fps)) / fps)), duration=ft(l["d"] * FRAME),
                  format=fmt_of(c), srcEnable="video")
            E(v, "note").text = f"layer clip={c['id']}"
            conform(v, c)
            if l.get("box"):  # 가운데 9:16만 남기고(좌우 트림) 창 크기/위치로
                cx, cy, w, h = l["box"]
                side = (W / H - 9 / 16) / 2 * 100
                E(E(v, "adjust-crop", mode="trim"), "trim-rect", left=f"{side:.3f}", right=f"{side:.3f}")
                E(v, "adjust-transform", position=f"{cx * 100:.3f} {cy * 100:.3f}", scale=f"{h:.4f} {h:.4f}")
            elif p.get("canvas"):
                E(v, "adjust-conform", type="fill")
        else:
            v = E(clip, "video", ref=imgs[l["path"]], lane=l["lane"], offset=ft(off), name=l["name"], start="0s",
                  duration=ft(l["d"] * FRAME))
            if l.get("fade"):
                up, peak, down = l["fade"]
                keys(E(v, "adjust-blend", amount="1"), "amount",
                     [(0, "0"), (frames(up) * FRAME, f"{peak}"), (l["d"] * FRAME, "0")])

    # 자막(lane 6) / 타이틀(lane 7): 시작 시점이 속한 스파인 클립에 연결
    T0 = on_grid(3600)  # 타이틀 생성기 로컬 시작(FCP 기본 1시간)도 프레임 경계에
    for k, (s, e, text, kind) in enumerate(titles):
        sf, ef = frames(s), frames(e)
        if ef <= sf:
            continue
        clip, off = anchor(sf)
        look, D = title_look(p, kind), (ef - sf) * FRAME
        size, face = {"sub": (56, "Bold"), "minimal": (46, "Medium"), "cinematic": (104, "Light"), "plain": (96, "Light")}[look]
        t = E(clip, "title", ref="tx0", lane=LANE["sub" if look == "sub" else "title"], offset=ft(off),
              name=text.replace("\n", " ")[:40], start=ft(T0), duration=ft(D))
        E(E(t, "text"), "text-style", ref=f"ts{k}").text = text
        style = dict(font="Apple SD Gothic Neo", fontSize=size, fontFace=face, fontColor="1 1 1 1",
                     shadowColor="0 0 0 0.75", shadowOffset="4 315", alignment="center")
        if look == "cinematic":
            style["kerning"] = 8
        E(E(t, "text-style-def", id=f"ts{k}"), "text-style", **style)
        if look == "sub":
            E(t, "note").text = f"kind={kind}"
            E(t, "adjust-transform", position=sub_pos(kind))  # 프레임 높이 대비 % → 해상도와 무관하게 하단/화자 위치
            continue
        fin, fout = (Fraction(3, 2), Fraction(1)) if look == "cinematic" else (Fraction(3, 5), Fraction(3, 5))
        fin, fout = on_grid(min(fin, D / 3)), on_grid(min(fout, D / 3))
        if look == "minimal":  # 좌하단: 왼쪽 여백 6% + 텍스트 폭 절반, 0.6초 동안 살짝 오른쪽으로 밀려 들어옴
            x = -50 * W / H + 6 + text_width(text, size) / 1080 * 100 / 2
            keys(E(t, "adjust-transform"), "position", [(T0, f"{x - 1.5:.2f} -24"), (T0 + fin, f"{x:.2f} -24")])
        elif look == "cinematic":  # 자간 애니메이션 대신(FCPXML로 못 씀) 천천히 커지며 퍼지는 느낌
            keys(E(t, "adjust-transform"), "scale", [(T0, "0.96 0.96"), (T0 + D, "1.05 1.05")])
        keys(E(t, "adjust-blend", amount="1"), "amount", [(T0, "0"), (T0 + fin, "1"), (T0 + D - fout, "1"), (T0 + D, "0")])
    ET.indent(root)
    out_path.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n\n' + ET.tostring(root, "unicode"))


# ---------------------------------------------------------------- 렌더 (리뷰본·최종본 공통)

CACHE = WS / "cache"
DIALOG_LUFS = -20.0      # 대화 컷 현장음을 먼저 이 크기로 고르게 맞추고, 전체 믹스를 TARGET으로 정규화
GAIN_LIMIT = 12.0        # 대화 음량 자동 보정 한도(dB)
TARGET_LUFS, TARGET_TP = -14.0, -1.0
LOUDNORM_TP = -1.5       # AAC 인코딩 뒤 피크가 살짝 오르는 만큼 여유
KAKAO_BYTES = 300 * 1000 * 1000
KAKAO_MIN_KBPS = 2500    # 1080p H.264 영상 비트레이트가 이보다 낮으면 화질 저하가 눈에 띔 → 렌더 전에 멈추고 알림
KAKAO_AUDIO_KBPS = 128
KAKAO_MAX_KBPS = 12000   # 짧은 영상은 이 이상 올려도 화질 차이 없이 용량만 커짐
SHARE_KBPS = 8000        # 공유용(구글 드라이브 링크): 카톡용이 300MB에 화질을 못 지킬 때 대신 만듦


def run(cmd, **kw):
    """ffmpeg 인자(맨 앞 'ffmpeg' 없이) → common.ffmpeg: -nostdin + 멈춤 감시."""
    return ffmpeg(cmd, **kw)


def sig(path):
    """캐시 키용 파일 서명(경로·크기·수정 시각)."""
    st = Path(path).stat()
    return f"{path}:{st.st_size}:{int(st.st_mtime)}"


def cache_key(cmd):
    """렌더 명령 자체(+ 쓰인 파일들의 서명)로 만든 키 → 컷 내용이 같으면 같은 키."""
    graph = " ".join(map(str, cmd))
    files = [a for a in map(str, cmd) if not a.startswith("-") and os.path.isfile(a)]  # 긴 필터 문자열도 안전
    files += re.findall(r"(?:file|textfile)='([^']+)'", graph)
    return hashlib.sha1("\0".join([graph] + [sig(f) for f in files]).encode()).hexdigest()[:20]


def cached(kind, cmd, ext):
    """cmd(출력 경로 제외)를 실행해 캐시에 저장. 이미 있으면 재사용. → (경로, 새로 렌더했는지)"""
    d = CACHE / kind
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"{cache_key(cmd)}.{ext}"
    if out.exists():
        return out, False
    part = out.with_name(out.stem + ".part." + ext)
    run(cmd + [str(part)])
    part.rename(out)
    return out, True


def textfile(text):
    """drawtext용 글자 파일 (내용 기준 이름 → 캐시 키가 컷 순서와 무관)."""
    d = CACHE / "txt"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{hashlib.sha1(text.encode()).hexdigest()[:16]}.txt"
    if not f.exists():
        f.write_text(text)
    return f


def main_res(items):
    """주 카메라 해상도: 타임라인에서 가장 오래 쓰인 원본 해상도(짝수로)."""
    tot = {}
    for it in items:
        k = (it["c"]["width"] // 2 * 2, it["c"]["height"] // 2 * 2)
        tot[k] = tot.get(k, 0) + it["dur"]
    return max(tot, key=tot.get)


def profile(kind, p, items, height=None):
    """review: 1080p 빠른 인코딩 / master: 주 카메라 해상도(업스케일 없음) HEVC 10bit (tools/bench_master_codec.sh 비교 결과)."""
    if kind == "review":
        W, H = p.get("canvas") or (1920, 1080)
        return {"name": "review", "W": W, "H": H, "pix": "yuv420p", "abr": "192k",
                "venc": ["-c:v", "h264_videotoolbox", "-b:v", "10M"]}
    W, H = p.get("canvas") or main_res(items)
    if height and height < H:  # --master-height: 낮추기만 (업스케일 없음)
        W, H = round(W * height / H / 2) * 2, height
    rate = int(min(max(0.6 * W * H * 24, 20e6), 100e6))  # 2688x1512 → 약 58Mbps
    return {"name": f"master_{W}x{H}", "W": W, "H": H, "pix": "p010le", "abr": "320k",
            "venc": ["-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-b:v", str(rate), "-tag:v", "hvc1"]}


def drawtext(p, titles, S, D, W, H):
    """세그먼트 [S, S+D]에 걸치는 자막/타이틀 → drawtext 필터 목록 (세그먼트 로컬 시간, 알파 페이드)."""
    out, base = [], min(W, H)

    def dt(fp, size, x, y, alpha, a, b, border=0):
        return (f"drawtext=fontfile={FONT}:textfile='{fp}':fontsize={size}:fontcolor=white:alpha='{alpha}'"
                f":x={x}:y={y}:borderw={border}:bordercolor=black@0.8"
                f":shadowcolor=black@0.6:shadowx=2:shadowy=2:enable='between(t,{a:.3f},{b:.3f})'")

    for s, e, text, kind in titles:
        if e <= S or s >= S + D:
            continue
        a, b = s - S, e - S
        look = title_look(p, kind)
        lines = text.split("\n")
        if look == "cinematic":  # 글자마다 drawtext, 자간이 0.08em → 0.4em로 벌어지며 1.5초 페이드인
            size = round(base * 0.085)
            font = ImageFont.truetype(FONT, size)
            lh = size * 1.5
            alpha = f"min(1,max(0,min((t-{a:.3f})/1.5,({b:.3f}-t)/1.0)))"
            sp = f"({size}*(0.08+0.32*min(1,max(0,(t-{a:.3f})/{max(b - a, 0.1):.3f}))))"
            for j, line in enumerate(lines):
                ws = [font.getlength(ch) for ch in line]
                for m, ch in enumerate(line):
                    if ch == " ":
                        continue
                    x = f"'{W}/2-({sum(ws):.1f}+{len(line) - 1}*{sp})/2+{sum(ws[:m]):.1f}+{m}*{sp}'"
                    # 글자마다 박스 위쪽이 달라서 기준선(baseline)에 맞춤: y = 기준선 - 그 글자의 ascent
                    y = f"'{H / 2 - lh * len(lines) / 2 + j * lh + size:.0f}-ascent'"
                    out.append(dt(textfile(ch), size, x, y, alpha, a, b))
            continue
        sub = look == "sub"
        size = round(base * {"sub": 0.045, "minimal": 0.036, "plain": 0.08}[look])
        f = 0.15 if sub else 0.6 if look == "minimal" else 0.8
        alpha = f"min(1,max(0,min((t-{a:.3f})/{f},({b:.3f}-t)/{f})))"
        lh = size * 1.3
        pos_str = sub_pos(kind) if sub else "0 -38"
        if sub and pos_str != "0 -38":
            px, py = (float(v) for v in pos_str.split()[:2])
            top = H * float(np.clip(0.86 - (py - (-38.0)) / 100.0, 0.08, 0.92)) - lh * (len(lines) - 1)
            cx = W * float(np.clip(0.5 + px / 100.0, 0.15, 0.85))
            x_sub = f"({cx:.0f}-text_w/2)"
        else:
            top = {"sub": H * 0.86 - lh * (len(lines) - 1), "minimal": H * 0.74 - lh * (len(lines) - 1),
                   "plain": H / 2 - lh * len(lines) / 2}[look]
            x_sub = "(w-text_w)/2"
        for j, line in enumerate(lines):
            x = (f"'{W * 0.06:.0f}-{W * 0.012:.0f}*(1-min(1,max(0,(t-{a:.3f})/0.6)))'" if look == "minimal"
                 else x_sub)
            out.append(dt(textfile(line), size, x, f"{top + j * lh:.0f}", alpha, a, b, 2 if sub else 0))
    return out


def segment_cmd(p, prof, i, items, pos, layers, titles, look, xd):
    """컷 하나의 렌더 명령(출력 경로 제외). 리뷰본·최종본이 같은 함수 → 해상도·코덱만 다르고 연출·색은 같다."""
    it = items[i]
    c, rate = it["c"], it["rate"]
    W, H = prof["W"], prof["H"]
    fit = ([f"scale={W}:{H}:force_original_aspect_ratio=increase", f"crop={W}:{H}"] if p.get("canvas")
           else [f"scale={W}:{H}:force_original_aspect_ratio=decrease", f"pad={W}:{H}:-1:-1"])
    lb = round(letterbox_h(W, H, p["letterbox"]) * H) if p.get("letterbox") else 0
    fade = p["fade"]
    S, D = float(pos * FRAME), float(it["dur"] * FRAME)
    ext = xd if i < len(items) - 1 else 0.0
    # 저프레임 슬로우: 모션 보간은 물속·빠른 화면에서 뭉개져서(2026-10-29 tools/slow_preview.py 확인) 마지막 프레임 정지 + 켄 번즈 줌인
    still = it.get("still")
    vf = [*(["trim=end_frame=1", "setpts=PTS-STARTPTS", f"tpad=stop_mode=clone:stop_duration={D + xd + 0.1:.4f}"] if still
            else [f"setpts=(PTS-STARTPTS)/{float(rate)}"]), f"fps={out_fps()}", *fit, "setsar=1"]
    ss = float(it["in"] + it["dur"] * FRAME * rate) - 1 / c["fps"] if still else float(it["in"])
    if it["punch"]:
        vf += [f"scale={round(W * it['punch'] / 2) * 2}:{round(H * it['punch'] / 2) * 2}", f"crop={W}:{H}"]
    elif it["kb"]:
        z = f"(1+{it['kb'] - 1:.4f}*t/{D:.3f})"
        vf += [f"scale=w='trunc({W}*{z}/2)*2':h='trunc({H}*{z}/2)*2':eval=frame", f"crop={W}:{H}"]
    if ext:
        vf.append(f"tpad=stop_mode=clone:stop_duration={ext}")  # 원본 여분이 모자라면 마지막 프레임 유지
    vf += color.chain(c, *look, tag="b", fcp_color=it.get("fcp_color"))
    if it.get("expo"):  # 앞뒤 컷과 밝기 맞춤 (match_exposure)
        vf.append(f"eq=brightness={it['expo']:.3f}")
    cmd = ["-y", "-v", "error", *hwdec(c["codec"]), *rotation_opts(c),
           "-ss", f"{ss:.4f}", "-t", f"{(D + ext) * float(rate) + 0.1:.4f}", "-i", media(c)]
    chains, cur, n_in = [f"[0:v]{','.join(vf)}[b]"], "[b]", 1

    def overlay(l):
        nonlocal cur, n_in
        t0, t1 = float(l["t"] * FRAME), float((l["t"] + l["d"]) * FRAME)
        s, e = max(t0, S), min(t1, S + D + ext)
        if e <= s:
            return
        skip, ls = s - t0, s - S
        if l["kind"] == "clip":
            cmd.extend([*hwdec(l["c"]["codec"]), *rotation_opts(l["c"]), "-ss", f"{float(l['in']) + skip:.4f}", "-t", f"{e - s + 0.1:.4f}",
                        "-i", media(l["c"])])
            col = color.chain(l["c"], *look, tag=f"o{n_in}")
            if l.get("box"):
                cx, cy, w, h = l["box"]
                pw, ph = round(w * H / 2) * 2, round(h * H / 2) * 2
                prep = ",".join([f"crop=ih*9/16:ih,scale={pw}:{ph},setsar=1", *col])
                x, y = round(W / 2 + cx * H - pw / 2), round(H / 2 - cy * H - ph / 2)
            else:
                prep, x, y = ",".join([*fit, "setsar=1", *col]), 0, 0
            chains.append(f"[{n_in}:v]setpts=PTS-STARTPTS,fps={out_fps()},{prep},trim=duration={e - s:.4f},"
                          f"setpts=PTS-STARTPTS+{ls:.4f}/TB[l{n_in}]")
        else:
            cmd.extend(["-loop", "1", "-framerate", out_fps(), "-t", f"{t1 - t0:.4f}", "-i", str(l["path"])])
            env = ""
            if l.get("fade"):
                up, peak, down = map(float, l["fade"])
                env = (f",colorchannelmixer=aa={peak},fade=t=in:st=0:d={up}:alpha=1,"
                       f"fade=t=out:st={t1 - t0 - down:.4f}:d={down}:alpha=1")
            chains.append(f"[{n_in}:v]format=rgba,scale={W}:{H}{env},trim=start={skip:.4f}:duration={e - s:.4f},"
                          f"setpts=PTS-STARTPTS+{ls:.4f}/TB[l{n_in}]")
            x = y = 0
        chains.append(f"{cur}[l{n_in}]overlay=x={x}:y={y}:eof_action=pass[o{n_in}]")
        cur, n_in = f"[o{n_in}]", n_in + 1

    vis = sorted((l for l in layers if l["lane"] != LANE["letterbox"]), key=lambda l: l["lane"])  # 레터박스는 drawbox로
    for l in vis:
        if l["lane"] < LANE["letterbox"]:
            overlay(l)
    post = []
    if lb:
        post += [f"drawbox=x=0:y=0:w=iw:h={lb}:color=black:t=fill", f"drawbox=x=0:y=ih-{lb}:w=iw:h={lb}:color=black:t=fill"]
    post += drawtext(p, titles, S, D, W, H)
    if post:
        chains.append(f"{cur}{','.join(post)}[t]")
        cur = "[t]"
    for l in vis:
        if l["lane"] > LANE["letterbox"]:
            overlay(l)
    tail = []
    if fade and i == 0:
        tail.append(f"fade=t=in:st=0:d={fade['in']}")
    if fade and i == len(items) - 1:
        tail.append(f"fade=t=out:st={max(D - fade['out'], 0)}:d={fade['out']}")
    # R7 날짜 전환 페이드 투 블랙. shortcut: 렌더에만 — FCPXML에는 없음(FCP에서 필요하면 직접)
    dd = lambda v: float(DAY_DIP if v is True else v)  # True: 날짜 전환, 숫자: 오프닝 이음새
    if it.get("dip_in"):
        tail.append(f"fade=t=in:st=0:d={dd(it['dip_in'])}")
    if it.get("dip_out"):
        tail.append(f"fade=t=out:st={max(D - dd(it['dip_out']), 0):.3f}:d={dd(it['dip_out'])}")
    chains.append(f"{cur}{','.join(tail + ['format=' + prof['pix']])}[v]")
    return cmd + ["-filter_complex", ";".join(chains), "-map", "[v]", "-frames:v", str(it["dur"] + frames(ext)),
                  *prof["venc"]]


# 바람 줄이기: 150Hz 아래 4차 하이패스 + 시간에 따라 변하는 잡음 추적 12dB 감소 (wind_samples로 사용자가 들어 보고 정함)
WIND_FILTER = "highpass=f=150:poles=2,highpass=f=150:poles=2,afftdn=nr=12:nf=-40:tn=1"
WIND_AUTO = 0.3  # auto: 그 컷 현장음 구간의 바람 비율이 이 이상(context의 '바람 중간·심함')일 때만


def mark_wind(items, mode, log):
    """현장음 컷마다 바람 비율(2단계 wind/{id}.json, 0.6 이상인 1초 창 비율)을 재고, 바람 줄이기를 켤 컷에 it['wind'] 표시.
    mode: auto(중간·심함만, 기본) / on(바람이 조금이라도 있으면) / off."""
    n = 0
    for it, pos in zip(items, positions(items)):
        if it["vol"] <= -60 or not it["c"]["has_audio"]:
            continue
        wind = load_json(WS / "wind" / f"{it['c']['id']}.json", [])
        a_in, _, a_len = audio_span(it, pos)
        s, e = float(a_in), float(a_in + a_len * FRAME * it["rate"])
        w = wind[int(s):max(int(s) + 1, int(np.ceil(e - 0.05)))]  # 프레임 반올림(4.004초)으로 1초 창이 하나 더 잡히지 않게
        share = sum(v >= 0.6 for v in w) / len(w) if w else 0.0
        on = mode == "on" and share > 0 or mode == "auto" and share >= WIND_AUTO
        it["wind"] = round(share, 2) if on else 0.0
        n += on
    if n:
        log.append(f"바람 줄이기 {n}컷 ({mode}: {'바람 중간·심한 컷만' if mode == 'auto' else '바람 있는 컷 모두'})")


def wind_af(it):
    return WIND_FILTER + "," if it.get("wind") else ""


def level_dialogue(items, log):
    """대화(현장음) 컷마다 음량(LUFS)을 재서 DIALOG_LUFS로 고르게 맞춤. EDL에서 volume_db/peak를 지정한 컷은 그대로."""
    path = CACHE / "loudness.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    known = load_json(path, {})
    gains = []
    for it, pos in zip(items, positions(items)):
        if it["vol"] <= -60 or it["vol_set"] or it["rate"] != 1 or not it["c"]["has_audio"]:
            continue
        a_in, _, a_len = audio_span(it, pos)
        L = float(a_len * FRAME)
        k = f"{it['c']['id']}@{float(a_in):.3f}+{L:.3f}" + ("+wind" if it["wind"] else "")
        if k not in known:  # 바람 줄이기를 켠 컷은 줄인 뒤 소리로 잼
            r = ffmpeg(["-hide_banner", "-nostats", "-ss", f"{float(a_in):.4f}", "-t", f"{L:.4f}",
                        "-i", media(it["c"]), "-vn", "-af", f"{wind_af(it)}ebur128=framelog=quiet", "-f", "null", "-"],
                       check=False)
            m = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
            known[k] = float(m[-1]) if m else None
        I = known[k]
        if I is None or I < -60:
            continue
        it["gain"] = round(max(-GAIN_LIMIT, min(GAIN_LIMIT, DIALOG_LUFS - I)), 1)
        it["vol"] = round(it["vol"] + it["gain"], 1)
        gains.append((it["n"], I, it["gain"]))
    path.write_text(json.dumps(known, indent=0))
    if gains:
        log.append(f"대화 음량 맞춤 {len(gains)}컷 (목표 {DIALOG_LUFS} LUFS): 측정 {min(g[1] for g in gains):.1f}~"
                   f"{max(g[1] for g in gains):.1f} LUFS → 보정 {min(g[2] for g in gains):+.1f}~{max(g[2] for g in gains):+.1f}dB")


def loudness(path, ss=None, t=None):
    """→ {"I": 통합 LUFS, "TP": 트루피크 dBTP, "LRA": …} (loudnorm 측정). ss·t: 그 구간만."""
    cut = ([f"-ss", f"{ss:.4f}"] if ss else []) + (["-t", f"{t:.4f}"] if t else [])
    r = run(["-hide_banner", "-nostats", *cut, "-i", str(path), "-vn", "-af",
             f"loudnorm=I={TARGET_LUFS}:TP={LOUDNORM_TP}:LRA=11:print_format=json", "-f", "null", "-"])
    m = json.loads(r.stderr[r.stderr.rindex("{"):r.stderr.rindex("}") + 1])
    return {"I": float(m["input_i"]), "TP": float(m["input_tp"]), "LRA": float(m["input_lra"]),
            "thresh": float(m["input_thresh"]), "offset": float(m["target_offset"])}


def mix_audio(p, items, tracks, ducks, sfx, total, out_wav):
    """타임라인 전체 오디오를 한 번에 믹스(컷 경계 튐 없음) → -14 LUFS / -1 dBTP로 2-pass 정규화. → (정규화 전, 후 측정)"""
    T = float(total * FRAME)
    mf = float(MICRO_FADE * FRAME)
    cmd = ["-y", "-v", "error", "-f", "lavfi", "-t", f"{T:.4f}", "-i", "anullsrc=r=48000:cl=stereo"]
    chains, mix, n_in = [], ["[0:a]"], 1

    def add(path, label, f, at):
        nonlocal n_in
        cmd.extend(["-i", str(path)])
        chains.append(f"[{n_in}:a]{f}adelay={round(max(at, 0) * 1000)}:all=1[{label}]")
        mix.append(f"[{label}]")
        n_in += 1

    for k, (it, pos) in enumerate(zip(items, positions(items))):
        c = it["c"]
        if not (c["has_audio"] and it["rate"] == 1 and it["vol"] > -60):
            continue
        a_in, a_pos, a_len = audio_span(it, pos)  # 현장음은 J/L 구간 그대로
        L = float(a_len * FRAME)
        wav, _ = cached("audio", ["-y", "-v", "error", "-ss", f"{float(a_in):.4f}", "-t", f"{L:.4f}", "-i", media(c),
                                  "-vn", "-af", f"{wind_af(it)}volume={it['vol']}dB,aresample=48000,aformat=channel_layouts=stereo,apad,"
                                  f"atrim=0:{L:.4f},afade=t=in:d={float(SEAM_DIP) if it.get('seam_in') else mf},"
                                  f"afade=t=out:st={L - mf:.4f}:d={mf}",
                                  "-c:a", "pcm_s24le"], "wav")
        add(wav, f"c{k}", "", float(a_pos * FRAME))
    if tracks:
        labels = []
        for k, (path, fstart, fdur, at) in enumerate(tracks):
            if at >= T:
                break
            d = min(float(fdur), T - float(at))
            fin, fout = track_fades(tracks, k, T)  # 영상 처음 곡의 페이드인과 영상 끝 페이드는 아래 버스에서
            f = f"atrim=start={float(fstart)}:duration={d:.4f},asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,"
            f += f"afade=t=in:d={float(fin)}," if fin else ""
            f += f"afade=t=out:st={d - float(fout):.4f}:d={float(fout)}," if fout else ""
            add(path, f"b{k}", f, float(at))
            labels.append(mix.pop())
        bgm = f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0" if len(labels) > 1 else labels[0] + "anull"
        bgm += f",volume={p['bgm_volume_db']}dB"
        if ducks and p["duck_db"]:
            # FCPXML 키프레임과 같은 사다리꼴(dB 선형): 대사 전 DUCK_IN초 동안 내려갔다가 대사 뒤 DUCK_OUT초 동안 복귀
            ri, ro = float(DUCK_IN), float(DUCK_OUT)
            env = "+".join(f"clip((t-{float(s) - ri:.3f})/{ri},0,1)*clip(({float(e) + ro:.3f}-t)/{ro},0,1)" for s, e in ducks)
            bgm += f",volume='pow(10,{p['duck_db']}*({env})/20)':eval=frame"
        fade = p["fade"]
        if fade:
            bgm += f",afade=t=in:st=0:d={fade['in']}"
        fo = max(fade["out"] if fade else 0, BGM_END_FADE)
        chains.append(bgm + f",afade=t=out:st={max(T - fo, 0):.3f}:d={fo}[bgm]")
        mix.append("[bgm]")
    for k, (t, path, d) in enumerate(sfx):
        add(path, f"s{k}", f"aresample=48000,aformat=channel_layouts=stereo,volume={p['sfx_volume_db']}dB,", float(t))
    end = f",afade=t=out:st={max(T - p['fade']['out'], 0):.3f}:d={p['fade']['out']}" if p["fade"] else ""  # 현장음도 화면과 함께
    chains.append(f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first{end}[aout]")
    raw = out_wav.with_name("mix_raw.wav")
    graph = out_wav.with_name("mix_graph.txt")
    graph.write_text(";".join(chains))  # 컷/효과음이 많으면 명령줄이 길어져 파일로 넘김
    run(cmd + ["-filter_complex_script", str(graph), "-map", "[aout]", "-c:a", "pcm_s24le", "-t", f"{T:.4f}", str(raw)],
        total=T, label="오디오 믹스")
    if p.get("seam"):  # 오프닝(음악 위주)과 본편(대화 위주)의 음량을 고르게: 오프닝 구간에만 게인
        S = float(p["seam"])
        g = loudness(raw, 0, S)["I"], loudness(raw, S, T - S)["I"]
        gain = max(-SEAM_GAIN_MAX, min(SEAM_GAIN_MAX, g[1] - g[0]))
        print(f"  오프닝·본편 음량 맞춤: 오프닝 {g[0]:.1f} / 본편 {g[1]:.1f} LUFS → 오프닝 {gain:+.1f}dB", flush=True)
        bal = raw.with_name("mix_bal.wav")
        run(["-y", "-v", "error", "-i", str(raw), "-af", f"volume={gain:.2f}dB:enable='lt(t,{S:.4f})'", "-c:a", "pcm_s24le",
             str(bal)], total=T, label="오프닝 음량 맞춤")
        raw = bal
    # 정규화: 전체 게인으로 통합 음량을 맞추고, 피크는 4배 오버샘플링 리미터로 트루피크 근사 제한.
    # (loudnorm 선형 모드는 대화+음악처럼 음량 폭(LRA)이 크면 동적 모드로 바뀌어 목표에서 벗어남)
    return normalize(raw, out_wav, T)


def normalize(raw, out_wav, T, ceil=LOUDNORM_TP):
    """믹스 WAV → TARGET_LUFS, 트루피크 ceil dBTP 이하 WAV. → (정규화 전, 후 측정)
    192kHz에서 리미터가 천장을 지켜도 48kHz로 내리면 표본 사이 피크가 넘칠 수 있어, 재서 넘친 만큼 리미터를 낮춰 다시 한다."""
    m = loudness(raw)
    gain, lim = TARGET_LUFS - m["I"], ceil
    for _ in range(5):
        run(["-y", "-v", "error", "-i", str(raw), "-af",
             f"volume={gain:.2f}dB,aresample=192000,alimiter=limit={10 ** (lim / 20):.4f}:level=0:attack=1:release=60,"
             "aresample=48000,aformat=channel_layouts=stereo", "-c:a", "pcm_s24le", str(out_wav)],
            total=T, label="음량 정규화")
        a = loudness(out_wav)
        ok_i, ok_tp = abs(a["I"] - TARGET_LUFS) <= 0.3, a["TP"] <= ceil
        if ok_i and ok_tp:
            break
        if not ok_tp:
            lim -= a["TP"] - ceil + 0.1
        if not ok_i:
            gain += TARGET_LUFS - a["I"]  # 리미터가 깎은 만큼 다시 올림
    return m, a


def render(name, p, prof, items, tracks, ducks, titles, sfx, layers, total, srt, look, out_path,
           subs_mode="none", overlay=False):
    """세그먼트 캐시 렌더 → 이어 붙이기 → 오디오 한 번에 믹스·정규화 → 먹싱. subs_mode: burn | none | embed."""
    tmp = WS / f"render_{name}_{prof['name']}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    if subs_mode != "burn":  # 오인식이 있을 수 있는 대본 자막은 기본으로 굽지 않음 (타이틀은 유지)
        titles = [t for t in titles if t[3] != "sub"]
    xd = float(frames(p["transition"]["duration"]) * FRAME) if p["transition"] and len(items) > 1 else 0.0
    segs, fresh, t0 = [], 0, time.time()
    print(f"렌더 시작 {datetime.now():%H:%M:%S} — {prof['name']} 컷 {len(items)}개", flush=True)
    for i, pos in enumerate(positions(items)):
        seg, new = cached(prof["name"], segment_cmd(p, prof, i, items, pos, layers, titles, look, xd), "mp4")
        segs.append(seg)
        fresh += new
        print(f"  [{i + 1}/{len(items)}] {(i + 1) * 100 // len(items):3d}% #{items[i]['n']} {'렌더' if new else '캐시'}"
              f" (경과 {time.time() - t0:.0f}초)", flush=True)
    print(f"컷 {len(items)}개 중 새로 렌더 {fresh}개, 캐시 재사용 {len(items) - fresh}개")
    T = float(total * FRAME)
    cmd, chains = ["-y", "-v", "error"], []
    if xd:
        for seg in segs:
            cmd += ["-i", str(seg)]
        v, off = "[0:v]", 0.0
        for k in range(1, len(segs)):
            off += float(items[k - 1]["dur"] * FRAME)
            chains.append(f"{v}[{k}:v]xfade=transition=fade:duration={xd:.4f}:offset={off:.4f}[v{k}]")
            v = f"[v{k}]"
    else:
        (tmp / "list.txt").write_text("\n".join(f"file '{seg}'" for seg in segs))
        cmd += ["-f", "concat", "-safe", "0", "-i", str(tmp / "list.txt")]
        v = "[0:v]"
    if overlay:  # 리뷰용: 모서리에 '#컷번호 · 타임라인 시각' (최종본에는 없음)
        size = round(min(prof["W"], prof["H"]) * 0.028)
        marks = [f"drawtext=fontfile={FONT}:textfile='{textfile('#' + it['n'] + ' · %{pts:hms}')}':fontsize={size}"
                 f":fontcolor=white:box=1:boxcolor=black@0.45:boxborderw=6:x={size}:y={size}"
                 f":enable='between(t,{float(pos * FRAME):.3f},{float((pos + it['dur']) * FRAME):.3f})'"
                 for it, pos in zip(items, positions(items))]
        chains.append(f"{v}{','.join(marks)}[vo]")
        v = "[vo]"
    video = tmp / "video.mp4"
    if chains:
        (tmp / "vgraph.txt").write_text(";".join(chains))
        run(cmd + ["-filter_complex_script", str(tmp / "vgraph.txt"), "-map", v, *prof["venc"], "-pix_fmt", prof["pix"],
                   str(video)], total=T, label="영상 이어 붙이기")
    else:
        run(cmd + ["-c", "copy", str(video)], total=T, label="영상 이어 붙이기")  # 재인코딩 없음
    before, after = mix_audio(p, items, tracks, ducks, sfx, total, tmp / "mix.wav")
    mux = ["-y", "-v", "error", "-i", str(video), "-i", str(tmp / "mix.wav")]
    maps = ["-map", "0:v", "-map", "1:a"]
    if subs_mode == "embed" and srt.exists() and srt.stat().st_size:
        mux += ["-i", str(srt)]
        maps += ["-map", "2:s", "-c:s", "mov_text", "-metadata:s:s:0", "language=kor"]
    ceil = LOUDNORM_TP
    for attempt in range(3):  # 인코딩(AAC) 뒤 트루피크가 넘으면 넘친 만큼 리미터를 낮춰 정규화·먹싱을 다시 (믹스는 그대로)
        run(mux + maps + ["-c:v", "copy", "-c:a", "aac", "-b:a", prof["abr"], "-t", f"{T:.4f}", "-movflags", "+faststart",
                          str(out_path)], total=T, label="합치기")
        final = loudness(out_path)
        print(f"  음량 확인: 정규화 WAV {after['I']:.1f} LUFS / {after['TP']:.1f} dBTP → 인코딩 뒤 {final['TP']:.1f} dBTP")
        if final["TP"] <= TARGET_TP or attempt == 2:
            break
        ceil -= final["TP"] - TARGET_TP + 0.3
        print(f"  … 트루피크가 {TARGET_TP} dBTP를 넘어 리미터 천장을 {ceil:.1f} dBTP로 낮춰 다시")
        _, after = normalize(tmp / "mix_raw.wav", tmp / "mix.wav", T, ceil)
    print(f"음량: 믹스 {before['I']:.1f} LUFS / {before['TP']:.1f} dBTP → 정규화 후 파일 {final['I']:.1f} LUFS / "
          f"{final['TP']:.1f} dBTP (목표 {TARGET_LUFS} LUFS, {TARGET_TP} dBTP 이하)")
    if final["TP"] > TARGET_TP:
        warn(f"최종 파일 트루피크 {final['TP']:.1f} dBTP가 목표 {TARGET_TP} dBTP를 넘음")
    shutil.rmtree(tmp)
    return final


def kakao_plan(T):
    """카톡용 비트레이트(kbps): 300MB 안에 들어가게. → (영상 kbps, 화질 괜찮은지)"""
    v = min(int(KAKAO_BYTES * 8 * 0.97 / T / 1000 - KAKAO_AUDIO_KBPS), KAKAO_MAX_KBPS)
    return v, v >= KAKAO_MIN_KBPS


def kakao(master, out_path, T, budget=KAKAO_BYTES, subs_mode="none", p=None, titles=(), kbps=None):
    """마스터 → 1080p H.264(High 4.1, 휴대폰 어디서나 재생) 2-pass, 용량 예산 안. 넘치면 비트레이트를 줄여 한 번 더.
    kbps를 주면(공유용) 용량 예산 없이 그 비트레이트로.
    subs_mode: burn(대본 자막을 리뷰본과 같은 모양으로 구움) / embed(마스터의 내장 자막을 옮김) / none."""
    v = kbps or min(int(budget * 8 * 0.97 / T / 1000 - KAKAO_AUDIO_KBPS), KAKAO_MAX_KBPS)
    vs = next(st for st in ffprobe(master)["streams"] if st["codec_type"] == "video")
    w, h = vs["width"], vs["height"]
    k = min(1, 1920 / max(w, h))  # 긴 변 1920(1080p)을 넘을 때만 줄임 — 마스터보다 키우지 않음
    kw, kh = round(w * k / 2) * 2, round(h * k / 2) * 2
    vf = [f"scale={kw}:{kh}"]
    if subs_mode == "burn":
        vf += drawtext(p, [t for t in titles if t[3] == "sub"], 0.0, T + 1, kw, kh)
    maps = ["-map", "0:v", "-map", "0:a"] + (["-map", "0:s?", "-c:s", "mov_text"] if subs_mode == "embed" else [])
    log = WS / "kakao_2pass"
    for _ in range(2):
        common = ["-vf", ",".join(vf), "-c:v", "libx264", "-preset", "slow", "-profile:v", "high", "-level", "4.1",
                  "-b:v", f"{v}k", "-pix_fmt", "yuv420p",
                  "-passlogfile", str(log)]
        run(["-y", "-v", "error", "-i", str(master), *common, "-pass", "1", "-an", "-sn", "-f", "null", "-"],
            total=T, label="카톡용 1/2")
        run(["-y", "-v", "error", "-i", str(master), *maps, *common, "-pass", "2", "-c:a", "aac",
             "-b:a", f"{KAKAO_AUDIO_KBPS}k", "-movflags", "+faststart", str(out_path)], total=T, label="카톡용 2/2")
        if kbps or out_path.stat().st_size <= budget:
            break
        v = int(v * 0.93)
    for f in WS.glob("kakao_2pass*"):
        f.unlink()
    return v, out_path.stat().st_size


def cut_list(items, path, tracks=(), reasons=None, candidates=()):
    """cut_list.md: 맨 위 BGM(구간·곡·고른 이유), 이어서 컷 번호(EDL clips 순서, 자동 삽입 컷은 'Na'), 타임라인 시각,
    원본 파일·구간, 챕터, 선정 이유."""
    lib = bgm_library.load(bgm_library.LIB, {})
    voc = {True: "있음", False: "없음", None: "모름"}
    L = ["# 컷 목록", "", "## BGM", "", "곡을 바꾸려면 EDL의 bgm(전체) 또는 챕터 컷의 bgm을 바꾼다 (예: \"로마 챕터 곡 바꿔줘\").", "",
         "| 구간 | 곡 | 분위기 | BPM | 보컬 | 고른 이유 |", "|---|---|---|---|---|---|"]
    for path_, _, d, at in tracks:
        e = lib.get(bgm_library.rel(path_), {})
        L.append(f"| {tc(float(at))}~{tc(float(at + d))} | {bgm_library.rel(path_)} | {e.get('mood', '-')} | "
                 f"{e.get('bpm', '-')} | {voc.get(e.get('vocal'), '모름')} | {(reasons or {}).get(path_.name, '-')} |")
    if not tracks:
        L.append("| - | BGM 없음 | | | | |")
    if candidates:  # EDL bgm_candidates: 구간마다 후보 2~3곡을 비교한 기록
        L += ["", "## 선곡 후보", "", "| 구간 | 후보 | 분위기 | BPM | 보컬 | 판단 | 선택 |", "|---|---|---|---|---|---|---|"]
        for cand in candidates:
            for k, c_ in enumerate(cand.get("candidates", [])):
                e = lib.get(c_["song"], {})
                L.append(f"| {cand.get('day', '') if k == 0 else ''} | {c_['song']} | {e.get('mood', '-')} | {e.get('bpm', '-')} "
                         f"| {voc.get(e.get('vocal'), '모름')} | {c_.get('note', '')} | {'✓' if c_['song'] in cand.get('chosen', []) else ''} |")
            L.append(f"| | **고른 이유** | | | | {cand.get('reason', '')} | |")
    L += ["", "## 컷", "", "번호는 EDL clips 순서와 같다. 'Na'는 빌드가 N번 앞에 자동으로 넣은 설정 샷(EDL에는 없음).", "",
         "| # | 타임라인 | 길이 | 원본 파일 | 원본 구간 | 챕터 | 선정 이유 | 비고 |", "|---|---|---|---|---|---|---|---|"]
    for it, pos in zip(items, positions(items)):
        flags = [f"x{float(it['rate']):.3g}" if it["rate"] != 1 else "", "J컷" if it["lead"] else "",
                 "L컷" if it["tail"] else "", "펀치인" if it["punch"] else "", "켄 번즈" if it["kb"] else "",
                 "분할 화면" if it["split"] else "", f"대화 {it['gain']:+.1f}dB" if it["gain"] else "",
                 f"바람 줄임({it['wind']:.0%})" if it["wind"] else "", it.get("auto", ""),
                 f"{it['c']['fps']:g}→{float(1 / FRAME):g}fps 변환"
                 if (Fraction(it["c"]["fps_frac"]) * it["rate"] * FRAME).denominator != 1 else ""]
        L.append(f"| {it['n']} | {tc(float(pos * FRAME))} | {float(it['dur'] * FRAME):.2f}s | {it['c']['name']} | "
                 f"{tc(float(it['in']))}~{tc(float(src_out(it)))} | {it['chapter'] or ''} | "
                 f"{it['reason'].replace('|', '/')} | {', '.join(f for f in flags if f)} |")
    path.write_text("\n".join(L) + "\n")


def make_look_compare(items, look, out_path):
    """같은 장면 3컷에 룩마다 입힌 비교 이미지 (Log LUT·카메라 맞춤까지 먼저 적용)."""
    picks = [items[min(len(items) - 1, int(len(items) * f))] for f in (0.2, 0.5, 0.8)]
    frames_ = []
    d = CACHE / "look"
    d.mkdir(parents=True, exist_ok=True)
    for it in picks:
        t = float(it["in"] + it["dur"] * FRAME * it["rate"] / 2)
        base = ",".join(["scale=480:270:force_original_aspect_ratio=decrease", "pad=480:270:-1:-1", *color.chain(it["c"])])
        png = d / f"{it['c']['id']}_{t:.2f}.png"
        run(["-y", "-v", "error", *rotation_opts(it["c"]), "-ss", f"{t:.3f}", "-i", media(it["c"]), "-frames:v", "1", "-vf", base,
             str(png)])
        frames_.append((f"#{it['n']} {it['reason'][:18]}", png))
    return color.look_compare(frames_, out_path, color.COMPARE_STRENGTH, current=look)


def build_dir(root, preset_name, day=None):
    """빌드 결과 폴더 output/{프로젝트}/{프리셋}/{버전}_{MMDD}_{NN}/ (root = OUT). 같은 날 다시 빌드하면 다음 순번."""
    base = f"{VERSION}_{day or datetime.now():%m%d}_"
    d = root / preset_name
    used = [int(p.name[len(base):]) for p in d.glob(base + "*") if p.name[len(base):].isdigit()] if d.exists() else []
    out = d / f"{base}{max(used, default=0) + 1:02d}"
    out.mkdir(parents=True)
    return out


class Tee:
    """print를 화면과 빌드 로그에 같이 기록."""
    def __init__(self, *streams):
        self.streams = streams

    def write(self, x):
        for s in self.streams:
            s.write(x)

    def flush(self):
        for s in self.streams:
            s.flush()


def apply_style(p, edl):
    """highlight처럼 styles가 있는 프리셋: EDL 최상위 "style"로 고른 설정을 덮어씀. EDL "fit_to_bgm"도 반영."""
    if "styles" in p:
        st = edl.get("style", p["default_style"])
        if st not in p["styles"]:
            raise SystemExit(f"알 수 없는 style: {st} (가능: {', '.join(p['styles'])})")
        p = {**p, **p["styles"][st], "style": st}
    if "fit_to_bgm" in edl:
        p = {**p, "fit_to_bgm": bool(edl["fit_to_bgm"])}
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", required=True)
    ap.add_argument("--project", help="프로젝트 (생략하면 마지막에 쓴 프로젝트)")
    ap.add_argument("--edl", help="기본: workspace/{프로젝트}/edl_{preset}.json")
    ap.add_argument("--no-preview", action="store_true", help="리뷰본 없이 FCPXML·SRT·cut_list만")
    ap.add_argument("--burn-subs", action="store_true", help="리뷰본에 대본 자막을 구워 넣음 (기본: 자막 없음)")
    ap.add_argument("--no-overlay", action="store_true", help="리뷰본 모서리의 '#컷번호 · 시각' 끄기")
    ap.add_argument("--final", action="store_true",
                    help="최종본: 마스터(원본 해상도 HEVC 10bit) + 카톡용(1080p H.264 300MB 이하, 화질을 못 지키면 대신 공유용 8Mbps)")
    ap.add_argument("--subs", choices=["burn", "none", "embed"], default="embed",
                    help="최종본 자막: 구워 넣기 / 없음 / mp4 내장(재생할 때 켜고 끔, 기본)")
    ap.add_argument("--wind", choices=["auto", "on", "off"], default="auto",
                    help="현장음 바람 줄이기: auto(바람 중간·심한 컷만, 기본) / on(바람 있는 컷 모두) / off")
    ap.add_argument("--master-height", type=int, help="최종본 마스터 세로 해상도(예: 1080, 1440). 원본보다 크면 원본 그대로")
    ap.add_argument("--kakao-force", action="store_true", help="카톡용 비트레이트가 낮아 화질이 떨어져도 공유용 대신 카톡용을 만듦")
    ap.add_argument("--kakao-subs", choices=["burn", "none", "embed"], default="burn",
                    help="카톡용·공유용 자막 (기본: 굽기 — 휴대폰 기본 플레이어·카톡은 내장 자막을 못 보여 주는 경우가 많음)")
    ap.add_argument("--order-ok", action="store_true", help="시간 역행·같은 구도 반복 검사에 걸려도 그대로 빌드")
    ap.add_argument("--fps-ok", action="store_true", help="원본 fps가 출력 fps와 안 맞는 컷이 있어도 그대로 빌드")
    ap.add_argument("--srt", help="직접 고친 SRT (같은 폴더의 *.map.json 필요) → 대본 수정으로 저장 후 빌드")
    ap.add_argument("--fcp", help="Final Cut 편집용: 렌더 없이 이 묶음 FCPXML(이벤트 하나 + 프로젝트들)에 프로젝트를 넣음. "
                                  "기본은 로컬 원본(media/, 없으면 외장하드 원본) 직접 연결")
    ap.add_argument("--fcp-name", help="--fcp 프로젝트 이름 (예: 오키나와_본편)")
    ap.add_argument("--use-proxies", action="store_true", help="--fcp에서 원본 대신 옛 편집용 사본(proxies/*.mov)을 연결할 때만")
    ap.add_argument("--auto-exposure", action="store_true", help="고정 EDL(locked)에서도 앞뒤 컷 자동 밝기 맞춤(match_exposure) 강제 실행")
    ap.add_argument("--color-ref", help="색감을 따라할 레퍼런스 영상 또는 이미지 파일 경로 (목표 6번)")
    ap.add_argument("--drop-preview", action="store_true", help="EDL의 미리보기 컷과 시작 타이틀을 빼고 (본편만 — 타이틀은 오프닝 마지막 장면에)")
    args = ap.parse_args()
    use_project()
    p = preset(args.preset)
    edl_path = Path(args.edl or WS / f"edl_{args.preset}.json")
    edl = load_json(edl_path)
    if not edl:
        raise SystemExit(f"EDL 없음: {edl_path}")
    p = apply_style(p, edl)
    edl = {**edl, "music": edl.get("music", p.get("music", "continuous"))}  # blocks: "music": true 컷에만 음악
    if args.drop_preview:  # 오프닝이 따로 있음: 미리보기 컷·시작 타이틀(컷 "title", titles.open)은 오프닝 쪽
        edl = {**edl, "preview": False, "titles": {**(edl.get("titles") or {}), "open": ""},
               "clips": [{k: v for k, v in e.items() if k != "title"} for e in edl["clips"]]}
    locked = bool(edl.get("locked"))  # Final Cut에서 가져온 편집(tools/fcp_import.py): 사용자 편집 그대로, 자동 편집 없음
    parts = ([edl["opening"]] if edl.get("opening") else []) + [edl]
    all_ids = {e["clip_id"] for q in parts for e in q["clips"]} | {l["clip_id"] for q in parts for l in q.get("layers", [])}
    if args.srt:
        print(f"고친 SRT 반영: 대본 수정 {subs.import_srt_edits(Path(args.srt))}건 → {subs.FIXES}")
    clips = load_json(MANIFEST)["clips"]
    by_id = {c["id"]: c for c in clips}
    for cid in all_ids | {s["clip_id"] for e in edl["clips"] for s in e.get("split", [])}:
        if cid in by_id and not args.fcp:
            media(by_id[cid])  # 복사본도 외장하드도 없으면 결과 폴더를 만들기 전에 멈춤
    need = sorted({f"  {color.needed_lut(by_id[cid])}: {by_id[cid]['name']}" for cid in all_ids
                   if cid in by_id and color.needed_lut(by_id[cid])})
    if need:  # Log 파일을 LUT 없이 내보내면 색이 빠진 채로 나옴 → 결과 폴더를 만들기 전에 멈춤
        raise SystemExit("Log 파일에 맞는 LUT가 luts/에 없습니다 (Log수정.txt로 일반으로 바꾸거나 LUT를 넣어 주세요):\n"
                         + "\n".join(need[:20]) + (f"\n  … 외 {len(need) - 20}개" if len(need) > 20 else ""))
    match = color.camera_match(clips)  # 카메라 간 색 맞춤 (기준: 카메라설정.txt '색 기준', 없으면 미러리스)
    cam, src_fps, fps = main_camera_fps(edl, p, by_id)
    set_output_fps(fps)  # 슬로우 속도 스냅·프레임 계산이 모두 이 fps 기준
    seam, seam_notes = None, []
    if locked:
        main_part = locked_part(edl, p, by_id, opening=edl.get("role") == "opening")  # 오프닝 단독(FCP용): 날짜 페이드·시간순 검사 제외
        if edl.get("opening"):
            items, l_tracks, l_layers, l_titles, seam, seam_notes = join_opening(locked_part(edl["opening"], p, by_id, "O"), main_part)
            p = {**p, "seam": seam}
        else:
            items, l_tracks, l_layers, l_titles = main_part
    else:
        items = resolve(edl, p, by_id)
    pv = None if locked else preview_plan(edl, items)
    problems = order_check(items, p.get("chronological")) + framing_check(items)
    warns = plan_warnings(items, edl["music"] == "blocks")
    if locked:  # 사용자 편집이 우선: 규칙 충돌은 경고로만 (변경요약.md에도 있음)
        warns, problems = warns + problems, []
    if p.get("preview") and not pv and edl.get("preview") is not False and not locked:
        warns.append("오프닝 미리보기 컷 없음 (vlog 기본: clips 맨 앞에 \"preview\": true, 끄려면 EDL \"preview\": false)")
    if problems and not args.order_ok:  # 렌더 전에 알리고 멈춤
        raise SystemExit("EDL 검사에서 문제가 있습니다 (렌더 전 멈춤):\n  " + "\n  ".join(problems[:30])
                         + (f"\n  … 외 {len(problems) - 30}개" if len(problems) > 30 else "") + "\n의도한 것이면 --order-ok")
    used = used_ranges(items)
    if p.get("establishing") and not locked:
        items = add_establishing(items, clips, used)
    mismatch = fps_report(items)
    fps_lines = [f"  {why}: #{', #'.join(ns)}" for why, ns in mismatch]
    if mismatch and not args.fps_ok:  # 빌드 전에 알리고 멈춤
        raise SystemExit(f"출력 {float(fps):g}fps(주 카메라 {cam}, {float(src_fps):g}fps)와 원본 fps가 정확히 맞지 않는 컷:\n"
                         + "\n".join(fps_lines) + "\n이대로 빌드하려면 --fps-ok")
    if args.fcp:  # 편집용 FCPXML만: 결과는 묶음 파일 옆 '<프로젝트 이름>/' 폴더(로그·SRT·컷 목록·그래픽)
        out = Path(args.fcp).resolve().parent / (args.fcp_name or args.preset)
        out.mkdir(parents=True, exist_ok=True)
    else:
        out = build_dir(OUT, args.preset)
    shutil.copy2(edl_path, out / f"edl_{args.preset}.json")
    log = open(out / f"build_{args.preset}.log", "w")
    sys.stdout, sys.stderr = Tee(sys.stdout, log), Tee(sys.stderr, log)
    print(f"빌드 {datetime.now():%Y-%m-%d %H:%M} {args.preset}{' / ' + p['style'] if 'style' in p else ''} ← {edl_path}")
    print(f"출력 {float(fps):g}fps ← 주 카메라 {cam} ({float(src_fps):g}fps, 정배속 분량 기준)")
    for line in fps_lines:
        print(line)
    for w in warns:  # 멈추지 않는 빌드 전 경고
        print(f"  ! 경고: {w}")
    if match:
        print(f"카메라 색 맞춤 (기준 {color.reference()}): " + ", ".join(
            f"{k} WB r×{g['r']:.3f} b×{g['b']:.3f}, 밝기 {g['brightness']:+.3f}, 채도 ×{g['saturation']:.2f}" for k, g in match.items()))
    if not any(len(g) > 6 for c in clips for g in c.get("good", [])):
        print("  ! manifest에 비전 태그 없음(v3 이전 스캔) → 설정 샷/180도/점프컷/켄 번즈 건너뜀. 1_scan 다시 실행 필요")
    if not locked:
        fix_direction(items, reorder=not p.get("chronological"))
    dips = mark_day_fades(items) if edl.get("day_fade", p.get("day_fade")) else 0
    expo = match_exposure(items) if not locked or args.auto_exposure else 0
    # BGM: EDL에 곡이 있으면 그 곡(항상 우선), 없으면 라이브러리에서 자동 선곡 → 이유는 cut_list.md 맨 위
    project = Path((load_json(MANIFEST) or {}).get("source") or "project").name
    video = bgm_library.video_id(project, args.preset)
    reasons = {}
    if locked:
        for t_ in l_tracks:
            reasons[t_[0].name] = "Final Cut에서 정한 위치"
    elif edl.get("bgm"):
        for n_ in ([edl["bgm"]] if isinstance(edl["bgm"], str) else edl["bgm"]):
            reasons[Path(n_).name] = edl.get("bgm_reason") or "EDL 지정곡"
    elif not any(e.get("bgm") for e in edl["clips"]):
        lo_, hi_ = p["target_duration"]
        target = (lo_ + hi_) / 2 if args.preset == "pre_wedding" or p["fit_to_bgm"] else None
        seed = edl.get("bgm_seed", bgm_library.default_seed(video))  # 같은 영상이면 같은 시드 → 재빌드해도 같은 곡
        song, why = bgm_library.pick(args.preset, p.get("style"), target, video=video, seed=seed)
        print(f"BGM {'자동 선곡: ' + song if song else '없음'} — {why} (무작위 시드 {seed}, 바꾸려면 EDL bgm_seed)")
        if song:
            edl = {**edl, "bgm": song}
            reasons[Path(song).name] = why
    if p["fit_to_bgm"] and edl.get("bgm") and not edl.get("bgm_end") and not locked:  # 긴 곡은 후렴 뒤 자연스러운 곳에서 끝냄
        first = bgm_path(edl["bgm"] if isinstance(edl["bgm"], str) else edl["bgm"][0])
        e_ = bgm_library.load(bgm_library.LIB, {}).get(bgm_library.rel(first), {})
        st_ = edl.get("bgm_start") or e_.get("start") or 0
        if (e_.get("end") or duration(first)) - st_ > FIT_MAX:
            edl = {**edl, "bgm_end": song_end(first, st_)}
            print(f"곡이 {FIT_MAX}초보다 길어 {tc(edl['bgm_end'])}에서 페이드로 끝냄: {first.name}")
    for cand in edl.get("bgm_candidates", []):  # 날짜(구간)별 후보 비교 결과: 고른 곡의 이유
        for song in cand.get("chosen", []):
            reasons[Path(song).name] = f"{cand.get('day', '')}: {cand.get('reason', '')}"
    for e in edl["clips"]:
        if e.get("bgm"):
            reasons.setdefault(Path(e["bgm"]).name, e.get("bgm_reason") or f"EDL 지정곡 ({e.get('chapter') or '챕터'}부터)")
    tracks, beats, bars = (l_tracks, [], []) if locked else bgm_tracks(edl, items, speech=aroll_ranges(items), preview=pv)
    if p["beat_sync"] and beats:
        snap_to_beats(items, beats, *p["cut_len"])
    if p.get("beat_snap") == "music_only" and beats:
        for _ in range(2):  # 박에 맞추면 컷 길이가 바뀌어 곡 바뀜 위치도 조금 움직임 → 한 번 더
            snapped = snap_music_cuts(items, beats, bars)
            pv = preview_plan(edl, items)  # 미리보기 안 컷이 박에 맞춰 움직여도 끝은 다시 마디에
            tracks, beats, bars = bgm_tracks(edl, items, speech=aroll_ranges(items), preview=pv)
    if p["fit_to_bgm"] and tracks and not locked:
        limit = frames(tracks[0][3] + tracks[0][2])  # 곡 하나 길이 (반복분 제외)
        kept, pos = [], 0
        for it in items:
            if pos >= limit:
                break
            it["dur"] = min(it["dur"], limit - pos)
            kept.append(it)
            pos += it["dur"]
        items = kept
    if p.get("jl_cut") and not locked:
        split_edits(items, *p["jl_cut"])
    if locked:
        layers = l_layers
    else:
        layers = (fix_jumps(items, clips, used) if p.get("jump_fix") else []) + cover_layers(items)
    total = sum(it["dur"] for it in items)
    T = float(total * FRAME)
    notes = []
    if args.final:
        kv, ok = kakao_plan(T)
        share = not ok and not args.kakao_force  # 300MB와 충돌하면 카톡용 대신 공유용(구글 드라이브 링크)
        if share:
            notes.append(f"카톡용 건너뜀: {T / 60:.1f}분을 300MB에 넣으면 영상 {kv}kbps(기준 {KAKAO_MIN_KBPS}) → 공유용 {SHARE_KBPS}kbps로")
    if dips:
        notes.append(f"날짜 전환 페이드 투 블랙 {dips}곳")
    notes += seam_notes
    if seam:
        notes.append(f"오프닝 {float(seam):.1f}초 → 0.5초 어두워졌다 본편(현장음과 함께)")
    if expo:
        notes.append(f"밝기 맞춤 {expo}컷 (하얗게 날아가거나 너무 어두운 컷 → 앞뒤 컷에 맞춤, cut_list 비고)")
    if pv:
        notes.append(f"오프닝 미리보기 {float(pv['end'] * FRAME):.1f}초 ({pv['path'].name if pv['path'] else '곡 없음'}), " + (
            f"본편 음악은 음악 블록 {len(music_blocks(items))}개에만" if edl["music"] == "blocks" else
            f"본편 음악은 {float(Fraction(edl.get('music_delay', MUSIC_DELAY))):g}초 뒤 {float(MUSIC_IN):g}초 페이드인"))
    mark_wind(items, args.wind, notes)
    level_dialogue(items, notes)
    if not locked:
        tracks, *_ = bgm_tracks(edl, items, speech=aroll_ranges(items), preview=pv)  # 컷 길이가 확정된 뒤 곡 위치 다시 계산
    if p.get("beat_snap") == "music_only" and beats:
        notes.append(f"음악만 나오는 구간 컷 {snapped}곳을 박에 맞춤")
    W, H = p.get("canvas") or ((1920, 1080) if args.fcp and args.use_proxies else (3840, 2160))
    gfx = gfx_images(W, H, p, WS / "gfx")
    shutil.copytree(WS / "gfx", out / "gfx", dirs_exist_ok=True)  # FCPXML은 결과 폴더의 사본을 가리킴
    layers += motion_layers(p, items, total, W, H, gfx)
    look_cfg = {**(p.get("look") or {}), **(edl.get("look") or {})}
    look = (look_cfg.get("name"), float(look_cfg.get("strength", 0)))
    ref_cfg = color.ref_config({"color_ref": args.color_ref} if args.color_ref else edl)
    if ref_cfg:
        cube = color.ref_lut(ref_cfg, clips)
        look = (str(cube), float(ref_cfg["strength"]))
        notes.append(f"레퍼런스 색감 적용: {Path(ref_cfg['path']).name} (강도 {round(look[1] * 100)}%, LUT {cube.name})")
    # 덕킹은 음악이 흐르는 곳의 대사만 (음악 블록 모드: 블록 안 짧은 감탄)
    ducks = [r for r in aroll_ranges(items) if any(at < r[1] and r[0] < at + d for _, _, d, at in tracks)] \
        if p["duck_db"] else []
    blk = {i for a, b in music_blocks(items) for i in range(a, b)} if edl["music"] == "blocks" else set()
    for o in fade_overlaps(tracks, live_ranges(items, blk), T):
        print(f"  ! 경고: 음악 페이드가 대사와 겹침 {o}")
    titles = l_titles if locked else title_events(p, edl, items, total)
    sfx = sfx_events(p, items, titles)
    lo, hi = p["target_duration"]
    note = "" if lo <= T <= hi else f"  (목표 {lo}~{hi}초 벗어남)"
    print(f"타임라인 {len(items)}컷, {tc(T)}{note}")
    print(f"  설정 샷 {sum(it['n'].endswith('a') for it in items)} / 컷어웨이 "
          f"{sum(l['lane'] == LANE['cutaway'] and l['kind'] == 'clip' for l in layers)} / 펀치인 "
          f"{sum(bool(it['punch']) for it in items)} / J컷 {sum(it['lead'] > 0 for it in items)} / L컷 "
          f"{sum(it['tail'] > 0 for it in items)} / 켄 번즈 {sum(bool(it['kb']) for it in items)}")
    print(f"  색: Log LUT {sum(bool(color.log_lut(it['c'])) for it in items)}컷 / 룩 {look[0] or '없음'} {round(look[1] * 100)}%")
    for n in notes + list(dict.fromkeys(SUB_LOG)):
        print("  " + n)

    if args.fcp:
        name = args.fcp_name or args.preset
        single = out / f"{name}.fcpxml"
        if args.use_proxies:
            ready = [c for c in clips if (c.get("proxy") or {}).get("ok") and (WS / c["proxy"]["path"]).exists()]
        else:
            ready = [c for c in clips if (c.get("local") and Path(c["local"]).exists()) or (c.get("path") and Path(c["path"]).exists())] or list(clips)
        build_fcpxml(args.preset, p, items, tracks, ducks, titles, sfx, layers, total, single, img_dir=out / "gfx",
                     proxies=args.use_proxies, event_clips=ready, project_name=name, event_name=project)
        fcpxml_io.merge_project(args.fcp, single)
        fcp_snapshot(out.parent / f"{name}.export.json", name, args.preset, edl_path, items, tracks, layers, titles)
        kind_lbl = "편집용 사본" if args.use_proxies else "원본(로컬 복사본 우선)"
        print(f"FCPXML({kind_lbl}) → {args.fcp} 프로젝트 '{name}' (이벤트 '{project}'에 클립 {len(ready)}개"
              + (f", 미디어가 없는 {len(clips) - len(ready)}개는 빠짐)" if len(ready) < len(clips) else ")"))
        cut_list(items, out / "cut_list.md", tracks, reasons, edl.get("bgm_candidates", []))
        srt = out / f"{name}_subtitles.srt"
        print(f"자막 {write_srt(titles, srt)}개 → {srt}")
        return
    fcpxml = out / f"{args.preset}.fcpxml"
    build_fcpxml(args.preset, p, items, tracks, ducks, titles, sfx, layers, total, fcpxml, img_dir=out / "gfx")
    print(f"FCPXML → {fcpxml}  (효과음 {len(sfx)}개, 레이어 {len(layers)}개)")
    srt = out / f"{args.preset}_subtitles.srt"
    print(f"자막 {write_srt(titles, srt, None if locked else items)}개 → {srt}")
    if p.get("subtitles") and not locked:
        nc, ng = subtitle_review(items, out / "subtitle_review.md")
        print(f"자막 확인 목록 → {out / 'subtitle_review.md'} (확인 필요 {nc}, 버림 {ng})")
    cut_list(items, out / "cut_list.md", tracks, reasons, edl.get("bgm_candidates", []))
    bgm_library.record_usage(video, sorted({bgm_library.rel(t[0]) for t in tracks}), out)
    print(f"컷 목록 → {out / 'cut_list.md'}")
    args_r = (items, tracks, ducks, titles, sfx, layers, total, srt, look)
    if args.final:
        prof = profile("master", p, items, args.master_height)
        master = out / f"{args.preset}_master.mp4"
        print(f"마스터 렌더: {prof['W']}x{prof['H']} HEVC 10bit, 자막 {args.subs}")
        render(args.preset, p, prof, *args_r, master, subs_mode=args.subs)
        ks = "none" if args.subs == "burn" and args.kakao_subs == "burn" else args.kakao_subs  # 마스터에 이미 구웠으면 또 굽지 않음
        small = out / f"{args.preset}_{'공유용' if share else 'kakao'}.mp4"
        v, size = kakao(master, small, T, subs_mode=ks, p=p, titles=titles, kbps=SHARE_KBPS if share else None)
        print(f"마스터(보관용) → {master} ({master.stat().st_size / 1e9:.2f}GB)")
        print(f"{'공유용' if share else '카톡용'} → {small} ({size / 1e6:.0f}MB, 영상 {v}kbps, 자막 {args.kakao_subs})")
    elif not args.no_preview:
        review = out / f"review_{args.preset}.mp4"
        render(args.preset, p, profile("review", p, items), *args_r, review,
               subs_mode="burn" if args.burn_subs else "none", overlay=not args.no_overlay)
        print(f"리뷰본 → {review}")
        print(f"룩 비교 → {make_look_compare(items, look, out / 'look_compare.jpg')}")


if __name__ == "__main__":
    main()
