#!/bin/bash
# 원본 보호 훅 회귀 테스트. 실제 외장하드는 건드리지 않고, 존재하지 않는 가짜 경로로 훅 판정만 검사한다.
# 실행: bash tools/test_protect_hook.sh
cd "$(dirname "$0")/.." || exit 1
P=$PWD
H=.claude/hooks/protect_volumes.py
F=/Volumes/__fake_drive__
fail=0

judge() {  # judge <기대 exit> <설명> <tool_name> <입력키> <값> [cwd]
  local js
  js=$(/usr/bin/python3 -c 'import json,sys;print(json.dumps({"tool_name":sys.argv[1],"tool_input":{sys.argv[2]:sys.argv[3]},"cwd":sys.argv[4]}))' "$3" "$4" "$5" "${6:-$P}")
  printf '%s' "$js" | /usr/bin/python3 -I "$H" >/dev/null 2>/tmp/protect_hook_err
  local r=$?
  if [ "$r" = "$1" ]; then echo "PASS($r) $2"; else echo "FAIL(got $r want $1) $2: $(cat /tmp/protect_hook_err)"; fail=1; fi
}
b() { judge "$1" "$2" Bash command "$3" "$4"; }

echo "== 막혀야 함"
judge 2 "Write" Write file_path "$F/a.txt"
judge 2 "Edit" Edit file_path "$F/a.txt"
judge 2 "상대경로 Write (cwd가 외장하드)" Write file_path "a.txt" "$F"
b 2 "rm" "rm $F/a.mp4"
b 2 "rm -rf 따옴표" "rm -rf '$F'"
b 2 "mv(이름 변경)" "mv $F/a.mp4 $F/b.mp4"
b 2 "mv(외장하드 → 작업 폴더라도 이동은 금지)" "mv $F/a.mp4 $P/media/"
b 2 "cp → 데스크탑(작업 폴더 밖)" "cp $F/a.mp4 ~/Desktop/"
b 2 "cp → 프로젝트 안이지만 media 밖" "cp $F/a.mp4 $P/workspace/"
b 2 "cp → 외장하드 안" "cp $P/media/a.mp4 $F/"
b 2 "rsync --remove-source-files" "rsync -a --remove-source-files $F/ $P/media/x/"
b 2 "touch(새 파일)" "touch $F/new.txt"
b 2 "리다이렉션" "echo hi > $F/new.txt"
b 2 "리다이렉션 >>" "echo hi >>$F/new.txt"
b 2 "tee" "ls | tee $F/x.txt"
b 2 "find -delete" "find $F -name '*.tmp' -delete"
b 2 "cd 후 상대경로 rm" "cd $F && rm a.mp4"
b 2 "cwd가 외장하드일 때 rm" "rm a.mp4" "$F"
b 2 "ffmpeg 출력이 외장하드" "ffmpeg -i in.mp4 $F/out.mp4"
b 2 "인라인 python" "python3 -c \"open('$F/x','w')\""
b 2 "heredoc" "python3 - <<EOF
open('$F/x','w')
EOF"
b 2 "tools 밖의 스크립트" "python3 /tmp/tools/x.py $F"
b 2 "같은 이름의 가짜 파이프라인 스크립트" "python3 /tmp/auto_edit.py $F"
b 2 "chmod" "chmod 777 $F/a.mp4"
b 2 "체인 뒤쪽 rm" "ls $F; rm $F/a"

echo "== 통과해야 함"
b 0 "ls" "ls -la '$F/동영상'"
b 0 "ffprobe" "ffprobe -v error $F/a.mp4"
b 0 "ffmpeg 읽기(필터에 |)" "ffmpeg -ss 3 -i $F/a.mp4 -vf 'scale=320:-2,mpdecimate|null' -f null -"
b 0 "파이프라인(가져오기+스캔)" ".venv/bin/python auto_edit.py $F/신혼여행 --preset vlog --sort name"
b 0 "가져오기 스크립트" ".venv/bin/python 0_import_media.py $F/신혼여행"
b 0 "tools/ 분석 스크립트" ".venv/bin/python tools/inspect.py $F/a.mp4"
b 0 "cp 외장하드 → media" "cp -p $F/a.mp4 $P/media/신혼여행/"
b 0 "cp 외장하드 → media (상대경로)" "cp $F/a.mp4 media/신혼여행/"
b 0 "ditto 외장하드 → media" "ditto $F/신혼여행 media/신혼여행"
b 0 "rsync 외장하드 → media" "rsync -a $F/신혼여행/ media/신혼여행/"
b 0 "cp 외장하드 → media + 2>&1" "cd $P && cp $F/a.mp4 media/ 2>&1; echo done"
b 2 "cp 외장하드 → 데스크탑 + 2>&1" "cp $F/a.mp4 ~/Desktop/ 2>/dev/null"
b 0 "find 읽기" "find $F -name '*.mp4' | head"
b 0 "/Volumes 무관 rm" "rm -rf workspace/render_x"
judge 0 "프로젝트 Write" Write file_path "$P/x.txt"

[ $fail = 0 ] && echo "ALL PASS" || { echo "SOME FAILED"; exit 1; }
