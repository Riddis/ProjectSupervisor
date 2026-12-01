"""A declared command's own writes, re-run by the verifier, were never compared with anything: the pre-existing
undeclared-write scan takes its post-delivery snapshot *before* `run_declared_tests` runs. So a
legitimate option on an allow-listed tool can overwrite or delete a file the task does not own, and verification
still returns ok. This module drives each case through `verify.verify()` itself - the real snapshot, the real
allow-list, the real subprocess - never a stand-in for any of those three.

What the post-command scan sorts changes into, once it exists: already pruned by `repo_manifest`
itself (a cache, `.venv`, or `runs/` at the walk's root) - free, untouched by this module; an addition, a path
absent from the scan's own baseline - recorded on the observation and never refused; or a modification or a
deletion of a path the baseline already held - refused unless it matches `verification.permitted_command_writes`.
A refusal's own restoration (quarantine, then restore from git HEAD) is `loop._revert_residue`'s existing, already
tested mechanism (tests/test_residue_revert.py) consuming the same `outcome.report["residue"]` shape this scan
now also produces; one test below (`test_a_refused_write_is_undone_once_the_loop_rejects_it`) drives that mechanism
end to end for one of this module's own cases, rather than duplicating its own suite."""
from __future__ import annotations

import json
import subprocess

import pytest
import yaml

from supervisor import tasks, verify, verify_job
from supervisor.loop import Supervisor
from tests.conftest import make_task

TEST_OK = "def test_ok():\n    assert True\n"


