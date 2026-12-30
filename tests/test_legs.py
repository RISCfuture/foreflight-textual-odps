"""Leg wordings read by `odp_kml.legs`, each from a published procedure."""

import pytest

from odp_kml.grammar import (
    ParseError,
    parse_departure_procedure,
    parse_procedure,
    parse_vcoa,
)
from odp_kml.normalize import normalize
from odp_kml.procedure import (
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
    NavaidRef,
    NavaidType,
    ProceedOnCourse,
    Radial,
    RadialSense,
    RunwayGroup,
    SpeedRestriction,
    StraightAhead,
    Thence,
    Turn,
)
from odp_kml.sections import Sections


def to(feet: int) -> Altitude:
    return Altitude(feet, AltitudeKind.TO, f"to {feet}")


def legs_of(text: str):
    """The runway groups of `text` as printed, normalized as the build does."""
    procedure = parse_departure_procedure(
        normalize(text), airport="XXX", amendment=None
    )
    return procedure.runway_groups


def signature_of(text: str) -> str:
    with pytest.raises(ParseError) as error:
        parse_departure_procedure(normalize(text), airport="XXX", amendment=None)
    return error.value.signature


@pytest.mark.parametrize(
    ("text", "groups"),
    [
        pytest.param(
            "Rwy 2, climbing right turn to intercept SAC R-242 to SAC VORTAC to "
            "2000 before proceeding on course.",
            [
                RunwayGroup(
                    ("2",),
                    (
                        ClimbingTurn(
                            Turn.RIGHT,
                            Radial(
                                NavaidRef("SAC"),
                                242,
                                outbound=False,
                                until=AtFix(NavaidRef("SAC", NavaidType.VORTAC)),
                                altitude=to(2000),
                                intercept=True,
                            ),
                        ),
                        ProceedOnCourse(),
                    ),
                )
            ],
            id="VCB radial",
        ),
        pytest.param(
            "Rwy 13, climb on heading 126° and RBL R-344 to RBL VORTAC to 3000 "
            "before proceeding on course.",
            [
                RunwayGroup(
                    ("13",),
                    (
                        HeadingAndRadial(
                            126,
                            NavaidRef("RBL"),
                            344,
                            outbound=False,
                            until=AtFix(NavaidRef("RBL", NavaidType.VORTAC)),
                            altitude=to(3000),
                        ),
                        ProceedOnCourse(),
                    ),
                )
            ],
            id="RDD heading and radial",
        ),
    ],
)
def test_altitude_after_a_fix_is_climbed_to_on_the_way(text, groups):
    assert legs_of(text) == tuple(groups)


def test_altitude_after_a_fix_and_before_it_is_refused():
    text = (
        "Rwy 2, climbing right turn to intercept SAC R-242 to 1500 to SAC VORTAC "
        "to 2000 before proceeding on course."
    )

    assert signature_of(text) == 'unmatched phrase "to <n> before proceeding"'


def test_altitude_before_a_radial_to_intercept_is_climbed_to_on_the_way():
    text = (
        "Rwy 12, climbing left turn to 3000 to intercept MOD VOR/DME R-264 to MOD "
        "VOR/DME before proceeding on course."
    )

    assert legs_of(text) == (
        RunwayGroup(
            ("12",),
            (
                ClimbingTurn(
                    Turn.LEFT,
                    Radial(
                        NavaidRef("MOD", NavaidType.VOR_DME),
                        264,
                        outbound=False,
                        until=AtFix(NavaidRef("MOD", NavaidType.VOR_DME)),
                        altitude=to(3000),
                        intercept=True,
                    ),
                ),
                ProceedOnCourse(),
            ),
        ),
    )


def test_altitude_and_on_a_radial_is_climbed_to_on_the_radial():
    text = (
        "Rwy 29, climb heading 290° to 1700 then climbing left turn to 5000 and on "
        "the HGR VOR R-270 to HGR VOR before proceeding on course."
    )

    assert legs_of(text) == (
        RunwayGroup(
            ("29",),
            (
                ClimbHeading(290, to(1700)),
                ClimbingTurn(
                    Turn.LEFT,
                    Radial(
                        NavaidRef("HGR", NavaidType.VOR),
                        270,
                        outbound=False,
                        until=AtFix(NavaidRef("HGR", NavaidType.VOR)),
                        altitude=to(5000),
                    ),
                ),
                ProceedOnCourse(),
            ),
        ),
    )


def test_heading_climbing_to_an_altitude_ends_there():
    text = (
        "Rwy 9, climbing right turn heading 110°, climbing to 5000 before "
        "proceeding on course."
    )

    assert legs_of(text) == (
        RunwayGroup(
            ("9",),
            (ClimbingTurn(Turn.RIGHT, ClimbHeading(110, to(5000))), ProceedOnCourse()),
        ),
    )


ROW = (
    "Rwy 35, climbing left turn to 6000 on heading 277° to intercept CME R-323, "
    "upon reaching 6000 proceed on course."
)


def test_upon_reaching_the_altitude_climbed_to_proceeds_on_course():
    assert legs_of(ROW) == (
        RunwayGroup(
            ("35",),
            (
                ClimbingTurn(
                    Turn.LEFT,
                    HeadingAndRadial(
                        277, NavaidRef("CME"), 323, outbound=None, until=to(6000)
                    ),
                ),
                ProceedOnCourse(),
            ),
        ),
    )


def test_upon_reaching_another_altitude_is_refused():
    text = ROW.replace("reaching 6000", "reaching 7000")

    assert signature_of(text) == "upon reaching an altitude the leg does not end at"


