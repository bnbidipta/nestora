"""
Floor-plan part of the image + open dataset (Nestora-Image-Dataset-Spec.md, sections 4, 8, 9): downloads the open
floor-plan / layout datasets with the stdlib (no new packages), checks each one's licence, and writes the spec's
floor-plan rows and training splits. Data stays out of git (data/floorplans/, data/research_only/).

Production (licence passes): ProcTHOR-10K (Apache-2.0), synthetic-bedroom-layouts (CC BY 4.0, layouts only, no meshes),
synthetic-floorplans-furnished-qa (CC BY 4.0), plus the plans already cleaned in data/{resplan,swiss,msd,mlstruct}.
Research only (non-commercial, never in a split): CubiCasa5K (CC BY-NC-SA 4.0), AntPlan and M3DLayout (CC BY-NC 4.0;
M3DLayout's 3 TB renderings are skipped, only its layout JSON is fetched).

  python scripts/fetch_floorplans.py [--skip-download]
Output: data/floorplans/{floorplans_filtered.jsonl, train_layout.jsonl, train_furniture.jsonl, train_3d.jsonl, sources.json}
"""
import argparse
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dataset_filters import NEVER_FOR, licence  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROD, RESEARCH = os.path.join(ROOT, "data", "floorplans"), os.path.join(ROOT, "data", "research_only")
UA = {"User-Agent": "NestoraDatasets/1.0 (open-licence dataset fetch)"}
HF = "https://huggingface.co"

# name -> (kind, where, licence as published, use_for, files to fetch: None = all non-code files)
SOURCES = {
    "procthor_10k": ("github", "allenai/procthor-10k", "Apache-2.0", ["3d", "furniture"], ["train.jsonl.gz", "val.jsonl.gz", "test.jsonl.gz"]),
    "synthetic_bedroom_layouts": ("hf", "Spatial1ntelligence/synthetic-bedroom-layouts", "CC BY 4.0", ["furniture"], None),
    "synthetic_floorplans_qa": ("hf", "jotamunz/synthetic-floorplans-furnished-qa", "CC BY 4.0", ["layout"], None),
    "antplan": ("hf", "OldDelorean/AntPlan", "CC BY-NC 4.0", ["furniture", "layout"], None),
    "m3dlayout": ("hf", "Metaverse-AI-Lab/M3DLayout", "CC BY-NC 4.0", ["3d", "furniture"], ["README.md", "layout_dataset/M3DLayout_json.zip"]),
    "cubicasa5k": ("zenodo", "2613548", "CC BY-NC-SA 4.0", ["layout"], ["cubicasa5k.zip"]),
}
CLEANED = {"resplan": ("CC BY 4.0", "https://github.com/m-agour/ResPlan"),
           "swiss": ("CC BY 4.0", "https://doi.org/10.5281/zenodo.7788422"),
           "msd": ("CC BY 4.0", "https://doi.org/10.4121/e1d89cb5-6872-48fc-be63-aadd687ee6f9"),
           "mlstruct": ("MIT", "https://github.com/MLSTRUCT/MLStructFP")}


def get_json(url):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60))


