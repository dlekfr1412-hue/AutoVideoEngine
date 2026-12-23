"""Final Cut 편집용 사본(프록시): 원본 전부를 전체 길이 그대로 1080p H.264(.mov)로, 우리 색(Log LUT → 카메라 색 맞춤 → 룩)을 입혀서.
fps·길이·시작 타임코드는 원본과 같게(컷 위치가 1:1로 대응), 소리는 원본 스트림 그대로 복사. 원본은 읽기만 한다.
결과: workspace/{프로젝트}/proxies/<원본 이름>.mov, manifest 각 클립의 "proxy"에 대응표(경로·fps·길이·타임코드).
이미 만든(검증된) 사본은 건너뛰고, 실패는 failures.json에 기록하고 다음 파일로.

코덱: H.264 12Mbps(59.94p 20Mbps), GOP 1초 — M3에서 하드웨어 디코딩이라 FCP에서 부드럽고 약 21GB(ProRes Proxy는 약 63GB).

  .venv/bin/python tools/make_proxies.py --project 26.09.13.오키나와 [--only 0044 MVI_3520] [--estimate]
"""
import argparse
import json
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import color  # noqa: E402
from common import MANIFEST, WS, ffmpeg, ffprobe, hwdec, load_json, media, rotation_opts, save_failures, use_project  # noqa: E402

KBPS = {False: 12000, True: 20000}  # 고프레임(50p 이상)이면 True
STEP = "편집용 사본"
VERSION = 1  # 사본 만드는 방식(색·코덱)이 바뀌면 올림 → 다시 만듦


def proxy_dir():
    return WS / "proxies"


def proxy_name(c, clips):
    stem = Path(c["name"]).stem
    return f"{stem}.mov" if sum(Path(x["name"]).stem == stem for x in clips) == 1 else f"{c['id']}.mov"


def look():
    """vlog 프리셋 룩(EDL look이 있으면 그쪽) — 사본과 최종 렌더가 같은 색."""
    p = json.loads((ROOT / "presets.json").read_text())["vlog"]
    edl = load_json(WS / "edl_vlog.json", {}) or {}
    cfg = {**(p.get("look") or {}), **(edl.get("look") or {})}
    return cfg.get("name"), float(cfg.get("strength", 0))


def vf(c, lk):
    fit = "scale='if(gte(iw,ih),-2,1080)':'if(gte(iw,ih),1080,-2)'"  # 가로 1080p, 세로면 폭 1080
    return ",".join([fit, "setsar=1", *color.chain(c, *lk, tag="p"), "format=yuv420p"])


def info(path):
    """→ (fps 분수 문자열, 길이초, 프레임 수(mov/mp4 메타데이터), 타임코드)"""
    pr = ffprobe(path)
    v = next(s for s in pr["streams"] if s["codec_type"] == "video")
    tcode = v.get("tags", {}).get("timecode") or pr["format"].get("tags", {}).get("timecode") or next(
        (s["tags"]["timecode"] for s in pr["streams"] if s.get("tags", {}).get("timecode")), None)
    return v["r_frame_rate"], float(v.get("duration") or pr["format"]["duration"]), int(v.get("nb_frames") or 0), tcode


def verify(c, out):
    """사본이 원본과 1:1인지: fps 같음, 프레임 수 같음(±0), 타임코드 같음. → 문제 문자열 또는 None"""
    rate, dur, n, tcode = info(out)
    src_rate, _, src_n, _ = info(media(c))
    probs = []
    if Fraction(rate) != Fraction(c["fps_frac"]):
        probs.append(f"fps {rate} ≠ {c['fps_frac']}")
    if n != src_n:
        probs.append(f"프레임 수 {n} ≠ {src_n}")
    if (c.get("timecode") or None) != tcode:
        probs.append(f"타임코드 {tcode} ≠ {c.get('timecode')}")
    return "; ".join(probs) or None, {"fps": rate, "duration": round(dur, 4), "frames": n, "timecode": tcode}


def make(c, out, lk):
    tmp = out.with_suffix(".part.mov")
    high = c["fps"] >= 50
    ffmpeg(["-y", "-v", "error", *hwdec(c["codec"]), *rotation_opts(c), "-i", media(c),
            "-map", "0:v:0", "-map", "0:a?", "-map_metadata", "0", "-fps_mode", "passthrough",
            "-vf", vf(c, lk), "-c:v", "h264_videotoolbox", "-profile:v", "high", "-b:v", f"{KBPS[high]}k",
            "-g", str(round(c["fps"])), "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            *(["-timecode", c["timecode"]] if c.get("timecode") else []),
            "-c:a", "copy", "-movflags", "+faststart", str(tmp)],
           label=f"사본 {c['name']}", total=c["duration"], stall=300)
    tmp.rename(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("--only", nargs="*", help="이름 일부(예: 0044 MVI_3520)만")
    ap.add_argument("--estimate", action="store_true", help="예상 용량만")
    args = ap.parse_args()
    use_project()
    man = load_json(MANIFEST)
    clips = man["clips"]
    todo = [c for c in clips if not args.only or any(k in c["name"] for k in args.only)]
    est = sum(c["duration"] * (KBPS[c["fps"] >= 50] + 256) * 1000 / 8 for c in todo)
    print(f"사본 {len(todo)}개, 원본 길이 {sum(c['duration'] for c in todo) / 3600:.2f}시간 → 예상 {est / 1e9:.1f}GB")
    if args.estimate:
        return
    proxy_dir().mkdir(exist_ok=True)
    lk = look()
    print(f"색: Log LUT → 카메라 색 맞춤 → 룩 {lk[0]} {round(lk[1] * 100)}%")
    names = {c["name"] for c in todo}
    fails = [(f["file"], f["reason"]) for f in (load_json(WS / "failures.json", {}) or {}).get(STEP, []) if f["file"] not in names]
    done = made = 0
    for k, c in enumerate(todo, 1):
        out = proxy_dir() / proxy_name(c, clips)
        rec = c.get("proxy") or {}
        if out.exists() and rec.get("version") == VERSION and rec.get("ok"):
            done += 1
            continue
        try:
            if c["duration"] < 0.1:
                raise RuntimeError("원본 길이 0 (깨진 파일)")
            print(f"[{k}/{len(todo)}] {c['name']} ({c['duration'] / 60:.1f}분)", flush=True)
            make(c, out, lk)
            prob, meta = verify(c, out)
            c["proxy"] = {"path": str(out.relative_to(WS)), "version": VERSION, "ok": prob is None, **meta,
                          **({"problem": prob} if prob else {})}
            if prob:
                raise RuntimeError(f"원본과 1:1이 아님: {prob}")
            made += 1
        except (RuntimeError, SystemExit) as e:
            print(f"  ! 실패(건너뜀): {c['name']} — {str(e)[-300:]}", flush=True)
            fails.append((c["name"], str(e)[-500:]))
        MANIFEST.write_text(json.dumps(man, ensure_ascii=False, indent=1))  # 파일마다 저장(중단돼도 이어서)
    save_failures(STEP, fails)
    size = sum(f.stat().st_size for f in proxy_dir().glob("*.mov") if not f.name.endswith(".part.mov"))
    print(f"끝: 새로 {made}개, 이미 있음 {done}개, 실패 {len(fails)}개 — {proxy_dir()} ({size / 1e9:.1f}GB)")


if __name__ == "__main__":
    main()
