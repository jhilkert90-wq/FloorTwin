# Plan: room-by-room hydraulic balancing assistant ("Heizkreise")

Status: **phases 1–3 done (0.20.0, 2026-12-02)**; phase 4 partly (revisions, settling, balanced state; learning the coupling / adaptive damping open). Based on an offline
analysis of the owner's data (2026-11-28 to 12-01) made in a chat session.

## Owner decisions (2026-12-02)
| Topic | Decision |
|---|---|
| Fully open circuits | Bad OG (3 circuits), K1, K2 – but the owner **ticks them himself** on the dashboard (`fully_open`). |
| Pump | Constant speed at **90 %**, can go to **100 %** (last resort). The open circuits' gain at 100 % is measured by the owner (`pump_flow_gain`); until then estimated as 100/90 (turbulent circuits, flat curve). |
| Notification | Dashboard only (no HA notification, no HA sensor needed). |
| Night window | 00:00–06:00, but the **course** inside the window is watched (falls / rises / flat), e.g. AZ is warm until the PC is switched off at midnight and cools to its normal value afterwards. |
| Bias | Show the deviation from the target **and** from the mean of the rooms. Balancing uses the latter: when the heat pump overheats, all rooms are high, which is the controller's job, not the valves'. |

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
  ~10.2 l/min). The price is a higher supply (+0.8 K at −1.6 °C outside, ≈ 2 % COP). The open
  circuits do **not** gain from the throttling (flat pump curve, see above). A higher pump speed is
  only worth it when the supply penalty is large.

## Pump curve (NIBE VVM 500, GP1) – checked 2026-12-02
Source: VVM 500 installer manual IHB DE 2321-1, p. 33, "Verfügbarer Druck Umwälzpumpe, GP1"
(shaded area between minimum and maximum speed, available external pressure in kPa over l/s).
Digitised maximum curve: 88 kPa flat up to 0.2 l/s, 85 at 0.3, 77 at 0.4, 65 at 0.5, 45 at 0.6,
24 at 0.71 l/s. The manual does not give single curves per speed setting.

- Our operating point: 12.75 l/min = **0.21 l/s – on the flat part** of the curve. The distributor
  therefore behaves almost like a **constant pressure source** (~70 kPa at 90 % if the setting is
  linear in speed). Consequence: **throttling other circuits does not raise the flow of the fully
  open ones noticeably**; the total simply drops. (Corrects the first plan, which assumed a
  constant total and a small gain for the open circuits.)
- Speed 90 → 100 %: Δp ∝ speed² (+23 %). The flow gain depends on the circuit's flow regime
  (16×2 pipe, 12 mm inside): 0.4–0.65 l/min is **laminar** (Re ≈ 900–1400, Δp ∝ q → up to +23 %),
  1.2–1.5 l/min is transitional/turbulent (Re ≈ 2600–3300, Δp ∝ q² → about +11 %). The owner's
  impression that the flow does not follow the speed linearly fits this. The cold rooms' fully open
  circuits gain the least, the EG circuits the most – after a speed increase the EG circuits have
  to be throttled again.
- How the % setting maps to the speed between the minimum and maximum curve is not documented;
  the real gain is measured instead (`pump_flow_gain`, see the experiment below).

**Experiment (owner, 10 min, any time):** set GP1 from 90 % to 100 %, wait ~5 min, read K1, K2,
Bad Allg. and one EG circuit (e.g. Küche 1), set back to 90 %. The ratio of the fully open
circuits is `pump_flow_gain`; the EG ratio shows the laminar effect.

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
- **Pump:** current speed %, max speed %, optional measured flow gain of the fully open circuits
  at the max speed (`pump_flow_gain`).
- Help for filling in: entity suggestions from HA (`sensor.hv_rl_*`, `sensor.rt_*`), CSV import of
  the owner's list, plausibility (lengths vs area/laying distance, every circuit has a room).

### Data collection (control loop, daily job)
- Once a day (after the night window, e.g. 07:30) fetch the history of all configured entities +
  outdoor, thermal power, operating mode, fireplace for the last night(s) via
  `get_history_bulk`; resample to 5 min.
- **Quiet window** (default 00:00–06:00): exclude DHW samples and sensor gaps; a fireplace in
  the window or the 3 h before rejects the night; a night counts with ≥ 60 % valid samples.
  Defrosts stay in (the floor loop keeps circulating; the energy balance needs them).
