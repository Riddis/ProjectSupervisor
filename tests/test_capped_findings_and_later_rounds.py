"""A revision or diagnosis brief that quotes a failure's own evidence must never cut inside the findings
list it quotes: every blocking finding stays whole and the review report's own path stays named, however
much other text the cap would otherwise have room for — and must still never grow without an outer bound,
which is a second, larger ceiling that drops non-blocking detail first and says in the text what it removed.
The same rule holds wherever that evidence is capped
(a revision brief, a diagnosis brief, a diagnosis correction turn). A later review round also carries its own
instruction to confirm the earlier round's findings before raising a new one, and a reviewed text artifact
above the snapshot cap still gets a delta against the previous round instead of none at all.

Every example below is synthetic: no project name, task id, review-finding id or path from any project that
uses this framework."""
import os
import sys
from pathlib import Path

import pytest

from supervisor import escalation, jobs as jobs_mod, packets, review, tasks
from supervisor.adapters import REGISTRY, python as pyad
from supervisor.adapters.base import Result
from supervisor.loop import Supervisor
from tests.conftest import make_task

FAKE_REVIEW = str(Path(__file__).resolve().parent / "fixtures" / "fake_review.py")


class FakeReviewClaude(REGISTRY["claude_cli"].__class__):
    name = "claude_cli"

    def command(self, spec):
        argv = super().command(spec)
        return [sys.executable, FAKE_REVIEW, "--fake-role", spec.get("role", "")] + argv[1:]


@pytest.fixture(autouse=True)
def fake_claude(monkeypatch):
    monkeypatch.setitem(REGISTRY, "claude_cli", FakeReviewClaude())
    yield
    for k in [k for k in os.environ if k.startswith("FAKE_REVIEW_VERDICT")]:
        os.environ.pop(k, None)


@pyad.job("capped_findings_write_artifact")
def _write_artifact(root, run_dir, name="out.txt", content="x", **_):
    (root / name).write_text(content)
    return {"status": "COMPLETE", "artifacts": [name], "notes": "wrote " + name}


def _review_task(layout, tid, reviewer=("code_review",)):
    make_task(layout, tid, reviewer=reviewer)
    def fn(doc):
        doc["job"] = {"adapter": "python", "fn": "capped_findings_write_artifact", "params": {"name": f"{tid}.txt"}}
        doc["artifacts"] = [f"{tid}.txt"]
    tasks._update(layout, tid, fn)


def _big_findings(n, blocking_from=0, blocking_to=None, label=""):
    """`n` findings, each long enough that a handful of them alone exceeds packets.DETAIL_CAP; findings from
    index `blocking_from` (inclusive) to `blocking_to` (exclusive, default `n`) are blocking, the rest advisory.
    `label`, when given, makes the message text distinct from another call with a different label and the same
    index — needed wherever two reviewers' findings end up in the same text and a test checks one reviewer's
    finding is present by substring: identical text at the same index would let the OTHER reviewer's surviving
    copy mask this one having been dropped."""
    blocking_to = n if blocking_to is None else blocking_to
    pad = "x" * 300
    tag = f"{label} " if label else ""
    return [{"category": "correctness", "blocking": blocking_from <= i < blocking_to,
            "message": f"{tag}finding {i} needs fixing: {pad}", "evidence": f"module_{i}.py:{i}"} for i in range(n)]


# ---------------------------------------------------------------------- packets.cap_detail, unit-level

def test_cap_detail_leaves_short_text_untouched():
    text = "a short failure detail, well under the cap"
    assert packets.cap_detail(text) == text


