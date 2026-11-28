"""Gates enforce what they declare: owner_ack_required and evidence_required (2026-10-23 review finding). A gate that
declares neither keeps the legacy "PASSED is enough" behaviour so existing state files keep working."""
import pytest
import yaml

from supervisor import commands, gates, tasks
from supervisor.cli import app
from tests.conftest import TEMPLATE, make_task


def _declare(layout, gate_id, **keys):
    data = yaml.safe_load(layout.gates.read_text(encoding="utf-8"))
    data["gates"][gate_id].update(keys)
    layout.gates.write_text(yaml.safe_dump(data), encoding="utf-8")


def _gate(layout, gate_id):
    return gates.load(layout)["gates"][gate_id]


def test_template_gate_declares_owner_ack_and_evidence():
    data = yaml.safe_load((TEMPLATE / "state" / "gates.yaml").read_text(encoding="utf-8"))
    g = data["gates"]["G0"]
    assert g["owner_ack_required"] is True and g["evidence_required"] is True and g["status"] == "OPEN"


def test_legacy_gate_without_requirement_keys_opens_on_passed_alone(layout):
    gates.set_status(layout, "G0", "PASSED", actor="agent")
    assert gates.phase_open(layout, 1) is True


def test_agent_cannot_pass_an_owner_gate(layout):
    _declare(layout, "G0", owner_ack_required=True)
    with pytest.raises(gates.GateError, match="only an owner"):
        gates.set_status(layout, "G0", "PASSED", ["docs/report.md"], actor="agent")
    assert _gate(layout, "G0")["status"] == "OPEN"            # refused up front: nothing written
    assert gates.phase_open(layout, 1) is False


def test_agent_cannot_pass_an_owner_gate_through_the_command_bus(layout):
    _declare(layout, "G0", owner_ack_required=True)
    out = commands.submit_or_apply(layout, "gate.set", {"gate_id": "G0", "status": "PASSED", "evidence": ["x"]}, actor="cli")
    assert out["ok"] is False and "only an owner" in out["error"]
    assert _gate(layout, "G0")["status"] == "OPEN"


def test_owner_pass_with_evidence_opens_the_phase(layout):
    _declare(layout, "G0", owner_ack_required=True, evidence_required=True)
    make_task(layout, "P1", phase=1)
    assert tasks.eligible(layout) == []
    gates.set_status(layout, "G0", "PASSED", ["docs/report.md"], actor="owner-ui")
    g = _gate(layout, "G0")
    assert g["status"] == "PASSED" and g["evidence"] == ["docs/report.md"]
    assert g["owner_ack"]["by"] == "owner-ui"                 # the owner's own pass doubles as the acknowledgement
    assert gates.phase_open(layout, 1) is True
    assert [t.id for t in tasks.eligible(layout)] == ["P1"]


def test_evidence_gate_refuses_passed_without_evidence(layout):
    _declare(layout, "G0", evidence_required=True)
    with pytest.raises(gates.GateError, match="evidence"):
        gates.set_status(layout, "G0", "PASSED", [], actor="owner")
    assert _gate(layout, "G0")["status"] == "OPEN"
    gates.set_status(layout, "G0", "PASSED", ["runs/T1/a1/report.md"], actor="owner")
    assert gates.phase_open(layout, 1) is True


def test_passed_without_owner_ack_is_not_open_when_required(layout):
    """State written behind the library's back (hand edit, old tool): PASSED alone never opens an owner gate."""
    _declare(layout, "G0", owner_ack_required=True, evidence_required=True, status="PASSED", evidence=["x"], owner_ack=None)
    assert gates.phase_open(layout, 1) is False
    assert "owner acknowledgement required" in " ".join(gates.requirements_unmet(_gate(layout, "G0")))
    _declare(layout, "G0", owner_ack={"by": "agent", "at": "now", "note": ""})     # an agent's ack does not count
    assert gates.phase_open(layout, 1) is False
    gates.ack(layout, "G0", actor="owner", note="reviewed")
    assert gates.phase_open(layout, 1) is True


def test_passed_without_evidence_is_not_open_when_required(layout):
    _declare(layout, "G0", evidence_required=True, status="PASSED", evidence=[])
    assert gates.phase_open(layout, 1) is False
    assert gates.gate_open({"status": "PASSED", "evidence_required": True, "evidence": ["x"]}) is True
    assert gates.gate_open({"status": "PASSED"}) is True
    assert gates.gate_open(None) is False


