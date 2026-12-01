"""Whether an answered item can ever complete a task's approval is decided by the item's own declared `kind`,
read before the answer's wording is looked up at all -- not after. Today the lookup runs first: a recognised
acceptance word (`OK`, `ACCEPT`, ...) on an item that was never an approval slips past the kind check entirely,
because that check only runs when the word is *not* recognised. Unrecognised free text on the same item was
always kept as a note; a recognised word must be kept as one too, whatever digest the item happens to resolve."""
from __future__ import annotations

from supervisor import inbox as inbox_mod, tasks as tasks_mod
from tests.conftest import make_task

DIGEST = "a" * 64


def _delivered_waiting(layout, tid="T", human="required"):
    make_task(layout, tid, human=human)
    tasks_mod.set_status(layout, tid, "IN_PROGRESS")
    tasks_mod.record_delivery(layout, tid, DIGEST, actor="loop", paths=[])
    tasks_mod.record_verification(layout, tid, DIGEST, ok=True)
    tasks_mod.advance(layout, tid)
    assert tasks_mod.load(layout, tid).status.value == "WAITING_FOR_HUMAN"


def _approval_card(layout, tid="T", digest=DIGEST, **extra):
    return inbox_mod.create(layout, for_role="owner", subject=f"Approve delivery: {tid}", summary="needs approval",
                            kind=inbox_mod.APPROVAL_KIND, allowed_responses=inbox_mod.APPROVAL_RESPONSES,
                            from_="loop", task_id=tid, approval_digest=digest, **extra)


# ---------------------------------------------------------------- the regression itself: kind before the token


def test_a_recognised_token_on_an_item_that_is_not_an_approval_records_no_approval(layout):
    """Fails at a head where the token is looked up before the kind: `OK` is a recognised word, so today it
    signs the delivery this plain question never asked about."""
    _delivered_waiting(layout)
    item = inbox_mod.create(layout, for_role="owner", subject="a plain question", summary="can I proceed?",
                            kind="question", from_="loop", task_id="T")
    answered = inbox_mod.answer(layout, item["id"], "OK", by="owner")
    assert answered["status"] == "answered"
    assert answered["answer"]["response"] == "OK"               # kept as the note it is
    t = tasks_mod.load(layout, "T")
    assert t.status.value == "WAITING_FOR_HUMAN"
    assert t.delivery.approvals == []


def test_the_same_owner_answer_on_an_approval_kind_item_of_the_same_task_completes_it(layout):
    _delivered_waiting(layout)
    question = inbox_mod.create(layout, for_role="owner", subject="a plain question", summary="can I proceed?",
                                kind="question", from_="loop", task_id="T")
    inbox_mod.answer(layout, question["id"], "OK", by="owner")   # the question is answered first; it is not a verdict
    assert tasks_mod.load(layout, "T").status.value == "WAITING_FOR_HUMAN"
    approval = _approval_card(layout)
    inbox_mod.answer(layout, approval["id"], "ACCEPT", by="owner")
    t = tasks_mod.load(layout, "T")
    assert t.status.value == "COMPLETE"
    assert [a.digest for a in t.delivery.approvals] == [DIGEST]


# ---------------------------------------------------------------- the two live cases: framework-opened items,
# both read `kind` the same way a loop-opened approval item does


def test_a_diagnosis_style_decision_item_answered_with_a_token_records_no_approval(layout):
    """The shape `diagnosis.route_to_owner` opens (`kind=DECISION_KIND`, free text allowed), on a task already
    WAITING_FOR_HUMAN on its current digest for an unrelated reason."""
    _delivered_waiting(layout)
    item = inbox_mod.create(layout, for_role="owner", subject="Decision needed: T",
                            summary="how do you want to proceed?", kind=inbox_mod.DECISION_KIND,
                            allowed_responses=list(inbox_mod.DECISION_RESPONSES), free_text=True,
                            from_="escalation", task_id="T")
    inbox_mod.answer(layout, item["id"], "OK", by="owner")
    t = tasks_mod.load(layout, "T")
    assert t.status.value == "WAITING_FOR_HUMAN"
    assert t.delivery.approvals == []


