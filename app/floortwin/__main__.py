"""FloorTwin main loop: ``python -m floortwin``.

A cycle runs every ``cycle_interval_minutes``.  In between, the blocking
entities are polled every 15 s so that the start and the end of DHW /
defrost trigger a cycle right away (0.33.0: a hot water charge outside the
plan is re-planned and published within seconds).
"""

from __future__ import annotations

import logging
import os
import sys
import time
from typing import Any, Callable, Optional, Union

from . import backup
from . import config
from . import heartbeat
from . import location
from .cycle import FloorTwin
from .ha import create_ha_client

POLL_S = 15
LOG = logging.getLogger("floortwin")


def describe(row: dict) -> str:
    c = row.get("C") or {}
    return ("status=%s room=%s target=%s screed=%s -> outlet %s (%s%s)" % (
        row.get("status"), (row.get("meas") or {}).get("room"), row.get("target_eff"),
        (row.get("state") or {}).get("screed"), c.get("outlet"), c.get("source", "-"),
        "" if row.get("sent") else ", not sent"))


def interval_s() -> float:
    """``cycle_interval_minutes`` as it is now (0.133.1: a change counts without a restart)."""
    return max(1.0, float(config.CYCLE_INTERVAL_MINUTES)) * 60.0


def run_forever(ft: Any, interval_s: Union[float, Callable[[], float]], *, max_cycles: Optional[int] = None,
                clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep) -> int:
    """Cycle loop; ``max_cycles`` / ``clock`` / ``sleep`` exist for tests."""
    every = interval_s if callable(interval_s) else lambda: interval_s
    done = 0
    while max_cycles is None or done < max_cycles:
        started = clock()
        heartbeat.beat()                              # 0.98.0: for the Supervisor's watchdog
        try:
            LOG.info("Cycle: %s", describe(ft.run_cycle(started)))
        except Exception:
            LOG.exception("Cycle failed")
        heartbeat.beat()
        done += 1
        if max_cycles is not None and done >= max_cycles or backup.ready():
            break
        # negative (0.133.1): the clock was set back – do not wait until it has caught up
        while 0.0 <= clock() - started < every():
            sleep(min(POLL_S, max(1.0, every() - (clock() - started))))
            if backup.ready():                         # 0.137.0: main() starts the program again, which restores
                return done
            tick = getattr(ft, "freq_tick", None)
            if tick is not None:
                try:
                    tick(clock())                      # 0.47.0: minute loop of the frequency limit
                except Exception:
                    LOG.debug("Frequency loop failed", exc_info=True)
            try:                                       # 0.133.1: an error here ended the whole add-on
                changed = ft.blocking_changed()
            except Exception:
                LOG.warning("Hot water / defrost not checked between two cycles", exc_info=True)
                changed = False
            if changed:
                LOG.info("Blocking state changed – running a cycle now")
                break
            rerun = getattr(ft, "needs_rerun", None)
            if rerun is not None:
                try:
                    if rerun(clock()):                 # 0.89.0: after an outage or an HA restart
                        LOG.info("Outage over or outputs gone – running a cycle now")
                        break
                except Exception:
                    LOG.debug("Re-run check failed", exc_info=True)
    return done


def main() -> int:
    config.load()
    logging.basicConfig(level=getattr(logging, str(config.LOG_LEVEL).upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stdout, force=True)
    for noisy in ("urllib3", "requests"):          # HTTP request lines drown the useful DEBUG output
        logging.getLogger(noisy).setLevel(logging.WARNING)
    LOG.info("FloorTwin starting (mode=%s, params=%s, data=%s)", config.MODE,
             config.TWO_NODE_PARAMS_SOURCE, config.DATA_DIR)
    backup.at_start()                              # 0.137.0: a requested restore, before anything reads the old data
    ha = create_ha_client()
    location.load_saved()                          # 0.79.0: HA time zone, longitude and currency
    location.apply(ha.get_config() if hasattr(ha, "get_config") else None)
    run_forever(FloorTwin(ha), interval_s)
    if backup.requested():
        LOG.info("A backup is to be restored – FloorTwin starts again")
        logging.shutdown()
        os.execv(sys.executable, [sys.executable, "-m", "floortwin"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