def test_cap_detail_never_cuts_a_blocking_line_and_always_keeps_the_report_line():
    findings = _big_findings(20, blocking_from=0, blocking_to=6)       # 6 blocking, 14 advisory
    lines = [f"{'BLOCKING' if f['blocking'] else 'advisory'} [{f['category']}] id{i}: {f['message']} ({f['evidence']})"
            for i, f in enumerate(findings)]
    lines.append("report: runs/some-task/some-task.a1.r1/review_report.json")
    # The role header sits on its own line, as review._findings_block's caller now joins it — never prepended
    # to the first finding's own line, which would otherwise hide that line's BLOCKING/advisory marker behind
    # the role prefix and make cap_detail read it as droppable.
    detail = "role (REVISE):\n" + "\n".join(lines)
    assert len(detail) > packets.DETAIL_CAP, "the fixture must actually exceed the cap to exercise it"

    capped = packets.cap_detail(detail)
    capped_lines = set(capped.splitlines())

    for i, f in enumerate(findings):
        if f["blocking"]:
            assert f"id{i}: {f['message']}" in capped, f"blocking finding {i} must stay whole"
    assert "runs/some-task/some-task.a1.r1/review_report.json" in capped
    # every kept line is one of the original lines in full (or the header) - nothing is ever a partial prefix.
    # The one line that is not from the input is the note saying what was left out, and it comes last.
    note = capped.splitlines()[-1]
    assert note.startswith("... (") and "left out" in note
    for line in capped_lines - {note}:
        assert line == "" or line in lines or line == "role (REVISE):"


def test_cap_detail_keeps_every_blocking_finding_even_when_blocking_alone_exceeds_the_cap():
    findings = _big_findings(20, blocking_from=0, blocking_to=20)      # all 20 blocking
    lines = [f"BLOCKING [correctness] id{i}: {f['message']} ({f['evidence']})" for i, f in enumerate(findings)]
    detail = "role (REVISE): " + "\n".join(lines)
    assert len(detail) > packets.DETAIL_CAP

    capped = packets.cap_detail(detail)
    assert len(capped) > packets.DETAIL_CAP, "`cap` is a floor for blocking content, never where it is cut"
    # ... but not a licence to grow without limit: the ceiling below is the bound, and this much blocking
    # content is well inside it, so every finding is still here whole.
    assert len(capped) <= packets.DETAIL_HARD_CAP
    for i in range(20):
        assert f"id{i}:" in capped


# ------------------------------------------- the absolute ceiling, and what the text says when it bites

def _blocking_detail(n, report="report: runs/some-task/some-task.a1.r1/review_report.json"):
    """`n` blocking finding lines behind a role header on its own line, ending with a report line — the shape
    review.py's own combine writes, with every line in the class cap_detail must never silently drop."""
    findings = _big_findings(n, blocking_from=0, blocking_to=n)
    lines = [f"BLOCKING [correctness] id{i}: {f['message']} ({f['evidence']})" for i, f in enumerate(findings)]
    return "role (REVISE):\n" + "\n".join(lines + [report])


def test_cap_detail_never_returns_more_than_the_hard_ceiling_however_much_blocking_content_arrives():
    """The bound the cap exists for. `cap` bounds only the droppable class, so blocking content alone used to
    set the brief's size: findings count times message/evidence length times failing-reviewer count, none of
    which the result contract limits, and the same string is then embedded again by each diagnosis render. A
    brief has to have an outer bound; what the bound may drop (non-blocking detail first, then the tail of the
    blocking list, with a note either way) is a separate question from whether one exists."""
    detail = _blocking_detail(200)                                    # ~200 blocking findings, far over any cap
    assert len(detail) > 10 * packets.DETAIL_CAP, "the fixture must dwarf the cap to exercise the ceiling"

    capped = packets.cap_detail(detail)
    assert len(capped) <= packets.DETAIL_HARD_CAP, "a brief's quoted failure must have an outer bound"
    # It degrades the way the snapshot cap already does: it says it dropped something, how much, and where the
    # whole thing can still be read.
    assert "left out" in capped
    assert "runs/some-task/some-task.a1.r1/review_report.json" in capped
    # And it still spends the whole budget on blocking findings before it stops - not a prefix of one.
    for line in capped.splitlines():
        assert not line.startswith("BLOCKING") or line in detail.splitlines()
    assert "id0:" in capped and "id1:" in capped


