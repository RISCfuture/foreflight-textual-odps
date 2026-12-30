"""Parsing DEPARTURE PROCEDURE and VCOA text into the procedure AST."""

import dataclasses
import json
from pathlib import Path

import pytest

from odp_kml.grammar import (
    ParseError,
    parse_departure_procedure,
    parse_procedure,
    parse_procedure_in_part,
    parse_vcoa,
)
from odp_kml.procedure import (
    Advisory,
    AdvisoryKind,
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
    GraphicDeparture,
    HeadingAndRadial,
    HeadingRange,
    HeadingSector,
    HoldSpec,
    MinimumClimb,
    NavaidRef,
    NavaidType,
    Procedure,
    ProceedOnCourse,
    Radial,
    RunwayGroup,
    RunwayHeading,
    SectorBranch,
    SpeedRestriction,
    StraightAhead,
    Thence,
    Turn,
    VcoaGroup,
    from_dict,
)
from odp_kml.sections import Sections

FIXTURES = Path(__file__).parent / "fixtures" / "odp_text"
GOLDEN = sorted((Path(__file__).parent / "fixtures" / "golden").glob("*.json"))


def fixture_text(name: str) -> str | None:
    path = FIXTURES / f"{name}.txt"
    return path.read_text().strip() if path.exists() else None


def expected_procedure(name: str) -> Procedure:
    return Procedure.from_json((FIXTURES / f"{name}.expected.json").read_text())


def fixture_sections(name: str, amendment: str | None) -> Sections:
    return Sections(
        amendment=amendment,
        takeoff_minimums=None,
        departure_procedure=fixture_text(name),
        vcoa=fixture_text(f"{name}.vcoa"),
        obstacle_notes=None,
        dva=None,
    )


def signature_of(text: str) -> str:
    with pytest.raises(ParseError) as error:
        parse_departure_procedure(text, airport="XXX", amendment=None)
    return error.value.signature


def to(feet: int) -> Altitude:
    return Altitude(feet, AltitudeKind.TO, f"to {feet}")


TURN_ALTERNATIVES = (
    "Rwy 16, climb heading 167° to 2700 before turning right. Climb heading 167° "
    "to 3400 before turning left."
)
TURN_ALTERNATIVE_GROUPS = [
    RunwayGroup(("16",), (ClimbHeading(167, to(2700)), ProceedOnCourse(Turn.RIGHT))),
    RunwayGroup(("16",), (ClimbHeading(167, to(3400)), ProceedOnCourse(Turn.LEFT))),
]


@pytest.mark.parametrize("name", ["tph", "alb", "bam"])
def test_parses_fixture_procedures(name):
    expected = expected_procedure(name)
    sections = fixture_sections(name, expected.amendment)

    assert parse_procedure(sections, airport=name.upper()) == expected


@pytest.mark.parametrize(
    ("text", "groups", "shared_tail"),
    [
        pytest.param(
            "Rwy 12, climb heading 128° to 1400 before proceeding on course\n"
            "Rwy 26, climb heading 262° to 1500 before proceeding on course.",
            [
                RunwayGroup(("12",), (ClimbHeading(128, to(1400)), ProceedOnCourse())),
                RunwayGroup(("26",), (ClimbHeading(262, to(1500)), ProceedOnCourse())),
            ],
            None,
            id="period missing before the next runway's line",
        ),
        pytest.param(
            "Rwys 35 L/R, climb heading 350° to 2000 before proceeding on course.",
            [
                RunwayGroup(
                    ("35L", "35R"), (ClimbHeading(350, to(2000)), ProceedOnCourse())
                )
            ],
            None,
            id="runway sides printed apart from the number",
        ),
        pytest.param(
            "Rwy 22, NA - Obstacles. Rwys 2L/R, NA-ATC.\nRwy 26, NA.\n"
            "Rwys 8, 9, departures NA.\nRwy 16, NA - Terrain.\n"
            "Rwys 10L/R, right turn on departure NA.\n"
            "Rwys 3, 21, diverse departures NA. Use published departure procedure.\n"
            "Rwy 7, diverse departure authorized.\nRwy 28, diverse departures auth.\n"
            "Rwy 4: Climb heading 154° to 2500 before turning left.",
            [
                RunwayGroup(("22",), ()),
                RunwayGroup(("2L", "2R"), ()),
                RunwayGroup(("26",), ()),
                RunwayGroup(("8", "9"), ()),
                RunwayGroup(("16",), ()),
                RunwayGroup(("10L", "10R"), ()),
                RunwayGroup(("3", "21"), ()),
                RunwayGroup(("7",), ()),
                RunwayGroup(("28",), ()),
                RunwayGroup(
                    ("4",), (ClimbHeading(154, to(2500)), ProceedOnCourse(Turn.LEFT))
                ),
            ],
            None,
            id="NA groups and climb heading without on",
        ),
        pytest.param("NA.", [RunwayGroup((), ())], None, id="no runway departs"),
        pytest.param(
            "Diverse departures NA, use RADAR vectors or published Departure "
            "Procedures (DP) for obstacle avoidance.\nDME required.\n"
            "Rwy 3, DME required, climb direct ABC VOR, thence...\n"
            "...climb in ABC VOR holding pattern (hold NW, LT, 159° inbound) to 9000.",
            [RunwayGroup(("3",), (Direct(NavaidRef("ABC", NavaidType.VOR)), Thence()))],
            (
                ClimbInHold(
                    NavaidRef("ABC", NavaidType.VOR),
                    HoldSpec(Compass8.NW, Turn.LEFT, 159),
                    to(9000),
                ),
            ),
            id="sentences that change nothing drawn",
        ),
        pytest.param(
            "Rwy 16, climb via hdg 154° to 2500, do not exceed 200 KIAS until "
            "established on course.",
            [
                RunwayGroup(
                    ("16",),
                    (
                        ClimbHeading(
                            154,
                            to(2500),
                            speed=SpeedRestriction(200, "established on course"),
                        ),
                    ),
                )
            ],
            None,
            id="speed restriction until established on course",
        ),
        pytest.param(
            "Rwy 4, climb on heading 036° and BAM VORTAC R-036 outbound to BAM "
            "12.5 DME, then climbing LT direct PIXIE.",
            [
                RunwayGroup(
                    ("4",),
                    (
                        HeadingAndRadial(
                            36,
                            NavaidRef("BAM", NavaidType.VORTAC),
                            36,
                            outbound=True,
                            until=Dme(NavaidRef("BAM"), 12.5),
                        ),
                        ClimbingTurn(Turn.LEFT, Direct(FixRef("PIXIE"))),
                    ),
                )
            ],
            None,
            id="DME terminator and fix",
        ),
        pytest.param(
            "Rwy 8, climb heading 080° to cross IPL VORTAC R-009 before turning north.",
            [
                RunwayGroup(
                    ("8",),
                    (
                        ClimbHeading(
                            80, CrossRadial(NavaidRef("IPL", NavaidType.VORTAC), 9)
                        ),
                        ProceedOnCourse(toward=(Compass8.N,)),
                    ),
                )
            ],
            None,
            id="cross radial",
        ),
        pytest.param(
            "Rwy 4, climb direct XY NDB, continue climb in holding pattern "
            "(hold southwest, left turns, 045° inbound) to 3000 before proceeding "
            "on course.",
            [
                RunwayGroup(
                    ("4",),
                    (
                        Direct(NavaidRef("XY", NavaidType.NDB)),
                        ClimbInHold(
                            NavaidRef("XY", NavaidType.NDB),
                            HoldSpec(Compass8.SW, Turn.LEFT, 45),
                            to(3000),
                        ),
                        ProceedOnCourse(),
                    ),
                )
            ],
            None,
            id="hold at the preceding fix",
        ),
        pytest.param(
            "Rwys 18, 36, climb runway heading to 500 before turning left.\n"
            "Rwy 10, climb on runway heading to 1000 before proceeding on course.\n"
            "Rwy 17, climb rwy hdg to 1700 before proceeding on course.\n"
            "Rwy 35, climb to 1100 on runway heading before proceeding on course.",
            [
                RunwayGroup(
                    ("18", "36"), (RunwayHeading(to(500)), ProceedOnCourse(Turn.LEFT))
                ),
                RunwayGroup(("10",), (RunwayHeading(to(1000)), ProceedOnCourse())),
                RunwayGroup(("17",), (RunwayHeading(to(1700)), ProceedOnCourse())),
                RunwayGroup(("35",), (RunwayHeading(to(1100)), ProceedOnCourse())),
            ],
            None,
            id="runway heading",
        ),
        pytest.param(
            "Rwy 36, climb to 1200 before turning left.\n"
            "Rwy 4, climb straight ahead to 2300 before proceeding on course.\n"
            "Rwy 2, climb to 6500 then climbing left turn direct LLC VORTAC.",
            [
                RunwayGroup(
                    ("36",), (StraightAhead(to(1200)), ProceedOnCourse(Turn.LEFT))
                ),
                RunwayGroup(("4",), (StraightAhead(to(2300)), ProceedOnCourse())),
                RunwayGroup(
                    ("2",),
                    (
                        StraightAhead(to(6500)),
                        ClimbingTurn(
                            Turn.LEFT, Direct(NavaidRef("LLC", NavaidType.VORTAC))
                        ),
                    ),
                ),
            ],
            None,
            id="straight ahead to an altitude",
        ),
        pytest.param(
            "Rwy 15, climb to 1900 on heading 148° before turning eastbound.\n"
            "Rwys 6L/R, climb to 2000 heading 071°.\n"
            "Rwys 4L/R, climbing right turn to 2400 heading 100°.\n"
            "Rwy 13, climbing right turn to heading 200° to 3400.\n"
            "Rwy 16, climb to 8800 on a heading between 177° CW to 336° from DER.",
            [
                RunwayGroup(
                    ("15",),
                    (
                        ClimbHeading(148, to(1900)),
                        ProceedOnCourse(toward=(Compass8.E,)),
                    ),
                ),
                RunwayGroup(("6L", "6R"), (ClimbHeading(71, to(2000)),)),
                RunwayGroup(
                    ("4L", "4R"),
                    (ClimbingTurn(Turn.RIGHT, ClimbHeading(100, to(2400))),),
                ),
                RunwayGroup(
                    ("13",), (ClimbingTurn(Turn.RIGHT, ClimbHeading(200, to(3400))),)
                ),
                RunwayGroup(
                    ("16",),
                    (
                        HeadingRange(
                            (HeadingSector(177, 336, clockwise=True),), to(8800)
                        ),
                    ),
                ),
            ],
            None,
            id="altitude before the heading",
        ),
        pytest.param(
            "Rwys 20C, 20R climb heading 201° to 1800 before turning right.\n"
            "Rwy 12 climbing right turn direct SAC VORTAC.",
            [
                RunwayGroup(
                    ("20C", "20R"),
                    (ClimbHeading(201, to(1800)), ProceedOnCourse(Turn.RIGHT)),
                ),
                RunwayGroup(
                    ("12",),
                    (
                        ClimbingTurn(
                            Turn.RIGHT, Direct(NavaidRef("SAC", NavaidType.VORTAC))
                        ),
                    ),
                ),
            ],
            None,
            id="runway header without its comma",
        ),
        pytest.param(
            "Rwy 13, climbing right turn heading 150 to 1000 thence...\n"
            "...all aircraft continue climb direct ILA VORTAC before proceeding on "
            "course.",
            [
                RunwayGroup(
                    ("13",),
                    (ClimbingTurn(Turn.RIGHT, ClimbHeading(150, to(1000))), Thence()),
                ),
            ],
            (Direct(NavaidRef("ILA", NavaidType.VORTAC)), ProceedOnCourse()),
            id="continue climb direct",
        ),
        pytest.param(
            "Rwy 4, climbing right turn to 3000 via FSM R-064 to FSM VORTAC before "
            "proceeding on course.",
            [
                RunwayGroup(
                    ("4",),
                    (
                        ClimbingTurn(
                            Turn.RIGHT,
                            Radial(
                                NavaidRef("FSM"),
                                64,
                                outbound=False,
                                until=AtFix(NavaidRef("FSM", NavaidType.VORTAC)),
                                altitude=to(3000),
                            ),
                        ),
                        ProceedOnCourse(),
                    ),
                )
            ],
            None,
            id="altitude leading a radial to a fix",
        ),
        pytest.param(
            fixture_text("bwc"),
            [
                RunwayGroup(
                    ("8",),
                    (
                        ClimbingTurn(
                            Turn.RIGHT,
                            HeadingAndRadial(
                                120,
                                NavaidRef("IPL", NavaidType.VORTAC),
                                9,
                                outbound=False,
                                until=AtFix(NavaidRef("IPL", NavaidType.VORTAC)),
                                altitude=to(3000),
                            ),
                        ),
                        ProceedOnCourse(),
                    ),
                )
            ],
            None,
            id="altitude between a radial and its fix",
        ),
        pytest.param(
            "Rwy 36, climb direct DSD VORTAC, to cross DSD VORTAC at or above MEA for "
            "route of flight.",
            [
                RunwayGroup(
                    ("36",),
                    (
                        Direct(NavaidRef("DSD", NavaidType.VORTAC)),
                        CrossAt(
                            NavaidRef("DSD", NavaidType.VORTAC),
                            EnrouteAltitude(
                                ("MEA",),
                                AltitudeKind.AT_OR_ABOVE,
                                "at or above MEA for route of flight",
                            ),
                        ),
                    ),
                )
            ],
            None,
            id="crossing the fix just reached",
        ),
        pytest.param(
            "Rwy 29, climbing left turn to intercept the PUB R-274 to PUB VORTAC "
            "before proceeding on course.",
            [
                RunwayGroup(
                    ("29",),
                    (
                        ClimbingTurn(
                            Turn.LEFT,
                            Radial(
                                NavaidRef("PUB"),
                                274,
                                outbound=False,
                                until=AtFix(NavaidRef("PUB", NavaidType.VORTAC)),
                                intercept=True,
                            ),
                        ),
                        ProceedOnCourse(),
                    ),
                )
            ],
            None,
            id="turn to intercept on no heading",
        ),
        pytest.param(
            "Rwy 36, climbing right turn heading 066° and on the LYH R-005 outbound "
            "to 3500 before proceeding on course.",
            [
                RunwayGroup(
                    ("36",),
                    (
                        ClimbingTurn(
                            Turn.RIGHT,
                            HeadingAndRadial(
                                66, NavaidRef("LYH"), 5, outbound=True, until=to(3500)
                            ),
                        ),
                        ProceedOnCourse(),
                    ),
                )
            ],
            None,
            id="heading and on radial",
        ),
        pytest.param(
            "Rwys 5L/R, climb direct VXV VORTAC then on VXV VORTAC R-053 to 4100 "
            "before proceeding on course.",
            [
                RunwayGroup(
                    ("5L", "5R"),
                    (
                        Direct(NavaidRef("VXV", NavaidType.VORTAC)),
                        Radial(
                            NavaidRef("VXV", NavaidType.VORTAC),
                            53,
                            outbound=True,
                            until=to(4100),
                        ),
                        ProceedOnCourse(),
                    ),
                )
            ],
            None,
            id="on the radial of the navaid just reached",
        ),
        pytest.param(
            "Rwy 5, climbing left turn heading 010°, thence...\n"
            "Rwy 8L, climbing left turn, thence...\n"
            "...all aircraft, join LIN VOR/DME R-227 to LIN VOR/DME before "
            "proceeding on course.",
            [
                RunwayGroup(
                    ("5",), (ClimbingTurn(Turn.LEFT, ClimbHeading(10)), Thence())
                ),
                RunwayGroup(("8L",), (ClimbingTurn(Turn.LEFT, None), Thence())),
            ],
            (
                Radial(
                    NavaidRef("LIN", NavaidType.VOR_DME),
                    227,
                    outbound=False,
                    until=AtFix(NavaidRef("LIN", NavaidType.VOR_DME)),
                    intercept=True,
                ),
                ProceedOnCourse(),
            ),
            id="shared tail joining a radial",
        ),
        pytest.param(
            "Rwy 25, climb heading of 249° to 1700 before turning right.\n"
            "Rwy 21, climb on heading 208° until 5500 before turning right.",
            [
                RunwayGroup(
                    ("25",), (ClimbHeading(249, to(1700)), ProceedOnCourse(Turn.RIGHT))
                ),
                RunwayGroup(
                    ("21",),
                    (
                        ClimbHeading(
                            208, Altitude(5500, AltitudeKind.TO, "until 5500")
                        ),
                        ProceedOnCourse(Turn.RIGHT),
                    ),
                ),
            ],
            None,
            id="heading of, until an altitude",
        ),
        pytest.param(
            "Rwy 26, climb heading 256° to 800 climbing right turn on heading 080° "
            "to intercept LIN R-290 to LIN VOR/DME.",
            [
                RunwayGroup(
                    ("26",),
                    (
                        ClimbHeading(256, to(800)),
                        ClimbingTurn(
                            Turn.RIGHT,
                            HeadingAndRadial(
                                80,
                                NavaidRef("LIN"),
                                290,
                                outbound=False,
                                until=AtFix(NavaidRef("LIN", NavaidType.VOR_DME)),
                            ),
                        ),
                    ),
                )
            ],
            None,
            id="lowercase climbing turn without a separator",
        ),
        pytest.param(
            f"{TURN_ALTERNATIVES}\nRwy 34, climb heading 347° to 2700 before "
            "proceeding on course.",
            [
                *TURN_ALTERNATIVE_GROUPS,
                RunwayGroup(("34",), (ClimbHeading(347, to(2700)), ProceedOnCourse())),
            ],
            None,
            id="turn alternatives",
        ),
        pytest.param(
            "Rwy 26, climb direct VNY VOR/DME, then westbound on V326 to GINNA or "
            "eastbound on V186 to DARTS.",
            [
                RunwayGroup(
                    ("26",),
                    (
                        Direct(NavaidRef("VNY", NavaidType.VOR_DME)),
                        AirwayAlternatives(
                            (
                                AirwayLeg(
                                    ("V326",), Compass8.W, AtFix(FixRef("GINNA"))
                                ),
                                AirwayLeg(
                                    ("V186",), Compass8.E, AtFix(FixRef("DARTS"))
                                ),
                            )
                        ),
                    ),
                )
            ],
            None,
            id="airway alternatives",
        ),
        pytest.param(
            "Rwys 31L/R, climbing left turn heading 230° to intercept V-23/T-261.",
            [
                RunwayGroup(
                    ("31L", "31R"),
                    (
                        ClimbingTurn(
                            Turn.LEFT,
                            ClimbHeading(230, AirwayIntercept(("V23", "T261"))),
                        ),
                    ),
                )
            ],
            None,
            id="heading to intercept joint airways",
        ),
        pytest.param(
            "Rwy 8, climb heading 080° to 3000 then climb on PXR VORTAC R-260 (V16) "
            "to PXR VORTAC.",
            [
                RunwayGroup(
                    ("8",),
                    (
                        ClimbHeading(80, to(3000)),
                        Radial(
                            NavaidRef("PXR", NavaidType.VORTAC),
                            260,
                            outbound=False,
                            until=AtFix(NavaidRef("PXR", NavaidType.VORTAC)),
                            airways=("V16",),
                        ),
                    ),
                )
            ],
            None,
            id="radial printed with its airway",
        ),
        pytest.param(
            "Rwy 2, climbing right turn heading 090° and CIM VORTAC R-040 northeast "
            "bound to airway MEA, then on course to assigned altitude.",
            [
                RunwayGroup(
                    ("2",),
                    (
                        ClimbingTurn(
                            Turn.RIGHT,
                            HeadingAndRadial(
                                90,
                                NavaidRef("CIM", NavaidType.VORTAC),
                                40,
                                outbound=True,
                                until=AirwayMea(),
                            ),
                        ),
                        ProceedOnCourse(),
                    ),
                )
            ],
            None,
            id="radial to its airway's MEA",
        ),
        pytest.param(
            "Rwy 35, climbing left turn on heading 165° and IDA VOR/DME R-015 to "
            "RIGBY INT to MEA for route of flight before proceeding on course.",
            [
                RunwayGroup(
                    ("35",),
                    (
                        ClimbingTurn(
                            Turn.LEFT,
                            HeadingAndRadial(
                                165,
                                NavaidRef("IDA", NavaidType.VOR_DME),
                                15,
                                outbound=None,
                                until=AtFix(FixRef("RIGBY")),
                            ),
                        ),
                        CrossAt(
                            FixRef("RIGBY"),
                            EnrouteAltitude(
                                ("MEA",), AltitudeKind.TO, "to MEA for route of flight"
                            ),
                        ),
                        ProceedOnCourse(),
                    ),
                )
            ],
            None,
            id="fix reached at an en-route minimum",
        ),
    ],
)
def test_parses_leg_shapes(text, groups, shared_tail):
    procedure = parse_departure_procedure(text, airport="XXX", amendment=None)

    assert procedure.runway_groups == tuple(groups)
    assert procedure.shared_tail == shared_tail


