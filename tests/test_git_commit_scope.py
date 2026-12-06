"""`git commit` permission rules the claude_cli adapter emits for a worker session. A worker is sent to
work in a directory a task names as one of its own `test_roots` (a release worktree, say) and must be able
to commit there with one plain command; it must never be able to commit in this project's own checkout in
any of the spellings `_commit_deny_rules_for` enumerates (the cases below name the list) -- a relative
subdirectory name with no leading dot and a `..` traversal from an allowed root are not literal text a
prefix rule can name, so neither is claimed as refused either. Invented paths throughout: "widget-lib" is
not a real project."""
from pathlib import Path

from supervisor import packets, tasks
from supervisor.adapters.claude_cli import GIT_DENY
from tests.conftest import make_task


def _other_checkout(tmp_path) -> Path:
    other = tmp_path.parent / "widget-lib"
    other.mkdir(exist_ok=True)
    return other


def _sibling_checkout(layout) -> Path:
    """A repository beside this project's own checkout whose path merely begins with it (`<root>-other`),
    the shape of a release worktree named after the project it releases -- not a subdirectory of the project
    and not related to it by directory hierarchy at all, only by the two paths sharing a string prefix."""
    project_root = Path(layout.root).resolve()
    sibling = project_root.parent / (project_root.name + "-other")
    sibling.mkdir(exist_ok=True)
    return sibling


def _prepared_command(layout, task_id):
    from supervisor.adapters import REGISTRY
    ad = REGISTRY["claude_cli"]
    spec = ad.prepare(layout, tasks.load(layout, task_id), f"{task_id}.a1")
    return ad.command(spec)


def test_a_declared_test_root_outside_the_project_may_commit_there_in_one_plain_form(layout, tmp_path):
    other = _other_checkout(tmp_path)
    make_task(layout, "T", test_roots=[str(other)])
    argv = _prepared_command(layout, "T")
    allow = argv[argv.index("--allowedTools") + 1: argv.index("--disallowedTools")]
    other_posix = other.resolve().as_posix()
    other_native = str(other.resolve())
    assert f"Bash(git -C {other_posix} commit *)" in allow
    assert f"Bash(git -C {other_native} commit *)" in allow
    assert allow.count(f"Bash(git -C {other_posix} commit *)") == 1


def test_a_commit_naming_this_projects_own_checkout_is_refused_in_both_spellings(layout, tmp_path):
    other = _other_checkout(tmp_path)
    make_task(layout, "T", test_roots=[str(other)])
    argv = _prepared_command(layout, "T")
    deny = argv[argv.index("--disallowedTools") + 1:]
    assert "Bash(git commit *)" in deny                              # the bare verb, unchanged
    project_posix = Path(layout.root).resolve().as_posix()
    assert f"Bash(git -C {project_posix} commit *)" in deny           # the same verb, named with a path flag
    assert f"Bash(git -C {project_posix}/* commit *)" in deny         # a subdirectory, or the same path with a trailing separator
    assert "Bash(git -C .* commit *)" in deny                         # a worker's own cwd, which already is the project root
    assert "Bash(git --git-dir=* commit *)" in deny                   # a wholly different flag, naming any repository at all
    assert "Bash(git --git-dir * commit *)" in deny


def test_the_brief_states_the_one_working_commit_form_in_one_sentence(layout, tmp_path):
    other = _other_checkout(tmp_path)
    make_task(layout, "T", test_roots=[str(other)])
    brief = packets.delivery_brief(layout, tasks.load(layout, "T"))
    assert "git -C <root> commit -F <message file>" in brief
    assert "this project's own checkout" in brief


def test_the_other_four_deny_rows_are_unchanged():
    assert GIT_DENY[:4] == ["Bash(git push *)", "Bash(git reset *)", "Bash(git checkout *)", "Bash(git rebase *)"]
    assert "Bash(git commit *)" in GIT_DENY


def test_a_commit_naming_this_project_in_the_cheap_neighbouring_spellings_is_refused(layout, tmp_path):
    """Cheap spellings a prefix rule can still enumerate, each cheap because it names a fixed flag or a fixed
    alternate spelling of the project root rather than a value the rule would have to vary: a global `-c`
    option before the verb, `--no-pager`, both `--work-tree` forms, the lower-case-drive spelling of the
    project root (a case-insensitive filesystem), and, when the fixture root is actually drive-lettered, its
    `/<drive>/<rest>` Git Bash spelling -- the fixture root is a real OS path, posix on a POSIX checkout, so
    that last spelling is only ever meaningful on Windows."""
    other = _other_checkout(tmp_path)
    make_task(layout, "T", test_roots=[str(other)])
    argv = _prepared_command(layout, "T")
    deny = argv[argv.index("--disallowedTools") + 1:]
    assert "Bash(git -c * commit *)" in deny
    assert "Bash(git --no-pager commit *)" in deny
    assert "Bash(git --work-tree=* commit *)" in deny
    assert "Bash(git --work-tree * commit *)" in deny
    project_posix = Path(layout.root).resolve().as_posix()
    lower = project_posix.lower()
    assert f"Bash(git -C {lower} commit *)" in deny
    if len(project_posix) > 1 and project_posix[1] == ":" and project_posix[0].isalpha():
        gitbash = "/" + project_posix[0].lower() + project_posix[2:]
        assert f"Bash(git -C {gitbash} commit *)" in deny


