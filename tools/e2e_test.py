"""전체 빌드(3_build_output.main) 합성 통합 테스트. selfcheck.py가 부른다. 실제 workspace·bgm·외장하드는 건드리지 않음.

vlog 리뷰본(설정 샷·J/L·환청 제거·컷 번호 표시·룩 비교) / wedding 리뷰본(레터박스·플래시·폴라로이드·타이포) /
highlight cinematic 최종본(마스터 + 카톡용, 내장 자막) → 결과물·cut_list·SRT·FCPXML DTD 확인.
"""
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import common  # noqa: E402
from common import duration, ffmpeg  # noqa: E402
import subs  # noqa: E402


def sh(*c):
    """ffmpeg는 공통 함수(-nostdin + 멈춤 감시)로, 나머지 명령은 그대로."""
    if c[0] == "ffmpeg":
        return ffmpeg(c[1:])
    r = subprocess.run(list(map(str, c)), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-1500:]
    return r


def main():
    D = Path(tempfile.mkdtemp())
    # 대화 클립 소리: 0~15초 말소리(맥 음성 합성) / 15~30초 음악(화음) / 30~40초 말소리
    # Flo·Eddy는 목록에만 있고 빈 파일(0.016초)을 만듦 → 실제로 소리가 나는 Yuna. 만든 음성이 1초 미만이면 바로 실패
    sh("say", "-v", "Yuna", "-o", D / "speech.aiff", "오늘 결혼식에 와 주셔서 정말 감사합니다 두 사람을 축복해 주세요 여기는 로마입니다")
    sec = duration(D / "speech.aiff")
    assert sec >= 1, f"say 음성이 비어 있음({sec:.3f}초) — 이 맥에 Yuna 음성이 설치돼 있는지 확인"
    # 무한 반복(-stream_loop -1) 대신 횟수를 정한 반복 → 입력이 비어도 끝남
    sh("ffmpeg", "-v", "error", "-i", D / "speech.aiff", "-af", f"aloop=loop={int(15 // sec) + 1}:size={int(sec * 22050) + 1}",
       "-t", "15", "-ar", "48000", "-ac", "1", D / "s1.wav")
    sh("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "aevalsrc=0.2*sin(2*PI*220*t)+0.15*sin(2*PI*277*t)+0.1*sin(2*PI*330*t):d=15:s=48000",
       D / "m.wav")
    sh("ffmpeg", "-v", "error", "-i", D / "s1.wav", "-i", D / "m.wav", "-i", D / "s1.wav", "-filter_complex",
       "[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]", "-map", "[a]", "-t", "40", D / "talk.wav")
    sh("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=40", "-i", D / "talk.wav",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", D / "talk.mp4")
    sh("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "mandelbrot=s=1280x720:r=30", "-t", "40", "-c:v", "libx264",
       "-pix_fmt", "yuv420p", D / "broll.mp4")
    (D / "bgm" / "chill").mkdir(parents=True)
    sh("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=220:d=60,volume=-6dB", D / "bgm" / "chill" / "song.wav")
    common.BGM_DIR = D / "bgm"
    import bgm_library  # 합성 BGM 폴더 기준으로 (실제 bgm/은 건드리지 않음)
    bgm_library.scan(log=lambda *_: None)
    spec = importlib.util.spec_from_file_location("b", ROOT / "3_build_output.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    b.OUT, b.WS, b.CACHE, b.MANIFEST = D / "out", D / "ws", D / "ws" / "cache", D / "ws" / "manifest.json"
    b.use_project = lambda: "e2e"  # 실제 workspace/.last_project를 건드리지 않게
    b.color.WS, b.color.MATCH_FILE = b.WS, b.WS / "color_match.json"  # 카메라설정·색 맞춤도 임시 폴더로
    subs.WS, subs.FIXES = b.WS, D / "ws" / "fix.json"
    (b.WS / "transcripts").mkdir(parents=True)
    G = [[0, 20, 0.8, 1.0, "Medium", "static", "center"], [20, 40, 0.8, 0.5, "Wide", "static", "none"]]
    clip = lambda n, audio: {"id": n, "name": f"{n}.mp4", "path": str(D / f"{n}.mp4"), "local": None, "fps": 30.0,
                             "fps_frac": "30/1", "can_slow": False, "duration": 40, "width": 1280, "height": 720,
                             "timecode": None, "has_audio": audio, "audio_channels": 1, "audio_rate": 48000,
                             "codec": "h264", "is_log": False, "camera": "x", "good": G, "phash": "",
                             "time": "2026-05-01T10:00:00+00:00", "created": "2026-05-01T10:00:00+00:00"}
    b.MANIFEST.write_text(json.dumps({"clips": [clip("talk", True), clip("broll", False)]}))
    (b.WS / "transcripts" / "talk.json").write_text(json.dumps(
        [{"start": 2.0, "end": 5.0, "text": "여기는 로마입니다"}, {"start": 6, "end": 8, "text": "감사합니다."},
         {"start": 18, "end": 20, "text": "아멘"}], ensure_ascii=False))
    edls = {
        "vlog": {"bgm": "song.wav", "clips": [
            {"clip_id": "talk", "in": 2, "out": 9, "chapter": "ROMA", "reason": "대화"},
            {"clip_id": "broll", "in": 22, "out": 29, "volume_db": -96, "reason": "풍경", "sfx": "highlight", "music": True},
            {"clip_id": "talk", "in": 16, "out": 21, "reason": "공연"}]},
        "wedding": {"bgm": "song.wav", "titles": {"open": "Our Wedding", "close": "Thank you"}, "clips": [
            {"clip_id": "broll", "in": 22, "out": 26, "reason": "입장"},
            {"clip_id": "broll", "in": 27, "out": 31, "chapter": "서약", "reason": "서약", "title": "Forever"},
            {"clip_id": "broll", "in": 32, "out": 36, "reason": "분할",
             "split": [{"clip_id": "talk", "in": 3}, {"clip_id": "broll", "in": 10}]}]},
        "highlight": {"style": "cinematic", "clips": [  # 곡 지정 없음 → 라이브러리에서 자동 선곡
            {"clip_id": "broll", "in": 22, "out": 25, "reason": "첫 컷"},
            {"clip_id": "talk", "in": 3, "out": 6, "peak": True, "reason": "웃음"},
            {"clip_id": "broll", "in": 30, "out": 34, "reason": "끝"}]},
    }
    log = []
    for preset, final in (("vlog", False), ("wedding", False), ("highlight", True), ("vlog", True)):
        p = b.WS / f"edl_{preset}.json"
        p.write_text(json.dumps(edls[preset], ensure_ascii=False))
        sys.argv = ["x", "--preset", preset, "--edl", str(p), "--order-ok"] + (["--final"] if final else [])  # 합성 EDL은 같은 클립을 순서 없이 씀
        b.SUB_LOG.clear()
        out_before = sys.stdout
        b.main()
        sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__
        log.append(out_before)
    v, vf = (b.OUT / "vlog" / n for n in sorted(p.name for p in (b.OUT / "vlog").iterdir()))
    w = next((b.OUT / "wedding").iterdir())
    h = next((b.OUT / "highlight").iterdir())
    for f in ["review_vlog.mp4", "cut_list.md", "look_compare.jpg", "vlog.fcpxml", "vlog_subtitles.srt",
              "vlog_subtitles.map.json", "edl_vlog.json", "build_vlog.log", "gfx"]:
        assert (v / f).exists(), f
    cl = (v / "cut_list.md").read_text()
    assert "| 1a |" not in cl and "| 1 |" in cl and "| 2 |" in cl and "J컷" in cl and "L컷" in cl, cl  # vlog는 자동 설정 샷 없음
    srt = (v / "vlog_subtitles.srt").read_text()
    assert "로마" in srt and "감사합니다" in srt and "아멘" not in srt, srt  # 말소리 속 인사는 남김, 음악 속 환청은 버림
    review = (v / "subtitle_review.md").read_text()
    assert "## 확인 필요 (1)" in review and "감사합니다" in review and "## 버린 자막 (1)" in review and "음악 구간" in review, review
    assert "환청 제거" in (v / "build_vlog.log").read_text()
    # vlog 최종본 자막 기본값: 마스터 내장(embed), 카톡용 굽기(burn → 자막 트랙 없음)
    streams = lambda f: sh("ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", f).stdout.split()
    assert "subtitle" in streams(vf / "vlog_master.mp4") and "subtitle" not in streams(vf / "vlog_kakao.mp4")
    assert (w / "review_wedding.mp4").exists() and (w / "look_compare.jpg").exists()
    master, kakao = h / "highlight_master.mp4", h / "highlight_kakao.mp4"
    r = sh("ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height,profile", "-of", "csv=p=0", master)
    assert "hevc" in r.stdout and "1280,720" in r.stdout and "Main 10" in r.stdout, r.stdout
    r = sh("ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height", "-of", "csv=p=0", kakao)
    assert "h264,1280,720" in r.stdout and kakao.stat().st_size <= b.KAKAO_BYTES, r.stdout
    assert "-14." in (h / "build_highlight.log").read_text()  # 음량 측정값이 로그에
    hl = (h / "cut_list.md").read_text()
    assert "## BGM" in hl and "chill/song.wav" in hl and "자동 선곡" in hl, hl[:800]  # 고른 곡과 이유가 맨 위에
    assert "EDL 지정곡" in (v / "cut_list.md").read_text()
    use = json.loads((D / "bgm" / "usage.json").read_text())
    assert "chill/song.wav" in use and {r["video"].split(":")[1] for r in use["chill/song.wav"]} >= {"vlog", "highlight"}
    dtd = ROOT / "dtd" / "fcpxml-1.11.dtd"
    sh("xmllint", "--noout", "--dtdvalid", dtd, v / "vlog.fcpxml", w / "wedding.fcpxml", h / "highlight.fcpxml")
    print("e2e_test ok")


if __name__ == "__main__":
    main()
