---
name: review-reels
description: 사진/영상만 넣으면 알아서 편집하는 릴스 도구(음식·제품·굿즈 리뷰 = 대본 + AI 음성 + 자막, 말하는 영상 컷편집, 여행·공연·일상 몽타주, 긴 영상 → 쇼츠)를 쓰고, 메인 AI 영상 도구 Wan 2.2(내 그래픽카드로 멈춘 사진을 입체로 움직이기·분위기 영상, 무료)와 freefield(배경음악·사진 선명하게·누끼), 연결된 MCP(Adobe 사진 보정, Google Drive·Sheets 보관·콘텐츠 관리표, Metricool 예약·성과, Notion 기록, Spotify 음원 아이디어, Google Calendar 일정)를 단계별로 알맞게 쓰는 작업 순서. 사용자가 리뷰 릴스·숏폼·쇼츠·브이로그·몽타주를 만들거나 영상을 편집해 달라고 하거나, 만든 릴스를 저장·업로드 예약·성과 확인하려 할 때 사용한다.
argument-hint: "[폴더이름] [가격·별점·한줄 의견 등 자유롭게]"
---

# 릴스 자동 편집 + 연결된 MCP 활용

## 빠른 호출 (`/review-reels …` 또는 "○○ 릴스 만들어줘")
요청: $ARGUMENTS

형식은 정해져 있지 않다. 사용자 문장에서 아래를 알아낸다:
1. **소재 폴더**
   - 경로를 주면 그대로 쓴다.
   - 이름만 주면 `reels-inbox/` 아래에서 찾는다. 이름 일부만 맞아도 되고 대소문자·띄어쓰기는 무시한다 ("돈까스" → `reels-inbox/치즈돈까스`).
   - 후보가 여럿이면 목록을 보여 주고 고르게 한다.
   - 폴더를 말하지 않았으면 `reels-inbox/` 에서 가장 최근에 바뀐 폴더를 제안하고 확인받는다.
   - 클라우드 세션에서 첨부했으면 `/mnt/user-data/uploads/` 를 쓴다.
2. **편집 방식**
   - 상품·음식·굿즈 **리뷰**(상품명·가격·장단점·대본이 있음) → C~F 순서 (`make_reel.py`).
   - **말하는 영상 · 여행/일상/공연 · 사진 모음 · 긴 영상에서 쇼츠** → **J** (`auto_edit.py`). 상품 정보나 대본을 묻지 않는다. 애매하면 `auto` 에 맡긴다 (소재를 보고 듣고 정하며, 로그에 `편집 방식: … (이유)` 가 나온다).
3. **리뷰 정보**
   - 폴더의 `info.txt` 가 있으면 먼저 읽고, 메시지에 적은 내용이 있으면 그것이 우선이다.
   - "12900원/1.29만원" → 가격, "4.5점/별 4.5" → 별점. "짜/별로/아쉬움" 같은 부정 표현은 아쉬운 점, 나머지 평가는 좋았던 점·한줄평으로 나눈다.
   - "남자 목소리", "텐션 높게", "15초", "협찬" 같은 말은 설정으로 옮긴다.
4. **빠진 정보** (리뷰일 때만)
   - 사진으로 알 수 없는 가격·별점은 없어도 만든다. 해당 장면만 빠진다.
   - 상품명조차 없으면 사진을 보고 추정한 이름으로 한 번만 확인받는다.
5. **확인 단계**
   - 기본은 바로 만든다. 끝난 뒤 결과와 함께 대본(리뷰)이나 뺀 말·쓰지 않은 소재(그 밖)를 보여 준다.
   - "대본 먼저", "확인하고" 라고 하면 대본 또는 편집 계획(`--plan-only`)을 보여 주고 승인 후 렌더한다.

**내 스타일 기본값**: 저장소 루트 `CLAUDE.md` 의 "내 릴스 스타일" 을 먼저 읽고 그 값을 기본 옵션으로 쓴다 (목소리·색감·워터마크·엔딩 카드·화면비 등).
사용자가 새 스타일을 정하거나 "앞으로 이렇게" 라고 하면 그 섹션에 한 줄로 기록한다 (시리즈마다 같은 템플릿 유지).

**도구 위치**: 작업 폴더에 `review-reels/` 가 없으면(다른 폴더에서 이 스킬을 불렀을 때) `~/Documents/ETC`, `~/문서/ETC` 순서로 찾는다. 그래도 없으면 ETC 폴더 위치를 묻는다.

핵심 엔진은 이 저장소의 `review-reels/`(로컬 Python + ffmpeg)다. MCP 는 **엔진이 못 하는 일**에만 붙인다:
소재 찾기, 사진 보정, 저작권 안전 음악, 클라우드 보관, 기록, 인스타 예약, 성과 분석.
MCP 가 없거나 실패하면 그 단계는 기본 엔진으로 넘어가고 사용자에게 한 줄로 알린다. 작업을 멈추지 않는다.

MCP 도구는 지연 로딩이다. 쓰기 직전에 `ToolSearch` 로 `select:<도구이름>` 을 불러온다.

## 0-0a. 내 PC 의 Claude 데스크톱 앱(Code)에서 "릴스 만들어줘" 라고 할 때 (로컬 세션)
- 폴더에 파일을 넣는 것만으로는 아무 일도 일어나지 않는다. 사용자가 대화로 요청해야 시작한다.
- 소재 위치: 사용자가 말한 폴더(예: `reels-inbox\치즈돈까스`, `C:\Users\…\Pictures\돈까스`)를 쓴다. 위치를 말하지 않았으면 `reels-inbox/` 아래에서 최근에 바뀐 폴더를 보여 주고 확인받는다.
- 채팅에 끌어다 놓은 이미지는 화면에 보이기만 하고 파일로 저장되지 않을 수 있다. 영상은 특히 그렇다. 원본은 폴더에 넣어 달라고 한다.
- 준비: `review-reels/.venv` 가 없으면 만들고 `pip install -r review-reels/requirements.txt` 를 실행한다 (Windows 는 `review-reels\.venv\Scripts\python`). `ffmpeg -version` 이 안 되면 설치 방법을 안내하고 멈춘다.
- 리뷰면 정보 확인 → 대본(C) → 렌더 순서로, 리뷰가 아니면 J 로 한다. 리뷰 렌더는 `python review-reels/run_folder.py <폴더> -o review-reels/output/<이름>` (폴더에 info.txt 가 없으면 make_reel.py + --info-json) 로 한다. 결과는 `review-reels/output/` 에 둔다 (git 무시 대상이라 실수로 올라가지 않음).
- 끝나면 결과 경로를 알려 주고 `contact.jpg` 로 검수한 내용을 짧게 보고한다. "깃허브에도 올려줘" 라고 하면 `reels-inbox/<이름>` 을 커밋·푸시해 Actions 를 돌린다 (공개 저장소 경고 먼저).

