"""Two working folders a contributor's own clone grows (a scratch area, a tree of worktrees) must be ignored by
the tracked `.gitignore`, not only by a local, untracked `.git/info/exclude` entry a fresh clone never gets."""
from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GITIGNORE = REPO / ".gitignore"


def test_gitignore_tracks_the_worktrees_folder():
    patterns = GITIGNORE.read_text(encoding="utf-8").splitlines()
    assert ".worktrees/" in patterns, "a fresh clone has no local exclude; the tracked file must carry this"


def test_gitignore_tracks_the_scratch_folder():
    patterns = GITIGNORE.read_text(encoding="utf-8").splitlines()
    assert ".scratch/" in patterns, "a fresh clone has no local exclude; the tracked file must carry this"
