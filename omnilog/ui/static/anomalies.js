/* Anomaliler ve uyarılar modülü. */

import {
  $, api, bootPage, clear, codeBlock, dl, drawerOpen, el, fmtAgo, fmtTime, icon, markAnomaliesSeen,
  nf, nf0, onActivate, openDrawer, reportBootError, severityBadge, startStream, tile,
} from "./core.js";
import { pageBanner } from "./water.js";

const records = new Map(); // id → kayıt, en yeni sonda
let suppressedTotal = 0;
let deadLetters = [];
let drawerId = null;

function upsert(rec, live) {
  const isNew = !records.has(rec.id);
  records.delete(rec.id);
  records.set(rec.id, rec);
  while (records.size > 300) records.delete(records.keys().next().value);
  if (live && isNew && rec.status === "suppressed") suppressedTotal += 1;
}

function chips(rec) {
  const box = el("div", { class: "chips" });
  if (rec.status === "suppressed") box.append(el("span", { class: "badge muted" }, [icon("mute"), "Susturuldu (cooldown)"]));
  else if (rec.status === "unrouted") box.append(el("span", { class: "badge muted" }, [icon("dot"), "Eşleşen rota yok"]));
  else if (rec.status === "detected") box.append(el("span", { class: "badge muted" }, [icon("pending"), "Yönlendiriliyor"]));
  for (const [name, ch] of Object.entries(rec.channels || {})) {
    if (ch.status === "sent") box.append(el("span", { class: "badge ok" }, [icon("ok"), name + " · gönderildi"]));
    else if (ch.status === "failed") box.append(el("span", { class: "badge fail", title: ch.error }, [icon("error"), name + " · başarısız (" + ch.attempts + ")"]));
    else box.append(el("span", { class: "badge muted" }, [icon("pending"), name + " · kuyrukta"]));
  }
  return box;
}

function openAnomaly(id) {
  const r = records.get(id);
  if (!r) return;
  const nodes = [
    dl([
      ["Önem", severityBadge(r.severity)],
      ["Tür", r.kind],
      ["Kaynak", r.source],
      ["Gözlenen / eşik", nf.format(r.observed) + " / " + nf.format(r.threshold)],
      ["Pencere", fmtTime(r.window_start, true) + " → " + fmtTime(r.window_end)],
      ["Tespit", fmtTime(r.detected_at, true) + " (" + fmtAgo(r.detected_at) + ")"],
      ["Susturulan tekrar", r.suppressed_count ? nf0.format(r.suppressed_count) : ""],
      ["Uyarı durumu", chips(r)],
    ]),
  ];
  if (r.description) nodes.push(el("h3", { text: "Açıklama" }), el("p", { text: r.description }));
  const failures = Object.entries(r.channels || {}).filter(([, c]) => c.error);
  if (failures.length) nodes.push(el("h3", { text: "Teslim hataları" }), codeBlock(failures.map(([n, c]) => n + ": " + c.error).join("\n")));
  nodes.push(el("h3", { text: "Örnek loglar (en fazla 5, maskelenmiş)" }));
  if (r.samples && r.samples.length) for (const s of r.samples) nodes.push(codeBlock(s));
  else nodes.push(el("p", { class: "subtle", text: "Örnek yok." }));
  drawerId = id;
  openDrawer("Anomali ayrıntısı", nodes, () => {
    drawerId = null;
  });
}

function render() {
  const recs = Array.from(records.values()).reverse();
  const tiles = $("anomaly-tiles");
  clear(tiles);
  const critical = recs.filter((r) => r.severity === "CRITICAL").length;
  const failed = recs.filter((r) => Object.values(r.channels || {}).some((c) => c.status === "failed")).length;
  tiles.append(
    tile("Listelenen anomali", nf0.format(recs.length)),
    tile("Kritik", nf0.format(critical)),
    tile("Susturulan", nf0.format(suppressedTotal), "cooldown içinde tekrarlanan"),
    tile("Teslim edilemeyen", nf0.format(failed), nf0.format(deadLetters.length) + " dead-letter kaydı")
  );

  const body = $("anomaly-rows");
  clear(body);
  for (const r of recs) {
    const tr = el("tr", { tabindex: "0", "data-severity": r.severity }, [
      el("td", { class: "time", text: fmtTime(r.detected_at) }),
      el("td", null, severityBadge(r.severity)),
      el("td", { text: r.kind }),
      el("td", { text: r.source }),
      el("td", { class: "num", text: nf.format(r.observed) + " / " + nf.format(r.threshold) }),
      el("td", null, chips(r)),
    ]);
    onActivate(tr, () => openAnomaly(r.id));
    body.append(tr);
  }
  $("anomaly-empty").hidden = recs.length > 0;

  const dlq = $("dlq-rows");
  clear(dlq);
  for (const d of deadLetters) {
    const a = d.alert || {};
    dlq.append(el("tr", null, [
      el("td", { class: "time", text: fmtTime(d.failed_at) }),
      el("td", { text: d.channel }),
      el("td", { text: (a.kind || "?") + " · " + (a.source || "?") }),
      el("td", { class: "num", text: d.attempts }),
      el("td", { class: "msg", text: d.error }),
    ]));
  }
  $("dlq-empty").hidden = deadLetters.length > 0;
}

async function load() {
  const data = await api("/api/anomalies?limit=200");
  records.clear();
  for (const r of data.items.slice().reverse()) upsert(r, false);
  suppressedTotal = data.suppressed_total;
  deadLetters = data.dead_letters;
  render();
}

async function main() {
  $("main").prepend(pageBanner("Anomaliler", "Tespit edilenler, gittikleri kanallar, teslim edilemeyenler"));
  await bootPage("anomalies");
  await load();
  let queued = false;
  startStream({
    onAnomaly(rec) {
      upsert(rec, true);
      markAnomaliesSeen();
      if (drawerId === rec.id && drawerOpen()) openAnomaly(rec.id);
      if (queued) return;
      queued = true;
      setTimeout(() => {
        queued = false;
        render();
      }, 300);
    },
  });
  // Dead-letter kuyruğu akışta gelmez; ara ara tazelenir.
  setInterval(() => api("/api/anomalies?limit=1").then((d) => {
    deadLetters = d.dead_letters;
    suppressedTotal = d.suppressed_total;
    render();
  }).catch(() => {}), 10_000);
}

main().catch(reportBootError);
