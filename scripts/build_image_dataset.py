"""
Image part of the image + open dataset (Nestora-Image-Dataset-Spec.md, sections 6-9): turns the collected photos
(../nestora-photos: manifest.jsonl from collect_house_photos.py, labels.jsonl / flags.jsonl from label_house_photos.py)
into the spec's filtered rows and training splits. Every row has licence, licence URL, attribution, use_for, never_for.

Kept photos are re-fetched at 1024 px into ../nestora-photos/img1024/ (Commons sized thumbnails, Openverse originals
resized here); a photo whose original is under 800 px is skipped as low_res. Re-runnable: sizes are cached in
size_cache.json and downloads are skipped once present.

  python scripts/build_image_dataset.py [--no-fetch]
Output (data/images/, not in git): images_raw.jsonl, images_filtered.jsonl, skipped_reasons.json,
train_taste.jsonl, train_color.jsonl, train_material.jsonl, train_render_negative.jsonl
"""
import argparse
import glob
import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dataset_filters import KEEP, NEVER_FOR, attribution, licence, quality  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PHOTOS = os.path.join(os.path.dirname(ROOT), "nestora-photos")
OUT = os.path.join(ROOT, "data", "images")
RENDERS = glob.glob(os.path.join(os.path.dirname(ROOT), "temp", "bakeoff", "out*", "*", "*.jpg")) + \
    glob.glob(os.path.join(os.path.dirname(ROOT), "temp", "rendertest", "out", "*", "*.jpg"))
UA = {"User-Agent": "NestoraHousePhotos/1.0 (training data for house-style model; contact via project repository)"}
SIZE = 1024
# split names per kind of photo; at most 2 per item (spec section 9 step 4)
SPLITS = {"house": ["taste"], "interior": ["taste", "color"], "material": ["material", "color"]}


def get_json(url):
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return json.load(r)
        except Exception:
            time.sleep(5 * (i + 1))
    return {}


def commons_sizes(titles):
    """Original size and a 1024 px thumbnail URL for up to 50 Commons files at once."""
    d = get_json("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "format": "json", "formatversion": 2, "titles": "|".join(titles), "prop": "imageinfo",
         "iiprop": "size|url", "iiurlwidth": SIZE}))
    out = {}
    for p in (d.get("query") or {}).get("pages", []):
        ii = (p.get("imageinfo") or [{}])[0]
        if ii.get("width"):
            out[p["title"]] = {"width": ii["width"], "height": ii["height"], "url": ii.get("thumburl") or ii.get("url")}
    return out


def openverse_size(oid):
    r = get_json(f"https://api.openverse.org/v1/images/{oid}/")
    time.sleep(3)  # anonymous limit: 20 requests a minute
    return {"width": r.get("width"), "height": r.get("height"), "url": r.get("url")} if r.get("url") else {}


def sizes(rows, cache_p):
    cache = json.load(open(cache_p)) if os.path.exists(cache_p) else {}
    com = [r for r in rows if r["src"] == "commons" and r["file"] not in cache]
    for i in range(0, len(com), 50):
        got = commons_sizes([r["title"] for r in com[i:i + 50]])
        for r in com[i:i + 50]:
            cache[r["file"]] = got.get(r["title"], {}) or got.get(r["title"].replace("_", " "), {})
        json.dump(cache, open(cache_p, "w"))
    for n, r in enumerate(x for x in rows if x["src"] == "openverse" and x["file"] not in cache):
        cache[r["file"]] = openverse_size(r["id"])
        if n % 50 == 0:
            json.dump(cache, open(cache_p, "w"))
            print(f"openverse sizes {n}", flush=True)
    json.dump(cache, open(cache_p, "w"))
    return cache


def fetch_1024(r, meta):
    dst = os.path.join(PHOTOS, "img1024", r["file"])
    if os.path.exists(dst) or not meta.get("url"):
        return os.path.exists(dst)
    try:
        with urllib.request.urlopen(urllib.request.Request(meta["url"], headers=UA), timeout=60) as resp:
            im = Image.open(io.BytesIO(resp.read())).convert("RGB")
    except Exception:
        return False
    im.thumbnail((SIZE, SIZE))
    im.save(dst, "JPEG", quality=90)
    return True


