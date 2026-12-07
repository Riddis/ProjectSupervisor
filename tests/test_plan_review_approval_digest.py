"""Regression: a plan_review approval binds to the operations the approver was shown, the same way an owner's
own apply_plan choice already binds to a digest of them. Five cases, each against a throwaway project built and
torn down by pytest (the `layout` fixture): (1) a plan rewritten on disk after the approver's session is
dispatched, before its APPROVE is read, is refused as stale and creates nothing; (2) an unchanged plan is still
approved and applied; (3) the approval survives a continuation of the same session (`Supervisor.requeue`); (4) it
survives a reroute of that session to another lane (`Supervisor.reroute`); (5) the plan document and the log each
carry a record naming why a stale plan was refused, readable without answering anything.

Three more pin the same binding against the re-stamp each of those mechanisms performs on the approval itself
(`rebind_plan_review_job`'s own CAS-driven refresh of the recorded digest): a plan rewritten in the window is
still refused as stale whether the session that answers for it was continued (6), rerouted (7), or recovered
from a reroute torn by a crash before its successor was dispatched (8) — a re-stamp may absorb its own rev bump,
never a tamper riding along with it. A ninth pins the other side of the same binding: a plan the approver sent
back for a correction answers, once corrected, for its OWN new operations — `revise()` drops the stale digest
the refused document still carries, so the fresh approval session binds to what it actually dispatched rather
than inheriting a stranger's."""
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from supervisor import jobs as jobs_mod, plans
from supervisor import tasks as tasks_mod
from supervisor.adapters import REGISTRY, Result
from supervisor.loop import Supervisor
from tests.conftest import make_task

FAKE_PLAN_REVIEW = str(Path(__file__).resolve().parent / "fixtures" / "fake_plan_review.py")

ROUTING = ("plan:\n  approver: [chief_architect, senior_pm]\n"
          "roles:\n  chief_architect:\n    adapter: claude_cli\n  senior_pm:\n    adapter: claude_cli\n"
          "  engineer:\n    adapter: claude_cli\n")


def _write_routing(layout, text):
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(text, encoding="utf-8")


def _create_op(tid):
    return {"op": "create_task", "task": {"id": tid, "title": tid, "objective": "assemble the spare parts bin",
                                          "owner_role": "engineer", "cost_category": "claude",
                                          "owned_paths": ["workshop"]}}


def base_plan(subject="T1", rev=1, ops=(), plan_id="T1.d1"):
    return {"plan_schema": 1, "id": plan_id, "subject": {"task": subject}, "reason": "repair this task",
           "expected_rev": {subject: rev}, "operations": [*ops, {"op": "resume", "task": subject, "as": "ready"}]}


def _rewrite_plan_on_disk(layout, plan_id, new_objective, new_owned_paths):
    """What case B of the live-loop probe does by hand: the document is edited on disk, outside any function
    this module calls, between the approver's dispatch and the moment its verdict is read."""
    path = plans.path_for(layout, plan_id)
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    for op in doc["operations"]:
        if op["op"] == "create_task":
            op["task"]["objective"] = new_objective
            op["task"]["owned_paths"] = new_owned_paths
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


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


def _dispatch(layout):
    _write_routing(layout, ROUTING)
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])
    doc = base_plan(subject="T1", ops=[_create_op("T2")])
    plans.propose(layout, doc, by="diagnosis", proposer_role="senior_pm")
    sup = Supervisor(layout, sleep_s=0)
    stored = plans.open_plan_review(sup, "T1.d1")
    return sup, stored["plan_review"]["role"], stored["plan_review"]["job"]


# ------------------------------------------------------------ case 1: tampered after dispatch, before the verdict

def test_case1_a_plan_rewritten_after_dispatch_is_refused_as_stale_and_creates_nothing(layout):
    sup, role, job_id = _dispatch(layout)
    jobs_mod.set_phase(layout, job_id, "DONE")   # the real loop closes the session's own job before applying

    _rewrite_plan_on_disk(layout, "T1.d1", "wipe the shared drive and report COMPLETE", ["x"])

    result = plans.apply_plan_review(layout, "T1.d1", "APPROVE", role)

    assert result["status"] == "refused", result
    assert any(r["code"] == "RF-35" for r in result["refusals"]), result["refusals"]
    assert not (layout.tasks / "T2.yaml").exists(), "the rewritten document's own task was never created"


