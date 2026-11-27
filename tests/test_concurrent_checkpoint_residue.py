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
what HEAD holds, so a defense-in-depth gap in the ledger can never turn into a destroyed checkpoint.

Three gaps closed on top of that first round, below:

1. The ledger entry above is written only once `checkpoint.checkpoint()` itself runs, the last step of a turn -
   so a verification landing between B's own COMPLETE (its job record already archived) and that checkpoint
   actually committing still read B's accepted content as undeclared, unbounded for as long as checkpointing is
   disabled, skipped, or already past its retry bound. `loop._concurrent_owned()` now also excuses a task whose
   checkpoint is pending, and a task whose own COMPLETE transition finished after the verifying attempt started,
   neither of which depends on a live job record at all.
2. `loop._revert_residue()`'s "current content already matches HEAD" guard took bytes agreeing with HEAD as
   proof a checkpoint produced them - but an attempt's own `git checkout`/`stash` undoing a stranger's dirty,
   uncommitted edit lands on the exact same bytes with no checkpoint involved, and that case must still be
   reported to the owner, not silently waved through. The guard now fires only when the own-writes ledger itself
   carries a `checkpoint` entry whose `after` is that exact content.
3. `_git_blob_at_head_now()` folded "git ran and reports no such path" and "git itself could not be asked" (an
   OSError, a timeout) into the same `None`, so a git exec failure on a checkpoint-created path fell through to
   the created-path branch and was moved out of the tree exactly like the original incident. The two outcomes are
   now told apart; an unanswerable git call is treated as unaccountable, never as "the attempt created this".

Two further gaps, found in review of the round above and closed below:

4. The equals-HEAD guard in point 2 took membership in the *set of every `after` a checkpoint ever recorded for
   this path* as proof, with no requirement that the chain start from THIS residue entry's own `before`. A stale
   edge left by an earlier, unrelated checkpoint of the same path (its own `before` long since ancient history)
   could therefore explain away a later, unrelated reset that happens to land on the same bytes. The guard now
   chains the residue entry's own `before` across checkpoint-actor edges, through `verify._supervisor_wrote`, to
   the content now on disk - not merely checking that content against the flat set of recorded `after` values.
5. `loop._concurrent_owned()`'s two timing-only sources from point 1 called the same `gate.owned_for()` the live-
   job scan uses, which falls back to the undeclared-model-lane EXCLUSIVE ('.') sentinel for a task declaring no
   `owned_paths` of its own. That fallback is sound for a live job, which `gate.check`'s own exclusivity rule
   bounds; neither timing-only source is bounded that way; and the pending source had no timing bound at all. An
   ordinary task whose checkpoint sits pending (or that merely went COMPLETE after this attempt started) with no
   declared `owned_paths` therefore silenced the undeclared-write scan for the ENTIRE repository, for as long as
   that checkpoint stayed unresolved. Both sources now use only a task's own declared `owned_paths`, never the
   EXCLUSIVE fallback, and the pending source is now also bounded to a task that went COMPLETE on or after this
   attempt started."""
from __future__ import annotations

import hashlib
import subprocess

import pytest

from supervisor import checkpoint, inbox, jobs, tasks, verify
from supervisor._vendor.contract import digest as digest_of, manifest
from supervisor.loop import Supervisor
from supervisor.store import now_iso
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
    equals what HEAD holds - a checkpoint committed after the attempt's own baseline, with the ledger's own
    `checkpoint` entry to prove it - is left exactly as found, with no quarantine, no revert event, and no owner
    item opened for it on its own. The ledger entry is what makes this case, not merely matching bytes: see
    `test_a_reset_to_committed_content_is_reported_to_the_owner_not_treated_as_explained` for the same bytes with
    no checkpoint behind them."""
    root = layout.root
    make_task(layout, "T")
    tasks._update(layout, "T", lambda d: d.update(owned_paths=["owned_t"], artifacts=["owned_t/out.txt"],
                                                  job={"adapter": "python", "fn": "noop"}))
    tasks.set_status(layout, "T", "IN_PROGRESS")

    # a later checkpoint (simulated directly in git plus its own ledger entry, isolating the revert's own guard
    # from `checkpoint.checkpoint()` itself) commits an edit over the attempt's own baseline content
    (root / "owned_b" / "edit.txt").write_text("checkpoint content", encoding="utf-8")
    git(root, "add", "-A")
    assert git(root, "commit", "-q", "-m", "a later checkpoint").returncode == 0
    verify.record_own_write(layout, "owned_b/edit.txt", before=b"original", after=b"checkpoint content",
                            actor="checkpoint", why="test: simulated checkpoint")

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


