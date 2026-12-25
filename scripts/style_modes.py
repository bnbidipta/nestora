"""
Runs the reference-photo alternative to the plain style LoRA through the same gate, for every style, on Kaggle's free GPUs:
  ref   no training: two of the style's photos go to the renderer as extra reference images beside the 3D snapshot
Same houses, prompts and judges as the LoRA gate (backend/ml/kaggle/lora/train.py, MODE). Results:
../nestora-lora-out/<style>/<mode>/metrics.json, then `python scripts/style_modes.py report` writes the comparison.

  python scripts/style_modes.py ref          # all styles, one Kaggle run each (about 10 min)
  python scripts/style_modes.py report
ponytail: one kernel per mode, styles in turn; a run Kaggle refuses (GPU quota) waits and retries, like train_all_loras.
"""
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from train_all_loras import DATA, KERNEL, OUT, PARENT, ROOT, kaggle, styles  # noqa: E402


def run(style, mode):
    res = os.path.join(OUT, style, mode)
    if os.path.exists(os.path.join(res, "metrics.json")):
        return "already done"
    slug = json.load(open(os.path.join(DATA, style, "dataset-metadata.json")))["id"]
    k = os.path.join(PARENT, "temp", f"style-{mode}-kernel")
    shutil.rmtree(k, ignore_errors=True)
    shutil.copytree(KERNEL, k)
    src = open(os.path.join(k, "train.py"), encoding="utf-8").read()
    a = 'MODE = open(_mp).read().strip() if os.path.exists(_mp) else "lora"'
    assert a in src, "train.py MODE line changed"
    open(os.path.join(k, "train.py"), "w", encoding="utf-8").write(src.replace(a, f'MODE = "{mode}"'))
    meta = json.load(open(os.path.join(k, "kernel-metadata.json")))
    kid = f"bnbidipta/nestora-style-{mode}"
    meta.update(id=kid, title=f"nestora-style-{mode}", dataset_sources=[slug, "bnbidipta/nestora-bakeoff"])
    json.dump(meta, open(os.path.join(k, "kernel-metadata.json"), "w"))
    while "batch GPU session" in (msg := kaggle("kernels", "push", "-p", k, check=False)) or "error" in msg.lower():
        print(f"{style}/{mode}: push refused, retrying in 10 min: {msg.strip()[-160:]}", flush=True)
        time.sleep(600)
    time.sleep(60)
    while True:
        s = kaggle("kernels", "status", kid, check=False).lower()
        if "status" in s and any(w in s for w in ("complete", "kernelworkerstatus.error", "cancel")):
            break
        time.sleep(120)
    os.makedirs(res, exist_ok=True)
    kaggle("kernels", "output", kid, "-p", res, "--file-pattern", r"metrics.json|.*jpg|.*log|.*safetensors", check=False)
    for f in ("hfcache", "lora", "pairs"):
        shutil.rmtree(os.path.join(res, f), ignore_errors=True)
    return s.strip().splitlines()[-1]


def best(m):
    sc = (m or {}).get("scales") or {}
    v = max(sc.values(), key=lambda x: x["style_lift"], default=None)
    return v and {"pass": bool(m.get("gate_pass")), "lift": v["style_lift"], "vlm": v.get("vlm_lift"), "openings": v.get("openings_kept")}


def report():
    rows, wins = [], {"lora": 0, "ref": 0}
    for s in sorted(x for x in os.listdir(OUT) if os.path.isdir(os.path.join(OUT, x)) and not x.startswith("_")):
        r = {}
        for mode, p in (("lora", os.path.join(OUT, s, "metrics.json")), ("ref", os.path.join(OUT, s, "ref", "metrics.json"))):
            r[mode] = best(json.load(open(p))) if os.path.exists(p) else None
        for mode in wins:
            wins[mode] += bool(r[mode] and r[mode]["pass"])
        f = lambda v: "-" if not v else f"{'pass' if v['pass'] else 'fail'} {v['lift']:+.2f}/{(v['vlm'] or 0):+.2f}{'' if v['openings'] else ' (windows changed)'}"
        rows.append(f"| {s} | {f(r['lora'])} | {f(r['ref'])} |")
    doc = ["# Style: plain LoRA vs reference photos", "",
           "Same gate for both: SigLIP style lift / vision-model lift over the plain render, building and windows kept.",
           "Reference photos change the windows, which the live photo step repairs (exact window mask + LaMa), so their",
           "lift is the number to compare. An edit LoRA (trained on flattened photo -> photo) was tried on Georgian:",
           "110 min of training, no lift; dropped.", "",
           f"Passing styles: LoRA {wins['lora']}, reference photos {wins['ref']}.", "",
           "| Style | LoRA | Reference photos |", "|---|---|---|", *rows, ""]
    open(os.path.join(ROOT, "docs", "data", "style_modes.md"), "w", encoding="utf-8").write("\n".join(doc))
    print("\n".join(doc))


if __name__ == "__main__":
    if sys.argv[1] == "report":
        report()
    else:
        for s in styles():
            if os.path.exists(os.path.join(DATA, s, "dataset-metadata.json")):
                print(f"{s}/{sys.argv[1]}: {run(s, sys.argv[1])}", flush=True)
