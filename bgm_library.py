"""BGM 라이브러리: 분류(bgm/library.json)와 자동 선곡. 실행: .venv/bin/python bgm_library.py [pick … | split <파일>]

분류 규칙 (우선순위: bgm/분류수정.txt > 사용자가 둔 분위기 폴더 > 자동 판정)
- bgm/ 바로 아래 곡만 분위기 폴더(upbeat/chill/emotional/funny)로 옮긴다. 분위기 폴더 안 곡은 사용자가 정한 것
  (직접 옮긴 곡 포함) → 다시 분류하지 않고 폴더 이름이 분위기. 그 밖의 하위 폴더(앨범 등)는 분석해 기록만 하고 옮기지 않음.
- bgm/분류수정.txt에 적은 곡은 그 분위기·보컬을 쓰고 자동 분류하지 않는다 (앨범 폴더 곡을 고치는 방법).
- 음악이 아니거나 재생이 안 되는 파일(DRM 포함), 10초 이하의 짧은 소리(효과음 후보), 같은 곡 중복은 옮기지 않고 알리기만.
- 15분 이상 파일은 플레이리스트로 보고 선곡에서 뺀다. `split`으로 곡 사이 무음 기준으로 나눠 새 폴더에 저장할 수 있다(원본 그대로).
- 곡의 실제 시작·끝(앞뒤 무음·작은 잡음 제외)을 기록하고, 빌드는 그 구간만 쓴다 (원본 파일은 수정하지 않음).
- 보컬 유무: 소리만으로는 믿을 만한 추정이 안 됨(실측: 같은 곡의 보컬판·연주판은 구분돼도 곡끼리는 기준선이 안 그어짐)
  → 파일 이름 단서(Instrumental/Piano Ver./가사·lyrics·Official Video, 같은 이름의 Instrumental판 존재)만 쓰고 나머지는 None(모름).

선곡 규칙 (EDL에 bgm이 없을 때, 사용자가 지정한 곡이 항상 우선)
- 프리셋·style 분위기: vlog → chill·emotional·funny / highlight upbeat → upbeat /
  highlight cinematic·wedding·pre_wedding → emotional 우선(chill 다음)
- vlog처럼 대화가 많으면 보컬 없는 곡 우선, pre_wedding·fit_to_bgm은 목표 길이에 가까운 곡
- 최근에 다른 영상에 쓴 곡은 되도록 피함 (bgm/usage.json)
- 동점이면 다른 영상에 쓴 횟수가 적은 곡, 그래도 같으면 시드를 정한 무작위 (같은 시드면 다시 빌드해도 같은 곡)
"""
import argparse
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from common import AUDIO_EXT, BGM_DIR, MOODS, ROOT, Stalled, duration, ffmpeg, ffmpeg_stream

LIB = BGM_DIR / "library.json"
USAGE = BGM_DIR / "usage.json"
FIX = BGM_DIR / "분류수정.txt"
FEATURE_VER = 2      # 판정 지표가 바뀌면 올려서 다시 분석
SFX_MAX = 10.0       # 이 이하 길이는 효과음 후보
PLAYLIST_MIN = 900   # 15분 이상이면 여러 곡을 이어 붙인 플레이리스트로 봄
# 플레이리스트 분할: 0.1초 RMS가 SPLIT_DB 이하로 SPLIT_GAP초 이상이면 곡 경계 후보. 실제 J-POP 플레이리스트의 곡 사이는
# 0.3~2.5초 · -40~-180dB라 'ffmpeg silencedetect -45dB 1.5초'로는 3조각만 나왔음. SPLIT_MERGE초 안의 후보는 가장 긴 무음 하나로
SPLIT_DB, SPLIT_GAP, SPLIT_MERGE = -40, 0.2, 10
SPLIT_MIN = 60       # 이보다 짧은 조각이 생기면 양쪽 경계 중 무음이 짧은 쪽을 버림 (곡 중간의 짧은 정적)
SPLIT_MULTI = 420    # 나눈 뒤에도 7분 넘는 조각은 곡 사이 무음 없이 이어진 여러 곡일 수 있음 → 이름에 표시하고 선곡에서 뺌
MULTI = "(여러 곡)"
DRM_EXT = {".m4p"}
JUNK = {".ds_store"}
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])  # Krumhansl 장조
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
# epic은 자동 선곡에 넣지 않음 (사용자가 EDL에서 곡을 지정할 때만)
PRESET_MOODS = {"vlog": ["chill", "emotional", "funny"], "upbeat": ["upbeat"], "cinematic": ["emotional", "chill"],
                "wedding": ["emotional", "chill"], "pre_wedding": ["emotional", "chill"], "short": ["upbeat", "funny"]}
