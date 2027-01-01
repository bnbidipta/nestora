"""
Orchestrator: brief -> candidate pool -> (derive -> Judge -> traditions -> rank) per candidate
-> 4-at-a-time keep/replace loop -> chosen design written to the House Twin.

Stages are plain functions; the Judge gates every candidate (failing candidates are never shown).
Generators: A = template arrangements + row fitter (generator.py), B = LLM topology proposer (llm.py),
C1 = learned ranker (rank.py).
"""
import json
import copy
import logging
import random
from concurrent.futures import ThreadPoolExecutor
import time
from typing import Any, Dict, List, Optional, Tuple

from backend.app.models.brief import Brief
from backend.app.models.twin import HouseTwin
from backend.app.services import derive, generator, jobs, layoutgen, llm, look, pack, rank, requirements, traditions
from backend.app.services.judge import JudgeService
from backend.app.services.repository import HouseTwinRepository

log = logging.getLogger(__name__)
SHOW = 4
POOL_KEEP = 20
FT = 0.3048


def brief_of(twin: HouseTwin) -> Brief:
    """The brief designs are made from: the family's own, or the compact variant the search fell back to (stored apart,
    so the family's brief is never rewritten by the search)."""
    md = twin.metadata
    return Brief(**(md.get("search_brief") or md.get("brief", {})))


class AcceptanceRequired(ValueError):
    """Choosing this option changes something the family asked for; they must accept exactly those changes."""
    def __init__(self, detail: Dict[str, Any]):
        super().__init__(detail["message"])
        self.detail = detail


