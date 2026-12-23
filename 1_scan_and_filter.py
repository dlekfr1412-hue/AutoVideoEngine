"""Step 1. 원본 메타데이터 스캔 → manifest.json, OpenCV로 불량 구간(blacklist) 마킹 + 유효 구간별 비전 태그.

비전 태그(편집 문법용): shot_scale(Wide/Medium/Close-up), motion(static/pan_left/pan_right/tilt_up/tilt_down/
zoom_in/zoom_out), gaze(looking_left/looking_right/center/none), 샘플마다 pHash(30도 법칙 판별).
얼굴은 OpenCV DNN(YuNet, models/). mediapipe는 opencv-contrib를 겹쳐 설치해 cv2가 깨질 수 있어 쓰지 않음.

원본은 ffprobe/ffmpeg로 '읽기'만 한다. 프레임은 ffmpeg가 하드웨어 디코딩 후 320x180으로 줄여
파이프로 흘려보내므로 4K 원본이어도 메모리 사용량은 프레임 몇 장 수준으로 일정하다.
"""
import argparse
import hashlib
import os
import struct
import sys
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

import common
from common import (MANIFEST, ROOT, STALL_SEC, VIDEO_EXT, WS, Stalled, ffmpeg_stream, ffprobe, hwdec, load_json, project_name,
                    save_failures, save_json, tc, use_project)

SAMPLE_FPS = 4
W, H = 384, 216      # 디코딩 크기 (Contact Sheet 셀 크기). 지표는 320x180으로 줄여 계산
THUMB_EVERY = 10     # 샘플 10개(2.5초)마다 썸네일 저장 → Step 2가 Contact Sheet로 조립
# 불량 판정 임계값 (320x180, 0.25초 간격 기준). 실제 촬영본으로 보정이 필요하면 여기만 조정.
DARK = 22            # 평균 밝기(0~255) 이하 → 렌즈 가림/암흑
BLUR_ABS = 12        # 라플라시안 분산 이하 → 초점 완전 나감
BLUR_REL = 0.15      # 또는 클립 중앙값의 15% 미만
FEATURELESS = 0.008  # 엣지 밀도 이하 + 저채도 → 바닥/벽/하늘만 (특징 없는 화면)
JERK = 7.0           # 0.25초 사이 전역 모션 벡터 변화(px, 160px 폭 기준) → 급격한 흔들림
WHIP = 22.0          # 평균 흐름 크기(px) → 휘두르기
MIN_BAD = 0.5        # 이보다 짧은 불량은 무시 (순간 스파이크)
MIN_GOOD = 1.0       # 이보다 짧은 유효 구간은 버림 (최소 컷 1.2초)
SCENE_CUT = 0.6      # 연속 샘플 밝기 히스토그램 상관도가 이 미만 → 장면 전환(편집된 영상의 컷)
# Log 판정(파일 단위): Log수정.txt > 메타데이터(아래 낱말, 캐논 CNLG) > 화면 분석 > 애매(비교 이미지로 사용자가 고름).
# 화면 기준(8bit 썸네일 1%/99% 백분위): Log는 그 방식의 검정 위치(카메라 공식 LUT에서 읽음: C-Log3 34, D-Log M 20)
# 아래로 내려가지 않는다. 오키나와 실측: 캐논 C-Log3 32개는 가장 어두운 곳 33 이상, 일반 색 MVI_3339는 9,
# 액션5 일반 12개는 0~17이고 모두 하이라이트가 250 이상까지 감(물속처럼 뿌연 장면은 13~17)
LOG_MARGIN, NORMAL_MARGIN, CLIPPED = 4, 8, 250  # 검정-4 이상이면 Log 쪽, 검정-8 미만이면 일반, 하이라이트 250 이상은 일반 쪽
DEFAULT_BLACK = 34  # 카메라에 맞는 LUT가 없을 때 (C-Log3 기준)
LOG_WORDS = ("c-log", "clog", "canon log", "canonlog", "d-log", "dlog", "log3", "log-m", "logm", "s-log", "slog", "v-log", "vlog-l")
FACE_MODEL = ROOT / "models" / "face_detection_yunet_2023mar.onnx"
# 비전 태그 임계값 (320x180 / 흐름은 160x90, 0.25초 간격 기준). shortcut: 실측 몇 장으로 정한 값, 오분류 많으면 여기만 조정
CLOSE_UP, MEDIUM = 0.06, 0.012   # 가장 큰 얼굴 면적/화면 면적
BOKEH = 0.35         # 얼굴 없는 샷에서 가장자리/중앙 선명도 비 이하 → 얕은 심도 디테일(음식 등) 클로즈업
MOVE = 1.0           # 평균 흐름(px) 이상이면 이동 샷
YAW = 0.35           # 코의 눈 중심 대비 치우침(눈 간격 비) 이상이면 옆을 봄
CACHE_VER = "v3"     # 분석 지표가 바뀌면 올려서 캐시 무효화
# analyze()가 내는 지표 열. analysis/{id}.npz에 원시값 그대로 남겨 판정 기준을 바꿔도(5단계 등) 다시 디코딩하지 않음
COLS = ("corr", "bright", "sharp", "edge", "sat", "mag", "jerk", "spread", "face", "yaw", "vx", "vy", "div", "bc")
SLOW_MIN_FPS = 50   # 이 미만(24/25/30p)은 23.976 타임라인에서 슬로우 시 프레임이 모자라 끊김 → 정배속만


