"""원본 폴더 요약 (읽기만): 파일 수, 용량, 카메라별 구성(모델, 해상도, fps, 코덱, 10bit, Log 표시, 길이).
실행: .venv/bin/python tools/inspect_source.py <원본 폴더>"""
import collections
import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import VIDEO_EXT, ffprobe, tc  # noqa: E402

spec = importlib.util.spec_from_file_location("scan", ROOT / "1_scan_and_filter.py")
scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scan)


def main(src):
    files = sorted(os.path.join(d, f) for d, _, fs in os.walk(src) for f in fs if not f.startswith("."))
    vids = [f for f in files if os.path.splitext(f)[1].lower() in VIDEO_EXT]
    other = [f for f in files if f not in vids]
    size = sum(os.path.getsize(f) for f in files)
    print(f"파일 {len(files)}개 (영상 {len(vids)}, 기타 {len(other)}), 총 {size / 1e9:.1f}GB")
    groups = collections.defaultdict(lambda: {"n": 0, "sec": 0.0, "gb": 0.0, "fps": collections.Counter(),
                                              "res": collections.Counter(), "codec": collections.Counter(),
                                              "log": 0, "trc": collections.Counter(), "audio": 0})
    for f in vids:
        try:
            c = scan.probe(f)
        except RuntimeError as e:
            print(f"  ! 읽기 실패: {f}: {e}")
            continue
        if c is None:
            continue
        v = next(s for s in ffprobe(f)["streams"] if s["codec_type"] == "video")
        key = f"{c['camera']} / {c['model'] or '-'} / 폴더 {Path(f).parent.name}"
        g = groups[key]
        g["n"] += 1
        g["sec"] += c["duration"]
        g["gb"] += os.path.getsize(f) / 1e9
        g["fps"][f"{c['fps']:g}"] += 1
        g["res"][f"{c['width']}x{c['height']}"] += 1
        g["codec"][f"{c['codec']} {v.get('pix_fmt')}"] += 1
        g["trc"][str(v.get("color_transfer"))] += 1
        g["log"] += bool(c["log_meta"])
        g["audio"] += c["has_audio"]
    print("\n| 카메라 / 모델 / 폴더 | 파일 | 분량 | 용량 | fps | 해상도 | 코덱·픽셀 | 감마(transfer) | Log 메타 | 오디오 |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for k, g in sorted(groups.items()):
        fmt = lambda cnt: ", ".join(f"{a}×{b}" for a, b in cnt.most_common())
        print(f"| {k} | {g['n']} | {tc(g['sec'])} | {g['gb']:.1f}GB | {fmt(g['fps'])} | {fmt(g['res'])} | {fmt(g['codec'])} "
              f"| {fmt(g['trc'])} | {g['log']} | {g['audio']} |")
    if other:
        print("\n기타 파일: " + ", ".join(sorted({os.path.splitext(f)[1].lower() or Path(f).name for f in other})))


if __name__ == "__main__":
    main(sys.argv[1])
