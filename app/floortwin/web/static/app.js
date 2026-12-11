/* FloorTwin web dashboard (0.63.0). Plain JS, no build step.
 * Pages: Übersicht (energy flow, plan strip, "Warum?", cards), Plan (shared time axis),
 * Verlauf and Wärmepumpe (0.64.0), Heizkreise and Warmwasser (0.65.0, first buttons),
 * Modell & Fit (control-loop diagram; 0.66.0: nightly fit, window comparison, log evaluation, export).
 * Other pages link to the old dashboard for now.
 * All URLs are relative so the page works behind Home Assistant ingress. */
"use strict";

const PAGES = [
  { id: "uebersicht", label: "Übersicht", render: renderOverview, needs: ["now", "why", "timeline"] },
  { id: "plan", label: "Plan", render: renderPlan, needs: ["now", "timeline"] },
  { id: "verlauf", label: "Verlauf", render: renderHistory, needs: ["history"] },
  { id: "waermepumpe", label: "Wärmepumpe", render: renderHeatPump, needs: ["hp", "freqlimit", "defrost"] },
  { id: "heizkreise", label: "Heizkreise", render: renderCircuits, needs: ["circuits"] },
  { id: "warmwasser", label: "Warmwasser", render: renderDhw, needs: ["dhw"] },
  { id: "modell", label: "Modell & Fit", render: renderLoop, needs: ["loop", "why", "timeline", "fit"] },
  { id: "einstellungen", label: "Einstellungen", legacy: "Einrichtung / Datenimport" },
];
const REFRESH_MS = 60000;
const S = { meta: null, now: null, why: null, timeline: null, loop: null, history: null, hp: null, freqlimit: null, defrost: null, dhw: null, circuits: null, fit: null, evalRes: null, evalDays: 7, expDays: 7, charts: [], sel: "gm", hours: 24 };

/* ------------------------------------------------------------------ helpers */
const $ = (sel) => document.querySelector(sel);
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fmt(v, d = 1) {
  if (v == null || v === "" || isNaN(Number(v))) return "–";
  return Number(v).toFixed(d).replace(".", ",").replace(/^-/, "−");
}
function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
function hh(t) { const d = new Date(t); return String(d.getHours()).padStart(2, "0"); }
function hhmm(t) {
  const d = new Date(t);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}
function dayTime(t) {
  const d = new Date(t);
  return `${String(d.getDate()).padStart(2, "0")}.${String(d.getMonth() + 1).padStart(2, "0")}. ${hhmm(t)}`;
}
async function getJSON(path) {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}
function disposeCharts() { S.charts.forEach((c) => c.dispose()); S.charts = []; }
function chart(el) { const c = echarts.init(el, null, { renderer: "svg" }); S.charts.push(c); return c; }
function width(el, fallback = 600) { return Math.max(260, Math.floor((el && el.clientWidth) || fallback)); }

/* ------------------------------------------------------------------ data */
async function load(keys) {
  const map = { now: "./api/now", why: "./api/why", timeline: "./api/timeline?hours=24", loop: "./api/loop",
    history: `./api/history?hours=${S.hours}`, freqlimit: `./api/freqlimit?hours=${S.hours}`, hp: "./api/hp", defrost: "./api/defrost",
    dhw: "./api/dhw?hours=48", circuits: "./api/circuits", fit: "./api/fit" };
  const tasks = keys.map(async (k) => { S[k] = await getJSON(map[k]); });
  if (!S.meta) tasks.push(getJSON("./api/meta").then((m) => { S.meta = m; }));
  await Promise.all(tasks);
}

