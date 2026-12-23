"""곡 앞부분 확인 (읽기만, 로컬 Whisper): 유튜브 영상에서 뽑은 곡처럼 앞에 말소리·채널 인트로가 있을 수 있는 곡의 처음 N초를
받아 적고(언어 자동), 2초마다 음량을 보여 준다. 노래가 아닌 소리가 있으면 실제 노래 시작을 library.json의 start로.
(2026-10-28 Marigold·Ghost In A Flower: 첫 줄부터 노래 — 고칠 것 없음)

  .venv/bin/python tools/song_intro_check.py Marigold "Ghost In A Flower" [--sec 40]
"""
import argparse
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bgm_library  # noqa: E402
from common import ffmpeg  # noqa: E402

WHISPER_MODEL = "mlx-community/whisper-large-v3-turbo"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("songs", nargs="+", help="library.json 경로의 일부")
    ap.add_argument("--sec", type=float, default=40)
    args = ap.parse_args()
    import mlx_whisper
    lib = bgm_library.load(bgm_library.LIB, {})
    for key in args.songs:
        rel = next(k for k in lib if key in k and "(여러 곡)" not in k)
        path = bgm_library.BGM_DIR / rel
        print(f"## {rel}  (library start {lib[rel].get('start')})")
        with tempfile.TemporaryDirectory() as d:
            wav = Path(d) / "head.wav"
            ffmpeg(["-y", "-v", "error", "-i", str(path), "-t", str(args.sec), "-ac", "1", "-ar", "16000", str(wav)])
            x = bgm_library.pcm(wav, sr=8000)
            db = 20 * np.log10(np.sqrt(np.mean(x[:len(x) // 16000 * 16000].reshape(-1, 16000) ** 2, 1)) + 1e-9)
            print("  음량(2초마다 dB): " + " ".join(f"{i * 2}s:{v:.0f}" for i, v in enumerate(db)))
            r = mlx_whisper.transcribe(str(wav), path_or_hf_repo=WHISPER_MODEL, language=None, condition_on_previous_text=False)
            print(f"  언어 {r.get('language')}")
            for s in r["segments"]:
                print(f"  {s['start']:5.1f}~{s['end']:5.1f} {s['text'].strip()[:70]}")


if __name__ == "__main__":
    main()
