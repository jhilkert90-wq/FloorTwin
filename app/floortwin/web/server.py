"""FastAPI app of the web dashboard (0.63.0).

- ``/`` the single-page dashboard (``static/index.html``, hash routing in ``app.js``);
- ``/api/...`` read-only JSON built from the cycle log and the learned stores (``web/data.py``,
  ``web/why.py``, ``web/hp.py``, ``web/hotwater.py``, ``web/circuits.py``, ``web/model.py``);
- ``/api/export`` (0.66.0) the analysis ZIP, ingress only because it holds the options;
- (0.67.0) ``/api/settings``, ``POST /api/wizard/preview`` (calculation only), ``POST
  /api/upload/<import|seed>?name=`` (the raw file as the body, ingress only) and the Heizkreise
  CSV (``/api/balance/parse-csv`` ingress only, ``/api/balance/setup.csv``);
- ``POST /api/action/<name>`` (0.65.0) the dashboard's buttons, ingress only and JSON only;
- ``/legacy/...`` reverse proxy to the old Streamlit dashboard (HTTP and its websocket),
  reachable through Home Assistant ingress only.

The app is served on the ingress port and on the direct port (8099).  The direct port has no
Home Assistant login, so everything that changes something (the legacy dashboard, the action
endpoints) or gives out the options (the export) is limited to requests from the Supervisor's ingress gateway.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
from typing import Any, Dict, Optional

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles

from .. import __version__, config
from . import circuits, data, hotwater, hp, jobs, model, settings, status, storage, why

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


def _action_dhw_manual(_body: Dict[str, Any]) -> Dict[str, Any]:
    from .. import dhw as dhw_mod
    row = data.last_cycle() or {}
    ms = dhw_mod.manual_state(row.get("dhw") or {})
    if not ms.get("can"):
        return {"ok": False, "message": "Nicht möglich: " + (ms.get("why") or "bereits angefordert") + "."}
    dhw_mod.request_manual()
    return {"ok": True, "message": "Angefordert – der nächste Zyklus plant die Ladung."}


def _action_dhw_manual_cancel(_body: Dict[str, Any]) -> Dict[str, Any]:
    from .. import dhw as dhw_mod
    dhw_mod.request_manual(cancel=True)
    return {"ok": True, "message": "Wird im nächsten Zyklus zurückgenommen."}


def _action_dhw_calibrate(_body: Dict[str, Any]) -> Dict[str, Any]:
    from .. import dhw_calib
    dhw_calib.request()
    return {"ok": True, "message": "Kalibrierung angefordert – sie läuft im nächsten Zyklus im Hintergrund."}


def _action_balance_run(_body: Dict[str, Any]) -> Dict[str, Any]:
    from .. import balance_job
    balance_job.request_run()
    return {"ok": True, "message": "Angestoßen – das Ergebnis kommt mit dem nächsten Regelzyklus (≤ 10 min)."}


# 0.65.0: write actions. Each only drops the flag file the old dashboard's button drops (0.67.0:
# or stores what the old page's form stores); the control loop picks it up. Ingress only, and
# only as JSON (a cross-site form cannot send that). Every action gets the JSON body (a dict).
ACTIONS = {"dhw_manual": _action_dhw_manual, "dhw_manual_cancel": _action_dhw_manual_cancel,
           "dhw_calibrate": _action_dhw_calibrate, "balance_run": _action_balance_run,
           # 0.66.0: nightly fit and fit window
           "fit_now": lambda b: model.request_fit(), "compare_run": lambda b: model.request_compare(),
           "fit_window_long": lambda b: model.window_option(True),
           "fit_window_short": lambda b: model.window_option(False),
           # 0.67.0: Einstellungen and the Heizkreise edits
           "wizard_apply": settings.wizard_apply,
           "import_analyse": lambda b: settings.import_analyse(),
           "import_save": lambda b: settings.import_save(b),
           "import_apply": lambda b: settings.import_save(b, apply=True),
           "import_remove": lambda b: settings.import_remove(),
           "import_delete_file": lambda b: settings.remove_file(b),
           "seed_delete_file": lambda b: settings.remove_file(b, seed=True),
           "forget_off": lambda b: settings.forget_off(),
           "balance_setup": circuits.save_setup, "balance_goal": circuits.set_goal,
           "balance_lock": circuits.set_locks, "balance_reading": circuits.new_reading,
           # 0.68.0: Speicher
           "storage_apply": storage.apply_band, "cop_relearn": lambda b: storage.cop_relearn(),
           "storage_replay": storage.start_replay,
           # 0.69.0: status extras
           "fire_relearn": lambda b: status.fire_relearn(),
           # 0.70.0: Wärmepumpe buttons and the balancing import/export
           "hp_learn": lambda b: hp.learn_hp(), "defrost_learn": lambda b: hp.learn_defrost(),
           "hp_min_heat_apply": lambda b: hp.apply_min_heat(), "hp_freq_reset": lambda b: hp.reset_frequencies(),
           "balimp_select": circuits.import_select, "balimp_delete": circuits.import_delete,
           "balimp_analyse": lambda b: circuits.import_analyse(), "balimp_apply": circuits.import_apply,
           "balimp_clear": lambda b: circuits.import_clear(), "balance_since": circuits.set_since,
           "balance_raw_export": lambda b: circuits.start_raw_export()}


async def _stream_to(request: Request, folder: str, name: str, limit: int) -> int:
    """Write the request body to ``folder/name`` (``.part`` first, renamed when complete)."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    tmp = path + ".part"
    size = 0
    try:
        with open(tmp, "wb") as fh:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(status_code=413, detail="Datei zu groß (höchstens 1 GB).")
                fh.write(chunk)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return size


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
        return JSONResponse({"items": why.explain(data.last_cycle(), config.LEGACY_LOCK_MINUTES)}, headers=no_cache)

    @app.get("/api/status_extras")
    def status_extras() -> JSONResponse:
        return JSONResponse(status.status_extras(), headers=no_cache)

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

    @app.get("/api/dhw")
    def dhw(hours: float = 48.0) -> JSONResponse:
        return JSONResponse(hotwater.dhw_view(hours), headers=no_cache)

    @app.get("/api/circuits")
    def heating_circuits() -> JSONResponse:
        return JSONResponse(circuits.circuits_view(), headers=no_cache)

    @app.get("/api/fit")
    def fit() -> JSONResponse:
        return JSONResponse(model.fit_view(), headers=no_cache)

    @app.get("/api/evaluation")
    def evaluation(days: int = 7) -> JSONResponse:
        return JSONResponse(model.evaluation(days), headers=no_cache)

    @app.get("/api/export", dependencies=[Depends(require_ingress)])
    def export_zip(days: int = 7) -> Response:
        # 0.66.0: the ZIP holds the options, so only the ingress port serves it
        from .. import export
        d = model.clamp_days(days)
        name = export.file_name()
        return Response(export.build_zip(None if d == 0 else float(d)), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"', **no_cache})

    @app.post("/api/action/{name}", dependencies=[Depends(require_ingress)])
    async def action(name: str, request: Request) -> JSONResponse:
        if not (request.headers.get("content-type") or "").startswith("application/json"):
            raise HTTPException(status_code=415, detail="JSON erwartet.")
        fn = ACTIONS.get(name)
        if fn is None:
            raise HTTPException(status_code=404, detail="Unbekannte Aktion.")
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="JSON-Objekt erwartet.")
        return JSONResponse(await run_in_threadpool(fn, body), headers=no_cache)

    # ------------------------------------------------------------------ 0.67.0: Einstellungen
    @app.get("/api/settings")
    def settings_view() -> JSONResponse:
        return JSONResponse({"wizard": settings.wizard_form(), "import": settings.import_view()}, headers=no_cache)

    @app.post("/api/wizard/preview")
    async def wizard_preview(request: Request) -> JSONResponse:
        # pure calculation, writes nothing: allowed on both ports
        try:
            body = await request.json()
        except ValueError:
            body = {}
        house = body.get("house") if isinstance(body, dict) else None
        return JSONResponse(await run_in_threadpool(settings.wizard_preview, house), headers=no_cache)

    @app.post("/api/upload/{kind}", dependencies=[Depends(require_ingress)])
    async def upload(kind: str, name: str, request: Request) -> JSONResponse:
        # the raw file as the body; a cross-site form cannot send this content type
        if (request.headers.get("content-type") or "").split(";")[0].strip() != "application/octet-stream":
            raise HTTPException(status_code=415, detail="Datei als application/octet-stream erwartet.")
        target = settings.upload_target(kind, name)
        if target is None:
            raise HTTPException(status_code=400, detail="Dateityp nicht erlaubt.")
        try:
            declared = int(request.headers.get("content-length") or 0)
        except ValueError:
            declared = 0
        if declared > settings.UPLOAD_MAX_BYTES:
            raise HTTPException(status_code=413, detail="Datei zu groß (höchstens 1 GB).")
        size = await _stream_to(request, target[0], target[1], settings.UPLOAD_MAX_BYTES)
        what = {"seed": "Übernahme beim nächsten Fit.", "balance": "Jetzt „Dateien einlesen“."}.get(kind, "Jetzt „Analysieren“.")
        return JSONResponse({"ok": True, "message": f"{target[1]} gespeichert ({size / 1e6:.1f} MB). {what}"},
                            headers=no_cache)

    @app.post("/api/balance/parse-csv", dependencies=[Depends(require_ingress)])
    async def balance_parse_csv(request: Request) -> JSONResponse:
        raw = await request.body()
        if len(raw) > 1 << 20:
            raise HTTPException(status_code=413, detail="CSV zu groß.")
        return JSONResponse(circuits.parse_csv(raw.decode("utf-8-sig", "ignore")), headers=no_cache)

    @app.get("/api/balance/setup.csv")
    def balance_setup_csv() -> Response:
        return Response(circuits.setup_csv().encode("utf-8-sig"), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="floortwin_heizkreise.csv"', **no_cache})

    # ------------------------------------------------------------------ 0.68.0: Speicher
    @app.get("/api/storage")
    def storage_now() -> JSONResponse:
        return JSONResponse(storage.storage_view(), headers=no_cache)

    @app.get("/api/storage/savings")
    def storage_savings(days: int = 3) -> JSONResponse:
        return JSONResponse(storage.savings(days), headers=no_cache)

    @app.get("/api/storage/copmap")
    def storage_copmap() -> JSONResponse:
        return JSONResponse(storage.copmap(), headers=no_cache)

    @app.get("/api/storage/planeval")
    def storage_planeval(days: int = 3) -> JSONResponse:
        return JSONResponse(storage.planeval_view(days), headers=no_cache)

    @app.get("/api/storage/replay")
    def storage_replay() -> JSONResponse:
        return JSONResponse(storage.replay_state(), headers=no_cache)

    @app.post("/api/storage/simulate", dependencies=[Depends(require_ingress)])
    async def storage_simulate(request: Request) -> JSONResponse:
        # a full plan solve (up to seconds): ingress only, as the other heavy calculations
        if not (request.headers.get("content-type") or "").startswith("application/json"):
            raise HTTPException(status_code=415, detail="JSON erwartet.")
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="JSON-Objekt erwartet.")
        return JSONResponse(await run_in_threadpool(storage.simulate, body), headers=no_cache)

    # ------------------------------------------------------------------ 0.70.0
    @app.get("/api/jobs")
    def job_states() -> JSONResponse:
        return JSONResponse(jobs.states(), headers=no_cache)

    @app.get("/api/balance/export.zip")
    def balance_export(request: Request) -> Response:
        require_ingress(request)                       # names, sensors and notes of the house
        stamp = time.strftime("%Y%m%d_%H%M")
        return Response(circuits.export_zip(), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="floortwin_heizkreise_{stamp}.zip"',
                                 **no_cache})

    @app.get("/api/balance/export_raw.zip")
    def balance_export_raw(request: Request) -> Response:
        require_ingress(request)
        data = jobs.payload("balance_raw")
        if data is None:
            raise HTTPException(status_code=404, detail="Noch kein ZIP mit Rohdaten – erst „Mit Rohdaten laden“.")
        stamp = time.strftime("%Y%m%d_%H%M")
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="floortwin_heizkreise_roh_{stamp}.zip"',
                                 **no_cache})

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
