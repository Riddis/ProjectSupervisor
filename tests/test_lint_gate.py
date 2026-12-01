"""The error-class lint gate: `ruff check --select F` (unused imports, redefinitions, unused variables and their
pyflakes neighbours) must run to completion over the whole repository and report nothing, and a CI job must
actually run it. Before this: no `extend-exclude` on the two scaffold folders a new project or plugin copies
verbatim (one of them carries a `pyproject.toml` with `{{ }}` template placeholders, not valid TOML, so ruff's own
config discovery crashes outright the moment it walks into that folder with no selection or exclusion narrow
enough to dodge it) and no lint job in the workflow at all - a gate that cannot run is not a gate."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"


def _ruff_check_select_f() -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "ruff", "check", "--select", "F", "."],
                          cwd=REPO, capture_output=True, text=True, check=False)


def test_ruff_check_runs_to_completion_over_the_repository():
    """A crash (ruff's own exit code 2, a config/parse error) is never acceptable, whatever the finding count -
    the scaffold folders must be excluded from the walk so the tool itself can finish."""
    result = _ruff_check_select_f()
    assert result.returncode != 2, (
        f"ruff crashed instead of linting (exit {result.returncode}): {result.stderr or result.stdout}"
    )


def test_ruff_check_select_f_reports_no_finding():
    """Once the gate is real, it must actually be clean: every unused-import, redefinition and unused-variable
    finding is cleared, not merely made invisible by an exclusion wider than the two scaffold folders."""
    result = _ruff_check_select_f()
    assert result.returncode == 0, f"ruff --select F still reports findings:\n{result.stdout}"


def test_ci_workflow_has_a_lint_job_on_the_f_selection():
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    lint_jobs = [job for job in jobs.values()
                if any("ruff" in str(step.get("run", "")) and "--select" in str(step.get("run", "")) and "F" in
                       str(step.get("run", "")).split() for step in job.get("steps", []))]
    assert lint_jobs, "no CI job runs `ruff check --select F` - a gate that cannot run is not a gate"
    job = lint_jobs[0]
    assert "timeout-minutes" in job, "the lint job needs a bounded timeout like every other job in this workflow"


def test_ci_workflow_installs_ruff_at_a_pinned_version():
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    install_runs = [str(step.get("run", "")) for job in jobs.values() for step in job.get("steps", [])
                    if "pip install" in str(step.get("run", "")) and "ruff" in str(step.get("run", ""))]
    assert install_runs, "no step installs ruff at all"
    for run in install_runs:
        assert "ruff==" in run, f"ruff is not pinned to an exact version: {run!r}"
        assert ">=" not in run and "~=" not in run, f"ruff still accepts a range: {run!r}"


def test_ci_workflow_requires_lint_in_the_all_gates_aggregator():
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert "lint" in workflow["jobs"]["all_gates"]["needs"], (
        "the lint job must gate the merge the same way the workflow's own comment says every check does")
