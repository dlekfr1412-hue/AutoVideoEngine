"""저프레임 원본 슬로우 미리보기 (읽기만): 모션 보간(minterpolate) vs 프레임 반복 + 프레임 띠 이미지.
빌드는 24/30p 슬로우를 마지막 프레임 정지 + 줌인으로 렌더한다(2026-10-29 이 도구로 보간이 뭉개짐을 확인). 보간을 다시 검토할 때.

  .venv/bin/python tools/slow_preview.py --project 26.09.13.오키나와 DJI_20260914111039_0034 --from 572.82 --to 573.18 --rate 0.1 --out <폴더>
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import MANIFEST, ffmpeg, load_json, media, use_project  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("clip", help="clip_id 또는 이름 일부")
    ap.add_argument("--from", dest="t0", type=float, required=True)
    ap.add_argument("--to", dest="t1", type=float, required=True)
    ap.add_argument("--rate", type=float, default=0.1)
    ap.add_argument("--fps", default="24000/1001")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    use_project()
    c = next(c for c in load_json(MANIFEST)["clips"] if args.clip in c["id"] or args.clip in c["name"])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    mi = f"minterpolate=fps={args.fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
    for name, f in (("interp", f"scale=-2:1080,{mi}"), ("repeat", "scale=-2:1080")):
        mp4 = out / f"{name}.mp4"
        ffmpeg(["-y", "-v", "error", "-ss", f"{args.t0:.4f}", "-t", f"{args.t1 - args.t0 + 0.1:.4f}", "-i", media(c), "-an",
                "-vf", f"setpts=(PTS-STARTPTS)/{args.rate},{f},fps={args.fps}", "-t", f"{(args.t1 - args.t0) / args.rate:.4f}",
                "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", str(mp4)])
        # 프레임 띠: 연속 12프레임(가운데 근처) — 보간 깨짐(뭉개짐·이중상) 확인용
        ffmpeg(["-y", "-v", "error", "-ss", f"{(args.t1 - args.t0) / args.rate / 2:.3f}", "-i", str(mp4),
                "-vf", "scale=480:-2,tile=4x3", "-frames:v", "1", str(out / f"{name}_strip.jpg")])
        print(mp4)


if __name__ == "__main__":
    main()
