/* Su yüzeyi: iki tamponlu dalga denklemi + kırılma.
 *
 * Bir "doku" (degrade, başlık, akan log satırları) ekran dışı bir tuvale çizilir. Her karede
 * yüzeyin eğimi hesaplanır; her piksel, dokunun eğim kadar kaydırılmış yerinden örneklenir ve
 * eğime göre aydınlatılır. Sonuç: imlecin altında dokunun kendisi su gibi bükülür.
 *
 * Maliyeti sınırlamak için simülasyon en fazla ~260 bin hücreyle çalışır ve görünür tuvale
 * yumuşatılarak büyütülür. Sekme gizliyken ya da alan ekranda değilken durur; "hareketi azalt"
 * açıksa yalnızca durağan doku çizilir.
 */

import { currentTheme, el, reducedMotion } from "./core.js";

const MAX_CELLS = 260_000;
const DAMP = 0.982;
const REFRACT = 0.028;
const LIGHT = 0.16;

export function createWater(canvas, paintTexture, { ambient = true, opening = true } = {}) {
  const host = canvas.parentElement;
  const ctx = canvas.getContext("2d");
  let cssW = 0;
  let cssH = 0;
  let scale = 1;
  let W = 0;
  let H = 0;
  let cur = new Float32Array(0);
  let prev = new Float32Array(0);
  let tex = null; // dokunun pikselleri
  let out = null; // çıktı ImageData
  let outCanvas = null;
  let outCtx = null;
  let running = false;
  let visible = true;
  let lastX = -1;
  let lastY = -1;
  let ambientTimer = null;

  function build() {
    const box = host.getBoundingClientRect();
    cssW = Math.max(1, Math.round(box.width));
    cssH = Math.max(1, Math.round(box.height));
    const dpr = Math.min(devicePixelRatio || 1, 2);
    canvas.width = Math.round(cssW * dpr);
    canvas.height = Math.round(cssH * dpr);
    scale = Math.max(1, Math.sqrt((cssW * cssH) / MAX_CELLS));
    W = Math.ceil(cssW / scale);
    H = Math.ceil(cssH / scale);
    cur = new Float32Array(W * H);
    prev = new Float32Array(W * H);
    outCanvas = document.createElement("canvas");
    outCanvas.width = W;
    outCanvas.height = H;
    outCtx = outCanvas.getContext("2d");
    out = outCtx.createImageData(W, H);
    repaint();
  }

  /** Dokuyu yeniden çizer (tema değişince, boyut değişince). */
  function repaint() {
    const t = document.createElement("canvas");
    t.width = W;
    t.height = H;
    const tctx = t.getContext("2d");
    tctx.scale(W / cssW, H / cssH);
    paintTexture(tctx, cssW, cssH);
    tex = tctx.getImageData(0, 0, W, H).data;
    drawStill();
  }

  function present() {
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(outCanvas, 0, 0, canvas.width, canvas.height);
  }

  function drawStill() {
    out.data.set(tex);
    outCtx.putImageData(out, 0, 0);
    present();
  }

  function drop(px, py, strength, radius) {
    const cx = Math.round(px / scale);
    const cy = Math.round(py / scale);
    const r = Math.max(2, Math.round(radius / scale));
    for (let y = -r; y <= r; y++) {
      for (let x = -r; x <= r; x++) {
        const d = Math.sqrt(x * x + y * y);
        if (d > r) continue;
        const gx = cx + x;
        const gy = cy + y;
        if (gx < 1 || gy < 1 || gx >= W - 1 || gy >= H - 1) continue;
        // Kosinüs düşüşü: keskin kenarlı "kare" dalga yerine yuvarlak damla.
        cur[gy * W + gx] += strength * (0.5 + 0.5 * Math.cos((Math.PI * d) / r));
      }
    }
    wake();
  }

  function wake() {
    if (running || reducedMotion.matches || !visible || document.hidden) return;
    running = true;
    requestAnimationFrame(frame);
  }

  function frame() {
    if (!visible || document.hidden) {
      running = false;
      return;
    }
    let energy = 0;
    for (let y = 1; y < H - 1; y++) {
      const row = y * W;
      for (let x = 1; x < W - 1; x++) {
        const i = row + x;
        const v = ((cur[i - 1] + cur[i + 1] + cur[i - W] + cur[i + W]) * 0.5 - prev[i]) * DAMP;
        prev[i] = v;
        energy += v < 0 ? -v : v;
      }
    }
    const swap = cur;
    cur = prev;
    prev = swap;

    const o = out.data;
    for (let y = 1; y < H - 1; y++) {
      const row = y * W;
      for (let x = 1; x < W - 1; x++) {
        const i = row + x;
        const dx = cur[i - 1] - cur[i + 1];
        const dy = cur[i - W] - cur[i + W];
        let sx = x + Math.round(dx * REFRACT);
        let sy = y + Math.round(dy * REFRACT);
        if (sx < 0) sx = 0;
        else if (sx >= W) sx = W - 1;
        if (sy < 0) sy = 0;
        else if (sy >= H) sy = H - 1;
        const j = (sy * W + sx) * 4;
        let shade = (dx - dy) * LIGHT;
        if (shade > 70) shade = 70;
        else if (shade < -70) shade = -70;
        const k = i * 4;
        o[k] = tex[j] + shade;
        o[k + 1] = tex[j + 1] + shade;
        o[k + 2] = tex[j + 2] + shade;
        o[k + 3] = 255;
      }
    }
    outCtx.putImageData(out, 0, 0);
    present();

    if (energy > W * H * 0.002) requestAnimationFrame(frame);
    else {
      running = false;
      cur.fill(0);
      prev.fill(0);
      drawStill();
    }
  }

  // --- etkileşim -------------------------------------------------------------------------------
  function local(ev) {
    const box = host.getBoundingClientRect();
    return [ev.clientX - box.left, ev.clientY - box.top];
  }

  host.addEventListener("pointermove", (ev) => {
    if (ev.pointerType === "touch") return;
    const [x, y] = local(ev);
    if (lastX < 0) {
      lastX = x;
      lastY = y;
    }
    const dist = Math.hypot(x - lastX, y - lastY);
    // Hızlı hareket daha güçlü iz bırakır; aradaki noktalar doldurulur ki iz kopmasın.
    const steps = Math.min(Math.max(1, Math.ceil(dist / 10)), 10);
    const strength = Math.min(60 + dist * 6, 260) / steps;
    for (let s = 1; s <= steps; s++) {
      const t = s / steps;
      drop(lastX + (x - lastX) * t, lastY + (y - lastY) * t, strength, 14);
    }
    lastX = x;
    lastY = y;
  });
  host.addEventListener("pointerleave", () => {
    lastX = -1;
  });
  host.addEventListener("pointerdown", (ev) => {
    const [x, y] = local(ev);
    drop(x, y, 900, 26);
  });

  function scheduleAmbient() {
    clearTimeout(ambientTimer);
    if (!ambient) return;
    ambientTimer = setTimeout(() => {
      if (visible && !document.hidden && !reducedMotion.matches) {
        drop(Math.random() * cssW, Math.random() * cssH, 260 + Math.random() * 260, 10 + Math.random() * 10);
      }
      scheduleAmbient();
    }, 900 + Math.random() * 1400);
  }

  new IntersectionObserver((entries) => {
    visible = entries[0].isIntersecting;
    if (visible) wake();
  }).observe(host);
  document.addEventListener("visibilitychange", wake);
  reducedMotion.addEventListener("change", () => {
    if (reducedMotion.matches) {
      cur.fill(0);
      prev.fill(0);
      drawStill();
    }
  });
  document.addEventListener("themechange", () => repaint());
  let resizeTimer = null;
  new ResizeObserver(() => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(build, 120);
  }).observe(host);

  build();
  scheduleAmbient();
  // Açılışta yüzeye düşen birkaç damla: alanın su olduğu ilk bakışta anlaşılsın.
  if (opening && !reducedMotion.matches) {
    [[0.3, 0.45, 700], [0.62, 0.35, 520], [0.48, 0.7, 600]].forEach(([fx, fy, s], i) => {
      setTimeout(() => drop(cssW * fx, cssH * fy, s, 22), 250 + i * 380);
    });
  }
  return { repaint, drop };
}

