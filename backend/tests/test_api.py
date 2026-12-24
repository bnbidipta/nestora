"""End-to-end API flow: create -> brief -> swipe -> 4 options -> keep/replace -> choose -> edit -> export."""
from fastapi.testclient import TestClient

from backend.app.main import app

client = TestClient(app)
BRIEF = {"plot_width_ft": 30, "plot_depth_ft": 50, "road_width_m": 12, "floors_wanted": 2, "parking": "two_wheeler",
         "adults": 2, "elders": 1, "elder_mobility_issue": True, "kids": 1, "puja": "nook", "traditions": {"vaastu": "soft"},
         "styles": ["konkan"], "budget_inr": 6_000_000}


def _new():
    res = client.post("/api/v1/house", json={})
    assert res.status_code == 200
    return res.json()["house_id"], {"X-Edit-Token": res.json()["edit_token"]}


def _choose(hid, auth, cid):
    """Choose an option; when it changes something the family asked for, confirm exactly those changes (as the UI does)."""
    r = client.post(f"/api/v1/house/{hid}/options/choose", json={"id": cid}, headers=auth)
    if r.status_code == 409 and isinstance(r.json()["detail"], dict):
        d = r.json()["detail"]
        r = client.post(f"/api/v1/house/{hid}/options/choose", headers=auth, json={"id": cid, "accept": {
            "brief_revision": d["brief_revision"], "candidate_id": d["candidate_id"], "items": d["items"]}})
    assert r.status_code == 200, r.text
    return r.json()


def test_health():
    assert client.get("/health").json()["status"] == "healthy"


def test_full_flow():
    hid, auth = _new()
    r = client.post(f"/api/v1/house/{hid}/brief", json=BRIEF, headers=auth)
    assert r.status_code == 200 and r.json()["waitlist"] is None
    assert any("ground floor" in s for s in r.json()["understood"])

    cards = client.get("/api/v1/swipe/cards", params={"seed": 1}).json()["cards"]
    for c in cards[:3]:
        assert client.post(f"/api/v1/house/{hid}/swipe", json={"card_id": c["id"], "direction": "right", "dwell_ms": 3500}, headers=auth).status_code == 200

    r = client.post(f"/api/v1/house/{hid}/options", headers=auth).json()
    # first designs at once when the quick generator has two that clear the door-route screen, else the full search
    assert r["success"] and (len(r["options"]) == 2 and r["pending"] > 0 or r.get("pending", 0) == 0 and r["options"])
    r = client.get(f"/api/v1/house/{hid}/options", headers=auth).json()  # solver designs joined in the background
    assert r.get("pending", 0) == 0 and len(r["options"]) >= 2 and len({o["id"] for o in r["options"]}) == len(r["options"])
    assert all(o["judge"]["pass"] for o in r["options"])
    ids = [o["id"] for o in r["options"]]

    r = client.post(f"/api/v1/house/{hid}/options/select", json={"keep": ids[:1], "discard": ids[1:]}, headers=auth).json()
    assert r["options"][0]["id"] == ids[0] and len(r["options"]) >= 1  # the kept one first; refills only from valid layouts
    assert any(v != 0 for v in r["prefs"].values())

    r = _choose(hid, auth, ids[0])
    assert r["status"] == "ready", r["judge_summary"]
    twin = client.get(f"/api/v1/house/{hid}", headers=auth).json()["data"]
    elder = [x for f in twin["floors"] for x in f["rooms"] if x["name"] == "bedroom_elder"]
    assert elder and twin["floors"][0]["rooms"] and any(x["name"] == "bedroom_elder" for x in twin["floors"][0]["rooms"])
    assert twin["metadata"]["boq"]["tiers"]["standard"]["expected"]["total"] > 0

    r = client.post(f"/api/v1/house/{hid}/edit", json={"action": "mirror"}, headers=auth)
    assert r.status_code == 200 and r.json()["status"] == "ready"

    # the full structural design runs in the background after each change; the newest run wins
    import time
    for _ in range(120):
        md = client.get(f"/api/v1/house/{hid}", headers=auth).json()["data"]
        if md["metadata"]["structure_check"]["status"] != "running":
            break
        time.sleep(1)
    assert md["metadata"]["structure_check"]["status"] == "done" and md["structural_design"]["status"] == "done"

    dxf = client.get(f"/api/v1/house/{hid}/export/dxf", headers=auth)
    assert dxf.status_code == 200 and "ENTITIES" in dxf.text and "bedroom_elder" in dxf.text and "S_BEAMS" in dxf.text


