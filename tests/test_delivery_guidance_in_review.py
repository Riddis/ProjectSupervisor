"""Owner guidance scoped to a delivery (inbox.add_guidance, resume != "review") used to reach only the next
delivery brief (packets.guidance_block). The review of the delivery produced under it never carried the same
text, so a reviewer could raise findings the owner had already narrowed away, and the owner was asked again.

tasks.record_delivery stamps every not-yet-stamped, owner-authored, delivery-scoped guidance entry with the
digest of the delivery it just recorded — the first moment that delivery exists. packets.review_brief shows a
stamped entry under its own heading, labelled as the owner's scope rather than a finding, in the review of that
delivery AND of every later one produced while it is still live: a `REVISE` round on its own retires nothing,
only a newer owner entry of the same scope does (tasks._supersede_owner_delivery_guidance), via inbox.add_guidance
or tasks.add_note(guidance=True). Guidance scoped to a review (resume == "review") is unaffected either way, and
guidance a diagnosis requeue writes (same scope, a different author) is never stamped or shown as the owner's.

Both lanes read one live set: whatever the next delivery brief shows as the owner's narrowing is what the review
of that delivery shows, so the worker is never handed scope the reviewer cannot see. That means the brief must
honour supersession too, and its own cap must never be the thing that drops the owner's live text."""
from supervisor import inbox, packets, store, tasks
from tests.conftest import make_task

DIGEST_1 = "1" * 64
DIGEST_2 = "2" * 64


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


def test_delivery_scoped_guidance_still_reaches_a_later_deliverys_review_while_live(layout):
    # A REVISE round on its own does not retire the owner's narrowing: the worker producing the second delivery
    # was still reading the same text (packets.guidance_block has no digest filter), so the review of that
    # second delivery must keep showing it too.
    task = _blocked_task(layout)
    inbox.add_guidance(layout, task.id, "H-001", "narrow this to the two named files", resume="task")
    task = tasks.record_delivery(layout, task.id, DIGEST_1, actor="test", paths=[])
    tasks.record_review(layout, task.id, DIGEST_1, "code_review", "REVISE",
                        findings=[{"id": "F-1", "category": "correctness", "blocking": True,
                                   "message": "m", "evidence": "e"}])

    task = tasks.record_delivery(layout, task.id, DIGEST_2, actor="test", paths=[])
    brief = packets.review_brief(layout, task, DIGEST_2, [], "code_review")

    assert "narrow this to the two named files" in brief
    assert packets.DELIVERY_GUIDANCE_HEADING in brief


def test_delivery_scoped_guidance_stops_once_a_newer_owner_entry_supersedes_it(layout):
    task = _blocked_task(layout)
    inbox.add_guidance(layout, task.id, "H-001", "narrow this to the two named files", resume="task")
    task = tasks.record_delivery(layout, task.id, DIGEST_1, actor="test", paths=[])
    tasks.record_review(layout, task.id, DIGEST_1, "code_review", "REVISE",
                        findings=[{"id": "F-1", "category": "correctness", "blocking": True,
                                   "message": "m", "evidence": "e"}])

    # The owner narrows further: this entry supersedes H-001, which has now done its job.
    inbox.add_guidance(layout, task.id, "H-002", "actually narrow it to just the one file", resume="task")
    task = tasks.record_delivery(layout, task.id, DIGEST_2, actor="test", paths=[])
    brief = packets.review_brief(layout, task, DIGEST_2, [], "code_review")

    assert "narrow this to the two named files" not in brief
    assert "actually narrow it to just the one file" in brief


def test_a_superseded_entry_is_gone_from_the_next_delivery_brief_as_well_as_the_review(layout):
    # The brief and the review must read one live set. Supersession is the only thing that retires an owner
    # entry, so the brief the next worker reads has to stop showing the retired text at the same moment the
    # review of that delivery does — otherwise the worker is narrowed by text no reviewer ever sees, which is
    # the desync in the other direction.
    task = _blocked_task(layout)
    inbox.add_guidance(layout, task.id, "H-001", "narrow this to the two named files", resume="task")
    task = tasks.record_delivery(layout, task.id, DIGEST_1, actor="test", paths=[])
    inbox.add_guidance(layout, task.id, "H-002", "actually narrow it to just the one file", resume="task")
    task = tasks.load(layout, task.id)

    brief = packets.delivery_brief(layout, task)

    assert "narrow this to the two named files" not in brief
    assert "actually narrow it to just the one file" in brief


