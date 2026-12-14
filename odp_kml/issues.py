"""Sync a build `Report`'s findings to GitHub issues via the `gh` CLI.

One issue per signature, never per airport: `Report.grouped()` already
collapses findings that share a `signature_key` across airports and cycles,
so this module only has to reconcile that grouping against the currently
open `odp-finding` issues. Every managed issue's body carries a hidden
marker comment holding its signature key, which is how an issue is matched
back to a group on the next sync regardless of title or body edits.

A signature seen at a single airport does not get an issue of its own: all
of them share one digest issue, matched by its own hidden marker, with one
section per signature. A signature that reaches a second airport moves out
of the digest into an issue of its own.

All `gh` calls go through the injectable `run` callable so tests never shell
out to the real `gh` binary.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from .findings import Finding, Kind, Report, normalize_signature

MAX_TABLE_ROWS = 50
MAX_BODY_CHARS = 65_000
DIGEST_TITLE = "[odp] Single-airport findings"

_DIGEST_MARKER = "<!-- odp-digest -->"
_MARKER = re.compile(r"<!-- odp-signature: (\S+) -->")
_ISSUE_NUMBER = re.compile(r"/issues/(\d+)")


def _gh(args: list[str]) -> str:
    """Run `gh` with `args`, returning stdout. The default `run` for `sync_issues`."""
    return subprocess.run(
        ["gh", *args], check=True, capture_output=True, text=True
    ).stdout


@dataclasses.dataclass
class SyncSummary:
    """Issue numbers touched by one `sync_issues` call, grouped by outcome.

    `migrated` lists per-signature issues closed because their signature is
    now single-airport. `digest` is what happened to the single-airport
    digest issue: "created", "updated", "unchanged", "closed" or "none".
    """

    created: list[int | None]
    updated: list[int]
    unchanged: list[int]
    closed: list[int]
    migrated: list[int] = dataclasses.field(default_factory=list)
    digest: str = "none"
    digest_number: int | None = None
    digest_sections: int = 0


def render_title(kind: Kind, signature: str) -> str:
    """The issue title for a signature group: kind plus its normalized signature."""
    return f"[odp] {kind}: {normalize_signature(signature)}"


def render_body(cycle: str, key: str, findings: list[Finding]) -> str:
    """The issue body for a signature group: marker, summary, table, verbatim blocks.

    The table (and the fenced verbatim block following it) is capped at
    `MAX_TABLE_ROWS` airports, with a note about how many more were omitted.
    """
    listed = findings[:MAX_TABLE_ROWS]
    omitted = len(findings) - len(listed)
    lines = [
        f"<!-- odp-signature: {key} -->",
        "",
        f"Cycle {cycle}, {len(findings)} airports.",
        "",
        "| Airport | Amendment | Detail |",
        "| --- | --- | --- |",
        *(f"| {f.airport} | {f.amendment} | {f.detail} |" for f in listed),
    ]
    if omitted > 0:
        lines.append(f"… and {omitted} more, see report.json in the release")
    lines.append("")
    for finding in listed:
        lines += [f"### {finding.airport}", "```", finding.verbatim_text, "```", ""]
    return "\n".join(lines).rstrip() + "\n"


def _digest_section(findings: list[Finding], *, verbatim: bool) -> str:
    """One digest section: heading, table row(s), and optionally the verbatim blocks."""
    first = findings[0]
    lines = [
        f"### {first.kind}: {normalize_signature(first.signature)}",
        "",
        "| Airport | Amendment | Detail |",
        "| --- | --- | --- |",
        *(f"| {f.airport} | {f.amendment} | {f.detail} |" for f in findings),
        "",
    ]
    if verbatim:
        for finding in findings:
            lines += [f"{finding.airport}:", "```", finding.verbatim_text, "```", ""]
    return "\n".join(lines)


def render_digest_body(cycle: str, singles: dict[str, list[Finding]]) -> str:
    """The digest issue body: marker, summary, then one section per signature.

    Sections are ordered by kind and signature. When the body would pass
    `MAX_BODY_CHARS`, verbatim blocks are dropped from the sections that do
    not fit, and if the rows alone do not fit, trailing sections are left
    out; the body says so.
    """
    groups = sorted(
        singles.values(), key=lambda g: (g[0].kind, normalize_signature(g[0].signature))
    )
    header = f"{_DIGEST_MARKER}\n\nCycle {cycle}, {len(groups)} signatures at a single airport.\n\n"
    note = "Some verbatim text or signatures are omitted to fit GitHub's body limit; see report.json in the release.\n"
    budget = MAX_BODY_CHARS - len(header) - len(note)
    sections = []
    for group in groups:
        short = _digest_section(group, verbatim=False)
        if len(short) + 1 > budget:
            break
        sections.append(short)
        budget -= len(short) + 1
    omitted = len(sections) < len(groups)
    for i, group in enumerate(groups[: len(sections)]):
        full = _digest_section(group, verbatim=True)
        extra = len(full) - len(sections[i])
        if extra <= budget:
            sections[i] = full
            budget -= extra
        else:
            omitted = True
    body = header + "\n".join(sections)
    return (body + note if omitted else body).rstrip() + "\n"


@contextmanager
def _body_file(body: str):
    """Write `body` to a temp file and yield its path, since `gh` bodies contain
    newlines and quotes that don't survive as a shell argument."""
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as handle:
        handle.write(body)
        path = handle.name
    try:
        yield path
    finally:
        Path(path).unlink(missing_ok=True)


