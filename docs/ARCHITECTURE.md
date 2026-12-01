# FloorTwin (add-on, 0.4.x)

Home Assistant add-on (add-on folder `floortwin/`, Python package
`app/floortwin/`, image `ghcr.io/jhilkert90-wq/floortwin-{arch}`) that controls
underfloor heating with the two-node model and controller C.  The legacy
add-on lives in `jhilkert90-wq/ml_heating_underfloor` and stays unchanged;
FloorTwin depends on nothing there.  Plan and phases: `plans/ROADMAP.md`; releases: `docs/RELEASING.md`; project
knowledge: `memory-bank/`.

## Cycle
1. Read all states; climate mode from `heating_control_entity` (heat/auto → heating, cool → cooling).
2. Observer update every cycle (Kalman filter on room, screed, disturbance;
   interval-mean thermal power from HA history; DHW minutes = 0).
3. Off → status 6; cooling → cooling planner log, status 9; blocking → status 2.
4. Target = target entity + price/PV offset (`floortwin/pricing.py`).
5. Controller C (`floortwin/controller.py`):
   * steady-state screed for the target at outdoor/gain averaged over
     2 × `cascade_slab_hours`,
   * screed target = steady + Kp·(error + I/Ti), I frozen at limits (outlet
     max, heat-pump maximum power, no-heat), during fireplace, blocking and
     grace,
   * power = Cs·(target − screed)/slab_hours + (screed − room)/R;
     outlet = screed + power/(η·ṁcp), or screed − `off_margin_k` when no heat is needed.
6. Safety chain: clamp → step limit (`max_step_up_k` / `max_step_down_k`) →
   dead band → rounding.  Grace after blocking holds the last outlet.
7. Model heating curve (steady state) when the observer is not ready and,
   in `active` mode, outside `active_hours` (C's integral frozen).
   Step limit and grace use the setpoint currently in HA as baseline when
   FloorTwin sends, its own previous calculation in shadow.  The shared
   `sensor.ml_heating_state` only gets legacy codes (8 → 1, 5 → 2, 9 → 6);
   the FloorTwin code is in the `floortwin_code` attribute.
8. Publish (shared sensors only in `active`, never while the legacy add-on wrote
   `sensor.ml_heating_state` within `legacy_lock_minutes`), log, save.

Prediction accuracy is tracked for the outlet that really reaches the heat
pump: FloorTwin's own when active, the legacy outlet in shadow.

## Files (`/config/floortwin/` = add-on config folder)
`floortwin_state.json`, `floortwin_log.jsonl` (+ `.1`), `two_node_data/`
(store, auto parameters, fit history/status, `fit_flag`), `legacy_import.json`.

## Taken over from the legacy add-on
`model.py`, `data.py`, `fit.py`, `report.py`, `price.py` started as copies of
the legacy `src/two_node_model.py`, `two_node_data.py`, `two_node_fit.py`,
`two_node_report.py`, `price_optimizer.py` (ml_heating_underfloor 0.3.27).
The shared sensor contract with the legacy add-on is frozen in
`tests/fixtures/legacy_sensor_contract.json`.

## Tests
`tests/` (controller, safety chain, routes with a fake HA, closed
loop against a simulated house, cooling planner, legacy import, add-on file
sync, review regressions, dashboard).  CI: `.github/workflows/build.yaml`.
