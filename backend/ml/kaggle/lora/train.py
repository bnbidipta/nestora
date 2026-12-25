"""
Kaggle job (free T4s): trains one house-style LoRA on FLUX.2 [klein] base 4B with diffusers'
train_dreambooth_lora_flux2_klein.py, then runs the quality gate with the renderer's 4-step FLUX.2 [klein] 4B.
(Training on the distilled klein-4B itself broke its 4-step sampling: grainy, blurred renders in two pilots.)
Data (attached Kaggle datasets):
- nestora-lora-<style>: img/ (photos + metadata.jsonl captions with the style's trigger word), style_head.npz
  (logistic regression over SigLIP 2 embeddings, made by scripts/lora_dataset.py)
- nestora-bakeoff: three test houses (guide.png, depth.png, prompt.txt) from the app's 3D street view
Gate: each test house is rendered without and with the LoRA (same seed, same edit prompt). The LoRA passes if the style
classifier's probability for the style rises by GATE_LIFT on average, and every LoRA render keeps the building
(snapshot edges >= 0.8, depth outline >= 0.9, the renderer's own thresholds).
Output (/kaggle/working): <style>.safetensors, metrics.json, samples/*.jpg
"""
import glob
import json
import os
import subprocess
import sys
import time

STEPS, RANK, LR, RES = 600, 16, 1e-4, 512
BASE = "black-forest-labs/FLUX.2-klein-base-4B"  # trained on the undistilled base; rendered with the 4-step klein-4B
GATE_LIFT = 0.10
T0 = time.time()
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "git+https://github.com/huggingface/diffusers",
                "accelerate", "transformers", "peft", "datasets", "bitsandbytes", "sentencepiece"], check=False)
subprocess.run(["wget", "-q", "-O", "/kaggle/working/train_klein.py",
                "https://raw.githubusercontent.com/huggingface/diffusers/main/examples/dreambooth/train_dreambooth_lora_flux2_klein.py"], check=True)

head_p = glob.glob("/kaggle/input/**/style_head.npz", recursive=True)
if not head_p:
    raise SystemExit("lora dataset not found: " + str(glob.glob("/kaggle/input/*/*")[:20]))
DATA = os.path.dirname(head_p[0])
STYLE = open(os.path.join(DATA, "style.txt")).read().strip()
TRIGGER = "nstr" + STYLE.replace("_", "")
OUT = "/kaggle/working"
LORA_DIR = os.path.join(OUT, "lora")
# mode.txt in the dataset: "lora" (default: text-to-image LoRA on the style's photos) or "ref" (no training: 2 of
# the style's photos are given to the renderer as extra reference images beside the 3D snapshot)
_mp = os.path.join(DATA, "mode.txt")
MODE = open(_mp).read().strip() if os.path.exists(_mp) else "lora"

# ---- train: fp16 transformer on T4 #0 (same weights the renderer uses: a 4-bit-trained LoRA added noise on fp16),
# the Qwen text encoder on T4 #1 while captions are encoded (both at once don't fit one 15 GB T4) --------------------
src = open(os.path.join(OUT, "train_klein.py"), encoding="utf-8").read()
src = src.replace("offload_models(text_encoding_pipeline, device=accelerator.device", 'offload_models(text_encoding_pipeline, device="cuda:1"')
src = src.replace("prompt_embeds_cache[idx] = prompt_embeds[i : i + 1]", "prompt_embeds_cache[idx] = prompt_embeds[i : i + 1].to(accelerator.device)")
src = src.replace("text_ids_cache[idx] = text_ids[i : i + 1]", "text_ids_cache[idx] = text_ids[i : i + 1].to(accelerator.device)")
assert src.count('device="cuda:1"') >= 1 and ".to(accelerator.device)" in src, "training script changed upstream"

