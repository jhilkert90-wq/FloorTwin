# FloorTwin – rules for coding sessions

## Start of every session
Read `memory-bank/` first: `activeContext.md` and `progress.md` always, and the other files as the
task needs. Treat the memory bank as the project's long-term memory. `activeContext-archive.md` is
history: search it when needed, do not read it at the start.

## Definition of done (every change)
1. **Tests:** `python -m pytest -q` passes; new behaviour has tests.
2. **Memory bank:** update it in the same commit (enforced by `scripts/check_docs.py`, the Stop
   hook in `.claude/settings.json` and CI):
   - always: `activeContext.md` (focus, next steps, open questions) and, when something landed or
     broke, `progress.md`;
   - keep `activeContext.md` below 15 KB: replace outdated text instead of adding a section per
     release, and move finished blocks unchanged to the top of `activeContext-archive.md`;
   - decisions → `decisions.md` (date, what, why, alternatives);
   - non-obvious findings, numbers and pitfalls → `learnings.md`;
   - facts about the installation → `productContext.md`, only what the user stated;
   - design changes → `systemPatterns.md`; tooling or layout → `techContext.md`.
3. **Documentation:** keep `README.md`, `floortwin/DOCS.md` (the add-on documentation tab) and
   `docs/` true to the code. `floortwin/DOCS.de.md` is the German translation of `DOCS.md`: change
   both in the same commit, section by section (`tests/test_docs_de.py` compares headings, options,
   numbers of versions, links and the automations). `docs/REFERENCE.md` is English only.
4. **Changelog:** a user-facing entry under `## [Unreleased]` in `CHANGELOG.md` (Keep a Changelog
   categories).
5. **Language:** everything in the repository is English (code, comments, docs, changelog,
   memory bank). Exceptions: `floortwin/translations/de.yaml`, `floortwin/DOCS.de.md`, and the visible texts of the
   dashboard and the sensors, which are written in German inside `t("…")` / `tr("…")` / `N_("…")`
   and translated in `app/floortwin/locale/en.json` (every new text needs its English entry;
   `tests/test_i18n.py` checks it).
6. **Both modes:** everything new must work with the storage plan (`storage_mode: active`) and with controller C (`shadow`,
   `off`) in charge, control, learning, logs and pages alike (owner, 2026-12-30). `tests/test_both_modes.py` runs every feature of
   *Entwicklung* and opens every page in each mode; add an assertion there or a test of its own for what the feature does in each
   mode, and test what exists along with it. Judge log rows by who heated then (`C.source`), never by today's option.
7. **No secrets** anywhere: memory bank, docs, tests, commits.

## New features: first "Entwicklung"
Every new feature goes through `app/floortwin/development.py` (dashboard page *Entwicklung*):
1. An option that is **off by default** plus an entry in `FEATURES`; switched off, FloorTwin behaves
   exactly as before. The page shows results as they come in (`measured`).
2. It moves to its permanent place **only after the owner's explicit release**: remove the entry, give
   the option its expert group (`EXPERT_GROUPS`: often used or fine tuning, never "Sonstiges"), add it to
   `tests/fixtures/released_options.json`. The option keeps its name. The owner decides the default.
3. Not released: remove it with its code.

Permanent places: everyday views → Übersicht, Plan & Speicher, Statistik, Wärmepumpe & Warmwasser;
sensors and house data → Einstellungen; options → expert settings in their group; analysis →
Diagnose. Bug fixes, safety and documentation go straight to their place; a fix that changes the
control noticeably goes through *Entwicklung* too. `tests/test_development.py` checks the rule.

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
