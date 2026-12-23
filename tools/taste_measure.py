"""취향 측정 (B-2, 읽기만): 사용자가 직접 만든 편집에서 컷 길이·음악 싱크·자막·색·B-roll 구성·페이드·소리 밸런스를 잰다.
파이프라인 결과는 재지 않는다(학습 근거 아님). 결과: workspace/{프로젝트}/취향측정.json + 취향측정.md → Claude가 취향_프로필.md '후보 규칙'으로.

  fcp:  사용자가 Final Cut에서 내보낸 XML(고정 EDL의 source_fcp) 그대로 — 자동 보정 전 사용자 의도. 비교 기준은 fcp/*.export.json(자동 결과)
        .venv/bin/python tools/taste_measure.py fcp --project 26.09.13.오키나와 [--words 40]
  film: 사용자가 직접 만든 완성본 파일(manifest 클립) — 프레임 차이로 컷, 검정 프레임, 색, 대사 구간 대비 음량. 프레임 분석은 cache/에 저장
        .venv/bin/python tools/taste_measure.py film --project 신혼여행
"""
import argparse
import json
import re
import sys
import tempfile
from collections import Counter
from fractions import Fraction
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import fcpxml_io  # noqa: E402
from common import MANIFEST, WS, bgm_path, ffmpeg, ffmpeg_stream, hwdec, load_json, media, use_project  # noqa: E402

MUTED = -60
BINS = [0, 1, 2, 4, 8, 15, 30, 60, 1e9]


def stats(xs):
    xs = np.asarray([float(x) for x in xs], float)
    if not len(xs):
        return {"n": 0}
    hist = np.histogram(xs, BINS)[0]
    return {"n": int(len(xs)), "mean": round(float(xs.mean()), 2), "median": round(float(np.median(xs)), 2),
            "p10": round(float(np.percentile(xs, 10)), 2), "p90": round(float(np.percentile(xs, 90)), 2),
            "max": round(float(xs.max()), 2),
            "hist": {f"{BINS[i]:g}~{BINS[i + 1]:g}초" if BINS[i + 1] < 1e9 else f"{BINS[i]:g}초+": int(h) for i, h in enumerate(hist)}}


# ---------------------------------------------------------------- fcp: 사용자 Final Cut 편집

def song_of(r):
    m = re.match(r"music=(.+)", r["note"] or "")
    if m:
        return bgm_path(m.group(1).strip())
    return Path(r["src"]) if r["src"] else None


