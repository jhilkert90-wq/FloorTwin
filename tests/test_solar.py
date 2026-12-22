"""0.104.0: sun on roofs and windows over the year, PV size in the assistant."""
from datetime import datetime, timezone

import numpy as np
import pytest

from floortwin import config, location, solar, wizard

DEC, MAR, JUN = 355, 80, 172


@pytest.fixture(autouse=True)
def _place():
    location.reset()
    location.apply({"latitude": 50.0, "longitude": 10.0}, save=False)
    yield
    location.reset()


def _t(*a):
    return datetime(*a, tzinfo=timezone.utc).timestamp()


def test_sun_position():
    noon = 12.0 - 10.0 / 15.0
    for month, day, deg in ((6, 21, 63.4), (12, 21, 16.6), (3, 20, 40.0)):
        t = _t(2026, month, day) + (noon + np.arange(-1, 1, 1 / 60)) * 3600.0
        assert np.degrees(np.arcsin(solar.position(t)[0].max())) == pytest.approx(deg, abs=0.6)
    assert solar.position(_t(2026, 12, 21, 23)) == (0.0, 0.0)
    height, south = solar.position(_t(2026, 6, 21, 4))                     # early summer morning: north of east
    assert height > 0 and south < 0


def test_the_north_roof_counts_in_summer_not_in_winter():
    share = {d: solar.day_yield(d)["north"] / solar.day_yield(d)["south"] for d in (DEC, MAR, JUN)}
    assert share[DEC] < 0.3 < share[MAR] < 0.6 and share[JUN] > 0.8


def test_windows_get_their_sun_in_winter():
    r = {d: solar.window_per_pv(d, 10, 5) for d in (DEC, MAR, JUN)}
    assert r[DEC] > 1.2 * r[MAR] and r[MAR] > 1.3 * r[JUN]
    # more north roof: more PV for the same sun in the windows, above all in summer
    assert solar.window_per_pv(JUN, 10, 5) / solar.window_per_pv(JUN, 10, 0) == pytest.approx(0.69, abs=0.03)
    assert solar.window_per_pv(DEC, 10, 5) / solar.window_per_pv(DEC, 10, 0) > 0.88


def test_owners_house():
    """The PV sensor measures 5 kWp south and 5 kWp north: learned 1.0–1.6 in winter, 0.4–0.7 in April and May."""
    g = {m: solar.gpv_start(1.0, 5, 5, int(30.4 * m - 15)) for m in range(1, 13)}
    assert 1.0 < g[11] < 1.6 and 1.0 < g[12] < 1.6 and 1.0 < g[1] < 1.6
    assert 0.4 < g[4] < 0.9 and 0.4 < g[5] < 0.8


def test_size_and_limits():
    a, b, c = (solar.gpv_start(0.6, k, 0, DEC) for k in (5, 10, 15))
    assert a == pytest.approx(2 * b) and b == pytest.approx(1.5 * c)
    assert solar.gpv_start(1.0, 0.5, 0, DEC) == solar.GPV_MAX and solar.gpv_start(0.3, 200, 0, JUN) == solar.GPV_MIN
    assert solar.gpv_start(1.0, 0, 0, DEC) is None
    assert solar.gpv_start(1.0, 0, 10, DEC) > solar.gpv_start(1.0, 10, 0, DEC)      # only a north roof


def test_other_places():
    north = solar.day_yield(DEC)
    location.apply({"latitude": -50.0}, save=False)
    south = solar.day_yield(JUN)                                           # winter there
    assert south["window"] == pytest.approx(north["window"], rel=0.02) and south["north"] == pytest.approx(north["north"], rel=0.02)
    location.apply({"latitude": 75.0}, save=False)
    assert solar.window_per_pv(DEC, 10, 0) is None                         # polar night
    assert wizard.estimate(wizard.HouseData(pv_south_kwp=10), DEC)["gpv"] == 0.6


def test_plane_adds_beam_and_sky():
    assert solar.on_plane(1.0, 0.0, 0.8, 0.4, 0.0) == pytest.approx(0.8)   # flat = the ground
    assert solar.on_plane(0.3, 0.95, 0.2, 0.2, 90.0) == pytest.approx(0.1)   # overcast: half the sky
    assert solar.on_plane(0.0, 0.0, 0.0, 0.0, 90.0) == 0.0


def test_assistant_uses_and_keeps_the_size(monkeypatch):
    e0 = wizard.estimate(wizard.HouseData(glazing="mittel"))
    assert e0["gpv"] == 0.6                                                # size unknown: as before
    e = wizard.estimate(wizard.HouseData(glazing="mittel", pv_south_kwp=5), DEC)
    assert e["gpv"] > 1.0 and {k: v for k, v in e.items() if k != "gpv"} == {k: v for k, v in e0.items() if k != "gpv"}
    monkeypatch.setattr(config, "PV_NORTH_KWP", 5.0)
    assert wizard.house_defaults()["pv_north_kwp"] == 5.0


def test_the_position_is_not_logged(caplog):
    location.reset()
    with caplog.at_level("INFO"):
        location.apply({"latitude": 51.2345, "longitude": 7.6789, "currency": "EUR"}, save=False)
    assert "EUR" in caplog.text and "51.2" not in caplog.text and "7.67" not in caplog.text
    assert location.latitude() == 51.2345
