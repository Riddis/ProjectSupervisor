"""Regression for the plan_review dispatch: a class B recovery plan is judged by one session of the role
`plan.approver` resolves, dispatched and read back through the real loop exactly like any other agent job, with
no owner item opened for it along the way. Every fixture below is the suite's own throwaway project (`layout`),
built and torn down by pytest; nothing here touches this project's own store, gates, inbox or plans.

Seven cases, each its own test below: (1) a class B plan is approved and applied with no owner item open at
any point; (2) a plan the approver refuses leaves the subject in a state it can leave by itself, reaching a next
attempt with no owner command; (3) an owner-class plan still reaches the owner, and a class B approval that
reclassifies owner by apply time stops and reopens the owner's item; (4)/(7) a proposer that is the only (or
the only eligible) configured approver is refused as self-approval and raised to the owner; (5) the owner's own
record of an applied approval, in the plan document, the log and a note on the subject task; (6) the first of
two configured approver names, when it is the proposer, is skipped for the second.

Beside them: a mid-session capacity deferral (`loop.requeue`) and a login-failure reroute (`loop.reroute`) each
continue the SAME approval through a fresh job id, never a plain delivery on the subject's own write lane and
never a silent stall -- the gap the dispatch above left in the loop's own continuation paths; and a REVISEd
plan's correction (`plans.revise`) clears the finished session so the corrected plan gets a fresh one, rather
than being read as a parked approval with nothing left to continue it."""
import os
import sys
import time
from pathlib import Path

import pytest

from supervisor import inbox as inbox_mod, jobs as jobs_mod, plans
from supervisor import tasks as tasks_mod
from supervisor.adapters import REGISTRY, Result
from supervisor.loop import Supervisor
from supervisor.models.task import TaskStatus
from tests.conftest import make_task

FAKE_PLAN_REVIEW = str(Path(__file__).resolve().parent / "fixtures" / "fake_plan_review.py")

ROUTING = ("plan:\n  approver: [chief_architect, senior_pm]\n"
          "roles:\n  chief_architect:\n    adapter: claude_cli\n  senior_pm:\n    adapter: claude_cli\n"
          "  engineer:\n    adapter: claude_cli\n")


def _write_routing(layout, text):
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(text, encoding="utf-8")


def base_plan(subject="T1", rev=1, ops=(), plan_id="T1.d1"):
    return {"plan_schema": 1, "id": plan_id, "subject": {"task": subject}, "reason": "repair this task",
           "expected_rev": {subject: rev}, "operations": [*ops, {"op": "resume", "task": subject, "as": "ready"}]}


def _create_op(tid, cost_category="claude"):
    return {"op": "create_task", "task": {"id": tid, "title": tid, "objective": "o", "owner_role": "engineer",
                                          "cost_category": cost_category, "owned_paths": ["x"]}}


class FakePlanReviewClaude(REGISTRY["claude_cli"].__class__):
    name = "claude_cli"

    def command(self, spec):
        argv = super().command(spec)
        return [sys.executable, FAKE_PLAN_REVIEW, "--fake-role", spec.get("role", "")] + argv[1:]


@pytest.fixture(autouse=True)
def fake_claude(monkeypatch):
    monkeypatch.setitem(REGISTRY, "claude_cli", FakePlanReviewClaude())
    monkeypatch.setattr("supervisor.capacity.require", lambda layout_, engine: None)
    yield
    for k in [k for k in os.environ if k.startswith("FAKE_PLAN_REVIEW_DECISION")]:
        os.environ.pop(k, None)


def run_until(layout, predicate, timeout=25, assert_no_owner_item=False):
    """Drives `Supervisor.once()` for real until `predicate()` is true, or fails after `timeout` seconds. When
    `assert_no_owner_item`, the WHOLE inbox (never one id) is checked empty after every single turn, not only
    at the end."""
    sup = Supervisor(layout, sleep_s=0)
    deadline = time.time() + timeout
    while time.time() < deadline:
        sup.once()
        if assert_no_owner_item:
            assert inbox_mod.all_items(layout) == [], "an owner item opened mid-sequence"
        if predicate():
            return sup
        time.sleep(0.1)
    raise AssertionError("condition never became true")


# ------------------------------------------------------------------ case 1: judged, applied, no owner item ever