def _preview(c: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Compact geometry (ft) for drawing option thumbnails."""
    return [{"f": r["floor"], "id": r["id"], "t": r["type"], "x": round(r["x"] / FT, 1), "y": round(r["y"] / FT, 1),
             "w": round(r["w"] / FT, 1), "d": round(r["d"] / FT, 1)} for r in c["layout"]["rooms"]]


def evaluate(brief: Brief, c: Dict[str, Any], prefs: Dict[str, float]) -> Dict[str, Any]:
    twin = HouseTwin(house_id="eval")
    derive.apply(twin, brief, c, engines=False)
    judge = JudgeService.validate_house(twin)
    trad = traditions.evaluate(c, brief.facing, brief.traditions)
    req = requirements.check(brief, c, trad["veto"], twin)  # with the twin: columns in the car bay are checked too
    s = rank.score(brief, c, prefs, trad["score"], len(judge.warnings), req, twin.geometry, twin.checks)
    tier = twin.metadata["boq"]["tiers"][brief.tier]
    return {
        "id": c["id"], "pass": judge.passed and not trad["veto"], "judge": judge.to_dict(), "veto": trad["veto"],
        # eligible: may be shown and chosen at all (Judge pass and every room on the route screen); the brief check
        # below says whether it is the family's house or a compromise they would have to accept
        "eligible": judge.passed and not req["route_blocked"], "tradition_relaxed": bool(trad["veto"]),
        "requirements": req["requirements"], "meets_brief": req["meets_brief"] and not req["route_blocked"],
        "requires_acceptance": req["requires_acceptance"], "unmet_required": req["unmet_required"],
        "route_blocked": req["route_blocked"],
        "compromises": [requirements.describe(i) for i in req["requirements"] if i["status"] == "unmet"],
        "traditions": {k: {"mode": v["mode"], "score": v["score"]} for k, v in trad["packs"].items()},
        "score": s,
        "summary": {
            "floors": c["floors"], "parking": c["strategy"]["parking"], "stilt": c["strategy"]["stilt"],
            "arrangement": c["arrangement"], "built_up_sqft": twin.metadata["fsi_built_up_sqft"],
            "fsi_used": twin.metadata["fsi_used"],
            "bedrooms": sum(1 for f in twin.floors for r in f.rooms if (r.type or "").startswith("bedroom")),
            "cost_inr": {k: tier[k]["total"] for k in ("low", "expected", "high")},
            "dropped": c["layout"]["dropped"],
            "compact": brief.compact,
            "envelope_ft": [twin.metadata["envelope_width_ft"], twin.metadata["envelope_depth_ft"]],
        },
        "preview": _preview(c),
        "look": twin.metadata["look"],
    }


LEARNED = True  # add the learned layout generator's arrangement to the pool
SOLVE = 3  # the best generator layouts are re-solved by the constraint solver (reachability, store/puja kept, stacked baths)
VARIANTS = 4  # layouts tried per strategy/arrangement/mirror; the most realistic is kept


def _learned_arrangements(brief: Brief) -> List[Dict[str, Any]]:
    """Room types per floor for the brief's first strategy -> learned arrangement (None if the model isn't installed)."""
    try:
        r = pack.for_brief(brief)
        st = generator.strategies(brief, r)[0]
        prog = generator.program(brief, r, st["floors"], st["parking"], st["stilt"])
        floors: Dict[int, List[str]] = {}
        for rm in prog:
            floors.setdefault(rm["floor"], []).append(rm["type"])
        return layoutgen.arrangements(floors, brief.plot_width_ft / brief.plot_depth_ft)
    except Exception:  # learned proposals are optional; never block generation
        log.warning("learned arrangement failed", exc_info=True)
        return []


def _hints(scored) -> Dict[str, Dict[str, Any]]:
    """The generator's best layout per strategy: the solver's starting points."""
    best: Dict[str, Dict[str, Any]] = {}
    for c, e in sorted(scored, key=lambda x: -x[1]["score"]["total"]):
        best.setdefault(str(c["strategy"]), c)
    return best


def _solved(brief: Brief, prefs: Dict[str, float], scored, seed: int, on_each=None,
            report: Optional[Dict[str, Any]] = None) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Merge: the generator's best layouts (one per strategy) become hints for the solver, which returns guaranteed
    versions of them; with no usable generator layout, the solver works from the brief alone. The requested scheme is
    always searched. Library plans are used alone only when one of them meets the brief; otherwise the solver still
    runs, so a compromised library plan never hides an exact solver result. `report` receives every attempt's outcome."""
    from backend.app.services import solver
    best = _hints(scored)
    r = pack.for_brief(brief)
    strats = generator.strategies(brief, r)
    asked = strats[0]
    jobs = list(best.values())
    if str(asked) not in best:  # the family's own scheme is searched even when the generator found nothing for it
        jobs.insert(0, {"strategy": asked})
    else:
        jobs.sort(key=lambda h: str(h["strategy"]) != str(asked))
    jobs = jobs[:SOLVE] or [{"strategy": st} for st in strats[:SOLVE]]
    rng = random.Random(seed)
    attempts: List[Dict[str, Any]] = []
    if report is not None:
        report["attempts"] = attempts
    from backend.app.services import library
    try:  # pre-solved plans fitted to this plot (milliseconds)
        lib = library.plans(brief, strats, random.Random(seed))
    except Exception as e:  # noqa: BLE001 - recorded, never hidden
        log.warning("plan library failed", exc_info=True)
        attempts.append({"source": "library", "status": "error", "why": f"{type(e).__name__}: {e}"})
        lib = []
    out = [(c, evaluate(brief, c, prefs)) for c in lib]
    if lib:
        attempts.append({"source": "library", "status": "feasible", "plans": len(lib)})
    exact = any(e["eligible"] and e["meets_brief"] for _, e in out)
    if on_each:
        for i, x in enumerate(out):
            on_each(x, len(out) - i - 1 + (0 if exact else len(jobs)))
    if exact:
        return out
    found = []
    for i, h in enumerate(jobs):  # sequential: building CP-SAT models from threads is not safe
        res = solver.solve_ex(brief, h["strategy"], random.Random(seed + i), hint=h if "layout" in h else None)
        attempts.append({"source": "solver", "strategy": h["strategy"], "asked": str(h["strategy"]) == str(asked),
                         "status": res["status"], "scope": res.get("scope", {}), "why": res.get("why", "")})
        item = (res["candidate"], evaluate(brief, res["candidate"], prefs)) if res["candidate"] else None
        if item:
            found.append(item)
        if on_each:
            on_each(item, len(jobs) - i - 1)
    rng.shuffle(found)
    return out + found


def search_status(options: List[Dict[str, Any]], report: Optional[Dict[str, Any]], pending: int = 0) -> Dict[str, Any]:
    """What the search established: match (an option meets the brief), searching, compromise_only (the family's scheme
    was found but only without something they asked for), infeasible (proved under the encoded model, with scope),
    search_limit, busy or error. Only the family's own scheme decides infeasible/search_limit."""
    if any(o.get("eligible") and o.get("meets_brief") for o in options):
        return {"status": "match"}
    if pending:
        return {"status": "searching"}
    att = [a for a in (report or {}).get("attempts", []) if a.get("asked")]
    if not att:
        return {"status": "compromise_only" if options else "no_match"}
    a = next((x for x in att if x["status"] == "feasible"), None) or next((x for x in att if x["status"] == "search_limit"), None) \
        or next((x for x in att if x["status"] in ("busy", "error")), None) or att[0]
    st = "compromise_only" if a["status"] == "feasible" else a["status"]
    return {"status": st, "why": a.get("why", ""), "scope": a.get("scope", {})}