def test_only_an_owner_may_acknowledge(layout):
    with pytest.raises(gates.GateError, match="only an owner"):
        gates.ack(layout, "G0", actor="engineer")
    assert _gate(layout, "G0").get("owner_ack") is None
    gates.ack(layout, "G0", actor="owner-ui", note="ok")
    assert _gate(layout, "G0")["owner_ack"]["by"] == "owner-ui"


def test_failed_and_open_never_need_owner_or_evidence(layout):
    _declare(layout, "G0", owner_ack_required=True, evidence_required=True)
    gates.set_status(layout, "G0", "FAILED", actor="agent")
    assert _gate(layout, "G0")["status"] == "FAILED"
    gates.set_status(layout, "G0", "OPEN", actor="agent")
    assert _gate(layout, "G0")["status"] == "OPEN"
    with pytest.raises(gates.GateError):
        gates.set_status(layout, "G0", "MAYBE", actor="owner")


def test_set_status_refuses_a_gate_id_the_record_does_not_define(layout):
    """Setting an unknown gate used to create it PASSED on the spot, which could open a phase that names it."""
    with pytest.raises(gates.GateError, match="no such gate"):
        gates.set_status(layout, "G9", "PASSED", ["e"], actor="owner")
    assert "G9" not in gates.load(layout)["gates"]
    data = yaml.safe_load(layout.gates.read_text(encoding="utf-8"))
    data["phases"][2] = {"requires": ["G9"]}                   # a required gate nobody defined
    layout.gates.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert gates.phase_open(layout, 2) is False


def test_set_status_warns_but_does_not_refuse_a_missing_evidence_path(layout):
    """Evidence is free text (a URL is legal), so a path that does not resolve under the root is recorded as a
    warning rather than silently accepted or outright refused."""
    real = layout.root / "docs" / "report.md"
    real.parent.mkdir(parents=True, exist_ok=True)
    real.write_text("ok", encoding="utf-8")
    gates.set_status(layout, "G0", "PASSED", ["docs/report.md"], actor="owner")
    assert "evidence_warning" not in _gate(layout, "G0")

    gates.set_status(layout, "G6", "PASSED", ["no/such/file.md", "https://example.invalid/report"], actor="owner")
    g6 = _gate(layout, "G6")
    assert g6["status"] == "PASSED"                             # warned, not refused
    assert "no/such/file.md" in g6["evidence_warning"]
    assert "https://example.invalid/report" not in g6["evidence_warning"]   # a URL is not a path to check


def test_set_status_refuses_to_repass_an_already_passed_gate(layout):
    gates.set_status(layout, "G0", "PASSED", ["e"], actor="owner")
    first = _gate(layout, "G0")
    with pytest.raises(gates.GateError, match="already PASSED"):
        gates.set_status(layout, "G0", "PASSED", ["e2"], actor="owner")
    again = _gate(layout, "G0")
    assert again["passed_at"] == first["passed_at"] and again["passed_by"] == first["passed_by"]
    assert again["evidence"] == first["evidence"]                        # untouched, not just the stamp

    gates.set_status(layout, "G0", "FAILED", actor="owner")              # every other status still moves
    assert _gate(layout, "G0")["status"] == "FAILED"
    gates.set_status(layout, "G0", "PASSED", ["e3"], actor="owner")      # OPEN/FAILED -> PASSED still moves
    assert _gate(layout, "G0")["status"] == "PASSED"


def test_ack_refuses_a_gate_id_the_record_does_not_define(layout):
    """Acknowledging an unknown gate used to create it with no requirement flags at all — the same hole `set_status`
    was closed for, reachable through `ack()` instead."""
    with pytest.raises(gates.GateError, match="no such gate"):
        gates.ack(layout, "G9", actor="owner")
    assert "G9" not in gates.load(layout)["gates"]
    data = yaml.safe_load(layout.gates.read_text(encoding="utf-8"))
    data["phases"][2] = {"requires": ["G9"]}                   # a required gate nobody defined
    layout.gates.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert gates.phase_open(layout, 2) is False