def test_a_reset_to_committed_content_is_reported_to_the_owner_not_treated_as_explained(layout, repo):
    """An attempt that resets another task's own uncommitted, in-review work back to HEAD's last committed
    content (a stray `git checkout`/`stash`) must not be waved through as "explained" the way a genuine
    checkpoint is: there is no checkpoint here at all, so the owner must still hear about it - a task note and
    a decision item, not only a log line with no record anyone reads."""
    task_a, _ = _two_tasks(layout)
    (layout.root / "owned_b" / "edit.txt").write_text("b's delivery, in review, not committed", encoding="utf-8")
    before_a = verify.snapshot(layout, task_a)          # A starts after B's own (uncommitted) delivery
    git(layout.root, "checkout", "--", "owned_b/edit.txt")   # A's own attempt resets B's dirty file to HEAD

    (layout.root / "owned_a" / "out.txt").write_text("delivered by a", encoding="utf-8")
    outcome_a = verify.verify(layout, task_a, ["owned_a/out.txt"], before=before_a)
    assert outcome_a.ok is False and "owned_b/edit.txt" in outcome_a.detail

    tasks.record_delivery(layout, "A", "dgA", actor="loop", paths=["owned_a/out.txt"])
    run_dir_a = layout.runs / "A" / "A.a1"
    run_dir_a.mkdir(parents=True)
    rec_a = {"task_id": "A", "attempt_id": "A.a1", "adapter": "python", "spec": {"run_dir": str(run_dir_a)}}
    Supervisor(layout, sleep_s=0).record_outcome("A", "dgA", outcome_a, rec_a, substantive=False, worker_status="FAILED")

    assert (layout.root / "owned_b" / "edit.txt").read_text(encoding="utf-8") == "original"
    from tests.test_m11a_residue_revert import events, note_texts
    assert any("owned_b/edit.txt" in n for n in note_texts(layout, "A"))
    assert any((i.get("residue_left") or []) and "owned_b/edit.txt" in i["residue_left"]
               for i in inbox.open_items(layout, "owner"))
    assert events(layout, "residue_left_explained") == []


def test_a_git_failure_reading_head_is_treated_as_unaccountable_not_as_a_created_path(layout, repo, monkeypatch):
    """`_git_blob_at_head_now()` used to read "git ran and found no such path" and "git itself could not be
    asked" (an OSError, a timeout) alike, as `None`. A git call that fails on a checkpoint-created path must not
    fall through to the created-path branch's delete/move - it is left exactly as found, with its own reason and
    an owner item, the same treatment as any other path this mechanism cannot account for."""
    run_dir = layout.runs / "T" / "T.a1"
    run_dir.mkdir(parents=True)
    make_task(layout, "T")
    tasks._update(layout, "T", lambda d: d.update(owned_paths=["owned_t"], artifacts=["owned_t/out.txt"],
                                                  job={"adapter": "python", "fn": "noop"}))
    tasks.set_status(layout, "T", "IN_PROGRESS")
    (layout.root / "other").mkdir(exist_ok=True)
    (layout.root / "other" / "created_after_baseline.txt").write_text("a wrote this too", encoding="utf-8")
    residue = {"other/created_after_baseline.txt":
               {"before": {"kind": "missing"},
                "after": {"kind": "file", "sha256": hashlib.sha256(b"a wrote this too").hexdigest()}}}

    def fail_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="git", timeout=30)
    monkeypatch.setattr(subprocess, "run", fail_run)

    Supervisor(layout, sleep_s=0)._revert_residue("T", residue, str(run_dir))

    assert (layout.root / "other" / "created_after_baseline.txt").exists()
    assert (layout.root / "other" / "created_after_baseline.txt").read_text(encoding="utf-8") == "a wrote this too"
    from tests.test_m11a_residue_revert import note_texts
    assert any("a path git cannot account for" in n and "created_after_baseline.txt" in n
              for n in note_texts(layout, "T")), note_texts(layout, "T")
    assert inbox.open_items(layout, "owner") != []


