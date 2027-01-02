# 릴스 자동 편집기 🎬

**사진·영상만 넣으면 알아서 편집하는 도구**입니다. 소재를 보고 듣고 편집 방식을 정한 뒤, 컷·자막·소리·카메라 움직임까지 맞춰
인스타그램 릴스(1080×1920)와 유튜브(1920×1080) 영상을 만듭니다.

| 넣는 것 | 만들어지는 것 | 이렇게 편집해요 |
|---|---|---|
| 상품·음식·굿즈 사진/영상 + 상품 정보나 대본 | **리뷰** | 대본을 쓰고 AI 음성으로 읽어요. 말하는 내용이 보이는 순간을 골라 붙이고, 화면은 말의 호흡에 맞춰 바뀌어요 |
| 말하는 영상 (+ 다른 사진·영상) | **컷편집** | 긴 쉼, "음…", 다시 말한 부분을 덜고, 튀는 이음매는 움직임을 이어 붙이거나 화면 크기를 바꿔 가려요. 다른 소재는 설명 화면으로 얹어요 |
| 여행·일상·공연·사진 모음 | **몽타주** | 음악이 있으면 박자와 마디에, 노래·공연이면 소절에, 아니면 현장음에 맞춰요 |
| 긴 영상 하나 | **쇼츠 여러 개** | 이야기가 온전히 시작하고 끝나는 대목을 골라요 |

어느 방식이든 똑같이 해 주는 일

