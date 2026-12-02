# Plan: the screed as a heat storage (price / PV planner)

Status: **phases 1, 2, 4, 5 and 6 done (0.8.0 shadow, 0.10.0 active, 0.22.0 COP vs supply)**; phase 3 (offline replay) open; owner decisions of 2026-12-01 included. Replaces the flat target offsets of
0.7 once it is proven in shadow mode.

## Owner decisions (2026-12-01)
| Topic | Decision |
|---|---|
| Comfort band | Use the **existing offset options**; no new band options. Since 0.13.0 the offsets are *only* the band: they never shift the target directly, in any `storage_mode` (owner, 2026-12-01: "either on or off"). |
| Band below the target | down to target − `price_expensive_offset_k` (−0.1 K) |
| Grid charging | up to target + `price_cheap_offset_k` (+0.1 K) |
| PV charging | up to target + `pv_offset_k` (+0.5 K) |
| PV surplus | PV forecast − household consumption (`household_power_offset_kw`) |
| Grid export | Measured grid export is **not** used: EOS Connect also charges the battery from the grid, and a small morning surplus would mislead it. |
| Home battery | The battery exists and is managed by EOS Connect. It is **ignored** by the planner. |
| EOS Connect | EOS also plans the heat pump consumption. The load forecast built from the plan is the interface, so both see the same shifted load. |
| Feed-in tariff | 0.079 €/kWh is correct. |
| Prices | `tibber.get_prices` via HA, as in the legacy add-on and FloorTwin 0.7: quarter hours merged to hours. The `tibber prices` entity (attribute `data`: `start_time`, `price_per_kwh`, 15 min) is a source for the offline evaluation. |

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
  - room ≥ target − `price_expensive_offset_k`;
  - room ≤ target + `price_cheap_offset_k` in general;
  - room ≤ target + `pv_offset_k` in hours that hold PV-charged heat. That means from the first
    hour with PV surplus until the planned room is back below target + `price_cheap_offset_k`.
    This is implemented as an hourly upper bound: PV surplus hours plus the following hours up to
    `storage_horizon_hours`. The cost term keeps grid power from using the higher band, because
    grid charging pays the grid price while the PV-charged part pays the feed-in tariff;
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
- The flat target offsets (`price_*_offset_k`, `pv_offset_k`) stay as the fallback. While a valid
  plan exists, they are used only as the comfort band (see "Owner decisions").

## Outputs
- `sensor.floortwin_storage_plan`. The state is the planned heat this hour [kWh]. Attributes:
  - per hour: heat, electricity (PV / grid), cost, room and screed;
  - expected cost of the plan vs the baseline without storage (same model) → **expected savings
    €/day**.
- The load forecast (`sensor.floortwin_wp_load_forecast`) uses the planned electricity, so EOS
  Connect sees the shifted load.
- Dashboard: chart of the plan (heat, room band, prices, PV) and the savings.
- Log line per cycle: the plan for the next hours in short form.

## Implementation notes (phases 1–2)
- **COP and supply:** instead of iterating the COP correction (which did not converge and
  produced bang-bang 0/8 kW plans), the electricity per hour is a convex function of the heat:
  el(Q) = Q/COP0 · (1 + k·max(0, Q − Q_base)/kw). It is modelled exactly with 0.5-kW segments,
  and the plans became smooth (3–5 kW).
- **Baseline:** it is used as hourly blocks so that it is exactly feasible for the LP.
- **Comfort spend:** a slightly negative money saving (tenths of a cent) is the plan buying
  comfort where the baseline dips below the target.
- **Result** on a 0 °C day with the owner's prices of 2026-12-01: ≈ 0.12 €/day saving. The room
  pre-charges to 22.35 °C and coasts to 22.2 °C (band ±0.1 K); PV charges up to the +0.5 K band.
- **Upper limits** are max(band, baseline room), and the same for the screed. A room above the
  band anyway (fireplace, sun) is no violation, and the baseline stays feasible. The owner's
  2026-12-01 case (room 22.7 °C with the fire burning) gave −0.13 €/day and 6.6 K·h "violation"
  with plain band limits, and +0.15 €/day with no violation after the fix (0.8.3).
