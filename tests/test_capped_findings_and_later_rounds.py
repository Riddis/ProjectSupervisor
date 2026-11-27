"""A revision or diagnosis brief that quotes a failure's own evidence must never cut inside the findings
list it quotes: every blocking finding stays whole and the review report's own path stays named, however
much other text the cap would otherwise have room for. The same rule holds wherever that evidence is capped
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


def _big_findings(n, blocking_from=0, blocking_to=None):
    """`n` findings, each long enough that a handful of them alone exceeds packets.DETAIL_CAP; findings from
    index `blocking_from` (inclusive) to `blocking_to` (exclusive, default `n`) are blocking, the rest advisory."""
    blocking_to = n if blocking_to is None else blocking_to
    pad = "x" * 300
    return [{"category": "correctness", "blocking": blocking_from <= i < blocking_to,
            "message": f"finding {i} needs fixing: {pad}", "evidence": f"module_{i}.py:{i}"} for i in range(n)]


# ---------------------------------------------------------------------- packets.cap_detail, unit-level

def test_cap_detail_leaves_short_text_untouched():
    text = "a short failure detail, well under the cap"
    assert packets.cap_detail(text) == text


def test_cap_detail_never_cuts_a_blocking_line_and_always_keeps_the_report_line():
    findings = _big_findings(20, blocking_from=0, blocking_to=6)       # 6 blocking, 14 advisory
    lines = [f"{'BLOCKING' if f['blocking'] else 'advisory'} [{f['category']}] id{i}: {f['message']} ({f['evidence']})"
            for i, f in enumerate(findings)]
    lines.append("report: runs/some-task/some-task.a1.r1/review_report.json")
    detail = "role (REVISE): " + "\n".join(lines)
    assert len(detail) > packets.DETAIL_CAP, "the fixture must actually exceed the cap to exercise it"

    capped = packets.cap_detail(detail)
    capped_lines = set(capped.splitlines())

    for i, f in enumerate(findings):
        if f["blocking"]:
            assert f"id{i}: {f['message']}" in capped, f"blocking finding {i} must stay whole"
    assert "runs/some-task/some-task.a1.r1/review_report.json" in capped
    # every kept line is one of the original lines in full - nothing is ever a partial prefix of one.
    for line in capped_lines:
        assert line == "" or line in lines or line == f"role (REVISE): {lines[0]}"


def test_cap_detail_keeps_every_blocking_finding_even_when_blocking_alone_exceeds_the_cap():
    findings = _big_findings(20, blocking_from=0, blocking_to=20)      # all 20 blocking
    lines = [f"BLOCKING [correctness] id{i}: {f['message']} ({f['evidence']})" for i, f in enumerate(findings)]
    detail = "role (REVISE): " + "\n".join(lines)
    assert len(detail) > packets.DETAIL_CAP

    capped = packets.cap_detail(detail)
    assert len(capped) > packets.DETAIL_CAP, "the cap is a floor for blocking content, not a ceiling"
    for i in range(20):
        assert f"id{i}:" in capped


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
