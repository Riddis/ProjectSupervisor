"""Two tasks ran side by side: B was accepted and checkpointed (committed to git) while A's own attempt was still
verifying, against a baseline A took before B ever wrote anything. Verification only excused roots another job was
still RUNNING; B's job had already gone terminal (and its records moved to the archive, out of
`jobs.all_records()`), so B's two accepted paths (one new, one an edit of a path that existed at A's baseline) read
as A's own undeclared writes. A was failed for work it never touched, and the residue revert then deleted B's new
file and left B's edited file carrying an owner item ("a path git cannot account for") - accepted, checkpointed
work vanishing from the tree with no owner warning.

Fixed by having `checkpoint.checkpoint()` record each committed path's own (before, after) transition into the
same own-writes ledger an owner's Settings edit already uses (`verify.record_own_write` /
`verify.own_transitions` / `verify._supervisor_wrote`) - not by widening `loop._concurrent_owned()` to also walk
the job archive. The ledger explains an *exact* change to an *exact* path, gated on the chain of recorded digests
actually reaching the content now on disk; a root-based `ignore` would have to excuse the whole of B's owned
paths for the whole of A's window, which would also hide a real undeclared write A made under that same root.
Independently, `loop._revert_residue()` is hardened to never touch a path whose current content already matches
what HEAD holds, so a defense-in-depth gap in the ledger can never turn into a destroyed checkpoint."""
from __future__ import annotations

import hashlib
import subprocess

import pytest

from supervisor import checkpoint, inbox, tasks, verify
from supervisor._vendor.contract import digest as digest_of, manifest
from supervisor.loop import Supervisor
from tests.conftest import make_task


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)


@pytest.fixture
def repo(layout):
    root = layout.root
    assert git(root, "init", "-q").returncode == 0
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "tests")
    git(root, "config", "commit.gpgsign", "false")
    (root / "owned_b").mkdir(parents=True, exist_ok=True)
    (root / "owned_b" / "edit.txt").write_text("original", encoding="utf-8")
    (root / ".gitignore").write_text("runs/\nstate/runtime/\nstate/log.jsonl\nstate/.lock\n.venv/\n", encoding="utf-8")
    git(root, "add", "-A")
    assert git(root, "commit", "-q", "-m", "init").returncode == 0
    return root


def _two_tasks(layout):
    for task_id, owned in (("A", "owned_a"), ("B", "owned_b")):
        make_task(layout, task_id)

        def fn(doc, owned=owned):
            doc["owned_paths"] = [owned]
            doc["artifacts"] = [f"{owned}/out.txt"]
            doc["job"] = {"adapter": "python", "fn": "noop"}

        tasks._update(layout, task_id, fn)
        tasks.set_status(layout, task_id, "IN_PROGRESS")
    (layout.root / "owned_a").mkdir(exist_ok=True)
    return tasks.load(layout, "A"), tasks.load(layout, "B")


def _accept_and_checkpoint_b(layout, paths: dict[str, str]) -> None:
    """Deliver B's own content, accept it the way `loop.record_outcome` does (no reviewers configured), then
    actually commit it - the real `checkpoint.checkpoint()`, not a stand-in."""
    root = layout.root
    tasks._update(layout, "B", lambda doc: doc.update(artifacts=sorted(paths)))
    for rel, content in paths.items():
        (root / rel).write_text(content, encoding="utf-8")
    rel_paths = sorted(paths)
    digest = digest_of(manifest([root / p for p in rel_paths], root=root))
    tasks.record_delivery(layout, "B", digest, actor="test", paths=rel_paths)
    run_dir_b = layout.runs / "B" / "B.a1"
    run_dir_b.mkdir(parents=True, exist_ok=True)
    rec_b = {"task_id": "B", "attempt_id": "B.a1", "adapter": "python", "spec": {"run_dir": str(run_dir_b)}}
    ok = verify.Outcome(True, "artifacts present; declared tests passed")
    Supervisor(layout, sleep_s=0).record_outcome("B", digest, ok, rec_b, substantive=True, worker_status="COMPLETE")
    assert tasks.load(layout, "B").status.value == "COMPLETE"
    out = checkpoint.checkpoint(layout, tasks.load(layout, "B"))
    assert out["status"] == "committed", out