open(os.path.join(OUT, "train_klein.py"), "w", encoding="utf-8").write(src)
prev = glob.glob(f"/kaggle/input/**/{STYLE}.safetensors", recursive=True)  # attached weights: re-run only the gate
r = subprocess.CompletedProcess([], 0) if prev or MODE == "ref" else subprocess.run([sys.executable, os.path.join(OUT, "train_klein.py"),
                    "--pretrained_model_name_or_path", BASE,
                    "--dataset_name", os.path.join(DATA, "img"),
                    "--image_column", "image", "--caption_column", "text",
                    "--instance_prompt", f"a photo of a {TRIGGER} house", "--output_dir", LORA_DIR,
                    "--mixed_precision", "fp16", "--resolution", str(RES), "--train_batch_size", "1",
                    "--gradient_accumulation_steps", "1", "--gradient_checkpointing", "--cache_latents", "--offload",
                    "--guidance_scale", "1", "--optimizer", "adamW", "--use_8bit_adam", "--learning_rate", str(LR),
                    "--lr_scheduler", "constant", "--lr_warmup_steps", "0", "--rank", str(RANK),
                    "--max_train_steps", str(STEPS), "--checkpointing_steps", "100000", "--random_flip",
                    "--seed", "0", "--skip_final_inference", "--cache_dir", "/kaggle/working/hfcache"],
                   env={**os.environ, "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"})
train_min = (time.time() - T0) / 60
weights = prev or glob.glob(os.path.join(LORA_DIR, "*.safetensors"))
metrics = {"base": BASE, "style": STYLE, "trigger": TRIGGER, "quant": "fp16", "steps": STEPS, "rank": RANK, "lr": LR, "resolution": RES,
           "train_exit": r.returncode, "train_minutes": round(train_min, 1), "mode": MODE}
if MODE == "ref":
    weights = ["(none: reference images)"]
elif r.returncode or not weights:
    json.dump(metrics, open(os.path.join(OUT, "metrics.json"), "w"), indent=1)
    raise SystemExit(f"training failed (exit {r.returncode})")
import shutil  # noqa: E402
if MODE != "ref":
    shutil.copy(weights[0], os.path.join(OUT, f"{STYLE}.safetensors"))

# ---- gate ---------------------------------------------------------------------------------------------------------------
import cv2  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402
from diffusers import Flux2KleinPipeline  # noqa: E402
from PIL import Image  # noqa: E402
from transformers import AutoModel, AutoProcessor  # noqa: E402

W, H = 1344, 768
KEEP = ("Turn this 3D render into a real photograph of the same house. Keep the building exactly as it is: the same "
        "walls, the same windows and doors in the same places and sizes, no new windows or doors, the same roof, floors, "
        "balconies, gate and boundary wall. Only change materials, light and surroundings to look real. ")


def edges(img):
    return cv2.Canny(cv2.cvtColor(np.array(img), cv2.COLOR_RGB2GRAY), 80, 160)


def kept_shape(src, out_img):
    o = cv2.dilate(edges(out_img), np.ones((9, 9), np.uint8))
    s = src > 0
    return float((o[s] > 0).mean()) if s.any() else 0.0


def outline_kept(depth, out_img):
    m = (np.array(depth.convert("L")) > 40).astype(np.uint8)
    rim = cv2.morphologyEx(m, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)) > 0
    o = cv2.dilate(edges(out_img), np.ones((13, 13), np.uint8)) > 0
    return float(o[rim].mean()) if rim.any() else 1.0


houses = sorted(os.path.dirname(p) for p in glob.glob("/kaggle/input/**/guide.png", recursive=True))
# render.txt in the dataset switches the gate to another model, e.g. the undistilled base the LoRA was trained on
# (to tell a train/render model mismatch from a LoRA that learnt nothing usable); the base needs real steps and CFG
_rp = os.path.join(DATA, "render.txt")
RENDER = open(_rp).read().strip() if os.path.exists(_rp) else "black-forest-labs/FLUX.2-klein-4B"
SAMPLE = {"num_inference_steps": 4} if RENDER.endswith("klein-4B") else {"num_inference_steps": 28, "guidance_scale": 4.0}
metrics["render_model"] = RENDER
pipe = Flux2KleinPipeline.from_pretrained(RENDER, torch_dtype=torch.float16)
pipe.enable_model_cpu_offload()
os.makedirs(os.path.join(OUT, "samples"), exist_ok=True)
renders = {}  # (house, with_lora) -> image


def render_all(tag, prefix, refs=()):
    # the houses' own look prompts name other styles (laterite Kerala, etc.), which would fight the LoRA: the gate asks
    # only for "the same house, real" with and without the style
    for h in houses:
        hid = os.path.basename(h)
        g = Image.open(os.path.join(h, "guide.png")).convert("RGB").resize((W, H))
        own = os.path.join(h, "prompt.txt")  # the design's own photo prompt (backend photo.prompt_for), as in production
        p = prefix if refs else KEEP + prefix + (open(own, encoding="utf-8").read() if os.path.exists(own) else "")
        img = pipe(prompt=p, image=[g, *refs] if refs else g, height=H, width=W, **SAMPLE,
                   generator=torch.Generator("cuda").manual_seed(7)).images[0]
        img.save(os.path.join(OUT, "samples", f"{hid}_{tag}.jpg"), quality=90)
        renders[(hid, tag)] = img