RECENT_DAYS = 60
INST_WORDS = ("instrumental", "inst.", "(inst)", "inst ver", "off vocal", "karaoke", "piano ver", "guitar)", "-guitar",
              "orchestra ver", "music box")
# 보컬 판정: 음원 분리(Demucs, 별도 가상환경 .venv-vocal)가 있으면 그 결과, 애매하거나 없으면 파일 이름 단서.
# 실측(진격의 거인 보컬판/연주판 3쌍): 보컬판 보컬 비율 0.28~0.31·들리는 1초 창 75~93%, 연주판 0.002 이하·0%
VOCAL_PY = ROOT / ".venv-vocal" / "bin" / "python"
VOCAL_ON, VOCAL_OFF = (0.3, 0.05), (0.05, 0.01)  # (들리는 창 비율, 보컬 에너지 비율)
VOCAL_WORDS = ("가사", "lyrics", "official video", "official mv", " mv", "歌詞", "feat.")
FIX_HEADER = """# 분류 수정 — 자동 판정보다 항상 우선. 여기 적은 곡은 다시 자동 분류하지 않습니다.
# 형식: 곡 이름 = 분위기, 보컬 있음/없음      (보컬은 생략 가능)
# 분위기: upbeat / chill / emotional / funny / epic (epic은 자동 선곡에 안 쓰임)
# 곡 이름은 파일 이름(확장자 빼고)이나 그 일부. 여러 곡에 맞으면 적용하지 않고 알려 줌.
# 예)
# 08. 前前前世 [movie ver.] = upbeat, 보컬 있음
# Howl's Moving Castle Theme = emotional, 보컬 없음
"""


def nfc(s):
    return unicodedata.normalize("NFC", s)


def rel(p):
    """bgm/ 기준 경로 (bgm/ 밖이면 전체 경로 — 라이브러리에 없는 곡으로 취급)."""
    try:
        return nfc(str(Path(p).relative_to(BGM_DIR)))
    except ValueError:
        return nfc(str(p))


def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def pcm(path, start=0.0, length=None, sr=22050):
    args = ["-v", "error", "-ss", f"{start:.2f}"] + (["-t", f"{length:.2f}"] if length else []) + \
        ["-i", str(path), "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    return np.frombuffer(ffmpeg(args, binary=True, label=f"읽기 {Path(path).name}").stdout, np.float32)


def features(path):
    """곡 가운데쯤 60초로 템포·음 밀도·장단조·밝기·음량·타악기 비율·플럭스 (긴 파일도 일부만 읽음)."""
    import librosa
    total, sr = duration(path), 22050
    y = pcm(path, max(0.0, min(total * 0.3, total - 60)), 60, sr)
    if len(y) < sr * 3:
        raise ValueError("소리를 읽을 수 없음")
    oenv = librosa.onset.onset_strength(y=y, sr=sr)
    slow = float(librosa.feature.tempo(onset_envelope=oenv, sr=sr, start_bpm=90)[0])
    fast = float(librosa.feature.tempo(onset_envelope=oenv, sr=sr, start_bpm=120)[0])
    _, P = librosa.effects.hpss(y)
    perc = float(np.sum(P ** 2) / (np.sum(y ** 2) + 1e-9))
    flux = float(np.mean(oenv))
    bpm = choose_bpm(slow, fast, perc, flux)
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr).mean(1)
    fit = lambda prof: max(np.corrcoef(np.roll(prof, k), chroma)[0, 1] for k in range(12))
    return {"ver": FEATURE_VER, "bpm": round(bpm, 1), "bpm_candidates": [round(slow, 1), round(fast, 1)],
            "onsets": round(len(librosa.onset.onset_detect(onset_envelope=oenv, sr=sr)) / (len(y) / sr), 2),
            "major": bool(fit(MAJOR) >= fit(MINOR)), "bright": round(float(np.mean(librosa.feature.spectral_centroid(y=y, sr=sr)))),
            "rms_db": round(float(20 * np.log10(np.mean(librosa.feature.rms(y=y)) + 1e-9)), 1),
            "perc": round(perc, 3), "flux": round(flux, 2), "fingerprint": [round(float(v), 3) for v in chroma]}