def test_writes_need_the_edit_token():
    hid, _ = _new()
    assert client.post(f"/api/v1/house/{hid}/brief", json=BRIEF).status_code == 403
    assert client.post(f"/api/v1/house/{hid}/options").status_code == 403


def test_waitlist_for_flats_and_other_cities():
    hid, auth = _new()
    assert client.post(f"/api/v1/house/{hid}/brief", json={**BRIEF, "build_type": "flat_interior"}, headers=auth).json()["waitlist"] == "flat_interior"
    assert client.post(f"/api/v1/house/{hid}/brief", json={**BRIEF, "city": "pune"}, headers=auth).json()["waitlist"] == "city"


def test_tiny_plot_is_reported_infeasible_not_faked():
    hid, auth = _new()
    client.post(f"/api/v1/house/{hid}/brief", json={**BRIEF, "plot_width_ft": 18, "plot_depth_ft": 25, "road_width_m": 6}, headers=auth)
    r = client.post(f"/api/v1/house/{hid}/options", headers=auth).json()
    assert r["status"] == "infeasible" and "setbacks" in r["reason"]


def test_catalogues_and_extract():
    assert len(client.get("/api/v1/styles").json()["styles"]) >= 40
    assert len(client.get("/api/v1/traditions").json()["traditions"]) == 7
    f = client.post("/api/v1/brief/extract", json={"text": "My mother has knee pain and we have a dog"}).json()["fields"]
    assert f.get("elder_mobility_issue") is True and f.get("pets") is True


def test_style_deck_is_filtered_and_has_no_duplicate_photos():
    allc = client.get("/api/v1/swipe/cards", params={"seed": 1}).json()["cards"]
    assert allc and len({c["file"] for c in allc}) == len(allc)
    from backend.app.api.swipe import photos
    shas = [p["sha1"] for v in photos().values() for p in v]
    assert len(shas) == len(set(shas))  # no image used twice, across styles
    two = client.get("/api/v1/swipe/cards", params={"styles": "goan_portuguese,georgian"}).json()["cards"]
    assert two and {c["style"] for c in two} == {"goan_portuguese", "georgian"}


def test_what_if_preview_then_keep():
    hid, auth = _new()
    client.post(f"/api/v1/house/{hid}/brief", json={**BRIEF, "plot_width_ft": 40, "plot_depth_ft": 60}, headers=auth)
    opts = client.post(f"/api/v1/house/{hid}/options", headers=auth).json()["options"]
    _choose(hid, auth, opts[0]["id"])
    assert client.post(f"/api/v1/house/{hid}/whatif", json={"change": "study", "apply": True}, headers=auth).status_code == 409  # preview first
    r = client.post(f"/api/v1/house/{hid}/whatif", json={"change": "study"}, headers=auth)
    assert r.status_code == 200, r.text
    w = r.json()
    assert w["possible"], w  # a 40x60 plot has room for a study
    assert any(p["t"] == "study" for p in w["preview"])  # reported only when the geometry has one
    r = client.post(f"/api/v1/house/{hid}/whatif", json={"change": "study", "apply": True, "preview_id": w["preview_id"]}, headers=auth)
    assert r.status_code == 200 and r.json()["status"] in ("ready", "needs_review")
    twin = client.get(f"/api/v1/house/{hid}", headers=auth).json()["data"]
    assert any(rm["type"] == "study" for f in twin["floors"] for rm in f["rooms"])
    assert twin["metadata"]["brief"]["wfh_people"] == 1  # the applied change is now the brief


