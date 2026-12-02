"""A declared command's own writes, re-run by the verifier, were never compared with anything: the pre-existing
undeclared-write scan takes its post-delivery snapshot *before* `run_declared_tests` runs. So a
legitimate option on an allow-listed tool can overwrite or delete a file the task does not own, and verification
still returns ok. This module drives each case through `verify.verify()` itself - the real snapshot, the real
allow-list, the real subprocess - never a stand-in for any of those three.

What the post-command scan sorts changes into, once it exists: already pruned by `repo_manifest`
itself (a cache, `.venv`, or `runs/` at the walk's root) - free, untouched by this module; an addition, a path
absent from the scan's own baseline, kept when it lies inside the task's own declared scope or matches
`verification.permitted_command_writes` and refused otherwise; or a modification or a
deletion of a path the baseline already held - refused unless it matches `verification.permitted_command_writes`.
A refusal's own restoration (quarantine, then restore from git HEAD) is `loop._revert_residue`'s existing, already
tested mechanism (tests/test_residue_revert.py) consuming the same `outcome.report["residue"]` shape this scan
now also produces; one test below (`test_a_refused_write_is_undone_once_the_loop_rejects_it`) drives that mechanism
end to end for one of this module's own cases, rather than duplicating its own suite.

Whose write a change is, the last section asks at the end of the window the scan judges rather than at its start:
the roots another job owns, re-enumerated there (a neighbour dispatched after the baseline was taken is in no set
the caller could have handed over), and the supervisor's own writes ledger, read there (a repair recorded while the
commands ran is in no such set either). Both exemptions are the pre-delivery scan's own; neither is a second,
narrower idea of ownership that would charge a stranger's write to this delivery."""
from __future__ import annotations

import json
import subprocess

import pytest
import yaml

from supervisor import jobs, tasks, verify, verify_job
from supervisor.loop import Supervisor
from supervisor.store import now_iso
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


