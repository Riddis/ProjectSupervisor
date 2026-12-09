"""Attempt scratch (supervisor/scratch.py): the pytest/basetemp trees a task's jobs leave in their run directories are
removed once nothing can need them - when a new delivery attempt starts, when the task reaches COMPLETE or
CANCELLED, and once per loop start for finished tasks - and nothing else in a run directory is ever touched."""
import os
import sys
from pathlib import Path

import pytest

from supervisor import jobs, scratch, tasks
from supervisor.adapters import REGISTRY
from supervisor.loop import Supervisor
from tests.conftest import make_task

FAKE = str(Path(__file__).resolve().parent / "fixtures" / "fake_claude.py")


def _job_dir(layout, tid, job_id, *, scratch_names=("pytest_tmp",), phase="DONE"):
    run_dir = layout.runs / tid / job_id
    run_dir.mkdir(parents=True)
    (run_dir / "HANDOFF.md").write_text("record", encoding="utf-8")
    (run_dir / "pytest_report.txt").write_text("a file, never scratch", encoding="utf-8")
    for name in scratch_names:
        deep = run_dir / name / "test_x0" / "proj" / "state"
        deep.mkdir(parents=True)
        (deep / "f.yaml").write_text("x", encoding="utf-8")
    jobs.prepare(layout, tid, job_id, "process", {"run_dir": str(run_dir)}, kind="delivery")
    if phase != "PREPARED":
        jobs.set_phase(layout, job_id, phase)
    return run_dir


def test_only_pytest_and_basetemp_directories_count_as_scratch(tmp_path):
    for name in ("pytest_tmp", "pytest_full2", "basetemp", "PyTest_final", "evidence", "notes"):
        (tmp_path / name).mkdir()
    (tmp_path / "pytest_report.txt").write_text("x", encoding="utf-8")
    assert sorted(p.name for p in scratch.scratch_in(tmp_path)) == ["PyTest_final", "basetemp", "pytest_full2",
                                                                    "pytest_tmp"]


def test_clear_task_removes_closed_attempts_scratch_and_keeps_records(layout):
    make_task(layout, "T")
    old = _job_dir(layout, "T", "T.a1.s1", scratch_names=("pytest_tmp", "pytest_full2", "basetemp_x"))
    kept = _job_dir(layout, "T", "T.a2.s1")
    assert scratch.clear_task(layout, "T", keep={"T.a2.s1"}) == 3
    assert scratch.scratch_in(old) == [] and (old / "HANDOFF.md").exists() and (old / "pytest_report.txt").exists()
    assert (kept / "pytest_tmp").exists()


def test_a_job_that_is_still_open_keeps_its_scratch(layout):
    make_task(layout, "T")
    running = _job_dir(layout, "T", "T.a1.s1", phase="PREPARED")
    assert scratch.clear_task(layout, "T") == 0
    assert (running / "pytest_tmp").exists()


def test_the_verifiers_leftovers_go_with_their_own_task_only(layout):
    make_task(layout, "T1")
    parent = layout.runs / scratch.VERIFY_PARENT
    mine, other, odd = parent / "verify_T1_1796", parent / "verify_T10_1796", parent / "verify_T1_extra"
    for d in (mine, other, odd):
        d.mkdir(parents=True)
    scratch.clear_task(layout, "T1")
    assert not mine.exists() and other.exists() and odd.exists()


def test_closing_the_last_job_of_a_finished_task_clears_its_scratch(layout):
    make_task(layout, "F", status="COMPLETE")
    run_dir = _job_dir(layout, "F", "F.a1.s1", phase="PREPARED")
    assert (run_dir / "pytest_tmp").exists()                            # still open: kept
    jobs.set_phase(layout, "F.a1.s1", "DONE")
    assert scratch.scratch_in(run_dir) == [] and (run_dir / "HANDOFF.md").exists()


def test_cancelling_a_task_clears_its_scratch(layout):
    make_task(layout, "C")
    run_dir = _job_dir(layout, "C", "C.a1.s1")
    tasks.set_status(layout, "C", "CANCELLED", actor="owner", note="not wanted")
    assert scratch.scratch_in(run_dir) == [] and (run_dir / "HANDOFF.md").exists()


def test_the_start_up_sweep_clears_finished_tasks_only(layout):
    make_task(layout, "DONE1", status="COMPLETE")
    make_task(layout, "LIVE", status="READY")
    done_dir = _job_dir(layout, "DONE1", "DONE1.a1.s1", scratch_names=())
    assert scratch.scratch_in(done_dir) == []
    (done_dir / "pytest_full" / "deep").mkdir(parents=True)             # left by a framework without this cleanup
    live_dir = _job_dir(layout, "LIVE", "LIVE.a1.s1")
    (layout.runs / "thumbs" / "pytest_tmp").mkdir(parents=True)          # not a task directory: left alone
    assert scratch.sweep_terminal(layout) == 1
    assert scratch.scratch_in(done_dir) == [] and (live_dir / "pytest_tmp").exists()
    assert (layout.runs / "thumbs" / "pytest_tmp").exists()


def test_a_linked_scratch_directory_is_never_followed(layout, tmp_path):
    make_task(layout, "L")
    run_dir = _job_dir(layout, "L", "L.a1.s1", scratch_names=())
    outside = tmp_path / "outside_target"
    (outside / "keep").mkdir(parents=True)
    try:
        os.symlink(outside, run_dir / "pytest_tmp", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this platform/account cannot create a directory link")
    scratch.clear_task(layout, "L")
    assert (outside / "keep").exists()


class FakeClaude(REGISTRY["claude_cli"].__class__):
    name = "claude_cli"

    def command(self, spec):
        argv = super().command(spec)
        return [sys.executable, FAKE] + argv[1:]


def test_a_new_delivery_attempt_clears_the_earlier_attempts_scratch(layout, monkeypatch):
    monkeypatch.setitem(REGISTRY, "claude_cli", FakeClaude())
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    make_task(layout, "N", job={"adapter": "claude_cli", "role": "engineer"})
    earlier = _job_dir(layout, "N", "N.a0.s1")
    sup = Supervisor(layout, sleep_s=0)
    rec = sup.dispatch(tasks.load(layout, "N"), "claude_cli")
    assert scratch.scratch_in(earlier) == [] and (earlier / "HANDOFF.md").exists()
    assert Path(rec["spec"]["run_dir"]).exists()