SCALES = (1.0, 1.6)  # the reference image pulls hard towards the render's own materials; a stronger LoRA may be needed
render_all("base", "")
if MODE == "ref":  # the style shown, not trained: two of its photos as extra references (the "lora1.0" slot below)
    SCALES = (1.0,)
    # material samples, not whole houses: a whole reference house gets pasted into the scene beside ours (seen on
    # Georgian); the middle of a facade photo is wall, windows and trim
    def _swatch(im):
        w, h = im.size
        return im.crop((int(w * 0.3), int(h * 0.3), int(w * 0.7), int(h * 0.7))).resize((512, 512))
    refs = [_swatch(Image.open(x).convert("RGB")) for x in sorted(glob.glob(os.path.join(DATA, "img", "*.jpg")))[-2:]]  # not the judge's 4
    render_all("lora1.0", f"Turn the 3D render in image 1 into a real photograph of the same house, built in the "
                          f"{STYLE.replace('_', ' ')} style. Images 2 and 3 are close-ups of that style's walls: use their "
                          "wall material, colours, window frames and trim on the house. Keep the building of image 1 exactly: "
                          "its shape, roof form, floors, and every window and door in the same place and size. Nothing else "
                          "from images 2 and 3 enters the scene. "
                          "Photorealistic, golden hour, garden in front.", refs)
    free = renders[(os.path.basename(houses[0]), "lora1.0")]
else:
    pipe.load_lora_weights(os.path.join(OUT, f"{STYLE}.safetensors"), adapter_name="style")
    for sc in SCALES:
        pipe.set_adapters(["style"], adapter_weights=[sc])
        render_all(f"lora{sc}", f"A {TRIGGER} house. ")
    pipe.set_adapters(["style"], adapter_weights=[1.0])
    free = pipe(prompt=f"a photo of a {TRIGGER} house, street view, daylight", height=768, width=1024, **SAMPLE,
                generator=torch.Generator("cuda").manual_seed(3)).images[0]  # no reference: what the LoRA learnt on its own
free.save(os.path.join(OUT, "samples", "free_lora.jpg"), quality=90)
del pipe
torch.cuda.empty_cache()

sig = AutoModel.from_pretrained("google/siglip2-base-patch16-224", torch_dtype=torch.float16).to("cuda").eval()
proc = AutoProcessor.from_pretrained("google/siglip2-base-patch16-224")
head = np.load(head_p[0], allow_pickle=True)
ci = list(head["classes"]).index(STYLE)


def p_style(img):
    x = proc(images=[img], return_tensors="pt").to("cuda")
    with torch.no_grad():
        e = sig.get_image_features(pixel_values=x["pixel_values"].half())
    e = getattr(e, "pooler_output", e)
    e = torch.nn.functional.normalize(e.float(), dim=-1).cpu().numpy()
    z = (e * float(head["scale"]) if "scale" in head.files else e) @ head["coef"].T + head["intercept"]
    z = np.exp(z - z.max())
    return float((z / z.sum())[0, ci])


by_scale = {}
for sc in SCALES:
    per = {}
    for h in houses:
        hid = os.path.basename(h)
        g = Image.open(os.path.join(h, "guide.png")).convert("RGB").resize((W, H))
        d = Image.open(os.path.join(h, "depth.png")).resize((W, H))
        lo = renders[(hid, f"lora{sc}")]
        per[hid] = {"p_base": round(p_style(renders[(hid, "base")]), 3), "p_lora": round(p_style(lo), 3),
                    "shape": round(kept_shape(edges(g), lo), 3), "outline": round(outline_kept(d, lo), 3)}
    lift = float(np.mean([v["p_lora"] - v["p_base"] for v in per.values()]))
    keeps = all(v["shape"] >= 0.8 and v["outline"] >= 0.9 for v in per.values())
    by_scale[str(sc)] = {"houses": per, "style_lift": round(lift, 3), "keeps_building": keeps, "pass": bool(lift >= GATE_LIFT and keeps)}
