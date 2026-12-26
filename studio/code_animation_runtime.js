/* Muse7 code_animation_render — deterministic window.__renderFrame(frame, fps). */
(function () {
  "use strict";
  var SPEC = window.__SCENE || {};
  var W = SPEC.width || 720;
  var H = SPEC.height || 1280;
  var main = document.getElementById("c");
  var buf = document.getElementById("buf");
  if (!main || !buf) return;
  main.width = W;
  main.height = H;
  buf.width = SPEC.internal_width || W;
  buf.height = SPEC.internal_height || H;
  var mctx = main.getContext("2d", { alpha: false });
  var bctx = buf.getContext("2d", { alpha: false });
  mctx.imageSmoothingEnabled = false;
  bctx.imageSmoothingEnabled = false;
  var subjectImg = null;
  if (SPEC.subject_data_uri) {
    subjectImg = new Image();
    subjectImg.src = SPEC.subject_data_uri;
  }
  var pal = SPEC.palette || {};
  var seed = Number(SPEC.seed || 7);
  var cells = [];
  var snow = [];
  var glState = null;

  function rnd(i) {
    var x = Math.sin((i + 1) * 12.9898 + seed * 78.233) * 43758.5453;
    return x - Math.floor(x);
  }
  function lerp(a, b, t) {
    return a + (b - a) * t;
  }
  function clamp(v, a, b) {
    return Math.max(a, Math.min(b, v));
  }
  function springScale(dt) {
    var t = Math.max(0, dt);
    return Math.max(0, 1 - Math.exp(-9 * t) * Math.cos(16 * t));
  }
  function hex(c, fb) {
    return c || fb;
  }

  function initPixelCells() {
    cells = [];
    var n = 86;
    var i;
    for (i = 0; i < n; i++) {
      cells.push({
        x: 40 + rnd(i) * 100,
        y: 70 + rnd(i + 40) * 180,
        vx: (rnd(i + 90) - 0.5) * 0.6,
        vy: (rnd(i + 140) - 0.5) * 0.6,
        kind: rnd(i + 200) < 0.35 ? 1 : 0
      });
    }
  }
  function initSnow() {
    snow = [];
    var i, n = 120;
    for (i = 0; i < n; i++) {
      snow.push({
        x: rnd(i + 3),
        y: rnd(i + 9),
        s: 2 + Math.floor(rnd(i + 17) * 4),
        sp: 0.14 + rnd(i + 21) * 0.22
      });
    }
  }

  function drawFisheyeCat(ctx, cx, cy, r, t) {
    var fur = hex(pal.fur, "#A8A8A8");
    var scarf = hex(pal.scarf, "#B91316");
    var i, a, px, py;
    ctx.save();
    ctx.translate(cx, cy);
    ctx.scale(1.08, 1.0);
    ctx.strokeStyle = "#1a1a1a";
    ctx.lineWidth = Math.max(4, r * 0.034);
    ctx.lineJoin = "round";
    ctx.fillStyle = fur;
    ctx.beginPath();
    ctx.moveTo(-r * 0.62, -r * 0.15);
    ctx.lineTo(-r * 0.78, -r * 0.92);
    ctx.lineTo(-r * 0.18, -r * 0.55);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(r * 0.62, -r * 0.15);
    ctx.lineTo(r * 0.78, -r * 0.92);
    ctx.lineTo(r * 0.18, -r * 0.55);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = "#f4b8c4";
    ctx.beginPath();
    ctx.moveTo(-r * 0.52, -r * 0.28);
    ctx.lineTo(-r * 0.66, -r * 0.72);
    ctx.lineTo(-r * 0.28, -r * 0.48);
    ctx.closePath();
    ctx.fill();
    ctx.beginPath();
    ctx.moveTo(r * 0.52, -r * 0.28);
    ctx.lineTo(r * 0.66, -r * 0.72);
    ctx.lineTo(r * 0.28, -r * 0.48);
    ctx.closePath();
    ctx.fill();
    ctx.fillStyle = fur;
    ctx.beginPath();
    ctx.ellipse(0, 8, r * 0.92, r * 0.86, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = "#f4f4f4";
    ctx.beginPath();
    ctx.ellipse(0, r * 0.18, r * 0.55, r * 0.48, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#2a2a2a";
    ctx.beginPath();
    ctx.ellipse(-r * 0.22, -r * 0.02, r * 0.13, r * 0.16, 0, 0, Math.PI * 2);
    ctx.ellipse(r * 0.22, -r * 0.02, r * 0.13, r * 0.16, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#c8ff6a";
    ctx.beginPath();
    ctx.ellipse(-r * 0.22, -r * 0.01, r * 0.07, r * 0.09, 0, 0, Math.PI * 2);
    ctx.ellipse(r * 0.22, -r * 0.01, r * 0.07, r * 0.09, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#fff";
    ctx.beginPath();
    ctx.arc(-r * 0.18, -r * 0.06, r * 0.03, 0, Math.PI * 2);
    ctx.arc(r * 0.26, -r * 0.06, r * 0.03, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#f3b6c4";
    ctx.beginPath();
    ctx.ellipse(0, r * 0.22, r * 0.28, r * 0.24, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#222";
    ctx.beginPath();
    ctx.ellipse(0, r * 0.2, r * 0.16, r * 0.12, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = scarf;
    ctx.beginPath();
    ctx.ellipse(0, r * 0.72, r * 0.7, r * 0.22, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#7a0c10";
    ctx.stroke();
    ctx.fillStyle = scarf;
    px = r * 0.42;
    py = r * 0.95;
    ctx.fillRect(px - r * 0.08, py, r * 0.18, r * 0.42);
    ctx.restore();
  }

  function drawFisheyeImage(ctx, img, cx, cy, size) {
    var s = size;
    var iw = 96;
    var tmp = document.createElement("canvas");
    tmp.width = iw;
    tmp.height = iw;
    var tctx = tmp.getContext("2d");
    tctx.drawImage(img, 0, 0, iw, iw);
    var src = tctx.getImageData(0, 0, iw, iw);
    var dstC = document.createElement("canvas");
    dstC.width = iw;
    dstC.height = iw;
    var dctx = dstC.getContext("2d");
    var dst = dctx.createImageData(iw, iw);
    var k = 0.45;
    var x, y, nx, ny, r, xu, yu, sx, sy, si, di;
    for (y = 0; y < iw; y++) {
      for (x = 0; x < iw; x++) {
        nx = (x / iw) * 2 - 1;
        ny = (y / iw) * 2 - 1;
        r = Math.sqrt(nx * nx + ny * ny);
        xu = nx;
        yu = ny;
        if (r > 0.001) {
          var f = Math.pow(r, 1.65) / r;
          xu = nx * f * (1 + k);
          yu = ny * f * (1 + k);
        }
        sx = Math.floor((xu * 0.5 + 0.5) * (iw - 1));
        sy = Math.floor((yu * 0.5 + 0.5) * (iw - 1));
        di = (y * iw + x) * 4;
        if (sx >= 0 && sy >= 0 && sx < iw && sy < iw && r < 1.05) {
          si = (sy * iw + sx) * 4;
          dst.data[di] = src.data[si];
          dst.data[di + 1] = src.data[si + 1];
          dst.data[di + 2] = src.data[si + 2];
          dst.data[di + 3] = 255;
        } else {
          dst.data[di + 3] = 0;
        }
      }
    }
    dctx.putImageData(dst, 0, 0);
    ctx.save();
    ctx.imageSmoothingEnabled = true;
    ctx.drawImage(dstC, cx - s / 2, cy - s / 2, s, s);
    ctx.restore();
  }

  function drawHand(ctx, x, y, dir, wave) {
    var col = hex(pal.hand, "#FFD100");
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(dir * 0.12 + wave);
    ctx.scale(dir * 2.6, 2.6);
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.strokeStyle = "#111";
    ctx.fillStyle = col;
    ctx.lineWidth = 8;
    ctx.beginPath();
    ctx.moveTo(0, 40);
    ctx.quadraticCurveTo(-10, 10, 8, -8);
    ctx.quadraticCurveTo(28, -18, 34, 8);
    ctx.quadraticCurveTo(38, 28, 18, 48);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    var i, ang;
    for (i = 0; i < 3; i++) {
      ang = -0.9 + i * 0.55 + wave * 0.4;
      ctx.beginPath();
      ctx.ellipse(Math.cos(ang) * 36, -28 + Math.sin(ang) * 10, 10, 22, ang, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawBubbleText(ctx, text, x, y, rot, scale, t) {
    var jx = Math.sin(t * 55 + x) * 2.2;
    var jy = Math.cos(t * 47 + y) * 1.6;
    ctx.save();
    ctx.translate(x + jx, y + jy);
    ctx.rotate(rot);
    ctx.scale(scale, scale);
    ctx.font = "900 " + Math.round(Math.min(W, H) * 0.085) + "px Comic Sans MS, Fredoka, system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.lineJoin = "round";
    ctx.miterLimit = 2;
    ctx.strokeStyle = hex(pal.stroke, "#000000");
    ctx.lineWidth = Math.max(10, Math.min(W, H) * 0.028);
    ctx.strokeText(text, 0, 0);
    ctx.fillStyle = hex(pal.text, "#ffffff");
    ctx.fillText(text, 0, 0);
    ctx.restore();
  }

  function drawKinetic(t) {
    var bg = hex(pal.bg, "#ffffff");
    mctx.fillStyle = bg;
    mctx.fillRect(0, 0, W, H);
    var cx = W * 0.5;
    var cy = H * 0.46;
    var size = Math.min(W, H) * 0.86;
    if (subjectImg && subjectImg.complete && subjectImg.naturalWidth > 0) {
      drawFisheyeImage(mctx, subjectImg, cx, cy, size);
    } else {
      drawFisheyeCat(mctx, cx, cy, size * 0.42, t);
    }
    mctx.save();
    mctx.strokeStyle = hex(pal.drip, "#80FFEA");
    mctx.lineWidth = 5;
    mctx.lineCap = "round";
    mctx.beginPath();
    mctx.moveTo(cx + 6, cy + size * 0.06);
    mctx.quadraticCurveTo(cx + 18, cy + size * 0.16, cx + 8, cy + size * 0.22 + Math.sin(t * 4) * 6);
    mctx.stroke();
    mctx.restore();
    var wave = Math.sin(t * 5.5) * 0.28;
    drawHand(mctx, W * 0.14, H * 0.9, 1, wave);
    drawHand(mctx, W * 0.86, H * 0.9, -1, -wave * 0.9);
    var cues = SPEC.cues || [];
    var i, cue, local, sc;
    for (i = 0; i < cues.length; i++) {
      cue = cues[i];
      if (t + 0.0001 < cue.t) continue;
      local = t - cue.t;
      sc = springScale(local);
      drawBubbleText(mctx, String(cue.text || ""), cue.x * W, cue.y * H, cue.rot || 0, sc, t);
    }
  }

  function pixelStage(t) {
    var dur = SPEC.duration_sec || 5;
    var u = t / dur;
    if (u < 0.22) return { id: "> SLOW", z: lerp(1.0, 1.35, u / 0.22), label: "CLOT" };
    if (u < 0.48) return { id: ">> MINUTES", z: lerp(1.35, 2.1, (u - 0.22) / 0.26), label: "PLATELETS" };
    if (u < 0.74) return { id: ">> HOURS", z: lerp(2.1, 2.8, (u - 0.48) / 0.26), label: "FIBROBLASTS" };
    return { id: ">> DAYS", z: lerp(2.8, 1.25, (u - 0.74) / 0.26), label: "MATRIX" };
  }

  function drawPixel(t, frame) {
    var iw = buf.width;
    var ih = buf.height;
    var st = pixelStage(t);
    var wx = iw * 0.5;
    var wy = ih * 0.48;
    var wound = lerp(38, 7, clamp(t / (SPEC.duration_sec || 5), 0, 1));
    var i, c, dx, dy, d, pull, j, c2, d2;
    if (!cells.length) initPixelCells();
    bctx.imageSmoothingEnabled = false;
    bctx.fillStyle = hex(pal.bg, "#0b1210");
    bctx.fillRect(0, 0, iw, ih);
    var gx, gy;
    bctx.fillStyle = hex(pal.tissue, "#2a4036");
    for (gy = 0; gy < ih; gy += 4) {
      for (gx = 0; gx < iw; gx += 4) {
        if (((gx + gy) / 4 + frame) % 7 === 0) {
          bctx.fillStyle = ((gx / 4 + gy / 4) % 2) ? "#24382f" : "#315246";
          bctx.fillRect(gx, gy, 4, 4);
        }
      }
    }
    bctx.fillStyle = hex(pal.wound, "#5a1424");
    bctx.fillRect(wx - wound, wy - wound * 0.7, wound * 2, wound * 1.4);
    bctx.fillStyle = "#2a0810";
    bctx.fillRect(wx - wound * 0.55, wy - wound * 0.4, wound * 1.1, wound * 0.8);
    for (i = 0; i < cells.length; i++) {
      c = cells[i];
      dx = wx - c.x;
      dy = wy - c.y;
      d = Math.sqrt(dx * dx + dy * dy) + 0.001;
      pull = (d > wound + 4) ? 0.045 : -0.02;
      c.vx += (dx / d) * pull + (rnd(frame + i) - 0.5) * 0.04;
      c.vy += (dy / d) * pull + (rnd(frame + i + 3) - 0.5) * 0.04;
      c.vx *= 0.92;
      c.vy *= 0.92;
      c.x += c.vx;
      c.y += c.vy;
    }
    bctx.strokeStyle = "rgba(255,200,120,0.55)";
    bctx.lineWidth = 1;
    for (i = 0; i < cells.length; i++) {
      c = cells[i];
      for (j = i + 1; j < cells.length; j++) {
        c2 = cells[j];
        d2 = Math.abs(c.x - c2.x) + Math.abs(c.y - c2.y);
        if (d2 < 18) {
          bctx.beginPath();
          bctx.moveTo(c.x | 0, c.y | 0);
          bctx.lineTo(c2.x | 0, c2.y | 0);
          bctx.stroke();
        }
      }
    }
    for (i = 0; i < cells.length; i++) {
      c = cells[i];
      bctx.fillStyle = c.kind ? hex(pal.cell, "#ff6b8a") : "#ffe8c8";
      bctx.fillRect((c.x | 0), (c.y | 0), 3, 3);
    }
    var z = st.z;
    var sw = iw / z;
    var sh = ih / z;
    var sx = wx - sw / 2;
    var sy = wy - sh / 2;
    mctx.imageSmoothingEnabled = false;
    mctx.fillStyle = "#050705";
    mctx.fillRect(0, 0, W, H);
    mctx.drawImage(buf, sx, sy, sw, sh, 0, 0, W, H);
    mctx.fillStyle = hex(pal.hud, "#7CFF6B");
    mctx.font = "700 " + Math.round(H * 0.038) + "px ui-monospace, SFMono-Regular, Menlo, monospace";
    mctx.textAlign = "left";
    mctx.fillText(st.id, W * 0.06, H * 0.08);
    mctx.font = "500 " + Math.round(H * 0.022) + "px ui-monospace, Menlo, monospace";
    mctx.fillStyle = "#9dffb0";
    mctx.fillText("t=" + t.toFixed(2) + "s  z=" + z.toFixed(2) + "x", W * 0.06, H * 0.115);
    var ax = W * 0.72;
    var ay = H * 0.38;
    mctx.strokeStyle = hex(pal.callout, "#ffe066");
    mctx.lineWidth = 3;
    mctx.beginPath();
    mctx.moveTo(W * 0.5, H * 0.48);
    mctx.lineTo(ax, ay);
    mctx.stroke();
    mctx.fillStyle = hex(pal.callout, "#ffe066");
    mctx.font = "700 " + Math.round(H * 0.028) + "px ui-monospace, Menlo, monospace";
    mctx.fillText(st.label, ax - 8, ay - 10);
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
    var m = new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]);
    m[12] = x; m[13] = y; m[14] = z;
    return m;
  }
  function matRotY(a) {
    var c = Math.cos(a), s = Math.sin(a);
    return new Float32Array([c,0,s,0, 0,1,0,0, -s,0,c,0, 0,0,0,1]);
  }
  function matRotX(a) {
    var c = Math.cos(a), s = Math.sin(a);
    return new Float32Array([1,0,0,0, 0,c,-s,0, 0,s,c,0, 0,0,0,1]);
  }

  function pushBox(arr, col, x, y, z, sx, sy, sz) {
    var hx = sx / 2, hy = sy / 2, hz = sz / 2;
    var v = [
      [x-hx,y-hy,z-hz],[x+hx,y-hy,z-hz],[x+hx,y+hy,z-hz],[x-hx,y+hy,z-hz],
      [x-hx,y-hy,z+hz],[x+hx,y-hy,z+hz],[x+hx,y+hy,z+hz],[x-hx,y+hy,z+hz]
    ];
    var f = [[0,1,2,3],[4,5,6,7],[0,4,7,3],[1,5,6,2],[3,2,6,7],[0,1,5,4]];
    var i, a, b, c, d, shade, k;
    for (i = 0; i < 6; i++) {
      shade = 0.72 + (i % 3) * 0.09;
      a = v[f[i][0]]; b = v[f[i][1]]; c = v[f[i][2]]; d = v[f[i][3]];
      for (k = 0; k < 3; k++) {
        var p = k === 0 ? a : k === 1 ? b : c;
        arr.push(p[0], p[1], p[2], col[0]*shade, col[1]*shade, col[2]*shade);
      }
      for (k = 0; k < 3; k++) {
        p = k === 0 ? a : k === 1 ? c : d;
        arr.push(p[0], p[1], p[2], col[0]*shade, col[1]*shade, col[2]*shade);
      }
    }
  }

  function catMesh(t) {
    var arr = [];
    var sway = Math.sin(t * 3.4) * 0.38;
    var fur = [0.91, 0.55, 0.27];
    var hat = [0.84, 0.1, 0.1];
    var white = [0.98, 0.98, 0.98];
    var cane = [0.95, 0.2, 0.22];
    pushBox(arr, fur, sway * 0.05, 0.05, 0, 0.55, 0.5, 0.42);
    pushBox(arr, fur, sway * 0.08, 0.48, 0.02, 0.42, 0.38, 0.4);
    pushBox(arr, fur, -0.22 + sway * 0.08, 0.72, 0.05, 0.12, 0.16, 0.1);
    pushBox(arr, fur, 0.22 + sway * 0.08, 0.72, 0.05, 0.12, 0.16, 0.1);
    pushBox(arr, [0.95,0.75,0.7], 0 + sway * 0.08, 0.42, 0.2, 0.16, 0.1, 0.08);
    pushBox(arr, fur, -0.18, -0.28, 0.05, 0.12, 0.32, 0.12);
    pushBox(arr, fur, 0.18, -0.28, 0.05, 0.12, 0.32, 0.12);
    pushBox(arr, fur, -0.22 + sway, -0.05, 0.12, 0.12, 0.28, 0.12);
    pushBox(arr, cane, 0.34 + sway, 0.02, 0.18, 0.06, 0.55, 0.06);
    pushBox(arr, cane, 0.28 + sway, 0.28, 0.18, 0.22, 0.06, 0.06);
    pushBox(arr, hat, sway * 0.08, 0.72, 0.0, 0.46, 0.1, 0.46);
    pushBox(arr, hat, sway * 0.1, 0.92, -0.02, 0.22, 0.28, 0.22);
    pushBox(arr, white, sway * 0.12, 1.06, 0.08, 0.1, 0.1, 0.1);
    pushBox(arr, fur, -0.02 - sway * 0.3, -0.02, -0.28, 0.1, 0.1, 0.34);
    return arr;
  }

  function initGL() {
    var gl = buf.getContext("webgl", { antialias: false, alpha: false, preserveDrawingBuffer: true });
    if (!gl) return null;
    var vs = gl.createShader(gl.VERTEX_SHADER);
    gl.shaderSource(vs, "attribute vec3 aP;attribute vec3 aC;uniform mat4 uM;varying vec3 vC;void main(){gl_Position=uM*vec4(aP,1.0);vC=aC;gl_PointSize=3.0;}");
    gl.compileShader(vs);
    var fs = gl.createShader(gl.FRAGMENT_SHADER);
    gl.shaderSource(fs, "precision mediump float;varying vec3 vC;void main(){gl_FragColor=vec4(vC,1.0);}");
    gl.compileShader(fs);
    var prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return null;
    return { gl: gl, prog: prog, aP: gl.getAttribLocation(prog, "aP"), aC: gl.getAttribLocation(prog, "aC"), uM: gl.getUniformLocation(prog, "uM") };
  }

  function drawGL(t) {
    if (!glState) return false;
    var gl = glState.gl;
    var iw = buf.width, ih = buf.height;
    gl.viewport(0, 0, iw, ih);
    var skyTop = pal.sky_top || "#3a6fd8";
    function parseCol(h) {
      h = (h || "#000").replace("#", "");
      return [parseInt(h.slice(0, 2), 16) / 255, parseInt(h.slice(2, 4), 16) / 255, parseInt(h.slice(4, 6), 16) / 255];
    }
    var top = parseCol(skyTop);
    gl.clearColor(top[0], top[1], top[2], 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST);
    gl.useProgram(glState.prog);
    var mesh = catMesh(t);
    var ground = [];
    var x, z, hgt, col;
    for (z = -3; z <= 3; z++) {
      for (x = -3; x <= 3; x++) {
        hgt = -0.55 + Math.sin(x * 1.3 + z * 0.9 + t * 1.4) * 0.07;
        col = ((x + z) & 1) ? [0.86, 0.93, 1.0] : [0.95, 0.98, 1.0];
        pushBox(ground, col, x * 0.7, hgt, z * 0.7, 0.7, 0.12, 0.7);
      }
    }
    var sun = [];
    pushBox(sun, [1, 0.96, 0.64], 1.6, 1.5, -2.2, 0.45, 0.45, 0.08);
    var verts = ground.concat(sun, mesh);
    var bufv = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, bufv);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(verts), gl.DYNAMIC_DRAW);
    gl.enableVertexAttribArray(glState.aP);
    gl.vertexAttribPointer(glState.aP, 3, gl.FLOAT, false, 24, 0);
    gl.enableVertexAttribArray(glState.aC);
    gl.vertexAttribPointer(glState.aC, 3, gl.FLOAT, false, 24, 12);
    var yaw = 0.38 + Math.sin(t * 0.9) * 0.16;
    var mvp = matMul(
      matPersp(0.9, iw / ih, 0.1, 20),
      matMul(
        matTrans(Math.sin(t * 0.7) * 0.06, -0.18 + Math.sin(t * 1.15) * 0.05, -3.35),
        matMul(matRotX(-0.18), matRotY(yaw))
      )
    );
    gl.uniformMatrix4fv(glState.uM, false, mvp);
    gl.drawArrays(gl.TRIANGLES, 0, verts.length / 6);
    gl.deleteBuffer(bufv);
    return true;
  }

  function project(x, y, z, iw, ih, yaw) {
    var c = Math.cos(yaw || 0), s0 = Math.sin(yaw || 0);
    var xr = x * c + z * s0;
    var zr = -x * s0 + z * c;
    var f = 1.7;
    var s = f / (f + zr);
    return [iw * 0.5 + xr * s * iw * 0.42, ih * 0.58 - y * s * iw * 0.42, zr];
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
    var iw = buf.width, ih = buf.height;
    var g = bctx.createLinearGradient(0, 0, 0, ih);
    g.addColorStop(0, hex(pal.sky_top, "#3a6fd8"));
    g.addColorStop(1, hex(pal.sky_bot, "#9ec7ff"));
    bctx.fillStyle = g;
    bctx.fillRect(0, 0, iw, ih);
    bctx.fillStyle = hex(pal.sun, "#FFF4A3");
    bctx.fillRect(iw * 0.72, ih * 0.1, 28, 28);
    var yaw = 0.38 + Math.sin(t * 0.9) * 0.16;
    var x, z, p0, p1, p2, p3, h0, h1, h2, h3;
    for (z = 6; z >= -1; z--) {
      for (x = -5; x <= 5; x++) {
        h0 = -0.55 + Math.sin(x * 1.1 + z + t * 1.4) * 0.08;
        h1 = -0.55 + Math.sin((x + 1) * 1.1 + z + t * 1.4) * 0.08;
        h2 = -0.55 + Math.sin((x + 1) * 1.1 + (z + 1) + t * 1.4) * 0.08;
        h3 = -0.55 + Math.sin(x * 1.1 + (z + 1) + t * 1.4) * 0.08;
        p0 = project(x * 0.55, h0, 1.2 + z * 0.45, iw, ih, yaw);
        p1 = project((x + 1) * 0.55, h1, 1.2 + z * 0.45, iw, ih, yaw);
        p2 = project((x + 1) * 0.55, h2, 1.2 + (z + 1) * 0.45, iw, ih, yaw);
        p3 = project(x * 0.55, h3, 1.2 + (z + 1) * 0.45, iw, ih, yaw);
        drawTri(bctx, p0, p1, p2, ((x + z) & 1) ? "#d9ecff" : "#f4fbff");
        drawTri(bctx, p0, p2, p3, ((x + z) & 1) ? "#cfe4fb" : "#eef7ff");
      }
    }
    var mesh = catMesh(t);
    var tris = [];
    var i, ax, ay, az, bx, by, bz, cx, cy, cz, avgz;
    for (i = 0; i < mesh.length; i += 18) {
      ax = mesh[i]; ay = mesh[i + 1]; az = mesh[i + 2] + 1.6;
      bx = mesh[i + 6]; by = mesh[i + 7]; bz = mesh[i + 8] + 1.6;
      cx = mesh[i + 12]; cy = mesh[i + 13]; cz = mesh[i + 14] + 1.6;
      avgz = (az + bz + cz) / 3;
      tris.push({
        z: avgz,
        a: project(ax, ay, az, iw, ih, yaw),
        b: project(bx, by, bz, iw, ih, yaw),
        c: project(cx, cy, cz, iw, ih, yaw),
        col: "rgb(" + Math.round(mesh[i + 3] * 255) + "," + Math.round(mesh[i + 4] * 255) + "," + Math.round(mesh[i + 5] * 255) + ")"
      });
    }
    tris.sort(function (p, q) { return q.z - p.z; });
    for (i = 0; i < tris.length; i++) drawTri(bctx, tris[i].a, tris[i].b, tris[i].c, tris[i].col);
  }

  function drawSnow(t) {
    if (!snow.length) initSnow();
    var i, s, y, x;
    mctx.fillStyle = hex(pal.snow, "#ffffff");
    for (i = 0; i < snow.length; i++) {
      s = snow[i];
      y = ((s.y + t * s.sp) % 1);
      x = (s.x * W + Math.sin(t * 0.7 + i) * 8);
      mctx.fillRect(x, y * H, s.s + 2, s.s + 2);
    }
  }

  function drawRetro(t) {
    var used = false;
    if (glState === null) glState = initGL() || false;
    if (glState) used = drawGL(t);
    if (!used) drawRetro2d(t);
    mctx.imageSmoothingEnabled = false;
    mctx.drawImage(buf, 0, 0, W, H);
    drawSnow(t);
  }

  window.__loadGLB = function (url) {
    if (typeof window.THREE === "undefined" || !window.THREE.GLTFLoader) return null;
    var loader = new window.THREE.GLTFLoader();
    loader.load(url, function () {});
    return true;
  };
  if (SPEC.mesh_url) window.__loadGLB(SPEC.mesh_url);

  window.__renderFrame = function (frame, fps) {
    var f = Math.max(0, frame | 0);
    var t = f / Math.max(1, fps || 30);
    mctx.setTransform(1, 0, 0, 1, 0, 0);
    bctx.setTransform(1, 0, 0, 1, 0, 0);
    var eng = SPEC.engine || "kinetic_meme_2d";
    if (eng === "pixel_sim_explainer") drawPixel(t, f);
    else if (eng === "threejs_retro_3d") drawRetro(t);
    else drawKinetic(t);
    return true;
  };
})();