def row(r, lab, q):
    kind = r.get("kind", "house")
    lic = licence(r.get("licence"))
    use = (["render_negative"] if lab.get("is_ai_render") else
           {"house": ["taste", "exterior"], "interior": ["taste", "color"] + (["material"] if lab.get("materials") else []),
            "material": ["material", "color"]}[kind])
    splits = ["render_negative"] if lab.get("is_ai_render") else SPLITS[kind]
    return {"item_id": f"{r['src']}_{r['id']}", "file": r["file"], "kind": kind, "source": r["src"],
            "source_url": r.get("page"), "original_url": r.get("url"), "title": r.get("title"), "creator": r.get("author"),
            "license": r.get("licence"), "license_url": lic["license_url"], "license_pass": lic["license_pass"],
            "license_for_production": lic["license_for_production"],
            "attribution": attribution({**r, "creator": r.get("author"), "license": r.get("licence"), "source": r["src"]}),
            "is_ai_render": bool(lab.get("is_ai_render")), "quality_score": q[0], "quality_checks_passed": q[1],
            "skip_reasons": q[2], "image_width": r.get("width"), "image_height": r.get("height"),
            "room_type": lab.get("room_type") or ("exterior" if kind == "house" else None),
            "style": [lab["style"]] if lab.get("style") else [], "materials": lab.get("materials") or
            [m for m in (lab.get("wall") or []) + [lab.get("roof_material")] if m],
            "colors": lab.get("colors") or [], "country_guess": lab.get("country_guess") or "unknown", "city_guess": "unknown",
            "date": None, "use_for": use, "never_for": NEVER_FOR, "splits": splits, "training_split": f"train_{splits[0]}"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true", help="skip the size lookup and 1024 px download")
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(os.path.join(PHOTOS, "img1024"), exist_ok=True)
    man = [json.loads(l) for l in open(os.path.join(PHOTOS, "manifest.jsonl"), encoding="utf-8")]
    lab = {}
    for name in ("labels.jsonl", "flags.jsonl"):
        p = os.path.join(PHOTOS, name)
        for l in open(p, encoding="utf-8") if os.path.exists(p) else []:
            x = json.loads(l)
            lab.setdefault(x["file"], {}).update(x)
    with open(os.path.join(OUT, "images_raw.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in man)

    skipped, cands, seen_pages = {}, [], set()
    for r in man:
        kind, lb = r.get("kind", "house"), lab.get(r["file"])
        why = ("not_labelled" if lb is None else "not_a_home" if kind == "house" and not lb.get("house") and not lb.get("is_ai_render")
               else "duplicate" if r.get("page") in seen_pages else None)
        if why:
            skipped[r["file"]] = [why]
            continue
        seen_pages.add(r.get("page"))
        cands.append(r)
    pre = [r for r in cands if not quality(r, lab[r["file"]])[2]]  # passes everything that doesn't need the size
    if not a.no_fetch:
        meta = sizes(pre, os.path.join(PHOTOS, "size_cache.json"))
        for r in cands:
            r.update({k: meta.get(r["file"], {}).get(k) for k in ("width", "height")})
    kept = []
    for r in cands:
        q = quality(r, lab[r["file"]])
        item = row(r, lab[r["file"]], q)
        if lab[r["file"]].get("is_ai_render") and item["license_pass"]:
            kept.append(item)  # AI renders: render_negative only
        elif q[2] or q[0] < KEEP:
            skipped[r["file"]] = q[2]
        elif not a.no_fetch and not fetch_1024(r, meta.get(r["file"], {})):
            skipped[r["file"]] = ["download_failed"]
        else:
            kept.append(item)
    for p in RENDERS:  # Nestora's own renders: AI images by construction, ours to use
        kept.append({"item_id": "nestora_render_" + os.path.relpath(p, os.path.dirname(ROOT)).replace(os.sep, "_"),
                     "file": p, "kind": "render", "source": "nestora_render", "license": "own work", "license_pass": True,
                     "license_for_production": True, "attribution": "Nestora render", "is_ai_render": True,
                     "use_for": ["render_negative"], "never_for": NEVER_FOR + ["layout", "furniture"],
                     "splits": ["render_negative"], "training_split": "train_render_negative"})
    with open(os.path.join(OUT, "images_filtered.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(k, ensure_ascii=False) + "\n" for k in kept)
    for split in ("taste", "color", "material", "render_negative"):
        with open(os.path.join(OUT, f"train_{split}.jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps({"item_id": k["item_id"], "file": k["file"]}) + "\n" for k in kept if split in k["splits"])
    reasons = Counter(x for v in skipped.values() for x in v)
    json.dump({"counts": dict(reasons), "files": skipped}, open(os.path.join(OUT, "skipped_reasons.json"), "w"))
    print(f"raw {len(man)}, kept {len(kept)}, skipped {len(skipped)}: {dict(reasons.most_common())}")
    print("splits:", {s: sum(s in k["splits"] for k in kept) for s in ("taste", "color", "material", "render_negative")})


if __name__ == "__main__":
    main()
