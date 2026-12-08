/* Grafikler: tek eksen, 2px çizgiler, 4px yuvarlak veri uçları, ince ızgara, crosshair tooltip. */

import { clear, el, fmtTime, hideTooltip, nf, nf0, showTooltip, svg } from "./core.js";

function niceMax(v) {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}

export function renderLegend(container, series) {
  clear(container);
  for (const s of series) {
    const sw = el("i");
    sw.style.background = s.color;
    container.append(el("span", null, [sw, s.label]));
  }
}

const hoverState = new WeakMap();

/** Zaman serisi: points = [{t (sn), <key>: değer}], series = [{key, label, color}]. */
export function lineChart(container, points, series, { height = 240, unit = "/sn" } = {}) {
  clear(container);
  const width = Math.max(container.clientWidth, 320);
  const m = { top: 12, right: 104, bottom: 26, left: 48 };
  const iw = width - m.left - m.right;
  const ih = height - m.top - m.bottom;
  if (points.length < 2) {
    container.append(el("div", { class: "chart-empty", text: "Veri toplanıyor…" }));
    return;
  }
  let max = 0;
  for (const p of points) for (const s of series) max = Math.max(max, p[s.key]);
  max = niceMax(max);
  const t0 = points[0].t;
  const t1 = points[points.length - 1].t;
  const span = Math.max(t1 - t0, 1);
  const x = (t) => m.left + ((t - t0) / span) * iw;
  const y = (v) => m.top + ih - (v / max) * ih;

  const root = svg("svg", { viewBox: "0 0 " + width + " " + height, height, role: "img", "aria-label": series.map((s) => s.label).join(", ") + " çizgi grafiği" });
  // Ana serinin altına çok hafif bir dolgu: çizgiyi taşır, veri gibi okunmaz.
  const defs = svg("defs");
  const gid = "fade-" + Math.random().toString(36).slice(2, 8);
  const grad = svg("linearGradient", { id: gid, x1: "0", y1: "0", x2: "0", y2: "1" });
  grad.append(svg("stop", { offset: "0" }, { "stop-color": series[0].color, "stop-opacity": "0.18" }), svg("stop", { offset: "1" }, { "stop-color": series[0].color, "stop-opacity": "0" }));
  defs.append(grad);
  root.append(defs);

  for (let i = 0; i <= 4; i++) {
    const gy = y((max / 4) * i);
    root.append(svg("line", { class: i === 0 ? "axis" : "grid", x1: m.left, x2: m.left + iw, y1: gy, y2: gy }));
    const label = svg("text", { x: m.left - 8, y: gy + 4, "text-anchor": "end" });
    label.textContent = nf.format((max / 4) * i);
    root.append(label);
  }
  const now = Date.now() / 1000;
  for (const frac of [0, 0.5, 1]) {
    const t = t0 + span * frac;
    const ago = Math.round((now - t) / 60);
    const lbl = svg("text", { x: x(t), y: height - 6, "text-anchor": frac === 0 ? "start" : frac === 1 ? "end" : "middle" });
    lbl.textContent = ago <= 0 ? "şimdi" : ago + " dk önce";
    root.append(lbl);
  }

  const first = series[0];
  const area = points.map((p, i) => (i ? "L" : "M") + x(p.t).toFixed(1) + " " + y(p[first.key]).toFixed(1)).join("") +
    "L" + x(t1).toFixed(1) + " " + y(0) + "L" + x(t0).toFixed(1) + " " + y(0) + "Z";
  root.append(svg("path", { d: area, fill: "url(#" + gid + ")", stroke: "none" }));

  const ends = [];
  for (const s of series) {
    const d = points.map((p, i) => (i ? "L" : "M") + x(p.t).toFixed(1) + " " + y(p[s.key]).toFixed(1)).join("");
    root.append(svg("path", { d, fill: "none", "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }, { stroke: s.color }));
    const last = points[points.length - 1];
    ends.push({ s, y: y(last[s.key]), v: last[s.key] });
  }
  ends.sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 15) ends[i].y = ends[i - 1].y + 15;
  for (const e of ends) {
    const t = svg("text", { class: "end-label", x: m.left + iw + 8, y: e.y + 4 });
    t.textContent = e.s.label + " " + nf.format(e.v);
    root.append(t);
  }

  const cross = svg("line", { class: "crosshair", y1: m.top, y2: m.top + ih, visibility: "hidden" });
  const dots = series.map((s) => svg("circle", { r: 4, visibility: "hidden", "stroke-width": 2 }, { fill: s.color, stroke: "var(--surface-1)" }));
  root.append(cross, ...dots);
  const hit = svg("rect", { x: m.left, y: m.top, width: iw, height: ih, fill: "transparent" });
  root.append(hit);

  const onMove = (ev) => {
    const box = root.getBoundingClientRect();
    const px = ((ev.clientX - box.left) / box.width) * width;
    const t = t0 + ((px - m.left) / iw) * span;
    let best = 0;
    for (let i = 1; i < points.length; i++) if (Math.abs(points[i].t - t) < Math.abs(points[best].t - t)) best = i;
    const p = points[best];
    const cx = x(p.t);
    cross.setAttribute("x1", cx);
    cross.setAttribute("x2", cx);
    cross.setAttribute("visibility", "visible");
    series.forEach((s, i) => {
      dots[i].setAttribute("cx", cx);
      dots[i].setAttribute("cy", y(p[s.key]));
      dots[i].setAttribute("visibility", "visible");
    });
    showTooltip(ev.clientX, ev.clientY, fmtTime(p.t * 1000), series.map((s) => ({ color: s.color, value: nf.format(p[s.key]) + unit, label: s.label })));
    hoverState.set(container, { clientX: ev.clientX, clientY: ev.clientY });
  };
  hit.addEventListener("pointermove", onMove);
  hit.addEventListener("pointerleave", () => {
    cross.setAttribute("visibility", "hidden");
    dots.forEach((d) => d.setAttribute("visibility", "hidden"));
    hideTooltip();
    hoverState.delete(container);
  });
  container.append(root);
  // Grafik yenilendiğinde fare hâlâ üzerindeyse crosshair yerinde kalsın.
  const hover = hoverState.get(container);
  if (hover) onMove(hover);
}

/** Yatay çubuklar; tek renk, taban düz, veri ucu 4px yuvarlak. */
export function barChart(container, items, { label, unit, empty, color = "var(--accent)" }) {
  clear(container);
  if (!items.length || items.every((i) => !i.value)) {
    container.append(el("div", { class: "chart-empty", text: empty }));
    return;
  }
  const width = Math.max(container.clientWidth, 280);
  const row = 30;
  const thick = 16;
  const labelW = Math.min(150, Math.round(width * 0.32));
  const valueW = 64;
  const iw = width - labelW - valueW - 8;
  const height = items.length * row + 4;
  const max = Math.max(...items.map((i) => i.value), 1);
  const total = items.reduce((a, i) => a + i.value, 0);
  const root = svg("svg", { viewBox: "0 0 " + width + " " + height, height, role: "img", "aria-label": label });
  root.append(svg("line", { class: "axis", x1: labelW, x2: labelW, y1: 0, y2: height }));
  items.forEach((item, idx) => {
    const cy = idx * row + row / 2 + 2;
    const name = svg("text", { x: labelW - 10, y: cy + 4, "text-anchor": "end", class: "bar-label" });
    name.textContent = item.label.length > 20 ? item.label.slice(0, 19) + "…" : item.label;
    root.append(name);
    const w = Math.max((item.value / max) * iw, item.value ? 2 : 0);
    const top = cy - thick / 2;
    const r = Math.min(4, w);
    const d = "M" + labelW + " " + top + "H" + (labelW + w - r) + "Q" + (labelW + w) + " " + top + " " + (labelW + w) + " " + (top + r) +
      "V" + (top + thick - r) + "Q" + (labelW + w) + " " + (top + thick) + " " + (labelW + w - r) + " " + (top + thick) + "H" + labelW + "Z";
    const bar = svg("path", { d, class: "bar" }, { fill: color });
    const val = svg("text", { x: labelW + w + 8, y: cy + 4 });
    val.textContent = nf0.format(item.value);
    const hit = svg("rect", { x: 0, y: idx * row + 2, width, height: row, fill: "transparent" });
    hit.addEventListener("pointermove", (ev) => {
      bar.classList.add("hover");
      const pct = total ? " (%" + nf.format((item.value / total) * 100) + ")" : "";
      showTooltip(ev.clientX, ev.clientY, item.label, [{ color, value: nf0.format(item.value), label: unit + pct }]);
    });
    hit.addEventListener("pointerleave", () => {
      bar.classList.remove("hover");
      hideTooltip();
    });
    root.append(bar, val, hit);
  });
  container.append(root);
}

/** Kart içi küçük eğilim çizgisi (eksensiz; değerin kendisi kartta yazılıdır). */
export function sparkline(values, color = "var(--accent)") {
  const width = 120;
  const height = 32;
  const s = svg("svg", { class: "spark", viewBox: "0 0 " + width + " " + height, "aria-hidden": "true", preserveAspectRatio: "none" });
  if (values.length < 2) return s;
  const max = Math.max(...values, 1);
  const step = width / (values.length - 1);
  const pts = values.map((v, i) => [i * step, height - 3 - (v / max) * (height - 6)]);
  const line = pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join("");
  s.append(svg("path", { d: line + "L" + width + " " + height + "L0 " + height + "Z", stroke: "none" }, { fill: color, opacity: "0.12" }));
  s.append(svg("path", { d: line, fill: "none", "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round", "vector-effect": "non-scaling-stroke" }, { stroke: color }));
  return s;
}