## 0-0b. 클라우드 세션 대화창에 사진·영상을 올리고 "릴스 만들어줘" 라고 할 때
1. 첨부 파일은 `/mnt/user-data/uploads/` 에 저장된다. `ls -la` 로 확인한다. 이미지가 채팅에 그림으로만 보이고 파일이 없으면, 파일로 다시 첨부해 달라고 한다.
2. Python 은 `/opt/reels-venv/bin/python` 을 쓴다 (환경 설정 스크립트가 설치). 없으면 `python3 -m venv /opt/reels-venv && /opt/reels-venv/bin/pip install -q -r review-reels/requirements.txt`.
3. 사진을 Read 로 직접 본다. 상품명·가격·장단점·별점처럼 사진으로 알 수 없는 정보가 메시지에 없으면 **한 번에 짧게** 묻는다. 가격·수치는 추측하지 않는다.
   사용자가 "알아서" 라고 하면 사진에서 확인되는 내용만으로 만든다.
4. 리뷰가 아니면 J 로 한다. 리뷰면 대본은 C 단계대로 Claude 가 쓴다 (`--script-only` → script.json 수정 → `--from-json`). 사용자가 대본 확인을 원하지 않으면 바로 렌더한다.
5. 출력은 `/mnt/user-data/outputs/<상품>/` 에 만든다. `SendUserFile` 로 `reel.mp4`(display render), `cover.jpg` 를 보내고 `caption.txt` 내용은 답변에 붙인다.
6. AI 음성은 `speech.platform.bing.com` 이 허용돼 있어야 한다. 막히면 무음(자막만)으로 만들어지고 로그에 경고가 뜬다. 이 경우 사용자에게 알리고, GitHub Actions 경로나 환경 허용 추가를 제안한다.

## 0-1. 어디서 돌릴지
- **GitHub Actions (설치 없음)**: `reels-inbox/<이름>/` 에 사진·영상을(리뷰면 `info.txt` 도: 한국어 "항목: 값", 양식 `reels-inbox/_양식/info.txt`) 커밋하면 `.github/workflows/review-reels.yml` 이 렌더해서 Releases·Artifacts 에 올린다. 사용자가 "깃허브에서", "설치 없이" 를 원하면 이 경로를 쓴다. Claude 가 할 일은 폴더와 info.txt(또는 `대본.txt`/`script.json`, `음성/01.mp3…`, `bgm.mp3`, 고친 `edit.json`)를 만들어 커밋·푸시하고, 실행 결과를 `gh api repos/<owner>/<repo>/actions/runs` 로 확인하는 것이다. 저장소가 공개면 올리는 사진·영상이 공개된다는 점을 먼저 알린다.
  - 실행 확인: `gh api "repos/<owner>/<repo>/actions/runs?head_sha=<sha>"` → `.../runs/<id>/jobs` (단계별 결과), 실패하면 `.../actions/jobs/<job_id>/logs`.
  - 결과 받기: `gh release download` 는 GraphQL 이라 막힐 수 있으니 REST 로 받는다 — `gh api repos/<owner>/<repo>/releases/tags/<tag> --jq '.assets[]|{id,name}'` → `gh api -H "Accept: application/octet-stream" repos/<owner>/<repo>/releases/assets/<id> > reel.mp4`.
  - 워크플로는 `reels-inbox/**` 가 바뀐 push 에만 돈다. 코드만 고친 뒤 다시 돌리려면 해당 폴더 파일을 고쳐 커밋하거나 (기본 브랜치에 워크플로가 있으면) Actions 의 Run workflow 를 쓴다.
- **Codespaces**: `.devcontainer/devcontainer.json` 이 ffmpeg·패키지를 설치하고 웹 화면(7860)을 띄운다.
- **로컬/이 세션**: 아래 0 의 명령으로 직접 렌더한다.

## 0. 시작 점검

```bash
cd review-reels && python -m venv .venv && . .venv/bin/activate && pip install -q -r requirements.txt   # 처음 한 번
which ffmpeg
```

필요한 단계에서만 상태를 확인한다 (미리 전부 부르지 않는다):
- 사진이 있는 소재면: `python -m reels.wan status` (메인 AI 영상 도구 Wan 2.2 가 이 PC 에 있는지). 없으면 없는 대로 진행한다 → K
- freefield 를 쓸 때: `python -m reels.freefield status` (켜져 있는지, 쓸 수 있는 기능). 없으면 없는 대로 진행한다 → L
- 인스타 예약을 할 때: `mcp__Metricool_Social_Media_Management__getBrandSettings` → `blogId`, `timezone`, 인스타 연결 여부.
  "social network connected yet" 오류면 응답에 있는 연결 링크를 사용자에게 주고 예약 단계만 건너뛴다.

## 1. 단계별 도구 배치

| 단계 | 기본 (무료·로컬) | 더 좋게 | 언제 쓰나 |
|---|---|---|---|
| 소재 | 첨부 파일·로컬 경로 | Google Drive `search_files` | "드라이브에 있는 ○○ 사진으로" |
| 콘텐츠 큐 | CLI 옵션 | Google Sheets `get_values`/`append_values` | 여러 상품을 줄줄이 만들 때 |
| 사진 보정 | 그대로 | Adobe `image_apply_auto_tone`, `image_remove_background`, `image_auto_straighten` / freefield `upscale`(선명하게 크게), `cutout`(누끼) | 어둡다·누끼·기울어짐·저화질 |
| 대본 | 템플릿 | **Claude 가 직접** 프레임을 보고 작성 (API 키 불필요) | 항상 |
| 음성 | edge-tts (무료) | 직접 녹음하거나 다른 서비스에서 만든 파일(`--voice-dir`), 잡음이 심하면 Adobe `media_enhance_speech` | 내 목소리, 더 자연스러운 목소리 |
| 배경음악 | 없음/사용자 파일 | freefield `music` / Spotify `search` → 인스타 음원 | 저작권 걱정 없는 BGM, 유행 음원 |
| **AI 영상** | 사진은 확대·이동 (엔진) | **Wan 2.2** — 설치돼 있으면 사진 컷을 알아서 입체로 움직임, `reels.wan scene`(분위기 컷) | 사진이 있으면 늘 (K) |
| 검수 | 엔진이 자동으로 잼 + `contact.jpg` 눈으로 확인 | Claude 가 첫 2초 훅 점검 (F) | 올리기 전 |
| 보관 | 로컬 폴더 | Google Drive `create_file` | 항상 권장 |
| 기록 | — | Google Sheets 또는 Notion `notion-create-pages` | 사용자가 고른 곳 하나만 |
| 예약 | 수동 업로드 | Metricool `getBestTimeToPostByNetwork` → `createScheduledPost` | 인스타 연결돼 있을 때 |
| 알림 | — | Google Calendar `create_event` | 사용자가 원할 때 |
| 성과 | — | Metricool `getAnalyticsAvailableMetrics` → `getAnalyticsDataByMetrics` | 게시 1~7일 뒤 |

