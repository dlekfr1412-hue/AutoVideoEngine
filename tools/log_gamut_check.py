"""캐논 C-Log3 색 영역 추정용 비교 (읽기만): 같은 썸네일을 'Cinema Gamut / BT.2020 / BT.709로 찍었다고 가정'하고
각각 Cinema Gamut으로 바꾼 뒤 luts/의 CinemaGamut C-Log3 → BT.709 LUT를 입힌다. 자연스러운 열이 실제 색 영역.

  .venv/bin/python tools/log_gamut_check.py --project 26.09.13.오키나와 MVI_3318 MVI_3363 ...
  → workspace/{프로젝트}/log_gamut_check.jpg

C-Log3 곡선은 캐논 공개 수식(정규화 코드값, 풀레인지), 색 영역 변환은 선형광에서 3x3 행렬(D65).
"""
import argparse
import json
import sys
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import color  # noqa: E402
from common import MANIFEST, WS, ffmpeg, use_project  # noqa: E402

PRIMARIES = {  # (R, G, B) xy, 흰색 D65
    "Cinema Gamut": ((0.740, 0.270), (0.170, 1.140), (0.080, -0.100)),
    "BT.2020": ((0.708, 0.292), (0.170, 0.797), (0.131, 0.046)),
    "BT.709": ((0.640, 0.330), (0.300, 0.600), (0.150, 0.060)),
}
D65 = (0.3127, 0.3290)


def rgb2xyz(prim):
    xyz = np.array([[x / y, 1, (1 - x - y) / y] for x, y in prim]).T
    w = np.array([D65[0] / D65[1], 1, (1 - D65[0] - D65[1]) / D65[1]])
    return xyz * np.linalg.solve(xyz, w)


def clog3_to_lin(v):
    return np.where(v < 0.097465473, -(10 ** ((0.12783901 - v) / 0.36726845) - 1) / 14.98325,
                    np.where(v <= 0.15277891, (v - 0.12512219) / 1.9754798,
                             (10 ** ((v - 0.12240537) / 0.36726845) - 1) / 14.98325))


def lin_to_clog3(x):
    return np.where(x < -0.014, -0.36726845 * np.log10(-x * 14.98325 + 1) + 0.12783901,
                    np.where(x <= 0.014, 1.9754798 * x + 0.12512219,
                             0.36726845 * np.log10(x * 14.98325 + 1) + 0.12240537))


def as_gamut(img, gamut):
    """썸네일(C-Log3 코드값)을 gamut으로 찍었다고 보고 Cinema Gamut C-Log3 코드값으로."""
    v = np.asarray(img.convert("RGB"), np.float64) / 255
    m = np.linalg.solve(rgb2xyz(PRIMARIES["Cinema Gamut"]), rgb2xyz(PRIMARIES[gamut]))
    lin = clog3_to_lin(v) @ m.T
    return Image.fromarray((np.clip(lin_to_clog3(lin), 0, 1) * 255 + 0.5).astype(np.uint8))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("names", nargs="+")
    args = ap.parse_args()
    use_project()
    clips = {c["name"].rsplit(".", 1)[0]: c for c in json.loads(MANIFEST.read_text())["clips"]}
    cell_w, cell_h, pad, head = 420, 236, 6, 28
    font = ImageFont.truetype(color.FONT, 17)
    gamuts = list(PRIMARIES)
    sheet = Image.new("RGB", (pad + len(gamuts) * (cell_w + pad), head + len(args.names) * (cell_h + head + pad)), (24, 24, 24))
    d = ImageDraw.Draw(sheet)
    for j, g in enumerate(gamuts):
        d.text((pad + j * (cell_w + pad), 5), f"{g}로 찍었다고 가정" + (" (지금 LUT)" if g == "Cinema Gamut" else ""),
               fill=(220, 220, 220), font=font)
    for i, name in enumerate(args.names):
        c = clips[name]
        lut = color.log_lut({**c, "is_log": True})
        thumbs = sorted((WS / "thumbs" / c["id"]).glob("*.jpg"))
        src = Image.open(thumbs[len(thumbs) // 2])
        y = head + i * (cell_h + head + pad)
        d.text((pad, y), c["name"], fill=(255, 220, 120), font=font)
        for j, g in enumerate(gamuts):
            buf = BytesIO()
            as_gamut(src, g).save(buf, "PNG")
            tmp = WS / f"_gamut_{j}.png"
            tmp.write_bytes(buf.getvalue())
            r = ffmpeg(["-v", "error", "-i", str(tmp), "-vf", f"lut3d=file='{lut}'", "-f", "image2pipe", "-vcodec", "png", "-"],
                       binary=True)
            tmp.unlink()
            sheet.paste(Image.open(BytesIO(r.stdout)).convert("RGB").resize((cell_w, cell_h)),
                        (pad + j * (cell_w + pad), y + head - 6))
    out = WS / "log_gamut_check.jpg"
    sheet.save(out, quality=88)
    print(out)


if __name__ == "__main__":
    main()
