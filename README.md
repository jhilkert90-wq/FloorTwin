# FloorTwin

Home Assistant add-on for underfloor heating with a heat pump. A **two-node model** (room + screed)
estimates the screed temperature, and **controller C** (screed cascade) sets the supply temperature.
The model parameters are refitted every night from the Home Assistant history. With a temperature
sensor at the fireplace it also learns the fireplace's heat and the course of a fire and plans
with it (the on/off status stays as a backup).

With `storage_mode: active` it uses the screed as a heat storage: an hourly plan charges it in
cheap and PV hours and coasts through expensive ones (hours beyond the published Tibber prices from
an exchange price forecast), inside the band set by the price and PV
offsets. It can also plan the daily hot water charge in a time window at the cheapest time and
announce it with a "go" output for your own automation; during the charge it steers the heat
pump's degree minutes so the heat pump goes straight on heating afterwards, without a new start.

The **web dashboard** (0.63.0) opens from the Home Assistant sidebar. It also runs on port 8099
without a Home Assistant login; that port is read-only and can be switched off in the add-on's
Network settings. Its pages:
- **Übersicht**: the energy flow, the plan as a price strip, and a "Warum?" panel that says in
  words what the controller does now and why.
- **Plan**: the last 24 h and the next 24 h on one time axis (room with band, heat, price).
- **Speicher** (0.68.0): the storage plan with its four charts, the what-if simulation (simulate,
  compare, apply), the expected savings per plan, the COP map and plan against reality with the
  multi-day replay.
- **Statistik** (0.75.0): heat, electricity, hot water, TAZ/MAZ/JAZ, costs and savings per day,
  month and year, against the bare heating curve and against heating without storage.
- **Verlauf** (0.64.0): room, target, plan, supply and screed over 6 h to 7 days.
- **Wärmepumpe** (0.64.0): the learned compressor profile, the frequency limit and the defrost
  profile.
- **Heizkreise** (0.65.0): the nightly balancing (recommendation, rooms, circuits, nights).
- **Warmwasser** (0.65.0): the tank over 48 h, the plan, and the buttons for one more charge
  today and for calibrating.
- **Modell & Fit**: the control loop as a diagram with live values; tap a block for details.
  Since 0.66.0 also the nightly fit (start it, parameter sets, previous runs), the fit window
  comparison, the log evaluation and the analysis export.
- **Einstellungen** (0.67.0): start values from house data with a live preview, the InfluxDB
  history import (upload, analyse, assign, apply) and the start-data upload. The Heizkreise page
  can edit the setup, enter readings, lock nights and choose the goal.
Since 0.69.0 the Übersicht also shows airing and the learned fireplace, and Modell & Fit the
switched circuits, the daily profile and the glossary. Since 0.70.0 the Wärmepumpe page has its
buttons (learn now, adopt `hp_min_heat_kw`, reset the frequency distribution) and Heizkreise the
import and export. Since 0.71.0 the previous Streamlit dashboard ("Altes Dashboard") is gone. Since
0.73.0 the fireplace has its own page **Kamin**, Übersicht shows a defrost as "Abtauung" and
explains the plan's COP, and the Regelkreis explains step by step how the compressor frequency
arises (defrost allowance, profile, icing, hold). Since 0.76.0 an optional wind-speed sensor
(`wind_speed_entity`) lets the model learn the extra heat loss from wind; the forecast takes the
wind from the weather entity.

The dashboard page **Heizkreise** balances the floor-heating circuits room by room: every night it
evaluates the return sensors at the distributors and the room sensors and recommends a flow per
circuit (manual valves; nothing is actuated). By default it keeps the circuits as open as possible
(only clearly warm rooms are throttled), learns from your readings how opening one circuit takes
water from the others, can learn from older nights imported as CSV (Heizverteiler-Import); nights
that do not fit (e.g. visitors) can be locked, and
everything incl. the raw night data can be exported for an external analysis.

