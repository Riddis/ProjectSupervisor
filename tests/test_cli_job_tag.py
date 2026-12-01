"""A job tag must reach every CLI verb that queues a command, not only `supervisor cmd`. With
`SUPERVISOR_ATTEMPT` set and the state lock held (as a running loop holds it), each of
`task note`, `task set-status`, `task import`, `task deliver`, `task approve`, `task advance`, `issue resolve` and
`cmd` (the control, already covered before this fix) must queue its command tagged `{"kind": "job", "id": ...}`.
Of those, `task deliver` and `task approve` are refused on application by the route rule (no legitimate traffic
reaches either from a job's own command) and `issue resolve` fails on its own missing issue; each failure opens
its own deduped owner issue, and `outcome_for_job` returns the first of them. With the variable unset the same
verbs must stay interactive, apply cleanly (deliver/approve included — the route rule never sees an interactive
submission), and open nothing but the still-missing-issue failure — this is the same guarantee, unchanged."""
from __future__ import annotations

import json

import yaml
from typer.testing import CliRunner

from supervisor import commands, tasks
from supervisor.cli import app
from supervisor.locks import FileLock
from tests.conftest import make_task

# One CLI invocation per verb the finding names, plus `cmd` as the pre-existing control. All but `issue resolve`
# are set up (below) to succeed when applied, so exactly one failure - and one owner issue - is unambiguous.
_INVOCATIONS = [
    ("task.note", ["task", "note", "A", "hello"]),
    ("task.set_status", ["task", "set-status", "A", "NOT_STARTED"]),
    ("task.import", ["task", "import", "--seed", "seed.yaml"]),
    ("task.deliver", ["task", "deliver", "A", "a" * 64]),
    ("task.approve", ["task", "approve", "A", "a" * 64]),
    ("task.advance", ["task", "advance", "A"]),
    ("issue.resolve", ["issue", "resolve", "I-999", "--resolution", "x"]),
    ("task.note", ["cmd", "task.note", "--payload", '{"task_id": "A", "note": "via cmd"}']),
]


def _queue_every_verb(layout):
    """Hold the state lock (as a running loop would) and run each invocation above; every one queues (never
    applies) its command. Returns the `submitted_by` tag of each queued command, in order."""
    make_task(layout, "A")
    tasks.record_delivery(layout, "A", "a" * 64, actor="system")  # so deliver/approve/advance below are no-ops
    (layout.root / "seed.yaml").write_text(yaml.safe_dump({"tasks": [{"id": "A"}]}), encoding="utf-8")
    runner = CliRunner()
    tags = []
    with FileLock(layout.lock, owner="supervisor"):
        for _kind, argv in _INVOCATIONS:
            r = runner.invoke(app, argv)
            assert r.exit_code == 0, r.output
            queued = sorted(layout.commands.glob("*.json"), key=lambda p: p.stat().st_mtime)
            tags.append(json.loads(queued[-1].read_text(encoding="utf-8"))["submitted_by"])
    return tags


def test_every_verb_tags_its_command_as_the_job_when_supervisor_attempt_is_set(layout, monkeypatch):
    monkeypatch.setenv("SUPERVISOR_ATTEMPT", "A.a1")
    tags = _queue_every_verb(layout)
    assert tags == [{"kind": "job", "id": "A.a1"}] * len(_INVOCATIONS)

    outcomes = commands.apply_all(layout)
    failed = {o["kind"] for o in outcomes if not o["ok"]}
    # task.deliver and task.approve: refused by the route rule, tagged as coming from a job's own command, not
    # because a job cannot reach them -- the same command applied interactively (below) still works.
    assert failed == {"task.deliver", "task.approve", "issue.resolve"}

    issues = list(layout.issues.glob("I-*.yaml"))
    assert len(issues) == 3
    detail = "\n".join(p.read_text(encoding="utf-8") for p in issues)
    assert "task.deliver" in detail and "task.approve" in detail and "issue.resolve" in detail
    first_failed = next(o for o in outcomes if not o["ok"])
    assert commands.outcome_for_job(layout, "A.a1") == first_failed


def test_the_same_verbs_stay_interactive_with_no_job_id_and_open_nothing(layout, monkeypatch):
    monkeypatch.delenv("SUPERVISOR_ATTEMPT", raising=False)
    tags = _queue_every_verb(layout)
    assert all(t.get("kind") == "interactive" and "actor" in t for t in tags)

    outcomes = commands.apply_all(layout)
    failed = [o for o in outcomes if not o["ok"]]
    # The route rule never sees an interactive submission: task.deliver and task.approve both apply cleanly here,
    # the same commands the job-tagged test above has refused.
    assert len(failed) == 1 and failed[0]["kind"] == "issue.resolve"

    assert list(layout.issues.glob("I-*.yaml")) == []
    assert commands.outcome_for_job(layout, "A.a1") is None
