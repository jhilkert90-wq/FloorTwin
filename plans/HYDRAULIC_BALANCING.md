# Plan: room-by-room hydraulic balancing assistant ("Heizkreise")

Status: **plan (2026-12-02), not started.** It is based on an offline analysis of the owner's
data (2026-11-28 to 12-01) made in a chat session; the numbers below come from that analysis.

## Goal
FloorTwin controls the **mean** of several room sensors (`sensor.rt_mittel`). The mean is stable,
but each room has its own bias. At a neutral time (no sun, no fireplace, night) all rooms should be
at their target. The assistant watches the rooms and the floor-heating circuits, says which flow
meter to set to which l/min, takes the new state over after the owner changed the valves, and
keeps analysing automatically until the rooms are balanced.

It **only recommends**. Nothing is actuated; the valves are set by hand.

## Owner facts (2026-12-01/02)
- 18 circuits on two distributors (EG, OG), total ≈ 12.75 l/min. The pump runs at a **constant
  speed**; raising the speed is the last resort.
- Every circuit has a return sensor at the distributor (`sensor.hv_rl_<circuit>`), each
  distributor a supply sensor (`sensor.hv_vl_eg`, `sensor.hv_vl_og`; equal in practice).
- Lengths, laying distances, areas and the current flows are known (owner's spreadsheet).
- Rooms and roles:
  - regular rooms with sensor and circuits, target = `input_number.soll_rt` (22.3 °C);
  - **Flur EG** has no circuit of its own (heated by the feed lines of the EG circuits) →
    passive monitoring only;
  - **SZ** is ignored (warmed by four people at night), its flow is kept;
  - **Ankleide + WF** are one zone (sensor `sensor.rt_ankleide`, next to the garage): balanced to
    each other, "a bit warmer only if budget is left";
  - Flur OG = `sensor.rt_mittel_og` (mean of the two Flur OG sensors).
- Floors: baths and Ankleide tiled, the rest parquet; rugs/mattresses in K1/K2.
- Some circuits may already be **fully open** (K1, K2, maybe Bad OG).
- Flow readings so far came from the THERMELYVO add-on; the owner is not satisfied with its
  recommendations, which do not know the heating behaviour.

## Findings that shape the design (offline analysis)
- **Heat per circuit is measurable:** Q_i = c_p·q_i·(VL − RL_i). The sum of the 18 circuits was
  2.26 kW at night vs 2.25 kW thermal power of the heat pump (DHW excluded) → flows and sensors
  are consistent. This energy balance is the data-quality check.
- **Heat is not proportional to flow** for high-flow circuits (Bad OG: 22 % of the flow, ~14 % of
  the heat). Per circuit the water side (c_p·q) and the floor side (K_c = Q_i/(RL_i − T_room)) are
  in series: 1/G_c = 1/(c_p·q_c) + 1/K_c, Q_c = G_c·(VL − T_room).
- **Floor-to-room conductance per m²** (measured): tiles 5–8 W/m²K, EG parquet 4.4–7.6, OG
  parquet 2.4–3.5 (K1/K2 with rugs/mattresses). In K1/K2 +10 % flow gives only ~+3 % heat.
- Night spread (without SZ/Ankleide) 0.70 K (K2 21.89 … Küche 22.59). A half step (damped
  optimum) predicts ~0.34 K; the result hardly depends on the assumed room coupling (2–5 W/m²K).
- **Fully open circuits are not a dead end:** with K1, K2 and the bath circuits capped at today's
  flow, the optimum still reaches the same balance by throttling the others (total 12.75 →
  ~10.2 l/min). The price is a higher supply (+0.8 K at −1.6 °C outside, ≈ 2 % COP). In reality
  throttling the others raises the distributor pressure, so the open circuits even gain a little.
  A higher pump speed is therefore only worth it when this supply penalty is large.

## Design

### Configuration (dashboard, no add-on options)
The circuit list does not fit the add-on options well (18 rows, editable). It lives in
`/config/floortwin/balance.json` and is edited on the new dashboard page with `st.data_editor`.
No new add-on option is needed, so the options invariant is untouched; the assistant is off while
the list is empty.

- **Distributors:** name, supply sensor.
- **Rooms:** name, temperature sensor, role (`regulate` | `passive` | `ignore` | `low_priority`),
  target offset (default 0 → `soll_rt`), weight (low priority e.g. 0.1), area m², floor covering.
- **Circuits:** name, distributor, room, return sensor, length m (min/estimate/max optional),
  laying distance cm, current flow l/min, `fully_open` flag (+ max flow if known), min flow
  (default 0.3 l/min, meter limit).
- **Pump:** constant speed (yes/no), current stage, nominal total flow; optional note on the
  stages available.
- Help for filling in: entity suggestions from HA (`sensor.hv_rl_*`, `sensor.rt_*`), CSV import of
  the owner's list, plausibility (lengths vs area/laying distance, every circuit has a room).

### Data collection (control loop, daily job)
- Once a day (after the night window, e.g. 07:30) fetch the history of all configured entities +
  outdoor, thermal power, operating mode, fireplace for the last night(s) via
  `get_history_bulk`; resample to 5 min.
- **Quiet window** (default 00:00–06:00): exclude DHW, defrost (Pth < 0), fireplace in the
  preceding hours, heating off > 1 h, sensor gaps; a night counts with ≥ 70 % valid samples.
- Store **one record per night** in `balance.json` (per circuit: Q, RL; per room: T, Q, K; plus
  VL, outdoor, energy balance ΣQ/Pth). The recorder is not needed again later.
- Data-quality flags: energy balance outside ±10 %, a return sensor implausible (RL < room or
  RL > VL), a room sensor frozen.

### Analysis and recommendation (pure module `balance.py`, tested)
1. Per room: bias = T − target over the valid nights of the **current revision**; per circuit
   K_c from its own return.
2. Room model: circuit conductances in series (above), room loss H = Q/(T − Ta), coupling to the
   neighbours g·A (start g = 3 W/m²K, learned later), the controller holds `rt_mittel` (the
   supply is solved so that the mean stays).
3. Optimise the circuit flows: minimise Σ w_j (T_j − target_j)² over `regulate`/`low_priority`
   rooms.
   - Room flow split to its circuits by length (low-priority zones by area, as Ankleide/WF).
   - Bounds: min flow, max flow; `fully_open` → upper bound = current flow.
   - Total flow ≤ current total (constant pump); `ignore` rooms keep their flow.
4. **Damping:** recommend a step of 50 % towards the optimum, rounded to 0.05 l/min; skip changes
   < 0.05 l/min. The damping rises (to ~0.8) when earlier steps were predicted well.
5. Output: table circuit → now / new / Δ, predicted night temperatures, predicted supply change,
   which circuits are fully open, the order of work (throttle first, then open, then read all
   meters again).
6. **Pump speed (last resort):** only suggested when the remaining predicted spread after the step
   is > 0.2 K because of capped circuits, or the needed supply increase is > 1 K. Shown with the
   trade-off (supply/COP vs pump power).
7. Later: split the bias into a load part and a constant part over nights with different outdoor
   temperatures (only the load part is fixed by flow; a constant part is a sensor offset or a local
   gain and is reported, not balanced).

### Workflow (state machine, persisted in `balance.json`)
`setup` → `observing` (n/3 valid nights) → `recommendation ready` → owner sets the valves and
enters the **measured** new flows (editor prefilled with the recommendation) → "Übernommen" →
new revision → `settling` (36 h, nights excluded) → `observing` … → `balanced` (spread ≤ 0.15 K or
predicted gain < 0.05 K) → passive monitoring; a drift (e.g. spread > 0.3 K for 3 nights) opens a
new recommendation.

Every revision keeps its flows, nights and prediction; after a change the observed response is
compared with the prediction to learn the coupling g (and per-room sensitivity).

### Dashboard page "Heizkreise"
Mobile-first (the owner uses the phone), German like the rest of the UI.
- **Status line:** phase, nights collected, spread now, last revision.
- **Rooms:** night temperature vs target (bias bars), heat W and W/m², floor conductance; passive
  and ignored rooms greyed.
- **Distributors:** per circuit flow, return, heat; fully open marked.
- **Recommendation:** table + predicted temperatures + buttons "Übernommen" / "Später".
- **Trend:** spread per night across revisions.
- **Setup (expander):** the editors above, CSV import, plausibility messages.

### Home Assistant outputs (optional, phase 5)
`sensor.floortwin_balance` (state = night spread in K; attributes: phase, room biases,
recommendation ready). A persistent notification when a recommendation is ready (owner decides).
None of this touches the shared legacy sensors.

## Phases
1. **Core** (`balance.py`): night records from a resampled frame, circuit/room model, optimiser
   with caps and damping, pump check; tests with the owner's night means as fixture (reproduces the
   half step and the capped case above).
2. **Data job** in the loop + `balance.json` store (revisions, nights); tests with `FakeHA` history.
3. **Dashboard page**: setup editors, CSV import, rooms/distributors view (monitoring only).
4. **Recommendation workflow**: recommendation, "Übernommen", settling, adaptive damping, balanced
   state, drift detection.
5. Pump-speed advice, load/constant bias split, HA sensor and notification.

Each phase is a minor release with docs, changelog and memory bank.

## Open points (owner)
- Which circuits are fully open, and their flow when fully open (K1, K2, Bad OG?).
- Pump: model and available stages/speeds (for the last-resort advice).
- Notification wanted (HA persistent notification / mobile app) or dashboard only?
- Night window 00:00–06:00 fine, or 03:00–06:00 (closer to "5 o'clock")?
