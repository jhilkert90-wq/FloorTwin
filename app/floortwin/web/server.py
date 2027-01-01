"""FastAPI app of the web dashboard (0.63.0).

- ``/`` the single-page dashboard (``static/index.html``, hash routing in ``app.js``);
- ``/api/...`` read-only JSON built from the cycle log and the learned stores (``web/data.py``,
  ``web/why.py``, ``web/hp.py``, ``web/hotwater.py``, ``web/circuits.py``, ``web/model.py``);
- ``/api/export`` (0.66.0) the analysis ZIP, ingress only because it holds the options;
- (0.67.0) ``/api/settings``, ``POST /api/wizard/preview`` (calculation only), ``POST
  /api/upload/<import|seed|balance|backup>?name=`` (the raw file as the body, ingress only) and the Heizkreise
  CSV (``/api/balance/parse-csv`` ingress only, ``/api/balance/setup.csv``);
- ``POST /api/action/<name>`` (0.65.0) the dashboard's buttons, ingress only and JSON only;
- (0.94.0) the setup check is part of ``/api/settings``; ``/api/setup/entities?key=`` (ingress
  only: every fitting entity of the house) feeds its sensor picker (action ``setup_save``).

The app is served on the ingress port and on the direct port (8099).  The direct port has no
Home Assistant login, so everything that changes something (the action endpoints, the
uploads) or gives out the options (the export) is limited to requests from the Supervisor's ingress gateway.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse as PlainJSONResponse
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles

from .. import __version__, config, development, heartbeat, i18n, location
from . import backups, circuits, data, guide, hotwater, hp, jobs, live, model, roomsview, settings, setup, status, statsview, storage, why
from ..backup import BackupError
from ..i18n import t

LOGGER = logging.getLogger(__name__)

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
INGRESS_GATEWAY = "172.30.32.2"       # Home Assistant Supervisor ingress proxy


class JSONResponse(PlainJSONResponse):
    """0.133.1: one value that is no number (nan, inf) becomes empty; it used to stop the whole page."""

    def render(self, content: Any) -> bytes:
        try:
            return super().render(content)
        except ValueError:
            return super().render(model._clean(content))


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
        raise HTTPException(status_code=403, detail=t("Nur über Home Assistant (Ingress) erlaubt."))


def _action_dhw_manual(_body: Dict[str, Any]) -> Dict[str, Any]:
    from .. import dhw as dhw_mod
    row = data.last_cycle() or {}
    ms = dhw_mod.manual_state(row.get("dhw") or {})
    if not ms.get("can"):
        return {"ok": False, "message": t("Nicht möglich: {why}.", why=ms.get("why") or t("bereits angefordert"))}
    dhw_mod.request_manual()
    return {"ok": True, "message": t("Angefordert – der nächste Zyklus plant die Ladung.")}


def _action_dhw_manual_cancel(_body: Dict[str, Any]) -> Dict[str, Any]:
    from .. import dhw as dhw_mod
    dhw_mod.request_manual(cancel=True)
    return {"ok": True, "message": t("Wird im nächsten Zyklus zurückgenommen.")}


def _action_dhw_calibrate(_body: Dict[str, Any]) -> Dict[str, Any]:
    from .. import dhw_calib
    dhw_calib.request()
    return {"ok": True, "message": t("Kalibrierung angefordert – sie läuft im nächsten Zyklus im Hintergrund.")}


def _action_balance_run(_body: Dict[str, Any]) -> Dict[str, Any]:
    from .. import balance_job
    balance_job.request_run()
    return {"ok": True, "message": t("Angestoßen – das Ergebnis kommt mit dem nächsten Regelzyklus (≤ 10 min).")}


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
           "import_areas": settings.import_areas_save,
           "import_delete_file": lambda b: settings.remove_file(b),
           "seed_delete_file": lambda b: settings.remove_file(b, seed=True),
           "forget_off": lambda b: settings.forget_off(),
           # 0.137.0: backups
           "backup_now": backups.now, "backup_restore": backups.restore, "backup_delete": backups.remove,
           # 0.81.0: expert options
           "control_mode": settings.set_control,                      # 0.124.0: storage plan or controller C
           "expert_save": settings.expert_save, "expert_cleanup": lambda b: settings.expert_cleanup(),
           "dev_switch": development.switch, "dev_value": development.set_value,   # 0.98.0: features under trial
           # 0.94.0: the setup check's sensor picker
           "setup_save": setup.save_sensor,
           # 0.103.0 (under trial): guided setup; mode_switch checks the requirements itself
           "guide_limits": guide.save_limits, "guide_heatpump": guide.save_heatpump, "guide_price": guide.save_price, "mode_switch": guide.set_mode,
           "balance_setup": circuits.save_setup, "balance_goal": circuits.set_goal,
           "balance_lock": circuits.set_locks, "balance_reading": circuits.new_reading,
           # 0.68.0: Speicher
           "storage_apply": storage.apply_band, "cop_relearn": lambda b: storage.cop_relearn(),
           "storage_replay": storage.start_replay,
           "storage_autotune": storage.start_autotune, "storage_tolerance_apply": storage.apply_tolerance,   # 0.82.0
           "storage_bandtune": storage.start_bandtune, "storage_band_apply": storage.apply_band_variant,   # 0.92.0
           # 0.69.0: status extras
           "fire_relearn": lambda b: status.fire_relearn(),
           "stats_relearn": lambda b: statsview.relearn(),            # 0.75.0
           "rooms_weights": roomsview.save_weights, "rooms_mode": roomsview.set_mode,   # 0.84.0
           "rooms_balance_source": roomsview.set_balance_source,                          # 0.87.0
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
                    raise HTTPException(status_code=413, detail=t("Datei zu groß (höchstens 1 GB)."))
                fh.write(chunk)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return size


class LanguageMiddleware:
    """0.78.0: the language of a request – header ``X-FloorTwin-Lang`` (the dashboard sends the HA
    user's profile language), else the query ``lang``, else Home Assistant's system language.
    A pure ASGI middleware, so the context variable reaches the endpoint (also in the threadpool)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        # 0.98.0: the watchdog's request must not wait for Home Assistant (system language)
        if scope.get("type") != "http" or scope.get("path") == "/api/health":
            return await self.app(scope, receive, send)
        config.reload_if_changed()                       # 0.137.0: the control loop changes the options at a restore
        code = None
        for k, v in scope.get("headers") or []:
            if k == b"x-floortwin-lang":
                code = v.decode("latin-1")
                break
        if code is None:
            from urllib.parse import parse_qs
            q = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
            code = (q.get("lang") or [None])[0]
        if code is None:
            code = await run_in_threadpool(i18n.system_language)
        token = i18n.set_lang(code)
        try:
            return await self.app(scope, receive, send)
        finally:
            i18n.LANG.reset(token)


def create_app() -> FastAPI:
    app = FastAPI(title="FloorTwin", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(LanguageMiddleware)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    no_cache = {"Cache-Control": "no-cache"}

    @app.get("/")
    def index() -> Response:
        with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as fh:
            html = fh.read().replace("{{VERSION}}", __version__)
        return Response(html, media_type="text/html", headers=no_cache)

    watch = heartbeat.Watch()

    @app.get("/api/health")
    async def health() -> JSONResponse:
        # 0.98.0: 503 when the control loop hangs; the Supervisor's watchdog (config.yaml) reads it
        state = watch.check()
        return JSONResponse(dict(state, version=__version__), status_code=200 if state["ok"] else 503, headers=no_cache)

    def features() -> Dict[str, bool]:
        """Which optional parts this installation has (0.81.0): the dashboard hides the rest."""
        c = config
        return {"fireplace": bool(c.FIREPLACE_TEMP_ENTITY),
                "dhw": bool(c.DHW_PLAN_ENABLED or c.DHW_STATUS_ENTITY),
                "nibe_gm": bool(c.HP_START_ESTIMATE_ENTITY),
                "freqlimit": bool(c.HP_FREQ_LIMIT_ENABLED),
                "defrost": bool(c.DEFROST_STATUS_ENTITY or c.HP_TIME_TO_DEFROST_ENTITY),
                "wind": bool(c.WIND_SPEED_ENTITY),
                "valves": bool(c.RETURN_VALVE_ENTITIES),
                "price_sensor": bool(c.PRICE_ENTITY)}

    @app.get("/api/meta")
    def meta(request: Request) -> Dict[str, Any]:
        return {"version": __version__, "ingress": is_ingress(request), "features": features()}

    @app.get("/api/i18n")
    def i18n_texts() -> JSONResponse:
        # 0.78.0: the request's language, Home Assistant's system language and the English texts
        return JSONResponse({"lang": i18n.current(), "system": i18n.system_language(), "en": i18n.en_dict(),
                             "currency": location.currency_symbol()},
                            headers={"Cache-Control": "max-age=300"})

    @app.get("/api/i18n.js")
    def i18n_script() -> Response:
        # 0.78.0: the same as a script, loaded before app.js so its texts are known at start
        body = "window.FT_I18N = " + json.dumps({"system": i18n.system_language(), "en": i18n.en_dict(),
                                                 "currency": location.currency_symbol()},
                                                 ensure_ascii=False, separators=(",", ":")) + ";\n"
        return Response(body, media_type="application/javascript; charset=utf-8",
                        headers={"Cache-Control": "max-age=300"})

    @app.get("/api/now")
    def now() -> JSONResponse:
        return JSONResponse(data.now_view(*live.current_live()), headers=no_cache)

    @app.get("/api/why")
    def why_now() -> JSONResponse:
        row = live.row()
        return JSONResponse({"items": why.explain(row, config.LEGACY_LOCK_MINUTES, data.cop_context(row))},
                            headers=no_cache)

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

    @app.get("/api/rooms")
    def rooms_page() -> JSONResponse:                     # 0.84.0: Diagnose → Räume
        return JSONResponse(roomsview.rooms_view(), headers=no_cache)

    @app.get("/api/sensors")
    def sensors_page() -> JSONResponse:                   # 0.89.0: Diagnose → Sensoren
        from .. import health
        return JSONResponse(live.sensors(health.view()), headers=no_cache)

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
            raise HTTPException(status_code=415, detail=t("JSON erwartet."))
        fn = ACTIONS.get(name)
        if fn is None:
            raise HTTPException(status_code=404, detail=t("Unbekannte Aktion."))
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail=t("JSON-Objekt erwartet."))
        return JSONResponse(await run_in_threadpool(fn, body), headers=no_cache)

    # ------------------------------------------------------------------ 0.67.0: Einstellungen
    @app.get("/api/settings")
    def settings_view() -> JSONResponse:
        # 0.83.1: one failing section no longer takes the whole page down (owner: "./api/settings: 500")
        out: Dict[str, Any] = {}
        for key, fn in (("control", settings.control_view), ("guide", guide.view), ("setup", setup.checklist), ("wizard", settings.wizard_form),
                        ("import", settings.import_view), ("expert", settings.expert_view)):
            try:
                out[key] = fn()
                json.dumps(out[key], allow_nan=False)
            except Exception as exc:
                LOGGER.exception("Einstellungen: section %s failed", key)
                out[key] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        return JSONResponse(out, headers=no_cache)

    @app.get("/api/development")
    def development_page() -> JSONResponse:               # 0.98.0
        return JSONResponse(development.view(), headers=no_cache)

    @app.get("/api/backup")
    def backup_view(request: Request) -> JSONResponse:    # 0.137.0: names of files and sensors only with a login
        return JSONResponse(backups.view() if is_ingress(request) else {"ingress": False}, headers=no_cache)

    @app.get("/api/backup/file", dependencies=[Depends(require_ingress)])
    def backup_file(name: str) -> Response:
        from .. import backup
        path = backup.path_of(name)
        if path is None:
            raise HTTPException(status_code=404, detail=t("Sicherung nicht gefunden."))
        return FileResponse(path, media_type="application/zip", filename=name, headers=no_cache)

    @app.get("/api/setup/entities", dependencies=[Depends(require_ingress)])
    def setup_entities(key: str, everything: bool = False) -> JSONResponse:
        # 0.94.0: every fitting entity of the house (names included), so ingress only
        return JSONResponse(setup.candidates(key, limit=3000 if everything else 300, everything=everything), headers=no_cache)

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
            raise HTTPException(status_code=415, detail=t("Datei als application/octet-stream erwartet."))
        target = backups.upload_target(name) if kind == "backup" else settings.upload_target(kind, name)
        if target is None:
            raise HTTPException(status_code=400, detail=t("Dateityp nicht erlaubt."))
        try:
            declared = int(request.headers.get("content-length") or 0)
        except ValueError:
            declared = 0
        if declared > settings.UPLOAD_MAX_BYTES:
            raise HTTPException(status_code=413, detail=t("Datei zu groß (höchstens 1 GB)."))
        size = await _stream_to(request, target[0], target[1], settings.UPLOAD_MAX_BYTES)
        if kind == "backup":
            try:
                message = await run_in_threadpool(backups.place, target[0], target[1])
            except BackupError as exc:
                raise HTTPException(status_code=400, detail=exc.text()) from exc
            return JSONResponse({"ok": True, "message": message}, headers=no_cache)
        what = await run_in_threadpool(settings.place_upload, kind, target[0], target[1])
        return JSONResponse({"ok": True, "message": t("{name} gespeichert ({mb} MB). {what}", name=target[1],
                                                      mb=i18n.num(size / 1e6, 1), what=what)},
                            headers=no_cache)

    @app.post("/api/balance/parse-csv", dependencies=[Depends(require_ingress)])
    async def balance_parse_csv(request: Request) -> JSONResponse:
        raw = await request.body()
        if len(raw) > 1 << 20:
            raise HTTPException(status_code=413, detail=t("CSV zu groß."))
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

    @app.get("/api/stats")
    def stats_view(period: str = "day") -> JSONResponse:          # 0.75.0
        return JSONResponse(statsview.view(period), headers=no_cache)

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
            raise HTTPException(status_code=415, detail=t("JSON erwartet."))
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail=t("JSON-Objekt erwartet."))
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
            raise HTTPException(status_code=404, detail=t("Noch kein ZIP mit Rohdaten – erst „Mit Rohdaten laden“."))
        stamp = time.strftime("%Y%m%d_%H%M")
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="floortwin_heizkreise_roh_{stamp}.zip"',
                                 **no_cache})

    @app.get("/api/loop")
    def loop() -> JSONResponse:
        return JSONResponse(data.loop_view(*live.current_live()), headers=no_cache)

    return app
