from typing import List, Dict, Any, Literal, Optional
from pydantic import BaseModel, Field, PrivateAttr


class PlotInfo(BaseModel):
    address: str = Field(default="Mumbai, 19.07, 72.87")
    plot_width_ft: float = Field(default=30.0, description="Plot width along road frontage")
    plot_depth_ft: float = Field(default=40.0, description="Plot depth")
    plot_area_sqft: float = Field(default=1200.0, description="Gross plot area in sqft")
    orientation: str = Field(default="East", description="Plot front orientation: North, South, East, West")
    road_width_ft: float = Field(default=30.0, description="Abutting road width in ft")
    soil_type: str = Field(default="black_cotton", description="Soil type: black_cotton, red_soil, rocky")
    water_table_m: float = Field(default=4.5, description="Depth of water table in meters")


class PetInfo(BaseModel):
    type: str = Field(default="dog")
    breed: str = Field(default="Labrador")


class FamilyInfo(BaseModel):
    adults: int = Field(default=3)
    elders: int = Field(default=1)
    toddlers: int = Field(default=1)
    pets: List[PetInfo] = Field(default_factory=lambda: [PetInfo()])
    wfh_members: int = Field(default=1)
    joint_family: bool = Field(default=True)
    disabilities: List[str] = Field(default_factory=lambda: ["elder_knee_pain"])
    faith: str = Field(default="vaastu_soft")


class BudgetInfo(BaseModel):
    total_budget_inr: float = Field(default=2000000.0)
    contingency_pct: float = Field(default=10.0)
    construction_cost_sqft_inr: Optional[float] = Field(default=1800.0)


class ColorWall(BaseModel):
    name: str = Field(default="Warm White")
    rgb: str = Field(default="245,240,230")
    cmyk: str = Field(default="0,2,6,4")
    lrv: int = Field(default=85, description="Light Reflectance Value 0-100")
    hex: Optional[str] = Field(default="#F5F0E6")


class Room(BaseModel):
    name: str = Field(description="Room identifier: living, bedroom_master, bedroom_elder, kitchen, toilet_1, etc.")
    length_ft: float
    width_ft: float
    area_sqft: float
    window_area_sqft: float = Field(default=15.0)
    door_width_mm: int = Field(default=900)
    color_wall_A: ColorWall = Field(default_factory=ColorWall)
    color_accent: Optional[ColorWall] = None
    material_floor: str = Field(default="vitrified_tiles")
    x: Optional[float] = Field(default=0.0, description="Offset x in ft on floor plan")
    y: Optional[float] = Field(default=0.0, description="Offset y in ft on floor plan")
    has_attached_bath: Optional[bool] = False
    is_ground_floor: Optional[bool] = True
    type: Optional[str] = None
    exterior: Optional[bool] = None
    compass: Optional[str] = None
    opens_to: Optional[str] = None  # the room this one's door opens onto (from the plan solver)


class Floor(BaseModel):
    floor_no: int = Field(default=0, description="0 = Ground Floor, 1 = First Floor")
    floor_height_ft: float = Field(default=10.5, description="Floor-to-floor height in ft")
    clear_height_ft: float = Field(default=9.2, description="Finished floor to ceiling clear height")
    area_sqft: float = Field(default=950.0, description="Built-up area on this floor")
    rooms: List[Room] = Field(default_factory=list)


class Column(BaseModel):
    x: float = Field(description="Coordinate x in feet from bottom-left corner of building")
    y: float = Field(description="Coordinate y in feet from bottom-left corner of building")
    size_mm: int = Field(default=230, description="Column square dimension in mm (e.g. 230x230 or 230x300)")
    size_y_mm: Optional[int] = Field(default=230)
    load_tons: float = Field(default=12.0, description="Axial load in metric tons")
    reason: Optional[str] = Field(default="Load 12 tons, soil bearing capacity 120 kN/m2 per IS 456")


class Beam(BaseModel):
    span_m: float = Field(description="Clear beam span in meters")
    depth_mm: int = Field(description="Effective beam depth in mm (e.g. span/16)")
    width_mm: int = Field(default=230)
    start_col_idx: Optional[int] = None
    end_col_idx: Optional[int] = None
    reason: Optional[str] = Field(default="Span/16 thumb rule per IS 456:2000 deflection criteria")


