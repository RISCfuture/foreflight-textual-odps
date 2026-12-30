"""The ODP abstract syntax tree: what the text grammar produces and the
geometry/KML code consumes.

Every node is a frozen, hashable dataclass so a parsed procedure can be
compared, deduplicated, and cached. `to_dict`/`from_dict` (and the JSON
wrappers on `Procedure`) serialize any node generically from its dataclass
fields, tagged with its class name, which makes this module's JSON form the
golden-fixture format for tests.
"""

from __future__ import annotations

import dataclasses
import enum
import json
import typing
from enum import StrEnum


class Turn(StrEnum):
    LEFT = "L"
    RIGHT = "R"


class Compass8(StrEnum):
    N = "N"
    NE = "NE"
    E = "E"
    SE = "SE"
    S = "S"
    SW = "SW"
    W = "W"
    NW = "NW"


class NavaidType(StrEnum):
    VOR = "VOR"
    VORTAC = "VORTAC"
    VOR_DME = "VOR/DME"
    NDB = "NDB"
    NDB_DME = "NDB/DME"
    DME = "DME"


class AltitudeKind(StrEnum):
    """How a leg's altitude constrains the climb.

    ``TO`` is a climb-to altitude ("climb heading 090 to 7000") with no
    at/above/below qualifier; ``AT`` is a mandatory "at 7000" crossing.
    """

    AT_OR_ABOVE = "at_or_above"
    AT_OR_BELOW = "at_or_below"
    AT = "at"
    TO = "to"


@dataclasses.dataclass(frozen=True)
class NavaidRef:
    """A named navigation aid, e.g. ``TONOPAH (TPH) VORTAC``."""

    ident: str
    type: NavaidType | None = None
    name: str | None = None


@dataclasses.dataclass(frozen=True)
class FixRef:
    """A five-letter fix, intersection, or waypoint identifier."""

    ident: str


@dataclasses.dataclass(frozen=True)
class Altitude:
    """A leg ends at an altitude, e.g. "at or above 9300"."""

    feet: int
    kind: AltitudeKind
    phrase: str


@dataclasses.dataclass(frozen=True)
class EnrouteAltitude:
    """A leg ends at an en-route minimum rather than a figure, e.g. "at or
    above MEA/MCA for route of flight", or at a figure or a minimum, "at or
    above 4000 or MEA for route of flight".

    `names` are the minimums as printed, in order (``("MEA", "MCA")``);
    `feet` is the figure printed before them, if any; `phrase` is the exact
    words.
    """

    names: tuple[str, ...]
    kind: AltitudeKind
    phrase: str
    feet: int | None = None


@dataclasses.dataclass(frozen=True)
class AtFix:
    """A leg ends on reaching a fix or navaid."""

    target: NavaidRef | FixRef


@dataclasses.dataclass(frozen=True)
class Dme:
    """A leg ends at a DME distance from a navaid.

    `fix` is the fix the text names at that distance ("to CARRO INT/OLM
    19.43 DME"), which the drawing checks against the distance.
    """

    navaid: NavaidRef
    nm: float
    fix: FixRef | None = None


@dataclasses.dataclass(frozen=True)
class CrossRadial:
    """A leg ends on crossing a navaid's radial."""

    navaid: NavaidRef
    radial: int


@dataclasses.dataclass(frozen=True)
class AirwayIntercept:
    """A leg ends on reaching an airway: "heading 230° to intercept V-23/T-261".

    `airways` are the designators as printed, one for each airway of a joint
    one (``("V107", "V301")`` for "V107-301").
    """

    airways: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class AirwayMea:
    """A radial leg ends at the MEA of the airway running along the radial:
    "CIM VORTAC R-040 northeast bound to airway MEA"."""


Until = (
    Altitude | EnrouteAltitude | AtFix | Dme | CrossRadial | AirwayIntercept | AirwayMea
)


@dataclasses.dataclass(frozen=True)
class RadialSense:
    """The way along a navaid's radials a speed limit ends established on:
    one radial flown in a printed direction ("established on VXV R-336
    southeast bound"), or, with `radial` ``None``, any radial flown toward
    the navaid ("established direct RIW VOR")."""

    navaid: NavaidRef
    radial: int | None
    outbound: bool


@dataclasses.dataclass(frozen=True)
class SpeedRestriction:
    """A speed limit in effect until some point, e.g. "250K until 3000".

    `established` is the radial sense the limit ends on, when its end names
    one.
    """

    kias: int
    until_phrase: str
    established: RadialSense | None = None


@dataclasses.dataclass(frozen=True)
class ClimbHeading:
    """Climb on a magnetic heading."""

    heading: int
    until: Until | None = None
    speed: SpeedRestriction | None = None


