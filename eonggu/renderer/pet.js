// 엉구의 움직임과 반응.
// 걷기 / 멈춰서 두리번 / 마우스 쳐다보기 / 말하기 / 잠자기를 오가며,
// 누르면 폴짝 뛰면서 한마디 합니다.
(function () {
  'use strict';

  const { drawEonggu, BODY_W, BODY_H, FOOT_GAP } = window.EongguDraw;
  const LINES = window.EONGGU_LINES;
  const bridge = window.eonggu || {
    // 브라우저에서 index.html만 열었을 때를 위한 빈 연결
    setInteractive() {},
    showMenu() {},
    onCursor() {},
    onSay() {},
    onVisible() {},
  };

  const CANVAS_W = 140;
  const CANVAS_H = 150;
  const FLOOR = 4; // 창 맨 아래에서 바닥선까지
  const WALK_SPEED = 36; // px/초
  const EDGE = 48; // 화면 가장자리에서 이만큼 떨어지면 돌아섬
  const NEAR = 170; // 마우스가 이 거리 안이면 쳐다봄
  const GRAVITY = 1500;
  const HOP_SPEED = 360; // 최대 약 43px 뜀
  const SLEEPY_AFTER = 120; // 이만큼(초) 아무도 안 놀아 주면 졸기 시작
  const FRAME_MIN = 1 / 75; // 고주사율 모니터에서도 60~70fps 정도로만 그림

  const canvas = document.getElementById('pet');
  const ctx = canvas.getContext('2d');
  const bubbleWrap = document.getElementById('bubble-wrap');
  const bubble = document.getElementById('bubble');
  const bubbleText = document.getElementById('bubble-text');
  const bubbleTail = document.getElementById('bubble-tail');

  const rand = (a, b) => a + Math.random() * (b - a);
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const nowSec = () => performance.now() / 1000;

  let W = window.innerWidth;
  let H = window.innerHeight;

  const pet = {
    x: W * rand(0.25, 0.75),
    dir: Math.random() < 0.5 ? -1 : 1,
    face: 0,
    lift: 0,
    vy: 0,
    squash: 0,
    squashV: 0,
    lean: 0,
    step: 0,
    mode: 'idle', // walk | idle | look | talk | sleep
    modeT: 1.5,
    lookLinger: 0,
    eyeX: 0,
    eyeY: 0,
    wanderX: 0,
    wanderY: 0,
    wanderT: 0,
    blinkT: 0,
    nextBlink: rand(2, 5),
    surprisedT: 0,
    t: 0,
  };

  let cursor = null; // 창 기준 마우스 위치
  let hovering = false;
  let lastAttention = nowSec();
  let visible = true;
  let rafId = 0;
  let lastFrame = 0;

  // ---------- 캔버스 ----------

  function setupCanvas() {
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(CANVAS_W * dpr);
    canvas.height = Math.round(CANVAS_H * dpr);
    canvas.style.width = `${CANVAS_W}px`;
    canvas.style.height = `${CANVAS_H}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  window.addEventListener('resize', () => {
    W = window.innerWidth;
    H = window.innerHeight;
    pet.x = clamp(pet.x, EDGE, Math.max(EDGE, W - EDGE));
    setupCanvas();
  });

  // ---------- 말풍선 ----------

  const speech = {
    open: false,
    until: 0,
    closing: 0,
    punchTimer: 0,
    w: 0,
    h: 0,
  };

  const bags = {};
  let lastLine = '';

  function shuffle(list) {
    for (let i = list.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [list[i], list[j]] = [list[j], list[i]];
    }
    return list;
  }

  // 같은 말이 금방 또 나오지 않도록 한 바퀴 다 돌 때까지 섞어서 꺼냄
  function fromBag(key, list) {
    if (!bags[key] || bags[key].length === 0) {
      bags[key] = shuffle(list.slice());
      const n = bags[key].length;
      if (n > 1 && bags[key][n - 1] === lastLine) bags[key].unshift(bags[key].pop());
    }
    lastLine = bags[key].pop();
    return lastLine;
  }

  function timeSlot(hour) {
    if (hour >= 5 && hour < 11) return 'morning';
    if (hour >= 11 && hour < 14) return 'lunch';
    if (hour >= 14 && hour < 18) return 'afternoon';
    if (hour >= 18 && hour < 22) return 'evening';
    return 'night';
  }

  function pickLine(kind) {
    if (kind === 'checkin' && Math.random() < 0.5) {
      const slot = timeSlot(new Date().getHours());
      return fromBag(`checkin-${slot}`, LINES.checkinByTime[slot]);
    }
    return fromBag(kind, LINES[kind] || LINES.cheer);
  }

  function setBubble(text, pop) {
    bubbleText.textContent = text;
    bubbleWrap.hidden = false;
    bubble.classList.remove('out');
    if (pop) {
      bubble.classList.remove('pop');
      void bubble.offsetWidth; // 애니메이션 다시 시작
      bubble.classList.add('pop');
    }
    speech.w = bubbleWrap.offsetWidth;
    speech.h = bubbleWrap.offsetHeight;
    speech.open = true;
    speech.closing = 0;
    const chars = text.replace(/\s/g, '').length;
    speech.until = nowSec() + clamp(2.4 + chars * 0.09, 3, 8.5);
    placeBubble();
  }

  function closeBubble(immediate) {
    clearTimeout(speech.punchTimer);
    if (!speech.open) return;
    speech.open = false;
    if (immediate) {
      bubbleWrap.hidden = true;
      return;
    }
    bubble.classList.remove('pop');
    bubble.classList.add('out');
    speech.closing = nowSec() + 0.2;
  }

  function say(kind) {
    const [first, punch] = pickLine(kind).split('|');
    clearTimeout(speech.punchTimer);
    setBubble(first, true);
    pet.mode = 'talk';
    if (punch) {
      speech.until = Infinity; // 뒷부분 말할 때까지 닫지 않음
      speech.punchTimer = setTimeout(() => {
        if (!speech.open) return;
        setBubble(`${first}\n${punch}`, false);
        hop(0.55);
      }, 1700);
    }
  }

  function placeBubble() {
    if (!speech.open && !speech.closing) return;
    const ground = H - FLOOR;
    const bx = clamp(pet.x - speech.w / 2, 6, Math.max(6, W - speech.w - 6));
    const by = Math.max(2, ground - 70 - pet.lift - speech.h);
    bubbleWrap.style.transform = `translate(${Math.round(bx)}px, ${Math.round(by)}px)`;
    const tailX = clamp(pet.x - bx, 18, speech.w - 18);
    bubbleTail.style.left = `${tailX}px`;
    bubble.style.transformOrigin = `${tailX}px 100%`;
  }

  // ---------- 행동 ----------

  function hop(power) {
    if (pet.lift > 6) return;
    pet.vy = HOP_SPEED * power;
    pet.squash = 0.24 * power; // 뛰어오를 때 길쭉하게
    pet.squashV = 0;
  }

  function wake() {
    pet.mode = 'idle';
    pet.modeT = rand(1, 2);
    pet.surprisedT = 0.8;
    hop(0.4);
  }

  function attention() {
    lastAttention = nowSec();
    if (pet.mode === 'sleep') wake();
  }

  function poke() {
    attention();
    hop(1);
    say('cheer');
  }

  function chooseNext(now) {
    const r = Math.random();
    const sleepy = now - lastAttention > SLEEPY_AFTER;
    if (sleepy && r < 0.3) {
      pet.mode = 'sleep';
      pet.modeT = rand(25, 70);
    } else if (r < 0.68) {
      pet.mode = 'walk';
      pet.modeT = rand(4, 10);
      if (Math.random() < 0.45) pet.dir = -pet.dir;
    } else {
      pet.mode = 'idle';
      pet.modeT = rand(2, 5);
    }
  }

  function bodyCenterY() {
    return H - FLOOR - FOOT_GAP - pet.lift - BODY_H * 0.5;
  }

  function cursorDistance() {
    if (!cursor) return Infinity;
    return Math.hypot(cursor.x - pet.x, cursor.y - bodyCenterY());
  }

  function hitTest(px, py) {
    const bottom = H - FLOOR - pet.lift;
    return Math.abs(px - pet.x) <= BODY_W / 2 + 7 && py >= bottom - BODY_H - 14 && py <= bottom + 2;
  }

  function updateHover() {
    const over = visible && cursor ? hitTest(cursor.x, cursor.y) : false;
    if (over === hovering) return;
    hovering = over;
    document.body.classList.toggle('hover', over);
    bridge.setInteractive(over);
  }

  function update(dt, now) {
    pet.t += dt;
    const near = cursorDistance() < NEAR;
    if (near) attention();

    // 말풍선 시간 관리
    if (speech.open && now > speech.until) closeBubble(false);
    if (speech.closing && now > speech.closing) {
      speech.closing = 0;
      if (!speech.open) bubbleWrap.hidden = true;
    }

    // 상태 전환
    if (pet.mode === 'talk') {
      if (!speech.open) {
        pet.mode = 'idle';
        pet.modeT = rand(1, 2.5);
      }
    } else if (pet.mode === 'sleep') {
      if ((pet.modeT -= dt) <= 0) {
        pet.mode = 'idle';
        pet.modeT = rand(1, 2);
      }
    } else if (near) {
      pet.mode = 'look';
      pet.lookLinger = 0.8;
    } else if (pet.mode === 'look') {
      if ((pet.lookLinger -= dt) <= 0) {
        pet.mode = 'idle';
        pet.modeT = rand(0.6, 1.6);
      }
    } else if ((pet.modeT -= dt) <= 0) {
      chooseNext(now);
    }

    // 걷기
    const walking = pet.mode === 'walk' && pet.lift === 0;
    if (walking) {
      pet.x += pet.dir * WALK_SPEED * dt;
      if (pet.x < EDGE) {
        pet.x = EDGE;
        pet.dir = 1;
      } else if (pet.x > W - EDGE) {
        pet.x = W - EDGE;
        pet.dir = -1;
      }
      pet.step += dt * 8.5;
    }
    pet.walking = walking;

    // 점프 (lift는 위쪽이 +)
    if (pet.lift > 0 || pet.vy > 0) {
      pet.vy -= GRAVITY * dt;
      pet.lift += pet.vy * dt;
      if (pet.lift <= 0) {
        const impact = Math.min(1, -pet.vy / HOP_SPEED);
        pet.lift = 0;
        pet.vy = 0;
        pet.squash = -0.24 * impact; // 착지할 때 납작하게
        pet.squashV = 0;
      }
    }

    // 말랑말랑 스프링
    pet.squashV += (-pet.squash * 260 - pet.squashV * 13) * dt;
    pet.squash += pet.squashV * dt;

    // 시선과 얼굴 방향
    let faceTarget = pet.dir;
    let eyeTX = pet.dir * 0.55;
    let eyeTY = 0.15;
    if (cursor && (pet.mode === 'look' || (pet.mode === 'talk' && near))) {
      const ex = pet.x;
      const ey = bodyCenterY() - 4;
      const dx = cursor.x - ex;
      const dy = cursor.y - ey;
      const d = Math.hypot(dx, dy) || 1;
      const k = Math.min(1, d / 45);
      faceTarget = clamp(dx / 70, -1, 1);
      eyeTX = (dx / d) * k;
      eyeTY = (dy / d) * k;
    } else if (pet.mode === 'talk') {
      faceTarget = 0;
      eyeTX = 0;
      eyeTY = 0.1;
    } else if (pet.mode === 'idle') {
      if ((pet.wanderT -= dt) <= 0) {
        pet.wanderT = rand(1, 2.6);
        pet.wanderX = rand(-0.85, 0.85);
        pet.wanderY = rand(-0.4, 0.3);
      }
      faceTarget = pet.wanderX * 0.6;
      eyeTX = pet.wanderX;
      eyeTY = pet.wanderY;
    }
    const ease = Math.min(1, dt * 10);
    pet.face += (faceTarget - pet.face) * ease;
    pet.eyeX += (eyeTX - pet.eyeX) * Math.min(1, dt * 14);
    pet.eyeY += (eyeTY - pet.eyeY) * Math.min(1, dt * 14);
    pet.lean += ((walking ? pet.dir * 3 : 0) - pet.lean) * ease;

    // 눈 깜빡임
    if (pet.blinkT > 0) pet.blinkT -= dt;
    if ((pet.nextBlink -= dt) <= 0) {
      pet.blinkT = 0.15;
      pet.nextBlink = Math.random() < 0.15 ? 0.25 : rand(2.5, 6);
    }
    if (pet.surprisedT > 0) pet.surprisedT -= dt;

    updateHover();
  }

  function currentMood() {
    if (pet.mode === 'sleep') return 'sleep';
    if (pet.surprisedT > 0) return 'surprised';
    if (pet.mode === 'talk' || pet.lift > 0) return 'happy';
    return 'normal';
  }

  function render() {
    const left = Math.round(pet.x - CANVAS_W / 2);
    canvas.style.transform = `translate(${left}px, ${H - CANVAS_H}px)`;
    ctx.clearRect(0, 0, CANVAS_W, CANVAS_H);

    const bob = pet.walking ? Math.abs(Math.sin(pet.step)) * 0.045 : Math.sin(pet.t * 2.2) * 0.015;
    const stretch = pet.squash + bob;
    drawEonggu(ctx, {
      x: pet.x - left,
      groundY: CANVAS_H - FLOOR,
      lift: pet.lift,
      sx: 1 - stretch * 0.7,
      sy: 1 + stretch,
      lean: pet.lean,
      face: pet.face,
      eyeX: pet.eyeX,
      eyeY: pet.eyeY,
      blink: pet.blinkT > 0 ? Math.sin((1 - pet.blinkT / 0.15) * Math.PI) : 0,
      mood: currentMood(),
      walking: pet.walking,
      step: pet.step,
      t: pet.t,
    });

    placeBubble();
  }

  function frame(ms) {
    rafId = requestAnimationFrame(frame);
    const now = ms / 1000;
    const dt = Math.min(0.05, now - lastFrame);
    if (dt < FRAME_MIN) return;
    lastFrame = now;
    update(dt, now);
    render();
  }

  function startLoop() {
    cancelAnimationFrame(rafId);
    lastFrame = nowSec();
    rafId = requestAnimationFrame(frame);
  }

  // ---------- 입력 ----------

  // 엉구 위에서는 창이 클릭을 받으므로 실제 마우스 이벤트도 들어옵니다.
  window.addEventListener('mousemove', (e) => {
    cursor = { x: e.clientX, y: e.clientY };
    updateHover();
  });

  window.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || !hitTest(e.clientX, e.clientY)) return;
    poke();
  });

  window.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    if (!hitTest(e.clientX, e.clientY)) return;
    attention();
    bridge.showMenu();
  });

  bridge.onCursor((point) => {
    cursor = point;
  });

  bridge.onSay((kind) => {
    attention();
    hop(0.7);
    say(kind);
  });

  bridge.onVisible((state) => {
    visible = state.visible;
    if (!visible) {
      cancelAnimationFrame(rafId);
      closeBubble(true);
      pet.mode = 'idle';
      updateHover();
      return;
    }
    startLoop();
    if (state.greet) {
      attention();
      hop(0.8);
      say('back');
    }
  });

  // ---------- 시작 ----------

  setupCanvas();
  render();
  startLoop();
  setTimeout(() => {
    hop(0.8);
    say('hello');
  }, 1200);

  // 테스트와 미리보기용
  window.__eonggu = { pet, say, poke, speech };
})();
