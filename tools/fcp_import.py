"""Final Cut 왕복 가져오기 (/video-import-fcp): 사용자가 FCP에서 다듬어 내보낸 XML → 편집용 사본을 원본으로 바꾼 고정 EDL
+ 변경요약.md. 사용자 편집이 항상 우선이고, 규칙 충돌은 경고로만 알린다.

비교 기준: 내보낼 때 저장한 workspace/{프로젝트}/fcp/{프로젝트 이름}.export.json (3_build_output.py --fcp).
자동 보정은 하나뿐: 음악만 나오는 컷 지점(양쪽 컷 모두 현장음 없음)을 가장 가까운 박으로 최대 ±0.25초(롤 편집, 뒤는 그대로).
음악 페이드·덕킹은 빌드가 옮긴 위치 기준으로 다시 계산. 대화 컷의 시작·끝, 컷 순서, 자막 문구는 건드리지 않는다.
자막에서 같은 고침이 두 번 이상이면 프로젝트 glossary.txt에 '정답 = 오인식'으로 추가.

  .venv/bin/python tools/fcp_import.py --project 26.09.13.오키나와 오프닝.fcpxml 본편.fcpxml
  → workspace/{프로젝트}/fcp/edl_vlog_fcp.json (오프닝이 있으면 "opening"에 같이), 변경요약.md
"""
import argparse
import difflib
import importlib.util
import json
import re
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bgm_library  # noqa: E402
import fcpxml_io  # noqa: E402
from common import MANIFEST, WS, load_json, tc, use_project  # noqa: E402

spec = importlib.util.spec_from_file_location("build", ROOT / "3_build_output.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)

SNAP_TOL = Fraction(1, 4)   # 음악 컷 지점 박 맞춤 최대 이동(초)
MUTED = -60                 # 이 dB 이하면 현장음 없음(B-roll)
OPENING_WORD = "오프닝"


def fcp_dir():
    return WS / "fcp"


def clip_index(clips):
    """미디어 경로(사본·원본·복사본)·이름 → 클립."""
    idx = {}
    for c in clips:
        if c.get("proxy"):
            idx[str((WS / c["proxy"]["path"]).resolve())] = c
        for k in ("path", "local"):
            if c.get(k):
                idx[str(Path(c[k]))] = c
        idx.setdefault(Path(c["name"]).stem, c)
    return idx


def find_clip(idx, src, asset_name):
    if src is not None:
        for k in (str(Path(src).resolve()), str(src)):
            if k in idx:
                return idx[k]
        if Path(src).stem in idx:
            return idx[Path(src).stem]
    return idx.get(asset_name or "")


def tag_of(r):
    """내보낸 컷 표시 → (원래 컷 번호, clip_id) 또는 (None, None). 노트 'cut=12 clip=…' 우선, 없으면 이름 '#12 …'."""
    m = re.search(r"cut=(\S+)\s+clip=(\S+)", r.get("note") or "")
    if m:
        return m.group(1), m.group(2)
    m = re.match(r"#(\S+)\s", r.get("name") or "")
    return (m.group(1), None) if m else (None, None)


def lis(seq):
    """가장 긴 증가 부분 수열의 인덱스 집합(순서 이동 판정)."""
    best, prev = [], {}
    tails = []
    for i, x in enumerate(seq):
        lo, hi = 0, len(tails)
        while lo < hi:
            mid = (lo + hi) // 2
            if seq[tails[mid]] < x:
                lo = mid + 1
            else:
                hi = mid
        prev[i] = tails[lo - 1] if lo else None
        if lo == len(tails):
            tails.append(i)
        else:
            tails[lo] = i
    k = tails[-1] if tails else None
    while k is not None:
        best.append(k)
        k = prev[k]
    return set(best)


def word_fixes(old, new):
    """자막 한 줄의 고침 → [(오인식, 정답)]: 바뀐 낱말에서 뒤쪽 같은 글자(조사)를 뺀 것."""
    out = []
    a, b_ = old.split(), new.split()
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b_).get_opcodes():
        if op != "replace":
            continue
        w0, w1 = " ".join(a[i1:i2]), " ".join(b_[j1:j2])
        while len(w0) > 2 and len(w1) > 2 and w0[-1] == w1[-1]:
            w0, w1 = w0[:-1], w1[:-1]
        if re.sub(r"\W", "", w0) != re.sub(r"\W", "", w1):
            out.append((w0, w1))
    return out


