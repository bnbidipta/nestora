"""
House-photo classifier, free Kaggle T4: SigLIP 2 image features (google/siglip2-base-patch16-224, Apache-2.0) for every
photo, then one logistic-regression head per label field (house, style, roof form, storeys, and each exterior element),
trained on the photos already labelled by Gemini/Claude (scripts/label_house_photos.py). Heads are cross-validated;
a field's predictions are only written where its head is confident.
Output (/kaggle/working):
- embeddings.npz: file names + 768-d features (float16), reused for swipe taste and style search
- labels_clf.jsonl: predicted labels for the unlabelled photos (with per-field probability)
- metrics.json: cross-validated accuracy per field vs the existing labels
Data: /kaggle/input/nestora-house-photos/{img/, labels.jsonl}.
"""
import glob
import json
import os
import subprocess
import time

subprocess.run(["pip", "install", "-q", "-U", "transformers>=4.50"], check=False)
import numpy as np  # noqa: E402
import torch  # noqa: E402
from PIL import Image  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.model_selection import cross_val_predict  # noqa: E402
from transformers import AutoModel, AutoProcessor  # noqa: E402

MODEL = "google/siglip2-base-patch16-224"
FIELDS = ["house", "style", "roof_form", "storeys", "wall", "window", "frame", "entrance", "railing", "roof_material", "trim", "boundary"]
MIN_PER_CLASS, CONF = 15, 0.6
T0 = time.time()
found = glob.glob("/kaggle/input/**/labels.jsonl", recursive=True)
if not found:
    raise SystemExit("dataset not found: " + str(glob.glob("/kaggle/input/**", recursive=True)[:20]))
DATA = os.path.dirname(found[0])
IMG = next(p for p in glob.glob(f"{DATA}/**/", recursive=True) if os.path.basename(p.rstrip("/")) == "img")
files = sorted(os.listdir(IMG))
print(len(files), "photos", flush=True)

dev = "cuda" if torch.cuda.is_available() else "cpu"
proc = AutoProcessor.from_pretrained(MODEL)
model = AutoModel.from_pretrained(MODEL, torch_dtype=torch.float16 if dev == "cuda" else torch.float32).to(dev).eval()
emb = np.zeros((len(files), model.config.vision_config.hidden_size), np.float32)
BS = 64
for i in range(0, len(files), BS):
    ims = []
    for f in files[i:i + BS]:
        try:
            ims.append(Image.open(os.path.join(IMG, f)).convert("RGB"))
        except Exception:
            ims.append(Image.new("RGB", (224, 224)))
    x = proc(images=ims, return_tensors="pt").to(dev)
    with torch.no_grad():
        e = model.get_image_features(pixel_values=x["pixel_values"].to(model.dtype))
    if not torch.is_tensor(e):  # newer transformers return an output object
        e = e.pooler_output
    e = torch.nn.functional.normalize(e.float(), dim=-1)
    emb[i:i + len(ims)] = e.cpu().numpy()
    if i % (BS * 50) == 0:
        print(f"embedded {i + len(ims)} in {time.time() - T0:.0f}s", flush=True)
np.savez_compressed("/kaggle/working/embeddings.npz", files=np.array(files), emb=emb.astype(np.float16))

idx = {f: i for i, f in enumerate(files)}
labels = [json.loads(l) for l in open(found[0], encoding="utf-8")]
labels = [r for r in labels if r["file"] in idx]
todo = [f for f in files if f not in {r["file"] for r in labels}]


def target(r, k):
    v = r.get(k)
    if k == "wall":
        v = v[0] if v else None
    if k == "storeys" and isinstance(v, int):
        v = str(min(v, 3))
    return None if v is None else str(v)


metrics, pred = {}, {f: {} for f in todo}
for k in FIELDS:
    rows = [(idx[r["file"]], target(r, k)) for r in labels if (k == "house" or r["house"]) and target(r, k) is not None]
    ys = [y for _, y in rows]
    keep = {c for c in set(ys) if ys.count(c) >= MIN_PER_CLASS}
    rows = [(i, y) for i, y in rows if y in keep]
    if len(keep) < 2 or len(rows) < 100:
        metrics[k] = {"skipped": f"{len(rows)} examples, {len(keep)} classes"}
        continue
    X, y = emb[[i for i, _ in rows]], np.array([y for _, y in rows])
    clf = LogisticRegression(max_iter=2000, C=2.0, class_weight="balanced")
    cv = cross_val_predict(clf, X, y, cv=5)
    base = max(np.mean(y == c) for c in keep)
    metrics[k] = {"cv_accuracy": float(np.mean(cv == y)), "majority_baseline": float(base), "n": len(rows), "classes": len(keep)}
    clf.fit(X, y)
    P = clf.predict_proba(emb[[idx[f] for f in todo]])
    for f, p in zip(todo, P):
        j = int(p.argmax())
        if p[j] >= CONF:
            pred[f][k] = [clf.classes_[j], round(float(p[j]), 3)]
    print(k, metrics[k], flush=True)

with open("/kaggle/working/labels_clf.jsonl", "w", encoding="utf-8") as out:
    for f in todo:
        out.write(json.dumps({"file": f, **pred[f]}) + "\n")
json.dump(metrics, open("/kaggle/working/metrics.json", "w"), indent=1)
print("done in", round(time.time() - T0), "s")
