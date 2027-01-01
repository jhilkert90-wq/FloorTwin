"""0.102.0: ``floortwin/DOCS.de.md`` is the German translation of ``floortwin/DOCS.md``.

The two are compared section by section, so that a change in one is not forgotten in the other."""
import re
import textwrap
from pathlib import Path

import pytest
import yaml

from floortwin import config

ROOT = Path(__file__).parents[1]
EN = (ROOT / "floortwin" / "DOCS.md").read_text(encoding="utf-8")
DE = (ROOT / "floortwin" / "DOCS.de.md").read_text(encoding="utf-8")
YAML = re.compile(r"^ *```yaml\n(.*?)^ *```$", re.S | re.M)
TEXTS = {"alias", "description", "title", "message", "name"}             # translated in the automations


def _sections(text):
    """``[(level, title, body without the code blocks)]``."""
    parts = re.split(r"^(#{1,4}) (.+)$", YAML.sub("", text), flags=re.M)
    return [(len(parts[i]), parts[i + 1], parts[i + 2]) for i in range(1, len(parts), 3)]


SECTIONS = list(zip(_sections(EN), _sections(DE)))


def _code(body):
    """Options, sensors, attributes and values in backticks."""
    return set(re.findall(r"`([^`\n]+)`", re.sub(r"`([^`]*)\n *([^`]*)`", r"`\1 \2`", body)))


def test_same_headings():
    assert [s[0] for s in _sections(EN)] == [s[0] for s in _sections(DE)]


@pytest.mark.parametrize("en,de", SECTIONS, ids=[en[1] for en, _ in SECTIONS])
def test_same_content_per_section(en, de):
    assert _code(en[2]) == _code(de[2]), "options, sensors or values differ"
    versions = [sorted(re.findall(r"0\.\d+\.\d+", s[2])) for s in (en, de)]
    assert versions[0] == versions[1], "a version note is missing"
    rows = [len(re.findall(r"^ *\|", s[2], re.M)) for s in (en, de)]
    points = [len(re.findall(r"^ *(?:-|\d+\.) ", s[2], re.M)) for s in (en, de)]
    assert rows[0] == rows[1] and points[0] == points[1], "table rows or list points differ"


def _logic(node):
    if isinstance(node, dict):
        return {k: _logic(v) for k, v in node.items() if k not in TEXTS}
    return [_logic(v) for v in node] if isinstance(node, list) else node


def test_same_automations():
    """The logic is identical; only names, comments and messages are translated."""
    en, de = ([yaml.safe_load(textwrap.dedent(b)) for b in YAML.findall(t)] for t in (EN, DE))
    assert len(en) == 7 and _logic(en) == _logic(de)
    whole = [[d for d in docs if isinstance(d, dict)] for docs in (en, de)]                   # without the lines to add (0.133.1)
    assert [len(w) for w in whole] == [5, 5]
    templates = [re.findall(r"\{[{%].*?[%}]\}", str(d["actions"])) for d in (whole[0][1], whole[1][1], whole[0][3], whole[1][3])]
    assert templates[0] == templates[1] and templates[2] == templates[3]
    assert whole[0][4]["variables"] == whole[1][4]["variables"]                                 # filter time (0.138.0)


def test_every_basic_option_and_link():
    for text, other in ((EN, "DOCS.de.md"), (DE, "DOCS.md")):
        assert f"blob/main/floortwin/{other})" in text.split("\n##")[0]          # at the very top
        assert not {k for k in config.BASIC if f"`{k}`" not in text}
