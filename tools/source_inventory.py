"""원본 전수 확인 (읽기만): 원본 폴더 하위 전체의 파일 목록·용량·촬영 날짜 범위·카메라를
가져온 것(media/<폴더>/.import.json)과 스캔한 것(manifest.json)과 비교해 빠진 파일과 이유, 파일 번호의 빈 곳을 표로.

  .venv/bin/python tools/source_inventory.py --project 26.09.13.오키나와 [<원본 폴더>]
  → workspace/{프로젝트}/원본확인.md (원본 폴더 생략 시 manifest의 source)
"""
import argparse
import collections
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import MANIFEST, ROOT as R, VIDEO_EXT, WS, load_json, use_project  # noqa: E402

PHOTO_EXT = {".jpg", ".jpeg", ".dng", ".cr3", ".heic"}  # 사진: 목록만 (사진 넣기 기능이 생기면 씀)
NUM = re.compile(r"(?:MVI_|_)(\d{4})(?:_D)?\.", re.I)  # MVI_3316.MP4 / DJI_..._0016_D.MP4


def number(name):
    m = NUM.search(name)
    return int(m.group(1)) if m else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("src", nargs="?")
    args = ap.parse_args()
    use_project()
    man = load_json(MANIFEST, {})
    src = Path(args.src or man.get("source"))
    if not src.exists():
        raise SystemExit(f"원본 폴더 없음: {src} (외장하드를 연결해 주세요)")
    local = Path(man.get("local") or R / "media" / src.name)
    imported = load_json(local / ".import.json", {})
    scanned = {Path(c["path"]).name: c for c in man.get("clips", [])}
    rows, others, photos = [], collections.Counter(), []
    for d, _, fs in os.walk(src):
        for f in sorted(fs):
            if f.startswith("."):
                continue
            p = Path(d) / f
            rel = str(p.relative_to(src))
            if p.suffix.lower() not in VIDEO_EXT:
                others[p.suffix.lower() or "(없음)"] += 1
                if p.suffix.lower() in PHOTO_EXT:
                    photos.append(rel)
                continue
            st = p.stat()
            rec = imported.get(rel)
            if rec is None:
                why = "가져오지 않음(새 파일이거나 빠짐)"
            elif rec["size"] != st.st_size:
                why = "가져온 뒤 원본 크기가 바뀜"
            elif f not in scanned:
                why = "가져왔지만 스캔 안 됨"
            else:
                why = ""
            rows.append({"rel": rel, "folder": str(Path(rel).parent), "name": f, "gb": st.st_size / 1e9,
                         "mtime": datetime.fromtimestamp(st.st_mtime), "num": number(f), "why": why})
    by = collections.defaultdict(list)
    for r in rows:
        by[r["folder"]].append(r)
    L = [f"# 원본 전수 확인 — {src}", "", f"{datetime.now():%Y-%m-%d %H:%M}, 읽기만. 날짜는 파일 수정 시각(촬영 시각은 스캔 뒤 manifest).", "",
         "| 폴더 | 영상 | 용량 | 날짜 범위 | 번호 범위 | 가져옴 | 스캔됨 | 빠짐 |", "|---|---|---|---|---|---|---|---|"]
    for folder, rs in sorted(by.items()):
        nums = sorted(r["num"] for r in rs if r["num"] is not None)
        L.append(f"| {folder} | {len(rs)} | {sum(r['gb'] for r in rs):.1f}GB | "
                 f"{min(r['mtime'] for r in rs):%m-%d %H:%M} ~ {max(r['mtime'] for r in rs):%m-%d %H:%M} | "
                 f"{nums[0] if nums else '-'}~{nums[-1] if nums else '-'} | {sum(r['rel'] in imported for r in rs)} | "
                 f"{sum(r['name'] in scanned for r in rs)} | {sum(bool(r['why']) for r in rs)} |")
    if others:
        L += ["", "영상이 아닌 파일: " + ", ".join(f"{k} {n}개" for k, n in others.most_common())]
    miss = [r for r in rows if r["why"]]
    L += ["", f"## 빠진 파일 ({len(miss)}개, {sum(r['gb'] for r in miss):.1f}GB)", ""]
    L += ["| 파일 | 용량 | 날짜 | 이유 |", "|---|---|---|---|"] + \
        [f"| {r['rel']} | {r['gb']:.2f}GB | {r['mtime']:%m-%d %H:%M} | {r['why']} |" for r in miss] if miss else ["없음"]
    L += ["", "## 파일 번호의 빈 곳", ""]
    for folder, rs in sorted(by.items()):
        nums = sorted({r["num"] for r in rs if r["num"] is not None})
        gaps = [n for n in range(nums[0], nums[-1] + 1) if n not in nums] if nums else []
        L.append(f"- {folder}: {len(gaps)}개" + (f" — {', '.join(map(str, gaps[:60]))}{' …' if len(gaps) > 60 else ''}" if gaps else ""))
    if photos:
        L += ["", f"## 사진 ({len(photos)}개) — 이번 영상에는 쓰지 않음, 목록만", "", ", ".join(photos)]
    gone = [k for k in imported if not (src / k).exists()]
    if gone:
        L += ["", f"가져온 기록은 있는데 원본에 없는 파일 {len(gone)}개: " + ", ".join(gone[:20])]
    out = WS / "원본확인.md"
    out.write_text("\n".join(L) + "\n")
    print("\n".join(L))
    print(f"\n→ {out}")


if __name__ == "__main__":
    main()
