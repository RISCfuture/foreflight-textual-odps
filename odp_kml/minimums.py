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
_STANDARD_MIN_CLIMB = re.compile(
    r"\bstd\.? with a min\. climb of (\d+) ft per NM(?: (?:to|until passing) (\d+)\b)?"
)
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
    """Each runway's published minimum climb gradient with standard minimums,
    e.g. ``{"15": ClimbGradient(320.0, 9100)}``; runways without one are
    skipped. Sea lanes and helipads go by the names the procedure grammar
    gives them (``14W``, ``HELIPAD H1``)."""
    return {
        runway: ClimbGradient(float(climb[1]), int(climb[2]) if climb[2] else None)
        for entry in _TAKEOFF_MINIMUMS_ENTRY.finditer(text)
        if (climb := _STANDARD_MIN_CLIMB.search(entry["body"]))
        for runway in _entry_ids(entry)
    }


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
