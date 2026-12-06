"""The route rule and the identity rule for the four queued kinds that carry a task to a terminal status or sign
a delivery (`task.deliver`, `task.verify`, `task.review`, `task.approve`), for an `inbox.answer` that would do the
same through a typed choice or an approval item, and for the six owner-only effects a choice may apply.

Neither rule is a boundary against a deliberate actor: the route rule refuses a command *tagged* as a job's own
(the accidental path -- an agent session that inherited the job's own attempt marker the ordinary way); a session
that deliberately clears that marker is tagged interactive before either rule ever runs, and is not what either
of these refusals sees. No test below claims otherwise, and none asserts that a job *cannot* reach these kinds --
only that a command tagged as one is refused."""
from __future__ import annotations

import json

import pytest
import yaml

from supervisor import commands, inbox as inbox_mod, plans as plans_mod, tasks as tasks_mod
from supervisor.cli import app
from supervisor.loop import Supervisor
from tests.conftest import make_task

DIGEST = "a" * 64
OWNER_ONLY_OPS = ["apply_plan", "cancel_plan", "cancel_task", "hold", "release_hold", "diagnose_now"]


def _op_for(name: str) -> dict:
    key = "plan" if name in ("apply_plan", "cancel_plan") else "task"
    return {"op": name, key: "T1" if key == "task" else "ghost-plan"}


def _owner_class_plan(layout):
    """An `apply_plan` choice whose own class is `owner` (a `create_task` with `cost_category: paid`) --
    the shape `inbox.answer()` resolves a bare `APPLY_PLAN` keyword against, same as `choice: apply_plan`
    (`inbox.py:234-236`)."""
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])
    doc = {"plan_schema": 1, "id": "T1.d1", "subject": {"task": "T1"}, "reason": "repair",
          "expected_rev": {"T1": tasks_mod.load(layout, "T1").rev},
          "operations": [{"op": "create_task", "task": {"id": "T2", "title": "T2", "objective": "o",
                                                         "owner_role": "engineer", "cost_category": "paid",
                                                         "owned_paths": ["x"]}},
                         {"op": "resume", "task": "T1", "as": "ready"}]}
    plans_mod.propose(layout, doc, by="senior_pm", proposer_role="senior_pm")
    plans_mod.resume_plans(Supervisor(layout, sleep_s=0))
    p = plans_mod.load_plan(layout, doc["id"])
    assert p["status"] == "awaiting_approval" and p["owner_item"]
    return doc["id"], inbox_mod.load(layout, p["owner_item"])


# ------------------------------------------------------------------ the route rule (decision 2a): job-tagged
# task.verify/review/deliver/approve, and an inbox.answer naming a choice or answering an approval item


def _delivered_task(layout, human="required", reviewer=()):
    make_task(layout, "T", human=human, reviewer=list(reviewer))
    tasks_mod.set_status(layout, "T", "IN_PROGRESS")
    tasks_mod.record_delivery(layout, "T", DIGEST, actor="loop", paths=[])


@pytest.mark.parametrize("kind,payload", [
    ("task.deliver", {"task_id": "T", "digest": "b" * 64}),
    ("task.verify", {"task_id": "T", "digest": DIGEST, "ok": True}),
    ("task.review", {"task_id": "T", "digest": DIGEST, "role": "code_review", "verdict": "ACCEPT"}),
    ("task.approve", {"task_id": "T", "digest": DIGEST}),
])
def test_the_four_queued_kinds_are_refused_from_a_job_route_naming_it_and_open_one_issue(layout, kind, payload):
    _delivered_task(layout, reviewer=["code_review"])
    before = tasks_mod.load(layout, "T").model_dump()
    commands.submit(layout, kind, payload, actor="owner", job_id="T.a1")
    outcomes = commands.apply_all(layout)
    [outcome] = outcomes
    assert outcome["ok"] is False
    assert "route rule" in outcome["error"] and "T.a1" in outcome["error"] and kind in outcome["error"]
    assert tasks_mod.load(layout, "T").model_dump() == before
    issues = list(layout.issues.glob("I-*.yaml"))
    assert len(issues) == 1
    assert kind in issues[0].read_text(encoding="utf-8")


