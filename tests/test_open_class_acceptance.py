"""A review budget that stops because the rounds keep finding new ground, rather than repeating what an
earlier round already named, is a question about the acceptance itself — not another requeue for the owner to
answer. `escalation._apply` must tell the two shapes apart: the same blocker id landing again and again still
takes today's straight-to-owner route; the last two rounds each raising a blocker id no earlier round raised
instead escalates to the architect level (the escalation role) with a scope question, and never opens an owner
inbox item for it. One escalation per task, however many later rounds repeat the pattern — not one per round.

The second half is a plain function test of the later-round review instruction: the same instruction a
delivery review's later rounds already carry must be available to a round that is not tied to one task's own
delivery digest at all, for a release review's own rounds."""
import yaml

from supervisor import escalation, inbox as inbox_mod, jobs as jobs_mod, packets, tasks
from tests.conftest import make_task
from tests.test_escalation import FakeSupervisor


class _DedupFakeSupervisor(FakeSupervisor):
    """`FakeSupervisor` never writes to the job store at all, which is fine for every other escalation test —
    but `diagnosis.dispatch`'s own once-per-(task, signature, level) dedup (`already()`) reads that store, so a
    test of the dedup itself needs a diagnosis dispatch to actually land there, the same way the real
    `Supervisor.dispatch` always does before returning."""

    def dispatch(self, task, adapter_name, note="dispatch", **kw):
        rec = super().dispatch(task, adapter_name, note=note, **kw)
        if kw.get("kind") == "diagnosis":
            jobs_mod.write(self.layout, {"attempt_id": rec["attempt_id"], "task_id": task.id, "adapter": adapter_name,
                                         "phase": "RUNNING", "spec": {"kind": "diagnosis"}, "handle": {},
                                         **(kw.get("extra") or {})})
        return rec


def _round(layout, task_id, digest, finding_id, role="code_review"):
    tasks.record_delivery(layout, task_id, digest)
    tasks.record_review(layout, task_id, digest, role, "REVISE",
                        findings=[{"id": finding_id, "category": "correctness", "blocking": True,
                                   "message": f"finding {finding_id}", "evidence": "x:1"}])


def test_repeating_the_same_blocker_id_keeps_todays_straight_to_owner_route(layout):
    """Case 2: three rounds, every round naming the same blocker id — no new ground anywhere — must still
    reach the owner directly, exactly as before this fix."""
    make_task(layout, "T", reviewer=["code_review"])
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    _round(layout, "T", "d1", "F-A")
    escalation.record_failure(sup, "T", "review", "round 1: finding F-A")
    _round(layout, "T", "d2", "F-A")
    escalation.record_failure(sup, "T", "review", "round 2: finding F-A again")
    _round(layout, "T", "d3", "F-A")
    outcome = escalation.record_failure(sup, "T", "review", "round 3: finding F-A yet again")
    assert outcome["action"] == "escalate"
    assert not sup.diagnoses, "a repeated blocker id must not reach the architect level"
    items = inbox_mod.open_items(layout, "owner")
    assert items, "a repeated blocker id must still reach the owner, exactly as before this fix"


def test_a_new_blocker_id_in_each_of_the_last_two_rounds_escalates_to_the_architect_not_the_owner(layout):
    """Case 1: the review budget is spent and the last two rounds each raised a blocker id no earlier round
    had raised — the open-class acceptance shape. This must reach the escalation role (architect level)
    with a scope question naming the unchanged ground, and must open no owner inbox item for it."""
    make_task(layout, "T", reviewer=["code_review"])
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    _round(layout, "T", "d1", "F-A")
    escalation.record_failure(sup, "T", "review", "round 1: finding F-A")
    _round(layout, "T", "d2", "F-B")
    escalation.record_failure(sup, "T", "review", "round 2: finding F-B, new ground")
    _round(layout, "T", "d3", "F-C")
    outcome = escalation.record_failure(sup, "T", "review", "round 3: finding F-C, new ground again")
    assert outcome["action"] == "escalate"
    assert not inbox_mod.open_items(layout, "owner"), "the open-class pattern must open no owner item"
    assert sup.diagnoses, "the open-class pattern must reach a diagnosis session at the architect level"
    last = sup.diagnoses[-1]
    assert last["extra"]["diag_level"] == "architect"
    prompt = last["task"].job.prompt
    assert "closed" in prompt.lower() and ("list" in prompt.lower() or "test" in prompt.lower())
    assert "F-B" in prompt and "F-C" in prompt


