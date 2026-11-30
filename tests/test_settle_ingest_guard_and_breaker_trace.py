"""`settle()`'s own `self.ingest(rec, result)` call was the one adapter-result boundary with no guard of its
own: an exception raised while turning a finished job into task records (a review verdict, a revision
dispatch, ...) used to propagate straight out of `settle()` into the loop's own error budget, charged exactly
like a bug in `once()` itself. Worse, whatever `ingest()` had already written to the task before it raised (a
review verdict, say) was written again on every later tick, since a job that never reaches DONE is handed to
`ingest()` again on the very next `settle()`.

Separately, the loop's own "5 errors in 10 minutes" breaker used to stop with a bare BLOCKED heartbeat: no log
event of the trip itself, no owner item naming what kept failing.

Every example below is synthetic: no project name, task id, finding id or real credential."""
from supervisor import escalation, inbox as inbox_mod, jobs as jobs_mod, runtime, tasks
from supervisor.adapters import REGISTRY
from supervisor.adapters.base import Result
from supervisor.loop import Supervisor
from supervisor.models.task import TaskStatus
from tests.conftest import make_task

INJECTED_ERROR = "boom: a deterministic bug with nothing to do with any credential pattern"
# The fix's own bound (`loop.MAX_INGEST_ERRORS`) when present; a plain upper limit otherwise, so this test can
# still run (and fail cleanly on behaviour, not on a missing name) at the start commit.
MAX_INGEST_ERRORS = getattr(__import__("supervisor.loop", fromlist=["x"]), "MAX_INGEST_ERRORS", 3)


def _review_task(layout, tid):
    make_task(layout, tid, reviewer=("code_review",))
    tasks.set_status(layout, tid, "IN_PROGRESS")
    tasks.record_delivery(layout, tid, "d" * 64, actor="test", paths=[f"{tid}.txt"])
    tasks.record_verification(layout, tid, "d" * 64, True, detail="ok")
    tasks.advance(layout, tid)                               # -> WAITING_FOR_REVIEW
    return tasks.load(layout, tid).delivery.digest


def _open_revise_review(layout, tid, digest):
    attempt_id = f"{tid}.a2"
    run_dir = layout.runs / tid / attempt_id
    run_dir.mkdir(parents=True, exist_ok=True)
    jobs_mod.prepare(layout, tid, attempt_id, "claude_cli", {"kind": "review", "run_dir": str(run_dir)},
                     review_role="code_review", review_digest=digest)
    jobs_mod.set_phase(layout, attempt_id, "RUNNING")
    return attempt_id


def _other_task(layout, tid):
    """A plain python job, unrelated to the broken record, that must keep completing while it is stuck."""
    from supervisor.adapters import python as pyad

    @pyad.job("settle_guard_write_artifact")
    def _write(root, run_dir, **_):
        (root / f"{tid}.txt").write_text("ok")
        return {"status": "COMPLETE", "artifacts": [f"{tid}.txt"], "notes": f"wrote {tid}.txt"}

    make_task(layout, tid)

    def fn(doc):
        doc["job"] = {"adapter": "python", "fn": "settle_guard_write_artifact"}
        doc["artifacts"] = [f"{tid}.txt"]
    tasks._update(layout, tid, fn)


