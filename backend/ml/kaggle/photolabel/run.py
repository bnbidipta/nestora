"""
Kaggle job (free T4): labels house photos with a small open vision model, one photo at a time, with the same prompt and
vocabulary as scripts/label_house_photos.py (prompt.txt in the dataset). Output: /kaggle/working/labels_vlm.jsonl.
Run on the 300-photo sample first and compared with the Gemini/Claude labels (scripts/compare_photo_labels.py).
Model: Qwen3-VL-4B-Instruct (Apache-2.0), fp16 (T4 has no bf16).
"""
import glob
import json
import os
import subprocess
import time

subprocess.run(["pip", "install", "-q", "-U", "transformers>=4.57", "accelerate"], check=False)
import torch  # noqa: E402
from PIL import Image  # noqa: E402
from transformers import AutoModelForImageTextToText, AutoProcessor  # noqa: E402

MODEL = os.environ.get("VLM", "Qwen/Qwen3-VL-4B-Instruct")
if not torch.cuda.is_available():
    raise SystemExit("no GPU attached: push with --accelerator NvidiaTeslaT4")
print("GPU:", torch.cuda.get_device_name(0), flush=True)
found = glob.glob("/kaggle/input/**/prompt.txt", recursive=True)
if not found:
    raise SystemExit("dataset not found: " + str(glob.glob("/kaggle/input/**", recursive=True)[:20]))
DATA = os.path.dirname(found[0])
PROMPT = open(found[0], encoding="utf-8").read()
files = sorted(os.listdir(os.path.join(DATA, "img")))

t0 = time.time()
proc = AutoProcessor.from_pretrained(MODEL)
model = AutoModelForImageTextToText.from_pretrained(MODEL, torch_dtype=torch.float16, device_map="auto").eval()
print(f"loaded {MODEL} in {time.time() - t0:.0f}s", flush=True)


def first_list(text):
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "[{":
            try:
                v, _ = dec.raw_decode(text, i)
            except ValueError:
                continue
            if isinstance(v, dict):
                return [v]
            if isinstance(v, list) and v and isinstance(v[0], dict):
                return v
    return None


out = open("/kaggle/working/labels_vlm.jsonl", "w", encoding="utf-8")
t1, bad = time.time(), 0
for n, f in enumerate(files, 1):
    img = Image.open(os.path.join(DATA, "img", f)).convert("RGB")
    img.thumbnail((768, 768))
    msgs = [{"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": PROMPT.replace("@@FILE@@", f)}]}]
    inputs = proc.apply_chat_template(msgs, tokenize=True, add_generation_prompt=True, return_dict=True, return_tensors="pt").to(model.device)
    with torch.no_grad():
        ids = model.generate(**inputs, max_new_tokens=400, do_sample=False)
    text = proc.batch_decode(ids[:, inputs["input_ids"].shape[1]:], skip_special_tokens=True)[0]
    res = first_list(text)
    if not res:
        bad += 1
        res = [{"raw": text[:300]}]
    res[0]["file"] = f
    out.write(json.dumps(res[0]) + "\n")
    out.flush()
    if n % 25 == 0:
        print(f"{n}/{len(files)} {(time.time() - t1) / n:.1f}s per photo, unparsed {bad}", flush=True)
print(f"done {len(files)} photos in {time.time() - t1:.0f}s, unparsed {bad}")
