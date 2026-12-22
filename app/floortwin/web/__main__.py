"""Run the web dashboard: ``python3 -m floortwin.web``.

Serves the same app on the ingress port (``FLOORTWIN_WEB_PORTS``, default ``3001,8099``) in one
process.  Options are read from the add-on options file like the control loop does.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal

import uvicorn

from .. import config, location
from .server import create_app


def ports() -> list:
    raw = os.environ.get("FLOORTWIN_WEB_PORTS", "3001,8099")
    return [int(p) for p in raw.split(",") if p.strip()]


class _Server(uvicorn.Server):
    """A uvicorn server that leaves signal handling to ``serve`` (several servers, one process)."""

    def capture_signals(self):
        return contextlib.nullcontext()


async def serve() -> None:
    config.load()
    location.load_saved()                          # 0.105.0: the sun's course depends on the latitude
    app = create_app()
    servers = [_Server(uvicorn.Config(app, host="0.0.0.0", port=p, log_level="warning",
                                      proxy_headers=False, ws_max_size=64 * 1024 * 1024))
               for p in ports()]

    def stop(*_):
        for s in servers:
            s.should_exit = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, stop)
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    asyncio.run(serve())
