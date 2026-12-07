"""tools/commit_message_check.py: holds a commit's subject and body to the rule `tests/test_project_references.py`
already holds the rest of this repository to. Loaded the same way `tests/test_catalog.py` loads
`tools/catalog_check.py`: `importlib`, not an installed entry point, so this file is the second front door onto
the same code the commit-msg hook and the pull-request workflow step both call. Every sample message below is
invented for this test alone and names no real commit, document or identifier of any project -- one per shape
the guard already holds the rest of this repository to, plus one clean message that carries none of them. Each
sample token is built by concatenating two halves that, read on their own line, match none of the guard's own
shapes: written whole, the same text is exactly what a refused commit body once looked like, so the guard's own
`tests/test_project_references.py` scan of this file's source finds nothing to add to its baseline."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _commit(repo: Path, path: str, message: str) -> None:
    (repo / path).write_text(message, encoding="utf-8")
    _git(repo, "add", path)
    _git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def checker():
    spec = importlib.util.spec_from_file_location("commit_message_check_under_test",
                                                   REPO / "tools" / "commit_message_check.py")
    mod = importlib.util.module_from_spec(spec)
    # Registered before exec: the module's own `@dataclass` resolves its string annotations (`from __future__
    # import annotations`) by looking itself up in `sys.modules`, which a module loaded by path alone never is.
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


# Built by concatenation, not written whole, so this file's own source carries none of the shapes it tests for.
# Each value is also chosen with no counterpart anywhere in this framework repository or the project that
# commissions its development, and (for the task id) not on `ALLOWED_TASK_IDS` either, so the sample is refused
# for carrying the *shape* alone, never because it happens to also be a real pointer.
_TASK_ID = "T" + "97-42"
_RELEASE_RECORD_PATH = "docs/releases/" + "9.9.9/"
_DESIGN_DOCUMENT = "LEDGER_DESIGN" + ".md"
_REVIEW_FINDING_ID = "V" + "Q-07"
_BARE_FINDING_CODE = "N" + "52"

# (label, subject, body, expected shapes refused -- empty for a message that passes clean)
SIX_SAMPLES = [
    ("task id", "tidy the retry queue",
     f"see the run folder runs/{_TASK_ID}/log for the trace that found it", ["task id"]),
    ("release record path", "restate the backoff rule",
     f"written up under {_RELEASE_RECORD_PATH} before anyone opened it", ["a record's path"]),
    ("untracked design document", "fold the two code paths together",
     f"follows the shape {_DESIGN_DOCUMENT} gives it", ["a document this repository does not track"]),
    ("hyphenated finding id", "close the longstanding gap",
     f"fixes the hole a past review numbered {_REVIEW_FINDING_ID}", ["review-finding id"]),
    ("bare finding code", "make the retry idempotent",
     f"closes {_BARE_FINDING_CODE} for good", ["a bare review-finding code"]),
    ("clean message", "tighten the retry backoff",
     "nothing here points at a record outside this repository", []),
]


def test_six_invented_samples_get_the_verdict_each_deserves(checker):
    for label, subject, body, expected_shapes in SIX_SAMPLES:
        violations = checker.scan_message(subject, body)
        got_shapes = [v.shape for v in violations]
        if expected_shapes:
            assert got_shapes == expected_shapes, f"{label}: expected {expected_shapes}, got {got_shapes}"
        else:
            assert not violations, f"{label}: expected a clean pass, got {violations}"


def test_a_refusal_names_the_shape_and_the_line(checker):
    violations = checker.scan_message("tidy the retry queue",
                                      f"first line is clean\nsee the run folder runs/{_TASK_ID}/log for the trace")
    assert len(violations) == 1
    v = violations[0]
    assert v.shape == "task id"
    assert v.line_no == 4  # subject, blank line, then the two body lines
    assert _TASK_ID in v.matched
    assert _TASK_ID in v.line_text


def test_a_clean_subject_and_body_passes(checker):
    violations = checker.scan_message("tighten the retry backoff before the queue drains",
                                      "nothing here points at a record outside this repository")
    assert violations == []


def test_commit_msg_hook_argument_refuses_the_message_file(checker, tmp_path):
    msg_file = tmp_path / "COMMIT_EDITMSG"
    msg_file.write_text(f"tidy the retry queue\n\nsee the run folder runs/{_TASK_ID}/log for the trace\n",
                        encoding="utf-8")
    assert checker.main([str(msg_file)]) == 1


def test_commit_msg_hook_argument_accepts_a_clean_message_file(checker, tmp_path):
    msg_file = tmp_path / "COMMIT_EDITMSG"
    msg_file.write_text("tighten the retry backoff before the queue drains\n\n"
                        "nothing here points at a record outside this repository\n", encoding="utf-8")
    assert checker.main([str(msg_file)]) == 0


@pytest.fixture
def disposable_repo(tmp_path) -> Path:
    """A throwaway git repository, never this framework repository itself, with one clean commit to branch from."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    _commit(repo, "a.txt", "tighten the retry backoff before the queue drains\n\n"
                           "nothing here points at a record outside this repository")
    return repo


