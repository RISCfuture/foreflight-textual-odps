"""The leg grammar of DEPARTURE PROCEDURE and VCOA text: climbs, turns,
headings, radials, leg terminators, holds, and navaid or fix references.

`LegParser` has no "skip unknown words" rule; every rule either consumes its
phrase or raises `ParseError`.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping, Sequence
from typing import TypeGuard

from .procedure import (
    AirwayAlternatives,
    AirwayIntercept,
    AirwayLeg,
    AirwayMea,
    Altitude,
    AltitudeKind,
    AtFix,
    ClimbHeading,
    ClimbingTurn,
    ClimbInHold,
    Compass8,
    CrossAt,
    CrossRadial,
    Direct,
    Dme,
    EnrouteAltitude,
    FixRef,
    HeadingAndRadial,
    HeadingRange,
    HeadingSector,
    HoldSpec,
    Leg,
    MinimumClimb,
    NavaidRef,
    NavaidType,
    ProceedOnCourse,
    Radial,
    RadialSense,
    RunwayHeading,
    SectorBranch,
    SpeedRestriction,
    StraightAhead,
    Thence,
    Turn,
    Until,
)
from .tokens import NUMBER, ParseError, TokenStream, is_ident_word, phrase_signature

_MAX_IDENT_LENGTH = 4
INTERSECTION = "INT"
MAX_HEADING = 360
_MAX_DME_IDENT_LENGTH = 3
FIX_LENGTH = 5

COMPASS_WORDS = {
    "north": Compass8.N,
    "northeast": Compass8.NE,
    "east": Compass8.E,
    "southeast": Compass8.SE,
    "south": Compass8.S,
    "southwest": Compass8.SW,
    "west": Compass8.W,
    "northwest": Compass8.NW,
    **{point.value.lower(): point for point in Compass8},
}
_TURN_WORDS = {"left": Turn.LEFT, "right": Turn.RIGHT}
_TURN_ABBREVIATIONS = {"lt": Turn.LEFT, "rt": Turn.RIGHT}
# What may follow a turn that has no route of its own.
_ROUTE_ENDS = frozenset({",", ".", ";", "thence", "..."})
# What may follow an altitude printed before the route that climbs to it.
_ROUTE_LEADS = frozenset({"via", "on", "heading", "hdg"})
_LEG_SEPARATORS = frozenset({",", ";"})
# What leads from a climb that names no route into what is flown after it.
_SEQUENCE_WORDS = frozenset({"then", "thence", "..."})
# What may follow a runway header printed without its comma.
HEADER_LEG_WORDS = frozenset({"climb", "climbing"})
_HEADING_WORDS = frozenset({"heading", "hdg"})
# What follows "with a" in a climb gradient.
_GRADIENT_KINDS = frozenset({"min", "std"})
# What leads a leg printed without "climb": "then on SLI VORTAC R-210".
_ROUTE_PREPOSITIONS = frozenset({"on", "via"})
_INTERCEPT_WORDS = frozenset({"intercept", "join"})
_CLIMB_WORDS = frozenset({"climb", "climbing"})
# What a radial is flown by once intercepted: "intercept and track on ...".
_FLY_ON_WORDS = frozenset({"climb", "track", "proceed"})
# What names a magnetic track to or from a navaid: "054° bearing from ADK NDB".
_TRACK_WORDS = frozenset({"bearing", "course"})
# What follows a heading range's first heading: "316° CW 052°".
_SENSES = frozenset({"cw", "ccw", "clockwise", "counter"})
# A word of a navaid's name printed in mixed case: "Linden".
_NAME_WORD = re.compile(r"[A-Z][a-z]+")
# A helipad's designator: "C", "WHISKEY", "H1".
_DESIGNATOR = re.compile(r"[A-Z][A-Z0-9]*")
_NAVAID_TYPES = (
    (("vor", "/", "dme"), NavaidType.VOR_DME),
    (("vortac",), NavaidType.VORTAC),
    (("vor",), NavaidType.VOR),
    (("ndb", "/", "dme"), NavaidType.NDB_DME),
    (("ndb",), NavaidType.NDB),
    (("dme",), NavaidType.DME),
)
NAVAID_TYPE_WORDS = frozenset(words[0] for words, _ in _NAVAID_TYPES)
# Every word of a navaid type: "VOR", "/", "DME", ...
_NAVAID_WORDS = frozenset(word for words, _ in _NAVAID_TYPES for word in words)
VISUAL_CLIMB = ("for", "climb", "in", "visual", "conditions")
RADAR_REQUIRED = ("(", "radar", "required", ")")
# Leg words, printed in lowercase, that continue a sentence without a separator.
_UNSEPARATED_LEG_WORDS = frozenset({"climb", "climbing"})
ENROUTE_MINIMUMS = frozenset({"mea", "mca", "moca"})
CONTINUATION_WORDS = frozenset(
    {"climb", "climbing", "continue", "proceed", "direct", "cross"}
)
ENROUTE_LEADS = frozenset({"airway", "appropriate"})
_CROSSINGS = frozenset({"cross", "depart"})
_COMPASS_POINT_DEG = 45
_SIDE_TOLERANCE_DEG = 30
BOUND_WORDS = {
    f"{word}bound": point for word, point in COMPASS_WORDS.items() if len(word) > 2
}
_BOUND_TOLERANCE_DEG = 67.5
# An airway designator: "V23", "T261", or its letter apart from the number
# ("V-23").
_AIRWAY = re.compile(r"[VTJQ]\d+")
_AIRWAY_LETTERS = frozenset("VTJQ")
# Restricted areas carry four digits ("R-5311"), radials three ("R-072").
_RESTRICTED_AREA = re.compile(r"R-\d{4}")


class LegParser(TokenStream):
    """The leg grammar, one method per rule, each named after the phrase it accepts.

    ``known_navaids`` maps a navaid name to the reference that carried it
    with an ident elsewhere in the procedure.
    """

    def __init__(self, text: str, known_navaids: Mapping[str, NavaidRef] | None = None):
        super().__init__(text)
        self._known_navaids = known_navaids or {}
        self._last_fix: NavaidRef | FixRef | None = None
        # Holds announced before "thence" ("and hold, thence..."), each a fix
        # and any pattern printed with it, for the shared tail to fly.
        self._announced_holds: list[tuple[NavaidRef | FixRef, HoldSpec | None]] = []

    # --- Leg sequences -----------------------------------------------------

    def _legs(self, legs: list[Leg]) -> tuple[Leg, ...]:
        """legs := leg ((separator leg) | before | speed | and-hold
                   | fix-crossing | minimum-crossing | upon-reaching
                   | same-radial | fix-altitude)*
                   ("." | thence | ↓)

        ↓: the legs also end, unconsumed, where an inline VCOA alternative
        ("..., or for climb in visual conditions") begins, where "(RADAR
        required)." closes their sentence, and where the text ends right after
        a "before ..." clause that lacks its period. Tracks
        the fix each leg ends at, for a hold that names none; with no leg read
        yet, the one the caller has reached. A speed limit
        after "before proceeding on course" limits the last leg flown; with no
        leg flown before it, the legs end before the limit, which a visual
        climb puts on the climb itself.
        """
        if legs:
            self._last_fix = end_fix(legs[-1])
        while True:
            if legs and isinstance(legs[-1], SectorBranch):
                return tuple(legs)
            if self._peek_before() or (self._peek(",") and self._peek_before_at(1)):
                self._accept(",")
                self._append(legs, self._before())
                if self._at_end():
                    return tuple(legs)
            elif (
                (legs and self._peek_vcoa_alternative())
                or self._peek_range_alternative(legs)
                or self._accept(".")
                or self._accept_semicolon_before_header()
                or self._ends_on_course_unpunctuated(legs)
                or (legs and self._peek(*RADAR_REQUIRED, "."))
            ):
                return tuple(legs)
            elif self._thence():
                return (*legs, Thence())
            elif legs and self._peek_speed_restriction():
                if not any(map(_flown, legs)):
                    return tuple(legs)
                speed = self._speed_restriction()
                if isinstance(legs[-1], ProceedOnCourse):
                    legs[:] = self._with_last_flown_speed(tuple(legs), speed)
                else:
                    legs[-1] = self._with_speed(legs[-1], speed)
            elif legs and (self._peek("and", "hold") or self._peek("(", "hold")):
                if (held := self._and_hold()) is not None:
                    self._append(legs, held)
            elif legs and self._peek_fix_crossing():
                self._append(legs, self._fix_crossing())
            elif legs and self._peek_minimum_crossing(legs[-1]):
                self._append(legs, self._minimum_crossing(legs[-1]))
            elif legs and self._peek_upon_reaching():
                self._append(legs, self._upon_reaching(legs[-1]))
            elif legs and self._peek_same_radial(legs[-1]):
                legs[-1] = self._same_radial(legs[-1])
                self._last_fix = end_fix(legs[-1])
            elif legs and self._peek_fix_altitude(legs[-1]):
                self._append(legs, self._fix_altitude(legs[-1]))
            elif legs and self._peek_joined_radial(legs[-1]):
                legs[-1:] = self._joined_radial(legs[-1])
                self._last_fix = end_fix(legs[-1])
            elif legs and self._peek_continued_radial(legs[-1]):
                legs[-1] = self._continued_radial(legs[-1])
                self._last_fix = end_fix(legs[-1])
            else:
                self._leg_separator(legs)
                self._append(legs, self._next_leg(legs))

    def _accept_on_course(self) -> bool:
        """on-course := "proceed on course" [climb-altitude]
        | "on course" climb-altitude | "on assigned route"
        | "on assigned heading" | "for assigned route" | "as filed", a leg
        that leaves the procedure as "before proceeding on course" does:
        "..., then proceed on course.", "...; then on assigned route.", "...,
        then on course to assigned altitude.", "..., then as filed.". ATC
        assigns the route or heading from there."""
        if self._peek_bearing_course(2):
            return False
        if self._accept("proceed", "on", "course"):
            self._accept_climb_altitude()
            return True
        if self._peek("on", "course") and self._peek_climb_altitude(2):
            self._expect("on", "course")
            self._accept_climb_altitude()
            return True
        return any(
            self._accept(*words)
            for words in (
                ("on", "assigned", "route"),
                ("on", "assigned", "heading"),
                ("for", "assigned", "route"),
                ("as", "filed"),
            )
        )

    def _peek_climb_altitude(self, offset: int = 0) -> bool:
        return self._peek("to", "assigned", "altitude", offset=offset) or (
            self._peek("to", offset=offset) and self._peek_enroute(offset + 1)
        )

    def _accept_climb_altitude(self) -> None:
        """climb-altitude := "to" ("assigned altitude" | enroute), the altitude
        a climb on course goes on to, which changes nothing drawn: "to
        assigned altitude", "to MEA or assigned altitude"."""
        if not self._peek_climb_altitude():
            return
        start = self._position()
        self._expect("to")
        if self._accept("assigned", "altitude"):
            return
        self._enroute(AltitudeKind.TO, start)

    def _ends_on_course_unpunctuated(self, legs: list[Leg]) -> bool:
        """A route that goes on course may omit its period where the text ends
        ("... before turning left") or a runway header opens the next line
        ("... on course⏎Rwy 26, climb ..."); a route ending anywhere else is
        not taken as whole without one."""
        return ends_on_course(legs) and (
            self._at_end() or self._peek_runway_header_line()
        )

    def _accept_semicolon_before_header(self) -> bool:
        """A semicolon that ends a runway's text where the next line opens
        another runway's: "Rwy 2, climbing left turn;⏎Rwy 12, ..."."""
        if not self._peek(";"):
            return False
        self._index += 1
        if self._peek_runway_header_line():
            return True
        self._index -= 1
        return False

    def _peek_runway_header_line(self) -> bool:
        token, runway = self._token(), self._token(1)
        return (
            token is not None
            and runway is not None
            and (
                (token.lower in ("rwy", "rwys") and runway.text[0].isdigit())
                or self._peek_lane_or_pad()
            )
            and "\n" in self._text[self._tokens[self._index - 1].end : token.start]
        )

    def _peek_lane_or_pad(self, offset: int = 0) -> bool:
        """A header naming a sea lane ("Sea Lane 14,") or a helipad ("Helipad
        C,", "East Helipad,") where others name a runway."""
        return self._peek_sea_lane(offset) or self._peek_helipad(offset)

    def _peek_sea_lane(self, offset: int = 0) -> bool:
        number = self._token(offset + 2)
        return (
            any(self._peek("sea", lane, offset=offset) for lane in ("lane", "lanes"))
            and number is not None
            and number.text[0].isdigit()
        )

    def _peek_helipad(self, offset: int = 0) -> bool:
        first, second = self._token(offset), self._token(offset + 1)
        return (
            first is not None
            and second is not None
            and any(self._peek(mark, offset=offset + 2) for mark in (",", ":"))
            and (
                (first.lower == "helipad" and bool(_DESIGNATOR.fullmatch(second.text)))
                or (
                    bool(_NAME_WORD.fullmatch(first.text)) and second.lower == "helipad"
                )
            )
        )

    def _append(self, legs: list[Leg], leg: Leg) -> None:
        legs.append(leg)
        self._last_fix = end_fix(leg)

    def _peek_thence(self) -> bool:
        lead = 1 if self._peek(",") or self._peek(";") else 0
        return (
            self._peek("thence", offset=lead) and not self._peek_inline_thence(lead)
        ) or self._peek("...", offset=lead)

    def _peek_inline_thence(self, offset: int = 0) -> bool:
        """``thence via SEA R-230 ...``: "thence" with no ellipsis, the next
        leg on the same line."""
        thence, following = self._token(offset), self._token(offset + 1)
        return (
            thence is not None
            and thence.lower == "thence"
            and following is not None
            and following.text != "..."
            and "\n" not in self._text[thence.end : following.start]
        )

    def _require_announced_holds(self, tail: tuple[Leg, ...]) -> None:
        """Refuse a shared tail that does not open with the climb in hold the
        routes announced before their "thence" ("and hold, thence..."): at
        the same fix, in the same pattern where both print one."""
        if not self._announced_holds:
            return
        first = tail[0] if tail else None
        if not isinstance(first, ClimbInHold) or any(
            not _same_facility(fix, first.fix)
            or (None not in (hold, first.hold) and hold != first.hold)
            for fix, hold in self._announced_holds
        ):
            raise self._error("announced hold not flown in the shared tail")

    def _thence(self) -> bool:
        """thence := ["," | ";"] "thence" "..." | ["," | ";"] "..."

        An ellipsis alone ("to 7000...") also leads into the shared tail.
        "Thence" with no ellipsis is a separator (`_leg_separator`).
        """
        if not self._peek_thence():
            return False
        lead = 1 if self._peek(",") or self._peek(";") else 0
        self._index += lead
        self._accept("thence")
        self._expect("...")
        return True

    def _leg_separator(self, legs: Sequence[Leg]) -> None:
        """separator := ("," | ";") ["then" | inline-thence] | "then" | "and" | ↓

        inline-thence := "thence" before a leg on the same line, as "then":
        "cross Sanderson Fld ... at or above 1600, thence via SEA R-230 ...".

        ↓: none before a lowercase "climb" or "climbing", which goes on with
        the same sentence ("climb heading 256° to 800 climbing right turn
        ..."), nor before "direct" after a climbing turn that ends at an
        altitude ("climbing left turn to 5000 on heading 200° direct ILA VORTAC"); a
        capitalized "climb" may open a sentence for other runways.
        """
        if self._accept_any(",", ";"):
            if self._peek_inline_thence():
                self._expect("thence")
            else:
                self._accept("then")
        elif (
            not self._accept_any("then", "and")
            and legs
            and not self._peek_unseparated_leg(legs[-1])
            and not self._peek("for", "assigned", "route")
        ):
            raise self._unmatched()

    def _peek_unseparated_leg(self, last: Leg) -> bool:
        token = self._token()
        return token is not None and (
            token.text in _UNSEPARATED_LEG_WORDS
            or (token.text == "direct" and _turns_to_altitude(last))
        )

    def _peek_range_alternative(self, legs: list[Leg]) -> bool:
        """After a heading range: ``, all other courses ...`` or ``or climb …``."""
        if not any(isinstance(_turned(leg), HeadingRange) for leg in legs):
            return False
        return any(
            self._peek(*lead, *words)
            for lead in ((), (",",), (";",))
            for words in RANGE_ALTERNATIVES
        )

    def _peek_vcoa_alternative(self, offset: int = 0) -> bool:
        """``, or for climb in visual conditions``, ``; or for …``, ``, for …``"""
        return any(
            self._peek(*lead, *VISUAL_CLIMB, offset=offset)
            for lead in (("or",), (",", "or"), (";", "or"), (",",))
        )

    def _leg(self) -> Leg:
        """leg := climbing-heading | fly-heading | climbing-turn | climb
        | continue-climb | proceed | direct | bare-turn | cross-at | if-required
        | on-route | intercept | airway-legs | track | der-climb

        track := ["depart on a"] track-heading: a course flown as a heading.

        der-climb := "DER" climb

        climbing-heading := "climbing" ["on"] (heading-range | heading-leg), a
        climb on a heading with no turn: "climbing on heading 175° to 4200".

        fly-heading := "fly" heading-leg: "fly heading 248° and MTJ VOR/DME
        R-297 to BRICK/MTJ 23.44 DME".
        """
        if self._peek_sector_branch():
            return self._sector_branch()
        if self._peek_climbing_heading():
            self._expect("climbing")
            return self._climb_route()
        if self._peek("fly") and self._peek_heading(1):
            self._expect("fly")
            return self._heading_leg()
        if self._peek_track(0) or self._peek_depart_on_track():
            self._accept("depart", "on", "a")
            return self._heading_leg()
        if self._peek("der", "climb"):
            self._expect("der")
            return self._climb()
        if self._peek("climbing"):
            return self._climbing_turn()
        if self._peek("climb"):
            return self._climb()
        if self._peek("continue"):
            return self._continue_climb()
        if self._accept_on_course():
            return ProceedOnCourse()
        if self._peek("proceed"):
            return self._proceed()
        if self._peek("direct"):
            return self._direct()
        if self._peek_bare_turn():
            return self._bare_turn()
        if self._peek("cross") and self._peek_navaid(1):
            return self._cross_at()
        if self._peek_if_required():
            return self._if_required()
        if self._peek_on_route():
            return self._on_route()
        if self._peek_any_of(_INTERCEPT_WORDS):
            return self._intercept()
        if self._peek_airway_leg():
            return self._airway_legs()
        raise self._unmatched()

    def _peek_depart_on_track(self) -> bool:
        return self._peek("depart", "on", "a") and self._peek_track(3)

    def _peek_climbing_heading(self) -> bool:
        offset = 2 if self._peek("climbing", "on") else 1
        return self._peek("climbing") and self._peek_heading(offset)

    def _cross_at(self) -> CrossAt:
        """cross-at := "cross" target altitude-constraint"""
        self._expect("cross")
        return CrossAt(self._target(), self._altitude_constraint())

    def _peek_fix_altitude(self, last: Leg) -> bool:
        """An altitude straight after a leg flown to a fix, at or to which
        the fix is crossed: ``at or above MEA``, ``to MEA``."""
        if isinstance(last, ClimbInHold | CrossAt) or end_fix(last) is None:
            return False
        if self._peek("to"):
            return self._peek_enroute(1)
        return self._peek("at") and (
            self._peek("or", offset=1) or self._peek_integer(1) or self._peek_enroute(1)
        )

    def _fix_altitude(self, last: Leg) -> CrossAt:
        """fix-altitude := altitude-constraint | "to" enroute, crossing the
        fix the last leg flew to: "direct OSI VOR/DME at or above MEA for
        direction of flight", "IDA VOR/DME R-015 to RIGBY INT to MEA for
        route of flight". An altitude figure after "to" is the leg's own
        (`_altitude_after_fix`)."""
        fix = end_fix(last)
        if not self._peek("to"):
            return CrossAt(fix, self._altitude_constraint())
        start = self._position()
        self._expect("to")
        return CrossAt(fix, self._enroute(AltitudeKind.TO, start))

    def _peek_fix_crossing(self) -> bool:
        offset = 1 if self._peek(",") else 0
        return self._peek("to", "cross", offset=offset) and self._peek_navaid(
            offset + 2
        )

    def _fix_crossing(self) -> CrossAt:
        """fix-crossing := [","] "to" cross-at, after a leg flown to that fix:
        "direct ALW VOR/DME to cross ALW VOR/DME at or above MEA"; the drawing
        refuses one the route has not reached."""
        self._accept(",")
        self._expect("to")
        return self._cross_at()

    def _peek_minimum_crossing(self, last: Leg) -> bool:
        offset = int(self._peek(","))
        return (
            end_fix(last) is not None
            and self._peek("mca", offset=offset)
            and self._peek_integer(offset + 1)
        )

    def _minimum_crossing(self, last: Leg) -> CrossAt:
        """minimum-crossing := [","] "MCA" nnnn, the altitude at or above which
        the fix `last` ends at is crossed: "direct BLH VORTAC, MCA 2000"."""
        self._accept(",")
        start = self._position()
        self._expect("mca")
        feet = self._integer()
        altitude = Altitude(feet, AltitudeKind.AT_OR_ABOVE, self._slice_from(start))
        return CrossAt(end_fix(last), altitude)

    def _peek_same_radial(self, last: Leg) -> bool:
        """``, then via R-063`` naming the radial the last leg flies, with no
        terminator of its own."""
        turned = _turned(last)
        if not isinstance(turned, Radial | HeadingAndRadial) or turned.until:
            return False
        offset = int(self._peek(","))
        offset += int(self._peek("then", offset=offset))
        radial = self._token(offset + 1)
        return (
            self._peek_any_of(_ROUTE_PREPOSITIONS, offset)
            and radial is not None
            and radial.text == f"R-{turned.radial:03d}"
        )

    def _same_radial(self, last: Leg) -> Leg:
        """same-radial := [","] ["then"] ("via" | "on") "R-nnn" radial-end, the
        radial the last leg intercepted, named without its navaid, and where
        it ends: "heading 280° to intercept TFD R-063, then via R-063 to TFD
        VORTAC". It is the last leg's terminator."""
        self._accept(",")
        self._accept("then")
        self._expect_any(*_ROUTE_PREPOSITIONS)
        self._radial()
        return self._radial_ended(last)

    def _peek_joined_radial(self, last: Leg) -> bool:
        """``and ENA VOR/DME R-028`` after a radial with no terminator, of
        another navaid."""
        turned = _turned(last)
        if not (
            isinstance(turned, Radial | HeadingAndRadial)
            and turned.until is None
            and self._peek("and")
            and self._peek_navaid(1)
        ):
            return False
        start = self._index
        self._index += 1
        try:
            return self._navaid().ident != turned.navaid.ident and self._peek_radial()
        except ParseError:
            return False
        finally:
            self._index = start

    def _joined_radial(self, last: Leg) -> list[Leg]:
        """joined-radial := "and" radial-leg, the radial of another navaid
        that the last leg flies until it crosses, then the radial itself:
        "on TED VOR/DME R-210 and ENA VOR/DME R-028 to ENA VOR/DME"."""
        self._expect("and")
        joined = self._radial_leg()
        if joined.until is None:
            raise self._unmatched()
        crossing = CrossRadial(joined.navaid, joined.radial)
        turned = dataclasses.replace(_turned(last), until=crossing)
        if isinstance(last, ClimbingTurn):
            turned = dataclasses.replace(last, then=turned)
        return [turned, joined]

    def _peek_radial(self) -> bool:
        token = self._token()
        return token is not None and re.fullmatch(r"R-\d+", token.text) is not None

    def _peek_continued_radial(self, last: Leg) -> bool:
        """``, continue climb to 12000 to BCE VORTAC`` after a radial with no
        terminator, to the navaid the radial is of."""
        turned = _turned(last)
        return (
            isinstance(turned, Radial | HeadingAndRadial)
            and turned.until is None
            and self._peek(",", "continue")
            and self._peek_any_of(_CLIMB_WORDS, 2)
            and self._peek("to", offset=3)
            and self._peek_integer(4)
            and self._peek("to", offset=5)
            and self._peek_same(turned.navaid, 6)
        )

    def _continued_radial(self, last: Leg) -> Leg:
        """continued-radial := "," "continue" "climb" to-altitude radial-end,
        the radial's end, with an altitude climbed to on the way."""
        self._expect(",", "continue")
        self._expect_any(*_CLIMB_WORDS)
        return self._radial_ended(last)

    def _radial_ended(self, last: Leg) -> Leg:
        """`last`, ending where the radial-end that comes next says."""
        turned = _turned(last)
        altitude, until = self._radial_end(turned.navaid)
        if until is None:
            raise self._unmatched()
        if altitude is not None:
            turned = self._with_altitude(turned, altitude)
        outbound = self._outbound(turned.outbound, turned.navaid, until)
        turned = dataclasses.replace(turned, until=until, outbound=outbound)
        if isinstance(last, ClimbingTurn):
            return dataclasses.replace(last, then=turned)
        return turned

    def _peek_upon_reaching(self) -> bool:
        return self._peek(",", "upon", "reaching") or self._peek("upon", "reaching")

    def _upon_reaching(self, last: Leg) -> ProceedOnCourse:
        """upon-reaching := [","] "upon reaching" nnnn "proceed on course",
        after a leg climbing to that altitude: "... to intercept CME R-323,
        upon reaching 6000 proceed on course." Any other altitude would end
        the route somewhere the legs do not."""
        self._accept(",")
        self._expect("upon", "reaching")
        start = self._index
        until = getattr(_turned(last), "until", None)
        if not (isinstance(until, Altitude) and until.feet == self._integer()):
            self._index = start
            raise self._error("upon reaching an altitude the leg does not end at")
        self._expect("proceed", "on", "course")
        return ProceedOnCourse()

    def _peek_continuation(self) -> bool:
        """A new sentence that goes on flying the route: "... direct RSK VORTAC.
        Continue climb in RSK VORTAC holding pattern ..."."""
        return (
            self._follows_period()
            and (
                self._peek_any_of(CONTINUATION_WORDS)
                or self._peek_if_required()
                or self._peek_sector_branch()
            )
            and not self._peek(*VISUAL_CLIMB[1:])
        )

    def _follows_period(self) -> bool:
        return self._index > 0 and self._tokens[self._index - 1].text == "."

    def _continuation(self, legs: tuple[Leg, ...]) -> tuple[Leg, ...]:
        """`legs` and the legs of a continuation sentence that goes on flying them."""
        return legs + self._legs([self._next_leg(legs)])

    def _next_leg(self, legs: Sequence[Leg]) -> Leg:
        """The leg flown after `legs`. A route that ends on course ("... before
        turning right") has none: where the turn leaves the aircraft is not
        known, so a leg read after it is refused; nor does one that ends on
        airway alternatives, which end apart."""
        start = self._index
        leg = self._leg()
        if ends_on_course(legs):
            self._index = start
            raise self._error("leg after proceeding on course")
        if legs and isinstance(legs[-1], SectorBranch):
            self._index = start
            raise self._error("leg after a sector branch")
        if legs and isinstance(legs[-1], AirwayAlternatives):
            self._index = start
            raise self._error("leg after airway alternatives")
        return leg

    def _peek_if_required(self) -> bool:
        condition = self._if_condition_length()
        return bool(condition) and (
            self._peek("continue", "climb", offset=condition)
            or self._peek(",", "continue", "climb", offset=condition)
        )

    def _if_condition_length(self) -> int:
        """How many words of ``"if required"`` or ``"if not at" (nnnn |
        enroute)`` come next; 0 for neither."""
        if self._peek("if", "required"):
            return 2
        if not self._peek("if", "not", "at"):
            return 0
        if self._peek_integer(3):
            return 4
        if not self._peek_enroute(3):
            return 0
        start = self._index
        self._index += 3
        try:
            self._enroute(AltitudeKind.AT, self._position())
            return self._index - start
        except ParseError:
            return 0
        finally:
            self._index = start

    def _if_required(self) -> Direct | ClimbInHold | ProceedOnCourse:
        """if-required := ("if required" | "if not at" (nnnn | enroute)) [","]
        continue-climb

        A climb in a hold ends once its altitude is reached, so "If required,
        continue climb in ABQ VORTAC holding pattern ..." is that climb, as is
        "if not at MEA continue climb in RIGBY INT holding pattern ...".
        """
        self._index += self._if_condition_length()
        self._accept(",")
        return self._continue_climb()

    def _peek_before(self) -> bool:
        return self._peek_before_at(0)

    def _peek_before_at(self, offset: int) -> bool:
        return self._peek("before", offset=offset) or self._peek(
            "prior", "to", offset=offset
        )

    def _before(self) -> ProceedOnCourse | Direct | ClimbingTurn | Radial:
        """before := ("before" | "prior to") (
              "proceeding" ("on course" | "enroute" | direction | direct
                | bound-on-radial)
            | "climbing on course"
            | "turning" [turn-word] (direct | [direction] ["on course"])
            | [turn-word] "turn")

        "Before turning left direct CPN VOR/DME" turns onto that Direct leg;
        "before proceeding southbound on PYE R-349 to PYE VOR/DME" flies the
        radial.
        """
        if not self._accept("before"):
            self._expect("prior", "to")
        if self._accept("proceeding"):
            if self._peek("direct"):
                return self._direct()
            if self._peek_bound_on_radial():
                return self._bound_on_radial()
            if (
                self._accept("on", "course")
                or self._accept("course")
                or self._accept("enroute")
            ):
                return ProceedOnCourse()
            return ProceedOnCourse(toward=self._directions())
        if self._accept("climbing", "on", "course") or self._accept("turn"):
            return ProceedOnCourse()
        for word, turn in _TURN_WORDS.items():
            if self._accept(word, "turn"):
                return ProceedOnCourse(turn)
        self._expect("turning")
        token = self._token()
        turn = None
        if token is not None and token.lower in _TURN_WORDS:
            self._index += 1
            turn = _TURN_WORDS[token.lower]
        if self._peek("direct"):
            return ClimbingTurn(turn, self._direct())
        toward = self._directions() if self._peek_direction() else ()
        self._accept("on", "course")
        return ProceedOnCourse(turn, toward)

    # --- Compass directions ------------------------------------------------

    def _peek_direction(self, offset: int = 0) -> bool:
        token = self._token(offset)
        return token is not None and (
            token.lower in COMPASS_WORDS or token.lower in BOUND_WORDS
        )

    def _directions(self) -> tuple[Compass8, ...]:
        """direction := point ("or" point)*, e.g. "east or southeast bound".

        point := compass ["bound"] | "northbound" | "southeastbound" | …
        """
        points = [self._direction_point()]
        while self._peek("or") and self._peek_direction(1):
            self._expect("or")
            points.append(self._direction_point())
        return tuple(points)

    def _direction_point(self) -> Compass8:
        if not self._peek_direction():
            raise self._unmatched()
        return self._bound() or COMPASS_WORDS[self._next().lower]

    def _peek_bound(self, offset: int = 0) -> bool:
        """``southeast bound`` or ``westbound``, a direction of flight."""
        token = self._token(offset)
        if token is None:
            return False
        if token.lower in BOUND_WORDS:
            return True
        return (
            token.lower in COMPASS_WORDS
            and len(token.text) > 2
            and self._peek("bound", offset=offset + 1)
        )

    def _bound(self) -> Compass8 | None:
        """bound := compass "bound" | "northbound" | "southeastbound" | …"""
        if not self._peek_bound():
            return None
        token = self._next()
        if token.lower in BOUND_WORDS:
            return BOUND_WORDS[token.lower]
        self._expect("bound")
        return COMPASS_WORDS[token.lower]
        self._expect("turning")
        token = self._token()
        if token is not None and token.lower in _TURN_WORDS:
            self._index += 1
            return ProceedOnCourse(_TURN_WORDS[token.lower])
        if token is not None and token.lower in COMPASS_WORDS:
            self._index += 1
        return ProceedOnCourse()

    # --- Speed restrictions ------------------------------------------------

    def _peek_speed_restriction(self) -> bool:
        return self._peek_speed_lead() or (self._peek(",") and self._peek_speed_lead(1))

    def _peek_speed_lead(self, offset: int = 0) -> bool:
        """The words that open a speed limit: "do not exceed" or "maintain n
        KIAS", which an altitude ("climb and maintain 6000") never follows
        with "KIAS"."""
        return self._peek("do", "not", "exceed", offset=offset) or (
            self._peek("maintain", offset=offset)
            and self._peek("kias", offset=offset + 2)
        )

    def _speed_restriction(self) -> SpeedRestriction:
        """speed := [","] ("do not exceed" | "maintain") n "KIAS until"
        speed-until"""
        return self._speed_restriction_and_fix()[0]

    def _speed_restriction_and_fix(
        self,
    ) -> tuple[SpeedRestriction, NavaidRef | FixRef | None]:
        """The speed limit, and the fix it ends at when it ends at one."""
        self._accept(",")
        if not self._accept("maintain"):
            self._expect("do", "not", "exceed")
        kias = self._integer()
        self._expect("kias", "until")
        start = self._position()
        fix, established = self._speed_until()
        return SpeedRestriction(kias, self._slice_from(start), established), fix

    def _speed_until(self) -> tuple[NavaidRef | FixRef | None, RadialSense | None]:
        """speed-until := "established on" ("course" | heading | nnn ["°"]
        "heading" | radial-course [bound]) | "established direct" target
        | "established" flight-direction
        | ("reaching" | "leaving") nnnn ["MSL"] | nn.n "DME"
        | "turn completion" | "completion of" ["the"] "turn"
        | ["crossing" | "passing"] target

        A climb leaves an altitude as it reaches it: "until leaving 4000".
        Returns the fix a limit ends at ("until passing LAS VORTAC"), if any,
        and the radial sense it ends established on, if it names one.
        """
        if self._accept("established", "on"):
            self._accept("the")
            if self._accept("course"):
                return None, None
            if self._peek_heading():
                self._heading()
                return None, None
            if self._peek_integer():
                self._compass_heading()
                self._expect("heading")
                return None, None
            navaid, radial, outbound, *_ = self._radial_course()
            self._bound()
            if outbound is None:
                return None, None
            return None, RadialSense(navaid, radial, outbound)
        if self._accept("established", "direct"):
            target = self._target()
            if isinstance(target, NavaidRef):
                return None, RadialSense(target, None, outbound=False)
            return None, None
        if self._accept("established"):
            self._flight_direction()
            return None, None
        if self._accept_any("reaching", "leaving"):
            self._integer()
            self._accept("msl")
            return None, None
        if self._accept("turn", "completion"):
            return None, None
        if self._accept("completion", "of"):
            self._accept("the")
            self._expect("turn")
            return None, None
        token = self._token()
        if token is not None and NUMBER.fullmatch(token.text):
            self._number()
            self._expect("dme")
            return None, None
        self._accept_any("crossing", "passing")
        return self._target(), None

    def _flight_direction(self) -> None:
        """flight-direction := bound | compass ("-" | "/") compass "bound",
        a point of the sixteen that a cardinal and the intercardinal beside
        it name: "south-southwest bound" or "south/southwest bound"."""
        if self._bound() is not None:
            return
        start = self._index
        cardinal = self._compass()
        self._expect_any("-", "/")
        if not _names_sixteenth_point(cardinal, self._compass()):
            self._index = start
            raise self._unmatched()
        self._expect("bound")

    def _peek_speed_sentence(self) -> bool:
        """ "... on course. Do not exceed 150 KIAS until reaching 1700 MSL." or
        "... (Do not exceed 250 KTS until ABQ VORTAC)." """
        return self._follows_period() and (
            self._peek("do", "not", "exceed") or self._peek("(", "do", "not", "exceed")
        )

    def _speed_sentence(self) -> tuple[SpeedRestriction, NavaidRef | FixRef | None]:
        """speed-sentence := speed ("." | ↓) | "(" speed ")" "."; the limit and
        the fix it ends at, if any.

        ↓: a limit ending "until turn completion, thence..." leaves the
        "thence" for the caller."""
        opened = self._accept("(")
        speed, fix = self._speed_restriction_and_fix()
        if opened:
            self._expect(")")
        if not self._peek(",", "thence", "..."):
            self._expect(".")
        return speed, fix

    def _with_speed_sentence(self, legs: tuple[Leg, ...]) -> tuple[Leg, ...]:
        """`legs` with a speed-limit sentence applied to the last leg flown,
        or to the climb in hold it names."""
        if (speed := self._hold_speed_sentence()) is not None:
            if not isinstance(legs[-1], ClimbInHold):
                raise self._error("speed limit in a hold not just flown")
            return (*legs[:-1], dataclasses.replace(legs[-1], speed=speed))
        return self._with_last_flown_speed(legs, *self._speed_sentence())

    def _hold_speed_sentence(self) -> SpeedRestriction | None:
        """hold-speed := "Do not exceed" nnn "KIAS when climb-in-hold." """
        start = self._index
        if self._accept("do", "not", "exceed") and self._peek_integer():
            kias = self._integer()
            self._accept("kias")
            when = self._position()
            if self._accept("when", "climb", "-", "in", "-", "hold"):
                phrase = self._slice_from(when)
                self._expect(".")
                return SpeedRestriction(kias, phrase)
        self._index = start
        return None

    def _with_last_flown_speed(
        self,
        legs: tuple[Leg, ...],
        speed: SpeedRestriction,
        until_fix: NavaidRef | FixRef | None = None,
    ) -> tuple[Leg, ...]:
        """`legs` with `speed` on the last leg flown, as a limit printed after
        "before proceeding on course" ("... to LAS VORTAC before proceeding on
        course, do not exceed 200K until passing LAS VORTAC") limits the leg
        before it.

        A limit that ends at a fix cannot bind a climb in hold at that fix,
        flown only once the fix is reached; it binds the leg before the hold
        ("climbing right turn direct ABQ VORTAC. If required, continue climb in
        ABQ VORTAC holding pattern ... (Do not exceed 250 KTS until ABQ
        VORTAC).").
        """
        for index in reversed(range(len(legs))):
            if (
                until_fix is not None
                and isinstance(legs[index], ClimbInHold)
                and _same_facility(legs[index].fix, until_fix)
            ):
                continue
            if _flown(legs[index]):
                leg = legs[index]
                if _speed_restriction_of(leg) is not None:
                    raise self._error("two speed restrictions on one leg")
                return (*legs[:index], self._with_speed(leg, speed), *legs[index + 1 :])
        raise self._error("speed restriction without a leg")

    def _with_speed(self, leg: Leg, speed: SpeedRestriction) -> Leg:
        if isinstance(leg, ClimbingTurn) and leg.then is not None:
            return dataclasses.replace(leg, then=self._with_speed(leg.then, speed))
        if isinstance(leg, ClimbInHold) or not any(
            field.name == "speed" for field in dataclasses.fields(leg)
        ):
            raise self._error(f"speed restriction after {type(leg).__name__}")
        return dataclasses.replace(leg, speed=speed)

    # --- Climbs ------------------------------------------------------------

    def _climbing_turn(self) -> ClimbingTurn:
        """climbing-turn := "climbing" [turn] "turn" ([to-altitude] turn-leg | ↓)

        turn-leg := direct | ["to"] intercept | ["on" | "via" | "to"] (heading-range | heading-leg
          | radial-leg), "to" only before a heading ("turn to heading 200°")
          or a radial ("turn to BKE VOR/DME R-066 to BKE VOR/DME")
          | "to" target, a turn direct to it ("climbing left turn to BGQ
          VORTAC")

        A leading altitude comes before "via", "on" or a heading ("climbing
        right turn to 2400 heading 100°"). ↓: a turn with no route of its own
        ("climbing right turn, thence...") turns onto the shared tail's first
        leg.
        """
        self._expect("climbing")
        return self._turn(self._turn_direction())

    def _bare_turn(self) -> ClimbingTurn:
        """bare-turn := ("turn" ("left" | "right") | ("left" | "right") "turn")
        ["," turned-climb]

        turned-climb := "climb" (heading-range | heading-leg | radial-leg)
        with any leading altitude, the route the turn is made onto: "turn
        right, climb via heading 230° to intercept OLM R-009".

        Otherwise a climbing turn: "Rwy 9, turn right." """
        if self._accept("turn"):
            direction = _TURN_WORDS[self._next().lower]
        else:
            direction = _TURN_WORDS[self._next().lower]
            self._expect("turn")
        if self._peek(",", "climb") and (turned := self._turned_climb(direction)):
            return turned
        return self._turn(direction)

    def _turned_climb(self, direction: Turn) -> ClimbingTurn | None:
        """The turn onto the climb that follows, or ``None`` (reading nothing)
        when that climb names no heading or radial."""
        start = self._index
        self._expect(",")
        leg = self._climb()
        if isinstance(leg, HeadingRange | ClimbHeading | HeadingAndRadial | Radial):
            return ClimbingTurn(direction, leg)
        self._index = start
        return None

    def _peek_bare_turn(self) -> bool:
        token, following = self._token(), self._token(1)
        if token is None or following is None:
            return False
        return (token.lower == "turn" and following.lower in _TURN_WORDS) or (
            token.lower in _TURN_WORDS and following.lower == "turn"
        )

    def _turn(self, direction: Turn | None) -> ClimbingTurn:
        if self._at_end() or self._peek_any_of(_ROUTE_ENDS):
            return ClimbingTurn(direction, None)
        altitude = self._altitude_before_route()
        leg = self._turn_leg()
        if altitude is not None:
            leg = self._with_leading_altitude(leg, altitude)
        return ClimbingTurn(direction, leg)

    def _turn_direction(self) -> Turn | None:
        """turn := ("left" | "right") "turn" | ("LT" | "RT") ["turn"] | "turn" """
        token = self._token()
        if token is not None and token.lower in _TURN_ABBREVIATIONS:
            self._index += 1
            self._accept("turn")
            return _TURN_ABBREVIATIONS[token.lower]
        direction = None
        if token is not None and token.lower in _TURN_WORDS:
            self._index += 1
            direction = _TURN_WORDS[token.lower]
        self._expect("turn")
        return direction

    def _altitude_before_route(self) -> Altitude | None:
        """``to 10200 via heading …``, ``to 2000 heading 071°``, ``to 2500 on
        CMA R-265``, ``to 3000 to intercept MOD VOR/DME R-264``: the altitude a
        climb or turn climbs to precedes its route.

        "And on" before a radial ("climbing left turn to 5000 and on the HGR
        VOR R-270 to HGR VOR") joins the two as "on" does: a turn printing
        no heading can only turn onto the radial.

        One before "direct" in a turn ("climbing right turn to 1900 direct
        AUG VOR/DME") is climbed to on the way to the fix, which is where the
        leg ends, as for a radial flown to a fix. One set off from its route by a comma
        ("climb to 3600, direct to BZA VORTAC") could end the leg short of the
        route's end or be only the altitude to reach on the way, so it is
        refused.
        """
        if not (self._peek("to") and self._peek_integer(1)):
            return None
        if self._peek_and_on_radial(2):
            altitude = self._to_altitude()
            self._expect("and")
            return altitude
        if self._peek_any_of(_LEG_SEPARATORS, 2):
            raise self._error('unsupported "to <alt>," before a route')
        if not (
            self._peek_any_of(_ROUTE_LEADS, 2)
            or self._peek("direct", offset=2)
            or (self._peek("to", offset=2) and self._peek_any_of(_INTERCEPT_WORDS, 3))
        ):
            return None
        return self._to_altitude()

    def _peek_and_on_radial(self, offset: int) -> bool:
        """``and on [the] <navaid>``."""
        navaid = offset + (3 if self._peek("the", offset=offset + 2) else 2)
        return self._peek("and", "on", offset=offset) and self._peek_navaid(navaid)

    def _with_leading_altitude(
        self,
        leg: Direct
        | HeadingAndRadial
        | Radial
        | ClimbHeading
        | RunwayHeading
        | HeadingRange,
        altitude: Altitude,
    ) -> (
        Direct | HeadingAndRadial | Radial | ClimbHeading | RunwayHeading | HeadingRange
    ):
        """A leading altitude terminates a leg that has no other terminator;
        a direct or radial leg flown to a fix or DME distance climbs to it on
        the way."""
        if isinstance(leg, Direct) or _ends_at_a_point(leg):
            return self._with_altitude(leg, altitude)
        if isinstance(leg.until, AtFix):
            raise self._error('unsupported "to <alt>" with fix terminator')
        if leg.until is not None:
            raise self._error('unsupported "to <alt>" before another terminator')
        return dataclasses.replace(leg, until=altitude)

    def _turn_leg(
        self,
    ) -> Direct | HeadingAndRadial | Radial | ClimbHeading | HeadingRange:
        if self._peek("direct"):
            return self._direct()
        if self._peek_to_intercept() or self._peek_any_of(_INTERCEPT_WORDS):
            return self._intercept()
        if not (self._accept_to_heading() or self._accept_to_radial()):
            if self._peek("to") and self._peek_navaid(1):
                self._expect("to")
                return Direct(self._target())
            self._accept_any("on", "via")
        if self._peek_heading_range():
            return self._heading_range()
        if self._peek_heading():
            return self._heading_leg()
        return self._radial_leg()

    def _accept_to_heading(self) -> bool:
        """``climbing right turn to heading 200°``: the heading turned to."""
        if self._peek("to", "a") and self._peek_heading(2):
            return self._peek("between", offset=3) and self._accept("to")
        if not (self._peek("to") and self._peek_heading(1)):
            return False
        self._expect("to")
        return True

    def _peek_to_radial(self) -> bool:
        """``to BKE VOR/DME R-066``."""
        if not (self._peek("to") and self._peek_navaid(1)):
            return False
        offset = 2
        while self._peek_navaid(offset) or self._peek_any_of(_NAVAID_WORDS, offset):
            offset += 1
        token = self._token(offset)
        return token is not None and re.fullmatch(r"R-\d+", token.text) is not None

    def _accept_to_radial(self) -> bool:
        """``climbing left turn to BKE VOR/DME R-066``: the radial turned onto."""
        if not self._peek_to_radial():
            return False
        self._expect("to")
        return True

    def _climb(self) -> Leg:
        """climb := "climb" ("on course" [climb-altitude] | direct | in-hold
        | straight-ahead
        | [to-altitude] ["on"|"via"] (runway-heading | heading-range
          | heading-leg | radial-leg))

        runway-heading := ("runway heading" | "rwy hdg") [until]

        A leading altitude ("climb to 1000 on heading 164°", "climb to 2000
        heading 071°") ends the leg as a trailing one would. One before
        "direct" ("climb to 7000 direct IDA VOR/DME") may be reached before
        the climb turns toward the fix, so it is refused.
        """
        self._expect("climb")
        if not self._peek_bearing_course(1) and self._accept("on", "course"):
            self._accept_climb_altitude()
            return ProceedOnCourse()
        if self._peek("direct"):
            return self._direct()
        if self._peek("in") or self._peek("-", "in", "-"):
            return self._climb_in_hold()
        if self._peek_straight_ahead():
            return self._straight_ahead()
        altitude = self._altitude_before_route()
        if altitude is not None and self._peek("direct"):
            raise self._error('unsupported "climb to <alt>" before "direct"')
        leg = self._climb_route()
        return leg if altitude is None else self._with_leading_altitude(leg, altitude)

    def _climb_route(
        self,
    ) -> RunwayHeading | HeadingRange | ClimbHeading | HeadingAndRadial | Radial:
        self._accept_any("on", "via")
        if self._accept("runway", "heading") or self._accept("rwy", "hdg"):
            return RunwayHeading(self._until())
        if self._peek_heading_range():
            return self._heading_range()
        if self._peek_heading():
            return self._heading_leg()
        return self._radial_leg()

    def _peek_straight_ahead(self) -> bool:
        offset = 2 if self._peek("straight", "ahead") else 0
        if not (self._peek("to", offset=offset) and self._peek_integer(offset + 1)):
            return False
        offset += 2
        offset += 2 * self._peek("or", "above", offset=offset)
        return self._peek_straight_ahead_end(offset)

    def _peek_straight_ahead_end(self, offset: int) -> bool:
        """The end of the sentence, a VCOA alternative, or ([","|";"]) what is
        flown after the climb: "then", "thence", "...", "before", "prior to".

        A comma alone does not end it: "climb to 3600, direct to BZA VORTAC"
        may climb to 3600 on the way to BZA.
        """
        if self._peek(".", offset=offset) or self._peek_vcoa_alternative(offset):
            return True
        if self._peek_any_of(_LEG_SEPARATORS, offset):
            offset += 1
        return (
            self._peek_any_of(_SEQUENCE_WORDS, offset)
            or self._peek("climb", "on", "course", offset=offset)
            or self._peek_before_at(offset)
        )

    def _straight_ahead(self) -> StraightAhead:
        """straight-ahead := ["straight ahead"] to-altitude, and then only the
        end of the sentence or what is flown after it: "climb to 1200 before
        turning left"."""
        self._accept("straight", "ahead")
        return StraightAhead(self._to_altitude())

    def _continue_climb(
        self,
    ) -> (
        Direct
        | ClimbInHold
        | ClimbHeading
        | HeadingAndRadial
        | Radial
        | HeadingRange
        | ProceedOnCourse
    ):
        """continue-climb := continue-climb-words (direct | continue-on-course
        | on-heading | [to-altitude] on-radial | climb-in-hold-rest)

        on-heading := ("on" | "via") heading-leg: "continue climbing on
        heading 155 and EED VORTAC R-335 to EED VORTAC".

        on-radial := ("on" | "via") radial-leg.

        e.g. "Continue climb to 13000 in RLG holding pattern (...)", "continue
        climb on LKT R-042 to cross LKT VOR/DME at or above MEA".
        """
        self._expect_continue_climb()
        if self._peek("direct"):
            return self._direct()
        if self._accept_continue_on_course():
            return ProceedOnCourse()
        if self._peek_on_radial() or (
            self._peek_any_of(_ROUTE_PREPOSITIONS) and self._peek_heading(1)
        ):
            return self._on_route()
        if self._peek("to") and self._peek_integer(1) and self._peek_on_radial(2):
            altitude = self._to_altitude()
            return self._with_leading_altitude(self._on_route(), altitude)
        return self._climb_in_hold_rest()

    def _peek_on_radial(self, offset: int = 0) -> bool:
        return self._peek_any_of(_ROUTE_PREPOSITIONS, offset) and (
            self._peek("the", offset=offset + 1) or self._peek_navaid(offset + 1)
        )

    def _accept_continue_on_course(self) -> bool:
        """continue-on-course := "on course" [climb-altitude]
        | climb-altitude ending "of intended route", the climb on the route
        leaving the procedure, as "proceed on course" does: "continue climb
        on course to MEA or assigned altitude", "continue climb to MEA of
        intended route"."""
        if self._accept("on", "course"):
            self._accept_climb_altitude()
            return True
        start = self._index
        self._accept_climb_altitude()
        if self._follows("of", "intended", "route") and not self._peek("in"):
            return True
        self._index = start
        return False

    def _follows(self, *words: str) -> bool:
        """Whether the words just read are `words`."""
        read = self._tokens[max(self._index - len(words), 0) : self._index]
        return tuple(token.lower for token in read) == words

    def _continue_climb_in_hold(self) -> ClimbInHold:
        """continue-climb-in-hold := continue-climb-words climb-in-hold-rest"""
        self._expect_continue_climb()
        return self._climb_in_hold_rest()

    def _expect_continue_climb(self) -> None:
        """continue-climb-words := "continue" ("climb" | "climbing")"""
        self._expect("continue")
        self._expect_any("climb", "climbing")

    def _climb_in_hold_rest(self) -> ClimbInHold:
        """climb-in-hold-rest := [hold-until] in-hold"""
        leading, crossed = self._hold_until()
        if crossed is not None:
            self._index -= 1
            raise self._error('unsupported crossing before "in holding pattern"')
        return self._climb_in_hold(leading)

    def _peek_on_route(self) -> bool:
        return self._peek_any_of(_ROUTE_PREPOSITIONS) and (
            self._peek("heading", offset=1)
            or self._peek("hdg", offset=1)
            or self._peek("a", "heading", "between", offset=1)
            or self._peek("the", offset=1)
            or self._peek_navaid(1)
            or self._peek_bearing_course(1)
        )

    def _on_route(self) -> HeadingRange | ClimbHeading | HeadingAndRadial | Radial:
        """on-route := ("on" | "via") (heading-range | heading-leg | radial-leg),
        a leg printed without "climb": "direct SLI VORTAC then on SLI VORTAC
        R-210 to PADDR INT", "...via heading 280° to intercept MZB R-160",
        "climb on heading 104° to 9600, then on a heading between 030° CW to
        100° from DER"."""
        self._expect_any(*_ROUTE_PREPOSITIONS)
        if self._peek_heading_range():
            return self._heading_range()
        if self._peek_heading():
            return self._heading_leg()
        return self._radial_leg()

    def _proceed(self) -> HeadingRange | Radial | Direct:
        """proceed := "proceed" (("on" | "via") (heading-range | radial-leg)
        | direct | "to" target)

        "Proceed to BQU VOR/DME" goes direct to it, as "proceed direct BQU
        VOR/DME" does.
        """
        self._expect("proceed")
        if self._peek("direct"):
            return self._direct()
        if self._peek("to") and self._peek_navaid(1):
            self._expect("to")
            return Direct(self._target())
        if not self._accept_any("on", "via"):
            raise self._unmatched()
        if self._peek_heading_range():
            return self._heading_range()
        return self._radial_leg()

    def _direct(self) -> Direct:
        """direct := "direct" ["to"] target [altitude-after-fix], e.g. "direct
        IGN VOR/DME to 1400": the altitude is climbed to on the way."""
        self._expect("direct")
        self._accept("to")
        target = self._target()
        return Direct(target, altitude=self._altitude_after_fix())

    # --- Headings and radials ----------------------------------------------

    def _peek_heading(self, offset: int = 0) -> bool:
        return self._peek_any_of(_HEADING_WORDS, offset) or self._peek_track(offset)

    def _peek_track(self, offset: int) -> bool:
        """``track hdg 160°`` or ``track of 050``: a track is flown as the
        heading of that number, since the planview draws no wind."""
        return self._peek("track", offset=offset) and (
            self._peek_any_of(_HEADING_WORDS | {"of"}, offset + 1)
        )

    def _heading(self) -> int:
        """heading := ("heading" | "hdg" | "track" ["heading" | "hdg"]) ["of"]
        nnn ["°"]"""
        if self._accept("track"):
            self._accept_any(*_HEADING_WORDS)
        elif not self._accept_any(*_HEADING_WORDS):
            raise self._unmatched()
        self._accept("of")
        heading = self._integer()
        self._accept("°")
        return heading

    def _peek_heading_range(self) -> bool:
        offset = 1 if self._peek("a") else 0
        if not self._peek_heading(offset):
            return False
        offset += 1 if self._peek("of", offset=offset + 1) else 0
        if self._peek("between", offset=offset + 1):
            return True
        number = offset + 1
        sense = number + (2 if self._peek("°", offset=number + 1) else 1)
        return self._peek_integer(number) and self._peek_any_of(_SENSES, sense)

    def _heading_range(self) -> HeadingRange:
        """heading-range := ["a"] ("heading" | "hdg") ["between"] sector
        ("or" ["between"] sector)* ["from" "DER"] [avoidance | until
        | climb-gradient]

        "Between" may be left out ("climb on a heading 316° CW 052° from DER"):
        the sector's CW or CCW still makes it a range.
        """
        self._accept("a")
        self._expect_any("heading", "hdg")
        self._accept("of")
        self._accept("between")
        sectors = [self._sector()]
        while self._peek("or") and (
            self._peek_integer(1) or self._peek("between", offset=1)
        ):
            self._expect("or")
            self._accept("between")
            sectors.append(self._sector())
        self._accept("from", "der")
        if self._accept_avoidance():
            return HeadingRange(tuple(sectors))
        until = self._until()
        if until is None:
            self._accept_climb_gradient()
        return HeadingRange(tuple(sectors), until)

    def _accept_avoidance(self) -> bool:
        """avoidance := "to avoid" restricted-area ["and unmarked tethered
        balloon up to" nnnn "MSL"], why the headings are limited, which
        changes nothing drawn."""
        if not self._accept("to", "avoid"):
            return False
        if not self._restricted_area():
            raise self._unmatched()
        if self._accept("and", "unmarked", "tethered", "balloon", "up", "to"):
            self._integer()
            self._expect("msl")
        return True

    def _restricted_area(self) -> bool:
        """restricted-area := "R-" nnnn [letter], e.g. ``R-3602B``, consumed;
        whether there is one."""
        token = self._token()
        if token is None or not _RESTRICTED_AREA.fullmatch(token.text):
            return False
        self._index += 1
        letter = self._token()
        if (
            letter is not None
            and letter.start == token.end
            and len(letter.text) == 1
            and letter.text.isupper()
        ):
            self._index += 1
        return True

    def _peek_climb_gradient(self) -> bool:
        offset = int(self._peek(","))
        return (
            self._peek("with", "a", offset=offset)
            and self._peek_any_of(_GRADIENT_KINDS, offset + 2)
        ) or self._peek("requires", "climb", "gradient", offset=offset)

    def _accept_climb_gradient(self) -> None:
        """climb-gradient := [","] (with-gradient | "requires climb gradient"
        nnn ["ft" ("/" | "per") "NM"] "to" nnnn)

        The climb gradient to hold on a heading range or diverse sector,
        which bends nothing drawn: "with a min. climb of 302 ft/NM to 600",
        "with a std. climb gradient of 200 ft/NM", "requires climb gradient
        254 to 800". Reads nothing when none follows.
        """
        if not self._peek_climb_gradient():
            return
        self._accept(",")
        if not self._accept("requires", "climb", "gradient"):
            self._with_gradient()
            return
        self._integer()
        if self._peek("ft"):
            self._per_nm()
        self._expect("to")
        self._integer()

    def _with_gradient(self) -> None:
        """with-gradient := "with a" ("min." | "std" ["."]) "climb"
        ["gradient"] "of" nnn "ft" ("/" | "per") "NM" ["to" nnnn]"""
        self._expect("with", "a")
        if not self._accept("std"):
            self._expect("min")
        self._accept(".")
        self._expect("climb")
        self._accept("gradient")
        self._expect("of")
        self._integer()
        self._per_nm()
        if self._peek("to") and self._peek_integer(1):
            self._to_altitude()

    def _per_nm(self) -> None:
        """per-nm := "ft" ("/" | "per") "NM", the unit of a climb gradient."""
        self._expect("ft")
        self._expect_any("/", "per")
        self._expect("nm")

    def _sector(self) -> HeadingSector:
        """sector := nnn ["°"] ("CW" | "clockwise" | "CCW" | "counter clockwise")
        ["to"] ["heading" | "hdg"] nnn ["°"]"""
        start = self._compass_heading()
        clockwise = self._clockwise()
        self._accept("to")
        self._accept_any("heading", "hdg")
        return HeadingSector(start, self._compass_heading(), clockwise)

    def _clockwise(self) -> bool:
        """sense := "CW" | "clockwise" | "CCW" | "counter clockwise"; whether
        it is clockwise."""
        if self._accept_any("cw", "clockwise"):
            return True
        if self._accept("ccw") or self._accept("counter", "clockwise"):
            return False
        raise self._unmatched()

    def _peek_minimum_climb(self) -> bool:
        return any(self._peek(*words) for words in MINIMUM_CLIMB)

    def _minimum_climb(self, ranges: tuple[HeadingSector, ...]) -> MinimumClimb:
        """minimum-climb := climb-for-headings (["," ] "and" climb-for-headings)* "."

        climb-for-headings := ("min" ["."] | "minimum") "climb of" nnn "ft"
        ("per" | "/") "NM" to-altitude "for" other-headings

        `ranges` are the sectors of the heading ranges it is the alternative to.
        Several clauses are one climb when they name the same climb and the
        headings they name together are exactly those `ranges` leave out.
        """
        start = self._index
        climb, named = self._climb_for_headings()
        while self._accept(",", "and") or self._accept("and"):
            another, headings = self._climb_for_headings()
            if another != climb:
                raise self._error("minimum climbs that differ by heading")
            named = (*named, *headings)
        if named and _headings(*named) != _ALL_HEADINGS - _headings(*ranges):
            self._index = start
            raise self._error("minimum climb headings not left out by the range")
        self._expect(".")
        return climb

    def _climb_for_headings(self) -> tuple[MinimumClimb, tuple[HeadingSector, ...]]:
        if not self._accept("minimum"):
            self._expect("min")
            self._accept(".")
        self._expect("climb", "of")
        ft_per_nm = self._integer()
        self._per_nm()
        until = self._to_altitude()
        self._expect("for")
        return MinimumClimb(ft_per_nm, until), self._other_headings()

    def _other_headings(self) -> tuple[HeadingSector, ...]:
        """other-headings := "all other" ("courses" | "headings") | named-headings

        The sectors named, none for "all other".
        """
        if self._accept("all", "other"):
            self._expect_any("courses", "headings")
            return ()
        return (self._named_headings(),)

    def _named_headings(self) -> HeadingSector:
        """named-headings := "headings" ("from" sector | nnn ["°"] "through"
        nnn ["°"]) | "a heading between" sector

        "A through B" counts the headings up from A, clockwise.
        """
        if self._accept("a", "heading", "between"):
            return self._sector()
        self._expect("headings")
        if self._accept("from"):
            return self._sector()
        start = self._compass_heading()
        self._expect("through")
        return HeadingSector(start, self._compass_heading(), clockwise=True)

    def _compass_heading(self) -> int:
        """nnn ["°"], a magnetic heading from 0 to 360."""
        if not self._peek_integer():
            raise self._unmatched()
        heading = self._integer()
        if heading > MAX_HEADING:
            self._index -= 1
            raise self._unmatched()
        self._accept("°")
        return heading

    def _heading_leg(self) -> ClimbHeading | HeadingAndRadial:
        """heading-leg := heading ["from" "DER"] [("and" ["on"] | "to"
        ["intercept" | "join"]) radial-course [altitude-before-fix]
        | "to" ("intercept" | "join") airways]
        [until | "," "climbing" to-altitude]

        "From DER" says where the heading is flown from, as after a heading
        range ("climb on heading 185° from DER to 11000"). "Climbing right
        turn heading 110°, climbing to 5000 before proceeding on course" ends
        the heading at the altitude, as "heading 110° to 5000" does.
        """
        heading = self._heading()
        self._accept("from", "der")
        if self._peek_and_radial():
            self._expect("and")
            self._accept("on")
            return self._heading_and_radial(heading)
        if self._peek_to_intercept():
            self._expect("to")
            self._expect_any(*_INTERCEPT_WORDS)
            if self._peek_airway():
                return ClimbHeading(heading, AirwayIntercept(self._airways()))
            return self._heading_and_radial(heading, self._and_fly_on())
        if self._accept_to_radial():
            return self._heading_and_radial(heading)
        until = self._until()
        if (
            until is None
            and self._peek(",", "climbing", "to")
            and self._peek_integer(3)
        ):
            self._expect(",", "climbing")
            until = self._to_altitude()
        return ClimbHeading(heading, until)

    def _peek_to_intercept(self) -> bool:
        """``to intercept`` or ``to join``."""
        return self._peek("to") and self._peek_any_of(_INTERCEPT_WORDS, offset=1)

    def _peek_and_radial(self) -> bool:
        """``and SNS VORTAC R-225``, ``and on [the] PDZ R-278`` or ``and on
        162° course to HLE NDB`` after a heading."""
        navaid = 2 if self._peek("and", "on") else 1
        if self._peek("the", offset=navaid):
            navaid += 1
        return self._peek("and") and (
            self._peek_navaid(navaid) or self._peek_bearing_course(navaid)
        )

    def _heading_and_radial(
        self, heading: int, sense: bool | None = None
    ) -> HeadingAndRadial:
        navaid, radial, direction, airways, bearing = self._radial_course()
        direction = self._one_sense(sense, direction)
        altitude, until = self._track_end(navaid, direction, bearing)
        outbound = self._outbound(direction, navaid, until)
        return HeadingAndRadial(
            heading,
            navaid,
            radial,
            outbound,
            until,
            altitude=altitude,
            airways=airways,
            bearing=bearing,
        )

    def _with_altitude[L: Direct | Radial | HeadingAndRadial](
        self, leg: L, altitude: Altitude
    ) -> L:
        """`leg`, ending at a fix or DME distance, climbing to `altitude` on
        the way there."""
        if leg.altitude is not None:
            raise self._error("leg with two altitudes")
        return dataclasses.replace(leg, altitude=altitude)

    def _radial_leg(self, sense: bool | None = None) -> Radial:
        """radial-leg := radial-course radial-end

        A radial printed without a sense, flown from its own navaid just
        reached ("direct VXV VORTAC then on VXV VORTAC R-053 to 4100"), is
        outbound. `sense` is one printed before the radial ("track outbound
        on HOM VOR/DME R-210").
        """
        navaid, radial, direction, airways, bearing = self._radial_course()
        direction = self._one_sense(sense, direction)
        if direction is None and self._just_reached(navaid):
            direction = True
        altitude, until = self._track_end(navaid, direction, bearing)
        outbound = self._outbound(direction, navaid, until)
        return Radial(
            navaid,
            radial,
            outbound,
            until,
            altitude=altitude,
            airways=airways,
            bearing=bearing,
        )

    def _one_sense(self, before: bool | None, after: bool | None) -> bool | None:
        """A radial's sense, printed before it or after it but not both ways."""
        if None not in (before, after) and before != after:
            raise self._error("radial sense printed both ways")
        return after if before is None else before

    def _track_end(
        self, navaid: NavaidRef, outbound: bool | None, bearing: bool
    ) -> tuple[Altitude | None, Until | None]:
        """The radial's end, as `_radial_end`; a bearing or course to its
        navaid that prints no other end ends there: "via 281° bearing to ILI
        NDB"."""
        altitude, until = self._radial_end(navaid)
        if bearing and outbound is False and until is None:
            until = AtFix(navaid)
        return altitude, until

    def _radial_end(self, navaid: NavaidRef) -> tuple[Altitude | None, Until | None]:
        """radial-end := [altitude-before-fix] (fix-to-cross | [[","] ["then"]
        (fix-distance | until) [altitude-after-fix]]) | "to airway MEA", the
        comma or "then" only before the radial's own navaid

        Returns the altitude climbed to on the way and the terminator. Past
        a fix or DME distance, a trailing altitude ("R-090 to VXV VORTAC to
        5000") is climbed to on the way there, as a leading one is. The
        radial's own navaid, set off by a comma or "then" ("on DDY R-202, to
        DDY VOR/DME", "R-090 then to VXV VORTAC"), is where the radial ends:
        nothing but the radial leads to it.
        """
        if self._accept("to", "airway", "mea"):
            return None, AirwayMea()
        altitude = self._altitude_before_fix()
        if (crossed := self._fix_to_cross()) is not None:
            return altitude, AtFix(crossed)
        lead = int(self._peek(",")) + int(
            self._peek("then", offset=int(self._peek(",")))
        )
        if lead and self._peek("to", offset=lead) and self._peek_same(navaid, lead + 1):
            self._index += lead
        until = self._radial_until(navaid)
        if altitude is None and isinstance(until, AtFix | Dme):
            altitude = self._altitude_after_fix()
        return altitude, until

    def _radial_until(self, navaid: NavaidRef) -> Until | None:
        """radial-until := fix-distance | until | "direct" navaid, the radial's
        own navaid, which "to" would name as well ("via SJC R-121 direct SJC
        VOR/DME")."""
        if self._peek_fix_distance():
            return self._fix_distance(navaid)
        if self._peek("direct") and self._peek_same(navaid, 1):
            self._expect("direct")
            return AtFix(self._target())
        return self._until()

    def _peek_fix_distance(self) -> bool:
        fix = self._token(1)
        return (
            self._peek("to")
            and fix is not None
            and is_ident_word(fix.text)
            and len(fix.text) == FIX_LENGTH
            and self._peek("/", offset=2)
            and self._peek_number(3)
            and self._peek("dme", offset=4)
        )

    def _peek_number(self, offset: int) -> bool:
        token = self._token(offset)
        return token is not None and bool(NUMBER.fullmatch(token.text))

    def _fix_distance(self, navaid: NavaidRef) -> Dme:
        """fix-distance := "to" FIX "/" nn.n "DME", a fix named by its distance
        alone, from the radial's own navaid: "RIL VOR/DME R-083 to ZOBAK/7.41
        DME"."""
        self._expect("to")
        fix = FixRef(self._next().text)
        self._expect("/")
        nm = self._number()
        self._expect("dme")
        return Dme(NavaidRef(navaid.ident), nm, fix)

    def _fix_to_cross(self) -> NavaidRef | FixRef | None:
        """fix-to-cross := the fix of a following "to cross" fix-crossing
        ("on COE R-360 to cross COE VOR/DME at or above 9000"), where the
        radial ends; the crossing itself is read after the leg. ``None`` when
        no fix crossing follows, as before "to cross ABC R-123"."""
        if not (self._peek("to", "cross") and self._peek_navaid(2)):
            return None
        start = self._index
        self._index += 2
        try:
            crossed = self._target()
            at = self._peek("at")
        except ParseError:
            return None
        finally:
            self._index = start
        return crossed if at else None

    def _peek_same(self, navaid: NavaidRef, offset: int) -> bool:
        """Whether `navaid`'s ident comes next, after `offset` tokens."""
        token = self._token(offset)
        return token is not None and token.text == navaid.ident

    def _altitude_after_fix(self) -> Altitude | None:
        """altitude-after-fix := to-altitude, after an until naming a fix or
        DME distance."""
        if self._peek("to") and self._peek_integer(1):
            return self._to_altitude()
        return None

    def _altitude_before_fix(self) -> Altitude | None:
        """altitude-before-fix := to-altitude, before an until naming a fix or
        DME distance: "R-009 to 3000 to IPL VORTAC" ends at the fix, climbing
        to the altitude on the way."""
        if not (
            self._peek("to")
            and self._peek_integer(1)
            and self._peek("to", offset=2)
            and self._peek_navaid(3)
        ):
            return None
        return self._to_altitude()

    def _just_reached(self, navaid: NavaidRef) -> bool:
        return self._last_fix is not None and _same_facility(self._last_fix, navaid)

    def _intercept(self) -> Radial:
        """intercept := ["to"] ("intercept" | "join") and-fly-on radial-leg, a
        radial joined on no printed heading: "climbing left turn to intercept
        PUB R-274 to PUB VORTAC", "...all aircraft, intercept FHU VOR/DME R-021
        ..."."""
        self._accept("to")
        self._expect_any(*_INTERCEPT_WORDS)
        return dataclasses.replace(self._radial_leg(self._and_fly_on()), intercept=True)

    def _and_fly_on(self) -> bool | None:
        """and-fly-on := ["and" ("climb" | "track" | "proceed") ["outbound" |
        "inbound"] "on"], between "intercept" and the radial it flies:
        "to intercept and track outbound on HOM VOR/DME R-210". Returns the
        sense it prints, if any."""
        if not (self._peek("and") and self._peek_any_of(_FLY_ON_WORDS, 1)):
            return None
        self._expect("and")
        self._next()
        sense = None
        if self._accept("outbound"):
            sense = True
        elif self._accept("inbound"):
            sense = False
        self._expect("on")
        return sense

    def _radial_course(
        self,
    ) -> tuple[NavaidRef, int, bool | None, tuple[str, ...], bool]:
        """radial-course := ["the"] (navaid "R-nnn" ["(" airways ")"]
        ["outbound" | "inbound" | bound] | bearing-course)

        Returns the navaid, the radial, whether it is flown outbound (``None``
        when not printed), the airways printed as running along it ("PXR
        R-260 (V16) westbound") and whether it is printed as a bearing or
        course.
        """
        self._accept("the")
        if self._peek_bearing_course():
            navaid, radial, outbound = self._bearing_course()
            return navaid, radial, outbound, (), True
        navaid = self._navaid()
        radial = self._radial()
        airways = self._radial_airways()
        if self._accept("outbound"):
            return navaid, radial, True, airways, False
        if self._accept("inbound"):
            return navaid, radial, False, airways, False
        if self._peek_bound():
            return navaid, radial, self._bound_outbound(radial), airways, False
        return navaid, radial, None, airways, False

    def _radial_airways(self) -> tuple[str, ...]:
        if not (self._peek("(") and self._peek_airway(1)):
            return ()
        self._expect("(")
        airways = self._airways()
        self._expect(")")
        return airways

    def _peek_bearing_course(self, offset: int = 0) -> bool:
        """``bearing 054°``, ``course 234°``, ``281° bearing`` or ``013°course``."""
        if self._peek_any_of(_TRACK_WORDS, offset):
            return self._peek_integer(offset + 1)
        word = offset + (2 if self._peek("°", offset=offset + 1) else 1)
        return self._peek_integer(offset) and self._peek_any_of(_TRACK_WORDS, word)

    def _bearing_course(self) -> tuple[NavaidRef, int, bool]:
        """bearing-course := (("bearing" | "course") nnn ["°"] | nnn ["°"]
        ("bearing" | "course")) ("from" | "to") navaid

        A magnetic bearing or course from a navaid is its radial flown
        outbound; one to it, the reciprocal radial flown inbound: "on
        bearing 054° from ADK NDB/DME", "via 281° bearing to ILI NDB". One
        naming neither ("on course 250°") gives no sense, so it is refused.
        Returns the navaid, the radial and whether it is flown outbound.
        """
        if self._accept_any(*_TRACK_WORDS):
            course = self._compass_heading()
        else:
            course = self._compass_heading()
            self._expect_any(*_TRACK_WORDS)
        outbound = self._accept("from")
        if not (outbound or self._accept("to")):
            raise self._error("bearing or course from or to no navaid")
        navaid = self._navaid()
        return navaid, course if outbound else _reciprocal(course), outbound

    def _bound_outbound(self, radial: int) -> bool:
        """A direction of flight printed after the radial in place of "inbound"
        or "outbound" ("R-350 southbound"): whether it is outbound. It must lie
        within 67.5° of one way along the radial, so that neither the compass
        point's coarseness nor magnetic variation can flip it."""
        start = self._index
        outbound = _bound_sense(self._bound(), radial)
        if outbound is None:
            self._index = start
            raise self._error("direction of flight across the radial")
        return outbound

    def _peek_bound_on_radial(self) -> bool:
        """``southbound on PYE R-349``."""
        token = self._token()
        if token is None or not self._peek_bound():
            return False
        on = 1 if token.lower in BOUND_WORDS else 2
        return self._peek("on", offset=on) and self._peek_navaid(on + 1)

    def _bound_on_radial(self) -> Radial:
        """bound-on-radial := bound "on" radial-leg, the direction of flight
        giving the radial its sense as one printed after it does: "before
        proceeding southbound on PYE R-349 to PYE VOR/DME"."""
        start = self._index
        bound = self._bound()
        self._expect("on")
        leg = self._radial_leg()
        outbound = _bound_sense(bound, leg.radial)
        if outbound is None:
            self._index = start
            raise self._error("direction of flight across the radial")
        if leg.outbound is not None and leg.outbound != outbound:
            raise self._error("radial sense printed both ways")
        return dataclasses.replace(leg, outbound=outbound)

    def _radial(self) -> int:
        token = self._token()
        if token is None or not re.fullmatch(r"R-\d+", token.text):
            raise self._unmatched()
        self._index += 1
        return int(token.text.removeprefix("R-"))

    def _outbound(
        self, direction: bool | None, navaid: NavaidRef, until: Until | None
    ) -> bool | None:
        """As printed; a radial flown to its own navaid is inbound; otherwise
        ``None``, for the grammar or the drawing to settle."""
        to_navaid = isinstance(until, AtFix) and _same_facility(until.target, navaid)
        if direction and to_navaid:
            raise self._error("radial flown outbound to its own navaid")
        if direction is not None:
            return direction
        return False if to_navaid else None

    # --- Airways -----------------------------------------------------------

    def _peek_airway(self, offset: int = 0) -> bool:
        token = self._token(offset)
        if token is None:
            return False
        return bool(_AIRWAY.fullmatch(token.text)) or (
            token.text in _AIRWAY_LETTERS
            and self._peek("-", offset=offset + 1)
            and self._peek_integer(offset + 2)
        )

    def _airways(self) -> tuple[str, ...]:
        """airways := joint-airway ("/" joint-airway)*, airways sharing one
        course: "V-23/T-261"."""
        airways = self._joint_airway()
        while self._peek("/") and self._peek_airway(1):
            self._expect("/")
            airways += self._joint_airway()
        return airways

    def _joint_airway(self) -> tuple[str, ...]:
        """joint-airway := designator ("-" nnn)*, each number another airway
        of the designator's letter: "V107-301" is V107 and V301.

        designator := "V23" | "V" "-" nnn, and so for T, J and Q.
        """
        if not self._peek_airway():
            raise self._unmatched()
        token = self._next()
        if _AIRWAY.fullmatch(token.text):
            first = token.text
        else:
            self._expect("-")
            first = f"{token.text}{self._integer()}"
        airways = [first]
        while self._peek("-") and self._peek_integer(1):
            self._expect("-")
            airways.append(f"{first[0]}{self._integer()}")
        return tuple(airways)

    def _peek_airway_leg(self, offset: int = 0) -> bool:
        """``westbound on V326``."""
        token = self._token(offset)
        if token is None or not self._peek_bound(offset):
            return False
        on = offset + (1 if token.lower in BOUND_WORDS else 2)
        return self._peek("on", offset=on) and self._peek_airway(on + 1)

    def _airway_legs(self) -> AirwayLeg | AirwayAlternatives:
        """airway-legs := airway-leg ("or" airway-leg)*, one airway leg or
        alternatives each flown from where the route has reached: "westbound
        on V326 to GINNA or eastbound on V186 to DARTS"."""
        legs = [self._airway_leg()]
        while self._peek("or") and self._peek_airway_leg(1):
            self._expect("or")
            legs.append(self._airway_leg())
        return legs[0] if len(legs) == 1 else AirwayAlternatives(tuple(legs))

    def _airway_leg(self) -> AirwayLeg:
        """airway-leg := bound "on" airways "to" target"""
        bound = self._bound()
        self._expect("on")
        airways = self._airways()
        self._expect("to")
        return AirwayLeg(airways, bound, AtFix(self._target()))

    # --- Leg terminators ---------------------------------------------------

    def _until(self) -> Until | None:
        """until := "to" (altitude | cross-radial | dme | target) | until-altitude"""
        if self._peek_until_altitude():
            return self._until_altitude()
        if not self._peek("to"):
            return None
        if self._peek_integer(1):
            altitude = self._to_altitude()
            if self._peek("to"):
                raise self._error('unsupported "to <alt> to <fix>" double terminator')
            return altitude
        if self._peek("to", "cross"):
            return self._cross_radial()
        if self._peek_dme():
            return self._dme()
        if self._peek_fix_dme():
            return self._fix_dme()
        self._expect("to")
        return AtFix(self._target())

    def _to_altitude(self) -> Altitude:
        """to-altitude := "to" nnnn ["or above"]

        "Or above" makes the altitude a minimum, as "at or above" does."""
        start = self._position()
        self._expect("to")
        feet = self._integer()
        kind = (
            AltitudeKind.AT_OR_ABOVE if self._accept("or", "above") else AltitudeKind.TO
        )
        return Altitude(feet, kind, self._slice_from(start))

    def _peek_until_altitude(self) -> bool:
        offset = int(self._peek(","))
        if self._peek("until", "reaching", offset=offset):
            return self._peek_integer(offset + 2)
        return offset == 0 and self._peek("until") and self._peek_integer(1)

    def _until_altitude(self) -> Altitude:
        """until-altitude := "until" nnnn | [","] "until reaching" nnnn, a
        climb-to altitude: "climb on heading 208° until 5500", "climb heading
        136° and ECS VOR R-143, until reaching 5500, thence…"."""
        self._accept(",")
        start = self._position()
        self._expect("until")
        self._accept("reaching")
        feet = self._integer()
        return Altitude(feet, AltitudeKind.TO, self._slice_from(start))

    def _cross_radial(self) -> CrossRadial:
        """cross-radial := "to cross" navaid "R-nnn" """
        self._expect("to", "cross")
        return CrossRadial(self._navaid(), self._radial())

    def _peek_dme(self) -> bool:
        ident, distance = self._token(1), self._token(2)
        return (
            ident is not None
            and is_ident_word(ident.text)
            and distance is not None
            and bool(NUMBER.fullmatch(distance.text))
            and self._peek("dme", offset=3)
        )

    def _peek_fix_dme(self) -> bool:
        fix = self._token(1)
        slash = 3 if self._peek("int", offset=2) else 2
        return (
            fix is not None
            and is_ident_word(fix.text)
            and len(fix.text) == FIX_LENGTH
            and self._peek("/", offset=slash)
            and self._peek_navaid(slash + 1)
        )

    def _fix_dme(self) -> Dme:
        """fix-dme := "to" FIX ["INT"] "/" navaid-ident [type] nn.n "DME" """
        self._expect("to")
        fix = FixRef(self._next().text)
        self._accept("int")
        self._expect("/")
        ident = self._ident()
        self._navaid_type()
        nm = self._number()
        self._expect("dme")
        return Dme(NavaidRef(ident), nm, fix)

    def _dme(self) -> Dme:
        """dme := "to" navaid-ident nn.n "DME" """
        self._expect("to")
        if len(self._token().text) > _MAX_DME_IDENT_LENGTH:
            raise self._error("DME from a fix")
        navaid = NavaidRef(self._next().text)
        nm = self._number()
        self._expect("dme")
        return Dme(navaid, nm)

    # --- Sector branches ---------------------------------------------------

    def _peek_sector_branch(self) -> bool:
        lead = int(self._peek("all"))
        return self._peek("aircraft", "departing", offset=lead) or self._peek(
            "departures", "via"
        )

    def _sector_branch(self) -> SectorBranch:
        """sector-branch := branch-lead fix-sectors [","] on-course
        ("." | ";" | ",") other-branch

        on-course := "climb on course" | "climbing" turn-word "turn on course"

        "Aircraft departing MZB VORTAC R-180 CW R-360 climb on course. All
        others climb in MZB VORTAC holding pattern ...": the sectors are of
        the fix the route has just reached, and no sector climbs to an
        altitude of its own. A lead whose sectors do not read is unmatched
        from its first word.
        """
        reached, start = self._last_fix, self._index
        try:
            fix, sectors, radials = self._fix_sectors()
        except ParseError:
            self._index = start
            raise self._unmatched() from None
        if reached is None or not _same_facility(reached, fix):
            self._index = start
            raise self._error("sector branch at a fix not just reached")
        self._accept(",")
        turn = self._on_course_turn()
        self._expect_any(".", ";", ",")
        self._last_fix = fix
        others = self._other_branch(fix, sectors, radials)
        return SectorBranch(fix, sectors, radials, others, turn)

    def _fix_sectors(
        self,
    ) -> tuple[NavaidRef | FixRef, tuple[HeadingSector, ...], bool]:
        """fix-sectors := branch-lead target (("heading" | "hdg") sector
        | radial-sector ("and" radial-sector)* | "on radials" sector)

        branch-lead := ["all"] "aircraft departing" ["on"] | "departures via"

        Returns the fix, its sectors, and whether they are radials.
        """
        if not self._accept("departures", "via"):
            self._accept("all")
            self._expect("aircraft", "departing")
            self._accept("on")
        fix = self._target()
        if self._accept_any("heading", "hdg"):
            return fix, (self._sector(),), False
        if not isinstance(fix, NavaidRef):
            raise self._error("radial of a fix")
        if self._accept("on", "radials"):
            return fix, (self._sector(),), True
        sectors = [self._radial_sector()]
        while self._accept("and"):
            sectors.append(self._radial_sector())
        return fix, tuple(sectors), True

    def _radial_sector(self) -> HeadingSector:
        """radial-sector := "R-nnn" sense ["to"] "R-nnn", e.g. "R-240 CW to
        R-080"."""
        start = self._compass_radial()
        clockwise = self._clockwise()
        self._accept("to")
        return HeadingSector(start, self._compass_radial(), clockwise)

    def _compass_radial(self) -> int:
        radial = self._radial()
        if radial > MAX_HEADING:
            self._index -= 1
            raise self._unmatched()
        return radial

    def _on_course_turn(self) -> Turn | None:
        """The turn printed onto the course, if any."""
        if self._accept("climb", "on", "course"):
            return None
        self._expect("climbing")
        direction = self._turn_direction()
        if direction is None:
            raise self._unmatched()
        self._expect("on", "course")
        return direction

    def _other_branch(
        self,
        fix: NavaidRef | FixRef,
        sectors: tuple[HeadingSector, ...],
        radials: bool,
    ) -> tuple[Leg, ...]:
        """other-branch := ("all others" | "all other aircraft") [","] legs
        | fix-sectors legs, naming that fix and exactly the courses `sectors`
        leave out: "Departures via GUP R-190 CW R-242 climb on course.
        Departures via GUP R-243 CW R-189 climb in GUP holding pattern ...".

        The legs are flown from the fix and end the sentence, which names no
        sector of its own: "to cross PDZ VORTAC at or above: R-141 CW R-230
        4000, ..." climbs to an altitude by sector.
        """
        if self._accept("all", "others") or self._accept("all", "other", "aircraft"):
            self._accept(",")
        else:
            start = self._index
            other, named, named_radials = self._fix_sectors()
            if (
                not _same_facility(other, fix)
                or named_radials != radials
                or _headings(*named) != _ALL_HEADINGS - _headings(*sectors)
            ):
                self._index = start
                raise self._error("other branch not the sectors' complement")
        if (sector := self._next_radial_sector()) is not None:
            self._index = sector
            raise self._error("altitude by sector")
        legs = self._legs([self._leg()])
        if not self._follows_period() or any(
            isinstance(leg, Thence | SectorBranch) for leg in legs
        ):
            raise self._error("other branch not ending its sentence")
        return legs

    def _next_radial_sector(self) -> int | None:
        """The index of the first radial sector ("R-141 CW R-230") before the
        end of the sentence, if any."""
        offset = 0
        while (token := self._token(offset)) is not None and token.text != ".":
            if re.fullmatch(r"R-\d+", token.text) and self._peek_any_of(
                _SENSES, offset + 1
            ):
                return self._index + offset
            offset += 1
        return None

    # --- Holding -----------------------------------------------------------

    def _climb_in_hold(
        self, leading: Altitude | EnrouteAltitude | None = None
    ) -> ClimbInHold:
        """in-hold := hold-fix [hold-until] [[","] hold-spec [","]] [[","] hold-until]

        The comma before the last hold-until is read only after a hold-spec or
        before "to cross" or "to depart".

        The hold's fix is whichever of these the text names, and they must
        agree: before "holding pattern", inside the hold-spec ("(GKN VOR/DME
        hold northwest, ...)"), the fix crossed ("to cross BRK VOR/DME at or
        above ..."), or else the fix the previous leg reached.
        `leading` is an altitude read before "in", as after "continue climb".
        """
        named = self._hold_fix()
        until, crossed = self._hold_until()
        if until is not None and named is None and self._peek_hold_at():
            self._expect("at")
            named = self._target()
        spec_fix, hold = None, None
        if self._peek("(") or self._peek(",", "("):
            self._accept(",")
            spec_fix, hold = self._hold_spec()
            if until is None and self._peek(",") and self._peek_hold_until(1):
                self._accept(",")
        if until is None:
            if self._peek(",", "to", "cross") or self._peek(",", "to", "depart"):
                self._expect(",")
            until, crossed = self._hold_until()
        if leading is not None:
            if until is not None:
                raise self._error("hold with two altitudes")
            until = leading
        fix = self._one_hold_fix(named, spec_fix, crossed)
        return ClimbInHold(fix, hold, until)

    def _peek_hold_at(self) -> bool:
        """``at OAB VOR/DME`` after a hold's altitude."""
        return self._peek("at") and self._peek_navaid(1)

    def _hold_fix(self) -> NavaidRef | FixRef | None:
        """hold-fix := ("-in-hold" | "in hold") [named-hold]
        | ("-in-holding" | "in holding") ["pattern"] | named-hold

        named-hold := "in" ["the"] target "holding pattern"

        e.g. "climb-in-hold in FHR NDB holding pattern", "climb in holding
        (SW, ...)". ``None`` when the text names no fix here.
        """
        if self._accept("-", "in", "-", "hold") or self._accept("in", "hold"):
            return self._named_hold() if self._peek("in") else None
        if self._accept("-", "in", "-", "holding") or self._accept("in", "holding"):
            self._accept("pattern")
            return None
        return self._named_hold()

    def _named_hold(self) -> NavaidRef | FixRef:
        """named-hold := "in" ["the"] target ["/" nn.n "DME"] "holding pattern",
        the distance after a fix restating where it lies ("SATUE/12.00 DME")."""
        self._expect("in")
        self._accept("the")
        fix = self._target()
        if isinstance(fix, FixRef) and self._peek_dme_after_fix():
            self._index += 3
        self._expect("holding", "pattern")
        return fix

    def _peek_dme_after_fix(self) -> bool:
        return self._peek("/") and self._peek_number(1) and self._peek("dme", offset=2)

    def _and_hold(self) -> ClimbInHold | None:
        """and-hold := ("and hold" [hold-spec] | hold-spec)
        (["," | "."] continue-climb | ↓)

        "... to MQO VORTAC and hold, continue climb in MQO holding pattern
        (...) to ...": one climb in hold at the fix the route has just
        reached, its pattern given by either phrase, or by both alike. The
        hold-spec may follow the fix alone: "direct FAI (hold south, right
        turn, 348° inbound) continue climb in hold to 5000".

        ↓: before "thence" ("direct INW VORTAC and hold, thence...") the hold
        is announced for the shared tail to fly, and ``None`` returned; the
        tail must open with a climb in hold at that fix
        (`_require_announced_holds`).
        """
        reached = self._last_fix
        self._accept("and", "hold")
        spec_fix, hold = self._hold_spec() if self._peek("(") else (None, None)
        if reached is None:
            raise self._error("hold without a preceding fix")
        if self._peek_thence():
            self._announced_holds.append((self._one_hold_fix(reached, spec_fix), hold))
            return None
        if not self._accept(",") and self._peek(".", "continue", "climb"):
            self._expect(".")
        if not self._peek("continue"):
            raise self._unmatched()
        climb = self._continue_climb_in_hold()
        fix = self._one_hold_fix(reached, spec_fix, climb.fix)
        if None not in (hold, climb.hold) and hold != climb.hold:
            raise self._error("hold specified twice, differently")
        return dataclasses.replace(climb, fix=fix, hold=hold or climb.hold)

    def _one_hold_fix(self, *named: NavaidRef | FixRef | None) -> NavaidRef | FixRef:
        fixes = [fix for fix in named if fix is not None]
        if any(not _same_facility(fix, fixes[0]) for fix in fixes):
            raise self._error("hold crossing names a different fix")
        if fixes:
            return fixes[0]
        if self._last_fix is None:
            raise self._error("climb in hold without a preceding fix")
        return self._last_fix

    def _hold_until(
        self,
    ) -> tuple[Altitude | EnrouteAltitude | None, NavaidRef | FixRef | None]:
        """hold-until := "to" (nnnn | enroute | altitude-constraint)
        | "until" altitude-constraint
        | "to" ("cross" | "depart") <fix> altitude-constraint

        Returns the altitude and the fix crossed, if one is named.
        """
        if not self._peek_hold_until():
            return None, None
        if self._peek("to") and self._peek_integer(1):
            return self._to_altitude(), None
        if self._peek("to") and self._peek_enroute(1):
            start = self._position()
            self._expect("to")
            return self._enroute(AltitudeKind.TO, start), None
        if self._accept("until") or self._peek("to", "at"):
            self._accept("to")
            return self._altitude_constraint(), None
        self._expect("to")
        self._expect_any(*_CROSSINGS)
        crossed = self._target()
        return self._altitude_constraint(), crossed

    def _peek_hold_until(self, offset: int = 0) -> bool:
        return (
            self._peek("to", offset=offset)
            and (
                self._peek_integer(offset + 1)
                or self._peek_enroute(offset + 1)
                or self._peek_any_of(_CROSSINGS, offset + 1)
                or self._peek("at", "or", offset=offset + 1)
            )
        ) or self._peek("until", "at", offset=offset)

    def _altitude_constraint(self) -> Altitude | EnrouteAltitude:
        """altitude-constraint := "at" ["or" ("above" | "below")] (nnnn ["MSL"]
        ["or" enroute] | enroute)"""
        start = self._position()
        self._expect("at")
        kind = AltitudeKind.AT
        if self._accept("or", "above"):
            kind = AltitudeKind.AT_OR_ABOVE
        elif self._accept("or", "below"):
            kind = AltitudeKind.AT_OR_BELOW
        if self._peek_enroute():
            return self._enroute(kind, start)
        feet = self._integer()
        self._accept("msl")
        if self._peek("or") and self._peek_enroute(1):
            self._expect("or")
            return dataclasses.replace(self._enroute(kind, start), feet=feet)
        return Altitude(feet, kind, self._slice_from(start))

    def _peek_enroute(self, offset: int = 0) -> bool:
        return self._peek_any_of(ENROUTE_MINIMUMS, offset + self._enroute_leads(offset))

    def _enroute_leads(self, offset: int = 0) -> int:
        """How many words of ``["the"] ["airway" | "appropriate"]`` come next."""
        leads = int(self._peek("the", offset=offset))
        return leads + int(self._peek_any_of(ENROUTE_LEADS, offset + leads))

    def _peek_any_of(self, words: frozenset[str], offset: int = 0) -> bool:
        token = self._token(offset)
        return token is not None and token.lower in words

    def _enroute(self, kind: AltitudeKind, start: int) -> EnrouteAltitude:
        """enroute := ["the"] ["airway" | "appropriate"] minimum (("/" | "or")
        minimum)* ["or assigned altitude"] [("for" ["the"] ("route"
        | "direction") "of flight") | "of intended route"]

        minimum := "MEA" | "MCA" | "MOCA"
        """
        self._index += self._enroute_leads()
        names = [self._next().text.upper()]
        while (self._peek("/") or self._peek("or")) and self._peek_any_of(
            ENROUTE_MINIMUMS, 1
        ):
            self._index += 1
            names.append(self._next().text.upper())
        self._accept("or", "assigned", "altitude")
        if self._accept("for"):
            self._accept("the")
            self._expect_any("route", "direction")
            self._accept("of", "flight")
        elif self._peek("of", "intended"):
            self._expect("of", "intended", "route")
        return EnrouteAltitude(tuple(names), kind, self._slice_from(start))

    def _hold_spec(self) -> tuple[NavaidRef | FixRef | None, HoldSpec]:
        """hold-spec := "(" [target] ["hold" [","]] compass [","] hold-turns [","]
        nnn ["°"] [","] ["bearing"] "inbound" ")"

        The commas are sometimes left out or doubled ("right turns 147°
        Inbound", "258°, inbound"); an NDB's inbound course may be printed
        as its bearing ("104° bearing inbound"). A side that disagrees with
        the inbound course's reciprocal contradicts the course. Returns the
        fix named inside the parentheses, if any, and the hold.
        """
        start = self._index
        self._expect("(")
        fix = None
        if self._peek_navaid() and not self._peek_any_of(frozenset(COMPASS_WORDS)):
            fix = self._target()
        if self._accept("hold"):
            self._accept(",")
        direction = self._compass()
        self._accept(",")
        turns = self._hold_turns()
        self._accept(",")
        inbound = self._integer()
        self._accept("°")
        self._accept(",")
        self._accept("bearing")
        self._expect("inbound", ")")
        if not _side_agrees(direction, inbound):
            self._index = start
            raise self._error("hold side contradicts its inbound course")
        return fix, HoldSpec(direction, turns, inbound)

    def _compass(self) -> Compass8:
        token = self._token()
        if token is None or token.lower not in COMPASS_WORDS:
            raise self._unmatched()
        self._index += 1
        return COMPASS_WORDS[token.lower]

    def _hold_turns(self) -> Turn:
        """hold-turns := "RT" | "LT" | ("left" | "right") ("turn" | "turns")"""
        token = self._token()
        if token is not None and token.lower in _TURN_ABBREVIATIONS:
            self._index += 1
            return _TURN_ABBREVIATIONS[token.lower]
        if token is None or token.lower not in _TURN_WORDS:
            raise self._unmatched()
        self._index += 1
        if not self._accept_any("turn", "turns"):
            raise self._unmatched()
        return _TURN_WORDS[token.lower]

    # --- Navaids and fixes -------------------------------------------------

    def _peek_navaid(self, offset: int = 0) -> bool:
        token = self._token(offset)
        return token is not None and is_ident_word(token.text)

    def _navaid(self) -> NavaidRef:
        target = self._target()
        if not isinstance(target, NavaidRef):
            raise self._error("radial of a fix")
        return target

    def _target(self) -> NavaidRef | FixRef:
        """target := (NAME+ | Name+) "(" IDENT ")" [type] | IDENT [type]
        | FIX ["INT" | "intersection"] | NAME+ type

        "INT" or "intersection" after a five-letter name marks it as a fix.
        """
        start = self._position()
        words = self._uppercase_words() or self._name_before_ident()
        if not words:
            raise self._unmatched()
        if self._peek_parenthesized_ident():
            self._expect("(")
            ident = self._ident()
            self._expect(")")
            return NavaidRef(ident, self._navaid_type(), " ".join(words))
        if (
            len(words) == 1
            and len(words[0]) == FIX_LENGTH
            and self._accept("intersection")
        ):
            return FixRef(words[0])
        if words[-1] == INTERSECTION and len(words) == 2:
            words.pop()
            if len(words[0]) != FIX_LENGTH:
                self._index -= 1
                raise self._unmatched()
            return FixRef(words[0])
        navaid_type = self._navaid_type()
        if len(words) == 1 and len(words[0]) <= _MAX_IDENT_LENGTH:
            return NavaidRef(words[0], navaid_type)
        if len(words) == 1 and len(words[0]) == FIX_LENGTH and navaid_type is None:
            return FixRef(words[0])
        if navaid_type is not None:
            return self._named_navaid(" ".join(words), navaid_type, start)
        raise ParseError(
            f'unmatched phrase "{phrase_signature(" ".join(words))}"',
            " ".join(words),
            start,
        )

    def _peek_parenthesized_ident(self) -> bool:
        """``(LIN)``, as against the ``(hold ...)`` that follows a fix."""
        ident = self._token(1)
        return (
            self._peek("(")
            and (ident is None or is_ident_word(ident.text))
            and not self._peek("hold", offset=1)
        )

    def _name_before_ident(self) -> list[str]:
        """A navaid name printed in mixed case, only before its ident in
        parentheses: "Linden (LIN) VOR/DME"."""
        offset = 0
        while (token := self._token(offset)) is not None and _NAME_WORD.fullmatch(
            token.text
        ):
            offset += 1
        if not (offset and self._peek("(", offset=offset)):
            return []
        ident = self._token(offset + 1)
        if not (
            ident is not None
            and is_ident_word(ident.text)
            and self._peek(")", offset=offset + 2)
        ):
            return []
        return [self._next().text for _ in range(offset)]

    def _uppercase_words(self) -> list[str]:
        words = []
        while self._peek_navaid():
            words.append(self._next().text)
        return words

    def _ident(self) -> str:
        token = self._token()
        if token is None or not (
            is_ident_word(token.text) and len(token.text) <= _MAX_IDENT_LENGTH
        ):
            raise self._unmatched()
        self._index += 1
        return token.text

    def _peek_navaid_type(self, offset: int = 0) -> bool:
        token = self._token(offset)
        return token is not None and token.lower in NAVAID_TYPE_WORDS

    def _navaid_type(self) -> NavaidType | None:
        for words, navaid_type in _NAVAID_TYPES:
            if self._accept(*words):
                return navaid_type
        return None

    def _named_navaid(
        self, name: str, navaid_type: NavaidType, start: int
    ) -> NavaidRef:
        """A navaid named without an ident, resolved by an earlier mention."""
        known = self._known_navaids.get(name)
        if known is None or known.type != navaid_type:
            phrase = f"{name} {navaid_type.value}"
            raise ParseError("navaid without ident", phrase, start)
        return known


