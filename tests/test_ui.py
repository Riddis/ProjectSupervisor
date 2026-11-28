"""Control Center tests: FastAPI TestClient against the fixture state store.

httpx2/Starlette (this environment's versions) send Host: testserver by default, which our Host/Origin check must
reject just like any other spoofed host, so every client here is built with base_url="http://127.0.0.1" to match
what a real loopback browser would send.
"""
from __future__ import annotations

import hashlib
import re

import pytest
from fastapi.testclient import TestClient

from supervisor import commands, store
from supervisor import jobs as jobs_mod
from supervisor.locks import FileLock
from supervisor.ui.app import create_app
from supervisor.ui.auth import CSRF_COOKIE
from tests.conftest import make_task

CSRF = "test-csrf-value"


@pytest.fixture
def app(layout):
    return create_app(layout)


@pytest.fixture
def client(app):
    return TestClient(app, base_url="http://127.0.0.1")


@pytest.fixture
def auth_client(layout, client):
    client.cookies.set(CSRF_COOKIE, CSRF)
    return client


def post(client, url, **data):
    return client.post(url, data={"csrf_token": CSRF, **data}, follow_redirects=False)


# --------------------------------------------------------------------- auth


def test_local_access_needs_no_login(layout, client):
    r = client.get("/overview")
    assert r.status_code == 200
    assert client.cookies.get(CSRF_COOKIE)
    assert not (layout.runtime / "ui_token").exists()
    assert 'name="csrf_token" value="' + client.cookies.get(CSRF_COOKIE) in r.text
    assert 'aria-current="page"' in r.text


def test_page_and_styles_cannot_reuse_a_stale_cached_response(client, monkeypatch, tmp_path):
    from supervisor.ui import assets

    css_file = tmp_path / "style.css"
    css_file.write_bytes(b".metric-body { display: block; }")
    monkeypatch.setattr(assets, "STYLESHEET_PATH", css_file)

    page = client.get("/overview")
    assert page.headers["cache-control"] == "no-store"
    style_url = re.search(r'<link rel="stylesheet" href="([^"]+)"', page.text)[1]
    assert hashlib.sha256(css_file.read_bytes()).hexdigest()[:16] in style_url
    style = client.get(style_url, headers={"If-Modified-Since": "Wed, 21 Oct 2099 07:28:00 GMT",
                                          "If-None-Match": '"previous-stylesheet"'})
    assert style.status_code == 200
    assert style.content == css_file.read_bytes()
    assert style.headers["cache-control"] == "no-store"

    # Simulate another edit within the same second and with the same file size.
    css_file.write_bytes(b".metric-body { display: grid;  }")
    next_page = client.get("/overview")
    next_url = re.search(r'<link rel="stylesheet" href="([^"]+)"', next_page.text)[1]
    assert next_url != style_url
    assert client.get(next_url).content == css_file.read_bytes()
    assert client.get(style_url).status_code == 404


def test_bad_host_rejected(client):
    assert client.get("/overview", headers={"Host": "evil.example.com"}).status_code == 400


@pytest.mark.parametrize("method", ["get", "post"])
def test_old_login_redirects_without_credentials(client, method):
    r = getattr(client, method)("/login", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/overview"


def test_first_visit_form_can_submit(layout, client):
    make_task(layout, "T0-01")
    client.get("/tasks/T0-01")
    r = client.post("/tasks/T0-01/priority", data={"csrf_token": client.cookies.get(CSRF_COOKIE), "priority": 3}, follow_redirects=False)
    assert r.status_code == 303
    from supervisor import tasks
    assert tasks.load(layout, "T0-01").priority == 3


def test_foreign_origin_rejected(client):
    r = client.post("/overview/pause", headers={"Origin": "https://evil.example.com"})
    assert r.status_code == 400


def test_post_without_csrf_cookie_rejected(auth_client):
    r = auth_client.post("/tasks/T0-01/note", data={"note": "x", "csrf_token": "something-else"})
    assert r.status_code == 403


# ------------------------------------------------------------- every panel


@pytest.mark.parametrize("path", ["/overview", "/roadmap", "/tasks", "/agents", "/chat", "/log", "/owner-tasks", "/settings"])
def test_panel_renders_against_fixture_state(auth_client, path):
    r = auth_client.get(path)
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]


