"""색: Log → Rec.709 공식 LUT(파일 단위 판정), 카메라 간 색 맞춤(미러리스 기준), '영화 느낌' 룩(강도 0~1).

리뷰본·최종본이 같은 필터 문자열을 쓰도록 여기서만 만든다. 필터 순서: Log LUT → 카메라 맞춤 → 룩.
"""
import hashlib
import json
from datetime import datetime
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from common import LUT_DIR, VIDEO_EXT, WS, duration, ffmpeg

LOOK_DIR = LUT_DIR / "looks"
FONT = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
# 내장 룩. shortcut: 눈으로 맞춘 값. look_compare.jpg를 보고 고르거나 luts/looks/에 LUT를 넣어 쓴다
LOOKS = {
    "warm_film": ("따뜻한 필름톤", "colortemperature=temperature=5000:mix=0.5,colorbalance=rm=0.05:rh=0.04:gm=0.01,"
                  "curves=all='0/0.035 0.25/0.24 0.75/0.77 1/0.97',eq=saturation=1.06"),
    "calm_cine": ("차분한 시네마톤", "eq=saturation=0.82:contrast=0.94,colorbalance=bs=0.035:bm=0.015:rh=0.02,"
                  "curves=all='0/0.03 0.5/0.49 1/0.96'"),
    "teal_orange": ("청록·주황 영화톤", "colorbalance=rs=-0.07:gs=0.01:bs=0.09:rm=0.03:bm=-0.02:rh=0.07:gh=0.01:bh=-0.07,"
                    "eq=saturation=1.08:contrast=1.04"),
    "faded_vintage": ("바랜 빈티지", "curves=r='0/0.07 1/0.96':g='0/0.06 1/0.94':b='0/0.1 1/0.88',"
                      "eq=saturation=0.72,colorbalance=rh=0.035:bh=-0.03"),
}
# 카메라 → 공식 Log LUT 파일 이름 조건: 그룹마다 하나 이상 들어 있어야 함 (소문자, 공백·_·- 무시)
LOG_LUT_KEYS = [
    ("canon", (("canonlog3", "clog3"),), "Canon C-Log3"),
    ("action", (("action5",), ("dlogm",)), "DJI Osmo Action 5 Pro D-Log M"),
    ("pocket", (("pocket3",), ("dlogm",)), "DJI Osmo Pocket 3 D-Log M"),
]
MATCH_FILE = WS / "color_match.json"  # 프로젝트 폴더마다 따로 (workspace/{프로젝트}/color_match.json)
CLIP_NORM_FILE = WS / "clip_color_norm.json"  # 클립별 자동 노출·하이라이트·채도·화이트밸런스 통일 보정값
REF_CHECK = "color_ref_check.jpg"   # 새 프로젝트 스캔 직후 '색 기준' 고르기용 비교 이미지
REFERENCE = "canon"  # 기본: 미러리스를 기준으로 다른 카메라를 맞춘다 (프로젝트 카메라설정.txt의 '색 기준'이 우선)
SETTINGS_NAME = "카메라설정.txt"  # workspace/{프로젝트}/ — 이 프로젝트에만 적용
KIND_WORDS = {"액션": "action", "action": "action", "포켓": "pocket", "pocket": "pocket", "캐논": "canon", "canon": "canon",
              "미러리스": "canon", "r8": "canon", "eos": "canon"}
GAMUT_WORDS = {"bt709": "bt709", "bt2020": "bt2020", "cinemagamut": "cinemagamut"}


def settings(ws=None):
    """workspace/{프로젝트}/카메라설정.txt → {키: 값}. 한 줄에 '키 = 값', #은 주석. 예) R8 색공간 = BT.709 / 색 기준 = 액션5"""
    path = (ws or WS) / SETTINGS_NAME
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            k, eq, v = line.split("#", 1)[0].partition("=")
            if eq and k.strip() and v.strip():
                out[k.strip()] = v.strip()
    return out


def kind_of(name):
    """'액션5', 'R8', '미러리스' 같은 이름 → camera_kind 값 (모르면 None)."""
    n = _norm(name)
    return next((k for w, k in KIND_WORDS.items() if w in n), None)


def reference(ws=None):
    """색 기준 카메라: 카메라설정.txt '색 기준' > 기본(미러리스)."""
    v = settings(ws).get("색 기준") or settings(ws).get("색기준")
    return kind_of(v) if v and kind_of(v) else REFERENCE


def _norm(s):
    return "".join(ch for ch in s.lower() if ch.isalnum())


def camera_kind(c):
    """'canon' | 'action' | 'pocket' | 'dji' | 'unknown' (모델명 > 제조사)."""
    blob = _norm(f"{c.get('camera', '')} {c.get('model', '')}")
    for k in ("pocket", "action", "canon"):
        if k in blob:
            return k
    return "dji" if "dji" in blob else "unknown"


