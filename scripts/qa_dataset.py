"""
QA + scorecard for the image + open dataset (Nestora-Image-Dataset-Spec.md, sections 9 step 5 and 12).
Model QA only (agreed): Gemini re-labels samples blind instead of a human review, and the scorecard says so.

- agreement: 200 kept photos re-labelled; agree when the key field matches (exterior: still a home and same style
  family when both name one; interior: same room type; material: shares a material)
- licence leak: any kept item whose licence does not pass (all of them, not a sample) + 50 sampled skipped items
- AI leak: 50 kept real photos re-checked for is_ai_render
- personal data: phone / e-mail patterns in kept titles and attributions

  python scripts/qa_dataset.py [--no-model]
Output: docs/data/image_scorecard.md (counts only, no images)
"""
import argparse
import json
import os
import random
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import label_house_photos as L  # noqa: E402
from dataset_filters import licence  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PHOTOS = os.path.join(os.path.dirname(ROOT), "nestora-photos")
IMG, PLANS = os.path.join(ROOT, "data", "images"), os.path.join(ROOT, "data", "floorplans")
# phone numbers written as phone numbers (+cc or split groups) and e-mails; bare digit runs are Flickr photo ids, not phones
PII = re.compile(r"(\+\d{1,3}[\s-]\d{2,5}[\s-]?\d{3,}|\b[6-9]\d{4}[\s-]\d{5}\b|\b\d{3}[\s-]\d{3}[\s-]\d{4}\b)|([\w.+-]+@[\w-]+\.[a-z]{2,})")


def relabel(rows, kind):
    out = {}
    for i in range(0, len(rows), 20):
        files = [r["file"] for r in rows[i:i + 20]]
        res = L.ask(os.path.join(PHOTOS, "img"), files) if kind == "house" else L.ask_kind(os.path.join(PHOTOS, "img"), files, kind)
        for x in res:
            if x.get("file") in files:
                out[x["file"]] = L.clean(x) if kind == "house" else L.clean_interior(x)
    return out