def test_overview_resolves_busy_attempt_and_renders_real_gates(layout, auth_client):
    from supervisor import runtime
    from supervisor.ui.routes.overview import overview_context

    make_task(layout, "T0-05")
    jobs_mod.prepare(layout, "T0-05", "T0-05.a1", "process", {})
    jobs_mod.set_phase(layout, "T0-05.a1", "SUBMITTED", submitted="now")
    runtime.write(layout, busy="T0-05.a1", started="unavailable")
    context = overview_context(layout)
    assert context["busy_task"].id == "T0-05"
    assert context["uptime_seconds"] is None
    assert context["gates"][0]["id"] == "G0"
    assert context["gates"][0]["status"] == "OPEN"
    response = auth_client.get("/overview")
    assert response.status_code == 200
    assert 'class="gate-open"' in response.text


def test_overview_keeps_passed_gates_and_counts_the_current_phase_only(layout, auth_client):
    from supervisor import gates as gates_mod
    from supervisor.ui.routes.overview import overview_context

    make_task(layout, "T0-01", status="COMPLETE")
    make_task(layout, "T1-01", phase=1, status="COMPLETE")
    make_task(layout, "T1-02", phase=1)
    gates_mod.set_status(layout, "G0", "PASSED", ["docs/report.md"], actor="owner-ui")
    context = overview_context(layout)
    assert context["phase"] == 1
    assert [g["id"] for g in context["gates"]] == ["G0", "G6"]
    assert (context["phase_done_count"], context["phase_task_count"]) == (1, 2)
    text = auth_client.get("/overview").text
    assert 'class="gate-passed"' in text
    assert "Phase 1 tasks completed" in text and 'href="/tasks?phase=1"' in text


def test_a_cancelled_task_neither_holds_the_phase_nor_counts_as_unfinished(layout, auth_client):
    from supervisor import render
    from supervisor import tasks as tasks_mod
    from supervisor.ui.routes.overview import overview_context

    make_task(layout, "T0-01", status="COMPLETE")
    make_task(layout, "T0-02", status="CANCELLED")          # a cut leftover in an earlier phase
    make_task(layout, "T1-01", phase=1, status="COMPLETE")
    make_task(layout, "T1-02", phase=1, status="CANCELLED")
    make_task(layout, "T1-03", phase=1)
    context = overview_context(layout)
    assert context["phase"] == 1
    assert (context["phase_done_count"], context["phase_task_count"]) == (1, 2)
    line = next(ln for ln in render.state_lines(layout) if "**Tasks:**" in ln)
    assert line.startswith("- **Tasks:** 2/3 complete (2 cancelled) ·")
    assert render.phase_and_gates_passed(layout, tasks_mod.load_all(layout))[0] == 1
    tasks_mod.set_status(layout, "T1-03", "CANCELLED", actor="owner", note="cut", force=True)
    assert overview_context(layout)["phase"] == 1               # every task closed: the last phase that had tasks


def test_overview_lists_tasks_the_in_flight_ones_unblock(layout, auth_client):
    from supervisor.ui.routes.overview import overview_context

    make_task(layout, "T0-01", status="COMPLETE")
    make_task(layout, "T0-02", deps=["T0-01"], status="IN_PROGRESS")
    make_task(layout, "T0-03", deps=["T0-02"])
    make_task(layout, "T0-04", deps=["T0-01", "T0-02"])
    make_task(layout, "T0-05", deps=["T0-02", "T0-06"])       # T0-06 has not started: not unblocked by T0-02 alone
    make_task(layout, "T0-06")
    context = overview_context(layout)
    assert [(r["task"].id, r["after"]) for r in context["unblocked_next"]] == [("T0-03", ["T0-02"]),
                                                                              ("T0-04", ["T0-02"])]
    assert [t.id for t in context["eligible"]] == ["T0-06"]
    text = auth_client.get("/overview").text
    assert "After T0-02" in text and "No tasks ready to dispatch" not in text


