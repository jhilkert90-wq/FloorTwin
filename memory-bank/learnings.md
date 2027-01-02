# Learnings

## After fire and sun (0.145.0, 2027-01-02)
- Lowest room about 14 h after a sunny day (next early morning); 3 of 6 measured days with the plan in charge fell below −0.1 K.
- Replay, 20 days, 4 fires, 7 sunny days, controller C, 3 runs, with the module itself; hours a day < −0.1 K / > +0.2 K, starts a day: before 2.5/4.2, 0.53; with the
  rule 1.3/5.9, 0.60, after a sunny day 0 instead of 1.0 h too cold; pause 0 alone 2.3/4.6, 0.94; both 1.4/5.9, 1.04. Cost within 1 %. Plan: no cold hours
  after fire or sun already; lift there 0.7/9.5 instead of 1.1/7.1.
- The plan does not control better than controller C: both spread 0.167 K, but the plan takes the target as its floor (mean +0.13 K) and C as its middle (+0.06 K).
- Fire: 14 fires, 10.7 kWh counted, 2.7 kWh less arrive, nearly all in the second half after the peak. Counting less heat means more heating, so warmer.
- Replays need the fire by temperature (`fire_hours.json`), not the grid's on/off column, and the weighted target shift from the log.

## Rest at the end of a heating window (0.144.0, 2027-01-02)
- The heat pump's countdown, once it runs, is mostly right to the minute; the yellow mark on the chart is only the first expectation. What kept heat back: the
  rest planned with at least 30 min although the countdown said less, and the raise of 1.6 kW above the demand.
- Trend of the length from the last windows (half-life 4 h, prior 2), 1309 windows: log error 0.197 instead of 0.206, both halves of the data better; after three
  short ones in a row 0.216 instead of 0.269. One window alone hardly helps (0.143.0). In the 21 recorded windows of one week no gain.
- First window after hot water: 42 % of the learned length (26 cases in 50 days, quartiles 22 and 73 %), after a pause 80 % (79 cases). After mild pauses windows
  are long because of the temperature, so the start never lengthens.
- Replay with `carry_all` (countdown wrong in 8 %, in snow in 50 %). Controller C, 50 days, 2 runs: rest 0.35 instead of 0.63 kWh, 74 instead of 57 % within 0.25 kWh, snow 1.3
  instead of 2.1 kWh, room and electricity the same. Plan, 5 coldest days, 2 runs: 0.84 instead of 1.45 kWh, 1.4 instead of 2.9 h a day too cold, +1 % electricity
  (raise 3.0 kW: +4 %; raise 1.6 kW: rest 2.1 kWh, no gain). A rest of 0 in each window is out of reach: a defrost after 20 min costs more than fits in before.

## Missing heat of early defrosts (0.143.0, 2027-01-02)
- First snow, 0.3 °C: windows of 39 and 33 min instead of 61 and 72, one defrost of 24 min / 1.55 kWh, humidity 84 to 97 %. The heat at the same frequency was nearly normal.
  The calm control dropped about 3.7 kWh, because a rest went on once and at most 1 kWh.
- Replay minute by minute with the real `heatwindow` (short windows and long defrosts in "snow" blocks), all missing heat goes on: that night 0.03 K warmer in the morning
  (0.02 K with `forecast_course`), 1.5 to 2 kWh more. 50 days controller C: 3.2 h a day too cold (> 0.1 K) either way, 6.1 instead of 6.0 h above 0.2 K, same
  electricity; C corrects by itself. Storage plan, the 5 coldest days, 2 runs: 3.1 instead of 3.8 h too cold, 7.6 instead of 7.0 h warm, 1 % more electricity.
  Nothing builds up with either, also not with a cap of 10 instead of 3 kWh.
- An early defrost hardly says anything about the next window (1321 pairs, correlation 0.20; the forecast of the length gets 1 % better at best), so the
  learned length is not changed by it. The heat pump's countdown came much too early (< 2/3) in 4 to 10 % of 809 cases.

## Cooling (0.139.0, 2027-01-01)
- Lowest outdoor temperature (0.140.0): of 182 runs in 2026 none started below 14.2 °C, 13 between 14.2 and 15 °C. No run ended because it got cold: the coldest end was at
  16.5 °C, so it is not known whether the heat pump also stops a run below 15 °C; the forecast assumes it. Replay with 15 °C: 100 instead of 91 starts, the same 12 % above 23.3 °C.
- Replay June to August 2026 (17 °C limit, forecast error 0.3 K): ending a run at 22.8 °C costs most. Share above 23.3 °C / starts: old rule 25 % / 94; lowest room
  22.8 with 80 % certainty 21 % / 103; 22.5 without 18 % / 89, with 12 % / 92; 22.3 with 10 % / 88. Price: about 20 % of the time below 22.5 °C.
- A longer stop hysteresis brought nothing. Cooling also while the demand is `neutral` neither (5.2 instead of 5.7 % above), so one demand decides everything.
- The screed limits everything: a start needs 1.3 K of warmth above limit and spread, or runs get short.
- NIBE, cooling (May to October 2026): degree minutes change by supply − setpoint (slope 0.99); more than 50 above the start value raise the stage while the
  supply has room. Held at start + 25 it stays at the smallest stage (simulated).
- Airing: 32 falls of the room during cooling runs were found in the summer data; the planner takes the model's room meanwhile.
- State that a page or a broken file can spoil is read through one function (`coolplan.state`); the fuzz run found eight places without it.

## Heating limit and cooling start (0.138.0, 2027-01-01)
- Owner's data May to November 2026: 24 h is the best averaging time of the outdoor temperature (61 to 80 % of the need). The balance is at 14.5 °C on average; by PV per day
  10 / 30 / 60 / 80 kWh at 16.5 / 15.6 / 14.4 / 13.5 °C. Best fixed limits 14 °C heating off, 16 °C cooling on.
- From the house model alone (no fixed number) the same comes out: monthly means 13.4 to 16.1 °C. The unexplained heat has to be smoothed: error of the gains of the next
  24 h 0.93 / 0.60 / 0.52 kW with 6 / 24 / 96 h. With 6 h the demand changed 426 times.
- Comparing with the forecast mean alone gave more hours above the band than with the past mean, because heating ends earlier and cooling also ends earlier.
- A cooling start less than 2 K above the heating limit did not make the room better.
- Owner, 1 Jan: on his NIBE every change of the filter time (menu 4.9.2) sets the mean outdoor temperature to the outdoor temperature of now. His Node-RED
  flow switches it between 23 and 24 h to move the heat pump into heating, neutral or cooling. The example automation in `DOCS.md` does the same; not tried.
- `forecast.outdoor_hourly` repeats the value now when there is no forecast, `pv_hourly_w` counts no sun beyond its end: ask `weather_known` / `pv_known` first.

## Backup (0.137.0, 2027-01-01)
- Owner's data of 31 Dec: 0.8 MB without the cycle log; a day of log is 2.3 MB, 0.28 MB zipped, so a full log (2 × 20 MB) is about 5 MB.
- The analysis export is no backup: sun, valve and PV profiles, fireplace, `rooms_sensors.json`, `setup_guide.json` and the applied import are not in it.
- `import/status.json` must not be restored: with `running` in it `import_job._cut_off` would apply the import again.
- The dashboard process keeps its own options; it did not see a change written by the control loop until it read the file again on requests.
- Tried with the real program (control loop and dashboard, no Home Assistant) and the owner's data: restored into an empty folder, statistics identical.

## Heat of the fireplace into the tank (0.136.0, 2027-01-01)
- Owner's exports 14 to 31 Dec, no charge running: BT6 rose 11.2 K (16 Dec), 10.0 K (23 Dec) and 4.9 K (29 Dec) during the three fires, 3 to 5 K/h. Without a fire a cold tank
  rose too, by up to 2.8 K in total and up to 0.9 K/h over rises of 1 K and more (heat sinks from the top; one jump of 0.8 K in 20 min). The limit of
  1 K/h alone would be tight; the condition that the jacket is hotter than the tank does most of the work (no false rise in 17 days).
- BT7 (top) did not rise during the fires; the rise starts about 30 min or more after the fireplace crosses t0.
- Replayed with k 5.7 kW and t0 48 °C: 58.9 kWh into the room, 56.9 kWh of it saved (3.69 €), 13.3 kWh into the tank (1.06 €), 4.75 € for three fires.
- The heat pump's heat meter shows 0 while the jacket heats, so this heat is in no other number.

## Room sensors that stand still (0.134.0, 2027-01-01)
- Owner's export of 31 Dec, 12 rooms and the room mean, 47 days of 10-minute values: longest normal standstill 4.2 h (Flur EG), K3 3.2, the mean 3.7 h, all
  others mostly below 1 h. A limit of 6 h gives no false alarm with any factor.
- The same values rounded, as coarser sensors would show them, false alarms of all 13 sensors (of the mean): steps of 0.1 K 450 (48) with a fixed
  limit of 6 h, 28 (2) with 1.5 times the longest standstill of 7 days, 7 (0) with 2 times, 1 with 3 times; steps of 0.2 K 704 / 38 / 19 / 10; steps of
  0.5 K 469 / 46 / 36 / 24.
- Simulated house, sensor 24 h at 0.2 K below / above the real room, then working again. Controller C: room +1.00 / −0.71 K off the target, with the
  feature +0.24 / −0.14 K, and 0.09 / 0.02 K on average in the 24 h after instead of 0.57 / 0.37 K. Storage plan: +1.14 / −0.40 K, with the
  feature +0.31 / +0.08 K.
- Home Assistant: `/api/states` keeps the `last_reported` of the last change; only a template tells the real one (`ha.last_reported`, checked with a real
  core 2026.2). MQTT sensors do not write an unchanged value at all, so "still reports" is seen with few integrations; the factor on the own history does
  the work.
- A mean of several sensors goes on moving when one of them stops. His room temperature is such a mean: there only the single room is found.
- After a power failure on a computer without a clock battery the clock jumps by the hours it lasted once it is set, and every `last_changed` since the
  start then looks that old. So every sensor is new again after an hour without a check (`standstill.GAP_S`).
- Hot water, its window and the load forecast for EOS do not need the room: with the room sensor away for days they go on as before, in every mode.
- The switch on or off gives the same 152 cycles of the owner's export of 31 Dec, with the storage plan and with controller C, and the same as 0.133.2.
- The storage plan is computed in every cycle of the heating season, also during hot water and defrosts (none of 152 cycles without). So a newest
  cycle without a plan always means an outage, an error or "heating off", and the last plan is not what comes: pages read it with
  `web/data.newest_plan()`, never with `last_cycle("storage")` alone (that one is for "the last plan from …").
- ECharts: a bar series with no or one value on a time axis takes its `barWidth` share of the whole axis and stretches that axis (three grids with one
  time axis no longer match). `barW()` in `app.js` gives such bars 8 px.

## Code review with edge cases (0.133.1, 2026-12-31, asked for by the owner)
- **What found the bugs:** closed loops on the simulated house (`tests/fake_ha.py`) with random options from the schema and random sensor states
  (157 runs of 8 cycles with the final code, none ends with an error); every leaf of the stored state replaced by nonsense (about 450 places, about 30 of them stopped every cycle for good); 190 damaged
  files; every page in a real browser in 28 situations; the clock 30 days ahead and back. The unit tests were green all the time.
- **Nothing changes in normal operation:** 66 cycles with hot water, defrost, fire, PV and prices, 0.133.0 against 0.133.1, features off and on: every
  row of the cycle log is the same in all three storage modes. The same with the owner's export of 31 Dec (own options, learned state and
  measurements, 152 cycles, plan and controller C). Worth repeating for every release that says "no change". A replay must not tick past the next
  cycle: after a restart the cycles are closer than ten minutes, and the clock then jumps back.
- **Same causes again and again:** `now - t < limit` with a `t` from the future (computer without a clock battery); a value that is read back from
  a file without a check; an exception that only reaches the add-on's log; what FloorTwin once set and does not take back.
- Home Assistant answers 400 when `return_response` is asked of a service without an answer: `notify_service` had never worked. Test calls against
  the real rules of the API, not against a fake that accepts everything.
- A thermostat entity can say `heat_cool`, a template `on`; before, both meant "off" and the house got no heat.
- A DS18B20 reports −127 (no contact) or 85 °C (just powered); InfluxDB stamps aggregates without a time with 1970; Excel writes semicolons and a
  mark at the start, PowerShell UTF-16; Octopus Energy has half-hour prices.
- `os.replace` alone does not survive a power failure on every file system: fsync first.
- After a gap the documented automation takes over after 45 minutes, but nobody lifted the last frequency limit: on a cold day the heating curve
  then runs with a limit chosen for mild weather.
- An `assert` inside a function that the code under test wraps in `except Exception` is swallowed: check the result outside.
- **One sensor stands still for 24 h** (0.133.2; simulated house, −2 to 4 °C, target 22.3 °C; stopped at a value off the target). Room sensor 0.2 K
  below → +1.0 K with controller C, +1.1 K with the storage plan; 0.2 K above → −0.75 and −0.4 K; exactly on it ≤ 0.1 K. With the heating curve from
  the 6th hour on −0.2 to +0.35 K in both. Hot-water status on → +2.0 K at 8 kW with controller C, +0.5 K with the plan. Controller C: defrost
  status 0.2 K, heat meter +0.2, outdoor −0.1, fire status −0.35, PV at 5 kW +0.45, supply, return and frequency nothing.
- The owner's room value (a mean of several sensors) never stood still for more than 3.5 h in 47 days, single rooms at most 4 h. Home Assistant's
  `/api/states` caches `last_reported` (2026.12.4), so it does not tell a dead sensor from a quiet one; a template would.
- **A simulated degree-minute value that never changes** falsifies a closed loop: the drive raises the setpoint for ever (+2.3 K that were no fault of the
  sensor). Leave the entity empty or simulate it.
- Negative prices: the plan stores the same heat as at 0.10 €; only its split into PV and grid is wrong below the feed-in tariff, because it takes the
  cheaper grid price although the PV is used first. Not worth a change.
- The full log (40 MB) needs 400 MB as Python objects. A power failure leaves NUL or half characters in a log: `for line in fh` then raises, not
  `json.loads`, so the `try` around the parsing does not help.

## Smallest frequency, COP of controller C, New Year's Eve (2026-12-31, owner's export of 18:46)
- Smallest frequency from the profile's histogram: 37 Hz at −11 °C, 35 at −9, 33 at −7, 30 at −5, 28 at −3, 25 at −1, 22 at 1, 20 from 3 °C up. The limit
  of 25 Hz is crossed at −1.0 °C (set: 0 °C). The old assumption was 0.16 to 0.20 kW too low at 0 to 1 °C and 0.7 kW too low at −9 °C.
- Controller C, 24 h: room 0.05 K from the target on average, 99 % within ±0.2 K. COP 5.1 at 18–29 Hz, 4.0 at 30–44, 3.5 from 45 Hz, and 41 % of
  the heat came from 45 Hz and more: refills after pauses.
- Replay over 28 days (26 counted): 4 / 24 h / 2.5 h needs 14.6 kWh a day, 2 / 0 / 6 h 13.9 (−4.9 %), distance 0.083 → 0.121 K, starts 0.7 → 0 a day. The
  lever is the screed time, because it is also the look-ahead. Choosing the pace of a refill by the COP in every cycle changed nothing.
- Weight of the electricity: with 1 K the advantage was within the scatter, with 2 K it was clear (gain 0.052 ± 0.021).
- Evening with guests from 16:00, raclette and airing: room up to 22.75 °C, falls taken as airing, observer room 22.33 against 22.5 to 22.7 °C
  measured, demand 5 to 5.7 kW instead of 4.4 to 2.3 (17:08 to 18:25, open loop). Unusual day, mind it in analyses.

## The house learned from one room sensor (2026-12-31, owner's export of 13:09, asked by the owner)
- Fit code of FloorTwin with heat balance, one room sensor at a time, 13 Nov to 31 Dec, 5 held-out blocks, measured weather and heat,
  windows without fire. Error of the sensor's own forecast after 8 / 24 h [K]: reference 0.120 / 0.177, Flur EG 0.125 / 0.168,
  Flur OG 0.122 / 0.181, mean of 8 rooms 0.123 / 0.190, WZ + Flur OG 0.152 / 0.221, WZ 0.240 / 0.333, Küche 0.229 / 0.298, AZ 0.242 / 0.284.
- The model learned from WZ, used on the reference: 0.204 / 0.260. It sees half the room's storage (cr 13 against 26 kWh/K) and a
  fire of 3.9 against 2.0 kW; the heat needed at 0 °C is nearly the same (2.25 against 2.36 kW).
- One hallway sensor is enough; the comfort of other rooms belongs in the room weights. One house, one winter only.

## Order of the three costs (2026-12-31, owner's exports of 09:36 and 13:09)
- The curve lacked `kv` × open share: valve open since 20 Dec, 0.42 kW = 10 kWh a day. Plan of 09:31: curve 3.54 → 4.30 € (plan 3.29 €).
  December in the statistics: 197.83 → 207.16 €, saving 53.10 → 62.43 €; the two negative days (25 and 28 Dec) became positive.
- Plan dearer than controller C at 13:04 (3.98 against 3.50 €): the reserve of 0.1 K equals the lowering of 0.1 K, so the plan may never go
  below the target; after a pause (screed 23.2 °C) and hot water that takes 4.8 kW in the dear evening. Reserve 0.05: 3.64 €, 0: 3.45 €.
  The run-on, the hot water and the cost tolerance change it by 2 ct at most.
- Controller C's cost does not know the hot-water hours (kept on purpose). With a screed 1.5 K too cold that alone can turn the order.

## Heating gap after hot water with controller C (2026-12-31, owner's screenshot of 12:08)
- The degree minutes were already led during a charge (0.37.0), but controller C decided by `last_demand_kw` from before it. After a pause
  that is 0, so they rose to +100 and the heating began about 50 min after the charge with a peak. The storage plan was not affected.
- Replay (5.9 °C, 2.2 h charge from a pause, room 22.4, target 22.3): gap 50 min → 0, peak 3.4 → 3.0 kW, room up to 0.04 K warmer, no start.
  Synthetic 28 days, one charge a day: starts 0.54 → 0.04 a day, heat the same, distance to the target 0.047 → 0.049 K.
- Smoothing the demand (`cascade_calm`) does not close the gap: a demand of 0 stays 0. Closing it flattens the demand by itself.
- Emulator: after leading the degree minutes the setpoint in force is the supply. Left at the "off" value of before, the step limit let the
  degree minutes run to the stop within an hour, which looked like a fault of the idea.

## Delays of the heat pump (2026-12-31, owner's export of 09:36)
- Measured 28 to 31 Dec: stop decided → compressor off 42 to 48 min at about 2.1 kW (1.6 kWh, not in the 3.0 kWh "too much" of the window);
  start announced → heat 47 to 63 min, of it 3 to 17 min after the degree minutes had reached −200.
- A cost that only "act now" carries makes a receding plan postpone forever: with the run-on on a stop in hour 0 alone the plan never
  stopped on mild days (28 instead of 13 kWh in 17 h). Every stop of the horizon must pay it. Only a closed-loop replay over hours showed
  it, single plans looked right.
- kp 4 and one sensor step of 0.05 K: raw room 22.31 → 22.36, demand 0.97 → 0.35 kW; the observer's room moved 0.01 K. `cascade_calm` in
  the 28-day replay: supply movement −15 %, distance to the target the same, starts 0.67 → 0.71 a day.
- The defrost profile's net factor comes from full defrost-to-defrost cycles: 1.9 kW smallest heat instead of the measured 2.1.

## Controller C before hot water (2026-12-31, owner's export of 00:51)
- 3.13 kW wanted at 4.8 °C: steady 2.34 kW, raise of the screed +0.46 K = +1.17 kW, room and screed just above target −0.4 kW. A raise
  acts with `cs / cascade_slab_hours` (2.55 kW per K here), so it shows as high power for its whole lead time.
