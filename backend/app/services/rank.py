"""
Ranker (Generator C1): fixed brief-fit and quality terms plus learned layout-preference weights.
Each keep/discard in the 4-at-a-time loop is a preference label; weights move toward what the user keeps.
ponytail: online linear preference model (perceptron-style); swap for a trained model once pilot labels exist.
"""
import json
import math
import os
from functools import cache
from typing import Any, Dict, List

from backend.app.models.brief import Brief
from backend.app.services import critic, generator

FEATURES = ("living_share", "bedroom_size", "outside_wall_share", "open_plan", "kitchen_front", "bedrooms_front",
            "stair_left", "proportion", "terrace_share", "storeys")
LR = 0.6


def features(c: Dict[str, Any]) -> Dict[str, float]:
    rooms = c["layout"]["rooms"]
    area = sum(r["w"] * r["d"] for r in rooms) or 1.0
    beds = [r for r in rooms if r["type"].startswith("bedroom")]
    asp = [1 - min(abs(math.log(max(r["w"], r["d"]) / min(r["w"], r["d"]))) / math.log(3), 1) for r in rooms if r["type"] not in ("passage", "utility", "stair")]
    cap = c["envelope"]["area_m2"] * c["floors"]
    return {
        "living_share": sum(r["w"] * r["d"] for r in rooms if r["type"] in ("living", "lounge", "dining")) / area,
        "bedroom_size": (sum(r["w"] * r["d"] for r in beds) / len(beds) / 20) if beds else 0.0,
        "outside_wall_share": sum(1 for r in rooms if r["exterior"]) / len(rooms),
        "open_plan": 1.0 if not any(r["type"] == "dining" for r in rooms) else 0.0,
        "kitchen_front": 1.0 if any(r["type"] == "kitchen" and r["zone"] == "front" for r in rooms) else 0.0,
        "bedrooms_front": (sum(1 for r in beds if r["zone"] == "front") / len(beds)) if beds else 0.0,
        "stair_left": 1.0 if c["layout"]["stair_left"] else 0.0,
        "proportion": sum(asp) / len(asp) if asp else 0.0,
        "terrace_share": max(0.0, 1 - generator.built_up_m2(c["layout"]) / cap) if cap else 0.0,
        "storeys": c["floors"] / 3,
    }


@cache
def _prior() -> Dict[str, Any]:
    with open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "learned", "plan_prior.json"), encoding="utf-8") as f:
        return json.load(f)


def realism(c: Dict[str, Any]) -> float:
    """Learned from ResPlan (backend/ml/train_plan_prior.py): how typical room sizes, proportions and neighbours are, 0..1."""
    from backend.ml.train_plan_prior import realism as score_rooms
    rooms = c["layout"]["rooms"]
    floors = sorted({r["floor"] for r in rooms})
    plate = c["envelope"]["area_m2"]
    total = 0.0
    for f in floors:
        fl = [r for r in rooms if r["floor"] == f]
        s = score_rooms(fl, _prior(), plate, "IN")["score"]
        learned = critic.score(fl)  # transformer trained on a free Kaggle GPU; None if not installed
        total += s if learned is None else (s + learned) / 2  # combined beats either alone on held-out plans
    return total / len(floors) if floors else 0.0


def brief_fit(brief: Brief, c: Dict[str, Any], req: Dict[str, Any] = None) -> Dict[str, float]:
    """0..1 per item, from the same requirements check that decides status (services/requirements.py)."""
    if req is None:
        from backend.app.services import requirements
        req = requirements.check(brief, c)
    items = {i["id"]: i for i in req["requirements"]}
    met = lambda rid: 1.0 if rid not in items or items[rid]["status"] == "met" else 0.0
    beds = items.get("household.bedrooms")
    return {
        "floors": met("household.storeys"),
        "parking": met("household.car_count") * met("household.parking"),
        "bedrooms": min(beds["observed"] / max(beds["requested"], 1), 1.0) if beds else 1.0,
        "study": met("room.study"), "puja": met("room.puja"), "guest": met("room.guest"), "help": met("room.help"),
        "elder_ground": met("elder.ground_bedroom_route"),
    }


def score(brief: Brief, c: Dict[str, Any], prefs: Dict[str, float], tradition_score: float, warnings: int,
          req: Dict[str, Any] = None) -> Dict[str, Any]:
    fit = brief_fit(brief, c, req)
    f = features(c)
    fit_score = 2 * fit["bedrooms"] + fit["floors"] + fit["parking"] + 0.5 * fit["study"] + 0.5 * fit["puja"] + 3 * fit["elder_ground"]
    fit_score += 0.4 * fit["guest"] + 0.4 * fit["help"] + (1.0 * f["terrace_share"] if brief.terrace_garden else 0.0)
    learned = sum(prefs.get(k, 0.0) * f[k] for k in FEATURES)
    real = realism(c)
    total = fit_score + 1.5 * f["proportion"] + 2.0 * real + 1.5 * tradition_score + learned - 0.15 * warnings - 0.2 * len(c["layout"]["dropped"])
    return {"total": round(total, 3), "brief_fit": fit, "features": {k: round(v, 3) for k, v in f.items()},
            "learned": round(learned, 3), "tradition": tradition_score, "realism": round(real, 3)}


def update(prefs: Dict[str, float], kept: List[Dict[str, float]], discarded: List[Dict[str, float]]) -> Dict[str, float]:
    """Moves weights toward the mean features of kept options and away from discarded ones."""
    if not kept or not discarded:
        return prefs
    out = dict(prefs)
    for k in FEATURES:
        pos = sum(f[k] for f in kept) / len(kept)
        neg = sum(f[k] for f in discarded) / len(discarded)
        out[k] = round(max(-3.0, min(3.0, out.get(k, 0.0) + LR * (pos - neg))), 3)
    return out
