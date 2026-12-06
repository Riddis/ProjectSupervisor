import json, os, sys, time
import pytest
import yaml

from supervisor import capacity, jobs, tasks
from supervisor._vendor.contract import CapacityDeferred
from supervisor.adapters import REGISTRY
from supervisor.loop import Supervisor
from supervisor.models.task import TaskStatus
from tests.conftest import make_task

FAKE = str(__import__("pathlib").Path(__file__).resolve().parent / "fixtures" / "fake_claude.py")


def ctask(layout, tid="C", mode="ok", reviewer=()):
    make_task(layout, tid, reviewer=reviewer)
    def fn(doc):
        doc["cost_category"] = "claude"
        doc["job"] = {"adapter": "claude_cli", "role": "engineer", "executable": sys.executable, "timeout_s": 60}
        doc["artifacts"] = ["out/fake.txt"]
        doc["tests"] = []                     # no declared tests → no test evidence required (verify.py)
    tasks._update(layout, tid, fn)
    os.environ["FAKE_CLAUDE_MODE"] = mode


class FakeClaude(REGISTRY["claude_cli"].__class__):
    name = "claude_cli"

    def command(self, spec):
        argv = super().command(spec)
        return [sys.executable, FAKE] + argv[1:]


@pytest.fixture(autouse=True)
def fake_adapter(monkeypatch):
    monkeypatch.setitem(REGISTRY, "claude_cli", FakeClaude())
    yield
    os.environ.pop("FAKE_CLAUDE_MODE", None)


def run_until_done(layout, tid, timeout=20):
    sup = Supervisor(layout, sleep_s=0)
    deadline = time.time() + timeout
    while time.time() < deadline:
        sup.once()
        # the adapter's own delivery record, not the last record written for the task: a classified
        # deterministic failure's diagnosis job can land behind it in the same turn (2.13.0).
        recs = [r for r in jobs.for_task(layout, tid) if jobs.kind_of(r) == "delivery"]
        if recs and (recs[-1]["phase"] in ("DONE", "FAILED") or float(recs[-1].get("deferred_until") or 0) > time.time()):
            return sup                                              # finished, or parked on a capacity deferral
        time.sleep(0.2)
    raise AssertionError("job never finished")


def test_write_scope_emits_both_a_relative_and_an_absolute_rule(layout):
    """a bare cwd-relative gitignore pattern never matched the absolute path Write/Edit
    actually receive, so the confined review lane's own HANDOFF.md write was silently denied."""
    from supervisor.adapters.claude_cli import write_scope
    run_dir = layout.runs / "T" / "T.a1"
    rules = write_scope(layout, run_dir, "run_dir")
    resolved = run_dir.resolve().as_posix()
    drive, rest = resolved[0], resolved[2:]
    assert rules == ["runs/T/T.a1/**", f"//{drive.lower()}{rest}/**"]
    assert write_scope(layout, run_dir, None) is None
    assert write_scope(layout, run_dir, "custom/path/**") == ["custom/path/**"]


def test_review_lane_command_emits_edit_rules_for_both_write_scope_forms(layout):
    """A probe against the real CLI found the Write tool is governed by `Edit(<path>)` permission rules, never
    by a `Write(<path>)` rule in any spelling: the confined review lane's own HANDOFF.md write was denied in
    every one of three shipped versions until the allow rule named `Edit`, not `Write`."""
    make_task(layout, "R", reviewer=())
    def fn(doc):
        doc["job"] = {"adapter": "claude_cli", "role": "code_review", "write_scope": "run_dir", "tools": "reviewer"}
    tasks._update(layout, "R", fn)
    ad = REGISTRY["claude_cli"]
    spec = ad.prepare(layout, tasks.load(layout, "R"), "R.a1")
    assert isinstance(spec["write_scope"], list)             # the persisted spec carries the list form
    argv = ad.command(spec)
    allow = argv[argv.index("--allowedTools") + 1:]
    assert any(a.startswith("Edit(runs/R/R.a1") for a in allow)
    assert any(a.startswith("Edit(//") for a in allow)
    assert not any(a.startswith("Write(") for a in allow)   # never matches a real Write call on this CLI version


