"""클립 한 구간의 낱말별 시각 (읽기만, 로컬 Whisper): 짧은 대사를 컷 단위로 정확히 자를 때.
대본(transcripts/)은 문장 단위라 '썸바디 헬프!'처럼 긴 문장 속 한마디의 시작·끝을 모를 때 쓴다.

  .venv/bin/python tools/word_times.py --project 26.09.13.오키나와 DJI_20260914112336_0036 --from 0 --to 14
"""
import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import subs  # noqa: E402
from common import MANIFEST, ffmpeg, load_json, media, use_project  # noqa: E402

WHISPER_MODEL = "mlx-community/whisper-large-v3-turbo"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("clip", help="clip_id 또는 이름 일부")
    ap.add_argument("--from", dest="t0", type=float, default=0.0)
    ap.add_argument("--to", dest="t1", type=float, default=30.0)
    args = ap.parse_args()
    use_project()
    c = next(c for c in load_json(MANIFEST)["clips"] if args.clip in c["id"] or args.clip in c["name"])
    import mlx_whisper
    with tempfile.TemporaryDirectory() as d:
        wav = Path(d) / "a.wav"
        ffmpeg(["-y", "-v", "error", "-ss", str(args.t0), "-t", str(args.t1 - args.t0), "-i", media(c),
                "-vn", "-ac", "1", "-ar", "16000", str(wav)])
        r = mlx_whisper.transcribe(str(wav), path_or_hf_repo=WHISPER_MODEL, language="ko", word_timestamps=True,
                                   condition_on_previous_text=False, initial_prompt=subs.whisper_prompt())
    print(f"{c['id']} ({c['name']}) {args.t0}~{args.t1}초 — 원본 기준 초")
    for s in r["segments"]:
        for w in s.get("words", []):
            print(f"{args.t0 + w['start']:7.2f} {args.t0 + w['end']:7.2f} {w['word'].strip()}")


if __name__ == "__main__":
    main()
