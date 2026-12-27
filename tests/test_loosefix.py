"""0.119.0: one-time correction of values learned while the heat pump ignored the limit."""

import copy
import json
import os
from datetime import datetime, timezone

import pytest

from floortwin import config, freqlimit, heatcorr, loosefix

from .test_freqlimit import _profile

T0 = 1_798_000_000.0


@pytest.fixture(autouse=True)
def _setup(monkeypatch, tmp_path):
    prof = _profile()
    monkeypatch.setattr(freqlimit.hpprofile, "load", lambda: prof)
    new = {"thermal_power_entity": "sensor.heat", "hp_compressor_frequency_entity": "sensor.hz", "hp_freq_limit_enabled": True,
           "hp_freq_limit_window": True, "data_dir": str(tmp_path)}
    old = {k: getattr(config, k.upper()) for k in new}
    for k, v in new.items():
        config.set_option(k, v)
    yield prof
    for k, v in old.items():
        config.set_option(k, v)


def _case(prof, path):
    """Two hours at 40 Hz with 20 minutes at 70 Hz, a comparison every cycle; the 70-Hz ones are far off."""
    st, rows = {"offset": {}, "log": []}, []
    for i in range(12):
        t, f = T0 + 600.0 * i, 70 if i in (6, 7) else 40
        q = freqlimit.profile_heat(f, 3.0, prof) - (0.8 if f == 70 else 0.2)
        last = {"freq_hz": f, "temp_c": 3.0, "measured_kw": q, "ice_factor": 1.0, "error_kw": -0.2, "at": t - 60.0}
        freqlimit.learn_offset(st, f, 3.0, q - freqlimit.heat_at(f, 3.0, st, prof), 0.1, 0.15, prof)
        st["log"].append(dict(last, kind="heat", at=round(t - 60.0)))
        rows.append({"ts": datetime.fromtimestamp(t, tz=timezone.utc).isoformat(),
                     "freqlimit": {"status": "limiting", "hz": 40, "freq_now_hz": f, "learn": {"last": last}}})
    rows.append({"ts": "broken"})
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    st["window"] = {"t": T0 + 6600.0, "cur": None, "log": [
        {"start": T0, "end": T0 + 6600.0, "minutes": 110.0, "hz": 45.5, "temp": 3.0, "full": True, "factor": 1.0, "miss_kwh": -0.9},
        {"start": T0 - 9000.0, "end": T0 - 3000.0, "minutes": 100.0, "hz": 40.0, "temp": 3.0, "full": True, "factor": 1.0, "miss_kwh": 0.1}]}
    return st


def test_corrects_once_and_keeps_the_state_before(_setup, tmp_path):
    prof, path = _setup, str(tmp_path / "log.jsonl")
    st = _case(prof, path)
    before = copy.deepcopy(st)
    done = loosefix.once(st, path)
    assert done == {"comparisons": 12, "dropped": 2, "windows": 1}
    assert st["offset"]["2"] > before["offset"]["2"]                         # the far-off ones no longer pull it down
    assert {round(c["f"]) for c in heatcorr.cells(st)} == {40} and len(st["log"]) == 10
    w, other = st["window"]["log"]
    assert w["hz"] == pytest.approx(40, abs=0.1) and w["loose_min"] == pytest.approx(20, abs=1) and "factor" not in w
    assert w["miss_kwh"] == -0.9 and other == before["window"]["log"][1]     # the heat account stays
    kept = json.load(open(os.path.join(str(tmp_path), loosefix.BACKUP_FILE), encoding="utf-8"))
    assert kept["offset"] == before["offset"] and kept["window"] == before["window"]
    after = copy.deepcopy(st)
    assert loosefix.once(st, path) is None and st == after


def test_open_window(_setup, tmp_path):
    path = str(tmp_path / "log.jsonl")
    st = _case(_setup, path)
    st["window"].update(log=[], cur={"start": T0, "min": 110.0, "sf": 45.5 * 110.0, "miss": -0.9, "ctl_heat": 9.0, "ctl_base": 9.0, "ctl_min": 50.0})
    loosefix.once(st, path)
    cur = st["window"]["cur"]
    assert cur["sf"] / (cur["min"] - cur["loose_min"]) == pytest.approx(40, abs=0.1) and cur["ctl_min"] == 0.0 and cur["miss"] == -0.9


def test_only_with_the_calm_control_and_restored_on_an_error(_setup, tmp_path, monkeypatch):
    path = str(tmp_path / "log.jsonl")
    st = _case(_setup, path)
    before = copy.deepcopy(st)
    assert loosefix.once(st, str(tmp_path / "missing.jsonl")) is None and st == before
    config.set_option("hp_freq_limit_window", False)
    assert loosefix.once(st, path) is None and st == before
    config.set_option("hp_freq_limit_window", True)

    def broken(state, *_a):
        state["offset"].clear()
        raise ValueError("x")
    monkeypatch.setattr(loosefix, "correct", broken)
    with pytest.raises(ValueError):
        loosefix.once(st, path)
    assert {k: st[k] for k in before} == before and loosefix.once(st, path) is None
