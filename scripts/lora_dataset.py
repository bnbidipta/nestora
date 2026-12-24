"""
Builds a style-LoRA training set as a Kaggle dataset folder (outside the repo): the confidently labelled photos of one
style (house, confidence >= 0.7), a caption per photo made from its labels plus the style's trigger word, the
photos' credits, and the quality gate's style classifier (a logistic-regression head over the SigLIP 2 embeddings
from the photo-classifier run). Photos are CC0 / public domain / CC BY / CC BY-SA; credits.jsonl keeps author and
licence per image.

  python scripts/lora_dataset.py goan_portuguese [--out ../nestora-lora-data]
Output: <out>/<style>/{img/*.jpg + metadata.jsonl (file_name, text), credits.jsonl, style_head.npz, style.txt, dataset-metadata.json}
"""
import argparse
import json
import os
import shutil
import sys

import numpy as np
from sklearn.linear_model import LogisticRegression

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_image_dataset import fetch_1024, sizes  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PHOTOS = os.path.join(os.path.dirname(ROOT), "nestora-photos")
EMB = os.path.join(ROOT, "data", "kaggle", "photoclf-v1", "embeddings.npz")
MIN_CONF, MIN_PHOTOS = 0.7, 40
HEAD_SCALE = 30.0


def trigger(style):
    return "nstr" + style.replace("_", "")  # one rare token per style, e.g. nstrgoanportuguese


def caption(lab, style):
    """'a photo of a nstrgoanportuguese house, 2 storeys, hip roof of mangalore tile, plaster paint walls, ...'"""
    w = lambda v: str(v).replace("_", " ")
    bits = [f"a photo of a {trigger(style)} house"]
    if isinstance(lab.get("storeys"), int):
        bits.append(f"{lab['storeys']} storey" + ("s" if lab["storeys"] > 1 else ""))
    if lab.get("roof_form") and lab["roof_form"] != "other":
        bits.append(f"{w(lab['roof_form'])} roof" + (f" of {w(lab['roof_material'])}" if lab.get("roof_material") else ""))
    if lab.get("wall"):
        bits.append(" and ".join(w(x) for x in lab["wall"]) + " walls")
    for k, tail in (("window", "windows"), ("frame", "frames"), ("entrance", "entrance"), ("railing", "railing"),
                    ("trim", "trim"), ("boundary", "boundary")):
        if lab.get(k) and lab[k] != "none":
            bits.append(f"{w(lab[k])} {tail}")
    return ", ".join(bits)


def style_head(labels):
    """Logistic regression over the SigLIP 2 embeddings: style of every confidently labelled house photo."""
    z = np.load(EMB)
    idx = {f: i for i, f in enumerate(z["files"])}
    rows = [(idx[l["file"]], l["style"]) for l in labels
            if l["file"] in idx and l["house"] and l.get("style") and (l.get("confidence") or 0) >= MIN_CONF]
    keep = {s for s in {s for _, s in rows} if sum(1 for _, t in rows if t == s) >= 20}
    rows = [(i, s) for i, s in rows if s in keep]
    x = z["emb"][[i for i, _ in rows]].astype(np.float32)
    # x30: the embeddings are unit-norm, so unscaled logits stay tiny and every probability sits near 1/27 (a Goan
    # photo scored 0.12); scaled, held-out Goan photos score 0.68 and accuracy is unchanged (0.79, 3-fold)
    clf = LogisticRegression(max_iter=3000, C=2.0).fit(x * HEAD_SCALE, [s for _, s in rows])
    return clf


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("style")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(ROOT), "nestora-lora-data"))
    a = ap.parse_args()
    labels = [json.loads(l) for l in open(os.path.join(PHOTOS, "labels.jsonl"), encoding="utf-8")]
    man = {m["file"]: m for m in map(json.loads, open(os.path.join(PHOTOS, "manifest.jsonl"), encoding="utf-8"))}
    pick = [l for l in labels if l["house"] and l.get("style") == a.style and (l.get("confidence") or 0) >= MIN_CONF
            and os.path.exists(os.path.join(PHOTOS, "img", l["file"]))]
    if len(pick) < MIN_PHOTOS:
        raise SystemExit(f"{a.style}: only {len(pick)} confident photos (need {MIN_PHOTOS})")
    # train from the 1024 px re-fetch (sharper, fewer JPEG artifacts than the 512 px thumbnails); originals under 800 px drop
    rows = [man[l["file"]] for l in pick]
    meta = sizes(rows, os.path.join(PHOTOS, "size_cache.json"))
    os.makedirs(os.path.join(PHOTOS, "img1024"), exist_ok=True)
    big = {r["file"] for r in rows if max(meta.get(r["file"], {}).get("width") or 0, meta.get(r["file"], {}).get("height") or 0) >= 800
           and fetch_1024(r, meta.get(r["file"], {}))}
    pick = [l for l in pick if l["file"] in big]
    if len(pick) < MIN_PHOTOS:
        raise SystemExit(f"{a.style}: only {len(pick)} photos at >= 800 px (need {MIN_PHOTOS})")
    d = os.path.join(a.out, a.style)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(d, "img"))
    with open(os.path.join(d, "img", "metadata.jsonl"), "w", encoding="utf-8") as meta, \
            open(os.path.join(d, "credits.jsonl"), "w", encoding="utf-8") as cred:
        for l in pick:
            shutil.copy(os.path.join(PHOTOS, "img1024", l["file"]), os.path.join(d, "img", l["file"]))
            meta.write(json.dumps({"file_name": l["file"], "text": caption(l, a.style)}) + "\n")
            m = man.get(l["file"], {})
            cred.write(json.dumps({k: m.get(k) for k in ("file", "title", "author", "licence", "page")}, ensure_ascii=False) + "\n")
    clf = style_head(labels)
    assert a.style in clf.classes_, f"{a.style} has too few labelled photos for the gate's classifier"
    np.savez(os.path.join(d, "style_head.npz"), coef=clf.coef_, intercept=clf.intercept_, classes=clf.classes_, scale=HEAD_SCALE)
    open(os.path.join(d, "style.txt"), "w").write(a.style)
    slug = "nestora-lora-" + a.style.replace("_", "-")
    json.dump({"title": slug, "id": f"bnbidipta/{slug}", "licenses": [{"name": "other"}]},
              open(os.path.join(d, "dataset-metadata.json"), "w"))
    print(f"{a.style}: {len(pick)} photos, trigger '{trigger(a.style)}', gate classifier over {len(clf.classes_)} styles -> {d}")


if __name__ == "__main__":
    main()