@pytest.mark.parametrize(
    ("text", "signature"),
    [
        (
            "Rwy 8, climb heading 120° to 3000 to IPL VORTAC.",
            'unsupported "to <alt> to <fix>" double terminator',
        ),
        (
            "Rwy 17, climbing left turn to 10200 via heading 100° to CPN VOR/DME.",
            'unsupported "to <alt>" with fix terminator',
        ),
        (
            "Rwy 14, climb on heading 141° to 5000 and SNS R-355 to SNS VORTAC.",
            'unmatched phrase "<id> r-<n> to <id>"',
        ),
        (
            (
                "Rwy 7, climb direct CHE VOR/DME, or for climb in visual "
                "conditions, cross Craig-Moffat Airport at or above 8500 then proceed "
                "on CHE R-247 to CHE VOR/DME, thence ... ...climb on course."
            ),
            '"..." without a preceding "thence"',
        ),
        (
            "For climb in visual conditions: cross Central Airport at or above 3700.",
            "visual climb without a runway",
        ),
        (
            "All runways, climb on a heading between 350° CW to 162° from DER.",
            'unsupported "all runways" group',
        ),
        (
            (
                "Rwy 3, climb heading 030° to 1700 before turning right.\n"
                "All runways, climb direct ILA VORTAC."
            ),
            "route for every runway beside another route",
        ),
        (
            "All Sea Lanes, climb heading 360° to 5000.",
            'unsupported "all sea lanes" group',
        ),
        (
            "Use published departure procedures.",
            'unmatched phrase "published departure procedures."',
        ),
        ("Rwy 15, climb direct", 'unexpected end after "direct"'),
        ("Rwy 15, climb direct TPH", 'unexpected end after "<id>"'),
        (
            (
                "Rwy 5, climb heading 046° to intercept OTH VOR/DME R-340 eastbound "
                "to 1800."
            ),
            "direction of flight across the radial",
        ),
        (
            (
                "Rwy 16, climb heading 154° to 2500, do not exceed 200 KIAS until "
                "turning left direct ABC VOR."
            ),
            'unmatched phrase "turning left direct <id>"',
        ),
        (
            (
                "Rwy 4, climb direct ABC VOR, then climb via ABC R-090 outbound to "
                "5000, continue climb-in-hold to 6000 (east, left turns, 270° inbound)."
            ),
            "climb in hold without a preceding fix",
        ),
        (
            (
                "Rwy 33, climb heading 330° to 5000. Rwy 22, NA - ATC. Rwy 15, "
                "climbing left turn direct TPH VORTAC thence... ...climb on course."
            ),
            '"..." without a preceding "thence"',
        ),
        (
            "Rwy 8, climb heading 080° and ABC VOR R-080 outbound to MECCA 12.0 DME.",
            "DME from a fix",
        ),
        (
            "Rwy 21, diverse departures authorized 140° to 290°.",
            "heading sector without CW or CCW",
        ),
        (
            "Rwy 4, diverse departure authorized, climb heading 040° to 2000.",
            "diverse departure beside a route",
        ),
        (
            (
                "Rwy 10, climb heading 100° to 900 before proceeding on course.\n"
                "Rwy 10, right turn on departure NA."
            ),
            "runway both routed and given no route",
        ),
        (
            (
                "Rwys 2, 10, right turn on departure NA.\n"
                "All aircraft climb direct ABC VOR."
            ),
            "runway with no route beside a shared tail",
        ),
        (
            "Rwy 15, climbing left turn direct TPH VORTAC thence...",
            '"thence" without a shared tail',
        ),
        (
            "Rwy 24, climb to 3600, direct to BZA VORTAC.",
            'unsupported "to <alt>," before a route',
        ),
        (
            (
                "Rwy 4, climb direct FBR VOR/DME.\nRwy 22, climb direct FBR VOR/DME, "
                "thence...continue climb in holding pattern (hold northeast, right "
                "turn, 215° inbound) to 9000."
            ),
            '"..." without a preceding "thence"',
        ),
        (
            (
                "Rwy 4, climb direct ABC VOR, continue climb in holding pattern (hold "
                "north, right turns, 135° inbound) to 6000."
            ),
            "hold side contradicts its inbound course",
        ),
        (
            (
                "Rwy 4, climb direct ABC VOR and hold (hold east, right turns, 258° "
                "inbound), continue climb in holding pattern (hold east, left turns, "
                "258° inbound) to 6000."
            ),
            "hold specified twice, differently",
        ),
        (
            (
                "Rwy 29, climb direct MQO VORTAC and hold.\nRwy 11, climb direct MQO "
                "VORTAC."
            ),
            'unmatched phrase ". rwy <n>,"',
        ),
        (
            (
                "Rwy 30, climb direct MSO VOR/DME Climb in MSO VOR/DME holding "
                "pattern (southeast, right turn, 340° inbound) to 13000."
            ),
            'unmatched phrase "climb in <id> vor"',
        ),
        (
            (
                "Rwy 2, climb on a heading between 100° CW 200°.\n"
                "All aircraft, climb direct EED VORTAC before proceeding on course. "
                "Or for climb in visual conditions cross Needles airport at or "
                "above 3400 before proceeding on course."
            ),
            'unmatched phrase "or for climb in"',
        ),
        (
            (
                "Rwy 29, climbing right turn direct EED VORTAC, thence ...\n"
                "... Climb direct EED VORTAC, or for climb in visual conditions "
                "cross Needles airport at or above 3400, then climb in EED holding "
                "pattern (hold NW, right turns, 139° inbound) to 5000 before "
                "proceeding on course."
            ),
            'unmatched phrase ", or for climb"',
        ),
        (
            (
                "Rwy 29, climbing right turn direct EED VORTAC, thence ...\n"
                "... Climb heading 090° to 5000 before proceeding on course. "
                "Do not exceed 200 KIAS until reaching 5000. Or for climb in visual "
                "conditions cross Needles airport at or above 3400 before "
                "proceeding on course."
            ),
            'unmatched phrase "or for climb in"',
        ),
        (
            (
                "Rwy 3, climb heading 033° to 1720 before turning left. Climb "
                "heading 300° to 3000 before turning right."
            ),
            "leg after proceeding on course",
        ),
        (
            (
                "Rwy 16, climb heading 167° to 2700 before turning right. Climb "
                "heading 167° to 3400 before turning right."
            ),
            "leg after proceeding on course",
        ),
        (
            (
                "Rwy 16, climb heading 167° to 2700 before turning right; climb "
                "heading 167° to 3400 before turning left."
            ),
            "leg after proceeding on course",
        ),
        (
            (
                "Rwy 1, NA when R-5311 active and at night. Climb heading 010° to "
                "5000 before proceeding on course."
            ),
            'unmatched phrase "na when r-<n> active"',
        ),
    ],
)
def test_rejects_unsupported_text(text, signature):
    assert signature_of(text) == signature


@pytest.mark.parametrize(
    ("text", "groups"),
    [
        pytest.param(
            fixture_text("afo"),
            [
                RunwayGroup(("16",), (GraphicDeparture("LUNDI"),)),
                RunwayGroup(("34",), (GraphicDeparture("AFTON"),)),
            ],
            id="one charted DP per runway",
        ),
        pytest.param(
            "Use VAMPS (RNAV) DEPARTURE.",
            [RunwayGroup((), (GraphicDeparture("VAMPS (RNAV)"),))],
            id="every runway",
        ),
        pytest.param(
            "Use COEUR D'ALENE DEPARTURE (RNAV1).",
            [RunwayGroup((), (GraphicDeparture("COEUR D'ALENE"),))],
            id="apostrophe and trailing qualifier",
        ),
        pytest.param(
            "See EBSIH DEPARTURE.",
            [RunwayGroup((), (GraphicDeparture("EBSIH"),))],
            id="see",
        ),
        pytest.param(
            "All Rwys, use NASWI TWO (OBSTACLE) DEPARTURE.",
            [RunwayGroup((), (GraphicDeparture("NASWI TWO (OBSTACLE)"),))],
            id="all runways",
        ),
        pytest.param(
            "All runways, climb heading 360° to 5000.",
            [RunwayGroup((), (ClimbHeading(360, to(5000)),))],
            id="a route for every runway",
        ),
        pytest.param(
            "Rwy 8, climb heading 080° to 5000 before proceeding on course.\n"
            "Rwy 26, use SQUAT DEPARTURE.",
            [
                RunwayGroup(("8",), (ClimbHeading(80, to(5000)), ProceedOnCourse())),
                RunwayGroup(("26",), (GraphicDeparture("SQUAT"),)),
            ],
            id="beside a text procedure",
        ),
    ],
)
def test_parses_charted_dp_references(text, groups):
    procedure = parse_departure_procedure(text, airport="XXX", amendment=None)

    assert procedure.runway_groups == tuple(groups)
    assert procedure.graphic_only == all(group.graphic for group in groups)


def _cw(start, end):
    return HeadingSector(start, end, clockwise=True)


def _ccw(start, end):
    return HeadingSector(start, end, clockwise=False)


