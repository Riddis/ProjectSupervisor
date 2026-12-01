"""an owner answer that is not one of a decision item's three keywords (REQUEUE/CANCEL/DEFER) must not park
the task with nothing watching it; an idle alert must name every non-terminal task waiting, not only three
statuses, and must not fire for a task the owner is deliberately holding or for one whose dispatch is merely
waiting on capacity; an open idle alert must close itself once the set it named moves, and a later idle period
must still be able to raise its own; a review that cannot be dispatched for capacity must leave a reason behind,
not fail silently."""
import json
import time

import pytest

from supervisor import inbox, jobs, review, tasks
from supervisor._vendor.contract import CapacityDeferred
from supervisor.loop import Supervisor
from supervisor.models.task import TaskStatus
from tests.conftest import make_task
from tests.test_exception_route_and_checkpoints import fake_claude  # noqa: F401  (fixture)
from tests.test_no_silent_failures import Recorder


def events(layout, name: str) -> list[dict]:
    """The structured log records of one event name, parsed from state/log.jsonl."""
    log = layout.state / "log.jsonl"
    if not log.exists():
        return []
    lines = log.read_text(encoding="utf-8").splitlines()
    return [r for r in (json.loads(ln) for ln in lines if ln.strip()) if r.get("event") == name]


def _stopped_task(layout, tid, status, minutes_ago):
    make_task(layout, tid)
    tasks.set_status(layout, tid, "IN_PROGRESS")
    tasks.set_status(layout, tid, status, note="left here by something that routes nothing")
    return time.time() + minutes_ago * 60


# ---- scenario 1: a free-text or DEFER answer must not park the task silently


@pytest.mark.parametrize("token", ["a", "DEFER"])
def test_free_text_or_defer_answer_leaves_the_task_visibly_waiting_on_the_owner(layout, token):
    tid = f"T-{token}"
    stop_at = _stopped_task(layout, tid, "BLOCKED", minutes_ago=15)
    item = inbox.create(layout, for_role="owner", subject="s", summary="s", kind=inbox.DECISION_KIND,
                        allowed_responses=list(inbox.DECISION_RESPONSES), task_id=tid)
    inbox.answer(layout, item["id"], token)
    assert tasks.load(layout, tid).status == TaskStatus.BLOCKED       # neither answer resumes the task

    sup = Supervisor(layout, sleep_s=0)
    sup.sweep_stalled(now=stop_at + 7 * 24 * 3600)                    # a week later

    still_waiting = [i for i in inbox.open_items(layout, "owner") if i.get("task_id") == tid]
    assert still_waiting, (
        f"{tid}: a week after a {token!r} answer, the task must still be listed as waiting on the owner "
        "(an open or re-opened item), never silent")
    assert set(inbox.DECISION_RESPONSES) <= set(still_waiting[0].get("allowed_responses") or []), (
        "the task must still be reachable with a real way to act (REQUEUE/CANCEL/DEFER)"
    )


@pytest.mark.usefixtures("fake_claude")
def test_free_text_answer_parks_the_task_with_nothing_watching_when_the_reopen_cannot_be(layout, monkeypatch):
    """The fresh decision item a free-text/DEFER answer tries to open can itself fail (the owner's inbox is at its
    per-role cap): the guarantee that the task stays watched must not depend on that create() succeeding."""
    tid = "T-cap"
    stop_at = _stopped_task(layout, tid, "BLOCKED", minutes_ago=15)
    item = inbox.create(layout, for_role="owner", subject="s", summary="s", kind=inbox.DECISION_KIND,
                        allowed_responses=list(inbox.DECISION_RESPONSES), task_id=tid)
    with monkeypatch.context() as m:
        m.setattr(inbox, "MAX_OPEN_PER_ROLE", 0)      # simulate the owner's inbox already at its cap
        inbox.answer(layout, item["id"], "a")
    assert tasks.load(layout, tid).status == TaskStatus.BLOCKED           # the free-text answer did not resume it
    answered = inbox.all_items(layout)
    [answered_item] = [i for i in answered if i["id"] == item["id"]]
    assert not answered_item.get("applied", {}).get("reopened"), "the reopen must have failed (cap simulated as 0)"
    assert events(layout, "decision_reopen_full"), (
        "a reopen that cannot happen for want of room in the inbox must be logged, not swallowed silently"
    )

    sup = Recorder(layout)
    acted = sup.sweep_stalled(now=stop_at + 7 * 24 * 3600)                # a week later, cap no longer simulated
    assert tid in acted, (
        f"{tid}: a free-text answer whose reopen could not happen must still leave the stall sweep treating the "
        "task as unresolved, never silently skipped for good"
    )


# ---- scenario 2: the idle alert must name every waiting status and skip an owner hold


def _in_status(layout, tid, status):
    make_task(layout, tid)
    tasks.set_status(layout, tid, "IN_PROGRESS")
    if status != "IN_PROGRESS":
        tasks.set_status(layout, tid, status)


def test_idle_alert_names_every_non_terminal_status_and_skips_an_owner_hold(layout):
    _in_status(layout, "A", "IN_PROGRESS")
    _in_status(layout, "B", "WAITING_FOR_REVIEW")
    _in_status(layout, "C", "WAITING_FOR_HUMAN")
    _in_status(layout, "D", "BLOCKED")
    _in_status(layout, "E", "FAILED")
    make_task(layout, "H")
    tasks.hold(layout, "H", actor="owner", note="held for now")        # the owner's own call, not a stall

    sup = Supervisor(layout, sleep_s=0)
    now = time.time()
    assert sup.alert_if_idle(now=now) is None                          # idle clock starts
    assert sup.alert_if_idle(now=now + 60) is None                     # not long enough yet
    item = sup.alert_if_idle(now=now + 3600)
    assert item is not None
    text = item["summary"] + (item.get("detail") or "")
    for tid, status in (("A", "IN_PROGRESS"), ("B", "WAITING_FOR_REVIEW"), ("C", "WAITING_FOR_HUMAN"),
                         ("D", "BLOCKED"), ("E", "FAILED")):
        assert f"{tid} {status}" in text, f"the idle alert must name {tid} ({status}) and what it waits for"
    assert f"H {TaskStatus.BLOCKED.value}" not in text, "a task the owner holds is not the pipeline's problem"
    assert not (set(item.get("allowed_responses") or []) & {"ACCEPT", "REJECT", "MODIFY", "REDO"}), (
        "the idle alert must carry no approve/reject buttons: none of them does anything for 'nothing can run'"
    )


