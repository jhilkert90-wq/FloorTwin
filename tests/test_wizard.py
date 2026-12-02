"""Installation assistant (0.19.0)."""

import json
import os

import pytest

from floortwin import config, cycle, wizard


def test_formulas_match_the_owners_fitted_house():
    # 170 m², parquet, timber frame with screed, 5 kW at NAT −12 °C (design 20 °C)
    h = wizard.HouseData(heat_load_kw=5.0, nat_c=-12.0, design_indoor_c=20.0, heated_area_m2=170.0,
                         floor_area_m2=170.0, screed_cm=6.5, covering="Parkett",
                         construction="Holzständer / Leichtbau mit Estrich", glazing="viel (große Südfenster)")
    e = wizard.estimate(h)
    fit = {"cr": 28.7465, "cs": 6.0639, "r": 0.7862, "u": 0.1278}
    for k, v in fit.items():
        assert e[k] == pytest.approx(v, rel=0.10), k
    assert all(c["ok"] == "✓" for c in wizard.checks(wizard.to_model(e), h))
    assert set(wizard.to_options(e)) >= {"two_node_u", "two_node_cr", "two_node_flow_lpm", "two_node_p_max_kw"}


def test_u_uses_the_design_temperature_of_the_heat_load():
    a = wizard.estimate(wizard.HouseData(heat_load_kw=5.0, nat_c=-12.0, design_indoor_c=20.0))
    assert a["u"] == pytest.approx(5.0 / 32.0 * wizard.U_FACTOR)


def test_curves_and_step_response():
    p = wizard.to_model(wizard.estimate(wizard.HouseData()))
    c = wizard.heating_curve(p, 20.0)
    assert c["supply"][0] > c["supply"][10] and c["load_kw"][0] > c["load_kw"][-1]
    s = wizard.step_room(p)
    assert 0.0 < s["room_k"][-1] < 2.0 and s["room_k"][6] < s["room_k"][-1]


def test_setup_page_applies_the_parameters(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    opts = tmp_path / "options.json"
    opts.write_text(json.dumps(config.OPTIONS))
    monkeypatch.setenv("FLOORTWIN_OPTIONS", str(opts))
    monkeypatch.setattr(config, "OPTIONS_FILE", str(opts))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    at = AppTest.from_file(os.path.join(os.path.dirname(cycle.__file__), "dashboard", "app.py"), default_timeout=60)
    at.run()
    assert not at.exception and at.session_state["page"] == "Einrichtung"
    at.number_input(key="wz_heat_load_kw").set_value(5.0).run()
    at.button(key="wz_apply").click().run()
    assert not at.exception
    saved = json.loads(opts.read_text())
    assert saved["two_node_u"] == pytest.approx(5.0 / 32.0 * wizard.U_FACTOR, rel=1e-3)
