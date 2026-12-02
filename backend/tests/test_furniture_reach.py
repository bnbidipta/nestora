from backend.app.models.brief import Brief
from backend.app.models.twin import Floor, HouseTwin, Room
from backend.app.services.engines import furniture


def test_bedroom_furniture_stays_walkable():
    """A small bedroom: everything placed must be reachable from the door (the old greedy placer could box items in)."""
    r = Room(name="Bedroom 2", type="bedroom", x=0, y=0, length_ft=10, width_ft=11, area_sqft=110, door_width_mm=900)
    twin = HouseTwin(house_id="t", floors=[Floor(floor_no=0, rooms=[r])])
    out = furniture.place_room(r, [r], twin, Brief(wfh_people=1))
    assert out["items"], out
    bodies = [(i["x"], i["y"], i["w"], i["d"]) for i in out["items"]]
    assert furniture._reachable(r, bodies, tuple(out["door_zone"]), [tuple(out["door_zone"])])