@pytest.mark.parametrize(
    ("text", "groups"),
    [
        pytest.param(
            "Rwy 2, climb on heading between 040° CW to 200° from DER.",
            [RunwayGroup(("2",), (HeadingRange((_cw(40, 200),)),))],
            id="one sector",
        ),
        pytest.param(
            "Rwys 16L, 16R, climb on a heading between 213° CCW to 353° from DER.",
            [RunwayGroup(("16L", "16R"), (HeadingRange((_ccw(213, 353),)),))],
            id="counterclockwise",
        ),
        pytest.param(
            "Rwy 4, climb on hdg between 250° CW 040° from DER.",
            [RunwayGroup(("4",), (HeadingRange((_cw(250, 40),)),))],
            id="hdg without to",
        ),
        pytest.param(
            "Rwy 30, diverse departures authorized 300° to 120° CW.\n"
            "Rwy 2, diverse departures authorized only from 026° CW to 206°.\n"
            "Rwy 10, diverse departures only between 096° through 275° CW.\n"
            "Rwy 4, diverse departure authorized, climb on heading between 035° CCW "
            "to 218° from DER.",
            [
                RunwayGroup(("30",), (HeadingRange((_cw(300, 120),)),)),
                RunwayGroup(("2",), (HeadingRange((_cw(26, 206),)),)),
                RunwayGroup(("10",), (HeadingRange((_cw(96, 275),)),)),
                RunwayGroup(("4",), (HeadingRange((_ccw(35, 218),)),)),
            ],
            id="diverse departure within headings",
        ),
        pytest.param(
            "Rwy 2, diverse departures authorized only from 026° CW to 206°, with a "
            "min. climb of 302 ft/NM to 600.\n"
            "Rwy 14, diverse departure authorized 135° to 310° CW, requires climb "
            "gradient 254 to 800.\n"
            "Rwy 11, diverse departures authorized 131° CW 184°. Std with a min. "
            "climb of 223 ft per NM to 500.\n"
            "Rwy 6, DER climb on a heading of 340° CW 235° with a std. climb gradient "
            "of 200 ft/NM.",
            [
                RunwayGroup(("2",), (HeadingRange((_cw(26, 206),)),)),
                RunwayGroup(("14",), (HeadingRange((_cw(135, 310),)),)),
                RunwayGroup(("11",), (HeadingRange((_cw(131, 184),)),)),
                RunwayGroup(("6",), (HeadingRange((_cw(340, 235),)),)),
            ],
            id="diverse departure or heading range with a climb gradient",
        ),
        pytest.param(
            "Rwy 20L, climb heading 196° to 1100, then climb on a heading between "
            "226° counter clockwise to 016° from DER.",
            [
                RunwayGroup(
                    ("20L",),
                    (ClimbHeading(196, to(1100)), HeadingRange((_ccw(226, 16),))),
                )
            ],
            id="after a heading leg, spelled out",
        ),
        pytest.param(
            "Rwy 25, climb on a heading between 317° CW to 083° or 206° CCW to 083° "
            "from DER. All other courses: climbing left turn direct DEN VOR/DME.",
            [
                RunwayGroup(("25",), (HeadingRange((_cw(317, 83), _ccw(206, 83))),)),
                RunwayGroup(
                    ("25",),
                    (
                        ClimbingTurn(
                            Turn.LEFT, Direct(NavaidRef("DEN", NavaidType.VOR_DME))
                        ),
                    ),
                ),
            ],
            id="two sectors and all other courses",
        ),
        pytest.param(
            "Rwy 31, climbing right turn on a heading between 085° clockwise to "
            "heading 115° from DER to 7700 before proceeding on course.",
            [
                RunwayGroup(
                    ("31",),
                    (
                        ClimbingTurn(
                            Turn.RIGHT, HeadingRange((_cw(85, 115),), to(7700))
                        ),
                        ProceedOnCourse(),
                    ),
                )
            ],
            id="climbing turn with an altitude",
        ),
        pytest.param(
            "Rwy 8, climb on a heading between 312° CW to 228° from DER, all other "
            "courses climbing left turn direct DEN VOR/DME.",
            [
                RunwayGroup(("8",), (HeadingRange((_cw(312, 228),)),)),
                RunwayGroup(
                    ("8",),
                    (
                        ClimbingTurn(
                            Turn.LEFT, Direct(NavaidRef("DEN", NavaidType.VOR_DME))
                        ),
                    ),
                ),
            ],
            id="comma before all other courses",
        ),
        pytest.param(
            "Rwy 7, climbing left turn on a heading between 256° clockwise to 054° "
            "from DER or climbing right turn on a heading between 179° clockwise to "
            "254° from DER.",
            [
                RunwayGroup(
                    ("7",), (ClimbingTurn(Turn.LEFT, HeadingRange((_cw(256, 54),))),)
                ),
                RunwayGroup(
                    ("7",), (ClimbingTurn(Turn.RIGHT, HeadingRange((_cw(179, 254),))),)
                ),
            ],
            id="or climbing turn alternative",
        ),
        pytest.param(
            "Rwy 13, climbing left turn on a heading between 315° CW to 100° from "
            "DER, or min. climb of 415 ft per NM to 1600 for headings 101° through "
            "314°.",
            [
                RunwayGroup(
                    ("13",), (ClimbingTurn(Turn.LEFT, HeadingRange((_cw(315, 100),))),)
                ),
                RunwayGroup(("13",), (MinimumClimb(415, to(1600)),)),
            ],
            id="minimum climb on the headings left out",
        ),
        pytest.param(
            "Rwy 3, climb on a heading between 030° CW 210° from DER or min climb of "
            "315 ft/NM to 3100 for headings from 211° CW 029°.",
            [
                RunwayGroup(("3",), (HeadingRange((_cw(30, 210),)),)),
                RunwayGroup(("3",), (MinimumClimb(315, to(3100)),)),
            ],
            id="minimum climb per NM written with a slash, headings from a sector",
        ),
        pytest.param(
            "Rwy 34, climb on heading between 070° CW to 155° from DER or climb on "
            "heading between 155° CW to 330° from DER to 3600 before proceeding on "
            "course or minimum climb of 240 ft per NM to 3200 for all other courses.",
            [
                RunwayGroup(("34",), (HeadingRange((_cw(70, 155),)),)),
                RunwayGroup(
                    ("34",),
                    (HeadingRange((_cw(155, 330),), to(3600)), ProceedOnCourse()),
                ),
                RunwayGroup(("34",), (MinimumClimb(240, to(3200)),)),
            ],
            id="minimum climb for all other courses after two ranges",
        ),
        pytest.param(
            "Rwy 6, climbing left turn to a heading between 244° CW to 286° from DER "
            "to 3800 before proceeding on course, or min climb of 320 ft per NM to "
            "2500 for a heading between 287° CW to 243°.",
            [
                RunwayGroup(
                    ("6",),
                    (
                        ClimbingTurn(
                            Turn.LEFT, HeadingRange((_cw(244, 286),), to(3800))
                        ),
                        ProceedOnCourse(),
                    ),
                ),
                RunwayGroup(("6",), (MinimumClimb(320, to(2500)),)),
            ],
            id="turn to a heading between",
        ),
        pytest.param(
            "Rwy 24, climb on a heading between 110° CW to 314° from DER to 3700 "
            "before proceeding on course, or min climb of 240 ft per NM to 2300 for a "
            "heading between 315° CW to 063°, and min climb of 240 ft per NM to 2300 "
            "for a heading between 064° CW to 109°.",
            [
                RunwayGroup(
                    ("24",),
                    (HeadingRange((_cw(110, 314),), to(3700)), ProceedOnCourse()),
                ),
                RunwayGroup(("24",), (MinimumClimb(240, to(2300)),)),
            ],
            id="minimum climb named in two clauses that together leave out the rest",
        ),
        pytest.param(
            "Rwy 4, diverse departures authorized 045° CW 224°. Right turn to "
            "departure heading only.",
            [RunwayGroup(("4",), (HeadingRange((_cw(45, 224),)),))],
            id="right turn only, every heading right of the runway",
        ),
        pytest.param(
            "Rwy 32, climb on heading between 141° CW to 300°. Left turn to departure "
            "heading only.",
            [RunwayGroup(("32",), (HeadingRange((_cw(141, 300),)),))],
            id="left turn only, every heading left of the runway",
        ),
    ],
)
def test_parses_heading_ranges(text, groups):
    procedure = parse_departure_procedure(text, airport="XXX", amendment=None)

    assert procedure.runway_groups == tuple(groups)


@pytest.mark.parametrize(
    ("ending", "legs"),
    [
        ("before turning on course.", (ProceedOnCourse(),)),
        ("before turning southbound.", (ProceedOnCourse(toward=(Compass8.S,)),)),
        ("before turning northeast bound.", (ProceedOnCourse(toward=(Compass8.NE,)),)),
        ("before turning right on course.", (ProceedOnCourse(Turn.RIGHT),)),
        ("before turning west on course.", (ProceedOnCourse(toward=(Compass8.W,)),)),
        (
            "before turning left northbound.",
            (ProceedOnCourse(Turn.LEFT, (Compass8.N,)),),
        ),
        ("before climbing on course.", (ProceedOnCourse(),)),
        ("before proceeding enroute.", (ProceedOnCourse(),)),
        ("before proceeding course.", (ProceedOnCourse(),)),
        ("before proceeding east.", (ProceedOnCourse(toward=(Compass8.E,)),)),
        (
            "before proceeding southeast bound.",
            (ProceedOnCourse(toward=(Compass8.SE,)),),
        ),
        (
            "before proceeding east or southeast bound.",
            (ProceedOnCourse(toward=(Compass8.E, Compass8.SE)),),
        ),
        (
            "before turning west or northwest.",
            (ProceedOnCourse(toward=(Compass8.W, Compass8.NW)),),
        ),
        ("before turning left", (ProceedOnCourse(Turn.LEFT),)),
        (", then proceed on course.", (ProceedOnCourse(),)),
        ("; then on assigned route.", (ProceedOnCourse(),)),
        (", then on assigned heading.", (ProceedOnCourse(),)),
        (", then as filed.", (ProceedOnCourse(),)),
        (" for assigned route.", (ProceedOnCourse(),)),
        ("prior to turning northbound.", (ProceedOnCourse(toward=(Compass8.N,)),)),
        ("prior to turn.", (ProceedOnCourse(),)),
        ("before turning right", (ProceedOnCourse(Turn.RIGHT),)),
        ("before right turn.", (ProceedOnCourse(Turn.RIGHT),)),
        ("prior to left turn.", (ProceedOnCourse(Turn.LEFT),)),
        (
            "before proceeding direct OED VORTAC.",
            (Direct(NavaidRef("OED", NavaidType.VORTAC)),),
        ),
        (
            "before turning left direct to CPN VOR/DME.",
            (ClimbingTurn(Turn.LEFT, Direct(NavaidRef("CPN", NavaidType.VOR_DME))),),
        ),
    ],
)
def test_parses_what_follows_the_climb(ending, legs):
    text = f"Rwy 30, climb heading 300° to 1400 {ending}"

    (group,) = parse_departure_procedure(
        text, airport="X", amendment=None
    ).runway_groups

    assert group.legs == (ClimbHeading(300, to(1400)), *legs)


@pytest.mark.parametrize(
    ("until_text", "until"),
    [
        (
            "to cross BQU VOR/DME at or above MEA/MCA for route of flight",
            EnrouteAltitude(
                ("MEA", "MCA"),
                AltitudeKind.AT_OR_ABOVE,
                "at or above MEA/MCA for route of flight",
            ),
        ),
        (
            "to depart BQU VOR/DME at or above the MEA for direction of flight",
            EnrouteAltitude(
                ("MEA",),
                AltitudeKind.AT_OR_ABOVE,
                "at or above the MEA for direction of flight",
            ),
        ),
        (
            "to MCA or MEA for direction of flight",
            EnrouteAltitude(
                ("MCA", "MEA"), AltitudeKind.TO, "to MCA or MEA for direction of flight"
            ),
        ),
        (
            "until at or above MEA of intended route",
            EnrouteAltitude(
                ("MEA",), AltitudeKind.AT_OR_ABOVE, "at or above MEA of intended route"
            ),
        ),
        (
            "to the appropriate MEA",
            EnrouteAltitude(("MEA",), AltitudeKind.TO, "to the appropriate MEA"),
        ),
        (
            "to cross BQU VOR/DME at or above 4000 or MEA for route of flight",
            EnrouteAltitude(
                ("MEA",),
                AltitudeKind.AT_OR_ABOVE,
                "at or above 4000 or MEA for route of flight",
                feet=4000,
            ),
        ),
        (
            "to MEA/MOCA for route of flight",
            EnrouteAltitude(
                ("MEA", "MOCA"), AltitudeKind.TO, "to MEA/MOCA for route of flight"
            ),
        ),
        (
            ", to cross BQU VOR/DME at or above MEA for route of flight",
            EnrouteAltitude(
                ("MEA",),
                AltitudeKind.AT_OR_ABOVE,
                "at or above MEA for route of flight",
            ),
        ),
    ],
)
def test_hold_climbs_to_an_enroute_minimum(until_text, until):
    text = (
        "Rwy 6, climbing right turn direct BQU VOR/DME, continue climb in BQU "
        f"VOR/DME holding pattern (hold south, left turns, 340° inbound) {until_text}."
    )

    (group,) = parse_departure_procedure(
        text, airport="X", amendment=None
    ).runway_groups

    assert group.legs[-1].until == until


@pytest.mark.parametrize(
    ("until_text", "until"),
    [
        ("to RESER INT", AtFix(FixRef("RESER"))),
        (
            "to EMBER INT/ILA 48 DME",
            Dme(NavaidRef("ILA"), 48.0, FixRef("EMBER")),
        ),
        ("to SATUE/TAL 12.00 DME", Dme(NavaidRef("TAL"), 12.0, FixRef("SATUE"))),
        (
            "to BRICK/MTJ VOR/DME 23.4 DME",
            Dme(NavaidRef("MTJ"), 23.4, FixRef("BRICK")),
        ),
    ],
)
def test_parses_fix_terminators_named_as_intersections_and_dme(until_text, until):
    text = f"Rwy 18, climb via ILA R-151 outbound {until_text} before proceeding on course."

    (group,) = parse_departure_procedure(
        text, airport="X", amendment=None
    ).runway_groups

    assert group.legs[0].until == until


def test_intersection_suffix_needs_a_five_letter_fix():
    assert signature_of("Rwy 18, climb direct ABC INT.") == 'unmatched phrase "<id>."'


def test_radial_without_a_sense_is_left_for_the_drawing():
    text = "Rwy 20, climb on ALW VOR/DME R-201 to 2500."

    (group,) = parse_departure_procedure(
        text, airport="X", amendment=None
    ).runway_groups

    assert group.legs[0].outbound is None