def test_task_list_filters_by_phase(layout, auth_client):
    make_task(layout, "T0-01")
    make_task(layout, "T1-01", phase=1)
    text = auth_client.get("/tasks?phase=1").text
    assert 'href="/tasks/T1-01"' in text and 'href="/tasks/T0-01"' not in text


def test_task_detail_renders_a_fixture_task_with_attempts(layout, auth_client):
    make_task(layout, "T0-01")

    def fn(doc):
        doc.setdefault("attempts", []).append({"id": "T0-01.a1", "resource": "claude_cli",
                                               "at": "2026-01-01T00:00:00+00:00", "note": "dispatch", "outcome": "ok"})
    from supervisor import tasks as tasks_mod
    tasks_mod._update(layout, "T0-01", fn)

    r = auth_client.get("/tasks/T0-01")
    assert r.status_code == 200
    assert "T0-01.a1" in r.text
    assert "claude_cli" in r.text


def test_task_detail_greys_out_actions_the_status_refuses(layout, auth_client):
    """R-18: the page must not offer Hold/Cancel/Re-queue where the command itself would refuse them."""
    from supervisor import tasks as tasks_mod
    make_task(layout, "T0-03")
    tasks_mod.set_status(layout, "T0-03", "COMPLETE", actor="owner", note="done", force=True)

    text = auth_client.get("/tasks/T0-03").text

    hold_button = re.search(r'<button type="submit"[^>]*>Hold</button>', text).group()
    cancel_button = re.search(r'<button type="submit"[^>]*>Cancel</button>', text).group()
    requeue_button = re.search(r'<button type="submit"[^>]*>Re-queue</button>', text).group()
    assert "disabled" in hold_button and "disabled" in cancel_button and "disabled" in requeue_button

    make_task(layout, "T0-04")
    tasks_mod.set_status(layout, "T0-04", "IN_PROGRESS")
    tasks_mod.set_status(layout, "T0-04", "FAILED")
    text2 = auth_client.get("/tasks/T0-04").text
    hold_button2 = re.search(r'<button type="submit"[^>]*>Hold</button>', text2).group()
    assert "disabled" not in hold_button2       # Hold is legal from FAILED (R-18)


def test_no_route_accepts_a_filesystem_path_from_the_client(layout, auth_client):
    # path traversal through the one route that takes an opaque "key" must not resolve outside the cache dir
    r = auth_client.get("/thumb/" + "..%2F..%2F..%2Fetc%2Fpasswd")
    assert r.status_code in (404, 400)
    r2 = auth_client.get("/thumb/does-not-exist.jpg")
    assert r2.status_code == 404
    # the open-run-dir action takes only an attempt id, never a path
    make_task(layout, "T0-02")
    r3 = post(auth_client, "/tasks/T0-02/attempts/not-a-real-attempt/open-run-dir")
    assert r3.status_code == 404


# --------------------------------------------------------------- commands / pending


def test_action_while_loop_runs_is_pending_until_applied(layout, auth_client):
    make_task(layout, "T0-03")
    with FileLock(layout.lock, owner="fake supervisor"):
        r = post(auth_client, "/tasks/T0-03/priority", priority="5")
        assert r.status_code == 303
        assert "flash=pending" in r.headers["location"]
        pending_files = list(layout.commands.glob("*.json"))
        assert len(pending_files) == 1
    # not applied yet (lock was held)
    from supervisor import tasks as tasks_mod
    assert tasks_mod.load(layout, "T0-03").priority == 0
    # now apply it the way the loop would
    commands.apply_all(layout)
    assert tasks_mod.load(layout, "T0-03").priority == 5


def test_action_applies_immediately_when_no_loop_holds_the_lock(layout, auth_client):
    make_task(layout, "T0-04")
    r = post(auth_client, "/tasks/T0-04/priority", priority="7")
    assert r.status_code == 303
    assert "flash=applied" in r.headers["location"]
    from supervisor import tasks as tasks_mod
    assert tasks_mod.load(layout, "T0-04").priority == 7


def test_pause_button_results_in_supervisor_pause_within_one_loop_iteration(layout, auth_client):
    from supervisor.loop import Supervisor
    sup = Supervisor(layout, sleep_s=0)
    sup._lock = FileLock(layout.lock, owner="test supervisor").acquire()
    try:
        assert sup.once() == "RUN"
        r = post(auth_client, "/overview/pause")
        assert r.status_code == 303
        decision = sup.once()
        assert decision == "PAUSE"
        from supervisor import runtime
        assert runtime.read(layout)["status"] == "PAUSED"
    finally:
        sup._lock.release()


