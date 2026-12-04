"""A result whose own status is BLOCKED must be routed exactly as any other BLOCKED result is, never as a
capacity (or time-limit) handoff continuation — whatever the first line of its run directory's HANDOFF.md says.
A genuine capacity handoff (a continuation-worthy result carrying that marker, with no BLOCKED status) must still
be continued: the fix narrows what counts as a handoff, it must not close the route a real one rides on."""
import json
import os
import sys
from pathlib import Path

import pytest

from supervisor import jobs, tasks
from supervisor import loop as loop_mod
from supervisor.adapters import REGISTRY
from supervisor.adapters.base import Result
from supervisor.loop import Supervisor
from tests.conftest import make_task

MARKER = "CAPACITY HANDOFF: INCOMPLETE"
FAKE = str(Path(__file__).resolve().parent / "fixtures" / "fake_claude.py")


class FakeClaude(REGISTRY["claude_cli"].__class__):
    name = "claude_cli"

    def command(self, spec):
        argv = super().command(spec)
        return [sys.executable, FAKE] + argv[1:]


@pytest.fixture(autouse=True)
def fake_adapter(monkeypatch):
    monkeypatch.setitem(REGISTRY, "claude_cli", FakeClaude())
    os.environ["FAKE_CLAUDE_MODE"] = "ok"   # irrelevant: each test overrides the ingested Result itself
    yield
    os.environ.pop("FAKE_CLAUDE_MODE", None)


def _dispatch(layout, tid):
    make_task(layout, tid, job={"adapter": "claude_cli", "role": "engineer"})
    sup = Supervisor(layout, sleep_s=0)
    rec = sup.dispatch(tasks.load(layout, tid), "claude_cli")
    return sup, rec


def _log_events(layout, tid):
    return [e for e in (json.loads(line) for line in layout.log.read_text().splitlines() if line.strip())
           if e.get("task") == tid]


def test_a_blocked_result_is_routed_as_blocked_even_though_its_handoff_file_opens_with_the_capacity_marker(layout, monkeypatch):
    sup, rec = _dispatch(layout, "B")
    run_dir = Path(rec["spec"]["run_dir"])
    (run_dir / "HANDOFF.md").write_text(
        MARKER + "\n\nNot a capacity issue: this needs an owner decision before anything else here can move; "
        "nothing in this attempt is waiting on a reset.", encoding="utf-8")
    calls = []
    def fake_record_failure(supervisor, task_id, source, detail, event=None, retry=True, reason=None, immediate=False):
        calls.append((source, retry))
        return {"action": "escalate"}
    monkeypatch.setattr(loop_mod.escalation_mod, "record_failure", fake_record_failure)
    sup.ingest(rec, Result(status="BLOCKED", notes="cannot proceed without an owner decision"))
    recs = jobs.for_task(layout, "B")
    assert len(recs) == 1 and recs[0]["result"] == "BLOCKED" and not recs[0].get("continued")
    assert calls == [("worker_blocked", False)]        # the ordinary BLOCKED route: straight to the exception route
    assert not any(e.get("event") == "job_requeued" for e in _log_events(layout, "B"))


def test_a_genuine_capacity_handoff_is_still_continued(layout):
    sup, rec = _dispatch(layout, "G")
    run_dir = Path(rec["spec"]["run_dir"])
    (run_dir / "HANDOFF.md").write_text(
        MARKER + "\n\nRan out of room before finishing; pick up from here.", encoding="utf-8")
    sup.ingest(rec, Result(status="PARTIAL", notes="ran out of room"))
    recs = jobs.for_task(layout, "G")
    assert len(recs) == 2
    assert recs[0]["result"] == "PARTIAL" and recs[0]["continued"] is True
    assert recs[1]["phase"] == "PREPARED"               # the continuation, queued before this attempt closed
    requeued = [e for e in _log_events(layout, "G") if e.get("event") == "job_requeued"]
    assert requeued and requeued[0]["reason"] == "capacity handoff"
