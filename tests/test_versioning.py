"""Versioning, changelog and the docs/memory-bank rules (scripts/)."""

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


release = _load("release")
check_docs = _load("check_docs")


def test_version_is_the_same_everywhere():
    v = release.versions()
    assert len(set(v.values())) == 1, v
    release.parse(v["config.yaml"])                       # valid SemVer


def test_changelog_has_section_for_current_version_and_unreleased():
    text = (ROOT / "CHANGELOG.md").read_text()
    assert "## [Unreleased]" in text
    assert release.notes(text, release.current()), "no changelog section for the current version"
    assert re.search(rf"^\[{re.escape(release.current())}\]: ", text, re.M), "missing link reference"
    assert re.search(r"^\[Unreleased\]: .*compare/v", text, re.M)


def test_addon_changelog_is_the_root_changelog():
    link = ROOT / "floortwin" / "CHANGELOG.md"
    assert link.is_symlink() and link.resolve() == (ROOT / "CHANGELOG.md").resolve()


def test_changelog_versions_are_descending_semver():
    text = (ROOT / "CHANGELOG.md").read_text()
    found = re.findall(r"^## \[(\d+\.\d+\.\d+)\] - \d{4}-\d{2}-\d{2}$", text, re.M)
    assert found and [release.parse(v) for v in found] == sorted((release.parse(v) for v in found), reverse=True)


def test_bump_rules():
    assert release.bumped("0.4.0", "patch") == "0.4.1"
    assert release.bumped("0.4.3", "minor") == "0.5.0"
    assert release.bumped("0.9.9", "major") == "1.0.0"
    with pytest.raises(SystemExit):
        release.parse("0.4")


SAMPLE = """# Changelog

## [Unreleased]

### Fixed
- Something.

## [0.4.0] - 2026-12-01

### Added
- First.

[Unreleased]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/jhilkert90-wq/FloorTwin/releases/tag/v0.4.0
"""


def test_release_moves_unreleased_into_new_section():
    out = release.release_changelog(SAMPLE, "0.4.0", "0.4.1", "2026-12-02")
    assert "## [Unreleased]\n\n## [0.4.1] - 2026-12-02\n\n### Fixed\n- Something." in out
    assert release.notes(out, "Unreleased") == ""
    assert release.notes(out, "0.4.0").startswith("### Added")
    assert "[Unreleased]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.4.1...HEAD" in out
    assert "[0.4.1]: https://github.com/jhilkert90-wq/FloorTwin/compare/v0.4.0...v0.4.1" in out


def test_release_refuses_empty_unreleased():
    empty = SAMPLE.replace("### Fixed\n- Something.\n\n", "")
    with pytest.raises(SystemExit):
        release.release_changelog(empty, "0.4.0", "0.4.1", "2026-12-02")


def test_docs_check_rules():
    assert check_docs.missing({"tests/test_x.py", "README.md"}) == []          # no code change
    todo = check_docs.missing({"app/floortwin/controller.py"})
    assert len(todo) == 3
    assert check_docs.missing({"app/floortwin/controller.py", "memory-bank/progress.md",
                               "CHANGELOG.md", "floortwin/DOCS.md"}) == []
    todo = check_docs.missing({"floortwin/config.yaml", "CHANGELOG.md", "docs/ARCHITECTURE.md"})
    assert len(todo) == 1 and todo[0].startswith("memory-bank")


def test_stop_hook_blocks_once_then_lets_go(tmp_path, monkeypatch):
    import json
    import subprocess
    import sys
    hook = ROOT / ".claude" / "hooks" / "stop_check.py"
    # second attempt never blocks (no loop)
    r = subprocess.run([sys.executable, str(hook)], input=json.dumps({"stop_hook_active": True}),
                       capture_output=True, text=True, env={"CLAUDE_PROJECT_DIR": str(ROOT), "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0 and r.stdout == ""
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text())
    assert "stop_check.py" in settings["hooks"]["Stop"][0]["hooks"][0]["command"]


def test_memory_bank_files_exist_and_are_english():
    names = {"README.md", "projectbrief.md", "productContext.md", "systemPatterns.md", "techContext.md",
             "decisions.md", "learnings.md", "activeContext.md", "progress.md"}
    mb = ROOT / "memory-bank"
    assert names <= {p.name for p in mb.iterdir()}
    for p in mb.iterdir():
        text = p.read_text()
        assert not re.search(r"\b(und|nicht|wird|Regler|Estrich-Soll)\b", text), p.name