def test_shutdown_button_drains_a_live_supervisor_and_offers_cancel(layout, auth_client, monkeypatch):
    """Shut down PC when idle" sits in the control row; with a live supervisor it arms a drain, the row
    then shows "Cancel shutdown", and cancelling resumes the loop."""
    from supervisor import runtime, shutdown as shutdown_mod
    from supervisor.loop import Supervisor
    calls = []
    monkeypatch.setattr(shutdown_mod, "run_command", lambda argv: (calls.append(argv), (0, ""))[1])
    page = auth_client.get("/overview").text
    assert 'action="/overview/shutdown"' in page and "Shut down PC when idle" in page
    sup = Supervisor(layout, sleep_s=0)
    sup._lock = FileLock(layout.lock, owner="test supervisor").acquire()
    try:
        assert sup.once() == "RUN"
        r = post(auth_client, "/overview/shutdown")
        assert r.status_code == 303 and "flash=pending" in r.headers["location"]      # queued for the running loop
        assert sup.once() == "STOP"                                   # nothing was running: drain completes at once
        rt = runtime.read(layout)
        assert rt["shutdown_issued"] is True and calls[0] == shutdown_mod.shutdown_argv()
    finally:
        sup._lock.release()
    page = auth_client.get("/overview").text
    assert "Cancel shutdown" in page and 'action="/overview/shutdown-cancel"' in page and "PC shutting down" in page
    r = post(auth_client, "/overview/shutdown-cancel")
    assert r.status_code == 303 and "flash=applied" in r.headers["location"]
    assert runtime.read(layout)["shutdown_issued"] is False and calls[-1] == shutdown_mod.cancel_argv()
    assert "Shut down PC when idle" in auth_client.get("/overview").text


def test_shutdown_button_with_running_work_shows_the_drain_state(layout, auth_client, monkeypatch):
    from supervisor import runtime, shutdown as shutdown_mod
    monkeypatch.setattr(shutdown_mod, "run_command", lambda argv: (0, ""))
    runtime.heartbeat(layout, "RUNNING")
    jobs_mod.write(layout, {"attempt_id": "T.a1", "task_id": "T", "adapter": "claude_cli", "phase": "RUNNING",
                            "spec": {"kind": "delivery"}, "handle": {}, "created": "2026-01-01T00:00:00+00:00"})
    r = post(auth_client, "/overview/shutdown")
    assert r.status_code == 303
    assert runtime.read(layout)["decision"] == "DRAIN" and runtime.read(layout)["shutdown_on_drain"] is True
    runtime.heartbeat(layout, "DRAINING")
    page = auth_client.get("/overview").text
    assert "Draining" in page and "1 job running" in page and "PC shuts down when they finish" in page
    assert "Cancel shutdown" in page
    r = post(auth_client, "/overview/shutdown-cancel")
    assert r.status_code == 303 and runtime.read(layout)["decision"] == "RUN"


def test_shutdown_button_with_the_supervisor_offline_powers_off_after_the_grace_period(layout, auth_client, monkeypatch):
    from supervisor import runtime, shutdown as shutdown_mod
    calls = []
    monkeypatch.setattr(shutdown_mod, "run_command", lambda argv: (calls.append(argv), (0, ""))[1])
    r = post(auth_client, "/overview/shutdown")
    assert r.status_code == 303 and "flash=applied" in r.headers["location"]
    assert calls == [shutdown_mod.shutdown_argv()] and runtime.read(layout)["shutdown_issued"] is True


def _buttons(page: str) -> dict[str, bool]:
    """{action: enabled} for the Supervisor card's control row."""
    out = {}
    for m in re.finditer(r'<button type="submit" id="ctl-([a-z-]+)"[^>]*>', page):
        out[m.group(1)] = " disabled" not in m.group(0)
    return out