def _list_existing(
    run: Callable[[list[str]], str], repo: str
) -> tuple[dict[str, dict], dict | None]:
    """Open `odp-finding` issues: per-signature ones keyed by the signature
    marker in their body, and the digest issue (if any)."""
    raw = run(
        [
            "issue",
            "list",
            "--repo",
            repo,
            "--label",
            "odp-finding",
            "--state",
            "open",
            "--limit",
            "500",
            "--json",
            "number,title,body",
        ]
    )
    existing, digest = {}, None
    for issue in json.loads(raw):
        body = issue.get("body") or ""
        match = _MARKER.search(body)
        if match:
            existing[match.group(1)] = issue
        elif _DIGEST_MARKER in body and digest is None:
            digest = issue
    return existing, digest


def _ensure_labels(
    run: Callable[[list[str]], str], repo: str, kinds: set[Kind]
) -> None:
    """Create `odp-finding` and one `odp-<kind>` label per kind, idempotently."""
    for name in ("odp-finding", *(f"odp-{kind}" for kind in sorted(kinds))):
        run(["label", "create", name, "--repo", repo, "--force"])


def _parse_issue_number(output: str) -> int | None:
    """Extract the issue number from `gh issue create`'s URL output."""
    match = _ISSUE_NUMBER.search(output)
    return int(match.group(1)) if match else None


def _create_issue(
    run: Callable[[list[str]], str],
    repo: str,
    kind: Kind | None,
    title: str,
    body: str,
) -> int | None:
    """Create an issue labeled `odp-finding`, plus `odp-<kind>` when `kind` is given."""
    kind_labels = ["--label", f"odp-{kind}"] if kind else []
    with _body_file(body) as path:
        output = run(
            [
                "issue",
                "create",
                "--repo",
                repo,
                "--title",
                title,
                "--label",
                "odp-finding",
                *kind_labels,
                "--body-file",
                path,
            ]
        )
    return _parse_issue_number(output)


def _update_issue(
    run: Callable[[list[str]], str],
    repo: str,
    number: int,
    body: str,
    cycle: str,
    count: int,
) -> None:
    with _body_file(body) as path:
        run(["issue", "edit", str(number), "--repo", repo, "--body-file", path])
    run(
        [
            "issue",
            "comment",
            str(number),
            "--repo",
            repo,
            "--body",
            f"Still present in cycle {cycle} ({count} airports).",
        ]
    )


