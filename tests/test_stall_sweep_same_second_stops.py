"""`store.now_iso` carries one second of resolution, and this release routes a classified deterministic
failure the moment it is classified rather than waiting out the stall sweep's grace period - so a retry's own
failure now commonly lands in the same wall-clock second as the failure that caused it. The two stops then
carry the identical ISO string, and the sweep's own event key (`stall:<that string>`) collapses onto the first
stop's key, with `escalation.last_decision_at` comparing equal to it rather than strictly earlier - the second
stop is swallowed: no retry, no diagnosis, nothing in the log. This reproduces the collapse against the real
clock (no patched clock, ever) and proves the second stop still gets its own decision."""
import os
import sys
import time

import pytest

from supervisor import jobs, store, tasks
from supervisor.loop import Supervisor
from supervisor.models.task import TaskStatus
from tests.conftest import make_task
from tests.test_exception_route_and_checkpoints import fake_claude  # noqa: F401  (fixture)
from tests.test_no_silent_failures import Recorder  # noqa: F401  (registers the "report_failed" python job too)


def _diag_records(layout, tid):
    return [r for r in jobs.for_task(layout, tid) if (r.get("spec") or {}).get("kind") == "diagnosis"]


def _failed_stops(layout, tid):
    return [h["at"] for h in tasks.load(layout, tid).history if h.get("to") == TaskStatus.FAILED.value]


def _process_task_with_marker(layout, tid, marker):
    """The identical argv a blind retry relaunches unchanged - but the marker beside it, not the argv, is
    the attempt's own memory: the first run exits 3 (declared retryable) and leaves the marker; every run
    after finds it and exits 7 (not declared), so the retry's own failure genuinely differs from the one
    that caused it, the same way a lost process or a fresh exit code would on a real machine."""
    make_task(layout, tid)
    script = ("import sys, pathlib\n"
              f"p = pathlib.Path(r'{marker}')\n"
              "sys.exit(7) if p.exists() else (p.write_text('x'), sys.exit(3))\n")
    job = {"adapter": "process", "argv": [sys.executable, "-c", script], "retry_on": [3]}
    tasks._update(layout, tid, lambda d: d.update(job=job, artifacts=[f"{tid}.txt"]))


@pytest.mark.usefixtures("fake_claude")
def test_two_same_second_classified_failures_both_route(layout, tmp_path):
    """Drives the real production loop (real `time.time()`, real `store.now_iso()`, never a patched or future
    clock, never a timestamp written by hand) over enough fresh passes that - whatever the real clock's own
    resolution turns out to produce - the pass whose two classified stops land in the same wall-clock second,
    the state this release's immediate routing makes common rather than rare, is exercised rather than guessed
    at. Every single pass, collided or not, must end the same way: the second stop routed on its own - one
    diagnosis dispatched, one issue opened - never swallowed as a replay of the first stop's own decision."""
    os.environ["FAKE_DIAGNOSIS_ACTION"] = "defer"
    overall_deadline = time.time() + 90
    passes = 0
    while time.time() < overall_deadline and passes < 40:
        passes += 1
        tid = f"T{passes}"
        marker = tmp_path / f"marker{passes}.txt"
        _process_task_with_marker(layout, tid, marker)
        sup = Supervisor(layout, sleep_s=0)
        fail_deadline = time.time() + 8
        while time.time() < fail_deadline and len(_failed_stops(layout, tid)) < 2:
            sup.once()
        stops = _failed_stops(layout, tid)
        assert len(stops) == 2, f"{tid} never reached its second classified failure (stops seen: {stops})"
        diag_deadline = time.time() + 8
        while time.time() < diag_deadline and not _diag_records(layout, tid):
            sup.once()
        same_second = stops[0] == stops[1]
        assert _diag_records(layout, tid), (
            f"{tid}'s second stop was swallowed: it shares its stop timestamp with the first stop ({stops[0]}), "
            "and the sweep's own event key collapsed onto the first stop's already-decided one"
            if same_second else
            f"{tid}'s second stop was never routed for a reason unrelated to a timestamp collision "
            f"(stops: {stops})")
        issues = sorted(layout.issues.glob("I-*.yaml"))
        assert issues, f"{tid}: no issue was opened for the second, non-retryable stop"
        issue = store.read(issues[-1])
        assert issue["resolution_task"] == tid
    assert passes >= 5, "not enough passes ran to exercise the same-second case at all"


def test_a_second_resolution_stop_still_loads_orders_and_routes(layout):
    """A document written before this fix carries no fractional part at all in its timestamps - `store.now_iso`
    no longer produces one, so this is built by hand to stand in for one, not by any real call to a
    seconds-resolution clock. It must still load with the loader this suite always uses, still compare
    correctly, by plain string ordering, against a freshly written microsecond timestamp (including one in the
    very same whole second), and the stall sweep must still route it exactly as it always has."""
    make_task(layout, "T")
    tasks._update(layout, "T", lambda d: d.update(job={"adapter": "python", "fn": "report_failed"}))
    tasks.set_status(layout, "T", "IN_PROGRESS")
    tasks.set_status(layout, "T", "FAILED", note="left here by something that routes nothing")
    old_at = "2024-01-01T00:00:00+00:00"
    tasks._update(layout, "T", lambda d: d["history"][-1].update(at=old_at))

    task = tasks.load(layout, "T")
    assert task.history[-1]["at"] == old_at                       # still loads, exactly as written

    new_at = store.now_iso()
    assert old_at < new_at                                        # orders correctly beside a freshly written one
    same_second_new = old_at[:19] + ".000001+00:00"                # one microsecond into that very whole second
    assert old_at < same_second_new

    sup = Recorder(layout)
    now = time.time() + 15 * 60                                   # past the stall grace period
    assert sup.sweep_stalled(now=now) == ["T"]                     # still routes: the one retry still fires
    assert sup.sent and sup.sent[0][1] == "delivery"