def _rule_matches(rule: str, cmd: str) -> bool:
    import fnmatch
    body = rule[len("Bash("):-1]
    if body.endswith(" *"):
        prefix = body[:-2]
        if "*" in prefix:
            return fnmatch.fnmatchcase(cmd, body) or fnmatch.fnmatchcase(cmd, prefix)
        return cmd == prefix or cmd.startswith(prefix + " ")
    return fnmatch.fnmatchcase(cmd, body) if "*" in body else cmd == body


def test_a_relative_subdirectory_and_a_traversal_are_not_claimed_as_refused(layout, tmp_path):
    """A relative directory name with no leading dot, and a `..` traversal from an allowed root, both reach
    this project's checkout, but a prefix rule matches literal text and neither spelling is literal text a
    rule can name in advance. The deny list makes no claim about either -- the words say so instead of
    claiming a class the mechanism cannot enumerate."""
    other = _other_checkout(tmp_path)
    make_task(layout, "T", test_roots=[str(other)])
    argv = _prepared_command(layout, "T")
    deny = argv[argv.index("--disallowedTools") + 1:]
    relative_subdir = "git -C docs commit -F msg.txt"
    traversal = f"git -C {other.resolve().as_posix()}/../../.. commit -F msg.txt"
    assert not any(_rule_matches(rule, relative_subdir) for rule in deny)
    assert not any(_rule_matches(rule, traversal) for rule in deny)


def test_a_sibling_whose_path_begins_with_the_projects_own_path_may_commit_in_one_plain_form(layout, tmp_path):
    """A repository named `<root>-other`, beside this project's own checkout, is not inside it and not a
    subdirectory of it -- only its path, as a string, happens to begin with the project's own. A task may
    declare it as a `test_roots` entry, which earns it an exact-path allow rule; a wildcard-suffixed deny rule
    built with no boundary character also matches it (the deny list's own path plus any suffix at all), and a
    deny beats an allow. The one plain commit form the brief states must go through."""
    sibling = _sibling_checkout(layout)
    make_task(layout, "T", test_roots=[str(sibling)])
    argv = _prepared_command(layout, "T")
    allow = argv[argv.index("--allowedTools") + 1: argv.index("--disallowedTools")]
    deny = argv[argv.index("--disallowedTools") + 1:]
    commit_cmd = f"git -C {sibling.resolve().as_posix()} commit -F msg.txt"
    assert any(_rule_matches(rule, commit_cmd) for rule in allow)
    assert not any(_rule_matches(rule, commit_cmd) for rule in deny)


def test_a_commit_naming_the_projects_own_path_exactly_is_still_refused(layout, tmp_path):
    sibling = _sibling_checkout(layout)
    make_task(layout, "T", test_roots=[str(sibling)])
    argv = _prepared_command(layout, "T")
    deny = argv[argv.index("--disallowedTools") + 1:]
    project_posix = Path(layout.root).resolve().as_posix()
    commit_cmd = f"git -C {project_posix} commit -F msg.txt"
    assert any(_rule_matches(rule, commit_cmd) for rule in deny)


def _exact_rules(rules):
    return [r for r in rules if r.startswith("Bash(git -C ") and r.endswith(" commit *)")
            and "*" not in r[len("Bash(git -C "):-len(" commit *)")]]


def test_the_deny_rules_spelling_list_is_unchanged():
    """Narrowing where the wildcard rules end must not add a spelling or drop one: still the same four for a
    genuine Windows drive-letter path -- the exact path, its native-separator form, its lower-case-drive form
    and its `/<drive>/<rest>` Git Bash form -- asserted together, not one at a time. Pure path classes drive
    both shapes through the helper directly, so neither case depends on the platform the test happens to run
    on: a real `Path` built from a Windows-looking string and resolved on a POSIX checkout does not stay
    drive-lettered (it resolves under the runner's own working directory instead), which is a different,
    harmless path shape, not the one this test means to pin."""
    from pathlib import PurePosixPath, PureWindowsPath
    from supervisor.adapters.claude_cli import _commit_deny_rules_for

    win = PureWindowsPath("D:/Repos/Widget-Lib")
    posix, native = win.as_posix(), str(win)
    exact = _exact_rules(_commit_deny_rules_for(win))
    assert exact == [f"Bash(git -C {s} commit *)" for s in
                      (posix, native, posix.lower(), "/" + posix[0].lower() + posix[2:])]

    nix = PurePosixPath("/home/runner/work/ProjectSupervisor/ProjectSupervisor/widget-lib")
    posix = nix.as_posix()
    exact = _exact_rules(_commit_deny_rules_for(nix))
    assert exact == [f"Bash(git -C {s} commit *)" for s in (posix, posix.lower())]


def test_the_four_other_deny_rows_are_unchanged_as_a_list():
    assert GIT_DENY[:4] == ["Bash(git push *)", "Bash(git reset *)", "Bash(git checkout *)", "Bash(git rebase *)"]