def test_speed_limit_until_leaving_an_altitude():
    text = (
        "Rwy 6, climb heading 075° to 4700, do not exceed 210 KIAS until leaving 4000."
    )

    assert legs_of(text) == (
        RunwayGroup(
            ("6",),
            (ClimbHeading(75, to(4700), SpeedRestriction(210, "leaving 4000")),),
        ),
    )


def test_maintain_speed_limit_inside_a_route():
    text = (
        "Rwy 1, climbing right turn heading 144° to 6400, maintain 210 KIAS until "
        "completion of turn, thence...\n... direct LAS VORTAC."
    )

    (group,) = legs_of(text)

    assert group.legs[-1] == Thence()
    assert group.legs[-2].then.speed == SpeedRestriction(210, "completion of turn")


def test_speed_limit_until_established_on_a_heading_printed_number_first():
    text = (
        "Rwy 9, climbing left turn heading 059° to 2200 before proceeding on "
        "course. Do not exceed 180K until established on 059° heading."
    )

    assert legs_of(text) == (
        RunwayGroup(
            ("9",),
            (
                ClimbingTurn(
                    Turn.LEFT,
                    ClimbHeading(
                        59,
                        to(2200),
                        SpeedRestriction(180, "established on 059° heading"),
                    ),
                ),
                ProceedOnCourse(),
            ),
        ),
    )


def test_turn_to_a_radial_turns_onto_it():
    text = (
        "Rwy 8, climb heading 081° to 6900, then climbing left turn to BKE VOR/DME "
        "R-066 to BKE VOR/DME before proceeding on course."
    )

    assert legs_of(text) == (
        RunwayGroup(
            ("8",),
            (
                ClimbHeading(81, to(6900)),
                ClimbingTurn(
                    Turn.LEFT,
                    Radial(
                        NavaidRef("BKE", NavaidType.VOR_DME),
                        66,
                        outbound=False,
                        until=AtFix(NavaidRef("BKE", NavaidType.VOR_DME)),
                    ),
                ),
                ProceedOnCourse(),
            ),
        ),
    )


@pytest.mark.parametrize(
    ("text", "leg"),
    [
        pytest.param(
            "Rwy 3, climbing left turn on DDY R-202, to DDY VOR/DME before "
            "proceeding on course.",
            ClimbingTurn(
                Turn.LEFT,
                Radial(
                    NavaidRef("DDY"),
                    202,
                    outbound=False,
                    until=AtFix(NavaidRef("DDY", NavaidType.VOR_DME)),
                ),
            ),
            id="CPR comma",
        ),
        pytest.param(
            "Rwy 28, climb on heading 282° to intercept VXV VORTAC R-090 then to "
            "VXV VORTAC to 5000 before proceeding on course.",
            HeadingAndRadial(
                282,
                NavaidRef("VXV", NavaidType.VORTAC),
                90,
                outbound=False,
                until=AtFix(NavaidRef("VXV", NavaidType.VORTAC)),
                altitude=to(5000),
            ),
            id="GKT then",
        ),
    ],
)
def test_radial_ends_at_its_own_navaid_set_off_by_a_comma_or_then(text, leg):
    (group,) = legs_of(text)

    assert group.legs == (leg, ProceedOnCourse())


ADK = NavaidRef("ADK", NavaidType.NDB_DME)
ILI = NavaidRef("ILI", NavaidType.NDB)
HLE = NavaidRef("HLE", NavaidType.NDB)


@pytest.mark.parametrize(
    ("text", "leg"),
    [
        pytest.param(
            "Rwy 5, climb on bearing 054° from ADK NDB/DME to 4400.",
            Radial(ADK, 54, outbound=True, until=to(4400), bearing=True),
            id="ADK bearing from",
        ),
        pytest.param(
            "Rwy 7, climbing right turn to 1500 via 090° bearing from ADK NDB/DME.",
            ClimbingTurn(
                Turn.RIGHT,
                Radial(ADK, 90, outbound=True, until=to(1500), bearing=True),
            ),
            id="T11 bearing from after a leading altitude",
        ),
        pytest.param(
            "Rwy 8, climbing right turn via 281° bearing to ILI NDB.",
            ClimbingTurn(
                Turn.RIGHT,
                Radial(ILI, 101, outbound=False, until=AtFix(ILI), bearing=True),
            ),
            id="ILI bearing to ends at the NDB",
        ),
        pytest.param(
            "Rwy 23, climb on course 234° to ADK NDB/DME to 4600.",
            Radial(ADK, 54, outbound=False, until=to(4600), bearing=True),
            id="ADK course to, to an altitude",
        ),
        pytest.param(
            "Rwy 1, climb on 013°course to ILI NDB.",
            Radial(ILI, 193, outbound=False, until=AtFix(ILI), bearing=True),
            id="RUT course printed against its degrees",
        ),
        pytest.param(
            "Rwy 13, climb heading 147° and on 162° course to HLE NDB.",
            HeadingAndRadial(
                147, HLE, 342, outbound=False, until=AtFix(HLE), bearing=True
            ),
            id="SUN heading and course",
        ),
    ],
)
def test_bearing_or_course_is_flown_as_the_navaids_radial(text, leg):
    (group,) = legs_of(text)

    assert group.legs == (leg,)


def test_course_naming_no_navaid_is_refused():
    text = "Rwy 28, climb on course 250° before proceeding on course."

    assert signature_of(text) == "bearing or course from or to no navaid"


def test_radial_does_not_end_at_another_navaid_set_off_by_a_comma():
    text = (
        "Rwy 3, climbing left turn on DDY R-202, to CPR VOR/DME before proceeding "
        "on course."
    )

    assert signature_of(text) == 'unmatched phrase "to <id> vor/"'


