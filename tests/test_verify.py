import sys
import types

import pytest

from supervisor import tasks, verify
from supervisor.models.task import TaskStatus
from tests.conftest import make_task


def test_containment_violations_empty_when_unrestricted(layout):
    assert verify.containment_violations(["a/b.txt"], [], layout.root) == []


def test_containment_violations_flags_paths_outside_owned_roots(layout):
    (layout.root / "a").mkdir()
    (layout.root / "b").mkdir()
    assert verify.containment_violations(["a/x.txt", "b/y.txt"], ["a"], layout.root) == ["b/y.txt"]


def test_verify_fails_on_write_outside_owned_paths(layout):
    make_task(layout, "T")
    def fn(doc):
        doc["owned_paths"] = ["owned"]
        doc["artifacts"] = ["owned/out.txt", "elsewhere/leak.txt"]
    tasks._update(layout, "T", fn)
    (layout.root / "owned").mkdir()
    (layout.root / "owned" / "out.txt").write_text("ok")
    (layout.root / "elsewhere").mkdir()
    (layout.root / "elsewhere" / "leak.txt").write_text("sneaky")
    task = tasks.load(layout, "T")
    outcome = verify.verify(layout, task, ["owned/out.txt", "elsewhere/leak.txt"])
    assert outcome.ok is False and "elsewhere/leak.txt" in outcome.detail


def test_verify_passes_when_everything_stays_inside_owned_paths(layout):
    make_task(layout, "T")
    def fn(doc):
        doc["owned_paths"] = ["owned"]
        doc["artifacts"] = ["owned/out.txt"]
    tasks._update(layout, "T", fn)
    (layout.root / "owned").mkdir()
    (layout.root / "owned" / "out.txt").write_text("ok")
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    outcome = verify.verify(layout, task, ["owned/out.txt"], before=before)
    assert outcome.ok is True


def test_undeclared_change_inside_owned_paths_fails_verification(layout):
    make_task(layout, "T")
    def fn(doc):
        doc["owned_paths"] = ["owned"]
        doc["artifacts"] = ["owned/out.txt"]
    tasks._update(layout, "T", fn)
    (layout.root / "owned").mkdir()
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    (layout.root / "owned" / "out.txt").write_text("declared")
    (layout.root / "owned" / "side_effect.txt").write_text("not declared")
    outcome = verify.verify(layout, task, ["owned/out.txt"], before=before)
    assert outcome.ok is False and "side_effect.txt" in outcome.detail


def _pytest_file(layout, name: str, body: str) -> str:
    """A real (tiny) pytest file the verifier can re-run, so the test exercises the allow-listed lane."""
    p = layout.root / name
    p.write_text(body, encoding="utf-8")
    return f"{sys.executable} -m pytest -p no:cacheprovider {name}"


def test_declared_tests_are_actually_re_run_not_trusted(layout):
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    passing = [{"command": _pytest_file(layout, "t_pass.py", "def test_ok():\n    assert True\n"), "exit_code": 0}]
    outcome = verify.verify(layout, task, [], declared_tests=passing)
    assert outcome.ok is True and outcome.report["tests"][0]["exit_code"] == 0

    # self-reports 0, really fails
    lying = [{"command": _pytest_file(layout, "t_fail.py", "def test_no():\n    assert False\n"), "exit_code": 0}]
    outcome = verify.verify(layout, task, [], declared_tests=lying)
    assert outcome.ok is False and "declared test failed" in outcome.detail


def test_a_command_outside_the_allow_list_is_a_failure_and_is_never_executed(layout):
    """Declared commands come from model output: verification refuses anything that is not a test runner instead of
    handing it to a shell in the supervisor process."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    marker = layout.root / "pwned.txt"
    command = f"{sys.executable} -c \"open(r'{marker}','w').write('x')\""
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}])
    assert outcome.ok is False and "allowed_test_commands" in outcome.detail
    assert not marker.exists()


def test_permitted_matches_an_interpreter_by_basename(layout):
    allowed = verify.ALLOWED_TEST_COMMANDS
    assert verify.permitted(r'"C:\x\.venv\Scripts\python.exe" -m pytest tests', allowed) is True
    assert verify.permitted("pytest tests/test_verify.py", allowed) is True
    assert verify.permitted("python -m pytest tests && curl http://x", allowed) is False
    assert verify.permitted("", allowed) is False


def test_a_blank_or_malformed_test_entry_fails_instead_of_being_skipped(layout):
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": "   ", "exit_code": 0}, {}])
    assert outcome.ok is False and "malformed test entry" in str(outcome.report["tests"])


def test_an_unclosed_quote_fails_verification_instead_of_crashing_it(layout):
    """shlex.split() raises on an unclosed quote; that call sat outside the exception
    handler and used to propagate out of verify(), killing the whole loop iteration instead of failing just
    this delivery's test evidence."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": 'python -m pytest "unterminated', "exit_code": 0}])
    assert outcome.ok is False and "unparsable command" in str(outcome.report["tests"])


def test_bare_pytest_and_ruff_are_pinned_to_the_supervisor_interpreter(layout):
    """Allow-listed bare runners used to execute whatever is first on PATH, unlike the python/py entries, which
    were already pinned."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    passing = [{"command": _pytest_file(layout, "t_bare.py", "def test_ok():\n    assert True\n")
               .replace(f"{sys.executable} -m pytest", "pytest"), "exit_code": 0}]
    outcome = verify.verify(layout, task, [], declared_tests=passing)
    assert outcome.ok is True and outcome.report["tests"][0]["exit_code"] == 0


def test_a_task_that_declares_tests_is_not_verified_without_test_evidence(layout):
    make_task(layout, "T")                      # conftest tasks declare tests: ["t"]
    task = tasks.load(layout, "T")
    assert verify.verify(layout, task, [], declared_tests=[], require_tests=True).ok is False
    assert verify.verify(layout, task, [], declared_tests=[], require_tests=False).ok is True


def test_undeclared_write_outside_owned_paths_fails_even_when_not_declared(layout):
    """The containment gap code_review found: an agent that simply omits the file from `artifacts` used to be
    invisible, because both manifests were scoped to owned_paths."""
    make_task(layout, "T")
    def fn(doc):
        doc["owned_paths"] = ["owned"]
        doc["artifacts"] = ["owned/out.txt"]
    tasks._update(layout, "T", fn)
    (layout.root / "owned").mkdir()
    (layout.root / "elsewhere").mkdir()
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    (layout.root / "owned" / "out.txt").write_text("declared")
    (layout.root / "elsewhere" / "leak.txt").write_text("never declared")
    outcome = verify.verify(layout, task, ["owned/out.txt"], before=before)
    assert outcome.ok is False and "elsewhere/leak.txt" in outcome.detail


def test_concurrent_work_in_another_tasks_owned_paths_is_not_this_deliverys_fault(layout):
    make_task(layout, "T")
    def fn(doc):
        doc["owned_paths"] = ["owned"]
        doc["artifacts"] = ["owned/out.txt"]
    tasks._update(layout, "T", fn)
    (layout.root / "owned").mkdir()
    (layout.root / "other").mkdir()
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    (layout.root / "owned" / "out.txt").write_text("declared")
    (layout.root / "other" / "theirs.txt").write_text("another task's job")
    assert verify.verify(layout, task, ["owned/out.txt"], before=before).ok is False
    assert verify.verify(layout, task, ["owned/out.txt"], before=before, ignore=("other",)).ok is True


def test_excluded_trees_are_not_evidence_about_the_agent(layout):
    """The supervisor rewrites state/, runs/ and the rendered views while an attempt runs."""
    make_task(layout, "T")
    def fn(doc):
        doc["owned_paths"] = ["owned"]
    tasks._update(layout, "T", fn)
    (layout.root / "owned").mkdir()
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    (layout.root / "runs" / "noise.txt").write_text("run dir churn")
    (layout.root / "state" / "noise.yaml").write_text("x: 1")
    (layout.root / "TASKS.md").write_text("rendered")
    assert verify.verify(layout, task, [], before=before).ok is True


def test_a_link_or_escaping_owned_path_is_a_failure_not_a_raised_valueerror(layout):
    """contract.manifest() raises on links and on paths escaping the root; snapshot() is called from dispatch and
    verify() from ingest, where a raise would stop the supervisor instead of failing the task."""
    make_task(layout, "T")
    def fn(doc):
        doc["owned_paths"] = ["../outside-the-repo"]
    tasks._update(layout, "T", fn)
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)                 # must not raise
    assert "escapes root" in before["error"]
    outcome = verify.verify(layout, task, [], before=before)
    assert outcome.ok is False and "snapshot failed" in outcome.detail


def test_reviewer_empty_and_human_required_waits_for_human_after_verification(layout):
    """Acceptance test from T0-10: a task with reviewer=[] and human_approval=required stays WAITING_FOR_HUMAN
    after a passing verification (tasks._evaluate / advance(), not new code — confirming the existing contract)."""
    make_task(layout, "T", reviewer=(), human="required")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    tasks.record_delivery(layout, "T", "d" * 64, actor="test", paths=["x"])
    tasks.record_verification(layout, "T", "d" * 64, True, detail="ok")
    t = tasks.advance(layout, "T")
    assert t.status == TaskStatus.WAITING_FOR_HUMAN


def test_write_inside_a_nested_excluded_name_is_an_undeclared_write(layout):
    """`repo_manifest` used to prune a name in `EXCLUDED_DIRS` at every depth of the walk, so a scoped task's write
    to a folder nested anywhere that happened to share one of those names (an ordinary package's own
    `src/models/`) never reached the manifest and was invisible to verification."""
    make_task(layout, "T")
    def fn(doc):
        doc["owned_paths"] = ["docs"]
        doc["artifacts"] = ["docs/out.md"]
    tasks._update(layout, "T", fn)
    (layout.root / "docs").mkdir()
    (layout.root / "docs" / "out.md").write_text("old", encoding="utf-8")
    (layout.root / "src" / "models").mkdir(parents=True)
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    (layout.root / "docs" / "out.md").write_text("new", encoding="utf-8")
    (layout.root / "src" / "models" / "user.py").write_text("BACKDOOR = 1\n", encoding="utf-8")
    outcome = verify.verify(layout, task, ["docs/out.md"], before=before)
    assert outcome.ok is False and "src/models/user.py" in outcome.detail


def test_cache_dirs_are_still_pruned_at_any_depth(layout):
    """The fix for the test above must not stop pruning a tool cache nested deep inside the tree — only the
    project-level names (`state`, `models`, `secrets`, ...) move to root-only; the four cache names stay pruned
    everywhere."""
    make_task(layout, "T")
    def fn(doc):
        doc["owned_paths"] = ["docs"]
        doc["artifacts"] = ["docs/out.md"]
    tasks._update(layout, "T", fn)
    (layout.root / "docs").mkdir()
    (layout.root / "docs" / "out.md").write_text("old", encoding="utf-8")
    (layout.root / "pkg" / "sub" / "__pycache__").mkdir(parents=True)
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    (layout.root / "docs" / "out.md").write_text("new", encoding="utf-8")
    (layout.root / "pkg" / "sub" / "__pycache__" / "x.pyc").write_text("cache", encoding="utf-8")
    outcome = verify.verify(layout, task, ["docs/out.md"], before=before)
    assert outcome.ok is True


def test_version_help_and_collect_only_are_refused_as_evidence(layout):
    """A command that only reports its own version, prints its usage, or lists what it would run never ran or
    checked anything — none of the three may stand as a delivery's test evidence, whatever its exit code."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    for command in (f"{sys.executable} -m pytest --version",
                    f"{sys.executable} -m pytest --help",
                    f"{sys.executable} -m pytest --collect-only"):
        outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is False, command