## 2. 단계별 방법

### A. 소재 받기
- 첨부·로컬 경로면 그대로 쓴다. 순서가 곧 기본 장면 순서다.
- Google Drive: `search_files` 로 찾는다. 예: `title contains '돈까스' and (mimeType contains 'image/' or mimeType contains 'video/')`.
  `download_file_content` 는 파일을 base64 로 대화에 통째로 넣으므로 **1MB 이하 사진 몇 장까지만** 받는다.
  영상이나 큰 사진은 PC 의 Google Drive 동기화 폴더 경로를 받거나, 세션에 직접 올려 달라고 안내한다.
- **콘텐츠 관리표 (Google Sheets)**: 여러 상품을 처리할 때 이 헤더를 쓴다 (없으면 사용자 동의 후 만든다).
  `상태 | 상품명 | 종류(food/product/goods/etc) | 가격 | 별점 | 좋았던 점 | 아쉬운 점 | 한줄평 | 말투 | 협찬(Y/N) | 소재 경로 | 영상 링크 | 예약 시각 | 조회수`
  `상태 = 대기` 인 행마다 아래 `info.json` 을 만들고 B~H 를 돌린 뒤 `상태/영상 링크/예약 시각` 을 채운다.

```json
{"name": "치즈 돈까스", "category": "food", "price": "12,900원", "rating": 4.5,
 "pros": "겉바속촉\n치즈가 쭉 늘어남", "cons": "소스가 짬", "verdict": "재방문 의사 있음",
 "tone": "friendly", "sponsored": false, "notes": "성수동, 웨이팅 30분", "target_seconds": 30}
```

### B. 사진 보정 (필요할 때만, 사용자에게 먼저 묻기)
- Adobe 도구는 대화에서 처음 쓸 때 `mcp__Adobe__adobe_mandatory_init` 를 먼저 부른다.
- 입력은 https URL 이어야 한다. 로컬 파일은 `asset_add_file`(사용자가 파일 선택)로 올린다.
- 어두운 음식 사진 → `image_apply_auto_tone`. 제품 흰 배경 → `image_remove_background` 에 `{"backgroundColor": "#ffffff"}`. 기울어짐 → `image_auto_straighten`.
- 결과 URL 을 `curl -L -o` 로 받아 원본 대신 쓴다. 다운로드가 네트워크에 막히면 원본으로 진행하고 그 사실을 알린다.

### B-2. 얼굴 가리기 (아이·지인 얼굴, 개인정보)
- `python -m reels.privacy 입력.mp4 출력.mp4 --every-frame-fill --scale 1.35 [--strength 1~10]` 를 실행한다. 모든 프레임에서 얼굴을 찾아 모자이크하고, 못 찾은 프레임은 가까운 위치로 채운다. `--mode blur` 로 블러를 쓸 수도 있다.
- **한 사람(우리 아이)만 남기고 다른 사람을 가릴 때**: `--keep 가로,세로@초` (그 초에 화면 어디쯤 0~1 에 있는 얼굴인지, 여러 번 가능). 얼굴마다 이어서 따라가고, 적지 않은 얼굴은 모두 가린다. 분장한 사람이나 벽에 붙은 그림 속 얼굴도 잡히므로 남기려면 함께 적는다. 학교·행사·가게처럼 남이 함께 나오는 영상은 기본으로 이렇게 하고, 가렸다고 알린다. 걸으며 찍은 영상에서는 카메라가 움직인 만큼 가리는 자리도 함께 옮긴다.
  - 모르는 사람이 배경 가장자리에만 작게 있으면 가리기보다 `zoom`·`focus` 로 화면 밖으로 빼는 편이 깔끔하다. 쓰려는 구간마다 얼굴 검출을 한 번 돌려 본 뒤 정한다.
- 강도(`--strength`, 기본 7): 사용자가 "모자이크 강도 3" 처럼 1~10 숫자로 말하면 그대로 넣는다. 1~3 = 촘촘함(이목구비 위치가 희미하게 보임), 4~6 = 방송 모자이크 정도, 7 = 알아볼 수 없음, 8~10 = 큰 덩어리. 강도를 묻는 질문에는 이 척도로 답한다.
- 먼저 모든 클립에서 검출을 돌려 얼굴이 실제로 나오는 클립만 고른다. 글씨·손가락·바코드 오검출은 눈으로 확인해 걸러 낸다. 브랜드 인쇄물 속 모델 사진은 대상이 아니다.
- 처리 후 **초당 4~6장으로 프레임을 펼쳐 눈으로 확인**한다. 사용자가 고른 강도보다 또렷하게 보이거나 가림이 빠진 프레임이 있으면 고친다. 사용자가 낮은 강도(1~3)를 고르면 이목구비 윤곽이 희미하게 보일 수 있다고 한 줄로 알린다.
- 아이 목소리나 이름이 섞일 수 있으니, 원본 소리는 기본으로 끈다.
- 디즈니 등 **저작권 캐릭터로 얼굴을 바꾸는 요청은 하지 않는다** (특히 광고 영상). 모자이크·블러나 저작권 없는 이모티콘 스티커를 제안한다.

### B-3. 건강기능식품·영양제 광고 대본 (부당광고 기준)
- 약 관련 표현을 쓰지 않는다 (알약 → 정제, 복용 → 섭취, 약병·약뚜껑 금지).
- 질병명·효능·신체 부위와 연결하는 표현, 즉효·과대 표현, "추천" 을 쓰지 않는다.
- 쓸 수 있는 것은 패키지·가이드·상세페이지에 있는 사실뿐이다 (섭취 방법, 제로 슈가, 보관법 등). 건강정보를 쓸 때는 [건강정보] 표기가 필요하다.
- 렌더 전에 대사·문구·해시태그에서 금지어를 검사한다.

### C. 대본 — Claude 가 직접 쓴다
1. 분석과 초안을 만든다:
   `python make_reel.py <미디어...> --info-json info.json --script-only --script-mode template -o OUT`
