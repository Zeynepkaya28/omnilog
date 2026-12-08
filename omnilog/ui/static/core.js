/* OmniLog panel — her sayfanın paylaştığı çekirdek.
 *
 * Güvenlik: sunucudan gelen değerler DOM'a yalnızca textContent / createElement ile yazılır
 * (innerHTML yok).
 */

const SVG_NS = "http://www.w3.org/2000/svg";
const THEME_KEY = "omnilog.theme";
const SEEN_KEY = "omnilog.anomalies.seen";

export const LEVELS = ["TRACE", "DEBUG", "INFO", "WARN", "ERROR", "FATAL"];
export const LEVEL_VALUE = { TRACE: 5, DEBUG: 10, INFO: 20, WARN: 30, ERROR: 40, FATAL: 50 };
export const nf = new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 1 });
export const nf0 = new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 0 });
export const $ = (id) => document.getElementById(id);

// --- Modüller (gezinme ve ana sayfa kartları aynı listeden beslenir) --------------------------------
export const MODULES = [
  { id: "overview", href: "/ui/overview", label: "Genel bakış", icon: "chart", desc: "Hız, kuyruk doluluğu ve kaynak dağılımı tek bakışta." },
  { id: "logs", href: "/ui/logs", label: "Canlı loglar", icon: "list", desc: "Maskelenmiş olayların canlı akışı; filtrele, duraklat, incele." },
  { id: "anomalies", href: "/ui/anomalies", label: "Anomaliler", icon: "alert", desc: "Tespit edilen anomaliler ve uyarıların hangi kanala ulaştığı." },
  { id: "config", href: "/ui/config", label: "Yapılandırma", icon: "sliders", desc: "Kaynaklar, işleme hattı ve rotalar; gizli değerler karartılmış." },
];

// --- DOM yardımcıları ---------------------------------------------------------------------------
export function el(tag, props, children) {
  const node = document.createElement(tag);
  if (props) {
    for (const [k, v] of Object.entries(props)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "text") node.textContent = String(v);
      else if (k === "class") node.className = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? "" : String(v));
    }
  }
  for (const child of [].concat(children ?? [])) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function svg(tag, attrs, style) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, String(v));
  // var(--x) yalnızca CSSOM üzerinden çalışır; CSP style-src 'self' bunu engellemez.
  for (const [k, v] of Object.entries(style || {})) node.style.setProperty(k, v);
  return node;
}

export function clear(node) {
  while (node.firstChild) node.firstChild.remove();
}

const ICONS = {
  home: "M3 11.5 12 4l9 7.5M5.5 9.5V20h13V9.5M10 20v-5h4v5",
  chart: "M4 19V9M10 19V5M16 19v-7M22 19H2",
  list: "M4 6h16M4 10h16M4 14h10M4 18h12",
  alert: "M12 3 2 20h20L12 3zM12 10v4M12 17v.5",
  sliders: "M4 7h10M18 7h2M4 17h4M12 17h8M14 4v6M8 14v6",
  info: "M12 8v.5M12 11v5M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z",
  warn: "M12 3 2 20h20L12 3zM12 10v4M12 17v.5",
  error: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM9 9l6 6M15 9l-6 6",
  ok: "M5 12.5l4.5 4.5L19 7.5",
  pending: "M12 7v5l3 2M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z",
  mute: "M4 4l16 16M9 9v6h3l5 4V5l-3 2.5",
  moon: "M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10z",
  sun: "M12 4V2M12 22v-2M4 12H2M22 12h-2M5.6 5.6 4.2 4.2M19.8 19.8l-1.4-1.4M5.6 18.4l-1.4 1.4M19.8 4.2l-1.4 1.4M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
  arrow: "M5 12h14M13 6l6 6-6 6",
  wave: "M2 12c2.5-3 5-3 7.5 0s5 3 7.5 0 3.5-2 5-1M2 17c2.5-3 5-3 7.5 0s5 3 7.5 0 3.5-2 5-1",
  queue: "M4 6h16v4H4zM4 14h10v4H4z",
  send: "M3 11 21 3l-8 18-2-8-8-2z",
  drop: "M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.5 6-11 6-11z",
  dot: "M12 12h.01",
};

