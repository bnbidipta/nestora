"""
Re-run the style-LoRA quality gate with the model each LoRA was trained on (FLUX.2 klein base 4B, 28 steps) instead of
the 4-step renderer, to see whether failed styles fail because of the train/render model mismatch. No retraining: the
trained weights are attached. Usage: python scripts/gate_on_base.py farmhouse georgian
Results: ../nestora-lora-out/<style>/base_gate/metrics.json. Runs on its own kernel, so it can share the GPU quota
with train_all_loras.py (Kaggle allows 2 sessions at once).
"""
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from train_all_loras import DATA, KERNEL, OUT, PARENT, kaggle  # noqa: E402

KID = "bnbidipta/nestora-style-gate"


HOUSES = os.path.join(PARENT, "temp", "style-houses2")  # from scripts/style_test_houses.py + the dev-bake page
TWINS = os.path.join(os.path.dirname(KERNEL), "..", "..", "..", "frontend", "public", "_style_twins.json")


def gate(style, own_house=False):
    """own_house: judge on the style's own test house with the normal 4-step renderer, instead of the 3 bake-off houses
    on the base model."""
    res = os.path.join(OUT, style, "own_house_gate" if own_house else "base_gate")
    if os.path.exists(os.path.join(res, "metrics.json")):
        return "already done"
    d = os.path.join(PARENT, "temp", f"gate-{style}")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    for f in ("style_head.npz", "style.txt"):
        shutil.copy(os.path.join(DATA, style, f), d)
    shutil.copy(os.path.join(OUT, style, f"{style}.safetensors"), d)
    if own_house:
        shutil.copytree(os.path.join(HOUSES, f"house_{style}"), os.path.join(d, f"house_{style}"))
        from backend.app.services import photo  # the photo prompt production would use for this house
        look_ = json.load(open(TWINS, encoding="utf-8"))[f"house_{style}"]["metadata"]["look"]
        open(os.path.join(d, f"house_{style}", "prompt.txt"), "w", encoding="utf-8").write(photo.prompt_for(look_))
        for img in sorted(os.listdir(os.path.join(DATA, style, "img")))[:4]:  # the judge's calibration photos
            if img.endswith(".jpg"):
                os.makedirs(os.path.join(d, "img"), exist_ok=True)
                shutil.copy(os.path.join(DATA, style, "img", img), os.path.join(d, "img", img))
    else:
        open(os.path.join(d, "render.txt"), "w").write("black-forest-labs/FLUX.2-klein-base-4B")
    slug = f"bnbidipta/nestora-gate-{style.replace('_', '-')}"
    json.dump({"title": slug.split("/")[1], "id": slug, "licenses": [{"name": "other"}]},
              open(os.path.join(d, "dataset-metadata.json"), "w"))
    if "ready" in kaggle("datasets", "status", slug, check=False):
        kaggle("datasets", "version", "-p", d, "-m", "refresh", "-r", "zip")
    else:
        kaggle("datasets", "create", "-p", d, "-r", "zip")
    while "ready" not in kaggle("datasets", "status", slug, check=False):
        time.sleep(30)
    k = os.path.join(PARENT, "temp", "gate-kernel")
    shutil.rmtree(k, ignore_errors=True)
    shutil.copytree(KERNEL, k)
    meta = json.load(open(os.path.join(k, "kernel-metadata.json")))
    meta.update(id=KID, title="nestora-style-gate", dataset_sources=[slug] if own_house else [slug, "bnbidipta/nestora-bakeoff"])
    json.dump(meta, open(os.path.join(k, "kernel-metadata.json"), "w"))
    while "batch GPU session" in (msg := kaggle("kernels", "push", "-p", k, check=False)) or "error" in msg.lower():
        print(f"{style}: push refused, retrying in 10 min: {msg.strip()[-200:]}", flush=True)
        time.sleep(600)
    time.sleep(60)
    while True:
        s = kaggle("kernels", "status", KID, check=False).lower()
        if "status" in s and any(w in s for w in ("complete", "kernelworkerstatus.error", "cancel")):
            break
        time.sleep(120)
    os.makedirs(res, exist_ok=True)
    kaggle("kernels", "output", KID, "-p", res, "--file-pattern", r"metrics.json|.*jpg|.*log", check=False)
    for f in os.listdir(res):  # keep the verdict and samples; the weights are already one folder up
        if f.endswith(".safetensors") or f in ("hfcache", "lora"):
            shutil.rmtree(os.path.join(res, f), ignore_errors=True) if os.path.isdir(os.path.join(res, f)) else os.remove(os.path.join(res, f))
    return s.strip().splitlines()[-1]


if __name__ == "__main__":
    own = "--own-house" in sys.argv
    for st in [a for a in sys.argv[1:] if not a.startswith("--")]:
        try:
            print(f"{st}: {gate(st, own)}", flush=True)
        except Exception as e:  # flaky upload: carry on with the next style, re-run picks this one up
            print(f"{st}: failed ({str(e)[-200:]})", flush=True)
