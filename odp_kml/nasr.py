"""NASR CSV loaders: airports, runways, navaids, fixes, holding patterns, and
airways.

A later stage resolves parsed procedure text ("direct TONOPAH (TPH)
VORTAC", "Rwy 15") against the records loaded here, so every blank NASR
field becomes ``None`` rather than a false zero.
"""

from __future__ import annotations

import csv
import dataclasses
import io
import re
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

from .download import download
from .geo import LatLon

if TYPE_CHECKING:
    from .cycle import Cycle

NASR_ZIP_URL = "https://nfdc.faa.gov/webContent/28DaySub/extra/{tag}_{group}_CSV.zip"

# Airports, seaplane bases and heliports: the sites with textual ODPs.
_DEPARTURE_SITE_TYPES = frozenset({"A", "C", "H"})
_OPERATIONAL_STATUS = "O"
_HELIPAD_PREFIX = "H"


@dataclasses.dataclass(frozen=True)
class RunwayEnd:
    id: str
    position: LatLon | None
    elevation_ft: float | None
    true_alignment: int | None
    displaced_threshold: LatLon | None
    tora_ft: int | None


@dataclasses.dataclass(frozen=True)
class Runway:
    id: str
    length_ft: int | None
    ends: tuple[RunwayEnd, RunwayEnd]


@dataclasses.dataclass(frozen=True)
class Airport:
    lid: str
    icao: str | None
    name: str
    city: str
    state: str
    position: LatLon
    elevation_ft: float
    mag_var_east: float | None
    runways: tuple[Runway, ...]
    helipads: tuple[RunwayEnd, ...] = ()

    def helipad(self, pad_id: str) -> RunwayEnd | None:
        """The helipad NASR designates ``pad_id`` (e.g. "H1"), or None if absent."""
        return next((pad for pad in self.helipads if pad.id == pad_id.upper()), None)

    def runway_end(self, end_id: str) -> RunwayEnd | None:
        """The runway end named ``end_id`` (e.g. "15" or "4"), or None if absent."""
        target = canonical_runway_id(end_id)
        for runway in self.runways:
            for end in runway.ends:
                if canonical_runway_id(end.id) == target:
                    return end
        return None

    def reciprocal_end(self, end_id: str) -> RunwayEnd | None:
        """The other end of the runway that ``end_id`` belongs to."""
        target = canonical_runway_id(end_id)
        for runway in self.runways:
            ids = [canonical_runway_id(end.id) for end in runway.ends]
            if target in ids:
                return runway.ends[1 - ids.index(target)]
        return None

    def runway_containing(self, end_id: str) -> Runway | None:
        """The `Runway` that has an end named ``end_id`` (e.g. "15" or "4"),
        or None if absent."""
        target = canonical_runway_id(end_id)
        for runway in self.runways:
            if target in (canonical_runway_id(end.id) for end in runway.ends):
                return runway
        return None


@dataclasses.dataclass(frozen=True)
class Navaid:
    ident: str
    type: str
    name: str
    position: LatLon
    elevation_ft: float | None
    mag_var_east: float | None


@dataclasses.dataclass(frozen=True)
class Fix:
    ident: str
    state: str
    position: LatLon


@dataclasses.dataclass(frozen=True)
class Hold:
    name: str
    fix_ident: str
    navaid_ident: str | None
    inbound_course: int
    turn: str
    leg_length_nm: float | None
    direction: str | None


@dataclasses.dataclass(frozen=True)
class AirwayPoint:
    """One point of an airway and the segment from it to the next point.

    `position` is ``None`` when no single NASR navaid or fix of the point's
    identifier, kind and state places it. `mea_ft` is the minimum en-route
    altitude flying on to the next point, `mea_back_ft` flying from the next
    point back to this one; `gap` marks no airway between the two. The last
    point has no segment: no MEAs, and `gap` set.
    """

    ident: str
    position: LatLon | None
    mea_ft: int | None
    mea_back_ft: int | None
    gap: bool