@pytest.mark.parametrize(
    ("course", "outbound"),
    [
        ("R-340 northwest bound to 1800", True),
        ("R-350 southbound to OTH VOR/DME", False),
    ],
)
def test_direction_of_flight_gives_a_radial_its_sense(course, outbound):
    text = f"Rwy 5, climb on heading 046° to intercept OTH VOR/DME {course}."

    (group,) = parse_departure_procedure(
        text, airport="X", amendment=None
    ).runway_groups

    assert group.legs[0].outbound is outbound


def test_radial_takes_the_sense_of_the_same_radial_flown_next():
    text = (
        "Rwy 11, climbing left turn heading 022° to intercept GLL VOR/DME R-221 to "
        "7000, thence...\n...proceed on GLL VOR/DME R-221 to GLL VOR/DME."
    )

    procedure = parse_departure_procedure(text, airport="LMO", amendment=None)

    (turn, _) = procedure.runway_groups[0].legs
    assert turn.then.outbound is False
    assert procedure.shared_tail[0].outbound is False


@pytest.mark.parametrize(
    "text",
    [
        (
            "Rwys 29L/R, climb heading 292° to 2500, then climbing right turn "
            "heading 350° to intercept FRA VORTAC R-230. Cross FRA VORTAC at or "
            "above 6000."
        ),
        (
            "Rwy 22, climbing right turn to intercept FRA VOR R-230 to 8500 before "
            "proceeding on course. Do not exceed 240 KIAS until established direct "
            "FRA VOR."
        ),
    ],
    ids=["crossing its navaid next", "speed limit until direct its navaid"],
)
def test_radial_is_inbound_when_the_route_flies_to_its_navaid(text):
    (group,) = parse_departure_procedure(
        text, airport="X", amendment=None
    ).runway_groups

    (radial,) = [leg.then for leg in group.legs if isinstance(leg, ClimbingTurn)]
    assert radial.outbound is False


def test_visual_climb_radial_takes_the_direction_its_speed_limit_names():
    vcoa = (
        "Rwy 5, obtain ATC approval for VCOA when requesting IFR clearance. Climb "
        "in visual conditions to cross Colonel Tommy C Stiner Airfield at or above "
        "2600 then proceed on VXV R-336 to 3400 before proceeding on course. Do "
        "not exceed 210 KIAS until established on VXV R-336 southeast bound."
    )

    (group,) = parse_procedure(sections_of(None, vcoa), airport="JAU").vcoa

    assert group.then[0].outbound is False


def test_radial_sense_is_not_taken_from_a_different_radial():
    text = (
        "Rwy 11, climb heading 022° to join GLL VOR/DME R-221 to 7000, then "
        "proceed on GLL VOR/DME R-220 to GLL VOR/DME."
    )

    (group,) = parse_departure_procedure(
        text, airport="X", amendment=None
    ).runway_groups

    assert group.legs[0].outbound is None


def test_bare_turns_turn_onto_an_all_aircraft_tail():
    text = (
        "Rwy 9, turn right.\nRwy 27, climbing left turn.\n"
        "All aircraft climb direct to LIN VOR/DME."
    )

    procedure = parse_departure_procedure(text, airport="E45", amendment=None)

    assert procedure.runway_groups == (
        RunwayGroup(("9",), (ClimbingTurn(Turn.RIGHT, None), Thence())),
        RunwayGroup(("27",), (ClimbingTurn(Turn.LEFT, None), Thence())),
    )
    assert procedure.shared_tail == (Direct(NavaidRef("LIN", NavaidType.VOR_DME)),)


def test_ellipsis_alone_leads_into_an_all_aircraft_tail():
    text = (
        "Rwy 11, climbing left turn heading 022° to intercept GLL VOR/DME R-221 to "
        "7000...\nRwy 29, climbing right turn, thence...\n"
        "...All aircraft proceed direct GLL VOR/DME."
    )

    procedure = parse_departure_procedure(text, airport="LMO", amendment=None)

    assert [group.legs[-1] for group in procedure.runway_groups] == [Thence(), Thence()]
    assert procedure.runway_groups[1].legs[0] == ClimbingTurn(Turn.RIGHT, None)
    assert procedure.shared_tail == (Direct(NavaidRef("GLL", NavaidType.VOR_DME)),)


def test_thence_may_open_a_sentence_of_its_own():
    text = (
        "Rwy 16, climb heading 156° to 5000, then climbing right turn direct RLY "
        "VOR/DME. Thence ...\nRwy 34, climbing left turn direct RLY VOR/DME; thence "
        "...\n... Continue climb in RLY VOR/DME holding pattern (hold N, right "
        "turns, 159° inbound) to 9000."
    )

    procedure = parse_departure_procedure(text, airport="WRL", amendment=None)

    rly = NavaidRef("RLY", NavaidType.VOR_DME)
    assert [group.legs[-1] for group in procedure.runway_groups] == [Thence(), Thence()]
    assert procedure.shared_tail == (
        ClimbInHold(rly, HoldSpec(Compass8.N, Turn.RIGHT, 159), to(9000)),
    )


def test_turn_with_no_route_needs_a_shared_tail():
    text = "Rwy 6, climbing right turn direct ABC VOR. Rwy 24, turn left."

    assert signature_of(text) == "turn without a route"


BRK = NavaidRef("BRK", NavaidType.VOR_DME)
HOLD_NW = HoldSpec(Compass8.NW, Turn.LEFT, 159)
MEA_MCA = EnrouteAltitude(
    ("MEA", "MCA"), AltitudeKind.AT_OR_ABOVE, "at or above MEA/MCA for route of flight"
)


@pytest.mark.parametrize(
    ("tail", "hold"),
    [
        pytest.param(
            "...continue climb in holding pattern (hold NW, LT, 159° inbound) to "
            "cross BRK VOR/DME at or above MEA/MCA for route of flight.",
            ClimbInHold(BRK, HOLD_NW, MEA_MCA),
            id="fix named by the crossing",
        ),
        pytest.param(
            "...climb in holding pattern (BRK VOR/DME hold NW, LT, 159° inbound) to "
            "cross BRK VOR/DME at or above MEA/MCA for route of flight.",
            ClimbInHold(BRK, HOLD_NW, MEA_MCA),
            id="fix named inside the parentheses",
        ),
        pytest.param(
            "...continue climb to 13000 in BRK VOR/DME holding pattern (hold NW, LT, "
            "159° inbound).",
            ClimbInHold(BRK, HOLD_NW, to(13000)),
            id="altitude before the hold",
        ),
        pytest.param(
            "...climb-in-holding pattern (NW, LT, 159° inbound) to 13000.",
            ClimbInHold(NavaidRef("BRK", NavaidType.VOR_DME), HOLD_NW, to(13000)),
            id="hyphenated, at the tail's only fix",
        ),
        pytest.param(
            "...continue climb in hold (hold NW, LT, 159° inbound) to 13000.",
            ClimbInHold(BRK, HOLD_NW, to(13000)),
            id="in hold",
        ),
        pytest.param(
            "...climb in hold in BRK VOR/DME holding pattern (hold NW, LT, 159° "
            "inbound) to 13000.",
            ClimbInHold(BRK, HOLD_NW, to(13000)),
            id="in hold in the fix's holding pattern",
        ),
        pytest.param(
            "...continue climbing in holding (NW, LT, 159° inbound) to 13000.",
            ClimbInHold(BRK, HOLD_NW, to(13000)),
            id="climbing in holding",
        ),
        pytest.param(
            "...climb in holding pattern, (hold, NW, LT 159°, inbound), to cross "
            "BRK VOR/DME at or above MEA/MCA for route of flight.",
            ClimbInHold(BRK, HOLD_NW, MEA_MCA),
            id="commas left out or added",
        ),
        pytest.param(
            "...climb in BRK VOR/DME holding pattern (hold NW, LT, 159° bearing "
            "inbound) to 13000.",
            ClimbInHold(BRK, HOLD_NW, to(13000)),
            id="inbound course printed as a bearing",
        ),
        pytest.param(
            "...if required, continue climb in holding pattern (hold NW, LT, 159° "
            "inbound) to cross BRK VOR/DME at or above MEA/MCA for route of flight.",
            ClimbInHold(BRK, HOLD_NW, MEA_MCA),
            id="if required",
        ),
    ],
)
def test_hold_fix_may_be_named_anywhere_in_the_hold(tail, hold):
    text = f"Rwy 13, climbing left turn direct BRK VOR/DME, thence...\n{tail}"

    procedure = parse_departure_procedure(text, airport="COS", amendment=None)

    assert procedure.shared_tail == (hold,)


def test_hold_fixes_named_twice_must_agree():
    text = (
        "Rwy 13, climbing left turn direct BRK VOR/DME, continue climb in BRK "
        "holding pattern (hold NW, LT, 159° inbound) to cross ABC VOR at or above "
        "9000."
    )

    assert signature_of(text) == "hold crossing names a different fix"


MQO = NavaidRef("MQO", NavaidType.VORTAC)
MQO_HOLD = ClimbInHold(MQO, HoldSpec(Compass8.SE, Turn.LEFT, 306), to(4000))


@pytest.mark.parametrize(
    ("text", "hold"),
    [
        pytest.param(
            "Rwy 29, climb direct MQO VORTAC and hold, continue climb in MQO "
            "holding pattern (hold southeast, left turns, 306° inbound) to 4000.",
            MQO_HOLD,
            id="pattern given by the climb",
        ),
        pytest.param(
            "Rwy 29, climb direct MQO VORTAC and hold (southeast, left turns, 306°, "
            "inbound), continue climb-in-hold to 4000.",
            MQO_HOLD,
            id="pattern given by the hold",
        ),
    ],
)
def test_and_hold_announces_the_climb_in_hold_that_follows(text, hold):
    (group,) = parse_departure_procedure(
        text, airport="X", amendment=None
    ).runway_groups

    assert group.legs[1:] == (hold,)


def test_shared_tail_may_follow_the_last_thence_on_its_line():
    text = (
        "Rwy 4, climbing left turn direct FBR VOR/DME, thence...\n"
        "Rwy 22, climbing right turn direct FBR VOR/DME, thence...continue climb in "
        "FBR VOR/DME holding pattern (hold northeast, right turn, 215° inbound) to "
        "9000."
    )

    procedure = parse_departure_procedure(text, airport="FBR", amendment=None)

    assert [group.legs[-1] for group in procedure.runway_groups] == [Thence(), Thence()]
    assert procedure.shared_tail == (
        ClimbInHold(
            NavaidRef("FBR", NavaidType.VOR_DME),
            HoldSpec(Compass8.NE, Turn.RIGHT, 215),
            to(9000),
        ),
    )


RSK = NavaidRef("RSK", NavaidType.VORTAC)
RSK_HOLD = ClimbInHold(RSK, HoldSpec(Compass8.E, Turn.LEFT, 252), to(9000))


def test_sentence_continuing_a_route_before_the_next_runway_joins_its_group():
    text = (
        "Rwys 5, 23, climbing right turn direct RSK VORTAC. Continue climb in RSK "
        "VORTAC holding pattern (hold east, left turn, 252° inbound) to 9000.\n"
        "Rwy 7, climb direct RSK VORTAC. Continue climb in RSK VORTAC holding "
        "pattern (hold east, left turn, 252° inbound) to 9000."
    )

    groups = parse_departure_procedure(
        text, airport="FMN", amendment=None
    ).runway_groups

    assert groups == (
        RunwayGroup(("5", "23"), (ClimbingTurn(Turn.RIGHT, Direct(RSK)), RSK_HOLD)),
        RunwayGroup(("7",), (Direct(RSK), RSK_HOLD)),
    )


def test_sentence_after_the_last_of_routes_that_end_apart_is_not_read():
    text = (
        "Rwy 5, climb direct RSK VORTAC.\nRwy 7, climb direct ABC VOR. Continue "
        "climb in holding pattern (hold east, left turn, 252° inbound) to 9000."
    )

    unread = 'unmatched phrase "continue climb in holding"'

    procedure, unparsed = read_in_part(text)

    assert procedure.runway_groups == ()
    assert unparsed == [(("5",), unread, False), (("7",), unread, False)]


def test_crossing_sentence_labels_the_fix_just_reached():
    text = (
        "Rwy 9, turn right.\nAll aircraft climb direct LIN VOR/DME. Cross LIN "
        "VOR/DME at or above 5000."
    )

    tail = parse_departure_procedure(text, airport="E45", amendment=None).shared_tail

    lin = NavaidRef("LIN", NavaidType.VOR_DME)
    assert tail == (
        Direct(lin),
        CrossAt(lin, Altitude(5000, AltitudeKind.AT_OR_ABOVE, "at or above 5000")),
    )


MZB = NavaidRef("MZB", NavaidType.VORTAC)
GUP = NavaidRef("GUP")
MENDO = FixRef("MENDO")


def at_or_above(feet: int) -> Altitude:
    return Altitude(feet, AltitudeKind.AT_OR_ABOVE, f"at or above {feet}")


@pytest.mark.parametrize(
    ("text", "branch"),
    [
        pytest.param(
            "Rwy 9, climbing left turn direct MZB VORTAC, thence...\nRwy 27, climbing "
            "right turn direct MZB VORTAC, thence...\n...aircraft departing MZB "
            "VORTAC R-180 CW R-360 climb on course. All others climb in MZB VORTAC "
            "holding pattern (hold w, right turn, 075° inbound) to cross MZB VORTAC "
            "at or above 2300 before proceeding on course.",
            SectorBranch(
                MZB,
                (HeadingSector(180, 360, clockwise=True),),
                True,
                (
                    ClimbInHold(
                        MZB, HoldSpec(Compass8.W, Turn.RIGHT, 75), at_or_above(2300)
                    ),
                    ProceedOnCourse(),
                ),
            ),
            id="radials, opening the shared tail",
        ),
        pytest.param(
            "Rwy 6, turn left.\nAll aircraft climb direct GUP VORTAC. Departures via "
            "GUP R-190 CW R-242 climbing left turn on course. Departures via GUP R-243 "
            "CW R-189 climb in GUP holding pattern (SW, right turns, 047° inbound) to "
            "cross GUP at or above 9000.",
            SectorBranch(
                GUP,
                (HeadingSector(190, 242, clockwise=True),),
                True,
                (
                    ClimbInHold(
                        GUP, HoldSpec(Compass8.SW, Turn.RIGHT, 47), at_or_above(9000)
                    ),
                ),
                Turn.LEFT,
            ),
            id="others named as the sectors' complement, with a turn on course",
        ),
        pytest.param(
            "Rwy 12, climbing right turn heading 134° to intercept the PXN VORTAC "
            "R-061 to MENDO INT. Aircraft departing MENDO INT heading 230° CW 150°, "
            "climb on course. All others, climb in MENDO INT holding pattern (hold "
            "NE, right turns, 241° inbound) to 3000.",
            SectorBranch(
                MENDO,
                (HeadingSector(230, 150, clockwise=True),),
                False,
                (ClimbInHold(MENDO, HoldSpec(Compass8.NE, Turn.RIGHT, 241), to(3000)),),
            ),
            id="headings at a fix, continuing a runway's route",
        ),
        pytest.param(
            "Rwy 8, climbing left turn direct GUP VORTAC, thence...\nAircraft "
            "departing GUP VORTAC on radials 161° CW 336° climb on course. All other "
            "aircraft climb in GUP holding pattern (SW, right turns, 047° inbound) to "
            "3000.",
            SectorBranch(
                NavaidRef("GUP", NavaidType.VORTAC),
                (HeadingSector(161, 336, clockwise=True),),
                True,
                (ClimbInHold(GUP, HoldSpec(Compass8.SW, Turn.RIGHT, 47), to(3000)),),
            ),
            id="sector printed on radials, below thence with no ellipsis",
        ),
    ],
)
def test_sector_branch_at_the_fix_just_reached(text, branch):
    procedure = parse_departure_procedure(text, airport="XXX", amendment=None)

    legs = procedure.shared_tail or procedure.runway_groups[-1].legs
    assert legs[-1] == branch