# 캐논 C-Log3의 색 영역: 파일의 colr(nclx) 원색 값. 실측(오키나와 R8): C-Log3 파일이 bt709로 기록됨 →
# CinemaGamut LUT를 쓰면 채도가 약 40% 과함(tools/log_gamut_check.py). Cinema Gamut은 nclx에 코드가 없어 그 밖의 값으로 봄
CANON_GAMUT = {"bt709": "bt709", "bt2020": "bt2020"}


def canon_gamut(c):
    """캐논 C-Log3 색 영역: 카메라설정.txt의 '<카메라> 색공간'(예: R8 색공간 = BT.709) > 파일의 colr 원색 값."""
    cam = _norm(f"{c.get('camera', '')} {c.get('model', '')}")
    for k, v in settings().items():
        name = k.replace(" ", "")
        if name.endswith("색공간") and _norm(name[:-3]) and _norm(name[:-3]) in cam and _norm(v) in GAMUT_WORDS:
            return GAMUT_WORDS[_norm(v)]
    return CANON_GAMUT.get(c.get("color_primaries") or "", "cinemagamut")


def is_hlg(c):
    """HLG/HDR(arib-std-b67, smpte2084) 클립인지 판정 — Log와 배타적."""
    return c.get("color_transfer") in ("arib-std-b67", "smpte2084") or bool(c.get("is_hlg"))


def hlg_filter(c):
    """HLG(arib-std-b67 / BT.2020) 클립을 표준 Rec.709 SDR 톤·채도로 자연스럽게 변환하는 필터."""
    if not is_hlg(c):
        return None
    # HLG 곡선의 들뜬 하이라이트·상부 미드톤을 부드럽게 눌러주고 BT.2020→BT.709 색역 차이로 빠진 채도를 복원
    return "curves=all='0/0 0.25/0.24 0.55/0.50 0.80/0.73 1/0.93',eq=saturation=1.28:contrast=1.05"


def log_lut(c, luts=None):
    """이 파일이 Log면 카메라(캐논은 색 영역까지)에 맞는 공식 LUT 경로, 아니면(또는 맞는 LUT가 없으면) None."""
    if not c.get("is_log") or is_hlg(c):
        return None
    luts = sorted(LUT_DIR.glob("*.cube")) if luts is None else luts
    kind = camera_kind(c)
    for k, groups, _ in LOG_LUT_KEYS:
        if k == kind:
            ok = [l for l in luts if all(any(w in _norm(l.stem) for w in g) for g in groups)]
            if k == "canon":  # 파일 이름 앞부분(입력 색 영역)이 맞아야 함: CinemaGamut_CanonLog3-to-BT709 / BT709_CanonLog3-to-BT709
                ok = [l for l in ok if _norm(l.stem).split("canonlog3")[0].startswith(canon_gamut(c))]
            return ok[0] if ok else None
    return None


def needed_lut(c):
    """Log인데 맞는 LUT가 없을 때 필요한 파일 설명 (있으면 None)."""
    if not c.get("is_log") or log_lut(c):
        return None
    kind = camera_kind(c)
    if kind == "canon":
        g = {"bt709": "BT709", "bt2020": "BT2020", "cinemagamut": "CinemaGamut"}[canon_gamut(c)]
        return f"캐논 공식 LUT '{g}_CanonLog3-to-BT709_…cube' (입력 색 영역 {g}, C-Log3 → BT.709)"
    name = next((n for k, _, n in LOG_LUT_KEYS if k == kind), None)
    return f"{name} → Rec.709 공식 LUT" if name else f"이 카메라({c.get('camera')} {c.get('model')})의 Log → Rec.709 LUT"


def log_black(c):
    """이 카메라 Log 방식의 검정 위치(8bit) — 공식 LUT에서 읽음. 캐논은 색 영역과 무관(C-Log3 곡선 같음). LUT가 없으면 None."""
    lut = log_lut({**c, "is_log": True})
    if lut is None and camera_kind(c) == "canon":
        lut = next((l for l in sorted(LUT_DIR.glob("*.cube")) if "canonlog3" in _norm(l.stem)), None)
    return lut_levels(lut) if lut else None


_levels = {}


def lut_levels(lut):
    """Log LUT의 회색 축에서 출력이 검정(2%)을 넘기 시작하는 입력 밝기(8bit) — 그 Log 방식의 검정 위치.
    실측: 캐논 C-Log3 34, DJI D-Log M 20. 화면으로 Log를 추정할 때 기준으로 씀."""
    if lut not in _levels:
        size, rows = None, []
        for line in Path(lut).read_text(errors="ignore").splitlines():
            t = line.split()
            if t and t[0] == "LUT_3D_SIZE":
                size = int(t[1])
            elif len(t) == 3 and t[0][0] in "0123456789.-":
                rows.append([float(v) for v in t])
        cube = np.array(rows).reshape(size, size, size, 3)
        gray = np.array([cube[i, i, i].mean() for i in range(size)])
        x = np.linspace(0, 1, 1024)
        y = np.interp(x, np.linspace(0, 1, size), gray)
        _levels[lut] = round(float(x[np.argmax(y > 0.02)]) * 255)
    return _levels[lut]


