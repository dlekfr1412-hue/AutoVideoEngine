# EDL 형식 (`workspace/{프로젝트}/edl_{프리셋}.json`)

README.md "EDL 형식" 섹션과 같은 내용. 바뀌면 README가 기준이다.

```json
{
  "preset": "vlog",
  "style": "cinematic",
  "fit_to_bgm": false,
  "bgm": "emotional/곡.mp3",
  "bgm_reason": "고른 이유 (cut_list.md 맨 위)",
  "bgm_start": 0,
  "bgm_seed": 12345,
  "look": {"name": "calm_cine", "strength": 0.6},
  "titles": {"open": "OKINAWA\n2026.09", "close": "Thank you"},
  "clips": [
    {"clip_id": "DJI_20260913171919_0016_D_6fe787", "in": 12.3, "out": 16.0,
     "rate": null, "volume_db": null, "reason": "공항 도착, 첫 대화",
     "chapter": "NAHA", "bgm": "chill/다른곡.mp3", "bgm_reason": "...",
     "sfx": "highlight", "peak": false, "title": "하이라이트 문구",
     "split": [{"clip_id": "...", "in": 50.0}]}
  ]
}
```

| 필드 | 뜻 |
|---|---|
| `clip_id` | manifest/context의 `### <id>` |
| `in`, `out` | 원본 기준 초. 유효 구간 안에서 |
| `rate` | 재생 속도. null이면 프리셋 기본(슬로우 가능 클립만 슬로우) |
| `volume_db` | 현장음 볼륨. null이면 프리셋 기본 + 대화 음량 자동 맞춤. B-roll은 -96 |
| `peak` | 웃음·환호 순간 — 현장음을 살리고 BGM을 내림 |
| `style`, `fit_to_bgm`, `look` | 최상위. 프리셋 값을 덮어씀 (highlight: cinematic / upbeat) |
| `bgm` (최상위) | 첫 곡(리스트면 이어 붙임). 생략하면 자동 선곡 |
| `bgm_start` | 곡 시작 초 (생략하면 library.json의 실제 시작) |
| `bgm_seed` | 자동 선곡 동점 시드. 다른 곡을 원할 때만 |
| `bgm` (컷) | 이 챕터부터 곡을 바꿈 (챕터 컷에서) |
| `chapter` | 장소·시간대가 바뀌는 첫 컷 → 설정 샷·장소 타이틀·효과음·플래시 |
| `sfx` | `transition` / `text_pop` / `highlight` (하이라이트 효과음은 영상 전체에 1~3개) |
| `title` | 하이라이트 중앙 타이포그래피 |
| `split` | 폴라로이드 분할 화면(1~2개). 이 컷은 정배속 |
| `titles` | 시작·끝 타이틀. 생략하면 프리셋 기본. 미리보기가 있으면 시작 타이틀은 미리보기 뒤에 |
| `reason` | 컷마다 고른 이유 한 줄. **8초 넘는 B-roll은 `길게: 이유`**(없으면 빌드 전 경고) |
| `preview` (컷) | `true`: 오프닝 미리보기 컷(R5) — clips **맨 앞에 이어서**, 현장음 항상 끔, 시간 역행·같은 구도 검사 예외 |
| `preview` (최상위) | `false`: 미리보기 끔. `{"length": 20, "bgm": "곡", "bgm_start": 30}`: 길이(가장 가까운 마디 경계), 곡(기본 재생 목록 첫 곡), 곡 안 시작 초 |
| `music_delay` | 본편 음악 진입: 미리보기 끝에서 초(기본 4, 미리보기가 없으면 영상 처음에서, 기본 0). 1.5초 페이드인 |
| `day_fade` | `false`: 날짜 전환 페이드 투 블랙 끔 |
| `music` (최상위) | `"blocks"`(vlog 기본): 음악은 `"music": true` 컷이 이어진 **음악 블록**에만, 그 밖(현장 블록)은 음악 없음. `"continuous"`(그 밖 프리셋 기본): 맨 위 `bgm` 재생 목록이 영상 내내 |
| `music` (컷) | `true`: 이 컷은 음악 블록(장소·날짜 전환, 시간 압축, 엔딩). 블록 안 음악은 앞뒤 블록 밖 대사를 피해 들어오고 빠짐(1.5초 페이드인, 2.5초 페이드아웃) |
| `bgm` (최상위, blocks) | 리스트 = **날짜마다 한 곡**(촬영 날짜 순서). 날짜보다 짧으면 마지막 곡을 계속. 미리보기는 첫 곡 |
| `bgm_start` (컷) | 음악 블록 첫 컷에서 그 블록이 쓸 곡 안 시작 초(그 뒤 첫 마디). 없으면 곡을 처음 쓸 땐 곡 처음, 그다음 블록은 앞 블록에 이어 다음 소절 |
| `establish` (컷) | `true`: 설정 컷 — 장소 외관·전경(가게 입구, 건물 외관, 거리 전경)을 그 장소 도착 뒤 10분 안에 찍은 것이면 전환 블록 앞에 둘 수 있음(시간 역행 검사 예외). 장소 안 장면에는 쓰지 않음 |
| `cover` (컷) | `{"clip_id", "in"}`: 소리는 이 컷 그대로, 화면만 다른 클립(같은 장소·시간대 ±2분 B-roll)의 `in`초부터로 덮음(컷어웨이, 컷 길이 전체) |
| `title` (컷) | 그 컷 위 가운데 타이틀(예: vlog 오프닝 타이틀을 밝고 알아볼 수 있는 컷 위에) |
| `rules` (컷) | 적용한 규칙(예: `"R5 R8"`) — 스토리보드 '규칙' 칸 |

**컷 번호:** `clips` 순서가 곧 컷 번호(1, 2, 3…). 빌드가 자동으로 넣은 설정 샷은 `12a`(12번 앞)처럼 표시되고 EDL에는 없다. 리뷰본 모서리 표시, `cut_list.md`, 수정 요청이 모두 이 번호를 쓴다.
