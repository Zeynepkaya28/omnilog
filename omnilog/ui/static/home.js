/* Ana sayfa: su yüzeyi kahraman alanı, canlı nabız, modül kartları, son anomaliler. */

import {
  $, MODULES, api, bootPage, clear, el, fmtAgo, fmtDuration, icon, nf, nf0,
  reportBootError, severityBadge, startStream,
} from "./core.js";
import { createSeismograph } from "./seismo.js";
import { createWater, poolTexture } from "./water.js";

// --- Canlı nabız: sismograf şeridi + altında tek satırlık okuma ---------------------------------
let seismo = null;
const reading = (label, value, href, extra) => {
  const node = el(href ? "a" : "span", { class: "reading" + (extra ? " " + extra : ""), href: href || null }, [el("b", { text: value }), " " + label]);
  return node;
};

function renderPulse(d) {
  seismo.setSeries(d.series);
  const pct = d.queue.capacity ? (d.queue.depth / d.queue.capacity) * 100 : 0;
  const t = d.totals;
  const box = $("pulse");
  clear(box);
  box.append(
    reading("olay işlendi", nf0.format(t.processed), "/ui/logs"),
    reading("kuyruk dolu", "%" + nf.format(pct), "/ui/overview", pct >= 90 ? "is-critical" : pct >= 70 ? "is-warning" : null),
    reading("düşürüldü", nf0.format(t.dropped), "/ui/overview"),
    reading("anomali", nf0.format(t.anomalies), "/ui/anomalies"),
    reading("uyarı gitti", nf0.format(t.alerts_sent), "/ui/anomalies"),
  );
  if (t.alerts_failed) {
    const bad = reading("teslim edilemedi", nf0.format(t.alerts_failed), "/ui/anomalies", "is-critical");
    bad.prepend(icon("error"));
    box.append(bad);
  }

  const status = $("hero-status");
  clear(status);
  const ok = d.status === "ok";
  const dot = el("span", { class: "dot" });
  dot.style.background = ok ? "var(--status-good)" : "var(--status-warning)";
  status.append(dot, el("b", { text: ok ? "Sağlıklı" : "Yoğun" }), el("span", { text: "çalışıyor · " + fmtDuration(d.uptime_seconds) }));

  figures.overview.textContent = nf.format(d.rate_now) + " olay/sn";
  figures.logs.textContent = nf0.format(d.totals.processed) + " olay işlendi";
  figures.anomalies.textContent = nf0.format(d.totals.anomalies) + " anomali";
}

// --- Modül kartları ------------------------------------------------------------------------------
const figures = {};
function buildModules() {
  const box = $("modules");
  for (const m of MODULES) {
    const figure = el("span", { class: "module-figure", text: "…" });
    figures[m.id] = figure;
    box.append(el("a", { class: "module-card glass-card", href: m.href, "data-mod": m.id }, [
      el("span", { class: "module-icon" }, icon(m.icon)),
      el("span", { class: "module-body" }, [el("span", { class: "module-title", text: m.label }), el("span", { class: "module-desc", text: m.desc })]),
      el("span", { class: "module-foot" }, [figure, el("span", { class: "module-arrow" }, icon("arrow"))]),
    ]));
  }
}

// --- Son anomaliler ------------------------------------------------------------------------------
const recent = new Map();
function renderRecent() {
  const list = $("recent");
  clear(list);
  const items = Array.from(recent.values()).sort((a, b) => (a.detected_at < b.detected_at ? 1 : -1)).slice(0, 5);
  if (!items.length) {
    list.append(el("li", { class: "recent-empty" }, [el("span", { class: "calm" }, icon("drop")), "Her şey sakin. Henüz anomali yok."]));
    return;
  }
  for (const a of items) {
    list.append(el("li", null, el("a", { href: "/ui/anomalies", class: "recent-row" }, [
      severityBadge(a.severity),
      el("span", { class: "recent-main" }, [el("b", { text: a.kind }), el("span", { class: "subtle", text: " · " + a.source })]),
      el("span", { class: "recent-obs", text: nf.format(a.observed) + " / " + nf.format(a.threshold) }),
      el("span", { class: "recent-ago", text: fmtAgo(a.detected_at) }),
    ])));
  }
}

// --- Başlat --------------------------------------------------------------------------------------
async function main() {
  createWater($("water"), poolTexture({ title: "OmniLog", subtitle: "Loglar akar, anomaliler yüzeye çıkar." }));
  seismo = createSeismograph($("seismo"), { onMarkClick: () => location.assign("/ui/anomalies") });
  buildModules();
  await bootPage("home");

  const refresh = async () => renderPulse(await api("/api/overview"));
  await refresh();
  setInterval(() => refresh().catch(() => {}), 3000);

  const an = await api("/api/anomalies?limit=20");
  for (const a of an.items) {
    recent.set(a.id, a);
    seismo.mark(a);
  }
  renderRecent();
  setInterval(renderRecent, 30_000); // "x dk önce" yazıları tazelensin

  api("/api/config").then(({ config, channels }) => {
    figures.config.textContent = (config.sources || []).length + " kaynak · " + Object.keys(channels).length + " kanal";
  }).catch(() => {});

  startStream({
    onAnomaly(rec) {
      recent.set(rec.id, rec);
      seismo.mark(rec);
      renderRecent();
    },
  });
}

main().catch(reportBootError);
