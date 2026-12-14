"""Syncing build findings to GitHub issues via `gh`."""

import json

from odp_kml.findings import Kind, Report
from odp_kml.issues import (
    DIGEST_TITLE,
    MAX_BODY_CHARS,
    SyncSummary,
    main,
    render_body,
    render_digest_body,
    render_title,
    sync_issues,
)
from tests.test_findings import make_finding

REPO = "example/repo"


class RecordingRun:
    """Fake `run`: returns canned `gh` output and records every invocation."""

    def __init__(self, *, issue_list="[]", create_number=900):
        self.issue_list = issue_list
        self.create_number = create_number
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        if args[:2] == ["issue", "list"]:
            return self.issue_list
        if args[:2] == ["issue", "create"]:
            return f"https://github.com/{REPO}/issues/{self.create_number}\n"
        return ""


def gh_issue(number, body, title="[odp] unresolved_ref: whatever"):
    return {"number": number, "title": title, "body": body}


def at_two_airports(**fields):
    """Findings with one signature at two airports, so it gets its own issue."""
    return [make_finding(airport=a, **fields) for a in ("ABQ", "TPH")]


def report_of(findings, cycle="2026-09-03"):
    return Report(
        cycle=cycle,
        airports_with_text=10,
        drawn=0,
        findings=findings,
        label_count=0,
    )


class TestSyncIssuesDecisions:
    def test_creates_updates_leaves_unchanged_and_closes(self):
        new_findings = at_two_airports(
            kind=Kind.UNRESOLVED_REF, signature='unresolved fix "NEWFX" on radial R-090'
        )
        identical_findings = at_two_airports(
            kind=Kind.PARSE_FAILED, signature="garbled text near line 12"
        )
        changed_findings = at_two_airports(
            kind=Kind.AMBIGUOUS_REF, signature='ambiguous fix "DUPFX"'
        )
        report = report_of([*new_findings, *identical_findings, *changed_findings])
        groups = report.grouped()
        identical_key = next(
            k for k, fs in groups.items() if fs[0].kind == Kind.PARSE_FAILED
        )
        changed_key = next(
            k for k, fs in groups.items() if fs[0].kind == Kind.AMBIGUOUS_REF
        )
        stale_key = "stale-signature-not-in-report"

        identical_body = render_body(report.cycle, identical_key, groups[identical_key])
        changed_body = render_body(
            "2026-08-06", changed_key, groups[changed_key]
        ).replace("TPH", "TPH-OLD-STALE-CONTENT")

        existing = [
            gh_issue(10, identical_body),
            gh_issue(11, changed_body),
            gh_issue(
                12, f"<!-- odp-signature: {stale_key} -->\nold stale finding body"
            ),
        ]
        run = RecordingRun(issue_list=json.dumps(existing), create_number=42)

        summary = sync_issues(report, repo=REPO, run=run)

        assert summary == SyncSummary(
            created=[42], updated=[11], unchanged=[10], closed=[12], digest="none"
        )

    def test_labels_are_created_before_the_first_issue_create(self):
        report = report_of(at_two_airports(kind=Kind.RUNWAY_MISSING))
        run = RecordingRun(issue_list="[]", create_number=7)

        sync_issues(report, repo=REPO, run=run)

        create_index = next(
            i for i, call in enumerate(run.calls) if call[:2] == ["issue", "create"]
        )
        label_indices = [
            i for i, call in enumerate(run.calls) if call[:2] == ["label", "create"]
        ]
        assert label_indices, "expected at least one label create call"
        assert all(i < create_index for i in label_indices)
        label_names = {call[2] for call in run.calls if call[:2] == ["label", "create"]}
        assert label_names == {"odp-finding", "odp-runway_missing"}

    def test_update_posts_still_present_comment(self):
        report = report_of(
            at_two_airports(
                kind=Kind.HOLD_AMBIGUOUS, signature="ambiguous hold at FIXNAME"
            )
        )
        key = next(iter(report.grouped()))
        stale_body = f"<!-- odp-signature: {key} -->\nsomething different"
        run = RecordingRun(issue_list=json.dumps([gh_issue(5, stale_body)]))

        sync_issues(report, repo=REPO, run=run)

        comment_calls = [call for call in run.calls if call[:2] == ["issue", "comment"]]
        assert len(comment_calls) == 1
        assert comment_calls[0][:3] == ["issue", "comment", "5"]
        assert "Still present in cycle 2026-09-03" in comment_calls[0][-1]

    def test_close_posts_no_longer_occurs_comment_then_closes(self):
        report = Report(
            cycle="2026-09-03",
            airports_with_text=0,
            drawn=0,
            findings=[],
            label_count=0,
        )
        stale_body = "<!-- odp-signature: gone -->\nold body"
        run = RecordingRun(issue_list=json.dumps([gh_issue(9, stale_body)]))

        sync_issues(report, repo=REPO, run=run)

        kinds = [call[:2] for call in run.calls]
        assert kinds == [["issue", "list"], ["issue", "comment"], ["issue", "close"]]
        assert "No longer occurs as of cycle 2026-09-03" in run.calls[1][-1]
        assert run.calls[2] == ["issue", "close", "9", "--repo", REPO]