export function icon(name, cls) {
  const s = svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true", class: cls || "ic" });
  s.append(svg("path", { d: ICONS[name] || ICONS.dot, fill: "none", stroke: "currentColor", "stroke-width": "2", "stroke-linecap": "round", "stroke-linejoin": "round" }));
  return s;
}

export function levelBadge(level) {
  const name = LEVELS.includes(level) ? level : "INFO";
  const ic = name === "WARN" ? "warn" : name === "ERROR" || name === "FATAL" ? "error" : "info";
  return el("span", { class: "badge lv-" + name }, [icon(ic), name]);
}

export function severityBadge(sev) {
  const label = { INFO: "Bilgi", WARNING: "Uyarı", CRITICAL: "Kritik" }[sev] || sev;
  const ic = sev === "CRITICAL" ? "error" : sev === "WARNING" ? "warn" : "info";
  return el("span", { class: "badge sev-" + sev }, [icon(ic), label]);
}

export function fmtTime(iso, withDate) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso ?? "");
  const t = d.toLocaleTimeString("tr-TR", { hour12: false });
  return withDate ? d.toLocaleDateString("tr-TR") + " " + t : t;
}

export function fmtAgo(iso) {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "az önce";
  if (s < 3600) return Math.floor(s / 60) + " dk önce";
  if (s < 86400) return Math.floor(s / 3600) + " sa önce";
  return Math.floor(s / 86400) + " gün önce";
}

export function fmtDuration(seconds) {
  const s = Math.floor(seconds);
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d) return d + " g " + h + " sa";
  if (h) return h + " sa " + m + " dk";
  if (m) return m + " dk " + (s % 60) + " sn";
  return s + " sn";
}

export function onActivate(node, fn) {
  node.addEventListener("click", fn);
  node.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      fn();
    }
  });
}

// --- API ----------------------------------------------------------------------------------------
export async function api(path) {
  const res = await fetch(path, { cache: "no-store" });
  if (!res.ok) throw new Error(path + " → HTTP " + res.status);
  return res.json();
}

// --- Tema ---------------------------------------------------------------------------------------
export function currentTheme() {
  return document.documentElement.dataset.theme || "light";
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  document.dispatchEvent(new CustomEvent("themechange", { detail: theme }));
}

// Modül yüklenir yüklenmez uygulanır: sayfa yanlış temada parlamaz.
applyTheme(localStorage.getItem(THEME_KEY) || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));

export const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");

// --- Cam şerit (tüm sayfalarda ortak üst menü) ---------------------------------------------------
function glassFilterDefs() {
  const defs = svg("svg", { class: "defs", "aria-hidden": "true", focusable: "false" });
  const filter = svg("filter", { id: "glass-bend", x: "0", y: "0", width: "100%", height: "100%", "color-interpolation-filters": "sRGB" });
  filter.append(
    svg("feTurbulence", { type: "fractalNoise", baseFrequency: "0.006 0.018", numOctaves: "2", seed: "7", result: "noise" }),
    svg("feGaussianBlur", { in: "noise", stdDeviation: "2", result: "soft" }),
    svg("feDisplacementMap", { in: "SourceGraphic", in2: "soft", scale: "22", xChannelSelector: "R", yChannelSelector: "G" })
  );
  defs.append(filter);
  return defs;
}

function wireGlass(bar, defs) {
  const brands = (navigator.userAgentData && navigator.userAgentData.brands) || [];
  const chromium = brands.some((b) => /Chromium|Google Chrome|Microsoft Edge/.test(b.brand));
  // backdrop-filter: url(#...) yalnızca Chromium'da çalışır; diğerleri buzlu camda kalır.
  const sync = () => bar.classList.toggle("bend", chromium && !reducedMotion.matches);
  sync();
  reducedMotion.addEventListener("change", sync);

  const disp = defs.querySelector("feDisplacementMap");
  const turb = defs.querySelector("feTurbulence");
  let lastScroll = scrollY;
  let velocity = 0;
  let animating = false;
  // Kaydırma hızı camın bükme şiddetini kısa süre artırır: alttan geçen içerik dalgalanır.
  const settle = () => {
    velocity *= 0.88;
    const v = Math.min(velocity, 40);
    disp.setAttribute("scale", (22 + v).toFixed(1));
    const base = 0.006 + v * 0.00008;
    turb.setAttribute("baseFrequency", base.toFixed(4) + " " + (base * 3).toFixed(4));
    if (velocity > 0.3) requestAnimationFrame(settle);
    else animating = false;
  };
  addEventListener("scroll", () => {
    velocity = Math.min(velocity + Math.abs(scrollY - lastScroll) * 0.35, 60);
    lastScroll = scrollY;
    bar.classList.toggle("scrolled", scrollY > 8);
    if (!animating && bar.classList.contains("bend")) {
      animating = true;
      requestAnimationFrame(settle);
    }
  }, { passive: true });
  bar.addEventListener("pointermove", (ev) => {
    const box = bar.getBoundingClientRect();
    bar.style.setProperty("--glint-x", (((ev.clientX - box.left) / box.width) * 100).toFixed(1) + "%");
  });
}

