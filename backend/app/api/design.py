"""Design API: brief intake, catalogues, the 4-at-a-time option loop, simple edits and DXF export."""
import copy
import os
import random
import time
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from backend.app.models.brief import Brief
from backend.app.models.twin import HouseTwin
from backend.app.services import derive, generator, jobs, llm, orchestrator, pack, photo, requirements, traditions, solver, telemetry
from backend.app.api import swipe
from backend.app.services.access import rate_limit, require_edit
from backend.app.services.judge import JudgeService
from backend.app.services.repository import HouseTwinRepository

router = APIRouter(prefix="/api/v1", tags=["Design"])
FT = pack.FT
PILOT_CITIES = ("mumbai",)


def _twin(house_id: str):
    t = HouseTwinRepository.get(house_id)
    if not t:
        raise HTTPException(status_code=404, detail="House not found.")
    return t


@router.get("/styles")
def list_styles():
    s = derive.styles()
    ph = swipe.photos()
    s = {k: x for k, x in s.items() if x.get("scope", "exterior") == "exterior"}  # retired + interior-only styles hidden
    s = dict(sorted(s.items(), key=lambda kv: -kv[1].get("popularity", 0)))  # most searched first (Google Trends)
    rows = [{**x, "photo": ph[k][0]["file"] if ph.get(k) else None,
             "photo_credit": f"{ph[k][0]['author']} · {ph[k][0]['licence']}" if ph.get(k) else None} for k, x in s.items()]
    return {"groups": sorted({x["group"] for x in s.values()}), "styles": rows}


@router.get("/plot-check")
def plot_check(w: float, d: float, road: float = 9, city: str = "mumbai"):
    if not (15 <= w <= 200 and 15 <= d <= 300 and 3 <= road <= 60):
        raise HTTPException(status_code=422, detail="Plot or road size out of range.")
    try:  # an unsupported city is refused, never checked as Mumbai
        return orchestrator.plot_check(w, d, road, city.strip().lower())
    except pack.UnsupportedCity as e:
        raise HTTPException(status_code=422, detail=e.detail())


@router.get("/traditions")
def list_traditions():
    return {"traditions": [{"id": k, "name": v["display_name"], "description": v["description"], "verified": v.get("verified", False),
                            "rules": len(v["rules"])} for k, v in traditions.packs().items()]}


class ExtractIn(BaseModel):
    text: str = Field(max_length=2000)


@router.post("/brief/extract", dependencies=[Depends(rate_limit("extract", 10))])
def extract(body: ExtractIn):
    """Reads the family's own words; every returned field quotes the text it came from."""
    return llm.extract(body.text, list(derive.styles()))


def brief_sentences(b: Brief) -> List[str]:
    """What we understood, in plain words (shown for confirmation)."""
    out = [f"{b.plot_width_ft:.0f} × {b.plot_depth_ft:.0f} ft plot on a {b.road_width_m:.0f} m road on the {dict(N='north', E='east', S='south', W='west')[b.facing]} side."]
    pl = lambda n, w, ws=None: f"{n} {w if n == 1 else (ws or w + 's')}"
    if b.couples is not None or b.singles is not None:
        people = [pl(c, x, y) for c, x, y in ((b.couples or 0, "couple", None), (b.singles or 0, "single adult", None),
                                             (b.elder_couples or 0, "elder couple", None), (b.elder_singles or 0, "single elder", None)) if c]
    else:
        people = [pl(b.adults, "adult")] + ([pl(b.elders, "elder")] if b.elders else [])
    if b.elder_mobility_issue:
        people.append("someone who finds stairs hard")
    if b.kids:
        people.append(f"{b.kids} child{'ren' * (b.kids > 1)}")
    out.append("Living here: " + ", ".join(people) + (", plus pets" if b.pets else "") + ".")
    vehicles = [pl(b.cars, "car") if b.cars else "", pl(b.two_wheelers, "two-wheeler") if b.two_wheelers else ""]
    out.append(f"{pl(b.floors_wanted, 'floor')}, {pl(b.bedrooms_needed, 'bedroom')}" + (f"; parking for {' and '.join(v for v in vehicles if v)}." if any(vehicles) else "; no parking."))
    if b.elders:
        out.append("The elder's bedroom and bathroom go on the ground floor" + (", step-free with wider doors." if b.elder_mobility_issue else "."))
    if b.wfh_people:
        out.append(f"A study for {b.wfh_people} person(s) working from home.")
    if b.puja != "none":
        out.append("A puja " + ("room." if b.puja == "room" else "corner."))
    extras = [n for n, on in (("a guest room", b.guest_room), ("a room for live-in help", b.help_room), ("a laundry area", b.laundry),
                              ("a store room", b.store_room), ("a dressing area in the master bedroom", b.master_dressing)) if on]
    if extras:
        out.append("Also: " + ", ".join(extras) + ".")
    out.append("Open kitchen flowing into the living room." if b.kitchen == "open" else "Closed kitchen with a separate dining area.")
    for txt, on in (("Your street floods in monsoon: we raise the plinth.", b.flood_prone),
                    ("Frame sized for one more floor later.", b.future_extra_floor),
                    ("Space reserved for a lift later." if b.lift == "shaft" else "A lift" + (" (required from 3 floors)." if b.floors_wanted >= 3 else "."), b.lift != "none"),
                    ("Low-maintenance finishes.", b.low_maintenance)):
        if on:
            out.append(txt)
    if b.terrace_garden:
        out.append("Keep an open terrace garden on top where the rules allow.")
    if b.rental_floor:
        out.append("The top floor is a separate rental unit with its own kitchen.")
    act = [f"{k.replace('_', ' ').title()} ({v})" for k, v in b.traditions.items() if v != "off"]
    if act:
        out.append("Traditions: " + ", ".join(act) + ". Building code always comes first.")
    if b.styles:
        names = [derive.styles()[s]["name"] for s in b.styles if s in derive.styles()]
        out.append("Style: " + ", ".join(names) + ".")
    out.append(f"Budget ₹{b.budget_inr:,.0f}, {b.tier} finishes.")
    return out


