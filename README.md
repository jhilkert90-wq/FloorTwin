# FloorTwin

**A digital twin for your underfloor heating.** FloorTwin is a Home Assistant add-on that learns
how your house and your screed store heat, then runs the heat pump in the cheapest hours while the
room stays exactly where you want it.

[![Release](https://img.shields.io/github/v/release/jhilkert90-wq/FloorTwin?label=release)](https://github.com/jhilkert90-wq/FloorTwin/releases)
[![Home Assistant add-on](https://img.shields.io/badge/Home%20Assistant-add--on-41BDF5?logo=homeassistant&logoColor=white)](#getting-started)
![Languages](https://img.shields.io/badge/UI-English%20%7C%20Deutsch-555)

![The FloorTwin overview page: energy flow, today's plan and the controller's reasons in plain words](docs/images/screenshot-overview.png)

## Why FloorTwin

A screed floor holds many kilowatt-hours of heat. A classic heating curve ignores that: it heats
whenever it is cold outside, at whatever price, and reacts late to sun, guests or a fire. FloorTwin
treats the floor as a **thermal battery** and plans ahead.

- **Comfort first.** The room stays on target – typically within ±0.1 K. The plan only moves
  inside the band you allow, and a controller that checks the house every ten minutes catches sun,
  airing and guests. If the room would leave the band before the heat pump can start, it starts at once.
- **Pays less for the same heat.** An hourly plan over the next 24–48 h charges the screed when
  heat is cheap (low price, PV surplus, mild hours with a better COP) and coasts through expensive
  hours.
- **Fewer compressor starts.** Start costs, minimum run times, defrosts and the heat pump's real
  power range are part of the plan, so the heat pump runs in long, calm cycles.
- **Learns by itself.** You start from a few house data. Every night it refits the house model from
  the Home Assistant history and relearns the compressor, defrost, COP and hot-water profiles. No
  manual tuning of a curve.
- **Explains itself.** The dashboard says in plain words what the controller does and why, and
  shows the savings against your old heating curve.
- **Safe to try.** Shadow mode computes everything and sends nothing. Supply limits are applied
  last, always.
- **Watches its sensors.** Every input, including the circuit sensors, is checked each cycle; an
  outage shows up in `sensor.floortwin_notification` and can be pushed to your phone.

**Twenty winter days** on the reference installation (air-to-water heat pump, two-storey house, hourly
Tibber prices, 2 to 21 December 2026, heating only):

| Compared with | Cost there | With FloorTwin | Saved |
|---|---|---|---|
| FloorTwin's own control without the storage plan | 118.52 € | 113.95 € | 3.9 % |
| a plain heating curve | 162.28 € | 113.95 € | about 30 % |

Read them with care: it is one house, and only the cost with FloorTwin is measured; the other two are
computed for the same days and prices. The heating curve knows neither sun nor fireplace and
overheats this house, which makes its number large; a well-tuned curve with room influence would come closer.
Against its own control the plan cost more on 8 of the 20 days. Your numbers depend on the price
spread, the house and the heat pump; the Statistics page tracks them for you.

## Who it is for

| You have … | FloorTwin gives you … |
|---|---|
| 🏠 **Underfloor heating with a heat pump** | a model-based controller instead of a heating curve: steady room temperature, long compressor runs, no overshoot after sunny afternoons |
| ⚡ **A dynamic tariff or a PV system** | an hourly plan that shifts heat into cheap and sunny hours and shows what it saved, per day, month and year |
| 🔥 **A fireplace or a stove** | a learned fire model from a temperature sensor at the fireplace: how much heat a fire brings into the room and how long it keeps heating – the floor rests meanwhile. Under trial: what the fireplace saves in euros, hot water from a water jacket included |
| 📊 **A love for data** | the twin's states, learned profiles, COP map, plan against reality, a multi-day replay and a full export for your own analysis |

## Works with any heat pump

FloorTwin needs **no specific brand**. The minimum is a handful of Home Assistant entities:

| Required | Purpose |
|---|---|
| Room temperature and room target | what the controller holds |
| Outdoor temperature | from a sensor; the weather entity only bridges an outage |
| Supply temperature | of the floor loop |
| Return temperature | needed to learn the house |
| Heat output, if you have a heat meter | how much heat goes into the floor; without it FloorTwin computes flow × spread, so set the flow of your heating |

FloorTwin writes the wanted **supply temperature** to an entity; a small automation of yours
passes it to the heat pump (Modbus, a "virtual outdoor temperature", an API …). Everything else
is optional and switches itself on once its entity is set:

- hourly or 15-minute prices (the Tibber integration, or any price sensor such as Nord Pool,
  EPEX Spot or Octopus Energy, plus a price forecast for later hours),
  PV power and PV forecast (learned timing and hourly correction), weather forecast, wind speed;
  without PV the sun can be estimated from the weather or a brightness sensor (under trial);
- the house's electricity use and a home battery's charge, so only real PV surplus goes into
  heat; the sun protection, whose course over the day FloorTwin learns;
- fireplace temperature, switched circuits (room thermostats, a basement valve);
- heat pump details such as compressor frequency, degree minutes, defrost and the hot-water tank.
  The reference installation is a NIBE, so these work out of the box for NIBE, and any heat pump
  that reports them can use them too.

## How it works

![How FloorTwin works: sensors and forecasts feed a digital twin, a storage plan and controller C, which send a supply setpoint to the heat pump; every night it relearns from the history](docs/images/how-it-works.svg)

1. **Digital twin.** A two-node model (room air and screed) with an observer estimates the
   screed temperature you cannot measure and the "disturbance" – sun, people, airing, a fire.
2. **Storage plan.** Every cycle an optimisation (MILP) plans the heat for every hour of the
   next 24–48 h from prices, PV, the forecast outdoor temperature, the learned COP and the
   heat pump's real limits.
3. **Controller C.** A screed cascade turns the plan into a supply temperature every ten minutes and
   corrects whatever the forecast missed.
4. **Learning loop.** At night it refits the model and the profiles from the history, so the
   plan gets sharper every day.

## A tour of the dashboard

The dashboard opens from the Home Assistant sidebar. It speaks **English or German**: it follows
your Home Assistant profile language (German for `de`, English for every other language).

| | |
|---|---|
| ![Plan page: the last 24 h and the next 24 h on one time axis](docs/images/screenshot-plan.png) | ![Statistics page: heat, electricity and SPF per day](docs/images/screenshot-statistics.png) |
| **Plan & storage** – the last 24 h and the next 24 h on one axis: room with band, heat, price, compressor Hz | **Statistics** – heat, electricity, SPF and costs for heating and hot water, per day, month and year |
| ![Storage page: the plan, its costs and a what-if simulation](docs/images/screenshot-storage.png) | ![Heat pump page: the learned compressor power profile](docs/images/screenshot-heat-pump.png) |
| **Plan & storage** (lower part) – the plan, its savings, a what-if simulation, the COP map and plan against reality | **Heat pump & hot water** – the learned power profile, frequency limit, defrost profile and hot-water plan |

Five main pages – **Overview**, **Plan & storage**, **Statistics**, **Heat pump & hot water**
and **Settings** (the setup check with a sensor picker, start values from house data, import of
old measurements, expert options) – and a
**Diagnostics** menu with **History**, **Heating circuits** (room-by-room balancing of the floor
circuits), **Fireplace**, **Model & fit** (the control loop live, the nightly fit, log
evaluation and export) and **Rooms** (a model per room and, if you switch it on, control on a
weighted mean of the rooms – e.g. the north bathrooms stay warm while the fireplace burns). Pages for parts you have not set up are hidden. Savings are shown as one
number: against FloorTwin's normal control without the screed store.

A switch at the top, **Standard | Expert**, keeps the everyday view short (at most two charts per
page, the overview's *in the comfort band* figure for the last 7 days); **Expert** adds the
detail charts, the simulation and replays, the expert settings and the Diagnostics menu. Each
browser remembers the choice.

## What it needs

- **System:** a 64-bit system, `aarch64` or `amd64`, with Home Assistant OS or Supervised (it is an add-on).
- **Memory:** about 550 MB at most, during the nightly run (measured). Leave 1 GB free: 2 GB in the device
  are the lower limit, 4 GB are comfortable (estimated, depends on what else runs).
- **Disk:** about 600 MB for the add-on (estimated); its data stay below 100 MB (one year of the
  reference installation: 3 MB, plus a cycle log of at most 40 MB).
- **Computing power:** small. On a processor slowed down to a quarter of a server core: 0.1 s per
  control cycle, 1.5 s for the storage plan, 2 minutes for the nightly run (measured there, not on a
  small device). Leave `storage_horizon_hours` at 24 on a slow device: a plan over 48 h took 15 s
  and twice the memory.

## Getting started

1. In Home Assistant open *Settings → Add-ons → Add-on Store → ⋮ → Repositories* and add
   `https://github.com/jhilkert90-wq/FloorTwin`.
2. Install **FloorTwin** and set the required entities above. It starts in `mode: shadow`: it
   computes everything and writes only its own `sensor.floortwin_*` entities – with an MQTT broker
   as a device *FloorTwin* with unique IDs (Mosquitto add-on automatically, another broker under
   *Settings → Expert settings → MQTT*).
3. Open the dashboard. **Settings → Check the setup** shows what is missing or implausible
   (sensors, units, values, weather, supply and return swapped, model, control loop, output) and
   lets you pick every sensor from Home Assistant. **Settings → Setup** computes the model's start
   values from a few house data (heat load, areas, screed, floor covering, construction, PV size); the
   nightly fit refines them.
4. Compare its supply temperature with your heating curve for a few days, then switch to
   `mode: active` and let an automation pass the setpoint on to the heat pump (an example is in
   the **Documentation** tab, "First setup"). With `hp_supply_setpoint_entity` set, the setup
   check shows whether the heat pump follows.

The add-on's **Configuration** tab shows only the 26 basic options; the expert options keep
their defaults and are edited on the dashboard (**Expert** view, **Settings → Expert settings**). The
**Documentation** tab ([floortwin/DOCS.md](floortwin/DOCS.md), in German:
[floortwin/DOCS.de.md](floortwin/DOCS.de.md)) is a short guide; every option and
formula is in [docs/REFERENCE.md](docs/REFERENCE.md).

## Safety

- **Shadow mode** by default: nothing is sent until you switch to `active`.
- **Supply limits** are applied last, after every other step.
- **Fallbacks:** missing sensors, a failed plan or stale data fall back to controller C or the
  heating curve, and the status says why.
- **Watchdog:** with the add-on's *Watchdog* switch on, Home Assistant restarts FloorTwin when its
  control loop hangs. The example automation in the documentation falls back to the
  learned heating curve at the current outdoor temperature and tells you when FloorTwin has gone silent.
- **Access:** FloorTwin reads and writes only its own folder. The dashboard is reached through Home
  Assistant; the port without a login (read-only) is off unless you switch it on.
- **Outages:** after Home Assistant was unreachable or restarted, FloorTwin writes its sensors
  again within about a minute; an unavailable heating control counts as missing sensors. A room sensor with an empty
  battery that keeps its last value is noticed too (under trial).
- FloorTwin can run **next to or instead of** the earlier add-on
  [ML Heating Underfloor](https://github.com/jhilkert90-wq/ml_heating_underfloor): the shared
  sensors keep their entity ids, and FloorTwin never sends while that add-on is active.

## FAQ

**Do I need a NIBE heat pump?** No. NIBE-specific features are optional extras; the core needs
only the entities listed under "Works with any heat pump".

**Do I need a dynamic tariff?** No. Without hourly prices FloorTwin still holds the room with the
twin and can use PV surplus and the better COP of milder hours. A dynamic tariff gives the plan
the most room to save.

**Does it work with radiators?** It is built and tested for screed floors, whose stored heat is
what the plan uses. Light, fast systems have little to store.

**Is my data sent anywhere?** No. Everything runs locally in the add-on. The analysis export is a
ZIP you download yourself; it contains no passwords or tokens.

**Which language does it use?** The dashboard follows your Home Assistant profile language, the
sensor names and status texts follow the system language: German for `de`, English otherwise.

## Repository layout

| Path | Content |
|---|---|
| `floortwin/` | add-on folder (config.yaml, translations, changelog, user documentation) |
| `app/floortwin/` | Python package (control loop, model, observer, controller, plan, nightly fit; `web/` the dashboard, `locale/en.json` the English texts) |
| `tests/` | tests, including a closed loop against a simulated house |
| `docs/` | `ARCHITECTURE.md` (technical description), `RELEASING.md`, images |
| `plans/ROADMAP.md` | phases and ideas |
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
pull requests. Visible texts are written in German and translated in `app/floortwin/locale/en.json`;
a test makes sure every text has its English entry.

## Releases

Semantic Versioning, see [docs/RELEASING.md](docs/RELEASING.md):

```
python scripts/release.py bump patch      # or minor / major
```

On `main`, CI builds `ghcr.io/jhilkert90-wq/floortwin-{arch}:X.Y.Z` (published versions are never
overwritten), tags `vX.Y.Z` and creates the GitHub release from the changelog.