@pytest.mark.parametrize("kind,payload", [
    ("task.deliver", {"task_id": "T", "digest": "b" * 64}),
    ("task.verify", {"task_id": "T", "digest": DIGEST, "ok": True}),
    ("task.review", {"task_id": "T", "digest": DIGEST, "role": "code_review", "verdict": "ACCEPT"}),
    ("task.approve", {"task_id": "T", "digest": DIGEST}),
])
def test_the_same_four_kinds_still_work_applied_interactively(layout, kind, payload):
    _delivered_task(layout, reviewer=["code_review"])
    commands.submit(layout, kind, payload, actor="owner", job_id=None)
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is True, outcome.get("error")
    assert list(layout.issues.glob("I-*.yaml")) == []


# ------------------------------------------------------------------ a job-tagged task.set_status carrying `force`:
# not one of the four kinds above, but the same reason the route rule refuses them applies verbatim -- nothing in
# the framework needs a forced status from a job, and the actor a job-tagged command claims (the default or an
# explicit role) satisfies `set_status(force=True)`'s own identity check the same way an owner actor would, which
# is exactly the accidental route the rule exists to close


@pytest.mark.parametrize("actor", ["owner", "engineer"])
def test_a_job_tagged_set_status_with_force_is_refused_from_a_job_route_naming_it_and_open_one_issue(layout, actor):
    make_task(layout, "T5", status="IN_PROGRESS")
    before = tasks_mod.load(layout, "T5").model_dump()
    commands.submit(layout, "task.set_status", {"task_id": "T5", "status": "COMPLETE", "force": True,
                                                "note": "ship it"}, actor=actor, job_id="T5.a1")
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is False
    assert "route rule" in outcome["error"] and "T5.a1" in outcome["error"] and "task.set_status" in outcome["error"]
    assert "owner runs it interactively instead" in outcome["error"]
    after = tasks_mod.load(layout, "T5").model_dump()
    assert after == before and after["forced"] is None
    issues = list(layout.issues.glob("I-*.yaml"))
    assert len(issues) == 1
    assert "task.set_status" in issues[0].read_text(encoding="utf-8")


def test_a_job_tagged_set_status_without_force_is_still_accepted(layout):
    make_task(layout, "T6", status="NOT_STARTED")
    commands.submit(layout, "task.set_status", {"task_id": "T6", "status": "IN_PROGRESS"}, actor="owner", job_id="T6.a1")
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is True, outcome.get("error")
    assert tasks_mod.load(layout, "T6").status.value == "IN_PROGRESS"
    assert list(layout.issues.glob("I-*.yaml")) == []


def test_inbox_answer_with_a_typed_choice_is_refused_from_a_job_route(layout):
    make_task(layout, "T1", status="BLOCKED")
    item = inbox_mod.create(layout, for_role="owner", subject="s", summary="body", task_id="T1",
                            choices=[{"id": "hold", "effect": {"op": "hold", "task": "T1"}}])
    commands.submit(layout, "inbox.answer", {"item_id": item["id"], "choice": "hold",
                                             "choices_digest": item["choices_digest"]}, actor="owner", job_id="T1.a1")
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is False
    assert "route rule" in outcome["error"] and "T1.a1" in outcome["error"]
    assert inbox_mod.load(layout, item["id"])["status"] == "open"
    assert not tasks_mod.load(layout, "T1").held