def _fast(brief: Brief, prefs: Dict[str, float], seed: int) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Generator candidates, scored (a few seconds); the solver adds guaranteed layouts afterwards."""
    extra = []
    if any(v != "off" for v in brief.traditions.values()):
        extra.append(traditions.arrangement_for(brief.facing, brief.traditions))
    proposal = llm.propose_arrangement(brief)
    if proposal:
        extra.append(proposal)
    if LEARNED:
        extra.extend(_learned_arrangements(brief))
    cands = generator.candidates(brief, n=24, seed=seed, extra_arrangements=extra, score=rank.realism, variants=VARIANTS)
    return [(c, evaluate(brief, c, prefs)) for c in cands]


def _rank(scored: List[Tuple[Dict[str, Any], Dict[str, Any]]]) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Eligible options only (Judge pass and route screen clear); the family's exact brief first, then by score."""
    good = [x for x in scored if x[1]["eligible"] and not x[1]["veto"]]
    if len(good) < SHOW:  # strict traditions vetoed most layouts: top up with the closest, flagged (tradition_relaxed)
        good = good + [x for x in scored if x[1]["eligible"] and x[1]["veto"]]
    good.sort(key=lambda x: (not x[1]["meets_brief"], -x[1]["score"]["total"]))
    return good


def _pool(brief: Brief, prefs: Dict[str, float], seed: int) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    scored = _fast(brief, prefs, seed)
    return _rank(scored + _solved(brief, prefs, scored, seed))


def _sig(c: Dict[str, Any]) -> tuple:
    return (str(c["strategy"]), c["arrangement"], c["layout"]["stair_left"])