def test_case1_class_b_plan_judged_and_applied_with_no_owner_item_at_any_point(layout):
    _write_routing(layout, ROUTING)
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])
    doc = base_plan(subject="T1", ops=[_create_op("T2")])
    plans.propose(layout, doc, by="diagnosis", proposer_role="senior_pm")
    assert inbox_mod.all_items(layout) == []

    run_until(layout, lambda: plans.load_plan(layout, "T1.d1")["status"] == "applied", assert_no_owner_item=True)

    stored = plans.load_plan(layout, "T1.d1")
    assert stored["plan_review"]["role"] == "chief_architect", "the approver, never the proposer senior_pm"
    assert (layout.tasks / "T2.yaml").exists(), "the one approval applied the plan"
    assert inbox_mod.all_items(layout) == [], "no owner item opened at any point of the sequence"


# ------------------------------------------------------------------ case 2: a refusal leaves a leavable state

def test_case2_a_refused_plan_leaves_the_subject_in_a_state_it_can_leave_by_itself(layout, monkeypatch):
    _write_routing(layout, ROUTING)
    make_task(layout, "T1", status="FAILED", owned_paths=["x"])
    doc = base_plan(subject="T1", ops=[_create_op("T2")])
    plans.propose(layout, doc, by="diagnosis", proposer_role="senior_pm")
    monkeypatch.setenv("FAKE_PLAN_REVIEW_DECISION", "REVISE")

    run_until(layout, lambda: plans.load_plan(layout, "T1.d1")["status"] == "refused")

    stored = plans.load_plan(layout, "T1.d1")
    assert stored["refusals"], "the approver's stated reason is recorded on the plan"
    assert any(r.get("message") for r in stored["refusals"])
    assert inbox_mod.all_items(layout) == [], "a REVISE is not an owner item"
    task = tasks_mod.load(layout, "T1")
    assert task.status == TaskStatus.FAILED, "the named state: exactly where the subject already was"
    assert not task.held, "nothing about an approver's refusal holds the task for the owner"
    # the state is leavable by itself: FAILED -> READY, the ordinary next attempt, needs no owner command
    tasks_mod.set_status(layout, "T1", TaskStatus.READY, actor="escalation", note="next attempt")
    assert tasks_mod.load(layout, "T1").status == TaskStatus.READY


# ------------------------------------------------------------------ case 3: the owner class is unchanged, and a
# class B approval that reclassifies owner by apply time stops and reopens the owner's item

def test_case3a_an_owner_class_plan_still_opens_exactly_the_owner_item(layout):
    _write_routing(layout, ROUTING)
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])
    doc = base_plan(subject="T1", ops=[_create_op("T2", cost_category="paid")])
    plans.propose(layout, doc, by="diagnosis", proposer_role="senior_pm")
    sup = Supervisor(layout, sleep_s=0)

    acted = plans.resume_plans(sup)

    assert acted == ["T1.d1"]
    stored = plans.load_plan(layout, "T1.d1")
    assert stored["status"] == "awaiting_approval"
    assert not stored.get("plan_review"), "owner class never goes through a plan_review session"
    items = inbox_mod.open_items(layout, "owner")
    assert len(items) == 1
    assert items[0]["choices"][0]["id"] == "apply_plan"
    effect = items[0]["choices"][0]["effect"]
    assert effect["op"] == "apply_plan" and effect["plan"] == "T1.d1"


def test_case3b_a_class_b_approval_reclassified_owner_at_apply_time_stops_and_reopens_the_owner_item(layout, monkeypatch):
    _write_routing(layout, ROUTING)
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])
    doc = base_plan(subject="T1", ops=[_create_op("T2")])         # unmetered at the moment of approval
    plans.propose(layout, doc, by="diagnosis", proposer_role="senior_pm")
    sup = Supervisor(layout, sleep_s=0)
    stored = plans.open_plan_review(sup, "T1.d1")
    role = stored["plan_review"]["role"]
    jobs_mod.set_phase(layout, stored["plan_review"]["job"], "DONE")   # the real loop closes this before applying

    real_resume = plans._EFFECTS["resume"]
    calls = {"n": 0}

    def flaky(layout_, op, plan_doc):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash")
        return real_resume(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, "resume", flaky)

    applied = plans.apply_plan_review(layout, "T1.d1", "APPROVE", role)
    assert applied["status"] == "applying", "create_task ran; resume stalled before the plan finished"
    assert (layout.tasks / "T2.yaml").exists()

    # a routing change between the approval and this entry: engineer's role now runs on a metered lane
    _write_routing(layout, "roles:\n  engineer:\n    adapter: claude_api\n")
    result = plans.apply(layout, "T1.d1")

    assert result["status"] == "awaiting_approval", "stopped rather than applying under the stale B approval"
    items = inbox_mod.open_items(layout, "owner")
    assert len(items) == 1
    assert items[0]["choices"][0]["id"] == "apply_plan"
    assert "owner" in items[0]["summary"].lower() or "class" in items[0]["summary"].lower()