def choose_bpm(slow, fast, perc, flux):
    """템포 옥타브: 타악기가 이끄는 곡만 빠른 쪽 후보(120 기준)를 믿음. 느린 곡을 두 배로(꽃날 76→144),
    빠른 곡을 절반으로(前前前世) 잘못 읽는 것 방지."""
    return fast if perc >= 0.15 and flux >= 1.2 else slow


def mood_of(f):
    """→ (분위기, 근거). shortcut: 규칙 기반 (기준곡 실측으로 맞춤: 빠른 팝·록은 음량 -10dB 이상, 잔잔한 곡은 -11dB 이하).
    틀리면 bgm/분류수정.txt에 적거나 파일을 다른 분위기 폴더로 옮기면 그게 정답이 됨."""
    t, o, maj, br, r = f["bpm"], f["onsets"], f["major"], f["bright"], f["rms_db"]
    perc, flux = f.get("perc", 0), f.get("flux", 0)
    key = "장조" if maj else "단조"
    # epic(웅장): 크고 강렬한데 단조이거나 어두움 → 진격의 거인 전투곡 등. 밝은 여행 영상에 뽑히지 않게 자동 선곡에서 뺌.
    # 실측: J-POP·君の名は 보컬곡은 밝기 2700 이상 또는 장조, 스パークル(1742)은 타악 0.06, Vaundy 무희(1067)는 플럭스 1.92
    if r > -12 and flux >= 1.0 and ((not maj and br < 2900) or (br < 2300 and perc >= 0.1 and flux < 1.5)):
        return "epic", f"크고 강렬함({r}dB)·{key}·어두운 음색(밝기 {br})"
    if r >= -10.5:
        return "upbeat", f"음량 큼({r}dB)·에너지 높음·{t:.0f}BPM"
    if flux >= 1.6 and o >= 4 and r >= -12.5:
        return "upbeat", f"타격감 큼(플럭스 {flux})·음이 촘촘({o}/초)·{t:.0f}BPM"
    if maj and perc >= 0.3 and flux >= 1.5:
        return "funny", f"장조·리듬 악기 위주(타악 {perc:.0%})·통통 튐"
    if r < -18:
        return "emotional", f"조용함({r}dB)·{key}·{t:.0f}BPM"
    if not maj or (t < 95 and o < 2.5):
        return "emotional", f"{key}·{'느림' if t < 95 else '보통'}({t:.0f}BPM)·음 밀도 {o}/초"
    return "chill", f"{key}·{t:.0f}BPM·음량 {r}dB (빠르지도 슬프지도 않음)"


