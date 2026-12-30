"""Strict recursive-descent parser from DEPARTURE PROCEDURE and VCOA text to
the procedure AST.

The grammar has no "skip unknown words" rule: every token must be consumed
by a named rule, or `ParseError` names the unmatched phrase and its position.
A wrong parse is worse than no parse, so the parser never guesses a turn
direction, altitude, or navaid.

Input is text as produced by ``normalize``; line breaks count as whitespace.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence

from .legs import (
    CONTINUATION_WORDS,
    FIX_LENGTH,
    HEADER_LEG_WORDS,
    NAVAID_TYPE_WORDS,
    RADAR_REQUIRED,
    RANGE_ALTERNATIVES,
    VISUAL_CLIMB,
    LegParser,
    end_fix,
    ends_on_course,
)
from .minimums import visual_climb_runways
from .normalize import normalize
from .procedure import (
    SEA_LANE_SUFFIX,
    Advisory,
    AdvisoryKind,
    Altitude,
    AtFix,
    ClimbHeading,
    ClimbingTurn,
    ClimbInHold,
    CrossAt,
    Dme,
    FixRef,
    GraphicDeparture,
    HeadingAndRadial,
    HeadingRange,
    HeadingSector,
    HoldSpec,
    Leg,
    NavaidRef,
    Procedure,
    Radial,
    RunwayGroup,
    RunwayHeading,
    SpeedRestriction,
    Thence,
    Turn,
    VcoaGroup,
)
from .sections import Sections
from .tokens import ParseError, Token, is_ident_word


@dataclasses.dataclass(frozen=True)
class Unparsed:
    """Text for some runways that the grammar could not read.

    `runways` are those its runway header named, as far as the grammar
    could read it; `vcoa` marks the VCOA section. `everywhere` marks text
    that may restrict every departure: text before the first runway header,
    after the last, or a condition ending in a colon ("When tethered balloon
    ... is flying:").
    """

    runways: tuple[str, ...]
    error: ParseError
    vcoa: bool = False
    everywhere: bool = False


def parse_departure_procedure(
    text: str,
    *,
    airport: str,
    amendment: str | None,
    takeoff_minimums: str | None = None,
) -> Procedure:
    """Parse normalized DEPARTURE PROCEDURE text into a `Procedure` with no VCOA.

    A visual climb written into the section ("..., or for climb in visual
    conditions: cross ...") becomes one of the procedure's VCOA groups,
    and must be for runways that `takeoff_minimums` give a visual-climb
    minimum when they give one to any. Raises `ParseError` unless every
    token is consumed by a grammar rule.
    """
    procedure, _ = _parse_departure_procedure(
        text,
        airport=airport,
        amendment=amendment,
        in_part=False,
        takeoff_minimums=takeoff_minimums,
    )
    return procedure


def _parse_departure_procedure(
    text: str,
    *,
    airport: str,
    amendment: str | None,
    in_part: bool,
    takeoff_minimums: str | None = None,
) -> tuple[Procedure, list[Unparsed]]:
    with_minimum = visual_climb_runways(takeoff_minimums or "")
    parser = _Parser(text, in_part=in_part, visual_climb_runways=with_minimum)
    runway_groups, shared_tail = parser.departure_procedure()
    vcoa, refused = _vcoa_with_minimums(parser.inline_vcoa, with_minimum)
    if refused and not in_part:
        raise refused[0].error
    procedure = Procedure(
        airport,
        amendment,
        runway_groups,
        shared_tail,
        vcoa=vcoa,
        advisories=tuple(parser.advisories),
    )
    return _carried_through(procedure, [*parser.unparsed, *refused])


def _vcoa_with_minimums(
    vcoa: tuple[VcoaGroup, ...], with_minimum: tuple[str, ...]
) -> tuple[tuple[VcoaGroup, ...], list[Unparsed]]:
    """`vcoa` split into the groups the takeoff minimums allow and those they
    refuse: when they give any runway a visual-climb minimum, a visual climb
    from a runway they give none is not one that runway may fly. A refused
    climb was read whole, so it withholds no route."""
    allowed = set(with_minimum)
    if not allowed:
        return vcoa, []
    kept = tuple(group for group in vcoa if set(group.runways) <= allowed)
    error = ParseError("visual climb from a runway with no visual-climb minimum")
    return kept, [Unparsed((), error, vcoa=True) for group in vcoa if group not in kept]


def parse_vcoa(
    text: str, *, known_navaids: Mapping[str, NavaidRef] | None = None
) -> tuple[VcoaGroup, ...]:
    """Parse normalized VCOA text into its groups.

    ``known_navaids`` maps a navaid name (``TONOPAH``) to the reference that
    carried it with an ident elsewhere in the procedure; a navaid named
    without an ident resolves only through it. Raises `ParseError` unless
    every token is consumed by a grammar rule.
    """
    vcoa, _ = _vcoa_section(text, known_navaids)
    return vcoa


def _vcoa_section(
    text: str, known_navaids: Mapping[str, NavaidRef] | None
) -> tuple[tuple[VcoaGroup, ...], tuple[Advisory, ...]]:
    """`parse_vcoa`, with the advisories the section reads."""
    parser = _Parser(text, known_navaids)
    return parser.vcoa(), tuple(parser.advisories)


def parse_procedure(sections: Sections, *, airport: str) -> Procedure:
    """Parse an airport's DEPARTURE PROCEDURE and VCOA sections into one
    `Procedure`.

    A VCOA navaid named without an ident resolves to the navaid the
    DEPARTURE PROCEDURE section named with that ident. VCOA groups written
    into the DEPARTURE PROCEDURE section come before the VCOA section's, and
    a VCOA section group repeating one of them is dropped. A procedure with
    only a VCOA section has no runway groups. Raises `ParseError` when
    neither section is present or either fails to parse.
    """
    procedure, _ = _parse_procedure(sections, airport, in_part=False)
    return procedure


def parse_procedure_in_part(
    sections: Sections, *, airport: str
) -> tuple[Procedure, list[Unparsed]]:
    """`parse_procedure`, keeping every runway group the grammar can read.

    A runway group, the shared tail or the VCOA section that fails to parse
    is left out and reported as `Unparsed` rather than failing the whole
    procedure; so are the groups that continue into a tail that failed, and
    every route and VCOA flown from a runway that unread text names.
    Raises `ParseError` only when neither section is present.
    """
    return _parse_procedure(sections, airport, in_part=True)


def _parse_procedure(
    sections: Sections, airport: str, *, in_part: bool
) -> tuple[Procedure, list[Unparsed]]:
    return _without_unread_runways(*_both_sections(sections, airport, in_part=in_part))


def _both_sections(
    sections: Sections, airport: str, *, in_part: bool
) -> tuple[Procedure, list[Unparsed]]:
    procedure, unparsed = _departure_procedure(sections, airport, in_part=in_part)
    if sections.vcoa is None:
        return procedure, unparsed
    known = _named_navaids(procedure)
    try:
        vcoa, advisories = _vcoa_section(normalize(sections.vcoa), known)
    except ParseError as error:
        if not in_part:
            raise
        return procedure, [*unparsed, Unparsed((), error, vcoa=True)]
    vcoa, unjoined = _join_vcoa_section_to_tail(vcoa, procedure)
    repeated = set(procedure.vcoa)
    added, refused = _open_runway_vcoa(
        [g for g in vcoa if g not in repeated], procedure.runway_groups
    )
    refused = [*unjoined, *refused]
    if refused and not in_part:
        raise refused[0].error
    procedure = dataclasses.replace(
        procedure,
        vcoa=procedure.vcoa + added,
        advisories=procedure.advisories + advisories,
    )
    return _carried_through(procedure, [*unparsed, *refused])


def _open_runway_vcoa(
    vcoa: list[VcoaGroup], groups: tuple[RunwayGroup, ...]
) -> tuple[tuple[VcoaGroup, ...], list[Unparsed]]:
    """The VCOA section's groups split into those from runways the departure
    procedure leaves open and those it refuses."""
    kept, refused = [], []
    for group in vcoa:
        try:
            _require_vcoa_runways_open(group, groups)
            kept.append(group)
        except ParseError as error:
            refused.append(Unparsed(group.runways, error, vcoa=True))
    return tuple(kept), refused


def _without_unread_runways(
    procedure: Procedure, unparsed: list[Unparsed]
) -> tuple[Procedure, list[Unparsed]]:
    """`procedure` less every route and VCOA flown from a runway that
    unread text names, each joining `unparsed` with the first such text's
    error: that text may restrict every departure from the runway ("Rwy 31,
    departure NA when R-3602B active"). A VCOA for all runways is flown from
    each of them. Text that may restrict every departure withholds them all.
    """
    everywhere = next((part.error for part in unparsed if part.everywhere), None)
    errors = {
        runway: part.error for part in reversed(unparsed) for runway in part.runways
    }

    def unread(group: RunwayGroup | VcoaGroup) -> ParseError | None:
        if everywhere is not None:
            return everywhere
        if not group.runways:
            return next(iter(errors.values()), None)
        return next((errors[r] for r in group.runways if r in errors), None)

    unread_routes = [
        group
        for group in procedure.runway_groups
        if _withholdable(group) and unread(group)
    ]
    unread_vcoa = [group for group in procedure.vcoa if unread(group)]
    if not unread_routes and not unread_vcoa:
        return procedure, unparsed
    groups = tuple(g for g in procedure.runway_groups if g not in unread_routes)
    entered = any(_ends_with_thence(group.legs) for group in groups)
    procedure = dataclasses.replace(
        procedure,
        runway_groups=groups,
        shared_tail=procedure.shared_tail if entered else None,
        vcoa=tuple(group for group in procedure.vcoa if group not in unread_vcoa),
    )
    return procedure, [
        *unparsed,
        *(Unparsed(group.runways, unread(group)) for group in unread_routes),
        *(Unparsed(group.runways, unread(group), vcoa=True) for group in unread_vcoa),
    ]


def _departure_procedure(
    sections: Sections, airport: str, *, in_part: bool
) -> tuple[Procedure, list[Unparsed]]:
    """The DEPARTURE PROCEDURE section's procedure, or an empty one beside a VCOA."""
    if sections.departure_procedure is not None:
        return _parse_departure_procedure(
            normalize(sections.departure_procedure),
            airport=airport,
            amendment=sections.amendment,
            in_part=in_part,
            takeoff_minimums=sections.takeoff_minimums,
        )
    if sections.vcoa is None:
        raise ParseError("no departure procedure section")
    return Procedure(airport, sections.amendment, (), None, vcoa=()), []


def _end_at_one_fix(*routes: tuple[Leg, ...]) -> bool:
    ends = [end_fix(legs[-1]) if legs else None for legs in routes]
    return None not in ends and len({fix.ident for fix in ends}) == 1


def _carried_through(
    procedure: Procedure, unparsed: Sequence[Unparsed]
) -> tuple[Procedure, list[Unparsed]]:
    """`procedure` with what its text gives in one place carried to where it
    leaves it out: radial senses and, when all of it is read, hold patterns."""
    procedure = _carry_radial_senses(procedure)
    if not unparsed:
        procedure = _carry_hold_patterns(procedure)
    return procedure, list(unparsed)


def _carry_hold_patterns(procedure: Procedure) -> Procedure:
    """Give a climb in hold printed without its pattern the one the text
    prints at that fix elsewhere, if it prints only one there: "... in BKE
    VOR/DME holding pattern (Hold S, right turns, 338° inbound) ..., or for
    climb in visual conditions, cross BKE VOR/DME at or above 6900, then
    climb-in-hold to at or above MEA/MCA for route of flight"."""
    printed: dict[str, set[HoldSpec]] = {}
    for leg in _climbs_in_hold(procedure):
        if leg.hold is not None:
            printed.setdefault(leg.fix.ident, set()).add(leg.hold)
    patterns = {
        ident: next(iter(holds)) for ident, holds in printed.items() if len(holds) == 1
    }

    def patterned(legs: tuple[Leg, ...]) -> tuple[Leg, ...]:
        return tuple(
            dataclasses.replace(leg, hold=patterns.get(leg.fix.ident))
            if isinstance(leg, ClimbInHold) and leg.hold is None
            else leg
            for leg in legs
        )

    tail = procedure.shared_tail
    return dataclasses.replace(
        procedure,
        runway_groups=tuple(
            dataclasses.replace(group, legs=patterned(group.legs))
            for group in procedure.runway_groups
        ),
        shared_tail=patterned(tail) if tail is not None else None,
        vcoa=tuple(
            dataclasses.replace(group, then=patterned(group.then))
            for group in procedure.vcoa
        ),
    )


def _carry_radial_senses(procedure: Procedure) -> Procedure:
    """Give a radial printed without "inbound" or "outbound" the sense the
    text gives it elsewhere: that of the leg after it when that leg flies the
    same navaid's same radial, e.g. "heading 022° to intercept GLL VOR/DME
    R-221 to 7000... ...proceed on GLL VOR/DME R-221 to GLL VOR/DME"
    (inbound); inbound when the leg after it crosses its navaid and it names
    no other end ("to intercept FRA VORTAC R-230. Cross FRA VORTAC at or
    above 6000"); else that of a speed limit on it, or on the visual climb
    flying it, ending established on it ("Do not exceed 240K until
    established direct RIW VOR"). A runway group's last leg before "thence"
    is followed by the shared tail's first leg.
    """
    tail = procedure.shared_tail
    return dataclasses.replace(
        procedure,
        runway_groups=tuple(
            dataclasses.replace(group, legs=_carried(group.legs, tail))
            for group in procedure.runway_groups
        ),
        shared_tail=_carried(tail, None) if tail is not None else None,
        vcoa=tuple(
            dataclasses.replace(group, then=_carried(group.then, None, group.speed))
            for group in procedure.vcoa
        ),
    )


def _carried(
    legs: tuple[Leg, ...],
    shared_tail: tuple[Leg, ...] | None,
    limit: SpeedRestriction | None = None,
) -> tuple[Leg, ...]:
    carried = list(legs)
    for index in reversed(range(len(carried))):
        following = carried[index + 1] if index + 1 < len(carried) else None
        if isinstance(following, Thence) and shared_tail:
            following = shared_tail[0]
        carried[index] = _with_sense_of(carried[index], following, limit)
    return tuple(carried)


def _with_sense_of(
    leg: Leg, following: Leg | None, limit: SpeedRestriction | None
) -> Leg:
    if isinstance(leg, ClimbingTurn):
        return dataclasses.replace(leg, then=_with_sense_of(leg.then, following, limit))
    if not isinstance(leg, Radial | HeadingAndRadial) or leg.outbound is not None:
        return leg
    if isinstance(following, ClimbingTurn):
        following = following.then
    outbound = _following_sense(leg, following)
    if outbound is None:
        outbound = _established_sense(leg, leg.speed, own=True)
    if outbound is None:
        outbound = _established_sense(leg, limit, own=False)
    return dataclasses.replace(leg, outbound=outbound)


def _following_sense(
    leg: Radial | HeadingAndRadial, following: Leg | None
) -> bool | None:
    """The sense of `leg` that the leg after it shows, if any."""
    match following:
        case Radial() | HeadingAndRadial() if (
            following.navaid.ident == leg.navaid.ident
            and following.radial == leg.radial
        ):
            return following.outbound
        case CrossAt(fix=fix) if leg.until is None and fix.ident == leg.navaid.ident:
            return False
    return None


def _established_sense(
    leg: Radial | HeadingAndRadial, limit: SpeedRestriction | None, *, own: bool
) -> bool | None:
    """The sense of `leg` that a speed limit ending established on it names:
    one naming its radial, or, when the limit is `leg`'s `own`, one naming
    only its navaid ("until established direct RIW VOR"), which only that
    leg can end. A leg ending at a fix or DME distance takes its sense from
    that end instead."""
    sense = limit.established if limit is not None else None
    if (
        sense is None
        or sense.navaid.ident != leg.navaid.ident
        or isinstance(leg.until, AtFix | Dme)
    ):
        return None
    if sense.radial == leg.radial or (sense.radial is None and own):
        return sense.outbound
    return None


def _named_navaids(procedure: Procedure) -> dict[str, NavaidRef]:
    """Name → reference for every navaid the procedure names unambiguously."""
    by_name: dict[str, set[NavaidRef]] = {}
    for ref in _navaid_refs(procedure):
        if ref.name is not None:
            by_name.setdefault(ref.name, set()).add(ref)
    return {name: next(iter(refs)) for name, refs in by_name.items() if len(refs) == 1}


def _navaid_refs(node) -> Iterator[NavaidRef]:
    return _nodes(node, NavaidRef)


def _climbs_in_hold(node) -> Iterator[ClimbInHold]:
    return _nodes(node, ClimbInHold)


def _nodes[T](node, kind: type[T]) -> Iterator[T]:
    """Every node of `kind` in `node`'s tree."""
    if isinstance(node, kind):
        yield node
    elif isinstance(node, tuple):
        for item in node:
            yield from _nodes(item, kind)
    elif dataclasses.is_dataclass(node):
        for field in dataclasses.fields(node):
            yield from _nodes(getattr(node, field.name), kind)


_RUNWAY = re.compile(r"\d{1,2}[LRC]?")
_RUNWAY_SIDES = ("L", "R", "C")
_RUNWAY_NUMBER = re.compile(r"\d{1,2}")
_RUNWAY_ROUNDING = 10
_TURN_SIDES = {"left": Turn.LEFT, "right": Turn.RIGHT}
# Runway numbers of a runway's two ends differ by 18 (180°).
_RECIPROCAL_OFFSET = 18
_DP_NAME_WORD = re.compile(r"[A-Z][A-Z0-9]*")
_DP_NAME_PUNCTUATION = frozenset("()'")
_DP_NAME_MAX_TOKENS = 8
# Lowercase words inside an airport name: "Augusta Rgnl at Bush Fld",
# "Prairie du Chien Muni", "Truth or Consequences Muni", "Harriman-and-West".
_AIRPORT_NAME_CONNECTORS = frozenset({"and", "at", "du", "or"})
_DEPARTURE_WORDS = ("departure", "departures")
# What a header for every departure point reads: "All Rwys", "All Sea Lanes".
_ALL_RUNWAYS = (("all", "rwys"), ("all", "runways"), ("all", "sea", "lanes"))
_NA_REASONS = ("obstacles", "atc", "terrain", "environmental")


class _Parser(LegParser):
    """The procedure-level rules: runway groups, the shared tail, and VCOA."""

    def __init__(
        self,
        text: str,
        known_navaids: Mapping[str, NavaidRef] | None = None,
        *,
        in_part: bool = False,
        visual_climb_runways: tuple[str, ...] = (),
    ):
        super().__init__(text, known_navaids)
        self._visual_climb_runways = visual_climb_runways
        self._inline_vcoa: list[VcoaGroup] = []
        self._visual_climb_end: int | None = None
        self._tail_vcoa: VcoaGroup | None = None
        self._in_part = in_part
        self.unparsed: list[Unparsed] = []
        self.advisories: list[Advisory] = []
        self._continuations: set[str] = set()
        self._unrouted: set[str] = set()
        self._header_runways: tuple[str, ...] | None = None
        self._awaiting_visual_climb: tuple[str, ...] = ()
        self._tail_entry: NavaidRef | FixRef | None = None
        self._vcoa_section = False

    @property
    def inline_vcoa(self) -> tuple[VcoaGroup, ...]:
        """VCOA groups the DEPARTURE PROCEDURE section wrote in, in text order."""
        tail = () if self._tail_vcoa is None else (self._tail_vcoa,)
        return (*self._inline_vcoa, *tail)

    # --- Departure procedure -----------------------------------------------

    def departure_procedure(
        self,
    ) -> tuple[tuple[RunwayGroup, ...], tuple[Leg, ...] | None]:
        """procedure := no-departure
                      | [graphic-dp] (statement | runway-group)* [shared-tail]

        A leading graphic-dp names the charted DP every runway flies.
        """
        if self._at_end():
            raise ParseError("empty departure procedure")
        if self._no_departure():
            return (RunwayGroup((), ()),), None
        groups: list[RunwayGroup] = []
        if self._peek_graphic_departure():
            groups.append(RunwayGroup((), (self._graphic_departure(),)))
        shared_tail = None
        tail_error = None
        while not self._at_end():
            start, kept, inline = self._index, len(groups), len(self._inline_vcoa)
            advised = len(self.advisories)
            try:
                if self._statement():
                    continue
                if self._peek_shared_visual_climb():
                    self._shared_visual_climb()
                    continue
                if self._peek(*VISUAL_CLIMB):
                    raise self._error("visual climb without a runway")
                if self._starts_shared_tail():
                    shared_tail, for_all = self._shared_tail(groups)
                    if for_all:
                        groups = [_continued_to_tail(group) for group in groups]
                    break
                groups.extend(self._runway_groups())
                self._continue_visual_climb(groups)
                while (
                    self._peek_continuation() or self._peek_speed_sentence()
                ) and self._may_continue(groups):
                    last = groups[-1]
                    self._continuations.add(self._sentence())
                    if self._peek_speed_sentence():
                        legs = self._with_speed_sentence(last.legs)
                    else:
                        legs = self._continuation(last.legs)
                    groups[-1] = dataclasses.replace(last, legs=legs)
                if self._may_limit_only_last_route(groups):
                    earlier = groups[:kept]
                    self._limit_last_route(groups)
                    kept = sum(any(g is h for h in groups) for g in earlier)
                if self._peek_thence_sentence():
                    groups[-1] = self._thence_sentence(groups[kept:], inline)
            except ParseError as error:
                if not self._in_part:
                    raise
                stopped = self._index
                del groups[kept:]
                del self._inline_vcoa[inline:]
                del self.advisories[advised:]
                if self._starts_shared_tail_at(start):
                    tail_error = error
                    if self._names_all_aircraft_at(start):
                        groups = [_continued_to_tail(group) for group in groups]
                    break
                resume = self._next_group_at(start)
                named = self._runways_named_at(start)
                if self._runways_at(start):
                    self.unparsed.append(Unparsed(named, error))
                else:
                    if self._restricts_every_departure(start, resume):
                        self._withhold_everything(groups, error)
                    else:
                        self._withhold_runways_before(groups, error)
                    if named:
                        self.unparsed.append(Unparsed(named, error))
                self._skip_to_next_group(groups, stopped, resume)
        self._refuse_routes_awaiting_visual_climb(groups)
        if self._in_part:
            if tail_error is None and not self._at_end():
                tail_error, shared_tail = self._unmatched(), None
            return self._readable(groups, shared_tail, tail_error)
        self._expect_end()
        self._require_tail_for_thence(groups, shared_tail)
        _require_routes_for_turns(groups, shared_tail)
        for group in groups:
            _require_no_dp_for_every_runway(group, groups)
            _require_no_route_beside_every_runway(group, groups)
            self._require_sole_reading(group, groups, tail=shared_tail is not None)
        self._join_visual_climbs_to_tail(shared_tail, None)
        for vcoa in self._inline_vcoa:
            _require_vcoa_runways_open(vcoa, groups)
        return tuple(groups), shared_tail

    def _readable(
        self,
        groups: list[RunwayGroup],
        shared_tail: tuple[Leg, ...] | None,
        tail_error: ParseError | None,
    ) -> tuple[tuple[RunwayGroup, ...], tuple[Leg, ...] | None]:
        """The groups whose whole route was read: a group continuing into a
        tail that failed, or into none, ending in a turn with no route of its
        own and no tail to take one from, beside a charted DP for every
        runway, or read two ways (see `_require_sole_reading`), joins
        `unparsed`; so does a visual climb from a runway with no route, and
        the visual climb written after a tail that failed, and one that
        continues into it (`_join_visual_climbs_to_tail`)."""
        if shared_tail is not None and _ends_with_thence(shared_tail):
            tail_error = ParseError('"thence" inside the shared tail')
            shared_tail = None
        self._join_visual_climbs_to_tail(shared_tail, tail_error)
        if tail_error is not None and not any(
            _ends_with_thence(group.legs) for group in groups
        ):
            self.unparsed.append(Unparsed((), tail_error, everywhere=True))
        readable = []
        for group in groups:
            error = None
            if _ends_with_thence(group.legs) and shared_tail is None:
                error = tail_error or ParseError('"thence" without a shared tail')
            else:
                try:
                    _require_routes_for_turns([group], shared_tail)
                    _require_no_dp_for_every_runway(group, groups)
                    _require_no_route_beside_every_runway(group, groups)
                    self._require_sole_reading(
                        group,
                        groups,
                        tail=shared_tail is not None or tail_error is not None,
                    )
                except ParseError as refused:
                    error = refused
            if error is None:
                readable.append(group)
            else:
                self.unparsed.append(Unparsed(group.runways, error))
        self._withhold_vcoa_from_closed_runways(groups)
        if tail_error is not None:
            self._withhold_tail_vcoa(tail_error)
        return tuple(readable), shared_tail

    def _require_sole_reading(
        self, group: RunwayGroup, groups: list[RunwayGroup], *, tail: bool
    ) -> None:
        """A runway given no route ("Rwy 10, NA." or "Rwys 10L/R, right turn
        on departure NA.") and a route elsewhere in the section could fly
        either, so both are refused. So is a runway that departs with no
        route of its own beside a shared tail, which may be its route."""
        if any(
            other is not group
            and not (group.legs and other.legs)
            and set(group.runways) & set(other.runways)
            for other in groups
        ):
            raise ParseError("runway both routed and given no route", "", 0)
        if tail and not group.legs and self._unrouted & set(group.runways):
            raise ParseError("runway with no route beside a shared tail", "", 0)

    def _withhold_vcoa_from_closed_runways(self, groups: list[RunwayGroup]) -> None:
        for vcoa in list(self._inline_vcoa):
            try:
                _require_vcoa_runways_open(vcoa, groups)
            except ParseError as error:
                self._inline_vcoa.remove(vcoa)
                self.unparsed.append(Unparsed(vcoa.runways, error, vcoa=True))
        if self._tail_vcoa is not None:
            try:
                _require_vcoa_runways_open(self._tail_vcoa, groups)
            except ParseError as error:
                self._withhold_tail_vcoa(error)

    def _runways_at(self, index: int) -> tuple[str, ...]:
        """The runways a header at token `index` names, or none if it names
        none the grammar can read."""
        resume = self._index
        self._index = index
        try:
            return self._runway_header()
        except ParseError:
            return ()
        finally:
            self._index = resume

    def _runways_named_at(self, index: int) -> tuple[str, ...]:
        """The runways a header at token `index` names up to the first word
        the grammar cannot read: ``Rwys 20C, 20R climb`` names 20C and 20R,
        although the header needs a comma after them."""
        if not self._opens_header(index):
            return self._runways_at(index)
        resume = self._index
        self._index = index
        runways: list[str] = []
        try:
            if self._accept_any("rwy", "rwys"):
                while self._peek_runway():
                    runways += self._runway()
                    self._accept(",")
            return tuple(runways)
        finally:
            self._index = resume

    def _restricts_every_departure(self, start: int, resume: int) -> bool:
        """Whether unread text from token `start` to `resume` that names no
        runway may restrict every departure: it comes before the first runway
        header or after the last, follows a header for all runways, or states
        a condition ending in a colon for the text after it."""
        return (
            not self._header_runways
            or not self._header_after(start)
            or self._introduces_condition(start, resume)
        )

    def _introduces_condition(self, start: int, end: int) -> bool:
        """Whether a colon between tokens `start` and `end` ends its line or
        leads into a runway header: "When tower closed:⏎Rwy 1, ...". A colon
        closing a runway header ("Rwy 4: Climb ...") leads into its route."""
        return any(
            self._tokens[index].text == ":"
            and (
                self._starts_line(index + 1)
                or self._opens_header(index + 1)
                or self._peek_lane_or_pad(index + 1 - self._index)
            )
            for index in range(start, min(end, len(self._tokens) - 1))
        )

    def _opens_header(self, index: int) -> bool:
        return index < len(self._tokens) and self._tokens[index].lower in (
            "rwy",
            "rwys",
        )

    def _names_departure_at(self, index: int) -> bool:
        """Whether a header naming a runway, sea lane or helipad begins at
        token `index`."""
        following = self._tokens[index + 1 : index + 2]
        return (
            self._opens_header(index)
            and bool(following)
            and bool(_RUNWAY.fullmatch(following[0].text))
        ) or self._peek_lane_or_pad(index - self._index)

    def _withhold_everything(
        self, groups: list[RunwayGroup], error: ParseError
    ) -> None:
        """Leave out every route and visual climb read so far, and mark the
        text as restricting every departure, so that those read after it and
        the VCOA section's are left out too (`_without_unread_runways`). A
        route is never drawn without a sentence it may have."""
        if not self._withhold(groups, error, lambda _: True, everywhere=True):
            self.unparsed.append(Unparsed((), error, everywhere=True))

    def _withhold_runways_before(
        self, groups: list[RunwayGroup], error: ParseError
    ) -> None:
        """Leave out the routes and visual climbs of the runway header just
        before an unreadable sentence naming no runway, which it may modify,
        and name those runways so the VCOA section's groups for them are left
        out too."""
        before = self._header_runways
        if not self._withhold(groups, error, lambda runways: runways == before):
            self.unparsed.append(Unparsed(before, error))

    def _withhold(
        self,
        groups: list[RunwayGroup],
        error: ParseError,
        restricts,
        *,
        everywhere: bool = False,
    ) -> bool:
        """Leave out the routes and visual climbs written into the section
        whose runways `restricts`; whether there were any."""
        withheld = False
        for group in [group for group in groups if _withholdable(group)]:
            if restricts(group.runways):
                groups.remove(group)
                self.unparsed.append(
                    Unparsed(group.runways, error, everywhere=everywhere)
                )
                withheld = True
        for vcoa in list(self._inline_vcoa):
            if restricts(vcoa.runways):
                self._inline_vcoa.remove(vcoa)
                self.unparsed.append(
                    Unparsed(vcoa.runways, error, vcoa=True, everywhere=everywhere)
                )
                withheld = True
        return withheld

    def _withhold_tail_vcoa(self, error: ParseError) -> None:
        if self._tail_vcoa is not None:
            self.unparsed.append(Unparsed(self._tail_vcoa.runways, error, vcoa=True))
            self._tail_vcoa = None

    def _header_after(self, index: int) -> bool:
        """Whether a runway header opens a line or sentence after `index`."""
        return any(
            self._names_departure_at(later) and self._opens_group(later)
            for later in range(index + 1, len(self._tokens))
        )

    def _names_all_aircraft_at(self, index: int) -> bool:
        """Whether the tail at token `index` is for "all aircraft", which
        every flown runway group continues into."""
        words = [token.lower for token in self._tokens[index : index + 4]]
        while words and words[0] in ("...", "thence"):
            words.pop(0)
        return words[:2] == ["all", "aircraft"]

    def _starts_shared_tail_at(self, index: int) -> bool:
        resume = self._index
        self._index = index
        try:
            return self._starts_shared_tail()
        finally:
            self._index = resume

    def _next_group_at(self, start: int) -> int:
        """The next runway header or shared tail that opens a line or sentence
        after token `start`, or the end."""
        return next(
            (
                index
                for index in range(start + 1, len(self._tokens))
                if self._opens_group(index)
            ),
            len(self._tokens),
        )

    def _skip_to_next_group(
        self, groups: list[RunwayGroup], stopped: int, resume: int
    ) -> None:
        """Resume at token `resume`.

        Only the text up to the end of the sentence parsing `stopped` in is
        surely the failed group's own. A sentence skipped after it is unread
        like any other that names no runway: between headers it belongs to
        the failed runways, and after the last header it withholds every
        departure (`_withhold_everything`).
        """
        unowned = self._sentence_end(stopped)
        if unowned < resume and not self._header_after(unowned):
            self._index = unowned
            self._withhold_everything(groups, self._unmatched())
        self._index = resume

    def _opens_group(self, index: int) -> bool:
        token = self._tokens[index]
        previous = self._tokens[index - 1]
        at_boundary = (
            previous.text in (".", "...", ":", ";")
            or "\n" in (self._text[previous.end : token.start])
        )
        following = self._tokens[index + 1] if index + 1 < len(self._tokens) else None
        return at_boundary and (
            self._names_departure_at(index)
            or (token.text == "..." and "\n" in self._text[previous.end : token.start])
            or (
                token.lower == "all"
                and following is not None
                and following.lower in ("aircraft", "rwys", "runways", "sea")
            )
        )

    def _peek_graphic_departure(self) -> bool:
        return (self._peek("use") or self._peek("see")) and any(
            self._peek("departure", offset=offset)
            for offset in range(2, _DP_NAME_MAX_TOKENS + 2)
        )

    def _graphic_departure(self) -> GraphicDeparture:
        """graphic-dp := ("use" | "see") dp-name "departure" ["(" NAME ")"]* "."

        dp-name := (NAME | "(" | ")" | "'")+ with at least one NAME, e.g.
        ``BINAL TWO``, ``ELIM (RNAV)``, ``COEUR D'ALENE``. The trailing
        parenthesized words qualify the DP (``(RNAV)``, ``(OBSTACLE)``).
        """
        self._expect_any("use", "see")
        first = self._index
        while not self._peek("departure"):
            if not self._is_dp_name_token(self._token()):
                raise self._unmatched()
            self._index += 1
        name = self._tokens[first : self._index]
        if not any(_DP_NAME_WORD.fullmatch(token.text) for token in name):
            raise self._unmatched()
        self._expect("departure")
        while self._accept("("):
            if not self._is_dp_name_token(self._token()):
                raise self._unmatched()
            self._index += 1
            self._expect(")")
        self._expect(".")
        return GraphicDeparture(self._text[name[0].start : name[-1].end])

    @staticmethod
    def _is_dp_name_token(token: Token | None) -> bool:
        return token is not None and (
            bool(_DP_NAME_WORD.fullmatch(token.text))
            or token.text in _DP_NAME_PUNCTUATION
        )

    def _runway_groups(self) -> list[RunwayGroup]:
        """runway-group := runway-header [equipment] [restriction] (not-available
                           | unrouted | diverse-range
                           | graphic-dp | vcoa-only | [diverse-lead-in] legs
                             range-alternative* turn-alternative*
                             [vcoa-alternative])
                         | ("All Rwys" | "All runways" | "All Sea Lanes") ","
                           all-runways

        A runway whose only procedure is a visual climb yields no runway group;
        its VCOA group joins `inline_vcoa`. Each alternative to a heading range
        ("All other courses: …", "or climb on a heading between …") and each
        turn alternative is another group for the same runways.
        """
        if self._peek_all_runways():
            sea_lanes = self._peek("all", "sea", "lanes")
            self._accept_all_runways()
            self._header_runways = ()
            self._expect(",")
            return self._all_runways_group(sea_lanes=sea_lanes)
        if self._peek("vcoa", "all"):
            return self._vcoa_for_all_runways()
        runways = self._runway_header()
        self._header_runways = runways
        self._equipment_note()
        self._restriction(runways)
        if self._not_available():
            return [RunwayGroup(runways, ())]
        if self._departs_without_route():
            self._unrouted.update(runways)
            return [RunwayGroup(runways, ())]
        if (diverse_range := self._diverse_range()) is not None:
            self._turn_only(runways, (diverse_range,))
            return [RunwayGroup(runways, (diverse_range,))]
        if self._peek_graphic_departure():
            return [RunwayGroup(runways, (self._graphic_departure(),))]
        if self._vcoa_only(runways):
            return []
        groups = [RunwayGroup(runways, self._first_legs(runways))]
        self._turn_only(runways, groups[0].legs)
        while _has_heading_range(groups[-1]) and self._range_alternative():
            groups.append(RunwayGroup(runways, self._alternative_legs(groups)))
        while ends_on_course(groups[-1].legs) and (
            alternative := self._turn_alternative(groups)
        ):
            groups.append(RunwayGroup(runways, alternative))
        self._vcoa_alternative(runways)
        return groups

    def _turn_only(self, runways: tuple[str, ...], legs: tuple[Leg, ...]) -> None:
        """turn-only := ["."] ("left" | "right") "turn to departure heading only" "."

        A heading range flown by turning one way only. It bends nothing drawn
        when every sector lies on that side of each runway's heading, as
        printed; otherwise the sentence says something the range does not,
        and is refused, as it is beside a route with no heading range.
        """
        start = self._index
        self._accept(".")
        if not self._peek_any_of(frozenset(_TURN_SIDES)) or not self._peek(
            "turn", "to", "departure", "heading", "only", ".", offset=1
        ):
            self._index = start
            return
        turn = _TURN_SIDES[self._next().lower]
        self._expect("turn", "to", "departure", "heading", "only", ".")
        sectors = _range_sectors([RunwayGroup(runways, legs)])
        if not (sectors and _turned_one_way(sectors, runways, turn)):
            self._index = start
            raise self._error("turn restriction beside a heading range")

    def _turn_alternative(self, groups: list[RunwayGroup]) -> tuple[Leg, ...] | None:
        """turn-alternative := "." legs, on the runway header's line

        A sentence after routes that end on course, climbing as they do to
        another altitude before turning another way: "Rwy 16, climb heading
        167° to 2700 before turning right. Climb heading 167° to 3400 before
        turning left." ``None``, having read nothing, for any other sentence.
        """
        if not self._peek_continuation() or self._starts_line():
            return None
        start, last_fix = self._index, self._last_fix
        try:
            legs = self._flown_legs()
        except ParseError:
            legs = None
        if legs and _turn_alternatives([*(group.legs for group in groups), legs]):
            return legs
        self._index, self._last_fix = start, last_fix
        return None

    def _starts_line(self, index: int | None = None) -> bool:
        """Whether token `index` (the next token by default) begins a new line
        of the text."""
        index = self._index if index is None else index
        previous, token = self._tokens[index - 1], self._tokens[index]
        return "\n" in self._text[previous.end : token.start]

    def _may_continue(self, groups: list[RunwayGroup]) -> bool:
        """Whether a new sentence continues the last runway group's route.

        It does when another runway header follows it, when that is the only
        route, when every route ends at the same fix it starts from, or when
        it repeats word for word a sentence read for an earlier runway; after
        the last of several routes that end apart it could otherwise mean all
        of them, so it is left unread. So is one straight after a visual
        climb written into the section, which it may continue instead, and
        one after turn alternatives, which it could mean either of. A speed
        limit sentence may also limit a heading range, so for one a heading
        range counts as a route; one that could limit more than the last
        group is left unread too.
        """
        speed = self._peek_speed_sentence()
        takes = _takes_speed_limit if speed else _flies_route
        last = groups[-1] if groups else None
        if (
            last is None
            or not takes(last)
            or _ends_with_thence(last.legs)
            or _ends_in_turn_alternatives(groups)
        ):
            return False
        if self._follows_visual_climb():
            return False
        if speed and self._speed_limit_may_mean_others(groups):
            return False
        if self._later_runway_header():
            return True
        routes = [group for group in groups if takes(group)]
        ends = {end_fix(group.legs[-1]) for group in routes}
        return (
            len(routes) == 1
            or (len(ends) == 1 and None not in ends)
            or self._sentence() in self._continuations
        )

    def _may_limit_only_last_route(self, groups: list[RunwayGroup]) -> bool:
        """Whether a speed limit sentence that `_may_continue` leaves unread,
        after the last of several routes that end apart, is read in part: it
        limits the last route whether it is that route's alone or every
        route's."""
        last = groups[-1] if groups else None
        return (
            self._in_part
            and self._peek_speed_sentence()
            and last is not None
            and _takes_speed_limit(last)
            and not _ends_with_thence(last.legs)
            and not _ends_in_turn_alternatives(groups)
            and not self._follows_visual_climb()
            and not self._speed_limit_may_mean_others(groups)
        )

    def _limit_last_route(self, groups: list[RunwayGroup]) -> None:
        """Put the speed limit sentence on the last route ("Rwy 21, ... before
        proceeding on course. Do not exceed 150 KIAS until reaching 1700
        MSL."), and leave out every other route and visual climb written into
        the section, which it may limit too. A sentence that does not read is
        left for the caller, unread like any other naming no runway."""
        last, start = groups[-1], self._index
        error = self._error("speed limit that may mean other routes")
        try:
            legs = self._with_speed_sentence(last.legs)
        except ParseError:
            self._index = start
            return
        groups[-1] = dataclasses.replace(last, legs=legs)
        self._withhold(groups, error, lambda runways: runways != last.runways)

    def _continue_visual_climb(self, groups: list[RunwayGroup]) -> None:
        """Fly the visual climb just read on through the sentence after it
        when the runway's route already ends with that sentence's legs, so
        that it can go on with the visual climb alone: "Rwy 4, ... climb in
        DTA VORTAC holding pattern (...) ... or for climb in visual conditions
        cross ... to DTA VORTAC. Continue climb in DTA VORTAC holding pattern
        (...) ...". The visual climb must have reached the fix the route flies
        those legs from. Any other sentence is left unread."""
        if not (groups and self._peek_continuation() and self._follows_visual_climb()):
            return
        vcoa, start = self._inline_vcoa[-1], self._index
        try:
            legs = self._continuation(vcoa.then)
        except ParseError:
            legs = vcoa.then
        added = legs[len(vcoa.then) :]
        route = groups[-1]
        if (
            added
            and (route.runways, route.legs[-len(added) :]) == (vcoa.runways, added)
            and _end_at_one_fix(vcoa.then, route.legs[: -len(added)])
        ):
            self._inline_vcoa[-1] = dataclasses.replace(vcoa, then=legs)
        else:
            self._index = start

    def _follows_visual_climb(self) -> bool:
        return self._index == self._visual_climb_end

    def _speed_limit_may_mean_others(self, groups: list[RunwayGroup]) -> bool:
        """Whether a speed limit sentence here could limit more than the last
        group, one of several alternatives for the same runways."""
        last = groups[-1]
        alternatives = [
            group
            for group in groups
            if group.runways == last.runways and _takes_speed_limit(group)
        ]
        return len(alternatives) > 1

    def _sentence(self) -> str:
        """The words from here to the end of the sentence, or to the "..."
        leading into the shared tail ("Cross FRA VORTAC at or above 6000,
        thence..."), spaced as one line."""
        end = self._sentence_end(self._index)
        ellipsis = next(
            (
                later + 1
                for later in range(self._index, end)
                if self._tokens[later].text == "..."
            ),
            end,
        )
        return " ".join(token.text for token in self._tokens[self._index : ellipsis])

    def _sentence_words(self, index: int) -> list[str]:
        """The words from token `index` to the end of its sentence."""
        return [token.text for token in self._tokens[index : self._sentence_end(index)]]

    def _sentence_end(self, index: int) -> int:
        """The token just past the "." ending the sentence that holds token
        `index`, or the end. A "." before a lowercase word ends an
        abbreviation ("min. climb"), not the sentence."""
        return next(
            (
                later + 1
                for later in range(index, len(self._tokens))
                if self._tokens[later].text == "." and not self._lowercase_at(later + 1)
            ),
            len(self._tokens),
        )

    def _lowercase_at(self, index: int) -> bool:
        return index < len(self._tokens) and self._tokens[index].text[0].islower()

    def _later_runway_header(self) -> bool:
        return any(
            self._names_departure_at(index)
            for index in range(self._index, len(self._tokens))
        )

    def _peek_thence_sentence(self) -> bool:
        """``... direct RLY VOR/DME. Thence ...``: "thence" opening a sentence."""
        return (
            self._index > 0
            and self._tokens[self._index - 1].text == "."
            and self._peek("thence", "...")
        ) or self._peek(",", "thence", "...")

    def _thence_sentence(self, read: list[RunwayGroup], inline: int) -> RunwayGroup:
        """thence-sentence := "Thence" "...", after the sentences of the runway
        groups just `read`; returns the last of them, which it continues into
        the shared tail.

        A visual climb read beside that route ("..., or for climb in visual
        conditions, cross ... direct OED VORTAC. When executing VCOA, notify
        ATC prior to departure. Thence...") continues into the tail too.
        """
        last = read[-1] if read else None
        if last is None or not _flies_route(last) or _ends_with_thence(last.legs):
            raise self._error('"thence" without a route')
        self._continue_visual_climbs_into_tail(inline)
        self._accept(",")
        self._expect("thence", "...")
        return _continued_to_tail(last)

    def _continue_visual_climbs_into_tail(self, inline: int) -> None:
        """Continue every visual climb read since the `inline`-th into the
        shared tail; one that has gone on course is left out, as unread."""
        error = self._error("visual climb on course into the shared tail")
        for vcoa in self._inline_vcoa[inline:]:
            if _ends_with_thence(vcoa.then):
                continue
            index = self._inline_vcoa.index(vcoa)
            if not ends_on_course(vcoa.then):
                then = (*vcoa.then, Thence())
                self._inline_vcoa[index] = dataclasses.replace(vcoa, then=then)
            elif not self._in_part:
                raise error
            else:
                del self._inline_vcoa[index]
                self.unparsed.append(Unparsed(vcoa.runways, error, vcoa=True))

    def _join_visual_climbs_to_tail(
        self, shared_tail: tuple[Leg, ...] | None, tail_error: ParseError | None
    ) -> None:
        """Fly each visual climb written into the section that continues into
        the shared tail ("..., or for climb in visual conditions: cross Marina
        Muni airport at or above 2100, then proceed on SNS VORTAC R-261 to SNS
        VORTAC, thence...") on through the tail's legs. One that cannot join
        it (`_joined_to_tail`) is left out, as unread."""
        for vcoa in list(self._inline_vcoa):
            if not _ends_with_thence(vcoa.then):
                continue
            index = self._inline_vcoa.index(vcoa)
            try:
                self._inline_vcoa[index] = _joined_to_tail(
                    vcoa, shared_tail, self._tail_entry, tail_error
                )
            except ParseError as error:
                if not self._in_part:
                    raise
                del self._inline_vcoa[index]
                self.unparsed.append(Unparsed(vcoa.runways, error, vcoa=True))

    def _peek_vcoa_alternative(self, offset: int = 0) -> bool:
        """The leg grammar's visual climb alternatives, and "or..." ending a
        route's line: the visual climb it is the alternative to follows on a
        later line ("... before proceeding on course or...⏎...for climb in
        visual conditions: cross ...")."""
        return super()._peek_vcoa_alternative(offset) or self._peek(
            "or", "...", offset=offset
        )

    def _peek_shared_visual_climb(self) -> bool:
        return self._peek("...", *VISUAL_CLIMB) or self._peek_named_visual_climb()

    def _peek_named_visual_climb(self) -> bool:
        """``Rwys 13, 31,...for climb in visual conditions``"""
        start = self._index
        try:
            self._runway_header()
            return self._peek("...", *VISUAL_CLIMB)
        except ParseError:
            return False
        finally:
            self._index = start

    def _shared_visual_climb(self) -> None:
        """shared-visual-climb := [runway-header] "..." inline-vcoa, on a line
        of its own

        A runway header names the runways of the routes that ended "or...",
        exactly: "Rwys 13, 31,...for climb in visual conditions: cross ...".

        The visual climb the runways whose routes ended "or..." may fly
        instead ("Rwy 13, ... before proceeding on course or...⏎Rwy 31, ...
        or...⏎...for climb in visual conditions: cross ..."); after routes
        that do not end so ("Rwy 25, climb heading 266° to 6700 before
        proceeding on course.⏎...for climb in visual conditions, cross ..."),
        the one for the runways the takeoff minimums give a visual-climb
        minimum ("Rwy 7, 4000-3 for climb in visual conditions..."). A
        runway with a visual climb of its own already is not given another.
        """
        runways = self._awaiting_visual_climb or self._visual_climb_runways
        if not runways or (self._index > 0 and not self._starts_line()):
            raise self._error("visual climb without a runway")
        if not self._peek("..."):
            named = self._runway_header()
            if set(named) != set(runways):
                raise self._error("visual climb for other runways than its routes")
        if any(set(runways) & set(group.runways) for group in self._inline_vcoa):
            raise self._error("second visual climb for a runway")
        self._expect("...")
        self._add_inline_vcoa(self._inline_visual_climb(runways))
        self._awaiting_visual_climb = ()

    def _refuse_routes_awaiting_visual_climb(self, groups: list[RunwayGroup]) -> None:
        """A route ending "or..." whose visual climb never follows is left
        unread: what it is the alternative to was not read."""
        if not self._awaiting_visual_climb:
            return
        error = ParseError('"or..." without a visual climb', "", len(self._text))
        if not self._in_part:
            raise error
        self._withhold(
            groups,
            error,
            lambda runways: bool(set(runways) & set(self._awaiting_visual_climb)),
        )
        self._awaiting_visual_climb = ()

    def _flown_legs(self) -> tuple[Leg, ...]:
        self._last_fix = None
        return self._legs([self._leg()])

    def _alternative_legs(self, groups: list[RunwayGroup]) -> tuple[Leg, ...]:
        """The legs flown instead of the heading ranges in `groups`, or the
        minimum climb the headings they leave out need ("or min. climb of 250
        ft per NM to 2000 for all other courses")."""
        if self._peek_minimum_climb():
            return (self._minimum_climb(_range_sectors(groups)),)
        return self._flown_legs()

    def _range_alternative(self) -> bool:
        """range-alternative := ["," | ";"] ("all other" ("courses" | "headings")
        [":" | ","] | "or"), leading the legs flown instead of a heading range.

        Only a group whose legs include a heading range is followed by one.
        """
        for lead in ((), (",",), (";",)):
            for words in RANGE_ALTERNATIVES:
                if self._peek(*lead, *words):
                    self._index += len(lead)
                    if self._accept("or"):
                        return True
                    self._index += len(words)
                    self._accept_any(":", ",")
                    return True
        return False

    def _vcoa_for_all_runways(self) -> list[RunwayGroup]:
        """vcoa-all := "VCOA" ("all runways" | "all rwys") ("," | ":") vcoa-group

        "VCOA all runways: obtain ATC approval for VCOA ...", a VCOA section
        written into the departure procedure."""
        self._expect("vcoa")
        self._expect("all")
        self._expect_any("runways", "rwys")
        self._expect_any(",", ":")
        self._header_runways = ()
        self._add_inline_vcoa(self._vcoa_group(()))
        return []

    def _all_runways_group(self, *, sea_lanes: bool) -> list[RunwayGroup]:
        """all-runways := graphic-dp | vcoa-only | legs

        Legs for every runway that climb within a heading range are left
        unread, as are legs for every sea lane. The group names no runway;
        drawing flies it from every runway end NASR gives the airport."""
        if self._peek_graphic_departure():
            return [RunwayGroup((), (self._graphic_departure(),))]
        if self._vcoa_only(()):
            return []
        if sea_lanes:
            raise self._error('unsupported "all sea lanes" group')
        group = RunwayGroup((), self._flown_legs())
        if _has_heading_range(group) or group.climb_gradient_only:
            raise self._error('unsupported "all runways" group')
        return [group]

    def _vcoa_only(self, runways: tuple[str, ...]) -> bool:
        """vcoa-only := inline-vcoa | atc-approval visual-climb [notify-atc]"""
        if self._peek(*VISUAL_CLIMB):
            self._add_inline_vcoa(self._inline_visual_climb(runways))
            return True
        if self._peek("obtain", "atc"):
            self._add_inline_vcoa(self._vcoa_group(runways))
            return True
        return False

    def _vcoa_alternative(self, runways: tuple[str, ...]) -> None:
        """vcoa-alternative := ["," | ";"] ["or"] inline-vcoa | "or..." ↓,
        after the legs.

        ↓: "or..." ends the line; the visual climb it leads to is written
        later, for every runway whose route ends so (`_shared_visual_climb`).
        """
        if self._accept("or", "..."):
            if self._at_end() or not self._starts_line():
                raise self._error('"or..." without a visual climb')
            self._awaiting_visual_climb += runways
            return
        for lead in ((), (",",), (";",)):
            for conjunction in ((), ("or",)):
                if self._peek(*lead, *conjunction, *VISUAL_CLIMB):
                    self._index += len(lead) + len(conjunction)
                    self._add_inline_vcoa(self._inline_visual_climb(runways))
                    return

    def _add_inline_vcoa(self, group: VcoaGroup) -> None:
        """Keep a visual climb written into the section.

        A speed limit sentence right after it could limit the runway's route
        as well as the climb: before another runway header, that runway is
        left unread; after the last, the sentence is, which withholds every
        route and visual climb it may modify.
        """
        if self._peek_speed_sentence() and self._later_runway_header():
            raise self._error("speed limit after a visual climb")
        self._inline_vcoa.append(group)
        self._visual_climb_end = self._index

    def _inline_visual_climb(self, runways: tuple[str, ...]) -> VcoaGroup:
        """inline-vcoa := "for climb in visual conditions" [":" | "," | ";"
        | "."] ["to"] "cross" crossing [crossing-speed] [notify-atc]"""
        self._expect(*VISUAL_CLIMB)
        self._accept_any(":", ",", ";", ".")
        self._accept("to")
        self._expect("cross")
        name = self._sentence_words(self._index)
        group = self._with_crossing_speed(self._crossing(runways), name)
        self._notify_atc()
        return group

    def _with_crossing_speed(self, group: VcoaGroup, crossed: list[str]) -> VcoaGroup:
        """crossing-speed := "Do not exceed" n "KIAS until crossing"
        airport-name "on course" "."

        A sentence after a visual climb over the airport, limiting speed until
        the aircraft crosses the airport by the name the climb gives it, which
        only the visual climb does: "... cross Bendigo airport at or above
        2300 before proceeding on course. Do not exceed 180 KIAS until
        crossing Bendigo airport on course." `crossed` is the visual climb's
        text from that name on. Any other sentence is left unread."""
        start = self._index
        if (
            group.cross is not None
            or group.speed is not None
            or not self._follows_period()
            or not self._accept("do", "not", "exceed")
        ):
            return group
        kias = self._integer() if self._peek_integer() else None
        if kias is not None and self._accept("kias", "until"):
            until = self._position()
            limit = self._sentence_words(self._index + 1)
            name = limit[: limit.index("on")] if "on" in limit else []
            if (
                self._peek("crossing")
                and name
                and crossed[: len(name) + 1] == [*name, "at"]
            ):
                self._index += len(name) + 1
                self._expect("on", "course")
                speed = SpeedRestriction(kias, self._slice_from(until))
                self._expect(".")
                return dataclasses.replace(group, speed=speed)
        self._index = start
        return group

    def _runway_header(self) -> tuple[str, ...]:
        """runway-header := ("Rwy" | "Rwys" | "Sea Lane" | "Sea Lanes") runway
                            ("," runway)* ("," | ":" | ↓)
                          | helipad

        ↓: the header also ends, unconsumed, at a climb printed without the
        comma before it ("Rwys 20C, 20R climb heading 201°"). A sea lane goes
        by NASR's id for it, its number marked for water: "Sea Lane 14" names
        ``14W``.
        """
        if self._peek_helipad():
            return (self._helipad(),)
        suffix = SEA_LANE_SUFFIX if self._accept_sea_lane() else ""
        if not suffix and not self._accept_any("rwy", "rwys"):
            raise self._unmatched()
        runways = [*self._runway()]
        while not self._accept(":"):
            if self._peek_any_of(HEADER_LEG_WORDS):
                break
            self._expect(",")
            if not self._peek_runway():
                break
            runways.extend(self._runway())
        return tuple(runway + suffix for runway in runways)

    def _accept_sea_lane(self) -> bool:
        return self._accept("sea", "lane") or self._accept("sea", "lanes")

    def _helipad(self) -> str:
        """helipad := ("Helipad" designator | name "Helipad") ("," | ":")
                      ["from center of helipad,"]

        The helipad goes by its name as printed, in capitals: "Helipad H1"
        names ``HELIPAD H1``, "East Helipad" ``EAST HELIPAD``. Every
        departure from a helipad sets out from its center.
        """
        name = f"{self._next().text} {self._next().text}".upper()
        self._expect_any(",", ":")
        if self._accept("from", "center", "of", "helipad"):
            self._expect(",")
        return name

    def _peek_runway(self) -> bool:
        token = self._token()
        return token is not None and bool(_RUNWAY.fullmatch(token.text))

    def _runway(self) -> list[str]:
        """runway := nn[LRC] ("/" [LRC])* | nn "/" nn
        e.g. ``2L/R`` → ``2L``, ``2R``; ``5/23`` → ``5``, ``23``

        The sides of a pair may be printed apart from the number: ``2 L/R``.
        Two numbers name both ends of one runway, so they must be 18 apart.
        """
        if not self._peek_runway():
            raise self._unmatched()
        number = self._next().text
        if number.isdigit() and self._peek_spaced_side():
            number += self._next().text
        if (reciprocal := self._reciprocal_end(number)) is not None:
            return [number, reciprocal]
        runways = [number]
        while self._peek_sibling_runway():
            self._index += 1
            runways.append(number.rstrip("LRC") + self._next().text)
        return runways

    def _reciprocal_end(self, number: str) -> str | None:
        """The other end after ``/`` in ``5/23``, consumed; else ``None``."""
        other = self._token(1)
        if not (
            number.isdigit()
            and self._peek("/")
            and other is not None
            and other.text.isdigit()
            and abs(int(other.text) - int(number)) == _RECIPROCAL_OFFSET
        ):
            return None
        self._index += 2
        return other.text

    def _peek_sibling_runway(self, offset: int = 0) -> bool:
        side = self._token(offset + 1)
        return (
            self._peek("/", offset=offset)
            and side is not None
            and side.text in _RUNWAY_SIDES
        )

    def _peek_spaced_side(self) -> bool:
        """``L/R`` printed apart from its runway number, as in ``35 L/R``."""
        side = self._token()
        return (
            side is not None
            and side.text in _RUNWAY_SIDES
            and self._peek_sibling_runway(1)
        )

    def _not_available(self) -> bool:
        """not-available := [departure-word] "NA" ["-" na-reason] "."

        na-reason := "Obstacles" | "ATC" | "Terrain" | "Environmental"
        """
        start = self._index
        self._accept_any(*_DEPARTURE_WORDS)
        if self._accept("na", ".") or any(
            self._accept("na", "-", reason, ".") for reason in _NA_REASONS
        ):
            return True
        self._index = start
        return False

    def _departs_without_route(self) -> bool:
        """unrouted := turn-not-available | diverse-na
                     | "diverse" departure-word ("authorized" | "auth") "."
                     | "diverse" departure-word "procedures NA at night."
                     | minimums-only

        turn-not-available := ("left" | "right") ("turn" | "turns")
                              "on departure NA."

        A runway restricted only in which way it may turn, or whose diverse
        departure is on any heading or none (a charted DP the text does not
        name), departs with no route to draw. It is read only when nothing
        else in the section routes it: see `_require_sole_reading`.
        """
        return (
            self._turn_not_available()
            or self._diverse_departures_na()
            or self._accept_diverse("authorized", ".")
            or self._accept_diverse("auth", ".")
            or self._accept_diverse("procedures", "na", "at", "night", ".")
            or self._minimums_only()
        )

    def _minimums_only(self) -> bool:
        """minimums-only := (standard-climb ["or" minimums]
                            | minimums "or" standard-climb) "." [later-takeoff]

        standard-climb := "std" with-gradient

        A runway whose procedure is only its takeoff minimums ("Rwy 14, std
        with a min. climb gradient of 280 ft/NM to 3800.") departs on any
        heading, with no route to draw.
        """
        start = self._index
        try:
            if self._peek_integer() and self._peek("-", offset=1):
                self._minimums()
                self._expect("or")
                self._standard_climb()
            elif self._peek("std", "with"):
                self._standard_climb()
                if self._accept("or"):
                    self._minimums()
            else:
                return False
            self._expect(".")
            self._later_takeoff()
        except ParseError:
            self._index = start
            return False
        return True

    def _standard_climb(self) -> None:
        self._expect("std")
        self._with_gradient()

    def _minimums(self) -> None:
        """minimums := nnn "-" n [n "/" n], a ceiling and visibility such as
        ``300-1 1/2``."""
        self._integer()
        self._expect("-")
        self._integer()
        if self._peek_integer() and self._peek("/", offset=1):
            self._integer()
            self._expect("/")
            self._integer()

    def _later_takeoff(self) -> None:
        """later-takeoff := "Alternatively, with std takeoff mins and" ["a"] "std"
        nnn "ft/NM climb gradient" [","] "takeoff must occur no later than"
        nnnn "prior to DER."

        Where the takeoff run must end for a standard climb, which changes
        nothing drawn."""
        if not self._accept("alternatively", ","):
            return
        self._expect("with", "std", "takeoff", "mins", "and")
        self._accept("a")
        self._expect("std")
        self._integer()
        self._expect("ft", "/", "nm", "climb", "gradient")
        self._accept(",")
        self._expect("takeoff", "must", "occur", "no", "later", "than")
        self._integer()
        self._expect("prior", "to", "der", ".")

    def _turn_not_available(self) -> bool:
        start = self._index
        if (
            self._accept_any("left", "right")
            and self._accept_any("turn", "turns")
            and self._accept("on", "departure", "na", ".")
        ):
            return True
        self._index = start
        return False

    def _accept_diverse(self, *words: str) -> bool:
        """Consume "diverse departure" or "diverse departures" and `words`."""
        return any(
            self._accept("diverse", departure, *words) for departure in _DEPARTURE_WORDS
        )

    def _diverse_departures_na(self) -> bool:
        """diverse-na := "diverse" departure-word "NA" ("." [use-published]
        | "," use-published)"""
        if not self._accept_diverse("na"):
            return False
        if self._accept(","):
            self._use_published_departure()
            return True
        self._expect(".")
        if self._peek("use", "published") or self._peek("use", "radar"):
            self._use_published_departure()
        return True

    def _use_published_departure(self) -> None:
        """use-published := "use" ["RADAR vectors or"] "published departure"
        ["procedure" | "procedures"] ["(DP)"] ["for obstacle avoidance"] "."

        A charted DP the text does not name, flown instead of a diverse
        departure.
        """
        self._expect("use")
        self._accept("radar", "vectors", "or")
        self._expect("published", "departure")
        self._accept_any("procedure", "procedures")
        self._accept("(", "dp", ")")
        self._accept("for", "obstacle", "avoidance")
        self._expect(".")

    def _diverse_range(self) -> HeadingRange | None:
        """diverse-range := "diverse" departure-word ["authorized"] ["only"]
        ["from" | "between"] diverse-sector [climb-gradient] "."
        [standard-climb "."]

        The headings a diverse departure may turn to ("diverse departures
        authorized 300° to 120° CW"), flown as a heading range. ``None`` when
        the text names no headings. The climb gradient to hold on them, given
        in the sentence or the one after, changes nothing drawn.
        """
        start = self._index
        if not self._accept_diverse():
            return None
        self._accept("authorized")
        self._accept("only")
        self._accept_any("from", "between")
        if not self._peek_integer():
            self._index = start
            return None
        sector = self._diverse_sector()
        self._accept_climb_gradient()
        self._expect(".")
        if self._peek("std", "with"):
            self._standard_climb()
            self._expect(".")
        return HeadingRange((sector,))

    def _diverse_sector(self) -> HeadingSector:
        """diverse-sector := sector | nnn ["°"] ("to" | "through") nnn ["°"]
        ("CW" | "CCW")

        A sector printed with no sweep sense ("140° to 290°") could run either
        way round, so it is refused.
        """
        start = self._index
        first = self._compass_heading()
        if not self._accept_any("to", "through"):
            self._index = start
            return self._sector()
        last = self._compass_heading()
        if self._accept("cw"):
            return HeadingSector(first, last, clockwise=True)
        if self._accept("ccw"):
            return HeadingSector(first, last, clockwise=False)
        raise self._error("heading sector without CW or CCW")

    def _first_legs(self, runways: tuple[str, ...]) -> tuple[Leg, ...]:
        """[diverse-lead-in] legs

        diverse-lead-in := "diverse" departure-word "authorized" ","

        A lead-in bounds a diverse departure by the heading range the legs
        climb within ("diverse departure authorized, climb on heading between
        080° CW to 259° from DER"), so the legs must include one.
        """
        start = self._index
        if not self._accept_diverse("authorized", ","):
            return self._flown_legs()
        legs = self._flown_legs()
        if not _has_heading_range(RunwayGroup(runways, legs)):
            self._index = start
            raise self._error("diverse departure beside a route")
        return legs

    def _equipment_note(self) -> None:
        """equipment := "DME required" ("," | "."), which changes nothing drawn."""
        if self._accept("dme", "required"):
            self._expect_any(",", ".")

    def _no_departure(self) -> bool:
        """no-departure := (not-available | "diverse" departure-word
        "authorized all runways.") ↓

        ↓: the sentence is the whole section, so no runway has a route. Beside
        any other text it is left unread, withholding the routes it may modify.
        """
        start = self._index
        if (
            self._not_available()
            or self._accept_diverse("authorized", "all", "runways", ".")
        ) and self._at_end():
            return True
        self._index = start
        return False

    def _statement(self) -> bool:
        """statement := "DME required." | diverse-na | advisory | remain-within

        A sentence naming no runway that changes nothing drawn: an equipment
        requirement, that no runway has a diverse departure (only the routes
        the runway groups give may be flown), or an advisory.
        """
        return (
            self._accept("dme", "required", ".")
            or self._diverse_departures_na()
            or self._advisory(self._statement_runways())
            or self._remain_within()
        )

    def _statement_runways(self) -> tuple[str, ...]:
        """The runways of the header a sentence here is written under: none
        for one on a line of its own, which concerns every departure."""
        if self._index == 0 or self._starts_line() or not self._header_runways:
            return ()
        return self._header_runways

    def _advisory(self, runways: tuple[str, ...]) -> bool:
        """advisory := uncontrolled-airspace | vcoa-na-at-night | tacan-only
                     | notify-pilots | radar-required

        One of a closed list of whole sentences, each changing no route: kept
        for `runways`. Whether there was one.
        """
        start = self._index
        rules = (
            (self._uncontrolled_airspace, AdvisoryKind.UNCONTROLLED_AIRSPACE),
            (self._vcoa_na_at_night, AdvisoryKind.VCOA_NA_AT_NIGHT),
            (self._tacan_only, AdvisoryKind.NA_FOR_TACAN_ONLY),
            (self._notify_pilots, AdvisoryKind.NOTIFY_ATC),
            (self._radar_required, AdvisoryKind.RADAR_REQUIRED),
        )
        kind = next((kind for rule, kind in rules if rule()), None)
        if kind is not None:
            self._keep_advisory(kind, runways, start)
        return kind is not None

    def _keep_advisory(
        self, kind: AdvisoryKind, runways: tuple[str, ...], start: int
    ) -> None:
        text = self._slice_from(self._tokens[start].start)
        self.advisories.append(Advisory(kind, runways, text))

    def _uncontrolled_airspace(self) -> bool:
        """uncontrolled-airspace := "CAUTION: Uncontrolled airspace below" nnnn
        "AGL within" n "NM of" airport-name "." """
        if not self._accept("caution", ":", "uncontrolled", "airspace", "below"):
            return False
        self._integer()
        self._expect("agl", "within")
        self._number()
        self._expect("nm", "of")
        self._airport_name()
        self._expect(".")
        return True

    def _vcoa_na_at_night(self) -> bool:
        """vcoa-na-at-night := ["NOTE:"] "VCOA NA at night." """
        start = self._index
        self._accept("note", ":")
        if self._accept("vcoa", "na", "at", "night", "."):
            return True
        self._index = start
        return False

    def _tacan_only(self) -> bool:
        """tacan-only := "Procedure NA for TACAN-only equipped aircraft." """
        return self._accept(
            "procedure", "na", "for", "tacan", "-", "only", "equipped", "aircraft", "."
        )

    def _notify_pilots(self) -> bool:
        """notify-pilots := "Pilots shall notify" facility ("or" facility)*
        "prior to flying this departure procedure."
        | "NOTE: Aircrews must notify ATC prior to executing this VCOA
        procedure."

        facility := Capitalized-word+, e.g. "SAF Air Traffic Control Tower".
        """
        if self._accept(
            *("note", ":", "aircrews", "must", "notify", "atc", "prior", "to"),
            *("executing", "this", "vcoa", "procedure", "."),
        ):
            return True
        if not self._accept("pilots", "shall", "notify"):
            return False
        self._facility()
        while self._accept("or"):
            self._facility()
        self._expect("prior", "to", "flying", "this", "departure", "procedure", ".")
        return True

    def _facility(self) -> None:
        start = self._index
        while (
            (token := self._token()) is not None
            and token.text[0].isupper()
            and token.lower != "or"
        ):
            self._index += 1
        if self._index == start:
            raise self._unmatched()

    def _radar_required(self) -> bool:
        """radar-required := "(RADAR required)." closing a route's sentence."""
        return (
            self._index > 0
            and not self._follows_period()
            and self._accept(*RADAR_REQUIRED, ".")
        )

    def _remain_within(self) -> bool:
        """The remain-within sentence after a visual climb written into the
        departure procedure."""
        return (
            bool(self._inline_vcoa)
            and self._follows_visual_climb()
            and self._remain_within_of(self._inline_vcoa[-1])
        )

    def _remain_within_of(self, climb: VcoaGroup) -> bool:
        """remain-within := "Remain within" n "NM of" airport-name "during climb
        in visual conditions.", straight after a visual climb over the airport
        and on its line: kept as an advisory for its runways. The visual climb
        is drawn around the airport whatever the distance."""
        if (
            not self._peek("remain", "within")
            or self._starts_line()
            or climb.cross is not None
        ):
            return False
        start = self._index
        self._expect("remain", "within")
        self._number()
        self._expect("nm", "of")
        self._airport_name()
        self._expect("during", *VISUAL_CLIMB[1:], ".")
        self._keep_advisory(AdvisoryKind.VCOA_REMAIN_WITHIN, climb.runways, start)
        return True

    def _restriction(self, runways: tuple[str, ...]) -> None:
        """restriction := [departure-word] "NA" ("at night" | "when"
        restricted-area "active") ".", after a runway header

        When the runways' departure is not available, kept as an advisory for
        them: the route or visual climb after it is still theirs, so they are
        not taken as given no route. One followed by nothing for them is
        refused.
        """
        start = self._index
        self._accept_any(*_DEPARTURE_WORDS)
        if self._accept("na", "at", "night", "."):
            kind = AdvisoryKind.NA_AT_NIGHT
        elif (
            self._accept("na", "when")
            and self._restricted_area()
            and self._accept("active", ".")
        ):
            kind = AdvisoryKind.NA_WHEN_RESTRICTED_AREA_ACTIVE
        else:
            self._index = start
            return
        if self._at_end() or self._peek_runway_header_line():
            raise ParseError(
                "runway restriction without a route",
                self._slice_from(self._tokens[start].start),
                self._tokens[start].start,
            )
        self._keep_advisory(kind, runways, start)

    def _starts_shared_tail(self) -> bool:
        return (
            self._peek("...")
            or self._peek("all", "aircraft")
            or self._peek_tail_after_thence()
        )

    def _peek_tail_after_thence(self) -> bool:
        """Whether the tail's legs follow the last runway group's "thence..."
        directly, with no ellipsis of their own: "thence...continue climb in
        ...", "thence...⏎Aircraft departing LAA R-048 CW R-118 climb on
        course." Before a later runway header they follow some other
        group's."""
        return (
            self._index > 0
            and self._tokens[self._index - 1].text == "..."
            and (self._peek_any_of(CONTINUATION_WORDS) or self._peek_sector_branch())
            and not self._later_runway_header()
        )

    def _shared_tail(self, groups: list[RunwayGroup]) -> tuple[tuple[Leg, ...], bool]:
        """shared-tail := ("..." ["thence"] [all-aircraft] | all-aircraft | ↓)
                       legs [tail-vcoa] advisory*

        all-aircraft := "All aircraft" ["," | ":"]

        ↓: the legs follow the last group's "thence ..." directly.

        "All aircraft departing" opens a sector branch, the tail's first leg,
        for all aircraft.

        tail-vcoa := "Or" inline-vcoa, a sentence of its own straight after
        tail legs that end on course ("... before proceeding on course. Or for
        climb in visual conditions cross ..."). It is read only when every
        runway group drawing a route continues into the tail, and is for
        those runways. Returns the tail and whether it names "all aircraft",
        which every flown runway group then continues into.
        """
        after_thence = self._peek_tail_after_thence()
        if (self._peek("...") or after_thence) and not _all_flown_end_with_thence(
            groups
        ):
            raise self._error('"..." without a preceding "thence"')
        dotted = self._accept("...") or after_thence
        if dotted:
            self._accept("thence")
        for_all = self._peek("all", "aircraft")
        if for_all and not self._peek_sector_branch():
            self._expect("all", "aircraft")
            self._accept_any(",", ":")
        elif not for_all and not dotted:
            raise self._unmatched()
        if dotted and not for_all and self._peek("to") and self._peek_navaid(1):
            self._end_entering_radials(groups)
        continuing = list(map(_continued_to_tail, groups)) if for_all else groups
        entering = [group for group in continuing if _ends_with_thence(group.legs)]
        self._last_fix = self._tail_entry = _common_end_fix(entering)
        legs = self._legs([self._leg()])
        self._require_announced_holds(legs)
        ends_on_speed = False
        while self._peek_continuation() or self._peek_speed_sentence():
            if ends_on_speed := self._peek_speed_sentence():
                legs = self._with_speed_sentence(legs)
            else:
                legs = self._continuation(legs)
        if not ends_on_speed and self._peek_tail_vcoa(legs, continuing):
            self._expect("or")
            self._tail_vcoa = self._inline_visual_climb(
                self._with_visual_climb_minimum(_runways_of(entering))
            )
        while self._advisory(()):
            pass
        return legs, for_all

    def _with_visual_climb_minimum(self, runways: tuple[str, ...]) -> tuple[str, ...]:
        """Those of `runways` the takeoff minimums give a visual-climb minimum,
        when they give one to any of them; else all of `runways`, which
        `_vcoa_with_minimums` refuses when the minimums give one elsewhere."""
        allowed = self._visual_climb_runways
        return tuple(runway for runway in runways if runway in allowed) or runways

    def _end_entering_radials(self, groups: list[RunwayGroup]) -> None:
        """radial-end-in-tail := "to" target ("," | ";")

        A tail opening with a radial's terminator ("...intercept CVV VOR/DME
        R-022 thence...⏎...to CVV VOR/DME, climb in holding pattern ...")
        ends the radial every route entering it flies, read only when each
        ends on a radial of that navaid with no terminator of its own.
        """
        start = self._index
        self._expect("to")
        target = self._target()
        for index, group in enumerate(groups):
            if not _ends_with_thence(group.legs):
                continue
            last = group.legs[-2] if len(group.legs) > 1 else None
            turned = last.then if isinstance(last, ClimbingTurn) else last
            if not (
                isinstance(turned, Radial | HeadingAndRadial)
                and turned.until is None
                and turned.navaid.ident == target.ident
            ):
                self._index = start
                raise self._error("tail opens with a terminator for no radial")
            until = AtFix(target)
            ended = dataclasses.replace(
                turned,
                until=until,
                outbound=self._outbound(turned.outbound, turned.navaid, until),
            )
            if isinstance(last, ClimbingTurn):
                ended = dataclasses.replace(last, then=ended)
            groups[index] = dataclasses.replace(
                group, legs=(*group.legs[:-2], ended, group.legs[-1])
            )
        self._expect_any(",", ";")

    def _peek_tail_vcoa(
        self, tail: tuple[Leg, ...], continuing: list[RunwayGroup]
    ) -> bool:
        return (
            self._follows_period()
            and ends_on_course(tail)
            and self._peek("or", *VISUAL_CLIMB)
            and _every_route_enters_tail(continuing)
        )

    def _require_tail_for_thence(
        self, groups: list[RunwayGroup], shared_tail: tuple[Leg, ...] | None
    ) -> None:
        if shared_tail is not None and _ends_with_thence(shared_tail):
            raise ParseError('"thence" inside the shared tail', "", len(self._text))
        if shared_tail is None and any(_ends_with_thence(g.legs) for g in groups):
            raise ParseError('"thence" without a shared tail', "", len(self._text))

    # --- VCOA --------------------------------------------------------------

    def vcoa(self) -> tuple[VcoaGroup, ...]:
        """vcoa := (vcoa-group continuation* [remain-within] [speed-sentence]
        | advisory)+

        A sentence going on with a group's route ("... to DSD VORTAC.
        Continue climb in DSD holding pattern ...") belongs to that group
        when it is the section's first or another runway header follows;
        after the last of several groups it could mean any of them, so it
        is left unread.
        """
        if self._at_end():
            raise ParseError("empty VCOA")
        self._vcoa_section = True
        groups = []
        while not self._at_end():
            if self._advisory(self._statement_runways()):
                continue
            group = self._vcoa_group()
            self._header_runways = group.runways
            while self._peek_continuation() and (
                not groups or self._later_runway_header()
            ):
                group = self._continued_vcoa(group)
            self._remain_within_of(group)
            groups.append(self._with_speed_limit(group, first=not groups))
        return tuple(groups)

    def _continued_vcoa(self, group: VcoaGroup) -> VcoaGroup:
        return dataclasses.replace(
            group, then=self._with_written_tail(self._continuation(group.then))
        )

    def _with_written_tail(self, legs: tuple[Leg, ...]) -> tuple[Leg, ...]:
        """written-tail := "..." ["thence"] legs

        The VCOA section's visual climb continued through the tail it writes
        out after its "thence..." ("..., thence...⏎...on RZS R-185 to GOLET
        INT."). Without one, the legs end in "thence" for the departure
        procedure's shared tail (`_join_vcoa_section_to_tail`)."""
        if not (self._vcoa_section and _ends_with_thence(legs) and self._peek("...")):
            return legs
        self._expect("...")
        self._accept("thence")
        self._last_fix = end_fix(legs[-2]) if len(legs) > 1 else None
        return (*legs[:-1], *self._legs([self._leg()]))

    def _vcoa_group(self, runways: tuple[str, ...] | None = None) -> VcoaGroup:
        """vcoa-group := [vcoa-runways] [visual-climb-minimums] [atc-approval]
                         [vcoa-runways]
                         (visual-climb | inline-vcoa | "cross" crossing)
                         [notify-atc]

        visual-climb-minimums := "for climb in visual conditions" minimums "."

        ``runways`` is the runway header already read, if any. The approval
        changes nothing drawn, so a group may leave it out ("Rwy 12, for climb
        in visual conditions, cross ...") or print it before its runways
        ("Obtain ATC approval for VCOA when requesting IFR clearance.⏎Rwys 2,
        14, climb in visual conditions to cross ..."). Under the VCOA section's
        title, "Cross ... at or above ..." alone is a visual climb.
        """
        if runways is None:
            runways = self._vcoa_runways()
        self._visual_climb_minimums()
        approved = self._atc_approval()
        if approved and not runways and self._peek_vcoa_runways():
            runways = self._vcoa_runways()
        if self._peek(*VISUAL_CLIMB):
            group = self._inline_visual_climb(runways)
        elif self._vcoa_section and self._accept("cross"):
            group = self._crossing(runways)
            self._notify_atc()
        else:
            group = self._visual_climb(runways)
            self._notify_atc()
        return group

    def _visual_climb_minimums(self) -> None:
        if self._peek(*VISUAL_CLIMB) and self._peek_integer(len(VISUAL_CLIMB)):
            self._expect(*VISUAL_CLIMB)
            self._minimums()
            self._expect(".")

    def _with_speed_limit(self, group: VcoaGroup, *, first: bool) -> VcoaGroup:
        """speed-sentence := speed "." | "(" speed ")" "."

        The VCOA section's visual climb with the speed limit the sentence
        after it puts on it ("Do not exceed 180 KIAS until reaching 1800
        MSL.") when it is the section's first or another runway header
        follows; after the last of several the sentence could mean any of
        them, so the section is left unread.
        """
        if not self._peek_speed_sentence():
            return group
        if not first and not self._later_runway_header():
            raise self._error("speed limit after several visual climbs")
        if group.speed is not None:
            raise self._error("two speed limits on a visual climb")
        speed, _ = self._speed_sentence()
        return dataclasses.replace(group, speed=speed)

    def _peek_vcoa_runways(self) -> bool:
        return (
            any(self._peek(*words) for words in (("rwy",), ("rwys",), *_ALL_RUNWAYS))
            or self._peek_lane_or_pad()
        )

    def _vcoa_runways(self) -> tuple[str, ...]:
        """vcoa-runways := runway-header | "All" ("Rwys" | "runways" | "Sea
        Lanes") ("," | ":")

        An empty tuple means every runway.
        """
        if self._peek("rwy") or self._peek("rwys") or self._peek_lane_or_pad():
            return self._runway_header()
        if self._accept_all_runways():
            self._expect_any(",", ":")
        return ()

    def _peek_all_runways(self) -> bool:
        return any(self._peek(*words) for words in _ALL_RUNWAYS)

    def _accept_all_runways(self) -> bool:
        return any(self._accept(*words) for words in _ALL_RUNWAYS)

    def _atc_approval(self) -> bool:
        """atc-approval := "obtain ATC approval for" ("VCOA" | "climb in visual
        conditions") "when requesting IFR clearance" ("." | ":" | ","),
        whether there is one."""
        if not self._accept("obtain", "atc", "approval", "for"):
            return False
        if not self._accept("vcoa"):
            self._expect(*VISUAL_CLIMB[1:])
        self._expect("when", "requesting", "ifr", "clearance")
        self._expect_any(".", ":", ",")
        return True

    def _visual_climb(self, runways: tuple[str, ...]) -> VcoaGroup:
        """visual-climb := [equipment] "climb in visual conditions" [","] "to"
        ["cross"] crossing"""
        self._equipment_note()
        self._expect("climb", "in", "visual", "conditions")
        self._accept(",")
        self._expect("to")
        self._accept("cross")
        return self._crossing(runways)

    def _crossing(self, runways: tuple[str, ...]) -> VcoaGroup:
        """crossing := (FIX | airport-name) [bound | heading] ["at"] "or above"
        nnnn ["MSL"] (crossing-heading legs | legs) [speed "."]

        "at" is sometimes left out ("cross Telluride RGNL airport westbound or
        above 14300"). Legs may end in "thence ..." and continue into a tail.
        They set out from the fix or navaid crossed, if the text names one. A
        speed limit after legs that fly nothing ("cross Rangeley Lake
        airport at or above 4000 before proceeding on course, do not exceed
        210 KIAS until leaving 4000.") limits the visual climb itself.
        """
        cross = self._vcoa_crossing()
        bound = self._bound()
        heading = self._heading() if bound is None and self._peek_heading() else None
        self._accept("at")
        self._expect("or", "above")
        feet = self._integer()
        self._accept("msl")
        self._last_fix = cross
        first = [] if heading is None else [self._crossing_heading(heading)]
        legs = self._with_written_tail(self._legs(first))
        speed = None
        if not self._follows_period() and self._peek_speed_restriction():
            speed = self._speed_restriction()
            self._expect(".")
        return VcoaGroup(runways, cross, feet, legs, bound, speed)

    def _crossing_heading(self, heading: int) -> HeadingAndRadial:
        """crossing-heading := heading, before "at or above", then "to"
        ("intercept" | "join") radial-course [until]: the heading flown over
        the crossing to the radial ("cross Dean Meml airport heading 353° at
        or above 1500 to intercept MPV VOR/DME R-088 westbound to 4700")."""
        self._expect("to")
        self._expect_any("intercept", "join")
        return self._heading_and_radial(heading)

    def _vcoa_crossing(self) -> NavaidRef | FixRef | None:
        """crossing := FIX | navaid | airport-name — ``None`` means the
        departure airport. A navaid is named by its type ("cross BKE VOR/DME
        at or above 6900"), which no airport name has."""
        token = self._token()
        if (
            token is not None
            and is_ident_word(token.text)
            and len(token.text) == FIX_LENGTH
            and (self._peek("at", offset=1) or self._peek_bound(offset=1))
        ):
            self._index += 1
            return FixRef(token.text)
        if self._peek_navaid() and self._peek_navaid_type(offset=1):
            return self._navaid()
        self._airport_name()
        return None

    def _airport_name(self) -> None:
        """airport-name := (Capitalized-word ["'s"] | "/" | "(" | ")" | "-")+
                           [n] ["airport" | "seaplane base"]

        The name has at least one mixed-case word and no navaid type, so a
        navaid or fix is never mistaken for the airport. A lowercase "at",
        "du", "or" or "and" joins a capitalized word to a mixed-case one or
        an initial ("Augusta Rgnl at Bush Fld", "Troy Muni at N Kenneth
        Campbell Fld"), never to an all-caps fix ("Smith Fld or JAWBN"), or
        joins hyphens
        ("Harriman-and-West");
        a word may be possessive ("Eagle's Nest"). The first word may be
        printed in lowercase ("coastal Carolina Rgnl airport"), and the last
        word before "at or above" may be a number ("Palmdale Rgnl/USAF Plant
        42"). The name ends before "at or" and before a direction such as
        "southeast bound".
        """
        start = self._index
        while not self._peek("at", "or") and not self._peek_bound():
            if self._peek("'", "s") and self._index > start:
                self._index += 2
                continue
            if not (
                self._is_airport_name_token(self._token())
                or self._peek_name_connector()
                or self._peek_lowercase_name_start(start)
                or self._peek_name_number(start)
            ):
                break
            self._index += 1
        name = self._tokens[start : self._index]
        if not any(token.text[1:].islower() for token in name):
            self._index = start
            raise self._unmatched()
        self._accept("seaplane", "base")

    def _peek_lowercase_name_start(self, start: int) -> bool:
        token, following = self._token(), self._token(1)
        return (
            self._index == start
            and token is not None
            and token.text.isalpha()
            and token.text.islower()
            and following is not None
            and _is_name_word(following.text)
        )

    def _peek_name_number(self, start: int) -> bool:
        return (
            self._index > start
            and self._peek_integer()
            and self._peek("at", "or", "above", offset=1)
        )

    def _peek_name_connector(self) -> bool:
        token, following = self._token(), self._token(1)
        return (
            token is not None
            and token.text in _AIRPORT_NAME_CONNECTORS
            and following is not None
            and (_is_name_word(following.text) or following.text == "-")
        )

    @staticmethod
    def _is_airport_name_token(token: Token | None) -> bool:
        return token is not None and (
            (token.text[0].isupper() and token.lower not in NAVAID_TYPE_WORDS)
            or token.text in ("/", "(", ")", "-")
            or token.lower == "airport"
        )

    def _notify_atc(self) -> None:
        """notify-atc := "When executing" ["the"] "VCOA" [","] "notify ATC prior
        to departure." """
        if self._accept("when", "executing"):
            self._accept("the")
            self._expect("vcoa")
            self._accept(",")
            self._expect("notify", "atc", "prior", "to", "departure", ".")


def _joined_to_tail(
    vcoa: VcoaGroup,
    tail: tuple[Leg, ...] | None,
    entry: NavaidRef | FixRef | None,
    tail_error: ParseError | None = None,
) -> VcoaGroup:
    """`vcoa`, whose legs end in "thence", flown on through `tail`.

    The runways' routes enter the tail at `entry`, the fix they all reach
    before it, if they share one, and the tail may be written from there
    ("climb in holding pattern", with no fix of its own); so a visual climb
    must enter it there too. Raises `ParseError` without a tail (`tail_error`
    when it failed) or for a visual climb entering it elsewhere."""
    if tail is None:
        raise tail_error or ParseError('"thence" without a shared tail')
    if entry is not None:
        reached = end_fix(vcoa.then[-2]) if len(vcoa.then) > 1 else None
        if reached is None or reached.ident != entry.ident:
            raise ParseError("visual climb into the shared tail from another fix")
    return dataclasses.replace(vcoa, then=(*vcoa.then[:-1], *tail))


def _join_vcoa_section_to_tail(
    vcoa: tuple[VcoaGroup, ...], procedure: Procedure
) -> tuple[tuple[VcoaGroup, ...], list[Unparsed]]:
    """The VCOA section's visual climbs, each that ends in "thence" flown on
    through the departure procedure's shared tail, and those that cannot
    join it (`_joined_to_tail`)."""
    entering = [g for g in procedure.runway_groups if _ends_with_thence(g.legs)]
    entry = _common_end_fix(entering)
    joined, refused = [], []
    for group in vcoa:
        if not _ends_with_thence(group.then):
            joined.append(group)
            continue
        try:
            joined.append(_joined_to_tail(group, procedure.shared_tail, entry))
        except ParseError as error:
            refused.append(Unparsed(group.runways, error, vcoa=True))
    return tuple(joined), refused


def _all_flown_end_with_thence(groups: list[RunwayGroup]) -> bool:
    """Every runway group that flies a route (not an NA, charted-DP,
    heading-range or minimum-climb group) ends in "thence"."""
    flown = [group for group in groups if _flies_route(group)]
    return bool(flown) and all(_ends_with_thence(group.legs) for group in flown)


def _withholdable(group: RunwayGroup) -> bool:
    """Whether the group draws anything a later sentence could change."""
    return bool(group.legs) and not group.graphic


def _is_name_word(word: str) -> bool:
    """A mixed-case word or an initial: no fix or navaid ident."""
    return word[0].isupper() and (not word.isupper() or len(word) == 1)


def _flies_route(group: RunwayGroup) -> bool:
    return (
        _withholdable(group)
        and not _has_heading_range(group)
        and not group.climb_gradient_only
    )


def _takes_speed_limit(group: RunwayGroup) -> bool:
    """Whether the group flies a route or a heading range, either of which a
    speed limit sentence could apply to."""
    return _withholdable(group) and not group.climb_gradient_only


def _continued_to_tail(group: RunwayGroup) -> RunwayGroup:
    """A group flying a route that "all aircraft" continue from: it ends in
    "thence" whether or not the text said so."""
    if not _flies_route(group) or _ends_with_thence(group.legs):
        return group
    return dataclasses.replace(group, legs=(*group.legs, Thence()))


def _every_route_enters_tail(groups: list[RunwayGroup]) -> bool:
    """At least one runway group continues into the shared tail, and every
    group drawing a route (a heading range included) does."""
    drawn = [group for group in groups if _withholdable(group)]
    return bool(drawn) and all(_ends_with_thence(group.legs) for group in drawn)


def _runways_of(groups: list[RunwayGroup]) -> tuple[str, ...]:
    """Every runway the groups name, in order, each once."""
    return tuple(dict.fromkeys(runway for group in groups for runway in group.runways))


def _common_end_fix(groups: list[RunwayGroup]) -> NavaidRef | FixRef | None:
    """The fix every group reaches before "thence", if they all reach one."""
    ends = {
        end_fix(group.legs[-2]) if len(group.legs) > 1 else None for group in groups
    }
    return ends.pop() if len(ends) == 1 else None


def _require_routes_for_turns(
    groups: list[RunwayGroup], shared_tail: tuple[Leg, ...] | None
) -> None:
    """A turn with no route of its own must be its group's last leg before a
    shared tail whose first leg it turns onto."""
    for group in groups:
        legs = [leg for leg in group.legs if not isinstance(leg, Thence)]
        for index, leg in enumerate(legs):
            if isinstance(leg, ClimbingTurn) and leg.then is None:
                last = index == len(legs) - 1
                if not (last and shared_tail and _ends_with_thence(group.legs)):
                    raise ParseError("turn without a route", "", 0)


def _require_no_dp_for_every_runway(
    group: RunwayGroup, groups: list[RunwayGroup]
) -> None:
    """A runway route beside a charted DP that names no runway could be flown
    instead of the DP, or the DP instead of it ("Rwy 25, diverse departure
    authorized 120° to 330° CW. All Rwys, use NASWI TWO (OBSTACLE)
    DEPARTURE."), so it is refused."""
    if _withholdable(group) and any(
        other.graphic and not other.runways for other in groups
    ):
        raise ParseError("route beside a charted DP for every runway", "", 0)


def _require_no_route_beside_every_runway(
    group: RunwayGroup, groups: list[RunwayGroup]
) -> None:
    """A route for every runway beside another route could be flown from a
    runway the other names, instead of it or as well, so both are refused."""
    if _withholdable(group) and any(
        other is not group
        and _withholdable(other)
        and not (group.runways and other.runways)
        for other in groups
    ):
        raise ParseError("route for every runway beside another route", "", 0)


def _require_vcoa_runways_open(vcoa: VcoaGroup, groups: Iterable[RunwayGroup]) -> None:
    """A visual climb from a runway the section gives no route (NA, or with
    a turn it may not make) is refused, as is one for every runway beside
    such a runway, or any beside a section that gives no runway a route: the
    restriction may apply to it."""
    closed = [group.runways for group in groups if not group.legs]
    if any(
        not runways or not vcoa.runways or set(runways) & set(vcoa.runways)
        for runways in closed
    ):
        raise ParseError("visual climb from a runway with no route", "", 0)


def _turned_one_way(
    sectors: tuple[HeadingSector, ...], runways: tuple[str, ...], turn: Turn
) -> bool:
    """Whether every heading in the sectors is reached by turning `turn`, up
    to a half circle, from the heading each runway's number gives. A
    helipad has no number, so no heading is reached from it one way."""
    headings = [_number_heading(runway) for runway in runways]
    return all(
        heading is not None and _sector_on_turn_side(sector, heading, turn)
        for sector in sectors
        for heading in headings
    )


def _number_heading(runway: str) -> int | None:
    """The heading a runway's or sea lane's number gives (``14W``: 140°), or
    ``None`` for a helipad."""
    number = _RUNWAY_NUMBER.match(runway)
    return int(number[0]) * 10 if number else None


def _sector_on_turn_side(
    sector: HeadingSector, runway_heading: int, turn: Turn
) -> bool:
    """Whether the sector is swept away from `runway_heading` in the turn's
    direction, nearest end first, within a half circle. A runway number
    rounds its heading to 10°, so the sector may begin a little behind it."""
    right = turn is Turn.RIGHT
    sweeps_turn_way = sector.clockwise == right
    near, far = (
        (sector.start, sector.end) if sweeps_turn_way else (sector.end, sector.start)
    )

    def offset(heading: int) -> int:
        away = heading - runway_heading if right else runway_heading - heading
        return (away + _RUNWAY_ROUNDING) % 360 - _RUNWAY_ROUNDING

    return offset(near) <= offset(far) <= 180 + _RUNWAY_ROUNDING


def _has_heading_range(group: RunwayGroup) -> bool:
    """Whether the group climbs within a heading range, which ends its route."""
    return any(
        isinstance(leg.then if isinstance(leg, ClimbingTurn) else leg, HeadingRange)
        for leg in group.legs
    )


def _range_sectors(groups: list[RunwayGroup]) -> tuple[HeadingSector, ...]:
    """The sectors of every heading range the groups climb within."""
    turned = (
        leg.then if isinstance(leg, ClimbingTurn) else leg
        for group in groups
        for leg in group.legs
    )
    return tuple(
        sector
        for leg in turned
        if isinstance(leg, HeadingRange)
        for sector in leg.sectors
    )


def _ends_with_thence(legs: tuple[Leg, ...]) -> bool:
    return bool(legs) and isinstance(legs[-1], Thence)


def _ends_in_turn_alternatives(groups: list[RunwayGroup]) -> bool:
    """Whether the last two groups are turn alternatives for the same runways."""
    return (
        len(groups) > 1
        and groups[-2].runways == groups[-1].runways
        and _turn_alternatives([groups[-2].legs, groups[-1].legs])
    )


def _turn_alternatives(routes: list[tuple[Leg, ...]]) -> bool:
    """Whether every route is one straight climb, the same but for its
    altitude, before turning a way that no other route turns."""
    if not all(len(route) == 2 and ends_on_course(route) for route in routes):
        return False
    courses = {_climb_course(climb) for climb, _ in routes}
    turns = {on_course.turn_restriction for _, on_course in routes}
    return (
        len(courses) == 1
        and None not in courses
        and len(turns) == len(routes)
        and None not in turns
    )


def _climb_course(leg: Leg) -> ClimbHeading | RunwayHeading | None:
    """A heading or runway-heading climb to an altitude, without the
    altitude; ``None`` for any other leg."""
    if isinstance(leg, ClimbHeading | RunwayHeading) and isinstance(
        leg.until, Altitude
    ):
        return dataclasses.replace(leg, until=None)
    return None