def test_an_overlapping_attempt_is_not_charged_for_another_tasks_accepted_checkpoint(layout, repo):
    """The regression: fails at v2.9.0 (B's two accepted, checkpointed paths read as A's own undeclared writes),
    passes once `checkpoint.checkpoint()` records them in the own-writes ledger."""
    task_a, _ = _two_tasks(layout)
    before_a = verify.snapshot(layout, task_a)          # A's own baseline - before B has written anything at all

    _accept_and_checkpoint_b(layout, {"owned_b/new.txt": "b created this",
                                      "owned_b/edit.txt": "b's own edit"})

    (layout.root / "owned_a" / "out.txt").write_text("delivered by a", encoding="utf-8")
    outcome_a = verify.verify(layout, task_a, ["owned_a/out.txt"], before=before_a)
    assert outcome_a.ok is True, outcome_a.detail


def test_an_attempt_that_really_edits_the_checkpointed_path_afterwards_still_fails(layout, repo):
    """Fail-closed: once A's own further edit lands on top of B's already-checkpointed path, the ledger's chain
    from A's baseline to the content now on disk no longer reaches - genuinely undeclared, still caught - and
    B's own accepted commit stays exactly as it was committed (git history is never rewritten by a failed
    verification or the revert it triggers)."""
    task_a, _ = _two_tasks(layout)
    before_a = verify.snapshot(layout, task_a)

    _accept_and_checkpoint_b(layout, {"owned_b/edit.txt": "b's own edit"})
    committed_blob = git(layout.root, "show", "HEAD:owned_b/edit.txt").stdout

    # A's own attempt now edits the very path B just had accepted and committed
    (layout.root / "owned_b" / "edit.txt").write_text("a's own further edit", encoding="utf-8")
    (layout.root / "owned_a" / "out.txt").write_text("delivered by a", encoding="utf-8")
    outcome_a = verify.verify(layout, task_a, ["owned_a/out.txt"], before=before_a)
    assert outcome_a.ok is False and "owned_b/edit.txt" in outcome_a.detail
    assert committed_blob == "b's own edit"

    # rejecting A triggers the usual residue revert; B's own commit must stay exactly as it was committed -
    # never overwritten with the pre-checkpoint content the revert would otherwise have restored towards
    tasks.record_delivery(layout, "A", "dgA", actor="loop", paths=["owned_a/out.txt"])
    run_dir_a = layout.runs / "A" / "A.a1"
    run_dir_a.mkdir(parents=True)
    rec_a = {"task_id": "A", "attempt_id": "A.a1", "adapter": "python", "spec": {"run_dir": str(run_dir_a)}}
    Supervisor(layout, sleep_s=0).record_outcome("A", "dgA", outcome_a, rec_a, substantive=False, worker_status="FAILED")
    assert git(layout.root, "show", "HEAD:owned_b/edit.txt").stdout == "b's own edit"
    # left exactly as found (git cannot account for A's own further edit against A's stale baseline) - not
    # silently reverted all the way back to "original", which would have destroyed B's accepted work
    assert (layout.root / "owned_b" / "edit.txt").read_text(encoding="utf-8") == "a's own further edit"