def clip_id(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    return f"{stem}_{hashlib.sha1(path.encode()).hexdigest()[:6]}"


def probe(path):
    info = ffprobe(path)
    fmt = info.get("format", {})
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    if v is None:
        return None
    tags = {k.lower(): str(val) for s in [fmt] + info["streams"] for k, val in s.get("tags", {}).items()}
    blob = " ".join(f"{k}={val}" for k, val in tags.items()).lower()
    created = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time")
    try:
        datetime.fromisoformat(created)
    except (TypeError, ValueError):  # 태그 없음/비표준 형식 → 파일 수정 시각
        created = None
    if not created:
        created = datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).isoformat()
    rate = lambda x: Fraction(x) if x and not x.endswith("/0") else Fraction(0)  # 빈 파일은 '0/0'
    fps = rate(v.get("avg_frame_rate"))
    if not fps or fps > 300:
        fps = rate(v.get("r_frame_rate"))
    camera = "DJI" if "dji" in blob else "Canon" if ("canon" in blob or "caep" in blob) else "unknown"
    return {
        "id": clip_id(path), "path": path, "name": os.path.basename(path), "camera": camera,
        "created": created, "duration": float(fmt.get("duration") or v.get("duration") or 0),
        "width": v["width"], "height": v["height"], "fps": round(float(fps), 3),
        "fps_frac": f"{fps.numerator}/{fps.denominator}", "can_slow": fps >= SLOW_MIN_FPS, "codec": v["codec_name"],
        "pix_fmt": v.get("pix_fmt"), "color_transfer": v.get("color_transfer"),
        "color_primaries": v.get("color_primaries"),
        **log_meta(path, blob, camera),
        "model": tags.get("com.apple.quicktime.model") or tags.get("model") or tags.get("encoder") or "",
        "timecode": tags.get("timecode"),
        # 디스플레이 행렬 회전(도). 액션5는 가로로 찍었는데도 세로로 기록된 파일이 있음 → 회전수정.txt로 무시
        "rotation": int(next((d.get("rotation", 0) for d in v.get("side_data_list", []) if "rotation" in d), 0)),
        "has_audio": a is not None,
        "audio_channels": a.get("channels") if a else 0,
        "audio_rate": int(a.get("sample_rate", 48000)) if a else 0,
    }


def mp4_boxes(f, start, end):
    """MP4 상자 (종류, 내용 시작, 끝) — 머리만 읽음."""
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
        yield typ, pos + hdr, pos + size
        pos += size


