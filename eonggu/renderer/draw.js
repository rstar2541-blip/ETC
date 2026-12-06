// 엉구 그리기.
// 상태값만 받아 캔버스에 그리는 함수라서, 앱 아이콘을 만들 때도 같은 그림을 씁니다.
(function (root) {
  'use strict';

  const BODY_W = 62;
  const BODY_H = 50;
  const FOOT_GAP = 4; // 몸 아래쪽과 바닥 사이 (발이 보이는 만큼)

  const ORANGE_LIGHT = '#ffb45e';
  const ORANGE = '#ff8a2a';
  const ORANGE_DARK = '#ec6a12';
  const FOOT = '#e56914';
  const OUTLINE = 'rgba(150, 58, 6, 0.6)';
  const INK = '#2a1810';
  const MOUTH = '#7a2612';

  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

  function ellipse(ctx, x, y, rx, ry, rotation = 0) {
    ctx.beginPath();
    ctx.ellipse(x, y, Math.max(0.1, rx), Math.max(0.1, ry), rotation, 0, Math.PI * 2);
  }

  /**
   * @param {CanvasRenderingContext2D} ctx
   * @param {object} s
   *   x, groundY      몸 중심 x, 바닥 y
   *   lift            바닥에서 떠 있는 높이 (점프)
   *   sx, sy          가로/세로 늘어남 (말랑말랑)
   *   lean            걸을 때 앞으로 기우는 정도 (px)
   *   face            얼굴 방향 -1(왼쪽) ~ 1(오른쪽)
   *   eyeX, eyeY      눈동자 방향 -1 ~ 1
   *   blink           0(뜸) ~ 1(감음)
   *   mood            'normal' | 'happy' | 'sleep' | 'surprised'
   *   walking, step   걷는 중인지, 발걸음 위상
   *   t               시간(초), 잠잘 때 Zzz 움직임용
   */
  function drawEonggu(ctx, s) {
    const sx = s.sx ?? 1;
    const sy = s.sy ?? 1;
    const lift = s.lift ?? 0;
    const lean = s.lean ?? 0;
    const face = s.face ?? 0;
    const mood = s.mood || 'normal';

    const w = BODY_W * sx;
    const h = BODY_H * sy;
    const cx = s.x;
    const ground = s.groundY;
    const bottom = ground - FOOT_GAP - lift;
    const top = bottom - h;

    // 그림자: 높이 뛸수록 작고 옅어짐
    const shadow = Math.max(0.3, 1 - lift / 80);
    ctx.fillStyle = `rgba(70, 35, 10, ${0.2 * shadow})`;
    ellipse(ctx, cx, ground - 1.5, BODY_W * 0.4 * shadow, 3.6 * shadow);
    ctx.fill();

    // 발: 걸을 때 번갈아 들림
    const swing = s.walking ? Math.sin(s.step || 0) : 0;
    ctx.fillStyle = FOOT;
    ctx.strokeStyle = OUTLINE;
    ctx.lineWidth = 1.5;
    for (const side of [-1, 1]) {
      const up = Math.max(0, swing * side) * 3.5;
      const fx = cx + side * w * 0.21 + swing * side * 1.5;
      ellipse(ctx, fx, bottom - 0.5 - up, 7.5 * sx, 4.2);
      ctx.fill();
      ctx.stroke();
    }

    // 몸: 아래는 납작하고 위는 둥근 덩어리
    ctx.beginPath();
    ctx.moveTo(cx - w / 2, bottom - h * 0.32);
    ctx.bezierCurveTo(cx - w / 2 + lean * 0.3, bottom - h * 0.86, cx - w * 0.3 + lean, top, cx + lean, top);
    ctx.bezierCurveTo(cx + w * 0.3 + lean, top, cx + w / 2 + lean * 0.3, bottom - h * 0.86, cx + w / 2, bottom - h * 0.32);
    ctx.bezierCurveTo(cx + w / 2, bottom - h * 0.04, cx + w * 0.3, bottom, cx, bottom);
    ctx.bezierCurveTo(cx - w * 0.3, bottom, cx - w / 2, bottom - h * 0.04, cx - w / 2, bottom - h * 0.32);
    ctx.closePath();
    const g = ctx.createRadialGradient(cx - w * 0.16 + lean, top + h * 0.28, 1, cx, bottom - h * 0.45, w * 0.72);
    g.addColorStop(0, ORANGE_LIGHT);
    g.addColorStop(0.55, ORANGE);
    g.addColorStop(1, ORANGE_DARK);
    ctx.fillStyle = g;
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = OUTLINE;
    ctx.stroke();

    // 반짝이
    ctx.fillStyle = 'rgba(255, 255, 255, 0.55)';
    ellipse(ctx, cx - w * 0.2 + lean * 0.8, top + h * 0.2, 6.5 * sx, 3.6 * sy, -0.55);
    ctx.fill();
    ellipse(ctx, cx - w * 0.33 + lean * 0.6, top + h * 0.38, 1.8, 1.8);
    ctx.fill();

    // 얼굴
    const fx = cx + lean * 0.75 + face * 5 * sx;
    const eyeY = top + h * 0.44;
    const gap = 10.5 * sx;

    ctx.fillStyle = 'rgba(255, 92, 110, 0.32)';
    ellipse(ctx, fx - gap - 6, eyeY + 8, 4.6, 2.6);
    ctx.fill();
    ellipse(ctx, fx + gap + 6, eyeY + 8, 4.6, 2.6);
    ctx.fill();

    for (const side of [-1, 1]) drawEye(ctx, fx + side * gap, eyeY, s, mood);
    drawMouth(ctx, fx, eyeY + 10, mood);

    if (mood === 'sleep') drawZzz(ctx, cx + w * 0.38, top, s.t || 0);
    if (mood === 'surprised') drawBang(ctx, cx + w * 0.42 + lean, top);
  }

  function drawEye(ctx, x, y, s, mood) {
    ctx.lineCap = 'round';
    ctx.strokeStyle = INK;
    ctx.lineWidth = 2.2;

    if (mood === 'sleep') {
      ctx.beginPath();
      ctx.arc(x, y - 1.5, 4.2, 0.15 * Math.PI, 0.85 * Math.PI);
      ctx.stroke();
      return;
    }
    if (mood === 'happy') {
      ctx.beginPath();
      ctx.arc(x, y + 2.5, 4.6, 1.15 * Math.PI, 1.85 * Math.PI);
      ctx.stroke();
      return;
    }

    const open = 1 - clamp(s.blink || 0, 0, 1);
    if (open < 0.18) {
      ctx.beginPath();
      ctx.moveTo(x - 5, y + 0.5);
      ctx.lineTo(x + 5, y + 0.5);
      ctx.stroke();
      return;
    }

    const big = mood === 'surprised' ? 1.15 : 1;
    const rx = 6.2 * big;
    const ry = 7.4 * big * open;
    ctx.fillStyle = '#ffffff';
    ellipse(ctx, x, y, rx, ry);
    ctx.fill();
    ctx.lineWidth = 1.4;
    ctx.strokeStyle = OUTLINE;
    ctx.stroke();

    const pr = mood === 'surprised' ? 3 : 4.1;
    const px = x + clamp(s.eyeX || 0, -1, 1) * (rx - pr - 0.6);
    const py = y + clamp(s.eyeY || 0, -1, 1) * Math.max(0, ry - pr - 0.6);
    ctx.fillStyle = INK;
    ellipse(ctx, px, py, pr, pr * Math.min(1, open * 1.2));
    ctx.fill();
    ctx.fillStyle = '#ffffff';
    ellipse(ctx, px - 1.4, py - 1.7, 1.4, 1.4);
    ctx.fill();
  }

  function drawMouth(ctx, x, y, mood) {
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    if (mood === 'happy') {
      ctx.beginPath();
      ctx.moveTo(x - 4.5, y - 1);
      ctx.quadraticCurveTo(x, y + 7, x + 4.5, y - 1);
      ctx.closePath();
      ctx.fillStyle = MOUTH;
      ctx.fill();
      ctx.save();
      ctx.clip();
      ctx.fillStyle = '#ff7b7b';
      ellipse(ctx, x, y + 4.2, 3, 2);
      ctx.fill();
      ctx.restore();
      return;
    }
    if (mood === 'surprised' || mood === 'sleep') {
      ctx.fillStyle = MOUTH;
      if (mood === 'sleep') ellipse(ctx, x, y + 1, 1.6, 1.3);
      else ellipse(ctx, x, y + 1, 2.3, 2.8);
      ctx.fill();
      return;
    }
    // 평소: ω 입
    ctx.strokeStyle = INK;
    ctx.lineWidth = 1.7;
    ctx.beginPath();
    ctx.moveTo(x - 3.4, y);
    ctx.quadraticCurveTo(x - 1.7, y + 2.6, x, y + 0.4);
    ctx.quadraticCurveTo(x + 1.7, y + 2.6, x + 3.4, y);
    ctx.stroke();
  }

  function drawZzz(ctx, x, y, t) {
    ctx.save();
    ctx.fillStyle = '#7a4a2a';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    for (let i = 0; i < 3; i++) {
      const p = (t * 0.45 + i / 3) % 1;
      ctx.globalAlpha = Math.sin(p * Math.PI) * 0.85;
      ctx.font = `bold ${Math.round(8 + p * 6)}px sans-serif`;
      ctx.fillText('z', x + p * 12 + Math.sin(p * 6) * 2, y + 4 - p * 28);
    }
    ctx.restore();
  }

  function drawBang(ctx, x, y) {
    ctx.save();
    ctx.fillStyle = '#e2421b';
    ctx.font = 'bold 16px sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'bottom';
    ctx.fillText('!', x, y + 2);
    ctx.restore();
  }

  root.EongguDraw = { drawEonggu, BODY_W, BODY_H, FOOT_GAP };
})(window);
