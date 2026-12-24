"""The design brief: everything the generator reads. Questionnaire v2 and the eval briefs both produce this."""
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field, model_validator

LIFT_FROM_FLOORS = 3  # storeys (incl. ground) from which a lift is mandatory
Strictness = Literal["off", "soft", "strict"]
TRADITIONS = ("vaastu", "sthapatya_veda", "mayamatam", "feng_shui", "islamic", "jain", "biophilic")


class Brief(BaseModel):
    build_type: Literal["new_plot", "renovation", "flat_interior"] = "new_plot"
    city: str = Field(default="mumbai", max_length=40)
    plot_kind: Literal["urban", "farmhouse"] = "urban"  # farmhouse: rural plot, the state's farmhouse rules
    state: str = Field(default="", max_length=40)  # for a farmhouse: e.g. "haryana"; unknown -> generic farmhouse rules
    plot_width_ft: float = Field(default=30, ge=15, le=600)  # town plots up to 200 x 300 ft (checked below)
    plot_depth_ft: float = Field(default=40, ge=15, le=600)
    road_width_m: float = Field(default=9, ge=3, le=60)
    facing: Literal["N", "E", "S", "W"] = "E"
    corner_plot: bool = False
    corner_side: Optional[Literal["left", "right"]] = None  # which side (seen from the road) is the second road; None = right
    # what lies beyond each non-road boundary (affects windows that face it); unknown until surveyed
    neighbours: Dict[Literal["left", "right", "rear"], Literal["open", "building", "unknown"]] = Field(default_factory=dict)
    ground_level_m: Optional[float] = Field(default=None, ge=-3, le=3)  # plot ground above the road crown; None = assumed level
    surveyed: bool = False  # plot dimensions, gate and levels come from a site survey
    soil: Literal["black_cotton", "red_soil", "hard_rock", "coastal"] = "black_cotton"
    floors_wanted: int = Field(default=2, ge=1, le=5)  # capped later by what the plot's rules allow
    parking: Literal["none", "two_wheeler", "car"] = "two_wheeler"
    cars: int = Field(default=1, ge=0, le=4)
    # each car must be able to leave without moving another (side by side); False allows tandem (one behind the other)
    independent_cars: bool = True
    parking_place: Literal["covered", "open_drive"] = "covered"  # covered: a car porch in the house; open_drive: the front yard
    # the vehicle gate on the frontage: [from, to] in ft from the plot's left corner as seen from the road (site survey);
    # None: not surveyed, a gate is assumed wherever the car bay meets the front setback
    gate_ft: Optional[List[float]] = Field(default=None, min_length=2, max_length=2)
    two_wheelers: int = Field(default=0, ge=0, le=6)
    flood_prone: bool = False  # street waterlogs in monsoon -> higher plinth
    future_extra_floor: bool = False  # size columns/footings for one more storey later
    lift: Literal["none", "shaft", "lift"] = "none"  # shaft = space reserved now, lift fitted later
    low_maintenance: bool = False
    budget_inr: float = Field(default=4_000_000, ge=100_000, le=1_000_000_000)
    tier: Literal["economy", "standard", "premium"] = "standard"
    adults: int = Field(default=2, ge=1, le=12)
    elders: int = Field(default=0, ge=0, le=6)
    elder_mobility_issue: bool = False
    # Household as people describe it (questionnaire v3). When given, adults/elders are derived from these.
    couples: Optional[int] = Field(default=None, ge=0, le=6)
    singles: Optional[int] = Field(default=None, ge=0, le=12)
    elder_couples: Optional[int] = Field(default=None, ge=0, le=3)
    elder_singles: Optional[int] = Field(default=None, ge=0, le=6)
    bedrooms: Optional[int] = Field(default=None, ge=1, le=8)  # the user's own count overrides the suggestion
    bathrooms: Optional[int] = Field(default=None, ge=1, le=8)  # None: as the program derives them; counted only when reachable
    # where each input came from (field -> user | default | site); requested items the family set are required
    sources: Dict[str, Literal["user", "default", "site"]] = Field(default_factory=dict, max_length=80)
    # the family's own demotions: requirement id (e.g. "room.study") -> required | preferred
    priorities: Dict[str, Literal["required", "preferred"]] = Field(default_factory=dict, max_length=30)
    kids: int = Field(default=0, ge=0, le=8)
    pets: bool = False
    wfh_people: int = Field(default=0, ge=0, le=8)
    joint_family: bool = False
    rental_floor: bool = False
    puja: Literal["none", "nook", "room"] = "nook"
    # private: bedrooms and the study open off a passage or lounge; open: they may also open off living/dining (less corridor)
    bedroom_privacy: Literal["private", "open"] = "private"
    kitchen: Literal["closed", "open"] = "closed"  # open: kitchen + dining flow into living, no separate dining room
    guest_room: bool = False
    help_room: bool = False  # live-in domestic help
    laundry: bool = False  # separate wash/utility area
    store_room: bool = False
    master_dressing: bool = False  # walk-in dressing in the master bedroom
    # rooms a practising architect's villa programme adds (reviewed against a real farmhouse drawing set)
    dressing_all: bool = False  # a dressing room beside every bedroom, not only the master
    mud_room: bool = False  # side entrance for shoes, coats and deliveries, beside the kitchen
    pantry: bool = False  # walk-in larder off the kitchen
    working_kitchen: bool = False  # the kitchen is a show kitchen; cooking, washing and storage in a working kitchen behind it
    gym: bool = False
    deck: bool = False  # covered rear deck / outdoor kitchen opening off the living room
    courtyard: bool = False  # an open-to-sky courtyard (or, on a narrow plot, a skylit double-height void)
    double_height_living: bool = False  # the living room rises through two floors
    sunken_living: bool = False  # the living room a few steps below the floor (never with a wheelchair user)
    tall_openings: bool = False  # 12 ft floor-to-floor with 9 ft doors and full-height windows (fewer floors fit the height limit)
    # compact: code-minimum second rooms with fold-away furniture (wall bed, fold-down dining, sofa-cum-bed, wall desk)
    # instead of separate dining/guest/study rooms. Set automatically when standard sizes don't fit the plot.
    compact: bool = False
    # the user's own minimum floor area (m2) per room type or room id, e.g. {"bedroom": 12, "kitchen": 8}; never below code
    room_sizes: Dict[str, float] = Field(default_factory=dict, max_length=20)
    terrace_garden: bool = False
    # training data, only with the user's analytics consent: what the description filled in (to compare with the brief
    # they finally saved) and, on the options board, their keep/discard rounds
    consent_training: bool = False
    extracted: Dict[str, object] = Field(default_factory=dict, max_length=60)
    # the road sewer's invert depth below the road at the connection (m), from a survey or the utility; None: not known
    sewer_invert_m: Optional[float] = Field(default=None, ge=0, le=8)
    sewer_available: bool = True  # municipal sewer at the road; otherwise a septic tank and soak pit (IS 2470)
    soil_sbc_kn_m2: Optional[float] = Field(default=None, ge=50, le=1000)  # from a soil test report; None = assume weakest
    # code values changed by a verified professional: {rule: {value, reason, by}}; set only through the overrides API
    overrides: Dict[str, Dict[str, object]] = Field(default_factory=dict, max_length=20)
    traditions: Dict[str, Strictness] = Field(default_factory=lambda: {"vaastu": "soft"})
    styles: List[str] = Field(default_factory=list, max_length=60)  # no cap: pick as many as you like
    styles_locked: bool = False  # true when the user picked styles by hand; swipes then don't override them
    free_text: str = Field(default="", max_length=2000)
    # the user's own exterior choices (element -> option id, or a hex colour for "wall_colour"/"accent_colour");
    # they win over the style's defaults. Validated against exterior_vocab.json.
    exterior: Dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _derive(self):
        if self.plot_kind == "urban" and (self.plot_width_ft > 200 or self.plot_depth_ft > 300):
            raise ValueError("A town plot can be up to 200 ft wide and 300 ft long; choose a farmhouse plot for larger land.")
        # extracted: only the shape the extractor produces (brief field -> short scalar, or a small list/dict of them)
        ok = lambda v: isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= 120)
        self.extracted = {k: v for k, v in self.extracted.items() if k in type(self).model_fields and k != "extracted" and (
            ok(v) or (isinstance(v, list) and len(v) <= 12 and all(ok(x) for x in v))
            or (isinstance(v, dict) and len(v) <= 12 and all(isinstance(a, str) and len(a) <= 40 and ok(b) for a, b in v.items())))}
        self.room_sizes = {k: min(60.0, max(0.5, float(v))) for k, v in self.room_sizes.items() if len(k) <= 30}
        self.sources = {k: v for k, v in self.sources.items() if k in type(self).model_fields and k not in ("sources", "priorities")}
        self.priorities = {k: v for k, v in self.priorities.items() if len(k) <= 40}
        if self.exterior:
            from backend.app.services import look  # lazy: look imports models
            self.exterior = look.valid_overrides(self.exterior)
        if self.couples is not None or self.singles is not None:
            self.adults = min(12, max(1, 2 * (self.couples or 0) + (self.singles or 0)))
        if self.elder_couples is not None or self.elder_singles is not None:
            self.elders = min(6, 2 * (self.elder_couples or 0) + (self.elder_singles or 0))
        if self.floors_wanted >= LIFT_FROM_FLOORS and self.lift == "none":
            self.lift = "lift"  # a lift is mandatory from 3 storeys
        if self.parking == "car" and self.cars == 0:
            self.cars = 1
        return self

    @property
    def dining_seats(self) -> int:
        """Dining table seats, from the household (4, 6 or 8); no longer asked."""
        n = self.adults + self.elders + self.kids
        return min(8, max(4, n + n % 2))

    @property
    def bedrooms_needed(self) -> int:
        """Bedrooms incl. the elders' (guest room is separate). 1 per couple, single adult, elder couple or single elder,
        1 per 2 children; the user's own count wins."""
        if self.bedrooms:
            return self.bedrooms
        if self.couples is not None or self.singles is not None:
            n = max(1, (self.couples or 0) + (self.singles or 0)) + (self.elder_couples or 0) + (self.elder_singles or 0)
            return min(8, n + -(-self.kids // 2))
        n = max(1, -(-self.adults // 2))  # couples share
        if self.elders:
            n += 1
        if self.kids:
            n += 1 if self.kids <= 2 else 2
        return min(n, 6)


def brief_from_dict(d: dict) -> Brief:
    """Accepts eval-brief rows (extra keys like id/expect are ignored)."""
    return Brief(**{k: v for k, v in d.items() if k in Brief.model_fields})