def test_control_row_highlights_nothing_and_disables_what_does_not_apply(layout, auth_client):
    """No button is lit as a "suggested action" (that read as the current state); each is enabled only when it
    applies, and a pending decision already counts."""
    from supervisor import runtime
    page = auth_client.get("/overview").text
    assert _buttons(page) == {"start": True, "pause": False, "resume": False, "stop": False, "reload": False,
                              "doctor": True, "shutdown": True}
    runtime.heartbeat(layout, "RUNNING")
    page = auth_client.get("/overview").text
    assert _buttons(page) == {"start": False, "pause": True, "resume": False, "stop": True, "reload": True,
                              "doctor": True, "shutdown": True}
    assert 'class="primary"' not in page.split('id="supervisor-live"')[1].split('id="ctrl-result"')[0]
    runtime.set_decision(layout, "PAUSE")                       # clicked, not yet applied by the loop
    page = auth_client.get("/overview").text
    assert _buttons(page)["pause"] is False and _buttons(page)["resume"] is True and "Paused." in page
    runtime.heartbeat(layout, "PAUSED")
    assert _buttons(auth_client.get("/overview").text)["resume"] is True


def test_supervisor_uptime_is_labelled_and_not_beside_the_task(layout, auth_client):
    from supervisor import runtime
    runtime.heartbeat(layout, "RUNNING", started="2026-01-01T00:00:00+00:00")
    card = auth_client.get("/overview").text.split('id="supervisor-live"')[1].split('id="ctrl-result"')[0]
    assert "Supervisor uptime" in card and "Running since" in card and "Current task" not in card


def test_now_running_lists_every_open_job_with_what_it_is_doing(layout, auth_client):
    from supervisor import runtime
    from supervisor import tasks as tasks_mod
    from supervisor.ui.routes.overview import now_running
    make_task(layout, "T0-07")
    make_task(layout, "T0-08")
    tasks_mod._update(layout, "T0-07", lambda d: d.update(title="Benchmark A"))
    runtime.heartbeat(layout, "RUNNING")
    jobs_mod.write(layout, {"attempt_id": "T0-07.a4", "task_id": "T0-07", "adapter": "claude_cli", "phase": "RUNNING",
                            "spec": {"kind": "delivery", "role": "image_engineer", "model": "sonnet", "effort": "high",
                                     "timeout_s": 3600}, "attempt": 4, "kind": "delivery", "seq": 1,
                            "handle": {"started": "2026-01-01T00:00:00+00:00"}, "created": "2026-01-01T00:00:00+00:00"})
    jobs_mod.write(layout, {"attempt_id": "T0-07.a5", "task_id": "T0-07", "adapter": "codex_cli", "phase": "SUBMITTED",
                            "review_role": "code_review", "spec": {"kind": "review"}, "handle": {},
                            "attempt": 4, "kind": "review", "seq": 1, "parent": "T0-07.a4",
                            "created": "2026-01-01T00:00:00+00:00"})
    jobs_mod.write(layout, {"attempt_id": "T0-08.a1", "task_id": "T0-08", "adapter": "human", "phase": "SUBMITTED",
                            "spec": {}, "handle": {}, "created": "2026-01-01T00:00:00+00:00"})
    tasks = tasks_mod.load_all(layout)
    rows = now_running(jobs_mod.open_records(layout), tasks, now=1767225600 + 600)   # 10 min after start
    assert [(r["attempt_id"], r["activity"], r["state"]) for r in rows] == [
        ("T0-07.a4", "Working", "running"), ("T0-07.a5", "Reviewing", "starting")]
    assert rows[0]["elapsed_s"] == 600 and rows[0]["timeout_s"] == 3600 and rows[0]["attempt"] == 4
    assert rows[0]["role"] == "image_engineer" and rows[1]["role"] == "code_review"
    page = auth_client.get("/overview").text
    assert 'id="now-running"' in page and "Benchmark A" in page and 'href="/agents/T0-07.a4"' in page
    assert "1 waiting for you" in page                           # the human job is not listed as running