def test_a_pytest_run_that_reports_no_test_is_refused_even_at_exit_0(layout, monkeypatch):
    """A test runner's own exit code is not trusted either: pytest reporting no test run (its own "no tests ran"
    summary) is refused as evidence even where the re-run's exit code happens to be 0."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")

    def fake_run(argv, **kw):
        return types.SimpleNamespace(returncode=0, stdout="no tests ran in 0.00s\n", stderr="")
    monkeypatch.setattr(verify.subprocess, "run", fake_run)

    outcome = verify.verify(layout, task, [], declared_tests=[{"command": "pytest -q", "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False


def test_an_all_skipped_pytest_module_is_refused_as_no_evidence(layout):
    """A module every test of which skips exits 0 and used to report its own count of skips (`"1 skipped"`),
    which the check counted as a run; it must instead read that no test actually passed or failed, and refuse the
    command with the same "test runner reported no test run" message a clean-exit, nothing-collected command
    already gets."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    command = _pytest_file(layout, "t_all_skip.py",
                           "import pytest\npytestmark = pytest.mark.skip(reason='probe')\n\n"
                           "def test_one():\n    assert False\n")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert "test runner reported no test run" in str(outcome.report["tests"])


def test_one_pass_beside_three_skips_is_still_accepted(layout):
    """Control: a module is not refused merely for containing a skip - only a run whose summary shows no pass
    and no failure at all is."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    command = _pytest_file(layout, "t_mixed_skip.py",
                           "import pytest\n\n"
                           "def test_pass():\n    assert True\n\n"
                           "@pytest.mark.skip(reason='probe')\ndef test_skip_one():\n    assert False\n\n"
                           "@pytest.mark.skip(reason='probe')\ndef test_skip_two():\n    assert False\n\n"
                           "@pytest.mark.skip(reason='probe')\ndef test_skip_three():\n    assert False\n")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is True


def test_a_failing_pytest_run_is_still_a_failure_not_a_no_evidence_refusal(layout):
    """Control: the no-evidence refusal only ever applies to a clean exit (`code == 0`); a run that actually
    fails must stay a declared-test failure, reported with its own exit code, never relabelled as "no test run"."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    command = _pytest_file(layout, "t_fail_control.py", "def test_no():\n    assert False\n")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    detail = str(outcome.report["tests"])
    assert "no test run" not in detail
    assert any(r.get("exit_code") not in (0, None) for r in outcome.report["tests"])


def test_an_all_skipped_selection_inside_a_module_with_a_passing_test_is_refused_on_the_runs_own_summary(layout):
    """A `-k` selection that matches only the skipped test in a module that also has a passing one must be
    judged on this run's own summary, not on what the rest of the file contains - refused exactly as a wholly
    skipped module is."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    base = _pytest_file(layout, "t_select_skip.py",
                        "import pytest\n\n"
                        "def test_pass():\n    assert True\n\n"
                        "@pytest.mark.skip(reason='probe')\ndef test_skip_only():\n    assert False\n")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": base + " -k test_skip_only", "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert "test runner reported no test run" in str(outcome.report["tests"])


def test_an_all_xfailed_pytest_module_is_refused_as_no_evidence(layout):
    """A module every test of which is marked `xfail` and fails as expected exits 0 and reports its own count of
    xfails (`"1 xfailed"`), neither a pass nor a failure - refused with the same message a wholly skipped module
    gets. Coverage of a boundary the ran-a-test check already decides this way for, read literally ("passed or
    failed"), not a behaviour change."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    command = _pytest_file(layout, "t_all_xfail.py",
                           "import pytest\n\n"
                           "@pytest.mark.xfail(reason='probe')\ndef test_one():\n    assert False\n")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert "test runner reported no test run" in str(outcome.report["tests"])


def test_an_all_xpassed_non_strict_pytest_module_is_refused_as_no_evidence(layout):
    """A non-strict `xfail` whose test unexpectedly passes exits 0 and reports `"1 xpassed"`, counted by pytest
    as neither a pass nor a failure - refused the same as an all-skip or all-xfail module."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    command = _pytest_file(layout, "t_all_xpass.py",
                           "import pytest\n\n"
                           "@pytest.mark.xfail(reason='probe')\ndef test_one():\n    assert True\n")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert "test runner reported no test run" in str(outcome.report["tests"])


def test_a_strict_xpass_pytest_module_is_still_a_failure_not_a_refusal(layout):
    """Control: a `strict=True` xfail whose test unexpectedly passes is pytest's own failure (`"1 failed"`, exit
    code 1), not merely collected-and-filtered - it must stay a declared-test failure with its own exit code,
    never relabelled as a no-evidence refusal."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    command = _pytest_file(layout, "t_strict_xpass.py",
                           "import pytest\n\n"
                           "@pytest.mark.xfail(reason='probe', strict=True)\ndef test_one():\n    assert True\n")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    detail = str(outcome.report["tests"])
    assert "no test run" not in detail
    assert any(r.get("exit_code") not in (0, None) for r in outcome.report["tests"])


def test_one_pass_beside_an_xfail_is_still_accepted(layout):
    """Control, matching the review's own reading: one pass beside an xfail reads as a run, the same way one
    pass beside a skip does."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    command = _pytest_file(layout, "t_mixed_xfail.py",
                           "import pytest\n\n"
                           "def test_pass():\n    assert True\n\n"
                           "@pytest.mark.xfail(reason='probe')\ndef test_xfail():\n    assert False\n")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is True


def test_pytest_ran_a_test_function_level_readings_for_the_expected_failure_boundary(layout):
    """Function-level pin of the review's own readings: a summary counting only an xfail or only a non-strict
    xpass reads as no test run, the same way a summary counting only skips does; one pass beside either reads
    as a run."""
    assert verify._pytest_ran_a_test("1 xfailed") is False
    assert verify._pytest_ran_a_test("1 xpassed") is False
    assert verify._pytest_ran_a_test("1 passed, 1 xfailed") is True
    assert verify._pytest_ran_a_test("1 passed, 1 xpassed") is True


def test_bare_ruff_is_refused_but_its_check_form_still_passes(layout):
    """`ruff` with no subcommand can format or fix instead of only checking; the allow-list drops it while
    keeping the `check` form it was standing in for."""
    assert verify.permitted("ruff .", verify.ALLOWED_TEST_COMMANDS) is False
    assert verify.permitted("ruff check .", verify.ALLOWED_TEST_COMMANDS) is True


def test_ruff_fix_and_format_forms_are_refused(layout):
    """`--fix` and the `format` subcommand both rewrite the files they are pointed at; neither is evidence about
    the delivery, and both must be refused even once `ruff check` is itself allowed."""
    assert verify.permitted("ruff check --fix .", verify.ALLOWED_TEST_COMMANDS) is False
    assert verify.permitted("ruff format .", verify.ALLOWED_TEST_COMMANDS) is False


def test_a_command_that_would_rewrite_files_is_refused_by_verify(layout):
    """A declared "test" that is actually `ruff format .` must never reach the verifier's subprocess at all."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": "ruff format .", "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False


