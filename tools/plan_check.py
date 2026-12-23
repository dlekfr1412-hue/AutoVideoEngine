"""편집계획 검사 (렌더 없음): 편집계획.md의 ```json 컷 초안(또는 EDL)을 빌드와 같은 규칙으로 검사한다.
시간 역행·같은 구도·같은 화각 연속(멈춤 대상), 장소 전환 음악 블록·긴 B-roll 경고, 음악 페이드와 대사 겹침,
음악 블록 곡 = 그 날짜 곡, 컷 화면(기울기·볼 게 없는 화면·시작/끝 빈 화면·노출), 밝기 맞춤 예정, fps.

  .venv/bin/python tools/plan_check.py --project 26.09.13.오키나와 [--src 편집계획.md] [--preset vlog]
  → workspace/{프로젝트}/{src 이름}_검사.md (기본 편집계획_검사.md, 컷 프레임은 cache/plan_frames/, 스토리보드도 이 프레임을 씀)
"""
import argparse
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import framecheck  # noqa: E402
from make_storyboard import load_cuts  # noqa: E402
from common import MANIFEST, WS, load_json, use_project  # noqa: E402

spec = importlib.util.spec_from_file_location("build", ROOT / "3_build_output.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("--preset", default="vlog")
    ap.add_argument("--src", help="기본: workspace/{프로젝트}/편집계획.md")
    args = ap.parse_args()
    use_project()
    edl = load_cuts(Path(args.src) if args.src else WS / "편집계획.md")
    p = b.apply_style(b.preset(args.preset), edl)
    edl = {**edl, "music": edl.get("music", p.get("music", "continuous"))}
    clips = {c["id"]: c for c in load_json(MANIFEST)["clips"]}
    _, _, fps = b.main_camera_fps(edl, p, clips)
    b.set_output_fps(fps)
    items = b.resolve(edl, p, clips)
    L = ["# 편집계획 검사", "", "빌드 전 검사와 같은 규칙. '멈춤'은 빌드가 멈추는 문제, 나머지는 경고.", ""]
    stop = b.order_check(items, p.get("chronological")) + b.framing_check(items)
    L += ["## 멈춤 (고쳐야 빌드됨)", ""] + [f"- {x}" for x in stop or ["없음"]]
    L += ["", "## fps", ""] + [f"- {why}: #{', #'.join(ns)}" for why, ns in b.fps_report(items)] or ["- 모두 출력 fps와 맞음"]
    L += ["", "## 경고", ""] + [f"- {x}" for x in b.plan_warnings(items, edl["music"] == "blocks") or ["없음"]]
    pv = b.preview_plan(edl, items)
    if p.get("jl_cut"):
        b.split_edits(items, *p["jl_cut"])
    tracks, _, _ = b.bgm_tracks(edl, items, speech=b.aroll_ranges(items), preview=pv)
    T = sum(it["dur"] for it in items) * b.FRAME
    blk = {i for a, c in b.music_blocks(items) for i in range(a, c)} if edl["music"] == "blocks" else set()
    L += ["", "## 음악", ""]
    L += [f"- 음악 페이드가 대사와 겹침: {x}" for x in b.fade_overlaps(tracks, b.live_ranges(items, blk), T)]
    L += [f"- {x}" for x in (b.block_song_check(edl, items, tracks) if edl["music"] == "blocks" else [])]
    L += [f"- 미리보기 {float(pv['end'] * b.FRAME):.1f}초 ({pv['path'].name if pv['path'] else '곡 없음'}), 곡 구간 {len(tracks)}개"] if pv else []
    L += ["", "## 컷 화면 (대략 — 확인 권장)", "", "| 컷 | 파일 | 문제 |", "|---|---|---|"]
    for it in items:
        st = framecheck.cut_stats(it["c"], float(it["in"]), float(b.src_out(it)))
        iss = framecheck.issues(st)
        if iss:
            L.append(f"| #{it['n']} | {it['c']['name']} {b.tc(float(it['in']))} | {', '.join(iss)} |")
    n = b.match_exposure(items)
    L += ["", f"## 밝기 맞춤 예정 ({n}컷)", ""] + [f"- #{it['n']} {it['c']['name']}: {it['expo']:+.2f}" for it in items if it.get("expo")]
    L += ["", f"총 {len(items)}컷, {float(T) / 60:.1f}분"]
    out = WS / f"{Path(args.src).stem if args.src else '편집계획'}_검사.md"  # 하이라이트계획.md → 하이라이트계획_검사.md
    out.write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