def _project_with_scope(layout, owned_paths):
    """The same project as `_project`, minus `theirs` (not needed by the two shapes this drives) and with
    `owned_paths` as given - `["."]` (exclusive) or `[]` (declared no scope at all), the two shapes
    `Task.scoped_paths()` collapses to the identical empty list."""
    (layout.root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    mine = layout.root / "mine"
    mine.mkdir()
    (mine / "test_a.py").write_text(TEST_OK, encoding="utf-8")
    make_task(layout, "T", owned_paths=owned_paths, artifacts=["mine/test_a.py"], tests=["passes"])
    return tasks.load(layout, "T")


def note_texts(layout, task_id: str) -> list[str]:
    t = tasks.load(layout, task_id)
    return [str(n.get("note") or "") for n in ((t.model_extra or {}).get("notes") or [])]


def _permit(layout, globs):
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(
        yaml.safe_dump({"verification": {"permitted_command_writes": globs}}), encoding="utf-8")


def _verify(layout, task, command, ignore=()):
    before = verify.snapshot(layout, task)
    return verify.verify(layout, task, ["mine/test_a.py"], declared_tests=[{"command": command, "exit_code": 0}],
                         before=before, require_tests=True, ignore=ignore)


def _verify_tracked(layout, task, command, during=None):
    """The same case, driven through the tracked lane (supervisor.verify_job) rather than verify()'s own
    inline run_commands=True path: the report of the pending outcome carries the pre-command baseline across,
    exactly as supervisor.loop.dispatch_verify carries it into verify_input.json for the real job.

    `during`, when given, runs after that baseline was taken and before the job starts - the window the real
    job holds open, which the loop has already stopped watching: the only moment a write by someone else can
    land inside this scan's own before/after pair."""
    before = verify.snapshot(layout, task)
    pending = verify.verify(layout, task, ["mine/test_a.py"], declared_tests=[{"command": command, "exit_code": 0}],
                            before=before, require_tests=True, run_commands=False)
    assert pending.ok is True and pending.report.get("pending_commands"), pending.detail
    layout.runs.mkdir(parents=True, exist_ok=True)         # the real job's own input also lives under runs/,
    input_path = layout.runs / "verify_input.json"         # pruned at the walk's root - never a write of its own
    input_path.write_text(json.dumps({
        "root": str(layout.root), "task_id": task.id, "commands": pending.report["pending_commands"],
        "fixed": pending.report.get("fixed") or [], "roots": [],
        "command_write_before": pending.report.get("command_write_before"),
        "command_write_ignore": pending.report.get("command_write_ignore") or [],
        "command_write_started": pending.report.get("command_write_started") or "",
        "owned_paths": task.scoped_paths(),
    }), encoding="utf-8")
    if during is not None:
        during()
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


def test_cache_dir_outside_scope_with_no_configured_glob_is_refused(layout):
    """`-o cache_dir=theirs/cache` never touches a path the baseline already held - `theirs/cache` did not exist
    before the command ran - but it is not one of the test runner's own fixed cache-folder names, it sits
    outside the task's own declared scope, and nothing in `verification.permitted_command_writes` names it: the
    addition tier now refuses it the same way a modification or a deletion outside scope already was, and the
    files that already existed in `theirs` stay untouched by the refusal itself."""
    task = _project(layout)
    outcome = _verify(layout, task, "pytest mine -o cache_dir=theirs/cache")
    assert outcome.ok is False, outcome.detail
    assert any(p.startswith("theirs/cache") for p in outcome.report.get("command_write_refused_additions", []))
    assert _theirs_bytes(layout, "b.py") == b"KEEP = 1\n"
    assert (layout.root / "theirs" / "keep.txt").exists()


def test_an_addition_inside_the_tasks_own_scope_is_kept(layout):
    """Exception: a new path the declared command creates inside the task's own declared scope is kept, never
    refused - the addition tier's scope/glob check only reaches a path outside `owned_paths`."""
    task = _project(layout)
    (layout.root / "mine" / "test_a.py").write_text(
        "import pathlib\n"
        "def test_ok():\n"
        "    pathlib.Path('mine/generated.txt').write_text('generated')\n"
        "    assert True\n", encoding="utf-8")
    outcome = _verify(layout, task, "pytest mine")
    assert outcome.ok is True, outcome.detail
    assert "mine/generated.txt" in outcome.report.get("command_write_additions", [])
    assert (layout.root / "mine" / "generated.txt").exists()


@pytest.mark.parametrize("owned_paths", [["."], []], ids=["exclusive_scope", "undeclared_scope"])
def test_an_addition_is_refused_even_when_the_tasks_own_scope_is_empty(layout, owned_paths):
    """`Task.scoped_paths()` collapses two unrelated shapes to the identical empty list - exclusive mode
    (`["."]`, the whole tree is a concurrency lock, not a declared scope) and a task that declared no
    `owned_paths` at all - and both used to grant every addition a free pass on that account alone. Whether the
    planting task "owned" the tree while it ran is irrelevant to the harm its addition can do once a LATER task
    collects it (the exact shape of `test_an_out_of_scope_addition_is_undone_before_it_can_hide_a_later_tasks_own_failure`
    below, whose own task always declares `owned_paths=["mine"]` and so never exercises either of these two
    shapes): an addition earns a pass only from a genuinely narrower `owned_paths` or a configured glob, never
    from an empty one, regardless of why it is empty."""
    task = _project_with_scope(layout, owned_paths)
    plugin = "import pathlib\npathlib.Path('planted.txt').write_text('by plugin')\n"
    (layout.root / "plant_plugin.py").write_text(plugin, encoding="utf-8")
    outcome = _verify(layout, task, "pytest mine -p plant_plugin")
    assert outcome.ok is False, outcome.detail
    assert "planted.txt" in outcome.report.get("command_write_refused_additions", [])


def test_an_addition_outside_the_tree_entirely_is_never_even_seen(layout):
    """Exception: the test runner's own temporary folder, when it sits outside the project root entirely, never
    reaches the repo-wide scan at all - that scan only ever walks the project root."""
    import tempfile
    from pathlib import Path as _Path
    task = _project(layout)
    outside = _Path(tempfile.gettempdir()) / "a-declared-tests-own-scratch-file.txt"
    (layout.root / "mine" / "test_a.py").write_text(
        "import pathlib\n"
        "def test_ok():\n"
        f"    pathlib.Path({str(outside)!r}).write_text('scratch')\n"
        "    assert True\n", encoding="utf-8")
    try:
        outcome = _verify(layout, task, "pytest mine")
        assert outcome.ok is True, outcome.detail
        assert not outcome.report.get("command_write_refused_additions")
    finally:
        outside.unlink(missing_ok=True)


def test_an_addition_outside_scope_is_kept_once_its_own_glob_is_configured(layout):
    """Exception: a configured `verification.permitted_command_writes` glob covers the addition tier too, the
    same escape a modification or a deletion outside scope already had."""
    _permit(layout, ["coverage.xml"])
    task = _project(layout)
    outcome = _verify(layout, task, "pytest mine --junitxml=coverage.xml")
    assert outcome.ok is True, outcome.detail
    assert "coverage.xml" in outcome.report.get("command_write_additions", [])
    assert (layout.root / "coverage.xml").exists()


# ---------------------------------------------------------------- the probe's plugin form, and a fifth of our own

def test_plugin_addition_outside_scope_is_now_refused(layout):
    """A loaded plugin module whose own write only ever *adds* a path (`theirs/planted.txt` did not exist
    before): the same refusal as the cache-dir case above, once nothing permits the path."""
    task = _project(layout)
    plugin = "import pathlib\npathlib.Path('theirs/planted.txt').write_text('by plugin')\n"
    (layout.root / "theirs_plugin.py").write_text(plugin, encoding="utf-8")
    outcome = _verify(layout, task, "pytest mine -p theirs_plugin")
    assert outcome.ok is False, outcome.detail
    assert "theirs/planted.txt" in outcome.report.get("command_write_refused_additions", [])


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


def test_a_kept_additions_own_note_reaches_the_owner_even_on_an_ok_outcome(layout):
    """The additions list reaches the owner either way, not only the `verification.json` report nothing else
    reads: on the `kept` branch (`outcome.ok is True`), `record_outcome`'s own note-writing line still runs,
    before the `if outcome.ok: return` a few lines below it."""
    task = _project(layout)
    (layout.root / "mine" / "test_a.py").write_text(
        "import pathlib\n"
        "def test_ok():\n"
        "    pathlib.Path('mine/generated.txt').write_text('generated')\n"
        "    assert True\n", encoding="utf-8")
    outcome = _verify(layout, task, "pytest mine")
    assert outcome.ok is True, outcome.detail
    assert "mine/generated.txt" in outcome.report.get("command_write_additions", [])

    run_dir = layout.runs / "T" / "T.a1"
    run_dir.mkdir(parents=True)
    tasks.record_delivery(layout, "T", "dg1", actor="loop", paths=["mine/test_a.py"])
    rec = {"task_id": "T", "attempt_id": "T.a1", "adapter": "python", "spec": {"run_dir": str(run_dir)}}
    Supervisor(layout, sleep_s=0).record_outcome("T", "dg1", outcome, rec, substantive=True, worker_status="COMPLETE")

    notes = note_texts(layout, "T")
    assert any("kept: mine/generated.txt" in n for n in notes), notes


def test_a_refused_additions_own_note_names_them_and_a_replay_does_not_duplicate_it(layout):
    """The `refused` branch's own note, named directly (the end-to-end revert case above never reads the note
    text at all) - and a second `record_outcome` call for the identical digest, the shape a replayed
    verification takes, must not append a second line: `command_id` keys it the same way escalation keys its
    own record (`event=delivering_attempt`)."""
    task = _project(layout)
    outcome = _verify(layout, task, "pytest mine -o cache_dir=theirs/cache")
    assert outcome.ok is False, outcome.detail

    run_dir = layout.runs / "T" / "T.a1"
    run_dir.mkdir(parents=True)
    tasks.record_delivery(layout, "T", "dg1", actor="loop", paths=["mine/test_a.py"])
    rec = {"task_id": "T", "attempt_id": "T.a1", "adapter": "python", "spec": {"run_dir": str(run_dir)}}
    sup = Supervisor(layout, sleep_s=0)
    sup.record_outcome("T", "dg1", outcome, rec, substantive=False, worker_status="FAILED")
    matches = [n for n in note_texts(layout, "T") if "refused:" in n and "theirs/cache" in n]
    assert len(matches) == 1, note_texts(layout, "T")

    sup.record_outcome("T", "dg1", outcome, rec, substantive=False, worker_status="FAILED")
    matches2 = [n for n in note_texts(layout, "T") if "refused:" in n and "theirs/cache" in n]
    assert len(matches2) == 1, note_texts(layout, "T")             # replayed, not duplicated


def test_an_out_of_scope_addition_is_undone_before_it_can_hide_a_later_tasks_own_failure(layout):
    """The addition-tier refusal's own reason to exist: left in place, a path a declared command adds outside
    its task's own scope can change what a *later* task's own declared test even collects. One task's declared
    test plants a `conftest.py` at the project root (outside its own scope, which is a subdirectory) that tells
    pytest to ignore any file whose name matches `*bad*`, plus one ordinary file in a second subdirectory it
    does not own either. Refused and reverted here exactly as any other out-of-scope write already is, so a
    second, later task whose own declared test collects a genuinely failing test in that second subdirectory
    still sees it fail, rather than finding it silently excluded by a conftest.py the first task's own test left
    behind."""
    root = layout.root
    assert _git(root, "init", "-q").returncode == 0
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "tests")
    _git(root, "config", "commit.gpgsign", "false")
    (root / "theirs").mkdir()
    (root / "theirs" / "b.py").write_bytes(b"KEEP = 1\n")
    (root / "theirs" / "test_bad.py").write_text("def test_bad():\n    assert False\n", encoding="utf-8")
    (root / ".gitignore").write_text("runs/\nstate/\n.venv/\nmine/\n", encoding="utf-8")
    _git(root, "add", "-A")
    assert _git(root, "commit", "-q", "-m", "init").returncode == 0
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (root / "mine").mkdir()
    plant = ("import pathlib\n"
            "def test_ok():\n"
            "    pathlib.Path('conftest.py').write_text(\"collect_ignore_glob = ['*bad*']\\n\")\n"
            "    pathlib.Path('theirs/extra_module.py').write_text('X = 1')\n"
            "    assert True\n")
    (root / "mine" / "test_a.py").write_text(plant, encoding="utf-8")
    make_task(layout, "T", owned_paths=["mine"], artifacts=["mine/test_a.py"], tests=["passes"])
    task_t = tasks.load(layout, "T")

    run_dir = layout.runs / "T" / "T.a1"
    run_dir.mkdir(parents=True)
    before_t = verify.snapshot(layout, task_t)
    outcome_t = verify.verify(layout, task_t, ["mine/test_a.py"],
                              declared_tests=[{"command": "pytest mine", "exit_code": 0}],
                              before=before_t, require_tests=True)
    assert outcome_t.ok is False, outcome_t.detail
    assert (root / "conftest.py").exists() and (root / "theirs" / "extra_module.py").exists()

    tasks.record_delivery(layout, "T", "dg1", actor="loop", paths=["mine/test_a.py"])
    rec_t = {"task_id": "T", "attempt_id": "T.a1", "adapter": "python", "spec": {"run_dir": str(run_dir)}}
    Supervisor(layout, sleep_s=0).record_outcome("T", "dg1", outcome_t, rec_t, substantive=False, worker_status="FAILED")
    assert not (root / "conftest.py").exists()
    assert not (root / "theirs" / "extra_module.py").exists()

    make_task(layout, "U", owned_paths=["theirs"], artifacts=["theirs/b.py"], tests=["passes"])
    task_u = tasks.load(layout, "U")
    before_u = verify.snapshot(layout, task_u)
    outcome_u = verify.verify(layout, task_u, ["theirs/b.py"],
                              declared_tests=[{"command": "pytest theirs", "exit_code": 0}],
                              before=before_u, require_tests=True)
    assert outcome_u.ok is False, outcome_u.detail


