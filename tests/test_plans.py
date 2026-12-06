"""supervisor/plans.py — the recovery plan's document model, closed vocabulary and validator. One test per refusal code RF-01..RF-26, each isolated so it produces exactly that code; the three
normalisations; a valid plan; and the structural guarantee behind RF-04. No test here applies a plan — there is
no applier in this module."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from supervisor import plans, store


def codes(refusals):
    return [r["code"] for r in refusals]


def assert_only(refusals, code):
    assert refusals, f"expected a {code} refusal, got none"
    assert all(r["code"] == code for r in refusals), f"expected only {code}, got {codes(refusals)}"


def base_plan(subject="T1", rev=1, ops=()):
    return {"plan_schema": 1, "id": "T1.d1", "subject": {"task": subject}, "reason": "repair this task",
            "expected_rev": {subject: rev}, "operations": [*ops, {"op": "resume", "task": subject, "as": "ready"}]}


# ------------------------------------------------------------------ the envelope, the vocabulary, RF-01/RF-02/RF-26

def test_rf01_unknown_operation(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "reroute", "task": "T1"}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-01")


def test_rf01_unknown_plan_schema(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan()
    doc["plan_schema"] = 2
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-01")


def test_rf26_owner_only_effect_refused_not_rf01(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    for effect in ("apply_plan", "cancel_plan", "cancel_task", "hold", "release_hold", "diagnose_now"):
        doc = base_plan(ops=[{"op": effect, "task": "T1"}])
        _, refusals = plans.validate(doc, layout)
        assert_only(refusals, "RF-26")
        assert "RF-01" not in codes(refusals), f"{effect} must report RF-26, never RF-01"


def test_rf02_malformed_plan_missing_subject(layout):
    doc = {"plan_schema": 1, "id": "x", "operations": []}
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-02")


def test_rf02_malformed_plan_operations_not_a_list(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan()
    doc["operations"] = "not-a-list"
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-02")


def test_plan_with_one_unknown_op_is_refused_whole(layout):
    """Nothing is applied, reported or half-recorded: the other, otherwise-valid operation is never reflected
    in the report's graph diff once any operation is refused."""
    from tests.conftest import make_task
    make_task(layout, "T0", status="NOT_STARTED")
    make_task(layout, "T1", status="BLOCKED", deps=["T0"])
    doc = base_plan(ops=[{"op": "bogus", "task": "T1"},
                         {"op": "add_dependency", "task": "T0", "depends_on": []}])
    report, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-01")
    assert report.graph_diff == {}


# ------------------------------------------------------------------ RF-03, RF-04, RF-21 (I1 — never a command)

def test_rf03_command_shaped_value(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"artifacts": ["x", "fix; rm -rf y"]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-03")


def test_rf04_job_without_template_structural():
    """RF-04 is a property of the document shape: constructing a `SetJobOp` carrying argv/fn/cmd/shell fails
    before any validator runs at all — there is no field for the value to land in."""
    with pytest.raises(ValidationError):
        plans.SetJobOp(op="set_job", task="T1", template="t", argv=["sh", "-c", "rm -rf /"])
    with pytest.raises(ValidationError):
        plans.SetJobOp(op="set_job", task="T1", template="t", cmd="rm -rf /")
    with pytest.raises(ValidationError):
        plans.SetJobOp(op="set_job", task="T1", template="t", fn="whatever")
    with pytest.raises(ValidationError):
        plans.SetJobOp(op="set_job", task="T1", template="t", shell="/bin/sh")
    plans.SetJobOp(op="set_job", task="T1", template="t", params={"n": 1})   # the declared shape still works


def test_rf04_job_without_template_refusal(layout):
    """The *key* is what RF-04 refuses, not what it holds: an `argv` naming nothing dangerous is refused all the
    same, so the refusal cannot be mistaken for the value scan of RF-03 (which this value deliberately passes)."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "set_job", "task": "T1", "template": "t", "params": {}, "argv": ["noop"]}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-04")


def test_rf03_scans_an_operation_whose_shape_is_already_refused(layout):
    """The credential-shape tripwire runs on every string of every operation, including one the shape check has
    refused: a command-shaped value reaches the refusal list as RF-03 beside the shape's own code, never instead of it."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "set_job", "task": "T1", "template": "t", "params": {},
                         "argv": ["sh", "-c", "rm -rf /"]}])
    _, refusals = plans.validate(doc, layout)
    assert "RF-04" in codes(refusals)
    assert "RF-03" in codes(refusals), "a malformed operation is still scanned for a command-shaped value"


def test_rf21_secret_shaped_value(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                         "fields": {"review_note": "sk-ant-aaaaaaaaaaaaaaaaaaaaaaaa"}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-21")


# ------------------------------------------------------------------ jobs — the frontier: RF-05..RF-09, RF-11, RF-12

def _write_templates(layout, templates: dict):
    import yaml
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "job_templates.yaml").write_text(yaml.safe_dump({"version": 1, "templates": templates}),
                                                       encoding="utf-8")


