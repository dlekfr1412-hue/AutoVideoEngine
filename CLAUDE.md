# AutoVideoEngine

외장하드 원본 → Python + FFmpeg 자동 편집 → 최종 영상 + FCPXML. Claude는 EDL(`workspace/{프로젝트}/edl_{preset}.json`)을 작성한다 — 쓰기 전에 video-edl 스킬을 먼저 읽는다.
**영상 작업 전 반드시 읽을 것: 루트 [`취향_프로필.md`](취향_프로필.md)** — 사용자 편집 취향의 단일 기준(확정 규칙 기본 적용, 후보 규칙은 [후보 ID] 표시, 충돌은 질문, 작업 끝마다 '새로 배운 규칙 / 확인할 것' 요약). Final Cut에서 사용자가 만진 것은 덮어쓰지 않는다(P-01).
**작업 방식(사용자 지시 2026-10-30 업데이트):** 외장하드 원본을 맥 로컬(`media/<프로젝트>/`)로 가져와 스캔·컨텍스트 추출 → EDL → 로컬 원본(`local`, 없으면 외장하드 `path`)을 직접 가리키는 FCPXML(오프닝·본편) → 사용자가 Final Cut에서 원본 화질 그대로 컷·시간·자막·색·음악 위치를 다듬어 XML로 내보냄 → `/video-import-fcp`(고정 EDL + 변경요약 → [멈춤]) → 확인되면 파이프라인이 우리 세팅(Log LUT, FCP 색보정 반영, 레퍼런스 영상 색감 매칭 `--color-ref`, 바람, 음량, 날짜 암전)을 합쳐 최종 렌더 → 완성 후 `0_import_media.py --clean --project <이름>`으로 로컬 `media/`·`cache/` 정리(`fcp/`·취향 기록은 보존). 사용자 편집이 항상 우선(규칙 충돌은 경고만).

## 절대 규칙
- `/Volumes/` 아래 원본은 읽기만 한다. 수정·삭제·이동·이름 변경·쓰기 금지. `.claude/hooks/protect_volumes.py`가 강제한다.
- 원본 가져오기는 항상 `0_import_media.py`로만 한다('외장하드 → 프로젝트 `media/`'). `cp` 등으로 직접 복사하지 않는다. 복사 후 맥에 40GB 이상 남을 때만 하고, 모자라면 "외장하드에서 직접 읽을까요?"라고 묻고 멈춘다. 크기와 SHA-256으로 검증한다.
- `media/`의 복사본은 작업 중 임의로 지우지 않는다. 프로젝트 최종 렌더가 완전히 끝난 뒤 사용자가 원할 때 `0_import_media.py --clean --project <이름>`으로 정리한다(`fcp/`·EDL·취향 기록은 절대 삭제 금지).
- 경로:
  - 빌드 폴더의 FCPXML과 Final Cut 편집용 묶음(`workspace/{프로젝트}/fcp/`, `--fcp`)은 모두 로컬 원본 복사본(`media/`, 없으면 외장하드 `path`)을 직접 가리킨다(프록시 `proxies/*.mov` 생성 불필요, 구버전 호환이 필요할 때만 `--use-proxies`).
  - 분석·렌더는 복사본(`local`)을 쓰고, 없으면 원본을 쓴다. 둘 다 없으면 연결하라고 알리고 멈춘다(`common.media()`).
