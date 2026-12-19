# 리뷰 릴스 메이커 🎬

음식·제품·굿즈 **리뷰 사진/영상을 올리면** 인스타그램 릴스(1080×1920)를 자동으로 만들어 주는 도구입니다.

| 기능 | 하는 일 |
|---|---|
| **AI 대본** | Claude 가 사진·영상 프레임을 보고 장면별 리뷰 대본, 상단 제목, 게시글 문구, 해시태그를 씀 (API 키 없으면 입력한 정보로 템플릿 대본) |
| **AI 음성** | Microsoft Edge 신경망 TTS (무료, 키 불필요) — 여성 선희 / 남성 인준 / 남성 현수, 속도 조절 |
| **자막** | 음성의 단어 타이밍에 맞춰 짧게 끊어 표시, 읽는 단어 노란색 강조, 상단 제목, 노란 박스 강조 문구 |
| **자동 프레임 편집** | 세로 사진은 꽉 채우고 피사체 쪽으로 크롭, 가로/정사각형은 블러 배경 + 켄 번즈 줌·팬 |
| | 영상은 선명도·움직임 점수로 **가장 좋은 구간을 자동 선택**, 가로 영상을 세로로 자를 때 **피사체를 따라 카메라 이동** |
| | 장면 길이를 음성 길이에 맞춤, 전환 효과(페이드·슬라이드), 배경음악 자동 더킹(말할 때 작아짐), 인스타 권장 음량(-14 LUFS) |
| **결과물** | `reel.mp4`, 자막 `reel.srt`, 표지 `cover.jpg`, 게시글 `caption.txt`, 대본 `script.json`, 장면별 대사 `narration.json`, 업로드 정보 `publish.json` |

자막·제목은 릴스 화면 UI(아래 캡션, 오른쪽 버튼)에 가리지 않는 안전 영역에 배치됩니다.

---

## 0. 설치 없이 GitHub 에서 쓰기 ☁️

PC 에 Python·ffmpeg 를 설치하지 않고 **GitHub 클라우드에서** 바로 쓸 수 있어요. 두 가지 방법이 있습니다.

### A. 사진만 올리면 자동으로 만들기 (GitHub Actions) — 추천
1. 저장소의 [`reels-inbox/`](../reels-inbox) 폴더에서 **Add file → Create new file** → 이름에 `치즈돈까스/info.txt` 입력 → [양식](../reels-inbox/_양식/info.txt) 내용을 붙여 넣고 고쳐서 **Commit changes**.
2. 그 폴더에서 **Add file → Upload files** 로 사진·영상을 올리고 **Commit changes**.
3. 3~5분 뒤 **Actions** 탭이 ✅ 가 되면, **Releases** 에서 `reel.mp4` · `cover.jpg` · `caption.txt` 를 받아요.
   (실행 화면의 **Summary** 에 게시글 문구와 장면별 대사가 바로 보여요.)
- AI 음성(무료 Edge 음성)은 GitHub 서버에서 정상적으로 만들어져요.
- `Settings → Secrets and variables → Actions` 에 `ANTHROPIC_API_KEY` 를 넣으면 Claude 가 사진을 보고 대본을 써요.
- 공개 저장소의 Actions 는 무료, 비공개 저장소는 무료 플랜 기준 매달 일정 시간(분)이 제공돼요. 릴스 1개에 약 3~5분 걸려요.

### B. 브라우저 안에서 웹 화면 쓰기 (GitHub Codespaces)
1. 저장소 첫 화면 **Code → Codespaces → Create codespace on (브랜치)** 를 눌러요.
2. 처음 한 번 2~4분 동안 ffmpeg·패키지가 자동 설치되고, **리뷰 릴스 메이커 웹 화면이 새 탭으로 열려요.**
   (안 열리면 아래 **포트** 탭에서 7860 의 🌐 아이콘)
3. 사용법은 아래 "2. 실행" 의 웹 화면과 같아요. 결과는 화면에서 바로 내려받아요.
- Codespaces 는 개인 계정에 매달 무료 사용 시간이 있어요. 다 쓰면 멈추니까, 끝나면 **Codespaces 목록에서 Stop** 하세요.

> ⚠ **공개 저장소**에 올린 사진·영상과 Releases 의 완성본은 누구나 볼 수 있어요. 얼굴·집·위치가 나오면 저장소를 비공개로 바꾸거나 비공개 저장소에서 쓰세요.

## 1. 설치 (처음 한 번)

1. **Python 3.10 이상** — https://www.python.org/downloads/ (Windows 는 설치 시 *Add to PATH* 체크)
2. **ffmpeg**
   - Windows: `winget install Gyan.FFmpeg`
   - macOS: `brew install ffmpeg`
   - Ubuntu: `sudo apt install ffmpeg`