def test_idle_alert_is_not_raised_for_an_owner_hold_alone(layout):
    make_task(layout, "H")
    tasks.hold(layout, "H", actor="owner", note="held for now")
    sup = Supervisor(layout, sleep_s=0)
    now = time.time()
    for bump in (0, 60, 3600, 2 * 3600):
        assert sup.alert_if_idle(now=now + bump) is None, (
            "a task the owner is holding must never raise the idle alert by itself"
        )


# ---- scenario 2b: a capacity-deferred dispatch is not idle, and an open alert withdraws when its subject moves


def test_idle_alert_is_not_raised_for_a_capacity_held_dispatch(layout):
    """A job record the launch gate itself is holding for lack of capacity will resume on its own once the
    window resets; that is a deferred dispatch, not a stall, and must never be read as idle while the reset it
    names is still ahead -- the exact shape of the bug this guards: fired 20 minutes into a 29-minute hold."""
    _in_status(layout, "A", "IN_PROGRESS")
    jobs.prepare(layout, "A", "A.a1", "claude_cli", {})
    now = time.time()
    jobs.set_phase(layout, "A.a1", "PREPARED", held="capacity: no capacity available until later",
                   held_reset_epoch=now + 29 * 60)

    sup = Supervisor(layout, sleep_s=0)
    for bump in (0, 60, 20 * 60):
        assert sup.alert_if_idle(now=now + bump) is None, (
            "a dispatch deferred for capacity must never raise the idle alert while its own named reset is "
            "still ahead"
        )


def test_capacity_hold_past_its_named_reset_alerts_once(layout):
    """A capacity hold with no expiry would make a real stall permanently invisible: once the reset it named
    has passed (plus the stall grace) and the record is still held, it is a stall again, exactly as any other
    held reason already is, and the idle alert -- its only other watcher -- becomes eligible once more."""
    _in_status(layout, "A", "IN_PROGRESS")
    jobs.prepare(layout, "A", "A.a1", "claude_cli", {})
    now = time.time()
    jobs.set_phase(layout, "A.a1", "PREPARED", held="capacity: no capacity available until later",
                   held_reset_epoch=now - 2 * 3600)                # named reset already long past

    sup = Supervisor(layout, sleep_s=0)
    grace = sup._stall_grace()
    assert sup.alert_if_idle(now=now) is None                      # idle clock starts: the hold no longer exempts it
    item = sup.alert_if_idle(now=now + 2 * grace)
    assert item is not None, "a capacity hold whose named reset has passed must alert, the same as any stall"
    assert sup.alert_if_idle(now=now + 2 * grace + 1) is None, "the same stuck set raises exactly one alert"


def test_open_idle_alert_closes_when_a_named_task_moves_and_a_later_one_can_still_open(layout):
    _in_status(layout, "A", "WAITING_FOR_REVIEW")
    _in_status(layout, "B", "WAITING_FOR_REVIEW")
    sup = Supervisor(layout, sleep_s=0)
    now = time.time()
    assert sup.alert_if_idle(now=now) is None                              # idle clock starts
    first = sup.alert_if_idle(now=now + 3600)
    assert first is not None
    assert inbox.load(layout, first["id"])["status"] == "open"

    tasks.set_status(layout, "A", "COMPLETE", actor="owner", note="done", force=True)   # a named task moved
    assert sup.alert_if_idle(now=now + 3660) is None
    assert inbox.load(layout, first["id"])["status"] != "open", (
        "an alert whose subject moved must withdraw itself, not sit open forever"
    )
    assert events(layout, "idle_alert_closed"), "the withdrawal must be logged"

    # B alone is still stuck: a fresh idle period, after its own grace, may raise its own alert again —
    # the first one being closed must never hold the alert shut for good.
    base = now + 3660
    assert sup.alert_if_idle(now=base) is None
    second = sup.alert_if_idle(now=base + 3600)
    assert second is not None and second["id"] != first["id"], (
        "a second idle period, once the first alert is closed, must be able to raise a new one"
    )


# ---- scenario 3: a review deferred for capacity must leave a logged, visible reason


def test_review_dispatch_deferred_for_capacity_logs_a_reason(layout, monkeypatch):
    make_task(layout, "T", reviewer=["code_review"])
    tasks.set_status(layout, "T", "IN_PROGRESS")
    tasks.record_delivery(layout, "T", "d" * 64, actor="test", paths=["T.txt"])
    tasks.record_verification(layout, "T", "d" * 64, True, detail="ok")
    tasks.advance(layout, "T")                                          # -> WAITING_FOR_REVIEW

    def deny(layout_, engine):
        raise CapacityDeferred(0.0, "no capacity")
    monkeypatch.setattr("supervisor.capacity.require", deny)

    sup = Supervisor(layout, sleep_s=0)
    out = review.dispatch(sup, tasks.load(layout, "T"), "code_review")
    assert out is None
    assert events(layout, "review_deferred"), (
        "a review deferred for capacity must leave one logged, visible reason behind, not fail silently"
    )