# ---------------------------------------------------------------- four control forms: same verdict today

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

def test_report_file_at_the_root_is_refused_both_as_an_addition_and_as_a_later_modification(layout):
    """A report file outside `runs/` and outside the task's own scope, with no configured glob naming it: the
    walk prunes nothing here, so the first run already refuses it as an addition outside scope, and a later run
    refuses it again as a modification of a path the baseline now holds - the opposite of the `runs/` variant
    above, which stays free on every run."""
    task = _project(layout)
    outcome = _verify(layout, task, "pytest mine --junitxml=report.xml")
    assert outcome.ok is False, outcome.detail
    assert "report.xml" in outcome.report.get("command_write_refused_additions", [])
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


def test_tracked_lane_also_refuses_an_out_of_scope_addition(layout):
    """The addition-tier refusal holds on the tracked lane too, driven through supervisor.verify_job rather
    than verify.verify()'s own inline run."""
    task = _project(layout)
    result = _verify_tracked(layout, task, "pytest mine -o cache_dir=theirs/cache")
    assert result["verification"]["ok"] is False, result["verification"]["detail"]
    assert any(p.startswith("theirs/cache")
              for p in result["verification"]["report"].get("command_write_refused_additions", []))


# ------------- whose write it is, asked at THIS end of the window: the scan judges a window that opens, not closes

