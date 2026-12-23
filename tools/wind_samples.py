"""바람 소리 비교 샘플: 바람으로 판정된 구간 중 대화가 겹친 곳을 골라 원본 / 바람 줄이기 적용본을 10초씩 만든다.

  .venv/bin/python tools/wind_samples.py --project 26.09.13.오키나와 [--n 5]
  → workspace/{프로젝트}/wind_samples/NN_원본.mp4, NN_바람줄임.mp4, 목록.md  (2단계의 wind/ 결과 필요)

바람 줄이기는 빌드와 같은 필터(3_build_output.WIND_FILTER): 150Hz 아래 4차 하이패스 + 잡음 추적 12dB 감소.
"""
import argparse
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import subs  # noqa: E402
from common import MANIFEST, WS, ffmpeg, hwdec, load_json, media, tc, use_project  # noqa: E402

LEN = 10

spec = importlib.util.spec_from_file_location("ext", ROOT / "2_extract_context.py")
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)
spec = importlib.util.spec_from_file_location("build", ROOT / "3_build_output.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
WIND_FILTER = build.WIND_FILTER  # 빌드와 같은 필터


def candidates(clips):
    """[(점수, 클립, 시작, 바람 비율, 대화 비율, 대사)] — 10초 창마다 바람과 대화가 둘 다 많은 곳."""
    out = []
    for c in clips:
        wind = load_json(ext.WIND_DIR / f"{c['id']}.json")
        tr = subs.segments(c["id"])
        if not wind or not tr:
            continue
        for s in tr:
            a = max(0.0, min((s["start"] + s["end"]) / 2 - LEN / 2, c["duration"] - LEN))
            talk = sum(max(0.0, min(t["end"], a + LEN) - max(t["start"], a)) for t in tr) / LEN
            w = ext.wind_share(wind, a, a + LEN)
            if w >= 0.5 and talk >= 0.4:
                text = " / ".join(t["text"] for t in tr if t["start"] < a + LEN and t["end"] > a)
                out.append((w * min(talk, 1), c, a, w, min(talk, 1), text))
    return sorted(out, key=lambda x: -x[0])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("--n", type=int, default=5)
    args = ap.parse_args()
    use_project()
    clips = load_json(MANIFEST)["clips"]
    picked = []
    for cand in candidates(clips):  # 클립당 하나, 서로 다른 장면
        if all(cand[1]["id"] != p[1]["id"] for p in picked):
            picked.append(cand)
        if len(picked) == args.n:
            break
    out = WS / "wind_samples"
    out.mkdir(exist_ok=True)
    L = ["# 바람 소리 비교 샘플", "", f"바람 줄이기 필터(후보): `{WIND_FILTER}`", "",
         "| # | 파일 | 구간 | 바람 비율 | 대화 비율 | 대사 |", "|---|---|---|---|---|---|"]
    for k, (_, c, a, w, talk, text) in enumerate(picked, 1):
        for tag, af in (("원본", None), ("바람줄임", WIND_FILTER)):
            ffmpeg(["-y", "-v", "error", *hwdec(c["codec"]), "-ss", f"{a:.2f}", "-t", str(LEN), "-i", media(c),
                    "-vf", "scale=-2:720,format=yuv420p", "-c:v", "libx264", "-crf", "23", "-preset", "veryfast",
                    *(["-af", af] if af else []), "-c:a", "aac", "-b:a", "192k", str(out / f"{k:02d}_{tag}.mp4")],
                   label=f"샘플 {k} {tag}")
        L.append(f"| {k:02d} | {c['name']} | {tc(a)}~{tc(a + LEN)} | {w:.0%} | {talk:.0%} | {text[:80]} |")
        print(f"  {k:02d} {c['name']} {tc(a)} 바람 {w:.0%} 대화 {talk:.0%}", flush=True)
    (out / "목록.md").write_text("\n".join(L) + "\n")
    print(f"→ {out}")


if __name__ == "__main__":
    main()
