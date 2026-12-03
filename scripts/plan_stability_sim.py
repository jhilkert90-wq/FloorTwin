"""Closed-loop test of the storage plan's stability (0.30.0, developer tool).

Re-plans every 5 min from a saved ``plan_inputs.json`` (analysis export, ``state/``) with noisy room,
gain and PV forecasts, executes hour 0 on a simulated house (start after 15 min of positive plan)
and prints plan change, withdrawn starts, starts, stops of young runs and cost (adjusted for the
stored heat at the end) as JSON.

    python scripts/plan_stability_sim.py options.json plan_inputs.json CHANGE FILTERED SEED [PROTECT]

CHANGE = storage_plan_change_eur_per_kwh, FILTERED = 1 smooth room / 0 raw, PROTECT = 1 young runs
keep running.  Noise: env GN (gain random walk, default 0.08), PN (PV, default 0.2).
"""
import json, sys, statistics, os
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'app'))
from floortwin import config, storage, model as tn, loadforecast as lf

def setup(opts_path):
    opts = json.load(open(opts_path))
    for k, v in opts.items():
        try: config.set_option(k, v)
        except Exception: pass

def run(inp, change, filtered, seed, protect=True, hours_sim=24, cyc_min=5, start_delay_min=15, noise_room=0.02):
    rng = np.random.default_rng(seed)
    config.set_option("storage_plan_change_eur_per_kwh", change)
    from dataclasses import fields
    known = {f.name for f in fields(tn.TwoNodeParams)}
    p = tn.TwoNodeParams(**{k: float(v) for k, v in inp['params'].items() if k in known})
    SPH = storage.STEPS_PER_H
    H = 24
    tile = lambda a, n: np.resize(np.asarray(a, float), n)
    N = (hours_sim + H + 1) * SPH
    ta_true, gain_true = tile(inp['ta'], N), tile(inp['gain'], N)
    kp = [v for v in inp['prices'] if v is not None]
    price_h = tile([v if v is not None else sum(kp) / len(kp) for v in inp['prices']], hours_sim + H + 2)
    pv_h = tile(inp['pv_surplus_kw'], hours_sim + H + 2)
    cop_h = tile(inp['cop'], hours_sim + H + 2)
    lim = inp['heat_limits']
    room, screed = float(inp['room']), float(inp['screed'])
    filt = room
    prev = None; prev_t = None; announced = False
    running = False; pos_since = None; run_since = None
    min_run = float(config.STORAGE_MIN_RUN_HOURS)
    changes, withdrawn, starts, young_stops, cost, below, above = [], 0, 0, 0, 0.0, 0.0, 0.0
    gain_bias = 0.0
    steps_per_cyc = cyc_min // 10 if cyc_min >= 10 else None
    t_min = 0
    sub = cyc_min / 60.0
    while t_min < hours_sim * 60:
        k = int(t_min // 10)                     # 10-min step index
        hfrac = t_min / 60.0
        meas = round(room + rng.normal(0, noise_room), 2)
        filt = filt + 0.25 * (meas - filt)       # observer-like smoothing
        r0 = filt if filtered else meas
        gain_bias = 0.8 * gain_bias + rng.normal(0, float(os.environ.get('GN', '0.08')))
        ta = ta_true[k:k + H * SPH]
        gain = gain_true[k:k + H * SPH] * (1 + gain_bias)
        hi = int(hfrac + 0.5)                    # clock hour of block mid (approx.)
        prices = list(price_h[hi:hi + H])
        pv = list(pv_h[hi:hi + H] * np.clip(1 + rng.normal(0, float(os.environ.get('PN', '0.2')), H), 0, None))
        cop = list(cop_h[hi:hi + H])
        base = lf.simulate_heat(p, r0, screed, ta, gain, float(inp['target']), 0.0,
                                (float(config.CLAMP_MIN_ABS), float(config.CLAMP_MAX_ABS)))
        prev_heat = storage.shift_plan(prev, (t_min - prev_t) / 60.0, H) if prev is not None else None
        left = max(0.0, min_run - (t_min - run_since) / 60.0) if (running and protect) else 0.0
        limits = {kk: (list(np.resize(v, H)) if isinstance(v, list) else v) for kk, v in lim.items()}
        r = storage.plan(p, room=r0, screed=screed, ta=ta, gain=gain, target=float(inp['target']), prices=prices,
                         pv_surplus_kw=pv, cop=cop, baseline_heat=base, running_now=running, heat_limits=limits,
                         prev_heat=prev_heat, run_hours_left=left)
        q0 = r['heat_kw'][0]
        if prev_heat is not None:
            changes.append(storage.plan_change_kwh(r['heat_kw'], prev_heat, 6))
        if announced and not running and q0 < 0.05:
            withdrawn += 1
        announced = (not running) and q0 >= 0.05
        prev, prev_t = r['heat_kw'], t_min
        # execute: the compressor starts after start_delay of positive plan
        if q0 >= 0.05:
            pos_since = t_min if pos_since is None else pos_since
            if not running and t_min - pos_since >= start_delay_min:
                running, run_since = True, t_min; starts += 1
        else:
            if running and (t_min - run_since) < min_run * 60:
                young_stops += 1
            running, pos_since = False, None
        q = q0 if running else 0.0
        # truth for the cycle (sub-steps of 10 min, fraction)
        nsteps = max(1, cyc_min // 10) if cyc_min >= 10 else 1
        frac = cyc_min / 10.0 if cyc_min < 10 else 1.0
        for j in range(nsteps):
            tr, ts = tn.simulate(p, room, screed, ta_true[k + j:k + j + 1], gain_true[k + j:k + j + 1], power=np.array([q]))
            room = room + (tr[-1] - room) * frac; screed = screed + (ts[-1] - screed) * frac
        el = q * sub / cop[0]
        pv_used = min(el, pv_h[hi] * sub)
        cost += (el - pv_used) * price_h[hi] + pv_used * float(config.FEED_IN_TARIFF_EUR_KWH)
        tgt = float(inp['target'])
        below += max(0.0, tgt - float(config.PRICE_EXPENSIVE_OFFSET_K) - room) * sub
        above += max(0.0, room - tgt - float(config.PV_OFFSET_K)) * sub
        t_min += cyc_min
    e_end = p.cr * room + p.cs * screed
    e_ref = p.cr * float(inp['room']) + p.cs * float(inp['screed'])
    heat_price = float(np.mean(price_h[:hours_sim])) / float(np.mean(cop_h[:hours_sim]))
    cost_adj = cost + (e_ref - e_end) * heat_price
    return dict(protect=protect, cost_adj=round(cost_adj, 2), change=change, filtered=filtered, seed=seed, median_change=round(statistics.median(changes), 2),
                p90_change=round(sorted(changes)[int(0.9 * len(changes))], 2), withdrawn=withdrawn, starts=starts,
                young_stops=young_stops, cost=round(cost, 2), below_kh=round(below, 3), above_kh=round(above, 3),
                end_room=round(room, 2), end_screed=round(screed, 2))

if __name__ == '__main__':
    setup(sys.argv[1]); inp = json.load(open(sys.argv[2]))
    change, filtered, seed = float(sys.argv[3]), sys.argv[4] == '1', int(sys.argv[5])
    protect = len(sys.argv) < 7 or sys.argv[6] == '1'
    print(json.dumps(run(inp, change, filtered, seed, protect)))
