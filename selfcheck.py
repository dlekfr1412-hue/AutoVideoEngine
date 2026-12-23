"""시간 계산/슬로우 제한/편집 문법/FCPXML DTD 자가검증: .venv/bin/python selfcheck.py (외장하드 없이 동작)"""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image

spec = importlib.util.spec_from_file_location("build", "3_build_output.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)
F = b.FRAME

assert b.ft(Fraction(1001, 24000)) == "1001/24000s" and b.ft(5) == "5s"
assert b.tc_to_sec("10:00:00:00", Fraction(24000, 1001)) == 36036          # 23.976 NDF
assert b.tc_to_sec("01:00:00:00", Fraction(60000, 1001)) == Fraction(18018, 5)  # 59.94 NDF
assert b.tc_to_sec("00:10:00;00", Fraction(30000, 1001)) == Fraction(17982 * 1001, 30000)  # 29.97 DF: 10분 = 17982프레임
assert b.tc_to_sec(None, 24) == 0
assert b.frames(1.0) == 24 and b.frames(Fraction(1001, 1000)) == 24
assert b.wrap("짧은 자막") == "짧은 자막"
assert b.wrap("안녕하세요 오늘은 제주도 여행 첫날입니다 바다가 정말 예쁘네요").count("\n") == 1


def clip(fps, frac, good=(), phash=""):
    return {"id": f"c{fps}", "name": f"c{fps}.mp4", "path": f"/x/c{fps}.mp4", "fps": fps, "fps_frac": frac,
            "can_slow": fps >= 50, "duration": 600, "width": 1920, "height": 1080, "timecode": None,
            "has_audio": True, "audio_channels": 2, "audio_rate": 48000, "codec": "h264", "is_log": False,
            "camera": "x", "time": "2026-05-01T10:00:00+00:00", "good": [list(g) for g in good], "phash": phash}


# ① 슬로우: 24/25/30p는 무조건 정배속, 고프레임은 타임라인 프레임과 정수 배로 맞는 속도만
c30, c2997, c24, c5994, c11988, c50 = (clip(30.0, "30/1"), clip(29.97, "30000/1001"), clip(24.0, "24/1"),
                                       clip(59.94, "60000/1001"), clip(119.88, "120000/1001"), clip(50.0, "50/1"))
for c in (c30, c2997, c24):
    assert b.slow_rate(0.4, c) == 1 and b.slow_rate(0.2, c) == 1, c["fps"]
assert b.slow_rate(0.4, c5994) == Fraction(2, 5) and b.slow_rate(0.2, c5994) == Fraction(2, 5)
assert b.slow_rate(0.2, c11988) == Fraction(1, 5) and b.slow_rate(0.4, c11988) == Fraction(2, 5)
assert b.slow_rate(0.4, c50) == Fraction(480, 1001)  # 50p: 1프레임=1프레임
wed = {"slowmo": {"rate": 0.4}, "clip_volume_db": -96}
it = b.resolve({"clips": [{"clip_id": "c30.0", "in": 1, "out": 3, "rate": 0.4}]}, wed, {"c30.0": c30})[0]
assert it["rate"] == 1 and it["dur"] == b.frames(2), it  # EDL이 0.4를 줘도 30p는 정배속
lp = b.locked_part({"clips": [{"clip_id": "c30.0", "in": 1, "out": 1.2, "rate": 0.1, "volume_db": -96}]}, b.preset("vlog"), {"c30.0": c30})[0][0]
assert lp["still"] and lp["kb"] and lp["dur"] == b.frames(2), lp  # 고정 EDL(FCP 10% 슬로우)의 30p → 마지막 프레임 정지+줌인, 길이는 FCP 그대로

# ② 편집 문법. 0~20초 대화(같은 구도 pHash), 20~40 Wide 풍경, 40~60 Close-up 디테일, 60~80 Wide 왼쪽 팬
GOOD = [(0, 20, 0.8, 1.0, "Medium", "static", "center"), (20, 40, 0.8, 0.5, "Wide", "static", "none"),
        (40, 60, 0.8, 3.0, "Close-up", "pan_right", "none"), (60, 80, 0.8, 3.0, "Wide", "pan_left", "none")]
cv = clip(30.0, "30/1", GOOD, "0" * 16 * 80 + "f" * 16 * 2320)
clips = [cv]
A = lambda t, d, **kw: b.item(cv, t, b.frames(d), vol=0, **kw)
B = lambda t, d, **kw: b.item(cv, t, b.frames(d), **kw)

# 설정 샷: 대화로 시작하는 챕터 → 그보다 '앞에서' 찍은 가장 가까운 Wide 2.5초가 앞에 들어가고 챕터 표시가 옮겨감
items = [A(65, 6, chapter="ROMA")]
items = b.add_establishing(items, clips, b.used_ranges(items))
assert len(items) == 2 and items[0]["chapter"] == "ROMA" and items[1]["chapter"] is None
assert items[0]["in"] == Fraction(125, 2) and items[0]["dur"] == b.frames(2.5) and items[0]["vol"] == b.MUTE_DB  # 62.5~65초
# 앞에서 찍은 Wide가 없으면 넣지 않음 (뒤에 찍은 장면을 앞에 붙여 시간이 거꾸로 가지 않게)
items = b.add_establishing([A(2, 6, chapter="ROMA")], clips, {})
assert len(items) == 1 and items[0]["chapter"] == "ROMA"

# 30도 법칙: 같은 구도에서 중간을 잘라 붙임 → 현장 컷어웨이(lane 2), 쓸 B-roll이 없으면 1.15배 펀치인
items = [A(1, 4), A(8, 4)]
assert b.is_jump(items[0], items[1]) and not b.is_jump(A(1, 4), A(5, 4))  # 이어진 구간은 점프컷 아님
lay = b.fix_jumps(items, clips, b.used_ranges(items))
assert len(lay) == 1 and lay[0]["lane"] == 2 and lay[0]["d"] == b.frames(b.CUT_LEN) and items[1]["punch"] is None
assert lay[0]["t"] == items[0]["dur"] - b.frames(b.CUT_LEN) // 2
items = [A(1, 4), A(8, 4)]
assert b.fix_jumps(items, clips, {"c30.0": [(0, 600)]}) == [] and items[1]["punch"] == b.PUNCH

# J/L컷: 풍경 → 대화 → 풍경. 화면 경계만 옮기고 소리는 제자리
items = [B(25, 3), A(2, 6), B(45, 3)]
b.split_edits(items, 0.8, 1.0)
j, l = b.frames(0.8), b.frames(1.0)
assert (items[1]["lead"], items[1]["tail"]) == (j, l)
assert items[0]["dur"] == b.frames(3) + j and items[1]["dur"] == b.frames(6) - j - l and items[2]["dur"] == b.frames(3) + l
assert items[1]["in"] == 2 + j * F and items[2]["in"] == 45 - l * F
assert b.audio_span(items[1], items[0]["dur"]) == (2, b.frames(3), b.frames(6))  # 소리는 원래 위치·길이 그대로
assert b.aroll_ranges(items) == [[b.frames(3) * F, b.frames(9) * F]]

# 180도 법칙: 오른쪽 팬 다음 왼쪽 팬 → 뒤 B-roll을 다음 컷과 자리 바꿈
items = [B(45, 3), B(65, 3), B(25, 3)]
b.fix_direction(items)
assert [b.tag(x, "motion") for x in items] == ["pan_right", "static", "pan_left"]

# 시간순 프리셋은 180도 충돌이 있어도 순서를 바꾸지 않고 표시만
items = [B(45, 3), B(65, 3), B(25, 3)]
b.fix_direction(items, reorder=False)
assert [b.tag(x, "motion") for x in items] == ["pan_right", "pan_left", "static"] and "방향 충돌" in items[1]["auto"]
# 빌드 전 검사: 촬영 시간 역행, 같은 구도 반복(이어 붙인 같은 클립 조각은 제외)
probs = b.order_check([B(25, 3), B(5, 3)], True)
assert len(probs) == 1 and probs[0].startswith("시간 역행"), probs
assert b.order_check([B(25, 3), B(5, 3)], False) == []
probs = b.order_check([B(25, 3), A(30, 3), B(45, 3)], True)
assert any(x.startswith("같은 구도 반복") for x in probs), probs  # 25초·45초 B-roll 같은 구도
assert b.order_check([A(1, 4), A(5, 4)], True) == []  # 이어 붙인 대화 조각
assert b.order_check([B(25, 3, preview=True), B(5, 3)], True) == []  # 미리보기 컷은 검사 예외
# 설정 컷(장소 외관): 그 장소 도착 뒤 10분 안에 찍은 것은 앞에 와도 됨, 그보다 늦으면 문제
assert b.order_check([A(1, 3), B(45, 3, establish=True), A(10, 3)], True) == []
far = {**cv, "id": "far", "time": "2026-05-01T10:20:00+00:00"}
assert "설정 컷" in b.order_check([A(1, 3), b.item(far, 5, b.frames(3), establish=True, n="x"), A(10, 3)], True)[0]
# 빌드 전 경고(멈추지 않음): 장소 전환에 음악 블록 없음(블록 모드), 이유 없는 8초+ B-roll, 미리보기와 본편 같은 순간
w = b.plan_warnings([B(1, 3, preview=True), A(0, 5), B(41, 9, chapter="NAHA"), B(45, 3), B(50, 3)], blocks=True)
assert len(w) == 3 and w[0].startswith("장소 전환") and "8초" in w[1] and "미리보기" in w[2], w
assert not b.plan_warnings([A(0, 5), B(21, 9, reason="길게: 전경", chapter="NAHA", music=True), B(41, 3), B(5, 3)], blocks=True)
assert not b.plan_warnings([A(0, 5), B(21, 3, chapter="NAHA")])  # 연속 음악 모드에서는 블록 검사 없음
# R7 날짜 전환 페이드: 날짜가 바뀌는 곳만 (새벽 4시 전은 전날)
cd2, cn = {**cv, "id": "d2", "time": "2026-05-02T10:00:00+00:00"}, {**cv, "id": "n1", "time": "2026-05-01T16:30:00+00:00"}
its = [B(25, 3), b.item(cn, 25, b.frames(3)), b.item(cd2, 25, b.frames(3))]
assert b.mark_day_fades(its) == 1 and its[1].get("dip_out") and its[2]["dip_in"] and not its[0].get("dip_out")
assert "날짜 전환" in its[2]["auto"]
# R8: 음악만 나오는 컷은 박보다 마디 첫 박 우선, 미리보기 끝은 옮기지 않음
its = [B(0, 4), B(10, 4)]
assert b.snap_music_cuts(its, [Fraction(42, 10)], [Fraction(36, 10)]) == 1 and its[0]["dur"] == b.frames(Fraction(36, 10))
its = [B(0, 4, preview=True), B(10, 4)]
assert b.snap_music_cuts(its, [Fraction(42, 10)]) == 0
# 곡 페이드: 들어올 때 앞 곡과 겹치면 크로스페이드, 현장음 뒤면 MUSIC_IN / 나갈 때 겹치면 크로스페이드, 블록 끝 BLOCK_OUT, 영상 끝 None
tr_ = [("a", 0, Fraction(24), Fraction(0)), ("b", 0, Fraction(100), Fraction(24)), ("c", 0, Fraction(100), Fraction(120))]
assert [b.track_fades(tr_, k, 220, {"in": 0.5}) for k in range(3)] == [(0.5, b.BLOCK_OUT), (b.MUSIC_IN, b.BGM_XF), (b.BGM_XF, None)]
# 음악 페이드가 대사와 겹치면 찾아냄
P_ = Path("song.wav")
assert b.fade_overlaps([(P_, 0, Fraction(10), Fraction(5))], [(Fraction(14), Fraction(16))], 60) == ["12.5~15.0초 song.wav"]
assert b.fade_overlaps([(P_, 0, Fraction(10), Fraction(5))], [(Fraction(0), Fraction(5)), (Fraction(15), Fraction(16))], 60) == []
# R9 자막 한 줄 15자 안팎
assert b.wrap("오늘 공항 가는 길이에요") .count("\n") == 0 and b.wrap("오늘은 오키나와 여행 첫날이에요").count("\n") == 1

# ③ FCPXML: 웨딩(레터박스·켄 번즈·플래시·폴라로이드 분할·시네마틱 타이포) + vlog(J/L·컷어웨이·자막 lane 6) → DTD
wedding = {"transition": {"duration": 0.5}, "fade": {"in": 1.0, "out": 2.0}, "bgm_volume_db": -3, "duck_db": None,
           "motion": "cinematic", "letterbox": 2.35, "ken_burns": 1.08, "chapter_flash": True}
items = [B(25, 4), B(45, 4, chapter="FIRENZE"), B(30, 4, split=[{"c": cv, "in": Fraction(50)}, {"c": cv, "in": Fraction(70)}])]
total = sum(x["dur"] for x in items)
with tempfile.TemporaryDirectory() as d:
    gfx = b.gfx_images(3840, 2160, wedding, Path(d) / "gfx")
    lay = b.motion_layers(wedding, items, total, 3840, 2160, gfx)
    titles = b.title_events(wedding, {"titles": {"open": "Our Wedding", "close": "Thank you"}}, items, total)
    out = Path(d) / "w.fcpxml"
    b.build_fcpxml("w", wedding, items, [], [], titles, [], lay, total, out)
    root = ET.parse(out).getroot()
    lb = root.findall(".//video[@lane='5']")
    assert len(lb) == 1 and lb[0].get("duration") == b.ft(total * F)  # 레터박스는 전체 길이
    kb = root.findall(".//spine/asset-clip/adjust-transform/param[@name='scale']/keyframeAnimation/keyframe")
    assert [k.get("value") for k in kb] == ["1 1", "1.08 1.08"]  # 정적 컷(첫 컷)만 켄 번즈
    assert len(root.findall(".//video[@lane='8']/adjust-blend/param/keyframeAnimation/keyframe")) == 3  # 챕터 플래시
    assert len(root.findall(".//asset-clip[@srcEnable='video']/adjust-crop")) == 3  # 분할 화면 패널 3장
    assert root.findall(".//video[@lane='4']")  # 폴라로이드 프레임
    cine = [t for t in root.iter("title") if t.get("lane") == "7"]
    assert len(cine) == 3 and all(t.find("adjust-blend") is not None for t in cine)  # 시작/챕터/끝 타이포 페이드
    files = [out]

    vlog = {"transition": None, "fade": None, "bgm_volume_db": -10, "duck_db": -12, "subtitles": True, "motion": "minimal"}
    items = [B(25, 3, chapter="ROMA"), A(1, 4), A(8, 4), B(45, 3)]
    b.split_edits(items, 0.8, 1.0)
    lay = b.fix_jumps(items, clips, b.used_ranges(items))
    total = sum(x["dur"] for x in items)
    titles = [(0.5, 2.0, "안녕하세요", "sub"), (3.0, 4.5, "두 번째\n자막", "sub")] + \
        [t for t in b.title_events(vlog, {}, items, total) if t[3] == "place"]
    out = Path(d) / "v.fcpxml"
    b.build_fcpxml("v", vlog, items, [], b.aroll_ranges(items), titles, [], lay, total, out)
    root = ET.parse(out).getroot()
    sp = root.findall(".//spine/asset-clip")
    assert sp[1].get("audioStart") and sp[2].get("audioDuration")  # J컷(2번째 컷 앞), L컷(3번째 컷 뒤)
    assert root.findall(".//asset-clip[@lane='2'][@srcEnable='video']")  # 점프컷 컷어웨이
    assert not root.findall(".//timeMap")
    assert all(cr.get("scaleEnabled") == "0" for cr in root.findall(".//conform-rate"))
    subs = [t for t in root.iter("title") if t.get("lane") == "6"]
    assert [t.find("text/text-style").text for t in subs] == ["안녕하세요", "두 번째\n자막"]
    place = [t for t in root.iter("title") if t.get("lane") == "7"]
    assert len(place) == 1 and place[0].find("adjust-transform/param[@name='position']") is not None  # 좌하단 슬라이드
    assert root.find(".//spine/asset-clip/adjust-volume/param/fadeIn") is not None  # 현장음 마이크로 페이드
    srt = Path(d) / "t.srt"
    assert b.write_srt(titles, srt) == 2
    assert srt.read_text() == "1\n00:00:00,500 --> 00:00:02,000\n안녕하세요\n\n2\n00:00:03,000 --> 00:00:04,500\n두 번째\n자막\n\n"
    files.append(out)

    # 모든 시간 값이 타임라인 프레임 경계에: fps가 다른 클립(59.94p·25p)이 섞이고, 그 안에 자막·J/L컷·음악이 연결된 경우
    # (2026-10-28 FCP 오류: 59.94p MVI_3520 안의 자막 offset="43794751/7500s"가 편집 프레임 경계에 있지 않음)
    def off_grid(root):
        bad = []
        for el in root.find(".//sequence").iter():
            if el.tag == "timept":  # 속도 곡선(원본 시간 대응)은 편집 위치가 아님
                continue
            for k in ("offset", "start", "duration", "audioStart", "audioDuration", "time"):
                v = el.get(k)
                if v and (Fraction(v[:-1]) / F).denominator != 1:
                    bad.append(f"{el.tag}@{k}={v}")
        return bad
    c25 = {**clip(25.0, "25/1"), "timecode": "00:00:10:07"}
    c59 = {**clip(59.94, "60000/1001"), "timecode": "01:02:03:41", "duration": 34}
    mix = [b.item(c59, Fraction(17, 3), b.frames(3), vol=0), b.item(c25, Fraction(41, 25), b.frames(2.3)),
           b.item(c59, Fraction(23, 7), b.frames(4), vol=0)]
    b.split_edits(mix, 0.8, 1.0)
    total = sum(x["dur"] for x in mix)
    titles = [(0.37, 1.91, "59.94p 안 자막", "sub"), (3.33, 4.1, "25p 안", "sub"), (5.71, 8.2, "끝", "sub"),
              (3.1, 5.0, "장소", "place")]
    tr = [(Path("song.wav"), Fraction(31, 7), Fraction(9), Fraction(0)), (Path("song.wav"), Fraction(5), Fraction(4), Fraction(13, 3))]
    probe_ = b.ffprobe
    b.ffprobe = lambda p_: {"streams": [{"codec_type": "audio", "sample_rate": "48000", "channels": 2}],
                            "format": {"duration": "200.0"}}  # 가짜 곡(파일 없음)
    out = Path(d) / "mix.fcpxml"
    b.build_fcpxml("mix", {**vlog, "fade": {"in": 0.5, "out": 1.0}}, mix, tr, b.aroll_ranges(mix), titles, [],
                   [{"kind": "clip", "lane": 2, "t": b.frames(1.1), "d": b.frames(1.3), "c": c25, "in": Fraction(7, 3),
                     "name": "cutaway"}], total, out)
    b.ffprobe = probe_
    assert not off_grid(ET.parse(out).getroot()), off_grid(ET.parse(out).getroot())[:5]
    assert all(not off_grid(ET.parse(f).getroot()) for f in files)
    files.append(out)

    # Final Cut 왕복: 내보내기(컷 노트·자막·음악 lane) → FCP에서 3가지 편집(컷 늘리기·자막 고침·음악 이동) → fcp_import가 정확히 3개를 읽음
    sys.path.insert(0, "tools")
    import fcpxml_io
    import fcp_import as fi
    song = Path(d) / "song.wav"
    song.write_bytes(b"")
    rt = [B(25, 3, music=True), A(1, 4), A(8, 3), B(45, 3, music=True)]
    for k, x in enumerate(rt, 1):
        x["n"], x["vol_set"] = str(k), False  # EDL에서 volume_db를 안 준 컷(대화 음량 자동)
    tot = sum(x["dur"] for x in rt)
    rtr = [(song, Fraction(2), Fraction(5), Fraction(0))]
    s3 = float((rt[0]["dur"] + rt[1]["dur"]) * F)  # 컷 #3 시작에 딱 붙은 자막(경계 반올림)
    rti = [(3.2, 5.0, "은지가 웃어요", "sub"), (5.5, 6.9, "은지가 또 웃어요", "sub"), (s3, s3 + 2.3, "바다 좋다", "sub")]
    probe_ = b.ffprobe
    b.ffprobe = lambda p_: {"streams": [{"codec_type": "audio", "sample_rate": "48000", "channels": 2}],
                            "format": {"duration": "200.0"}}
    rt_x = Path(d) / "rt.fcpxml"
    b.build_fcpxml("vlog", vlog, rt, rtr, [], rti, [], [], tot, rt_x, project_name="본편", event_clips=[cv])
    b.ffprobe = probe_
    b.fcp_snapshot(Path(d) / "본편.export.json", "본편", "vlog", "edl.json", rt, rtr, [], rti)
    r_ = ET.parse(rt_x).getroot()
    sp = [k for k in r_.find(".//spine") if k.tag == "asset-clip"]
    assert [k.find("note").text for k in sp] == [f"cut={k} clip=c30.0" for k in (1, 2, 3, 4)]
    tgt = sp[1]
    grow = 12 * F  # #2 컷 끝 +12프레임(리플)
    tgt.set("duration", b.ft(fcpxml_io.T(tgt.get("duration")) + grow))
    for k in sp[2:]:
        k.set("offset", b.ft(fcpxml_io.T(k.get("offset")) + grow))
    for ts in r_.iter("text-style"):
        if ts.text == "은지가 또 웃어요":
            ts.text = "은주가 또 웃어요"
        elif ts.text == "은지가 웃어요":
            ts.text = "은주가 웃어요"
    mu = next(a for a in r_.iter("asset-clip") if a.get("lane") == "-1")
    mu.set("offset", b.ft(fcpxml_io.T(mu.get("offset")) + 6 * F))
    for t_ in r_.iter("title"):
        t_.set("lane", "1")  # FCP는 가져올 때 레인 번호를 당겨 붙임
    mr = next(m for m in r_.iter("media-rep") if m.get("src", "").endswith("song.wav"))
    mr.set("src", "file:///x/test.fcpbundle/Original%20Media/song.wav")  # 보관함에 복사해 가져온 경우
    fcpxml_io.write(r_, Path(d) / "rt_edit.fcpxml")
    fx = fcpxml_io.read(Path(d) / "rt_edit.fcpxml")
    assert len(fx["spine"]) == 4 and fx["spine"][1]["dur"] == rt[1]["dur"] * F + grow and len(fx["texts"]) == 3
    assert [r["kind"] for r in fx["connected"]] == ["music"] and fx["spine"][2]["tl"] == (rt[0]["dur"] + rt[1]["dur"]) * F + grow
    fi.fcp_dir = lambda: Path(d)
    fi.b.beats_for = lambda p_: [i * 0.5 for i in range(400)]
    part, S_ = fi.import_project(Path(d) / "rt_edit.fcpxml", "본편", [cv], {"c30.0": cv})
    assert [c[:2] for c in S_["cuts"]] == [("2", "+0.50초")], S_["cuts"]
    assert [x[0] for x in S_["subs"]] == ["문구 수정", "문구 수정"], S_["subs"]  # 뒤로 밀린 자막은 변경 아님
    assert len(S_["music"]) == 1 and "위치 +0.25초" in S_["music"][0][1], S_["music"]
    assert ("은지", "은주") in S_["fixes"] and S_["fixes"].count(("은지", "은주")) == 2  # 반복 오타 → 사전 후보
    assert part["locked"] and [c["n"] for c in part["clips"]] == ["1", "2", "3", "4"] and part["clips"][1]["volume_db"] is None
    assert not S_["odd"] and part["music_tracks"][0]["at"] == round(float(6 * F), 6)
    assert part["music_tracks"][0]["song"] == json.loads((Path(d) / "본편.export.json").read_text())["music_tracks"][0]["song"]
    assert fi.lis([0, 2, 1, 3]) in ({0, 1, 3}, {0, 2, 3}) and fi.word_fixes("은지가 웃어", "은주가 웃어") == [("은지", "은주")]
    # 묶음 파일: 프로젝트 둘(오프닝·본편) + 이벤트 클립 하나로, id 중복 없음(DTD가 검사)
    bundle = Path(d) / "bundle.fcpxml"
    fcpxml_io.merge_project(bundle, rt_x)
    b.ffprobe = lambda p_: {"streams": [{"codec_type": "audio", "sample_rate": "48000", "channels": 2}],
                            "format": {"duration": "200.0"}}
    op_x = Path(d) / "op.fcpxml"
    b.build_fcpxml("vlog", vlog, rt[:2], rtr, [], rti[:1], [], [], rt[0]["dur"] + rt[1]["dur"], op_x, project_name="오프닝",
                   event_clips=[cv])
    b.ffprobe = probe_
    fcpxml_io.merge_project(bundle, op_x)
    fcpxml_io.merge_project(bundle, rt_x)  # 같은 이름은 바꿈
    br = ET.parse(bundle).getroot()
    assert sorted(p_.get("name") for p_ in br.iter("project")) == ["본편", "오프닝"] and len(br.find("event").findall("asset-clip")) == 1
    files.append(bundle)
    # 오프닝 + 본편 이음새: 오프닝 음악은 영상 끝에서(소절 끝이면 짧은 페이드), 0.25+0.25초 어두워졌다 본편, 본편 자막·음악은 뒤로
    beats_ = b.beats_for
    b.beats_for = lambda p_: [i * 0.5 for i in range(200)]  # 마디 = 2초
    op = ([B(25, 3), B(45, 3)], [(song, Fraction(2), Fraction(20), Fraction(0))], [], [(4.0, 6.0, "OKINAWA", "center")])
    mn = ([A(1, 4)], [(song, Fraction(30), Fraction(3), Fraction(1))], [], [(0.5, 1.5, "자막", "sub")])
    its, trs, _, tis, S, notes = b.join_opening(op, mn)
    assert S == b.frames(3) * 2 * F and its[1]["dip_out"] == its[2]["dip_in"] == b.SEAM_DIP and its[2]["seam_in"]
    assert trs[0][2] == S and trs[1][3] == 1 + S and tis[1][0] == 0.5 + float(S) and "소절 끝" in notes[0]
    assert b.TRACK_FADE_OUT[(str(song), Fraction(0))] == b.SEAM_BAR_FADE and b.track_fades(trs, 0, 60)[1] == b.SEAM_BAR_FADE
    # 소절 중간에서 자름 → 긴 페이드 + 알림
    *_, notes = b.join_opening(([B(25, 3), b.item(cv, 45, b.frames(3) - 5)], [(song, Fraction(2), Fraction(20), Fraction(0))], [],
                                [(4.0, 5.0, "OKINAWA", "center")]), ([A(1, 4)], [], [], []))
    assert "소절 중간" in notes[0] and b.TRACK_FADE_OUT[(str(song), Fraction(0))] == b.SEAM_MIDBAR_FADE
    b.beats_for = beats_
    b.TRACK_FADE_OUT.clear()
    r = subprocess.run(["xmllint", "--noout", "--dtdvalid", "dtd/fcpxml-1.11.dtd", *map(str, files)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr

# 빌드 폴더: output/{프리셋}/{버전}_{MMDD}_{NN}, 같은 날 다시 빌드하면 순번 증가
with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    names = [str(b.build_dir(root, p, day=b.datetime(2026, 10, 26)).relative_to(root))
             for p in ("vlog", "pre_wedding", "vlog", "vlog", "pre_wedding")]
    assert names == ["vlog/v3_1026_01", "pre_wedding/v3_1026_01", "vlog/v3_1026_02", "vlog/v3_1026_03",
                     "pre_wedding/v3_1026_02"], names
    assert b.build_dir(root, "vlog", day=b.datetime(2026, 10, 27)).name == "v3_1027_01"

# 읽을 파일: media/ 복사본 → 없으면 외장하드 원본 → 둘 다 없으면 멈춤. FCPXML은 원본 경로
from common import STALL_SEC, Stalled, duration, ffmpeg, ffmpeg_stream, media
with tempfile.TemporaryDirectory() as d:
    orig, local = Path(d) / "drive.mp4", Path(d) / "copy.mp4"
    c = {"name": "x.mp4", "path": str(orig), "local": str(local)}
    try:
        media(c)
        raise AssertionError("둘 다 없는데 통과")
    except SystemExit as e:
        assert "외장하드를 연결" in str(e)
    orig.write_bytes(b"o")
    assert media(c) == str(orig)
    local.write_bytes(b"l")
    assert media(c) == str(local)
    assert media({"name": "old", "path": str(orig)}) == str(orig)  # local 없는 예전 manifest

# 가져오기: 해시 검증 복사, 다시 실행하면 건너뜀, 복사 후 40GB 미만이면 멈춤 (원본은 그대로)
spec = importlib.util.spec_from_file_location("imp", "0_import_media.py")
imp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(imp)
with tempfile.TemporaryDirectory() as d:
    src, dst = Path(d) / "src" / "trip", Path(d) / "media"
    (src / "sub").mkdir(parents=True)
    (src / "a.mp4").write_bytes(b"x" * 3_000_000)
    (src / "sub" / "b.MOV").write_bytes(bytes(range(256)) * 4000)
    (src / "note.txt").write_text("영상 아님")
    before = {p: p.read_bytes() for p in src.rglob("*") if p.is_file()}
    out = imp.import_media(src, dst, free=100 * 1024 ** 3)
    assert out == dst / "trip" and (out / "a.mp4").read_bytes() == before[src / "a.mp4"]
    assert (out / "sub" / "b.MOV").exists() and not (out / "note.txt").exists()
    mtime = (out / "a.mp4").stat().st_mtime
    imp.import_media(src, dst, free=100 * 1024 ** 3)  # 두 번째: 건너뜀
    assert (out / "a.mp4").stat().st_mtime == mtime
    (src / "c.mp4").write_bytes(b"y" * 1000)
    try:
        imp.import_media(src, dst, free=imp.MIN_FREE + 500)  # 1000바이트 복사하면 40GB 미만
        raise AssertionError("용량 부족인데 복사함")
    except SystemExit as e:
        assert "직접 읽을까요" in str(e)
    assert not (out / "c.mp4").exists()
    assert all(p.read_bytes() == data for p, data in before.items())  # 원본 무변경

# highlight: 기본 upbeat(cinematic은 EDL "style"로 지정할 때만), 곡 하나 길이(fit_to_bgm 기본)
hl = b.preset("highlight")
cine, up = b.apply_style(hl, {"style": "cinematic"}), b.apply_style(hl, {})
assert cine["style"] == "cinematic" and cine["letterbox"] == 2.35 and cine["ken_burns"] and cine["slowmo"]
assert cine["motion"] == "cinematic" and cine["chapter_flash"] and cine["peak_volume_db"] > -60
assert up["style"] == "upbeat" and up["beat_sync"] and up["motion"] == "minimal" and not up.get("letterbox")
assert up["cut_len"][1] <= 2.0 and up["fit_to_bgm"] and cine["fit_to_bgm"]
assert not b.apply_style(hl, {"fit_to_bgm": False})["fit_to_bgm"]
it = b.resolve({"clips": [{"clip_id": "c30.0", "in": 1, "out": 3, "peak": True}]}, cine, {"c30.0": c30})[0]
assert it["vol"] == cine["peak_volume_db"] and it["vol_set"]  # 웃음·환호 컷: 현장음 살짝
assert b.resolve({"clips": [{"clip_id": "c30.0", "in": 1, "out": 3}]}, cine, {"c30.0": c30})[0]["vol"] == -96

# 색: Log 판정은 파일 단위, 카메라에 맞는 공식 LUT 자동 선택 (맞는 LUT가 없으면 적용 안 함)
import color
color.WS = Path(tempfile.mkdtemp())  # 실제 프로젝트의 카메라설정.txt·color_match.json을 읽거나 쓰지 않게
color.MATCH_FILE = color.WS / "color_match.json"
luts = [Path("luts/CinemaGamut_CanonLog3-to-BT709_WideDR_33_FF_Ver.2.0.cube"),
        Path("luts/DJI OSMO Action 5 Pro D-Log M to Rec.709 V1.cube")]
cam = lambda camera, model, log: {"camera": camera, "model": model, "is_log": log}
assert color.log_lut(cam("Canon", "Canon EOS R8", True), luts) == luts[0]
assert color.log_lut(cam("Canon", "Canon EOS R8", False), luts) is None  # 같은 카메라라도 일반 색 파일은 그대로
assert color.log_lut(cam("DJI", "OsmoAction5Pro", True), luts) == luts[1]
assert color.log_lut(cam("DJI", "Osmo Pocket 3", True), luts) is None  # 액션5 LUT를 포켓3에 쓰지 않음
assert color.camera_kind(cam("DJI", "Osmo Pocket 3", False)) == "pocket"
assert color.look_filter("warm_film", 0) is None and "blend" in color.look_filter("warm_film", 0.4, "x")
assert color.chain(cam("Canon", "R8", True), "teal_orange", 1.0)[0].startswith("lut3d=")

# 자막: 사전 교정, 환청 제거, 고친 SRT → 대본 단위 수정(Whisper 재실행 없음)
import subs
with tempfile.TemporaryDirectory() as d:
    g = Path(d) / "glossary.txt"
    g.write_text("콜로세움 = 골로세움\n부라노\n!고춧가루\n# 주석\n")
    terms, wrong, halluc = subs.load_glossary(g)
    assert terms == ["콜로세움", "부라노"] and wrong == {"골로세움": "콜로세움"} and "고춧가루" in halluc
    assert subs.correct("골로세움 앞에서", terms, wrong)[0] == "콜로세움 앞에서"
    assert subs.correct("부라누에서 사진", terms, wrong)[0] == "부라노에서 사진"
    # '?' 오인식: 이름 조사가 붙을 때만 바꾸고, 다른 뜻일 수 있으면 그대로 두고 확인 필요
    g.write_text("은주 = 연주?, 은지?\n")
    terms, wrong, _ = subs.load_glossary(g)
    assert wrong == {"?연주": "은주", "?은지": "은주"}
    assert subs.correct("연주야 파인애플 봤어?", terms, wrong)[:2] == ("은주야 파인애플 봤어?", [("연주야", "은주야")])
    assert subs.correct("아기 공룡! 연주 닮은 공룡", terms, wrong)[0] == "아기 공룡! 은주 닮은 공룡"
    t_, ch_, ck_ = subs.correct("피아노 연주회 가자", terms, wrong)
    assert t_ == "피아노 연주회 가자" and not ch_ and "은주일 수 있음" in ck_[0]
    # '-냐리' 뒤붙이: 바꾸지 않음, 등록 안 된 낱말과 '?' 낱말은 확인 필요
    g.write_text("-냐리\n아빠냐리 = 반야리\n은주냐리\n?흰야리\n?은주냐니까\n")
    terms, wrong, _ = subs.load_glossary(g)
    t_, ch_, ck_ = subs.correct("반야리 아빠냐리야 한파냐리 흰야리! 은주냐니까 은주냐리", terms, wrong)
    assert t_ == "아빠냐리 아빠냐리야 한파냐리 흰야리! 은주냐니까 은주냐리", t_
    assert len(ck_) == 3 and all(any(x in c for c in ck_) for x in ("한파냐리", "흰야리", "은주냐니까")), ck_
    assert subs.whisper_prompt(g) == "아빠냐리, 은주냐리"
    g.write_text("은주 = 연주?, 연수?, 연준?, 윤준?\n아빠냐리 = 빠냐리\n")
    terms, wrong, _ = subs.load_glossary(g)
    assert subs.correct("연수야 연준의 가족", terms, wrong)[0] == "은주야 은주의 가족"
    t_, _, ck_ = subs.correct("빠냐리는 일본어를 잘해 아빠냐리가 운전 윤준혈이", terms, wrong)
    assert t_ == "아빠냐리는 일본어를 잘해 아빠냐리가 운전 윤준혈이" and "윤준혈이" in ck_[0], (t_, ck_)  # '아아빠냐리' 안 됨
    assert subs.repeated_noise("1,1,1,1,1,1,1,1") and not subs.repeated_noise("안녕 은주야 비행기 탄다 신나")
    assert subs.is_hallucination("감사합니다.", halluc) and subs.is_hallucination("아멘 아멘", halluc)
    assert subs.is_hallucination("고춧가루", halluc) and not subs.is_hallucination("정말 감사합니다 여러분", halluc)
    srt, fx = Path(d) / "v.srt", Path(d) / "fix.json"
    srt.with_suffix(".map.json").write_text(json.dumps([
        {"start": 0.5, "end": 2.0, "text": "골로세움", "clip_id": "c1", "seg": "10.00"},
        {"start": 3.0, "end": 4.5, "text": "지울 자막", "clip_id": "c1", "seg": "12.50"}]))
    srt.write_text("1\n00:00:00,500 --> 00:00:02,000\n콜로세움 도착\n\n")
    subs.FIXES = fx
    assert subs.import_srt_edits(srt) == 2
    assert json.loads(fx.read_text()) == {"c1": {"10.00": "콜로세움 도착", "12.50": ""}}

# 바람 줄이기: auto는 현장음 구간 바람 비율 30% 이상(context의 '중간·심함') 컷만, on은 바람 있는 컷 모두, off는 없음
with tempfile.TemporaryDirectory() as d:
    saved_ws, b.WS = b.WS, Path(d)
    (b.WS / "wind").mkdir()
    (b.WS / "wind" / f"{cv['id']}.json").write_text(json.dumps([0.9] * 10 + [0.0] * 100 + [0.9] + [0.0] * 600))
    its = [A(0, 4), A(8, 4), A(109, 9.4), A(200, 4), B(0, 4)]  # 바람 100% / 50% / 10% / 없음 / B-roll(현장음 없음)
    b.mark_wind(its, "auto", [])
    assert [it["wind"] for it in its] == [1.0, 0.5, 0.0, 0.0, 0.0], [it["wind"] for it in its]
    b.mark_wind(its, "on", [])
    assert [bool(it["wind"]) for it in its] == [True, True, True, False, False]
    b.mark_wind(its, "off", [])
    assert not any(it["wind"] for it in its) and b.wind_af(its[0]) == ""
    b.WS = saved_ws

# 곡 흐름: 곡이 바뀌는 지점은 대사(현장음) 한가운데가 아니게 가까운 조용한 곳으로, 덕킹은 가까운 대사 사이에서 다시 안 올라옴
speech = [(Fraction(10), Fraction(20)), (Fraction(30), Fraction(40))]
assert b.quiet_time(Fraction(15), speech, Fraction(0), Fraction(60), b.BGM_XF) == Fraction(22)  # 20초 대사 끝 + 2초
assert b.quiet_time(Fraction(25), speech, Fraction(0), Fraction(60), b.BGM_XF) == Fraction(25)  # 이미 조용함
assert b.quiet_time(Fraction(15), [(Fraction(0), Fraction(60))], Fraction(0), Fraction(60), b.BGM_XF) is None
its = [A(0, 5), A(10, 5), B(20, 6), A(40, 5)]  # 대사 5초 · 대사 5초(사이 0) · 풍경 6초 · 대사
rng = b.aroll_ranges(its)
assert len(rng) == 2, rng  # 6초 풍경 사이는 다시 올라옴(1.5+2+1 < 6), 붙은 대사끼리는 한 구간
assert b.DUCK_IN == Fraction(3, 2) and b.DUCK_OUT == 2 and b.BGM_XF >= 3 and b.BGM_END_FADE >= 3
# 음악만 나오는 구간(앞뒤 모두 현장음 없음)의 컷 지점만 박에 맞춤
its = [B(0, 4), B(10, 4), A(20, 4), B(30, 4)]
before = [it["dur"] for it in its]
n = b.snap_music_cuts(its, [Fraction(43, 10), Fraction(8), Fraction(12)])
assert n == 1 and its[0]["dur"] == b.frames(Fraction(43, 10)) and [it["dur"] for it in its[1:]] == before[1:], [it["dur"] for it in its]

# 최종본 마스터 해상도: 기본은 주 카메라 해상도, --master-height는 낮추기만
it4k = [{"c": {"width": 3840, "height": 2160}, "dur": 10}]
assert (b.profile("master", {}, it4k)["W"], b.profile("master", {}, it4k)["H"]) == (3840, 2160)
assert (b.profile("master", {}, it4k, 1080)["W"], b.profile("master", {}, it4k, 1080)["H"]) == (1920, 1080)
assert b.profile("master", {}, it4k, 4320)["H"] == 2160

# 출력 fps: 주 카메라(정배속 분량 최다)의 계열. 슬로우 스냅은 출력 fps 기준. 안 맞는 컷은 보고
assert b.base_fps(50) == 25 and b.base_fps(Fraction(60000, 1001)) == Fraction(30000, 1001) and b.base_fps(24) == 24
assert b.base_fps(Fraction(24000, 1001)) == Fraction(24000, 1001) and b.base_fps(Fraction(120000, 1001)) == Fraction(30000, 1001)
assert b.base_fps(240) == 30 and b.base_fps(100) == 25
c24 = clip(24.0, "24/1")
cams = {"c50.0": {**c50, "camera": "unknown"}, "c24.0": {**c24, "camera": "Canon", "model": "R8"},
        "c5994": {**c5994, "camera": "DJI", "model": "Action"}}
cams["c5994"]["id"] = "c5994"
edl = {"clips": [{"clip_id": "c50.0", "in": 0, "out": 100}, {"clip_id": "c24.0", "in": 0, "out": 60},
                 {"clip_id": "c5994", "in": 0, "out": 50, "rate": 1}]}
assert b.main_camera_fps(edl, {"slowmo": None}, cams)[1:] == (50, 25)  # 신혼여행: 50p → 25p
assert b.main_camera_fps(edl, {"slowmo": {"rate": 0.4}}, cams)[1:] == (24, 24)  # 50p가 다 슬로우면 정배속 분량 최다는 캐논 24p
b.set_output_fps(25)
assert b.out_fps() == "25/1" and b.frames(1.0) == 25
assert b.slow_rate(0.4, c50) == Fraction(1, 2)  # 50p → 25p: 1:1
assert b.slow_rate(0.4, c5994) == Fraction(1001, 2400)  # 59.94p → 25p: 정수 배는 1배뿐
assert b.slow_rate(0.2, c11988) == Fraction(1001, 4800) and b.slow_rate(0.4, c11988) == Fraction(1001, 2400)
assert b.slow_rate(0.4, c30) == 1
rep = dict(b.fps_report([b.item(c50, 0, 25, n="1"), b.item(c24, 0, 25, n="2"),
                         b.item(clip(23.976, "24000/1001"), 0, 25, n="3")]))
assert len(rep) == 2 and all("1" not in ns for ns in rep.values())  # 50p는 정확히 2:1이라 보고 없음
assert any("24fps → 출력 25fps: 초당 원본 1.0프레임 중복" in w for w in rep), rep
b.set_output_fps(24)
rep = dict(b.fps_report([b.item(clip(23.976, "24000/1001"), 0, 24, n="7")]))
assert any("약 42초마다 원본 1프레임 중복" in w and ns == ["7"] for w, ns in rep.items()), rep  # 23.976 ↔ 24
b.set_output_fps(Fraction(24000, 1001))  # 이후 테스트는 기본값으로

# 환청: 음악·무음 구간이거나 Whisper 무음 확률이 높을 때만 버리고, 아니면 남기고 '확인 필요'
with tempfile.TemporaryDirectory() as d:
    say = Path(d) / "say.aiff"
    subprocess.run(["say", "-v", "Yuna", "-o", str(say), "오늘 결혼식에 와 주셔서 정말 감사합니다 두 사람을 축복해 주세요"], check=True)
    assert duration(say) >= 1, "say 음성이 비어 있음 — Yuna 음성 설치 확인"
    pcm = lambda *a: np.frombuffer(ffmpeg(["-v", "error", *a, "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                                          binary=True).stdout, np.float32)
    assert b.classify_audio(pcm("-i", str(say))) is None  # 말소리
    assert b.classify_audio(pcm("-f", "lavfi", "-i", "aevalsrc=0.2*sin(2*PI*220*t)+0.15*sin(2*PI*277*t)"
                                "+0.1*sin(2*PI*330*t):d=4")) == "music"
    assert b.classify_audio(pcm("-f", "lavfi", "-i", "anullsrc=d=3")) == "silence"
    tr = Path(d) / "transcripts"
    tr.mkdir()
    (tr / "w.json").write_text(json.dumps([
        {"start": 1, "end": 2, "text": "감사합니다.", "no_speech_prob": 0.05},   # 축사 끝 인사 (말소리)
        {"start": 5, "end": 6, "text": "감사합니다.", "no_speech_prob": 0.05},   # 음악 구간
        {"start": 9, "end": 10, "text": "아멘", "no_speech_prob": 0.8},         # 무음 확률 높음
        {"start": 12, "end": 13, "text": "두 분 축하해요"}], ensure_ascii=False))
    subs.WS = Path(d)
    gone, log = [], []
    kept = subs.segments("w", glossary=Path(d) / "none.txt", fixes={}, log=log, dropped=gone,
                         music=lambda s: "music" if s["start"] == 5 else None)
    assert [s["start"] for s in kept] == [1, 12] and "check" not in kept[1]  # 평범한 문장은 표시 없음
    assert kept[0]["check"].startswith("환청으로 자주 나오는 문구지만")
    assert [(s["start"], s["why"]) for s in gone] == [(5, "음악 구간"), (9, "Whisper 무음 확률 0.80")]
    subs.WS = b.WS

# ffmpeg는 common.ffmpeg()/ffmpeg_stream()으로만 (-nostdin + 멈춤 감시가 빠지지 않게)
import re
for f in [*Path(".").glob("*.py"), *Path("tools").glob("*.py")]:
    if f.name == "common.py":
        continue
    src = f.read_text()
    bad = re.findall(r"\[\s*[\"']ffmpeg[\"']|(?:Popen|subprocess\.run)\(\s*\[?\s*[\"']ffmpeg[\"']", src)
    assert not bad, f"{f}: ffmpeg를 직접 부름 → common.ffmpeg()로"

# 분석 캐시: 판정 결과뿐 아니라 원시 지표(얼굴 면적·선명도·모션 벡터 등)도 열 이름과 함께 남아야 함
spec = importlib.util.spec_from_file_location("scan", "1_scan_and_filter.py")
scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scan)
with tempfile.TemporaryDirectory() as d:
    v = Path(d) / "t.mp4"
    ffmpeg(["-v", "error", "-f", "lavfi", "-i", "testsrc2=d=3:s=640x360:r=24", "-pix_fmt", "yuv420p", str(v)])
    m, hashes = scan.analyze(v, "h264", Path(d) / "th", 3)
    scan.save_metrics(Path(d) / "t.npz", m, "k1")
    z = np.load(Path(d) / "t.npz")
    assert tuple(z["cols"]) == scan.COLS and z["metrics"].shape == (len(m), len(scan.COLS)) and len(m) >= 10, z["metrics"].shape
    assert int(z["fps"]) == scan.SAMPLE_FPS and str(z["key"]) == "k1" and len(hashes) == 16 * len(m)
    assert np.allclose(z["metrics"][:, scan.COLS.index("bright")], m[:, 1], atol=1e-3)

# Log 판정: Log수정.txt > 메타데이터(캐논 CNLG) > 화면 분석(검정이 그 Log 방식 위치에 뜸 + 하이라이트 눌림) > 애매
import struct
import color
def box(t, body):
    return struct.pack(">I4s", 8 + len(body), t) + body
with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    for name, on, ver in (("log.MP4", 1, 3), ("std.MP4", 0, 0)):
        cnop = box(b"CNOP", box(b"CNLG", struct.pack(">II", on, ver)) + box(b"CNLC", bytes(8)))
        (d / name).write_bytes(box(b"ftyp", b"isom") + box(b"moov", box(b"uuid", bytes(16) + box(b"CNCV", b"x") + cnop))
                               + box(b"mdat", bytes(100)))
    (d / "none.MP4").write_bytes(box(b"ftyp", b"isom") + box(b"moov", b""))
    assert scan.canon_log(d / "log.MP4") == (True, "캐논 메타데이터 CNLG: C-Log3")
    assert scan.canon_log(d / "std.MP4") == (False, "캐논 메타데이터 CNLG: Log 꺼짐")
    assert scan.canon_log(d / "none.MP4") is None and scan.canon_log(d / "없음.MP4") is None
    assert scan.log_meta(d / "x", "tag=canon log 3", "DJI") == {"log_meta": True, "log_meta_info": "메타데이터 표기 'canon log'"}
    def thumbs(name, lo, hi):  # 위 절반 lo, 아래 절반 hi 밝기
        t = d / name
        t.mkdir()
        img = np.full((40, 40), lo, np.uint8)
        img[20:] = hi
        cv2.imwrite(str(t / "00000000.jpg"), img)
        return t
    import cv2
    tl, tn, ta, tc_ = thumbs("tl", 40, 180), thumbs("tn", 5, 250), thumbs("ta", 28, 200), thumbs("tc", 45, 252)
    assert scan.screen_log(tl)[0] is True and scan.screen_log(tn)[0] is False  # C-Log3 검정 위치 34 기준
    assert scan.screen_log(ta)[:3:2] == (None, True) and scan.screen_log(tc_)[:3:2] == (None, True)  # 애매, 일반 쪽
    # D-Log M(검정 위치 20): 검정 18·하이라이트 240이면 Log, C-Log3 기준(34)이면 일반 — 카메라마다 기준이 달라야 함
    td, tw = thumbs("td", 18, 240), thumbs("tw", 13, 254)
    assert scan.screen_log(td, 20)[0] is True and scan.screen_log(td, 34)[0] is False
    assert scan.screen_log(tw, 20)[:3:2] == (None, True)  # 물속처럼 뿌연 일반 클립 → 애매(일반 쪽)
    assert color.lut_levels(str(color.LUT_DIR / "DJI OSMO Action 5 Pro D-Log M to Rec.709 V1.cube")) == 20
    # 캐논 C-Log3 LUT는 파일의 색 영역(colr 원색)에 맞는 것만: bt709 → BT709_…, 그 밖 → CinemaGamut_…
    lut_names = [Path("CinemaGamut_CanonLog3-to-BT709_WideDR_33_FF_Ver.2.0.cube"), Path("BT709_CanonLog3-to-BT709_WideDR_33.cube")]
    canon = {"camera": "Canon", "model": "Canon EOS R8", "is_log": True}
    assert color.log_lut({**canon, "color_primaries": "bt709"}, lut_names) == lut_names[1]
    assert color.log_lut({**canon, "color_primaries": "unknown"}, lut_names) == lut_names[0]
    assert color.log_lut({**canon, "color_primaries": "bt709"}, lut_names[:1]) is None
    # 프로젝트 카메라설정.txt: '<카메라> 색공간'이 파일 색 태그보다 우선, '색 기준'으로 맞출 카메라 (없으면 미러리스)
    saved_ws = color.WS
    color.WS = d
    assert color.reference() == "canon" and color.settings() == {}
    (d / color.SETTINGS_NAME).write_text("# 주석\nR8 색공간 = BT.709\n색 기준 = 액션5\n이상한 줄\n")
    assert color.settings() == {"R8 색공간": "BT.709", "색 기준": "액션5"} and color.reference() == "action"
    assert color.log_lut({**canon, "color_primaries": "unknown"}, lut_names) == lut_names[1]  # 태그보다 설정 우선
    assert color.log_lut({"camera": "Canon", "model": "Canon EOS R5", "is_log": True, "color_primaries": "unknown"},
                         lut_names) == lut_names[0]  # 다른 캐논 카메라는 설정 대상 아님
    assert color.kind_of("포켓3") == "pocket" and color.kind_of("미러리스") == "canon" and color.kind_of("뭔가") is None
    color.WS = saved_ws
    fx_path = d / "Log수정.txt"
    fixes, bad = scan.load_log_fixes(fx_path)  # 없으면 설명이 든 빈 파일을 만듦
    assert fixes == {} and fx_path.exists()
    fx_path.write_text("A.MP4 = log\nb = 일반\nc = 모름\n")
    fixes, bad = scan.load_log_fixes(fx_path)
    assert fixes == {"a": True, "b": False} and bad == ["c = 모름"]
    c = {"name": "A.MP4", "log_meta": False, "log_meta_info": "캐논 메타데이터 CNLG: Log 꺼짐"}
    scan.decide_log(c, fixes, tn)
    assert (c["is_log"], c["log_source"]) == (True, "user")  # 사용자 수정이 메타데이터보다 우선
    c = {"name": "x.MP4", "log_meta": True, "log_meta_info": "m"}
    scan.decide_log(c, {}, tn)
    assert (c["is_log"], c["log_source"]) == (True, "meta")  # 메타데이터가 화면보다 우선
    c = {"name": "y.MP4", "log_meta": None}
    scan.decide_log(c, {}, tl)
    assert (c["is_log"], c["log_source"]) == (True, "estimate")
    c = {"name": "z.MP4", "log_meta": None}
    scan.decide_log(c, {}, ta)
    assert c["log_source"] == "ambiguous" and c["is_log"] is False and "log_check.jpg" in c["log_basis"]
    color.log_check([("a", tl / "00000000.jpg", None)], d / "check.jpg")
    assert (d / "check.jpg").exists()

# 2단계 이어 하기: 대본은 파일마다 따로 + 제한 시간. 실패하면 한 번 재시도, 그래도 안 되면 건너뛰고 failures.json에
import common
spec = importlib.util.spec_from_file_location("ext", "2_extract_context.py")
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)
with tempfile.TemporaryDirectory() as d:
    saved = (ext.TR_DIR, common.WS)
    ext.TR_DIR, common.WS = Path(d) / "tr", Path(d)
    ext.TR_DIR.mkdir()
    (ext.TR_DIR / "done.json").write_text("[]")
    calls = []
    def fake(cmd, limit):
        cid = cmd[cmd.index("--whisper-one") + 1]
        calls.append((cid, limit))
        if cid == "ok":
            (ext.TR_DIR / "ok.json").write_text("[]")
            return None
        return f"{limit // 60}분 안에 끝나지 않아 멈춤"
    ext.run_limited = fake
    mk = lambda i, dur, audio=True: {"id": i, "name": f"{i}.mp4", "duration": dur, "has_audio": audio}
    ext.transcribe([mk("done", 30), mk("hang", 1200), mk("ok", 60), mk("mute", 30, False)], "ko")
    assert calls == [("hang", 1200), ("hang", 1200), ("ok", 600)], calls  # 끝난 파일·무음은 건너뜀, 멈춘 파일만 재시도
    f = json.loads((Path(d) / "failures.json").read_text())["대본"]
    assert f == [{"file": "hang.mp4", "reason": "20분 안에 끝나지 않아 멈춤 (재시도 후에도 실패)"}], f
    ext.TR_DIR, common.WS = saved
# 제한 시간을 넘긴 자식 프로세스는 묶음째 종료
import time
t = time.time()
assert common.run_limited([sys.executable, "-c", "import time; time.sleep(30)"], 1) == "0분 안에 끝나지 않아 멈춤"
assert time.time() - t < 10
assert common.run_limited([sys.executable, "-c", "pass"], 5) is None
assert common.run_limited([sys.executable, "-c", "raise SystemExit(3)"], 5) == "종료 코드 3"

# 프로젝트: --project > 마지막에 쓴 프로젝트. 스캔은 원본 폴더명. 결과는 workspace/{프로젝트}/, output/{프로젝트}/
r = subprocess.run([sys.executable, "-c", "import common; print(common.WS, common.OUT, sep='|')", "--project", "테스트"],
                   capture_output=True, text=True)
assert r.stdout.strip() == f"{common.WORKSPACE / '테스트'}|{common.OUTPUT / '테스트'}", r.stdout + r.stderr
assert common.project_name("/x/y/26.09.13.오키나와/") == "26.09.13.오키나와"
import unicodedata
assert common.project_name("/x/" + unicodedata.normalize("NFD", "신혼여행")) == "신혼여행"  # 외장하드 NFD 경로
with tempfile.TemporaryDirectory() as d:
    saved = (common.WORKSPACE, common.LAST_PROJECT, common.PROJECT, common.PROJECT_ARG, common.WS)
    common.WORKSPACE, common.LAST_PROJECT = Path(d), Path(d) / ".last_project"
    common.PROJECT, common.PROJECT_ARG, common.WS = "오키나와", None, Path(d) / "오키나와"
    try:
        common.use_project()
        raise AssertionError("작업 폴더 없는 '마지막 프로젝트'를 그대로 씀")
    except SystemExit as e:
        assert "--project로 지정" in str(e)
    common.PROJECT_ARG = "오키나와"
    assert common.use_project() == "오키나와" and common.WS.is_dir() and common.LAST_PROJECT.read_text() == "오키나와"
    common.PROJECT = None
    try:
        common.use_project()
        raise AssertionError("프로젝트 없이 진행")
    except SystemExit as e:
        assert "오키나와" in str(e)  # 있는 프로젝트를 알려 줌
    common.WORKSPACE, common.LAST_PROJECT, common.PROJECT, common.PROJECT_ARG, common.WS = saved
# glossary: 공통 + 프로젝트별을 합침
with tempfile.TemporaryDirectory() as d:
    saved = (subs.GLOSSARY, subs.WS)
    subs.GLOSSARY, subs.WS = Path(d) / "common.txt", Path(d) / "proj"
    subs.WS.mkdir()
    subs.GLOSSARY.write_text("콜로세움\n")
    (subs.WS / "glossary.txt").write_text("츄라우미 = 츄라우니\n")
    terms, wrong, _ = subs.load_glossary()
    assert terms == ["콜로세움", "츄라우미"] and wrong == {"츄라우니": "츄라우미"} and subs.whisper_prompt() == "콜로세움, 츄라우미"
    subs.GLOSSARY, subs.WS = saved

print("[selfcheck] 멈춤 감시 재현 (약 40초) …", flush=True)
# 멈춤 감시: 빈 오디오를 무한 반복(이번에 실제로 멈췄던 상황)하면 진행이 없어 stall초 뒤 종료돼야 함
import time
import wave
with tempfile.TemporaryDirectory() as d:
    empty = Path(d) / "empty.wav"
    with wave.open(str(empty), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000), w.writeframes(b"")
    hang = ["-v", "error", "-stream_loop", "-1", "-i", str(empty), "-t", "5", "-f", "null", "-"]
    t0 = time.time()
    try:
        ffmpeg(hang, stall=20)
        raise AssertionError("멈췄는데 감시가 못 잡음")
    except Stalled as e:
        assert 19 <= time.time() - t0 < 45 and "20초 동안 진행이 없어" in str(e), (time.time() - t0, e)
    proc, watch = ffmpeg_stream(hang[:-3] + ["-f", "f32le", "-"], stall=20)  # 스트리밍 읽기 쪽 감시
    t0 = time.time()
    proc.stdout.read()
    proc.wait()
    assert watch.stalled and 19 <= time.time() - t0 < 45
    assert STALL_SEC == 300  # 실제 스캔·렌더는 출력 변화 없이 5분이면 멈춤으로 판단

# 깨진 미디어: 길이 0·짧은 BGM, 없는 BGM, 길이 0 클립이 섞여도 멈추지 않고 경고 후 건너뜀
import common
with tempfile.TemporaryDirectory() as d:
    bdir = Path(d) / "bgm"
    (bdir / "chill").mkdir(parents=True)
    (bdir / "chill" / "broken.mp3").write_bytes(b"not audio")
    with wave.open(str(bdir / "chill" / "empty.wav"), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000), w.writeframes(b"")
    ffmpeg(["-v", "error", "-f", "lavfi", "-i", "sine=d=3", str(bdir / "chill" / "short.wav")])
    ffmpeg(["-v", "error", "-f", "lavfi", "-i", "sine=d=30", str(bdir / "chill" / "ok.wav")])
    common.BGM_DIR, old = bdir, common.BGM_DIR
    its = [b.item(c30, 0, b.frames(40), n="1")]
    b.WARNED.clear()
    tr, *_ = b.bgm_tracks({"bgm": ["broken.mp3", "empty.wav", "short.wav", "missing.mp3", "ok.wav"]}, its, {})
    assert [t[0].name for t in tr] == ["ok.wav", "ok.wav"], tr  # 쓸 수 있는 곡만, 모자라면 같은 곡 반복
    assert len([w for w in b.WARNED if "BGM 건너뜀" in w]) == 4, b.WARNED
    tr, *_ = b.bgm_tracks({"bgm": ["broken.mp3", "empty.wav"]}, its, {})
    assert tr == [] and any("BGM 없이" in w for w in b.WARNED)  # 쓸 곡이 하나도 없어도 끝남
    common.BGM_DIR = old
zero = {**c30, "id": "z", "duration": 0.0}
its = b.resolve({"clips": [{"clip_id": "z", "in": 0, "out": 0.0001}, {"clip_id": "c30.0", "in": 1, "out": 3}]},
                {"slowmo": None, "clip_volume_db": 0}, {"z": zero, "c30.0": c30})
assert [it["n"] for it in its] == ["2"]  # 길이 0 클립의 컷은 건너뛰고 번호는 EDL 순서 유지

# BGM 라이브러리: bgm/ 바로 아래만 옮김, 분위기 폴더(사용자)는 그대로, 앨범 폴더는 기록만, 음악 아님·짧은 소리·중복은 알리기만
print("[selfcheck] BGM 라이브러리 …", flush=True)
import bgm_library as bl
with tempfile.TemporaryDirectory() as d:
    B = Path(d) / "bgm"
    for m in ("upbeat", "chill", "emotional", "funny"):
        (B / m).mkdir(parents=True)
    (B / "album").mkdir()
    tone = lambda path, f, sec: ffmpeg(["-v", "error", "-f", "lavfi", "-i",
                                        f"aevalsrc=0.3*sin(2*PI*{f}*t)+0.2*sin(2*PI*{f * 1.26}*t)*(0.5+0.5*sin(2*PI*2*t)):d={sec}",
                                        str(path)])
    tone(B / "new song.wav", 262, 40)                       # bgm/ 바로 아래 → 분위기 폴더로
    tone(B / "chill" / "mine.wav", 330, 40)                 # 사용자가 둔 곡 → 그대로 chill
    tone(B / "album" / "Theme.wav", 392, 40)                # 앨범 폴더 → 기록만
    tone(B / "album" / "Theme (Instrumental).wav", 440, 40)
    shutil.copy(B / "new song.wav", B / "album" / "copy.wav")  # 같은 곡 중복
    tone(B / "beep.wav", 880, 3)                            # 10초 이하 → 효과음 후보
    (B / "x.torrent").write_bytes(b"d8:announce")
    (B / "broken.mp3").write_bytes(b"not audio")
    bl.BGM_DIR, bl.LIB, bl.USAGE, bl.FIX = B, B / "library.json", B / "usage.json", B / "분류수정.txt"
    # 음원 분리는 가짜로 (실제 모델은 .venv-vocal, 여기선 판정 연결만): Theme만 보컬, 나머지 연주. 분리 대상 목록도 기록
    sep_calls = []
    def fake_sep(paths, log=print):
        sep_calls.append(sorted(p.name for p in paths))
        return {bl.rel(p): {"share": 0.3, "active": 0.8, "sec": 60} if p.name == "Theme.wav" else
                {"share": 0.0, "active": 0.0, "sec": 60} for p in paths}
    real_sep, bl.separate = bl.separate, fake_sep
    common.BGM_DIR = B  # bgm_path()도 임시 폴더를 보게
    lib, rep = bl.scan(log=lambda *_: None)
    mood_new = lib[next(k for k in lib if k.endswith("new song.wav"))]["mood"]
    assert (B / mood_new / "new song.wav").exists() and not (B / "new song.wav").exists()
    # 자동으로 옮긴 곡은 판정 규칙이 바뀌면 새 판정을 따름 (사용자가 둔 곡만 폴더가 우선). 파일은 옮기지 않음
    moved = f"{mood_new}/new song.wav"
    other = next(m for m in ("upbeat", "chill", "emotional", "funny") if m != mood_new)
    real_mood = bl.mood_of
    bl.mood_of = lambda f: (other, "규칙 바뀜")  # 판정 규칙이 바뀐 상황 (다시 분석하지 않고 스캔마다 다시 계산)
    lib2, _ = bl.scan(log=lambda *_: None)
    assert lib2[moved]["mood"] == other and (B / moved).exists(), lib2[moved]
    assert lib2["chill/mine.wav"]["mood"] == "chill"  # 사용자가 둔 곡은 그대로
    bl.mood_of = real_mood
    bl.scan(log=lambda *_: None)
    assert lib["chill/mine.wav"]["mood"] == "chill" and lib["chill/mine.wav"]["placed_by"] == "user"
    assert (B / "album" / "Theme.wav").exists() and lib["album/Theme.wav"]["placed_by"] == "album"
    assert lib["album/Theme.wav"]["vocal"] is True and lib["album/Theme (Instrumental).wav"]["vocal"] is False
    assert lib["album/Theme.wav"]["vocal_basis"].startswith("음원 분리") and "beep.wav" not in sep_calls[0]  # 효과음 후보는 분리 안 함
    lib_again, _ = bl.scan(log=lambda *_: None)
    assert sep_calls[-1] == [], sep_calls[-1]  # 이미 잰 곡은 다시 분리하지 않음 (새 곡만)
    assert (B / "beep.wav").exists() and [r for r, *_ in rep["sfx"]] == ["beep.wav"]
    assert {r for r, _ in rep["not_music"]} == {"x.torrent", "broken.mp3"} and (B / "broken.mp3").exists()
    assert any("album/copy.wav" in g for g in rep["dups"]), rep["dups"]
    for k in ("bpm", "duration", "vocal", "mood"):
        assert k in lib["chill/mine.wav"]
    lib2, rep2 = bl.scan(log=lambda *_: None)  # 다시 돌려도 사용자 곡은 그대로, 새로 옮기는 것 없음
    assert rep2["moved"] == [] and lib2["chill/mine.wav"]["mood"] == "chill"
    # 자동 선곡: vlog는 보컬 없는 곡 우선, 최근 다른 영상에 쓴 곡은 후순위, pre_wedding은 목표 길이
    tone(B / "chill" / "talk free (Instrumental).wav", 494, 40)
    tone(B / "chill" / "sing (lyrics).wav", 523, 40)
    tone(B / "emotional" / "short.wav", 587, 60)
    tone(B / "emotional" / "long.wav", 659, 190)
    lib, _ = bl.scan(log=lambda *_: None)
    r0 = bl.pick("vlog", moods=["chill"])[0]
    assert lib[r0]["vocal"] is False  # 대화 많은 vlog: 보컬 없는 곡 우선
    no_vocal = {k for k, v in lib.items() if v.get("mood") == "chill" and v.get("vocal") is False}
    bl.record_usage("other:vlog", [r0])
    r, why = bl.pick("vlog", moods=["chill"], video="this:vlog")
    assert r != r0 and "보컬" in why  # 다른 영상이 최근 쓴 곡은 후순위
    assert bl.pick("vlog", moods=["chill"], video="other:vlog")[0] in no_vocal  # 같은 영상이 쓴 건 감점 안 함
    assert bl.pick("pre_wedding", target=180)[0] == "emotional/long.wav"
    assert bl.pick("highlight", "upbeat")[0] is None or "upbeat" in bl.pick("highlight", "upbeat")[1]

    # 분류수정.txt: 자동 판정·사용자 폴더보다 우선, 그 곡은 자동 분류 안 함, 형식 오류·안 맞는 줄은 알림
    assert (B / "분류수정.txt").exists() and "곡 이름 = 분위기" in (B / "분류수정.txt").read_text()  # 안내 머리말로 생성
    with open(B / "분류수정.txt", "a") as fh:
        fh.write("Theme = upbeat, 보컬 없음\nmine = emotional\nsing = funny, 보컬 있음\n없는 곡 = chill\n뭔가 = 신남\n")
    lib, rep = bl.scan(log=lambda *_: None)
    th = lib["album/Theme.wav"]
    assert (th["mood"], th["vocal"], th["vocal_basis"]) == ("upbeat", False, "분류수정.txt") and th["fix"]  # 정확히 같은 이름
    assert lib["album/Theme (Instrumental).wav"].get("fix") is None  # 부분 이름 'Theme'이 여러 곡에 맞지만 정확히 같은 곡이 우선
    assert lib["chill/mine.wav"]["mood"] == "emotional"  # 사용자 폴더(chill)보다 분류수정.txt가 우선
    assert lib["chill/sing (lyrics).wav"]["mood"] == "funny"  # 부분 이름이 한 곡에만 맞으면 적용
    assert rep["fix_unmatched"] == ["없는 곡 = chill"] and rep["fix_bad"] == ["뭔가 = 신남"]

    # 곡 앞뒤 정리: 앞 3초 무음 + 2초 작은 잡음, 뒤 4초 무음 → 실제 구간만 기록 (원본은 그대로)
    ffmpeg(["-v", "error", "-f", "lavfi", "-i", "anullsrc=d=3:r=22050:cl=mono", "-f", "lavfi",
            "-i", "anoisesrc=d=2:a=0.003:r=22050", "-f", "lavfi", "-i", "aevalsrc=0.3*sin(2*PI*330*t):d=40:s=22050",
            "-f", "lavfi", "-i", "anullsrc=d=4:r=22050:cl=mono", "-filter_complex", "[0][1][2][3]concat=n=4:v=0:a=1",
            str(B / "album" / "padded.wav")])
    before = (B / "album" / "padded.wav").read_bytes()
    lib, _ = bl.scan(log=lambda *_: None)
    pe = lib["album/padded.wav"]
    assert abs(pe["start"] - 5) <= 0.6 and abs(pe["end"] - 45) <= 0.6, (pe["start"], pe["end"])
    assert (B / "album" / "padded.wav").read_bytes() == before
    import fractions
    its = [b.item(c30, 0, b.frames(30), n="1")]
    tr, *_ = b.bgm_tracks({"bgm": "album/padded.wav"}, its)
    assert abs(float(tr[0][1]) - pe["start"]) < 0.01  # 빌드는 실제 시작부터 씀
    tr, *_ = b.bgm_tracks({"bgm": "album/padded.wav", "bgm_start": 10}, its)
    assert float(tr[0][1]) == 10  # EDL에서 정한 시작이 우선
    # R5 미리보기: 미리보기 곡은 미리보기 끝 + 크로스페이드까지, 본편 곡은 그 뒤 music_delay초에 MUSIC_IN 페이드인
    its = [b.item(c30, 0, b.frames(10), n="1", preview=True), b.item(c30, 100, b.frames(40), n="2", vol=0)]
    edl_ = {"bgm": "album/padded.wav", "preview": {"length": 10}}
    pv = b.preview_plan(edl_, its)
    tr, *_ = b.bgm_tracks(edl_, its, preview=pv)
    P = pv["end"] * b.FRAME
    assert tr[0][3] == 0 and tr[0][2] == P + b.BGM_XF and tr[1][3] == P + b.MUSIC_DELAY, tr
    assert b.track_fades(tr, 1, 50)[0] == b.MUSIC_IN
    ev = b.title_events({}, {"titles": {"open": "OKINAWA"}}, its, sum(it["dur"] for it in its))
    assert ev[0][:3] == (float(P), float(P) + 5, "OKINAWA")  # 타이틀은 미리보기 뒤
    # 음악 블록 모드: "music": true 컷에만 곡, 앞뒤 대사(L컷 꼬리·J컷 머리)와 페이드가 겹치지 않게, 두 번째 블록은 같은 곡 다른 소절
    M = lambda t, s, **kw: b.item(c30, t, b.frames(s), n="m", music=True, **kw)
    T_ = lambda t, s, **kw: b.item(c30, t, b.frames(s), n="t", vol=0, **kw)
    its = [T_(0, 5, tail=b.frames(1)), M(100, 6, chapter="X"), M(110, 4), T_(200, 8, lead=b.frames(Fraction(4, 5))),
           M(300, 7), T_(320, 6)]  # 8초는 프레임 반올림으로 8초를 넘어 경고가 남
    edl_ = {"bgm": ["album/padded.wav"], "music": "blocks"}
    tr, *_ = b.bgm_tracks(edl_, its)
    pos_ = [p_ * b.FRAME for p_ in b.positions(its)]
    assert len(tr) == 2 and tr[0][3] >= pos_[1] + 1 and tr[0][3] + tr[0][2] <= pos_[3] - its[3]["lead"] * b.FRAME, tr
    assert tr[1][1] > tr[0][1] and tr[1][3] >= pos_[4], tr  # 같은 곡 다른 소절, 블록 밖에는 음악 없음
    T_all = sum(it["dur"] for it in its) * b.FRAME
    assert b.fade_overlaps(tr, b.live_ranges(its, {1, 2, 4}), T_all) == []
    assert b.plan_warnings(its, blocks=True) == []
    assert b.block_song_check(edl_, its, tr) == []
    # 곡은 컷의 촬영 날짜(맥 시간대, 새벽 4시 기준): UTC로는 전날인 아침 컷도 그날 곡 (v1 스토리보드 버그)
    d1 = {**c30, "id": "d1", "time": "2026-09-12T23:05:00+00:00"}  # 한국 09-13 08:05
    d1b = {**c30, "id": "d1b", "time": "2026-09-13T06:00:00+00:00"}  # 한국 09-13 15:00
    d2 = {**c30, "id": "d2", "time": "2026-09-14T01:00:00+00:00"}  # 한국 09-14 10:00
    its = [b.item(d1, 0, b.frames(5), n="1", vol=0), b.item(d1b, 100, b.frames(8), n="2", music=True),
           b.item(d1b, 0, b.frames(5), n="3", vol=0), b.item(d2, 100, b.frames(8), n="4", music=True), b.item(d2, 0, b.frames(5), n="5", vol=0)]
    ffmpeg(["-v", "error", "-f", "lavfi", "-i", "sine=f=500:d=40", str(B / "album" / "day2.wav")])
    bl.scan(log=lambda *_: None)
    edl2 = {"bgm": ["album/padded.wav", "album/day2.wav"], "music": "blocks"}
    tr, *_ = b.bgm_tracks(edl2, its)
    assert [t[0].name for t in tr] == ["padded.wav", "day2.wav"] and b.block_song_check(edl2, its, tr) == [], tr
    sys.path.insert(0, str(Path(__file__).parent / "tools"))
    import make_storyboard as sb_
    cl_ = {c["id"]: c for c in (d1, d1b, d2)}
    e2 = {"bgm": ["day1.mp3", "day2.mp3"], "clips": [{"clip_id": "d1", "in": 0, "out": 5}, {"clip_id": "d1b", "in": 100, "out": 108, "music": True},
                                                     {"clip_id": "d2", "in": 100, "out": 108, "music": True}]}
    assert [r["song"] for r in sb_.rows(e2, cl_)] == ["-", "day1", "day2"]

    # 플레이리스트 분할: 곡 사이 짧은 무음(0.4초)도 경계, 짧은 조각은 앞 곡에 붙임, 너무 긴 조각은 '(여러 곡)', 원본 그대로
    parts = [("aevalsrc=0.3*sin(2*PI*262*t):d=70", 70), ("anullsrc=d=0.4", 0), ("aevalsrc=0.3*sin(2*PI*330*t):d=20", 20),
             ("anullsrc=d=2", 0), ("aevalsrc=0.3*sin(2*PI*392*t):d=80", 80)]
    bl.SPLIT_MULTI = 85
    args_ = []
    for src, _ in parts:
        args_ += ["-f", "lavfi", "-i", src + ("" if "anullsrc" not in src else ":r=44100:cl=mono")]
    ffmpeg(["-v", "error", *args_, "-filter_complex",
            "".join(f"[{k}]aresample=44100,aformat=channel_layouts=mono[a{k}];" for k in range(len(parts)))
            + "".join(f"[a{k}]" for k in range(len(parts))) + f"concat=n={len(parts)}:v=0:a=1",
            "-c:a", "libmp3lame", "-q:a", "4", str(B / "mix playlist.mp3")])
    src_bytes = (B / "mix playlist.mp3").read_bytes()
    made = bl.split_playlist(B / "mix playlist.mp3", log=lambda *_: None)
    lens = [round(x[2]) for x in made]
    assert len(made) == 2 and abs(lens[0] - 91) <= 2 and abs(lens[1] - 81) <= 2, lens  # 20초 조각은 앞 곡에 붙음
    assert bl.MULTI in made[0][0].name and bl.MULTI not in made[1][0].name, [m[0].name for m in made]  # 91초 > 85초
    bl.SPLIT_MULTI = 420
    assert (B / "mix playlist.mp3").read_bytes() == src_bytes and made[0][0].parent.name == "mix playlist (분할)"

    # 동점: 다른 영상 사용 횟수가 적은 곡 → 그래도 같으면 시드 무작위(같은 시드 = 같은 곡)
    for name in ("a1", "a2", "a3"):
        tone(B / "funny" / f"{name} (Instrumental).wav", {"a1": 698, "a2": 784, "a3": 880}[name], 40)
    (B / "분류수정.txt").write_text(bl.FIX_HEADER)
    bl.scan(log=lambda *_: None)
    lib = bl.load(bl.LIB, {})
    for k in list(lib):  # funny 폴더 세 곡만 남겨 동점 상황을 만듦
        if not k.startswith("funny/"):
            lib[k]["mood"] = "chill"
    bl.LIB.write_text(json.dumps(lib))
    bl.record_usage("other:x", ["funny/a1 (Instrumental).wav"])
    picks = {bl.pick("vlog", moods=["funny"], video="me:vlog", seed=s)[0] for s in range(20)}
    assert "funny/a1 (Instrumental).wav" not in picks and picks == {"funny/a2 (Instrumental).wav", "funny/a3 (Instrumental).wav"}
    one = bl.pick("vlog", moods=["funny"], video="me:vlog", seed=7)
    assert one == bl.pick("vlog", moods=["funny"], video="me:vlog", seed=7) and "시드 7" in one[1]
    common.BGM_DIR = Path(common.ROOT) / "bgm"
    bl.BGM_DIR, bl.LIB, bl.USAGE, bl.FIX = (common.BGM_DIR, common.BGM_DIR / "library.json",
                                            common.BGM_DIR / "usage.json", common.BGM_DIR / "분류수정.txt")

# 분위기 규칙 기준곡 (실측값): 빠른 팝·록은 upbeat, 꽃날은 느린 템포 후보(두 배로 잘못 읽지 않음)
REF = {  # bpm 후보(90 기준, 120 기준), 장조, 밝기, 음량, 타악 비율, 플럭스, 온셋
    "前前前世": ((95.7, 129.2), True, 2727, -8.2, 0.195, 1.28, 3.18),
    "スパークル": ((123.0, 123.0), True, 1742, -8.8, 0.060, 1.00, 2.33),
    "Vaundy 무희": ((78.3, 161.5), True, 1067, -9.7, 0.204, 1.92, 4.63),
    "꽃날": ((95.7, 129.2), False, 1910, -12.7, 0.018, 1.01, 1.30),
    "One Summer's Day": ((83.4, 161.5), True, 745, -25.8, 0.037, 0.84, 1.90),
    "Marigold": ((107.7, 107.7), True, 2579, -12.5, 0.126, 1.20, 1.98),
    "E.M.A": ((107.7, 107.7), False, 1587, -8.4, 0.100, 1.05, 4.40),             # 진격의 거인 전투곡 → epic
    "Reluctant Heroes": ((86.1, 129.2), True, 2239, -9.8, 0.160, 1.15, 1.65),    # 장조지만 어둡고 웅장 → epic
    "喜劇": ((89.1, 89.1), False, 2329, -12.0, 0.390, 1.71, 2.53),                 # 가벼운 팝 → epic 아님
}
moods = {}
for name, ((slow, fast), maj, br, rms, perc, flux, ons) in REF.items():
    bpm = bl.choose_bpm(slow, fast, perc, flux)
    moods[name] = bl.mood_of({"bpm": bpm, "onsets": ons, "major": maj, "bright": br, "rms_db": rms, "perc": perc,
                              "flux": flux})[0]
    if name == "꽃날":
        assert bpm < 110, bpm  # 두 배(129~144)로 읽지 않음
assert [moods[n] for n in ("前前前世", "スパークル", "Vaundy 무희")] == ["upbeat"] * 3, moods
assert moods["꽃날"] == "emotional" and moods["One Summer's Day"] == "emotional" and moods["Marigold"] != "upbeat", moods
assert moods["E.M.A"] == "epic" and moods["Reluctant Heroes"] == "epic" and moods["喜劇"] != "epic", moods
# epic은 자동 선곡하지 않음 (어느 프리셋·style에도 없음)
assert all("epic" not in ms for ms in bl.PRESET_MOODS.values())
# 보컬: 음원 분리 결과(실측 3쌍 기준) → 있음/없음/애매
assert bl.vocal_from_sep({"share": 0.28, "active": 0.75})[0] is True
assert bl.vocal_from_sep({"share": 0.002, "active": 0.0})[0] is False
assert bl.vocal_from_sep({"share": 0.03, "active": 0.2})[0] is None and bl.vocal_from_sep(None) == (None, None)
# 실제 파일이 있으면 그 곡으로도 (bgm/ 읽기만)
import fnmatch
import unicodedata
real = {}
for d_, _, fs in __import__("os").walk(common.BGM_DIR):
    for f in fs:
        nf = unicodedata.normalize("NFC", f)
        for name, pat in (("前前前世", "08. 前前前世*"), ("スパークル", "24. スパークル*"), ("Vaundy 무희", "*Vaundy*"), ("꽃날", "*꽃날*")):
            if fnmatch.fnmatch(nf, pat):
                real[name] = Path(d_) / f
for name, path in real.items():
    fe = bl.features(path)
    m, _ = bl.mood_of(fe)
    assert (m == "upbeat") if name != "꽃날" else (fe["bpm"] < 110 and m != "upbeat"), (name, m, fe["bpm"])
print(f"[selfcheck] 기준곡 실제 파일 확인 {len(real)}곡", flush=True)

# 렌더러(합성 클립): 리뷰본·마스터 컷 경계 일치, 부분 재렌더 = 전체 렌더, -14 LUFS·-1 dBTP, 경계 오디오, 카톡용 용량
print("[selfcheck] 렌더 테스트 (tools/render_test.py) …", flush=True)
r = subprocess.run([sys.executable, "tools/render_test.py"], stdin=subprocess.DEVNULL)  # 진행 출력을 그대로 흘림
assert r.returncode == 0, "tools/render_test.py 실패 (위 출력 참고)"

# 스토리보드: 컷마다 썸네일 3장 + 정보, 블록 길이, 컷이 많으면 여러 장
sys.path.insert(0, str(Path(__file__).parent / "tools"))
import make_storyboard as sb
with tempfile.TemporaryDirectory() as d:
    ws = Path(d)
    (ws / "thumbs" / "c1").mkdir(parents=True)
    (ws / "transcripts").mkdir()
    for t in (0, 250, 500, 750, 1000):
        Image.new("RGB", (64, 36), (t // 4, 80, 120)).save(ws / "thumbs" / "c1" / f"{t:08d}.jpg")
    (ws / "transcripts" / "c1.json").write_text(json.dumps([{"start": 1, "end": 3, "text": "안녕 은주야"}], ensure_ascii=False))
    saved = (subs.WS, subs.FIXES)
    subs.WS, subs.FIXES = ws, ws / "fix.json"
    cl = {"c1": {"id": "c1", "name": "c1.mp4", "time": "2026-09-13T10:00:00+09:00"}}
    edl_ = {"bgm": ["day1.mp3"], "clips": [{"clip_id": "c1", "in": 0, "out": 4, "reason": "대화", "rules": "R4"}]
            + [{"clip_id": "c1", "in": 5, "out": 8, "music": True, "reason": "전환"} for _ in range(12)]}
    rs = sb.rows(edl_, cl)
    assert rs[0]["said"] == "안녕 은주야" and rs[0]["kind"] == "현장" and rs[1]["song"] == "day1" and rs[1]["kind"] == "음악"
    assert rs[0]["block"] == "▶ 현장 블록 4.0초" and rs[1]["block"] == "▶ 음악 블록 36.0초" and "block" not in rs[2]
    pages = sb.make(edl_, cl, ws, ws / "storyboard_vlog.jpg")
    assert [p_.name for p_ in pages] == ["storyboard_vlog_1.jpg", "storyboard_vlog_2.jpg"]
    md = ws / "편집계획.md"
    md.write_text("# 계획\n\n```json\n" + json.dumps(edl_, ensure_ascii=False) + "\n```\n")
    assert sb.load_cuts(md)["clips"][0]["rules"] == "R4"
    subs.WS, subs.FIXES = saved

# 장면 나누기: 90초 넘는 구간은 대사가 가장 오래 끊긴 곳에서
import scene_list as sl_
parts_ = sl_.split_long(0, 150, [{"start": 5, "end": 30}, {"start": 90, "end": 140}])
assert len(parts_) == 2 and 30 < parts_[0][1] < 90, parts_

# auto_edit: 값을 받는 빌드 옵션의 값이 원본 폴더로 읽히지 않음 (--master-height 1440 → '폴더 없음: 1440' 버그)
spec_ae = importlib.util.spec_from_file_location("ae", Path(__file__).parent / "auto_edit.py")
ae = importlib.util.module_from_spec(spec_ae)
spec_ae.loader.exec_module(ae)
a_, x_ = ae.parse(["--project", "p", "--preset", "vlog", "--final", "--master-height", "1440", "--fps-ok", "--subs", "burn"])
assert a_.src is None and x_ == ["--final", "--fps-ok", "--master-height", "1440", "--subs", "burn"], (a_.src, x_)

# 컷 화면 검사: 같은 화각(구도+색), 기울기, 볼 게 없는 화면·빈 시작/끝, 노출
import cv2
import framecheck as fc
scene = np.zeros((180, 320, 3), np.uint8)
scene[:90] = (200, 150, 80)   # 하늘(BGR)
scene[90:] = (60, 140, 60)    # 땅
cv2.rectangle(scene, (30, 60), (110, 150), (40, 40, 220), -1)  # 빨간 상자
for x in range(150, 320, 12):
    cv2.line(scene, (x, 95), (x, 179), (240, 240, 240), 2)  # 울타리 — 윤곽선이 충분한 화면
for y in range(100, 180, 12):
    cv2.line(scene, (150, y), (319, y), (20, 20, 20), 2)
assert fc.same_framing(scene, cv2.add(scene, 8))[0]  # 같은 자리, 살짝 밝기만 다름
assert not fc.same_framing(scene, cv2.flip(scene, 0))[0] and not fc.same_framing(scene, scene[:, :, ::-1].copy())[0]  # 다른 구도 / 같은 구도·다른 색
assert fc.tilt(scene) is not None and fc.tilt(scene) < 3
rot = cv2.warpAffine(scene, cv2.getRotationMatrix2D((160, 90), 25, 1.6), (320, 180))
assert fc.tilt(rot) is not None and fc.tilt(rot) >= fc.TILT_DEG, fc.tilt(rot)
flat = np.full((180, 320, 3), 128, np.uint8)
st = lambda img, face=0: {**fc.stats(img), "face": face}
assert "볼 게 없는 화면(하늘·벽·바닥·등)" in fc.issues([st(flat), st(flat), st(scene)])
assert "볼 게 없는" not in " ".join(fc.issues([st(flat, 0.05), st(flat, 0.05), st(scene)]))  # 사람(얼굴)이 보이면 아님
assert fc.issues([st(scene), st(scene), st(flat)]) == ["끝 빈 화면(잘라내기)"]
assert "하얗게 날아감" in fc.issues([st(np.full_like(scene, 240))] * 3) and "너무 어두움" in fc.issues([st(np.full_like(scene, 10))] * 3)
# 빌드: 같은 화각 연속이면 멈춤 대상, 노출은 앞뒤 컷에 맞춤 (프레임은 가짜로)
saved_fc = (fc.frame, fc.cut_stats)
fc.frame = lambda c, t: scene if c["id"] != "other" else cv2.flip(scene, 0)
oth = {**cv, "id": "other"}
cv2_ = {**cv, "id": "cv2"}
Bc = lambda t, d, **kw: b.item(cv, t, b.frames(d), n="1", **kw)  # 여기서는 B가 BGM 폴더 경로로 바뀌어 있음
assert b.framing_check([Bc(25, 3), b.item(cv2_, 25, b.frames(3), n="2")]) and not b.framing_check([Bc(25, 3), b.item(oth, 25, b.frames(3), n="2")])
fc.cut_stats = lambda c, i, o: [{"bright": 230.0 if c["id"] == "cv2" else 120.0}] * 3
its = [Bc(1, 3), b.item(cv2_, 25, b.frames(3), n="2"), Bc(40, 3)]
assert b.match_exposure(its) == 1 and its[1]["expo"] < 0 and "밝기 맞춤" in its[1]["auto"] and not its[0].get("expo")
fc.frame, fc.cut_stats = saved_fc
# 화면 덮기(cover): 소리는 그 컷, 화면만 다른 클립 — 컷 길이 전체를 lane 2 컷어웨이로
its = b.resolve({"clips": [{"clip_id": "cv2", "in": 1, "out": 4},
                           {"clip_id": "cv2", "in": 20, "out": 26, "cover": {"clip_id": "other", "in": 40}}]},
                {"slowmo": None, "clip_volume_db": 0}, {"cv2": cv2_, "other": oth})
lay = b.cover_layers(its)
assert len(lay) == 1 and lay[0]["t"] == its[0]["dur"] and lay[0]["d"] == its[1]["dur"] and lay[0]["c"]["id"] == "other"
assert lay[0]["lane"] == b.LANE["cutaway"] and lay[0]["in"] == 40 and "화면 덮기" in its[1]["auto"]
# 회전수정.txt: '무시'한 파일만 -noautorotate
with tempfile.TemporaryDirectory() as d:
    (Path(d) / "회전수정.txt").write_text("# 주석\nDJI_0013_D.MP4 = 무시\n")
    saved_ws, common.WS = common.WS, Path(d)
    assert common.rotation_opts({"name": "DJI_0013_D.MP4", "rotation": 90}) == ["-noautorotate"]
    assert common.rotation_opts({"name": "DJI_0087_D.MP4", "rotation": -90}) == [] and common.rotation_opts({"name": "DJI_0013_D.MP4"}) == []
    common.WS = saved_ws
assert common.shoot_day({"time": "2026-09-12T23:05:00+00:00"}).isoformat() == "2026-09-13"  # 맥 시간대(한국) 기준

# 안정 구간·좋은 순간: 흔들리는 곳을 피한 가장 긴 안정 구간, 그 안에서 얼굴이 크고 선명한 시각
import moments
n_ = 40  # 10초 × 4fps
mm = {"jerk": np.r_[np.full(8, 6.0), np.full(24, 0.5), np.full(8, 6.0)], "mag": np.zeros(n_),
      "sharp": np.full(n_, 100.0), "face": np.r_[np.zeros(20), np.full(4, 0.05), np.zeros(16)]}
a_, b_, t_ = moments.spot(mm, 4.0, 0, 10)
assert 2.0 <= a_ <= 2.5 and 7.5 <= b_ <= 8.0 and 5.0 <= t_ <= 6.0, (a_, b_, t_)
assert moments.spot({**mm, "jerk": np.full(n_, 6.0)}, 4.0, 0, 10)[0] is None  # 전체가 흔들리면 안정 구간 없음

# A-01~04, P-02, P-03(로컬 정리), 레퍼런스 색감(ref_lut) 검증
with tempfile.TemporaryDirectory() as d:
    d_p = Path(d)
    # 1) A-01: FCP 색보정 필터 변환 & 커스텀 LUT 있을 때 Log LUT 중복 방지
    fc_sample = {"effects": ["색상 조절", "색상 휠"], "values": {"노출": "-7", "대비": "-9", "밝기": "-76", "채도": "25", "그림자": "45", "하이라이트": "-11"}}
    ff_str = color.fcp_filter(fc_sample)
    assert ff_str and "curves=" in ff_str and "eq=" in ff_str, ff_str
    ch_fcp = color.chain(cam("Canon", "R8", True), "warm_film", 0.8, fcp_color=fc_sample)
    assert any("lut3d=" in x for x in ch_fcp) and ff_str in ch_fcp and not any("blend=" in x for x in ch_fcp)
    ch_custom = color.chain(cam("Canon", "R8", True), "warm_film", 0.8, fcp_color={"effects": ["사용자 정의 LUT"], "values": {"밝기": "-10"}})
    assert not any("lut3d=" in x for x in ch_custom)  # 커스텀 LUT가 있으면 기본 Log LUT 생략
    # 2) 목표 6: 레퍼런스 이미지/영상 색감 3D .cube LUT 생성 및 적용
    ref_img = d_p / "ref.jpg"
    Image.new("RGB", (160, 90), (210, 160, 110)).save(ref_img)
    rcfg = color.ref_config({"color_ref": str(ref_img)}, ws=d_p)
    cube_p = color.ref_lut(rcfg, ws=d_p)
    assert cube_p and cube_p.exists() and "LUT_3D_SIZE 17" in cube_p.read_text()
    assert "lut3d=" in color.look_filter(str(cube_p), 0.8)
    # 3) A-03: 자막 위치 이동(sub:left, sub:X Y)이 center로 오인되지 않고 drawtext까지 보존
    assert b.is_sub("sub") and b.is_sub("sub:left") and b.is_sub("sub:-15 -30") and not b.is_sub("center")
    assert b.sub_pos("sub:left") == "-22 -38" and b.sub_pos("sub:-15 -30") == "-15 -30"
    dt_moved = b.drawtext({"motion": "minimal"}, [(0.5, 2.0, "화자 자막", "sub:left")], 0.0, 5.0, 1920, 1080)
    assert dt_moved and "-text_w/2" in dt_moved[0]
    # 4) A-04: 고정 EDL에서 본 영상 앞 60분 이내 촬영된 B-roll은 시간 역행 경고 제외
    lp_items, *_ = b.locked_part({"clips": [{"clip_id": "c30.0", "in": 45, "out": 48, "volume_db": -96, "n": "1"},
                                            {"clip_id": "c30.0", "in": 10, "out": 15, "volume_db": 0, "n": "2"}]},
                                 b.preset("vlog"), {"c30.0": c30})
    assert lp_items[0].get("broll_lead") and b.order_check(lp_items, True) == []
    # 5) P-03: 프로젝트 로컬 정리(clean_project) — media/, proxies/, cache/만 삭제하고 fcp/는 보존
    (d_p / "media" / "proj").mkdir(parents=True)
    (d_p / "media" / "proj" / "a.mp4").write_bytes(b"1234")
    (d_p / "ws" / "proj" / "cache").mkdir(parents=True)
    (d_p / "ws" / "proj" / "cache" / "c.mp4").write_bytes(b"5678")
    (d_p / "ws" / "proj" / "fcp").mkdir(parents=True)
    (d_p / "ws" / "proj" / "fcp" / "edl_vlog_fcp.json").write_text("{}")
    imp.clean_project("proj", dest_root=d_p / "media", ws_root=d_p / "ws")
    assert not (d_p / "media" / "proj").exists() and not (d_p / "ws" / "proj" / "cache").exists()
    assert (d_p / "ws" / "proj" / "fcp" / "edl_vlog_fcp.json").exists()

# 전체 빌드(합성): vlog·wedding 리뷰본, highlight 최종본(마스터+카톡), cut_list·SRT·룩 비교·FCPXML DTD
print("[selfcheck] 전체 빌드 테스트 (tools/e2e_test.py) …", flush=True)
r = subprocess.run([sys.executable, "tools/e2e_test.py"], stdin=subprocess.DEVNULL)
assert r.returncode == 0, "tools/e2e_test.py 실패 (위 출력 참고)"
print("ok")
