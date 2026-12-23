---
name: video-import-fcp
description: 사용자가 Final Cut에서 다듬어 내보낸 XML(오프닝·본편)을 읽어 편집용 사본을 원본으로 바꾼 고정 EDL과 변경요약.md(컷·자막·음악 변경, 자동 보정, 규칙 경고, 해석 어려운 항목, 사전 추가)를 만들고 멈춘다. 확인되면 둘을 합쳐 최종 렌더. /video-import-fcp <XML…> [--project 이름]
argument-hint: <오프닝.fcpxml(d)> <본편.fcpxml(d)> [--project 이름]
disable-model-invocation: true
model: sonnet
---

# /video-import-fcp

인자: `$ARGUMENTS`. README.md의 "Final Cut 왕복 편집"을 참고한다. 작업 방식(사용자 지시 2026-10-28): 사용자는 Final Cut에서 **컷·시간·자막·음악 위치만** 다듬고, 최종 렌더는 파이프라인이 우리 세팅(색, 바람 줄이기, 음량, 날짜 암전) 그대로 한다.

## 순서

1. **프로젝트 확인:** `--project` 또는 `workspace/.last_project`를 먼저 말한다. XML 경로가 `.fcpxmld`(폴더)여도 된다.
2. **가져오기:** `.venv/bin/python tools/fcp_import.py --project <이름> <XML…>`
   - 프로젝트 이름에 '오프닝'이 있으면 오프닝, 나머지는 본편. 하나만 주면 그 하나만.
   - 결과: `workspace/{프로젝트}/fcp/edl_vlog_fcp.json`(고정 EDL, `"locked": true`, 오프닝은 `"opening"`에), `fcp/변경요약.md`.
   - 비교 기준은 내보낼 때 저장한 `fcp/{프로젝트 이름}.export.json`. 없으면 모든 컷이 '새 컷'으로 나온다(알린다).
3. **보고(짧게, 표):** `변경요약.md`의 '한눈에' 표 + 사용자가 결정할 것만:
   - 규칙 경고(시간 역행, 같은 구도·화각 반복, 음악 페이드와 대사 겹침, 이유 없이 긴 B-roll) — **반영하지 않았고**, 고칠지는 사용자가 정한다.
   - 해석이 어려운 항목(컴파운드·멀티캠·속도 변경·전환 효과·FCP 효과·빈 구간)과 처리 방법.
   - 자동 보정(음악만 나오는 컷 지점 박 맞춤 ±0.25초)과 고유명사 사전에 추가한 것.
   - **[멈춤]** — 확인을 기다린다. 고치라고 하면 사용자가 FCP에서 고쳐 다시 내보내거나, 사용자가 말한 대로 고정 EDL을 고친다(대화 컷 시작·끝·순서·자막 문구는 사용자 말 없이 바꾸지 않음).
4. **확인되면 최종 렌더:** `.venv/bin/python auto_edit.py --project <이름> --preset vlog --final --edl workspace/<이름>/fcp/edl_vlog_fcp.json --master-height 1440 [--fps-ok]`
   - 오프닝 + 본편을 하나로: 오프닝 음악은 영상 끝(소절 끝이면 짧게, 중간이면 1.5초 페이드 — 로그에 나옴), 0.25초 어두워졌다 본편이 현장음과 함께 0.25초 밝아짐, 오프닝·본편 음량을 고르게(로그 '오프닝·본편 음량 맞춤').
   - 1440p 마스터 + 공유용(1080p, 자막 굽기). 카톡용은 300MB와 충돌하면 만들지 않는다(빌드가 판단).
   - fps 불일치로 멈추면 목록을 보여 주고 `--fps-ok`를 물어본다. 진행 로그를 보고 5분간 변화가 없으면 멈춘 것으로 알린다.
5. **최종 확인·보고:** `/video-final`의 4~5단계(해상도·길이·음량·용량)와 같게.