2. `OUT/media/*_preview.jpg` 와 `OUT/media/mNN_sheet.jpg`(영상마다 시각이 적힌 장면 모음)를 **Read 로 직접 본다.**
3. `OUT/script.json` 을 고쳐 쓴다. 구조는 `{title, scenes:[{narration, emphasis, media:[0부터], hints:[{media, near}]}], hashtags, post_caption}` 이다. 규칙:
   - 첫 장면은 2초 훅이다 (결론 먼저, 질문, 반전).
   - 처음부터 끝까지 한 사람이 이어서 말하는 이야기로 쓴다 (AI 음성이 여러 문장을 한 호흡으로 읽어 억양이 이어진다).
   - 장면당 10~35자 구어체로 쓰고, 전체는 목표 길이 × 약 5.3음절이다 (말 속도 +10%, 쉼까지 넣어 실제로 잰 값).
   - 말하는 내용이 보이는 순간을 장면 모음에서 찾아 `hints` 에 `{"media": 0, "near": 4.2}` (4.2초쯤 보이는 순간)로 적는다. 정확한 시작이 필요하면 `{"media": 0, "at": 4.2, "zoom": 1.3, "focus": [0.5, 0.4], "move": "in"}` 이다.
   - 보이는 것과 받은 정보만 말한다. 가격·효능·수치를 지어내지 않는다.
   - `emphasis` 는 6~12자로, 필요한 장면에만 넣고 **이모지는 넣지 않는다** (자막 폰트가 못 그린다).
   - `media` 는 장면당 1~3개다. 가장 먹음직스러운/눈에 띄는 컷을 첫 장면에 두고 모든 미디어를 한 번 이상 쓴다.
   - 마지막 장면은 저장·팔로우 유도다. 협찬이면 `post_caption` 첫 줄에 `[광고]`, 해시태그에 `#광고` 를 넣는다.
   - **자막 표기와 읽는 소리가 다를 때** (`인텔® 코어™ 시리즈 3` → "시리즈 쓰리", `16:10` → "십육 대 십", `USB-C` → "유에스비 씨"):
     장면에 `"speak": "<읽을 문장>"` 을 넣는다. 음성은 `speak` 로 만들고, 자막은 `narration` 그대로 나온다.
     이 장면은 글자 수에 비례해 자막 타이밍을 나눈다. `narration.json` 에는 `speak` 문장이 들어가므로 외부 음성도 이 문장으로 만들면 된다.
   - **자막에서 끊기면 안 되는 말** (공식 제품명 등)은 단어 사이 공백을 NBSP(` `)로 쓴다. 그러면 한 자막 안에 함께 나온다. 길면 두 줄로 나뉘지만 같은 자막이다.
4. 사용자가 "대본 먼저" 를 원했으면 표로 보여 주고 확인받는다. 아니면 바로 렌더하고, 결과와 함께 대본을 보여 준다. `OUT/narration.json` 은 저장할 때 자동으로 다시 만들어진다.

### D. 음성
- **기본**: 아무것도 안 하면 edge-tts(선희/인준/현수)를 쓴다. 무료이고 단어 타이밍 자막이 가장 정확하다.
- **다른 AI 음성이나 직접 녹음** (더 자연스러운 톤, 내 목소리):
  1. `OUT/narration.json` 의 문장을 장면마다 한 파일씩 `VOICES/01.mp3, 02.mp3 …` 로 준비한다. 사용자가 직접 녹음하거나, 사용자가 쓰는 음성 서비스(ElevenLabs 등)에서 만든 파일이다. 유료 서비스면 비용을 먼저 알린다.
  2. `python make_reel.py ... --from-json OUT/script.json --voice-dir VOICES -o OUT` 로 렌더한다. 파일이 없는 장면은 edge-tts 로 채워지고, 앞뒤 무음은 자동으로 잘린다.
     외부 음성은 자동으로 정리된다 (`--voice-clean auto`): 잡음이 있으면 잡음 제거 → 0.3초 넘는 쉼 줄이기 → 장면끼리 음량 -16 LUFS 로 맞추기. 로그의 `잡음 제거 · 긴 쉼 … 줄임 · 음량 …dB` 를 사용자에게 한 줄로 알린다.
     외부 음성은 단어 타이밍이 없으므로 자막은 `--align auto` 로 맞춘다: faster-whisper 가 있으면 Whisper(대본을 힌트로 받아써서 고유명사도 맞춤), 없으면 말소리 구간 비례(글자 수 비례보다 약 3배 정확).
  - 녹음 잡음이 아주 심하면(공사장·바람) Adobe `media_enhance_speech` 로 먼저 다듬은 파일을 쓴다.
- 웹 화면을 쓰는 사용자에게는 같은 파일을 2단계 "내 목소리 / 다른 AI 음성 파일" 칸에 올리라고 안내한다.

### E. 배경음악
- 저작권 걱정 없는 BGM: freefield 가 켜져 있으면 `python -m reels.freefield music "upbeat lo-fi, cafe, light percussion" --seconds <영상 길이+2> -o bgm.wav` 로 만들어 `--bgm` 으로 넣는다 (무료, 영어 설명이 가장 정확하다). 말소리 구간에서는 자동으로 작아진다. 몽타주는 컷이 이 음악의 박자에 맞춰진다.
- freefield 가 없으면 사용자가 가진 음원 파일을 쓰거나 BGM 없이 만들고 인스타 음원을 얹는다.
- 음원이 하나도 없는 사진 모음은 짧은 곡을 직접 써도 된다: MIDI 로 쓰고 `fluidsynth` + `fluid-soundfont-gm`(FluidR3, MIT)으로 소리를 낸다. 100 BPM 이면 한 박이 꼭 18프레임이라 컷이 박자에 정확히 떨어진다. 소리를 들어 볼 수 없으니 악기별 크기·반음 부딪힘을 재서 확인하고, 직접 쓴 곡이라고 알리며 마음에 안 들면 올릴 때 인스타 음원으로 바꾸라고 안내한다.
- 인스타 유행 음원: Spotify `search` 로 분위기에 맞는 후보를 찾아 링크와 함께 보여 준다. 사용자가 고르면 BGM 없이 렌더하고, 예약할 때 `--ig-audio "곡명 아티스트"` 를 붙인다 (인스타 **비즈니스 계정**만 가능).
- 출처를 모르는 음악 파일은 넣지 않는다.