@dataclasses.dataclass(frozen=True)
class RunwayHeading:
    """Climb on the departure runway's own heading ("climb runway heading to
    1400"), whatever its magnetic value."""

    until: Until | None = None
    speed: SpeedRestriction | None = None


@dataclasses.dataclass(frozen=True)
class StraightAhead:
    """Climb straight ahead to an altitude, naming no heading or route: "climb
    to 1200 before turning left", "climb straight ahead to 2300"."""

    until: Altitude
    speed: SpeedRestriction | None = None


@dataclasses.dataclass(frozen=True)
class HeadingSector:
    """Headings from `start` sweeping `clockwise` (or counterclockwise) to
    `end`, magnetic, as printed: "between 213° CCW to 353°"."""

    start: int
    end: int
    clockwise: bool


@dataclasses.dataclass(frozen=True)
class HeadingRange:
    """Climb on any heading within the sectors, e.g. "climb on a heading
    between 350° CW to 162° from DER" (more than one sector when joined by
    "or"). Nothing is flown after it but "before proceeding on course"."""

    sectors: tuple[HeadingSector, ...]
    until: Until | None = None
    speed: SpeedRestriction | None = None


@dataclasses.dataclass(frozen=True)
class MinimumClimb:
    """Climb at a minimum gradient on the headings the heading ranges before
    it leave out: "or min. climb of 415 ft per NM to 1600 for headings 101°
    through 314°" after "between 315° CW to 100°", or "... for all other
    courses". It names no route to draw.
    """

    ft_per_nm: int
    until: Altitude


@dataclasses.dataclass(frozen=True)
class Direct:
    """Proceed direct to a navaid or fix.

    `altitude` is one climbed to on the way, as for `Radial`: "climbing
    right turn to 7000 direct RAP VORTAC".
    """

    target: NavaidRef | FixRef
    speed: SpeedRestriction | None = None
    altitude: Altitude | None = None


@dataclasses.dataclass(frozen=True)
class Radial:
    """Fly a navaid's radial, inbound or outbound.

    `outbound` is ``None`` when the text prints neither; the drawing then
    takes it from where the leg ends or the way the aircraft turns onto the
    radial, or refuses the leg. `altitude` is the altitude climbed to on the
    way to a fix or DME distance that ends the leg: "to 3000 via FSM R-064 to
    FSM VORTAC". `intercept` marks a radial joined on no printed heading
    ("climbing left turn to intercept PUB R-274"), rather than one the
    aircraft is already on. `airways` are those printed as running along
    the radial: "PXR R-260 (V16)". `bearing` marks a track printed as a
    magnetic bearing or course from or to the navaid ("054° bearing from
    ADK NDB", "on 162° course to HLE NDB"): `radial` is its bearing from
    the navaid all the same.
    """

    navaid: NavaidRef
    radial: int
    outbound: bool | None
    until: Until | None = None
    speed: SpeedRestriction | None = None
    altitude: Altitude | None = None
    intercept: bool = False
    airways: tuple[str, ...] = ()
    bearing: bool = False


@dataclasses.dataclass(frozen=True)
class HeadingAndRadial:
    """Fly a heading until intercepting a navaid's radial.

    `altitude`, `airways` and `bearing` are as for `Radial`: "to 6000 via
    heading 310° and ENI R-073 to ENI VORTAC", "heading 147° and on 162°
    course to HLE NDB".
    """

    heading: int
    navaid: NavaidRef
    radial: int
    outbound: bool | None
    until: Until | None = None
    speed: SpeedRestriction | None = None
    altitude: Altitude | None = None
    airways: tuple[str, ...] = ()
    bearing: bool = False


@dataclasses.dataclass(frozen=True)
class ClimbingTurn:
    """Climb in a turn before flying the next leg.

    `then` is ``None`` for a turn whose route is the shared tail's first leg
    ("Rwy 20, climbing left turn, thence... ...direct ALS VORTAC"); such a
    turn is a runway group's last leg.
    """

    direction: Turn | None
    then: Direct | HeadingAndRadial | Radial | ClimbHeading | HeadingRange | None


@dataclasses.dataclass(frozen=True)
class HoldSpec:
    """A holding pattern's shape: entry side, turn direction, inbound course."""

    direction_from_fix: Compass8 | None
    turns: Turn
    inbound_course: int


@dataclasses.dataclass(frozen=True)
class ClimbInHold:
    """Climb in a holding pattern at a fix. `speed` limits the hold alone
    ("Do not exceed 175 KIAS when climb-in-hold")."""

    fix: NavaidRef | FixRef
    hold: HoldSpec | None
    until: Until | None = None
    speed: SpeedRestriction | None = None


