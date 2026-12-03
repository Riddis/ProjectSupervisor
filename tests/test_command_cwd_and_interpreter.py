"""A declared command's `cwd` must lie inside the task's own `test_roots`, and the interpreter is chosen
by the verifier (that directory's `.venv` if it has one, else the supervisor's own) — never by what the command's
own argv[0] spells. Invented directories throughout: "widget-lib" is not a real project."""
import os
import sys
import types
from pathlib import Path

from supervisor import packets, tasks, verify
from tests.conftest import make_task


def _other_checkout(tmp_path) -> Path:
    other = tmp_path.parent / "widget-lib"
    other.mkdir(exist_ok=True)
    (other / "tests").mkdir(exist_ok=True)
    (other / "tests" / "test_widget.py").write_text("def test_only_here():\n    assert True\n", encoding="utf-8")
    return other


def test_a_command_with_cwd_inside_test_roots_runs_there(layout, tmp_path):
    other = _other_checkout(tmp_path)
    command = f"{sys.executable} -m pytest -p no:cacheprovider tests/test_widget.py"
    ok, results = verify.run_declared_tests(layout.root, [{"command": command, "cwd": str(other)}],
                                            roots=(str(other),))
    assert ok is True and results[0]["exit_code"] == 0


def test_the_same_command_without_cwd_fails_as_it_does_today(layout, tmp_path):
    other = _other_checkout(tmp_path)
    command = f"{sys.executable} -m pytest -p no:cacheprovider tests/test_widget.py"
    ok, results = verify.run_declared_tests(layout.root, [{"command": command}], roots=(str(other),))
    assert ok is False


def test_a_cwd_outside_test_roots_is_refused_and_never_run(layout, tmp_path):
    outside = tmp_path.parent / "not-allowed"
    outside.mkdir(exist_ok=True)
    marker = outside / "ran.txt"
    command = f"{sys.executable} -m ruff check ."            # an allowed command; only its cwd is the problem
    ok, results = verify.run_declared_tests(layout.root, [{"command": command, "cwd": str(outside)}], roots=())
    assert ok is False
    assert "test_roots" in results[0]["error"]
    assert str(layout.root) in results[0]["error"]
    assert results[0]["exit_code"] is None
    assert not marker.exists()


def test_cwd_venv_interpreter_is_preferred_when_present(tmp_path):
    cwd = tmp_path / "proj"
    venv_bin = cwd / ".venv" / ("Scripts" if os.name == "nt" else "bin")
    venv_bin.mkdir(parents=True)
    py = venv_bin / ("python.exe" if os.name == "nt" else "python")
    py.write_text("")
    assert verify._cwd_interpreter(cwd) == str(py)


def test_cwd_without_its_own_venv_falls_back_to_the_supervisors_interpreter(tmp_path):
    cwd = tmp_path / "proj2"
    cwd.mkdir()
    assert verify._cwd_interpreter(cwd) == sys.executable


def test_brief_names_the_allowed_test_roots_when_set(layout):
    make_task(layout, "T", test_roots=["C:/work/widget-lib"])
    task = tasks.load(layout, "T")
    brief = packets.delivery_brief(layout, task)
    assert "C:/work/widget-lib" in brief and '"cwd"' in brief
    assert "Where your test commands re-run" in brief
    assert f"from `{layout.root}` by default" in brief
    assert "<project root>" not in brief


def test_brief_states_the_project_root_only_rule_when_test_roots_is_empty(layout):
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    brief = packets.delivery_brief(layout, task)
    assert f"Verification re-runs each command from `{layout.root}` with the supervisor's own interpreter." in brief
    assert "<project root>" not in brief


def test_bash_allow_grants_a_declared_test_roots_own_interpreter_by_absolute_path(layout, tmp_path):
    """Claude Code matches a Bash command literally against the BASH_ALLOW vocabulary; the fixed
    `Bash(python.exe *)`/`Bash(python *)` patterns never match a command naming the interpreter by its own
    absolute path, which is exactly how verification itself runs a declared root's command
    (verify._cwd_interpreter) -- so a worker's own attempt to run the identical command was denied."""
    from supervisor.adapters import REGISTRY
    other = _other_checkout(tmp_path)
    make_task(layout, "T2", test_roots=[str(other)], reviewer=())
    ad = REGISTRY["claude_cli"]
    spec = ad.prepare(layout, tasks.load(layout, "T2"), "T2.a1")
    argv = ad.command(spec)
    allow = argv[argv.index("--allowedTools") + 1:]
    interp = verify._cwd_interpreter(other.resolve()).replace("\\", "/")
    assert any(interp in a.replace("\\", "/") for a in allow)