def lut_table(clips, luts=None):
    """[(카메라, 파일 수, Log 파일 수(판정 근거), 쓸 LUT)] — 리포트용."""
    luts = sorted(LUT_DIR.glob("*.cube")) if luts is None else luts
    rows = {}
    for c in clips:
        k = camera_kind(c)
        r = rows.setdefault(k, {"n": 0, "log": 0, "meta": 0, "lut": set()})
        r["n"] += 1
        if c.get("is_log"):
            r["log"] += 1
            r["meta"] += c.get("log_source") == "meta"
            l = log_lut(c, luts)
            r["lut"].add(l.name if l else f"**없음 — 필요: {needed_lut(c)}**")
    return [(k, r["n"], f"{r['log']} (메타데이터 {r['meta']}, 그 밖 {r['log'] - r['meta']})",
             ", ".join(sorted(r["lut"])) or "-") for k, r in rows.items()]


def look_names():
    return list(LOOKS) + [p.stem for p in sorted(LOOK_DIR.glob("*.cube"))]


def look_filter(name, strength, tag="0"):
    """룩 필터(강도 0~1). 원본과 섞어 강도를 조절: split → 룩 → blend. tag: 한 그래프 안에서 라벨이 겹치지 않게."""
    if not name or name == "none" or strength <= 0:
        return None
    if name in LOOKS:
        f = LOOKS[name][1]
    elif Path(str(name)).suffix.lower() == ".cube" and Path(str(name)).exists():
        f = f"lut3d=file='{Path(str(name))}'"
    elif (LOOK_DIR / f"{name}.cube").exists():
        f = f"lut3d=file='{LOOK_DIR / name}.cube'"
    else:
        raise SystemExit(f"알 수 없는 룩: {name} (가능: {', '.join(look_names())})")
    if strength >= 1:
        return f
    return (f"split[lo{tag}][lk{tag}];[lk{tag}]{f}[lf{tag}];[lf{tag}][lo{tag}]"
            f"blend=all_mode=normal:all_opacity={strength:.3f}")


def has_custom_lut(fc):
    """FCP 색보정 효과 목록에 사용자 정의 LUT가 있으면 True (파이프라인 Log LUT 중복 적용 방지)."""
    if not fc:
        return False
    return any("LUT" in e.upper() for e in fc.get("effects", []))


def fcp_filter(fc):
    """A-01: Final Cut 색보정 파라미터(색상 조절·색상 휠·색상 커브) → ffmpeg 필터 문자열."""
    if not fc or not fc.get("values"):
        return None
    v = fc["values"]

    def num(*keys, default=0.0):
        for k in keys:
            if k in v:
                try:
                    return float(str(v[k]).split()[0])
                except ValueError:
                    pass
        return default

    parts = []
    # 1. 블랙 포인트 / 그림자 / 하이라이트 톤 커브
    bp = np.clip(num("블랙 포인트", "Black Point") / 400.0, -0.12, 0.12)
    sh = np.clip(num("그림자", "Shadows") / 300.0, -0.18, 0.18)
    hi = np.clip(num("하이라이트", "Highlights") / 300.0, -0.18, 0.18)
    if abs(bp) > 1e-3 or abs(sh) > 1e-3 or abs(hi) > 1e-3:
        y0 = float(np.clip(-bp, 0.0, 0.15))
        y25 = float(np.clip(0.25 + sh * 0.55 - bp * 0.3, 0.05, 0.48))
        y75 = float(np.clip(0.75 + hi * 0.55, 0.52, 0.95))
        y1 = float(np.clip(1.0 + min(hi * 0.3, 0.0), 0.85, 1.0))
        parts.append(f"curves=all='0/{y0:.3f} 0.25/{y25:.3f} 0.75/{y75:.3f} 1/{y1:.3f}'")
    # 2. 노출 / 밝기 / 대비 / 채도
    exp = num("노출", "Exposure") / 250.0
    bri = num("밝기", "Brightness") / 350.0
    b_val = float(np.clip(exp + bri, -0.35, 0.35))
    c_val = float(np.clip(1.0 + num("대비", "Contrast") / 150.0, 0.6, 1.5))
    s_val = float(np.clip(1.0 + num("채도", "Saturation") / 100.0, 0.0, 2.0))
    if abs(b_val) > 1e-3 or abs(c_val - 1.0) > 1e-3 or abs(s_val - 1.0) > 1e-3:
        parts.append(f"eq=brightness={b_val:.4f}:contrast={c_val:.4f}:saturation={s_val:.4f}")
    # 3. 색상 휠 따뜻함(Warmth) · 색조(Tint)
    sw = np.clip(num("그림자 따뜻함", "Shadows Warmth") / 50.0, -0.3, 0.3)
    st = np.clip(num("그림자 색조", "Shadows Tint") / 50.0, -0.3, 0.3)
    mw = np.clip(num("미드톤 따뜻함", "Midtones Warmth") / 50.0, -0.3, 0.3)
    mt = np.clip(num("미드톤 색조", "Midtones Tint") / 50.0, -0.3, 0.3)
    hw = np.clip(num("하이라이트 따뜻함", "Highlights Warmth") / 50.0, -0.3, 0.3)
    ht = np.clip(num("하이라이트 색조", "Highlights Tint") / 50.0, -0.3, 0.3)
    if any(abs(x) > 1e-3 for x in (sw, st, mw, mt, hw, ht)):
        parts.append(f"colorbalance=rs={sw:.3f}:gs={-st * 0.5:.3f}:bs={-sw:.3f}"
                     f":rm={mw:.3f}:gm={-mt * 0.5:.3f}:bm={-mw:.3f}"
                     f":rh={hw:.3f}:gh={-ht * 0.5:.3f}:bh={-hw:.3f}")
    # 4. 색온도 (FCP 기본값 5000K)
    temp = num("온도", "Temperature", default=5000.0)
    if 2000 <= temp <= 10000 and abs(temp - 5000.0) >= 100:
        parts.append(f"colortemperature=temperature={temp:.0f}:mix=0.4")
    return ",".join(parts) if parts else None