BRANCH_AT_PDZ = (
    "Rwy 26, climbing left turn direct PDZ VORTAC. Aircraft departing PDZ R-091 CW "
    "R-140 {on_course}. All others {others}"
)
PDZ_HOLD = (
    "climb in PDZ VORTAC holding pattern (hold NE, right turns, 210° inbound) to "
    "cross PDZ VORTAC at or above"
)


@pytest.mark.parametrize(
    ("text", "signature"),
    [
        pytest.param(
            "Rwy 3, turn right, aircraft departing FLG VOR/DME R-160 CW R-175 climb on "
            "course. All others climb direct FLG VOR/DME.",
            "sector branch at a fix not just reached",
            id="from the runway",
        ),
        pytest.param(
            BRANCH_AT_PDZ.format(
                on_course="climb to 5000 on course", others=f"{PDZ_HOLD} 4900."
            ),
            'unmatched phrase "climb to <n> on"',
            id="sector climbing to an altitude of its own",
        ),
        pytest.param(
            BRANCH_AT_PDZ.format(
                on_course="climb on course",
                others=f"{PDZ_HOLD}: R-141 CW R-230 4900; R-281 CW R-090 7700.",
            ),
            "altitude by sector",
            id="others climbing to altitudes by sector",
        ),
        pytest.param(
            "Rwy 26, climbing left turn direct PDZ VORTAC. Aircraft departing PDZ "
            "R-091 CW R-140 climb on course. Aircraft departing PDZ R-140 CW R-090 "
            f"{PDZ_HOLD} 4900.",
            "other branch not the sectors' complement",
            id="others named as sectors that overlap",
        ),
        pytest.param(
            BRANCH_AT_PDZ.format(
                on_course="climb on course",
                others=f"{PDZ_HOLD} 4900. Proceed direct PDZ VORTAC.",
            ),
            "leg after a sector branch",
            id="a sentence after the branch",
        ),
    ],
)
def test_sector_branch_is_refused(text, signature):
    assert signature_of(text) == signature


@pytest.mark.parametrize(
    ("sentence", "until"),
    [
        ("Do not exceed 150 KIAS until reaching 1700 MSL.", "reaching 1700 MSL"),
        (
            "Do not exceed 210 KIAS until established on heading 245°.",
            "established on heading 245°",
        ),
        (
            "Do not exceed 240 KIAS until established on the LKV VORTAC R-158.",
            "established on the LKV VORTAC R-158",
        ),
        ("Do not exceed 180 KIAS until passing BGQ VORTAC.", "passing BGQ VORTAC"),
    ],
)
def test_speed_limit_sentence_applies_to_the_last_leg_flown(sentence, until):
    text = (
        "Rwy 6, climbing left turn heading 245° to 3000 before proceeding on course. "
        f"{sentence}\nRwy 24, climb heading 245° to 2400 before proceeding on course."
    )

    groups = parse_departure_procedure(
        text, airport="CRQ", amendment=None
    ).runway_groups

    turn, on_course = groups[0].legs
    assert turn.then.speed.until_phrase == until
    assert on_course == ProceedOnCourse()


def test_speed_limit_sentence_before_the_next_runway_limits_its_heading_range():
    text = (
        "Rwy 10R, climb on a heading between 160° CW to 278° from DER. Do not exceed "
        "150 KIAS until established south-southwest bound.\nRwy 14, climb on a "
        "heading between 147° CW to 320° from DER."
    )

    groups = parse_departure_procedure(
        text, airport="DJT", amendment=None
    ).runway_groups

    speed = SpeedRestriction(150, "established south-southwest bound")
    assert groups[0].legs == (HeadingRange((_cw(160, 278),), speed=speed),)


def test_speed_limit_sentence_leading_into_the_tail_limits_only_the_last_route():
    text = (
        "Rwy 9, climbing right turn on heading 180° thence...\n"
        "Rwy 27, climbing left turn on heading 140°. Do not exceed 200 KIAS until "
        "turn completion, thence...\n... direct LAS VORTAC."
    )

    procedure, unparsed = parse_procedure_in_part(
        Sections(None, None, text, None, None, None), airport="X"
    )

    (group,) = procedure.runway_groups
    assert group.runways == ("27",)
    assert group.legs[0].then.speed == SpeedRestriction(200, "turn completion")
    assert group.legs[-1] == Thence()
    assert procedure.shared_tail == (Direct(NavaidRef("LAS", NavaidType.VORTAC)),)
    assert [u.runways for u in unparsed] == [("9",)]


@pytest.mark.parametrize(
    ("text", "signature"),
    [
        pytest.param(
            "Rwy 8, climb heading 080° to 5000. All other courses: climbing left "
            "turn direct DEN VOR/DME.",
            'unmatched phrase "all other courses:"',
            id="a route for all other courses",
        ),
        pytest.param(
            "Rwy 8, climb heading 080° to 5000 or min. climb of 300 ft per NM to "
            "3000 for all other courses.",
            'unmatched phrase "or min. climb"',
            id="a minimum climb for all other courses",
        ),
        pytest.param(
            "Rwy 13, climb on a heading between 315° CW to 100° from DER, or min. "
            "climb of 415 ft per NM to 1600 for all other courses. All other "
            "courses: climb heading 130° to 3000 before proceeding on course.",
            'unmatched phrase "all other courses:"',
            id="a route for all other courses after a minimum climb",
        ),
    ],
)
def test_alternatives_for_other_courses_need_a_heading_range_before_them(
    text, signature
):
    assert signature_of(text) == signature


@pytest.mark.parametrize("headings", ["101° through 200°", "314° through 101°"])
def test_minimum_climb_names_only_the_headings_the_range_leaves_out(headings):
    text = (
        "Rwy 13, climb on a heading between 315° CW to 100° from DER, or min. "
        f"climb of 415 ft per NM to 1600 for headings {headings}."
    )

    assert signature_of(text) == "minimum climb headings not left out by the range"


def test_turn_restriction_contradicting_the_heading_range_is_refused():
    text = "Rwy 4, diverse departures authorized 045° CW 224°. Left turn to departure heading only."

    assert signature_of(text) == "turn restriction beside a heading range"


def test_minimum_climbs_that_differ_by_heading_are_refused():
    text = (
        "Rwy 24, climb on a heading between 110° CW to 314° from DER, or min climb of "
        "240 ft per NM to 2300 for a heading between 315° CW to 063°, and min climb of "
        "300 ft per NM to 2300 for a heading between 064° CW to 109°."
    )

    assert signature_of(text) == "minimum climbs that differ by heading"


def test_heading_range_group_need_not_continue_to_the_shared_tail():
    text = (
        "Rwy 7, climb on a heading between 315° CW to 218° from DER. All other "
        "courses: climbing right turn direct DEN VOR/DME, thence...\n"
        "...climb in DEN VOR/DME holding pattern (hold South, right turns, 343° "
        "inbound) to 16500 before proceeding on course."
    )

    procedure = parse_departure_procedure(text, airport="DEN", amendment=None)

    assert [len(group.legs) for group in procedure.runway_groups] == [1, 2]
    assert procedure.shared_tail is not None


DTA_HOLD_SENTENCE = (
    "limb in DTA VORTAC holding pattern (South, left turns, 004° inbound) to 9600"
)
DTA_OR_VISUAL_CLIMB = (
    "Rwy 4, climbing left turn on DTA R-141 to DTA VORTAC, c"
    f"{DTA_HOLD_SENTENCE} or for climb in visual conditions cross Fillmore Muni "
    "airport at or above 6600, then climb on DTA R-146 to DTA VORTAC. Continue c"
)


def test_sentence_ending_the_runways_own_route_continues_its_visual_climb():
    procedure = parse_departure_procedure(
        f"{DTA_OR_VISUAL_CLIMB}{DTA_HOLD_SENTENCE}.", airport="XXX", amendment=None
    )

    (group,), (vcoa,) = procedure.runway_groups, procedure.vcoa
    assert isinstance(vcoa.then[-1], ClimbInHold)
    assert vcoa.then[-1] == group.legs[-1]


@pytest.mark.parametrize(
    "text",
    [
        f"{DTA_OR_VISUAL_CLIMB}{DTA_HOLD_SENTENCE.replace('9600', '9000')}.",
        f"{DTA_OR_VISUAL_CLIMB}{DTA_HOLD_SENTENCE}.".replace(
            ", then climb on DTA R-146 to DTA VORTAC", ""
        ),
    ],
    ids=["another altitude", "visual climb not at the hold's fix"],
)
def test_sentence_that_may_not_continue_the_visual_climb_is_unread(text):
    assert signature_of(text).startswith("unmatched phrase")


@pytest.mark.parametrize(
    ("holds", "borrowed"),
    [
        (("338",), HoldSpec(Compass8.S, Turn.RIGHT, 338)),
        (("338", "350"), None),
    ],
    ids=["the one pattern printed there", "two patterns printed there"],
)
def test_hold_printed_without_its_pattern_takes_it_from_the_text(holds, borrowed):
    routes = "\n".join(
        f"Rwy {number}, climb direct BKE VOR/DME, climb in BKE VOR/DME holding "
        f"pattern (hold S, right turns, {inbound}° inbound) to 9000."
        for number, inbound in enumerate(holds, start=1)
    )
    text = (
        f"{routes}\nRwy 35, for climb in visual conditions, cross BKE VOR/DME at or "
        "above 6900, then climb-in-hold to at or above MEA/MCA for route of flight."
    )

    (vcoa,) = parse_procedure(sections_of(text), airport="XXX").vcoa

    (hold,) = vcoa.then
    assert (hold.fix.ident, hold.hold) == ("BKE", borrowed)
    assert hold.until.kind == AltitudeKind.AT_OR_ABOVE


def _vcoa(runways, feet, then=None, cross=None, bound=None):
    return VcoaGroup(runways, cross, feet, then or (ProceedOnCourse(),), bound)


@pytest.mark.parametrize(
    ("text", "groups", "vcoa"),
    [
        pytest.param(
            "Rwy 15, climb heading 148° to 1100 before proceeding on course or "
            "for climb in visual conditions: cross Central Maine/ Norridgewock "
            "at or above 1500 before proceeding on course.",
            [RunwayGroup(("15",), (ClimbHeading(148, to(1100)), ProceedOnCourse()))],
            [_vcoa(("15",), 1500)],
            id="or-alternative after the legs",
        ),
        pytest.param(
            "Rwy 10, climbing right turn heading 120° to 2000 before turning north, "
            "or for climb in visual conditions, cross Cyril E King airport at or "
            "above 2000 before proceeding on course. When executing VCOA, notify "
            "ATC prior to departure.\nRwy 28, climb heading 280° to 2000 before "
            "turning north.",
            [
                RunwayGroup(
                    ("10",),
                    (
                        ClimbingTurn(Turn.RIGHT, ClimbHeading(120, to(2000))),
                        ProceedOnCourse(toward=(Compass8.N,)),
                    ),
                ),
                RunwayGroup(
                    ("28",),
                    (
                        ClimbHeading(280, to(2000)),
                        ProceedOnCourse(toward=(Compass8.N,)),
                    ),
                ),
            ],
            [_vcoa(("10",), 2000)],
            id="comma-or alternative and notify ATC",
        ),
        pytest.param(
            "Rwys 8, 26, for climb in visual conditions, cross Central Airport "
            "at or above 3700 before proceeding on course.",
            [],
            [_vcoa(("8", "26"), 3700)],
            id="visual climb as the runway's only procedure",
        ),
        pytest.param(
            "Rwy 10, climb on heading 147° to 12200 before proceeding on course.\n"
            "Rwys 10, 28, for climb in visual conditions: cross Yampa Valley "
            "airport at or above 9700 before proceeding on course.",
            [RunwayGroup(("10",), (ClimbHeading(147, to(12200)), ProceedOnCourse()))],
            [_vcoa(("10", "28"), 9700)],
            id="separate sentence per runway list",
        ),
        pytest.param(
            "Rwy 36, climb heading 360° to 1200 before proceeding on course. For "
            "climb in visual conditions: cross Augusta Rgnl at Bush Fld airport at "
            "or above 1700 MSL, before proceeding on course.",
            [RunwayGroup(("36",), (ClimbHeading(360, to(1200)), ProceedOnCourse()))],
            [_vcoa(("36",), 1700)],
            id="sentence alternative, connector in the name, comma before",
        ),
        pytest.param(
            "Rwy 3, climbing right turn heading 160° to 9000 before proceeding on "
            "course, or for climb in visual conditions: Cross Durango-La Plata "
            "County Airport Southeast bound at or above 8200 MSL, then proceed on "
            "DRO VOR/DME R-125 outbound to RESER.",
            [
                RunwayGroup(
                    ("3",),
                    (
                        ClimbingTurn(Turn.RIGHT, ClimbHeading(160, to(9000))),
                        ProceedOnCourse(),
                    ),
                )
            ],
            [
                _vcoa(
                    ("3",),
                    8200,
                    (
                        Radial(
                            NavaidRef("DRO", NavaidType.VOR_DME),
                            125,
                            True,
                            AtFix(FixRef("RESER")),
                        ),
                    ),
                    bound=Compass8.SE,
                )
            ],
            id="crossing direction",
        ),
        pytest.param(
            "All runways, obtain ATC approval for VCOA when requesting IFR "
            "clearance. Climb in visual conditions to cross ADKIN westbound at or "
            "above 5600 before proceeding on course.",
            [],
            [_vcoa((), 5600, cross=FixRef("ADKIN"), bound=Compass8.W)],
            id="full VCOA wording inside the section, crossing a fix",
        ),
        pytest.param(
            "Rwy 2, use SQUAT DEPARTURE.\n"
            "Rwys 11, 20, climbing left turn direct EED VORTAC, thence ...\n"
            "... Climb in EED holding pattern (hold NW, right turns, 139° inbound) "
            "to 5000 before proceeding on course. Or for climb in visual conditions "
            "cross Needles airport at or above 3400 before proceeding on course.",
            [
                RunwayGroup(("2",), (GraphicDeparture("SQUAT"),)),
                RunwayGroup(
                    ("11", "20"),
                    (
                        ClimbingTurn(
                            Turn.LEFT, Direct(NavaidRef("EED", NavaidType.VORTAC))
                        ),
                        Thence(),
                    ),
                ),
            ],
            [_vcoa(("11", "20"), 3400)],
            id="after the shared tail, for the runways flying it",
        ),
    ],
)
def test_parses_visual_climbs_written_into_the_departure_procedure(text, groups, vcoa):
    procedure = parse_departure_procedure(text, airport="XXX", amendment=None)

    assert procedure.runway_groups == tuple(groups)
    assert procedure.vcoa == tuple(vcoa)