def test_command_tolerates_a_stale_string_write_scope_from_a_pre_fix_job_record(layout):
    """a job record PREPARED before the list-form fix landed (and relaunched after it, e.g. a
    crash-recovery continuation) still carries write_scope as a single string on disk. command() used to iterate
    it character by character, silently stripping all write capability from the recovered attempt."""
    make_task(layout, "r2", reviewer=())
    def fn(doc):
        doc["job"] = {"adapter": "claude_cli", "role": "code_review", "write_scope": "run_dir", "tools": "reviewer"}
    tasks._update(layout, "r2", fn)
    ad = REGISTRY["claude_cli"]
    spec = ad.prepare(layout, tasks.load(layout, "r2"), "r2.a1")
    spec["write_scope"] = spec["write_scope"][0]              # simulate the pre-fix persisted shape
    argv = ad.command(spec)
    allow = argv[argv.index("--allowedTools") + 1:]
    edit_rules = [a for a in allow if a.startswith("Edit(")]
    assert edit_rules == [f"Edit({spec['write_scope']})"]  # exactly one rule for the whole scope, not one per char


def test_command_shape(layout):
    ctask(layout)
    ad = REGISTRY["claude_cli"]
    spec = ad.prepare(layout, tasks.load(layout, "C"), "C.a1")
    argv = ad.command(spec)
    assert argv[2:5] == ["-p", "--model", "sonnet"] and "--output-format" in argv and "stream-json" in argv
    assert "--permission-mode" in argv and "dontAsk" in argv and "--session-id" in argv
    assert "--allowedTools" in argv and any(a.startswith("Bash(python") for a in argv) and "Bash(git push *)" in argv
    assert "Edit" in argv[argv.index("--allowedTools"):] and "--permission-prompts" not in argv
    env = ad.env(spec)
    assert "CLAUDECODE" not in env and "ANTHROPIC_API_KEY" not in env and env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert (layout.runs / "C" / "C.a1" / "prompt.md").read_text(encoding="utf-8").count("HANDOFF_REQUEST.json") == 1


BATCH_HINT_MARKER = "independent tool calls into one message"   # must match the sentence handoff.instructions() adds


def test_autocompact_and_batch_hint_absent_by_default(layout):
    """An unconfigured project (no routing.yaml key for either option) behaves exactly as today: no
    `--autocompact` on the command line, no tool-batching sentence in the dispatched instructions."""
    ctask(layout)
    ad = REGISTRY["claude_cli"]
    spec = ad.prepare(layout, tasks.load(layout, "C"), "C.a1")
    argv = ad.command(spec)
    assert "--autocompact" not in argv
    prompt = (layout.runs / "C" / "C.a1" / "prompt.md").read_text(encoding="utf-8")
    assert BATCH_HINT_MARKER not in prompt


def test_autocompact_and_batch_hint_appear_when_configured(layout):
    """Each option is gated by its own routing.yaml key under `claude:`."""
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(
        yaml.safe_dump({"claude": {"autocompact_tokens": 150000, "batch_tool_calls": True}}), encoding="utf-8")
    ctask(layout)
    ad = REGISTRY["claude_cli"]
    spec = ad.prepare(layout, tasks.load(layout, "C"), "C.a1")
    argv = ad.command(spec)
    assert argv[argv.index("--autocompact") + 1] == "150000"
    prompt = (layout.runs / "C" / "C.a1" / "prompt.md").read_text(encoding="utf-8")
    assert BATCH_HINT_MARKER in prompt


def test_ok_run_parses_result_and_capacity(layout):
    ctask(layout, mode="ok")
    run_until_done(layout, "C")
    t = tasks.load(layout, "C")
    assert t.status == TaskStatus.COMPLETE and t.paths == ["out/fake.txt"]
    run_dir = layout.runs / "C" / "C.a1.s1"
    meta = json.loads((run_dir / "result_meta.json").read_text())
    assert meta["session_id"] and meta["model_usage"]["claude-sonnet-5"]["inputTokens"] == 100
    w = capacity.windows(layout)["claude"]["windows"]
    assert {x["name"]: x["remaining_percent"] for x in w} == {"five_hour": 58.0, "seven_day": 90.0}


def test_missing_json_triggers_one_followup(layout):
    ctask(layout, mode="nojson")
    run_until_done(layout, "C")
    run_dir = layout.runs / "C" / "C.a1.s1"
    assert (run_dir / "followup_stdout.jsonl").exists()
    assert tasks.load(layout, "C").status == TaskStatus.COMPLETE


def test_auth_failure_is_unavailable_not_failed(layout):
    """A lapsed login is unavailable, not a failed attempt: no fallback is configured for
    engineer here, so it waits token-free on the same lane exactly like a reported usage limit - never FAILED,
    never spending a revision."""
    ctask(layout, mode="auth")
    run_until_done(layout, "C")
    t = tasks.load(layout, "C")
    assert t.status == TaskStatus.IN_PROGRESS and t.delivery.digest is None    # unavailable is not a failed delivery
    recs = jobs.for_task(layout, "C")
    assert [r["phase"] for r in recs] == ["DONE", "PREPARED"] and recs[0]["result"] == "DEFERRED"
    assert float(recs[1].get("deferred_until") or 0) > time.time() + 60        # continuation waits for the recheck
    with pytest.raises(CapacityDeferred):
        capacity.require(layout, "claude")


