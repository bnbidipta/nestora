"""
Train a style LoRA for every style with enough confident photos, one Kaggle GPU run at a time (free T4s).
Per style: scripts/lora_dataset.py -> private Kaggle dataset -> push backend/ml/kaggle/lora with it attached ->
wait -> download the weights, metrics and samples to ../nestora-lora-out/<style>/. Styles already downloaded are skipped,
so the script can be re-run after an interruption.
Needs KAGGLE_API_TOKEN (or ~/.kaggle/access_token).
"""
import collections
import glob
import json
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT = os.path.dirname(ROOT)
DATA = os.path.join(PARENT, "nestora-lora-data")
OUT = os.path.join(PARENT, "nestora-lora-out")
KERNEL = os.path.join(ROOT, "backend", "ml", "kaggle", "lora")
WORK = os.path.join(PARENT, "temp", "lora-kernel")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from lora_dataset import MIN_CONF, MIN_PHOTOS, PHOTOS  # noqa: E402


def kaggle(*args, check=True):
    cmd = [sys.executable, "-c", "from kaggle.cli import main; import sys; sys.argv=['kaggle']+sys.argv[1:]; main()", *args]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        raise RuntimeError(f"kaggle {' '.join(args)}: {r.stdout}{r.stderr}")
    return r.stdout + r.stderr


def styles():
    c = collections.Counter(l.get("style") for l in map(json.loads, open(os.path.join(PHOTOS, "labels.jsonl"), encoding="utf-8"))
                            if l.get("house") and l.get("style") and (l.get("confidence") or 0) >= MIN_CONF)
    return [s for s, n in c.most_common() if n >= MIN_PHOTOS]


def collect(kernel):
    """Wait for a run already on Kaggle (e.g. started by an earlier copy of this script) and keep its result."""
    while any(w in kaggle("kernels", "status", kernel, check=False).lower() for w in ("running", "queued")):
        time.sleep(120)
    tmp = os.path.join(PARENT, "temp", "lora-output")
    shutil.rmtree(tmp, ignore_errors=True)
    kaggle("kernels", "output", kernel, "-p", tmp, check=False)
    for f in glob.glob(os.path.join(tmp, "*.safetensors")):
        o = os.path.join(OUT, os.path.basename(f)[:-len(".safetensors")])
        if not os.path.exists(o):
            shutil.copytree(tmp, o)


def run(style):
    if os.path.exists(os.path.join(OUT, style, f"{style}.safetensors")):
        return "already trained"
    d = os.path.join(DATA, style)
    if subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "lora_dataset.py"), style]).returncode:
        return "too few usable photos"
    slug = json.load(open(os.path.join(d, "dataset-metadata.json")))["id"]
    if "ready" in kaggle("datasets", "status", slug, check=False):
        kaggle("datasets", "version", "-p", d, "-m", "refresh", "-r", "zip")
    else:
        kaggle("datasets", "create", "-p", d, "-r", "zip")  # private by default
    while "ready" not in kaggle("datasets", "status", slug, check=False):
        time.sleep(30)
    shutil.rmtree(WORK, ignore_errors=True)
    shutil.copytree(KERNEL, WORK)
    meta = json.load(open(os.path.join(WORK, "kernel-metadata.json")))
    meta["dataset_sources"] = [slug, "bnbidipta/nestora-bakeoff"]  # no weights attached: train, then gate
    json.dump(meta, open(os.path.join(WORK, "kernel-metadata.json"), "w"))
    while "batch GPU session" in (msg := kaggle("kernels", "push", "-p", WORK, check=False)) or "error" in msg.lower():
        print(f"{style}: push refused, retrying in 10 min: {msg.strip()[-200:]}", flush=True)
        time.sleep(600)
    time.sleep(60)
    while True:
        s = kaggle("kernels", "status", meta["id"], check=False).lower()
        if "status" in s and any(w in s for w in ("complete", "kernelworkerstatus.error", "cancel")):
            break
        time.sleep(120)
    o = os.path.join(OUT, style)
    os.makedirs(o, exist_ok=True)
    kaggle("kernels", "output", meta["id"], "-p", o, check=False)
    return s.strip().splitlines()[-1]


def main():
    done = {"goan_portuguese"}  # the pilot, already trained (weights in the nestora-lora-weights dataset)
    tries = collections.Counter()
    collect("bnbidipta/nestora-style-lora")
    # keep passing over the styles: a run that dies (GPU quota used up, Kaggle error) is retried an hour later, so
    # training resumes by itself when the weekly quota resets; a style that fails 5 times is given up
    while todo := [s for s in styles() if s not in done and tries[s] < 5
                   and not os.path.exists(os.path.join(OUT, s, f"{s}.safetensors"))]:
        print("to train:", todo, flush=True)
        for s in todo:
            tries[s] += 1
            try:
                print(f"{s}: {run(s)}", flush=True)
            except Exception as e:  # network, Kaggle API: retry on the next pass
                print(f"{s}: failed ({str(e)[-300:]})", flush=True)
            if not os.path.exists(os.path.join(OUT, s, f"{s}.safetensors")):
                time.sleep(3600)


if __name__ == "__main__":
    main()
