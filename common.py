"""공통 경로/헬퍼. 원본 영상은 읽기만 한다 (복사·수정·이동 금지).

ffmpeg는 반드시 ffmpeg() / ffmpeg_stream()으로만 부른다(selfcheck가 확인): -nostdin을 항상 붙이고,
진행(출력 시각·크기)이 STALL_SEC 동안 그대로면 멈춘 것으로 보고 종료한다. 맥에는 timeout 명령이 없어 파이썬으로 감시.
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSION = "v3"  # 빌드 결과 폴더 output/{프로젝트}/{프리셋}/{VERSION}_{MMDD}_{NN}/
WORKSPACE = ROOT / "workspace"
OUTPUT = ROOT / "output"
LAST_PROJECT = WORKSPACE / ".last_project"
BGM_DIR = ROOT / "bgm"
LUT_DIR = ROOT / "luts"
SFX_DIR = ROOT / "sfx"
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mxf", ".mts"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".aif", ".aiff"}
MOODS = ("upbeat", "chill", "emotional", "funny", "epic")  # bgm/ 하위 분위기 폴더 (epic은 지정할 때만)
SFX_KINDS = ("transition", "text_pop", "highlight")  # sfx/ 하위 효과음 폴더
STALL_SEC = 300  # 출력 변화 없이 이만큼 지나면 멈춤으로 판단

for d in (WORKSPACE, OUTPUT, BGM_DIR, LUT_DIR, SFX_DIR, *(BGM_DIR / m for m in MOODS), *(SFX_DIR / k for k in SFX_KINDS)):
    d.mkdir(exist_ok=True)


def project_name(src):
    """원본 폴더 → 프로젝트 이름 (폴더명, 한글은 NFC로 맞춤: 외장하드 경로는 NFD일 수 있음)."""
    return unicodedata.normalize("NFC", Path(src).resolve().name)


def _project_arg():
    for i, a in enumerate(sys.argv):
        if a == "--project" and i + 1 < len(sys.argv):
            return unicodedata.normalize("NFC", sys.argv[i + 1])
        if a.startswith("--project="):
            return unicodedata.normalize("NFC", a.split("=", 1)[1])


# 프로젝트: --project 옵션 > 마지막에 쓴 프로젝트. 모든 모듈이 import 때 WS를 가져가므로 여기서 한 번 정한다
PROJECT_ARG = _project_arg()
PROJECT = PROJECT_ARG or (LAST_PROJECT.read_text().strip() if LAST_PROJECT.exists() else None)
WS = WORKSPACE / (PROJECT or "_없음")      # workspace/{프로젝트}/: manifest, context, 대본, EDL, 분석 캐시
OUT = OUTPUT / (PROJECT or "_없음")        # output/{프로젝트}/{프리셋}/...
MANIFEST = WS / "manifest.json"


def projects():
    return sorted(p.name for p in WORKSPACE.iterdir() if p.is_dir() and not p.name.startswith(("_", ".")))


def use_project():
    """파이프라인 스크립트 시작 때: 어떤 프로젝트인지 먼저 출력하고, 마지막에 쓴 프로젝트로 기록."""
    if not PROJECT:
        raise SystemExit(f"프로젝트를 --project로 지정하세요. 있는 프로젝트: {', '.join(projects()) or '없음'}")
    if not PROJECT_ARG and not WS.exists():
        raise SystemExit(f"마지막에 쓴 프로젝트 '{PROJECT}'의 작업 폴더가 없습니다. --project로 지정하세요: {', '.join(projects())}")
    print(f"프로젝트: {PROJECT}" + ("" if PROJECT_ARG else "  (--project 생략 → 마지막에 쓴 프로젝트)"), flush=True)
    WS.mkdir(parents=True, exist_ok=True)
    LAST_PROJECT.write_text(PROJECT)
    return PROJECT


def save_failures(step, fails):
    """단계별 실패 [(파일, 이유)] → workspace/{프로젝트}/failures.json. 다시 실행하면 그 단계 목록만 새로 씀."""
    path = WS / "failures.json"
    data = load_json(path, {})
    data[step] = [{"file": f, "reason": r} for f, r in fails]
    save_json(path, data)
    if fails:
        print(f"  ! {step}: {len(fails)}개 실패, 건너뜀 → {path}", flush=True)


def run_limited(cmd, limit):
    """자식 프로세스를 limit초 안에 끝내게 실행(출력은 그대로 보임). 넘으면 프로세스 묶음째 종료. → 실패 이유, 성공이면 None.
    ffmpeg 밖(Whisper 등)에서 멈추는 경우용: 파일 하나가 멈춰도 그 파일만 실패로 남기고 다음으로 가게."""
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        code = proc.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        return f"{limit // 60}분 안에 끝나지 않아 멈춤"
    except BaseException:  # Ctrl-C 등: 자식도 함께 정리
        os.killpg(proc.pid, signal.SIGKILL)
        raise
    return f"종료 코드 {code}" if code else None


class Stalled(RuntimeError):
    """ffmpeg가 STALL_SEC 동안 진행이 없어 강제 종료됨."""


def _progress(path):
    """-progress 파일의 마지막 진행 값(시각·크기·프레임). 바뀌지 않으면 멈춘 것."""
    try:
        text = Path(path).read_text()
    except OSError:
        return None
    keys = ("out_time_us=", "total_size=", "frame=")
    return tuple(next((l for l in reversed(text.splitlines()) if l.startswith(k)), "") for k in keys)


def ffmpeg(args, stall=STALL_SEC, binary=False, check=True, label=None, total=None):
    """ffmpeg 공통 입구. args는 'ffmpeg' 다음 인자들. → subprocess.CompletedProcess
    total(초)을 주면 10%마다 진행률을 출력한다 (긴 렌더가 도는 중인지 보이게)."""
    fd, prog = tempfile.mkstemp(suffix=".progress")
    os.close(fd)
    cmd = ["ffmpeg", "-nostdin", "-progress", prog, "-stats_period", "1", *map(str, args)]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=not binary)
    seen, last, shown = None, time.time(), 0
    try:
        while True:
            try:
                out, err = proc.communicate(timeout=1)
                break
            except subprocess.TimeoutExpired:
                state = _progress(prog)
                if state != seen:
                    seen, last = state, time.time()
                    if total and state and state[0]:
                        pct = int(int(state[0].split("=")[1] or 0) / 1e6 / total * 100)
                        if pct >= shown + 10 and pct <= 100:
                            shown = pct // 10 * 10
                            print(f"    … {label or 'ffmpeg'} {shown}%", flush=True)
                elif time.time() - last > stall:
                    proc.kill()
                    proc.communicate()
                    raise Stalled(f"ffmpeg가 {stall}초 동안 진행이 없어 멈춘 것으로 보고 종료: "
                                  f"{label or ' '.join(map(str, args))[:300]}")
    finally:
        os.unlink(prog)
    r = subprocess.CompletedProcess(cmd, proc.returncode, out, err)
    if check and r.returncode:
        e = err.decode(errors="replace") if binary else err
        raise SystemExit(f"ffmpeg 실패:\n{' '.join(cmd)[:3000]}\n{e[-2000:]}")
    return r


class _Watch:
    """스트리밍 읽기용 감시: tick()이 stall초 동안 없으면 프로세스를 죽인다."""
    def __init__(self, proc, stall):
        self.proc, self.stall, self.last, self.stalled = proc, stall, time.time(), False
        threading.Thread(target=self._run, daemon=True).start()

    def tick(self):
        self.last = time.time()

    def _run(self):
        while self.proc.poll() is None:
            if time.time() - self.last > self.stall:
                self.stalled = True
                self.proc.kill()
                return
            time.sleep(1)


def ffmpeg_stream(args, stall=STALL_SEC):
    """stdout을 조금씩 읽는 ffmpeg(프레임·PCM 스트리밍). → (Popen, watch). 읽을 때마다 watch.tick(),
    끝나면 watch.stalled를 확인한다."""
    proc = subprocess.Popen(["ffmpeg", "-nostdin", *map(str, args)], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return proc, _Watch(proc, stall)


def load_json(p, default=None):
    p = Path(p)
    return json.loads(p.read_text()) if p.exists() else default


def save_json(p, data):
    Path(p).write_text(json.dumps(data, ensure_ascii=False, indent=2))


def presets():
    return json.loads((ROOT / "presets.json").read_text())


def preset(name):
    ps = presets()
    if name not in ps:
        raise SystemExit(f"알 수 없는 프리셋: {name} (가능: {', '.join(ps)})")
    return ps[name]


def ffprobe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise RuntimeError(f"ffprobe 실패: {path}: {r.stderr.strip()}")
    return json.loads(r.stdout)


def duration(path):
    """미디어 길이(초). 읽을 수 없으면 0 → 호출하는 쪽에서 경고 후 건너뜀(반복 재생 무한 대기 방지)."""
    try:
        return float(ffprobe(path)["format"].get("duration") or 0)
    except (RuntimeError, subprocess.TimeoutExpired, ValueError, KeyError):
        return 0.0


def media(c):
    """분석·렌더에 쓸 실제 파일: media/ 복사본 → 없으면 외장하드 원본(c["path"]) → 경로설정.json(source_dir).
    모두 없으면 멈춤."""
    candidates = [c.get("local"), c.get("path")]
    cfg = load_json(WS / "경로설정.json", {})
    src_dir = cfg.get("source_dir")
    if src_dir:
        rel = c.get("rel") or c.get("name")
        if rel:
            candidates.append(str(Path(src_dir) / rel))
        if c.get("name"):
            candidates.append(str(Path(src_dir) / c["name"]))
    for p in candidates:
        if p and Path(p).exists():
            return p
    raise SystemExit(f"읽을 파일 없음: {c['name']} — media/ 복사본이 없고 외장하드도 연결돼 있지 않습니다. "
                     f"외장하드를 연결하거나 앱에서 원본 폴더 위치를 다시 지정해 주세요 ({c['path']})")


def tc(sec):
    """초 → 00:01:23.45"""
    cs = round(sec * 100)
    return f"{cs // 360000:02d}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def bgm_files():
    return sorted(p for p in BGM_DIR.rglob("*") if p.suffix.lower() in AUDIO_EXT and not p.name.startswith("."))


def bgm_path(name):
    """EDL의 bgm 이름 → 파일. 'emotional/곡.mp3' 또는 파일명만 써도 분위기 폴더에서 찾음."""
    p = BGM_DIR / name
    if p.exists():
        return p
    found = [f for f in bgm_files() if f.name == Path(name).name]
    if not found:
        raise SystemExit(f"BGM 없음: {name} (bgm/ 아래)")
    return found[0]


def shoot_day(c, t=0.0):
    """촬영 날짜: 맥 시간대, 새벽 4시 전은 전날 (빌드의 날짜별 곡·날짜 전환과 스토리보드가 같이 씀). 시각 정보가 없으면 None."""
    try:
        x = datetime.fromisoformat(c.get("time") or c["created"]).astimezone()
    except (KeyError, TypeError, ValueError):
        return None
    return (x + timedelta(seconds=t) - timedelta(hours=4)).date()


def rotation_fixes(ws=None):
    """workspace/{프로젝트}/회전수정.txt: '파일명 = 무시' → 회전 정보를 무시할 파일 이름(확장자 빼고, 소문자) 집합."""
    path = (ws or WS) / "회전수정.txt"
    out = set()
    if path.exists():
        for line in path.read_text().splitlines():
            name, eq, val = (x.strip() for x in line.split("#", 1)[0].partition("="))
            if eq and val in ("무시", "ignore", "0"):
                out.add(Path(name).stem.lower())
    return out


def rotation_opts(c):
    """입력 옵션: 회전수정.txt에서 '무시'한 파일이면 ['-noautorotate'] (가로로 찍었는데 세로로 기록된 액션5 파일)."""
    return ["-noautorotate"] if c.get("rotation") and Path(c["name"]).stem.lower() in rotation_fixes() else []


def hwdec(codec):
    """H.264는 CPU 디코딩이 VideoToolbox보다 빠름(M3 실측 4배, 프레임 다운로드 비용). HEVC 등만 하드웨어."""
    return [] if codec == "h264" else ["-hwaccel", "videotoolbox"]
