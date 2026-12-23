"""0.106.1: Home Assistant comes before the history import wherever it has values of its own."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from floortwin import config, fit, history_overlay, import_ha, import_texts
from floortwin import influx_import as ii

T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)
HA0 = T0 + timedelta(days=4, hours=6, minutes=3, seconds=20)       # Home Assistant's first real value
END = T0 + timedelta(days=9)


class HA:
    """History from ``HA0`` on; ``series``: entity -> value(t)."""
    def __init__(self, series, step=10, lead=(), silent=False):
        self.series, self.step, self.lead, self.silent, self.calls = series, step, lead, silent, []

    def _times(self, start, end):
        t = HA0
        while t < min(end, END + timedelta(days=5)):
            if t >= start:
                yield t
            t += timedelta(minutes=self.step)

    def get_history_bulk(self, ids, start, end=None, timeout=120):
        self.calls.append((sorted(ids), start, end))
        if self.silent:
            return None
        out = []
        for e in ids:
            if e not in self.series:
                continue
            rows = [{"entity_id": e, "state": s, "last_changed": t.isoformat()} for t, s in self.lead if start <= t < end]
            rows += [{"entity_id": e, "state": str(self.series[e](t)), "last_changed": t.isoformat()}
                     for t in self._times(start, end)]
            if rows:
                out.append(rows)
        return out

    def get_attribute_history(self, entity, attribute, start, end=None, timeout=120):
        return [(t.isoformat(), 55.0) for t in self._times(start, end)]


def pv(t):
    return 3000.0 if 8 <= t.hour < 16 else 0.0


@pytest.fixture
def imported():
    """Nine days of room, outdoor, PV (half the plant) and humidity; the import covers all of them."""
    for k, v in {"indoor_temp_entity": "sensor.room", "outdoor_temp_entity": "sensor.outdoor",
                 "pv_power_entity": "sensor.pv", "openweathermap_temp_entity": "weather.home"}.items():
        config.set_option(k, v)
    lines = ["time,room,outdoor,pv,hum"]
    for m in range(0, 9 * 1440 + 1, 10):
        t = T0 + timedelta(minutes=m)
        lines.append(f"{t.isoformat()},{21.0 + (m % 20) / 1000},{2.0 + (m % 30) / 100},{pv(t) * 0.6},{80 + m % 3}")
    os.makedirs(ii.files_dir(), exist_ok=True)
    ii.save_upload("wide.csv", "\n".join(lines).encode())
    ii.analyse()
    m = ii.load_mapping()
    m["heating_only"] = False
    for col, target in {"room": "indoor_temp_entity", "outdoor": "outdoor_temp_entity", "pv": "pv_power_entity",
                        "hum": "openweathermap_temp_entity#humidity"}.items():
        m["assign"][col] = {"target": target, "factor": 1.0}
    ii.save_mapping(m)
    assert ii.build()["status"] == "ok"


SAME = {"sensor.room": lambda t: 21.0 + (t.minute % 20) / 1000, "sensor.outdoor": lambda t: 2.0 + (t.minute % 30) / 100, "sensor.pv": lambda t: pv(t) * 0.6}


def rows(ha, entity, start, end):
    raw = history_overlay.HistoryOverlay(ha).get_history_bulk([entity], start, end)
    return [(history_overlay._ts(r["last_changed"]), float(r["state"])) for r in raw[0]]


def test_home_assistant_wins_from_its_first_value(imported):
    ha = HA({"sensor.room": lambda t: 25.0, "sensor.outdoor": lambda t: 2.1})
    before = rows(ha, "sensor.room", HA0 - timedelta(hours=2), HA0 + timedelta(hours=2))
    assert all(v < 22 for _, v in before)                          # applied before 0.106.1: import first
    assert import_ha.update(history_overlay.HistoryOverlay(ha))["status"] == "ok"
    got = rows(ha, "sensor.room", HA0 - timedelta(hours=2), HA0 + timedelta(hours=2))
    cut = HA0.timestamp()
    assert {v > 24 for t, v in got if t >= cut} == {True} and {v < 22 for t, v in got if t < cut} == {True}
    assert min(t for t, v in got if v > 24) == pytest.approx(cut)
    assert [t for t, _ in got] == sorted({t for t, _ in got})
    ha.calls.clear()                                               # wholly before: still no request
    assert rows(ha, "sensor.room", T0, T0 + timedelta(days=1)) and not ha.calls
    assert all(v == 25.0 for _, v in rows(ha, "sensor.room", HA0 + timedelta(days=1), HA0 + timedelta(days=2)))


def test_sensor_without_history_keeps_the_import(imported):
    ha = HA({"sensor.room": lambda t: 25.0})
    import_ha.update(ha)
    assert set(ii.load_manifest()["ha"]) == {"indoor_temp_entity", "openweathermap_temp_entity#humidity"}
    got = rows(ha, "sensor.pv", HA0 + timedelta(days=1), HA0 + timedelta(days=2))
    assert max(v for _, v in got) == pytest.approx(1800.0)


def test_unavailable_is_no_value(imported):
    lead = [(T0 + timedelta(days=1, hours=h), s) for h, s in ((1, "unavailable"), (2, "unknown"), (3, ""))]
    import_ha.update(HA(dict(SAME), lead=lead))
    assert ii.load_manifest()["ha"]["pv_power_entity"]["from"] == pytest.approx(HA0.timestamp())
    assert np.isnan(import_ha._value("unavailable", True)) and import_ha._value("off", True) == 0.0


def test_stray_rows_long_ago_do_not_count(imported):
    import_ha.update(HA(dict(SAME), lead=[(T0 + timedelta(days=1, hours=3), "17.0")]))
    assert ii.load_manifest()["ha"]["indoor_temp_entity"]["from"] == pytest.approx(HA0.timestamp())


def test_attribute_history_hands_over_too(imported):
    ha = HA(dict(SAME))
    import_ha.update(ha)
    got = history_overlay.HistoryOverlay(ha).get_attribute_history(
        "weather.home", "humidity", HA0 - timedelta(hours=1), HA0 + timedelta(hours=1))
    assert {v for t, v in got if history_overlay._ts(t) >= HA0.timestamp()} == {55.0}
    assert all(v >= 80 for t, v in got if history_overlay._ts(t) < HA0.timestamp()) and len(got) > 10


def test_another_entity_does_not_inherit_the_hand_over(imported):
    ha = HA(dict(SAME))
    import_ha.update(ha)
    config.set_option("pv_power_entity", "sensor.pv_new")
    assert history_overlay.coverage("pv_power_entity")[1] == pytest.approx(END.timestamp())


def test_no_answer_changes_nothing(imported):
    man = ii.load_manifest()
    assert import_ha.update(HA(dict(SAME), silent=True))["status"] == "error"
    assert ii.load_manifest() == man


def test_a_half_plant_and_other_rooms_are_reported(imported):
    ha = HA(dict(SAME, **{"sensor.room": lambda t: 21.26 + (t.minute % 20) / 1000, "sensor.pv": pv}))
    res = import_ha.update(ha)
    assert res["differs"] == ["indoor_temp_entity", "pv_power_entity"]
    c = ii.load_manifest()["check"]
    assert c["pv_power_entity"]["rel"] == pytest.approx(-0.4, abs=0.02)
    assert c["indoor_temp_entity"]["diff"] == pytest.approx(-0.26, abs=0.01)
    room, sun = import_texts.check_texts(c)
    assert room.startswith("Raumtemperatur: Der Import liegt im Mittel 21,00 °C") and "40 % unter" in sun and "Wechselrichter" in sun
    from floortwin.web import settings
    m = settings.import_view()["manifest"]
    assert len(m["check"]) == 2 and m["ha_known"]
    assert {r["ha_from"] for r in m["targets"]} == {"05.11.2026"}


def test_equal_values_give_no_warning(imported):
    assert import_ha.update(HA(dict(SAME)))["differs"] == []
    assert set(ii.load_manifest()["check"]) == {"indoor_temp_entity", "outdoor_temp_entity", "pv_power_entity"}


def test_a_sensor_that_stands_still_is_not_compared(imported):
    import_ha.update(HA(dict(SAME, **{"sensor.room": lambda t: 25.0 + 0.1 * (t.minute % 2),
                                      "sensor.outdoor": lambda t: 9.0})))
    assert "outdoor_temp_entity" not in ii.load_manifest()["check"]


def test_too_little_in_common_gives_no_statement():
    t = np.arange(0, 20 * 3600, 600.0)
    assert import_ha.compare("temp", (t, t * 0 + 20), (t, t * 0 + 25), 0, 20 * 3600) is None
    t = np.arange(0, 48 * 3600, 600.0)
    assert import_ha.compare("power", (t, t * 0 + 10.0), (t, t * 0 + 40.0), 0, 48 * 3600) is None     # 2 kWh
    assert import_ha.compare("power", (t, t * 0 + 900.0), (t, t * 0 + 500.0), 0, 48 * 3600)["differs"]


def test_sensor_change_searches_again(imported, monkeypatch):
    seen = []
    monkeypatch.setattr(import_ha, "update", lambda ha: seen.append(ha) or {"status": "ok"})
    monkeypatch.setattr(fit, "ingest", lambda ha, store, **k: (store, {"status": "ok"}))
    fit.run(do_fit=False, ha_client=HA(dict(SAME)))
    assert len(seen) == 1


def _run(monkeypatch, ha):
    """One nightly run without a fit; returns (summary, rows of the store that ingest was given)."""
    given = []
    monkeypatch.setattr(fit, "ingest", lambda ha, store, **k: (given.append(len(store)) or store, {"status": "ok"}))
    return fit.run(do_fit=False, ha_client=ha), given[0]


def _store_with_rows():
    from floortwin import data as tdd
    idx = tdd.grid_index(T0, T0 + timedelta(hours=6))
    store = fit.empty_store().reindex(idx)
    store["RT"] = 21.0
    fit.save_store(store)
    return len(fit.load_store())


def test_an_old_import_gets_its_hand_over_at_night(imported, monkeypatch):
    n = _store_with_rows()
    assert n and not import_ha.known()
    res, given = _run(monkeypatch, HA(dict(SAME)))
    assert given == 0 and res["import_handover"]["replaced"] == 4                # rebuilt from Home Assistant
    assert res["sensor_change"] == {"history_import": [None, "home_assistant"]} and import_ha.known()
    _store_with_rows()
    res, given = _run(monkeypatch, HA(dict(SAME)))                                # known: no second search
    assert given == n and "import_handover" not in res and "sensor_change" not in res


def test_a_failed_search_keeps_the_store_and_tries_again(imported, monkeypatch):
    n = _store_with_rows()
    for _ in range(2):
        ha = HA(dict(SAME), silent=True)
        res, given = _run(monkeypatch, ha)
        assert given == n and res["import_handover"]["status"] == "error" and ha.calls
        assert "sensor_change" not in res and not import_ha.known()


def test_nothing_in_home_assistant_yet_needs_no_rebuild(imported, monkeypatch):
    n = _store_with_rows()
    ha = HA({})
    ha.get_attribute_history = lambda *a, **k: []
    res, given = _run(monkeypatch, ha)
    assert given == n and res["import_handover"]["replaced"] == 0 and import_ha.known()


def test_no_import_no_search(monkeypatch):
    assert import_ha.known()
    res, _ = _run(monkeypatch, HA(dict(SAME)))
    assert "import_handover" not in res


def test_the_export_shows_the_hand_over(imported):
    import io
    import json
    import zipfile

    from floortwin import export
    import_ha.update(HA(dict(SAME)))
    zf = zipfile.ZipFile(io.BytesIO(export.build_zip()))
    man = json.loads(zf.read("state/import_manifest.json"))
    assert man["ha"]["indoor_temp_entity"]["entity"] == "sensor.room" and "check" in man
    assert set(man["targets"]["pv_power_entity"]) == {"entity", "from", "to", "points"}


# -- older times in a Home Assistant export -----------------------------------------------------------
def read(tmp_path, lines):
    p = tmp_path / "history.csv"
    p.write_text("\n".join(["entity_id,state,last_changed", *lines]))
    return ii.read_files([str(p)])[0]


def test_hourly_means_belong_to_the_hour_before(tmp_path):
    """The export stamps an hourly mean with the end of its hour, a single reading with its own time."""
    s = read(tmp_path, ["sensor.pv,200,2026-10-06T06:00:00.000Z", "sensor.pv,2000,2026-10-06T07:00:00.000Z",
                        "sensor.pv,4100,2026-10-06T10:00:00.000Z",                # unchanged hours are left out
                        "sensor.pv,3000,2026-10-06T10:20:31.250Z",
                        "sensor.other,1,2026-10-06T07:00:00.000Z", "sensor.other,2,2026-10-06T07:12:00.000Z"])
    iso = lambda x: [datetime.fromtimestamp(v, tz=timezone.utc).strftime("%H:%M:%S") for v in x["t"]]
    assert iso(s["sensor.pv"]) == ["05:00:00", "06:00:00", "09:00:00", "10:20:31"]
    assert iso(s["sensor.other"]) == ["07:00:00", "07:12:00"]


def test_readings_every_ten_minutes_keep_their_time(tmp_path):
    t = [T0 + timedelta(minutes=10 * i) for i in range(20)]
    s = read(tmp_path, [f"sensor.room,{20 + i / 10},{x.isoformat()}" for i, x in enumerate(t)])
    assert list(s["sensor.room"]["t"]) == [x.timestamp() for x in t]
