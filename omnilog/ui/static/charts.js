/* Grafikler: tek eksen, ince ızgara, crosshair tooltip.

   3B görünüm eğik izdüşümle (oblique) verilir: ön yüz eksene göre birebir ölçülüdür, derinlik
   yalnızca sabit bir (DX, DY) kaydırmasıdır. Perspektif yoktur; bu yüzden uzaktaki bir değer
   olduğundan küçük görünmez ve çubuk boyları doğru okunur. */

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

// Derinlik: sağa ve yukarı doğru kaydırma (px).
const DX = 9;
const DY = -7;
const lighter = (c, pct) => "color-mix(in srgb, " + c + ", #fff " + pct + "%)";
const darker = (c, pct) => "color-mix(in srgb, " + c + ", #000 " + pct + "%)";
const poly = (pts) => "M" + pts.map((p) => p[0].toFixed(1) + " " + p[1].toFixed(1)).join("L") + "Z";
const uid = (p) => p + "-" + Math.random().toString(36).slice(2, 8);

/** Doğrusal geçiş: stops = [[konum, renk, opaklık?], ...]. */
function gradient(defs, id, [x1, y1, x2, y2], stops) {
  const g = svg("linearGradient", { id, x1, y1, x2, y2 });
  for (const [offset, color, opacity = 1] of stops) {
    g.append(svg("stop", { offset }, { "stop-color": color, "stop-opacity": String(opacity) }));
  }
  defs.append(g);
  return "url(#" + id + ")";
}

/** Yumuşak, bulanık gölge (yüzeye düşen). */
function softShadow(defs, id, blur) {
  const f = svg("filter", { id, x: "-20%", y: "-40%", width: "140%", height: "180%" });
  f.append(svg("feGaussianBlur", { stdDeviation: blur }));
  defs.append(f);
  return "url(#" + id + ")";
}

/** Yüzeyin ışığa göre parlaklığı: ışık sol-üst-önden gelir. -1 (gölge) … 1 (tam ışık). */
function lightOf(dx, dy) {
  const len = Math.hypot(dx, dy) || 1;
  return Math.max(-1, Math.min(1, (-dy / len) * 0.9 + 0.1));
}

