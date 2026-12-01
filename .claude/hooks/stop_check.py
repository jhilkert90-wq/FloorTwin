#!/usr/bin/env python3
"""Claude Code Stop hook: knowledge, docs and changelog must follow code changes.

Runs ``scripts/check_docs.py``. If code changed without updates to the memory
bank, the documentation and CHANGELOG.md, it blocks the stop once and tells the
session what is missing. The second stop attempt passes (``stop_hook_active``),
so the hook can never trap a session in a loop.
"""

import json
import os
import subprocess
import sys

root = os.environ.get("CLAUDE_PROJECT_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    payload = json.load(sys.stdin)
except ValueError:
    payload = {}
if payload.get("stop_hook_active"):
    sys.exit(0)

res = subprocess.run([sys.executable, os.path.join(root, "scripts", "check_docs.py")],
                     cwd=root, capture_output=True, text=True)
if res.returncode == 0:
    sys.exit(0)
print(json.dumps({
    "decision": "block",
    "reason": ("FloorTwin definition of done (CLAUDE.md): " + res.stdout.strip()
               + "\nUpdate these now (memory bank: activeContext.md, progress.md, decisions.md/learnings.md "
                 "as relevant; CHANGELOG.md [Unreleased]; README.md / floortwin/DOCS.md / docs/), "
                 "then commit them together with the code."),
}))
sys.exit(0)