## 2. 실행

- **Windows**: `run_windows.bat` 더블클릭
- **macOS / Linux**: 터미널에서 `./run_mac_linux.sh`

처음 실행 때 필요한 패키지와 자막 폰트(Pretendard)를 자동으로 받습니다.
브라우저에서 **http://127.0.0.1:7860** 이 열리면:

1. **올리기** – 사진·영상을 끌어다 놓고(순서 조정 가능) 상품명, 가격, 좋았던 점, 아쉬운 점, 별점, 한줄평 입력
2. **대본 확인** – 장면마다 대사·강조 문구 수정, 썸네일을 눌러 보여줄 사진/영상 선택, 목소리·속도·프레임·전환·자막·배경음악 설정
3. **영상 완성** – 미리보기 후 MP4 받기, 게시글 문구 복사

> 작업 파일은 `workspace/` 폴더에 쌓입니다. 용량이 커지면 지워도 됩니다.

## 3. Claude 자동 대본 켜기 (선택)

API 키가 있으면 Claude(`claude-opus-5-5`)가 사진을 직접 보고 훅(첫 2초) → 포인트 → 아쉬운 점 → 별점 → 저장 유도 순으로 대본을 씁니다.
키는 https://console.anthropic.com 에서 발급합니다. 사용한 만큼 요금이 나옵니다.

```bash
# Windows (PowerShell)
setx ANTHROPIC_API_KEY "sk-ant-..."     # 설정 후 창을 새로 열기
# macOS / Linux
export ANTHROPIC_API_KEY="sk-ant-..."
```

키가 없거나 호출이 실패하면 자동으로 **템플릿 대본**으로 넘어가므로 키 없이도 쓸 수 있습니다.

## 4. 명령줄로 쓰기 (여러 개 한꺼번에 만들 때)

```bash
python make_reel.py 사진폴더/ --name "치즈 돈까스" --category food --price "12,900원" \
    --rating 4.5 --pros "겉은 바삭 속은 촉촉" --pros "치즈가 쭉 늘어나요" \
    --cons "소스가 조금 짜요" --verdict "재방문 의사 있음" \
    --voice female --bgm 음악.mp3 -o 결과폴더
```