def test_inbox_answer_naming_a_choice_by_its_own_keyword_is_refused_from_a_job_route(layout):
    """`inbox.answer()` maps a bare keyword equal to a choice id onto that same choice (`inbox.py:234-236`): a
    job-tagged `response: 'APPLY_PLAN'` with the item's own `choices_digest` and no `choice` key names the
    identical typed choice as `choice: apply_plan`, and the route rule must see it the same way, for an
    owner-class plan item and for a diagnosis-shaped decision item."""
    pid, item = _owner_class_plan(layout)
    commands.submit(layout, "inbox.answer", {"item_id": item["id"], "response": "APPLY_PLAN",
                                             "choices_digest": item["choices_digest"]}, actor="owner", job_id="T1.a1")
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is False
    assert "route rule" in outcome["error"] and "T1.a1" in outcome["error"]
    after = plans_mod.load_plan(layout, pid)
    assert after["status"] == "awaiting_approval"
    assert not (layout.tasks / "T2.yaml").exists()
    assert inbox_mod.load(layout, item["id"])["status"] == "open"

    make_task(layout, "T3", status="BLOCKED")
    decision = inbox_mod.create(layout, for_role="owner", subject="s", summary="body", task_id="T3",
                                choices=[{"id": "hold", "effect": {"op": "hold", "task": "T3"}}])
    commands.submit(layout, "inbox.answer", {"item_id": decision["id"], "response": "HOLD",
                                             "choices_digest": decision["choices_digest"]},
                    actor="owner", job_id="T3.a1")
    [outcome2] = commands.apply_all(layout)
    assert outcome2["ok"] is False
    assert "route rule" in outcome2["error"] and "T3.a1" in outcome2["error"]
    assert inbox_mod.load(layout, decision["id"])["status"] == "open"
    assert not tasks_mod.load(layout, "T3").held


def test_inbox_answer_naming_a_choice_by_keyword_through_supervisor_cmd_is_refused_from_a_job_route(layout, monkeypatch):
    """The same keyword spelling, queued the way a process job's own argv actually invokes it: `supervisor cmd
    inbox.answer --payload ...` with `SUPERVISOR_ATTEMPT` set tags the command as that job's own before the
    route rule ever sees it (`cli.py:740`'s own default actor, `owner`, is not a human typing it)."""
    from typer.testing import CliRunner
    pid, item = _owner_class_plan(layout)
    monkeypatch.setenv("SUPERVISOR_ATTEMPT", "T1.a1")
    r = CliRunner().invoke(app, ["cmd", "inbox.answer", "--payload",
                                json.dumps({"item_id": item["id"], "response": "APPLY_PLAN",
                                           "choices_digest": item["choices_digest"]})])
    out = json.loads(r.output)
    assert out["ok"] is False
    assert "route rule" in out["error"] and "T1.a1" in out["error"]
    after = plans_mod.load_plan(layout, pid)
    assert after["status"] == "awaiting_approval"
    assert not (layout.tasks / "T2.yaml").exists()
    assert inbox_mod.load(layout, item["id"])["status"] == "open"


def test_inbox_answer_of_an_approval_item_is_refused_from_a_job_route(layout):
    _delivered_task(layout)
    tasks_mod.record_verification(layout, "T", DIGEST, ok=True)
    tasks_mod.advance(layout, "T")
    item = inbox_mod.create(layout, for_role="owner", subject="Approve delivery: T", summary="needs approval",
                            kind=inbox_mod.APPROVAL_KIND, allowed_responses=inbox_mod.APPROVAL_RESPONSES,
                            from_="loop", task_id="T", approval_digest=DIGEST)
    commands.submit(layout, "inbox.answer", {"item_id": item["id"], "response": "ACCEPT"},
                    actor="owner", job_id="T.a1")
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is False
    assert "route rule" in outcome["error"] and "T.a1" in outcome["error"]
    assert tasks_mod.load(layout, "T").status.value == "WAITING_FOR_HUMAN"
    assert tasks_mod.load(layout, "T").delivery.approvals == []


# ------------------------------------------------------------------ the keyword check reads nothing `inbox.answer()`
# itself reads: this pins that it still refuses everything that function would apply by keyword, over the same
# item and the same response, so the two cannot quietly disagree as either one changes