DDH_OR_VISUAL_CLIMB = (
    "Rwy 13, climbing left turn direct CAM VOR/DME, continue climb-in-hold (North, "
    "right turns, 160° inbound) to 4400 before proceeding on course or...\n"
    "Rwy 31, climbing right turn direct CAM VOR/DME, continue climb-in-hold (North, "
    "right turns, 160° inbound) to 4400 before proceeding on course or...\n"
    "...for climb in visual conditions: cross William H Morse State airport at or "
    "above 3300 before proceeding on course. When executing VCOA, notify ATC prior "
    "to departure."
)


EAA_VISUAL_CLIMB = (
    "Rwy 25, climb heading 266° to 6700 before proceeding on course.\n"
    "...for climb in visual conditions, cross Eagle airport at or above 4800 "
    "before proceeding on course. When executing VCOA, notify ATC prior to "
    "departure."
)
EAA_MINIMUMS = (
    "Rwy 7, 4000-3 for climb in visual conditions...\n"
    "Rwy 25, std w/min climb of 695' to 6700 or 4000-3 for climb in visual "
    "conditions..."
)


@pytest.mark.parametrize(
    ("text", "minimums", "runways", "vcoa"),
    [
        pytest.param(
            DDH_OR_VISUAL_CLIMB,
            None,
            [("13",), ("31",)],
            [_vcoa(("13", "31"), 3300)],
            id='after routes ending "or..."',
        ),
        pytest.param(
            DDH_OR_VISUAL_CLIMB.replace("...for climb", "Rwys 13, 31,...for climb"),
            None,
            [("13",), ("31",)],
            [_vcoa(("13", "31"), 3300)],
            id='after routes ending "or...", under a header naming them',
        ),
        pytest.param(
            EAA_VISUAL_CLIMB,
            EAA_MINIMUMS,
            [("25",)],
            [_vcoa(("7", "25"), 4800)],
            id="after routes ending on course",
        ),
        pytest.param(
            "Rwy 13, climb heading 132° to 600 then turn left direct SGD VORTAC "
            "before proceeding on course.\nRwy 31, climbing right turn direct SGD "
            "VORTAC before proceeding on course.\n... for climb in visual "
            "conditions, cross Gnoss Fld at or above 1900 MSL then proceed direct "
            "SGD VORTAC before proceeding on course.",
            "Rwy 13, 400-2¼ or std w/min climb of 580' per NM to 500.\n"
            "Rwy 31, 600-2½ w/min climb of 285' per NM to 1500 or std w/min climb "
            "of 679' per NM to 800 or 2000-2½ for climb in visual conditions...",
            [("13",), ("31",)],
            [
                VcoaGroup(
                    ("31",),
                    None,
                    1900,
                    (Direct(NavaidRef("SGD", NavaidType.VORTAC)), ProceedOnCourse()),
                )
            ],
            id="only for the runways with a visual-climb minimum",
        ),
    ],
)
def test_visual_climb_on_a_line_of_its_own_is_for_the_runways_it_names(
    text, minimums, runways, vcoa
):
    procedure = parse_departure_procedure(
        text, airport="XXX", amendment=None, takeoff_minimums=minimums
    )

    assert [group.runways for group in procedure.runway_groups] == runways
    assert procedure.vcoa == tuple(vcoa)


@pytest.mark.parametrize(
    ("text", "minimums", "signature"),
    [
        pytest.param(
            EAA_VISUAL_CLIMB,
            None,
            "visual climb without a runway",
            id="no runway with a visual-climb minimum",
        ),
        pytest.param(
            "Rwy 7, climb heading 070° to 3000 before proceeding on course, or for "
            "climb in visual conditions, cross Eagle airport at or above 3000 before "
            f"proceeding on course.\n{EAA_VISUAL_CLIMB}",
            EAA_MINIMUMS,
            "second visual climb for a runway",
            id="a runway with a visual climb already",
        ),
        pytest.param(
            "Rwy 19, climb heading 195° to 1500 before turning on course.\n"
            "Rwy 29, climb heading 287° to 1500 before turning on course. For climb "
            "in visual conditions. Cross Sparta/Fort Mc Coy airport at or above "
            "1800 MSL before proceeding on course.",
            "Rwy 19, 500-2¾ w/min climb of 217' per NM to 1800, or 1100-2½, for "
            "climb in visual conditions.",
            "visual climb from a runway with no visual-climb minimum",
            id="from a runway with no visual-climb minimum",
        ),
    ],
)
def test_visual_climb_the_takeoff_minimums_do_not_allow_is_refused(
    text, minimums, signature
):
    with pytest.raises(ParseError) as error:
        parse_departure_procedure(
            text, airport="XXX", amendment=None, takeoff_minimums=minimums
        )

    assert error.value.signature == signature


def test_visual_climb_after_the_shared_tail_is_for_the_runways_allowed_it():
    procedure = parse_departure_procedure(
        "Rwy 2, climb heading 015° to 1700, then climbing right turn direct EED "
        "VORTAC, thence...\n"
        "Rwys 11, 20, climbing left turn direct EED VORTAC, thence ...\n"
        "... Climb in EED holding pattern (hold NW, right turns, 139° inbound) "
        "to 5000 before proceeding on course. Or for climb in visual conditions "
        "cross Needles airport at or above 3400 before proceeding on course.",
        airport="XXX",
        amendment=None,
        takeoff_minimums=(
            "Rwy 11, std w/min climb of 235' per NM to 2800, or 2600-3 for climb in "
            "visual conditions.\nRwy 20, std w/min climb of 420' per NM to 3700, or "
            "2600-3 for climb in visual conditions."
        ),
    )

    assert procedure.vcoa == (_vcoa(("11", "20"), 3400),)


def test_visual_climb_the_takeoff_minimums_do_not_allow_withholds_no_route():
    text = (
        "Rwy 19, climb heading 195° to 1500 before turning on course.\n"
        "Rwy 29, climb heading 287° to 1500 before turning on course. For climb "
        "in visual conditions. Cross Sparta/Fort Mc Coy airport at or above "
        "1800 MSL before proceeding on course."
    )

    procedure, unparsed = read_in_part(
        text, takeoff_minimums="Rwy 19, 1100-2½ for climb in visual conditions."
    )

    assert [group.runways for group in procedure.runway_groups] == [("19",), ("29",)]
    assert procedure.vcoa == ()
    assert unparsed == [
        ((), "visual climb from a runway with no visual-climb minimum", True)
    ]


def test_route_ending_or_without_its_visual_climb_is_unread():
    text = DDH_OR_VISUAL_CLIMB[: DDH_OR_VISUAL_CLIMB.index("\n...")]

    procedure, unparsed = read_in_part(text)

    assert procedure.runway_groups == ()
    assert sorted(unparsed) == [
        (("13",), '"or..." without a visual climb', False),
        (("31",), '"or..." without a visual climb', False),
    ]


def test_runway_named_with_its_reciprocal_departs_without_a_route():
    procedure = parse_departure_procedure(
        "Rwy 5/23, diverse departure procedures NA at night.",
        airport="XXX",
        amendment=None,
    )

    assert procedure.runway_groups == (RunwayGroup(("5", "23"), ()),)


@pytest.mark.parametrize(
    ("text", "runways"),
    [
        pytest.param(
            "Rwy 14, std with a min. climb gradient of 280 ft/NM to 3800.\n"
            "Rwy 32, std with a min. climb gradient of 250 ft/NM to 3800.",
            [("14",), ("32",)],
            id="a climb gradient",
        ),
        pytest.param(
            "Rwy 24, std with a min. climb of 214 ft/NM to 500 or 300-1 1/2. "
            "Alternatively, with std takeoff mins and a std 200 ft/NM climb "
            "gradient takeoff must occur no later than 1400 prior to DER.",
            [("24",)],
            id="or a ceiling and visibility, and where to take off instead",
        ),
        pytest.param(
            "Rwy 25, 300-1 1/2 or std with a min. climb of 208 ft/NM to 600. "
            "Alternatively, with std takeoff mins and std 200 ft/NM climb gradient, "
            "takeoff must occur no later than 1300 prior to DER.",
            [("25",)],
            id="a ceiling and visibility first",
        ),
    ],
)
def test_runway_given_only_takeoff_minimums_departs_without_a_route(text, runways):
    procedure = parse_departure_procedure(text, airport="XXX", amendment=None)

    assert procedure.runway_groups == tuple(RunwayGroup(r, ()) for r in runways)


def test_inline_visual_climbs_come_before_the_vcoa_section():
    sections = Sections(
        amendment=None,
        takeoff_minimums=None,
        departure_procedure=(
            "Rwy 4, climb heading 040° to 3000 before proceeding on course, or for "
            "climb in visual conditions: cross Test airport at or above 2500 before "
            "proceeding on course."
        ),
        vcoa=(
            "Rwy 22, obtain ATC approval for VCOA when requesting IFR clearance. "
            "Climb in visual conditions to cross Test airport at or above 2600 "
            "before proceeding on course."
        ),
        obstacle_notes=None,
        dva=None,
    )

    procedure = parse_procedure(sections, airport="XXX")

    assert procedure.vcoa == (_vcoa(("4",), 2500), _vcoa(("22",), 2600))


def test_vcoa_section_repeating_an_inline_visual_climb_is_drawn_once():
    sections = Sections(
        amendment=None,
        takeoff_minimums=None,
        departure_procedure=(
            "Rwy 10, for climb in visual conditions, cross Test airport at or above "
            "1400 before proceeding on course."
        ),
        vcoa=(
            "Rwy 10, obtain ATC approval for VCOA when requesting IFR clearance. "
            "Climb in visual conditions to cross Test airport at or above 1400 "
            "before proceeding on course."
        ),
        obstacle_notes=None,
        dva=None,
    )

    assert parse_procedure(sections, airport="XXX").vcoa == (_vcoa(("10",), 1400),)


@pytest.mark.parametrize(
    "until",
    [
        "reaching 4000",
        "crossing ABC VOR",
        "ABC VOR",
        "12 DME",
        "established on course",
        "established south-southwest bound",
        "established south/southwest bound",
        "turn completion",
        "completion of turn",
        "completion of the turn",
    ],
)
def test_speed_restriction_until_named_shapes(until):
    text = f"Rwy 16, climb heading 154° to 2500, do not exceed 200 KIAS until {until}."

    (group,) = parse_departure_procedure(
        text, airport="X", amendment=None
    ).runway_groups

    assert group.legs == (ClimbHeading(154, to(2500), SpeedRestriction(200, until)),)


def test_speed_restriction_until_a_direction_naming_no_compass_point_is_unread():
    text = (
        "Rwy 16, climb heading 154° to 2500, do not exceed 200 KIAS until "
        "established north-south bound."
    )

    assert signature_of(text) == 'unmatched phrase "north-south bound"'


def test_rejects_any_unconsumed_word():
    text = "Rwy 10, climb on heading 110° to 2000 before turning north banana."

    with pytest.raises(ParseError) as error:
        parse_departure_procedure(text, airport="ALB", amendment=None)

    assert error.value.signature == 'unmatched phrase "banana."'
    assert error.value.position == text.index("banana")


def test_vcoa_navaid_named_without_ident_needs_the_departure_procedure():
    with pytest.raises(ParseError) as error:
        parse_vcoa(fixture_text("tph.vcoa"))

    assert error.value.signature == "navaid without ident"
    assert error.value.detail == "TONOPAH VORTAC"


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(
            "All runways, obtain ATC approval for VCOA when requesting IFR clearance. "
            "Climb in visual conditions to cross Roanoke/Blacksburg Rgnl (Woodrum "
            "Fld) at or above 3600 MSL before proceeding on course. When executing "
            "VCOA, notify ATC prior to departure.",
            id="comma",
        ),
        pytest.param(
            "All Runways: obtain ATC approval for VCOA when requesting IFR clearance. "
            "Climb in visual conditions to cross Kokhanok Airport or above 3600 before "
            "proceeding on course.",
            id="colon, crossing without at",
        ),
    ],
)
def test_parses_vcoa_for_all_runways(text):
    assert parse_vcoa(text) == (VcoaGroup((), None, 3600, (ProceedOnCourse(),)),)


@pytest.mark.parametrize(
    ("text", "runways", "feet"),
    [
        pytest.param(
            "Rwy 12, for climb in visual conditions, cross Deering airport at or "
            "above 1000 before proceeding on course.",
            ("12",),
            1000,
            id="no approval, the departure procedure's wording",
        ),
        pytest.param(
            "Rwys 15, 33, climb in visual conditions to cross Lawson AAF at or above "
            "1600 before proceeding on course.",
            ("15", "33"),
            1600,
            id="no approval",
        ),
        pytest.param(
            "Rwy 1, obtain ATC approval for VCOA when requesting IFR clearance: climb "
            "in visual conditions to cross Antelope County airport at or above 2700 "
            "before proceeding on course.",
            ("1",),
            2700,
            id="approval ending in a colon",
        ),
        pytest.param(
            "All runways, obtain ATC approval for VCOA when requesting IFR clearance, "
            "climb in visual conditions to cross Mercer County Rgnl airport at or "
            "above 2600 before proceeding on course.",
            (),
            2600,
            id="approval ending in a comma",
        ),
        pytest.param(
            "Rwy 36, obtain ATC approval for VCOA when requesting IFR clearance. Climb "
            "in visual conditions, to cross Gould Peterson Muni airport at or above "
            "1800 before proceeding on course.",
            ("36",),
            1800,
            id="comma before to cross",
        ),
        pytest.param(
            "All Rwys, obtain ATC approval for VCOA when requesting IFR clearance. For "
            "climb in visual conditions: cross Travis AFB airport at or above 2300 "
            "before proceeding on course.",
            (),
            2300,
            id="approval, then the departure procedure's wording",
        ),
        pytest.param(
            "Obtain ATC approval for VCOA when requesting IFR clearance.\nRwys 2, 14, "
            "climb in visual conditions to cross Test airport at or above 1400 before "
            "proceeding on course.",
            ("2", "14"),
            1400,
            id="approval before the runways",
        ),
        pytest.param(
            "All Sea Lanes, obtain ATC approval for VCOA when requesting IFR "
            "clearance. Climb in visual conditions to cross Moosehead Aero Marine "
            "seaplane base at or above 3800 before proceeding on course.",
            (),
            3800,
            id="every sea lane, crossing the seaplane base",
        ),
        pytest.param(
            "All Rwys, obtain ATC approval for VCOA when requesting IFR clearance. "
            "Climb in visual conditions to Test airport at or above 9200 before "
            "proceeding on course.",
            (),
            9200,
            id="no cross",
        ),
        pytest.param(
            "Cross Iliamna airport at or above 2900 MSL before proceeding on course.",
            (),
            2900,
            id="cross alone",
        ),
        pytest.param(
            "Rwys 12, 30, for climb in visual conditions 1700-2 1/2. Obtain ATC "
            "approval for VCOA when requesting IFR clearance. Climb in visual "
            "conditions to cross Vandenberg airport at or above 1900 before "
            "proceeding on course. Remain within 4 NM of Vandenberg airport during "
            "climb in visual conditions.\nNOTE: Aircrews must notify ATC prior to "
            "executing this VCOA procedure.",
            ("12", "30"),
            1900,
            id="its minimums first, advisories after",
        ),
    ],
)
def test_parses_vcoa_section_wordings(text, runways, feet):
    assert parse_vcoa(text) == (VcoaGroup(runways, None, feet, (ProceedOnCourse(),)),)


