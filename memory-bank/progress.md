# Progress

## Works (0.4.0)
- Observer, controller C, safety chain, hold after blocking, model heating curve.
- Shadow / active modes, `active_hours`, lock against running together with the legacy add-on.
- Shared sensor contract and the `sensor.floortwin_*` sensors.
- Price/PV target offset, nightly fit, one-time legacy import.
- Dashboard: status, trend, fit, log evaluation.
- Cooling planner (log only).
- CI with tests, image build (no overwrites) and automatic releases.

## Missing / planned
- Real-world validation in the user's house (shadow → active).
- Tuning of Kp / Ti / screed time from active data.
- 0.5: screed as storage (price/PV planner).
- 0.6: cooling control.
- The dashboard UI is German only.

## Known issues
- None open. Review findings of 2026-12-01 are fixed (see CHANGELOG 0.4.0).

## Release history
| Version | Date | Notes |
|---|---|---|
| 0.4.0 | 2026-12-01 | first release as a separate add-on |