ROOM_KINDS = ("living", "dining", "kitchen", "bedroom", "toilet", "puja", "study", "store", "balcony", "passage", "stair",
              "utility", "parking", "other")


class PlanRoom(BaseModel):
    name: str = Field(max_length=60)
    type: Literal[ROOM_KINDS]  # type: ignore[valid-type]
    poly_ft: List[List[float]] = Field(min_length=3, max_length=400)  # [x, y] in feet, page top-left origin


class PlanDoor(BaseModel):
    hinge_ft: List[float] = Field(min_length=2, max_length=2)
    closed_ft: List[float] = Field(min_length=2, max_length=2)
    width_ft: float = Field(gt=0, le=20)
    double: bool = False


class ExistingPlan(BaseModel):
    source: str = Field(default="", max_length=200)  # file name, for the user's reference
    rooms: List[PlanRoom] = Field(max_length=200)
    doors: List[PlanDoor] = Field(default_factory=list, max_length=400)


def _ring_area(pts: List[List[float]]) -> float:
    return abs(sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))) / 2


@router.post("/house/{house_id}/existing-plan")
def save_existing_plan(house_id: str, plan: ExistingPlan, _u: Optional[str] = Depends(require_edit)):
    """Rooms and doors read off the family's existing drawing (the /import page), kept for renovation work."""
    twin = _twin(house_id)
    rooms = [{**r.model_dump(), "area_sqft": round(_ring_area(r.poly_ft), 1)} for r in plan.rooms]
    twin.metadata["existing_plan"] = {"source": plan.source, "rooms": rooms, "doors": [d.model_dump() for d in plan.doors],
                                      "carpet_sqft": round(sum(r["area_sqft"] for r in rooms), 1)}
    HouseTwinRepository.save(twin)
    return {"success": True, "rooms": len(rooms), "doors": len(plan.doors), "carpet_sqft": twin.metadata["existing_plan"]["carpet_sqft"]}


class OverrideIn(BaseModel):
    rule: str = Field(max_length=60)
    value: Optional[float] = None  # None removes the override
    reason: str = Field(default="", max_length=300)


PROS = {x.strip() for x in os.environ.get("NESTORA_PROS", "").split(",") if x.strip()}  # user ids you have verified


@router.post("/house/{house_id}/overrides")
def set_override(house_id: str, body: OverrideIn, user: Optional[str] = Depends(require_edit)):
    """A verified architect or engineer changes one code value for this house, with a reason that is kept and shown
    on the checks and drawings. Safety-critical values can't be changed."""
    if not user or user not in PROS:
        raise HTTPException(status_code=403, detail="Only verified architects and engineers can change code values.")
    if body.rule in pack.SAFETY_LOCKED:
        raise HTTPException(status_code=422, detail=f"{body.rule} is a safety rule and can't be overridden.")
    twin = _twin(house_id)
    r = pack.for_brief(orchestrator.brief_of(twin))
    if body.rule not in r or not isinstance(r[body.rule], (int, float)):
        raise HTTPException(status_code=422, detail=f"Unknown rule: {body.rule}")
    if body.value is not None and len(body.reason.strip()) < 10:
        raise HTTPException(status_code=422, detail="Give the reason (at least a sentence); it is printed on the drawings.")
    ov = dict(b.get("overrides") or {})
    if body.value is None:
        ov.pop(body.rule, None)
    else:
        ov[body.rule] = {"value": body.value, "reason": body.reason.strip(), "by": user, "code_value": r[body.rule]}
    b["overrides"] = ov
    twin.metadata["brief"] = b
    HouseTwinRepository.save(twin)
    return {"success": True, "overrides": ov}


class ReviewIn(BaseModel):
    kind: Literal["professional_review", "authority_approval"]
    scope: str = Field(min_length=3, max_length=200)  # what was checked, e.g. "architecture: openings, stairs, routes"
    note: str = Field(default="", max_length=2000)
    reference: str = Field(default="", max_length=120)  # an approval number, a report id
    disciplines: List[Literal["architecture", "structure", "electrical", "plumbing", "cost"]] = Field(default_factory=list)


@router.get("/house/{house_id}/checks")
def get_checks(house_id: str, _u: Optional[str] = Depends(require_edit)):
    """Rule results measured on the current geometry, the revision and rule version they belong to, and the review
    records (current only while the reviewed site, geometry and rules are unchanged)."""
    from backend.app.services import evidence
    twin = _twin(house_id)
    revs = orchestrator.reviews(twin)
    ev = evidence.build(twin, orchestrator.brief_of(twin), revs) if twin.metadata.get("brief") else {}
    return {"evaluation": twin.metadata.get("evaluation"), "results": [c.model_dump() for c in twin.checks],
            "reviews": revs, "evidence": ev, "claims": evidence.claims(twin, ev) if ev else None}


@router.post("/house/{house_id}/reviews")
def add_review(house_id: str, body: ReviewIn, user: Optional[str] = Depends(require_edit)):
    """A verified professional records a review (or an authority approval) of this exact revision."""
    if not user or user not in PROS:
        raise HTTPException(status_code=403, detail="Only verified architects and engineers can record a review.")
    try:
        return orchestrator.add_review(house_id, body.kind, user, body.scope.strip(), body.note.strip(), body.reference.strip(),
                                       body.disciplines)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/house/{house_id}/brief")
