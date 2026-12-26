/* Muse7 code_animation_render — pure window.__renderFrame(frame, fps). */
(function () {
  "use strict";
  var SPEC = window.__SCENE || {};
  var W = SPEC.width || 720;
  var H = SPEC.height || 1280;
  var main = document.getElementById("c");
  var world = document.getElementById("world");
  var buf = document.getElementById("buf");
  var hud = document.getElementById("hud");
  if (!main || !buf) return;
  main.width = W;
  main.height = H;
  if (world) {
    world.width = SPEC.internal_width || 180;
    world.height = SPEC.internal_height || 320;
  }
  buf.width = SPEC.internal_width || 240;
  buf.height = SPEC.internal_height || 240;
  if (hud) {
    hud.width = W;
    hud.height = H;
  }
  var mctx = main.getContext("2d", { alpha: false });
  var wctx = world ? world.getContext("2d", { alpha: false }) : null;
  var hctx = hud ? hud.getContext("2d", { alpha: true }) : null;
  var bctx = null;
  mctx.imageSmoothingEnabled = false;
  if (wctx) wctx.imageSmoothingEnabled = false;
  var pal = SPEC.palette || {};
  var seed = Number(SPEC.seed || 7);
  var fishK = Number(SPEC.fisheye_strength);
  if (!(fishK > 0)) fishK = 0.42;
  var affineAmt = SPEC.affine === false ? 0.0 : Number(SPEC.affine);
  if (isNaN(affineAmt) || affineAmt <= 0) affineAmt = 0.85;
  var glState = null;
  var fishLUT = null;
  var fishSrc = null;
  var fishDst = null;
  var subjectImg = null;
  var subjectReady = !SPEC.subject_data_uri;
  if (SPEC.subject_data_uri) {
    subjectImg = new Image();
    subjectImg.onload = function () { subjectReady = true; };
    subjectImg.onerror = function () { subjectReady = true; };
    subjectImg.src = SPEC.subject_data_uri;
  }
  window.__ready = function () { return subjectReady; };

  var BAYER = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5];

  function rnd(i) {
    var x = Math.sin((i + 1) * 12.9898 + seed * 78.233) * 43758.5453;
    return x - Math.floor(x);
  }
  function lerp(a, b, t) { return a + (b - a) * t; }
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function springScale(dt) {
    var t = Math.max(0, dt);
    return Math.max(0, 1 - Math.exp(-9 * t) * Math.cos(16 * t));
  }
  function hex(c, fb) { return c || fb; }
  function bayerAt(x, y) { return BAYER[(x & 3) + ((y & 3) << 2)] / 16; }
  function quant15(r, g, b, x, y) {
    var d = bayerAt(x, y) - 0.5;
    return [
      clamp(Math.floor(r * 31 + d) / 31, 0, 1),
      clamp(Math.floor(g * 31 + d) / 31, 0, 1),
      clamp(Math.floor(b * 31 + d) / 31, 0, 1)
    ];
  }
  function rgb(q) {
    return "rgb(" + ((q[0] * 255) | 0) + "," + ((q[1] * 255) | 0) + "," + ((q[2] * 255) | 0) + ")";
  }
  function parseCol(h) {
    h = String(h || "#000").replace("#", "");
    if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
    return [parseInt(h.slice(0, 2), 16) / 255, parseInt(h.slice(2, 4), 16) / 255, parseInt(h.slice(4, 6), 16) / 255];
  }

  function getFishLUT(n, k) {
    if (fishLUT && fishLUT.n === n && fishLUT.k === k) return fishLUT;
    var mapx = new Int16Array(n * n);
    var mapy = new Int16Array(n * n);
    var x, y, nx, ny, r2, r, f, k2, sx, sy, i;
    k2 = k * 0.38;
    for (y = 0; y < n; y++) {
      for (x = 0; x < n; x++) {
        nx = (x / (n - 1)) * 2 - 1;
        ny = (y / (n - 1)) * 2 - 1;
        r2 = nx * nx + ny * ny;
        r = Math.sqrt(r2);
        i = y * n + x;
        if (r > 1.08) {
          mapx[i] = -1;
          mapy[i] = -1;
          continue;
        }
        f = 1 + k * r2 + k2 * r2 * r2;
        sx = (nx / f) * 0.5 + 0.5;
        sy = (ny / f) * 0.5 + 0.5;
        mapx[i] = (clamp(sx, 0, 1) * (n - 1)) | 0;
        mapy[i] = (clamp(sy, 0, 1) * (n - 1)) | 0;
      }
    }
    fishLUT = { n: n, k: k, x: mapx, y: mapy };
    return fishLUT;
  }

  function applyFisheye(srcC, k) {
    var n = srcC.width;
    var lut = getFishLUT(n, k);
    var sctx = srcC.getContext("2d");
    var src = sctx.getImageData(0, 0, n, n);
    if (!fishDst || fishDst.width !== n) {
      fishDst = document.createElement("canvas");
      fishDst.width = n;
      fishDst.height = n;
    }
    var dstC = fishDst;
    var dctx = dstC.getContext("2d");
    var dst = dctx.createImageData(n, n);
    var x, y, i, si, di, sx, sy;
    var sd = src.data, dd = dst.data;
    for (y = 0; y < n; y++) {
      for (x = 0; x < n; x++) {
        i = y * n + x;
        di = i * 4;
        sx = lut.x[i];
        sy = lut.y[i];
        if (sx < 0) {
          dd[di + 3] = 0;
          continue;
        }
        si = (sy * n + sx) * 4;
        dd[di] = sd[si];
        dd[di + 1] = sd[si + 1];
        dd[di + 2] = sd[si + 2];
        dd[di + 3] = 255;
      }
    }
    dctx.putImageData(dst, 0, 0);
    return dstC;
  }

  function drawSharpCat(ctx, n, t) {
    var r = n * 0.30;
    var cx = n * 0.5;
    var cy = n * 0.52;
    var blink = (Math.sin(t * 2.4) > 0.92) ? 0.18 : 1;
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, n, n);
    ctx.save();
    ctx.translate(cx, cy);
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.strokeStyle = "#141414";
    ctx.lineWidth = Math.max(5, n * 0.018);
    function ear(dir) {
      ctx.fillStyle = hex(pal.fur, "#A6A6A6");
      ctx.beginPath();
      ctx.moveTo(dir * r * 0.16, -r * 0.38);
      ctx.lineTo(dir * r * 0.58, -r * 0.78);
      ctx.lineTo(dir * r * 0.48, -r * 0.18);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = "#f4b6c2";
      ctx.beginPath();
      ctx.moveTo(dir * r * 0.24, -r * 0.36);
      ctx.lineTo(dir * r * 0.48, -r * 0.64);
      ctx.lineTo(dir * r * 0.42, -r * 0.22);
      ctx.closePath();
      ctx.fill();
    }
    ear(-1);
    ear(1);
    ctx.fillStyle = hex(pal.fur, "#A6A6A6");
    ctx.beginPath();
    ctx.ellipse(0, 8, r * 0.96, r * 0.9, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = "#f6f6f6";
    ctx.beginPath();
    ctx.ellipse(0, r * 0.2, r * 0.58, r * 0.5, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#1a1a1a";
    ctx.beginPath();
    ctx.ellipse(-r * 0.26, -r * 0.04, r * 0.14, r * 0.17 * blink, 0, 0, Math.PI * 2);
    ctx.ellipse(r * 0.26, -r * 0.04, r * 0.14, r * 0.17 * blink, 0, 0, Math.PI * 2);
    ctx.fill();
    if (blink > 0.5) {
      ctx.fillStyle = "#c8ff62";
      ctx.beginPath();
      ctx.ellipse(-r * 0.26, -r * 0.02, r * 0.07, r * 0.09, 0, 0, Math.PI * 2);
      ctx.ellipse(r * 0.26, -r * 0.02, r * 0.07, r * 0.09, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#fff";
      ctx.beginPath();
      ctx.arc(-r * 0.21, -r * 0.08, r * 0.035, 0, Math.PI * 2);
      ctx.arc(r * 0.31, -r * 0.08, r * 0.035, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.fillStyle = "#f3b6c4";
    ctx.beginPath();
    ctx.ellipse(0, r * 0.24, r * 0.3, r * 0.24, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#1c1c1c";
    ctx.beginPath();
    ctx.ellipse(0, r * 0.2, r * 0.15, r * 0.11, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#2a2a2a";
    ctx.lineWidth = Math.max(2, n * 0.008);
    ctx.beginPath();
    ctx.moveTo(0, r * 0.28);
    ctx.quadraticCurveTo(-r * 0.12, r * 0.4, -r * 0.28, r * 0.36);
    ctx.moveTo(0, r * 0.28);
    ctx.quadraticCurveTo(r * 0.12, r * 0.4, r * 0.28, r * 0.36);
    ctx.stroke();
    var scarf = hex(pal.scarf, "#B91316");
    ctx.fillStyle = scarf;
    ctx.strokeStyle = "#7a0c10";
    ctx.lineWidth = Math.max(4, n * 0.014);
    ctx.beginPath();
    ctx.ellipse(0, r * 0.78, r * 0.78, r * 0.24, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.fillRect(r * 0.28, r * 0.86, r * 0.2, r * 0.48);
    ctx.strokeRect(r * 0.28, r * 0.86, r * 0.2, r * 0.48);
    ctx.restore();
  }

  function drawHand(ctx, x, y, dir, wave) {
    var col = hex(pal.hand, "#FFD100");
    var i;
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(wave * 0.9);
    ctx.scale(dir, 1);
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.strokeStyle = "#111";
    ctx.fillStyle = col;
    ctx.lineWidth = 8;
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(-30, -8, 60, 78, 18);
    else ctx.rect(-30, -8, 60, 78);
    ctx.fill();
    ctx.stroke();
    for (i = 0; i < 4; i++) {
      ctx.save();
      ctx.translate(-21 + i * 14, -8);
      ctx.rotate(wave * (i - 1.5) * 0.35);
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(-8, -52, 16, 58, 8);
      else ctx.rect(-8, -52, 16, 58);
      ctx.fill();
      ctx.stroke();
      ctx.restore();
    }
    ctx.restore();
  }

  function drawHeart(ctx, x, y, s, t) {
    var p = 1 + Math.sin(t * 9) * 0.14;
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(s * p, s * p);
    ctx.fillStyle = "#ff4d6d";
    ctx.strokeStyle = "#111";
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(0, 8);
    ctx.bezierCurveTo(-22, -10, -18, -28, 0, -16);
    ctx.bezierCurveTo(18, -28, 22, -10, 0, 8);
    ctx.fill();
    ctx.stroke();
    ctx.restore();
  }

  function drawBubbleText(ctx, text, x, y, rot, scale, t, i) {
    var jx = Math.sin(t * 55 + i * 3) * 2.4;
    var jy = Math.cos(t * 47 + i * 5) * 1.8;
    ctx.save();
    ctx.translate(x + jx, y + jy);
    ctx.rotate(rot);
    ctx.scale(scale, scale);
    ctx.font = "900 " + Math.round(Math.min(W, H) * 0.08) + "px Comic Sans MS, Fredoka, system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.lineJoin = "round";
    ctx.miterLimit = 2;
    ctx.strokeStyle = hex(pal.stroke, "#000000");
    ctx.lineWidth = Math.max(10, Math.min(W, H) * 0.026);
    ctx.strokeText(text, 0, 0);
    ctx.fillStyle = hex(pal.text, "#ffffff");
    ctx.fillText(text, 0, 0);
    ctx.restore();
  }

  function kineticItems(t) {
    var words = SPEC.words || [];
    var items = [];
    var i, w, cue, slots, sl;
    slots = [
      [0.72, 0.16, -0.18], [0.28, 0.4, 0.14], [0.64, 0.22, -0.08],
      [0.32, 0.52, 0.12], [0.7, 0.44, -0.14], [0.24, 0.26, 0.1]
    ];
    if (words.length) {
      for (i = 0; i < words.length; i++) {
        w = words[i];
        if (t + 0.0001 < w.start) continue;
        sl = slots[i % slots.length];
        items.push({
          text: String(w.word || ""),
          t0: w.start,
          x: sl[0],
          y: sl[1],
          rot: sl[2]
        });
      }
      return items;
    }
    for (i = 0; i < (SPEC.cues || []).length; i++) {
      cue = SPEC.cues[i];
      if (t + 0.0001 < cue.t) continue;
      items.push({ text: String(cue.text || ""), t0: cue.t, x: cue.x, y: cue.y, rot: cue.rot || 0 });
    }
    return items;
  }

  function drawKinetic(t) {
    var n = 256;
    if (!fishSrc) {
      fishSrc = document.createElement("canvas");
      fishSrc.width = n;
      fishSrc.height = n;
    }
    var src = fishSrc;
    var sctx = src.getContext("2d");
    sctx.imageSmoothingEnabled = false;
    if (subjectImg && subjectReady && subjectImg.naturalWidth > 0) {
      var iw = subjectImg.naturalWidth, ih = subjectImg.naturalHeight;
      var sc = Math.max(n / iw, n / ih);
      sctx.fillStyle = hex(pal.bg, "#ffffff");
      sctx.fillRect(0, 0, n, n);
      sctx.drawImage(subjectImg, (n - iw * sc) / 2, (n - ih * sc) / 2, iw * sc, ih * sc);
    } else {
      drawSharpCat(sctx, n, t);
    }
    var fish = applyFisheye(src, fishK);
    mctx.fillStyle = hex(pal.bg, "#ffffff");
    mctx.fillRect(0, 0, W, H);
    var size = Math.min(W, H) * 0.9;
    var cx = W * 0.5;
    var cy = H * 0.46;
    mctx.imageSmoothingEnabled = true;
    mctx.drawImage(fish, cx - size / 2, cy - size / 2, size, size);
    mctx.imageSmoothingEnabled = false;
    mctx.save();
    mctx.strokeStyle = hex(pal.drip, "#80FFEA");
    mctx.lineWidth = 5;
    mctx.lineCap = "round";
    mctx.beginPath();
    mctx.moveTo(cx + 8, cy + size * 0.08);
    mctx.quadraticCurveTo(cx + 22, cy + size * 0.18, cx + 6, cy + size * 0.24 + Math.sin(t * 4) * 7);
    mctx.stroke();
    mctx.restore();
    var wave = Math.sin(t * 5.5) * 0.3;
    drawHand(mctx, W * 0.13, H * 0.9, 1, wave);
    drawHand(mctx, W * 0.87, H * 0.9, -1, -wave * 0.92);
    drawHeart(mctx, W * 0.18, H * 0.22, 1.15, t);
    drawHeart(mctx, W * 0.84, H * 0.3, 0.85, t + 0.4);
    var items = kineticItems(t);
    var i, it, scs;
    for (i = 0; i < items.length; i++) {
      it = items[i];
      scs = springScale(t - it.t0);
      drawBubbleText(mctx, it.text, it.x * W, it.y * H, it.rot, scs, t, i);
    }
  }

  function pixelStage(t) {
    var dur = SPEC.duration_sec || 5;
    var u = t / dur;
    if (u < 0.22) return { id: "> SLOW", z: lerp(1.0, 1.45, u / 0.22), label: "CLOT" };
    if (u < 0.48) return { id: ">> MINUTES", z: lerp(1.45, 2.2, (u - 0.22) / 0.26), label: "PLATELETS" };
    if (u < 0.74) return { id: ">> HOURS", z: lerp(2.2, 3.05, (u - 0.48) / 0.26), label: "FIBROBLASTS" };
    return { id: ">> DAYS", z: lerp(3.05, 1.35, (u - 0.74) / 0.26), label: "MATRIX" };
  }

  function pix(ctx, x, y, col, s) {
    ctx.fillStyle = col;
    ctx.fillRect(x | 0, y | 0, s || 1, s || 1);
  }

  function drawTissue(ctx, iw, ih, t, gap) {
    var x, y, band, v;
    var epi = ih * 0.16;
    var derm = ih * 0.34;
    var fat = ih * 0.52;
    var mus = ih * 0.78;
    for (y = 0; y < ih; y += 2) {
      for (x = 0; x < iw; x += 2) {
        v = rnd(x * 13 + y * 7);
        if (y < epi) band = v > 0.55 ? "#e8b89a" : "#d9a07e";
        else if (y < derm) band = v > 0.6 ? "#c56b7a" : "#a84d5e";
        else if (y < fat) band = v > 0.72 ? "#e8d27a" : "#c9b15a";
        else if (y < mus) band = ((x + y) & 3) === 0 ? "#8b1e2e" : "#6a1420";
        else band = v > 0.5 ? "#3a1018" : "#2a0c12";
        if ((y > mus - 6 && y < mus + 5) && (x % 18 < 12)) band = "#5a0d18";
        pix(ctx, x, y, band, 2);
      }
    }
    var cx = (iw / 2) | 0;
    var top = (epi * 0.45) | 0;
    var bot = (mus + 8) | 0;
    var half = Math.max(1, gap / 2);
    var gy, gx, shade;
    for (gy = top; gy < bot; gy++) {
      for (gx = (cx - half - 2) | 0; gx <= (cx + half + 2) | 0; gx++) {
        if (gx < 0 || gx >= iw) continue;
        if (Math.abs(gx - cx) <= half) {
          shade = gy < top + 8 ? "#3a0810" : "#1a0408";
          pix(ctx, gx, gy, shade, 1);
        } else if (Math.abs(gx - cx) <= half + 2) {
          pix(ctx, gx, gy, "#f0c2b0", 1);
        }
      }
    }
    var cover = clamp((t / (SPEC.duration_sec || 5) - 0.55) / 0.45, 0, 1);
    if (cover > 0) {
      var ch = ((bot - top) * (1 - cover)) | 0;
      for (gy = top; gy < top + ((bot - top) * cover) | 0; gy++) {
        for (gx = (cx - half - 1) | 0; gx <= (cx + half + 1) | 0; gx++) {
          pix(ctx, gx, gy, rnd(gx + gy * 3) > 0.4 ? "#e8b89a" : "#d9a07e", 1);
        }
      }
      void ch;
    }
  }

  function pixelState(frame, fps, iw, ih, gap) {
    var dt = 1 / Math.max(1, fps || 30);
    var cx = iw * 0.5;
    var cy = ih * 0.42;
    var blood = [];
    var bugs = [];
    var wbc = [];
    var i, f, p, j, o, dx, dy, d, ang;
    for (i = 0; i < 22; i++) {
      blood.push({
        x: cx + (rnd(i) - 0.5) * gap,
        y: cy - 8 + rnd(i + 4) * 10,
        vx: (rnd(i + 9) - 0.5) * 8,
        vy: 6 + rnd(i + 13) * 10
      });
    }
    for (i = 0; i < 34; i++) {
      bugs.push({
        x: 20 + rnd(i + 40) * (iw - 40),
        y: 30 + rnd(i + 80) * (ih - 60),
        vx: (rnd(i + 120) - 0.5) * 18,
        vy: (rnd(i + 160) - 0.5) * 18
      });
    }
    for (i = 0; i < 14; i++) {
      wbc.push({
        x: 30 + rnd(i + 200) * (iw - 60),
        y: 40 + rnd(i + 240) * (ih - 80),
        vx: 0,
        vy: 0
      });
    }
    for (f = 0; f < frame; f++) {
      for (i = 0; i < blood.length; i++) {
        p = blood[i];
        p.vy += 42 * dt;
        p.x += p.vx * dt;
        p.y += p.vy * dt;
        if (p.y > ih - 8) {
          p.y = ih - 8;
          p.vy *= -0.25;
          p.vx *= 0.7;
        }
      }
      for (i = 0; i < bugs.length; i++) {
        p = bugs[i];
        dx = cx - p.x;
        dy = cy - p.y;
        d = Math.sqrt(dx * dx + dy * dy) + 0.001;
        p.vx += (dx / d) * 10 * dt + (rnd(f + i) - 0.5) * 14 * dt;
        p.vy += (dy / d) * 10 * dt + (rnd(f + i + 3) - 0.5) * 14 * dt;
        for (j = i + 1; j < bugs.length; j++) {
          o = bugs[j];
          dx = p.x - o.x;
          dy = p.y - o.y;
          d = dx * dx + dy * dy;
          if (d < 64 && d > 0.01) {
            p.vx += dx * 0.04;
            p.vy += dy * 0.04;
            o.vx -= dx * 0.04;
            o.vy -= dy * 0.04;
          }
        }
        p.vx *= 0.96;
        p.vy *= 0.96;
        p.x += p.vx * dt;
        p.y += p.vy * dt;
        if (p.x < 2 || p.x > iw - 3) p.vx *= -1;
        if (p.y < 2 || p.y > ih - 3) p.vy *= -1;
      }
      for (i = 0; i < wbc.length; i++) {
        p = wbc[i];
        o = bugs[i * 2 % bugs.length];
        dx = o.x - p.x;
        dy = o.y - p.y;
        d = Math.sqrt(dx * dx + dy * dy) + 0.001;
        p.vx += (dx / d) * 16 * dt;
        p.vy += (dy / d) * 16 * dt;
        p.vx *= 0.9;
        p.vy *= 0.9;
        p.x += p.vx * dt;
        p.y += p.vy * dt;
      }
      void ang;
    }
    return { blood: blood, bugs: bugs, wbc: wbc, cx: cx, cy: cy };
  }

  function worldToScreen(wx, wy, camx, camy, z, iw, ih) {
    var sw = iw / z;
    var sh = ih / z;
    var sx = camx - sw / 2;
    var sy = camy - sh / 2;
    return { x: (wx - sx) * (W / sw), y: (wy - sy) * (H / sh) };
  }

  function drawPixel(t, frame, fps) {
    var iw = world ? world.width : buf.width;
    var ih = world ? world.height : buf.height;
    var ctx = wctx || buf2d();
    if (!ctx) return;
    var st = pixelStage(t);
    var gap = lerp(34, 3, clamp(t / (SPEC.duration_sec || 5), 0, 1));
    var stt = pixelState(frame, fps, iw, ih, gap);
    ctx.imageSmoothingEnabled = false;
    drawTissue(ctx, iw, ih, t, gap);
    var i, p, j, o, d2;
    ctx.strokeStyle = "rgba(255,210,140,0.7)";
    ctx.lineWidth = 1;
    for (i = 0; i < stt.bugs.length; i++) {
      p = stt.bugs[i];
      for (j = i + 1; j < stt.bugs.length; j++) {
        o = stt.bugs[j];
        d2 = Math.abs(p.x - o.x) + Math.abs(p.y - o.y);
        if (d2 < 16) {
          ctx.beginPath();
          ctx.moveTo(p.x | 0, p.y | 0);
          ctx.lineTo(o.x | 0, o.y | 0);
          ctx.stroke();
        }
      }
    }
    var edge = gap / 2;
    var threads = 6 + ((t * 4) | 0);
    ctx.strokeStyle = "#ffe6a3";
    for (i = 0; i < threads; i++) {
      var yy = stt.cy - 18 + i * 6;
      ctx.beginPath();
      ctx.moveTo((stt.cx - edge) | 0, yy | 0);
      ctx.lineTo((stt.cx + edge) | 0, (yy + Math.sin(t * 3 + i) * 2) | 0);
      ctx.stroke();
    }
    for (i = 0; i < stt.blood.length; i++) {
      p = stt.blood[i];
      pix(ctx, p.x, p.y, i % 3 ? "#c4142a" : "#8a0c18", 2);
    }
    for (i = 0; i < stt.bugs.length; i++) {
      p = stt.bugs[i];
      pix(ctx, p.x, p.y, hex(pal.cell, "#ff6b8a"), 2);
    }
    for (i = 0; i < stt.wbc.length; i++) {
      p = stt.wbc[i];
      pix(ctx, p.x, p.y, "#ffe8c8", 3);
    }
    var z = st.z;
    mctx.imageSmoothingEnabled = false;
    mctx.fillStyle = "#050705";
    mctx.fillRect(0, 0, W, H);
    var sw = iw / z, sh = ih / z;
    var sx = stt.cx - sw / 2;
    var sy = stt.cy - sh / 2;
    mctx.drawImage(world || buf, sx, sy, sw, sh, 0, 0, W, H);
    var overlay = hctx || mctx;
    if (hctx) {
      hctx.clearRect(0, 0, W, H);
    }
    overlay.fillStyle = hex(pal.hud, "#7CFF6B");
    overlay.font = "700 " + Math.round(H * 0.038) + "px ui-monospace, SFMono-Regular, Menlo, monospace";
    overlay.textAlign = "left";
    overlay.textBaseline = "alphabetic";
    overlay.fillText(st.id, W * 0.06, H * 0.08);
    overlay.font = "500 " + Math.round(H * 0.022) + "px ui-monospace, Menlo, monospace";
    overlay.fillStyle = "#9dffb0";
    overlay.fillText("t=" + t.toFixed(2) + "s  z=" + z.toFixed(2) + "x", W * 0.06, H * 0.115);
    var wound = worldToScreen(stt.cx, stt.cy, stt.cx, stt.cy, z, iw, ih);
    var ax = W * 0.9;
    var ay = H * 0.36;
    overlay.strokeStyle = hex(pal.callout, "#ffe066");
    overlay.lineWidth = 3;
    overlay.beginPath();
    overlay.moveTo(wound.x, wound.y);
    overlay.lineTo(ax - 8, ay);
    overlay.stroke();
    overlay.fillStyle = hex(pal.callout, "#ffe066");
    overlay.textAlign = "right";
    overlay.font = "700 " + Math.round(H * 0.026) + "px ui-monospace, Menlo, monospace";
    overlay.fillText(st.label, W * 0.94, ay - 10);
    if (hctx) {
      mctx.drawImage(hud, 0, 0);
    }
  }

  function buf2d() {
    if (!bctx) {
      bctx = buf.getContext("2d", { alpha: false });
      if (bctx) bctx.imageSmoothingEnabled = false;
    }
    return bctx;
  }

  function matMul(a, b) {
    var o = new Float32Array(16), i, j, k;
    for (i = 0; i < 4; i++) {
      for (j = 0; j < 4; j++) {
        o[i * 4 + j] = 0;
        for (k = 0; k < 4; k++) o[i * 4 + j] += a[i * 4 + k] * b[k * 4 + j];
      }
    }
    return o;
  }
  function matPersp(fov, aspect, near, far) {
    var f = 1 / Math.tan(fov / 2);
    var m = new Float32Array(16);
    m[0] = f / aspect;
    m[5] = f;
    m[10] = (far + near) / (near - far);
    m[11] = -1;
    m[14] = (2 * far * near) / (near - far);
    return m;
  }
  function matTrans(x, y, z) {
    var m = new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
    m[12] = x; m[13] = y; m[14] = z;
    return m;
  }
  function matRotY(a) {
    var c = Math.cos(a), s = Math.sin(a);
    return new Float32Array([c, 0, s, 0, 0, 1, 0, 0, -s, 0, c, 0, 0, 0, 0, 1]);
  }
  function matRotX(a) {
    var c = Math.cos(a), s = Math.sin(a);
    return new Float32Array([1, 0, 0, 0, 0, c, -s, 0, 0, s, c, 0, 0, 0, 0, 1]);
  }

  function pushBox(arr, col, x, y, z, sx, sy, sz, u0, v0, u1, v1) {
    var hx = sx / 2, hy = sy / 2, hz = sz / 2;
    u0 = u0 == null ? 0 : u0;
    v0 = v0 == null ? 0 : v0;
    u1 = u1 == null ? 1 : u1;
    v1 = v1 == null ? 1 : v1;
    var verts = [
      [x - hx, y - hy, z - hz], [x + hx, y - hy, z - hz], [x + hx, y + hy, z - hz], [x - hx, y + hy, z - hz],
      [x - hx, y - hy, z + hz], [x + hx, y - hy, z + hz], [x + hx, y + hy, z + hz], [x - hx, y + hy, z + hz]
    ];
    var faces = [[0, 1, 2, 3], [4, 5, 6, 7], [0, 4, 7, 3], [1, 5, 6, 2], [3, 2, 6, 7], [0, 1, 5, 4]];
    var uv = [[u0, v1], [u1, v1], [u1, v0], [u0, v0]];
    var i, a, b, c, d, shade, k, p, uva, uvb, uvc, uvd;
    for (i = 0; i < 6; i++) {
      shade = 0.7 + (i % 3) * 0.1;
      a = verts[faces[i][0]]; b = verts[faces[i][1]]; c = verts[faces[i][2]]; d = verts[faces[i][3]];
      uva = uv[0]; uvb = uv[1]; uvc = uv[2]; uvd = uv[3];
      for (k = 0; k < 3; k++) {
        p = k === 0 ? a : k === 1 ? b : c;
        arr.push(p[0], p[1], p[2], col[0] * shade, col[1] * shade, col[2] * shade,
          k === 0 ? uva[0] : k === 1 ? uvb[0] : uvc[0],
          k === 0 ? uva[1] : k === 1 ? uvb[1] : uvc[1]);
      }
      for (k = 0; k < 3; k++) {
        p = k === 0 ? a : k === 1 ? c : d;
        arr.push(p[0], p[1], p[2], col[0] * shade, col[1] * shade, col[2] * shade,
          k === 0 ? uva[0] : k === 1 ? uvc[0] : uvd[0],
          k === 0 ? uva[1] : k === 1 ? uvc[1] : uvd[1]);
      }
    }
  }

  function catMesh(t) {
    var arr = [];
    var sway = Math.sin(t * 3.2) * 0.22;
    var blink = (Math.sin(t * 2.5) > 0.9) ? 0.12 : 0.16;
    var fur = parseCol(hex(pal.fur, "#E88C45"));
    var hat = parseCol(hex(pal.hat, "#D61919"));
    var white = [0.97, 0.97, 0.97];
    var caneR = [0.93, 0.18, 0.2];
    var caneW = [0.96, 0.96, 0.96];
    var pink = [0.95, 0.72, 0.7];
    var hx = sway * 0.08;
    pushBox(arr, fur, sway * 0.04, 0.02, 0, 0.58, 0.52, 0.44, 0, 0, 0.5, 0.5);
    pushBox(arr, fur, hx, 0.5, 0.04, 0.46, 0.4, 0.42, 0, 0.5, 0.5, 1);
    pushBox(arr, fur, -0.24 + hx, 0.78, 0.04, 0.14, 0.2, 0.1);
    pushBox(arr, fur, 0.24 + hx, 0.78, 0.04, 0.14, 0.2, 0.1);
    pushBox(arr, pink, -0.24 + hx, 0.76, 0.08, 0.07, 0.1, 0.05);
    pushBox(arr, pink, 0.24 + hx, 0.76, 0.08, 0.07, 0.1, 0.05);
    pushBox(arr, white, hx, 0.46, 0.22, 0.28, 0.2, 0.08, 0, 0.5, 0.5, 1);
    pushBox(arr, [0.12, 0.12, 0.12], -0.1 + hx, 0.54, 0.24, 0.08, blink, 0.05);
    pushBox(arr, [0.12, 0.12, 0.12], 0.1 + hx, 0.54, 0.24, 0.08, blink, 0.05);
    pushBox(arr, pink, hx, 0.42, 0.26, 0.12, 0.08, 0.06);
    pushBox(arr, [0.12, 0.08, 0.08], hx, 0.4, 0.28, 0.08, 0.06, 0.05);
    pushBox(arr, fur, -0.16, -0.32, 0.06, 0.12, 0.34, 0.12);
    pushBox(arr, fur, 0.16, -0.32, 0.06, 0.12, 0.34, 0.12);
    pushBox(arr, fur, -0.26 + sway * 0.6, -0.02, 0.1, 0.12, 0.26, 0.12);
    var i, yy, col;
    for (i = 0; i < 6; i++) {
      yy = -0.22 + i * 0.1;
      col = i % 2 ? caneR : caneW;
      pushBox(arr, col, 0.34 + sway * 0.5, yy, 0.2, 0.055, 0.1, 0.055);
    }
    pushBox(arr, caneR, 0.26 + sway * 0.5, 0.38, 0.2, 0.22, 0.055, 0.055);
    pushBox(arr, hat, hx, 0.74, 0.0, 0.5, 0.1, 0.5);
    pushBox(arr, hat, hx, 0.98, -0.04, 0.24, 0.36, 0.24);
    pushBox(arr, white, hx * 1.2, 1.18, 0.08, 0.12, 0.12, 0.12);
    pushBox(arr, fur, -0.02 - sway * 0.35, -0.02, -0.3, 0.1, 0.1, 0.36);
    return arr;
  }

  var VS_PSX = [
    "attribute vec3 aP;attribute vec3 aC;attribute vec2 aUV;",
    "uniform vec2 uRes;uniform float uAffine;",
    "varying vec3 vC;varying vec2 vUV;varying float vW;varying float vFog;",
    "void main(){",
    " vec2 pix=floor(aP.xy+0.5);",
    " vec2 ndc=vec2((pix.x/uRes.x)*2.0-1.0,1.0-(pix.y/uRes.y)*2.0);",
    " gl_Position=vec4(ndc,clamp(aP.z,0.0,1.0),1.0);",
    " vC=aC;",
    " vUV=mix(aUV,aUV*(1.0+aP.z*uAffine),uAffine);",
    " vW=1.0;",
    " vFog=clamp(aP.z,0.0,1.0);",
    "}"
  ].join("");
  var FS_PSX = [
    "precision mediump float;",
    "varying vec3 vC;varying vec2 vUV;varying float vW;varying float vFog;",
    "uniform sampler2D uTex;uniform sampler2D uBayer;uniform vec3 uFog;uniform float uUseTex;",
    "void main(){",
    " vec2 uv=vUV/max(vW,0.0001);",
    " vec3 tex=texture2D(uTex,uv).rgb;",
    " vec3 c=mix(vC,mix(vC,tex,0.35),uUseTex);",
    " float d=texture2D(uBayer,fract(gl_FragCoord.xy/4.0)).r;",
    " c=floor(c*31.0+(d-0.5))/31.0;",
    " c=mix(c,uFog,vFog);",
    " gl_FragColor=vec4(c,1.0);",
    "}"
  ].join("");
  var VS_SKY = [
    "attribute vec2 aXY;varying vec2 vUV;",
    "void main(){vUV=aXY*0.5+0.5;gl_Position=vec4(aXY,0.999,1.0);}"
  ].join("");
  var FS_SKY = [
    "precision mediump float;varying vec2 vUV;",
    "uniform vec3 uTop;uniform vec3 uBot;uniform vec3 uSun;uniform sampler2D uBayer;",
    "void main(){",
    " vec3 c=mix(uTop,uBot,vUV.y);",
    " float d=length(vUV-vec2(0.74,0.16));",
    " c+=uSun*smoothstep(0.09,0.02,d);",
    " float b=texture2D(uBayer,fract(gl_FragCoord.xy/4.0)).r;",
    " c=floor(c*31.0+(b-0.5)*0.65)/31.0;",
    " gl_FragColor=vec4(c,1.0);",
    "}"
  ].join("");

  function compile(gl, type, src) {
    var sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    return sh;
  }
  function link(gl, vsSrc, fsSrc) {
    var vs = compile(gl, gl.VERTEX_SHADER, vsSrc);
    var fs = compile(gl, gl.FRAGMENT_SHADER, fsSrc);
    var p = gl.createProgram();
    gl.attachShader(p, vs);
    gl.attachShader(p, fs);
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) return null;
    return p;
  }
  function makeBayerTex(gl) {
    var data = new Uint8Array(16);
    var i;
    for (i = 0; i < 16; i++) data[i] = BAYER[i] * 17;
    var tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.REPEAT);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE, 4, 4, 0, gl.LUMINANCE, gl.UNSIGNED_BYTE, data);
    return tex;
  }
  function makeFurTex(gl) {
    var s = 32, data = new Uint8Array(s * s * 4), x, y, i, n, r, g, b;
    for (y = 0; y < s; y++) {
      for (x = 0; x < s; x++) {
        i = (y * s + x) * 4;
        n = rnd(x * 17 + y * 31);
        if (y > 16 && x > 8 && x < 24) {
          r = 250; g = 250; b = 248;
          if ((x === 12 || x === 19) && y > 18 && y < 24) { r = 20; g = 20; b = 20; }
          if (x > 14 && x < 18 && y > 22 && y < 26) { r = 40; g = 24; b = 24; }
        } else if (y < 8) {
          r = 214; g = 28; b = 28;
          if (y > 5) { r = 245; g = 245; b = 245; }
        } else {
          r = (210 + n * 40) | 0; g = (110 + n * 30) | 0; b = (50 + n * 20) | 0;
        }
        data[i] = r; data[i + 1] = g; data[i + 2] = b; data[i + 3] = 255;
      }
    }
    var tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.REPEAT);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, s, s, 0, gl.RGBA, gl.UNSIGNED_BYTE, data);
    return tex;
  }

  function initGL() {
    var gl = buf.getContext("webgl", { antialias: false, alpha: false, preserveDrawingBuffer: true, depth: true });
    if (!gl) return false;
    var psx = link(gl, VS_PSX, FS_PSX);
    var sky = link(gl, VS_SKY, FS_SKY);
    if (!psx || !sky) return false;
    return {
      gl: gl,
      psx: psx,
      sky: sky,
      aP: gl.getAttribLocation(psx, "aP"),
      aC: gl.getAttribLocation(psx, "aC"),
      aUV: gl.getAttribLocation(psx, "aUV"),
      uRes: gl.getUniformLocation(psx, "uRes"),
      uAffine: gl.getUniformLocation(psx, "uAffine"),
      uFog: gl.getUniformLocation(psx, "uFog"),
      uUseTex: gl.getUniformLocation(psx, "uUseTex"),
      uTex: gl.getUniformLocation(psx, "uTex"),
      uBayer: gl.getUniformLocation(psx, "uBayer"),
      aXY: gl.getAttribLocation(sky, "aXY"),
      uTop: gl.getUniformLocation(sky, "uTop"),
      uBot: gl.getUniformLocation(sky, "uBot"),
      uSun: gl.getUniformLocation(sky, "uSun"),
      uBayerSky: gl.getUniformLocation(sky, "uBayer"),
      bayer: makeBayerTex(gl),
      fur: makeFurTex(gl),
      skyBuf: gl.createBuffer(),
      meshBuf: gl.createBuffer()
    };
  }

  function drawGL(t) {
    if (!glState) return false;
    var gl = glState.gl;
    var iw = buf.width, ih = buf.height;
    gl.viewport(0, 0, iw, ih);
    gl.disable(gl.DEPTH_TEST);
    gl.useProgram(glState.sky);
    gl.bindBuffer(gl.ARRAY_BUFFER, glState.skyBuf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.DYNAMIC_DRAW);
    gl.enableVertexAttribArray(glState.aXY);
    gl.vertexAttribPointer(glState.aXY, 2, gl.FLOAT, false, 0, 0);
    var top = parseCol(hex(pal.sky_top, "#3a6fd8"));
    var bot = parseCol(hex(pal.sky_bot, "#9ec7ff"));
    var sun = parseCol(hex(pal.sun, "#FFF4A3"));
    gl.uniform3fv(glState.uTop, top);
    gl.uniform3fv(glState.uBot, bot);
    gl.uniform3fv(glState.uSun, sun);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, glState.bayer);
    gl.uniform1i(glState.uBayerSky, 0);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.enable(gl.DEPTH_TEST);
    gl.depthFunc(gl.LEQUAL);
    gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.useProgram(glState.psx);
    var yaw = 0.36 + Math.sin(t * 0.85) * 0.14;
    var world = [];
    var x, z, hgt, col, snowCol, iceCol;
    snowCol = parseCol(hex(pal.ground, "#e8f4ff"));
    iceCol = [0.78, 0.88, 0.98];
    for (z = 12; z >= -1; z--) {
      for (x = -8; x <= 8; x++) {
        hgt = -0.58 + Math.sin(x * 0.7 + z * 0.55 + t * 0.6) * 0.05;
        col = ((x + z) & 1) ? snowCol : iceCol;
        pushBox(world, col, x * 0.55, hgt, 1.15 + z * 0.48, 0.56, 0.1, 0.5, 0.5, 0, 1, 0.5);
      }
    }
    world = world.concat(catMesh(t));
    var packed = [];
    var i, px, fogz, pr;
    for (i = 0; i < world.length; i += 8) {
      pr = project(world[i], world[i + 1], world[i + 2] + 1.55, iw, ih, yaw);
      fogz = clamp((pr[2] + 0.2) / 8.5, 0, 1);
      packed.push(pr[0], pr[1], fogz, world[i + 3], world[i + 4], world[i + 5], world[i + 6], world[i + 7]);
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, glState.meshBuf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(packed), gl.DYNAMIC_DRAW);
    gl.enableVertexAttribArray(glState.aP);
    gl.vertexAttribPointer(glState.aP, 3, gl.FLOAT, false, 32, 0);
    gl.enableVertexAttribArray(glState.aC);
    gl.vertexAttribPointer(glState.aC, 3, gl.FLOAT, false, 32, 12);
    gl.enableVertexAttribArray(glState.aUV);
    gl.vertexAttribPointer(glState.aUV, 2, gl.FLOAT, false, 32, 24);
    gl.uniform2f(glState.uRes, iw, ih);
    gl.uniform1f(glState.uAffine, affineAmt);
    gl.uniform3fv(glState.uFog, bot);
    gl.uniform1f(glState.uUseTex, 0.45);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, glState.fur);
    gl.uniform1i(glState.uTex, 0);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, glState.bayer);
    gl.uniform1i(glState.uBayer, 1);
    gl.drawArrays(gl.TRIANGLES, 0, packed.length / 8);
    return true;
  }

  function project(x, y, z, iw, ih, yaw) {
    var c = Math.cos(yaw || 0), s0 = Math.sin(yaw || 0);
    var xr = x * c + z * s0;
    var zr = -x * s0 + z * c;
    var f = 1.85;
    var s = f / (f + zr);
    var px = iw * 0.5 + xr * s * iw * 0.4;
    var py = ih * 0.55 - y * s * iw * 0.4;
    px = Math.round(px);
    py = Math.round(py);
    return [px, py, zr];
  }
  function drawTri(ctx, a, b, c, col) {
    ctx.fillStyle = col;
    ctx.beginPath();
    ctx.moveTo(a[0], a[1]);
    ctx.lineTo(b[0], b[1]);
    ctx.lineTo(c[0], c[1]);
    ctx.closePath();
    ctx.fill();
  }
  function drawRetro2d(t) {
    var ctx = buf2d();
    if (!ctx) return;
    var iw = buf.width, ih = buf.height;
    var x, y, top, bot, q, gy;
    top = parseCol(hex(pal.sky_top, "#3a6fd8"));
    bot = parseCol(hex(pal.sky_bot, "#9ec7ff"));
    for (y = 0; y < ih; y++) {
      gy = y / ih;
      q = quant15(lerp(top[0], bot[0], gy), lerp(top[1], bot[1], gy), lerp(top[2], bot[2], gy), 0, y);
      ctx.fillStyle = rgb(q);
      ctx.fillRect(0, y, iw, 1);
    }
    var sunX = (iw * 0.74) | 0, sunY = (ih * 0.14) | 0, r, d;
    for (r = 14; r >= 0; r--) {
      q = quant15(1, 0.96, 0.62, sunX, sunY);
      ctx.fillStyle = rgb(q);
      ctx.fillRect(sunX - r, sunY - r, r * 2, r * 2);
    }
    var yaw = 0.36 + Math.sin(t * 0.85) * 0.14;
    var p0, p1, p2, p3, h0, h1, h2, h3, fog, colA, colB, z;
    for (z = 12; z >= -2; z--) {
      for (x = -12; x <= 12; x++) {
        h0 = -0.58 + Math.sin(x * 0.7 + z * 0.55 + t * 0.6) * 0.05;
        h1 = -0.58 + Math.sin((x + 1) * 0.7 + z * 0.55 + t * 0.6) * 0.05;
        h2 = -0.58 + Math.sin((x + 1) * 0.7 + (z + 1) * 0.55 + t * 0.6) * 0.05;
        h3 = -0.58 + Math.sin(x * 0.7 + (z + 1) * 0.55 + t * 0.6) * 0.05;
        p0 = project(x * 0.7, h0, 1.1 + z * 0.55, iw, ih, yaw);
        p1 = project((x + 1) * 0.7, h1, 1.1 + z * 0.55, iw, ih, yaw);
        p2 = project((x + 1) * 0.7, h2, 1.1 + (z + 1) * 0.55, iw, ih, yaw);
        p3 = project(x * 0.7, h3, 1.1 + (z + 1) * 0.55, iw, ih, yaw);
        fog = clamp((z + 2) / 14, 0, 1);
        colA = quant15(lerp(0.95, bot[0], fog), lerp(0.98, bot[1], fog), lerp(1, bot[2], fog), x, z);
        colB = quant15(lerp(0.8, bot[0], fog), lerp(0.9, bot[1], fog), lerp(0.98, bot[2], fog), x + 1, z);
        drawTri(ctx, p0, p1, p2, rgb(((x + z) & 1) ? colA : colB));
        drawTri(ctx, p0, p2, p3, rgb(((x + z) & 1) ? colB : colA));
      }
    }
    var mesh = catMesh(t);
    var tris = [];
    var i, ax, ay, az, bx, by, bz, cx, cy, cz, avgz, fogc;
    for (i = 0; i < mesh.length; i += 24) {
      ax = mesh[i]; ay = mesh[i + 1]; az = mesh[i + 2] + 1.5;
      bx = mesh[i + 8]; by = mesh[i + 9]; bz = mesh[i + 10] + 1.5;
      cx = mesh[i + 16]; cy = mesh[i + 17]; cz = mesh[i + 18] + 1.5;
      avgz = (az + bz + cz) / 3;
      fogc = clamp((avgz - 0.5) / 8, 0, 1);
      q = quant15(
        lerp(mesh[i + 3], bot[0], fogc),
        lerp(mesh[i + 4], bot[1], fogc),
        lerp(mesh[i + 5], bot[2], fogc),
        (ax * 12) | 0, (ay * 12) | 0
      );
      tris.push({
        z: avgz,
        a: project(ax, ay, az, iw, ih, yaw),
        b: project(bx, by, bz, iw, ih, yaw),
        c: project(cx, cy, cz, iw, ih, yaw),
        col: rgb(q)
      });
    }
    tris.sort(function (p, q2) { return q2.z - p.z; });
    for (i = 0; i < tris.length; i++) drawTri(ctx, tris[i].a, tris[i].b, tris[i].c, tris[i].col);
    void d;
  }

  function drawSnow(t) {
    var i, s, y, x, n = 140;
    mctx.fillStyle = hex(pal.snow, "#ffffff");
    for (i = 0; i < n; i++) {
      s = 2 + ((rnd(i + 17) * 4) | 0);
      y = (rnd(i + 9) + t * (0.12 + rnd(i + 21) * 0.2)) % 1;
      if (y < 0) y += 1;
      x = rnd(i + 3) * W + Math.sin(t * 0.7 + i) * 8;
      mctx.fillRect(x, y * H, s, s);
    }
  }

  function drawRetro(t) {
    var used = false;
    if (glState === null) glState = initGL() || false;
    if (glState) used = drawGL(t);
    if (!used) drawRetro2d(t);
    mctx.imageSmoothingEnabled = false;
    mctx.fillStyle = "#000";
    mctx.fillRect(0, 0, W, H);
    mctx.drawImage(buf, 0, 0, W, H);
    drawSnow(t);
  }

  window.__applyGLBHints = function (root) {
    if (!root || typeof root.traverse !== "function") return null;
    root.traverse(function (obj) {
      var n = String((obj.material && obj.material.name) || obj.name || "").toLowerCase();
      if (n.indexOf("_unlit") >= 0 && obj.material) {
        obj.material.lights = false;
        if ("emissive" in obj.material && obj.material.color) obj.material.emissive = obj.material.color;
      }
      if (n.indexOf("_nofog") >= 0) {
        obj.fog = false;
        if (obj.material) obj.material.fog = false;
      }
    });
    return true;
  };
  window.__loadGLB = function (url) {
    if (!url) return null;
    if (typeof window.THREE === "undefined" || !window.THREE.GLTFLoader) return { ok: false, url: url, hint: "inject THREE.GLTFLoader" };
    var loader = new window.THREE.GLTFLoader();
    loader.load(url, function (gltf) {
      window.__applyGLBHints(gltf.scene);
      window.__glbScene = gltf.scene;
    });
    return { ok: true, url: url };
  };
  if (SPEC.mesh_url) window.__loadGLB(SPEC.mesh_url);

  window.__renderFrame = function (frame, fps) {
    var f = Math.max(0, frame | 0);
    var rate = Math.max(1, fps || 30);
    var t = f / rate;
    mctx.setTransform(1, 0, 0, 1, 0, 0);
    if (wctx) wctx.setTransform(1, 0, 0, 1, 0, 0);
    if (hctx) hctx.setTransform(1, 0, 0, 1, 0, 0);
    var eng = SPEC.engine || "kinetic_meme_2d";
    if (eng === "pixel_sim_explainer") drawPixel(t, f, rate);
    else if (eng === "threejs_retro_3d") drawRetro(t);
    else drawKinetic(t);
    return true;
  };
})();