def test_overview_live_fragment_refreshes_now_running_and_the_supervisor_card(layout, auth_client):
    r = auth_client.get("/overview/live")
    assert r.status_code == 200
    assert r.text.count('id="now-running"') == 1 and 'hx-trigger="every 5s' in r.text
    assert 'id="supervisor-live" hx-swap-oob="true"' in r.text
    assert 'id="overview-metrics" class="metric-grid" hx-swap-oob="true"' in r.text   # the metric cards follow too
    assert 'id="ctrl-result"' not in r.text                   # action results survive a refresh
    assert 'hx-swap-oob' not in auth_client.get("/overview").text


# --------------------------------------------------------------------- agents


def test_agents_list_and_terminate(layout, auth_client):
    make_task(layout, "T0-05")
    jobs_mod.prepare(layout, "T0-05", "T0-05.a1", "process", {"run_dir": str(layout.runs / "T0-05" / "T0-05.a1")})
    jobs_mod.set_phase(layout, "T0-05.a1", "SUBMITTED", handle={"pid": 999999, "create_time": 0}, submitted="now")
    r = auth_client.get("/agents")
    assert r.status_code == 200
    assert "T0-05.a1" in r.text
    r2 = post(auth_client, "/agents/T0-05.a1/terminate")
    assert r2.status_code == 303
    assert jobs_mod.read(layout, "T0-05.a1")["phase"] == "FAILED"


def test_agent_stream_delivers_appended_lines(layout, auth_client):
    """The route serves an open-ended SSE stream, which the Starlette TestClient (1.x) buffers to completion, so the
    route is checked for wiring only and the tail itself is driven directly: a line appended after the stream started
    must arrive, and a disconnect must end the generator."""
    import asyncio

    run_dir = layout.runs / "T0-06" / "T0-06.a1"
    run_dir.mkdir(parents=True, exist_ok=True)
    stdout = run_dir / "stdout.jsonl"
    stdout.write_text("")
    jobs_mod.prepare(layout, "T0-06", "T0-06.a1", "process", {"run_dir": str(run_dir)})
    jobs_mod.set_phase(layout, "T0-06.a1", "DONE", result="COMPLETE", finished="now")

    from supervisor.ui.sse import tail_file

    class FakeRequest:
        def __init__(self):
            self.polls = 0

        async def is_disconnected(self):
            self.polls += 1
            return self.polls > 20

    async def drive():
        frames = []
        req = FakeRequest()
        async for frame in tail_file(req, stdout, poll_s=0.01, from_end=True):
            frames.append(frame)
            if frame.startswith("event: ready"):
                stdout.write_text('{"type": "assistant", "text": "hello"}\n')
            if "hello" in frame:
                break
        return frames

    frames = asyncio.run(drive())
    assert frames[0].startswith("event: ready")
    assert any("hello" in f for f in frames)

    async def disconnects():
        req = FakeRequest()
        req.polls = 100                                      # already gone: the tail must return, not spin
        return [f async for f in tail_file(req, stdout, poll_s=0.01, from_end=True)]

    assert [f for f in asyncio.run(disconnects()) if not f.startswith("event: ready")] == []

    r = auth_client.get("/agents/T0-06.a1", headers={"HX-Request": "true"})
    assert r.status_code == 200 and "/agents/T0-06.a1/stream" in r.text


# --------------------------------------------------------------------- owner tasks


def test_start_supervisor_targets_this_layout_not_the_real_repo(monkeypatch, layout, auth_client):
    """Never actually spawns a process in the test suite (it would be orphaned once the test ends) — just checks the
    launch is wired to the fixture layout, not whatever SUPERVISOR_ROOT defaults to on this machine."""
    calls = []

    def fake_popen(argv, **kw):
        calls.append((argv, kw))

        class _P:
            pid = 12345
        return _P()

    import subprocess as subprocess_mod
    monkeypatch.setattr(subprocess_mod, "Popen", fake_popen)
    r = post(auth_client, "/overview/start")
    assert r.status_code == 303
    assert len(calls) == 1
    argv, kw = calls[0]
    assert argv[-2:] == ["-m", "supervisor.launcher"]            # the restart-on-reload wrapper, not the bare loop
    assert kw["cwd"] == str(layout.root)
    assert kw["env"]["SUPERVISOR_ROOT"] == str(layout.root)


