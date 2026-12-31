"""0.133.0: the smallest frequency over the outdoor temperature learned from the profile (``hp_freq_limit_floor_line``)."""
import pytest

from floortwin import config, cycle, development, floorline, freqlimit, hpprofile
from floortwin.web import hp

from .test_both_modes import MODES, T0, _check, _house, _run
from .test_freqlimit import _profile

LINE = {-9: 35, -7: 33, -5: 30, -3: 28, -1: 25, 1: 22, 3: 20, 5: 20}


@pytest.fixture(autouse=True)
def options():
    for k, v in {"hp_freq_limit_enabled": True, "hp_compressor_frequency_entity": "sensor.hz", "hp_freq_limit_min_hz": 25,
                 "hp_freq_limit_low_min_hz": 20, "hp_freq_limit_low_zone_above_c": 0.0, "hp_freq_limit_floor_line": True}.items():
        config.set_option(k, v)
    floorline._CACHE.clear()


def _learned(line=LINE, **hist):
    """A profile whose heat pump spent most of its time at the smallest frequency, some above and a ramp below."""
    prof = _profile()
    prof["hist"] = {str(t - 1): {str(hz - 6): 2.0, str(hz): 300.0, str(hz + 1): 100.0, str(hz + 12): 200.0} for t, hz in line.items()}
    prof["hist"].update(hist)
    return prof


def test_the_line_and_the_threshold_come_from_the_profile():
    prof = _learned()
    assert [(t, hz) for t, hz, _ in floorline.points(prof)] == [(float(t), float(hz)) for t, hz in LINE.items()]
    assert floorline.crossing(25.0, prof) == -1.0
    assert floorline.hz_at(0.0, prof) == pytest.approx(23.5) and floorline.hz_at(7.9, prof) == 20.0
    assert floorline.hz_at(-12.1, prof) is None and floorline.hz_at(None, prof) is None


def test_too_little_time_gives_no_line_and_a_warmer_step_is_never_higher():
    assert floorline.points(_learned({3: 20})) == [] and floorline.points({}) == []
    short = _learned({-3: 28, 3: 20})
    short["hist"]["0"] = {"40": 30.0}                                  # half an hour
    assert [p[0] for p in floorline.points(short)] == [-3.0, 3.0]
    hz = [p[1] for p in floorline.points(_learned({**LINE, 1: 27}))]
    assert hz == sorted(hz, reverse=True)
    assert floorline.crossing(25.0, _learned({3: 20, 5: 20})) is None


def test_the_limit_uses_the_line_and_the_set_values_only_without_it():
    prof, st = _learned(), {"floor": {"-5": 31}}
    at = lambda t, p=prof: freqlimit.floor_hz(t, st, prof=p)          # noqa: E731
    assert [at(t) for t in (-9.0, -5.0, -1.0, 1.0, 3.0)] == [35.0, 30.0, 25.0, 22.0, 20.0]
    assert not freqlimit.low_zone_at(-1.0, prof) and freqlimit.low_zone_at(-0.5, prof)
    zone = {}
    assert not freqlimit.low_zone(zone, -1.0, prof) and freqlimit.low_zone(zone, 0.0, prof) and freqlimit.low_zone(zone, -0.9, prof)
    assert at(1.0, {}) == 20.0 and at(-5.0, {}) == 31.0                 # nothing learned: as set
    config.set_option("hp_freq_limit_floor_line", False)
    assert [at(t) for t in (-9.0, -5.0, -1.0, 1.0)] == [25.0, 31.0, 25.0, 20.0]


def test_the_plan_gets_the_heat_at_the_line():
    prof = _learned()
    lim = {"min_kw": [1.0] * 3, "max_kw": [6.0] * 3, "f_min_hz": [25.0] * 3}
    out = freqlimit.adjust_limits(lim, [-5.0, 1.0, 3.0], {}, prof)
    assert out["f_min_hz"] == [30, 22, 20]
    config.set_option("hp_freq_limit_floor_line", False)
    old = freqlimit.adjust_limits(lim, [-5.0, 1.0, 3.0], {}, prof)
    assert old["f_min_hz"] == [25, 20, 20] and out["min_kw"][1] > old["min_kw"][1]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("on", [False, True])
def test_every_mode_with_the_line(monkeypatch, mode, on, caplog):
    prof = _learned({-3: 28, -1: 25, 1: 23, 3: 23, 5: 23, 7: 23})
    monkeypatch.setattr("tests.test_both_modes._profile", lambda: prof)
    ha, rows = _run(mode, {"hp_freq_limit_floor_line"} if on else set())
    _check(mode, ha, rows, caplog)
    seen = {r["freqlimit"]["floor_hz"] for r in rows if (r.get("freqlimit") or {}).get("floor_hz")}
    assert seen and all((hz >= 23) == on for hz in seen), seen
    v = hp.freqlimit_view()
    assert v["floor_auto"] == on and (v["floor_from_c"] == -1.0 if on else v["floor_from_c"] is None)
    if on:
        assert [p["hz"] for p in v["floor"]] == [hz for _, hz in v["floor_line"]] == [28.0, 25.0, 23.0, 23.0, 23.0, 23.0]


def test_the_card_compares_both_while_off(monkeypatch):
    config.set_option("hp_freq_limit_floor_line", False)
    assert "Noch zu wenige" in development.floor_line_results()["text"]
    hpprofile.save(_learned())
    r = development.floor_line_results()
    assert "-1,0" in r["text"].replace("−", "-") and [row[2] for row in r["rows"]][0] == "35 Hz" and r["rows"][5][1:] == ["20 Hz", "22 Hz"]


# ------------------------------------------------------------ a begun start of controller C (cascade_calm)
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("calm", [False, True])
def test_a_begun_start_is_kept_in_the_loop(monkeypatch, mode, calm):
    from floortwin import controller
    ha, house = _house(mode, {"cascade_calm"} if calm else set())
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=T0 - 600, x=[21.9, 24.0, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    ha.values.update({"sensor.hz": 0.0, "sensor.el": 20.0, "sensor.gm": "unknown", "sensor.cd": 65535})
    ha.attrs["sensor.gm"] = {"gm_now": -100.0, "gm_start": -200.0, "supply_actual_c": 24.0}
    real, off = controller.cascade, [False]
    monkeypatch.setattr(controller, "cascade", lambda *a, **k: dict(real(*a, **k), off=True, power_kw=0.0) if off[0]
                        else dict(real(*a, **k), off=False, power_kw=2.0))
    rows = []
    for k, no_demand in enumerate((False, True, True, True, True)):
        off[0] = no_demand
        rows.append(ft.run_cycle(T0 + 600 * k)["C"])
    if mode == "active":
        assert ft.ctrl["start_wanted"] is None and not any(r.get("start_kept") for r in rows)
        return
    assert [bool(r.get("start_kept")) for r in rows] == ([False, True, True, False, False] if calm else [False] * 5)
    assert [r["off"] for r in rows] == ([False, False, False, True, True] if calm else [False] + [True] * 4)
    ha.values["sensor.hz"] = 30.0                                       # it runs: nothing left to keep
    off[0] = False
    ft.run_cycle(T0 + 3000)
    assert ft.ctrl["start_wanted"] is None