def save_brief(house_id: str, brief: Brief, _u: Optional[str] = Depends(require_edit)):
    twin = _twin(house_id)
    # overrides only come through the professionals' endpoint below, never from the browser's brief
    brief.overrides = (twin.metadata.get("brief") or {}).get("overrides", {})
    if not brief.sources:  # a client that doesn't say: the fields it sent are the family's own, the rest are defaults
        brief.sources = {k: "user" for k in brief.model_fields_set if k in Brief.model_fields and k not in ("sources", "priorities")}
    twin.metadata["brief"] = brief.model_dump()
    twin.metadata["brief_revision"] = twin.metadata.get("brief_revision", 0) + 1  # acceptances bind to a revision
    for k in ("pool", "search_brief", "accepted_changes", "whatif", "search", "compare", "compare_candidates"):
        twin.metadata.pop(k, None)
    twin.status = "draft"
    if brief.extracted:  # (consented users only) how much of what the description filled in did they keep?
        final = brief.model_dump()
        changed = [k for k, v in brief.extracted.items() if final.get(k) != v]
        telemetry.score("extraction_kept", 1 - len(changed) / len(brief.extracted), "changed: " + ", ".join(changed))
    HouseTwinRepository.save(twin)
    waitlist = None
    if brief.build_type != "new_plot":
        waitlist = brief.build_type
    elif brief.city not in PILOT_CITIES:
        waitlist = "city"
    return {"success": True, "house_id": house_id, "understood": brief_sentences(brief), "waitlist": waitlist}


class WaitlistIn(BaseModel):
    kind: Literal["city", "flat_interior", "renovation"]
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)
    city: Optional[str] = Field(default=None, max_length=80)


@router.post("/waitlist", dependencies=[Depends(rate_limit("waitlist", 5))])
def join_waitlist(body: WaitlistIn):
    HouseTwinRepository.add_waitlist(body.kind, email=body.email, city=body.city)
    return {"success": True}


class ContactIn(BaseModel):
    topic: Literal["question", "problem", "architect", "other"] = "question"
    message: str = Field(min_length=5, max_length=4000)
    email: Optional[str] = Field(default=None, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)
    website: str = Field(default="", max_length=200)  # honeypot: people never see or fill it


@router.post("/contact", dependencies=[Depends(rate_limit("contact", 3))])
def contact(body: ContactIn):
    """Contact form; stored with the other leads (Supabase table waitlist, kind 'contact')."""
    if not body.website:  # bots that fill every field get a silent success
        HouseTwinRepository.add_waitlist("contact", email=body.email or None, topic=body.topic, message=body.message.strip())
    return {"success": True}


@router.post("/house/{house_id}/options", dependencies=[Depends(rate_limit("options", 20))])
def start_options(house_id: str, bg: BackgroundTasks, _u: Optional[str] = Depends(require_edit)):
    _twin(house_id)
    return orchestrator.start_options(house_id, background=bg.add_task)


@router.get("/house/{house_id}/options")
def options_progress(house_id: str, _u: Optional[str] = Depends(require_edit)):
    """The board polls this while metadata.pending > 0: options shown so far and solver jobs left."""
    md = _twin(house_id).metadata
    search = md.get("search") or {}
    return {"round": md.get("round", 1), "options": md.get("options", []), "pending": md.get("pending", 0),
            "search_status": search.get("status"), "search": search, "brief_revision_id": md.get("brief_revision", 0)}


class SelectIn(BaseModel):
    keep: List[str] = Field(default_factory=list, max_length=4)
    discard: List[str] = Field(default_factory=list, max_length=4)


@router.post("/house/{house_id}/options/select", dependencies=[Depends(rate_limit("options", 20))])
def select(house_id: str, body: SelectIn, _u: Optional[str] = Depends(require_edit)):
    _twin(house_id)
    return orchestrator.select(house_id, body.keep, body.discard)


class AcceptIn(BaseModel):
    brief_revision: int
    candidate_id: str = Field(max_length=20)
    items: List[str] = Field(default_factory=list, max_length=20)


class ChooseIn(BaseModel):
    id: str = Field(max_length=20)
    accept: Optional[AcceptIn] = None  # the family's confirmation of exactly the changes this option makes


@router.post("/house/{house_id}/options/choose")
def choose(house_id: str, body: ChooseIn, _u: Optional[str] = Depends(require_edit)):
    _twin(house_id)
    try:
        return orchestrator.choose(house_id, body.id, body.accept.model_dump() if body.accept else None)
    except orchestrator.AcceptanceRequired as e:
        raise HTTPException(status_code=409, detail=e.detail)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


class EditIn(BaseModel):
    room: Optional[str] = Field(default=None, max_length=40)
    action: Literal["grow", "shrink", "mirror"]


@router.post("/house/{house_id}/edit", dependencies=[Depends(rate_limit("edit", 20))])
def edit(house_id: str, body: EditIn, _u: Optional[str] = Depends(require_edit)):
    """Simple edits: make a room bigger/smaller (others adjust), or mirror the plan. Re-judged before saving."""
    twin = _twin(house_id)
    cand = twin.metadata.get("chosen_candidate")
    if not cand:
        raise HTTPException(status_code=409, detail="Choose a design first.")
    brief = orchestrator.brief_of(twin)
    c = copy.deepcopy(cand)
    rooms = [r for r in c["layout"]["rooms"] if r["type"] != "utility"]
    stair_left = c["layout"]["stair_left"]
    if body.action == "mirror":
        stair_left = not stair_left
    else:
        target = [r for r in rooms if r["id"] == body.room]
        if not target:
            raise HTTPException(status_code=404, detail="Room not found in this design.")
        for r in target:
            r["weight"] = max(0.05, r["weight"] * (1.8 if body.action == "grow" else 0.5))
    before = {r["id"]: r["w"] * r["d"] for r in cand["layout"]["rooms"]}
    if body.action == "mirror":
        solver.mirror(c)
    elif c["layout"].get("engine") == "solver":
        a = before[body.room]
        bounds = (a * 1.2, a * 2.0) if body.action == "grow" else (a * 0.4, a * 0.8)
        s = solver.solve(brief, c["strategy"], random.Random(), hint=c, step_m=c["layout"].get("upper_step_m", 0), resize={body.room: bounds})
        if s is None:
            raise HTTPException(status_code=422, detail="That change doesn't fit within the setbacks and minimum room sizes.")
        c["layout"] = s["layout"]
    else:
        layout = generator.fit(rooms, c["envelope"], c["rules"], c["layout"]["depths"], {}, stair_left)
        if layout is None:
            raise HTTPException(status_code=422, detail="That change doesn't fit within the setbacks and minimum room sizes.")
        layout.update(stilt=c["layout"].get("stilt"), dropped=c["layout"]["dropped"] + layout["dropped"])
        c["layout"] = layout
    c["id"] = f"e{random.randrange(16**6):06x}"
    trial = copy.deepcopy(twin)
    derive.apply(trial, brief, c)
    j = JudgeService.validate_house(trial)
    if not j.passed:
        raise HTTPException(status_code=422, detail="That change breaks a rule: " + j.failures[0]["message"])
    if body.action != "mirror" and abs(sum(r["w"] * r["d"] for r in c["layout"]["rooms"] if r["id"] == body.room) - before.get(body.room, 0)) < 0.05:
        raise HTTPException(status_code=422, detail="That room can't change size here: its row is already at its limits.")
    return orchestrator.commit_edit(house_id, brief, c, f"Edit: {body.action} {body.room or 'plan'}.")