@dataclasses.dataclass(frozen=True)
class ProceedOnCourse:
    """Continue on course, e.g. "climb heading 090 to 7000 before turning left".

    `turn_restriction` is the direction of that eventual turn, deferred
    until the preceding leg's altitude or fix is reached; `None` if the
    procedure names no such turn. `toward` holds the compass directions
    printed for the course ("before proceeding north or northeast").
    """

    turn_restriction: Turn | None = None
    toward: tuple[Compass8, ...] = ()


@dataclasses.dataclass(frozen=True)
class CrossAt:
    """Cross the fix the route has just reached at an altitude, e.g. "Cross
    LIN VOR/DME at or above 5000"."""

    fix: NavaidRef | FixRef
    altitude: Altitude | EnrouteAltitude


@dataclasses.dataclass(frozen=True)
class AirwayLeg:
    """Fly an airway from the fix the route has reached, in a direction of
    flight, to a fix on it: "westbound on V326 to GINNA"."""

    airways: tuple[str, ...]
    bound: Compass8
    until: AtFix


@dataclasses.dataclass(frozen=True)
class AirwayAlternatives:
    """Fly whichever of the airway legs is assigned, each from the fix the
    route has reached: "westbound on V326 to GINNA or eastbound on V186 to
    DARTS". Nothing is flown after it."""

    legs: tuple[AirwayLeg, ...]


@dataclasses.dataclass(frozen=True)
class Thence:
    """A no-op leg marking a transition to the shared tail."""


@dataclasses.dataclass(frozen=True)
class GraphicDeparture:
    """Fly a charted (graphic) departure procedure instead, e.g. "use LUNDI
    DEPARTURE". Charted DPs are not drawn by this layer.

    `name` is the DP as printed before the word DEPARTURE, e.g. ``ELIM (RNAV)``.
    """

    name: str


BranchLeg = (
    ClimbHeading
    | RunwayHeading
    | StraightAhead
    | HeadingRange
    | MinimumClimb
    | Direct
    | Radial
    | HeadingAndRadial
    | ClimbingTurn
    | ClimbInHold
    | ProceedOnCourse
    | CrossAt
    | AirwayLeg
    | AirwayAlternatives
    | Thence
    | GraphicDeparture
)
"""Every leg but a `SectorBranch`."""


@dataclasses.dataclass(frozen=True)
class SectorBranch:
    """Branch at the fix the route has just reached by the course departing
    it: aircraft departing `fix` within `sectors` climb on course, and all
    others fly `others`. "Aircraft departing MZB VORTAC R-180 CW R-360 climb
    on course. All others climb in MZB VORTAC holding pattern ...".

    `radials` marks sectors printed as the navaid's radials ("R-180 CW
    R-360") rather than as headings ("heading 230° CW 150°"). `turn` is a
    turn printed onto the course ("climbing left turn on course"). It ends
    the route: nothing is flown after it but `others`, which branch no
    further.
    """

    fix: NavaidRef | FixRef
    sectors: tuple[HeadingSector, ...]
    radials: bool
    others: tuple[BranchLeg, ...]
    turn: Turn | None = None


Leg = BranchLeg | SectorBranch


HELIPAD = "HELIPAD"
SEA_LANE_SUFFIX = "W"


def is_helipad(departure: str) -> bool:
    """Whether a runway group's departure point is a helipad, named as printed
    ("HELIPAD H1", "EAST HELIPAD"), rather than a runway ("15") or a sea lane
    by NASR's id for it ("14W")."""
    return HELIPAD in departure.split()


def helipad_designator(departure: str) -> str | None:
    """The designator a helipad is printed with ("HELIPAD H1" → "H1"), or
    None for one printed by name alone ("EAST HELIPAD")."""
    word, _, designator = departure.partition(" ")
    return designator if word == HELIPAD else None


@dataclasses.dataclass(frozen=True)
class RunwayGroup:
    """The legs flown from one or more runways sharing the same departure.

    A group may depart from a sea lane or a helipad instead (`is_helipad`)."""

    runways: tuple[str, ...]
    legs: tuple[Leg, ...]

    @property
    def graphic(self) -> bool:
        """Whether these runways fly a charted DP rather than text legs."""
        return any(isinstance(leg, GraphicDeparture) for leg in self.legs)

    @property
    def climb_gradient_only(self) -> bool:
        """Whether these legs are only a minimum climb on the headings a
        heading range leaves out, which names no route to draw."""
        return bool(self.legs) and all(
            isinstance(leg, MinimumClimb) for leg in self.legs
        )


@dataclasses.dataclass(frozen=True)
class VcoaGroup:
    """A visual climb over airport: climb over the airport, a fix or a navaid,
    then proceed.

    An empty ``runways`` means every runway. ``bound`` is the direction to
    cross in ("cross … southeast bound at or above 8200"), if the text gives one.
    ``speed`` is a limit the VCOA section's next sentence puts on the visual
    climb ("Do not exceed 180 KIAS until reaching 1800 MSL.").
    """

    runways: tuple[str, ...]
    cross: NavaidRef | FixRef | None
    at_or_above: int
    then: tuple[Leg, ...]
    bound: Compass8 | None = None
    speed: SpeedRestriction | None = None