let connNode = null;
export function setConn(state, text) {
  if (!connNode) return;
  connNode.dataset.state = state;
  connNode.lastChild.textContent = text;
}

/** Cam menüyü sayfanın başına yerleştirir. ``active``: "home" ya da modül kimliği. */
export function mountChrome(active) {
  document.body.dataset.module = active;
  document.body.classList.toggle("sheet", active !== "home");
  const defs = glassFilterDefs();
  const links = [el("a", { href: "/ui/", class: "nav-home", "aria-current": active === "home" ? "page" : null }, [icon("home"), el("span", { class: "nav-label", text: "Ana sayfa" })])];
  for (const m of MODULES) {
    const a = el("a", { href: m.href, "data-mod": m.id, "aria-current": active === m.id ? "page" : null }, [icon(m.icon), el("span", { class: "nav-label", text: m.label })]);
    if (m.id === "anomalies") a.append(el("span", { class: "nav-badge", id: "nav-anomaly-badge", hidden: true }));
    links.push(a);
  }
  connNode = el("div", { class: "conn", role: "status" }, [el("span", { class: "conn-dot" }), el("span", { text: "Bağlanıyor…" })]);
  const themeBtn = el("button", { class: "ghost-btn icon-btn", type: "button" });
  const paintThemeBtn = () => {
    clear(themeBtn);
    const dark = currentTheme() === "dark";
    themeBtn.append(icon(dark ? "sun" : "moon"));
    themeBtn.setAttribute("aria-label", dark ? "Açık temaya geç" : "Koyu temaya geç");
    themeBtn.title = dark ? "Açık tema" : "Koyu tema";
  };
  paintThemeBtn();
  themeBtn.addEventListener("click", () => {
    const next = currentTheme() === "dark" ? "light" : "dark";
    localStorage.setItem(THEME_KEY, next);
    applyTheme(next);
    paintThemeBtn();
  });
  const version = el("span", { class: "version", id: "version" });
  const bar = el("header", { class: "glassbar", id: "glassbar" }, [
    el("a", { class: "brand", href: "/ui/" }, [brandMark(), el("span", { text: "OmniLog" })]),
    el("nav", { "aria-label": "Modüller" }, links),
    el("div", { class: "bar-tools" }, [connNode, themeBtn, version]),
  ]);
  const shell = document.querySelector(".shell");
  shell.prepend(bar);
  document.body.prepend(defs);
  wireGlass(bar, defs);
  return { bar };
}

function brandMark() {
  const s = svg("svg", { class: "brand-mark", viewBox: "0 0 32 32", "aria-hidden": "true" });
  const grad = svg("linearGradient", { id: "brand-grad", x1: "0", y1: "0", x2: "1", y2: "1" });
  grad.append(svg("stop", { offset: "0", "stop-color": "#4fb3ff" }), svg("stop", { offset: "1", "stop-color": "#7c5cff" }));
  const defs = svg("defs");
  defs.append(grad);
  s.append(defs, svg("rect", { x: 1, y: 1, width: 30, height: 30, rx: 9, fill: "url(#brand-grad)" }));
  s.append(svg("path", { d: "M8 12c2.6-2.6 5.4-2.6 8 0s5.4 2.6 8 0M8 19c2.6-2.6 5.4-2.6 8 0s5.4 2.6 8 0", fill: "none", stroke: "#fff", "stroke-width": "2.4", "stroke-linecap": "round" }));
  return s;
}