def _diverse(items: List[Tuple[Dict[str, Any], Dict[str, Any]]], k: int, exclude: set) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Best-first, but each pick must differ from earlier picks in strategy, arrangement or mirroring."""
    out, sigs = [], set()
    for c, e in items:
        if c["id"] in exclude:
            continue
        sig = _sig(c)
        if sig in sigs:
            continue
        sigs.add(sig)
        out.append((c, e))
        if len(out) == k:
            return out
    for c, e in items:  # top up if not enough distinct ones
        if len(out) == k:
            break
        if c["id"] not in exclude and all(c["id"] != o[0]["id"] for o in out):
            out.append((c, e))
    return out


def plot_check(w_ft: float, d_ft: float, road_m: float, city: str = "mumbai") -> Dict[str, Any]:
    """Can the smallest home (one storey, one bedroom, compact rooms) fit this plot at all? Checked before the questionnaire
    goes on, so a too-small plot is flagged where it is entered."""
    from backend.app.services import pack
    W, D = w_ft * FT, d_ft * FT
    r = pack.rules(W, D, road_m, city)
    env = pack.envelope(W, D, r)
    b = Brief(plot_width_ft=w_ft, plot_depth_ft=d_ft, road_width_m=road_m, city=city, floors_wanted=1, singles=1, couples=0,
              bedrooms=1, puja="none", parking="two_wheeler", compact=True)
    need = sum(x["min_area"] for x in generator.program(b, r, 1, "two_wheeler", False) if x["prio"] == 1)
    have = min(env["width_m"] * env["depth_m"], W * D * r["fsi_max"])
    ok = have >= need and min(env["width_m"], env["depth_m"]) >= r["habitable_min_width_m"]
    return {"ok": ok, "buildable_m2": round(env["width_m"] * env["depth_m"], 1), "need_m2": round(need, 1),
            "envelope_m": [round(env["width_m"], 2), round(env["depth_m"], 2)], "reason": "" if ok else infeasible_reason(b)}


def infeasible_reason(brief: Brief) -> str:
    from backend.app.services import pack
    W, D = brief.plot_width_ft * FT, brief.plot_depth_ft * FT
    r = pack.for_brief(brief)
    env = pack.envelope(W, D, r)
    return (f"After the required setbacks ({r['setback_front_m']} m front, {r['setback_side_m']} m sides, {r['setback_rear_m']} m rear) "
            f"the buildable area is only {env['width_m']:.1f} × {env['depth_m']:.1f} m. That is too small to fit a stair and "
            f"code-minimum rooms (habitable rooms {r['habitable_min_m2']} m², at least {r['habitable_min_width_m']} m wide). "
            "Options: a row-house or gaothan plot with relaxed side setbacks, a single-storey studio, or a larger plot. "
            "An architect can check whether your plot qualifies for relaxations.")


FAST_SHOW = 2  # shown at once from the generator; the solver's designs join as they finish


def start_options(house_id: str, seed: Optional[int] = None, background=None) -> Dict[str, Any]:
    """With `background` (a task runner), returns the first options in seconds and adds solved ones later
    (metadata.pending counts the solver jobs left); without it, waits for everything."""
    twin = _get(house_id)
    brief = brief_of(twin)
    seed = seed if seed is not None else random.randrange(1 << 30)
    prefs = twin.metadata.get("prefs", {})
    twin.metadata.pop("search_brief", None)
    scored = _fast(brief, prefs, seed)
    # compact rooms only after the full search (solver included) finds nothing at standard sizes, below
    fast = _rank(scored)
    rev = twin.metadata.get("brief_revision", 0)
    if background and len(fast) >= FAST_SHOW:
        shown = _diverse(fast, FAST_SHOW, set())
        look.assign(brief, [c for c, _ in shown])
        shown = [(c, evaluate(brief, c, prefs)) for c, _ in shown]
        opts = [e for _, e in shown]
        twin.metadata.update({
            "pool": [c for c, _ in fast[:POOL_KEEP]] + [c for c, _ in shown if c not in [g[0] for g in fast[:POOL_KEEP]]],
            "options": opts, "round": 1, "seed": seed, "prefs": prefs, "pending": SOLVE,
            "labels": twin.metadata.get("labels", []), "seen": [c["id"] for c, _ in shown],
            "search": search_status(opts, None, SOLVE),
        })
        twin.status = "choosing"
        if jobs.remote():  # the worker has only the saved house: keep the solver's starting points with it
            twin.metadata["solve_hints"] = list(_hints(scored).values())
        HouseTwinRepository.save(twin)
        if jobs.remote():
            jobs.send("solve", house_id=house_id, seed=seed)
        else:
            background(_add_solved, house_id, brief, prefs, scored, fast, seed)
        return {"success": True, "status": "choosing", "round": 1, "options": opts, "pool_size": len(fast),
                "pending": SOLVE, "search_status": twin.metadata["search"]["status"], "search": twin.metadata["search"],
                "brief_revision_id": rev}
    report: Dict[str, Any] = {}
    good = _rank(scored + _solved(brief, prefs, scored, seed, report=report))
    if not good and not brief.compact:
        cb = brief.model_copy(update={"compact": True})
        cs = _fast(cb, prefs, seed)
        report2: Dict[str, Any] = {}
        good = _rank(cs + _solved(cb, prefs, cs, seed, report=report2))
        if good:
            brief, report = cb, report2
            twin.metadata["search_brief"] = cb.model_dump()
    if not good:
        st = search_status([], report)
        if st["status"] == "compromise_only":
            st = {"status": "no_match", "why": "Layouts were found but none passed the checks with every room reachable."}
        twin.status = "infeasible" if st["status"] == "infeasible" else "no_match"
        reason = st.get("why") or ""
        if st["status"] == "infeasible" and (st.get("scope") or {}).get("buildable_m2") is not None:
            reason = f"{reason} {infeasible_reason(brief)}"
        twin.metadata["infeasible_reason"] = reason.strip() or infeasible_reason(brief)
        twin.metadata["search"] = st
        HouseTwinRepository.save(twin)
        return {"success": False, "status": twin.status, "reason": twin.metadata["infeasible_reason"], "options": [],
                "search_status": st["status"], "search": st, "brief_revision_id": rev}
    shown = _diverse(good, SHOW, set())
    look.assign(brief, [c for c, _ in shown])
    shown = [(c, evaluate(brief, c, prefs)) for c, _ in shown]
    opts = [e for _, e in shown]
    st = search_status(opts, report)
    twin.metadata.update({
        "pool": [c for c, _ in good[:POOL_KEEP]] + [c for c, _ in shown if c not in [g[0] for g in good[:POOL_KEEP]]],
        "options": opts, "round": 1, "seed": seed, "prefs": prefs,
        "labels": twin.metadata.get("labels", []), "seen": [c["id"] for c, _ in shown], "search": st,
    })
    twin.status = "choosing"
    HouseTwinRepository.save(twin)
    return {"success": True, "status": "choosing", "round": 1, "options": opts, "pool_size": len(good),
            "search_status": st["status"], "search": st, "brief_revision_id": rev}


def _add_solved(house_id: str, brief: Brief, prefs: Dict[str, float], scored, fast, seed: int) -> None:
    """Background: each solver design joins the board as a new card (cards already shown never change);
    then the board is topped up from the fast pool. Stops if the user has moved on (new round or chosen)."""
    def live(t) -> bool:  # the user is still on this board: an older search never writes over a newer one
        return t.status == "choosing" and t.metadata.get("seed") == seed and t.metadata.get("round") == 1

    def add(found, left):
        def fn(twin):
            if not live(twin):
                return False
            md = twin.metadata
            pool = {c["id"]: c for c in md.get("pool", [])}
            shown = [pool[o["id"]] for o in md["options"] if o["id"] in pool]
            if found and found[1]["eligible"] and len(md["options"]) < SHOW and _sig(found[0]) not in {_sig(c) for c in shown}:
                c = copy.deepcopy(found[0])
                look.assign(brief, [c], [o.get("look", {}).get("archetype") for o in md["options"]])
                md["options"].append(evaluate(brief, c, prefs))
                md["pool"].append(c)
                md["seen"].append(c["id"])
            md["pending"] = left
        HouseTwinRepository.update(house_id, fn)

    report: Dict[str, Any] = {}
    try:
        _solved(brief, prefs, scored, seed, on_each=add, report=report)
    finally:  # top up to SHOW from the fast pool, distinct from what is shown
        def top_up(twin):
            if not live(twin):
                return False
            md = twin.metadata
            pool = {c["id"]: c for c in md.get("pool", [])}
            have = {o["id"] for o in md["options"]}
            sigs = {_sig(pool[i]) for i in have if i in pool}
            for c, _ in fast:
                if len(md["options"]) >= SHOW:
                    break
                if c["id"] not in have and _sig(c) not in sigs:
                    look.assign(brief, [c], [o.get("look", {}).get("archetype") for o in md["options"]])
                    md["options"].append(evaluate(brief, c, prefs))
                    md["seen"].append(c["id"])
                    sigs.add(_sig(c))
            md["pending"] = 0
            md["search"] = search_status(md["options"], report)
        HouseTwinRepository.update(house_id, top_up)


def resume_solved(house_id: str, seed: int) -> None:
    """Worker side of the solver job (jobs.py): the saved hints and pool stand in for start_options' in-memory lists.
    The hints are each strategy's best, so _solved picks the same starting points."""
    twin = _get(house_id)
    brief, prefs, md = brief_of(twin), twin.metadata.get("prefs", {}), twin.metadata
    cands = {c["id"]: c for c in md.get("solve_hints", []) + md.get("pool", [])}
    scored = [(c, evaluate(brief, c, prefs)) for c in cands.values()]
    _add_solved(house_id, brief, prefs, scored, _rank(scored), seed)


