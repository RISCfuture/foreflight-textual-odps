"""What the resolver hands to geometry: a procedure with every reference bound.

Geometry never touches NASR records or the raw AST; it consumes these
already-resolved positions, elevations and declinations.
"""

from __future__ import annotations

import dataclasses

from .geo import LatLon
from .minimums import ClimbGradient
from .procedure import HoldSpec, Procedure

RADIAL_ALONG_AIRWAY_DEG = 2.0
"""How near an airway's course from a navaid a radial of it runs along it."""


@dataclasses.dataclass(frozen=True)
class RunwayStart:
    """The departure end of one runway or sea lane, as used by every
    construction, or the center of a helipad, which has no `course_true`."""

    runway: str
    der: LatLon
    der_elevation_ft: float
    course_true: float | None
    min_climb: ClimbGradient | None


@dataclasses.dataclass(frozen=True)
class ResolvedPoint:
    """A navaid or fix with the declination used to convert its courses."""

    ident: str
    position: LatLon
    declination_east: float


@dataclasses.dataclass(frozen=True)
class AirwayFix:
    """A point of an airway, with the MEAs of the segment on to the next
    point of its run (`mea_ft`) and back from it (`mea_back_ft`)."""

    ident: str
    position: LatLon
    mea_ft: int | None
    mea_back_ft: int | None


@dataclasses.dataclass(frozen=True)
class ResolvedAirway:
    """An airway near the airport, as the runs of points it is flown along
    unbroken: it breaks wherever NASR publishes a gap in it or cannot place
    one of its points."""

    ident: str
    runs: tuple[tuple[AirwayFix, ...], ...]


@dataclasses.dataclass(frozen=True)
class ResolvedProcedure:
    procedure: Procedure
    airport_lid: str
    airport_name: str
    airport_position: LatLon
    airport_elevation_ft: float
    airport_variation_east: float
    runways: dict[str, RunwayStart]
    points: dict[str, ResolvedPoint]
    published_holds: dict[str, HoldSpec]
    airways: dict[str, ResolvedAirway] = dataclasses.field(default_factory=dict)