- `ctune.simulate` had no raise, so `c_forecast` showed 2.15 kW; with it the replay gives 3.08 kW.
- After the switch from the plan at 14:23 the room was 0.3 K too warm; controller C paused from 17:00 to 18:45, the screed fell to
  23.6 °C and was refilled from 22:20 to 00:25. The storage plan of 14:23 had the same 3.2 kW, about an hour earlier.

## Hydraulic balancing: what can be measured (2026-12-30, owner's export of 14:29)
- Scatter of a room's nightly deviation from the mean (state 3, 16 nights): K1, Flur OG 0.04; K2, K3 0.06; WZ 0.07; Küche, Bad EG 0.09;
  AZ 0.13; Bad OG 0.17 K. The recommended half step (15 valves) expects at most 0.08 K per room, so it could never be verified.
- Change of 9 Dec (15 valves, +7 to +33 %): expected at most 0.1 K, share of the effect 0.57 ± 0.51, says nothing. Before −1.7 °C,
  after +2.3 °C outdoor: plain means would have mixed in the weather.
- Proposal with that data: k3 1.40 → 1.05, flur_og 0.80 → 0.55, kueche_1 0.65 → 0.50, kueche_2 0.70 → 0.55, bad_eg 0.45 → 0.55 l/min.
  Simulated with this scatter, 9 nights before and 7 after: all four rooms found in 99 % at a coupling of 3 W/m²K, in 77 % at 8.
- The spread is hardly smaller after the test (0.33 → 0.32 K): it is for measuring, not the final balance.

## What is learned, checked in the export of 30 Dec 14:29
- Right: house model (4 h error 0.085 K), compressor profile (error 0.05 kW per frequency, 0.07 per temperature), defrost profile, valve
  (kv 0.414), fireplace, 11 of 12 room models. Still collecting: missing heat (3 of 5 days, 24 h 0.105 against 0.116 K), presence (no
  absence yet), weather loss (gain 0.036 ± 0.025 K, not sure enough). Daily pattern off by itself: 0.089 against 0.080 K.
- Heating windows: learned length 66 to 114 min, real ones up to 720. A window that ends without the event looked for is a lower bound,
  not a missing value (survival median).
- A test over all features was empty at first: without a compressor profile the frequency limit does nothing. Assert that the
  feature had something to do.
- Simulated 26 h with defrosts, all features on and off: room 22.18 to 22.47 °C with controller C, 22.20 to 22.41 °C with the plan.

## Controller C in charge for the first time (2026-12-30, owner's export of 14:29)
- One cycle only. Recomputed by hand: 0.756 kW demand = the cycle's value. The heat pump delivers at least 2.05 kW (20 Hz), so the
  room stays warm and falls slowly; the forecast on the emulator runs through until about 10 h, the storage plan paused twice.
- A band belongs to the control that was in charge: judged by controller C's ±0.2 K the plan's 7 days had 63 %, by their own 94 %.
- `two_node_horizon_hours` is 12: a forecast over 24 h needs its own inputs.

## Tuning controller C by replay (2026-12-30, owner's export of 14 to 30 Dec)
- 2517 cycles, none with controller C in charge: tuning from its own operation is impossible, only a replay works.
- Emulator against the real heat pump, 16 days: starts 21 against 22, heat per 3 h correlation 0.90, mean error 0.40 kW, mean 1.98 against
  1.73 kW, running state right in 93 % of the time. The frequency limit has to be in it (without: 0.86).
- The owner's 2 / 12 h / 2.5 h stay: best other combination 0.6 % better on held-out days. In sample it looked like 7.5 %, so
  never judge a tuning on the days it was chosen on.
- Simulated houses: light or heavy screed, old, well insulated 21 to 23 % better; deliberately bad start values 30 to 53 %.
- `hpsim.py` is a degree-minute heat pump with variable output, start from sensor or option (0.125.0, before fixed at −200), compared with one installation only. A hysteresis
  or fixed-output heat pump needs its own emulator before the result means anything (owner asked, 30 Dec).
- A longer screed time halves the starts and costs 0.01 K; the cost of a start (0.02) decides, not the control error.

## First hours of 0.121.0 (2026-12-28, owner's second export)
- Every restart of Home Assistant leaves a 0.9 in one row of the grid's `valve`: 5 in 8 days with the valve open. `steady` said 14 h
  instead of about 197 h. Test rules about "has not changed" with the real grid, not only with a clean series.
- Missing heat with the old valve share is not worse in the replay (0.140 against 0.142 K after 24 h), so nothing was lost meanwhile.
- Heat per window against the cycle log: 9 windows, at most 0.15 kWh apart, without the time in which the plan wants no heat.

## Search for unexplained heat (2026-12-28, owner's export)
- The disturbance finds about half: 0.20 to 0.25 kW against 0.50 kW measured over 7 days. `sigma` 0.001 is slow, and the filter's
  corrections of screed and room take the rest every cycle without the plan seeing it.
- Two errors hid each other: the valve, open since 20 Dec, was expected 57 % open (mean of 14 days), 0.18 kW too little loss,
  +0.095 K after 24 h. Correcting the valve alone made the replay worse (0.160 → 0.189 K). Look for the partner before fixing one.
- Causal replay 17 to 27 Dec (learned from the past only): with 7-day mean at the screed 0.142 K after 24 h, median of days 0.148,
  added to the room directly 0.144 but colder worst cases (5 % quantile −0.30 against −0.24 K).
- The daily pattern's gain in validation fell from 24 % (23 Dec) to 1.6 % (28 Dec); below 1 % it switches off, without hysteresis.
  18 to 22 Dec it helped, 26 and 27 Dec it did not. Probably the visit and the holidays; look again about 2 January.
- One defrost with a restart in it (loss 0.06 kWh) cut the expected loss at 2 °C from 1.18 to 0.69 kWh.

## Live values over the cycle row (2026-12-28)
- A held state of the cycle (`blocking_setpoint` hold, `freqlimit` held for a defrost) outlives the defrost by up to one cycle: with
  live values only the sensor decides (`data.hp_state`).
- Live time in the header hides a control loop that stands still, so the header warns after 30 min without a calculation.

## First night of the calm control (2026-12-28, owner's export)
- Plan heat is net of defrosts, the measured heat is gross. Never feed one into the other: `heat_now_kw` was gross (4.10 + 0.4 =
  4.50 kW net = 68 Hz; from the net heat 59 Hz).
- Countdown of the NIBE against the real defrost, 385 cycles in 14 days: median miss 3 min, 76 % within 15 min; the estimate from
  similar windows 15 min and 50 %. It runs only for about the last 50 min.
- Replay of 14 days: countdown 9.8 instead of 9.5 changes a day, error over 6 h 1.38 instead of 1.41 kWh: hardly any gain.
- Defrost loss from `dfprofile.cycle_loss_kwh` fitted two windows exactly but was worse over 48: error of the heat meanwhile
  0.53 against 0.39 kWh with the fixed start value, 12.9 changes a day. Two windows prove nothing.

## Correction of the compressor profile, 14 to 27 Dec (2026-12-27, owner's export)
- 1323 comparisons: error with the correction 0.09 kW, without 0.14 kW, mean −0.01 kW. The correction is not the error, it does
  not go to 0. At 2 to 6 °C about −0.16 kW are needed at 20 Hz and +0.07 kW above 45 Hz.
- Replay with `heatcorr`: 0.080 instead of 0.091 kW; 20 to 24 Hz 0.070 / 0.092, 25 to 44 Hz 0.074 / 0.077, from 45 Hz 0.137 / 0.145.
- The profile relearned on 14 Dec with the older import gave 2.18 instead of 2.02 kW at 20 Hz and 3.7 °C; the bars turned red then.
- From 23:45 to 0:00 the limit does not act on the owner's heat pump. Known and fine; leave these minutes out of analyses.
- A chart that waits for data must say so: "Wärme je Heizfenster" stayed hidden until two windows ran from defrost to defrost.

## Overshoot after a heating stop, 14 to 27 Dec (2026-12-27, owner's export, `overshoot.py`)
- 14 stops without a fire: mean rise 0.05 K, 7 rose by 0.03 K or more; mean 0.02 K more than planned. The largest, 0.23 K in
  2 h on 26 Dec (plan 0.01 K), came without sun after 2.5 kW. On 17 Dec 0.20 K were the sun and planned.

## Times outside the band, 14 to 27 Dec (2026-12-27, owner's export, `violations.py`)
- Below: 4 times, 26 h, 23 h avoidable. On 16, 22 and 23 Dec the plan expected the room below the edge at the latest reaction
  (2 to 3 h before; on 23 Dec only by about 0.03 K) and paused or heated little: the planning reserve was 0 or 0.05 K then.
  25 Dec was a forecast error (−0.39 K unexplained); reacting at the edge would have saved only 0.3 of 3.2 h.
- Above: 9 times, 41 h, 16 h avoidable, none seen by the plan. The room was warmer than forecast without a known reason. On 26 Dec
  the heat pump went on for about 5 h with 1.5 kW just above the grid edge; stopping would have saved 7.7 of 9.2 h.
- Raises without a fire: 12 on 10 days, room −0.03 ± 0.10 K against the plan with 4.2 ± 1.4 kWh less heat.
- The plan's edge moves with the room control. Compare a plan with the edge it expected, not with the later one; the PV edge must
  not drop on the clock, or every PV evening counts as a violation.

## Changes of the heat pump's parameters (2026-12-27, owner's export 14 to 27 Dec)
- The frequency limit changed about 41 times a day while heating, the supply setpoint about 63 times. Causes over 7 days: plan
  158, trim 84, icing 49. Before 10 of 16 hot-water charges the rate of the hour (0.73.1) drove the limit up to 69 Hz.
- Windows in December: median 67 min, 42 % shorter than 60 min. Heat at the same frequency falls by about 5 % within a window. The
  length is predictable to 16 % (median) from temperature, humidity and frequency; a quarter is more than 45 % off.
- Replay with the real module: 45 → 10 changes a day, sum of steps 178 → 97 Hz, error over 6 h 1.50 → 1.37 kWh, mean
  frequency 29.7 → 28.4 Hz. The learning adds little there (error 1.45 → 1.37), because the history already gives the length.
- Without the higher rate before hot water 0.3 to 2.1 kWh come later; the room is at most 0.025 K lower.
- Power snapshots of the log row overstate the heat error per cycle (0.66 kWh); `energy.heat_kwh` gives 0.07 kW. Use energies.
- `config.set_option` applies all options again: attributes set directly on `config` before are lost. Set entities with it too.

## Presence and the planning reserve (2026-12-26, owner's export)
- High compressor power in a dear evening had two causes: the plan treats the reserve like the band (same penalty), and the room
  was forecast 0.3 K too warm 8 h ahead, because nobody was at home for 6 h: 1.4 to 2 kW less heat than expected.
- Replay of that day with 0.6 kW less known from the start of the absence: 2.2 to 2.6 instead of 2.6 to 3.8 kW in the evening.
- A reserve that grows from 0 now to full in 8 h: over 11 days about 0.10 € a day less, but the same evening power (1.9 kW) and
  21.6 instead of 20.1 h below the band. Not built.
- `presence.py` on 25 days with only one phone in `zone.home`: 0.5 kW, but the error from an empty house 0.111 against 0.106 K, so
  it stays unused. One phone says "nobody" too often; that is why the record starts at the switch.
- Simulated houses, 30 days: without the effect used 0 of 12 times, with 0.3 and 0.6 kW 12 of 12 times.
- Judge a signal on the windows it changes: over all windows the gain is watered down by the hours somebody is there.

## Earlier comfort start (2026-12-26, owner's log 15 to 25 Dec replayed through `comfortguard`)
- After-fall of 12 starts out of a falling room: 0 to 0.18 K, 75th percentile 0.11 K. Starts out of a steady room must be left
  out: with them the percentile is 0.05 K and the trigger comes too late.
- 5 triggers at least 10 min before the compressor, 4 of them before a real fall below the edge. 25 Dec: 13:12 instead of a run at
  14:42; the old rule never came. Gain by the model only about 0.02 K, because the start itself still takes about 35 min.
- Simplified replay 1 to 25 Dec, after-fall 0.10 K, not during fires: 38.0 instead of 41.2 h below 22.2 °C (−8 %); with fires
  included no gain. The planning reserve helps more.
- With the reserve of 0.10 K the plan's low lies about at the trigger's level, so it may come around the planned start; check.

## Hidden error of the lowering (2026-12-25, owner's log 14 to 25 Dec)
- The result depends on how plans are chosen. All plans aimed below the target in dear hours, pooled per day: at the planned
  heat −0.10 ± 0.03 K after 7 to 12 h (5 days). One plan per lowering, taken when the fall starts (`lowering.py`): −0.04 ± 0.05 K
  (7 lowerings, +0.12 to −0.22 K). So the size is open; do not tune the model to the first number.
- Unexplained part per lowering: +0.04 ± 0.05 K before 20 Dec (4), −0.14 ± 0.03 K since (3). The basement valve is open since
  20 Dec. A suspicion only; 6-h checks of all plans show no such step (+0.04 ± 0.01 before, +0.02 ± 0.05 K since).
- All plans 6 h ahead, unexplained: −0.03 ± 0.03 K between 7 and 11, +0.04 ± 0.03 K otherwise.
- The airing flag stands in most lowerings (0.07 K / 20 min), so it cannot be used to leave them out.

## A chart test with a hand-made row hides a missing key (2026-12-25)
- The band per hour (0.95.5) was tested with `target_shift_k` written into the test row; the cycle never logged it. Test the
  key at the row `run_cycle` returns too.

## Eight visitors on 24 Dec (owner's export 25 Dec, local times)
- Room at the reference sensor 22.47 to 23.26 °C (18:17), WZ 24.9, Küche 25.1 °C. The observer's room correction adds up to
  about 11 kWh from 15:27 to 19:19, on top of the daily pattern; the household electricity was about 1 kW above the day before.
  The forecast 3 h ahead was up to 0.6 K too low: visitors are not foreseen.
- The room was above the band from 16:17, but the minimum run of 3 h (start 15:27 after hot water) held the heat pump until
  18:27, the degree minutes until about 19:20.
- Afterwards the forecast was 0.2 to 0.4 K too warm: three "airings" (`two_node_airing_drop_k` 0.07 K) froze the room at the
  old value for 50 min each. The start came right after the third one (01:14); then hot water until about 03:05. Lowest room
  22.32 °C at 06:15, 0.01 K below the band; weighted mean 22.06 °C.
- The disturbance rose from 0.15 to 0.27 kW and stayed; the plan's unexplained heat went from 3.0 to 6.1 kWh per day. The
  daily pattern hardly changed (up to 0.07 kW).

## Airing threshold, window and freeze (2026-12-25, observer replayed over the owner's grid, 41 days)
- 5560 forecast starts, measured weather and heat, set and daily pattern of 25 Dec, mean absolute error over 1, 2, 4 and 8 h:
  0.07 K / 20 min 0.0868 K, 0.06 / 20 0.0866, 0.10 / 60 and 0.12 / 60 0.0866, 0.10 / 20 0.0877, 0.15 / 20 0.0888, 0.25 / 10
  (default) and off 0.0899. The best pairs lie on a ridge (0.07 K per 20 to 30 min, 0.10 to 0.12 K per 60 min) and differ
  by less than the noise (0.3 mK); choosing the pair on 4 of 5 blocks does not beat 0.07 / 20 on the fifth (0.0871).
- **The advice of 13 and 25 Dec to raise the threshold to 0.15–0.25 K was wrong:** 1.9 ± 0.8 mK worse, 8 h 0.134 instead of
  0.127 K. The gain of the detection is that a fast fall does not become lasting unexplained heat.
- **The freeze of 1 h is what costs:** with 10 min 0.0854 K (1.5 ± 0.6 mK better, in all 5 blocks), 30 min 0.0858. In the
  1.5 h after a fast fall the 1-h error falls from 0.085 to 0.068 K; model room more than 0.1 K off 0.9 instead of 2.8 % of
  the time. Only 15 of 60 falls came back within the hour.
