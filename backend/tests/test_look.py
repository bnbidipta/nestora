"""House looks: options get different archetypes; every look fits the height limit and setbacks; the judge checks it."""
from backend.app.models.brief import Brief
from backend.app.models.twin import HouseTwin
from backend.app.services import look, orchestrator
from backend.app.services.judge import JudgeService
from backend.app.services.repository import HouseTwinRepository


def _house(styles):
    twin = HouseTwinRepository.create(HouseTwin(house_id=f"nest_look{len(styles)}{abs(hash(tuple(styles))) % 10**6}"))
    twin.metadata["brief"] = Brief(plot_width_ft=40, plot_depth_ft=60, floors_wanted=2, couples=1, kids=2, styles=styles).model_dump()
    HouseTwinRepository.save(twin)
    return twin.house_id


def test_options_look_different_and_fit_rules():
    r = orchestrator.start_options(_house(["kerala_nalukettu"]), seed=1)
    archs = [o["look"]["archetype"] for o in r["options"]]
    assert len(set(archs)) == len(archs), archs
    assert archs[0] == "sloped"  # Kerala leads with a pitched tiled roof
    for o in r["options"]:
        assert o["pass"], o["judge"]


def test_judge_catches_too_tall_roof():
    hid = _house(["kerala_nalukettu"])
    opts = orchestrator.start_options(hid, seed=2)["options"]
    sloped = next(o for o in opts if o["look"]["roof"]["pitch_deg"])
    try:
        orchestrator.choose(hid, sloped["id"])
    except orchestrator.AcceptanceRequired as e:  # a compromise: accept exactly its changes, as the family would
        orchestrator.choose(hid, sloped["id"], e.detail)
    twin = HouseTwinRepository.get(hid)
    assert JudgeService.validate_house(twin).passed
    twin.metadata["look"]["roof"]["pitch_deg"] = 70  # a roof far too steep for the height limit
    twin.metadata["look"]["shading"]["chhajja_m"] = 9
    codes = {f["rule_id"] for f in JudgeService.validate_house(twin).to_dict()["failures"]}
    assert {"B_HEIGHT", "B_PROJECTION"} <= codes


def test_flat_styles_lead_with_terraces():
    assert look.order(["minimalist"])[0] in ("terrace", "stepped")


def _cand(arch="terrace"):
    return {"id": "t", "floors": 2, "look_archetype": arch, "envelope": {"width_m": 9.2, "depth_m": 13.8},
            "rules": {"max_height_m": 15.0, "setback_front_m": 3.0, "setback_side_m": 1.5, "setback_rear_m": 1.5}}


def test_shape_choices_override_the_archetype_and_style():
    from types import SimpleNamespace
    from backend.app.services import derive
    st = derive.styles()["farmhouse"]
    lk = look.build(SimpleNamespace(styles=["farmhouse"], exterior={}), _cand(), st)
    assert lk["roof"]["form"] == "gable" and lk["exterior"]["porch"] == "wrap_around" and lk["exterior"]["porch_side_m"] > 0
    own = {"roof_form": "low_hip", "dormers": "gable_dormers", "facade_layout": "symmetric", "porch": "front"}
    lk = look.build(SimpleNamespace(styles=["farmhouse"], exterior=own), _cand(), st)  # mix and match: user's shape wins
    assert lk["roof"]["form"] == "hip" and lk["roof"]["pitch_deg"] <= 18 and lk["roof"]["dormers"] and lk["facade"]["symmetric"]
    assert lk["exterior"]["porch_side_m"] == 0
    flat = look.build(SimpleNamespace(styles=["farmhouse"], exterior={"roof_form": "flat"}), _cand("sloped"), st)
    assert flat["roof"]["form"] == "flat" and flat["archetype"] == "terrace"


def test_symmetric_front_centres_the_street_door():
    from backend.app.models.twin import Geometry, Opening, Wall
    w = Wall(id="w", floor=0, x0=0, y0=0, x1=10, y1=0, thickness_m=0.23, sides=[None, "living"], faces="front")
    door = Opening(id="d", kind="door", floor=0, wall="w", offset_m=1.0, width_m=1.0, height_m=2.1, clear_width_m=0.9, connects=["living", None])
    geo = Geometry.model_construct(walls=[w], openings=[door])  # only walls and openings matter here
    from backend.app.services import geometry
    assert geometry.symmetric_front(geo) == 1
    assert abs(door.offset_m + door.width_m / 2 - 5.0) < 0.01


def test_tall_openings_scale_heights_and_cost():
    from backend.app.services import derive, pack
    tall = pack.for_brief(Brief(plot_width_ft=40, plot_depth_ft=60, tall_openings=True))
    std = pack.for_brief(Brief(plot_width_ft=40, plot_depth_ft=60))
    assert tall["floor_height_m"] == 3.66 and tall["door_h_m"] == 2.74 and std["floor_height_m"] == 3.0
    assert pack.stair_box(tall)["risers"] > pack.stair_box(std)["risers"]
    assert abs(derive.cand_height_factor({"rules": tall}) - 1.22) < 1e-9 and derive.cand_height_factor({"rules": std}) == 1.0
    assert abs(derive.openings_factor({"rules": tall}) - 2.74 / 2.1) < 1e-9