def test_rf05_template_unknown(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                         "owner_role": "engineer", "cost_category": "deterministic"}},
                         {"op": "set_job", "task": "T2", "template": "ghost", "params": {}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-05")


def test_rf06_parameter_rejected(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    _write_templates(layout, {"t1": {"adapter": "process", "may_be_set_by": ["plan"],
                                     "params": {"mode": {"type": "enum", "values": ["a", "b"]}}}})
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                         "owner_role": "engineer", "cost_category": "deterministic"}},
                         {"op": "set_job", "task": "T2", "template": "t1", "params": {"mode": "c"}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-06")


def test_rf07_path_outside_root(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    _write_templates(layout, {"t1": {"adapter": "process", "may_be_set_by": ["plan"],
                                     "params": {"script": {"type": "path", "roots": ["scripts"]}}}})
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                         "owner_role": "engineer", "cost_category": "deterministic"}},
                         {"op": "set_job", "task": "T2", "template": "t1", "params": {"script": "../outside.txt"}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-07")


def test_rf08_preflight_failed(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    _write_templates(layout, {"t1": {"adapter": "process", "may_be_set_by": ["plan"],
                                     "executable": "no_such_executable_xyz123", "params": {}}})
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                         "owner_role": "engineer", "cost_category": "deterministic"}},
                         {"op": "set_job", "task": "T2", "template": "t1", "params": {}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-08")


def test_rf09_template_not_plannable(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    _write_templates(layout, {"t1": {"adapter": "process", "may_be_set_by": ["owner"], "params": {}}})
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                         "owner_role": "engineer", "cost_category": "deterministic"}},
                         {"op": "set_job", "task": "T2", "template": "t1", "params": {}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-09")


def test_rf11_job_identity_change_first_job(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")           # no existing job block at all
    _write_templates(layout, {"t1": {"adapter": "process", "may_be_set_by": ["plan"], "params": {}}})
    doc = base_plan(ops=[{"op": "set_job", "task": "T1", "template": "t1", "params": {}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-11")


def test_rf12_job_out_of_scope(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    make_task(layout, "T9", status="NOT_STARTED")        # unrelated: not the subject, not created
    _write_templates(layout, {"t1": {"adapter": "process", "may_be_set_by": ["plan"], "params": {}}})
    doc = base_plan(ops=[{"op": "set_job", "task": "T9", "template": "t1", "params": {}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-12")


# ------------------------------------------------------------------ the graph and the contract: RF-10, RF-13..RF-18

def test_rf10_budget_spent_max_ops(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    ops = [{"op": "patch_contract", "task": "T1", "fields": {"review_note": f"note {i}"}} for i in range(9)]
    doc = base_plan(ops=ops)
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-10")


def test_rf13_out_of_scope(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    make_task(layout, "T9", status="NOT_STARTED")         # not the subject, not a neighbour, not created
    doc = base_plan(ops=[{"op": "add_dependency", "task": "T9", "depends_on": []}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-13")


def test_rf14_terminal_task(layout):
    from tests.conftest import make_task
    make_task(layout, "T0", status="COMPLETE")
    make_task(layout, "T1", status="BLOCKED", deps=["T0"])      # T0 is now a direct neighbour, in scope
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "NEWT", "title": "t", "objective": "o",
                                                         "owner_role": "engineer", "cost_category": "deterministic"}},
                         {"op": "add_dependency", "task": "T0", "depends_on": ["NEWT"]}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-14")


def test_rf15_authority_field_on_patch_contract(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"title": "a new title"}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-15")


def test_rf15_authority_field_on_create_task(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                         "owner_role": "engineer", "cost_category": "deterministic",
                                                         "priority": 5}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-15")


def test_rf16_loosening_removes_a_test(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", tests=["keep this"])
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"tests": []}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-16")


def test_rf17_cycle_or_unreleasable(layout):
    from tests.conftest import make_task
    make_task(layout, "T0", status="NOT_STARTED")
    make_task(layout, "T1", status="BLOCKED", deps=["T0"])
    doc = base_plan(ops=[{"op": "add_dependency", "task": "T0", "depends_on": ["T1"]}])   # T0<->T1 cycle
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-17")


def test_rf18_contract_refused(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text("roles:\n  engineer:\n    active: true\n", encoding="utf-8")
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                         "owner_role": "ghost_role", "cost_category": "deterministic"}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-18")


# ------------------------------------------------------------------ a created task's owned_paths stays inside
# the project root — `tasks.check_new` has no containment rule for `owned_paths`,
# only for `artifacts`, so a plan's create_task could declare a write scope above the root.

@pytest.mark.parametrize("bad", ["../sibling", "C:/Windows", "/etc", "..\\x"])
def test_create_task_owned_paths_outside_the_root_is_refused(layout, bad):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                         "owner_role": "engineer", "cost_category": "deterministic",
                                                         "owned_paths": [bad], "artifacts": ["x"]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-02")
    assert any(repr(bad) in r["message"] and "project root" in r["message"] for r in refusals), refusals


@pytest.mark.parametrize("good", [["x"], ["x/y.txt"], ["a/b/c"], ["not/yet/created"], ["."]])
def test_create_task_owned_paths_inside_the_root_is_accepted(layout, good):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                         "owner_role": "engineer", "cost_category": "deterministic",
                                                         "owned_paths": good, "artifacts": ["x"]}}])
    _, refusals = plans.validate(doc, layout)
    # "." is the whole-root scope: contract_warnings warns on it, but that warning class is exempt from RF-18
    # on both plan routes, so the whole-root shape validates exactly as clean as the other four.
    assert refusals == [], refusals


# ------------------------------------------------------------------ a patch is checked against the
# project root too, not only a created task's own: `_monotonicity_refusals`'s `owned_paths`
# branch checked a patched value for containment only when the task's *old* scope was already non-empty and
# non-exclusive — a task the same plan creates has `owned_paths == []` (the default), so neither branch ran and
# a `create_task` + `patch_contract` pair in one document validated clean.

_P2_R2_1_BAD = ["../sibling", "C:/Windows", "/etc", "..\\x", "..", "x/..", "a/../../b", "./..", "x\\..\\y",
               "\\\\server\\share", "D:relative"]
# "." (EXCLUSIVE) is deliberately excluded here: patching a task's owned_paths to "." is "widens owned_paths to
# exclusive" (the existing, unrelated RF-16 branch right above this one), whatever this task's own root check
# does — the eleven other legitimate shapes round 2 lists are what a patch, not a create, may still accept.
_P2_R2_1_GOOD = ["x", "x/y.txt", "a/b/c", "not/yet/created", "..x", "x..", "x/..y", "x/./y", ".hidden",
                 "dir.with.dots/file", "a b/c d.txt"]


# ------------------------------------------------------------------ a plan's create_task gives a
# created task's `artifacts` the same traversal check `owned_paths` already has — `artifact_problems`
# (supervisor/tasks.py:394) still read `".." in Path(a).parts`, invisible to a `\`-joined traversal on a POSIX
# worker, so a plan could declare one where `owned_paths`'s own `..\x` is already refused (`020d6a1`). `Path`
# already splits on `\` on this (Windows) workstation, so this forces the POSIX reading with `monkeypatch`
# instead of depending on which platform happens to run it.

@pytest.mark.parametrize("bad", ["..\\x", "x\\..\\y"])
def test_create_task_artifacts_backslash_joined_traversal_is_refused(layout, bad, monkeypatch):
    import pathlib

    from supervisor import tasks as tasks_mod
    from tests.conftest import make_task
    monkeypatch.setattr(tasks_mod, "Path", pathlib.PurePosixPath)
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                         "owner_role": "engineer", "cost_category": "deterministic",
                                                         "owned_paths": ["."], "artifacts": [bad]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-02")
    assert any(repr(bad) in r["message"] and "project root" in r["message"] for r in refusals), refusals


def _create_then_patch_owned_paths(layout, value):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    ops = [{"op": "create_task", "task": {"id": "T9", "title": "t", "objective": "o", "owner_role": "engineer",
                                          "cost_category": "deterministic", "artifacts": ["x"]}},
           {"op": "patch_contract", "task": "T9", "fields": {"owned_paths": [value]}}]
    return base_plan(ops=ops)


@pytest.mark.parametrize("bad", _P2_R2_1_BAD)
def test_patch_contract_owned_paths_outside_the_root_is_refused_for_a_just_created_task(layout, bad):
    doc = _create_then_patch_owned_paths(layout, bad)
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-02")                             # the same code the create side already produces
    assert any(repr(bad) in r["message"] and "project root" in r["message"] for r in refusals), refusals


@pytest.mark.parametrize("good", _P2_R2_1_GOOD)
def test_patch_contract_owned_paths_legitimate_shapes_still_accepted_for_a_just_created_task(layout, good):
    doc = _create_then_patch_owned_paths(layout, good)
    _, refusals = plans.validate(doc, layout)
    assert refusals == [], (good, refusals)


def test_patch_contract_owned_paths_create_then_patch_is_refused_and_stores_nothing(layout):
    """The review's own case as one document: validated, then proposed — the plan is stored `refused` and the
    task it would have created never reaches the store at all. What such a task's scope would mean for a
    dispatched delivery (`gate.owned_for`) is the applier's own side of this case, asserted in
    tests/test_plans_apply.py, where applying a plan belongs."""
    doc = _create_then_patch_owned_paths(layout, "../sibling")
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-02")
    proposed = plans.propose(layout, doc, by="senior_pm", proposer_role="senior_pm")
    assert proposed["status"] == "refused"
    assert not (layout.tasks / "T9.yaml").exists()


@pytest.mark.parametrize("value", [[None], [123], [["../x"]], "../sibling", {"../sibling": 1}])
@pytest.mark.parametrize("old", [[], ["x"]], ids=["no-scope-yet", "an-existing-scope"])
def test_patch_contract_owned_paths_of_the_wrong_shape_is_refused_not_raised(layout, old, value):
    """A patched `owned_paths` whose value is not a list of strings is a shape error (RF-02, from the patched
    contract's own validation one step later), never read by either containment check: `owned_path_problems`
    calls `str.startswith` and `contained` calls `Path(p)`, so reading `[None]` — what a plain YAML `- ` with no
    item after it produces — would raise out of `validate()`, whose own contract is that it never raises. Both
    old scopes are parametrized because the two checks divide on exactly that: an empty old scope reaches the
    root check, a non-empty one reaches `contained()`."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", owned_paths=old)
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"owned_paths": value}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-02")


def test_patch_contract_owned_paths_on_an_existing_scope_is_still_rf16(layout):
    """The control the fix must not touch: a patch narrowing-or-widening an *existing*, real (in-root) scope is
    still RF-16 — the gap this task closes is only the scope a task has never yet been given."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"owned_paths": ["../sibling"]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-16")


@pytest.mark.parametrize("exc", [ValueError("Paths must not traverse links"), OSError("name too long"),
                                 TypeError("argument should be a str, not NoneType")])
def test_rf16_monotonicity_owned_paths_contained_raising_returns_a_refusal_not_an_exception(
        layout, monkeypatch, exc):
    """`_monotonicity_refusals`'s own `contained(p, old_paths)` call must not let what `resolve()` can refuse
    out of `validate()` — `validate()`'s own contract is
    "never raises". A link on the chain raises a `ValueError`; a name the platform itself rejects is an
    `OSError`; a `TypeError` is what `Path()` gives a value that is not a path at all, which the shape screen
    above this branch already keeps away from here — guarded anyway, so this call site does not depend on it."""
    from tests.conftest import make_task
    import supervisor._vendor.contract as contract
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])

    def boom(*a, **k):
        raise exc
    monkeypatch.setattr(contract, "contained", boom)
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"owned_paths": ["x/sub"]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-16")


@pytest.mark.parametrize("cleared", [[], None], ids=["empty-list", "null"])
@pytest.mark.parametrize("old", [["x"], [plans.EXCLUSIVE]], ids=["bounded-scope", "exclusive-scope"])
def test_patch_contract_owned_paths_cleared_on_a_scoped_task_is_rf16(layout, old, cleared):
    """Clearing a scope a task already has to `[]`/`null` must be refused the same way narrowing or widening it
    already is: a model-lane task would otherwise stall at apply once nothing bounds its dispatched write scope,
    and a non-writing-lane task's scope would be silently cleared instead."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", owned_paths=old)
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"owned_paths": cleared}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-16")


def test_patch_contract_owned_paths_widening_to_exclusive_is_still_rf16(layout):
    """The control the fix above must not touch: widening a bounded scope to exclusive is still its own RF-16
    case, not folded into the new "cleared" branch beside it."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"])
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"owned_paths": [plans.EXCLUSIVE]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-16")


def test_patch_contract_artifacts_outside_the_root_is_refused_at_validate(layout):
    """A patched `artifacts` entry escaping the project root must be refused here, with `artifact_problems`'s own
    message -- the same check `create_task` already runs on the create side -- rather than passing validate()
    and only stalling the plan at apply, after the owner has already approved it."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")                  # default artifacts: ["x"]
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                          "fields": {"artifacts": ["x", "../outside.txt"]}}])  # add-only: passes monotonicity
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-02")
    assert "project root" in refusals[0]["message"], refusals


# ------------------------------------------------------------------ application: RF-19, RF-20, RF-22

def test_rf19_stale_inputs(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(rev=999)
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-19")


def test_rf20_subject_moved(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="COMPLETE")
    doc = base_plan()
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-20")


def test_rf22_subject_held(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", held={"by": "owner", "at": store.now_iso(), "note": "wait"})
    doc = base_plan()
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-22")


# ------------------------------------------------------------------ RF-23, RF-24, RF-25 — pure functions, ahead of
# the approval lane and the inbox's typed choices

def test_rf23_self_approval():
    assert plans.self_approval_refusal("senior_pm", "senior_pm")["code"] == "RF-23"
    assert plans.self_approval_refusal("senior_pm", "architect") is None


def test_rf24_choice_not_offered():
    assert plans.choice_not_offered_refusal(["requeue", "cancel"], "apply_plan")["code"] == "RF-24"
    assert plans.choice_not_offered_refusal(["requeue", "cancel"], "requeue") is None


def test_rf25_choice_stale():
    assert plans.choice_stale_refusal("abc", "def")["code"] == "RF-25"
    assert plans.choice_stale_refusal("abc", "abc") is None


# ------------------------------------------------------------------ normalisations: applied, reported, never
# counted as a refusal

def test_normalise_checks_to_tests(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                         "fields": {"checks": ["this is prose, not a command"]}}])
    report, refusals = plans.validate(doc, layout)
    assert refusals == []
    assert [n["code"] for n in report.normalised] == ["checks_to_tests"]


def test_normalise_dedupe_dependencies(layout):
    from tests.conftest import make_task
    make_task(layout, "T0", status="NOT_STARTED")
    make_task(layout, "T2", status="NOT_STARTED")
    make_task(layout, "T1", status="BLOCKED", deps=["T0"])
    doc = base_plan(ops=[{"op": "add_dependency", "task": "T1", "depends_on": ["T0", "T2", "T2"]}])
    report, refusals = plans.validate(doc, layout)
    assert refusals == []
    assert [n["code"] for n in report.normalised] == ["dedupe_dependencies"]
    assert report.graph_diff["edges_added"] == [["T1", "T2"]]


def test_normalise_remove_dependency_keeps_an_id_that_is_already_present(layout):
    """`dedupe_dependencies` must not treat the one id a removal names — necessarily already present, or there
    is nothing to remove — as a duplicate of itself. A repeated id within the same remove_dependency op is still
    deduped (an incidental fix: the seed for "already present" is add_dependency's own, not shared)."""
    from tests.conftest import make_task
    make_task(layout, "T0", status="NOT_STARTED")
    make_task(layout, "T1", status="BLOCKED", deps=["T0"])
    doc = base_plan(subject="T1", rev=1,
                    ops=[{"op": "remove_dependency", "task": "T1", "depends_on": ["T0", "T0"]}])
    report, refusals = plans.validate(doc, layout)
    assert refusals == []
    assert [n["code"] for n in report.normalised] == ["dedupe_dependencies"]
    assert report.graph_diff["edges_removed"] == [["T1", "T0"]]


def test_normalise_drop_complete_waits(layout):
    from tests.conftest import make_task
    make_task(layout, "T0", status="COMPLETE")
    make_task(layout, "T2", status="NOT_STARTED")
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "add_dependency", "task": "T1", "depends_on": ["T0", "T2"]}])
    report, refusals = plans.validate(doc, layout)
    assert refusals == []
    assert [n["code"] for n in report.normalised] == ["drop_complete_waits"]
    assert report.graph_diff["edges_added"] == [["T1", "T2"]]


