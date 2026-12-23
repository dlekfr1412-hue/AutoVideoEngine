"""안정 구간(sweet_spot)과 좋은 순간(best_moment): analysis/{id}.npz 원시 지표 + 썸네일 표정(웃음·눈뜸) 보정으로 유효 구간마다 계산.

sweet_spot: 유효 구간 안에서 카메라가 가장 안정된(흔들림 = jerk + 0.25 × 흐름이 낮은) 가장 긴 구간. 컷 in/out은 이 안에서.
best_moment: 그 안에서 선명도, 얼굴 면적, 그리고 표정 품질(웃는 입꼬리·눈 뜸 여부)이 가장 좋은 시각.
"""
import functools
import numpy as np

from common import ROOT, WS

# shortcut: 오키나와 액션5 실측(걷기 흔들림 중앙값 약 1.9)으로 정한 값. 장면목록과 contact sheet가 안 맞으면 여기만 조정
SWEET_ABS = 1.5   # 이 이하 흔들림은 항상 안정
SWEET_MAX = 3.0   # 구간 하위 40%가 이보다 흔들리면 안정 구간 없음(전체가 흔들림)
SWEET_MIN = 1.5   # 안정 구간 최소 길이(초)
FACE_MODEL = ROOT / "models" / "face_detection_yunet_2023mar.onnx"


def load(clip_id, ws=None):
    """→ ({열 이름: 배열}, 샘플 fps) 또는 None (npz 없음 = v3 이전 스캔)."""
    base = ws or WS
    path = base / "analysis" / f"{clip_id}.npz"
    if not path.exists():
        return None
    d = np.load(path)
    m = {str(c): d["metrics"][:, i] for i, c in enumerate(d["cols"])}
    m["_clip_id"] = clip_id
    m["_ws"] = str(base)
    return m, float(d["fps"])


def _smooth(x, n):
    return np.convolve(x, np.ones(n) / n, "same") if len(x) >= n > 1 else x


@functools.lru_cache(maxsize=1)
def _face_detector():
    import cv2
    if not FACE_MODEL.exists():
        return None
    return cv2.FaceDetectorYN.create(str(FACE_MODEL), "", (384, 216), 0.65)


def _expression_score(img, fc):
    """YuNet 랜드마크(눈·코·입꼬리)와 눈/입 영역 픽셀로 표정 점수(-0.5 ~ +1.5)를 계산.
    - 입 너비 / 미소(입꼬리 올라감 + 치아 밝기) → 가산점
    - 눈 감음(눈 영역 세로 대비 저하) → 감점
    """
    import cv2
    h, w = img.shape[:2]
    rx, ry, lx, ly = float(fc[4]), float(fc[5]), float(fc[6]), float(fc[7])
    nx, ny = float(fc[8]), float(fc[9])
    mrx, mry, mlx, mly = float(fc[10]), float(fc[11]), float(fc[12]), float(fc[13])
    eye_dist = max(float(np.hypot(lx - rx, ly - ry)), 6.0)
    mouth_w = float(np.hypot(mlx - mrx, mly - mry))

    # 1) 입 너비 비율: 웃을수록 눈 간격 대비 입 가로 폭이 넓어짐 (보통 무표정 0.75~0.85, 미소 0.92~1.25+)
    smile_ratio = np.clip((mouth_w / eye_dist - 0.82) / 0.35, -0.3, 1.0)

    # 2) 입꼬리 리프트: 코~입 수직 거리 대비 입꼬리가 올라간 정도
    eye_mid_y = 0.5 * (ry + ly)
    mouth_mid_y = 0.5 * (mry + mly)
    nose_to_mouth = max(mouth_mid_y - ny, 2.0)
    nose_to_eye = max(ny - eye_mid_y, 4.0)
    # 활짝 웃으면 볼이 올라가며 코~입꼬리 y간격이 상대적으로 짧아짐
    lift_bonus = np.clip((0.95 - (nose_to_mouth / nose_to_eye)) * 0.6, -0.2, 0.4)

    # 3) 눈 뜸 확인 (양쪽 눈 주변 작은 패치의 세로 그래디언트 대비)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    er = max(int(eye_dist * 0.22), 3)
    eye_contrasts = []
    for ex, ey in ((int(rx), int(ry)), (int(lx), int(ly))):
        y0, y1 = max(0, ey - er), min(h, ey + er + 1)
        x0, x1 = max(0, ex - er), min(w, ex + er + 1)
        patch = gray[y0:y1, x0:x1]
        if patch.size >= 9:
            gy = np.abs(np.diff(patch.astype(np.float32), axis=0)).mean()
            eye_contrasts.append(gy)
    # 눈을 감으면 속눈썹/눈동자 경계의 세로 변화량이 급감함
    eye_open = 1.0
    if eye_contrasts:
        mean_gy = float(np.mean(eye_contrasts))
        if mean_gy < 6.5:
            eye_open = -0.45  # 눈 감음 페널티
        elif mean_gy > 11.0:
            eye_open = 0.25   # 눈 또렷함 보너스
        else:
            eye_open = 0.0

    return float(0.65 * smile_ratio + 0.35 * lift_bonus + eye_open)