| 옵션 | 값 |
|---|---|
| `--category` | `food` 음식 · `product` 제품 · `goods` 굿즈 · `etc` |
| `--tone` | `friendly` 친근 · `honest` 솔직담백 · `energetic` 텐션 업 |
| `--voice` | `female` 선희 · `male` 인준 · `male2` 현수 |
| `--rate` | 말 속도 % (기본 10) |
| `--frame` | `auto` · `fill` 꽉 채우기 · `fit` 블러 배경 |
| `--transition` | `mix` · `fade` · `slide` · `none` |
| `--subs` | `highlight` 단어 강조 · `plain` · `off` |
| `--original-audio 0.3` | 원본 영상 소리를 30% 크기로 섞기 (ASMR·지글지글 소리에 좋음) |
| `--sponsored` | 협찬·광고 표기 (#광고, 게시글 첫 줄 [광고]) |
| `--info-json info.json` | 리뷰 정보를 JSON 파일로 (구글 시트 한 줄을 옮길 때) |
| `--voice-dir 폴더` | 장면별 음성 파일(01.mp3, 02.wav …)을 AI 음성 대신 사용 — 내 녹음, Higgsfield·ElevenLabs 음성 등. 앞뒤 무음 자동 제거 |
| `--script-only` / `--from-json` | 대본만 만들고 `script.json` 을 고친 뒤 그걸로 렌더 |
| `--aspect both` | 같은 대본으로 릴스(9:16) + 유튜브(16:9, `reel_16x9.mp4`)를 함께. 유튜브 설명(`caption_youtube.txt`, 해시태그 2개)도 생김 |
| `--draft` | 절반 크기(540p)로 빠르게 미리보기. 확인 후 빼고 다시 렌더 |
| `--outro` / `--outro remotion` | 모션 그래픽 엔딩 카드 (상품명 → 별점이 하나씩 튕기며 → 가격·한줄평 → '저장하고 팔로우') |
| `--look warm` / `--lut 파일.cube` | 시리즈 색감 통일 (`natural` `warm` `cool` `vivid` `film` `mono`, 또는 LUT) |
| `--watermark "@아이디"` | 모든 화면에 워터마크 (PNG 파일도 가능) |
| `--jcut 0.2` | J컷: 다음 장면 목소리가 화면 전환보다 0.2초 먼저 |
| `--cover-at 0` | 표지 시점(초). 기본 0 = 첫 프레임 (제목이 0초부터 보여 그대로 표지) |
| `--voice-clean auto` | 외부 음성: 잡음 제거(잡음 있을 때) → 0.3초 넘는 쉼 줄이기 → 장면끼리 음량 맞추기 |
| `--align auto` | 외부 음성 자막 타이밍: Whisper(설치돼 있으면) → 말소리 구간 비례 |

결과물: `reel.mp4`(H.264 crf 18 · slow) · `cover.jpg`(0초) · `reel.srt` · `reel.vtt` · `caption.txt` · `publish.json`

### 긴 영상 → 쇼츠 여러 개 (`make_shorts.py`)

```bash
python make_shorts.py 라이브.mp4 -o 쇼츠 --list-only                     # 후보(candidates.json)만
python make_shorts.py 라이브.mp4 -o 쇼츠 --count 5 --cut-silence 0.3 --copy-cuts
python make_shorts.py 라이브.mp4 -o 쇼츠 --pick picks.json --aspect both  # [{"start":..,"end":..,"title":"훅"}]
```

- 문장 경계(Whisper, 없으면 쉼) · 장면 전환 · 소리 크기 · 화면 점수로 15~45초 하이라이트를 고릅니다.
- 얼굴을 따라가며 9:16 으로 자르고, 단어 자막(Whisper 가 있을 때) · 음량 -14 LUFS · 0초 표지를 넣습니다.
- `--cut-silence 0.3` = 0.3초 넘는 무음을 잘라 점프컷, `--copy-cuts` = 원본 화질 그대로(-c copy) 컷도 `raw/` 에 저장.
- 본인이 찍었거나 쓸 권리가 있는 영상에만 쓰세요.

### (선택) Whisper · Remotion

- **Whisper 단어 자막**: `pip install faster-whisper` → 처음 한 번 Hugging Face 에서 모델을 받습니다 (`REELS_WHISPER_MODEL=small` 기본, `medium`·`large-v3-turbo` 는 더 정확·더 느림). 없으면 말소리 구간 방식으로 자동 대체.
- **Remotion 엔딩 카드**: Node.js 설치 후 `cd motion && npm install` → `--outro remotion`. `npm run studio` 로 카드 디자인을 브라우저에서 고칠 수 있어요. (Remotion 은 개인·3인 이하 회사 무료, 그보다 큰 회사는 회사 라이선스 필요)

### 대본 직접 쓰기 (`--script 대본.txt` 또는 웹에서 "직접 쓰기")

```text
# 치즈 돈까스 솔직 후기
[1] 성수동에서 제일 핫한 돈까스, 먹어봤습니다!
[2] 겉은 바삭, 속은 촉촉해요 | 겉바속촉
[3,4] 치즈가 이렇게 늘어나요!
다만 소스가 조금 짜요.
저장해 두고 꼭 가보세요!
```

- `#` 첫 줄 = 상단 제목, 한 줄 = 한 장면
- `[번호]` = 보여줄 사진/영상 (1부터, 여러 개면 컷 전환), 생략하면 순서대로
- `| 문구` = 화면에 크게 띄울 강조 문구

## 5. 팁 · 주의

- **배경음악은 저작권 문제 없는 음원만** 쓰세요. 인스타 앱에서 음악을 따로 얹으려면 배경음악 없이 만드는 게 좋습니다.
- 협찬·광고를 받은 리뷰는 표시광고법에 따라 **#광고 / #협찬** 을 꼭 표기하세요 (`협찬·광고 리뷰예요` 체크).
- AI 음성은 인터넷이 필요합니다. 연결이 안 되면 gTTS(`pip install gTTS`) → 무음(자막만) 순서로 자동 대체되고 화면에 경고가 뜹니다.
- 자막 폰트를 바꾸려면 `fonts/Pretendard-ExtraBold.otf` 를 다른 폰트로 바꾸고 `reels/fonts.py` 의 이름을 수정하세요.
- 15~30초 분량이 끝까지 보는 비율이 높습니다. 대본 화면에 예상 길이가 표시됩니다.

## 6. Claude + 연결된 MCP 로 더 하기

Claude Code 에서 이 저장소를 열면 `.claude/skills/review-reels` 스킬이 자동으로 쓰입니다.
"드라이브에 있는 돈까스 사진으로 릴스 만들고 금요일 저녁에 인스타 예약해 줘"처럼 말하면, 단계마다 알맞은 MCP 를 씁니다.

| 하고 싶은 일 | 쓰는 MCP | 비고 |
|---|---|---|
| 대본을 사진 보고 쓰기 | Claude 자체 | API 키 없이도 됨 |
| 더 자연스러운 한국어 음성 · **내 목소리** | Higgsfield (`qwen_audio_tts`, 보이스 클론) | 크레딧 사용 → 미리 비용 안내 후 진행 |
| 직접 녹음한 내레이션 잡음 제거 | Adobe 음성 보정 | |
| 어두운 음식 사진 보정 · 제품 흰 배경 누끼 | Adobe 자동 톤 · 배경 제거 | |
| 저작권 걱정 없는 배경음악 | Higgsfield 음악 생성 | 크레딧 사용 |
| 인스타 유행 음원 고르기 | Spotify 검색 → Metricool 예약 시 인스타 음원 연결 | 인스타 비즈니스 계정만 |
| 올리기 전 바이럴 점수 | Higgsfield 바이럴 예측 | 크레딧 사용 |
| 완성 영상 보관 | Google Drive | 커넥터는 파일당 약 3MB → 원본은 아래 '드라이브 보관' 참고 |
| 여러 상품 줄줄이 만들기 · 성과 기록 | Google Sheets (콘텐츠 관리표) 또는 Notion | |
| 인스타 업로드 예약 · 추천 시간 · 성과 | Metricool | **Metricool 에 인스타 계정 연결 필요** |
| 업로드 알림 | Google Calendar | |

- 돈(크레딧)이 드는 생성, 예약 게시, 공개 공유는 Claude 가 **항상 먼저 확인**합니다. 예약 기본값은 "임시저장(draft)"입니다.
- 웹 화면에서도 2단계의 **"내 목소리 / 다른 AI 음성 파일"** 칸에 장면별 음성을 올리면 그대로 쓰입니다.
- **드라이브 보관**: 커넥터로는 파일 하나에 약 3MB 까지만 올라가서 1080p 원본(보통 6~15MB)은 못 올립니다.
  PC 에서는 Google Drive 데스크톱의 동기화 폴더로 바로 만드세요 → 원본 화질로 자동 업로드됩니다.
  예) `python make_reel.py 사진폴더/ … -o "G:/내 드라이브/리뷰 릴스/돈까스"`
  확인용으로만 올릴 때는 `python -m reels.publish preview --manifest 결과/publish.json` 이 720p·3MB 이하 `reel_preview.mp4` 를 만듭니다.