def test_an_ingest_exception_fails_its_own_record_instead_of_replaying_forever(layout, monkeypatch):
    """At the start commit, a plain bug reached through `escalation.dispatch_revision` (nothing to do with a
    credential pattern — that cause is already contained) raises straight out of `settle()`'s own
    `self.ingest(rec, result)`, uncaught: the loop's own error budget charges it like a bug in `once()`, and the
    review verdict `review.ingest` already recorded on the task before the raise is recorded again on every
    later tick, since the job record is never closed. After the fix, the same exception is this record's own
    failure: a bounded number of identical repeats, then the job closes FAILED with the error attached, the
    task follows it to BLOCKED, and the loop's own error budget is never charged."""
    digest = _review_task(layout, "A")
    attempt_id = _open_revise_review(layout, "A", digest)
    verdict = {"kind": "review", "schema_version": 1, "verdict": "REVISE",
               "findings": [{"category": "requirement", "blocking": True,
                            "message": "acceptance criterion unmet", "evidence": "n/a"}],
               "summary": "verdict REVISE"}
    monkeypatch.setattr(REGISTRY["claude_cli"], "collect",
                        lambda spec, handle: Result(status="COMPLETE", raw=verdict))

    def boom(*_a, **_k):
        raise RuntimeError(INJECTED_ERROR)
    monkeypatch.setattr(escalation, "dispatch_revision", boom)

    _other_task(layout, "B")

    sup = Supervisor(layout, sleep_s=0)
    for _ in range(MAX_INGEST_ERRORS + 2):
        sup.once()

    assert sup.errors == []                                          # never spent the loop's own error budget
    rec = jobs_mod.read(layout, attempt_id)
    assert rec["phase"] == "FAILED"
    assert INJECTED_ERROR in (rec.get("error") or "")

    task = tasks.load(layout, "A")
    assert task.status == TaskStatus.BLOCKED                         # not FAILED: see _ingest_failed's own note
    reviews = [r for r in task.delivery.reviews if r.digest == digest]
    stable_count = len(reviews)
    assert stable_count >= 1
    assert stable_count <= MAX_INGEST_ERRORS                         # bounded, not the unbounded growth at the start

    for _ in range(3):                                               # further replays: the record is already closed
        sup.once()
    reviews_after = [r for r in tasks.load(layout, "A").delivery.reviews if r.digest == digest]
    assert len(reviews_after) == stable_count                        # nothing further was recorded

    for _ in range(5):
        if tasks.load(layout, "B").status == TaskStatus.COMPLETE:
            break
        sup.once()
    assert tasks.load(layout, "B").status == TaskStatus.COMPLETE      # unaffected by A's failure


def test_a_record_already_closed_before_the_raise_is_never_reopened_or_refailed(layout, monkeypatch):
    """`ingest()` can raise from deep inside a call that had already closed this very record first — a reroute
    closes the refused record DONE/REROUTED before dispatching its successor, and a capped continuation closes
    DONE before its own escalation call runs; either of those later calls can still raise. `settle()`'s own
    `rec` is a snapshot taken BEFORE `ingest()` ran and is never refreshed, so re-asserting its stale,
    pre-ingest phase over whatever the store holds now would reopen a record `ingest()` had already finished
    with — collected and handed to `ingest()` again next tick, the very replay this fix exists to stop — or,
    past the bound, stamp FAILED over a real, successful outcome."""
    make_task(layout, "C")
    tasks.set_status(layout, "C", "IN_PROGRESS")
    attempt_id = "C.a1"
    run_dir = layout.runs / "C" / attempt_id
    run_dir.mkdir(parents=True, exist_ok=True)
    jobs_mod.prepare(layout, "C", attempt_id, "claude_cli", {"kind": "delivery", "run_dir": str(run_dir)})
    jobs_mod.set_phase(layout, attempt_id, "RUNNING")
    monkeypatch.setattr(REGISTRY["claude_cli"], "collect",
                        lambda spec, handle: Result(status="COMPLETE", raw={}))

    def fake_ingest(self, rec, result):
        # The record closes with its own real outcome first (as reroute()/requeue()'s capped branch do)...
        jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result="REROUTED", rerouted_to="other_lane")
        raise RuntimeError(INJECTED_ERROR)                       # ...then something called further down raises
    monkeypatch.setattr(Supervisor, "ingest", fake_ingest)

    sup = Supervisor(layout, sleep_s=0)
    for _ in range(MAX_INGEST_ERRORS + 2):
        sup.once()

    assert sup.errors == []
    rec = jobs_mod.read(layout, attempt_id)
    assert rec["phase"] == "DONE"                                 # never reopened, never stamped FAILED
    assert rec.get("result") == "REROUTED"
    assert rec.get("rerouted_to") == "other_lane"
    assert tasks.load(layout, "C").status != TaskStatus.BLOCKED    # this record's real outcome never BLOCKed it


