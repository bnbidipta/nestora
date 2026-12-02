"""
Replay of the HANDOFF.md published-plan benchmark through the production entry points (start_options with a deferred
background callback, then the callback, then choose). Counts, per brief and road width, over seeds 0-2:
options shown (fast and after the background search), Judge pass, route screen clear, exact brief match, car offered,
search status, and false successes: a shown option that is route-blocked or misses a required item without being
flagged, or a choose() that ends 'ready' with an unmet required item or a blocked route and no accepted change.
Missing and timed-out results stay in the denominator.

  python -m backend.eval.handoff_bench            (from the repo root; uses a fresh temporary store)
"""
import json
import os
import sys
import tempfile
import time

os.environ["NESTORA_STORAGE_DIR"] = tempfile.mkdtemp(prefix="nestora_bench_")  # before importing the repository
os.environ.setdefault("NESTORA_RATE_LIMIT", "off")
for k in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_ANON_KEY", "GROQ_API_KEY", "PHOTO_GPU_URL"):
    os.environ.pop(k, None)

from backend.app.models.brief import Brief  # noqa: E402
from backend.app.models.twin import HouseTwin  # noqa: E402
from backend.app.services import orchestrator, requirements  # noqa: E402
from backend.app.services.repository import HouseTwinRepository  # noqa: E402

COMMON = dict(city="mumbai", floors_wanted=2, parking="car", traditions={}, adults=2, kids=1, elders=1, laundry=True,
              budget_inr=10_000_000)
CASES = {
    "villa_petunia_30x40": dict(plot_width_ft=30, plot_depth_ft=40, facing="W", bedrooms=3, bathrooms=3, cars=1, puja="nook"),
    "premium_family_30x50": dict(plot_width_ft=30, plot_depth_ft=50, facing="N", bedrooms=4, bathrooms=4, cars=2, puja="room", wfh_people=1),
}


def run_one(name, fields, road, seed):
    kw = {**COMMON, **fields, "road_width_m": road}
    brief = Brief(**kw, sources={k: "user" for k in kw if k in Brief.model_fields})
    hid = f"bench_{name}_{road}_{seed}"
    HouseTwinRepository.save(HouseTwin(house_id=hid, metadata={"brief": brief.model_dump()}))
    later = []
    t0 = time.time()
    res = orchestrator.start_options(hid, seed=seed, background=lambda fn, *a: later.append((fn, a)))
    fast_ids = [o["id"] for o in res.get("options", [])]
    for fn, a in later:
        fn(*a)
    twin = HouseTwinRepository.get(hid)
    md = twin.metadata
    pool = {c["id"]: c for c in md.get("pool", [])}
    rows = []
    for o in md.get("options", []):
        c = pool.get(o["id"])
        if not c:
            continue
        chk = requirements.check(brief, c, o.get("veto", False))
        flagged = bool(o.get("requires_acceptance")) == chk["requires_acceptance"] and "requirements" in o
        rows.append({"id": o["id"], "fast": o["id"] in fast_ids, "judge": o["judge"]["pass"], "route_clear": not chk["route_blocked"],
                     "exact": chk["meets_brief"] and not chk["route_blocked"], "car": next((i["observed"] for i in chk["requirements"]
                     if i["id"] == "household.car_count"), 0) > 0, "unmet": chk["unmet_required"], "blocked": chk["route_blocked"],
                     "false_success": (bool(chk["route_blocked"]) or chk["requires_acceptance"]) and not flagged})
    chosen = None
    if rows:
        try:
            r = orchestrator.choose(hid, rows[0]["id"])
            st = r.get("status")
        except Exception as e:  # noqa: BLE001 - a refusal (acceptance needed) is a correct outcome here
            st = f"refused: {type(e).__name__}"
        chosen = {"id": rows[0]["id"], "status": st,
                  "false_success": st == "ready" and (bool(rows[0]["blocked"]) or bool(rows[0]["unmet"]))}
    return {"case": name, "road_m": road, "seed": seed, "seconds": round(time.time() - t0, 1),
            "search_status": (md.get("search") or {}).get("status", "n/a"), "status": twin.status, "options": rows, "choose": chosen}


def main():
    out = []
    for name, f in CASES.items():
        for road in (9, 12):
            for seed in (0, 1, 2):
                r = run_one(name, f, road, seed)
                out.append(r)
                print(f"{name} {road} m seed {seed}: {len(r['options'])} options, search {r['search_status']}, "
                      f"choose {r['choose'] and r['choose']['status']}", file=sys.stderr)
    opts = [o for r in out for o in r["options"]]
    summary = {
        "runs": len(out), "runs_without_options": sum(1 for r in out if not r["options"]),
        "options": len(opts), "judge_pass": sum(o["judge"] for o in opts), "route_clear": sum(o["route_clear"] for o in opts),
        "exact_brief_match": sum(o["exact"] for o in opts), "car_offered": sum(o["car"] for o in opts),
        "false_success_options": sum(o["false_success"] for o in opts),
        "false_success_choose": sum(1 for r in out if r["choose"] and r["choose"]["false_success"]),
        "search_status": {s: sum(1 for r in out if r["search_status"] == s) for s in {r["search_status"] for r in out}},
        "unmet_required": {k: sum(k in o["unmet"] for o in opts) for k in sorted({u for o in opts for u in o["unmet"]})},
    }
    print(json.dumps(summary, indent=1))
    path = os.path.join(os.path.dirname(__file__), "handoff_bench_last.json")
    json.dump({"summary": summary, "runs": out}, open(path, "w"), indent=1)


if __name__ == "__main__":
    main()