def digest_issue(number, report):
    singles = {
        k: fs for k, fs in report.grouped().items() if len({f.airport for f in fs}) == 1
    }
    return gh_issue(
        number, render_digest_body(report.cycle, singles), title=DIGEST_TITLE
    )


class TestDigest:
    def test_single_airport_signature_goes_to_digest_not_its_own_issue(self):
        report = report_of(
            [
                *at_two_airports(kind=Kind.PARSE_FAILED, signature="shared failure"),
                make_finding(
                    kind=Kind.RUNWAY_MISSING,
                    signature="lonely failure",
                    airport="BOS",
                    verbatim_text="verbatim BOS text",
                ),
            ]
        )
        run = RecordingRun(create_number=42)

        summary = sync_issues(report, repo=REPO, run=run)

        titles = [c[c.index("--title") + 1] for c in run.calls if "--title" in c]
        assert titles == ["[odp] parse_failed: shared failure", DIGEST_TITLE]
        assert summary.created == [42]
        assert (summary.digest, summary.digest_number, summary.digest_sections) == (
            "created",
            42,
            1,
        )

    def test_migration_closes_old_issue_pointing_at_digest(self):
        report = report_of(
            [make_finding(kind=Kind.PARSE_FAILED, signature="lonely", airport="BOS")]
        )
        key = next(iter(report.grouped()))
        old = gh_issue(7, f"<!-- odp-signature: {key} -->\nold")
        run = RecordingRun(
            issue_list=json.dumps(
                [
                    old,
                    {**digest_issue(30, report), "body": "<!-- odp-digest -->\nstale"},
                ]
            )
        )

        summary = sync_issues(report, repo=REPO, run=run)

        assert summary.migrated == [7]
        assert summary.closed == []
        assert (summary.digest, summary.digest_number) == ("updated", 30)
        comment = next(c for c in run.calls if c[:3] == ["issue", "comment", "7"])
        assert comment[-1] == "Now tracked in the single-airport digest #30."
        assert ["issue", "close", "7", "--repo", REPO] in run.calls

    def test_digest_unchanged_when_body_matches(self):
        report = report_of([make_finding(signature="lonely")])
        run = RecordingRun(issue_list=json.dumps([digest_issue(30, report)]))

        summary = sync_issues(report, repo=REPO, run=run)

        assert summary.digest == "unchanged"
        assert [c[:2] for c in run.calls] == [["issue", "list"]]

    def test_digest_closes_when_no_single_airport_findings_remain(self):
        report = report_of(at_two_airports(kind=Kind.PARSE_FAILED, signature="shared"))
        key = next(iter(report.grouped()))
        shared = render_body(report.cycle, key, report.grouped()[key])
        stale_digest = gh_issue(30, "<!-- odp-digest -->\nold", title=DIGEST_TITLE)
        run = RecordingRun(issue_list=json.dumps([gh_issue(8, shared), stale_digest]))

        summary = sync_issues(report, repo=REPO, run=run)

        assert (summary.digest, summary.digest_number) == ("closed", 30)
        assert summary.unchanged == [8]
        assert ["issue", "close", "30", "--repo", REPO] in run.calls

    def test_oversized_digest_drops_verbatim_blocks_but_keeps_every_row(self):
        findings = [
            make_finding(
                signature=f"failure {chr(97 + i % 26)}{chr(97 + i // 26)}",
                airport=f"A{i:03d}",
                verbatim_text="x" * 5000,
            )
            for i in range(30)
        ]
        singles = {str(i): [f] for i, f in enumerate(findings)}

        body = render_digest_body("2026-09-03", singles)

        assert len(body) <= MAX_BODY_CHARS
        assert all(f"| A{i:03d} |" in body for i in range(30))
        assert "omitted" in body
        assert "```" in body

    def test_digest_leaves_out_trailing_sections_when_rows_alone_overflow(self):
        singles = {
            str(i): [make_finding(signature=f"failure {i}", detail="d" * 2000)]
            for i in range(50)
        }

        body = render_digest_body("2026-09-03", singles)

        assert len(body) <= MAX_BODY_CHARS
        assert "omitted" in body
        assert body.count("| Airport |") < 50