def song_bounds(path, total):
    """곡의 실제 시작·끝(초): 0.5초 단위 음량이 곡 본체(중앙값)보다 15dB 이상 작은 앞뒤 구간(무음·작은 잡음)을 뺌.
    shortcut: 영상 인트로의 말소리처럼 음량이 큰 비음악은 못 거름."""
    x = pcm(path, sr=8000)
    hop = 4000
    if len(x) < hop * 4:
        return 0.0, round(total, 1)
    db = 20 * np.log10(np.sqrt(np.mean(x[:len(x) // hop * hop].reshape(-1, hop) ** 2, 1)) + 1e-9)
    body = np.median(db[db > -60]) if np.any(db > -60) else -60
    ok = db >= body - 15
    run_ = np.convolve(ok, np.ones(4, int), "valid") == 4  # 2초 이상 이어져야 곡이 시작된 것
    if not run_.any():
        return 0.0, round(total, 1)
    i, j = int(np.argmax(run_)), len(run_) - 1 - int(np.argmax(run_[::-1])) + 3
    return round(i * 0.5, 1), round(min(total, (j + 1) * 0.5), 1)


def vocal_of(path, siblings):
    """→ (True/False/None, 근거). 파일 이름 단서만 씀 (소리로는 믿을 만한 추정이 안 됨)."""
    name = nfc(Path(path).stem).lower()
    if any(w in name for w in INST_WORDS):
        return False, "이름에 Instrumental/Piano 등"
    if any(w in name for w in VOCAL_WORDS):
        return True, "이름에 가사/lyrics/Official Video 등"
    base = re.sub(r"\s*\(.*?\)|\s*\[.*?\]", "", name).strip()
    for s in siblings:
        sn = nfc(Path(s).stem).lower()
        if s != path and "instrumental" in sn and re.sub(r"\s*\(.*?\)|\s*\[.*?\]", "", sn).strip() == base:
            return True, "같은 이름의 Instrumental판이 따로 있음"
    return None, "모름 (이름 단서 없음)"


def separate(paths, log=print):
    """음원 분리로 보컬 측정 → {rel: {share, active, sec}}. .venv-vocal이 없으면 {} (이름 단서만 씀)."""
    if not paths or not VOCAL_PY.exists():
        return {}
    log(f"  보컬 판정(음원 분리) {len(paths)}곡 — 곡당 약 5초")
    req = [{"path": str(p), "start": 0.0, "end": duration(p)} for p in paths]
    r = subprocess.run([str(VOCAL_PY), str(ROOT / "tools" / "vocal_detect.py")], input=json.dumps(req), text=True,
                       stdout=subprocess.PIPE, stderr=None, timeout=120 + 60 * len(req))
    if r.returncode:
        log(f"  ! 음원 분리 실패(종료 코드 {r.returncode}) → 이번에는 이름 단서만 씀")
        return {}
    return {rel(Path(k)): v for k, v in json.loads(r.stdout).items()}


def vocal_from_sep(v):
    """음원 분리 결과 → (True/False/None, 근거)."""
    if not v:
        return None, None
    basis = f"음원 분리: 보컬 비율 {v['share']:.2f}, 들리는 구간 {v['active']:.0%}"
    if v["active"] >= VOCAL_ON[0] and v["share"] >= VOCAL_ON[1]:
        return True, basis
    if v["active"] < VOCAL_OFF[0] and v["share"] < VOCAL_OFF[1]:
        return False, basis
    return None, basis + " (애매)"


def load_fixes(path=None):
    """bgm/분류수정.txt → [(이름, 분위기, 보컬 True/False/None, 원래 줄)], 형식 오류 줄 목록. 없으면 안내 머리말로 만든다."""
    path = path or FIX
    if not path.exists():
        path.write_text(FIX_HEADER)
    rows, bad = [], []
    for line in path.read_text().splitlines():
        s = line.split("#", 1)[0].strip()
        if not s:
            continue
        m = re.match(r"(.+?)\s*=\s*(\w+)\s*(?:,\s*보컬\s*(있음|없음))?\s*$", s)
        if not m or m.group(2) not in MOODS:
            bad.append(line)
            continue
        rows.append((nfc(m.group(1)).lower(), m.group(2), {"있음": True, "없음": False}.get(m.group(3)), line.strip()))
    return rows, bad


def fix_for(stem, stems, fixes):
    """이 파일에 적용할 수정 줄: 이름이 정확히 같으면 그 줄, 아니면 이 파일에만 들어맞는 부분 이름."""
    s = nfc(stem).lower()
    for name, mood, voc, line in fixes:
        if name == s:
            return mood, voc, line
    for name, mood, voc, line in fixes:
        if name in s and sum(name in o for o in stems) == 1:
            return mood, voc, line
    return None


def scan(move=True, log=print):
    """bgm/ 전체를 분류해 library.json 갱신. bgm/ 바로 아래 곡은 분위기 폴더로 옮김. → (라이브러리, 보고용 dict)"""
    lib = load(LIB, {})
    report = {"moved": [], "kept": [], "not_music": [], "sfx": [], "playlist": [], "dups": [], "fix_unmatched": [],
              "fix_bad": []}
    fixes, report["fix_bad"] = load_fixes()
    files = sorted(p for p in BGM_DIR.rglob("*") if p.is_file() and p.name not in ("library.json", "usage.json")
                   and nfc(p.name) != nfc(FIX.name))
    audio = [p for p in files if p.suffix.lower() in AUDIO_EXT]
    stems = [nfc(p.stem).lower() for p in audio]
    for p in files:
        if p.suffix.lower() in DRM_EXT:
            report["not_music"].append((rel(p), "DRM 보호 파일 (재생 불가)"))
        elif p.suffix.lower() not in AUDIO_EXT and p.name.lower() not in JUNK:
            report["not_music"].append((rel(p), f"음악 파일 아님 ({p.suffix or '확장자 없음'})"))
    seen_keys, used_fix = set(), set()
    # 보컬 측정이 없는 곡만 음원 분리 (새 곡·바뀐 곡). 효과음 후보·플레이리스트·'(여러 곡)'은 뺌
    need = []
    for p in audio:
        e = lib.get(rel(p))
        st = p.stat()
        if e and e.get("key") == f"{st.st_size}-{int(st.st_mtime)}" and e.get("ver") == FEATURE_VER and "vocal_sep" in e:
            continue
        length = e["duration"] if e else duration(p)
        if SFX_MAX < length < PLAYLIST_MIN and MULTI not in nfc(p.stem):
            need.append(p)
    seps = separate(need, log)
    for i, p in enumerate(audio, 1):
        r = rel(p)
        st = p.stat()
        key = f"{st.st_size}-{int(st.st_mtime)}"
        e = lib.get(r)
        top = p.parent == BGM_DIR
        in_mood = p.parent.parent == BGM_DIR and p.parent.name in MOODS
        if not (e and e.get("key") == key and e.get("ver") == FEATURE_VER):
            log(f"  [{i}/{len(audio)}] 분석 {r}")
            length = duration(p)
            old = e or {}
            e = {"key": key, "duration": round(length, 1), "auto_moved": old.get("auto_moved", False)}
            if length <= 0:
                report["not_music"].append((r, "재생 안 됨 (읽을 수 없음, DRM 가능성)"))
                continue
            try:
                e.update(features(p))
                if SFX_MAX < length < PLAYLIST_MIN:
                    e["start"], e["end"] = song_bounds(p, length)
            except (SystemExit, ValueError) as err:
                report["not_music"].append((r, f"재생 안 됨 ({str(err)[:60]})"))
                continue
        e["mood_auto"], e["reason"] = mood_of(e)  # 규칙이 바뀌면 다시 분석하지 않고 바로 반영
        if r in seps:
            e["vocal_sep"] = seps[r]
        e["vocal_auto"], e["vocal_basis"] = vocal_of(str(p), [str(a) for a in audio])
        sv, sb = vocal_from_sep(e.get("vocal_sep"))
        if sv is not None:
            e["vocal_auto"], e["vocal_basis"] = sv, sb
        elif sb:
            e["vocal_basis"] += f"; {sb}"
        length = e["duration"]
        if length <= SFX_MAX:  # 효과음 후보: 기록만(선곡·표에서 제외), 옮기지 않음
            report["sfx"].append((r, length, "text_pop" if length <= 0.6 else "highlight" if e["onsets"] >= 3 else "transition"))
            lib[r] = {**e, "mood": None, "sfx_candidate": True}
            seen_keys.add(r)
            continue
        fx = fix_for(p.stem, stems, fixes)
        e.pop("fix", None)
        e["vocal"] = e["vocal_auto"]
        if fx:  # 분류수정.txt가 항상 우선, 자동 판정은 쓰지 않음
            e["mood"], e["fix"] = fx[0], fx[2]
            if fx[1] is not None:
                e["vocal"], e["vocal_basis"] = fx[1], "분류수정.txt"
            used_fix.add(fx[2])
        else:
            # 사용자가 둔 폴더만 판정보다 우선. 예전에 자동으로 옮긴 곡은 규칙이 바뀌면 새 판정을 따름(파일은 그대로)
            e["mood"] = p.parent.name if in_mood and not e.get("auto_moved") else e["mood_auto"]
        e["placed_by"] = ("user" if not e.get("auto_moved") else "auto") if in_mood else "top" if top else "album"
        if length >= PLAYLIST_MIN or MULTI in nfc(p.stem):  # 여러 곡을 이어 붙인 파일: 분위기가 의미 없어 옮기지 않고 선곡에서도 뺌
            report["playlist"].append((r, length))
        elif top and move:
            dest = BGM_DIR / e["mood"] / p.name
            if dest.exists():
                report["kept"].append((r, f"옮길 자리에 같은 이름 파일이 있어 그대로 둠: {rel(dest)}"))
            else:
                shutil.move(str(p), str(dest))
                e["auto_moved"], e["placed_by"] = True, "auto"
                report["moved"].append((r, e["mood"]))
                r = rel(dest)
        lib[r] = e
        seen_keys.add(r)
    report["fix_unmatched"] = [line for _, _, _, line in fixes if line not in used_fix]
    lib = {k: v for k, v in lib.items() if k in seen_keys}  # 지워졌거나 옮겨진 옛 항목 정리
    LIB.write_text(json.dumps(lib, ensure_ascii=False, indent=1))
    report["dups"] = duplicates(lib)
    return lib, report


def envelope(path, sr=8000):
    """0.1초마다 RMS(dB). 긴 플레이리스트도 메모리에 다 올리지 않게 60초씩 스트리밍."""
    hop = sr // 10
    proc, watch = ffmpeg_stream(["-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"])
    out = []
    while buf := proc.stdout.read(hop * 4 * 600):
        watch.tick()
        x = np.frombuffer(buf[:len(buf) // (hop * 4) * hop * 4], np.float32)
        if len(x):
            out.append(20 * np.log10(np.sqrt(np.mean(x.reshape(-1, hop) ** 2, 1)) + 1e-9))
    proc.wait()
    if watch.stalled:
        raise Stalled(f"읽기가 멈춤: {path}")
    return np.concatenate(out) if out else np.zeros(0)


def split_points(env, total):
    """0.1초 RMS 곡선 → [(시작, 끝)]. 곡 사이 무음 후보 → 가까운 후보는 가장 긴 것 → 짧은 조각은 약한 경계를 버림."""
    q = np.concatenate([[False], env < SPLIT_DB, [False]])
    edge = np.flatnonzero(q[1:] != q[:-1])
    cuts = []  # [가운데 초, 무음 길이]
    for i, j in zip(edge[::2], edge[1::2]):
        mid, length = (i + j) / 20, (j - i) / 10
        if length < SPLIT_GAP or not 1 < mid < total - 1:
            continue
        if cuts and mid - cuts[-1][0] < SPLIT_MERGE:
            if length > cuts[-1][1]:
                cuts[-1] = [mid, length]
        else:
            cuts.append([mid, length])
    while True:
        b = [[0.0, float("inf")], *cuts, [total, float("inf")]]
        short = next((k for k in range(len(b) - 1) if b[k + 1][0] - b[k][0] < SPLIT_MIN), None)
        if short is None or not cuts:
            break
        cuts.pop((short if b[short][1] < b[short + 1][1] else short + 1) - 1)  # 무음이 짧은 쪽 경계를 버림
    bounds = [0.0, *(c[0] for c in cuts), total]
    return [[a, e] for a, e in zip(bounds, bounds[1:])]


def split_playlist(path, log=print):
    """플레이리스트를 곡 사이 무음(SPLIT_DB, SPLIT_GAP초 이상) 기준으로 나눠 bgm/<이름> (분할)/ 에 저장 (원본 그대로, 재인코딩 없음).
    → [(파일, 시작초, 길이초)]. 이미 나눈 폴더가 있으면 그대로 둔다. 너무 긴 조각은 파일명에 MULTI를 붙여 선곡에서 뺀다."""
    path = Path(path)
    total = duration(path)
    out = BGM_DIR / f"{nfc(path.stem)[:40].strip()} (분할)"
    if out.exists() and any(out.iterdir()):
        log(f"  이미 나눔: {rel(out)}")
        return [(f, None, duration(f)) for f in sorted(out.glob("*.mp3"))]
    pieces = split_points(envelope(path), total)
    out.mkdir(exist_ok=True)
    made = []
    for k, (a, b) in enumerate(pieces, 1):
        f = out / f"{k:02d} ({int(a // 60):02d}m{int(a % 60):02d}s){' ' + MULTI if b - a > SPLIT_MULTI else ''}{path.suffix}"
        ffmpeg(["-y", "-v", "error", "-ss", f"{a:.2f}", "-to", f"{b:.2f}", "-i", str(path), "-vn", "-c", "copy", str(f)],
               label=f"분할 {k}")
        made.append((f, a, b - a))
        log(f"    {f.name}: {b - a:.0f}초")
    return made


def duplicates(lib):
    """같은 곡 후보: 길이 차이 2초 이내 + 화음 지문(크로마) 거의 같음. 지우지 않고 알리기만."""
    items = [(k, v) for k, v in lib.items() if "fingerprint" in v]
    groups, used = [], set()
    for i, (a, va) in enumerate(items):
        if a in used:
            continue
        g = [a]
        for b, vb in items[i + 1:]:
            if b not in used and abs(va["duration"] - vb["duration"]) <= 2 and \
                    np.corrcoef(va["fingerprint"], vb["fingerprint"])[0, 1] >= 0.98:
                g.append(b)
                used.add(b)
        if len(g) > 1:
            groups.append(g)
    return groups


def video_id(project, preset):
    return f"{project}:{preset}"


def default_seed(video):
    """같은 영상이면 같은 시드 → 다시 빌드해도 같은 곡 (EDL의 bgm_seed로 바꿀 수 있음)."""
    return int(hashlib.sha1((video or "").encode()).hexdigest()[:8], 16)


def recent_used(exclude_video, days=RECENT_DAYS):
    """최근 days일 안에 '다른 영상'에 쓴 곡들."""
    use = load(USAGE, {})
    cut = (datetime.now() - timedelta(days=days)).isoformat()
    return {song for song, recs in use.items() for r in recs if r["video"] != exclude_video and r["date"] >= cut}


def uses_by_others(video):
    """곡마다 '다른 영상'에 쓴 횟수 (같은 영상의 재빌드는 세지 않음 → 재빌드해도 선곡이 바뀌지 않음)."""
    use = load(USAGE, {})
    return {song: len({r["video"] for r in recs if r["video"] != video}) for song, recs in use.items()}


def record_usage(video, songs, build_dir=""):
    use = load(USAGE, {})
    for s in songs:
        use.setdefault(nfc(s), []).append({"video": video, "date": datetime.now().isoformat(timespec="seconds"),
                                          "build": str(build_dir)})
    USAGE.write_text(json.dumps(use, ensure_ascii=False, indent=1))


def usable_len(e):
    return (e.get("end") or e["duration"]) - (e.get("start") or 0)


def pick(preset, style=None, target=None, moods=None, video=None, exclude=(), talky=None, seed=None):
    """자동 선곡 → (bgm/ 기준 경로, 이유) 또는 (None, 이유). 사용자가 지정한 곡이 있으면 이 함수를 쓰지 않는다."""
    lib = load(LIB, {})
    moods = moods or PRESET_MOODS.get(style or "", PRESET_MOODS.get(preset, ["emotional", "chill"]))
    talky = preset == "vlog" if talky is None else talky
    recent = recent_used(video) if video else set()
    others = uses_by_others(video)
    seed = default_seed(video) if seed is None else seed
    cands = []
    for r, e in lib.items():
        if e.get("mood") not in moods or usable_len(e) < 30 or e["duration"] >= PLAYLIST_MIN or MULTI in r or r in exclude:
            continue
        score, why = moods.index(e["mood"]) * 10, [f"{e['mood']}" + (" (분류수정.txt)" if e.get("fix") else " 폴더")]
        if talky:
            score += {False: 0, None: 4, True: 8}[e.get("vocal")]
            why.append({False: "보컬 없음", None: "보컬 모름", True: "보컬 있음(후순위)"}[e.get("vocal")])
        if target:
            score += abs(usable_len(e) - target) / 10
            why.append(f"길이 {usable_len(e):.0f}초(목표 {target:.0f}초)")
        if r in recent:
            score += 30
            why.append("최근 다른 영상에 씀(후순위)")
        cands.append((round(score, 6), others.get(r, 0), r, why))
    if not cands:
        return None, f"{'/'.join(moods)} 폴더에 쓸 곡이 없음"
    best = min(c[0] for c in cands)
    tier = [c for c in cands if c[0] == best]
    fewest = min(c[1] for c in tier)
    tier2 = sorted((c for c in tier if c[1] == fewest), key=lambda c: c[2])
    _, n_other, r, why = random.Random(seed).choice(tier2)
    if len(tier) > len(tier2):
        why.append(f"동점 중 다른 영상 사용 {n_other}회로 가장 적음")
    if len(tier2) > 1:
        why.append(f"동점 {len(tier2)}곡 중 무작위(시드 {seed})")
    return r, f"자동 선곡: {', '.join(why)}"


def print_report(lib, rep, only=None):
    """표: only가 있으면 그 곡들만 (바뀐 곡만 보여 줄 때)."""
    print("\n| 파일 | 분위기 | BPM | 길이(사용 구간) | 보컬 | 판단 근거 | 위치 |\n|---|---|---|---|---|---|---|")
    for r, e in sorted(((k, v) for k, v in lib.items() if not v.get("sfx_candidate") and (only is None or k in only)),
                       key=lambda kv: (kv[1]["mood"], kv[0])):
        where = {"user": "분위기 폴더(사용자)", "auto": "분위기 폴더로 자동 이동", "album": "앨범 폴더(옮기지 않음)",
                 "top": "bgm/ 바로 아래(옮기지 않음)"}[e["placed_by"]]
        if e["placed_by"] == "auto" and Path(r).parts[0] != e["mood"]:
            where += f" (예전 판정 폴더 {Path(r).parts[0]}/, 파일은 그대로)"
        voc = {True: "있음", False: "없음", None: "모름"}[e.get("vocal")]
        basis = (f"분류수정.txt: {e['fix']}" if e.get("fix") else e["reason"] if e["placed_by"] != "user"
                 else f"사용자가 둔 폴더 (자동 판단은 {e['mood_auto']})")
        mm = lambda x: f"{int(x) // 60}:{int(x) % 60:02d}"
        span = f" ({mm(e['start'])}~{mm(e['end'])})" if e.get("end") and (e["start"] > 0.5 or e["end"] < e["duration"] - 0.5) else ""
        print(f"| {r} | {e['mood']} | {e.get('bpm', '-')} | {mm(round(e['duration']))}{span} | {voc} "
              f"({e.get('vocal_basis', '')}) | {basis} | {where} |")
    if only is not None:
        return
    for title, rows in (("옮김", [f"{a} → {b}/" for a, b in rep["moved"]]),
                        ("음악 아님·재생 안 됨 (옮기지 않음, 선곡 제외)", [f"{a}: {b}" for a, b in rep["not_music"]]),
                        ("효과음 후보 (10초 이하, 옮기지 않음)", [f"{a} ({b:.1f}초) → sfx/{c}/ 제안" for a, b, c in rep["sfx"]]),
                        ("플레이리스트(선곡 제외, split으로 나눌 수 있음)", [f"{a} ({b / 60:.0f}분)" for a, b in rep["playlist"]]),
                        ("같은 곡 중복 후보 (지우지 않음)", [" = ".join(g) for g in rep["dups"]]),
                        ("분류수정.txt: 맞는 곡이 없거나 여러 곡에 맞는 줄", rep["fix_unmatched"]),
                        ("분류수정.txt: 형식 오류", rep["fix_bad"]),
                        ("그대로 둠", [f"{a}: {b}" for a, b in rep["kept"]])):
        print(f"\n## {title} ({len(rows)})")
        for row in rows:
            print(f"- {row}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    sc = sub.add_parser("scan", help="분류 (기본)")
    sc.add_argument("--quiet", action="store_true", help="표 대신 바뀐 것만 요약 (스캔·빌드 시작 때 자동 실행용)")
    pk = sub.add_parser("pick", help="자동 선곡 미리보기")
    pk.add_argument("--preset", required=True)
    pk.add_argument("--style")
    pk.add_argument("--target", type=float)
    pk.add_argument("--video")
    pk.add_argument("--seed", type=int)
    sp = sub.add_parser("split", help="플레이리스트를 곡 사이 무음으로 나눠 새 폴더에 저장 (원본 그대로)")
    sp.add_argument("file")
    args = ap.parse_args()
    if args.cmd == "pick":
        print(pick(args.preset, args.style, args.target, video=args.video, seed=args.seed))
        return
    if args.cmd == "split":
        made = split_playlist(Path(args.file))
        print(f"{len(made)}곡으로 나눔")
        return
    quiet = getattr(args, "quiet", False)
    lib, rep = scan(log=(lambda *_: None) if quiet else print)
    if quiet:
        print(f"BGM 라이브러리 {len(lib)}곡 (새로 옮김 {len(rep['moved'])}, 음악 아님 {len(rep['not_music'])}, "
              f"효과음 후보 {len(rep['sfx'])}, 중복 후보 {len(rep['dups'])}) — 자세히: .venv/bin/python bgm_library.py")
        for a, b in rep["moved"]:
            print(f"  옮김: {a} → {b}/")
        return
    print_report(lib, rep)


if __name__ == "__main__":
    sys.exit(main())