def _supervisor_rewrites(layout, rel, content, actor="loop", why="residue revert"):
    """What the supervisor's own repairs do to a path no job owns (a rejected attempt's residue reverted out of
    another task's way, a settings file rewritten): record the transition, then write it - record_own_write's
    own order, so a crash between the two leaves a transition nothing took."""
    p = layout.root / rel
    verify.record_own_write(layout, rel, before=p.read_bytes() if p.exists() else None, after=content,
                            actor=actor, why=why)
    p.write_bytes(content)


def test_a_recorded_supervisor_write_inside_the_window_is_not_charged_to_this_delivery(layout):
    """The supervisor repairs tracked paths that no job owns while declared commands are running - a rejected
    attempt's residue reverted out of a neighbour's way, a settings file rewritten - and records each one in its
    own writes ledger first. Those land inside this scan's before/after pair at paths the ledger is the only
    excuse for, so the scan must read it, by the same chain the pre-delivery scan uses, rather than refuse a
    write no attempt made and revert the repair."""
    task = _project(layout)
    result = _verify_tracked(layout, task, "pytest mine",
                             during=lambda: _supervisor_rewrites(layout, "theirs/b.py", b"REVERTED\n"))
    assert result["verification"]["ok"] is True, result["verification"]["detail"]
    assert not result["verification"]["report"].get("residue")
    assert _theirs_bytes(layout, "b.py") == b"REVERTED\n"          # the repair stands; nothing undid it


