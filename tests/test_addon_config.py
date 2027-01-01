"""The add-on files stay in sync with floortwin/config.py; no legacy imports."""

import pathlib

import yaml

from floortwin import __version__, config

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_options_and_schema_match_defaults():
    doc = yaml.safe_load((ROOT / "floortwin" / "config.yaml").read_text())
    assert set(doc["options"]) == set(config.BASIC)              # 0.81.0: HA shows the basic options
    assert set(doc["schema"]) == set(config.DEFAULTS)
    assert set(config.BASIC) <= set(config.DEFAULTS) and len(config.BASIC) == len(set(config.BASIC))
    for key, typ in doc["schema"].items():                        # expert options are optional
        assert key in config.BASIC or str(typ).endswith("?"), key
    for key, value in doc["options"].items():
        assert value == config.DEFAULTS[key] or (value in ("off", False) and config.DEFAULTS[key] == "off"), key
    assert doc["slug"] == "floortwin" and doc["version"] == __version__
    assert doc["map"] == ["addon_config:rw", "share:rw"]           # 0.101.0: only its own folder; 0.137.0: and the backups'


def test_translations_cover_all_options():
    for lang in ("de", "en"):
        tr = yaml.safe_load((ROOT / "floortwin" / "translations" / f"{lang}.yaml").read_text())
        assert set(tr["configuration"]) == set(config.DEFAULTS), lang


def test_floortwin_does_not_import_legacy_code():
    for path in (ROOT / "app" / "floortwin").rglob("*.py"):
        text = path.read_text()
        assert "from src" not in text and "import src" not in text, path


def test_model_defaults_match_option_defaults():
    """The dataclass defaults and the add-on option defaults are the same parameter set."""
    from floortwin import model as tn
    p = tn.TwoNodeParams()
    for k in ("cr", "cs", "r", "u", "gpv", "bl", "gfp", "q0", "s0", "eta"):
        assert getattr(p, k) == config.DEFAULTS[f"two_node_{k}"], k