def agree(k, new):
    if new is None:
        return False
    if k["kind"] == "house":
        return new["house"] and (not k["style"] or not new.get("style") or new["style"] == k["style"][0])
    if k["kind"] == "interior":
        return new.get("room_type") == k.get("room_type")
    return bool(set(new.get("materials") or []) & set(k.get("materials") or []))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-model", action="store_true", help="skip the Gemini checks (counts and licence checks only)")
    a = ap.parse_args()
    rnd = random.Random(0)
    kept = [json.loads(l) for l in open(os.path.join(IMG, "images_filtered.jsonl"), encoding="utf-8")]
    skipped = json.load(open(os.path.join(IMG, "skipped_reasons.json")))
    raw = [json.loads(l) for l in open(os.path.join(IMG, "images_raw.jsonl"), encoding="utf-8")]
    photos = [k for k in kept if k["kind"] != "render"]
    leak = [k["item_id"] for k in kept if not k.get("license_for_production")]
    by_file = {r["file"]: r for r in raw}
    sk = rnd.sample(sorted(skipped["files"]), min(50, len(skipped["files"])))
    leak_sample = sum(1 for f in sk if licence(by_file[f].get("licence"))["license_pass"] is False and f in {k["file"] for k in kept})
    pii = [k["item_id"] for k in kept if PII.search(f"{k.get('title') or ''} {k.get('attribution') or ''}")]

    agreement = ai_leak = None
    note = "not run (--no-model)"
    if not a.no_model:
        try:
            sample = rnd.sample(photos, min(200, len(photos)))
            new = {}
            for kind in ("house", "interior", "material"):
                new.update(relabel([s for s in sample if s["kind"] == kind], kind))
            agreement = sum(agree(s, new.get(s["file"])) for s in sample) / len(sample)
            real = [p for p in photos if not p["is_ai_render"]]
            ai = rnd.sample(real, min(50, len(real)))
            again = {}
            for kind in ("house", "interior", "material"):
                again.update(relabel([s for s in ai if s["kind"] == kind], kind))
            ai_leak = sum(bool((again.get(s["file"]) or {}).get("is_ai_render")) for s in ai) / len(ai)
            note = f"Gemini ({L.MODEL}) re-labelled {len(sample)} kept + {len(ai)} for AI leak; model QA, not human review"
        except Exception as ex:  # quota or sign-in: the scorecard still gets the counts
            note = f"model QA failed: {type(ex).__name__} {str(ex)[:160]}"

    srcs = json.load(open(os.path.join(PLANS, "sources.json"))) if os.path.exists(os.path.join(PLANS, "sources.json")) else []
    plans = sum(1 for _ in open(os.path.join(PLANS, "floorplans_filtered.jsonl"))) if os.path.exists(os.path.join(PLANS, "floorplans_filtered.jsonl")) else 0
    plan_src = Counter(json.loads(l)["source"] for l in open(os.path.join(PLANS, "floorplans_filtered.jsonl"))) if plans else Counter()
    split = lambda d, s: sum(1 for _ in open(os.path.join(d, f"train_{s}.jsonl"))) if os.path.exists(os.path.join(d, f"train_{s}.jsonl")) else 0
    styles = Counter(s for k in photos for s in k["style"]).most_common(8)
    mats = Counter(m for k in photos for m in k["materials"]).most_common(8)
    pf = lambda ok: "PASS" if ok else "FAIL"
    lines = [
        "# Image + open dataset scorecard",
        "",
        f"QA: {note}.",
        "",
        "| | images | floor plans |", "|---|---|---|",
        f"| Fetched | {len(raw)} | {plans} cleaned + {len(srcs)} downloaded datasets |",
        f"| Kept | {len(kept)} ({len(photos)} photos, {len(kept) - len(photos)} own renders) | {plans} |",
        f"| Skipped | {len(skipped['files'])} | - |",
        "",
        "Skipped reasons: " + ", ".join(f"{k} {v}" for k, v in sorted(skipped["counts"].items(), key=lambda x: -x[1])),
        "",
        "| Check | Result | Target |", "|---|---|---|",
        f"| Model agreement on 200 kept | {'-' if agreement is None else f'{agreement:.0%} ' + pf(agreement >= 0.9)} | >= 90% |",
        f"| Licence leak (all kept + 50 skipped) | {len(leak) + leak_sample} {pf(not leak and not leak_sample)} | 0 |",
        f"| AI leak on 50 kept | {'-' if ai_leak is None else f'{ai_leak:.0%} ' + pf(ai_leak <= 0.05)} | <= 5% |",
        f"| Personal-data patterns in kept text | {len(pii)} {pf(not pii)} | 0 |",
        "",
        "Splits: " + ", ".join(f"train_{s} {split(IMG, s)}" for s in ("taste", "color", "material", "render_negative")) + ", "
        + ", ".join(f"train_{s} {split(PLANS, s)}" for s in ("layout", "furniture", "3d")),
        "",
        "Image sources: " + ", ".join(f"{k} {v}" for k, v in Counter(k["source"] for k in kept).items()),
        f"Floor-plan sources: " + ", ".join(f"{k} {v}" for k, v in plan_src.items()),
        "Top styles: " + ", ".join(f"{s} {n}" for s, n in styles),
        "Top materials: " + ", ".join(f"{m} {n}" for m, n in mats),
        "",
        "Downloaded datasets:",
        *[f"- {s['name']}: {s.get('license', '?')} -> {'RESEARCH_ONLY' if s.get('research_only') else 'production'}"
          + (f" (FAILED: {s['error']})" if s.get("error") else "") for s in srcs],
        "",
        "MISSING:",
        "- Reddit: dropped. Reddit's Responsible Builder Policy needs approval for API access, a contract for commercial use,"
        " and written permission for AI training.",
        "- Unsplash Lite: internal-use-only terms (no redistribution, indemnity); not used.",
        "- Mumbai-specific interiors with an open licence are scarce; a local shoot or partner would fill it.",
        "- ResPlan: CC BY 4.0 covers the annotations; the authors do not claim rights over the underlying listing layouts.",
        "",
        "RESEARCH_ONLY (never in a production split): CubiCasa5K (CC BY-NC-SA 4.0), AntPlan (CC BY-NC 4.0), "
        "M3DLayout (CC BY-NC 4.0, layout JSON only).",
    ]
    os.makedirs(os.path.join(ROOT, "docs", "data"), exist_ok=True)
    open(os.path.join(ROOT, "docs", "data", "image_scorecard.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
