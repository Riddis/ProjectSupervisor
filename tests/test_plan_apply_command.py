"""`plan.apply`: the one queued route onto `plans.apply` (ruling 3d of the project's own authority record,
restated in neutral terms). The route rule and the identity rule both apply to it, the same way they already
apply to `task.approve` -- applying a plan is the owner's own signature, so neither a job's own command nor a
non-owner actor may do it, and the same command from an owner actor applies it, inside whichever lock is held
when `commands.apply_all` runs."""
from __future__ import annotations

from supervisor import commands, plans, store, tasks as tasks_mod
from supervisor.loop import Supervisor
from tests.conftest import make_task


def _propose_class_a(layout, plan_id="T1.d1"):
    make_task(layout, "T0", status="NOT_STARTED", owned_paths=["x"])
    make_task(layout, "T1", status="BLOCKED", deps=["T0"], owned_paths=["x"])
    doc = {"plan_schema": 1, "id": plan_id, "subject": {"task": "T1"}, "reason": "repair this task",
          "expected_rev": {"T1": 1},
          "operations": [{"op": "remove_dependency", "task": "T1", "depends_on": ["T0"]},
                         {"op": "resume", "task": "T1", "as": "ready"}]}
    result = plans.propose(layout, doc, by="diagnosis")
    assert result["status"] == "awaiting_approval"
    return plan_id


def test_plan_apply_is_refused_from_a_job_route_naming_it_and_opens_one_issue(layout):
    plan_id = _propose_class_a(layout)
    before = store.read(plans.path_for(layout, plan_id))
    commands.submit(layout, "plan.apply", {"plan_id": plan_id}, actor="owner", job_id="T1.a1")
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is False
    assert "route rule" in outcome["error"] and "T1.a1" in outcome["error"] and "plan.apply" in outcome["error"]
    assert store.read(plans.path_for(layout, plan_id)) == before
    issues = list(layout.issues.glob("I-*.yaml"))
    assert len(issues) == 1
    assert "plan.apply" in issues[0].read_text(encoding="utf-8")


def test_plan_apply_is_refused_from_a_non_owner_actor(layout):
    plan_id = _propose_class_a(layout)
    before = store.read(plans.path_for(layout, plan_id))
    commands.submit(layout, "plan.apply", {"plan_id": plan_id}, actor="engineer", job_id=None)
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is False
    assert "identity rule" in outcome["error"] and "engineer" in outcome["error"]
    assert store.read(plans.path_for(layout, plan_id)) == before


def test_plan_apply_from_an_owner_actor_applies(layout):
    plan_id = _propose_class_a(layout)
    commands.submit(layout, "plan.apply", {"plan_id": plan_id}, actor="owner", job_id=None)
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is True, outcome.get("error")
    assert outcome["result"]["status"] == "applied"
    assert tasks_mod.load(layout, "T1").status.value == "READY"


def test_plan_apply_from_owner_ui_applies_too(layout):
    """`owner-<channel>` is an owner identity, not only the bare `owner` string."""
    plan_id = _propose_class_a(layout)
    commands.submit(layout, "plan.apply", {"plan_id": plan_id}, actor="owner-ui", job_id=None)
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is True, outcome.get("error")


def test_cli_plan_apply_queues_when_the_loop_holds_the_lock(layout, monkeypatch):
    from typer.testing import CliRunner

    from supervisor.cli import app
    from supervisor.locks import FileLock
    monkeypatch.delenv("SUPERVISOR_ATTEMPT", raising=False)
    plan_id = _propose_class_a(layout)
    lock = FileLock(layout.lock, owner="test-loop").acquire()
    try:
        runner = CliRunner()
        r = runner.invoke(app, ["plan", "apply", plan_id])
        assert r.exit_code == 0, r.output
        assert "queued" in r.output
    finally:
        lock.release()
    assert store.read(plans.path_for(layout, plan_id))["status"] == "awaiting_approval", \
        "nothing applied the plan while a lock-holder was never asked to"
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is True, outcome.get("error")


def test_propose_then_owner_plan_apply_stalls_and_the_sweep_still_resumes_it(layout, monkeypatch):
    """`plan.apply` reaches `plans.apply` directly, never through the owner's own typed `apply_plan` choice (no
    `_open_owner_choice` item is ever opened for this route) -- so a plan above class A that stalls mid-apply on
    this route must still carry the approval a resumption later asks for. A class-B plan (a create_task, never A)
    that stalls once on a hand-applied, owner-identity `plan.apply`, then finishes clean through `resume_plans`."""
    make_task(layout, "T1", status="BLOCKED", owned_paths=["."])
    plan_id = "T1.handapply"
    doc = {"plan_schema": 1, "id": plan_id, "subject": {"task": "T1"}, "reason": "repair this task",
          "expected_rev": {"T1": 1},
          "operations": [{"op": "create_task", "task": {"id": "T2", "title": "T2", "objective": "o",
                                                          "owner_role": "engineer", "cost_category": "deterministic",
                                                          "artifacts": ["x"], "tests": ["t"], "actions": ["a"],
                                                          "acceptance": "ok"}},
                         {"op": "resume", "task": "T1", "as": "ready"}]}
    proposed = plans.propose(layout, doc, by="diagnosis")
    assert proposed["status"] == "awaiting_approval"
    assert plans.authority(proposed, tasks_mod.load_all(layout), layout) == plans.CLASS_B

    real = plans._EFFECTS["resume"]
    calls = {"n": 0}

    def flaky(layout_, op, plan_doc):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash")
        return real(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, "resume", flaky)

    commands.submit(layout, "plan.apply", {"plan_id": plan_id}, actor="owner", job_id=None)
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is True, outcome.get("error")
    assert outcome["result"]["status"] == "applying", "the crash should leave it applying, not applied"
    stalled = store.read(plans.path_for(layout, plan_id))
    assert stalled.get("approval"), ("the owner's own hand-apply route left no record of what promotion is -- a "
                                     "resumption above class A would find none to ask about")
    assert stalled["approval"]["class"] == plans.CLASS_B

    acted = plans.resume_plans(Supervisor(layout, sleep_s=0))
    assert acted == [plan_id]
    result = store.read(plans.path_for(layout, plan_id))
    assert result["status"] == "applied"
    assert tasks_mod.load(layout, "T1").status.value == "READY"


def test_cli_plan_apply_applies_immediately_when_no_lock_is_held(layout, monkeypatch):
    from typer.testing import CliRunner

    from supervisor.cli import app
    monkeypatch.delenv("SUPERVISOR_ATTEMPT", raising=False)
    plan_id = _propose_class_a(layout)
    runner = CliRunner()
    r = runner.invoke(app, ["plan", "apply", plan_id])
    assert r.exit_code == 0, r.output
    assert "applied" in r.output
    assert store.read(plans.path_for(layout, plan_id))["status"] == "applied"
