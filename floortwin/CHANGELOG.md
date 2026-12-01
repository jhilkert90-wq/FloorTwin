# Changelog - FloorTwin

## [0.4.0] - 2026-11-30

### Added
- First release as a separate add-on next to ML Heating Underfloor (legacy).
- Control with the two-node room + screed model and controller C (screed cascade): feed-forward from outdoor/PV forecast, fireplace and observer disturbance; PI with anti-windup (frozen at limits, maximum power, fireplace, blocking, grace); "no heat needed" sends an outlet below the screed so the NIBE pauses via degree minutes.
- Safety chain: clamps, separate step limits up/down, dead band, rounding; grace period after DHW/defrost holds the last outlet; emergency heating curve of the model when the observer is not ready.
- `mode: shadow | active`, `active_hours` for a daytime trial, lock against running together with the legacy add-on.
- Shared sensor contract with the legacy add-on (outlet setpoint, `sensor.ml_heating_state`, `sensor.ml_heating_two_node_*`, price sensors) plus `sensor.floortwin_*`.
- Price/PV target offset taken over unchanged (percentile and cost mode).
- Nightly fit from Home Assistant history, one-time import of the legacy data store, auto parameters and observer state.
- Dashboard: status with plain-German explanation of the controller, trend, nightly fit, log evaluation with assessment.
- Cooling planner prepared (computes and logs in cooling mode, does not control yet).