- **Smoothing (0.9.0):** `storage_smoothing_eur_per_kw` (0.01 €/kW) charges every kW change of
  the planned heat between hours. The owner's plan of 2026-12-01 12:11 (room 22.73 °C, above the
  band) zig-zagged 0 / 1.8 / 0 kW for ~1 ct price differences; with smoothing the plan is as
  smooth as the baseline and loses ≈ 0.2 ct. A real shift (cheap → expensive block) keeps
  ≈ 0.34 of 0.37 € in the test case.
- **Minimum modulation** (owner's NIBE data 2026-11-30/12-01): ≈ 0.4 kW electrical,
  1.5–2 kW thermal; the compressor runs for hours at that level. Hourly plans below that are
  part-hour runs. Not modelled as a constraint (it would make the LP a MILP); smoothing covers the
  zig-zag case.
- **Active (0.10.0, owner's request):** the owner wants the offsets only through the planner. With
  `storage_mode: active` the outlet follows the planned heat of the current hour (re-planned every
  10 min), the flat offsets are not applied and only form the band, and the load forecast contains
  the planned heat. C's feedback on the planned room (described above) was not needed: re-planning
  from the observer state already closes the loop.
- **Closed loop on the simulated house** (0 °C, prices 0.30 night / 0.45 7–11 and 17–20 / 0.38
  otherwise, second day of 48 h, stored heat at the end of the window valued at 0.38 €/4.6):
  C without offsets 6.03 €, flat offsets 5.88 €, storage active 5.84 €. Without that correction the
  window boundary hides 3.3 kWh stored heat and active looks worse (6.11 €) – a pitfall for any
  comparison.
- **Smoothing default lowered to 0.002 €/kW (0.10.0):** with 0.01 the plan stayed flat for a
  0.38 → 0.45 € afternoon shift worth ≈ 5 ct when only 12 price hours were known; 0.002 keeps
  4.4 of 4.8 ct and still removes the 1-ct zig-zag completely.
- **Price data end (0.9.0):** hours after the published Tibber prices are unknown (they had the
  last price, so `prices_known_hours` showed 24 before 13:00).

## Options (new)
| Option | Default | Meaning |
|---|---|---|
| `storage_mode` | `off` | `off` / `shadow` (plan, log and sensor only) / `active` (the outlet follows the plan, 0.10.0) |
| `storage_max_screed_c` | 29 | screed limit |
| `storage_comfort_weight` | 0.05 | €/(K·h) below the target |
| `storage_cop_per_k` | 0.025 | COP loss per K of extra supply |
| `storage_horizon_hours` | 24 | planning horizon |
| `storage_smoothing_eur_per_kw` | 0.002 | € per kW change of the planned heat between hours (0.9.0; default 0.01 until 0.10.0) |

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
6. **COP vs supply temperature** (started 2026-12-02, 0.22.0): learn the COP in 2-D bins (outdoor ×
   supply) so the planner knows the penalty of charging with a higher supply. Until then, a fixed
   `storage_cop_per_k` (≈ −2.5 %/K). Plan:
   - **Data:** every heating interval with the compressor running books heat (signed, with
     defrost), heating electricity, hours, outdoor and the measured supply into bins of 2 K
     outdoor × 1 K supply (`cop_map` in the load-forecast state, same half-life as the COP line).
   - **Fit:** energy-weighted least squares COP = a + b·T_out + c·T_supply over the bins (≥ 2 h
     each). Calibrated with ≥ 4 bins, a supply range ≥ 3 K and −0.4 ≤ c < 0; the relative loss per K
     is −c / COP.
   - **Planner:** uses the learned loss per K per hour (at that hour's COP) instead of the fixed
     `storage_cop_per_k`, which stays the fallback until calibrated.
   - **Load forecast:** with the plan executed, the planned hours use the plan's own electricity
     (with the supply penalty) instead of heat / COP line.
   - **Visible:** attribute `cop_supply` of the load-forecast sensor; dashboard storage page
     "COP-Kennfeld" (bins, learned %/K, calibration status).
   - **Tests:** synthetic data with a known −3 %/K; not calibrated with a narrow supply range;
     planner uses the learned value; load forecast from the plan electricity.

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
- **Interaction with EOS Connect:** the planner uses the household surplus and ignores the
  battery (owner's decision). EOS plans the battery around our load forecast. If both want the
  same midday PV, EOS sees the heat pump load in its forecast and plans the battery with what is
  left. A real conflict would show up as grid import at midday while the plan expected PV; the
  shadow evaluation compares planned vs measured grid import to check this.

## Open questions
None at the moment (answered 2026-12-01, see "Owner decisions").