def canon_log(path):
    """캐논 MP4 moov/uuid/CNOP/CNLG = (켜짐, 버전). 실측: 일반 색 0,0 / C-Log3 1,3. → (Log 여부, 근거) 또는 None."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            for t, a, b in mp4_boxes(f, 0, f.tell()):
                for t2, a2, b2 in mp4_boxes(f, a, b) if t == b"moov" else ():
                    for t3, a3, b3 in mp4_boxes(f, a2 + 16, b2) if t2 == b"uuid" else ():
                        for t4, a4, _ in mp4_boxes(f, a3, b3) if t3 == b"CNOP" else ():
                            if t4 == b"CNLG":
                                f.seek(a4)
                                on, ver = struct.unpack(">II", f.read(8))
                                return (True, f"캐논 메타데이터 CNLG: C-Log{ver if ver > 1 else ''}") if on \
                                    else (False, "캐논 메타데이터 CNLG: Log 꺼짐")
    except (OSError, struct.error):
        return None
    return None


def log_meta(path, blob, camera):
    """메타데이터 Log 판정 → {log_meta: True/False/None(정보 없음), log_meta_info}."""
    word = next((w for w in LOG_WORDS if w in blob), None)
    found = (True, f"메타데이터 표기 '{word}'") if word else canon_log(path) if camera == "Canon" else None
    return {"log_meta": found[0] if found else None, "log_meta_info": found[1] if found else None}


def screen_log(thumb_dir, black=DEFAULT_BLACK):
    """썸네일로 Log 추정 → (True/False/None=애매, 근거, 일반 쪽인지). black = 이 카메라 Log 방식의 검정 위치."""
    lo, hi, sats, sat90s = [], [], [], []
    for p in sorted(thumb_dir.glob("*.jpg")):
        img = cv2.imread(str(p))
        if img is not None:
            hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
            g, s = hsv[:, :, 2], hsv[:, :, 1]
            lo.append(float(np.percentile(g, 1)))
            hi.append(float(np.percentile(g, 99)))
            sats.append(float(np.mean(s)))
            sat90s.append(float(np.percentile(s, 90)))
    if not lo:
        return None, "썸네일 없음", False
    floor, top = min(lo), max(hi)
    msat, s90 = float(np.mean(sats)), float(np.mean(sat90s))
    basis = f"화면: 어두운 곳 {floor:.0f}, 밝은 곳 {top:.0f}, 채도 평균 {msat:.0f}/상위 {s90:.0f} (썸네일 {len(lo)}장, Log 검정 {black})"
    if floor < black - NORMAL_MARGIN:
        return False, basis + " → Log 검정보다 깊은 진짜 검정이 있음", True
    if top >= 225 or msat >= 30 or s90 >= 62:
        return False, basis + " → 일반 Rec.709 대비·채도 범위", True
    if floor >= max(black - LOG_MARGIN, 21) and top < 225 and msat < 30 and s90 < 62:
        return True, basis + " → 검정이 Log 위치에 떠 있고 하이라이트·채도가 눌림", False
    return None, basis, top >= 225 or msat >= 30 or floor < black - LOG_MARGIN


def load_log_fixes(path):
    """Log수정.txt: '파일명 = log / 일반' → ({파일명(확장자 빼고, 소문자): Log 여부}, 형식 오류 줄)."""
    fixes, bad = {}, []
    if not path.exists():
        path.write_text("# Log 판정 수정 — 자동 판정(메타데이터·화면 분석)보다 항상 우선\n"
                        "# 형식: 파일명 = log / 일반      (확장자는 생략 가능)\n# 예) MVI_3316.MP4 = log\n")
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        name, _, val = (x.strip() for x in line.partition("="))
        v = val.lower().replace(" ", "")
        if v in ("log", "로그"):
            fixes[_stem(name)] = True
        elif v in ("일반", "일반색", "normal", "rec709", "709"):
            fixes[_stem(name)] = False
        else:
            bad.append(line)
    return fixes, bad


def _stem(name):
    return unicodedata.normalize("NFC", os.path.splitext(name)[0] if "." in name else name).lower()


def decide_log(c, fixes, thumb_dir):
    """→ c에 is_log, log_source(user|meta|estimate|ambiguous), log_basis."""
    fx = fixes.get(_stem(c["name"]))
    if fx is not None:
        c.update(is_log=fx, log_source="user", log_basis="Log수정.txt")
    elif c.get("color_transfer") in ("arib-std-b67", "smpte2084"):
        c.update(is_log=False, is_hlg=(c.get("color_transfer") == "arib-std-b67"),
                 log_source="meta", log_basis=f"메타데이터 HDR({c.get('color_transfer')}) — Log 아님(HLG/HDR 자동 톤매핑 대상)")
    elif c.get("log_meta") is not None:
        c.update(is_log=c["log_meta"], log_source="meta", log_basis=c["log_meta_info"])
    else:
        import color
        v, basis, normal_side = screen_log(thumb_dir, color.log_black(c) or DEFAULT_BLACK)
        if v is None:  # 애매: 가까운 쪽으로 두고 비교 이미지(log_check.jpg)로 사용자가 고름
            v = not normal_side
            basis += f" → 애매 (일단 {'log' if v else '일반'}, log_check.jpg 확인 후 Log수정.txt로 고정)"
        c.update(is_log=v, log_source="estimate" if "애매" not in basis else "ambiguous", log_basis=basis)


def frames(path, codec, total=None):
    """원본을 SAMPLE_FPS로 디코딩해 작은 BGR 프레임을 하나씩 yield (스트리밍). total(초)을 주면 10%마다 진행률 출력.
    STALL_SEC 동안 프레임이 안 나오면 멈춤으로 보고 Stalled."""
    p, watch = ffmpeg_stream(["-v", "error", *hwdec(codec), "-i", path, "-an", "-sn", "-dn", "-vf",
                              f"fps={SAMPLE_FPS},scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:-1:-1",
                              "-pix_fmt", "bgr24", "-f", "rawvideo", "-"])
    size, n, shown = W * H * 3, 0, 0
    try:
        while (buf := p.stdout.read(size)) and len(buf) == size:
            watch.tick()
            n += 1
            if total and n / SAMPLE_FPS / total * 100 >= shown + 10:
                shown += 10
                print(f"      … {shown}%", flush=True)
            yield np.frombuffer(buf, np.uint8).reshape(H, W, 3)
    finally:
        p.stdout.close()
        p.wait()
    if watch.stalled:
        raise Stalled(f"{STALL_SEC}초 동안 프레임이 나오지 않아 멈춘 것으로 판단: {path}")


def phash(gray):
    """64비트 pHash(32x32 DCT 저주파 8x8 > 중앙값) → 16자리 hex. 해밍 거리가 작으면 같은 구도."""
    d = cv2.dct(np.float32(cv2.resize(gray, (32, 32))))[:8, :8].flatten()
    return f"{int(''.join('1' if b else '0' for b in d > np.median(d[1:])), 2):016x}"


def analyze(path, codec, thumb_dir, total=None):
    """프레임 지표 계산 + 2.5초마다 썸네일 저장. 원본 디코딩은 이 한 번뿐. → (지표 배열, pHash 문자열)"""
    thumb_dir.mkdir(parents=True, exist_ok=True)
    det = cv2.FaceDetectorYN.create(str(FACE_MODEL), "", (320, 180), 0.7)
    yy, xx = np.mgrid[0:90, 0:160]
    rad = np.dstack([xx - 79.5, yy - 44.5])
    rad /= np.linalg.norm(rad, axis=2, keepdims=True)  # 중심에서 바깥 방향 단위벡터 → 흐름 발산(줌)
    rows, hashes, prev, prev_v, prev_h = [], [], None, np.zeros(2), None
    for i, f in enumerate(frames(path, codec, total)):
        if i % THUMB_EVERY == 0:
            cv2.imwrite(str(thumb_dir / f"{i * 100 // SAMPLE_FPS:08d}.jpg"), f, [cv2.IMWRITE_JPEG_QUALITY, 80])
        f = cv2.resize(f, (320, 180))
        gray = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, (160, 90))
        jerk = mag = div = 0.0
        v = np.zeros(2)
        if prev is not None:
            flow = cv2.calcOpticalFlowFarneback(prev, small, None, 0.5, 2, 15, 2, 5, 1.1, 0)
            v = flow.reshape(-1, 2).mean(0)
            mag = float(np.linalg.norm(flow, axis=2).mean())
            div = float((flow * rad).sum(2).mean())
            jerk = float(np.linalg.norm(v - prev_v))
            prev_v = v
        prev = small
        _, faces = det.detect(f)
        face, yaw = 0.0, np.nan
        if faces is not None:
            fc = max(faces, key=lambda r: r[2] * r[3])
            face = float(fc[2] * fc[3] / (320 * 180))
            yaw = float((fc[8] - (fc[4] + fc[6]) / 2) / max(abs(fc[6] - fc[4]), 1))  # 코 x - 두 눈 중간 x
        lap = np.abs(cv2.Laplacian(gray, cv2.CV_32F))
        center = float(lap[45:135, 80:240].mean())
        border = (float(lap.sum()) - center * 90 * 160) / (320 * 180 - 90 * 160)
        hashes.append(phash(gray))
        hist = cv2.calcHist([gray], [0], None, [32], [0, 256])
        corr = 1.0 if prev_h is None else float(cv2.compareHist(prev_h, hist, cv2.HISTCMP_CORREL))
        prev_h = hist
        rows.append((corr, float(gray.mean()), float(cv2.Laplacian(gray, cv2.CV_64F).var()),
                     float((cv2.Canny(gray, 60, 160) > 0).mean()),
                     float(cv2.cvtColor(f, cv2.COLOR_BGR2HSV)[..., 1].mean()),
                     mag, jerk, float(np.percentile(gray, 95) - np.percentile(gray, 5)),
                     face, yaw, float(v[0]), float(v[1]), div, border / (center + 1e-6)))
    return np.array(rows).reshape(-1, len(COLS)), "".join(hashes)


def save_metrics(dest, m, key):
    """원시 지표 저장: metrics[i] = i/fps초 샘플, cols = 열 이름. key가 JSON 캐시와 같을 때만 유효."""
    np.savez_compressed(dest, metrics=m.astype(np.float32), cols=np.array(COLS), fps=SAMPLE_FPS, key=key)


def vision_tags(sl, face, yaw, vx, vy, div, bc):
    """구간 → (shot_scale, motion, gaze)."""
    f = face[sl]
    if (f > 0).mean() >= 0.3:
        r = float(np.median(f[f > 0]))
        scale = "Close-up" if r >= CLOSE_UP else "Medium" if r >= MEDIUM else "Wide"
    else:  # 인물 없음: 배경만 흐리면 디테일(음식 등) 클로즈업, 아니면 풍경/전경
        scale = "Close-up" if np.median(bc[sl]) < BOKEH else "Wide"
    mx, my, md = float(np.mean(vx[sl])), float(np.mean(vy[sl])), float(np.mean(div[sl]))
    # 카메라가 오른쪽으로 돌면 화면 내용은 왼쪽으로 흐름(vx<0). 영상 y축은 아래가 +
    cand = {"pan_right": -mx, "pan_left": mx, "tilt_up": my, "tilt_down": -my, "zoom_in": 3 * md, "zoom_out": -3 * md}
    motion = max(cand, key=cand.get)
    motion = motion if cand[motion] > MOVE else "static"
    y = yaw[sl][~np.isnan(yaw[sl])]
    if len(y) < 0.3 * len(f):
        gaze = "none"
    else:
        m = float(np.median(y))
        gaze = "looking_left" if m < -YAW else "looking_right" if m > YAW else "center"
    return scale, motion, gaze


def segments(mask, dt):
    """bool 배열 → [(start, end)] 연속 구간."""
    out, start = [], None
    for i, m in enumerate(list(mask) + [False]):
        if m and start is None:
            start = i
        elif not m and start is not None:
            out.append((start * dt, i * dt))
            start = None
    return out


def classify(m, duration):
    if not len(m):
        return [], [], False
    corr, bright, sharp, edge, sat, mag, jerk, spread, face, yaw, vx, vy, div, bc = m.T
    med = np.median(sharp)
    reasons = {
        "dark": bright < DARK,
        "blur": (sharp < BLUR_ABS) | (sharp < BLUR_REL * med),
        # shortcut: '바닥만 찍힘'은 특징 없는 화면(저엣지+저채도) 또는 흔들림으로 근사. 놓친 컷은 Contact Sheet 검수에서 거름.
        "featureless": (edge < FEATURELESS) & (sat < 40) & (bright >= DARK),
        "shaky": (jerk > JERK) | (mag > WHIP),
    }
    dt = 1 / SAMPLE_FPS
    bad = []
    for name, mask in reasons.items():
        bad += [(s, e, name) for s, e in segments(mask, dt) if e - s >= MIN_BAD]
    bad_mask = np.zeros(len(m), bool)
    for s, e, _ in bad:
        bad_mask[int(s / dt):int(e / dt)] = True
    cuts = [i * dt for i in np.flatnonzero(corr < SCENE_CUT)]
    pieces = []
    for s, e in segments(~bad_mask, dt):
        # 장면 전환에서 유효 구간을 쪼갬: 컷 직전 샘플까지 / 컷 직후 샘플부터 → 한 구간 = 한 장면
        inner = [t for t in cuts if s < t < e]
        pieces += zip([s] + inner, [t - dt for t in inner] + [e])
    good = []
    for s, e in pieces:
        e = min(e, duration)
        if e - s >= MIN_GOOD:
            sl = slice(int(s / dt), int(e / dt))
            score = 0.6 * min(np.median(sharp[sl]) / max(med, 1) / 1.5, 1) + 0.4 * min(np.mean(sat[sl]) / 110, 1)
            good.append([round(s, 2), round(e, 2), round(float(score), 2), round(float(np.mean(mag[sl])), 1),
                         *vision_tags(sl, face, yaw, vx, vy, div, bc)])
    return good, [[round(s, 2), round(e, 2), r] for s, e, r in sorted(bad)]


def shifted(created, sec):
    """ISO 촬영 시각 + 보정 초 → UTC ISO 문자열 (타임존 없는 값은 UTC로 간주)."""
    t = datetime.fromisoformat(created)
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return (t + timedelta(seconds=sec)).astimezone(timezone.utc).isoformat()


LOG_SOURCE = {"user": "Log수정.txt", "meta": "메타데이터로 확인", "estimate": "화면 분석으로 추정", "ambiguous": "애매"}


def log_summary(clips, before, fixes, bad):
    """파일별 Log 판정 표 출력 + 애매하거나 예전과 달라진 파일은 log_check.jpg(원본 | LUT 적용)로."""
    import color
    print("\nLog 판정 (파일별):")
    for c in clips:
        print(f"  {c['name']}: {'log' if c['is_log'] else '일반'} — {LOG_SOURCE[c['log_source']]} ({c['log_basis']})")
    count = Counter(c["log_source"] for c in clips)
    print("  요약: " + ", ".join(f"{LOG_SOURCE[k]} {n}" for k, n in count.items()))
    names = {_stem(c["name"]) for c in clips}
    for k in fixes:
        if k not in names:
            print(f"  ! Log수정.txt: 맞는 파일 없음 '{k}'")
    for line in bad:
        print(f"  ! Log수정.txt 형식 오류(무시): {line}  (형식: 파일명 = log / 일반)")
    check = [c for c in clips if c["log_source"] == "ambiguous" or before.get(c["id"]) not in (None, c["is_log"])]
    out = WS / "log_check.jpg"
    if not check:
        return
    rows = []
    for c in check:
        thumbs = sorted((WS / "thumbs" / c["id"]).glob("*.jpg"))
        if not thumbs:
            continue
        why = "애매" if c["log_source"] == "ambiguous" else f"판정 바뀜: {'일반→log' if c['is_log'] else 'log→일반'}"
        rows.append((f"{c['name']} — {why} ({LOG_SOURCE[c['log_source']]})", thumbs[len(thumbs) // 2],
                     color.log_lut({**c, "is_log": True})))
    color.log_check(rows, out)
    print(f"  → 비교 이미지 {out} ({len(rows)}개: 애매하거나 예전 판정과 달라진 파일)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src", help="외장하드 원본 영상 폴더")
    ap.add_argument("--offset", action="append", default=[], metavar="CAMERA=SEC",
                    help="카메라별 촬영 시각 보정(초), 예: --offset Canon=-3600 --offset DJI=0")
    ap.add_argument("--sort", choices=["time", "name"], default="time",
                    help="name: 파일명 순 (편집 출력본처럼 생성 시각이 촬영 시각이 아닐 때)")
    ap.add_argument("--project", help="프로젝트 이름 (생략하면 원본 폴더명)")
    args = ap.parse_args()
    if not common.PROJECT_ARG:  # 스캔은 '마지막 프로젝트'가 아니라 원본 폴더명으로. 경로가 import 때 정해지므로 다시 실행
        os.execv(sys.executable, [sys.executable, *sys.argv, "--project", project_name(args.src)])
    use_project()
    try:
        offsets = {k.strip().lower(): float(v) for k, v in (o.split("=", 1) for o in args.offset)}
    except ValueError:
        sys.exit("--offset 형식: 카메라=초 (예: Canon=-3600)")
    if not os.path.isdir(args.src):
        sys.exit(f"폴더 없음: {args.src}")

    paths = sorted(os.path.join(d, f) for d, _, fs in os.walk(args.src) for f in fs
                   if not f.startswith(".") and os.path.splitext(f)[1].lower() in VIDEO_EXT)
    print(f"영상 {len(paths)}개 발견")
    cache_dir = WS / "analysis"
    cache_dir.mkdir(exist_ok=True)
    fails = []  # 파일 하나가 실패하면 기록하고 건너뜀. 다시 실행하면 분석이 끝난 파일은 캐시로 건너뜀
    log_fixes, log_bad = load_log_fixes(WS / "Log수정.txt")
    before = {c["id"]: c.get("is_log") for c in (load_json(MANIFEST) or {}).get("clips", [])}
    # media/ 복사본을 스캔할 때는 0_import_media.py 기록에서 외장하드 원본 경로를 찾아 함께 남긴다
    imported = load_json(os.path.join(args.src, ".import.json"), {})
    # 외장하드를 직접 스캔(--direct)할 때도 이미 가져온 파일은 media/ 복사본으로 분석·렌더 (id·캐시는 그대로)
    copy_dir = ROOT / "media" / Path(args.src).name
    copies = {} if imported else {r["source"]: copy_dir / rel for rel, r in load_json(copy_dir / ".import.json", {}).items()
                                  if (copy_dir / rel).exists() and (copy_dir / rel).stat().st_size == r["size"]}
    clips = []
    for i, path in enumerate(paths, 1):
        try:
            c = probe(path)
        except RuntimeError as e:
            print(f"  ! {e}")
            fails.append((os.path.basename(path), str(e)))
            continue
        if c is None:
            continue
        if c["duration"] < 0.5:  # 길이 0(깨진 파일)은 경고하고 건너뜀
            print(f"  ! 건너뜀: 길이 {c['duration']:.2f}초 {c['name']}")
            fails.append((c["name"], f"길이 {c['duration']:.2f}초 (깨진 파일)"))
            continue
        rec = imported.get(os.path.relpath(path, args.src))
        if rec:  # path=외장하드 원본(FCPXML이 가리킴), local=복사본(분석·렌더). id는 원본 경로 기준이라 바뀌지 않음
            c.update(path=rec["source"], local=path, id=clip_id(rec["source"]))
        elif path in copies:  # 직접 스캔 + 이미 가져온 복사본
            c["local"] = path = str(copies[path])
        else:
            c["local"] = None
        st = os.stat(path)
        key = f"{CACHE_VER}-{st.st_size}-{int(st.st_mtime)}"
        cache = load_json(cache_dir / f"{c['id']}.json")
        if cache and cache.get("key") == key:
            c.update(cache["result"])
        else:
            print(f"  [{i}/{len(paths)}] 분석 {c['name']} ({tc(c['duration'])}, {c['width']}x{c['height']} {c['fps']}fps)")
            try:
                m, hashes = analyze(path, c["codec"], WS / "thumbs" / c["id"], c["duration"])
            except Exception as e:  # 멈춤(5분 무진행) 포함, 한 파일이 실패해도 나머지는 계속
                print(f"  ! 실패: {c['name']}: {type(e).__name__}: {e} → 이 파일 건너뜀", flush=True)
                fails.append((c["name"], f"{type(e).__name__}: {e}"))
                continue
            save_metrics(cache_dir / f"{c['id']}.npz", m, key)
            good, bad = classify(m, c["duration"])
            result = {"good": good, "bad": bad, "phash": hashes, "phash_fps": SAMPLE_FPS}
            save_json(cache_dir / f"{c['id']}.json", {"key": key, "result": result})
            c.update(result)
        c.pop("log_flat", None)  # 예전 캐시의 화면 추정값 (더는 쓰지 않음)
        decide_log(c, log_fixes, WS / "thumbs" / c["id"])
        c["time"] = shifted(c["created"], offsets.get(c["camera"].lower(), 0))
        clips.append(c)

    clips.sort(key=lambda c: c["path"] if args.sort == "name" else c["time"])
    print("카메라: " + ", ".join(f"{k} {n}개" for k, n in Counter(c["camera"] for c in clips).items())
          + (f" / 시간 보정 {offsets}" if offsets else ""))
    unknown = set(offsets) - {c["camera"].lower() for c in clips}
    if unknown:
        print(f"  ! 보정 대상 카메라 없음: {unknown} (위 카메라 이름 중에서 지정)")
    src_dir = os.path.dirname(os.path.commonpath([r["source"] for r in imported.values()])) if len(imported) == 1 \
        else os.path.commonpath([r["source"] for r in imported.values()]) if imported else os.path.abspath(args.src)
    save_failures("스캔", fails)
    log_summary(clips, before, log_fixes, log_bad)
    save_json(MANIFEST, {"source": src_dir, "local": os.path.abspath(args.src) if imported else str(copy_dir) if copies else None,
                         "clips": clips})
    usable = sum(e - s for c in clips for s, e, *_ in c["good"])
    print(f"manifest.json 저장: {len(clips)}개 클립, 유효 구간 합계 {tc(usable)} / 전체 {tc(sum(c['duration'] for c in clips))}")
    rot = [c for c in clips if c.get("rotation")]
    if rot:  # 액션5는 가로로 찍어도 세로로 기록된 파일이 있음 → 비교 이미지로 확인 후 회전수정.txt
        print(f"회전 정보가 있는 파일 {len(rot)}개: " + ", ".join(c["name"] for c in rot)
              + " → .venv/bin/python tools/rotation_check.py 로 rotation_check.jpg 확인 후 회전수정.txt('파일명 = 무시')")
    import color
    ref = color.ref_check(clips, WS / color.REF_CHECK)  # 카메라설정.txt에 '색 기준'이 없을 때만
    if ref:
        print(f"색 기준 고르기 → {ref}: A(미러리스 기준, 기본) / B(액션 기준) 중 고른 것을 "
              f"{WS / color.SETTINGS_NAME}에 '색 기준 = 미러리스' 또는 '색 기준 = 액션5'로 기록")


if __name__ == "__main__":
    main()