@dataclasses.dataclass(frozen=True)
class Airway:
    """An airway's points in published order, e.g. V23 in the contiguous US
    (`location` ``C``), Alaska (``A``) or Hawaii (``H``)."""

    id: str
    location: str
    points: tuple[AirwayPoint, ...]


@dataclasses.dataclass(frozen=True)
class NasrData:
    airports: dict[str, Airport]
    navaids: dict[str, tuple[Navaid, ...]]
    fixes: dict[str, tuple[Fix, ...]]
    holds: dict[str, tuple[Hold, ...]]
    airways: dict[str, tuple[Airway, ...]] = dataclasses.field(default_factory=dict)


GROUPS = ("APT", "NAV", "FIX", "HPF", "AWY")


def group_url(cycle: Cycle, group: str) -> str:
    """The FAA NASR subject zip URL for ``group`` (one of `GROUPS`) in ``cycle``."""
    return NASR_ZIP_URL.format(tag=cycle.nasr_tag, group=group)


def fetch(cycle: Cycle, cache_dir: Path) -> NasrData:
    """Download the NASR subject zips for ``cycle`` and load them."""
    zips = {group: download(group_url(cycle, group), cache_dir) for group in GROUPS}
    return load(zips["APT"], zips["NAV"], zips["FIX"], zips["HPF"], zips["AWY"])


def load(
    apt_zip: Path,
    nav_zip: Path,
    fix_zip: Path,
    hpf_zip: Path,
    awy_zip: Path,
) -> NasrData:
    """Parse the NASR subject zips into a NasrData snapshot."""
    nav_rows = _read_csv(nav_zip, "NAV_BASE.csv")
    fixes = _load_fixes(fix_zip)
    return NasrData(
        airports=_load_airports(apt_zip),
        navaids=_load_navaids(nav_rows),
        fixes=fixes,
        holds=_load_holds(hpf_zip),
        airways=_load_airways(awy_zip, nav_rows, fixes),
    )


# --- Field parsing --------------------------------------------------------
#
# NASR renders every unpublished value as an empty string, never a zero, so
# each parser below preserves that distinction as None.


def _blank(raw: str) -> bool:
    return not raw.strip()


def parse_optional_float(raw: str) -> float | None:
    """``raw`` as a float, or None if blank."""
    return None if _blank(raw) else float(raw)


def parse_optional_int(raw: str) -> int | None:
    """``raw`` as an int, or None if blank."""
    return None if _blank(raw) else int(float(raw))


def parse_optional_latlon(lat_raw: str, lon_raw: str) -> LatLon | None:
    """A LatLon from decimal-degree fields, or None if either is blank."""
    if _blank(lat_raw) or _blank(lon_raw):
        return None
    return LatLon(lat=float(lat_raw), lon=float(lon_raw))


def parse_mag_var(raw: str, hemisphere: str) -> float | None:
    """Signed magnetic variation in degrees, east positive; blank -> None."""
    magnitude = parse_optional_float(raw)
    if magnitude is None:
        return None
    return magnitude if hemisphere.strip().upper() == "E" else -magnitude


_RUNWAY_ID = re.compile(r"(\d{1,2})([A-Za-z]?)")


def canonical_runway_id(text: str) -> str:
    """A runway or runway-end id in NASR's zero-padded, uppercase form.

    Procedure text and NASR disagree on runway-end spelling ("Rwy 4" vs.
    NASR's "04"), so lookups canonicalize both sides through this: the
    numeric part is zero-padded to two digits and any side suffix is
    uppercased ("4" -> "04", "4l" -> "04L"). An id with no leading number
    (e.g. the helipad id "H1") passes through unchanged but uppercased.
    """
    match = _RUNWAY_ID.fullmatch(text.strip())
    if match is None:
        return text.strip().upper()
    number, suffix = match.groups()
    return f"{int(number):02d}{suffix.upper()}"


# --- CSV access ------------------------------------------------------------