def resume_structure(house_id: str, run: str) -> None:
    """Worker side of the structural design job (jobs.py)."""
    _design_structure(house_id, brief_of(_get(house_id)), run)


def select(house_id: str, keep: List[str], discard: List[str]) -> Dict[str, Any]:
    """Records keep/discard labels, updates preference weights, replaces discarded options."""
    twin = _get(house_id)
    brief = brief_of(twin)
    md = twin.metadata
    pool = {c["id"]: c for c in md.get("pool", [])}
    current = {e["id"]: e for e in md.get("options", [])}
    keep = [k for k in keep if k in current]
    discard = [d for d in discard if d in current and d not in keep]
    from backend.app.services import geometry
    feats = lambda c: rank.features(c, geometry.build(brief, c))  # from the placed doors and spaces, as when ranked
    kept_f = [feats(pool[k]) for k in keep if k in pool]
    disc_f = [feats(pool[d]) for d in discard if d in pool]
    prefs = rank.update(md.get("prefs", {}), kept_f, disc_f)
    if brief.consent_training and (kept_f or disc_f):  # anonymous plan features of what was kept and discarded
        md["choices"] = (md.get("choices", []) + [{"kept": kept_f, "discarded": disc_f}])[-50:]
    rng = random.Random(md.get("seed", 0) + md.get("round", 1))
    seen = set(md.get("seen", []))
    new: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for _ in discard:
        found = None
        for _attempt in range(8):  # mutate a kept option first: "more like this one"
            if not keep:
                break
            child = generator.mutate(brief, pool[rng.choice(keep)], rng)
            if child and child["id"] not in seen:
                ev = evaluate(brief, child, prefs)
                if ev["eligible"] and not ev["veto"]:
                    found = (child, ev)
                    break
        if not found:  # fall back to the best unseen pool candidate under the updated preferences
            rest = [(c, evaluate(brief, c, prefs)) for cid, c in pool.items() if cid not in seen]
            rest = [x for x in rest if x[1]["eligible"] and not x[1]["veto"]]
            rest.sort(key=lambda x: (not x[1]["meets_brief"], -x[1]["score"]["total"]))
            found = rest[0] if rest else None
        if found:
            look.assign(brief, [found[0]], [current[k].get("look", {}).get("archetype") for k in keep] + [n[0].get("look_archetype") for n in new])
            found = (found[0], evaluate(brief, found[0], prefs))
            new.append(found)
            seen.add(found[0]["id"])
            pool[found[0]["id"]] = found[0]
    options = [evaluate(brief, pool[k], prefs) for k in keep] + [e for _, e in new]
    if not options:
        options = [current[k] for k in current]
    md["labels"] = md.get("labels", []) + [{"round": md.get("round", 1), "keep": keep, "discard": discard}]
    md.update({"pool": list(pool.values())[-60:], "options": options, "round": md.get("round", 1) + 1, "prefs": prefs, "seen": sorted(seen)})
    HouseTwinRepository.save(twin)
    return {"success": True, "status": "choosing", "round": md["round"], "options": options, "prefs": prefs,
            "exhausted": len(new) < len(discard)}


