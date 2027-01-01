/* FloorTwin web dashboard (0.63.0). Plain JS, no build step.
 * Pages: Übersicht (energy flow, plan strip, "Warum?", cards), Plan (shared time axis),
 * Verlauf and Wärmepumpe (0.64.0), Heizkreise and Warmwasser (0.65.0, first buttons),
 * Modell & Fit (control-loop diagram; 0.66.0: nightly fit, window comparison, log evaluation, export),
 * Einstellungen (0.67.0: start values, data import, start data) and the Heizkreise edits (0.67.0),
 * Speicher (0.68.0: plan, what-if simulation, savings, COP map, plan against reality and replay),
 * status extras (0.69.0: airing card, fireplace details, learned influences, glossary),
 * Wärmepumpe buttons and the balancing import/export (0.70.0, background jobs polled via /api/jobs).
 * All URLs are relative so the page works behind Home Assistant ingress. */
"use strict";

/* 0.81.0: five main pages and a "Diagnose" menu; pages whose feature is missing are hidden */
function combo(...fns) {
  return (root) => {
    const parts = fns.filter((f) => f);
    root.innerHTML = parts.map((_, i) => `<section id="part${i}"${i ? ' class="mt"' : ""}></section>`).join("");
    parts.forEach((f, i) => f($(`#part${i}`)));
  };
}
function hasFeature(f) { return !f || !S.meta || !S.meta.features || S.meta.features[f] !== false; }
/* 0.93.0: Standard / Experte – remembered per browser, Standard when nothing (or no storage) is there */
const LEVEL_KEY = "ft-level";
function readLevel() { try { return localStorage.getItem(LEVEL_KEY) === "expert" ? "expert" : "standard"; } catch (e) { return "standard"; } }
function isExpert() { return S.level === "expert"; }
function setLevel(v) {
  S.level = v === "expert" ? "expert" : "standard";
  try { localStorage.setItem(LEVEL_KEY, S.level); } catch (e) { /* no storage: this page view only */ }
  renderLevel();
  show();
}
function renderLevel() {
  const el = $("#st-level");
  if (!el) return;
  el.setAttribute("aria-label", tr("Ansicht"));
  // "Standard" is the same word in both languages (tr("Standard") is the options table's "Default")
  el.innerHTML = [["standard", "Standard"], ["expert", tr("Experte")]].map(([v, l]) =>
    `<button type="button" data-level="${v}" class="${S.level === v ? "on" : ""}" aria-pressed="${S.level === v}">${l}</button>`).join("");
  el.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { if (b.dataset.level !== S.level) setLevel(b.dataset.level); }));
}
/* a line under a page whose details only the expert view shows */
function expertHint(what) {
  return isExpert() ? "" : `<p class="sub mt">${esc(what)} <button type="button" class="linkbtn" data-to-expert>${tr("Experte einschalten")}</button></p>`;
}
function wireExpertHint(root) {
  root.querySelectorAll("[data-to-expert]").forEach((b) => b.addEventListener("click", () => setLevel("expert")));
}
const PAGES = [
  { id: "uebersicht", label: tr("Übersicht"), render: renderOverview, needs: ["now", "why", "timeline", "extras"] },
  { id: "plan", label: tr("Plan & Speicher"), render: combo(renderPlan, renderStorage), needs: ["now", "timeline", "storage", "stoSav"], expertNeeds: ["stoCop", "stoPe", "stoReplay"] },
  { id: "statistik", label: tr("Statistik"), render: renderStats, needs: ["stats", "jobs"] },
  { id: "waermepumpe", label: tr("Wärmepumpe & Warmwasser"), render: (root) => combo(renderHeatPump, hasFeature("dhw") ? renderDhw : null)(root), needs: ["hp", "freqlimit", "defrost", "jobs", "dhw"] },
  { id: "einstellungen", label: tr("Einstellungen"), render: renderSettings, needs: ["settings", "backup"] },
  { id: "entwicklung", label: tr("Entwicklung"), render: renderDevelopment, needs: ["development", "backup"], expert: true },
  { id: "verlauf", label: tr("Verlauf"), render: renderHistory, needs: ["history"], diag: true },
  { id: "heizkreise", label: tr("Heizkreise"), render: renderCircuits, needs: ["circuits", "jobs"], diag: true },
  { id: "kamin", label: tr("Kamin"), render: renderFire, needs: ["now", "timeline", "extras"], diag: true, feature: "fireplace" },
  { id: "modell", label: tr("Modell & Fit"), render: renderLoop, needs: ["loop", "why", "timeline", "fit", "extras"], diag: true },
  { id: "raeume", label: tr("Räume"), render: renderRooms, needs: ["rooms"], diag: true },
  { id: "sensoren", label: tr("Sensoren"), render: renderSensors, needs: ["sensors"], diag: true },
];
/* routes of the pages before 0.81.0 */
const ROUTES = { speicher: "plan", warmwasser: "waermepumpe" };
const REFRESH_MS = 60000;
const OLD_CYCLE_MS = 30 * 60000;
const LIVE_MS = 15000;      // 0.120.0: the values of now (header, Übersicht) between two full refreshes
const S = { jobs: null, extras: null, meta: null, now: null, why: null, timeline: null, loop: null, history: null, hp: null, freqlimit: null, defrost: null, dhw: null, circuits: null, rooms: null, sensors: null, fit: null, settings: null, wz: null, wzPrev: null, dirty: false, flash: null, evalRes: null, evalDays: 7, expDays: 7, storage: null, stoSav: null, stoCop: null, stoPe: null, stoReplay: null, stoSim: null, stoBand: null, stoRuns: [], stoAdv: false, stoSavDays: 3, stoPeDays: 3, stoTuneDays: 14, charts: [], sel: "gm", hours: 24, level: "standard" };

/* ------------------------------------------------------------------ helpers */
const $ = (sel) => document.querySelector(sel);
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fmt(v, d = 1) {
  if (v == null || v === "" || isNaN(Number(v))) return "–";
  return decMark(Number(v).toFixed(d)).replace(/^-/, "−");
}
function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
function hh(t) { const d = new Date(t); return String(d.getHours()).padStart(2, "0"); }
function hhmm(t) {
  const d = new Date(t);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}
const MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/* day and month (1-based) as "13.11." in German, "13 Nov" in English */
function dayMonth(d, m) { return FT_LANG === "en" ? `${Number(d)} ${MONTHS_EN[Number(m) - 1]}` : `${String(d).padStart(2, "0")}.${String(m).padStart(2, "0")}.`; }
function dayTime(t) {
  const d = new Date(t);
  if (FT_LANG === "en") return `${d.toLocaleDateString("en-GB", { day: "numeric", month: "short" })} ${hhmm(t)}`;
  return `${String(d.getDate()).padStart(2, "0")}.${String(d.getMonth() + 1).padStart(2, "0")}. ${hhmm(t)}`;
}
async function getJSON(path) {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}
function disposeCharts() { S.charts.forEach((c) => c.dispose()); S.charts = []; }
function chart(el) {
  const c = echarts.init(el, null, { renderer: "svg" });
  const set = c.setOption.bind(c);
  c.setOption = (opt, ...rest) => set(legendIcons(opt), ...rest);      // 0.95.4: line pattern in the legend
  S.charts.push(c);
  return c;
}
// 0.95.4: the legend shows each series' line pattern (owner: solid and dashed looked alike). ECharts
// stretches a path icon onto itemWidth × itemHeight, so the paths are drawn on a 22 × 3 grid.
const LEGEND_DASH = "path://M0,0h6v3h-6zM8,0h6v3h-6zM16,0h6v3h-6z";
const LEGEND_DOT = "path://M0,0h3v3h-3zM6.3,0h3v3h-3zM12.6,0h3v3h-3zM19,0h3v3h-3z";
function lineIcon(s) {
  const ty = s && s.type !== "bar" && s.lineStyle ? s.lineStyle.type : null;
  if (Array.isArray(ty) && ty.length) return ty[0] <= 3 ? LEGEND_DOT : LEGEND_DASH;
  return ty === "dashed" ? LEGEND_DASH : ty === "dotted" ? LEGEND_DOT : "rect";
}
function legendIcons(opt) {
  if (!opt || !opt.legend || Array.isArray(opt.legend) || opt.legend.data || !Array.isArray(opt.series)) return opt;
  const seen = new Set(), data = [];
  for (const s of opt.series) {
    if (!s || s.name == null || s.name === "" || seen.has(s.name)) continue;
    seen.add(s.name);
    data.push({ name: s.name, icon: lineIcon(s) });
  }
  return { ...opt, legend: { ...opt.legend, data } };
}
function width(el, fallback = 600) { return Math.max(260, Math.floor((el && el.clientWidth) || fallback)); }

/* ------------------------------------------------------------------ data */
async function load(keys) {
  const map = { now: "./api/now", why: "./api/why", timeline: "./api/timeline?hours=24", loop: "./api/loop",
    history: `./api/history?hours=${S.hours}`, freqlimit: `./api/freqlimit?hours=${S.hours}`, hp: "./api/hp", defrost: "./api/defrost",
    dhw: "./api/dhw?hours=48", circuits: "./api/circuits", rooms: "./api/rooms", sensors: "./api/sensors", fit: "./api/fit", settings: "./api/settings", development: "./api/development", backup: "./api/backup",
    storage: "./api/storage", stoSav: `./api/storage/savings?days=${S.stoSavDays}`, stoCop: "./api/storage/copmap",
    stoPe: `./api/storage/planeval?days=${S.stoPeDays}`, stoReplay: "./api/storage/replay", extras: "./api/status_extras", jobs: "./api/jobs",
    stats: `./api/stats?period=${S.statPeriod || "day"}` };
  const tasks = keys.map(async (k) => { S[k] = await getJSON(map[k]); });
  if (!S.meta) tasks.push(getJSON("./api/meta").then((m) => { S.meta = m; }));
  await Promise.all(tasks);
}

/* ------------------------------------------------------------------ header + nav */
/* 0.102.0: the short guide in the dashboard's language */
const GUIDE = `https://github.com/jhilkert90-wq/FloorTwin/blob/main/floortwin/${FT_LANG === "en" ? "DOCS.md" : "DOCS.de.md"}`;
{ const g = document.querySelector("#guide"); if (g) g.href = GUIDE; }
const BLOCK_DE = { defrost: tr("Abtauung"), dhw: tr("Warmwasser") };
const MODE = { active: [tr("aktiv"), "ok"], shadow: [tr("Schatten"), "warn"], off: [tr("aus"), "bad"] };
const STATUS_BAD = { 3: tr("Home Assistant nicht erreichbar"), 4: tr("Fühler fehlen"), 7: tr("Fehler") };      // 0.133.1
const SOURCE = { storage: tr("Speicherplan"), C: tr("Regelung (C)"), fallback: tr("Heizkurve"), room_missing: tr("Heizkurve (Raumfühler fehlt)"), curve_outside_hours: tr("Heizkurve"), floortwin: tr("Regelung (C)") };
function renderHeader() {
  const n = S.now || {};
  const m = MODE[n.mode] || [n.mode || "–", ""];
  const mode = $("#st-mode");
  const bad = STATUS_BAD[n.status];
  mode.textContent = n.blocking ? (BLOCK_DE[n.hp_state] || tr("Sperre")) : bad || m[0];
  mode.className = "pill " + (n.blocking ? "warn" : bad ? "bad" : m[1]);
  const src = $("#st-source");
  src.hidden = !n.source;
  src.textContent = SOURCE[n.source] || n.source || "";
  // 0.120.0: the time of the values; with live values the time of the last calculation is in the tooltip
  const time = $("#st-time");
  const old = n.live_ts && new Date(n.live_ts) - new Date(n.ts) > OLD_CYCLE_MS;      // the control stands: say so
  time.className = "pill" + (old ? " warn" : "");
  time.textContent = n.live_ts ? `${tr("live")} ${hhmm(n.live_ts)}${old ? ` · ${tr("letzte Berechnung {0}", [dayTime(n.ts)])}` : ""}` : n.ts ? dayTime(n.ts) : tr("keine Daten");
  time.title = n.live_ts ? tr("Messwerte live aus Home Assistant. Plan, Ziele und Begründungen: letzte Berechnung {0}.", [dayTime(n.ts)])
    : n.ts ? tr("Werte der letzten Berechnung, Home Assistant liefert gerade keine Live-Werte.") : "";
  $("#st-fire").hidden = !(n.fire && n.fire.burning);
}
function currentPage() {
  let id = (location.hash || "").replace(/^#\/?/, "");
  id = ROUTES[id] || id;
  return PAGES.find((p) => p.id === id && hasFeature(p.feature)) || PAGES[0];
}
function renderNav(active) {
  const link = (p) => `<a href="#/${p.id}" class="${p.id === active.id ? "on" : ""}">${esc(p.label)}</a>`;
  const shown = PAGES.filter((p) => hasFeature(p.feature));
  const diag = shown.filter((p) => p.diag);
  // 0.98.0: "Entwicklung" belongs to the expert view, too
  const main = shown.filter((p) => !p.diag && (!p.expert || isExpert() || p.id === active.id));
  // 0.93.0: the Diagnose menu belongs to the expert view (a link from a standard page still opens it)
  $("#nav").innerHTML = main.map(link).join("") + (isExpert() || active.diag ?
    `<details class="diag${active.diag ? " on" : ""}"${active.diag ? " open" : ""}><summary>${tr("Diagnose")}</summary><div>${diag.map(link).join("")}</div></details>` : "");
}

/* ------------------------------------------------------------------ shared SVG bits */
function sparkSVG(vals, color, w = 140, h = 32) {
  const v = vals.filter((x) => x != null);
  if (v.length < 2) return "";
  const lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
  const pts = vals.map((x, i) => (x == null ? null : `${(i / (vals.length - 1)) * w},${h - 2 - ((x - lo) / span) * (h - 4)}`)).filter(Boolean);
  return `<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" style="display:block;margin-top:6px"><polyline points="${pts.join(" ")}" fill="none" stroke="${color}" stroke-width="1.6"/></svg>`;
}
function whyHTML(items) {
  if (!items || !items.length) return '<p class="sub">–</p>';
  return `<ul class="why">${items.map((i) => `<li><b>${esc(i.key)}</b> ${esc(i.text)}</li>`).join("")}</ul>`;
}

/* ------------------------------------------------------------------ Übersicht */
function flowSVG(W) {
  const n = S.now, plan = (S.timeline && S.timeline.plan) || [];
  const c = { bg: css("--card2"), tx: css("--tx"), mu: css("--mu"), heat: css("--heat"), heat2: css("--heat2"), room: css("--room"), plan: css("--plan"), warn: css("--warn") };
  const fire = n.fire && n.fire.active ? n.fire : null;
  const bw = Math.min(170, (W - 60) / 2.3), h = fire ? 404 : 300;
  const box = (x, y, w, hh_, title, val, sub, col) =>
    `<rect x="${x}" y="${y}" width="${w}" height="${hh_}" rx="14" fill="${c.bg}" stroke="${col}" stroke-opacity=".6"/>` +
    `<text x="${x + 12}" y="${y + 20}" fill="${c.mu}" font-size="11">${esc(title)}</text>` +
    `<text x="${x + 12}" y="${y + 44}" fill="${c.tx}" font-size="20" font-weight="650">${esc(val)}</text>` +
    `<text x="${x + 12}" y="${y + 62}" fill="${c.mu}" font-size="11">${esc(sub)}</text>`;
  const outs = plan.map((p) => p.outdoor).filter((x) => x != null);
  const outSub = outs.length ? `24 h: ${fmt(Math.min(...outs))} … ${fmt(Math.max(...outs))} °C` : "";
  const pvNext = plan.length ? plan[0].pv : null;
  const pvSub = pvNext && pvNext > 0.05 ? `${tr("Überschuss {0} kW", [fmt(pvNext, 1)])}` : tr("kein Überschuss");
  const st = n.hp_state || (n.heat_kw != null && n.heat_kw > 0.1 ? "running" : "off");
  const running = st === "running" || st === "dhw";
  const defrost = st === "defrost";
  const narrow = W < 520;
  const stale = (k) => ((n.stale || []).includes(k) ? " ·" + tr(" vorher") : "");      // before a lock, an error or missing sensors
  const hpSub = defrost ? (narrow ? tr("holt Wärme zurück") : tr("holt Wärme aus dem Estrich"))
    : st === "dhw" ? `${n.hz != null ? n.hz + " Hz · " : ""}${tr("lädt den Speicher")}`
    : running ? (narrow ? `COP ${fmt(n.cop, 2)}` : `COP ${fmt(n.cop, 2)} · ${tr("GM")} ${fmt(n.gm, 0)}`) + (n.cap_hz != null && n.freq_mode ? ` · ${tr("Grenze {0} Hz", [n.cap_hz])}` : "") : `${tr("steht · GM")} ${fmt(n.gm, 0)}${stale("gm")}`;
  const hpVal = defrost ? tr("Abtauung") : st === "dhw" ? tr("Warmwasser") : running ? `${n.hz != null ? n.hz : "–"} Hz` : tr("aus");
  const arrowCol = running ? c.heat : defrost ? css("--dhw") : c.mu;
  let s = `<svg viewBox="0 0 ${W} ${h}" width="100%"><defs><marker id="ar" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="${arrowCol}"/></marker><marker id="arh" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="${c.heat}"/></marker></defs>`;
  s += box(10, 14, bw, 72, tr("Außen"), `${fmt(n.outdoor)} °C`, outSub, c.plan);
  s += box(W - bw - 10, 14, bw, 72, "PV", `${fmt(n.pv_kw, 2)} kW`, pvSub, c.warn);
  s += box(10, 120, bw, 76, tr("Wärmepumpe"), hpVal, hpSub, defrost ? css("--dhw") : c.heat);
  s += box(W - bw - 10, 120, bw, 76, tr("Estrich"), `${fmt(n.screed)} °C`, `${tr("Soll")} ${fmt(n.slab_target)}${stale("slab_target")}`, c.heat);
  s += `<g>${targetHint(n) ? `<title>${esc(targetHint(n))}</title>` : ""}${box(W / 2 - bw / 2, 214, bw, 76, tr("Raum"), `${fmt(n.room, 2)} °C`, `${targetText(n, narrow)}${stale("target")}`, c.room)}</g>`;
  // 0.73.0: during a defrost the heat flows back from the screed into the heat pump
  s += defrost ? `<path d="M${W - bw - 18},158 L${10 + bw + 6},158" stroke="${arrowCol}" stroke-width="3" marker-end="url(#ar)"/>`
    : `<path d="M${10 + bw + 6},158 L${W - bw - 18},158" stroke="${arrowCol}" stroke-width="3" marker-end="url(#ar)"/>`;
  s += `<text x="${W / 2}" y="${narrow ? 130 : 180}" fill="${defrost ? css("--dhw") : c.heat2}" font-size="13" text-anchor="middle" font-weight="600">${defrost && n.heat_kw != null ? `${fmt(Math.abs(n.heat_kw))} kW${narrow ? "" : tr(" zurück")}` : `${fmt(n.heat_kw)} kW`}</text>`;
  s += `<text x="${W / 2}" y="${narrow ? 146 : 196}" fill="${c.heat2}" font-size="11" text-anchor="middle">${tr("VL")} ${fmt(n.outlet)} °C</text>`;
  s += `<path d="M${W - bw / 2 - 10},198 C${W - bw / 2 - 10},240 ${W / 2 + bw / 2 + 40},252 ${W / 2 + bw / 2 + 6},252" fill="none" stroke="${c.heat}" stroke-width="2.4" marker-end="url(#arh)"/>`;
  s += `<path d="M${10 + bw / 2},88 L${10 + bw / 2},116" stroke="${c.plan}" stroke-width="1.6" stroke-dasharray="3 3"/>`;
  // the sun's heat through the windows, past the screed box straight into the room
  if ((n.sun_heat_kw || 0) >= 0.05) {
    const x = W / 2 + bw / 2 + 6;
    s += `<g><title>${esc(tr("Sonnenwärme im Raum, aus der PV-Leistung geschätzt. Die Regelung rechnet mit ihr, auch ohne PV-Überschuss."))}</title>` +
      `<defs><marker id="ars" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="${c.warn}"/></marker></defs>` +
      `<path d="M${W - 10},50 L${W - 8},50 Q${W - 3},50 ${W - 3},55 L${W - 3},270 Q${W - 3},276 ${W - 9},276 L${x},276" fill="none" stroke="${c.warn}" stroke-width="2.4" marker-end="url(#ars)"/>` +
      `<text x="${W - 10}" y="296" fill="${c.warn}" font-size="12" text-anchor="end" font-weight="600">${esc(tr("Sonne {0} kW", [fmt(n.sun_heat_kw)]))}</text></g>`;
  }
  if (fire) {
    const fc = css("--fire");
    const sub = fire.burning ? `${fmt(fire.temp, 0)} ${tr("°C · seit {0} h", [fmt(fire.age_h)])}` : `${tr("glüht nach · {0} °C", [fmt(fire.temp, 0)])}`;
    s += `<a href="#/kamin">` + box(W / 2 - bw / 2, 318, bw, 76, fire.burning ? tr("Kamin ›") : tr("Kamin (Glut) ›"), `${fmt(fire.kw)} kW`, sub, fc) + "</a>";
    s += `<path d="M${W / 2},316 L${W / 2},296" stroke="${fc}" stroke-width="2.4" marker-end="url(#arf)"/>`;
    s += `<defs><marker id="arf" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="${fc}"/></marker></defs>`;
  }
  return s + "</svg>";
}

function priceClass(plan) {
  const ps = plan.map((p) => p.price).filter((x) => x != null).sort((a, b) => a - b);
  const mid = ps.length ? ps[Math.floor(ps.length / 2)] : 0;
  return (p) => (p == null ? "none" : p < mid - 0.5 ? "cheap" : p > mid + 1.0 ? "exp" : "mid");
}

// 0.73.1: in an hour with a hot-water charge the plan's heat is a mean, given in the rest of the hour
const rateTxt = (p) => `${tr("Heizen {0} kW im Mittel = {1} kW in den {2} min ohne Warmwasser", [fmt(p.heat, 2), fmt(p.rate, 2), fmt((1 - (p.dhw_occ || 0)) * 60, 0)])}`;

/* 0.125.0: while controller C is in charge the charts show what it will do; the storage plan is the line to compare with */
const byC = () => !!(S.timeline && S.timeline.controls === "C");
const noPlan = () => { const x = (S.timeline || {}).no_plan; return x ? `<p class="sub">${esc(x)}</p>` : ""; };      // 0.134.0: why nothing is planned
const noteC = () => (byC() ? `<p class="sub">${tr("Regler C steuert. Gezeigt ist, was er voraussichtlich tut.")}${(S.timeline || {}).has_plan ? " " + tr("Der Speicherplan rechnet nur zum Vergleich mit.") : ""}</p>` : "");
function stripSVG(W) {
  const plan = (S.timeline && S.timeline.plan) || [];
  if (!plan.length) return noPlan() || tr("<p class=\"sub\">Kein Speicherplan (Speicherplan aus oder noch nicht gerechnet).</p>");
  const cls = priceClass(plan);
  const col = { cheap: css("--cheap"), exp: css("--exp"), mid: css("--price"), none: css("--line") };
  const maxH = Math.max(5.5, ...plan.map((p) => Math.max(p.rate || 0, p.heat || 0, p.dhw || 0) + (p.fire || 0)));
  const w = (W - 4) / plan.length;
  let s = `<svg viewBox="0 0 ${W} 66" width="100%">`;
  plan.forEach((p, i) => {
    const x = 2 + i * w, hgt = 6 + ((p.heat || 0) / maxH) * 30;
    s += `<rect x="${x.toFixed(1)}" y="4" width="${(w - 2).toFixed(1)}" height="12" rx="3" fill="${col[cls(p.price)]}" opacity=".85"><title>${hhmm(p.t)} · ${fmt(p.price, 1)} ct/kWh</title></rect>`;
    if ((p.pv || 0) > 0.05) s += `<rect x="${x.toFixed(1)}" y="18" width="${(w - 2).toFixed(1)}" height="3" rx="1.5" fill="${css("--warn")}"><title>${hhmm(p.t)} ${tr("· PV-Überschuss {0} kW", [fmt(p.pv, 1)])}</title></rect>`;
    else if ((p.pv_fc || 0) > 0.05) s += `<rect x="${x.toFixed(1)}" y="18" width="${(w - 2).toFixed(1)}" height="3" rx="1.5" fill="${css("--cheap")}" opacity="0.6"><title>${hhmm(p.t)} ${tr("· PV-Prognose {0} kW (kein Überschuss)", [fmt(p.pv_fc, 1)])}</title></rect>`;
    const occ = (p.dhw || 0) > 0.01 ? Math.min(Math.max(p.dhw_occ || 0, 0), 1) : 0;
    const hz = p.hz != null ? ` · ${p.hz} Hz` : "";
    if (occ > 0) {                                     // hot water and heating one after the other, side by side
      const wd = Math.max((w - 2) * occ, 1.5), wh = Math.max(w - 2 - wd, 0);
      const dh = 6 + ((p.dhw || 0) / maxH) * 30;
      s += `<rect x="${x.toFixed(1)}" y="${(52 - dh).toFixed(1)}" width="${wd.toFixed(1)}" height="${dh.toFixed(1)}" rx="2" fill="${css("--dhw")}"><title>${hhmm(p.t)} ${tr("· Warmwasser {0} kW ({1} min)", [fmt(p.dhw, 1), fmt(occ * 60, 0)])}</title></rect>`;
      if ((p.heat || 0) > 0.05 && wh > 0.5) {
        const rh = 6 + ((p.rate != null ? p.rate : p.heat) / maxH) * 30;
        s += `<rect x="${(x + wd).toFixed(1)}" y="${(52 - rh).toFixed(1)}" width="${wh.toFixed(1)}" height="${rh.toFixed(1)}" rx="2" fill="${css("--heat")}" opacity=".9"><title>${hhmm(p.t)} · ${p.rate != null ? rateTxt(p) : `${fmt(p.heat, 1)} kW`}${hz}</title></rect>`;
      }
    } else {
      s += `<rect x="${x.toFixed(1)}" y="${(52 - hgt).toFixed(1)}" width="${(w - 2).toFixed(1)}" height="${hgt.toFixed(1)}" rx="2" fill="${css("--heat")}" opacity="${(p.heat || 0) > 0.05 ? 0.9 : 0.15}"><title>${hhmm(p.t)} · ${fmt(p.heat, 1)} kW${hz}</title></rect>`;
    }
    if ((p.fire || 0) > 0.01) {
      const fh = ((p.fire || 0) / maxH) * 30, top = 52 - (occ > 0 ? 6 + Math.max(p.rate || p.heat || 0, p.dhw || 0) / maxH * 30 : hgt) - fh;
      s += `<rect x="${x.toFixed(1)}" y="${top.toFixed(1)}" width="${(w - 2).toFixed(1)}" height="${fh.toFixed(1)}" rx="2" fill="${css("--fire")}"><title>${hhmm(p.t)} ${tr("· Kamin {0} kW", [fmt(p.fire, 1)])}</title></rect>`;
    }
    if (i % 6 === 0) s += `<text x="${x.toFixed(1)}" y="64" fill="${css("--mu")}" font-size="10">${hh(p.t)}h</text>`;
  });
  return s + "</svg>";
}

const DHW_STATUS = { running: tr("lädt gerade"), go: tr("Go aktiv – wartet auf den Start"), planned: tr("geplant"), no_demand: tr("kein Bedarf") };
const DHW_REASON = { mandatory_open: tr("Pflichtladung offen"), extra_top_low: tr("Extra-Ladung (oben zu kalt)"), extra_predicted: tr("Extra-Ladung absehbar"),
  tank_warm: tr("Speicher warm genug"), done: tr("Pflichtladung erledigt"), manual_requested: tr("weitere Ladung angefordert") };

function dhwWhen() {
  const w = S.timeline && S.timeline.dhw_window;
  return w ? ` ${tr("· geplant {0}–", [hhmm(w.start)])}${hhmm(w.end)}` : "";
}

function hasFire() {
  const tl = S.timeline || {};
  return (S.now && S.now.fire && S.now.fire.active) || (tl.plan || []).some((p) => (p.fire || 0) > 0.01)
    || (tl.history || []).some((r) => (r.fire || 0) > 0.05);
}
function fireLegend() { return hasFire() ? `<span><i style="background:${css("--fire")}"></i>${tr("Kamin")}</span>` : ""; }

/* 0.120.0: also redrawn between two full refreshes (liveTick) */
function overviewCards() {
  const n = S.now;
  const hist = (S.timeline && S.timeline.history) || [];
  const diff = n.room != null && n.target != null ? n.room - n.target : null;
  const CF = (S.extras || {}).comfort || null;          // 0.93.0: judged by the comfort band, not ± 0.2 K
  const bLo = CF && CF.band_lower_k != null ? CF.band_lower_k : 0.2, bHi = CF && CF.band_upper_k != null ? CF.band_upper_k : 0.2;
  const roomState = diff == null ? "" : ` · ${diff < -bLo - 0.02 ? tr("zu kalt") : diff > bHi + 0.02 ? tr("zu warm") : tr("im Band")}`;
  const when = dhwWhen();
  const dhwSub = [when && n.dhw_status === "planned" ? null : DHW_STATUS[n.dhw_status] || n.dhw_status, DHW_REASON[n.dhw_reason] || n.dhw_reason]
    .filter(Boolean).join(" · ") + when;
  const X = S.extras || {};
  const c = (k, v, sub, extra = "") => `<div class="card"><div class="k">${k}</div><div class="v">${v}</div><div class="sub">${sub}</div>${extra}</div>`;
  const cards = [
    ...(X.setup && X.setup.bad ? [c(tr("Einrichtung"), `${X.setup.bad} <small>${tr("offen")}</small>`, `${esc((X.setup.titles || []).join(" · "))} · <a href="#/einstellungen">${tr("Einrichtung prüfen")}</a>`)] : []),
    c(tr("Raum"), `${fmt(n.room, 2)} <small>°C</small>`, `<span title="${esc(targetHint(n))}">${targetText(n, false)}</span>${roomState}`, sparkSVG(hist.map((r) => r.room), css("--room"))),
    n.hp_state === "defrost"
      ? c(tr("Wärmepumpe"), tr("Abtauung"), `${tr("holt")} ${fmt(Math.abs(n.heat_kw || 0))} ${tr("kW aus dem Estrich ·")} ${n.defrost_today != null ? n.defrost_today : "–"} ${tr("Abtauungen heute")}`, sparkSVG(hist.map((r) => r.hz), css("--heat")))
      : c(tr("Wärmepumpe"), `${n.hz != null ? n.hz : "–"} <small>Hz${n.cap_hz != null ? " / " + n.cap_hz : ""}</small>`,
      `${fmt(n.heat_kw)} kW · ${n.defrost_today != null ? n.defrost_today : "–"} ${tr("Abtauungen heute")}`, sparkSVG(hist.map((r) => r.hz), css("--heat"))),
    ...(hasFeature("dhw") ? [c(tr("Warmwasser"), `${fmt(n.dhw_temp)} <small>°C</small>`, esc(dhwSub || "–") + (n.dhw_charges != null ? ` ${tr("· heute {0}×", [n.dhw_charges])}` : ""))] : []),
    ...(CF && CF.hours > 0 ? [c(tr("Im Komfortband · {0} Tage", [CF.days || 7]), CF.share == null ? "–" : `${fmt(100 * CF.share, 0)} <small>%</small>`,
      `${tr("{0} h darunter · {1} h darüber", [fmt(CF.hours_below, 1), fmt(CF.hours_above, 1)])} · ${tr("Band {0} … +{1} K", [fmt(-bLo, 1), fmt(bHi, 1)])}${CF.source === "C" ? ` ${tr("(ohne Speicherplan)")}` : ""}`)] : []),
    ...(X.gains && X.gains.airing ? [c(tr("Gerade gelüftet"), tr("Lüften"), tr("Der Raum ist in einer Stunde deutlich gefallen – das zählt nicht als Wärmeverlust, die Vorhersage erwartet, dass er zurückkommt."))] : []),
    n.savings_eur != null
      ? n.controls === "C" ? c(`${tr("Speicherplan würde sparen")} · ${tr("{0} h", [n.plan_hours || 24])}`, `${fmt(n.savings_eur, 2)} <small>${FT_CUR}</small>`, tr("gegenüber Regler C, der gerade steuert"))
      : c(`${SAVE_TITLE} · ${tr("{0} h", [n.plan_hours || 24])}`, `${fmt(n.savings_eur, 2)} <small>${FT_CUR}</small>`, `${tr("Plan")} ${fmt(n.plan_cost_eur, 2)} ${tr("€ statt {0} €", [fmt(n.baseline_cost_eur, 2)])}${storedNote(n)}${fireSave(n)}${negNote(n.savings_eur)}`)
      : c(tr("Plan"), "–", tr("kein Speicherplan")),
  ];
  return cards.join("");
}
function drawFlow() { const flow = $("#flow"); if (flow) flow.innerHTML = flowSVG(Math.min(width(flow), 680)); }

function renderOverview(root) {
  const n = S.now;
  if (!n || !n.available) {
    root.innerHTML = `<div class="card"><h3>${tr("Noch keine Daten")}</h3><p class="sub">${tr("Der erste Regelzyklus läuft in wenigen Minuten. Bei einer Neuinstallation zeigt")} <a href="#/einstellungen">${tr("Einstellungen → Einrichtung prüfen")}</a>${tr(", was noch fehlt, und berechnet die Startwerte aus den Hausdaten.")}</p></div>`;
    return;
  }
  root.innerHTML = `
    <div class="grid g-main">
      <div class="card"><h3>${tr("Energiefluss jetzt")}</h3><div id="flow"></div></div>
      <div class="card"><h3>${byC() ? tr("Nächste 24 h mit Regler C") : tr("Heute geplant")}</h3>${noteC()}<div id="strip"></div>
        <div class="legend"><span><i style="background:${css("--cheap")}"></i>${tr("günstig")}</span><span><i style="background:${css("--price")}"></i>${tr("mittel")}</span><span><i style="background:${css("--exp")}"></i>${tr("teuer")}</span><span><i style="background:${css("--heat")}"></i>${tr("Heizen")}</span><span><i style="background:${css("--dhw")}"></i>${tr("Warmwasser")}</span>${(S.timeline && S.timeline.plan || []).some((p) => (p.pv || 0) > 0.05) ? `<span><i style="background:${css("--warn")}"></i>${tr("PV-Überschuss")}</span>` : ""}${(S.timeline && S.timeline.plan || []).some((p) => (p.pv || 0) <= 0.05 && (p.pv_fc || 0) > 0.05) ? `<span><i style="background:${css("--cheap")};opacity:.6"></i>${tr("PV-Prognose")}</span>` : ""}${fireLegend()}</div>
        <h3 class="mt">${tr("Warum macht der Regler das?")}</h3>${whyHTML(S.why && S.why.items)}
      </div>
    </div>
    <div class="grid g-cards mt" id="ovcards">${overviewCards()}</div>`;
  wireActions(root);
  const strip = $("#strip");
  drawFlow();
  strip.innerHTML = stripSVG(Math.min(width(strip), 640));
}

/* 0.69.0: what was learned about the fireplace, with "Kamin neu lernen" */
function fireHTML(F) {
  if (!F || !F.configured) return "";
  return `<div class="card mt"><h3>${tr("Was gelernt ist")}</h3>
    <ul class="lines">${F.lines.map((l) => `<li>${md(l)}</li>`).join("")}</ul>
    ${F.curve && F.curve.length ? `<div id="firecurve" class="chart" style="height:${chartH(200)}px"></div>` : ""}
    <p class="sub">${tr("Ist der Temperatursensor nicht verfügbar, rechnet FloorTwin mit dem letzten Wert weiter: kalt bleibt kalt, ein brennendes Feuer brennt nach dem gelernten Verlauf ab – bis zu 24 h, danach gilt der Kaminstatus an/aus (sonst aus). Ein Feuer, das noch nicht brennt, wird nicht vorhergesagt.")}</p>
    <div>${actionBtn("fire_relearn", F.requested ? tr("Fit angefordert") : tr("Kamin neu lernen"), { disabled: F.requested })} <span class="act-msg sub"></span></div>${actionNote()}
    <p class="sub">${tr("Startet den nächtlichen Fit jetzt: lernt Wärme, Schwelle und Verlauf der Feuer neu und passt danach das Raummodell an.")} ${esc(F.note)}</p></div>`;
}
function drawFireCurve(F) {
  const el = $("#firecurve");
  if (!el || !F) return;
  const det = el.closest("details");
  const draw = () => {
    if (el.dataset.drawn) return;
    el.dataset.drawn = "1";
    chart(el).setOption({ animation: false, tooltip: tip({ valueFormatter: (v) => `${fmt(v, 1)} kW` }), grid: { left: 40, right: 16, top: 14, bottom: 34 },
      xAxis: { type: "value", name: tr("Stunden ab Anzünden"), nameLocation: "middle", nameGap: 22, nameTextStyle: { color: css("--mu") }, axisLabel: { color: css("--mu") }, splitLine: { show: false } },
      yAxis: axisY({ name: "kW", nameTextStyle: { color: css("--mu") }, scale: false }), series: [ln(tr("typischer Verlauf"), F.curve, css("--fire"), { areaStyle: { color: css("--fire"), opacity: 0.15 } })] });
  };
  if (det && !det.open) det.addEventListener("toggle", () => { if (det.open) draw(); }, { once: true }); else draw();
}

/* 0.73.0: own page for the fireplace (it was a card and a section on Übersicht) */
function renderFire(root) {
  const F = (S.extras || {}).fire || {}, f = (S.now || {}).fire || {}, n0 = S.now || {};
  if (!F.configured) {
    root.innerHTML = `<div class="card"><h3>${tr("Kamin")}</h3><p class="sub">${tr("Kein Kamin eingestellt. Mit")} <code>fireplace_temp_entity</code> ${tr("(Temperatur am Kamin) lernt FloorTwin, wie viel Wärme ein Feuer in den Raum bringt, sagt den Rest eines brennenden Feuers voraus und rechnet ihn im Speicherplan mit.")}</p></div>`;
    return;
  }
  const tl = S.timeline || {}, hist = tl.history || [], plan = tl.plan || [];
  const state = f.burning ? tr("brennt") : f.active ? tr("glüht nach") : tr("aus");
  const card = (k, v, sub) => `<div class="card"><div class="k">${k}</div><div class="v">${v}</div><div class="sub">${sub}</div></div>`;
  const cards = [
    card(tr("Kamin"), state, f.held
      ? `${tr("Sensor nicht verfügbar – letzter Wert")} ${fmt(f.last_temp, 0)} °C um ${f.held_since ? hhmm(f.held_since) : "–"}${tr(", weiter nach dem gelernten Verlauf")}`
      : f.burning && f.age_h != null ? `${tr("seit {0} h", [fmt(f.age_h)])}` : tr("kein Feuer")),
    card(tr("Wärme in den Raum"), `${fmt(f.kw)} <small>kW</small>`, tr("aus der Kamintemperatur, gelernt")),
    card(tr("Temperatur"), `${fmt(f.temp, 0)} <small>°C</small>`, f.held ? tr("geschätzt (Sensor nicht verfügbar)") : tr("am Kamin")),
    card(tr("Spart im Plan"), (n0.fire_saving_eur || 0) > 0.0005 ? `${fmt(n0.fire_saving_eur, 2)} <small>${FT_CUR}</small>` : "–",
      (n0.fire_heat_kwh || 0) > 0.01 ? `${fmt(n0.fire_heat_kwh, 1)} ${tr("kWh Wärme = {0} kWh Strom weniger für die Wärmepumpe", [fmt(n0.fire_el_kwh, 2)])}` : tr("kein Feuer im Plan")),
    card(tr("Erwartet noch"), f.remaining_kwh != null ? `${fmt(f.remaining_kwh)} <small>kWh</small>` : "–", f.remaining_h != null ? `${tr("in {0} h – im Speicherplan berücksichtigt", [fmt(f.remaining_h)])}` : tr("nur bei einem brennenden Feuer")),
  ];
  root.innerHTML = `<div class="grid g-cards">${cards.join("")}</div>
    <div class="card mt"><h3>${tr("Letzte 24 h und Plan")}</h3><div id="firets" class="chart" style="height:${chartH(260)}px"></div>
      <p class="sub">${tr("Fläche: Wärme des Kamins in den Raum; Linie: Kamintemperatur; Balken: Wärme, die der Speicherplan vom laufenden Feuer noch erwartet. Ein Feuer, das noch nicht brennt, wird nicht vorhergesagt.")}</p></div>
    ${fireHTML(F)}`;
  wireActions(root);
  drawFireCurve(F);
  const el = $("#firets");
  const hasT = hist.some((r) => r.fire_temp != null);
  chart(el).setOption({ animation: false, legend: legendOpt(), tooltip: tip(), grid: { left: 40, right: hasT ? 44 : 14, top: 48, bottom: 26 },
    xAxis: axisX(), yAxis: [axisY({ name: "kW", min: 0, nameGap: 10, nameTextStyle: { color: css("--mu") } }), axisY({ show: hasT, name: "°C", nameGap: 10, position: "right", splitLine: { show: false }, nameTextStyle: { color: css("--mu") }, axisLabel: { color: css("--mu"), formatter: (v) => fmt(v, 0) } })],
    series: [ln(tr("Kamin kW"), hist.map((r) => [r.t, r.fire]), css("--fire"), { areaStyle: { color: css("--fire"), opacity: 0.2 } }),
      ...(hasT ? [ln(tr("Kamintemperatur"), hist.map((r) => [r.t, r.fire_temp]), css("--tx2"), { yAxisIndex: 1, lineStyle: { color: css("--tx2"), width: 1.2 } })] : []),
      { name: tr("Kamin erwartet (Plan)"), type: "bar", barWidth: barW(plan, "60%"), data: plan.map((p) => [p.t, p.fire || 0]), itemStyle: { color: css("--fire"), opacity: 0.55 } }] });
}

/* ------------------------------------------------------------------ Plan (shared time axis) */
function nowMs() { const n = S.now || {}, t = n.live_ts || n.ts; return t ? new Date(t).getTime() : Date.now(); }

function renderPlan(root) {
  const tl = S.timeline || { history: [], plan: [] };
  const hist = tl.history || [], plan = tl.plan || [];
  if (!hist.length && !plan.length) {
    root.innerHTML = tr("<div class=\"card\"><h3>Noch keine Daten</h3></div>");
    return;
  }
  root.innerHTML = `
    <div class="card"><h3>${noPlan() ? tr("24 h zurück") : byC() ? tr("24 h zurück · {0} h mit Regler C", [(tl.plan || []).length || 24]) : tr("24 h zurück · {0} h Plan", [(tl.plan || []).length || 24])}</h3>${noPlan() || noteC()}<div id="tl" class="chart" style="height:560px"></div>
      <div class="legend"><span><i style="background:${css("--room")}"></i>${tr("Raum")}</span><span><i class="dash" style="color:${css("--room")}"></i>${byC() ? tr("Raum erwartet") : tr("Raum Plan")}</span>${plan.some((p) => p.base != null) ? `<span><i class="dot" style="color:${css("--mu")}"></i>${byC() ? tr("mit Speicherplan") : tr("ohne Speicher")}</span>` : ""}<span><i style="background:${css("--room")};opacity:.25;height:8px"></i>${byC() ? tr("Komfortband (±{0} K)", [num((tl.band || {}).c_k || 0)]) : tr("Komfortband (−{0} / +{1} K)", [num((tl.band || {}).below_k || 0), num((tl.band || {}).above_k || 0)])}</span>${(tl.band || {}).pv_k > ((tl.band || {}).above_k || 0) + 0.001 ? `<span><i style="background:${css("--warn")};opacity:.4;height:8px"></i>${tr("Vorheizen mit PV bis")}</span>` : ""}
      <span><i style="background:${css("--heat")}"></i>${tr("Wärme")}</span><span><i style="background:${css("--dhw")}"></i>${tr("Warmwasser")}</span>${(tl.plan || []).some((p) => (p.pv || 0) > 0.01) ? `<span><i style="background:${css("--warn")}"></i>${tr("PV-Überschuss (kW el)")}</span>` : ""}${(tl.history || []).some((r) => (r.pv || 0) > 0.01) || (tl.plan || []).some((p) => (p.pv_fc || 0) > 0.01) ? `<span><i style="background:${css("--cheap")}"></i>${tr("PV (kW el, gestrichelt: Prognose)")}</span>` : ""}${(tl.plan || []).some((p) => p.hz != null) ? `<span><i style="background:${css("--plan")}"></i>${tr("Verdichter Hz (Plan, laut Profil)")}</span>` : ""}${fireLegend()}<span><i style="background:${css("--cheap")}"></i>${tr("günstig")}</span><span><i style="background:${css("--price")}"></i>${tr("mittel")}</span><span><i style="background:${css("--exp")}"></i>${tr("teuer")}</span></div></div>
    ${isExpert() ? `<div class="card mt"><h3>${byC() ? tr("Regler C je Stunde") : tr("Plan je Stunde")}</h3><div id="ptab" class="scroll"></div></div>` : ""}`;
  const el = $("#tl");
  if (window.innerWidth < 760) el.style.height = "520px";
  const c = chart(el);
  c.setOption(timelineOption(hist, plan, tl));
  if ($("#ptab")) $("#ptab").innerHTML = planTable(plan, tl.costs || {});
}

// 0.134.0: without two bars ECharts takes the share of the whole axis and stretches the time axis
const barW = (bars, share = "70%") => (bars.length > 1 ? share : 8);

function timelineOption(hist, plan, tl) {
  const tx = css("--tx"), mu = css("--mu"), line = css("--line");
  const now = nowMs();
  const HOUR = 3600e3;
  const cls = priceClass(plan);
  const pcol = { cheap: css("--cheap"), exp: css("--exp"), mid: css("--price"), none: line };
  const target = S.now && S.now.target;
  const band = tl.band || {};
  const grids = [{ top: 26, height: "30%" }, { top: "41%", height: "24%" }, { top: "71%", height: "17%" }];
  const left = 44, right = 40;
  const xMin = hist.length ? new Date(hist[0].t).getTime() : now - 24 * HOUR;
  const xMax = (plan.length ? new Date(plan[plan.length - 1].t).getTime() : Math.max(now, tl.dhw_window ? new Date(tl.dhw_window.end).getTime() : 0)) + HOUR;
  const xAxis = grids.map((g, i) => ({
    type: "time", gridIndex: i, min: xMin, max: xMax, axisLine: { lineStyle: { color: line } },
    axisLabel: { show: i === 2, color: mu, formatter: (v) => `${hh(v)}h` }, splitLine: { show: false }, axisTick: { show: false },
  }));
  const tgs = hist.map((r) => r.target).concat(plan.map((p) => p.target)).filter((v) => v != null);
  const low = Math.max(band.below_k || 0, band.c_k || 0), up = Math.max(band.above_k || 0, band.c_k || 0);
  const pvOn = (band.pv_k || 0) > (band.above_k || 0) + 0.001 && (hist.some((r) => (r.pv_sur || 0) > 0.05) || plan.some((p) => (p.pv || 0) > 0.05));
  const bandLo = target == null || !tgs.length ? null : Math.min(...tgs) - low;
  const bandHi = target == null || !tgs.length ? null : Math.max(...tgs) + (pvOn ? Math.max(up, band.pv_k || 0) : up);
  const yAxis = [
    // 0.95.6: the axis also covers the band (price band, and the PV band where there is surplus)
    { gridIndex: 0, scale: true, min: (v) => (bandLo == null ? v.min : Math.floor((Math.min(v.min, bandLo) - 0.02) * 20) / 20),
      max: (v) => (bandHi == null ? v.max : Math.ceil((Math.max(v.max, bandHi) + 0.02) * 20) / 20),
      axisLabel: { color: mu, formatter: (v) => fmt(v, 2) }, splitLine: { lineStyle: { color: line, type: "dashed" } } },
    { gridIndex: 1, min: 0, axisLabel: { color: mu }, splitLine: { lineStyle: { color: line, type: "dashed" } } },
    { gridIndex: 2, scale: true, axisLabel: { color: mu }, splitLine: { show: false } },
    { gridIndex: 1, min: 0, position: "right", axisLabel: { color: mu, formatter: (v) => `${v}` }, splitLine: { show: false } },
  ];
  const hzTip = { valueFormatter: (v) => (v == null ? "–" : `${fmt(v, 0)} Hz`) };
  const nowLine = { symbol: "none", silent: true, label: { show: false }, lineStyle: { color: mu, type: "solid", width: 1 }, data: [{ xAxis: now }] };
  const roomPlan = [[now, hist.length ? hist[hist.length - 1].room : null]].concat(plan.map((p) => [new Date(p.t).getTime() + HOUR, p.room]));
  const basePlan = [[now, hist.length ? hist[hist.length - 1].room : null]].concat(plan.map((p) => [new Date(p.t).getTime() + HOUR, p.base_room]));
  const series = [
    { name: tr("Raum"), type: "line", xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, data: hist.map((r) => [r.t, r.room]),
      lineStyle: { color: css("--room"), width: 2 }, itemStyle: { color: css("--room") },
      markLine: nowLine,
      markArea: target != null ? { silent: true, itemStyle: { color: css("--room"), opacity: 0.08 },
        data: bandAreas(hist, plan, target, band.below_k || 0, band.above_k || 0, now, xMin, xMax, band.c_k) } : undefined },
    { name: byC() ? tr("Raum erwartet") : tr("Raum Plan"), type: "line", xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, data: roomPlan,
      lineStyle: { color: css("--room"), width: 2, type: [6, 4] }, itemStyle: { color: css("--room") },
      markArea: target != null && (band.pv_k || 0) > (band.above_k || 0) + 0.001 ? { silent: true, itemStyle: { color: css("--warn"), opacity: 0.14 },
        data: pvBandAreas(hist, plan, band.above_k || 0, band.pv_k || 0, xMin, xMax) } : undefined },
    { name: byC() ? tr("mit Speicherplan") : tr("ohne Speicher"), type: "line", xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, data: basePlan,
      lineStyle: { color: mu, width: 1.2, type: [3, 3] }, itemStyle: { color: mu } },
    { name: tr("Wärme"), type: "line", xAxisIndex: 1, yAxisIndex: 1, showSymbol: false, stack: "hist", data: hist.map((r) => [r.t, r.heat]),
      lineStyle: { color: css("--heat"), width: 1 }, areaStyle: { color: css("--heat"), opacity: 0.55 }, itemStyle: { color: css("--heat") }, markLine: nowLine },
    ...(hist.some((r) => (r.fire || 0) > 0.05) ? [{ name: tr("Kamin"), type: "line", xAxisIndex: 1, yAxisIndex: 1, showSymbol: false, stack: "hist",
      data: hist.map((r) => [r.t, r.fire || 0]), lineStyle: { width: 0 }, areaStyle: { color: css("--fire"), opacity: 0.6 }, itemStyle: { color: css("--fire") } }] : []),
    { name: byC() ? tr("Wärme erwartet") : tr("Wärme Plan"), type: "bar", xAxisIndex: 1, yAxisIndex: 1, barWidth: barW(plan), stack: "plan", data: plan.map((p) => [new Date(p.t).getTime() + HOUR / 2, p.heat]),
      itemStyle: { color: css("--heat"), opacity: 0.9 },
      markArea: { silent: true, itemStyle: { color: css("--dhw"), opacity: 0.14 }, label: { color: css("--dhw"), fontSize: 10, position: "insideTop" }, data: dhwAreas(hist, tl.dhw_window) } },
    { name: tr("Warmwasser Plan"), type: "bar", xAxisIndex: 1, yAxisIndex: 1, barWidth: barW(plan), barGap: "-100%", z: 1,
      data: plan.map((p) => [new Date(p.t).getTime() + HOUR / 2, (p.dhw || 0) > 0.01 ? p.dhw : null]), itemStyle: { color: css("--dhw"), opacity: 0.45, borderRadius: [2, 2, 0, 0] } },
    ...(plan.some((p) => p.rate != null) ? [rateSeries(plan.map((p) => [new Date(p.t).getTime() + HOUR / 2, p.rate]), 1)] : []),
    ...(plan.some((p) => (p.fire || 0) > 0.01) ? [{ name: tr("Kamin erwartet"), type: "bar", xAxisIndex: 1, yAxisIndex: 1, barWidth: barW(plan), stack: "plan",
      data: plan.map((p) => [new Date(p.t).getTime() + HOUR / 2, (p.fire || 0) > 0.01 ? p.fire : null]), itemStyle: { color: css("--fire"), borderRadius: [2, 2, 0, 0] } }] : []),
    ...(plan.some((p) => (p.pv || 0) > 0.01) ? [{ name: tr("PV-Überschuss (kW el)"), type: "line", xAxisIndex: 1, yAxisIndex: 1, showSymbol: false, step: "middle", z: 5,
      data: plan.map((p) => [new Date(p.t).getTime() + HOUR / 2, p.pv || 0]), lineStyle: { color: css("--warn"), width: 2 },
      areaStyle: { color: css("--warn"), opacity: 0.18 }, itemStyle: { color: css("--warn") } }] : []),
    // 0.76.1: PV production (measured, then the forecast) – also when nothing is left over in winter
    ...(hist.some((r) => (r.pv || 0) > 0.01) ? [{ name: "PV", type: "line", xAxisIndex: 1, yAxisIndex: 1, showSymbol: false, z: 5,
      data: hist.map((r) => [r.t, r.pv]), lineStyle: { color: css("--cheap"), width: 1.6 }, itemStyle: { color: css("--cheap") } }] : []),
    ...(plan.some((p) => (p.pv_fc || 0) > 0.01) ? [{ name: tr("PV-Prognose"), type: "line", xAxisIndex: 1, yAxisIndex: 1, showSymbol: false, step: "middle", z: 5,
      data: plan.map((p) => [new Date(p.t).getTime() + HOUR / 2, p.pv_fc]), lineStyle: { color: css("--cheap"), width: 1.6, type: [6, 4] }, itemStyle: { color: css("--cheap") } }] : []),
    ...(hist.some((r) => r.hz != null) ? [{ name: tr("Verdichter Hz"), type: "line", xAxisIndex: 1, yAxisIndex: 3, showSymbol: false, z: 6, tooltip: hzTip,
      data: hist.map((r) => [r.t, r.hz]), lineStyle: { color: css("--plan"), width: 1 }, itemStyle: { color: css("--plan") } }] : []),
    ...(plan.some((p) => p.hz != null) ? [{ name: tr("Verdichter Hz (Plan)"), type: "line", xAxisIndex: 1, yAxisIndex: 3, showSymbol: false, step: "middle", z: 6, tooltip: hzTip,
      data: plan.map((p) => [new Date(p.t).getTime() + HOUR / 2, p.hz]), lineStyle: { color: css("--plan"), width: 2 }, itemStyle: { color: css("--plan") } }] : []),
    { name: byC() ? tr("Wärme mit Speicherplan") : tr("Wärme ohne Speicher"), type: "line", xAxisIndex: 1, yAxisIndex: 1, showSymbol: false, step: "middle",
      data: plan.map((p) => [new Date(p.t).getTime() + HOUR / 2, p.base]), lineStyle: { color: css("--heat2"), width: 1.2, type: [3, 3] }, itemStyle: { color: css("--heat2") } },
    { name: tr("Preis"), type: "bar", xAxisIndex: 2, yAxisIndex: 2, barWidth: barW(plan), markLine: nowLine,
      data: plan.map((p) => ({ value: [new Date(p.t).getTime() + HOUR / 2, p.price], itemStyle: { color: pcol[cls(p.price)], borderRadius: 2 } })) },
  ];
  return {
    animation: false, backgroundColor: "transparent", textStyle: { color: tx },
    grid: grids.map((g) => ({ left, right, ...g })),
    xAxis, yAxis, series,
    axisPointer: { link: [{ xAxisIndex: "all" }] },
    tooltip: { trigger: "axis", axisPointer: { type: "line" }, backgroundColor: css("--card2"), borderColor: line, textStyle: { color: tx, fontSize: 12 },
      valueFormatter: (v) => fmt(v, 2) },
    graphic: [
      { type: "text", left: left + 8, top: 30, style: { text: tr("Raum °C"), fill: css("--tx2"), fontSize: 11 } },
      { type: "text", left: left + 8, top: "42%", style: { text: plan.some((p) => p.hz != null) ? tr("Wärme kW · kommende in Balken · Verdichter Hz rechts") : tr("Wärme kW · kommende in Balken"), fill: css("--tx2"), fontSize: 11 } },
      { type: "text", left: left + 8, top: "72%", style: { text: tr("Preis ct/kWh"), fill: css("--tx2"), fontSize: 11 } },
    ],
  };
}

function dhwAreas(hist, win) {
  // past charges (runs of hist.dhw) and the planned window as shaded areas in the heat grid
  const out = [];
  let a = null;
  hist.forEach((r, i) => {
    if (r.dhw && a == null) a = r.t;
    if ((!r.dhw || i === hist.length - 1) && a != null) { out.push([{ xAxis: a }, { xAxis: r.t }]); a = null; }
  });
  if (win) out.push([{ xAxis: win.start, name: tr("Warmwasser") }, { xAxis: win.end }]);
  return out;
}

// 0.73.1: the heat in the minutes without hot water, as a short dash over the hour's bar
function rateSeries(data, axis) {
  return { name: tr("Heizen ohne Warmwasser-Minuten"), type: "scatter", xAxisIndex: axis, yAxisIndex: axis, z: 6, symbol: "rect", symbolSize: [14, 3],
    data, itemStyle: { color: css("--heat2") }, tooltip: { valueFormatter: (v) => (v == null ? "–" : `${fmt(v, 2)} kW`) } };
}

// 0.75.0: heating by the heating curve alone – no controller, no storage; 0.90.0: blind to sun and
// fire, PV electricity at the feed-in tariff like the plan
// 0.132.1: heat of open return valves, in the plan and in the curve
const valveNote = (o) => ((o || {}).curve_valve_kwh > 0.05
  ? `<p class="sub">${tr("In der Heizkurve stecken {0} kWh für offene Rücklauf-Ventile (z. B. Keller), die auch der Plan mitrechnet.", [fmt(o.curve_valve_kwh, 1)])}</p>` : "");
const curveNote = (o) => ((o || {}).curve_cost_eur != null
  ? `<p class="sub">${tr("Nur Heizkurve: die Wärmepumpe stellt den Vorlauf streng nach Außentemperatur ein, ideal auf das Raumziel eingestellt; Kamin, Sonne und Raumtemperatur kennt sie nicht. Wärme = Hausverlust beim Raumziel minus Grundlast = {0} kWh, Strom nach dem gleichen Strommodell wie der Plan (Abtauungen inklusive) = {1} kWh, × Strompreis der Stunde, PV-Strom zur Einspeisevergütung. Der Plan spart dagegen {2} €.", [fmt(o.curve_heat_kwh, 1), fmt(o.curve_el_kwh, 1), fmt(o.savings_vs_curve_eur, 2)])}</p>${valveNote(o)}` : "");
// 0.81.0: one headline savings number – against normal control (controller C without storage)
const SAVE_TITLE = tr("Ersparnis gegenüber normaler Regelung");
const negNote = (v) => (v != null && v < -0.005 ? ` ${tr("· teurer als ohne Speicher: Komfort oder Prognosefehler – siehe Details")}` : "");
// 0.108.1: the curve knows no unexplained heat, so it can look cheaper or dearer than the plan
const unexplainedNote = (o) => ((o || {}).unexplained_kwh == null || Math.abs(o.unexplained_kwh) < 3 ? ""
  : `<p class="sub">${o.unexplained_kwh < 0 ? tr("Im Plan stecken {0} kWh unerklärter Wärmeverlust, den die Heizkurve nicht kennt. Das verteuert ihn in diesem Vergleich.", [fmt(-o.unexplained_kwh, 0)])
    : tr("Der Plan rechnet mit {0} kWh unerklärter Wärme, die die Heizkurve nicht kennt. Das verbilligt ihn in diesem Vergleich.", [fmt(o.unexplained_kwh, 0)])}</p>`);
const curveDetails = (o, extra = "") => ((o || {}).curve_cost_eur != null || extra
  ? `<details class="mt"><summary>${tr("Details: Vergleich mit „nur Heizkurve“")}</summary>${(o || {}).curve_cost_eur != null ? `<p class="sub">${tr("Nur Heizkurve {0} € · Plan spart dagegen {1} €. Das ist ein Vergleich mit einer Wärmepumpe ohne FloorTwin; die Zahl oben vergleicht mit FloorTwins eigener Regelung ohne Speicher.", [fmt(o.curve_cost_eur, 2), fmt(o.savings_vs_curve_eur, 2)])}</p>${valveNote(o)}${unexplainedNote(o)}` : ""}${extra}</details>` : "");
// 0.106.2: costs cover the plan's first 24 h; heat stored more or less by then belongs to the saving
const storedText = (o) => ((o || {}).stored_diff_eur == null || Math.abs(o.stored_diff_eur) < 0.005 ? ""
  : o.stored_diff_eur < 0 ? tr("inklusive {0} € für {1} kWh, die danach weniger im Haus gespeichert sind", [fmt(o.stored_diff_eur, 2), fmt(-o.stored_diff_kwh, 1)])
    : tr("inklusive +{0} € für {1} kWh, die danach zusätzlich im Haus gespeichert sind", [fmt(o.stored_diff_eur, 2), fmt(o.stored_diff_kwh, 1)]));
const storedNote = (o) => (storedText(o) ? ` (${storedText(o)})` : "");
// 0.73.1: the planned fireplace heat is free – the heat pump heats that much less
const fireSave = (o) => ((o || {}).fire_saving_eur > 0.0005 ? ` ${tr("· Kamin spart {0} €", [fmt(o.fire_saving_eur, 2)])}` : "");
const fireNote = (o) => ((o || {}).fire_heat_kwh > 0.01
  ? `<p class="sub">${tr("Kamin: {0} kWh Wärme erwartet = {1} kWh Strom, die die Wärmepumpe dafür bräuchte (Wärme ÷ COP der Stunde), × Strompreis = {2} €. Der Plan heizt schon entsprechend weniger – die Ersparnis steckt in den Plankosten und wird nicht noch einmal abgezogen.", [fmt(o.fire_heat_kwh, 1), fmt(o.fire_el_kwh, 2), fmt(o.fire_saving_eur, 2)])}</p>` : "");

function planTable(plan, costs) {
  if (!plan.length) return tr("<p class=\"sub\">Kein Speicherplan.</p>");
  const fireCol = plan.some((p) => (p.fire || 0) > 0.01);
  const pvCol = plan.some((p) => (p.pv || 0) > 0.01 || (p.pv_fc || 0) > 0.01);
  const hzCol = plan.some((p) => p.hz != null);
  const rows = plan.map((p) => `<tr><td>${hhmm(p.t)}</td><td>${fmt(p.heat, 2)}${p.rate != null ? ` <span class="sub">(${fmt(p.rate, 2)} in ${fmt((1 - (p.dhw_occ || 0)) * 60, 0)} min)</span>` : ""}</td>${hzCol ? `<td>${p.hz != null ? p.hz : ""}</td>` : ""}<td>${fmt(p.base, 2)}</td><td>${fmt(p.price, 1)}</td>${pvCol ? `<td>${(p.pv_fc || 0) > 0.01 ? fmt(p.pv_fc, 1) : ""}${(p.pv || 0) > 0.01 ? ` <span class="sub">${tr("({0} übrig)", [fmt(p.pv, 1)])}</span>` : ""}</td>` : ""}<td>${(p.dhw || 0) > 0.01 ? fmt(p.dhw, 1) : ""}</td>${fireCol ? `<td>${(p.fire || 0) > 0.01 ? fmt(p.fire, 1) : ""}</td>` : ""}`
    + `<td>${fmt(p.room, 2)}</td><td>${fmt(p.screed, 1)}</td><td>${fmt(p.supply, 1)}</td><td>${fmt(p.outdoor, 1)}</td><td>${fmt(p.cop, 2)}</td></tr>`).join("");
  const sum = byC() ? "" : costs.plan_cost_eur != null
    ? `<p class="sub">${tr("Nächste {3} h: Plan {0} € · ohne Speicher {1} € · Ersparnis {2} €", [fmt(costs.plan_cost_eur, 2), fmt(costs.baseline_cost_eur, 2), fmt(costs.savings_eur, 2), costs.hours || 24])}${storedNote(costs)}${fireSave(costs)}${negNote(costs.savings_eur)}</p>${fireNote(costs)}${curveDetails(costs, curveNote(costs))}` : "";
  return `${sum}<table class="t"><thead><tr><th>${tr("Stunde")}</th><th>${tr("Wärme kW")}</th>${hzCol ? "<th>Hz</th>" : ""}<th>${byC() ? tr("Sp.-Plan kW") : tr("ohne Sp.")}</th><th>ct/kWh</th>${pvCol ? "<th>PV kW</th>" : ""}<th>${tr("WW kW")}</th>${fireCol ? tr("<th>Kamin kW</th>") : ""}<th>${tr("Raum °C")}</th><th>${tr("Estrich")}</th><th>${tr("VL erw.")}</th><th>${tr("Außen")}</th><th>COP</th></tr></thead><tbody>${rows}</tbody></table>${hzCol ? tr("<p class=\"sub\">Hz: Verdichterfrequenz, mit der die Wärmepumpe die geplante Wärme bringt – laut gelerntem Leistungsprofil (bei Frost inklusive Abtau-Zuschlag, ohne aktuelle Vereisung). Die Frequenzgrenze stellt sie Minute für Minute nach.</p>") : ""}${plan.some((p) => p.rate != null) ? tr("<p class=\"sub\">Stunden mit Warmwasser: Wärme ist der Stundenmittelwert. Die Wärmepumpe heizt nicht gleichzeitig, sondern bringt sie in den Minuten ohne Warmwasser – in Klammern die Leistung dann; Hz gilt für diese Minuten.</p>") : ""}`;
}

/* ------------------------------------------------------------------ Modell & Fit: control loop */
const STEP_DE = { deadband: tr("Totzone"), clamp: tr("Grenze"), step: tr("Schrittbegrenzung"), start_push: tr("Startschub"), stage_down: tr("Stufe runter"), gm_direct: tr("Gradminuten direkt (GM)"), comfort_start: tr("Notstart") };
const PHASE_DE = { running: tr("läuft"), waiting_for_start: tr("wartet auf Start"), stopping: tr("geht aus") };

function loopBlocks(L) {
  const p = L.plan, g = L.gm, hp = L.hp, ctl = L.controller, ob = L.observer;
  const pause = (p.pauses || []).filter((x) => x.from > 0)[0];
  const pauseTxt = pause && L.ts ? ` ${tr("· Pause {0}–{1} h", [hh(new Date(L.ts).getTime() + pause.from * 3600e3), hh(new Date(L.ts).getTime() + pause.to * 3600e3)])}` : "";
  return {
    input: { title: tr("Ziel + Preis · PV · Wetter"), val: `${fmt(L.input.target)} °C`, sub: `${fmt(L.input.price_ct, 1)} ct · ${fmt(L.input.outdoor)} °C · ` + (L.input.fire_kw != null ? `${tr("Kamin {0} kW", [fmt(L.input.fire_kw, 1)])}` : `PV ${fmt(L.input.pv_kw, 1)} kW`), col: "--room" },
    plan: { title: tr("① Speicherplan"), val: p.heat_kw != null ? `${fmt(p.heat_kw)} kW` : "–", sub: p.status ? `${tr("spart {0} €", [fmt(p.savings_eur, 2)])}${pauseTxt}` : p.on ? tr("kein Plan") : tr("aus"), col: "--plan", active: ctl.source === "storage" },
    ctl: { title: tr("② Regelung (C)"), val: `${tr("VL")} ${fmt(ctl.outlet)} °C`, sub: `${tr("Estrich-Soll")} ${fmt(ctl.slab_target)}`, col: "--plan" },
    gm: { title: tr("③ Gradminuten-Steuerung (GM)"), val: `GM ${fmt(g.now, 0)} → ${fmt(g.target, 0)}`, sub: `${PHASE_DE[g.phase] || g.phase || "–"}${g.cap_hz != null ? tr(" · Grenze ") + g.cap_hz + " Hz" : ""}`, col: "--warn", active: true },
    hp: { title: tr("④ Wärmepumpe"), val: hp.state === "defrost" ? `${tr("Abtauung · {0} kW", [fmt(hp.heat_kw)])}` : `${hp.hz != null ? hp.hz : "–"} Hz · ${fmt(hp.heat_kw)} kW`, sub: `COP ${fmt(hp.cop, 2)} · ${hp.defrost_today != null ? hp.defrost_today : "–"} ${tr("Abtauungen")}`, col: "--heat" },
    screed: { title: tr("Estrich"), val: `${fmt(L.screed.value)} °C`, sub: `${tr("Soll")} ${fmt(L.screed.target)}`, col: "--heat" },
    room: { title: tr("Raum"), val: `${fmt(L.room.value, 2)} °C`, sub: `${tr("Ziel")} ${fmt(L.room.target)}`, col: "--room" },
    obs: { title: tr("Beobachter"), val: `${tr("Störung {0} kW", [fmt(ob.dist_kw)])}`, sub: `${tr("Lüften:")} ${ob.airing ? tr("ja") : tr("nein")} · ${ob.status || "–"}`, col: "--mu" },
  };
}

function loopSVG(W, L) {
  const B = loopBlocks(L);
  const mu = css("--mu"), heat = css("--heat"), bg = css("--card2"), tx = css("--tx");
  const blk = (id, x, y, w, h) => {
    const b = Object.assign({}, B[id]), col = css(b.col);
    if (W < 640 && id === "obs") { b.title = tr("Beobachter · Störung"); b.val = b.val.replace(tr("Störung "), ""); }
    return `<g class="blk${S.sel === id ? " sel" : ""}" data-id="${id}"><rect x="${x}" y="${y}" width="${w}" height="${h}" rx="12" fill="${bg}" stroke="${col}" stroke-width="${b.active ? 2 : 1.2}"/>`
      + `<text x="${x + 10}" y="${y + 18}" fill="${col}" font-size="11" font-weight="600">${esc(b.title)}</text>`
      + `<text x="${x + 10}" y="${y + 40}" fill="${tx}" font-size="17" font-weight="650">${esc(b.val)}</text>`
      + `<text x="${x + 10}" y="${y + 57}" fill="${mu}" font-size="10.5">${esc(b.sub)}</text></g>`;
  };
  const arr = (d, col = mu, dash = "") => `<path d="${d}" fill="none" stroke="${col}" stroke-width="1.8" ${dash} marker-end="url(#a)"/>`;
  const defs = `<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="${mu}"/></marker></defs>`;
  if (W < 640) {
    const bw = (W - 30) / 2, bh = 66, full = W - 20;
    let s = `<svg viewBox="0 0 ${W} 520" width="100%">${defs}`;
    s += blk("input", 10, 10, full, bh) + blk("plan", 10, 96, full, bh) + blk("ctl", 10, 182, full, bh) + blk("gm", 10, 268, full, bh);
    s += blk("hp", 10, 354, bw, bh) + blk("screed", 20 + bw, 354, bw, bh) + blk("obs", 10, 440, bw, bh) + blk("room", 20 + bw, 440, bw, bh);
    [76, 162, 248, 334].forEach((y0) => { s += arr(`M${W / 2},${y0 + 2} L${W / 2},${y0 + 18}`); });
    s += arr(`M${10 + bw + 2},387 L${18 + bw},387`, heat);
    s += arr(`M${20 + bw * 1.5},422 L${20 + bw * 1.5},438`, heat);
    s += arr(`M${18 + bw},473 L${12 + bw},473`);
    s += arr(`M8,473 C-2,473 -2,129 8,129`, mu, 'stroke-dasharray="3 3"');
    return s + "</svg>";
  }
  const bw = 200, bh = 70;
  const xs = [20, 20 + (W - 40 - bw) / 3, 20 + (2 * (W - 40 - bw)) / 3, W - 20 - bw];
  let s = `<svg viewBox="0 0 ${W} 300" width="100%">${defs}`;
  s += blk("input", xs[0], 20, bw, bh) + blk("plan", xs[1], 20, bw, bh) + blk("ctl", xs[2], 20, bw, bh) + blk("gm", xs[3], 20, bw, bh);
  s += blk("hp", xs[3], 150, bw, bh) + blk("screed", xs[2], 150, bw, bh) + blk("room", xs[1], 150, bw, bh) + blk("obs", xs[0], 150, bw, bh);
  for (let i = 0; i < 3; i++) s += arr(`M${xs[i] + bw + 2},55 L${xs[i + 1] - 4},55`);
  s += arr(`M${xs[3] + bw / 2},92 L${xs[3] + bw / 2},146`, heat);
  [3, 2, 1].forEach((i) => { s += arr(`M${xs[i] - 2},185 L${xs[i - 1] + bw + 4},185`, i > 1 ? heat : mu); });
  const gx = (xs[0] + bw + xs[1]) / 2;
  s += arr(`M${xs[0] + bw / 2},222 L${xs[0] + bw / 2},260 L${gx},260 L${gx},80 L${xs[1] - 4},80`, mu, 'stroke-dasharray="3 3"');
  s += `<text x="${xs[0] + bw / 2 + 8}" y="278" fill="${mu}" font-size="11">${tr("Zustand (Raum, Estrich) → Plan")}</text>`;
  return s + "</svg>";
}

function kv(label, val) { return `<div><div class="k">${esc(label)}</div><div class="v">${val}</div></div>`; }

function loopDetail(L) {
  const p = L.plan, g = L.gm, hp = L.hp, ctl = L.controller, ob = L.observer;
  const D = {
    input: [tr("Eingänge"), [kv(tr("Ziel"), `${fmt(L.input.target)} <small>°C</small>`), kv(tr("Preis jetzt"), `${fmt(L.input.price_ct, 1)} <small>ct</small>`),
      kv(tr("Außen"), `${fmt(L.input.outdoor)} <small>°C</small>`), kv("PV", `${fmt(L.input.pv_kw, 2)} <small>kW</small>`)]],
    plan: [tr("① Speicherplan – Details"), [kv(tr("Wärme jetzt"), `${fmt(p.heat_kw)} <small>kW</small>`), kv(tr("Ersparnis"), `${fmt(p.savings_eur, 2)} <small>${FT_CUR}</small>`),
      ...(p.curve_cost_eur != null ? [kv(tr("Nur Heizkurve"), `${fmt(p.curve_cost_eur, 2)} <small>${tr("€ · Plan spart {0} €", [fmt(p.savings_vs_curve_eur, 2)])}</small>`)] : []),
      kv(tr("Preise bekannt"), `${p.prices_known_hours != null ? p.prices_known_hours : "–"} <small>h</small>`), kv(tr("Rechenzeit"), `${fmt(p.solve_ms, 0)} <small>ms</small>`)]],
    ctl: [tr("② Regelung (C) – Details"), [kv(tr("Vorlauf"), `${fmt(ctl.outlet)} <small>°C</small>`), kv(tr("Estrich-Soll"), `${fmt(ctl.slab_target)} <small>°C</small>`),
      kv(tr("Abweichung"), `${fmt(ctl.error, 2)} <small>K</small>`), kv(tr("Schritte"), `<small>${esc((ctl.steps || []).map((x) => STEP_DE[x] || x).join(", ") || tr("keine"))}</small>`)]],
    gm: [tr("③ Gradminuten-Steuerung (GM) – Details"), [kv(tr("Gradminuten (GM) jetzt"), fmt(g.now, 0)), kv(tr("Ziel"), fmt(g.target, 0)),
      kv(tr("Grenze / Ist"), `${g.cap_hz != null ? g.cap_hz : "–"} <small>/ ${g.hz != null ? g.hz : "–"} Hz</small>`), kv(tr("Push"), `${g.push_k > 0 ? "+" : ""}${fmt(g.push_k, 2)} <small>K</small>`)]],
    hp: [tr("④ Wärmepumpe – Details"), [kv(tr("Frequenz"), `${hp.hz != null ? hp.hz : "–"} <small>Hz</small>`), kv(tr("Wärme"), `${fmt(hp.heat_kw)} <small>kW</small>`),
      kv(tr("Vorlauf / Rücklauf"), `${fmt(hp.outlet)} <small>/ ${fmt(hp.inlet)} °C</small>`), kv(tr("COP (Plan)"), fmt(hp.cop, 2))]],
    screed: [tr("Estrich"), [kv(tr("Estrich"), `${fmt(L.screed.value, 2)} <small>°C</small>`), kv(tr("Soll"), `${fmt(L.screed.target, 2)} <small>°C</small>`)]],
    room: [tr("Raum"), [kv(tr("Raum"), `${fmt(L.room.value, 2)} <small>°C</small>`), kv(tr("Ziel"), `${fmt(L.room.target)} <small>°C</small>`)]],
    obs: [tr("Beobachter – Details"), [kv(tr("Störung"), `${fmt(ob.dist_kw, 2)} <small>kW</small>`), kv(tr("Raum gefiltert"), `${fmt(ob.room, 2)} <small>°C</small>`),
      kv(tr("Estrich"), `${fmt(ob.screed, 2)} <small>°C</small>`), kv(tr("Innovation"), `${fmt(ob.innovation, 3)} <small>K</small>`)].concat(L.input.fire_kw != null
      ? [kv(tr("Kamin (bekannt)"), `${fmt(L.input.fire_kw, 1)} <small>kW</small>`)] : [])],
  };
  const d = D[S.sel] || D.gm;
  // 0.73.0: how the frequency arises (wanted heat, defrost allowance, profile, icing, hold)
  const chain = (S.sel === "hp" || S.sel === "gm") && (L.hz_chain || []).length
    ? `<h4 class="mt">${tr("So entsteht die Frequenz")}</h4><ul class="lines">${L.hz_chain.map((l) => `<li>${md(l)}</li>`).join("")}</ul>` : "";
  return `<h3>${esc(d[0])}</h3><div class="grid g-4">${d[1].join("")}</div>${chain}<div id="gmc" class="chart" style="height:150px;margin-top:8px"></div>`;
}

function detailChart() {
  const el = $("#gmc");
  if (!el) return;
  const hist = (S.timeline && S.timeline.history) || [];
  const pick = { gm: ["gm", tr("GM"), css("--warn")], hp: ["hz", "Hz", css("--heat")], ctl: ["setpoint", tr("Vorlauf-Soll °C"), css("--plan")],
    room: ["room", tr("Raum °C"), css("--room")], screed: ["screed", tr("Estrich °C"), css("--heat")], obs: ["room", tr("Raum °C"), css("--room")],
    plan: ["heat", tr("Wärme kW"), css("--heat")], input: ["outdoor", tr("Außen °C"), css("--plan")] }[S.sel] || ["gm", tr("GM"), css("--warn")];
  const mu = css("--mu"), line = css("--line");
  const c = chart(el);
  const marks = S.sel === "gm" && S.loop && S.loop.gm.start != null
    ? { symbol: "none", silent: true, lineStyle: { color: mu, type: "dashed" }, label: { color: mu, fontSize: 10, position: "insideStartTop", formatter: "Start {c}" }, data: [{ yAxis: S.loop.gm.start }] } : undefined;
  c.setOption({
    animation: false, grid: { left: 40, right: 12, top: 10, bottom: 22 },
    xAxis: { type: "time", axisLabel: { color: mu, formatter: (v) => `${hh(v)}h` }, axisLine: { lineStyle: { color: line } }, splitLine: { show: false } },
    yAxis: { scale: true, axisLabel: { color: mu }, splitLine: { lineStyle: { color: line, type: "dashed" } } },
    tooltip: { trigger: "axis", backgroundColor: css("--card2"), borderColor: line, textStyle: { color: css("--tx"), fontSize: 12 }, valueFormatter: (v) => fmt(v, 1) },
    series: [{ name: pick[1], type: "line", showSymbol: false, connectNulls: true, data: hist.map((r) => [r.t, r[pick[0]]]), lineStyle: { color: pick[2], width: 1.6 }, itemStyle: { color: pick[2] }, markLine: marks }],
  });
}

function renderLoop(root) {
  const L = S.loop;
  if (!L || !L.available) {
    root.innerHTML = `<div class="card"><h3>${tr("Noch keine Daten")}</h3></div>`;
    return;
  }
  root.innerHTML = `
    <div class="card"><h3>${tr("Regelkreis jetzt")} <span class="sub">${tr("– Block antippen für Details")}</span></h3><div id="loop"></div></div>
    <div class="grid g-why mt"><div class="card" id="detail"></div><div class="card"><h3>${tr("Warum?")}</h3>${whyHTML(S.why && S.why.items)}</div></div>
    ${fitHTML(S.fit)}${learnedHTML(S.extras)}${glossaryHTML(S.extras)}`;
  wireActions(root);
  wireModel(root);
  drawLearned(S.extras);
  const draw = () => {
    const el = $("#loop");
    el.innerHTML = loopSVG(Math.min(width(el), 1220), L);
    el.querySelectorAll(".blk").forEach((g) => g.addEventListener("click", () => {
      S.sel = g.dataset.id;
      disposeCharts();
      draw();
    }));
    $("#detail").innerHTML = loopDetail(L);
    detailChart();
  };
  draw();
}

/* 0.69.0: switched circuits and the daily profile of the unexplained heat; the glossary */
function learnedHTML(X) {
  const V = (X || {}).valves || {}, G = (X || {}).gains || {}, P = (X || {}).profiles || {};
  const hasP = (P.sun_pct || []).length || (P.house_kw || []).length;
  if (!V.configured && !G.lines?.length && !(G.hourly_kw || []).length && !hasP) return "";
  const li = (lines) => `<ul class="lines">${lines.map((l) => `<li>${md(l)}</li>`).join("")}</ul>`;
  const v = V.configured ? `<div><h4>${tr("Geschaltete Kreise (Rücklauf-Ventile / Raumthermostate)")}</h4>${li(V.lines)}${(V.hourly_pct || []).length ? `<div id="valvebar" class="chart" style="height:${chartH(170)}px"></div><p class="sub">${tr("Wirksamer Offen-Anteil je Tagesstunde (für die Vorhersage).")}</p>` : ""}</div>` : "";
  const g = (G.lines || []).length || (G.hourly_kw || []).length ? `<div><h4>${tr("Tagesprofil &amp; Lüften")}</h4>${li(G.lines || [])}${(G.hourly_kw || []).length ? `<div id="gainbar" class="chart" style="height:${chartH(170)}px"></div><p class="sub">${tr("Unerklärte Wärme je Stunde (UTC), kW.")}</p>` : ""}</div>` : "";
  // 0.95.0: sun protection's daily course and the household per hour (both local time)
  const sp = (P.sun_pct || []).length ? `<div><h4>${tr("Sonnenschutz über den Tag")}</h4><div id="sunbar" class="chart" style="height:${chartH(170)}px"></div><p class="sub">${tr("Anteil geschlossen, während die Sonne scheint (letzte 4 Wochen, Ortszeit). Die Vorhersage nimmt die erste Stunde den Zustand von jetzt, danach diesen Verlauf.")}</p></div>` : "";
  const hp = (P.house_kw || []).length ? `<div><h4>${tr("Haushalt über den Tag")}</h4><div id="housebar" class="chart" style="height:${chartH(170)}px"></div><p class="sub">${tr("Stromverbrauch ohne Wärmepumpe je Stunde (Ortszeit), kW; der Speicherplan zieht ihn von der PV-Prognose ab. Lücken: noch zu wenige Tage, dort gilt der feste Wert {0} kW.", [fmt(P.house_fixed_kw, 2)])}</p></div>` : "";
  return `<div class="card mt"><h3>${tr("Gelernte Einflüsse")}</h3><div class="grid g-why">${v}${g}${sp}${hp}</div></div>`;
}
function hourBars(el, vals, col, unit) {
  chart(el).setOption({ animation: false, tooltip: tip({ valueFormatter: (v) => `${fmt(v, unit === "%" ? 0 : 2)} ${unit}` }), grid: { left: 40, right: 10, top: 10, bottom: 22 },
    xAxis: { type: "category", data: vals.map((_, h) => String(h).padStart(2, "0")), axisLabel: { color: css("--mu"), interval: 3 }, axisTick: { show: false }, axisLine: { lineStyle: { color: css("--line") } } },
    yAxis: axisY({ scale: false, axisLabel: { color: css("--mu"), formatter: (v) => fmt(v, unit === "%" ? 0 : 1) } }),
    series: [{ type: "bar", name: unit, data: vals, itemStyle: { color: col, opacity: 0.85 } }] });
}
function drawLearned(X) {
  if (!X) return;
  if ($("#valvebar")) hourBars($("#valvebar"), X.valves.hourly_pct, css("--dhw"), "%");
  if ($("#gainbar")) hourBars($("#gainbar"), X.gains.hourly_kw, css("--fire"), "kW");
  if ($("#sunbar")) hourBars($("#sunbar"), X.profiles.sun_pct, css("--warn"), "%");
  if ($("#housebar")) hourBars($("#housebar"), X.profiles.house_kw, css("--plan"), "kW");
}
function glossaryHTML(X) {
  const G = (X || {}).glossary || [];
  return G.length ? `<details class="card mt"><summary><b>${tr("Was bedeuten die Begriffe?")}</b></summary><ul class="lines">${G.map((l) => `<li>${md(l)}</li>`).join("")}</ul></details>` : "";
}

/* ------------------------------------------------------------------ Modell & Fit (0.66.0) */
function md(s) { return esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>"); }
function recTable(rec, wide = []) {
  if (!rec || !rec.rows || !rec.rows.length) return "";
  const cell = (v, c) => {
    const w = wide.includes(c) ? ' class="wrap"' : "";
    if (v == null || v === "") return `<td${w}>–</td>`;
    return typeof v === "number" ? `<td${w}>${num(v)}</td>` : `<td class="${w ? "wrap" : "txt"}">${esc(v)}</td>`;
  };
  return `<div class="scroll"><table class="t"><thead><tr>${rec.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>`
    + rec.rows.map((r) => `<tr>${r.map((v, i) => cell(v, rec.columns[i])).join("")}</tr>`).join("") + "</tbody></table></div>";
}
function selChips(kind, opts, cur) {
  return `<div class="chips sel" data-kind="${kind}">${opts.map((o) => `<button data-v="${o[0]}" class="${o[0] === cur ? "on" : ""}">${o[1]}</button>`).join("")}</div>`;
}
const EVAL_RANGES = [[1, "24 h"], [3, tr("3 T")], [7, tr("7 T")], [14, tr("14 T")], [0, tr("alles")]];
function fitHTML(F) {
  if (!F) return "";
  const ing = S.meta && S.meta.ingress;
  const kp = `<div class="kpis">${kpi(tr("Datenbasis"), F.data_days != null ? `${fmt(F.data_days, 0)} <small>${tr("Tage")}</small>` : "–")}
    ${kpi(tr("Nächster Lauf"), F.enabled ? esc(F.next_run) : tr("aus"))}
    ${kpi(tr("Regler nutzt"), F.uses_fitted ? tr("gefitteten Satz") : tr("festen Satz"), "<code>two_node_params_source</code>")}</div>`;
  const changes = F.changes && F.changes.length ? `<ul class="lines">${F.changes.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>` : "";
  const params = F.params ? `<details class="mt"><summary><b>${tr("Details des letzten Laufs")}</b> <span class="sub">${tr("(Parametersätze)")}</span></summary>${recTable(F.params, [tr("Bedeutung")])}${changes}</details>` : "";
  const hist = F.history && F.history.rows.length ? `<details class="mt"><summary><b>${tr("Bisherige Läufe")}</b> <span class="sub">(${F.history.rows.length})</span></summary>${recTable(F.history, [tr("Begründung")])}</details>` : "";
  const fit = `<div class="card mt"><h3>${tr("Nächtlicher Fit")}</h3><p class="msgbox ${esc(F.level)}">${esc(F.text)}</p>${kp}
    <div>${actionBtn("fit_now", F.requested ? tr("Fit angefordert") : tr("Fit jetzt starten"), { primary: true, disabled: F.requested })} <span class="act-msg sub"></span></div>${actionNote()}
    <p class="sub">${tr("Startdaten (")}<code>two_node_seed.csv.gz</code>${tr(") hochladen: Seite")} <a href="#/einstellungen">${tr("Einstellungen")}</a>.</p>${params}${hist}</div>`;
  const pvLines = [F.pv_shift, F.pv_profile].filter(Boolean).map(v => `<p class="sub">${esc(v.text)}</p>`).join("");
  return fit + (pvLines ? `<div class="card mt"><h3>${tr("PV-Prognose")}</h3>${pvLines}</div>` : "")
    + (F.missing_heat ? `<div class="card mt"><h3>${tr("Fehlende Wärme")}</h3><p class="sub">${esc(F.missing_heat.text)}</p><p class="sub">${F.missing_heat.used ? tr("Der Speicherplan rechnet damit.") : tr("Wird nur protokolliert und beeinflusst weder Plan noch Regelung.")}</p></div>` : "") + compareHTML(F.compare) + `<div class="grid g-why mt">${evalHTML()}${exportHTML(ing)}</div>`;
}
function compareHTML(C) {
  if (!C || !C.available) return "";
  let body;
  if (C.status === "ok") {
    const rows = C.rows.map((r) => `<tr><td>${esc(r.name)}</td><td>${r.days == null ? "–" : r.days}</td><td>${r.n_train == null ? "–" : r.n_train}</td>`
      + `<td>${r.at_min == null ? "–" : `${fmt(r.at_min, 1)} … ${fmt(r.at_max, 1)}`}</td><td>${fmt(r.mae_new, 3)}</td><td>${fmt(r.mae_cold, 3)}</td>`
      + `<td>${r.duration_s == null ? "–" : fmt(r.duration_s, 0)}</td><td class="wrap">${esc(r.note || "")}</td></tr>`).join("");
    body = `<div class="scroll"><table class="t"><thead><tr><th>${tr("Fenster")}</th><th>${tr("Tage")}</th><th>${tr("Trainings&shy;fenster")}</th><th>${tr("Außen °C")}</th><th>${tr("MAE 4 h neueste Tage")}</th><th>${tr("MAE 4 h kälteste Tage")}</th><th>${tr("Rechenzeit s")}</th><th>${tr("Hinweis")}</th></tr></thead><tbody>${rows}</tbody></table></div>`
      + (C.cold_days && C.cold_days.length ? `<p class="sub">${tr("Kälteste Heiztage (")}${fmt(C.cold_at, 1)} ${tr("°C im Mittel):")} ${C.cold_days.map(esc).join(", ")} ${tr("· gerechnet")} ${esc(C.ts)} UTC</p>` : "")
      + (C.better_label ? `<p class="msgbox info">${tr("Genauer:")} <b>${esc(C.better_label)}</b> ${tr("(Mittel aus beiden Prüfungen, kleiner ist besser).")}</p>` : "");
  } else if (C.status) {
    body = `<p class="warnbox">${tr("Vergleich nicht möglich:")} ${esc(C.reason || "–")}</p>`;
  } else {
    body = tr("<p class=\"sub\">Noch kein Vergleich – er läuft nach „Übernehmen“ im Datenimport oder per Knopf.</p>");
  }
  return `<div class="card mt"><h3>${tr("Fenster-Vergleich")}</h3>
    <p class="sub">${tr("Fit über {0} Tage gegen den Fit über alle Heiztage (Datenimport + HA), geprüft an denselben zurückgehaltenen Tagen: den neuesten und den kältesten. Umgestellt wird nur per Knopf.", [C.short_days])}</p>
    <p>${tr("Aktuell:")} <b>${esc(C.current_label)}</b></p>${body}
    <div>${actionBtn("compare_run", S.fit.compare_requested ? tr("Vergleich angefordert") : tr("Vergleich neu rechnen"), { disabled: S.fit.compare_requested })}
    ${actionBtn("fit_window_long", tr("Ganzen Zeitraum verwenden"), { disabled: C.uses_long, confirm: tr("Den Fit künftig über den ganzen Zeitraum rechnen? Das ändert die Option two_node_fit_use_import.") })}
    ${actionBtn("fit_window_short", `${C.short_days} ${tr("Tage behalten")}`, { disabled: !C.uses_long, confirm: `${tr("Den Fit künftig über {0} Tage rechnen? Das ändert die Option two_node_fit_use_import.", [C.short_days])}` })}
    <span class="act-msg sub"></span></div>${actionNote()}</div>`;
}
function evalHTML() {
  const R = S.evalRes;
  let out = "";
  if (R && R.days === S.evalDays) {
    out = R.available
      ? `<ul class="lines">${R.lines.map((l) => `<li>${md(l)}</li>`).join("")}</ul>`
        + (R.table && R.table.rows.length ? `<details class="mt"><summary class="sub">${tr("Alle Zahlen")}</summary>${recTable(R.table)}</details>` : "")
        + `<p class="sub">${tr("gerechnet")} ${esc(R.computed || "")} ${tr("(5 min zwischengespeichert)")}</p>`
      : tr("<p class=\"sub\">Noch kein Log vorhanden.</p>");
  }
  return `<div class="card" id="evalcard"><h3>${tr("Log-Auswertung")}</h3>
    <p class="sub">${tr("Genauigkeit, Komfort, Zustände und Vergleich mit der laufenden Heizung, in Worten.")}</p>
    ${selChips("eval", EVAL_RANGES, S.evalDays)}<div><button class="btn act" id="evalbtn">${tr("Auswerten")}</button> <span class="sub" id="evalmsg"></span></div><div id="evalout">${out}</div></div>`;
}
function exportHTML(ing) {
  const body = ing
    ? `${selChips("exp", EVAL_RANGES.map((r) => [r[0], r[0] === 1 ? tr("1 Tag") : r[0] === 0 ? tr("alles") : `${r[0]} ${tr("Tage")}`]), S.expDays)}
       <div><a class="btn act" id="expbtn" href="./api/export?days=${S.expDays}" download>${tr("Export herunterladen")}</a></div>`
    : tr("<p class=\"sub\">Der Export enthält die Optionen und ist nur über Home Assistant (Seitenleiste „FloorTwin“) erreichbar.</p>");
  return `<div class="card"><h3>${tr("Export für die Analyse")}</h3>
    <p class="sub">${tr("Ein ZIP mit allen gelernten Daten und Kurven, dem aktuellen Speicherplan, den Optionen und dem Regel-Log (JSON und CSV). Die README im ZIP erklärt jede Datei. Enthält keine Passwörter oder Tokens. Zeitraum = Log-Zeitraum.")}</p>${body}</div>`;
}
function wireModel(root) {
  root.querySelectorAll(".chips.sel button").forEach((b) => b.addEventListener("click", () => {
    const kind = b.parentElement.dataset.kind, v = Number(b.dataset.v);
    b.parentElement.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
    if (kind === "eval") {
      S.evalDays = v;
      const out = $("#evalout");
      if (out && !(S.evalRes && S.evalRes.days === v)) out.innerHTML = "";
    } else {
      S.expDays = v;
      const a = $("#expbtn");
      if (a) a.href = `./api/export?days=${v}`;
    }
  }));
  const btn = $("#evalbtn");
  if (btn) btn.addEventListener("click", async () => {
    btn.disabled = true;
    $("#evalmsg").textContent = tr("wird ausgewertet …");
    try {
      S.evalRes = await getJSON(`./api/evaluation?days=${S.evalDays}`);
      $("#evalcard").outerHTML = evalHTML();
      wireModel(root);
    } catch (e) {
      $("#evalmsg").textContent = e.message;
      btn.disabled = false;
    }
  });
}

/* ------------------------------------------------------------------ time range (Verlauf, Wärmepumpe) */
const RANGES = [[6, "6 h"], [24, "24 h"], [72, "3 T"], [168, "7 T"]];
function storedHours() {
  try { const h = Number(localStorage.getItem("ft-hours")); if (RANGES.some((r) => r[0] === h)) return h; } catch (e) { /* no storage */ }
  return 24;
}
function rangeChips() {
  return `<div class="chips">${RANGES.map((r) => `<button data-h="${r[0]}" class="${r[0] === S.hours ? "on" : ""}">${r[1]}</button>`).join("")}</div>`;
}
function wireChips(root) {
  root.querySelectorAll(".chips button").forEach((b) => b.addEventListener("click", () => {
    S.hours = Number(b.dataset.h);
    try { localStorage.setItem("ft-hours", String(S.hours)); } catch (e) { /* no storage */ }
    show();
  }));
}
function timeLabel(v) { return S.hours > 24 ? `${dayMonth(new Date(v).getDate(), new Date(v).getMonth() + 1)} ${hh(v)}h` : `${hh(v)}h`; }
function tip(extra = {}) {
  return Object.assign({ trigger: "axis", backgroundColor: css("--card2"), borderColor: css("--line"), textStyle: { color: css("--tx"), fontSize: 12 },
    valueFormatter: (v) => fmt(v, 2) }, extra);
}
function ln(name, data, col, o = {}) {
  return Object.assign({ name, type: "line", showSymbol: false, connectNulls: false, data, lineStyle: { color: col, width: 1.8 }, itemStyle: { color: col } }, o);
}
function axisY(extra = {}) {
  return Object.assign({ scale: true, axisLabel: { color: css("--mu"), formatter: (v) => fmt(v, 1) }, splitLine: { lineStyle: { color: css("--line"), type: "dashed" } } }, extra);
}
function axisX(extra = {}) {
  return Object.assign({ type: "time", axisLabel: { color: css("--mu"), formatter: timeLabel, hideOverlap: true }, axisLine: { lineStyle: { color: css("--line") } },
    splitLine: { show: false }, axisTick: { show: false } }, extra);
}
function legendOpt() { return { type: "scroll", top: 0, pageIconColor: css("--tx2"), pageTextStyle: { color: css("--mu") }, textStyle: { color: css("--mu"), fontSize: 11 }, itemWidth: 22, itemHeight: 3, icon: "rect" }; }
function chartCard(id, title, h, note = "") {
  return `<div class="card"><h3>${esc(title)}</h3><div id="${id}" class="chart" style="height:${h}px"></div>${note ? `<p class="sub">${note}</p>` : ""}</div>`;
}
function num(v) { return decMark(String(+Number(v).toFixed(2))).replace(/^-/, "−"); }
function chartH(h) { return window.innerWidth < 760 ? Math.round(h * 0.85) : h; }

/* ------------------------------------------------------------------ Verlauf */
function renderHistory(root) {
  const H = S.history || {};
  const pts = H.points || [];
  if (!H.available) {
    root.innerHTML = `${rangeChips()}<div class="card"><h3>${tr("Noch keine Daten im Zeitraum")}</h3></div>`;
    wireChips(root);
    return;
  }
  const st = H.stats || {};
  const k = (label, val, sub) => `<div class="card"><div class="k">${label}</div><div class="v">${val}</div><div class="sub">${sub}</div></div>`;
  root.innerHTML = `${rangeChips()}
    <div class="grid g-cards">
      ${k(tr("Raum"), `${fmt(st.room_mean, 2)} <small>${tr("°C Mittel")}</small>`, `${fmt(st.room_min, 2)} … ${fmt(st.room_max, 2)} °C`)}
      ${k(tr("Abweichung"), `${fmt(st.dev_mean, 2)} <small>K</small>`, tr("mittlerer Abstand zum Ziel"))}
      ${k(tr("Wärme Heizen"), `${fmt(st.heat_kwh, 1)} <small>kWh</small>`, `${tr("von der Wärmepumpe in den Estrich · Warmwasser {0} kWh separat", [fmt(st.heat_dhw_kwh, 1)])}`)}
      ${k(tr("Außen"), `${fmt(Math.min(...pts.map((p) => p.outdoor).filter((x) => x != null)), 1)} … ${fmt(Math.max(...pts.map((p) => p.outdoor).filter((x) => x != null)), 1)} <small>°C</small>`, tr("Spanne im Zeitraum"))}
    </div>
    <div class="mt">${chartCard("hc", tr("Raum und Vorlauf/Estrich"), chartH(600), tr("Planwerte gelten fürs Stundenende und sind deshalb um 1 h nach rechts versetzt. Estrich-Soll von Regelung (C) nur, wo kein Speicherplan lief."))}</div>`;
  wireChips(root);
  const T = (key) => pts.map((p) => [p.t, p[key]]);
  const plan = H.plan || [];
  const c = chart($("#hc"));
  const grids = [{ top: 40, height: "36%" }, { top: "54%", height: "36%" }];
  c.setOption({
    animation: false, legend: legendOpt(), tooltip: tip(), axisPointer: { link: [{ xAxisIndex: "all" }] },
    grid: grids.map((g) => ({ left: 44, right: 44, ...g })),
    dataZoom: [{ type: "inside", xAxisIndex: [0, 1] }],
    xAxis: [axisX({ gridIndex: 0, axisLabel: { show: false } }), axisX({ gridIndex: 1 })],
    yAxis: [axisY({ gridIndex: 0 }), axisY({ gridIndex: 0, position: "right", splitLine: { show: false } }), axisY({ gridIndex: 1 }),
      axisY({ gridIndex: 1, position: "right", min: 0, scale: false, splitLine: { show: false } })],
    series: [
      ln(tr("Raum"), T("room"), css("--room"), { xAxisIndex: 0, yAxisIndex: 0, lineStyle: { color: css("--room"), width: 2.2 } }),
      ln(tr("Ziel"), T("target"), css("--tx2"), { xAxisIndex: 0, yAxisIndex: 0, step: "end", lineStyle: { color: css("--tx2"), width: 1.2, type: [6, 4] } }),
      ln(tr("Raum Plan"), plan.map((p) => [p.t, p.room]), css("--plan"), { xAxisIndex: 0, yAxisIndex: 0, lineStyle: { color: css("--plan"), width: 1.6, type: [2, 3] } }),
      ln(tr("Außen"), T("outdoor"), css("--mu"), { xAxisIndex: 0, yAxisIndex: 1, lineStyle: { color: css("--mu"), width: 1 } }),
      ln(tr("Vorlauf FloorTwin"), T("setpoint"), css("--heat"), { xAxisIndex: 1, yAxisIndex: 2, step: "end" }),
      ln(tr("Vorlauf Ist"), T("outlet"), css("--heat2"), { xAxisIndex: 1, yAxisIndex: 2, lineStyle: { color: css("--heat2"), width: 1.2 } }),
      ln(tr("Estrich"), T("screed"), css("--warn"), { xAxisIndex: 1, yAxisIndex: 2, lineStyle: { color: css("--warn"), width: 2 } }),
      ln(tr("Estrich-Soll"), T("slab_target"), css("--warn"), { xAxisIndex: 1, yAxisIndex: 2, lineStyle: { color: css("--warn"), width: 1.2, type: [6, 4] } }),
      ln(tr("Estrich Plan"), plan.map((p) => [p.t, p.screed]), css("--plan"), { xAxisIndex: 1, yAxisIndex: 2, lineStyle: { color: css("--plan"), width: 1.6, type: [2, 3] } }),
      // 0.76.1: PV and wind on the right axis of the lower panel
      ...(pts.some((p) => (p.pv || 0) > 0.01) ? [ln("PV kW", T("pv"), css("--cheap"), { xAxisIndex: 1, yAxisIndex: 3, lineStyle: { color: css("--cheap"), width: 1 }, areaStyle: { color: css("--cheap"), opacity: 0.2 } })] : []),
      ...(pts.some((p) => p.wind != null) ? [ln(tr("Wind m/s"), T("wind"), css("--mu"), { xAxisIndex: 1, yAxisIndex: 3, lineStyle: { color: css("--mu"), width: 1, type: [2, 3] } })] : []),
    ],
    graphic: [
      { type: "text", left: 52, top: 42, style: { text: tr("Raum °C · Außen rechts"), fill: css("--tx2"), fontSize: 11 } },
      { type: "text", left: 52, top: "55%", style: { text: tr("Vorlauf / Estrich °C") + (pts.some((p) => (p.pv || 0) > 0.01 || p.wind != null) ? tr(" · PV kW / Wind m/s rechts") : ""), fill: css("--tx2"), fontSize: 11 } },
    ],
  });
}

/* ------------------------------------------------------------------ Wärmepumpe */
const KIND_DE = { fixed_speed: tr("Ein/Aus"), stepped: tr("Stufen"), modulating: tr("modulierend"), unknown: tr("noch unbekannt") };
const HUM_DE = { dry: tr("trocken"), humid: tr("feucht"), wet: tr("nass"), na: "–" };
const FL_STATUS = { limiting: tr("begrenzt"), shadow: tr("Schatten"), defrost: tr("Abtauung"), dhw: tr("Warmwasser"), off: tr("aus"), released: tr("frei") };

function kpi(label, val, sub = "") { return `<div><div class="k">${esc(label)}</div><div class="v">${val}</div>${sub ? `<div class="sub">${sub}</div>` : ""}</div>`; }

function hpProfileHTML(P) {
  if (!P.configured) return `<div class="card"><h3>${tr("Verdichter-Leistungsprofil")}</h3><p class="sub">${tr("Trage in der Konfiguration")} <code>hp_compressor_frequency_entity</code> ${tr("ein (Verdichterfrequenz in Hz). FloorTwin lernt dann aus dem HA-Verlauf, welche Wärme der Verdichter bei welcher Frequenz und Quellentemperatur liefert.")}</p></div>`;
  if (!P.available) return `<div class="card"><h3>${tr("Verdichter-Leistungsprofil")}</h3><p class="sub">${tr("Noch keine Daten – das erste Lernen aus dem Verlauf läuft im Hintergrund.")}</p></div>`;
  const src = P.source === "brine" ? tr("Sole ein") : tr("Außen");
  let formula = "";
  if (P.calibrated && P.coef) {
    const c = P.coef;
    formula = `${tr("Wärme = {0} + {1}·f", [fmt(c.a, 2), fmt(c.b, 4)])}` + (P.uses_temperature ? ` + ${fmt(c.c, 3)}·T + ${fmt(c.d, 5)}·f·T` : "")
      + ` <span class="mu">(kW; f in Hz, T = ${src} °C; ±${fmt(P.rmse_kw, 2)} kW)</span>`;
  }
  const need = P.need || {};
  const status = P.calibrated ? `<p class="formula">${formula}</p>`
    : `<p class="sub">${tr("Noch nicht kalibriert: nötig sind {0} Klassen (je {1} min) über mindestens {2} Hz.", [need.bins, fmt(need.bin_minutes, 0), fmt(need.freq_range_hz, 0)])}</p>`;
  const mh = P.min_heat || {};
  const hint = mh.hint_kw != null
    ? `<p class="sub">${tr("Kleinste Dauerleistung bei {0} °C:", [fmt(mh.outdoor)])} <b>${fmt(mh.hint_kw, 2)} kW</b> ${tr("– eingestellt")} <code>hp_min_heat_kw</code> = ${fmt(mh.current_kw, 1)} kW${mh.from_profile ? tr(" (der Speicherplan nimmt kleinste und größte Leistung jeder Stunde aus diesem Profil; der Wert gilt für Regelung (C) ohne Plan)") : ""}.</p>` : "";
  return `<div class="card"><h3>${tr("Verdichter-Leistungsprofil")}</h3>
      <div class="grid g-4">${kpi(tr("Verdichter"), esc(KIND_DE[P.kind] || P.kind || "–"))}${kpi(tr("Stationäre Laufzeit"), `${fmt(P.minutes / 60, 0)} <small>h</small>`)}${kpi(tr("Klassen"), String(P.bins))}${kpi(tr("Kalibriert"), P.calibrated ? tr("ja") : tr("nein"))}</div>
      ${status}<div id="hp-scatter" class="chart" style="height:${chartH(340)}px"></div>
      <p class="sub">${tr("Punkte = Klassen (5 Hz × 2 K), Größe = Minuten, Farbe = {0}-Temperatur; Linien = gelernte Kennlinie je Temperatur. Nur stationäre Heizminuten (nicht im Anlauf, nicht um die Abtauung, kein Warmwasser).", [src])}</p></div>
    <div class="grid g-why mt">
      <div class="card"><h3>${tr("Leistung je Temperatur")}</h3><div class="scroll">${perTempTable(P, src)}</div>${hint}</div>
      ${chartCard("hp-hist", tr("Frequenzverteilung"), chartH(300), tr("Stationäre Minuten je Temperaturklasse und Frequenz, je Zeile relativ zur häufigsten Frequenz – helle Felder sind die Stufen der Wärmepumpe."))}
    </div>`;
}

function perTempTable(P, src) {
  const rows = P.per_temp || [];
  if (!rows.length) return '<p class="sub">–</p>';
  const net = rows.some((r) => r.plan_max_net_kw != null);
  return `<table class="t"><thead><tr><th>${src} °C</th><th>Hz P10–P90</th><th>${tr("Wärme kW")}</th><th>${tr("Plan max. kW")}</th>${net ? tr("<th>netto kW</th>") : ""}<th>${tr("Stufen Hz")}</th><th>min</th></tr></thead><tbody>`
    + rows.map((r) => `<tr><td>${fmt(r.temp_c, 0)}</td><td>${r.f_min_hz}–${r.f_max_hz}</td><td>${fmt(r.heat_min_kw, 2)}–${fmt(r.heat_max_kw, 2)}</td><td>${fmt(r.plan_max_gross_kw, 2)}</td>`
      + `${net ? `<td>${fmt(r.plan_max_net_kw, 2)}</td>` : ""}<td>${esc((r.peaks_hz || []).join(", "))}</td><td>${r.minutes}</td></tr>`).join("")
    + `</tbody></table><p class="sub">${tr("P90: 90 % der Heizminuten lagen darunter. „Plan max.“: größte Leistung, mit der der Speicherplan rechnet (höchste je gehaltene Frequenz")}${P.f_high_hz != null ? `, ${fmt(P.f_high_hz, 0)} Hz` : ""})${net ? tr("; „netto“: davon über ganze Abtauzyklen") : ""}.</p>`;
}

function tempColor(t, lo, hi) {
  // cold = blue, warm = orange (same hues in both themes)
  const x = hi > lo ? Math.max(0, Math.min(1, (t - lo) / (hi - lo))) : 0.5;
  const a = [74, 144, 226], b = [255, 138, 61];
  return `rgb(${a.map((v, i) => Math.round(v + (b[i] - v) * x)).join(",")})`;
}

function drawHpCharts(P) {
  const el = $("#hp-scatter");
  if (el) {
    const pts = P.points || [];
    const ts = pts.map((p) => p.t);
    const lo = Math.min(...ts, -10), hi = Math.max(...ts, 10);
    const c = chart(el);
    c.setOption({
      animation: false, legend: legendOpt(), grid: { left: 44, right: 16, top: 34, bottom: 34 },
      tooltip: { trigger: "item", backgroundColor: css("--card2"), borderColor: css("--line"), textStyle: { color: css("--tx"), fontSize: 12 },
        formatter: (p) => (p.seriesName === tr("gemessen") ? `${fmt(p.data[0], 0)} ${tr("Hz bei {0} °C: {1} kW ({2} min)", [fmt(p.data[3], 1), fmt(p.data[1], 2), fmt(p.data[2], 0)])}` : `${p.seriesName}: ${fmt(p.data[0], 0)} Hz → ${fmt(p.data[1], 2)} kW`) },
      xAxis: { type: "value", scale: true, name: "Hz", nameLocation: "end", nameTextStyle: { color: css("--mu") }, axisLabel: { color: css("--mu") }, splitLine: { show: false }, axisLine: { lineStyle: { color: css("--line") } } },
      yAxis: axisY({ name: "kW", nameTextStyle: { color: css("--mu") } }),
      series: [{ name: tr("gemessen"), type: "scatter", data: pts.map((p) => [p.f, p.kw, p.minutes, p.t]),
        symbolSize: (d) => 5 + Math.min(16, Math.sqrt(d[2]) / 3), itemStyle: { opacity: 0.75, color: (p) => tempColor(p.data[3], lo, hi) } }]
        .concat((P.curves || []).map((cv) => ({ name: cv.temp_c == null ? tr("Kennlinie") : `${fmt(cv.temp_c, 0)} °C`, type: "line", showSymbol: false, data: cv.points,
          lineStyle: { width: 1.6, type: [5, 3], color: cv.temp_c == null ? css("--heat") : tempColor(cv.temp_c, lo, hi) }, itemStyle: { color: cv.temp_c == null ? css("--heat") : tempColor(cv.temp_c, lo, hi) } }))),
    });
  }
  const hel = $("#hp-hist");
  if (hel && (P.hist || []).length) {
    const rows = P.hist;
    const freqs = Array.from(new Set(rows.flatMap((r) => r.bins.map((b) => b[0])))).sort((a, b) => a - b);
    const data = [];
    rows.forEach((r, yi) => {
      const tot = r.bins.reduce((s, b) => s + (b[1] || 0), 0) || 1;
      const top = Math.max(...r.bins.map((b) => b[1] || 0)) || 1;
      r.bins.forEach((b) => data.push([freqs.indexOf(b[0]), yi, Math.round(((b[1] || 0) / top) * 100), Math.round(((b[1] || 0) / tot) * 1000) / 10]));
    });
    const c = chart(hel);
    c.setOption({
      animation: false, grid: { left: 44, right: 12, top: 10, bottom: 30 },
      tooltip: { backgroundColor: css("--card2"), borderColor: css("--line"), textStyle: { color: css("--tx"), fontSize: 12 },
        formatter: (p) => `${freqs[p.data[0]]} ${tr("Hz bei {0} °C: {1} % der Minuten", [fmt(rows[p.data[1]].temp_c, 0), fmt(p.data[3], 1)])}` },
      xAxis: { type: "category", data: freqs, axisLabel: { color: css("--mu"), interval: Math.max(0, Math.ceil(freqs.length / 10) - 1) }, axisLine: { lineStyle: { color: css("--line") } }, name: "Hz", nameLocation: "end", nameTextStyle: { color: css("--mu") } },
      yAxis: { type: "category", data: rows.map((r) => fmt(r.temp_c, 0)), axisLabel: { color: css("--mu") }, axisLine: { lineStyle: { color: css("--line") } } },
      visualMap: { show: false, min: 0, max: 100, dimension: 2, inRange: { color: [css("--card2"), css("--heat")] } },
      series: [{ type: "heatmap", data, itemStyle: { borderColor: css("--card"), borderWidth: 1 } }],
    });
  }
}

function windowsHTML(F) {
  /* 0.118.0: first card of the page, also without data (owner: "ich sehe es immer noch nicht") */
  if (!F || !F.enabled) return "";
  const W = F.windows || [];
  const wait = !F.window_sensors ? tr("Dafür braucht FloorTwin die Sensoren für die Verdichterfrequenz und die thermische Leistung.")
    : tr("Noch kein Heizfenster aufgezeichnet. Der erste Balken erscheint, wenn die Wärmepumpe etwa 20 Minuten geheizt hat.");
  if (!W.length) return `<div class="card"><h3>${tr("Wärme je Heizfenster")}</h3><p class="sub">${wait}</p></div>`;
  return chartCard("fl-win", tr("Wärme je Heizfenster"), chartH(400), `${tr("Ein Heizfenster reicht von einer Abtauung zur nächsten. Warmwasser oder eine Pause beenden es früher. Der gestrichelt umrandete Balken ist das laufende Fenster.")} ${tr("Oben: Wärme über oder unter dem Plan am Fensterende, Abtauung eingerechnet. Zwischen den gestrichelten Linien ändert die ruhige Regelung die Frequenz nicht.")} ${tr("Kräftige Balken: ruhige Regelung, blasse: bisherige. Unten: Dauer des Fensters, unterteilt nach den Frequenzen von unten nach oben, je kräftiger, desto höher. Die Zahl im Balken ist die Frequenz in Hz. Ø steht bei älteren Fenstern, von denen nur der Mittelwert bekannt ist. Gelber Strich: die Dauer, mit der FloorTwin gerechnet hat.")}`);
}

function freqlimitHTML(F) {
  if (!F || !F.enabled) return "";
  const s = F.series || [];
  const anyTrim = s.some((r) => Math.abs(r.trim || 0) >= 0.05);
  const anyWin = s.some((r) => r.window);              // 0.115.0: calm control per heating window
  const parts = [`<div class="card mt"><h3>${tr("Verdichtergrenze")} ${rangeChips()}</h3>
    <div class="grid g-4">${kpi(tr("Abgleiche"), String(F.checks_total), `${F.checks_changed} ${tr("übernommen")}`)}${kpi(tr("Verlust je K Vereisung"), `${fmt(F.ice_slope_pct, 1)} <small>%</small>`, F.ice_learned ? tr("gelernt") : tr("Startwert"))}
      ${kpi(tr("Mindestfrequenz gelernt"), `${(F.floor || []).length} <small>${tr("°C-Stufen")}</small>`)}${kpi(tr("Status"), esc(FL_STATUS[F.status] || F.status || "–"))}</div>
    ${(F.now || []).map((p) => `<p class="sub">${md(p)}</p>`).join("")}`];
  if (s.length) {
    parts.push(`<div id="fl-main" class="chart mt" style="height:${chartH(anyTrim ? 520 : 440)}px"></div>
      <p class="sub">${tr("Oben: gesendete Grenze und tatsächliche Verdichterfrequenz")}${s.some((r) => r.plan_hz != null) ? tr(", gestrichelt die Frequenz, die der Speicherplan für die laufende Stunde erwartet") : ""} ${tr("– liegt die Ist-Frequenz dauerhaft über einer niedrigen Grenze, lernt FloorTwin daraus die kleinste Frequenz je °C. Mitte: gewünschte, laut Profil erwartete und gemessene Wärme. Unten: Vereisung (außen − Verdampfer) gegenüber dem Mittel")}${anyTrim ? tr(" und der Leistungsabgleich des Minutenreglers") : ""}.${anyWin ? ` ${tr("Mit der ruhigen Regelung ist „gewünscht“ die mittlere Wärme des Heizfensters. Die gemessene Wärme liegt anfangs darüber und später darunter, das ist gewollt.")}` : ""}</p>`);
  } else {
    parts.push(tr("<p class=\"sub\">Im Zeitraum keine Zyklen mit Verdichtergrenze im Log.</p>"));
  }
  parts.push("</div>");
  parts.push(`<div class="grid g-why mt">
    ${(F.checks || []).length ? chartCard("fl-check", tr("Profil gegen Messung"), chartH(280), tr("Jeder Punkt ein Abgleich aus 5 eingeschwungenen Minuten im Zeitraum. Auf der Linie stimmt das Profil; größere Abweichungen verschieben die Korrektur des Temperaturbereichs um ein Fünftel.")) : ""}
    ${(F.ice_samples || []).length >= 5 ? chartCard("fl-ice", tr("Vereisung → Leistung"), chartH(280), tr("Jeder Punkt 5 eingeschwungene Minuten. Die Steigung nutzt die Grenze, um bei Eis nachzuregeln.")) : ""}
    ${(F.offset || []).length ? chartCard("fl-off", tr("Korrektur je 2-K-Bereich"), chartH(260), `${tr("Balken: Fehler, der nach der Korrektur noch bleibt. Grün: höchstens {0} kW, das passt. Orange: mehr. Blass: weniger als 10 Abgleiche. Kein Balken: noch keiner.", [fmt(F.offset_ok_kw, 2)])} ${F.offset_by_hz ? tr("Rauten: die gelernte Korrektur unter 30 Hz und ab 30 Hz.") : tr("Raute: die gelernte Korrektur.")} ${tr("Sie muss nicht null sein. Negativ: die Wärmepumpe liefert weniger als das Profil.")}`) : ""}
    ${(F.floor || []).length ? chartCard("fl-floor", tr("Kleinste Frequenz je Außentemperatur"), chartH(240), F.floor_auto ? `${tr("Punkte und Linie: aus dem Verdichterprofil gelernt. Mit dieser kleinsten Frequenz rechnen der Speicherplan und die Verdichtergrenze.")}${F.floor_from_c != null ? ` ${tr("Ab {0} °C läuft die Wärmepumpe unter {1} Hz und regelt selbst (FloorTwin führt nur die Gradminuten).", [fmt(F.floor_from_c, 1), F.min_hz])}` : ""}` : `${tr("Punkte: gelernt. Linie: kleinste Frequenz, mit der der Plan als kleinster Dauerleistung rechnet.")}${F.min_hz > F.low_min_hz && F.low_zone_above_c != null ? ` ${tr("Ab {0} °C gilt fest die eingestellte Mindestfrequenz {1} Hz: dort lernt FloorTwin nichts, die Wärmepumpe regelt selbst (FloorTwin führt nur die Gradminuten).", [fmt(F.low_zone_above_c, 1), F.low_min_hz])}` : ""}`) : ""}
  </div>`);
  return parts.join("");
}

function drawFreqlimit(F) {
  if (!F || !F.enabled) return;
  const s = F.series || [];
  const T = (k) => s.map((r) => [r.t, r[k]]);
  const el = $("#fl-main");
  if (el) {
    const anyTrim = s.some((r) => Math.abs(r.trim || 0) >= 0.05);
    const grids = [{ top: 34, height: "24%" }, { top: "38%", height: "24%" }, { top: "71%", height: "19%" }];
    const c = chart(el);
    c.setOption({
      animation: false, legend: legendOpt(), tooltip: tip(), axisPointer: { link: [{ xAxisIndex: "all" }] },
      grid: grids.map((g) => ({ left: 44, right: 44, ...g })), dataZoom: [{ type: "inside", xAxisIndex: [0, 1, 2] }],
      xAxis: [axisX({ gridIndex: 0, axisLabel: { show: false } }), axisX({ gridIndex: 1, axisLabel: { show: false } }), axisX({ gridIndex: 2 })],
      yAxis: [axisY({ gridIndex: 0 }), axisY({ gridIndex: 1 }), axisY({ gridIndex: 2 }), axisY({ gridIndex: 2, position: "right", splitLine: { show: false } })],
      series: [
        ln(tr("Grenze"), T("hz"), css("--plan"), { xAxisIndex: 0, yAxisIndex: 0, step: "end", lineStyle: { color: css("--plan"), width: 2 } }),
        ln(tr("Ist-Hz"), T("freq"), css("--heat"), { xAxisIndex: 0, yAxisIndex: 0 }),
        ...(s.some((r) => r.plan_hz != null) ? [ln(tr("Plan-Hz"), T("plan_hz"), css("--tx2"), { xAxisIndex: 0, yAxisIndex: 0, step: "end", lineStyle: { color: css("--tx2"), width: 1.2, type: [6, 4] } })] : []),
        ln(tr("gewünscht"), T("wanted"), css("--mu"), { xAxisIndex: 1, yAxisIndex: 1, step: "end", lineStyle: { color: css("--mu"), width: 1.2 } }),
        ln(tr("laut Profil"), T("predicted"), css("--plan"), { xAxisIndex: 1, yAxisIndex: 1, step: "end" }),
        ln(tr("gemessen"), T("delivered"), css("--heat"), { xAxisIndex: 1, yAxisIndex: 1 }),
        ln(tr("Vereisung"), T("gap"), css("--dhw"), { xAxisIndex: 2, yAxisIndex: 2 }),
        ln(tr("Mittel"), T("gap_ref"), css("--mu"), { xAxisIndex: 2, yAxisIndex: 2, lineStyle: { color: css("--mu"), width: 1.2, type: [6, 4] } }),
      ].concat(anyTrim ? [{ name: tr("Abgleich kW"), type: "bar", xAxisIndex: 2, yAxisIndex: 3, data: T("trim"), itemStyle: { color: css("--warn"), opacity: 0.6 } }] : []),
      graphic: [
        { type: "text", left: 52, top: 36, style: { text: "Hz", fill: css("--tx2"), fontSize: 11 } },
        { type: "text", left: 52, top: "39%", style: { text: tr("Wärme kW"), fill: css("--tx2"), fontSize: 11 } },
        { type: "text", left: 52, top: "72%", style: { text: tr("Vereisung K"), fill: css("--tx2"), fontSize: 11 } },
      ],
    });
  }
  const valueAxis = (name, extra = {}) => Object.assign({ type: "value", scale: true, name, nameLocation: "middle", nameGap: 26, nameTextStyle: { color: css("--mu"), fontSize: 11 },
    axisLabel: { color: css("--mu"), formatter: num }, splitLine: { lineStyle: { color: css("--line"), type: "dashed" } }, axisLine: { lineStyle: { color: css("--line") } } }, extra);
  const itemTip = (f) => ({ trigger: "item", backgroundColor: css("--card2"), borderColor: css("--line"), textStyle: { color: css("--tx"), fontSize: 12 }, formatter: f });
  const we = $("#fl-win");
  if (we) {
    const W = F.windows || [], B = F.budget_kwh || 0.5;
    const line = (v) => ({ yAxis: v, lineStyle: { color: css("--mu"), type: [5, 4], width: 1 }, label: { show: false } });
    const cat = W.map((w) => w.t);
    const how = { defrost: tr("Ende: Abtauung"), dhw: tr("Ende: Warmwasser"), pause: tr("Ende: Pause") };
    const box = (w, st) => (w.ended_by ? st : Object.assign({}, st, { borderColor: css("--tx2"), borderType: "dashed", borderWidth: 1.5 }));
    const clock = (v) => dayTime(v);
    const rest = (w) => Math.max(0, (w.minutes || 0) - w.parts.reduce((a, p) => a + p[1], 0));
    const hzLine = (w) => w.parts.map((p) => (w.mean ? tr("im Mittel {0} Hz", [fmt(p[0], 0)]) : `${fmt(p[0], 0)} Hz: ${fmt(p[1], 0)} min`)).join("<br>")
      + (!w.mean && rest(w) >= 1 ? `<br>${tr("{0} min Erholung oder ohne Messwert", [fmt(rest(w), 0)])}` : "");
    const longest = Math.max(1, ...W.map((w) => Math.max(w.minutes || 0, w.expected || 0)));
    const lower = we.clientHeight * 0.3;
    // one series per part, stacked; the first holds the minutes without a frequency (recovery after a defrost)
    const partSeries = Array.from({ length: 1 + Math.max(1, ...W.map((w) => w.parts.length)) }, (_, k) => ({
      name: tr("Dauer min"), type: "bar", stack: "min", xAxisIndex: 1, yAxisIndex: 1, barMaxWidth: 26, itemStyle: { color: `${css("--tx2").trim()}73` },
      data: W.map((w) => {
        const p = k ? w.parts[k - 1] : [null, rest(w)];
        if (!p || !p[1]) return null;
        const share = k ? Math.min(0.55, 0.18 + Math.max(0, p[0] - 20) / 140) : 0.1;      // in the colour: an opacity would fade the number, too
        const st = { color: css("--tx2").trim() + Math.round(share * 255).toString(16).padStart(2, "0"), borderColor: css("--card"), borderWidth: 1 };
        return { value: p[1], itemStyle: box(w, st), label: { show: k > 0 && (p[1] / longest) * lower >= 13, position: "inside", color: css("--tx"), fontSize: 10, formatter: `${w.mean ? "Ø" : ""}${fmt(p[0], 0)}` } };
      }),
    }));
    const x = (i, show) => ({ type: "category", gridIndex: i, data: cat, axisLabel: { show, color: css("--mu"), hideOverlap: true, formatter: clock }, axisTick: { show: false }, axisLine: { onZero: false, lineStyle: { color: css("--line") } } });
    chart(we).setOption({
      animation: false, legend: Object.assign(legendOpt(), { data: [tr("Dauer min"), tr("erwartet min")] }), axisPointer: { link: [{ xAxisIndex: "all" }] },
      tooltip: tip({ formatter: (ps) => { const w = W[(Array.isArray(ps) ? ps[0] : ps).dataIndex]; return `${clock(w.t)} · ${how[w.ended_by] || tr("läuft noch")}<br>${w.over >= 0 ? tr("{0} kWh mehr als geplant", [fmt(w.over, 2)]) : tr("{0} kWh weniger als geplant", [fmt(-w.over, 2)])}<br>${tr("davon übernommen: {0} kWh", [fmt(w.carry, 2)])}<br>${w.runon ? `${tr("Nachlauf nach dem Abschalten: {0} kWh in {1} min, nicht mitgezählt", [fmt(w.runon, 2), w.runon_min])}<br>` : ""}${fmt(w.minutes, 0)} min${w.expected != null ? ` (${tr("erwartet {0} min", [w.expected])})` : ""} · ${fmt(w.temp, 1)} °C<br>${hzLine(w)}<br>${tr("Frequenzänderungen: {0}", [w.changes])}${w.loose ? `<br>${tr("{0} min über der Grenze, zählen nicht beim Lernen", [fmt(w.loose, 0)])}` : ""}`; } }),
      grid: [{ left: 44, right: 14, top: 34, height: "38%" }, { left: 44, right: 14, top: "59%", height: "30%" }],
      xAxis: [x(0, false), x(1, true)], yAxis: [axisY({ gridIndex: 0, scale: false }), axisY({ gridIndex: 1, scale: false, axisLabel: { color: css("--mu"), formatter: (v) => fmt(v, 0) } })],
      series: [
        { name: tr("Wärme über dem Plan kWh"), type: "bar", xAxisIndex: 0, yAxisIndex: 0, barMaxWidth: 26, data: W.map((w) => ({ value: w.over, itemStyle: box(w, { color: css(w.over >= 0 ? "--heat" : "--plan"), opacity: w.used ? 0.95 : 0.4 }) })),
          markLine: { silent: true, symbol: "none", data: [line(B), line(-B)] } },
        ...partSeries,
        { name: tr("erwartet min"), type: "scatter", symbol: "rect", symbolSize: [16, 3], xAxisIndex: 1, yAxisIndex: 1, data: W.map((w) => w.expected), itemStyle: { color: css("--warn") } },
      ],
      graphic: [{ type: "text", left: 14, top: 14, style: { text: "kWh", fill: css("--tx2"), fontSize: 11 } }, { type: "text", left: 20, top: "52%", style: { text: "min", fill: css("--tx2"), fontSize: 11 } }],
    });
  }
  const ce = $("#fl-check");
  if (ce) {
    const pts = F.checks || [];
    const top = Math.ceil(Math.max(1, ...pts.flatMap((p) => [p.predicted || 0, p.measured || 0])) * 2 + 0.2) / 2;
    const low = Math.max(0, Math.floor(Math.min(top, ...pts.flatMap((p) => [p.predicted || top, p.measured || top])) * 2 - 0.2) / 2);
    chart(ce).setOption({
      animation: false, legend: legendOpt(), grid: { left: 48, right: 14, top: 30, bottom: 40 },
      tooltip: itemTip((p) => (p.data.length > 2 ? `${p.data[2]} ${tr("Hz bei {0} °C: Profil {1} kW, gemessen {2} kW", [fmt(p.data[3], 1), fmt(p.data[0], 2), fmt(p.data[1], 2)])}` : "")),
      xAxis: valueAxis(tr("laut Profil kW"), { min: low, max: top }), yAxis: valueAxis(tr("gemessen kW"), { min: low, max: top, nameGap: 34 }),
      series: [
        { name: tr("gleich"), type: "line", showSymbol: false, silent: true, data: [[low, low], [top, top]], lineStyle: { color: css("--mu"), type: [5, 4], width: 1 }, itemStyle: { color: css("--mu") } },
        { name: tr("im Totband"), type: "scatter", symbolSize: 7, data: pts.filter((p) => !p.changed).map((p) => [p.predicted, p.measured, p.freq_hz, p.temp_c]), itemStyle: { color: css("--plan"), opacity: 0.7 } },
        { name: tr("übernommen"), type: "scatter", symbolSize: 8, data: pts.filter((p) => p.changed).map((p) => [p.predicted, p.measured, p.freq_hz, p.temp_c]), itemStyle: { color: css("--exp") } },
      ],
    });
  }
  const ie = $("#fl-ice");
  if (ie) {
    const pts = (F.ice_samples || []).map((p) => [p.gap, p.loss_pct]);
    const xs = pts.map((p) => p[0]);
    const lo = Math.min(...xs), hi = Math.max(...xs), a = (F.ice_slope_pct || 0);
    chart(ie).setOption({
      animation: false, legend: legendOpt(), grid: { left: 48, right: 14, top: 30, bottom: 40 },
      tooltip: itemTip((p) => `${fmt(p.data[0], 1)} ${tr("K über dem Mittel: {0} %", [fmt(p.data[1], 0)])}`),
      xAxis: valueAxis(tr("Abstand über dem Mittel K")), yAxis: valueAxis(tr("Wärme gegenüber Profil %"), { nameGap: 34 }),
      series: [
        { name: tr("Zyklen"), type: "scatter", symbolSize: 5, data: pts, itemStyle: { color: css("--plan"), opacity: 0.45 } },
        { name: `${tr("gelernt: −{0} % je K", [fmt(a, 1)])}`, type: "line", showSymbol: false, data: [[lo, -a * lo], [hi, -a * hi]], lineStyle: { color: css("--exp"), width: 2 }, itemStyle: { color: css("--exp") } },
      ],
    });
  }
  const oe = $("#fl-off");
  if (oe) {
    const o = F.offset || [], ok = F.offset_ok_kw;
    const sg = (v) => `${v > 0 ? "+" : ""}${fmt(v, 2)}`;
    const marks = F.offset_by_hz ? [{ key: "low_kw", name: tr("Korrektur unter 30 Hz"), color: css("--plan") }, { key: "high_kw", name: tr("Korrektur ab 30 Hz"), color: css("--tx2") }]
      : [{ key: "kw", name: tr("gelernte Korrektur"), color: css("--tx2") }];
    chart(oe).setOption({
      animation: false, grid: { left: 48, right: 14, top: 34, bottom: 40 }, legend: Object.assign(legendOpt(), { data: marks.map((m) => m.name) }),
      tooltip: tip({ formatter: (ps) => { const r = o[(Array.isArray(ps) ? ps[0] : ps).dataIndex]; return [`${fmt(r.from_c, 0)}…${fmt(r.to_c, 0)} °C`,
        r.left != null ? tr("bleibt: {0} kW im Mittel, einzeln {1} kW ({2} Abgleiche)", [sg(r.left), fmt(r.left_abs, 2), r.n]) : tr("noch kein Abgleich"),
        ...marks.filter((m) => r[m.key] != null).map((m) => `${m.name}: ${sg(r[m.key])} kW`)].join("<br>"); } }),
      xAxis: { type: "category", data: o.map((r) => `${fmt(r.from_c, 0)}…${fmt(r.to_c, 0)}`), axisLabel: { color: css("--mu"), fontSize: 10 }, axisLine: { lineStyle: { color: css("--line") } } },
      yAxis: valueAxis("kW", { scale: false, nameGap: 40, min: (v) => Math.min(-0.2, Math.floor(v.min * 10) / 10), max: (v) => Math.max(0.2, Math.ceil(v.max * 10) / 10) }),
      series: [{ name: tr("verbliebener Fehler"), type: "bar", barMaxWidth: 34, data: o.map((r) => ({ value: r.left, itemStyle: { color: css(Math.abs(r.left || 0) <= ok ? "--cheap" : "--warn"), opacity: r.n < 10 ? 0.45 : 1, borderRadius: 2 } })),
        markLine: { silent: true, symbol: "none", label: { show: false }, lineStyle: { color: css("--mu"), type: [5, 4], width: 1 }, data: [{ yAxis: ok }, { yAxis: -ok }] } },
      ...marks.map((m) => ({ name: m.name, type: "scatter", symbol: "diamond", symbolSize: 10, z: 4, data: o.map((r) => r[m.key]), itemStyle: { color: m.color, borderColor: css("--card"), borderWidth: 1 } }))],
    });
  }
  const fe = $("#fl-floor");
  if (fe) {
    const f = F.floor || [];
    const marks = [{ yAxis: F.min_hz, name: `${tr("kleinste Grenze {0} Hz", [F.min_hz])}` }];
    if (F.floor_from_c != null) marks.push({ xAxis: F.floor_from_c, name: tr("ab {0} °C", [fmt(F.floor_from_c, 1)]) });
    chart(fe).setOption({
      animation: false, grid: { left: 48, right: 14, top: 14, bottom: 40 },
      tooltip: itemTip((p) => `${p.data[0]} °C: ${fmt(p.data[1], 1)} Hz`),
      xAxis: valueAxis(tr("Außentemperatur °C")), yAxis: valueAxis("Hz", { min: (v) => Math.floor(Math.min(v.min, F.min_hz) / 5) * 5, max: (v) => Math.ceil((v.max + 1) / 5) * 5 }),
      series: [{ type: "scatter", data: f.map((r) => [r.temp_c, r.hz]), symbolSize: 9, z: 3, itemStyle: { color: css("--plan") } },
        { type: "line", data: F.floor_line || [], showSymbol: false, lineStyle: { color: css("--plan"), width: 2 }, itemStyle: { color: css("--plan") },
        markLine: { symbol: "none", silent: true, lineStyle: { color: css("--mu"), type: "dashed" }, label: { color: css("--mu"), fontSize: 10, formatter: (p) => p.name, position: "insideEndTop" }, data: marks } }],
    });
  }
}

function defrostHTML(D) {
  if (!D || !D.configured) return "";
  if (D.ground) return tr("<div class=\"card mt\"><h3>Abtauung</h3><p class=\"sub\">Erdwärmepumpe: keine Abtauung.</p></div>");
  const th = D.thresholds || {}, live = D.live || {};
  const next = live.countdown_running ? kpi(tr("Nächste Abtauung in"), `${fmt(live.minutes_to_defrost, 0)} <small>min</small>`)
    : kpi(tr("Abtau-Countdown"), live.evaporator_c != null || live.countdown_running === false ? tr("läuft nicht") : "–", live.evaporator_c != null ? `${tr("Verdampfer {0} °C", [fmt(live.evaporator_c, 1)])}` : "");
  const parts = [];
  if (th.countdown_below_c != null) parts.push(`${tr("Der Countdown startet, wenn der Verdampfer unter")} <b>${fmt(th.countdown_below_c, 1)} °C</b> ${tr("fällt ({0} Starts); Startwert im Median {1} min", [th.countdown_starts, fmt(th.countdown_start_min, 0)])}`);
  if (th.early_defrosts) parts.push(`<b>${th.early_defrosts} ${tr("vorzeitige Abtauungen")}</b> ${tr("(Countdown noch nicht abgelaufen) bei Verdampfer {0} °C, Verdichter {1} Hz", [fmt(th.early_evaporator_c, 1), fmt(th.early_freq_hz, 0)])}`);
  if (th.timer_evaporator_c != null) parts.push(`${tr("reguläre Abtauungen bei Verdampfer {0} °C (Median)", [fmt(th.timer_evaporator_c, 1)])}`);
  const rows = D.rows || [];
  const table = rows.length ? `<div class="scroll mt"><table class="t"><thead><tr><th>Hz</th><th>${tr("Außen °C")}</th><th>${tr("Feuchte")}</th><th>${tr("Zyklen")}</th><th>${tr("Lauf min")}</th><th>${tr("Abtau min")}</th><th>${tr("netto kW")}</th><th>${tr("stat. kW")}</th><th>${tr("Faktor")}</th><th>${tr("Heiz-COP")}</th><th>${tr("Netto-COP")}</th></tr></thead><tbody>`
    + rows.map((r) => `<tr><td>${r.freq_hz}–${r.freq_hz + 10}</td><td>${fmt(r.temp_c, 0)}…${fmt(r.temp_c + 2, 0)}</td><td>${esc(HUM_DE[r.humidity] || r.humidity)}</td><td>${fmt(r.cycles, 0)}</td><td>${r.run_min}</td><td>${fmt(r.defrost_min, 1)}</td>`
      + `<td>${fmt(r.net_kw, 2)}</td><td>${fmt(r.steady_kw, 2)}</td><td>${fmt(r.net_factor, 2)}</td><td>${fmt(r.steady_cop, 2)}</td><td>${fmt(r.net_cop, 2)}</td></tr>`).join("") + "</tbody></table></div>" : "";
  return `<div class="card mt"><h3>${tr("Abtauung: was netto ankommt")}</h3>
    <div class="grid g-4">${kpi(tr("Abtauzyklen"), fmt(D.cycles, 0))}${kpi(tr("Abtauungen"), String(th.defrosts || 0), !th.defrosts ? "" : !th.events_full ? tr("ältere werden noch nachgetragen") : th.defrosts_stored < th.defrosts ? tr("davon {0} gespeichert, höchstens {1} je 10 Hz und 2 °C", [th.defrosts_stored, th.max_per_class]) : tr("alle gespeichert"))}${kpi(tr("Dauer einer Abtauung"), th.defrost_minutes != null ? `${fmt(th.defrost_minutes, 0)} <small>min</small>` : "–")}${next}</div>
    ${parts.length ? `<p class="sub">${parts.join("; ")}.</p>` : ""}
    ${rows.length ? `<div id="df-net" class="chart" style="height:${chartH(280)}px"></div><p class="sub">${tr("Anteil der stationären Verdichterwärme, der über ganze Abtauzyklen (Abtauende bis Abtauende, Abtauung und Erholung eingeschlossen) netto ankommt; eine Linie je 2-K-Bereich außen, Punktgröße = Zyklen.")}${D.net_heat_in_plan ? tr(" Der Speicherplan rechnet je Stunde mit dieser Netto-Wärme.") : ""}</p>`
      : tr("<p class=\"sub\">Noch keine Abtauzyklen – das erste Lernen aus dem Verlauf läuft im Hintergrund. Ein Zyklus zählt von Abtauende zu Abtauende, wenn der Verdichter dazwischen durchläuft.</p>")}
    ${rows.length ? `<details class="mt"><summary class="sub">${tr("Tabelle ({0} Klassen)", [rows.length])}</summary>${table}<p class="sub">${tr("Heiz-COP: Wärme ÷ Strom im reinen Heizbetrieb (ab 20 min nach einer Abtauung bis zur nächsten); Netto-COP: über den ganzen Zyklus mit Abtauung und Erholung. Leer, bis das Abtau-Profil mit 0.73.0 neu gelernt ist.")}</p></details>` : ""}</div>`;
}

function drawDefrost(D) {
  const el = $("#df-net");
  if (!el) return;
  const byT = {};
  (D.rows || []).forEach((r) => {
    if (r.net_factor == null) return;
    const g = (byT[r.temp_c] = byT[r.temp_c] || {});
    const b = (g[r.freq_hz] = g[r.freq_hz] || { w: 0, s: 0 });
    b.w += r.cycles; b.s += r.net_factor * r.cycles;
  });
  const temps = Object.keys(byT).map(Number).sort((a, b) => a - b);
  const lo = Math.min(...temps), hi = Math.max(...temps);
  chart(el).setOption({
    animation: false, legend: legendOpt(), grid: { left: 48, right: 14, top: 34, bottom: 40 },
    tooltip: { trigger: "item", backgroundColor: css("--card2"), borderColor: css("--line"), textStyle: { color: css("--tx"), fontSize: 12 },
      formatter: (p) => `${p.seriesName}${tr(", {0}–{1} Hz: Faktor {2} ({3} Zyklen)", [p.data[0] - 5, p.data[0] + 5, fmt(p.data[1], 2), fmt(p.data[2], 0)])}` },
    xAxis: { type: "value", scale: true, name: tr("Verdichterfrequenz Hz"), nameLocation: "middle", nameGap: 26, nameTextStyle: { color: css("--mu"), fontSize: 11 }, axisLabel: { color: css("--mu") }, splitLine: { show: false }, axisLine: { lineStyle: { color: css("--line") } } },
    yAxis: axisY({ name: tr("netto / stationär"), nameTextStyle: { color: css("--mu"), fontSize: 11 }, axisLabel: { color: css("--mu"), formatter: (v) => fmt(v, 2) } }),
    series: temps.map((t) => {
      const g = byT[t], col = tempColor(t + 1, lo, hi + 2);
      const data = Object.keys(g).map(Number).sort((a, b) => a - b).map((f) => [f + 5, g[f].s / g[f].w, g[f].w]);
      return { name: `${fmt(t, 0)}…${fmt(t + 2, 0)} °C`, type: "line", data, symbol: "circle", symbolSize: (d) => 4 + Math.min(9, Math.sqrt(d[2])), lineStyle: { color: col, width: 1.6 }, itemStyle: { color: col } };
    }),
  });
}

function hpNowHTML(F, D) {
  /* 0.93.0: the standard view – the heat pump now, its limit and today's defrosts, no learning charts */
  const n = S.now || {}, live = (D && D.live) || {}, th = (D && D.thresholds) || {};
  const state = { defrost: tr("Abtauung"), dhw: tr("Warmwasser"), running: tr("heizt") }[n.hp_state] || tr("steht");
  const next = live.countdown_running ? tr("Nächste Abtauung in {0} min", [fmt(live.minutes_to_defrost, 0)]) : tr("Abtau-Countdown läuft nicht");
  const k = (label, val, sub = "") => `<div class="card"><div class="k">${label}</div><div class="v">${val}</div><div class="sub">${sub}</div></div>`;
  return `<div class="grid g-cards">
    ${k(tr("Wärmepumpe"), esc(state), `${n.hz != null ? n.hz : "–"} Hz${n.cap_hz != null ? ` · ${tr("Grenze {0} Hz", [n.cap_hz])}` : ""} · ${fmt(n.heat_kw)} kW`)}
    ${F && F.enabled ? k(tr("Verdichtergrenze"), esc(FL_STATUS[F.status] || F.status || "–"), (F.now || []).slice(0, 1).map(md).join("")) : ""}
    ${D && D.configured && !D.ground ? k(tr("Abtauungen heute"), n.defrost_today != null ? String(n.defrost_today) : "–", `${next}${th.defrost_minutes != null ? ` · ${tr("Dauer einer Abtauung")} ${fmt(th.defrost_minutes, 0)} min` : ""}`) : ""}
  </div>`;
}
function renderHeatPump(root) {
  const P = S.hp || {}, F = S.freqlimit, D = S.defrost;
  if (!isExpert()) {
    root.innerHTML = hpNowHTML(F, D) + expertHint(tr("Leistungsprofil, Verdichtergrenze, Abtau-Netto und Lernen zeigt die Ansicht Experte."));
    wireExpertHint(root);
    return;
  }
  root.innerHTML = windowsHTML(F) + hpProfileHTML(P) + freqlimitHTML(F) + defrostHTML(D) + hpLearnHTML(P);
  wireChips(root);
  wireActions(root);
  const ok = $("#freqok");
  if (ok) ok.addEventListener("change", () => { const b = document.querySelector('button[data-action="hp_freq_reset"]'); if (b) b.disabled = !ok.checked; });
  if (Object.values(S.jobs || {}).some((j) => j.running)) pollJobs();
  if (P.available) drawHpCharts(P);
  drawFreqlimit(F);
  if (D && D.rows) drawDefrost(D);
}

/* 0.70.0: learn from the history, adopt hp_min_heat_kw, reset the frequency distribution */
function hpLearnHTML(P) {
  if (!P || !P.configured) return "";
  const M = P.min_heat || {};
  const adopt = M.hint_kw != null && M.current_kw != null && Math.abs(M.hint_kw - M.current_kw) >= 0.1
    ? `<h4 class="mt">${tr("Kleinste Dauerleistung")}</h4><p class="sub">${tr("Bei {0} °C:", [fmt(M.outdoor, 1)])} <b>${fmt(M.hint_kw, 2)} kW</b> ${tr("– derzeit")} <code>hp_min_heat_kw</code> = ${fmt(M.current_kw, 2)} kW.${M.from_profile ? tr(" Der Speicherplan nimmt die Grenzen je Stunde aus dem Profil; <code>hp_min_heat_kw</code> gilt für Regelung (C) ohne Plan und als Rückfall.") : ""}</p>
       <div>${actionBtn("hp_min_heat_apply", `${tr("hp_min_heat_kw = {0} übernehmen", [fmt(Math.round(M.hint_kw * 10) / 10, 1)])}`, { reload: true, confirm: tr("Den Vorschlag als hp_min_heat_kw in die Konfiguration schreiben?") })} <span class="act-msg sub"></span></div>` : "";
  const defrost = P.source === "outdoor"
    ? `<div class="mt">${actionBtn("defrost_learn", tr("Abtau-Profil aus dem Verlauf lernen"), { job: "defrost_learn", disabled: jobRunning("defrost_learn") })} <span class="act-msg sub"></span> ${jobLine("defrost_learn")}</div>` : "";
  return `<div class="card mt"><h3>${tr("Lernen und Zurücksetzen")}</h3>
    <p class="sub">${tr("Lernen läuft sonst jede Nacht mit dem Fit; die Knöpfe lesen den Home-Assistant-Verlauf sofort (im Hintergrund, kann einige Minuten dauern).")}</p>
    <div>${actionBtn("hp_learn", tr("Verdichterprofil jetzt aus dem Verlauf lernen"), { job: "hp_learn", disabled: jobRunning("hp_learn") })} <span class="act-msg sub"></span> ${jobLine("hp_learn")}</div>
    ${defrost}${adopt}
    <details class="mt"><summary><b>${tr("Frequenzkurve der Wärmepumpe geändert?")}</b></summary>
      <p class="sub">${tr("Nach einer geänderten Stufen- oder Frequenzkurve passen die gelernten Frequenzen je Temperatur (Stufen, kleinste und größte Frequenz) nicht mehr. Der Knopf vergisst nur diese Verteilung und lernt sie ab jetzt neu; die Leistungskurve (Wärme je Frequenz) bleibt. Bis genug neue Daten da sind (je Temperaturklasse 60 min), gilt")} <code>hp_min_heat_kw</code>.${P.freq_reset_at ? ` ${tr("Zuletzt zurückgesetzt {0}.", [esc(dayTime(P.freq_reset_at))])}` : ""}</p>
      ${S.meta && S.meta.ingress ? tr("<label class=\"cb\"><input type=\"checkbox\" id=\"freqok\"> Ja, die Kurve wurde geändert</label>") : ""}
      <div>${actionBtn("hp_freq_reset", tr("Frequenzverteilung ab jetzt neu lernen"), { disabled: true, reload: true, confirm: tr("Die gelernte Frequenzverteilung vergessen und ab jetzt neu lernen?") })} <span class="act-msg sub"></span></div></details>
    ${actionNote()}</div>`;
}

/* ------------------------------------------------------------------ buttons (0.65.0, ingress only) */
function actionBtn(name, label, opts = {}) {
  const ing = S.meta && S.meta.ingress;
  if (!ing) return "";
  const body = opts.body ? ` data-body="${esc(JSON.stringify(opts.body))}"` : "";
  return `<button class="btn act${opts.primary ? " primary" : ""}" data-action="${name}" data-confirm="${esc(opts.confirm || "")}"${body}${opts.reload ? ' data-reload="1"' : ""}${opts.job ? ` data-job="${opts.job}"` : ""}${opts.disabled ? " disabled" : ""}>${esc(label)}</button>`;
}
function actionNote() {
  return S.meta && S.meta.ingress ? "" : tr("<p class=\"sub\">Knöpfe gibt es nur über Home Assistant (Seitenleiste „FloorTwin“).</p>");
}
/* 0.70.0: background jobs (reading the HA history): status line per job, polled while running */
function jobText(name) {
  const J = (S.jobs || {})[name];
  if (!J) return "";
  if (J.running) return `${tr("läuft … (seit {0})", [hhmm(J.started)])}`;
  const link = name === "balance_raw" && J.ok ? tr(" <a class=\"btn sm\" href=\"./api/balance/export_raw.zip\" download>ZIP mit Rohdaten herunterladen</a>") : "";
  return `<span class="${J.ok ? "" : "err"}">${esc(J.message || "")}</span> <span class="mu">${tr("(fertig {0})", [hhmm(J.finished)])}</span>${link}`;
}
function jobLine(name) { return `<span class="sub job-out" data-jobout="${name}">${jobText(name)}</span>`; }
let jobT = null;
function pollJobs(tries = 0) {
  clearTimeout(jobT);
  jobT = setTimeout(async () => {
    try { S.jobs = await getJSON("./api/jobs"); } catch (e) { return; }
    document.querySelectorAll("[data-jobout]").forEach((el) => { el.innerHTML = jobText(el.dataset.jobout); });
    const running = Object.values(S.jobs).some((j) => j.running);
    document.querySelectorAll("button[data-job]").forEach((b) => { if (!(S.jobs[b.dataset.job] || {}).running) b.disabled = false; });
    if (running || tries > 0) pollJobs(running ? 0 : tries - 1);
  }, 1500);
}
function jobRunning(name) { return !!((S.jobs || {})[name] || {}).running; }

/* 0.67.0: an action can carry a body – fixed (data-body) or collected from a form (COLLECT[name]);
 * with data-reload the page reloads after success and shows the message on top. */
const COLLECT = {};
function wireActions(root) {
  root.querySelectorAll("button.act[data-action]").forEach((b) => b.addEventListener("click", async () => {
    const out = b.parentElement.querySelector(".act-msg");
    let body = b.dataset.body ? JSON.parse(b.dataset.body) : {};
    if (COLLECT[b.dataset.action]) {
      body = COLLECT[b.dataset.action](b);
      if (body == null) return;
    }
    if (b.dataset.confirm && !window.confirm(b.dataset.confirm)) return;
    b.disabled = true;
    let msg, ok = false;
    try {
      const r = await fetch(`./api/action/${b.dataset.action}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const j = await r.json().catch(() => ({}));
      ok = r.ok && j.ok !== false;
      msg = r.ok ? j.message : (j.detail || `${tr("Fehler")} ${r.status}`);
    } catch (e) { msg = e.message; }
    if (ok && b.dataset.reload) { S.dirty = false; stoClear(); S.flash = msg; show(); return; }
    if (ok && b.dataset.job) { pollJobs(4); return; }
    if (!ok) b.disabled = false;
    if (out) { out.textContent = msg || ""; out.classList.toggle("err", !ok); }
  }));
}

/* ------------------------------------------------------------------ forms (0.67.0) */
function busy() {
  const a = document.activeElement;
  // 0.68.0: a simulation on the Speicher page freezes the page as well
  // 0.94.0: an open sensor picker of the setup check, too
  return S.dirty || !!S.stoSim || !!(a && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName)) || !!document.querySelector("[data-pickbox]:not(:empty)");
}
function numIn(v) {
  if (v == null || String(v).trim() === "") return null;
  const x = Number(String(v).replace(",", ".").replace("−", "-"));
  return isNaN(x) ? null : x;
}
function cellIn(c, v) {
  if (c.ro) return c.t === "bool" ? (v ? "✔" : "") : (typeof v === "number" ? num(v) : esc(v == null ? "–" : v));
  if (c.t === "bool") return `<input type="checkbox" data-k="${esc(c.k)}"${v ? " checked" : ""}>`;
  if (c.t === "sel") return `<select data-k="${esc(c.k)}">${c.opts.map((o) => `<option value="${esc(o[0])}"${String(o[0]) === String(v == null ? "" : v) ? " selected" : ""}>${esc(o[1])}</option>`).join("")}</select>`;
  const val = v == null ? "" : (c.t === "num" ? decMark(v) : v);
  return `<input class="in${c.t === "num" ? " n" : ""}" ${c.t === "num" ? 'inputmode="decimal"' : ""} data-k="${esc(c.k)}" value="${esc(val)}">`;
}
function editTable(id, cols, rows, dynamic = false) {
  const rowOf = (r) => `<tr>${cols.map((c) => `<td class="${c.ro ? "txt" : "ed"}">${cellIn(c, r[c.k])}</td>`).join("")}${dynamic ? tr("<td><button class=\"btn sm delrow\" title=\"Zeile löschen\">✕</button></td>") : ""}</tr>`;
  return `<div class="scroll"><table class="t edit" id="${id}"><thead><tr>${cols.map((c) => `<th>${esc(c.label || tr(c.k))}</th>`).join("")}${dynamic ? "<th></th>" : ""}</tr></thead><tbody>${rows.map(rowOf).join("")}</tbody></table></div>`
    + (dynamic ? `<button class="btn sm addrow" data-table="${id}">${tr("+ Zeile")}</button>` : "");
}
function readTable(id, cols) {
  const t = document.getElementById(id);
  if (!t) return [];
  return Array.from(t.querySelectorAll("tbody tr")).map((row) => {
    const o = {};
    cols.forEach((c, i) => {
      const cell = row.children[i];
      const el = cell && cell.querySelector("[data-k]");
      if (!el) return;
      o[c.k] = c.t === "bool" ? el.checked : c.t === "num" ? numIn(el.value) : el.value;
    });
    return o;
  });
}
function wireForms(root, tables = {}) {
  root.addEventListener("input", (e) => { if (e.target.closest(".form")) { S.dirty = true; showDirty(); } });
  root.addEventListener("change", (e) => { if (e.target.closest(".form")) { S.dirty = true; showDirty(); } });
  root.addEventListener("click", (e) => {
    const del = e.target.closest(".delrow");
    if (del) { del.closest("tr").remove(); S.dirty = true; showDirty(); return; }
    const add = e.target.closest(".addrow");
    if (add) {
      const t = document.getElementById(add.dataset.table), cols = tables[add.dataset.table];
      if (!t || !cols) return;
      t.querySelector("tbody").insertAdjacentHTML("beforeend", `<tr>${cols.map((c) => `<td class="ed">${cellIn(c, c.t === "bool" ? false : (c.def != null ? c.def : ""))}</td>`).join("")}<td><button class="btn sm delrow">✕</button></td></tr>`);
      S.dirty = true; showDirty();
    }
  });
}
function showDirty() {
  const el = $("#dirty");
  if (el) el.hidden = !S.dirty;
}
function dirtyNote() {
  return `<p class="msgbox warning" id="dirty"${S.dirty ? "" : " hidden"}>${tr("Ungespeicherte Änderungen – die Seite aktualisiert sich so lange nicht von selbst.")} <button class="btn sm" id="discard">${tr("Verwerfen")}</button></p>`;
}
function wireDiscard() {
  const b = $("#discard");
  if (b) b.addEventListener("click", () => { S.dirty = false; S.wz = null; show(); });
}
async function uploadFiles(kind, files, out) {
  let msg = "";
  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    out.textContent = `${tr("Lade {0} hoch ({1}/{2}, {3} MB) …", [f.name, i + 1, files.length, fmt(f.size / 1e6, 1)])}`;
    try {
      const r = await fetch(`./api/upload/${kind}?name=${encodeURIComponent(f.name)}`, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: f });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) { out.textContent = `${f.name}: ${j.detail || tr("Fehler ") + r.status}`; out.classList.add("err"); return; }
      msg = j.message;
    } catch (e) { out.textContent = e.message; out.classList.add("err"); return; }
  }
  S.flash = files.length > 1 ? `${files.length} ${tr("Dateien hochgeladen.")}` : msg;
  show();
}

/* ------------------------------------------------------------------ Speicher (0.68.0) */
const STO_RANGES = [[1, "24 h"], [3, "3 T"], [7, "7 T"], [14, "14 T"]];
const TUNE_RANGES = [[7, "7 T"], [14, "14 T"], [31, tr("alles")]];   // 0.82.1: the tune's own range
const H_MS = 3600000;
function stoTime(v, days) { return days > 1 ? `${dayMonth(new Date(v).getDate(), new Date(v).getMonth() + 1)} ${hh(v)}h` : `${hh(v)}h`; }
function sigEur(v) { return v == null ? "–" : (v > 0 ? "+" : "") + fmt(v, 2); }
function stoAxisX(extra = {}) {
  return axisX(Object.assign({ axisLabel: { color: css("--mu"), hideOverlap: true, formatter: (v) => `${hh(v)}h` } }, extra));
}
/* plan series → [x, y] pairs: hourly means at the middle of the hour, end-of-hour values at the end
 * (with the measured start in front), as the old page draws them */
function stoMid(s, key) { return (s[key] || []).map((v, i) => [new Date(s.t[i]).getTime() + H_MS / 2, v]); }
function stoEnd(s, key, start) {
  const pts = (s[key] || []).map((v, i) => [new Date(s.t[i]).getTime() + H_MS, v]);
  return start == null || !s.t.length ? pts : [[new Date(s.t[0]).getTime(), start]].concat(pts);
}
function stoBand() {
  const D = S.storage || {};
  return Object.assign({}, D.band || {}, S.stoBand || {});
}
function stoKpis(D, brief = false) {
  const sim = S.stoSim, k = (sim || {}).kpis || D.kpis || {}, p = D.kpis || {};
  const lbl = sim ? tr("Simulation") : tr("Plan");
  const hrs = tr("{0} h", [k.hours || 24]);               // 0.106.2: money covers the first 24 h
  const delta = sim ? `${sigEur(k.savings_day - (p.savings_day || 0))} ${tr("gegenüber aktuellem Plan")}` : tr("gegenüber Heizen ohne Speicher");
  let out = `<div class="kpis">${kpi(sim ? `${SAVE_TITLE} (${lbl})` : SAVE_TITLE, `${fmt(k.savings_day, 2)} <small>${tr("€/Tag")}</small>`, delta + storedNote(k) + negNote(k.savings_day))}
    ${kpi(`${tr("Kosten")} ${lbl} · ${hrs}`, `${fmt(k.plan_cost, 2)} <small>${FT_CUR}</small>`, k.fire_saving_eur > 0.0005 ? `${tr("Kamin spart schon {0} € ({1} kWh Wärme)", [fmt(k.fire_saving_eur, 2), fmt(k.fire_heat_kwh, 1)])}` : "")}${kpi(`${tr("Kosten ohne Speicher")} · ${hrs}`, `${fmt(k.baseline_cost, 2)} <small>${FT_CUR}</small>`)}`;
  if (brief) return out + "</div>" + curveDetails(k);       // 0.93.0: the standard view – saving and costs
  if (k.starts != null) {
    out += `${kpi(tr("Verdichterstarts"), k.starts, tr("eine schon laufende WP zählt nicht"))}${kpi(tr("Längster Lauf"), `${k.longest_run_h} <small>h</small>`)}
      ${kpi(tr("Planer"), esc(k.solver_label || "–"), `${tr("Mindestleistung {0} kW · {1} € je Start · Mindestlauf {2} h", [fmt(k.min_heat_kw, 2), fmt(k.start_cost_eur, 2), k.min_run_hours])}`)}`;
  }
  if (!sim) {
    out += `${kpi(tr("Planänderung jetzt"), p.plan_change_kwh == null ? "–" : `${fmt(p.plan_change_kwh, 1)} <small>kWh</small>`, `${tr("nächste 6 h · {0} € je kWh", [fmt(p.plan_change_eur_per_kwh, 2)])}`)}
      ${kpi(tr("Planänderung Median 24 h"), D.change_median_kwh == null ? "–" : `${fmt(D.change_median_kwh, 1)} <small>kWh</small>`)}
      ${kpi(tr("Zurückgezogene Starts 24 h"), D.withdrawn_24h, p.run_hours_left ? `${tr("laufender Verdichter hält noch {0} h", [fmt(p.run_hours_left, 1)])}` : tr("vor dem Anlaufen wieder abgesagt"))}`;
  }
  return out + "</div>" + curveDetails(k);
}
function stoFormHTML(D) {
  if (!(S.meta && S.meta.ingress)) return `<div class="card mt"><h3>${tr("Simulation")}</h3>${ingOnly()}</div>`;
  const band = stoBand();
  const prof = (f) => {                       // 0.82.0: Sparsam / Ausgewogen / Ruhig / Eigene
    if (!f.profiles) return "";
    const cur = band[f.key], hit = f.profiles.find((p) => cur != null && Math.abs(p.value - cur) < 1e-6);
    return `<span class="chips">${f.profiles.map((p) => `<button type="button" class="chip${hit === p ? " on" : ""}" data-profile="${f.key}" data-v="${p.value}">${esc(p.label)}</button>`).join("")}<button type="button" class="chip${hit ? "" : " on"}" data-profile="${f.key}" data-v="">${tr("Eigene")}</button></span>`;
  };
  const field = (f) => `<label title="${esc(f.help)}">${esc(f.label)}${prof(f)}<input class="in n" inputmode="decimal" data-band="${f.key}" value="${esc(band[f.key] == null ? "" : decMark(band[f.key]))}"><small class="mu">${esc(f.help)}</small></label>`;
  const main = (D.fields || []).filter((f) => !f.advanced), adv = (D.fields || []).filter((f) => f.advanced);
  const sim = !!S.stoSim;
  const runs = S.stoRuns.length ? `<h4>${tr("Simulationsläufe")}</h4>${recTable({ columns: [tr("Lauf"), tr("Ausrollen −K"), tr("Netz +K"), "PV +K", tr("Ersparnis €/Tag"), tr("Mehrkosten für Ruhe %"), tr("Mindestlauf h"), tr("Starts"), tr("längster Lauf h"), tr("Raum min °C"), tr("Raum max °C"), tr("Estrich max °C"), tr("Status")], rows: S.stoRuns })}` : "";
  return `<div class="card mt" id="simcard"><h3>${tr("Simulation")}</h3>
    <p class="sub">${tr("Band ändern, simulieren, vergleichen – die Simulation rechnet den aktuellen Plan mit anderen Werten neu (gleiche Prognosen und Preise).")} <b>${tr("Übernehmen")}</b> ${tr("schreibt die Werte in die Konfiguration.")}</p>
    <div class="wzgrid">${main.map(field).join("")}</div>
    <details class="mt"${S.stoAdv ? " open" : ""} id="simadv"><summary><b>${tr("Erweitert")}</b></summary><div class="wzgrid mt">${adv.map(field).join("")}</div></details>
    <div class="mt"><button class="btn act primary" id="simbtn"${D.inputs ? "" : " disabled"}>${tr("Simulieren")}</button>
      ${actionBtn("storage_apply", tr("Übernehmen"), { disabled: !sim, reload: true, confirm: tr("Die Bandwerte in die Konfiguration schreiben? Der Planer rechnet ab dem nächsten Zyklus damit.") })}
      <button class="btn act" id="simreset"${sim || S.stoBand ? "" : " disabled"}>${tr("Zurücksetzen")}</button> <span class="act-msg sub" id="simmsg"></span></div>
    ${D.inputs ? `<p class="sub">${tr("Planeingaben von vor {0} min.", [fmt(D.inputs_age_min, 0)])}</p>` : tr("<p class=\"sub\">Für die Simulation fehlen noch die Planeingaben (nach dem nächsten Zyklus).</p>")}
    ${sim ? tr("<p class=\"msgbox warning\">Simulation angezeigt – die Seite aktualisiert sich nicht, bis du sie verlässt, <b>Übernehmen</b> oder <b>Zurücksetzen</b> klickst.</p>") : ""}${runs}</div>`;
}
function readBand() {
  const out = Object.assign({}, stoBand());
  document.querySelectorAll("[data-band]").forEach((el) => { const v = numIn(el.value); if (v != null) out[el.dataset.band] = v; });
  return out;
}
COLLECT.storage_apply = () => ({ band: readBand() });
COLLECT.storage_replay = () => ({ days: S.stoPeDays });
COLLECT.storage_autotune = () => ({ days: S.stoTuneDays });
COLLECT.storage_bandtune = () => ({ days: S.stoTuneDays });     // 0.92.0
const BAND_NAMES = { now: tr("heute"), preheat: tr("nur vorheizen"), lower: tr("nur absenken"), mix: tr("Kompromiss") };
function drawStorage(D) {
  const plan = D.series, sim = S.stoSim ? S.stoSim.series : null, show = sim || plan;
  const lbl = sim ? tr("Simulation") : tr("Plan");
  const dash = (col) => ({ lineStyle: { color: col, width: 1.2, type: [6, 4] } });
  const dot = (col) => ({ lineStyle: { color: col, width: 1.4, type: [2, 3] } });
  const hasHz = !!(show.hz && show.hz.some((v) => v != null));
  const grid = { left: 44, right: hasHz ? 92 : 48, top: 40, bottom: 26 };
  // 1. heat, price, limits
  const ser = [{ name: `${tr("Wärme")} ${lbl}`, type: "bar", stack: "q", barWidth: "60%", data: stoMid(show, "heat"), itemStyle: { color: css("--heat"), opacity: 0.85 } }];
  if (show.fire && show.fire.some((v) => v > 0.01)) ser.push({ name: tr("Kamin erwartet"), type: "bar", stack: "q", data: stoMid(show, "fire"), itemStyle: { color: css("--fire"), opacity: 0.8 } });
  if (show.dhw && show.dhw.some((v) => v > 0.01)) ser.push({ name: tr("Warmwasser geplant"), type: "bar", barGap: "-100%", data: stoMid(show, "dhw"), itemStyle: { color: css("--dhw"), opacity: 0.6 } });
  if (show.rate && show.rate.some((v) => v != null)) ser.push(Object.assign(rateSeries(stoMid(show, "rate"), 0), { xAxisIndex: undefined, yAxisIndex: undefined }));
  if (show.pv && show.pv.some((v) => v > 0.01)) ser.push({ name: tr("PV-Überschuss (kW el)"), type: "bar", barGap: "-100%", data: stoMid(show, "pv"), itemStyle: { color: css("--cheap"), opacity: 0.35 } });
  if (show.pv_fc && show.pv_fc.some((v) => v > 0.01)) ser.push(ln(tr("PV-Prognose (kW el)"), stoMid(show, "pv_fc"), css("--cheap"), Object.assign({ step: "middle" }, dash(css("--cheap")))));
  if (sim) ser.push(ln(tr("Wärme aktueller Plan"), stoMid(plan, "heat"), css("--heat2"), Object.assign({ step: "middle" }, dash(css("--heat2")))));
  ser.push(ln(tr("ohne Speicher"), stoMid(show, "base"), css("--mu"), dot(css("--mu"))));
  if (show.curve && show.curve.some((v) => v != null)) ser.push(ln(tr("nur Heizkurve"), stoMid(show, "curve"), css("--exp"), Object.assign({ step: "middle" }, dash(css("--exp")))));
  if (show.min_heat) {
    ser.push(ln(tr("kleinste Dauerleistung"), stoMid(show, "min_heat"), css("--mu"), { step: "middle", lineStyle: { color: css("--mu"), width: 1, type: [2, 3] } }));
    if (D.net_limits && show.gross_max) ser.push(ln(tr("größte Leistung brutto"), stoMid(show, "gross_max"), css("--line"), { step: "middle", lineStyle: { color: css("--mu"), width: 1, type: [1, 4] } }));
    ser.push(ln(D.net_limits ? tr("größte Leistung netto (Planer)") : tr("größte Leistung"), stoMid(show, "max_heat"), css("--tx2"), { step: "middle", lineStyle: { color: css("--tx2"), width: 1, type: [2, 3] } }));
  }
  const src = plan.price_source || [];
  const price = stoMid(show, "price");
  if (src.some((s) => s && s !== "tibber")) {
    ser.push(ln(tr("Preis bekannt (ct/kWh)"), price.map((p, i) => [p[0], src[i] === "tibber" ? p[1] : null]), css("--exp"), { yAxisIndex: 1 }));
    ser.push(ln(tr("Preis geschätzt (ct/kWh)"), price.map((p, i) => [p[0], src[i] !== "tibber" || src[i + 1] !== "tibber" ? p[1] : null]), css("--exp"), Object.assign({ yAxisIndex: 1 }, dash(css("--exp")))));
  } else {
    ser.push(ln(tr("Preis (ct/kWh)"), price, css("--exp"), { yAxisIndex: 1, lineStyle: { color: css("--exp"), width: 1.4 } }));
  }
  if (hasHz) {                                   // 0.72.0: the compressor frequency each hour needs
    const hzTip = { valueFormatter: (v) => (v == null ? "–" : `${fmt(v, 0)} Hz`) };
    ser.push(ln(`${tr("Verdichter Hz")} ${lbl}`, stoMid(show, "hz"), css("--plan"), { yAxisIndex: 2, step: "middle", tooltip: hzTip, lineStyle: { color: css("--plan"), width: 2 } }));
    if (sim && plan.hz) ser.push(ln(tr("Verdichter Hz aktueller Plan"), stoMid(plan, "hz"), css("--plan"), Object.assign({ yAxisIndex: 2, step: "middle", tooltip: hzTip }, dash(css("--plan")))));
  }
  if (show.dhw_window && show.t.length) {
    const a = new Date(show.t[0]).getTime() + show.dhw_window.start_h * H_MS;
    ser[0].markArea = { silent: true, itemStyle: { color: css("--dhw"), opacity: 0.12 }, label: { color: css("--mu"), fontSize: 10 }, data: [[{ name: tr("Warmwasser"), xAxis: a }, { xAxis: a + show.dhw_window.hours * H_MS }]] };
  }
  chart($("#sto1")).setOption({ animation: false, legend: legendOpt(), tooltip: tip(), grid, xAxis: stoAxisX(),
    yAxis: [axisY({ name: "kW", nameTextStyle: { color: css("--mu") }, scale: false }), axisY({ name: "ct", nameTextStyle: { color: css("--mu") }, position: "right", splitLine: { show: false } })]
      .concat(hasHz ? [axisY({ name: "Hz", nameTextStyle: { color: css("--mu") }, position: "right", offset: 44, min: 0, splitLine: { show: false }, axisLabel: { color: css("--mu"), formatter: (v) => `${v}` } })] : []), series: ser });
  // 2. room with the band
  const band = sim ? S.stoSim.band : D.band, tg = D.target;
  const room = [ln(`${tr("Raum")} ${lbl}`, stoEnd(show, "room", D.room_now), css("--room"), { lineStyle: { color: css("--room"), width: 2.2 } })];
  if (sim) room.push(ln(tr("Raum aktueller Plan"), stoEnd(plan, "room", D.room_now), css("--room"), dash(css("--room"))));
  if (show.base_room) room.push(ln(tr("Raum ohne Speicher"), stoEnd(show, "base_room", D.room_now), css("--mu"), dot(css("--mu"))));
  // 0.95.6: the band follows the target of each hour (room-control shift); price band green, the PV
  // band above it yellow in the hours with PV surplus; the target as a dotted step line
  const tgh = show.t.map((_, i) => (tg == null ? null : tg + ((show.shift || plan.shift || [])[i] || 0)));
  if (tg != null && band) {
    const x = (i) => new Date(show.t[i]).getTime();
    room.push({ name: tr("Komfortband (−{0} / +{1} K)", [num(band.expensive_k), num(band.cheap_k)]), type: "line", data: [], silent: true,
      itemStyle: { color: css("--room"), opacity: 0.35 }, lineStyle: { width: 0 },
      markArea: { silent: true, itemStyle: { color: css("--room"), opacity: 0.08 },
        data: tgh.map((t, i) => [{ xAxis: x(i), yAxis: t - band.expensive_k }, { xAxis: x(i) + H_MS, yAxis: t + band.cheap_k }]) } });
    if (band.pv_k > band.cheap_k + 0.001) {
      const pvh = tgh.map((t, i) => [t, (show.pv || [])[i] || 0, i]).filter(([, v]) => v > 0.05);
      if (pvh.length) room.push({ name: tr("Vorheizen mit PV bis"), type: "line", data: [], silent: true, itemStyle: { color: css("--warn") }, lineStyle: { width: 0 },
        markArea: { silent: true, itemStyle: { color: css("--warn"), opacity: 0.16 },
          data: pvh.map(([t, , i]) => [{ xAxis: x(i), yAxis: t + band.cheap_k }, { xAxis: x(i) + H_MS, yAxis: t + band.pv_k }]) } });
    }
    room.push(ln(tr("Ziel"), tgh.map((t, i) => [x(i), t]).concat(show.t.length ? [[x(show.t.length - 1) + H_MS, tgh[tgh.length - 1]]] : []),
      css("--tx2"), { step: "end", lineStyle: { color: css("--tx2"), width: 1.2, type: [8, 4] } }));
  }
  const ys = [].concat(...room.map((s) => s.data.map((p) => p[1]))).filter((v) => v != null);
  if (tg != null && band) tgh.forEach((t) => ys.push(t - band.expensive_k, t + Math.max(band.cheap_k, band.pv_k)));
  chart($("#sto2")).setOption({ animation: false, legend: legendOpt(), tooltip: tip(), grid, xAxis: stoAxisX(),
    yAxis: axisY({ min: Math.min(...ys) - 0.05, max: Math.max(...ys) + 0.05, axisLabel: { color: css("--mu"), formatter: (v) => fmt(v, 1) } }), series: room });
  // 3. screed and expected supply
  const sc = [ln(`${tr("Estrich")} ${lbl}`, stoEnd(show, "screed", D.screed_now), css("--warn"), { lineStyle: { color: css("--warn"), width: 2 } })];
  if (sim && plan.screed) sc.push(ln(tr("Estrich aktueller Plan"), stoEnd(plan, "screed", D.screed_now), css("--warn"), dash(css("--warn"))));
  if (show.base_screed) sc.push(ln(tr("Estrich ohne Speicher"), stoEnd(show, "base_screed", D.screed_now), css("--warn"), dot(css("--warn"))));
  if (show.supply) sc.push(ln(`${tr("Vorlauf")} ${lbl}`, stoMid(show, "supply"), css("--heat"), { showSymbol: true, symbolSize: 4 }));
  if (sim && plan.supply) sc.push(ln(tr("Vorlauf aktueller Plan"), stoMid(plan, "supply"), css("--heat"), dash(css("--heat"))));
  const gross = show.supply_gross || plan.supply_gross;
  if (gross && show.supply && gross.some((g, i) => g != null && show.supply[i] != null && g > show.supply[i] + 0.05)) {
    sc.push(ln(tr("Vorlauf gesendet (brutto, mit Abtau-Zuschlag)"), stoMid(Object.assign({}, show, { supply_gross: gross }), "supply_gross"), css("--heat2"), { lineStyle: { color: css("--heat2"), width: 1, type: [6, 2, 2, 2] } }));
  }
  if (show.base_supply) sc.push(ln(tr("Vorlauf ohne Speicher"), stoMid(show, "base_supply"), css("--heat"), dot(css("--heat"))));
  if (D.sent != null && show.t.length) sc.push({ name: tr("gesendet jetzt"), type: "scatter", symbol: "diamond", symbolSize: 11, data: [[new Date(show.t[0]).getTime(), D.sent]], itemStyle: { color: css("--heat") } });
  chart($("#sto3")).setOption({ animation: false, legend: legendOpt(), tooltip: tip(), grid, xAxis: stoAxisX(), yAxis: axisY(), series: sc });
  // 4. outdoor and COP
  if ($("#sto4")) {
    chart($("#sto4")).setOption({ animation: false, legend: legendOpt(), tooltip: tip(), grid, xAxis: stoAxisX(),
      yAxis: [axisY({ name: "°C", nameTextStyle: { color: css("--mu") } }), axisY({ name: "COP", nameTextStyle: { color: css("--mu") }, position: "right", splitLine: { show: false } })],
      series: [ln(tr("Außentemperatur"), stoMid(show, "outdoor"), css("--dhw")), ln("COP", stoMid(show, "cop"), css("--cheap"), { yAxisIndex: 1 })] });
  }
}
function savingsHTML() {
  const V = S.stoSav || {};
  const body = (V.points || []).length ? `<div id="stosav" class="chart" style="height:${chartH(220)}px"></div>` : `<p class="sub">${tr("Keine Pläne im Zeitraum.")}</p>`;
  return `<div class="card mt"><h3>${tr("Erwartete Ersparnis je Plan")} ${selChips("sav", STO_RANGES, S.stoSavDays)}</h3>${body}
    <p class="sub">${tr("Erwartung jedes Plans für die nächsten 24 Stunden, nicht die gemessene Ersparnis (die steht in der Statistik). Mehr oder weniger gespeicherte Wärme als ohne Speicher ist eingerechnet. Gegenüber der Heizkurve kann der Wert negativ sein: wenn FloorTwin einen zu kühlen Raum aufheizt oder für später vorheizt, denn die Heizkurve sieht nur die Außentemperatur.")}</p></div>`;
}
function copHTML() {
  const C = S.stoCop || {};
  let btn = "";
  if (!C.configured) btn = tr("<p class=\"sub\">Zum Lernen aus dem Verlauf werden Wärme-, Strom-, Außen- und Vorlauf-Entität benötigt.</p>");
  else if (C.pending) btn = tr("<p class=\"sub\">Neu lernen aus dem Verlauf ist angefordert – läuft im nächsten Zyklus im Hintergrund.</p>");
  else btn = `<div>${actionBtn("cop_relearn", tr("Aus dem Verlauf neu lernen"))} <span class="act-msg sub"></span></div>${actionNote()}<p class="sub">${tr("Baut das Kennfeld aus dem HA-Verlauf (Fit-Fenster) neu auf: Wärme, Strom, Außentemperatur und Vorlauf je 10 min, nur Heizbetrieb.")}</p>`;
  const chartHtml = (C.bins || []).length ? `<div id="stocop" class="chart" style="height:${chartH(320)}px"></div><p class="sub">${tr("Punktgröße = Stunden mit Daten; Werte mit Abtauverlusten (netto).")}</p>`
    : tr("<p class=\"sub\">Es werden Laufzeiten mit Vorlauf, Wärme und Strom gesammelt (je 2 K außen × 1 K Vorlauf).</p>");
  return `<div class="card mt"><h3>${tr("COP-Kennfeld (Außentemperatur × Vorlauf)")}</h3><p class="msgbox ${esc(C.level || "info")}">${md(C.text || "")}</p>
    ${C.history ? `<p class="sub">${esc(C.history)}</p>` : ""}${btn}${chartHtml}</div>`;
}
function replayHTML() {
  const R = S.stoReplay || {};
  let out = "";
  if (R.running) out = `<p class="sub">${tr("Läuft … {0} %", [fmt(100 * (R.progress || 0), 0)])}${R.eta_s != null ? ` · ${tr("noch etwa {0} min", [fmt(Math.max(1, R.eta_s / 60), 0)])}` : ""}</p><progress max="1" value="${R.progress || 0}" style="width:100%"></progress>`;
  else if (R.error) out = `<p class="msgbox warning">${esc(R.error)}</p>`;
  else if (R.result && R.result.kind === "bands") {   // 0.92.0: "Vorheizen/Absenken vergleichen"
    const r = R.result, rec = r.recommended || {}, b = r.without_storage || {}, cv = r.coverage || {};
    const k = (v) => `${fmt(v, 2)} K`;
    const row = (x) => [`${BAND_NAMES[x.id] || x.id}${rec.id === x.id ? " ★" : ""}`, k(x.cheap_k), k(x.expensive_k), fmt(x.cost_eur_per_day, 2),
      x.saving_eur_per_day == null ? "–" : fmt(x.saving_eur_per_day, 2), `${x.room_mean_dev_k >= 0 ? "+" : ""}${fmt(x.room_mean_dev_k, 2)}`, fmt(x.room_min_dev_k, 2),
      `${fmt(x.hours_below, 0)} (${fmt(100 * (x.below_share || 0), 0)} %)`, fmt(x.hours_above, 0)];
    out = (cv.days != null ? `<p class="sub">${tr("Abgedeckt: {0} Tage, außen {1} … {2} °C (Ø {3}), PV-Überschuss {4} kWh, Preisspanne Ø {5} ct pro Tag.", [fmt(cv.days, 1), fmt(cv.outdoor_min, 0), fmt(cv.outdoor_max, 0), fmt(cv.outdoor_mean, 1), fmt(cv.pv_surplus_kwh, 0), cv.price_spread_ct == null ? "–" : fmt(cv.price_spread_ct, 0)])}</p>` : "")
      + (r.short ? `<p class="msgbox warning">${tr("Der Zeitraum ist kürzer als 7 Tage – zu kurz für eine sichere Empfehlung.")}</p>` : "")
      + recTable({ columns: [tr("Variante"), tr("Vorheizen"), tr("Absenken"), tr("Kosten €/Tag"), tr("Ersparnis €/Tag"), tr("Raum Ø ggü. Ziel K"), tr("tiefster Wert K"), tr("Stunden unter Ziel − Absenkung"), tr("Stunden über Ziel + Vorheizen")],
        rows: r.bands.map(row).concat([[tr("ohne Speicher"), "–", "–", fmt(b.cost_eur_per_day, 2), "–", b.room_mean_dev_k == null ? "–" : fmt(b.room_mean_dev_k, 2), b.room_min_dev_k == null ? "–" : fmt(b.room_min_dev_k, 2), "–", "–"]]) })
      + `<p class="sub">${tr("Ohne Speicher hat kein Band: Regler C hält das Ziel und pendelt knapp darum, deshalb dort keine Stundenzahlen.")}</p>`
      + (rec.id ? `<p><b>${tr("Empfehlung: {0}", [BAND_NAMES[rec.id] || rec.id])}</b> – ${esc(rec.why || "")}</p>
        <div>${actionBtn("storage_band_apply", tr("Übernehmen"), { reload: true, confirm: tr("Vorheizen und Absenken der Empfehlung in die Konfiguration schreiben?") })} <span class="act-msg sub"></span></div>` : "")
      + `<p class="sub">${tr("Modellrechnung mit den echten Eingangsdaten (die Zukunft ist dabei bekannt): die echte Ersparnis ist kleiner, vor allem bei starkem Absenken, das auf eine gute Vorhersage angewiesen ist. Vorheizen ohne Absenken ist zugleich eine Reserve gegen Vorhersagefehler. PV-Vorheizen ist bei allen Varianten an.")}</p>`;
  } else if (R.result && R.result.rows) {         // 0.82.0: "Automatisch abstimmen"
    const r = R.result, rec = r.recommended || {}, b = r.without_storage || {};
    const cv = r.coverage || {};
    const age = R.finished ? (Date.now() - Date.parse(R.finished)) / 86400000 : 0;
    const head = (cv.days != null ? `<p class="sub">${tr("Abgedeckt: {0} Tage, außen {1} … {2} °C (Ø {3}), PV-Überschuss {4} kWh, Preisspanne Ø {5} ct pro Tag.", [fmt(cv.days, 1), fmt(cv.outdoor_min, 0), fmt(cv.outdoor_max, 0), fmt(cv.outdoor_mean, 1), fmt(cv.pv_surplus_kwh, 0), cv.price_spread_ct == null ? "–" : fmt(cv.price_spread_ct, 0)])}</p>` : "")
      + (r.short ? `<p class="msgbox warning">${tr("Der Zeitraum ist kürzer als 7 Tage – zu kurz für eine sichere Empfehlung.")}</p>` : "")
      + (age > 30 ? `<p class="msgbox info">${tr("Letzte Abstimmung vor {0} Tagen – im Winter etwa monatlich wiederholen, Wetter und Preise ändern sich.", [fmt(age, 0)])}</p>` : "");
    const row = (x) => [`${fmt(x.tolerance_pct, 0)} %${rec.tolerance_pct === x.tolerance_pct ? " ★" : ""}`, fmt(x.cost_eur_per_day, 2), x.saving_eur_per_day == null ? "–" : fmt(x.saving_eur_per_day, 2), fmt(x.starts_per_day, 2), fmt(x.mean_run_h, 1), x.first_hour_max_kw == null ? "–" : fmt(x.first_hour_max_kw, 2), fmt(x.room_min, 2)];
    out = head + recTable({ columns: [tr("Mehrkosten für Ruhe"), tr("Kosten €/Tag"), tr("Ersparnis €/Tag"), tr("Starts/Tag"), tr("Ø Lauf h"), tr("erste Stunde max kW"), tr("Raum min °C")],
      rows: r.rows.map(row).concat([[tr("ohne Speicher"), fmt(b.cost_eur_per_day, 2), "–", fmt(b.starts_per_day, 2), fmt(b.mean_run_h, 1), b.first_hour_max_kw == null ? "–" : fmt(b.first_hour_max_kw, 2), fmt(b.room_min, 2)]]) })
      + (rec.tolerance_pct != null ? `<p><b>${tr("Empfehlung: {0} %", [fmt(rec.tolerance_pct, 0)])}</b> – ${esc(rec.why || "")}</p>
        <div>${actionBtn("storage_tolerance_apply", tr("Übernehmen"), { reload: true, confirm: tr("Die empfohlene Mehrkosten-Grenze in die Konfiguration schreiben?") })} <span class="act-msg sub"></span></div>` : "")
      + `<p class="sub">${tr("Modellrechnung mit den echten Eingangsdaten (die Zukunft ist dabei bekannt); Ersparnis gegenüber ohne Speicher.")}</p>`;
  } else if (R.result && R.result.storage) {
    const r = R.result, row = (n, x) => [n, x.cost_eur_per_day, x.starts, x.mean_run_h, `${fmt(100 * x.in_band_share, 0)} %`, `${fmt(x.room_min, 2)}–${fmt(x.room_max, 2)}`];
    out = recTable({ columns: ["", tr("Kosten €/Tag"), tr("Starts"), tr("Ø Lauf h"), tr("Zeit im Band"), tr("Raum min–max °C")], rows: [row(tr("mit Speicher"), r.storage), row(tr("ohne Speicher"), r.without_storage)] })
      + `<p class="sub">${r.hours} ${tr("Stunden (")}${R.days} ${R.days === 1 ? tr("Tag") : tr("Tage")}${tr(") · Ersparnis")} ${fmt(r.saving_eur_per_day, 3)} ${tr("€/Tag · Modellrechnung mit den echten Eingangsdaten (die Zukunft ist dabei bekannt).")}</p>`;
  }
  return out;
}
function planevalHTML() {
  const E = S.stoPe || {};
  let body;
  if (!E.plans) body = tr("<p class=\"sub\">Im Zeitraum gibt es noch keine Speicherpläne im Log.</p>");
  else {
    const rk = ["1h", "3h", "6h"].map((l) => { const r = (E.room || {})[l]; return kpi(`${tr("Raum nach {0} h", [l.slice(0, -1)])}`, r ? `±${fmt(r.mae, 2)} <small>K</small>` : "–", r ? `${tr("Schieflage {0} K · {1} Pläne", [fmt(r.bias, 2), r.n])}` : ""); }).join("");
    body = `<div class="kpis">${rk}${kpi(tr("Zeit im Band"), E.in_band_share == null ? "–" : `${fmt(100 * E.in_band_share, 0)} <small>%</small>`)}</div>
      <p class="sub">${tr("Mittlere Abweichung geplanter gegen gemessenen Raum; Schieflage &gt; 0 = Plan zu warm.")}${E.heat ? ` ${tr("Wärme der nächsten Stunde: geplant gegen geliefert ±{0} kW (Schieflage {1} kW, {2} Stunden).", [fmt(E.heat.mae_kw, 2), fmt(E.heat.bias_kw, 2), E.heat.n])}` : ""}</p>
      ${(E.room_series || []).length ? `<div id="pe1" class="chart" style="height:${chartH(240)}px"></div>` : ""}
      ${(E.heat_series || []).length ? `<div id="pe2" class="chart" style="height:${chartH(220)}px"></div>` : ""}
      ${recTable(E.table)}<p class="sub">${tr("Starts aus der gelieferten Wärme (≥ 0,3 kW); Kosten gemessen = Heizstrom × Stundenpreis der 24 h nach dem ersten Plan des Tages.")}</p>`;
  }
  const R = S.stoReplay || {};
  return `<div class="card mt"><h3>${tr("Plan gegen Wirklichkeit")} ${selChips("pe", STO_RANGES, S.stoPeDays)}</h3>${body}
    <h4>${tr("Auswertung mehrerer Tage (Nachspielen)")}</h4>
    <p class="sub">${tr("Der Zeitraum wird auf dem Modell mit den aufgezeichneten Preisen, PV und Außentemperaturen nachgespielt: Speicherplan mit den aktuellen Einstellungen gegen Regelung (C) ohne Speicher. Dauert je Tag etwa eine halbe Minute.")}</p>
    <div>${actionBtn("storage_replay", tr("Nachspielen"), { disabled: R.running })} ${actionBtn("storage_autotune", tr("Automatisch abstimmen"), { disabled: R.running })} ${actionBtn("storage_bandtune", tr("Vorheizen/Absenken vergleichen"), { disabled: R.running })} ${selChips("tune", TUNE_RANGES, S.stoTuneDays)} <span class="act-msg sub"></span></div>
    <p class="sub">${tr("Automatisch abstimmen spielt die gewählten Tage (eigene Auswahl, Standard 14; „alles“ = das ganze Log, etwa 2–4 Wochen) mit 0, 2, 5 und 10 % Mehrkosten für Ruhe nach und empfiehlt die Stufe, nach der weitere Ruhe kaum noch Starts spart. Je Tag und Stufe etwa eine halbe Minute; es läuft im Hintergrund weiter.")} ${tr("Vorheizen/Absenken vergleichen spielt dieselben Tage mit den heutigen Offsets, nur Vorheizen, nur Absenken und einem Kompromiss (0,1 K mehr Vorheizen, 0,1 K Absenken) nach und empfiehlt die billigste Variante, bei der der Raum in höchstens 2 % der Stunden tiefer fällt als Ziel − ihre Absenkung (0,02 K Rechentoleranz). Ohne Speicher zählt das Ziel selbst.")}</p>${actionNote()}<div id="replayout">${replayHTML()}</div></div>`;
}
function drawStorageExtras() {
  const V = S.stoSav || {};
  if ($("#stosav")) chart($("#stosav")).setOption({ animation: false, legend: legendOpt(), tooltip: tip(), grid: { left: 44, right: 16, top: 48, bottom: 26 },
    xAxis: axisX({ axisLabel: { color: css("--mu"), hideOverlap: true, formatter: (v) => stoTime(v, S.stoSavDays) } }),
    yAxis: axisY({ name: tr("€/Tag"), nameTextStyle: { color: css("--mu") } }), series: [ln(tr("gegenüber ohne Speicher"), V.points.map((p) => [p.t, p.v]), css("--cheap")),
      ...(V.points.some((p) => p.curve != null) ? [ln(tr("gegenüber Heizkurve"), V.points.map((p) => [p.t, p.curve]), css("--exp"))] : [])] });
  const C = S.stoCop || {};
  if ($("#stocop")) {
    const cops = C.bins.map((b) => b.cop);
    chart($("#stocop")).setOption({ animation: false, grid: { left: 44, right: 70, top: 16, bottom: 40 },
      tooltip: { trigger: "item", backgroundColor: css("--card2"), borderColor: css("--line"), textStyle: { color: css("--tx"), fontSize: 12 },
        formatter: (p) => `${tr("Außen {0} °C · Vorlauf {1} °C", [fmt(p.value[0], 1), fmt(p.value[1], 1)])}<br>COP ${fmt(p.value[2], 2)} · ${fmt(p.value[3], 1)} h` },
      visualMap: { type: "continuous", dimension: 2, min: Math.min(...cops), max: Math.max(...cops), calculable: false, right: 0, top: "middle", itemHeight: 140,
        text: ["COP", ""], textStyle: { color: css("--mu") }, inRange: { color: [css("--exp"), css("--warn"), css("--cheap")] }, formatter: (v) => fmt(v, 1) },
      xAxis: { type: "value", scale: true, name: tr("Außen °C"), nameLocation: "middle", nameGap: 26, nameTextStyle: { color: css("--mu") }, axisLabel: { color: css("--mu") }, splitLine: { lineStyle: { color: css("--line"), type: "dashed" } } },
      yAxis: axisY({ name: tr("Vorlauf °C"), nameTextStyle: { color: css("--mu") } }),
      series: [{ type: "scatter", data: C.bins.map((b) => [b.outdoor, b.supply, b.cop, b.hours]), symbolSize: (v) => 8 + Math.min(20, 2 * v[3]) }] });
  }
  const E = S.stoPe || {};
  if ($("#pe1")) chart($("#pe1")).setOption({ animation: false, legend: legendOpt(), tooltip: tip(), grid: { left: 44, right: 16, top: 48, bottom: 26 },
    xAxis: axisX({ axisLabel: { color: css("--mu"), hideOverlap: true, formatter: (v) => stoTime(v, S.stoPeDays) } }),
    yAxis: axisY(), series: [ln(tr("Raum gemessen"), E.room_series.map((p) => [p.t, p.measured]), css("--room")), ln(tr("Raum geplant (1 h vorher)"), E.room_series.map((p) => [p.t, p.planned]), css("--plan"), { lineStyle: { color: css("--plan"), width: 1.4, type: [2, 3] } })] });
  if ($("#pe2")) chart($("#pe2")).setOption({ animation: false, legend: legendOpt(), tooltip: tip(), grid: { left: 44, right: 16, top: 48, bottom: 26 },
    xAxis: axisX({ axisLabel: { color: css("--mu"), hideOverlap: true, formatter: (v) => stoTime(v, S.stoPeDays) } }),
    yAxis: axisY({ name: "kW", nameTextStyle: { color: css("--mu") } }),
    series: [{ name: tr("geliefert (kW)"), type: "bar", data: E.heat_series.map((p) => [p.t, p.delivered]), itemStyle: { color: css("--heat"), opacity: 0.8 } },
      ln(tr("geplant (kW)"), E.heat_series.map((p) => [p.t, p.planned]), css("--plan"), { showSymbol: true, symbolSize: 4, lineStyle: { color: css("--plan"), width: 1.4, type: [2, 3] } })] });
}
let replayT = null;
function stoClear() { S.stoSim = null; S.stoBand = null; S.stoRuns = []; }
function pollReplay(tries = 0) {
  clearTimeout(replayT);
  replayT = setTimeout(async () => {
    try { S.stoReplay = await getJSON("./api/storage/replay"); } catch (e) { return; }
    const out = $("#replayout");
    if (out) out.innerHTML = replayHTML();
    if (S.stoReplay.running || tries > 0) pollReplay(S.stoReplay.running ? 0 : tries - 1);
    else document.querySelectorAll('button[data-action="storage_replay"], button[data-action="storage_autotune"], button[data-action="storage_bandtune"]').forEach((b) => { b.disabled = false; });
  }, 1500);
}
const stoTitle = (D) => (D.over ? tr("Letzter Plan") : tr("Plan jetzt"));                // 0.134.0
const stoShadow = (D) => (D.over ? (D.no_plan ? `<p class="msgbox info">${esc(D.no_plan)}</p>` : "") : D.mode === "shadow" ? `<p class="msgbox info">${tr("Dieser Plan rechnet nur mit. Die Heizung steuert Regler C.")} <a href="#/einstellungen">${tr("Umschalten in den Einstellungen")}</a></p>` : "");
function renderStorage(root) {
  const D = S.storage || {};
  if (D.mode === "off") { root.innerHTML = `<div class="card"><h3>${tr("Estrich als Speicher")}</h3><p>${md(D.mode_text)}</p><p class="sub"><a href="#/einstellungen">${tr("Umschalten in den Einstellungen")}</a></p></div>`; return; }
  if (!D.available) { root.innerHTML = `<div class="card"><h3>${tr("Estrich als Speicher")}</h3><p class="msgbox info">${esc(D.no_plan || tr("Noch kein Plan."))}</p><p class="sub">${md(D.mode_text || "")}</p></div>`; return; }
  const sim = !!S.stoSim;
  if (!isExpert()) {                     // 0.93.0: the standard view – the plan's figures and the savings
    root.innerHTML = `<div class="card"><h3>${stoTitle(D)} <span class="sub">${tr("von")} ${esc(dayTime(D.ts))}</span></h3>${stoShadow(D)}${stoKpis(D, true)}</div>
      ${savingsHTML()}
      ${expertHint(tr("Simulation, Estrich und Vorlauf, COP, Plan gegen Wirklichkeit und Nachspielen zeigt die Ansicht Experte."))}`;
    drawStorageExtras();
    wireExpertHint(root);
    root.querySelectorAll(".chips.sel button").forEach((b) => b.addEventListener("click", async () => {
      S.stoSavDays = Number(b.dataset.v);
      b.parentElement.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
      try { await load(["stoSav"]); } catch (e) { return; }
      show();
    }));
    return;
  }
  root.innerHTML = `<div class="card"><h3>${stoTitle(D)} <span class="sub">${tr("von")} ${esc(dayTime(D.ts))}${sim ? tr(" · Simulation") : ""}</span></h3>${stoShadow(D)}${stoKpis(D)}</div>
    ${stoFormHTML(D)}
    <div class="grid g-why mt">
      ${chartCard("sto1", tr("Wärme, Preis und Grenzen"), chartH(300), [D.price_text, D.limits_text].filter(Boolean).map(md).join(" "))}
      ${chartCard("sto2", tr("Raum"), chartH(300), tr("Flächen: Band um das Ziel je Stunde – grün von „Absenken bis“ bis „Vorheizen mit Netzstrom“, gelb darüber bis „Vorheizen mit PV“ in den Stunden mit PV-Überschuss; gestrichelt: das Ziel."))}
      ${chartCard("sto3", tr("Estrich und erwarteter Vorlauf"), chartH(320), tr("Vorlauf: Stundenmittel des erwarteten Vorlaufs (Estrich + Wärme ÷ Wärmeübergang); Lücken = keine Wärme geplant. Gesendet wird zusätzlich die Anpassung an die Wärmepumpe – die Raute zeigt den Wert jetzt."))}
      ${(D.series.outdoor && D.series.cop) ? chartCard("sto4", tr("Außentemperatur und COP") + (D.cop_source || ""), chartH(300), tr("Der Plan rechnet jede Stunde mit dem COP bei der vorhergesagten Außentemperatur – wärmere Stunden sind billiger, dazu kommt der COP-Verlust durch höheren Vorlauf.")) : ""}
    </div>
    ${sim ? "" : savingsHTML()}${copHTML()}${planevalHTML()}
    <p class="sub mt">${md(D.mode_text || "")} <a href="#/einstellungen">${tr("Umschalten in den Einstellungen")}</a></p>`;
  drawStorage(D);
  drawStorageExtras();
  wireActions(root);
  root.querySelectorAll(".chips.sel button").forEach((b) => b.addEventListener("click", async () => {
    const kind = b.parentElement.dataset.kind, v = Number(b.dataset.v);
    if (kind === "tune") { S.stoTuneDays = v; b.parentElement.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); return; }
    if (kind === "sav") S.stoSavDays = v; else S.stoPeDays = v;
    b.parentElement.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
    try { await load([kind === "sav" ? "stoSav" : "stoPe"]); } catch (e) { return; }
    show();
  }));
  root.querySelectorAll("[data-band]").forEach((el) => el.addEventListener("change", () => {
    const v = numIn(el.value);
    S.stoBand = Object.assign({}, S.stoBand || {}, v == null ? {} : { [el.dataset.band]: v });
    const r = $("#simreset");
    if (r) r.disabled = false;
  }));
  root.querySelectorAll("[data-profile]").forEach((b) => b.addEventListener("click", (ev) => {
    ev.preventDefault();
    const inp = root.querySelector(`[data-band="${b.dataset.profile}"]`);
    root.querySelectorAll(`[data-profile="${b.dataset.profile}"]`).forEach((x) => x.classList.toggle("on", x === b));
    if (!inp) return;
    if (b.dataset.v === "") { inp.focus(); return; }          // Eigene: type any value
    inp.value = decMark(Number(b.dataset.v));
    inp.dispatchEvent(new Event("change"));
  }));
  const adv = $("#simadv");
  if (adv) adv.addEventListener("toggle", () => { S.stoAdv = adv.open; });
  const sb = $("#simbtn");
  if (sb) sb.addEventListener("click", async () => {
    const band = readBand();
    S.stoBand = band;
    sb.disabled = true;
    $("#simmsg").textContent = tr("rechnet …");
    try {
      const r = await fetch("./api/storage/simulate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ band }) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || !j.ok) { $("#simmsg").textContent = j.message || j.detail || `${tr("Fehler")} ${r.status}`; $("#simmsg").classList.add("err"); sb.disabled = false; return; }
      S.stoSim = j;
      S.stoBand = j.band;
      const b = j.band, k = j.kpis;
      S.stoRuns.push([S.stoRuns.length + 1, b.expensive_k, b.cheap_k, b.pv_k, k.savings_day, b.tolerance_pct, b.min_run_hours, k.starts, k.longest_run_h, j.room_min, j.room_max, j.screed_max, k.status]);
      show();
    } catch (e) { $("#simmsg").textContent = e.message; sb.disabled = false; }
  });
  const rs = $("#simreset");
  if (rs) rs.addEventListener("click", () => { S.stoSim = null; S.stoBand = null; S.stoRuns = []; show(); });
  root.querySelectorAll('button[data-action="storage_replay"], button[data-action="storage_autotune"], button[data-action="storage_bandtune"]').forEach((b) => b.addEventListener("click", () => setTimeout(() => pollReplay(4), 300)));
  if ((S.stoReplay || {}).running) pollReplay();
}

/* ------------------------------------------------------------------ Warmwasser */
const DHW_REASON_LONG = { mandatory_open: tr("Pflichtladung offen"), extra_top_low: tr("Extra-Ladung (oben unter {below} °C)"),
  extra_predicted: tr("Extra-Ladung absehbar (oben fällt in etwa {cross} h unter {below} °C)"), tank_warm: tr("Speicher warm genug"),
  done: tr("Pflichtladung erledigt"), manual_requested: tr("weitere Ladung von Hand angefordert") };

/* ------------------------------------------------------------------ Statistik (0.75.0) */
const STAT_PERIODS = [["day", tr("Tag")], ["month", tr("Monat")], ["year", tr("Jahr")]];
const STAT_AZ = { day: tr("TAZ"), month: tr("MAZ"), year: tr("JAZ") };
const STAT_NOW = { day: tr("Heute"), month: tr("Dieser Monat"), year: tr("Dieses Jahr") };
function statLabel(key, period) {
  if (period === "year") return key;
  const [y, m, d] = key.split("-");
  if (period === "month") return FT_LANG === "en" ? `${MONTHS_EN[Number(m) - 1]} ${y}` : `${m}.${y}`;
  return dayMonth(d, m);
}
function renderStats(root) {
  const V = S.stats || {}, per = V.period || "day", rows = V.rows || [], az = STAT_AZ[per];
  const chips = `<div class="chips sel" data-kind="stat">${STAT_PERIODS.map((o) => `<button data-v="${o[0]}" class="${o[0] === per ? "on" : ""}">${o[1]}</button>`).join("")}</div>`;
  if (!V.configured) {
    root.innerHTML = `<div class="card"><h3>${tr("Statistik")}</h3><p class="sub">${tr("Für die Statistik werden die Entitäten für Wärmeleistung (")}<code>thermal_power_entity</code>${tr("), Stromaufnahme (")}<code>power_consumption_entity</code>${tr(") und Außentemperatur gebraucht.")}</p></div>`;
    return;
  }
  const r0 = rows[0];
  const eur = (v) => (v == null ? "–" : `${fmt(v, 2)} <small>${FT_CUR}</small>`);
  const azv = (v) => (v != null ? fmt(v, 2) : "–");
  const ct = (r, k) => (r[k] != null ? `Ø ${fmt(r[k], 1)} ct/kWh${r.fixed_price_hours ? ` · ${tr("{0} h zum Festpreis", [fmt(r.fixed_price_hours, 0)])}` : ""}` : `${tr("Preise für {0} % der Stunden bekannt", [fmt(100 * r.price_share, 0)])}`);
  // 0.90.0: each saving against the actual cost of the same hours
  const saveSub = (r) => (r.c_cost_eur != null
    ? `${tr("ohne Speicher {0} € gegen Ist {1} € an {2} nachgerechneten Tagen · Regelung (C) {3} kWh", [fmt(r.c_cost_eur, 2), fmt(r.c_actual_eur, 2), fmt(r.c_days, 0), fmt(r.c_heat_kwh, 1)])}${negNote(r.savings_vs_c_eur)}`
    : tr("Regelung (C), nachgerechnet nach Tagesende"));
  const cover = (r) => `${fmt(r.hours, 0)} / ${fmt(r.hours_possible, 0)} h`;
  // 0.91.0: the saving against C split into timing and quantity, its loss-free maximum and the plans' own expectation
  const splitSub = (r) => tr("Ladeverlust {0} € (mehr Strom für dieselbe Wärme) · möglich ohne Verluste {1} € · die Pläne erwarteten {2} €",
    [fmt(r.save_qty_eur, 2), fmt(r.save_bound_eur, 2), r.save_planned_eur != null ? fmt(r.save_planned_eur, 2) : "–"]);
  // heating and hot water are never summed (owner, 0.75.1)
  const kp = r0 ? `<h4 class="mt">${tr("Heizen")}</h4><div class="kpis">
    ${kpi(`${tr("Wärme")} ${STAT_NOW[per]}`, `${fmt(r0.heat_heating_kwh, 1)} <small>kWh</small>`, tr("in den Estrich, Abtauungen abgezogen"))}
    ${kpi(tr("Strom"), `${fmt(r0.el_heating_kwh, 1)} <small>kWh</small>`, tr("Heizen inklusive Abtauung"))}
    ${kpi(tr("{0} Heizen", [az]), azv(r0.az_heating), tr("Wärme ÷ Strom beim Heizen"))}
    ${kpi(tr("Kosten Heizen"), eur(r0.cost_heating_eur), ct(r0, "price_heating_ct"))}
    ${kpi(SAVE_TITLE, r0.savings_vs_c_eur != null ? eur(r0.savings_vs_c_eur) : "–", saveSub(r0))}
    ${r0.save_timing_eur != null ? kpi(tr("Speicher: Zeitgewinn"), eur(r0.save_timing_eur), splitSub(r0)) : ""}
    ${kpi(tr("Ersparnis gegenüber nur Heizkurve"), r0.savings_vs_curve_eur != null ? eur(r0.savings_vs_curve_eur) : "–", r0.curve_cost_eur != null ? tr("nur Heizkurve {0} € gegen Ist {1} € · {2} kWh Wärme", [fmt(r0.curve_cost_eur, 2), fmt(r0.curve_actual_eur, 2), fmt(r0.curve_heat_kwh, 1)]) : tr("Wärme streng nach Außentemperatur"))}
    ${kpi(tr("PV-Strom"), `${fmt(r0.pv_el_kwh, 1)} <small>kWh</small>`, tr("vom PV-Überschuss gedeckt, zum Einspeisetarif gerechnet"))}
    ${kpi(tr("Standby"), `${fmt(r0.standby_kwh, 2)} <small>kWh</small>`, r0.cost_standby_eur != null ? `${fmt(r0.cost_standby_eur, 2)} ${tr("€ · Wärmepumpe aus, weder Heizen noch Warmwasser")}` : tr("Wärmepumpe aus, weder Heizen noch Warmwasser"))}
    ${r0.heat_cooling_kwh != null ? kpi(tr("Kühlen"), `${fmt(r0.heat_cooling_kwh, 1)} <small>kWh</small>`, tr("entzogene Wärme · {0} kWh Strom, nicht beim Heizen gezählt", [fmt(r0.el_cooling_kwh, 1)])) : ""}
    ${kpi(tr("Messstunden"), cover(r0), tr("Stunden mit Wärme- und Strommessung im Zeitraum"))}
  </div><h4 class="mt">${tr("Warmwasser")}</h4><div class="kpis">
    ${kpi(`${tr("Wärme")} ${STAT_NOW[per]}`, `${fmt(r0.heat_dhw_kwh, 1)} <small>kWh</small>`, tr("in den Warmwasserspeicher"))}
    ${kpi(tr("Strom"), `${fmt(r0.el_dhw_kwh, 1)} <small>kWh</small>`, tr("während der Warmwasserladung"))}
    ${kpi(tr("{0} Warmwasser", [az]), azv(r0.az_dhw), tr("Wärme ÷ Strom beim Warmwasser"))}
    ${kpi(tr("Kosten Warmwasser"), eur(r0.cost_dhw_eur), ct(r0, "price_dhw_ct"))}
  </div>${V.fire ? `<h4 class="mt">${tr("Kamin")}</h4><div class="kpis">
    ${kpi(`${tr("Gespart")} ${STAT_NOW[per]}`, eur(r0.fire_eur), V.fire.water ? tr("Summe aus Heizen und Warmwasser") : tr("beim Heizen"))}
    ${kpi(tr("Heizen gespart"), eur(r0.fire_heat_eur), tr("{0} kWh Wärme · {1} kWh Strom · der Kamin gab {2} kWh in den Raum", [fmt(r0.fire_heat_kwh, 1), fmt(r0.fire_el_kwh, 1), fmt(r0.fire_given_kwh, 1)]))}
    ${V.fire.water ? kpi(tr("Warmwasser gespart"), eur(r0.fire_dhw_eur), tr("{0} kWh Wärme · {1} kWh Strom", [fmt(r0.fire_dhw_kwh, 1), fmt(r0.fire_dhw_el_kwh, 1)])) : ""}
  </div>` : ""}` : tr("<p class=\"sub\">Noch keine Stunden gerechnet – die Statistik füllt sich im Hintergrund aus dem Verlauf.</p>");
  const cols = [tr("Zeitraum"), tr("Außen °C"), tr("Heizen Wärme kWh"), tr("Heizen Strom kWh"), tr("{0} Heizen", [az]), tr("Heizen Kosten €"), tr("Heizen ct/kWh"),
    tr("nur Heizkurve kWh"), tr("nur Heizkurve €"), tr("gespart €"), tr("Regelung (C) kWh"), tr("ohne Speicher €"), tr("Ist (nachgerechnete Tage) €"), tr("gespart €"),
    tr("Zeitgewinn €"), tr("Ladeverlust €"), tr("möglich ohne Verluste €"), tr("Pläne erwarteten €"),
    tr("WW Wärme kWh"), tr("WW Strom kWh"), tr("{0} WW", [az]), tr("WW Kosten €"), tr("WW ct/kWh"), tr("Standby kWh"), tr("Kühlen kWh"), tr("Messstunden"), tr("Preise")];
  // 0.136.0: the fireplace's savings in a table of their own, the sum in euros only (owner, 2027-01-01)
  const water = (V.fire || {}).water;
  const fireTbl = V.fire ? recTable({ columns: [tr("Zeitraum")].concat(water ? [tr("Summe gespart €")] : [], [tr("Kamin in den Raum kWh"), tr("Heizen Wärme gespart kWh"), tr("Heizen Strom gespart kWh"), tr("Heizen gespart €")],
    water ? [tr("WW Wärme gespart kWh"), tr("WW Strom gespart kWh"), tr("WW gespart €")] : []),
    rows: rows.filter((r) => r.fire_given_kwh || r.fire_dhw_kwh).map((r) => [statLabel(r.key, per)].concat(water ? [r.fire_eur] : [],
      [r.fire_given_kwh, r.fire_heat_kwh, r.fire_el_kwh, r.fire_heat_eur], water ? [r.fire_dhw_kwh, r.fire_dhw_el_kwh, r.fire_dhw_eur] : [])) }) : "";
  const tbl = recTable({ columns: cols, rows: rows.map((r) => [statLabel(r.key, per), r.outdoor, r.heat_heating_kwh, r.el_heating_kwh, r.az_heating,
    r.cost_heating_eur, r.price_heating_ct, r.curve_heat_kwh, r.curve_cost_eur, r.savings_vs_curve_eur, r.c_heat_kwh, r.c_cost_eur, r.c_actual_eur, r.savings_vs_c_eur,
    r.save_timing_eur, r.save_qty_eur, r.save_bound_eur, r.save_planned_eur,
    r.heat_dhw_kwh, r.el_dhw_kwh, r.az_dhw, r.cost_dhw_eur, r.price_dhw_ct, r.standby_kwh, r.heat_cooling_kwh, cover(r), `${fmt(100 * r.price_share, 0)} %`]) });
  const lr = V.last_run || {};
  root.innerHTML = `<div class="card"><h3>${tr("Statistik")} ${chips}</h3>${kp}</div>
    ${chartCard("statenergy", tr("Wärme und Strom"), chartH(280), `${tr("Balken: Wärme und Strom, Heizen und Warmwasser getrennt (nicht addiert); Linien: {0} Heizen und {1} Warmwasser (Wärme ÷ Strom). Abtauungen zählen mit: die Wärme, die sie dem Estrich entziehen, wird abgezogen.", [az, az])}`)}
    ${chartCard("statcost", tr("Kosten"), chartH(260), tr("Zwei Paare: „Nur Heizkurve“ gegen „Ist (alle Stunden)“ und „Ohne Speicher“ gegen „Ist (nachgerechnete Tage)“ – Regler C gibt es nur für fertig nachgerechnete Tage, darum hat er sein eigenes Ist. Ist: gemessener Strom × Strompreis der Stunde, nur während der Verdichter läuft; Standby extra. Nur Heizkurve: Vorlauf streng nach Außentemperatur, ideal auf das Raumziel eingestellt; Kamin, Sonne und Raumtemperatur kennt sie nicht (Wärme = Hausverlust beim Raumziel minus Grundlast). Ohne Speicher: Regelung (C) auf das Raumziel, nach Tagesende nachgerechnet ab Mitternacht mit dem echten Wetter, Kamin, Sonne und allen Störungen des Tages; die Vorsteuerung sieht dabei die Außentemperatur-Vorhersage, die die Regelung damals hatte; der Speicherstand am Tagesende ist ausgeglichen. Strom für beide: das Strommodell des Plans (im Frost die gemessene Netto-Arbeitszahl je Leistung mit Abtauungen, sonst die COP-Linie), pro Tag auf den gemessenen Strom des Hauses abgeglichen. Alle drei mit dem Strompreis der Stunde; PV-Strom zur Einspeisevergütung."))}
    ${V.fire ? chartCard("statfire", tr("Ersparnis durch den Kamin"), chartH(220), tr("Strom, den die Wärmepumpe ohne den Kamin zusätzlich gebraucht hätte, mit den Preisen dieser Zeit. Die Wärme in den Raum ist aus der Kamintemperatur gerechnet, nicht gemessen. Abgezogen ist, was den Raum über den Sollwert aufheizt und was das Haus in den 24 Stunden danach nicht braucht.")) : ""}
    ${fireTbl ? `<div class="card mt"><h3>${tr("Kamin je {0}", [STAT_PERIODS.find((o) => o[0] === per)[1]])}</h3>${fireTbl}</div>` : ""}
    <div class="card mt"><h3>${tr("Je {0}", [STAT_PERIODS.find((o) => o[0] === per)[1]])}</h3>${tbl || tr("<p class=\"sub\">Keine Daten.</p>")}
      <p class="sub">${tr("Kosten erscheinen erst, wenn für mindestens")} ${fmt(100 * (V.price_cover_min || 0.9), 0)} ${tr("% der Stunden ein Strompreis bekannt ist: FloorTwin speichert die Tibber-Preise seit 0.75.0 und hat ältere aus dem Log übernommen (")}${fmt(V.priced_hours, 0)} ${tr("Stunden mit Preis). Wärme, Strom und")} ${az} ${tr("gibt es für den ganzen Verlauf (")}${fmt(V.hours, 0)} ${tr("Stunden")}${lr.to ? `${tr(", gerechnet bis")} ${hhmm(lr.to)}` : ""}).${V.running ? tr(" Wird gerade gerechnet …") : ""}</p>
      <div>${actionBtn("stats_relearn", tr("Statistik neu berechnen"), { confirm: tr("Die Statistik aus dem ganzen Verlauf neu rechnen?") })} <span class="act-msg sub"></span></div>${actionNote()}</div>`;
  wireActions(root);
  root.querySelectorAll(".chips.sel button").forEach((b) => b.addEventListener("click", async () => {
    S.statPeriod = b.dataset.v;
    try { await load(["stats"]); } catch (e) { return; }
    show();
  }));
  const cats = rows.slice().reverse().map((r) => statLabel(r.key, per)), rr = rows.slice().reverse();
  const catX = { type: "category", data: cats, axisLabel: { color: css("--mu"), hideOverlap: true }, axisTick: { show: false }, axisLine: { lineStyle: { color: css("--line") } } };
  const bar = (name, key, col, stack, o = {}) => Object.assign({ name, type: "bar", stack, data: rr.map((r) => r[key]), itemStyle: { color: col, opacity: 0.85 } }, o);
  if ($("#statenergy")) chart($("#statenergy")).setOption({ animation: false, legend: legendOpt(), tooltip: tip(), grid: { left: 48, right: 44, top: 40, bottom: 26 }, xAxis: catX,
    yAxis: [axisY({ name: "kWh", min: 0, nameTextStyle: { color: css("--mu") } }), axisY({ name: az, position: "right", splitLine: { show: false }, nameTextStyle: { color: css("--mu") }, axisLabel: { color: css("--mu"), formatter: (v) => fmt(v, 1) } })],
    series: [bar(tr("Wärme Heizen"), "heat_heating_kwh", css("--heat"), "wh"), bar(tr("Strom Heizen"), "el_heating_kwh", css("--exp"), "eh"),
      bar(tr("Wärme Warmwasser"), "heat_dhw_kwh", css("--dhw"), "ww"), bar(tr("Strom Warmwasser"), "el_dhw_kwh", css("--plan"), "ew"),
      { name: tr("{0} Heizen", [az]), type: "line", yAxisIndex: 1, data: rr.map((r) => r.az_heating), lineStyle: { color: css("--cheap"), width: 2 }, itemStyle: { color: css("--cheap") } },
      { name: tr("{0} Warmwasser", [az]), type: "line", yAxisIndex: 1, data: rr.map((r) => r.az_dhw), lineStyle: { color: css("--warn"), width: 2, type: "dashed" }, itemStyle: { color: css("--warn") } }] });
  if ($("#statfire")) chart($("#statfire")).setOption({ animation: false, legend: legendOpt(), tooltip: tip(), grid: { left: 48, right: 16, top: 40, bottom: 26 }, xAxis: catX,
    yAxis: axisY({ name: FT_CUR, min: 0, nameTextStyle: { color: css("--mu") } }),
    series: [bar(tr("Heizen gespart"), "fire_heat_eur", css("--heat"), "f")].concat(water ? [bar(tr("Warmwasser gespart"), "fire_dhw_eur", css("--dhw"), "f")] : []) });
  // 0.90.0: the cost chart starts at the first period with prices
  const first = rr.findIndex((r) => r.cost_heating_eur != null), rc = first < 0 ? [] : rr.slice(first);
  const catC = Object.assign({}, catX, { data: rc.map((r) => statLabel(r.key, per)) });
  const barC = (name, key, col, stack) => ({ name, type: "bar", stack, data: rc.map((r) => r[key]), itemStyle: { color: col, opacity: 0.85 } });
  // 0.92.0: two pairs – the curve against the actual cost of every priced hour, C against the actual cost of
  // the replayed days – and the saving of each pair in the tooltip
  const eurS = (v) => (v == null ? "–" : `${fmt(v, 2)} ${FT_CUR}`);
  const costTip = (ps) => {
    const r = rc[ps[0].dataIndex] || {};
    const lines = ps.map((p) => `${p.marker} ${esc(p.seriesName)}: <b>${eurS(p.value)}</b>`);
    if (r.savings_vs_curve_eur != null) lines.push(tr("Ersparnis gegenüber nur Heizkurve: {0}", [eurS(r.savings_vs_curve_eur)]));
    if (r.savings_vs_c_eur != null) lines.push(tr("Ersparnis gegenüber ohne Speicher ({0} Tage): {1}", [fmt(r.c_days, 0), eurS(r.savings_vs_c_eur)]));
    return `${esc(ps[0].axisValueLabel || "")}<br>${lines.join("<br>")}`;
  };
  if ($("#statcost")) chart($("#statcost")).setOption({ animation: false, legend: legendOpt(), tooltip: tip({ formatter: costTip }), grid: { left: 48, right: 16, top: 40, bottom: 26 }, xAxis: catC,
    yAxis: axisY({ name: FT_CUR, min: 0, nameTextStyle: { color: css("--mu") } }),
    series: [barC(tr("Nur Heizkurve"), "curve_cost_eur", css("--exp"), "k"), barC(tr("Ist (alle Stunden)"), "curve_actual_eur", css("--heat"), "c"),
      barC(tr("Ohne Speicher"), "c_cost_eur", css("--mu"), "s"), barC(tr("Ist (nachgerechnete Tage)"), "c_actual_eur", css("--cheap"), "a"),
      barC(tr("Ist Warmwasser"), "cost_dhw_eur", css("--dhw"), "w")] });
}

function renderDhw(root) {
  const V = S.dhw || {};
  if (!V.enabled) {
    root.innerHTML = tr("<div class=\"card\"><h3>Warmwasser</h3><p class=\"sub\">Die Warmwasserplanung ist aus (<code>dhw_plan_enabled</code>).</p></div>");
    return;
  }
  if (!V.available) {
    root.innerHTML = tr("<div class=\"card\"><h3>Warmwasser</h3><p class=\"sub\">Noch keine Daten – der erste Regelzyklus läuft in wenigen Minuten.</p></div>");
    return;
  }
  const d = V.dhw, ms = V.manual_state || {};
  const reason = (DHW_REASON_LONG[d.reason] || d.reason || "–").replace("{below}", fmt(V.extra_below_c, 0)).replace("{cross}", fmt(d.extra_from_h, 1));
  const src = { storage_plan: tr("Speicherplan"), cheapest: tr("günstigste Zeit für Regelung (C)") }[d.source];
  const win = V.window;
  const status = (DHW_STATUS[d.status] || d.status || "–") + (d.status === "planned" && V.planned_hm ? ` ${V.planned_hm} ${tr("Uhr")}` : "") + (d.status === "planned" && src ? ` (${src})` : "");
  const hasNeed = d.status !== "no_demand" && (d.heat_kwh || 0) >= 0.2;
  const needVal = hasNeed ? `${fmt(d.heat_kwh, 1)} <small>${tr("kWh Wärme")}</small>` : "–";
  const needSub = (hasNeed ? `${tr("etwa {0} min · {1} kWh Strom", [fmt(60 * (d.duration_h || 0), 0), fmt(d.el_kwh, 2)])}` : tr("kein Bedarf")) + (win ? ` ${tr("· geplant {0}–", [hhmm(win.start)])}${hhmm(win.end)}` : "");
  const pending = ms.pending || V.manual_requested;
  const manualBtn = pending
    ? actionBtn("dhw_manual_cancel", tr("Anforderung zurücknehmen"), { confirm: tr("Die angeforderte Ladung zurücknehmen?") })
    : actionBtn("dhw_manual", tr("Weitere Ladung heute planen"), { primary: true, disabled: !ms.can, confirm: tr("Heute noch eine Warmwasserladung zur günstigsten Zeit im Fenster planen?") });
  const manualSub = pending ? `${V.manual_text || tr("Weitere Ladung angefordert")}${V.planned_hm ? ` ${tr("– geplant für {0} Uhr", [V.planned_hm])}` : tr(" – FloorTwin plant, sobald der Speicher Wärme braucht")}.${V.mode === "active" ? "" : tr(" Im Schattenbetrieb wird kein Go gesendet.")}`
    : (ms.why ? `${tr("Nicht möglich: {0}.", [ms.why])}` : "") + (V.manual_text ? ` ${tr("Heute: {0}.", [V.manual_text])}` : "");
  const calSub = d.calibration_running ? tr("Kalibrierung läuft …") : V.calibration_requested ? tr("Kalibrierung angefordert.") : d.calibrated_at ? `${tr("Zuletzt kalibriert: {0}.", [dayTime(d.calibrated_at)])}` : tr("Noch nicht kalibriert.");
  const k = (label, val, sub) => `<div class="card"><div class="k">${label}</div><div class="v">${val}</div><div class="sub">${sub}</div></div>`;
  root.innerHTML = `
    <div class="grid g-cards">
      ${k(tr("Speicher oben"), `${fmt(d.top_temp)} <small>°C</small>`, `${tr("Ladefühler {0} °C", [fmt(d.load_temp)])}`)}
      ${k(tr("Status"), esc(status), esc(reason))}
      ${k(tr("Bedarf"), needVal, esc(needSub))}
      ${k(tr("Heute"), `${d.charges_today != null ? d.charges_today : "–"} <small>${tr("Ladung(en)")}</small>`, d.window_start ? `${tr("Fenster {0}–", [hhmm(d.window_start)])}${hhmm(d.window_end)}` : "")}
    </div>
    <div class="grid g-why mt">
      <div class="card"><h3>${tr("Weitere Ladung")}</h3>
        <p class="sub">${tr("Plant heute noch eine Ladung zur günstigsten Zeit im Warmwasserfenster – auch wenn die Pflichtladung schon lief. Go nur im Modus „aktiv“.")}</p>
        <div>${manualBtn} <span class="sub act-msg">${esc(manualSub)}</span></div>${actionNote()}
        ${(V.notes || []).length ? `<ul class="why mt">${V.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
      </div>
      ${isExpert() ? `<div class="card"><h3>${tr("Gelernt")}</h3>
        <div class="grid g-4">${kpi(d.from_data ? tr("Leistung (gelernt)") : tr("Leistung (Start)"), `${fmt(d.rate_kw, 1)} <small>kW</small>`)}${kpi("COP", fmt(d.cop, 2))}${kpi(tr("Volumen"), `${fmt(d.volume_l, 0)} <small>l</small>`)}${kpi(tr("Ladungen"), String(d.charges_learned != null ? d.charges_learned : "–"))}</div>
        <div id="dhw-cool" class="chart" style="height:${chartH(150)}px"></div>
        <p class="sub">${tr("Abkühlung je Tagesstunde (K/h).")}</p>
        <div>${actionBtn("dhw_calibrate", tr("Warmwasser kalibrieren"), { confirm: tr("Ladungen und Abkühlung aus den letzten Tagen neu lernen?") })} <span class="sub act-msg">${esc(calSub)}</span></div>
      </div>` : ""}
    </div>
    <div class="mt">${chartCard("dhw-tank", tr("Speicher – letzte 48 h"), chartH(300), `${tr("Blau hinterlegt: Ladungen; mit Rahmen: die geplante Ladung. Ausgang")} ${esc(V.go_entity || "–")}${tr(": Go bleibt mindestens {0} min an.", [V.go_minutes != null ? V.go_minutes : "–"])}`)}</div>`;
  wireActions(root);
  const hist = V.history || [];
  const areas = [];
  let a = null;
  hist.forEach((r, i) => {
    if (r.charging && a == null) a = r.t;
    if ((!r.charging || i === hist.length - 1) && a != null) { areas.push([{ xAxis: a }, { xAxis: r.t }]); a = null; }
  });
  if (win) areas.push([{ xAxis: win.start, name: tr("geplant"), itemStyle: { color: css("--dhw"), opacity: 0.12, borderColor: css("--dhw"), borderWidth: 1, borderType: "dashed" } }, { xAxis: win.end }]);
  const xMax = win ? new Date(win.end).getTime() + 1800e3 : undefined;
  S.hours = 48;
  chart($("#dhw-tank")).setOption({
    animation: false, legend: legendOpt(), tooltip: tip({ valueFormatter: (v) => fmt(v, 1) }), grid: { left: 44, right: 16, top: 34, bottom: 30 },
    xAxis: axisX({ max: xMax }), yAxis: axisY(),
    series: [
      ln(tr("oben"), hist.map((r) => [r.t, r.top]), css("--dhw"), { lineStyle: { color: css("--dhw"), width: 2 },
        markArea: { silent: true, itemStyle: { color: css("--dhw"), opacity: 0.16 }, label: { color: css("--dhw"), fontSize: 10, position: "insideTop" }, data: areas } }),
      ln(tr("Ladefühler"), hist.map((r) => [r.t, r.load]), css("--plan"), { lineStyle: { color: css("--plan"), width: 1.4 } }),
    ],
  });
  S.hours = storedHours();
  const cool = d.cooling_k_per_h || {};
  if ($("#dhw-cool") && ((cool.top || []).length || (cool.load || []).length)) {
    const hrs = Array.from({ length: 24 }, (_, i) => i);
    chart($("#dhw-cool")).setOption({
      animation: false, legend: legendOpt(), tooltip: tip({ valueFormatter: (v) => fmt(v, 2) }), grid: { left: 40, right: 10, top: 28, bottom: 22 },
      xAxis: { type: "category", data: hrs.map((h) => `${h}h`), axisLabel: { color: css("--mu"), interval: 5 }, axisLine: { lineStyle: { color: css("--line") } } },
      yAxis: axisY({ min: 0, axisLabel: { color: css("--mu"), formatter: (v) => fmt(v, 2) } }),
      series: [{ name: tr("oben"), type: "bar", data: cool.top || [], itemStyle: { color: css("--dhw") } },
        { name: tr("Ladefühler"), type: "bar", data: cool.load || [], itemStyle: { color: css("--plan") } }],
    });
  }
}

/* ------------------------------------------------------------------ Heizkreise */
// 0.95.2: the room tile shows the reference sensor's target; with an active room shift also the set target
function roomShift(n) {
  return n && n.target != null && n.target_set != null && Math.abs(n.target - n.target_set) >= 0.05 ? n.target - n.target_set : null;
}
function targetText(n, short) {
  const sh = roomShift(n);
  if (sh == null) return `${tr("Ziel")} ${fmt(n.target)}`;
  return short ? tr("Ziel {0} (Soll {1})", [fmt(n.target), fmt(n.target_set)])
    : tr("Ziel {0} (Soll {1} {2} K Räume)", [fmt(n.target), fmt(n.target_set), signed(sh, 1)]);
}
function targetHint(n) {
  const sh = roomShift(n);
  return sh == null ? "" : sh > 0 ? tr("Raumausgleich: der Referenzfühler ist wärmer als das gewichtete Raummittel, sein Ziel liegt deshalb über dem Soll.")
    : tr("Raumausgleich: der Referenzfühler ist kälter als das gewichtete Raummittel, sein Ziel liegt deshalb unter dem Soll.");
}
// 0.95.5: the comfort band follows the target of each moment (the room-control shift moves it over
// the day); one rectangle per stretch of the same target (to 0.01 K)
function bandAreas(hist, plan, target, below, above, now, xMin, xMax, cK) {
  // 0.125.0: ± cK where controller C heated or will heat, the plan's band elsewhere
  let last = null;
  const own = (c) => { if (c) last = c !== "storage"; return cK != null && !!last; };
  const pts = hist.filter((r) => r.target != null).map((r) => [new Date(r.t).getTime(), r.target, own(r.ctl)])
    .concat(plan.filter((p) => p.target != null).map((p) => [new Date(p.t).getTime(), p.target, cK != null && byC()]))
    .filter((p) => p[0] >= (xMin || -Infinity) && p[0] <= (xMax || Infinity)).sort((a, b) => a[0] - b[0]);
  if (!pts.length) return [[{ yAxis: target - below }, { yAxis: target + above }]];
  const out = [];
  let a = pts[0][0], tg = pts[0][1], c = pts[0][2];
  for (let i = 1; i <= pts.length; i++) {
    const p = pts[i];
    if (p && Math.abs(p[1] - tg) < 0.01 && p[2] === c) continue;
    const b = p ? p[0] : (xMax || pts[pts.length - 1][0] + 3600e3);
    out.push([{ xAxis: a, yAxis: tg - (c ? cK : below) }, { xAxis: b, yAxis: tg + (c ? cK : above) }]);
    if (p) { a = p[0]; tg = p[1]; c = p[2]; }
  }
  return out;
}
// 0.95.6: the PV band (target + cheap … target + PV) in the hours with PV surplus; it follows the
// target of each moment like the price band
function pvBandAreas(hist, plan, above, pvk, xMin, xMax) {
  const H1 = 3600e3, out = [];
  const add = (a, b, tg) => {
    const last = out[out.length - 1];
    if (last && Math.abs(last[0].xAxis2 - a) < 1 && Math.abs(last[0].tg - tg) < 0.01) { last[1].xAxis = b; last[0].xAxis2 = b; return; }
    out.push([{ xAxis: a, yAxis: tg + above, xAxis2: b, tg }, { xAxis: b, yAxis: tg + pvk }]);
  };
  const h = hist.filter((r) => r.target != null);
  h.forEach((r, i) => {
    const a = new Date(r.t).getTime(), b = i + 1 < h.length ? new Date(h[i + 1].t).getTime() : a + 600e3;
    if ((r.pv_sur || 0) > 0.05 && r.ctl !== "C" && a >= (xMin || -Infinity)) add(a, b, r.target);
  });
  if (!byC()) plan.forEach((p) => {                      // controller C does not pre-heat with PV
    const a = new Date(p.t).getTime();
    if (p.target != null && (p.pv || 0) > 0.05 && a <= (xMax || Infinity)) add(a, a + H1, p.target);
  });
  return out.map(([s, e]) => [{ xAxis: s.xAxis, yAxis: s.yAxis }, e]);
}
function signed(v, d = 2) { return v == null ? "–" : (v > 0 ? "+" : "") + fmt(v, d); }

function recHTML(R) {
  if (!R) return "";
  if (R.balanced) return `<div class="card mt"><h3>${tr("Abgeglichen")}</h3><p class="sub">${tr("Spreizung {0} K – keine Änderung nötig.", [fmt(R.spread_now, 2)])}</p></div>`;
  const rows = R.circuits.map((c) => `<tr><td>${esc(c.circuit)}</td><td>${esc(c.room)}</td><td>${fmt(c.now, 2)}</td><td><b>${c.delta ? fmt(c.new, 2) : tr("nicht verstellen")}</b></td><td>${c.delta ? signed(c.delta) : ""}</td>${R.pressure ? `<td>${fmt(c.expected, 2)}</td>` : ""}<td style="text-align:left">${esc(c.note)}</td></tr>`).join("");
  const pump = R.pump.advise ? `<p class="warnbox"><b>${tr("Pumpendrehzahl erhöhen")}</b> ${tr("(letzte Möglichkeit): {0}.", [esc(R.pump.reason)])}</p>`
    : R.pump.binding ? `<p class="sub">${tr("Pumpe:")} ${esc(R.pump.reason)}${R.pump.gain_measured ? "" : tr(" (Zuwachs geschätzt)")}.</p>` : "";
  return `<div class="card mt"><h3>${tr("Empfehlung")}</h3>
    <div class="grid g-4">${kpi(tr("Spreizung jetzt → danach"), `${fmt(R.spread_now, 2)} → ${fmt(R.spread_after, 2)} <small>K</small>`)}${kpi(tr("Vorlauf"), `${signed(R.supply_change)} <small>K</small>`)}${kpi(tr("Summe jetzt → danach"), `${fmt(R.total_now, 1)} → ${fmt(R.total_after, 1)} <small>l/min</small>`)}${kpi(tr("Ziel"), esc(R.goal || "–"))}</div>
    <p class="sub">${R.throttled} ${tr("Kreise weniger, {0} mehr; voller Schritt: Spreizung {1} K, Vorlauf {2} K.", [R.opened, fmt(R.spread_full, 2), signed(R.supply_change_full)])}</p>
    ${R.goal_key === "equal" && R.bottleneck && R.throttled * 2 > R.circuits.length ? `<p class="sub">${tr("{0} ist am kältesten und schon voll offen: genau angleichen geht nur, indem die übrigen Kreise gedrosselt werden; der Vorlauf steigt dafür um {1} K. „Ausgewogen“ oder „möglichst offen“ drosseln kaum und lassen etwas Spreizung.", [esc(R.bottleneck), signed(R.supply_change_full)])}</p>` : ""}
    <div class="scroll"><table class="t"><thead><tr><th>${tr("Kreis")}</th><th>${tr("Raum")}</th><th>${tr("jetzt l/min")}</th><th>${tr("einstellen")}</th><th>Δ</th>${R.pressure ? tr("<th>am Ende erwartet</th>") : ""}<th style="text-align:left">${tr("Hinweis")}</th></tr></thead><tbody>${rows}</tbody></table></div>
    ${R.order.length ? `<p class="sub">${tr("Reihenfolge: erst drosseln, dann öffnen, zum Schluss alle Durchflüsse ablesen –")} ${R.order.map(esc).join(" → ")}</p>` : ""}
    ${pump}
    <details class="mt"><summary class="sub">${tr("Erwartete Raumtemperaturen (nachts, Mittelwert gehalten)")}</summary><div class="scroll"><table class="t"><thead><tr><th>${tr("Raum")}</th><th>${tr("jetzt °C")}</th><th>${tr("erwartet °C")}</th></tr></thead><tbody>${R.rooms.map((r) => `<tr><td>${esc(r.room)}</td><td>${fmt(r.now, 2)}</td><td>${fmt(r.predicted, 2)}</td></tr>`).join("")}</tbody></table></div></details>
    <p class="sub">${tr("Die neue Ablesung nach dem Einstellen trägst du unten unter „Bearbeiten“ ein („Übernommen – neuer Stand“).")}</p></div>`;
}

// 0.128.0 (under trial): a test change that can be measured, and what every change of the valves really did
function balanceCompareHTML(P) {
  if (!P) return "";
  if (P.error) return `<div class="card mt"><h3>${tr("Vorher und nachher")}</h3><p class="sub">${tr("Der Vergleich ließ sich nicht berechnen, Einzelheiten stehen im Protokoll des Add-ons.")}</p></div>`;
  const T = P.test, ing = S.meta && S.meta.ingress;
  const table = (heads, rows) => `<div class="scroll"><table class="t"><thead><tr>${heads.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  let out = "";
  if (T) {
    const state = T.ready ? `<p><span class="pill ok">${tr("Bereit")}</span> ${tr("{0} Nächte mit dem jetzigen Regler ({1}) sind da. Du kannst verstellen.", [T.nights_ready, esc(T.mode_text)])}</p>`
      : `<p><span class="pill warn">${tr("Noch nicht verstellen")}</span> ${tr("Erst {0} von {1} Nächten mit dem jetzigen Regler ({2}). Der Vergleich braucht vorher und nachher denselben Regler.", [T.nights_ready, T.need, esc(T.mode_text)])}</p>`;
    out += `<div class="card mt"><h3>${tr("Vorschlag: Testverstellung")}</h3>
      <p class="sub">${tr("Wenige Ventile, dafür so weit, dass die Wirkung messbar ist. Jeder dieser Räume bewegt sich in die Richtung, die auch dem Abgleich hilft. Alle anderen Kreise bleiben als Vergleich unverändert. Stell das statt der Empfehlung oben ein, nicht zusätzlich. Es dient dem Messen und gleicht die Räume noch nicht vollständig an.")}</p>
      ${state}
      ${table([tr("Kreis"), tr("Raum"), tr("jetzt l/min"), tr("einstellen"), "Δ"], T.circuits.map((c) => [esc(c.circuit), esc(c.room), fmt(c.now, 2), `<b>${fmt(c.new, 2)}</b>`, signed(c.delta)]))}
      <p class="sub">${tr("Reihenfolge: erst drosseln, dann öffnen, zum Schluss alle Durchflüsse ablesen –")} ${T.circuits.map((c) => esc(c.circuit)).join(" → ")}</p>
      <details class="mt"><summary class="sub">${tr("Erwartete Wirkung je Raum")}</summary>${table([tr("Raum"), tr("Abw. Mittel K"), tr("erwartet"), tr("möglich")], T.rooms.map((r) => [r.tested ? `<b>${esc(r.room)}</b>` : esc(r.room), signed(r.now), signed(r.exp), `${signed(r.exp_lo)} ${tr("bis")} ${signed(r.exp_hi)}`]))}
      <p class="sub">${tr("Gegenüber dem Mittel der Räume. Wie stark sich die Räume untereinander ausgleichen, ist noch nicht gemessen, daher der Bereich. Vorlauf {0} K.", [signed(T.supply)])}</p></details>
      <p>${tr("Danach die Ventile mindestens {0} gültige Nächte so lassen und beim selben Regler bleiben.", [T.nights_after])}</p>
      ${ing ? `<button class="btn" id="baltest">${tr("Werte in die neue Ablesung eintragen")}</button> <span class="sub">${tr("Gespeichert wird erst, wenn du dort die abgelesenen Werte bestätigst.")}</span>` : ""}</div>`;
  }
  const one = (c) => {
    const sup = c.supply ? `<p class="sub">${tr("Vorlauf bei gleicher Wärme: erwartet {0} K, gemessen {1} ± {2} K.", [signed(c.supply_expected), signed(c.supply.k), fmt(c.supply.se, 2)])}</p>` : "";
    return `<p><b>${esc(c.text)}</b></p>${c.learned ? `<p>${esc(c.learned)}</p>` : ""}
      ${c.hints.map((h) => `<p class="warnbox">${esc(h)}</p>`).join("")}
      ${c.rooms.length ? table([tr("Raum"), tr("Abw. vorher K"), tr("erwartet"), tr("gemessen"), tr("Ergebnis")], c.rooms.map((r) => [esc(r.room), signed(r.before), signed(r.exp), `<b>${signed(r.k)}</b> ± ${fmt(r.se, 2)}`, esc(r.text)])) : ""}
      ${c.enough && c.circuits.length ? `<details class="mt"><summary class="sub">${tr("Verstellte Ventile: Passt der Rücklauf zur Ablesung?")}</summary>${table([tr("Kreis"), tr("Raum"), tr("vorher l/min"), tr("abgelesen"), tr("laut Rücklauf"), tr("Ergebnis")], c.circuits.map((x) => [esc(x.circuit), esc(x.room), fmt(x.before, 2), fmt(x.after, 2), fmt(x.implied, 2), esc(x.text)]))}<p class="sub">${tr("Aus Rücklauf, Vorlauf und Raum geschätzt, im Vergleich zu den unveränderten Kreisen.")}</p></details>` : ""}
      ${sup}<p class="sub">${tr("Nächte vorher: {0} ({1}, außen {2} °C), nachher: {3} ({4}, außen {5} °C). Gemessen ist die Änderung bei gleicher Außentemperatur, ± ist der Standardfehler.", [c.nights_before, esc(c.modes_before), fmt(c.outdoor_before, 1), c.nights_after, esc(c.modes_after), fmt(c.outdoor_after, 1)])}</p>`;
  };
  const head = (c) => `${tr("Stand {0} → {1}", [c.base, c.revision])}${c.since ? `, ${dayTime(c.since).slice(0, 6)}` : ""}${c.note ? ` (${esc(c.note)})` : ""}`;
  const st = P.states;
  out += `<div class="card mt"><h3>${tr("Vorher und nachher")}</h3>${st.length ? `<h4>${head(st[0])}</h4>${one(st[0])}${st.slice(1).map((c) => `<details class="mt"><summary>${head(c)}</summary>${one(c)}</details>`).join("")}`
    : `<p class="sub">${tr("Der Vergleich beginnt, sobald du nach dem Verstellen der Ventile eine neue Ablesung einträgst.")}</p>`}</div>`;
  return out;
}

function renderCircuits(root) {
  const C = S.circuits || {};
  if (!C.configured) {
    root.innerHTML = `${dirtyNote()}<div class="card"><h3>${tr("Heizkreise – Abgleich Raum für Raum")}</h3><p class="sub">${C.error ? tr("Die Abgleichsdaten sind nicht lesbar.") : tr("Noch nicht eingerichtet. Trage unten Räume, Heizkreise und Verteiler ein (oder lade eine CSV); FloorTwin wertet dann jede Nacht Rücklauf, Vorlauf und Raumtemperaturen aus und empfiehlt Durchflüsse. Angesteuert wird nichts – die Ventile stellst du selbst.")}</p></div>${C.edit ? balanceEditHTML(C) : ""}`;
    wireActions(root);
    wireBalanceEdit(root);
    return;
  }
  const sm = C.summary || {}, ph = C.phase || {};
  const trow = (cells) => `<tr>${cells.map((c) => `<td>${c}</td>`).join("")}</tr>`;
  const RS = C.room_source || {}, dayMeans = RS.used === "room_model";
  const roomRows = C.rooms.map((r) => trow([esc(r.name), esc(r.role), fmt(r.temp, 2), ...(dayMeans ? [fmt(r.temp_nights, 2)] : []), signed(r.bias), `<b>${signed(r.bias_rel)}</b>`, esc(r.trend || "–"), fmt(r.heat_w, 0), fmt(r.w_m2, 1), fmt(r.floor_w_m2k, 1)])).join("");
  const srcText = RS.note === "pending" ? tr("Tagesmittel gewählt – gilt ab der nächsten Auswertung.")
    : RS.note === "too_few_days" ? tr("Tagesmittel gewählt, aber noch zu wenige ganze Tage – bis dahin gelten die Nächte.")
    : dayMeans ? tr("Raumtemperaturen: Tagesmittel aus den Raummodellen (Kamin und Sonne herausgerechnet)") : tr("Raumtemperaturen: Nächte 02–06 Uhr");
  const srcLine = `<p class="mt"><span class="pill ${RS.note ? "warn" : "info"}">${srcText}</span> <a href="#/raeume">${tr("Umschalten unter Diagnose → Räume")}</a><br><span class="sub">${tr("Steuert nichts, ändert nur die Empfehlung für die Durchflüsse; unabhängig vom Regelmodus Aus/Shadow/Aktiv.")}</span></p>`;
  const dists = C.distributors.map((d) => `<div class="card mt"><h3>${tr("Verteiler")} ${esc(d.name)}</h3><div class="scroll"><table class="t"><thead><tr><th>${tr("Kreis")}</th><th>${tr("Raum")}</th><th>l/min</th><th>${tr("voll offen")}</th><th>${tr("Rücklauf °C")}</th><th>${tr("Wärme W")}</th><th>${tr("W/m Rohr")}</th></tr></thead><tbody>`
    + d.circuits.map((c) => trow([esc(c.name), esc(c.room), fmt(c.flow_lpm, 2), c.fully_open ? "✔" : "", fmt(c.return, 1), fmt(c.heat_w, 0), fmt(c.w_per_m, 2)])).join("") + "</tbody></table></div></div>").join("");
  const locked = C.nights.filter((n) => n.locked).length;
  const nightRows = C.nights.map((n) => trow([esc(n.night), n.revision != null ? n.revision : "–", esc(n.source), n.valid ? "✔" : "✘", `<span class="mu">${esc(n.reason)}</span>`, `${fmt(n.quiet_pct, 0)} %`, n.energy_pct != null ? `${fmt(n.energy_pct, 0)} %` : "–", fmt(n.outdoor, 1), n.locked ? `${tr("gesperrt")}${n.note ? " – " + esc(n.note) : ""}` : ""])).join("");
  const revRows = C.revisions.map((r) => trow([String(r.id), r.since ? dayTime(r.since) : "–", esc(r.note), fmt(r.sum_lpm, 1)])).join("");
  root.innerHTML = `${dirtyNote()}
    <div class="card"><h3>${tr("Heizkreise – Abgleich Raum für Raum")}</h3>
      <p><span class="pill info">${esc(ph.text || ph.phase || "–")}</span> <span class="sub">${tr("Stand")} ${C.revision != null ? C.revision : "–"}${C.since ? tr(" seit ") + dayTime(C.since).slice(0, 6) : ""}${C.last_run ? tr(" · letzte Auswertung ") + dayTime(C.last_run) : ""}</span></p>
      <div class="grid g-4">${kpi(dayMeans ? tr("Spreizung") : tr("Spreizung nachts"), sm.nights ? `${fmt(sm.spread, 2)} <small>K</small>` : "–")}${kpi(tr("Mittel zum Ziel"), sm.nights ? `${signed(sm.mean_bias)} <small>K</small>` : "–", tr("zu hoch/tief für alle: Sache des Reglers"))}${kpi(tr("Energiebilanz"), sm.energy_pct != null ? `${fmt(sm.energy_pct, 0)} <small>%</small>` : "–", tr("Kreise ÷ Wärmepumpe, ~100 % passt"))}${kpi(tr("Gültige Nächte"), sm.nights != null ? String(sm.nights) : "–")}</div>
      ${srcLine}
      <div class="mt">${actionBtn("balance_run", tr("Jetzt auswerten"), { confirm: tr("Die letzten Nächte jetzt neu auswerten?") })} <span class="sub act-msg">${C.run_requested ? tr("Auswertung angestoßen – das Ergebnis kommt mit dem nächsten Zyklus.") : ""}</span></div>${actionNote()}
    </div>
    ${recHTML(C.recommendation)}
    ${balanceCompareHTML(C.compare)}
    <div class="card mt"><h3>${tr("Räume")}</h3><div class="scroll"><table class="t"><thead><tr><th>${tr("Raum")}</th><th>${tr("Rolle")}</th><th>${dayMeans ? tr("Tagesmittel °C") : tr("Nacht °C")}</th>${dayMeans ? `<th>${tr("Nacht °C")}</th>` : ""}<th>${tr("Abw. Ziel K")}</th><th>${tr("Abw. Mittel K")}</th><th>${tr("Verlauf")}</th><th>${tr("Wärme W")}</th><th>W/m²</th><th>${tr("Boden W/m²K")}</th></tr></thead><tbody>${roomRows}</tbody></table></div>
      <p class="sub">${dayMeans ? tr("Tagesmittel = bereinigtes Mittel der ganzen Tage seit dem letzten Stand; die Nachtwerte stehen zum Vergleich daneben. Abgeglichen wird die Abweichung vom Mittel der geregelten Räume.") : tr("Nachtwert = Mittel der letzten Stunde des Nachtfensters. Abgeglichen wird die Abweichung vom Mittel der geregelten Räume.")}</p></div>
    ${C.trend.series.length ? `<div class="mt">${chartCard("bal-trend", tr("Abweichung vom Mittel der Räume je Nacht (K)"), chartH(320), tr("Gepunktete Linien: neue Ventilstände."))}</div>` : ""}
    ${dists}
    <div class="card mt"><details><summary><b>${tr("Nächte")}</b> <span class="sub">(${C.nights.length}${locked ? `${tr(", {0} gesperrt", [locked])}` : ""})</span></summary><div class="scroll mt"><table class="t"><thead><tr><th>${tr("Nacht")}</th><th>${tr("Stand")}</th><th>${tr("Quelle")}</th><th>${tr("gültig")}</th><th>${tr("Grund")}</th><th>${tr("ruhig")}</th><th>${tr("Energiebilanz")}</th><th>${tr("außen °C")}</th><th>${tr("Sperre")}</th></tr></thead><tbody>${nightRows}</tbody></table></div></details>
      <details class="mt"><summary><b>${tr("Stände")}</b> <span class="sub">${tr("(Ventileinstellungen)")}</span></summary><div class="scroll mt"><table class="t"><thead><tr><th>${tr("Stand")}</th><th>${tr("seit")}</th><th>${tr("Notiz")}</th><th>${tr("Summe l/min")}</th></tr></thead><tbody>${revRows}</tbody></table></div></details>
      <p class="sub">${esc(C.pressure_text)}</p></div>
    ${balanceEditHTML(C)}${transferHTML(C.transfer)}`;
  wireActions(root);
  wireBalanceEdit(root);
  wireTransfer(root);
  if (Object.values(S.jobs || {}).some((j) => j.running)) pollJobs();
  const el = $("#bal-trend");
  if (el) {
    const T = C.trend;
    const pal = ["--room", "--heat", "--plan", "--dhw", "--fire", "--exp"].map(css).concat(["#b07cf0", "#f06292", "#8bc34a", css("--tx2")]);
    chart(el).setOption({
      animation: false, legend: legendOpt(), tooltip: tip({ valueFormatter: (v) => signed(v, 2) }), grid: { left: 48, right: 16, top: 34, bottom: 30 },
      xAxis: { type: "category", data: T.dates.map((d) => dayMonth(d.slice(8, 10), d.slice(5, 7))), axisLabel: { color: css("--mu") }, axisLine: { lineStyle: { color: css("--line") } } },
      yAxis: axisY({ axisLabel: { color: css("--mu"), formatter: (v) => fmt(v, 2) } }),
      series: T.series.map((s, i) => ({ name: s.room, type: "line", data: s.values, connectNulls: true, symbolSize: 5, lineStyle: { color: pal[i % pal.length], width: 1.6 }, itemStyle: { color: pal[i % pal.length] },
        markLine: i === 0 ? { symbol: "none", silent: true, label: { show: false }, data: [{ yAxis: 0, lineStyle: { color: css("--mu"), type: "solid" } }]
          .concat(T.revisions.filter((r) => T.dates.indexOf(r) >= 0).map((r) => ({ xAxis: dayMonth(r.slice(8, 10), r.slice(5, 7)), lineStyle: { color: css("--mu"), type: "dotted" } }))) } : undefined })),
    });
  }
}

/* ------------------------------------------------------------------ Räume (0.84.0, Diagnose) */
const ROOMW_COLS = [{ k: "name", label: tr("Raum"), ro: true }, { k: "weight", label: tr("Gewicht (0–5)"), t: "num" },
  { k: "offset_k", label: tr("Offset K (±2)"), t: "num" }, { k: "room_target", label: tr("Ziel °C"), ro: true }];
COLLECT.rooms_weights = () => {
  const rows = readTable("roomw", ROOMW_COLS), w = {}, o = {};
  (S.rooms.rooms || []).forEach((r, i) => {
    const x = rows[i] || {};
    if (x.weight != null) w[r.name] = x.weight;
    if (x.offset_k != null) o[r.name] = x.offset_k;
  });
  return { weights: w, offsets: o };
};
/* 0.89.0: sensor health – outages of every input, the notification sensor */
function renderSensors(root) {
  const H = S.sensors || { rows: [], events: [] };
  const kind = { failed: tr("ausgefallen"), recovered: tr("wieder da"), short: tr("kurz ausgefallen"), ha_unreachable: tr("Home Assistant nicht erreichbar") };
  const failed = H.rows.filter((r) => r.failed_since);
  const rows = H.rows.map((r) => `<tr${r.failed_since ? ' class="on"' : ""}><td class="wrap">${esc(r.role)}<br><span class="sub"><code>${esc(r.entity)}</code></span></td>
    <td class="txt">${r.failed_since ? `<span class="pill warn">${r.still ? tr("steht still seit {0}", [dayTime(r.failed_since)]) : tr("ausgefallen seit {0}", [dayTime(r.failed_since)])}</span>` : r.pending_since ? `<span class="pill info">${tr("gestört seit {0}", [dayTime(r.pending_since)])}</span>` : esc(r.state == null ? "–" : `${r.state}${r.unit ? " " + r.unit : ""}`)}</td>
    <td>${r.outages_7d == null ? "–" : String(r.outages_7d)}</td><td>${r.minutes_7d == null ? "–" : fmt(r.minutes_7d, 0)}</td>
    <td class="txt">${r.last_outage ? dayTime(r.last_outage) : "–"}</td></tr>`).join("");
  const evs = (H.events || []).map((e) => `<tr><td class="txt">${dayTime(e.at)}</td><td class="txt">${esc(e.kind === "failed" && e.state === "still" ? tr("steht still") : kind[e.kind] || e.kind)}</td>
    <td class="wrap">${esc(e.role || "")}${e.entity ? `<br><span class="sub"><code>${esc(e.entity)}</code></span>` : ""}</td><td>${e.minutes != null ? fmt(e.minutes, 0) : "–"}</td></tr>`).join("");
  root.innerHTML = `<div class="card"><h3>${tr("Eingangssensoren")}</h3>
    <p class="sub">${tr("Jeder Fühler, den FloorTwin liest – auch die der Heizkreise. Ausgefallen = in Home Assistant nicht verfügbar, unbekannt, nicht vorhanden, mit einem unmöglichen Messwert (z. B. −127 °C) oder als Warmwasser- oder Abtau-Status seit Stunden auf „an“. Besteht ein Ausfall beim nächsten Zyklus (nach mindestens {0} min) noch, wird er als ausgefallen gemeldet und später mit Dauer als wieder da; ist er bis dahin vorbei, kommt eine Meldung „kurz ausgefallen“. Ausfälle in {1} Tagen aus dem Verlauf von Home Assistant (zählt auch kurze).", [fmt(H.confirm_min, 0), H.history_days])}${(H.rows || []).some((r) => r.still) ? ` ${tr("Steht still = ein Raumfühler, der seit Stunden keinen neuen Wert hatte (Seite Entwicklung).")}` : ""}</p>
    <p>${failed.length ? `<span class="pill warn">${tr("{0} ausgefallen", [failed.length])}</span>` : `<span class="pill ok">${tr("alle verfügbar")}</span>`} <span class="sub">${H.checked_at ? tr("geprüft {0}", [dayTime(H.checked_at)]) : tr("noch nicht geprüft")}${H.history_at ? " · " + tr("Verlauf ausgewertet {0}", [dayTime(H.history_at)]) : ""}</span></p>
    <div class="scroll"><table class="t"><thead><tr><th>${tr("Fühler")}</th><th>${tr("jetzt")}</th><th>${tr("Ausfälle {0} T", [H.history_days])}</th><th>${tr("Minuten")}</th><th>${tr("letzter Ausfall")}</th></tr></thead><tbody>${rows}</tbody></table></div></div>
    <div class="card mt"><h3>${tr("Meldungen")}</h3>
    <p class="sub">${tr("Jede Meldung steht im Sensor {0} (Zustand = Anzahl ausgefallener Fühler, Attribut message = fertiger Text, event_id zählt hoch). Eine Automation mit Auslöser auf event_id schickt message aufs Handy.", [`<code>${esc(H.entity)}</code>`])} ${H.notify_service ? tr("Direkt-Push an {0} ist eingeschaltet.", [`<code>${esc(H.notify_service)}</code>`]) : tr("Direkt-Push: Option notify_service (z. B. notify.mobile_app_handy) in den Experteneinstellungen.")}</p>
    ${evs ? `<div class="scroll"><table class="t"><thead><tr><th>${tr("Zeit")}</th><th>${tr("Ereignis")}</th><th>${tr("Fühler")}</th><th>${tr("Minuten")}</th></tr></thead><tbody>${evs}</tbody></table></div>` : `<p class="sub">${tr("Noch keine Meldungen.")}</p>`}</div>`;
}

/* 0.98.0: features under trial – every new one starts here, switched off (app/floortwin/development.py) */
/* 0.137.0: backups – on "Entwicklung", and on "Einstellungen" while nothing is set up yet (new installation) */
function backupHTML() {
  const B = S.backup || {};
  if (!B.list) return `<div class="card mt"><h3>${tr("Sicherung")}</h3>${actionNote()}</div>`;
  const R = B.restored;
  const note = B.pending ? `<p class="msgbox info">${tr("Eine Sicherung wird gleich zurückgespielt. FloorTwin startet dafür neu.")}</p>`
    : R ? `<p class="msgbox ${R.ok ? "info" : "warning"}">${esc(R.text)}${R.missing && R.missing.length ? `<br>${tr("Diese Fühler kennt Home Assistant nicht: {0}", [esc(R.missing.join(", "))])}` : R.ok && R.missing ? `<br>${tr("Alle eingetragenen Fühler sind in Home Assistant vorhanden.")}` : ""}</p>` : "";
  const some = B.list.some((e) => e.ok) && !B.pending && S.meta && S.meta.ingress;
  const parts = some ? `<p class="mt"><label>${tr("Was zurückspielen?")} <select id="backup-part">${B.parts.map(([k, n]) => `<option value="${esc(k)}">${esc(n)}</option>`).join("")}</select></label></p>` : "";
  const rows = B.list.map((e) => `<div class="bkrow"><div><b>${esc(e.when)}</b> ${esc(e.kind)}<br><span class="sub">${[e.version, e.mb == null ? "" : `${e.mb} MB`, e.log ? tr("mit Protokoll") : ""].filter(Boolean).map(esc).join(" · ")}${e.ok ? "" : `<span class="err">${tr("beschädigt")}</span>`}</span></div>
      <div>${e.ok && some ? actionBtn("backup_restore", tr("Zurückspielen"), { body: { name: e.name }, reload: true, confirm: tr("Die Sicherung vom {0} zurückspielen? Der jetzige Stand wird vorher gesichert, danach startet FloorTwin neu.", [e.when]) }) : ""} ${e.ok ? `<a class="btn act" href="./api/backup/file?name=${encodeURIComponent(e.name)}" download>${tr("Herunterladen")}</a>` : ""} ${actionBtn("backup_delete", tr("Löschen"), { body: { name: e.name }, reload: true, confirm: `${e.name} ${tr("löschen?")}` })} <span class="act-msg sub"></span></div></div>`).join("");
  return `<div class="card mt" id="backup"><h3>${tr("Sicherung")}</h3>
    <p class="sub">${tr("Eine Sicherung enthält die Einstellungen, das Hausmodell, alles Gelernte, die Heizkreise und die Statistik. Das MQTT-Passwort ist nicht dabei. Nach einer Neuinstallation spielst du sie hier zurück: aus der Liste oder aus einer hochgeladenen Datei.")}</p>
    ${note}${B.error ? `<p class="msgbox warning">${esc(B.error)}</p>` : ""}
    <div>${actionBtn("backup_now", tr("Jetzt sichern"), { primary: true, reload: true })} <span class="act-msg sub"></span></div>
    <p class="mt"><label>${tr("Sicherung hochladen (ZIP)")} <input type="file" id="backupfile" accept=".zip"></label> <button class="btn" id="backupup">${tr("Hochladen")}</button> <span class="sub" id="backupmsg"></span></p>
    ${rows ? parts + rows : `<p>${tr("Noch keine Sicherung vorhanden.")}</p>`}
    <p class="sub">${B.own_folder ? tr("Die Sicherungen liegen im Datenordner des Add-ons ({0}). Lade sie herunter, bevor du FloorTwin deinstallierst.", [`<code>${esc(B.folder)}</code>`]) : tr("Die Sicherungen liegen in {0} und bleiben beim Deinstallieren des Add-ons erhalten. Gegen ein defektes Gerät hilft nur eine Kopie an einem anderen Ort: herunterladen, oder den Ordner „share“ im Backup von Home Assistant mitsichern.", [`<code>${esc(B.folder)}</code>`])}</p></div>`;
}
COLLECT.backup_restore = (b) => ({ ...JSON.parse(b.dataset.body), part: $("#backup-part").value });
function wireBackup() {
  const up = $("#backupup");
  if (up) up.addEventListener("click", () => { const f = $("#backupfile").files; if (f.length) uploadFiles("backup", Array.from(f), $("#backupmsg")); });
}
function renderDevelopment(root) {
  const all = (S.development || {}).features || [];
  const tabs = [["", tr("Heizen und Allgemeines")], ["cooling", tr("Kühlung")]].filter(([g]) => all.some((f) => (f.group || "") === g));
  if (!tabs.some(([g]) => g === S.devTab)) S.devTab = tabs.length ? tabs[0][0] : "";        // 0.139.0: a tab of its own for cooling
  const F = all.filter((f) => (f.group || "") === S.devTab);
  const table = (T) => T.rows.length ? `<div class="scroll"><table class="t"><thead><tr>${T.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${T.rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>` : "";
  const cards = F.map((f) => `<div class="card mt"><h3>${esc(f.name)} <span class="pill ${f.on ? "ok" : ""}">${f.on ? tr("an") : tr("aus")}</span></h3>
    <p>${esc(f.text)}</p>
    <p class="sub"><b>${tr("Bisher gemessen:")}</b> ${f.measured ? esc(f.measured) : tr("noch nichts")}</p>
    ${f.results ? `<p class="sub"><b>${tr("Bei dir:")}</b> ${esc(f.results.text)}</p>${table(f.results)}${(f.results.more || []).map((m) => `<h4>${esc(m.title)}</h4><p class="sub">${esc(m.text)}</p>${table(m)}`).join("")}` : !f.live ? "" : `<p class="sub"><b>${tr("Bei dir:")}</b> ${tr("noch keine Ergebnisse, die ersten kommen nach dem nächsten nächtlichen Lauf")}</p>`}
    ${(f.values || []).map((v) => `<div class="form"><p><b>${esc(v.name)}</b><br><span class="sub">${esc(v.help)} <code>${esc(v.option)}</code></span></p>
      ${S.meta && S.meta.ingress ? `<input type="text" class="in n" inputmode="decimal" size="6" data-devval="${esc(v.option)}" aria-label="${esc(v.name)}" value="${esc(decMark(v.value))}"> ${esc(v.unit)} ${actionBtn("dev_value", tr("Speichern"), { reload: true })} <span class="act-msg sub"></span>` : `${esc(decMark(v.value))} ${esc(v.unit)}`}</div>`).join("")}
    ${(f.switches || []).map((v) => `<div class="form"><p><b>${esc(v.name)}</b> <span class="pill ${v.on ? "ok" : ""}">${v.on ? tr("an") : tr("aus")}</span><br><span class="sub">${esc(v.help)} <code>${esc(v.option)}</code></span></p>
      ${S.meta && S.meta.ingress ? `${actionBtn("dev_value", v.on ? tr("Ausschalten") : tr("Einschalten"), { body: { option: v.option, value: !v.on }, reload: true })} <span class="act-msg sub"></span>` : ""}</div>`).join("")}
    <p class="sub">${tr("Seit Version {0} · kommt nach der Freigabe nach: {1}", [esc(f.since), esc(f.place)])} · <code>${esc(f.option)}</code></p>
    ${S.meta && S.meta.ingress ? `<div>${actionBtn("dev_switch", f.on ? tr("Ausschalten") : tr("Einschalten"), { body: { option: f.option, on: !f.on }, primary: !f.on, reload: true })} <span class="act-msg sub"></span></div>` : ""}</div>`).join("");
  root.innerHTML = `${dirtyNote()}<div class="card"><h3>${tr("Entwicklung")}</h3>
    <p class="sub">${tr("Neue Funktionen erscheinen zuerst hier und sind ausgeschaltet. Ausgeschaltet rechnet FloorTwin genau wie ohne sie. Nach der Freigabe ziehen sie an ihren festen Platz um; deine Einstellung bleibt dabei erhalten.")}</p>
    ${all.length ? actionNote() : `<p>${tr("Zurzeit ist nichts in Erprobung.")}</p>`}
    ${tabs.length > 1 ? `<div class="seg mt" role="group" aria-label="${esc(tr("Bereich"))}">${tabs.map(([g, l]) => `<button type="button" data-devtab="${g}" class="${g === S.devTab ? "on" : ""}" aria-pressed="${g === S.devTab}">${l}</button>`).join("")}</div>` : ""}</div>${S.devTab === "" ? backupHTML() : ""}${cards}`;
  root.querySelectorAll("[data-devtab]").forEach((b) => b.addEventListener("click", () => { S.devTab = b.dataset.devtab; renderDevelopment(root); }));
  wireBackup();
  wireActions(root);
  wireForms(root);
  wireDiscard();
}

COLLECT.dev_value = (b) => {
  const el = b.parentElement.querySelector("[data-devval]");
  if (!el) return JSON.parse(b.dataset.body);                    // a yes/no option
  return { option: el.dataset.devval, value: numIn(el.value) };
};

function renderRooms(root) {
  const R = S.rooms || {};
  const L = R.live || {};
  const modeText = { off: tr("aus – wie bisher, nur der Referenzfühler"), shadow: tr("shadow – rechnet mit, regelt nicht"), active: tr("active – regelt auf das gewichtete Mittel") };
  const modeLabel = { off: tr("Aus"), shadow: tr("Nur anzeigen (shadow)"), active: tr("Regelung aktiv") };
  const modeBtns = (R.modes || []).map((m) => actionBtn("rooms_mode", modeLabel[m] || m, { body: { mode: m }, primary: m === R.mode, disabled: m === R.mode, reload: true,
    confirm: m === "active" ? tr("Die Regelung auf das gewichtete Raummittel einschalten? Das Ziel des Referenzfühlers wird dann um höchstens ±{0} K verschoben.", [fmt(R.max_shift_k, 1)]) : "" })).join(" ");
  const head = `<div class="card"><h3>${tr("Räume – gewichtetes Raummittel")}</h3>
    <p class="sub">${tr("Jeder Raum mit Fühler aus dem Heizkreis-Setup bekommt ein eigenes Modell seiner Abweichung vom Referenzfühler (Kamin, PV, Heizung, Außentemperatur). Geregelt wird – im Modus active – so, dass das gewichtete Mittel der Räume das Ziel hält: das Ziel des Referenzfühlers wird dafür verschoben.")}</p>
    <p><span class="pill info">${esc(modeText[R.mode] || R.mode || "–")}</span> <span class="sub">${tr("größte Verschiebung ±{0} K", [fmt(R.max_shift_k, 1)])}</span></p>
    <div>${modeBtns} <span class="act-msg sub"></span></div>${actionNote()}
    ${R.mode === "off" ? `<p class="sub">${tr("Im Modus aus werden keine Raummodelle gelernt. Mit shadow lernt FloorTwin sie in der nächsten Nacht und zeigt hier das gewichtete Mittel, ohne zu regeln.")}</p>` : ""}
    ${L.status === "ok" ? `<p class="sub mt">${tr("Die Regelung nutzt die geglätteten Werte; Duschen und Lüften bewegen sie kaum.")}</p><div class="grid g-4 mt">${kpi(tr("Gewichtetes Raummittel"), `${fmt(L.weighted_mean_smooth ?? L.weighted_mean, 2)} <small>°C</small>`, `${tr("Mittlere Abweichung vom Raumziel")} ${signed(L.weighted_error_smooth_k ?? L.weighted_error_k, 2)} K${L.weighted_mean_smooth != null ? ` · ${tr("gemessen {0} °C ({1} K)", [fmt(L.weighted_mean, 2), signed(L.weighted_error_k, 2)])}` : ""}`)}${kpi(tr("Referenzfühler"), `${R.reference_still ? "–" : fmt(L.reference, 2)} <small>°C</small>`, R.reference_still ? `<span class="pill warn">${tr("steht still")}</span>` : L.reference != null && L.target_ref != null ? tr("{0} K zum Ziel für den Referenzfühler", [signed(L.reference - L.target_ref, 2)]) : "")}${kpi(tr("Ziel"), `${fmt(L.target, 2)} <small>°C</small>`)}${kpi(tr("Ziel für den Referenzfühler"), `${fmt(L.target_ref, 2)} <small>°C</small>`, `${signed(L.shift_k, 2)} K · ${tr("in 3 h")} ${signed(L.shift_3h_k, 2)} K${L.limited ? " · " + tr("begrenzt") : ""}${R.mode === "shadow" ? " · " + tr("nur angezeigt") : ""}<br>${tr("Übersetzt das Raumziel auf den Referenzfühler; geheizt wird nach dem Abstand des Referenzfühlers zu diesem Ziel.")}`)}</div>` : ""}
  </div>`;
  if (!R.configured) {
    root.innerHTML = `${head}<div class="card mt"><p class="sub">${tr("Keine Räume mit Fühler im Heizkreis-Setup (Diagnose → Heizkreise).")}</p></div>`;
    wireActions(root);
    return;
  }
  const trow = (cells) => `<tr>${cells.map((c) => `<td>${c}</td>`).join("")}</tr>`;
  const live = (R.rooms || []).map((r) => trow([esc(r.name), fmt(r.weight, 1), r.still ? `<span class="pill warn">${tr("steht still")}</span>` : fmt(r.temp, 2), fmt(r.temp_smooth, 2), fmt(r.room_target, 2), signed(r.error_smooth_k ?? r.error_k, 2), signed(r.d, 2), signed(r.d_1h, 2), signed(r.d_3h, 2), r.model && r.model.accepted ? tr("Modell") : tr("konstant")])).join("");
  const mrows = (R.rooms || []).map((r) => {
    const m = r.model || {};
    const st = !r.model ? tr("noch nicht gelernt") : m.status === "ok" ? (m.accepted ? "✔" : tr("✘ nicht besser als konstant")) : esc(m.status === "too_little_data" ? tr("zu wenig Daten") : m.status === "no_history" ? tr("kein Verlauf") : m.status || "–");
    return trow([esc(r.name), fmt(m.tau_h, 1), signed(m.fire_k_per_h, 2), m.pv_split ? `${signed(m.pv_am_k_per_h_kw, 3)} / ${signed(m.pv_k_per_h_kw, 3)}` : signed(m.pv_k_per_h_kw, 3), signed(m.heat_k_per_h_kw, 3), signed(m.out_k_per_h_k, 3), fmt(m.mae3h_model, 2), fmt(m.mae3h_const, 2), m.val_starts != null ? String(m.val_starts) : "–", st]);
  }).join("");
  const B = R.balance || { rooms: [] };
  const srcLabel = { nights: tr("Nächte (wie bisher)"), room_model: tr("Tagesmittel aus den Raummodellen") };
  const roomSrc = { corrected: tr("bereinigt"), day: tr("Tagesmittel") };
  const balBtns = (B.sources || []).map((v) => actionBtn("rooms_balance_source", srcLabel[v] || v, { body: { source: v }, primary: v === B.source, disabled: v === B.source, reload: true })).join(" ");
  const brows = (B.rooms || []).map((r) => trow([esc(r.name), String(r.days), fmt(r.night, 2), fmt(r.day, 2), fmt(r.corr, 2), fmt(r.noise_night, 3), fmt(r.noise_day, 3), fmt(r.noise_corr, 3), esc(roomSrc[r.source] || r.source || "–"), fmt(r.used, 2)])).join("");
  const balWhy = { pending: tr("Wird beim nächsten Fit berechnet – nachts oder sofort mit „Fit jetzt“ unter Diagnose → Modell & Fit."),
    mode_off: tr("Im Modus aus werden keine Raummodelle gelernt – dann gibt es auch keine Tagesmittel für den Abgleich."),
    no_days: tr("Noch keine ganzen Tage seit der letzten Änderung der Durchflüsse.") };
  const balCard = `<div class="card mt"><h3>${tr("Raumtemperaturen für den hydraulischen Abgleich")}</h3>
      <p class="sub">${tr("Der Abgleich nimmt bisher die ruhigen Nachtstunden ohne Kamin. Die Raummodelle können stattdessen das Tagesmittel liefern, bei dem die Wirkung von Kamin und Sonne herausgerechnet ist – das schwankt von Tag zu Tag weniger, und Kaminabende zählen mit. Je Raum wird die ruhigere Variante genommen (bereinigt oder Tagesmittel). Mittelwerte über die ganzen Tage seit der letzten Änderung der Durchflüsse.")}</p>
      <p><span class="pill info">${esc(srcLabel[B.source] || B.source)}</span></p>
      <div>${balBtns} <span class="act-msg sub"></span></div>
      ${B.status && B.status !== "ok" ? `<p class="sub mt">${balWhy[B.status] || ""}</p>` : `<div class="scroll mt"><table class="t"><thead><tr><th>${tr("Raum")}</th><th>${tr("Tage")}</th><th>${tr("Nacht °C")}</th><th>${tr("Tag °C")}</th><th>${tr("bereinigt °C")}</th><th>${tr("Streuung Nacht K")}</th><th>${tr("Streuung Tag K")}</th><th>${tr("Streuung bereinigt K")}</th><th>${tr("Quelle")}</th><th>${tr("für den Abgleich °C")}</th></tr></thead><tbody>${brows}</tbody></table></div>`}
      <p class="sub">${tr("Streuung = Schwankung des Tageswerts von Tag zu Tag. Der Abgleich braucht für jeden geregelten Raum mindestens 3 ganze Tage seit der Änderung, sonst bleiben die Nächte.")}</p></div>`;
  const H = R.history || { ts: [] };
  root.innerHTML = `${dirtyNote()}${head}
    ${H.ts.length ? `<div class="mt">${chartCard("rooms-hist", tr("Gewichtetes Raummittel und Referenzfühler (°C)"), chartH(300))}</div>` : ""}
    <div class="card mt"><h3>${tr("Räume jetzt und in 1 / 3 h")}</h3><div class="scroll"><table class="t"><thead><tr><th>${tr("Raum")}</th><th>${tr("Gewicht")}</th><th>${tr("gemessen °C")}</th><th>${tr("geglättet °C")}</th><th>${tr("Ziel °C")}</th><th>${tr("Abw. eigenes Ziel K")}</th><th>${tr("Abw. Referenz K")}</th><th>${tr("in 1 h")}</th><th>${tr("in 3 h")}</th><th>${tr("Prognose")}</th></tr></thead><tbody>${live}</tbody></table></div>
      <p class="sub">${tr("Abweichung = Raum − Referenzfühler, gefiltert (Duschen und Lüften bewegen sie kaum). Ein Raum ohne angenommenes Modell bleibt in der Prognose bei seiner jetzigen Abweichung.")}</p></div>
    <div class="card mt"><h3>${tr("Raummodelle")}</h3><p class="sub">${R.fitted_at ? tr("gelernt {0}", [dayTime(R.fitted_at)]) : tr("noch nicht gelernt – das passiert nachts mit dem Fit")}</p>
      <div class="scroll"><table class="t"><thead><tr><th>${tr("Raum")}</th><th>τ h</th><th>${tr("Kamin K/h")}</th><th>${tr("PV K/h je kW")}</th><th>${tr("Heizung K/h je kW")}</th><th>${tr("Außen K/h je K")}</th><th>${tr("Fehler 3 h Modell")}</th><th>${tr("Fehler 3 h konstant")}</th><th>${tr("Starts")}</th><th>${tr("angenommen")}</th></tr></thead><tbody>${mrows}</tbody></table></div>
      <p class="sub">${tr("Wirkung auf die Abweichung vom Referenzfühler. Angenommen wird ein Modell, wenn es über 3 h in den letzten 7 Tagen mindestens 2 % besser vorhersagt als „bleibt wie jetzt“. PV mit zwei Werten: vormittags / nachmittags (nur wo ein Raum die Sonne zu den Tageszeiten deutlich verschieden spürt). Neuere Tage zählen mehr (Halbwertszeit 14 Tage).")}</p></div>
    ${balCard}
    <div class="card mt form"><h3>${tr("Gewichte und Ziel-Offsets")}</h3><p class="sub">${tr("0 = zählt nicht. Ein hohes Gewicht für die Bäder hält sie bei Kamin und Sonne warm – das Wohnzimmer wird dann wärmer. Vorgabe: 1 für geregelte und passive Räume, 0 für die übrigen.")}</p>
      <p class="sub">${tr("Offset: Ein Raum gilt bei globalem Ziel + Offset als im Ziel (z. B. Bad +1,0 K, Schlafzimmer −1,5 K). Startwert ist der Ziel-Offset aus dem Heizkreis-Setup; der Abgleich bleibt davon unberührt. Die Regelung verschiebt den Referenzfühler höchstens um ±{0} K – Offsets mit verschiedenem Vorzeichen verschieben vor allem die Gewichtung zwischen den Räumen, nicht das ganze Haus.", [fmt(R.max_shift_k, 1)])}</p>
      ${editTable("roomw", ROOMW_COLS, R.rooms || [])}
      <div class="mt">${actionBtn("rooms_weights", tr("Speichern"), { primary: true, reload: true })} <span class="act-msg sub"></span></div></div>`;
  wireActions(root);
  wireForms(root);
  wireDiscard();
  const el = $("#rooms-hist");
  if (el) {
    const x = H.ts.map((t) => new Date(t).getTime());
    const pair = (a) => x.map((t, i) => [t, a[i]]);
    chart(el).setOption({
      animation: false, legend: legendOpt(), tooltip: tip({ valueFormatter: (v) => fmt(v, 2) }), grid: { left: 48, right: 16, top: 34, bottom: 30 },
      xAxis: { type: "time", axisLabel: { color: css("--mu"), formatter: (v) => timeLabel(v) }, axisLine: { lineStyle: { color: css("--line") } } },
      yAxis: axisY({ scale: true, axisLabel: { color: css("--mu"), formatter: (v) => fmt(v, 2) } }),
      series: [...((H.weighted_mean_smooth || []).some((v) => v != null) ? [ln(tr("Gewichtetes Mittel geglättet"), pair(H.weighted_mean_smooth), css("--room"), { lineStyle: { color: css("--room"), width: 2.2 } }),
        ln(tr("Gewichtetes Mittel gemessen"), pair(H.weighted_mean), css("--room"), { lineStyle: { color: css("--room"), width: 1, opacity: 0.45 } })]
        : [ln(tr("Gewichtetes Mittel"), pair(H.weighted_mean), css("--room"), { lineStyle: { color: css("--room"), width: 2.2 } })]),
        ln(tr("Referenzfühler"), pair(H.reference), css("--tx2")),
        ln(tr("Ziel"), pair(H.target), css("--mu"), { lineStyle: { color: css("--mu"), width: 1.2, type: "dashed" } }),
        ln(tr("Ziel für den Referenzfühler"), pair(H.target_ref), css("--plan"), { lineStyle: { color: css("--plan"), width: 1.6, type: "dotted" } })],
    });
  }
}

/* 0.70.0: import (CSV history of the circuit sensors) and export of the balancing data */
const BALIMP_COLS = (T) => [{ k: "use", label: tr("verwenden"), t: "bool" }, { k: "id", label: tr("Serie"), ro: true },
  { k: "entity", label: tr("Fühler"), t: "sel", opts: [["", tr("– nicht verwenden –")]].concat(T.targets.map((x) => [x[0], `${x[1]} – ${x[0]}`])) },
  { k: "unit", label: tr("Einheit"), ro: true }, { k: "from", label: tr("von"), ro: true }, { k: "to", label: tr("bis"), ro: true },
  { k: "points", label: tr("Punkte"), ro: true }, { k: "min", label: "min", ro: true }, { k: "max", label: "max", ro: true }, { k: "files", label: tr("Dateien"), ro: true }];
COLLECT.balimp_apply = () => {
  const T = S.circuits && S.circuits.transfer;
  const mapping = {};
  readTable("balimp", BALIMP_COLS(T)).forEach((r, i) => { mapping[T.series[i].id] = { use: !!r.use, entity: r.entity || "" }; });
  return { mapping };
};
COLLECT.balance_since = () => ({ since: ($("#balimpsince") || {}).value || "" });
function transferHTML(T) {
  if (!T) return "";
  const ing = S.meta && S.meta.ingress;
  const exp = `<h4>${tr("Export")}</h4><p class="sub">${tr("Einrichtung, Stände, jede Nacht (auch gesperrte, mit Notiz) je Raum und Kreis, die Mittelwerte, die Empfehlung und eine README mit allen Spalten.")}</p>
    <div><a class="btn sm" href="./api/balance/export.zip" download>${tr("Heizkreis-Daten exportieren (ZIP)")}</a>
    ${actionBtn("balance_raw_export", tr("Mit Rohdaten aus Home Assistant laden"), { job: "balance_raw", disabled: jobRunning("balance_raw") })} <span class="act-msg sub"></span>
    ${jobLine("balance_raw")}${T.raw && T.raw.ready && !(S.jobs || {}).balance_raw ? tr(" <a class=\"btn sm\" href=\"./api/balance/export_raw.zip\" download>ZIP mit Rohdaten herunterladen</a>") : ""}</div>
    <p class="sub">${tr("„Mit Rohdaten“ holt für jede ausgewertete Nacht den 5-min-Verlauf aller Fühler aus dem HA-Verlauf (dauert je Nacht einige Sekunden).")}</p>`;
  if (!ing) return `<div class="card mt"><h3>${tr("Import und Export")}</h3>${ingOnly()}</div>`;
  const n = T.files.filter((f) => f.use).length;
  const files = T.files.length ? `<div class="scroll"><table class="t"><thead><tr><th>${tr("verwenden")}</th><th>${tr("Datei")}</th><th>MB</th><th>${tr("Herkunft")}</th><th></th></tr></thead><tbody>${T.files.map((f) => `<tr><td><input type="checkbox" data-filekey="${esc(f.key)}"${f.use ? " checked" : ""}></td><td class="txt">${esc(f.name)}</td><td>${fmt(f.mb, 2)}</td><td class="txt">${f.source === "upload" ? tr("Upload") : tr("Datenimport-Ordner")}</td><td>${f.source === "upload" ? actionBtn("balimp_delete", tr("Löschen"), { body: { name: f.name }, reload: true, confirm: `${f.name} ${tr("löschen?")}` }) : ""}</td></tr>`).join("")}</tbody></table></div>
    <p class="sub">${tr("Große Dateien können auch per Samba nach")} <code>addon_configs/&lt;slug&gt;/floortwin/import/files</code> ${tr("kopiert werden – sie erscheinen hier und im Datenimport und werden hier nur abgewählt, nie gelöscht.")}</p>
    <div>${actionBtn("balimp_analyse", `${tr("Dateien einlesen ({0})", [n])}`, { disabled: !n, reload: true })} <span class="act-msg sub"></span></div>` : "";
  const map = T.series.length ? `<div class="form mt"><h4>${tr("Reihen zuordnen")}</h4><p class="sub">${tr("Nur angehakte Reihen mit Fühler werden verwendet; mehrere Reihen für denselben Fühler werden zusammengesetzt.")}</p>
    ${editTable("balimp", BALIMP_COLS(T), T.series)}
    <div>${actionBtn("balimp_apply", tr("Übernehmen und Nächte auswerten"), { primary: true, reload: true })} <span class="act-msg sub"></span></div></div>` : "";
  const M = T.manifest;
  const man = M ? `<p class="msgbox info">${tr("Import aktiv: {0} von {1} Fühlern, {2} – {3}.", [M.count, M.of, esc(M.from), esc(M.to)])}${M.left ? ` ${tr("Noch {0} Nächte offen.", [M.left])}` : ""}</p>
    ${M.missing.length ? `<p class="sub">${tr("Ohne Import (aus Home Assistant):")} ${M.missing.map(esc).join(", ")}</p>` : ""}
    <div>${actionBtn("balimp_clear", tr("Import zurücknehmen"), { reload: true, confirm: tr("Den übernommenen Import zurücknehmen? Dateien und Zuordnung bleiben.") })} <span class="act-msg sub"></span></div>` : "";
  const since = T.since ? `<h4 class="mt">${tr("Ausgangsstand gilt seit")}</h4><p class="sub">${tr("Ab diesem Tag waren die Ventile so eingestellt wie im ersten Stand. Ältere Nächte werden angezeigt, aber nicht verwendet.")}</p>
    <div><input class="in" type="date" id="balimpsince" value="${esc(T.since)}"> ${actionBtn("balance_since", tr("Speichern"), { reload: true })} <span class="act-msg sub"></span></div>` : "";
  return `<div class="card mt"><h3>${tr("Import und Export")}</h3>${exp}
    <h4 class="mt">${tr("Import")}</h4><p class="sub">${tr("CSV-Dateien mit dem Verlauf der Raum-, Rücklauf- und Vorlauffühler (HA-Verlaufsexport")} <code>entity_id,state,last_changed</code>${tr(", InfluxDB-CSV, breite Tabellen; auch .gz / .zip). Außentemperatur, Kamin, Warmwasser und Wärmeleistung kommen wie gewohnt aus Home Assistant bzw. dem Datenimport.")}</p>
    <p><input type="file" id="balimpup" multiple accept=".csv,.gz,.zip,.txt"> <span class="sub" id="balimpmsg"></span></p>
    ${files}${map}${man}${since}</div>`;
}
function wireTransfer(root) {
  const up = $("#balimpup");
  if (up) up.addEventListener("change", () => { if (up.files.length) uploadFiles("balance", up.files, $("#balimpmsg")); });
  root.querySelectorAll("input[data-filekey]").forEach((cb) => cb.addEventListener("change", async () => {
    try {
      await fetch("./api/action/balimp_select", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: cb.dataset.filekey, use: cb.checked }) });
    } catch (e) { return; }
    const T = S.circuits.transfer, f = T.files.find((x) => x.key === cb.dataset.filekey);
    if (f) f.use = cb.checked;
    const b = document.querySelector('button[data-action="balimp_analyse"]');
    if (b) { const n = T.files.filter((x) => x.use).length; b.textContent = `${tr("Dateien einlesen ({0})", [n])}`; b.disabled = !n; }
  }));
}

/* ------------------------------------------------------------------ pages not ported yet */
/* ------------------------------------------------------------------ Einstellungen (0.67.0) */
const ingOnly = () => tr("<p class=\"sub\">Ändern geht nur über Home Assistant (Seitenleiste „FloorTwin“).</p>");
function wzValues() {
  const o = {};
  document.querySelectorAll("#wzform [data-k]").forEach((el) => { o[el.dataset.k] = el.tagName === "SELECT" ? el.value : numIn(el.value); });
  return o;
}
function wzFormHTML(W) {
  const v = S.wz || {};
  return `<div class="wzgrid form" id="wzform">${W.fields.map((f) => {
    const cur = v[f.key] != null ? v[f.key] : f.default;
    const input = f.kind === "sel"
      ? `<select data-k="${f.key}">${f.options.map((o, i) => `<option value="${esc(o)}"${o === cur ? " selected" : ""}>${esc((f.option_labels || f.options)[i])}</option>`).join("")}</select>`
      : `<input class="in n" inputmode="decimal" data-k="${f.key}" value="${esc(decMark(cur))}">`;
    return `<label><span>${esc(f.label)}</span>${input}${f.help ? `<small class="sub">${esc(f.help)}</small>` : ""}</label>`;
  }).join("")}</div>`;
}
function wzPreviewHTML(P) {
  if (!P) return tr("<p class=\"sub\">Vorschau wird gerechnet \u2026</p>");
  const rows = P.params.map((r) => `<tr><td class="txt">${esc(r.name)}</td><td class="txt">${esc(r.unit)}</td><td><b>${num(r.new)}</b></td><td>${r.current == null ? "–" : num(r.current)}</td>${P.has_fitted ? `<td>${r.fit == null ? "–" : num(r.fit)}</td>` : ""}</tr>`).join("");
  const checks = P.checks.map((c) => `<tr><td class="txt">${esc(c.name)}</td><td>${esc(c.value)}</td><td>${esc(c.usual)}</td><td>${c.ok ? "✓" : "⚠"}</td></tr>`).join("");
  return `<div class="scroll"><table class="t"><thead><tr><th>${tr("Parameter")}</th><th>${tr("Einheit")}</th><th>${tr("neu (Hausdaten)")}</th><th>${tr("aktuell")}</th>${P.has_fitted ? tr("<th>Fit (nächtlich)</th>") : ""}</tr></thead><tbody>${rows}</tbody></table></div>
    <h4 class="mt">${tr("Plausibilität der neuen Werte")}</h4><div class="scroll"><table class="t"><thead><tr><th>${tr("Prüfung")}</th><th>${tr("Wert")}</th><th>${tr("üblich")}</th><th></th></tr></thead><tbody>${checks}</tbody></table></div>
    <div class="grid g-why mt"><div><h4>${tr("Heizkurve und Heizlast bei {0} °C Raumziel", [fmt(P.target, 1)])}</h4><div id="wz-curve" class="chart" style="height:${chartH(280)}px"></div></div>
    <div><h4>${tr("Sprungantwort: +2 K Vorlauf → Raum")}</h4><div id="wz-step" class="chart" style="height:${chartH(280)}px"></div></div></div>`;
}
function drawWz(P) {
  if (!P) return;
  const heat = css("--heat"), room = css("--room"), exp = css("--plan");
  const xy = (xs, ys) => xs.map((x, i) => [x, ys[i]]);
  const vx = (name) => ({ type: "value", name, nameLocation: "middle", nameGap: 22, nameTextStyle: { color: css("--mu") }, axisLabel: { color: css("--mu"), formatter: (v) => num(v) }, splitLine: { show: false } });
  const c1 = $("#wz-curve");
  if (c1) chart(c1).setOption({ animation: false, legend: legendOpt(), tooltip: tip({ valueFormatter: (v) => fmt(v, 1) }), grid: { left: 40, right: 44, top: 34, bottom: 30 },
    xAxis: Object.assign(vx(tr("außen °C")), { min: -15, max: 15 }),
    yAxis: [axisY({ name: "°C", nameTextStyle: { color: css("--mu") } }), axisY({ name: "kW", nameTextStyle: { color: css("--mu") }, splitLine: { show: false } })],
    series: [ln(tr("Vorlauf neu"), xy(P.curve.outdoor, P.curve.supply_new), heat), ln(tr("Vorlauf aktuell"), xy(P.curve.outdoor, P.curve.supply_cur), heat, { lineStyle: { color: heat, type: "dashed", width: 1.6 } }),
      ln(tr("Heizlast neu"), xy(P.curve.outdoor, P.curve.load_new), exp, { yAxisIndex: 1 }), ln(tr("Heizlast aktuell"), xy(P.curve.outdoor, P.curve.load_cur), exp, { yAxisIndex: 1, lineStyle: { color: exp, type: "dashed", width: 1.6 } })] });
  const c2 = $("#wz-step");
  if (c2) chart(c2).setOption({ animation: false, legend: legendOpt(), tooltip: tip({ valueFormatter: (v) => fmt(v, 2) }), grid: { left: 40, right: 12, top: 34, bottom: 30 },
    xAxis: Object.assign(vx(tr("Stunden")), { min: 0, max: 24, interval: 4 }),
    yAxis: axisY({ name: "K", nameTextStyle: { color: css("--mu") } }),
    series: [ln(tr("neu"), xy(P.step.hours, P.step.new), room), ln(tr("aktuell"), xy(P.step.hours, P.step.cur), room, { lineStyle: { color: room, type: "dashed", width: 1.6 } })] });
}
let wzT = null;
async function wzRefresh() {
  try {
    const r = await fetch("./api/wizard/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ house: S.wz || {} }) });
    S.wzPrev = await r.json();
  } catch (e) { return; }
  const el = $("#wzprev");
  if (!el) return;
  S.charts = S.charts.filter((c) => { const keep = !el.contains(c.getDom()); if (!keep) c.dispose(); return keep; });
  el.innerHTML = wzPreviewHTML(S.wzPrev);
  drawWz(S.wzPrev);
}
COLLECT.wizard_apply = () => ({ house: S.wz || wzValues() });

const IMP_COLS = (targets) => [{ k: "id", label: tr("Serie"), ro: true }, { k: "unit", label: tr("Einheit"), ro: true }, { k: "from", label: tr("Von"), ro: true }, { k: "to", label: tr("Bis"), ro: true },
  { k: "points", label: tr("Punkte"), ro: true }, { k: "gaps", label: tr("Lücken"), ro: true }, { k: "outliers", label: tr("Ausreißer"), ro: true },
  { k: "target", label: tr("Sensor"), t: "sel", opts: [["", tr("— nicht übernehmen —")]].concat(targets.map((t) => [t.key, t.label])) },
  { k: "factor", label: tr("Faktor"), t: "num" }, { k: "weight", label: tr("Gewicht"), t: "num" }];
function collectMapping(b) {
  const I = S.settings.import;
  const rows = readTable("imptab", IMP_COLS(I.targets));
  const assign = {};
  rows.forEach((r, i) => { assign[I.series[i].id] = { target: r.target || null, factor: r.factor == null ? 1 : r.factor, weight: r.weight == null ? 1 : r.weight }; });
  const derive = {};
  document.querySelectorAll("#impopts [data-derive]").forEach((el) => { derive[el.dataset.derive] = el.checked; });
  const valve = {};
  document.querySelectorAll("#impopts [data-valve]").forEach((el) => { const x = numIn(el.value); if (x != null) valve[el.dataset.valve] = x; });
  const rt = document.querySelector("#impopts [name=rt]:checked");
  const ho = document.querySelector("#impopts [data-k=heating_only]");
  const conf = $("#impconfirm");
  return { assign, derive, valve, rt_method: rt ? rt.value : I.rt_method, heating_only: ho ? ho.checked : true, confirm: !!(conf && conf.checked && b && b.dataset.action === "import_apply") };
}
COLLECT.import_save = collectMapping;
COLLECT.import_apply = collectMapping;

/* 0.108.0: which calculations keep the import, which learn from Home Assistant alone (app/floortwin/import_areas.py) */
COLLECT.import_areas = () => ({ keep: [...document.querySelectorAll("#impareas [data-area]:checked")].map((el) => el.dataset.area) });
function areasHTML(A, ing) {
  if (!A) return "";
  const rows = A.rows.map((r) => `<div class="mt"><label class="cb"><input type="checkbox" data-area="${r.key}"${r.keep ? " checked" : ""}${ing ? "" : " disabled"}> <b>${esc(r.name)}</b>${r.open ? ` <span class="pill warn">${tr("wird neu gelernt")}</span>` : ""}</label>
    <div class="sub">${esc(r.text)}<br>${tr("Quelle")}: ${esc(r.source)}${r.amount ? ` · ${tr("Gelernt aus")}: ${esc(r.amount)}` : ""}</div></div>`).join("");
  return `<div class="form mt" id="impareas"><h4>${tr("Wofür der Import zählt")}</h4>
    <p class="sub">${tr("Haken gesetzt: Der Bereich nutzt die CSV-Daten. Ohne Haken lernt er nur aus Home Assistant und nur aus den letzten {0} Tagen. Neu gelernt wird nur, was du änderst; die CSV-Daten bleiben gespeichert, du kannst sie jederzeit wieder dazunehmen.", [A.window_days])}</p>
    ${rows}
    ${ing ? `<div class="mt"><button type="button" class="btn sm" data-areas-all="1">${tr("Alle behalten")}</button> <button type="button" class="btn sm" data-areas-all="">${tr("Alles trennen")}</button> ${actionBtn("import_areas", tr("Auswahl anwenden"), { primary: true, reload: true, confirm: tr("Auswahl anwenden? Die geänderten Bereiche lernen dann neu.") })}<span class="act-msg sub"></span></div>` : ingOnly()}</div>`;
}
function wireAreas(root) {
  root.querySelectorAll("[data-areas-all]").forEach((b) => b.addEventListener("click", () => {
    root.querySelectorAll("#impareas [data-area]").forEach((el) => { el.checked = !!b.dataset.areasAll; });
    S.dirty = true; showDirty();
  }));
}
function importHTML(I, ing) {
  const forget = I.cop_half_life_days > 0
    ? `<p class="msgbox info">${tr("Das COP-Kennfeld vergisst alte Daten noch (Halbwertszeit {0} Tage). Bei unveränderter Wärmepumpe und unverändertem Haus können alle Daten gleich zählen.", [num(I.cop_half_life_days)])} ${actionBtn("forget_off", tr("Vergessen abschalten"), { confirm: tr("cop_half_life_days auf 0 setzen?"), reload: true })}<span class="act-msg sub"></span></p>` : "";
  const files = I.files.length
    ? `<ul class="lines">${I.files.map((f) => `<li><code>${esc(f.name)}</code> – ${fmt(f.bytes / 1e6, 1)} MB ${actionBtn("import_delete_file", tr("Löschen"), { body: { name: f.name }, confirm: `${f.name} ${tr("löschen?")}`, reload: true })}<span class="act-msg sub"></span></li>`).join("")}</ul>`
    : tr("<p class=\"sub\">Noch keine Dateien.</p>");
  const up = ing ? `<div class="mt"><input type="file" id="impfile" multiple accept=".csv,.gz,.zip,.txt"> <button class="btn act" id="impup">${tr("Hochladen")}</button> <span class="sub" id="impmsg"></span></div>` : "";
  let mapping = "";
  if (I.series.length) {
    const nRoom = I.series.filter((x) => x.target === "indoor_temp_entity").length;
    const v = I.valve;
    mapping = `<div class="mt form"><h4>${tr("2 · Spalten zuordnen")}</h4>
      <p class="sub">${tr("Nur Spalten mit Sensor werden übernommen. Faktor rechnet die Einheit um (z. B. kW → W = 1000). Gewicht gilt nur, wenn mehrere Spalten auf Raumtemperatur liegen.")}</p>
      ${ing ? editTable("imptab", IMP_COLS(I.targets), I.series) : recTable({ columns: [tr("Serie"), tr("Einheit"), tr("Von"), tr("Bis"), tr("Punkte"), tr("Sensor")], rows: I.series.map((x) => [x.id, x.unit, x.from, x.to, x.points, (I.targets.find((t) => t.key === x.target) || {}).label || "–"]) })}
      <div id="impopts" class="mt">
        ${nRoom >= 2 ? `<p>${tr("Raumtemperatur aus {0} Räumen:", [nRoom])} <label><input type="radio" name="rt" value="mean"${I.rt_method !== "median" ? " checked" : ""}> ${tr("Mittelwert")}</label> <label><input type="radio" name="rt" value="median"${I.rt_method === "median" ? " checked" : ""}> ${tr("Median")}</label></p>` : ""}
        <details><summary class="sub">${tr("Ersatzsensoren und Filter")}</summary>
          ${I.derive.map((d) => `<label class="cb"><input type="checkbox" data-derive="${d.key}"${d.on ? " checked" : ""}> ${esc(d.label)}</label>`).join("")}
          <label class="cb"><input type="checkbox" data-k="heating_only"${I.heating_only ? " checked" : ""}> ${tr("Heizberechnungen nur mit Heiztagen (Kühltage bleiben gespeichert)")}</label>
          <p class="sub">${tr("Rücklauf-Ventil aus der Kellertemperatur (nur mit „Hilfsspalte: Kellertemperatur“):")}</p>
          <div class="wzgrid">${[["cold_c", tr("Ventil offen unter (°C)")], ["hyst_k", tr("Zu ab Grenze + (K)")], ["drop_k", tr("Lüften: Abfall ab (K)")], ["drop_min", tr("… innerhalb (min)")], ["max_min", tr("Lüften: höchstens offen (min)")]]
            .map((x) => `<label><span>${x[1]}</span><input class="in n" inputmode="decimal" data-valve="${x[0]}" value="${esc(decMark(v[x[0]]))}"></label>`).join("")}</div>
        </details>
      </div>
      ${I.saved_at ? `<p class="sub">${tr("Zuletzt gespeichert: {0} UTC", [esc(I.saved_at)])}</p>` : ""}
      ${ing ? `<div>${actionBtn("import_save", tr("Speichern"), { reload: true })} <label class="cb inl"><input type="checkbox" id="impconfirm"> ${tr("Ja, alle Berechnungen neu lernen")}</label> ${actionBtn("import_apply", I.apply_requested ? tr("Übernahme angefordert") : tr("Übernehmen"), { primary: true, reload: true, disabled: I.apply_requested })} ${I.manifest ? actionBtn("import_remove", tr("Import entfernen"), { confirm: tr("Den übernommenen Import entfernen? Danach wird neu gelernt."), reload: true }) : ""}<span class="act-msg sub"></span></div>` : ingOnly()}
    </div>`;
  }
  let result = "";
  if (I.status || I.manifest) {
    const st = I.status ? `<p>${tr("Status:")} <b>${esc(I.status.state)}</b></p>${I.status.steps.length ? `<div class="scroll"><table class="t"><thead><tr><th>${tr("Schritt")}</th><th>ok</th><th>${tr("Hinweis")}</th></tr></thead><tbody>${I.status.steps.map((x) => `<tr><td class="txt">${esc(x.step)}</td><td>${x.ok ? "✓" : "✗"}</td><td class="wrap">${esc(x.note)}</td></tr>`).join("")}</tbody></table></div>` : ""}` : "";
    const M = I.manifest;
    let man = "";
    if (M) {
      const va = M.valve;
      man = `<p class="mt">${tr("Zeitraum {0} – {1}: {2} Heiztage, {3} Kühltage, {4} neutrale Tage.", [esc(M.from), esc(M.to), M.days_heating, M.days_cooling, M.days_neutral])}</p>
        ${M.check.length ? `<div class="warnbox"><p>${tr("Diese Werte passen in der gemeinsamen Zeit nicht zu Home Assistant:")}</p><ul class="lines">${M.check.map((x) => `<li>${esc(x)}</li>`).join("")}</ul><p>${tr("Ist der Import falsch, wähle bei der Reihe „nicht übernehmen“ und übernimm neu.")}</p></div>` : ""}
        ${recTable({ columns: [tr("Sensor"), tr("Entität"), tr("Von"), tr("Bis"), ...(M.ha_known ? [tr("Home Assistant ab")] : []), tr("Punkte"), tr("Quelle"), tr("Ausreißer")], rows: M.targets.map((t) => [t.name, t.entity, t.from, t.to, ...(M.ha_known ? [t.ha_from || "–"] : []), t.points, t.source, t.outliers]) })}
        <p class="sub">${M.ha_known ? tr("Sobald Home Assistant eigene Werte hat, zählen nur noch diese. Der Import füllt die Zeit davor.") : tr("Ab wann Home Assistant eigene Werte hat, ist für diesen Import noch nicht bekannt; bis dahin hat er Vorrang. FloorTwin sucht das jede Nacht. Mit „Übernehmen“ geht es sofort.")}</p>
        ${areasHTML(M.areas, ing)}
        ${va ? `<p class="sub">${tr("Rücklauf-Ventil aus der Kellertemperatur: im Mittel {0} % offen.", [fmt(va.open_pct, 0)])}${va.agreement ? ` ${tr("Abgleich mit der Ventil-Spalte ({0} h gemeinsam): {1} % gleich, offen {2} % (echt) gegen {3} % (abgeleitet).", [fmt(va.agreement.hours, 0), fmt(va.agreement.agree_pct, 0), fmt(va.agreement.open_real_pct, 0), fmt(va.agreement.open_derived_pct, 0)])}` : ""}</p>${va.mostly_open ? `<p class="warnbox">${tr("Das Ventil ist laut Kellertemperatur meist offen. Dann lässt sich der Abzweig nicht von der Grundwärme trennen und wird im Fit festgehalten – bitte die Grenze ({0} °C) prüfen.", [num(va.cold_c)])}</p>` : ""}` : ""}
        ${M.months.months.length ? `<h4 class="mt">${tr("Tage je Monat")}</h4><div id="imp-months" class="chart" style="height:${chartH(220)}px"></div>` : ""}`;
    }
    result = `<div class="mt"><h4>${tr("3 · Übernommen")}</h4>${st}${man}</div>`;
  }
  const seeds = I.seed_files.length ? `<h4 class="mt">${tr("Startdaten für den nächtlichen Fit")}</h4><p class="sub">${tr("Fit-Raster – werden beim nächsten Fit übernommen.")}</p><ul class="lines">${I.seed_files.map((f) => `<li><code>${esc(f.name)}</code> – ${fmt(f.bytes / 1e6, 1)} MB ${actionBtn("seed_delete_file", tr("Löschen"), { body: { name: f.name }, confirm: `${f.name} ${tr("löschen?")}`, reload: true })}<span class="act-msg sub"></span></li>`).join("")}</ul>` : "";
  return secCard("import", tr("Alte Messwerte importieren"), !!I.series.length && !I.manifest, `${forget}
      <h4>${tr("1 · Dateien")}</h4><p class="sub">${tr("Verlauf aus InfluxDB (1.x- und 2.x-CSV), aus dem Home-Assistant-Verlauf oder als breite Tabelle, auch als .csv.gz / .zip. Ein Fit-Raster von FloorTwin (two_node_seed.csv.gz) wird erkannt und direkt als Startdaten abgelegt. Große CSV-Dateien am besten vorher zippen (≈ 10× kleiner); bis 1 GB je Datei, sonst per Samba nach")} <code>addon_configs/&lt;slug&gt;/floortwin/import/files</code> ${tr("kopieren.")}</p>
      ${files}${up}
      ${ing && I.files.length ? `<div class="mt">${actionBtn("import_analyse", tr("Analysieren"), { primary: true, reload: true })} <span class="act-msg sub"></span></div>` : ""}${ing ? "" : ingOnly()}${seeds}
    ${mapping}${result}`);
}
/* 0.81.0: expert options – Home Assistant's configuration tab shows only the basic ones */
function expertValue(o) {
  if (o.kind === "password") return o.changed ? "••••" : "–";
  return o.kind === "bool" ? (o.value ? tr("an") : tr("aus")) : String(o.value === "" ? "–" : o.value);
}
function expertInput(o) {
  const id = `exp-${o.key}`;
  if (o.kind === "bool") return `<input type="checkbox" id="${id}" data-exp="${o.key}" data-kind="bool"${o.value ? " checked" : ""}>`;
  if (o.kind === "password") return `<input type="password" id="${id}" data-exp="${o.key}" data-kind="password" value="" size="16" autocomplete="new-password" placeholder="${o.changed ? tr("gesetzt – leer lassen = unverändert") : ""}">`;
  return `<input type="text" id="${id}" data-exp="${o.key}" data-kind="${o.kind}" value="${esc(String(o.value))}" size="${o.kind === "text" ? 28 : 8}">`;
}
function expertRows(list, ing) {
  return `<div class="scroll"><table class="t"><thead><tr><th>${tr("Option")}</th><th>${tr("Wert")}</th><th>${tr("Standard")}</th></tr></thead><tbody>${list.map((o) => `<tr data-find="${esc(`${o.name} ${o.key} ${o.help}`.toLowerCase())}" data-changed="${o.changed ? 1 : ""}"${o.changed ? ' class="on"' : ""}>
      <td class="wrap"><span title="${esc(o.key)}">${esc(o.name)}</span>${o.help ? `<br><span class="sub">${esc(o.help)}</span>` : ""}</td>
      <td class="txt">${ing ? expertInput(o) : esc(expertValue(o))}</td>
      <td class="txt">${esc(o.kind === "bool" ? (o.default ? tr("an") : tr("aus")) : String(o.default === "" ? "–" : o.default))}</td></tr>`).join("")}</tbody></table></div>`;
}
/* 0.102.0: search and "changed only": hides rows, opens the groups that still have some */
function filterExpert(root) {
  const words = ((root.querySelector("#expfind") || {}).value || "").toLowerCase().split(/\s+/).filter(Boolean);
  const only = !!(root.querySelector("#expchanged") || {}).checked, on = !!words.length || only;
  let hits = 0;
  root.querySelectorAll("#expgroups tr[data-find]").forEach((r) => {
    const show = words.every((w) => r.dataset.find.includes(w)) && (!only || !!r.dataset.changed);
    r.hidden = !show;
    if (show) hits += 1;
  });
  [...root.querySelectorAll("#expgroups details")].reverse().forEach((d) => {
    const any = !!d.querySelector("tr[data-find]:not([hidden])");
    d.hidden = !any;
    d.open = on ? any : !!(S.secOpen || {})[d.dataset.keep];
  });
  root.querySelectorAll("#expgroups .exparea").forEach((a) => { a.hidden = !a.querySelector("tr[data-find]:not([hidden])"); });
  root.querySelectorAll("#expgroups .scroll").forEach((t) => { t.hidden = !t.querySelector("tr[data-find]:not([hidden])"); });
  const none = root.querySelector("#expnone");
  if (none) none.hidden = hits > 0;
}
function wireExpert(root) {
  ["#expfind", "#expchanged"].forEach((id) => { const el = root.querySelector(id); if (el) el.addEventListener("input", (e) => { e.stopPropagation(); filterExpert(root); }); });
}
function expertHTML(E, ing) {
  if (!E) return "";
  const M = E.mqtt || {};
  const age = M.age_s != null ? ` ${tr("Stand: vor {0} min", [Math.round(M.age_s / 60)])}` : "";
  const mqttLine = M.via === "mqtt"
    ? `<span class="pill ok">MQTT</span> ${tr("Eigene Sensoren über MQTT-Discovery an {0}:{1} – Gerät „FloorTwin“, {2} Entitäten mit eindeutiger ID.", [esc(M.host), M.port, M.entities])}${age}`
    : M.via === "rest"
      ? `<span class="pill warn">REST</span> ${M.enabled === false ? tr("MQTT-Discovery ist aus: die eigenen Sensoren laufen über die REST-API und haben in Home Assistant keine eindeutige ID.") : tr("Kein MQTT-Broker erreichbar: die eigenen Sensoren laufen über die REST-API ohne eindeutige ID. Broker unter MQTT eintragen (Adresse, Benutzer, Passwort) oder das Mosquitto-Add-on nutzen.")}${age}`
      : `<span class="pill">MQTT ?</span> ${tr("Die Regelschleife hat noch keinen Status gemeldet (sie startet gerade oder läuft nicht).")}`;
  const one = (g) => {
    const often = g.options.filter((o) => !o.fine), fine = g.options.filter((o) => o.fine), n = (l) => l.filter((o) => o.changed).length;
    const mark = (l) => `<span class="sub">(${l.length}${n(l) ? ` · ${tr("{0} geändert", [n(l)])}` : ""})</span>`;
    return `<details class="mt" data-keep="exp:${esc(g.name)}"><summary><b>${esc(g.name)}</b> ${mark(g.options)}</summary>${g.options.some((o) => o.key === "mqtt_host") && M.via !== "rest" ? `<p class="sub">${mqttLine}</p>` : ""}${often.length ? expertRows(often, ing) : ""}
      ${fine.length && often.length ? `<details class="mt fine" data-keep="fine:${esc(g.name)}"><summary>${tr("Feinabstimmung")} ${mark(fine)}</summary>${expertRows(fine, ing)}</details>` : fine.length ? expertRows(fine, ing) : ""}</details>`;
  };
  // 0.113.1: the groups stand under areas (settings.EXPERT_AREAS)
  const areas = [...new Set(E.groups.map((g) => g.area))];
  const groups = areas.map((a) => `<section class="exparea"><h4>${esc(a)}</h4>${E.groups.filter((g) => g.area === a).map(one).join("")}</section>`).join("");
  return `<div class="card mt" id="expert"><h3>${tr("Experteneinstellungen")}</h3>
    <p class="sub">${tr("Die Konfiguration in Home Assistant zeigt nur die Grundeinstellungen. Die übrigen {0} Optionen haben gute Standardwerte; hier kannst du sie ansehen und ändern.", [E.count])}</p>
    ${M.via === "rest" ? `<p class="sub">${mqttLine}</p>` : ""}
    <div class="expbar"><input type="search" id="expfind" placeholder="${tr("Option suchen")}" aria-label="${tr("Option suchen")}"> <label class="cb inl"><input type="checkbox" id="expchanged"> ${tr("nur geänderte")}</label></div>
    <p class="sub" id="expnone" hidden>${tr("Keine Option gefunden.")}</p>
    <div id="expgroups" class="form">${groups}</div>
    ${ing ? `<div class="mt expsave">${actionBtn("expert_save", tr("Speichern"), { primary: true, reload: true })} ${E.saved_defaults ? actionBtn("expert_cleanup", tr("Auf Standard aufräumen ({0})", [E.saved_defaults]), { reload: true, confirm: tr("Gespeicherte Expertenoptionen, die ihrem Standardwert entsprechen, entfernen? Geänderte Werte bleiben.") }) : ""} <span class="act-msg sub"></span></div>` : ingOnly()}</div>`;
}
COLLECT.expert_save = () => {
  const E = (S.settings || {}).expert;
  if (!E) return null;
  const cur = {};
  E.groups.forEach((g) => g.options.forEach((o) => { cur[o.key] = o; }));
  const values = {};
  document.querySelectorAll("[data-exp]").forEach((el) => {
    const o = cur[el.dataset.exp];
    if (!o) return;
    const v = el.dataset.kind === "bool" ? el.checked : el.value.trim();
    if (el.dataset.kind === "password") { if (v) values[o.key] = v; return; }
    if (el.dataset.kind === "bool" ? v !== o.value : v !== String(o.value)) values[o.key] = v;
  });
  if (!Object.keys(values).length) { window.alert(tr("Nichts geändert.")); return null; }
  return { values };
};
/* 0.94.0: "Einrichtung prüfen" – the setup checklist with a picker for the sensors.
   0.102.0: the optional sensors by topic; the picker can be searched, cleared and widened */
const hints = (n) => (n === 1 ? tr("1 Hinweis") : tr("{0} Hinweise", [n]));
const SETUP_MARK = { ok: "✓", info: "i", warn: "!", bad: "✗", off: "–" };
function setupRow(it, ing) {
  return `<li class="chk${it.level === "off" ? " off" : ""}"><span class="pill ${it.level}">${SETUP_MARK[it.level] || ""}</span><div><b>${esc(it.title)}</b> <span class="sub">${esc(it.text)}</span>${ing && it.pickable
    ? ` <button class="linkbtn" data-pick="${esc(it.option)}">${it.entity ? tr("ändern") : tr("auswählen")}</button><div class="pick" data-pickbox="${esc(it.option)}"></div>` : ""}</div></li>`;
}
function setupHTML(C, ing) {
  if (!C || !C.items) return "";
  const n = C.counts || {};
  const head = n.bad ? tr("{0} offen", [n.bad]) : n.warn ? hints(n.warn) : tr("alles in Ordnung");
  const topics = (C.optional || []).map((g) => `<details class="mt topic" data-topic="${esc(g.key)}"${g.warn ? " open" : ""}><summary><b>${esc(g.name)}</b> <span class="sub">${tr("{0} von {1} eingetragen", [g.set, g.items.length])}</span>${g.warn ? ` <span class="pill warn">${hints(g.warn)}</span>` : ""}</summary>
    <ul class="checklist">${g.items.map((it) => setupRow(it, ing)).join("")}</ul></details>`).join("");
  return secCard("setup", `${tr("Einrichtung prüfen")} <span class="pill ${n.bad ? "bad" : n.warn ? "warn" : "ok"}">${head}</span>`, !!n.bad || !isExpert(), `
    <p class="sub">${C.live ? tr("Werte direkt aus Home Assistant.") : tr("Werte aus dem letzten Regelzyklus.")} ${tr("Die Sensoren lassen sich hier auswählen; sie landen in derselben Konfiguration wie im Konfigurationstab des Add-ons.")} <a href="${GUIDE}" target="_blank" rel="noopener">${tr("Anleitung")}</a></p>
    <ul class="checklist">${C.items.map((it) => setupRow(it, ing)).join("")}</ul>
    ${topics ? `<h4 class="mt">${tr("Weitere Sensoren (freiwillig)")}</h4><p class="sub">${tr("FloorTwin läuft auch ohne sie. Jeder zusätzliche Sensor macht das Modell oder den Plan genauer.")}</p>${topics}` : ""}${ing ? "" : actionNote()}`);
}
function pickOptions(j, needle) {
  const words = needle.toLowerCase().split(/\s+/).filter(Boolean);
  const hit = j.entities.filter((e) => { const h = `${e.name} ${e.entity}`.toLowerCase(); return words.every((w) => h.includes(w)); });
  const first = j.current && !words.length ? "" : `<option value="">${hit.length ? tr("— bitte wählen —") : tr("nichts gefunden")}</option>`;
  return first + hit.map((e) => `<option value="${esc(e.entity)}"${e.entity === j.current ? " selected" : ""}>${esc(e.name || e.entity)} · ${esc(e.entity)} · ${esc(e.state)} ${esc(e.unit)}</option>`).join("");
}
/* 0.103.0: options that may hold several sensors */
function pickChecks(j) {
  if (!j.entities.length) return `<p class="sub">${tr("Keine passende Entität gefunden.")}</p>`;
  return j.entities.map((e) => `<label class="cb"><input type="checkbox" value="${esc(e.entity)}"${j.chosen.includes(e.entity) ? " checked" : ""}> ${esc(e.name || e.entity)} <span class="sub">${esc(e.entity)} · ${esc(e.state)} ${esc(e.unit)}</span></label>`).join("");
}
async function loadPicker(box, key, everything) {
  box.innerHTML = `<span class="sub">${tr("Lade Entitäten …")}</span>`;
  let j = {};
  try { j = await (await fetch(`./api/setup/entities?key=${encodeURIComponent(key)}${everything ? "&everything=1" : ""}`)).json(); } catch (e) { j = { ok: false, message: e.message }; }
  if (!j.ok) { box.innerHTML = `<p class="msgbox warning">${esc(j.message || j.detail || tr("Fehler"))}</p>`; return; }
  const wide = everything ? "" : `<button class="linkbtn" data-everything>${tr("Nicht dabei? Alle Entitäten zeigen")}</button>`;
  const clear = j.current && j.clearable ? actionBtn("setup_save", tr("Nicht mehr nutzen"), { reload: true, body: { key, clear: true } }) : "";
  const list = j.multi ? `<input type="search" class="pickFind" placeholder="${tr("Suchen, z. B. Name oder Raum")}" aria-label="${tr("Suchen")}"><p class="sub">${tr("Mehrere sind möglich, zum Beispiel heute und morgen.")}</p><div class="pickMulti" id="pick-${esc(key)}">${pickChecks(j)}</div>` : j.entities.length
    ? `${j.entities.length > 8 ? `<input type="search" class="pickFind" placeholder="${tr("Suchen, z. B. Name oder Raum")}" aria-label="${tr("Suchen")}">` : ""}
      <select id="pick-${esc(key)}" class="pickSel">${pickOptions(j, "")}</select>${j.more ? ` <span class="sub">${tr("(+{0} weitere)", [j.more])}</span>` : ""}`
    : `<p class="sub">${tr("Keine passende Entität gefunden.")}</p>`;
  box.innerHTML = `<div class="mt">${list}
    <div class="mt">${j.entities.length ? actionBtn("setup_save", tr("Speichern"), { primary: true, reload: true, body: { key } }) : ""} ${clear} ${wide} <span class="act-msg sub"></span></div></div>`;
  const find = box.querySelector(".pickFind"), sel = box.querySelector(".pickSel"), more = box.querySelector("[data-everything]");
  if (j.multi) find.addEventListener("input", () => {
    const words = find.value.toLowerCase().split(/\s+/).filter(Boolean);
    box.querySelectorAll(".pickMulti label").forEach((l) => { l.hidden = !words.every((w) => l.textContent.toLowerCase().includes(w)); });
  });
  else if (find) find.addEventListener("input", () => {
    sel.innerHTML = pickOptions(j, find.value);
    if (sel.options.length === 2 && !sel.options[0].value) sel.selectedIndex = 1;      // the only hit
  });
  if (more) more.addEventListener("click", () => loadPicker(box, key, true));
  wireActions(box);
}
function wireSetup(root) {
  root.querySelectorAll("[data-pick]").forEach((b) => b.addEventListener("click", () => {
    const box = b.parentElement.querySelector("[data-pickbox]");
    if (!box) return;
    if (box.innerHTML) { box.innerHTML = ""; return; }
    root.querySelectorAll("[data-pickbox]").forEach((o) => { o.innerHTML = ""; });       // one picker at a time
    loadPicker(box, b.dataset.pick, false);
  }));
  root.querySelectorAll("details.topic").forEach((d) => {                            // stays open over a reload
    S.topicOpen = S.topicOpen || {};
    if (d.dataset.topic in S.topicOpen) d.open = S.topicOpen[d.dataset.topic];
    d.addEventListener("toggle", () => { S.topicOpen[d.dataset.topic] = d.open; });
  });
}
COLLECT.setup_save = (b) => {
  const { key, clear } = JSON.parse(b.dataset.body || "{}"), sel = document.getElementById(`pick-${key}`);
  if (clear) return { key, entity: "" };
  if (sel && sel.classList.contains("pickMulti")) {
    const all = [...sel.querySelectorAll("input:checked")].map((c) => c.value);
    if (!all.length) { window.alert(tr("Bitte eine Entität wählen.")); return null; }
    return { key, entity: all.join(", ") };
  }
  if (!sel || !sel.value) { window.alert(tr("Bitte eine Entität wählen.")); return null; }
  return { key, entity: sel.value };
};
/* 0.103.0 (under trial): guided setup in steps, option setup_guide (web/guide.py) */
function guideStep(s, i, ing, open) {
  const mark = s.done == null ? `<span class="pill">${tr("freiwillig")}</span>` : s.done ? `<span class="pill ok">${tr("erledigt")}</span>` : `<span class="pill warn">${tr("fehlt noch")}</span>`;
  const rows = (l) => l.length ? `<ul class="checklist">${l.map((it) => setupRow(it, ing)).join("")}</ul>` : "";
  let body = "";
  if (s.key === "sensors") body = `${rows(s.items)}${s.good.length ? `<p class="sub">✓ ${esc(s.good.join(", "))}</p>` : ""}`;
  if (s.key === "house") body = `<button class="linkbtn" data-goto="wzform">${tr("Zu den Hausdaten")}</button>`;
  if (s.key === "limits") body = `${s.hint ? `<p>${esc(s.hint)}</p>` : ""}<div class="wzgrid"><label><span>${tr("Niedrigste °C")}</span><input class="in n" inputmode="decimal" id="g-min" value="${decMark(s.min)}"></label><label><span>${tr("Höchste °C")}</span><input class="in n" inputmode="decimal" id="g-max" value="${decMark(s.max)}"></label></div>
    <div class="mt">${actionBtn("guide_limits", tr("Grenzen übernehmen"), { primary: !s.done, reload: true })} <span class="act-msg sub"></span></div>`;
  if (s.key === "heatpump") body = `${rows(s.items)}
    <div class="wzgrid mt">${s.fields.map((f) => `<label><span>${esc(f.label)} (${f.unit})${f.sensor != null ? ` · ${tr("aus dem Sensor")}` : ""}</span><input class="in n" inputmode="decimal" ${f.sensor != null ? "disabled" : `data-hp="${f.key}"`} value="${f.sensor != null ? decMark(f.sensor) : f.value == null ? "" : decMark(f.value)}"></label>`).join("")}</div>
    <label class="mt" style="display:block"><input type="checkbox" id="g-limit"${s.limit ? " checked" : ""}> ${tr("Die höchste Verdichterfrequenz lässt sich von außen begrenzen, FloorTwin soll das nutzen")}</label>
    <p class="sub">${tr("Ohne diese Begrenzung stellt FloorTwin nur den Vorlauf. Die Wärmepumpe wählt ihre Leistung dann selbst nach der Tiefe der Gradminuten.")}</p>
    <div class="mt">${actionBtn("guide_heatpump", tr("Werte übernehmen"), { primary: !s.done, reload: true })} <span class="act-msg sub"></span></div>`;
  if (s.key === "extras") body = `${rows(s.items)}<p>${s.price ? tr("Strompreise werden genutzt.") : tr("Strompreise werden noch nicht genutzt. Mit Tibber braucht es keinen Sensor.")} ${actionBtn("guide_price", s.price ? tr("Strompreise ausschalten") : tr("Strompreise einschalten"), { body: { on: !s.price }, reload: true })} <span class="act-msg sub"></span></p>`;
  if (s.key === "automation") body = `${s.fahrenheit ? `<p class="msgbox warning">${esc(s.fahrenheit)}</p>` : ""}${rows([s.item])}${s.yaml ? `
    <h4>${tr("Vorlauf an die Wärmepumpe")}</h4><button class="btn sm" data-copy="g-y1">${tr("Kopieren")}</button><pre class="yaml" id="g-y1">${esc(s.yaml.supply)}</pre>
    <details class="mt"><summary>${tr("Dazu: Nachricht aufs Handy, wenn FloorTwin schweigt")}</summary><button class="btn sm mt" data-copy="g-y2">${tr("Kopieren")}</button><pre class="yaml" id="g-y2">${esc(s.yaml.silent)}</pre></details>` : ""}`;
  if (s.key === "switch") body = `${s.checks.length ? `<ul class="checklist">${s.checks.map((c) => `<li class="chk"><span class="pill ${c.ok ? "ok" : "bad"}">${c.ok ? "✓" : "✗"}</span><div>${esc(c.text)}</div></li>`).join("")}</ul>` : ""}
    ${s.info.map((x) => `<p class="sub">${esc(x)}</p>`).join("")}${s.warn.map((x) => `<p class="msgbox warning">${esc(x)}</p>`).join("")}
    <div class="mt">${s.active ? actionBtn("mode_switch", tr("Zurück in den Schattenbetrieb"), { body: { mode: "shadow" }, reload: true, confirm: tr("In den Schattenbetrieb wechseln? FloorTwin sendet dann nichts mehr. Mit der Automation aus der Anleitung (ab Version 0.101.0) folgt die Wärmepumpe der gelernten Heizkurve; eine ältere Automation musst du ausschalten.") })
    : actionBtn("mode_switch", tr("FloorTwin einschalten"), { primary: true, disabled: !s.ready, body: { mode: "active" }, reload: true, confirm: [...s.warn, tr("FloorTwin einschalten? Ab dem nächsten Zyklus bestimmt es den Vorlauf deiner Wärmepumpe.")].join("\n\n") })} <span class="act-msg sub"></span></div>`;
  return `<details class="mt gstep" data-step="${s.key}"${open ? " open" : ""}><summary><b>${i + 1}. ${esc(s.title)}</b> ${mark}</summary><p class="sub">${esc(s.text)}</p>${body}</details>`;
}
function guideHTML(G, ing) {
  if (!G) return "";
  const next = G.steps.findIndex((s) => s.done === false);
  return `<div class="card mt" id="guide-setup"><h3>${tr("Geführte Einrichtung")} <span class="pill ${G.done === G.of ? "ok" : "info"}">${tr("{0} von {1} erledigt", [G.done, G.of])}</span></h3>
    ${G.steps.map((s, i) => guideStep(s, i, ing, i === next)).join("")}${ing ? "" : actionNote()}</div>`;
}
function wireGuide(root) {
  root.querySelectorAll("details.gstep").forEach((d) => {                            // stays as the person left it
    S.stepOpen = S.stepOpen || {};
    if (d.dataset.step in S.stepOpen && !(d.open)) d.open = S.stepOpen[d.dataset.step];
    d.querySelector("summary").addEventListener("click", () => { S.stepOpen[d.dataset.step] = !d.open; });
  });
  root.querySelectorAll("[data-goto]").forEach((b) => b.addEventListener("click", () => { const el = document.getElementById(b.dataset.goto); if (el && el.closest("details")) el.closest("details").open = true; if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); }));
  root.querySelectorAll("[data-copy]").forEach((b) => b.addEventListener("click", async () => {
    const pre = document.getElementById(b.dataset.copy);
    try { await navigator.clipboard.writeText(pre.textContent); b.textContent = tr("Kopiert"); }
    catch (e) {                                                     // no clipboard over http: select the text
      const r = document.createRange(); r.selectNodeContents(pre);
      const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
      b.textContent = document.execCommand && document.execCommand("copy") ? tr("Kopiert") : tr("Markiert – bitte kopieren");
    }
  }));
}
COLLECT.guide_heatpump = () => {
  const values = {};
  for (const el of document.querySelectorAll("[data-hp]")) {
    const v = numIn(el.value);
    if (v == null && !(el.dataset.hp === "hp_gm_start" && el.value.trim() === "")) { window.alert(tr("Bitte in jedes Feld eine Zahl eingeben.")); return null; }
    values[el.dataset.hp] = v;
  }
  return { values, limit: !!($("#g-limit") || {}).checked };
};
COLLECT.guide_limits = () => {
  const min = numIn(($("#g-min") || {}).value), max = numIn(($("#g-max") || {}).value);
  if (min == null || max == null) { window.alert(tr("Bitte zwei Zahlen eingeben.")); return null; }
  return { min, max };
};
const secErr = (x) => `<div class="card mt"><p class="msgbox warning">${tr("Dieser Bereich konnte nicht geladen werden: {0}", [esc(x.error)])}</p></div>`;
/* 0.113.1: a card that folds; data-keep = stays as the person left it, also after saving */
function secCard(key, title, open, body) {
  return `<details class="card mt sec" id="${key}" data-keep="${key}"${open ? " open" : ""}><summary><h3>${title}</h3></summary>${body}</details>`;
}
function wireKeep(root) {
  S.secOpen = S.secOpen || {};
  root.querySelectorAll("details[data-keep]").forEach((d) => {
    if (d.dataset.keep in S.secOpen) d.open = S.secOpen[d.dataset.keep];
    d.querySelector("summary").addEventListener("click", () => { S.secOpen[d.dataset.keep] = !d.open; });
    d.addEventListener("toggle", () => { if (d.open) S.charts.forEach((c) => { if (d.contains(c.getDom())) c.resize(); }); });   // drawn while folded: no width yet
  });
}
/* 0.124.0: storage plan or controller C – before, only in Home Assistant's configuration tab */
function controlHTML(C) {
  if (!C) return "";
  if (C.error) return secErr(C);
  const ask = { active: tr("Den Speicherplan die Heizung steuern lassen?"), shadow: tr("Regler C die Heizung steuern lassen? Das Heizen richtet sich dann nicht mehr nach Strompreis und PV-Strom."),
    off: tr("Regler C steuern lassen und den Speicherplan ganz ausschalten? Seine Anzeigen und die Ersparnis bleiben dann leer.") };
  const row = (m) => `<div class="choice"><div><b>${esc(m.label)}</b>${m.key === C.mode ? ` <span class="pill ok">${tr("aktiv")}</span>` : ""}<div class="sub">${esc(m.text)}</div></div>
    <div>${m.key === C.mode ? "" : actionBtn("control_mode", tr("Umschalten"), { body: { mode: m.key }, reload: true, confirm: ask[m.key] })}</div></div>`;
  return `<div class="card" id="control"><h3>${tr("Wer steuert die Heizung?")}</h3>
    ${C.sending ? "" : `<p class="msgbox info">${tr("FloorTwin rechnet gerade nur mit und sendet nichts (Schattenbetrieb). Die Auswahl gilt, sobald du es aktiv schaltest.")}</p>`}
    ${C.modes.map(row).join("")}
    <div><span class="act-msg sub"></span></div>${actionNote()}
    <p class="sub">${esc(C.values)}</p></div>`;
}
function renderSettings(root) {
  const D = S.settings || {}, W = D.wizard || {}, I = D.import || {};
  const ing = S.meta && S.meta.ingress;
  // 0.113.1: the settings come first; what is needed once stands below, collapsed. While the setup is not finished it leads.
  const fresh = !!((D.setup || {}).counts || {}).bad || W.has_fitted === false;
  const setup = D.setup && D.setup.error ? secErr(D.setup) : setupHTML(D.setup, ing);
  const house = W.error ? secErr(W) : secCard("house", tr("Einrichtung – Startwerte aus den Hausdaten"), W.has_fitted === false, `
      <p class="sub">${tr("Aus wenigen Hausdaten errechnet FloorTwin die ersten Modellparameter. Der nächtliche Fit verbessert sie danach aus den Messwerten – die Startwerte müssen nur ungefähr stimmen.")}</p>
      ${wzFormHTML(W)}
      <div id="wzprev" class="mt">${wzPreviewHTML(S.wzPrev)}</div>
      <p class="sub mt">${W.has_fitted ? tr("Es gibt bereits gefittete Werte. „Übernehmen“ schreibt die Startwerte in die Konfiguration und stellt <code>two_node_params_source</code> auf <code>auto</code>: FloorTwin rechnet weiter mit dem Fit, die Startwerte wirken erst, wenn du auf <code>config</code> umstellst oder der Fit zurückgesetzt wird.") : tr("„Übernehmen“ schreibt die Startwerte und stellt <code>two_node_params_source</code> auf <code>auto</code>: sobald der nächtliche Fit gelaufen ist, rechnet FloorTwin mit den gelernten Werten.")}</p>
      ${ing ? `<div>${actionBtn("wizard_apply", tr("Übernehmen"), { primary: true, reload: true, confirm: tr("Die Startwerte in die Add-on-Optionen schreiben?") })} <span class="act-msg sub"></span></div>` : ingOnly()}`);
  const expert = !isExpert() ? expertHint(tr("Die Experteneinstellungen (alle weiteren Optionen) zeigt die Ansicht Experte.")) : D.expert && D.expert.error ? secErr(D.expert) : expertHTML(D.expert, ing);
  root.innerHTML = `${dirtyNote()}
    ${controlHTML(D.control)}
    ${(S.backup || {}).fresh ? backupHTML() : ""}
    ${D.guide && D.guide.error ? secErr(D.guide) : guideHTML(D.guide, ing)}
    ${fresh ? setup + house + expert : expert + setup + house}
    ${I.error ? secErr(I) : importHTML(I, ing)}
    <div class="card mt"><h3>${tr("Heizkreise")}</h3><p class="sub">${tr("Räume, Heizkreise, Verteiler, neue Ablesungen und gesperrte Nächte bearbeitest du auf der Seite")} <a href="#/heizkreise">${tr("Heizkreise")}</a>.</p></div>`;
  wireActions(root);
  wireForms(root);
  wireDiscard();
  wireExpertHint(root);
  wireBackup();
  wireKeep(root);
  const form = $("#wzform");
  if (form) {
  form.addEventListener("input", () => { S.wz = wzValues(); clearTimeout(wzT); wzT = setTimeout(wzRefresh, 400); });
  form.addEventListener("change", () => { S.wz = wzValues(); clearTimeout(wzT); wzT = setTimeout(wzRefresh, 50); });
  if (S.wzPrev) drawWz(S.wzPrev); else wzRefresh();
  }
  const up = $("#impup");
  if (up) up.addEventListener("click", () => { const f = $("#impfile").files; if (f.length) uploadFiles("import", Array.from(f), $("#impmsg")); });
  wireSetup(root);
  wireAreas(root);
  wireGuide(root);
  wireExpert(root);
  const mel = $("#imp-months");
  if (mel) {
    const M = I.manifest.months, cols = { "Heiztage": css("--heat"), "Kühltage": css("--room"), "neutral": css("--mu") };
    chart(mel).setOption({ animation: false, legend: legendOpt(), tooltip: tip({ valueFormatter: (v) => String(v) }), grid: { left: 34, right: 10, top: 30, bottom: 24 },
      xAxis: { type: "category", data: M.months, axisLabel: { color: css("--mu") } }, yAxis: axisY({ axisLabel: { color: css("--mu") } }),
      series: M.series.map((x) => ({ name: x.name, type: "bar", stack: "d", data: x.values, itemStyle: { color: cols[x.name] } })) });
  }
}

/* ------------------------------------------------------------------ Heizkreise bearbeiten (0.67.0) */
function balCols(E) {
  return {
    rooms: [{ k: N_("Raum") }, { k: N_("Fühler") }, { k: N_("Rolle"), t: "sel", opts: E.roles.map((r) => [r, tr(r)]), def: "regeln" }, { k: N_("Fläche m²"), t: "num" }, { k: N_("Ziel-Offset K"), t: "num", def: 0 }, { k: N_("Gewicht"), t: "num", def: 1 }],
    dists: [{ k: N_("Verteiler") }, { k: N_("Vorlauffühler") }],
    circuits: [{ k: N_("Kreis") }, { k: N_("Raum") }, { k: N_("Verteiler") }, { k: N_("Rücklauffühler") }, { k: N_("Länge m"), t: "num" }, { k: N_("Durchfluss l/min"), t: "num" }, { k: N_("voll offen"), t: "bool" }, { k: N_("min l/min"), t: "num", def: 0.3 }, { k: N_("max l/min"), t: "num", def: 3 }],
  };
}
const READ_COLS = [{ k: N_("Kreis"), ro: true }, { k: N_("Raum"), ro: true }, { k: N_("bisher"), ro: true }, { k: N_("verstellt"), t: "bool" }, { k: N_("abgelesen"), t: "num" }, { k: N_("voll offen"), t: "bool" }];
const LOCK_COLS = [{ k: "night", label: tr("Nacht"), ro: true }, { k: "validText", label: tr("gültig"), ro: true }, { k: "reason", label: tr("Grund"), ro: true }, { k: "locked", label: tr("sperren"), t: "bool" }, { k: "note", label: tr("Notiz") }];
COLLECT.balance_reading = () => ({ rows: readTable("balread", READ_COLS), all_read: !!($("#balallread") || {}).checked, note: ($("#balnote") || {}).value || "" });
COLLECT.balance_lock = () => ({ locks: readTable("ballock", LOCK_COLS).map((r, i) => ({ night: S.circuits.nights[i].night, locked: r.locked, note: r.note })) });
COLLECT.balance_setup = () => {
  const E = S.circuits.edit, cols = balCols(E);
  const set = {};
  document.querySelectorAll("#balset [data-set]").forEach((el) => { set[el.dataset.set] = el.value; });
  const since = $("#balsince");
  return { rooms: readTable("balrooms", cols.rooms), dists: readTable("baldists", cols.dists), circuits: readTable("balcircuits", cols.circuits), settings: set, since: since ? since.value : "" };
};
function balanceSetupHTML(E, open) {
  const cols = balCols(E), st = E.settings;
  const since = new Date(Date.now() - E.backfill_days * 864e5).toISOString().slice(0, 10);
  const inp = (k, label, v) => `<label><span>${label}</span><input class="in" data-set="${k}" value="${esc(v == null ? "" : decMark(v))}"></label>`;
  return `<details class="mt"${open ? " open" : ""}><summary><b>${tr("Einrichtung: Räume, Heizkreise, Verteiler, Pumpe")}</b></summary>
    <p class="sub">${tr("Rollen:")} <b>${tr("regeln")}</b> ${tr("= auf Ziel abgleichen ·")} <b>${tr("niedrige Priorität")}</b> ${tr("= nur etwas wärmer, wenn Durchfluss übrig ist ·")} <b>${tr("ignorieren")}</b> ${tr("= Durchfluss bleibt ·")} <b>${tr("passiv")}</b> ${tr("= kein eigener Kreis, nur beobachten.")} <b>${tr("voll offen")}</b> ${tr("hakst du selbst an – diese Kreise werden nie erhöht.")}</p>
    <p>${tr("CSV laden (Abschnitte [Räume], [Verteiler], [Heizkreise], [Einstellungen] – oder nur eine Heizkreisliste):")} <input type="file" id="balcsv" accept=".csv,.txt"> <span class="sub" id="balcsvmsg"></span> · <a class="btn sm" href="./api/balance/setup.csv" download>${tr("Als CSV herunterladen")}</a></p>
    <h4>${tr("Räume")}</h4>${editTable("balrooms", cols.rooms, E.rooms, true)}
    <h4 class="mt">${tr("Verteiler")}</h4>${editTable("baldists", cols.dists, E.dists, true)}
    <h4 class="mt">${tr("Heizkreise")} <span class="sub">${tr("(Raum und Verteiler genau wie oben geschrieben)")}</span></h4>${editTable("balcircuits", cols.circuits, E.circuits, true)}
    <div class="wzgrid mt" id="balset">${inp("pump_speed_pct", tr("Pumpe jetzt %"), st.pump_speed_pct)}${inp("pump_speed_max_pct", tr("Pumpe max. %"), st.pump_speed_max_pct)}${inp("pump_flow_gain", tr("gemessener Zuwachs bei max. (z. B. 1,10; 0 = schätzen)"), st.pump_flow_gain)}${inp("night_start", tr("Nacht von"), st.night_start)}${inp("night_end", tr("Nacht bis"), st.night_end)}
      ${E.first ? `<label><span>${tr("Diese Durchflüsse gelten seit")}</span><input class="in" type="date" id="balsince" value="${since}"></label>` : ""}</div>
    <div class="mt">${actionBtn("balance_setup", tr("Einrichtung speichern"), { primary: true, reload: true })} <span class="act-msg sub"></span></div></details>`;
}
function balanceEditHTML(C) {
  const E = C.edit;
  if (!S.meta || !S.meta.ingress) return `<div class="card mt"><h3>${tr("Bearbeiten")}</h3>${ingOnly()}</div>`;
  const parts = [];
  if (C.configured) {
    parts.push(`<details class="mt"${C.recommendation && !C.recommendation.balanced ? " open" : ""}><summary><b>${tr("Ventile eingestellt? Neue Ablesung übernehmen")}</b></summary>
      ${editTable("balread", READ_COLS, E.reading)}
      <label class="cb"><input type="checkbox" id="balallread"> ${tr("Alle Kreise nach dem Einstellen neu abgelesen (auch die nicht verstellten) – daraus lernt FloorTwin die Kopplung der Kreise")}</label>
      <label class="cb">${tr("Notiz (optional)")} <input class="in" id="balnote"></label>
      <div>${actionBtn("balance_reading", tr("Übernommen – neuer Stand"), { primary: true, reload: true, confirm: tr("Diese Ablesung als neuen Stand speichern?") })} <span class="act-msg sub"></span></div></details>`);
    const g = E.goals.find((x) => x.key === E.goal) || E.goals[0];
    parts.push(`<div class="mt"><b>${tr("Ziel des Abgleichs")}</b><div>${E.goals.map((x) => actionBtn("balance_goal", x.label, { body: { goal: x.key }, primary: x.key === E.goal, disabled: x.key === E.goal, reload: true })).join(" ")} <span class="act-msg sub"></span></div><p class="sub">${esc(g.help)}</p></div>`);
    if (C.nights.length) {
      const rows = C.nights.map((n) => ({ night: n.night, validText: n.valid ? "✔" : "✘", reason: n.reason, locked: n.locked, note: n.note }));
      parts.push(`<details class="mt"><summary><b>${tr("Nächte sperren")}</b> <span class="sub">${tr("(z. B. Besuch, offenes Fenster)")}</span></summary>${editTable("ballock", LOCK_COLS, rows)}
        <p class="sub">${tr("Gesperrte Nächte bleiben in der Liste und im Export, zählen aber nicht für Mittelwerte und Empfehlung.")}</p>
        <div>${actionBtn("balance_lock", tr("Sperren übernehmen"), { reload: true })} <span class="act-msg sub"></span></div></details>`);
    }
  }
  parts.push(balanceSetupHTML(E, !C.configured));
  return `<div class="card mt form"><h3>${tr("Bearbeiten")}</h3>${parts.join("")}</div>`;
}
function wireBalanceEdit(root) {
  const E = S.circuits && S.circuits.edit;
  if (!E) return;
  const cols = balCols(E);
  wireForms(root, { balrooms: cols.rooms, baldists: cols.dists, balcircuits: cols.circuits });
  wireDiscard();
  const fill = $("#baltest");
  if (fill) fill.addEventListener("click", () => {
    const by = {};
    S.circuits.compare.test.circuits.forEach((c) => { by[c.circuit] = c.new; });
    const rows = E.reading.map((r) => ({ ...r, verstellt: r.Kreis in by, abgelesen: r.Kreis in by ? by[r.Kreis] : r.bisher }));
    const old = document.getElementById("balread"), tmp = document.createElement("div");
    tmp.innerHTML = editTable("balread", READ_COLS, rows);
    old.replaceWith(tmp.querySelector("#balread"));
    const det = document.getElementById("balread").closest("details");
    det.open = true;
    S.dirty = true; showDirty();
    det.scrollIntoView({ behavior: "smooth", block: "start" });
  });
  root.addEventListener("change", async (e) => {
    if (e.target.id !== "balcsv") return;
    const file = e.target.files[0];
    if (!file) return;
    let j;
    try {
      const r = await fetch("./api/balance/parse-csv", { method: "POST", headers: { "Content-Type": "text/csv" }, body: await file.text() });
      j = await r.json();
      if (!r.ok) j = { ok: false, message: j.detail || `${tr("Fehler")} ${r.status}` };
    } catch (err) { j = { ok: false, message: err.message }; }
    if (j.ok) {
      ["rooms", "dists", "circuits"].forEach((k) => { if (j[k]) E[k] = j[k]; });
      Object.assign(E.settings, j.settings || {});
      const det = e.target.closest("details");
      const tmp = document.createElement("div");
      tmp.innerHTML = balanceSetupHTML(E, true);
      const fresh = tmp.firstElementChild;
      det.replaceWith(fresh);
      wireActions(fresh);
      if (j.settings && j.settings.since && $("#balsince")) $("#balsince").value = j.settings.since;
      S.dirty = true; showDirty();
    }
    const out = $("#balcsvmsg");
    if (out) { out.textContent = j.message || ""; out.classList.toggle("err", !j.ok); }
  });
}


/* ------------------------------------------------------------------ main loop */
let timer = null, liveTimer = null;
async function show() {
  if (!S.meta) { try { S.meta = await getJSON("./api/meta"); } catch (e) { /* shown below */ } }
  const page = currentPage();
  renderNav(page);
  const was = S.dirty, root = $("#page");
  try {
    await load(Array.from(new Set(["now"].concat(page.needs || [], isExpert() ? page.expertNeeds || [] : []))));
  } catch (e) {
    root.innerHTML = `<div class="card"><h3>${tr("Keine Verbindung")}</h3><p class="sub">${esc(e.message)}</p></div>`;
    return;
  }
  if (S.dirty && !was) return;                           // 0.128.0: edited while the refresh was loading – keep it
  renderHeader();
  disposeCharts();
  page.render(root);
  if (S.flash) {
    root.insertAdjacentHTML("afterbegin", `<p class="msgbox success">${esc(S.flash)}</p>`);
    S.flash = null;
  }
}
/* 0.120.0: the values of now every 15 s; lists and charts follow with the full refresh every minute */
async function liveTick() {
  if (document.hidden || busy()) return;
  try { await load(["now"]); } catch (e) { return; }             // the full refresh reports it
  renderHeader();
  const cards = $("#ovcards");
  if (!cards || !S.now || !S.now.available) return;
  drawFlow();
  cards.innerHTML = overviewCards();
}
function schedule() {
  clearInterval(timer);
  clearInterval(liveTimer);
  liveTimer = setInterval(liveTick, LIVE_MS);
  timer = setInterval(() => { if (!document.hidden && !busy()) show(); }, REFRESH_MS);
}
window.addEventListener("hashchange", () => { S.dirty = false; stoClear(); show(); schedule(); });
let resizeT = null;
// 0.67.0: never re-render while a form is edited (the phone keyboard also fires resize)
window.addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(() => { if (!busy()) show(); }, 250); });
document.addEventListener("visibilitychange", () => { if (!document.hidden && !busy()) show(); });
S.hours = storedHours();
S.level = readLevel();
renderLevel();
show();
schedule();
