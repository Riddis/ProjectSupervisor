"""A handful of features shipped by an earlier release had their rule nowhere a reader of this repository's own
documentation would look -- only in the source, the CHANGELOG, or not at all. Each test below holds one such term
to the specific rule its reader needs, not merely to the word appearing somewhere."""
from __future__ import annotations

from pathlib import Path

import yaml

import supervisor

REPO_ROOT = Path(supervisor.__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (REPO_ROOT / rel).read_text(encoding="utf-8")


def test_job_templates_documented_with_its_rule():
    text = _read("docs/TASK_CONTRACT.md")
    assert "config/job_templates.yaml" in text
    assert "checked at the moment it is written" in text
    assert "never at dispatch" in text
    assert "job.preflight" in text
    assert "may_be_set_by" in text


def test_preflight_documented_with_its_rule():
    text = _read("docs/TASK_CONTRACT.md")
    assert "never at dispatch" in text
    assert "absent, failed, or was recorded against a different job block" in text


def test_why_not_runnable_codes_documented():
    text = _read("docs/runbooks/supervisor.md")
    codes = ["unmet_dependency", "phase_gate", "role_inactive", "lane_unregistered", "preflight_failed",
             "capacity_floor", "resource_claimed", "awaiting_review", "awaiting_approval", "needs_mismatch"]
    for code in codes:
        assert code in text, f"{code} missing from the why_not_runnable runbook entry"
    assert "idle alert" in text
    assert "Overview" in text


def test_checkpoint_retry_documented_with_its_rule():
    text = _read("docs/runbooks/supervisor.md")
    assert "checkpoint.retry" in text
    assert "own-writes ledger" in text


def test_own_writes_ledger_documented_with_its_rule():
    text = _read("docs/runbooks/supervisor.md")
    assert "own_writes.jsonl" in text
    assert "attributed to the checkpoint" in text
    assert "never charged to" in text


def test_plans_documented_with_typed_operations():
    task_contract = _read("docs/TASK_CONTRACT.md")
    architecture = _read("docs/ARCHITECTURE.md")
    assert "exactly one `resume` (always last" in task_contract
    assert "A plan's life" in architecture


def test_plan_approver_documented_with_authority_classes():
    architecture = _read("docs/ARCHITECTURE.md")
    assert "plan.approver" in architecture
    assert "class A" in architecture
    assert "class B" in architecture
    # create_task is never class A -- metering (or an over-cap duration) raises it straight to the owner class,
    # never to class A; only the four repair operations and a set_job on an existing task are class A.
    assert "`create_task` is shaping work needing one approval session (class B)" in architecture
    assert "raises that creation to the owner's own class" in architecture
    assert "`set_job` on a task the plan does not itself create is a parameter diff and applies on the spot" in architecture
    # the eight authority fields are refused outright by the validator, never routed to the owner, and no
    # operation in the closed vocabulary can touch config/routing.yaml at all.
    assert "are refused outright by the validator" in architecture
    assert "none of the six operations can touch `config/routing.yaml` at all" in architecture
    # class B has its own review dispatch now; only a class B plan with no available approver falls back to
    # the owner's own apply_plan choice.
    assert "Class B is judged by a dedicated review dispatch" in architecture
    assert "fall back to the owner's own `apply_plan` choice" in architecture


def test_resource_claim_write_check_documented_accurately():
    architecture = _read("docs/ARCHITECTURE.md")
    assert "A resource claim" in architecture
    # the claimants list binds only a plan's write; an owner write is never restricted by it.
    assert "the owner may claim any declared resource no matter what the list says" in architecture
    # the launch gate's own check is a different question (who holds it now), not the claimants list.
    assert "not who may hold this claim, but who holds it now" in architecture


def test_claims_documented_with_their_rule():
    text = _read("docs/TASK_CONTRACT.md")
    assert "may_be_claimed_by" in text
    assert "resource_claimed" in text


def test_typed_choices_documented_with_their_rule():
    text = _read("docs/TASK_CONTRACT.md")
    assert "choices_digest" in text
    assert "never prose a caller writes beside it" in text


def test_architecture_describes_this_heads_job_plan_and_claim_paths():
    text = _read("docs/ARCHITECTURE.md")
    assert "preflight.resolve_for_launch" in text
    assert "A plan's life" in text
    assert "A resource claim" in text
    assert "plans.py" in text
    assert "why_not_runnable.py" in text
    # the claim path resolves through these three too; the modules table should say so.
    assert "capabilities.py" in text
    assert "timeouts.py" in text
    assert "leases.py" in text
    # the job_templates.yaml row must agree with its own fuller rule below, not contradict it.
    assert "shipped by the template, is a commented, empty skeleton with no project's recipe in it" in text


def test_template_ships_a_job_template_skeleton_with_no_recipe():
    p = REPO_ROOT / "supervisor" / "template" / "config" / "job_templates.yaml"
    assert p.exists(), "the project template carries no job-template file"
    text = p.read_text(encoding="utf-8")
    loaded = yaml.safe_load(text)
    assert not loaded, "the shipped template must be an empty skeleton, not an active recipe"
    assert "no command, no resource name" in text


def test_template_skeleton_loads_as_no_templates_not_an_error(layout):
    """A comment-only job_templates.yaml must load exactly like a missing file: a fresh project ships the
    skeleton verbatim, and nothing in it is a command/python a project ever runs, so templates.load() must
    never raise against it."""
    from supervisor import templates

    skeleton = (REPO_ROOT / "supervisor" / "template" / "config" / "job_templates.yaml").read_text(encoding="utf-8")
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "job_templates.yaml").write_text(skeleton, encoding="utf-8")
    assert templates.load(layout) == {}


def test_stuck_task_skill_names_why_not_runnable():
    text = _read("supervisor/template/_dot_claude/skills/stuck-task/SKILL.md")
    assert "why_not_runnable" in text
    assert "preflight_failed" in text


def test_task_author_skill_names_job_templates():
    text = _read("supervisor/template/_dot_claude/skills/task-author/SKILL.md")
    assert "job_templates.yaml" in text
    assert "preflight" in text


def test_declared_write_check_documents_its_two_stated_limits():
    """The declared-write check's own section states, as a framework rule, that a test_roots entry outside
    the project is not scanned at all, and that an addition it keeps inside the task's own scope still never
    becomes part of the reviewed delivery itself."""
    text = " ".join(_read("docs/TASK_CONTRACT.md").split())
    assert "not scanned by this check at all" in text
    assert "protected by its own commits, review and CI" in text
    assert "kept without becoming part of the reviewed delivery itself" in text
    assert "the owner is told once" in text


def test_record_digests_documented_with_its_rule():
    text = " ".join(_read("docs/TASK_CONTRACT.md").split())
    assert "Record digests (2.12.1)" in text
    assert "record_digests" in text
    assert "absence alone is never, by itself, a reason to refuse" in text