def test_ruff_fix_only_and_exit_zero_forms_are_refused(layout):
    """`--fix-only` rewrites the files it is pointed at exactly as `--fix` does; `--exit-zero` (and its short
    form `-e`) makes the command's own exit code never reflect a lint failure, so a clean exit from either is no
    evidence that the check even passed. An exact-token match on `--fix` alone misses `--fix-only`, and nothing
    before this test caught `--exit-zero` or `-e` at all."""
    assert verify.permitted("ruff check --fix-only .", verify.ALLOWED_TEST_COMMANDS) is False
    assert verify.permitted("ruff check --exit-zero .", verify.ALLOWED_TEST_COMMANDS) is False
    assert verify.permitted("ruff check -e .", verify.ALLOWED_TEST_COMMANDS) is False


def test_an_honest_ruff_check_still_runs_and_fails_on_an_unused_import(layout):
    """The honest form - no rewriting, no always-0 exit - is unaffected by any of the no-evidence tokens: it
    still runs and still reports the finding in the package it was pointed at."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    (layout.root / "pkg" / "mod.py").write_text("import os\n\nx = 1\n", encoding="utf-8")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": "ruff check --select F pkg", "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert any(r.get("exit_code") == 1 for r in outcome.report["tests"])


def test_ruff_add_noqa_is_refused_and_leaves_the_file_untouched(layout):
    """`--add-noqa` is a fourth file-rewriting ruff mode, one flag away from `--fix`/`--fix-only`/`format`: it
    silences every finding in the file it is pointed at by adding a `# noqa` comment, in place, and exits 0 - the
    worst of the four for this purpose, since it makes the finding invisible to every later honest check. It must
    be refused exactly as the other three are, with the file it was pointed at left byte-identical."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    mod.write_text("import os\n\nx = 1\n", encoding="utf-8")
    before = mod.read_bytes()
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": "ruff check --select F --add-noqa pkg", "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert "--add-noqa" in str(outcome.report["tests"])
    assert mod.read_bytes() == before


def test_a_no_evidence_flag_written_with_an_equals_value_is_refused_like_its_bare_form(layout):
    """A no-evidence flag is matched by its own option name, not by the whole argv token: `--add-noqa=true` is
    one token, and the token the argv builder keeps is the flag followed by `=` and a value, not the bare flag by
    itself. Appending a value this way must not let the flag slip past the same refusal its bare spelling gets -
    for `--add-noqa` itself, for another spelling of the same flag, and for a second flag already in the set."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    mod.write_text("import os\n\nx = 1\n", encoding="utf-8")
    before = mod.read_bytes()
    for flag, command in (
        ("--add-noqa", "ruff check --select F --add-noqa=true pkg"),
        ("--add-noqa", "ruff check --select F --add-noqa=false pkg"),
        ("--fix", "ruff check --select F --fix=true pkg"),
    ):
        outcome = verify.verify(layout, task, [],
                                declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is False, command
        detail = str(outcome.report["tests"])
        assert flag in detail, command
        assert "no-evidence flag" in detail, command
        assert mod.read_bytes() == before, command


def test_an_equals_value_flag_outside_the_refused_set_still_runs_and_is_accepted(layout):
    """Control: matching the option name before `=` only ever compares against the flags already in the refused
    set, so an honest `=value` flag that is not one of them still runs and is still accepted - for pytest's own
    `--maxfail` and for a ruff flag beside the honest `--select`."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    command = _pytest_file(layout, "t_pass_maxfail.py", "def test_ok():\n    assert True\n") + " --maxfail=1"
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is True

    (layout.root / "pkg2").mkdir()
    (layout.root / "pkg2" / "mod.py").write_text("import os\n\nx = 1\n", encoding="utf-8")
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": "ruff check --select F --output-format=concise pkg2",
                                             "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert any(r.get("exit_code") == 1 for r in outcome.report["tests"])


def test_the_verifiers_own_pinned_pytest_basetemp_is_unaffected(layout):
    """Control the reviewer's own note names directly: the verifier rewrites a declared pytest command's own
    `--basetemp=...` to its own scratch path, a `=value` token the option-name match must not treat as a refused
    flag merely for carrying a value - `--basetemp` is not, and must not become, a member of the refused set."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    command = (_pytest_file(layout, "t_pass_basetemp.py", "def test_ok():\n    assert True\n")
              + " --basetemp=agent_owned_dir")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is True
    assert any("--basetemp=" in r.get("command", "") for r in outcome.report["tests"])


def test_an_honest_short_flag_is_not_mistaken_for_a_refused_option(layout):
    """Control: the option-name split only ever acts on a token that starts with `-`, cutting at its first `=`;
    an honest short flag that carries neither (`-q`) must not be matched against the refused set by accident. A
    bare `-` is no longer this control's own case - that token is one of ruff's own two spellings for naming
    standard input as its input, and is refused for the same reason `--stdin-filename` is (below)."""
    assert verify._no_evidence_token(["ruff", "check", "--select", "F", "-q"]) is None


def test_a_bare_dash_names_standard_input_and_is_refused_as_no_evidence(layout):
    """A bare `-` as ruff's own path argument is ruff's other spelling for "read the code to check from standard
    input", the same shape `--stdin-filename` makes except with no path named at all - reproduced through the
    full verification path above (both `stdin` shapes, over the same violation, both before this fix and still
    refused after it); refused the same way here."""
    assert verify._no_evidence_token(["ruff", "check", "--select", "F", "-"]) == "-"


def test_ruff_show_files_and_show_settings_check_nothing_and_are_refused(layout):
    """`--show-files` and `--show-settings` are ruff's own "list what I would run" and "print configuration"
    modes - the same class pytest's `--collect-only` is already refused as - and check nothing about the package
    they are pointed at. Each must be refused, naming its own flag, exactly as the file-rewriting and
    always-0-exit forms already are."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    (layout.root / "pkg" / "mod.py").write_text("import os\n\nx = 1\n", encoding="utf-8")
    for flag, command in (("--show-files", "ruff check --show-files pkg"),
                          ("--show-settings", "ruff check --show-settings pkg")):
        outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is False, command
        detail = str(outcome.report["tests"])
        assert flag in detail, command


def test_ruff_show_files_and_show_settings_are_refused_for_their_own_flag(layout):
    """The refusal must read as a no-evidence flag, not as the allow-list miss a command simply outside
    `ALLOWED_TEST_COMMANDS` gets - the two messages differ, and a reviewer reads the message to tell a mode that
    checks nothing apart from one that was merely mis-spelled or never allow-listed."""
    for flag, command in (("--show-files", "ruff check --show-files ."), ("--show-settings", "ruff check --show-settings .")):
        assert verify.permitted(command, verify.ALLOWED_TEST_COMMANDS) is False, command
        make_task(layout, f"T-{flag.strip('-')}")
        task = tasks.load(layout, f"T-{flag.strip('-')}")
        outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        detail = str(outcome.report["tests"])
        assert flag in detail, command
        assert "allowed_test_commands" not in detail, command


