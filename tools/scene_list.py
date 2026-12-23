"""장면 요약(스크립트): 모든 클립을 촬영 시각 순서로 '장면'으로 나누고 장면마다 시각·길이·카메라·대사 2~3줄·바람·흔들림·
안정 구간·좋은 순간을 표로, 장면마다 썸네일 3장(시작·좋은 순간·끝)을 모은 시트를 만든다. /video-plan 2단계에서
Claude는 이 요약과 시트만 보고 장면목록.md(장소·활동, 화면 묘사)를 쓴다.

  .venv/bin/python tools/scene_list.py --project 26.09.13.오키나와
  → workspace/{프로젝트}/장면요약.md, 장면시트_01.jpg …

장면 나누기: 유효 구간(스캔이 장면 전환·흔들림·암전에서 이미 나눔)을 3초 이하 틈이면 이어 붙이고,
90초가 넘으면 대사가 가장 오래 끊긴 곳에서 다시 나눈다. 촬영 시각이 20분 넘게 비면 '영상 없음' 줄.
"""
import argparse
import importlib.util
import sys
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import moments  # noqa: E402
import subs  # noqa: E402
from common import MANIFEST, WS, load_json, tc, use_project  # noqa: E402

spec = importlib.util.spec_from_file_location("ext", ROOT / "2_extract_context.py")
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)

JOIN_GAP, MAX_SCENE, NO_VIDEO = 3, 90, 20 * 60
FONT = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
TW, TH, PER_ROW, ROWS = 200, 112, 2, 8  # 장면 하나 = 썸네일 3장, 한 줄에 장면 2개, 시트 하나에 16장면


def clock(c, t):
    return datetime.fromisoformat(c.get("time") or c["created"]).astimezone() + timedelta(seconds=t)


def split_long(s, e, lines):
    """90초 넘는 구간 → 대사가 가장 오래 끊긴 곳에서 재귀로 나눔."""
    if e - s <= MAX_SCENE:
        return [(s, e)]
    marks = sorted([s] + [x for l in lines if s < l["start"] < e for x in (l["start"], l["end"])] + [e])
    gaps = [(b - a, (a + b) / 2) for a, b in zip(marks, marks[1:]) if s + 20 < (a + b) / 2 < e - 20]
    cut = max(gaps)[1] if gaps else (s + e) / 2
    return split_long(s, cut, lines) + split_long(cut, e, lines)


def scenes(clips):
    out = []
    for c in clips:
        lines = subs.segments(c["id"])
        runs = []
        for g in c.get("good", []):
            if runs and g[0] - runs[-1][1] <= JOIN_GAP:
                runs[-1][1] = g[1]
            else:
                runs.append([g[0], g[1]])
        mm = moments.load(c["id"])
        wind = load_json(ext.WIND_DIR / f"{c['id']}.json", [])
        for s0, e0 in runs:
            for s, e in split_long(s0, e0, lines):
                said = [l["text"] for l in lines if l["start"] < e and l["end"] > s and not subs.repeated_noise(l["text"])]
                sp = moments.spot(*mm, s, e) if mm else (None, None, (s + e) / 2)
                segs = [g for g in c["good"] if g[0] < e and g[1] > s]
                scales = sorted({g[4] for g in segs if len(g) > 4})
                shake = max((g[3] for g in segs), default=0)
                out.append({"c": c, "s": s, "e": e, "at": clock(c, s), "said": said, "sweet": sp[:2], "best": sp[2],
                            "wind": ext.wind_label(ext.wind_share(wind, s, e)), "scales": scales, "motion": shake})
    out.sort(key=lambda r: r["at"])
    for k, r in enumerate(out, 1):
        r["n"] = f"S{k:03d}"
    return out


def thumb(c, t):
    files = sorted((WS / "thumbs" / c["id"]).glob("*.jpg"))
    return Image.open(min(files, key=lambda f: abs(int(f.stem) / 100 - t))).convert("RGB") if files else None


def sheets(rows):
    font, small = ImageFont.truetype(FONT, 18), ImageFont.truetype(FONT, 15)
    cell_w, cell_h = 3 * TW + 8, TH + 26
    per = PER_ROW * ROWS
    paths = []
    for k in range(0, len(rows), per):
        page = rows[k:k + per]
        n_rows = (len(page) + PER_ROW - 1) // PER_ROW
        img = Image.new("RGB", (PER_ROW * (cell_w + 16) + 16, n_rows * (cell_h + 10) + 10), (22, 22, 22))
        d = ImageDraw.Draw(img)
        for i, r in enumerate(page):
            x, y = 16 + (i % PER_ROW) * (cell_w + 16), 10 + (i // PER_ROW) * (cell_h + 10)
            d.text((x, y), f"{r['n']} {r['at']:%m-%d %H:%M} {r['c']['camera']} {r['e'] - r['s']:.0f}초 {r['c']['name'][-12:]}",
                   fill=(255, 220, 120), font=font)
            for j, t in enumerate((r["s"] + 0.5, r["best"], r["e"] - 0.5)):
                im = thumb(r["c"], t)
                if im:
                    img.paste(im.resize((TW, TH)), (x + j * (TW + 4), y + 24))
                else:
                    d.text((x + j * (TW + 4) + 8, y + 60), "없음", fill=(200, 200, 200), font=small)
        p = WS / f"장면시트_{k // per + 1:02d}.jpg"
        img.save(p, quality=80)
        paths.append(p)
    return paths


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.parse_args()
    use_project()
    clips = load_json(MANIFEST)["clips"]
    rows = scenes(clips)
    for old in WS.glob("장면시트_*.jpg"):
        old.unlink()
    pages = sheets(rows)
    L = [f"# 장면 요약 (스크립트, {len(rows)}장면, 시트 {len(pages)}장)", "",
         "시각은 맥 시간대. 안정 = sweet_spot, ★ = best_moment. 시트: 장면시트_NN.jpg(장면마다 시작·★·끝).", "",
         "| 장면 | 시각 | 카메라 | 파일 구간 | 길이 | 샷 | 움직임 | 바람 | 안정 ★ | 대사 |", "|---|---|---|---|---|---|---|---|---|---|"]
    prev = None
    for r in rows:
        if prev and (r["at"] - prev).total_seconds() > NO_VIDEO:
            L.append(f"| — | {prev:%m-%d %H:%M} ~ {r['at']:%H:%M} | | | | | | | | **영상 없음** |")
        a, b = r["sweet"]
        said = " / ".join(x.strip() for x in r["said"][:3])
        said = (said[:90] + "…") if len(said) > 90 else said
        more = f" (+{len(r['said']) - 3}줄)" if len(r["said"]) > 3 else ""
        L.append(f"| {r['n']} | {r['at']:%m-%d %H:%M:%S} | {r['c']['camera']} | {r['c']['name']} {tc(r['s'])[3:8]}~{tc(r['e'])[3:8]} | "
                 f"{r['e'] - r['s']:.0f}s | {'/'.join(x[0] for x in r['scales'])} | {r['motion']:.1f} | {r['wind']} | "
                 f"{f'{tc(a)[3:8]}~{tc(b)[3:8]}' if a is not None else '흔들림'} ★{tc(r['best'])[3:8]} | "
                 f"{said.replace('|', '/')}{more} |")
        prev = r["at"] + timedelta(seconds=r["e"] - r["s"])
    out = WS / "장면요약.md"
    out.write_text("\n".join(L) + "\n")
    print(f"{out} ({len(rows)}장면), 시트 {len(pages)}장")


if __name__ == "__main__":
    main()
