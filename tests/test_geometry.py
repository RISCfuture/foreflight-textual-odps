"""Tests for odp_kml.geometry: resolved legs become planview shapes."""

import itertools
import math

import pytest

from odp_kml.geo import LatLon, LocalPlane
from odp_kml.geometry import (
    ARROW_SETBACK_NM,
    Degenerate,
    draw,
    format_altitude,
    lay_out_note,
    lay_out_wedges,
    turn_radius_nm,
)
from odp_kml.minimums import ClimbGradient
from odp_kml.procedure import (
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
    Direct,
    Dme,
    FixRef,
    HeadingAndRadial,
    HeadingRange,
    HeadingSector,
    HoldSpec,
    MinimumClimb,
    NavaidRef,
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
)
from odp_kml.resolved import (
    AirwayFix,
    ResolvedAirway,
    ResolvedPoint,
    ResolvedProcedure,
    RunwayStart,
)
from odp_kml.shapes import AirportDrawing, Label, Polyline, Style, Wedge

AIRPORT = LatLon(38.5, -117.5)
PLANE = LocalPlane(AIRPORT)
VARIATION = 13.0
R = turn_radius_nm(150.0, 25.0)


def magnetic(true_heading: int) -> int:
    """The magnetic heading printed for a true heading at the test airport."""
    return (true_heading - int(VARIATION)) % 360


def at(x: float, y: float) -> LatLon:
    """A lat/lon at plane coordinates (NM east, NM north) of the airport."""
    return PLANE.to_latlon(x, y)


def xy(p: LatLon) -> tuple[float, float]:
    return PLANE.to_xy(p)


def point(ident: str, x: float, y: float, declination: float = 0.0):
    return ResolvedPoint(ident, at(x, y), declination)


def runway(name="36", course=0.0, gradient=None, der=(0.0, 0.0)) -> RunwayStart:
    return RunwayStart(name, at(*der), 5000.0, course, gradient)


def resolved(
    *groups: RunwayGroup,
    runways=(),
    points=(),
    shared_tail=None,
    vcoa=(),
    holds=None,
    airways=(),
) -> ResolvedProcedure:
    """A hand-built procedure at a flat test airport; defaults to RWY 36 at the field."""
    procedure = Procedure("TST", None, groups, shared_tail, vcoa)
    return ResolvedProcedure(
        procedure=procedure,
        airport_lid="TST",
        airport_name="TEST FIELD",
        airport_position=AIRPORT,
        airport_elevation_ft=5000.0,
        airport_variation_east=VARIATION,
        runways={r.runway: r for r in runways or (runway(),)},
        points={p.ident: p for p in points},
        published_holds=holds or {},
        airways={a.ident: a for a in airways},
    )


def airway(ident: str, *fixes: tuple[str, float, float], mea_ft=None):
    """An unbroken airway through `fixes` (ident, x, y), at `mea_ft` both ways."""
    run = tuple(AirwayFix(name, at(x, y), mea_ft, mea_ft) for name, x, y in fixes)
    return ResolvedAirway(ident, (run,))


def group(*legs, runways=("36",)) -> RunwayGroup:
    return RunwayGroup(runways, legs)


def polylines(drawing, style=Style.ROUTE) -> list[Polyline]:
    return [s for s in drawing.shapes if isinstance(s, Polyline) and s.style == style]


def labels(drawing) -> list[Label]:
    return [s for s in drawing.shapes if isinstance(s, Label)]


def route_vertices(drawing) -> list[tuple[float, float]]:
    """Every route vertex in drawing order, excluding arrowhead arms."""
    return [
        xy(p)
        for line in polylines(drawing)
        if not line.name.endswith("arrow")
        for p in line.points
    ]


