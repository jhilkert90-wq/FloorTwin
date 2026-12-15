"""Language of the dashboard and of the sensor texts (0.78.0).

German is the source language: every visible text is written in German and wrapped in
:func:`t`; ``locale/en.json`` maps it to English (the German text is the key).  ``de*`` gives
German, every other language English.

* **Per request** (web dashboard): the server sets :data:`LANG` from the header
  ``X-FloorTwin-Lang`` (the dashboard sends the HA user's profile language), else the query
  ``lang``, else the system language.
* **System language:** Home Assistant's ``GET /api/config`` → ``language``, cached for an hour and
  kept in the data folder, so a restart without Home Assistant keeps it.  It is used for the
  sensor texts, for background jobs and when a request names no language.
"""

from __future__ import annotations

import contextvars
import json
import logging
import math
import os
import threading
import time
from typing import Any, Dict, Optional

LOGGER = logging.getLogger(__name__)

LANGS = ("de", "en")
DEFAULT = "en"
SYSTEM_TTL_S = 3600.0
STATE_FILE = "language.json"
EN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locale", "en.json")

LANG: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("floortwin_lang", default=None)
_EN: Optional[Dict[str, str]] = None
_SYSTEM: Dict[str, Any] = {"lang": None, "t": 0.0}
_LOCK = threading.Lock()


def lang_of(code: Any) -> str:
    """"de", "de-AT", "de_CH" → "de"; every other language (and none) → "en"."""
    return "de" if str(code or "").strip().lower().replace("_", "-").startswith("de") else "en"


def en_dict() -> Dict[str, str]:
    global _EN
    if _EN is None:
        try:
            with open(EN_FILE, encoding="utf-8") as fh:
                _EN = json.load(fh)
        except (OSError, ValueError):
            LOGGER.warning("English texts missing (%s)", EN_FILE)
            _EN = {}
    return _EN


def current() -> str:
    v = LANG.get()
    return v if v in LANGS else system_language()


def set_lang(code: Any) -> contextvars.Token:
    return LANG.set(lang_of(code))


def t(text: str, lang: Optional[str] = None, **kw: Any) -> str:
    """``text`` (German) in the current language, then ``.format(**kw)`` when keywords are given."""
    if (lang or current()) == "en":
        text = en_dict().get(text, text)
    text = text.format(**kw) if kw else text
    if "€" in text:                                      # 0.79.0: Home Assistant's currency
        from . import location
        sym = location.currency_symbol()
        if sym != "€":
            text = text.replace("€", sym)
    return text


def N_(text: str) -> str:
    """Marks a German text for translation where it is defined (a table); :func:`t` translates it
    where it is used.  The text test finds ``N_("…")`` like ``t("…")``."""
    return text


def num(v: Any, digits: int = 1, lang: Optional[str] = None) -> str:
    """A number for a text: decimal comma in German, point in English; "−" for negatives."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "–"
    if not math.isfinite(x):
        return "–"
    s = f"{x:.{digits}f}"
    if (lang or current()) == "de":
        s = s.replace(".", ",")
    return s.replace("-", "−") if s.startswith("-") else s


def dec(s: Any, lang: Optional[str] = None) -> str:
    """An already formatted number (``format(v, "+.2f")``, ``f"{v:g}"``) with the language's decimal mark."""
    s = str(s)
    return s.replace(".", ",") if (lang or current()) == "de" else s


# -- system language -----------------------------------------------------------------------
def _state_path() -> Optional[str]:
    try:
        from . import config
        return os.path.join(str(config.DATA_DIR), STATE_FILE)
    except Exception:                                    # noqa: BLE001
        return None


def _read_saved() -> Optional[str]:
    path = _state_path()
    try:
        with open(path, encoding="utf-8") as fh:      # type: ignore[arg-type]
            return lang_of(json.load(fh).get("language"))
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _save(code: str) -> None:
    path = _state_path()
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"language": code}, fh)
    except OSError:
        pass


def set_system_language(code: Any) -> str:
    """Set the system language (from Home Assistant's config, or a test)."""
    lang = lang_of(code)
    with _LOCK:
        changed = _SYSTEM["lang"] != lang
        _SYSTEM.update(lang=lang, t=time.time(), raw=code)
    if changed:
        _save(lang)
    return lang


def system_language(ha: Any = None, refresh: bool = False) -> str:
    """Home Assistant's language ("de" or "en"); asked at most hourly, last known value kept."""
    with _LOCK:
        lang, age = _SYSTEM["lang"], time.time() - float(_SYSTEM["t"] or 0.0)
    if lang is not None and age < SYSTEM_TTL_S and not refresh:
        return lang
    if lang is None:
        lang = _read_saved()
        if lang is not None:
            with _LOCK:
                _SYSTEM["lang"] = lang
    code = _ask_ha(ha)
    if code is not None:
        return set_system_language(code)
    with _LOCK:
        _SYSTEM["t"] = time.time()                       # try again in an hour
        if _SYSTEM["lang"] is None:
            _SYSTEM["lang"] = lang or DEFAULT
        return _SYSTEM["lang"]


def _ask_ha(ha: Any) -> Optional[str]:
    if os.environ.get("FLOORTWIN_NO_HA_LANGUAGE"):
        return None
    try:
        if ha is None:
            if not (os.environ.get("SUPERVISOR_TOKEN") or os.environ.get("HASS_TOKEN")):
                return None
            from .ha import HAClient
            token = os.environ.get("SUPERVISOR_TOKEN")
            ha = HAClient("http://supervisor/core", token, timeout=5.0) if token else HAClient(
                os.environ.get("HASS_URL", "http://localhost:8123"), os.environ.get("HASS_TOKEN", ""), timeout=5.0)
        cfg = ha.get_config() if hasattr(ha, "get_config") else None
        if isinstance(cfg, dict):
            from . import location
            location.apply(cfg)                          # 0.79.0: time zone, longitude, currency
        return (cfg or {}).get("language") if isinstance(cfg, dict) else None
    except Exception:                                    # noqa: BLE001
        LOGGER.debug("Home Assistant language unavailable", exc_info=True)
        return None


def reset() -> None:
    """Tests: forget the system language and the loaded texts."""
    global _EN
    with _LOCK:
        _SYSTEM.update(lang=None, t=0.0)
    _EN = None
