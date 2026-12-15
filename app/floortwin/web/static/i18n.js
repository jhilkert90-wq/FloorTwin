/* FloorTwin dashboard language (0.78.0). Loaded before app.js, after ./api/i18n.js, which sets
 * window.FT_I18N = { system, en }. German is the source language: tr("German text {0}", [x])
 * looks the text up in the English dictionary when the language is English.
 * Language: the Home Assistant user's profile language, else the HA system language, else the
 * browser. "de*" gives German, every other language English. */
"use strict";

const FT_LANG = (() => {
  const pick = (c) => (c ? (String(c).toLowerCase().startsWith("de") ? "de" : "en") : null);
  try {
    const q = new URLSearchParams(location.search).get("lang");
    if (q) return pick(q);
  } catch (e) { /* no query */ }
  try {                               // ingress: same origin as the Home Assistant frontend
    const ha = window.parent && window.parent !== window && window.parent.document.querySelector("home-assistant");
    const l = ha && ha.hass && ha.hass.locale && ha.hass.locale.language;
    if (l) return pick(l);
  } catch (e) { /* cross origin (port 8099) */ }
  try {
    const s = window.parent.localStorage.getItem("selectedLanguage");
    if (s) return pick(JSON.parse(s));
  } catch (e) { /* not reachable */ }
  const sys = window.FT_I18N && window.FT_I18N.system;
  return pick(sys) || pick(navigator.language) || "en";
})();
const FT_EN = (window.FT_I18N && window.FT_I18N.en) || {};
/* 0.79.0: Home Assistant's currency symbol (€ in the source texts) */
const FT_CUR = (window.FT_I18N && window.FT_I18N.currency) || "€";

function tr(text, args) {
  let s = FT_LANG === "en" && Object.prototype.hasOwnProperty.call(FT_EN, text) ? FT_EN[text] : text;
  if (args) s = s.replace(/\{(\d+)\}/g, (m, i) => (args[i] == null ? "" : String(args[i])));
  return FT_CUR === "€" ? s : s.split("€").join(FT_CUR);
}
/* marks a German text (a data key shown as a label) for the dictionary; translated where shown */
function N_(text) { return text; }
/* "1.5" → "1,5" in German, unchanged in English; for numbers already formatted as text */
function decMark(s) { return FT_LANG === "de" ? String(s).replace(".", ",") : String(s); }

(() => {
  document.documentElement.lang = FT_LANG;
  // every request carries the language, so server texts match the page
  const orig = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const headers = new Headers(init.headers || {});
    headers.set("X-FloorTwin-Lang", FT_LANG);
    return orig(input, { ...init, headers });
  };
  // the few texts in index.html
  document.querySelectorAll("[data-tr]").forEach((el) => { el.textContent = tr(el.textContent.trim()); });
})();