// --- Suyun altındaki doku -------------------------------------------------------------------------
const LOG_LINES = [
  "INFO  payment-api     payment captured  order_id=1042",
  "WARN  legacy-billing  invoice 4226 generated late",
  "INFO  edge-routers    neighbor 10.0.0.4 keepalive",
  "ERROR payment-api     card ************1111 declined",
  "INFO  payment-api     3DS challenge completed",
  "INFO  auth-service    login ok user=****@example.com",
  "WARN  edge-routers    BGP hold timer 87% elapsed",
  "INFO  legacy-billing  invoice 9172 generated",
  "DEBUG payment-api     retry budget 4/5",
  "INFO  payment-api     refund issued  amount=****",
  "ERROR edge-routers    link eth2 flapped",
  "INFO  auth-service    token rotated  token=********",
];

// Sabit tohumlu rastgele: doku her çizimde aynı görünür.
function seeded(seed) {
  let s = seed;
  return () => {
    s = (s * 1664525 + 1013904223) % 4294967296;
    return s / 4294967296;
  };
}

/**
 * Havuz dokusu: degrade derinlik, kostik benekler, akan log satırları ve suyun içinde duran başlık.
 * ``titleSize(w, h)`` başlık yüksekliğini, ``titleY`` başlığın dikey konumunu (0–1) verir.
 */