- Limits: hindsight for weather and heat, parameters learned on the same days, winter only, one house.
- **The room's own trend (replay 13 Nov to 28 Dec, 0.07 K / 20 min):** taking off the median slope of the 2 h before leaves 46 of 63
  detections, error +0.04 ± 0.16 mK, so equal. 0.08 K (the owner's setting in the exports of 28 Dec) without it: 38 detections,
  +0.58 ± 0.27 mK; with it 32, +0.89 ± 0.35 mK, so the trend goes better with 0.07 K. No detection at all: +3.3 ± 0.9 mK. From
  25 to 28 Dec the falls of 25 Dec 14:52, 26 Dec 11:47, 27 Dec 17:10 and 28 Dec 00:53 drop out, 7 of 11 stay.

## Delay of the walls and wind (2026-12-24, owner's grid 13 Nov to 24 Dec)
- Error 24 h ahead, 5 held-out periods, daily pattern refitted: ordinary set 0.188 K, delay 12 h 0.155, wind 0.164, delay 12 h
  with wind 0.143 (gain 0.044 ± 0.018). With the heat balance 0.175, 0.145, 0.155 and 0.140 (gain 0.036 ± 0.013). 8 h ahead
  0.111 to 0.108 only: an 8-h fit cannot see it.
- **The weight of the prior decides the result.** With the ordinary 0.05, prior = the set in charge, "none" was as good as
  anything (balance: 0.143 against 0.135, not significant; ordinary: no gain at all). That set was learned from the held-out
  days, so the comparison was unfair; 0.003 gives both sides the same knowledge. But it also makes "none" worse (0.143 to
  0.165 with 4 periods). The true gain over the set in charge is therefore less certain than the numbers above.
- The parameters have to be refitted with the delay; put on top of an existing set it helped hardly (0.185 to 0.180 K).
- The minimum over the delay is flat from 8 to 16 h; with 4 instead of 5 periods 6 h with wind came out.
- Simulated houses (35 days, weather with fronts, unknown heat 0.15 kW): neither effect: 0 of 14 used it; both (8 h,
  0.003 kW/(K·m/s)): 8 of 8, delay found 8 to 12 h; wind alone: 2 of 6, the check is careful there.
- A simulated PV course must not have whole days of 0: `pv_outage` drops them.

## A slow filter remembers (2026-12-24, owner's export 21 to 24 Dec)
- With `two_node_disturbance_sigma_kw` 0.001 the disturbance's own error settles at 0.030 to 0.039 kW: whatever it starts from
  is still there by 55 % after 72 h, by 28 % after 7 days, by 10 % after 14 days. My tests of 0.108.1 compared with "the new
  set all along" from the same start and could not see it. **Test a replay with a wrong start value.**
- Owner's log with the final code: 23 Dec 17:03 logged +0.26 kW, over 14 days +0.06; 24 Dec 03:33 −0.04 against +0.15; 08:05
  −0.05 against +0.12. A start 0.4 kW off changes the 14-day value by at most 0.01 kW, the 72-h value by 0.2 kW.
- Anything periodic within a day is not in x[2]. The pattern (range 1.8 kW since 23 Dec, before 1.1) subtracted from it made
  the planned unexplained heat run from −1.7 to +8.4 kWh within ten hours: 2.3 instead of about 5 kW in the 17-ct hours.
  Night re-planned (23:52 to 03:13): 0.108.2 +2.9 to +8.4 kWh, longer replay alone −0.2 to +3.3, both +1.6 to +1.7 kWh.
- 14 days of the owner's log are 27 to 30 MB (13.4 kB per row); read slim they cost 40 MB and 0.7 to 1.1 s on the test machine.

## Changing parameters under a running observer (2026-12-23)
- Unexplained heat over 24 h after a change, error against "the new set had been in charge all along" (owner's log 8 to
  22 Dec, mean / worst kWh). Fire heat 2.02 to 2.68 kW during a fire: difference of the moment 11.1 / 18.3, lasting
  difference only 0.9 / 1.3, replay over 72 h 0.2 / 0.7. Sun heat by 15 % in the sun: 6.9 / 26.4, 1.3 / 1.7, 0.6 / 1.1.
  Whole second set of the heat balance: lasting 3.1 / 7.1, replay 1.5 / 4.7. Starting at zero: 3.9 to 5.2 on average.
- Protecting only the slow part is not enough (up to 5.5 kWh on average): the fast part feeds the slow one afterwards.
- A replay must start with the filter's certainty of that time: with today's covariance the first days after a restart
  were wrong by up to 13 kWh, with a wide one 2.3 on average; with the logged `sd_dist` 0.1.
- `observer.power_kw` in the log is already without the return valve's share (`kv`).
- A wrong lasting part heals slowly by itself: more than half was left after 24 h in a simulation.
- Not preheating but unexplained heat decides whether the plan looks dearer than the heating curve.

## Import per area (2026-12-23)
- The owner's house fit already used no imported day: his PV column is not imported, and days without any PV value do not
  count since 0.105.0 (`data.pv_outage`). A fit over 60 days with the rows before 14 Nov equals the fit from 14 Nov on.
- What still came from the import: room models, valve and sun protection profiles, about half of the fires, and the long
  heat-pump profiles he wants to keep.
- 22 fires since 11 Oct, 11 of them since 14 Nov: enough for the learned course (at least 3).
- `pd.Timestamp(seconds, tz=...)` without `unit="s"` reads nanoseconds: `stats.start_of_history` and
  `dfprofile.relearn_since` gave 1970; the test used an ISO text the manifest never holds and hid it.
- A generator argument used inside a comprehension's condition is empty after the first round (`set(areas)` belongs before it).

## Fireplace in rooms and plan (2026-12-23, owner's export, 23 fires since October)
- Extra warming against the same clock time on days without a fire after 1 / 4 / 6 h: WZ 0.66 / 1.16 / 0.92, Küche 0.27 /
  0.68 / 0.54, Flur EG 0.11 / 0.36 / 0.30, Flur OG 0.06 / 0.21 / 0.18, K1 to K3 and AZ up to 0.1 after 4 to 6 h, SZ none,
  reference 0.13 / 0.33 / 0.29 K.
- An own delay per room (one or two extra time constants, leave-one-fire-out) made WZ and Küche better but not the weighted
  mean the plan uses (0.059 to 0.060 against 0.058 K over 12 h). **Not worth building again.**
- `sensor.rt_mittelwert` follows the mean of Flur EG and Flur OG (difference 0.005 ± 0.04 K in December); the CSV import
  holds about the mean of all 11 rooms: 0.26 K colder, weaker reaction to a fire. The same fires (14 Nov to 5 Dec) give
  k 1.8 kW with the import and 2.9 kW with the sensor (t0 36 °C). A changed reference sensor changes k, not only the level.
- 0.106.1 had not taken effect in the owner's store: room, outdoor, supply still came from the import where Home Assistant has
  values. The export could not show why (manifest and job status were missing).
- Effect of the wrong history: reference about 0.06 K too cold 4 to 8 h into a fire, deviation of the rooms 0.05 K too warm;
  both cancel in the weighted mean. Expected after the hand-over: k about 2.7 kW at t0 36 °C.
- Rooms with on/off against strength of the fire: WZ 0.281 to 0.260 K after 3 h, weighted mean unchanged.
- Rest of a fire at its start: 23 Dec 09:53 forecast 15.2 kWh, ten minutes later 8.8; the plan switched to 0 kW for one
  cycle. Scaling the mean course by one early reading is worse than the mean course alone during the first 50 minutes.

## Why the expected saving fell (2026-12-23, owner's export 20 to 23 Dec)
- Forecast PV for 22 Dec about 19 kWh, measured 11: the plan had waited for the sun, the room fell to 22.1 °C at a target
  of 22.3. Reheating (up to 70 kWh in 24 h) against the heating curve's 63 kWh made that comparison negative (down to
  −1.68 € per day). The parameters had not changed.
- The chart divided the heating-curve saving by the 24 logged hours although a 48-h plan's amount covers 48 h: twice too high.
- A plan with a hot-water charge ends about 6 kWh colder than C, which does not know the charge: about 0.4 to 0.5 € of the
  shown saving per day was only owed heat (23 Dec: 0.54 € shown, about 0.05 € left).
- Cutting a 48-h plan at 24 h without valuing the stored heat would be wrong as well: at that point it held 8 kWh more than
  C on average (−7 to +22 kWh).
- Measured 2 to 22 Dec: 49.18 € against the heating curve (1 negative day), 4.53 € against C (9 negative days of 21).

## The import disagreed with the sensors (2026-12-23, owner's data)
- The CSV import (applied 2026-12-05) had PV without the second inverter: 319 W on average against 508 W in Home Assistant
  (15 Nov to 3 Dec); clear 14 Nov 18.7 against 34.3 kWh. Up to the extension in April/May 2026 it was right.
  `sensor.pv_leistung_gefiltert` itself measures 10 and 5 kWp. The conclusion of 0.105.0 that the sensor misses the
  modules was wrong: it came from the store, not from the sensor. **Compare the store with the sensor first.**
- The imported room was 0.26 K below the configured sensor; outdoor, supply and return were equal.
- The evaluations of 0.104.0 to 0.106.0 stay valid: they used the store and 5 and 5 kWp throughout.
- With Home Assistant alone from 14 Nov (40 days) the nightly fit gives gpv 1.24 (mixed data: 1.32) and the same error
  on the validation days (0.085 K after 4 h). With a weak prior gpv falls to 1.04 and December is predicted
  0.15 K too cold in sunny hours: two errors had partly cancelled out.
- Home Assistant's history export gives older times as hourly means stamped with the **end** of the hour (6 Oct against
  the clear-sky course: 0.44 kW off with the end, 1.07 kW with the start).

## Sun without a PV sensor (2026-12-22, owner's data October and November 2026)
- Weather codes alone remove most of the error of a model without sun (sunny hours, 8 h ahead: 0.34 → 0.22 K); the
  owner's brightness sensor is as good as PV (0.16 against 0.17 K).
- That sensor reads about 200 lx per W/m² under a clear sky, not the usual 115: it hangs on a wall. A fixed factor
  would be wrong, so the clear-sky reading is learned.
- Medians of the measured clearness fit the chosen factors: partly cloudy 0.84, overcast 0.38, rain 0.13.
- Closed loop, simulated house: overheating falls a lot, the heat used only by 1 %. The gain is comfort, not money.
- `test_storage_goals` fails when the machine is overloaded: the solver hits its time limit after stage 1.

## Sun heat per kW PV changes over the year (2026-12-22, owner's data and geometry)
- With gpv learned on 60 days, the next month's room is predicted too warm in spring (+0.23 K in March) and too cold
  in November (−0.23 K). The geometric course removes most of it: error in sunny hours 0.208 → 0.160 K.
- The sizes must be those of the PV data used (here the store, see 0.106.1 above). 5 kWp south and 5 kWp north give 0.160 K, 10 and 5 0.164 K, south only
  0.175 K. On clear days from November to January the store matches 5 and 5 within 3 % (2 Dec 2025: 16.1 against 15.8 kWh).
- Windows only to the south overcorrect in May; half of them to the east and west fits best.
- 222 of 553 days in the store have PV 0 all day; 15 of them (April, May 2026) counted as valid days without sun.

## Computing needs (2026-12-22, measured in a container with the owner's state)
- Peak memory: control loop 200 MB (plan 24 h) or 380–420 MB (48 h), dashboard 133 MB, nightly fit 208 MB.
- At 25 % of a core: cycle 0.1 s, plan 1.4 s (48 h: 14 s, against 10 s at full speed), fit 103 s. No Home
  Assistant history was fetched in that run.

## PV forecast formats (2026-12-22, from the integrations' documentation)
- Solcast's `pv_estimate` is the mean power of the period in kW and `period_start` its start: placing it at the
  start would shift the sun 15 or 30 min early. Its sensors hold one day each, so today and tomorrow are two.
- Forecast.Solar's sensors have no hourly attribute; `forecast_solar.get_forecast` returns `watts` by time.

## A sign of life is not a sign of control (2026-12-22)
- In shadow mode FloorTwin keeps writing its own sensors but not the shared ones, so
  `sensor.ml_vorlauftemperatur` freezes while the status looks fresh. Whoever passes it on must check the
  attribute `mode` as well as the age.
- An automation with `mode: restart` and a delay never finishes when a trigger comes more often than the
  delay; wait only where that trigger is silent.

## Sensors while the add-on is stopped (2026-12-22)
- MQTT sensors with an availability topic turn unavailable when the add-on stops and lose their
  attributes. Anything an automation needs in exactly that case must leave the topic out and be retained.

## Heat balance and disturbance (2026-12-22, owner's data October to December)
- The supply-only fit put about 35 % more heat into the floor than the meter measured and learned a U
  that was too high (0.123; daily balances over 50–67 days give 0.10–0.11 kW/K). Median of measured
  heat / (supply − screed) is 0.84–0.90 kW/K, the ordinary set assumes 1.01, the second one 0.86.
- 11 cut-off dates, days after them, ordinary against second set: 4 h 0.086 / 0.088 K, 24 h with
  measured heat 0.29 / 0.20 K, heat 0.68 / 0.45 kW. The ordinary set of 22.12. already knew these days.
- In the closed loop the storage plan got 80 % of the heat it planned with the ordinary set (92
  planned, 74 kWh delivered) and 104 % with the second one (72 / 75).
- Over 24 h with the measured heat the real room ends 0.22 K warmer than the ordinary set says and
  0.03 K warmer than the second one (the first loses too much heat).
- Simulated house (U 0.225): ordinary 0.206 / 0.276 from a low / high start, second 0.220 / 0.245;
  without a heat meter and 15 % wrong flow 0.219.
- A closed-loop test must give the plant the heat that the supply really delivers. With the planned
  heat the mismatch between model and house disappears and the test shows nothing.
- `two_node_disturbance_sigma_kw` 0.001 is right: 0.003–0.03 were equal or worse at 4, 12 and 24 h.
- 28 observer "restarts" in 14 days were changes of the parameter signature, mostly the learned
  fireplace heat moving by 0.001 kW, at least 12 on nights with a rejected fit.
- What one parameter set leaves unexplained must not be used with another: fireplace heat, daily
  pattern, start disturbance and missing heat belong to their set.

## Fresh-eyes review (2026-12-22, simulations of a 9 kW house, 26 days)
- An acceptance rule that rejects a step because it is too large must shrink the step, otherwise the
  deterministic fit repeats it for ever. The owner's 82 runs never hit this limit.
- U is weakly identified from 8 h windows: the fit ended at 0.283 instead of 0.225 kW/K with a good
  prediction, traded against q0. A daily energy balance over 26 days gave 0.231 ± 0.012.
- Controller C hardly needs a right model: with the reference house's values in the 9 kW house the
  room stayed between 20.9 and 21.3 °C at target 21.
