#!/usr/bin/env python3
"""Check that code changes come with knowledge, documentation and changelog updates.

Rules (see CLAUDE.md, "Definition of done"):

* a change to runtime code (``app/``), the add-on options (``floortwin/config.yaml``)
  or the image (``Dockerfile``, ``requirements.txt``) must also change
    - the memory bank (``memory-bank/``),
    - the changelog (``CHANGELOG.md``, section ``[Unreleased]`` or a new release),
    - the documentation (``README.md``, ``floortwin/DOCS.md`` or ``docs/``).

Used by the Claude Code Stop hook (``.claude/hooks/stop_check.py``) and by CI
(``.github/workflows/build.yaml``, pull requests).

Usage::

    python scripts/check_docs.py [--base REF]      # default base: origin/main

Exit code 0 when the rules hold (or nothing relevant changed), 1 otherwise; the
missing items are printed.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import Iterable, List, Set

ROOT = Path(__file__).resolve().parents[1]

CODE = ("app/", "floortwin/config.yaml", "Dockerfile", "requirements.txt")
MEMORY = ("memory-bank/",)
CHANGELOG = ("CHANGELOG.md",)
DOCS = ("README.md", "floortwin/DOCS.md", "floortwin/DOCS.de.md", "docs/")


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False).stdout


def changed_files(base: str) -> Set[str]:
    """Files changed on this branch since ``base`` plus uncommitted/untracked files."""
    files: Set[str] = set()
    merge_base = _git("merge-base", base, "HEAD").strip()
    if merge_base:
        files.update(_git("diff", "--name-only", merge_base, "HEAD").split())
    files.update(_git("diff", "--name-only", "HEAD").split())
    files.update(_git("ls-files", "--others", "--exclude-standard").split())
    return {f for f in files if f}


def _touches(files: Iterable[str], prefixes: Iterable[str]) -> bool:
    prefixes = tuple(prefixes)
    return any(f == p or f.startswith(p) for f in files for p in prefixes)


def missing(files: Set[str]) -> List[str]:
    if not _touches(files, CODE):
        return []
    out = []
    if not _touches(files, MEMORY):
        out.append("memory-bank/ (record what was learned/decided: activeContext.md, progress.md, "
                   "decisions.md or the topic file)")
    if not _touches(files, CHANGELOG):
        out.append("CHANGELOG.md (entry under [Unreleased])")
    if not _touches(files, DOCS):
        out.append("documentation (README.md, floortwin/DOCS.md or docs/)")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="origin/main")
    args = ap.parse_args(argv)
    todo = missing(changed_files(args.base))
    if not todo:
        print("Docs check: OK")
        return 0
    print("Code changed, but these were not updated:")
    for item in todo:
        print(f"  - {item}")
    print("If a change really needs no entry there, say why in the memory bank (activeContext.md).")
    return 1


if __name__ == "__main__":
    sys.exit(main())
