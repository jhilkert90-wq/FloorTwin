"""0.88.1: every third-party module the add-on imports is in requirements.txt.

The CI installs pyyaml next to the requirements, so 0.81.0–0.88.0 shipped an image without it and
the expert settings failed with "No module named 'yaml'". This test reads the imports statically.
"""

import ast
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
DIST = {"yaml": "pyyaml", "paho": "paho-mqtt"}       # import name → distribution name
VIA = {"starlette": "fastapi"}                       # installed as a dependency of another one


def _imports():
    mods = set()
    for path in (ROOT / "app" / "floortwin").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                mods |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods.add(node.module.split(".")[0])
    return {m for m in mods if m not in sys.stdlib_module_names and m != "floortwin"}


def test_every_third_party_import_is_a_requirement():
    reqs = {re.split(r"[<>=\[ ;]", line.strip(), maxsplit=1)[0].lower()
            for line in (ROOT / "requirements.txt").read_text().splitlines()
            if line.strip() and not line.startswith("#")}
    for mod in sorted(_imports()):
        name = DIST.get(mod, VIA.get(mod, mod)).lower()
        assert name in reqs, f"{mod} is imported by the add-on but missing from requirements.txt"
