"""The end-to-end build over fixture sources: blocks to drawings and findings."""

import dataclasses
from pathlib import Path

import pytest

from odp_kml import nasr
from odp_kml.cycle import Cycle
from odp_kml.dtpp import AirportMeta, parse_metafile
from odp_kml.extract import extract_blocks
from odp_kml.findings import Kind
from odp_kml.pipeline import BuildOptions, build_from_sources, process_block
from odp_kml.shapes import Label, Polyline, Style

FIXTURES = Path(__file__).parent / "fixtures"
CYCLE = Cycle.from_iso("2026-09-03")
UNDERLINE = "\u0332"  # COMBINING LOW LINE under label altitudes


def fixture_nasr() -> nasr.NasrData:
    return nasr.load(*(FIXTURES / "nasr" / f"{group}_CSV.zip" for group in nasr.GROUPS))


def fixture_metafile():
    """The metafile excerpt plus an SW4 airport that the PDF excerpt lacks."""
    metafile = parse_metafile(FIXTURES / "dtpp" / "metafile-excerpt.xml")
    eureka = AirportMeta("05U", None, "EUREKA", "EUREKA", "NV", "SW4", "SW4TO.PDF")
    return dataclasses.replace(
        metafile, airports={**metafile.airports, eureka.lid: eureka}
    )


def build_on_fixtures(options: BuildOptions):
    """`pipeline.build` over the SW4 excerpt, the metafile and the NASR fixtures."""
    return build_from_sources(
        fixture_metafile(),
        {"SW4": FIXTURES / "pdf" / "SW4TO-excerpt.pdf"},
        fixture_nasr(),
        options,
    )


def fixture_build(airports: frozenset[str] | None = None):
    return build_on_fixtures(
        BuildOptions(cycle=CYCLE, cache_dir=Path("unused"), airports=airports)
    )


@pytest.fixture(scope="module")
def result():
    return fixture_build()


def findings_for(result, airport, kind=None):
    return [
        finding
        for finding in result.report.findings
        if finding.airport == airport and kind in (None, finding.kind)
    ]


def label_texts(drawing):
    return [
        shape.text.replace(UNDERLINE, "")
        for shape in drawing.shapes
        if isinstance(shape, Label)
    ]


def vcoa_only(block):
    """`block` without its DEPARTURE PROCEDURE section, its VCOA naming TPH by ident."""
    head, rest = block.text.split("DEPARTURE PROCEDURE:\n")
    vcoa = rest[rest.index("VCOA:") :].replace("TONOPAH VORTAC", "TONOPAH (TPH) VORTAC")
    return dataclasses.replace(block, text=head + vcoa)


def with_unreadable_runway(block):
    """`block` with a runway group ahead of its own that no rule reads."""
    return dataclasses.replace(
        block,
        text=block.text.replace(
            "DEPARTURE PROCEDURE:\n", "DEPARTURE PROCEDURE:\nRwy 6, climb banana.\n"
        ),
    )


def with_rwy_15_speed_limit(block):
    """`block` with a speed limit in runway 15's takeoff minimums."""
    return dataclasses.replace(
        block,
        text=block.text.replace(
            "320' per NM to 9100", "320' per NM to 9100, do not exceed 210K until 9100"
        ),
    )


def vcoas_beside_an_undrawable_route(block):
    """`block` with a Rwy 29 climb too long to draw and VCOAs crossing at 7800
    for Rwy 15 and 7900 for Rwy 33, so each VCOA is drawn as a part alone."""
    head = block.text[: block.text.index("DEPARTURE PROCEDURE:")]
    visual = (
        "Rwy {}, obtain ATC approval for VCOA when requesting IFR clearance. Climb "
        "in visual conditions to cross Tonopah airport at or above {} before "
        "proceeding on course.\n"
    )
    return dataclasses.replace(
        block,
        text=f"{head}DEPARTURE PROCEDURE:\n"
        "Rwy 29, climb heading 290° to 30000 before proceeding on course.\n"
        f"VCOA:\n{visual.format(15, 7800)}{visual.format(33, 7900)}",
    )


