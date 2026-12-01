# Plan: the screed as a heat storage (price / PV planner)

Status: **planned** (2026-12-01). Replaces the flat target offsets of 0.7 once it is proven in
shadow mode.

## Summary
Today the PV and price offsets only shift the room target by a fixed amount *now*. They do not
look at *when* heat is cheapest over the next day, and they do not know how much the house can
store.

The planner plans the heat pump's heat **hour by hour for the next 12–24 h**. It uses:
- electricity prices (Tibber);
- the PV forecast minus household consumption;
- the outdoor forecast (COP);
- the two-node model.

Its goal is the lowest electricity cost while the room stays inside a comfort band. Controller C
then executes the resulting screed-target schedule. The add-on charges the screed (and the room)
in PV and cheap hours, and coasts through expensive ones.

## How much can be stored? (reference installation, 0 °C outside)
| | Value |
|---|---|
| Daily heat demand | ≈ 0.128 kW/K × 22.3 K × 24 h ≈ **69 kWh th** (≈ 15 kWh el at COP 4.6) |
| Room band +0.5 K | Cr 28.7 kWh/K × 0.5 K ≈ **14 kWh th** |
| Screed lift for that | Cs 6.1 kWh/K × ≈ 0.6 K ≈ 4 kWh th |
| Usable storage | ≈ **15–20 kWh th ≈ 3.5–4.5 kWh el**, i.e. 20–30 % of a winter day can be shifted |
| Extra loss of +0.5 K | U × 0.5 K ≈ 0.06 kW ≈ 1.5 kWh th/day (≈ 2 % of the demand) |
| COP penalty of a higher supply | roughly 2–3 %/K (to be learned, see phase 6) |