MINIMUM_CLIMB = (("min", ".", "climb"), ("min", "climb"), ("minimum", "climb"))
RANGE_ALTERNATIVES = (
    ("all", "other", "courses"),
    ("all", "other", "headings"),
    ("or", "climb"),
    ("or", "climbing"),
    *(("or", *words) for words in MINIMUM_CLIMB),
)
_ALL_HEADINGS = frozenset(range(360))


def _headings(*sectors: HeadingSector) -> frozenset[int]:
    """The whole-degree headings the sectors sweep, ends included, with 360
    counted as 0."""
    swept = set()
    for sector in sectors:
        first, last = (
            (sector.start, sector.end)
            if sector.clockwise
            else (sector.end, sector.start)
        )
        swept.update((first + step) % 360 for step in range((last - first) % 360 + 1))
    return frozenset(swept)


def _names_sixteenth_point(cardinal: Compass8, intercardinal: Compass8) -> bool:
    """Whether "<cardinal>-<intercardinal>" names a point of the sixteen, as
    "south-southwest" does."""
    return len(cardinal) == 1 and len(intercardinal) == 2 and cardinal in intercardinal


def _bound_sense(bound: Compass8, radial: int) -> bool | None:
    """Whether flying `bound` along `radial` is outbound, or ``None`` when the
    direction lies across the radial, more than 67.5° off both ways."""
    off_outbound = abs((_compass_bearing(bound) - radial + 180) % 360 - 180)
    if off_outbound <= _BOUND_TOLERANCE_DEG:
        return True
    if off_outbound >= 180 - _BOUND_TOLERANCE_DEG:
        return False
    return None


