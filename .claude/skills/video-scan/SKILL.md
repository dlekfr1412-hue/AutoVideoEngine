---
name: video-scan
description: 외장하드 원본 폴더를 맥으로 가져와(0단계) 스캔(1단계)하고 편집 컨텍스트(2단계)를 만든 뒤 요약한다. /video-scan <원본 폴더> <프리셋> [--project 이름] [--sort name] [--direct]
argument-hint: <원본 폴더> <프리셋> [--project 이름] [--sort name] [--direct]
disable-model-invocation: true
model: sonnet
---

# /video-scan

인자: `$ARGUMENTS` — 원본 폴더, 프리셋(vlog, highlight, wedding, pre_wedding, short), 나머지 옵션은 그대로 넘긴다.
자세한 동작은 README.md의 "절대 규칙", "프로젝트", "작업 흐름", "Step 1", "Step 2"를 먼저 읽는다.

## 순서

1. **외장하드 확인:** 원본 폴더가 있는지 `ls`로만 확인한다(읽기만). 없으면 "외장하드를 연결해 주세요"라고 알리고 멈춘다.
2. **원본 요약(읽기만):** `.venv/bin/python tools/inspect_source.py "<원본 폴더>"` — 파일 수, 용량, 카메라별 fps·코덱·Log 표기. 편집해서 내보낸 파일처럼 생성 시각이 촬영 시각이 아니면 `--sort name`이 필요한지 사용자에게 묻는다.
3. **실행:** `.venv/bin/python auto_edit.py "<원본 폴더>" --preset <프리셋> [옵션]`
   - 프로젝트 이름은 원본 폴더명(`--project`로 바꿀 수 있음). 결과는 `workspace/{프로젝트}/`.
   - 기본은 `media/`로 가져오기(크기·SHA-256 검증). 복사 후 40GB 미만이 남으면 가져오기가 멈춘다 → "외장하드에서 직접 읽을까요?"라고 묻고 멈춘다(`--direct`는 사용자가 정할 때만).
   - 오래 걸린다(4K 2시간 분량 ≈ 복사 15분 + 스캔 15~45분 + 대본 20~40분). 백그라운드로 돌리고 진행 로그를 본다. 출력 변화 없이 5분이 지나면 멈춘 것으로 보고 알린다.
   - 파일 하나가 실패하면 파이프라인이 기록하고 건너뛴다(`failures.json`). 다시 실행하면 끝난 파일은 건너뛴다.
4. **요약** (`workspace/{프로젝트}/분석보고.md`, `manifest.json`, `context_{프리셋}.md`를 읽고):
   - 클립 수, 카메라별 분량·fps, 유효 구간 합계와 비율
   - 태그 분포: 샷 크기(Wide/Medium/Close-up), 이동(pan/tilt/zoom/static), 시선
   - **Log 판정:** 메타데이터로 확인 / 화면 분석으로 추정 / 애매 개수. 애매하거나 예전과 달라진 파일이 있으면 `log_check.jpg`를 보여 주고, 고칠 것은 `workspace/{프로젝트}/Log수정.txt`(`파일명 = log / 일반`)에 적으라고 안내한다.
   - 대본 분량, '확인 필요' 자막 수, 바람 소리가 심한 구간
   - 실패한 파일과 이유, 그 밖의 경고
   - **색 기준(새 프로젝트):** `color_ref_check.jpg`가 만들어졌으면 보여 주고 'A. 미러리스 기준(기본) / B. 액션5 기준' 중 고르게 한다. 고른 것을 `workspace/{프로젝트}/카메라설정.txt`에 `색 기준 = 미러리스` 또는 `색 기준 = 액션5`로 적는다.
   - 복사본 위치와 용량(`media/<폴더>/`, 사용자만 지움)
5. 다음 단계 안내: `/video-plan`(장면 목록 → 편집 계획서 → 승인) → EDL 작성(video-edl) → `/video-build <프리셋>`.

외장하드 아래에는 아무것도 쓰지 않는다(훅이 막는다). 원본을 다루는 새 분석은 `tools/`에 파일로 만들어 실행한다.