def test_the_ceiling_note_itself_names_the_report_not_only_the_surviving_report_line():
    """The report path is the one thing that makes a dropped finding recoverable. Its own line usually does
    survive the ceiling — admission is per line and greedy, so that short line still fits in the slack left
    after a long finding was turned away — but "usually" is not a guarantee a reader can rely on, and it is
    not one at all for a `detail` whose report line is itself over-long. So the note carries the path too,
    independently of whether the line it came from was kept."""
    detail = _blocking_detail(200)
    capped = packets.cap_detail(detail)
    [note] = [ln for ln in capped.splitlines() if ln.startswith("... (")]
    assert "left out" in note
    assert "runs/some-task/some-task.a1.r1/review_report.json" in note


def test_cap_detail_shortens_one_over_long_blocking_line_instead_of_dropping_it():
    """A single blocking finding can be longer than the whole ceiling on its own (nothing limits one finding's
    message or evidence). Dropping it would lose the one line that must never be lost, and keeping it would
    break the bound — so it is shortened in place, with the marker that says so."""
    detail = ("role (REVISE):\n"
              f"BLOCKING [correctness] id0: {'y' * 50_000}\n"
              "report: runs/some-task/some-task.a1.r1/review_report.json")

    capped = packets.cap_detail(detail)
    assert len(capped) <= packets.DETAIL_HARD_CAP
    assert "BLOCKING [correctness] id0: yyy" in capped, "the finding must still be here, by its own opening"
    assert packets.MANDATORY_LINE_TRUNCATION.strip() in capped, "and must say it was shortened"
    assert "runs/some-task/some-task.a1.r1/review_report.json" in capped


def test_an_owner_marked_line_is_mandatory_too_and_every_line_of_a_note_can_carry_the_marker():
    """The third mandatory marker: a human's own instruction, which a brief exists to carry out as much as it
    exists to fix a blocking finding. Each line of a multi-line note carries the marker on its own, because the
    mandatory test reads one line at a time — so the second paragraph of a long note is not the droppable part
    of it. An owner's own over-long line is wrapped across several marked lines rather than cut, since it is
    read once and acted on, with no report path to point the worker back at what a cut would have lost."""
    tail = "and keep the old one. " * 300
    note = packets.mark_owner_note("first, rename the output\n\nsecond, " + tail)
    detail = "\n".join([note] + [f"filler {i}: {'z' * 200}" for i in range(60)])
    assert len(detail) > packets.DETAIL_CAP

    capped = packets.cap_detail(detail)
    assert len(capped) <= packets.DETAIL_HARD_CAP
    assert "first, rename the output" in capped
    assert "second, and keep the old one." in capped, "the note's long line survives as the mandatory class"
    reconstructed = capped.replace("\nowner: ", "")
    assert tail.strip() in reconstructed, "the whole over-long line survives once the wrap's own markers are undone"
    assert packets.MANDATORY_LINE_TRUNCATION.strip() not in capped, "an owner line is wrapped, not shortened"
    assert "filler 59" not in capped, "and it is the droppable class that paid for it"


def test_cap_detail_says_how_many_lines_it_left_out_on_plain_text_with_no_findings_at_all():
    """The other call shape: a verification or infra failure, no markers anywhere, no report line to soften
    it. This is the case that was exactly as silently lossy as a bare slice - the text came back short with
    nothing in it to say so, so a reader could not tell anything had been removed."""
    lines = [f"line {i}: {'z' * 200}" for i in range(100)]
    detail = "\n".join(lines)
    assert len(detail) > packets.DETAIL_CAP

    capped = packets.cap_detail(detail)
    kept = [ln for ln in capped.splitlines() if ln in lines]
    assert 0 < len(kept) < len(lines), "the fixture must actually lose lines"
    assert f"{len(lines) - len(kept)} line(s) left out" in capped, "the note must name how many went"
    assert len(capped) <= packets.DETAIL_HARD_CAP


def test_the_ceiling_holds_against_an_over_long_report_path_too():
    """The note quotes agent-authored text (the report path as recorded), so the note itself needs a bound or
    it reintroduces the one it is reporting on."""
    detail = _blocking_detail(200, report="report: " + "p" * 5_000)
    capped = packets.cap_detail(detail)
    assert len(capped) <= packets.DETAIL_HARD_CAP


