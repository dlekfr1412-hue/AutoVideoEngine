"""FCPXML 읽기·합치기 (Final Cut 왕복 편집용). 쓰기는 3_build_output.build_fcpxml.

- merge_project(bundle, new): 프로젝트 하나짜리 FCPXML을 묶음 파일(이벤트 하나 + 프로젝트 여러 개)에 넣는다.
  같은 이름 프로젝트는 바꾸고, 같은 미디어(src)·포맷·효과는 하나로, 이벤트 클립은 합친다.
- read(path): Final Cut이 내보낸 .fcpxml(또는 .fcpxmld 묶음)의 프로젝트를 타임라인 초 단위 목록으로 펼친다.
  주 스토리라인 클립, 연결된 영상·오디오, 타이틀·캡션, 해석이 어려운 항목(컴파운드·멀티캠·속도·전환·효과)을 따로.
"""
import copy
import re
import unicodedata
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from urllib.parse import unquote, urlparse

HEADER = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n\n'
CLIPS = ("asset-clip", "clip", "ref-clip", "sync-clip", "mc-clip", "gap", "title", "video", "audio", "audition", "caption")


def T(v, default="0s"):
    """'1001/24000s' | '5s' | None → Fraction 초."""
    v = (v or default).rstrip("s")
    return Fraction(v) if v else Fraction(0)


def src_path(url):
    return Path(unquote(urlparse(url).path)) if url.startswith("file:") else Path(url)


def _normalize_text_style_ids(root):
    """Final Cut Pro DTD 검증 통과를 위해 모든 text-style-def id와 text-style ref를 순수 영문+숫자(ts1, ts2...)로 정규화."""
    counter = 0
    for proj in root.findall(".//project"):
        ts_map = {}
        for el in proj.iter():
            if el.tag == "text-style-def":
                old_id = el.get("id", "")
                counter += 1
                new_id = f"ts{counter}"
                ts_map[old_id] = new_id
                el.set("id", new_id)
        for el in proj.iter():
            if el.tag == "text-style" and el.get("ref") in ts_map:
                el.set("ref", ts_map[el.get("ref")])


def write(root, path):
    _normalize_text_style_ids(root)
    ET.indent(root)
    Path(path).write_text(HEADER + ET.tostring(root, "unicode"))


# ---------------------------------------------------------------- 합치기

def merge_project(bundle, new):
    """new(프로젝트 하나)의 프로젝트·이벤트 클립을 bundle에 넣는다(없으면 new를 그대로 복사). → 프로젝트 이름"""
    bundle, new_root = Path(bundle), ET.parse(new).getroot()
    pname = new_root.find(".//project").get("name")
    if not bundle.exists():
        write(new_root, bundle)
        return pname
    root = ET.parse(bundle).getroot()
    res, nres = root.find("resources"), new_root.find("resources")
    used = {el.get("id") for el in root.iter() if el.get("id")}

    def key(el):
        if el.tag == "asset":
            mr = el.find("media-rep")
            return ("asset", mr.get("src") if mr is not None else el.get("name"))
        if el.tag == "effect":
            return ("effect", el.get("uid"))
        return (el.tag, tuple(sorted((k, v) for k, v in el.attrib.items() if k != "id")))

    have = {key(el): el.get("id") for el in res}
    have_el = {key(el): el for el in res}
    idmap = {}
    for el in list(nres):
        k = key(el)
        if k in have:
            idmap[el.get("id")] = have[k]
            if el.tag == "asset" and el.get("colorSpaceOverride"):
                have_el[k].set("colorSpaceOverride", el.get("colorSpaceOverride"))
            continue
        nid, n = el.get("id"), 0
        while nid in used:
            n += 1
            nid = f"{el.get('id')}_{n}"
        used.add(nid)
        idmap[el.get("id")] = have[k] = nid
        el.set("id", nid)
        res.append(el)
    for el in nres:  # 새로 넣은 자원 안의 format 참조
        if el.get("format") in idmap:
            el.set("format", idmap[el.get("format")])
    nevent = new_root.find("event")
    p_idx = len(root.findall(".//project")) + 1
    for el in nevent.iter():  # text-style-def id는 문서 전체에서 유일해야 하며 순수 ASCII ID여야 함
        if el.tag == "text-style-def":
            nid = f"p{p_idx}_{el.get('id')}"
            idmap[el.get("id")] = nid
            el.set("id", nid)
    for el in nevent.iter():
        for a in ("ref", "format"):
            if el.get(a) in idmap:
                el.set(a, idmap[el.get(a)])
    event = root.find("event")
    pname_nfc = unicodedata.normalize("NFC", pname or "")
    for old in event.findall("project"):
        if unicodedata.normalize("NFC", old.get("name") or "") == pname_nfc:
            event.remove(old)
    refs = {c.get("ref") for c in event.findall("asset-clip")}
    projects = event.findall("project")
    for c in nevent.findall("asset-clip"):
        if c.get("ref") not in refs:
            event.insert(len(event) - len(projects), c)  # 이벤트 클립은 프로젝트보다 앞에
            refs.add(c.get("ref"))
    event.append(nevent.find("project"))
    write(root, bundle)
    return pname