@pytest.mark.parametrize("allowed_responses", [None, [], ["HOLD"], ["OTHER"]])
def test_the_route_rules_keyword_check_is_a_superset_of_inboxs_own_resolution(layout, allowed_responses):
    """Whatever `inbox.answer()` itself resolves a bare keyword onto (it alone decides, from the item's own
    `allowed_responses`, whether a given `allowed_responses` widens or narrows that), the route rule's own check
    -- which reads only the item's carried choice ids, not `allowed_responses` -- refuses it too: it never misses
    what the inbox would actually apply by keyword."""
    kwargs = {} if allowed_responses is None else {"allowed_responses": allowed_responses}
    make_task(layout, "T9", status="BLOCKED")
    item = inbox_mod.create(layout, for_role="owner", subject="s", summary="body", task_id="T9",
                            choices=[{"id": "hold", "effect": {"op": "hold", "task": "T9"}}], **kwargs)
    route_rule_refuses = commands._names_a_carried_choice_by_keyword(item, "HOLD")
    answered = inbox_mod.answer(layout, item["id"], response="HOLD", by="owner",
                                choices_digest=item.get("choices_digest"))
    inbox_applied_it_by_keyword = answered.get("answer", {}).get("choice") == "hold"
    if inbox_applied_it_by_keyword:
        assert route_rule_refuses, "the route rule must refuse whatever inbox.answer() itself applies by keyword"


# ------------------------------------------------------------------ controls: the widened keyword check must not
# refuse a route the route rule has never touched


def test_prose_that_merely_opens_with_a_carried_keyword_is_not_refused_from_a_job_route(layout):
    """A job's answer that begins with a carried choice's own keyword but is not just that word is prose, not a
    typed choice, on an item that does carry that choice -- the one shape where the route rule's check and
    `inbox.answer()`'s own resolution could otherwise diverge silently."""
    make_task(layout, "T4", status="BLOCKED")
    item = inbox_mod.create(layout, for_role="owner", subject="s", summary="body", task_id="T4",
                            choices=[{"id": "hold", "effect": {"op": "hold", "task": "T4"}}])
    commands.submit(layout, "inbox.answer", {"item_id": item["id"], "response": "HOLD until Monday"},
                    actor="owner", job_id="T4.a1")
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is True, outcome.get("error")
    assert inbox_mod.load(layout, item["id"])["status"] == "answered"
    assert not tasks_mod.load(layout, "T4").held


def test_an_item_whose_choices_do_not_carry_the_answered_keyword_is_still_the_plain_answer(layout):
    """A keyword that is not one of this item's own derived ids is not a choice this item carries, whatever the
    item offers elsewhere: the plain-answer path the keyword resolution must not widen."""
    make_task(layout, "T1", status="BLOCKED")
    item = inbox_mod.create(layout, for_role="owner", subject="s", summary="body", task_id="T1",
                            choices=[{"id": "hold", "effect": {"op": "hold", "task": "T1"}}])
    commands.submit(layout, "inbox.answer", {"item_id": item["id"], "response": "CANCEL"},
                    actor="owner", job_id="T1.a1")
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is True, outcome.get("error")
    assert inbox_mod.load(layout, item["id"])["status"] == "answered"
    assert not tasks_mod.load(layout, "T1").held


def test_ok_on_a_task_bound_question_still_leaves_the_task_in_progress(layout):
    make_task(layout, "T", status="IN_PROGRESS", human="required", owned_paths=["x"])
    item = inbox_mod.create(layout, for_role="engineer", subject="q", summary="q", kind="question",
                            from_="loop", task_id="T")
    commands.submit(layout, "inbox.answer", {"item_id": item["id"], "response": "OK"},
                    actor="engineer", job_id="T.a1")
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is True, outcome.get("error")
    assert tasks_mod.load(layout, "T").status.value == "IN_PROGRESS"


def test_an_interactive_approval_answer_with_no_job_marker_still_completes_as_the_owner(layout):
    _delivered_task(layout)
    tasks_mod.record_verification(layout, "T", DIGEST, ok=True)
    tasks_mod.advance(layout, "T")
    item = inbox_mod.create(layout, for_role="owner", subject="Approve delivery: T", summary="needs approval",
                            kind=inbox_mod.APPROVAL_KIND, allowed_responses=inbox_mod.APPROVAL_RESPONSES,
                            from_="loop", task_id="T", approval_digest=DIGEST)
    commands.submit(layout, "inbox.answer", {"item_id": item["id"], "response": "ACCEPT"},
                    actor="owner", job_id=None)
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is True, outcome.get("error")
    t = tasks_mod.load(layout, "T")
    assert t.status.value == "COMPLETE"
    [approval] = t.delivery.approvals
    assert approval.actor_class == "owner"