def test_climbing_on_a_heading_with_no_turn_is_a_climb():
    text = "Rwy 18, climbing on heading 175° to 4200 before proceeding on course."

    assert legs_of(text) == (
        RunwayGroup(("18",), (ClimbHeading(175, to(4200)), ProceedOnCourse())),
    )


def test_heading_range_may_leave_out_between():
    text = (
        "Rwy 2, climb on a heading 316° CW 052° from DER to 10600 before "
        "proceeding on course."
    )

    assert legs_of(text) == (
        RunwayGroup(
            ("2",),
            (
                HeadingRange((HeadingSector(316, 52, clockwise=True),), to(10600)),
                ProceedOnCourse(),
            ),
        ),
    )


@pytest.mark.parametrize(
    "then",
    [
        "then on a heading between 030° CW to 100° from DER",
        (
            "then proceed on a heading between 030° CW to 100° from DER to avoid "
            "R-7105 and unmarked tethered balloon up to 15000 MSL"
        ),
    ],
    ids=["no verb", "avoiding a restricted area"],
)
def test_heading_range_after_a_climb(then):
    (group,) = legs_of(f"Rwy 11, climb on heading 104° to 9600, {then}.")

    assert group.legs == (
        ClimbHeading(104, to(9600)),
        HeadingRange((HeadingSector(30, 100, clockwise=True),)),
    )


def test_speed_limit_in_a_hold_limits_the_hold_alone():
    (group,) = legs_of(
        "Rwy 17, climb direct SEA VORTAC. Continue climb in SEA VORTAC holding "
        "pattern (hold north, right turn, 168° inbound) to 9000. Do not exceed 175 "
        "KIAS when climb-in-hold."
    )

    direct, hold = group.legs
    assert direct.speed is None
    assert hold.speed == SpeedRestriction(175, "when climb-in-hold")


def test_heading_may_be_flown_from_der():
    text = (
        "Rwy 20, climb on heading 185° from DER to 11000 before proceeding on course."
    )

    assert legs_of(text) == (
        RunwayGroup(("20",), (ClimbHeading(185, to(11000)), ProceedOnCourse())),
    )


@pytest.mark.parametrize(
    ("text", "leg"),
    [
        pytest.param(
            "Rwy 36, climb heading 357° to intercept and climb on SWR R-113 to SWR "
            "VOR/DME thence...\n...proceed on course.",
            HeadingAndRadial(
                357,
                NavaidRef("SWR"),
                113,
                outbound=False,
                until=AtFix(NavaidRef("SWR", NavaidType.VOR_DME)),
            ),
            id="TVL climb on",
        ),
        pytest.param(
            "Rwy 4, climbing right turn heading 240° to intercept and track "
            "outbound on HOM VOR/DME R-210 thence...\n...proceed on course.",
            ClimbingTurn(
                Turn.RIGHT,
                HeadingAndRadial(
                    240, NavaidRef("HOM", NavaidType.VOR_DME), 210, outbound=True
                ),
            ),
            id="HOM track outbound on",
        ),
    ],
)
def test_radial_intercepted_and_flown_on(text, leg):
    procedure = parse_departure_procedure(
        normalize(text), airport="XXX", amendment=None
    )

    assert procedure.runway_groups[0].legs == (leg, Thence())


def test_radial_intercepted_and_flown_on_with_a_contrary_sense_is_refused():
    text = (
        "Rwy 4, climbing right turn heading 240° to intercept and track outbound "
        "on HOM VOR/DME R-210 inbound thence...\n...proceed on course."
    )

    assert signature_of(text) == "radial sense printed both ways"


def test_radial_named_again_without_its_navaid_ends_where_it_says():
    text = (
        "Rwys 5, 35, climbing left turn heading 280° to intercept TFD R-063, then "
        "via R-063 to TFD VORTAC before proceeding on course."
    )

    assert legs_of(text) == (
        RunwayGroup(
            ("5", "35"),
            (
                ClimbingTurn(
                    Turn.LEFT,
                    HeadingAndRadial(
                        280,
                        NavaidRef("TFD"),
                        63,
                        outbound=False,
                        until=AtFix(NavaidRef("TFD", NavaidType.VORTAC)),
                    ),
                ),
                ProceedOnCourse(),
            ),
        ),
    )


def test_another_radial_named_without_its_navaid_is_refused():
    text = (
        "Rwys 5, 35, climbing left turn heading 280° to intercept TFD R-063, then "
        "via R-090 to TFD VORTAC before proceeding on course."
    )

    assert signature_of(text) == 'unmatched phrase "via r-<n> to <id>"'


def test_radial_ends_at_the_fix_it_crosses():
    text = (
        "Rwy 2, climbing right turn heading 204° and on COE R-360 to cross COE "
        "VOR/DME at or above 9000."
    )
    coe = NavaidRef("COE", NavaidType.VOR_DME)

    assert legs_of(text) == (
        RunwayGroup(
            ("2",),
            (
                ClimbingTurn(
                    Turn.RIGHT,
                    HeadingAndRadial(
                        204, NavaidRef("COE"), 360, outbound=False, until=AtFix(coe)
                    ),
                ),
                CrossAt(
                    coe,
                    Altitude(9000, AltitudeKind.AT_OR_ABOVE, "at or above 9000"),
                ),
            ),
        ),
    )