def test_owner_tasks_done_and_reopen(layout, auth_client):
    layout.owner_tasks.write_text(store.dump({"owner_tasks": [{"id": "OT-01", "title": "x", "status": "open",
                                                               "blocks": [], "priority": "low", "guidance": "g"}]}),
                                  encoding="utf-8")
    r = auth_client.get("/owner-tasks")
    assert "OT-01" in r.text
    r2 = post(auth_client, "/owner-tasks/OT-01/done")
    assert r2.status_code == 303
    from supervisor import owner_tasks as owner_tasks_mod
    rows = owner_tasks_mod.load(layout)
    assert rows[0]["status"] == "done"


# --------------------------------------------------------------------- settings


def test_settings_validated_edit(layout, auth_client, tmp_path):
    config_dir = layout.config
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "routing.yaml").write_text(
        "capacity:\n  claude: {reserve_percent: 3}\n  codex: {reserve_percent: 3}\nlimits: {max_agent_jobs: 1, max_resource_jobs: 1}\nroles: {}\n",
        encoding="utf-8")
    r = auth_client.get("/settings")
    assert r.status_code == 200
    r2 = post(auth_client, "/settings/routing", field="limits.max_agent_jobs", value="2")
    assert r2.status_code == 303
    from supervisor import settings as settings_mod
    assert settings_mod.view(layout)["limits.max_agent_jobs"] == 2

    r3 = post(auth_client, "/settings/routing", field="limits.max_agent_jobs", value="999")
    assert r3.status_code == 303
    assert "flash=error" in r3.headers["location"]


def test_settings_page_has_a_lane_reset_control(layout, auth_client):
    """`lane.reset` has a CLI verb; this is the Control Center route beside it, for an owner who is not at a
    terminal."""
    config_dir = layout.config
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "routing.yaml").write_text(
        "roles:\n  senior_pm: {adapter: claude_cli, model: opus}\n", encoding="utf-8")
    r = auth_client.get("/settings")
    assert r.status_code == 200
    assert "/settings/lane-reset" in r.text
    assert "claude_cli" in r.text

    r2 = post(auth_client, "/settings/lane-reset", lane="claude_cli")
    assert r2.status_code == 303
    assert "flash=applied" in r2.headers["location"], r2.headers["location"]

    r3 = post(auth_client, "/settings/lane-reset", lane="not-a-real-lane")
    assert r3.status_code == 303
    assert "flash=error" in r3.headers["location"], r3.headers["location"]


# --------------------------------------------------------------------- chat


def test_chat_create_ask_and_convert_round_trip(layout, auth_client):
    r = post(auth_client, "/chat", role="senior_pm")
    assert r.status_code == 303
    from supervisor import conversations as conversations_mod
    [thread] = conversations_mod.list_threads(layout)
    thread_id = thread["id"]

    r2 = auth_client.get(f"/chat/{thread_id}")
    assert r2.status_code == 200 and "senior_pm" in r2.text

    r3 = post(auth_client, f"/chat/{thread_id}/ask", text="why is T0-02 blocked?")
    assert r3.status_code == 303
    turns = conversations_mod.load(layout, thread_id)["turns"]
    assert turns[0]["text"] == "why is T0-02 blocked?" and turns[1]["status"] == "pending"

    conversations_mod._finish_turn(layout, thread_id, 2, "done", "nothing blocks it; dispatch is just pending")
    r4 = auth_client.get(f"/chat/{thread_id}")
    assert "nothing blocks it" in r4.text

    r5 = post(auth_client, f"/chat/{thread_id}/convert", turn="2", into="owner_task", title="Follow up on T0-02")
    assert r5.status_code == 303
    from supervisor import owner_tasks as owner_tasks_mod
    rows = owner_tasks_mod.load(layout)
    assert any(row["title"] == "Follow up on T0-02" for row in rows)


def test_chat_ask_rejects_empty_question(layout, auth_client):
    post(auth_client, "/chat", role="senior_pm")
    from supervisor import conversations as conversations_mod
    [thread] = conversations_mod.list_threads(layout)
    r = post(auth_client, f"/chat/{thread['id']}/ask", text="   ")
    assert r.status_code == 400


def test_chat_unknown_thread_is_404(auth_client):
    r = auth_client.get("/chat/does-not-exist")
    assert r.status_code == 404
