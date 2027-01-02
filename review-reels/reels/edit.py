"""편집 계획표(edit.json): 사람이나 Claude 가 읽고 고쳐서 다시 렌더할 수 있는 형식.

말하는 영상(talk)
  sentences 의 순서 = 영상 순서. keep 을 false 로 하거나 줄을 지우면 빠지고, 순서를 바꾸면 영상도 바뀐다.
  text 에서 낱말을 지우면 그 말이 영상에서도 잘리고, 고쳐 쓰면(오타) 자막만 바뀐다.
  cut = 이 문장 안에서 뺀 군말. 목록에서 지우면 되살아난다.
  broll = 말 위에 얹는 설명 화면. over = 문장 번호, offset = 그 문장이 시작되고 몇 초 뒤, from = 소재의 몇 초부터.
말이 없는 영상(montage)
  shots 의 순서 = 영상 순서. from = 소재의 몇 초부터, length = 몇 초 동안.
  맨 위의 music_from = 이 영상에 맞춰 쓴 음악일 때, 음악을 몇 초부터 쓸지 (컷을 박자로 옮기지 않고 음악도 그대로 쓴다).
  더 적을 수 있는 것: text = 사진 아래 작은 글(날짜·장소), title = 이 컷부터 위쪽에 뜨는 장 제목, big = 가운데에 잠깐 크게 뜨는 글(3·2·1), stamp = 쾅 찍히는 빨간 도장("완료": 내레이션이 끝나는 순간), zoom = 1.2 (배율),
  focus = [0.5, 0.3] (가운데로 볼 점, 0~1) 또는 움직이는 것을 따라갈 때 [[0, 0.6, 0.8], [1.5, 0.3, 0.9]] (컷이 시작되고 몇 초, 가로, 세로),
  frame = fill(꽉 채움) · fit(전체) · fit:0.8(80%만, 세로 영상이면 위아래를 흐리게 두고 낮은 창으로), move = in·out·left·right·up·down·hold, amount = 0.08 (움직임 크기),
  tell = 이 컷부터 읽을 내레이션 문장 (다음 tell 이나 sound 를 살린 컷 앞까지의 컷들 위에 얹힌다. length 를 안 적으면 말 길이에 맞춘다), speak = 읽는 소리가 자막과 다를 때 읽을 문장,
  speed = 0.5 (느리게)·0 (from 의 그 순간에서 멈춘 화면), transition = dissolve·dip·push_left…, sound = 1(이 컷의 웃음·말을 음악 위로 또렷하게)·0(끔: 이름이 들릴 때)·0.5(절반),
  say = 이 컷에서 들리는 말(자막으로): "까꿍!" 또는 [["하나", 0.2, 0.9], ["둘!", 1.5, 2.3]] (컷이 시작되고 몇 초부터 몇 초까지). 네컷 사진은 파일 이름으로 적으면 모든 칸을 차례로 넘긴다 (length = 전체 시간).
"""

from __future__ import annotations

import difflib
import json
from pathlib import Path

from .media import Media
from .plan_talk import Piece
from .speech import Sentence, Word, _norm, _syllables
from .timeline import FPS, Shot, Timeline

_SKIP = "뺌"


def find_media(name, media: list[Media]) -> int | None:
    """파일 이름(확장자나 앞부분을 빼도 됨) 또는 1부터 세는 번호로 소재를 찾는다."""
    n = str(name if name is not None else "").strip().lower()
    if not n:
        return None
    for same in (lambda m: n in (m.src.name.lower(), m.src.stem.lower()), lambda m: len(n) >= 4 and n in m.src.name.lower()):
        got = [m.index for m in media if same(m)]
        if len(got) == 1:
            return got[0]
    k = int(float(n)) - 1 if n.replace(".0", "").isdigit() else -1
    return k if 0 <= k < len(media) else None


# ---------------------------------------------------------------- 말하는 영상

