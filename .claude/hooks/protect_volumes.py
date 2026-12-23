#!/usr/bin/env python3
"""PreToolUse 훅: /Volumes 아래 원본은 읽기만 허용한다. exit 2 = 도구 실행 차단(이유는 stderr).

- Write/Edit/MultiEdit/NotebookEdit: 대상이 /Volumes 아래면 차단.
- Bash: /Volumes를 언급하는 명령은 다음만 통과.
  · 읽기 전용 프로그램(ls, ffprobe 등), 원본을 입력(-i)으로만 쓰는 ffmpeg
  · 이 프로젝트의 파이프라인 스크립트와 tools/ 안의 스크립트 (실제 경로로 확인)
  · cp/ditto/rsync로 '외장하드 → 프로젝트 media/' 방향 복사 (다른 곳으로의 복사, 원본 삭제 옵션은 차단)
  그 외(rm, mv, touch, tee, 리다이렉션, 인라인 python·heredoc 등)는 차단.
shortcut: 변수·별칭으로 경로를 숨긴 명령은 못 잡는다. 그래서 모르는 프로그램은 기본 차단.
"""
import json
import os
import re
import shlex
import sys
from pathlib import Path

ROOT = "/Volumes"
PROJECT = Path(__file__).resolve().parents[2]
MEDIA = PROJECT / "media"
READ_ONLY = {"ls", "cat", "head", "tail", "less", "file", "stat", "du", "df", "find", "ffprobe", "mdls", "mediainfo",
             "shasum", "md5", "wc", "grep", "rg", "test", "[", "pwd", "realpath", "readlink", "basename",
             "dirname", "echo", "printf", "xxd", "od", "true"}
FIND_WRITES = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"}
PIPELINE = {PROJECT / n for n in ("0_import_media.py", "auto_edit.py", "1_scan_and_filter.py",
                                  "2_extract_context.py", "3_build_output.py", "selfcheck.py")}


def block(why):
    print(f"원본 보호 훅: {why} (/Volumes 아래는 읽기만 허용)", file=sys.stderr)
    sys.exit(2)


def resolve(p, cwd):
    return Path(os.path.normpath(os.path.join(cwd, os.path.expanduser(p))))


def inside(p, base):
    return p == base or base in p.parents


def check_bash(cmd, cwd):
    if ROOT not in cmd and not inside(Path(cwd), Path(ROOT)):
        return
    if "<<" in cmd:
        block("heredoc(인라인 스크립트) 안에서 /Volumes 경로를 다룸 — tools/에 파일로 저장해 실행할 것")
    if re.search(r">\s*[\"']?" + ROOT, cmd):
        block("/Volumes로 출력 리다이렉션")
    # 나머지 리다이렉션(2>&1, > log, < in)은 인자가 아니므로 떼고 해석 (/Volumes로 가는 건 위에서 이미 차단)
    cmd = re.sub(r"\d*>&\d+|\d*>>?\s*(\"[^\"]*\"|'[^']*'|[^\s;&|]+)|<\s*(\"[^\"]*\"|'[^']*'|[^\s;&|]+)", " ", cmd)
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|()")
    lex.whitespace_split = True
    try:
        tokens = list(lex)
    except ValueError:
        block("명령을 해석할 수 없음")
    parts = [[]]  # ; && || | ( ) 로 나뉜 단순 명령들
    for t in tokens:
        if t and all(ch in ";&|()" for ch in t):
            parts.append([])
        else:
            parts[-1].append(t)
    for args in parts:
        while args and re.match(r"^\w+=", args[0]):  # VAR=값 접두
            args.pop(0)
        if not args:
            continue
        prog = os.path.basename(args[0])
        if prog == "cd":  # 이후 상대 경로 해석 기준
            cwd = str(resolve(args[1], cwd)) if len(args) > 1 else os.path.expanduser("~")
            continue
        vol = lambda a: ROOT in a or inside(resolve(a, cwd), Path(ROOT))
        if not any(vol(a) for a in args[1:]) and not inside(Path(cwd), Path(ROOT)):
            continue
        if prog == "find" and FIND_WRITES & set(args):
            block("find로 /Volumes 파일 삭제/실행")
        if prog in READ_ONLY:
            continue
        if prog in ("ffmpeg", "ffprobe"):  # 원본은 -i 입력으로만
            bad = [a for i, a in enumerate(args) if i and vol(a) and args[i - 1] != "-i"]
            if bad:
                block(f"ffmpeg가 /Volumes 경로를 입력(-i)이 아닌 곳에 씀: {bad[0]}")
            continue
        if prog.startswith("python") and len(args) > 1 and not args[1].startswith("-"):
            script = resolve(args[1], cwd)
            if script in PIPELINE or inside(script, PROJECT / "tools"):
                continue  # 저장된 프로젝트 스크립트는 원본을 읽기만 함
            block(f"프로젝트 파이프라인/tools/ 밖의 스크립트가 /Volumes 경로를 다룸: {args[1]}")
        if prog in ("cp", "ditto", "rsync"):
            if any(a.startswith("--remove-source") for a in args):
                block("원본을 지우는 복사 옵션")
            ops = [a for a in args[1:] if not a.startswith("-")]
            if len(ops) >= 2 and inside(resolve(ops[-1], cwd), MEDIA) and not vol(ops[-1]):
                continue  # 외장하드 → 프로젝트 작업 폴더(media/) 복사만 허용
            block(f"'{prog}'는 외장하드 → {MEDIA} 방향 복사만 허용")
        block(f"'{prog}' 명령이 /Volumes 경로를 다룸")


data = json.load(sys.stdin)
tool, inp = data.get("tool_name"), data.get("tool_input") or {}
cwd = data.get("cwd") or os.getcwd()
if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
    p = inp.get("file_path") or inp.get("notebook_path")
    if isinstance(p, str) and inside(resolve(p, cwd), Path(ROOT)):
        block(f"{tool} 대상이 /Volumes 아래")
elif tool == "Bash":
    check_bash(inp.get("command", ""), cwd)
sys.exit(0)
