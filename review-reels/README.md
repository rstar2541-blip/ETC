# 리뷰 릴스 자동 제작

직접 찍은 사진·영상으로 인스타그램 릴스(9:16, 15~45초) 리뷰 영상을 만드는 Claude Code 작업 흐름입니다.
AI 생성(Higgsfield)은 보조로만 쓰고, 크레딧을 쓰기 전에 반드시 승인을 받습니다.

## 쓰는 법
1. Claude Code에서 `/review-reels`를 입력하거나 "리뷰 릴스 만들어줘"라고 말합니다.
2. 협찬 여부, 리뷰 대상(제품/맛집/장소), 톤에 답합니다.
3. 사진·영상을 올립니다 (Claude가 업로드 방법을 안내합니다).
4. Claude가 순서대로 보여 줍니다: 파일 목록 → 구성안 → AI 생성 계획과 크레딧 견적.
5. 승인한 컷만 생성하고, 초안 영상(`out/draft.mp4`)과 타임라인·자막·캡션을 받습니다.

## 구성
| 파일 | 하는 일 |
|---|---|
| `../.claude/skills/review-reels/SKILL.md` | 디렉터 지침 (작업 순서, 원칙, 모델·비용 규칙) |
| `scripts/inventory.py` | 업로드 파일 목록, 썸네일, 위치정보(GPS) 확인, 사진 회전 보정 |
| `scripts/render.py` | `plan.json` → 9:16 초안 영상 + `subtitles.srt` + `timeline.md` (ffmpeg, 크레딧 0) |
| `plan.example.json` | 컷 리스트 예시 (맛집 23초) |
| `fonts/` | (선택) 자막 글꼴 `.ttf/.otf`를 넣으면 그 글꼴을 씁니다. 없으면 시스템 한글 글꼴 |
| `projects/<이름>/` | 프로젝트별 `input/`, `work/`, `out/`, `plan.json` — **git에 올라가지 않음** |

## 직접 실행
```bash
python3 review-reels/scripts/inventory.py review-reels/projects/<이름>
python3 review-reels/scripts/render.py review-reels/projects/<이름>/plan.json            # 초안 영상
python3 review-reels/scripts/render.py review-reels/projects/<이름>/plan.json --no-burn  # 자막 없이
python3 review-reels/scripts/render.py review-reels/projects/<이름>/plan.json --plan-only # 자막·타임라인만
```
필요한 것: `ffmpeg`, Python `Pillow`, (아이폰 HEIC 사진) `pip install pillow-heif`

### 윈도우에서 준비하기
```powershell
winget install Git.Git
winget install Python.Python.3.12
winget install Gyan.FFmpeg
```
설치 후 **터미널(또는 Claude 앱)을 새로 열어야** PATH가 반영됩니다. 그다음:
```powershell
python -m pip install pillow pillow-heif
python --version; ffmpeg -version
```
- 윈도우에서는 `python3` 대신 `python`(또는 `py`)으로 실행합니다. `python3`는 Microsoft Store 안내만 띄울 수 있습니다.
- `python`이 안 잡히면 `py -3.12 -m pip install pillow pillow-heif`처럼 `py`로 실행하거나, Python 설치 프로그램에서 "Add python.exe to PATH"를 켜고 다시 설치합니다.
- 자막 글꼴은 `fonts/`가 비어 있으면 맑은 고딕(`C:\Windows\Fonts\malgun.ttf`)을 씁니다.

## plan.json 컷 항목
| 키 | 뜻 |
|---|---|
| `source` | `input/` 안의 원본 파일 |
| `duration` | 컷 길이(초) |
| `start` | 영상 컷의 시작 지점(초) |
| `motion` | 사진 컷 움직임: `zoom_in` `zoom_out` `pan_left` `pan_right` `pan_up` `pan_down` `none` |
| `fit` | `auto`(세로는 채우고, 가로는 흐린 배경) · `cover` · `contain` |
| `subtitle` / `subtitle_style` | 자막(줄바꿈 `\n`) / `Default` · `Hook` · `Info` |
| `narration` / `narration_audio` | 내레이션 문구 / 녹음·생성 음성 파일 |
| `blur_boxes` | 가릴 영역 `[[x, y, w, h]]` (원본 대비 0~1 비율) |
| `audio_volume` | 영상 원본 소리 크기 (0이면 끔) |
| `ai` | AI 생성 계획 (`model`, `prompt`, `credits`, `status`, `output`). `output`이 없으면 원본 사진 줌으로 대체 |

## 주의
- 이 저장소는 **공개 저장소**입니다. 사진·영상·`plan.json`은 `projects/` 안에 두고 커밋하지 마세요 (`.gitignore` 처리됨).
- 리뷰 대상의 모양·색·양·상태를 AI로 바꾸지 않습니다 (허위 리뷰 방지).