def test_fix_named_by_distance_alone_is_from_the_radials_navaid():
    text = (
        "Rwy 8, DME required. Climb on RIL VOR/DME R-083 to ZOBAK/7.41 DME, then "
        "climbing left turn direct RIL VOR/DME."
    )
    ril = NavaidRef("RIL", NavaidType.VOR_DME)

    assert legs_of(text) == (
        RunwayGroup(
            ("8",),
            (
                Radial(
                    ril,
                    83,
                    outbound=None,
                    until=Dme(NavaidRef("RIL"), 7.41, FixRef("ZOBAK")),
                ),
                ClimbingTurn(Turn.LEFT, Direct(ril)),
            ),
        ),
    )


def test_intersection_spelled_out_marks_a_fix():
    text = "Rwy 5, climbing right turn to intercept SEA R-230 to CARRO intersection."

    assert legs_of(text) == (
        RunwayGroup(
            ("5",),
            (
                ClimbingTurn(
                    Turn.RIGHT,
                    Radial(
                        NavaidRef("SEA"),
                        230,
                        outbound=None,
                        until=AtFix(FixRef("CARRO")),
                        intercept=True,
                    ),
                ),
            ),
        ),
    )


def test_proceed_to_a_fix_goes_direct():
    sections = Sections(
        amendment=None,
        takeoff_minimums=None,
        departure_procedure=normalize(
            "Rwy 6, climb heading 057° to 6500, then climbing right turn direct "
            "BQU VOR/DME."
        ),
        vcoa=normalize(
            "Rwys 6, 24, obtain ATC approval for climb in visual conditions when "
            "requesting IFR clearance. Climb in visual conditions to cross Elko "
            "Rgnl airport at or above 7000, then proceed to BQU VOR/DME and "
            "continue climb in BQU VOR/DME holding pattern (hold south, left "
            "turns, 340° inbound) to cross BQU VOR/DME at or above MEA/MCA for "
            "route of flight."
        ),
        obstacle_notes=None,
        dva=None,
    )

    (vcoa,) = parse_procedure(sections, airport="XXX").vcoa

    assert vcoa.then[0] == Direct(NavaidRef("BQU", NavaidType.VOR_DME))


def test_turn_to_a_fix_turns_direct_to_it():
    text = (
        "Rwy 7, climbing left turn to BGQ VORTAC, thence...\n"
        "...climb in BGQ VORTAC holding pattern (hold S, left turn, 356° inbound) "
        "to MCA/MEA for route of flight."
    )

    (group,) = legs_of(text)

    assert group.legs == (
        ClimbingTurn(Turn.LEFT, Direct(NavaidRef("BGQ", NavaidType.VORTAC))),
        Thence(),
    )


def test_fly_heading_is_a_heading_leg():
    sections = Sections(
        amendment=None,
        takeoff_minimums=None,
        departure_procedure=normalize(
            "Rwy 21, DME required, climb on heading 212° to intercept MTJ VOR/DME "
            "R-297 to BRICK/MTJ 23.4 DME..."
            "\n...climb-in-hold (hold NW, RT, 117° inbound) to cross BRICK at or "
            "above 11300."
        ),
        vcoa=normalize(
            "Obtain ATC approval for climb in visual conditions when requesting "
            "IFR clearance. DME required, climb in visual conditions to cross "
            "Blake Fld airport at or above 8300, fly heading 248° and MTJ VOR/DME "
            "R-297 to BRICK/MTJ 23.44 DME, climb-in-hold (hold NW, RT, 117° "
            "inbound) to cross BRICK at or above 11300."
        ),
        obstacle_notes=None,
        dva=None,
    )

    (vcoa,) = parse_procedure(sections, airport="XXX").vcoa

    assert vcoa.then[0] == HeadingAndRadial(
        248,
        NavaidRef("MTJ", NavaidType.VOR_DME),
        297,
        outbound=None,
        until=Dme(NavaidRef("MTJ"), 23.44, FixRef("BRICK")),
    )


def test_until_reaching_an_altitude_ends_the_leg_there():
    text = (
        "Rwy 14, climb heading 136° and ECS VOR R-143, until reaching 5500, "
        "thence…\n...proceed on course."
    )

    (group,) = legs_of(text)

    assert group.legs == (
        HeadingAndRadial(
            136,
            NavaidRef("ECS", NavaidType.VOR),
            143,
            outbound=None,
            until=Altitude(5500, AltitudeKind.TO, "until reaching 5500"),
        ),
        Thence(),
    )


@pytest.mark.parametrize(
    ("text", "legs"),
    [
        pytest.param(
            "Rwy 11, climb heading 096° to 5200, then climbing right turn to 7000 "
            "direct RAP VORTAC.",
            (
                ClimbHeading(96, to(5200)),
                ClimbingTurn(
                    Turn.RIGHT,
                    Direct(NavaidRef("RAP", NavaidType.VORTAC), altitude=to(7000)),
                ),
            ),
            id="49B turn",
        ),
        pytest.param(
            "Rwy 15, climbing left turn direct IGN VOR/DME to 1400 before "
            "proceeding on course.",
            (
                ClimbingTurn(
                    Turn.LEFT,
                    Direct(NavaidRef("IGN", NavaidType.VOR_DME), altitude=to(1400)),
                ),
                ProceedOnCourse(),
            ),
            id="POU after the fix",
        ),
    ],
)
def test_altitude_climbed_to_direct_to_a_fix(text, legs):
    (group,) = legs_of(text)

    assert group.legs == legs


@pytest.mark.parametrize(
    ("text", "signature"),
    [
        pytest.param(
            "Rwy 1, climb to 7000 direct IDA VOR/DME, before proceeding on course.",
            'unsupported "climb to <alt>" before "direct"',
            id="U02 climb",
        ),
        pytest.param(
            "Rwy 1, climbing right turn to 7000 direct IDA VOR/DME to 8000.",
            "leg with two altitudes",
            id="before and after the fix",
        ),
    ],
)
def test_altitude_climbed_to_direct_to_a_fix_is_refused(text, signature):
    assert signature_of(text) == signature