- **Course in the window** (implemented in phase 1): each room's temperature *relative to the
  mean of the regulated rooms* is fitted over the window and over its last two hours.
  |slope| ≤ 0.02 K/h = "waagrecht", otherwise "fällt" / "steigt". The value used is the mean of
  the **last hour**; the room-night weight is 1 (flat), 0.5 (≤ 0.05 K/h) or 0.25 (stronger drift).
  On the owner's nights Küche/WZ/AZ fall relatively (−0.02…−0.07 K/h, day gains decaying), SZ and
  Bad OG rise; using the relative course keeps a common fall of all rooms (heat pump pause) out.
- Store **one record per night** in `balance.json` (per circuit: Q, RL; per room: T, Q, K; plus
  VL, outdoor, energy balance ΣQ/Pth). The recorder is not needed again later.
- Data-quality flags: energy balance outside ±10 %, a return sensor implausible (RL < room or
  RL > VL), a room sensor frozen.

### Analysis and recommendation (pure module `balance.py`, tested)
1. Per room: bias = T − target and **bias to the room mean** (bias − mean bias of the regulated
   rooms) over the valid nights of the **current revision**; per circuit K_c from its own
   return.
2. Room model: circuit conductances in series (above), room loss H = Q/(T − Ta), coupling to the
   neighbours g·A (start g = 3 W/m²K, learned later), the controller holds `rt_mittel` (the
   supply is solved so that the mean stays).
3. Optimise the circuit flows: minimise Σ (bias_rel_j)² over the `regulate` rooms, with the
   mean held (equality constraint). `low_priority` rooms have no target, only a weak wish
   w·max(0, T_now + 0.5 K − T)² ("a bit warmer if flow is left").
   - Room flow split to its circuits by length; a room with a fully open circuit keeps today's
     shares (a length split could need more than "open").
   - Bounds: min flow, max flow; `fully_open` → upper bound = current flow.
   - Total flow ≤ current total (constant pump); `ignore` rooms keep their flow. (0.49.0: dropped –
     with a constant-Δp source throttling frees nothing; instead a goal weighs throttling below
     today's flow against the spread, default "möglichst offen", owner 2026-12-08. 0.50.0: the
     pressure coupling between the circuits is learned from re-read untouched circuits.)
   - 0.51.0: goal `equal` in two stages – the spread hardly depends on the level of the flows
     (the supply makes up for it), so after the minimal spread a second solve minimises throttling
     below today's flow with the weighted RMS deviation ≤ stage 1 + `EQUAL_RMS_TOL_K` (0.005 K).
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
- **Setup (expander):** the editors above, plausibility messages, CSV import and download of the
  whole setup (sections `[Räume]`, `[Verteiler]`, `[Heizkreise]`, `[Einstellungen]`; 0.32.0).

### Home Assistant outputs
None (owner: the dashboard is enough).

## Phases
1. **Core** (`balance.py`) – **done**: night records with the course criteria, summary with both
   biases, circuit/room model, optimiser with caps, damping and rounding, pump check; tests on the
   owner's four nights (`tests/fixtures/balance_owner_nights.json`). With K1, K2 and Bad OG
   ticked as fully open the first half step throttles the EG rooms, Flur OG, K3 and the bath
   (total 12.75 → 11.55 l/min), predicts spread 0.75 → 0.48 K and supply +0.35 K; the full
   optimum reaches 0.09 K with +0.9 K supply. 100 % pump speed would save only 0.14 K supply →
   not advised.
2. **Data job** in the loop + `balance.json` store (revisions, nights); tests with `FakeHA` history.
3. **Dashboard page**: setup editors, CSV import, rooms/distributors view (monitoring only).
4. **Recommendation workflow**: recommendation, "Übernommen", settling and the balanced state are
   done (0.20.0). Open: learning the coupling g from the predicted vs observed response of a
   revision, adaptive damping, drift detection.
   0.128.0 (`balance_compare`, under trial): test change that can be measured, frozen expectation, before/after comparison per room and
   valve, share of the effect and the coupling that fits. Still open: using the learned coupling, adaptive damping, drift detection.
5. Pump-speed advice on the page, load/constant bias split.

Each phase is a minor release with docs, changelog and memory bank.

## Heating-circuit import (0.52.0)
Owner 2026-12-08: the nights should also come from CSV data. Several files are read, each series is
used or not and assigned to a room, return or supply sensor (as in the data import). The nights of the
imported period are evaluated like live nights. A valve state is needed: the first state's start
date can be set ("Ausgangsstand gilt seit"); earlier nights are listed but do not count.

## Open points
- None from the owner. Technical: the coupling g is assumed (3 W/m²K) until the first valve
  change shows the real response.
