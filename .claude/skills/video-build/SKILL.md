---
name: video-build
description: EDL로 리뷰본·cut_list·SRT·FCPXML을 새 버전 폴더에 빌드하고 selfcheck 후 요약한다. Final Cut 작업 방식이면 렌더 없이 편집용 사본을 가리키는 묶음 FCPXML(오프닝·본편)에 프로젝트를 넣는다(--fcp). /video-build <프리셋> [--project 이름] [--no-overlay] [--burn-subs] [--srt 고친.srt] [--fcp 묶음.fcpxml --fcp-name 이름]
argument-hint: <프리셋> [--project 이름] [빌드 옵션]
disable-model-invocation: true
model: sonnet
---

# /video-build

인자: `$ARGUMENTS` — 프리셋 다음 옵션은 그대로 넘긴다. README.md의 "렌더: 리뷰본과 최종본", "출력", "프레임레이트와 슬로우모션"을 참고한다.

## 순서

1. **프로젝트 확인:** `--project`가 없으면 `workspace/.last_project`. 어떤 프로젝트인지 먼저 말한다. `workspace/{프로젝트}/edl_{프리셋}.json`이 없으면 멈추고 EDL부터 쓰자고 한다(video-edl).
2. **빌드:** `.venv/bin/python auto_edit.py --project <이름> --preset <프리셋> [옵션]`
   - 결과는 `output/{프로젝트}/{프리셋}/{버전}_{MMDD}_{NN}/` (같은 날 다시 빌드하면 순번 증가).
   - **fps 불일치로 멈추면** 목록(어떤 컷이 어떤 fps)을 그대로 보여 주고, `--fps-ok`로 진행할지 사용자에게 묻는다. 스스로 붙이지 않는다.
   - 렌더는 진행률을 출력한다. 출력 변화 없이 5분이 지나면 멈춘 것으로 보고 알린다.
   - 원본 경로를 못 찾으면(복사본·외장하드 둘 다 없음) 외장하드 연결을 요청하고 멈춘다.
3. **selfcheck:** `.venv/bin/python selfcheck.py` (약 4분). 실패하면 출력과 함께 알리고 멈춘다.
4. **요약** (빌드 폴더의 `build_{프리셋}.log`, `cut_list.md`, `subtitle_review.md`):
   - 결과 폴더 경로, 리뷰본 길이, 컷 수(자동 삽입 'Na' 포함 여부), 출력 fps와 주 카메라
   - BGM: 곡, 구간, 고른 이유(자동 선곡이면 시드)
   - 음량: 믹스 → 최종 LUFS/dBTP
   - 자막: 확인 필요 / 버린 자막 개수, 사전 교정
   - 경고(건너뛴 컷, 비전 태그 없음 등)
5. 수정은 `/video-revise "17번 빼고 23번은 1초 짧게"`처럼 컷 번호로, 최종본은 `/video-final <프리셋>`.

## Final Cut 편집용 (작업 방식 2026-10-28, README "Final Cut 왕복 편집")

- 사본이 없으면 먼저 `.venv/bin/python tools/make_proxies.py --project <이름>`(오래 걸림, 진행 로그 확인, 이미 만든 것은 건너뜀).
- `.venv/bin/python auto_edit.py --project <이름> --preset <프리셋> --fcp workspace/<이름>/fcp/<묶음>.fcpxml --fcp-name <프로젝트>` — 렌더 없음. 본편은 `--drop-preview`(예전 미리보기 컷·시작 타이틀 빼기), 오프닝은 오프닝 EDL로(`--edl`).
- 보고: 묶음 파일 경로, 프로젝트 이름·컷 수·길이, 이벤트 클립 수(사본이 없는 클립은 빠짐), FCP에서 가져오는 방법(파일 > 가져오기 > XML). 사용자가 다듬어 내보내면 `/video-import-fcp`.