### F. 렌더와 검수
```bash
python make_reel.py <미디어...> --info-json info.json --from-json OUT/script.json [--voice-dir VOICES] [--bgm bgm.mp3] [--fit 30] -o OUT
```
- **자동 검수**: 엔진이 완성본을 끝까지 다시 보며 멈춘 화면·번쩍임·떨림·검은 화면·말 중간 컷·자막 속도·음량을 잰다. 마지막 줄이 `검수 통과` 가 아니면 `OUT/report.md` 에서 시각과 이유를 읽고 고친다.
- `OUT/contact.jpg`(자동으로 만들어짐)를 Read 로 보고 자막 오타, 말과 화면이 맞는지, 강조 문구가 너무 긴지 확인한다. 문제가 있으면 script.json 의 대사·`hints`·`media` 를 고쳐 다시 렌더한다. 소재 분석은 저장돼 있어 두 번째부터 빠르다.
- **초안 먼저 (선택)**: 사용자가 "확인하고" 를 원하거나 장면이 많으면 `--draft`(540p 프록시, 수 배 빠름)로 먼저 만들어 contact.jpg 를 확인하고, 괜찮으면 `--draft` 없이 본편을 렌더한다. 초안 파일은 올리지 않는다.
- **표지**: 기본으로 0초 프레임(제목이 0초부터 보임)이 표지다. 첫 장면이 훅이어야 표지도 좋아진다. 다른 장면을 원하면 `--cover-at 초`.
- **휴대폰 확인**: 결과를 보낼 때 "휴대폰에서 소리 켜고 한 번 보세요 — 자막 크기·음량·첫 2초 훅" 을 한 줄로 권한다. 자막과 목소리가 어긋난다고 하면 `--align whisper` 또는 `--jcut 0` 을 확인한다.
- **추가 옵션** (사용자가 원하거나 CLAUDE.md 스타일에 있을 때): `--aspect both`(유튜브 16:9 함께, `caption_youtube.txt` 해시태그 2개), `--outro`(모션 그래픽 엔딩 카드 · `--outro remotion` 은 `review-reels/motion` 에서 `npm install` 한 뒤), `--look warm|natural|cool|vivid|film|mono` 또는 `--lut 파일.cube`(시리즈 색감 통일), `--watermark "@아이디"`(모든 화면), `--jcut 0.15`(다음 장면 목소리가 먼저).
- 로그에 `화면이 모자라 …번 소재로 이어 붙였습니다` 가 나오면 그 장면의 클립이 말보다 짧은 것이다. 장면의 `media` 에 어울리는 소재를 더 넣거나 더 긴 클립을 쓴다 (클립에 미리 슬로모션을 걸어 두지 않는다. 엔진이 느린 화면을 부드럽게 만든다).
- **길이 맞추기 (`--fit 초`)**: "30초로 줄여줘", "배속해서 ○초로" 같은 요청에 쓴다. 문장 사이 쉼을 줄이고, 그래도 길면 목소리를 빠르게(최대 1.35배) 하고, 영상은 같은 장면을 그만큼 배속해 내용을 잘라내지 않는다. 로그의 `○초에 맞춤: … 목소리 ×배 · 영상 ×배속` 을 사용자에게 알린다. 목소리가 1.25배를 넘으면 빠르게 들릴 수 있으니 대사를 줄이는 방법도 함께 제안한다. 대사가 그대로라 외부 음성도 다시 만들 필요가 없다.
- **올리기 전 훅 점검**: `contact.jpg` 와 `report.md` 로 첫 2초에 결론·질문·반전이 보이는지, 같은 화면이 4초 넘게 이어지는 곳이 없는지 본다. 약하면 첫 장면의 대사나 컷을 바꾸자고 제안한다.

### G. 보관과 기록
- **Drive 보관**: 폴더 "리뷰 릴스"가 있는지 `search_files` 로 찾고, 없으면 `create_file(title, contentMimeType: "application/vnd.google-apps.folder")` 로 만든다.
  - ⚠ **커넥터 호출 한 번에 파일은 약 3MB 까지**다. 1080p 릴스 원본(보통 6~15MB)은 커넥터로 못 올린다. 한도를 넘는 파일을 잘라 보내거나 몰래 다른 방법으로 보내지 말고, 아래 중에서 사용자에게 고르게 한다.
    1. **사용자 PC 에서 작업할 때 (가장 좋음)**: Google Drive 데스크톱의 동기화 폴더로 바로 렌더한다 → 원본 화질 그대로 자동 업로드된다.
       `-o "<내 드라이브 경로>/리뷰 릴스/<상품>"` (Windows 예: `G:/내 드라이브/리뷰 릴스/돈까스`, macOS 예: `~/Library/CloudStorage/GoogleDrive-…/내 드라이브/리뷰 릴스/돈까스`).
    2. **미리보기본 올리기 (화질 낮춤, 동의 필요)**: `python -m reels.publish preview --manifest OUT/publish.json` 로 720p·2.9MB 이하 `reel_preview.mp4` 를 만든다. 출력의 `drive_file_ref` 를 그대로 쓴다.
    3. 원본은 사용자가 직접 올린다 (파일 전달).
  - 커넥터로 올릴 때: `create_file` 에 `{"title": "<상품>_릴스.mp4", "parentId": <폴더 id>, "contentMimeType": "video/mp4", "disableConversionToGoogleType": true, "base64Content": "sha256:<hex>:<절대경로>"}` 를 넘긴다 (`sha256sum` 으로 hex 를 구한다).
    파일 내용은 앱이 채워 넣으므로 base64 를 직접 쓰지 않는다. 표지(`cover.jpg`, image/jpeg, 보통 0.3MB 안팎)도 같은 방식으로 올린다.
  - Metricool 예약에는 **원본 화질** 링크를 쓴다. 미리보기본은 예약에 쓰지 않는다.
- **기록**: 사용자가 정한 곳 하나에만 남긴다. 시트면 `append_values` 로 `[날짜, 상품, 길이, Drive 링크, 예약 시각, 상태]` 를 넣는다. Notion 이면 `notion-create-pages` 로 남기되, 위치를 정하지 않았으면 비공개 초안으로 만든다.

### H. 인스타 예약 (Metricool)
1. `getBrandSettings` 로 `blogId`, `timezone` 을 얻고 인스타 연결을 확인한다.
2. 시간을 사용자가 안 정했으면 `getBestTimeToPostByNetwork(brandId, fromDate=지금, toDate=+7일, timezone, socialNetwork="instagram")` 로 상위 2~3개를 제안한다.
3. 영상 URL 은 G 에서 올린 Drive 파일 링크를 쓴다 (Metricool 에 Google Drive 가 연결돼 있어야 함).
   안 되면 `share_file(permissionId="anyoneWithLink", role="reader")` 가 필요한데, **공개 링크가 되므로 반드시 먼저 묻는다.**