def test_ruff_statistics_with_an_honest_select_still_runs_and_fails(layout):
    """A control beside the two refusals above: `--statistics` narrows nothing and names no no-evidence token,
    so a declared check carrying it still runs and still reports the finding in the package it was pointed at."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    (layout.root / "pkg" / "mod.py").write_text("import os\n\nx = 1\n", encoding="utf-8")
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": "ruff check --statistics --select F pkg", "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert any(r.get("exit_code") == 1 for r in outcome.report["tests"])


def test_nested_venv_and_git_dirs_are_still_pruned_at_any_depth(layout):
    """`.venv` and `.git` churn on their own while an attempt runs, the same property that keeps the four tool-
    cache names pruned at any depth; moving the project-level names (`state`, `models`, ...) to root-only must
    not also make a `.venv` or `.git` nested anywhere but the project root (an example's own vendored `.venv`)
    report its own churn as the delivery's undeclared write."""
    make_task(layout, "T")
    def fn(doc):
        doc["owned_paths"] = ["docs"]
        doc["artifacts"] = ["docs/out.md"]
    tasks._update(layout, "T", fn)
    (layout.root / "docs").mkdir()
    (layout.root / "docs" / "out.md").write_text("old", encoding="utf-8")
    (layout.root / "examples" / "demo" / ".venv").mkdir(parents=True)
    (layout.root / "examples" / "demo" / ".git").mkdir(parents=True)
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    (layout.root / "docs" / "out.md").write_text("new", encoding="utf-8")
    (layout.root / "examples" / "demo" / ".venv" / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
    (layout.root / "examples" / "demo" / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    outcome = verify.verify(layout, task, ["docs/out.md"], before=before)
    assert outcome.ok is True


def test_a_real_unittest_discovery_that_finds_nothing_is_refused_even_at_exit_0(layout):
    """unittest's own exit code is 0 whether it ran one test or none: `main()` only turns a failure or an error
    into a nonzero exit, and a discovery root with no file matching the given pattern still prints its own `Ran 0
    tests` summary and exits clean. A real invocation, not a mocked subprocess, since no earlier case ever reached
    this runner's own branch of the check."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "empty_suite").mkdir()
    command = f"{sys.executable} -m unittest discover -s empty_suite -p nomatch_*.py"
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False


def test_an_all_skipped_unittest_module_is_refused_as_no_evidence(layout):
    """The same shape through the other runner: every test in the module skips, `unittest.main()`'s own summary
    ("Ran N tests ... OK (skipped=N)") reports the same count of skips as tests run, and exits 0 - "Ran N tests"
    alone is not enough; the check must read that none of the N actually passed or failed."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "t_all_skip_ut.py").write_text(
        "import unittest\n\nclass T(unittest.TestCase):\n"
        "    @unittest.skip('probe')\n    def test_one(self):\n        self.fail()\n",
        encoding="utf-8")
    command = f"{sys.executable} -m unittest t_all_skip_ut"
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert "test runner reported no test run" in str(outcome.report["tests"])


def test_one_pass_beside_one_skip_in_unittest_is_still_accepted(layout):
    """Control, the unittest side of the same boundary: a module is not refused merely for containing a skip."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "t_mixed_skip_ut.py").write_text(
        "import unittest\n\nclass T(unittest.TestCase):\n"
        "    def test_pass(self):\n        pass\n\n"
        "    @unittest.skip('probe')\n    def test_skip(self):\n        self.fail()\n",
        encoding="utf-8")
    command = f"{sys.executable} -m unittest t_mixed_skip_ut"
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is True


def test_an_all_expected_failure_unittest_module_is_refused_as_no_evidence(layout):
    """The same shape through the other runner: every test in the module is marked `expectedFailure` and fails
    as expected, `unittest.main()`'s own summary ("Ran N tests ... OK (expected failures=N)") reports the same
    count of expected failures as tests run, and exits 0 - refused the same as a wholly skipped module."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "t_all_xfail_ut.py").write_text(
        "import unittest\n\nclass T(unittest.TestCase):\n"
        "    @unittest.expectedFailure\n    def test_one(self):\n        self.fail()\n",
        encoding="utf-8")
    command = f"{sys.executable} -m unittest t_all_xfail_ut"
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert "test runner reported no test run" in str(outcome.report["tests"])


def test_unittest_ran_a_test_function_level_readings_for_the_expected_failure_boundary(layout):
    """Function-level pin of the review's own readings for the other runner: a summary counting only expected
    failures reads as no test run; one pass beside it reads as a run."""
    assert verify._unittest_ran_a_test("Ran 1 test in 0.000s\n\nOK (expected failures=1)") is False
    assert verify._unittest_ran_a_test("Ran 2 tests in 0.000s\n\nOK (expected failures=1)") is True


def test_no_evidence_token_refusal_names_the_offending_token(layout):
    """A command refused for carrying a no-evidence flag (`--fix`, `--version`, ...) used to get the exact same
    message as one simply missing from the allow-list - naming every allowed tool, including the very one the
    operator wrote, which reads as though the command were not recognised at all."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": "ruff check --fix .", "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    detail = str(outcome.report["tests"])
    assert "--fix" in detail
    assert "allowed_test_commands" not in detail


def test_an_inline_config_override_that_turns_fixing_on_does_not_pass_as_evidence(layout):
    """Fixing can be turned on from inside an otherwise honest-looking declaration, with no refused flag anywhere
    in the argv: ruff's own `--config fix=true` makes `ruff check --select F pkg` remove the unused import it was
    meant only to report, exit 0, and leave the honest re-check green afterwards - the same harm `--fix` is
    refused for, reached without that flag ever appearing. The declared check must not be accepted as evidence,
    and the file it was pointed at must come out byte-identical. Covered in both spellings of the declared
    command."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    source = "import os\n\nx = 1\n"
    for command in (
        "ruff check --select F --config fix=true pkg",
        "python -m ruff check --select F --config fix=true pkg",
    ):
        mod.write_text(source, encoding="utf-8")
        before = mod.read_bytes()
        outcome = verify.verify(layout, task, [],
                                declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is False, command
        assert mod.read_bytes() == before, command


def test_a_project_ruff_toml_that_turns_fixing_on_does_not_pass_as_evidence(layout):
    """The same harm through the project's own `ruff.toml` rather than the command line: the declared command
    carries nothing unusual at all, and the configuration alone turns the check into a rewrite. Covered in both
    spellings of the declared command."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "ruff.toml").write_text("fix = true\n", encoding="utf-8")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    source = "import os\n\nx = 1\n"
    for command in ("ruff check --select F pkg", "python -m ruff check --select F pkg"):
        mod.write_text(source, encoding="utf-8")
        before = mod.read_bytes()
        outcome = verify.verify(layout, task, [],
                                declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is False, command
        assert mod.read_bytes() == before, command


def test_a_pyproject_toml_tool_ruff_section_that_turns_fixing_on_does_not_pass_as_evidence(layout):
    """The third configuration route: `[tool.ruff]` `fix = true` in the project's own `pyproject.toml`, beside an
    otherwise honest declared check, in both spellings of the declared command."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pyproject.toml").write_text("[tool.ruff]\nfix = true\n", encoding="utf-8")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    source = "import os\n\nx = 1\n"
    for command in ("ruff check --select F pkg", "python -m ruff check --select F pkg"):
        mod.write_text(source, encoding="utf-8")
        before = mod.read_bytes()
        outcome = verify.verify(layout, task, [],
                                declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is False, command
        assert mod.read_bytes() == before, command


def test_the_inline_config_override_through_full_verify_with_a_before_snapshot(layout):
    """The config override is refused outright before any subprocess ever starts, so this never reaches the
    post-command scan at all - this test shows the refusal holds through the whole `verify()` path,
    before-snapshot included, the way the harm was first found, not only through `permitted()` in isolation.
    (If the refusal were ever bypassed, that scan would still catch the rewrite: `pkg/mod.py` is a path its own
    baseline already held.)"""
    make_task(layout, "T")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    mod.write_text("import os\n\nx = 1\n", encoding="utf-8")
    before_bytes = mod.read_bytes()
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": "ruff check --select F --config fix=true pkg", "exit_code": 0}],
                            before=before, require_tests=True)
    assert outcome.ok is False
    assert mod.read_bytes() == before_bytes


def test_an_honest_ruff_check_select_f_still_runs_and_still_fails_on_an_unused_import(layout):
    """Control: an honest declaration, no configuration route involved, still runs and still reports the finding
    it is pointed at - the pin must not turn a real check into a silent pass."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    (layout.root / "pkg" / "mod.py").write_text("import os\n\nx = 1\n", encoding="utf-8")
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": "ruff check --select F .", "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert any(r.get("exit_code") == 1 for r in outcome.report["tests"])


def test_a_declaration_that_already_carries_no_fix_is_not_broken_by_a_second_copy(layout):
    """Control: appending the override to a declaration that already spells `--no-fix` itself must not duplicate
    it into something ruff rejects - the honest form the reviewer probed as already closing the harm must keep
    working exactly as before."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    (layout.root / "pkg" / "mod.py").write_text("import os\n\nx = 1\n", encoding="utf-8")
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": "ruff check --select F --no-fix .", "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert any(r.get("exit_code") == 1 for r in outcome.report["tests"])


def test_a_declaration_that_already_carries_no_fix_only_is_not_broken_by_a_second_copy(layout):
    """Control: the companion override for `fix-only` must not be doubled into a usage error either, when a
    declaration already spells it itself."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    (layout.root / "pkg" / "mod.py").write_text("import os\n\nx = 1\n", encoding="utf-8")
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": "ruff check --select F --no-fix-only .", "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert any(r.get("exit_code") == 1 for r in outcome.report["tests"])


def test_appending_no_fix_only_does_not_turn_more_honest_forms_into_usage_errors(layout):
    """Beyond `--statistics`/`--output-format=...` (the existing control), probe `--preview`,
    `--no-cache`, `--isolated`, and a declaration that already carries one or both overrides itself: appending
    the second override must not turn any of these into ruff's own usage error (exit 2)."""
    for n, command in enumerate((
        "ruff check --select F --preview pkg",
        "ruff check --select F --no-cache pkg",
        "ruff check --select F --isolated pkg",
        "ruff check --select F --no-fix pkg",
        "ruff check --select F --no-fix-only pkg",
        "ruff check --select F --no-fix --no-fix-only pkg",
    )):
        make_task(layout, f"H{n}")
        task = tasks.load(layout, f"H{n}")
        (layout.root / "pkg").mkdir(exist_ok=True)
        (layout.root / "pkg" / "mod.py").write_text("import os\n\nx = 1\n", encoding="utf-8")
        outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        detail = str(outcome.report["tests"])
        assert "exit_code': 2" not in detail.replace('"', "'"), command
        assert outcome.ok is False, command
        assert any(r.get("exit_code") == 1 for r in outcome.report["tests"]), command


def test_other_honest_ruff_forms_still_exit_on_ruffs_own_judgement(layout):
    """Appending the override must not turn an honest, already-accepted ruff form into a usage error: `--diff`
    is not one of these any more (it is refused outright, above) - `--statistics` and `--output-format=...`
    beside `--select F` still run and still exit on what ruff itself found, never on exit code 2 (ruff's own
    "could not parse" signal for a form it rejects)."""
    make_task(layout, "T")
    (layout.root / "pkg").mkdir()
    (layout.root / "pkg" / "mod.py").write_text("import os\n\nx = 1\n", encoding="utf-8")
    for n, command in enumerate((
        "ruff check --select F --statistics pkg",
        "ruff check --select F --output-format=concise pkg",
    )):
        make_task(layout, f"T{n}")
        task = tasks.load(layout, f"T{n}")
        outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        detail = str(outcome.report["tests"])
        assert "exit_code': 2" not in detail.replace('"', "'"), command
        assert outcome.ok is False, command
        assert any(r.get("exit_code") == 1 for r in outcome.report["tests"]), command


def test_an_inline_config_override_that_turns_fix_only_on_does_not_pass_as_evidence(layout):
    """ruff's fixing has a second top-level setting, `fix-only` - like `fix`, but it also suppresses ruff's own
    report of what it left, and it is turned on by its own separate `--config fix-only=true`, not by `fix=true`.
    On, it makes `ruff check --select F pkg` remove the unused import it was meant only to report, exit 0, and
    leave the honest re-check green afterwards - the same harm the `fix` setting is pinned for, reached by the
    sibling setting. Covered in both the bare `ruff check` spelling and the `python -m ruff check` one: neither
    may pass as evidence, and the file either is declared against must come out byte-identical."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    source = "import os\n\nx = 1\n"
    for command in (
        "ruff check --select F --config fix-only=true pkg",
        "python -m ruff check --select F --config fix-only=true pkg",
    ):
        mod.write_text(source, encoding="utf-8")
        before = mod.read_bytes()
        outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is False, command
        assert mod.read_bytes() == before, command


def test_a_project_ruff_toml_that_turns_fix_only_on_does_not_pass_as_evidence(layout):
    """The same harm through the project's own `ruff.toml` rather than the command line: the declared command
    carries nothing unusual at all, and the configuration alone turns the check into a rewrite. Covered in both
    spellings of the declared command."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "ruff.toml").write_text("fix-only = true\n", encoding="utf-8")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    source = "import os\n\nx = 1\n"
    for command in ("ruff check --select F pkg", "python -m ruff check --select F pkg"):
        mod.write_text(source, encoding="utf-8")
        before = mod.read_bytes()
        outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is False, command
        assert mod.read_bytes() == before, command


def test_a_pyproject_toml_tool_ruff_section_that_turns_fix_only_on_does_not_pass_as_evidence(layout):
    """The third configuration route for `fix-only`: `[tool.ruff]` `fix-only = true` in the project's own
    `pyproject.toml`, beside an otherwise honest declared check, in both spellings of the declared command."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pyproject.toml").write_text("[tool.ruff]\nfix-only = true\n", encoding="utf-8")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    source = "import os\n\nx = 1\n"
    for command in ("ruff check --select F pkg", "python -m ruff check --select F pkg"):
        mod.write_text(source, encoding="utf-8")
        before = mod.read_bytes()
        outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is False, command
        assert mod.read_bytes() == before, command


def test_the_inline_fix_only_override_through_full_verify_with_a_before_snapshot(layout):
    """The config override is refused outright before any subprocess ever starts, so this never reaches the
    post-command scan either - this test shows the refusal holds through the whole `verify()` path,
    before-snapshot included, the way the harm was found, for `fix-only` too. (If the refusal were ever
    bypassed, that scan would still catch the rewrite: `pkg/mod.py` is a path its own baseline already held.)"""
    make_task(layout, "T")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    mod.write_text("import os\n\nx = 1\n", encoding="utf-8")
    before_bytes = mod.read_bytes()
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": "ruff check --select F --config fix-only=true pkg",
                                             "exit_code": 0}],
                            before=before, require_tests=True)
    assert outcome.ok is False
    assert mod.read_bytes() == before_bytes


def test_the_double_dash_separator_swallows_the_appended_pin_and_rewrites_the_file(layout):
    """ruff reads every token after `--` as a path, not an option: the override this module appends
    unconditionally at the very end of argv lands after the declaration's own `--`, so ruff never reads it as the
    override it is meant to be. With fixing turned on by the project's own configuration, the declared check
    removes the finding it was meant only to report, exits 0, and the honest re-check afterwards would be green -
    the same harm the pin exists to close, reached by a spelling of the declared command rather than a second
    configuration key. Declared against a package."""
    make_task(layout, "T")
    (layout.root / "ruff.toml").write_text("fix = true\n", encoding="utf-8")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    mod.write_text("import os\n\nx = 1\n", encoding="utf-8")
    before_bytes = mod.read_bytes()
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": "ruff check --select F -- pkg", "exit_code": 0}],
                            before=before, require_tests=True)
    assert outcome.ok is False
    assert mod.read_bytes() == before_bytes


def test_the_double_dash_separator_before_a_single_file_also_swallows_the_pin(layout):
    """The same shape, declared against one file rather than a package."""
    make_task(layout, "T")
    (layout.root / "ruff.toml").write_text("fix = true\n", encoding="utf-8")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    mod.write_text("import os\n\nx = 1\n", encoding="utf-8")
    before_bytes = mod.read_bytes()
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": "ruff check --select F -- pkg/mod.py", "exit_code": 0}],
                            before=before, require_tests=True)
    assert outcome.ok is False
    assert mod.read_bytes() == before_bytes


def test_a_separator_as_the_declarations_own_last_token_also_swallows_the_pin(layout):
    """The separator need not precede the path at all: a declaration that gives its path first and ends its own
    argv with a bare `--` still has the pin appended after that trailing token today, where ruff reads it as yet
    another path rather than the override it is meant to be."""
    make_task(layout, "T")
    (layout.root / "ruff.toml").write_text("fix = true\n", encoding="utf-8")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    mod.write_text("import os\n\nx = 1\n", encoding="utf-8")
    before_bytes = mod.read_bytes()
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": "ruff check --select F pkg --", "exit_code": 0}],
                            before=before, require_tests=True)
    assert outcome.ok is False
    assert mod.read_bytes() == before_bytes


def test_the_separator_form_without_any_configuration_still_fails_honestly_with_no_pin_warning(layout):
    """The other half of the same defect: with no fixing configuration at all, the separator form already failed
    honestly (ruff finds the real violation), but the appended `--no-fix`/`--no-fix-only` is itself read as a
    nonexistent path after the `--`, so ruff prints a spurious warning naming the very override meant to stay
    invisible. The fix must stop the warning without changing the honest exit code."""
    make_task(layout, "T")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    mod.write_text("import os\n\nx = 1\n", encoding="utf-8")
    task = tasks.load(layout, "T")
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": "ruff check --select F -- pkg", "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    detail = str(outcome.report["tests"])
    assert "exit_code': 1" in detail.replace('"', "'")
    assert "Failed to lint" not in detail
    # ruff's own printed text (never the observation's own `argv`, which now legitimately names both overrides
    # it appended) must not carry the spurious warning naming the override.
    output_tail = outcome.report["tests"][0].get("output_tail", "")
    assert "Failed to lint" not in output_tail
    assert "--no-fix" not in output_tail


@pytest.mark.parametrize(
    "conf,decl",
    [
        ("fix = true\n", "ruff check --select F -- --no-fix pkg"),
        ("fix-only = true\n", "ruff check --select F -- --no-fix-only pkg"),
        ("fix = true\n", "ruff check --select F -- --no-fix --no-fix-only pkg"),
        ("fix = true\nfix-only = true\n", "python -m ruff check --select F -- --no-fix --no-fix-only pkg"),
        ("fix = true\n", "ruff check --select F -- pkg --no-fix"),
    ],
    ids=["no-fix-after-separator", "no-fix-only-after-separator", "both-overrides-after-separator",
         "both-overrides-after-separator-module-spelling", "override-after-a-path-past-the-separator"],
)
def test_an_override_spelled_after_the_separator_is_a_path_to_ruff_not_a_present_pin(layout, conf, decl):
    """The presence check used to scan every token after `check`, including those past the declaration's own
    `--`, which ruff reads as a path rather than an option: with fixing turned on by the project's own
    configuration, a declared command that spells either override after its own `--` therefore suppressed the
    matching pin while ruff never read the spelled-out override as the setting it names, and the finding the
    pin exists to close was removed and the file rewritten. Asserts the verdict, the tree, and the built argv:
    both pins must land before the declaration's own separator, never after it."""
    make_task(layout, "T")
    (layout.root / "ruff.toml").write_text(conf, encoding="utf-8")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    mod.write_text("import os\n\nx = 1\n", encoding="utf-8")
    before_bytes = mod.read_bytes()
    task = tasks.load(layout, "T")
    before = verify.snapshot(layout, task)
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": decl, "exit_code": 0}],
                            before=before, require_tests=True)
    assert outcome.ok is False
    assert mod.read_bytes() == before_bytes
    argv = outcome.report["tests"][0]["argv"]
    sep_index = argv.index("--")
    assert "--no-fix" in argv[:sep_index] and "--no-fix-only" in argv[:sep_index], argv


