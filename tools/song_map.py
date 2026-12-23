"""곡 구조 지도 (읽기만, 로컬): 하이라이트 계획용. 빌드와 같은 비트 격자(beat_grid.json, 마디 = 비트 4개)로
마디마다 음량(dB)·타악 세기·가사 첫 줄을 표로 보여 준다. 음량이 갑자기 오르는 마디 = 후렴·드롭 후보(▲).
가사(로컬 Whisper)는 반복되는 줄로 후렴을 찾는 데 쓴다.

  .venv/bin/python tools/song_map.py "03 (08m41s)" [--no-lyrics]
"""
import argparse
import importlib
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bgm_library  # noqa: E402
from common import ffmpeg  # noqa: E402

WHISPER_MODEL = "mlx-community/whisper-large-v3-turbo"
JUMP_DB = 3.0  # 앞 2마디 평균보다 이만큼 커지면 ▲


def lyrics(path):
    import mlx_whisper
    with tempfile.TemporaryDirectory() as d:
        wav = Path(d) / "song.wav"
        ffmpeg(["-y", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "16000", str(wav)])
        r = mlx_whisper.transcribe(str(wav), path_or_hf_repo=WHISPER_MODEL, language=None, condition_on_previous_text=False)
    return [(s["start"], s["end"], s["text"].strip()) for s in r["segments"]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song", help="library.json 경로의 일부")
    ap.add_argument("--no-lyrics", action="store_true")
    args = ap.parse_args()
    lib = bgm_library.load(bgm_library.LIB, {})
    rel = next(k for k in lib if args.song in k and "(여러 곡)" not in k)
    path = bgm_library.BGM_DIR / rel
    build = importlib.import_module("3_build_output")
    beats = build.beats_for(path)
    bars = beats[::4]
    env = bgm_library.envelope(path)  # 0.1초 RMS dB
    y = bgm_library.pcm(path, sr=8000)
    hi = np.abs(np.diff(y))  # 고역(타악) 대략
    level = lambda a, b: float(np.mean(env[int(a * 10):max(int(b * 10), int(a * 10) + 1)]))
    perc = lambda a, b: float(np.mean(hi[int(a * 8000):max(int(b * 8000), int(a * 8000) + 1)]))
    segs = [] if args.no_lyrics else lyrics(path)
    bpm = 60 / np.median(np.diff(beats))
    print(f"## {rel}\n길이 {len(env) / 10:.1f}초, BPM {bpm:.1f}, 박 {np.median(np.diff(beats)):.3f}초, 마디 {len(bars)}개 "
          f"(library start {lib[rel].get('start')}, end {lib[rel].get('end')})\n")
    print("| 마디 | 시작 | dB | 타악 | | 가사 |\n|---|---|---|---|---|---|")
    lv = []
    for k, a in enumerate(bars):
        b = bars[k + 1] if k + 1 < len(bars) else len(env) / 10
        lv.append(level(a, b))
        jump = "▲" if k >= 2 and lv[-1] - np.mean(lv[-3:-1]) >= JUMP_DB else ""
        txt = " / ".join(t[:30] for s, e, t in segs if a <= s < b)
        print(f"| {k + 1} | {a:6.2f} | {lv[-1]:5.1f} | {perc(a, b) * 1000:4.1f} | {jump} | {txt} |")


if __name__ == "__main__":
    main()