def add_glossary(pairs):
    """[(오인식, 정답)] → 프로젝트 glossary.txt에 '정답 = 오인식' (이미 있으면 건너뜀). → 추가한 목록"""
    path = WS / "glossary.txt"
    lines = path.read_text().splitlines() if path.exists() else []
    added = []
    for wrong, right in pairs:
        i = next((k for k, l in enumerate(lines) if l.split("=")[0].strip() == right and "=" in l), None)
        if i is None:
            lines.append(f"{right} = {wrong}")
        elif wrong in [w.strip().rstrip("?") for w in lines[i].split("=", 1)[1].split(",")]:
            continue
        else:
            lines[i] += f", {wrong}"
        added.append(f"{right} = {wrong}")
    if added:
        path.write_text("\n".join(lines) + "\n")
    return added


def import_project(path, pname, clips, by_id):
    """FCPXML 프로젝트 하나 → (고정 EDL 조각, 요약 dict)."""
    fx = fcpxml_io.read(path, pname)
    pname = bgm_library.nfc(fx["name"])  # FCP 내보내기 이름은 NFD일 수 있음
    frame = fx["frame"]
    snap = load_json(fcp_dir() / f"{pname}.export.json") or {"cuts": [], "music_tracks": [], "layers": [], "texts": []}
    if snap.get("frame") and Fraction(snap["frame"]) != frame:
        raise SystemExit(f"'{pname}' 타임라인 프레임이 내보낼 때와 다릅니다({frame} ≠ {snap['frame']}) — 프로젝트 설정을 확인해 주세요")
    b.set_output_fps(1 / frame)
    idx = clip_index(clips)
    S = {"odd": [dict(o, tl=float(o["tl"])) for o in fx["odd"]], "cuts": [], "subs": [], "music": [], "layers": [],
         "snaps": [], "warn": []}
    removed = []  # (타임라인 초, 길이) — 빈 화면·모르는 미디어를 뺀 곳 → 뒤를 당김

    def shift(t):
        return t - sum(d for s, d in removed if s < t)

    # 주 스토리라인 → 컷
    orig = {c["n"]: c for c in snap["cuts"]}
    new = []
    for r in fx["spine"]:
        if r["kind"] == "gap":
            removed.append((r["tl"], r["dur"]))
            S["odd"].append({"tl": float(r["tl"]), "what": f"빈 구간 {float(r['dur']):.2f}초", "how": "없앰(뒤를 당김)"})
            continue
        c = find_clip(idx, r["src"], r["asset"])
        if c is None or r["kind"] != "video" or not r["enabled"]:
            removed.append((r["tl"], r["dur"]))
            why = "꺼진 클립" if not r["enabled"] else ("소리만 있는 클립" if c else f"알 수 없는 미디어 {r['asset']}")
            S["odd"].append({"tl": float(r["tl"]), "what": f"주 스토리라인 {why} ({r['name']})", "how": "건너뜀(뒤를 당김)"})
            continue
        n0, cid0 = tag_of(r)
        dur_f = round(r["dur"] / frame)
        o = orig.get(n0)
        vol = 0.0 if r["vol"] is None else r["vol"]
        if o and abs(vol - o["vol"]) < 0.05:
            vol_db = o["vol"] if o["vol_set"] or o["vol"] <= MUTED else None  # 내보낸 그대로면 원래 설정(자동 대화 음량)
        else:
            vol_db = -96 if vol <= MUTED else vol
            if o:
                S["cuts"].append((n0, "음량 변경", f"{o['vol']:g} → {vol:g}dB"))
        slow = r["rate"] if r["rate"] is not None and r["rate"] < 1 else 1  # 일정한 슬로우만 반영(곡선·빨리 감기는 정배속)
        if r.get("fcp_color"):
            S["cuts"].append((n0 or f"+{len(new) + 1}", "색보정 (FCP)", ", ".join(r["fcp_color"]["effects"])))
        new.append({"clip_id": c["id"], "in": r["in"], "out": r["in"] + dur_f * frame * slow, "dur": dur_f, "rate": slow,
                    "lead": round(r["lead"] / frame), "tail": round(r["tail"] / frame), "volume_db": vol_db,
                    "tl": r["tl"], "n0": n0 if o else None, "cid0": cid0, "reason": o["reason"] if o else "Final Cut에서 추가",
                    "src_name": c["name"], "fcp_color": r.get("fcp_color")})
    # 컷 비교: 같은 원래 컷 / 교체 / 추가 / 나눔 / 삭제 / 순서 이동
    seen, first_pos = Counter(), {}
    for k, x in enumerate(new):
        n0 = x["n0"]
        if n0 is None:
            continue
        seen[n0] += 1
        o = orig[n0]
        if o["clip_id"] != x["clip_id"]:
            x["n"] = n0
            S["cuts"].append((n0, "다른 장면으로 교체", f"{by_id[o['clip_id']]['name']} → {x['src_name']} {tc(float(x['in']))}"))
            x["reason"] = "Final Cut에서 교체"
            continue
        x["n"] = n0 if seen[n0] == 1 else f"{n0}{chr(ord('a') + seen[n0] - 1)}"
        first_pos.setdefault(n0, k)
        if seen[n0] == 1:
            dd = (x["dur"] - o["dur"]) * frame
            din, dout = x["in"] - Fraction(str(o["in"])), x["out"] - Fraction(str(o["out"]))
            if abs(din) >= frame / 2 or abs(dout) >= frame / 2:
                parts = [f"시작 {float(din):+.2f}초" if abs(din) >= frame / 2 else "", f"끝 {float(dout):+.2f}초" if abs(dout) >= frame / 2 else ""]
                S["cuts"].append((n0, f"{float(dd):+.2f}초" if dd else "길이 같음, 구간 이동", ", ".join(p for p in parts if p)))
            if (x["lead"], x["tail"]) != (o["lead"], o["tail"]):
                S["cuts"].append((n0, "J/L컷 변경", f"소리 앞 {x['lead'] - o['lead']:+d} / 뒤 {x['tail'] - o['tail']:+d}프레임"))
    for n0, k in seen.items():
        if k > 1:
            S["cuts"].append((n0, f"{k}조각으로 나눔", ""))
    for k, x in enumerate(new):
        if x.get("n") is None:
            x["n"] = f"+{k + 1}"
            S["cuts"].append((x["n"], "새 컷 추가", f"{x['src_name']} {tc(float(x['in']))}~{tc(float(x['out']))}"))
    order = [list(orig).index(x["n0"]) for k, x in enumerate(new) if x["n0"] and first_pos.get(x["n0"]) == k]
    keep = lis(order)
    moved = [list(orig)[v] for i, v in enumerate(order) if i not in keep]
    for n0 in moved:
        S["cuts"].append((n0, "순서 이동", ""))
    for n0 in orig:
        if n0 not in seen:
            S["cuts"].append((n0, "삭제", f"{by_id.get(orig[n0]['clip_id'], {}).get('name', '')}"))
    # 연결 클립(영상) · 음악 · 기타 오디오
    layers, music = [], []
    for r in fx["connected"]:
        t = shift(r["tl"])
        if r["kind"] == "music":
            if not r["enabled"]:
                continue
            # 보관함에 복사해 가져오면 경로가 FCP 보관함으로 바뀜 → 같은 파일 이름이면 노트(music=bgm 상대 경로)를 씀
            m = re.match(r"music=(.+)", r["note"] or "")
            song = m.group(1).strip() if m and bgm_library.nfc(Path(m.group(1).strip()).name) == bgm_library.nfc(Path(r["src"] or "").name) else bgm_library.rel(r["src"])
            music.append({"song": song, "start": r["in"], "dur": r["dur"], "at": t})
        elif r["kind"] == "video" and r["enabled"]:
            c = find_clip(idx, r["src"], r["asset"])
            if c is None:
                S["odd"].append({"tl": float(r["tl"]), "what": f"연결된 알 수 없는 영상 {r['asset']}", "how": "건너뜀"})
                continue
            layers.append({"clip_id": c["id"], "in": r["in"], "t": t, "d": r["dur"]})
        elif r["enabled"]:
            S["odd"].append({"tl": float(r["tl"]), "what": f"연결된 오디오 '{r['name']}'", "how": "반영하지 않음(현장음은 컷의 소리, 음악은 bgm/ 곡만)"})
    music.sort(key=lambda m: m["at"])
    # 음악 비교
    om = snap["music_tracks"]
    for k in range(max(len(om), len(music))):
        a = om[k] if k < len(om) else None
        m = music[k] if k < len(music) else None
        if a and not m:
            S["music"].append((k + 1, "삭제", f"{Path(a['song']).stem} {tc(a['at'])}"))
        elif m and not a:
            S["music"].append((k + 1, "추가", f"{Path(m['song']).stem} {tc(float(m['at']))} 길이 {float(m['dur']):.1f}초"))
        else:
            ch = []
            if Path(a["song"]).name != Path(m["song"]).name:
                ch.append(f"곡 {Path(a['song']).stem} → {Path(m['song']).stem}")
            if abs(float(m["at"]) - a["at"]) >= float(frame):
                ch.append(f"위치 {float(m['at']) - a['at']:+.2f}초")
            if abs(float(m["dur"]) - a["dur"]) >= float(frame):
                ch.append(f"길이 {float(m['dur']) - a['dur']:+.2f}초")
            if abs(float(m["start"]) - a["start"]) >= float(frame):
                ch.append(f"곡 안 시작 {float(m['start']) - a['start']:+.2f}초")
            if ch:
                S["music"].append((k + 1, ", ".join(ch), f"{Path(m['song']).stem} {tc(float(m['at']))}"))
    if len(layers) != len(snap["layers"]) or any(
            abs(float(l["t"]) - o["t"]) >= float(frame) or l["clip_id"] != o["clip_id"] for l, o in zip(layers, snap["layers"])):
        S["layers"].append(f"연결 영상 {len(snap['layers'])}개 → {len(layers)}개 (위치·장면 바뀐 것 포함)")
    # 컷 타임라인 위치(뺀 구간을 당긴 뒤)
    pos = Fraction(0)
    for x in new:
        x["t"] = pos
        pos += x["dur"] * frame

    def locate(t, cuts, f=float):
        """타임라인 초 → (clip_id, 원본 초): 컷을 늘리거나 앞 컷이 바뀌어 자막이 함께 밀린 것은 변경으로 보지 않게."""
        for x in reversed(cuts):  # 컷 경계에 딱 붙은 자막은 뒤 컷(반올림 오차로 앞 컷에 잡히지 않게)
            if f(x["t"]) - float(frame) / 2 <= t < f(x["t"]) + x["dur"] * float(frame):
                return x["clip_id"], f(x["in"]) + t - f(x["t"])
        return None, t
    # 자막·타이틀
    texts = []
    places = {t["text"] for t in snap["texts"] if t["kind"] == "place"}
    for x in fx["texts"]:
        if not x["enabled"] or not x["text"].strip():
            continue
        note = x.get("note") or ""
        # FCP는 가져올 때 레인 번호를 당겨 붙인다(6 → 1) → 자막은 note(kind=sub), 하단 위치, caption 태그, 레인으로 식별
        is_sub = x["tag"] == "caption" or note.startswith("kind=sub") or x["pos"] == "0 -38" or x["lane"] == b.LANE["sub"]
        if is_sub:
            if x.get("pos") and x["pos"] != "0 -38":
                kind = f"sub:{x['pos']}"
            elif note.startswith("kind=sub:"):
                kind = note.split("=", 1)[1].strip()
            else:
                kind = "sub"
        else:
            kind = "place" if x["text"] in places else "center"
        s0 = shift(x["tl"])
        texts.append({"start": round(float(s0), 4), "end": round(float(s0 + x["dur"]), 4), "text": x["text"], "kind": kind})
    texts.sort(key=lambda t: t["start"])
    key = lambda t, cuts: (*locate(t["start"], cuts), t["end"] - t["start"])  # (clip_id, 원본 시작초, 길이)
    old_subs = [(t, key(t, snap["cuts"])) for t in snap["texts"] if str(t["kind"]).startswith("sub")]
    new_subs = [(t, key(t, new)) for t in texts if str(t["kind"]).startswith("sub")]
    used, fixes = set(), []
    for t, (cid, s0, d0) in new_subs:
        ov = lambda o: min(o[1][1] + o[1][2], s0 + d0) - max(o[1][1], s0) if o[1][0] == cid else -1
        cands = [(i, o) for i, o in enumerate(old_subs) if i not in used and ov(o) > 0]
        if not cands:
            t["user_timed"] = True
            S["subs"].append(("추가", "", t["text"], tc(t["start"])))
            continue
        i, (o, (_, os0, od)) = max(cands, key=lambda io: (io[1][0]["text"] == t["text"], ov(io[1])))
        used.add(i)
        if o["text"] != t["text"]:
            S["subs"].append(("문구 수정", o["text"], t["text"], tc(t["start"])))
            fixes += word_fixes(o["text"], t["text"])
        if abs(os0 - s0) >= float(frame) * 2 or abs(os0 + od - s0 - d0) >= float(frame) * 2:
            t["user_timed"] = True
            S["subs"].append(("타이밍", f"시작 {s0 - os0:+.2f}초, 끝 {s0 + d0 - os0 - od:+.2f}초 (같은 화면 기준)", "", tc(t["start"])))
        if o.get("kind", "sub") != t["kind"]:
            S["subs"].append(("위치 변경", o.get("kind", "sub"), t["kind"], tc(t["start"])))
    for i, (o, _) in enumerate(old_subs):
        if i not in used:
            S["subs"].append(("삭제", o["text"], "", tc(o["start"])))
    S["fixes"] = fixes
    # 음악만 나오는 컷 지점 박 맞춤: 오프닝(Q5, V-21)은 ±0.25초 자동 스냅, 본편(P-01·P-02)은 제안 목록만 기록
    is_opening = OPENING_WORD in bgm_library.nfc(pname)
    for m in music:
        m["_path"] = b.bgm_path(m["song"])
    for i in range(len(new) - 1):
        a, c2 = new[i], new[i + 1]
        x = c2["t"]
        if not ((a["volume_db"] or 0) <= MUTED and (c2["volume_db"] or 0) <= MUTED):
            continue  # 대화(현장음) 컷의 시작·끝은 건드리지 않음
        tr = next((m for m in music if m["at"] < x < m["at"] + m["dur"]), None)
        if tr is None:
            continue
        beats = [tr["at"] + Fraction(v).limit_denominator(48000) - tr["start"] for v in b.beats_for(tr["_path"])]
        cand = [v for v in beats if abs(v - x) <= SNAP_TOL]  # 가장 가까운 박(사용자 지정 규칙)
        if not cand:
            continue
        v = min(cand, key=lambda v: abs(v - x))
        if abs(v - x) <= frame:  # 이미 박 위(프레임 반올림 차이)면 그대로
            continue
        d = round((v - x) / frame)
        nd_a, nd_b = a["dur"] + d, c2["dur"] - d
        src_max = by_id[c2["clip_id"]]["duration"]
        if nd_a < 1 or nd_b < 1 or a["out"] + d * frame > by_id[a["clip_id"]]["duration"] or c2["in"] + d * frame < 0 \
                or c2["out"] > src_max:
            continue
        if is_opening:
            a["dur"], a["out"] = nd_a, a["out"] + d * frame
            c2["dur"], c2["in"], c2["t"] = nd_b, c2["in"] + d * frame, c2["t"] + d * frame
        S["snaps"].append((a["n"], c2["n"], f"{float(d * frame):+.3f}초 ({d:+d}프레임)", tc(float(x))))
    # 고정 EDL 조각
    for m in music:
        m.pop("_path")
        m.update({k: round(float(m[k]), 6) for k in ("start", "dur", "at")})
    music_cut = lambda x: (x["volume_db"] or 0) <= MUTED and any(m["at"] <= float(x["t"]) < m["at"] + m["dur"] for m in music)
    part = {"project": pname, "locked": True, "source_fcp": str(Path(path).resolve()), "preset": snap.get("preset", "vlog"),
            "clips": [{"clip_id": x["clip_id"], "in": round(float(x["in"]), 6), "out": round(float(x["out"]), 6),
                       "volume_db": x["volume_db"], "lead": x["lead"], "tail": x["tail"], "n": x["n"], "reason": x["reason"],
                       "music": music_cut(x), **({"rate": float(x["rate"])} if x["rate"] != 1 else {}),
                       **({"fcp_color": x["fcp_color"]} if x.get("fcp_color") else {})} for x in new],
            "layers": [{**l, "in": round(float(l["in"]), 6), "t": round(float(l["t"]), 6), "d": round(float(l["d"]), 6)} for l in layers],
            "music_tracks": music, "texts": texts}
    return part, S