def test_range_argument_refuses_a_commit_whose_body_carries_the_shape(checker, disposable_repo, capsys):
    base = subprocess.run(["git", "-C", str(disposable_repo), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout.strip()
    _commit(disposable_repo, "b.txt",
           f"tidy the retry queue\n\nsee the run folder runs/{_TASK_ID}/log for the trace that found it")
    head = subprocess.run(["git", "-C", str(disposable_repo), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout.strip()
    rc = checker.main(["--range", f"{base}..{head}", "--root", str(disposable_repo)])
    out = capsys.readouterr().out
    assert rc == 1
    assert head[:12] in out
    assert "task id" in out
    assert _TASK_ID in out


def test_range_argument_accepts_a_range_of_clean_commits(checker, disposable_repo, capsys):
    base = subprocess.run(["git", "-C", str(disposable_repo), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout.strip()
    _commit(disposable_repo, "b.txt", "fold the two retry code paths together\n\n"
                                      "nothing here points at a record outside this repository")
    head = subprocess.run(["git", "-C", str(disposable_repo), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout.strip()
    rc = checker.main(["--range", f"{base}..{head}", "--root", str(disposable_repo)])
    assert rc == 0
    assert capsys.readouterr().out == ""


# Built by concatenation, like the samples above, so this file's own source carries none of the shape it
# tests for. Three invented ids of the two-letter-round-digit-hyphen-digits family (the shape a round-scoped
# review label uses) -- none a real id of any project, this repository's own history included.
_ROUND_FAMILY_SAMPLES = ["ZX" + "9-14", "KV" + "3-07", "QW" + "6-22"]


def test_the_two_letter_round_family_is_refused_a_framework_prefix_body_is_not(checker):
    """A two-letter, round-digit, hyphen, digits id passed through this check unheld until the shape was
    widened to cover it: each of three invented samples of that shape must be refused here exactly as it
    would be refused by `SIX_SAMPLES` above. A body carrying only this repository's own `RF-`/`OT-` prefixes,
    never that family, must stay clean."""
    for token in _ROUND_FAMILY_SAMPLES:
        violations = checker.scan_message("fix: tidy the retry queue", f"closes a gap found as {token}")
        assert violations, f"{token} should be refused for carrying the two-letter round-number family shape"
    clean = checker.scan_message("fix: tidy the retry queue",
                                 "closes RF-16 and OT-02, this repository's own refusal and owner-task codes")
    assert clean == []


# This repository's own ordinary vocabulary: three algorithm names and a paper size, freed by a named literal,
# and two pull-request references, freed by the `PR-` safe prefix. The shape each would otherwise match is
# untouched, so every other member of its own family (the nine controls below) stays held. The two filename
# rows are not ids and are freed by `tests/test_project_references.py`'s own filename rule instead.
FIRST_LIST_LITERALS = ["HS-256", "RS-256", "ES-256", "A4-10"]
FIRST_LIST_PR_PREFIXED = ["PR-35", "PR-128"]


def test_the_first_lists_literals_and_pr_prefix_pass_clean(checker):
    for token in FIRST_LIST_LITERALS + FIRST_LIST_PR_PREFIXED:
        violations = checker.scan_message("fix: tidy the retry queue", f"see {token} for the detail")
        assert violations == [], f"{token} should pass clean, got {violations}"


# Nine controls, each an invented id, never a real id of any project. Every one must be refused regardless of
# the first list's own exemptions above -- the last three are held by a named prefix (the
# decision/inbox/issue id shapes) rather than by the review-finding shape itself. Built by concatenation, like
# the samples above, at a split point that cannot itself be mistaken for a shorter id or a bare code, so this
# file's own source carries none of the shapes it tests for.
NINE_CONTROLS = [
    "VX" + "7-04",
    "Q" + "8-41",
    "D-74" + "2",
    "H-61" + "8",
    "I-30" + "5",
    "MW" + "-417",
    "N" + "7-4",
    "B5" + "-9",
    "ZQ" + "-06",
]


def test_the_nine_controls_stay_refused(checker):
    for token in NINE_CONTROLS:
        violations = checker.scan_message("fix: tidy the retry queue", f"see {token} for the detail")
        assert violations, f"{token} should still be refused"


# The prefix frees a pull-request reference by its digit run alone, nothing past it: a token that keeps going
# past the digits with a letter is a different id than the one the prefix exists for, and goes back to being
# held like any other two-letter-hyphen-digits shape. Built by concatenation, like the samples above, so this
# file's own source does not carry the now-refused shape.
_NARROWED_REFUSED = ["PR-35" + "b", "PR-35" + "a"]
# Neither token carries a digit straight after the hyphen, so the id pattern this check applies never matches
# either one at all -- outside the shape the prefix narrows, passing for that reason and not because the
# prefix frees them.
_OUTSIDE_ID_SHAPE = ["PR-", "PR-x"]


def test_the_pr_prefix_takes_digits_only(checker):
    """Narrowing the prefix to a pure digit run must not move anything on the first list or the nine controls:
    both stay exactly as `test_the_first_lists_literals_and_pr_prefix_pass_clean` and
    `test_the_nine_controls_stay_refused` already found them. Only a trailing letter past the digits is newly
    held; a token with no digit after the hyphen at all was never reached by the prefix either way."""
    for token in FIRST_LIST_LITERALS + FIRST_LIST_PR_PREFIXED:
        violations = checker.scan_message("fix: tidy the retry queue", f"see {token} for the detail")
        assert violations == [], f"{token} should still pass clean, got {violations}"
    for token in NINE_CONTROLS:
        violations = checker.scan_message("fix: tidy the retry queue", f"see {token} for the detail")
        assert violations, f"{token} should still be refused"
    for token in _NARROWED_REFUSED:
        violations = checker.scan_message("fix: tidy the retry queue", f"see {token} for the detail")
        assert violations, f"{token} should be refused now that the prefix admits a digit run only"
    for token in _OUTSIDE_ID_SHAPE:
        violations = checker.scan_message("fix: tidy the retry queue", f"see {token} for the detail")
        assert violations == [], f"{token} should pass clean: the id pattern never matches it at all"
