"""스토리보드: EDL(또는 편집계획.md 안의 ```json 컷 초안)을 읽어 컷마다 썸네일 3장(시작·중간·끝)과
[컷 번호 | 길이 | 음악/현장 | 챕터 | 곡 | 대사 요약 | 선정 이유 | 적용 규칙]을 만화책처럼 배열한 이미지를 만든다.

  .venv/bin/python tools/make_storyboard.py --project 26.09.13.오키나와 --preset vlog [--src workspace/.../편집계획.md]
  → workspace/{프로젝트}/storyboard_{preset}.jpg (컷이 많으면 storyboard_{preset}_1.jpg, _2.jpg …)

썸네일은 스캔 때 만든 workspace/{프로젝트}/thumbs/{clip_id}/ 에서 가장 가까운 것을 쓴다(원본·외장하드 불필요).
블록(음악/현장이 이어지는 구간)의 첫 컷에 블록 길이를 표시한다. 컷 필드 "rules"(예: "R5 R8")가 적용 규칙 칸에 나온다.
"""
import argparse
import json
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import framecheck  # noqa: E402
import subs  # noqa: E402
from common import MANIFEST, WS, load_json, shoot_day, tc, use_project  # noqa: E402

FONT = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
TW, TH, PAD = 220, 124, 10          # 썸네일 한 장, 여백
COLS, ROWS = 2, 6                   # 한 장에 컷 12개
LINE, LINES = 22, 5
PANEL_W, PANEL_H = 3 * TW + 2 * 4 + 2 * PAD, TH + LINES * LINE + 3 * PAD
COLOR = {"음악": (90, 150, 255), "현장": (140, 140, 140), "미리보기": (190, 110, 255)}


def load_cuts(src):
    """EDL .json 또는 편집계획 .md(첫 ```json 블록, EDL과 같은 모양) → EDL dict."""
    text = Path(src).read_text()
    if Path(src).suffix == ".md":
        m = re.search(r"```json\s*\n(.*?)\n```", text, re.S)
        if not m:
            raise SystemExit(f"{src}에 ```json 컷 초안 블록이 없습니다")
        text = m.group(1)
    return json.loads(text)


def thumb(ws, clip_id, t, c=None):
    """t초의 실제 프레임(framecheck 캐시, 회전 수정 반영) — 원본을 읽을 수 없으면 가장 가까운 스캔 썸네일(1/100초 이름)."""
    if c and c.get("path"):
        try:
            return Image.fromarray(framecheck.frame(c, t)[:, :, ::-1])
        except (Exception, SystemExit):
            pass
    files = sorted((ws / "thumbs" / clip_id).glob("*.jpg"))
    if not files:
        return None
    return Image.open(min(files, key=lambda f: abs(int(f.stem) / 100 - t))).convert("RGB")


def rows(edl, clips):
    """컷마다 표시할 값. 곡: 컷 "bgm" > 음악 컷이면 맨 위 bgm 리스트의 그 날짜 곡."""
    names = edl.get("bgm") or []
    names = [names] if isinstance(names, str) else names
    day = lambda e: shoot_day(clips.get(e["clip_id"], {}), e["in"])  # 빌드와 같은 날짜(맥 시간대, 새벽 4시 기준)
    days = list(dict.fromkeys(day(e) for e in edl["clips"] if not e.get("preview")))
    out = []
    for n, e in enumerate(edl["clips"], 1):
        c = clips.get(e["clip_id"], {})
        kind = "미리보기" if e.get("preview") else "음악" if e.get("music") else "현장"
        song = e.get("bgm") or (names[0] if kind == "미리보기" and names else "")
        if not song and kind == "음악" and names:
            song = names[min(days.index(day(e)) if day(e) in days else 0, len(names) - 1)]
        said = " ".join(s["text"] for s in subs.segments(e["clip_id"]) if s["start"] < e["out"] and s["end"] > e["in"])
        if subs.repeated_noise(said):
            said = "(반복 잡음 인식 — 말 없음)"
        out.append({"n": n, "clip": e["clip_id"], "in": e["in"], "out": e["out"], "kind": kind,
                    "len": (e["out"] - e["in"]) / (e.get("rate") or 1), "chapter": e.get("chapter") or "",
                    "song": Path(song).stem if song else "-", "said": said if kind == "현장" else "",
                    "reason": e.get("reason", ""), "rules": e.get("rules", ""), "name": c.get("name", e["clip_id"])})
    k = 0
    while k < len(out):  # 블록: 같은 종류가 이어지는 구간 → 첫 컷에 길이
        j = k
        while j < len(out) and out[j]["kind"] == out[k]["kind"]:
            j += 1
        out[k]["block"] = f"▶ {out[k]['kind']} 블록 {sum(r['len'] for r in out[k:j]):.1f}초"
        k = j
    return out