In winter, PV (≤ 1.5 kW electrical in the owner's December data) covers a good part of the heat
pump at midday. The value therefore comes mostly from **shifting into PV hours** and from cheap
night/day prices. In spring and autumn PV can cover most of the heat demand.

## Planner (LP, receding horizon)
- **Grid:** hourly, horizon `storage_horizon_hours` (default 24; shortened to the hours with
  known prices, at least 12).
- **Decision variables per hour:**
  - heat into the floor Q_h ∈ [0, p_max];
  - electricity split into P_pv,h (PV surplus) + P_grid,h, with P_pv,h ≤ surplus_h.
- **Model:** the two-node model with the observer state as the start. It is linear in Q, so the
  room T_r,h and the screed T_s,h are linear functions of Q (precomputed response matrices).
  Outdoor, PV gain, fireplace (remaining burn time) and decaying disturbance come from the same
  inputs as controller C.
- **Electricity:** P_pv,h + P_grid,h = Q_h / COP_h, with COP_h from the learned COP line at the
  forecast outdoor temperature, corrected for the planned supply temperature (iterated twice:
  plan → supply → COP → plan).
- **Cost:** Σ_h (feed_in · P_pv,h + price_grid,h · P_grid,h) + comfort penalty
  (|T_r,h − target| outside a dead zone) + a small smoothness term (fewer compressor starts).
  - PV is not free: it costs the feed-in tariff it would otherwise earn.
- **Constraints:**
  - room within [target − `storage_band_low_k`, target + `storage_band_high_k`];
  - screed ≤ `storage_max_screed_c`;
  - supply = T_s + Q/(η·ṁcp) ≤ `clamp_max_abs`;
  - the first hour respects the already measured state.
- **Solver:** `scipy.optimize.linprog` (HiGHS). There are about 100 variables; well below 100 ms
  per run.
- **Re-planning:** every cycle with the current observer state; the plan is kept stable within
  the hour (hysteresis) to avoid jitter.
- **Fallbacks:**
  - no prices → PV only;
  - no PV forecast → prices only;
  - neither, infeasible or solver error → controller C with the flat offsets (current behaviour),
    with a log line and status attribute.

## Execution by controller C
- The plan gives a room-target trajectory and a screed-target trajectory. C uses the planned
  screed target of the current hour as its feed-forward, instead of the steady state with flat
  offsets.
- C's feedback (Kp · error, integral) acts on the deviation from the **planned** room temperature,
  so disturbances are still corrected.
- The flat target offsets (`price_*_offset_k`, `pv_offset_k`) stay as the fallback and are
  ignored while a valid plan exists.

## Outputs
- `sensor.floortwin_storage_plan`. The state is the planned heat this hour [kWh]. Attributes:
  - per hour: heat, electricity (PV / grid), cost, room and screed;
  - expected cost of the plan vs the baseline without storage (same model) → **expected savings
    €/day**.
- The load forecast (`sensor.floortwin_wp_load_forecast`) uses the planned electricity, so EOS
  Connect sees the shifted load.
- Dashboard: chart of the plan (heat, room band, prices, PV) and the savings.
- Log line per cycle: the plan for the next hours in short form.

## Options (new)
| Option | Default | Meaning |
|---|---|---|
| `storage_mode` | `off` | `off` / `shadow` (plan, log and sensor only) / `active` (C follows the plan) |
| `storage_horizon_hours` | 24 | planning horizon |
| `storage_band_low_k` | 0.1 | allowed undershoot of the target |
| `storage_band_high_k` | 0.5 | allowed overshoot for charging |
| `storage_max_screed_c` | 29 | screed limit (comfort / floor) |
| `storage_comfort_weight` | tbd | penalty per K·h outside the dead zone, vs. € |

## Phases
1. **Planner core** (`app/floortwin/storage.py`):
   - LP with response matrices;
   - tests: flat prices → no shift; cheap/PV hours → charge before, coast after; constraints
     (band, screed, supply) hold; infeasible → fallback; closed-loop check on the simulated
     house.
2. **Shadow:**
   - `storage_mode: shadow`;
   - sensor, log, dashboard chart, expected savings vs baseline;
   - record plan vs actual.
3. **Offline evaluation:** replay over the stored grid with recorded Tibber prices (HA history of
   the price entity, or the Tibber cache) and PV. Measure the cost saving, comfort (time in band)
   and the number of compressor starts compared with the flat offsets.
4. **Load forecast from the plan** (EOS Connect sees the shifted load).
5. **Active:**
   - `storage_mode: active`, C follows the plan;
   - first during the day (`active_hours`), then around the clock;
   - success criteria: comfort as before (≥ 90 % within the band), the expected saving actually
     reached, no more compressor starts.
6. **COP vs supply temperature:** learn the COP in 2-D bins (outdoor × supply) so the planner knows
   the penalty of charging with a higher supply. Until then, a fixed `storage_cop_per_k` (≈ −2.5 %/K).

## Risks
- **Model error:** a too aggressive plan could undershoot the room. Mitigations:
  - the band constraints;
  - C's feedback on the planned room temperature;
  - re-planning every cycle;
  - the first-hour hysteresis.
- **Compressor behaviour:** the minimum modulation (about 1.5 kW electrical in cooling, to be
  checked for heating) and start/stop. Small planned powers are shifted into blocks via the
  smoothness penalty, and the NIBE degree minutes still decide.
- **Partial price data before 13:00:** the horizon shortens to the known prices; PV is planned
  further ahead with the grid price assumed at the daily mean.
- **Interaction with EOS Connect:** EOS optimises the battery and household with our load
  forecast. If EOS also charges the battery from PV, the PV surplus is counted twice. The
  surplus definition must be agreed with EOS (open question).

## Open questions for the owner
1. Is there a **home battery** managed by EOS Connect? If yes, should the planner use only PV that
   would otherwise be exported (after battery charging), or compete with the battery?
2. **Comfort band:** is −0.1 / +0.5 K around the target acceptable? What is the maximum room
   temperature you accept?
3. Are a **grid power / export sensor** and a **Tibber price entity with history** available?
   Measured export would be a better PV-surplus signal than forecast minus household, and the
   price history is needed for the offline evaluation.
4. Is the feed-in tariff of 0.079 €/kWh correct?
