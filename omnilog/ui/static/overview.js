/* Genel bakış modülü. */

import {
  $, LEVELS, api, bootPage, clear, dataTable, el, fmtDuration, fmtTime, nf, nf0,
  reportBootError, startStream, tile, wireTableToggles,
} from "./core.js";
import { barChart, lineChart, renderLegend } from "./charts.js";
import { pageBanner } from "./water.js";

const RATE_SERIES = [
  { key: "processed", label: "İşlenen", color: "var(--series-1)" },
  { key: "dropped", label: "Düşürülen", color: "var(--series-2)" },
];

const pill = el("div", { class: "status-pill", role: "status" });
let last = null;

function render(d) {
  last = d;
  clear(pill);
  const ok = d.status === "ok";
  const dot = el("span", { class: "dot" });
  dot.style.background = ok ? "var(--status-good)" : "var(--status-warning)";
  pill.append(dot, ok ? "Sağlıklı" : "Yoğun: kuyruk %90 üzeri", el("span", { class: "subtle", text: "· " + fmtDuration(d.uptime_seconds) }));

  $("hero-rate").textContent = nf.format(d.rate_now);
  $("hero-sub").textContent = "son 5 saniyenin ortalaması · " + d.streams + " canlı izleyici";

  const pct = d.queue.capacity ? (d.queue.depth / d.queue.capacity) * 100 : 0;
  $("queue-depth").textContent = nf0.format(d.queue.depth);
  $("queue-cap").textContent = "/ " + nf0.format(d.queue.capacity);
  $("queue-fill").style.width = Math.min(100, pct).toFixed(1) + "%";
  const meter = $("queue-meter");
  meter.dataset.level = pct >= 90 ? "critical" : pct >= 70 ? "warning" : "ok";
  meter.setAttribute("aria-valuenow", pct.toFixed(0));
  $("queue-note").textContent = pct >= 90 ? "Kuyruk neredeyse dolu: yeni istekler HTTP 429 alabilir." : "%" + nf.format(pct) + " dolu. Kuyruk dolarsa HTTP 429 döner.";

  const t = d.totals;
  const tiles = $("tiles");
  clear(tiles);
  tiles.append(
    tile("Alınan", nf0.format(t.received)),
    tile("İşlenen", nf0.format(t.processed)),
    tile("Düşürülen", nf0.format(t.dropped)),
    tile("Ayrıştırma hatası", nf0.format(t.parse_errors), "RawText'e düşen"),
    tile("Anomali", nf0.format(t.anomalies)),
    tile("Gönderilen uyarı", nf0.format(t.alerts_sent), nf0.format(t.alerts_suppressed) + " susturuldu"),
    tile("Başarısız uyarı", nf0.format(t.alerts_failed), nf0.format(d.dead_letters) + " dead-letter'da")
  );

  renderLegend($("rate-legend"), RATE_SERIES);
  lineChart($("rate-chart"), d.series, RATE_SERIES);
  dataTable($("rate-table"), [{ label: "Zaman" }, { label: "Alınan/sn", num: true }, { label: "İşlenen/sn", num: true }, { label: "Düşürülen/sn", num: true }],
    d.series.slice(-60).reverse().map((p) => [fmtTime(p.t * 1000), nf.format(p.received), nf.format(p.processed), nf.format(p.dropped)]));

  const srcItems = d.sources.map((s) => ({ label: s.source, value: s.processed }));
  barChart($("sources-chart"), srcItems, { label: "Kaynağa göre işlenen olaylar", unit: "olay", empty: "Henüz işlenmiş olay yok." });
  dataTable($("sources-table"), [{ label: "Kaynak" }, { label: "İşlenen", num: true }], srcItems.map((i) => [i.label, nf0.format(i.value)]));

  const lvlItems = LEVELS.map((l) => ({ label: l, value: d.levels[l] || 0 }));
  barChart($("levels-chart"), lvlItems, { label: "Seviye dağılımı", unit: "olay", empty: "Henüz işlenmiş olay yok." });
  dataTable($("levels-table"), [{ label: "Seviye" }, { label: "Olay", num: true }], lvlItems.map((i) => [i.label, nf0.format(i.value)]));

  const drops = $("drops");
  clear(drops);
  const reasons = Object.entries(d.dropped_by_reason).sort((a, b) => b[1] - a[1]);
  if (!reasons.length) drops.append(el("p", { class: "subtle", text: "Düşürülen olay yok." }));
  else dataTable(drops, [{ label: "Neden" }, { label: "Olay", num: true }], reasons.map(([r, v]) => [r, nf0.format(v)]));
}

async function main() {
  $("main").prepend(pageBanner("Genel bakış", "Ingest, işleme ve uyarı hattının anlık durumu", pill));
  wireTableToggles();
  await bootPage("overview");
  const refresh = async () => render(await api("/api/overview"));
  await refresh();
  setInterval(() => refresh().catch(() => {}), 2000);
  addEventListener("resize", () => last && render(last));
  document.addEventListener("themechange", () => last && render(last));
  startStream();
}

main().catch(reportBootError);