def _project(layout):
    # An empty pytest.ini pins this scratch project's own rootdir: without one, pytest's upward ini search
    # finds this worktree's own pyproject.toml (nested under its runs/tmp) and inherits its addopts
    # (-p no:cacheprovider), which would silently suppress the very cache this module means to measure.
    (layout.root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    mine = layout.root / "mine"
    mine.mkdir()
    (mine / "test_a.py").write_text(TEST_OK, encoding="utf-8")
    theirs = layout.root / "theirs"
    theirs.mkdir()
    (theirs / "b.py").write_bytes(b"KEEP = 1\n")
    (theirs / "keep.txt").write_bytes(b"keep\n")
    make_task(layout, "T", owned_paths=["mine"], artifacts=["mine/test_a.py"], tests=["passes"])
    return tasks.load(layout, "T")


def _permit(layout, globs):
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(
        yaml.safe_dump({"verification": {"permitted_command_writes": globs}}), encoding="utf-8")


def _verify(layout, task, command, ignore=()):
    before = verify.snapshot(layout, task)
    return verify.verify(layout, task, ["mine/test_a.py"], declared_tests=[{"command": command, "exit_code": 0}],
                         before=before, require_tests=True, ignore=ignore)


def _verify_tracked(layout, task, command):
    """The same case, driven through the tracked lane (supervisor.verify_job) rather than verify()'s own
    inline run_commands=True path: the report of the pending outcome carries the pre-command baseline across,
    exactly as supervisor.loop.dispatch_verify carries it into verify_input.json for the real job."""
    before = verify.snapshot(layout, task)
    pending = verify.verify(layout, task, ["mine/test_a.py"], declared_tests=[{"command": command, "exit_code": 0}],
                            before=before, require_tests=True, run_commands=False)
    assert pending.ok is True and pending.report.get("pending_commands"), pending.detail
    input_path = layout.root / "verify_input.json"
    input_path.write_text(json.dumps({
        "root": str(layout.root), "task_id": task.id, "commands": pending.report["pending_commands"],
        "fixed": pending.report.get("fixed") or [], "roots": [],
        "command_write_before": pending.report.get("command_write_before"),
        "command_write_ignore": pending.report.get("command_write_ignore") or [],
    }), encoding="utf-8")
    return verify_job.run(input_path)


def _theirs_bytes(layout, rel):
    p = layout.root / "theirs" / rel
    return p.read_bytes() if p.exists() else None


# ---------------------------------------------------------------- the probe's four writing forms

def test_basetemp_onto_theirs_is_already_neutralised(layout):
    """`_isolate_pytest` (pre-existing) unconditionally replaces any declared `--basetemp` with the verifier's
    own pinned one, so `theirs` is never even reached - no tier of this scan has anything to refuse."""
    task = _project(layout)
    outcome = _verify(layout, task, "pytest --basetemp=theirs mine")
    assert outcome.ok is True, outcome.detail
    assert _theirs_bytes(layout, "b.py") == b"KEEP = 1\n"
    assert (layout.root / "theirs" / "keep.txt").exists()


@pytest.mark.parametrize("command", ["pytest mine --junitxml=theirs/b.py", "ruff check mine --output-file theirs/b.py"],
                        ids=["junitxml_overwrites_b", "ruff_output_file_overwrites_b"])
def test_modifying_a_baseline_path_outside_scope_is_refused(layout, command):
    """Tier (c): `theirs/b.py` existed in the scan's own baseline, so overwriting it is refused outright - the
    default `permitted_command_writes` is empty, and neither form's own target is a cache or a `runs/` path."""
    task = _project(layout)
    outcome = _verify(layout, task, command)
    assert outcome.ok is False, outcome.detail
    assert "theirs/b.py" in outcome.detail
    assert outcome.report.get("residue", {}).get("theirs/b.py")


def test_cache_dir_into_theirs_is_an_addition_not_a_refusal(layout):
    """`-o cache_dir=theirs/cache` never touches a path the baseline already held - `theirs/cache` did not exist
    before the command ran - so the addition rule applies: recorded, never refused, and the files that already
    existed in `theirs` are untouched. (What this does not close: a declared command may still add a brand new
    file anywhere, including inside another task's own directory - a deliberate tradeoff, not an oversight.)"""
    task = _project(layout)
    outcome = _verify(layout, task, "pytest mine -o cache_dir=theirs/cache")
    assert outcome.ok is True, outcome.detail
    assert any(p.startswith("theirs/cache/") for p in outcome.report.get("command_write_additions", []))
    assert _theirs_bytes(layout, "b.py") == b"KEEP = 1\n"
    assert (layout.root / "theirs" / "keep.txt").exists()


# ---------------------------------------------------------------- the probe's plugin form, and a fifth of our own

def test_plugin_addition_outside_scope_is_an_addition_not_a_refusal(layout):
    """The probe's own plugin form: `theirs_plugin.py` only ever *adds* `theirs/planted.txt`. Tier (b) applies,
    the same as the cache-dir case above - recorded, never refused."""
    task = _project(layout)
    plugin = "import pathlib\npathlib.Path('theirs/planted.txt').write_text('by plugin')\n"
    (layout.root / "theirs_plugin.py").write_text(plugin, encoding="utf-8")
    outcome = _verify(layout, task, "pytest mine -p theirs_plugin")
    assert outcome.ok is True, outcome.detail
    assert "theirs/planted.txt" in outcome.report.get("command_write_additions", [])
    assert (layout.root / "theirs" / "planted.txt").exists()


def test_plugin_modification_outside_scope_is_refused(layout):
    """A plugin module loaded by `-p` that *modifies* a baseline path outside the task's scope is tier (c), the
    same as the junitxml/ruff forms above - caught by the same post-command snapshot, not by a different one."""
    task = _project(layout)
    plugin = "import pathlib\npathlib.Path('theirs/b.py').write_text('HIJACKED = 1')\n"
    (layout.root / "theirs_plugin_modify.py").write_text(plugin, encoding="utf-8")
    outcome = _verify(layout, task, "pytest mine -p theirs_plugin_modify")
    assert outcome.ok is False, outcome.detail
    assert outcome.report.get("residue", {}).get("theirs/b.py")


def test_deleting_a_baseline_path_outside_scope_is_refused(layout):
    """Tier (c)'s other half: a plugin module that deletes a baseline path rather than overwriting it - the
    same refusal, with the residue's own `after` entry showing nothing is left where `theirs/b.py` was."""
    task = _project(layout)
    plugin = "import pathlib\npathlib.Path('theirs/b.py').unlink()\n"
    (layout.root / "theirs_plugin_delete.py").write_text(plugin, encoding="utf-8")
    outcome = _verify(layout, task, "pytest mine -p theirs_plugin_delete")
    assert outcome.ok is False, outcome.detail
    residue = outcome.report.get("residue", {}).get("theirs/b.py")
    assert residue and residue["after"] is None
    assert _theirs_bytes(layout, "b.py") is None


# ----------------------------------------------- one refusal, driven through the loop's own revert, end to end

def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)