# ------------------------------------------------------------------ a valid plan: empty refusals, computed scope,
# a graph diff

def test_valid_plan_validates_clean(layout):
    from tests.conftest import make_task
    make_task(layout, "T0", status="NOT_STARTED")
    make_task(layout, "T1", status="BLOCKED", deps=["T0"])
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"tests": ["t", "and this"]}}])
    report, refusals = plans.validate(doc, layout)
    assert refusals == []
    assert report.scope == ["T0", "T1"]
    assert report.graph_diff["contract_patches"][0]["task"] == "T1"


# ------------------------------------------------------------------ the same credential-shape tripwire, on the
# contract's own executable content: a check command is an executable the verifier re-runs, a `cwd` is where it runs and a test root is what
# bounds that `cwd`. None of the three is a value a plan may author, on either operation that writes a contract.

SECRET = "sk-ant-" + "a" * 24          # shaped like a credential, is none; built here so no literal is in the file


def _executable_check(layout):
    """A check entry that would pass every other gate: an allow-listed command prefix, no shell metacharacter,
    nothing removed, and a `cwd` that is nonetheless outside the project root."""
    outside = layout.root.anchor
    return {"command": "python -m pytest .", "cwd": outside + "somewhere"}


def test_rf03_patch_contract_may_not_author_a_check_command(layout):
    """The gap this closes: add-only monotonicity compares command strings only, so a plan could add a command
    (and rewrite the `cwd` and `timeout_s` of every existing check) and nothing screened it on this path."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                         "fields": {"test_roots": [layout.root.anchor], "checks": [_executable_check(layout)]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-03")
    fields = {r["field"] for r in refusals}
    assert fields == {"fields.checks", "fields.test_roots"}, fields


def test_rf03_create_task_may_not_author_a_check_command(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                        "owner_role": "engineer", "cost_category": "deterministic",
                                                        "checks": [_executable_check(layout)]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-03")
    assert {r["field"] for r in refusals} == {"task.checks"}


def test_rf03_create_task_may_not_author_a_test_root(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                        "owner_role": "engineer", "cost_category": "deterministic",
                                                        "test_roots": ["tests"]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-03")


def test_rf03_a_relative_in_project_check_is_refused_too(layout):
    """Not a containment rule with a hole in it: the refusal is that a plan authored an executable string at all,
    so a command that would have run inside the project root is refused exactly as one that would not."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                         "fields": {"checks": [{"command": "python -m pytest tests", "cwd": "tests"}]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-03")


