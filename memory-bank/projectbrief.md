# Project brief

**FloorTwin** is a Home Assistant add-on that controls an underfloor heating system with an
air-to-water heat pump (NIBE). It sends the supply (outlet) temperature setpoint.

Goal: keep the room on target day and night despite the slow screed, using physics instead of a
learned black box. That means a two-node grey-box model (room + screed), a Kalman observer and
controller C (a cascade over the screed temperature), with the parameters refitted every night
from the Home Assistant history.

Scope (0.4.x): heating control, a shadow mode, a dashboard, the nightly fit and a price/PV target
offset. The cooling planner is prepared but not controlling.

Non-goals: replacing the heat pump's own safety logic, and machine-learning black boxes.
Cooling control is planned for a later release.

Relationship to the legacy add-on: **ML Heating Underfloor** (`jhilkert90-wq/ml_heating_underfloor`,
0.3.x, frozen) remains installable. The two add-ons share the output sensor contract, and only
one may control at a time.