@functools.lru_cache(maxsize=512)
def _clip_thumb_expressions(clip_id, ws_str):
    """thumbs/{clip_id}/*.jpg 썸네일들에서 표정 점수를 추출해 {시각(초): 점수} 딕셔너리로 반환 (캐시됨)."""
    import cv2
    from pathlib import Path
    thumb_dir = Path(ws_str) / "thumbs" / clip_id
    if not thumb_dir.exists():
        return {}
    det = _face_detector()
    if det is None:
        return {}
    scores = {}
    for p in sorted(thumb_dir.glob("*.jpg")):
        try:
            t = int(p.stem) / 100.0
        except ValueError:
            continue
        img = cv2.imread(str(p))
        if img is None:
            continue
        if img.shape[1] != 384 or img.shape[0] != 216:
            img = cv2.resize(img, (384, 216))
        _, faces = det.detect(img)
        if faces is not None and len(faces) > 0:
            fc = max(faces, key=lambda r: r[2] * r[3])
            scores[t] = _expression_score(img, fc)
    return scores


def spot(m, fps, s, e):
    """유효 구간 [s, e]초 → (안정 시작, 안정 끝, 좋은 순간). 전체가 흔들리면 (None, None, 좋은 순간)."""
    clip_id, base = m.get("_clip_id"), m.get("_ws", str(WS))

    i0 = int(s * fps)
    i1 = max(min(int(e * fps), len(m["jerk"])), i0 + 1)
    n = max(1, int(fps))
    shake = _smooth(m["jerk"] + 0.25 * m["mag"], n)[i0:i1]
    thr = max(SWEET_ABS, float(np.percentile(shake, 40)))
    run = None
    if thr <= SWEET_MAX:
        ok, start = list(shake <= thr) + [False], None
        for i, v in enumerate(ok):
            if v and start is None:
                start = i
            elif not v and start is not None:
                if i - start >= SWEET_MIN * fps and (run is None or i - start > run[1] - run[0]):
                    run = (start, i)
                start = None
    a, b = run or (0, i1 - i0)
    q = _smooth(m["sharp"] / max(float(np.median(m["sharp"])), 1) + 8 * m["face"], n)[i0 + a:i0 + b].copy()

    # 인물 샷이 있는 구간이면 썸네일 표정(웃음·눈뜸) 점수를 반영해 눈 감은 프레임은 피하고 웃는 순간을 우선 선택
    if clip_id and np.any(m["face"][i0 + a:i0 + b] > 0.008):
        expr_map = _clip_thumb_expressions(str(clip_id), str(base))
        if expr_map:
            for idx in range(len(q)):
                t_cur = (i0 + a + idx) / fps
                # 가장 가까운 썸네일(±1.25초 이내)의 표정 점수 반영
                nearest_t = min(expr_map.keys(), key=lambda tk: abs(tk - t_cur))
                if abs(nearest_t - t_cur) <= 1.3:
                    q[idx] += 1.8 * expr_map[nearest_t]

    best = round((i0 + a + int(np.argmax(q))) / fps, 2)
    if run is None:
        return None, None, best
    return round((i0 + a) / fps, 2), round(min((i0 + b) / fps, e), 2), best