- **화면**: 흔들림·흐림·어두움이 적은 구간을 고르고, 손떨림을 바로잡고, 얼굴과 제품이 잘리지 않게 틀을 잡아요. 느린 화면은 중간 그림을 만들어 부드럽게 이어요. 내 PC 에 [Wan 2.2](#6-내-그래픽카드로-도는-무료-ai) 를 설치하면 멈춘 사진도 입체로 움직여요.
- **자막**: 뜻이 끊기지 않는 곳에서 나누고, 읽는 단어를 노랗게 보여 주고, 얼굴·제품·인스타 버튼을 피해서 놓아요.
- **소리**: 말이 나오기 조금 전부터 배경음악을 줄이고, 인스타 권장 음량(-14 LUFS)에 맞춰요.
- **검수**: 다 만든 영상을 처음부터 끝까지 다시 보며 멈춘 화면·번쩍임·떨림·검은 화면·말 중간 컷·자막 속도·음량을 재고, `report.md` 에 컷마다 고른 이유와 함께 적어요.

---

## 0. 설치 없이 GitHub 에서 쓰기 ☁️

PC 에 Python·ffmpeg 를 설치하지 않고 **GitHub 클라우드에서** 바로 쓸 수 있어요. 두 가지 방법이 있습니다.

### A. 올리면 자동으로 만들기 (GitHub Actions) — 추천
[`reels-inbox/`](../reels-inbox) 에 폴더를 만들고 사진·영상을 올리면(상품 리뷰면 [`info.txt`](../reels-inbox/_양식/info.txt) 도 함께) 보통 2~10분 뒤 **Releases** 에 완성본이 올라와요.
자세한 방법은 [reels-inbox 안내](../reels-inbox/README.md)에 있어요.
- `Settings → Secrets and variables → Actions` 에 `ANTHROPIC_API_KEY` 를 넣으면 Claude 가 리뷰 대본을 써요.
- 공개 저장소의 Actions 는 무료, 비공개 저장소는 무료 플랜 기준 매달 일정 시간(분)이 제공돼요.

### B. 브라우저 안에서 웹 화면 쓰기 (GitHub Codespaces)
1. 저장소 첫 화면 **Code → Codespaces → Create codespace on (브랜치)** 를 눌러요.
2. 처음 한 번 3~5분 동안 ffmpeg·패키지가 자동 설치되고, **웹 화면이 새 탭으로 열려요.**
   (안 열리면 아래 **포트** 탭에서 7860 의 🌐 아이콘)
3. 사용법은 아래 "2. 실행" 의 웹 화면과 같아요. 결과는 화면에서 바로 내려받아요.
- Codespaces 는 개인 계정에 매달 무료 사용 시간이 있어요. 다 쓰면 멈추니까, 끝나면 **Codespaces 목록에서 Stop** 하세요.

> ⚠ **공개 저장소**에 올린 사진·영상과 Releases 의 완성본은 누구나 볼 수 있어요. 얼굴·집·위치가 나오거나 이름·아이 목소리가 들리면 저장소를 비공개로 바꾸거나 비공개 저장소에서 쓰세요.

## 1. 설치 (처음 한 번)

1. **Python 3.10 이상** — https://www.python.org/downloads/ (Windows 는 설치 시 *Add to PATH* 체크)
2. **ffmpeg**
   - Windows: `winget install Gyan.FFmpeg`
   - macOS: `brew install ffmpeg`
   - Ubuntu: `sudo apt install ffmpeg`

## 2. 실행

- **Windows**: `run_windows.bat` 더블클릭
- **macOS / Linux**: 터미널에서 `./run_mac_linux.sh`

처음 실행 때 필요한 패키지와 자막 폰트(Pretendard)를 자동으로 받습니다. 말하는 영상을 처음 편집할 때는 받아쓰기 모델(약 1.6GB)도 한 번 받아요.
브라우저에서 **http://127.0.0.1:7860** 이 열리면:

1. **올리기** – 사진·영상을 끌어다 놓기만 해도 돼요. 원하면 편집 방식, 길이, 음악, 제목을 정하고, 상품 리뷰면 상품 정보를 적어요.
2. **계획 확인** – 만들기 전에 고칠 수 있어요.
   - 리뷰: 장면마다 대사·강조 문구·보여 줄 사진/영상
   - 말하는 영상: 남길 문장 고르기, 오타 고치기, 순서 바꾸기, 뺀 말 되살리기 (글자를 고치면 자막이, 낱말을 지우면 영상이 바뀌어요)
   - 몽타주: 컷 순서·시작·길이, 쓰지 않은 소재 넣기
   - 쇼츠: 만들 대목과 제목
3. **영상 완성** – 미리보기 후 MP4 받기, 게시글 문구 복사, **고쳐서 다시 만들기**

> 모두 내 컴퓨터에서 돌아가요. 리뷰 대본을 Claude 에게 맡길 때만 사진과 영상 장면이 Claude API 로 전송되고, 말하는 영상·몽타주·쇼츠의 소재는 어디에도 보내지 않아요.
> 작업 파일은 `workspace/` 폴더에 쌓입니다. 용량이 커지면 지워도 됩니다.

## 3. Claude 자동 대본 켜기 (선택, 리뷰만)

Claude 에 로그인돼 있거나 API 키가 있으면, Claude 가 사진과 **시각이 적힌 영상 장면**을 직접 보고 처음부터 끝까지 이어지는 대본을 쓰고, 대사마다 보여 줄 순간까지 골라요. 사용한 만큼 요금이 나옵니다.

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

로그인도 키도 없거나 호출이 실패하면 자동으로 **템플릿 대본**으로 넘어가므로 없어도 쓸 수 있습니다.

## 4. 명령줄로 쓰기

### 소재만 넣기 (`auto_edit.py`)

```bash
python auto_edit.py 제주도_여행/                          # 폴더를 보고 방식을 정해 바로 만들기
python auto_edit.py 여행1.mp4 여행2.mp4 사진.jpg --bgm 음악.mp3 --length 30 -o 결과
python auto_edit.py 브이로그.mp4 --words "김하나, 진주상회"   # 영상에서 말하는 이름을 알려 주면 자막에 그대로

python auto_edit.py 브이로그.mp4 --plan-only -o 결과         # 편집 계획표(edit.json)와 구도 미리보기(plan_1.jpg …)만 만들기
python auto_edit.py 브이로그.mp4 --edit 결과/edit.json -o 결과  # 고친 계획대로 만들기
```

| 옵션 | 값 |
|---|---|
| `--mode` | `auto`(기본) · `review` · `talk` 말하는 영상 · `montage` · `shorts` |
| `--length 30` | 목표 길이(초). 말하는 영상은 중요한 말만 남기고, 몽타주는 그 길이로 만들어요 |
| `--title` | 화면 위 제목 (안 주면 알아서, `-` 는 제목 없음) |
| `--pace` | 말 사이 쉼: `calm` 여유 · `natural` · `fast` · `none` 그대로 |
| `--words "이름, 상품명"` | 받아쓰기와 자막을 이 표기로 맞춤 |
| `--keep-fillers` | "음…" 과 다시 말한 부분도 남기기 |
| `--style` | 몽타주: `beat` 음악 박자 · `live` 노래/공연 소리 · `natural` 현장음 |
| `--mute` | 몽타주에서 현장 소리 끄기 (이름·아이 목소리가 들릴 때) |
| `--voice` `--rate` `--voice-dir` | 몽타주에 얹는 내레이션(아래 `tell`)의 목소리 · 빠르기 · 직접 녹음한 파일 폴더. 값은 아래 리뷰와 같아요 |
| `--turn 90` | 옆으로 누운 영상·사진 세우기 (`1:90,3:270` 처럼 파일마다도 가능) |
| `--prints off` | 앨범을 찍은 사진과 네컷 사진을 손대지 않고 그대로 쓰기 (기본은 알아서 펴고 나눔) |
| `--count 5` | 쇼츠 개수 |
| `--draft` | 절반 크기로 빠르게 미리보기 |

`--bgm` `--aspect` `--look` `--lut` `--watermark` `--outro` `--subs` `--frame` 은 아래 리뷰와 같아요.

**편집 계획표 `edit.json`** — 말하는 영상은 문장마다 `keep`(남길지), `text`(자막), 순서를, 몽타주는 `shots` 의 소재·시작·길이·순서를, 쇼츠는 `picks` 의 시작·끝·제목을 고치면 돼요.
함께 나오는 **구도 미리보기** `plan_1.jpg …` 에는 컷마다 처음·가운데·끝 화면이 실제로 잘리는 모양 그대로 있어요. 노란 띠(자막 자리)나 하늘색 띠(제목 자리)에 얼굴이 걸리면 그 컷의 `zoom`·`focus`·`frame` 을 고치세요.

몽타주의 컷에는 이런 것도 더 적을 수 있어요.

```json
{"clip": "03.jpg", "length": 2.4, "text": "1988. 5. 5", "zoom": 1.2, "focus": [0.5, 0.4], "move": "in", "transition": "dissolve"}
{"clip": "05.jpg", "length": 2.4, "title": "그리고, 지금", "frame": "fit:0.8"}
{"clip": "07.mp4", "from": 11.0, "length": 2.4, "sound": 1, "say": [["하나", 0.1, 0.9], ["둘!", 1.5, 2.3]]}
{"clip": "09.mp4", "from": 12.5, "length": 2.4, "speed": 0, "big": "이 정도면 성공!"}
```

`text` 사진 아래 작은 글(날짜·장소) · `title` 이 컷부터 위쪽에 뜨는 장 제목 · `zoom` 배율 · `focus` 가운데로 볼 점(가로, 세로 0~1) ·
`frame` `fill`(꽉 채움)/`fit`(전체)/`fit:0.8`(80%만) · `move` in·out·left·right·up·down·hold 와 `amount`(움직임 크기)

`sound` `1` 이 컷의 웃음·말을 음악 위로 또렷하게(그동안 음악이 물러나요)/`0` 끔(이름이 들릴 때)/`0.5` 절반 ·
`say` 이 컷에서 들리는 말을 자막으로(말, 컷이 시작되고 몇 초부터, 몇 초까지. 박자에 맞추더라도 이 말이 끝나기 전에는 자르지 않아요) · `big` 가운데에 크게 튀어나오는 글(3·2·1) ·
`speed` `0.5` 느리게/`0` 그 순간에서 멈춘 화면

**이야기 얹기 (내레이션)** — 컷에 `tell` 로 문장을 적으면 그 컷부터 읽어요. 여러 영상을 하나의 이야기로 엮을 때 좋아요.

```json
{"clip": "01.mp4", "from": 2.0, "speed": 0.5, "tell": "저는 이 가게의 단골 고양이입니다.", "speak": "저는, 이 가게의 단골 고양이입니다.", "frame": "fit:0.6", "focus": [[0, 0.7, 0.8], [2, 0.4, 0.9]]}
{"clip": "02.mp4", "from": 12.0, "length": 3.0, "sound": 1, "say": [["어서 오세요!", 0.5, 1.6]]}
{"clip": "03.mp4", "from": 4.0, "tell": "오늘도 무사히 문을 열었습니다.", "stamp": "출근"}
```

- 모든 문장을 한 호흡으로 읽어 억양이 이어지고, 컷 길이는 말에 맞춰 정해져요 (`length` 를 적으면 그보다 짧아지지 않아요).
- 문장 하나는 다음 `tell` 이 있는 컷 앞까지의 컷들 위에 얹혀요. `sound` 를 0.5보다 크게 켠 컷 앞에서는 말을 끝내고 현장 소리를 들려줘요.
- `speak` 는 읽는 소리가 자막과 다를 때(쉼표로 쉬어 읽기, 숫자·영어) 적어요. 현장에서 들리는 말(`say`)은 하늘색 자막으로 구분돼요.
- `stamp` 는 말이 끝나는 순간 '쿵' 하고 찍히는 빨간 도장이에요.
- `focus` 에 `[[초, 가로, 세로], …]` 를 적으면 움직이는 것을 따라가요. 세로 영상에 `fit:0.6` 을 적으면 위아래를 흐리게 둔 낮은 창이 되어, 화면 아래쪽에 있던 것도 자막 위로 올라와요.
- 이 영상에 맞춰 쓴 음악이면 맨 위에 `"music_from": 0` 을 적으세요. 컷을 박자로 옮기지 않고 음악도 그 초부터 그대로 써요.

**옛날 앨범·네컷 사진** — 앨범을 폰으로 찍은 사진은 여백을 잘라 반듯하게 펴고, 누워 있으면 세워서 맨 앞에 놓아요.
네컷 사진은 칸마다 나눠서 같은 자리에서 표정만 바뀌게 빠르게 넘겨요 (`05.jpg` → `05-1.jpg`, `05-2.jpg` …). 색은 바꾸지 않아요.

### 리뷰 (`make_reel.py`)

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
| `--transition` | `mix` 알아서 · `fade` · `slide` · `none` |
| `--subs` | `highlight` 단어 강조 · `plain` · `off` |
| `--original-audio 0.3` | 원본 영상 소리를 30% 크기로 섞기 (ASMR·지글지글 소리에 좋음) |
| `--sponsored` | 협찬·광고 표기 (#광고, 게시글 첫 줄 [광고]) |
| `--info-json info.json` | 리뷰 정보를 JSON 파일로 (구글 시트 한 줄을 옮길 때) |
| `--voice-dir 폴더` | 장면별 음성 파일(01.mp3, 02.wav …)을 AI 음성 대신 사용 — 내 녹음, ElevenLabs 같은 다른 AI 음성 등. 앞뒤 무음 자동 제거 |
| `--script-only` / `--from-json` | 대본만 만들고 `script.json` 을 고친 뒤 그걸로 렌더 |
| `--fit 30` | 30초에 맞추기: 쉼을 줄이고, 목소리를 조금 빠르게(최대 1.35배), 화면은 그만큼 배속 |
| `--aspect both` | 같은 대본으로 릴스(9:16) + 유튜브(16:9, `reel_16x9.mp4`)를 함께. 유튜브 설명(`caption_youtube.txt`)도 생김 |
| `--draft` | 절반 크기(540p)로 빠르게 미리보기. 확인 후 빼고 다시 렌더 |
| `--outro` / `--outro remotion` | 모션 그래픽 엔딩 카드 (상품명 → 별점이 하나씩 튕기며 → 가격·한줄평 → '저장하고 팔로우') |
| `--look warm` / `--lut 파일.cube` | 시리즈 색감 통일 (`natural` `warm` `cool` `vivid` `film` `mono`, 또는 LUT) |
| `--watermark "@아이디"` | 모든 화면에 워터마크 (PNG 파일도 가능) |
| `--jcut 0.2` | J컷: 다음 장면 목소리가 화면 전환보다 0.2초 먼저 |
| `--cover-at 0` | 표지 시점(초). 기본 0 = 첫 프레임 (제목이 0초부터 보여 그대로 표지) |
| `--stabilize off` / `--match off` | 손떨림 보정 끄기 / 어둡거나 밝은 컷 밝기 맞추기 끄기 |
| `--wan off` | 사진 컷을 Wan 2.2 로 입체로 움직이지 않고 확대·이동만 (6절) |
| `--voice-clean auto` | 외부 음성: 잡음 제거(잡음 있을 때) → 0.3초 넘는 쉼 줄이기 → 장면끼리 음량 맞추기 |
| `--align auto` | 외부 음성 자막 타이밍: Whisper → (안 되면) 말소리 구간 비례 |

**대본 직접 쓰기** (`--script 대본.txt` 또는 웹에서 "직접 쓰기")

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
- `script.json` 에서는 장면마다 `"hints": [{"media": 0, "near": 4.2}]` 로 "4.2초쯤 보이는 순간", `{"media": 0, "at": 4.2}` 로 "정확히 4.2초부터" 를 정할 수 있어요.

### 긴 영상 → 쇼츠 여러 개 (`make_shorts.py`)

```bash
python make_shorts.py 라이브.mp4 -o 쇼츠 --list-only                     # 후보(candidates.json)만
python make_shorts.py 라이브.mp4 -o 쇼츠 --count 5 --copy-cuts --words "김하나"
python make_shorts.py 라이브.mp4 -o 쇼츠 --pick picks.json --aspect both  # [{"start":..,"end":..,"title":"훅"}]
```

- 말하는 영상은 문장, 노래·공연은 소절, 말 없는 영상은 장면 단위로 15~45초 대목을 고릅니다.
- 화면에 자막이 이미 박혀 있으면 겹쳐 넣지 않고, 글자가 잘리지 않게 틀을 잡습니다. 끼어 있는 짧은 검은 화면은 앞뒤 장면으로 메웁니다.
- `--copy-cuts` = 원본 화질 그대로(-c copy) 컷도 `raw/` 에 저장. 쇼츠마다 업로드 정보(`short_01.json`)가 따로 나옵니다.
- 본인이 찍었거나 쓸 권리가 있는 영상에만 쓰세요.

### 결과물

`reel.mp4`(H.264 crf 18 · slow, 초당 10Mb 까지) · `cover.jpg` · `reel.srt` / `.vtt` · `caption.txt` · `publish.json`(업로드 정보) ·
`contact.jpg`(한눈에 보기) · `report.md`(편집 리포트와 검수) · `edit.json` 또는 `script.json`(고쳐서 다시 만들기)

### 받아쓰기 모델 · Remotion

- **Whisper**: 말하는 영상은 `turbo`(약 1.6GB), 대본이 있는 음성 맞추기는 `small`(약 460MB)을 처음 한 번 Hugging Face 에서 받습니다. 환경변수 `REELS_WHISPER_MODEL` 로 바꿀 수 있어요. 쓸 수 없으면 쉼을 기준으로만 편집합니다 (자막 없음).
- **Remotion 엔딩 카드** (선택): Node.js 설치 후 `cd motion && npm install` → `--outro remotion`. `npm run studio` 로 카드 디자인을 브라우저에서 고칠 수 있어요. (Remotion 은 개인·3인 이하 회사 무료, 그보다 큰 회사는 회사 라이선스 필요)

## 5. 팁 · 주의

- **배경음악은 저작권 문제 없는 음원만** 쓰세요. 인스타 앱에서 음악을 따로 얹으려면 배경음악 없이 만드는 게 좋습니다.
- **다른 사람 얼굴이 함께 나오면** 가리고 쓰세요. `python -m reels.privacy 원본.mp4 가림.mp4 --every-frame-fill --scale 1.6 --keep 0.4,0.6@2` 는 2초에 화면의 가로 40%, 세로 60% 자리에 있는 얼굴만 남기고 모두 모자이크해요. 다 만든 뒤 꼭 눈으로 확인하세요.
- 몽타주는 **현장 소리를 살립니다.** 이름이나 아이 목소리가 들려 곤란하면 끄고 만드세요 (`--mute`, 웹은 "현장 소리 살리기" 해제). 음악 박자에 맞춘 몽타주는 음악만 들리고, `edit.json` 에서 `sound` 를 켠 컷만 살아나요. 리뷰는 원본 소리를 기본으로 끕니다.
- 협찬·광고를 받은 리뷰는 표시광고법에 따라 **#광고 / #협찬** 을 꼭 표기하세요 (`협찬·광고 리뷰예요` 체크).
- AI 음성은 인터넷이 필요합니다. 연결이 안 되면 gTTS(`pip install gTTS`) → 무음(자막만) 순서로 자동 대체되고 화면에 경고가 뜹니다.
- 자막 폰트를 바꾸려면 `fonts/Pretendard-ExtraBold.otf` 를 다른 폰트로 바꾸고 `reels/fonts.py` 의 이름을 수정하세요.
- 15~30초 분량이 끝까지 보는 비율이 높습니다. 계획 화면에 예상 길이가 표시됩니다.

## 6. 내 그래픽카드로 도는 무료 AI

### Wan 2.2 — 메인 AI 영상 도구
[Wan 2.2](https://github.com/Wan-Video/Wan2.2)(Apache-2.0)를 설치하면 릴스의 **사진 컷이 알아서 입체로 움직여요.** 가까운 것과 먼 것이 다르게 움직여서, 사진 한 장이 카메라로 다가가며 찍은 영상처럼 보입니다.
크레딧이 없고, 사진이 PC 밖으로 나가지 않고, 협찬·광고 영상에도 쓸 수 있는 허가입니다.

**설치 (Windows, 한 번)**: `install_wan.bat` 더블클릭 → 그래픽카드와 빈 공간을 확인한 뒤 받을 것을 보여 주고, 동의하면 설치하고 시험 영상까지 만들어 봅니다. 끊겨도 다시 실행하면 이어서 받아요.

| 필요한 것 | |
|---|---|
| 그래픽카드 | NVIDIA RTX 20 시리즈 이상, 그래픽 메모리 8GB 이상 (드라이버 580 이상) |
| 메모리(RAM) | 16GB 이상, 32GB 권장 |
| 빈 공간 | 약 25GB (SSD 권장). `C:\review-reels-wan` 에 설치하고, 모자라면 다른 드라이브를 찾아요 (`--dir D:\wan` 으로 정할 수 있음) |

- **설치만 해 두면 됩니다.** 웹 화면과 명령줄 모두 사진 컷에 자동으로 쓰고, 다 쓰면 그래픽카드를 비워 줘요. 끄려면 `--wan off`, 웹은 "사진을 입체로 움직이기" 해제, info.txt 는 `사진움직임: 아니오`.
- **상품의 글자·색·모양은 바뀌지 않아요.** AI 영상을 그대로 쓰면 상품에 없던 물건이나 글자가 생기는 것을 시험에서 확인해서, 움직임만 가져오고 화면의 화소는 언제나 원본 사진을 씁니다. 결과가 어색하면 스스로 버리고 확대·이동으로 만들어요.
- 사람 얼굴이 있는 사진은 AI 로 움직이지 않고 확대·이동만 해요.
- 처음 한 번은 사진마다 시간이 걸려요. RTX 3060 이면 한 장에 1분 안팎으로 어림합니다 ([공개된 측정값](https://insiderllm.com/guides/local-ai-video-rtx-3060-vs-3090/)으로 계산한 값이고, 직접 재 본 것은 아니에요). 만든 움직임은 결과 폴더의 `wan/` 에 남아서 고쳐서 다시 만들 때는 기다리지 않아요. 빠른 미리보기(`--draft`)는 새로 만들지 않아요.
- 되는 PC 인지만 보기 `install_wan.bat --check` · 큰 모델(14B, 그래픽 메모리 24GB)까지 받기 `--big` · 지우기 `--remove`

하나씩 만들 수도 있어요.

```bash
python -m reels.wan move 사진.jpg --camera in --seconds 3 -o 움직임.mp4     # 원본 화소 그대로, 카메라만 (in · out · left · right · up · down)
python -m reels.wan move 풍경.jpg --live --text "gentle waves, drifting clouds" -o 살아있는풍경.mp4   # 물결·구름까지 움직임
python -m reels.wan scene "steam rising from a mug, morning light" -o 분위기.mp4                       # 글로 만드는 분위기 영상
```

`--live` 와 `scene` 은 화면을 AI 가 새로 그립니다 (`--live` 에 `--text` 가 없으면 카메라만 움직여요). **리뷰하는 상품이나 사람이 나오는 화면에는 쓰지 마세요.** 만든 파일에는 AI 표시가 남아 업로드 정보에 자동으로 들어갑니다.

### freefield — 배경음악·효과음·사진 선명하게·누끼 (선택)
[freefield](https://github.com/neuregex/freefield)(MIT)를 설치하면 배경음악 만들기, 사진 선명하게 키우기, 누끼를 **내 PC 에서 무료로** 할 수 있어요. 소재가 밖으로 나가지 않고 크레딧도 없습니다.

**설치 (Windows, 한 번)**: `install_freefield.bat` 더블클릭 → 그래픽카드와 디스크를 확인한 뒤 받을 것과 크기를 보여 주고, 동의하면 설치합니다.

| 필요한 것 | |
|---|---|
| 그래픽카드 | NVIDIA RTX 20 시리즈 이상, 그래픽 메모리 8GB 이상 (드라이버 580 이상) |
| 메모리(RAM) | 사진 기능만은 16GB, 배경음악·효과음은 32GB 이상 |
| 빈 공간 | 사진만 약 26GB, 음악까지 약 55GB (SSD 권장) |
| 프로그램 | Docker Desktop (없으면 설치를 도와줍니다) |

freefield 를 켜 둔 상태에서:

```bash
python -m reels.freefield status                                 # 켜져 있는지, 쓸 수 있는 기능
python -m reels.freefield music "warm acoustic, cozy kitchen" --seconds 32 -o bgm.wav   # 배경음악 (영어 설명이 정확해요)
python -m reels.freefield sound "butter sizzling in a pan" --seconds 6 -o sfx.wav       # 효과음
python -m reels.freefield upscale 사진.jpg -o 선명.png              # 2배 크게 (--scale 4 는 4배)
python -m reels.freefield cutout 제품.jpg -o 누끼.png               # 배경 지우기
```

- 선명하게 키우면 **원본에 없던 질감이나 글자가 생길 수 있어요.** 작거나 흐린 사진일수록 심합니다. 원본과 나란히 보고, 제품이 달라 보이면 원본을 쓰세요.
- 배경음악을 넣은 영상은 올릴 때 **AI 로 만든 음악이라고 표시**하세요 (음악 모델의 [사용 조건](https://huggingface.co/MiniMaxAI/MiniMax-Music3/blob/main/LICENSE)). 효과음 모델은 연 매출 100만 달러가 넘는 회사면 따로 허가가 필요해요.
- 그래픽카드가 없으면 RunPod·Vast.ai 에서 시간제로 빌려 켠 뒤 받은 주소를 `FREEFIELD_URL` 에 넣으면 똑같이 쓸 수 있어요. 빌리는 요금이 따로 나오고, **사진이 그 서버로 전송되니** 가족 사진에는 쓰지 마세요.
- 음악은 MiniMax-Music3, 효과음은 Stable Audio 3, 사진은 SeedVR2 와 BiRefNet 모델로 만들어요.

> **MiniMax H3 는 넣지 않았어요.** 이 모델의 [사용 허가](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE)는 한국·미국·영국·EU 를 제외하고, 만든 영상을 쓰는 것도 막습니다 (2026-12-25 확인). 그래서 이 모델로 도는 Openjutsu, Imagination Studio 의 영상 기능, freefield 의 H3 앱도 쓰지 않고, 영상은 Wan 2.2 로 만듭니다.

## 7. Claude + 연결된 MCP 로 더 하기

Claude Code 에서 이 저장소를 열면 `.claude/skills/review-reels` 스킬이 자동으로 쓰입니다.
"드라이브에 있는 돈까스 사진으로 릴스 만들고 금요일 저녁에 인스타 예약해 줘"처럼 말하면, 단계마다 알맞은 MCP 를 씁니다.

| 하고 싶은 일 | 쓰는 MCP | 비고 |
|---|---|---|
| 대본을 사진 보고 쓰기 | Claude 자체 | API 키 없이도 됨 |
| **내 목소리** · 다른 AI 음성 | 녹음하거나 만든 파일을 장면별로 넣기 (`--voice-dir`) | 잡음 제거·음량 맞추기는 자동, 심한 잡음은 Adobe 음성 보정 |
| 어두운 음식 사진 보정 · 제품 흰 배경 누끼 | Adobe 자동 톤 · 배경 제거 | |
| 멈춘 사진을 움직이는 영상으로 · 분위기 컷 | Wan 2.2 (6절) | 내 그래픽카드로 무료 |
| 저작권 걱정 없는 배경음악 | freefield (6절) | 내 그래픽카드로 무료 |
| 인스타 유행 음원 고르기 | Spotify 검색 → Metricool 예약 시 인스타 음원 연결 | 인스타 비즈니스 계정만 |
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

## 8. 구조

모든 편집 방식이 **타임라인 하나**(`timeline.py`)를 만들고, 합성·소리·검수는 그 타임라인만 읽습니다.

```
방식 정하기(studio) → 보기(vision)·듣기(speech) → 대본(script)·내레이션(narration)
  → 편집 두뇌(plan_review · plan_talk · plan_montage · shorts) → 마무리(finish: 카메라 · 자막 · 합성 · 소리) → 검수(qc) → 전달
```

```
review-reels/
├─ app.py              웹 화면 (Flask, 127.0.0.1:7860)
├─ auto_edit.py        소재만 넣으면 알아서 편집
├─ make_reel.py        리뷰 (대본 + AI 음성)
├─ make_shorts.py      긴 영상 → 쇼츠 여러 개
├─ run_folder.py       폴더 하나 → 영상 (GitHub Actions 가 사용)
├─ install_wan.bat     메인 AI 영상 도구 Wan 2.2 설치 (reels/wan_setup.py)
├─ install_freefield.bat · .ps1   (선택) 배경음악·선명하게·누끼용 freefield 설치
├─ static/index.html   올리기 · 계획 확인 · 결과 화면
├─ motion/             (선택) Remotion 엔딩 카드 프로젝트
├─ tests/              시험 (python -m unittest discover -s tests)
├─ scripts/ · plan.example.json · projects/   컷 목록(plan.json)을 직접 적어 만드는 예전 도구. 지금 엔진은 쓰지 않음
└─ reels/
   ├─ studio.py        전체 흐름: 방식 정하기 → 계획 → 만들기 → 고치기
   ├─ timeline.py      편집 결정 목록 (컷·자막·소리·제목)
   ├─ media.py         소재 준비 (EXIF·HEIC·HDR·회전) · 분석 저장
   ├─ vision.py        화면 보기: 초점·흔들림·얼굴·중요한 곳·장면 전환·박힌 자막
   ├─ prints.py        종이 사진: 앨범을 찍은 사진 펴기·세우기, 네컷 사진 나누기
   ├─ speech.py        말 듣기: 받아쓰기 · 문장 · 군말과 다시 말한 부분 · 이름 표기
   ├─ music.py         음악 듣기: 박자·마디·소절
   ├─ story.py         말의 내용: 눈길 끄는 시작 · 온전한 끝 · 제목 · 해시태그
   ├─ script.py        리뷰 대본: Claude · 템플릿 · 직접 입력
   ├─ narration.py     내레이션: 여러 문장을 한 호흡으로 읽기 · 쉼 · 길이 맞추기
   ├─ tts.py · audio.py · align.py   음성 합성 · 잡음/음량 정리 · 단어 타이밍
   ├─ plan_review.py   리뷰의 컷 (말에 맞는 순간 고르기)
   ├─ plan_talk.py     말하는 영상의 컷편집 (이음매 · 설명 화면)
   ├─ plan_montage.py  몽타주의 컷 (박자 · 소절 · 현장음 · 내레이션)
   ├─ shorts.py        쇼츠 후보 점수 · 만들기
   ├─ edit.py          편집 계획표(edit.json) 쓰고 읽기
   ├─ camera.py        손떨림 보정 · 부드러운 카메라 · 틀 잡기
   ├─ preview.py       구도 미리보기 (렌더하기 전에 컷마다 처음·가운데·끝)
   ├─ compositor.py    합성: 컷 · 전환 · 느린 화면 · 색 맞춤
   ├─ phrase.py · subtitles.py   자막을 뜻 단위로 끊기 · 자리 · 모양 · SRT/VTT
   ├─ mix.py           소리 섞기 (선행 더킹 · 음량)
   ├─ finish.py        타임라인 → 완성본 (화면비마다)
   ├─ qc.py            완성본 검수 · 편집 리포트 · 한눈에 보기
   ├─ motion.py        엔딩 카드 (내장 스프링 애니메이션 / Remotion)
   ├─ privacy.py       얼굴 모자이크·블러 (남길 얼굴 고르기)
   ├─ wan.py           Wan 2.2 켜고 끄기 · 사진→영상 · 글→영상 (ComfyUI)
   ├─ wan_setup.py     Wan 2.2 설치 (PC 확인 · 이어받기 · 지문 확인 · 시험)
   ├─ depth_move.py    Wan 영상에서 움직임만 배워 원본 사진에 입히기
   ├─ animate.py       사진 컷에 그 움직임 붙이기 (마무리 단계에서)
   ├─ freefield.py     freefield 불러 쓰기 (배경음악·효과음·선명하게·누끼)
   ├─ publish.py       publish.json → Metricool 예약 값 · 업로드용 미리보기본
   ├─ folder.py        info.txt(한국어 "항목: 값") 읽기
   └─ pipeline.py      리뷰의 전체 흐름 · 결과 파일
../.claude/skills/review-reels/SKILL.md   Claude 용 작업 순서 (MCP 배치 · 확인 규칙)
../.github/workflows/review-reels.yml    reels-inbox/ 에 올리면 자동 렌더 → Releases
../.devcontainer/devcontainer.json       Codespaces 에서 웹 화면 자동 실행
../reels-inbox/                          올리는 곳 (README · _양식/info.txt · 샘플)
```