/* ------------------------------------------------------------------ header + nav */
const MODE = { active: ["aktiv", "ok"], shadow: ["Schatten", "warn"], off: ["aus", "bad"] };
const SOURCE = { storage: "Speicherplan", C: "Regler C", fallback: "Heizkurve", floortwin: "Regler C" };
function renderHeader() {
  const n = S.now || {};
  const m = MODE[n.mode] || [n.mode || "–", ""];
  const mode = $("#st-mode");
  mode.textContent = n.blocking ? "Sperre" : m[0];
  mode.className = "pill " + (n.blocking ? "warn" : m[1]);
  const src = $("#st-source");
  src.hidden = !n.source;
  src.textContent = SOURCE[n.source] || n.source || "";
  $("#st-time").textContent = n.ts ? dayTime(n.ts) : "keine Daten";
  $("#legacy-link").hidden = !(S.meta && S.meta.ingress);
  $("#st-fire").hidden = !(n.fire && n.fire.burning);
}
function currentPage() {
  const id = (location.hash || "").replace(/^#\/?/, "");
  return PAGES.find((p) => p.id === id) || PAGES[0];
}
function renderNav(active) {
  $("#nav").innerHTML = PAGES.map((p) => `<a href="#/${p.id}" class="${p.id === active.id ? "on" : ""}">${esc(p.label)}</a>`).join("");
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
function legacyHint(what) {
  const ing = S.meta && S.meta.ingress;
  return ing
    ? `<a class="btn" href="./legacy/">${esc(what)} im alten Dashboard öffnen</a>`
    : '<p class="sub">Das alte Dashboard ist nur über Home Assistant (Seitenleiste „FloorTwin“) erreichbar.</p>';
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
  const pvSub = pvNext && pvNext > 0.05 ? `Überschuss ${fmt(pvNext, 1)} kW` : "kein Überschuss";
  const running = n.heat_kw != null && n.heat_kw > 0.1;
  const narrow = W < 520;
  const hpSub = running ? (narrow ? `COP ${fmt(n.cop, 2)}` : `COP ${fmt(n.cop, 2)} · GM ${fmt(n.gm, 0)}`) : `steht · GM ${fmt(n.gm, 0)}`;
  const hpVal = running ? `${n.hz != null ? n.hz : "–"} Hz` : "aus";
  const arrowCol = running ? c.heat : c.mu;
  let s = `<svg viewBox="0 0 ${W} ${h}" width="100%"><defs><marker id="ar" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="${arrowCol}"/></marker></defs>`;
  s += box(10, 14, bw, 72, "Außen", `${fmt(n.outdoor)} °C`, outSub, c.plan);
  s += box(W - bw - 10, 14, bw, 72, "PV", `${fmt(n.pv_kw, 2)} kW`, pvSub, c.warn);
  s += box(10, 120, bw, 76, n.dhw_running ? "Wärmepumpe · Warmwasser" : "Wärmepumpe", hpVal, hpSub, c.heat);
  s += box(W - bw - 10, 120, bw, 76, "Estrich", `${fmt(n.screed)} °C`, `Soll ${fmt(n.slab_target)}`, c.heat);
  s += box(W / 2 - bw / 2, 214, bw, 76, "Raum", `${fmt(n.room, 2)} °C`, `Ziel ${fmt(n.target)}`, c.room);
  s += `<path d="M${10 + bw + 6},158 L${W - bw - 18},158" stroke="${arrowCol}" stroke-width="3" marker-end="url(#ar)"/>`;
  s += `<text x="${W / 2}" y="${narrow ? 130 : 180}" fill="${c.heat2}" font-size="13" text-anchor="middle" font-weight="600">${fmt(n.heat_kw)} kW</text>`;
  s += `<text x="${W / 2}" y="${narrow ? 146 : 196}" fill="${c.heat2}" font-size="11" text-anchor="middle">VL ${fmt(n.outlet)} °C</text>`;
  s += `<path d="M${W - bw / 2 - 10},198 C${W - bw / 2 - 10},240 ${W / 2 + bw / 2 + 40},252 ${W / 2 + bw / 2 + 6},252" fill="none" stroke="${c.heat}" stroke-width="2.4" marker-end="url(#ar)"/>`;
  s += `<path d="M${10 + bw / 2},88 L${10 + bw / 2},116" stroke="${c.plan}" stroke-width="1.6" stroke-dasharray="3 3"/>`;
  if (fire) {
    const fc = css("--fire");
    const sub = fire.burning ? `${fmt(fire.temp, 0)} °C · seit ${fmt(fire.age_h)} h` : `glüht nach · ${fmt(fire.temp, 0)} °C`;
    s += box(W / 2 - bw / 2, 318, bw, 76, fire.burning ? "Kamin" : "Kamin (Glut)", `${fmt(fire.kw)} kW`, sub, fc);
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

function stripSVG(W) {
  const plan = (S.timeline && S.timeline.plan) || [];
  if (!plan.length) return '<p class="sub">Kein Speicherplan (Speicherplan aus oder noch nicht gerechnet).</p>';
  const cls = priceClass(plan);
  const col = { cheap: css("--cheap"), exp: css("--exp"), mid: css("--price"), none: css("--line") };
  const maxH = Math.max(5.5, ...plan.map((p) => (p.heat || 0) + (p.dhw || 0) + (p.fire || 0)));
  const w = (W - 4) / plan.length;
  let s = `<svg viewBox="0 0 ${W} 66" width="100%">`;
  plan.forEach((p, i) => {
    const x = 2 + i * w, hgt = 6 + ((p.heat || 0) / maxH) * 30;
    s += `<rect x="${x.toFixed(1)}" y="4" width="${(w - 2).toFixed(1)}" height="12" rx="3" fill="${col[cls(p.price)]}" opacity=".85"><title>${hhmm(p.t)} · ${fmt(p.price, 1)} ct/kWh</title></rect>`;
    s += `<rect x="${x.toFixed(1)}" y="${(52 - hgt).toFixed(1)}" width="${(w - 2).toFixed(1)}" height="${hgt.toFixed(1)}" rx="2" fill="${css("--heat")}" opacity="${(p.heat || 0) > 0.05 ? 0.9 : 0.15}"><title>${hhmm(p.t)} · ${fmt(p.heat, 1)} kW</title></rect>`;
    if ((p.dhw || 0) > 0.01) {
      const dh = ((p.dhw || 0) / maxH) * 30, y0 = 52 - hgt - dh;
      s += `<rect x="${x.toFixed(1)}" y="${y0.toFixed(1)}" width="${(w - 2).toFixed(1)}" height="${dh.toFixed(1)}" rx="2" fill="${css("--dhw")}"><title>${hhmm(p.t)} · Warmwasser ${fmt(p.dhw, 1)} kW (${fmt((p.dhw_occ || 0) * 60, 0)} min)</title></rect>`;
    }
    if ((p.fire || 0) > 0.01) {
      const fh = ((p.fire || 0) / maxH) * 30, top = 52 - hgt - ((p.dhw || 0) / maxH) * 30 - fh;
      s += `<rect x="${x.toFixed(1)}" y="${top.toFixed(1)}" width="${(w - 2).toFixed(1)}" height="${fh.toFixed(1)}" rx="2" fill="${css("--fire")}"><title>${hhmm(p.t)} · Kamin ${fmt(p.fire, 1)} kW</title></rect>`;
    }
    if (i % 6 === 0) s += `<text x="${x.toFixed(1)}" y="64" fill="${css("--mu")}" font-size="10">${hh(p.t)}h</text>`;
  });
  return s + "</svg>";
}

const DHW_STATUS = { running: "lädt gerade", go: "Go aktiv – wartet auf den Start", planned: "geplant", no_demand: "kein Bedarf" };
const DHW_REASON = { mandatory_open: "Pflichtladung offen", extra_top_low: "Extra-Ladung (oben zu kalt)", extra_predicted: "Extra-Ladung absehbar",
  tank_warm: "Speicher warm genug", done: "Pflichtladung erledigt", manual_requested: "weitere Ladung angefordert" };

function dhwWhen() {
  const w = S.timeline && S.timeline.dhw_window;
  return w ? ` · geplant ${hhmm(w.start)}–${hhmm(w.end)}` : "";
}

function hasFire() {
  const tl = S.timeline || {};
  return (S.now && S.now.fire && S.now.fire.active) || (tl.plan || []).some((p) => (p.fire || 0) > 0.01)
    || (tl.history || []).some((r) => (r.fire || 0) > 0.05);
}
function fireLegend() { return hasFire() ? `<span><i style="background:${css("--fire")}"></i>Kamin</span>` : ""; }

function renderOverview(root) {
  const n = S.now;
  if (!n || !n.available) {
    root.innerHTML = `<div class="card"><h3>Noch keine Daten</h3><p class="sub">Der erste Regelzyklus läuft in wenigen Minuten. Bei einer Neuinstallation hilft die Seite „Einrichtung“ im alten Dashboard.</p>${legacyHint("Einrichtung")}</div>`;
    return;
  }
  const hist = (S.timeline && S.timeline.history) || [];
  const diff = n.room != null && n.target != null ? n.room - n.target : null;
  const roomState = diff == null ? "" : Math.abs(diff) <= 0.2 ? "im Band" : diff > 0 ? "zu warm" : "zu kalt";
  const when = dhwWhen();
  const dhwSub = [when && n.dhw_status === "planned" ? null : DHW_STATUS[n.dhw_status] || n.dhw_status, DHW_REASON[n.dhw_reason] || n.dhw_reason]
    .filter(Boolean).join(" · ") + when;
  const c = (k, v, sub, extra = "") => `<div class="card"><div class="k">${k}</div><div class="v">${v}</div><div class="sub">${sub}</div>${extra}</div>`;
  const cards = [
    c("Raum", `${fmt(n.room, 2)} <small>°C</small>`, `Ziel ${fmt(n.target)} · ${roomState}`, sparkSVG(hist.map((r) => r.room), css("--room"))),
    c("Wärmepumpe", `${n.hz != null ? n.hz : "–"} <small>Hz${n.cap_hz != null ? " / " + n.cap_hz : ""}</small>`,
      `${fmt(n.heat_kw)} kW · ${n.defrost_today != null ? n.defrost_today : "–"} Abtauungen heute`, sparkSVG(hist.map((r) => r.hz), css("--heat"))),
    c("Warmwasser", `${fmt(n.dhw_temp)} <small>°C</small>`, esc(dhwSub || "–") + (n.dhw_charges != null ? ` · heute ${n.dhw_charges}×` : "")),
    ...(n.fire && n.fire.burning ? [c("Kamin", `${fmt(n.fire.kw)} <small>kW</small>`,
      `${fmt(n.fire.temp, 0)} °C · seit ${fmt(n.fire.age_h)} h` + (n.fire.remaining_kwh != null ? ` · noch ≈ ${fmt(n.fire.remaining_kwh)} kWh in ${fmt(n.fire.remaining_h)} h` : ""),
      sparkSVG(hist.map((r) => r.fire), css("--fire")))] : []),
    n.savings_eur != null
      ? c("Plan · 24 h", `${fmt(n.savings_eur, 2)} <small>€ gespart</small>`, `${fmt(n.plan_cost_eur, 2)} € statt ${fmt(n.baseline_cost_eur, 2)} €`)
      : c("Plan", "–", "kein Speicherplan"),
  ];
  root.innerHTML = `
    <div class="grid g-main">
      <div class="card"><h3>Energiefluss jetzt</h3><div id="flow"></div></div>
      <div class="card"><h3>Heute geplant</h3><div id="strip"></div>
        <div class="legend"><span><i style="background:${css("--cheap")}"></i>günstig</span><span><i style="background:${css("--price")}"></i>mittel</span><span><i style="background:${css("--exp")}"></i>teuer</span><span><i style="background:${css("--heat")}"></i>Heizen</span><span><i style="background:${css("--dhw")}"></i>Warmwasser</span>${fireLegend()}</div>
        <h3 class="mt">Warum macht der Regler das?</h3>${whyHTML(S.why && S.why.items)}
      </div>
    </div>
    <div class="grid g-cards mt">${cards.join("")}</div>`;
  const flow = $("#flow"), strip = $("#strip");
  flow.innerHTML = flowSVG(Math.min(width(flow), 680));
  strip.innerHTML = stripSVG(Math.min(width(strip), 640));
}

/* ------------------------------------------------------------------ Plan (shared time axis) */
function nowMs() { return S.now && S.now.ts ? new Date(S.now.ts).getTime() : Date.now(); }

function renderPlan(root) {
  const tl = S.timeline || { history: [], plan: [] };
  const hist = tl.history || [], plan = tl.plan || [];
  if (!hist.length && !plan.length) {
    root.innerHTML = '<div class="card"><h3>Noch keine Daten</h3></div>';
    return;
  }
  root.innerHTML = `
    <div class="card"><h3>24 h zurück · 24 h Plan</h3><div id="tl" class="chart" style="height:560px"></div>
      <div class="legend"><span><i style="background:${css("--room")}"></i>Raum (gestrichelt = Plan)</span><span><i style="background:${css("--mu")}"></i>ohne Speicher</span>
      <span><i style="background:${css("--heat")}"></i>Wärme</span><span><i style="background:${css("--dhw")}"></i>Warmwasser</span>${fireLegend()}<span><i style="background:${css("--cheap")}"></i>günstig</span><span><i style="background:${css("--price")}"></i>mittel</span><span><i style="background:${css("--exp")}"></i>teuer</span></div></div>
    <div class="card mt"><h3>Plan je Stunde</h3><div id="ptab" class="scroll"></div></div>`;
  const el = $("#tl");
  if (window.innerWidth < 760) el.style.height = "520px";
  const c = chart(el);
  c.setOption(timelineOption(hist, plan, tl));
  $("#ptab").innerHTML = planTable(plan, tl.costs || {});
}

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
  const xMax = plan.length ? new Date(plan[plan.length - 1].t).getTime() + HOUR : now + 24 * HOUR;
  const xAxis = grids.map((g, i) => ({
    type: "time", gridIndex: i, min: xMin, max: xMax, axisLine: { lineStyle: { color: line } },
    axisLabel: { show: i === 2, color: mu, formatter: (v) => `${hh(v)}h` }, splitLine: { show: false }, axisTick: { show: false },
  }));
  const yAxis = [
    { gridIndex: 0, scale: true, axisLabel: { color: mu, formatter: (v) => fmt(v, 1) }, splitLine: { lineStyle: { color: line, type: "dashed" } } },
    { gridIndex: 1, min: 0, axisLabel: { color: mu }, splitLine: { lineStyle: { color: line, type: "dashed" } } },
    { gridIndex: 2, scale: true, axisLabel: { color: mu }, splitLine: { show: false } },
  ];
  const nowLine = { symbol: "none", silent: true, label: { show: false }, lineStyle: { color: mu, type: "solid", width: 1 }, data: [{ xAxis: now }] };
  const roomPlan = [[now, hist.length ? hist[hist.length - 1].room : null]].concat(plan.map((p) => [new Date(p.t).getTime() + HOUR, p.room]));
  const basePlan = [[now, hist.length ? hist[hist.length - 1].room : null]].concat(plan.map((p) => [new Date(p.t).getTime() + HOUR, p.base_room]));
  const series = [
    { name: "Raum", type: "line", xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, data: hist.map((r) => [r.t, r.room]),
      lineStyle: { color: css("--room"), width: 2 }, itemStyle: { color: css("--room") },
      markLine: nowLine,
      markArea: target != null ? { silent: true, itemStyle: { color: css("--room"), opacity: 0.08 },
        data: [[{ yAxis: target - (band.below_k || 0) }, { yAxis: target + (band.above_k || 0) }]] } : undefined },
    { name: "Raum Plan", type: "line", xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, data: roomPlan,
      lineStyle: { color: css("--room"), width: 2, type: [6, 4] }, itemStyle: { color: css("--room") } },
    { name: "ohne Speicher", type: "line", xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, data: basePlan,
      lineStyle: { color: mu, width: 1.2, type: [3, 3] }, itemStyle: { color: mu } },
    { name: "Wärme", type: "line", xAxisIndex: 1, yAxisIndex: 1, showSymbol: false, stack: "hist", data: hist.map((r) => [r.t, r.heat]),
      lineStyle: { color: css("--heat"), width: 1 }, areaStyle: { color: css("--heat"), opacity: 0.55 }, itemStyle: { color: css("--heat") }, markLine: nowLine },
    ...(hist.some((r) => (r.fire || 0) > 0.05) ? [{ name: "Kamin", type: "line", xAxisIndex: 1, yAxisIndex: 1, showSymbol: false, stack: "hist",
      data: hist.map((r) => [r.t, r.fire || 0]), lineStyle: { width: 0 }, areaStyle: { color: css("--fire"), opacity: 0.6 }, itemStyle: { color: css("--fire") } }] : []),
    { name: "Wärme Plan", type: "bar", xAxisIndex: 1, yAxisIndex: 1, barWidth: "70%", stack: "plan", data: plan.map((p) => [new Date(p.t).getTime() + HOUR / 2, p.heat]),
      itemStyle: { color: css("--heat"), opacity: 0.9 },
      markArea: { silent: true, itemStyle: { color: css("--dhw"), opacity: 0.14 }, label: { color: css("--dhw"), fontSize: 10, position: "insideTop" }, data: dhwAreas(hist, tl.dhw_window) } },
    { name: "Warmwasser Plan", type: "bar", xAxisIndex: 1, yAxisIndex: 1, barWidth: "70%", stack: "plan",
      data: plan.map((p) => [new Date(p.t).getTime() + HOUR / 2, (p.dhw || 0) > 0.01 ? p.dhw : null]), itemStyle: { color: css("--dhw"), borderRadius: [2, 2, 0, 0] } },
    ...(plan.some((p) => (p.fire || 0) > 0.01) ? [{ name: "Kamin erwartet", type: "bar", xAxisIndex: 1, yAxisIndex: 1, barWidth: "70%", stack: "plan",
      data: plan.map((p) => [new Date(p.t).getTime() + HOUR / 2, (p.fire || 0) > 0.01 ? p.fire : null]), itemStyle: { color: css("--fire"), borderRadius: [2, 2, 0, 0] } }] : []),
    { name: "Wärme ohne Speicher", type: "line", xAxisIndex: 1, yAxisIndex: 1, showSymbol: false, step: "middle",
      data: plan.map((p) => [new Date(p.t).getTime() + HOUR / 2, p.base]), lineStyle: { color: css("--heat2"), width: 1.2, type: [3, 3] }, itemStyle: { color: css("--heat2") } },
    { name: "Preis", type: "bar", xAxisIndex: 2, yAxisIndex: 2, barWidth: "70%", markLine: nowLine,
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
      { type: "text", left: left + 8, top: 30, style: { text: "Raum °C", fill: css("--tx2"), fontSize: 11 } },
      { type: "text", left: left + 8, top: "42%", style: { text: "Wärme kW · Plan in Balken", fill: css("--tx2"), fontSize: 11 } },
      { type: "text", left: left + 8, top: "72%", style: { text: "Preis ct/kWh", fill: css("--tx2"), fontSize: 11 } },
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
  if (win) out.push([{ xAxis: win.start, name: "Warmwasser" }, { xAxis: win.end }]);
  return out;
}

function planTable(plan, costs) {
  if (!plan.length) return '<p class="sub">Kein Speicherplan.</p>';
  const fireCol = plan.some((p) => (p.fire || 0) > 0.01);
  const rows = plan.map((p) => `<tr><td>${hhmm(p.t)}</td><td>${fmt(p.heat, 2)}</td><td>${fmt(p.base, 2)}</td><td>${fmt(p.price, 1)}</td><td>${(p.dhw || 0) > 0.01 ? fmt(p.dhw, 1) : ""}</td>${fireCol ? `<td>${(p.fire || 0) > 0.01 ? fmt(p.fire, 1) : ""}</td>` : ""}`
    + `<td>${fmt(p.room, 2)}</td><td>${fmt(p.screed, 1)}</td><td>${fmt(p.supply, 1)}</td><td>${fmt(p.outdoor, 1)}</td><td>${fmt(p.cop, 2)}</td></tr>`).join("");
  const sum = costs.plan_cost_eur != null
    ? `<p class="sub">Plan ${fmt(costs.plan_cost_eur, 2)} € · ohne Speicher ${fmt(costs.baseline_cost_eur, 2)} € · Ersparnis ${fmt(costs.savings_eur, 2)} €</p>` : "";
  return `${sum}<table class="t"><thead><tr><th>Stunde</th><th>Wärme kW</th><th>ohne Sp.</th><th>ct/kWh</th><th>WW kW</th>${fireCol ? "<th>Kamin kW</th>" : ""}<th>Raum °C</th><th>Estrich</th><th>VL erw.</th><th>Außen</th><th>COP</th></tr></thead><tbody>${rows}</tbody></table>`;
}

/* ------------------------------------------------------------------ Modell & Fit: control loop */
const STEP_DE = { deadband: "Totzone", clamp: "Grenze", step: "Schrittbegrenzung", start_push: "Startschub", stage_down: "Stufe runter", gm_direct: "GM direkt" };
const PHASE_DE = { running: "läuft", waiting_for_start: "wartet auf Start", stopping: "geht aus" };

function loopBlocks(L) {
  const p = L.plan, g = L.gm, hp = L.hp, ctl = L.controller, ob = L.observer;
  const pause = (p.pauses || []).filter((x) => x.from > 0)[0];
  const pauseTxt = pause && L.ts ? ` · Pause ${hh(new Date(L.ts).getTime() + pause.from * 3600e3)}–${hh(new Date(L.ts).getTime() + pause.to * 3600e3)} h` : "";
  return {
    input: { title: "Ziel + Preis · PV · Wetter", val: `${fmt(L.input.target)} °C`, sub: `${fmt(L.input.price_ct, 1)} ct · ${fmt(L.input.outdoor)} °C · ` + (L.input.fire_kw != null ? `Kamin ${fmt(L.input.fire_kw, 1)} kW` : `PV ${fmt(L.input.pv_kw, 1)} kW`), col: "--room" },
    plan: { title: "① Speicherplan", val: p.heat_kw != null ? `${fmt(p.heat_kw)} kW` : "–", sub: p.status ? `spart ${fmt(p.savings_eur, 2)} €${pauseTxt}` : "aus", col: "--plan", active: ctl.source === "storage" },
    ctl: { title: "② Regler C", val: `VL ${fmt(ctl.outlet)} °C`, sub: `Estrich-Soll ${fmt(ctl.slab_target)}`, col: "--plan" },
    gm: { title: "③ GM-Steuerung", val: `GM ${fmt(g.now, 0)} → ${fmt(g.target, 0)}`, sub: `${PHASE_DE[g.phase] || g.phase || "–"}${g.cap_hz != null ? " · Grenze " + g.cap_hz + " Hz" : ""}`, col: "--warn", active: true },
    hp: { title: "④ Wärmepumpe", val: `${hp.hz != null ? hp.hz : "–"} Hz · ${fmt(hp.heat_kw)} kW`, sub: `COP ${fmt(hp.cop, 2)} · ${hp.defrost_today != null ? hp.defrost_today : "–"} Abtauungen`, col: "--heat" },
    screed: { title: "Estrich", val: `${fmt(L.screed.value)} °C`, sub: `Soll ${fmt(L.screed.target)}`, col: "--heat" },
    room: { title: "Raum", val: `${fmt(L.room.value, 2)} °C`, sub: `Ziel ${fmt(L.room.target)}`, col: "--room" },
    obs: { title: "Beobachter", val: `Störung ${fmt(ob.dist_kw)} kW`, sub: `Lüften: ${ob.airing ? "ja" : "nein"} · ${ob.status || "–"}`, col: "--mu" },
  };
}

function loopSVG(W, L) {
  const B = loopBlocks(L);
  const mu = css("--mu"), heat = css("--heat"), bg = css("--card2"), tx = css("--tx");
  const blk = (id, x, y, w, h) => {
    const b = Object.assign({}, B[id]), col = css(b.col);
    if (W < 640 && id === "obs") { b.title = "Beobachter · Störung"; b.val = b.val.replace("Störung ", ""); }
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
  s += `<text x="${xs[0] + bw / 2 + 8}" y="278" fill="${mu}" font-size="11">Zustand (Raum, Estrich) → Plan</text>`;
  return s + "</svg>";
}

function kv(label, val) { return `<div><div class="k">${esc(label)}</div><div class="v">${val}</div></div>`; }

function loopDetail(L) {
  const p = L.plan, g = L.gm, hp = L.hp, ctl = L.controller, ob = L.observer;
  const D = {
    input: ["Eingänge", [kv("Ziel", `${fmt(L.input.target)} <small>°C</small>`), kv("Preis jetzt", `${fmt(L.input.price_ct, 1)} <small>ct</small>`),
      kv("Außen", `${fmt(L.input.outdoor)} <small>°C</small>`), kv("PV", `${fmt(L.input.pv_kw, 2)} <small>kW</small>`)]],
    plan: ["① Speicherplan – Details", [kv("Wärme jetzt", `${fmt(p.heat_kw)} <small>kW</small>`), kv("Ersparnis", `${fmt(p.savings_eur, 2)} <small>€</small>`),
      kv("Preise bekannt", `${p.prices_known_hours != null ? p.prices_known_hours : "–"} <small>h</small>`), kv("Rechenzeit", `${fmt(p.solve_ms, 0)} <small>ms</small>`)]],
    ctl: ["② Regler C – Details", [kv("Vorlauf", `${fmt(ctl.outlet)} <small>°C</small>`), kv("Estrich-Soll", `${fmt(ctl.slab_target)} <small>°C</small>`),
      kv("Abweichung", `${fmt(ctl.error, 2)} <small>K</small>`), kv("Schritte", `<small>${esc((ctl.steps || []).map((x) => STEP_DE[x] || x).join(", ") || "keine")}</small>`)]],
    gm: ["③ GM-Steuerung – Details", [kv("GM jetzt", fmt(g.now, 0)), kv("Ziel", fmt(g.target, 0)),
      kv("Grenze / Ist", `${g.cap_hz != null ? g.cap_hz : "–"} <small>/ ${g.hz != null ? g.hz : "–"} Hz</small>`), kv("Push", `${g.push_k > 0 ? "+" : ""}${fmt(g.push_k, 2)} <small>K</small>`)]],
    hp: ["④ Wärmepumpe – Details", [kv("Frequenz", `${hp.hz != null ? hp.hz : "–"} <small>Hz</small>`), kv("Wärme", `${fmt(hp.heat_kw)} <small>kW</small>`),
      kv("Vorlauf / Rücklauf", `${fmt(hp.outlet)} <small>/ ${fmt(hp.inlet)} °C</small>`), kv("COP (Plan)", fmt(hp.cop, 2))]],
    screed: ["Estrich", [kv("Estrich", `${fmt(L.screed.value, 2)} <small>°C</small>`), kv("Soll", `${fmt(L.screed.target, 2)} <small>°C</small>`)]],
    room: ["Raum", [kv("Raum", `${fmt(L.room.value, 2)} <small>°C</small>`), kv("Ziel", `${fmt(L.room.target)} <small>°C</small>`)]],
    obs: ["Beobachter – Details", [kv("Störung", `${fmt(ob.dist_kw, 2)} <small>kW</small>`), kv("Raum gefiltert", `${fmt(ob.room, 2)} <small>°C</small>`),
      kv("Estrich", `${fmt(ob.screed, 2)} <small>°C</small>`), kv("Innovation", `${fmt(ob.innovation, 3)} <small>K</small>`)].concat(L.input.fire_kw != null
      ? [kv("Kamin (bekannt)", `${fmt(L.input.fire_kw, 1)} <small>kW</small>`)] : [])],
  };
  const d = D[S.sel] || D.gm;
  return `<h3>${esc(d[0])}</h3><div class="grid g-4">${d[1].join("")}</div><div id="gmc" class="chart" style="height:150px;margin-top:8px"></div>`;
}

function detailChart() {
  const el = $("#gmc");
  if (!el) return;
  const hist = (S.timeline && S.timeline.history) || [];
  const pick = { gm: ["gm", "GM", css("--warn")], hp: ["hz", "Hz", css("--heat")], ctl: ["setpoint", "Vorlauf-Soll °C", css("--plan")],
    room: ["room", "Raum °C", css("--room")], screed: ["screed", "Estrich °C", css("--heat")], obs: ["room", "Raum °C", css("--room")],
    plan: ["heat", "Wärme kW", css("--heat")], input: ["outdoor", "Außen °C", css("--plan")] }[S.sel] || ["gm", "GM", css("--warn")];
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
    root.innerHTML = `<div class="card"><h3>Noch keine Daten</h3></div>`;
    return;
  }
  root.innerHTML = `
    <div class="card"><h3>Regelkreis jetzt <span class="sub">– Block antippen für Details</span></h3><div id="loop"></div></div>
    <div class="grid g-why mt"><div class="card" id="detail"></div><div class="card"><h3>Warum?</h3>${whyHTML(S.why && S.why.items)}</div></div>
    ${fitHTML(S.fit)}`;
  wireActions(root);
  wireModel(root);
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

/* ------------------------------------------------------------------ Modell & Fit (0.66.0) */
function md(s) { return esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>"); }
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
const EVAL_RANGES = [[1, "24 h"], [3, "3 T"], [7, "7 T"], [14, "14 T"], [0, "alles"]];
function fitHTML(F) {
  if (!F) return "";
  const ing = S.meta && S.meta.ingress;
  const kp = `<div class="kpis">${kpi("Datenbasis", F.data_days != null ? `${fmt(F.data_days, 0)} <small>Tage</small>` : "–")}
    ${kpi("Nächster Lauf", F.enabled ? esc(F.next_run) : "aus")}
    ${kpi("Regler nutzt", F.uses_fitted ? "gefitteten Satz" : "festen Satz", "<code>two_node_params_source</code>")}</div>`;
  const changes = F.changes && F.changes.length ? `<ul class="lines">${F.changes.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>` : "";
  const params = F.params ? `<details class="mt"><summary><b>Details des letzten Laufs</b> <span class="sub">(Parametersätze)</span></summary>${recTable(F.params, ["Bedeutung"])}${changes}</details>` : "";
  const hist = F.history && F.history.rows.length ? `<details class="mt"><summary><b>Bisherige Läufe</b> <span class="sub">(${F.history.rows.length})</span></summary>${recTable(F.history, ["Begründung"])}</details>` : "";
  const fit = `<div class="card mt"><h3>Nächtlicher Fit</h3><p class="msgbox ${esc(F.level)}">${esc(F.text)}</p>${kp}
    <div>${actionBtn("fit_now", F.requested ? "Fit angefordert" : "Fit jetzt starten", { primary: true, disabled: F.requested })} <span class="act-msg sub"></span></div>${actionNote()}
    <p class="sub">Startdaten (<code>two_node_seed.csv.gz</code>) hochladen: vorerst im alten Dashboard, Seite „Modell &amp; Fit“.</p>${params}${hist}</div>`;
  return fit + compareHTML(F.compare) + `<div class="grid g-why mt">${evalHTML()}${exportHTML(ing)}</div>`;
}
function compareHTML(C) {
  if (!C || !C.available) return "";
  let body;
  if (C.status === "ok") {
    const rows = C.rows.map((r) => `<tr><td>${esc(r.name)}</td><td>${r.days == null ? "–" : r.days}</td><td>${r.n_train == null ? "–" : r.n_train}</td>`
      + `<td>${r.at_min == null ? "–" : `${fmt(r.at_min, 1)} … ${fmt(r.at_max, 1)}`}</td><td>${fmt(r.mae_new, 3)}</td><td>${fmt(r.mae_cold, 3)}</td>`
      + `<td>${r.duration_s == null ? "–" : fmt(r.duration_s, 0)}</td><td class="wrap">${esc(r.note || "")}</td></tr>`).join("");
    body = `<div class="scroll"><table class="t"><thead><tr><th>Fenster</th><th>Tage</th><th>Trainings&shy;fenster</th><th>Außen °C</th><th>MAE 4 h neueste Tage</th><th>MAE 4 h kälteste Tage</th><th>Rechenzeit s</th><th>Hinweis</th></tr></thead><tbody>${rows}</tbody></table></div>`
      + (C.cold_days && C.cold_days.length ? `<p class="sub">Kälteste Heiztage (${fmt(C.cold_at, 1)} °C im Mittel): ${C.cold_days.map(esc).join(", ")} · gerechnet ${esc(C.ts)} UTC</p>` : "")
      + (C.better_label ? `<p class="msgbox info">Genauer: <b>${esc(C.better_label)}</b> (Mittel aus beiden Prüfungen, kleiner ist besser).</p>` : "");
  } else if (C.status) {
    body = `<p class="warnbox">Vergleich nicht möglich: ${esc(C.reason || "–")}</p>`;
  } else {
    body = '<p class="sub">Noch kein Vergleich – er läuft nach „Übernehmen“ im Datenimport oder per Knopf.</p>';
  }
  return `<div class="card mt"><h3>Fenster-Vergleich</h3>
    <p class="sub">Fit über ${C.short_days} Tage gegen den Fit über alle Heiztage (Datenimport + HA), geprüft an denselben zurückgehaltenen Tagen: den neuesten und den kältesten. Umgestellt wird nur per Knopf.</p>
    <p>Aktuell: <b>${esc(C.current_label)}</b></p>${body}
    <div>${actionBtn("compare_run", S.fit.compare_requested ? "Vergleich angefordert" : "Vergleich neu rechnen", { disabled: S.fit.compare_requested })}
    ${actionBtn("fit_window_long", "Ganzen Zeitraum verwenden", { disabled: C.uses_long, confirm: "Den Fit künftig über den ganzen Zeitraum rechnen? Das ändert die Option two_node_fit_use_import." })}
    ${actionBtn("fit_window_short", `${C.short_days} Tage behalten`, { disabled: !C.uses_long, confirm: `Den Fit künftig über ${C.short_days} Tage rechnen? Das ändert die Option two_node_fit_use_import.` })}
    <span class="act-msg sub"></span></div>${actionNote()}</div>`;
}
function evalHTML() {
  const R = S.evalRes;
  let out = "";
  if (R && R.days === S.evalDays) {
    out = R.available
      ? `<ul class="lines">${R.lines.map((l) => `<li>${md(l)}</li>`).join("")}</ul>`
        + (R.table && R.table.rows.length ? `<details class="mt"><summary class="sub">Alle Zahlen</summary>${recTable(R.table)}</details>` : "")
        + `<p class="sub">gerechnet ${esc(R.computed || "")} (5 min zwischengespeichert)</p>`
      : '<p class="sub">Noch kein Log vorhanden.</p>';
  }
  return `<div class="card" id="evalcard"><h3>Log-Auswertung</h3>
    <p class="sub">Genauigkeit, Komfort, Zustände und Vergleich mit der laufenden Heizung, in Worten.</p>
    ${selChips("eval", EVAL_RANGES, S.evalDays)}<div><button class="btn act" id="evalbtn">Auswerten</button> <span class="sub" id="evalmsg"></span></div><div id="evalout">${out}</div></div>`;
}
function exportHTML(ing) {
  const body = ing
    ? `${selChips("exp", EVAL_RANGES.map((r) => [r[0], r[0] === 1 ? "1 Tag" : r[0] === 0 ? "alles" : `${r[0]} Tage`]), S.expDays)}
       <div><a class="btn act" id="expbtn" href="./api/export?days=${S.expDays}" download>Export herunterladen</a></div>`
    : '<p class="sub">Der Export enthält die Optionen und ist nur über Home Assistant (Seitenleiste „FloorTwin“) erreichbar.</p>';
  return `<div class="card"><h3>Export für die Analyse</h3>
    <p class="sub">Ein ZIP mit allen gelernten Daten und Kurven, dem aktuellen Speicherplan, den Optionen und dem Regel-Log (JSON und CSV). Die README im ZIP erklärt jede Datei. Enthält keine Passwörter oder Tokens. Zeitraum = Log-Zeitraum.</p>${body}</div>`;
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
    $("#evalmsg").textContent = "wird ausgewertet …";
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
function timeLabel(v) { return S.hours > 24 ? `${String(new Date(v).getDate()).padStart(2, "0")}.${String(new Date(v).getMonth() + 1).padStart(2, "0")}. ${hh(v)}h` : `${hh(v)}h`; }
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
function legendOpt() { return { type: "scroll", top: 0, pageIconColor: css("--tx2"), pageTextStyle: { color: css("--mu") }, textStyle: { color: css("--mu"), fontSize: 11 }, itemWidth: 14, itemHeight: 3, icon: "rect" }; }
function chartCard(id, title, h, note = "") {
  return `<div class="card"><h3>${esc(title)}</h3><div id="${id}" class="chart" style="height:${h}px"></div>${note ? `<p class="sub">${note}</p>` : ""}</div>`;
}
function num(v) { return String(+Number(v).toFixed(2)).replace(".", ",").replace(/^-/, "−"); }
function chartH(h) { return window.innerWidth < 760 ? Math.round(h * 0.85) : h; }

/* ------------------------------------------------------------------ Verlauf */
function renderHistory(root) {
  const H = S.history || {};
  const pts = H.points || [];
  if (!H.available) {
    root.innerHTML = `${rangeChips()}<div class="card"><h3>Noch keine Daten im Zeitraum</h3></div>`;
    wireChips(root);
    return;
  }
  const st = H.stats || {};
  const k = (label, val, sub) => `<div class="card"><div class="k">${label}</div><div class="v">${val}</div><div class="sub">${sub}</div></div>`;
  root.innerHTML = `${rangeChips()}
    <div class="grid g-cards">
      ${k("Raum", `${fmt(st.room_mean, 2)} <small>°C Mittel</small>`, `${fmt(st.room_min, 2)} … ${fmt(st.room_max, 2)} °C`)}
      ${k("Abweichung", `${fmt(st.dev_mean, 2)} <small>K</small>`, "mittlerer Abstand zum Ziel")}
      ${k("Wärme", `${fmt(st.heat_kwh, 1)} <small>kWh</small>`, "von der Wärmepumpe in den Estrich")}
      ${k("Außen", `${fmt(Math.min(...pts.map((p) => p.outdoor).filter((x) => x != null)), 1)} … ${fmt(Math.max(...pts.map((p) => p.outdoor).filter((x) => x != null)), 1)} <small>°C</small>`, "Spanne im Zeitraum")}
    </div>
    <div class="mt">${chartCard("hc", "Raum und Vorlauf/Estrich", chartH(600), "Planwerte gelten fürs Stundenende und sind deshalb um 1 h nach rechts versetzt. Estrich-Soll von Regler C nur, wo kein Speicherplan lief.")}</div>`;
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
    yAxis: [axisY({ gridIndex: 0 }), axisY({ gridIndex: 0, position: "right", splitLine: { show: false } }), axisY({ gridIndex: 1 })],
    series: [
      ln("Raum", T("room"), css("--room"), { xAxisIndex: 0, yAxisIndex: 0, lineStyle: { color: css("--room"), width: 2.2 } }),
      ln("Ziel", T("target"), css("--tx2"), { xAxisIndex: 0, yAxisIndex: 0, step: "end", lineStyle: { color: css("--tx2"), width: 1.2, type: [6, 4] } }),
      ln("Raum Plan", plan.map((p) => [p.t, p.room]), css("--plan"), { xAxisIndex: 0, yAxisIndex: 0, lineStyle: { color: css("--plan"), width: 1.6, type: [2, 3] } }),
      ln("Außen", T("outdoor"), css("--mu"), { xAxisIndex: 0, yAxisIndex: 1, lineStyle: { color: css("--mu"), width: 1 } }),
      ln("Vorlauf FloorTwin", T("setpoint"), css("--heat"), { xAxisIndex: 1, yAxisIndex: 2, step: "end" }),
      ln("Vorlauf Ist", T("outlet"), css("--heat2"), { xAxisIndex: 1, yAxisIndex: 2, lineStyle: { color: css("--heat2"), width: 1.2 } }),
      ln("Estrich", T("screed"), css("--warn"), { xAxisIndex: 1, yAxisIndex: 2, lineStyle: { color: css("--warn"), width: 2 } }),
      ln("Estrich-Soll", T("slab_target"), css("--warn"), { xAxisIndex: 1, yAxisIndex: 2, lineStyle: { color: css("--warn"), width: 1.2, type: [6, 4] } }),
      ln("Estrich Plan", plan.map((p) => [p.t, p.screed]), css("--plan"), { xAxisIndex: 1, yAxisIndex: 2, lineStyle: { color: css("--plan"), width: 1.6, type: [2, 3] } }),
    ],
    graphic: [
      { type: "text", left: 52, top: 42, style: { text: "Raum °C · Außen rechts", fill: css("--tx2"), fontSize: 11 } },
      { type: "text", left: 52, top: "55%", style: { text: "Vorlauf / Estrich °C", fill: css("--tx2"), fontSize: 11 } },
    ],
  });
}

/* ------------------------------------------------------------------ Wärmepumpe */
const KIND_DE = { fixed_speed: "Ein/Aus", stepped: "Stufen", modulating: "modulierend", unknown: "noch unbekannt" };
const HUM_DE = { dry: "trocken", humid: "feucht", wet: "nass", na: "–" };
const FL_STATUS = { limiting: "begrenzt", shadow: "Schatten", defrost: "Abtauung", dhw: "Warmwasser", off: "aus", released: "frei" };

function kpi(label, val, sub = "") { return `<div><div class="k">${esc(label)}</div><div class="v">${val}</div>${sub ? `<div class="sub">${sub}</div>` : ""}</div>`; }

function hpProfileHTML(P) {
  if (!P.configured) return `<div class="card"><h3>Verdichter-Leistungsprofil</h3><p class="sub">Trage in der Konfiguration <code>hp_compressor_frequency_entity</code> ein (Verdichterfrequenz in Hz). FloorTwin lernt dann aus dem HA-Verlauf, welche Wärme der Verdichter bei welcher Frequenz und Quellentemperatur liefert.</p></div>`;
  if (!P.available) return `<div class="card"><h3>Verdichter-Leistungsprofil</h3><p class="sub">Noch keine Daten – das erste Lernen aus dem Verlauf läuft im Hintergrund.</p>${legacyHint("Lernen")}</div>`;
  const src = P.source === "brine" ? "Sole ein" : "Außen";
  let formula = "";
  if (P.calibrated && P.coef) {
    const c = P.coef;
    formula = `Wärme = ${fmt(c.a, 2)} + ${fmt(c.b, 4)}·f` + (P.uses_temperature ? ` + ${fmt(c.c, 3)}·T + ${fmt(c.d, 5)}·f·T` : "")
      + ` <span class="mu">(kW; f in Hz, T = ${src} °C; ±${fmt(P.rmse_kw, 2)} kW)</span>`;
  }
  const need = P.need || {};
  const status = P.calibrated ? `<p class="formula">${formula}</p>`
    : `<p class="sub">Noch nicht kalibriert: nötig sind ${need.bins} Klassen (je ${fmt(need.bin_minutes, 0)} min) über mindestens ${fmt(need.freq_range_hz, 0)} Hz.</p>`;
  const mh = P.min_heat || {};
  const hint = mh.hint_kw != null
    ? `<p class="sub">Kleinste Dauerleistung bei ${fmt(mh.outdoor)} °C: <b>${fmt(mh.hint_kw, 2)} kW</b> – eingestellt <code>hp_min_heat_kw</code> = ${fmt(mh.current_kw, 1)} kW${mh.from_profile ? " (der Speicherplan nimmt kleinste und größte Leistung jeder Stunde aus diesem Profil; der Wert gilt für Regler C ohne Plan)" : ""}.</p>` : "";
  return `<div class="card"><h3>Verdichter-Leistungsprofil</h3>
      <div class="grid g-4">${kpi("Verdichter", esc(KIND_DE[P.kind] || P.kind || "–"))}${kpi("Stationäre Laufzeit", `${fmt(P.minutes / 60, 0)} <small>h</small>`)}${kpi("Klassen", String(P.bins))}${kpi("Kalibriert", P.calibrated ? "ja" : "nein")}</div>
      ${status}<div id="hp-scatter" class="chart" style="height:${chartH(340)}px"></div>
      <p class="sub">Punkte = Klassen (5 Hz × 2 K), Größe = Minuten, Farbe = ${src}-Temperatur; Linien = gelernte Kennlinie je Temperatur. Nur stationäre Heizminuten (nicht im Anlauf, nicht um die Abtauung, kein Warmwasser).</p></div>
    <div class="grid g-why mt">
      <div class="card"><h3>Leistung je Temperatur</h3><div class="scroll">${perTempTable(P, src)}</div>${hint}</div>
      ${chartCard("hp-hist", "Frequenzverteilung", chartH(300), "Stationäre Minuten je Temperaturklasse und Frequenz, je Zeile relativ zur häufigsten Frequenz – helle Felder sind die Stufen der Wärmepumpe.")}
    </div>`;
}

function perTempTable(P, src) {
  const rows = P.per_temp || [];
  if (!rows.length) return '<p class="sub">–</p>';
  const net = rows.some((r) => r.plan_max_net_kw != null);
  return `<table class="t"><thead><tr><th>${src} °C</th><th>Hz P10–P90</th><th>Wärme kW</th><th>Plan max. kW</th>${net ? "<th>netto kW</th>" : ""}<th>Stufen Hz</th><th>min</th></tr></thead><tbody>`
    + rows.map((r) => `<tr><td>${fmt(r.temp_c, 0)}</td><td>${r.f_min_hz}–${r.f_max_hz}</td><td>${fmt(r.heat_min_kw, 2)}–${fmt(r.heat_max_kw, 2)}</td><td>${fmt(r.plan_max_gross_kw, 2)}</td>`
      + `${net ? `<td>${fmt(r.plan_max_net_kw, 2)}</td>` : ""}<td>${esc((r.peaks_hz || []).join(", "))}</td><td>${r.minutes}</td></tr>`).join("")
    + `</tbody></table><p class="sub">P90: 90 % der Heizminuten lagen darunter. „Plan max.“: größte Leistung, mit der der Speicherplan rechnet (höchste je gehaltene Frequenz${P.f_high_hz != null ? `, ${fmt(P.f_high_hz, 0)} Hz` : ""})${net ? "; „netto“: davon über ganze Abtauzyklen" : ""}.</p>`;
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
        formatter: (p) => (p.seriesName === "gemessen" ? `${fmt(p.data[0], 0)} Hz bei ${fmt(p.data[3], 1)} °C: ${fmt(p.data[1], 2)} kW (${fmt(p.data[2], 0)} min)` : `${p.seriesName}: ${fmt(p.data[0], 0)} Hz → ${fmt(p.data[1], 2)} kW`) },
      xAxis: { type: "value", scale: true, name: "Hz", nameLocation: "end", nameTextStyle: { color: css("--mu") }, axisLabel: { color: css("--mu") }, splitLine: { show: false }, axisLine: { lineStyle: { color: css("--line") } } },
      yAxis: axisY({ name: "kW", nameTextStyle: { color: css("--mu") } }),
      series: [{ name: "gemessen", type: "scatter", data: pts.map((p) => [p.f, p.kw, p.minutes, p.t]),
        symbolSize: (d) => 5 + Math.min(16, Math.sqrt(d[2]) / 3), itemStyle: { opacity: 0.75, color: (p) => tempColor(p.data[3], lo, hi) } }]
        .concat((P.curves || []).map((cv) => ({ name: cv.temp_c == null ? "Kennlinie" : `${fmt(cv.temp_c, 0)} °C`, type: "line", showSymbol: false, data: cv.points,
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
        formatter: (p) => `${freqs[p.data[0]]} Hz bei ${fmt(rows[p.data[1]].temp_c, 0)} °C: ${fmt(p.data[3], 1)} % der Minuten` },
      xAxis: { type: "category", data: freqs, axisLabel: { color: css("--mu"), interval: Math.max(0, Math.ceil(freqs.length / 10) - 1) }, axisLine: { lineStyle: { color: css("--line") } }, name: "Hz", nameLocation: "end", nameTextStyle: { color: css("--mu") } },
      yAxis: { type: "category", data: rows.map((r) => fmt(r.temp_c, 0)), axisLabel: { color: css("--mu") }, axisLine: { lineStyle: { color: css("--line") } } },
      visualMap: { show: false, min: 0, max: 100, dimension: 2, inRange: { color: [css("--card2"), css("--heat")] } },
      series: [{ type: "heatmap", data, itemStyle: { borderColor: css("--card"), borderWidth: 1 } }],
    });
  }
}

function freqlimitHTML(F) {
  if (!F || !F.enabled) return "";
  const s = F.series || [];
  const anyTrim = s.some((r) => Math.abs(r.trim || 0) >= 0.05);
  const parts = [`<div class="card mt"><h3>Verdichtergrenze ${rangeChips()}</h3>
    <div class="grid g-4">${kpi("Abgleiche", String(F.checks_total), `${F.checks_changed} übernommen`)}${kpi("Verlust je K Vereisung", `${fmt(F.ice_slope_pct, 1)} <small>%</small>`, F.ice_learned ? "gelernt" : "Startwert")}
      ${kpi("Mindestfrequenz gelernt", `${(F.floor || []).length} <small>°C-Stufen</small>`)}${kpi("Status", esc(FL_STATUS[F.status] || F.status || "–"))}</div>`];
  if (s.length) {
    parts.push(`<div id="fl-main" class="chart mt" style="height:${chartH(anyTrim ? 520 : 440)}px"></div>
      <p class="sub">Oben: gesendete Grenze und tatsächliche Verdichterfrequenz – liegt die Ist-Frequenz dauerhaft über einer niedrigen Grenze, lernt FloorTwin daraus die kleinste Frequenz je °C. Mitte: gewünschte, laut Profil erwartete und gemessene Wärme. Unten: Vereisung (außen − Verdampfer) gegenüber dem Mittel${anyTrim ? " und der Leistungsabgleich des Minutenreglers" : ""}.</p>`);
  } else {
    parts.push('<p class="sub">Im Zeitraum keine Zyklen mit Verdichtergrenze im Log.</p>');
  }
  parts.push("</div>");
  parts.push(`<div class="grid g-why mt">
    ${(F.checks || []).length ? chartCard("fl-check", "Profil gegen Messung", chartH(280), "Jeder Punkt ein Abgleich aus 5 eingeschwungenen Minuten im Zeitraum. Auf der Linie stimmt das Profil; größere Abweichungen verschieben die Korrektur des Temperaturbereichs um ein Fünftel.") : ""}
    ${(F.ice_samples || []).length >= 5 ? chartCard("fl-ice", "Vereisung → Leistung", chartH(280), "Jeder Punkt 5 eingeschwungene Minuten. Die Steigung nutzt die Grenze, um bei Eis nachzuregeln.") : ""}
    ${(F.offset || []).length ? chartCard("fl-off", "Korrektur je 2-K-Bereich", chartH(240), "Negativ: die Wärmepumpe liefert weniger als das Profil.") : ""}
    ${(F.floor || []).length ? chartCard("fl-floor", "Kleinste Frequenz je Außentemperatur", chartH(240), `Darunter läuft die Wärmepumpe bei dieser Temperatur nicht; der Plan rechnet dort mit dieser Frequenz als kleinster Dauerleistung.${F.min_hz > F.low_min_hz && F.low_zone_above_c != null ? ` Ab ${fmt(F.low_zone_above_c, 1)} °C darf sie bis ${F.low_min_hz} Hz hinab und regelt dort selbst (FloorTwin führt nur die Gradminuten).` : ""}`) : ""}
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
        ln("Grenze", T("hz"), css("--plan"), { xAxisIndex: 0, yAxisIndex: 0, step: "end", lineStyle: { color: css("--plan"), width: 2 } }),
        ln("Ist-Hz", T("freq"), css("--heat"), { xAxisIndex: 0, yAxisIndex: 0 }),
        ln("gewünscht", T("wanted"), css("--mu"), { xAxisIndex: 1, yAxisIndex: 1, step: "end", lineStyle: { color: css("--mu"), width: 1.2 } }),
        ln("laut Profil", T("predicted"), css("--plan"), { xAxisIndex: 1, yAxisIndex: 1, step: "end" }),
        ln("gemessen", T("delivered"), css("--heat"), { xAxisIndex: 1, yAxisIndex: 1 }),
        ln("Vereisung", T("gap"), css("--dhw"), { xAxisIndex: 2, yAxisIndex: 2 }),
        ln("Mittel", T("gap_ref"), css("--mu"), { xAxisIndex: 2, yAxisIndex: 2, lineStyle: { color: css("--mu"), width: 1.2, type: [6, 4] } }),
      ].concat(anyTrim ? [{ name: "Abgleich kW", type: "bar", xAxisIndex: 2, yAxisIndex: 3, data: T("trim"), itemStyle: { color: css("--warn"), opacity: 0.6 } }] : []),
      graphic: [
        { type: "text", left: 52, top: 36, style: { text: "Hz", fill: css("--tx2"), fontSize: 11 } },
        { type: "text", left: 52, top: "39%", style: { text: "Wärme kW", fill: css("--tx2"), fontSize: 11 } },
        { type: "text", left: 52, top: "72%", style: { text: "Vereisung K", fill: css("--tx2"), fontSize: 11 } },
      ],
    });
  }
  const valueAxis = (name, extra = {}) => Object.assign({ type: "value", scale: true, name, nameLocation: "middle", nameGap: 26, nameTextStyle: { color: css("--mu"), fontSize: 11 },
    axisLabel: { color: css("--mu"), formatter: num }, splitLine: { lineStyle: { color: css("--line"), type: "dashed" } }, axisLine: { lineStyle: { color: css("--line") } } }, extra);
  const itemTip = (f) => ({ trigger: "item", backgroundColor: css("--card2"), borderColor: css("--line"), textStyle: { color: css("--tx"), fontSize: 12 }, formatter: f });
  const ce = $("#fl-check");
  if (ce) {
    const pts = F.checks || [];
    const top = Math.ceil(Math.max(1, ...pts.flatMap((p) => [p.predicted || 0, p.measured || 0])) * 2 + 0.2) / 2;
    const low = Math.max(0, Math.floor(Math.min(top, ...pts.flatMap((p) => [p.predicted || top, p.measured || top])) * 2 - 0.2) / 2);
    chart(ce).setOption({
      animation: false, legend: legendOpt(), grid: { left: 48, right: 14, top: 30, bottom: 40 },
      tooltip: itemTip((p) => (p.data.length > 2 ? `${p.data[2]} Hz bei ${fmt(p.data[3], 1)} °C: Profil ${fmt(p.data[0], 2)} kW, gemessen ${fmt(p.data[1], 2)} kW` : "")),
      xAxis: valueAxis("laut Profil kW", { min: low, max: top }), yAxis: valueAxis("gemessen kW", { min: low, max: top, nameGap: 34 }),
      series: [
        { name: "gleich", type: "line", showSymbol: false, silent: true, data: [[low, low], [top, top]], lineStyle: { color: css("--mu"), type: [5, 4], width: 1 }, itemStyle: { color: css("--mu") } },
        { name: "im Totband", type: "scatter", symbolSize: 7, data: pts.filter((p) => !p.changed).map((p) => [p.predicted, p.measured, p.freq_hz, p.temp_c]), itemStyle: { color: css("--plan"), opacity: 0.7 } },
        { name: "übernommen", type: "scatter", symbolSize: 8, data: pts.filter((p) => p.changed).map((p) => [p.predicted, p.measured, p.freq_hz, p.temp_c]), itemStyle: { color: css("--exp") } },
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
      tooltip: itemTip((p) => `${fmt(p.data[0], 1)} K über dem Mittel: ${fmt(p.data[1], 0)} %`),
      xAxis: valueAxis("Abstand über dem Mittel K"), yAxis: valueAxis("Wärme gegenüber Profil %", { nameGap: 34 }),
      series: [
        { name: "Zyklen", type: "scatter", symbolSize: 5, data: pts, itemStyle: { color: css("--plan"), opacity: 0.45 } },
        { name: `gelernt: −${fmt(a, 1)} % je K`, type: "line", showSymbol: false, data: [[lo, -a * lo], [hi, -a * hi]], lineStyle: { color: css("--exp"), width: 2 }, itemStyle: { color: css("--exp") } },
      ],
    });
  }
  const oe = $("#fl-off");
  if (oe) {
    const o = F.offset || [];
    chart(oe).setOption({
      animation: false, grid: { left: 48, right: 14, top: 14, bottom: 40 },
      tooltip: itemTip((p) => `${p.name} °C: ${p.value > 0 ? "+" : ""}${fmt(p.value, 2)} kW`),
      xAxis: { type: "category", data: o.map((r) => `${fmt(r.from_c, 0)}…${fmt(r.to_c, 0)}`), axisLabel: { color: css("--mu"), fontSize: 10 }, axisLine: { lineStyle: { color: css("--line") } } },
      yAxis: valueAxis("kW", { scale: false, nameGap: 40 }),
      series: [{ type: "bar", data: o.map((r) => ({ value: r.kw, itemStyle: { color: (r.kw || 0) < 0 ? css("--exp") : css("--cheap"), borderRadius: 2 } })) }],
    });
  }
  const fe = $("#fl-floor");
  if (fe) {
    const f = F.floor || [];
    const marks = [{ yAxis: F.min_hz, name: `kleinste Grenze ${F.min_hz} Hz` }];
    chart(fe).setOption({
      animation: false, grid: { left: 48, right: 14, top: 14, bottom: 40 },
      tooltip: itemTip((p) => `${p.data[0]} °C: ${fmt(p.data[1], 1)} Hz`),
      xAxis: valueAxis("Außentemperatur °C"), yAxis: valueAxis("Hz", { min: (v) => Math.floor(Math.min(v.min, F.min_hz) / 5) * 5, max: (v) => Math.ceil((v.max + 1) / 5) * 5 }),
      series: [{ type: "line", data: f.map((r) => [r.temp_c, r.hz]), symbolSize: 8, lineStyle: { color: css("--plan"), width: 2 }, itemStyle: { color: css("--plan") },
        markLine: { symbol: "none", silent: true, lineStyle: { color: css("--mu"), type: "dashed" }, label: { color: css("--mu"), fontSize: 10, formatter: (p) => p.name, position: "insideEndTop" }, data: marks } }],
    });
  }
}

function defrostHTML(D) {
  if (!D || !D.configured) return "";
  if (D.ground) return '<div class="card mt"><h3>Abtauung</h3><p class="sub">Erdwärmepumpe: keine Abtauung.</p></div>';
  const th = D.thresholds || {}, live = D.live || {};
  const next = live.countdown_running ? kpi("Nächste Abtauung in", `${fmt(live.minutes_to_defrost, 0)} <small>min</small>`)
    : kpi("Abtau-Countdown", live.evaporator_c != null || live.countdown_running === false ? "läuft nicht" : "–", live.evaporator_c != null ? `Verdampfer ${fmt(live.evaporator_c, 1)} °C` : "");
  const parts = [];
  if (th.countdown_below_c != null) parts.push(`Der Countdown startet, wenn der Verdampfer unter <b>${fmt(th.countdown_below_c, 1)} °C</b> fällt (${th.countdown_starts} Starts); Startwert im Median ${fmt(th.countdown_start_min, 0)} min`);
  if (th.early_defrosts) parts.push(`<b>${th.early_defrosts} vorzeitige Abtauungen</b> (Countdown noch nicht abgelaufen) bei Verdampfer ${fmt(th.early_evaporator_c, 1)} °C, Verdichter ${fmt(th.early_freq_hz, 0)} Hz`);
  if (th.timer_evaporator_c != null) parts.push(`reguläre Abtauungen bei Verdampfer ${fmt(th.timer_evaporator_c, 1)} °C (Median)`);
  const rows = D.rows || [];
  const table = rows.length ? `<div class="scroll mt"><table class="t"><thead><tr><th>Hz</th><th>Außen °C</th><th>Feuchte</th><th>Zyklen</th><th>Lauf min</th><th>Abtau min</th><th>netto kW</th><th>stat. kW</th><th>Faktor</th><th>Netto-COP</th></tr></thead><tbody>`
    + rows.map((r) => `<tr><td>${r.freq_hz}–${r.freq_hz + 10}</td><td>${fmt(r.temp_c, 0)}…${fmt(r.temp_c + 2, 0)}</td><td>${esc(HUM_DE[r.humidity] || r.humidity)}</td><td>${fmt(r.cycles, 0)}</td><td>${r.run_min}</td><td>${fmt(r.defrost_min, 1)}</td>`
      + `<td>${fmt(r.net_kw, 2)}</td><td>${fmt(r.steady_kw, 2)}</td><td>${fmt(r.net_factor, 2)}</td><td>${fmt(r.net_cop, 2)}</td></tr>`).join("") + "</tbody></table></div>" : "";
  return `<div class="card mt"><h3>Abtauung: was netto ankommt</h3>
    <div class="grid g-4">${kpi("Abtauzyklen", fmt(D.cycles, 0))}${kpi("Abtauungen", String(th.defrosts || 0))}${kpi("Dauer einer Abtauung", th.defrost_minutes != null ? `${fmt(th.defrost_minutes, 0)} <small>min</small>` : "–")}${next}</div>
    ${parts.length ? `<p class="sub">${parts.join("; ")}.</p>` : ""}
    ${rows.length ? `<div id="df-net" class="chart" style="height:${chartH(280)}px"></div><p class="sub">Anteil der stationären Verdichterwärme, der über ganze Abtauzyklen (Abtauende bis Abtauende, Abtauung und Erholung eingeschlossen) netto ankommt; eine Linie je 2-K-Bereich außen, Punktgröße = Zyklen.${D.net_heat_in_plan ? " Der Speicherplan rechnet je Stunde mit dieser Netto-Wärme." : ""}</p>`
      : '<p class="sub">Noch keine Abtauzyklen – das erste Lernen aus dem Verlauf läuft im Hintergrund. Ein Zyklus zählt von Abtauende zu Abtauende, wenn der Verdichter dazwischen durchläuft.</p>'}
    ${rows.length ? `<details class="mt"><summary class="sub">Tabelle (${rows.length} Klassen)</summary>${table}</details>` : ""}</div>`;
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
      formatter: (p) => `${p.seriesName}, ${p.data[0] - 5}–${p.data[0] + 5} Hz: Faktor ${fmt(p.data[1], 2)} (${fmt(p.data[2], 0)} Zyklen)` },
    xAxis: { type: "value", scale: true, name: "Verdichterfrequenz Hz", nameLocation: "middle", nameGap: 26, nameTextStyle: { color: css("--mu"), fontSize: 11 }, axisLabel: { color: css("--mu") }, splitLine: { show: false }, axisLine: { lineStyle: { color: css("--line") } } },
    yAxis: axisY({ name: "netto / stationär", nameTextStyle: { color: css("--mu"), fontSize: 11 }, axisLabel: { color: css("--mu"), formatter: (v) => fmt(v, 2) } }),
    series: temps.map((t) => {
      const g = byT[t], col = tempColor(t + 1, lo, hi + 2);
      const data = Object.keys(g).map(Number).sort((a, b) => a - b).map((f) => [f + 5, g[f].s / g[f].w, g[f].w]);
      return { name: `${fmt(t, 0)}…${fmt(t + 2, 0)} °C`, type: "line", data, symbol: "circle", symbolSize: (d) => 4 + Math.min(9, Math.sqrt(d[2])), lineStyle: { color: col, width: 1.6 }, itemStyle: { color: col } };
    }),
  });
}

function renderHeatPump(root) {
  const P = S.hp || {}, F = S.freqlimit, D = S.defrost;
  root.innerHTML = hpProfileHTML(P) + freqlimitHTML(F) + defrostHTML(D)
    + `<div class="card mt"><h3>Lernen und Zurücksetzen</h3><p class="sub">Profile neu aus dem Verlauf lernen, <code>hp_min_heat_kw</code> übernehmen oder die Frequenzverteilung nach einer geänderten Kurve zurücksetzen – das geht vorerst im alten Dashboard (Seite „Wärmepumpe“).</p>${legacyHint("Wärmepumpe")}</div>`;
  wireChips(root);
  if (P.available) drawHpCharts(P);
  drawFreqlimit(F);
  if (D && D.rows) drawDefrost(D);
}

/* ------------------------------------------------------------------ buttons (0.65.0, ingress only) */
function actionBtn(name, label, opts = {}) {
  const ing = S.meta && S.meta.ingress;
  if (!ing) return "";
  return `<button class="btn act${opts.primary ? " primary" : ""}" data-action="${name}" data-confirm="${esc(opts.confirm || "")}"${opts.disabled ? " disabled" : ""}>${esc(label)}</button>`;
}
function actionNote() {
  return S.meta && S.meta.ingress ? "" : '<p class="sub">Knöpfe gibt es nur über Home Assistant (Seitenleiste „FloorTwin“).</p>';
}
function wireActions(root) {
  root.querySelectorAll("button.act[data-action]").forEach((b) => b.addEventListener("click", async () => {
    if (b.dataset.confirm && !window.confirm(b.dataset.confirm)) return;
    b.disabled = true;
    let msg;
    try {
      const r = await fetch(`./api/action/${b.dataset.action}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      const j = await r.json().catch(() => ({}));
      msg = r.ok ? j.message : (j.detail || `Fehler ${r.status}`);
    } catch (e) { msg = e.message; }
    const out = b.parentElement.querySelector(".act-msg");
    if (out) out.textContent = msg || "";
  }));
}

/* ------------------------------------------------------------------ Warmwasser */
const DHW_REASON_LONG = { mandatory_open: "Pflichtladung offen", extra_top_low: "Extra-Ladung (oben unter {below} °C)",
  extra_predicted: "Extra-Ladung absehbar (oben fällt in etwa {cross} h unter {below} °C)", tank_warm: "Speicher warm genug",
  done: "Pflichtladung erledigt", manual_requested: "weitere Ladung von Hand angefordert" };

function renderDhw(root) {
  const V = S.dhw || {};
  if (!V.enabled) {
    root.innerHTML = '<div class="card"><h3>Warmwasser</h3><p class="sub">Die Warmwasserplanung ist aus (<code>dhw_plan_enabled</code>).</p></div>';
    return;
  }
  if (!V.available) {
    root.innerHTML = '<div class="card"><h3>Warmwasser</h3><p class="sub">Noch keine Daten – der erste Regelzyklus läuft in wenigen Minuten.</p></div>';
    return;
  }
  const d = V.dhw, ms = V.manual_state || {};
  const reason = (DHW_REASON_LONG[d.reason] || d.reason || "–").replace("{below}", fmt(V.extra_below_c, 0)).replace("{cross}", fmt(d.extra_from_h, 1));
  const src = { storage_plan: "Speicherplan", cheapest: "günstigste Zeit für Regler C" }[d.source];
  const win = V.window;
  const status = (DHW_STATUS[d.status] || d.status || "–") + (d.status === "planned" && V.planned_hm ? ` ${V.planned_hm} Uhr` : "") + (d.status === "planned" && src ? ` (${src})` : "");
  const hasNeed = d.status !== "no_demand" && (d.heat_kwh || 0) >= 0.2;
  const needVal = hasNeed ? `${fmt(d.heat_kwh, 1)} <small>kWh Wärme</small>` : "–";
  const needSub = (hasNeed ? `etwa ${fmt(60 * (d.duration_h || 0), 0)} min · ${fmt(d.el_kwh, 2)} kWh Strom` : "kein Bedarf") + (win ? ` · geplant ${hhmm(win.start)}–${hhmm(win.end)}` : "");
  const pending = ms.pending || V.manual_requested;
  const manualBtn = pending
    ? actionBtn("dhw_manual_cancel", "Anforderung zurücknehmen", { confirm: "Die angeforderte Ladung zurücknehmen?" })
    : actionBtn("dhw_manual", "Weitere Ladung heute planen", { primary: true, disabled: !ms.can, confirm: "Heute noch eine Warmwasserladung zur günstigsten Zeit im Fenster planen?" });
  const manualSub = pending ? `${V.manual_text || "Weitere Ladung angefordert"}${V.planned_hm ? ` – geplant für ${V.planned_hm} Uhr` : " – FloorTwin plant, sobald der Speicher Wärme braucht"}.${V.mode === "active" ? "" : " Im Schattenbetrieb wird kein Go gesendet."}`
    : (ms.why ? `Nicht möglich: ${ms.why}.` : "") + (V.manual_text ? ` Heute: ${V.manual_text}.` : "");
  const calSub = d.calibration_running ? "Kalibrierung läuft …" : V.calibration_requested ? "Kalibrierung angefordert." : d.calibrated_at ? `Zuletzt kalibriert: ${dayTime(d.calibrated_at)}.` : "Noch nicht kalibriert.";
  const k = (label, val, sub) => `<div class="card"><div class="k">${label}</div><div class="v">${val}</div><div class="sub">${sub}</div></div>`;
  root.innerHTML = `
    <div class="grid g-cards">
      ${k("Speicher oben", `${fmt(d.top_temp)} <small>°C</small>`, `Ladefühler ${fmt(d.load_temp)} °C`)}
      ${k("Status", esc(status), esc(reason))}
      ${k("Bedarf", needVal, esc(needSub))}
      ${k("Heute", `${d.charges_today != null ? d.charges_today : "–"} <small>Ladung(en)</small>`, d.window_start ? `Fenster ${hhmm(d.window_start)}–${hhmm(d.window_end)}` : "")}
    </div>
    <div class="grid g-why mt">
      <div class="card"><h3>Weitere Ladung</h3>
        <p class="sub">Plant heute noch eine Ladung zur günstigsten Zeit im Warmwasserfenster – auch wenn die Pflichtladung schon lief. Go nur im Modus „aktiv“.</p>
        <div>${manualBtn} <span class="sub act-msg">${esc(manualSub)}</span></div>${actionNote()}
        ${(V.notes || []).length ? `<ul class="why mt">${V.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
      </div>
      <div class="card"><h3>Gelernt</h3>
        <div class="grid g-4">${kpi(d.from_data ? "Leistung (gelernt)" : "Leistung (Start)", `${fmt(d.rate_kw, 1)} <small>kW</small>`)}${kpi("COP", fmt(d.cop, 2))}${kpi("Volumen", `${fmt(d.volume_l, 0)} <small>l</small>`)}${kpi("Ladungen", String(d.charges_learned != null ? d.charges_learned : "–"))}</div>
        <div id="dhw-cool" class="chart" style="height:${chartH(150)}px"></div>
        <p class="sub">Abkühlung je Tagesstunde (K/h).</p>
        <div>${actionBtn("dhw_calibrate", "Warmwasser kalibrieren", { confirm: "Ladungen und Abkühlung aus den letzten Tagen neu lernen?" })} <span class="sub act-msg">${esc(calSub)}</span></div>
      </div>
    </div>
    <div class="mt">${chartCard("dhw-tank", "Speicher – letzte 48 h", chartH(300), `Blau hinterlegt: Ladungen; mit Rahmen: die geplante Ladung. Ausgang ${esc(V.go_entity || "–")}: Go bleibt mindestens ${V.go_minutes != null ? V.go_minutes : "–"} min an.`)}</div>`;
  wireActions(root);
  const hist = V.history || [];
  const areas = [];
  let a = null;
  hist.forEach((r, i) => {
    if (r.charging && a == null) a = r.t;
    if ((!r.charging || i === hist.length - 1) && a != null) { areas.push([{ xAxis: a }, { xAxis: r.t }]); a = null; }
  });
  if (win) areas.push([{ xAxis: win.start, name: "geplant", itemStyle: { color: css("--dhw"), opacity: 0.12, borderColor: css("--dhw"), borderWidth: 1, borderType: "dashed" } }, { xAxis: win.end }]);
  const xMax = win ? new Date(win.end).getTime() + 1800e3 : undefined;
  S.hours = 48;
  chart($("#dhw-tank")).setOption({
    animation: false, legend: legendOpt(), tooltip: tip({ valueFormatter: (v) => fmt(v, 1) }), grid: { left: 44, right: 16, top: 34, bottom: 30 },
    xAxis: axisX({ max: xMax }), yAxis: axisY(),
    series: [
      ln("oben", hist.map((r) => [r.t, r.top]), css("--dhw"), { lineStyle: { color: css("--dhw"), width: 2 },
        markArea: { silent: true, itemStyle: { color: css("--dhw"), opacity: 0.16 }, label: { color: css("--dhw"), fontSize: 10, position: "insideTop" }, data: areas } }),
      ln("Ladefühler", hist.map((r) => [r.t, r.load]), css("--plan"), { lineStyle: { color: css("--plan"), width: 1.4 } }),
    ],
  });
  S.hours = storedHours();
  const cool = d.cooling_k_per_h || {};
  if ((cool.top || []).length || (cool.load || []).length) {
    const hrs = Array.from({ length: 24 }, (_, i) => i);
    chart($("#dhw-cool")).setOption({
      animation: false, legend: legendOpt(), tooltip: tip({ valueFormatter: (v) => fmt(v, 2) }), grid: { left: 40, right: 10, top: 28, bottom: 22 },
      xAxis: { type: "category", data: hrs.map((h) => `${h}h`), axisLabel: { color: css("--mu"), interval: 5 }, axisLine: { lineStyle: { color: css("--line") } } },
      yAxis: axisY({ min: 0, axisLabel: { color: css("--mu"), formatter: (v) => fmt(v, 2) } }),
      series: [{ name: "oben", type: "bar", data: cool.top || [], itemStyle: { color: css("--dhw") } },
        { name: "Ladefühler", type: "bar", data: cool.load || [], itemStyle: { color: css("--plan") } }],
    });
  }
}

/* ------------------------------------------------------------------ Heizkreise */
function signed(v, d = 2) { return v == null ? "–" : (v > 0 ? "+" : "") + fmt(v, d); }

function recHTML(R) {
  if (!R) return "";
  if (R.balanced) return `<div class="card mt"><h3>Abgeglichen</h3><p class="sub">Spreizung ${fmt(R.spread_now, 2)} K – keine Änderung nötig.</p></div>`;
  const rows = R.circuits.map((c) => `<tr><td>${esc(c.circuit)}</td><td>${esc(c.room)}</td><td>${fmt(c.now, 2)}</td><td><b>${c.delta ? fmt(c.new, 2) : "nicht verstellen"}</b></td><td>${c.delta ? signed(c.delta) : ""}</td>${R.pressure ? `<td>${fmt(c.expected, 2)}</td>` : ""}<td style="text-align:left">${esc(c.note)}</td></tr>`).join("");
  const pump = R.pump.advise ? `<p class="warnbox"><b>Pumpendrehzahl erhöhen</b> (letzte Möglichkeit): ${esc(R.pump.reason)}.</p>`
    : R.pump.binding ? `<p class="sub">Pumpe: ${esc(R.pump.reason)}${R.pump.gain_measured ? "" : " (Zuwachs geschätzt)"}.</p>` : "";
  return `<div class="card mt"><h3>Empfehlung</h3>
    <div class="grid g-4">${kpi("Spreizung jetzt → danach", `${fmt(R.spread_now, 2)} → ${fmt(R.spread_after, 2)} <small>K</small>`)}${kpi("Vorlauf", `${signed(R.supply_change)} <small>K</small>`)}${kpi("Summe jetzt → danach", `${fmt(R.total_now, 1)} → ${fmt(R.total_after, 1)} <small>l/min</small>`)}${kpi("Ziel", esc(R.goal || "–"))}</div>
    <p class="sub">${R.throttled} Kreise weniger, ${R.opened} mehr; voller Schritt: Spreizung ${fmt(R.spread_full, 2)} K, Vorlauf ${signed(R.supply_change_full)} K.</p>
    <div class="scroll"><table class="t"><thead><tr><th>Kreis</th><th>Raum</th><th>jetzt l/min</th><th>einstellen</th><th>Δ</th>${R.pressure ? "<th>am Ende erwartet</th>" : ""}<th style="text-align:left">Hinweis</th></tr></thead><tbody>${rows}</tbody></table></div>
    ${R.order.length ? `<p class="sub">Reihenfolge: erst drosseln, dann öffnen, zum Schluss alle Durchflüsse ablesen – ${R.order.map(esc).join(" → ")}</p>` : ""}
    ${pump}
    <details class="mt"><summary class="sub">Erwartete Raumtemperaturen (nachts, Mittelwert gehalten)</summary><div class="scroll"><table class="t"><thead><tr><th>Raum</th><th>jetzt °C</th><th>erwartet °C</th></tr></thead><tbody>${R.rooms.map((r) => `<tr><td>${esc(r.room)}</td><td>${fmt(r.now, 2)}</td><td>${fmt(r.predicted, 2)}</td></tr>`).join("")}</tbody></table></div></details>
    <p class="sub">Die neue Ablesung nach dem Einstellen trägst du vorerst im alten Dashboard ein („Übernommen – neuer Stand“).</p></div>`;
}

function renderCircuits(root) {
  const C = S.circuits || {};
  if (!C.configured) {
    root.innerHTML = `<div class="card"><h3>Heizkreise – Abgleich Raum für Raum</h3><p class="sub">${C.error ? "Die Abgleichsdaten sind nicht lesbar." : "Noch nicht eingerichtet. Trage Räume, Heizkreise und Verteiler im alten Dashboard ein; FloorTwin wertet dann jede Nacht Rücklauf, Vorlauf und Raumtemperaturen aus und empfiehlt Durchflüsse. Angesteuert wird nichts – die Ventile stellst du selbst."}</p>${legacyHint("Heizkreise")}</div>`;
    return;
  }
  const sm = C.summary || {}, ph = C.phase || {};
  const tr = (cells) => `<tr>${cells.map((c) => `<td>${c}</td>`).join("")}</tr>`;
  const roomRows = C.rooms.map((r) => tr([esc(r.name), esc(r.role), fmt(r.temp, 2), signed(r.bias), `<b>${signed(r.bias_rel)}</b>`, esc(r.trend || "–"), fmt(r.heat_w, 0), fmt(r.w_m2, 1), fmt(r.floor_w_m2k, 1)])).join("");
  const dists = C.distributors.map((d) => `<div class="card mt"><h3>Verteiler ${esc(d.name)}</h3><div class="scroll"><table class="t"><thead><tr><th>Kreis</th><th>Raum</th><th>l/min</th><th>voll offen</th><th>Rücklauf °C</th><th>Wärme W</th><th>W/m Rohr</th></tr></thead><tbody>`
    + d.circuits.map((c) => tr([esc(c.name), esc(c.room), fmt(c.flow_lpm, 2), c.fully_open ? "✔" : "", fmt(c.return, 1), fmt(c.heat_w, 0), fmt(c.w_per_m, 2)])).join("") + "</tbody></table></div></div>").join("");
  const locked = C.nights.filter((n) => n.locked).length;
  const nightRows = C.nights.map((n) => tr([esc(n.night), n.revision != null ? n.revision : "–", esc(n.source), n.valid ? "✔" : "✘", `<span class="mu">${esc(n.reason)}</span>`, `${fmt(n.quiet_pct, 0)} %`, n.energy_pct != null ? `${fmt(n.energy_pct, 0)} %` : "–", fmt(n.outdoor, 1), n.locked ? `gesperrt${n.note ? " – " + esc(n.note) : ""}` : ""])).join("");
  const revRows = C.revisions.map((r) => tr([String(r.id), r.since ? dayTime(r.since) : "–", esc(r.note), fmt(r.sum_lpm, 1)])).join("");
  root.innerHTML = `
    <div class="card"><h3>Heizkreise – Abgleich Raum für Raum</h3>
      <p><span class="pill info">${esc(ph.text || ph.phase || "–")}</span> <span class="sub">Stand ${C.revision != null ? C.revision : "–"}${C.since ? " seit " + dayTime(C.since).slice(0, 6) : ""}${C.last_run ? " · letzte Auswertung " + dayTime(C.last_run) : ""}</span></p>
      <div class="grid g-4">${kpi("Spreizung nachts", sm.nights ? `${fmt(sm.spread, 2)} <small>K</small>` : "–")}${kpi("Mittel zum Ziel", sm.nights ? `${signed(sm.mean_bias)} <small>K</small>` : "–", "zu hoch/tief für alle: Sache des Reglers")}${kpi("Energiebilanz", sm.energy_pct != null ? `${fmt(sm.energy_pct, 0)} <small>%</small>` : "–", "Kreise ÷ Wärmepumpe, ~100 % passt")}${kpi("Gültige Nächte", sm.nights != null ? String(sm.nights) : "–")}</div>
      <div class="mt">${actionBtn("balance_run", "Jetzt auswerten", { confirm: "Die letzten Nächte jetzt neu auswerten?" })} <span class="sub act-msg">${C.run_requested ? "Auswertung angestoßen – das Ergebnis kommt mit dem nächsten Zyklus." : ""}</span></div>${actionNote()}
    </div>
    ${recHTML(C.recommendation)}
    <div class="card mt"><h3>Räume</h3><div class="scroll"><table class="t"><thead><tr><th>Raum</th><th>Rolle</th><th>Nacht °C</th><th>Abw. Ziel K</th><th>Abw. Mittel K</th><th>Verlauf</th><th>Wärme W</th><th>W/m²</th><th>Boden W/m²K</th></tr></thead><tbody>${roomRows}</tbody></table></div>
      <p class="sub">Nachtwert = Mittel der letzten Stunde des Nachtfensters. Abgeglichen wird die Abweichung vom Mittel der geregelten Räume.</p></div>
    ${C.trend.series.length ? `<div class="mt">${chartCard("bal-trend", "Abweichung vom Mittel der Räume je Nacht (K)", chartH(320), "Gepunktete Linien: neue Ventilstände.")}</div>` : ""}
    ${dists}
    <div class="card mt"><details><summary><b>Nächte</b> <span class="sub">(${C.nights.length}${locked ? `, ${locked} gesperrt` : ""})</span></summary><div class="scroll mt"><table class="t"><thead><tr><th>Nacht</th><th>Stand</th><th>Quelle</th><th>gültig</th><th>Grund</th><th>ruhig</th><th>Energiebilanz</th><th>außen °C</th><th>Sperre</th></tr></thead><tbody>${nightRows}</tbody></table></div></details>
      <details class="mt"><summary><b>Stände</b> <span class="sub">(Ventileinstellungen)</span></summary><div class="scroll mt"><table class="t"><thead><tr><th>Stand</th><th>seit</th><th>Notiz</th><th>Summe l/min</th></tr></thead><tbody>${revRows}</tbody></table></div></details>
      <p class="sub">${esc(C.pressure_text)}</p></div>
    <div class="card mt"><h3>Bearbeiten</h3><p class="sub">Neue Ablesung eintragen, Nächte sperren, Ziel des Abgleichs, Einrichtung, CSV-Import und Export gehen vorerst im alten Dashboard (Seite „Heizkreise“).</p>${legacyHint("Heizkreise")}</div>`;
  wireActions(root);
  const el = $("#bal-trend");
  if (el) {
    const T = C.trend;
    const pal = ["--room", "--heat", "--plan", "--dhw", "--fire", "--exp"].map(css).concat(["#b07cf0", "#f06292", "#8bc34a", css("--tx2")]);
    chart(el).setOption({
      animation: false, legend: legendOpt(), tooltip: tip({ valueFormatter: (v) => signed(v, 2) }), grid: { left: 48, right: 16, top: 34, bottom: 30 },
      xAxis: { type: "category", data: T.dates.map((d) => `${d.slice(8, 10)}.${d.slice(5, 7)}.`), axisLabel: { color: css("--mu") }, axisLine: { lineStyle: { color: css("--line") } } },
      yAxis: axisY({ axisLabel: { color: css("--mu"), formatter: (v) => fmt(v, 2) } }),
      series: T.series.map((s, i) => ({ name: s.room, type: "line", data: s.values, connectNulls: true, symbolSize: 5, lineStyle: { color: pal[i % pal.length], width: 1.6 }, itemStyle: { color: pal[i % pal.length] },
        markLine: i === 0 ? { symbol: "none", silent: true, label: { show: false }, data: [{ yAxis: 0, lineStyle: { color: css("--mu"), type: "solid" } }]
          .concat(T.revisions.filter((r) => T.dates.indexOf(r) >= 0).map((r) => ({ xAxis: `${r.slice(8, 10)}.${r.slice(5, 7)}.`, lineStyle: { color: css("--mu"), type: "dotted" } }))) } : undefined })),
    });
  }
}

/* ------------------------------------------------------------------ pages not ported yet */
function renderLegacy(root, page) {
  root.innerHTML = `<div class="card"><h3>${esc(page.label)}</h3><p class="sub">Diese Seite wird in einer der nächsten Versionen neu gebaut. Bis dahin steht sie im alten Dashboard (Seite „${esc(page.legacy)}“).</p>${legacyHint(page.label)}</div>`;
}

/* ------------------------------------------------------------------ main loop */
let timer = null;
async function show() {
  const page = currentPage();
  renderNav(page);
  const root = $("#page");
  try {
    await load(Array.from(new Set(["now"].concat(page.needs || []))));
  } catch (e) {
    root.innerHTML = `<div class="card"><h3>Keine Verbindung</h3><p class="sub">${esc(e.message)}</p></div>`;
    return;
  }
  renderHeader();
  disposeCharts();
  if (page.render) page.render(root); else renderLegacy(root, page);
}
function schedule() {
  clearInterval(timer);
  timer = setInterval(() => { if (!document.hidden) show(); }, REFRESH_MS);
}
window.addEventListener("hashchange", () => { show(); schedule(); });
let resizeT = null;
window.addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(show, 250); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) show(); });
S.hours = storedHours();
show();
schedule();