def test_family_vote_and_versions():
    hid, auth = _new()
    client.post(f"/api/v1/house/{hid}/brief", json=BRIEF, headers=auth)
    opts = client.post(f"/api/v1/house/{hid}/options", headers=auth).json()["options"]
    tok = client.post(f"/api/v1/house/{hid}/vote-link", headers=auth).json()["token"]
    assert client.get(f"/api/v1/house/{hid}/vote", params={"t": "wrong"}).status_code == 403
    board = client.get(f"/api/v1/house/{hid}/options", headers=auth).json()["options"]
    assert len(client.get(f"/api/v1/house/{hid}/vote", params={"t": tok}).json()["options"]) == len(board)
    r = client.post(f"/api/v1/house/{hid}/vote", json={"token": tok, "voter": "browser-aaaa1", "name": "Amma", "likes": [opts[1]["id"], "bogus"]})
    assert r.json()["tally"] == {opts[1]["id"]: ["Amma"]}
    assert client.get(f"/api/v1/house/{hid}/votes", headers=auth).json()["people"] == 1
    _choose(hid, auth, opts[0]["id"])
    assert client.post(f"/api/v1/house/{hid}/edit", json={"action": "mirror"}, headers=auth).status_code == 200
    vs = client.get(f"/api/v1/house/{hid}/versions", headers=auth).json()["versions"]
    assert len(vs) == 1
    assert client.post(f"/api/v1/house/{hid}/versions/0/restore", headers=auth).status_code == 200


def test_vote_state_not_public():
    hid, auth = _new()
    client.post(f"/api/v1/house/{hid}/brief", json=BRIEF, headers=auth)
    opts = client.post(f"/api/v1/house/{hid}/options", headers=auth).json()["options"]
    tok = client.post(f"/api/v1/house/{hid}/vote-link", headers=auth).json()["token"]
    client.post(f"/api/v1/house/{hid}/vote", json={"token": tok, "voter": "browser-secret1", "name": "Amma", "likes": [opts[0]["id"]]})
    body = client.get(f"/api/v1/house/{hid}", headers=auth).text
    assert "vote" not in client.get(f"/api/v1/house/{hid}", headers=auth).json()["data"]["metadata"] and "browser-secret1" not in body


def test_exterior_choices_and_text():
    hid, auth = _new()
    client.post(f"/api/v1/house/{hid}/brief", json=BRIEF, headers=auth)
    opts = client.post(f"/api/v1/house/{hid}/options", headers=auth).json()["options"]
    _choose(hid, auth, opts[0]["id"])
    r = client.post(f"/api/v1/house/{hid}/exterior", json={"choices": {"railing": "glass", "window": "nope"}, "text": "exposed brick walls"}, headers=auth)
    assert r.status_code == 200, r.text
    ex = client.get(f"/api/v1/house/{hid}", headers=auth).json()["data"]["metadata"]["look"]["exterior"]
    assert ex["railing"] == "glass" and ex["wall"][0] == "exposed_brick" and ex["window"] != "nope"


def test_render_queued_and_requeued_on_change():
    hid, auth = _new()
    client.post(f"/api/v1/house/{hid}/brief", json=BRIEF, headers=auth)
    opts = client.post(f"/api/v1/house/{hid}/options", headers=auth).json()["options"]
    _choose(hid, auth, opts[0]["id"])
    r1 = client.get(f"/api/v1/house/{hid}", headers=auth).json()["data"]["metadata"]["render"]
    assert r1["status"] == "queued" and r1["key"]
    client.post(f"/api/v1/house/{hid}/exterior", json={"choices": {"railing": "glass"}}, headers=auth)
    r2 = client.get(f"/api/v1/house/{hid}", headers=auth).json()["data"]["metadata"]["render"]
    assert r2["status"] == "queued" and r2["key"] != r1["key"]  # a changed look needs a new photo


def test_photo_request_falls_back_to_queue_without_gpu():
    import base64, io
    from PIL import Image
    hid, auth = _new()
    client.post(f"/api/v1/house/{hid}/brief", json=BRIEF, headers=auth)
    opts = client.post(f"/api/v1/house/{hid}/options", headers=auth).json()["options"]
    buf = io.BytesIO(); Image.new("RGB", (64, 36), "white").save(buf, "PNG")
    img = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    assert client.post(f"/api/v1/house/{hid}/photo", json={"image": img}, headers=auth).status_code == 409  # no design chosen yet
    _choose(hid, auth, opts[0]["id"])
    assert client.post(f"/api/v1/house/{hid}/photo", json={"image": "data:image/png;base64,bm90IGEgcG5n"}, headers=auth).status_code == 422
    r = client.post(f"/api/v1/house/{hid}/photo", json={"image": img}, headers=auth)
    assert r.status_code == 200
    render = client.get(f"/api/v1/house/{hid}", headers=auth).json()["data"]["metadata"]["render"]
    assert render["status"] == "queued" and render.get("fallback")  # no GPU configured in tests -> Kaggle queue


