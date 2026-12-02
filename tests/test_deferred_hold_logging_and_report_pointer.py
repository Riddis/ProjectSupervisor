"""Two small failure-logic gaps, each with its own case.

A capacity hold on a job still inside its own `deferred_until` window used to return straight out of `launch()`
on every one of three branches with no event at all - a long wait left the log with nothing to show for it,
unlike the gate's own hold further down the same method, which already logged once per reason. Fixed the same
way: one `launch_held` event the first turn a given reason appears, none of the turns it merely persists.

Separately, `worker_report()` cuts a worker's notes/handoff/output-tail to a fixed length for a revision brief, a
diagnosis brief, a task record or an owner item - with nothing saying where the rest of it is, once it is cut.
Fixed by naming the attempt's own HANDOFF.md path when that file is what got cut, and the run directory itself
when the cut content came from the output-tail fallback instead (which never writes a HANDOFF.md, so pointing at
one there would name a path that does not exist)."""
import time

from supervisor import jobs, tasks
from supervisor.adapters import Result
from supervisor.loop import Supervisor, worker_report
from supervisor._vendor.contract import CapacityDeferred
from tests.conftest import make_task


# --------------------------------------------------------------------------- the capacity hold logs once, not zero

def _deferred_claude_record(layout, tid="T"):
    make_task(layout, tid)
    tasks.set_status(layout, tid, "IN_PROGRESS")
    run_dir = layout.runs / tid / f"{tid}.a1"           # no status.json inside: recover() reads "not launched yet"
    return jobs.write(layout, {"attempt_id": f"{tid}.a1", "task_id": tid, "adapter": "claude_cli", "phase": "PREPARED",
                               "spec": {"kind": "delivery", "run_dir": str(run_dir)},
                               "deferred_until": time.time() + 3600})


def _held_events(layout):
    import json
    return [json.loads(line) for line in layout.log.read_text(encoding="utf-8").splitlines()
           if '"launch_held"' in line]


def test_a_deferred_capacity_wait_logs_the_hold_once_not_once_per_turn(layout, monkeypatch):
    rec = _deferred_claude_record(layout)
    monkeypatch.setattr("supervisor.capacity.require",
                        lambda *_a, **_k: (_ for _ in ()).throw(CapacityDeferred(time.time() + 60, "window spent")))

    first = Supervisor(layout, sleep_s=0).launch(jobs.read(layout, rec["attempt_id"]))
    assert first.get("held") and "window spent" in first["held"]
    assert len(_held_events(layout)) == 1

    second = Supervisor(layout, sleep_s=0).launch(jobs.read(layout, rec["attempt_id"]))
    assert second.get("held") == first["held"]
    assert len(_held_events(layout)) == 1          # same reason persisting a second turn: no second event


def test_a_different_hold_reason_logs_its_own_event(layout, monkeypatch):
    rec = _deferred_claude_record(layout)
    monkeypatch.setattr("supervisor.capacity.require",
                        lambda *_a, **_k: (_ for _ in ()).throw(CapacityDeferred(time.time() + 60, "first reason")))
    Supervisor(layout, sleep_s=0).launch(jobs.read(layout, rec["attempt_id"]))
    assert len(_held_events(layout)) == 1

    monkeypatch.setattr("supervisor.capacity.require",
                        lambda *_a, **_k: (_ for _ in ()).throw(CapacityDeferred(time.time() + 60, "second reason")))
    Supervisor(layout, sleep_s=0).launch(jobs.read(layout, rec["attempt_id"]))
    assert len(_held_events(layout)) == 2


# ---------------------------------------------------------------- a cut report names the handoff file's path

def test_a_cut_report_names_the_handoff_files_path(tmp_path):
    run_dir = tmp_path / "T.a1"
    run_dir.mkdir()
    (run_dir / "HANDOFF.md").write_text("y" * 3000, encoding="utf-8")
    result = Result(status="PARTIAL", notes="x" * 3000)

    report = worker_report(result, str(run_dir), limit=2500)

    assert len(report) <= 2500
    assert str(run_dir / "HANDOFF.md") in report


def test_a_cut_report_with_no_handoff_file_names_the_run_directory_instead(tmp_path):
    run_dir = tmp_path / "T.a1"
    run_dir.mkdir()
    (run_dir / "stderr.txt").write_text("e" * 3000, encoding="utf-8")
    result = Result(status="PARTIAL", notes=None)

    report = worker_report(result, str(run_dir), limit=2500, lane_adapter="process")

    assert len(report) <= 2500
    assert "HANDOFF.md" not in report
    assert str(run_dir) in report


def test_a_report_under_the_limit_is_not_cut_and_carries_no_pointer(tmp_path):
    run_dir = tmp_path / "T.a1"
    run_dir.mkdir()
    result = Result(status="PARTIAL", notes="short note")

    report = worker_report(result, str(run_dir), limit=2500)

    assert report == "short note"
    assert "HANDOFF.md" not in report
