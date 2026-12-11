"""FastAPI app of the web dashboard (0.63.0).

- ``/`` the single-page dashboard (``static/index.html``, hash routing in ``app.js``);
- ``/api/...`` read-only JSON built from the cycle log (``web/data.py``, ``web/why.py``);
- ``/legacy/...`` reverse proxy to the old Streamlit dashboard (HTTP and its websocket),
  reachable through Home Assistant ingress only.

The app is served on the ingress port and on the direct port (8099).  The direct port has no
Home Assistant login, so everything that changes something (the legacy dashboard, later write
endpoints) is limited to requests from the Supervisor's ingress gateway.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from typing import Any, Dict, Optional

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .. import __version__
from . import data, hp, why

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
INGRESS_GATEWAY = "172.30.32.2"       # Home Assistant Supervisor ingress proxy
LEGACY_URL = os.environ.get("FLOORTWIN_LEGACY_URL", "http://127.0.0.1:3002")
# hop-by-hop headers are not forwarded (RFC 9110 §7.6.1), nor a length the proxy recomputes
_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
        "transfer-encoding", "upgrade", "content-length", "content-encoding", "host"}


def ingress_hosts() -> set:
    extra = os.environ.get("FLOORTWIN_INGRESS_HOSTS", "")
    return {INGRESS_GATEWAY} | {h.strip() for h in extra.split(",") if h.strip()}


def ingress_port() -> int:
    return int(os.environ.get("FLOORTWIN_INGRESS_PORT", "3001"))


def from_ingress(client_host: Optional[str], server_port: Optional[int] = None) -> bool:
    """True for a request from the Supervisor's ingress gateway on the ingress port.

    The direct port (8099) has no Home Assistant login; a request that reaches it never counts
    as ingress, even from the gateway's address.  ``server_port`` None = not known (skip)."""
    if server_port is not None and int(server_port) != ingress_port():
        return False
    return bool(client_host) and client_host in ingress_hosts()


def _server_port(scope: Dict[str, Any]) -> Optional[int]:
    server = scope.get("server")
    return server[1] if server and len(server) > 1 and server[1] is not None else None


def is_ingress(conn: Any) -> bool:
    return from_ingress(conn.client.host if conn.client else None, _server_port(conn.scope))


def require_ingress(request: Request) -> None:
    """Dependency: only the Home Assistant ingress gateway may use this route."""
    if not is_ingress(request):
        raise HTTPException(status_code=403, detail="Nur über Home Assistant (Ingress) erlaubt.")


def create_app(legacy_url: str = LEGACY_URL, transport: Optional[httpx.AsyncBaseTransport] = None) -> FastAPI:
    client = httpx.AsyncClient(base_url=legacy_url, transport=transport, timeout=60.0)

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        yield
        await client.aclose()

    app = FastAPI(title="FloorTwin", version=__version__, docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    no_cache = {"Cache-Control": "no-cache"}

    @app.get("/")
    def index() -> Response:
        with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as fh:
            html = fh.read().replace("{{VERSION}}", __version__)
        return Response(html, media_type="text/html", headers=no_cache)

    @app.get("/api/health")
    def health() -> Dict[str, Any]:
        return {"ok": True, "version": __version__}

    @app.get("/api/meta")
    def meta(request: Request) -> Dict[str, Any]:
        return {"version": __version__, "ingress": is_ingress(request)}

    @app.get("/api/now")
    def now() -> JSONResponse:
        return JSONResponse(data.now_view(data.last_cycle()), headers=no_cache)

    @app.get("/api/why")
    def why_now() -> JSONResponse:
        return JSONResponse({"items": why.explain(data.last_cycle())}, headers=no_cache)

    @app.get("/api/timeline")
    def timeline(hours: float = 24.0) -> JSONResponse:
        return JSONResponse(data.timeline(max(1.0, min(float(hours), 168.0))), headers=no_cache)

    @app.get("/api/history")
    def history(hours: float = 24.0) -> JSONResponse:
        return JSONResponse(hp.history(hours), headers=no_cache)

    @app.get("/api/freqlimit")
    def freqlimit(hours: float = 24.0) -> JSONResponse:
        return JSONResponse(hp.freqlimit_view(hours), headers=no_cache)

    @app.get("/api/hp")
    def hp_profile() -> JSONResponse:
        return JSONResponse(hp.hp_view(), headers=no_cache)

    @app.get("/api/defrost")
    def defrost() -> JSONResponse:
        return JSONResponse(hp.defrost_view(), headers=no_cache)

    @app.get("/api/loop")
    def loop() -> JSONResponse:
        return JSONResponse(data.loop_view(data.last_cycle()), headers=no_cache)

    # ------------------------------------------------------------------ legacy Streamlit proxy
    @app.api_route("/legacy", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"],
                   dependencies=[Depends(require_ingress)])
    @app.api_route("/legacy/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"],
                   dependencies=[Depends(require_ingress)])
    async def legacy(request: Request, path: str = "") -> Response:
        url = request.url.path + (("?" + request.url.query) if request.url.query else "")
        headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP}
        try:
            up = await client.request(request.method, url, headers=headers, content=await request.body())
        except httpx.HTTPError:
            return Response("Altes Dashboard nicht erreichbar.", status_code=502, media_type="text/plain")
        out = {k: v for k, v in up.headers.items() if k.lower() not in _HOP}
        return Response(up.content, status_code=up.status_code, headers=out)

    @app.websocket("/legacy/{path:path}")
    async def legacy_ws(ws: WebSocket, path: str) -> None:
        if not is_ingress(ws):
            await ws.close(code=1008)
            return
        import websockets
        target = legacy_url.replace("http", "ws", 1) + ws.url.path + (("?" + ws.url.query) if ws.url.query else "")
        proto = ws.headers.get("sec-websocket-protocol")
        subprotocols = [p.strip() for p in proto.split(",")] if proto else None
        try:
            upstream = await websockets.connect(target, subprotocols=subprotocols, max_size=None,
                                                open_timeout=10)
        except Exception:                               # noqa: BLE001 – Streamlit not up yet
            await ws.close(code=1011)
            return
        await ws.accept(subprotocol=upstream.subprotocol)

        async def down() -> None:
            async for msg in upstream:
                if isinstance(msg, bytes):
                    await ws.send_bytes(msg)
                else:
                    await ws.send_text(msg)

        async def up() -> None:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    await upstream.send(msg["bytes"])
                elif msg.get("text") is not None:
                    await upstream.send(msg["text"])

        tasks = [asyncio.ensure_future(down()), asyncio.ensure_future(up())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            await upstream.close()
            try:
                await ws.close()
            except Exception:                           # noqa: BLE001 – the browser already left
                pass

    return app
