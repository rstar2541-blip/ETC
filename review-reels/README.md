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
| **결과물** | `reel.mp4`, 자막 `reel.srt`, 표지 `cover.jpg`, 게시글 `caption.txt`, 대본 `script.json` |

자막·제목은 릴스 화면 UI(아래 캡션, 오른쪽 버튼)에 가리지 않는 안전 영역에 배치됩니다.

---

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
| `--script-only` / `--from-json` | 대본만 만들고 `script.json` 을 고친 뒤 그걸로 렌더 |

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

## 6. 구조

```
review-reels/
├─ app.py              웹 화면 (Flask, 127.0.0.1:7860)
├─ make_reel.py        명령줄 버전
├─ static/index.html   업로드 · 대본 편집 · 결과 화면
└─ reels/
   ├─ media.py         사진 보정(EXIF·HEIC) · 피사체 중심 · 영상 구간 점수 · 크롭 추적
   ├─ script.py        Claude 대본(JSON 스키마) · 템플릿 · 직접 입력 파싱
   ├─ tts.py           edge-tts (단어 타이밍) → gTTS → 무음
   ├─ subtitles.py     단어 정렬 · 자막 덩어리 · ASS 스타일 · SRT
   ├─ render.py        ffmpeg 컷 렌더 · xfade 전환 · 오디오 믹스(더킹 · loudnorm)
   └─ pipeline.py      전체 흐름
```