def test_set_status_replay_by_command_id_is_a_no_op_not_a_refusal(layout):
    """A crash between the handler's own write and the record of having applied it replays the same call with the
    same command id. That replay must complete quietly, not be read as a second, genuine pass and refused."""
    gates.set_status(layout, "G0", "PASSED", ["e"], actor="owner", command_id="cmd-1")
    first = _gate(layout, "G0")
    gates.set_status(layout, "G0", "PASSED", ["e"], actor="owner", command_id="cmd-1")      # the replay
    assert _gate(layout, "G0") == first

    with pytest.raises(gates.GateError, match="already PASSED"):      # a different command id is a genuine re-pass
        gates.set_status(layout, "G0", "PASSED", ["e2"], actor="owner", command_id="cmd-2")


def test_gate_set_command_handler_passes_its_own_command_id_through(layout):
    """The command bus's own contract: a handler must be idempotent by `payload["_id"]` because a crash between
    the handler running and the applied-file write replays it. `gate.set` must plumb that id through to
    `set_status` rather than ignoring it and raising on its own replay."""
    payload = {"gate_id": "G0", "status": "PASSED", "evidence": ["e"], "_id": "cmd-1"}
    commands.HANDLERS["gate.set"](layout, payload, "owner")
    first = _gate(layout, "G0")
    commands.HANDLERS["gate.set"](layout, payload, "owner")             # the same command, replayed
    assert _gate(layout, "G0") == first

    other = {"gate_id": "G0", "status": "PASSED", "evidence": ["e2"], "_id": "cmd-2"}
    with pytest.raises(gates.GateError, match="already PASSED"):
        commands.HANDLERS["gate.set"](layout, other, "owner")


def test_cli_gate_set_reports_a_clear_error_for_an_agent_on_an_owner_gate(layout):
    from typer.testing import CliRunner
    _declare(layout, "G0", owner_ack_required=True)
    r = CliRunner().invoke(app, ["gate", "set", "G0", "PASSED", "--evidence", "x"])
    assert r.exit_code != 0 and "only an owner" in r.output
    assert _gate(layout, "G0")["status"] == "OPEN"
    r = CliRunner().invoke(app, ["gate", "set", "G0", "PASSED", "--evidence", "x", "--actor", "owner"])
    assert r.exit_code == 0, r.output
    assert gates.phase_open(layout, 1) is True


def test_owner_passes_an_owner_gate_from_the_roadmap(layout, monkeypatch):
    """The Control Center is an owner actor: the Roadmap's Pass button passes and acknowledges an owner gate in one
    step (with the evidence the gate requires), so no CLI workaround is needed; an evidence gate refuses without any."""
    import yaml
    from fastapi.testclient import TestClient
    from supervisor import gates as gates_mod
    from supervisor.ui.app import create_app
    from supervisor.ui.auth import CSRF_COOKIE
    (layout.state / "gates.yaml").write_text(yaml.safe_dump({
        "phases": {0: {"requires": []}, 1: {"requires": ["G0"]}},
        "gates": {"G0": {"status": "OPEN", "phase": 0, "owner_ack_required": True, "evidence_required": True}}}),
        encoding="utf-8")
    client = TestClient(create_app(layout), base_url="http://127.0.0.1")
    client.cookies.set(CSRF_COOKIE, "t0ken")
    page = client.get("/roadmap")
    assert page.status_code == 200 and "/roadmap/gate/G0/pass" in page.text and "owner gate" in page.text
    r = client.post("/roadmap/gate/G0/pass", data={"csrf_token": "t0ken", "evidence": ""}, follow_redirects=False)
    assert r.status_code == 303 and "flash=error" in r.headers["location"]
    assert not gates_mod.phase_open(layout, 1)
    r = client.post("/roadmap/gate/G0/pass", data={"csrf_token": "t0ken", "evidence": "docs/review.md\n  \nhttps://x/1"}, follow_redirects=False)
    assert r.status_code == 303 and "flash=applied" in r.headers["location"]
    g = gates_mod.load(layout)["gates"]["G0"]
    assert g["status"] == "PASSED" and g["owner_ack"]["by"] == "owner-ui" and len(g["evidence"]) == 2
    assert gates_mod.phase_open(layout, 1)
    page = client.get("/roadmap")
    assert "/roadmap/gate/G0/pass" not in page.text and "acked by owner-ui" in page.text