export function poolTexture({ title, subtitle, titleSize = (w) => Math.max(52, Math.min(118, w * 0.095)), titleY = 0.36 }) {
  return (ctx, w, h) => paintPool(ctx, w, h, title, subtitle, titleSize(w, h), titleY);
}

function paintPool(ctx, w, h, titleText, subtitleText, size, titleY) {
  const dark = currentTheme() === "dark";
  const bg = ctx.createLinearGradient(0, 0, w, h);
  if (dark) {
    bg.addColorStop(0, "#031726");
    bg.addColorStop(0.55, "#06324a");
    bg.addColorStop(1, "#0a2a4d");
  } else {
    bg.addColorStop(0, "#e3f4ff");
    bg.addColorStop(0.55, "#bfe6f8");
    bg.addColorStop(1, "#c9d8ff");
  }
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, w, h);

  // Derinlikten gelen yumuşak ışıklar.
  const glow = (x, y, r, color) => {
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, color);
    g.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
  };
  glow(w * 0.82, h * 0.2, w * 0.45, dark ? "rgba(79,179,255,0.28)" : "rgba(255,255,255,0.75)");
  glow(w * 0.15, h * 0.95, w * 0.4, dark ? "rgba(124,92,255,0.22)" : "rgba(124,92,255,0.16)");
  glow(w * 0.55, h * 0.6, w * 0.3, dark ? "rgba(0,200,170,0.12)" : "rgba(0,170,200,0.12)");

  // Kostik benekler: suyun dibindeki ışık ağı hissi.
  const rnd = seeded(42);
  const spots = Math.round((w * h) / 9000);
  for (let i = 0; i < spots; i++) {
    const x = rnd() * w;
    const y = rnd() * h;
    const r = 4 + rnd() * 16;
    ctx.beginPath();
    ctx.ellipse(x, y, r * (1.2 + rnd()), r, rnd() * Math.PI, 0, Math.PI * 2);
    ctx.fillStyle = dark ? "rgba(140,210,255," + (0.025 + rnd() * 0.05) + ")" : "rgba(255,255,255," + (0.05 + rnd() * 0.09) + ")";
    ctx.fill();
  }

  // Akan log satırları: kırılma onları büktüğünde suyun hareketi okunur.
  ctx.font = "13px ui-monospace, 'Cascadia Code', Consolas, monospace";
  ctx.textBaseline = "middle";
  const lineH = 24;
  let row = 0;
  for (let y = 18; y < h; y += lineH, row++) {
    const offset = (row * 137) % 260;
    let x = -offset;
    let k = row;
    while (x < w) {
      const text = LOG_LINES[k % LOG_LINES.length];
      const isErr = text.startsWith("ERROR");
      ctx.fillStyle = dark
        ? (isErr ? "rgba(255,140,150,0.30)" : "rgba(190,225,255,0.16)")
        : (isErr ? "rgba(180,35,36,0.2)" : "rgba(10,40,80,0.11)");
      ctx.fillText(text, x, y);
      x += ctx.measureText(text).width + 48;
      k += 5;
    }
  }

  // Başlık: dokunun parçası, bu yüzden o da suyla birlikte bükülür.
  const tx = Math.max(28, w * 0.06);
  const ty = h * titleY;
  // Başlığın arkasında yumuşak bir aydınlık alan: log satırlarının arasında okunur kalsın.
  const halo = ctx.createRadialGradient(tx + size * 2, ty - size * 0.2, 0, tx + size * 2, ty - size * 0.2, size * 3.6);
  halo.addColorStop(0, dark ? "rgba(3,23,38,0.85)" : "rgba(235,247,255,0.9)");
  halo.addColorStop(1, dark ? "rgba(3,23,38,0)" : "rgba(235,247,255,0)");
  ctx.fillStyle = halo;
  ctx.fillRect(0, 0, w, h);
  ctx.textBaseline = "alphabetic";
  ctx.font = (size > 60 ? "800 " : "750 ") + size + "px system-ui, 'Segoe UI', sans-serif";
  const ink = ctx.createLinearGradient(tx, ty - size, tx + size * 4.2, ty);
  if (dark) {
    ink.addColorStop(0, "#ffffff");
    ink.addColorStop(1, "#9fd8ff");
  } else {
    ink.addColorStop(0, "#08223d");
    ink.addColorStop(1, "#2b5fb8");
  }
  ctx.shadowColor = dark ? "rgba(0,0,0,0.35)" : "rgba(255,255,255,0.6)";
  ctx.shadowBlur = 18;
  ctx.fillStyle = ink;
  ctx.fillText(titleText, tx, ty);
  ctx.shadowBlur = 0;
  ctx.font = "500 " + Math.max(14, Math.min(22, size * 0.3)) + "px system-ui, 'Segoe UI', sans-serif";
  ctx.fillStyle = dark ? "rgba(225,240,255,0.88)" : "rgba(8,34,61,0.82)";
  if (subtitleText) ctx.fillText(subtitleText, tx + 2, ty + Math.max(24, size * 0.62));

  // Havuz kenarı: köşelerde hafif gölge.
  const vignette = ctx.createRadialGradient(w / 2, h / 2, Math.min(w, h) * 0.35, w / 2, h / 2, Math.max(w, h) * 0.75);
  vignette.addColorStop(0, "rgba(0,0,0,0)");
  vignette.addColorStop(1, dark ? "rgba(0,0,0,0.45)" : "rgba(20,60,110,0.16)");
  ctx.fillStyle = vignette;
  ctx.fillRect(0, 0, w, h);
}

/**
 * Modül sayfalarının başlığı: ince bir su şeridi. Başlık suyun içine çizilir ve dalgayla bükülür;
 * ekran okuyucular için aynı başlık görünmez bir <h1> olarak da durur.
 */
export function pageBanner(title, subtitle, aside) {
  const canvas = el("canvas", { class: "water", "aria-hidden": "true" });
  const banner = el("header", { class: "page-water" }, [
    canvas,
    el("h1", { class: "sr-only", text: title }),
    el("p", { class: "sr-only", text: subtitle }),
    aside ? el("div", { class: "page-water-aside" }, aside) : null,
  ]);
  requestAnimationFrame(() =>
    createWater(canvas, poolTexture({ title, subtitle, titleSize: (w, h) => Math.max(28, Math.min(46, h * 0.27)), titleY: 0.5 }), { ambient: true, opening: false })
  );
  return banner;
}