class PhotoIn(BaseModel):
    image: str = Field(max_length=6_000_000)  # data:image/png;base64,... street-view snapshot from the browser's 3D model
    depth: Optional[str] = Field(default=None, max_length=6_000_000)  # exact depth map from the same camera (PNG)
    windows: Optional[str] = Field(default=None, max_length=6_000_000)  # the design's window glass, white on black (PNG)


class PreviewIn(BaseModel):
    image: str = Field(max_length=2_100_000)  # data:image/jpeg;base64,... street view of the chosen design


@router.post("/house/{house_id}/preview", dependencies=[Depends(rate_limit("preview", 6))])
def save_preview(house_id: str, body: PreviewIn, _u: Optional[str] = Depends(require_edit)):
    """Street-view snapshot of the chosen design, shown when the house's link is shared (WhatsApp etc.)."""
    import base64
    twin = _twin(house_id)
    render = twin.metadata.get("render") or {}
    if not render.get("key"):
        raise HTTPException(status_code=409, detail="Choose a design first.")
    try:
        jpg = base64.b64decode(body.image.split(",", 1)[-1], validate=True)
    except Exception:
        raise HTTPException(status_code=422, detail="The preview must be a JPEG image.")
    if jpg[:3] != bytes([0xFF, 0xD8, 0xFF]) or len(jpg) > 1_500_000:
        raise HTTPException(status_code=422, detail="The preview must be a JPEG under 1.5 MB.")
    url = photo.upload(f"{house_id}/{render['key']}_preview.jpg", jpg, "image/jpeg")
    if url:
        twin.metadata["render"] = {**render, "preview": url, "preview_key": render["key"]}
        HouseTwinRepository.save(twin)
    return {"preview": url}


def _png(data: str, what: str) -> bytes:
    """A browser-made PNG, checked before any decoding: signature, size and pixel dimensions."""
    import base64
    try:
        png = base64.b64decode(data.split(",", 1)[-1], validate=True)
    except Exception:
        raise HTTPException(status_code=422, detail=f"The {what} is not a valid image.")
    if png[:4] != bytes([0x89, 0x50, 0x4E, 0x47]) or len(png) > 4_000_000:  # PNG signature
        raise HTTPException(status_code=422, detail=f"The {what} must be a PNG under 4 MB.")
    w, h = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")  # IHDR
    if not (0 < w <= 2048 and 0 < h <= 2048):
        raise HTTPException(status_code=422, detail=f"The {what} must be at most 2048 x 2048 pixels.")
    return png


@router.post("/house/{house_id}/photo", dependencies=[Depends(rate_limit("photo", 6))])
def request_photo(house_id: str, body: PhotoIn, bg: BackgroundTasks, _u: Optional[str] = Depends(require_edit)):
    """Starts a photoreal picture of the chosen design from the browser's snapshot; poll the house for metadata.render."""
    png = _png(body.image, "snapshot")
    depth = _png(body.depth, "depth map") if body.depth else None
    if depth and depth[16:24] != png[16:24]:
        raise HTTPException(status_code=422, detail="The depth map must be the same size as the snapshot.")
    wins = _png(body.windows, "window mask") if body.windows else None
    if wins and wins[16:24] != png[16:24]:
        raise HTTPException(status_code=422, detail="The window mask must be the same size as the snapshot.")
    lock = photo.house_lock(house_id)
    if not lock.acquire(blocking=False):  # this design is being started right now
        raise HTTPException(status_code=429, detail="Your photo is already starting.")
    try:  # check-and-set only; the upload and the GPU call run in the background task
        twin = _twin(house_id)
        render = twin.metadata.get("render") or {}
        if not twin.metadata.get("chosen_candidate") or not render.get("key"):
            raise HTTPException(status_code=409, detail="Choose a design first.")
        busy = render.get("status") == "working" and time.time() - render.get("started", 0) < 300
        if render.get("status") == "done" or busy or render.get("fallback"):
            return {"render": render}
        key = render["key"]
        twin.metadata["render"] = {**render, "status": "working", "started": time.time()}
        HouseTwinRepository.save(twin)
    finally:
        lock.release()
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):  # nothing runs after the response on Lambda: upload (and paint) now
        photo.make_photo(house_id, key, png, depth, wins)
        return {"render": _twin(house_id).metadata.get("render")}
    bg.add_task(photo.make_photo, house_id, key, png, depth, wins)
    return {"render": twin.metadata["render"]}


class ExteriorIn(BaseModel):
    choices: Dict[str, Any] = Field(default_factory=dict)
    text: str = Field(default="", max_length=500)
    reset: bool = False