class AdvisoryKind(StrEnum):
    """The closed list of sentences that say when, or for which aircraft, a
    departure may be flown, or what to heed while flying it, without changing
    any route."""

    NA_AT_NIGHT = "na_at_night"
    NA_WHEN_RESTRICTED_AREA_ACTIVE = "na_when_restricted_area_active"
    VCOA_NA_AT_NIGHT = "vcoa_na_at_night"
    NA_FOR_TACAN_ONLY = "na_for_tacan_only"
    RADAR_REQUIRED = "radar_required"
    NOTIFY_ATC = "notify_atc"
    UNCONTROLLED_AIRSPACE = "uncontrolled_airspace"
    VCOA_REMAIN_WITHIN = "vcoa_remain_within"


@dataclasses.dataclass(frozen=True)
class Advisory:
    """A sentence of the closed list `AdvisoryKind` names, e.g. "Rwy 5,
    departure NA at night." or "Procedure NA for TACAN-only equipped
    aircraft.", which changes nothing drawn.

    `runways` are those of the runway header it is written under; empty for
    one on a line of its own or in the shared tail, which concerns every
    departure. `text` is the sentence as printed.
    """

    kind: AdvisoryKind
    runways: tuple[str, ...]
    text: str


@dataclasses.dataclass(frozen=True)
class Procedure:
    """A complete textual obstacle departure procedure for one airport.

    `advisories` are the sentences read that change no route, in text order,
    the DEPARTURE PROCEDURE section's before the VCOA section's.
    """

    airport: str
    amendment: str | None
    runway_groups: tuple[RunwayGroup, ...]
    shared_tail: tuple[Leg, ...] | None
    vcoa: tuple[VcoaGroup, ...]
    advisories: tuple[Advisory, ...] = ()

    @property
    def graphic_only(self) -> bool:
        """Whether every runway flies a charted DP (or is NA), leaving no text
        procedure to draw."""
        return (
            not self.vcoa
            and self.shared_tail is None
            and any(group.graphic for group in self.runway_groups)
            and all(group.graphic or not group.legs for group in self.runway_groups)
        )

    def to_json(self, *, indent: int = 2) -> str:
        """Serialize to JSON with sorted keys, for stable golden-fixture diffs."""
        return json.dumps(to_dict(self), indent=indent, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> Procedure:
        """Parse a `Procedure` from JSON produced by `to_json`."""
        return from_dict(json.loads(text))


def to_dict(node) -> dict:
    """Serialize any node to a plain dict tagged with its class name."""
    return {
        "node": type(node).__name__,
        **{
            field.name: _serialize(getattr(node, field.name))
            for field in dataclasses.fields(node)
        },
    }


def _serialize(value):
    """Recursively serialize one field value for `to_dict`."""
    if value is None:
        return None
    if dataclasses.is_dataclass(value):
        return to_dict(value)
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, tuple):
        return [_serialize(item) for item in value]
    return value


def from_dict(data: dict):
    """Reconstruct a node from a dict produced by `to_dict`.

    A field missing from `data` takes its default, so JSON written before a
    defaulted field was added still loads. Raises `ValueError` if
    `data["node"]` names no known node class.
    """
    cls = _NODE_CLASSES.get(data.get("node"))
    if cls is None:
        raise ValueError(f"unknown node type: {data.get('node')!r}")
    hints = typing.get_type_hints(cls)
    kwargs = {
        field.name: _deserialize(data[field.name], hints[field.name])
        for field in dataclasses.fields(cls)
        if field.name in data
    }
    return cls(**kwargs)


def _deserialize(value, hint):
    """Recursively restore one field value for `from_dict`, using `hint` only
    to tell an enum's member string apart from a plain string."""
    if value is None:
        return None
    if isinstance(value, dict) and "node" in value:
        return from_dict(value)
    if isinstance(value, list):
        return tuple(_deserialize(item, None) for item in value)
    if isinstance(value, str):
        enum_type = _enum_type(hint)
        if enum_type is not None:
            return enum_type(value)
    return value


def _enum_type(hint) -> type[enum.Enum] | None:
    """The `Enum` subtype named by `hint`, unwrapping an `X | None` union."""
    if isinstance(hint, type) and issubclass(hint, enum.Enum):
        return hint
    return next(
        (
            arg
            for arg in typing.get_args(hint)
            if isinstance(arg, type) and issubclass(arg, enum.Enum)
        ),
        None,
    )


_NODE_CLASSES: dict[str, type] = {
    obj.__name__: obj
    for obj in globals().values()
    if isinstance(obj, type) and dataclasses.is_dataclass(obj)
}