def talk_plan(order: list[Sentence], every: list[Sentence], media: list[Media], shots: list[Shot], pieces: list[Piece], *,
              title: str, pace: str, post_caption: str = "", hashtags: list[str] = ()) -> dict:
    """order = 영상에 쓴 문장 순서, every = 들은 문장 전부(시간 순). 번호(id)는 every 에서의 자리."""
    num = {id(s): i + 1 for i, s in enumerate(every)}
    rows = []
    used = {id(s) for s in order}
    line = list(order) + [s for s in every if id(s) not in used]
    if [num[id(s)] for s in order] == sorted(num[id(s)] for s in order):   # 순서를 바꾸지 않았으면 뺀 문장도 제자리에 보여 준다
        line = list(every)
    for s in line:
        on = bool(s.kept) and id(s) in used
        r = {"id": num[id(s)], "clip": media[s.media].src.name, "time": f"{s.start:.1f}~{s.end:.1f}", "text": s.text, "keep": on}
        cut = [w.text for w in s.words if w.drop and w.text] if on else []
        if cut:
            r["cut"] = cut
        why = s.why or ("" if on else next((w.drop for w in s.words if w.drop), _SKIP))
        if why:
            r["why"] = why
        rows.append(r)
    broll = []
    for s in shots:
        if s.why == "설명 화면":
            p = max((p for p in pieces if p.first and p.start <= s.start), key=lambda p: p.start, default=pieces[0])
            broll.append({"clip": media[s.media].src.name, "over": num[id(order[p.sentence])], "offset": round((s.start - p.start) / FPS, 2),
                          "length": round(s.frames / FPS, 2), "from": round(s.src_in, 2)})
    return {"mode": "talk", "title": title, "pace": pace, "post_caption": post_caption, "hashtags": list(hashtags),
            "sentences": rows, "broll": broll}


def retext(s: Sentence, text: str) -> None:
    """고친 글을 문장에 반영한다. 지운 낱말은 소리도 빼고, 고쳐 쓴 낱말은 시각을 물려받는다."""
    new, old = text.split(), s.kept
    if not new or [w.text for w in old] == new:
        return
    if len(new) == len(old):
        for w, t in zip(old, new):
            w.text = t
        return
    out: list[Word] = []
    ops = difflib.SequenceMatcher(None, [_norm(w.text) for w in old], [_norm(t) for t in new], autojunk=False).get_opcodes()
    for op, i1, i2, j1, j2 in ops:
        if op == "equal":
            for w, t in zip(old[i1:i2], new[j1:j2]):
                w.text = t
                out.append(w)
        elif op == "delete":
            for w in old[i1:i2]:
                w.drop = "지움"
                out.append(w)
        elif op == "replace":                              # 묶음 전체의 시간을 새 낱말들이 글자 수만큼 나눠 갖는다
            a, b = old[i1].start, old[i2 - 1].end
            size = [_syllables(t) for t in new[j1:j2]]
            at = a
            for t, n in zip(new[j1:j2], size):
                e = at + (b - a) * n / sum(size)
                out.append(Word(t, at, e))
                at = e
        else:                                              # 말하지 않은 낱말을 넣었으면 앞(뒤) 낱말 자막에 붙인다
            extra = " ".join(new[j1:j2])
            if out:
                out[-1].text += " " + extra
            elif i1 < len(old):
                old[i1].text = extra + " " + old[i1].text
                new[j2] = old[i1].text if j2 < len(new) else extra
    dropped = [w for w in s.words if w.drop and all(w is not x for x in out)]
    s.words = sorted(out + dropped, key=lambda w: w.start)


def apply_talk(d: dict, every: list[Sentence], media: list[Media], log=print) -> tuple[list[Sentence], list[dict] | None]:
    """edit.json 을 들은 문장들에 반영한다. (영상 순서대로의 문장들, 설명 화면 자리)."""
    def where(r: dict) -> int | None:
        """이 줄이 가리키는 문장. 소재를 더 넣어 번호가 밀렸어도 영상 이름과 시각으로 찾는다."""
        try:
            i = int(r.get("id", 0)) - 1
            t = float(str(r["time"]).split("~")[0]) if r.get("time") else None
        except (TypeError, ValueError):
            return None
        k = find_media(r.get("clip"), media) if r.get("clip") else None
        fits = lambda s: (k is None or s.media == k) and (t is None or abs(s.start - t) < 0.35)  # noqa: E731
        if 0 <= i < len(every) and fits(every[i]):
            return i
        near = [j for j, s in enumerate(every) if t is not None and fits(s)]
        return min(near, key=lambda j: abs(every[j].start - t), default=None)

    order: list[Sentence] = []
    nums: list[int] = []
    for r in d.get("sentences") or []:
        i = where(r)
        if i is None:
            log(f"⚠ edit.json: {r.get('id')}번 문장을 찾지 못해 건너뜁니다")
            continue
        s = every[i]
        if not r.get("keep", True):
            continue
        if not s.kept:                                     # 뺐던 문장을 되살림
            s.keep, s.why = True, ""
            for w in s.words:
                w.drop = ""
        want = [_norm(x) for x in (r.get("cut") or [])]
        for w in s.words:                                  # 군말 목록에서 지운 것은 되살리고, 적은 것은 뺀다
            k = _norm(w.text)
            if k in want:
                w.drop = w.drop or "지움"
                want.remove(k)
            else:
                w.drop = ""
        if str(r.get("text") or "").strip():
            retext(s, str(r["text"]))
        order.append(s)
        nums.append(i + 1)
    asked = {int(r["id"]): n for r, n in zip([r for r in d.get("sentences") or [] if r.get("keep", True) and where(r) is not None], nums)
             if str(r.get("id", "")).isdigit()}             # 계획표의 번호 → 지금 번호
    spots = None
    if "broll" in d:
        spots = []
        for b in d["broll"] or []:
            k = find_media(b.get("clip"), media)
            if k is None:
                log(f"⚠ edit.json: 설명 화면 '{b.get('clip')}' 소재를 찾지 못했습니다")
                continue
            spot = {"media": k, "length": b.get("length"), "from": b.get("from"), "frame": b.get("frame")}
            if b.get("over") is not None:
                if int(b["over"]) not in asked:            # 얹을 문장이 빠졌으면 설명 화면도 뺀다
                    continue
                spot.update(sentence=nums.index(asked[int(b["over"])]), offset=float(b.get("offset") or 0))
            else:
                spot["at"] = float(b.get("at") or 0)
            spots.append(spot)
    return order, spots