def test_photo_rejects_huge_png_header_and_repeat_requests():
    import base64, io, struct, zlib
    from PIL import Image
    hid, auth = _new()
    client.post(f"/api/v1/house/{hid}/brief", json=BRIEF, headers=auth)
    opts = client.post(f"/api/v1/house/{hid}/options", headers=auth).json()["options"]
    _choose(hid, auth, opts[0]["id"])
    ihdr = struct.pack(">IIBBBBB", 30000, 30000, 8, 2, 0, 0, 0)  # claims 30000 x 30000: refused before decoding
    bomb = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr))
    assert client.post(f"/api/v1/house/{hid}/photo", json={"image": "data:image/png;base64," + base64.b64encode(bomb).decode()}, headers=auth).status_code == 422
    buf = io.BytesIO(); Image.new("RGB", (64, 36), "white").save(buf, "PNG")
    img = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    first = client.post(f"/api/v1/house/{hid}/photo", json={"image": img}, headers=auth).json()["render"]
    again = client.post(f"/api/v1/house/{hid}/photo", json={"image": img}, headers=auth).json()["render"]
    assert again.get("fallback") and again["key"] == first["key"]  # already queued: no second job


def test_contact_form_validates_and_accepts():
    assert client.post("/api/v1/contact", json={"message": "hi"}).status_code == 422  # too short
    assert client.post("/api/v1/contact", json={"message": "How do I share my design?", "email": "not-an-email"}).status_code == 422
    assert client.post("/api/v1/contact", json={"topic": "question", "message": "How do I share my design?"}).json()["success"]
    assert client.post("/api/v1/contact", json={"message": "buy cheap pills now", "website": "spam.example"}).json()["success"]


def test_preview_needs_a_chosen_design_and_a_jpeg():
    import base64, io
    from PIL import Image
    hid, auth = _new()
    buf = io.BytesIO(); Image.new("RGB", (64, 36), "white").save(buf, "JPEG")
    jpg = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    assert client.post(f"/api/v1/house/{hid}/preview", json={"image": jpg}, headers=auth).status_code == 409
    client.post(f"/api/v1/house/{hid}/brief", json=BRIEF, headers=auth)
    opts = client.post(f"/api/v1/house/{hid}/options", headers=auth).json()["options"]
    _choose(hid, auth, opts[0]["id"])
    assert client.post(f"/api/v1/house/{hid}/preview", json={"image": "data:image/jpeg;base64,bm90IGEganBn"}, headers=auth).status_code == 422
    assert client.post(f"/api/v1/house/{hid}/preview", json={"image": jpg}, headers=auth).status_code == 200
    assert client.post(f"/api/v1/house/{hid}/preview", json={"image": jpg}).status_code in (401, 403)  # needs edit rights


def test_photo_takes_an_exact_depth_map_of_the_same_size(monkeypatch):
    import base64
    import struct
    import zlib
    from backend.app.services import photo

    def png(w, h):
        raw = b"".join(b"\x00" + b"\x80" * w for _ in range(h))
        chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
        return "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
                                                         + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")).decode()
    seen = []
    monkeypatch.setattr(photo, "make_photo", lambda hid, key, guide, depth=None, windows=None: seen.append(depth))
    hid, auth = _new()
    client.post(f"/api/v1/house/{hid}/brief", json=BRIEF, headers=auth)
    opts = client.post(f"/api/v1/house/{hid}/options", headers=auth).json()["options"]
    _choose(hid, auth, opts[0]["id"])
    bad = client.post(f"/api/v1/house/{hid}/photo", json={"image": png(64, 32), "depth": png(32, 32)}, headers=auth)
    assert bad.status_code == 422 and "same size" in bad.text
    ok = client.post(f"/api/v1/house/{hid}/photo", json={"image": png(64, 32), "depth": png(64, 32)}, headers=auth)
    assert ok.status_code == 200 and seen and seen[-1][:4] == b"\x89PNG"
