"""a failed deterministic job is not relaunched unchanged, and a contract change stops a running attempt.

Reproduces, at the head this fix lands on top of:
  - a process job that exits non-zero, with unchanged inputs, gets a second, identical launch from the stall
    sweep instead of going straight to diagnosis with its own output;
  - a running delivery attempt survives a `task.set_job`/`task.patch` that changes what it is actually running.
A timeout or a declared-retryable exit still gets its one retry, unchanged - covered here too, so the fix cannot
narrow that case while widening this one. A classified deterministic failure is now routed the moment it happens,
never waiting out the stall sweep's own grace period, so every case below that reaches a classification drives
the real loop until it acts, instead of calling the sweep by hand with a future `now`."""
import json
import os
import sys
import time

import pytest

from supervisor import commands, jobs, store, tasks
from supervisor.adapters import REGISTRY
from supervisor.loop import Supervisor
from supervisor.models.task import TaskStatus
from tests.conftest import make_task
from tests.test_exception_route_and_checkpoints import fake_claude  # noqa: F401  (fixture)


def delivery_records(layout, tid):
    return [r for r in jobs.for_task(layout, tid) if (r.get("spec") or {}).get("kind", "delivery") == "delivery"]


def diag_records(layout, tid):
    return [r for r in jobs.for_task(layout, tid) if (r.get("spec") or {}).get("kind") == "diagnosis"]


def process_task(layout, tid, argv, retry_on=None):
    make_task(layout, tid)
    job = {"adapter": "process", "argv": argv}
    if retry_on is not None:
        job["retry_on"] = list(retry_on)
    tasks._update(layout, tid, lambda d: d.update(job=job, artifacts=[f"{tid}.txt"]))


def run_to_failed(layout, tid, timeout=20):
    sup = Supervisor(layout, sleep_s=0)
    deadline = time.time() + timeout
    while time.time() < deadline:
        sup.once()
        if tasks.load(layout, tid).status == TaskStatus.FAILED:
            return sup
        time.sleep(0.05)
    raise AssertionError(f"{tid} never reached FAILED")