def _read_csv(zip_path: Path, member: str) -> list[dict[str, str]]:
    """Rows of a CSV member inside a NASR zip, as string dicts."""
    with zipfile.ZipFile(zip_path) as zf, zf.open(member) as raw:
        return list(csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig")))


def _group_by_ids(
    rows: list[dict[str, str]], id_fields: tuple[str, ...]
) -> dict[tuple[str, ...], list[dict[str, str]]]:
    """Rows grouped by the tuple of their values at id_fields."""
    groups: dict[tuple[str, ...], list[dict[str, str]]] = {}
    for row in rows:
        key = tuple(row[field] for field in id_fields)
        groups.setdefault(key, []).append(row)
    return groups


# --- Airports, runways, and runway ends ------------------------------------


def _load_airports(apt_zip: Path) -> dict[str, Airport]:
    base_rows = _read_csv(apt_zip, "APT_BASE.csv")
    runways_by_airport = _group_by_ids(_read_csv(apt_zip, "APT_RWY.csv"), ("ARPT_ID",))
    ends_by_runway = _group_by_ids(
        _read_csv(apt_zip, "APT_RWY_END.csv"), ("ARPT_ID", "RWY_ID")
    )

    airports = {}
    for row in base_rows:
        if not _is_operational_departure_site(row):
            continue
        lid = row["ARPT_ID"]
        records = [
            (runway_row, ends_by_runway.get((lid, runway_row["RWY_ID"]), []))
            for runway_row in runways_by_airport.get((lid,), [])
        ]
        runways = tuple(
            runway
            for runway in (_load_runway(*record) for record in records)
            if runway is not None
        )
        helipads = tuple(
            _load_runway_end(end_rows[0])
            for runway_row, end_rows in records
            if _is_helipad(runway_row, end_rows)
        )
        airports[lid] = _load_airport(row, runways, helipads)
    return airports


def _is_operational_departure_site(row: dict[str, str]) -> bool:
    return (
        row["SITE_TYPE_CODE"] in _DEPARTURE_SITE_TYPES
        and row["ARPT_STATUS"] == _OPERATIONAL_STATUS
    )


def _is_helipad(runway_row: dict[str, str], end_rows: list[dict[str, str]]) -> bool:
    """Whether the APT_RWY record is a helipad: one end, named as the record
    is ("H1")."""
    pad_id = runway_row["RWY_ID"]
    return (
        pad_id.startswith(_HELIPAD_PREFIX)
        and len(end_rows) == 1
        and end_rows[0]["RWY_END_ID"] == pad_id
    )


def _load_airport(
    row: dict[str, str],
    runways: tuple[Runway, ...],
    helipads: tuple[RunwayEnd, ...],
) -> Airport:
    return Airport(
        lid=row["ARPT_ID"],
        icao=row["ICAO_ID"] or None,
        name=row["ARPT_NAME"],
        city=row["CITY"],
        state=row["STATE_CODE"],
        position=LatLon(lat=float(row["LAT_DECIMAL"]), lon=float(row["LONG_DECIMAL"])),
        elevation_ft=float(row["ELEV"]),
        mag_var_east=parse_mag_var(row["MAG_VARN"], row["MAG_HEMIS"]),
        runways=runways,
        helipads=helipads,
    )


def _load_runway(
    runway_row: dict[str, str], end_rows: list[dict[str, str]]
) -> Runway | None:
    """A Runway from its two ends, or None for a pseudo-runway (e.g. a helipad
    listed in APT_RWY.csv) that lacks a second end in APT_RWY_END.csv. A sea
    lane is a runway whose ids end in ``W`` ("14W/32W")."""
    end_ids = runway_row["RWY_ID"].split("/")
    if len(end_rows) != 2 or {r["RWY_END_ID"] for r in end_rows} != set(end_ids):
        return None
    ordered = sorted(end_rows, key=lambda r: end_ids.index(r["RWY_END_ID"]))
    return Runway(
        id=runway_row["RWY_ID"],
        length_ft=parse_optional_int(runway_row["RWY_LEN"]),
        ends=(_load_runway_end(ordered[0]), _load_runway_end(ordered[1])),
    )


def _load_runway_end(row: dict[str, str]) -> RunwayEnd:
    return RunwayEnd(
        id=row["RWY_END_ID"],
        position=parse_optional_latlon(row["LAT_DECIMAL"], row["LONG_DECIMAL"]),
        elevation_ft=parse_optional_float(row["RWY_END_ELEV"]),
        true_alignment=parse_optional_int(row["TRUE_ALIGNMENT"]),
        displaced_threshold=parse_optional_latlon(
            row["LAT_DISPLACED_THR_DECIMAL"], row["LONG_DISPLACED_THR_DECIMAL"]
        ),
        tora_ft=parse_optional_int(row["TKOF_RUN_AVBL"]),
    )


# --- Navaids, fixes, and holds ----------------------------------------------


def _load_navaids(nav_rows: list[dict[str, str]]) -> dict[str, tuple[Navaid, ...]]:
    navaids: dict[str, list[Navaid]] = {}
    for row in nav_rows:
        navaid = Navaid(
            ident=row["NAV_ID"],
            type=row["NAV_TYPE"],
            name=row["NAME"],
            position=LatLon(
                lat=float(row["LAT_DECIMAL"]), lon=float(row["LONG_DECIMAL"])
            ),
            elevation_ft=parse_optional_float(row["ELEV"]),
            mag_var_east=parse_mag_var(row["MAG_VARN"], row["MAG_VARN_HEMIS"]),
        )
        navaids.setdefault(navaid.ident, []).append(navaid)
    return {ident: tuple(group) for ident, group in navaids.items()}


def _load_fixes(fix_zip: Path) -> dict[str, tuple[Fix, ...]]:
    fixes: dict[str, list[Fix]] = {}
    for row in _read_csv(fix_zip, "FIX_BASE.csv"):
        ident = row["FIX_ID"].strip()
        fix = Fix(
            ident=ident,
            state=row["STATE_CODE"],
            position=LatLon(
                lat=float(row["LAT_DECIMAL"]), lon=float(row["LONG_DECIMAL"])
            ),
        )
        fixes.setdefault(ident, []).append(fix)
    return {ident: tuple(group) for ident, group in fixes.items()}


def _load_holds(hpf_zip: Path) -> dict[str, tuple[Hold, ...]]:
    holds: dict[str, list[Hold]] = {}
    for row in _read_csv(hpf_zip, "HPF_BASE.csv"):
        loaded = _load_hold(row)
        if loaded is None:
            continue
        hold, key = loaded
        holds.setdefault(key, []).append(hold)
    return {ident: tuple(group) for ident, group in holds.items()}


def _load_hold(row: dict[str, str]) -> tuple[Hold, str] | None:
    """A Hold and the identifier it is filed under, or None if the row names
    neither a fix nor a navaid to key it by.

    A hold at a named fix (e.g. "TOBEY INT") is keyed by that fix; a hold
    flown directly at a navaid, with no separate fix, falls back to the
    navaid's identifier for both the key and ``fix_ident``.
    """
    fix_id = row["FIX_ID"].strip()
    navaid_id = row["NAV_ID"].strip() or None
    key = fix_id or navaid_id
    if key is None:
        return None
    hold = Hold(
        name=row["HP_NAME"],
        fix_ident=key,
        navaid_ident=navaid_id,
        inbound_course=int(row["COURSE_INBOUND_DEG"]),
        turn=row["TURN_DIRECTION"],
        leg_length_nm=parse_optional_float(row["LEG_LENGTH_DIST"]),
        direction=row["HOLD_DIRECTION"].strip() or None,
    )
    return hold, key


# --- Airways -----------------------------------------------------------------

_FIX_POINT_TYPES = frozenset({"RP", "WP", "CN"})
_BOUND = re.compile(r"(N|NE|E|SE|S|SW|W|NW) BND")
_COMPASS_POINTS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def _load_airways(
    awy_zip: Path, nav_rows: list[dict[str, str]], fixes: dict[str, tuple[Fix, ...]]
) -> dict[str, tuple[Airway, ...]]:
    """Every airway in AWY_SEG_ALT.csv, keyed by its designator ("V23"), one
    `Airway` for each location it is published in."""
    places = _AirwayPlaces(nav_rows, fixes)
    segments = _group_by_ids(
        _read_csv(awy_zip, "AWY_SEG_ALT.csv"), ("AWY_ID", "AWY_LOCATION")
    )
    airways: dict[str, list[Airway]] = {}
    for (ident, location), rows in segments.items():
        ordered = sorted(rows, key=lambda row: int(row["POINT_SEQ"]))
        points = tuple(_airway_point(row, places) for row in ordered)
        airways.setdefault(ident, []).append(Airway(ident, location, points))
    return {ident: tuple(group) for ident, group in airways.items()}


class _AirwayPlaces:
    """Positions of airway points: the one navaid of the point's identifier,
    type and state, or the one fix of its identifier and state."""

    def __init__(
        self, nav_rows: list[dict[str, str]], fixes: dict[str, tuple[Fix, ...]]
    ) -> None:
        self._navaids: dict[tuple[str, str, str], list[LatLon]] = {}
        for row in nav_rows:
            key = (row["NAV_ID"], row["NAV_TYPE"], row["STATE_CODE"])
            position = LatLon(float(row["LAT_DECIMAL"]), float(row["LONG_DECIMAL"]))
            self._navaids.setdefault(key, []).append(position)
        self._fixes = fixes

    def position(self, ident: str, kind: str, state: str) -> LatLon | None:
        if kind in _FIX_POINT_TYPES:
            matches = [
                fix.position for fix in self._fixes.get(ident, ()) if fix.state == state
            ]
        else:
            matches = self._navaids.get((ident, kind, state), [])
        return matches[0] if len(matches) == 1 else None


def _airway_point(row: dict[str, str], places: _AirwayPlaces) -> AirwayPoint:
    ident = row["FROM_POINT"].strip()
    position = places.position(ident, row["FROM_PT_TYPE"].strip(), row["STATE_CODE"])
    last = not row["TO_POINT"].strip()
    gap = last or row["AWY_SEG_GAP_FLAG"] == "Y"
    mea_ft, mea_back_ft = (None, None) if gap else _segment_meas(row)
    return AirwayPoint(ident, position, mea_ft, mea_back_ft, gap)


def _segment_meas(row: dict[str, str]) -> tuple[int | None, int | None]:
    """The segment's MEA flying on to the next point and flying back.

    An MEA printed with no direction holds both ways; one printed for a
    direction of flight ("NW BND") holds the way along the segment's course
    within 90° of that direction. A direction square to the course, or
    unreadable, gives neither way an MEA.
    """
    mea = parse_optional_int(row["MIN_ENROUTE_ALT"])
    bound = row["MIN_ENROUTE_ALT_DIR"].strip()
    if not bound:
        return mea, mea
    opposite = parse_optional_int(row["MIN_ENROUTE_ALT_OPPOSITE"])
    course = parse_optional_float(row["MAG_COURSE"])
    ahead = _bound_ahead(bound, course)
    if ahead is None:
        return None, None
    return (mea, opposite) if ahead else (opposite, mea)


def _bound_ahead(bound: str, course: float | None) -> bool | None:
    """Whether a direction of flight ("NW BND") lies along `course` rather
    than against it, or ``None`` when it lies square to it or is unreadable."""
    match = _BOUND.fullmatch(bound)
    if match is None or course is None:
        return None
    off = abs((_COMPASS_POINTS.index(match[1]) * 45 - course + 180) % 360 - 180)
    if off == 90:
        return None
    return off < 90