The page **Wärmepumpe** learns the compressor's power profile (heat vs frequency and outdoor or
brine temperature) from the Home Assistant history – for any heat pump that reports its compressor
frequency, air or ground source – and recognises on/off, stepped or modulating compressors.
Optionally FloorTwin publishes the compressor frequency cap that gives the wanted heat, for heat
pumps such as a NIBE that accept a maximum frequency (optionally it sets the heat pump's number
entity itself), and learns from settled operation where the heat differs – the status line shows
the last comparison with the measured heat and when the next one comes. It also follows the
icing of the evaporator, trims the cap every minute to the measured heat and detects the smallest
frequency per °C live; on mild days (from a set outdoor temperature) it lets the heat pump itself
run between its minimum (e.g. 20 Hz) and the lowest cap, keeping only the degree minutes shallow.
Charts on the page show the learning progress; every time chart of the dashboard has a time range
selection (24 h … 14 days or a date / date range).

The page **Datenimport** takes a long InfluxDB history over (several CSV files): it finds every
column (also the legacy `sensordaten` / `RT` exports and HA history CSVs), cleans gaps and
outliers, lets you assign each column a sensor (several room sensors are combined as weighted mean
or median), keeps heating, cooling and neutral days apart and relearns the fit data and all
profiles from it, every day with the same weight. The fit page then compares a 60-day fit with a
fit over all heating days, and you choose.

Valves and room thermostats that switch circuits (e.g. a basement heating valve) can be entered as
**switched circuits**: FloorTwin learns for each the heat it diverts and how it shifts the return,
plans with it and keeps measuring the screed. Airing is recognised (the room falling faster than any heating effect),
a daily profile of people and household heat is learned, and the afternoon sun can count
differently from the morning sun.

It also publishes the heat pump's electrical load forecast for EOS Connect, in the same format as
the legacy add-on (`attributes.forecast`).

FloorTwin runs next to or instead of the legacy add-on
[ML Heating Underfloor](https://github.com/jhilkert90-wq/ml_heating_underfloor). The shared sensors keep
the same entity ids in both add-ons, so you can switch between them in either direction.

## Installation
1. In Home Assistant open *Settings → Add-ons → Add-on Store → ⋮ → Repositories* and add
   `https://github.com/jhilkert90-wq/FloorTwin`.
2. Install **FloorTwin**, set at least the room, room target, outdoor and supply temperature
   entities (all entity options start empty; see "Fresh install" in the documentation), and
   start it in `mode: shadow` (default). It then only computes and writes `sensor.floortwin_*`.
   NIBE-specific features (degree minutes, compressor frequency, defrost, hot water) are optional.
3. Open the dashboard: on the first start **Einstellungen → Einrichtung** computes the model's start
   values from your house data (heat load, areas, screed, floor covering, construction).
4. Follow the step-by-step introduction in the add-on's **Documentation** tab
   ([floortwin/DOCS.md](floortwin/DOCS.md)).

## Repository layout
| Path | Content |
|---|---|
| `floortwin/` | add-on folder (config.yaml, translations, changelog, user documentation) |
| `app/floortwin/` | Python package (control loop, model, observer, controller, nightly fit, dashboard; `web/` the new web dashboard) |
| `tests/` | tests, including a closed loop against a simulated house |
| `docs/ARCHITECTURE.md` | technical description |
| `plans/ROADMAP.md` | phases: winter operation (0.4), load forecast (0.5), screed as storage, cooling |
| `memory-bank/` | project knowledge, decisions, learnings and progress (read first, update always) |
| `scripts/` | `check_docs.py` (docs/memory/changelog check), `release.py` (versioning) |
| `CHANGELOG.md` | release notes ([Keep a Changelog](https://keepachangelog.com/en/1.1.0/), [SemVer](https://semver.org)) |

## Development
```
pip install -r requirements.txt pytest pyyaml
python -m pytest -q
```
Every change updates the tests, the memory bank, the documentation and the changelog
(see [CLAUDE.md](CLAUDE.md)). `python scripts/check_docs.py` checks this locally; CI checks it on
pull requests.

## Releases
Semantic Versioning, see [docs/RELEASING.md](docs/RELEASING.md):
```
python scripts/release.py bump patch      # or minor / major
```
On `main`, CI builds `ghcr.io/jhilkert90-wq/floortwin-{arch}:X.Y.Z` (published versions are never
overwritten), tags `vX.Y.Z` and creates the GitHub release from the changelog.