def download(url, path):
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=600) as r, open(path + ".part", "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    os.replace(path + ".part", path)


def card_licence(kind, where, published):
    """The licence as the source states it now (dataset card / Zenodo record); falls back to the published one."""
    try:
        if kind == "hf":
            return (get_json(f"{HF}/api/datasets/{where}").get("cardData") or {}).get("license") or published
        if kind == "zenodo":
            return get_json(f"https://zenodo.org/api/records/{where}")["metadata"]["license"]["id"]
    except Exception:
        pass
    return published


def fetch(name, spec):
    kind, where, published, use_for, files = spec
    lic_raw = card_licence(kind, where, published)
    lic = licence(lic_raw.replace("cc-", "CC ").replace("-4.0", " 4.0").replace("-sa", "-SA") if "cc-" in lic_raw else lic_raw)
    base = os.path.join(PROD if lic["license_for_production"] else RESEARCH, name)
    if kind == "hf":
        sib = [s["rfilename"] for s in get_json(f"{HF}/api/datasets/{where}").get("siblings", [])]
        files = files or [f for f in sib if not f.endswith((".py", ".gitattributes")) and "/code/" not in f and not f.startswith("code/")]
        for f in files:
            download(f"{HF}/datasets/{where}/resolve/main/{f}", os.path.join(base, f))
    elif kind == "github":
        for f in files:  # the data files are in Git LFS
            download(f"https://media.githubusercontent.com/media/{where}/main/{f}", os.path.join(base, f))
        download(f"https://raw.githubusercontent.com/{where}/main/LICENSE", os.path.join(base, "LICENSE"))
    else:
        for f in files:
            download(f"https://zenodo.org/records/{where}/files/{f}?download=1", os.path.join(base, f))
    print(f"{name}: {lic_raw} -> {'production' if lic['license_for_production'] else 'RESEARCH_ONLY'} ({len(files)} files)", flush=True)
    return {"name": name, "where": where, "license": lic_raw, "license_url": lic["license_url"], "research_only": lic["research_only"],
            "use_for": use_for, "path": os.path.relpath(base, ROOT)}


def plan_row(src, p, lic, url):
    """Spec section 8 floor-plan row for a plan cleaned into data/<src>/clean.jsonl (metric, vector, typed rooms)."""
    types = sorted({r["type"] for r in p["rooms"]})
    return {"item_id": p["id"], "source": src, "source_url": url, "license": lic, "license_url": licence(lic)["license_url"],
            "license_pass": True, "attribution": f"{src} floor plan {p.get('source_id', p['id'])}, {lic}, via {url}",
            "is_ai_render": False, "quality_score": 0.9, "room_count": len(p["rooms"]), "room_types": types,
            "has_dimensions": True, "has_scale": True, "has_north": False, "vector_geometry": True,
            "room_connectivity_graph": False, "use_for": ["layout"], "never_for": NEVER_FOR, "training_split": "train_layout",
            "width_m": p["width_m"], "depth_m": p["depth_m"], "floors": p.get("floors", 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-download", action="store_true")
    a = ap.parse_args()
    os.makedirs(PROD, exist_ok=True)
    srcs = []
    if not a.skip_download:
        for name, spec in SOURCES.items():
            try:
                srcs.append(fetch(name, spec))
            except Exception as ex:  # one source failing is a MISSING entry, not a crash
                srcs.append({"name": name, "where": spec[1], "error": f"{type(ex).__name__}: {str(ex)[:200]}"})
                print(f"{name}: FAILED {ex}", flush=True)
        json.dump(srcs, open(os.path.join(PROD, "sources.json"), "w"), indent=1)
    rows = []
    for src, (lic, url) in CLEANED.items():
        p = os.path.join(ROOT, "data", src, "clean.jsonl")
        if os.path.exists(p):
            rows += [plan_row(src, json.loads(l), lic, url) for l in open(p, encoding="utf-8")]
    with open(os.path.join(PROD, "floorplans_filtered.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
    with open(os.path.join(PROD, "train_layout.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(json.dumps({"item_id": r["item_id"], "source": r["source"]}) + "\n" for r in rows)
    # furniture / 3d splits point at the downloaded production datasets (their own formats, read by the trainers)
    done = json.load(open(os.path.join(PROD, "sources.json"))) if os.path.exists(os.path.join(PROD, "sources.json")) else []
    for split in ("furniture", "3d"):
        with open(os.path.join(PROD, f"train_{split}.jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps({"source": s["name"], "path": s["path"], "license": s["license"]}) + "\n"
                         for s in done if not s.get("research_only", True) and split in s.get("use_for", []))
    print(f"layout rows {len(rows)}; sources {[s['name'] for s in done]}")


if __name__ == "__main__":
    main()