def test_a_jobs_free_text_answer_to_a_plain_question_is_still_allowed(layout):
    """An agent answering a question put to its own role is not an owner effect, and the route rule does not
    touch it -- only a typed choice or an approval-kind item does."""
    item = inbox_mod.create(layout, for_role="engineer", subject="a question for the role", summary="ok?",
                            kind="question", from_="loop")
    commands.submit(layout, "inbox.answer", {"item_id": item["id"], "response": "yes, proceed"},
                    actor="engineer", job_id="X.a1")
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is True, outcome.get("error")
    assert inbox_mod.load(layout, item["id"])["status"] == "answered"


# ------------------------------------------------------------------ the identity rule (decision 2b): task.approve,
# inbox.apply_approval, and the six owner-only effects, all refused from a non-owner actor


def test_task_approve_is_refused_from_a_non_owner_actor(layout):
    _delivered_task(layout)
    tasks_mod.record_verification(layout, "T", DIGEST, ok=True)
    tasks_mod.advance(layout, "T")
    commands.submit(layout, "task.approve", {"task_id": "T", "digest": DIGEST}, actor="engineer", job_id=None)
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is False
    assert "identity rule" in outcome["error"] and "engineer" in outcome["error"]
    t = tasks_mod.load(layout, "T")
    assert t.status.value == "WAITING_FOR_HUMAN"
    assert t.delivery.approvals == []


def test_inbox_apply_approval_is_refused_from_a_non_owner_actor(layout):
    _delivered_task(layout)
    tasks_mod.record_verification(layout, "T", DIGEST, ok=True)
    tasks_mod.advance(layout, "T")
    item = inbox_mod.create(layout, for_role="owner", subject="Approve delivery: T", summary="needs approval",
                            kind=inbox_mod.APPROVAL_KIND, allowed_responses=inbox_mod.APPROVAL_RESPONSES,
                            from_="loop", task_id="T", approval_digest=DIGEST)
    inbox_mod.answer(layout, item["id"], "ACCEPT", by="engineer")
    t = tasks_mod.load(layout, "T")
    assert t.status.value == "WAITING_FOR_HUMAN"
    assert t.delivery.approvals == []
    log_tail = (layout.log).read_text(encoding="utf-8").splitlines()[-5:]
    assert any("approval_refused" in line and "engineer" in line for line in log_tail)


@pytest.mark.parametrize("op_name", OWNER_ONLY_OPS)
def test_each_owner_only_effect_is_refused_from_a_non_owner_actor(layout, op_name):
    make_task(layout, "T1", status="BLOCKED")
    before = tasks_mod.load(layout, "T1").model_dump()
    item = inbox_mod.create(layout, for_role="owner", subject="s", summary="body", task_id="T1",
                            choices=[{"id": op_name, "effect": _op_for(op_name)}])
    inbox_mod.answer(layout, item["id"], choice=op_name, choices_digest=item["choices_digest"], by="engineer")
    assert tasks_mod.load(layout, "T1").model_dump() == before
    answered = inbox_mod.load(layout, item["id"])
    applied = answered["choice_applied"]
    assert applied["ok"] is False
    assert "identity rule" in applied["error"] and "engineer" in applied["error"]
    assert applied.get("reopened")
    assert inbox_mod.load(layout, applied["reopened"])["status"] == "open"


# ------------------------------------------------------------------ the command-line route that must keep working


