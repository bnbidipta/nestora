"""
Photoreal pictures of a chosen design, on demand.

The browser sends a street-view snapshot of its own 3D model (the exact house); a GPU service (Modal, see
backend/ml/modal/repaint.py) repaints it into a photo with a fast SDXL model guided by the snapshot's edges, and
rejects results that change the house's shape. The photo goes to Supabase Storage (bucket "renders") and the
house's metadata.render. Without the GPU service configured, or if it fails, the design stays queued for the
Kaggle batch (scripts/render_batch.py).

Config (env): PHOTO_GPU_URL (the Modal endpoint), PHOTO_GPU_KEY / PHOTO_GPU_SECRET (Modal proxy-auth token).
"""
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional

import httpx

log = logging.getLogger(__name__)
GPU_URL = os.environ.get("PHOTO_GPU_URL", "")
_LOCKS: Dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def house_lock(house_id: str) -> threading.Lock:
    """A lock per design for the brief check-and-start (single API instance)."""
    with _LOCKS_GUARD:
        if len(_LOCKS) > 5000:
            _LOCKS.clear()
        return _LOCKS.setdefault(house_id, threading.Lock())
GPU_SLOTS = threading.BoundedSemaphore(2)     # at most 2 GPU jobs at once; more go to the free batch queue
# ponytail: in-process lock and slots; move to the database if the API ever runs on several instances
NEG = ("3d render, cgi, plastic, clay model, video game, cartoon, illustration, painting, drawing, flat colours, distorted, "
       "warped walls, extra floors, people, cars, text, watermark, signature, logo, letters, blurry")


def words(x: Any) -> str:
    return x.replace("_", " ") if isinstance(x, str) else ""


FLOOR_NAMES = ("ground floor", "first floor", "second floor", "third floor")


def facade_counts(geo: Any) -> List[Dict[str, int]]:
    """Windows and outside doors on the street face, floor by floor, from the design's geometry: the photo must show
    exactly these (the image model likes to add windows)."""
    if not geo:
        return []
    front = {w.id: w.floor for w in geo.walls if w.faces == "front"}
    out: Dict[int, Dict[str, int]] = {}
    for o in geo.openings:
        if o.wall in front:
            c = out.setdefault(front[o.wall], {"windows": 0, "doors": 0})
            if o.kind == "window":
                c["windows"] += 1
            elif o.kind == "door" and None in o.connects:
                c["doors"] += 1
    return [{"floor": f, **out[f]} for f in sorted(out)]


def counts_text(counts: List[Dict[str, int]]) -> str:
    """'front wall: ground floor 1 window and 1 door; first floor 2 windows; no other windows or doors'"""
    n = lambda k, w: f"{k} {w}{'' if k == 1 else 's'}"
    parts = []
    for c in counts:
        bits = [n(c["windows"], "window")] if c["windows"] else []
        bits += [n(c["doors"], "door")] if c["doors"] else []
        parts.append(f"{FLOOR_NAMES[min(c['floor'], 3)]} {' and '.join(bits) or 'no windows or doors'}")
    return ("exactly these on the front wall: " + "; ".join(parts) + "; no other windows or doors") if parts else ""


def prompt_for(look: Dict[str, Any], counts: Optional[List[Dict[str, int]]] = None) -> str:
    """The photo prompt from the design's style and exterior choices: everything the family chose that the image model
    could get wrong is spelt out (roof shape, porch, entrance, windows, details, garden), so the photo shows their house."""
    ex = look.get("exterior") or {}
    roof = look.get("roof") or {}
    walls = ex.get("wall") or []
    wall = f"{words(walls[0])} ground floor" if walls else "plastered walls"
    if len(walls) > 1 and walls[1] != walls[0]:
        wall += f", {words(walls[1])} upper floor"
    form = roof.get("form") or "flat"
    if form == "flat":
        roof_s = "flat roof terrace with parapet"
    else:
        low = (roof.get("pitch_deg") or 30) <= 18
        roof_s = (f"{'low wide ' if low else ''}{'hipped' if form == 'hip' else 'gabled'} {words(roof.get('material') or ex.get('roof_material'))} roof"
                  + (" with deep overhanging eaves" if (roof.get("eave_m") or 0) >= 1 else "")
                  + (" and exposed timber rafter tails" if ex.get("eaves") == "exposed_rafters" else "")
                  + (", dormer windows" if roof.get("dormers") else ""))
    bits = [f"DSLR photograph of a {words(look.get('style', 'contemporary'))} style house in India", wall, roof_s,
            f"{words(ex.get('window'))} windows with {words(ex.get('frame'))} frames"]
    if (look.get("facade") or {}).get("symmetric"):
        bits.append("symmetrical front facade with the main door in the centre")
    if ex.get("front_bay") == "projecting_centre":
        bits.append("a central entrance bay that steps forward and rises above the side wings")
    bits.append({"arched_portal": "deep arched entrance portal with stepped concentric stone arches and wide entrance steps"}.get(ex.get("entrance"), words(ex.get("entrance"))))
    if ex.get("porch") == "wrap_around":
        bits.append("wrap-around verandah with columns along the front and side")
    if ex.get("trim") not in (None, "none"):
        bits.append(words(ex.get("trim")))
    if ex.get("lighting") == "wall_lights":
        bits.append("brass wall lanterns beside the windows and door")
    bits.append(words(ex.get("boundary")))
    bits.append({"palms_lawn": "tall palm trees, manicured lawn, paved front path and planters",
                 "tropical": "dense tropical garden with ferns, palms and flowering shrubs",
                 "minimal": "gravel forecourt with a few sculptural plants"}.get(ex.get("landscape"), "mature trees and shrubs, landscaped front garden, potted plants"))
    if ex.get("photo_time") == "dusk":
        bits += ["at dusk, deep blue evening sky", "warm interior lights glowing through the windows", "exterior lights on"]
    else:
        bits += ["golden hour sunlight", "blue sky with soft clouds"]
    bits.append(counts_text(counts or []))
    bits += ["weathered realistic materials", "photorealistic, sharp focus"]
    return ", ".join(b for b in bits if b)


