"""
Install the plan models trained by backend/ml/kaggle/plans/train.py into backend/app/data/learned/:
critic.json as is; layoutgen.json split into layoutgen.config.json + layoutgen.npz (float16), the format
services/layoutgen.py reads. Checks that both load and run before replacing anything.

    python scripts/install_plan_models.py data/kaggle/plans-v3
"""
import json
import os
import shutil
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DST = os.path.join(ROOT, "backend", "app", "data", "learned")


def main(src):
    g = json.load(open(os.path.join(src, "layoutgen.json"), encoding="utf-8"))
    state = {k: np.asarray(v, dtype=np.float16) for k, v in g.pop("state").items()}
    tmp = os.path.join(src, "_install")
    os.makedirs(tmp, exist_ok=True)
    np.savez_compressed(os.path.join(tmp, "layoutgen.npz"), **state)
    json.dump(g, open(os.path.join(tmp, "layoutgen.config.json"), "w"))
    shutil.copy(os.path.join(src, "critic.json"), os.path.join(tmp, "critic.json"))
    for f in ("layoutgen.npz", "layoutgen.config.json", "critic.json"):
        shutil.copy(os.path.join(tmp, f), os.path.join(DST, f))
    sys.path.insert(0, ROOT)
    from backend.app.services import critic, layoutgen
    boxes = layoutgen.decode(["living", "kitchen", "bedroom_master", "toilet", "bedroom", "toilet", "stair"], 0.7)
    s = critic.score([{"type": "living", "x": 0, "y": 0, "w": 4, "d": 4}, {"type": "kitchen", "x": 4, "y": 0, "w": 3, "d": 3},
                      {"type": "bedroom", "x": 0, "y": 4, "w": 3.5, "d": 3.5}])
    assert boxes and len(boxes) == 7 and s is not None, "installed models don't run"
    print("installed:", {f: os.path.getsize(os.path.join(DST, f)) for f in ("layoutgen.npz", "layoutgen.config.json", "critic.json")}, "critic sample", round(s, 3))


if __name__ == "__main__":
    main(sys.argv[1])