/** Zaman serisi: points = [{t (sn), <key>: değer}], series = [{key, label, color}]. */
export function lineChart(container, points, series, { height = 240, unit = "/sn" } = {}) {
  clear(container);
  const width = Math.max(container.clientWidth, 320);
  const m = { top: 12 - DY, right: 104 + DX, bottom: 26, left: 48 };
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

  // Kutu: arka duvar ızgarası, sol duvar bağlantıları ve zemin. Ön düzlemde yalnızca taban ekseni var.
  const base = y(0);
  const floorFill = gradient(defs, uid("fl"), [0, 1, 0, 0], [[0, "var(--axis)", 0.35], [1, "var(--axis)", 0.05]]);
  root.append(svg("path", { d: poly([[m.left, base], [m.left + DX, base + DY], [m.left + iw + DX, base + DY], [m.left + iw, base]]) }, { fill: floorFill }));
  // Arka duvar: yukarı doğru kaybolan hafif bir yüzey, derinlik hissini verir.
  const wallFill = gradient(defs, uid("wl"), [0, 1, 0, 0], [[0, "var(--axis)", 0.10], [1, "var(--axis)", 0]]);
  root.append(svg("rect", { x: m.left + DX, y: m.top + DY, width: iw, height: ih }, { fill: wallFill }));
  for (let i = 0; i <= 4; i++) {
    const gy = y((max / 4) * i);
    root.append(svg("line", { class: "grid", x1: m.left + DX, x2: m.left + iw + DX, y1: gy + DY, y2: gy + DY }));
    root.append(svg("line", { class: "grid", x1: m.left, x2: m.left + DX, y1: gy, y2: gy + DY }));
    const label = svg("text", { x: m.left - 8, y: gy + 4, "text-anchor": "end" });
    label.textContent = nf.format((max / 4) * i);
    root.append(label);
  }
  root.append(svg("line", { class: "grid", x1: m.left + DX, x2: m.left + DX, y1: m.top + DY, y2: base + DY }));
  root.append(svg("line", { class: "axis", x1: m.left, x2: m.left + iw, y1: base, y2: base }));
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
  // Her seri arkaya uzanan bir şerit: arka kenar, aradaki yüzey (segment segment), sonra ön çizgi.
  const ribbonShadow = softShadow(defs, uid("rs"), 4);
  for (const s of [...series].reverse()) {
    const front = points.map((p) => [x(p.t), y(p[s.key])]);
    // Şeridin zemine/duvara düşen yumuşak gölgesi.
    const shadowPath = front.map((p, i) => (i ? "L" : "M") + (p[0] + DX * 0.6).toFixed(1) + " " + (p[1] + 6).toFixed(1)).join("");
    root.append(svg("path", { d: shadowPath, fill: "none", "stroke-width": 7, "stroke-linejoin": "round", filter: ribbonShadow }, { stroke: "#000", "stroke-opacity": "0.28" }));
    const ribbon = svg("g", { class: "ribbon" });
    for (let i = 1; i < front.length; i++) {
      const [ax, ay] = front[i - 1];
      const [bx, by] = front[i];
      // Yüzey ışığı segmentin eğimine göre sürekli değişir: yükselen yüz parlak, düşen yüz koyu.
      const l = lightOf(bx - ax, by - ay);
      const fill = l >= 0 ? lighter(s.color, Math.round(10 + l * 40)) : darker(s.color, Math.round(-l * 40));
      // 0.4 px taşırma: komşu yüzler arasında ince dikiş çizgisi kalmasın.
      ribbon.append(svg("path", { d: poly([[ax - 0.4, ay], [ax + DX - 0.4, ay + DY], [bx + DX + 0.4, by + DY], [bx + 0.4, by]]) }, { fill, "fill-opacity": "0.78" }));
    }
    const back = front.map((p, i) => (i ? "L" : "M") + (p[0] + DX).toFixed(1) + " " + (p[1] + DY).toFixed(1)).join("");
    ribbon.append(svg("path", { d: back, fill: "none", "stroke-width": 1, "stroke-linejoin": "round" }, { stroke: lighter(s.color, 55), "stroke-opacity": "0.9" }));
    root.append(ribbon);
  }
  for (const s of series) {
    const d = points.map((p, i) => (i ? "L" : "M") + x(p.t).toFixed(1) + " " + y(p[s.key]).toFixed(1)).join("");
    root.append(svg("path", { d, fill: "none", "stroke-width": 2.25, "stroke-linejoin": "round", "stroke-linecap": "round" }, { stroke: lighter(s.color, 8) }));
    root.append(svg("path", { d, fill: "none", "stroke-width": 0.75, "stroke-linejoin": "round", "stroke-linecap": "round", transform: "translate(0 -0.75)" }, { stroke: "#fff", "stroke-opacity": "0.45" }));
    const last = points[points.length - 1];
    ends.push({ s, y: y(last[s.key]), v: last[s.key] });
  }
  ends.sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 15) ends[i].y = ends[i - 1].y + 15;
  for (const e of ends) {
    const t = svg("text", { class: "end-label", x: m.left + iw + DX + 8, y: e.y + 4 });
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

/** Yatay 3B çubuklar (prizma): ön yüz değeri birebir gösterir; üst ve uç yüz yalnızca derinliktir. */
export function barChart(container, items, { label, unit, empty, color = "var(--accent)" }) {
  clear(container);
  if (!items.length || items.every((i) => !i.value)) {
    container.append(el("div", { class: "chart-empty", text: empty }));
    return;
  }
  const width = Math.max(container.clientWidth, 280);
  const row = 32;
  const thick = 16;
  const labelW = Math.min(150, Math.round(width * 0.32));
  const valueW = 64;
  const iw = width - labelW - valueW - 8 - DX;
  const height = items.length * row + 4 - DY;
  const max = Math.max(...items.map((i) => i.value), 1);
  const total = items.reduce((a, i) => a + i.value, 0);
  const root = svg("svg", { viewBox: "0 0 " + width + " " + height, height, role: "img", "aria-label": label });
  // Arka duvar ve sol duvar: çubukların "durduğu" yüzey.
  root.append(svg("path", { class: "floor", d: poly([[labelW, -DY], [labelW + DX, 0], [labelW + DX, height + DY], [labelW, height]]) }));
  root.append(svg("line", { class: "grid", x1: labelW + DX, x2: labelW + DX, y1: 0, y2: height + DY }));
  root.append(svg("line", { class: "axis", x1: labelW, x2: labelW, y1: -DY, y2: height }));
  const defs = svg("defs");
  root.prepend(defs);
  // Malzeme: üstten gelen ışık; ön yüz yukarıdan aşağı koyulaşır, üst yüz en parlak, uç yüz gölgede.
  const front = gradient(defs, uid("bf"), [0, 0, 0, 1], [[0, lighter(color, 22)], [0.45, color], [1, darker(color, 30)]]);
  const topFace = gradient(defs, uid("bt"), [0, 0, 1, 0], [[0, lighter(color, 55)], [1, lighter(color, 30)]]);
  const endFace = gradient(defs, uid("be"), [0, 0, 0, 1], [[0, darker(color, 18)], [1, darker(color, 45)]]);
  const shade = softShadow(defs, uid("bs"), 3.2);
  // Duvara yakın uçta hafif ortam gölgesi (ambient occlusion).
  const occl = gradient(defs, uid("bo"), [0, 0, 1, 0], [[0, "#000", 0.28], [1, "#000", 0]]);
  items.forEach((item, idx) => {
    const cy = idx * row + row / 2 + 2 - DY;
    const name = svg("text", { x: labelW - 10, y: cy + 4, "text-anchor": "end", class: "bar-label" });
    name.textContent = item.label.length > 20 ? item.label.slice(0, 19) + "…" : item.label;
    root.append(name);
    const w = Math.max((item.value / max) * iw, item.value ? 2 : 0);
    const top = cy - thick / 2;
    const x0 = labelW;
    const x1 = labelW + w;
    const bar = svg("g", { class: "bar" });
    if (w > 0) {
      // Arka duvara düşen yumuşak gölge: çubuğun arkasında, biraz aşağıda.
      root.append(svg("rect", { x: x0 + DX, y: top + DY + 5, width: w + 3, height: thick, rx: 3, filter: shade }, { fill: "#000", opacity: "0.32" }));
      bar.append(
        svg("path", { d: poly([[x0, top], [x0 + DX, top + DY], [x1 + DX, top + DY], [x1, top]]) }, { fill: topFace }),
        svg("path", { d: poly([[x1, top], [x1 + DX, top + DY], [x1 + DX, top + thick + DY], [x1, top + thick]]) }, { fill: endFace }),
        svg("rect", { x: x0, y: top, width: w, height: thick }, { fill: front }),
        svg("rect", { x: x0, y: top, width: Math.min(w, 26), height: thick }, { fill: occl }),
        // Kenar parlaması: ön-üst kenar ışığı yakalar.
        svg("line", { x1: x0, y1: top + 0.5, x2: x1, y2: top + 0.5, "stroke-width": 1 }, { stroke: "#fff", "stroke-opacity": "0.45" }),
        svg("line", { x1: x1 + 0.5, y1: top, x2: x1 + DX + 0.5, y2: top + DY, "stroke-width": 1 }, { stroke: "#fff", "stroke-opacity": "0.3" }),
      );
    }
    const val = svg("text", { x: x1 + (w > 0 ? DX : 0) + 8, y: cy + 4 });
    val.textContent = nf0.format(item.value);
    const hit = svg("rect", { x: 0, y: idx * row + 2 - DY, width, height: row, fill: "transparent" });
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