def test_the_scope_question_is_asked_once_per_task_not_once_per_round(layout):
    """Case 3: a fourth round, still new ground, must reuse the same architect-level session rather than
    opening a second one — and must still open no owner item."""
    make_task(layout, "T", reviewer=["code_review"])
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = _DedupFakeSupervisor(layout)
    _round(layout, "T", "d1", "F-A")
    escalation.record_failure(sup, "T", "review", "round 1: finding F-A")
    _round(layout, "T", "d2", "F-B")
    escalation.record_failure(sup, "T", "review", "round 2: finding F-B, new ground")
    _round(layout, "T", "d3", "F-C")
    escalation.record_failure(sup, "T", "review", "round 3: finding F-C, new ground again")
    assert len(sup.diagnoses) == 1
    _round(layout, "T", "d4", "F-D")
    escalation.record_failure(sup, "T", "review", "round 4: finding F-D, new ground yet again")
    assert len(sup.diagnoses) == 1, "the second occurrence must not open a second architect session"
    assert not inbox_mod.open_items(layout, "owner")


def test_a_task_with_no_reviewer_and_no_review_budget_is_unaffected(layout):
    """Case 4: a plain verification exhaustion (no reviewer involved at all) must be routed exactly as before
    — the open-class check is scoped to a spent REVIEW budget and must never run for any other cause."""
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "verification", "problem one")
    escalation.record_failure(sup, "T", "verification", "problem two")
    outcome = escalation.record_failure(sup, "T", "verification", "problem three")
    assert outcome["action"] == "escalate"
    assert sup.diagnoses and sup.diagnoses[-1]["extra"]["diag_level"] == "manager"


def test_an_unavailable_architect_lane_still_reaches_the_owner(layout):
    """`diagnosis.dispatch` returns None not only when a question is already open for this task (that case
    returns the existing record instead) but also when the architect lane itself cannot run it — disabled,
    missing from the adapter registry, or out of capacity. The open-class route must not read that None as
    nothing left to do: the owner still has to hear, the same way `diagnosis.ingest`'s own `architect` action
    falls back to the owner when its next dispatch comes back empty."""
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(yaml.safe_dump({"escalation": {"diagnosis": False}}))
    make_task(layout, "T", reviewer=["code_review"])
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    _round(layout, "T", "d1", "F-A")
    escalation.record_failure(sup, "T", "review", "round 1: finding F-A")
    _round(layout, "T", "d2", "F-B")
    escalation.record_failure(sup, "T", "review", "round 2: finding F-B, new ground")
    _round(layout, "T", "d3", "F-C")
    outcome = escalation.record_failure(sup, "T", "review", "round 3: finding F-C, new ground again")
    assert outcome["action"] == "escalate"
    assert not sup.diagnoses, "the architect lane is disabled; no diagnosis session can have been dispatched"
    items = inbox_mod.open_items(layout, "owner")
    assert items, "an unavailable architect lane must still reach the owner rather than go silent"


def test_the_later_round_instruction_reaches_a_release_review_too():
    """The later-round review instruction must not be stranded inside the single-task delivery review packet:
    the same text is available through a function that takes only a round number, for a release review's own
    rounds (over a whole candidate head, never one task's delivery digest)."""
    assert packets.round_instruction(1) == packets.ROUND_1_INSTRUCTION
    assert packets.round_instruction(2) == packets.LATER_ROUND_INSTRUCTION
    assert packets.ROUND_1_INSTRUCTION in packets.release_review_round_block(1)
    assert packets.LATER_ROUND_INSTRUCTION in packets.release_review_round_block(2)
    assert packets.LATER_ROUND_INSTRUCTION in packets.release_review_round_block(5)
