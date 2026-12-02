"""The identity rule's refusal for `task.approve` and `plan.apply` must name a flag the CLI verb it points at
actually accepts. Checked against that verb's own click option set (read out of the tree), never against a
literal this suite also writes -- a second wrong word in the message must still fail this case."""
from __future__ import annotations

import re

import typer
from typer.testing import CliRunner

from supervisor import commands, tasks as tasks_mod
from supervisor.cli import app

from tests.conftest import make_task

DG = "f" * 64
_FLAG = re.compile(r"--[A-Za-z][A-Za-z0-9-]*")


def _own_option_strings(command_path):
    """The literal --flags a typer/click command defines for itself, read out of the live command tree."""
    cmd = typer.main.get_command(app)
    for part in command_path:
        cmd = cmd.commands[part]
    opts = set()
    for param in cmd.params:
        opts.update(getattr(param, "opts", ()))
    return opts


def _named_flag(message):
    """The flag the refusal names after 'or with', read out of the message itself."""
    tail = message.rsplit("or with", 1)[1]
    return _FLAG.search(tail).group(0)


def _waiting(layout):
    make_task(layout, "T", status="IN_PROGRESS", human="required", owned_paths=["x"])
    tasks_mod.record_delivery(layout, "T", DG, actor="loop", paths=["x"])
    tasks_mod.record_verification(layout, "T", DG, True)
    tasks_mod.advance(layout, "T")


def test_task_approve_identity_refusal_names_a_flag_task_approve_actually_has(layout, monkeypatch):
    monkeypatch.delenv("SUPERVISOR_ATTEMPT", raising=False)
    _waiting(layout)
    out = commands.submit_or_apply(layout, "task.approve", {"task_id": "T", "digest": DG}, actor="engineer")
    assert out["ok"] is False and "identity rule" in out["error"]
    assert "the owner approves from the approval item" in out["error"], (
        f"the approval-item clause must still read as it stood: {out['error']!r}")
    flag = _named_flag(out["error"])
    own = _own_option_strings(["task", "approve"])
    assert flag in own, f"the message names {flag!r}, which `task approve`'s own options do not define: {sorted(own)}"
    r = CliRunner().invoke(app, ["task", "approve", "T", DG, flag, "owner"])
    assert "No such option" not in r.output, (
        f"`task approve ... {flag} owner` is a usage error: exit={r.exit_code} out={r.output!r}")
    assert r.exit_code == 0, r.output


def test_plan_apply_identity_refusal_names_a_flag_plan_apply_actually_has(layout, monkeypatch):
    monkeypatch.delenv("SUPERVISOR_ATTEMPT", raising=False)
    from supervisor import plans as plans_mod
    plan_id = "T1.d1"
    make_task(layout, "T0", status="NOT_STARTED", owned_paths=["x"])
    make_task(layout, "T1", status="BLOCKED", deps=["T0"], owned_paths=["x"])
    doc = {"plan_schema": 1, "id": plan_id, "subject": {"task": "T1"}, "reason": "repair this task",
          "expected_rev": {"T1": 1},
          "operations": [{"op": "remove_dependency", "task": "T1", "depends_on": ["T0"]},
                         {"op": "resume", "task": "T1", "as": "ready"}]}
    plans_mod.propose(layout, doc, by="diagnosis")
    out = commands.submit_or_apply(layout, "plan.apply", {"plan_id": plan_id}, actor="engineer")
    assert out["ok"] is False and "identity rule" in out["error"]
    assert "the owner applies a plan from its own apply_plan choice" in out["error"], (
        f"the approval-item clause must still read as it stood: {out['error']!r}")
    flag = _named_flag(out["error"])
    own = _own_option_strings(["plan", "apply"])
    assert flag in own, f"the message names {flag!r}, which `plan apply`'s own options do not define: {sorted(own)}"
    r = CliRunner().invoke(app, ["plan", "apply", plan_id, flag, "owner"])
    assert "No such option" not in r.output, (
        f"`plan apply ... {flag} owner` is a usage error: exit={r.exit_code} out={r.output!r}")
    assert r.exit_code == 0, r.output
