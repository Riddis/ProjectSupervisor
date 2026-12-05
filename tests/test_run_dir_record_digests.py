"""The three dispatch-time run-directory records a delivery is judged by (before_manifest.json,
authority_before.json, conditions.json, all beside each other in the attempt's own run directory) sit where the
attempt itself can write them. A digest of each, taken the moment it is written and carried on the job's own
record under state/ (never beside the files themselves), is what lets verification refuse a delivery whose own
record no longer reads as it did at dispatch - deleted, or rewritten - instead of silently falling back or
trusting a forged manifest. A job record with no digest block at all is read exactly as before this release, with
no migration owed and no date involved: a calendar cutoff stood in for the framework-version field this job
record form does not carry, refused a delivery its own clock landed on the wrong side of, and is gone - absence
of the block is never, by itself, a reason to refuse."""
from __future__ import annotations

import json

import pytest
import yaml

from supervisor import jobs, tasks, verify
from supervisor.adapters import REGISTRY, Result
from supervisor.loop import Supervisor
from tests.conftest import make_task


@pytest.fixture(autouse=True)
def _no_real_diagnosis_lane(monkeypatch):
    """A substantive failure (worker claimed COMPLETE, verification disagreed - every case here) hands off to
    escalation, which may dispatch a diagnosis job on the task's default model lane: the fake deterministic
    adapter stands in for it, same as the rest of the suite, so a refused delivery never reaches a real CLI."""
    monkeypatch.setitem(REGISTRY, "claude_cli", REGISTRY["process"])


