"""A proposed plan's prose `checks` entry (§1.3's `checks_to_tests`) must be told apart from a real command by
one test alone: whether it matches this project's own allow-listed test commands (`supervisor.verify`). A check
whose first word happens to be found on the process's own PATH, or whose first token happens to name a file
that exists beside the process's own working directory, is prose like any other -- not a command -- whenever
neither is true of the project root the plan is actually validated against.

Generalised, in neutral terms, from seven prose entries once refused as authored commands for exactly that
reason: a sentence beginning with a common word (never resolves to anything); a path to a project document
that does not exist anywhere; and -- the two shapes that were wrongly kept as commands and refused -- a path to
a project document that DOES exist, but only beside the process's own working directory, never inside the
project the plan is validated against. Two further cases below are not among the seven: a prose check with an
apostrophe (the parser the fix delegates to raises on an unclosed quote, and an apostrophe is exactly one, with
no partner later in the string) must still read as prose, not crash validation; and resolving against the
project's own configured allow-list, not the module's own default, needs a fixture project whose configuration
actually differs from that default to be proved at all."""
from __future__ import annotations

import pytest

from supervisor import plans, testing
from tests.conftest import make_task
from tests.test_plans import base_plan

PROSE_SHAPES = [
    "The summary enumerates every open item in the queue and confirms nothing else changed.",
    "docs/plan/draft-notes.md records the outcome of the review.",
    "docs/releases/outcome-notes.md exists and names the final result.",
    "No change to the retry budget, the grant counter or the held flag: both earlier fixes stay in place.",
    "docs/reports/final-summary.md names the pushed head and its green conclusion.",
    "On the merged head, a fresh log shows every leg green and nothing else changed.",
    "summary.json exists at artifacts/migration/reviewed/summary.json and parses as a plain object.",
]


@pytest.fixture
def relocated_cwd(tmp_path_factory, monkeypatch):
    """A working directory distinct from the plan's own project root, carrying the two paths two of
    `PROSE_SHAPES` name -- reproducing exactly the condition that once kept them as commands: the file is real,
    but only beside the process, never inside the project `layout` builds elsewhere."""
    cwd = tmp_path_factory.mktemp("elsewhere")
    (cwd / "docs" / "releases").mkdir(parents=True)
    (cwd / "docs" / "releases" / "outcome-notes.md").write_text("x", encoding="utf-8")
    (cwd / "docs" / "reports").mkdir(parents=True)
    (cwd / "docs" / "reports" / "final-summary.md").write_text("x", encoding="utf-8")
    monkeypatch.chdir(cwd)
    return cwd


@pytest.mark.parametrize("prose", PROSE_SHAPES)
def test_prose_check_is_normalised_whatever_its_first_token_looks_like(layout, relocated_cwd, prose):
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"checks": [prose]}}])
    report, refusals = plans.validate(doc, layout)
    assert refusals == [], f"{prose!r} was kept as a command and refused: {refusals}"
    assert [n["code"] for n in report.normalised] == ["checks_to_tests"]


def test_a_path_beside_the_process_is_not_a_command_inside_a_different_project(layout, relocated_cwd):
    """The same case as the two `PROSE_SHAPES` entries above, isolated: a file genuinely exists at the given
    relative path beside the process's own working directory and nowhere inside the project `layout` names, so
    resolving against the project root (rather than the process) must still read it as prose."""
    assert (relocated_cwd / "docs" / "releases" / "outcome-notes.md").is_file()
    assert not (layout.root / "docs" / "releases" / "outcome-notes.md").is_file()
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                         "fields": {"checks": ["docs/releases/outcome-notes.md exists and names the final result."]}}])
    report, refusals = plans.validate(doc, layout)
    assert refusals == []
    assert [n["code"] for n in report.normalised] == ["checks_to_tests"]


def test_a_word_on_path_is_not_a_command_unless_the_allow_list_names_it(layout, relocated_cwd):
    """A check beginning with a word the process's own PATH resolves (an interpreter, a VCS tool) is still
    prose, never a command, unless the allow-list itself names it: the allow-list is the only test, not a
    stand-in word search."""
    import shutil
    assert shutil.which("git") is not None
    make_task(layout, "T1", status="BLOCKED")
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                         "fields": {"checks": ["git log on the merged head shows both commits present."]}}])
    report, refusals = plans.validate(doc, layout)
    assert refusals == []
    assert [n["code"] for n in report.normalised] == ["checks_to_tests"]


def test_a_prose_check_with_an_apostrophe_does_not_crash_validation(layout, relocated_cwd):
    """`verify.permitted` (what `_resolves` now delegates to) parses a `checks` entry with `shlex.split(...,
    posix=False)`, which raises `ValueError` on an unclosed quote -- and a bare apostrophe inside ordinary
    English prose ("the team's", "doesn't") is exactly that: one quote character with no partner later in the
    string. `plans.validate()` is documented to never raise on a malformed document; an unparsable `checks`
    entry must read as prose (moved to `tests`), the same as any other non-command string, not escape as an
    uncaught exception that would kill the whole diagnosis-ingest call around it."""
    make_task(layout, "T1", status="BLOCKED")
    prose = "The team's own summary names every outstanding item and confirms nothing else changed."
    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"checks": [prose]}}])
    report, refusals = plans.validate(doc, layout)
    assert refusals == []
    assert [n["code"] for n in report.normalised] == ["checks_to_tests"]


def test_resolution_follows_the_project_s_own_allow_list_not_the_module_default(tmp_path_factory, monkeypatch):
    """The root-dependence half of the fix, proved directly: a fixture project whose own `config/routing.yaml`
    names an allow-list the module's own default (`verify.ALLOWED_TEST_COMMANDS`) does not carry at all.
    `checks_to_tests` has already run by the time a *kept* entry is judged, so "kept" and "moved" are told apart
    without a live verification run by what happens next: a *kept* command is executable contract content an
    authored (not already on the task's own contract) entry may never add -- RF-03 -- while a *moved* one lands
    in `tests`, which RF-03 does not police at all. A `checks` entry naming the project's own configured tool
    trips RF-03 (kept); the same plan's entry naming a default-only tool absent from this project's configured
    list does not (moved) -- the opposite of what either entry would do read against the module default, so
    this only passes when resolution actually reads the project's own `layout`, never a process-wide or
    module-wide constant."""
    root = tmp_path_factory.mktemp("custom-project")
    lay = testing.project(root, routing={"verification": {"allowed_test_commands": ["widget check"]}})
    monkeypatch.chdir(tmp_path_factory.mktemp("elsewhere-again"))
    make_task(lay, "T1", status="BLOCKED")

    doc = base_plan(ops=[{"op": "patch_contract", "task": "T1", "fields": {"checks": ["widget check"]}}])
    _, refusals = plans.validate(doc, lay)
    assert [r["code"] for r in refusals] == ["RF-03"], \
        "the project's own configured command must be kept as a check, not moved to tests"

    doc2 = base_plan(ops=[{"op": "patch_contract", "task": "T1",
                          "fields": {"checks": ["pytest tests/test_widget.py"]}}])
    report2, refusals2 = plans.validate(doc2, lay)
    assert refusals2 == [], \
        "a default-only command absent from this project's configured list must move to tests, not be kept"
    assert [n["code"] for n in report2.normalised] == ["checks_to_tests"]