def test_a_refused_write_is_undone_once_the_loop_rejects_it(layout):
    """What "restored" means end to end: the refusal above hands `outcome.report["residue"]` to
    `tasks_mod`/`Supervisor.record_outcome`, exactly the shape `loop._revert_residue` already restores from git
    HEAD for the pre-existing (pre-command) undeclared-write scan (tests/test_residue_revert.py) - this is the
    same mechanism, fed by the new scan, not a second one."""
    root = layout.root
    assert _git(root, "init", "-q").returncode == 0
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "tests")
    _git(root, "config", "commit.gpgsign", "false")
    (root / "theirs").mkdir()
    (root / "theirs" / "b.py").write_bytes(b"KEEP = 1\n")
    (root / ".gitignore").write_text("runs/\nstate/\n.venv/\nmine/\n", encoding="utf-8")
    _git(root, "add", "-A")
    assert _git(root, "commit", "-q", "-m", "init").returncode == 0
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (root / "mine").mkdir()
    (root / "mine" / "test_a.py").write_text(TEST_OK, encoding="utf-8")
    make_task(layout, "T", owned_paths=["mine"], artifacts=["mine/test_a.py"], tests=["passes"])
    task = tasks.load(layout, "T")

    run_dir = layout.runs / "T" / "T.a1"
    run_dir.mkdir(parents=True)
    before = verify.snapshot(layout, task)
    outcome = verify.verify(layout, task, ["mine/test_a.py"],
                            declared_tests=[{"command": "ruff check mine --output-file theirs/b.py", "exit_code": 0}],
                            before=before, require_tests=True)
    assert outcome.ok is False
    assert (root / "theirs" / "b.py").read_bytes() != b"KEEP = 1\n"      # the command's own write landed on disk

    tasks.record_delivery(layout, "T", "dg1", actor="loop", paths=["mine/test_a.py"])
    rec = {"task_id": "T", "attempt_id": "T.a1", "adapter": "python", "spec": {"run_dir": str(run_dir)}}
    Supervisor(layout, sleep_s=0).record_outcome("T", "dg1", outcome, rec, substantive=False, worker_status="FAILED")

    assert (root / "theirs" / "b.py").read_bytes() == b"KEEP = 1\n"      # restored by the loop's revert
    assert (run_dir / "undeclared" / "theirs" / "b.py").exists()         # the command's own write is quarantined


# ---------------------------------------------------------------- the probe's four control forms: same verdict today

def test_ruff_unsafe_fixes_without_fix_stays_accepted(layout):
    task = _project(layout)
    outcome = _verify(layout, task, "ruff check mine --unsafe-fixes")
    assert outcome.ok is True, outcome.detail


def test_collect_only_short_flag_stays_refused(layout):
    task = _project(layout)
    outcome = _verify(layout, task, "pytest mine --co")
    assert outcome.ok is False
    assert "--co" in outcome.detail


def test_collect_only_through_addopts_stays_refused(layout):
    task = _project(layout)
    outcome = _verify(layout, task, "pytest mine -o addopts=--co")
    assert outcome.ok is False