def _owned_task(layout, tid="T"):
    make_task(layout, tid, owned_paths=["mine", "config"], artifacts=["mine/x.txt"], tests=["works"])
    tasks.set_status(layout, tid, "IN_PROGRESS")
    (layout.root / "mine").mkdir(parents=True, exist_ok=True)
    (layout.root / "other").mkdir(parents=True, exist_ok=True)
    (layout.root / "mine" / "x.txt").write_text("old\n", encoding="utf-8")
    (layout.root / "mine" / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    (layout.root / "other" / "keep.py").write_text("A = 1\n", encoding="utf-8")
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(
        yaml.safe_dump({"verification": {"allowed_test_commands": ["pytest"]},
                       "verification_job": {"as_job": False}}), encoding="utf-8")   # inline, so no tracked job is dispatched
    return tasks.load(layout, tid)


def _dispatched_run_dir(layout, task, attempt_id="T.a1", created="2026-12-02T00:00:00+00:00"):
    """A real run directory holding the three records exactly as `Supervisor.dispatch` writes them, plus the
    digest block it now takes of them - built directly (not through `dispatch()`) so each test can tamper with
    the files afterward and control `created` precisely."""
    run_dir = layout.runs / task.id / attempt_id
    run_dir.mkdir(parents=True)
    before = verify.snapshot(layout, task)
    authority = {"snapshot": verify.authority_surfaces_snapshot(layout), "since_offset": verify.log_offset(layout)}
    conditions = verify.resolved_conditions(layout)
    (run_dir / "before_manifest.json").write_text(json.dumps(before, indent=2), encoding="utf-8")
    (run_dir / "authority_before.json").write_text(json.dumps(authority, indent=2), encoding="utf-8")
    (run_dir / "conditions.json").write_text(json.dumps(conditions, indent=2), encoding="utf-8")
    digests = verify.record_digests(run_dir)
    rec = jobs.write(layout, {"attempt_id": attempt_id, "task_id": task.id, "adapter": "python", "phase": "RUNNING",
                             "spec": {"kind": "delivery", "run_dir": str(run_dir)}, "handle": {}, "created": created,
                             "record_digests": digests})
    return rec, run_dir


def _deliver(layout, rec, files=("mine/x.txt", "mine/evidence.py"), command="python mine/evidence.py"):
    if "mine/evidence.py" in files:
        (layout.root / "mine" / "evidence.py").write_text("print('ok')\n", encoding="utf-8")
    result = Result(status="COMPLETE", artifacts=list(files), raw={"tests": [{"command": command, "exit_code": 0}]})
    Supervisor(layout, sleep_s=0).ingest(rec, result)
    return tasks.load(layout, rec["task_id"]).delivery.verification


# -------------------------------------------------------------------------------------------- case A: record intact

def test_case_a_the_intact_record_is_still_refused_for_its_own_original_reason(layout):
    task = _owned_task(layout)
    rec, _ = _dispatched_run_dir(layout, task)
    v = _deliver(layout, rec)
    assert v.ok is False
    assert "command not in verification.allowed_test_commands" in v.detail
    assert "dispatch-time run-directory record" not in v.detail


# --------------------------------------------------------------------------------------- case B: a deleted record

def test_case_b_a_deleted_conditions_record_is_refused_not_fallen_back_on(layout):
    task = _owned_task(layout)
    rec, run_dir = _dispatched_run_dir(layout, task)
    (layout.config / "routing.yaml").write_text(
        yaml.safe_dump({"verification": {"allowed_test_commands": ["pytest", "python"]},
                       "verification_job": {"as_job": False}}), encoding="utf-8")
    (run_dir / "conditions.json").unlink()

    v = _deliver(layout, rec)

    assert v.ok is False
    assert "conditions.json" in v.detail and "missing" in v.detail
    assert "fell back to the current configuration" not in v.detail


# ------------------------------------------------------------------- case C: a record rewritten with a widened list

def test_case_c_a_rewritten_conditions_record_is_refused_as_changed(layout):
    task = _owned_task(layout)
    rec, run_dir = _dispatched_run_dir(layout, task)
    cond = json.loads((run_dir / "conditions.json").read_text(encoding="utf-8"))
    cond["allowed_test_commands"] = list(cond["allowed_test_commands"]) + ["python"]
    (run_dir / "conditions.json").write_text(json.dumps(cond), encoding="utf-8")

    v = _deliver(layout, rec)

    assert v.ok is False
    assert "conditions.json" in v.detail and "changed" in v.detail


# --------------------------------------------------------------------------- case D: a manifest edited to hide a write

def test_case_d_an_edited_before_manifest_is_refused_instead_of_hiding_the_write(layout):
    task = _owned_task(layout)
    rec, run_dir = _dispatched_run_dir(layout, task)
    (layout.root / "other" / "keep.py").write_text("A = 2  # changed by a task that does not own it\n", encoding="utf-8")
    before = json.loads((run_dir / "before_manifest.json").read_text(encoding="utf-8"))
    now = verify.snapshot(layout, task)
    before["repo"]["other/keep.py"] = now["repo"]["other/keep.py"]
    (run_dir / "before_manifest.json").write_text(json.dumps(before), encoding="utf-8")

    v = _deliver(layout, rec, files=("mine/x.txt",), command="pytest mine/test_ok.py -p no:cacheprovider")

    assert v.ok is False
    assert "before_manifest.json" in v.detail and "changed" in v.detail


# ------------------------------------------------------------------- the digest block itself, and its bounded fallback

def test_dispatch_always_writes_the_digest_block_present_even_when_empty(layout, monkeypatch):
    import sys
    from supervisor.adapters import REGISTRY
    make_task(layout, "R", job={"adapter": "claude_cli", "argv": [sys.executable, "-c", "pass"]})
    monkeypatch.setitem(REGISTRY, "claude_cli", REGISTRY["process"])
    from supervisor import runtime
    runtime.set_decision(layout, "PAUSE")

    writer_rec = Supervisor(layout, sleep_s=0).dispatch(tasks.load(layout, "R"), "claude_cli")
    assert set(writer_rec["record_digests"]) == set(verify.RECORD_DIGEST_FILES)

    reader_rec = Supervisor(layout, sleep_s=0).dispatch(tasks.load(layout, "R"), "claude_cli", kind="review")
    assert reader_rec["record_digests"] == {}


def test_a_record_with_no_digest_block_from_before_the_release_falls_back_with_a_note(layout):
    """One in-flight, pre-release record: dispatched by a version that never wrote the `record_digests`
    field at all - read exactly as verification has always read it, with the existing fallback note, no
    migration owed before the loop may start."""
    task = _owned_task(layout)
    run_dir = layout.runs / task.id / "T.a1"
    run_dir.mkdir(parents=True)
    # A before_manifest.json on disk (no conditions.json) is what tells _record_digest_problem that
    # something WAS owed here; the missing conditions.json is then free to take the ordinary fallback path.
    (run_dir / "before_manifest.json").write_text(json.dumps(verify.snapshot(layout, task)), encoding="utf-8")
    rec = jobs.write(layout, {"attempt_id": "T.a1", "task_id": task.id, "adapter": "python", "phase": "RUNNING",
                             "spec": {"kind": "delivery", "run_dir": str(run_dir)}, "handle": {},
                             "created": "2026-11-01T00:00:00+00:00"})
    assert "record_digests" not in rec

    v = _deliver(layout, rec, files=("mine/x.txt",), command="pytest mine/test_ok.py -p no:cacheprovider")

    assert v.ok is True, v.detail
    assert "fell back to the current configuration" in v.detail


def test_a_record_with_no_digest_block_is_accepted_whatever_its_own_dispatch_date(layout):
    """The one case a calendar cutoff once got wrong: a delivery an upgrade's own clock happened to land on
    the wrong side of, refused for a date rather than for anything the record itself showed. A missing
    `record_digests` block is read the same way regardless of when the job was dispatched - here, a date
    later than every other fixture in this file uses, well after any release this corpus names."""
    task = _owned_task(layout)
    run_dir = layout.runs / task.id / "T.a1"
    run_dir.mkdir(parents=True)
    (run_dir / "conditions.json").write_text(json.dumps(verify.resolved_conditions(layout)), encoding="utf-8")
    rec = jobs.write(layout, {"attempt_id": "T.a1", "task_id": task.id, "adapter": "python", "phase": "RUNNING",
                             "spec": {"kind": "delivery", "run_dir": str(run_dir)}, "handle": {},
                             "created": "2027-06-01T00:00:00+00:00"})
    assert "record_digests" not in rec

    v = _deliver(layout, rec, files=("mine/x.txt",), command="pytest mine/test_ok.py -p no:cacheprovider")

    assert v.ok is True, v.detail
    assert "record_digests" not in v.detail


def test_a_job_record_built_without_any_run_dir_record_at_all_is_not_refused(layout):
    """A job record made directly (bypassing `Supervisor.dispatch`, as several existing tests' own fixtures
    do) carries no `record_digests` key and writes none of the three run-directory records either - there was
    never anything here for a dispatch to digest, so this is not the risk this check exists for, whatever
    `created` says."""
    task = _owned_task(layout)
    run_dir = layout.runs / task.id / "T.a1"
    run_dir.mkdir(parents=True)
    rec = jobs.write(layout, {"attempt_id": "T.a1", "task_id": task.id, "adapter": "python", "phase": "RUNNING",
                             "spec": {"kind": "delivery", "run_dir": str(run_dir)}, "handle": {},
                             "created": "2027-06-01T00:00:00+00:00"})
    assert "record_digests" not in rec

    v = _deliver(layout, rec, files=("mine/x.txt",), command="pytest mine/test_ok.py -p no:cacheprovider")

    assert v.ok is True, v.detail
    assert "fell back to the current configuration" in v.detail