- Metricool 예약 값은 `python -m reels.publish metricool --manifest 결과/publish.json --media-url <영상 URL> --at 2026-12-01T19:30` 으로 만듭니다.

## 7. 구조

```
review-reels/
├─ app.py              웹 화면 (Flask, 127.0.0.1:7860)
├─ make_reel.py        명령줄 버전
├─ run_folder.py       폴더 하나(사진+info.txt) → 릴스 (GitHub Actions 가 사용)
├─ make_shorts.py      긴 영상 → 쇼츠 여러 개
├─ static/index.html   업로드 · 대본 편집 · 결과 화면
├─ motion/             (선택) Remotion 엔딩 카드 프로젝트
└─ reels/
   ├─ media.py         사진 보정(EXIF·HEIC) · 피사체 중심 · 영상 구간 점수 · 크롭 추적 · 얼굴 추적
   ├─ script.py        Claude 대본(JSON 스키마) · 템플릿 · 직접 입력 파싱
   ├─ tts.py           edge-tts (단어 타이밍) → gTTS → 무음 / 외부 음성 정리
   ├─ audio.py         잡음 제거 → 긴 쉼 줄이기 → 음량 맞추기
   ├─ align.py         Whisper 받아쓰기 → 대본 단어 타이밍 (없으면 말소리 구간 비례)
   ├─ subtitles.py     단어 정렬 · 자막 덩어리 · ASS 스타일(9:16·16:9, 스프링 팝) · SRT · VTT
   ├─ render.py        ffmpeg 컷 렌더(화면 크기·초안) · xfade 전환 · 색감/LUT · 워터마크 · 오디오 믹스(더킹 · loudnorm)
   ├─ motion.py        엔딩 카드 (내장 스프링 애니메이션 / Remotion)
   ├─ shorts.py        하이라이트 후보 점수 · 점프컷 · 얼굴 따라 세로 자르기
   ├─ publish.py       publish.json → Metricool 예약 페이로드 · 업로드용 미리보기본
   ├─ folder.py        info.txt(한국어 "항목: 값") 읽기
   └─ pipeline.py      전체 흐름
../.claude/skills/review-reels/SKILL.md   Claude 용 작업 순서 (MCP 배치 · 확인 규칙)
../.github/workflows/review-reels.yml    reels-inbox/ 에 올리면 자동 렌더 → Releases
../.devcontainer/devcontainer.json       Codespaces 에서 웹 화면 자동 실행
../reels-inbox/                          올리는 곳 (README · _양식/info.txt · 샘플)
```