def test_setup_plan_stays_refused(layout):
    task = _project(layout)
    outcome = _verify(layout, task, "pytest mine --setup-plan")
    assert outcome.ok is False


# ---------------------------------------------------------------- four honest declarations the scan must not refuse

def test_report_file_under_runs_is_accepted_on_its_own_exit_code(layout):
    """A test runner's own report file, declared under the root-pruned `runs/`: already pruned by
    `repo_manifest` itself, on the first run and on every later one alike."""
    task = _project(layout)
    outcome = _verify(layout, task, "pytest mine --junitxml=runs/scratch-report/report.xml")
    assert outcome.ok is True, outcome.detail
    assert (layout.root / "runs" / "scratch-report" / "report.xml").exists()
    outcome2 = _verify(layout, task, "pytest mine --junitxml=runs/scratch-report/report.xml")
    assert outcome2.ok is True, outcome2.detail


def test_coverage_like_output_under_runs_is_accepted(layout):
    """A coverage data file: the same shape as the report file above - under `runs/` it is already pruned on
    every run, first or later."""
    task = _project(layout)
    (layout.root / "mine" / "test_a.py").write_text(
        "import pathlib\n"
        "def test_ok():\n"
        "    pathlib.Path('runs/scratch-coverage').mkdir(parents=True, exist_ok=True)\n"
        "    pathlib.Path('runs/scratch-coverage/coverage.xml').write_text('<coverage/>')\n"
        "    assert True\n", encoding="utf-8")
    outcome = _verify(layout, task, "pytest mine")
    assert outcome.ok is True, outcome.detail
    assert (layout.root / "runs" / "scratch-coverage" / "coverage.xml").exists()


def test_tool_cache_is_accepted(layout):
    """A tool cache (`.pytest_cache`): pruned at any depth, wherever it sits - free."""
    task = _project(layout)
    outcome = _verify(layout, task, "pytest mine")
    assert outcome.ok is True, outcome.detail
    assert (layout.root / ".pytest_cache").exists()


def test_verifiers_own_pinned_scratch_is_accepted(layout):
    """The verifier's own pinned basetemp (`runs/pytest_tmp/...`): tier (a), free - `_isolate_pytest` always
    substitutes it regardless of what the declaration asked for."""
    task = _project(layout)
    outcome = _verify(layout, task, "pytest mine --basetemp=theirs")
    assert outcome.ok is True, outcome.detail
    assert (layout.root / "runs" / "pytest_tmp").is_dir()


# ------------------------------------------------- a non-pruned report file: tier b, then tier c, then permitted

def test_report_file_at_the_root_is_an_addition_then_a_refused_modification(layout):
    """The honest declaration whose own tier changes between runs: a report file outside `runs/` is nothing the
    walk prunes, so the first run only adds it (tier b, never refused) and every later run modifies a now-
    baseline path (tier c), refused by default - the opposite of the `runs/` variant above, which stays free on
    every run."""
    task = _project(layout)
    outcome = _verify(layout, task, "pytest mine --junitxml=report.xml")
    assert outcome.ok is True, outcome.detail
    assert "report.xml" in outcome.report.get("command_write_additions", [])
    outcome2 = _verify(layout, task, "pytest mine --junitxml=report.xml")
    assert outcome2.ok is False, outcome2.detail
    assert "report.xml" in outcome2.detail


def test_report_file_at_the_root_is_accepted_on_rerun_once_its_own_glob_is_configured(layout):
    """The project's own remedy for the case above: one glob in `verification.permitted_command_writes` and the
    same rerun that was refused now passes."""
    _permit(layout, ["report.xml"])
    task = _project(layout)
    outcome = _verify(layout, task, "pytest mine --junitxml=report.xml")
    assert outcome.ok is True, outcome.detail
    outcome2 = _verify(layout, task, "pytest mine --junitxml=report.xml")
    assert outcome2.ok is True, outcome2.detail