def _close_issue(
    run: Callable[[list[str]], str], repo: str, number: int, reason: str
) -> None:
    run(
        [
            "issue",
            "comment",
            str(number),
            "--repo",
            repo,
            "--body",
            reason,
        ]
    )
    run(["issue", "close", str(number), "--repo", repo])


def _airport_count(findings: list[Finding]) -> int:
    return len({finding.airport for finding in findings})


@dataclasses.dataclass
class _Plan:
    """What a sync has to do, classified from a report and the open issues.

    `to_create`, `to_update`, `unchanged` and `to_close` concern per-signature
    issues for signatures at 2+ airports (`to_close`: signatures that no
    longer occur at all). `to_migrate` holds open per-signature issues whose
    signature is now single-airport and so lives in the digest. `singles`
    are the single-airport groups and `digest` the open digest issue.
    """

    to_create: dict[str, list[Finding]]
    to_update: dict[str, tuple[dict, list[Finding]]]
    unchanged: dict[str, dict]
    to_close: dict[str, dict]
    to_migrate: dict[str, dict]
    singles: dict[str, list[Finding]]
    digest: dict | None


def _plan(report: Report, existing: dict[str, dict], digest: dict | None) -> _Plan:
    groups = report.grouped()
    multi = {k: fs for k, fs in groups.items() if _airport_count(fs) > 1}
    singles = {k: fs for k, fs in groups.items() if k not in multi}
    plan = _Plan({}, {}, {}, {}, {}, singles, digest)
    for key, findings in multi.items():
        issue = existing.get(key)
        if issue is None:
            plan.to_create[key] = findings
        elif (issue.get("body") or "").strip() != render_body(
            report.cycle, key, findings
        ).strip():
            plan.to_update[key] = (issue, findings)
        else:
            plan.unchanged[key] = issue
    for key, issue in existing.items():
        if key in singles:
            plan.to_migrate[key] = issue
        elif key not in multi:
            plan.to_close[key] = issue
    return plan


def _digest_is_current(report: Report, plan: _Plan) -> bool:
    body = render_digest_body(report.cycle, plan.singles)
    return (plan.digest.get("body") or "").strip() == body.strip()


def _sync_digest(
    run: Callable[[list[str]], str], repo: str, report: Report, plan: _Plan
) -> tuple[str, int | None]:
    """Create, rewrite or close the digest issue; returns its outcome and number."""
    digest = plan.digest
    if not plan.singles:
        if digest is None:
            return "none", None
        reason = f"No single-airport findings as of cycle {report.cycle}."
        _close_issue(run, repo, digest["number"], reason)
        return "closed", digest["number"]
    body = render_digest_body(report.cycle, plan.singles)
    if digest is None:
        _ensure_labels(run, repo, set())
        return "created", _create_issue(run, repo, None, DIGEST_TITLE, body)
    if _digest_is_current(report, plan):
        return "unchanged", digest["number"]
    with _body_file(body) as path:
        run(
            [
                "issue",
                "edit",
                str(digest["number"]),
                "--repo",
                repo,
                "--body-file",
                path,
            ]
        )
    return "updated", digest["number"]


def _migrated_reason(digest_number: int | None) -> str:
    where = f"#{digest_number}" if digest_number else "(see issues labeled odp-finding)"
    return f"Now tracked in the single-airport digest {where}."


