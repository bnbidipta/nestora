"""
Labels the collected house photos with exterior elements (backend/app/data/exterior_vocab.json) using a vision model via
the agy CLI (read-only: it only looks at the images and prints JSON). Labels go to <photos>/labels.jsonl, outside the repo.
Rarest styles first, so every style reaches a trainable count early. Off-vocabulary answers are dropped, not guessed.

Every photo also gets the image-spec quality flags (is_ai_render, real_photo, watermark, personal_data).
--kind interior|material labels the interior and texture photos (room type, materials, colours, country) instead;
--flags adds only the quality flags to photos labelled before the flags existed (to flags.jsonl).

Usage: python scripts/label_house_photos.py [--batch 20] [--limit 2000] [--photos DIR] [--kind house|interior|material] [--flags]
"""
import argparse
import json
import os
import subprocess
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VOCAB = json.load(open(os.path.join(ROOT, "backend", "app", "data", "exterior_vocab.json"), encoding="utf-8"))["elements"]
STYLES = [s["id"] for s in json.load(open(os.path.join(ROOT, "backend", "app", "data", "styles.json"), encoding="utf-8"))["styles"]
          if s.get("scope", "exterior") == "exterior"]
ROOFS = ["flat_terrace", "gable", "hip", "mono", "mixed", "other"]
MODEL = os.environ.get("LABEL_MODEL", "gemini-4-hydrogen-medium")
ROOMS = ["living", "bedroom", "kitchen", "bathroom", "dining", "puja", "balcony", "study", "other"]
MATERIALS = ["teak", "engineered_wood", "bamboo", "cane", "marble", "granite", "kota_stone", "terrazzo", "vitrified_tile",
             "terracotta_tile", "mangalore_tile", "exposed_brick", "laterite", "exposed_concrete", "lime_plaster",
             "epoxy", "stone_cladding", "glass", "metal", "fabric", "other"]
COLOURS = ["warm_white", "cool_white", "cream", "beige", "grey", "charcoal", "black", "brown", "teak_brown", "terracotta",
           "red", "orange", "yellow", "green", "sage", "blue", "teal", "pink", "purple"]
FLAGS = """- "is_ai_render": true if the image looks AI-generated or a 3D render (too-perfect light, warped doors or windows,
  floating furniture, impossible structure), false for a real photograph
- "real_photo": true if it is a real photograph of a real place
- "watermark": true if a stock watermark or logo is printed over the image
- "personal_data": true if a readable phone number, address, name, licence plate or a child's face is visible"""

PROMPT = """You are labelling photos of house exteriors for an architecture dataset. Look at each image file listed below
(in the folder {folder}). Do NOT create, edit or delete any file. Reply with ONLY a JSON array, one object per image, in
the same order, with exactly these keys:
- "file": the file name
- "house": true only if the photo mainly shows the exterior of a single home (house, villa, cottage, bungalow); false for
  interiors, apartments blocks, temples, shops, ruins, streets, drawings
- "style": the closest of {styles}, or null if unclear
- "roof_form": one of {roofs}
- "storeys": integer number of floors visible
{elements}
{flags}
- "confidence": 0 to 1, how sure you are overall
For each element use only the listed ids; use null if it is not visible. "wall" may list up to 2 ids (main first).
Never ask a question, never write a plan and never wait for approval: answer now. When unsure, make your best call and lower "confidence".
Reply with the JSON list only.
Files:
{files}"""


def ask(folder, files):
    elems = "\n".join(f'- "{k}": one of {list(v["options"])}' + (" (a list)" if k == "wall" else "") for k, v in VOCAB.items())
    prompt = PROMPT.format(folder=folder, styles=STYLES, roofs=ROOFS, elements=elems, flags=FLAGS, files="\n".join(files))
    return run(prompt, folder)


INTERIOR = """You are labelling real photos of home interiors and building materials for an architecture dataset. Look at each
image file listed below (in the folder {folder}). Do NOT create, edit or delete any file. Reply with ONLY a JSON array, one
object per image, in the same order, with exactly these keys:
- "file": the file name
- "room_type": one of {rooms}, or null for a close-up of a material or a non-home space
- "materials": up to 3 of {materials}, main first
- "colors": up to 3 of {colours}, main first
- "country_guess": two-letter country code if clear from the scene, else null
{flags}
- "confidence": 0 to 1, how sure you are overall
Never ask a question, never write a plan and never wait for approval: answer now. Reply with the JSON list only.
Files:
{files}"""

FLAGS_ONLY = """Look at each image file listed below (in the folder {folder}). Do NOT create, edit or delete any file. Reply with
ONLY a JSON array, one object per image, in the same order, with exactly these keys:
- "file": the file name
{flags}
Never ask a question and never wait for approval: answer now. Reply with the JSON list only.
Files:
{files}"""


def ask_kind(folder, files, kind):
    if kind == "flags":
        prompt = FLAGS_ONLY.format(folder=folder, flags=FLAGS, files="\n".join(files))
    else:
        prompt = INTERIOR.format(folder=folder, rooms=ROOMS, materials=MATERIALS, colours=COLOURS, flags=FLAGS, files="\n".join(files))
    return run(prompt, folder)


def run(prompt, folder):
    r = subprocess.run(["agy", "-p", prompt, "--model", MODEL, "--add-dir", folder, "--mode", "plan", "--print-timeout", "600s"],
                       capture_output=True, text=True, encoding="utf-8", timeout=700)
    return parse(r.stdout, r.stderr)