def test_bash_allow_does_not_grant_an_interpreter_outside_every_declared_root(layout, tmp_path):
    from supervisor.adapters import REGISTRY
    other = _other_checkout(tmp_path)
    make_task(layout, "T3", test_roots=[str(other)], reviewer=())
    ad = REGISTRY["claude_cli"]
    spec = ad.prepare(layout, tasks.load(layout, "T3"), "T3.a1")
    argv = ad.command(spec)
    allow = argv[argv.index("--allowedTools") + 1:]
    outside = (tmp_path.parent / "not-declared" / ".venv" / "Scripts" / "python.exe").as_posix()
    assert not any(outside in a.replace("\\", "/") for a in allow)


def test_brief_states_the_shell_envelope_when_the_work_reaches_outside_the_project_root(layout, tmp_path):
    """A task whose own work (not only a declared test) reaches a root outside the project's sandbox default
    must say which shell forms are guaranteed to reach it — a bare command, never a string a shell re-parses —
    so a session does not spend turns on forms its own sandbox denies before it finds one that is not."""
    other = _other_checkout(tmp_path)
    make_task(layout, "T", test_roots=[str(other)])
    task = tasks.load(layout, "T")
    brief = packets.delivery_brief(layout, task)
    assert "Shell envelope for this work" in brief
    assert "&&" in brief and "heredoc" in brief and "bash -c" in brief


def test_shell_envelope_names_the_three_forms_and_drops_the_bare_command_promise(layout, tmp_path):
    """The shipped sentence promised a bare single command 'is guaranteed to reach' a root outside the
    project, read by a worker as a promise it would also be allowed to run there; 138 such commands were
    denied in one phase. The corrected sentence names only the three forms the Bash allow-list actually
    grants: one plain command, a git commit whose path is given by -C, and a declared root's own
    interpreter by absolute path."""
    other = _other_checkout(tmp_path)
    make_task(layout, "T4", test_roots=[str(other)])
    task = tasks.load(layout, "T4")
    brief = packets.delivery_brief(layout, task)
    assert "Only that bare form is guaranteed to reach a root outside the project" not in brief
    assert "not a promise that an arbitrary one is then allowed to run there" in brief
    assert "declared root's own interpreter invoked by its absolute path" in brief
    assert "git -C <root> commit -F <message file>" in brief


def test_brief_states_no_shell_envelope_when_every_root_is_the_project_root(layout):
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    brief = packets.delivery_brief(layout, task)
    assert "Shell envelope for this work" not in brief


def test_brief_states_no_shell_envelope_when_a_declared_root_is_inside_the_project(layout):
    """A root-relative `test_roots` entry (docs/TASK_CONTRACT.md allows either form) that resolves inside the
    project root never leaves the sandbox's own default, so the warning written for a root outside it must not
    fire for this shape either."""
    inside = layout.root / "packages" / "widget-lib"
    inside.mkdir(parents=True)
    make_task(layout, "T", test_roots=["packages/widget-lib"])
    task = tasks.load(layout, "T")
    brief = packets.delivery_brief(layout, task)
    assert "Shell envelope for this work" not in brief
    assert "Where your test commands re-run" in brief


def test_no_cwd_runs_under_the_supervisors_own_interpreter_even_when_the_root_has_a_venv(layout, monkeypatch):
    """The resolution rule for an entry with no `cwd`: cwd = the root, interpreter `sys.executable` — unchanged
    by this release. A project root that owns its own `.venv` must not change which interpreter an entry without
    `cwd` runs under (the worktree's own `_cwd_interpreter()` test above only exercises a bare directory)."""
    venv_py = layout.root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("", encoding="utf-8")
    calls = []

    def fake_run(argv, **kw):
        calls.append(list(argv))
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(verify.subprocess, "run", fake_run)

    verify.run_declared_tests(layout.root, [{"command": "pytest -q"}, {"command": "python -m pytest -q"}])

    assert [c[0] for c in calls] == [sys.executable, sys.executable]


def test_a_contract_check_without_cwd_also_runs_under_the_supervisors_own_interpreter(layout, monkeypatch):
    """The same rule for the task's own `checks` (loop.py passes `checks=[c.model_dump() for c in task.checks]`,
    so an unset `cwd` arrives as the key `cwd: None`, not a missing key)."""
    venv_py = layout.root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("", encoding="utf-8")
    make_task(layout, "T", checks=[{"command": "pytest -q"}])
    task = tasks.load(layout, "T")
    calls = []

    def fake_run(argv, **kw):
        calls.append(list(argv))
        return types.SimpleNamespace(returncode=0, stdout="1 passed in 0.00s\n", stderr="")
    monkeypatch.setattr(verify.subprocess, "run", fake_run)

    outcome = verify.verify(layout, task, [], checks=[c.model_dump() for c in task.checks])

    assert calls and calls[0][0] == sys.executable
    assert outcome.ok