@router.post("/house/{house_id}/exterior", dependencies=[Depends(rate_limit("edit", 30))])
def set_exterior(house_id: str, body: ExteriorIn, _u: Optional[str] = Depends(require_edit)):
    """Change exterior elements (panel choices and/or free text) on the chosen design; same plan, new look, re-checked."""
    from backend.app.services import look
    twin = _twin(house_id)
    cand = twin.metadata.get("chosen_candidate")
    if not cand:
        raise HTTPException(status_code=409, detail="Choose a design first.")
    brief = orchestrator.brief_of(twin)
    cur = {} if body.reset else dict(brief.exterior)
    said = {"unsupported": [], "reply": ""}
    if body.text.strip():
        current = (twin.metadata.get("look") or {}).get("exterior", {})
        said = llm.exterior_changes(body.text, look.vocab(), current)
        cur.update(said["changes"])
    cur.update(body.choices)
    nb = Brief(**{**brief.model_dump(), "exterior": cur})
    res = orchestrator.commit_edit(house_id, nb, cand, "Changed the exterior.", persist_brief=True)
    return {**res, "exterior": nb.exterior, "unsupported": said["unsupported"], "reply": said["reply"]}


@router.get("/exterior/vocab")
def exterior_vocab():
    from backend.app.services import look
    return {"elements": look.vocab()}


class WhatIfIn(BaseModel):
    change: Literal["study", "guest", "floor", "kitchen"]
    apply: bool = False
    preview_id: Optional[str] = Field(default=None, max_length=40)


WHATIF_NOTE = {"study": "Added a study", "guest": "Added a guest room", "floor": "Added a floor", "kitchen": "Made the kitchen bigger"}