def test_speed_limit_after_proceeding_on_course_limits_the_leg_before():
    text = (
        "Rwys 17L/R, climbing right turn on LAS R-157 to LAS VORTAC before "
        "proceeding on course, do not exceed 200K until passing LAS VORTAC."
    )

    (group,) = legs_of(text)

    assert group.legs == (
        ClimbingTurn(
            Turn.RIGHT,
            Radial(
                NavaidRef("LAS"),
                157,
                outbound=False,
                until=AtFix(NavaidRef("LAS", NavaidType.VORTAC)),
                speed=SpeedRestriction(200, "passing LAS VORTAC"),
            ),
        ),
        ProceedOnCourse(),
    )


M57 = (
    "Rwy 6, climb heading 075° to 4700 before proceeding on course. For climb in "
    "visual conditions, cross Rangeley Lake airport at or above 4000 before "
    "proceeding on course, do not exceed 210 KIAS until leaving 4000. When "
    "executing VCOA, notify ATC prior to departure."
)


def test_speed_limit_after_a_visual_climb_that_only_goes_on_course_limits_it():
    sections = Sections(
        amendment=None,
        takeoff_minimums=None,
        departure_procedure=normalize(M57),
        vcoa=None,
        obstacle_notes=None,
        dva=None,
    )

    (vcoa,) = parse_procedure(sections, airport="XXX").vcoa

    assert vcoa.then == (ProceedOnCourse(),)
    assert vcoa.speed == SpeedRestriction(210, "leaving 4000")


def test_speed_limit_after_a_route_that_only_goes_on_course_is_refused():
    with pytest.raises(ParseError):
        legs_of(
            "Rwy 6, before proceeding on course, do not exceed 210 KIAS until "
            "leaving 4000."
        )


RIW = NavaidRef("RIW", NavaidType.VOR)


@pytest.mark.parametrize(
    ("until", "sense"),
    [
        ("established direct RIW VOR", RadialSense(RIW, None, outbound=False)),
        ("established on RIW VOR R-220 southwest bound", RadialSense(RIW, 220, True)),
        ("established on RIW VOR R-220", None),
        ("established direct LANDR", None),
    ],
)
def test_speed_limit_until_established_names_the_radial_sense_it_ends_on(until, sense):
    text = (
        "Rwy 22, climbing right turn to intercept RIW VOR R-220 to 8500 before "
        f"proceeding on course. Do not exceed 240K until {until}."
    )

    (group,) = legs_of(text)

    assert group.legs[0].then.speed == SpeedRestriction(240, until, sense)


def test_before_proceeding_bound_on_a_radial_flies_it():
    sections = Sections(
        amendment=None,
        takeoff_minimums=None,
        departure_procedure=normalize(
            "Rwy 14, climb to 2500 on a heading between 110° CW to 315° from DER "
            "before proceeding on course."
        ),
        vcoa=normalize(
            "Obtain ATC approval for VCOA when requesting IFR clearance.\n"
            "Rwys 2, 14, 20, 32, climb in visual conditions to cross Charles M "
            "Schulz/Sonoma County airport at or above 1400 before proceeding "
            "southbound on PYE R-349 to PYE VOR/DME."
        ),
        obstacle_notes=None,
        dva=None,
    )

    (vcoa,) = parse_procedure(sections, airport="XXX").vcoa

    assert vcoa.then == (
        Radial(
            NavaidRef("PYE"),
            349,
            outbound=False,
            until=AtFix(NavaidRef("PYE", NavaidType.VOR_DME)),
        ),
    )


def test_before_proceeding_across_a_radial_is_refused():
    text = (
        "Rwy 14, climb heading 140° to 2500 before proceeding eastbound on PYE "
        "R-349 to PYE VOR/DME."
    )

    assert signature_of(text) == "direction of flight across the radial"


def test_navaid_named_in_mixed_case_before_its_ident():
    text = (
        "Rwy 31, climb via heading 311° to 3000, then climbing left turn via "
        "Linden (LIN) VOR/DME R-029 to LIN VOR/DME."
    )

    (group,) = legs_of(text)

    assert group.legs[1] == ClimbingTurn(
        Turn.LEFT,
        Radial(
            NavaidRef("LIN", NavaidType.VOR_DME, "Linden"),
            29,
            outbound=False,
            until=AtFix(NavaidRef("LIN", NavaidType.VOR_DME)),
        ),
    )


ABQ = (
    "Rwy 8, climbing right turn direct ABQ VORTAC. If required, continue climb in "
    "ABQ VORTAC holding pattern (hold W, left turns, 077° inbound) to cross ABQ "
    "VORTAC at or above MEA/MCA for route of flight. (Do not exceed 250 KTS until "
    "ABQ VORTAC)."
)


def test_speed_limit_until_a_fix_binds_the_leg_before_a_hold_there():
    (group,) = legs_of(ABQ)

    abq = NavaidRef("ABQ", NavaidType.VORTAC)
    assert group.legs[0] == ClimbingTurn(
        Turn.RIGHT, Direct(abq, SpeedRestriction(250, "ABQ VORTAC"))
    )


def test_speed_limit_until_another_fix_does_not_skip_the_hold():
    text = ABQ.replace("until ABQ VORTAC", "until XYZ VORTAC")

    assert signature_of(text) == "speed restriction after ClimbInHold"


