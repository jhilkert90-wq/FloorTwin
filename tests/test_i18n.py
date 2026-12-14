"""0.78.0: English everywhere. German is the source language, ``locale/en.json`` maps every text
to English; ``de*`` gives German, every other language English."""

import ast
import json
import pathlib
import re

import pytest
from fastapi.testclient import TestClient

from floortwin import balance_csv, i18n, outputs
from floortwin.web import server

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = ROOT / "app" / "floortwin"
EN = json.loads((PKG / "locale" / "en.json").read_text(encoding="utf-8"))
UMLAUT = re.compile("[äöüÄÖÜß]")


def _python_keys():
    for path in sorted(PKG.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) in ("t", "N_", "_item")
                    and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                yield path.name, node.args[0].value


def _js_keys():
    js = (PKG / "web" / "static" / "app.js").read_text(encoding="utf-8")
    for m in re.finditer(r'\b(?:tr|N_)\(\s*"((?:[^"\\]|\\.)*)"', js):
        yield "app.js", json.loads('"%s"' % m.group(1))
    html = (PKG / "web" / "static" / "index.html").read_text(encoding="utf-8")
    for m in re.finditer(r"data-tr>([^<]+)<", html):
        yield "index.html", m.group(1).strip()


def test_every_text_has_an_english_entry_and_none_is_unused():
    keys = list(_python_keys()) + list(_js_keys())
    missing = sorted({f"{f}: {k}" for f, k in keys if k not in EN})
    assert not missing, missing[:20]
    unused = sorted(set(EN) - {k for _, k in keys})
    assert not unused, unused[:20]


def test_english_texts_are_english_and_keep_placeholders_and_tags():
    for de, en in EN.items():
        assert not UMLAUT.search(en), en
        assert sorted(re.findall(r"\{[^}]*\}", de)) == sorted(re.findall(r"\{[^}]*\}", en)), de
        assert de.count("<") == en.count("<"), de


@pytest.mark.parametrize("code,lang", [("de", "de"), ("de-AT", "de"), ("de_CH", "de"), ("DE", "de"),
                                       ("en", "en"), ("en-GB", "en"), ("fr", "en"), ("nl", "en"), (None, "en"), ("", "en")])
def test_lang_of(code, lang):
    assert i18n.lang_of(code) == lang


def test_t_num_and_dec_follow_the_language():
    assert i18n.t("Heizen", lang="en") == "Heating"
    assert i18n.t("Heizen", lang="de") == "Heizen"
    assert i18n.t("nicht im Wörterbuch {x}", lang="en", x=1) == "nicht im Wörterbuch 1"
    assert i18n.num(-1.25, 2, lang="de") == "−1,25"
    assert i18n.num(-1.25, 2, lang="en") == "−1.25"
    token = i18n.set_lang("en-US")
    try:
        assert i18n.current() == "en" and i18n.dec("0.40 kW") == "0.40 kW"
    finally:
        i18n.LANG.reset(token)
    assert i18n.current() == "de" and i18n.dec("0.40 kW") == "0,40 kW"


def test_sensor_names_follow_the_system_language_codes_stay():
    shared = {k: dict(v) for k, v in outputs.shared_meta().items()}
    de = outputs.own_meta("sensor.floortwin_outlet")
    i18n.set_system_language("en")
    en = outputs.own_meta("sensor.floortwin_outlet")
    assert de["friendly_name"].startswith("FloorTwin Vorlauf")
    assert en["friendly_name"] == EN["FloorTwin Vorlauf (gesendet bzw. im Shadow berechnet)"]
    assert en["unique_id"] == de["unique_id"] == "floortwin_outlet"
    assert outputs.shared_meta() == shared          # the legacy contract does not change


def test_api_language_from_header_query_and_system(tmp_path):
    c = TestClient(server.create_app())
    assert c.get("/api/i18n").json()["lang"] == "de"
    assert c.get("/api/i18n", headers={"X-FloorTwin-Lang": "en-GB"}).json()["lang"] == "en"
    assert c.get("/api/i18n?lang=fr").json()["lang"] == "en"
    js = c.get("/api/i18n.js")
    assert js.status_code == 200 and js.text.startswith("window.FT_I18N = ")
    assert json.loads(js.text[len("window.FT_I18N = "):].rstrip().rstrip(";"))["en"]["Heizen"] == "Heating"
    page = c.get("/").text
    assert page.index("./api/i18n.js") < page.index("./static/i18n.js") < page.index("./static/app.js")


def _without_choice_values(v):
    """Wizard choices, balancing columns and roles keep German values (data); labels are translated."""
    if isinstance(v, dict):
        return {k: _without_choice_values(x) for k, x in v.items() if k not in ("options", "columns", "roles")}
    if isinstance(v, list):
        return [_without_choice_values(x) for x in v]
    return v


def test_api_views_in_english_have_no_german(tmp_path):
    from tests.test_web import _row, _write_log
    from datetime import datetime, timedelta, timezone
    t0 = datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc)
    _write_log([_row(t0 - timedelta(minutes=10 * i)) for i in range(36, -1, -1)])
    c = TestClient(server.create_app())
    for path in ("/api/now", "/api/why", "/api/loop", "/api/settings", "/api/status_extras", "/api/dhw?hours=48",
                 "/api/circuits", "/api/hp", "/api/storage", "/api/fit"):
        en = c.get(path, headers={"X-FloorTwin-Lang": "en"})
        assert en.status_code == 200, path
        text = json.dumps(_without_choice_values(en.json()), ensure_ascii=False)
        hit = UMLAUT.search(text)
        assert not hit, (path, text[max(0, hit.start() - 80):][:160] if hit else "")
    why_de = c.get("/api/why", headers={"X-FloorTwin-Lang": "de"}).json()
    why_en = c.get("/api/why", headers={"X-FloorTwin-Lang": "en"}).json()
    assert why_de != why_en                         # the view caches keep the languages apart
    assert c.get("/api/why", headers={"X-FloorTwin-Lang": "de"}).json() == why_de


def test_balancing_csv_reads_english_headers():
    raw = ("[rooms]\nroom;sensor;role;area m²;target offset k;weight\nKitchen;sensor.kitchen;low priority;12;0;1\n"
           "[manifolds]\ndistributor;supply sensor\nEG;sensor.eg\n"
           "[circuits]\ncircuit;room;distributor;return sensor;length m;flow l/min;fully open\n"
           "k1;Kitchen;EG;sensor.k1;60;1,5;yes\n").encode()
    out = balance_csv.parse_setup_csv(raw)
    setup = balance_csv.setup_from_frames(out["rooms"], out["circuits"], out["dists"], {})
    assert setup.rooms[0].role == "low_priority"
    assert setup.circuits[0].flow_lpm == 1.5 and setup.circuits[0].fully_open
    assert [d.name for d in setup.distributors] == ["EG"]
