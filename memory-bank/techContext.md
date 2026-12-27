# Tech context

- **Language and libraries:** Python 3.11, numpy, pandas, scipy (fit), requests, paho-mqtt (0.88.0, MQTT discovery), fastapi and
  uvicorn (web dashboard, 0.63.0); httpx only for the tests (`TestClient`, installed in CI). The
  Streamlit dashboard and its streamlit, plotly and websockets dependencies were removed in 0.71.0.
  ECharts 5.5.1 is vendored in `app/floortwin/web/static/vendor/` (from the npm registry; no CDN at
  run time). No dependency on the legacy repository. Uploads (0.67.0) need no `python-multipart`:
  the browser sends the file as the raw body.
- **Layout:**
  - `app/floortwin/`: Python package;
  - `floortwin/`: add-on folder (`config.yaml`, `DOCS.md`, `DOCS.de.md`, `README.md`, translations, the
    `CHANGELOG.md` link);
  - `tests/`;
  - `docs/`: architecture, releasing and `REFERENCE.md` (the full user reference; `floortwin/DOCS.md`
    is the short guide since 0.81.0);
  - `plans/ROADMAP.md`;
  - `memory-bank/`;
  - `scripts/`: `check_docs.py`, `release.py`.
- **Runtime:** `app/floortwin/run.sh` starts the web dashboard (`python3 -m floortwin.web`, ingress
  3001 + direct 8099) and the loop `python -m floortwin`. The options come from `/data/options.json`. Data lives in
  `/config/floortwin` (the add-on config folder). It is the only
  mapped folder (0.101.0); a legacy grid comes in through the upload.
- **Language (0.78.0):** `app/floortwin/i18n.py`, `app/floortwin/locale/en.json`,
  `app/floortwin/web/static/i18n.js` (loaded after `./api/i18n.js`, before `app.js`); the system
  language is cached in `/config/floortwin/language.json`.
- **Outputs:** REST `POST /api/states` through `outputs.Publisher`; metadata in `outputs.OWN` /
  `shared_meta()`; tests `tests/test_outputs_meta.py`, `tests/test_fresh_install.py` (0.56.0).
- **Hydraulic balancing:** `/config/floortwin/balance.json` (store) and `balance_run_now` (flag
  from the dashboard); page code in `app/floortwin/web/circuits.py` and `balance_csv.py`;
  0.52.0 heating-circuit CSV import in `/config/floortwin/balance_import/` (`balance_import.py`).
  `app/floortwin/valves.py` (0.42.0): return valves (entities, open share, hourly profile).
  `app/floortwin/gains.py` (0.43.0): daily gain curve (harmonics fit, validation gate, forecast, for the observer).
  `app/floortwin/freqlimit.py` (0.44.0): compressor frequency cap (profile inverse, learned offset, decision).
  `app/floortwin/comfortguard.py` (0.83.0): comfort start and start hold.
- **Expected HP power samples:** `floortwin_state.json` → `hp_power_samples` ([epoch, W]); restored
  at start (0.7.2).
- **Load forecast state:** `floortwin_state.json` → `load_forecast` (`cop_bins`, `daily_energy`,
  `hours`, `predictions`).
- **Compressor profile store:** `two_node_data/hp_profile.json` (bins, 1-Hz histogram per
  temperature bin, `last_ts`); filled from the HA history by `hpprofile.update` (0.24.0).
- **Hot water calibration (0.34.0):** `two_node_data/dhw_calibrate` (flag from the dashboard
  button), `two_node_data/dhw_calibration.json` (result of `dhw_calib.calibrate`, removed when the
  cycle takes it over); learned DHW values live in `floortwin_state.json` → `dhw`. Since 0.37.0
  the calibration also reads `hp_compressor_frequency_entity` (preheat of each charge).
- **Fireplace (0.35.0):** `two_node_data/fireplace_temp.csv` (10-min means of
  `fireplace_temp_entity`, fit window + 7 days) and `two_node_data/fireplace.json` (t0, k, fires
  with curves, mean curve, energy, start hours); runtime fire in `floortwin_state.json` →
  `fire_run`.
- **Dashboard modules:** `dashboard/app.py` (pages), `balance_page.py`, `charts.py` (common chart
  output), `timerange.py` (time range selector, 0.48.0); analysis export in `floortwin/export.py` (0.29.0).
- **Developer tool:** `scripts/plan_stability_sim.py` (closed-loop stability test on exported plan
  inputs, 0.30.0).
- **COP map history job:** `two_node_data/cop_map_relearn` (flag from the dashboard),
  `cop_map_history.json` (result, removed after the merge); `load_forecast.cop_map_history`
  records the period (0.25.0).
- **History import (0.40.0):** `/config/floortwin/import/`: `files/` (uploads, or copied by
  Samba), `series/*.npz` (parsed cache), `analysis.json`, `mapping.json` (Speichern),
  `applied/<target>.npz` + `manifest.json` (Übernehmen), `apply.flag` (dashboard → loop),
  `status.json` (job steps). `mapping.json` and `manifest.json` hold `separated` areas (0.108.0), the manifest also
  `pending`. Page: `web/settings.py` (`import_view`), `import_areas.py`. Fit window comparison:
  `two_node_data/fit_compare.json` (0.41.0); meta flag `compare_requested` in `store_meta.json`.
- **Home Assistant API:** Supervisor proxy `http://supervisor/core` with `SUPERVISOR_TOKEN`.
  Endpoints: REST states, history period, services (`tibber.get_prices`,
  `weather.get_forecasts`), single state `GET /api/states/<id>` (`get_entity`, the 15-s poll of
  the blocking entities, 0.33.0). The Energy Price Forecast EU attributes are read from the states
  (not recorded in history).
- **Tests:** `python -m pytest -q`; with `pytest-xdist` and `OMP_NUM_THREADS=1` also `-n auto --dist worksteal` (340 s of tests
  in about 100 s on 4 cores). `pyproject.toml` puts `app/` on the path. They include a
  closed loop against a simulated house (`tests/fake_ha.py`) and the web API tests
  (`tests/test_web.py`, FastAPI `TestClient`). `tests/test_edge_cases.py` (0.108.2) lets sensors fail and
  parameters change in a closed loop; the warm state is computed once and copied (0.7 s per case).
- **CI** (`.github/workflows/build.yaml`):
  - tests run for every PR and every push to `main`, the test files split over four machines with one
    process per core each (one machine alone gained little: its 4 cores took 294 instead of 330 to 530 s), after `ruff check app scripts` (0.92.3; rules in
    `pyproject.toml`: F, B, E9, PLE without B905/B007; ruff pinned in the workflow);
  - a docs/memory/changelog check runs on PRs;
  - on `main`, an image is built only if the version is not published yet;
  - then tag `vX.Y.Z` and a GitHub release are created.
- **Versioning:** SemVer, see `docs/RELEASING.md`. The version is in `floortwin/config.yaml`,
  `app/floortwin/__init__.py` and `pyproject.toml`; change it via `scripts/release.py`.
- **Claude Code:** `.claude/settings.json` registers a Stop hook (`.claude/hooks/stop_check.py`)
  that blocks finishing while code changed without memory-bank, docs and changelog updates.
- **Visibility:** GitHub repo and GHCR packages must be **public** for the Home Assistant add-on
  store. Sessions can only create private repos, so the owner switches visibility.