INW = (
    "Rwy 22, climb to 6000, then right turn direct INW VORTAC and hold, thence...\n"
    "Rwys 11, 29, climb to 6000, then direct INW VORTAC and hold, thence...\n"
    "...continue climb-in-hold (hold West, right turns, 068° inbound) to 8900 "
    "before proceeding on course."
)


def test_hold_announced_before_thence_is_flown_in_the_shared_tail():
    procedure = parse_departure_procedure(normalize(INW), airport="XXX", amendment=None)

    inw = NavaidRef("INW", NavaidType.VORTAC)
    assert procedure.runway_groups[1].legs == (
        StraightAhead(to(6000)),
        Direct(inw),
        Thence(),
    )
    assert procedure.shared_tail == (
        ClimbInHold(inw, HoldSpec(Compass8.W, Turn.RIGHT, 68), to(8900)),
        ProceedOnCourse(),
    )


def test_hold_announced_before_thence_needs_the_tail_to_fly_it():
    text = INW.replace(
        "...continue climb-in-hold (hold West, right turns, 068° inbound) to 8900",
        "...climb on heading 068° to 8900",
    )

    assert signature_of(text) == "announced hold not flown in the shared tail"


SHN = (
    "Rwy 5, climbing right turn to intercept SEA R-230 to CARRO intersection. Or "
    "for climb in visual conditions: cross Sanderson Fld northeast bound at or "
    "above 1600, thence via SEA R-230 to cross CARRO intersection at or above 4000."
)


def test_thence_before_a_leg_on_its_line_is_then():
    sections = Sections(
        amendment=None,
        takeoff_minimums=None,
        departure_procedure=normalize(SHN),
        vcoa=None,
        obstacle_notes=None,
        dva=None,
    )

    (vcoa,) = parse_procedure(sections, airport="XXX").vcoa

    carro = FixRef("CARRO")
    assert vcoa.then == (
        Radial(NavaidRef("SEA"), 230, outbound=None, until=AtFix(carro)),
        CrossAt(carro, Altitude(4000, AltitudeKind.AT_OR_ABOVE, "at or above 4000")),
    )


def test_thence_ending_its_line_still_needs_an_ellipsis():
    text = "Rwy 5, climbing right turn heading 200°, thence\nclimb direct SEA VORTAC."

    with pytest.raises(ParseError):
        legs_of(text)


BVS = (
    "Rwy 11, climbing right turn heading 245° to intercept CVV VOR/DME R-022 "
    "thence…\n"
    "Rwy 29, climb heading 290° to 1000, then climbing left turn on heading 165° "
    "to intercept CVV R-015, thence…\n"
    "...to CVV VOR/DME, climb in holding pattern (hold south, left turns, 346° "
    "inbound) to cross CVV VOR/DME at or above MEA for route of flight."
)


def test_tail_opening_with_a_terminator_ends_the_radials_entering_it():
    procedure = parse_departure_procedure(normalize(BVS), airport="XXX", amendment=None)

    cvv = NavaidRef("CVV", NavaidType.VOR_DME)
    assert procedure.runway_groups[0].legs == (
        ClimbingTurn(
            Turn.RIGHT,
            HeadingAndRadial(245, cvv, 22, outbound=False, until=AtFix(cvv)),
        ),
        Thence(),
    )
    assert procedure.runway_groups[1].legs[-2] == ClimbingTurn(
        Turn.LEFT,
        HeadingAndRadial(165, NavaidRef("CVV"), 15, outbound=False, until=AtFix(cvv)),
    )
    assert isinstance(procedure.shared_tail[0], ClimbInHold)


def test_tail_opening_with_a_terminator_for_another_navaid_is_refused():
    text = BVS.replace("...to CVV VOR/DME,", "...to ABC VOR/DME,")

    assert signature_of(text) == "tail opens with a terminator for no radial"


def test_visual_climb_crossing_a_navaid_circles_it():
    vcoa = (
        "All runways, obtain ATC approval for VCOA when requesting IFR clearance. "
        "Climb in visual conditions to cross CVO VOR/DME at or above 3500 before "
        "proceeding on course."
    )
    sections = Sections(
        amendment=None,
        takeoff_minimums=None,
        departure_procedure=normalize(
            "Rwy 10, climb heading 097° to 1200, then climbing left turn direct "
            "CVO VOR/DME."
        ),
        vcoa=normalize(vcoa),
        obstacle_notes=None,
        dva=None,
    )

    (group,) = parse_procedure(sections, airport="XXX").vcoa

    assert group.cross == NavaidRef("CVO", NavaidType.VOR_DME)
    assert group.at_or_above == 3500


def test_visual_climb_crossing_a_navaid_reads_on_past_the_crossing():
    text = (
        "All Rwys, obtain ATC approval for VCOA when requesting IFR clearance. Climb "
        "in visual conditions to cross BQZ VOR/DME at or above 10400, continue "
        "climb to 14000 on BQZ R-172 to SBURG INT/BQZ 11.35 DME and hold, continue "
        "climb-in-hold to 14000 (hold south, right turns, 352° inbound)."
    )
    sections = Sections(
        amendment=None,
        takeoff_minimums=None,
        departure_procedure=normalize("Rwy 14, climb heading 140° to 7500."),
        vcoa=normalize(text),
        obstacle_notes=None,
        dva=None,
    )

    (group,) = parse_procedure(sections, airport="XXX").vcoa

    bqz = NavaidRef("BQZ")
    assert group.cross == NavaidRef("BQZ", NavaidType.VOR_DME)
    assert group.then == (
        Radial(
            bqz,
            172,
            True,
            until=Dme(bqz, 11.35, FixRef("SBURG")),
            altitude=to(14000),
        ),
        ClimbInHold(
            FixRef("SBURG"),
            HoldSpec(Compass8.S, Turn.RIGHT, 352),
            to(14000),
        ),
    )


