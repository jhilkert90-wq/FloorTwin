# FloorTwin – notes for coding sessions

- Python package in `app/floortwin/`, add-on folder in `floortwin/`; `pyproject.toml` puts `app/` on the test path.
- Every option exists in three places that must stay in sync: `app/floortwin/config.py` (DEFAULTS),
  `floortwin/config.yaml` (options + schema) and `floortwin/translations/{de,en}.yaml`
  (enforced by `tests/test_addon_config.py`).
- Shared sensors (`outputs.shared_meta`) must keep the legacy contract in
  `tests/fixtures/legacy_sensor_contract.json`; the shared `sensor.ml_heating_state` only gets legacy codes.
- A published image version is never overwritten: raise `version` in `floortwin/config.yaml` and add a
  `floortwin/CHANGELOG.md` entry for every release.
- User-facing texts (dashboard, add-on README) are German.
- Run `python -m pytest -q` before committing.