@pytest.mark.parametrize(
    "name",
    [
        "Truth or Consequences Muni airport",
        "Troy Muni at N Kenneth Campbell Fld",
        "Eagle's Nest airport",
        "Rice Lake Rgnl/Carl's Fld",
        "Harriman-and-West airport",
        "Sparta/Fort Mc Coy airport",
        "coastal Carolina Rgnl airport",
        "Palmdale Rgnl/USAF Plant 42",
    ],
)
def test_vcoa_crossing_names_the_airport_in_its_own_words(name):
    text = (
        "Rwy 1, obtain ATC approval for VCOA when requesting IFR clearance. Climb in "
        f"visual conditions to cross {name} at or above 8400 before proceeding on "
        "course."
    )

    assert parse_vcoa(text) == (VcoaGroup(("1",), None, 8400, (ProceedOnCourse(),)),)


def test_vcoa_crossing_name_does_not_join_a_fix_to_the_airport():
    text = (
        "Rwy 1, obtain ATC approval for VCOA when requesting IFR clearance. Climb in "
        "visual conditions to cross Smith Fld or JAWBN at or above 8400 before "
        "proceeding on course."
    )

    with pytest.raises(ParseError):
        parse_vcoa(text)


def test_vcoa_section_for_all_runways_may_be_written_into_the_departure_procedure():
    procedure = parse_departure_procedure(
        "Rwy 7: climb on a heading between 247° CW to 071° from DER.\n"
        "VCOA all runways: obtain ATC approval for VCOA when requesting IFR "
        "clearance. Climb in visual conditions to cross Kokhanok airport at or above "
        "2700 before proceeding on course.",
        airport="XXX",
        amendment=None,
    )

    assert [group.runways for group in procedure.runway_groups] == [("7",)]
    assert procedure.vcoa == (VcoaGroup((), None, 2700, (ProceedOnCourse(),)),)


def test_vcoa_crossing_on_a_heading_flies_it_to_the_radial():
    (vcoa,) = parse_vcoa(
        "Rwy 1, obtain ATC approval for VCOA when requesting IFR clearance. Climb in "
        "visual conditions to cross Dean Meml airport heading 353° at or above 1500 "
        "to intercept MPV VOR/DME R-088 westbound to 4700 before proceeding on "
        "course."
    )

    mpv = NavaidRef("MPV", NavaidType.VOR_DME)
    assert (vcoa.at_or_above, vcoa.bound) == (1500, None)
    assert vcoa.then == (
        HeadingAndRadial(353, mpv, 88, False, to(4700)),
        ProceedOnCourse(),
    )


VISUAL_CLIMB_TO_DSD = (
    "obtain ATC approval for VCOA when requesting IFR clearance. Climb in visual "
    "conditions to cross Madras Muni airport at or above 3600, then proceed on DSD "
    "VORTAC R-356 to DSD VORTAC"
)
DSD_HOLD_SENTENCE = (
    "Continue climb in DSD holding pattern (hold north, right turns, 168° inbound) "
    "to 9000."
)


def test_vcoa_route_continues_in_the_next_sentence():
    (group,) = parse_vcoa(f"Rwys 16, 22, {VISUAL_CLIMB_TO_DSD}. {DSD_HOLD_SENTENCE}")

    assert group.then[-1] == ClimbInHold(
        NavaidRef("DSD"), HoldSpec(Compass8.N, Turn.RIGHT, 168), to(9000)
    )


def test_vcoa_sentence_after_the_last_of_several_groups_is_not_read():
    text = (
        f"Rwy 16, {VISUAL_CLIMB_TO_DSD}.\nRwy 22, {VISUAL_CLIMB_TO_DSD}. "
        f"{DSD_HOLD_SENTENCE}"
    )

    with pytest.raises(ParseError):
        parse_vcoa(text)


def _vcoa_text(runway, feet):
    return (
        f"Rwy {runway}, obtain ATC approval for VCOA when requesting IFR clearance. "
        f"Climb in visual conditions to cross Test airport at or above {feet} "
        "before proceeding on course."
    )


VCOA_SPEED = "Do not exceed 180 KIAS until reaching 1800 MSL."


@pytest.mark.parametrize(
    ("text", "groups"),
    [
        pytest.param(
            f"{_vcoa_text(21, 1800)} {VCOA_SPEED}",
            [_vcoa(("21",), 1800)],
            id="the only one",
        ),
        pytest.param(
            f"{_vcoa_text(21, 1800)} {VCOA_SPEED}\n{_vcoa_text(3, 2400)}",
            [_vcoa(("21",), 1800), _vcoa(("3",), 2400)],
            id="before another runway",
        ),
    ],
)
def test_speed_limit_sentence_after_a_vcoa_crossing_limits_the_visual_climb(
    text, groups
):
    speed = SpeedRestriction(180, "reaching 1800 MSL")

    assert parse_vcoa(text) == (
        dataclasses.replace(groups[0], speed=speed),
        *groups[1:],
    )


def test_speed_limit_sentence_after_the_last_of_several_vcoa_crossings_is_unread():
    text = f"{_vcoa_text(3, 2400)}\n{_vcoa_text(21, 1800)} {VCOA_SPEED}"

    with pytest.raises(ParseError) as error:
        parse_vcoa(text)

    assert error.value.signature == "speed limit after several visual climbs"


def test_hold_pattern_is_not_taken_from_text_only_partly_read():
    procedure, unparsed = read_in_part(
        "Rwy 8, climb direct BKE VOR/DME, climb in BKE VOR/DME holding pattern (hold "
        "S, right turns, 338° inbound) to 9000.\nRwy 31, climb banana (hold N, left "
        "turns, 158° inbound).\nRwy 35, for climb in visual conditions, cross BKE "
        "VOR/DME at or above 6900, then climb-in-hold to 9000."
    )

    assert [runways for runways, _, _ in unparsed] == [("31",)]
    assert procedure.vcoa[0].then[0].hold is None


def _visual_climb_with_speed_until(end):
    return (
        "Rwys 7, 25, for climb in visual conditions: cross Ona Airpark at or above "
        f"2300 MSL before proceeding on course. Do not exceed 180 KIAS until {end}."
    )


def test_speed_limit_until_crossing_the_airport_limits_the_visual_climb():
    end = "crossing Ona Airpark on course"

    procedure = parse_departure_procedure(
        _visual_climb_with_speed_until(end), airport="XXX", amendment=None
    )

    assert procedure.vcoa == (
        dataclasses.replace(_vcoa(("7", "25"), 2300), speed=SpeedRestriction(180, end)),
    )


def test_speed_limit_until_crossing_somewhere_else_is_unread():
    text = _visual_climb_with_speed_until("crossing Smith Fld on course")

    assert signature_of(text) == 'unmatched phrase "do not exceed <n>"'


def test_vcoa_crossing_a_navaid_is_not_the_airport():
    text = (
        "All runways, obtain ATC approval for VCOA when requesting IFR clearance. "
        "Climb in visual conditions to cross CVO VOR/DME at or above 3500 before "
        "proceeding on course."
    )

    (group,) = parse_vcoa(text)

    assert group.cross == NavaidRef("CVO", NavaidType.VOR_DME)


@pytest.mark.parametrize(
    "path",
    GOLDEN
    or [pytest.param(None, marks=pytest.mark.skip(reason="no reviewed golden files"))],
    ids=lambda path: path.stem if path else "none",
)
def test_golden_set_parses_to_its_reviewed_ast_or_is_refused(path):
    """Each reviewed golden file parses to exactly its stored AST, or not at all.

    A golden file is ``tests/fixtures/golden/<LID>.json``: a draft written by
    ``tools/draft_golden.py`` after human review, keeping the keys ``lid``,
    ``amendment``, ``departure_procedure`` and ``vcoa`` (normalized section
    text, either may be null) and ``procedure`` (the reviewed `Procedure` in
    `procedure.to_dict` form). Refusing with `ParseError` passes, because a
    refused procedure is reported rather than drawn; a different AST fails.
    """
    golden = json.loads(path.read_text())
    sections = Sections(
        amendment=golden["amendment"],
        takeoff_minimums=None,
        departure_procedure=golden["departure_procedure"],
        vcoa=golden["vcoa"],
        obstacle_notes=None,
        dva=None,
    )
    try:
        parsed = parse_procedure(sections, airport=golden["lid"])
    except ParseError:
        return

    assert parsed == from_dict(golden["procedure"])


def sections_of(departure_procedure, vcoa=None, takeoff_minimums=None):
    return Sections(
        amendment=None,
        takeoff_minimums=takeoff_minimums,
        departure_procedure=departure_procedure,
        vcoa=vcoa,
        obstacle_notes=None,
        dva=None,
    )


def read_in_part(departure_procedure, vcoa=None, takeoff_minimums=None):
    procedure, unparsed = parse_procedure_in_part(
        sections_of(departure_procedure, vcoa, takeoff_minimums), airport="XXX"
    )
    return procedure, [(u.runways, u.error.signature, u.vcoa) for u in unparsed]


HEADING_150 = RunwayGroup(("15",), (ClimbHeading(150, to(5000)), ProceedOnCourse()))


def test_in_part_keeps_the_runways_it_reads():
    text = (
        "Rwy 6, climb banana.\nRwy 15, climb heading 150° to 5000 before proceeding "
        "on course."
    )

    procedure, unparsed = read_in_part(text)

    assert procedure.runway_groups == (HEADING_150,)
    assert unparsed == [(("6",), 'unmatched phrase "banana. rwy <n>"', False)]
    with pytest.raises(ParseError):
        parse_procedure(sections_of(text), airport="XXX")


def test_sea_lanes_and_helipads_head_routes_as_runways_do():
    text = (
        "Sea Lane 14, climb on heading 150° to 5000 before proceeding on course.\n"
        "Rwy 15, climb heading 150° to 5000 before proceeding on course. East "
        "Helipad, climb heading 150° to 5000 before proceeding on course.\nHelipad "
        "H1, from center of helipad, climb heading 150° to 5000 before proceeding on "
        "course.\nHelipad C, from center of helipad, hover at 274 MSL/30 AGL, then "
        "climb heading 150° to 5000 before proceeding on course."
    )

    procedure, unparsed = read_in_part(text)

    assert procedure.runway_groups == tuple(
        dataclasses.replace(HEADING_150, runways=(runways,))
        for runways in ("14W", "15", "EAST HELIPAD", "HELIPAD H1")
    )
    assert unparsed == [(("HELIPAD C",), 'unmatched phrase "hover at <n> msl"', False)]


@pytest.mark.parametrize(
    ("text", "dropped"),
    [
        pytest.param(
            "Rwy 1, climb direct ABC VOR, thence...\n"
            "Rwy 2, climb direct ABC VOR, thence...\n"
            "Rwy 15, climb heading 150° to 5000 before proceeding on course.\n"
            "All aircraft banana.",
            [(("1",), False), (("2",), False), (("15",), False)],
            id="thence into an all-aircraft tail",
        ),
        pytest.param(
            "Rwy 1, climb direct ABC VOR.\n"
            "Rwy 15, climb heading 150° to 5000 before proceeding on course.\n"
            "All aircraft banana.",
            [(("1",), False), (("15",), False)],
            id="every runway into an all-aircraft tail",
        ),
        pytest.param(
            "Rwys 11, 20, climbing left turn direct EED VORTAC, thence ...\n"
            "... Climb in EED holding pattern (hold NW, right turns, 139° inbound) "
            "to 5000 before proceeding on course. Or for climb in visual conditions "
            "cross Needles airport at or above 3400 before proceeding on course. "
            "VCOA not authorized at night.",
            [(("11", "20"), False), (("11", "20"), True)],
            id="the visual climb after a tail followed by an unread sentence",
        ),
    ],
)
def test_in_part_drops_the_runways_that_continue_into_an_unread_tail(text, dropped):
    procedure, unparsed = read_in_part(text)

    kept = [group.runways for group in procedure.runway_groups]
    assert (procedure.shared_tail, procedure.vcoa) == (None, ())
    assert [(runways, vcoa) for runways, _, vcoa in unparsed] == dropped
    assert not set(kept) & {runways for runways, _ in dropped}


def test_in_part_never_leaves_text_after_the_tail_unread():
    text = (
        "All aircraft, climbing right turn direct EHF VORTAC. Aircraft departing EHF "
        "R-180 CW R-350 climb on course."
    )

    procedure, unparsed = read_in_part(text)

    assert (procedure.runway_groups, procedure.shared_tail) == ((), None)
    assert [runways for runways, _, _ in unparsed] == [()]


def test_in_part_keeps_the_procedure_when_the_vcoa_section_is_unread():
    procedure, unparsed = read_in_part(
        "Rwy 15, climb heading 150° to 5000 before proceeding on course.", "Banana."
    )

    assert (procedure.runway_groups, procedure.vcoa) == ((HEADING_150,), ())
    assert [(runways, vcoa) for runways, _, vcoa in unparsed] == [((), True)]


HEADING_010 = RunwayGroup(("1",), (ClimbHeading(10, to(5000)), ProceedOnCourse()))
ROUTE_1 = "Rwy 1, climb heading 010° to 5000 before proceeding on course."
ROUTE_19 = "Rwy 19, climb heading 190° to 5000 before proceeding on course."