def test_prose_in_checks_is_still_normalised_not_refused(layout):
    """The one recorded cause of a refused proposal keeps its repair: prose in `checks` moves to `tests`
    before any refusal is computed, so what the new refusal sees is only ever a command."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                         "fields": {"checks": ["the report names each refusal code"]}}])
    report, refusals = plans.validate(doc, layout)
    assert refusals == []
    assert [n["code"] for n in report.normalised] == ["checks_to_tests"]


def test_rf03_restating_an_existing_check_is_not_authored(layout):
    """RF-03 and RF-16 do not exclude each other on a task that already carries a check: restating the entry
    verbatim satisfies monotonicity and is not authoring, so `_executable_content_refusals` must see it too."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", checks=[{"command": "python -m pytest tests/test_x.py"}])
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                         "fields": {"checks": [{"command": "python -m pytest tests/test_x.py"}]}}])
    report, refusals = plans.validate(doc, layout)
    assert refusals == []
    assert report.normalised == []


def test_rf03_a_new_check_beside_an_existing_one_is_still_authored(layout):
    """Restatement is exempt; a second, new entry beside it is not — RF-03 still refuses what the plan adds."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", checks=[{"command": "python -m pytest tests/test_x.py"}])
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                         "fields": {"checks": [{"command": "python -m pytest tests/test_x.py"},
                                               _executable_check(layout)]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-03")


def test_rf03_restating_an_existing_test_root_is_not_authored(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", test_roots=["tests"])
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"test_roots": ["tests"]}}])
    _, refusals = plans.validate(doc, layout)
    assert refusals == []


def test_rf03_a_new_test_root_beside_an_existing_one_is_still_authored(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", test_roots=["tests"])
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"test_roots": ["tests", "docs"]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-03")


def test_prose_normalisation_keeps_the_check_it_does_not_mention(layout):
    """The gap this closes: `checks_to_tests` used to replace `checks` wholesale with only what it kept from the
    plan's own list, so a plan correcting prose — never asking to touch the real command already there — tripped
    RF-16 by the normalisation's own rewrite, spending a refused plan's one correction turn on a fault that was
    never the plan's. The real check must survive untouched, and the move is still reported, never counted."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", checks=[{"command": "python -m pytest tests/test_x.py"}])
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                         "fields": {"checks": ["the report names each refusal code"]}}])
    report, refusals = plans.validate(doc, layout)
    assert refusals == []
    assert [n["code"] for n in report.normalised] == ["checks_to_tests"]
    patch = report.graph_diff["contract_patches"][0]
    assert patch["after"]["checks"][0]["command"] == "python -m pytest tests/test_x.py"


def test_create_task_may_not_carry_a_job_block(layout):
    """The other way a contract could name a program: `job` is not a contract field a plan may write (a
    job is a separate `set_job`, so the template rule lives in one place)."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                        "owner_role": "engineer", "cost_category": "deterministic",
                                                        "job": {"adapter": "process"}}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-02")


# ------------------------------------------------------------------ RF-03's path-separator carve-out, pinned on
# both sides: a contract's own path fields may hold a path; nothing else may grow one.

def test_rf03_contract_path_fields_may_hold_a_path(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", artifacts=["x"])
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                         "fields": {"artifacts": ["x", "docs/notes/summary.md"]}}])
    _, refusals = plans.validate(doc, layout)
    assert refusals == []


def test_rf03_a_path_outside_contract_content_is_refused(layout):
    from tests.conftest import make_task
    make_task(layout, "T0", status="NOT_STARTED")
    make_task(layout, "T1", status="BLOCKED", deps=["T0"])
    doc = base_plan(ops=[{"op": "add_dependency", "task": "T1", "depends_on": ["../elsewhere/T0"]}])
    _, refusals = plans.validate(doc, layout)
    assert "RF-03" in codes(refusals)
    assert [r["field"] for r in refusals if r["code"] == "RF-03"] == ["depends_on[0]"]


# ------------------------------------------------------------------ a refusal names the field, never the value

def test_a_refusal_never_carries_the_value_it_refused(layout):
    """RF-21's rule, held on every path out of the validator: the shape check runs on an operation carrying a
    credential-shaped value in a key the schema does not have, and neither its message nor any other quotes it."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "set_job", "task": "T1", "template": "t", "params": {}, "token": SECRET}])
    _, refusals = plans.validate(doc, layout)
    assert "RF-21" in codes(refusals), "the secret scan runs whatever the shape check decided"
    assert "RF-04" in codes(refusals)
    for r in refusals:
        assert SECRET not in str(r), r


