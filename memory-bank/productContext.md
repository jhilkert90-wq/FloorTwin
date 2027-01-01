# Product context (the installation FloorTwin is built for)

Facts stated by the user unless marked otherwise.

- **Heat pump:** NIBE air-to-water. Defrost shows as negative thermal power. The NIBE manages
  itself via **degree minutes (GM)**. If the requested supply is below the current supply, GM
  decrease faster (the lower, the faster), and the compressor stops at GM > 0.
- **Heat measurement:** the thermal power `Pth` (heat pump spread × flow) is the correct net
  heat. The NIBE heat meter counts defrost energy positively and overstates the heat
  (≈ 1.04 · positive heat + 1.14 · |defrost|, from the data).
- **Flows:** the heating-circuit flow is **13.2 l/min** (`two_node_flow_lpm`). `Vol` is the heat
  pump flow and must **not** be used for the floor loop.
- **Operating states:** heating when Pth_H > 0, DHW when Pth_WW > 0, defrost when Pth < 0.
- **Operating-mode sensor** `sensor.betriebsmodus_wp` (`heating_control_entity`) shows **`auto`**
  while heating and **`hw`** during DHW (owner's logs, 2026-12-01 11:50 and 12:03). DHW took longer
  than 50 min that morning (10:55 to after 11:50).
- **Fireplace:** `binary_sensor.kamin_an` = flue temperature BT53 ≥ 55 °C (on and off). This
  threshold fitted best: about 5 kW into the room, about 15 kWh per evening, and no after-glow
  term needed. Around 2 h after lighting, the flue hovers around 55 °C and the entity flaps
  (off 11:31, on 11:35 on 2026-12-01). The temperature sensor at the fireplace is
  `sensor.solarwarme_solarkollektor_bt53_40043` (BT53); the owner finds on/off too inaccurate and
  wants it only as an optional backup (2026-12-03). On 2026-12-12 the fireplace temperature was
  unavailable for a while; the owner wants the last value kept instead of "fireplace off".
- **Fireplace with a water jacket (owner, 2027-01-01):** it is connected to the heat pump with a water circuit of its own and heats the hot water as well,
  seen by BT6 rising (NIBE control, VVM 500). The owner wants its savings per day, month and year, hot water included (a shorter or dropped charge),
  the jacket as a switch, and the fireplace's savings as a sum in euros.
- **Cost comparison (2026-12-12):** the owner wants every cost view to also show what the heat pump
  would cost with no controller and no storage, strictly by the outdoor temperature (heating
  curve, defrost included, no PV, the hourly price), plus day / month / year statistics with TAZ /
  MAZ / JAZ.
- **Wind data (2026-12-12):** the owner's sensor CSV (`sensordaten_*.csv`) has a `Wind` column
  (m/s). Wind into the model is wanted (0.76.0: option `wind_speed_entity`).
- **SZ (2026-12-13):** four people sleep there and warm it through the night (+0.75 K relative per
  night); it has the role "ignorieren" in the balancing. Balancing goal: "equal".
- **Airing detection (2026-12-13):** the owner runs `two_node_airing_drop_k` 0.07 K within 20 min.
  Owner: the remaining forecast error is fine as long as the control reacts after fires and airing
  so the room does not get too cold.
- **Heating vs hot water (2026-12-12):** the owner wants heat, electricity and TAZ / MAZ / JAZ
  always shown for heating and hot water separately, never as a sum.
- **Sun protection:** the FloorTwin options use `binary_sensor.sonnenschutz_aktiv` (2026-12-01;
  earlier `binary_sensor.sonnenschutz_sensor` was mentioned). It is on while the blinds are down,
  is used in the model and must not be disabled.
- **Legacy two-node options** still hold the old 30 °C-threshold fit (gfp 1.18, s0 0.47) as of
  2026-12-01; the auto set holds the 55 °C fit.
- **Room temperature:** `sensor.rt_mittelwert` (a mean of several rooms; a 2nd Flur OG sensor
  exists). Target `input_number.soll_rt`, typically 22.3 °C.
- **TV / presence:** "tv on" was once used as a presence proxy from 8 to 21 h. The TV is always
  off now, so it is not an input.
- **Cooling:** the minimum supply is limited to 17/18 °C. Below the limit the compressor stops,
  so the compressor mostly runs at minimum power. Pre-cooling the screed is the only lever.
  17/18 °C is a limit set in the NIBE, whatever the dew point is (owner, 2027-01-01). Aim in summer: 23 to 23.3 °C as the highest room temperature.
  The heat pump can only cool from 15 °C outdoors on (owner, 2027-01-01).
- **Auxiliary heater:** off (owner, 2026-12-03). No outdoor humidity sensor; `weather.home`
  (also the outdoor forecast entity) provides an hourly humidity forecast.
- **Defrost sensors (owner, 2026-12-03):** the NIBE has an evaporator sensor BT16 and a "time to
  defrost" sensor in HA; no outdoor humidity sensor. The countdown starts only when BT16 falls
  below about −3 °C (above it shows a very high value); at BT16 about −13…−15 °C a safety defrost
  starts early without the countdown. BT16 falls faster in humid air at the same outdoor
  temperature. Stage-1 frequency curve: minimum power at AT −1 °C, maximum at −12 °C.
- **Home Assistant history:** outdoor data since 2026-11-14; recorder retention raised to
  10 years. CSV exports from 2026-10-01 exist (used for the seed grid).
- **InfluxDB (owner, 2026-12-05):** the owner has their Home Assistant data in InfluxDB 1.x
  (several data sets: sensors, PV, …) and wants to import all of it into FloorTwin as CSV files.
  The exports look like the "sensordaten" CSV (wide: `time` + named columns). History since June
  2025; it should later also serve cooling. There is `Pth`, split into `Pth_WW` and `Pth_H`.
- **Unchanged installation (owner, 2026-12-05):** the heat pump and the house have not changed
  over that period, so all data should count the same.
- **Home battery:** exists and is managed by EOS Connect, which also charges it from the grid. EOS
  also plans the heat pump consumption, using FloorTwin's load forecast (2026-12-01).
- **Offsets in use (2026-12-01):** expensive −0.1 K, cheap +0.1 K, PV +0.5 K. The screed-storage
  planner must use these as its comfort band. The feed-in tariff of 0.079 €/kWh is correct.
- **Tibber prices** are also available as an entity `tibber prices` (attribute `data`: list of
  `start_time`, `price_per_kwh`, 15-min resolution).
- **Energy Price Forecast EU** integration installed (2026-12-03); price sensor
  `sensor.energy_price_forecast_eu_de_current_retail_price` (market DE). Owner: Tibber prices
  reach only to 24:00 at noon.
- **Hot water (2026-12-03):** tank 400 l per data sheet (the old template used 450); sensors BT6
  (load) and BT7 (top); target 45 °C; second charge only while BT7 < 43 °C; DHW is started by a
  relay at the heat pump driven by Node-RED; one window, the charge must be planned in it (priority
  over heating); charges are sometimes started by hand, earlier or after the planned one. Until
  0.33.0 an HA template sent `{total_wh, deadline_hours, ttl_minutes}` to EOS Connect (COP 3.5,
  deadline 18:00) with a counter `input_number.warmwasser_ladungen_heute`.
  Owner rules (2026-12-03, 0.34.0): mandatory and extra charges may only be planned and executed
  inside the start–end window; manual starts are allowed at any time and must be counted; a DHW
  charge from standstill is a compressor start; everything DHW must be calibratable with one
  button, afterwards nightly or by button.
- **EOS Connect load forecast:** DHW is excluded (`heat_forecast_include_dhw: false`). The owner
  passes DHW to EOS Connect separately (2026-12-01).
- **Electricity:** Tibber prices; a small price offset combined with a raised offset on PV
  surplus is configured (legacy cost mode). The owner wants exactly three offsets: cheap,
  expensive and PV (2026-12-01).
- **Legacy expected-power settings** (from `sensor.ml_heating_hp_expected_power`, 2026-12-01):
  window 24 h, household offset 1.0 kW, fallback 0.4 kW. The FloorTwin defaults differ (6 h,
  0.7 kW, 1.5 kW); the owner sets them.
- NIBE degree-minute logic (owner, 2026-12-01): compressor off until GM reaches gm_start (−200);
  then standard frequency, later medium, at deep GM maximum power; off at GM > 0; GM capped at
  +100. Sensor `sensor.wp_minuten_bis_start_heizen` (minutes to start; attributes gm_now,
  gm_start, gm_stop, supply_actual_c = actual supply, required_supply_c = requested supply,
  expected_runtime_min). Airing at about 16:20 on 2026-12-01 dropped the room temperature sharply.
- House (owner, 2026-12-02): 170 m² heated area, mostly parquet, timber frame construction, well
  insulated; heat load 5 kW at NAT −12 °C (design indoor temperature 20 °C).
- During DHW the supply sensor (`outlet_temp_entity`) shows the heating circuit (≈ return); during a
  defrost the supply can fall towards clamp_min (owner, 2026-12-02). DHW, disinfection and boost
  heater may all point at `binary_sensor.warmwassermodus`. Storage mode set to active on 2026-12-02.
- Hot water and heating (owner, 2026-12-04): for a seamless switch from DHW to heating the GM must
  be negative at the end of the charge, ideally near gm_start or slightly below; the heat pump then
  goes on heating without stopping. The end of a charge is not predictable. The GM lower limit is
  gm_start − start difference of the aux heater = −200 − 150 = −350. A charge from standstill takes
  long because the compressor is preheated first; it starts only after about 40 min (visible in the
  compressor frequency). On 2026-12-04 morning the room also fell faster because of airing. Wants
  a planning reserve of 0.05 K above the lower comfort edge.
- **Floor-heating circuits** (owner, 2026-12-01/02): 18 circuits on two distributors (EG/OG),
  total ≈ 12.75 l/min, pump at constant speed (higher speed only as the last resort). Return
  sensors `sensor.hv_rl_<circuit>`, supply `sensor.hv_vl_eg` / `sensor.hv_vl_og`; room sensors
  `sensor.rt_*`; `sensor.rt_mittel` (the controlled mean) = Flur OG ×2, Flur EG, WZ, AZ, K1–K3;
  `sensor.rt_mittel_og` = mean of the two Flur OG sensors. Lengths, areas and flows are in the
  owner's spreadsheet. Baths and Ankleide tiled, the rest parquet, rugs/mattresses in K1/K2.
  Flur EG has no circuit (heated by feed lines); SZ is ignored (warmed by occupants); Ankleide + WF
  are one zone next to the garage (18.6 °C plausible, warmer only if flow budget is left). Some
  circuits may be fully open (K1, K2, Bad OG?). Flow readings came from the THERMELYVO add-on.
- **Indoor module / circulation pump** (owner, 2026-12-02): NIBE VVM 500; heating circuit pump GP1
  at a constant 90 %, can be raised to 100 %. Fully open circuits: Bad OG (3), K1, K2 – the owner
  wants to tick them himself on the dashboard. Dashboard only, no notifications. The owner thinks
  the flow does not follow the pump speed linearly.
- **Compressor** (owner, 2026-12-02): frequency sensor
  `sensor.nibe_eb101_ep14_actual_cpr_frequency_outdoor_unit`; the stage frequencies rise as the
  outdoor temperature falls. NIBE "Startdifferenz Zusatzheizung" = 150 also sets the compressor
  stages: going down stage 1 from gm_start to gm_start − 150/2, stage 2 to gm_start − 150·3/4,
  stage 3 below; going up stage 3 until gm_start − 150/2, stage 2 until gm_start − 150/4, stage 1
  until 0 (gm_start −200).
- (Owner 2026-12-10) "Startdifferenz Zusatzheizung" is now 100 (was 150); the option
  `hp_gm_aux_start_difference` was set to 100 too. The compressor reaches its highest stage only at
  gm_start − 0.75 × difference (−275).
- (Owner 2026-12-05) A heating valve for the basement (`binary_sensor.keller_ug_hkv`) opens now and
  then so the basement heats along briefly; then the return temperature and the room mean drop.
  The owner wants a separate section for valves that can affect the return.
- (Owner 2026-12-05) The hot water charging failed several times on 2026-12-05 because of Node-RED on
  another Raspberry Pi; such days are not a FloorTwin fault and are ignored in the analysis.
- (Owner 2026-12-05) The CSV exports have `RT_Keller` (basement room temperature). The basement
  heating valve `binary_sensor.keller_ug_hkv` opens to heat when the basement is aired (RT_Keller
  falls fast) or when RT_Keller is below 20 °C; the valve sensor itself has too little history yet.
- (Owner 2026-12-06) The NIBE indoor unit can limit the compressor to a maximum frequency in 1-Hz
  steps; the lowest value is 25 Hz. The owner wants FloorTwin to output only that number (switchable
  on/off); the owner passes it on to the NIBE. Above a certain outdoor temperature the smallest
  stage (20 Hz) is usually enough.
- (Owner 2026-12-06) A DHW preheat of ~2 min from standstill only happens when the compressor is
  started by hand for hot water; FloorTwin must not learn from that. A cold compressor typically
  preheats about 45 min in winter, probably depending on the outdoor temperature.
- (Owner 2026-12-06) Optionally FloorTwin should write the frequency itself to an HA output entity
  to drive the compressor (besides the sensor for an own automation).
- (2026-12-08) Basement heating valve `binary_sensor.keller_ug_hkv` open about 29 % of the time
  (14 days); owner: its cold return lowers the heat pump's return and so all rooms. The handling
  must also work for anyone with several room thermostats.
- (2026-12-08) The owner keeps the import files in the data-import folder and wants the heating-circuit
  import to use them too, unticking the files it does not need.
- (2026-12-09) The owner wants 12 h settling after a valve change on the heating circuits.
- (2026-12-09) The owner finds 70+ Hz at single-digit frost and the energy use too high and wants
  intermediate steps between planned hours rather than jumps (e.g. 5 kW → 3 kW).
- (2026-12-09) The owner wants the plan to price high power with the measured net COP per frequency
  from the defrost data.
- 2026-12-09: the owner set `hp_freq_limit_low_zone_above_c` from +1 to −1 °C (the NIBE runs
  20–25 Hz itself from there). Since then 0 °C (export 2026-12-24). 2026-12-25: from there up no minimum is to be learned.
- (2026-12-17) Both bathrooms face north; Bad OG has shower and bath jumps and is aired.
- (2026-12-17) The owner wants control on a weighted mean of the rooms, weights chosen on the
  dashboard; for the first test every room except SZ and Ankleide/WF. New things go on their own
  page under Diagnose; the existing pages stay as they are; the room control runs in the background
  first and is switched on by hand.
- (2026-12-17) The owner wants each room to have its own offset to the global target room
  temperature (room control only, ±2 K).
- (2026-12-18) Flur EG is heated by the supply lines of the other circuits (owner, confirming the
  passive role). The owner supplied the circuit return and supply history as a CSV (HV, from 01.09.).
- (2026-12-19) MQTT: the owner's HA MQTT integration uses an external broker entry "MQTT Server
  NibePi" (EOS Connect and NIBE VVM500 publish there); the owner wants every FloorTwin output
  sensor to have a unique ID in HA.
- (2026-12-20) After the power-cut test `binary_sensor.keller_ug_hkv` was really open (owner). The
  owner wants a phone notification for every input sensor outage, circuit sensors included, and a
  view of sensors that fail often.
- (2026-12-20) Owner's definitions for the statistics: *Nur Heizkurve* = supply strictly by the
  outdoor temperature, ideally set for the room target, blind to fireplace, sun, PV and room
  temperature (keeps running at −5 °C in full sun); *controller C only* = control to the room target
  using fireplace and sun heat, usually less heat by day; *Aktuell mit Speicher* = prices and PV
  (feed-in 7.9 ct) allow heating ahead and over-heating. All three with the real hourly prices,
  Tibber or a fixed price. The owner wants plans in German.
- PV pre-heating always stays on, whatever band is chosen for grid prices (owner, 2026-12-20).
- **PV system (owner, 2026-12-22):** 15 kWp, two thirds to the south, one third to the north. The owner wants
  the north roof included: it matters for cooling in summer. In April/May 2026 the south side was extended by
  5 kWp, from 10 to 15 kWp, with a second inverter. `sensor.pv_leistung_gefiltert` is the sum of both roofs (owner,
  2026-12-23); the imported CSV data may lack the second inverter (they do).
- **Comfort band (owner, 2026-12-24):** he changed the lower limit ("Absenken") from 0.2 to 0.1 K on 23 Dec 2026.