# ---------------------------------------------------------------- 말이 없는 영상

def montage_plan(tl: Timeline, media: list[Media], style: str, *, title: str, post_caption: str = "", hashtags: list[str] = ()) -> dict:
    rows = []
    for s in tl.shots:
        r = {"clip": media[s.media].src.name, "from": round(s.src_in, 2), "length": round(s.frames / FPS, 2)}
        if media[s.media].kind == "image":
            r.pop("from")
        if abs(s.speed - 1) > 0.01:
            r["speed"] = round(s.speed, 2)
        if s.zoom > 1.01 and media[s.media].paper != "strip":
            r["zoom"] = round(s.zoom, 2)
        if s.trans != "cut":
            r["transition"] = s.trans
        r["why"] = s.why
        rows.append(r)
    told = bool(tl.voice)
    for r, given in zip(rows, getattr(tl, "_rows", None) or []):
        if told and given.get("length") in (None, ""):     # 말 길이에 맞춘 컷: 문장을 고치면 길이도 다시 맞춰지게 숫자를 적지 않는다
            r["why"] = f"내레이션에 맞춤 ({r.pop('length'):g}초)"
        r.update({k: given[k] for k in ("tell", "speak", "title", "text", "big", "stamp", "sound", "say", "speed", "zoom", "focus", "frame", "move", "amount")
                  if given.get(k) not in (None, "")})
    d = {"mode": "montage", "style": style, "title": title, "post_caption": post_caption, "hashtags": list(hashtags), "shots": rows}
    left = getattr(tl, "_unused", None)
    if left:                                               # 넣고 싶으면 이 줄을 shots 로 옮기면 된다
        d["unused"] = [{"clip": media[k].src.name, "length": 2.0, "why": why} for k, why in sorted(left.items())]
    return d


def montage_shots(d: dict, media: list[Media], log=print) -> list[dict]:
    """edit.json 의 shots 를 확인하고 소재 번호를 붙인다."""
    out = []
    for r in d.get("shots") or []:
        name = str(r.get("clip") or "").strip().lower()
        parts = [m.index for m in media if m.paper == "strip" and name in (m.src.stem.rsplit("-", 1)[0].lower(),
                                                                        (m.src.stem.rsplit("-", 1)[0] + m.src.suffix).lower())]
        if parts:                                          # 네컷 사진 전체를 적었으면 칸마다 고르게 나눈다
            each = round(float(r.get("length") or 0.8 * len(parts)) / len(parts), 3)
            out += [{**{k: v for k, v in r.items() if not n or k not in ("tell", "speak", "title", "text", "big", "stamp", "say", "transition")}, "media": k, "length": each}
                    for n, k in enumerate(parts)]
            continue
        k = find_media(r.get("clip"), media)
        if k is None:
            log(f"⚠ edit.json: '{r.get('clip')}' 소재를 찾지 못해 건너뜁니다")
            continue
        out.append({**r, "media": k})
    return out


def save(path: Path, d: dict) -> Path:
    """한 줄에 한 문장(한 컷)씩 적어 사람이 고치기 쉽게."""
    rows = {k: v for k, v in d.items() if isinstance(v, list) and v and isinstance(v[0], dict)}
    body = []
    for k, v in d.items():
        if k in rows:
            body.append(f"  {json.dumps(k)}: [\n" + ",\n".join("    " + json.dumps(r, ensure_ascii=False) for r in v) + "\n  ]")
        else:
            body.append(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}")
    path.write_text("{\n" + ",\n".join(body) + "\n}\n", encoding="utf-8")
    return path


def load(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))
