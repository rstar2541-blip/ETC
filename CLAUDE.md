# ETC 저장소 — Claude 작업 메모

## 소통
- 설명·보고는 **한국어**로 한다.
- 음성(TTS·ElevenLabs·직접 녹음 등)은 **여자 목소리만** 쓴다. 기본은 edge-tts `female`(선희), 더 자연스러운 음성이 필요하면 여성 프리셋 중에서 고른다.

## 내 릴스 스타일 (review-reels 기본값)
`/review-reels` 로 만들 때 아래 값을 기본 옵션으로 쓴다. 편집 방식(리뷰·말하는 영상·몽타주·쇼츠)이 달라도 같다. 사용자가 새로 정하면 이 표를 고친다 (시리즈마다 같은 템플릿 유지).

| 항목 | 값 | 옵션 |
|---|---|---|
| 편집 방식 | 소재를 보고 알아서 (상품 정보·대본이 있으면 리뷰) | `--mode auto` |
| 목소리 | 여성 (선희) | `--voice female` |
| 자막 | 읽는 단어 노란색 강조, 한 화면 최대 4단어·12자 | `--subs highlight` |
| 화면비 | 세로 9:16 (유튜브도 올릴 때만 `both`) | `--aspect` |
| 표지 | 0초 프레임 (제목이 바로 보임) | `--cover-at 0` |
| 색감 | 원본 | `--look none` |
| 워터마크 | 없음 | `--watermark` |
| 엔딩 카드 | 없음 (원하면 `--outro`) | `--outro` |
| 사진 움직임 | Wan 2.2 (설치된 PC 에서 알아서, 원본 화소 그대로) | `--wan auto` |
| 품질 | 본편 crf 18 slow, 확인용은 `--draft` | `--draft` |

## 기록 (결정·변경)
- 2026-12: 「클로드 영상 편집 맵」 항목 반영 — 0초 표지, crf 18 slow, VTT, 9:16+16:9 동시 출력, 초안(540p) 렌더,
  색감/LUT, 워터마크, J컷, 스프링 팝 자막, 모션 그래픽 엔딩 카드(내장·Remotion), 외부 음성 정리(잡음→쉼→음량),
  Whisper/말소리 구간 자막 정렬, 긴 영상 → 쇼츠(`make_shorts.py`).
- 2026-12: 엔진 재설계 — 결과물을 손보는 대신 도구를 고친다. 소재만 넣으면 편집하는 `auto_edit.py`(리뷰·말하는 영상·몽타주·쇼츠),
  모든 방식이 타임라인 하나를 쓰고 완성본을 스스로 검수한다. 결과가 아쉬우면 `edit.json`·`script.json` 을 고쳐 다시 만든다.

- 2026-12: 힉스필드 사용을 끝내고 freefield(내 그래픽카드로 도는 무료 AI: 배경음악·효과음·사진 선명하게·누끼·사진 움직임)로 바꿈.
  MiniMax H3 와 그 모델로 도는 Openjutsu·Imagination Studio 영상 기능은 한국에서 사용 허가가 없어 설치하지 않음 (SKILL.md L).

- 2026-12: **메인 AI 영상 도구를 Wan 2.2 로** 정함 (`install_wan.bat`, 내 그래픽카드, Apache-2.0). 릴스의 사진 컷에 자동으로 쓴다.
  움직임만 Wan 에서 가져오고 화소는 원본 사진 그대로 쓴다 (AI 영상을 그대로 쓰면 상품에 없던 물건·글자가 생기는 것을 확인함). freefield 는 음악·효과음·선명하게·누끼만 맡는다.

- 2026-12: 사진 모음 보완 — 앨범을 폰으로 찍은 사진은 여백을 잘라 펴고 세워서 맨 앞에, 네컷 사진은 칸마다 나눠 빠르게 넘긴다(`prints.py`, 끄기 `--prints off`).
  `edit.json` 의 컷마다 작은 글(`text`)·장 제목(`title`)·구도(`zoom`·`focus`·`frame`·`move`)를 적을 수 있다. 색은 원본 그대로 둔다.

## 개발 메모
- 엔진: `review-reels/` (Python + ffmpeg). 클라우드 세션 Python 은 `/opt/reels-venv/bin/python`. 구조는 `review-reels/README.md` 8절.
- 엔진을 고친 뒤에는 `cd review-reels && /opt/reels-venv/bin/python -m unittest discover -s tests` 를 돌린다 (약 4분, 파일별로 나눠 동시에 돌리면 1분 반).
- 가족·아이가 나오는 소재는 커밋하거나 외부 서비스로 보내지 않는다.
- 결과물은 `review-reels/output/` 또는 `/mnt/user-data/outputs/` 에 둔다 (저장소에 올리지 않음).
- `reels-inbox/` 에 폴더를 커밋하면 GitHub Actions 가 렌더한다 (공개 저장소면 소재가 공개됨에 주의).