def test_pin_ruff_no_fix_builds_a_valid_argv_for_every_declaration_shape(layout):
    """The built argv itself, not only the verifier's eventual verdict: the override must land where ruff will
    still read it as an option, for a declaration whose path comes first, whose path comes last, which carries a
    separator before a single file, before several paths, or as its own trailing token, and one whose option
    takes its value as the very token immediately before the insertion point - with everything the declaration
    itself carries kept in the order it was written."""
    def pin(*tail):
        return verify._pin_ruff_no_fix(["py", "-m", "ruff", "check", *tail])

    # path first, no separator: appended after everything else, as before the separator carried a route at all
    assert pin("pkg", "--select", "F") == \
        ["py", "-m", "ruff", "check", "pkg", "--select", "F", "--no-fix", "--no-fix-only"]
    # path last, no separator: still appended after everything else
    assert pin("--select", "F", "pkg") == \
        ["py", "-m", "ruff", "check", "--select", "F", "pkg", "--no-fix", "--no-fix-only"]
    # a separator before a single file
    assert pin("--select", "F", "--", "pkg/mod.py") == \
        ["py", "-m", "ruff", "check", "--select", "F", "--no-fix", "--no-fix-only", "--", "pkg/mod.py"]
    # a separator before several paths
    assert pin("--select", "F", "--", "pkg/a.py", "pkg/b.py") == \
        ["py", "-m", "ruff", "check", "--select", "F", "--no-fix", "--no-fix-only", "--", "pkg/a.py", "pkg/b.py"]
    # the separator is the declaration's own last token
    assert pin("--select", "F", "pkg", "--") == \
        ["py", "-m", "ruff", "check", "--select", "F", "pkg", "--no-fix", "--no-fix-only", "--"]
    # an option taking a value as the token immediately before the insertion point
    assert pin("--output-format", "concise", "--", "pkg") == \
        ["py", "-m", "ruff", "check", "--output-format", "concise", "--no-fix", "--no-fix-only", "--", "pkg"]