def navaid(ident: str, type_: NavaidType | None = None) -> NavaidRef:
    return NavaidRef(ident, type_)


ILA = navaid("ILA", NavaidType.VORTAC)
SJC = navaid("SJC", NavaidType.VOR_DME)
FAI = navaid("FAI")


@pytest.mark.parametrize(
    ("text", "legs"),
    [
        pytest.param(
            "Rwy 5, depart on a track of 050 to 2700 before turning on course.",
            (ClimbHeading(50, to(2700)), ProceedOnCourse()),
            id="depart on a track",
        ),
        pytest.param(
            "Rwy 16, track hdg 160° to 4000 before proceeding on course.",
            (ClimbHeading(160, to(4000)), ProceedOnCourse()),
            id="track hdg",
        ),
    ],
)
def test_track_is_flown_as_a_heading(text, legs):
    (group,) = legs_of(text)

    assert group.legs == legs


@pytest.mark.parametrize(
    ("text", "legs"),
    [
        pytest.param(
            "Rwy 23, climb to 2000 or above before turning east.",
            (
                StraightAhead(
                    Altitude(2000, AltitudeKind.AT_OR_ABOVE, "to 2000 or above")
                ),
                ProceedOnCourse(toward=(Compass8.E,)),
            ),
            id="or above is a minimum",
        ),
        pytest.param(
            "Rwy 24, climb to 600 continue climb on course.",
            (StraightAhead(to(600)), ProceedOnCourse()),
            id="continue climb on course after an altitude",
        ),
        pytest.param(
            "Rwy 35, climb direct DVC VORTAC, continue climb to MEA of intended route.",
            (Direct(NavaidRef("DVC", NavaidType.VORTAC)), ProceedOnCourse()),
            id="continue climb to the altitude of the intended route",
        ),
        pytest.param(
            "Rwy 26, climbing left turn direct BLH VORTAC, MCA 2000.",
            (
                ClimbingTurn(Turn.LEFT, Direct(NavaidRef("BLH", NavaidType.VORTAC))),
                CrossAt(
                    NavaidRef("BLH", NavaidType.VORTAC),
                    Altitude(2000, AltitudeKind.AT_OR_ABOVE, "MCA 2000"),
                ),
            ),
            id="minimum crossing altitude at the fix reached",
        ),
        pytest.param(
            "Rwy 17, turn right, climb via heading 230° to intercept OLM R-009 then "
            "direct OLM VORTAC.",
            (
                ClimbingTurn(
                    Turn.RIGHT,
                    HeadingAndRadial(230, NavaidRef("OLM"), 9, outbound=None),
                ),
                Direct(NavaidRef("OLM", NavaidType.VORTAC)),
            ),
            id="turn made onto the climb that follows it",
        ),
        pytest.param(
            "Rwy 29, climb direct MQO VORTAC and hold. Continue climb in MQO holding "
            "pattern (hold north, right turns, 168° inbound) to MEA or assigned "
            "altitude for route of flight.",
            (
                Direct(NavaidRef("MQO", NavaidType.VORTAC)),
                ClimbInHold(
                    NavaidRef("MQO", NavaidType.VORTAC),
                    HoldSpec(Compass8.N, Turn.RIGHT, 168),
                    EnrouteAltitude(
                        ("MEA",),
                        AltitudeKind.TO,
                        "to MEA or assigned altitude for route of flight",
                    ),
                ),
            ),
            id="hold continued in the next sentence, to MEA or an assigned altitude",
        ),
    ],
)
def test_altitude_and_climb_wordings(text, legs):
    (group,) = legs_of(text)

    assert group.legs == legs


def test_visual_climb_continues_climbing_on_a_heading_and_radial():
    (vcoa,) = parse_vcoa(
        normalize(
            "Rwy 16, obtain ATC approval for VCOA when requesting IFR clearance. "
            "Climb in visual conditions to cross Laughlin/Bullhead Intl airport at "
            "or above 2300, then continue climbing on heading 155 and EED VORTAC "
            "R-335 to EED VORTAC."
        )
    )

    assert vcoa.then[0] == HeadingAndRadial(
        155,
        NavaidRef("EED", NavaidType.VORTAC),
        335,
        outbound=False,
        until=AtFix(NavaidRef("EED", NavaidType.VORTAC)),
    )


