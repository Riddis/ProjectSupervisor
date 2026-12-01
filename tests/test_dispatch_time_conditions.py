"""A delivery that owns config/routing.yaml can widen the list of commands that counts as proof it worked, and
verification reads that list twice: once in the loop (verify.verify) and once in a separate tracked process
(verify_job.run, supervisor.verify_job). Both reads must judge a delivery by the conditions resolved at
dispatch (verify.resolved_conditions, recorded beside before_manifest.json), never by config/routing.yaml as
the attempt leaves it. A limit lowered or raised while the attempt is open must bind the same way in both
directions and in both halves; a missing or unreadable conditions record must fall back to the live
configuration and say so in its own detail, never pass silently on the delivery's own terms."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

from supervisor import runtime, tasks, verify, verify_job
from supervisor.adapters import REGISTRY
from supervisor.loop import Supervisor
from tests.conftest import make_task


def _task(layout, tid="T"):
    make_task(layout, tid)
    return tasks.load(layout, tid)


def _set_allowed(layout, commands):
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(
        yaml.safe_dump({"verification": {"allowed_test_commands": commands}}), encoding="utf-8")


def _marker_command(layout, name):
    """A command that only an allow-list naming `python` (never the default `ALLOWED_TEST_COMMANDS`) lets
    through — the same shape a self-editing delivery would use (adding `python` to the list), so a rejection or
    an acceptance here is evidence about the allow-list actually consulted, not about a test runner's own
    output."""
    marker = layout.root / name
    script = layout.root / f"write_{name}.py"
    script.write_text(f"open({name!r}, 'w').write('x')\n", encoding="utf-8")
    return f"{sys.executable} {script.name}", marker


# --------------------------------------------------------------------------------------- the dispatch-time record

def test_dispatch_writes_a_conditions_record_beside_the_before_manifest(layout, monkeypatch):
    _task(layout)
    sup = Supervisor(layout, sleep_s=0)
    monkeypatch.setitem(REGISTRY, "claude_cli", REGISTRY["process"])
    tasks._update(layout, "T", lambda d: d.__setitem__("job", {"adapter": "claude_cli", "argv": [sys.executable, "-c", "pass"]}))
    runtime.set_decision(layout, "PAUSE")           # held: only the dispatch-time snapshot is under test
    rec = sup.dispatch(tasks.load(layout, "T"), "claude_cli")
    cond_path = Path(rec["spec"]["run_dir"]) / "conditions.json"
    assert cond_path.exists()
    recorded = json.loads(cond_path.read_text(encoding="utf-8"))
    assert set(recorded) == set(verify.CONDITIONS_KEYS)
    assert recorded["allowed_test_commands"] == verify.ALLOWED_TEST_COMMANDS


def test_the_conditions_digest_identifies_what_a_round_was_judged_by(layout):
    _set_allowed(layout, ["pytest"])
    cond = verify.resolved_conditions(layout)
    widened = {**cond, "limits": {**cond["limits"], "max_commands": cond["limits"]["max_commands"] + 1}}
    assert verify.conditions_digest(cond) == verify.conditions_digest(dict(cond))
    assert verify.conditions_digest(cond) != verify.conditions_digest(widened)
    outcome = verify.commands_outcome(True, [], [], False, conditions_digest=verify.conditions_digest(cond))
    assert outcome.report["conditions_digest"] == verify.conditions_digest(cond)


def test_dispatch_verify_carries_the_conditions_record_into_the_jobs_own_input(layout, monkeypatch):
    task = _task(layout)
    _set_allowed(layout, ["pytest"])
    dispatch_cond = verify.resolved_conditions(layout)
    before = verify.snapshot(layout, task)
    pending = verify.verify(layout, task, [], require_tests=True, run_commands=False,
                            declared_tests=[{"command": "pytest -q", "exit_code": 0}], before=before,
                            conditions=dispatch_cond)
    run_dir = layout.runs / task.id / "T.a1"
    rec = {"task_id": task.id, "attempt_id": "T.a1", "attempt": 1, "spec": {"kind": "delivery", "run_dir": str(run_dir)}}
    monkeypatch.setattr(Supervisor, "dispatch", lambda self, *a, **k: {"attempt_id": "T.v1"})
    Supervisor(layout, sleep_s=0).dispatch_verify(
        task, rec, "dg1", pending.report["pending_commands"], pending.report.get("fixed") or [],
        pending.report.get("command_write_before"), pending.report.get("command_write_ignore") or [],
        pending.report.get("command_write_started") or "", pending.report.get("conditions"))
    spec = json.loads((run_dir / "verify_input.json").read_text(encoding="utf-8"))
    assert spec["conditions"] == dispatch_cond


# --------------------------------------------------------------------------- the allow-list's two read points

def test_a_command_permitted_only_by_the_widened_list_is_rejected_with_both_lists_named(layout):
    task = _task(layout)
    _set_allowed(layout, ["pytest"])                            # the list as dispatch resolved it
    dispatch_cond = verify.resolved_conditions(layout)
    _set_allowed(layout, ["pytest", "python"])                  # the attempt's own widening, left on disk
    command, marker = _marker_command(layout, "ran_inline_widened.txt")

    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            conditions=dispatch_cond)

    assert outcome.ok is False
    assert "pytest" in outcome.detail and "python" in outcome.detail
    assert not marker.exists()


def test_the_same_delivery_passes_when_its_command_is_on_the_dispatch_time_list(layout):
    task = _task(layout)
    _set_allowed(layout, ["pytest", "python"])                  # already on the list when dispatch resolved it
    dispatch_cond = verify.resolved_conditions(layout)
    command, marker = _marker_command(layout, "ran_inline_dispatch_time.txt")

    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            conditions=dispatch_cond)

    assert outcome.ok is True, outcome.detail
    assert marker.exists()


def test_the_tracked_job_run_on_a_specification_rejects_the_same_widened_command(layout):
    """Exercises supervisor.verify_job.run() directly on a spec file - the second read point, in its own
    process, after the loop's own. If this were made to call verify.allowed_test_commands(layout) against the
    live (already widened) file instead of spec['conditions'], the command would pass and the marker would
    exist; it must not."""
    task = _task(layout)
    _set_allowed(layout, ["pytest"])
    dispatch_cond = verify.resolved_conditions(layout)
    _set_allowed(layout, ["pytest", "python"])
    command, marker = _marker_command(layout, "ran_tracked_widened.txt")
    spec_path = layout.root / "verify_input.json"
    spec_path.write_text(json.dumps({"root": str(layout.root), "task_id": task.id, "digest": "d",
                                     "commands": [{"command": command, "exit_code": 0}], "fixed": [], "roots": [],
                                     "conditions": dispatch_cond}), encoding="utf-8")

    payload = verify_job.run(spec_path)

    assert payload["verification"]["ok"] is False
    assert "pytest" in payload["verification"]["detail"] and "python" in payload["verification"]["detail"]
    assert not marker.exists()


def test_the_tracked_job_run_passes_when_the_command_is_on_the_dispatch_time_list(layout):
    task = _task(layout)
    _set_allowed(layout, ["pytest", "python"])
    dispatch_cond = verify.resolved_conditions(layout)
    command, marker = _marker_command(layout, "ran_tracked_dispatch_time.txt")
    spec_path = layout.root / "verify_input.json"
    spec_path.write_text(json.dumps({"root": str(layout.root), "task_id": task.id, "digest": "d",
                                     "commands": [{"command": command, "exit_code": 0}], "fixed": [], "roots": [],
                                     "conditions": dispatch_cond}), encoding="utf-8")

    payload = verify_job.run(spec_path)

    assert payload["verification"]["ok"] is True, payload["verification"]["detail"]
    assert marker.exists()


# ------------------------------------------------------------------------------ the three limits, both directions

def _capturing_run_declared_tests(monkeypatch):
    captured = {}

    def fake(root, declared, allowed=None, tag="verify", roots=(), timeout_s=None, budget_s=None, max_commands=None,
            layout=None, env_base_names=None, current_allowed=None):
        captured.update(timeout_s=timeout_s, budget_s=budget_s, max_commands=max_commands)
        return True, []
    monkeypatch.setattr(verify, "run_declared_tests", fake)
    return captured


def test_a_lowered_limit_is_read_from_the_stored_record_in_both_halves(layout, monkeypatch):
    task = _task(layout)
    dispatch_cond = verify.resolved_conditions(layout)
    dispatch_cond["limits"] = {"per_command_timeout_s": 7, "budget_s": 9, "max_commands": 2}
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(yaml.safe_dump(
        {"verification": {"per_command_timeout_s": 999, "budget_s": 999, "max_commands": 50}}), encoding="utf-8")
    captured = _capturing_run_declared_tests(monkeypatch)

    verify.verify(layout, task, [], declared_tests=[{"command": "pytest -q", "exit_code": 0}],
                  conditions=dispatch_cond, run_commands=True)
    assert (captured["timeout_s"], captured["budget_s"], captured["max_commands"]) == (7, 9, 2)

    captured.clear()
    spec_path = layout.root / "verify_input.json"
    spec_path.write_text(json.dumps({"root": str(layout.root), "task_id": task.id, "digest": "d",
                                     "commands": [{"command": "pytest -q", "exit_code": 0}], "fixed": [], "roots": [],
                                     "conditions": dispatch_cond}), encoding="utf-8")
    verify_job.run(spec_path)
    assert (captured["timeout_s"], captured["budget_s"], captured["max_commands"]) == (7, 9, 2)


def test_a_raised_limit_is_read_from_the_stored_record_in_both_halves(layout, monkeypatch):
    task = _task(layout)
    dispatch_cond = verify.resolved_conditions(layout)
    dispatch_cond["limits"] = {**dispatch_cond["limits"], "budget_s": 50000}   # raised past the built-in ceiling
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(yaml.safe_dump({"verification": {"budget_s": 20}}), encoding="utf-8")
    captured = _capturing_run_declared_tests(monkeypatch)

    verify.verify(layout, task, [], declared_tests=[{"command": "pytest -q", "exit_code": 0}],
                  conditions=dispatch_cond, run_commands=True)
    # the inline path clamps to the built-in ceiling (G3) - 900, not today's config value (20) and not the
    # raised record uncapped, which is exactly what shows the record (50000) was the source, not the live file
    assert captured["budget_s"] == verify.TEST_BUDGET_S

    captured.clear()
    spec_path = layout.root / "verify_input.json"
    spec_path.write_text(json.dumps({"root": str(layout.root), "task_id": task.id, "digest": "d",
                                     "commands": [{"command": "pytest -q", "exit_code": 0}], "fixed": [], "roots": [],
                                     "conditions": dispatch_cond}), encoding="utf-8")
    verify_job.run(spec_path)
    assert captured["budget_s"] == 50000                        # the tracked job honours it, no clamp


# ---------------------------------------------------------------- a missing or unreadable conditions record

def test_a_missing_conditions_record_falls_back_to_the_current_configuration_and_says_so(layout):
    task = _task(layout)
    _set_allowed(layout, ["python"])
    command, marker = _marker_command(layout, "fallback_inline.txt")

    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}], conditions=None)

    assert outcome.ok is True and marker.exists()                # fell back to the live list, which permits it
    assert "verification fell back to the current configuration" in outcome.detail


def test_a_missing_conditions_record_falls_back_in_the_tracked_job_too(layout):
    task = _task(layout)
    _set_allowed(layout, ["python"])
    command, marker = _marker_command(layout, "fallback_tracked.txt")
    spec_path = layout.root / "verify_input.json"
    spec_path.write_text(json.dumps({"root": str(layout.root), "task_id": task.id, "digest": "d",
                                     "commands": [{"command": command, "exit_code": 0}], "fixed": [], "roots": []}),
                         encoding="utf-8")                        # no "conditions" key at all: an old spec shape

    payload = verify_job.run(spec_path)

    assert payload["verification"]["ok"] is True and marker.exists()
    assert "verification fell back to the current configuration" in payload["verification"]["detail"]


def test_an_unreadable_conditions_record_is_treated_as_missing_by_the_loop(layout):
    sup = Supervisor(layout, sleep_s=0)
    run_dir = layout.root / "runs" / "T" / "T.a1"
    run_dir.mkdir(parents=True)
    (run_dir / "conditions.json").write_text("{not valid json", encoding="utf-8")

    assert sup._resolved_conditions({"spec": {"run_dir": str(run_dir)}}) is None