def test_rf21_scans_a_field_name_too_not_only_a_value(layout):
    """RF-21's rule held for values and not for field names: a credential-shaped *key* in a field the schema does
    not have reached the message `patch_contract.fields may not set {key!r}` unredacted. The key is now scanned
    like any other string, and whatever message quotes the field path is screened the same way."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {SECRET: ["x"]}}])
    _, refusals = plans.validate(doc, layout)
    assert "RF-21" in codes(refusals), "a secret-shaped field name is scanned like a value"
    for r in refusals:
        assert SECRET not in str(r), r


def test_a_shape_refusal_names_the_field_not_the_value(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "set_job", "task": "T1", "template": "t", "params": {}, "extra_key": "a-plain-value"}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-04")
    assert "extra_key" in refusals[0]["message"]
    assert "a-plain-value" not in refusals[0]["message"], refusals[0]["message"]


def test_a_contract_refusal_never_carries_the_value_it_refused(layout):
    """The same rule on the other message built from an exception: a created task whose contract does not
    validate at all, with a credential-shaped value in one of its fields."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                                        "owner_role": "engineer", "cost_category": "deterministic",
                                                        "evidence": SECRET}}])
    _, refusals = plans.validate(doc, layout)
    assert refusals, "an unknown evidence level is refused"
    for r in refusals:
        assert SECRET not in str(r), r


# ------------------------------------------------------------------ RF-18 on the patch path; RF-19 on a plan that
# declares no rev at all; the whole refusal list beside an owner-only effect

def test_rf18_contract_refused_on_patch_contract(layout):
    """RF-18 screened a created task's contract and not a patched one, although `patch_contract` may add a
    `reviewer` — a role routing does not configure parks the task exactly as it would a new one."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text("roles:\n  engineer:\n    active: true\n", encoding="utf-8")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"reviewer": ["ghost_role"]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-18")


def test_rf18_a_warning_the_task_already_carried_is_not_a_refusal(layout):
    """Only what the patch adds: a task already waiting on an unconfigured role is not made unpatchable by it."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", owner_role="ghost_role")
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text("roles:\n  engineer:\n    active: true\n", encoding="utf-8")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"review_note": "look at the log order"}}])
    _, refusals = plans.validate(doc, layout)
    assert refusals == []


def test_rf18_patch_contract_scope_warning_is_not_a_refusal(layout):
    """The same exemption `create_task` gets, on the patch route: a patch adding a path `contract_warnings`
    only warns about (the configuration folder, here) never becomes RF-18 -- matching the "warned, never
    refused" scope-warning class, not the parked-role/out-of-allow-list class RF-18 exists for."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                         "fields": {"artifacts": ["x", "config/routing.yaml"]}}])
    _, refusals = plans.validate(doc, layout)
    assert refusals == []


def test_rf18_contract_refused_on_a_patch_to_a_task_this_plan_creates(layout):
    """The gap this closes: `patch_contract` on a task the same plan creates found no task in the live store
    (`t is None`) and returned before RF-18, before monotonicity and before the RF-02 shape check — so a
    two-operation plan could create a task and park it on an unconfigured role through its own second operation,
    exactly what RF-18 exists to refuse on `create_task` itself."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text("roles:\n  engineer:\n    active: true\n", encoding="utf-8")
    doc = base_plan(ops=[
        {"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o", "owner_role": "engineer",
                                       "cost_category": "deterministic"}},
        {"op": "patch_contract", "task": "T2", "fields": {"reviewer": ["ghost_role"]}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-18")


def test_a_clean_patch_onto_a_created_task_validates(layout):
    """The other direction: a patch to a created task that adds nothing a contract would warn about is not made
    unpatchable by the fix — RF-18 only, never a `t is None` no-op that silently skips every check."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[
        {"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o", "owner_role": "engineer",
                                       "cost_category": "deterministic"}},
        {"op": "patch_contract", "task": "T2", "fields": {"review_note": "look at the log order"}}])
    report, refusals = plans.validate(doc, layout)
    assert refusals == []
    assert "T2" in report.scope


# ------------------------------------------------------------------ one pass names every refusal it can find,
# not one layer at a time across successive corrections -- RF-03 (the value scan), RF-15 (the field-set check)
# and RF-18 (the contract warnings) together, on one create_task whose approval note, inherited fields and
# reviewer are each wrong in a different layer. The objective itself carries the same ordinary punctuation and
# is accepted: it is a freed field, and this is not the layer that decides it.

def test_one_pass_names_every_layers_refusal_together(layout):
    """An invented plan with three independent defects in one create_task: a semicolon in the approval note (the
    value scan, RF-03 -- the objective carries one too, and is not refused for it, because that field is freed),
    the four fields a created task inherits from its subject and may not set itself (the field-set check,
    RF-15), and a reviewer configured onto the very same adapter and model as its own owner_role (the contract
    warnings, RF-18). One pass must name all three, not refuse on the first it finds and leave the other two
    for a correction turn that cannot see them yet."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "create_task", "task": {
        "id": "T2", "title": "triage the inbound ticket",
        "objective": "Read the two intake forms; decide which queue gets the ticket, and say why.",
        "approval_note": "escalate; page whoever is on call",
        "owner_role": "chief_architect", "cost_category": "claude",
        "phase": 2, "priority": 7, "escalation": "senior_pm", "human_approval": "none",
        "reviewer": ["senior_pm"], "artifacts": ["docs/triage-note.md"], "evidence": "review"}}])
    _, refusals = plans.validate(doc, layout)
    by_code = {r["code"]: r for r in refusals}
    assert "RF-03" in by_code, codes(refusals)
    assert by_code["RF-03"]["field"] == "task.approval_note"
    assert "RF-15" in by_code, codes(refusals)
    assert by_code["RF-15"]["field"] == "task"
    assert "sets escalation, human_approval, phase, priority" in by_code["RF-15"]["message"]
    assert "RF-18" in by_code, codes(refusals)
    assert by_code["RF-18"]["field"] == "task"
    assert "resolves to the same adapter and model as owner_role" in by_code["RF-18"]["message"]


def test_one_pass_still_passes_a_plan_with_no_defect(layout):
    """The fix must not add a refusal where none belongs: a create_task with clean prose, no inherited field
    and no reviewer at all still validates clean, same as before this fix."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "create_task", "task": {
        "id": "T2", "title": "triage the inbound ticket",
        "objective": "Read the two intake forms and decide which queue gets the ticket.",
        "owner_role": "engineer", "cost_category": "deterministic"}}])
    _, refusals = plans.validate(doc, layout)
    assert refusals == [], refusals


def test_rf19_expected_rev_must_name_the_subject(layout):
    """A plan that simply omits `expected_rev` got no staleness check at all: the subject's rev is the one every
    plan reads and writes, so a plan that does not state it is stale by construction."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan()
    doc.pop("expected_rev")
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-19")


