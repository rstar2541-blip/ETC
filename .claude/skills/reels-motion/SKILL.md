---
name: reels-motion
description: 사진·영상만 주면 릴스를 자동 편집(컷편집, 제목, 음성, 음악)하고 움직이는 자막 70종과 효과음 58개까지 입혀 완성한다. 자동편집도구 review-reels 와 caption-motion-sfx 를 이어 준다. "릴스 만들어줘", "이 영상 편집해줘", "쇼츠로 잘라줘", "리뷰 릴스", "여행 영상 몽타주"처럼 릴스·숏폼을 처음부터 만들어 달라고 할 때 review-reels 보다 먼저 쓴다. PC 와 모바일(클라우드) 모두에서 쓴다. 이미 완성된 영상에 자막만 넣을 때는 caption-motion-sfx 를 쓴다.
argument-hint: "[폴더나 영상] [원하는 느낌·상품 정보 등 자유롭게]"
---

# 릴스 자동 편집 + 움직이는 자막

요청: $ARGUMENTS

편집(컷, 구도, 제목, 음성, 음악)은 **review-reels** 가, 자막 움직임과 효과음은 **caption-motion-sfx** 가 맡는다.
이 스킬의 `scripts/reels_motion.py` 가 둘을 잇는다. 사용자가 쓰는 언어로 쉽게 답하고, 명령이나 파일 이름보다 결과를 먼저 말한다.

## 시작
스크립트는 전체 경로로 실행한다. 아래에서는 `RM` 이라고 줄여 쓴다.
- **윈도우 PC**: `C:\Users\<이름>\reels-env\Scripts\python.exe "<이 스킬 폴더>\scripts\reels_motion.py"`
- **클라우드(모바일)**: `/opt/reels-venv/bin/python "<이 스킬 폴더>/scripts/reels_motion.py"`. 이 파이썬이 없으면
  `python3 -m venv /opt/reels-venv && /opt/reels-venv/bin/pip install -q -r review-reels/requirements.txt`

대화에서 처음 쓸 때 `RM check` 를 한 번 실행한다. `❌` 가 있으면 그것부터 해결한다.
- 자동편집도구가 없으면: 클라우드에서는 `ETC` 저장소를 고른 대화여야 한다고 알려 준다.
- 움직이는 자막이 없으면: `ETC` 저장소의 `.claude/skills/caption-motion-sfx` 에 들어 있다. 클라우드에서는 `ETC` 저장소를 고른 대화인지 확인한다. 급하면 기본 자막으로 만들지 묻는다 (review-reels 를 그대로 쓴다).

편집 방법의 자세한 기준은 저장소의 `.claude/skills/review-reels/SKILL.md` 를 따른다 (소재 찾기, 대본 쓰는 법 C, 음성 D, 음악 E, 계획 다듬기 J, 예약 H, 반드시 지킬 것 3).
거기 나온 `python auto_edit.py …` 는 `RM run auto_edit …`, `python make_reel.py …` 는 `RM run make_reel …` 로 바꿔 실행한다.
저장소 `CLAUDE.md` 의 내 릴스 스타일도 따르되, 자막만은 `--subs highlight` 대신 이 스킬의 움직이는 자막을 쓴다.

## 만드는 순서
결과 폴더(`OUT`)는 PC 면 소재 폴더 옆이나 `C:\Users\<이름>\Desktop\클로드 편집\Output\<이름>`, 클라우드면 `/mnt/user-data/outputs/<이름>` 에 둔다. 원본은 고치지 않는다.

0. **원본 보기**: 영상에서 화면 3~4장을 뽑아 Read 로 본다. 자막이 이미 새겨져 있으면 먼저 자막 없는 원본이 있는지 묻는다. 도구도 찾아보지만 복잡한 배경에서는 놓칠 수 있다.
1. **편집**
   - 말하는 영상·몽타주·쇼츠: `RM run auto_edit <소재> -o OUT [--mode talk|montage|shorts] [--length 30] [--count 3] [--bgm 음악.mp3] [--words "이름"]`
   - 상품·음식 리뷰: `RM run make_reel <소재> --info-json info.json --script-only --script-mode template -o OUT` → `OUT/script.json` 을 review-reels C 대로 고쳐 씀 → `RM run make_reel <소재> --info-json info.json --from-json OUT/script.json -o OUT`
   - 받아쓰기 오류나 뺄 문장이 있으면 `OUT/edit.json` 을 고쳐 `--edit OUT/edit.json` 으로 다시 한다. 자막 글자만 틀렸으면 2번 계획에서 고치는 것이 빠르다.
   - 사진이 있으면 한 번에 하나씩 만든다. 사진 움직임(Wan 2.2)은 메모리를 많이 써서 여러 개를 동시에 돌리면 꺼진다.
   - 마지막 줄이 `검수 통과` 가 아니면 `OUT/report.md` 를 읽고 고친다.
