#!/bin/bash
# 마스터 코덱 비교: 같은 기준 영상(무손실)을 후보 코덱으로 인코딩해 렌더 시간·용량·화질(VMAF/SSIM)을 잰다.
# 실행: bash tools/bench_master_codec.sh <기준으로 쓸 영상> <시작초> [가로x세로]
set -e
SRC=$1; SS=${2:-60}; RES=${3:-2688x1512}
W=${RES%x*}; H=${RES#*x}
T=$(mktemp -d)
echo "기준: $SRC ${SS}초부터 10초, ${W}x${H}, 23.976p"
ffmpeg -v error -y -ss "$SS" -t 10 -i "$SRC" -an -vf "scale=$W:$H:flags=lanczos,fps=24000/1001,format=yuv420p10le" -c:v ffv1 "$T/ref.mkv"
enc() {  # enc <이름> <확장자> <인코더 인자...>
  local name=$1 ext=$2; shift 2
  local s=$(date +%s.%N)
  ffmpeg -v error -y -i "$T/ref.mkv" "$@" "$T/$name.$ext"
  local e=$(date +%s.%N)
  local mb=$(stat -f %z "$T/$name.$ext")
  local q=$(ffmpeg -hide_banner -i "$T/$name.$ext" -i "$T/ref.mkv" -lavfi "[0:v]settb=expr=1001/24000,setpts=N,format=yuv420p10le[a];[1:v]settb=expr=1001/24000,setpts=N,format=yuv420p10le[b];[a][b]libvmaf=n_threads=8" -f null - 2>&1 | grep -o "VMAF score: [0-9.]*" | grep -o "[0-9.]*$")
  local ss=$(ffmpeg -hide_banner -i "$T/$name.$ext" -i "$T/ref.mkv" -lavfi "[0:v]settb=expr=1001/24000,setpts=N,format=yuv420p10le[a];[1:v]settb=expr=1001/24000,setpts=N,format=yuv420p10le[b];[a][b]ssim" -f null - 2>&1 | grep -o "All:[0-9.]*" | cut -d: -f2)
  printf "%-26s 렌더 %5.1f초/10초  비트레이트 %6.1f Mbps  10분당 %6.1f GB  VMAF %s  SSIM %s\n" "$name" "$(echo "$e - $s" | bc)" "$(echo "$mb*8/10/1000000" | bc -l)" "$(echo "$mb*60/1024/1024/1024" | bc -l)" "$q" "$ss"
}
enc prores422hq_vt  mov -c:v prores_videotoolbox -profile:v hq -pix_fmt p210le
enc prores422_vt    mov -c:v prores_videotoolbox -profile:v standard -pix_fmt p210le
enc hevc10_vt_q65   mp4 -c:v hevc_videotoolbox -profile:v main10 -q:v 65 -pix_fmt p010le -tag:v hvc1
enc hevc10_vt_60M   mp4 -c:v hevc_videotoolbox -profile:v main10 -b:v 60M -pix_fmt p010le -tag:v hvc1
enc hevc10_x265_crf18 mp4 -c:v libx265 -preset medium -crf 18 -pix_fmt yuv420p10le -tag:v hvc1 -x265-params log-level=error
enc h264_x264_crf16 mp4 -c:v libx264 -preset slow -crf 16 -pix_fmt yuv420p
rm -rf "$T"
