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

from supervisor import commands, inbox, tasks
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


# ------------------------------------------------------------------ the CLI spelling of a job-tagged
# task.set_status that carries force: refused by the route rule like task.deliver/task.approve above, whether the
# command claims the CLI's own default actor (the reviewer's own route) or an explicit, non-owner role


def test_cmd_verbs_default_actor_is_enough_for_a_job_tagged_forced_set_status_and_is_still_refused(layout, monkeypatch):
    """`supervisor cmd` defaults `--actor owner` (cli.py:740) with no flag at all: a job-tagged `task.set_status`
    carrying `force` would have satisfied `set_status()`'s own identity check this way and reached COMPLETE with
    nothing delivered. The route rule now refuses the kind outright, before that check is ever reached."""
    monkeypatch.setenv("SUPERVISOR_ATTEMPT", "A.a1")
    make_task(layout, "A")
    runner = CliRunner()
    with FileLock(layout.lock, owner="supervisor"):
        r = runner.invoke(app, ["cmd", "task.set_status", "--payload",
                                json.dumps({"task_id": "A", "status": "COMPLETE", "force": True, "note": "ship it"})])
        assert r.exit_code == 0, r.output
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is False
    assert "route rule" in outcome["error"] and "A.a1" in outcome["error"] and "task.set_status" in outcome["error"]
    assert "owner runs it interactively instead" in outcome["error"]
    t = tasks.load(layout, "A")
    assert t.status.value == "NOT_STARTED" and t.forced is None
    assert len(list(layout.issues.glob("I-*.yaml"))) == 1


def test_task_set_status_cli_verb_job_tagged_with_force_is_refused_for_an_explicit_role_actor_too(layout, monkeypatch):
    """The refusal does not depend on which actor a job-tagged command claims: an explicit, non-owner role fails
    the same way (the route rule reads the kind and the job tag, never the actor, before any handler runs)."""
    monkeypatch.setenv("SUPERVISOR_ATTEMPT", "A.a1")
    make_task(layout, "A")
    runner = CliRunner()
    with FileLock(layout.lock, owner="supervisor"):
        r = runner.invoke(app, ["task", "set-status", "A", "COMPLETE", "--note", "ship it",
                                "--actor", "engineer", "--force"])
        assert r.exit_code == 0, r.output
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is False
    assert "route rule" in outcome["error"] and "A.a1" in outcome["error"] and "task.set_status" in outcome["error"]
    assert "owner runs it interactively instead" in outcome["error"]
    t = tasks.load(layout, "A")
    assert t.status.value == "NOT_STARTED" and t.forced is None
    assert len(list(layout.issues.glob("I-*.yaml"))) == 1


def test_an_interactive_force_with_no_job_markers_still_works_and_records_the_owner(layout, monkeypatch):
    """Control: an interactive `--force` (no `SUPERVISOR_ATTEMPT`, no job tag) is untouched by the new refusal --
    it never reaches the route rule, which only ever looks at a command tagged as a job's own."""
    monkeypatch.delenv("SUPERVISOR_ATTEMPT", raising=False)
    make_task(layout, "A")
    runner = CliRunner()
    r = runner.invoke(app, ["task", "set-status", "A", "COMPLETE", "--note", "ship it", "--actor", "owner", "--force"])
    assert r.exit_code == 0, r.output
    t = tasks.load(layout, "A")
    assert t.status.value == "COMPLETE"
    assert t.forced["by"] == "owner" and t.forced["note"] == "ship it"
    assert list(layout.issues.glob("I-*.yaml")) == []


# ------------------------------------------------------------------ the in-process `inbox answer` verb: it calls
# `inbox.answer()` directly, with no queue in between, so the route rule above (which only ever sees a *queued*
# command) never sees it at all; only the single-writer lock (`cli._writer()`) stands between a job-tagged
# session and signing as the owner.


def _waiting_approval(layout, tid="A"):
    """A task waiting on a human, with an open approval-kind item for it (the loop's own shape)."""
    digest = "a" * 64
    make_task(layout, tid, status="IN_PROGRESS", human="required", owned_paths=["x"])
    tasks.record_delivery(layout, tid, digest, actor="loop", paths=["x"])
    tasks.record_verification(layout, tid, digest, True)
    tasks.advance(layout, tid)
    card = inbox.create(layout, for_role="owner", subject=f"Approve delivery: {tid}", summary="needs approval",
                        kind=inbox.APPROVAL_KIND, allowed_responses=inbox.APPROVAL_RESPONSES, from_="loop",
                        task_id=tid, approval_digest=digest)
    return card


