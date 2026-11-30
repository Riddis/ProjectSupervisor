"""A checkpoint's own commit message always read as an ordinary acceptance -- "verification, required reviews and
any owner approval all cover digest ..." -- even for a task the owner forced to COMPLETE over a digest nothing
verified, reviewed or approved. The message must say the status was forced instead, and an ordinary acceptance's
own message must stay exactly as it was."""
from __future__ import annotations

import subprocess

from supervisor import checkpoint, tasks
from supervisor._vendor.contract import digest as digest_of, manifest
from tests.conftest import make_task


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)


def _init_repo(root):
    git(root, "init", "-q")
    git(root, "config", "user.email", "probe@example.invalid")
    git(root, "config", "user.name", "probe")


def test_a_forced_completion_is_checkpointed_with_a_message_that_says_so(layout):
    _init_repo(layout.root)
    make_task(layout, "T", status="IN_PROGRESS", reviewer=["code_review"], human="required",
             owned_paths=["x"], artifacts=["x"])
    (layout.root / "x").write_text("1\n", encoding="utf-8")
    dg = digest_of(manifest([layout.root / "x"], root=layout.root))
    tasks.record_delivery(layout, "T", dg, actor="loop", paths=["x"])        # never verified, reviewed or approved
    tasks.set_status(layout, "T", "COMPLETE", actor="owner", note="over the top", force=True)

    r = checkpoint.checkpoint(layout, tasks.load(layout, "T"))
    assert r["status"] == "committed"
    msg = git(layout.root, "log", "-1", "--format=%B").stdout
    assert "forced" in msg.lower()
    assert "over the top" in msg
    assert "verification, required reviews and any owner approval all cover" not in msg


def test_an_ordinary_acceptances_message_is_unchanged(layout):
    _init_repo(layout.root)
    make_task(layout, "T", status="IN_PROGRESS", owned_paths=["x"], artifacts=["x"])
    (layout.root / "x").write_text("1\n", encoding="utf-8")
    dg = digest_of(manifest([layout.root / "x"], root=layout.root))
    tasks.record_delivery(layout, "T", dg, actor="loop", paths=["x"])
    tasks.record_verification(layout, "T", dg, True)
    t = tasks.advance(layout, "T")
    assert t.status.value == "COMPLETE"

    r = checkpoint.checkpoint(layout, t)
    assert r["status"] == "committed"
    msg = git(layout.root, "log", "-1", "--format=%B").stdout
    assert "verification, required reviews and any owner approval all cover" in msg
    assert "forced" not in msg.lower()