def test_limit_requeues_instead_of_failing(layout):
    ctask(layout, mode="limit")
    run_until_done(layout, "C")
    t = tasks.load(layout, "C")
    assert t.status == TaskStatus.IN_PROGRESS and t.delivery.digest is None   # a limit is not a failed delivery
    recs = jobs.for_task(layout, "C")
    assert [r["phase"] for r in recs] == ["DONE", "PREPARED"] and recs[0]["result"] == "DEFERRED"
    assert float(recs[1]["deferred_until"]) > time.time() + 60             # continuation waits for the window
    with pytest.raises(CapacityDeferred):
        capacity.require(layout, "claude")
    w = capacity.windows(layout)["claude"]["windows"]
    assert any(x["name"] == "five_hour" for x in w)                        # flat rate_limit_info shape ingested


def test_review_verdict_and_login_prose(layout):
    ctask(layout, mode="review")
    def fn(doc): doc["job"]["result_kind"] = "review"
    tasks._update(layout, "C", fn)
    run_until_done(layout, "C")
    t = tasks.load(layout, "C")
    rec = jobs.for_task(layout, "C")[0]          # [0]: a PARTIAL agent run is retried since 1.6.0
    assert rec["result"] == "PARTIAL" and t.status != TaskStatus.COMPLETE      # REVISE never completes; /login prose ignored
    assert "login" not in (t.delivery.verification.detail or "")


def test_permission_denials_are_visible_not_fatal(layout):
    ctask(layout, mode="denied")
    run_until_done(layout, "C")
    t = tasks.load(layout, "C")
    assert t.status == TaskStatus.COMPLETE and "denial" in (t.result or "")
    assert json.loads((layout.runs / "C" / "C.a1.s1" / "result.json").read_text())["permission_denials"]


def test_registry_has_both_cli_adapters():
    import supervisor.adapters as a
    assert {"claude_cli", "codex_cli"} <= set(a.REGISTRY)


def test_env_scrubbed(layout, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x"); monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "y"); monkeypatch.setenv("CLAUDECODE", "1")
    ctask(layout)
    env = REGISTRY["claude_cli"].env(REGISTRY["claude_cli"].prepare(layout, tasks.load(layout, "C"), "C.a1"))
    assert not ({"OPENAI_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE", "ANTHROPIC_API_KEY"} & set(env))


def test_gated_engine_is_not_dispatched_until_reset(layout):
    ctask(layout, mode="limit")
    run_until_done(layout, "C")
    ctask(layout, tid="D", mode="ok")
    sup = Supervisor(layout, sleep_s=0)
    sup.once()
    assert jobs.for_task(layout, "D") == []                     # gated: nothing dispatched, no attempt consumed
    capacity.owner_reset(layout, "claude", "test reset")        # releases the parked continuation too
    os.environ["FAKE_CLAUDE_MODE"] = "ok"
    run_until_done(layout, "D")
    run_until_done(layout, "C")
    assert tasks.load(layout, "C").status == TaskStatus.COMPLETE   # continuation attempt a2 completed the task
    assert tasks.load(layout, "D").status == TaskStatus.COMPLETE


def test_continuations_are_capped(layout):
    ctask(layout, mode="limit")
    import supervisor.jobs as J
    for _ in range(Supervisor.MAX_CONTINUATIONS + 1):
        run_until_done(layout, "C")
        for r in jobs.for_task(layout, "C"):
            if r["phase"] == "PREPARED":
                J.set_phase(layout, r["attempt_id"], "PREPARED", deferred_until=0)
        capacity.owner_reset(layout, "claude", "again")
    assert tasks.load(layout, "C").status == TaskStatus.BLOCKED
    assert len(jobs.for_task(layout, "C")) == Supervisor.MAX_CONTINUATIONS + 1


def test_crashed_requeue_is_repaired(layout):
    ctask(layout, mode="limit")
    run_until_done(layout, "C")
    import supervisor.jobs as J
    recs = jobs.for_task(layout, "C")
    (layout.jobs / f"{recs[1]['attempt_id']}.json").unlink()      # simulate: continuation never written
    J.set_phase(layout, recs[0]["attempt_id"], "DONE", continued=False)
    Supervisor(layout, sleep_s=0).reconcile()
    recs = jobs.for_task(layout, "C")
    assert len(recs) == 2 and recs[1]["phase"] == "PREPARED" and recs[0]["continued"] is True


def test_max_turns_is_failure_not_limit(layout, tmp_path):
    ad = REGISTRY["claude_cli"]
    ctask(layout)
    spec = ad.prepare(layout, tasks.load(layout, "C"), "C.a1")
    rd = __import__("pathlib").Path(spec["run_dir"])
    (rd / "stdout.jsonl").write_text(json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True,
                                                 "result": "Reached max turns; limit resets in 2h", "session_id": "s"}) + "\n")
    r = ad.parse_result(spec, {})
    assert r.status == "FAILED" and "max turns" in r.error


