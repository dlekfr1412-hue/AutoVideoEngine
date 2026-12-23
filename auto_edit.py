"""자동 편집 파이프라인 메인 CLI.

  python auto_edit.py /Volumes/HDD/폴더 --preset wedding [--offset Canon=-3600]   # 0) 맥으로 가져오기 → 1) 스캔 → 2) 컨텍스트
  python auto_edit.py /Volumes/HDD/폴더 --preset wedding --direct                  # 가져오지 않고 외장하드에서 직접 읽기
  python auto_edit.py --project 폴더 --preset wedding         # 3) 빌드만 (workspace/폴더/edl_wedding.json 필요)

프로젝트 = 원본 폴더명(--project로 바꿀 수 있음). 결과는 workspace/{프로젝트}/, output/{프로젝트}/.
빌드 때 --project를 빼면 마지막에 쓴 프로젝트(먼저 출력함).
Step 1~2가 끝나면 Claude가 workspace/{프로젝트}/context_{preset}.md 와 contact_sheets/ 를 보고 edl_{preset}.json 을 작성한다.
"""
import argparse
import subprocess
import sys
from pathlib import Path

import common
from common import ROOT, WORKSPACE, presets, project_name


def step(script, *args):
    print(f"\n=== {script} ===", flush=True)
    if subprocess.run([sys.executable, str(ROOT / script), *args], stdin=subprocess.DEVNULL).returncode:
        sys.exit(f"{script} 실패")


def parse(argv=None):
    """→ (args, extra): extra는 Step 2/3으로 넘길 옵션."""
    ap = argparse.ArgumentParser()
    ap.add_argument("src", nargs="?", help="외장하드 원본 영상 폴더 (생략 시 빌드만)")
    ap.add_argument("--preset", required=True, choices=list(presets()))
    ap.add_argument("--project", help="프로젝트 이름 (기본: 원본 폴더명, 빌드만 할 때는 마지막에 쓴 프로젝트)")
    ap.add_argument("--no-preview", action="store_true")
    ap.add_argument("--burn-subs", action="store_true", help="프리뷰에 대본 자막 굽기")
    ap.add_argument("--offset", action="append", default=[], metavar="CAMERA=SEC",
                    help="카메라별 촬영 시각 보정(초), 예: --offset Canon=-3600")
    ap.add_argument("--sort", choices=["time", "name"], default="time", help="클립 정렬: 촬영 시각 / 파일명")
    ap.add_argument("--direct", action="store_true", help="맥으로 가져오지 않고 외장하드에서 직접 읽기")
    # 값을 받는 빌드 옵션은 여기서 받아 넘김 — 모르는 옵션의 값(예: --master-height 1440의 1440)을 원본 폴더로 읽지 않게
    VALUE_OPTS = ("--master-height", "--subs", "--kakao-subs", "--srt", "--wind", "--edl", "--fcp", "--fcp-name", "--color-ref")
    for o in VALUE_OPTS:
        ap.add_argument(o, help="3_build_output.py로 전달")
    args, extra = ap.parse_known_args(argv)  # 나머지 옵션: 스캔 때는 Step 2(--lang 등), 빌드 때는 Step 3(--final 등)으로 전달
    extra += [x for o in VALUE_OPTS if getattr(args, o[2:].replace("-", "_")) is not None
              for x in (o, getattr(args, o[2:].replace("-", "_")))]

    return args, extra


def main():
    args, extra = parse()
    project = args.project or (project_name(args.src) if args.src else common.PROJECT)
    if not project:
        sys.exit(f"--project를 지정하세요. 있는 프로젝트: {', '.join(common.projects()) or '없음'}")
    print(f"프로젝트: {project}" + ("" if args.project or args.src else "  (--project 생략 → 마지막에 쓴 프로젝트)"), flush=True)
    proj = ["--project", project]
    step("bgm_library.py", "scan", "--quiet")  # bgm/ 바로 아래 새 곡이 있으면 먼저 분류 (스캔·빌드 모두)
    src = args.src
    if src and not args.direct:  # 기본: 맥 내부 작업 폴더(media/)로 복사·검증한 뒤 그 복사본으로 작업
        step("0_import_media.py", src)
        src = str(ROOT / "media" / Path(src).name)
    if src:
        step("1_scan_and_filter.py", src, f"--sort={args.sort}", *(f"--offset={o}" for o in args.offset), *proj)
        step("2_extract_context.py", "--preset", args.preset, *proj, *extra)
    ws = WORKSPACE / project
    edl = ws / f"edl_{args.preset}.json"
    if not args.src:  # 재스캔 직후엔 예전 EDL로 빌드하지 않음
        if not edl.exists():
            sys.exit(f"EDL 없음: {edl}")
        # 빌드 옵션(--final, --subs, --no-overlay, --srt, --kakao-force 등)은 3_build_output.py로 그대로 전달
        step("3_build_output.py", "--preset", args.preset, *proj, *(["--no-preview"] if args.no_preview else []),
             *(["--burn-subs"] if args.burn_subs else []), *extra)
    else:
        print(f"\n다음: Claude가 {ws / f'context_{args.preset}.md'} 를 읽고 {edl} 작성 → "
              f"python auto_edit.py --project {project} --preset {args.preset}")


if __name__ == "__main__":
    main()
