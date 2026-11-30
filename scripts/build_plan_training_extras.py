"""
Extra training data for the plan models (backend/ml/kaggle/plans): the pre-solved plan library
(backend/app/data/library/plans.json.gz, all code-compliant) as data/kaggle/nestora-plans/library.jsonl, one plan per
line, rooms as {type, x, y, w, d, floor} in metres. (Judge-rejected template layouts were tried as hard negatives for the
critic, but only ~0.3% fail, so the training job makes subtle defects itself instead.)

    python scripts/build_plan_training_extras.py
"""
import gzip
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "kaggle", "nestora-plans")
# room id or generator type -> the plan models' room types
ALIAS = {"bedroom_elder": "bedroom", "bedroom_guest": "bedroom", "help": "bedroom", "help_room": "bedroom", "lounge": "living",
         "laundry": "utility", "toilet_master": "toilet", "toilet_common": "toilet", "toilet_elder": "toilet"}
TYPES = {"living", "kitchen", "dining", "bedroom", "bedroom_master", "toilet", "stair", "passage", "balcony", "store", "porch",
         "puja", "study", "utility", "entrance", "lift"}


def kind(rid: str) -> str:
    t = re.sub(r"^rental_", "", rid)
    t = ALIAS.get(t, t)
    t = re.sub(r"_\d+$", "", t)
    t = ALIAS.get(t, t)
    return t if t in TYPES else "other"


def library():
    with gzip.open(os.path.join(ROOT, "backend", "app", "data", "library", "plans.json.gz"), "rt", encoding="utf-8") as f:
        plans = json.load(f)["plans"]
    n = 0
    with open(os.path.join(OUT, "library.jsonl"), "w", encoding="utf-8") as out:
        for entries in plans.values():
            for e in entries:
                rooms = [{"type": kind(rid), "floor": fl, "x": x, "y": y, "w": w, "d": d} for rid, fl, x, y, w, d, _ in e["rooms"] if w > 0 and d > 0]
                out.write(json.dumps({"rooms": rooms}) + "\n")
                n += 1
    print("library floors-plans:", n)


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    library()
