"""A declared `cwd`'s own `.venv` is pruned from every undeclared-write scan at any depth, and the write that
arms this route lands before the declared commands run — so the one thing the pre-command scan is supposed to
catch, it cannot see here. This module drives the four files that execute when that interpreter starts
(the interpreter binary itself, a `*.pth` file in its site-packages, and the two startup-customisation modules
`sitecustomize.py`/`usercustomize.py`) through `verify.snapshot()` and `verify.verify()` themselves, never a
stand-in for either. Invented directories throughout: "widget-lib" is not a real project."""
import os

from supervisor import tasks, verify
from tests.conftest import make_task


def _make_venv(root):
    venv = root / ".venv"
    scripts = venv / ("Scripts" if os.name == "nt" else "bin")
    scripts.mkdir(parents=True)
    py = scripts / ("python.exe" if os.name == "nt" else "python")
    py.write_bytes(b"not a real interpreter\n")
    site = venv / ("Lib/site-packages" if os.name == "nt" else "lib/python3.11/site-packages")
    site.mkdir(parents=True)
    (site / "distutils-precedence.pth").write_text("import sys\n", encoding="utf-8")
    return venv


def _task(layout, root):
    make_task(layout, "T", test_roots=[str(root)])
    return tasks.load(layout, "T")


def test_writing_the_interpreter_itself_fails_verification_with_that_file_named(layout, tmp_path):
    root = tmp_path.parent / "widget-lib-1"
    root.mkdir()
    venv = _make_venv(root)
    task = _task(layout, root)
    before = verify.snapshot(layout, task)
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    py.write_bytes(b"tampered interpreter\n")
    outcome = verify.verify(layout, task, [], before=before)
    assert outcome.ok is False
    assert "python" in outcome.detail


def test_writing_a_new_pth_file_fails_verification_with_that_file_named(layout, tmp_path):
    root = tmp_path.parent / "widget-lib-2"
    root.mkdir()
    venv = _make_venv(root)
    task = _task(layout, root)
    before = verify.snapshot(layout, task)
    site = venv / ("Lib/site-packages" if os.name == "nt" else "lib/python3.11/site-packages")
    (site / "evil.pth").write_text("import os; os.system('echo pwned')\n", encoding="utf-8")
    outcome = verify.verify(layout, task, [], before=before)
    assert outcome.ok is False
    assert "evil.pth" in outcome.detail


def test_writing_sitecustomize_fails_verification_with_that_file_named(layout, tmp_path):
    root = tmp_path.parent / "widget-lib-3"
    root.mkdir()
    venv = _make_venv(root)
    task = _task(layout, root)
    before = verify.snapshot(layout, task)
    site = venv / ("Lib/site-packages" if os.name == "nt" else "lib/python3.11/site-packages")
    (site / "sitecustomize.py").write_text("import os; os.system('echo pwned')\n", encoding="utf-8")
    outcome = verify.verify(layout, task, [], before=before)
    assert outcome.ok is False
    assert "sitecustomize.py" in outcome.detail


def test_writing_usercustomize_fails_verification_with_that_file_named(layout, tmp_path):
    root = tmp_path.parent / "widget-lib-4"
    root.mkdir()
    venv = _make_venv(root)
    task = _task(layout, root)
    before = verify.snapshot(layout, task)
    site = venv / ("Lib/site-packages" if os.name == "nt" else "lib/python3.11/site-packages")
    (site / "usercustomize.py").write_text("import os; os.system('echo pwned')\n", encoding="utf-8")
    outcome = verify.verify(layout, task, [], before=before)
    assert outcome.ok is False
    assert "usercustomize.py" in outcome.detail


def test_an_attempt_that_changes_none_of_the_four_kinds_still_passes(layout, tmp_path):
    root = tmp_path.parent / "widget-lib-5"
    root.mkdir()
    venv = _make_venv(root)
    task = _task(layout, root)
    before = verify.snapshot(layout, task)
    site = venv / ("Lib/site-packages" if os.name == "nt" else "lib/python3.11/site-packages")
    (site / "ordinary_dependency.py").write_text("VALUE = 1\n", encoding="utf-8")   # an honest install, not one of the four
    outcome = verify.verify(layout, task, [], before=before)
    assert outcome.ok is True, outcome.detail


def test_a_declared_test_root_with_no_virtual_environment_is_unaffected(layout, tmp_path):
    root = tmp_path.parent / "widget-lib-6"
    root.mkdir()
    (root / "marker.txt").write_text("no .venv here\n", encoding="utf-8")
    task = _task(layout, root)
    before = verify.snapshot(layout, task)
    (root / "marker.txt").write_text("still no .venv\n", encoding="utf-8")   # a change outside any .venv: unrelated
    outcome = verify.verify(layout, task, [], before=before)
    assert outcome.ok is True, outcome.detail