def sync_issues(
    report: Report, *, repo: str, run: Callable[[list[str]], str] = _gh
) -> SyncSummary:
    """Reconcile `report`'s findings against open `odp-finding` issues in `repo`.

    A signature at 2+ airports gets its own issue: created when none is open,
    edited and commented on when the body has drifted, left alone when it is
    identical. All single-airport signatures share one digest issue, created
    or rewritten as needed and closed when none remain; an open per-signature
    issue whose signature is now single-airport is closed with a pointer to
    the digest. An open issue whose signature no longer occurs in the report
    is commented on and closed.
    """
    existing, digest = _list_existing(run, repo)
    plan = _plan(report, existing, digest)

    if plan.to_create:
        kinds = {findings[0].kind for findings in plan.to_create.values()}
        _ensure_labels(run, repo, kinds)

    summary = SyncSummary(created=[], updated=[], unchanged=[], closed=[])
    for key, findings in plan.to_create.items():
        kind = findings[0].kind
        title = render_title(kind, findings[0].signature)
        body = render_body(report.cycle, key, findings)
        summary.created.append(_create_issue(run, repo, kind, title, body))

    for key, (issue, findings) in plan.to_update.items():
        body = render_body(report.cycle, key, findings)
        _update_issue(run, repo, issue["number"], body, report.cycle, len(findings))
        summary.updated.append(issue["number"])

    summary.unchanged = [issue["number"] for issue in plan.unchanged.values()]

    summary.digest, summary.digest_number = _sync_digest(run, repo, report, plan)
    summary.digest_sections = len(plan.singles)

    for issue in plan.to_migrate.values():
        _close_issue(
            run, repo, issue["number"], _migrated_reason(summary.digest_number)
        )
        summary.migrated.append(issue["number"])

    for issue in plan.to_close.values():
        reason = f"No longer occurs as of cycle {report.cycle}."
        _close_issue(run, repo, issue["number"], reason)
        summary.closed.append(issue["number"])

    return summary


def describe_plan(
    report: Report, *, repo: str, run: Callable[[list[str]], str]
) -> list[str]:
    """Preview what `sync_issues` would do, without creating, editing,
    commenting on, or closing any issue (it still lists open issues to
    compare against, via `run`)."""
    existing, digest = _list_existing(run, repo)
    plan = _plan(report, existing, digest)

    lines = []
    for findings in plan.to_create.values():
        title = render_title(findings[0].kind, findings[0].signature)
        lines.append(f"CREATE: {title} ({_airport_count(findings)} airports)")
    for issue, findings in plan.to_update.values():
        title = render_title(findings[0].kind, findings[0].signature)
        lines.append(
            f"UPDATE #{issue['number']}: {title} ({_airport_count(findings)} airports)"
        )
    for issue in plan.unchanged.values():
        lines.append(f"UNCHANGED #{issue['number']}")
    sections = f"{len(plan.singles)} signatures"
    if plan.singles and digest is None:
        lines.append(f"CREATE DIGEST: {DIGEST_TITLE} ({sections})")
    elif plan.singles and _digest_is_current(report, plan):
        lines.append(f"UNCHANGED DIGEST #{digest['number']}")
    elif plan.singles:
        lines.append(f"UPDATE DIGEST #{digest['number']}: {DIGEST_TITLE} ({sections})")
    elif digest is not None:
        lines.append(f"CLOSE DIGEST #{digest['number']}: {DIGEST_TITLE}")
    for issue in plan.to_migrate.values():
        lines.append(f"CLOSE #{issue['number']} (to digest): {issue.get('title', '')}")
    for issue in plan.to_close.values():
        lines.append(f"CLOSE #{issue['number']}: {issue.get('title', '')}")
    return lines


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync a build report's findings to GitHub issues via `gh`."
    )
    parser.add_argument(
        "--report", required=True, help="Path to a report.json written by write_report."
    )
    parser.add_argument("--repo", required=True, help="Target repo, as OWNER/REPO.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the would-be create/update/close decisions without "
        "creating, editing, commenting on, or closing any issue.",
    )
    return parser.parse_args(argv)


def main(argv: list[str], *, run: Callable[[list[str]], str] = _gh) -> int:
    """CLI entry point: `python -m odp_kml.issues --report report.json --repo OWNER/REPO`."""
    args = _parse_args(argv)
    report = Report.from_json(Path(args.report).read_text())

    if args.dry_run:
        for line in describe_plan(report, repo=args.repo, run=run):
            print(line)
        return 0

    summary = sync_issues(report, repo=args.repo, run=run)
    print(
        f"created {len(summary.created)}, updated {len(summary.updated)}, "
        f"unchanged {len(summary.unchanged)}, closed {len(summary.closed)}, "
        f"migrated to digest {len(summary.migrated)}; "
        f"digest {summary.digest} ({summary.digest_sections} signatures)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