def test_every_render_of_a_quoted_failure_is_bounded_by_the_ceiling(layout):
    """The three sites that quote the same failure: the revision brief and the two diagnosis renders. Each one
    embeds the text again, so the ceiling has to hold at each - measured as how much longer the render gets
    when the quoted failure goes from one line to far past any cap."""
    from supervisor import diagnosis
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    prior = packets.delivery_brief(layout, task)
    plan = {"reason": "r", "operations": [], "refusals": []}
    small, huge = "one short line of failure detail", _blocking_detail(200)

    renders = {
        "revision_brief": lambda d: packets.revision_brief(task, prior, "review", d),
        "diagnosis.brief": lambda d: diagnosis.brief(layout, task, "senior_pm", "manager", "review", d, None),
        "_correction_brief": lambda d: diagnosis._correction_brief(layout, task, "senior_pm", "review", d, plan),
    }
    for name, render in renders.items():
        grew = len(render(huge)) - len(render(small))
        assert grew <= packets.DETAIL_HARD_CAP, f"{name} grows without bound with the quoted failure"


# ---------------------------------------------------------------------- the revision brief, end to end

def test_a_revision_brief_from_an_oversized_review_keeps_every_blocking_finding_and_names_the_report(layout, monkeypatch):
    """The regression this task exists to close: a review with more blocking findings than the old 4,000
    character cap allowed used to lose some of them out of the next revision brief entirely, silently — and
    the lost ones came back in the next round with nothing in the brief to say they had ever been raised
    before. The fix carries every one of them whole, plus the report's own path, however much of the rest it
    has to leave out."""
    _review_task(layout, "T")
    sup = Supervisor(layout, sleep_s=0)
    sup.once()
    digest = tasks.load(layout, "T").delivery.digest
    run_dir = layout.runs / "T" / "T.a2"
    run_dir.mkdir(parents=True, exist_ok=True)
    jobs_mod.prepare(layout, "T", "T.a2", "claude_cli", {"kind": "review", "run_dir": str(run_dir)},
                     review_role="code_review", review_digest=digest)
    jobs_mod.set_phase(layout, "T.a2", "RUNNING")
    rec = jobs_mod.read(layout, "T.a2")

    findings = _big_findings(14, blocking_from=0, blocking_to=5)       # 5 blocking, 9 advisory
    captured = {}
    real_dispatch_revision = escalation.dispatch_revision

    def spy(supervisor, task, source, detail, senior, event=None):
        captured["detail"] = detail
        return real_dispatch_revision(supervisor, task, source, detail, senior, event=event)
    monkeypatch.setattr(escalation, "dispatch_revision", spy)

    review.ingest(sup, rec, Result(status="COMPLETE", raw={
        "verdict": "REVISE", "summary": "s", "findings": findings}))

    assert "detail" in captured, "a REVISE with blocking findings must trigger a revision"
    assert len(captured["detail"]) > packets.DETAIL_CAP, "the fixture must actually exceed the old cap"
    [r] = tasks.load(layout, "T").delivery.reviews
    for i, f in enumerate(findings):
        if f["blocking"]:
            assert f["message"] in captured["detail"], f"blocking finding {i} must reach dispatch_revision whole"
    assert r.report in captured["detail"], "the review report's own path must be named"

    task = tasks.load(layout, "T")
    brief = packets.revision_brief(task, packets.delivery_brief(layout, task), "review", captured["detail"])
    for i, f in enumerate(findings):
        if f["blocking"]:
            assert f["message"] in brief, f"blocking finding {i} must survive into the actual brief text"
    assert r.report in brief


