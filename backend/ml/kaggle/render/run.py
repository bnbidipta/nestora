"""
Kaggle job (free GPU), the batch path for photoreal pictures: turns each house's street-view snapshot (guide.png,
taken by the browser from the app's 3D model) into a photo of the SAME house by reference-image editing.
The prompt comes from the backend (prompt.txt, written by scripts/render_batch.py). Results:
/kaggle/working/<house_id>/<house_id>_photo.jpg.
Model: FLUX.2 [klein] 4B (Apache-2.0), fp16 on one T4 (picked in a bake-off against SDXL canny/depth and
Z-Image-Turbo, which does not fit a T4). A photo is kept only if the building's outline stays where the exact depth map
(depth.png, same camera) puts it and the snapshot's edges survive; otherwise the next seed is tried.
"""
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


for house in sorted(d for d in glob.glob(os.path.join(DATA, "nest_*")) if os.path.isdir(d)):
    hid = os.path.basename(house)
    os.makedirs(os.path.join(OUT, hid), exist_ok=True)
    guide = Image.open(os.path.join(house, "guide.png")).convert("RGB").resize((W, H))
    dp = os.path.join(house, "depth.png")
    depth = Image.open(dp).resize((W, H)) if os.path.exists(dp) else None
    prompt = KEEP + open(os.path.join(house, "prompt.txt"), encoding="utf-8").read()
    e = edges(guide)
    best = None
    for seed in (7, 11, 23):
        t = time.time()
        out = pipe(prompt=prompt, image=guide, height=H, width=W, num_inference_steps=4,
                   generator=torch.Generator("cuda").manual_seed(seed)).images[0]
        shape, rim = kept_shape(e, out), (outline_kept(depth, out) if depth else 1.0)
        print(f"{hid} seed {seed}: shape {shape:.2f} outline {rim:.2f} in {time.time() - t:.0f}s", flush=True)
        ok = shape >= 0.8 and rim >= 0.9  # bake-off: klein 0.91+/0.97+, the same photo shifted 60 px 0.63-0.75 outline
        if ok and (best is None or shape + rim > best[0]):
            best = (shape + rim, out)
        if shape >= 0.88 and rim >= 0.95:
            break
    if best:  # none passed: the photo isn't the designed house; the app keeps showing the 3D view
        best[1].save(os.path.join(OUT, hid, f"{hid}_photo.jpg"), quality=90)
print(f"all done in {time.time() - t0:.0f}s")
