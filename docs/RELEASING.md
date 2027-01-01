# Versioning and releases

FloorTwin follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html), and the changelog
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## What changes the version
While the major version is 0, the public interface is still settling:

| Change | 0.x | from 1.0 |
|---|---|---|
| Breaking change: an option removed or renamed, a shared sensor changed, a stored file incompatible, different default control behaviour | **minor** | major |
| New feature or new option, backwards compatible | minor | minor |
| Bug fix, tuning of internals without changed defaults, docs | patch | patch |

The "public interface" is:
- the add-on options (`floortwin/config.yaml`);
- the shared sensor contract with the legacy add-on (`tests/fixtures/legacy_sensor_contract.json`);
- the `sensor.floortwin_*` sensors;
- the files in the data folder.

Options on the dashboard page *Entwicklung* (features under trial) are not part of it: they may change or go
in any version.

## What the major versions mean
- **1.x: heating is released.** 1.0.0 follows when heating control has run through a heating season, the last
  four weeks of it with bug fixes only, no breaking change and the release criteria met. Target: 3 April 2027.
- **2.x: cooling is released.** Until then cooling is tried out in 1.x, switched off by default, on the page
  *Entwicklung*. Breaking changes wait for 2.0.0: any earlier one would need the 2 for itself.

The steps and criteria are in `plans/ROADMAP.md`.

## Where the version lives
`floortwin/config.yaml` (what Home Assistant installs), `app/floortwin/__init__.py` and
`pyproject.toml`. `tests/test_versioning.py` checks that the three agree and that the changelog has
a section for the current version. Never edit them by hand; use the release script.

## Changelog rules
- Every user-visible change gets an entry under `## [Unreleased]`, in the same commit or PR, using
  the categories *Added*, *Changed*, *Deprecated*, *Removed*, *Fixed* and *Security*.
- Write for the user: what changed and what it means for them, not how it was coded.
- Pure refactoring, tests or CI changes need no entry, unless they change behaviour.
- The add-on folder's `CHANGELOG.md` is a link to the root `CHANGELOG.md` (shown in Home
  Assistant).

## Making a release
```
python scripts/release.py bump patch      # or minor / major, or: set X.Y.Z
git commit -am "Release vX.Y.Z"
git push                                  # to main (or merge the PR)
```
The script moves the `[Unreleased]` entries into `## [X.Y.Z] - date`, updates the compare links and
writes the version into the three files. It refuses an empty `[Unreleased]` section.

On `main`, CI then:
1. runs the tests;
2. builds and pushes `ghcr.io/jhilkert90-wq/floortwin-{arch}:X.Y.Z` and `:latest`, unless that
   version already exists (published versions are never overwritten);
3. creates the tag `vX.Y.Z` and a GitHub release whose notes are the changelog section.

Home Assistant offers the update as soon as the new `config.yaml` is on `main`.