def test_the_in_process_inbox_answer_verb_refuses_a_job_tagged_session_but_still_signs_interactively(layout, monkeypatch):
    """`supervisor inbox answer` (cli.py's own typer command) calls `inbox.answer()` directly, with `by` defaulting
    to `owner` and no command ever queued -- so the route rule that already refuses a job-tagged `inbox.answer`
    sent through the command queue (above) never sees this verb at all. With `SUPERVISOR_ATTEMPT` set and no
    loop holding the lock, it must now refuse the same way a queued answer to an approval item would, naming
    `supervisor cmd` as where the owner acts instead -- not sign the approval and carry the task to COMPLETE.
    The identical command with no job markers is the ordinary owner-at-the-keyboard path and is untouched: it
    still signs the approval and carries the task to COMPLETE, `(owner, interactive)`."""
    card = _waiting_approval(layout)
    runner = CliRunner()
    monkeypatch.setenv("SUPERVISOR_ATTEMPT", "A.a1.s1")
    r = runner.invoke(app, ["inbox", "answer", card["id"], "ACCEPT"])
    assert r.exit_code != 0, r.output
    assert "supervisor" in r.output and "cmd" in r.output, r.output   # `supervisor cmd` -- rich wraps the box, not the words
    t = tasks.load(layout, "A")
    assert t.status.value == "WAITING_FOR_HUMAN"
    assert t.delivery.approvals == []

    monkeypatch.delenv("SUPERVISOR_ATTEMPT", raising=False)
    r = runner.invoke(app, ["inbox", "answer", card["id"], "ACCEPT"])
    assert r.exit_code == 0, r.output
    t = tasks.load(layout, "A")
    assert t.status.value == "COMPLETE"
    [approval] = t.delivery.approvals
    assert approval.actor_class == "owner" and approval.route == "interactive"


# ------------------------------------------------------------------ controls: the three things this fix must not
# move -- the locked path's own pre-existing refusal, the loop's/tests' own in-process call, and the four
# interactive verbs round 1 proved


def test_the_in_process_inbox_answer_verb_still_refuses_while_the_loop_holds_the_lock(layout, monkeypatch):
    """Control: the pre-existing single-writer refusal (no job markers at all -- just a running loop holding
    `state/.lock`) is unmoved by the new job-marker check above, and still points at `supervisor cmd`."""
    card = _waiting_approval(layout)
    monkeypatch.delenv("SUPERVISOR_ATTEMPT", raising=False)
    runner = CliRunner()
    with FileLock(layout.lock, owner="supervisor"):
        r = runner.invoke(app, ["inbox", "answer", card["id"], "ACCEPT"])
    assert r.exit_code != 0, r.output
    assert "state/.lock" in r.output and "supervisor" in r.output and "cmd" in r.output
    t = tasks.load(layout, "A")
    assert t.status.value == "WAITING_FOR_HUMAN"
    assert t.delivery.approvals == []


def test_the_loops_and_tests_own_in_process_inbox_answer_call_still_works(layout, monkeypatch):
    """Control: the loop's own in-process call (`loop.py`'s direct `inbox.answer()`, the same module function the
    test suite's own `testing.answer()` helper calls) is untouched -- the new refusal lives only in the CLI's
    typer command, never in `inbox.answer()` itself, so a job-tagged session is irrelevant to a caller that never
    goes through the CLI at all."""
    card = _waiting_approval(layout)
    monkeypatch.setenv("SUPERVISOR_ATTEMPT", "A.a1.s1")          # irrelevant to a direct, in-process call
    item = inbox.answer(layout, card["id"], "ACCEPT", by="owner")
    assert item["status"] == "answered"
    t = tasks.load(layout, "A")
    assert t.status.value == "COMPLETE"
    [approval] = t.delivery.approvals
    assert approval.actor_class == "owner" and approval.route == "interactive"


def test_the_four_interactive_cli_verbs_still_reach_complete_with_no_job_markers(layout, monkeypatch):
    """Control: `task deliver`/`verify`/`review`/`approve` run by hand, with no job markers, still reach
    COMPLETE as an interactive owner -- none of those four verbs is changed by this file's own fix."""
    monkeypatch.delenv("SUPERVISOR_ATTEMPT", raising=False)
    make_task(layout, "A", status="IN_PROGRESS", reviewer=["code_review"], human="required", owned_paths=["x"])
    (layout.root / "x").write_text("built\n", encoding="utf-8")
    digest = "a" * 64
    runner = CliRunner()
    for argv in (["task", "deliver", "A", digest, "--paths", "x"],
                 ["task", "verify", "A", digest],
                 ["task", "review", "A", digest, "code_review", "ACCEPT"],
                 ["task", "approve", "A", digest]):
        r = runner.invoke(app, argv)
        assert r.exit_code == 0, (argv, r.output)
    t = tasks.load(layout, "A")
    assert t.status.value == "COMPLETE"
    assert t.delivery.verification.actor_class == "owner" and t.delivery.verification.route == "interactive"
    assert t.delivery.reviews[0].actor_class == "owner" and t.delivery.approvals[0].actor_class == "owner"
    assert list(layout.issues.glob("I-*.yaml")) == []