def _store() -> Optional[httpx.Client]:
    url, key = os.environ.get("SUPABASE_URL", "").rstrip("/"), os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not (url and key):
        return None
    return httpx.Client(base_url=f"{url}/storage/v1", headers={"apikey": key, "Authorization": f"Bearer {key}"}, timeout=60)


def upload(path: str, data: bytes, content_type: str) -> Optional[str]:
    """Stores a file with the renders; returns its public URL (None in file/dev mode). On AWS: the private bucket
    RENDERS_BUCKET, served by CloudFront at RENDERS_URL. Otherwise Supabase's public "renders" bucket."""
    bucket = os.environ.get("RENDERS_BUCKET")
    if bucket:
        import boto3  # Lambda image and dev only
        boto3.client("s3").put_object(Bucket=bucket, Key=path, Body=data, ContentType=content_type)
        return f"{os.environ['RENDERS_URL'].rstrip('/')}/{path}"
    s = _store()
    if not s:
        return None
    with s:
        s.post("/bucket", json={"id": "renders", "name": "renders", "public": True})  # no-op once it exists
        s.post(f"/object/renders/{path}", content=data, headers={"Content-Type": content_type, "x-upsert": "true"}).raise_for_status()
    return f"{os.environ['SUPABASE_URL'].rstrip('/')}/storage/v1/object/public/renders/{path}"


def repaint(guide_png: bytes, prompt: str) -> Optional[bytes]:
    """Asks the GPU service for a photo; None if it isn't configured, fails, or the shape check rejected it."""
    if not GPU_URL:
        return None
    headers = {}
    if os.environ.get("PHOTO_GPU_KEY"):
        headers = {"Modal-Key": os.environ["PHOTO_GPU_KEY"], "Modal-Secret": os.environ.get("PHOTO_GPU_SECRET", "")}
    try:
        r = httpx.post(GPU_URL, files={"guide": ("guide.png", guide_png, "image/png")}, data={"prompt": prompt, "negative": NEG},
                       headers=headers, timeout=180)
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/"):
            return r.content
        log.warning("photo GPU returned %s", r.status_code)
    except Exception:
        log.warning("photo GPU call failed", exc_info=True)
    return None


def make_photo(house_id: str, key: str, guide_png: bytes, depth_png: Optional[bytes] = None, windows_png: Optional[bytes] = None) -> None:
    """Background job: repaint, store, and record on the house if it is still the same design (same render key)."""
    from backend.app.services.repository import HouseTwinRepository
    twin = HouseTwinRepository.get(house_id)
    if not twin:
        return
    guide = upload(f"{house_id}/{key}_guide.png", guide_png, "image/png")  # kept for the batch fallback
    if guide:
        _set(house_id, key, {"guide": guide})
    if depth_png:  # exact depth from the 3D model, for the batch renderer's depth control
        dep = upload(f"{house_id}/{key}_depth.png", depth_png, "image/png")
        if dep:
            _set(house_id, key, {"depth": dep})
    if windows_png:  # where the design's windows are, for the batch renderer's window check
        wu = upload(f"{house_id}/{key}_windows.png", windows_png, "image/png")
        if wu:
            _set(house_id, key, {"windows": wu})
    if not GPU_SLOTS.acquire(blocking=False):
        _set(house_id, key, {"status": "queued", "key": key, "fallback": True})
        return
    try:
        photo = repaint(guide_png, prompt_for(twin.metadata.get("look") or {}, facade_counts(twin.geometry)))
    finally:
        GPU_SLOTS.release()
    if photo is None:
        _set(house_id, key, {"status": "queued", "key": key, "fallback": True})  # the Kaggle batch picks it up
        return
    url = upload(f"{house_id}/{key}.jpg", photo, "image/jpeg")
    _set(house_id, key, {"status": "done", "key": key, "photo": url, "ai": True, "at": time.time()})


def _set(house_id: str, key: str, render: Dict[str, Any]) -> None:
    from backend.app.services.repository import HouseTwinRepository
    twin = HouseTwinRepository.get(house_id)
    if twin and (twin.metadata.get("render") or {}).get("key") == key:  # skip if the design changed meanwhile
        twin.metadata["render"] = {**twin.metadata.get("render", {}), **render}
        HouseTwinRepository.save(twin)
