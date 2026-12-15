/* Yapılandırma modülü (salt okunur). */

import { $, api, bootPage, clear, dataTable, el, reportBootError, startStream } from "./core.js";
import { pageBanner } from "./water.js";

function flatten(obj, prefix, out) {
  for (const [k, v] of Object.entries(obj || {})) {
    const key = prefix ? prefix + "." + k : k;
    if (v && typeof v === "object" && !Array.isArray(v)) flatten(v, key, out);
    else if (Array.isArray(v)) out.push([key, v.length ? v.map((x) => (typeof x === "object" ? JSON.stringify(x) : x)).join(", ") : "—"]);
    else out.push([key, v === null ? "—" : v]);
  }
  return out;
}

function kvChips(obj) {
  const box = el("div", { class: "kv" });
  const pairs = flatten(obj, "", []);
  if (!pairs.length) box.append(el("span", { class: "redacted", text: "varsayılan ayarlar" }));
  for (const [k, v] of pairs) box.append(el("span", { class: v === "••••••" ? "secret" : null, text: k + ": " + v }));
  return box;
}

let sectionNo = 0;
function section(title, subtitle, body, wide) {
  sectionNo += 1;
  return el("section", { class: "sect" + (wide ? " wide" : "") }, [
    el("header", { class: "sect-head" }, [
      el("span", { class: "sect-no", text: String(sectionNo).padStart(2, "0") }),
      el("div", null, [el("h2", { text: title }), subtitle ? el("p", { class: "subtle", text: subtitle }) : null]),
    ]),
    body,
  ]);
}

const LAYER_NAMES = {
  RetryingNotifier: "Yeniden deneme",
  CircuitBreakerNotifier: "Devre kesici",
  TimeoutNotifier: "Zaman aşımı",
};

async function load() {
  const { config, channels } = await api("/api/config");
  const root = $("config-body");
  clear(root);
  sectionNo = 0;

  const srcBox = el("div", { class: "table-view" });
  dataTable(srcBox, [{ label: "Kaynak" }, { label: "Format" }, { label: "Diğer ayarlar" }],
    (config.sources || []).map((s) => {
      const { id, format, ...rest } = s;
      return [id, format || "otomatik", flatten(rest, "", []).map(([k, v]) => k + "=" + v).join("  ") || "—"];
    }));
  root.append(section("Kaynaklar", "Kaynak kimliğine göre parser seçimi (Factory Method).", srcBox));

  const steps = el("ol", { class: "steps flow" });
  for (const step of config.pipeline || []) {
    const [name, opts] = Object.entries(step)[0] || ["?", {}];
    steps.append(el("li", null, el("div", null, [el("div", { class: "step-name", text: name }), kvChips(opts)])));
  }
  root.append(section("İşleme hattı", "Chain of Responsibility · hata modu: " + ((config.engine || {}).failure_mode || "fail_open"), steps, true));

  const alerts = config.alerts || {};
  const routes = el("div", { class: "table-view" });
  dataTable(routes, [{ label: "Önem" }, { label: "Kanallar" }], (alerts.routes || []).map((r) => [r.severity === "*" ? "Tümü" : r.severity, r.channels.join(", ")]));
  root.append(section("Uyarı rotaları", "Cooldown: " + (alerts.cooldown_seconds ?? "?") + " sn · en fazla " + ((alerts.retry || {}).max_attempts ?? "?") + " deneme", routes));

  const chBox = el("ul", { class: "steps" });
  const names = Object.keys(alerts.channels || {});
  if (!names.length) chBox.append(el("li", { class: "subtle", text: "Tanımlı kanal yok." }));
  for (const name of names) {
    const ch = channels[name] || {};
    const chain = (ch.layers || []).map((l) => LAYER_NAMES[l] || l).join(" → ");
    chBox.append(el("li", null, el("div", null, [
      el("div", { class: "step-name", text: name + " · " + (ch.type || "?") }),
      chain ? el("div", { class: "subtle layer-chain", text: chain }) : null,
      kvChips(alerts.channels[name]),
    ])));
  }
  const cb = alerts.circuit_breaker || {};
  const cbNote = cb.enabled === false ? "devre kesici kapalı" : "devre kesici: " + (cb.failure_threshold ?? "?") + " hatada açılır, " + (cb.reset_seconds ?? "?") + " sn dinlenir";
  root.append(section("Bildirim kanalları", "Katmanlar dıştan içe (Decorator) · " + cbNote + " · gizli alanlar karartılmıştır.", chBox));

  root.append(section("Ingest", null, kvChips(config.ingest), true));
}

async function main() {
  $("main").prepend(pageBanner("Yapılandırma", "Salt okunur; gizli değerler gösterilmez"));
  await bootPage("config");
  await load();
  startStream();
}

main().catch(reportBootError);
