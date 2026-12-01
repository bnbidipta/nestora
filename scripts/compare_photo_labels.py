"""
How often a candidate labeller agrees with the reference labels (Gemini/Claude) on the same photos.

    python scripts/compare_photo_labels.py data/kaggle/nestora-photo-sample/reference.jsonl data/kaggle/photolabel-out/labels_vlm.jsonl

Per field: agreement over photos where the reference has a value (and, for everything but "house", where both call it a
house). Values are cleaned to the same vocabulary as the labeller first, so off-list answers count as disagreement.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from label_house_photos import VOCAB, clean  # noqa: E402

FIELDS = ["house", "style", "roof_form", "storeys"] + list(VOCAB)


def load(p):
    return {r["file"]: r for r in (json.loads(l) for l in open(p, encoding="utf-8"))}


def main(ref_p, cand_p):
    ref, cand = load(ref_p), {f: clean(r) for f, r in load(cand_p).items() if "raw" not in r}
    unparsed = len(load(cand_p)) - len(cand)
    common = [f for f in ref if f in cand]
    print(f"{len(common)} photos compared ({unparsed} candidate replies unreadable)")
    for k in FIELDS:
        pairs = [(ref[f][k], cand[f][k]) for f in common if ref[f].get(k) is not None
                 and (k == "house" or (ref[f]["house"] and cand[f]["house"]))]
        if not pairs:
            continue
        if k == "wall":  # main wall material
            agree = sum(1 for a, b in pairs if b and a[0] == b[0])
        else:
            agree = sum(1 for a, b in pairs if a == b)
        print(f"  {k:15s} {agree / len(pairs):6.1%}  of {len(pairs)}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