4. 페이로드를 스크립트로 만든다 (손으로 JSON 을 쓰지 않는다):
   ```bash
   python -m reels.publish metricool --manifest OUT/publish.json --media-url "<url>" \
       --at 2026-12-01T19:30 --tz <timezone> --mode draft [--ai-label] [--ig-audio "곡 검색어"] [--type TRIAL_REEL]
   ```
   출력의 `warnings` 가 있으면 먼저 해결한다 (캡션 2200자, 해시태그 30개, 협찬 표기).
5. 사용자에게 **게시 시각, 캡션 앞부분, 모드(draft 임시저장 / notify 알림 후 직접 게시 / auto 자동 게시), AI 라벨**을 보여 주고 확인받는다.
   그다음 `createScheduledPost(blogId, date, info)` 를 부른다. 기본은 draft 이고, auto 는 사용자가 분명히 원할 때만 쓴다. 응답의 `plannerUrl` 을 전달한다.
6. (선택) Google Calendar `create_event` 로 "릴스 업로드" 알림을 만든다.

### I. 성과 확인
- `getAnalyticsAvailableMetrics(network="instagram", connector="reels")` 로 지표 id 를 찾는다.
- `getAnalyticsDataByMetrics(brandId, from, to, metrics)` 로 조회수·도달·저장·평균 시청 시간을 가져온다.
- 관리표(시트/Notion)에 적고, 잘된 훅·길이 패턴을 다음 대본 제안에 반영한다.

### J. 말하는 영상 · 몽타주 · 쇼츠 (리뷰가 아닌 영상)
```bash
cd review-reels
python auto_edit.py <폴더 또는 파일들> --plan-only -o OUT [--mode talk|montage|shorts] [--words "이름, 상품명"] [--bgm 음악.mp3] [--length 30] [--count 5]
python auto_edit.py <같은 소재> --edit OUT/edit.json -o OUT [같은 옵션] [--draft]
```
1. `--plan-only` 로 계획을 세우고 출력된 목록과 `OUT/edit.json` 을 읽는다. **구도 미리보기** `OUT/plan_1.jpg …` 도 Read 로 본다: 컷마다 처음·가운데·끝이 실제로 잘리는 모양 그대로 나오고, 노란 띠가 자막 자리, 하늘색 띠가 제목 자리다. 얼굴이나 말하고 있는 물건이 띠에 걸리면 `zoom`·`focus`·`frame` 을, 같은 구도가 이어져 튀면 뒤 컷의 `zoom` 을 고치고 `--edit OUT/edit.json --plan-only` 로 다시 본다 (렌더는 그다음). 그다음 아래처럼 다듬는다.
   - **말하는 영상** (`sentences`): `text` 의 받아쓰기 오류를 문맥으로 고친다 (자막이 된다). `keep` 으로 남길 문장을, 줄 순서로 이야기 순서를 정한다. 낱말을 지우면 그 말이 영상에서도 잘린다. `broll` 은 말 위에 얹을 설명 화면이다.
   - **몽타주** (`shots`): `OUT/media/mNN_sheet.jpg`(사진은 `mNN_preview.jpg`)를 Read 로 보고 소재·`from`·`length`·순서를 다듬는다. 음악이 있으면 길이는 박자에 맞춰 조금 바뀐다.
     컷마다 더 적을 수 있다: `text`(날짜·장소 같은 작은 글), `title`(이 컷부터 위쪽에 뜨는 장 제목), `zoom`·`focus`(크게 볼 배율과 점), `frame`(`fill`·`fit`·`fit:0.8`), `move`·`amount`(카메라), `transition`,
     `sound`(1 = 이 컷의 말·웃음을 음악 위로, 0 = 끔), `say`(그 말의 자막: `[["하나", 0.1, 0.9], ["둘!", 1.5, 2.3]]`, 컷 안의 초), `big`(가운데 큰 글), `speed`(0.5 = 느리게, 0 = 그 순간에서 멈춤).
     `tell`(이 컷부터 읽을 내레이션)·`speak`(읽는 소리가 자막과 다를 때), `stamp`(말이 끝날 때 찍히는 도장), `focus: [[초, 가로, 세로], …]`(움직이는 것 따라가기), `frame: "fit:0.6"`(세로 영상도 낮은 창으로 — 화면 맨 아래에 있는 것을 자막 위로 올릴 때).
   - **쇼츠** (`picks`): 대사(`text`)를 읽고 **훅이 가장 강한 구간**(결론·반전·질문으로 시작하는 곳)에 `use` 를 켜고, `start`/`end` 와 `title`(12자 안팎 훅)을 정한다.
2. 사람 이름·상호·상품명이 나오면 사용자 메시지나 화면 글자에서 찾아 `--words` 로 준다 → 받아쓰기와 자막이 그 표기로 맞춰진다. 확실하지 않은 이름은 묻는다.
3. `--edit` 로 렌더하고 F 의 자동 검수와 `contact.jpg` 로 확인한다. 쇼츠는 `short_NN.mp4` 마다 업로드 정보(`short_NN.json`)가 따로 있어 하나씩 예약할 수 있다. 여러 편이면 가장 좋은 3편을 먼저 올리자고 제안한다.
- 화면에 자막이 이미 박혀 있으면 엔진이 겹쳐 넣지 않고 글자가 잘리지 않게 틀을 잡는다. 옆으로 누운 영상·사진은 로그에 안내가 나오며 `--turn` 으로 세운다 (번호는 준 파일 순서).
- **앨범을 폰으로 찍은 사진**은 알아서 여백을 잘라 반듯하게 펴고, 누웠으면 세우고, 맨 앞에 둔다. **네컷 사진**은 칸마다 나눠(`이름-1.jpg` …) 같은 자리에서 한 칸씩 빠르게 넘긴다. 잘못 알아봤으면 `--prints off`(info.txt 는 `앨범사진: 그대로`)로 다시 만든다. 비닐에 비친 빛은 지우지 않는다 (얼굴 색이 같이 바뀐다). `zoom`·`focus` 로 또렷한 쪽을 크게 잡는다.
- **가족·추억 사진 모음**은 옛 사진 → 지금 순서로 놓고, 마지막은 다 같이 나온 사진으로 끝낸다. 글은 사진에 찍힌 날짜나 네컷 테두리의 글처럼 눈에 보이는 것만 쓴다. 이름은 화면에 넣지 않고, 누가 누구인지("이 아이가 커서…")는 사용자가 말해 줬을 때만 쓴다.
- 사진만 있으면 소리가 없다. 음악을 묻거나, 클라우드처럼 freefield 를 못 쓰는 곳이면 E 의 방법으로 짧은 곡을 직접 써서 넣는다.
- 몽타주는 현장 소리를 살린다. 이름이나 아이 목소리가 들리면 `--mute` 를 권한다.
- **일상·아이 영상이 여러 개면** 음악(`--style beat`) 위에 재미있는 말이 들리는 몇 컷만 `sound: 1` 로 살리는 편이 낫다. 살릴 구간은 받아쓰기로 시작·끝을 정하고, 같은 구간을 앞뒤로 달리 잘라 두세 번 다시 받아써서 **이름과 전화 통화가 섞이지 않는지** 확인한다. 두 번 이상 같은 말로 받아써진 것만 `say` 에 적고, 확실하지 않으면 적지 않는다 (한 낱말만 확실하면 그 낱말만 적는다).
  반복되는 말이나 행동 하나(예: 만세)를 첫 컷과 마지막 컷에 두면 이야기가 된다. 날짜는 파일의 촬영 시각으로만 적는다.