def ref_config(edl=None, ws=None):
    """EDL 'color_ref' 또는 카메라설정.txt '색감 레퍼런스'/'레퍼런스' → {'path': Path, 'strength': float, 'start': float, 'end': float} 또는 None."""
    cfg = (edl or {}).get("color_ref")
    s = settings(ws)
    if not cfg:
        p = s.get("색감 레퍼런스") or s.get("색감레퍼런스") or s.get("레퍼런스") or s.get("레퍼런스영상")
        if p:
            cfg = {"path": p, "strength": float(s.get("색감 강도") or s.get("색감강도") or 0.85)}
    if not cfg:
        return None
    if isinstance(cfg, (str, Path)):
        cfg = {"path": str(cfg), "strength": 0.85}
    p = Path(cfg["path"]).expanduser()
    if not p.is_absolute() and (ws or WS) and ((ws or WS) / p).exists():
        p = (ws or WS) / p
    return {"path": p, "strength": float(cfg.get("strength", 0.85)),
            "start": float(cfg.get("start", 0.0)), "end": float(cfg["end"]) if cfg.get("end") else None}


def _sample_rgb_stats(path, start=0.0, end=None, n_samples=20):
    """영상 또는 이미지 파일에서 표본 프레임들을 읽어 채널별 분위수(Q)와 채도 중앙값을 계산."""
    path = Path(path)
    if not path.exists():
        raise SystemExit(f"색감 레퍼런스 파일 없음: {path}")
    qs = [2, 10, 25, 50, 75, 90, 98]
    if path.suffix.lower() not in VIDEO_EXT:
        img = np.asarray(Image.open(path).convert("RGB").resize((160, 90)), np.float32) / 255.0
        frames = img[None, ...]
    else:
        dur = duration(path)
        t0 = max(0.0, float(start or 0.0))
        t1 = min(dur, float(end)) if end else dur
        span = max(t1 - t0, 0.5)
        times = np.linspace(t0 + span * 0.05, t0 + span * 0.95, min(n_samples, max(1, int(span * 2))))
        arrs = []
        for t in times:
            r = ffmpeg(["-v", "error", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1",
                        "-vf", "scale=160:90", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], binary=True, check=False)
            if len(r.stdout) == 160 * 90 * 3:
                arrs.append(np.frombuffer(r.stdout, np.uint8).reshape(90, 160, 3).astype(np.float32) / 255.0)
        if not arrs:
            raise SystemExit(f"색감 레퍼런스에서 프레임을 읽지 못함: {path}")
        frames = np.stack(arrs)
    flat = frames.reshape(-1, 3)
    luma = flat @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    valid = (luma > 0.02) & (luma < 0.98)
    pix = flat[valid] if valid.sum() > 200 else flat
    rgb_q = [[round(float(np.percentile(pix[:, c], q)), 4) for q in qs] for c in range(3)]
    mx = pix.max(axis=1)
    mn = pix.min(axis=1)
    sat = float(np.median(np.where(mx > 1e-3, (mx - mn) / np.maximum(mx, 1e-3), 0.0)))
    return {"rgb_q": rgb_q, "sat": round(sat, 4), "qs": qs}


