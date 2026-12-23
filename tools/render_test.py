"""합성 클립으로 렌더러 검증 (selfcheck.py가 부른다). 실제 workspace·외장하드는 건드리지 않음.

검사: 리뷰본·마스터 컷 경계(프레임 수) 일치 / 부분 재렌더 = 전체 렌더 / 음량 -14 LUFS·-1 dBTP /
컷 경계 오디오 튐·끊김 없음 / 카톡용 용량 예산 이하.
"""
import importlib.util
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import ffmpeg  # noqa: E402

spec = importlib.util.spec_from_file_location("build", ROOT / "3_build_output.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)


def sh(*c):
    """ffmpeg는 공통 함수(-nostdin + 멈춤 감시)로, 나머지 명령은 그대로."""
    if c[0] == "ffmpeg":
        return ffmpeg(c[1:])
    r = subprocess.run(list(map(str, c)), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-1500:]
    return r


def frames_of(path):
    r = sh("ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
           "stream=nb_read_frames", "-of", "csv=p=0", path)
    return int(r.stdout.strip())


def psnr(a, b_):
    r = sh("ffmpeg", "-hide_banner", "-i", a, "-i", b_, "-lavfi",
           "[0:v]settb=expr=1001/24000,setpts=N[x];[1:v]settb=expr=1001/24000,setpts=N[y];[x][y]psnr", "-f", "null", "-")
    v = r.stderr.rsplit("average:", 1)[1].split()[0]
    return 100.0 if v == "inf" else float(v)


def pcm(path):
    r = ffmpeg(["-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"], binary=True)
    return np.frombuffer(r.stdout, np.float32)


def main():
    d = Path(tempfile.mkdtemp())
    b.CACHE, b.WS = d / "cache", d  # 캐시·작업 폴더를 임시로
    # 대화 클립: 움직이는 화면 + 크기가 다른 두 목소리(톤)를 이어 붙인 오디오 / B-roll 클립 / BGM
    sh("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=30",
       "-f", "lavfi", "-i", "sine=f=300:d=15,volume=6dB", "-f", "lavfi", "-i", "sine=f=300:d=15,volume=-14dB",
       "-filter_complex", "[1:a][2:a]concat=n=2:v=0:a=1[a]", "-map", "0:v", "-map", "[a]",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", d / "talk.mp4")
    sh("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "mandelbrot=s=640x360:r=30", "-t", "20",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", d / "broll.mp4")
    sh("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=220:d=40,volume=-6dB", d / "bgm.wav")
    clip = lambda name, audio: {"id": name, "name": f"{name}.mp4", "path": str(d / f"{name}.mp4"), "local": None,
                                "fps": 30.0, "fps_frac": "30/1", "can_slow": False, "duration": 20 if name == "broll" else 30,
                                "width": 640, "height": 360, "timecode": None, "has_audio": audio, "audio_channels": 1,
                                "audio_rate": 48000, "codec": "h264", "is_log": False, "camera": "x", "good": []}
    talk, broll = clip("talk", True), clip("broll", False)
    p = {**b.preset("vlog"), "subtitles": False, "sfx_volume_db": None}

    def timeline(d2=4):
        A = lambda t, s: b.item(talk, t, b.frames(s), vol=0, vol_set=False, n="A")
        B = lambda t, s: b.item(broll, t, b.frames(s), n="B")
        items = [B(2, 3), A(2, 5), A(20, d2), B(8, 3)]
        for k, it in enumerate(items, 1):
            it["n"] = str(k)
        b.split_edits(items, 0.8, 1.0)
        notes = []
        b.level_dialogue(items, notes)
        total = sum(it["dur"] for it in items)
        tracks = [(d / "bgm.wav", Fraction(0), Fraction(40), Fraction(0))]
        return items, tracks, b.aroll_ranges(items), total, notes

    items, tracks, ducks, total, notes = timeline()
    assert notes and "대화 음량 맞춤 2컷" in notes[0], notes  # 큰 목소리·작은 목소리 둘 다 -20 LUFS로
    g = {it["n"]: it["gain"] for it in items if it["gain"]}
    assert g["2"] < 0 < g["3"], g
    args = (items, tracks, ducks, [], [], [], total, d / "none.srt", (None, 0.0))
    rev, mas = d / "review.mp4", d / "master.mp4"
    b.render("t", p, b.profile("review", p, items), *args, rev, overlay=True)
    b.render("t", p, b.profile("master", p, items), *args, mas)
    n = frames_of(rev)
    assert n == frames_of(mas) == total, (n, frames_of(mas), total)  # 리뷰본·마스터 컷 경계(프레임) 일치
    assert b.profile("master", p, items)["W"] == 640  # 주 카메라 해상도 그대로(업스케일 없음)

    # 음량: -14 LUFS(±1), 트루피크 -1 dBTP 이하
    m = b.loudness(mas)
    assert abs(m["I"] + 14) <= 1.0 and m["TP"] <= -1.0, m

    # 컷 경계 오디오: 튐(급격한 샘플 변화)과 끊김(0.1초 이상 무음) 없음
    x = pcm(mas)
    diff = np.abs(np.diff(x))
    pos = b.positions(items)
    for f in pos[1:]:
        k = int(float(f * b.FRAME) * 48000)
        win = slice(max(k - 2400, 0), k + 2400)
        assert diff[win].max() <= diff.max() * 1.01 + 1e-6, "경계에서 튐"
        assert diff[win].max() < 0.2, f"경계 {k / 48000:.2f}s 튐 {diff[win].max()}"
    body = x[:len(x) - int((p["fade"]["out"] if p["fade"] else 0) * 48000)]  # 끝 페이드아웃(R6)은 일부러 무음으로 끝남
    quiet = np.convolve(np.abs(body) < 1e-4, np.ones(4800, int), "valid")
    assert quiet.max() < 4800, f"0.1초 이상 끊김 {np.argmax(quiet) / 48000:.2f}s"

    # 부분 재렌더: 3번 컷만 바꾸면 그 컷(과 J/L로 맞닿은 컷)만 새로 렌더되고, 결과는 캐시 없이 전체 렌더한 것과 같다
    items2, tracks2, ducks2, total2, _ = timeline(d2=3)
    args2 = (items2, tracks2, ducks2, [], [], [], total2, d / "none.srt", (None, 0.0))
    part = d / "part.mp4"
    out = []
    real_print = print
    import builtins
    builtins.print = lambda *a, **k: out.append(" ".join(map(str, a)))
    try:
        b.render("t", p, b.profile("review", p, items2), *args2, part)
    finally:
        builtins.print = real_print
    fresh = next(l for l in out if l.startswith("컷 "))
    assert "새로 렌더 2개" in fresh or "새로 렌더 1개" in fresh, fresh
    b.CACHE = d / "cache_clean"
    full = d / "full.mp4"
    b.render("t", p, b.profile("review", p, items2), *args2, full)
    assert frames_of(part) == frames_of(full) == total2
    assert psnr(part, full) >= 45, psnr(part, full)

    # 카톡용: 예산 이하로 (작은 예산으로 축소 검사)
    budget = int(1500 * 1000 / 8 * float(total * b.FRAME))  # 약 1.5Mbps 분량
    v, size = b.kakao(mas, d / "kakao.mp4", float(total * b.FRAME), budget=budget)
    assert size <= budget, (size, budget)
    print("render_test ok")


if __name__ == "__main__":
    main()
