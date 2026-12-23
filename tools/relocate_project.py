"""원본 폴더나 완성본 결과물 폴더를 외장하드(또는 다른 위치)로 옮겼을 때 경로를 다시 연결하는 도구.
외장하드(/Volumes/)는 읽기만 하고, 로컬 workspace/{프로젝트}/manifest.json, 경로설정.json, fcp/*.fcpxml만 갱신한다.

  .venv/bin/python tools/relocate_project.py --project 26.09.13.오키나와 --source "/Volumes/외장하드/새원본폴더"
  .venv/bin/python tools/relocate_project.py --project 26.09.13.오키나와 --output "/Volumes/외장하드/완성본폴더"
"""
import argparse
import sys
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import common  # noqa: E402
from common import MANIFEST, VIDEO_EXT, WS, load_json, save_json, use_project  # noqa: E402


def nfc(s):
    return unicodedata.normalize("NFC", str(s))


def relink_source(new_src_dir: Path):
    if not new_src_dir.exists() or not new_src_dir.is_dir():
        raise SystemExit(f"지정한 원본 폴더가 존재하지 않습니다: {new_src_dir}")

    # 새 원본 폴더 안의 영상 파일 색인 (읽기 전용)
    by_rel = {}
    by_name = {}
    for p in new_src_dir.rglob("*"):
        if p.is_file() and p.suffix.lower() in VIDEO_EXT and not p.name.startswith("."):
            rel_key = nfc(p.relative_to(new_src_dir))
            by_rel[rel_key] = p
            by_name.setdefault(nfc(p.name), p)

    manifest = load_json(MANIFEST)
    if not manifest or "clips" not in manifest:
        raise SystemExit(f"manifest.json 없음: {MANIFEST}")

    matched = 0
    missing = []
    old_to_new = {}
    for c in manifest["clips"]:
        old_p = c.get("path", "")
        rel_key = nfc(c.get("rel") or c.get("name") or "")
        name_key = nfc(c.get("name") or Path(old_p).name)
        found = by_rel.get(rel_key) or by_name.get(name_key)
        if found:
            c["path"] = str(found)
            old_to_new[nfc(Path(old_p).name)] = found
            matched += 1
        else:
            missing.append(name_key)

    manifest["source"] = str(new_src_dir)
    save_json(MANIFEST, manifest)

    cfg_path = WS / "경로설정.json"
    cfg = load_json(cfg_path, {})
    cfg["source_dir"] = str(new_src_dir)
    save_json(cfg_path, cfg)

    # fcp/*.fcpxml 안의 media-rep src 경로도 새 위치로 갱신
    fcp_dir = WS / "fcp"
    xml_updated = 0
    if fcp_dir.exists():
        for xml_file in fcp_dir.glob("*.fcpxml"):
            try:
                tree = ET.parse(xml_file)
                changed = False
                for mr in tree.getroot().iter("media-rep"):
                    src_url = mr.get("src", "")
                    if src_url.startswith("file://"):
                        parsed_path = urllib.parse.unquote(urllib.parse.urlparse(src_url).path)
                        fname = nfc(Path(parsed_path).name)
                        if fname in old_to_new:
                            new_file = old_to_new[fname]
                            mr.set("src", new_file.resolve().as_uri())
                            changed = True
                if changed:
                    tree.write(xml_file, encoding="utf-8", xml_declaration=True)
                    xml_updated += 1
            except Exception:
                pass

    print(f"✓ 원본 경로 재연결 완료: 총 {len(manifest['clips'])}개 중 {matched}개 연결됨 (FCPXML {xml_updated}개 갱신)")
    if missing:
        print(f"  ! 새 폴더에서 찾지 못한 파일 {len(missing)}개: {', '.join(missing[:5])}")


def relink_output(ext_out_dir: Path):
    if not ext_out_dir.exists() or not ext_out_dir.is_dir():
        raise SystemExit(f"지정한 완성본 폴더가 존재하지 않습니다: {ext_out_dir}")
    cfg_path = WS / "경로설정.json"
    cfg = load_json(cfg_path, {})
    cfg["external_output_dir"] = str(ext_out_dir)
    save_json(cfg_path, cfg)
    print(f"✓ 외장하드 완성본 보관 폴더 연결 완료: {ext_out_dir}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--source", help="새로 옮긴 촬영 원본 폴더 경로")
    ap.add_argument("--output", help="외장하드로 옮긴 완성본 결과물 폴더 경로")
    args = ap.parse_args()
    use_project()
    if args.source:
        relink_source(Path(args.source))
    if args.output:
        relink_output(Path(args.output))


if __name__ == "__main__":
    main()