def ref_lut(ref_cfg, clips=None, thumbs_dir=None, ws=None):
    """목표 6번: 특정 레퍼런스 영상(또는 이미지)의 색감·명암·채도를 따라가는 3D .cube LUT 생성 후 경로 반환.
    생성된 .cube는 workspace/{프로젝트}/cache/에 캐시되어 ffmpeg lut3d 및 Final Cut Custom LUT로 바로 쓸 수 있다."""
    if not ref_cfg:
        return None
    ws = ws or WS
    cache_dir = ws / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    p = Path(ref_cfg["path"])
    st = p.stat() if p.exists() else None
    key = hashlib.sha1(f"{p}:{st.st_size if st else 0}:{int(st.st_mtime) if st else 0}:{ref_cfg.get('start')}:{ref_cfg.get('end')}".encode()).hexdigest()[:10]
    cube_path = cache_dir / f"ref_look_{p.stem}_{key}.cube"
    if cube_path.exists():
        return cube_path
    target = _sample_rgb_stats(p, ref_cfg.get("start", 0.0), ref_cfg.get("end"))
    # 프로젝트 기본 썸네일이 있으면 프로젝트 평균 분포를 출발점으로, 없으면 표준 중립 분포를 출발점으로
    thumbs_dir = thumbs_dir or ws / "thumbs"
    src_pix = []
    for c in (clips or [])[:15]:
        for f in sorted((thumbs_dir / c["id"]).glob("*.jpg"))[::10][:4]:
            im = np.asarray(_graded(c, f).resize((80, 45)), np.float32) / 255.0
            src_pix.append(im.reshape(-1, 3))
    qs = target["qs"]
    if src_pix:
        sp = np.concatenate(src_pix, axis=0)
        src_q = [[float(np.percentile(sp[:, c], q)) for q in qs] for c in range(3)]
        mx, mn = sp.max(axis=1), sp.min(axis=1)
        src_sat = float(np.median(np.where(mx > 1e-3, (mx - mn) / np.maximum(mx, 1e-3), 0.0)))
    else:
        src_q = [[q / 100.0 for q in qs] for _ in range(3)]
        src_sat = 0.28
    sat_ratio = float(np.clip(target["sat"] / max(src_sat, 0.05), 0.7, 1.35))
    size = 17
    grid = np.linspace(0.0, 1.0, size)
    # 단조 증가 보간점으로 채널별 커브 매핑 + 채도 비율 반영
    mapped = []
    for c in range(3):
        xk = np.array([0.0] + src_q[c] + [1.0])
        yk = np.array([0.0] + [0.65 * t + 0.35 * s for s, t in zip(src_q[c], target["rgb_q"][c])] + [1.0])
        xk = np.maximum.accumulate(xk + np.linspace(0, 1e-4, len(xk)))
        yk = np.clip(np.maximum.accumulate(yk), 0.0, 1.0)
        mapped.append(np.interp(grid, xk, yk))
    lines = [f"TITLE \"Reference Look {p.stem}\"", f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0.0 0.0 0.0", "DOMAIN_MAX 1.0 1.0 1.0"]
    for b_i in range(size):
        for g_i in range(size):
            for r_i in range(size):
                rgb = np.array([mapped[0][r_i], mapped[1][g_i], mapped[2][b_i]])
                lum = float(rgb @ np.array([0.2126, 0.7152, 0.0722]))
                rgb = np.clip(lum + (rgb - lum) * sat_ratio, 0.0, 1.0)
                lines.append(f"{rgb[0]:.6f} {rgb[1]:.6f} {rgb[2]:.6f}")
    cube_path.write_text("\n".join(lines) + "\n")
    return cube_path


def match_filter(c):
    """카메라 간 색 맞춤 보정(기준 카메라에 맞춤). color_match.json이 없거나 기준 카메라면 None."""
    m = json.loads(MATCH_FILE.read_text()) if MATCH_FILE.exists() else {}
    g = m.get(camera_kind(c))
    return _match_str(g) if g else None


def _match_str(g):
    return (f"colorchannelmixer=rr={g['r']:.4f}:gg={g['g']:.4f}:bb={g['b']:.4f},"
            f"eq=brightness={g['brightness']:.4f}:saturation={g['saturation']:.4f}")


def clip_norm_filter(c):
    """클립별 자동 노출·하이라이트 롤오프·채도·화이트밸런스 통일 보정 필터."""
    if not CLIP_NORM_FILE.exists():
        return None
    try:
        norms = json.loads(CLIP_NORM_FILE.read_text())
    except Exception:
        return None
    g = norms.get(c.get("id"))
    if not g:
        return None
    parts = []
    hi = float(g.get("hi_pull", 0.0))
    if hi > 0.005:
        parts.append(f"curves=all='0/0 0.50/0.50 0.80/{0.80 - hi:.3f} 1/{1.0 - hi * 0.85:.3f}'")
    r, b = float(g.get("r", 1.0)), float(g.get("b", 1.0))
    if abs(r - 1.0) > 0.008 or abs(b - 1.0) > 0.008:
        parts.append(f"colorchannelmixer=rr={r:.4f}:gg=1.0000:bb={b:.4f}")
    bri, sat = float(g.get("brightness", 0.0)), float(g.get("saturation", 1.0))
    if abs(bri) > 0.006 or abs(sat - 1.0) > 0.015:
        parts.append(f"eq=brightness={bri:.4f}:saturation={sat:.4f}")
    return ",".join(parts) if parts else None


def chain(c, look=None, strength=0.0, tag="0", fcp_color=None):
    """한 클립의 색 필터 목록 (filtergraph 조각).
    A-01: fcp_color가 있는 컷은 카메라 Log LUT(FCP에서 커스텀 LUT를 안 넣었을 때) + FCP 색보정 값을 반영하고 자동 룩은 덧씌우지 않는다."""
    out = []
    lut = None if has_custom_lut(fcp_color) else log_lut(c)
    if lut:
        out.append(f"lut3d=file='{lut}'")
    elif not has_custom_lut(fcp_color):
        hf = hlg_filter(c)
        if hf:
            out.append(hf)
    m = match_filter(c)
    if m:
        out.append(m)
    if fcp_color:
        ff = fcp_filter(fcp_color)
        if ff:
            out.append(ff)
        return out
    cn = clip_norm_filter(c)
    if cn:
        out.append(cn)
    lf = look_filter(look, strength, tag)
    if lf:
        out.append(lf)
    return out


def _stats(img):
    a = np.asarray(img.convert("RGB"), np.float32) / 255
    hsv = np.asarray(img.convert("HSV"), np.float32) / 255
    return a.reshape(-1, 3).mean(0), float(a.mean()), float(hsv[..., 1].mean())


def _clip_stats(img):
    a = np.asarray(img.convert("RGB"), np.float32) / 255
    hsv = np.asarray(img.convert("HSV"), np.float32) / 255
    luma = a @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    return a.reshape(-1, 3).mean(0), float(luma.mean()), float(np.percentile(luma, 95)), float(hsv[..., 1].mean())


def clip_norm_gains(clips, cam_gains=None, thumbs_dir=None):
    """프로젝트 내 모든 클립의 노출·하이라이트·채도·화이트밸런스를 프로젝트 중앙값 기준으로 자동 통일."""
    thumbs_dir = thumbs_dir or WS / "thumbs"
    cam_gains = cam_gains or {}
    cstats = {}
    for c in clips:
        files = sorted((thumbs_dir / c["id"]).glob("*.jpg"))
        if not files:
            continue
        files = files[::max(1, len(files) // 10)][:10]
        acc = [_clip_stats(_graded(c, f, cam_gains.get(camera_kind(c)))) for f in files]
        cstats[c["id"]] = (
            np.mean([x[0] for x in acc], 0),
            float(np.mean([x[1] for x in acc])),
            float(np.max([x[2] for x in acc])),
            float(np.mean([x[3] for x in acc])),
        )
    if not cstats:
        return {}
    ref_rgb = np.median([v[0] for v in cstats.values()], axis=0)
    ref_y = float(np.clip(np.median([v[1] for v in cstats.values()]), 0.43, 0.49))
    ref_s = float(np.clip(np.median([v[3] for v in cstats.values()]), 0.16, 0.23))
    out = {}
    for cid, (rgb, y, p95, s) in cstats.items():
        gains = (ref_rgb / max(ref_rgb[1], 1e-3)) / (rgb / max(rgb[1], 1e-3))
        r = float(np.clip(1.0 + (gains[0] - 1.0) * 0.55, 0.93, 1.07))
        b = float(np.clip(1.0 + (gains[2] - 1.0) * 0.55, 0.93, 1.07))
        bri = float(np.clip((ref_y - y) * 0.65, -0.08, 0.08))
        sat = float(np.clip((ref_s / max(s, 1e-3)) ** 0.65, 0.85, 1.28))
        eff_p95 = p95 + max(bri, 0.0)
        hi_pull = float(np.clip((eff_p95 - 0.85) * 0.45, 0.0, 0.08)) if eff_p95 > 0.86 else 0.0
        out[cid] = {
            "r": round(r, 4), "g": 1.0, "b": round(b, 4),
            "brightness": round(bri, 4), "saturation": round(sat, 4),
            "hi_pull": round(hi_pull, 4),
        }
    return out


def camera_match(clips, thumbs_dir=None, max_thumbs=60):
    """기준 카메라(reference())에 맞추는 보정값을 계산해 color_match.json 및 clip_color_norm.json에 저장."""
    out = match_gains(clips, reference(), thumbs_dir, max_thumbs)
    MATCH_FILE.write_text(json.dumps(out, indent=1))
    cnorm = clip_norm_gains(clips, out, thumbs_dir)
    CLIP_NORM_FILE.write_text(json.dumps(cnorm, indent=1))
    return out


def _graded(c, f, g=None):
    """썸네일 f → Log면 LUT(또는 HLG면 톤매핑), g(보정값)가 있으면 카메라 맞춤까지 입힌 PIL 이미지."""
    base = [f"lut3d=file='{log_lut(c)}'"] if log_lut(c) else ([hlg_filter(c)] if hlg_filter(c) else [])
    vf = base + ([_match_str(g)] if g else [])
    if not vf:
        return Image.open(f).convert("RGB")
    r = ffmpeg(["-v", "error", "-i", str(f), "-vf", ",".join(vf), "-f", "image2pipe", "-vcodec", "png", "-"], binary=True)
    return Image.open(BytesIO(r.stdout)).convert("RGB")


def match_gains(clips, ref, thumbs_dir=None, max_thumbs=60):
    """카메라별 썸네일 통계(LUT 적용 뒤)로 ref 카메라에 맞추는 보정값 {카메라: 보정} (저장 안 함).
    shortcut: 장면이 달라도 평균을 비교(그레이 월드). 보정은 작게 제한. 같은 순간을 찍은 컷 기준 비교는 멀티캠 싱크 이후."""
    thumbs_dir = thumbs_dir or WS / "thumbs"
    by = {}
    for c in clips:
        files = sorted((thumbs_dir / c["id"]).glob("*.jpg"))
        files = files[::max(1, len(files) // 20)]
        by.setdefault(camera_kind(c), []).extend((c, f) for f in files)
    if ref not in by or len(by) < 2:
        return {}
    stats = {}
    for kind, items in by.items():
        acc = []
        for c, f in items[:max_thumbs]:
            acc.append(_stats(_graded(c, f)))  # Log 썸네일은 LUT를 먼저 입혀서 비교
        rgb = np.mean([a[0] for a in acc], 0)
        stats[kind] = (rgb, float(np.mean([a[1] for a in acc])), float(np.mean([a[2] for a in acc])))
    ref_rgb, ref_y, ref_s = stats[ref]
    out = {}
    for kind, (rgb, y, s) in stats.items():
        if kind == ref:
            continue
        gains = (ref_rgb / ref_rgb[1]) / (rgb / rgb[1])  # 녹색 기준 화이트밸런스 비율
        out[kind] = {"r": float(np.clip(gains[0], 0.9, 1.1)), "g": 1.0, "b": float(np.clip(gains[2], 0.9, 1.1)),
                     "brightness": float(np.clip(ref_y - y, -0.06, 0.06)), "saturation": float(np.clip(ref_s / max(s, 1e-3), 0.85, 1.2))}
    return out


def ref_check(clips, out_path, thumbs_dir=None, pairs=3):
    """새 프로젝트 스캔 직후: 미러리스와 다른 카메라(액션5 등)가 같이 있고 카메라설정.txt에 '색 기준'이 없으면,
    촬영 시각이 가장 가까운 두 카메라 썸네일 쌍을 '미러리스 기준' / '<다른 카메라> 기준'으로 맞춰 나란히 → 경로 (해당 없으면 None)."""
    thumbs_dir = thumbs_dir or WS / "thumbs"
    if settings().get("색 기준") or settings().get("색기준"):
        return None
    shots = {}
    for c in clips:
        try:
            t0 = datetime.fromisoformat(c.get("time") or c["created"]).timestamp()
        except (KeyError, ValueError):
            continue
        for f in sorted((thumbs_dir / c["id"]).glob("*.jpg"))[::8]:
            shots.setdefault(camera_kind(c), []).append((t0 + int(f.stem) / 100, c, f))
    other = next((k for k in shots if k not in ("canon", "unknown")), None)
    if "canon" not in shots or other is None:
        return None
    near = sorted((min(((abs(t - u), (c, f, oc, of)) for u, oc, of in shots[other]), key=lambda x: x[0])
                   for t, c, f in shots["canon"]), key=lambda x: x[0])  # 미러리스 컷마다 가장 가까운 다른 카메라 컷
    picked, seen = [], set()
    for _, (c, f, oc, of) in near:  # 양쪽 모두 서로 다른 클립으로 몇 쌍
        if not {c["id"], oc["id"]} & seen:
            seen |= {c["id"], oc["id"]}
            picked.append((c, f, oc, of))
        if len(picked) == pairs:
            break
    to_canon, to_other = match_gains(clips, "canon", thumbs_dir), match_gains(clips, other, thumbs_dir)
    w, h, pad, head = 400, 225, 6, 34
    font = ImageFont.truetype(FONT, 20)
    sheet = Image.new("RGB", (pad + 4 * (w + pad) + pad, head * 2 + len(picked) * (h + head)), (24, 24, 24))
    d = ImageDraw.Draw(sheet)
    name = {"action": "액션5", "pocket": "포켓3"}.get(other, other)
    d.text((pad, 6), "A. 미러리스 기준 (액션 쪽을 미러리스에 맞춤)", fill=(255, 220, 120), font=font)
    d.text((2 * pad + 2 * (w + pad), 6), f"B. {name} 기준 (미러리스 쪽을 {name}에 맞춤)", fill=(255, 220, 120), font=font)
    for i, (c, f, oc, of) in enumerate(picked):
        y = head * 2 + i * (h + head)
        cells = [_graded(c, f), _graded(oc, of, to_canon.get(other)), _graded(c, f, to_other.get("canon")), _graded(oc, of)]
        for j, img in enumerate(cells):
            x = pad + j * (w + pad) + (pad if j >= 2 else 0)
            sheet.paste(img.resize((w, h)), (x, y))
            d.text((x, y - 26), ("미러리스 " + c["name"] if j % 2 == 0 else f"{name} " + oc["name"])[:34],
                   fill=(200, 200, 200), font=font)
    sheet.save(out_path, quality=88)
    return out_path


COMPARE_STRENGTH = 0.7  # 비교 이미지는 차이가 잘 보이게 이 강도로 (실제 적용 강도는 라벨에 표시)


def look_compare(frames, out_path, strength, current=None):
    """frames: [(라벨, 원본 프레임 PNG 경로)] (Log LUT·카메라 맞춤까지 적용된 것). 행=룩, 열=장면 비교 이미지.
    strength: 비교에 쓸 강도, current: (지금 설정된 룩 이름, 강도) → 표시용."""
    names = ["none"] + look_names()
    cell_w, cell_h, pad, head = 480, 270, 6, 34
    font = ImageFont.truetype(FONT, 20)
    rows = []
    for name in names:
        row = []
        for _, png in frames:
            f = look_filter(name, strength)
            if f is None:
                img = Image.open(png).convert("RGB")
            else:
                r = ffmpeg(["-v", "error", "-i", str(png), "-filter_complex", f"[0:v]{f}",
                            "-f", "image2pipe", "-vcodec", "png", "-"], binary=True, check=False)
                if r.returncode:
                    raise SystemExit(f"룩 적용 실패 {name}: {r.stderr.decode()[-300:]}")
                img = Image.open(BytesIO(r.stdout)).convert("RGB")
            row.append(img.resize((cell_w, cell_h)))
        rows.append((name, row))
    W = pad + len(frames) * (cell_w + pad)
    H = head + len(rows) * (cell_h + head + pad)
    sheet = Image.new("RGB", (W + 220, H), (24, 24, 24))
    d = ImageDraw.Draw(sheet)
    for j, (label, _) in enumerate(frames):
        d.text((220 + pad + j * (cell_w + pad), 6), label, fill=(220, 220, 220), font=font)
    for i, (name, row) in enumerate(rows):
        y = head + i * (cell_h + head + pad)
        title = "원본(룩 없음)" if name == "none" else f"{name}\n{LOOKS[name][0] if name in LOOKS else 'luts/looks'}"
        if current and name == current[0]:
            title += f"\n← 현재 설정 {round(current[1] * 100)}%"
        d.text((10, y + cell_h // 2 - 20), title, fill=(255, 255, 255), font=font)
        for j, img in enumerate(row):
            sheet.paste(img, (220 + pad + j * (cell_w + pad), y))
        d.text((220 + pad, y + cell_h + 4), f"비교용 강도 {round(strength * 100)}%" if name != "none" else "",
               fill=(160, 160, 160), font=font)
    sheet.save(out_path, quality=90)
    return out_path


def log_check(rows, out_path):
    """rows: [(라벨, 썸네일, Log LUT 또는 None)] → 행마다 '원본 | LUT 적용' 비교 이미지. 원본이 자연스러우면 일반, LUT 쪽이 자연스러우면 log."""
    cell_w, cell_h, pad, head = 480, 270, 6, 30
    font = ImageFont.truetype(FONT, 18)
    sheet = Image.new("RGB", (pad + 2 * (cell_w + pad), head + len(rows) * (cell_h + head + pad)), (24, 24, 24))
    d = ImageDraw.Draw(sheet)
    d.text((pad, 6), "원본 그대로 (일반으로 처리할 때)", fill=(220, 220, 220), font=font)
    d.text((2 * pad + cell_w, 6), "Log LUT 적용 (log로 처리할 때)", fill=(220, 220, 220), font=font)
    for i, (label, thumb, lut) in enumerate(rows):
        y = head + i * (cell_h + head + pad)
        d.text((pad, y), label, fill=(255, 220, 120), font=font)
        sheet.paste(Image.open(thumb).convert("RGB").resize((cell_w, cell_h)), (pad, y + head - 6))
        if lut:
            r = ffmpeg(["-v", "error", "-i", str(thumb), "-vf", f"lut3d=file='{lut}'", "-f", "image2pipe",
                        "-vcodec", "png", "-"], binary=True)
            img = Image.open(BytesIO(r.stdout)).convert("RGB").resize((cell_w, cell_h))
            sheet.paste(img, (2 * pad + cell_w, y + head - 6))
        else:
            d.text((2 * pad + cell_w + 20, y + cell_h // 2), "이 카메라에 맞는 LUT 없음 (luts/)", fill=(200, 120, 120), font=font)
    sheet.save(out_path, quality=88)
    return out_path