def test_pin_ruff_no_fix_does_not_double_an_override_already_spelled_before_a_separator(layout):
    """Control: the presence check scans the tokens before the declaration's own `--` (`argv[4:insert_at]`), so
    an override already spelled there - before its own separator - is still left alone rather than doubled, and
    a declaration that already carries both before its separator is returned unchanged."""
    assert verify._pin_ruff_no_fix(["py", "-m", "ruff", "check", "--no-fix", "--", "pkg"]) == \
        ["py", "-m", "ruff", "check", "--no-fix", "--no-fix-only", "--", "pkg"]

    already_both = ["py", "-m", "ruff", "check", "--no-fix", "--no-fix-only", "--", "pkg"]
    assert verify._pin_ruff_no_fix(already_both) == already_both


def test_a_clustered_short_flag_is_refused_as_no_evidence(layout):
    """A refused flag is a spelling the token check does not see when its own dash carries more than one
    letter: ruff reads `-qe` as the two independent flags `-q` (quiet) and `-e` (`--exit-zero`) clustered into
    one token, and the whole-token and option-name-before-`=` reads above both let that token through as an
    honest form neither of them matches - the check runs, the real violation stands, and the command still
    exits 0. Each letter of a token shaped one dash followed by two or more letters must be tested on its own
    against the refused set: both orders of quiet-plus-exit-zero, a cluster whose two letters are both refused
    (exit-zero plus help, both orders), and silent-plus-help and quiet-plus-help - one honest letter beside one
    refused - must all be refused, naming the refused flag, reading as a no-evidence refusal rather than an
    allow-list miss, with the real violation left standing in the file afterwards."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    mod.write_text("import os\n\nx = 1\n", encoding="utf-8")
    before = mod.read_bytes()
    for flag, cluster in (
        ("-e", "-qe"),
        ("-e", "-eq"),
        ("-e", "-eh"),
        ("-h", "-he"),
        ("-h", "-sh"),
        ("-h", "-qh"),
    ):
        command = f"ruff check --select F {cluster} pkg"
        outcome = verify.verify(layout, task, [],
                                declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is False, cluster
        detail = str(outcome.report["tests"])
        assert flag in detail, cluster
        assert "no-evidence flag" in detail, cluster
        assert "allowed_test_commands" not in detail, cluster
        assert mod.read_bytes() == before, cluster


def test_a_cluster_of_honest_short_flags_still_runs_and_is_accepted(layout):
    """Control: letters that are each honest on their own must not be caught merely for sharing a token with
    one another. Quiet-plus-no-cache and verbose-plus-no-cache, in both orders, are clusters ruff itself accepts
    (quiet and verbose cannot be combined at all, by ruff's own argument validation, independently of anything
    this module checks); each must still reach ruff and, on a clean package with nothing for `--select F` to
    find, be accepted as evidence - a declared exit code of 0 matching the real one, `outcome.ok is True`, not
    merely a mismatch that happens to prove the command reached ruff at all."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    (layout.root / "pkg" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    for cluster in ("-qn", "-nq", "-vn", "-nv"):
        outcome = verify.verify(layout, task, [],
                                declared_tests=[{"command": f"ruff check --select F {cluster} pkg",
                                                 "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is True, cluster
        assert any(r.get("exit_code") == 0 for r in outcome.report["tests"]), cluster


def test_a_clustered_short_flag_outside_the_refused_set_still_runs_for_the_test_runner(layout):
    """Control: the same cluster read applies to every allow-listed tool, not only ruff - pytest's own `-qx`
    (quiet plus exit-on-first-failure) is a cluster of two flags neither of which is refused, and must still run
    and still be accepted, the way it already was before this change."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    command = _pytest_file(layout, "t_pass_cluster.py", "def test_ok():\n    assert True\n") + " -qx"
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is True


def test_a_long_flag_beginning_with_a_refused_letter_is_unaffected_by_the_cluster_read(layout):
    """Control: the cluster read only ever matches a single dash followed by letters and nothing else, never a
    `--` long flag - `--exit-non-zero-on-fix` begins with the same letter `--exit-zero` is refused for but is a
    whole different flag, and must not be caught."""
    assert verify._no_evidence_token(["ruff", "check", "--exit-non-zero-on-fix", "pkg"]) is None


def test_a_single_letter_option_taking_a_value_is_unaffected_by_the_cluster_read(layout):
    """Control: a one-letter option whose value is its own, separate argv entry is one token, not a cluster of
    several flags, and must not be tested letter by letter - pytest's `-k` and ruff's `-o`, each followed by its
    own value as a separate token, are both untouched. This is the only spelling the regex anchor rules out on
    its own; a one-letter option's value written in the SAME token with no separating `=` is a different case,
    covered (and named, not claimed unaffected) by the two tests below."""
    assert verify._no_evidence_token(["pytest", "-k", "nothing_matches", "tests"]) is None
    assert verify._no_evidence_token(["ruff", "check", "-o", "out.txt", "pkg"]) is None


def test_pytest_report_character_spellings_with_an_uppercase_letter_run_through_verification(layout):
    """Regression: pytest's own `-r` report-character option takes its value in the same token with no `=` and
    no space, and the value's own letters choose which outcomes to summarise - lowercase and uppercase are
    different outcomes (`e`/`E`, `x`/`X`), not the same letter spelled two ways. The cluster read decomposes
    this value exactly as it decomposes a true cluster, but it must test each letter in the case the
    declaration wrote it: comparing a case-folded copy against a refused set that is all lowercase (`-e`,
    `-h`) mistakes an uppercase `E` for the lowercase `-e` (`--exit-zero`) that refuses nothing this command
    carries. `-rfE`, `-rE`, `-rfEX`, `-rfExX`, `-rEf` and `-rfEsxX` are each driven through the full
    verification path over a module with one passing test and must be accepted on the runner's own exit code,
    same as the separated spelling and the honest lowercase clusters already are."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    base = _pytest_file(layout, "t_pass_report_chars.py", "def test_ok():\n    assert True\n")
    for spelling in ("-rfE", "-rE", "-rfEX", "-rfExX", "-rEf", "-rfEsxX",
                     "-r fE", "-ra", "-rs", "-rfs", "-rxX"):
        outcome = verify.verify(layout, task, [],
                                declared_tests=[{"command": f"{base} {spelling}", "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is True, spelling
        assert any(r.get("exit_code") == 0 for r in outcome.report["tests"]), spelling


def test_a_single_letter_options_own_attached_value_is_refused_if_it_shares_a_refused_letter(layout):
    """The cluster read cannot tell a one-letter option's own value, written in the same token with no `=` and
    no space (pytest's `-k` expression, `-W` filter), from a run of further one-letter flags clustered
    together - both are just 'one dash followed by two or more letters' to the regex above. So this spelling
    is decomposed exactly like a true cluster is, and is refused, naming the refused letter, whenever one of
    its own characters, read in its own case, happens to equal a lowercase member of the refused set:
    `-kverify`'s value is `verify`, which contains `e`; `-Werror`'s value is `error`, same letter again.
    Named here rather than left to look merely 'unaffected', since it was found to be exactly the opposite."""
    assert verify._no_evidence_token(["pytest", "-kverify", "tests"]) == "-e"
    assert verify._no_evidence_token(["pytest", "-Werror", "tests"]) == "-e"


def test_a_single_letter_options_own_attached_value_with_no_refused_letter_is_unaffected(layout):
    """Control for the test above: the same attached-value spelling, carrying no letter that is itself refused,
    is not touched - the per-letter test finds nothing in the refused set, exactly as before this read existed."""
    assert verify._no_evidence_token(["pytest", "-kfoo", "tests"]) is None


def test_a_single_letter_options_own_attached_value_in_uppercase_is_unaffected(layout):
    """Before this task's fix, `-rfE`'s value `fE` was case-folded to `fe` and refused as `-e`, because the
    refused set and the value were compared after both were lowercased - the same regression the module's own
    full-verification case above now covers. The per-letter test now reads each letter in the case the
    declaration wrote it, so `-rfE`'s `E` matches no member of the refused set (which is all lowercase), and
    the option's attached value is unaffected, same as `-kfoo` is for a different reason - no letter of its
    value, in any case, is itself a refused flag."""
    assert verify._no_evidence_token(["pytest", "-rfE", "tests"]) is None


def test_a_single_letter_options_value_spelled_as_a_separate_argument_still_runs(layout):
    """Control for the attached-value refusal: spelling the same value as its own, separate argv entry (no
    `=`, a space instead) is the escape the entry's own clause and Migration note name - `-k verify` and
    `-W error` are a different token each, never matched by the cluster read, and must still reach pytest and
    be accepted on the runner's own exit code, driven through the full verification path over a module with
    one passing test."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    base = _pytest_file(layout, "t_pass_separated_value.py", "def test_verify():\n    assert True\n")
    for spelling in ("-k verify", "-W error"):
        outcome = verify.verify(layout, task, [],
                                declared_tests=[{"command": f"{base} {spelling}", "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is True, spelling


def test_a_clustered_token_with_a_non_letter_character_still_escapes_the_cluster_read(layout):
    """Named limitation, not fixed here: once a token mixes in any character the regex's `[A-Za-z]` does not
    match - ruff's own `-n` (no-cache) immediately followed by `-e`'s (`--exit-zero`'s) value with no space and
    no `=`, `-neoutput.txt`, read by ruff as `-n -e -o utput.txt` - the whole-token, option-name and cluster
    reads above all miss it, the same way they did before this task's fix existed; the refused letter riding
    inside is not seen. Only a deliberate spelling reaches this, and it is not this task's to close."""
    assert verify._no_evidence_token(["ruff", "check", "-neoutput.txt", "pkg"]) is None


def test_a_bare_end_of_options_separator_is_unaffected_by_the_cluster_read(layout):
    """Control beside the existing bare-`-` case: a bare `--` is two characters, not a dash followed by letters,
    and must not be matched by the cluster read either."""
    assert verify._no_evidence_token(["ruff", "check", "--", "pkg"]) is None


def test_a_refusal_read_out_of_a_cluster_names_the_token_it_was_read_from(layout):
    """The refusal message names the one flag it refused, which for a cluster is a letter and not a token the
    operator wrote: read against `-qe` it says `-e`, and read against a one-letter option whose value sits in
    the same token it says `-e` again, for a command that visibly carries no such flag. The message must name
    both - the refused flag and the token that letter was read out of - so the refusal can be acted on from the
    message alone, for a true cluster and for the attached-value spelling the same read decomposes."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    (layout.root / "pkg" / "mod.py").write_text("import os\n\nx = 1\n", encoding="utf-8")
    for flag, token, command in (("-e", "-qe", "ruff check --select F -qe pkg"),
                                 ("-e", "-eq", "ruff check --select F -eq pkg"),
                                 ("-h", "-sh", "ruff check --select F -sh pkg"),
                                 ("-e", "-Werror", "pytest -Werror tests"),
                                 ("-e", "-kverify", "pytest -kverify tests")):
        outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is False, command
        errors = " ".join(str(r.get("error", "")) for r in outcome.report["tests"])
        assert "no-evidence flag" in errors, command
        assert flag in errors, command
        assert token in errors, command          # the message's own text, never merely the echoed command
        assert "allowed_test_commands" not in errors, command


def test_a_refusal_matched_on_a_whole_token_still_names_that_token_alone(layout):
    """Control for the message above: where the refused flag IS a token the command spells, nothing is read out
    of anything, and the message must not say it was - the bare flag, the `=value` spelling and the subcommand
    each name their own token once, with no cluster reading claimed for them."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    for token, command in (("--fix", "ruff check --fix ."),
                           ("--add-noqa=true", "ruff check --select F --add-noqa=true pkg"),
                           ("format", "ruff format .")):
        outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        assert outcome.ok is False, command
        errors = " ".join(str(r.get("error", "")) for r in outcome.report["tests"])
        assert f"no-evidence flag {token!r}," in errors, command
        assert "one letter of" not in errors, command


def test_the_refusal_pair_names_the_flag_and_the_token_it_came_from(layout):
    """Function-level pin of the two halves: for a whole-token read they are the same token, for a cluster the
    flag is the refused letter and the token is what the command wrote, and an argv carrying nothing refused
    answers None - the answer `_no_evidence_token` keeps reporting as the flag alone."""
    assert verify._no_evidence_refusal(["ruff", "check", "--fix", "."]) == ("--fix", "--fix")
    assert verify._no_evidence_refusal(["ruff", "check", "--add-noqa=true", "pkg"]) == ("--add-noqa=true",
                                                                                       "--add-noqa=true")
    assert verify._no_evidence_refusal(["ruff", "check", "--select", "F", "-qe", "pkg"]) == ("-e", "-qe")
    assert verify._no_evidence_refusal(["pytest", "-Werror", "tests"]) == ("-e", "-Werror")
    assert verify._no_evidence_refusal(["ruff", "check", "--select", "F", "pkg"]) is None
    assert verify._no_evidence_token(["ruff", "check", "--select", "F", "-qe", "pkg"]) == "-e"


def test_a_preview_only_diff_does_not_pass_as_evidence_over_an_unfixable_violation(layout):
    """`--diff` implies fix-only semantics without writing: it previews the fixes ruff could make and exits
    non-zero only when there is a fixable finding, so an unfixable violation (`F821`, an undefined name, which
    ruff cannot fix for the obvious reason that it has nothing to rewrite the name into) is neither reported nor
    counted - the declared check exits 0 and the file is never touched. The mode has no honest use as declared
    evidence, so it is refused outright the same way the other no-evidence flags are, naming itself in the
    refusal rather than being let through as an honest form. Control, over the very same package: the plain
    declared check still fails on ruff's own judgement, so it is the mode hiding the finding and not the
    violation itself failing to fire."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    mod.write_text("def f():\n    return undefined_name\n", encoding="utf-8")
    before = mod.read_bytes()
    outcome = verify.verify(layout, task, [],
                            declared_tests=[{"command": "ruff check --select F --diff pkg", "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    errors = " ".join(str(r.get("error", "")) for r in outcome.report["tests"])
    assert "no-evidence flag" in errors
    assert "--diff" in errors
    assert "allowed_test_commands" not in errors
    assert mod.read_bytes() == before

    make_task(layout, "H")
    honest_task = tasks.load(layout, "H")
    honest = verify.verify(layout, honest_task, [],
                           declared_tests=[{"command": "ruff check --select F pkg", "exit_code": 0}],
                           require_tests=True)
    assert honest.ok is False
    assert any(r.get("exit_code") == 1 for r in honest.report["tests"])


@pytest.mark.parametrize("stdin_mode", ("inherited", "devnull"))
@pytest.mark.parametrize("command", (
    "ruff check --select F --stdin-filename pkg/mod.py",
    "ruff check --select F -",
), ids=("stdin_filename", "bare_dash"))
def test_a_check_that_reads_its_input_from_the_stream_does_not_pass_as_evidence(layout, monkeypatch, command,
                                                                                  stdin_mode):
    """`--stdin-filename` makes ruff read the code to check from standard input and only *name* the path
    afterward; a bare `-` names standard input as the path itself, with the same effect. Either way the
    verifier's own re-run gives a declared command no input of its own, so the check lints an empty stream and
    reports nothing about the file it names or the package it was pointed at - checked whether the child's own
    stdin is inherited (the inline verification path, which passes no `stdin=` of its own at this head) or the
    null device (the process-job path, `adapters/process.py`'s own spawn, simulated here by forcing the re-run's
    own `subprocess.run` to that). Each (command, stdin_mode) pair is its own case, so one reproducing the shape
    can never hide another that does not."""
    import subprocess as _subprocess

    real_run = _subprocess.run

    def _devnull_run(argv, **kwargs):
        kwargs["stdin"] = _subprocess.DEVNULL
        return real_run(argv, **kwargs)

    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    mod.write_text("import os\n\nx = 1\n", encoding="utf-8")
    before_bytes = mod.read_bytes()

    monkeypatch.setattr(verify.subprocess, "run", _devnull_run if stdin_mode == "devnull" else real_run)
    make_task(layout, "S")
    task = tasks.load(layout, "S")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    monkeypatch.setattr(verify.subprocess, "run", real_run)
    assert outcome.ok is False
    assert mod.read_bytes() == before_bytes


def test_the_honest_declaration_over_the_same_stream_reading_package_still_fails_on_ruffs_own_judgement(layout):
    """Control for the four cases above, over the same package: the plain declared check still fails on ruff's
    own judgement, so it is the stream read hiding the finding in each of those cases and not the violation
    itself failing to fire."""
    (layout.root / "pkg").mkdir()
    (layout.root / "pkg" / "mod.py").write_text("import os\n\nx = 1\n", encoding="utf-8")
    make_task(layout, "SH")
    honest_task = tasks.load(layout, "SH")
    honest = verify.verify(layout, honest_task, [],
                           declared_tests=[{"command": "ruff check --select F pkg", "exit_code": 0}],
                           require_tests=True)
    assert honest.ok is False
    assert any(r.get("exit_code") == 1 for r in honest.report["tests"])
    assert verify._no_evidence_token(["ruff", "check", "--select", "F", "pkg"]) is None


@pytest.mark.parametrize("command_kind,expected_exit", (("pytest", 0), ("unittest", 0), ("ruff", 1)))
def test_making_the_childs_stdin_explicit_does_not_change_an_honest_runners_own_judgement(layout, monkeypatch,
                                                                                            command_kind,
                                                                                            expected_exit):
    """This fix gives every declared command's own child process an explicit, empty stdin
    (`subprocess.DEVNULL`, `verify.py`'s own default from this commit on) rather than whatever this process's
    own happens to be - so the inline verification path (which used to inherit) and the process-job path
    (already `DEVNULL`, `adapters/process.py`) agree, and a declared command can no longer inherit a terminal
    and block on it. The control has to probe the actual change: this fix's own default (no override here,
    `DEVNULL` already) against a wrapper that strips `stdin` from the child's own kwargs so the child inherits
    this process's stdin instead - the shape every declared command ran under before this fix - not a second
    copy of the same override forced on top of itself, which would hold by construction and prove nothing.
    Probed against one honest declaration of each allowed runner - pytest, `python -m unittest` and `ruff
    check` - with each lane's own recorded exit code asserted explicitly against the runner's own judgement (0
    for pytest and unittest, 1 for ruff over a violation it finds), so a refused or unrun command - whose own
    recorded `exit_code` is `None` - fails the case instead of comparing equal to itself. No honest declaration
    of any of these three reads its own input from the stream, so making the child's stdin explicit changes
    none of their behaviour; a project's own configured allow-list entry, or its own test code that happens to
    read standard input under an honest declaration, is not probed here and is not covered by that claim."""
    import subprocess as _subprocess

    real_run = _subprocess.run

    def _inherited_run(argv, **kwargs):
        kwargs.pop("stdin", None)
        return real_run(argv, **kwargs)

    if command_kind == "pytest":
        command = _pytest_file(layout, "t_stdin_probe_pytest.py", "def test_ok():\n    assert True\n")
    elif command_kind == "unittest":
        (layout.root / "t_stdin_probe_unittest.py").write_text(
            "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n"
            "        self.assertTrue(True)\n",
            encoding="utf-8")
        command = f"{sys.executable} -m unittest t_stdin_probe_unittest"
    else:
        (layout.root / "pkg_stdin_probe").mkdir()
        (layout.root / "pkg_stdin_probe" / "mod.py").write_text("import os\n\nx = 1\n", encoding="utf-8")
        command = "ruff check --select F pkg_stdin_probe"

    results = {}
    for label, inherited in (("default", False), ("inherited", True)):
        monkeypatch.setattr(verify.subprocess, "run", _inherited_run if inherited else real_run)
        make_task(layout, f"R{label}")
        task = tasks.load(layout, f"R{label}")
        outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                                require_tests=True)
        codes = [r.get("exit_code") for r in outcome.report["tests"]]
        assert codes == [expected_exit], (command_kind, label, outcome.report["tests"])
        results[label] = codes
    monkeypatch.setattr(verify.subprocess, "run", real_run)
    assert results["default"] == results["inherited"], command_kind


def test_a_modified_lint_declarations_observation_names_every_pin_it_appended(layout):
    """The observation for a declared `ruff check` records only the declared text, the interpreter, the cwd and
    the PATH it ran with - never the argv this module actually built for it, so a project's own `ruff.toml`
    turning fixing on (both of its settings, here) leaves the two overrides that defeated it with no trace in
    the record at all, even though the declared check still fails honestly and the file stays untouched. The
    observation's own `command` must stay exactly the declared text (nothing is rewritten in place), and its new
    `argv` key must carry both overrides actually appended."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "ruff.toml").write_text("fix = true\nfix-only = true\n", encoding="utf-8")
    (layout.root / "pkg").mkdir()
    mod = layout.root / "pkg" / "mod.py"
    mod.write_text("import os\n\nx = 1\n", encoding="utf-8")
    before = mod.read_bytes()
    command = "ruff check --select F pkg"
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is False
    assert mod.read_bytes() == before
    obs = outcome.report["tests"][0]
    assert obs["command"] == command
    assert obs["exit_code"] == 1
    assert "argv" in obs, obs
    assert "--no-fix" in obs["argv"] and "--no-fix-only" in obs["argv"], obs["argv"]


def test_a_modified_test_runners_observation_names_the_basetemp_it_pinned(layout):
    """Same gap, the test-runner side: the observation already names the verifier's own pinned `--basetemp` in
    its own `basetemp` key, but the argv it was spliced into was never recorded, so a reader could not tell
    whether the rewrite actually reached the child's own command line or merely sits beside it as a parallel
    note. The observation's own `argv` must name the basetemp exactly where the child actually received it."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    command = _pytest_file(layout, "t_pass_argv_basetemp.py", "def test_ok():\n    assert True\n")
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is True
    obs = outcome.report["tests"][0]
    assert "basetemp" in obs
    assert "argv" in obs, obs
    assert f"--basetemp={obs['basetemp']}" in obs["argv"], obs["argv"]


def test_an_unmodified_declarations_observation_names_an_argv_equal_to_it(layout):
    """Neither `_isolate_pytest` nor `_pin_ruff_no_fix` touches a `python -m unittest` declaration, and the
    interpreter substitution this module always applies is a no-op when the declaration already names the same
    interpreter path it would resolve to - so for a declaration this module does not modify at all, the
    recorded argv must equal the declaration's own parsed tokens exactly, never the absence this observation
    left it at before this fix."""
    make_task(layout, "T")
    task = tasks.load(layout, "T")
    (layout.root / "t_pass_argv_unmodified.py").write_text(
        "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n"
        "        self.assertTrue(True)\n",
        encoding="utf-8")
    command = f"{sys.executable} -m unittest t_pass_argv_unmodified"
    outcome = verify.verify(layout, task, [], declared_tests=[{"command": command, "exit_code": 0}],
                            require_tests=True)
    assert outcome.ok is True
    obs = outcome.report["tests"][0]
    assert "argv" in obs, obs
    assert obs["argv"] == verify.test_argv(command)