2. **자막 계획**: `RM plan OUT` → `OUT/motion_reel.json` (쇼츠는 `motion_short_01.json` …). 포인트는 단어만 보고 고른 첫 제안이다. **반드시 읽고 다듬는다.**
   - caption-motion-sfx 의 SKILL.md "알아서 넣기" 4~6번을 따른다. 사용자가 쓸 곳을 정해 줬으면 "정해 준 대로 넣기" 를 따른다.
   - 포인트로 만들 자막에 `"role": "포인트", "effect": "팝"` 을 적는다. 보통 자막은 `"role": "기본"` 그대로 둔다. 효과음은 포인트에 저절로 붙는다.
   - 리뷰는 화면에 강조 박스가 따로 나온다. 강조 박스와 같은 말은 포인트로 하지 않는다.
   - 몽타주는 말이 없어 자막이 비어 있다. 넣을 문구가 있으면 `captions` 에 `start`, `end`, `text`, `role` 을 적고, 효과음만 넣으려면 `sounds` 에 `{"time": 3.2, "name": "스와이프", "volume": -3}` 을 적는다.
3. **입히기**: `RM apply OUT [--style 내자막스타일.json]`
4. **확인**: `OUT/motion_check_*.jpg` 를 Read 로 본다. 얼굴이나 제목을 가리거나 잘린 자막이 있으면 계획의 `y`, `size` 나 문구를 고쳐 3번만 다시 한다. 편집은 다시 하지 않아도 된다.
5. **전달**: 완성본(`reel.mp4` 또는 `short_01.mp4` …)과 표지를 보내고, 포인트를 "시간, 문구, 움직임" 표로 보여 준다. 바꾸고 싶은 줄만 말하면 된다고 알려 준다. 클라우드에서는 `SendUserFile` 로 보낸다.

"알아서 빨리" 라고 하면 `RM auto <소재> -o OUT [옵션]` 한 번으로 1~3번을 끝내고 4번부터 한다. 리뷰는 대본을 써야 하니 나눠서 한다.
초안은 1번에 `--draft` 를 붙인다. 초안은 올리지 않는다.

## 파일
| 파일 | 뜻 |
|---|---|
| `reel.mp4`, `short_01.mp4` | 자막과 효과음까지 들어간 **완성본**. 예약 정보(`publish.json`)도 이 파일을 가리킨다 |
| `*_clean.mp4` | 자막 없는 편집본. 자막을 바꿀 때 여기서 다시 만들기 때문에 지우지 않는다 |
| `motion_*.json` | 자막 계획 |
| `motion_check_*.jpg` | 자막 확인 그림 |

- 1번만 하고 3번을 안 하면 완성본이 없다. 편집본을 완성본이라고 보내지 않는다.
- 사용자가 스타일이 마음에 든다고 하면 `내자막스타일.json` 으로 저장할지 묻는다. 결과 폴더, 작업 폴더, 저장소 맨 위 폴더 순서로 찾아 저절로 쓴다. 글꼴을 안 적으면 제목과 같은 글꼴을, `y` 를 안 적으면 얼굴을 피한 자리를 쓴다.

## 이런 말이 나오면
- **`받아쓰기가 되지 않아 자막이 비었어요`**: 자막 없는 영상을 완성본처럼 전달하지 않는다. 클라우드면 `huggingface.co` 가 막힌 것일 수 있으니 환경의 네트워크 허용에 추가하자고 한다.
- **`원본에 글자가 이미 새겨져 있어요`**: 화면을 직접 본다. 자막이면 자막 없는 원본이 있는지 묻고, 없으면 강조할 말만 겹치지 않는 자리에 적는다. 간판·상품 글자처럼 자막이 아니면 `RM plan OUT --force --ignore-burned` 를 한 뒤 입힌다.
- **`확인 필요: 같은 말이 … 되풀이돼요`**: 다시 말한 부분이 남은 것이다. `edit.json` 에서 그 문장을 빼고 다시 편집할지 묻는다.
- **AI 음성을 만들지 못해 무음**: 클라우드면 `speech.platform.bing.com` 이 막힌 것이다. 사용자에게 알린다.

## 지킬 것
- 저장소 `ETC` 는 공개 저장소다. 사용자의 사진·영상과 결과물을 커밋하지 않는다.
- 커밋, 푸시, 업로드, 예약은 사용자가 요청할 때만 한다.
