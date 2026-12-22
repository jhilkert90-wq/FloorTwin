"""One-time takeover of the legacy add-on's two-node data.

FloorTwin maps all add-on config folders read-only (``all_addon_configs:ro``,
mounted at ``/addon_configs``).  On the first start it copies from the legacy
add-on (``*_ml_heating_underfloor``):

* the nightly-fit data store (``two_node_data/``: grid, seeds, auto parameters,
  fit history and status).  If FloorTwin already has its own store, the legacy
  grid is merged as a seed (FloorTwin rows win); FloorTwin files are never
  overwritten.  From then on FloorTwin learns on its own (nightly fit), so the
  legacy add-on's nightly fit can be switched off.  The first FloorTwin fit
  re-estimates s0 for the imported parameters (see fit.estimate_s0).
* the observer state (room, screed, disturbance, covariance) of the parameter
  set FloorTwin uses.

Afterwards FloorTwin is independent.  A marker file prevents a second import
(written only after a successful import).
"""

from __future__ import annotations

import glob
import json
import logging
import os
import shutil
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from . import config

LOGGER = logging.getLogger(__name__)
DEFAULT_ROOT = "/addon_configs"


def addon_configs_root() -> str:
    return os.environ.get("FLOORTWIN_ADDON_CONFIGS", DEFAULT_ROOT)


MARKER = "legacy_import.json"
LEGACY_GLOB = "*ml_heating_underfloor"
OBSERVER_KEYS = ("t", "x", "P", "last_input", "obs")


def find_legacy_dir(root: str = "") -> Optional[str]:
    root = root or addon_configs_root()
    for cand in sorted(glob.glob(os.path.join(root, LEGACY_GLOB))):
        base = os.path.join(cand, "ml_heating")
        if os.path.isdir(base):
            return base
    return None


def _marker_path() -> str:
    return os.path.join(str(config.DATA_DIR), MARKER)


def run(state: Dict[str, Any], root: str = "") -> Dict[str, Any]:
    """Import once; returns a summary (also written to the marker file)."""
    if not config.LEGACY_IMPORT or os.path.exists(_marker_path()):
        return {"status": "skipped"}
    legacy = find_legacy_dir(root)
    summary: Dict[str, Any] = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                               "legacy_dir": legacy, "files": [], "observer": None}
    if legacy is None:
        summary["status"] = "no_legacy_data"
    else:
        src_data = os.path.join(legacy, "two_node_data")
        dst_data = os.path.join(str(config.DATA_DIR), "two_node_data")
        if os.path.isdir(src_data):
            have_store = os.path.exists(os.path.join(dst_data, "grid.csv.gz"))
            for path in glob.glob(os.path.join(src_data, "**", "*"), recursive=True):
                if os.path.isdir(path) or path.endswith(("fit_flag", "fit_last_run.json")):
                    continue          # the legacy run date must not block FloorTwin's own first fit
                rel = os.path.relpath(path, src_data)
                if rel == "grid.csv.gz" and have_store:
                    # FloorTwin already has data: merge the legacy store as a seed
                    # (rows FloorTwin already has win), nothing is lost.
                    rel = os.path.join("seed", "legacy_grid.csv.gz")
                target = os.path.join(dst_data, rel)
                if os.path.exists(target) and rel != os.path.join("seed", "legacy_grid.csv.gz"):
                    continue          # never overwrite FloorTwin's own files
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copy2(path, target)
                summary["files"].append(rel)
        key = "two_node_auto" if str(config.TWO_NODE_PARAMS_SOURCE) == "auto" else "two_node"
        try:
            with open(os.path.join(legacy, "unified_thermal_state.json"), encoding="utf-8") as fh:
                op = (json.load(fh) or {}).get("operational_state") or {}
            if not op.get(key):
                key = "two_node"
            obs = op.get(key)
            if isinstance(obs, dict) and obs.get("x") is not None:
                state["observer"] = {k: obs.get(k) for k in OBSERVER_KEYS}
                state["observer"].update(pending=[], stats=[])
                summary["observer"] = key
        except (OSError, ValueError):
            pass
        summary["status"] = "imported"
    if summary["status"] == "imported":
        # Only a successful import is final; without legacy data the next
        # start tries again (e.g. legacy add-on installed later).
        os.makedirs(str(config.DATA_DIR), exist_ok=True)
        with open(_marker_path(), "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=1)
    LOGGER.info("Legacy import: %s (%d files, observer %s)", summary["status"],
                len(summary["files"]), summary["observer"])
    return summary