def _breaker_items(layout):
    return [i for i in inbox_mod.open_items(layout, "owner")
            if str(i.get("dedup_key") or "").startswith("loop_error_breaker")]


def test_the_loop_breaker_logs_its_own_event_and_opens_one_owner_item(layout, monkeypatch):
    """5 loop errors in 10 minutes used to end in a bare BLOCKED heartbeat: no log event of the trip itself, no
    owner item naming what kept failing. After the fix, the trip is visible in both places, and tripping a
    second time for the SAME cause never opens a second item — the owner's answer to the first covers both."""
    def boom():
        raise RuntimeError(INJECTED_ERROR)

    sup = Supervisor(layout, sleep_s=0)
    monkeypatch.setattr(sup, "once", boom)
    assert sup.run() == 1
    assert runtime.read(layout).get("status") == "BLOCKED"
    log_text = layout.log.read_text(encoding="utf-8")
    assert "loop_blocked" in log_text
    assert INJECTED_ERROR in log_text
    items = _breaker_items(layout)
    assert len(items) == 1
    assert INJECTED_ERROR in (items[0].get("detail") or items[0].get("summary") or "")

    sup2 = Supervisor(layout, sleep_s=0)
    monkeypatch.setattr(sup2, "once", boom)
    assert sup2.run() == 1
    items_after = _breaker_items(layout)
    assert len(items_after) == 1                                     # the second trip opened no duplicate


def test_a_different_breaker_cause_still_reaches_the_owner(layout, monkeypatch):
    """The dedup_key is scoped to this trip's own cause (its normalized signature), not one constant shared by
    every cause forever: a first trip's item being answered (or just existing) must not swallow a LATER trip
    whose repeating error is a different one — that would reduce this fix to "the owner is told once, ever"."""
    def boom():
        raise RuntimeError(INJECTED_ERROR)

    def boom_other():
        raise RuntimeError("a completely different deterministic bug")

    sup = Supervisor(layout, sleep_s=0)
    monkeypatch.setattr(sup, "once", boom)
    assert sup.run() == 1
    first = _breaker_items(layout)
    assert len(first) == 1
    inbox_mod.answer(layout, first[0]["id"], "ACCEPT", by="owner")   # owner clears the first cause

    sup2 = Supervisor(layout, sleep_s=0)
    monkeypatch.setattr(sup2, "once", boom_other)
    assert sup2.run() == 1
    after = [i for i in inbox_mod.all_items(layout) if str(i.get("dedup_key") or "").startswith("loop_error_breaker")]
    assert len(after) == 2                                          # a second, distinct item for the new cause
    assert len({i["dedup_key"] for i in after}) == 2


def test_a_full_owner_inbox_still_logs_the_dropped_breaker_item(layout, monkeypatch):
    """`InboxFull` used to be swallowed silently right before the loop returns — the heartbeat alone would be
    the only trace a breaker trip ever happened. It is now logged, even though the item itself cannot be
    written."""
    for i in range(inbox_mod.MAX_OPEN_PER_ROLE):
        inbox_mod.create(layout, for_role="owner", kind="question", subject=f"unrelated {i}", summary=f"unrelated {i}")

    def boom():
        raise RuntimeError(INJECTED_ERROR)

    sup = Supervisor(layout, sleep_s=0)
    monkeypatch.setattr(sup, "once", boom)
    assert sup.run() == 1
    assert _breaker_items(layout) == []                               # the inbox was full: no item was written
    assert "loop_blocked_item_dropped" in layout.log.read_text(encoding="utf-8")