@pytest.mark.parametrize(
    ("text", "kept", "withheld"),
    [
        pytest.param(
            f"{ROUTE_1}\n{ROUTE_19}\nAircraft departing ABC R-160 CW R-329 climb on "
            "course.",
            (),
            [("1",), ("19",)],
            id="after the last runway, every route",
        ),
        pytest.param(
            f"{ROUTE_1}\n{ROUTE_19} Proceed direct ABC VORTAC.",
            (),
            [("1",), ("19",)],
            id="continuing after the last runway, every route",
        ),
        pytest.param(
            f"{ROUTE_1}\nRwy 19, climb heading 190° to 5000 before turning left.\n"
            "Climb heading 190° to 7000 before turning right.",
            (),
            [("1",), ("19",)],
            id="turn alternative on its own line, every route",
        ),
        pytest.param(
            f"{ROUTE_1} Maintain 5000 or as assigned.\n{ROUTE_19}",
            (RunwayGroup(("19",), (ClimbHeading(190, to(5000)), ProceedOnCourse())),),
            [("1",)],
            id="between runways, the one before",
        ),
        pytest.param(
            f"{TURN_ALTERNATIVES} Do not exceed 200 KIAS until reaching 2000.\n"
            f"{ROUTE_1}",
            (HEADING_010,),
            [("16",), ("16",)],
            id="after turn alternatives, both",
        ),
        pytest.param(
            f"Banana.\n{ROUTE_1}",
            (),
            [(), ("1",)],
            id="before any runway, every route",
        ),
        pytest.param(
            f"{ROUTE_1}\nWhen tethered balloon is flying:\n{ROUTE_19}",
            (),
            [("1",), ("19",)],
            id="a condition ending in a colon, every route",
        ),
        pytest.param(
            "Rwy 19, climbing right turn direct ABC VOR, thence...continue climb in "
            f"holding pattern (hold east, left turn, 252° inbound) to 9000.\n{ROUTE_1}",
            (HEADING_010,),
            [("19",)],
            id="after thence before another runway, the one before",
        ),
        pytest.param(
            f"{ROUTE_1}\nRwy 19, climb on heading between 150° CW to 210° from DER. "
            "Do not exceed 150 KIAS until reaching 1700 MSL.",
            (
                RunwayGroup(
                    ("19",),
                    (
                        HeadingRange(
                            (HeadingSector(150, 210, clockwise=True),),
                            speed=SpeedRestriction(150, "reaching 1700 MSL"),
                        ),
                    ),
                ),
            ),
            [("1",)],
            id="a speed limit after the last runway's heading range, every other",
        ),
        pytest.param(
            f"{ROUTE_1}\nRwy 19, climb on heading between 150° CW to 210° from DER. "
            "Do not exceed 150 KIAS until the banana.",
            (),
            [("1",), ("19",)],
            id="an unread speed limit after the last runway, every route",
        ),
        pytest.param(
            "Rwy 34, climb on heading between 070° CW to 155° from DER or climb on "
            "heading between 155° CW to 330° from DER to 3600 before proceeding on "
            f"course. Do not exceed 200 KIAS until reaching 3600 MSL.\n{ROUTE_1}",
            (HEADING_010,),
            [("34",), ("34",)],
            id="a speed limit after a runway's alternatives, that runway's",
        ),
        pytest.param(
            "Rwy 5, for climb in visual conditions: cross Test airport at or above "
            "2300 before proceeding on course. Do not exceed 180 KIAS until "
            f"established on course.\n{ROUTE_1}",
            (HEADING_010,),
            [("5",)],
            id="a speed limit after a visual climb, that runway's",
        ),
        pytest.param(
            "Rwy 4, climb direct ABC VOR or for climb in visual conditions cross Test "
            "airport at or above 2300, then climb direct ABC VOR. Continue climb in "
            "ABC VOR holding pattern (hold south, left turns, 004° inbound) to 9000."
            f"\n{ROUTE_1}",
            (HEADING_010,),
            [("4",), ("4",)],
            id="a continuation after a visual climb, that runway's",
        ),
        pytest.param(
            f"{ROUTE_1}\nRwy 19, for climb in visual conditions: cross Test airport "
            "at or above 1700 before proceeding on course. Do not exceed 180 KIAS "
            "until reaching 1700 MSL.",
            (),
            [("1",), ("19",)],
            id="a speed limit after the last runway's visual climb, every route",
        ),
        pytest.param(
            f"{ROUTE_1}\nRwy 19, climb banana. Both departures climb to 3000.",
            (),
            [("19",), ("1",)],
            id="after a runway that failed, every route",
        ),
        pytest.param(
            f"{ROUTE_1}\nRwy 19, climb banana or min. climb of 250 ft per NM.",
            (HEADING_010,),
            [("19",)],
            id="none within the failed runway's sentence",
        ),
        pytest.param(
            f"{ROUTE_1}\nRwys 20C, 20R banana heading 200° to 5000.",
            (),
            [("1",), ("20C", "20R")],
            id="an unreadable runway header, every route and its runways",
        ),
    ],
)
def test_unreadable_sentence_naming_no_runway_withholds_routes_it_may_modify(
    text, kept, withheld
):
    procedure, unparsed = read_in_part(text)

    assert procedure.runway_groups == kept
    assert [runways for runways, _, _ in unparsed] == withheld


def test_speed_limit_sentence_after_the_last_route_limits_it_and_withholds_others():
    procedure, unparsed = read_in_part(
        "Rwy 3, climb heading 034° to 1200 before proceeding on course.\n"
        "Rwy 21, climbing right turn on a heading between 270° CW to 030° from DER "
        "to 1700 before proceeding on course. Do not exceed 150 KIAS until reaching "
        "1700 MSL."
    )

    (rwy_21,) = procedure.runway_groups
    assert rwy_21.runways == ("21",)
    assert rwy_21.legs[0].then.speed == SpeedRestriction(150, "reaching 1700 MSL")
    assert unparsed == [(("3",), "speed limit that may mean other routes", False)]


ALL_RUNWAYS_VCOA = (
    "All runways, obtain ATC approval for VCOA when requesting IFR clearance. "
    "Climb in visual conditions to cross Test airport at or above 1800 before "
    "proceeding on course."
)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(
            f"{ROUTE_1}\nVCOA NA when tower closed.", id="after the last runway"
        ),
        pytest.param(
            f"{ROUTE_1} NOTE: VCOA NA when tower closed.\n{ROUTE_19}",
            id="after a runway's route",
        ),
        pytest.param(
            f"When tower closed:\n{ROUTE_1}\n{ROUTE_19}", id="a condition first"
        ),
    ],
)
def test_unread_text_that_may_restrict_a_visual_climb_withholds_the_vcoa_section(
    text,
):
    procedure, unparsed = read_in_part(text, ALL_RUNWAYS_VCOA)

    assert procedure.vcoa == ()
    assert ((), True) in [(runways, vcoa) for runways, _, vcoa in unparsed]


def test_unread_text_naming_a_runway_withholds_its_routes_and_vcoa():
    procedure, unparsed = read_in_part(
        "Rwy 31, climb heading 310° to 5000 before proceeding on course.\n"
        "Rwy 31, departure NA when R-3602B active.\n"
        "Rwy 15, climb heading 150° to 5000 before proceeding on course.",
        "Rwy 31, obtain ATC approval for VCOA when requesting IFR clearance. Climb "
        "in visual conditions to cross Test airport at or above 1800 before "
        "proceeding on course.",
    )

    assert (procedure.runway_groups, procedure.vcoa) == ((HEADING_150,), ())
    assert [(runways, vcoa) for runways, _, vcoa in unparsed] == [
        (("31",), False),
        (("31",), False),
        (("31",), True),
    ]


def test_sentence_repeated_for_each_runway_joins_the_last_one_too():
    hold = (
        "Continue climb in RSK VORTAC holding pattern (hold east, left turn, 252° "
        "inbound) to 9000 before proceeding on course."
    )
    text = f"Rwy 5, climb direct RSK VORTAC. {hold}\nRwy 7, climb direct RSK VORTAC. {hold}"

    groups = parse_departure_procedure(
        text, airport="FMN", amendment=None
    ).runway_groups

    assert [type(group.legs[-2]) for group in groups] == [ClimbInHold, ClimbInHold]


def test_sentence_repeated_up_to_thence_joins_the_last_runway_too():
    text = (
        "Rwys 11L/R, climb heading 112° to 2500,then climbing left turn heading 040° "
        "to intercept FRA VORTAC R-150 to FRA VORTAC. Cross FRA VORTAC at or above "
        "6000, thence...\n"
        "Rwys 29L/R, climb heading 292° to 2500, then climbing right turn direct FRA "
        "VORTAC. Cross FRA VORTAC at or above 6000, thence...\n"
        "...continue climb in FRA VORTAC holding pattern (hold south, left turn, 350° "
        "inbound) to cross FRA VORTAC at or above MEA/ MCA for route of flight."
    )

    groups = parse_departure_procedure(
        text, airport="FAT", amendment=None
    ).runway_groups

    assert [type(group.legs[-2]) for group in groups] == [CrossAt, CrossAt]


MFR_VISUAL_CLIMB_INTO_TAIL = (
    "Rwy 14, climbing right turn direct OED VORTAC, or for climb in visual "
    "conditions, cross Rogue Valley Intl/Medford airport at or above 4100 before "
    "proceeding direct OED VORTAC. When executing VCOA, notify ATC prior to "
    "departure. Thence...\n"
    "...all aircraft climb in OED VORTAC holding pattern (hold NW, right turns, "
    "153° inbound) to cross OED VORTAC at or above MEA or MCA for direction of "
    "flight."
)


def test_visual_climb_continues_into_the_shared_tail():
    procedure = parse_departure_procedure(
        MFR_VISUAL_CLIMB_INTO_TAIL, airport="XXX", amendment=None
    )

    (vcoa,) = procedure.vcoa
    oed = NavaidRef("OED", NavaidType.VORTAC)
    assert vcoa.then == (Direct(oed), *procedure.shared_tail)
    assert [group.runways for group in procedure.runway_groups] == [("14",)]


def test_visual_climb_into_the_shared_tail_in_its_own_words_continues_into_it():
    (vcoa,) = parse_vcoa(
        "Rwy 7, obtain ATC approval for VCOA when requesting IFR clearance. Climb in "
        "visual conditions to cross Santa Barbara Muni airport southbound at or "
        "above 2700, thence...\n...on RZS R-185 to GOLET INT. Climb in GOLET INT "
        "holding pattern (SE, right turns, 307° inbound), to cross GOLET INT at or "
        "above 9000, before proceeding on course."
    )

    assert [type(leg).__name__ for leg in vcoa.then] == [
        "Radial",
        "ClimbInHold",
        "ProceedOnCourse",
    ]


def test_visual_climb_entering_the_shared_tail_from_another_fix_is_unread():
    """The refused visual climb names runway 14, so its route is withheld too."""
    text = MFR_VISUAL_CLIMB_INTO_TAIL.replace(
        "proceeding direct OED VORTAC.", "proceeding direct ABC VORTAC."
    )

    procedure, unparsed = read_in_part(text)

    refusal = "visual climb into the shared tail from another fix"
    assert (procedure.runway_groups, procedure.vcoa) == ((), ())
    assert unparsed == [(("14",), refusal, True), (("14",), refusal, False)]
    with pytest.raises(ParseError):
        parse_procedure(sections_of(text), airport="XXX")


def test_visual_climb_into_a_tail_that_does_not_read_is_unread():
    text = MFR_VISUAL_CLIMB_INTO_TAIL.replace("hold NW", "hold banana")

    procedure, unparsed = read_in_part(text)

    assert (procedure.runway_groups, procedure.vcoa) == ((), ())
    assert {(runways, vcoa) for runways, _, vcoa in unparsed} == {
        (("14",), True),
        (("14",), False),
    }


def test_notify_atc_sentence_reads_without_its_comma():
    text = (
        "Rwy 36, for climb in visual conditions: cross Test airport at or above 1700 "
        "before proceeding on course. When executing the VCOA notify ATC prior to "
        "departure."
    )

    assert parse_departure_procedure(text, airport="X", amendment=None).vcoa


def test_unreadable_trailing_sentence_withholds_heading_ranges_too():
    text = "Rwy 2, climb on heading between 040° CW to 200° from DER. Banana."

    procedure, unparsed = read_in_part(text)

    assert (procedure.runway_groups, [r for r, _, _ in unparsed]) == ((), [("2",)])


TAIL_TO_ABC = (
    "Rwy 1, climb direct ABC VORTAC, thence...\n...continue climb in ABC VORTAC "
    "holding pattern (hold N, right turns, 180° inbound) to cross ABC VORTAC at or "
    "above 5000 before proceeding on course."
)


@pytest.mark.parametrize(
    ("departure_procedure", "vcoa", "advisory"),
    [
        pytest.param(
            "CAUTION: Uncontrolled airspace below 700 AGL within 4 NM of Test "
            f"airport.\n{ROUTE_1}",
            None,
            Advisory(
                AdvisoryKind.UNCONTROLLED_AIRSPACE,
                (),
                "CAUTION: Uncontrolled airspace below 700 AGL within 4 NM of Test "
                "airport.",
            ),
            id="before the first runway, for every departure",
        ),
        pytest.param(
            "Rwy 1, NA when R-3602B active. Climb heading 010° to 5000 before "
            "proceeding on course.",
            None,
            Advisory(
                AdvisoryKind.NA_WHEN_RESTRICTED_AREA_ACTIVE,
                ("1",),
                "NA when R-3602B active.",
            ),
            id="under a runway header, for its runways",
        ),
        pytest.param(
            "Rwys 7, 25, departure NA at night. For climb in visual conditions: "
            "cross Test airport at or above 2300 MSL before proceeding on course.",
            None,
            Advisory(AdvisoryKind.NA_AT_NIGHT, ("7", "25"), "departure NA at night."),
            id="not available at night, never a runway given no route",
        ),
        pytest.param(
            "Rwy 1, climb heading 010° to 5000 before proceeding westbound (RADAR "
            "required).",
            None,
            Advisory(AdvisoryKind.RADAR_REQUIRED, ("1",), "(RADAR required)."),
            id="closing a route's sentence",
        ),
        pytest.param(
            f"{TAIL_TO_ABC} Pilots shall notify ABC Tower or Test Center prior to "
            "flying this departure procedure.",
            None,
            Advisory(
                AdvisoryKind.NOTIFY_ATC,
                (),
                "Pilots shall notify ABC Tower or Test Center prior to flying this "
                "departure procedure.",
            ),
            id="after the shared tail",
        ),
        pytest.param(
            ROUTE_1,
            f"{ALL_RUNWAYS_VCOA}\nNOTE: VCOA NA at night.",
            Advisory(AdvisoryKind.VCOA_NA_AT_NIGHT, (), "NOTE: VCOA NA at night."),
            id="in the VCOA section",
        ),
        pytest.param(
            "Rwy 7, for climb in visual conditions: cross Test airport at or above "
            "2300 before proceeding on course. Remain within 3 NM of Test airport "
            "during climb in visual conditions.",
            None,
            Advisory(
                AdvisoryKind.VCOA_REMAIN_WITHIN,
                ("7",),
                "Remain within 3 NM of Test airport during climb in visual conditions.",
            ),
            id="after a visual climb, for its runways",
        ),
    ],
)
def test_advisory_sentence_changes_no_route(departure_procedure, vcoa, advisory):
    procedure = parse_procedure(sections_of(departure_procedure, vcoa), airport="XXX")
    unadvised = parse_procedure(
        sections_of(
            *(
                text and text.replace(advisory.text, "")
                for text in (departure_procedure, vcoa)
            )
        ),
        airport="XXX",
    )

    assert procedure == dataclasses.replace(unadvised, advisories=(advisory,))