- **"스토리를 가미해서" 라고 하면** 내레이션으로 엮는다.
  1. 먼저 모든 영상을 보고 듣는다. 이야기의 화자와 반복되는 농담은 **소재에 실제로 찍힌 것**에서 찾는다 (옷이나 간판에 적힌 글자, 늘 같이 나오는 동물, 되풀이되는 행동). 찍힌 순서와 날짜는 그대로 두고, 화면과 다른 말(몇 개를 맞혔는지, 누가 무엇을 했는지)은 하지 않는다.
  2. 첫 문장 3초에 누가 무엇을 하는 이야기인지 나오게 하고, 마지막은 처음에 깔아 둔 것을 되받아 끝낸다. 문장은 10~25자, 말과 말 사이에 현장 소리를 들려주는 컷(`sound: 1`)을 3~4문장마다 하나씩 둔다.
  3. `--plan-only` 로 컷 시각과 구도 미리보기를 받아 본 뒤 음악을 쓴다. 장면마다 분위기를 바꾸고 중요한 순간에 소리를 맞췄으면 `length` 를 못 박고 `music_from: 0` 으로 렌더한다.
  4. 이야기와 내레이션은 지어낸 것이라고 보고에 밝힌다. 이름은 넣지 않는다. AI 음성이므로 올릴 때 AI 표시(`--ai-label`)를 권한다.
- **아이가 옷을 벗고 있거나 목욕·기저귀 차림인 장면은 쓰지 않는다.** 소재에서 빼고, 뺐다고 알린다.
- 원본 화질 그대로 자른 컷(`--copy-cuts`)이 필요하거나 최소·최대 길이를 정할 때는 `make_shorts.py` 를 쓴다 (`--list-only` → `--pick picks.json`).
- **이 방식들의 소재는 외부 서비스로 보내지 않는다** (가족·얼굴·목소리). MCP 로 보정이 필요하면 먼저 묻는다.
- 본인이 찍었거나 쓸 권리가 있는 영상에만 쓴다. 다른 사람 영상(유튜브 다운로드 등)은 만들지 않는다.