def test_two_required_reviewers_both_keep_every_blocking_finding_in_the_combined_detail(layout, monkeypatch):
    """A round with more than one required reviewer (a supported configuration) joins one `_findings_block` per
    failing role behind its own header. Before the fix, that header sat on the SAME line as the role's first
    finding, hiding the BLOCKING/advisory marker cap_detail looks for behind the role prefix — so whichever
    reviewer's block came first in the join could consume the whole budget and silently drop the SECOND
    reviewer's first blocking finding. Two reviewers, both REVISE, each with blocking findings alone long enough
    to leave nothing of the cap for the other — both sets must still reach the revision whole."""
    _review_task(layout, "T", reviewer=("code_review", "chief_architect"))
    sup = Supervisor(layout, sleep_s=0)
    sup.once()
    digest = tasks.load(layout, "T").delivery.digest

    def _prepare(role, attempt):
        run_dir = layout.runs / "T" / f"T.{attempt}"
        run_dir.mkdir(parents=True, exist_ok=True)
        jobs_mod.prepare(layout, "T", f"T.{attempt}", "claude_cli", {"kind": "review", "run_dir": str(run_dir)},
                         review_role=role, review_digest=digest)
        jobs_mod.set_phase(layout, f"T.{attempt}", "RUNNING")
        return jobs_mod.read(layout, f"T.{attempt}")

    rec_code = _prepare("code_review", "a2")
    rec_arch = _prepare("chief_architect", "a3")
    # 14 findings each (the same size the single-reviewer regression uses): one reviewer's block alone already
    # exceeds DETAIL_CAP, so the second reviewer's header-merged first line is guaranteed to land past budget —
    # the case where a dropped finding is guaranteed rather than merely possible.
    findings_code = _big_findings(14, blocking_from=0, blocking_to=5, label="codeside")
    findings_arch = _big_findings(14, blocking_from=0, blocking_to=5, label="archside")

    captured = {}
    real_dispatch_revision = escalation.dispatch_revision

    def spy(supervisor, task, source, detail, senior, event=None):
        captured["detail"] = detail
        return real_dispatch_revision(supervisor, task, source, detail, senior, event=event)
    monkeypatch.setattr(escalation, "dispatch_revision", spy)

    # The first reviewer's verdict alone never completes the round (both roles are required).
    review.ingest(sup, rec_code, Result(status="COMPLETE", raw={
        "verdict": "REVISE", "summary": "s", "findings": findings_code}))
    assert "detail" not in captured, "one of two required reviewers must not yet trigger a revision"
    review.ingest(sup, rec_arch, Result(status="COMPLETE", raw={
        "verdict": "REVISE", "summary": "s", "findings": findings_arch}))

    assert "detail" in captured, "both required reviewers reporting REVISE must trigger one combined revision"
    assert len(captured["detail"]) > packets.DETAIL_CAP, "the fixture must actually exceed the cap to exercise it"
    for i, f in enumerate(findings_code):
        if f["blocking"]:
            assert f["message"] in captured["detail"], f"code_review's blocking finding {i} must reach the combined detail"
    for i, f in enumerate(findings_arch):
        if f["blocking"]:
            assert f["message"] in captured["detail"], f"chief_architect's blocking finding {i} must reach the combined detail"

    task = tasks.load(layout, "T")
    brief = packets.revision_brief(task, packets.delivery_brief(layout, task), "review", captured["detail"])
    for i, f in enumerate(findings_code):
        if f["blocking"]:
            assert f["message"] in brief, f"code_review's blocking finding {i} must survive into the actual brief text"
    for i, f in enumerate(findings_arch):
        if f["blocking"]:
            assert f["message"] in brief, f"chief_architect's blocking finding {i} must survive into the actual brief text"


def test_a_diagnosis_brief_and_its_correction_turn_also_never_cut_a_blocking_finding(layout):
    """The same cap sits at the two diagnosis-side renders (`diagnosis.brief`, `diagnosis._correction_brief`);
    both must apply the identical rule, not a weaker copy of it."""
    from supervisor import diagnosis
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    findings = _big_findings(14, blocking_from=0, blocking_to=5)
    lines = [f"{'BLOCKING' if f['blocking'] else 'advisory'} [{f['category']}] id{i}: {f['message']} ({f['evidence']})"
            for i, f in enumerate(findings)]
    lines.append("report: runs/some-task/some-task.a1.r1/review_report.json")
    detail = "code_review (REVISE): " + "\n".join(lines)
    assert len(detail) > packets.DETAIL_CAP

    brief = diagnosis.brief(layout, task, "senior_pm", "manager", "review", detail, None)
    for i, f in enumerate(findings):
        if f["blocking"]:
            assert f["message"] in brief, f"blocking finding {i} must survive diagnosis.brief"
    assert "runs/some-task/some-task.a1.r1/review_report.json" in brief

    correction = diagnosis._correction_brief(layout, task, "senior_pm", "review", detail,
                                             {"reason": "r", "operations": [], "refusals": []})
    for i, f in enumerate(findings):
        if f["blocking"]:
            assert f["message"] in correction, f"blocking finding {i} must survive the correction brief too"
    assert "runs/some-task/some-task.a1.r1/review_report.json" in correction