def _run_until(sup, predicate, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline and not predicate():
        sup.once()
        time.sleep(0.05)
    assert predicate(), "condition never became true"


@pytest.mark.usefixtures("fake_claude")
def test_a_deterministic_exit_is_not_relaunched_and_diagnosis_carries_the_output(layout):
    from supervisor.escalation import process_outcome_retryable
    os.environ["FAKE_DIAGNOSIS_ACTION"] = "defer"
    process_task(layout, "T", [sys.executable, "-c", "import sys; sys.stderr.write('boom\\n'); sys.exit(3)"])
    sup = run_to_failed(layout, "T")
    assert len(delivery_records(layout, "T")) == 1
    assert process_outcome_retryable(layout, "T", "T.a1.s1") is False       # classified at the time it failed
    # routed at once: the production loop above already carries the classification, and the very next turns of
    # the same loop below dispatch the diagnosis with no explicit grace, no future `now` of our own
    _run_until(sup, lambda: diag_records(layout, "T"))
    assert len(diag_records(layout, "T")) == 1
    assert len(delivery_records(layout, "T")) == 1                       # no second launch, ever
    issue = store.read(layout.issues / "I-001.yaml")
    assert "boom" in issue["detail"]                                     # the worker's own output travels with it


@pytest.mark.usefixtures("fake_claude")
def test_a_zero_exit_without_result_json_is_captured_not_lost(layout):
    """`parse_result` tested `if code:` — a child that exits 0 with no `result.json` of its own (a deterministic
    contract violation, since this adapter always needs one) read back as "lost" (no `exit_code` in `raw`),
    which `_process_failure_retryable` always retries. `code is not None` captures the real 0 and lets it be
    classified like any other deterministic exit."""
    from supervisor.escalation import process_outcome_retryable
    os.environ["FAKE_DIAGNOSIS_ACTION"] = "defer"
    process_task(layout, "T", [sys.executable, "-c", "pass"])      # exits 0, writes no result.json
    sup = run_to_failed(layout, "T")
    assert process_outcome_retryable(layout, "T", "T.a1.s1") is False
    _run_until(sup, lambda: diag_records(layout, "T"))              # routed at once, straight to diagnosis


def test_a_declared_retryable_exit_still_gets_one_retry_without_waiting_for_the_grace_period(layout):
    """Stops the moment the retry is dispatched - never ticking further - because this exit is retryable: left
    running, the retry would itself exit 7 again, and a repeated signature escalates at once (unaffected by this
    fix), which is a different case than the one this test is for."""
    from supervisor.escalation import process_outcome_retryable
    process_task(layout, "T", [sys.executable, "-c", "import sys; sys.exit(7)"], retry_on=[7])
    sup = Supervisor(layout, sleep_s=0)
    deadline = time.time() + 20
    while time.time() < deadline and len(delivery_records(layout, "T")) < 2:
        sup.once()
        time.sleep(0.05)
    assert len(delivery_records(layout, "T")) == 2           # dispatched at once - no sweep call, no future `now`
    assert process_outcome_retryable(layout, "T", "T.a1.s1") is True
    job_notes = [j.get("note") or "" for a in tasks.load(layout, "T").attempts for j in a.jobs]
    assert any("revision after stalled" in n for n in job_notes)


_WRITE_OWN_FAILURE = ("import json, os, pathlib; "
                      "pathlib.Path(os.environ['SUPERVISOR_RUN_DIR'], 'result.json').write_text("
                      "json.dumps({'status': 'FAILED', 'error': 'bad input'}))")


@pytest.mark.usefixtures("fake_claude")
def test_a_job_authored_failed_result_is_not_treated_as_lost(layout):
    """`parse_result` returned the job's own `result.json` payload as `raw` unchanged - a deliberate FAILED the
    job wrote about itself carries no `exit_code` key (nothing here ever ran `proc.poll()` to get one), the same
    shape `_process_failure_retryable` already reads as "no exit code ever came back" (a crash, an adopted
    handle) and always retries."""
    from supervisor.escalation import process_outcome_retryable
    os.environ["FAKE_DIAGNOSIS_ACTION"] = "defer"
    process_task(layout, "T", [sys.executable, "-c", _WRITE_OWN_FAILURE])
    sup = run_to_failed(layout, "T")
    assert process_outcome_retryable(layout, "T", "T.a1.s1") is False
    _run_until(sup, lambda: diag_records(layout, "T"))               # routed at once, straight to diagnosis


_WRITE_OWN_FAILURE_AND_EXIT = ("import json, os, pathlib, sys; "
                              "pathlib.Path(os.environ['SUPERVISOR_RUN_DIR'], 'result.json').write_text("
                              "json.dumps({'status': 'FAILED', 'error': 'bad input'})); sys.exit(5)")


@pytest.mark.usefixtures("fake_claude")
def test_a_job_authored_failure_s_captured_exit_code_is_logged_for_a_human_to_audit(layout):
    """`parse_result` captures `proc.poll()`'s exit code onto a job-authored result, but
    `_process_failure_retryable` returns at its `job_authored` check before ever reading it - a write nothing
    read. The `job_done` log line is where an operator already reads a finished attempt's outcome; it now
    carries the captured exit code too, instead of leaving it only in memory."""
    os.environ["FAKE_DIAGNOSIS_ACTION"] = "defer"      # this exit is not retryable, so it is routed at once too
    process_task(layout, "T", [sys.executable, "-c", _WRITE_OWN_FAILURE_AND_EXIT])
    run_to_failed(layout, "T")
    done = [json.loads(e) for e in layout.log.read_text().splitlines()
           if '"job_done"' in e and "T.a1.s1" in e]
    assert done and done[-1].get("exit_code") == 5


def test_a_lost_process_is_still_retried_not_diagnosed(layout):
    """A process the adapter never got a result from (killed, crashed, adopted after a restart) is unknown, not
    ruled out: still the one retry, now dispatched at once rather than after the sweep's own grace."""
    from supervisor.escalation import process_outcome_retryable
    process_task(layout, "T", [sys.executable, "-c", "import time; time.sleep(30)"])
    sup = Supervisor(layout, sleep_s=0)
    sup.once()
    rec = jobs.read(layout, "T.a1.s1")
    REGISTRY["process"].terminate(rec["handle"])
    time.sleep(0.5)
    _run_until(sup, lambda: len(delivery_records(layout, "T")) >= 2)
    assert process_outcome_retryable(layout, "T", "T.a1.s1") is True
    assert not diag_records(layout, "T")                        # retried, never diagnosed


def test_a_running_attempt_is_superseded_when_its_job_changes(layout):
    """Superseding must not park the task: closing its only open attempt is the SAME route a diagnosis `defer`
    already uses to release an IN_PROGRESS task (IN_PROGRESS -> BLOCKED -> READY), so `eligible()` can see it as
    soon as it is released — same turn, since nothing else holds it — and dispatches it again under the new job,
    never left IN_PROGRESS with nothing routing it."""
    process_task(layout, "T", [sys.executable, "-c", "import time; time.sleep(5)"])
    sup = Supervisor(layout, sleep_s=0)
    sup.once()
    rec = jobs.read(layout, "T.a1.s1")
    assert rec["phase"] in ("SUBMITTED", "RUNNING")
    handle = rec["handle"]
    commands.apply_job(layout, "T", {"adapter": "process", "argv": [sys.executable, "-c", "pass"]}, actor="owner")
    sup.once()
    rec = jobs.read(layout, "T.a1.s1")
    assert rec["phase"] == "DONE" and rec.get("result") == "SUPERSEDED"
    assert not REGISTRY["process"].alive(handle)                         # actually terminated, not just marked
    assert not (layout.runtime / "escalation" / "T.json").exists()       # no retry budget spent
    rec2 = jobs.read(layout, "T.a2.s1")                                  # released and dispatched, not parked
    assert rec2["spec"]["argv"][-1] == "pass"                            # ...under the NEW job, not the old one
    assert tasks.load(layout, "T").status == TaskStatus.IN_PROGRESS


def test_a_running_attempt_is_superseded_when_a_dependency_is_added(layout):
    """The released task is READY, not re-dispatched blind: `eligible()` holds it behind the dependency the
    supersede was for, exactly the case the finding named ('a fresh dependency only ever held the next launch,
    never the one already running') — now it holds this one too."""
    make_task(layout, "DEP", status="BLOCKED")        # not COMPLETE, and never itself dispatched or swept here
    process_task(layout, "T", [sys.executable, "-c", "import time; time.sleep(5)"])
    sup = Supervisor(layout, sleep_s=0)
    sup.once()
    assert jobs.read(layout, "T.a1.s1")["phase"] in ("SUBMITTED", "RUNNING")
    tasks.patch_task(layout, "T", {"add_dependency": "DEP"}, actor="owner")
    sup.once()
    rec = jobs.read(layout, "T.a1.s1")
    assert rec["phase"] == "DONE" and rec.get("result") == "SUPERSEDED"
    assert tasks.load(layout, "T").status == TaskStatus.READY            # released, not parked IN_PROGRESS
    sup.once()
    assert len(delivery_records(layout, "T")) == 1                       # still held behind DEP: no blind relaunch
    tasks.set_status(layout, "DEP", TaskStatus.COMPLETE, actor="owner", note="test: clear the dependency", force=True)
    sup.once()
    assert tasks.load(layout, "T").status == TaskStatus.IN_PROGRESS      # released the moment DEP clears