@router.post("/house/{house_id}/whatif", dependencies=[Depends(rate_limit("edit", 20))])
def what_if(house_id: str, body: WhatIfIn, _u: Optional[str] = Depends(require_edit)):
    """Preview a change to the chosen design (re-solved near the current plan, then checked); apply=True keeps it."""
    twin = _twin(house_id)
    cand = twin.metadata.get("chosen_candidate")
    if not cand:
        raise HTTPException(status_code=409, detail="Choose a design first.")
    brief = orchestrator.brief_of(twin)
    if body.apply:
        try:
            return orchestrator.commit_whatif(house_id, body.preview_id, body.change, f"What if: {WHATIF_NOTE[body.change]}.")
        except orchestrator.StalePreview as e:
            raise HTTPException(status_code=409, detail=str(e))
    upd, strat, resize = {}, dict(cand["strategy"]), None
    if body.change == "study":
        upd["wfh_people"] = brief.wfh_people + 1
    elif body.change == "guest":
        if brief.guest_room:
            raise HTTPException(status_code=422, detail="This design already has a guest room.")
        upd["guest_room"] = True
    elif body.change == "floor":
        r = pack.for_brief(brief)
        if strat["floors"] + 1 > int(r["max_height_m"] // pack.floor_h(r)):
            raise HTTPException(status_code=422, detail="The height limit on this plot doesn't allow another floor.")
        strat["floors"] += 1
        upd["floors_wanted"] = strat["floors"]
    else:
        k = next((rm for rm in cand["layout"]["rooms"] if rm["type"] == "kitchen"), None)
        if not k:
            raise HTTPException(status_code=404, detail="No kitchen in this design.")
        a = k["w"] * k["d"]
        resize = {k["id"]: (a * 1.25, a * 1.8)}
    nb = Brief(**{**brief.model_dump(), **upd, "sources": {**brief.sources, **{k: "user" for k in upd}}})
    md = twin.metadata
    rng = random.Random(f"{md.get('seed', 0)}:{md.get('chosen')}:{body.change}")  # same preview for the same design
    def outcome(hint):
        res = solver.solve_ex(nb, strat, rng, hint=hint, step_m=cand["layout"].get("upper_step_m", 0) if hint else None, resize=resize)
        s = res["candidate"]
        if s is None:
            return res, None, None, False
        check = requirements.check(nb, s)
        items = {i["id"]: i for i in check["requirements"]}
        if body.change == "kitchen":
            before_k = next((rm["w"] * rm["d"] for rm in cand["layout"]["rooms"] if rm["type"] == "kitchen"), 0)
            got = any(rm["type"] == "kitchen" and rm["w"] * rm["d"] >= before_k * 1.2 - 1e-6 for rm in s["layout"]["rooms"])
        else:
            got = {"study": items.get("room.study", {}).get("status") == "met",
                   "guest": items.get("room.guest", {}).get("status") == "met",
                   "floor": s["floors"] == strat["floors"]}[body.change]
        if not got or check["route_blocked"]:
            return res, s, check, False
        trial = copy.deepcopy(twin)
        derive.apply(trial, nb, s)
        j = JudgeService.validate_house(trial)
        res["judge_failure"] = None if j.passed else j.failures[0]["message"]
        return res, s, (check, trial), j.passed

    res, s, check, got = outcome(cand)  # near the current plan first
    if not got and body.change != "kitchen":  # the near plan could not take it: a fresh layout of the same strategy
        res2, s2, check2, got2 = outcome(None)
        if got2 or s is None:
            res, s, check, got = res2, s2, check2, got2
    if s is None:  # report what the search established; the current design stays
        why = {"infeasible": "It doesn't fit on this plot under our current layout model",
               "search_limit": "The search ran out of time before finding a layout",
               "busy": "Another search was running; try again in a moment",
               "error": "The search failed"}.get(res["status"], "No layout found")
        return {"change": body.change, "applied": False, "possible": False, "outcome": res["status"],
                "why": f"{why}. {res.get('why', '')}".strip(), "scope": res.get("scope", {})}
    if not got:
        if isinstance(check, tuple):  # it fitted, but the new layout fails a code check: report it, change nothing
            return {"change": body.change, "applied": False, "possible": False, "outcome": "breaks_rule",
                    "why": "That change breaks a rule: " + (res.get("judge_failure") or "see the checks") + "."}
        return {"change": body.change, "applied": False, "possible": False, "outcome": "not_in_result",
                "why": f"The new layout doesn't contain the {body.change} reachable from the entrance, so nothing changed.",
                "dropped": s["layout"]["dropped"], "route_blocked": check["route_blocked"]}
    check, trial = check
    pid = f"w{random.randrange(16**8):08x}"
    preview = {"id": pid, "change": body.change, "brief": nb.model_dump(), "cand": s,
               "base": {"chosen": md.get("chosen"), "brief_revision": md.get("brief_revision", 0)}}

    def keep(t):  # onto a fresh copy: a background job (e.g. the frame design) may have saved while this solved
        if t.metadata.get("chosen") != preview["base"]["chosen"] or t.metadata.get("brief_revision", 0) != preview["base"]["brief_revision"]:
            return False  # the design itself changed meanwhile: this preview is already stale
        t.metadata["whatif"] = preview
    if HouseTwinRepository.update(house_id, keep) is None:
        raise HTTPException(status_code=409, detail="The design changed while this was being worked out. Try the change again.")
    tier = trial.metadata["boq"]["tiers"][nb.tier]
    before = twin.metadata["boq"]["tiers"][brief.tier]
    return {"change": body.change, "preview_id": pid, "possible": True, "applied": False,
            "requirements": check["requirements"], "note": WHATIF_NOTE[body.change], "preview": orchestrator._preview(s), "envelope_ft": [
        trial.metadata["envelope_width_ft"], trial.metadata["envelope_depth_ft"]], "dropped": s["layout"]["dropped"],
        "cost_inr": {k: tier[k]["total"] for k in ("low", "expected", "high")},
        "cost_before_inr": {k: before[k]["total"] for k in ("low", "expected", "high")},
        "built_up_sqft": trial.metadata["fsi_built_up_sqft"], "built_up_before_sqft": twin.metadata["fsi_built_up_sqft"]}


@router.get("/house/{house_id}/export/dxf")
def export_dxf(house_id: str, _u: Optional[str] = Depends(require_edit)):
    """AutoCAD R12 DXF in metres: plot, setback line, rooms with labels, columns. Floors side by side."""
    return _dxf(_twin(house_id), house_id)


def _dxf(twin, name: str, anonymous: bool = False):
    """The drawings for one twin: plans, the section and (when designed) the structure. anonymous: for architects
    reviewing a comparison, no house id and no status lines about the family."""
    if not twin.floors:
        raise HTTPException(status_code=409, detail="Generate a design first.")
    md = twin.metadata
    pw, pd = twin.plot.plot_width_ft * FT, twin.plot.plot_depth_ft * FT
    geo = twin.geometry
    sx, sy = (geo.site.setbacks_m["left"] if geo else md.get("setback_side_m", 0)), md.get("setback_front_m", 0)
    ents: List[str] = []

    def line(layer, x1, y1, x2, y2):
        ents.extend(["0", "LINE", "8", layer, "10", f"{x1:.3f}", "20", f"{y1:.3f}", "11", f"{x2:.3f}", "21", f"{y2:.3f}"])

    def rect(layer, x, y, w, d):
        for a, b, c, e in ((x, y, x + w, y), (x + w, y, x + w, y + d), (x + w, y + d, x, y + d), (x, y + d, x, y)):
            line(layer, a, b, c, e)

    def text(layer, x, y, h, s):
        ents.extend(["0", "TEXT", "8", layer, "10", f"{x:.3f}", "20", f"{y:.3f}", "40", f"{h:.2f}", "1", s[:60]])

    # what this drawing may claim: revision, date, site inputs, checked scope, and each discipline's evidence
    from backend.app.services import evidence
    if md.get("brief"):
        claim = evidence.claims(twin, evidence.build(twin, Brief(**md["brief"]), [] if anonymous else orchestrator.reviews(twin)))
        for k, ln in enumerate(claim["lines"]):
            text("CLAIMS", 0, pd + 2.6 + 0.45 * (len(claim["lines"]) - k), 0.3, ln)
    for i, fl in enumerate(twin.floors):
        ox = i * (pw + 3)
        rect("PLOT", ox, 0, pw, pd)
        rect("SETBACK", ox + sx, sy, md.get("envelope_width_ft", 0) * FT, md.get("envelope_depth_ft", 0) * FT)
        text("LABELS", ox, -1.2, 0.5, f"FLOOR {fl.floor_no}")
        if i == 0 and not anonymous:
            req = md.get("requirements") or {}
            unmet = req.get("unmet_required") or []
            text("LABELS", ox, -1.9, 0.3, f"STATUS {twin.status.upper()} - BRIEF REV {md.get('brief_revision', 0)}")
            if unmet:
                text("LABELS", ox, -2.4, 0.25, ("ACCEPTED CHANGES: " if req.get("accepted") else "UNMET: ") + ", ".join(unmet))
            if req.get("route_blocked"):
                text("LABELS", ox, -2.9, 0.25, "NOT REACHABLE: " + ", ".join(req["route_blocked"]))
            ev = md.get("evaluation") or {}
            if ev:
                sm = ev.get("summary", {})
                text("LABELS", ox, -3.4, 0.25, f"DESIGN REV {ev.get('revision')} RULES {ev.get('rules_version')} - CHECKS "
                                               f"{sm.get('pass', 0)} PASS {sm.get('fail', 0)} FAIL {sm.get('unknown', 0)} UNKNOWN")
                for k, c in enumerate(c for c in twin.checks if c.status in ("fail", "unknown")):
                    text("CHECKS", ox, -3.9 - 0.35 * k, 0.2, f"{c.status.upper()} {c.rule} {c.element}: {c.reason}")
        for r in fl.rooms:
            x, y, w, d = ox + sx + r.x * FT, sy + r.y * FT, r.length_ft * FT, r.width_ft * FT
            rect(f"ROOMS_F{fl.floor_no}", x, y, w, d)
            text("LABELS", x + 0.15, y + d / 2, 0.25, f"{r.name} {w:.2f}x{d:.2f}m")
        walls = {w.id: w for w in geo.walls} if geo else {}
        tag_of = ((md.get("schedules") or {}).get("openings") or {}).get("tag_of", {})
        for o in (o for o in (geo.openings if geo else []) if o.floor == fl.floor_no):  # placed doors and windows
            w = walls[o.wall]
            L = max(((w.x1 - w.x0) ** 2 + (w.y1 - w.y0) ** 2) ** 0.5, 1e-9)
            ux, uy = (w.x1 - w.x0) / L, (w.y1 - w.y0) / L
            ax, ay = ox + sx + w.x0 + ux * o.offset_m, sy + w.y0 + uy * o.offset_m
            bx, by = ax + ux * o.width_m, ay + uy * o.width_m
            if o.kind in ("window", "vent"):
                for e in (-0.05, 0.05):
                    line("WINDOWS", ax - uy * e, ay + ux * e, bx - uy * e, by + ux * e)
                if o.id in tag_of:  # type tag, keyed to the schedule
                    text("WINDOWS", (ax + bx) / 2 + uy * 0.3, (ay + by) / 2 - ux * 0.3, 0.15, tag_of[o.id])
            else:
                line("DOORS", ax, ay, bx, by)
                if o.kind == "door":  # the leaf drawn open at 90 degrees
                    line("DOORS", ax, ay, ax - uy * o.width_m, ay + ux * o.width_m)
                text("DOORS", (ax + bx) / 2, (ay + by) / 2 + 0.05, 0.12, f"{tag_of.get(o.id, o.id)} {o.clear_width_m:.2f}")
        for c in twin.structure.columns:
            cx, cy = ox + sx + c.x * FT, sy + c.y * FT
            w, d = c.size_mm / 1000, (c.size_y_mm or c.size_mm) / 1000
            rect("COLUMNS", cx - w / 2, cy - d / 2, w, d)
    sd = twin.structural_design or {}
    if sd.get("status") == "done":  # structural sheets below the plans: foundation plan, then each level's framing
        oy = -(pd + 6)
        for j, lv in enumerate([0] + sorted({b["level"] for b in sd["beams"]})):
            ox = j * (pw + 3)
            text("S_LABELS", ox, oy - 1.2, 0.5, "FOUNDATION PLAN" if lv == 0 else f"FRAMING PLAN LEVEL {lv}")
            text("S_LABELS", ox, oy - 1.9, 0.3, f"{sd['materials']['concrete']} / {sd['materials']['steel']} - for engineer review")
            rect("PLOT", ox, oy, pw, pd)
            if lv == 0:
                for i, f in enumerate(sd["footings"]):
                    fx, fy, side = ox + sx + f["at_ft"][0] * FT, oy + sy + f["at_ft"][1] * FT, f["side_m"]
                    rect("S_FOOTINGS", fx - side / 2, fy - side / 2, side, side)
                    text("S_LABELS", fx - side / 2, fy + side / 2 + 0.1, 0.2, f"F{i + 1} {side}x{side} D{f['depth_mm']} {f['bars']}")
            for b in (bm for bm in sd["beams"] if bm["level"] == lv):
                (x1, y1), (x2, y2) = b["from_ft"], b["to_ft"]
                line("S_BEAMS", ox + sx + x1 * FT, oy + sy + y1 * FT, ox + sx + x2 * FT, oy + sy + y2 * FT)
                text("S_LABELS", ox + sx + (x1 + x2) / 2 * FT, oy + sy + (y1 + y2) / 2 * FT + 0.1, 0.15,
                     f"{b['id']} {b['b_mm']}x{b['D_mm']} T{b['top']} B{b['bottom']}")
            for c in (cm for cm in sd["columns"] if cm["storey"] == max(lv, 1)):
                cx, cy, w, d = ox + sx + c["at_ft"][0] * FT, oy + sy + c["at_ft"][1] * FT, c["b_mm"] / 1000, c["D_mm"] / 1000
                rect("S_COLUMNS", cx - w / 2, cy - d / 2, w, d)
                text("S_LABELS", cx + w / 2 + 0.05, cy, 0.15, f"{c['id']} {c['b_mm']}x{c['D_mm']} {c['bars']}")
        ty = oy - 3.0
        text("S_BBS", 0, ty, 0.3, f"BAR BENDING SCHEDULE  total {sd['bbs']['total_kg']} kg")
        for k, r in enumerate(sd["bbs"]["rows"]):
            text("S_BBS", 0, ty - 0.45 * (k + 1), 0.2, f"{r['member']} {r['mark']} {r['count']} x {r['dia_mm']} mm cut {r['cut_length_m']} m {r['kg']} kg")
    sch = md.get("schedules") or {}
    if sch:  # door and window schedule, then the area statement, below the plans (as on an architect's sheet)
        ty = -(pd + 4) if sd.get("status") != "done" else -(2 * pd + 12)
        text("SCHEDULE", 0, ty, 0.35, "DOOR AND WINDOW SCHEDULE")
        for k, t in enumerate(sch["openings"]["types"]):
            sill = f" SILL {t['sill_m']:.2f}" if t["sill_m"] else ""
            text("SCHEDULE", 0, ty - 0.45 * (k + 1), 0.2, f"{t['tag']}  {t['kind'].upper()}  {t['width_ft_in']}(W) X {t['height_ft_in']}(H)  "
                 f"{t['width_m']:.2f} x {t['height_m']:.2f} m{sill}  NOS {t['count']}  {', '.join(t['where'])[:80]}")
        a = sch["areas"]
        ay0 = ty - 0.45 * (len(sch["openings"]["types"]) + 2)
        text("SCHEDULE", 0, ay0, 0.35, "AREA STATEMENT")
        rows = [f"FLOOR {fr['floor']}  BUILT UP {fr['built_up_m2']} m2 ({fr['built_up_sqft']} SQ.FT)"
                + "".join(f"  {k.upper()} {v['m2']} m2" for k, v in fr["open"].items()) for fr in a["floors"]]
        rows += [f"TOTAL BUILT UP {a['total_built_up_m2']} m2 ({a['total_built_up_sqft']} SQ.FT)",
                 f"PLOT {a['plot_m2']} m2 ({a['plot_sqft']} SQ.FT)  FSI USED {a['fsi_used']}  GROUND COVERAGE {a['ground_coverage']}"]
        for k, row in enumerate(rows):
            text("SCHEDULE", 0, ay0 - 0.45 * (k + 1), 0.2, row)
        pts = (twin.mep_routes or {}).get("points")
        if pts:  # electrical and plumbing points per room, then totals
            py0 = ay0 - 0.45 * (len(rows) + 2)
            text("SCHEDULE", 0, py0, 0.35, "ELECTRICAL AND PLUMBING POINTS")
            lines_ = [f"{room.upper()}: " + ", ".join(f"{n} {pts['names'].get(k, k)}" for k, n in c.items()) for room, c in pts["rooms"].items()]
            lines_.append("TOTAL: " + ", ".join(f"{n} {pts['names'].get(k, k)}" for k, n in pts["total"].items()))
            for k, row in enumerate(lines_):
                text("SCHEDULE", 0, py0 - 0.45 * (k + 1), 0.2, row[:160])
    if geo is not None:  # the section beside the plans: levels, slabs, the courtyard or void, the noon sun
        from backend.app.services import section
        sec = section.build(geo, md.get("city", "mumbai"), {"North": "N", "South": "S", "East": "E", "West": "W"}.get(twin.plot.orientation, "E"))
        ox0 = len(twin.floors) * (pw + 3) + 2
        text("SECTION", ox0, -1.2, 0.5, f"SECTION ALONG THE DEPTH AT X = {sec['cut_x_m']} m")
        for y0, z0, y1, z1, kind in sec["lines"]:
            line(f"SEC_{kind.upper()}", ox0 + y0 + 3, z0, ox0 + y1 + 3, z1)
        for k, n in enumerate(sec["notes"]):
            text("SECTION", ox0, -1.9 - 0.4 * k, 0.25, n)
        for k, s_ in enumerate(sec["sun"]):
            text("SECTION", ox0, sec["extent"]["z1"] + 0.6 + 0.35 * k, 0.22,
                 f"NOON SUN {s_['season'].upper()} {s_['altitude_deg']} DEG FROM {s_['from'].upper()}")
    dxf = "\n".join(["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "6", "0", "ENDSEC",
                     "0", "SECTION", "2", "ENTITIES", *ents, "0", "ENDSEC", "0", "EOF"]) + "\n"
    fname = "option" if anonymous else name
    return Response(dxf, media_type="application/dxf", headers={"Content-Disposition": f'attachment; filename="{fname}.dxf"'})


class VerdictIn(BaseModel):
    by: Literal["family", "architect"] = "family"
    text: str = Field(min_length=3, max_length=2000)  # what they would do differently in this home
    spaces: List[str] = Field(default_factory=list, max_length=20)  # the rooms or spaces it is about


@router.post("/house/{house_id}/compare", dependencies=[Depends(rate_limit("edit", 6))])
def start_compare(house_id: str, tasks: BackgroundTasks, seed: Optional[int] = None, _u: Optional[str] = Depends(require_edit)):
    """Two architecturally different homes for this brief (a shaded outdoor room, and privacy between generations).
    Runs in the background; GET the same path to read it."""
    twin = _twin(house_id)
    if not twin.metadata.get("brief"):
        raise HTTPException(status_code=409, detail="Save the brief first.")
    pack.load(Brief(**twin.metadata["brief"]).city)  # an unsupported city is refused here (422), not in the background
    cur = twin.metadata.get("compare") or {}
    if cur.get("status") == "running" and cur.get("brief_revision") == twin.metadata.get("brief_revision", 0)             and time.time() - cur.get("at", 0) < 600:
        return cur  # already running for this brief: one comparison at a time
    twin.metadata["compare"] = {"status": "running", "brief_revision": twin.metadata.get("brief_revision", 0), "at": time.time()}
    HouseTwinRepository.save(twin)
    if jobs.remote():
        jobs.send("compare", house_id=house_id, seed=seed)
    else:
        tasks.add_task(orchestrator.compare_run, house_id, seed)
    return twin.metadata["compare"]


@router.get("/house/{house_id}/compare")
def get_compare(house_id: str, _u: Optional[str] = Depends(require_edit)):
    md = _twin(house_id).metadata
    return {**(md.get("compare") or {"status": "none"}), "verdicts": md.get("verdicts", [])}


@router.post("/house/{house_id}/compare/{cand_id}/verdict")
def add_verdict(house_id: str, cand_id: str, body: VerdictIn, _u: Optional[str] = Depends(require_edit)):
    try:
        return orchestrator.add_verdict(house_id, cand_id, body.by, body.text.strip(), body.spaces)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/house/{house_id}/compare/{cand_id}/dxf")
def compare_dxf(house_id: str, cand_id: str, anonymous: bool = True, _u: Optional[str] = Depends(require_edit)):
    """One compared option's plans and section, anonymised by default for architects' review."""
    twin = _twin(house_id)
    cand = next((c for c in twin.metadata.get("compare_candidates", []) if c["id"] == cand_id), None)
    if not cand:
        raise HTTPException(status_code=404, detail="That option is not in the current comparison.")
    trial = HouseTwin(house_id="option")
    derive.apply(trial, Brief(**twin.metadata["brief"]), cand, engines=False)
    return _dxf(trial, cand_id, anonymous)
