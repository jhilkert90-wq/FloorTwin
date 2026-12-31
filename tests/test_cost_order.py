"""Owner's test scenario (2026-12-31): the heating curve is the dearest, FloorTwin's own control without storage
(controller C) comes next, the storage plan is the cheapest – as long as all three hold the same comfort.

The planning reserve is comfort the plan pays for and controller C does not.  From a house at its target the order
holds with it; the last test keeps the owner's case in which it did not."""

import numpy as np
import pytest

from floortwin import config, loadforecast as lf, model as tn, storage

H, S6 = 24, storage.STEPS_PER_H
P = tn.TwoNodeParams(cr=27.7, cs=6.4, r=0.988, u=0.123, gpv=1.19, bl=0.245, gfp=3.26, q0=0.0, s0=-0.39, eta=0.97, kv=0.42)
SHAPE = np.array([0.24, 0.23, 0.22, 0.22, 0.23, 0.25, 0.29, 0.32, 0.31, 0.28, 0.25, 0.24,
                  0.23, 0.24, 0.26, 0.29, 0.33, 0.36, 0.35, 0.32, 0.29, 0.27, 0.26, 0.25])     # €/kWh by hour of day


def _day(start, mean, swing, sun_kw, gain_kw, valve, dhw=False, reserve=0.0, room=22.3, cooled=0.0):
    for k, v in (("price_cheap_offset_k", 0.2), ("price_expensive_offset_k", 0.1), ("pv_offset_k", 0.5)):
        config.set_option(k, v)
    hod = (start + (np.arange(H * S6) + 0.5) / S6) % 24
    ta = mean + swing * np.cos((hod - 14.0) / 24.0 * 2 * np.pi)
    sun = sun_kw * np.clip(np.sin((hod - 9.0) / 7.0 * np.pi), 0.0, None) * ((hod > 9) & (hod < 16))
    gain, share = gain_kw + sun, np.full(H * S6, float(valve))
    price = [float(SHAPE[(start + h) % 24]) for h in range(H)]
    surplus = [float(v) for v in storage.hourly_means(sun, H)]
    ss = tn.steady_state(P, 22.3, float(ta[:12].mean()), gain_kw - P.kv * valve)
    base = lf.simulate_heat(P, room, ss["slab"] - cooled, ta, gain, 22.3, valve=share)
    hot = {"fixed_occ": [1.0, 0.1] + [0.0] * 22, "fixed_el_kwh": [1.6, 0.15] + [0.0] * 22, "fixed_rate_kw": 5.9} if dhw else None
    return storage.plan(P, room=room, screed=ss["slab"] - cooled, ta=ta, gain=gain, target=22.3, prices=price, pv_surplus_kw=surplus,
                        cop=[3.6 + 0.08 * float(t) for t in storage.hourly_means(ta, H)], baseline_heat=base, valve=share,
                        running_now=not dhw, dhw=hot, band={"reserve_k": reserve})


def _costs(r):
    """Curve, controller C, plan – the plan with the value of the heat it leaves in the house."""
    return r["curve_cost_eur"], r["baseline_cost_eur"], r["plan_cost_eur"] - r["stored_diff_eur"]


@pytest.mark.parametrize("reserve", [0.0, 0.1])
@pytest.mark.parametrize("start", [0, 7, 13, 18])
@pytest.mark.parametrize("name, day", [
    ("cold and sunny", dict(mean=-5.0, swing=4.0, sun_kw=2.0, gain_kw=0.3, valve=0.0)),
    ("mild and grey", dict(mean=5.0, swing=2.0, sun_kw=0.4, gain_kw=0.3, valve=0.0)),
    ("basement valve open", dict(mean=1.0, swing=2.5, sun_kw=1.0, gain_kw=0.3, valve=1.0)),
    ("hot water now", dict(mean=1.0, swing=2.5, sun_kw=1.0, gain_kw=0.3, valve=1.0, dhw=True)),
])
def test_curve_dearest_then_controller_c_then_storage(reserve, start, name, day):
    r = _day(start, reserve=reserve, **day)
    assert r["status"] == "ok"
    curve, without, plan = _costs(r)
    assert curve > without > plan, (name, start, reserve, curve, without, plan)


def test_reserve_after_a_pause_can_make_the_plan_dearer():
    """Owner's plan of 31 Dec, 13:04: screed cooled down by a pause, hot water first, a dear evening ahead.  With the
    reserve of 0.1 K (= the whole lowering) the plan has to hold the target at high power (3.85 € against 3.46 €),
    controller C lets the room drop a little.  Without the reserve the order is right again: no error of the costs."""
    day = dict(mean=1.0, swing=2.5, sun_kw=1.0, gain_kw=0.3, valve=1.0, dhw=True, cooled=1.0)
    curve, without, plan = _costs(_day(13, reserve=0.0, **day))
    assert curve > without > plan
    r = _day(13, reserve=0.1, **day)
    _, without_r, plan_r = _costs(r)
    assert without_r == pytest.approx(without) and plan_r > without_r
    assert min(r["room_end_of_hour"]) > min(r["baseline_room_end_of_hour"])                 # what the money buys
