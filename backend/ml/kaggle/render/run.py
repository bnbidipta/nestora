"""
Kaggle job (free GPU), the batch path for photoreal pictures: turns each house's street-view snapshot (guide.png,
taken by the browser from the app's 3D model) into a photo of the SAME house by reference-image editing.
The prompt comes from the backend (prompt.txt, written by scripts/render_batch.py). Results:
/kaggle/working/<house_id>/<house_id>_photo.jpg.
Model: FLUX.2 [klein] 4B (Apache-2.0), fp16 on one T4 (picked in a bake-off against SDXL canny/depth and
Z-Image-Turbo, which does not fit a T4). A photo is kept only if the building's outline stays where the exact depth map
(depth.png, same camera) puts it and the snapshot's edges survive. Three seeds (the first try and two re-renders) are
made; then an open vision model (Qwen2.5-VL 7B, after FLUX is freed) counts the windows and doors on the front wall of
the snapshot and of each photo, and the first photo whose counts match is kept. None match: no photo, and
<house_id>_rejected.json says why, so the app shows the 3D view and the batch doesn't retry every night.
"""
import gc
import random
import json
import re
import glob
import os
import subprocess
import time

subprocess.run(["pip", "install", "-q", "-U", "git+https://github.com/huggingface/diffusers", "accelerate", "transformers"], check=False)
import cv2  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402
from diffusers import Flux2KleinPipeline  # noqa: E402
from PIL import Image  # noqa: E402

_found = glob.glob("/kaggle/input/**/negative.txt", recursive=True)  # the mount path differs between Kaggle versions
if not _found:
    raise SystemExit("dataset not found; /kaggle/input has: " + str(glob.glob("/kaggle/input/**", recursive=True)[:30]))
DATA, OUT = os.path.dirname(_found[0]), "/kaggle/working"
Image.MAX_IMAGE_PIXELS = 2048 * 2048
W, H = 1344, 768
KEEP = ("Turn this 3D render into a real photograph of the same house. Keep the building exactly as it is: the same "
        "walls, the same windows and doors in the same places and sizes, no new windows or doors, the same roof, floors, "
        "balconies, gate and boundary wall. Only change materials, light and surroundings to look real. ")

t0 = time.time()
pipe = Flux2KleinPipeline.from_pretrained("black-forest-labs/FLUX.2-klein-4B", torch_dtype=torch.float16,
                                          device_map="balanced")  # spread over Kaggle's two T4s, as in the bake-off
print(f"model ready in {time.time() - t0:.0f}s", flush=True)


def edges(img):
    return cv2.Canny(cv2.cvtColor(np.array(img), cv2.COLOR_RGB2GRAY), 80, 160)


def kept_shape(src, out_img):
    """Share of the snapshot's edges (walls, windows, roof lines) the photo still has within 4 px."""
    o = cv2.dilate(edges(out_img), np.ones((9, 9), np.uint8))
    s = src > 0
    return float((o[s] > 0).mean()) if s.any() else 0.0


def outline_kept(depth, out_img):
    """Share of the building outline (edge of the depth mask) the photo has an edge near (6 px): catches a house that
    grew, shrank or moved, which plants and texture can't fake."""
    m = (np.array(depth.convert("L")) > 40).astype(np.uint8)
    rim = cv2.morphologyEx(m, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)) > 0
    o = cv2.dilate(edges(out_img), np.ones((13, 13), np.uint8)) > 0
    return float(o[rim].mean()) if rim.any() else 1.0


jobs = []
for house in sorted(d for d in glob.glob(os.path.join(DATA, "nest_*")) if os.path.isdir(d)):
    hid = os.path.basename(house)
    os.makedirs(os.path.join(OUT, hid), exist_ok=True)
    guide = Image.open(os.path.join(house, "guide.png")).convert("RGB").resize((W, H))
    dp = os.path.join(house, "depth.png")
    depth = Image.open(dp).resize((W, H)) if os.path.exists(dp) else None
    prompt = KEEP + open(os.path.join(house, "prompt.txt"), encoding="utf-8").read()
    e = edges(guide)
    cands = []
    for seed in random.sample(range(10 ** 6), 3):  # fresh seeds each run, so "Try again" really tries again
        t = time.time()
        out = pipe(prompt=prompt, image=guide, height=H, width=W, num_inference_steps=4,
                   generator=torch.Generator("cuda").manual_seed(seed)).images[0]
        shape, rim = kept_shape(e, out), (outline_kept(depth, out) if depth else 1.0)
        print(f"{hid} seed {seed}: shape {shape:.2f} outline {rim:.2f} in {time.time() - t:.0f}s", flush=True)
        if shape >= 0.8 and rim >= 0.9:  # bake-off: klein 0.91+/0.97+, the same photo shifted 60 px 0.63-0.75 outline
            cands.append((shape + rim, seed, out))
    jobs.append((hid, guide, sorted(cands, key=lambda c: -c[0])))

# ---- window and door count check: FLUX out, the vision model in (both don't fit the two T4s at once) ----
del pipe
gc.collect()
torch.cuda.empty_cache()
from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration  # noqa: E402
VLM = "Qwen/Qwen2.5-VL-7B-Instruct"
vlm = Qwen2_5_VLForConditionalGeneration.from_pretrained(VLM, torch_dtype=torch.float16, device_map="auto").eval()
vproc = AutoProcessor.from_pretrained(VLM, min_pixels=256 * 28 * 28, max_pixels=768 * 28 * 28)


def counts(img):
    """(windows, doors) on the front wall, as the same model counts them in the snapshot and in the photo."""
    q = ("Count the windows and the doors you can see on the front wall of the house (not the gate or the compound "
         "wall). Answer as: windows=<number> doors=<number>")
    msgs = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": q}]}]
    x = vproc(text=[vproc.apply_chat_template(msgs, add_generation_prompt=True)], images=[img], return_tensors="pt").to(vlm.device)
    with torch.no_grad():
        a = vproc.batch_decode(vlm.generate(**x, max_new_tokens=30, do_sample=False)[:, x["input_ids"].shape[1]:], skip_special_tokens=True)[0]
    w, d = re.search(r"windows\s*=\s*(\d+)", a), re.search(r"doors\s*=\s*(\d+)", a)
    return (int(w.group(1)) if w else None, int(d.group(1)) if d else None)


for hid, guide, cands in jobs:
    want = counts(guide)
    seen = []
    for _, seed, out in cands:
        got = counts(out)
        seen.append({"seed": seed, "windows": got[0], "doors": got[1]})
        out.save(os.path.join(OUT, hid, f"{hid}_try{seed}.jpg"), quality=80)  # kept for review of a rejected photo
        print(f"{hid} seed {seed}: windows/doors {got} vs design {want}", flush=True)
        if None not in want and got == want:
            out.save(os.path.join(OUT, hid, f"{hid}_photo.jpg"), quality=90)
            break
    else:
        why = ("every try changed the building's outline" if not cands else
               f"every try showed a different number of windows or doors than the design ({want[0]} windows, {want[1]} doors)")
        json.dump({"why": why, "design": want, "tries": seen}, open(os.path.join(OUT, hid, f"{hid}_rejected.json"), "w"))
print(f"all done in {time.time() - t0:.0f}s")
