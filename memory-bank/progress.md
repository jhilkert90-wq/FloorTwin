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
- **s0 inconsistent between fit and observer** (found 2026-12-01): the observer's screed is pulled
  too warm and the disturbance compensates (down to −2.6 kW). Fix pending, see learnings.md.
- **Fit acceptance tolerance** lets parameters drift without improvement. Fix pending.
- GHCR images must be public for Home Assistant: the first install failed with 401 until the owner
  changed the package visibility.
- The supervisor warns that the map types `addon_config` / `all_addon_configs` are legacy names.
  The new names still need to be checked before switching.

## Release history
| Version | Date | Notes |
|---|---|---|
| 0.4.0 | 2026-12-01 | first release as a separate add-on |
