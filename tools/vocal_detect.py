"""보컬 유무 측정 (음원 분리 Demucs htdemucs). 별도 가상환경 .venv-vocal에서만 실행 — 프로젝트 .venv의 numpy·opencv와 분리.

  .venv-vocal/bin/python tools/vocal_detect.py < 요청.json > 결과.json
  요청: [{"path": 곡 경로, "start": 곡 시작초, "end": 곡 끝초}, ...]
  결과: {경로: {"share": 보컬 에너지 비율, "active": 보컬이 들리는 1초 창 비율, "sec": 분석 초}}

곡 길이의 25·50·75% 지점에서 20초씩(총 60초)만 분리한다(전곡보다 빠르고, 간주만 있는 구간에 덜 속음).
모델 가중치는 처음 실행 때 ~/.cache/torch/hub/checkpoints/에 내려받는다(약 80MB).
"""
import json
import sys
from pathlib import Path

import numpy as np
import torch
from demucs.apply import apply_model
from demucs.pretrained import get_model

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import ffmpeg  # noqa: E402  (표준 라이브러리만 써서 .venv-vocal에서도 import 가능)

SR = 44100
WIN, POINTS = 20, (0.25, 0.5, 0.75)


def excerpt(path, start, end):
    length = max(end - start, 1)
    parts = []
    for f in POINTS:
        a = start + max(0.0, min(length * f - WIN / 2, length - WIN))
        r = ffmpeg(["-v", "error", "-ss", f"{a:.2f}", "-t", str(WIN), "-i", path, "-vn",
                    "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"], binary=True, check=False)
        x = np.frombuffer(r.stdout, np.float32).reshape(-1, 2)
        if len(x):
            parts.append(x)
    return np.concatenate(parts) if parts else np.zeros((0, 2), np.float32)


def main():
    req = json.load(sys.stdin)
    dev = "mps" if torch.backends.mps.is_available() else "cpu"
    model = get_model("htdemucs")
    model.eval()
    vi = model.sources.index("vocals")
    out = {}
    for i, r in enumerate(req, 1):
        x = excerpt(r["path"], r.get("start", 0.0), r["end"])
        if len(x) < SR * 5:
            out[r["path"]] = None
            continue
        mix = torch.from_numpy(x.T.copy())
        ref = mix.mean(0)
        mix_n = (mix - ref.mean()) / (ref.std() + 1e-8)
        with torch.no_grad():
            src = apply_model(model, mix_n[None], device=dev, progress=False)[0]
        src = src * (ref.std() + 1e-8) + ref.mean()
        voc = src[vi].mean(0).numpy()
        total = x.mean(1)
        n = len(total) // SR
        v_rms = np.sqrt(np.mean(voc[:n * SR].reshape(n, SR) ** 2, 1))
        m_rms = np.sqrt(np.mean(total[:n * SR].reshape(n, SR) ** 2, 1)) + 1e-9
        out[r["path"]] = {"share": round(float(np.sum(voc ** 2) / (np.sum(total ** 2) + 1e-9)), 4),
                          "active": round(float(np.mean((v_rms > 0.3 * m_rms) & (v_rms > 10 ** (-45 / 20)))), 3),
                          "sec": n}
        print(f"  [{i}/{len(req)}] {r['path'].rsplit('/', 1)[-1]}: {out[r['path']]}", file=sys.stderr, flush=True)
    json.dump(out, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
