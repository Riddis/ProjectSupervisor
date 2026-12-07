"""Regression for a REVISE verdict from the plan's own approver: today it leaves the plan `refused` and the
subject stopped, with nobody correcting it until the stall grace opens an issue and starts a fresh diagnosis
whose brief carries neither the refused plan nor why it was refused. The fix reuses the one corrective session
a validator's own refusal already dispatches (`diagnosis._dispatch_correction`), found by the plan's own id
(the proposing diagnosis job's own attempt id).

Four cases, each its own test below, all against a throwaway project (`layout`, torn down by pytest) built
from scratch here; nothing touches this project's own store, gates, inbox or plans. (1) the approver's REVISE
dispatches a correction to the proposing role in the same turn, with no stall grace waited, no issue opened
and no owner item. (2) that correction's brief carries the refused plan and the approver's own findings. (3)
a corrected plan that validates returns to the approver, not to the owner. (4) a second refusal -- by the
approver again, or by the checker on the corrected plan -- reaches the owner exactly as a twice-refused plan
does today, with the same cancel/hold choices.

The correction is a real subprocess (the release's own stand-in CLI scripts), held open with
`FAKE_DIAGNOSIS_HOLD` at the moment each test needs to look at it or decide what it does next, rather than
raced against a fixed number of loop turns."""
import json
import os
import sys
import time
from pathlib import Path

import pytest

from supervisor import diagnosis, inbox as inbox_mod, jobs as jobs_mod, plans
from supervisor import tasks as tasks_mod
from supervisor.adapters import REGISTRY, Result
from supervisor.loop import Supervisor
from tests.conftest import make_task

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FAKE_PLAN_REVIEW = str(FIXTURES / "fake_plan_review.py")
FAKE_DIAGNOSIS = str(FIXTURES / "fake_diagnosis.py")
ROUTING = ("plan:\n  approver: [chief_architect]\n"
          "escalation:\n  stall_grace_s: 999\n"
          "roles:\n  chief_architect:\n    adapter: claude_cli\n"
          "  senior_pm:\n    adapter: claude_cli\n"
          "  engineer:\n    adapter: claude_cli\n")


class FakeClaude(REGISTRY["claude_cli"].__class__):
    name = "claude_cli"

    def command(self, spec):
        argv = super().command(spec)
        kind = spec.get("result_kind") or spec.get("kind")
        script = FAKE_PLAN_REVIEW if kind == "plan_review" else FAKE_DIAGNOSIS
        return [sys.executable, script, "--fake-role", spec.get("role", "")] + argv[1:]


@pytest.fixture(autouse=True)
def fake_claude(monkeypatch):
    monkeypatch.setitem(REGISTRY, "claude_cli", FakeClaude())
    monkeypatch.setattr("supervisor.capacity.require", lambda layout_, engine: None)
    yield
    for k in [k for k in os.environ if k.startswith("FAKE_")]:
        os.environ.pop(k, None)


def _write_routing(layout, text=ROUTING):
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(text, encoding="utf-8")


def _raise_plan(layout, sup):
    """Mint a plan for task T exactly as a stopped manager-level diagnosis would, by writing the diagnosis
    job record and feeding it to `diagnosis.ingest` directly -- the id this plan then carries is that job's
    own `attempt_id`, which is how `plans.ingest_plan_review` finds it back."""
    make_task(layout, "T", owned_paths=["src"], owner_role="engineer")
    tasks_mod.set_status(layout, "T", "IN_PROGRESS")
    tasks_mod.set_status(layout, "T", "BLOCKED", actor="escalation", note="retries stopped")
    rec = jobs_mod.write(layout, {"attempt_id": "T.d1", "task_id": "T", "adapter": "claude_cli", "phase": "RUNNING",
                                  "spec": {"kind": "diagnosis"}, "handle": {}, "diag_level": "manager",
                                  "diag_role": "senior_pm", "diag_signature": "s", "diag_issue": None})
    raw = {"kind": "diagnosis", "schema_version": 1, "action": "defer", "summary": "a helper step is missing",
          "blocked_on": "the helper must exist first",
          "plan": {"reason": "one task must run before this one", "operations": [
              {"op": "create_task", "task": {"id": "H", "title": "the helper", "objective": "write the helper",
                                             "owner_role": "engineer", "cost_category": "claude",
                                             "owned_paths": ["helper"]}},
              {"op": "add_dependency", "task": "T", "depends_on": ["H"]},
              {"op": "resume", "task": "T", "as": "ready"}]}}
    diagnosis.ingest(sup, rec, Result(status="COMPLETE", raw=raw))
    return "T.d1"


