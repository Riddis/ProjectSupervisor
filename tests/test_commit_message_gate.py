"""The commit-message job (`.github/workflows/ci.yml`) is required through the aggregator rather than advisory:
it is in `all_gates`'s own `needs`, it runs on a push as well as a pull request (no `if:` narrows it to one event),
and `all_gates`'s own run step fails when it fails - the same shape `test_lint_gate.py` already holds the lint job
to. Nothing here runs the check itself; `tests/test_commit_message_check.py` does that."""
from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

from tests.test_ci_workflow_aggregator import _discover_bash

REPO = Path(__file__).resolve().parents[1]
WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"


def load_workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_commit_messages_job_exists():
    jobs = load_workflow()["jobs"]
    assert "commit_messages" in jobs, "no job named commit_messages in .github/workflows/ci.yml"


def test_commit_messages_runs_on_a_push_not_only_a_pull_request():
    job = load_workflow()["jobs"]["commit_messages"]
    assert job.get("if") is None, (
        f"commit_messages still carries an if: condition narrowing it to one event: {job.get('if')!r}")
    # PyYAML's safe loader reads an unquoted `on:` key as the boolean True, not the string "on" - read the
    # workflow's own event triggers as text instead of relying on that key.
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "push:" in text and "pull_request:" in text


def test_all_gates_needs_commit_messages():
    workflow = load_workflow()
    assert "commit_messages" in workflow["jobs"]["all_gates"]["needs"], (
        "the commit-message job must gate the merge the same way CONTRIBUTING.md and CHANGELOG.md say it does")


def _run_step(commit_messages_result: str) -> subprocess.CompletedProcess:
    job = load_workflow()["jobs"]["all_gates"]
    run_text = None
    for step in job["steps"]:
        if "run" in step:
            run_text = step["run"]
            break
    assert run_text is not None, "all_gates has no run step to check"
    script = (
        run_text
        .replace("${{ needs.lint.result }}", "success")
        .replace("${{ needs.commit_messages.result }}", commit_messages_result)
        .replace("${{ needs.packages.result }}", "success")
        .replace("${{ needs.package.result }}", "success")
        .replace("${{ needs.packages.outputs.count }}", "9")
    )
    assert "${{" not in script, f"an unreplaced expression survived substitution: {script!r}"
    bash = _discover_bash()
    return subprocess.run([bash, "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
                           capture_output=True, text=True, check=False)


def test_all_gates_fails_when_commit_messages_fails():
    result = _run_step("failure")
    assert result.returncode != 0, "a failed commit-message job must fail the required all_gates context too"


def test_all_gates_passes_when_commit_messages_succeeds():
    result = _run_step("success")
    assert result.returncode == 0, result.stderr