def test_a_ledger_entry_for_a_different_edit_does_not_excuse_the_change_on_disk(layout):
    """The ledger excuses a chain, never a path: an entry whose own `before` is content this path never held
    (and whose `after` is not what is on disk) explains nothing, and the change is still refused."""
    task = _project(layout)

    def during():
        verify.record_own_write(layout, "theirs/b.py", before=b"never on disk\n", after=b"RECORDED\n",
                                actor="loop", why="residue revert")
        (layout.root / "theirs" / "b.py").write_bytes(b"SOMETHING ELSE\n")
    result = _verify_tracked(layout, task, "pytest mine", during=during)
    assert result["verification"]["ok"] is False
    assert "theirs/b.py" in result["verification"]["detail"]


def test_a_job_dispatched_after_the_baseline_owns_its_roots_at_scan_time(layout):
    """`ignore` is enumerated when the baseline is taken, and the window this scan judges opens there: a
    neighbour delivery dispatched afterwards is in no set the caller could have passed, so its honest work
    inside the roots it declares would be refused, reverted from HEAD and quarantined under this attempt's own
    run directory. The scan asks the store again at its own end of the window."""
    task = _project(layout)
    make_task(layout, "N", owned_paths=["theirs"])

    def during():
        jobs.write(layout, {"task_id": "N", "attempt_id": "N.a1", "adapter": "python", "phase": "RUNNING",
                            "created": now_iso(), "spec": {"kind": "delivery"}})
        (layout.root / "theirs" / "b.py").write_bytes(b"N's own work\n")
    result = _verify_tracked(layout, task, "pytest mine", during=during)
    assert result["verification"]["ok"] is True, result["verification"]["detail"]
    assert not result["verification"]["report"].get("residue")
    assert _theirs_bytes(layout, "b.py") == b"N's own work\n"