def rule_warnings(part, opening, clips):
    """사용자 편집과 규칙이 부딪히는 곳(경고만): 시간 역행, 같은 구도·화각 반복, 이유 없이 긴 B-roll, 음악 페이드와 대사 겹침."""
    p = b.preset(part.get("preset", "vlog"))
    items, tracks, _, _ = b.locked_part(part, p, clips)
    out = b.order_check(items, not opening)
    try:
        out += b.framing_check(items)
    except SystemExit as e:  # 원본을 읽을 수 없으면(외장하드) 화면 검사만 건너뜀
        out.append(f"(같은 화각 검사 건너뜀: {str(e)[:120]})")
    out += [w for w in b.plan_warnings(items) if "8초" in w]
    blk = {i for i, it in enumerate(items) if it.get("music")}
    T = float(sum(it["dur"] for it in items) * b.FRAME)
    out += [f"음악 페이드가 대사와 겹침 {o}" for o in b.fade_overlaps(tracks, b.live_ranges(items, blk), T)]
    return out


def table(rows, head):
    return [f"| {' | '.join(head)} |", "|" + "---|" * len(head)] + [f"| {' | '.join(str(c).replace(chr(10), ' / ') for c in r)} |" for r in rows]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("xml", nargs="+", help="Final Cut에서 내보낸 .fcpxml/.fcpxmld (오프닝·본편 둘 또는 하나)")
    ap.add_argument("--preset", default="vlog")
    ap.add_argument("--out", help="기본: workspace/{프로젝트}/fcp/edl_{preset}_fcp.json")
    args = ap.parse_args()
    use_project()
    clips = load_json(MANIFEST)["clips"]
    by_id = {c["id"]: c for c in clips}
    found = []
    for x in args.xml:
        names = [p.get("name") for p in fcpxml_io.load(x).iter("project")]
        found += [(x, n) for n in names]
    if not found or len(found) > 2:
        raise SystemExit(f"프로젝트가 1~2개여야 합니다: {[n for _, n in found]}")
    parts, summaries = {}, {}
    for x, n in found:
        role = "opening" if OPENING_WORD in bgm_library.nfc(n) else "main"
        if role in parts:
            raise SystemExit(f"같은 역할의 프로젝트가 둘: {n}")
        parts[role], summaries[role] = import_project(x, n, clips, by_id)
    main_part = parts.get("main") or parts["opening"]
    edl = {**main_part, "preset": args.preset}
    if "main" in parts and "opening" in parts:
        edl["opening"] = parts["opening"]
    out = Path(args.out).resolve() if args.out else fcp_dir() / f"edl_{args.preset}_fcp.json"
    out.parent.mkdir(exist_ok=True)
    # 고유명사 사전: 같은 고침이 두 번 이상
    cnt = Counter(f for S in summaries.values() for f in S["fixes"])
    added = add_glossary([f for f, k in cnt.items() if k >= 2])
    L = [f"# 변경요약 — {', '.join(p['project'] for p in parts.values())}", "",
         f"원본: {', '.join(Path(x).name for x in args.xml)} → 고정 EDL `{out.relative_to(WS)}` (편집용 사본 → 원본으로 바꿈)", "",
         "**사용자 편집이 우선**입니다. 아래 '규칙 경고'는 알림만 하고 반영하지 않았습니다(고칠지 정해 주세요).", ""]
    rows = []
    for role, S in summaries.items():
        nm = parts[role]["project"]
        kinds = Counter(k.split(" ")[0] if not k.startswith(("+", "-")) else "길이" for _, k, _ in S["cuts"])
        rows.append((nm, len(parts[role]["clips"]), ", ".join(f"{k} {v}" for k, v in kinds.items()) or "변경 없음",
                     len(S["subs"]), len(S["music"]), len(S["snaps"]), len(S["odd"])))
    L += ["## 한눈에", ""] + table(rows, ["프로젝트", "컷", "컷 변경", "자막 변경", "음악 변경", "자동 보정", "해석 어려운 항목"]) + [""]
    for role, S in summaries.items():
        nm = parts[role]["project"]
        L += [f"## {nm}", ""]
        if S["cuts"]:
            L += ["### 컷", ""] + table([(f"#{n}", k, d) for n, k, d in S["cuts"]], ["컷", "변경", "자세히"]) + [""]
        subs_ = S["subs"]
        if subs_:
            L += [f"### 자막 ({len(subs_)})", ""] + table([(t, k, o, n) for k, o, n, t in subs_], ["시각", "변경", "전", "후"]) + [""]
        if S["music"]:
            L += ["### 음악", ""] + table(S["music"], ["곡 순서", "변경", "지금"]) + \
                 ["", "음악 페이드·덕킹은 옮긴 위치 기준으로 빌드가 다시 계산합니다(FCP에서 넣은 음량 키프레임은 쓰지 않음).", ""]
        for l in S["layers"]:
            L += [f"- {l}", ""]
        if S["snaps"]:
            snap_head = "박 맞춤 적용 (오프닝 음악 컷 지점, 최대 ±0.25초 — V-21)" if role == "opening" else \
                        "박 맞춤 제안 (본편 음악만 나오는 컷 지점, 최대 ±0.25초 — P-02: 자동 이동 안 함)"
            L += [f"### {snap_head}", ""] + \
                 table([(t, f"#{a} | #{c}", d) for a, c, d, t in S["snaps"]], ["시각", "컷 지점", "이동/제안"]) + [""]
        warns = rule_warnings(parts[role], role == "opening", by_id)
        if warns:
            L += ["### 규칙 경고 (반영 안 함 — 사용자 편집 우선)", ""] + [f"- {w}" for w in warns] + [""]
        if S["odd"]:
            L += ["### 해석이 어려운 항목", ""] + table([(tc(o["tl"]), o["what"], o["how"]) for o in S["odd"]],
                                                    ["시각", "항목", "처리"]) + [""]
    if added:
        L += ["## 고유명사 사전에 추가 (같은 고침 2번 이상)", ""] + [f"- `{a}`" for a in added] + [""]
    L += ["## 다음", "", "확인되면 최종 렌더:",
          f"`.venv/bin/python auto_edit.py --project {WS.name} --preset {args.preset} --final --edl {out.relative_to(ROOT)} "
          "--master-height 1440 --fps-ok`", ""]
    out.write_text(json.dumps(edl, ensure_ascii=False, indent=1))
    (fcp_dir() / "변경요약.md").write_text("\n".join(L))
    print("\n".join(L))


if __name__ == "__main__":
    main()