### K. Wan 2.2 — 메인 AI 영상 도구
[Wan 2.2](https://github.com/Wan-Video/Wan2.2)(Apache-2.0, 상업적으로 써도 됨, 한국 제한 없음)를 사용자 PC 의 그래픽카드로 돌린다. 크레딧이 없고 사진이 밖으로 나가지 않는다. AI 로 영상을 만들 일이 있으면 언제나 이것을 먼저 쓴다.
- **설치 (사용자 PC, 한 번)**: `review-reels/install_wan.bat` 더블클릭. NVIDIA RTX 20 시리즈 이상, 그래픽 메모리 8GB, 메모리 16GB(32GB 권장), 빈 공간 약 25GB 가 필요하다. 되는지만 볼 때는 `install_wan.bat --check`, 큰 모델(14B, 그래픽 메모리 24GB)까지는 `--big`, 다른 드라이브는 `--dir D:\wan`, 지울 때는 `--remove`. 끊겨도 다시 실행하면 이어서 받는다.
- **릴스에서는 따로 부르지 않는다.** 설치돼 있으면 `make_reel.py`·`auto_edit.py`·웹 화면이 사진 컷마다 카메라 움직임을 만들어 붙인다. **움직임만 Wan 에서 가져오고 화소는 원본 사진 그대로**라 상품의 글자·색·모양이 바뀌지 않는다. 끄려면 `--wan off`(info.txt 는 `사진움직임: 아니오`).
  - 처음 한 번은 사진마다 1분 안팎(RTX 3060 어림, 좋은 카드는 더 짧음)이 걸린다. 사진이 많으면 먼저 알린다. 만든 움직임은 결과 폴더 `wan/` 에 남아 다시 만들 때는 바로 쓴다. `--draft` 는 새로 만들지 않는다.
  - 로그의 `확대·이동으로 둡니다 — 이유` 는 결과가 못 미더워 버렸다는 뜻이다. 고칠 필요 없다. 사람 얼굴이 있는 사진은 늘 확대·이동만 쓴다.
- **하나씩 만들 때**
```bash
python -m reels.wan status                                              # 설치됐는지
python -m reels.wan move 사진.jpg --camera in --seconds 3 -o 움직임.mp4    # in · out · left · right · up · down (원본 화소 그대로)
python -m reels.wan move 풍경.jpg --live --text "gentle waves, drifting clouds" -o 살아있는풍경.mp4
python -m reels.wan scene "soft morning light over an empty cafe table, steam in the air" -o 분위기.mp4 [--wide]
```
  - `--live` 와 `scene` 은 화면을 AI 가 새로 그린다 (`--live` 에 `--text` 가 없으면 카메라만 움직이고, 있으면 물결·김처럼 사진 속 것도 움직인다). **리뷰 대상(제품·음식·매장)과 사람이 나오는 사진에는 쓰지 않는다.** 풍경·하늘·물결 같은 사진과, 대상이 나오지 않는 분위기 컷에만 쓴다. 다 만들면 처음·가운데·끝 프레임을 Read 로 보고 없던 것이 생겼으면 `--seed` 를 바꿔 한 번만 다시 만든다. 이쪽은 한 편에 몇 분씩 걸린다.
  - `--text` 에는 **보이고 싶은 것과 카메라 움직임만** 영어로 쓴다. "no hands", "still scene" 처럼 쓰면 오히려 손이 나타나고 카메라가 멈춘다 (시험에서 확인). 피할 것은 `wan.py` 의 `AVOID` 에 이미 들어 있다.
  - Wan 으로 만든 파일에는 AI 표시가 남아서, 릴스 소재로 넣으면 `publish.json` 의 `ai_motion` 이 켜지고 업로드 값에 AI 표시가 붙는다.
- **클라우드 세션에는 그래픽카드가 없어 돌릴 수 없다** (사진은 확대·이동으로 만들어진다). 사용자가 빌린 GPU 에 ComfyUI + 같은 모델 파일을 올려 두었다면 https 주소를 `WAN_URL` 로 넣는다. 빌리는 비용을 먼저 알리고, 사진이 그 서버로 가므로 가족·아이가 나오는 소재는 보내지 않는다.

### L. freefield — 배경음악·효과음·사진 선명하게·누끼
[freefield](https://github.com/neuregex/freefield)(MIT)는 공개 모델을 사용자 PC 에서 돌리는 도구다. 크레딧이 없고 소재가 밖으로 나가지 않는다.
- **설치 (사용자 PC, 한 번)**: Windows 에서 `review-reels/install_freefield.bat` 더블클릭. NVIDIA RTX 20 시리즈(그래픽 메모리 8GB) 이상이 필요하고, 컴퓨터 메모리는 사진 기능만이면 16GB, 배경음악·효과음은 32GB 이상이어야 한다. 되는지만 볼 때는 `install_freefield.bat -CheckOnly`. 맞지 않으면 설치를 멈추고 이유를 알려 준다.
- 클라우드 세션에서는 돌릴 수 없다. 사용자 PC 의 세션에서 쓰거나, 사용자가 빌린 GPU 의 주소를 주면 `FREEFIELD_URL` 로 넣는다 (비용과 소재 규칙은 K 와 같다).
- Wan 2.2 와 그래픽 메모리를 나눠 쓰지 않게, 둘 중 하나만 켜 둔다 (Wan 은 쓸 때만 저절로 켜지고 꺼진다).
```bash
python -m reels.freefield status                                    # 켜져 있는지, 쓸 수 있는 기능
python -m reels.freefield music "warm acoustic, cozy kitchen" --seconds 32 -o bgm.wav
python -m reels.freefield sound "butter sizzling in a pan" --seconds 6 -o sfx.wav
python -m reels.freefield upscale 사진.jpg -o 선명.png [--scale 4]
python -m reels.freefield cutout 제품.jpg -o 누끼.png
```
- `upscale` 은 원본에 없던 질감과 글자를 그려 넣을 수 있다 (작고 흐린 사진일수록 심하다. 버터 사진에서 없던 갈라짐이 생기는 것을 확인함). 원본과 나란히 Read 로 보고, 제품이 달라 보이거나 성분표·가격·유통기한 글자가 바뀌었으면 쓰지 않는다. 배경·분위기 컷에는 괜찮다.
- `music` 으로 만든 음악을 넣은 영상은 올릴 때 AI 표시를 켠다 (`--ai-label`). 음악 모델(MiniMax-Music3)의 사용 조건이 공개된 곳에 올릴 때 AI 로 만들었다고 밝히게 한다.
- 리뷰 대상을 바꾸는 freefield 의 다른 앱(제품샷·배경 교체·부분 다시 그리기 등)은 리뷰·광고에 쓰지 않는다. 사람을 바꾸는 앱(얼굴 교체 등)은 아이와 다른 사람에게 쓰지 않는다.
- **MiniMax H3 로 도는 것은 설치하지도 쓰지도 않는다.** 모델 사용 허가(MiniMax H3 Community License)가 한국·미국·영국·EU 를 제외하고, 만든 결과물을 쓰는 것도 막는다 (2026-12-25 확인). MiniMax H3 본체, Openjutsu, Imagination Studio 의 영상 기능, freefield 의 `h3-video`·`h3-photo`·`extend-video`·`reshoot` 이 해당한다. 영상은 Wan 2.2 로 만든다.

## 3. 반드시 지킬 것
- **허위 리뷰 방지**: 사용자가 찍은 실제 사진·영상이 주인공이다. 리뷰 대상(제품·음식·장소)의 모양·색·크기·양·성능·상태를 AI 로 바꾸거나 없는 장면을 만들지 않는다 (고명·소스 추가, 광택·색 보정, 매장을 넓거나 붐비게, 손·사람 추가 모두 금지).
- **AI 영상·이미지 생성은 보조로만**: 멈춘 사진에 카메라 움직임 주기(Wan 2.2, 원본 화소 그대로), 대상이 나오지 않는 분위기 컷·전환, 표지 정리에만 쓴다. 화면을 새로 그린 결과에서 대상이 바뀌었거나 없는 것이 생겼으면 쓰지 않고, 프롬프트를 고쳐 한 번만 다시 만든다.
- **비용**: 돈이나 크레딧이 드는 서비스(Adobe 편집, 빌린 GPU 등)를 쓰기 전에 무엇을 몇 개 만들고 얼마가 드는지 표로 알리고 승인받은 것만 한다. 승인이 없으면 무료 기본 엔진으로 진행한다.
- **외부로 나가는 일**: Metricool 예약, Drive 공개 공유, 메일 발송, 시트·Notion 쓰기는 사용자가 요청했거나 확인한 경우에만 한다. 예약 기본값은 draft 다.
- **표기**: 협찬·제공 리뷰는 `#광고/#협찬` 과 캡션 첫 줄 `[광고]` 를 넣는다. AI 음성·AI 생성 이미지를 썼으면 `--ai-label` (Instagram `isAiGenerated`) 를 권한다.
- **음악 저작권**: 직접 만든 음원, 생성 음원, 인스타 음원만 쓴다.
- **개인정보**: 외부 생성 프롬프트에 이름·연락처·주소를 넣지 않는다. 소재에 다른 사람 얼굴, 차량 번호판, 영수증·카드, 주소·송장, 화면 속 메시지, 명찰이 보이면 파일과 위치를 알려 주고 가릴지 묻는다 (얼굴은 B-2).

## 4. 클라우드 세션에서 막힐 때
원격 컨테이너는 네트워크 허용 목록이 있어 다음이 막힐 수 있다:
- `speech.platform.bing.com` (edge-tts)
- `raw.githubusercontent.com` (폰트)
- `huggingface.co` 와 모델 파일 서버 (Whisper 모델 첫 다운로드) → 막히면 말소리 구간 방식으로 자동 대체 (말하는 영상은 쉼만 보고 편집하고 자막은 없음)

막히면 대체 경로로 계속 진행한다 (무음+자막, 시스템 폰트, 로컬 음성). 그리고 `get_environment` 를 확인한 뒤 해당 호스트 추가를 한 번만 제안한다 (`update_environment` / `create_environment`).
사용자 PC 의 Claude Code 에서는 보통 막히지 않는다.
