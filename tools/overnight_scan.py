"""밤샘 스캔: 맥이 잠들지 않게(caffeinate) 하고 원본 폴더(manifest의 source)를 외장하드에서 직접 스캔(--direct) + 2단계.
이미 가져온 파일은 media/ 복사본을 쓴다(1_scan). 파일 하나가 실패하면 파이프라인이 기록하고 계속한다.

  .venv/bin/python tools/overnight_scan.py --project 26.09.13.오키나와 [--preset vlog]
  → 로그 workspace/{프로젝트}/분석로그_직접스캔.log
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import MANIFEST, WS, load_json, use_project  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--preset", default="vlog")
    ap.add_argument("--scan-only", action="store_true", help="1단계만 (Log수정.txt 반영 등, 분석은 캐시)")
    args = ap.parse_args()
    use_project()
    src = load_json(MANIFEST)["source"]
    if not os.path.isdir(src):
        raise SystemExit(f"원본 폴더 없음: {src} (외장하드를 연결해 주세요)")
    awake = subprocess.Popen(["caffeinate", "-ims", "-w", str(os.getpid())])  # 이 프로세스가 끝나면 같이 끝남
    log = WS / "분석로그_직접스캔.log"
    with open(log, "w") as f:
        cmd = ([str(ROOT / "1_scan_and_filter.py"), src] if args.scan_only else
               [str(ROOT / "auto_edit.py"), src, "--preset", args.preset, "--direct"])
        r = subprocess.run([sys.executable, "-u", *cmd, "--project", args.project], stdout=f, stderr=subprocess.STDOUT, cwd=ROOT)
    awake.terminate()
    print(f"끝 (exit {r.returncode}) → {log}")
    sys.exit(r.returncode)


if __name__ == "__main__":
    main()