def test_followup_quotes_the_contract_error_so_the_model_fixes_only_that(layout):
    ctask(layout, mode="nojson")
    run_until_done(layout, "C")
    run_dir = layout.runs / "C" / "C.a1.s1"
    ask = (run_dir / "followup_prompt.md").read_text(encoding="utf-8")
    assert "The supervisor could not accept it:" in ask and "keep your verdict and findings" in ask


def test_followup_tells_a_still_waiting_worker_nothing_will_notify_it(layout):
    """A turn that ends waiting for a background notification never gets one here, so the one resume it is given
    has to say so plainly and ask for the state as it actually stands, not just repeat the schema complaint."""
    ctask(layout, mode="nojson")
    run_until_done(layout, "C")
    run_dir = layout.runs / "C" / "C.a1.s1"
    ask = (run_dir / "followup_prompt.md").read_text(encoding="utf-8")
    assert "No notification will ever arrive" in ask
    assert "state as it stands now" in ask


def _invented_delivery(n):
    return {"kind": "delivery", "schema_version": 1, "status": "COMPLETE", "artifacts": [f"out/piece-{n}.txt"],
            "notes": f"invented delivery number {n} of an invented sequence"}


def _invented_result_event(text, is_error=False, session="made-up-session"):
    return {"type": "result", "subtype": "success", "is_error": is_error, "result": text, "session_id": session,
            "duration_ms": 7, "modelUsage": {}, "permission_denials": []}


def test_a_stale_reply_with_no_json_does_not_discard_an_earlier_complete_result(layout):
    """Invented fixture, same shape as a long session that answers several separate turns, each ending with its
    own complete result, before one last turn (a reply to a stale background notification) ends with none: the
    attempt reads as whichever complete result the session gave last, not as a failure. Never a copy of any real
    transcript — every string here (session id, notes, artifact names) is made up for this test alone."""
    ad = REGISTRY["claude_cli"]
    ctask(layout, mode="stale")   # a fruitless follow-up too, same as the real shape this fixture invents
    spec = ad.prepare(layout, tasks.load(layout, "C"), "C.a1")
    rd = __import__("pathlib").Path(spec["run_dir"])
    events = [{"type": "system", "subtype": "init", "session_id": "made-up-session"}]
    for n in range(3):
        events.append({"type": "assistant", "message": {"content": [{"type": "text", "text": f"turn {n}"}]}})
        text = f"Working on part {n}.\n\n```json\n" + json.dumps(_invented_delivery(n)) + "\n```"
        events.append(_invented_result_event(text))
        events.append({"type": "system", "subtype": "background_tasks_changed"})
    events.append({"type": "assistant", "message": {"content": [{"type": "text", "text": "noticed a stale ping"}]}})
    events.append(_invented_result_event("Just acknowledging a background notification; nothing else to add."))
    (rd / "stdout.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    r = ad.parse_result(spec, {})
    assert r.status == "COMPLETE" and r.notes == "invented delivery number 2 of an invented sequence"


def test_a_lone_result_with_no_json_still_fails_after_a_fruitless_followup(layout):
    """The one-result-event case the fix must not touch: nothing earlier to fall back to, so the session still
    gets its one follow-up, and a follow-up that also comes back with no JSON (the `stale` fake mode: a reply to
    a stale notification both times) still fails with the same message as before this fix."""
    ctask(layout, mode="stale")
    run_until_done(layout, "C")
    run_dir = layout.runs / "C" / "C.a1.s1"
    assert (run_dir / "followup_stdout.jsonl").exists()
    recs = jobs.for_task(layout, "C")
    assert recs[0]["result"] == "FAILED"
    t = tasks.load(layout, "C")
    assert "no structured result after follow-up" in (t.delivery.verification.detail or "")