def choose(house_id: str, cand_id: str, accept: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Commit an option. One that changes something the family asked for needs `accept`: {brief_revision, candidate_id,
    items} naming exactly those changes for this brief revision and this option."""
    twin = _get(house_id)
    brief = brief_of(twin)
    cand = next((c for c in twin.metadata.get("pool", []) if c["id"] == cand_id), None)
    if not cand:
        raise ValueError("That option is no longer available.")
    rev = twin.metadata.get("brief_revision", 0)
    req = requirements.check(brief, cand, traditions.evaluate(cand, brief.facing, brief.traditions)["veto"])
    if req["requires_acceptance"]:
        want = sorted(req["unmet_required"])
        a = accept or {}
        if not (a.get("brief_revision") == rev and a.get("candidate_id") == cand_id and sorted(a.get("items") or []) == want):
            raise AcceptanceRequired({
                "message": "This option changes something you asked for. Confirm these changes to choose it.",
                "brief_revision": rev, "candidate_id": cand_id, "items": want,
                "changes": [requirements.describe(i) for i in req["requirements"] if i["id"] in want]})
        twin.metadata["accepted_changes"] = {"brief_revision": rev, "candidate_id": cand_id, "items": want, "at": time.time()}
    else:
        twin.metadata.pop("accepted_changes", None)
    return _commit(twin, brief, cand, [f"Option {cand_id} chosen by the user."])


VERSIONS = 10


REQ_IGNORE = ("exterior", "styles", "styles_locked", "free_text", "extracted", "consent_training")


def _persist_brief(twin: HouseTwin, brief: Brief) -> None:
    """An accepted change to the brief (a what-if the family applied, a restored version, exterior choices) becomes the
    brief; the revision moves on only when something a requirement reads changed, so it invalidates old acceptances."""
    md = twin.metadata
    old = md.get("brief") or {}
    new = {**brief.model_dump(), "overrides": old.get("overrides", {})}
    if md.get("search_brief"):  # compact fallback in use: keep the family's own compact flag in their brief
        md["search_brief"] = new
        new = {**new, "compact": old.get("compact", False)}
    if {k: v for k, v in new.items() if k not in REQ_IGNORE} != {k: v for k, v in old.items() if k not in REQ_IGNORE}:
        md["brief_revision"] = md.get("brief_revision", 0) + 1
    md["brief"] = new


def _commit(twin: HouseTwin, brief: Brief, cand: Dict[str, Any], trace: List[str], persist_brief: bool = False) -> Dict[str, Any]:
    if persist_brief:
        _persist_brief(twin, brief)
    prev = twin.metadata.get("chosen_candidate")
    if prev:  # keep the design this one replaces, so it can be restored
        twin.metadata["versions"] = ([{"note": twin.metadata.get("last_note", "Earlier design"), "at": time.time(),
                                       "brief": twin.metadata.get("brief"), "cand": prev}] + twin.metadata.get("versions", []))[:VERSIONS]
    twin.metadata["last_note"] = trace[-1] if trace else "Design"
    twin.metadata["design_revision"] = twin.metadata.get("design_revision", 0) + 1  # results and reviews bind to it
    decisions = derive.apply(twin, brief, cand)
    trace.append(f"Derived structure ({len(twin.structure.columns)} columns, {twin.structure.foundation.type}), MEP and BOQ.")
    trad = traditions.evaluate(cand, brief.facing, brief.traditions)
    judge = JudgeService.validate_house(twin)
    twin.metadata["final_judge"] = judge.to_dict()
    twin.metadata["traditions"] = trad["packs"]
    twin.metadata["chosen"] = cand["id"]
    twin.metadata["chosen_candidate"] = cand
    twin.metadata.pop("pool", None)  # keep the stored twin small once a design is chosen
    # ready only with the Judge passed, every room on the route screen, and the family's brief met or its changes accepted
    req = requirements.check(brief, cand, trad["veto"], twin)
    acc = twin.metadata.get("accepted_changes") or {}
    accepted = acc.get("brief_revision") == twin.metadata.get("brief_revision", 0) and set(req["unmet_required"]) <= set(acc.get("items", []))
    reasons = []
    if not judge.passed:
        reasons.append("A code check failed: " + (judge.failures[0]["message"] if judge.failures else "see the review."))
    if req["route_blocked"]:
        reasons.append(f"Not reachable from {req['route_start'] or 'the entrance'}: {', '.join(req['route_blocked'])}.")
    if req["requires_acceptance"] and not accepted:
        reasons.append("Changes you asked for that are not accepted: " + "; ".join(
            requirements.describe(i) for i in req["requirements"] if i["id"] in req["unmet_required"]) + ".")
    twin.metadata["requirements"] = {**req, "accepted": bool(req["unmet_required"]) and accepted,
                                     "brief_revision": twin.metadata.get("brief_revision", 0)}
    twin.metadata["status_reasons"] = reasons
    twin.status = "ready" if not reasons else "needs_review"
    # photoreal render (scripts/render_batch.py): keyed by the plan and the look, so a changed design never shows an old photo
    import hashlib
    key = hashlib.sha1(json.dumps([cand["id"], cand["layout"].get("rooms"), twin.metadata.get("look")], sort_keys=True, default=str).encode()).hexdigest()[:12]
    if (twin.metadata.get("render") or {}).get("key") != key:
        twin.metadata["render"] = {"status": "queued", "key": key}
    trace.append(f"Judge: {'pass' if judge.passed else 'fail'} ({len(judge.failures)} failures, {len(judge.warnings)} warnings).")
    # the quick structural estimate is already on the twin; the full design follows in the background
    run = f"{cand['id']}:{time.time():.3f}"
    twin.metadata["structure_check"] = {"status": "running", "run": run}
    twin.metadata["sim"] = {"status": "queued", "key": run}  # EnergyPlus run picks it up (.github/workflows/simulate.yml)
    HouseTwinRepository.save(twin)
    if jobs.remote():
        jobs.send("structure", house_id=twin.house_id, run=run)
    else:
        _STRUCT_POOL.submit(_design_structure, twin.house_id, brief, run)
    return {"success": judge.passed, "house_id": twin.house_id, "status": twin.status, "execution_trace": trace,
            "judge_summary": judge.to_dict(), "decisions": decisions, "requirements": twin.metadata["requirements"],
            "status_reasons": reasons, "evaluation": twin.metadata.get("evaluation")}


# at most two frame analyses at once; queued runs that a newer change superseded return immediately
_STRUCT_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="structure")


def _design_structure(house_id: str, brief: Brief, run: str) -> None:
    """Background: full frame analysis and member design; saved only if no newer change has started its own run."""
    from backend.app.services.engines import structure  # PyNite loads only here
    try:
        twin = HouseTwinRepository.get(house_id)
        if not twin or (twin.metadata.get("structure_check") or {}).get("run") != run:
            return
        r = {**pack.for_brief(brief),
             **pack.structural(brief.city)}
        d = structure.design(twin, r, brief.soil_sbc_kn_m2)
        status = d.get("status", "done")
    except Exception:  # the estimate stays; the check is reported as not done
        log.warning("structural design failed", exc_info=True)
        d, status = {}, "failed"
    def fn(twin):  # only onto the design this run was for: a newer change has its own run
        if (twin.metadata.get("structure_check") or {}).get("run") != run:
            return False
        twin.structural_design = d
        twin.metadata["structure_check"] = {"status": status, "run": run}
        cand = twin.metadata.get("chosen_candidate")
        if cand and status == "done":  # stair headroom is measurable now that the beams exist
            derive.refresh_checks(twin, brief, cand)
            judge = JudgeService.validate_house(twin)
            twin.metadata["final_judge"] = judge.to_dict()
            if not judge.passed and twin.status == "ready":
                twin.status = "needs_review"
                twin.metadata["status_reasons"] = ["A code check failed: " + judge.failures[0]["message"]]
    HouseTwinRepository.update(house_id, fn)


def commit_edit(house_id: str, brief: Brief, cand: Dict[str, Any], note: str, persist_brief: bool = False) -> Dict[str, Any]:
    return _commit(_get(house_id), brief, cand, [note], persist_brief)


class StalePreview(ValueError):
    pass


def commit_whatif(house_id: str, preview_id: Optional[str], change: str, note: str) -> Dict[str, Any]:
    """Apply a what-if preview as one operation: it must still match the design and brief it was made from; the
    preview is consumed in the same save as the new design; repeating an applied preview returns its result."""
    twin = _get(house_id)
    md = twin.metadata
    done = md.get("whatif_applied") or {}
    if preview_id and done.get("id") == preview_id:
        return {**done["result"], "repeated": True}
    pending = md.get("whatif")
    if not pending or pending["change"] != change or (preview_id and pending.get("id") != preview_id):
        raise StalePreview("Preview this change first.")
    base = pending.get("base") or {}
    if base.get("chosen") != md.get("chosen") or base.get("brief_revision") != md.get("brief_revision", 0):
        md.pop("whatif", None)
        HouseTwinRepository.save(twin)
        raise StalePreview("The design changed after this preview. Preview the change again.")
    md.pop("whatif", None)
    res = _commit(twin, Brief(**pending["brief"]), pending["cand"], [note], persist_brief=True)
    keep = {k: res[k] for k in ("success", "house_id", "status", "requirements", "status_reasons")}
    HouseTwinRepository.update(house_id, lambda t: t.metadata.__setitem__("whatif_applied", {"id": pending.get("id"), "result": keep}))
    return res


def compare_run(house_id: str, seed: Optional[int] = None) -> None:
    """Background: two architecturally different homes for the family's own brief (services/compare.py). Their candidates
    join the pool, so either can be chosen through the normal choose (with any acceptance it needs)."""
    from backend.app.services import compare
    twin = _get(house_id)
    brief = Brief(**twin.metadata["brief"])
    prefs = twin.metadata.get("prefs", {})
    rev = twin.metadata.get("brief_revision", 0)
    try:
        res = compare.build(brief, lambda b, c: evaluate(b, c, prefs), seed)
        out = {k: v for k, v in res.items() if k != "candidates"}
        out.update(status="done", brief_revision=rev)
    except Exception as e:  # noqa: BLE001 - reported on the page, never hidden
        log.warning("compare failed", exc_info=True)
        res, out = {"candidates": []}, {"status": "failed", "why": f"{type(e).__name__}: {e}", "brief_revision": rev}
    def fn(twin):
        if twin.metadata.get("brief_revision", 0) != rev:
            return False  # the brief changed while this ran: the result belongs to an old brief
        ids = {c["id"] for c in twin.metadata.get("pool", [])}
        twin.metadata["pool"] = twin.metadata.get("pool", []) + [c for c in res["candidates"] if c["id"] not in ids]
        twin.metadata["compare_candidates"] = res["candidates"]
        twin.metadata["compare"] = out
    HouseTwinRepository.update(house_id, fn)


def add_verdict(house_id: str, candidate_id: str, by: str, text: str, spaces: List[str]) -> Dict[str, Any]:
    """What a family or architect would do differently in one compared option, with the spaces it is about."""
    twin = _get(house_id)
    cmp = twin.metadata.get("compare") or {}
    opt = next((o for o in cmp.get("options", []) if o.get("id") == candidate_id), None)
    if not opt:
        raise ValueError("That option is not in the current comparison.")
    known = {r["id"] for r in opt.get("preview", [])}
    rec = {"candidate_id": candidate_id, "concept": opt["concept"], "by": by, "text": text,
           "spaces": [x for x in spaces if x in known], "brief_revision": cmp.get("brief_revision"), "at": time.time()}
    twin.metadata["verdicts"] = (twin.metadata.get("verdicts") or []) + [rec]
    HouseTwinRepository.save(twin)
    return rec


REVIEW_KINDS = ("professional_review", "authority_approval")


def reviews(twin: HouseTwin) -> List[Dict[str, Any]]:
    """Review and approval records, each marked current only while the site, geometry and rule version it signed are
    unchanged (any later change makes it stale; it is kept, never re-attached to the new revision)."""
    now = derive.basis(twin)
    return [{**r, "current": bool(now) and r.get("basis") == now} for r in twin.metadata.get("reviews", [])]


def add_review(house_id: str, kind: str, by: str, scope: str, note: str, reference: str = "",
               disciplines: Optional[List[str]] = None) -> Dict[str, Any]:
    twin = _get(house_id)
    if kind not in REVIEW_KINDS:
        raise ValueError(f"kind must be one of {REVIEW_KINDS}")
    if twin.geometry is None:
        raise ValueError("No design to review yet.")
    rec = {"kind": kind, "by": by, "scope": scope, "note": note, "reference": reference, "at": time.time(),
           "disciplines": sorted(set(disciplines or [])),
           "revision": twin.geometry.revision, "rules_version": twin.geometry.rules_version, "basis": derive.basis(twin)}
    twin.metadata["reviews"] = (twin.metadata.get("reviews") or []) + [rec]
    HouseTwinRepository.save(twin)
    return {**rec, "current": True}


def _get(house_id: str) -> HouseTwin:
    twin = HouseTwinRepository.get(house_id)
    if not twin:
        raise ValueError(f"House '{house_id}' not found.")
    return twin