def parse(out, err=""):
    """The first JSON list of objects in a reply (some models add notes and tables around it)."""
    dec = json.JSONDecoder()
    for i, ch in enumerate(out):
        if ch == "[":
            try:
                v, _ = dec.raw_decode(out, i)
            except ValueError:
                continue
            if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
                return v
    raise RuntimeError((err or out)[-400:])


def flags(x):
    return {k: bool(x.get(k)) for k in ("is_ai_render", "real_photo", "watermark", "personal_data")}


def clean_interior(x):
    pick = lambda v, vocab, n: [w for w in (v if isinstance(v, list) else [v]) if isinstance(w, str) and w in vocab][:n]
    cc = x.get("country_guess")
    return {"file": x.get("file"), "house": False, "room_type": x.get("room_type") if x.get("room_type") in ROOMS else None,
            "materials": pick(x.get("materials"), MATERIALS, 3), "colors": pick(x.get("colors"), COLOURS, 3),
            "country_guess": cc.upper() if isinstance(cc, str) and len(cc) == 2 and cc.isalpha() else None,
            "confidence": float(x.get("confidence") or 0), **flags(x)}


def clean(x):
    """Keep only in-vocabulary values."""
    out = {"file": x.get("file"), "house": bool(x.get("house")), "style": x.get("style") if isinstance(x.get("style"), str) and x["style"] in STYLES else None,
           "roof_form": x.get("roof_form") if isinstance(x.get("roof_form"), str) and x["roof_form"] in ROOFS else None,
           "storeys": x.get("storeys") if isinstance(x.get("storeys"), int) and 0 < x["storeys"] < 8 else None,
           "confidence": float(x.get("confidence") or 0)}
    for k, v in VOCAB.items():
        val = x.get(k)
        if k == "wall":
            vals = val if isinstance(val, list) else [val]
            out[k] = [w for w in vals if w in v["options"]][:2] or None
        else:
            val = val[0] if isinstance(val, list) and val else val  # a list where one value was asked: take the first
            out[k] = val if isinstance(val, str) and val in v["options"] else None
    out.update(flags(x))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--photos", default=os.path.join(os.path.dirname(ROOT), "nestora-photos"))
    ap.add_argument("--batch", type=int, default=20)
    ap.add_argument("--limit", type=int, default=2000)
    ap.add_argument("--styles", nargs="*", default=None, help="only photos collected for these style ids")
    ap.add_argument("--kind", choices=["house", "interior", "material"], default="house")
    ap.add_argument("--flags", action="store_true", help="only the quality flags, for photos labelled before they existed")
    a = ap.parse_args()
    folder = os.path.join(a.photos, "img")
    lab_p = os.path.join(a.photos, "labels.jsonl")
    labelled = [json.loads(l) for l in open(lab_p, encoding="utf-8")] if os.path.exists(lab_p) else []
    man = [json.loads(l) for l in open(os.path.join(a.photos, "manifest.jsonl"), encoding="utf-8")]
    if a.flags:
        lab_p = os.path.join(a.photos, "flags.jsonl")
        done = {json.loads(l)["file"] for l in open(lab_p, encoding="utf-8")} if os.path.exists(lab_p) else set()
        done |= {l["file"] for l in labelled if "is_ai_render" in l}
        keep = {l["file"] for l in labelled if l["house"]}  # only photos that can reach a split need the flags
        todo = [m for m in man if m["file"] in keep and m["file"] not in done]
    else:
        done = {l["file"] for l in labelled}
        todo = [m for m in man if m["file"] not in done and m.get("kind", "house") == a.kind and (not a.styles or m.get("style") in a.styles)]
    have = Counter(json.loads(l).get("style_hint") for l in open(lab_p, encoding="utf-8")) if os.path.exists(lab_p) else Counter()
    todo.sort(key=lambda m: (m.get("style") is None, have.get(m.get("style"), 0)))  # rarest styles first; untagged photos last
    hint = {m["file"]: m.get("style") for m in man}
    n = 0
    with open(lab_p, "a", encoding="utf-8") as out:
        for i in range(0, min(len(todo), a.limit), a.batch):
            files = [m["file"] for m in todo[i:i + a.batch]]
            try:
                res = ask(folder, files) if a.kind == "house" and not a.flags else ask_kind(folder, files, "flags" if a.flags else a.kind)
            except Exception as ex:  # quota, login or a bad reply: stop, re-run later resumes
                why = getattr(ex, "stderr", None) or getattr(ex, "output", None) or ""
                print("stopped:", type(ex).__name__, str(ex)[-200:], str(why)[-400:], flush=True)
                break
            for x in res:
                if x.get("file") in files:
                    c = {"file": x["file"], **flags(x)} if a.flags else clean(x) if a.kind == "house" else clean_interior(x)
                    if not a.flags:
                        c["style_hint"] = hint.get(c["file"])
                    out.write(json.dumps(c) + "\n")
                    n += 1
            out.flush()
            print(f"labelled {n}", flush=True)
    print("done", n)


if __name__ == "__main__" and os.environ.get("LABEL_SELFCHECK"):
    assert parse('notes ["a"] then ```json [{"file": "x.jpg", "house": true}] ``` | `y` |') == [{"file": "x.jpg", "house": True}]
    print("parse ok")
elif __name__ == "__main__":
    main()