@pytest.mark.parametrize(
    ("text", "legs"),
    [
        pytest.param(
            "Rwys 2, 31, climbing left turn to 5000 on heading 200° direct ILA "
            "VORTAC before proceeding on course.",
            (
                ClimbingTurn(Turn.LEFT, ClimbHeading(200, to(5000))),
                Direct(ILA),
                ProceedOnCourse(),
            ),
            id="direct after a heading climbed to an altitude",
        ),
        pytest.param(
            "Rwy 31, climb heading 307° and via SJC R-121 direct SJC VOR/DME to "
            "6000 before proceeding on course.",
            (
                ClimbHeading(307),
                Radial(
                    navaid("SJC"),
                    121,
                    outbound=False,
                    until=AtFix(SJC),
                    altitude=to(6000),
                ),
                ProceedOnCourse(),
            ),
            id="radial direct its own navaid",
        ),
        pytest.param(
            "Rwy 4, climbing left turn intercept PMD VORTAC R-298 to cross FISCH "
            "INT at or above MEA/MCA for route, if not at MEA/ MCA continue climb "
            "in FISCH INT holding pattern (hold southeast, left turns, 298° "
            "inbound) to 6500.",
            (
                ClimbingTurn(
                    Turn.LEFT,
                    Radial(
                        navaid("PMD", NavaidType.VORTAC),
                        298,
                        outbound=None,
                        until=AtFix(FixRef("FISCH")),
                        intercept=True,
                    ),
                ),
                CrossAt(
                    FixRef("FISCH"),
                    EnrouteAltitude(
                        ("MEA", "MCA"),
                        AltitudeKind.AT_OR_ABOVE,
                        "at or above MEA/MCA for route",
                    ),
                ),
                ClimbInHold(
                    FixRef("FISCH"), HoldSpec(Compass8.SE, Turn.LEFT, 298), to(6500)
                ),
            ),
            id="intercept with no to, hold if not at the minimum",
        ),
        pytest.param(
            "Rwy 7, climbing right turn via hdg 186° and FAI VORTAC R-090 to 5000 "
            "direct FAI (hold south, right turn, 348° inbound) continue climb in "
            "hold to 5000.",
            (
                ClimbingTurn(
                    Turn.RIGHT,
                    HeadingAndRadial(
                        186,
                        navaid("FAI", NavaidType.VORTAC),
                        90,
                        outbound=None,
                        until=to(5000),
                    ),
                ),
                Direct(FAI),
                ClimbInHold(FAI, HoldSpec(Compass8.S, Turn.RIGHT, 348), to(5000)),
            ),
            id="hold announced after a direct",
        ),
        pytest.param(
            "Rwy 35, climb heading 355° to 9000, then continue climb to 12000 on "
            "LKT R-042 to LKT VOR/DME.",
            (
                ClimbHeading(355, to(9000)),
                Radial(
                    navaid("LKT"),
                    42,
                    outbound=False,
                    until=AtFix(navaid("LKT", NavaidType.VOR_DME)),
                    altitude=to(12000),
                ),
            ),
            id="continue climb to an altitude on a radial",
        ),
        pytest.param(
            "Rwy 18, climb heading 185° to 9200 then left turn to intercept BCE "
            "VORTAC R-274, continue climb to 12000 to BCE VORTAC.",
            (
                ClimbHeading(185, to(9200)),
                ClimbingTurn(
                    Turn.LEFT,
                    Radial(
                        navaid("BCE", NavaidType.VORTAC),
                        274,
                        outbound=False,
                        until=AtFix(navaid("BCE", NavaidType.VORTAC)),
                        altitude=to(12000),
                        intercept=True,
                    ),
                ),
            ),
            id="radial ended by a continued climb to its own navaid",
        ),
        pytest.param(
            "Rwy 35, climb heading 347° to 2200 then climbing right turn heading "
            "173° to MCG R-104 before proceeding on course.",
            (
                ClimbHeading(347, to(2200)),
                ClimbingTurn(
                    Turn.RIGHT,
                    HeadingAndRadial(173, navaid("MCG"), 104, outbound=None),
                ),
                ProceedOnCourse(),
            ),
            id="heading to a radial",
        ),
    ],
)
def test_navaid_wordings_read_as_their_legs(text, legs):
    ((group, *_),) = (legs_of(text),)
    assert group.legs == legs


def test_hold_names_its_navaid_after_its_altitude():
    text = "Rwy 3, climb direct OAB VOR/DME. Continue climb in holding to 10000 at OAB VOR/DME (northwest, left turn, 118° inbound) before proceeding on course."

    (group,) = legs_of(text)

    assert group.legs[-2] == ClimbInHold(
        navaid("OAB", NavaidType.VOR_DME),
        HoldSpec(Compass8.NW, Turn.LEFT, 118),
        to(10000),
    )


def test_hold_at_a_fix_may_restate_its_distance():
    text = (
        "Rwy 25, climbing left turn on heading 078° and TAL VOR/DME R-081 to "
        "SATUE, thence...\n...continue climb in SATUE/12.00 DME holding pattern "
        "(hold east, left turn, 261° inbound) to 4000."
    )

    procedure = parse_departure_procedure(
        normalize(text), airport="XXX", amendment=None
    )

    assert procedure.shared_tail[0].fix == FixRef("SATUE")


def test_second_radial_ends_the_first_where_it_is_crossed():
    text = (
        "Rwy 7, climbing right turn heading 252°, thence...\n...on TED VOR/DME "
        "R-210 and ENA VOR/DME R-028 to ENA VOR/DME before proceeding on course."
    )

    procedure = parse_departure_procedure(
        normalize(text), airport="XXX", amendment=None
    )

    ena = navaid("ENA", NavaidType.VOR_DME)
    assert procedure.shared_tail[:2] == (
        Radial(
            navaid("TED", NavaidType.VOR_DME),
            210,
            None,
            until=CrossRadial(ena, 28),
        ),
        Radial(ena, 28, outbound=False, until=AtFix(ena)),
    )


@pytest.mark.parametrize(
    "text",
    [
        (
            "Rwy 5, climb via runway heading and VXV VORTAC R-231 northeast bound "
            "to 3100 before turning."
        ),
        (
            "Rwy 23, climb runway heading to intercept TFD R-090, then via R-090 "
            "to TFD VORTAC before proceeding on course."
        ),
        (
            "Rwy 14, climb on heading 141° to 5000 and SNS R-355 to SNS VORTAC "
            "before proceeding on course."
        ),
        (
            "Rwy 9, climb via heading 088° to 4000, then climbing left turn via "
            "heading 330° and JLI VORTAC R-263/OCN VORTAC R-083 to ROBNN INT "
            "before proceeding on course."
        ),
    ],
)
def test_radial_wording_that_names_two_courses_or_no_heading_is_refused(text):
    with pytest.raises(ParseError):
        legs_of(text)
