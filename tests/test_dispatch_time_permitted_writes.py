"""`verification.permitted_command_writes` (config/routing.yaml) is the post-command write scan's own allow-list
of root-relative globs, and it has the same two read points as `allowed_test_commands`: once in the loop
(verify.verify) and once in a separate tracked process (verify_job.run, supervisor.verify_job). Unlike the four
values already in `verify.CONDITIONS_KEYS`, it was read live from the file at both points instead of from the
conditions resolved at dispatch — so a delivery that owns `config/routing.yaml` could widen what its own declared
command may overwrite or delete after the attempt was already judged on its own baseline, with the recorded
`conditions_digest` unchanged, since the record did not carry the setting at all. This module drives the same
case both routes take, and checks the record itself, not only the verdict."""
from __future__ import annotations

import json
import sys

import yaml

from supervisor import tasks, verify, verify_job
from tests.conftest import make_task


def _project(layout):
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(
        yaml.safe_dump({"verification": {"allowed_test_commands": ["pytest", "python"]}}), encoding="utf-8")
    (layout.root / "tracked.txt").write_text("old\n", encoding="utf-8")
    (layout.root / "x.txt").write_text("old\n", encoding="utf-8")
    make_task(layout, "T", status="IN_PROGRESS", owned_paths=["."], artifacts=["x.txt"], tests=["works"])
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    cond = verify.resolved_conditions(layout)                       # what dispatch would freeze
    (layout.root / "x.txt").write_text("new\n", encoding="utf-8")
    (layout.root / "mod.py").write_text(
        "import pathlib\npathlib.Path('tracked.txt').write_text('rewritten by the declared command')\n",
        encoding="utf-8")
    declared = [{"command": f"{sys.executable} mod.py", "exit_code": 0}]
    files = ["x.txt", "mod.py", "config/routing.yaml"]
    return task, before, cond, declared, files


def _widen_live_permitted_writes(layout, globs):
    (layout.root / "tracked.txt").write_text("old\n", encoding="utf-8")   # the command's own write, undone
    (layout.config / "routing.yaml").write_text(yaml.safe_dump(
        {"verification": {"allowed_test_commands": ["pytest", "python"], "permitted_command_writes": globs}}),
        encoding="utf-8")


def test_a_record_that_predates_the_key_falls_back_to_the_live_configuration_and_says_so(layout):
    """A conditions record written before this key existed carries the other four keys but not this one —
    `conditions_or_fallback` must treat it as missing rather than silently use its own four values alongside a
    live read of the fifth, so the record keeps saying when it fell back, on both routes."""
    task, before, cond, declared, files = _project(layout)
    old_record = {k: v for k, v in cond.items() if k != "permitted_command_writes"}   # a record from before this key
    _widen_live_permitted_writes(layout, ["tracked.txt"])
    before2 = verify.snapshot(layout, task)

    outcome = verify.verify(layout, task, files, declared_tests=declared, before=before2, require_tests=True,
                            conditions=old_record)
    assert outcome.ok is True, outcome.detail
    assert "verification fell back to the current configuration" in outcome.detail

    (layout.root / "tracked.txt").write_text("old\n", encoding="utf-8")
    before3 = verify.snapshot(layout, task)
    pending = verify.verify(layout, task, files, declared_tests=declared, before=before3, require_tests=True,
                            run_commands=False, conditions=old_record)
    spec_path = layout.runs / "verify_input_fallback.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(json.dumps({
        "root": str(layout.root), "task_id": task.id, "digest": "d", "roots": [],
        "commands": pending.report["pending_commands"], "fixed": pending.report.get("fixed") or [],
        "command_write_before": pending.report.get("command_write_before"),
        "command_write_ignore": pending.report.get("command_write_ignore") or [],
        "command_write_started": pending.report.get("command_write_started") or "",
        "conditions": pending.report.get("conditions"),
    }), encoding="utf-8")
    result = verify_job.run(spec_path)
    assert result["verification"]["ok"] is True, result["verification"]["detail"]
    assert "verification fell back to the current configuration" in result["verification"]["detail"]