- The disturbance's time constant is about 150 h in steady state but short after an observer restart
  (owner's log: 0.19 kW change per hour in the first 3 h, 0.02–0.04 after a day; 28 restarts in 14 days).
- A room sensor with 0.5 K resolution makes the room 0.23 K too cold; 0.1 K is enough.
- Storage plan against "without storage" in 9 cases: never dearer; mean room within 0.07 K.
- Flow from heat output and spread on the owner's log: median 14.2 l/min (setting 15).
- A wrong flow (13 instead of 22 l/min) ends with a heating curve about 0.5–1 K too high.

## Plan vs actual and missing heat (2026-12-22, logs 01.–22.12.)
- To find model errors, simulate with the inputs measured afterwards. Compared with planned inputs
  the errors cancel: plans ask for too much heat and the model lacks heat.
- The disturbance is mostly negative (mean −0.1 kW) although the model lacks heat. The return
  temperature pulls the screed up by about +0.25 kW every cycle and the disturbance takes part of it
  out again. The missing heat is the sum corr_screed + corr_room + disturbance; the screed part
  alone counts too much (best share 0.5 instead of 0.7 at 24 h).
- Other outdoor corrections (decay 1.5–24 h, half the lasting part, hour-of-day profile) gain at
  most 5 %.
- Single closed-loop runs of a week differ by about ±1 h below the band by chance; compare several
  runs with shifted starts before judging comfort.
- In tests, `config.set_option` re-applies all options and undoes a `monkeypatch.setattr(config, …)`.

## Data and physics
- Validation 2026-11-10 to 30, prediction MAE after 1/4/8 h:
  - P3b: 0.039 / 0.097 / 0.139 K;
  - legacy: 0.17 / 0.44 / 0.55 K.
- 60-day fit: validation MAE after 4 h ≈ 0.09–0.10 K.
- Fit with the 55 °C fireplace threshold: cr 28.6, cs 6.03, r 0.777, u 0.131, gpv 1.01, bl 0.378,
  gfp 5.05, q0 −0.156, s0 1.24, η 1 (time constants 2.5 h / 46 h).
- The HA event grid and the CSV grid agree within 0.1 % in energy.
- An air-source heat pump without sun needs about 12 % more heat than the building heat curve
  suggests; the legacy building curve was too flat.
- The disturbance σ must be slow (0.001 kW): faster values worsened the 4-h prediction.
- In shadow, an integrator winds up on errors of the real controller, so Ti = 0 in the legacy
  shadow. In FloorTwin, Ti = 12 h is active because C acts itself.
- Controller C feed-forward over 2 × screed time only. Averaging over the full 12 h lets
  tomorrow's midday sun lower the screed target in the night.

## s0 is inconsistent between fit and observer (found 2026-12-01, fixed in 0.4.1)
- The fit (`data.predict`) drives the horizon with the planning model η·ṁcp·(VLT − Ts). The screed
  starts at RLT + s0 at the beginning of a 12-h warm-up integrated with measured power, so the
  initial value is forgotten (screed τ ≈ 2.6 h). **s0 is barely identified by the fit.**
- The observer uses RLT + s0 as a screed measurement (σ 0.3 K) during every heating period and
  is driven by the measured power, so s0 sets the observer's screed level.
- With the fitted s0 = +1.25 K, the power-driven screed is on average **1.0 K below** the return
  while heating (seed data, n = 3605); for the old set (s0 0.47) it is 0.5 K below. The observer
  is therefore pulled ~2 K too warm, and the disturbance compensates: the legacy auto-set shadow
  ran to −2.6 kW in the night of 2026-11-30/12-01; the config set drifted to −0.8 kW.
- Observer replay on 2026-11-10…30 (auto parameters, prediction with measured future power):
  - s0 +1.25: disturbance mean −1.27 kW, MAE 4 h 0.131 K;
  - s0 +0.5: −0.69 kW, 0.125 K;
  - s0 0.0: −0.30 kW, 0.122 K;
  - **s0 −0.5: +0.09 kW, 0.119 K**;
  - s0 −1.0: +0.48 kW, 0.117 K.

  A larger return-measurement σ (0.6 K) hides the bias but does not remove it.
- Fix (0.4.1): s0 is removed from the least squares and estimated by replaying the runtime
  observer over the training data, bisecting s0 until the mean disturbance is 0. It is exempt
  from the step limit; validation-day mean disturbance check ±0.5 kW.
- Result on the owner's store (HA data up to 2026-12-01, auto parameters): s0 +1.25 → **−0.41**;
  validation-day disturbance −1.74 → **−0.22 kW**; 4-h MAE unchanged (0.116, the predictions do
  not depend on s0). Runtime about 8 s per fit.
- eta was not re-checked separately: the planning model uses the power-driven screed definition
  that the corrected observer now shares.

## Nightly fit acceptance (observed 2026-11-30…12-01)
- Runs 2 and 3 were accepted although the validation MAE got slightly worse (0.1125 → 0.1126,
  0.1158 → 0.1159), allowed by the 2 % tolerance. gfp moved 5.05 → 4.68 → 4.47 without any gain.
  The tolerance lets the parameters random-walk; better accept only on a real improvement (or no
  change with a minimum gain).

## Simulation (closed loop, tests/fake_ha.py house)
- A setpoint step 21.8 → 22.3 °C settles within ±0.1 K; overshoot ≤ 0.18 K.
- With a 30 % model mismatch it stays within ±0.1 K, with 7–19 outlet changes in 72 h.

## Storage LP
- Iterating a COP correction for the planned supply oscillated and gave bang-bang plans with a
  negative saving. Modelling the convex electricity curve with segments in the LP fixed it.
- A baseline simulated at 10-min resolution is not exactly representable by hourly plans: use
  hourly blocks for the terminal energy and the comparison.

- Plain upper band limits make a room that is warm from fireplace or sun "infeasible". The planner
  then delays all heat and pays more later. Use max(band, baseline room) as the upper limit
  (0.8.3); "the heat may add nothing above the band" was too strict, because pre-charging the
  screed before the fire goes out is needed.

## Screed − return over the outdoor temperature (owner export 2026-12-19 16:11)
- Observer replay with the exported parameters (s0 −0.22 K), heating rows without DHW or fire,
  25.09.–19.12.2026, n = 5101 (10-min).
- Mean screed − return: −0.40 K at +10 °C, −0.50 K at 0…+8 °C, −0.6…−0.7 K at −4…−8 °C. Monthly
  mean: Oct −0.42, Nov −0.53, Dec −0.61. So the observer sits ~0.3 K further below the return
  than s0 says.
- Slope +0.014…+0.019 K per K outdoor, robust to PV, P, run time and hour; R² only 6 %.
- PV: no effect (+0.01 ± 0.02 K per kW).
- Price (December only, 18 days): −0.7 ± 0.2 K per €/kWh after hour, ramp and disturbance
  (~0.15 K over 0.37–0.60 €/kWh); it correlates with the disturbance (r 0.51), so weakly
  supported. With price in the December model the outdoor slope vanishes.
- Strongest driver: the return rising ≥ 0.3 K/h gives −0.61 K, falling gives −0.38 K (one-node
  screed lags the water); with it R² rises to 17 %.
- Consistent with 2026-12-14 (s0 per window 0.028 K/K). Decision: s0 stays one value, the card
  was removed.
- Return over the outdoor temperature (daily means while heating, 78 days): −0.131 ± 0.016 K per K
  of the 24-h outdoor mean (R² 0.77); the model's steady state gives −r·u = −0.124 K/K, levels
  within 0.15 K (−4 °C 25.79 vs 25.78, +8 °C 24.05 vs 24.29). Supply −0.18 K/K.
- With PV the slope stays −0.12 K/K (PV −0.33 ± 0.28 K per kW daily mean, unclear); December
  price over 19 days gives no clear effect. The relation is in the model; no change needed.

## Pitfalls found
- 0.111.1 (owner screenshot 2026-12-24): the clean-up of 0.55.2 removed learned steps `<= min_hz` instead of `== min_hz`
  from the threshold up, so a real 20 Hz was learned and deleted 16 times in two hours at 5 °C. The chart then joined
  −2 °C/25 Hz and 6 °C/20 Hz. A line between learned points hides gaps: draw what the plan uses.
- 0.87.3 (owner export 2026-12-18 23:34Z): after a defrost the NIBE passes the cap (25 Hz) while
  ramping up, then runs ~48 Hz for about 10 min. The minute loop's recovery (2 ticks at the cap)
  ended at the pass, so 48 Hz was learned as floor[0 °C] next to 25 Hz at −2 °C. A wrong floor
  raises the plan's smallest continuous heat (1.6 → 3.1 kW); with a 2-kW night demand the MILP
  then prefers a 3-h pause. Learned floors so far: −5 °C 31 Hz, −2 °C 25 Hz, +1…+3 °C 20–22 Hz.
- Importing the legacy observer also imported its disturbance (−2.6 kW, compensating the wrong
  s0) with a tiny variance, so it stayed. Controller C then asked for 29.4 °C instead of about
  23 °C (owner's report, 2026-12-01). The disturbance must be reset whenever the parameter set
  changes (`Observer.rebase`, triggered by a parameter signature in the state).
- The legacy import copied `fit_last_run.json`; because the legacy add-on had fitted the same
  morning, FloorTwin's scheduler considered the day done and the wrong s0 (+1.25) stayed active
  (owner's log 2026-12-01 08:38: screed 25.4 °C, C outlet raw 22.4 °C). Fixed in 0.6.2: the file
  is not imported, and a legacy-origin set triggers an immediate fit.
- The fireplace assumption restarted every cycle ("3.5 h more" while on), so after a long fire C
  would wait too long and the room could sag when the fire went out. Since 0.7.1 the elapsed time
  comes from the entity's `last_changed` (owner's fire lit 09:31; at 09:54 3.1 h remained).
- The climate mode must not be taken from the operating-mode sensor alone: during DHW it is not
  "heat", so FloorTwin reported "off" and the load forecast dropped to standby. During
  blocking/grace the last active mode is kept (0.8.1).
- Using `last_changed` of the fireplace entity as the fire start fails when the entity flaps. A
  start memory with a 60-min gap rule, persisted in the state, is needed (0.8.1).
- Forecast inputs must use the cycle time, not the wall clock (replays and tests otherwise see no
  PV).
- The grid column **P is in kW** (PV is in W). Dividing P by 1000 again made a first s0 estimate
  wrong (0.06 instead of −0.41); synthetic test data must use kW too.
- Synthetic test data must use the planning-model supply (screed + P/(η·ṁcp)), not
  return + P/ṁcp; otherwise a true parameter set predicts worse than a wrong one whenever s0 ≠ 0.
- Synthetic test houses with little excitation make parameters hit their bounds (r). Test the
  acceptance rules with a stubbed least-squares fit, and the s0 estimate with a known house.
- Rounding an interval to whole minutes adds an edge minute (11 instead of 10 samples):
  integrate the zero-order hold exactly.
- In shadow, predictions must be checked against the outlet that really reached the heat pump,
  not FloorTwin's own outlet.
- The step limit after the clamp can lead back outside the bounds: clamp again at the end.
- A shell command with `key: value` inside a plain YAML scalar breaks the whole workflow file;
  GitHub then shows a failed run with no jobs. Use block scalars (`run: |`).
- Starting a subprocess with `open()` as stdout leaks the parent's file handle unless it is
  closed.

## Heat pump behaviour and storage plan (owner data 2026-11-30/12-01)
- NIBE minimum modulation while heating: ≈ 0.4 kW electrical (5–25 % quantiles 394–418 W) and
  ≈ 1.5–2 kW thermal; the compressor runs for hours at that level (one run of 23.6 h, one of 8 h).
  Hourly mean heat is mostly 1.5–2.5 kW.
- Storage plans were stable from cycle to cycle (identical first 12 hours from 11:31 to 12:11);
  the zig-zag inside a plan came from ~1 ct hourly price differences with no switching cost.
- Expected storage savings at ±0.1 K with a warm room (22.7 °C) are tiny (≈ 2 ct/day); the value
  comes from larger spreads and PV.
- Pitfall: `PriceOptimizer.get_current_price` returned the last entry's price for any later time,
  so before 13:00 the planner saw tomorrow's night as known (`prices_known_hours` 24). Use
  `data_end()`.
- Pitfall when comparing control strategies over a window: the stored heat at the window ends
  differs (storage active started the 24-h window discharged and ended charged: +3.3 kWh th).
  Value the change of Cr·Tr + Cs·Ts, otherwise the storage looks 5 % worse than it is.
- Simulated house, 0 °C, Tibber-like day (0.30 night / 0.45 peaks / 0.38): plain C 6.03 €, flat
  offsets 5.88 €, storage active 5.84 € per day. The flat ±0.1 K offsets already capture most of
  the value with this band; the planner gains with larger spreads, PV and known next-day prices.
- With only today's prices known (before 13:00), the afternoon value of storage is small (≈ 5 ct);
  a smoothing cost of 0.01 €/kW was enough to suppress it.
- Offset jumps found 2026-12-01: (1) "positive wins over negative" made the target jump from the
  expensive offset to ≈ 0 when the PV coverage crossed the ramp start; (2) the effective-price
  expensive rule held the full −K while the current hour stayed the maximum and fell to 0 once
  the min-spread gate closed (≈ 620 W at 2.8 kW demand). A scan in 10-W steps catches both.
- Integral windup after the fireplace (2026-12-01): the fire freeze ends with the fire, but the
  room stays 0.3–0.4 K too warm for hours; with C still asking for a little heat the conditional
  integration does not freeze, and I ran to −0.42 K·h in 1 h. I −1.2/−2.0 K·h lowers the
  simulated room to 22.24/22.20 °C about 18–24 h later (Ti 12 h, Kp 2).
- Heat transfer check on the owner's logs (2026-12-01): measured heat / (supply − observer screed)
  median 0.96 kW/K vs model kw 0.92 (13.2 l/min); heat / (supply − return) 0.91. The planning
  formula kw·(outlet − Ts) matches the data despite s0 (return − screed median −0.16 K).
- Storage LP pitfall: the Qg/Qp split is not unique where the grid-band constraint does not bind;
  report the PV heat from the PV electricity used (min(Q, E_pv·COP)).
- With the hour-end supply limit an 8-kW PV charge is capped by clamp_max_abs (35 °C): the room
  only reaches ≈ +0.11 K over 4 PV hours at 0 °C instead of +0.15 K.
- 2026-12-01 12:11–16:15: requested supply 1.0–1.5 K above the standing water → minutes to start
  stayed 200–700 for hours (GM at the +100 cap after the fireplace); at +3.4 K the compressor
  started within 10 min. Deep GM at start (−315) → 6.4–7 kW for ~3 h. A setpoint "just above the
  screed" is not a heat request for a GM-driven NIBE.
- Owner's thermal power sensor (sensor.nibe_th_leistung) is negative in ~12 % of the samples
  (down to −12.5 kW): defrost takes heat from the floor loop. The observer, fit and COP learning
  already use it signed; only the HP-drive feedback needed the defrost balance (0.17.0).
- Wizard formulas checked on the owner's house (2026-12-02): Cs = 0.556·A·d and R = 1/(h·A) with
  h ≈ 7 W/(m²·K) for parquet hit the fit within 1–6 %; U from the design heat load is ~20 % higher
  than the fit (safety margins, design air change, no gains); Cr of a timber-frame house with screed
  floors ≈ 0.17 kWh/(m²·K) – far above "light construction" values.
- Streamlit AppTest: setting session_state does not fire widget on_change callbacks – logic that
  must run on navigation belongs in the script body, not only in the callback.
- Streamlit `st.segmented_control`: clicking the selected option deselects it (value None) – restore
  the previous page explicitly, otherwise the app falls back to the first page.
- The NIBE keeps integrating degree minutes during DHW against the requested heating supply:
  a held setpoint above the cooling heating water digs the GM (−143 in 80 min) and causes
  unwanted heating afterwards. Mirror the intent instead (off / GM-neutral).
- Plotly `add_hline` does not extend the autorange: band lines above or below the data disappear –
  set the axis range from data and band lines.
- Smallest NIBE stage delivers ≈ 2.0–2.1 kW thermal (owner's log 2026-12-02); requests below it make
  the delivered-heat feedback lower the setpoint until GM > 0 → stop/restart cycles.
- Storage MILP (24 binaries, ~1000 vars) solves in 0.2–0.5 s with HiGHS. In a receding horizon a
  start cost of 0.15 € keeps the heat pump on at 0 °C (the daily pause in the 17–20 h peak is not
  worth a start) – +0.54 € / 72 h; at 10 °C 5 → 3 starts for +0.37 €; ≈ 0.18 € per avoided start.
  Minimum run 2 vs 3 h made no difference once start costs exist.
- Pitfall when evaluating storage plans: a constant COP overstates the value of pre-charging and
  pausing (0.73 vs 0.54 € at 0 °C); use the planner's own electricity (`el_grid_kwh` + `el_pv_kwh`).
## Per-room heat from the distributor sensors (owner data 2026-11-28…12-01)
- Q_circuit = c_p·q·(VL − RL); the 18 circuits summed to 2.26 kW at night vs 2.25 kW Pth (DHW
  excluded) – flows and sensors are consistent; use this balance as the data-quality check.
- Heat is **not** proportional to flow for high-flow circuits: water side and floor side are in
  series, 1/G = 1/(c_p·q) + 1/K_floor. Bad OG had 22 % of the flow but ~14 % of the heat.
- Floor → room conductance per m²: tiles 5–8 W/m²K, EG parquet 4.4–7.6, OG parquet 2.4–3.5
  (K1/K2 with rugs). In K1/K2 +10 % flow gives only ~+3 % heat; throttling the EG rooms and a
  slightly higher supply is the stronger lever.
- Night spread 0.70 K (K2 21.89 … Küche 22.59); a damped half step predicts ~0.34 K, nearly
  independent of the assumed room coupling (2–5 W/m²K). With K1/K2/bath capped at today's flow
  the optimum still balances by throttling the others (total ~10.2 l/min, supply +0.8 K).
- Night course (00–06 h, relative to the regulated mean): Küche/WZ/AZ fall −0.02…−0.07 K/h (day
  gains decaying), SZ rises +0.08…+0.15 (occupants), Bad OG +0.03…+0.07; the mean of all rooms
  falls −0.02…−0.06 K/h. Using the last hour and down-weighting drifting rooms matters: with the
  last-hour values the spread is 0.75 K (Küche +0.32, K2 −0.42 to the mean), not 0.70 K.
- Per night the energy ratio Σ circuits / Pth was 0.90–1.03 (DHW samples excluded, defrosts kept;
  excluding defrost samples made it 0.7–0.8 – wrong).
- A low-priority room far below the target (Ankleide 18.6 °C) must not get a squared target term:
  even with weight 0.1 it dominated the optimum (WF 0.4 → 2.6 l/min). It now only wishes
  "up to +0.5 K warmer than now".
- GP1 (VVM 500, IHB DE 2321-1 p. 33): max curve 88 kPa flat to 0.2 l/s, 77 at 0.4, 45 at 0.6,
  24 at 0.71 l/s. At 12.75 l/min (0.21 l/s) the pump is on the flat part → the distributor is a
  near-constant Δp source; throttling one circuit hardly changes the others. Circuit flows of
  0.4–0.65 l/min in 16×2 pipe are laminar (Re 900–1400, Δp ∝ q), 1.2–1.5 l/min transitional
  (Re 2600–3300): a speed increase (Δp ∝ n²) helps the low-flow EG circuits most (≤ +23 % at
  90 → 100 %) and the fully open high-flow ones least (~+11 %).
- Plan accuracy on the owner's house (2026-12-01/02): room after 1/3/6 h ±0.04 / 0.07 / 0.08 K with
  no bias – the two-node model plus observer is good enough to plan on; the weak link is the heat
  actually delivered per hour (NIBE stages, ±1.1 kW before the on/off plan).
- Compressor profile (owner's NIBE, 2026-11-27…12-01 frequency history):
  steady frequencies cluster at about 25, 48 and 74 Hz at 0 °C (plus transitions and DHW at
  60/74/79 Hz); with the thermal power the stages deliver 2.2 / 4.3 / 6.5 kW, linear in f
  (0.19 + 0.085·f kW, ±0.04 kW). The GM-depth estimate from the cycle log agreed (2.09 / 3.97 /
  6.7 kW). The steady filter must drop the first 10 min after a start and 15 min after a defrost,
  otherwise the thermal-power lag smears the stages.
- NIBE frequency programmes (frequency history 2026-11-27…12-01 + owner): after a start ~4–6 min at
  40 Hz (after a long pause briefly 60 Hz), then the ramp to the chosen frequency; before a defrost
  a ramp to ~60 Hz for ~5 min, after it ~7 min at 40 Hz, then down again. With only 10/15 min
  exclusions these 40/60-Hz phases showed up as extra "stages" in the profile.
- Defrost history 2026-11-14…12-03 (owner's CSV, 173 defrosts):
  - Steady COP without defrost falls with frequency at the same outdoor temperature: at −3 °C
    20 Hz 4.61, 30 Hz 4.43, 40 Hz 4.32, 50 Hz 4.16, 70 Hz 3.84; at 0 °C 20 Hz 4.84, 40 Hz 4.56,
    70 Hz 4.17 (supply rises 28 → 32 °C with the stage, part of it).
  - Runtime between defrosts is ~70–80 min up to ~65 Hz (the NIBE timer), ~30–40 min above 65 Hz.
    Net COP of whole defrost cycles at −4…0 °C: 3.0–3.4 up to 65 Hz, 2.7–3.0 above; net heat
    1.8–1.9 kW at ≤ 30 Hz (steady 2.26) and 4.0–4.5 kW at > 65 Hz (steady 6.4). A defrost costs
    about as much at low as at high frequency, so it weighs more per kWh at low frequency, yet low
    frequency stays the cheapest.
  - Time-to-defrost sensor: 65535 while BT16 > about −3 °C, counts down 1 per minute from an
    adaptive start value (25…109 min) once BT16 < −3 °C (median BT16 at the start −3.2 °C). Early
    defrosts with the countdown still running: 4 of 173, all at 60–76 Hz with BT16 −16…−19 °C;
    timer defrosts started at BT16 median −9 °C (−3…−19). 8 of 173 defrosts lasted 18–24 min with
    −1.4 kWh heat (normal 12 min, −0.13 kWh).
  - Fitting log(runtime) on frequency and outdoor temperature explains only ~50 %: the adaptive
    timer start value dominates; humidity (BT16 depression) adds little in this data.
- Defrost profile on the owner's CSV (0.28.0 code): net factor per bin 0.78–0.85 at 20 Hz,
  0.73–0.79 at 30–40 Hz, 0.63–0.71 at 70 Hz (−4…0 °C); a HA defrost signal held across a data gap
  makes a 13-h "defrost" – cycles with defrosts > 45 min are dropped.
- Night 2026-12-02/03 (−1 … −2.7 °C, active storage plan at 6.3 kW): defrost every 35–40 min, each
  blocking 12–24 min; 2.97 h of 7.6 h were defrost/recovery with −2.7 kWh net heat and 3.7 kWh
  electricity. Heating cycles alone: 6.0–6.35 kW at COP 3.7–4.0; overall 3.4 kW at COP 2.3. The
  measured heat during a defrost is negative, so "delivered ≥ 0.3 kW" is no running signal there.
- Owner's active storage night 2026-12-02: each defrost with the held setpoint deepened the GM by
  ~55 (−240 → −296, −295 → −349; −349 looks like the sensor's lower limit) and left the NIBE in stage
  3 (6.5–6.9 kW). An anti-windup that sets the correction to "floor − model outlet" stores the floor
  offset: it must only stop the correction from falling further.
- Storage plan series `room_end_of_hour`/`screed_end_of_hour` are the state one hour after each hour
  start; the dashboard had drawn them at the hour start, so every plan curve looked one hour early
  and its first point never matched the measured room/screed (owner's screenshot 2026-12-03: plan
  screed 24.6 at "now" vs measured 24.9). `heat_kw`, `price`, `supply_expected` are hour values.
- State files are split: `floortwin_state.json`, the log and `balance.json` in the data folder;
  fit, grid, `hp_profile.json`, `defrost_profile.json`, `outdoor_bias.json` in `two_node_data/`.
- Plan stability (owner's export, 2026-12-02/03, 5-min cycles since 07:04): hour 0 on/off flipped
  only 5 times in 153 plans, but the next 6 h changed by a median 1.8 kWh per cycle (P90 4.9);
  withdrawn starts at 18:47 and 09:33. Re-solving the 09:57 inputs: room −0.06/−0.03/+0.03 K gives
  first hours 0 2.9 4.2 / 0 1.6 4.2 / 0 0 3.1 1.5 kW; PV surplus ×0.8/×1.2 shifts heat between
  hours 2 and 3. The plan uses the raw room sensor (`m.room`), while the observer room is smooth
  (22.443 → 22.517 over the last hour without steps). With the sun up, the baseline room already
  reaches the PV band (22.69 vs 22.7 °C): the PV-funded hours are interchangeable, so the MILP
  picks almost at random between them.
- Streamlit: a widget's session-state value can only be changed before the widget is created –
  reset values in an `on_click`/`on_change` callback, never after the button returns True.
- Plan-change cost, closed-loop test (`scripts/plan_stability_sim.py`, owner's plan inputs of
  2026-12-03 09:57, 24 h, 5-min cycles, 3 seeds; cost adjusted for the stored heat at the end):
  normal noise (gain σ 0.08, PV 20 %): old 0.75 kWh median change / P90 2.9 / 1.3 withdrawn /
  1 young stop / 10.38 €; filtered room + protection 0.67 / 2.4 / 0.3 / 0 / 10.28 €; 0.01 €: 0.41 /
  1.85 / 10.26 €; 0.02 €: 0.31 / 1.54 / 10.25 €; 0.03 €: 0.26 / 1.48 / 10.33 €; 0.05 €: 0.22 / 1.21 /
  10.39 €; 0.08 €: 0.14 / 0.98 / 10.59 €; 0.12 €: 0.04 / 0.62 / 11.42 € (heat skipped).
  Strong noise (gain σ 0.18, PV 40 %): old 1.12 / 3.7 / 10.45 €; 0.02 €: 0.35 / 2.5 / 10.28 €;
  0.03 €: 0.29 / 2.1 / 10.31 €; 0.05 €: 0.21 / 1.6 / 10.32 €. The simulation's noise gives less
  change than the real log (median 1.8 kWh), so the real gain is probably larger.

## Exchange price forecast (owner snapshot 2026-12-03 12:00Z)
- Energy Price Forecast EU sensors carry `raw_today`, `raw_tomorrow`, `raw_forecast` (and
  `raw_forecast_reference`) as `{start, end, value}` quarter hours in UTC; the attributes are
  excluded from the HA recorder, so only live reads work. `raw_tomorrow` stays empty until the
  auction; `raw_forecast` reached 2026-12-05 12:00Z; `spike_possible` flags per slot.
- The retail sensor was the integration's estimate (`retail_source: estimate`): Tibber =
  0.999 × estimate − 0.064 over 13–23 local, residual < 0.1 ct.
- Accuracy sensor: median abs error 1.45 ct, P90 5.17 ct, 83 % within 4 ct, r 0.888 (719 samples,
  2026-11-02…12-02).
- Tibber's prices for tomorrow came at 13:56 local on 2026-12-02 (auction results ~12:57 CET);
  the old 30-min retry could add up to 30 min.
- Replay 2026-12-03 09:57: the mean fill (0.97 €) made the night look expensive, so the plan
  pre-heated in the expensive morning and evening; forecast or yesterday's profile moved ~6 kWh
  into the night.
- Streamlit `st.data_editor`: when the DataFrame passed in changes between reruns, the editor starts
  again from the new data and drops its edits. Feeding an imported table for one run only (popped
  from session state) therefore lost the CSV circuits on the next click ("Einrichtung speichern").
  Pattern: keep the base tables in session state until saved and change the editor key (version
  counter) whenever the base is replaced; keep column options static (they are part of the
  widget's identity).
- (0.32.1) The planner's per-hour maximum is net of defrosts: on the owner's profile 77 Hz gives
  6.2–6.9 kW gross but only 4.0–4.3 kW net below +5 °C (factor 0.63–0.67), so the net line lies
  close to the bins' P90 heat (4.4–4.9 kW) and is easily mistaken for it. Above `FROST_MAX_C` the
  factor is 1 and the line jumps to the gross value.

## Hot water (owner history 2026-11-14…12-03, `binary_sensor.warmwassermodus`)
- 21 charges in 19 days; median 56 min (22–100), 4.7 kWh heat (1.9–7.6), 1.4 kWh electricity,
  COP 3.2 (2.3–2.6 below 0 °C, up to ~4 at +7 °C), mean heat rate 5.5 kW.
- Most starts 09–12 local (the EOS Connect requests), four at night 02–06 (the heat pump's own
  start below its start temperature) – these happen whatever FloorTwin plans.
- The old EOS template assumed COP 3.5 and 450 l (data sheet: 400 l) and, after 18:00, a deadline
  of 1 h (`max(…, 1)`), so a late extra charge landed in the evening peak.
- The storage MILP legitimately puts the floor heat into the single cheapest hour and the DHW
  charge next to it when pre-charging the screed is worth more than the DHW price difference; tests
  check the total cost against each fixed start, not "DHW in the cheapest hour".
- (0.34.0) The extra-charge crossing uses "strictly below" the threshold in 15-min steps: a top
  sensor that reaches exactly 43.0 °C is not yet a crossing. `learn_drop` must also skip the
  interval after a sample taken while charging (`last_temps.dhw`), else the hot sensor's flat
  phase is learned as zero cooling. The MILP rationally runs the floor right before a planned DHW
  charge to avoid the start cost, so a "from standstill" test needs a candidate at hour 0 with the
  heat pump off.

## Hot water and degree minutes (owner export 2026-12-03 09:00 – 12-04 11:30 local, 22 charges)
- Every charge that ended with negative GM went straight on to heating (even at −37); every one that
  ended with GM ≥ 0 stopped (2026-12-01 and 2026-12-04: GM +100 throughout, 41 min until the start).
  On 2026-11-19 a charge ended at −44, heating went on, the GM rose to +20 and it stopped 12 min
  later – so the target must lie near gm_start, not just below 0. FloorTwin's old "off" during DHW
  (demand = plan heat of hour 0, ≈ 0 during the charge) sent screed − margin and kept GM at +100.
- The GM saturated at −349: the NIBE floor is gm_start − start difference aux heat (owner:
  −200 − 150). The GM keep integrating (setpoint − supply) during DHW, also while the compressor
  preheats.
- Compressor preheat: frequency 0 for 14–34 min after DHW on from standstill (2026-12-04: about
  30–40 min); charges from standstill took 52–100 min, from a running heat pump 22–90 min. The
  learned rate (heat ÷ whole duration) mixed the preheat into the rate; while preheating BT6 stays
  flat, so the load-based remaining time was stuck (0.85 h predicted, 1.8 h real for the charge).
- Planned start drift: candidates on whole hours relative to "now" made the chosen start move with
  the clock (07:14–09:34 always now + 3 h), then flip to "now" at 09:39 (0.966 €/kWh instead of
  0.828 two hours later); the go is irrevocable, so one cycle's flip started the charge.
- Comfort: from 07:19 the plan aimed exactly at the lower band edge (22.10); airing from 08:49
  (observer disturbance −0.1 → −0.9 kW in 2 h) plus the longer charge took the room to 22.02 °C;
  the plan flagged `band_violated` only at 10:04 with the room already at 22.11.
- Replay of the 09:04 (local) inputs on the 0.37.0 planner (constant disturbance, state charges
  without preheat data): old model put the charge at 09:59 from standstill, room min 22.13 °C over
  6 h; new model 11:59 next to a running floor run (warm variant), room min 22.17 °C.
- (0.37.1) 2026-12-04 11:27–13:18 local: room 22.0 °C (band 22.1) → plan at the maximum in the
  most expensive hours; its limit had followed C's demand (5.9 kW net > 4.8 kW profile maximum),
  the drive asked 8.6 kW gross (defrost factor 0.68), delivered 6.2–6.9 kW, correction +3.7 K,
  setpoint 38 °C clamped to 35 °C; GM −349 throughout (highest stage), COP ≈ 4; the defrost balance
  never closed (defrost every ~30 min, wanted heat unreachable).
- (0.37.1) Preheat check on 2026-12-04: DHW on 09:39:35 local, electricity 0.19 kW until ~10:05,
  then 0.9–1.9 kW; BT6 jumped 31.8 → 36.4 °C in the same interval (the tank sensor moves only when
  the compressor and the charge pump run). So the compressor start and the BT6 change coincide;
  the preheat was about 26–30 min, not 40. The learned 27 min (8 charges) is from the frequency.
- (0.37.2) A fix that only stops a wind-up from growing leaves the wound-up state in
  `floortwin_state.json` after the update: on 2026-12-04 the +4 K correction kept the setpoint at
  the 35 °C clamp for hours although the new plan was within the compressor maximum.
- MILP detail: a cheap hour attracts the floor heat too, so a DHW start in it displaces floor heat;
  tests of the start hysteresis therefore make the kept start dearer, not the other start cheaper.

## Fireplace (owner export 2026-09-01…11-30, BT53 at the fireplace, 16 fires)
- BT53 rests at 22–24 °C, peaks 60–67 °C about 0.5–1 h after lighting, stays above 55 °C for
  1.5–3.5 h (5.8 h on a double fire) and falls back over 7–11 h. Fires mostly 17–21 h local,
  some mornings 07–11 h; weekdays and weekends alike.
- Room prediction on fire windows (gfp only, room model fixed; MAE over 1–8 h): step ≥ 55 °C
  0.094 K; linear above 40/44/48 °C 0.090 / 0.087 / 0.086 K; any first-order lag of the
  temperature worse (0.5 h: +0.006 K, 3 h: +0.04 K); a 30-min profile by fire age alone 0.114 K.
  So the heat follows the temperature without delay; most of the temperature's tail below ~45 °C
  carries no room heat.
- Learned t0 48 °C, k 5.7 kW at 60 °C (44 °C: 5.1 kW, nearly as good); energy per fire 9–20 kWh,
  median 15.3 kWh above t0 in 4.2 h, peak 6–8.6 kW.
- Rest of a burning fire, leave-one-out: mean course scaled to the share now: MAE 4.6 / 3.4 / 3.0
  / 1.9 kWh at 0.5 / 1 / 2 / 3 h, bias about −1 kWh; the median course cut the long (refuelled)
  fires (bias −2 kWh). Refuelling cannot be foreseen.
- (0.36.0) The dashboard's Speicher chart reads the plan from the last log row (`row["storage"]`),
  not from the plan entity: every plan key the chart uses must be copied there explicitly; the
  0.33.0 DHW shading was tested only with a hand-made plan dict and never showed live.
- (2026-12-04, export 18:51) Defrost profile, humid + wet, −2/0 °C, weighted by cycles (bins with
  one cycle and factor < 0.35 dropped). Net heat over whole defrost cycles / net factor / net COP /
  defrosts per hour: 30 Hz 2.29 kW / 0.77 / 3.21 / 0.70; 40 Hz 2.83 / 0.70 / 3.01 / 0.80; 50 Hz
  3.42 / 0.73 / 3.08 / 0.76; 60 Hz 3.94 / 0.73 / 3.02 / 0.93; 70 Hz 4.07 / 0.64 / 2.79 / 1.17.
  Full power gives the most heat per hour, but 60 → 70 Hz adds +0.13 kW net for +0.16 kW
  electricity (marginal COP ≈ 0.8, worse than a heating rod); 40 → 60 Hz ≈ 3. The hourly COP of
  the planner does not see this: the top of the power range looks as cheap as the rest.
- At 73–76 Hz near 0 °C (2026-12-04 12–16 h) a defrost came every ~50 min, 12–22 min long, heat
  down to −6.5 kW; the return still rose 2.3 K in 3.5 h – the "up and down" is the defrost
  sawtooth, not missing heat.
- (0.38.0) Evaluated with the real bins and the compressor fit (not bin averages): at −1.2 °C, wet,
  net heat per frequency 60 Hz 3.78, 65 Hz 4.09, ~69 Hz 4.35, 70 Hz 3.52, 75 Hz 3.76, 77 Hz ≈ 3.87 kW
  (60–69 Hz factor 0.75, 70–79 Hz 0.60). At 0 °C, wet, the 40–49 Hz bin is a dip (factor 0.54).
  The step at the 70-Hz bin edge may partly be an artefact of 10-Hz bins; the hull smooths dips,
  the maximum takes the best point.
- (0.39.0) `fit.ingest` only fetches after the newest stored row; a changed entity was therefore
  never re-read for the past, and the store (window + 7 days) kept the old sensor. Home Assistant
  returns history only as far as its recorder keeps it (default `purge_keep_days` 10), so "the last
  60 days" of a new sensor exist only with a longer retention.
- (0.39.0) With quarter starts a "start now" more often has a later alternative, so the go waits one
  more cycle for confirmation; quarter starts closer than 10 min to the first start were dropped.
- (0.39.1) Export 2026-12-04: 15 of the last 23 charges started with the compressor running
  (no preheat), 8 from standstill with 14–34 min preheat. The fallback start choice had excluded
  the warm candidates entirely (cost 1e6) even while the compressor ran.

## History import (0.40.0)
- pandas 3 date ranges built from epoch seconds have second resolution: `DatetimeIndex.asi8` is
  then in seconds, not nanoseconds. Use `idx.as_unit("s").asi8` (`influx_import._epoch`).
- A step-hold of a series that ends keeps its last value for ever: a room sensor removed months ago
  would stay in the mean. `combine_rooms` ends each room at its last point plus its gap time.
- The overlay must not return a row past the request's end: the value restored after an excluded
  (summer) run lies at the run's end, which can be beyond the window.
- The InfluxDB 1.x CLI repeats the `name,tags,time,value` header for every series of a
  `GROUP BY`; HA's influx integration stores the object id as tag `entity_id` and the domain as tag
  `domain`, so a `GROUP BY entity_id` export has no domain and the series id is the object id
  (matched against the configured entity's object id for the suggestion).
- The add-on image only holds `app/floortwin/`; the translations are not there, so the import page
  carries its own German labels (`import_page.LABELS`, a test keeps them in line with the targets).
- (0.41.0, owner's Sep–Nov files) The legacy exports are wide tables (`time` ISO + named columns,
  2-min rows, empty cells = no value); `RT_*` rooms in a separate file at ~43 s, PV as an HA
  history CSV. Parsing them cell by cell took 11 s / 38 MB with a Python string per cell; pandas
  chunks take 2.6 s and 241 MB.
- `Pth_PC` is the cooling heat (positive = heat removed; 21.8 kWh on 2026-09-06 while Pth was
  −20.6 kWh); `passiv_Pth` is not cooling (≈ 1 kWh/day in November). `Pth_WW` falls to −7.6 kW
  when the heat pump defrosts during a DHW charge: a plain threshold makes 62 charges out of 19 in
  16 days; bridging dips ≤ 15 min gives 19 (known rate 21 in 19 days).
- `WWo` (DHW top) has −116 °C readings and `time_to_defrost` 65535 (no value): the type limits
  catch both.
- On this short sample the 60-day fit beat the 91-day one slightly, and the add-on's default
  parameters beat both on the held-out days (they came from the legacy fit on the same period).
- (0.41.1) Streamlit rejects uploads over `server.maxUploadSize` (default 200 MB); the owner's
  export files are larger. `UploadedFile.getvalue()` copies the whole file once more in memory;
  copying the file object in blocks avoids that. CSV exports zip to about a tenth.

- (0.41.2) Python's `sorted()` on (time, value) tuples compares the values when two times are equal;
  a None value then raises TypeError. Sort history events by time only. The overlay's hidden-day
  intervals per class touched each other (cooling day next to neutral day) and produced such equal
  times; synthetic tests had no adjacent classes, the owner's 18 months had many.
- (0.41.3) `data.grid_index(start, end)` keeps only intervals completely inside the chunk, so day
  chunks from an unaligned start lose the row at every border (the owner's store: 534 holes, all at
  10:20 UTC). A fit window needs 20 contiguous hours: 60 days gave ~300 windows instead of ~2200.
- (0.41.3) On the owner's 18 months the fit over the whole import gives almost the same u
  (0.122 kW/K) as 60 autumn days (0.117–0.124). The cold-day deficit (observer −0.3…−0.9 kW in
  December, also with the compressor off) is not a wrong heat-loss coefficient.
- (0.41.3) The observer's disturbance in the cold: about −0.35 kW with the compressor off, down to
  −0.6 kW at 4–5.5 kW (Dec 1–5); no correlation with outdoor temperature or the last 6 h of power.
- (0.41.3) The import's room temperature (median of three rooms) and the live `sensor.rt_mittelwert`
  differ by up to 0.2 K (6-h means); supply, return and outdoor match exactly.
- (0.43.0) Residuals of the 0.42.0 params over the owner's store (e = actual − forecast, 4 h):
  windows starting in a room dip ≥ 0.25 K within the last hour MAE 0.33 / bias +0.29; starts 04–10 h
  local MAE 0.14–0.19, bias +0.04…+0.09, nights −0.04, the same on weekends and in every
  outdoor-temperature band; PV > 1.5 kW MAE 0.17. 2374 of ~77 000 rows (3 %) are airing by the
  0.25 K / 60 min rule; dropping those windows alone lowers the store-wide MAE 4 h 0.129 → 0.110.
- (0.43.0) The observer disturbance (σ 0.001 kW per 10 min) moves about 0.01 kW a day and cannot
  show a daily pattern; hourly means of the room innovation as power swing by 2–7 kW (room sensor
  resolution). A 3-harmonic curve fitted to multi-step window errors is stable across time cuts.
- (0.43.0) On the owner's data the afternoon PV gain is the same as the morning one (dpv −0.006);
  the PV error was mostly airing in sunny hours.
- (0.43.0) The 4 validation days decide the gain curve; on cold December days it hurt (0.064 →
  0.076) while it helped over the whole store and in the two newest 30-day blocks.
- (0.43.2) The status text showed `c["power_kw"]`, the gross heat with the defrost allowance
  (3.43 kW), the chart the net plan heat (≈ 2.78 kW); the sent outlet (31.5 °C) = screed now +
  gross / kw, the chart's supply = net over the hour's mean screed (28.4 °C).
- (0.43.2) Hard caps hid the import: DHW `LEARN_KEEP` 40 ("40 Ladungen gelernt", preheat from 3
  cold starts), fireplace `KEEP_FIRES` 60. A valve derived as open all winter makes kv collinear
  with q0; on the 1733 store with a fake winter-long valve the fit is accepted (kv ends at 0).
- (0.44.0) Export 2026-12-06 11:50: plan 4.3 kW net = 6.3 kW gross (defrost factor 0.68 at
  −2.7 °C, 85 % humidity, the measured bins say 0.64–0.76) for PV surplus 1.44 kW (measured PV
  2.2–3.6 kW − 0.8 household: not overestimated). NIBE at GM −200…−270 ran 33–40 Hz ≈ 2.8 kW; the
  drive feedback rose to +6 K (CORR_MAX_K) + 1–2.5 K P → raw 38.4 °C, sent 34 °C (1 K steps); at
  GM −324 79 Hz / 5.8 kW. at_gm_floor acts only at −340. Measured 08:36–11:42: 7.9 kWh in 3.26 h.
- (0.44.0) Owner's profile inverted: 2.8 kW at −3 °C → 35 Hz (measured 33–40), 4.3 kW → 55 Hz,
  6.3 kW → 78 Hz; smallest stage heat ≈ 2.0–2.4 kW (20 Hz from +1 °C, 25-Hz cap extrapolated in
  frost ≈ 1.9 kW at −10 °C). One 0.1-K step of flow/return = 0.09 kW at 12.7 l/min.
- (0.44.0) The NIBE stage table (productContext): stage 3 only below gm_start − 3/4 · 150 = −312,
  so a GM target of −300 would leave the heat pump in stage 2 – the default is −325 (20 GM above
  the aux start).
- (0.44.0) DHW "Vorwärmung 2 min (aus 82 Ladungen)": 49 of 83 charges from 0 Hz had 0–3 min (all
  winter ones), 26 had 9–18 min (summer) – the direct starts must be filtered, not averaged.
- (0.45.1) Why the plan wanted 4.25 kW at night while C wanted 4.00 (±0.01 K price band): the
  comfort term only charges below target and the room may go up to max(band, baseline room), so the
  plan rode on C's own overshoot (planned room 22.34 at target 22.3) and moved heat to cheaper
  hours; also the plan shows the hour mean, C the value now. Test with band ±0.01: deviation from C
  3.4–10.3 kWh without tracking, 0.0–0.02 kWh with; PV savings 1.395 vs 1.412 €.
- (0.45.1) A penalty on grid-funded room above the band (slack on tr_free + Rt·Qg) broke the
  fireplace case (savings −0.08 €) and the smoothing test (zig-zag) – tracking the baseline heat
  only in tracked hours avoids both. In storage.plan the name `iT` is taken (iG, iT, iS, iD).
- (0.46.0) Owner's CSV 2026-12-05…07 (1-min): heat vs evaporator gap (outdoor − BT16) at settled
  frequency, 20 min after defrost/start excluded: model f + T rmse 0.44 kW, f + T + gap 0.28 kW;
  relative loss 3.0–3.4 %/K in every band 25–82 Hz; mean gap 5.6–7.8 K. At 78 Hz 6.6 → 5.6 kW,
  at 38 Hz 3.5 → 2.3, at 29 Hz 2.7 → 1.8 within one defrost cycle. Defrost intervals 47–233 min
  (median ~65) at −3…−6 °C. Learned from 10-min cycle samples the slope comes out 1.5–2 %/K
  (instant gap vs interval-mean heat) – hence the pull to the prior.
- (0.46.0) After every defrost the NIBE runs ~15 min at 80 Hz regardless of the max-frequency
  setting (cap 57), then returns to the cap. It also overshoots a cap by 1–2 Hz (cap 40 → 42).
- (0.46.0) NIBE floor in frost: cap 25 → 28–29 Hz at −3 °C, cap 26–31 → 32–33 Hz at −6 °C.
- (0.46.0) In the 23:02 export `defrost.open` was true in ~90 % of the cycles, so the 0.44.0
  learning (blocked on it) took 0 blocks; replaying the same data with 0.46.0 gives 24
  comparisons and floors −6 → 33, −3 → 29 Hz.
- (0.46.0) "band_violated" with ±0.01 K price offsets: the reserve is capped at the expensive
  offset, so the lower planning edge is the target and any 0.01 K·h below counts; the plan is
  still executed (status only).

- (0.47.0) Night 2026-12-08 (−4…−5 °C): defrosts 00:47, 01:26, 02:34, 03:20, 04:18, 05:10; cap 26 →
  31 Hz real (smallest mode, wanted 1.15 kW, measured 2.31 kW). Replay of the 2-day CSV through the
  minute loop: 834 settled minutes, 132 samples, ice slope 3.3 %/K (the 10-min samples gave 1.5–2),
  floors −6 °C 32 Hz, −3 °C 29 Hz; the "follows a lower cap" rule needs f ≤ cap + 0.5 (32 Hz at a
  31 cap is still the floor).

- (0.48.0) Export 2026-12-08 10:02 (0.47.0 since 05:30, −5…−3.5 °C): floor −5 °C = 31 Hz at 06:12
  (cap 26); trims +0.23 kW (cap 78, 07:36) and +0.36 kW (cap 79, 09:00), reset after each defrost
  (06:52, 08:16, 09:20, 10:50); 38 samples, slope 0.0316, errors mostly within ±0.15 kW, ice factor
  0.76–1.10, ice extra −9 Hz right after a defrost and +4 Hz before the next. 07:46–08:06 the cap
  was 69–79 but the NIBE stayed at 63 Hz (heat 4.3–4.9 vs 5.2–5.6 kW wanted): the cap is only a
  maximum – the NIBE's own GM logic decided; the trim correctly did not act (f not at the cap).
  Pitfall: in a test, learning-log entries with `at` 0 fall out of the new 24-h time range.

- (0.49.0) Owner's balance store 2026-12-08 (5 nights, −3.7 °C, supply 28.8 °C): bias to the mean K1
  −0.37, K2 −0.34 (both fully open), SZ −1.44 (ignored), Flur OG +0.31, Bad OG +0.18. Goal λ on the
  relative throttle: 0 → spread 0 / supply +0.94 K / total 10.1; 0.3 → 0.33 / +0.44; 1.0 → 0.51 /
  +0.16 (three circuits −0.05 after the half step); 2.0 → 0.59 / +0.08. Without the total cap the
  low-priority wish opened the Ankleide to 3 l/min – hence its cap at today's flow. A deadband
  (±0.15 K free) made SLSQP throttle more (supply +1.7 K), not less.

- (0.50.0) Learning the circuit coupling is limited by the flow meters (0.05 l/min): untouched
  circuits are summed per distributor (≥ 0.5 l/min) and only states with ≥ 2 % total change count;
  a prefilled form would teach eps = 0, hence the explicit "alle Kreise neu abgelesen" box.

- (0.51.0) The exact balance is almost scale-free: with the mean held by the supply only flow
  ratios matter. Owner's store 2026-12-08: stage 1 gave 10.1 l/min, supply +1.23 K, spread 0.026 K;
  at the same spread (0.032 K) the open solution has 16.9 l/min, supply −0.39 K (K1/K2 at 3.0, the
  max). The RMS tolerance barely moves it (0.005 → 0.05 K spread, 0.02 → 0.10 K).

- (0.52.0) Imported nights that overlap the last seven days are already evaluated by the live job
  through the overlay; the import evaluation only takes days not stored yet. A night counts only
  when its whole window lies inside the import (an import starting at 01:00 skips that night).

- (0.53.0) Owner's basement valve (grid since 2025-06, 703 open heating hours): at the same outdoor
  and supply temperature the heat pump delivers +0.23 kW and the return is 0.21 K colder while it
  is open; the room mean does not change. In the first 10-min steps after opening: supply −0.31 K,
  return −0.09 K. The room-temperature fit cannot identify kv: 0, 0.13 and 0.29 kW give 4-h errors
  of 0.0893–0.0927 K, and without a prior q0 jumps to 0.69. In the last three mild months
  (97 open h) the effect is not measurable – use the long history.

- (0.53.2) Owner's NIBE on 2026-12-08 at −1.7 °C: ice factor fell 0.98 → 0.78 within 20 minutes
  before a defrost (evaporator gap up to ~7 K vs 5.7 K usual); the cap rose +7 Hz for it. At 52 Hz
  the measured heat was 3.35 kW against 4.31 kW ice-free. Pitfall: `freqlimit.learn` and
  `freqctl` stored `last_learn` with opposite ice conventions (fixed: both raw vs profile with ice).

- (0.54.0) Owner's NIBE net COP from the defrost bins at −2…−4 °C: ~3.1 at 40–50 Hz, ~2.6 at
  60 Hz, ~2.4–2.6 at 70–80 Hz; net factor 0.71–0.76 up to 50 Hz, 0.64–0.69 at 60–70 Hz. The
  marginal heat above ~3 kW costs about twice the electricity per kWh.
- (0.54.0) Measured heating heat (grid, days without DHW/fireplace, Nov/Dec 2026): ≈ 0.107 kW/K
  − 0.27 kW, i.e. 2.4 kW at ΔT 25 K; the model's building load 0.122 kW/K × ΔT gives 3.1 kW
  (no gains). 08.12.: 2.9 kW delivered.
- (0.54.0) Expected vs actual cost: the cycle log has `energy.el_heat_kwh` per interval and the
  plan's `storage.price[0]` / `storage.cop[0]`; 07./08.12. expected 8.4 / 8.6 € vs actual
  11.9 / 11.9 € (heating). Planner COP 3.7–4.3 vs measured 2.3–2.6.

- (0.55.0) Owner's net COP curve at −1 °C, humidity 95 % (wet bins): ≈ 0.373 kWh_el/kWh up to
  2.45 kW, 0.41 to 2.9 kW, 0.54 to 4.0 kW (marginal COP ≈ 1.9 at the top); dry bins give COP ≈ 3.1
  below 55 Hz. Pitfall: the Speicher page had its own smoothing cap (`SMOOTHING_MAX`) besides the
  option schema – raise both together.

- (0.55.1) Owner's export 09.12. 12:33: learned floor {−5: 31, −2: 28, −1: 25, 0: 25}; with the
  threshold at −1 °C the 0-°C value (via FLOOR_NEAR_K 3) held the plan at 25 Hz up to +3 °C
  (minimum 1.7–2.1 kW instead of ≈ 1.3). The defrost profile has 64 cycles at 20 Hz / 0 °C, so the
  NIBE does run 20 Hz there. Pitfall: the minute loop's 5-min settled window plus a 2-min
  `CAP_SINCE_MIN` learned the pre-trim frequency as floor (08:11 32 Hz at cap 28, 09:02 36 at 32,
  10:56 33 at 29). Wet 20-Hz bin at −2 °C: 5 cycles, net COP 2.68 vs 3.3 over all classes.

- (0.55.2) Owner's export 09.12. 14:52: plan cost per DHW start (warm) now 11.561 €, +0.26 h 11.531,
  +0.51 h 11.512, +0.76 h 11.496 – a start split over two plan hours lets the floor catch up at lower
  power on the convex electricity curve. Pitfall: a receding horizon with an hourly grid moves such
  a start with the clock forever; it needs a lock. GM rise at a 0.5 K push: ≈ 0.8 GM/min
  (−289 → −276 in 17 min).
- (0.56.0) YAML 1.1 reads an unquoted `off` in `config.yaml` as `false`; for a `list(off|…)`
  option this either fails the schema or arrives as a boolean. Quote it; `config._coerce` maps a
  boolean of a string option back to `"off"`. Home Assistant rejects `device_class: energy` with
  `state_class: measurement` in statistics. Without a heat measurement the drive saw the compressor
  as "off" forever and the deficit push reached `clamp_max_abs`.
- (0.57.0) Shadow's comparison used `sensor.ml_vorlauftemperatur` without a freshness check; after the legacy add-on stops, that sensor keeps its last value forever, so predictions were tracked against a frozen outlet.
- (0.58.0) Offline analyses on the owner's grid (266 heating days) and logs 01.–09.12.:
  - Room-node residual by hour: weekend daytime +0.13 ± 0.05 kW (people), evening no effect – people
    do not explain a heat deficit. Sunny mornings 8–10 h up to +1.6 kW more heat than modelled,
    afternoons less: the sun reaches the rooms earlier than the PV peak; shifting the PV gain 30 min
    earlier lowers the daily-profile RMS 0.50 → 0.43 kW (small for the 4-h MAE; the fit's own gain
    profile was rejected as no gain). 16–17 h −0.5…−1.0 kW on all sky types, cause open.
  - The current observer's disturbance is flat (≈ −0.03 kW); the −0.9 kW of early December is gone.
  - Before 06.12. (wide offsets) 3.3 real compressor stops a day and 24 % off; after (±0.01 K) 1.0
    and 9 %. Defrost flags cover ~20 % of the cycles (10-min sampling overcounts short defrosts).
  - Plan execution: delivered minus C follows plan minus C with slope 0.58 (before 06.12.) / 0.78.
  - Fit: cr, u, gpv identified to 3–5 %, cs/r 9 % (correlated −0.83), q0, kv, dpv not identified.
    Joint refit, two-stage (building on measured heat, then eta), Huber loss and a long window all
    give validation MAE 4 h 0.080–0.082 K – the method is not the limit. Driving the room with the
    measured heat is worse (0.094) than with the outlet model. Offline (measured inputs) MAE 4 h
    0.081 / 8 h 0.090; live (forecasts, constant outlet) 0.097 / 0.186 with bias −0.085 K at 8 h –
    the live inputs dominate the long-horizon error.
- (0.59.0) Sun protection `binary_sensor.sonnenschutz_aktiv` is configured and on until 17–18 h
  local (share 0.40 at 14–15 h, 0.16 at 17 h). The model uses it only as `pv·(1 − bl·sun)`, so it
  has no effect once PV is gone. Hourly room residual 15–17 h: with the protection still on +0.1…+0.5
  kW, with it off −0.5…−0.8 kW; on days with protection at 12–15 h the dip after it opens is −1.26 /
  −1.27 kW at 16 / 17 h, on days without −0.52 / −0.36. Owner's idea fits: the sun's heat stored in
  air and furniture leaves after sunset faster than a two-node model lets it (and/or open blinds
  lose more through the glass). Outdoor sensor is east/north (owner), so it is not sun-warmed then.
- (0.59.0) Live prediction errors 01.–09.12. by trajectory (1300 cycles): constant outlet 1/2/4/8 h
  0.047/0.075/0.114/0.210 K; the plan's room course 0.054/0.080/0.114/0.130; C's 0.054/0.080/
  0.111/0.112; hybrid (1 h outlet, then 0.5-blend) –/0.075/0.108/0.119, bias −0.003.
- (0.59.0) Standard errors on the owner's 60-day window: q0 0.046, kv 0.052, dpv 0.048 kW around
  values −0.002 / 0.011 / −0.049; the joint fit moves q0 to +0.03 with no validation gain.
- (0.60.0) Sun-dip variants on the owner's grid (train 60 d, validation (a) last 4 d, (b) 28 held-out
  sunny days, 237 sunny afternoons): 4-h MAE today 0.080 / 0.082 / 0.089 K; solar into the screed
  fs → 0; fast air node 0.090 / 0.087 / 0.093 (ca at its bound); insulating blinds 0.077 / 0.082 /
  0.110 (ub at its bound 0.5). The −1.26 kW in the hourly energy balance (measured heat) is only
  −0.01 K in the 1-h prediction at 15–17 h – with ~28 kWh/K of mass it barely matters.
- (0.60.0) The airing filter flags 17–20 % of the time at 8–10 h and 14–18 % at 17–19 h with
  0.07 K / 20 min; at one hour the same 0.07 K would drop 77 % of the windows. Validation over all
  windows (airing included) 4 h 0.110 K vs 0.080 K on the filtered ones.
- (0.60.0) HA rejects `device_class: energy` with `state_class: measurement`; removing the state
  class (0.56.0) makes HA offer to delete the old long-term statistics – expected.
- (0.61.1) Daily jobs must compare `last_run` with today's due time, not with today's date: any
  earlier run (forced, import rest, restart) otherwise eats the real run (balancing night 10.12.).
- (0.61.2) After a hot water charge the NIBE restarts the heating compressor at 20 Hz and ramps
  slowly (20 → 35 → 43 Hz in 30 min with cap 65 → 49). With the aux start difference at 100 the
  GM stood at −299 after both defrosts on 10.12. (aux start −300); at 150 there was 50 GM room.
- (0.62.0) Defrost-profile COP on the owner's export of 10.12. (2.5 kW net): 3.16 / 3.64 / 4.16 at
  −1 / 0 / 2 °C with flat stretches inside each 2-K bin; after blending 3.14 / 3.41 / 3.95 with no
  step. At 7 °C the COP line says 5.6 and the profile 4.2. Plan inputs store the el_curve: a replay
  must recompute `heat_limits["el_curve"]` with the new code to see a read-out change.
- (0.63.0) Streamlit runs behind a path prefix with `--server.baseUrlPath=legacy`. A FastAPI proxy
  must then forward the full path (`/legacy/...`) and the websocket `/legacy/_stcore/stream`
  including its subprotocol. Hop-by-hop headers and content-length/encoding are not forwarded.
  On the export of 10.12. the page rendered through the proxy.
- (0.63.0) The pause hours in "Warum?" are computed on the server, so they follow the container's
  time zone (Home Assistant passes TZ to add-ons). Without TZ they would be UTC.
- (0.63.0) Rounding the plan heat to 2 digits before the front end rounds to 1 gives 3.948 → 3.95 →
  "4,0" while the Python text says "3,9"; kW values go out with 3 digits.
- (0.63.1) The price classes of the web strip are relative to the plan's median price: cheap below
  median − 0.5 ct, expensive above median + 1.0 ct, else middle. On a flat price day most hours are
  middle. The planned hot-water charge comes from the plan outputs `dhw_occ` / `dhw_start_h` /
  `dhw_heat_kw`; without a storage plan from `dhw.planned_start` + `duration_h`.
- (0.64.0) `hp_profile.json` and `defrost_profile.json` live in `DATA_DIR/two_node_data/`
  (`fit.data_dir()`), the cycle log and `floortwin_state.json` directly in `DATA_DIR`. The export
  zip lists them all flat, so a local run must put the profiles back into `two_node_data/`.
- (0.64.0) The frequency histogram is dominated by the 20-Hz floor above about 3 °C (100 % of the
  minutes there); the heat map is scaled per temperature row to its most frequent frequency, so
  the stages of the cold rows stay visible.
- (0.65.0) `why._plan_sentence` listed only pauses starting after hour 0, so a pause that had
  already begun read "pausiert gerade" with no end. `freqlimit.freq_now_hz` is 0 (not missing)
  while the compressor stands, so "is there a frequency" is no test for running.
- (0.66.0) Since 0.59.0 `kv` can be kept by the significance rule (`weak_kept`) with plenty of open valve hours (owner's grid: 148 h, 11 %); `report.valve_note` read every kept kv as "too few hours". `wireActions` must select only buttons with `data-action`, or a plain `.btn.act` button posts to `/api/action/undefined`.
- (0.67.0) On phones the soft keyboard fires `resize`; the dashboard re-rendered on resize, which would wipe a form being typed in. `balance.summarize` needs `circuits` in every valid night, so web tests with partial synthetic nights must stub `refresh_recommendation`.
- (0.68.0) The plan row in the log can carry fewer hours than a fresh simulation of `plan_inputs.json` (24 against 48 on the export of 10.12.), so the overlay must use each series' own time axis. `heat_limits_source` can be `profile+defrost+freqlimit`, so test it with a prefix, not equality. Date windows counted from now break tests on a fixed synthetic log and local runs on an export; the storage ranges count back from the newest log row.
- (0.69.0) The analysis export holds no `fireplace.json`, valve or daily-profile file when those features are not set up, so a local run shows only the configured-but-unlearned state; tests stub `fireplace.load`, `valves.load_profile` and `gains.load_profile`.
- (0.70.0) Tests that monkeypatch `server.is_ingress` change it for every app instance, since the guard looks the function up at call time; a direct-port check after the patch must patch it back to False. The balancing export holds `README.txt`, not `README.md`.
- (0.71.0) Before deleting the old dashboard, grep each of its text helpers in `web/`: the frequency-limit paragraphs (`freqlimit_block`) were never ported and would have been lost. Without Streamlit AppTest the full suite runs in about 110 s instead of 155 s.
- (0.72.0) Scanning `heat_at` per whole Hz rebuilds the curve per call; building `curve(t)` once per hour and interpolating a Hz grid keeps 24 plan hours at about 0.2 s on the export of 10.12. On that export about 4 kW at 5.6 °C needs 40 Hz and most 2.5–3 kW hours sit at the 25 Hz floor.
- (0.73.0) The web dashboard reads the defrost and compressor profiles from `two_node_data/` inside the data folder, not from the data folder itself; a local run needs `thermal_power_entity` and `outdoor_temp_entity` set or `dfprofile.configured()` is false. On the export of 10.12. the defrost store is still version 1, so the heating-phase COP shows only after the relearn.
- (0.74.0) A reset relearn of a profile must start at the history import (`influx_import.load_manifest()["from"]`), not at the fit window, or the history the overlay serves is lost: the 0.73.0 relearn cut the owner's defrost store from 1261 cycles since March to 266 since October. In a hot-water hour the plan's heat is a mean: the export of 12.12. had 1.956 kW at occupancy 0.571, i.e. 4.56 kW in 26 min, which needs about 79 Hz instead of 27 Hz.
- (0.75.0) The plan's `cop` list is the COP at the reference supply; the plan's electricity uses the segmented curve with the supply correction and `_electricity` stops at the hour's maximum heat. Pricing the heating curve with the plain `cop` made it 7.71 € against a plan of 9.91 € on the export of 12.12.; on the plan's own curve (heat beyond the maximum at the last slope) it is 11.66 € against 9.91 € over 48 h.
- (0.75.2) Stitching `baseline_heat_kw[0]` of successive plans is no counterfactual: every plan starts C from the real, storage-charged house. Export 12.12.: stitched C 56.9 / 27.8 / 39.0 kWh against measured 50.2 / 31.5 / 35.5 kWh (10.–12.12.); the replay from midnight with real gains plus the end-state correction gave 50.6 / 31.0 kWh (10./11.12.) – the storage shifts heat, it does not add any. The raw replay is 6–8 kWh higher; the end-state correction (C ends warmer) is essential.
- (0.75.2) Standby (heat pump off) is about 0.05 kWh/h on the owner's NIBE; counted as heating it cost 0.1–0.35 €/day of false "loss" against C.
- (0.75.2) Humid frost (outdoor about 1 °C, humidity 90–95 %, about 60 min of defrost per hour) gave a measured heating COP of 3.07 on 12.12. while the learned COP line says 4.5 at 1 °C.
- (0.75.2) Wind: in the owner's `sensordaten_2026-09-01_ab.csv` (column `Wind`, m/s, 0–8.3) over 51 heating days (Oct 10–Nov 29) the daily heat residual after U·dT and sun correlates 0.32 with wind; a wind term is +0.079 kW per m/s; the leave-one-out day error falls 0.280 → 0.270 kW. Wind does not correlate with outdoor temperature there (r = 0.0).
- (0.76.0) Fit check with wind on the owner's grid (Oct 12–Nov 30, wind interpolated from the sensor CSV, 1339 train / 407 validation windows, mean wind 2.06 m/s): refit without wind val MAE 4 h 0.1013 / 8 h 0.1453 K, with uw 0.0990 / 0.1387 K; uw = 0.0026 kW/(K·m/s) (std err 0.00036). At 4 m/s and 20 K that is about 0.2 kW.
- (0.76.1) Owner's fit window Nov 13–Dec 13: uw went to its bound 0 although the wind sensor covered 97 % (mean 2.9 m/s). Refit on the exported grid: uw alone 0.000; uw with u, q0 0.0035 but q0 jumps to +0.29 and the validation MAE 4 h gets worse (0.0793 against 0.0785). The windy days (16.–20.11., 9.–11.12.) were the mild ones, so wind × ΔT is nearly collinear with the heating-curve terms in that window.
- (0.76.2) ML on the residual (export 13.12., grid Nov 13–Dec 13, last 7 days held out; features hour, weather, PV, wind, heating, room trend, errors of the forecasts 1 h / 2 h earlier): physics 4 h 0.081 / 8 h 0.100 K, + ridge 0.087 / 0.113, + gradient boosting 0.091 / 0.135; blocked CV over 4 weeks not stably better. Live split (log 9.–13.12., plan path, replay with one input swapped at a time) at 4 h: outdoor forecast 0.005 K, PV forecast 0.010, planned vs delivered heat 0.017, fireplace 0.026, rest 0.092. By window type (log 8.–13.12.): clean 0.065 K, airing 0.10 (bias −0.04), fire lit later 0.175 (bias +0.10).
- (0.76.2) Owner's airing threshold 0.07 K in 20 min: 10 dips 6.–13.12., 7 ran the 3-h cap (never back within 0.05 K); observer room up to +0.26 K over the measured one; 10.12. room 22.04 at target 22.3. Observer replay over the log: 3 h cap max gap +0.25 K, 7.1 % of the time > 0.1 K; 1 h cap +0.15 K, 1.4 %. After the 5 fires the room never went below target − 0.03 K.
- (2026-12-13) Heizkreise night evaluation: a room-night counts with the mean of the last hour of the window; the slope of the last 2 h (relative to the room mean) only sets the weight (1 / 0.5 / 0.25); start and night mean are not used. Owner's drifts: SZ +0.125 K/h relative since 11.12. (four sleepers, role ignorieren), Küche and WZ −0.03…−0.06 K/h. A steady-state extrapolation (relative time constant from a regression of the end slope on the end temperature across nights) is not identifiable from the stored records (τ infinite for most rooms). Control 06.–13.12.: delivered − C against plan − C slope 0.94, delivered 2.14 kW vs planned 2.21 kW per hour; room − target mean +0.09 K, 1.7 % of the time below −0.2 K, 10 % above +0.3 K (fires, sun).
- (0.77.0) COP over a defrost cycle (owner, 21 Hz, 5.2 °C, export 13.12.): 359 min = 323 heating (2.23 kW heat / 0.45 kW el, COP 4.95) + 20 recovery (0.91 / 0.19 kWh) + 16 defrost (−0.48 / 0.26 kWh) → 12.45 kWh / 2.87 kWh = 4.34, the same as the measured hourly COP line. One defrost costs about 0.36 kWh el (0.26 + 0.48 ÷ 4.95), spread over 6 h +0.06 kW against 0.45 kW heating electricity: a fixed defrost cost weighs heavily at a low load.
- (0.77.0) Owner's DHW charges (46, Nov 14–Dec 13): the ±4 K median COP gave −5 °C 2.98, −2 °C 2.90, 2 °C 2.90, 5 °C 3.39 (colder looked cheaper); the Theil–Sen line gives 3.10 + 0.064 × outdoor. Charges with a defrost had net heat down to −0.59 kWh (a few minutes long) and polluted the medians.
- (0.77.1) The owner's log grows about 1.5 MB per day (cycle rows with plan series); the 20 MB rotation came on 14.12. 02:31 UTC, after about two weeks. Views that read only the current file then show just the hours since the rotation.
- (0.77.1) 0.77.0 rebuild on the owner's data (25.11.–12.12., old vs new): hot water heat 97 → 111 kWh, AZ 2.94 → 3.19; heating 885 → 869 kWh, AZ 2.97 → 2.92. 21 of 48 charges had a defrost, together −20.6 kWh from the screed (about 0.7 kW per charging hour); DHW COP line 3.23 + 0.062 × outdoor. Statistics without the removed import start 14.11. (HA recorder 30 days).
- (0.77.2) Storage horizon replay (`planeval.replay`, owner's log 1.–13.12., 292 h, perfect foresight): 24 h 66.47 € vs controller C 75.75 € (saving 9.28 €), 48 h 66.39 € (9.36 €); same 9 starts. Local solve 0.22 s per plan at 24 h, 1.1 s at 48 h. Owner's HA at 24 h: median 0.48 s, p90 4.4 s, max 9.9 s (MILP limit 8 s).
- (0.78.0) i18n pitfalls: a local variable named `t` (or a JS helper `tr`) shadows the translation function – `balance.night_record`, `settings.import_view`, `editTable` and `renderCircuits` had one; strings evaluated at module load (`PAGES`, `STAT_PERIODS`) need the language before `app.js` runs, so `./api/i18n.js` and `static/i18n.js` load first. Mechanical wrapping of `app.js` (acorn, 900+ edits) missed short words without umlauts (`aus`, `ja`, `frei`) and wrapped attribute templates and URLs; a DOM scan for umlauts in English over all pages found the rest. The dictionary has about 1,490 entries.

## s0 jump after the store rebuild (owner exports 2026-12-14 06:00 and 22:56)
- The 07:02 run rebuilt the store from HA (import removed) and moved s0 −0.363 → −0.012 K while the
  validation disturbance went −0.067 → −0.345 kW (still inside ±0.5, so it was accepted then).
- Cause: the PV column from HA is about 40 % lower for 15.10.–06.12. (weekly ratio 0.60–0.66) than
  the imported PV; gpv was fitted on the higher PV. Swapping the old PV back alone gives s0 −0.60.
- s0 per 3-day window (06.11.–12.12., AT −3.7…+7.0 °C) scatters ±0.33 K. Line over AT:
  +0.028 K/K, r 0.32. Over the floor heat P: −0.43 K/kW, r −0.59, but a P slope replayed in the
  observer moves the validation disturbance only −0.279 → −0.248 kW and widens the window scatter
  0.37 → 0.47. One s0 is the better choice for now.
- One `estimate_s0` per 3-day window costs about 8 observer replays of 4 days.

## Observer reset after a new set (owner export 2026-12-15 06:44)
- Manual fit 00:39 local accepted a set (s0 −0.012 → −0.152, validation disturbance −0.445 →
  −0.408 kW). The cycle reset the disturbance from −0.15 (slow −0.22) to 0 kW.
- The plan then let the heat pump pause 01:40–05:54 (room 22.59 °C, 0.3 K above target); the
  disturbance ran back to −0.9 kW, screed 25.05 → 23.67 °C, room 22.60 → 22.24 °C.
- Replaying the observer over the last 72 h: new set −0.30 kW on the last 24 h, old set −0.35 kW.
- The run was still "fresh" (tolerance 2 %) because the rebuild run ended `s0_updated`; the 4-h
  MAE got 1.5 % worse (0.0549 → 0.0557) and was accepted.

## Review replays (owner export 2026-12-15 06:44, 0.79.0)
- Validation with the clean split: the paired 4-h gain of the 00:39 set is 0.0007 K with a block
  standard error of 0.0015 K over 7 blocks of 8 h, so the set would now have been kept
  (`not_significant`).
- Cluster-robust standard errors are about 6× the naive Gauss-Newton ones (cr 3.41 vs 0.57, u
  0.016 vs 0.0026, q0 0.23 vs 0.035): overlapping 8-h windows every 30 min share their errors.
- Warm-up from the last heating row instead of a standing return: 404 of 1076 windows start on a
  standing loop, yet the 4-h MAE moves only 0.0917 → 0.0918 K (12-h warm-up forgets the start).
  Kept for physical correctness, not for accuracy.

## Physics checks for 0.80.0 (owner exports 2026-12-01 … 12-15)
- PV forecast timing: 2,122 logged forecasts (+1…+6 h) against measured PV. MAE by lag: 0 min
  544 W, +30 min 510 W, +45 min 507 W, +60 min 521 W, −30 min 594 W. Measured PV centroid 11:19
  UTC (about solar noon), so the forecast sensor is early, not the PV sensor late.
- COP against supply temperature (cop_map, outdoor-bin fixed effects): +0.0015 per K, bins from
  −0.02 to +0.09; no measurable gain from a lower supply. The plan's learned `cop_per_k` is
  about 0.0055 per K; the baseline heat 0.8–1.3 kW lies below the minimum modulation
  (2.0–2.4 kW at 20 Hz), where the heat pump cycles.
- Spread: median VLT − RLT 2.6 K while running; only 3.6 % of running rows below 1 K.
- Airing: 16 airing starts in 14 days of logs, 3 within 2 h after a fire; the room falls a median
  0.05 K (max 0.18 K) in the 2 h after a fire goes out.


## 0.82.0 storage goals (2026-12-15)
- COP by heating power on the owner's log 01.–15.12. (heating rows without hot water): below 0 °C
  3.96 (< 2.5 kW), 4.13 (2.5–3.5 kW), 3.82 (≥ 4.5 kW); at 3 °C and more 4.99 / 5.01 / 4.90. Full power
  is about 8 % worse than medium power in frost. No COP loss is visible in the first 30 min after a
  start; the NIBE runs about 40 Hz for the first 10 min.
- Replay 01.–15.12. (336 h, re-planned hourly, perfect foresight, measured curve): 0.81.0 weights
  7.46 €/day, 8 starts, mean run 38 h, first hour up to 4.14 kW, largest rise 1.74 kW/h; goals 0 %
  7.27 €/day, 13 starts, 23 h; goals 3 % 7.39 €/day, 6 starts, 52 h, first hour ≤ 1.93 kW, rise
  ≤ 0.8; goals 3 % without ramp 7.38 €/day, 7 starts, rise up to 3.54; goals 8 % 7.45 €/day, 5
  starts, 64 h. Solve time per plan 0.25 s → about 1 s.
- Pitfall: the start variable St is continuous (0..1) and costs nothing in the goals' first stage,
  so the solver set spurious starts to lift the ramp limit (a 1.8 kW rise). Fixed by St ≤ On_h and
  St ≤ 1 − On_h−1.
- Pitfall: the replay (`planeval.replay`) priced every kWh at a flat COP of 4.6 without the net
  limits, so full-power plans looked cheaper than they are.
- Measured above the limit (owner's log 01.–15.12., limited cycles): 589 at or below, 80 2–5 Hz above,
  73 more than 5 Hz above; 96 episodes, median 10 min, max 80 min; 47 after a lowered limit, 42
  after a start, defrost or hot water. Starts: the NIBE runs about 40 Hz for the first minutes even
  with a 25 Hz limit.
- Auto-tune on the owner's 14 days (01.–15.12., −6 … 6 °C): 0 % 7.47 €/day 0.71 starts/day 30 h;
  2 % 7.49 0.71 31 h; 5 % 7.51 0.50 45 h; 10 % 7.55 0.50 45 h; controller C 8.44 0.50 43 h. 5 % is as
  calm as C and 0.93 €/day cheaper. Pitfall: comparing steps only with their neighbour stopped at 2 %.
  About 5.5 min per step for 14 days on 4 busy cores, C 45 s.
- On the owner's first 3-day tune every step kept 1 start a day (C 0.67): the daily evening pause
  saved about 0.35 €/day, more than 10 % allows.
- With flat prices the soft start makes the plan cost a few tenths of a cent more than controller C
  when the heat pump is off at the start: an honest cost, tests use ramp 0 there.
- Owner's night 15./16.12. (0.82.2): room 22.7 → 22.0 °C with band edge 22.1 (reserve 0). The plan
  rode the edge on purpose (minimum 22.09–22.12), predictions within 0.05 K; heat moved to 09–10 h
  (33 instead of 38 ct) next to the mandatory hot water. After 3 h off the GM stood at +54; the push
  to 29.5 °C (45-min delay) took them down about 6 per minute; at 08:02 the plan withdrew the start
  at GM −105, the setpoint fell to 24 °C and the GM stalled at −155. A comfort start would have
  fired at about 06:52 (room 22.12, 22.09 an hour later without heat).
- Pitfall: Starlette's JSONResponse refuses NaN and infinity (allow_nan off), so one NaN in a view
  gives a 500 for the whole endpoint; `/api/settings` now checks each section with
  `json.dumps(..., allow_nan=False)`.

## Room deviations (owner, Sep–Nov 2026, analysis for 0.84.0)
- Fire with the heat pump off (11 evenings), change from fire start to end + 3 h: WZ +0.46 K,
  Küche +0.23 K, Flur EG/OG about +0.2 K, controlled mean +0.10 K, K2 and the baths about 0; on
  cold evenings (01.11., 14.11.) the baths down to −0.5 K.
- PV (55 days without fire), room − mean from 09:40 to 16:40: Bad EG −0.27 K on sunny days against
  −0.09 K on dull days; K1 and AZ rise. Heat 9–17 h: 0.96 kW sunny against 1.68 kW dull.
- `rooms.fit_all` on Oct–Nov (fire = BT53 > 40 °C, PV hourly, validation 24.–30.11.): all 11 rooms
  accepted. Fire K/h: WZ +0.12, Küche +0.07, Flur EG +0.03, Bad EG −0.03, Bad OG −0.02, K2 −0.03,
  SZ −0.05. PV K/h per kW: Bad EG −0.015, Bad OG −0.009, SZ −0.021, Küche/K2 about +0.006.
  τ 8–16 h (AZ 37 h, SZ 23 h). 3-h error model/constant: Bad EG 0.084/0.115, Bad OG 0.122/0.151,
  WZ 0.181/0.206, SZ 0.42/0.50 (occupants; better than constant but large).
- Pitfall (bug in 0.84.0/0.85.0, fixed 0.85.1): the fit store has **P in kW** (`data.py` divides
  by 1000) and **PV in W**. 0.84.0 divided P by 1000 again: heat coefficient 1000× too large; live
  heat in kW sent the forecasts to −18 / +14 K in 3 h after the owner's first fit (17.12.). The
  offline check used the CSV's `Pth_H` in W and the validation used the same wrong scale, so
  neither showed it. Guard now: inputs clipped to the learned range, path to ±3 K.
- With store units (export grid + RT CSV, Oct–Nov): all 11 rooms accepted; 3 h with fire and no
  heat: WZ +0.86 K, Küche +0.52 K, Flur EG +0.32 K, K2 −0.25 K, Bad OG −0.17 K; with 3 kW heat
  every room within ±0.2 K.
- Room live state (0.85.2): with gain 0.3 and the innovation clipped to ±0.2 K a wrong state
  recovers by at most 0.06 K per cycle; after the faulty 0.85.0 fit WZ stood at −2.84 K against
  −0.2 measured for about 10 h. Snap after 6 cycles > 0.5 K brings it back in about 40 min
  (replay of export 18.12.).
- Room models, export 18.12.: hourly fit instead of 10 min gave no gain; live-adapted k (median
  one-step residual over 6/24/72 h) gave mean 3-h MAE 0.192/0.167/0.164 against 0.166 static and
  0.138 constant (the mean is pulled up by Ankleide 0.71, which is not accepted).
- The baths' negative fire and PV coefficients (−0.04/−0.05 K/h, −0.05 K/h per kW) are relative:
  the reference room warms while the bath stays; this is what the target shift needs.
- Room grid 19.10.–18.12.: all rooms with full coverage and resolution ≤ 0.002 K. Ankleide/WF
  sits about −3.7 K below the reference; the 0.85.1 absolute ±3 K path clip gave it a 3-h error of
  0.726 K (rejected), without it 0.183 vs 0.204 constant.
- Flur EG and AZ hardly move against the reference (3-h change 0.050 / 0.154 K); AZ τ at the
  48-h limit; Flur EG drifted from +0.31 to +0.01 K, so a 60-day model pulls to the old level.
  For such rooms "constant" is the right model, not a fit error.
- PV split at local noon (3-h MAE, hold-out 7 days): K2 0.079→0.074, K3 0.078→0.074, morning
  coefficients +0.070 / +0.037 K/h per kW; all other rooms within ±0.001. December PV ≤ 3.1 kW,
  so the split will show more in spring. Centring the inputs or leaving out AT−RT changed nothing.
- Recency weight half-life 14 d: Flur EG 0.062→0.057, WZ 0.179→0.176, K1 0.062→0.060, Bad OG
  0.096→0.097 (only loss). A 7-day half-life is a bit stronger still, a 21-day window weaker.
- Circuit history (owner CSV HV 01.09.–08.12., 1-min): columns Eltern = SZ circuit, Flur = Flur OG,
  Essen = WZ; Flur_UG, Hobbyraum, Kellerraum and VL_UG are basement circuits outside the setup.
  Σ flow_lpm·c_p·(VL − RL) over the 18 circuits = 96 % of the heat meter (corr 0.81), so the set
  flows are consistent. Heat share per room while heating: Bad OG 17 %, Ankleide/WF 13 %, WZ 13 %,
  K1 11 %, K2/K3 9 %, Küche 8 %, AZ 6 %, Flur OG 5 %, SZ 5.5 %, Bad EG 4 %.
- Physical two-node per room (fit 01.10.–30.11., validation 01.–08.12.): R floor→room 9–30 K/kW,
  Cs 0.3–0.9 kWh/K (the house scaled by area); coupling to the reference Hc 0.05–2 kW/K (≈ 5–150
  W/m²K) against the own outside loss U 0.0001–0.08 kW/K – the rooms follow the house, U per room
  is not identifiable. 3-h error worse than the relative model in 8 of 11 rooms (K3 0.116 vs 0.071,
  Flur OG 0.118 vs 0.056); better in Bad OG (0.068 vs 0.079) and SZ (24 h 0.28 vs 0.71). With the
  total heat × flow share instead of the circuit heat the heat gains came out negative (WZ, Küche).
- The relative model with the room's own measured heat (even the true future heat) predicts no
  better than with the total heat (±0.002 K); the coefficient becomes positive (SZ +0.077, Flur OG
  +0.059 K/h per kW) but the balanced distribution hardly moves the deviation.
- Flow change rev 1 → rev 3 (08./09.12., +0 to +33 % per room): the balancing model predicts
  relative room changes of ±0.04 K (g = 3 W/m²K, smaller with larger g); observed (corrected by
  the room models) scatter 0.18 K, correlation about 0 – too even a change to learn g.
- Balancing input scatter (day-to-day, std of the daily difference / √2), 25 days before the
  change: nights only 0.200 K, whole day 0.161 K, whole day corrected for fire and sun 0.138 K
  (WZ 0.327 → 0.160, Bad OG 0.745 → 0.227, Küche 0.204 → 0.145); worse in SZ and slightly AZ.
  Over 34 days with the chosen source per room: 0.22 → 0.17 K; AZ and SZ quieter at night.
- With a coupling g well above the balancing's 3 W/m²K, a flow change acts more on the house and
  less on the room: the balancing then overestimates its own-room effect and takes too small steps
  (safe, slow).
- A page part fed by a nightly job must show a placeholder with the reason until the job has run
  once after the update (0.87.0 hid the balancing card, the owner saw nothing new).
- (0.87.5) Room live filter on the owner's room grid 20.10.–19.12. (10 min, 8639 rows), weighted
  MAE against a 6-h centred median: current filter 0.039 K with 47 snaps (SZ 21, Bad OG 10, WZ 6,
  Bad EG 5); rolling P50 3 h 0.072, 6 h 0.124; 1-h median before the filter 0.053; ±2σ(1 h) drop
  0.044; event gate 0.048; snap only after a steady hour (std < 0.05 K) 0.039 with 8 snaps. Bad OG
  had 24 rises ≥ 0.4 K in 30 min (median +0.7 K, peak after 40–60 min), often followed by airing
  down to −4 K. Quantile filters lag too much for a 10-min control; the clip (0.06 K per cycle)
  already damps a shower, the snap was the weak spot.
- (0.88.0) A state written with `POST /api/states` lives only in the state machine: no registry
  entry, so the `unique_id` attribute has no effect. An MQTT entity created while such a state
  holds the same id would get `…_2`; deleting the REST state first (`DELETE /api/states/<id>`)
  keeps the id. HA 2025.10 replaced the discovery key `object_id` by `default_entity_id`. The MQTT
  sensor payload `None` means unknown; `unknown` as text breaks numeric sensors.
- (0.88.1) The CI installs `pytest pyyaml httpx` next to `requirements.txt`, so a library used by
  the add-on but missing from the requirements passes every test and fails only in the image
  (pyyaml, 0.81.0–0.88.0: expert settings broken). `tests/test_requirements.py` now checks all
  third-party imports statically.
- (2026-12-20, power-cut test 19.12.) HA answered 502 at 23:30 and 00:42 (local); at 00:10 every
  room sensor and the reference fell 0.2 K at once, which the airing rule caught (room filter
  unaffected because room minus reference cancels); at 00:20 room, supply, return, power and the
  operating mode were unavailable for one cycle. Nothing was sent. The plan's first run stayed at
  01:00; only its heat in that hour rose (1.1 → 1.8 kW) because the true room after the outage was
  0.05 K lower and the screed estimate cooled without flow.
- REST states (`POST /api/states`) vanish on an HA restart; without a re-publish the outlet
  setpoint was missing until the next cycle (10–20 min). An outage shorter than a cycle is only
  seen in the HA history, so health also counts outages from the history.
- (2026-12-20, statistics) On 2.12.2026 the cycle rows had no `energy` field until 21:00 UTC (it came
  with an update), so a replay using the logged heat saw 8 of 46 kWh and booked −44 kWh as stored.
  Hourly measured heat is the safer source. With it, December gives 3.07 € against C over 18 days
  and 49.88 € against the strict curve (curve heat 1240 against 837 kWh measured); the old numbers
  were 0.70 € and 0.15 €.
- The gain-aware curve replay (0.79.0) needed only 1–3 % more heat than the real house, so the
  curve comparison measured price timing only; the strict curve is 25–140 % above the measured
  heat (December +48 %, October ×2.4 from the sun).
- The plan forecast of savings against C (0.3–2 € a day) is far above the realised 0.17 € a day.
- (2026-12-20, storage saving against C) December 2.–19.12.2026: saving 3.27 € = timing 6.95 € −
  charging loss 3.67 €. A greedy loss-free bound gives 29.37 €, the plans expected 16.99 €. Big
  spreads only on 3.12. (49 ct) and 4.12. (39 ct); after 8.12. the spread within a day was 3–8 ct.
  In frost the plan's most heat was about 4.2 kW against 2.5–3.5 kW for C, so only 1–1.5 kW was left
  to charge. On 4.12. the 04:04 plan expected −0.6…+1.0 °C at midday, real −2.5…−0.1 °C: the room
  stayed below target for 12 h, with 36.5 kWh at 0.83–1.03 €/kWh.
- Replaying C with the forecast error instead of the real future changed the December saving only
  from 3.07 € to 3.27 € (mean error over the feed-forward window: −0.3…+0.65 K per day).
- A reserve that shrinks towards the end of a dear stretch never binds: the coasting room falls
  along the same taper. It must grow with the hours passed in the stretch.
- (2026-12-20, bands) Model replay 2.–19.12.2026 against C (134.25 €, perfect forecast): no band
  11.53 € (timing in the screed and PV alone), pre-heat only 0.2 K 12.55 €, 0.4 K 13.95 €, 0.2/0.1
  14.15 €, 0.3/0.1 14.62 €, lower only 0.2 K 15.93 €, 0.4/0.2 16.89 €, both 0.2/0.2 17.24 €, lower only
  0.4 K 19.92 € (room mean −0.11 K, 223 h below target − 0.1 K). With lowering the plan spends the
  pre-heated heat and coasts to the lower edge (95 h below target − 0.1 K even with a perfect
  forecast); without lowering the pre-heat is a real reserve (5 h).
- The same replay says 17.24 € for today's bands while the statistics measured 3.27 € over the same
  days: forecast and execution lose most of the model's saving.

## Two processes, no shared module state (0.92.1)
- `run.sh` starts the dashboard and the control loop as separate processes. Module state of the
  control loop (such as `mqtt._LINK`) is never visible in the dashboard: share it through a file
  in the data folder.
- CSS: `table.t td{white-space:nowrap}` outranks `td.wrap{...}`. `.wrap` is also the page wrapper
  class (max-width, margin, padding), so a wrapping cell needs `table.t td.wrap` and must undo
  those.

## Review of 1.–20.12.2026 (0.92.3)
- 2812 heating cycles without fire: 73 % within target ± 0.2 K, 5.8 % more than 0.2 K below
  (4.12. forecast too warm, night 15./16.12.), 21 % more than 0.2 K above – mostly the intended
  band (cheap +0.2 K, PV +0.5 K). "90 % within ± 0.2 K" measures the wrong thing with storage
  active; an "in band" figure fits.
- The storage plan ran in 2671 cycles without one fallback to C.
- Outlet steps above 1 K in 23.6 % of the sent cycles: start push and stop through the degree
  minutes bypass the step limit by design.
- Owner's kv 0.23 kW. Taken from the room (old forecasts) it moved the predicted room by about
  kv/U per hour; through the screed it acts over the screed time constant (about 5 h).
- ruff (F, B, E9, PLE) found no crash, only unused imports, a duplicate dict key and loop
  variables named `t` that shadowed `i18n.t` (a trap for the next translated text).
- (B1 check on the export of 20.12., windows from 20.11., owner's params) Windows with the valve
  open ≥ 20 % of the next 4 h (693 of 3397): MAE 1/4/8 h 0.042/0.097/0.128 K with the valve heat
  at the room, 0.040/0.089/0.117 K at the screed; 4-h bias −0.064 → −0.044 K. Shut windows equal.
- (0.93.0, owner's log, last 7 days to 20.12.) Measured time in the band −0.2 … +0.5 K: 96.1 %
  (3.4 h below, 2.4 h above) with 0.02 K tolerance, 98.5 % with 0.1 K; target ± 0.2 K: 56 %
  (61.7 h above). Over 19 days: 94.8 %, 17.2 h below – mostly the night of 15./16.12. and 4.12.
- The dashboard's `/api/i18n.js` is built from `en.json` when the web process starts: a test server
  started before new texts were added shows them in German until it restarts.

## Setup check (0.94.0)
- `tests/test_i18n.py` collects the first string argument of every call named `t`, `N_` or
  `_item` as a text to translate; a helper called `_item(key, …)` makes its keys look like
  missing texts (the check uses `_check`).
- The dashboard re-renders every refresh unless `busy()`; an open picker (a button click, no
  focused input) was wiped by the next refresh, so `busy()` also checks for a non-empty
  `[data-pickbox]`.
- `health.json` `values` hold only entities Home Assistant returned; a configured entity that
  does not exist appears only in `failed` (after 5 min). Without live states the check reads such
  an entity as unavailable, and a sensor set after the last cycle as "not checked yet".
- `units.converter("power", …)` converts to W (FloorTwin's internal unit); the check shows kW.
- On the owner's export every sensor passes with the last cycle's values (room 22.3 °C,
  thermal power 3.0 kW, supply 27.5 above return 24.4 °C); the follow check is not possible
  there yet (`hp_supply_setpoint_entity` empty).

## Model inputs (0.95.0)
- Sun-protection course, owner's data, 24-h room forecast MAE (K): Feb 15 – May 15 state of now
  0.433, learned course 0.368, measured state 0.368; windows where the protection changed 0.415 →
  0.33. Nov 1 – Dec 19: 0.180 / 0.184 / 0.190. Within 8 h December got slightly worse on the change
  windows (0.163 → 0.181): in winter the sun term is weakly identified (bl ≈ 0.23).
- `datetime.astimezone()` without an argument gives a fixed UTC offset; adding hours to it keeps
  that offset across a daylight-saving change. Hours of day must come from
  `(t + Δ).astimezone(location.tz())`, as in `loadforecast`.
- The owner's log has no household power, so P2 is checked by tests only.

## Module review (0.95.1)
- The cycle already maps `nan` to None through `observer.num`; only `HAClient.get_state` let it
  through to side paths. HA can show `nan` for template sensors.
- `events_to_minutes` holds an unavailable state as NaN until the next value, so a sensor away for
  a whole defrost cycle gives a NaN mean; `math.floor(nan)` raises ValueError.
- In the tests the process zone is UTC while `location.tz()` defaults to Europe/Berlin: code that
  mixes `astimezone()` and `location.tz()` behaves differently in tests and production. DHW keeps
  the process zone (`_at` with a naive time `.astimezone()`), the learned courses use
  `location.tz()` for learning and use alike.
- A probe that runs `cycle.FloorTwin` outside pytest writes to the default `/config/floortwin`;
  run probes as pytest tests (conftest sets `data_dir` to a tmp path).

## Phone notification automation (after 0.95.1)
- Without MQTT the REST sensor `sensor.floortwin_notification` is gone after a Home Assistant
  restart until FloorTwin publishes it again; a state trigger on its `event_id` attribute then
  fires from `None` (or from a state without attributes) to the old value. Guard: push only when
  `from_state` holds an `event_id` and the new one is greater.
- One cycle's events share the same `at`; the kinds of the last batch are
  `events | selectattr('at', 'eq', last_event.at)`. A batch of only `short` events needs no push.

## Room shift is no heat demand (0.95.2)
- The room shift translates the room target to the reference sensor's scale; the controller acts on
  reference − target_ref. Owner case 2026-12-20: reference 22.77, weighted room mean 22.43 against a
  weighted room target of 22.2 (K1–K3 at 22.0, 3 of 9 weights): rooms +0.23 K, reference +0.27 K to
  its target 22.5; both say too warm. Without the shift C would see +0.47 K and cool the rooms
  below their target.

## Balancing goal on the owner's data (0.95.3)
- 2026-12-20: spread 0.33 K, K2 coldest and fully open. Full step per goal: `equal` 15 circuits
  less, spread 0.05 K, supply +0.45 K; `balanced` 5 circuits, 0.23 K, +0.11 K; `open` 1 circuit,
  0.26 K, +0.04 K. With a fully open coldest room `equal` always throttles the rest.

## ECharts legend icons (0.95.4)
- A fixed `legend.icon: "rect"` hides every line pattern. Per-entry icons need `legend.data`
  (`{name, icon}`); a `path://` icon is stretched onto itemWidth × itemHeight (22 × 3 here), so the
  dash and dot paths are drawn on that grid. Dash arrays: first value ≤ 3 reads as dotted.

## Comfort band with the room shift (0.95.5)
- With the room control active the band is in reference-sensor units and moves with the shift
  over the day; for the rooms it stays fixed. The owner's band −0.1/+0.3 K gives about +0.1 K mean
  over the target when the plan uses it fully; that is the stored heat, not an error.
- ECharts `scale: true` sizes the axis by the series only: a markArea outside the data is clipped,
  so the plan chart's room axis takes min/max functions that include the band (0.95.6).
- Band violation of 22.12.2026 (export 08:42): with `storage_comfort_reserve_k` 0 the plans kept
  0.01 K above the edge overnight. A night loss jump (observer disturbance +0.17 → −0.52 kW, at its
  limit) made the plan report `band_violated`; it still waited for morning PV heat (penalty
  5 €/K·h is cheaper than grid heat before sunrise). PV at 8 h local: 0.57 kW measured against
  1.1 kW forecast (plan hour block 2.2 kW); 9 h: 1.5 against 2.9 kW. A mandatory DHW charge
  started at the low point. The planned minimum 22.12 °C was met almost exactly (22.13 °C).
- `C.pv_forecast_w` is logged after the time shift and the hourly factors; `C.pv_forecast_raw_w`
  (0.96.0) only after the shift. Learn PV corrections from the raw column, else they feed back.
- PV forecast per hour on the owner's 14 days (export 22.12. 08:54, rows with shifts 0/30/45 min,
  compared at raw times): only 8 h local was reliably too high (ratio 0.38–0.53); 9–10 h and dusk
  scattered above 1 and did not hold on later days. Factors limited to ≤ 1: MAE 594 → 588 W and
  477 → 447 W, overpromised PV −28 % / −15 % (splits 15.12. and 18.12.). Rows must be compared at
  the raw forecast's times, else the mixed shifts blur the hours.
- DHW against the band (22.12.2026 08:46, plan re-run with fixed starts, gains taken from the plan
  1 h later): violation 0.071 K·h at 09:00, 0.064 at 10:00, 0.060 from 12:00 to 15:00; room at most
  0.02 K apart in the first 3 h. In 14 days 1 of 7 charges with a known edge started below it.
  Plan costs of different starts are not comparable alone: the heat left at the horizon differs.
- Sweet spot of the owner's NIBE (net COP of whole defrost cycles, 1305 cycles, export 22.12.2026;
  frequency classes 20 = 20–29 Hz): 0…+2 °C 3.9 at 20, 3.5 at 30–40, 2.8 from 60; −2…0 °C 3.25 / 3.17 /
  3.13 / 3.08 at 20–50, 2.5–2.6 from 60; −4…−2 °C 3.1 at 20, 2.9–3.0 at 30–60, 2.5 at 70; −6…−4 °C best
  3.1 at 40, 2.5 at 70; −8…−6 °C flat 2.9–3.0 at 40–70. Humidity is not separated.
- The compressor runs at exactly 60 Hz during a defrost: 62 of 104 log rows in the "bad" frequency
  range were defrosts. Filter by `blocking` before counting high frequencies.
- 09.12.–22.12.: all 72 planned frost hours in the bad range were shared with hot water.
- The start estimate sensor reads `unknown` while the compressor runs; the setup check judges it by its
  attributes `gm_now` and `gm_start`, not by the state (0.102.0).

## Edge cases (0.108.2)
- After an outage the *lag* of the filter matters as much as the disturbance: with x[2] frozen but the room only corrected by
  the gain, the room's lag became 0.8–1.1 kWh of heat after the outage. PV missing: take the room as measured. Heat missing:
  widen the screed's variance by 2 kW · h / Cs and do not touch the room, its innovation finds the screed.
- Heat unknown: assuming the floor's own emission keeps the screed twice as well as assuming 0 kW (0.15 against 0.30 K after 1 h).
- A wide disturbance variance is no free "learn fast": it takes the next airing or sunny hour for heat. Convert what is known
  instead, then a small variance.
- Closed-loop comparisons need a start near the final disturbance, else learning progress looks like an error; 1 kWh over 24 h
  is only 0.04 kW, the filter's own noise is about half of that.
- `FakeHA` tests with artificial times: `blocking_changed` reads the real clock; replace `cycle.time`.

## Does moving the room pay? (0.109.1, replay of 2 to 23 Dec 2026)
- Owner's weather, sun, fires and prices, heat demand matched to the measured heat per day; perfect forecast, no hot water.
  Savings against even heating at 22.3 °C (113 €); lowering / raising / PV raising in K:

| Band | 2–8 Dec (cold) | 9–23 Dec (mild) | Total | Hours more than 0.1 K below the target |
|---|---|---|---|---|
| 0 / 0 / 0 | 2.1 € | −0.4 € | 1.6 € | 2 |
| 0 / 0 / 0.5 | 8.2 € | 5.5 € | 13.7 € | 0 |
| 0 / 0.2 / 0.5 | 9.8 € | 5.8 € | 15.6 € | 0 |
| 0.2 / 0 / 0.5 | 9.6 € | 8.4 € | 18.0 € | 68 |
| 0.1 / 0.2 / 0.5 | 10.7 € | 7.1 € | 17.9 € | 0 |
| 0.2 / 0.2 / 0.5 | 11.1 € | 8.8 € | 19.9 € | 45 |

- PV in the screed is three quarters of what is possible. The heat demand is the same in all variants (within 1 %): the
  band moves heat, it does not save any. 0.1 K of room temperature is about 2.5 kWh.
- Measured in the same time: 4.02 € against C (timing +8.07, quantity −4.07) at 124.16 € heating cost; the plans expected
  21.78 €. In the cold week the same heat took 7 % more electricity than C would have.
- Quiet running allowance: 0 % instead of the owner's 5 % brings 0.8 € more in the cold week and nothing from 18 to 23 Dec.
- A replay with the logged gains alone overestimates the heat demand; match it to the measured heat of each day first.

## Pause during a fire (0.109.1, all 7 fires of December 2026)
| Fire | Pause | Restart | Room at the restart | Screed below demand | Lowest in 12 h after | Same, restart only at the target |
|---|---|---|---|---|---|---|
| 3 Dec | over 5 h | at the end | +0.23 K | 2.1 K | −0.28 K (second pause at 98 ct, hot water) | −0.41 K |
| 6 Dec | 4.2 h | 3.7 h before the end | +0.26 K | 2.0 K | −0.24 K (second pause) | −0.59 K |
| 11 Dec | 11.2 h | 1.1 h after | +0.38 K | 1.8 K | −0.04 K | −0.28 K |
| 12 Dec | 5.3 h | 2.8 h after | +0.38 K | 1.4 K | −0.03 K | −0.30 K |
| 13 Dec | 7.3 h | at the end | +0.20 K | 1.5 K | +0.04 K | −0.12 K |
| 16 Dec | 6.5 h | 0.2 h before the end | +0.14 K | 1.8 K | −0.11 K | −0.19 K |
| 23 Dec | 2.8 h | 2.2 h before the end | +0.21 K | 0.8 K | −0.08 K | −0.19 K |

- The planned room during the fires was off by 0.09 K on average, 0.37 K at worst. A fire brings 8 to 13 kWh (about 0.8 to
  1.8 €), only if the heat pump heats less for it.
- Rooms against days without a fire: living room +0.67 K, upstairs bathroom −0.42 K at the end and −0.39 K 6 h later (about
  0.3 K below its target, up to 0.75 K on 6 and 16 Dec), K3 −0.30 K but at its target. The weighted room mode (bathroom
  counts double, since 19 Dec) did not visibly help on 23 Dec. The lever would be a higher weight.

## Checking a plan offline (0.109.1)
- The 40-cycle comparison used until 0.109.0 (`FakeHA` with `BASE` names on the owner's state) never had a storage plan: the
  script did not set the entity options that `tests/conftest.py` sets, so every cycle ended at "no room temperature". Use the
  configured entity names, set prices, and count the cycles with a plan. Repeated that way, 0.108.2 against 0.109.0 is identical as well (feature off).
- 23 Dec 10:03, room 0.05 K below the edge after the change of the band: about 0.01 K·h, right at the reporting limit,
  because the plan is back in the band within 30 minutes. From 10:13 on it is no violation.

## Short pause and defrost (0.110.0, export of 24 Dec 2026)
- 24 Dec 09:31: "no heat" (22.0 °C) with GM −227 rising 4.5 to 5.8 per minute; the stop would have come at about 10:13. The
  defrost at 09:47 prevented it. On 23 Dec the same way took from −210 at 11:43 to −10 at 12:23.
- Which hour of a day with a small surplus is left out costs only cents, so the plan may take the first one.
- Five defrosts with heat wanted ended at GM −296 to −299: a held setpoint is safe. Held "off" setpoint: −116.
- The upward step limit held the setpoint back 8 times in 24 h while the GM should fall.
- The defrost profile is read from `two_node_data/` below the data folder; an offline replay on an export needs the files there.

## Pages that answer 200 can still be broken (0.128.1)
- `app.js` is one script without modules: a second top-level function of the same name replaces the first without any error. The API
  tests stayed green, only the browser showed it. `test_no_function_name_twice` in `tests/test_web.py` checks the names; after changes to
  `app.js` open every page in a browser as well (Playwright), in every storage mode.

## Cold night after a fire (0.141.0, export of 2 Jan 2027)
- Cause of −0.25 K at 07:00 with controller C: the average of the next hours hid the end of the fire, a 3-h pause while the screed fell from 24.7 to 23.6 °C,
  then 7 defrosts and a hot water charge at 02:16. Fire heat 35 % lower, no pause lock or the smallest stage instead of a pause alone hardly help.
- Controller C, replay of 50 days with 16 fires, hours a day more than 0.1 K too cold / electricity: average 5.1 / 13.06 kWh, older tuning 4/24/2.5 3.1 / 13.45
  (0.87 instead of 0.55 starts), course of the forecast 2.5 to 2.8 / 13.18, with nearly any tuning. More time above 0.2 K (5.5 instead of 4.2 h).
  The parameters were chosen on the same 50 days; each half alone: 5.9 to 3.0 and 3.5 to 2.7 hours a day.
- Storage plan, 9 fires, 26 h each, hours too cold / cost: as it was 1.26 / 5.02 €, fire heat 65 % 1.20 / 4.99, aim +0.05 K 0.61 / 5.07, reserve +0.05 K
  0.80 / 5.16, reserve +0.1 K 0.80 / 5.22. Raising the aim beats raising the reserve. `storage_comfort_reserve_k` above the lowering has no effect (clipped).
- `config.set_option` applies all options again: in tests set entities with it too, a monkeypatched `config` value is gone afterwards.

## Hot water at the window's start (0.140.1, export of 31 Dec 2026)
- Stages 2 and 3 of the goals have the cost only as a tie-break of 1e-4 / 1e-3, far below the solver's gap (1e-3 of about 20 run hours). Everything the stage's
  goal does not name is free within the tolerance: the hot water went to 02:00, the first candidate. Anything else that must stay cheap needs its own bound there.
- On his inputs with random prices and PV, 5 % tolerance: charge up to 5 ct dearer before (0.175 against 0.120 €), within 1 ct of the cheapest after; starts the same or fewer.
- The cheapest start of the whole plan can lie next to the cheapest hour: the charge takes the hour from the floor, which could store cheap or PV heat in it.
