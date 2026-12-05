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


def test_the_last_reviews_own_id_family_is_refused_a_framework_prefix_body_is_not(checker):
    """A past review's own id family -- two letters, a round digit, a hyphen, then digits -- passed through
    this check unheld: three real commit bodies after v2.10.0 cite it directly, so each must be refused here
    exactly as it would be refused by this file's own invented samples above; the real commit text is read
    live by its own sha (never written into this repository's source), so nothing of another project's review
    history is ever committed here even as a regression fixture. A body carrying only this repository's own
    `RF-`/`OT-` prefixes, never that family, must stay clean."""
    shas = ["8e10591", "9b1738d", "7885ad2"]
    for sha in shas:
        raw = subprocess.run(["git", "-C", str(REPO), "log", "-1", "--format=%B", sha],
                             check=True, capture_output=True, text=True).stdout
        lines = [ln for ln in raw.splitlines() if ln.strip() and not ln.startswith("Co-Authored-By:")]
        subject, body = lines[0], "\n".join(lines[1:])
        violations = checker.scan_message(subject, body)
        assert violations, f"{sha} should be refused for citing the last review's own id family"
    clean = checker.scan_message("fix: tidy the retry queue",
                                 "closes RF-16 and OT-02, this repository's own refusal and owner-task codes")
    assert clean == []


# A required check's own first list: eight rows it once refused by accident even though each is this
# repository's own ordinary vocabulary -- three algorithm names and a paper size (freed by a named literal) and
# two pull-request references (freed by the `PR-` safe prefix) -- the shape itself untouched, so every other
# member of its own family (the nine controls below) stays held. The two filename rows are not ids and are
# freed by `tests/test_project_references.py`'s own filename rule instead; see that module's regression.
FIRST_LIST_LITERALS = ["HS-256", "RS-256", "ES-256", "A4-10"]
FIRST_LIST_PR_PREFIXED = ["PR-35", "PR-128"]


def test_the_first_lists_literals_and_pr_prefix_pass_clean(checker):
    for token in FIRST_LIST_LITERALS + FIRST_LIST_PR_PREFIXED:
        violations = checker.scan_message("fix: tidy the retry queue", f"see {token} for the detail")
        assert violations == [], f"{token} should pass clean, got {violations}"


# Nine controls, each an invented id of the shape named beside it, never a real id of any project (the mapping
# from invented id to shape lives in this task's own release record, not here). Every one must be refused both
# before and after the fix that frees the first list above -- the last three are held by a named prefix (the
# decision/inbox/issue id shapes) rather than by the review-finding shape itself. Built by concatenation, like
# the samples above, at a split point that cannot itself be mistaken for a shorter id or a bare code, so this
# file's own source carries none of the shapes it tests for.
NINE_CONTROLS = {
    "VX" + "7-04": "two capitals, a digit, a hyphen, two digits",
    "Q" + "8-41": "a capital, a digit, a hyphen, two digits",
    "D-74" + "2": "a decision id (held by the D- prefix): a capital, a hyphen, three digits",
    "H-61" + "8": "an inbox/issue id (held by the H- prefix): a capital, a hyphen, three digits",
    "I-30" + "5": "an inbox/issue id (held by the I- prefix): a capital, a hyphen, three digits",
    "MW" + "-417": "two capitals, a hyphen, three digits",
    "N" + "7-4": "a capital, a digit, a hyphen, one digit",
    "B5" + "-9": "a capital, a digit, a hyphen, one digit",
    "ZQ" + "-06": "two capitals, a hyphen, two digits",
}


def test_the_nine_controls_stay_refused(checker):
    for token in NINE_CONTROLS:
        violations = checker.scan_message("fix: tidy the retry queue", f"see {token} for the detail")
        assert violations, f"{token} ({NINE_CONTROLS[token]}) should still be refused"