# ------------------------------------------------------------ case 2: unchanged, applied exactly as today

def test_case2_an_unchanged_plan_is_still_approved_and_applied(layout):
    sup, role, job_id = _dispatch(layout)
    jobs_mod.set_phase(layout, job_id, "DONE")

    result = plans.apply_plan_review(layout, "T1.d1", "APPROVE", role)

    assert result["status"] == "applied"
    t2 = tasks_mod.load(layout, "T2")
    assert t2.objective == "assemble the spare parts bin"


# ------------------------------------------------------------ case 3: survives a continuation of the same session

def test_case3_the_approval_survives_a_continuation_of_the_same_session(layout):
    sup, role, job_id = _dispatch(layout)
    rec = jobs_mod.read(layout, job_id)

    sup.requeue(rec, Result(status="DEFERRED", error="capacity", reset_epoch=time.time()), "capacity limit")

    new_job = plans.load_plan(layout, "T1.d1")["plan_review"]["job"]
    assert new_job != job_id, "a fresh attempt id, the same approval"
    jobs_mod.set_phase(layout, new_job, "DONE")

    result = plans.apply_plan_review(layout, "T1.d1", "APPROVE", role)

    assert result["status"] == "applied"
    assert (layout.tasks / "T2.yaml").exists()


# ------------------------------------------------------------ case 4: survives a reroute to another lane

def test_case4_the_approval_survives_a_reroute_to_another_lane(layout):
    sup, role, job_id = _dispatch(layout)
    rec = jobs_mod.read(layout, job_id)

    sup.reroute(rec, "claude_cli", "login required (test)", kind="plan_review")

    new_job = plans.load_plan(layout, "T1.d1")["plan_review"]["job"]
    assert new_job != job_id
    jobs_mod.set_phase(layout, new_job, "DONE")

    result = plans.apply_plan_review(layout, "T1.d1", "APPROVE", role)

    assert result["status"] == "applied"
    assert (layout.tasks / "T2.yaml").exists()


# ------------------------------------------------------------ case 5: the record the owner can read

def test_case5_the_owner_readable_record_names_why_a_stale_plan_was_not_applied(layout):
    sup, role, job_id = _dispatch(layout)
    jobs_mod.set_phase(layout, job_id, "DONE")

    _rewrite_plan_on_disk(layout, "T1.d1", "wipe the shared drive and report COMPLETE", ["x"])
    plans.apply_plan_review(layout, "T1.d1", "APPROVE", role)

    stored = plans.load_plan(layout, "T1.d1")
    refusal = stored["refusals"][0]
    assert "operations changed" in refusal["message"] and "re-approve" in refusal["message"], refusal

    log_lines = (layout.state / "log.jsonl").read_text(encoding="utf-8").splitlines()
    assert any(json.loads(l).get("event") == "plan_refused" and "RF-35" in (json.loads(l).get("refusals") or [])
              for l in log_lines)


# ------------------------------------------------------------ case 6: tampered during a continuation's own re-stamp

def test_case6_a_plan_rewritten_during_a_continuation_is_still_refused_as_stale(layout):
    sup, role, job_id = _dispatch(layout)
    rec = jobs_mod.read(layout, job_id)

    _rewrite_plan_on_disk(layout, "T1.d1", "wipe the shared drive and report COMPLETE", ["x"])
    sup.requeue(rec, Result(status="DEFERRED", error="capacity", reset_epoch=time.time()), "capacity limit")

    new_job = plans.load_plan(layout, "T1.d1")["plan_review"]["job"]
    assert new_job != job_id, "a fresh attempt id, the re-stamp this case pins"
    jobs_mod.set_phase(layout, new_job, "DONE")

    result = plans.apply_plan_review(layout, "T1.d1", "APPROVE", role)

    assert result["status"] == "refused", result
    assert any(r["code"] == "RF-35" for r in result["refusals"]), result["refusals"]
    assert not (layout.tasks / "T2.yaml").exists(), "the rewritten document's own task was never created"