def test_cli_verify_and_review_still_work_for_a_human_and_record_more_than_a_role_label(layout, monkeypatch):
    from typer.testing import CliRunner
    monkeypatch.delenv("SUPERVISOR_ATTEMPT", raising=False)
    _delivered_task(layout, reviewer=["code_review"])
    runner = CliRunner()
    r = runner.invoke(app, ["task", "verify", "T", DIGEST])
    assert r.exit_code == 0, r.output
    t = tasks_mod.load(layout, "T")
    assert t.delivery.verification.ok is True
    assert t.delivery.verification.actor_class == "owner"
    log_tail = layout.log.read_text(encoding="utf-8").splitlines()
    assert any('"event": "verification"' in line and '"actor": "owner"' in line for line in log_tail)

    r = runner.invoke(app, ["task", "review", "T", DIGEST, "code_review", "ACCEPT"])
    assert r.exit_code == 0, r.output
    log_tail = layout.log.read_text(encoding="utf-8").splitlines()
    assert any('"event": "review"' in line and '"actor": "owner"' in line for line in log_tail)


# ------------------------------------------------------------------ the two recorded fields


def test_verification_review_delivery_and_approval_records_carry_route_and_actor_class(layout):
    _delivered_task(layout, reviewer=["code_review"])
    t = tasks_mod.load(layout, "T")
    assert t.delivery.route == "loop" and t.delivery.actor_class == "other"

    tasks_mod.record_verification(layout, "T", DIGEST, ok=True, actor="loop")
    t = tasks_mod.load(layout, "T")
    assert t.delivery.verification.route == "loop" and t.delivery.verification.actor_class == "other"

    tasks_mod.record_review(layout, "T", DIGEST, "code_review", "ACCEPT", actor="loop")
    t = tasks_mod.load(layout, "T")
    [review] = t.delivery.reviews
    assert review.route == "loop" and review.actor_class == "other"

    tasks_mod.advance(layout, "T")
    commands.submit(layout, "task.approve", {"task_id": "T", "digest": DIGEST}, actor="owner", job_id=None)
    commands.apply_all(layout)
    t = tasks_mod.load(layout, "T")
    [approval] = t.delivery.approvals
    assert approval.route == "interactive" and approval.actor_class == "owner"


# ------------------------------------------------------------------ control: this project's own handover shape
# (gate.set / gate.ack / task.import), none of which is a kind the new refusal above touches, keeps working


def test_the_handover_shape_still_queues_gate_set_gate_ack_and_task_import_cleanly(layout, monkeypatch):
    """A tool outside this worktree queues `gate.set` job-tagged as `handover`, acks it interactively as
    `owner-ui`, and queues `task.import` with no job tag of its own while a loop holds the lock, applying it on
    the loop's own next turn. None of these three kinds gained a refusal here."""
    from supervisor import testing, verify as verify_mod
    (layout.state / "tasks_seed.yaml").write_text(yaml.safe_dump({"tasks": [
        {"id": "T2", "phase": 0, "title": "n", "objective": "o", "owner_role": "engineer",
         "artifacts": ["n.txt"], "owned_paths": ["n.txt"], "cost_category": "claude"}]}), encoding="utf-8")
    monkeypatch.setenv("SUPERVISOR_ATTEMPT", "H.a1")
    since = verify_mod.log_offset(layout)
    before = verify_mod.authority_surfaces_snapshot(layout)
    commands.submit(layout, "gate.set", {"gate_id": "G0", "status": "PASSED", "evidence": []}, actor="handover",
                    job_id="H.a1")
    [o1] = commands.apply_all(layout)
    assert o1["ok"] is True, o1.get("error")
    commands.submit(layout, "gate.ack", {"gate_id": "G0"}, actor="owner-ui", job_id=None)
    [o2] = commands.apply_all(layout)
    assert o2["ok"] is True, o2.get("error")
    with testing.loop_lock(layout):
        s = commands.submit_or_apply(layout, "task.import",
                                     {"seed": "state/tasks_seed.yaml", "update_contracts": []}, "handover")
    assert s.get("queued")
    [o3] = commands.apply_all(layout)
    assert o3["ok"] is True, o3.get("error")
    assert (layout.tasks / "T2.yaml").exists()
    assert verify_mod.authority_surface_violations(layout, before, since) == []
