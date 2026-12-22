"""Installation assistant: first model parameters from house data (0.19.0).

The nightly fit refines the parameters from the measurements; these formulas
give a plausible start so FloorTwin controls sensibly from the first day.
Checked against the owner's fitted house (170 m², parquet, timber frame with
screed, 5 kW at NAT −12 °C): Cs and R within 1–6 %, U and Cr within ~10 %.

* U  = heat load / (design indoor temperature − NAT) × ``U_FACTOR``
  (a heat load calculation contains safety margins, a design air change and no
  sun or internal gains – real houses lose about 20 % less);
* Cs = 0.556 · floor area · screed thickness  (2000 kg/m³ · 1.0 kJ/(kg·K) / 3600);
* R  = 1 / (h · floor area), h = surface heat transfer through the covering;
* Cr = heated area × construction factor (all mass coupled to the room air:
  plasterboard, inner walls, furniture, the upper screed layer …);
* gfp = fireplace output × 0.7;
* gpv from the glazing, the PV on both sides of the roof and the season (0.104.0, :mod:`floortwin.solar`);
  without the PV size the plain glazing value;
* q0 = 0, s0 = 0, eta = 1 (fitted later).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Dict, List, Optional

import numpy as np

from . import config
from . import model as tn
from . import solar, sunestimate
from .i18n import N_

U_FACTOR = 0.8
SCREED_KWH_PER_M3K = 2000.0 * 1.0 / 3600.0          # 0.556 kWh/(m³·K)
COVERINGS = {N_("Fliesen / Stein"): 10.8, N_("Vinyl / Laminat"): 8.0, N_("Parkett"): 7.0, N_("Teppich"): 5.0}   # W/(m²·K)
CONSTRUCTION = {N_("Holzständer / Leichtbau mit Estrich"): 0.17, N_("gemischt"): 0.20, N_("massiv (Ziegel, Beton)"): 0.24}
GLAZING = {N_("wenig"): 0.3, N_("mittel"): 0.6, N_("viel (große Südfenster)"): 1.0}
FIREPLACE_SHARE = 0.7
PV_OPTIONS = ("pv_south_kwp", "pv_north_kwp")           # saved as options too


@dataclass
class HouseData:
    heat_load_kw: float = 6.0          # heat load from the heat load calculation
    nat_c: float = -12.0               # standard outdoor temperature (NAT)
    design_indoor_c: float = 20.0      # indoor temperature of the heat load calculation
    heated_area_m2: float = 150.0
    floor_area_m2: float = 130.0       # area with underfloor heating
    screed_cm: float = 6.5
    covering: str = "Parkett"
    construction: str = "gemischt"
    hp_kw: float = 8.0                 # nominal heat output of the heat pump
    flow_lpm: float = 13.0
    fireplace_kw: float = 0.0          # 0 = no fireplace
    glazing: str = "mittel"
    pv_south_kwp: float = 0.0          # PV on roofs to the south, east and west; both 0 = no PV or unknown
    pv_north_kwp: float = 0.0          # PV on roofs to the north: little in winter, much in summer


def estimate(h: HouseData, doy: Optional[float] = None) -> Dict[str, float]:
    """Model parameters (option names without the ``two_node_`` prefix); ``doy``: day of the year, today."""
    glazing = GLAZING.get(h.glazing, 0.6)
    if solar.estimated():                 # 0.106.0: the sun is computed on the windows themselves
        gpv: Optional[float] = glazing * solar.APERTURE_M2 / sunestimate.WINDOW_M2
    else:
        gpv = solar.gpv_start(glazing, h.pv_south_kwp, h.pv_north_kwp, doy)
    dt = max(1.0, h.design_indoor_c - h.nat_c)
    floor = max(1.0, h.floor_area_m2)
    hcov = COVERINGS.get(h.covering, 7.0)
    return {
        "u": round(max(0.01, h.heat_load_kw) / dt * U_FACTOR, 4),
        "cs": round(SCREED_KWH_PER_M3K * floor * max(0.01, h.screed_cm) / 100.0, 3),
        "r": round(1.0 / (hcov * floor / 1000.0), 4),
        "cr": round(max(1.0, h.heated_area_m2) * CONSTRUCTION.get(h.construction, 0.20), 2),
        "gpv": round(glazing if gpv is None else gpv, 3),
        "bl": 0.4,
        "gfp": round(max(0.0, h.fireplace_kw) * FIREPLACE_SHARE, 2),
        "q0": 0.0, "s0": 0.0, "eta": 1.0,
        "flow_lpm": round(max(1.0, h.flow_lpm), 1),
        "p_max_kw": round(max(1.0, h.hp_kw), 1),
    }


def to_options(params: Dict[str, float]) -> Dict[str, float]:
    return {f"two_node_{k}": v for k, v in params.items()}


def to_model(params: Dict[str, float]) -> tn.TwoNodeParams:
    return tn.TwoNodeParams(cr=params["cr"], cs=params["cs"], r=params["r"], u=params["u"], gpv=params["gpv"],
                            bl=params["bl"], gfp=params["gfp"], q0=params["q0"], s0=params["s0"],
                            eta=params["eta"], flow_lpm=params["flow_lpm"], p_max=params["p_max_kw"])


def checks(p: tn.TwoNodeParams, h: HouseData) -> List[Dict[str, str]]:
    """Plausibility of the result (time constants, heat load per area, supply at NAT)."""
    tau_s = p.cs * p.r
    tau_b = p.cr / p.u
    w_m2 = 1000.0 * p.u / U_FACTOR * max(1.0, h.design_indoor_c - h.nat_c) / max(1.0, h.heated_area_m2)
    ss = tn.steady_state(p, h.design_indoor_c, h.nat_c, p.q0)
    out = [
        {"Prüfung": N_("Zeitkonstante Estrich (Cs·R)"), "Wert": f"{tau_s:.1f} h", "üblich": "2–8 h",
         "ok": "✓" if 2 <= tau_s <= 8 else "⚠"},
        {"Prüfung": N_("Zeitkonstante Gebäude (Cr/U)"), "Wert": f"{tau_b:.0f} h", "üblich": "40–400 h",
         "ok": "✓" if 40 <= tau_b <= 400 else "⚠"},
        {"Prüfung": N_("Heizlast je m²"), "Wert": f"{w_m2:.0f} W/m²", "üblich": "15–80 W/m²",
         "ok": "✓" if 15 <= w_m2 <= 80 else "⚠"},
        {"Prüfung": N_("Vorlauf bei NAT"), "Wert": f"{ss['outlet']:.1f} °C", "üblich": "25–40 °C",
         "ok": "✓" if 25 <= ss["outlet"] <= 40 else "⚠"},
        {"Prüfung": N_("Heizleistung bei NAT vs. WP"), "Wert": f"{ss['power_kw']:.1f} / {p.p_max:.1f} kW",
         "üblich": N_("WP ≥ Heizlast"), "ok": "✓" if ss["power_kw"] <= p.p_max else "⚠"},
    ]
    return out


def heating_curve(p: tn.TwoNodeParams, target: float, outdoor=None) -> Dict[str, list]:
    outdoor = list(np.arange(-15.0, 16.0, 1.0)) if outdoor is None else list(outdoor)
    sup, load = [], []
    for ta in outdoor:
        ss = tn.steady_state(p, target, ta, p.q0)
        load.append(max(0.0, ss["power_kw"]))
        sup.append(ss["outlet"] if ss["power_kw"] > 0 else None)
    return {"outdoor": outdoor, "supply": sup, "load_kw": load}


def step_room(p: tn.TwoNodeParams, hours: float = 24.0) -> Dict[str, list]:
    """Room temperature change after +2 K supply (from steady state at 0 °C)."""
    d = tn.step_response(p, 2.0, ta=0.0, hours=hours)
    return {"hours": [(k + 1) * tn.STEP_H for k in range(len(d))], "room_k": [float(v) for v in d]}


def house_defaults() -> Dict[str, object]:
    """Start values of the form; the PV size as saved last time."""
    return dict(asdict(HouseData()), **{k: float(getattr(config, k.upper(), 0.0) or 0.0) for k in PV_OPTIONS})