- 원본을 다루는 분석 스크립트는 `tools/`에 파일로 저장해서 실행한다(heredoc은 훅이 막음).
- 분석·렌더링은 스트리밍/컷 단위로 한다. Python + FFmpeg + FCPXML만 쓴다(웹 편집기, DaVinci API 금지).
- 영상·오디오를 외부 서비스로 보내기 전에, 새 패키지를 설치하기 전에 묻는다. `.venv`의 numpy·opencv 버전은 바꾸지 않는다.
- 오류가 나면 우회하지 말고 원인과 선택지를 알린 뒤 멈춘다. 예외: 스캔·대본·오디오 피크·Contact Sheet의 파일 하나 실패는 파이프라인이 기록하고 건너뛴다(`failures.json`, `분석보고.md`). 다시 실행하면 끝난 파일은 건너뛴다.
- 프로젝트: 결과는 `workspace/{프로젝트}/`, `output/{프로젝트}/{프리셋}/...`. 모든 명령에 `--project`를 준다(스캔은 생략 시 원본 폴더명, 그 밖에는 마지막 프로젝트이고 먼저 출력됨). 다른 프로젝트 폴더를 건드리지 않는다.
- ffmpeg는 `common.ffmpeg()` / `ffmpeg_stream()`으로만 부른다(-nostdin, 출력 변화 없이 5분이면 멈춤으로 판단). 긴 테스트나 렌더는 진행 로그를 보며, 5분간 변화가 없으면 멈춘 것으로 보고 알린다.
- BGM: 사용자가 지정한 곡이 항상 우선이다. 지정이 없으면 `bgm_library.pick()` 규칙(README "BGM 라이브러리와 선곡")으로 고르고 이유를 `bgm_reason`에 남긴다. bgm/ 파일은 바로 아래 곡만 분위기 폴더로 옮기고, 지우지 않는다. 분류 우선순위는 `bgm/분류수정.txt` > 사용자 분위기 폴더 > 자동 판정이다. 원본 곡 파일은 수정하지 않는다(앞뒤 정리는 library.json의 start/end, 플레이리스트는 `split`으로 새 폴더에). epic(웅장)은 자동 선곡하지 않는다(사용자가 지정할 때만). 보컬 판정의 음원 분리는 `.venv-vocal/`(Demucs)에서만 돌린다.
- Log: 파일마다 `Log수정.txt` > 메타데이터(캐논 CNLG 등) > 화면 분석(카메라 LUT의 검정 위치 기준) > 애매(`log_check.jpg`). 10bit라고 Log로 보지 않는다. 캐논 C-Log3 LUT는 파일의 색 영역(colr 원색)에 맞는 것만 쓰고, 맞는 LUT가 없으면 빌드가 멈춘다(필요한 파일을 사용자에게 알리고 멈춤).
- 회전: 액션5가 가로로 찍었는데 세로로 기록한 파일은 `tools/rotation_check.py`로 보고 `회전수정.txt`('파일명 = 무시'). 편집계획은 `tools/plan_check.py`로 빌드 전 검사(같은 화각 연속·설정 컷 순서·곡 날짜·컷 화면)를 미리 돌린다.
- 바람: 빌드 기본 `--wind auto`(바람 중간·심한 현장음 컷만 줄임).
- 음악: 곡은 끝까지 흐르고 대사 없는 곳에서 4초 크로스페이드, 끝낼 때 3.5초 이상 페이드아웃, 덕킹은 1.5초 내려가고 2초 올라옴. vlog는 효과음 없음. **vlog는 현장 중심:** 음악은 음악 블록(컷 `"music": true`: 장소·날짜 전환, 시간 압축, 미리보기·엔딩)에만, 날짜마다 한 곡, 블록 밖 대사를 피해 들어오고 빠짐. 날짜가 바뀔 때만 페이드 투 블랙. highlight는 upbeat·곡 하나 길이 기본. EDL을 쓸 때는 루트 `취향_프로필.md`와 video-edl의 guides/(레퍼런스 규칙 R1~R9 포함, 원문 references/는 규칙을 고칠 때만)를 따른다.

## 작업 순서와 토큰 절약 (사용자 지시, 2026-10-27)
- **계획서 먼저 → 사용자 승인 → 그때 한 번 빌드.** 사용자가 편집 계획서를 승인하기 전에는 EDL을 쓰거나 빌드하지 않는다. 촬영 원본이면 항상 `/video-plan`(장면 목록 → 편집 계획서 → [멈춤])을 거친 뒤 `/video-build`.
- context 문서 전체를 매번 읽지 않는다. 스크립트로 장면별 요약(시각, 장소·활동, 길이, 핵심 대사 2~3줄, 바람·흔들림, 안정 구간)을 만들고 그 요약만 읽는다. **Contact Sheet는 `/video-plan`의 장면목록을 만들 때만** 보고 장면마다 화면 묘사를 적는다. 그 뒤(계획·EDL 작성·수정)는 이미지를 다시 읽지 않고 장면목록.md와 context만 쓴다. 스토리보드(`tools/make_storyboard.py`)는 사용자용이다.
- 보고는 짧게, 표 위주로.
- 모델: 스킬마다 frontmatter `model`(video-plan·video-edl은 opus, 나머지는 sonnet). 사용자가 `/스킬`로 부를 때만 바뀌고, Claude가 스스로 부르는 스킬(video-edl)은 지금 모델 그대로(2026-10-27 실측). **새 기능·버그 수정은 opus 권장.**