def fit(d, text, font, w):
    """한 줄에 들어가게 자름."""
    if d.textlength(text, font=font) <= w:
        return text
    while text and d.textlength(text + "…", font=font) > w:
        text = text[:-1]
    return text + "…"


def make(edl, clips, ws, out_base, title=""):
    """→ 만든 이미지 경로 목록."""
    rs, font, small = rows(edl, clips), ImageFont.truetype(FONT, 17), ImageFont.truetype(FONT, 15)
    per = COLS * ROWS
    pages = [rs[i:i + per] for i in range(0, len(rs), per)] or [[]]
    total = sum(r["len"] for r in rs)
    paths = []
    for pi, page in enumerate(pages, 1):
        nrow = (len(page) + COLS - 1) // COLS or 1
        sheet = Image.new("RGB", (COLS * PANEL_W + (COLS + 1) * PAD, 44 + nrow * (PANEL_H + PAD)), (22, 22, 22))
        d = ImageDraw.Draw(sheet)
        d.text((PAD, 10), f"{title}  컷 {len(rs)}개 · {tc(total)}  ({pi}/{len(pages)})", fill=(240, 240, 240), font=font)
        for i, r in enumerate(page):
            x0, y0 = PAD + (i % COLS) * (PANEL_W + PAD), 44 + (i // COLS) * (PANEL_H + PAD)
            d.rectangle([x0, y0, x0 + PANEL_W - 1, y0 + PANEL_H - 1], outline=COLOR[r["kind"]], width=3, fill=(34, 34, 34))
            for j, t in enumerate(framecheck.cut_times(r["in"], r["out"])):
                im = thumb(ws, r["clip"], t, clips.get(r["clip"]))
                box = (x0 + PAD + j * (TW + 4), y0 + PAD)
                if im:
                    sheet.paste(im.resize((TW, TH)), box)
                else:
                    d.rectangle([*box, box[0] + TW, box[1] + TH], fill=(60, 60, 60))
                    d.text((box[0] + 8, box[1] + 8), "썸네일 없음", fill=(200, 200, 200), font=small)
            tx, ty, w = x0 + PAD, y0 + 2 * PAD + TH, PANEL_W - 2 * PAD
            lines = [(f"#{r['n']}  {r['len']:.1f}초  [{r['kind']}]  {r['chapter']}   {r.get('block', '')}", COLOR[r["kind"]]),
                     (f"곡: {r['song']}   원본: {r['name']} {tc(r['in'])}", (200, 200, 200)),
                     (f"대사: {r['said'] or '-'}", (235, 235, 235)),
                     (f"이유: {r['reason'] or '-'}", (200, 200, 200)),
                     (f"규칙: {r['rules'] or '-'}", (170, 200, 170))]
            for k, (text, col) in enumerate(lines):
                d.text((tx, ty + k * LINE), fit(d, text, small if k else font, w), fill=col, font=small if k else font)
        path = out_base.with_name(f"{out_base.stem}{'' if len(pages) == 1 else f'_{pi}'}.jpg")
        sheet.save(path, quality=85)
        paths.append(path)
    return paths


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("--preset", default="vlog")
    ap.add_argument("--src", help="기본: workspace/{프로젝트}/edl_{preset}.json과 편집계획.md 중 더 최근 것")
    args = ap.parse_args()
    use_project()
    # 기본: EDL과 편집계획.md 중 더 최근에 고친 것 (계획 단계에서 예전 EDL로 그리지 않게)
    cands = [x for x in (WS / f"edl_{args.preset}.json", WS / "편집계획.md") if x.exists()]
    src = Path(args.src) if args.src else max(cands, key=lambda x: x.stat().st_mtime)
    print(f"스토리보드 ← {src.name}")
    clips = {c["id"]: c for c in load_json(MANIFEST)["clips"]}
    for old in WS.glob(f"storyboard_{args.preset}*.jpg"):  # 이전 스토리보드(페이지 수가 바뀔 수 있음)
        old.unlink()
    for p in make(load_cuts(src), clips, WS, WS / f"storyboard_{args.preset}.jpg", f"{WS.name} {args.preset}"):
        print(p)


if __name__ == "__main__":
    main()