def with_procedure(block, text):
    """`block` with `text` as its whole DEPARTURE PROCEDURE and no VCOA."""
    head = block.text[: block.text.index("DEPARTURE PROCEDURE:")]
    return dataclasses.replace(block, text=f"{head}DEPARTURE PROCEDURE:\n{text}")


def with_sea_lane(data, lid):
    """`data` with sea lane 14W/32W added at airport `lid`, by its first runway."""
    airport = data.airports[lid]
    ends = tuple(
        dataclasses.replace(end, id=f"{end_id}W")
        for end, end_id in zip(airport.runways[0].ends, ("14", "32"), strict=True)
    )
    lane = nasr.Runway("14W/32W", airport.runways[0].length_ft, ends)
    airport = dataclasses.replace(airport, runways=(*airport.runways, lane))
    return dataclasses.replace(data, airports={**data.airports, lid: airport})


def tph_block():
    blocks, _ = extract_blocks(FIXTURES / "pdf" / "SW4TO-excerpt.pdf", "SW4")
    return next(block for block in blocks if block.lid == "TPH")


class TestDrawings:
    def test_only_tph_is_drawn(self, result):
        assert [drawing.lid for drawing in result.drawings] == ["TPH"]

    def test_tph_draws_a_hold_route_legs_and_its_hold_altitude(self, result):
        (tph,) = result.drawings
        styles = [shape.style for shape in tph.shapes if isinstance(shape, Polyline)]
        assert Style.HOLD in styles
        assert styles.count(Style.ROUTE) >= 2
        assert any("9300" in text for text in label_texts(tph))

    def test_airport_found_by_its_icao_id(self):
        blocks, _ = extract_blocks(FIXTURES / "pdf" / "SW4TO-excerpt.pdf", "SW4")
        tph = next(block for block in blocks if block.lid == "TPH")
        options = BuildOptions(cycle=CYCLE, cache_dir=Path("unused"))

        outcome = process_block(
            dataclasses.replace(tph, lid="KTPH"), fixture_nasr(), options
        )

        assert outcome.findings == ()
        assert outcome.drawing.lid == "TPH"

    def test_vcoa_only_block_draws_its_vcoa(self):
        blocks, _ = extract_blocks(FIXTURES / "pdf" / "SW4TO-excerpt.pdf", "SW4")
        tph = next(block for block in blocks if block.lid == "TPH")
        options = BuildOptions(cycle=CYCLE, cache_dir=Path("unused"))

        outcome = process_block(vcoa_only(tph), fixture_nasr(), options)

        assert outcome.findings == ()
        styles = {s.style for s in outcome.drawing.shapes if isinstance(s, Polyline)}
        assert styles == {Style.VCOA, Style.ROUTE, Style.HOLD}

    def test_route_for_all_runways_is_flown_from_every_runway_end(self):
        options = BuildOptions(cycle=CYCLE, cache_dir=Path("unused"))
        tph = fixture_nasr().airports["TPH"]
        ends = {end.id for runway in tph.runways for end in runway.ends}

        outcome = process_block(
            with_procedure(tph_block(), "All runways, climb heading 360° to 9000."),
            with_sea_lane(fixture_nasr(), "TPH"),
            options,
        )

        assert outcome.findings == ()
        starts = {
            line.name.split(":")[0]
            for line in outcome.drawing.shapes
            if isinstance(line, Polyline) and line.style == Style.ROUTE
        }
        assert starts == {f"RWY {end}" for end in ends}

    def test_runways_that_draw_are_drawn_beside_one_that_does_not(self):
        options = BuildOptions(cycle=CYCLE, cache_dir=Path("unused"))

        outcome = process_block(
            with_unreadable_runway(tph_block()), fixture_nasr(), options
        )

        (finding,) = outcome.findings
        assert finding.kind == Kind.PARSE_FAILED
        assert finding.detail.startswith("RWY 6: banana.")
        texts = label_texts(outcome.drawing)
        assert texts[texts.index("ODP NOT SHOWN") + 1] == "RWY 6"
        full = process_block(tph_block(), fixture_nasr(), options).drawing
        assert set(full.shapes) < set(outcome.drawing.shapes)

    def test_runways_of_one_header_are_drawn_beside_one_nasr_lacks(self):
        options = BuildOptions(cycle=CYCLE, cache_dir=Path("unused"))
        block = with_procedure(
            tph_block(), "Rwys 15, 18, 33, climb runway heading to 6000 before turning."
        )

        outcome = process_block(block, fixture_nasr(), options)

        assert [finding.detail.split(":")[0] for finding in outcome.findings] == [
            "RWY 18"
        ]
        lines = {s.name for s in outcome.drawing.shapes if isinstance(s, Polyline)}
        assert {name.split(":")[0] for name in lines} == {"RWY 15", "RWY 33"}
        assert "RWY 18" in label_texts(outcome.drawing)

    def test_runways_of_one_header_entering_the_tail_differently_are_not_drawn(self):
        options = BuildOptions(cycle=CYCLE, cache_dir=Path("unused"))
        block = with_procedure(
            tph_block(),
            "Rwys 15, 33, climb runway heading to 7000, thence...\n...on TONOPAH "
            "(TPH) VORTAC R-150 to 9000 before proceeding on course.",
        )

        outcome = process_block(block, fixture_nasr(), options)

        assert outcome.drawing is None
        assert len(outcome.findings) == 1

    def test_airport_whose_procedure_draws_nowhere_is_marked_not_shown(self):
        unknown = dataclasses.replace(
            tph_block(), text=tph_block().text.replace("(TPH) VORTAC", "(ZZZ) VORTAC")
        )
        options = BuildOptions(cycle=CYCLE, cache_dir=Path("unused"))

        outcome = process_block(unknown, fixture_nasr(), options)

        assert outcome.drawing is None
        assert [finding.signature for finding in outcome.findings] == [
            "navaid not found"
        ]
        (label,) = outcome.marker.shapes
        assert label.text == "ODP NOT SHOWN"
        assert label.at.lat < outcome.marker.position.lat
        assert outcome.marker.lid == "TPH"

    def test_airport_missing_from_nasr_has_no_marker(self, result):
        assert "JTC" not in [marker.lid for marker in result.markers]

    def test_vcoa_altitudes_drawn_as_separate_parts_label_apart(self):
        options = BuildOptions(cycle=CYCLE, cache_dir=Path("unused"))

        outcome = process_block(
            vcoas_beside_an_undrawable_route(tph_block()), fixture_nasr(), options
        )

        at = {s.text: s.at for s in outcome.drawing.shapes if isinstance(s, Label)}
        assert at["VCOA (≥7800')"].lat > at["VCOA (≥7900')"].lat


