"""회전 확인 (읽기만): 회전 정보(디스플레이 행렬)가 있는 파일마다 '회전 정보대로 / 무시(가로 그대로)' 프레임을 나란히 →
workspace/{프로젝트}/rotation_check.jpg. 무시 쪽이 바르면 회전수정.txt에 '파일명 = 무시'로 적는다(빌드가 -noautorotate).

  .venv/bin/python tools/rotation_check.py --project 26.09.13.오키나와
"""
import argparse
import sys
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import MANIFEST, WS, ffmpeg, load_json, media, rotation_opts, use_project  # noqa: E402

FONT = "/System/Library/Fonts/AppleSDGothicNeo.ttc"


def frame(c, t, ignore):
    r = ffmpeg([*(["-noautorotate"] if ignore else []), "-ss", f"{t:.2f}", "-i", media(c), "-frames:v", "1",
                "-vf", "scale=480:270:force_original_aspect_ratio=decrease,pad=480:270:-1:-1", "-f", "image2pipe",
                "-vcodec", "png", "-"], binary=True)
    return Image.open(BytesIO(r.stdout)).convert("RGB")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.parse_args()
    use_project()
    rows = [c for c in load_json(MANIFEST)["clips"] if c.get("rotation")]
    font = ImageFont.truetype(FONT, 18)
    sheet = Image.new("RGB", (6 + 2 * 486, 30 + len(rows) * 300), (24, 24, 24))
    d = ImageDraw.Draw(sheet)
    d.text((6, 6), "왼쪽: 회전 정보대로 / 오른쪽: 회전 정보 무시(가로 그대로)", fill=(255, 220, 120), font=font)
    for i, c in enumerate(rows):
        g = (c.get("good") or [[0, c["duration"]]])[0]
        t = (g[0] + g[1]) / 2
        y = 30 + i * 300
        now = "무시 중" if rotation_opts(c) else "회전 정보대로"
        d.text((6, y), f"{c['name']}  회전 {c['rotation']}°  (지금 빌드: {now})", fill=(220, 220, 220), font=font)
        for j, ignore in enumerate((False, True)):
            sheet.paste(frame(c, t, ignore), (6 + j * 486, y + 26))
    out = WS / "rotation_check.jpg"
    sheet.save(out, quality=85)
    print(out)


if __name__ == "__main__":
    main()