# ------------------------------------------------------------------ case 4 / 7: self-approval still escalates

def test_case4_and_7_the_only_eligible_approver_being_the_proposer_escalates_to_the_owner(layout):
    _write_routing(layout, "plan:\n  approver: [senior_pm]\n")
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])
    doc = base_plan(subject="T1", ops=[_create_op("T2")])
    plans.propose(layout, doc, by="diagnosis", proposer_role="senior_pm")
    sup = Supervisor(layout, sleep_s=0)

    stored = plans.open_plan_review(sup, "T1.d1")

    assert not stored.get("plan_review"), "no job is minted for a plan with no eligible approver"
    items = inbox_mod.open_items(layout, "owner")
    assert len(items) == 1
    assert items[0]["choices"][0]["id"] == "apply_plan"
    assert "RF-23" in items[0]["summary"], items[0]["summary"]


# ------------------------------------------------------------------ case 6: the first configured name, being the
# proposer, is skipped for the second

def test_case6_proposed_by_the_first_approver_name_is_judged_by_the_second(layout):
    _write_routing(layout, ROUTING)
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])
    doc = base_plan(subject="T1", ops=[_create_op("T2")])
    plans.propose(layout, doc, by="diagnosis", proposer_role="chief_architect")   # the FIRST configured name
    sup = Supervisor(layout, sleep_s=0)

    stored = plans.open_plan_review(sup, "T1.d1")

    assert stored["plan_review"]["role"] == "senior_pm", "the first name is the proposer; the second judges"
    assert not stored.get("owner_item")
    job_id = stored["plan_review"]["job"]
    assert any(r.get("attempt_id") == job_id for r in jobs_mod.for_task(layout, "T1")), \
        "the approval session was minted for the resolved role, a real job record behind it"


# ------------------------------------------------------------------ case 5: the owner's own record, in three
# places, with nothing to answer

def test_case5_the_owner_reads_the_record_in_three_places_not_an_item(layout):
    _write_routing(layout, ROUTING)
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])
    doc = base_plan(subject="T1", ops=[_create_op("T2")])
    plans.propose(layout, doc, by="diagnosis", proposer_role="senior_pm")

    run_until(layout, lambda: plans.load_plan(layout, "T1.d1")["status"] == "applied")

    stored = plans.load_plan(layout, "T1.d1")
    role = stored["plan_review"]["role"]
    # 1. the plan document carries the approving role
    assert stored["plan_review"]["role"] == role and stored["plan_review"]["verdict"] == "APPROVE"
    # 2. the log carries the event
    log_lines = (layout.state / "log.jsonl").read_text(encoding="utf-8").splitlines()
    import json as _json
    assert any(_json.loads(line).get("event") == "plan_review_approved" and _json.loads(line).get("role") == role
              for line in log_lines)
    # 3. the subject task carries a note naming the plan, the approving role and what it created
    task = tasks_mod.load(layout, "T1")
    notes = (task.model_extra or {}).get("notes") or []
    assert any("T1.d1" in n.get("note", "") and role in n.get("note", "") and "T2" in n.get("note", "")
              for n in notes), notes
    assert inbox_mod.all_items(layout) == [], "the owner reads the record, never an item"


# ------------------------------------------------------------------ beside the seven: a mid-session capacity
# deferral and a login-failure reroute each continue the SAME approval, never a plain delivery and never a
# stall; a REVISEd plan's correction clears the finished session so the corrected plan gets a fresh one.

def _plan_review_jobs(layout, task_id="T1"):
    return [r for r in jobs_mod.for_task(layout, task_id) if jobs_mod.kind_of(r) == "plan_review"]