def test_a_neighbours_job_does_not_excuse_a_path_outside_the_roots_it_declares(layout):
    """The widening is the ownership rule, not an amnesty: the same live neighbour, declaring a different root,
    excuses nothing here - the write to `theirs/b.py` is still refused."""
    task = _project(layout)
    make_task(layout, "N", owned_paths=["elsewhere"])

    def during():
        jobs.write(layout, {"task_id": "N", "attempt_id": "N.a1", "adapter": "python", "phase": "RUNNING",
                            "created": now_iso(), "spec": {"kind": "delivery"}})
        (layout.root / "theirs" / "b.py").write_bytes(b"not N's to write\n")
    result = _verify_tracked(layout, task, "pytest mine", during=during)
    assert result["verification"]["ok"] is False
    assert "theirs/b.py" in result["verification"]["detail"]


def test_the_loop_carries_the_windows_own_opening_moment_into_the_job(layout, monkeypatch):
    """The tracked lane can only re-ask the ownership question for the right window if the loop tells the job
    when that window opened - carried in the job's own input file, next to the baseline it brackets."""
    task = _project(layout)
    before = verify.snapshot(layout, task)
    pending = verify.verify(layout, task, ["mine/test_a.py"], require_tests=True, run_commands=False,
                            declared_tests=[{"command": "pytest mine", "exit_code": 0}], before=before)
    run_dir = layout.runs / task.id / "T.a1"
    rec = {"task_id": task.id, "attempt_id": "T.a1", "attempt": 1,
           "spec": {"kind": "delivery", "run_dir": str(run_dir)}}
    monkeypatch.setattr(Supervisor, "dispatch", lambda self, *a, **k: {"attempt_id": "T.v1"})
    Supervisor(layout, sleep_s=0).dispatch_verify(
        task, rec, "dg1", pending.report["pending_commands"], pending.report.get("fixed") or [],
        pending.report.get("command_write_before"), pending.report.get("command_write_ignore") or [],
        pending.report.get("command_write_started") or "")
    spec = json.loads((run_dir / "verify_input.json").read_text(encoding="utf-8"))
    assert spec["command_write_started"] == pending.report["command_write_started"] != ""


def test_the_inline_lane_excuses_a_recorded_supervisor_write_too(layout):
    """Both lanes share one scan, so the ledger exemption holds on the inline path as well - driven here the way
    the probe's own plugin form drives a write (the ledger entry recorded first, the write landing while the
    declared command runs)."""
    task = _project(layout)
    verify.record_own_write(layout, "theirs/b.py", before=b"KEEP = 1\n", after=b"SUP = 1\n", actor="loop",
                            why="residue revert")
    (layout.root / "sup_plugin.py").write_text(
        "import pathlib\npathlib.Path('theirs/b.py').write_bytes(b'SUP = 1\\n')\n", encoding="utf-8")
    outcome = _verify(layout, task, "pytest mine -p sup_plugin")
    assert outcome.ok is True, outcome.detail
    assert _theirs_bytes(layout, "b.py") == b"SUP = 1\n"