def test_a_loop_style_residue_question_answered_with_a_token_records_no_approval(layout):
    """The shape the loop opens for residue left exactly as found on a rejected delivery (`kind="question"`),
    on a task already WAITING_FOR_HUMAN on its current digest for an unrelated reason."""
    _delivered_waiting(layout)
    item = inbox_mod.create(layout, for_role="owner", subject="Residue left on T",
                            summary="unowned paths left as found", kind="question", from_="loop", task_id="T",
                            extra={"residue_left": ["x"]})
    inbox_mod.answer(layout, item["id"], "ACCEPT", by="owner")
    t = tasks_mod.load(layout, "T")
    assert t.status.value == "WAITING_FOR_HUMAN"
    assert t.delivery.approvals == []


# ---------------------------------------------------------------- regression guard: the four shapes the answer
# path already excludes stay excluded, each read from the freshly loaded task


def test_an_item_carrying_an_attempt_is_still_not_an_approval_target(layout):
    _delivered_waiting(layout)
    item = _approval_card(layout, attempt_id="T.a1.s1")
    inbox_mod.answer(layout, item["id"], "ACCEPT", by="owner")
    t = tasks_mod.load(layout, "T")
    assert t.status.value == "WAITING_FOR_HUMAN"
    assert t.delivery.approvals == []


def test_a_task_whose_human_approval_is_none_is_still_not_an_approval_target(layout):
    make_task(layout, "T", human="none")
    tasks_mod.set_status(layout, "T", "IN_PROGRESS")
    tasks_mod.set_status(layout, "T", "WAITING_FOR_HUMAN")        # reached without ever needing an approval
    item = _approval_card(layout, digest=None)
    inbox_mod.answer(layout, item["id"], "ACCEPT", by="owner")
    assert tasks_mod.load(layout, "T").delivery.approvals == []


def test_a_task_with_no_delivery_digest_is_still_not_an_approval_target(layout):
    make_task(layout, "T", human="required")
    tasks_mod.set_status(layout, "T", "IN_PROGRESS")
    tasks_mod.set_status(layout, "T", "WAITING_FOR_HUMAN")        # no delivery was ever recorded
    item = _approval_card(layout, digest=None)
    inbox_mod.answer(layout, item["id"], "ACCEPT", by="owner")
    assert tasks_mod.load(layout, "T").delivery.approvals == []


def test_a_task_that_is_not_waiting_for_human_is_still_not_an_approval_target(layout):
    make_task(layout, "T", human="required")
    tasks_mod.set_status(layout, "T", "IN_PROGRESS")
    tasks_mod.record_delivery(layout, "T", DIGEST, actor="loop", paths=[])
    item = _approval_card(layout, digest=None)
    inbox_mod.answer(layout, item["id"], "ACCEPT", by="owner")
    t = tasks_mod.load(layout, "T")
    assert t.status.value == "IN_PROGRESS"
    assert t.delivery.approvals == []


# ---------------------------------------------------------------- no field is added anywhere by this change


def test_an_approval_kind_item_opened_mid_attempt_completes_on_the_digest_resolved_at_the_answer(layout):
    """Nothing stamps `approval_digest` onto an item at creation: one opened while the task is still
    IN_PROGRESS carries no such field at all, through delivery and verification, and still completes the task
    later on whatever digest the loop recorded at ingestion -- resolved only when the item is answered."""
    make_task(layout, "T", human="required")
    tasks_mod.set_status(layout, "T", "IN_PROGRESS")
    item = inbox_mod.create(layout, for_role="owner", subject="Approve delivery: T", summary="needs approval",
                            kind=inbox_mod.APPROVAL_KIND, allowed_responses=inbox_mod.APPROVAL_RESPONSES,
                            from_="loop", task_id="T")
    assert "approval_digest" not in item
    tasks_mod.record_delivery(layout, "T", DIGEST, actor="loop", paths=[])
    tasks_mod.record_verification(layout, "T", DIGEST, ok=True)
    tasks_mod.advance(layout, "T")
    assert tasks_mod.load(layout, "T").status.value == "WAITING_FOR_HUMAN"
    assert "approval_digest" not in inbox_mod.load(layout, item["id"])
    inbox_mod.answer(layout, item["id"], "ACCEPT", by="owner")
    t = tasks_mod.load(layout, "T")
    assert t.status.value == "COMPLETE"
    assert [a.digest for a in t.delivery.approvals] == [DIGEST]