def test_owner_only_effect_does_not_truncate_the_refusal_list(layout):
    """A refused plan gets one correction turn on the refusal list, so the list is whole: an owner-only effect reports
    RF-26 and still reports every plan-level refusal the same document trips."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", held={"by": "owner", "at": store.now_iso(), "note": "wait"})
    doc = base_plan(ops=[{"op": "hold", "task": "T1"}])
    _, refusals = plans.validate(doc, layout)
    assert "RF-26" in codes(refusals)
    assert "RF-22" in codes(refusals), "the held subject is reported too, not suppressed by the owner-only effect"


# ------------------------------------------------------------------ `reason` is screened like an
# operation's own values — RF-21 scans `operations` only (`_secret_shaped_refusals`); `reason` is free prose
# outside them, and `propose()`/`revise()` used to write it to disk, into a replayed read, and into the owner's
# inbox summary unscreened.

def test_a_secret_shaped_reason_is_not_stored_on_the_plan_document(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"actions": ["a2"]}}])
    doc["reason"] = f"token {SECRET} leaked"
    proposed = plans.propose(layout, doc)
    on_disk = (layout.state / "plans" / "T1.d1.yaml").read_text(encoding="utf-8")
    assert SECRET not in on_disk, "a secret-shaped reason reached state/plans/<id>.yaml"
    assert SECRET not in (proposed.get("reason") or ""), "a secret-shaped reason survived into the returned document"
    reloaded = plans.load_plan(layout, "T1.d1")
    assert SECRET not in (reloaded.get("reason") or ""), "a secret-shaped reason survived a fresh read of the store"


def test_an_ordinary_reason_is_stored_byte_identical(layout):
    """The control beside the case above: screening a credential-shaped reason must not touch one that holds
    nothing secret-shaped."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"actions": ["a2"]}}])
    doc["reason"] = "repair the broken contract patch"
    proposed = plans.propose(layout, doc)
    assert proposed["reason"] == "repair the broken contract patch"


def test_a_secret_shaped_operation_value_is_still_rf21_refused_beside_a_clean_reason(layout):
    """The fix must not narrow what RF-21 already refuses in the operations: a credential-shaped operation value
    is refused exactly as before, whatever the plan's own `reason` says."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"review_note": SECRET}}])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-21")


def test_a_secret_shaped_reason_carried_through_revise_is_screened_too(layout):
    """The correction turn writes a fresh `reason` over a refused plan's own (`revise()`); the same screening
    must hold there, not only on the first `propose()`."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "bogus", "task": "T1"}])            # refused whole: RF-01
    plans.propose(layout, doc)
    corrected = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"actions": ["a2"]}}])
    corrected["reason"] = f"token {SECRET} leaked"
    revised = plans.revise(layout, "T1.d1", corrected, by="diagnosis")
    on_disk = (layout.state / "plans" / "T1.d1.yaml").read_text(encoding="utf-8")
    assert SECRET not in on_disk, "a secret-shaped reason reached state/plans/ through revise()"
    assert SECRET not in (revised.get("reason") or "")


def test_a_secret_shaped_reason_is_screened_out_of_the_owner_approval_summary(layout):
    """`_open_owner_choice` quotes `doc['reason']` into the inbox summary the owner reads; it must read the same
    screened value `propose()` wrote, never the model's raw text."""
    from tests.conftest import make_task
    from supervisor import inbox as inbox_mod
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"actions": ["a2"]}}])
    doc["reason"] = f"token {SECRET} leaked"
    proposed = plans.propose(layout, doc)
    out = plans._open_owner_choice(layout, "T1.d1", proposed)
    item = inbox_mod.load(layout, out["owner_item"])
    text = item["summary"] + (item.get("detail") or "")
    assert SECRET not in text, "a secret-shaped reason reached the owner's inbox item"


def test_a_non_string_reason_carrying_a_secret_is_screened_the_same_way_as_a_string_one(layout):
    """`_redacted_reason` passed any non-`str` value through unchanged and `_envelope_refusals` does not
    type `reason`, so a list-shaped `reason` carrying the same secret-shaped text was stored, replayed and quoted
    verbatim — the non-string lookalike of the shape the cases above close for a string `reason`. The rule
    above is redact, not refuse, so a non-string `reason` is screened the same way, not a new refusal."""
    from tests.conftest import make_task
    from supervisor import inbox as inbox_mod
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"actions": ["a2"]}}])
    doc["reason"] = [f"token {SECRET} leaked"]
    assert plans.propose(layout, doc)["status"] == "awaiting_approval", "redact, not refuse — the same rule as above"
    on_disk = (layout.state / "plans" / "T1.d1.yaml").read_text(encoding="utf-8")
    assert SECRET not in on_disk, "a list-shaped reason reached state/plans/<id>.yaml with its secret"
    reloaded = plans.load_plan(layout, "T1.d1")
    assert SECRET not in str(reloaded.get("reason")), "a list-shaped reason survived a fresh read of the store"
    out = plans._open_owner_choice(layout, "T1.d1", reloaded)
    item = inbox_mod.load(layout, out["owner_item"])
    text = item["summary"] + (item.get("detail") or "")
    assert SECRET not in text, "a list-shaped reason reached the owner's inbox item"


# ------------------------------------------------------------------ RF-34: two creates, one id