def test_the_diagnosis_job_record_stores_the_full_detail_not_a_pre_cut_copy(layout):
    """Storage is not a render: `diagnosis.dispatch` used to cut `detail` to the render cap before writing it
    to the job record, so even a later re-render (a capacity continuation's rebuild) worked from an
    already-lossy copy. The record must keep the whole thing; the cap belongs only where the text is rendered
    into a prompt."""
    from supervisor import diagnosis
    from supervisor.loop import Supervisor as Sup
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    findings = _big_findings(14, blocking_from=0, blocking_to=5)
    lines = [f"{'BLOCKING' if f['blocking'] else 'advisory'} [{f['category']}] id{i}: {f['message']} ({f['evidence']})"
            for i, f in enumerate(findings)]
    detail = "code_review (REVISE): " + "\n".join(lines)
    assert len(detail) > packets.DETAIL_CAP

    sup = Sup(layout, sleep_s=0)
    task = tasks.load(layout, "T")
    rec = diagnosis.dispatch(sup, task, "review", detail, "sigX", level="manager")
    assert rec is not None
    stored = jobs_mod.read(layout, rec["attempt_id"])
    assert stored.get("diag_detail") == detail, "the stored detail must be byte-identical to what was raised"


# ---------------------------------------------------------------------- review._findings_block, unit-level

def test_findings_block_flattens_a_newline_inside_message_or_evidence(layout):
    """A finding's `message`/`evidence` is free text the vendored contract never flattens: unflattened, a
    newline inside it would split one finding into several physical lines, of which only the first carries the
    BLOCKING/advisory marker cap_detail looks for — the rest droppable, a blocking finding cut mid-way. The
    inverse also held: an advisory finding whose evidence happened to contain a line starting with "BLOCKING"
    was force-kept past the cap as if it were one. Flattening to a single line closes both."""
    make_task(layout, "T", reviewer=["code_review"], status="IN_PROGRESS")
    tasks.record_delivery(layout, "T", "d" * 64)
    run_dir = layout.runs / "T" / "T.a1"
    run_dir.mkdir(parents=True, exist_ok=True)
    obj = {"verdict": "REVISE", "summary": "s", "findings": [
        {"id": "f1", "category": "correctness", "blocking": True,
         "message": "line one\nBLOCKING-looking continuation that must not be dropped", "evidence": "a.py:1"},
        {"id": "f2", "category": "correctness", "blocking": False,
         "message": "an advisory finding", "evidence": "evidence line 1\nBLOCKING fake marker inside evidence"},
    ]}
    report, report_sha = tasks.review_snapshot(layout, run_dir, obj)
    tasks.record_review(layout, "T", "d" * 64, "code_review", "REVISE", report=report, report_sha256=report_sha,
                        findings=obj["findings"])
    [rv] = tasks.load(layout, "T").delivery.reviews
    block = review._findings_block(layout, rv)
    lines = block.splitlines()
    marker_lines = [ln for ln in lines if ln.startswith("BLOCKING") or ln.startswith("advisory")]
    assert len(marker_lines) == 2, "each finding must render as exactly one marked line, never split by its own text"
    assert "line one BLOCKING-looking continuation that must not be dropped" in block
    assert "BLOCKING fake marker inside evidence" in block
    # the fake marker is now mid-line, inside the advisory finding's own line, never the start of its own line.
    assert not any(ln.startswith("BLOCKING fake marker") for ln in lines)


# ---------------------------------------------------------------------- the later-round review instruction