def beat_sync(bounds, music, frame):
    """음악 구간 안의 컷 경계가 박·마디 시작에 얼마나 붙는지. 우연 기대치(허용폭×2/박 간격)와 함께."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("build", ROOT / "3_build_output.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    off_beat, off_bar, periods, starts = [], [], [], []
    for m in music:
        path = song_of(m)
        if not path or not path.exists():
            continue
        beats = np.asarray(b.beats_for(path))
        if len(beats) < 8:
            continue
        P = float(np.median(np.diff(beats)))
        bars = beats[::4]
        a, d, s_in = float(m["tl"]), float(m["dur"]), float(m["in"])
        x = s_in  # 음악이 들어온 곡 안 시각 → 마디 시작과 거리
        starts.append(float(np.min(np.abs(bars - x))))
        for t in bounds:
            if a + 0.05 < t < a + d - 0.05:
                st = s_in + (t - a)
                off_beat.append(float(np.min(np.abs(beats - st))))
                off_bar.append(float(np.min(np.abs(bars - st))))
                periods.append(P)
    if not off_beat:
        return {"n": 0}
    f = float(frame)
    ob, obar, P = np.array(off_beat), np.array(off_bar), float(np.median(periods))
    return {"n": len(ob), "beat_period": round(P, 3),
            "on_beat_1f": round(float((ob <= f * 1.01).mean()), 2), "on_beat_2f": round(float((ob <= 2 * f * 1.01).mean()), 2),
            "chance_2f": round(min(4 * f / P, 1), 2),
            "on_bar_2f": round(float((obar <= 2 * f * 1.01).mean()), 2), "chance_bar_2f": round(min(4 * f / (4 * P), 1), 2),
            "median_off_beat": round(float(np.median(ob)), 3),
            "music_in_on_bar_2f": round(float((np.array(starts) <= 2 * f * 1.01).mean()), 2) if starts else None}


def fcp_project(path, name, snap, clips):
    fx = fcpxml_io.read(path, name)
    frame = fx["frame"]
    F = float(frame)
    spine = sorted([r for r in fx["spine"] if r["kind"] == "video" and r["enabled"]], key=lambda r: r["tl"])
    allrec = fx["spine"] + fx["connected"]
    music = [r for r in allrec if r["kind"] == "music" and r["enabled"]]
    cuts_v = [r for r in fx["connected"] if r["kind"] == "video" and r["enabled"]]
    live = lambda r: r["vol"] is None or r["vol"] > MUTED
    bounds = [float(r["tl"]) for r in spine[1:]]
    cid = lambda r: (re.search(r"clip=(\S+)", r["note"] or "") or [None, None])[1]
    ucuts = [(cid(r), float(r["tl"]), float(r["dur"]), float(r["in"]), float(r["rate"] or 1)) for r in spine]
    fr = snap["frame"] if snap else F
    acuts = [(c["clip_id"], c["t"], c["dur"] * fr, c["in"], c.get("rate", 1)) for c in snap["cuts"]] if snap else []
    # 사용자가 만든 경계: 앞 컷의 원본 끝 또는 뒤 컷의 원본 시작이 자동 결과에 없음(타임라인 위치가 아니라 원본 기준 — 앞에서 컷을 넣고 빼도 밀리지 않음)
    a_in = [(c, i) for c, _, _, i, _ in acuts]
    a_out = [(c, i + d * r) for c, _, d, i, r in acuts]
    has = lambda L, c, x: any(c == c2 and abs(x - x2) <= F * 1.5 for c2, x2 in L)
    user_b = [ucuts[k][1] for k in range(1, len(ucuts))
              if not (has(a_in, ucuts[k][0], ucuts[k][3]) and has(a_out, ucuts[k - 1][0], ucuts[k - 1][3] + ucuts[k - 1][2] * ucuts[k - 1][4]))]
    out = {"frame": F, "duration": float(fx["duration"]),
           "cut_len": {"all": stats(r["dur"] for r in spine), "live": stats(r["dur"] for r in spine if live(r)),
                       "muted": stats(r["dur"] for r in spine if not live(r))},
           "cut_len_auto": stats(c["dur"] * snap["frame"] for c in snap["cuts"]) if snap else None,
           "boundaries": {"all": len(bounds), "user_made": len(user_b)},
           "sync_all": beat_sync(bounds, music, frame), "sync_user_made": beat_sync(user_b, music, frame)}
    # 음악 블록: 길이, 들어오고 나가는 곳이 컷 경계인지
    edges = [float(r["tl"]) for r in spine] + [float(spine[-1]["tl"] + spine[-1]["dur"])]
    near_cut = lambda t: min(abs(t - e) for e in edges) <= F * 1.5
    out["music"] = {"blocks": stats(r["dur"] for r in music),
                    "in_at_cut": round(np.mean([near_cut(float(r["tl"])) for r in music]), 2) if music else None,
                    "out_at_cut": round(np.mean([near_cut(float(r["tl"] + r["dur"])) for r in music]), 2) if music else None,
                    "vol_db": Counter("0" if r["vol"] is None else f"{r['vol']:g}" for r in music).most_common(6)}
    # 자막
    subs = [x for x in fx["texts"] if x["enabled"] and (x["tag"] == "caption" or x["pos"] == "0 -38" or (x.get("note") or "").startswith("kind=sub"))]
    other = [x for x in fx["texts"] if x["enabled"] and x not in subs]
    xml = (Path(path) / "Info.fcpxml").read_text() if Path(path).is_dir() else Path(path).read_text()
    at_cut_start = [any(abs(float(x["tl"]) - e) <= F * 1.5 for e in edges) for x in subs]
    out["subs"] = {"n": len(subs), "dur": stats(x["dur"] for x in subs), "pos": Counter(x["pos"] for x in subs).most_common(4),
                   "start_at_cut": round(float(np.mean(at_cut_start)), 2) if subs else None,
                   "font_size": Counter(re.findall(r'fontSize="([\d.]+)"', xml)).most_common(5),
                   "font": Counter(re.findall(r'font="([^"]+)"', xml)).most_common(3),
                   "other_texts": [(round(float(x["tl"]), 2), x["text"][:30], x["pos"]) for x in other][:10]}
    if snap:  # 사용자가 옮긴 자막: 같은 문구 자동 자막과 '원본 기준' 시작·끝 차이 (같은 클립 안에서)
        auto = {}
        for t_ in snap["texts"]:
            auto.setdefault(re.sub(r"\s+", "", t_["text"]), []).append(t_)
        moved, kept, ds, de = 0, 0, [], []
        for x in subs:
            x["moved"] = None
            u0, u1 = src_at(float(x["tl"]), ucuts), src_at(float(x["tl"] + x["dur"]) - F / 2, ucuts)
            cand = [(a, src_at(a["start"], acuts), src_at(a["end"] - F / 2, acuts)) for a in auto.get(re.sub(r"\s+", "", x["text"]), [])]
            cand = [(a, s0, s1) for a, s0, s1 in cand if u0[0] and s0[0] == u0[0] and s1[0] == u1[0]]
            if not cand:
                continue
            a, s0, s1 = min(cand, key=lambda z: abs(z[1][1] - u0[1]))
            d0, d1 = u0[1] - s0[1], u1[1] - s1[1]
            x["moved"] = abs(d0) > F * 1.5 or abs(d1) > F * 1.5
            if x["moved"]:
                moved += 1
                ds.append(d0)
                de.append(d1)
            else:
                kept += 1
        out["subs"]["vs_auto"] = {"same_text": moved + kept, "moved": moved, "start_shift": stats(ds) if ds else None,
                                  "start_later": sum(d > 0 for d in ds), "end_shift_median": round(float(np.median(de)), 2) if de else None,
                                  "end_earlier": sum(d < 0 for d in de)}
    # 색보정: FCP 효과
    colors = []
    for el in fcpxml_io.load(path).iter("asset-clip"):
        fl = [f for f in el.findall("filter-video") if f.get("name") != "교차 디졸브"]
        if fl:
            colors.append({"clip": el.get("name"), "effects": [f.get("name") for f in fl],
                           "values": {p.get("name"): p.get("value") for f in fl for p in f.findall("param")
                                      if p.get("value") and len(p.get("value")) < 20 and p.get("name")}})
    out["color"] = colors
    # B-roll → 본 영상: 소리 끈 컷 묶음 뒤 현장음 컷
    by_id = {c["id"]: c for c in clips}
    created = lambda r: np.datetime64(by_id[cid(r)]["created"][:19]) if cid(r) in by_id else None
    runs, cur = [], []
    for r in spine:
        if not live(r):
            cur.append(r)
            continue
        if cur:
            mt = sum(min(float(m["tl"] + m["dur"]), float(c["tl"] + c["dur"])) - max(float(m["tl"]), float(c["tl"]))
                     for c in cur for m in music if m["tl"] < c["tl"] + c["dur"] and c["tl"] < m["tl"] + m["dur"])
            gaps = [float((created(r) - created(c)) / np.timedelta64(1, "m")) for c in cur if created(c) is not None and created(r) is not None]
            runs.append({"t": round(float(cur[0]["tl"]), 1), "n": len(cur), "sec": round(float(sum(c["dur"] for c in cur)), 2),
                         "music": round(mt / float(sum(c["dur"] for c in cur)), 2),
                         "shot_before_main_min": round(float(np.median(gaps)), 1) if gaps else None})
        cur = []
    out["broll_runs"] = {"n": len(runs), "cuts": stats(r["n"] for r in runs), "sec": stats(r["sec"] for r in runs),
                         "with_music": sum(r["music"] >= 0.5 for r in runs),
                         "shot_within_60min_of_main": sum(r["shot_before_main_min"] is not None and abs(r["shot_before_main_min"]) <= 60 for r in runs),
                         "list": runs}
    out["cutaways"] = {"n": len(cuts_v), "dur": stats(r["dur"] for r in cuts_v),
                       "over_live": sum(any(s["tl"] <= c["tl"] < s["tl"] + s["dur"] and live(s) for s in spine) for c in cuts_v)}
    # 전환·페이드·빈 구간
    out["transitions"] = [(round(float(o["tl"]), 2), o["what"]) for o in fx["odd"] if "디졸브" in o["what"] or "전환" in o["what"] or "빈 구간" in o["what"]]
    # 소리: 사용자 음량
    if snap:
        changed = []
        for r, (c_, tl, _, i, _) in zip(spine, ucuts):
            a = next((c["vol"] for c in snap["cuts"] if c["clip_id"] == c_ and abs(c["in"] - i) <= F * 1.5), None)
            u = 0.0 if r["vol"] is None else r["vol"]
            if a is not None and not (u <= MUTED and a <= MUTED) and abs(u - a) > 0.5:
                changed.append({"t": round(tl, 1), "auto": a, "user": u})
        out["volume"] = {"live_cut_db": Counter("0" if r["vol"] is None else f"{r['vol']:g}" for r in spine if live(r)).most_common(6),
                         "changed_from_auto": changed}
    return out, subs, spine


def src_at(t, cuts):
    """타임라인 t → (clip_id, 원본 초). cuts: [(clip, tl, dur, in, rate)]"""
    for c, tl, d, i, r in cuts:
        if tl <= t < tl + d:
            return c, i + (t - tl) * r
    return None, None


def word_sample(subs, spine, clips, n, frame):
    """사용자가 옮긴 자막·안 옮긴 자막 각각 n/2개: 자막 시작 - 그 문구 첫 단어 시작, 자막 끝 - 마지막 단어 끝 (로컬 Whisper 단어 시간).
    단어는 자막 문구의 첫·끝 글자와 맞는 것 중 자막 시각에 가장 가까운 것(앞뒤 문장 단어를 잡지 않게). Whisper 결과는 cache에."""
    import mlx_whisper
    import subs as subs_mod
    by_id = {c["id"]: c for c in clips}
    rng = np.random.default_rng(0)
    norm = lambda s: re.sub(r"[^\w]", "", s)
    pick = []
    for flag in (True, False):
        idx = [i for i, x in enumerate(subs) if x.get("moved") is flag and len(norm(x["text"])) >= 2]
        pick += [(i, flag) for i in rng.choice(idx, min(n // 2, len(idx)), replace=False)]
    cache_p = WS / "cache" / "taste_words.json"
    cache = load_json(cache_p, {})
    rows, unmatched = [], 0
    with tempfile.TemporaryDirectory() as d:
        for i, flag in sorted(pick):
            x = subs[i]
            t0, t1 = float(x["tl"]), float(x["tl"] + x["dur"])
            r = next((r for r in spine if r["tl"] <= x["tl"] < r["tl"] + r["dur"]), None)
            m = re.search(r"clip=(\S+)", (r or {}).get("note") or "")
            if not r or not m or m.group(1) not in by_id:
                continue
            c = by_id[m.group(1)]
            rate = float(r["rate"] or 1)
            src0 = float(r["in"]) + (t0 - float(r["tl"])) * rate
            a, b_ = max(src0 - 2.0, 0), src0 + (t1 - t0) * rate + 1.5
            key = f"{c['id']}|{a:.2f}|{b_:.2f}"
            if key not in cache:
                wav = Path(d) / "a.wav"
                ffmpeg(["-y", "-v", "error", "-ss", f"{a:.3f}", "-t", f"{b_ - a:.3f}", "-i", media(c), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
                res = mlx_whisper.transcribe(str(wav), path_or_hf_repo="mlx-community/whisper-large-v3-turbo", language="ko",
                                             word_timestamps=True, condition_on_previous_text=False, initial_prompt=subs_mod.whisper_prompt())
                cache[key] = [(w["start"], w["end"], w["word"]) for s in res["segments"] for w in s.get("words", [])]
            ws = [(t0 + (a + ws_ - src0) / rate, t0 + (a + we - src0) / rate, norm(w)) for ws_, we, w in cache[key] if norm(w)]
            S = norm(x["text"])
            first = [w for w in ws if w[2][:2] == S[:2] or (len(w[2]) == 1 and w[2] == S[:1])]
            last = [w for w in ws if w[2][-2:] == S[-2:] or (len(w[2]) == 1 and w[2] == S[-1:])]
            if not first or not last:
                unmatched += 1
                continue
            w0 = min(first, key=lambda w: abs(w[0] - t0))
            w1 = min(last, key=lambda w: abs(w[1] - t1))
            rows.append({"t": round(t0, 2), "text": x["text"][:24], "moved": bool(flag), "start_minus_word": round(t0 - w0[0], 2),
                         "end_minus_word": round(t1 - w1[1], 2)})
    cache_p.parent.mkdir(exist_ok=True)
    cache_p.write_text(json.dumps(cache, ensure_ascii=False))
    out = {"unmatched": unmatched}
    for flag, nm in ((True, "moved"), (False, "untouched")):
        s0 = [r["start_minus_word"] for r in rows if r["moved"] is flag]
        s1 = [r["end_minus_word"] for r in rows if r["moved"] is flag]
        out[nm] = {"n": len(s0), "start_minus_first_word": stats(s0) if s0 else None,
                   "start_early_over_0.3s": sum(v < -0.3 for v in s0), "start_late_over_0.3s": sum(v > 0.3 for v in s0),
                   "end_minus_last_word": stats(s1) if s1 else None, "end_linger_over_0.5s": sum(v > 0.5 for v in s1)}
    out["rows"] = rows
    return out


def run_fcp(args):
    e = load_json(WS / "fcp" / "edl_vlog_fcp.json")
    clips = load_json(MANIFEST)["clips"]
    res = {}
    for part in ([e["opening"]] if e.get("opening") else []) + [e]:
        snap = load_json(WS / "fcp" / f"{part['project']}.export.json")
        if snap:
            snap["frame"] = float(Fraction(snap["frame"]))
        name = next(p.get("name") for p in fcpxml_io.load(part["source_fcp"]).iter("project"))
        r, subs, spine = fcp_project(part["source_fcp"], name, snap, clips)
        if args.words and "오프닝" not in part["project"]:
            r["sub_timing_words"] = word_sample(subs, spine, clips, args.words, r["frame"])
        res[part["project"]] = r
    return res


# ---------------------------------------------------------------- film: 사용자가 직접 만든 완성본

W, H = 96, 54


def film_frames(c, cache):
    """프레임마다 (회색 차이, 색 히스토그램 차이, 평균 밝기) + 1초마다 색 통계. cache npz에 저장."""
    if cache.exists():
        return dict(np.load(cache))
    fps = c["fps"]
    p, watch = ffmpeg_stream(["-v", "error", *hwdec(c["codec"]), "-threads", "0", "-i", media(c), "-an", "-sn", "-dn",
                              "-vf", f"scale={W}:{H}", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
    import cv2
    size, prev, prevh = W * H * 3, None, None
    dif, hd, luma, col = [], [], [], []
    n, shown, total = 0, 0, c["duration"] * fps
    try:
        while (buf := p.stdout.read(size * 250)):
            watch.tick()
            k = len(buf) // size
            fr = np.frombuffer(buf[:k * size], np.uint8).reshape(k, H, W, 3)
            g = fr.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
            q = (fr // 32).astype(np.int32)
            idx = q[..., 0] * 64 + q[..., 1] * 8 + q[..., 2]
            h = np.stack([np.bincount(i.ravel(), minlength=512) for i in idx]).astype(np.float32) / (W * H)
            gp = np.concatenate([[prev if prev is not None else g[0]], g[:-1]])
            hp = np.concatenate([[prevh if prevh is not None else h[0]], h[:-1]])
            dif.append(np.abs(g - gp).mean(axis=(1, 2)))
            hd.append(np.abs(h - hp).sum(axis=1))
            luma.append(g.mean(axis=(1, 2)))
            for j in range(k):
                if (n + j) % round(fps) == 0:
                    lab = cv2.cvtColor(fr[j], cv2.COLOR_RGB2LAB).reshape(-1, 3).astype(np.float32)
                    hsv = cv2.cvtColor(fr[j], cv2.COLOR_RGB2HSV).reshape(-1, 3).astype(np.float32)
                    col.append([(n + j) / fps, lab[:, 1].mean() - 128, lab[:, 2].mean() - 128, hsv[:, 1].mean(),
                                g[j].std(), np.percentile(g[j], 2), np.percentile(g[j], 98)])
            prev, prevh = g[-1], h[-1]
            n += k
            if n / total * 100 >= shown + 10:
                shown += 10
                print(f"      … {c['name']} {shown}%", flush=True)
    finally:
        p.stdout.close()
        p.wait()
    if watch.stalled:
        raise SystemExit(f"ffmpeg 멈춤(5분간 출력 없음): {c['name']}")
    data = {"dif": np.concatenate(dif).astype(np.float16), "hd": np.concatenate(hd).astype(np.float16),
            "luma": np.concatenate(luma).astype(np.float16), "col": np.asarray(col, np.float32), "fps": np.float32(fps)}
    cache.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(cache, **data)
    return data


def detect_cuts(d, fps):
    """컷: 색 히스토그램이 크게 바뀌고(>0.6) 회색 차이가 주변(±1초, 중복 프레임 제외) 중앙값의 4배 이상. 0.3초 안 중복은 하나로."""
    dif, hd = d["dif"].astype(np.float32), d["hd"].astype(np.float32)
    w = int(fps)
    nz = np.where(dif > 0.3, dif, np.nan)
    cand = np.where((hd > 0.6) & (dif > 10))[0]
    cuts = []
    for i in cand:
        loc = nz[max(i - w, 0):i + w]
        loc = loc[~np.isnan(loc)]
        if len(loc) > 3 and dif[i] >= 4 * np.median(loc) and (not cuts or i - cuts[-1] > 0.3 * fps):
            cuts.append(int(i))
    return np.array(cuts)


def black_runs(luma, fps):
    blk = luma.astype(np.float32) < 16
    runs, i, n = [], 0, len(blk)
    while i < n:
        if blk[i]:
            j = i
            while j < n and blk[j]:
                j += 1
            if j - i >= 2:
                before = luma[max(i - int(0.7 * fps), 0):i].astype(np.float32)
                fade = len(before) > 3 and before[0] > 40 and np.all(np.diff(before[::max(len(before) // 5, 1)]) <= 2)
                runs.append((round(i / fps, 2), round((j - i) / fps, 2), bool(fade)))
            i = j
        i += 1
    return runs


def audio_rms(c, step=0.4):
    p, watch = ffmpeg_stream(["-v", "error", "-i", media(c), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"])
    hop, out = int(16000 * step), []
    try:
        while (buf := p.stdout.read(hop * 4 * 500)):
            watch.tick()
            y = np.frombuffer(buf[:len(buf) // (hop * 4) * hop * 4], np.float32).reshape(-1, hop)
            out.append(10 * np.log10((y ** 2).mean(axis=1) + 1e-10))
    finally:
        p.stdout.close()
        p.wait()
    return np.concatenate(out)


def run_film(args):
    clips = load_json(MANIFEST)["clips"]
    res, all_cut, all_dlg, all_non = {}, [], [], []
    for c in clips:
        d = film_frames(c, WS / "cache" / f"taste_film_{c['id']}.npz")
        fps = float(d["fps"])
        cuts = detect_cuts(d, fps)
        edges = np.concatenate([[0], cuts, [len(d["dif"])]]) / fps
        shots = np.diff(edges)
        tr = load_json(WS / "transcripts" / f"{c['id']}.json", [])
        speech = [(s["start"], s["end"]) for s in tr]

        def talk(a, b):
            return sum(max(0, min(b, e) - max(a, s)) for s, e in speech) / max(b - a, 1e-6)

        kinds = [talk(a, b) >= 0.5 for a, b in zip(edges[:-1], edges[1:])]
        dlg = [s for s, k in zip(shots, kinds) if k]
        non = [s for s, k in zip(shots, kinds) if not k]
        all_cut += list(shots)
        all_dlg += dlg
        all_non += non
        runs, cur = [], []  # 대사 없는 컷 묶음 → 대사 컷
        for s, k in zip(shots, kinds):
            if not k:
                cur.append(s)
            elif cur:
                runs.append((len(cur), float(sum(cur))))
                cur = []
        col = d["col"]
        rms = audio_rms(c)
        t = np.arange(len(rms)) * 0.4
        in_sp = np.zeros(len(rms), bool)
        for s, e in speech:
            in_sp[(t >= s) & (t < e)] = True
        loud = rms > -60
        res[c["name"]] = {
            "duration": c["duration"], "cuts": int(len(cuts)), "cut_times_sample": [round(float(x / fps), 2) for x in cuts[::max(len(cuts) // 16, 1)]][:16],
            "shot_len": stats(shots), "shot_len_dialogue": stats(dlg), "shot_len_no_dialogue": stats(non),
            "no_dialogue_runs_before_dialogue": {"n": len(runs), "cuts": stats(r[0] for r in runs), "sec": stats(r[1] for r in runs)},
            "black": black_runs(d["luma"], fps),
            "color": {"a_red_green": round(float(np.median(col[:, 1])), 2), "b_yellow_blue": round(float(np.median(col[:, 2])), 2),
                      "saturation": round(float(np.median(col[:, 3])), 1), "luma_std": round(float(np.median(col[:, 4])), 1),
                      "black_p2": round(float(np.median(col[:, 5])), 1), "white_p98": round(float(np.median(col[:, 6])), 1),
                      "sat_p10_p90": [round(float(np.percentile(col[:, 3], q)), 1) for q in (10, 90)]},
            "audio": {"speech_rms_db": round(float(np.median(rms[in_sp & loud])), 1) if (in_sp & loud).any() else None,
                      "non_speech_rms_db": round(float(np.median(rms[~in_sp & loud])), 1) if (~in_sp & loud).any() else None,
                      "speech_share": round(float(in_sp.mean()), 2), "silent_share": round(float((~loud).mean()), 3)},
        }
    res["_all"] = {"shot_len": stats(all_cut), "shot_len_dialogue": stats(all_dlg), "shot_len_no_dialogue": stats(all_non)}
    return res


def run_check(args):
    """컷 검출 확인용 이미지: 검출한 컷 16개(무작위) 앞·뒤 프레임 + 무작위 20초 구간 0.5초 간격(놓친 컷 확인). 읽기만."""
    import cv2
    rng = np.random.default_rng(1)
    for ci, c in enumerate(load_json(MANIFEST)["clips"]):
        cache = WS / "cache" / f"taste_film_{c['id']}.npz"
        if not cache.exists():
            continue
        if args.at:  # 지정 시각들 앞뒤(-1.5, -0.5, 0, +0.5, +1.5초) 프레임 — 검정 구간이 의도한 암전인지 확인용
            ts = [float(x.split(":")[1]) for x in args.at.split(",") if int(x.split(":")[0]) == ci]
            if ts:
                grab = lambda t: np.frombuffer(ffmpeg(["-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", media(c), "-frames:v", "1", "-vf", "scale=256:144",
                                                       "-pix_fmt", "bgr24", "-f", "rawvideo", "-"], binary=True).stdout, np.uint8).reshape(144, 256, 3).copy()
                rows = []
                for t in ts:
                    ims = [grab(t + o) for o in (-1.5, -0.5, 0.05, 0.6, 1.5)]
                    cv2.putText(ims[0], f"{t:.1f}", (5, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
                    rows.append(np.hstack(ims))
                out = WS / "cache" / f"taste_check_at_{ci}.jpg"
                cv2.imwrite(str(out), np.vstack(rows))
                print(out)
            continue
        d = dict(np.load(cache))
        fps = float(d["fps"])
        cuts = detect_cuts(d, fps)
        grab = lambda t: np.frombuffer(ffmpeg(["-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", media(c), "-frames:v", "1", "-vf", "scale=320:180",
                                               "-pix_fmt", "bgr24", "-f", "rawvideo", "-"], binary=True).stdout, np.uint8).reshape(180, 320, 3).copy()
        pairs = [np.hstack([grab((i - 3) / fps), grab((i + 2) / fps)]) for i in sorted(rng.choice(cuts, min(16, len(cuts)), replace=False))]
        for k, im in enumerate(pairs):
            cv2.putText(im, f"{k + 1}", (5, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
        rows = [np.hstack(pairs[i:i + 2]) for i in range(0, len(pairs) - 1, 2)]
        out = WS / "cache" / f"taste_check_cuts_{c['id']}.jpg"
        cv2.imwrite(str(out), np.vstack(rows))
        t0 = float(rng.uniform(60, c["duration"] - 80))
        win = [grab(t0 + 0.5 * k) for k in range(40)]
        for k, im in enumerate(win):
            hit = any(t0 + 0.5 * k - 0.5 < x / fps <= t0 + 0.5 * k for x in cuts)
            cv2.putText(im, f"{t0 + 0.5 * k:.1f}{' CUT' if hit else ''}", (5, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255) if hit else (0, 255, 255), 2)
        out2 = WS / "cache" / f"taste_check_window_{c['id']}.jpg"
        cv2.imwrite(str(out2), np.vstack([np.hstack(win[i:i + 8]) for i in range(0, 40, 8)]))
        print(out, out2, f"(창 {t0:.1f}~{t0 + 20:.1f}초)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["fcp", "film", "check"])
    ap.add_argument("--project")
    ap.add_argument("--at", help="check: '클립번호:초,…' 지정 시각 앞뒤 프레임만")
    ap.add_argument("--words", type=int, default=0, help="fcp: 자막 타이밍을 로컬 Whisper 단어 시간으로 잴 자막 수(표본)")
    args = ap.parse_args()
    use_project()
    if args.mode == "check":
        return run_check(args)
    res = run_fcp(args) if args.mode == "fcp" else run_film(args)
    out = WS / f"취향측정_{args.mode}.json"
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    print(f"→ {out}")


def _selftest():
    s = stats([1, 2, 3, 10])
    assert s["n"] == 4 and s["median"] == 2.5 and s["hist"]["8~15초"] == 1
    d = {"dif": np.r_[np.full(50, 2.0), 40.0, np.full(50, 2.0)], "hd": np.r_[np.zeros(50), 1.2, np.zeros(50)]}
    assert list(detect_cuts(d, 25.0)) == [50]
    luma = np.r_[np.full(30, 100.0), np.linspace(100, 20, 15), np.full(10, 5.0), np.full(20, 100.0)]
    r = black_runs(luma, 25.0)
    assert len(r) == 1 and r[0][1] == 0.4 and r[0][2], r
    cuts = [("a", 0.0, 5.0, 10.0, 1.0), ("b", 5.0, 3.0, 2.0, 0.1)]
    assert src_at(1.0, cuts) == ("a", 11.0) and abs(src_at(6.0, cuts)[1] - 2.1) < 1e-9 and src_at(9, cuts) == (None, None)


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        _selftest()
        print("ok")
    else:
        main()