class Foundation(BaseModel):
    type: str = Field(default="raft", description="raft, isolated, strip, pile")
    depth_ft: float = Field(default=4.5)
    bearing_capacity_kn_m2: float = Field(default=120.0)
    reason: Optional[str] = Field(default="Black cotton expansive soil requires 4.5ft deep raft foundation")


class Structure(BaseModel):
    columns: List[Column] = Field(default_factory=list)
    beams: List[Beam] = Field(default_factory=list)
    foundation: Foundation = Field(default_factory=Foundation)
    safety_factor: float = Field(default=1.5, description="Partial safety factor for concrete/steel limit state")
    wall_load_bearing_mm: int = Field(default=230)
    wall_partition_mm: int = Field(default=115)


class WastePipe(BaseModel):
    type: str = Field(default="soil", description="soil (black) or waste (grey)")
    dia_mm: int = Field(default=110)
    slope: str = Field(default="1:60", description="Hydraulic gradient 1:60 to 1:100 per IS 1742")


class ACUnit(BaseModel):
    type: str = Field(default="split")
    tonnage: float = Field(default=1.5)
    room: str = Field(default="living")


class MEP(BaseModel):
    electrical_points: int = Field(default=45)
    waste_pipes: List[WastePipe] = Field(default_factory=lambda: [WastePipe()])
    pump_head_m: float = Field(default=12.0, description="Pump head required in meters")
    electrical_water_separation_mm: int = Field(default=350, description="Minimum distance between conduit and plumbing")
    ac_units: List[ACUnit] = Field(default_factory=list)


class StyleInfo(BaseModel):
    primary_style: str = Field(default="japanese")
    secondary_style: str = Field(default="forest")
    mix_pct: str = Field(default="70/30")
    taste_vector: List[float] = Field(default_factory=lambda: [0.12, -0.03])


class BOQ(BaseModel):
    cement_bags: int = Field(default=720, description="Total 50kg bags of OPC 43/53 or PPC")
    steel_kg: int = Field(default=6300, description="Total Fe500 TMT reinforcement rebar in kg")
    sand_tons: Optional[float] = Field(default=45.0)
    aggregate_tons: Optional[float] = Field(default=60.0)
    bricks_count: Optional[int] = Field(default=18000)
    cost_breakdown: Dict[str, float] = Field(
        default_factory=lambda: {
            "foundation": 400000.0,
            "structure": 700000.0,
            "mep": 250000.0,
            "finishing": 650000.0
        }
    )
    total_cost_inr: float = Field(default=2000000.0)
    monthly_emi_inr: Optional[float] = Field(default=17500.0)


class SwipeRecord(BaseModel):
    card_id: str
    deck: str
    direction: str  # "right" or "left"
    dwell_ms: int


# ---- explicit geometry (PR 3). Metres, envelope frame: x from the left setback line, y from the front setback line.

class SiteFacts(BaseModel):
    units: Literal["m"] = "m"
    plot_m: List[float] = Field(description="plot width along the frontage, depth")
    boundary: List[List[float]] = Field(description="plot corners in the envelope frame")
    setbacks_m: Dict[str, float] = Field(description="front, rear, left, right")
    frontage: List[str] = Field(description="plot edges on a road: front, and left/right on a corner plot")
    road_width_m: float
    corner: Optional[str] = None
    orientation: str
    levels_m: Dict[str, float] = Field(description="road, ground (plot), finished floor of the lowest storey")
    neighbours: Dict[str, str] = Field(default_factory=dict, description="edge -> road, open, building or unknown")
    surveyed: bool = False
    sources: Dict[str, str] = Field(default_factory=dict, description="fact -> user, default or site")
    assumptions: List[str] = Field(default_factory=list)


class Space(BaseModel):
    id: str
    type: str
    floor: int
    x: float
    y: float
    w: float
    d: float
    level_m: float = Field(description="finished floor level above the road")


class Wall(BaseModel):
    id: str
    floor: int
    x0: float
    y0: float
    x1: float
    y1: float
    thickness_m: float
    sides: List[Optional[str]] = Field(description="space on the low side and on the high side of the line; None = outside")
    kind: Literal["wall", "parapet", "open"] = "wall"
    faces: Optional[str] = Field(None, description="for an outside wall: front, rear, left or right")
    open_m: Optional[float] = Field(None, description="for an outside wall: free distance before the boundary or own building")
    open_to: Optional[str] = Field(None, description="what ends that distance: boundary, or the space id of own building")


