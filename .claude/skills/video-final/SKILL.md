---
name: video-final
description: 확정된 EDL로 최종본(마스터 HEVC 10bit 보관용 + 카톡용 1080p 300MB 이하, 300MB에서 화질을 못 지키면 대신 공유용 1080p 8Mbps)을 렌더하고 음량·길이·해상도를 확인해 보고한다. /video-final <프리셋> [해상도] [자막 방식]
argument-hint: <프리셋> [해상도: 원본|1440|1080] [자막: embed|burn|none] [--project 이름]
disable-model-invocation: true
model: sonnet
---

# /video-final

인자: `$ARGUMENTS`. README.md의 "렌더: 리뷰본과 최종본", "오디오", "출력"을 참고한다.

## 순서

1. **프로젝트 확인:** `--project` 또는 `workspace/.last_project`를 먼저 말한다. EDL이 마지막 리뷰본 뒤로 바뀌었으면 리뷰본부터 다시 보자고 제안한다.
2. **옵션:**
   - 해상도: 기본은 주 카메라 원본 해상도. `1440`·`1080`이면 `--master-height 1440`처럼 넘긴다(낮추기만, 업스케일 없음).
   - 자막: 마스터 `--subs embed|burn|none`(기본 embed), 카톡용·공유용 `--kakao-subs`(기본 burn). 하나만 말하면 마스터에 적용하고 카톡용·공유용은 기본값.
3. **렌더:** `.venv/bin/python auto_edit.py --project <이름> --preset <프리셋> --final [--master-height N] [--subs X]`
   - Final Cut에서 가져온 편집이면 `--edl workspace/<이름>/fcp/edl_vlog_fcp.json`(고정 EDL — 자동 편집 없이 그대로, 오프닝이 있으면 합쳐서). `/video-import-fcp`의 변경요약을 사용자가 확인한 뒤에만.
   - 오래 걸린다(4K 10분 영상 ≈ 수십 분). 진행 로그를 보고, 출력 변화 없이 5분이면 멈춘 것으로 보고 알린다.
   - 약 15분 이상이면 300MB 카톡용은 화질을 못 지켜서 만들지 않고 **공유용**(`{프리셋}_공유용.mp4`, 1080p 8Mbps, 자막 굽기, 구글 드라이브 링크용)을 만든다. 빌드 로그에 이유가 나온다.
   - fps 불일치로 멈추면 목록을 보여 주고 묻는다.
4. **확인** (새 빌드 폴더의 `{프리셋}_master.mp4`(보관용), `{프리셋}_kakao.mp4` 또는 `{프리셋}_공유용.mp4`):
   - 해상도·코덱·fps: `ffprobe -v error -show_entries stream=codec_name,width,height,r_frame_rate,profile -of csv=p=0 <파일>`
   - 길이: 마스터·카톡용(공유용)·리뷰본 길이가 같은지(±1프레임)
   - 음량: 빌드 로그의 최종 측정값이 -14 LUFS(±1), -1 dBTP 이하인지. 필요하면 `ffmpeg -nostdin -i <파일> -af ebur128=peak=true -f null -`로 다시 잰다(읽기만).
   - 카톡용 용량 300MB 이하(공유용은 약 8Mbps), H.264 High 4.1, 자막 트랙(embed면 마스터에 subtitle 스트림)
5. **보고:** 두 파일 경로·용량·해상도·길이·LUFS/dBTP, 자막 방식, 문제가 있으면 무엇이 기준을 벗어났는지. 고치지 말고 알린 뒤 멈춘다.
