"""Step 0. 외장하드 원본 → 맥 내부 작업 폴더(media/<폴더명>/)로 가져오기. 외장하드는 읽기만 한다.

- 복사 전에 필요한 용량을 계산해, 복사 후에도 MIN_FREE(40GB) 이상 남을 때만 복사한다.
  모자라면 멈추고 묻는다 → 외장하드에서 직접 읽으려면 auto_edit.py ... --direct
- 원본을 한 번 읽으며 복사와 SHA-256을 함께 계산하고, 복사본을 다시 읽어 크기·해시가 같은지 확인한다.
- 이미 가져온 파일(기록된 크기·해시와 같은 복사본)은 건너뛴다.
- 복사본은 사용자가 직접 지운다. 이 코드는 media/ 안의 어떤 파일도 지우지 않는다.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

from common import ROOT, VIDEO_EXT, WORKSPACE

MEDIA = ROOT / "media"
MIN_FREE = 40 * 1024 ** 3
CHUNK = 8 * 1024 ** 2  # 한 번에 8MB씩 흘려 읽음 → 메모리 일정


def gb(n):
    return f"{n / 1024 ** 3:.1f}GB"


def videos(src):
    return sorted(p for p in Path(src).rglob("*")
                  if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in VIDEO_EXT)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while buf := f.read(CHUNK):
            h.update(buf)
    return h.hexdigest()


def copy_hashed(src, dst):
    """원본을 한 번만 읽으며 복사 + 해시."""
    h = hashlib.sha256()
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        while buf := fi.read(CHUNK):
            h.update(buf)
            fo.write(buf)
    return h.hexdigest()


def import_media(src, dest_root=MEDIA, free=None):
    """src 폴더의 영상들을 dest_root/<src 이름>/ 으로 가져와 검증. → 작업 폴더 경로"""
    src = Path(src)
    if not src.is_dir():
        raise SystemExit(f"폴더 없음: {src}")
    dest = Path(dest_root) / src.name
    record_path = dest / ".import.json"
    record = json.loads(record_path.read_text()) if record_path.exists() else {}
    files = videos(src)
    if not files:
        raise SystemExit(f"영상 없음: {src}")
    todo = []
    for f in files:
        rel = str(f.relative_to(src))
        r, out = record.get(rel), dest / rel
        if not (r and out.exists() and r["size"] == f.stat().st_size == out.stat().st_size):
            todo.append(f)
    need = sum(f.stat().st_size for f in todo)
    probe = Path(dest_root)
    while not probe.exists():
        probe = probe.parent
    free = shutil.disk_usage(probe).free if free is None else free
    print(f"원본 {len(files)}개 {gb(sum(f.stat().st_size for f in files))} / 새로 복사 {len(todo)}개 {gb(need)} / "
          f"맥 남은 공간 {gb(free)} → 복사 후 {gb(free - need)}")
    if free - need < MIN_FREE:
        raise SystemExit(f"용량 부족: 복사하면 {gb(free - need)}만 남음 (최소 {gb(MIN_FREE)} 필요). "
                         f"외장하드에서 직접 읽을까요? (auto_edit.py ... --direct)")
    dest.mkdir(parents=True, exist_ok=True)
    for i, f in enumerate(todo, 1):
        rel = str(f.relative_to(src))
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        part = out.with_name(out.name + ".part")
        print(f"  [{i}/{len(todo)}] {rel} ({gb(f.stat().st_size)})", flush=True)
        h_src = copy_hashed(f, part)
        st = f.stat()
        if part.stat().st_size != st.st_size or sha256(part) != h_src:
            raise SystemExit(f"검증 실패(크기/해시 불일치): {part} — 지우지 않고 남겨 둠, 확인 필요")
        os.replace(part, out)
        os.utime(out, (st.st_atime, st.st_mtime))  # 촬영 시각을 파일 수정 시각으로 추정하는 경우 대비
        record[rel] = {"size": st.st_size, "sha256": h_src, "source": str(f)}
        record_path.write_text(json.dumps(record, ensure_ascii=False, indent=2))
    total = sum(r["size"] for r in record.values())
    print(f"작업 폴더: {dest} ({len(record)}개, {gb(total)}) — 크기·SHA-256 검증 완료. 작업이 끝나면 --clean으로 정리하세요.")
    return dest


def clean_project(project, dest_root=MEDIA, ws_root=WORKSPACE, target="all"):
    """완성본 렌더가 끝난 프로젝트의 로컬 임시 대용량 폴더(media/, proxies/, cache/)만 안전하게 정리.
    취향 학습 재료(fcp/, edl_*.json, manifest.json, 취향*.md/json)와 외장하드 원본은 절대 건드리지 않는다."""
    ws = Path(ws_root) / project
    all_targets = [("media", "로컬 원본 복사본(media)", Path(dest_root) / project),
                   ("proxies", "이전 프록시(proxies)", ws / "proxies"),
                   ("cache", "렌더·분석 캐시(cache)", ws / "cache")]
    targets = [(label, p) for key, label, p in all_targets if target in ("all", key)]
    freed = 0
    for label, p in targets:
        if p.exists() and p.is_dir():
            sz = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            shutil.rmtree(p)
            freed += sz
            print(f"  정리 완료: {label} ({p}, {gb(sz)})")
    print(f"프로젝트 '{project}' 로컬 대용량 정리 완료 (대상: {target}, 총 {gb(freed)} 확보, fcp/·EDL·취향 기록은 보존됨)")
    return freed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src", nargs="?", help="외장하드 원본 영상 폴더")
    ap.add_argument("--clean", action="store_true", help="완성 후 로컬 media/·proxies/·cache/ 정리 (fcp/·취향 기록 보존)")
    ap.add_argument("--clean-target", default="all", choices=["all", "media", "proxies", "cache"],
                    help="정리할 항목 선택 (기본: all)")
    ap.add_argument("--project", help="정리할 프로젝트 이름 (--clean과 함께)")
    args = ap.parse_args()
    if args.clean:
        if not args.project:  # 지우는 명령이라 마지막 프로젝트로 넘겨짚지 않음
            ap.error("--clean은 --project <이름>을 꼭 지정하세요.")
        clean_project(args.project, target=args.clean_target)
        return
    if not args.src:
        ap.error("외장하드 원본 영상 폴더를 지정하거나 --clean을 사용하세요.")
    import_media(args.src)


if __name__ == "__main__":
    sys.exit(main())