class TestFindings:
    def test_grammar_failure_is_a_parse_finding_with_verbatim_text(self, result):
        (finding,) = findings_for(result, "KTNX", Kind.PARSE_FAILED)
        assert finding.signature == 'unmatched phrase "<n>-<n> with"'
        assert "min. climb of 320 ft/NM" in finding.verbatim_text
        assert finding.cycle == "2026-09-03"

    def test_charted_dp_only_airports_are_neither_drawn_nor_findings(self, result):
        drawn = {drawing.lid for drawing in result.drawings}
        for lid in ("SPK", "RYN"):
            assert lid not in drawn
            assert findings_for(result, lid, Kind.PARSE_FAILED) == []
        assert result.report.graphic_only == 2

    @pytest.mark.parametrize(
        "text",
        [
            "Diverse departure authorized all runways.",
            "Rwys 8, 26, NA-Environmental.",
            (
                "Diverse departure NA. Use published departure procedures for "
                "obstacle avoidance."
            ),
        ],
    )
    def test_text_giving_no_route_is_neither_drawn_nor_marked_nor_a_finding(self, text):
        options = BuildOptions(cycle=CYCLE, cache_dir=Path("unused"))

        outcome = process_block(
            with_procedure(tph_block(), text), fixture_nasr(), options
        )

        assert outcome.no_route
        assert (outcome.drawing, outcome.findings, outcome.marker) == (None, (), None)

    def test_airport_missing_from_nasr(self, result):
        kinds = {(f.kind, f.signature) for f in findings_for(result, "JTC")}
        assert (Kind.UNRESOLVED_REF, "airport not in NASR") in kinds

    def test_metafile_mismatches_in_both_directions(self, result):
        signatures = {(f.airport, f.signature) for f in result.report.findings}
        assert ("05U", "metafile airport has no block") in signatures
        assert ("JTC", "airport not in metafile") in signatures
        assert ("TPH", "airport not in metafile") not in signatures

    def test_takeoff_minimums_speed_limit_withholds_the_parts_it_may_bind(self):
        options = BuildOptions(cycle=CYCLE, cache_dir=Path("unused"))

        outcome = process_block(
            with_rwy_15_speed_limit(tph_block()), fixture_nasr(), options
        )

        assert [finding.detail.split(":")[0] for finding in outcome.findings] == [
            "RWY 15",
            "VCOA",
        ]
        assert {finding.signature for finding in outcome.findings} == {
            "unread speed limit in takeoff minimums"
        }
        lines = {s.name for s in outcome.drawing.shapes if isinstance(s, Polyline)}
        assert any(name.startswith("RWY 33") for name in lines)
        assert not any(name.startswith("RWY 15") for name in lines)

    @pytest.mark.parametrize(
        ("minimums", "drawn"),
        [
            pytest.param(
                "do not exceed 210K until established on TPH R-150 or 2500-3 for VCOA.",
                True,
                id="ends on the radial",
            ),
            pytest.param(
                "do not exceed 210K until established on TPH R-150 and passing 6000.",
                False,
                id="with a condition after the radial",
            ),
            pytest.param(
                "do not exceed 210K until established on TPH R-150, then 250K "
                "until 9100.",
                False,
                id="with a second limit",
            ),
            pytest.param(
                "do not exceed 210K until established on TPH R-150.\n"
                "Rwy 15, do not exceed 230K until 12 DME.",
                False,
                id="with a second line",
            ),
        ],
    )
    def test_takeoff_minimums_speed_limit_on_the_first_radial(self, minimums, drawn):
        options = BuildOptions(cycle=CYCLE, cache_dir=Path("unused"))
        block = tph_block()
        text = block.text.replace(
            "climbing left turn direct TONOPAH (TPH) VORTAC thence...",
            "climbing left turn heading 120° and TPH R-150 to TPH VORTAC thence...",
        ).replace(
            "Rwy 15, std. with a min. climb of 320' per NM to 9100 or 2500-3 for VCOA.",
            f"Rwy 15, std. with a min. climb of 320' per NM to 9100, {minimums}",
        )

        outcome = process_block(
            dataclasses.replace(block, text=text), fixture_nasr(), options
        )

        assert [finding.detail.split(":")[0] for finding in outcome.findings] == (
            ["VCOA"] if drawn else ["RWY 15", "VCOA"]
        )
        assert ("≤210 KIAS" in label_texts(outcome.drawing)) == drawn


class TestReport:
    def test_counts_are_consistent(self, result):
        report = result.report
        labels = sum(len(label_texts(drawing)) for drawing in result.drawings)
        assert (report.cycle, report.airports_with_text) == ("2026-09-03", 7)
        assert report.drawn == len(result.drawings) == 1
        assert report.partial == 0
        assert report.label_count == labels > 0

    def test_airport_subset_limits_blocks_and_findings(self):
        subset = fixture_build(frozenset({"TPH"}))
        assert [drawing.lid for drawing in subset.drawings] == ["TPH"]
        assert (subset.report.airports_with_text, subset.report.findings) == (1, [])


class TestSectionsDump:
    def test_one_normalized_entry_per_block_with_text(self, result):
        by_lid = {entry["lid"]: entry for entry in result.sections_dump}
        assert "TYL" not in by_lid
        assert len(by_lid) == 7
        tph = by_lid["TPH"]
        assert set(tph) == {"lid", "amendment", "departure_procedure", "vcoa"}
        assert tph["amendment"] == "AMDT 2 17AUG17 (17229) (FAA)"
        assert tph["departure_procedure"].startswith("Rwy 15, climbing left turn")
        assert tph["vcoa"].startswith("Rwy 15, 33, obtain ATC approval")
