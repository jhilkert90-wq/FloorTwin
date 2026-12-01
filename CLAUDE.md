# FloorTwin – rules for coding sessions

## Start of every session
Read `memory-bank/` first: `activeContext.md` and `progress.md` always, and the other files as the
task needs. Treat the memory bank as the project's long-term memory.

## Definition of done (every change)
1. **Tests:** `python -m pytest -q` passes; new behaviour has tests.
2. **Memory bank:** update it in the same commit (enforced by `scripts/check_docs.py`, the Stop
   hook in `.claude/settings.json` and CI):
   - always: `activeContext.md` (focus, next steps, open questions) and, when something landed or
     broke, `progress.md`;
   - decisions → `decisions.md` (date, what, why, alternatives);
   - non-obvious findings, numbers and pitfalls → `learnings.md`;
   - facts about the installation → `productContext.md`, only what the user stated;
   - design changes → `systemPatterns.md`; tooling or layout → `techContext.md`.
3. **Documentation:** keep `README.md`, `floortwin/DOCS.md` (the add-on documentation tab) and
   `docs/` true to the code.
4. **Changelog:** a user-facing entry under `## [Unreleased]` in `CHANGELOG.md` (Keep a Changelog
   categories).
5. **Language:** everything in the repository is English (code, comments, docs, changelog,
   memory bank). Exception: the dashboard UI and `floortwin/translations/de.yaml` are German.
6. **No secrets** anywhere: memory bank, docs, tests, commits.

## Versioning
Semantic Versioning, see `docs/RELEASING.md`. Never edit version numbers by hand; use
`python scripts/release.py bump patch|minor|major`. A published image version is never
overwritten.

## Invariants (see memory-bank/systemPatterns.md)
- Every option is in `app/floortwin/config.py` (DEFAULTS), in `floortwin/config.yaml` (options +
  schema) and in both translations (`tests/test_addon_config.py`).
- Shared sensors keep the legacy contract (`tests/fixtures/legacy_sensor_contract.json`); the shared
  `sensor.ml_heating_state` only gets legacy codes.
- Outlet bounds are applied last. Never send while the legacy add-on is active.

## Layout
`app/floortwin/` package · `floortwin/` add-on folder · `tests/` · `docs/` · `plans/ROADMAP.md` ·
`memory-bank/` · `scripts/` (`check_docs.py`, `release.py`).
