"""The three surfaces that decide things (ruling 3d of the project's own authority record, restated in neutral
terms): `state/plans/`, the pending half of `state/commands/` and `state/gates.yaml` are pruned from the repo-wide
scan because `state/` is rewritten every turn -- right in general, wrong for these three, the only places this
release lets an attempt move the thing that decides what else may run. `authority_surfaces_snapshot`/
`authority_surface_violations` are the small, named manifest and the log-presence check that watches them: a
change with nothing in `state/log.jsonl` to explain it is a violation naming the file; a change an applied or
queued command's own log line explains is not, whatever actually produced it."""
from __future__ import annotations

import yaml

from supervisor import commands, plans, store, verify as verify_mod
from tests.conftest import make_task


def _propose_class_a(layout, plan_id="T1.d1"):
    make_task(layout, "T0", status="NOT_STARTED", owned_paths=["x"])
    make_task(layout, "T1", status="BLOCKED", deps=["T0"], owned_paths=["x"])
    doc = {"plan_schema": 1, "id": plan_id, "subject": {"task": "T1"}, "reason": "repair this task",
          "expected_rev": {"T1": 1},
          "operations": [{"op": "remove_dependency", "task": "T1", "depends_on": ["T0"]},
                         {"op": "resume", "task": "T1", "as": "ready"}]}
    plans.propose(layout, doc, by="diagnosis")
    return plan_id


def test_snapshot_covers_exactly_the_three_surfaces(layout):
    _propose_class_a(layout)
    commands.submit(layout, "task.note", {"task_id": "T1", "note": "x"}, actor="owner")
    snap = verify_mod.authority_surfaces_snapshot(layout)
    assert "state/plans/T1.d1.yaml" in snap
    assert any(k.startswith("state/commands/") and k.endswith(".json") for k in snap)
    assert "state/gates.yaml" in snap
    assert not any(k.startswith("state/commands/applied/") for k in snap)


def test_a_plan_document_changed_with_no_log_record_is_a_violation(layout):
    _propose_class_a(layout)
    since = verify_mod.log_offset(layout)
    before = verify_mod.authority_surfaces_snapshot(layout)
    store.update(plans.path_for(layout, "T1.d1"), lambda d: {**d, "status": "applied", "reviewer": []})
    violations = verify_mod.authority_surface_violations(layout, before, since)
    assert violations == ["state/plans/T1.d1.yaml"]


def test_a_plan_applied_through_the_applier_is_explained_by_its_own_log_line(layout):
    plan_id = _propose_class_a(layout)
    since = verify_mod.log_offset(layout)
    before = verify_mod.authority_surfaces_snapshot(layout)
    plans.apply(layout, plan_id)
    assert verify_mod.authority_surface_violations(layout, before, since) == []


def test_a_direct_gates_yaml_edit_with_no_log_record_is_a_violation(layout):
    since = verify_mod.log_offset(layout)
    before = verify_mod.authority_surfaces_snapshot(layout)
    data = yaml.safe_load(layout.gates.read_text(encoding="utf-8"))
    data["gates"]["G0"]["status"] = "PASSED"
    layout.gates.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert verify_mod.authority_surface_violations(layout, before, since) == ["state/gates.yaml"]


def test_a_gate_set_through_the_command_queue_during_an_attempt_does_not_fail_it(layout):
    """The review's own named scenario: a gate set through the queue while an attempt is in flight must not be
    read as the attempt's own forgery. Mirrors what tools/phase_handover.py does -- queue gate.set, let the
    loop's own apply_all() run it -- never a direct write to state/gates.yaml."""
    since = verify_mod.log_offset(layout)
    before = verify_mod.authority_surfaces_snapshot(layout)
    commands.submit(layout, "gate.set", {"gate_id": "G0", "status": "PASSED", "evidence": []}, actor="owner")
    [outcome] = commands.apply_all(layout)
    assert outcome["ok"] is True, outcome.get("error")
    assert verify_mod.authority_surface_violations(layout, before, since) == []


def test_a_pending_command_file_dropped_directly_with_no_queue_record_is_a_violation(layout):
    since = verify_mod.log_offset(layout)
    before = verify_mod.authority_surfaces_snapshot(layout)
    layout.commands.mkdir(parents=True, exist_ok=True)
    (layout.commands / "forged.json").write_text('{"id": "forged", "kind": "task.note", "payload": {}}',
                                                 encoding="utf-8")
    assert verify_mod.authority_surface_violations(layout, before, since) == ["state/commands/forged.json"]


def test_a_command_queued_through_commands_submit_is_explained(layout):
    make_task(layout, "T1", status="BLOCKED")
    since = verify_mod.log_offset(layout)
    before = verify_mod.authority_surfaces_snapshot(layout)
    commands.submit(layout, "task.note", {"task_id": "T1", "note": "x"}, actor="owner")
    assert verify_mod.authority_surface_violations(layout, before, since) == []