def test_case8_a_mid_session_capacity_deferral_continues_the_same_approval_not_a_plain_delivery(layout):
    _write_routing(layout, ROUTING)
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])
    doc = base_plan(subject="T1", ops=[_create_op("T2")])
    plans.propose(layout, doc, by="diagnosis", proposer_role="senior_pm")
    sup = Supervisor(layout, sleep_s=0)
    stored = plans.open_plan_review(sup, "T1.d1")
    role = stored["plan_review"]["role"]
    job_id = stored["plan_review"]["job"]
    rec = jobs_mod.read(layout, job_id)

    sup.requeue(rec, Result(status="DEFERRED", error="capacity", reset_epoch=time.time()), "capacity limit")

    closed = jobs_mod.read(layout, job_id)
    assert closed["phase"] == "DONE" and closed.get("result") == "DEFERRED" and closed.get("continued")
    all_jobs = _plan_review_jobs(layout)
    successors = [r for r in all_jobs if r["attempt_id"] != job_id]
    assert len(successors) == 1, f"exactly one continuation, dispatched as plan_review, not a plain delivery: {all_jobs!r}"
    new_job = successors[0]
    assert new_job.get("plan_review_plan") == "T1.d1" and new_job.get("plan_review_role") == role
    assert plans.load_plan(layout, "T1.d1")["plan_review"]["job"] == new_job["attempt_id"], \
        "the plan's own stamped job id moves with the continuation"

    run_until(layout, lambda: plans.load_plan(layout, "T1.d1")["status"] == "applied", assert_no_owner_item=True)
    assert len(_plan_review_jobs(layout)) == 2, "the continuation, never a third stray job"


def test_case9_a_login_failure_reroute_continues_the_same_approval_and_rebinds_its_job(layout):
    _write_routing(layout, ROUTING)
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])
    doc = base_plan(subject="T1", ops=[_create_op("T2")])
    plans.propose(layout, doc, by="diagnosis", proposer_role="senior_pm")
    sup = Supervisor(layout, sleep_s=0)
    stored = plans.open_plan_review(sup, "T1.d1")
    role = stored["plan_review"]["role"]
    job_id = stored["plan_review"]["job"]
    rec = jobs_mod.read(layout, job_id)

    sup.reroute(rec, "claude_cli", "login required (test)", kind="plan_review")

    closed = jobs_mod.read(layout, job_id)
    assert closed["phase"] == "DONE" and closed.get("result") == "REROUTED" and closed.get("continued")
    successors = [r for r in _plan_review_jobs(layout) if r["attempt_id"] != job_id]
    assert len(successors) == 1, "exactly one rerouted successor, dispatched as plan_review"
    new_job = successors[0]
    assert new_job.get("plan_review_plan") == "T1.d1" and new_job.get("plan_review_role") == role
    assert plans.load_plan(layout, "T1.d1")["plan_review"]["job"] == new_job["attempt_id"]

    run_until(layout, lambda: plans.load_plan(layout, "T1.d1")["status"] == "applied", assert_no_owner_item=True)


def test_revise_clears_a_finished_plan_review_so_the_corrected_plan_gets_a_fresh_session(layout, monkeypatch):
    _write_routing(layout, ROUTING)
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])
    doc = base_plan(subject="T1", ops=[_create_op("T2")])
    plans.propose(layout, doc, by="diagnosis", proposer_role="senior_pm")
    monkeypatch.setenv("FAKE_PLAN_REVIEW_DECISION", "REVISE")

    run_until(layout, lambda: plans.load_plan(layout, "T1.d1")["status"] == "refused")

    refused = plans.load_plan(layout, "T1.d1")
    old_job = refused["plan_review"]["job"]
    assert old_job, "the refusal still carries the session that answered it"

    corrected = base_plan(subject="T1", rev=tasks_mod.load(layout, "T1").rev, ops=[_create_op("T3")])
    revised = plans.revise(layout, "T1.d1", corrected, by="diagnosis")
    assert not revised.get("plan_review"), "a finished REVISE session answers for the old operations, not these"
    assert revised["status"] == "awaiting_approval"

    monkeypatch.delenv("FAKE_PLAN_REVIEW_DECISION")       # the next session approves (the fixture's own default)
    run_until(layout, lambda: plans.load_plan(layout, "T1.d1")["status"] == "applied", assert_no_owner_item=True)

    final = plans.load_plan(layout, "T1.d1")
    assert final["plan_review"]["job"] != old_job, "a fresh session, never the stale closed one"
    assert (layout.tasks / "T3.yaml").exists() and not (layout.tasks / "T2.yaml").exists()
