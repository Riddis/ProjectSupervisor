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


def test_template_ships_a_job_template_skeleton_with_no_recipe():
    p = REPO_ROOT / "supervisor" / "template" / "config" / "job_templates.yaml"
    assert p.exists(), "the project template carries no job-template file"
    text = p.read_text(encoding="utf-8")
    loaded = yaml.safe_load(text)
    assert not loaded, "the shipped template must be an empty skeleton, not an active recipe"
    assert "no command, no resource name" in text


def test_stuck_task_skill_names_why_not_runnable():
    text = _read("supervisor/template/_dot_claude/skills/stuck-task/SKILL.md")
    assert "why_not_runnable" in text
    assert "preflight_failed" in text


def test_task_author_skill_names_job_templates():
    text = _read("supervisor/template/_dot_claude/skills/task-author/SKILL.md")
    assert "job_templates.yaml" in text
    assert "preflight" in text