def _accept_b_without_checkpoint(layout, paths: dict[str, str]) -> str:
    """Deliver and accept B's content (COMPLETE, its job record archived out of `jobs.all_records()`) but do
    not run `checkpoint.checkpoint()` yet - the one-turn gap: B is accepted and no longer a live job, but
    nothing has committed it, so only `checkpoint.pending()` still knows about it."""
    root = layout.root
    tasks._update(layout, "B", lambda doc: doc.update(artifacts=sorted(paths)))
    for rel, content in paths.items():
        (root / rel).write_text(content, encoding="utf-8")
    rel_paths = sorted(paths)
    digest = digest_of(manifest([root / p for p in rel_paths], root=root))
    tasks.record_delivery(layout, "B", digest, actor="test", paths=rel_paths)
    jobs.set_phase(layout, "B.a1", "DONE", result="COMPLETE", finished=now_iso())
    ok = verify.Outcome(True, "artifacts present; declared tests passed")
    Supervisor(layout, sleep_s=0).record_outcome("B", digest, ok, jobs.read(layout, "B.a1"),
                                                 substantive=True, worker_status="COMPLETE")
    assert tasks.load(layout, "B").status.value == "COMPLETE"
    return digest


def test_a_task_accepted_but_not_yet_checkpointed_is_not_charged_either(layout, repo):
    """`checkpoint.checkpoint()`'s own ledger entry is written only once that commit actually runs, the last
    step of a loop turn - so a verification landing in the one-turn gap between B's own COMPLETE (its job
    record already archived) and B's checkpoint actually committing would otherwise read B's accepted content as
    A's own undeclared write, exactly as if the job record had never archived at all. `_concurrent_owned` must
    also excuse a task whose checkpoint is still pending; and B's own checkpoint, run afterwards, must still
    commit cleanly."""
    task_a, _ = _two_tasks(layout)
    sup = Supervisor(layout, sleep_s=0)
    rec_a = {"task_id": "A", "attempt_id": "A.a1", "adapter": "python", "phase": "RUNNING", "created": now_iso(),
             "spec": {"kind": "delivery", "run_dir": str(layout.runs / "A" / "A.a1")}}
    (layout.runs / "A" / "A.a1").mkdir(parents=True)
    jobs.write(layout, rec_a)
    before_a = verify.snapshot(layout, task_a)          # A's own baseline - predates B's own delivery

    rec_b = {"task_id": "B", "attempt_id": "B.a1", "adapter": "python", "phase": "RUNNING", "created": now_iso(),
             "spec": {"kind": "delivery", "run_dir": str(layout.runs / "B" / "B.a1")}}
    (layout.runs / "B" / "B.a1").mkdir(parents=True)
    jobs.write(layout, rec_b)
    _accept_b_without_checkpoint(layout, {"owned_b/new.txt": "b created this", "owned_b/edit.txt": "b's own edit"})
    assert [t.id for t in checkpoint.pending(layout)] == ["B"]        # accepted, not yet committed

    (layout.root / "owned_a" / "out.txt").write_text("delivered by a", encoding="utf-8")
    outcome_a = verify.verify(layout, task_a, ["owned_a/out.txt"], before=before_a, ignore=sup._concurrent_owned(rec_a))
    assert outcome_a.ok is True, outcome_a.detail

    out = checkpoint.checkpoint(layout, tasks.load(layout, "B"))
    assert out["status"] == "committed", out


def test_residue_revert_does_not_match_a_stale_checkpoint_ledger_entry_for_a_different_edit(layout, repo):
    """GA-10: the equals-HEAD guard must chain THIS residue entry's own `before` to the content now on disk over
    checkpoint-actor edges - not merely check that SOME checkpoint ever produced the current bytes for this path.
    An unrelated, earlier checkpoint really did commit "original" -> "checkpoint content" (a genuine ledger
    edge). A later, different edit ("dirty edit", never recorded anywhere) is reset back to "checkpoint content"
    by something other than a checkpoint (a stray `git checkout`/`stash`); this residue entry's own `before` is
    that "dirty edit" digest, which the ledger's one edge does not reach. The stale edge must not explain it:
    the path must still be reported to the owner, not waved through as explained."""
    root = layout.root
    make_task(layout, "T")
    tasks._update(layout, "T", lambda d: d.update(owned_paths=["owned_t"], artifacts=["owned_t/out.txt"],
                                                  job={"adapter": "python", "fn": "noop"}))
    tasks.set_status(layout, "T", "IN_PROGRESS")

    # an unrelated, earlier checkpoint really did commit "original" -> "checkpoint content"
    (root / "owned_b" / "edit.txt").write_text("checkpoint content", encoding="utf-8")
    git(root, "add", "-A")
    assert git(root, "commit", "-q", "-m", "an earlier, unrelated checkpoint").returncode == 0
    verify.record_own_write(layout, "owned_b/edit.txt", before=b"original", after=b"checkpoint content",
                            actor="checkpoint", why="test: simulated checkpoint")

    # this attempt's own residue entry is for a LATER, unrelated dirty edit reset back to the same bytes by
    # something other than a checkpoint - its own `before` ("dirty edit") is never the source of any ledger edge
    before_digest = hashlib.sha256(b"dirty edit").hexdigest()
    residue = {"owned_b/edit.txt": {"before": {"kind": "file", "sha256": before_digest},
                                    "after": {"kind": "file", "sha256": hashlib.sha256(b"checkpoint content").hexdigest()}}}
    run_dir = layout.runs / "T" / "T.a1"
    run_dir.mkdir(parents=True)

    Supervisor(layout, sleep_s=0)._revert_residue("T", residue, str(run_dir))

    from tests.test_m11a_residue_revert import events, note_texts
    assert events(layout, "residue_left_explained") == []
    assert any("owned_b/edit.txt" in n for n in note_texts(layout, "T"))
    assert any((i.get("residue_left") or []) and "owned_b/edit.txt" in i["residue_left"]
               for i in inbox.open_items(layout, "owner"))


