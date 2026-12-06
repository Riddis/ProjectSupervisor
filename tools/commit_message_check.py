"""Holds a commit's subject and body to the same rule `tests/test_project_references.py` already holds the rest
of this repository to: no pointer into a record that lives only in the history of the project that commissions
this framework's development (a run folder named by a task id, a release record's path, a design document's bare
name, a review-finding id, and the guard's other shapes alike). The shapes themselves are imported from that
module, never redefined here -- one definition, two enforcement sites, so widening a shape there widens what a
commit message is held to as well, with nothing here to fall out of step.

    python tools/commit_message_check.py <message-file>              # git's own commit-msg hook argument
    python tools/commit_message_check.py --range <rev-range>          # every commit of a pull request's range

Exit 0 and nothing printed when every checked message is clean. Exit 1 and one line per refusal, each naming the
shape, the commit (for --range) and the line: "<sha> line <n>: <shape>: <matched text> -- <line text>".
`tests/test_commit_message_check.py` calls `scan_message()` directly over invented sample messages, the way
`tests/test_catalog.py` loads `tools/catalog_check.py` -- one mechanism, two front doors."""
from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# The guard's own shapes (tests/test_project_references.py) -- imported, not reimplemented. A shape widened or
# narrowed there changes what this check refuses the next time it runs, with no second list to keep in step.
from tests.test_project_references import (  # noqa: E402
    ATTRIBUTION, BARE_FINDING_CODE, DATE_RECORD, DECISION_ID, DESIGN_SECTION, DOC_NAME_BARE, DOC_PHRASE, FINDING_ID,
    FINDING_NUMBER, INBOX_ISSUE_ID, MD_TOKEN, NAMED_REVIEW, PERSONAL_CONTACT, PLAN_SECTION, PROJECT_NAME_PHRASE,
    PROPER_POSSESSIVE, RECORD_OWNER, RECORD_PATH, RELEASE_FINDING_CODE, STEP_PHASE_PLAN, TASK_ID, WORKSTATION_PATH,
    ALLOWED_ATTRIBUTION_SUBJECTS, ALLOWED_DECISION_IDS, ALLOWED_DOC_NAME_STEMS, ALLOWED_INBOX_ISSUE_IDS,
    ALLOWED_MD_PLACEHOLDERS, ALLOWED_PROPER_POSSESSIVES, ALLOWED_RECORD_OWNERS, ALLOWED_RECORD_PATHS,
    ALLOWED_RUNTIME_MD_NAMES, TRACKED_BASENAMES, TRACKED_STEMS,
    _is_allowed_finding_id, _is_allowed_task_id,
)


@dataclass(frozen=True)
class Violation:
    shape: str
    line_no: int
    line_text: str
    matched: str

    def __str__(self) -> str:
        return f"line {self.line_no}: {self.shape}: {self.matched!r} -- {self.line_text.strip()!r}"


# Each per-line shape, paired with the label a refusal names it by and the allow-list (if any) a match is checked
# against before it counts as a hit. The label and the allow-list check mirror `tests/test_project_references.py`'s
# own `_scan` exactly, so a message held here and a file held there are held by the same words for the same reason.
def _per_line_hits(line: str) -> list[tuple[str, str]]:
    hits: list[tuple[str, str]] = []
    for m in TASK_ID.finditer(line):
        if not _is_allowed_task_id(m.group(0)):
            hits.append(("task id", m.group(0)))
    for m in DECISION_ID.finditer(line):
        if m.group(0) not in ALLOWED_DECISION_IDS:
            hits.append(("decision id", m.group(0)))
    for m in INBOX_ISSUE_ID.finditer(line):
        if m.group(0) not in ALLOWED_INBOX_ISSUE_IDS:
            hits.append(("inbox/issue id", m.group(0)))
    for m in RECORD_PATH.finditer(line):
        if m.group(1) not in ALLOWED_RECORD_PATHS:
            hits.append(("a record's path", m.group(0)))
    for m in FINDING_ID.finditer(line):
        if not _is_allowed_finding_id(m.group(0)):
            hits.append(("review-finding id", m.group(0)))
    for m in BARE_FINDING_CODE.finditer(line):
        hits.append(("a bare review-finding code", m.group(0)))
    allowed_sections = [m.span() for m in PLAN_SECTION.finditer(line)]
    for m in DESIGN_SECTION.finditer(line):
        if any(a <= m.start() and m.end() <= b for a, b in allowed_sections):
            continue
        hits.append(("a design-section citation", m.group(0)))
    for m in DOC_PHRASE.finditer(line):
        hits.append(("a document named in prose", m.group(0)))
    for m in NAMED_REVIEW.finditer(line):
        hits.append(("a phrase naming a review", m.group(0)))
    for m in STEP_PHASE_PLAN.finditer(line):
        hits.append(("a numbered step or phase of a project-only plan", m.group(0)))
    for m in DOC_NAME_BARE.finditer(line):
        token = m.group(1) or m.group(2)
        if token.upper() not in TRACKED_STEMS and token.upper() not in ALLOWED_DOC_NAME_STEMS:
            hits.append(("a document named with no file suffix", token))
    for m in PROJECT_NAME_PHRASE.finditer(line):
        word = m.group(1).split()[0]
        if word not in ALLOWED_PROPER_POSSESSIVES:
            hits.append(("the project named in prose", m.group(1)))
    for m in WORKSTATION_PATH.finditer(line):
        hits.append(("a workstation's own path", m.group(0)))
    for m in PERSONAL_CONTACT.finditer(line):
        hits.append(("a personal address", m.group(1)))
    for m in MD_TOKEN.finditer(line):
        name = m.group(0).rsplit("/", 1)[-1]
        if (name not in TRACKED_BASENAMES and name not in ALLOWED_RUNTIME_MD_NAMES
                and name not in ALLOWED_MD_PLACEHOLDERS):
            hits.append(("a document this repository does not track", m.group(0)))
    for m in RECORD_OWNER.finditer(line):
        owner = m.group(1)
        if owner.lower() not in ALLOWED_RECORD_OWNERS and not FINDING_NUMBER.match(owner):
            hits.append((f"a record owned by {owner!r}", owner))
    for m in PROPER_POSSESSIVE.finditer(line):
        if m.group(1) not in ALLOWED_PROPER_POSSESSIVES:
            hits.append(("a name in the possessive", m.group(1)))
    for m in ATTRIBUTION.finditer(line):
        if m.group(1).lower() not in ALLOWED_ATTRIBUTION_SUBJECTS:
            hits.append((f"{m.group(1)!r} credited with a judgement", m.group(1)))
    return hits