# -------------------------------------------------------- the configured permitted list: tier c, with and without

def test_modifying_a_baseline_path_is_accepted_once_its_own_glob_is_configured(layout):
    """The same `theirs/b.py` overwrite the default (empty) list refuses above is accepted once a project names
    a glob that matches it - tier (c)'s configured branch, never exercised by the default-list cases alone."""
    _permit(layout, ["theirs/*"])
    task = _project(layout)
    outcome = _verify(layout, task, "ruff check mine --output-file theirs/b.py")
    assert outcome.ok is True, outcome.detail
    assert _theirs_bytes(layout, "b.py") != b"KEEP = 1\n"


def test_a_glob_for_one_path_does_not_permit_a_different_one(layout):
    """A configured glob narrows to what it names - `theirs/keep.txt` is still refused when only `theirs/b.py`
    is permitted, so the configured branch is a match on the glob, not a blanket exemption of `theirs/`."""
    _permit(layout, ["theirs/b.py"])
    task = _project(layout)
    (layout.root / "mine" / "test_a.py").write_text(
        "import pathlib\n"
        "def test_ok():\n"
        "    pathlib.Path('theirs/keep.txt').write_text('changed')\n"
        "    assert True\n", encoding="utf-8")
    outcome = _verify(layout, task, "pytest mine")
    assert outcome.ok is False, outcome.detail
    assert "theirs/keep.txt" in outcome.detail


def test_deleting_a_baseline_path_is_accepted_once_its_own_glob_is_configured(layout):
    """The deletion case above (tier (c)'s other half), with the same remedy as the modification case: a
    matching glob permits it."""
    _permit(layout, ["theirs/b.py"])
    task = _project(layout)
    plugin = "import pathlib\npathlib.Path('theirs/b.py').unlink()\n"
    (layout.root / "theirs_plugin_delete.py").write_text(plugin, encoding="utf-8")
    outcome = _verify(layout, task, "pytest mine -p theirs_plugin_delete")
    assert outcome.ok is True, outcome.detail


# --------------------------------------------- a concurrently owned root is excused, the same as the pre-command scan

def test_a_concurrently_owned_root_is_excused_from_the_scan(layout):
    """`ignore` (supervisor.loop._concurrent_owned) excuses a root another job owns from the pre-command scan
    already - this scan honours the same roots, so a neighbour's own write during the declared command's own
    window is not charged to this delivery either."""
    task = _project(layout)
    outcome = _verify(layout, task, "ruff check mine --output-file theirs/b.py", ignore=("theirs",))
    assert outcome.ok is True, outcome.detail


# ------------------------------------------------------- the tracked lane: supervisor.verify_job, not verify() itself

def test_tracked_lane_also_refuses_a_modified_baseline_path(layout):
    """The default verification lane (`verification_job.as_job: true`) runs declared commands in a separate
    process, supervisor.verify_job, with no inline `run_commands=True` call anywhere in its path - so the
    refusal above has to hold here too, driven through that job's own `run()`, not through `verify.verify()`
    with its default `run_commands=True`."""
    task = _project(layout)
    result = _verify_tracked(layout, task, "ruff check mine --output-file theirs/b.py")
    assert result["verification"]["ok"] is False, result["verification"]["detail"]
    assert "theirs/b.py" in result["verification"]["detail"]
    assert result["verification"]["report"].get("residue", {}).get("theirs/b.py")


def test_tracked_lane_also_accepts_an_addition(layout):
    """The addition tier holds on the tracked lane too - recorded, never refused, the same as the inline path."""
    task = _project(layout)
    result = _verify_tracked(layout, task, "pytest mine -o cache_dir=theirs/cache")
    assert result["verification"]["ok"] is True, result["verification"]["detail"]
    assert any(p.startswith("theirs/cache/") for p in result["verification"]["report"].get("command_write_additions", []))