# ---------------------------------------------------------------- 읽기

def load(path):
    p = Path(path)
    if p.is_dir():  # Final Cut 11의 .fcpxmld 묶음
        p = p / "Info.fcpxml"
    return ET.parse(p).getroot()


def text_of(el):
    return "".join("".join(ts.itertext()) for t in el.findall("text") for ts in t.findall("text-style")) or \
        "".join(t_ for t in el.findall("text") for t_ in t.itertext())


def note_of(el):
    n = el.find("note")
    return (n.text or "").strip() if n is not None else ""


def rate_of(el):
    """timeMap → (일정한 속도 또는 None(곡선), 설명). 없으면 (1, '')."""
    tm = el.find("timeMap")
    if tm is None:
        return Fraction(1), ""
    pts = [(T(p.get("time")), T(p.get("value"))) for p in tm.findall("timept")]
    rates = {(v1 - v0) / (t1 - t0) for (t0, v0), (t1, v1) in zip(pts, pts[1:]) if t1 > t0}
    return (rates.pop() if len(rates) == 1 else None), "속도 곡선" if len(rates) > 1 else ""


def media_at(el, local):
    """클립 로컬 시각 local의 원본(미디어) 시각: timeMap이 있으면 그 대응을 따름."""
    tm = el.find("timeMap")
    if tm is None:
        return local
    pts = [(T(p.get("time")), T(p.get("value"))) for p in tm.findall("timept")]
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        if t0 <= local <= t1 and t1 > t0:
            return v0 + (local - t0) * (v1 - v0) / (t1 - t0)
    return local


