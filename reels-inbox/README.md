# 📥 reels-inbox — 여기에 올리면 릴스가 만들어져요

GitHub 이 클라우드에서 영상을 만들어 주니까 **내 PC 에 아무것도 설치할 필요가 없어요.**

## 사용법 (웹 브라우저만 있으면 됨)

1. **폴더 + 정보 파일 만들기**
   이 화면 위의 **Add file → Create new file** 을 누르고, 파일 이름 칸에 `치즈돈까스/info.txt` 처럼 **폴더이름/info.txt** 를 입력해요.
   내용은 [`_양식/info.txt`](_양식/info.txt) 를 복사해서 고치면 돼요. **Commit changes** 를 눌러 저장해요.
2. **사진·영상 올리기**
   방금 만든 폴더로 들어가서 **Add file → Upload files** 로 사진·영상을 끌어다 놓고 **Commit changes** 를 눌러요.
   파일 이름 순서대로 쓰이니까 `01_외관.jpg`, `02_단면.jpg` … 처럼 앞에 번호를 붙이면 편해요.
3. **기다리기 (3~5분)**
   위쪽 **Actions** 탭에서 `Review Reels` 가 돌아가요. 초록색 ✅ 이 되면 완성이에요.
4. **받기**
   - **Releases** (오른쪽 사이드바 또는 `/releases`) → `🎬 <제목>` → `reel.mp4`, `cover.jpg`, `caption.txt`
   - 또는 Actions 실행 화면 아래 **Artifacts** 에서 zip 으로 받기
   - 실행 화면 **Summary** 에 게시글 문구와 장면별 대사가 바로 보여요.

## 폴더에 넣을 수 있는 것

| 파일 | 설명 |
|---|---|
| 사진·영상 | jpg, png, heic, mp4, mov … (필수) |
| `info.txt` | 상품명·가격·장단점·별점·말투·목소리 등 ([양식](_양식/info.txt)) |
| `대본.txt` | (선택) 직접 쓴 대본. 한 줄 = 한 장면, `[2] 대사 \| 강조문구` |
| `bgm.mp3` | (선택) 배경음악 — 저작권 문제 없는 음원만 |
| `음성/01.mp3 …` | (선택) 장면별 내 목소리·다른 AI 음성 |

- 사진을 더 올리거나 `info.txt` 를 고쳐서 커밋하면 **그 폴더만 다시** 만들어요.
- `_` 로 시작하는 폴더(예: `_양식`)는 만들지 않아요.
- 다시 만들고 싶으면 **Actions → Review Reels → Run workflow** 에 폴더 이름을 넣어요.

## ⚠ 공개 저장소 주의
이 저장소가 **공개(Public)** 면 여기 올린 사진·영상과 완성된 릴스도 **누구나 볼 수 있어요.**
얼굴·집·위치가 나오는 사진이면 저장소를 비공개로 바꾸거나 비공개 저장소에서 쓰세요.

## Claude 자동 대본 (선택)
**Settings → Secrets and variables → Actions → New repository secret** 에 `ANTHROPIC_API_KEY` 를 넣으면
Claude 가 사진을 보고 대본·제목·해시태그를 써요. 없으면 `info.txt` 로 템플릿 대본을 만들어요.