def test_round_one_carries_no_confirm_instruction(layout):
    make_task(layout, "T", reviewer=["code_review"])
    task = tasks.load(layout, "T")
    brief = packets.review_brief(layout, task, "d" * 64, ["out.py"], "code_review")
    assert packets.LATER_ROUND_INSTRUCTION not in brief
    assert "## Round 1" in brief


def test_a_later_round_carries_the_confirm_then_new_blockers_instruction(layout):
    make_task(layout, "T", reviewer=["code_review"])
    tasks.set_status(layout, "T", "IN_PROGRESS")
    (layout.root / "out.py").write_text("value = 1\n", encoding="utf-8")
    tasks.record_delivery(layout, "T", "1" * 64, actor="test", paths=["out.py"])
    tasks.record_verification(layout, "T", "1" * 64, True, detail="ok")
    tasks.record_review(layout, "T", "1" * 64, "code_review", "REVISE",
                        findings=[{"id": "r1", "category": "correctness", "blocking": True,
                                  "message": "fix it", "evidence": "out.py:1"}])
    (layout.root / "out.py").write_text("value = 2\n", encoding="utf-8")
    tasks.record_delivery(layout, "T", "2" * 64, actor="test", paths=["out.py"])
    tasks.record_verification(layout, "T", "2" * 64, True, detail="ok")
    task = tasks.load(layout, "T")

    brief = packets.review_brief(layout, task, "2" * 64, ["out.py"], "code_review")
    assert packets.LATER_ROUND_INSTRUCTION in brief
    assert "confirm" in packets.LATER_ROUND_INSTRUCTION.lower()
    assert "new blocking finding only" in packets.LATER_ROUND_INSTRUCTION


def test_later_round_instruction_never_claims_the_artifacts_list_is_full_text():
    """review_brief's own `## Delivered artifacts` section is a list of paths (one `- {path}` line per artifact,
    `review_brief`'s own join), never file text — so the instruction must not tell a reviewer that list already
    IS "the full current text of everything in scope", which reads as permission to skip opening a file (and
    skip the diff) entirely."""
    assert "the full current text of everything in scope" not in packets.LATER_ROUND_INSTRUCTION
    assert "names the paths" in packets.LATER_ROUND_INSTRUCTION or "names paths" in packets.LATER_ROUND_INSTRUCTION


def test_later_round_instruction_yields_the_no_reopen_rule_where_the_diff_cannot_be_trusted():
    """The "do not reopen a passage the diff does not show has moved" rule rests on the diff actually covering
    the path in question. `_unified_diffs` never diffs a path only one side can read as text (added, removed, or
    outside `TEXT_SNAPSHOT_CAP` on one side) and `prior_round_block` truncates at `DIGEST_DIFF_CAP` on top of
    that — so for a path the change list marks "changed" with no diff covering it (or a truncated one), the
    instruction must say to open the file rather than read the diff's silence as nothing having moved."""
    low = packets.LATER_ROUND_INSTRUCTION.lower()
    assert "do not reopen" in low
    for word in ("truncated", "empty", "absent"):
        assert word in low, f"the no-reopen rule must name '{word}' as a case where it yields"


# ---------------------------------------------------------------------- the snapshot/diff cap

def test_a_reviewed_file_above_the_old_snapshot_cap_still_gets_a_delta(layout):
    cap = packets.TEXT_SNAPSHOT_CAP
    body = "line\n" * (cap // 5 + 500)                                 # well above the cap either way
    assert len(body) > cap
    (layout.root / "big.py").write_text(body, encoding="utf-8")
    snap = packets.text_snapshot(layout, ["big.py"])
    assert "big.py" in snap, "a file above the old cap must still be snapshotted, not excluded"

    changed = "CHANGED\n" + body[len("line\n"):]        # a real edit inside the truncated window, near the start
    (layout.root / "big.py").write_text(changed, encoding="utf-8")
    diff = packets._unified_diffs(layout, snap, [{"path": "big.py", "change": "changed"}])
    assert diff != "", "a changed file above the cap must still produce a non-empty diff"
    assert "CHANGED" in diff