class Opening(BaseModel):
    id: str
    kind: Literal["door", "archway", "window", "vent"]
    floor: int
    wall: str
    offset_m: float = Field(description="from the wall's start point")
    width_m: float
    height_m: float
    sill_m: float = 0.0
    clear_width_m: float
    connects: List[Optional[str]] = Field(description="the two spaces; None = outside")
    swing_into: Optional[str] = None
    threshold_mm: int = 0
    from_hint: bool = Field(False, description="placed where the plan solver's opens_to said")


class StairFlight(BaseModel):
    risers: int
    rise_mm: float
    tread_mm: float
    width_m: float
    run_m: float


class Stair(BaseModel):
    id: str
    space: str
    from_floor: int
    to_floor: int
    axis: Literal["x", "y"]
    flights: List[StairFlight]
    landing_depth_m: Optional[float] = Field(None, description="None: no modelled landing (unknown)")
    headroom_m: Optional[float] = Field(None, description="None: overhead structure not modelled (unknown)")
    headroom_note: str = ""


class Feature(BaseModel):
    """A spatial idea the design is organised around (PR 4): what it is, which floors it crosses, which openings face it,
    who can enter it and who can see into it."""
    id: str
    kind: Literal["courtyard", "void", "terrace"]
    floors: List[int]
    x: float
    y: float
    w: float
    d: float
    area_m2: float
    open_to_sky: bool
    openings: List[str] = Field(default_factory=list)
    access: List[str] = Field(default_factory=list, description="spaces with a door onto it")
    sees: List[str] = Field(default_factory=list, description="spaces with a window or open edge onto it")


class Geometry(BaseModel):
    revision: int = 0
    rules_version: str = ""
    site: SiteFacts
    spaces: List[Space] = Field(default_factory=list)
    walls: List[Wall] = Field(default_factory=list)
    openings: List[Opening] = Field(default_factory=list)
    stairs: List[Stair] = Field(default_factory=list)
    features: List[Feature] = Field(default_factory=list)
    concept: Optional[str] = None


class RuleResult(BaseModel):
    rule: str
    element: str
    status: Literal["pass", "fail", "unknown", "not_applicable"]
    measured: Any = None
    required: Any = None
    unit: str = ""
    source: str = ""
    evidence: bool = Field(description="True when the measurement comes from modelled geometry or surveyed data")
    reason: str = ""


class HouseTwin(BaseModel):
    """
    House Twin JSON - Single Source of Truth for Nestora.
    """
    house_id: str = Field(default="nest_pilot_001")
    version: str = Field(default="1.0")
    status: str = Field(default="draft", description="draft, generating, ready, failed")
    created_at: Optional[str] = None
    plot: PlotInfo = Field(default_factory=PlotInfo)
    family: FamilyInfo = Field(default_factory=FamilyInfo)
    budget: BudgetInfo = Field(default_factory=BudgetInfo)
    floors: List[Floor] = Field(default_factory=list)
    structure: Structure = Field(default_factory=Structure)
    mep: MEP = Field(default_factory=MEP)
    style: StyleInfo = Field(default_factory=StyleInfo)
    boq: BOQ = Field(default_factory=BOQ)
    swipe_history: List[SwipeRecord] = Field(default_factory=list)
    # Engine outputs (brief models 4-11). Each is recomputed from the layout by services/derive.py.
    climate: Dict[str, Any] = Field(default_factory=dict)
    sound: Dict[str, Any] = Field(default_factory=dict)
    paint: Dict[str, Any] = Field(default_factory=dict)
    materials: Dict[str, Any] = Field(default_factory=dict)
    furniture: Dict[str, Any] = Field(default_factory=dict)
    mep_routes: Dict[str, Any] = Field(default_factory=dict)
    land: Dict[str, Any] = Field(default_factory=dict)
    suggestions: List[Dict[str, Any]] = Field(default_factory=list)
    # full structural design (engines/structure.py), filled in the background after each design change
    structural_design: Dict[str, Any] = Field(default_factory=dict)
    # explicit site, walls, openings and stairs, and the machine-readable rule results checked against them (PR 3)
    geometry: Optional[Geometry] = None
    checks: List[RuleResult] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    # the storage revision this copy was read at (repository); a save from a stale copy is a conflict
    _rev: Optional[int] = PrivateAttr(default=None)
