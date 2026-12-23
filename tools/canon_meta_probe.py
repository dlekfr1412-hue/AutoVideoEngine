"""캐논 MP4 메타데이터 구조 살펴보기 (읽기만): moov 안 uuid 상자의 하위 상자와 CMT3(MakerNote) IFD 태그 목록.
  .venv/bin/python tools/canon_meta_probe.py <파일>..."""
import struct
import sys


def boxes(f, start, end):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        size, typ = struct.unpack(">I4s", f.read(8))
        hdr = 8
        if size == 1:
            size, hdr = struct.unpack(">Q", f.read(8))[0], 16
        elif size == 0:
            size = end - pos
        if size < hdr:
            return
        yield typ.decode("latin1"), pos + hdr, pos + size
        pos += size


def ifd(buf, off, le):
    e = "<" if le else ">"
    n = struct.unpack(e + "H", buf[off:off + 2])[0]
    out = []
    for k in range(n):
        tag, typ, cnt, val = struct.unpack(e + "HHII", buf[off + 2 + 12 * k: off + 14 + 12 * k])
        out.append((tag, typ, cnt, val))
    return out


def main(path):
    with open(path, "rb") as f:
        f.seek(0, 2)
        end = f.tell()
        for typ, a, b in boxes(f, 0, end):
            if typ != "moov":
                continue
            for t2, a2, b2 in boxes(f, a, b):
                if t2 != "uuid":
                    continue
                f.seek(a2)
                uid = f.read(16).hex()
                print("uuid", uid, b2 - a2)
                for t3, a3, b3 in boxes(f, a2 + 16, b2):
                    print("  ", t3, b3 - a3)
                    if t3 == "CMT3":
                        f.seek(a3)
                        buf = f.read(b3 - a3)
                        le = buf[:2] == b"II"
                        first = struct.unpack(("<" if le else ">") + "I", buf[4:8])[0]
                        for tag, typ_, cnt, val in ifd(buf, first, le):
                            print(f"     tag 0x{tag:04x} type {typ_} count {cnt} val/off {val}")
                        globals()["_cmt3"] = (buf, le)


if __name__ == "__main__":
    for p in sys.argv[1:]:
        print("==", p)
        main(p)