def _compass_bearing(point: Compass8) -> int:
    """``N`` → 0, ``NE`` → 45, … ``NW`` → 315."""
    return list(Compass8).index(point) * 45


def _reciprocal(course: int) -> int:
    """The reciprocal of a magnetic course, from 001 to 360 as radials are
    printed."""
    return (course + 179) % MAX_HEADING + 1


def _speed_restriction_of(leg: Leg) -> SpeedRestriction | None:
    turned = leg.then if isinstance(leg, ClimbingTurn) else leg
    return getattr(turned, "speed", None)


def _flown(leg: Leg) -> bool:
    """Whether `leg` is flown, rather than leaving the procedure or crossing
    the fix already reached."""
    return not isinstance(leg, ProceedOnCourse | Thence | CrossAt)


def _turns_to_altitude(leg: Leg) -> bool:
    """Whether `leg` is a climbing turn whose leg ends at an altitude."""
    return isinstance(leg, ClimbingTurn) and isinstance(
        getattr(leg.then, "until", None), Altitude
    )


def _turned(leg: Leg) -> Leg | None:
    """The leg a climbing turn turns onto, else the leg itself."""
    return leg.then if isinstance(leg, ClimbingTurn) else leg


def _side_agrees(side: Compass8, inbound: int) -> bool:
    """Whether a hold printed on `side` of its fix lies where its inbound
    course puts it, along the course's reciprocal: within half a compass
    point, with margin for a course printed between points. A side a whole
    point off could be a misprint of either, so it contradicts the course."""
    bearing = list(Compass8).index(side) * _COMPASS_POINT_DEG
    return abs((bearing - inbound) % 360 - 180) <= _SIDE_TOLERANCE_DEG


def _ends_at_a_point(leg: Leg) -> TypeGuard[Radial | HeadingAndRadial]:
    """Whether a radial leg ends at a fix or DME distance, which an altitude
    climbed to on the way does not move."""
    return isinstance(leg, Radial | HeadingAndRadial) and isinstance(
        leg.until, AtFix | Dme
    )


def _same_facility(target: NavaidRef | FixRef, navaid: NavaidRef | FixRef) -> bool:
    return target.ident == navaid.ident


def end_fix(leg: Leg) -> NavaidRef | FixRef | None:
    """The fix a leg ends at, or ``None`` when it ends anywhere else."""
    if isinstance(leg, ClimbingTurn):
        return end_fix(leg.then) if leg.then is not None else None
    if isinstance(leg, Direct):
        return leg.target
    if isinstance(leg, ClimbInHold | CrossAt):
        return leg.fix
    match getattr(leg, "until", None):
        case AtFix(target=target):
            return target
        case Dme(fix=fix):
            return fix
    return None


def ends_on_course(legs: Sequence[Leg]) -> bool:
    """Whether the route ends by proceeding on course."""
    return bool(legs) and isinstance(legs[-1], ProceedOnCourse)