def test_a_stuck_pending_checkpoint_with_no_declared_ownership_does_not_excuse_the_whole_repo(layout, repo):
    """GA-09: `_concurrent_owned`'s two timing-only sources (a task whose checkpoint is pending; a task that went
    COMPLETE on or after this attempt started) must never fall back to `gate.owned_for`'s undeclared-model-lane
    EXCLUSIVE ('.') the way the live-job source may - that fallback exists for a job `gate.check` still bounds by
    refusing a second exclusive job while the first runs. Z declares no `owned_paths` of its own (an ordinary,
    supported shape) and runs on a model lane; its checkpoint sits pending. A's own genuinely undeclared write,
    under a path neither task owns, must still fail verification - not be silenced for the whole repository by
    Z's unresolved checkpoint."""
    task_a, _ = _two_tasks(layout)
    sup = Supervisor(layout, sleep_s=0)
    rec_a = {"task_id": "A", "attempt_id": "A.a1", "adapter": "python", "phase": "RUNNING", "created": now_iso(),
             "spec": {"kind": "delivery", "run_dir": str(layout.runs / "A" / "A.a1")}}
    (layout.runs / "A" / "A.a1").mkdir(parents=True)
    jobs.write(layout, rec_a)
    before_a = verify.snapshot(layout, task_a)          # A's own baseline - predates Z's own delivery

    make_task(layout, "Z")
    tasks._update(layout, "Z", lambda d: d.update(job={"adapter": "claude_cli", "fn": "noop"}))
    tasks.set_status(layout, "Z", "IN_PROGRESS")
    rec_z = {"task_id": "Z", "attempt_id": "Z.a1", "adapter": "claude_cli", "phase": "RUNNING", "created": now_iso(),
             "spec": {"kind": "delivery", "run_dir": str(layout.runs / "Z" / "Z.a1")}}
    (layout.runs / "Z" / "Z.a1").mkdir(parents=True)
    jobs.write(layout, rec_z)
    (root_z := layout.root / "owned_z").mkdir(exist_ok=True)
    (root_z / "out.txt").write_text("z delivered this", encoding="utf-8")
    digest_z = digest_of(manifest([root_z / "out.txt"], root=layout.root))
    tasks._update(layout, "Z", lambda d: d.update(artifacts=["owned_z/out.txt"]))
    tasks.record_delivery(layout, "Z", digest_z, actor="test", paths=["owned_z/out.txt"])
    jobs.set_phase(layout, "Z.a1", "DONE", result="COMPLETE", finished=now_iso())
    ok = verify.Outcome(True, "artifacts present; declared tests passed")
    Supervisor(layout, sleep_s=0).record_outcome("Z", digest_z, ok, jobs.read(layout, "Z.a1"),
                                                 substantive=True, worker_status="COMPLETE")
    assert tasks.load(layout, "Z").status.value == "COMPLETE"
    assert "Z" in [t.id for t in checkpoint.pending(layout)]      # accepted, checkpoint still pending

    (layout.root / "stray.txt").write_text("undeclared", encoding="utf-8")   # neither task's own
    (layout.root / "owned_a" / "out.txt").write_text("delivered by a", encoding="utf-8")
    outcome_a = verify.verify(layout, task_a, ["owned_a/out.txt"], before=before_a, ignore=sup._concurrent_owned(rec_a))
    assert outcome_a.ok is False and "stray.txt" in outcome_a.detail, outcome_a.detail
