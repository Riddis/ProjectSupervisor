"""Owner guidance scoped to a delivery (inbox.add_guidance, resume != "review") used to reach only the next
delivery brief (packets.guidance_block). The review of the delivery produced under it never carried the same
text, so a reviewer could raise findings the owner had already narrowed away, and the owner was asked again.

tasks.record_delivery now stamps every not-yet-stamped delivery-scoped guidance entry with the digest of the
delivery it just recorded — the one that guidance produced. packets.review_brief shows a delivery-scoped entry
only in the review of the digest it is stamped with, labelled as the owner's scope rather than a finding; a
later delivery's own digest will not match, so that review never repeats it. Guidance scoped to a review
(resume == "review") is unaffected either way."""
from supervisor import inbox, packets, tasks
from tests.conftest import make_task

DIGEST_1 = "1" * 64
DIGEST_2 = "2" * 64
DIGEST_3 = "3" * 64
DIGEST_4 = "4" * 64


def _blocked_task(layout, tid="T"):
    make_task(layout, tid, reviewer=["code_review"])
    tasks.set_status(layout, tid, "IN_PROGRESS")
    tasks.set_status(layout, tid, "BLOCKED", note="owner decision needed")
    return tasks.load(layout, tid)


def test_delivery_scoped_guidance_reaches_the_review_of_the_delivery_it_produced(layout):
    task = _blocked_task(layout)
    inbox.add_guidance(layout, task.id, "H-001", "narrow this to the two named files", resume="task")

    task = tasks.record_delivery(layout, task.id, DIGEST_1, actor="test", paths=[])
    brief = packets.review_brief(layout, task, DIGEST_1, [], "code_review")

    assert "narrow this to the two named files" in brief
    assert packets.DELIVERY_GUIDANCE_HEADING in brief
    assert "owner" in brief[brief.index(packets.DELIVERY_GUIDANCE_HEADING):].lower()
    # labelled as scope, never folded into a finding's own vocabulary
    assert '"category"' not in brief[brief.index(packets.DELIVERY_GUIDANCE_HEADING):brief.index("## Result contract")]


def test_delivery_scoped_guidance_does_not_reach_a_later_deliverys_review(layout):
    task = _blocked_task(layout)
    inbox.add_guidance(layout, task.id, "H-001", "narrow this to the two named files", resume="task")
    task = tasks.record_delivery(layout, task.id, DIGEST_1, actor="test", paths=[])
    tasks.record_review(layout, task.id, DIGEST_1, "code_review", "REVISE",
                        findings=[{"id": "F-1", "category": "correctness", "blocking": True,
                                   "message": "m", "evidence": "e"}])

    task = tasks.record_delivery(layout, task.id, DIGEST_2, actor="test", paths=[])
    brief = packets.review_brief(layout, task, DIGEST_2, [], "code_review")

    assert "narrow this to the two named files" not in brief


def test_review_scoped_guidance_is_unaffected(layout):
    task = _blocked_task(layout)
    task = tasks.record_delivery(layout, task.id, DIGEST_1, actor="test", paths=[])
    inbox.add_guidance(layout, task.id, "H-002", "judge only the renamed function", resume="review",
                       digest=DIGEST_1)
    task = tasks.load(layout, task.id)

    delivery_brief = packets.delivery_brief(layout, task)
    review_brief = packets.review_brief(layout, task, DIGEST_1, [], "code_review")

    assert "judge only the renamed function" not in delivery_brief
    assert "judge only the renamed function" in review_brief
    assert packets.REVIEW_GUIDANCE_HEADING in review_brief


def test_delivery_scoped_guidance_outlives_the_shared_recency_cap(layout):
    task = _blocked_task(layout)
    inbox.add_guidance(layout, task.id, "H-001", "narrow this to the two named files", resume="task")
    task = tasks.record_delivery(layout, task.id, DIGEST_1, actor="test", paths=[])
    tasks.record_review(layout, task.id, DIGEST_1, "code_review", "REVISE",
                        findings=[{"id": "F-1", "category": "correctness", "blocking": True,
                                   "message": "m", "evidence": "e"}])

    # Three more delivery-scoped entries, each stamped with its own later digest, land after it — more than the
    # last-three-per-scope cap `_guidance_items` applies when a scope is read without filtering by digest first.
    for item_id, text, digest in (("H-002", "later note two", DIGEST_2),
                                  ("H-003", "later note three", DIGEST_3),
                                  ("H-004", "later note four", DIGEST_4)):
        inbox.add_guidance(layout, task.id, item_id, text, resume="task")
        task = tasks.record_delivery(layout, task.id, digest, actor="test", paths=[])
        tasks.record_review(layout, task.id, digest, "code_review", "REVISE",
                            findings=[{"id": "F-1", "category": "correctness", "blocking": True,
                                       "message": "m", "evidence": "e"}])

    brief = packets.review_brief(layout, task, DIGEST_1, [], "code_review")

    assert "narrow this to the two named files" in brief
