"""The 2.12.0 migration for a plan's approval digest: an `apply_plan` approval now binds to the operations it
approves, not only the plan's name, so an owner item opened before this release — and the plan document behind
it — carry neither the digest nor the approval record the applier now re-checks on every entry. The migration
stamps both, once, for an item it can safely touch without asking (still `open`, nobody has answered it yet).
An item already answered before this release has nothing left to protect -- it is left exactly as it is; a
still-open item with no digest at all is the shape `inbox._apply_plan_effect`'s own forward-only path
(`tests/test_inbox_choices.py`) stamps and re-opens, on its own next answer, when the migration has not already
run."""
from __future__ import annotations

import pytest

from supervisor import inbox, migrations, plans, store, template
from supervisor.paths import Layout
from tests.conftest import make_task


@pytest.fixture
def layout(tmp_path, monkeypatch):
    """A project stamped from the template (not the bare `layout` fixture): `migrations.run` needs project.yaml,
    which only a stamped project carries."""
    monkeypatch.delenv("SUPERVISOR_ROOT", raising=False)
    target = tmp_path / "demo"
    template.stamp(target, name="Demo Project")
    return Layout(target)


def _propose_and_offer(layout, plan_id="P1"):
    make_task(layout, "T1", status="BLOCKED", owned_paths=["."])
    doc = {"plan_schema": plans.PLAN_SCHEMA, "id": plan_id, "subject": {"task": "T1"}, "reason": "repair this task",
          "expected_rev": {"T1": 1}, "operations": [{"op": "resume", "task": "T1", "as": "ready"}]}
    plans.propose(layout, doc)
    item = inbox.create(layout, for_role="owner", subject="s", summary="body", task_id="T1",
                        choices=[{"id": "apply_plan", "effect": {"op": "apply_plan", "plan": plan_id}}])
    store.update(plans.path_for(layout, plan_id), lambda d: {**d, "owner_item": item["id"]})
    return item


def test_an_open_pre_release_item_is_stamped_idempotently(layout):
    item = _propose_and_offer(layout)
    assert "operations_digest" not in item["choices"][0]["effect"]
    plan_before = plans.load_plan(layout, "P1")
    assert "approval" not in plan_before

    notes = migrations.run(layout)
    assert any("P1" in n for n in notes)

    plan_after = plans.load_plan(layout, "P1")
    digest = plans.operations_digest(plan_after["operations"], plan_after["expected_rev"])
    assert plan_after["approval"] == {"item": item["id"], "operations_digest": digest}
    stamped_item = inbox.load(layout, item["id"])
    assert stamped_item["choices"][0]["effect"]["operations_digest"] == digest
    assert stamped_item["choices_digest"] == plans.choices_digest(stamped_item["choices"])

    assert migrations.run(layout) == []                             # idempotent: nothing left to stamp


def test_an_answered_item_is_left_for_the_applier_to_stamp_and_reopen(layout):
    """The migration only touches an item still `open` -- nothing the owner has already been shown is rewritten
    underneath them. An item already answered before this release (set directly, not through `inbox.answer`,
    which would itself exercise the new forward-only path this migration exists beside) leaves its plan with no
    `approval`: there is nothing left to protect on a closed item, and `inbox._apply_plan_effect`'s own
    forward-only path is what would stamp and re-open a *still-open* one on its next attempt
    (see test_inbox_choices.py)."""
    item = _propose_and_offer(layout)
    store.update(inbox.path_for(layout, item["id"]), lambda d: {**d, "status": "answered"})

    notes = migrations.run(layout)
    assert notes == []
    assert "approval" not in plans.load_plan(layout, "P1")


def test_a_plan_already_carrying_an_approval_is_left_alone(layout):
    item = _propose_and_offer(layout)
    store.update(plans.path_for(layout, "P1"), lambda d: {**d, "approval": {"item": item["id"],
                                                                             "operations_digest": "already-set"}})
    assert migrations.run(layout) == []
    assert plans.load_plan(layout, "P1")["approval"]["operations_digest"] == "already-set"
