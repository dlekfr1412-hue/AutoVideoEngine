"""컷 화면 검사: 컷의 실제 프레임(시작·가운데·끝)을 뽑아(캐시) 같은 화각 연속, 기울기, 볼 게 없는 화면, 노출을 잰다.
빌드 전 검사(같은 화각 연속 → 멈춤, 노출 → 밝기 맞춤)와 tools/plan_check.py(편집계획 경고), 스토리보드 썸네일이 같이 쓴다.
shortcut: 임계값은 오키나와 사례(#28·#29 삼각대 R8, #97 모래·팔, #106 기울어진 길 등)로 맞춘 값 — 오분류가 많으면 여기만 조정.
"""
from pathlib import Path

import cv2
import numpy as np

import color
import moments
from common import WS, ffmpeg, hwdec, media, rotation_opts

W, H = 320, 180
SAME_COLOR = 0.80     # 같은 화각은 색 분포도 비슷해야 함
SAME_FRAMING = 0.70   # 앞 컷 끝과 뒷 컷 시작의 흑백 축소 화면 상관이 이 이상이면 같은 화각 (오키나와 #28·#29 0.74, 다른 컷 쌍 최대 0.58)
TILT_DEG = 12         # 수평·수직축에서 이만큼 벗어나면 기울어진 화면 (오키나와 0055 크게 기운 길 16~28°, 수평 컷 0~5°)
TILT_PEAK = 1.9       # 윤곽선 방향 분포의 봉우리가 이만큼 뚜렷할 때만 (물속·셀카 오탐 방지)
EMPTY_EDGE = 0.04     # 윤곽선 비율이 이보다 낮으면(하늘·벽·바닥·등) 볼 게 없는 화면
END_EMPTY = 0.015     # 컷 시작·끝 프레임이 이보다 낮으면 거의 빈 화면(벽·암전) → 잘라내기
BRIGHT, DARK = 185, 45  # 평균 밝기(0~255): 하얗게 날아감 / 너무 어두움


def frame_path(c, t):
    return WS / "cache" / "plan_frames" / f"{c['id']}_{t:.2f}{'_lut' if color.log_lut(c) else ''}.jpg"


def frame(c, t):
    """t초 프레임(320x180, 회전 수정·Log LUT 반영 — 화면에 보일 모습) → BGR 배열. 캐시."""
    p = frame_path(c, t)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg(["-y", "-v", "error", *hwdec(c["codec"]), *rotation_opts(c), "-ss", f"{max(t, 0):.2f}", "-i", media(c),
                "-frames:v", "1", "-vf", ",".join([f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:-1:-1",
                                                     *([f"lut3d=file='{color.log_lut(c)}'"] if color.log_lut(c) else [])]),
                str(p)])
    img = cv2.imread(str(p))
    if img is None:
        raise RuntimeError(f"프레임을 읽을 수 없음: {c['name']} {t:.2f}초")
    return img


def cut_times(i, o):
    return (i + 0.1, (i + o) / 2, max(i + 0.1, o - 0.15))


def color_similar(a, b):
    """두 화면의 색 분포 비슷함(HSV 히스토그램 상관, -1~1)."""
    h = lambda x: cv2.normalize(cv2.calcHist([cv2.cvtColor(x, cv2.COLOR_BGR2HSV)], [0, 1], None, [16, 8], [0, 180, 0, 256]),
                                None).flatten()
    return float(cv2.compareHist(h(a), h(b), cv2.HISTCMP_CORREL))


def same_framing(a, b):
    """같은 화각(삼각대로 같은 자리): 구도와 색이 둘 다 비슷 (#28·#29: 구도 0.74·색 0.98 / 차창 → 해변: 0.71·0.35). → (같은지, 구도 점수)"""
    s = similar(a, b)
    return s >= SAME_FRAMING and color_similar(a, b) >= SAME_COLOR, s


def similar(a, b):
    """두 화면의 구도 비슷함(흑백 32x18, 흐림 뒤 상관계수, -1~1)."""
    f = lambda x: cv2.GaussianBlur(cv2.resize(cv2.cvtColor(x, cv2.COLOR_BGR2GRAY), (32, 18)), (3, 3), 0).astype(float).ravel()
    p, q = f(a), f(b)
    p, q = p - p.mean(), q - q.mean()
    return float(p @ q / (np.linalg.norm(p) * np.linalg.norm(q) + 1e-6))


def tilt(img):
    """화면 기울기(도): 강한 윤곽선의 방향 분포에서 가장 많은 방향이 수평·수직축에서 벗어난 정도.
    방향이 뚜렷하지 않으면(봉우리가 약함 — 물속·얼굴 클로즈업 등) None. 90° 돌아간 화면은 축과 같아서 못 잡음."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx, gy = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag, ang = np.hypot(gx, gy), np.degrees(np.arctan2(gy, gx)) % 90
    m = mag > np.percentile(mag, 90)
    h, _ = np.histogram(ang[m], bins=90, range=(0, 90), weights=mag[m])
    h = np.convolve(np.r_[h[-3:], h, h[:3]], np.ones(7) / 7, "valid")  # 0°와 90°는 같은 축이라 이어 붙여 평활
    peak = int(np.argmax(h))
    return float(min(peak, 90 - peak)) if h.max() / (h.mean() + 1e-6) >= TILT_PEAK else None


def stats(img):
    """→ {밝기, 윤곽선 비율, 기울기}"""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return {"bright": float(g.mean()), "edge": float((cv2.Canny(g, 60, 160) > 0).mean()), "tilt": tilt(img)}


def cut_stats(c, i, o):
    """컷의 세 프레임 통계 목록. face: 그 시각 가장 큰 얼굴 면적(스캔 지표) — 사람이 보이면 '볼 게 없는 화면'이 아님."""
    mm = moments.load(c["id"])
    face = lambda t: float(mm[0]["face"][min(int(t * mm[1]), len(mm[0]["face"]) - 1)]) if mm else 0.0
    return [{**stats(frame(c, t)), "face": face(t)} for t in cut_times(i, o)]


def issues(st):
    """세 프레임 중 두 장 이상이 문제면 그 문제들. → ['기울기 15°', '볼 게 없음', '하얗게 날아감', '너무 어두움']"""
    out = []
    tl = [abs(s["tilt"]) for s in st if s["tilt"] is not None and abs(s["tilt"]) >= TILT_DEG]
    if len(tl) >= 2:
        out.append(f"기울기 {round(float(np.median(tl)))}°")
    empty = lambda s: s["edge"] < EMPTY_EDGE and s.get("face", 0) < 0.003
    if sum(map(empty, st)) >= 2:
        out.append("볼 게 없는 화면(하늘·벽·바닥·등)")
    else:
        out += [f"{w} 빈 화면(잘라내기)" for w, s in (("시작", st[0]), ("끝", st[-1])) if s["edge"] < END_EMPTY and s.get("face", 0) < 0.003]
    if sum(s["bright"] > BRIGHT for s in st) >= 2:
        out.append("하얗게 날아감")
    if sum(s["bright"] < DARK for s in st) >= 2:
        out.append("너무 어두움")
    return out
