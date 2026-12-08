/* Sismograf şeridi: saniyelik işleme hızını soldan sağa kayan bir iz olarak çizer.
   İğne sağ kenarda durur, kâğıt sola akar; anomaliler izin üstüne düşen damlalarla işaretlenir. */

import { hideTooltip, nf, reducedMotion, showTooltip } from "./core.js";

const WINDOW = 120; // görünen saniye
const DELAY = 3.5; // veri 3 sn'de bir gelir; kalem hep elindeki verinin içinde kalsın
const SEV_COLOR = { CRITICAL: "--status-critical", WARNING: "--status-warning", INFO: "--axis" };
const clock = new Intl.DateTimeFormat("tr-TR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const SEV_LABEL = { CRITICAL: "Kritik", WARNING: "Uyarı", INFO: "Bilgi" };

export function createSeismograph(canvas, { onMarkClick } = {}) {
  const ctx = canvas.getContext("2d");
  let points = []; // {t, v}
  let marks = new Map(); // id → {t, severity, kind, source}
  let offset = 0; // sunucu saati − tarayıcı saati (sn)
  let scaleMax = 10;
  let colors = null;
  let w = 0, h = 0, dpr = 1;
  let visible = true;
  let raf = 0;
  let hitMarks = [];

  const readColors = () => {
    const cs = getComputedStyle(canvas);
    const v = (n) => cs.getPropertyValue(n).trim();
    colors = {
      ink: v("--series-1") || "#257de0",
      grid: v("--grid"),
      axis: v("--axis"),
      text: v("--text-secondary"),
      primary: v("--text-primary"),
      sev: Object.fromEntries(Object.entries(SEV_COLOR).map(([k, n]) => [k, v(n)])),
    };
  };

  const resize = () => {
    dpr = Math.min(2, devicePixelRatio || 1);
    w = canvas.clientWidth;
    h = canvas.clientHeight;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    draw();
  };

  const PAD = { l: 34, r: 74, t: 22, b: 20 };
  const now = () => Date.now() / 1000 + offset - DELAY;

  // t anındaki değer: iki örnek arasında doğrusal geçiş, böylece kalem pürüzsüz ilerler.
  const valueAt = (t) => {
    for (let i = points.length - 1; i > 0; i--) {
      const a = points[i - 1], b = points[i];
      if (a.t <= t && t <= b.t) return a.v + ((b.v - a.v) * (t - a.t)) / (b.t - a.t || 1);
    }
    return points.length ? points[points.length - 1].v : 0;
  };

  function draw() {
    if (!w || !h) return;
    if (!colors) readColors();
    const end = now();
    const start = end - WINDOW;
    const pw = w - PAD.l - PAD.r;
    const ph = h - PAD.t - PAD.b;
    const x = (t) => PAD.l + ((t - start) / WINDOW) * pw;
    const y = (v) => PAD.t + ph - (v / scaleMax) * ph;

    // Ölçek: görünen tepe noktasına yavaşça yaklaşır, sıçramaz.
    let peak = 1;
    for (const p of points) if (p.t >= start) peak = Math.max(peak, p.v);
    const target = Math.max(5, Math.ceil((peak * 1.3) / 5) * 5);
    scaleMax += (target - scaleMax) * 0.06;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    // Kâğıt: her 10 saniyede bir dikey çizgi, kâğıtla birlikte akar.
    ctx.lineWidth = 1;
    ctx.strokeStyle = colors.grid;
    ctx.font = "10px ui-monospace, Consolas, monospace";
    ctx.fillStyle = colors.text;
    ctx.textBaseline = "alphabetic";
    for (let t = Math.ceil(start / 10) * 10; t <= end; t += 10) {
      const gx = Math.round(x(t)) + 0.5;
      ctx.globalAlpha = t % 60 === 0 ? 1 : 0.55;
      ctx.beginPath(); ctx.moveTo(gx, PAD.t); ctx.lineTo(gx, PAD.t + ph); ctx.stroke();
      if (t % 30 === 0 && x(t) < PAD.l + pw - 60) ctx.fillText(clock.format(new Date((t - offset) * 1000)), gx + 4, h - 6);
    }
    ctx.globalAlpha = 1;
    // Taban ve tepe çizgisi + değerleri (tek eksen, sol).
    ctx.strokeStyle = colors.axis;
    ctx.beginPath(); ctx.moveTo(PAD.l, PAD.t + ph + 0.5); ctx.lineTo(PAD.l + pw, PAD.t + ph + 0.5); ctx.stroke();
    ctx.textAlign = "right";
    ctx.fillText("0", PAD.l - 8, PAD.t + ph + 3);
    ctx.fillText(nf.format(Math.round(scaleMax)), PAD.l - 8, PAD.t + 4);
    ctx.textAlign = "left";

    // İz.
    const vis = points.filter((p) => p.t >= start - 1 && p.t <= end);
    const penV = valueAt(end);
    ctx.save();
    ctx.beginPath(); ctx.rect(PAD.l, 0, pw, h); ctx.clip();
    ctx.strokeStyle = colors.ink;
    ctx.lineWidth = 2;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.beginPath();
    vis.forEach((p, i) => (i ? ctx.lineTo(x(p.t), y(p.v)) : ctx.moveTo(x(p.t), y(p.v))));
    if (vis.length) ctx.lineTo(x(end), y(penV));
    ctx.stroke();

    // Anomali damlaları: tespit anında, izin üstünde asılı.
    hitMarks = [];
    for (const [id, m] of marks) {
      if (m.t < start || m.t > end) continue;
      const mx = x(m.t);
      const my = Math.max(PAD.t + 2, y(valueAt(m.t)) - 16);
      ctx.strokeStyle = colors.axis;
      ctx.lineWidth = 1;
      ctx.setLineDash([2, 3]);
      ctx.beginPath(); ctx.moveTo(mx, my + 6); ctx.lineTo(mx, PAD.t + ph); ctx.stroke();
      ctx.setLineDash([]);
      drop(mx, my, colors.sev[m.severity] || colors.axis);
      hitMarks.push({ id, x: mx, y: my, m });
    }
    ctx.restore();

    // İğne ve kalem.
    const nx = PAD.l + pw;
    const py = y(penV);
    ctx.strokeStyle = colors.primary;
    ctx.globalAlpha = 0.25;
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(nx + 0.5, PAD.t - 8); ctx.lineTo(nx + 0.5, PAD.t + ph); ctx.stroke();
    ctx.globalAlpha = 1;
    ctx.fillStyle = colors.ink;
    ctx.beginPath(); ctx.arc(nx, py, 4.5, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = colors.ink;
    ctx.globalAlpha = 0.25;
    ctx.lineWidth = 6;
    ctx.beginPath(); ctx.arc(nx, py, 7, 0, Math.PI * 2); ctx.stroke();
    ctx.globalAlpha = 1;
    // Kalemin yanındaki anlık değer.
    ctx.fillStyle = colors.primary;
    ctx.font = "600 15px ui-monospace, Consolas, monospace";
    ctx.fillText(nf.format(penV), nx + 12, Math.min(Math.max(py + 5, PAD.t + 10), PAD.t + ph));
    ctx.font = "10px ui-monospace, Consolas, monospace";
    ctx.fillStyle = colors.text;
    ctx.fillText("olay/sn", nx + 12, Math.min(Math.max(py + 19, PAD.t + 24), PAD.t + ph + 14));
  }

  // Damla: ucu yukarıda, gövdesi aşağıda; çevresinde yüzeyle ayrım için ince halka.
  function drop(cx, cy, color) {
    ctx.beginPath();
    ctx.moveTo(cx, cy - 9);
    ctx.bezierCurveTo(cx + 2, cy - 5, cx + 6, cy - 1, cx + 6, cy + 2.5);
    ctx.arc(cx, cy + 2.5, 6, 0, Math.PI, false);
    ctx.bezierCurveTo(cx - 6, cy - 1, cx - 2, cy - 5, cx, cy - 9);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = getComputedStyle(canvas).getPropertyValue("--seismo-ring").trim() || "#fff";
    ctx.stroke();
  }

  const loop = () => {
    raf = 0;
    draw();
    if (visible && !document.hidden && !reducedMotion.matches) raf = requestAnimationFrame(loop);
  };
  const kick = () => {
    if (!raf && visible && !document.hidden) raf = requestAnimationFrame(loop);
  };

  const hit = (ev) => {
    const r = canvas.getBoundingClientRect();
    const px = ev.clientX - r.left, py = ev.clientY - r.top;
    let best = null, bd = 14;
    for (const m of hitMarks) {
      const d = Math.hypot(m.x - px, m.y - py);
      if (d < bd) { bd = d; best = m; }
    }
    return best;
  };
  canvas.addEventListener("pointermove", (ev) => {
    const m = hit(ev);
    canvas.style.cursor = m ? "pointer" : "";
    if (!m) return hideTooltip();
    showTooltip(ev.clientX, ev.clientY, "Anomali · " + (SEV_LABEL[m.m.severity] || m.m.severity), [
      { label: "tür", value: m.m.kind },
      { label: "kaynak", value: m.m.source },
    ]);
  });
  canvas.addEventListener("pointerleave", hideTooltip);
  canvas.addEventListener("click", (ev) => {
    const m = hit(ev);
    if (m && onMarkClick) onMarkClick(m.id);
  });

  new ResizeObserver(resize).observe(canvas);
  new IntersectionObserver(([e]) => {
    visible = e.isIntersecting;
    kick();
  }).observe(canvas);
  document.addEventListener("visibilitychange", kick);
  document.addEventListener("themechange", () => {
    colors = null;
    draw();
  });
  reducedMotion.addEventListener("change", kick);

  return {
    setSeries(series) {
      if (!series.length) return;
      points = series.map((p) => ({ t: p.t, v: p.processed }));
      offset = points[points.length - 1].t - Date.now() / 1000;
      kick();
      if (reducedMotion.matches) draw();
    },
    mark(a) {
      marks.set(a.id, { t: Date.parse(a.detected_at) / 1000, severity: a.severity, kind: a.kind, source: a.source });
      if (marks.size > 50) marks.delete(marks.keys().next().value);
      draw();
    },
  };
}
