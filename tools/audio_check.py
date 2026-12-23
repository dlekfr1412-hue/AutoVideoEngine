"""프로젝트 대본·오디오 점검 (읽기만): '확인 필요'·버린 자막 수, 바람 소리 추정 구간.

  .venv/bin/python tools/audio_check.py --project 26.09.13.오키나와

바람 판정은 2단계(2_extract_context.wind_profile)와 같은 기준.
"""
import collections
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import subs  # noqa: E402
from common import MANIFEST, load_json, tc, use_project  # noqa: E402

spec = importlib.util.spec_from_file_location("b", ROOT / "3_build_output.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)
spec = importlib.util.spec_from_file_location("ext", ROOT / "2_extract_context.py")
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)


def wind_seconds(c):
    """→ (바람 의심 초, 전체 초, 바람 의심 1초 창 시작 목록). 2단계 wind/ 결과가 있으면 그대로 씀."""
    wind = load_json(ext.WIND_DIR / f"{c['id']}.json") or ext.wind_profile(c)
    hits = [t for t, v in enumerate(wind) if v >= ext.WIND_LOW]
    return len(hits), len(wind), hits


def main():
    use_project()
    clips = load_json(MANIFEST)["clips"]
    by = collections.defaultdict(lambda: collections.Counter())
    checks, drops = [], []
    for c in clips:
        cam = c["camera"]
        if not c["has_audio"]:
            continue
        log, dropped = [], []
        kept = subs.segments(c["id"], log=log, music=b.audio_kind(c), dropped=dropped)
        by[cam]["kept"] += len(kept)
        by[cam]["check"] += sum(1 for s in kept if s.get("check"))
        by[cam]["drop"] += len(dropped)
        checks += [(c["name"], s) for s in kept if s.get("check")]
        drops += [(c["name"], s) for s in dropped]
        w, total, hits = wind_seconds(c)
        by[cam]["wind"] += w
        by[cam]["sec"] += total
        speech = [(s["start"], s["end"]) for s in kept]
        by[cam]["wind_in_speech"] += sum(1 for t in hits if any(a < t + 1 and e > t for a, e in speech))
        print(f"  {c['name']}: 자막 {len(kept)} (확인 필요 {sum(1 for s in kept if s.get('check'))}, 버림 {len(dropped)}), "
              f"바람 의심 {w}/{total}초", flush=True)
    print("\n| 카메라 | 남은 자막 | 확인 필요 | 버린 자막 | 바람 의심 | 그중 대사와 겹침 | 오디오 길이 |")
    print("|---|---|---|---|---|---|---|")
    for cam, g in sorted(by.items()):
        print(f"| {cam} | {g['kept']} | {g['check']} | {g['drop']} | {tc(g['wind'])} ({g['wind'] / max(g['sec'], 1):.0%}) "
              f"| {tc(g['wind_in_speech'])} | {tc(g['sec'])} |")
    print("\n버린 자막 이유:", dict(collections.Counter(s.get("why", "?").split(" ")[0] for _, s in drops)))
    print("확인 필요 예:", [f"{n}: {s['text']}" for n, s in checks[:8]])
    print("버린 자막 예:", [f"{n}: {s['text']} ({s.get('why')})" for n, s in drops[:8]])


if __name__ == "__main__":
    main()