def test_an_attempt_that_edits_a_checkpoints_new_path_afterwards_still_fails(layout, repo):
    """The incident's own shape, not just the edited-path one above: B's checkpoint *creates* owned_b/new.txt (A's
    baseline has no entry for it at all - `before` is missing, not merely stale), and A's own attempt then writes
    something else there too. Verification must still catch it as undeclared (the ledger chain from "missing" to
    A's own bytes does not reach), and the revert triggered by A's rejection must not take the created-path route
    and unlink B's tracked, accepted new.txt out of the tree - it is left exactly as found, with an owner item,
    not silently deleted as if A alone had put it there."""
    task_a, _ = _two_tasks(layout)
    before_a = verify.snapshot(layout, task_a)

    _accept_and_checkpoint_b(layout, {"owned_b/new.txt": "b created this"})
    assert git(layout.root, "show", "HEAD:owned_b/new.txt").stdout == "b created this"

    # A's own attempt writes something else over the path B's checkpoint just created
    (layout.root / "owned_b" / "new.txt").write_text("a wrote this too", encoding="utf-8")
    (layout.root / "owned_a" / "out.txt").write_text("delivered by a", encoding="utf-8")
    outcome_a = verify.verify(layout, task_a, ["owned_a/out.txt"], before=before_a)
    assert outcome_a.ok is False and "owned_b/new.txt" in outcome_a.detail

    tasks.record_delivery(layout, "A", "dgA", actor="loop", paths=["owned_a/out.txt"])
    run_dir_a = layout.runs / "A" / "A.a1"
    run_dir_a.mkdir(parents=True)
    rec_a = {"task_id": "A", "attempt_id": "A.a1", "adapter": "python", "spec": {"run_dir": str(run_dir_a)}}
    Supervisor(layout, sleep_s=0).record_outcome("A", "dgA", outcome_a, rec_a, substantive=False, worker_status="FAILED")

    # B's accepted commit is untouched in git history either way; the point is the working tree: the revert must
    # not have unlinked new.txt (the old bug) - it is left exactly as found, with its own owner item.
    assert git(layout.root, "show", "HEAD:owned_b/new.txt").stdout == "b created this"
    assert (layout.root / "owned_b" / "new.txt").exists()
    assert (layout.root / "owned_b" / "new.txt").read_text(encoding="utf-8") == "a wrote this too"
    from tests.test_m11a_residue_revert import note_texts
    assert any("owned_b/new.txt" in n for n in note_texts(layout, "A"))
    assert any((i.get("residue_left") or []) and "owned_b/new.txt" in i["residue_left"]
               for i in inbox.open_items(layout, "owner"))


def test_residue_revert_leaves_a_path_matching_a_later_checkpoint_untouched(layout, repo):
    """Independent hardening, exercised directly against `_revert_residue()`: even handed a residue entry whose
    `before` is older than HEAD (as if the ledger fix above had never run), a path whose CURRENT content already
    equals what HEAD holds - a checkpoint committed after the attempt's own baseline - is left exactly as found,
    with no quarantine, no revert event, and no owner item opened for it on its own."""
    root = layout.root
    make_task(layout, "T")
    tasks._update(layout, "T", lambda d: d.update(owned_paths=["owned_t"], artifacts=["owned_t/out.txt"],
                                                  job={"adapter": "python", "fn": "noop"}))
    tasks.set_status(layout, "T", "IN_PROGRESS")

    # a later checkpoint (simulated directly in git, isolating the revert's own guard from the ledger fix)
    # commits an edit over the attempt's own baseline content
    (root / "owned_b" / "edit.txt").write_text("checkpoint content", encoding="utf-8")
    git(root, "add", "-A")
    assert git(root, "commit", "-q", "-m", "a later checkpoint").returncode == 0

    before_digest = hashlib.sha256(b"original").hexdigest()
    residue = {"owned_b/edit.txt": {"before": {"kind": "file", "sha256": before_digest},
                                    "after": {"kind": "file", "sha256": hashlib.sha256(b"checkpoint content").hexdigest()}}}
    run_dir = layout.runs / "T" / "T.a1"
    run_dir.mkdir(parents=True)

    Supervisor(layout, sleep_s=0)._revert_residue("T", residue, str(run_dir))

    assert (root / "owned_b" / "edit.txt").read_text(encoding="utf-8") == "checkpoint content"
    assert not (run_dir / "undeclared" / "owned_b" / "edit.txt").exists()
    from tests.test_m11a_residue_revert import events, note_texts
    assert events(layout, "residue_reverted") == []
    assert not any("owned_b/edit.txt" in n for n in note_texts(layout, "T"))
    assert inbox.open_items(layout, "owner") == []