// --- Anomali rozeti (görülmemiş anomali sayısı, sayfalar arası) ----------------------------------
let unseen = 0;
function paintBadge() {
  const badge = $("nav-anomaly-badge");
  if (!badge) return;
  badge.hidden = unseen === 0;
  badge.textContent = unseen > 99 ? "99+" : String(unseen);
  badge.setAttribute("aria-label", unseen + " yeni anomali");
}

export function markAnomaliesSeen() {
  localStorage.setItem(SEEN_KEY, new Date().toISOString());
  unseen = 0;
  paintBadge();
}

export function countUnseen(items) {
  const seen = localStorage.getItem(SEEN_KEY);
  const since = seen ? new Date(seen).getTime() : 0;
  unseen = items.filter((a) => new Date(a.detected_at).getTime() > since).length;
  paintBadge();
}

const knownAnomalies = new Set();
function noteLiveAnomaly(rec) {
  if (document.body.dataset.module === "anomalies" || knownAnomalies.has(rec.id)) return;
  knownAnomalies.add(rec.id);
  unseen += 1;
  paintBadge();
}

// --- Canlı akış (SSE, fetch ile) ----------------------------------------------------------------
/** Akışı açar. ``logs: false`` sunucudan log göndermemesini ister (yalnızca anomali olayları). */
export function startStream({ logs = false, onLogs, onAnomaly, onState } = {}) {
  let controller = null;
  let retryMs = 1000;
  let timer = null;
  let live = false;

  const state = (value, text) => {
    live = value === "live";
    setConn(value, text);
    if (onState) onState(live);
  };

  const dispatch = (frame) => {
    let event = "message";
    const data = [];
    for (const line of frame.split("\n")) {
      if (!line || line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon < 0 ? line : line.slice(0, colon);
      const val = colon < 0 ? "" : line.slice(colon + 1).replace(/^ /, "");
      if (field === "event") event = val;
      else if (field === "data") data.push(val);
    }
    if (!data.length) return;
    let payload;
    try {
      payload = JSON.parse(data.join("\n"));
    } catch {
      return;
    }
    if (event === "logs" && onLogs) onLogs(payload);
    else if (event === "anomaly") {
      noteLiveAnomaly(payload);
      if (onAnomaly) onAnomaly(payload);
    }
  };

  const run = async (signal) => {
    try {
      const res = await fetch("/api/stream?logs=" + (logs ? "true" : "false"), {
        headers: { Accept: "text/event-stream" }, signal, cache: "no-store",
      });
      if (!res.ok || !res.body) throw new Error("HTTP " + res.status);
      retryMs = 1000;
      state("live", "Canlı");
      const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += value.replace(/\r\n/g, "\n");
        let idx;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          dispatch(buf.slice(0, idx));
          buf = buf.slice(idx + 2);
        }
      }
      throw new Error("akış kapandı");
    } catch {
      if (signal.aborted) return;
      state("down", "Yeniden bağlanıyor…");
      controller = null;
      timer = setTimeout(start, retryMs);
      retryMs = Math.min(retryMs * 2, 15000);
    }
  };

  const start = () => {
    if (controller) return;
    controller = new AbortController();
    run(controller.signal);
  };
  start();
  return {
    get live() {
      return live;
    },
    stop() {
      if (controller) controller.abort();
      controller = null;
      clearTimeout(timer);
    },
  };
}

/** Her sayfanın ortak açılışı: menü, sürüm, anomali rozeti. */
export async function bootPage(active) {
  mountChrome(active);
  const session = await api("/api/session");
  $("version").textContent = "v" + session.version;
  if (active === "anomalies") markAnomaliesSeen();
  else api("/api/anomalies?limit=200").then((d) => countUnseen(d.items)).catch(() => {});
  return session;
}

// --- Tooltip ------------------------------------------------------------------------------------
let tooltip = null;
export function showTooltip(x, y, title, rows) {
  if (!tooltip) {
    tooltip = el("div", { class: "tooltip", role: "tooltip", hidden: true });
    document.body.append(tooltip);
  }
  clear(tooltip);
  tooltip.append(el("div", { class: "tt-title", text: title }));
  for (const r of rows) {
    const swatch = el("i");
    if (r.color) swatch.style.background = r.color;
    tooltip.append(el("div", { class: "tt-row" }, [r.color ? swatch : null, el("b", { text: r.value }), el("span", { text: r.label })]));
  }
  tooltip.hidden = false;
  const w = tooltip.offsetWidth;
  const h = tooltip.offsetHeight;
  let left = x + 14;
  if (left + w > innerWidth - 8) left = x - w - 14;
  let top = y - h - 12;
  if (top < 8) top = y + 16;
  tooltip.style.left = left + "px";
  tooltip.style.top = top + "px";
}