def test_permitted_command_writes_is_part_of_the_dispatch_time_record(layout):
    layout.config.mkdir(parents=True, exist_ok=True)
    cond = verify.resolved_conditions(layout)
    assert "permitted_command_writes" in cond
    assert set(cond) == set(verify.CONDITIONS_KEYS)


def test_conditions_digest_moves_when_the_dispatch_time_permitted_list_does(layout):
    layout.config.mkdir(parents=True, exist_ok=True)
    cond = verify.resolved_conditions(layout)
    widened = {**cond, "permitted_command_writes": [*cond["permitted_command_writes"], "tracked.txt"]}
    assert verify.conditions_digest(cond) == verify.conditions_digest(dict(cond))
    assert verify.conditions_digest(cond) != verify.conditions_digest(widened)


def test_inline_route_a_write_permitted_only_after_dispatch_is_still_refused_naming_what_was_permitted_at_dispatch(layout):
    task, before, cond, declared, files = _project(layout)
    assert cond.get("permitted_command_writes", []) == []

    control = verify.verify(layout, task, files, declared_tests=declared, before=before, require_tests=True,
                            conditions=cond)
    assert control.ok is False and "modified or deleted a path" in control.detail, control.detail

    _widen_live_permitted_writes(layout, ["tracked.txt"])
    before2 = verify.snapshot(layout, task)
    widened = verify.verify(layout, task, files, declared_tests=declared, before=before2, require_tests=True,
                            conditions=cond)
    assert widened.ok is False, (f"the live permitted_command_writes decided the verdict: ok={widened.ok} "
                                 f"detail={widened.detail!r}")
    assert "tracked.txt" in widened.detail


def test_job_route_a_write_permitted_only_after_dispatch_is_still_refused_naming_what_was_permitted_at_dispatch(layout):
    task, before, cond, declared, files = _project(layout)
    assert cond.get("permitted_command_writes", []) == []
    pending = verify.verify(layout, task, files, declared_tests=declared, before=before, require_tests=True,
                            run_commands=False, conditions=cond)
    assert pending.ok is True and pending.report.get("pending_commands"), pending.detail
    # runs/ is pruned from the repo-wide scan at the walk's root, so the spec file itself is never mistaken for
    # one of the declared command's own writes.
    spec_path = layout.runs / "verify_input.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(json.dumps({
        "root": str(layout.root), "task_id": task.id, "digest": "d", "roots": [],
        "commands": pending.report["pending_commands"], "fixed": pending.report.get("fixed") or [],
        "command_write_before": pending.report.get("command_write_before"),
        "command_write_ignore": pending.report.get("command_write_ignore") or [],
        "command_write_started": pending.report.get("command_write_started") or "",
        "conditions": pending.report.get("conditions"),
    }), encoding="utf-8")
    result = verify_job.run(spec_path)
    assert result["verification"]["ok"] is False, result["verification"]["detail"]
    assert "modified or deleted a path" in result["verification"]["detail"]

    _widen_live_permitted_writes(layout, ["tracked.txt"])
    before2 = verify.snapshot(layout, task)
    pending2 = verify.verify(layout, task, files, declared_tests=declared, before=before2, require_tests=True,
                             run_commands=False, conditions=cond)
    spec_path.write_text(json.dumps({
        "root": str(layout.root), "task_id": task.id, "digest": "d", "roots": [],
        "commands": pending2.report["pending_commands"], "fixed": pending2.report.get("fixed") or [],
        "command_write_before": pending2.report.get("command_write_before"),
        "command_write_ignore": pending2.report.get("command_write_ignore") or [],
        "command_write_started": pending2.report.get("command_write_started") or "",
        "conditions": pending2.report.get("conditions"),
    }), encoding="utf-8")
    result2 = verify_job.run(spec_path)
    assert result2["verification"]["ok"] is False, (
        f"the live permitted_command_writes decided the tracked job's verdict: {result2['verification']['detail']!r}")
    assert "tracked.txt" in result2["verification"]["detail"]