def test_villa_programme_adds_the_architects_rooms():
    from backend.app.services import generator, pack
    b = Brief(plot_width_ft=60, plot_depth_ft=90, floors_wanted=2, couples=2, kids=1, dressing_all=True, mud_room=True,
              pantry=True, working_kitchen=True, gym=True, deck=True)
    rooms = generator.program(b, pack.for_brief(b), 2, "two_wheeler", False)
    types = {x["type"] for x in rooms}
    assert {"dress", "mud", "pantry", "kitchen_work", "gym", "deck"} <= types
    beds = [x["id"] for x in rooms if x["type"].startswith("bedroom")]
    assert {f"dress_{b_}" for b_ in beds} <= {x["id"] for x in rooms}  # a dressing room for every bedroom
    assert "deck" in generator.NON_FSI


def test_upper_windows_stack_over_the_ones_below():
    from backend.app.models.twin import Geometry, Opening, Wall
    from backend.app.services import geometry
    mk = lambda f: Wall(id=f"w{f}", floor=f, x0=0, y0=0, x1=10, y1=0, thickness_m=0.23, sides=[None, "r"], faces="front")
    win = lambda i, f, off: Opening(id=i, kind="window", floor=f, wall=f"w{f}", offset_m=off, width_m=1.2, height_m=1.2,
                                    sill_m=0.9, clear_width_m=1.2, connects=["r", None])
    lo, hi = win("a", 0, 2.0), win("b", 1, 3.0)
    geo = Geometry.model_construct(walls=[mk(0), mk(1)], openings=[lo, hi])
    assert geometry.align_windows(geo) == 1 and hi.offset_m == lo.offset_m


def test_farmhouse_rules_by_state_with_a_generic_fallback():
    from backend.app.services import pack
    har = pack.for_brief(Brief(plot_width_ft=300, plot_depth_ft=300, plot_kind="farmhouse", state="Haryana"))
    gen = pack.for_brief(Brief(plot_width_ft=300, plot_depth_ft=300, plot_kind="farmhouse", state="kerala"))
    assert "Haryana" in har["city"] and "generic" in gen["city"]
    assert har["setback_front_m"] == 15 and har["coverage_max_m2"] == 800  # over two acres: flat caps
    env = pack.envelope(300 * pack.FT, 300 * pack.FT, har)
    assert abs(env["area_m2"] - 800) < 1  # footprint held to the coverage
    small = pack.for_brief(Brief(plot_width_ft=120, plot_depth_ft=113, plot_kind="farmhouse", state="haryana"))
    assert any("minimum for a farmhouse" in a for a in small["band_assumptions"])
    import pytest
    with pytest.raises(ValueError):
        Brief(plot_width_ft=250, plot_depth_ft=200)  # a town plot keeps its size limit


def test_photo_prompt_spells_out_the_front_windows_and_doors():
    from backend.app.models.twin import Geometry, Opening, Wall
    from backend.app.services import photo
    w = lambda f, faces: Wall(id=f"{faces}{f}", floor=f, x0=0, y0=0, x1=10, y1=0, thickness_m=0.23, sides=[None, "r"], faces=faces)
    o = lambda i, k, f, wall, c: Opening(id=i, kind=k, floor=f, wall=wall, offset_m=1, width_m=1, height_m=1, sill_m=0.9,
                                         clear_width_m=1, connects=c)
    geo = Geometry.model_construct(walls=[w(0, "front"), w(1, "front"), w(0, "rear")], openings=[
        o("a", "window", 0, "front0", ["r", None]), o("b", "door", 0, "front0", ["r", None]),
        o("c", "window", 1, "front1", ["r", None]), o("d", "window", 1, "front1", ["r", None]),
        o("e", "window", 0, "rear0", ["r", None])])
    assert photo.facade_counts(geo) == [{"floor": 0, "windows": 1, "doors": 1}, {"floor": 1, "windows": 2, "doors": 0}]
    p = photo.prompt_for({"style": "georgian"}, photo.facade_counts(geo))
    assert "ground floor 1 window and 1 door; first floor 2 windows; no other windows or doors" in p


def test_open_drive_parks_cars_in_a_deep_front_setback():
    from backend.app.services import requirements
    b = Brief(plot_width_ft=120, plot_depth_ft=113, plot_kind="farmhouse", parking="car", cars=2, parking_place="open_drive")
    deep = requirements.open_drive(b, {"rules": {"setback_front_m": 6.0}})
    shallow = requirements.open_drive(b, {"rules": {"setback_front_m": 3.0}})
    assert deep["cars"] >= 2 and not deep["blocked"]
    assert shallow["cars"] == 0 and "front setback" in shallow["blocked"][0]


def test_state_farmhouse_packs_follow_the_notified_rules():
    from backend.app.services import pack
    pb = pack.for_brief(Brief(plot_width_ft=330, plot_depth_ft=330, plot_kind="farmhouse", state="punjab"))
    assert pb["setback_front_m"] == 15 and pb["max_floors"] == 2 and pb["fsi_max"] == 0.05  # PUDA Building Rules 2021
    mh = pack.for_brief(Brief(plot_width_ft=600, plot_depth_ft=600, plot_kind="farmhouse", state="Maharashtra"))
    assert mh["coverage_max_m2"] == 400 and round(mh["fsi_max"] * 600 * 600 * pack.FT * pack.FT) == 400  # UDCPR 4.11(ix)
    assert "generic" in pack.for_brief(Brief(plot_width_ft=200, plot_depth_ft=200, plot_kind="farmhouse", state="karnataka"))["city"]


def test_rupees_in_indian_grouping():
    from backend.app.services.derive import inr
    assert [inr(n) for n in (999, 1000, 100000, 2185495, 123456789)] == ["₹999", "₹1,000", "₹1,00,000", "₹21,85,495", "₹12,34,56,789"]
