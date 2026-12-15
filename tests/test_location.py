"""0.79.0: time zone, longitude and currency come from Home Assistant's config."""

import time

import numpy as np
import pytest

from floortwin import config, i18n, location
from floortwin import model as tn


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FLOORTWIN_KEEP_TZ", "1")
    location.reset()
    yield
    location.reset()


def test_defaults_keep_the_old_behaviour(monkeypatch):
    monkeypatch.delenv("TZ", raising=False)
    assert location.solar_noon_utc_h() == pytest.approx(tn.SOLAR_NOON_UTC_H)
    assert location.currency_symbol() == "€"
    assert location.time_zone() == "Europe/Berlin"


def test_values_from_home_assistant_are_used_and_saved():
    loc = location.apply({"time_zone": "Europe/London", "longitude": -2.0, "currency": "GBP", "language": "en"})
    assert loc["time_zone"] == "Europe/London"
    assert location.solar_noon_utc_h() == pytest.approx(12.0 + 2.0 / 15.0)
    assert location.currency_symbol() == "£"
    location.reset()
    assert location.load_saved()["currency"] == "GBP"


def test_bad_values_are_ignored():
    location.apply({"time_zone": "Mars/Base", "longitude": "x", "currency": ""})
    assert "time_zone" not in location.apply({})
    assert location.longitude() == location.DEFAULT_LONGITUDE


def test_afternoon_follows_the_longitude():
    noon_utc_10h30 = 10.5 * 3600.0
    location.apply({"longitude": 7.5})                   # noon 11:30 UTC
    assert tn.afternoon(noon_utc_10h30) == 0.0
    location.apply({"longitude": 30.0})                  # noon 10:00 UTC
    assert tn.afternoon(noon_utc_10h30) == 1.0


def test_texts_show_the_currency():
    location.apply({"currency": "CHF"})
    assert "CHF" in i18n.t("{v} €", lang="de", v=1) and "€" not in i18n.t("{v} €", lang="de", v=1)


def test_process_time_zone_is_set(monkeypatch):
    monkeypatch.delenv("FLOORTWIN_KEEP_TZ")
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    try:
        location.apply({"time_zone": "Asia/Tokyo"})
        assert time.localtime(0).tm_hour == 9
    finally:
        monkeypatch.setenv("TZ", "UTC")
        time.tzset()
