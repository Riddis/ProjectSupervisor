"""Two gaps in the loop's own routing, exercised over a throwaway project this suite builds and removes (the
`layout` fixture's temporary directory) - never this repository's own state:

1. An owner's forced BLOCKED on a task whose job is still running did not hold: the command reported success, but
   once the job finished, the loop's own launch path set the task back to IN_PROGRESS and started the next
   attempt, undoing the owner's own instruction without ever telling them. A forced BLOCKED now also carries the
   same durable Hold identity the dedicated hold command already uses, exactly when a job is open to undo it -
   reusing an existing, already-respected field rather than inventing a new one, and leaving the owner's own
   BLOCKED true instead of quietly reverting it.
2. A deterministic lane's FAILED result on its first run was classified at once but not acted on for a full grace
   period - ten minutes by default - before the stall sweep finally retried or diagnosed it. It is now routed the
   moment it is classified, exactly as a failed model-lane job already is."""
import sys
import time

import pytest

from supervisor import commands, jobs, tasks, testing
from supervisor.adapters.base import Result
from supervisor.loop import Supervisor
from supervisor.models.task import TaskStatus
from tests.conftest import make_task


class _RunningJob(testing.FakeLane):
    """A model-style lane whose job keeps running until told otherwise, then reports good or bad."""

    def __init__(self, good=True):
        super().__init__("claude_cli", artifacts=["out.txt"])
        self.done = False
        self.good = good

    def collect(self, spec, handle):
        if not self.done:
            return None
        if not self.good:
            return Result(status="FAILED", error="boom")
        return Result(status="COMPLETE", artifacts=["out.txt"], notes="done")


def _model_task(layout, tid="T"):
    """A fresh task on the model lane - the scheduler dispatches it and sets it IN_PROGRESS itself. No declared
    tests, so a COMPLETE result with its one artifact present verifies clean with no test-evidence demand."""
    make_task(layout, tid, job={"adapter": "claude_cli", "role": "engineer"}, artifacts=["out.txt"], tests=[])


def _deliveries(layout, tid):
    return [r for r in jobs.for_task(layout, tid) if (r.get("spec") or {}).get("kind", "delivery") == "delivery"]


def _force_blocked(layout, tid="T", note="stop this, I want to look first"):
    return commands.submit_or_apply(layout, "task.set_status", {"task_id": tid, "status": "BLOCKED", "note": note,
                                                                 "force": True}, actor="owner")


def _unforced_blocked(layout, tid="T", note="stop this, I want to look first"):
    return commands.submit_or_apply(layout, "task.set_status", {"task_id": tid, "status": "BLOCKED", "note": note,
                                                                 "force": False}, actor="owner")


# ---------------------------------------------------------------------- case 1 & 2: FL4-01, the open-job sequence


def test_forced_blocked_against_a_running_job_starts_no_further_attempt(layout):
    """The probe's own sequence: IN_PROGRESS with a job running, the owner forces BLOCKED, the job then finishes.
    No further attempt is started - the one ending this fix builds is a durable Hold, so `_ensure_in_progress`
    (which never reverses an owner Hold) leaves the task exactly where the owner put it."""
    _model_task(layout)
    with testing.lane(_RunningJob(good=True)) as fake:
        sup = Supervisor(layout, sleep_s=0)
        sup.once()
        sup.once()
        assert jobs.for_task(layout, "T")[-1]["phase"] in jobs.OPEN_PHASES   # the job is still running

        out = _force_blocked(layout)
        assert out.get("ok") is True
        assert tasks.load(layout, "T").status == TaskStatus.BLOCKED

        fake.done = True
        for _ in range(5):
            sup.once()

        task = tasks.load(layout, "T")
        assert task.status == TaskStatus.BLOCKED          # never set back to IN_PROGRESS
        assert task.held is not None                       # the forced BLOCKED now carries a durable Hold
        later = [d for d in _deliveries(layout, "T") if d["attempt_id"] != "T.a1.s1"]
        assert all(d["phase"] == "PREPARED" for d in later)  # queued at most, crash-safe, but never launched
        assert task.history[-1]["to"] == "BLOCKED" and task.history[-1]["by"] == "owner"