def read(path, name=None):
    """→ {"name", "frame", "duration", "spine": [..], "connected": [..], "texts": [..], "odd": [..]} — 시간은 타임라인 초(Fraction).
    spine/connected 항목: {"tl", "dur", "src"(미디어 경로), "asset", "in"(원본 초, 자산 시작 기준), "name", "note", "lane",
    "vol"(dB 또는 None), "lead", "tail"(초), "enabled", "rate", "kind": video|audio|music}"""
    root = load(path)
    assets, formats, media = {}, {}, {}
    for el in root.find("resources"):
        if el.tag == "asset":
            mr = el.find("media-rep")
            assets[el.get("id")] = {"src": src_path(mr.get("src")) if mr is not None else None, "start": T(el.get("start")),
                                    "name": el.get("name"), "video": el.get("hasVideo") == "1"}
        elif el.tag == "format":
            formats[el.get("id")] = el
        elif el.tag == "media":
            media[el.get("id")] = el
    projects = list(root.iter("project"))
    if not projects:
        raise SystemExit(f"프로젝트가 없는 FCPXML: {path}")
    proj = next((p for p in projects if p.get("name") == name), None) if name else projects[0]
    if proj is None:
        raise SystemExit(f"프로젝트 '{name}' 없음 (있는 것: {', '.join(p.get('name') for p in projects)})")
    seq = proj.find("sequence")
    fmt = formats.get(seq.get("format"))
    frame = T(fmt.get("frameDuration")) if fmt is not None and fmt.get("frameDuration") else Fraction(1001, 24000)
    t0 = T(seq.get("tcStart"))
    out = {"name": proj.get("name"), "frame": frame, "duration": T(seq.get("duration")), "spine": [], "connected": [],
           "texts": [], "odd": []}

    def odd(tl, what, how):
        out["odd"].append({"tl": tl, "what": what, "how": how})

    def vol_of(el):
        av = el.find("adjust-volume")
        if av is None:
            return None
        m = re.match(r"(-?[\d.]+)\s*dB", av.get("amount", "0dB"))
        return float(m.group(1)) if m else None

    COLOR_FX_NAMES = {"색상 조절", "색상 커브", "색상 휠", "색조/채도 곡선", "색상 보드", "사용자 정의 LUT",
                      "Color Adjustments", "Color Curves", "Color Wheels", "Hue/Saturation Curves", "Color Board", "Custom LUT"}

    def color_fx(el):
        effects, vals = [], {}
        for f in el.findall("filter-video"):
            nm = f.get("name") or f.get("ref") or ""
            if nm in ("교차 디졸브", "Cross Dissolve"):
                continue
            if nm in COLOR_FX_NAMES or any(w in nm for w in ("색상", "색조", "Color", "LUT")):
                effects.append(nm)
                for p in f.findall("param"):
                    v = p.get("value")
                    if p.get("name") and v and len(v) < 60:
                        vals[p.get("name")] = v
        return {"effects": effects, "values": vals} if effects else None

    def fx(el, tl):
        for f in el.findall("filter-video") + el.findall("filter-audio"):
            nm = f.get("name") or f.get("ref") or ""
            if f.tag == "filter-video" and (nm in ("교차 디졸브", "Cross Dissolve") or nm in COLOR_FX_NAMES
                                            or any(w in nm for w in ("색상", "색조", "Color", "LUT"))):
                continue
            odd(tl, f"Final Cut 효과 '{nm}' ({el.get('name')})", "반영하지 않음(우리 색·소리 처리만)")

    def media_clip(el, tl, lane, primary, local0=None):
        """asset-clip(또는 clip 안 video/audio): 원본 구간으로."""
        a = assets.get(el.get("ref"))
        if a is None:
            odd(tl, f"알 수 없는 미디어 참조 {el.get('ref')} ({el.get('name')})", "건너뜀")
            return
        start = T(el.get("start"), None) if el.get("start") else a["start"]
        dur = T(el.get("duration"))
        rate, curve = rate_of(el)
        if curve or rate != 1:
            odd(tl, f"속도 변경 {('곡선' if curve else f'{float(rate) * 100:.0f}%')} ({el.get('name')})",
                "EDL rate로 반영(24/30p는 마지막 프레임 정지 + 천천히 줌인)" if rate and rate < 1 else "정배속으로 반영(시작 프레임만 맞춤)")
        src_in = max(media_at(el, start) - a["start"], Fraction(0))  # 타임라인 격자에 맞춘 시작이 자산 시작보다 반 프레임 앞일 수 있음(59.94p 등)
        lead = tail = Fraction(0)
        if el.get("audioStart") or el.get("audioDuration"):
            a_s = T(el.get("audioStart"), None) if el.get("audioStart") else start
            a_d = T(el.get("audioDuration"), None) if el.get("audioDuration") else dur
            lead, tail = start - a_s, (a_s + a_d) - (start + dur)
        en = el.get("srcEnable", "all")
        is_music = (a["src"] and "bgm" in a["src"].parts) or note_of(el).startswith("music=")
        kind = "music" if is_music else ("audio" if en == "audio" or not a["video"] else "video")
        rec = {"tl": tl, "dur": dur, "src": a["src"], "asset": a["name"], "in": src_in, "start": start, "name": el.get("name"),
               "note": note_of(el), "lane": lane, "vol": vol_of(el), "lead": lead, "tail": tail, "kind": kind,
               "enabled": el.get("enabled", "1") != "0", "rate": rate, "fcp_color": color_fx(el)}
        if kind != "music" and any(a.tag.startswith("adjust-") and a.find(".//keyframeAnimation") is not None for a in el):
            odd(tl, f"키프레임 애니메이션 ({el.get('name')})", "반영하지 않음")
        (out["spine"] if primary else out["connected"]).append(rec)
        fx(el, tl)

    def text_item(el, tl, lane):
        out["texts"].append({"tl": tl, "dur": T(el.get("duration")), "text": text_of(el), "lane": lane, "name": el.get("name"),
                             "tag": el.tag, "enabled": el.get("enabled", "1") != "0", "note": note_of(el),
                             "pos": (el.find("adjust-transform") if el.find("adjust-transform") is not None else {}).get("position")})

    def walk(el, tl, primary, lane=None):
        """el 하나를 타임라인 tl에 놓고, 그 안에 연결된 항목(lane)·보조 스토리라인까지."""
        tag = el.tag
        if tag in ("asset-clip",):
            media_clip(el, tl, lane, primary)
        elif tag in ("title", "caption"):
            text_item(el, tl, lane)
        elif tag == "gap":
            if primary:
                out["spine"].append({"tl": tl, "dur": T(el.get("duration")), "kind": "gap"})
        elif tag in ("clip", "sync-clip"):
            inner = [c for c in el if c.tag in ("video", "audio", "asset-clip") and c.get("lane") is None]
            vid = [c for c in inner if c.tag == "video" or (c.tag == "asset-clip" and assets.get(c.get("ref"), {}).get("video"))]
            inner = vid or inner  # 같은 원본의 영상+소리 짝이면 영상 쪽 하나로
            if tag == "sync-clip" or len(inner) != 1:
                odd(tl, f"{'동기화' if tag == 'sync-clip' else '묶인'} 클립 '{el.get('name')}'", "안의 클립을 펼쳐서 반영")
            local = T(el.get("start"))
            for c in inner:  # 안쪽 미디어를 바깥 클립 범위로 잘라 놓음
                off = T(c.get("offset"))
                base = T(c.get("start")) if c.get("start") else assets.get(c.get("ref"), {}).get("start", Fraction(0))
                c2 = copy.copy(c)
                c2.tag = "asset-clip"
                c2.set("start", f"{base + (local - off)}s")
                c2.set("duration", el.get("duration"))
                for k in ("audioStart", "audioDuration"):
                    if el.get(k):
                        c2.set(k, f"{T(el.get(k)) - local + base + (local - off)}s" if k == "audioStart" else el.get(k))
                media_clip(c2, tl, lane, primary)
            for c in el:
                if c.get("lane") is not None or c.tag == "spine":
                    anchored(c, tl, local)
            return
        elif tag == "ref-clip":
            m = media.get(el.get("ref"))
            odd(tl, f"컴파운드 클립 '{el.get('name')}'", "안의 클립을 펼쳐서 반영" if m is not None else "건너뜀(내용 없음)")
            if m is not None:
                inner = m.find(".//sequence/spine")
                if inner is not None:
                    start, end = T(el.get("start")), T(el.get("start")) + T(el.get("duration"))
                    for c in inner:
                        if c.tag in CLIPS:
                            o, d = T(c.get("offset")), T(c.get("duration"))
                            if o + d <= start or o >= end:
                                continue
                            c2 = copy.deepcopy(c)
                            cut0, cut1 = max(start - o, 0), max(o + d - end, 0)  # 컴파운드 범위 밖은 잘라냄
                            if c.tag == "asset-clip":
                                c2.set("start", f"{T(c.get('start'), None) + cut0 if c.get('start') else assets[c.get('ref')]['start'] + cut0}s")
                            c2.set("duration", f"{d - cut0 - cut1}s")
                            walk(c2, tl + (o + cut0 - start), primary, lane)
        elif tag == "mc-clip":
            odd(tl, f"멀티캠 클립 '{el.get('name')}'", "건너뜀(그 자리는 빈 화면) — 멀티캠을 풀고 다시 내보내 주세요")
            if primary:
                out["spine"].append({"tl": tl, "dur": T(el.get("duration")), "kind": "gap"})
        elif tag == "audition":
            pick = next((c for c in el if c.tag in CLIPS), None)
            odd(tl, "오디션 클립", "선택된 클립만 반영")
            if pick is not None:
                pick.set("offset", el.get("offset", "0s"))
                walk(pick, tl, primary, lane)
            return
        elif tag in ("video", "audio"):
            c2 = copy.copy(el)
            c2.tag = "asset-clip"
            media_clip(c2, tl, lane, primary)
        local0 = T(el.get("start"), None) if el.get("start") else (assets.get(el.get("ref"), {}).get("start") or Fraction(0))
        for c in el:
            if c.get("lane") is not None or c.tag == "spine":
                anchored(c, tl, local0)

    def anchored(c, ptl, plocal):
        lane = int(c.get("lane", "0"))
        ctl = ptl + (T(c.get("offset")) - plocal)
        if c.tag == "spine":  # 보조 스토리라인: 안의 클립은 맨 앞 클립 기준으로 이어짐
            kids = [k for k in c if k.tag in CLIPS or k.tag == "transition"]
            o0 = min((T(k.get("offset")) for k in kids), default=Fraction(0))
            for k in kids:
                if k.tag == "transition":
                    odd(ctl, "보조 스토리라인 전환 효과", "그냥 컷으로")
                else:
                    walk(k, ctl + (T(k.get("offset")) - o0), False, lane)
        elif c.tag in CLIPS:
            walk(c, ctl, False, lane)

    for el in seq.find("spine"):
        tl = T(el.get("offset")) - t0
        if el.tag == "transition":
            edge = tl == 0 or tl + T(el.get("duration")) >= out["duration"] - frame
            odd(tl, f"{'영상 시작·끝 페이드' if edge else '전환 효과'} '{el.get('name')}'",
                "빌드의 시작·끝 페이드로(프리셋 설정)" if edge else "그냥 컷으로(우리 vlog는 컷 전환)")
            continue
        if el.tag in CLIPS:
            walk(el, tl, True)
    out["spine"].sort(key=lambda r: r["tl"])
    return out
