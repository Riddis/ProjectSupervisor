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
    assert f"Bash(git -C {project_posix}* commit *)" in deny          # a subdirectory, or the same path with a trailing separator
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
    """Six spellings a prefix rule can still enumerate, each cheap because it names a fixed flag or a fixed
    alternate spelling of the project root rather than a value the rule would have to vary: a global `-c`
    option before the verb, `--no-pager`, both `--work-tree` forms, the lower-case-drive spelling of the
    project root (a case-insensitive filesystem), and its `/<drive>/<rest>` Git Bash spelling."""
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
    gitbash = "/" + project_posix[0].lower() + project_posix[2:]
    assert f"Bash(git -C {lower} commit *)" in deny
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
