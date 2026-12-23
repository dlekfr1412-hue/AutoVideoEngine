"""(2026-10-27 실행 완료) 한 번만 쓰는 이전 도구: workspace/ 한 곳에 섞여 있던 결과를 workspace/{프로젝트}/로 나눔 (2026-10-27).

  .venv/bin/python tools/migrate_projects.py         # 계획만 출력
  .venv/bin/python tools/migrate_projects.py --run   # 실행 + 전후 파일 수·크기 확인

- 신혼여행: _backup_신혼여행_1027/에서 '복사'(백업 폴더는 그대로 둠) + workspace 바로 아래의 신혼여행 파일은 이동
- 오키나와: workspace 바로 아래의 결과를 이동
- 클립별 캐시(analysis·thumbs·transcripts·audio_peaks)는 각 manifest의 클립 id로 나눔
- 지우는 것 없음(빈 폴더만 정리). 같은 디스크 안 이동이라 rename
"""
import hashlib
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import WORKSPACE, load_json  # noqa: E402

W = WORKSPACE
BACKUP = W / "_backup_신혼여행_1027"
HONEY, OKI = W / "신혼여행", W / "26.09.13.오키나와"
PER_CLIP = ("analysis", "thumbs", "transcripts", "audio_peaks")


def files(root, skip=()):
    return {p: p.stat().st_size for p in root.rglob("*") if p.is_file() and not any(s in p.parents for s in skip)}


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest()


def plan():
    honey_ids = {c["id"] for c in load_json(BACKUP / "manifest.json")["clips"]}
    oki_ids = {c["id"] for c in load_json(W / "manifest.json")["clips"]}
    assert not honey_ids & oki_ids
    copies = [(BACKUP / n, HONEY / n) for n in ("manifest.json", "context_vlog.md", "contact_sheets.json", "contact_sheets")]
    moves = [(W / n, HONEY / n) for n in ("context_pre_wedding.md", "edl_pre_wedding.json", "edl_vlog.json",
                                          "build_pre_wedding.log", "build_vlog.log", "run_vlog.log", "beat_grid.json")]
    moves += [(W / n, OKI / n) for n in ("manifest.json", "context_vlog.md", "contact_sheets.json", "contact_sheets",
                                         "분석로그_오키나와.log", "분석보고_오키나와.md", "_overnight_first.json")]
    copies.append((W / "beat_grid.json", OKI / "beat_grid.json"))  # 곡 비트 캐시: 두 프로젝트 모두에 (moves보다 먼저 복사)
    moves.append((ROOT / "glossary.txt", OKI / "glossary.txt"))  # 오키나와 초안 → 프로젝트별, 공통은 새로 만듦
    unknown = []
    for d in PER_CLIP:
        for p in sorted((W / d).iterdir()):
            cid = p.name if p.is_dir() else p.stem
            dest = HONEY if cid in honey_ids else OKI if cid in oki_ids else None
            if dest:
                moves.append((p, dest / d / p.name))
            else:
                unknown.append(p)
    return copies, moves, unknown


def main(run):
    copies, moves, unknown = plan()
    for s, d in copies:
        print(f"복사 {s.relative_to(ROOT)} → {d.relative_to(ROOT)}")
    for s, d in moves:
        if s.parent.name not in PER_CLIP:
            print(f"이동 {s.relative_to(ROOT)} → {d.relative_to(ROOT)}")
    for d in PER_CLIP:
        for proj in (HONEY, OKI):
            n = sum(1 for s, t in moves if s.parent.name == d and t.parents[1] == proj)
            print(f"이동 workspace/{d}/ 클립 {n}개 → {proj.name}/{d}/")
    print(f"주인 없는 항목(그대로 둠): {[str(p.relative_to(ROOT)) for p in unknown] or '없음'}")
    if not run:
        return
    for _, d in copies + moves:
        assert not d.exists(), f"이미 있음: {d}"
    before = files(W, skip=(BACKUP,))
    glossary = (ROOT / "glossary.txt").stat().st_size
    copied = {}
    for s, d in copies:
        d.parent.mkdir(parents=True, exist_ok=True)
        if s.is_dir():
            shutil.copytree(s, d, copy_function=shutil.copy2)
        else:
            shutil.copy2(s, d)
        for f in ([s] if s.is_file() else [p for p in s.rglob("*") if p.is_file()]):
            copied[f] = d / f.relative_to(s) if s.is_dir() else d
    for s, d in moves:
        d.parent.mkdir(parents=True, exist_ok=True)
        os.rename(s, d)
    for d in PER_CLIP:
        if (W / d).exists() and not any((W / d).iterdir()):
            (W / d).rmdir()
    (ROOT / "glossary.txt").write_text(
        "# 공통 고유명사 (모든 프로젝트). 프로젝트별은 workspace/{프로젝트}/glossary.txt — 형식은 subs.py 머리말\n")
    (W / ".last_project").write_text(OKI.name)

    after = files(W, skip=(BACKUP,))
    exp_n = len(before) + len(copied) + 1  # + 옮겨 온 glossary
    exp_b = sum(before.values()) + sum(d.stat().st_size for d in copied.values()) + glossary  # 원본은 이동됐을 수 있음
    print(f"\n이전 workspace(백업 제외): {len(before)}개 {sum(before.values()):,}B (+ 복사 {len(copied)}개, + glossary 1개)")
    print(f"이후 workspace(백업 제외): {len(after)}개 {sum(after.values()):,}B / 예상 {exp_n}개 {exp_b:,}B")
    assert len(after) == exp_n and sum(after.values()) == exp_b, "파일 수·크기 불일치"
    bad = [f for f, d in copied.items() if sha(f) != sha(d)]
    assert not bad, f"복사본 해시 불일치: {bad}"
    b_after = files(BACKUP)
    print(f"백업 폴더: {len(b_after)}개 {sum(b_after.values()):,}B (그대로)")
    for proj in (HONEY, OKI):
        fs = files(proj)
        print(f"{proj.name}: {len(fs)}개 {sum(fs.values()) / 1e6:.1f}MB")
    print("확인 완료: 파일 수·크기 일치, 복사본 SHA-256 일치")


if __name__ == "__main__":
    main("--run" in sys.argv)