def distance(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def feet(n: int, kind=AltitudeKind.TO) -> Altitude:
    return Altitude(n, kind, f"to {n}")


def test_turn_radius_uses_standard_rate_at_150_kt():
    assert turn_radius_nm(150, 25) == pytest.approx(0.80, abs=0.02)
    assert turn_radius_nm(150, 25) == pytest.approx(150 / 188.5)


@pytest.mark.parametrize(
    ("gradient", "stub_nm"), [(None, 2.0), (ClimbGradient(320.0), 1.25)]
)
def test_initial_stub_reaches_400_ft_above_der(gradient, stub_nm):
    runway_heading = ClimbHeading(magnetic(0))

    drawing = draw(
        resolved(group(runway_heading), runways=(runway(gradient=gradient),))
    )

    assert route_vertices(drawing)[-1] == pytest.approx((0.0, stub_nm), abs=1e-6)


def test_runway_whose_departure_is_na_is_not_drawn():
    assert draw(resolved(group())).shapes == ()


@pytest.mark.parametrize(
    ("gradient", "end_nm"), [(None, 9.83), (ClimbGradient(400.0, 6000), 7.41)]
)
def test_climb_heading_ends_where_gradient_reaches_altitude(gradient, end_nm):
    leg = ClimbHeading(magnetic(0), feet(7000))

    drawing = draw(resolved(group(leg), runways=(runway(gradient=gradient),)))

    end = route_vertices(drawing)[-1]
    assert distance(end, (0.0, 0.0)) == pytest.approx(end_nm, abs=0.1)
    altitude_label = next(
        lbl for lbl in labels(drawing) if distance(xy(lbl.at), end) < 1e-6
    )
    assert altitude_label.text == "7000'"
    assert any(lbl.text == f"hdg {magnetic(0):03d}°" for lbl in labels(drawing))


@pytest.mark.parametrize(
    ("leg", "end"),
    [
        (ClimbHeading(magnetic(90), feet(7000)), (12.0, 3.0)),
        (Direct(NavaidRef("VOR")), (2.0, 9.0)),
        (ClimbingTurn(Turn.RIGHT, ClimbHeading(magnetic(90))), None),
    ],
)
def test_helipad_departs_from_its_center_on_the_first_legs_course(leg, end):
    pad = RunwayStart("HELIPAD H1", at(2.0, 3.0), 5000.0, None, None)
    procedure = resolved(
        group(leg, runways=("HELIPAD H1",)),
        runways=(pad,),
        points=(point("VOR", 2.0, 9.0),),
    )

    if end is None:
        with pytest.raises(Degenerate, match="helipad departure on no certain"):
            draw(procedure)
        return
    vertices = route_vertices(draw(procedure))
    assert vertices[0] == pytest.approx((2.0, 3.0), abs=1e-6)
    assert all(
        x == pytest.approx(2.0, abs=1e-6) or y == pytest.approx(3.0, abs=1e-6)
        for x, y in vertices
    )
    assert vertices[-1] == pytest.approx(end, abs=1e-6)


def test_open_heading_and_speed_limit_are_labelled_beside_the_turn():
    speed = SpeedRestriction(200, "reaching 9000")
    leg = ClimbingTurn(Turn.RIGHT, ClimbHeading(magnetic(90), speed=speed))

    drawing = draw(resolved(group(leg)))

    placed = {lbl.text: xy(lbl.at) for lbl in labels(drawing)}
    heading, speed_limit = placed.values()
    assert list(placed) == [
        f"hdg {magnetic(90):03d}°",
        "≤200 KIAS until 9000'",
    ]
    assert heading == pytest.approx((R, 2.0 + R + 0.35), abs=1e-6)
    assert speed_limit == pytest.approx((-0.35, 2.0), abs=1e-6)


def test_climbing_right_turn_direct_arcs_tangentially_onto_the_fix():
    leg = ClimbingTurn(Turn.RIGHT, Direct(NavaidRef("TPH")))

    drawing = draw(resolved(group(leg), points=(point("TPH", 8.0, 0.0),)))

    vertices = route_vertices(drawing)
    assert min(x for x, _ in vertices) >= -1e-9
    arc = vertices[2:-1]
    centre = (R, 2.0)
    assert all(distance(v, centre) == pytest.approx(R, abs=0.05) for v in arc)
    assert vertices[-1] == pytest.approx((8.0, 0.0), abs=1e-6)


@pytest.mark.parametrize(("fix", "draws"), [((0.005, 2.3), True), ((0.2, 2.3), False)])
def test_direct_to_a_fix_on_the_runway_course_flies_straight_on_to_it(fix, draws):
    """The fix lies 0.3 NM past the turn start: where the runway's course
    already runs straight from the DER to it, it needs no turn; 5° off that
    course, the turn onto it cannot reach it."""
    procedure = resolved(group(Direct(FixRef("FIX"))), points=(point("FIX", *fix),))

    if draws:
        vertices = route_vertices(draw(procedure))
        assert len(vertices) == 4
        assert vertices[-1] == pytest.approx(fix, abs=1e-6)
    else:
        with pytest.raises(Degenerate) as raised:
            draw(procedure)
        assert raised.value.signature == "fix inside turn circle"


def test_direct_to_fix_inside_turn_circle_is_degenerate():
    leg = ClimbingTurn(Turn.RIGHT, Direct(FixRef("ABEAM")))

    with pytest.raises(Degenerate) as raised:
        draw(resolved(group(leg), points=(point("ABEAM", 0.5, 2.0),)))

    assert raised.value.signature == "fix inside turn circle"


def test_altitude_climbed_direct_to_a_fix_is_labelled_beside_it():
    leg = ClimbingTurn(Turn.RIGHT, Direct(NavaidRef("TPH"), altitude=feet(7000)))

    drawing = draw(resolved(group(leg), points=(point("TPH", 8.0, 0.0),)))

    placed = {lbl.text: xy(lbl.at) for lbl in labels(drawing)}
    assert distance(placed["7000'"], (8.0, 0.0)) == pytest.approx(0.35)


def test_altitude_climbed_direct_to_a_fix_not_above_the_climb_start_is_degenerate():
    leg = ClimbingTurn(Turn.RIGHT, Direct(NavaidRef("TPH"), altitude=feet(4000)))

    with pytest.raises(Degenerate) as raised:
        draw(resolved(group(leg), points=(point("TPH", 8.0, 0.0),)))

    assert raised.value.signature == "altitude not above current"


def test_heading_intercepts_radial_inbound_and_tracks_to_the_vor():
    leg = HeadingAndRadial(magnetic(90), NavaidRef("VOR"), 180, outbound=False)
    east = runway("09", course=90.0)

    drawing = draw(
        resolved(
            group(leg, runways=("09",)),
            runways=(east,),
            points=(point("VOR", 10.0, 10.0),),
        )
    )

    vertices = route_vertices(drawing)
    corner = [v for v in vertices if 10.0 - R - 1e-6 < v[0] < 10.0 + 1e-6]
    assert corner[0] == pytest.approx((10.0 - R, 0.0), abs=1e-6)
    assert all(distance(v, (10.0 - R, R)) == pytest.approx(R) for v in corner[:-1])
    assert vertices[-1] == pytest.approx((10.0, 10.0), abs=1e-6)
    radial = polylines(drawing, Style.RADIAL)[0]
    assert radial.name == "VOR R-180"
    ends = [coordinate for p in radial.points for coordinate in xy(p)]
    assert ends == pytest.approx([10.0, 10.0, 10.0, R])
    texts = {lbl.text for lbl in labels(drawing)}
    assert texts == {f"hdg {magnetic(90):03d}°", "VOR R-180"}


@pytest.mark.parametrize(
    ("heading", "radial", "vor", "refusal"),
    [
        (0, 0, (0.0, 0.0), None),
        (30, 0, (0.0, 0.0), None),
        (0, 0, (2.0, 0.0), "radial colinear"),
        (30, 0, (-2.0, 0.0), "radial intercept behind"),
        (0, 350, (0.0, 0.0), "radial colinear"),
        (0, 0, (1.5, -20.0), None),
        (0, 0, (2.5, -40.0), "radial colinear"),
        (30, 0, (-1.0, -20.0), "radial intercept behind"),
    ],
)
def test_heading_that_cannot_intercept_ahead_joins_the_radial_it_is_on(
    heading, radial, vor, refusal
):
    """RWY 36 climbs to its turn start on R-360 (true) of a VOR at the field,
    or beside it, then flies a heading along or away from the radial. A
    heading within 0.5 NM of R-350 but 10° off it has not joined it; nor has
    one 2 NM beside a VOR at the field, or 2.5 NM beside one 40 NM back,
    though inside 5° of it. One 1.5 NM beside a VOR 20 NM back is inside
    half-scale and converges onto the radial; a heading turning 30° away
    from it there has not joined it."""
    leg = HeadingAndRadial(
        magnetic(heading), NavaidRef("VOR"), magnetic(radial), True, feet(7000)
    )
    procedure = resolved(group(leg), points=(point("VOR", *vor, VARIATION),))

    if refusal:
        with pytest.raises(Degenerate) as raised:
            draw(procedure)
        assert raised.value.signature == refusal
    else:
        end = route_vertices(draw(procedure))[-1]
        assert abs(end[0] - vor[0]) < 0.5
        assert end[1] > 9.0


def straight_courses(drawing) -> set[int]:
    """True courses, to the degree, of the route's straight runs over 0.5 NM."""
    vertices = route_vertices(drawing)
    return {
        round(math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360)
        for a, b in itertools.pairwise(vertices)
        if distance(a, b) > 0.5
    }


@pytest.mark.parametrize(
    ("vor_y", "courses"),
    [(0.6, {225, 270}), (2 * R - 0.3, {250, 270})],
    ids=["45 degrees back to the radial", "converging from beside it"],
)
def test_turn_to_intercept_joins_the_radial_from_where_it_turns_to(vor_y, courses):
    """RWY 09 turns left onto R-090 (true) inbound: from well beside the
    radial it heads 45° back to it; rolling out just beside it, it converges
    at 20°. Either way the radial is drawn on its own course."""
    vor = NavaidRef("VOR")
    leg = ClimbingTurn(Turn.LEFT, Radial(vor, 90, False, AtFix(vor), intercept=True))
    east = runway("09", course=90.0)

    drawing = draw(
        resolved(
            group(leg, runways=("09",)),
            runways=(east,),
            points=(point("VOR", -10.0, vor_y),),
        )
    )

    assert straight_courses(drawing) >= courses
    assert route_vertices(drawing)[-1] == pytest.approx((-10.0, vor_y), abs=1e-6)
    [radial] = polylines(drawing, Style.RADIAL)
    assert all(xy(p)[1] == pytest.approx(vor_y, abs=1e-6) for p in radial.points)
    assert [lbl.text for lbl in labels(drawing)] == ["VOR R-090"]


@pytest.mark.parametrize(("vor_x", "refusal"), [(1.5, None), (2.5, "off radial")])
def test_route_beside_the_radial_it_turns_onto_converges_from_within_half_scale(
    vor_x, refusal
):
    """RWY 36 flies R-180 (true) inbound to a VOR about 18 NM ahead, where
    half-scale is 1.6 NM: from 1.5 NM beside it the route converges on it
    at 20°; from 2.5 NM it has not joined it."""
    leg = Radial(NavaidRef("VOR"), magnetic(180), False, AtFix(NavaidRef("VOR")))
    procedure = resolved(group(leg), points=(point("VOR", vor_x, 20.0, VARIATION),))

    if refusal:
        with pytest.raises(Degenerate) as raised:
            draw(procedure)
        assert raised.value.signature == refusal
        return
    drawing = draw(procedure)
    assert straight_courses(drawing) == {0, 20}
    assert route_vertices(drawing)[-1] == pytest.approx((vor_x, 20.0), abs=1e-6)
    [radial] = polylines(drawing, Style.RADIAL)
    assert all(xy(p)[0] == pytest.approx(vor_x, abs=1e-6) for p in radial.points)


@pytest.mark.parametrize(
    ("first", "leg", "vor", "signature"),
    [
        (
            ClimbHeading(magnetic(0), feet(7000)),
            Radial(
                NavaidRef("VOR"), 90, False, AtFix(NavaidRef("VOR")), intercept=True
            ),
            (-10.0, 12.0),
            "intercept without a turn",
        ),
        (
            None,
            ClimbingTurn(
                Turn.LEFT, Radial(NavaidRef("VOR"), 0, True, feet(7000), intercept=True)
            ),
            (3.0, -10.0),
            "intercept heading behind the turn",
        ),
        (
            None,
            ClimbingTurn(
                Turn.LEFT,
                Radial(NavaidRef("VOR"), 10, True, feet(8000), intercept=True),
            ),
            (-2.26, -10.0),
            "intercept heading behind the turn",
        ),
        (
            None,
            ClimbingTurn(
                Turn.LEFT,
                Radial(NavaidRef("VOR"), 10, True, feet(8000), intercept=True),
            ),
            (-0.75, -10.0),
            "intercept heading behind the turn",
        ),
    ],
    ids=[
        "no turn direction",
        "heading only an orbit reaches",
        "converging only after an orbit",
        "heading the other way round",
    ],
)
def test_turn_to_intercept_is_degenerate(first, leg, vor, signature):
    legs = (leg,) if first is None else (first, leg)

    with pytest.raises(Degenerate) as raised:
        draw(resolved(group(*legs), points=(point("VOR", *vor),)))

    assert raised.value.signature == signature


CLIMB_NORTH = ClimbHeading(magnetic(0), feet(7000))


def joining_without_a_turn(radial: int, x: float, y: float) -> ResolvedProcedure:
    """RWY 36 climbs north to 7000, 9.825 NM out, onto R-`radial` (true)
    outbound, 10 NM from a VOR at (`x`, `y`), then intercepts it with no
    turn printed."""
    vor = NavaidRef("VOR")
    leg = Radial(vor, magnetic(radial), True, Dme(vor, 15.0), intercept=True)
    return resolved(group(CLIMB_NORTH, leg), points=(point("VOR", x, y, VARIATION),))


@pytest.mark.parametrize(
    ("procedure", "end"),
    [
        (joining_without_a_turn(30, -5.0, 9.825 - 5 * math.sqrt(3)), (2.5, 14.16)),
        (joining_without_a_turn(90, -10.0, 9.825), None),
        (
            resolved(
                vcoa=(
                    VcoaGroup(
                        (),
                        None,
                        7000,
                        (
                            Radial(
                                NavaidRef("VOR"),
                                magnetic(180),
                                False,
                                AtFix(NavaidRef("VOR")),
                                intercept=True,
                            ),
                        ),
                    ),
                ),
                points=(point("VOR", 0.0, 15.0, VARIATION),),
            ),
            (0.0, 15.0),
        ),
    ],
    ids=["30 degree turn", "90 degree turn", "visual climb crossing the radial"],
)
def test_intercept_with_no_turn_joins_the_radial_it_is_on(procedure, end):
    """With no turn printed, a route on the radial turns the shorter way onto
    its course, up to 60°; a visual climb crossing the airport on R-180 of
    the VOR flies it inbound."""
    if end:
        assert route_vertices(draw(procedure))[-1] == pytest.approx(end, abs=0.01)
    else:
        with pytest.raises(Degenerate) as raised:
            draw(procedure)
        assert raised.value.signature == "intercept without a turn"


def test_heading_with_no_terminator_is_held_until_the_tail_radial():
    """Both runways hold their headings until R-270 (true), 5 NM north."""
    vor = NavaidRef("VOR")
    procedure = resolved(
        group(ClimbingTurn(Turn.RIGHT, ClimbHeading(magnetic(45))), Thence()),
        group(
            ClimbingTurn(Turn.LEFT, ClimbHeading(magnetic(60))),
            Thence(),
            runways=("18",),
        ),
        runways=(runway(), runway("18", course=180.0, der=(0.0, 3.0))),
        points=(point("VOR", 20.0, 5.0),),
        shared_tail=(Radial(vor, 270, False, AtFix(vor)),),
    )

    drawing = draw(procedure)

    intercepts = [
        line
        for line in polylines(drawing)
        if line.name.endswith("to intercept VOR R-270 inbound")
    ]
    assert [line.name.split(":")[0] for line in intercepts] == ["RWY 36", "RWY 18"]
    assert all(
        xy(line.points[-1]) == pytest.approx((20.0, 5.0), abs=1e-6)
        for line in intercepts
    )


@pytest.mark.parametrize(
    ("until", "end_nm", "terminator"),
    [
        (feet(7000), 9.825, "7000'"),
        (Dme(NavaidRef("VOR"), 12.0), 12.0, "VOR 12 DME"),
        (AirwayMea(), 9.825, "MEA"),
    ],
)
def test_radial_outbound_tracks_the_radial_to_its_terminator(until, end_nm, terminator):
    leg = Radial(NavaidRef("VOR"), 360 - int(VARIATION), outbound=True, until=until)
    north = airway("V1", ("VOR", 0.0, 0.0), ("NORTH", 0.0, 40.0), mea_ft=7000)

    drawing = draw(
        resolved(
            group(leg), points=(point("VOR", 0.0, 0.0, VARIATION),), airways=(north,)
        )
    )

    end = (0.0, end_nm)
    assert route_vertices(drawing)[-1] == pytest.approx(end, abs=1e-6)
    placed = {lbl.text: xy(lbl.at) for lbl in labels(drawing)}
    assert placed[terminator] == pytest.approx(end, abs=1e-6)
    assert f"VOR R-{360 - int(VARIATION):03d}" in placed


NORTH_AT_5 = airway("V1", ("S", 5.0, -20.0), ("N", 5.0, 30.0))


@pytest.mark.parametrize(
    ("airways", "signature"),
    [
        ((NORTH_AT_5,), None),
        ((NORTH_AT_5, airway("T1", ("S", 5.2, -20.0), ("N", 5.2, 30.0))), None),
        (
            (NORTH_AT_5, airway("T1", ("S", 6.0, -20.0), ("N", 6.0, 30.0))),
            "joint airways apart",
        ),
        (
            (airway("V1", ("S", -5.0, -20.0), ("N", -5.0, 30.0)),),
            "airway not intercepted",
        ),
    ],
    ids=["one", "joint", "joint apart", "behind"],
)
def test_heading_to_intercept_an_airway_ends_where_it_crosses(airways, signature):
    idents = tuple(a.ident for a in airways)
    leg = ClimbHeading(magnetic(45), AirwayIntercept(idents))
    procedure = resolved(group(leg), airways=airways)

    if signature is not None:
        with pytest.raises(Degenerate) as raised:
            draw(procedure)
        assert raised.value.signature == signature
        return
    drawing = draw(procedure)
    end = route_vertices(drawing)[-1]
    assert end[0] == pytest.approx(5.0, abs=1e-6)
    assert "/".join(idents) in {lbl.text for lbl in labels(drawing)}


@pytest.mark.parametrize(
    ("bound", "signature"),
    [
        (Compass8.E, None),
        (Compass8.W, "fix not on the airway"),
        (Compass8.N, "airway direction of flight"),
    ],
)
def test_airway_leg_follows_its_points_the_way_it_is_bound(bound, signature):
    v1 = airway(
        "V1",
        ("WEST", -10.0, 10.0),
        ("VOR", 0.0, 10.0),
        ("MID", 10.0, 11.0),
        ("END", 20.0, 10.0),
    )
    legs = (Direct(NavaidRef("VOR")), AirwayLeg(("V1",), bound, AtFix(FixRef("END"))))
    places = (point("VOR", 0.0, 10.0), point("END", 20.0, 10.0))
    procedure = resolved(group(*legs), points=places, airways=(v1,))

    if signature is not None:
        with pytest.raises(Degenerate) as raised:
            draw(procedure)
        assert raised.value.signature == signature
        return
    *_, mid, end = route_vertices(draw(procedure))
    assert mid == pytest.approx((10.0, 11.0), abs=1e-6)
    assert end == pytest.approx((20.0, 10.0), abs=1e-6)


@pytest.mark.parametrize(("turns", "side"), [(Turn.RIGHT, 1), (Turn.LEFT, -1)])
def test_hold_racetrack_extends_two_radii_to_the_turning_side(turns, side):
    hold = HoldSpec(None, turns, 360 - int(VARIATION))
    leg = ClimbInHold(NavaidRef("TPH"), hold, feet(9000))

    drawing = draw(resolved(group(leg), points=(point("TPH", 0.0, 6.0, VARIATION),)))

    racetrack = [xy(p) for p in polylines(drawing, Style.HOLD)[0].points]
    leg_nm = 150.0 / 60
    assert racetrack[0] == pytest.approx((0.0, 6.0), abs=1e-6)
    assert racetrack[-1] == pytest.approx(racetrack[0], abs=1e-6)
    xs = [x * side for x, _ in racetrack]
    assert min(xs) == pytest.approx(0.0, abs=1e-6)
    assert max(xs) == pytest.approx(2 * R, abs=1e-3)
    assert min(y for _, y in racetrack) == pytest.approx(6.0 - leg_nm - R, abs=1e-3)
    assert route_vertices(drawing)[-1] == pytest.approx((0.0, 6.0), abs=1e-6)
    assert any(lbl.text.startswith("Hold ") for lbl in labels(drawing))


def test_speed_limit_on_a_hold_is_labelled_once_beside_it():
    hold = HoldSpec(None, Turn.RIGHT, 360 - int(VARIATION))
    speed = SpeedRestriction(175, "when climb-in-hold")
    leg = ClimbInHold(NavaidRef("TPH"), hold, feet(9000), speed)

    drawing = draw(resolved(group(leg), points=(point("TPH", 0.0, 6.0, VARIATION),)))

    (limit,) = [label for label in labels(drawing) if "KIAS" in label.text]
    assert limit.text == "≤175 KIAS"
    assert xy(limit.at)[0] > 2 * R


def test_hold_falls_back_to_the_published_hold_else_is_degenerate():
    leg = ClimbInHold(FixRef("TPH"), None)
    tph = point("TPH", 0.0, 6.0)
    published = {"TPH": HoldSpec(None, Turn.RIGHT, 0)}

    drawing = draw(resolved(group(leg), points=(tph,), holds=published))

    assert polylines(drawing, Style.HOLD)[0].name == "HOLD TPH"
    with pytest.raises(Degenerate) as raised:
        draw(resolved(group(leg), points=(tph,)))
    assert raised.value.signature == "hold unspecified"


def test_proceed_on_course_is_a_dashed_stub_bent_toward_the_restriction():
    drawing = draw(resolved(group(ProceedOnCourse(Turn.RIGHT))))

    dashes = [line for line in polylines(drawing) if "on course" in line.name]
    dashes = [line for line in dashes if not line.name.endswith("arrow")]
    assert len(dashes) == 4
    bent_end = (math.sqrt(0.5), 2.0 + math.sqrt(0.5))
    assert xy(dashes[-1].points[-1]) == pytest.approx(bent_end, abs=1e-6)
    either_way = draw(
        resolved(group(ProceedOnCourse(toward=(Compass8.E, Compass8.SE))))
    )
    assert [line.name for line in polylines(either_way)] == ["RWY 36: initial climb"]


@pytest.mark.parametrize(
    ("turn", "stub_end"),
    [(None, (R + 1.0, 2.0 + R)), (Turn.LEFT, (1.0 - R, 2.0 - R))],
    ids=["shorter way", "published side"],
)
def test_proceed_on_course_turns_onto_a_compass_direction(turn, stub_end):
    drawing = draw(resolved(group(ProceedOnCourse(turn, (Compass8.E,)))))

    assert route_vertices(drawing)[-1] == pytest.approx(stub_end, abs=1e-6)


def test_vcoa_then_a_compass_direction_leaves_the_circle_that_way():
    vcoa = VcoaGroup((), None, 7000, (ProceedOnCourse(toward=(Compass8.S,)),))

    vertices = route_vertices(draw(resolved(vcoa=(vcoa,))))

    assert vertices[0] == pytest.approx((0.0, -2.0), abs=1e-6)
    assert vertices[-1] == pytest.approx((0.0, -3.0), abs=1e-6)


def vcoa_joining_a_radial(abeam_nm=0.4, heading=5, outbound=False, turn=None):
    """A visual climb over the airport going on along the R-180 of a VOR 30 NM
    north, which passes `abeam_nm` east of the airport."""
    vor = NavaidRef("VOR")
    until = feet(9000) if outbound else AtFix(vor)
    leg = HeadingAndRadial(magnetic(heading), vor, 180, outbound, until)
    then = leg if turn is None else ClimbingTurn(turn, leg)
    return resolved(
        vcoa=(VcoaGroup((), None, 7000, (then,)),),
        points=(point("VOR", abeam_nm, 30.0),),
    )


def test_vcoa_heading_nearly_along_a_radial_joins_it():
    vertices = route_vertices(draw(vcoa_joining_a_radial()))

    assert vertices[-1] == pytest.approx((0.4, 30.0), abs=1e-6)


@pytest.mark.parametrize(
    "unclear",
    [
        {"abeam_nm": 0.6},
        {"heading": 180, "outbound": True},
        {"turn": Turn.RIGHT},
    ],
    ids=["off the radial", "away from the navaid", "printed turn"],
)
def test_vcoa_heading_nearly_along_a_radial_is_otherwise_refused(unclear):
    with pytest.raises(Degenerate) as raised:
        draw(vcoa_joining_a_radial(**unclear))

    assert raised.value.signature == "radial colinear"


def test_vcoa_holding_at_the_fix_it_crosses_flies_nowhere_first():
    vor = NavaidRef("VOR")
    hold = ClimbInHold(vor, HoldSpec(None, Turn.RIGHT, 360), feet(9000))
    vcoa = VcoaGroup((), vor, 7000, (hold,))

    drawing = draw(resolved(vcoa=(vcoa,), points=(point("VOR", 3.0, 4.0),)))

    assert route_vertices(drawing) == []
    (racetrack, *_) = polylines(drawing, Style.HOLD)
    assert xy(racetrack.points[0]) == pytest.approx((3.0, 4.0), abs=1e-6)


def test_vcoa_circle_surrounds_the_airport():
    vcoa = VcoaGroup(("36",), None, 7000, (Direct(NavaidRef("VOR")),))

    drawing = draw(resolved(vcoa=(vcoa,), points=(point("VOR", 0.0, 15.0),)))

    circle = [xy(p) for line in polylines(drawing, Style.VCOA) for p in line.points]
    assert len(polylines(drawing, Style.VCOA)) == 36
    assert all(distance(v, (0.0, 0.0)) == pytest.approx(2.0, abs=0.01) for v in circle)
    assert any(
        lbl.text
        == "VCOA ("
        + format_altitude(feet(7000, AltitudeKind.AT_OR_ABOVE), "plain")
        + ")"
        for lbl in labels(drawing)
    )
    assert route_vertices(drawing)[0] == pytest.approx((0.0, 2.0), abs=1e-6)


def converging(second_leg) -> ResolvedProcedure:
    """RWY 36 direct VOR and RWY 27 flying `second_leg`, sharing one tail."""
    tail = (Radial(NavaidRef("VOR"), 360, outbound=True, until=feet(9000)),)
    return resolved(
        group(Direct(NavaidRef("VOR")), Thence()),
        group(second_leg, Thence(), runways=("27",)),
        runways=(runway(), runway("27", course=270.0, der=(1.0, 0.0))),
        points=(point("VOR", 0.0, 15.0),),
        shared_tail=tail,
    )


def test_shared_tail_is_drawn_once_from_where_the_groups_converge():
    drawing = draw(converging(ClimbingTurn(Turn.RIGHT, Direct(NavaidRef("VOR")))))

    tails = [
        line for line in polylines(drawing) if line.name.endswith("R-360 outbound")
    ]
    assert len(tails) == 1
    assert xy(tails[0].points[0]) == pytest.approx((0.0, 15.0), abs=1e-6)
    with pytest.raises(Degenerate) as raised:
        draw(converging(ClimbHeading(magnetic(270), feet(7000))))
    assert raised.value.signature == "shared tail start mismatch"


VCOA_LABEL = (
    "VCOA (" + format_altitude(feet(7000, AltitudeKind.AT_OR_ABOVE), "plain") + ")",
    (0.0, 2.0),
)


@pytest.mark.parametrize(
    ("speed", "placed"),
    [
        (None, [VCOA_LABEL]),
        (
            SpeedRestriction(180, "reaching 7000 MSL"),
            [VCOA_LABEL, ("≤180 KIAS until 7000'", (0.0, -2.0))],
        ),
    ],
)
def test_vcoa_then_on_course_draws_only_the_circle_and_labels(speed, placed):
    vcoa = VcoaGroup((), None, 7000, (ProceedOnCourse(),), speed=speed)

    drawing = draw(resolved(vcoa=(vcoa,)))

    assert {line.name for line in polylines(drawing, Style.VCOA)} == {"ALL RWYS: VCOA"}
    assert len(polylines(drawing, Style.VCOA)) == 36
    assert polylines(drawing) == []
    assert [(lbl.text, xy(lbl.at)) for lbl in labels(drawing)] == [
        (text, pytest.approx(at_xy, abs=1e-6)) for text, at_xy in placed
    ]


def test_unsupported_construction_signature_names_the_leg_type():
    vcoa = VcoaGroup(("36",), None, 7000, (ProceedOnCourse(), Direct(FixRef("X"))))

    with pytest.raises(Degenerate) as raised:
        draw(resolved(vcoa=(vcoa,), points=(point("X", 0.0, 9.0),)))

    assert raised.value.signature == "unsupported construction: ProceedOnCourse"


def test_climb_heading_to_an_altitude_reached_before_turn_start_ends_there():
    leg = ClimbHeading(magnetic(0), feet(5300))

    drawing = draw(resolved(group(leg)))

    turn_start = (0.0, 2.0)
    assert route_vertices(drawing)[-1] == pytest.approx(turn_start, abs=1e-6)
    (altitude_label,) = [lbl for lbl in labels(drawing) if lbl.text == "5300'"]
    assert xy(altitude_label.at) == pytest.approx(turn_start, abs=1e-6)


def hold_after_climb(vor_xy) -> ResolvedProcedure:
    """RWY 36 climbs north to 7000, then holds at a VOR placed at `vor_xy`."""
    hold = ClimbInHold(NavaidRef("VOR"), HoldSpec(None, Turn.RIGHT, 0), feet(9000))
    climb = ClimbHeading(magnetic(0), feet(7000))
    return resolved(group(climb, hold), points=(point("VOR", *vor_xy),))


def test_hold_fix_ahead_is_approached_through_a_tangent_arc():
    drawing = draw(hold_after_climb((4.0, 16.0)))

    (approach,) = [
        line for line in polylines(drawing) if line.name.endswith("direct VOR")
    ]
    route = [xy(p) for p in approach.points]
    climb_end = route[0]
    assert len(route) > 2
    assert all(
        distance(v, (climb_end[0] + R, climb_end[1])) == pytest.approx(R, abs=1e-6)
        for v in route[:-1]
    )
    assert route[-1] == pytest.approx((4.0, 16.0), abs=1e-6)


def test_hold_fix_behind_is_degenerate():
    with pytest.raises(Degenerate) as raised:
        draw(hold_after_climb((1.0, 3.0)))

    assert raised.value.signature == "hold fix behind"


def test_hold_at_the_fix_a_leg_ended_at_by_name_starts_there():
    """CARRO lies just behind where R-360 (true) reaches 12 DME."""
    until = Dme(NavaidRef("VOR"), 12.0, FixRef("CARRO"))
    leg = Radial(NavaidRef("VOR"), magnetic(0), outbound=True, until=until)
    hold = ClimbInHold(FixRef("CARRO"), HoldSpec(None, Turn.RIGHT, 0), feet(9000))
    points = (point("VOR", 0.0, 0.0, VARIATION), point("CARRO", 0.1, 11.9))

    drawing = draw(resolved(group(leg, hold), points=points))

    assert not any("direct" in line.name for line in polylines(drawing))
    racetrack = polylines(drawing, Style.HOLD)[0]
    assert xy(racetrack.points[0]) == pytest.approx((0.1, 11.9), abs=1e-6)


@pytest.mark.parametrize("altitude", [4000, 5000, 5035])
def test_climb_heading_to_an_altitude_not_above_the_climb_start_is_degenerate(
    altitude,
):
    leg = ClimbHeading(magnetic(0), feet(altitude))

    with pytest.raises(Degenerate) as raised:
        draw(resolved(group(leg)))

    assert raised.value.signature == "altitude not above current"


def test_only_a_routes_last_arrowhead_reaches_the_end_of_its_segment():
    climb = ClimbHeading(magnetic(0), feet(7000))

    drawing = draw(resolved(group(climb, ProceedOnCourse())))

    arrows = [line for line in polylines(drawing) if line.name.endswith("arrow")]
    climb_tip, stub_tip = (xy(arrow.points[1]) for arrow in arrows)
    stub = [line for line in polylines(drawing) if line.name.endswith("on course")]
    climb_end = xy(stub[0].points[0])
    assert distance(climb_tip, climb_end) == pytest.approx(ARROW_SETBACK_NM, abs=1e-6)
    assert climb_tip[1] < climb_end[1]
    assert stub_tip == pytest.approx(route_vertices(drawing)[-1], abs=1e-6)


def test_identical_shapes_are_drawn_once_and_labels_never_overprint():
    """Two runways' VCOA groups circle the same airport at one altitude: one
    label, not two. A third runway's other altitude labels the south point."""
    groups = tuple(
        VcoaGroup((rwy,), None, altitude, (ProceedOnCourse(),))
        for rwy, altitude in (("36", 7000), ("18", 7000), ("9", 7100))
    )

    drawing = draw(resolved(vcoa=groups))

    north, south = labels(drawing)
    assert xy(north.at) == pytest.approx((0.0, 2.0), abs=1e-6)
    assert south.text == "VCOA (≥7100')"
    assert xy(south.at) == pytest.approx((0.0, -2.0), abs=1e-6)
    assert len(drawing.shapes) == len(set(drawing.shapes))


def wedge_limits(drawing, *, arrows=False) -> list[Polyline]:
    """The route-weight lines along a wedge's limiting headings, or their
    arrowheads."""
    return [
        line
        for line in polylines(drawing)
        if " CW " in line.name and line.name.endswith("arrow") == arrows
    ]


def test_heading_range_is_a_wedge_from_the_turn_start():
    """RWY 36 turns left onto any heading from 000° clockwise to 090° true;
    its labels stand stacked beside it, in the quarter it covers."""
    sector = HeadingSector(magnetic(0), magnetic(90), clockwise=True)
    leg = ClimbingTurn(Turn.LEFT, HeadingRange((sector,), feet(7000)))

    drawing = draw(resolved(group(leg)))

    apex = (0.0, 2.0)
    north, east = ([xy(p) for p in line.points] for line in wedge_limits(drawing))
    reach = distance(north[-1], apex)
    assert reach > 1.0  # widened to fit the full-radius left turn onto 090°
    assert north == [pytest.approx(apex), pytest.approx((0.0, apex[1] + reach))]
    assert distance(east[-1], apex) == pytest.approx(reach)
    assert east[-1][1] == pytest.approx(east[-2][1])  # leaving on 090°
    assert min(x for x, _ in east) < 0  # by the published left turn
    arrow_tips = [xy(line.points[1]) for line in wedge_limits(drawing, arrows=True)]
    assert arrow_tips == [north[-1], east[-1]]
    dashes = [xy(p) for line in polylines(drawing, Style.RADIAL) for p in line.points]
    assert len(polylines(drawing, Style.RADIAL)) > 1
    assert all(distance(v, apex) == pytest.approx(reach, abs=1e-6) for v in dashes)
    assert all(v[0] >= -1e-6 and v[1] >= east[-1][1] - 1e-6 for v in dashes)
    assert [lbl.text for lbl in labels(drawing)] == [
        f"36 LT hdg {magnetic(0):03d}° CW {magnetic(90):03d}°",
        format_altitude(feet(7000), "plain"),
    ]
    spots = [xy(lbl.at) for lbl in labels(drawing)]
    assert len({x for x, _ in spots}) == 1
    assert [y for _, y in spots] == sorted((y for _, y in spots), reverse=True)
    assert all(x > 0 and y > apex[1] and distance(apex, (x, y)) < 3 for x, y in spots)


def test_wedge_edge_with_no_printed_turn_stays_inside_the_sectors():
    """FNL's shape: RWY 18 flies 180° true into a range from 186° CCW to
    338°, the east. The shorter turn onto 338° (right, 158°) would pass
    through the excluded west, so the edge turns left the long way."""
    sector = HeadingSector(186, 338, clockwise=False)
    south = runway("18", course=180.0)

    drawing = draw(
        resolved(group(HeadingRange((sector,)), runways=("18",)), runways=(south,))
    )

    [to_186, to_338] = [
        [xy(p) for p in line.points]
        for line in polylines(drawing, Style.ROUTE)
        if " CCW " in line.name and not line.name.endswith("arrow")
    ]
    assert to_186[-1][1] < to_186[0][1]
    assert all(x >= -1e-6 for x, _ in to_338)
    assert max(x for x, _ in to_338) == pytest.approx(2 * R, abs=0.01)


@pytest.mark.parametrize(
    ("spacing", "tags"),
    [(0.4, ["36L/R hdg"]), (4.0, ["36L hdg", "36R hdg"])],
)
def test_parallel_runways_departing_alike_share_one_wedge(spacing, tags):
    """Drawn once from between the runways' turn-start points when they are
    close, else once from each."""
    sector = HeadingSector(magnetic(0), magnetic(90), clockwise=True)
    parallels = (
        runway("36L", der=(-spacing / 2, 0.0)),
        runway("36R", der=(spacing / 2, 0.0)),
    )

    drawing = draw(
        resolved(
            group(HeadingRange((sector,)), runways=("36L", "36R")), runways=parallels
        )
    )

    assert [lbl.text[: lbl.text.index("hdg") + 3] for lbl in labels(drawing)] == tags
    apexes = sorted(
        {
            tuple(round(v, 6) for v in xy(line.points[0]))
            for line in wedge_limits(drawing)
        }
    )
    turn_starts = [(-spacing / 2, 2.0), (spacing / 2, 2.0)]
    assert apexes == (turn_starts if len(tags) == 2 else [(0.0, 2.0)])


def test_wedge_labels_sit_by_a_wide_wedge_clear_of_other_labels():
    """Beside the apex of a three-quarter wedge, moving over for a label
    already there."""
    apex = (0.0, 2.0)
    phrases = ("hdg 257° CW 167°",)
    wedge = Wedge(("36",), at(*apex), ((270.0, 270.0),), "hdg", phrases)
    lone = lay_out_wedges(AirportDrawing("TST", "TEST", (), AIRPORT, wedges=(wedge,)))
    [tag] = [xy(lbl.at) for lbl in labels(lone)]
    other = Label("hdg 999°", at(*tag))

    crowded = lay_out_wedges(
        AirportDrawing("TST", "TEST", (other,), AIRPORT, wedges=(wedge,))
    )

    [moved] = [xy(lbl.at) for lbl in labels(crowded) if lbl is not other]
    assert distance(apex, tag) < 3.0
    assert distance(apex, moved) < 3.0
    assert distance(tag, moved) > 0.6


def test_note_stands_by_the_airport_clear_of_its_labels():
    """South of the airport's own mark when nothing else is there, else
    moved over for a label already there, always within 2 NM."""

    def spots(drawing):
        return [xy(lbl.at) for lbl in labels(drawing) if lbl.text == "ODP NOT SHOWN"]

    [alone] = spots(
        lay_out_note(AirportDrawing("TST", "TEST", (), AIRPORT), ["ODP NOT SHOWN"])
    )
    other = Label("hdg 999° CW 999°", at(*alone))
    crowded = AirportDrawing("TST", "TEST", (other,), AIRPORT)

    [moved] = spots(lay_out_note(crowded, ["ODP NOT SHOWN"]))

    assert alone[1] < -0.3 and abs(alone[0]) < 1e-6
    assert distance((0.0, 0.0), moved) <= 2.0
    assert distance(alone, moved) > 0.6


def test_counterclockwise_sector_sweeps_the_other_way():
    sector = HeadingSector(magnetic(90), magnetic(0), clockwise=False)

    drawing = draw(resolved(group(HeadingRange((sector,)))))

    rim = [
        xy(p)
        for line in polylines(drawing, Style.RADIAL)
        for p in line.points
        if distance(xy(p), (0.0, 2.0)) > 0.1
    ]
    assert all(v[0] >= -1e-6 and v[1] >= 2.0 - 1e-6 for v in rim)


def test_only_proceed_on_course_may_follow_a_heading_range():
    sector = HeadingSector(magnetic(0), magnetic(90), clockwise=True)
    after = ClimbHeading(magnetic(45), feet(9000))

    draw(resolved(group(HeadingRange((sector,)), ProceedOnCourse())))
    with pytest.raises(Degenerate) as raised:
        draw(resolved(group(HeadingRange((sector,)), after)))

    assert raised.value.signature == "leg after a heading range"


BEHIND = HeadingRange((HeadingSector(magnetic(146), magnetic(176), clockwise=True),))
CLIMB_NORTH = ClimbHeading(magnetic(0), feet(7000))


@pytest.mark.parametrize(
    "procedure",
    [
        resolved(group(CLIMB_NORTH, BEHIND)),
        resolved(group(CLIMB_NORTH, Thence()), shared_tail=(BEHIND,)),
    ],
    ids=["runway's own leg", "shared tail"],
)
def test_heading_range_behind_the_leg_before_it_needs_a_printed_turn(procedure):
    draw(resolved(group(CLIMB_NORTH, ClimbingTurn(Turn.RIGHT, BEHIND))))
    with pytest.raises(Degenerate) as raised:
        draw(procedure)

    assert raised.value.signature == "heading range without a turn"


def test_minimum_climb_on_the_headings_a_range_leaves_out_draws_nothing():
    other_headings = group(MinimumClimb(415, feet(1600)))

    assert draw(resolved(other_headings)).shapes == ()


def test_empty_heading_sector_is_degenerate():
    sector = HeadingSector(90, 90, clockwise=True)

    with pytest.raises(Degenerate) as raised:
        draw(resolved(group(HeadingRange((sector,)))))

    assert raised.value.signature == "empty heading sector"


def test_runway_heading_follows_the_runway_course_not_a_printed_number():
    rwy = runway("33", course=327.5)

    drawing = draw(
        resolved(group(RunwayHeading(feet(7000)), runways=("33",)), runways=(rwy,))
    )

    route = route_vertices(drawing)
    bearing = math.degrees(math.atan2(route[-1][0], route[-1][1])) % 360
    assert bearing == pytest.approx(327.5, abs=1e-6)
    assert "rwy hdg" in [lbl.text for lbl in labels(drawing)]


def test_straight_ahead_climbs_on_along_the_runway_course_labelled_only_by_altitude():
    rwy = runway("33", course=327.5)

    drawing = draw(
        resolved(group(StraightAhead(feet(7000)), runways=("33",)), runways=(rwy,))
    )

    end = route_vertices(drawing)[-1]
    assert math.degrees(math.atan2(end[0], end[1])) % 360 == pytest.approx(327.5)
    assert distance(end, (0.0, 0.0)) == pytest.approx(9.83, abs=0.1)
    assert [lbl.text for lbl in labels(drawing)] == ["7000'"]


@pytest.mark.parametrize(
    ("procedure", "leg"),
    [
        pytest.param(
            resolved(vcoa=(VcoaGroup((), None, 7000, (RunwayHeading(feet(9000)),)),)),
            "RunwayHeading",
            id="runway heading after a VCOA",
        ),
        pytest.param(
            resolved(vcoa=(VcoaGroup((), None, 7000, (StraightAhead(feet(9000)),)),)),
            "StraightAhead",
            id="straight ahead after a VCOA",
        ),
        pytest.param(
            resolved(
                group(ClimbHeading(magnetic(90), feet(7000)), StraightAhead(feet(9000)))
            ),
            "StraightAhead",
            id="straight ahead off the runway course",
        ),
        pytest.param(
            resolved(
                group(Direct(NavaidRef("VOR")), StraightAhead(feet(9000))),
                points=(point("VOR", 0.0, 6.0),),
            ),
            "StraightAhead",
            id="straight ahead past a fix on the runway centreline",
        ),
        pytest.param(
            resolved(
                group(ClimbingTurn(Turn.LEFT, None), Thence()),
                shared_tail=(StraightAhead(feet(9000)),),
            ),
            "StraightAhead",
            id="straight ahead owing a turn",
        ),
        pytest.param(
            resolved(
                group(RunwayHeading(feet(7000)), Thence()),
                shared_tail=(StraightAhead(feet(9000)),),
            ),
            "StraightAhead",
            id="straight ahead in a shared tail",
        ),
    ],
)
def test_runway_course_leg_away_from_the_runway_is_unsupported(procedure, leg):
    with pytest.raises(Degenerate) as raised:
        draw(procedure)

    assert raised.value.signature == f"unsupported construction: {leg}"


@pytest.mark.parametrize(("fix_nm", "draws"), [(12.2, True), (13.0, False)])
def test_dme_terminator_naming_a_fix_must_find_it_there(fix_nm, draws):
    until = Dme(NavaidRef("VOR"), 12.0, FixRef("CARRO"))
    leg = Radial(NavaidRef("VOR"), 360 - int(VARIATION), outbound=True, until=until)
    points = (point("VOR", 0.0, 0.0, VARIATION), point("CARRO", 0.0, fix_nm))

    if draws:
        drawing = draw(resolved(group(leg), points=points))
        assert route_vertices(drawing)[-1] == pytest.approx((0.0, 12.0), abs=1e-6)
    else:
        with pytest.raises(Degenerate) as raised:
            draw(resolved(group(leg), points=points))
        assert raised.value.signature == "DME fix mismatch"


@pytest.mark.parametrize(
    ("until", "outbound"),
    [
        (AtFix(FixRef("FAR")), True),
        (AtFix(FixRef("NEAR")), False),
        (Dme(NavaidRef("VOR"), 15.0), True),
        (Dme(NavaidRef("VOR"), 2.0), False),
    ],
)
def test_unstated_radial_sense_is_toward_where_the_leg_ends(until, outbound):
    """Heading east, the aircraft joins R-360 (true) about 9 NM north of the VOR."""
    leg = HeadingAndRadial(magnetic(90), NavaidRef("VOR"), magnetic(0), None, until)
    points = (
        point("VOR", 3.0, -6.0, VARIATION),
        point("FAR", 3.0, 9.0),
        point("NEAR", 3.0, -3.0),
    )

    drawing = draw(resolved(group(leg), points=points))

    sense = "outbound" if outbound else "inbound"
    assert any(line.name.endswith(sense) for line in polylines(drawing))


@pytest.mark.parametrize(
    ("leg", "sense"),
    [
        (Radial(NavaidRef("VOR"), magnetic(0), None, feet(7000)), "outbound"),
        (
            ClimbingTurn(
                Turn.RIGHT, Radial(NavaidRef("WEST"), magnetic(270), None, feet(7000))
            ),
            "inbound",
        ),
        (
            ClimbingTurn(
                Turn.LEFT, Radial(NavaidRef("VOR"), magnetic(345), None, feet(7000))
            ),
            None,
        ),
        (
            HeadingAndRadial(
                magnetic(45), NavaidRef("SOUTH"), magnetic(0), None, feet(7000)
            ),
            "outbound",
        ),
        (
            HeadingAndRadial(
                magnetic(90), NavaidRef("SOUTH"), magnetic(0), None, feet(7000)
            ),
            None,
        ),
        (HeadingAndRadial(magnetic(45), NavaidRef("SOUTH"), magnetic(0), None), None),
        (
            ClimbingTurn(
                Turn.RIGHT,
                Radial(
                    NavaidRef("EAST"), magnetic(270), None, feet(7000), intercept=True
                ),
            ),
            "inbound",
        ),
        (
            ClimbingTurn(
                Turn.RIGHT,
                Radial(
                    NavaidRef("WEST"), magnetic(270), None, feet(7000), intercept=True
                ),
            ),
            None,
        ),
    ],
)
def test_unstated_radial_sense_to_an_altitude_is_the_way_it_is_turned_onto(leg, sense):
    """RWY 36 reaches its turn start on R-360 (true) of VOR and 10 NM out on
    R-270 of EAST, 10 NM out on R-270 of WEST after turning, and 8 NM up
    R-360 of SOUTH. An intercept takes its sense from the turn only when it
    turns from on the radial."""
    points = (
        point("VOR", 0.0, 0.0, VARIATION),
        point("EAST", 10.0, 2.0, VARIATION),
        point("WEST", 10.0, 2.0 + R, VARIATION),
        point("SOUTH", 3.0, -6.0, VARIATION),
    )

    if sense:
        drawing = draw(resolved(group(leg), points=points))
        assert any(line.name.endswith(sense) for line in polylines(drawing))
    else:
        with pytest.raises(Degenerate) as raised:
            draw(resolved(group(leg), points=points))
        assert raised.value.signature == 'radial without "inbound" or "outbound"'


NORTH = point("NORTH", 0.0, 15.0, VARIATION)
UP_NORTH_R180 = Radial(NavaidRef("NORTH"), magnetic(180), None, feet(9000))


def reaching_fix_opposite_ways(order):
    """RWY 36 and RWY 18, grouped in `order`, fly direct to FIX northbound
    and southbound, then share a tail along R-180 (true) of NORTH."""
    return resolved(
        *(group(Direct(FixRef("FIX")), Thence(), runways=(rwy,)) for rwy in order),
        runways=(runway(), runway("18", course=180.0, der=(0.0, 20.0))),
        points=(NORTH, point("FIX", 0.0, 10.0)),
        shared_tail=(UP_NORTH_R180,),
    )


@pytest.mark.parametrize(
    "procedure",
    [
        resolved(vcoa=(VcoaGroup((), None, 7000, (UP_NORTH_R180,)),), points=(NORTH,)),
        reaching_fix_opposite_ways(("36", "18")),
        reaching_fix_opposite_ways(("18", "36")),
    ],
)
def test_unstated_radial_sense_is_not_taken_from_a_course_no_one_route_flies(
    procedure,
):
    """A VCOA's route sets out toward NORTH on a schematic course; routes
    converging on a tail arrive on courses that turn onto it opposite ways."""
    with pytest.raises(Degenerate) as raised:
        draw(procedure)

    assert raised.value.signature == 'radial without "inbound" or "outbound"'


LEFT_INTO_TAIL = ClimbingTurn(Turn.LEFT, None)


def turning_into(tail, second=LEFT_INTO_TAIL):
    """RWY 36 turns right and RWY 18 flies `second` into a shared `tail`."""
    return resolved(
        group(ClimbingTurn(Turn.RIGHT, None), Thence()),
        group(second, Thence(), runways=("18",)),
        runways=(runway(), runway("18", course=180.0, der=(0.0, 3.0))),
        points=(point("VOR", 6.0, 1.5),),
        shared_tail=tail,
    )


def test_turn_without_a_route_flies_the_tail_first_leg_from_each_runway():
    drawing = draw(turning_into((Direct(NavaidRef("VOR")),)))

    names = [line.name for line in polylines(drawing) if line.name.endswith("VOR")]
    assert names == [
        "RWY 36: climbing right turn direct VOR",
        "RWY 18: climbing left turn direct VOR",
    ]
    ends = [line.points[-1] for line in polylines(drawing) if line.name in names]
    assert all(xy(p) == pytest.approx((6.0, 1.5), abs=1e-6) for p in ends)


def test_turns_into_the_tail_must_be_every_group_or_none():
    with pytest.raises(Degenerate) as raised:
        draw(turning_into((Direct(NavaidRef("VOR")),), Direct(NavaidRef("VOR"))))

    assert raised.value.signature == "shared tail start mismatch"


@pytest.mark.parametrize(
    "route",
    [
        Direct(FixRef("FIX")),
        Radial(NavaidRef("VOR"), magnetic(0), True, AtFix(FixRef("FIX"))),
        Radial(
            NavaidRef("VOR"),
            magnetic(0),
            True,
            Dme(NavaidRef("VOR"), 11.8, FixRef("FIX")),
        ),
    ],
)
def test_crossing_is_labelled_at_the_fix_the_route_reached(route):
    """FIX lies 0.3 NM east of R-360 (true), where a radial flown to it ends,
    and just beyond 11.8 DME, which the text may name it by."""
    crossing = CrossAt(FixRef("FIX"), feet(9000, AltitudeKind.AT_OR_ABOVE))
    points = (point("VOR", 0.0, 0.0, VARIATION), point("FIX", 0.3, 12.0))

    drawing = draw(resolved(group(route, crossing), points=points))

    texts = [lbl.text for lbl in labels(drawing)]
    assert format_altitude(feet(9000, AltitudeKind.AT_OR_ABOVE), "plain") in texts
    with pytest.raises(Degenerate) as raised:
        draw(resolved(group(crossing), points=points))
    assert raised.value.signature == "crossing off the route"


def test_sector_branch_fans_out_along_the_navaids_radials():
    """TPH, 10 NM north, declines 10° east: departures on R-180 CW R-360
    (190° clockwise to 010° true, the west) climb on course, straight out
    from it whatever course arrives there; all others hold at TPH."""
    tph = NavaidRef("TPH")
    hold = ClimbInHold(tph, HoldSpec(None, Turn.RIGHT, 260), feet(9000))
    sector = HeadingSector(180, 360, clockwise=True)
    branch = SectorBranch(tph, (sector,), True, (hold,))
    points = (point("TPH", 0.0, 10.0, 10.0),)

    drawing = draw(resolved(group(Direct(tph), branch), points=points))

    navaid = (0.0, 10.0)
    tips = [
        (math.sin(math.radians(course)), 10.0 + math.cos(math.radians(course)))
        for course in (190.0, 10.0)
    ]
    edges = [[xy(p) for p in line.points] for line in wedge_limits(drawing)]
    assert edges == [[pytest.approx(navaid), pytest.approx(tip)] for tip in tips]
    dashes = [xy(p) for line in polylines(drawing, Style.RADIAL) for p in line.points]
    assert all(distance(v, navaid) == pytest.approx(1.0) for v in dashes)
    off_west = [math.degrees(math.atan2(x, y - 10.0)) - 280.0 for x, y in dashes]
    assert all(abs((off + 180) % 360 - 180) <= 90.0 + 1e-3 for off in off_west)
    assert "TPH R-180 CW R-360" in [lbl.text for lbl in labels(drawing)]
    assert xy(polylines(drawing, Style.HOLD)[0].points[0]) == pytest.approx(navaid)
    with pytest.raises(Degenerate) as raised:
        draw(resolved(group(ClimbHeading(0, feet(9000)), branch), points=points))
    assert raised.value.signature == "sector branch away from its fix"


@pytest.mark.parametrize("altitude", [5500, 6300])
def test_radial_leg_to_an_altitude_ends_where_the_climb_reaches_it_or_the_join(
    altitude,
):
    """At 200 ft/NM, R-180 is joined about 5.9 NM out: 5500 ft comes before
    it, about 2.3 NM out, so the leg ends at the join; 6300 ft comes 0.4 NM
    after it, where the leg ends however short its tracked part."""
    leg = HeadingAndRadial(
        magnetic(90), NavaidRef("VOR"), magnetic(180), False, feet(altitude)
    )

    drawing = draw(resolved(group(leg), points=(point("VOR", 3.0, 20.0, VARIATION),)))

    end = route_vertices(drawing)[-1]
    assert end[0] == pytest.approx(3.0, abs=1e-6)
    assert f"{altitude}'" in [lbl.text for lbl in labels(drawing)]


def test_altitude_climbed_on_the_way_to_a_fix_is_labelled_and_held_there():
    """5500 ft comes before R-180 is joined, yet the leg still ends at the VOR,
    and the climb to 7500 after it starts from 5500 there."""
    vor = NavaidRef("VOR")
    leg = HeadingAndRadial(
        magnetic(90), vor, magnetic(180), False, AtFix(vor), altitude=feet(5500)
    )
    after = ClimbHeading(magnetic(90), feet(7500))

    drawing = draw(
        resolved(group(leg, after), points=(point("VOR", 3.0, 20.0, VARIATION),))
    )

    placed = {lbl.text: xy(lbl.at) for lbl in labels(drawing)}
    assert distance(placed["5500'"], (3.0, 20.0)) == pytest.approx(0.35)
    straight = 2000 / 200 - R * math.pi / 2
    assert route_vertices(drawing)[-1] == pytest.approx(
        (3.0 + R + straight, 20.0 + R), abs=1e-6
    )


@pytest.mark.parametrize("outbound", [False, None])
def test_tail_along_a_radial_starts_where_the_first_route_joined_it(outbound):
    """RWY 36 joins R-180 (true) south of where RWY 18 does; both fly it north,
    the way the tail goes on to the VOR whether or not it says "inbound"."""
    vor = NavaidRef("VOR")
    radial = magnetic(180)
    procedure = resolved(
        group(HeadingAndRadial(magnetic(90), vor, radial, False, feet(5500)), Thence()),
        group(
            HeadingAndRadial(magnetic(90), vor, radial, False, feet(5500)),
            Thence(),
            runways=("18",),
        ),
        runways=(runway(), runway("18", course=180.0, der=(0.0, 8.0))),
        points=(point("VOR", 3.0, 20.0, VARIATION),),
        shared_tail=(Radial(vor, radial, outbound, AtFix(vor)),),
    )

    drawing = draw(procedure)

    (tail,) = [
        line
        for line in polylines(drawing)
        if line.name.startswith("RWY 36/18") and not line.name.endswith("arrow")
    ]
    assert xy(tail.points[0])[1] < 4.0
    assert xy(tail.points[-1]) == pytest.approx((3.0, 20.0), abs=1e-6)


@pytest.mark.parametrize(
    ("after", "end", "texts"),
    [
        (
            (
                ClimbInHold(
                    NavaidRef("VOR"), HoldSpec(None, Turn.RIGHT, 0), feet(11000)
                ),
            ),
            (3.0, 20.0),
            ["9800'", "Hold 000° RT 11000'"],
        ),
        (
            (
                Thence(),
                Radial(
                    NavaidRef("VOR"),
                    magnetic(180),
                    None,
                    Dme(NavaidRef("VOR"), 5.0, FixRef("FIX")),
                ),
                CrossAt(FixRef("FIX"), feet(11000, AltitudeKind.AT_OR_ABOVE)),
            ),
            (3.0, 15.0),
            ["9800'", "VOR 5 DME"],
        ),
    ],
)
def test_altitude_beyond_the_next_fix_along_the_radial_is_reached_there(
    after, end, texts
):
    """At 200 ft/NM, 9800 ft comes 1.5 NM past the VOR R-180 (true) is
    flown inbound to: past a hold at the VOR, or past 5 DME, to which a
    shared tail flies the radial on."""
    leg = HeadingAndRadial(
        magnetic(90), NavaidRef("VOR"), magnetic(180), False, feet(9800)
    )
    procedure = resolved(
        group(leg, after[0]),
        points=(point("VOR", 3.0, 20.0, VARIATION), point("FIX", 3.05, 15.0)),
        shared_tail=after[1:] or None,
    )

    drawing = draw(procedure)
    (inbound,) = [line for line in polylines(drawing) if line.name.endswith("inbound")]
    assert xy(inbound.points[-1]) == pytest.approx(end, abs=1e-6)
    assert set(texts) <= {lbl.text for lbl in labels(drawing)}