## 실행 (항상 `.venv/bin/python`)
```bash
.venv/bin/python auto_edit.py "<원본 폴더>" --preset vlog [--sort name]   # 0~2단계: 가져오기 + 스캔 + 컨텍스트 (--direct: 직접 읽기). 프로젝트 = 폴더명
.venv/bin/python auto_edit.py --project <이름> --preset vlog [--no-overlay] [--srt 고친.srt] # 리뷰본 + cut_list + 룩 비교 + FCPXML + SRT
.venv/bin/python auto_edit.py --project <이름> --preset vlog --final [--subs embed|burn|none] [--master-height 1080] [--color-ref <영상경로>]  # 마스터(보관용) + 카톡용/공유용
.venv/bin/python auto_edit.py --project <이름> --preset vlog --drop-preview --fcp workspace/<이름>/fcp/<묶음>.fcpxml --fcp-name <이름>_본편  # 렌더 없이 편집용 FCPXML에 프로젝트 넣기 (로컬 원본 직접 연결)
.venv/bin/python tools/fcp_import.py --project <이름> <FCP XML…>          # /video-import-fcp → fcp/edl_vlog_fcp.json + 변경요약.md
.venv/bin/python auto_edit.py --project <이름> --preset vlog --final --edl workspace/<이름>/fcp/edl_vlog_fcp.json --master-height 1440  # 고정 EDL(오프닝+본편) 최종 렌더
.venv/bin/python 0_import_media.py --clean --project <이름>              # 프로젝트 완성 후 로컬 media/·proxies/·cache/ 정리 (fcp/·취향 기록 보존)
.venv/bin/python bgm_library.py [pick --preset vlog]                     # BGM 분류 표 / 선곡 미리보기
.venv/bin/python selfcheck.py                                             # 자가검증 (외장하드 불필요, 약 3~4분)
bash tools/test_protect_hook.sh                                          # 원본 보호 훅 회귀 테스트
.venv/bin/python tools/wind_samples.py --project <이름>                  # 바람 원본/줄임 비교 샘플
.venv/bin/python tools/taste_measure.py fcp|film|check --project <이름>  # 취향 측정(사용자 FCP 편집 / 사용자 완성본 / 컷 검출 확인 이미지) → 취향측정.md → 취향_프로필.md 후보
claude plugin validate .claude/skills                                    # 스킬 검사 (/video-plan, /video-scan, /video-build, /video-revise, /video-final, /video-import-fcp, video-edl)
```

## 폴더
- `0_import_media.py` → `1_scan_and_filter.py` → `2_extract_context.py` → (Claude EDL) → `3_build_output.py`. 색은 `color.py`, 자막은 `subs.py`, FCPXML 읽기·합치기는 `fcpxml_io.py`, 프리셋은 `presets.json`(vlog, highlight, wedding, pre_wedding, short).
- `workspace/{프로젝트}/`: manifest, analysis/(판정 + 원시 지표 .npz), 대본, Contact Sheet, `context_{preset}.md`, `edl_{preset}.json`, `glossary.txt`(프로젝트 고유명사), `failures.json`, `분석보고.md`, `cache/`, `proxies/`(편집용 사본), `fcp/`(편집용 묶음 FCPXML, `*.export.json`, 고정 EDL, `변경요약.md`). `workspace/.last_project`: 마지막 프로젝트.
- `media/<폴더>/`: 가져온 복사본(사용자만 삭제). `tools/`: 분석·테스트 스크립트. `glossary.txt`: 공통 자막 고유명사.
- `output/{프로젝트}/{프리셋}/{버전}_{MMDD}_{NN}/`: 빌드 결과 + EDL 사본 + 빌드 로그. `output/v2/`는 v2 보관본.

자세한 내용은 README.md의 해당 섹션을 먼저 읽어라: 프로젝트, 작업 흐름, 스킬, 프리셋, EDL 형식, 프레임레이트와 슬로우모션, 편집 문법, 모션그래픽, 색, BGM 라이브러리와 선곡, 오디오, 자막, 렌더, 출력, 알려진 한계, 현재 프로젝트.
