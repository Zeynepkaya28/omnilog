/* Canlı loglar modülü. */

import {
  $, LEVELS, LEVEL_VALUE, api, bootPage, clear, codeBlock, dl, el, fmtTime, levelBadge, nf0,
  onActivate, openDrawer, reportBootError, startStream,
} from "./core.js";
import { pageBanner } from "./water.js";

const MAX_ROWS = 500;
const state = { paused: false, pending: [], missed: 0, filters: { source: "", level: "", text: "" } };
const liveState = el("div", { class: "live-state", role: "status" });
let stream = null;

function matches(log) {
  const f = state.filters;
  if (f.source && log.source !== f.source) return false;
  if (f.level && (log.level_value || 0) < LEVEL_VALUE[f.level]) return false;
  if (f.text && !String(log.message).toLowerCase().includes(f.text.toLowerCase())) return false;
  return true;
}

function openLog(log) {
  const nodes = [
    dl([
      ["Zaman", fmtTime(log.timestamp, true)],
      ["Seviye", levelBadge(log.level)],
      ["Kaynak", log.source],
      ["Etiketler", (log.tags || []).join(", ")],
      ["Ayrıştırma", log.parse_error ? "başarısız, ham metin olarak alındı" : "başarılı"],
      ["Olay kimliği", log.id],
    ]),
    el("h3", { text: "Mesaj" }),
    codeBlock(log.message),
  ];
  if (log.attributes && Object.keys(log.attributes).length) nodes.push(el("h3", { text: "Öznitelikler" }), codeBlock(log.attributes));
  if (log.processing_errors && log.processing_errors.length) nodes.push(el("h3", { text: "İşleme hataları" }), codeBlock(log.processing_errors));
  nodes.push(el("h3", { text: "Ham kayıt (maskelenmiş)" }), codeBlock(log.raw));
  openDrawer("Log ayrıntısı", nodes);
}

function row(log, fresh) {
  const tr = el("tr", { tabindex: "0", class: fresh ? "fresh" : null, "data-level": log.level }, [
    el("td", { class: "time", text: fmtTime(log.timestamp) }),
    el("td", null, levelBadge(log.level)),
    el("td", { class: "source", text: log.source }),
    el("td", { class: "msg" }, el("span", { class: "msg-text", text: log.message })),
  ]);
  onActivate(tr, () => openLog(log));
  return tr;
}

function prepend(logs, fresh) {
  const body = $("log-rows");
  const frag = document.createDocumentFragment();
  // Akış en eskiden en yeniye gelir; tabloda en yeni en üstte.
  for (let i = logs.length - 1; i >= 0; i--) frag.append(row(logs[i], fresh));
  body.prepend(frag);
  while (body.rows.length > MAX_ROWS) body.lastElementChild.remove();
  $("log-empty").hidden = body.rows.length > 0;
  paintLevelStrip();
}

// Tablodaki satırların seviye dağılımı: düz bir sayım satırı.
function paintLevelStrip() {
  const strip = $("level-strip");
  clear(strip);
  const counts = {};
  for (const tr of $("log-rows").rows) counts[tr.dataset.level] = (counts[tr.dataset.level] || 0) + 1;
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  if (!total) return;
  strip.append(el("span", { class: "subtle", text: nf0.format(total) + " satır gösteriliyor" }));
  for (const lvl of LEVELS) {
    if (counts[lvl]) strip.append(el("span", { class: "count lv-" + lvl }, [el("b", { text: nf0.format(counts[lvl]) }), " " + lvl]));
  }
}

function paintLiveState() {
  clear(liveState);
  const dot = el("span", { class: "conn-dot" });
  if (state.paused) {
    dot.style.background = "var(--status-warning)";
    liveState.append(dot, "Duraklatıldı · " + nf0.format(state.pending.length) + " yeni olay bekliyor");
  } else {
    const live = stream && stream.live;
    dot.style.background = live ? "var(--status-good)" : "var(--axis)";
    liveState.append(dot, live ? "Canlı" : "Bağlantı bekleniyor");
  }
  if (state.missed) liveState.append(el("span", { text: " · " + nf0.format(state.missed) + " olay hızdan dolayı atlandı" }));
}

async function load() {
  const f = state.filters;
  const params = new URLSearchParams({ limit: "200" });
  if (f.source) params.set("source", f.source);
  if (f.level) params.set("min_level", f.level);
  if (f.text) params.set("q", f.text);
  const data = await api("/api/logs?" + params.toString());
  clear($("log-rows"));
  state.pending = [];
  prepend(data.items.slice().reverse(), false);
  const sel = $("f-source");
  const current = sel.value;
  clear(sel);
  sel.append(el("option", { value: "", text: "Tümü" }));
  for (const s of data.sources) sel.append(el("option", { value: s, text: s }));
  sel.value = data.sources.includes(current) ? current : "";
  paintLiveState();
}

function onLogs(payload) {
  state.missed += payload.missed || 0;
  const hits = payload.logs.filter(matches);
  if (hits.length) {
    if (state.paused) {
      state.pending.push(...hits);
      if (state.pending.length > MAX_ROWS) state.pending.splice(0, state.pending.length - MAX_ROWS);
    } else {
      prepend(hits, true);
    }
  }
  paintLiveState();
}

function wireFilters() {
  let timer = null;
  const onChange = () => {
    state.filters = { source: $("f-source").value, level: $("f-level").value, text: $("f-text").value.trim() };
    clearTimeout(timer);
    timer = setTimeout(() => load().catch(() => {}), 250);
  };
  $("f-source").addEventListener("change", onChange);
  $("f-level").addEventListener("change", onChange);
  $("f-text").addEventListener("input", onChange);
  $("log-filters").addEventListener("submit", (ev) => ev.preventDefault());
  $("f-pause").addEventListener("click", () => {
    state.paused = !state.paused;
    const btn = $("f-pause");
    btn.setAttribute("aria-pressed", String(state.paused));
    btn.textContent = state.paused ? "Devam et" : "Duraklat";
    if (!state.paused && state.pending.length) {
      prepend(state.pending, true);
      state.pending = [];
    }
    paintLiveState();
  });
  $("f-clear").addEventListener("click", () => {
    clear($("log-rows"));
    state.pending = [];
    state.missed = 0;
    $("log-empty").hidden = false;
    paintLevelStrip();
    paintLiveState();
  });
}

async function main() {
  $("main").prepend(pageBanner("Canlı loglar", "Maskelenmiş olaylar, geldikleri anda", liveState));
  wireFilters();
  await bootPage("logs");
  await load();
  stream = startStream({ logs: true, onLogs, onState: paintLiveState });
}

main().catch(reportBootError);
