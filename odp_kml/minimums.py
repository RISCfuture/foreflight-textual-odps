"""Published minimum climb gradients from TAKEOFF MINIMUMS text, and the
speed limits it sets.

The section is advisory for gradients only, so unlike the procedure grammar
this extractor skips what it does not recognize. The pipeline reads a speed
limit here only when it ends on the radial a route's first leg flies; any
other withholds every route it may bind.
"""

from __future__ import annotations

import dataclasses
import re

from .procedure import HELIPAD, SEA_LANE_SUFFIX

# Where each runway's, sea lane's or helipad's entry begins: "Rwys 4, 35,",
# "Sea Lane 14,", "Helipads C, G,".
_ENTRY_START = r"\b(?:Rwys? ?\d|Sea Lanes? \d|Helipads? [A-Z])"
_TAKEOFF_MINIMUMS_ENTRY = re.compile(
    r"\b(?:Rwys? ?(?P<runways>\d{1,2}[LRC]?(?:/[LRC])?"
    r"(?:\s*,\s*\d{1,2}[LRC]?(?:/[LRC])?)*)"
    r"|Sea Lanes? (?P<lanes>\d{1,2}(?:\s*,\s*\d{1,2})*)"
    r"|Helipads? (?P<helipads>[A-Z][A-Z0-9]*(?:, [A-Z][A-Z0-9]*)*))"
    rf"\s*,(?P<body>.*?)(?={_ENTRY_START}|$)",
    re.MULTILINE,
)
# A published climb gradient: "min. climb of 320 ft per NM to 9100", "min.
# climb gradient 300 ft/NM", "min climb rate of 285 ftper NM until passing
# 3000".
_MIN_CLIMB = re.compile(
    r"\bmin(?:\.|imum)? climb (?:gradient (?:of )?|rate of |of )(\d+) ?ft ?(?:per |/)NM"
    r"(?: (?:to|until passing) (\d+)\b)?"
)
# Where an entry's alternative minimums part: "300-1 or std with ...",
# "... to 1700; or, 1300-2½ for climb in visual conditions".
_ALTERNATIVE = re.compile(r"[,;]? \bor\b,? ")
_STANDARD = re.compile(r"\s*(?:Cat [A-D][A-D/, ]* )?std\b", re.IGNORECASE)
_RUNWAY_ID = re.compile(r"(\d{1,2})([LRC]?)((?:/[LRC])*)")
_SPEED = re.compile(r"\b\d{2,3} ?(?:K|KIAS|KTS?|knots)\b", re.IGNORECASE)
_VISUAL_CLIMB_MINIMUM = re.compile(
    r"\bfor (?:climb in visual conditions|VCOA)\b", re.IGNORECASE
)


@dataclasses.dataclass(frozen=True)
class ClimbGradient:
    """A published minimum climb gradient and the altitude it holds to
    ("... 490 ft per NM to 6300"), ``None`` when printed without one."""

    ft_per_nm: float
    to_ft: int | None = None


def parse_takeoff_minimums(text: str) -> dict[str, ClimbGradient]:
    """Each runway's published minimum climb gradient, e.g. ``{"15":
    ClimbGradient(320.0, 9100)}``; runways without one are skipped. Sea lanes
    and helipads go by the names the procedure grammar gives them (``14W``,
    ``HELIPAD H1``)."""
    return {
        runway: climb
        for entry in _TAKEOFF_MINIMUMS_ENTRY.finditer(text)
        if (climb := _route_gradient(entry["body"]))
        for runway in _entry_ids(entry)
    }


def _route_gradient(body: str) -> ClimbGradient | None:
    """The least gradient an aircraft flying the route may climb at under
    `body`'s minimums: the lowest one standard minimums require ("300-1 or std
    with a min. climb of 352 ft per NM", "Cat A/B std with … , Cat C/D std
    with …"), else, when no standard minimum is given, the lowest one a
    ceiling and visibility require ("1500-3 with a min. climb of 300 ft/NM to
    4000 or 2500-3 for VCOA"). ``None`` when standard minimums need none, or
    when only a visual climb sets one."""
    standard: list[ClimbGradient | None] = []
    other: list[ClimbGradient] = []
    for alternative in _ALTERNATIVE.split(body):
        if _VISUAL_CLIMB_MINIMUM.search(alternative):
            continue
        gradients = [_gradient(climb) for climb in _MIN_CLIMB.finditer(alternative)]
        if _STANDARD.match(alternative):
            standard.extend(gradients or [None])
        else:
            other.extend(gradients)
    if None in standard:
        return None
    return min(standard or other, key=lambda climb: climb.ft_per_nm, default=None)


def _gradient(climb: re.Match[str]) -> ClimbGradient:
    return ClimbGradient(float(climb[1]), int(climb[2]) if climb[2] else None)


def speed_limits_for(text: str, runways: tuple[str, ...]) -> list[str]:
    """Every line of `text` setting a speed limit that may bind `runways`
    ("Rwy 10, ... do not exceed 210 KIAS until intercepting the ENI R-073").
    A line naming no runway may bind any, and every line may bind a route
    for all runways (empty `runways`)."""
    return [
        line
        for line in text.splitlines()
        if _SPEED.search(line) and _may_bind(_named_runways(line), runways)
    ]


def visual_climb_runways(text: str) -> tuple[str, ...]:
    """The runways `text` gives a visual-climb minimum, in text order ("Rwy 31,
    600-2½ ... or 2000-2½ for climb in visual conditions...")."""
    return tuple(
        dict.fromkeys(
            runway
            for entry in _TAKEOFF_MINIMUMS_ENTRY.finditer(text)
            if _VISUAL_CLIMB_MINIMUM.search(entry["body"])
            for runway in _entry_ids(entry)
        )
    )


def _named_runways(line: str) -> set[str]:
    return {
        runway
        for entry in _TAKEOFF_MINIMUMS_ENTRY.finditer(line)
        for runway in _entry_ids(entry)
    }


def _may_bind(named: set[str], runways: tuple[str, ...]) -> bool:
    return not named or not runways or not named.isdisjoint(runways)


def _entry_ids(entry: re.Match[str]) -> list[str]:
    """The runways, sea lanes (``14W``) or helipads (``HELIPAD C``) an entry
    names."""
    if entry["lanes"]:
        return [lane + SEA_LANE_SUFFIX for lane in _runway_ids(entry["lanes"])]
    if entry["helipads"]:
        return [f"{HELIPAD} {pad}" for pad in entry["helipads"].split(", ")]
    return _runway_ids(entry["runways"])


def _runway_ids(runway_list: str) -> list[str]:
    """``"4, 35"`` → ``["4", "35"]``; ``"2L/R"`` → ``["2L", "2R"]``."""
    return [
        runway
        for match in _RUNWAY_ID.finditer(runway_list)
        for runway in _expand_runway(match[1], match[2], match[3])
    ]


def _expand_runway(number: str, side: str, siblings: str) -> list[str]:
    return [number + side, *(number + sibling for sibling in siblings.split("/")[1:])]