export function hideTooltip() {
  if (tooltip) tooltip.hidden = true;
}

// --- Ayrıntı çekmecesi --------------------------------------------------------------------------
let drawer = null;
let drawerReturn = null;
let drawerClose = null;

export function openDrawer(title, nodes, onClose) {
  if (!drawer) {
    const close = el("button", { class: "ghost-btn", type: "button", text: "Kapat" });
    drawer = el("aside", { class: "drawer", role: "dialog", "aria-labelledby": "drawer-title", hidden: true }, [
      el("header", { class: "drawer-head" }, [el("h2", { id: "drawer-title" }), close]),
      el("div", { class: "drawer-body", id: "drawer-body" }),
    ]);
    document.body.append(drawer);
    close.addEventListener("click", closeDrawer);
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && drawer && !drawer.hidden) closeDrawer();
    });
  }
  if (drawer.hidden) drawerReturn = document.activeElement;
  drawerClose = onClose || null;
  $("drawer-title").textContent = title;
  const body = $("drawer-body");
  clear(body);
  body.append(...nodes);
  drawer.hidden = false;
  drawer.querySelector("button").focus();
}

export function drawerOpen() {
  return Boolean(drawer && !drawer.hidden);
}

export function closeDrawer() {
  if (!drawer) return;
  drawer.hidden = true;
  if (drawerClose) drawerClose();
  drawerClose = null;
  if (drawerReturn && drawerReturn.focus) drawerReturn.focus();
}

export function dl(pairs) {
  const list = el("dl");
  for (const [k, v] of pairs) {
    if (v === undefined || v === null || v === "") continue;
    list.append(el("dt", { text: k }), el("dd", null, v instanceof Node ? v : String(v)));
  }
  return list;
}

export function codeBlock(value) {
  return el("pre", { class: "code", text: typeof value === "string" ? value : JSON.stringify(value, null, 2) });
}

// --- Küçük yapı taşları -------------------------------------------------------------------------
export function tile(label, value, note) {
  return el("div", { class: "tile" }, [
    el("div", { class: "label", text: label }),
    el("div", { class: "value", text: value }),
    note ? el("div", { class: "note", text: note }) : null,
  ]);
}

export function dataTable(container, headers, rows) {
  clear(container);
  const thead = el("thead", null, el("tr", null, headers.map((h) => el("th", { class: h.num ? "num" : null, text: h.label }))));
  const tbody = el("tbody", null, rows.map((r) => el("tr", null, r.map((c, i) => el("td", { class: headers[i].num ? "num" : null, text: c })))));
  container.append(el("table", { class: "data-table" }, [thead, tbody]));
}

/** "Tablo" düğmeleri: data-table-toggle="ad" → #ad-chart ve #ad-table arasında geçiş. */
export function wireTableToggles() {
  for (const btn of document.querySelectorAll("[data-table-toggle]")) {
    btn.addEventListener("click", () => {
      const name = btn.dataset.tableToggle;
      const table = $(name + "-table");
      const chart = $(name + "-chart");
      const showTable = table.hidden;
      table.hidden = !showTable;
      chart.hidden = showTable;
      btn.textContent = showTable ? "Grafik" : "Tablo";
      btn.setAttribute("aria-pressed", String(showTable));
    });
  }
}

/** Sayfa açılırken hata olursa (sunucu kapalı vb.) kullanıcıya gösterir. */
export function reportBootError(err) {
  setConn("down", "Sunucuya ulaşılamıyor");
  const main = document.querySelector("main");
  if (main && !main.querySelector(".boot-error")) {
    main.prepend(el("div", { class: "card boot-error" }, [el("h2", { text: "Sunucuya ulaşılamadı" }), el("p", { class: "subtle", text: "OmniLog çalışıyor mu? Sayfayı birazdan yenileyin." })]));
  }
}