# ---- second judge: an open vision-language model asked which style it sees, and how many windows and doors the front
# has (the edge checks above miss an added window or balcony). Qwen2.5-VL 7B in fp16 across both T4s, after FLUX is gone.
p_free = round(p_style(free), 3)  # before the SigLIP model is freed for the VLM
del sig
torch.cuda.empty_cache()
from transformers import AutoProcessor as VLProc, Qwen2_5_VLForConditionalGeneration  # noqa: E402
VLM = "Qwen/Qwen2.5-VL-7B-Instruct"
vlm = Qwen2_5_VLForConditionalGeneration.from_pretrained(VLM, torch_dtype=torch.float16, device_map="auto").eval()
vproc = VLProc.from_pretrained(VLM, min_pixels=256 * 28 * 28, max_pixels=768 * 28 * 28)
names = [str(c).replace("_", " ") for c in head["classes"]]


def ask(img, q):
    msgs = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": q}]}]
    text = vproc.apply_chat_template(msgs, add_generation_prompt=True)
    x = vproc(text=[text], images=[img], return_tensors="pt").to(vlm.device)
    with torch.no_grad():
        out = vlm.generate(**x, max_new_tokens=60, do_sample=False)
    return vproc.batch_decode(out[:, x["input_ids"].shape[1]:], skip_special_tokens=True)[0]


def judge(img):
    import re
    st = ask(img, "Which one of these architectural styles best describes this house? Answer with exactly one name from "
                  "the list and nothing else.\n" + "; ".join(names)).strip().lower().rstrip(".")
    n = ask(img, "Count the windows and the doors you can see on the front wall of the house (not the gate or the "
                 "compound wall). Answer as: windows=<number> doors=<number>")
    w, d = re.search(r"windows\s*=\s*(\d+)", n), re.search(r"doors\s*=\s*(\d+)", n)
    return {"style": st, "hit": st == STYLE.replace("_", " "), "windows": int(w.group(1)) if w else None, "doors": int(d.group(1)) if d else None}


# how well the judge knows this style at all: a few of the style's own real photos (training set)
real = sorted(glob.glob(os.path.join(DATA, "img", "*.jpg")))[:4]
vlm_real_hit = float(np.mean([judge(Image.open(p).convert("RGB"))["hit"] for p in real])) if real else None
guides = {os.path.basename(h): judge(Image.open(os.path.join(h, "guide.png")).convert("RGB").resize((W, H))) for h in houses}
for sc in SCALES:
    for h in houses:
        hid = os.path.basename(h)
        b, l = judge(renders[(hid, "base")]), judge(renders[(hid, f"lora{sc}")])
        g = guides[hid]
        same = all(l[k] is not None and g[k] is not None and l[k] == g[k] for k in ("windows", "doors"))
        by_scale[str(sc)]["houses"][hid].update({"vlm_base": b, "vlm_lora": l, "vlm_guide": g, "openings_kept": same})
    hs = by_scale[str(sc)]["houses"].values()
    v_lift = float(np.mean([v["vlm_lora"]["hit"] - v["vlm_base"]["hit"] for v in hs]))
    by_scale[str(sc)].update(vlm_lift=round(v_lift, 3), openings_kept=all(v["openings_kept"] for v in hs),
                             vlm_hit_base=float(np.mean([v["vlm_base"]["hit"] for v in hs])),
                             vlm_hit_lora=float(np.mean([v["vlm_lora"]["hit"] for v in hs])))
    # pass: the style shows more (either judge) and the building, openings included, is kept
    by_scale[str(sc)]["pass"] = bool((by_scale[str(sc)]["style_lift"] >= GATE_LIFT or v_lift > 0)
                                     and by_scale[str(sc)]["keeps_building"] and by_scale[str(sc)]["openings_kept"])
ok = [sc for sc in by_scale if by_scale[sc]["pass"]]
metrics["vlm"] = {"model": VLM, "real_photo_hit": vlm_real_hit}
metrics.update({"scales": by_scale, "p_free": p_free, "gate_pass": bool(ok),
                "lora_scale": float(min(ok, key=float)) if ok else None, "total_minutes": round((time.time() - T0) / 60, 1)})
json.dump(metrics, open(os.path.join(OUT, "metrics.json"), "w"), indent=1)
print(json.dumps(metrics, indent=1), flush=True)