def test_unforced_blocked_against_a_running_job_also_starts_no_further_attempt(layout):
    """IN_PROGRESS -> BLOCKED is already a legal transition (ALLOWED), so an owner can stop a running task with the
    ordinary command, no `force` needed. That path must hold exactly like the forced one - the gap is in reaching
    BLOCKED at all with a job open, not in how the command happened to ask for it."""
    _model_task(layout)
    with testing.lane(_RunningJob(good=True)) as fake:
        sup = Supervisor(layout, sleep_s=0)
        sup.once()
        sup.once()
        assert jobs.for_task(layout, "T")[-1]["phase"] in jobs.OPEN_PHASES   # the job is still running

        out = _unforced_blocked(layout)
        assert out.get("ok") is True
        assert tasks.load(layout, "T").status == TaskStatus.BLOCKED

        fake.done = True
        for _ in range(5):
            sup.once()

        task = tasks.load(layout, "T")
        assert task.status == TaskStatus.BLOCKED          # never set back to IN_PROGRESS
        assert task.held is not None                       # the unforced BLOCKED also carries a durable Hold
        later = [d for d in _deliveries(layout, "T") if d["attempt_id"] != "T.a1.s1"]
        assert all(d["phase"] == "PREPARED" for d in later)  # queued at most, crash-safe, but never launched


def test_the_owners_own_release_resumes_the_task_normally(layout):
    """Releasing the Hold does not by itself move the task (same contract `release_hold` already keeps elsewhere);
    an ordinary owner requeue off BLOCKED afterwards clears nothing extra and runs exactly like any other
    release-then-resume - the task completes a fresh attempt normally."""
    _model_task(layout)
    with testing.lane(_RunningJob(good=True)) as fake:
        sup = Supervisor(layout, sleep_s=0)
        sup.once()
        sup.once()
        _force_blocked(layout)
        fake.done = True
        for _ in range(5):
            sup.once()
        assert tasks.load(layout, "T").held is not None

        tasks.release_hold(layout, "T", "owner")
        assert tasks.load(layout, "T").held is None
        assert tasks.load(layout, "T").status == TaskStatus.BLOCKED    # release alone moves nothing

        tasks.set_status(layout, "T", "READY", actor="owner", note="resume")
        for _ in range(5):
            sup.once()

        task = tasks.load(layout, "T")
        assert task.status == TaskStatus.COMPLETE           # a fresh attempt ran and finished, same as any other task
        assert len(_deliveries(layout, "T")) == 2            # the new attempt, not a replay of the held one


# ---------------------------------------------------------------------- case 3: the no-open-job control, unchanged


def test_forced_blocked_with_no_open_job_is_unchanged(layout):
    """With nothing running there is nothing a finishing job could undo, so a forced BLOCKED stays exactly as it
    is today: no Hold is invented, only the ordinary `forced` record."""
    make_task(layout, "T")

    out = _force_blocked(layout)

    assert out.get("ok") is True
    task = tasks.load(layout, "T")
    assert task.status == TaskStatus.BLOCKED
    assert task.held is None                      # no Hold invented where nothing was open to undo the command
    assert task.forced and task.forced["by"] == "owner"


# ---------------------------------------------------------------------- case 4: FL4-05, routed at once


def test_a_deterministic_jobs_first_failure_is_routed_without_the_stall_grace(layout):
    """A process job that exits non-zero on its first run is classified the moment it happens
    (escalation.note_process_outcome); the production loop below calls `sweep_stalled()` with real
    `time.time()` every turn, exactly as it does outside a test - no artificial future offset, ever. The
    ten-minute grace an unclassified silent stall still owes (`test_sweep_waits_for_the_grace_period`, a
    different test file, unaffected by this fix) is never paid here: the retry lands within a couple of real
    seconds, not after it."""
    from supervisor.escalation import process_outcome_retryable
    from tests.test_no_blind_relaunch import process_task

    process_task(layout, "T", [sys.executable, "-c", "import sys; sys.exit(3)"], retry_on=[3])
    sup = Supervisor(layout, sleep_s=0)
    started = time.time()
    deadline = started + 20
    while time.time() < deadline and len(_deliveries(layout, "T")) < 2:
        sup.once()
        time.sleep(0.05)
    elapsed = time.time() - started

    assert len(_deliveries(layout, "T")) == 2               # the one retry, already dispatched
    assert elapsed < 30                                     # nowhere near the ten-minute (600s) grace
    assert process_outcome_retryable(layout, "T", "T.a1.s1") is True   # a declared-retryable exit


def test_a_model_jobs_first_failure_is_still_routed_the_same_way(layout):
    """Control: a model-lane failure's own routing (record_outcome's immediate `record_failure` call, never the
    stall sweep at all) is untouched by this fix."""
    _model_task(layout)
    with testing.lane(_RunningJob(good=False)) as fake:
        sup = Supervisor(layout, sleep_s=0)
        sup.once()
        sup.once()
        fake.done = True
        sup.once()
        sup.once()

        # retried within budget, straight from record_outcome - no sweep ever needed for a model lane
        assert len(_deliveries(layout, "T")) == 2