def _corrections_for(layout, task_id="T"):
    return [r for r in jobs_mod.for_task(layout, task_id)
           if (r.get("spec") or {}).get("kind") == "diagnosis" and r.get("diag_plan_id")]


def _drive_until(sup, predicate, timeout=25, pause=0.15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        sup.once()
        if predicate():
            return
        time.sleep(pause)
    raise AssertionError("condition never became true")


def _valid_correction(task_id, helper_id):
    return json.dumps({"reason": "corrected: one task must still run before this one", "operations": [
        {"op": "create_task", "task": {"id": helper_id, "title": "the real helper", "objective": "write it",
                                       "owner_role": "engineer", "cost_category": "claude",
                                       "owned_paths": [f"{helper_id}-root"]}},
        {"op": "add_dependency", "task": task_id, "depends_on": [helper_id]},
        {"op": "resume", "task": task_id, "as": "ready"}]})


def _invalid_correction(task_id):
    """An operation the checker's own shape rules refuse at `validate()` time -- a `create_task` missing
    its required fields -- never one that only an effect discovers while applying."""
    return json.dumps({"reason": "corrected", "operations": [
        {"op": "create_task", "task": {"id": "H3", "title": "incomplete"}},
        {"op": "resume", "task": task_id, "as": "ready"}]})


def _plan_review_jobs(layout, task_id, plan_id):
    return [r for r in jobs_mod.for_task(layout, task_id) if r.get("plan_review_plan") == plan_id]


# ------------------------------------------------------------------ case 1

def test_case1_revise_dispatches_a_correction_at_once_no_stall_no_issue_no_owner_item(layout):
    _write_routing(layout)
    sup = Supervisor(layout, sleep_s=0)
    plan_id = _raise_plan(layout, sup)
    hold = layout.root / "hold1"
    os.environ["FAKE_DIAGNOSIS_HOLD"] = str(hold)
    os.environ["FAKE_PLAN_REVIEW_DECISION"] = "REVISE"

    _drive_until(sup, lambda: len(_corrections_for(layout)) == 1)

    doc = plans.load_plan(layout, plan_id)
    assert doc["status"] == "refused"
    corrections = _corrections_for(layout)
    assert corrections[0]["diag_role"] == "senior_pm", "the proposing role, not the approver"
    assert corrections[0]["phase"] in jobs_mod.OPEN_PHASES, "still in flight, read while certainly still open"
    events = [json.loads(l) for l in layout.log.read_text(encoding="utf-8").splitlines()]
    assert not any(e["event"] == "stall_detected" for e in events), "no stall grace waited"
    assert not any(e["event"] == "issue_opened" for e in events), "no issue opened"
    assert inbox_mod.all_items(layout) == [], "no owner item"

    hold.write_text("go", encoding="utf-8")       # let the held session finish so it is not left dangling
    _drive_until(sup, lambda: jobs_mod.read(layout, corrections[0]["attempt_id"])["phase"] == "DONE")


# ------------------------------------------------------------------ case 2

def test_case2_the_corrections_brief_carries_the_refused_plan_and_the_findings(layout):
    _write_routing(layout)
    sup = Supervisor(layout, sleep_s=0)
    _raise_plan(layout, sup)
    hold = layout.root / "hold2"
    os.environ["FAKE_DIAGNOSIS_HOLD"] = str(hold)
    os.environ["FAKE_PLAN_REVIEW_DECISION"] = "REVISE"

    _drive_until(sup, lambda: len(_corrections_for(layout)) == 1)

    corrections = _corrections_for(layout)
    run_dir = Path(corrections[0]["spec"]["run_dir"])
    prompt = (run_dir / "prompt.md").read_text(encoding="utf-8")
    assert "the helper" in prompt, "the refused plan's own operations are quoted verbatim"
    assert "no, correct this" in prompt, "the approver's own finding message is quoted"
    assert "RF-16" in prompt, "the approver's own finding code is quoted"

    hold.write_text("go", encoding="utf-8")
    _drive_until(sup, lambda: jobs_mod.read(layout, corrections[0]["attempt_id"])["phase"] == "DONE")


# ------------------------------------------------------------------ case 3

def test_case3_a_corrected_plan_returns_to_the_approver_not_the_owner(layout):
    _write_routing(layout)
    sup = Supervisor(layout, sleep_s=0)
    plan_id = _raise_plan(layout, sup)
    os.environ["FAKE_PLAN_REVIEW_DECISION"] = "REVISE"
    os.environ["FAKE_DIAGNOSIS_ACTION"] = "defer"
    os.environ["FAKE_DIAGNOSIS_PLAN"] = _valid_correction("T", "H2")

    _drive_until(sup, lambda: bool((plans.load_plan(layout, plan_id) or {}).get("revisions")))

    # the corrected plan is `awaiting_approval` and a fresh review session was dispatched for it in the SAME
    # turn the correction's own revise() ran (`resume_plans` runs beside `reconcile` every tick) -- read back
    # and answered directly, exactly as `_raise_plan` above feeds the first diagnosis directly, rather than
    # racing a second live subprocess of the SAME role against the first one's stale decision.
    reviews = _plan_review_jobs(layout, "T", plan_id)
    assert len(reviews) == 2, "a fresh approval session for the corrected plan, beside the first"
    open_reviews = [r for r in reviews if r["phase"] in jobs_mod.OPEN_PHASES]
    assert len(open_reviews) == 1, "the first is already answered; the second is not yet collected"
    second = open_reviews[0]
    plans.ingest_plan_review(sup, second, Result(status="COMPLETE", raw={
        "kind": "plan_review", "schema_version": 1, "decision": "APPROVE", "findings": [],
        "summary": "chief_architect decides APPROVE"}))

    _drive_until(sup, lambda: plans.load_plan(layout, plan_id)["status"] == "applied")

    doc = plans.load_plan(layout, plan_id)
    assert len(doc["revisions"]) == 1
    assert inbox_mod.all_items(layout) == [], "the corrected plan went back to the approver, not the owner"
    assert all(r.get("plan_review_role") == "chief_architect" for r in reviews)
    assert (layout.tasks / "H2.yaml").exists(), "the corrected plan's own operation ran"


# ------------------------------------------------------------------ case 4

def test_case4a_a_second_revise_by_the_approver_reaches_the_owner_with_todays_choices(layout):
    _write_routing(layout)
    sup = Supervisor(layout, sleep_s=0)
    plan_id = _raise_plan(layout, sup)
    os.environ["FAKE_PLAN_REVIEW_DECISION"] = "REVISE"
    os.environ["FAKE_DIAGNOSIS_ACTION"] = "defer"
    os.environ["FAKE_DIAGNOSIS_PLAN"] = _valid_correction("T", "H2")

    _drive_until(sup, lambda: bool((plans.load_plan(layout, plan_id) or {}).get("revisions")))

    reviews = _plan_review_jobs(layout, "T", plan_id)
    open_reviews = [r for r in reviews if r["phase"] in jobs_mod.OPEN_PHASES]
    assert len(open_reviews) == 1, "the fresh review for the corrected plan, not yet collected"
    second = open_reviews[0]
    plans.ingest_plan_review(sup, second, Result(status="COMPLETE", raw={
        "kind": "plan_review", "schema_version": 1, "decision": "REVISE",
        "findings": [{"code": "RF-16", "message": "no, correct this too"}],
        "summary": "chief_architect decides REVISE again"}))

    doc = plans.load_plan(layout, plan_id)
    assert doc["status"] == "refused"
    assert len(doc.get("revisions") or []) == 1, "the one correction was already spent"
    assert len(_corrections_for(layout)) == 1, "no second correction dispatched"
    items = inbox_mod.all_items(layout)
    assert len(items) == 1
    item = items[0]
    assert "refused twice" in item["subject"].lower()
    ids = {c["id"] for c in item["choices"]}
    assert ids == {"cancel_task", "hold"}, "the same choices a twice-refused plan opens today"


def test_case4b_a_second_refusal_by_the_checker_reaches_the_owner_with_todays_choices(layout):
    _write_routing(layout)
    sup = Supervisor(layout, sleep_s=0)
    plan_id = _raise_plan(layout, sup)
    os.environ["FAKE_PLAN_REVIEW_DECISION"] = "REVISE"
    # the correction's own "fix" is itself invalid (an operation on a task that does not exist): the checker
    # refuses it, never the approver -- the code path this exercises (`diagnosis._defer_plan`'s own
    # is_correction branch) is untouched by this task's fix.
    os.environ["FAKE_DIAGNOSIS_ACTION"] = "defer"
    os.environ["FAKE_DIAGNOSIS_PLAN"] = _invalid_correction("T")

    _drive_until(sup, lambda: inbox_mod.all_items(layout) != [])

    doc = plans.load_plan(layout, plan_id)
    assert doc["status"] == "refused"
    assert doc.get("revisions"), "the correction ran and was refused again"
    items = inbox_mod.all_items(layout)
    assert len(items) == 1
    item = items[0]
    assert "refused twice" in item["subject"].lower()
    ids = {c["id"] for c in item["choices"]}
    assert ids == {"cancel_task", "hold"}
