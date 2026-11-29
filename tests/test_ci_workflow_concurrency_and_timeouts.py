"""Two holes in `.github/workflows/ci.yml` found by an external review of its own text, both read straight off
the committed YAML rather than exercised by a real run:

- no top-level `concurrency` group, so a superseded push (a second push to the same branch or pull request before
  the first run finishes) leaves every job from the superseded run going instead of cancelling it;
- no `timeout-minutes` on any job, so a hung step holds its runner for the platform's own multi-hour default
  instead of failing in a bounded time.

The fix: a `concurrency` group keyed on the ref, with `cancel-in-progress` true only for a pull request (a branch
push's own superseded run is replaced in place by a later commit on the same branch, so it is left to finish; a
pull request's superseded run is redundant the moment a newer one starts and is cancelled); and a
`timeout-minutes` on every job, with the suite - the only job running the full test suite - carrying the longest
one."""
from __future__ import annotations

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"


def load_workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_concurrency_group_cancels_a_superseded_pull_request_but_not_a_branch_push():
    workflow = load_workflow()
    concurrency = workflow.get("concurrency")
    assert concurrency is not None, (
        "no top-level concurrency group: a superseded push leaves every job from the earlier run going"
    )
    assert concurrency["group"] == "ci-${{ github.ref }}"
    assert concurrency["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"


def test_every_job_has_a_timeout_and_the_suite_carries_the_longest_one():
    jobs = load_workflow()["jobs"]
    timeouts = {}
    for name, job in jobs.items():
        assert "timeout-minutes" in job, (
            f"{name}: no timeout-minutes - a hung step here holds a runner for the platform default instead of "
            "failing in a bounded time"
        )
        value = job["timeout-minutes"]
        assert isinstance(value, int) and value > 0, f"{name}: timeout-minutes must be a positive number"
        timeouts[name] = value
    assert timeouts["suite"] == max(timeouts.values()), (
        "the suite runs the full test suite and must carry the longest timeout of any job"
    )
    assert timeouts["suite"] > timeouts["package"], (
        "the suite's timeout must exceed the package legs' - the suite is the longer-running job"
    )
