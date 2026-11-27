"""The launch gate's dependency rule already holds a delivery, an automatic revision and the stall sweep alike
when a task's dependency is unmet (`gate.check`, mirrored in `Supervisor._ensure_in_progress`); the same phase
rule exists only in `tasks.eligible()`. A delivery record queued while a task's phase was open still launches
once the gate that phase needs is failed; an automatic revision queued the same way does too; and the stall
sweep relaunches a FAILED task sitting in a phase that was never open at all.

Separately, the write-time and launch-time preflight for a `process`/`python` job binds only when the job block
itself spells out `adapter`. A job that leaves `adapter` unset and reaches a `process`/`python` lane only
through the cost-category mapping is never preflighted at write time and never bound by the launch gate at
dispatch time either, so a command that would fail every other adapter-spelled job the same shape launches
unchecked."""
import time

import yaml

from supervisor import escalation, gate, gates, jobs, scheduler, tasks, testing
from supervisor.loop import Supervisor
from supervisor.models.task import TaskStatus
from tests.conftest import make_task


def test_gate_refuses_a_delivery_whose_phase_is_not_open(layout):
    make_task(layout, "T", phase=1, owned_paths=["x"])          # phase 1 needs G0, which starts OPEN (not PASSED)
    task = tasks.load(layout, "T")
    reason = gate.check(layout, task, "claude_cli", "delivery", [])
    assert reason is not None and "phase" in reason


def test_gate_does_not_refuse_a_diagnosis_while_the_phase_is_not_open(layout):
    make_task(layout, "T", phase=1, owned_paths=["x"])
    task = tasks.load(layout, "T")
    assert gate.check(layout, task, "claude_cli", "diagnosis", []) is None


def test_a_queued_delivery_does_not_launch_once_the_gate_its_phase_needed_is_failed(layout):
    gates.set_status(layout, "G0", "PASSED", ["e"], actor="owner")
    make_task(layout, "T", phase=1, owned_paths=["out"], artifacts=["out/a.txt"])
    rec = jobs.write(layout, {"attempt_id": "T.a1.s1", "task_id": "T", "adapter": "claude_cli",
                             "phase": "PREPARED", "spec": {"kind": "delivery"}, "deferred_until": 0})
    gates.set_status(layout, "G0", "FAILED", actor="owner")       # the owner closes the phase after queuing
    with testing.lane(testing.FakeLane("claude_cli", artifacts=["out/a.txt"])) as fake:
        launched = Supervisor(layout, sleep_s=0).launch(rec)
    assert launched["phase"] == "PREPARED"
    assert fake.submitted == []
    assert tasks.load(layout, "T").status != TaskStatus.IN_PROGRESS      # never flipped by a refused launch


def test_an_automatic_revision_does_not_launch_while_its_phase_is_not_open(layout):
    make_task(layout, "T", phase=1, owned_paths=["x"])
    tasks.set_status(layout, "T", "IN_PROGRESS")
    tasks.set_status(layout, "T", "FAILED")
    with testing.lane(testing.FakeLane("claude_cli", artifacts=["x"])) as fake:
        sup = Supervisor(layout, sleep_s=0)
        rec = escalation.dispatch_revision(sup, tasks.load(layout, "T"), "verification", "missing artifacts", False)
        sup.reconcile()
    assert fake.submitted == []
    assert jobs.read(layout, rec["attempt_id"])["phase"] == "PREPARED"


def test_the_stall_sweep_does_not_relaunch_a_failed_task_whose_phase_never_opened(layout):
    make_task(layout, "T", phase=1, owned_paths=["x"])
    tasks.set_status(layout, "T", "IN_PROGRESS")
    tasks.set_status(layout, "T", "FAILED")
    with testing.lane(testing.FakeLane("claude_cli", artifacts=["x"])) as fake:
        sup = Supervisor(layout, sleep_s=0)
        sup.once()
        assert fake.submitted == []                       # nothing eligible: the phase is not open
        sup.sweep_stalled(now=time.time() + 10 * 3600)
        sup.once()
    assert fake.submitted == []
    assert tasks.load(layout, "T").status == TaskStatus.FAILED


def test_a_job_resolved_onto_process_through_the_cost_mapping_is_preflighted_like_one_that_spells_it(layout):
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(
        yaml.safe_dump({"cost_lanes": {"deterministic": "process"}}), encoding="utf-8")
    make_task(layout, "P1", cost_category="deterministic", artifacts=["x"],
             job={"adapter": "process", "argv": ["no_such_binary_zzz", "--x"]})
    make_task(layout, "P2", cost_category="deterministic", artifacts=["x"],
             job={"argv": ["no_such_binary_zzz", "--x"]})          # same work, adapter left for cost_lanes to pick
    for tid in ("P1", "P2"):
        task = tasks.load(layout, tid)
        name = scheduler.adapter_name(task, layout)
        assert name == "process"
        reason = gate.check(layout, task, name, "delivery", [])
        assert reason is not None and "executable_not_allowed" in reason