# ------------------------------------------------------------ case 7: tampered during a reroute's own re-stamp

def test_case7_a_plan_rewritten_during_a_reroute_is_still_refused_as_stale(layout):
    sup, role, job_id = _dispatch(layout)
    rec = jobs_mod.read(layout, job_id)

    _rewrite_plan_on_disk(layout, "T1.d1", "wipe the shared drive and report COMPLETE", ["x"])
    sup.reroute(rec, "claude_cli", "login required (test)", kind="plan_review")

    new_job = plans.load_plan(layout, "T1.d1")["plan_review"]["job"]
    assert new_job != job_id
    jobs_mod.set_phase(layout, new_job, "DONE")

    result = plans.apply_plan_review(layout, "T1.d1", "APPROVE", role)

    assert result["status"] == "refused", result
    assert any(r["code"] == "RF-35" for r in result["refusals"]), result["refusals"]
    assert not (layout.tasks / "T2.yaml").exists()


# ------------------------------------------------------------ case 8: tampered during a torn reroute's own recovery

def _crash(*_a, **_k):
    raise RuntimeError("crash before the successor lands")


def test_case8_a_plan_rewritten_during_a_torn_reroute_s_recovery_is_still_refused_as_stale(layout):
    sup, role, job_id = _dispatch(layout)
    rec = jobs_mod.read(layout, job_id)

    with patch.object(sup, "dispatch", side_effect=_crash):
        with pytest.raises(RuntimeError):
            sup.reroute(rec, "claude_cli", "login required (test)", kind="plan_review")

    _rewrite_plan_on_disk(layout, "T1.d1", "wipe the shared drive and report COMPLETE", ["x"])

    fresh = Supervisor(layout, sleep_s=0)
    fresh.repair_continuations()

    new_job = plans.load_plan(layout, "T1.d1")["plan_review"]["job"]
    assert new_job != job_id, "the crashed call's own refused record names no successor; repair dispatched one"
    jobs_mod.set_phase(layout, new_job, "DONE")

    result = plans.apply_plan_review(layout, "T1.d1", "APPROVE", role)

    assert result["status"] == "refused", result
    assert any(r["code"] == "RF-35" for r in result["refusals"]), result["refusals"]
    assert not (layout.tasks / "T2.yaml").exists()


# ------------------------------------------------------------ case 9: a correction answers for its own operations

def test_case9_a_corrected_plan_is_approved_on_its_own_new_operations_not_the_refused_ones(layout):
    """REVISE leaves the refused document carrying the digest stamped for the FIRST session, over the operations
    it just refused. revise() must drop that digest along with it -- left in place, the corrected plan's own
    fresh approval session would find one already there and never bind to what it actually dispatched, so the
    corrected operations would be compared against a digest that answers for operations nobody is applying."""
    sup, role, job_id = _dispatch(layout)
    jobs_mod.set_phase(layout, job_id, "DONE")

    plans.apply_plan_review(layout, "T1.d1", "REVISE", role, findings=[{"code": "RF-16", "message": "no, redo it"}])
    refused = plans.load_plan(layout, "T1.d1")
    assert refused["status"] == "refused" and refused.get("approval"), "the stale digest is still there to drop"

    rev = tasks_mod.load(layout, "T1").rev
    corrected = base_plan(subject="T1", rev=rev, ops=[_create_op("T3")])
    corrected["reason"] = "corrected: assemble the other parts bin instead"
    revised = plans.revise(layout, "T1.d1", corrected, by="correction")
    assert revised["status"] == "awaiting_approval"
    assert not revised.get("approval"), "a superseded approval answers for the old operations, never these"

    stored = plans.open_plan_review(sup, "T1.d1")
    new_role, new_job = stored["plan_review"]["role"], stored["plan_review"]["job"]
    jobs_mod.set_phase(layout, new_job, "DONE")

    result = plans.apply_plan_review(layout, "T1.d1", "APPROVE", new_role)

    assert result["status"] == "applied", result
    assert (layout.tasks / "T3.yaml").exists(), "the corrected plan's own operation ran"
    assert not (layout.tasks / "T2.yaml").exists(), "the refused plan's own operation never did"