class TestRenderTitle:
    def test_format_uses_kind_and_normalized_signature(self):
        title = render_title(
            Kind.UNRESOLVED_REF, 'unresolved fix "ABCDE" on radial R-210'
        )
        assert title == '[odp] unresolved_ref: unresolved fix "id" on radial r-nnn'


class TestRenderBody:
    def test_contains_marker_cycle_count_and_table(self):
        finding = make_finding(airport="TPH", amendment="5", detail="no such fix")
        body = render_body("2026-09-03", "abc123", [finding])

        assert "<!-- odp-signature: abc123 -->" in body
        assert "2026-09-03" in body
        assert "| TPH | 5 | no such fix |" in body
        assert "```" in body
        assert finding.verbatim_text in body

    def test_caps_table_and_fenced_blocks_at_fifty_with_overflow_note(self):
        findings = [
            make_finding(airport=f"A{i:03d}", verbatim_text=f"text {i}")
            for i in range(52)
        ]
        body = render_body("2026-09-03", "key", findings)

        table_rows = [line for line in body.splitlines() if line.startswith("| A0")]
        assert len(table_rows) == 50
        assert "… and 2 more, see report.json in the release" in body
        assert body.count("```") == 100
        assert "A051" not in body


class TestMain:
    def test_dry_run_lists_but_makes_no_mutating_gh_calls(self, tmp_path, capsys):
        finding = make_finding(
            kind=Kind.PARSE_FAILED, signature="garbled text near line 12"
        )
        report = Report(
            cycle="2026-09-03",
            airports_with_text=1,
            drawn=0,
            findings=[finding],
            label_count=0,
        )
        report_path = tmp_path / "report.json"
        report_path.write_text(report.to_json())
        run = RecordingRun(issue_list="[]")

        exit_code = main(
            ["--report", str(report_path), "--repo", REPO, "--dry-run"], run=run
        )

        assert exit_code == 0
        mutating = {
            ("issue", "create"),
            ("issue", "edit"),
            ("issue", "comment"),
            ("issue", "close"),
            ("label", "create"),
        }
        assert not any(tuple(call[:2]) in mutating for call in run.calls)
        assert [call[:2] for call in run.calls] == [["issue", "list"]]
        assert "CREATE" in capsys.readouterr().out

    def test_without_dry_run_syncs_and_prints_summary_counts(self, tmp_path, capsys):
        report = report_of(
            at_two_airports(
                kind=Kind.PARSE_FAILED, signature="garbled text near line 12"
            )
        )
        report_path = tmp_path / "report.json"
        report_path.write_text(report.to_json())
        run = RecordingRun(issue_list="[]", create_number=42)

        exit_code = main(["--report", str(report_path), "--repo", REPO], run=run)

        assert exit_code == 0
        assert ["issue", "create"] in [call[:2] for call in run.calls]
        out = capsys.readouterr().out
        assert "created 1" in out
        assert "closed 0" in out
        assert "digest none (0 signatures)" in out