def test_the_owners_live_guidance_outlasts_the_delivery_briefs_cap_on_other_authors(layout):
    # A diagnosis requeue (supervisor.diagnosis.ingest) appends a delivery-scope entry of its own with a role as
    # its author, and it appends after the owner's narrowing. The brief's last-three cap must bound those
    # entries without ever evicting the owner's live text, which the review of the same delivery keeps either
    # way; the owner's words are not something a cap keyed on recency gets to drop.
    task = _blocked_task(layout)
    inbox.add_guidance(layout, task.id, "H-001", "narrow this to the two named files", resume="task")

    def fn(doc):
        for i in range(1, 5):
            doc.setdefault("guidance", []).append({"at": store.now_iso(), "by": "chief_architect",
                                                   "text": f"requeue {i}: retry with the cached build output"})
    tasks._update(layout, task.id, fn)
    task = tasks.load(layout, task.id)

    brief = packets.delivery_brief(layout, task)

    assert "narrow this to the two named files" in brief
    for i in (2, 3, 4):
        assert f"requeue {i}: retry with the cached build output" in brief
    assert "requeue 1: retry with the cached build output" not in brief      # the cap still bounds those
    assert brief.index("narrow this to the two named files") < brief.index("requeue 2: retry")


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


def test_delivery_scoped_guidance_is_never_capped_even_when_several_entries_share_one_digest(layout):
    # A new owner entry supersedes every earlier one (see the cases above), so the public writers never let more
    # than one owner delivery-scope entry stay live at once. But `_guidance_items`'s own last-three-per-scope cap
    # reads the whole `guidance` list with no digest filter, and nothing stops several unsuperseded entries from
    # sharing one digest by construction (an owner add_note, an owner REQUEUE and a diagnosis requeue can all
    # land before the one record_delivery call that stamps them, since a requeue returns before record_delivery
    # is reached) — the oldest, typically the owner's original narrowing, would be the one such a cap drops.
    # Exercised directly against the stamped document rather than through the writers that happen not to
    # produce it today, so the absence of a cap is a property of the review-building code, not an accident of
    # how many entries the current writers ever leave live.
    task = _blocked_task(layout)

    def fn(doc):
        doc["guidance"] = [{"at": store.now_iso(), "by": "owner", "scope": "delivery", "digest": DIGEST_1,
                            "text": f"owner note {i}"} for i in range(1, 5)]
    tasks._update(layout, task.id, fn)
    task = tasks.record_delivery(layout, task.id, DIGEST_1, actor="test", paths=[])

    brief = packets.review_brief(layout, task, DIGEST_1, [], "code_review")

    for i in range(1, 5):
        assert f"owner note {i}" in brief


def test_guidance_from_a_diagnosis_requeue_is_never_shown_as_the_owners_delivery_scope(layout):
    # A diagnosis requeue (supervisor.diagnosis.ingest) appends guidance with no `scope` of its own (so it
    # defaults to "delivery", same as the owner's) and a `by` naming the manager or architect role, never the
    # owner. It must never reach the review labelled as the owner's narrowing.
    task = _blocked_task(layout)

    def fn(doc):
        doc.setdefault("guidance", []).append({"at": store.now_iso(), "by": "chief_architect",
                                               "text": "retry with the cached build output"})
    tasks._update(layout, task.id, fn)

    task = tasks.record_delivery(layout, task.id, DIGEST_1, actor="test", paths=[])
    brief = packets.review_brief(layout, task, DIGEST_1, [], "code_review")

    assert "retry with the cached build output" not in brief
    assert packets.DELIVERY_GUIDANCE_HEADING not in brief