def scan_message(subject: str, body: str) -> list[Violation]:
    """Every shape the guard holds elsewhere, applied to one commit message: `subject` is the first line, `body`
    is everything after the blank line that separates it (git's own convention). Returns one `Violation` per hit,
    in the order the message reads; an empty list is a clean message."""
    text = subject + ("\n\n" + body if body else "")
    violations: list[Violation] = []
    for m in DATE_RECORD.finditer(text):
        no = text.count("\n", 0, m.start()) + 1
        line_text = text.splitlines()[no - 1]
        violations.append(Violation("a project-only record dated", no, line_text, m.group(0).replace("\n", " ")))
    for m in RELEASE_FINDING_CODE.finditer(text):
        code = m.group("code1") or m.group("code2")
        no = text.count("\n", 0, m.start()) + 1
        line_text = text.splitlines()[no - 1]
        violations.append(Violation("a finding code pinned to a release", no, line_text, code))
    lines = text.splitlines()
    for no, line in enumerate(lines, 1):
        for shape, matched in _per_line_hits(line):
            violations.append(Violation(shape, no, line, matched))
    return violations


def _split_message(raw: str) -> tuple[str, str]:
    kept = [ln for ln in raw.splitlines() if not ln.startswith("#")]
    while kept and not kept[0].strip():
        kept.pop(0)
    while kept and not kept[-1].strip():
        kept.pop()
    if not kept:
        return "", ""
    subject = kept[0]
    rest = kept[1:]
    while rest and not rest[0].strip():
        rest.pop(0)
    return subject, "\n".join(rest)


def _commit_shas(rev_range: str, cwd: Path) -> list[str]:
    out = subprocess.run(["git", "-C", str(cwd), "log", "--format=%H", rev_range],
                         capture_output=True, text=True, check=True)
    return [line for line in out.stdout.splitlines() if line]


def _commit_message(sha: str, cwd: Path) -> str:
    out = subprocess.run(["git", "-C", str(cwd), "log", "-1", "--format=%B", sha],
                         capture_output=True, text=True, check=True)
    return out.stdout


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("message_file", nargs="?", help="git's own commit-msg hook argument")
    group.add_argument("--range", dest="rev_range", help="a rev range, checked commit by commit")
    parser.add_argument("--root", default=str(ROOT), help="the repository to read commits from (--range only)")
    args = parser.parse_args(argv)

    had_violations = False
    if args.rev_range:
        cwd = Path(args.root)
        for sha in _commit_shas(args.rev_range, cwd):
            subject, body = _split_message(_commit_message(sha, cwd))
            for v in scan_message(subject, body):
                had_violations = True
                print(f"{sha[:12]} {v}")
    else:
        raw = Path(args.message_file).read_text(encoding="utf-8")
        subject, body = _split_message(raw)
        for v in scan_message(subject, body):
            had_violations = True
            print(str(v))

    return 1 if had_violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
