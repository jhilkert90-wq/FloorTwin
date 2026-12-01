#!/usr/bin/env python3
"""Versioning and release helper (Semantic Versioning, Keep a Changelog).

The version lives in three files that must always agree (checked by
``tests/test_versioning.py``):

* ``floortwin/config.yaml`` – what Home Assistant shows and installs,
* ``app/floortwin/__init__.py`` – ``__version__``,
* ``pyproject.toml`` – ``[project] version``.

Commands::

    python scripts/release.py current            # print the version
    python scripts/release.py bump patch|minor|major
    python scripts/release.py set X.Y.Z          # explicit version
    python scripts/release.py notes [X.Y.Z]      # changelog section (release notes)

``bump`` / ``set`` move the ``[Unreleased]`` changelog entries into a new
``## [X.Y.Z] - YYYY-MM-DD`` section, update the compare links and write the
version into all three files.  They refuse to release an empty
``[Unreleased]`` section.  Commit the result; CI builds the image, tags
``vX.Y.Z`` and creates the GitHub release from the changelog section.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = ROOT / "CHANGELOG.md"
CONFIG = ROOT / "floortwin" / "config.yaml"
INIT = ROOT / "app" / "floortwin" / "__init__.py"
PYPROJECT = ROOT / "pyproject.toml"
REPO_URL = "https://github.com/jhilkert90-wq/FloorTwin"
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def parse(v: str) -> tuple:
    m = SEMVER.match(v)
    if not m:
        raise SystemExit(f"not a semantic version: {v!r}")
    return tuple(int(x) for x in m.groups())


def current() -> str:
    m = re.search(r'^version:\s*"?([^"\s]+)"?\s*$', CONFIG.read_text(), re.M)
    if not m:
        raise SystemExit("no version in floortwin/config.yaml")
    return m.group(1)


def versions() -> dict:
    init = re.search(r'^__version__\s*=\s*"([^"]+)"', INIT.read_text(), re.M)
    proj = re.search(r'^version\s*=\s*"([^"]+)"', PYPROJECT.read_text(), re.M)
    return {"config.yaml": current(), "__init__.py": init and init.group(1),
            "pyproject.toml": proj and proj.group(1)}


def bumped(v: str, part: str) -> str:
    major, minor, patch = parse(v)
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def notes(text: str, version: str) -> str:
    """Body of the changelog section of ``version`` ('Unreleased' allowed)."""
    m = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|^\[[^\]]+\]: |\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else ""


def release_changelog(text: str, old: str, new: str, today: str) -> str:
    body = notes(text, "Unreleased")
    if not body:
        raise SystemExit("[Unreleased] is empty – add changelog entries first")
    text = re.sub(r"^## \[Unreleased\][^\n]*\n.*?(?=^## \[)", f"## [Unreleased]\n\n## [{new}] - {today}\n\n{body}\n\n",
                  text, count=1, flags=re.M | re.S)
    links = re.sub(r"^\[Unreleased\]: .*$", f"[Unreleased]: {REPO_URL}/compare/v{new}...HEAD", text, flags=re.M)
    if f"[{new}]: " not in links:
        links = links.replace(f"[Unreleased]: {REPO_URL}/compare/v{new}...HEAD",
                              f"[Unreleased]: {REPO_URL}/compare/v{new}...HEAD\n"
                              f"[{new}]: {REPO_URL}/compare/v{old}...v{new}", 1)
    return links


def write_version(new: str) -> None:
    CONFIG.write_text(re.sub(r'^version:.*$', f'version: "{new}"', CONFIG.read_text(), count=1, flags=re.M))
    INIT.write_text(re.sub(r'^__version__\s*=.*$', f'__version__ = "{new}"', INIT.read_text(), count=1, flags=re.M))
    PYPROJECT.write_text(re.sub(r'^version\s*=.*$', f'version = "{new}"', PYPROJECT.read_text(), count=1, flags=re.M))


def do_release(new: str) -> None:
    old = current()
    if parse(new) <= parse(old):
        raise SystemExit(f"new version {new} must be greater than {old}")
    CHANGELOG.write_text(release_changelog(CHANGELOG.read_text(), old, new, date.today().isoformat()))
    write_version(new)
    print(f"Released {old} -> {new}. Commit, push to main; CI builds, tags v{new} and creates the release.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("current")
    b = sub.add_parser("bump")
    b.add_argument("part", choices=("patch", "minor", "major"))
    s = sub.add_parser("set")
    s.add_argument("version")
    n = sub.add_parser("notes")
    n.add_argument("version", nargs="?")
    args = ap.parse_args(argv)
    if args.cmd == "current":
        print(current())
    elif args.cmd == "bump":
        do_release(bumped(current(), args.part))
    elif args.cmd == "set":
        do_release(args.version)
    else:
        print(notes(CHANGELOG.read_text(), args.version or current()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