def test_rf34_two_create_task_operations_naming_the_same_id(layout):
    """authority() keys a create_task's class by its own id (created_class), so two creates naming the same id
    would let the second op's class quietly stand in for the first's -- refused at propose(), before any item
    names either one."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[
        {"op": "create_task", "task": {"id": "T9", "title": "free one", "objective": "o",
                                        "owner_role": "engineer", "cost_category": "deterministic"}},
        {"op": "create_task", "task": {"id": "T9", "title": "paid one", "objective": "o",
                                        "owner_role": "engineer", "cost_category": "paid",
                                        "owned_paths": ["out"]}},
    ])
    _, refusals = plans.validate(doc, layout)
    assert_only(refusals, "RF-34")


def test_rf34_is_refused_at_propose_before_any_item_opens(layout):
    from tests.conftest import make_task
    from supervisor import inbox
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[
        {"op": "create_task", "task": {"id": "T9", "title": "a", "objective": "o", "owner_role": "engineer",
                                        "cost_category": "deterministic"}},
        {"op": "create_task", "task": {"id": "T9", "title": "b", "objective": "o", "owner_role": "engineer",
                                        "cost_category": "deterministic"}},
    ])
    doc["id"] = "T1.dup"
    result = plans.propose(layout, doc)
    assert result["status"] == "refused"
    assert any(r["code"] == "RF-34" for r in result["refusals"])
    assert inbox.all_items(layout) == []
    assert not (layout.tasks / "T9.yaml").exists()


# ------------------------------------------------------------------ the refusal-code table: every code this
# repository can produce is documented, and the two tables agree

def _rf_codes_in_repo() -> set[str]:
    """Every `RF-nn` the framework's own code or comments name *outside* `plans.REFUSAL_RULES`'s own text --
    not only a literal `_rf("RF-nn", ...)` call, because several codes (RF-27 through RF-30, RF-32, RF-33) are
    needs-subsystem rules raised through a different mechanism (`needs.match`'s own `code` dict, a pydantic
    `ValidationError`, `commands.py`'s own `raise ValueError(f"...RF-32...")`) and only cross-referenced by
    comment where they are actually enforced, never reproduced as the literal string `plans._rf` uses. Excluding
    `REFUSAL_RULES`'s own text matters: every key there is also a literal substring of `plans.py`, so scanning
    it too would count a documented-but-otherwise-unmentioned code as live, which proves nothing. This is a
    weaker claim than "raised": it is "named somewhere a human reading the code, not only the table, would find
    it," which is what `documented <= in_repo` below actually holds."""
    import re
    from pathlib import Path
    code = re.compile(r"\bRF-\d+\b")
    found: set[str] = set()
    pkg_root = Path(store.__file__).resolve().parent  # supervisor/
    rules_start, rules_end = _refusal_rules_literal_span()
    for py in pkg_root.rglob("*.py"):
        if "template" in py.parts:
            continue
        try:
            text = py.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if py.resolve() == Path(plans.__file__).resolve():
            text = text[:rules_start] + text[rules_end:]
        found |= set(code.findall(text))
    return found


def _refusal_rules_literal_span() -> tuple[int, int]:
    """The `(start, end)` character span of `REFUSAL_RULES = { ... }`'s own literal in `supervisor/plans.py`,
    so `_rf_codes_in_repo` can scan everything else in that file without the dict's own keys making every
    documented code trivially "found"."""
    from pathlib import Path
    text = Path(plans.__file__).read_text(encoding="utf-8")
    start = text.index("REFUSAL_RULES: dict[str, str] = {")
    end = text.index("\n}\n", start) + len("\n}\n")
    return start, end


def _rf_table_in_docs() -> set[str]:
    """The `RF-nn` column of docs/TASK_CONTRACT.md's own "Recovery plan refusal codes" table."""
    import re
    from pathlib import Path
    doc = Path(store.__file__).resolve().parent.parent / "docs" / "TASK_CONTRACT.md"
    text = doc.read_text(encoding="utf-8")
    return set(re.findall(r"^\|\s*(RF-\d+)\s*\|", text, re.MULTILINE))


def test_every_refusal_code_this_repository_can_produce_is_documented():
    """A refusal code used throughout the framework with no table of the codes anywhere in the repository
    is a reader's dead end. What is held equal here, by three independent scans that cannot pass each other
    on trust: `docs/TASK_CONTRACT.md`'s "Recovery plan refusal codes" table, `plans.REFUSAL_RULES` (the rule
    text a refusal carries), and every `RF-nn` named anywhere in `supervisor/` *outside* `REFUSAL_RULES`'s own
    text (`_rf_codes_in_repo`, which excludes exactly that dict's literal so a documented-but-otherwise-unnamed
    code cannot pass on its own say-so -- see its docstring for why some codes are named this way rather than
    by a literal `_rf("RF-nn", ...)` call). A code missing from any one of the three, or present in one but
    named or documented by none of the others, fails this test rather than a reader's later search."""
    in_repo = _rf_codes_in_repo()
    documented = _rf_table_in_docs()
    rules = set(plans.REFUSAL_RULES)
    assert in_repo == documented == rules, (
        "the three refusal-code sets disagree: "
        f"raised but not documented: {sorted(in_repo - documented)}; "
        f"documented but never raised: {sorted(documented - in_repo)}; "
        f"raised but missing from plans.REFUSAL_RULES: {sorted(in_repo - rules)}; "
        f"in plans.REFUSAL_RULES but not raised: {sorted(rules - in_repo)}; "
        f"documented but missing from plans.REFUSAL_RULES: {sorted(documented - rules)}; "
        f"in plans.REFUSAL_RULES but not documented: {sorted(rules - documented)}"
    )


# ------------------------------------------------------------------ the metacharacter clause is narrowed for the
# field paths a decision record names as prose; the control-character half, the secret scan, and every field
# the record does not name stay on the whole scan, unchanged.

PUNCT_PROSE = "read the two forms; check the [intake] queue, then `confirm` it\nand file the note"


def _codes_for(refusals, field):
    return [r["code"] for r in refusals if r["field"] == field]


def _create_task_op(task_id="T2", **fields):
    fields.setdefault("title", "t")
    fields.setdefault("objective", "o")
    fields.setdefault("owner_role", "engineer")
    fields.setdefault("cost_category", "deterministic")
    return {"op": "create_task", "task": {"id": task_id, **fields}}


def _patch_op(task="T1", **fields):
    return {"op": "patch_contract", "task": task, "fields": fields}


@pytest.mark.parametrize("op_builder, field", [
    (lambda: _create_task_op(title=PUNCT_PROSE), "task.title"),
    (lambda: _create_task_op(objective=PUNCT_PROSE), "task.objective"),
    (lambda: _create_task_op(acceptance=PUNCT_PROSE), "task.acceptance"),
    (lambda: _create_task_op(review_note=PUNCT_PROSE), "task.review_note"),
    (lambda: _create_task_op(actions=[PUNCT_PROSE]), "task.actions[0]"),
    (lambda: _create_task_op(tests=[PUNCT_PROSE]), "task.tests[0]"),
], ids=["task.title", "task.objective", "task.acceptance", "task.review_note", "task.actions[0]", "task.tests[0]"])
def test_prose_field_passes_with_ordinary_punctuation_create_task(layout, op_builder, field):
    """Each of `create_task`'s six freed field paths carries a semicolon, a bracket pair, a backtick and a line
    break together, and the plan is accepted whole: none of them is a field anything executes."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[op_builder()])
    _, refusals = plans.validate(doc, layout)
    assert refusals == [], (field, refusals)


@pytest.mark.parametrize("fields_kwargs, field", [
    ({"review_note": PUNCT_PROSE}, "fields.review_note"),
    ({"actions": [PUNCT_PROSE]}, "fields.actions[0]"),
    # "t" is `make_task`'s own default `tests` entry; `tests` is add-only (RF-16), so it joins the new one
    # rather than replacing it -- the new entry still lands at `fields.tests[1]`, still a freed path.
    ({"tests": ["t", PUNCT_PROSE]}, "fields.tests[1]"),
], ids=["fields.review_note", "fields.actions[0]", "fields.tests[1]"])
def test_prose_field_passes_with_ordinary_punctuation_patch_contract(layout, fields_kwargs, field):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[_patch_op(**fields_kwargs)])
    _, refusals = plans.validate(doc, layout)
    assert refusals == [], (field, refusals)


@pytest.mark.parametrize("field_name, expected_other_code", [
    ("title", "RF-15"), ("objective", "RF-15"), ("acceptance", "RF-16"),
], ids=["fields.title", "fields.objective", "fields.acceptance"])
def test_patch_contract_authority_fields_lose_only_the_metacharacter_refusal(layout, field_name,
                                                                             expected_other_code):
    """`fields.title`, `fields.objective` and `fields.acceptance` are on the freed list, but `patch_contract`
    already refuses all three on another ground (RF-15, RF-16) before this narrowing is ever reached -- the
    decision record says this narrowing never decides them. This is that case: the ordinary-punctuation refusal
    disappears, the authority refusal does not."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[_patch_op(**{field_name: PUNCT_PROSE})])
    _, refusals = plans.validate(doc, layout)
    field_path = f"fields.{field_name}"
    assert "RF-03" not in _codes_for(refusals, field_path), refusals
    assert expected_other_code in codes(refusals), refusals


def test_plan_reason_stays_free_of_the_metacharacter_scan(layout):
    """The plan's own `reason` was already outside the operation scan -- it is redacted, never refused, because
    the scans run per operation and `reason` is not one. This confirms that and changes nothing about it."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan()
    doc["reason"] = PUNCT_PROSE
    _, refusals = plans.validate(doc, layout)
    assert refusals == []


def _set_job_op(**fields):
    fields.setdefault("task", "T1")
    fields.setdefault("template", "t1")
    return {"op": "set_job", **fields}


@pytest.mark.parametrize("op_builder, field", [
    (lambda: _create_task_op(test_roots=[PUNCT_PROSE]), "task.test_roots[0]"),
    (lambda: _create_task_op(approval_note=PUNCT_PROSE), "task.approval_note"),
    (lambda: _create_task_op(id=PUNCT_PROSE), "task.id"),
    (lambda: _create_task_op(reviewer=[PUNCT_PROSE]), "task.reviewer[0]"),
    (lambda: _create_task_op(evidence=PUNCT_PROSE), "task.evidence"),
    (lambda: _create_task_op(owned_paths=[PUNCT_PROSE]), "task.owned_paths[0]"),
    (lambda: _patch_op(test_roots=[PUNCT_PROSE]), "fields.test_roots[0]"),
    (lambda: _set_job_op(template=PUNCT_PROSE), "template"),
    (lambda: {"op": "resume", "task": "T1", "as": PUNCT_PROSE}, "as"),
], ids=["task.test_roots[0]", "task.approval_note", "task.id", "task.reviewer[0]", "task.evidence",
        "task.owned_paths[0]", "fields.test_roots[0]", "template", "as"])
def test_executed_or_default_fields_stay_refused_for_ordinary_punctuation(layout, op_builder, field):
    """Neither a test root nor an ordinary operation field such as `approval_note` is on the freed list: each
    still carries the same semicolon-bracket-backtick-linebreak string into an RF-03 refusal at the same field
    path as before this narrowing. `id`, `reviewer[i]`, `evidence`, `owned_paths[i]`, `fields.test_roots[i]`,
    `template` and `as` are the same ground, named individually here because a reviewer found the kept list
    pinned by field, not by shape, and these seven field paths had no case of their own."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[op_builder()])
    _, refusals = plans.validate(doc, layout)
    assert "RF-03" in _codes_for(refusals, field), (field, refusals)


def test_check_command_stays_refused_for_ordinary_punctuation_in_the_value_scan(layout):
    """The full pipeline's own `checks_to_tests` normalisation moves a command that does not resolve against the
    allow-list (ordinary punctuation among the reasons it would not) out of `checks` and into `tests` before any
    refusal runs — the one recorded cause `test_prose_in_checks_is_still_normalised_not_refused` already pins —
    so a command carrying a shell operator can never reach the metacharacter clause through `validate()` at all;
    the clause is exercised directly here, at the value-scan layer, on the bare dict shape and the bare
    command-string shape `_check_tuple` also recognises. Neither `command` is on the freed list."""
    op = {"op": "create_task", "task": {"id": "T2", "title": "t", "objective": "o",
                                        "checks": [{"command": PUNCT_PROSE, "cwd": "ok"}, PUNCT_PROSE]}}
    refusals = plans._command_shaped_refusals(0, op, {}, layout)
    fields = {r.field for r in refusals}
    assert "task.checks[0].command" in fields, refusals
    assert "task.checks[1]" in fields, refusals


def test_check_cwd_stays_refused_for_ordinary_punctuation_through_validate(layout):
    """`cwd` has no analogue of `checks_to_tests`'s move: a command that *does* resolve stays in `checks`, so its
    `cwd` reaches the metacharacter clause through the public `validate()` entry point like any other kept field,
    not only through the private scan called directly. Neither is on the freed list."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[_create_task_op(checks=[{"command": "python -m pytest tests", "cwd": PUNCT_PROSE}])])
    _, refusals = plans.validate(doc, layout)
    assert "RF-03" in _codes_for(refusals, "task.checks[0].cwd"), refusals


def test_dependency_edit_stays_refused_for_ordinary_punctuation(layout):
    from tests.conftest import make_task
    make_task(layout, "T0", status="NOT_STARTED")
    make_task(layout, "T1", status="BLOCKED", deps=["T0"])
    doc = base_plan(ops=[{"op": "add_dependency", "task": "T1", "depends_on": [PUNCT_PROSE]}])
    _, refusals = plans.validate(doc, layout)
    assert "RF-03" in _codes_for(refusals, "depends_on[0]"), refusals


def test_job_argv_and_params_stay_refused_for_ordinary_punctuation(layout):
    """A job's argv is not a field path to free or keep -- `SetJobOp` forbids it structurally (RF-04) -- but the
    value scan still runs on the raw operation dict ahead of that shape check, exactly as it did before this
    narrowing. A templated parameter with no declared `type` is likewise never on the freed list."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    _write_templates(layout, {"t1": {"adapter": "process", "may_be_set_by": ["plan"], "params": {"note": {}}}})
    doc = base_plan(ops=[{"op": "set_job", "task": "T1", "template": "t1",
                         "params": {"note": PUNCT_PROSE}, "argv": [PUNCT_PROSE]}])
    _, refusals = plans.validate(doc, layout)
    assert "RF-03" in _codes_for(refusals, "argv[0]"), refusals
    assert "RF-03" in _codes_for(refusals, "params.note"), refusals


def test_declared_path_slot_stays_refused_for_ordinary_punctuation(layout):
    """A parameter declared `type: path` is freed from RF-03's path-separator clause, never from its
    metacharacter clause (`_path_param_fields`'s own docstring) -- this narrowing does not touch that
    distinction."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    _write_templates(layout, {"t1": {"adapter": "process", "may_be_set_by": ["plan"],
                                     "params": {"script": {"type": "path", "roots": ["scripts"]}}}})
    doc = base_plan(ops=[{"op": "set_job", "task": "T1", "template": "t1",
                         "params": {"script": "scripts/" + PUNCT_PROSE}}])
    _, refusals = plans.validate(doc, layout)
    assert "RF-03" in _codes_for(refusals, "params.script"), refusals


def test_nul_control_character_stays_refused_in_a_freed_and_a_kept_field(layout):
    """A control character that is not a line break or a carriage return survives this narrowing everywhere: it
    refuses `task.objective` (freed) exactly as it refuses `task.checks[0].cwd` (kept). The check's own
    `command` resolves against the allow-list so `checks_to_tests` leaves the entry in place (a NUL-bearing
    command would instead be moved to `tests`, the freed list, and prove nothing about `cwd`)."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[_create_task_op(objective="bad\x00objective",
                                         checks=[{"command": "python -m pytest tests", "cwd": "bad\x00cwd"}])])
    _, refusals = plans.validate(doc, layout)
    assert "RF-03" in _codes_for(refusals, "task.objective"), refusals
    assert "RF-03" in _codes_for(refusals, "task.checks[0].cwd"), refusals


def test_secret_shaped_value_stays_refused_in_a_freed_and_a_kept_field(layout):
    """Same shape as the control-character case above, for RF-21: the secret-shaped value lives in `cwd` so the
    check's own `command` still resolves and the entry is not moved to `tests` by normalisation."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    secret = "sk-ant-" + "a" * 24          # shaped like a credential, is none
    doc = base_plan(ops=[_create_task_op(objective=secret,
                                         checks=[{"command": "python -m pytest tests", "cwd": secret}])])
    _, refusals = plans.validate(doc, layout)
    assert "RF-21" in _codes_for(refusals, "task.objective"), refusals
    assert "RF-21" in _codes_for(refusals, "task.checks[0].cwd"), refusals
