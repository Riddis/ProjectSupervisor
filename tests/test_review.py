import json
import os
import sys
import time
from pathlib import Path

import pytest

from supervisor import escalation, jobs as jobs_mod, review, tasks
from supervisor._vendor.contract import CapacityDeferred
from supervisor.adapters import REGISTRY, python as pyad
from supervisor.adapters.base import Result
from supervisor.loop import Supervisor
from supervisor.models.task import TaskStatus
from tests.conftest import make_task

FAKE_REVIEW = str(Path(__file__).resolve().parent / "fixtures" / "fake_review.py")


class FakeReviewClaude(REGISTRY["claude_cli"].__class__):
    name = "claude_cli"

    def command(self, spec):
        argv = super().command(spec)
        return [sys.executable, FAKE_REVIEW, "--fake-role", spec.get("role", "")] + argv[1:]


@pyad.job("write_artifact")
def _write_artifact(root, run_dir, name="out.txt", content="x", **_):
    (root / name).write_text(content)
    return {"status": "COMPLETE", "artifacts": [name], "notes": "wrote " + name}


def review_task(layout, tid, reviewer=("code_review",)):
    make_task(layout, tid, reviewer=reviewer)
    def fn(doc):
        doc["job"] = {"adapter": "python", "fn": "write_artifact", "params": {"name": f"{tid}.txt"}}
        doc["artifacts"] = [f"{tid}.txt"]
    tasks._update(layout, tid, fn)


@pytest.fixture(autouse=True)
def fake_claude(monkeypatch):
    monkeypatch.setitem(REGISTRY, "claude_cli", FakeReviewClaude())
    yield
    for k in [k for k in os.environ if k.startswith("FAKE_REVIEW_VERDICT")]:
        os.environ.pop(k, None)


def run_until(layout, predicate, timeout=20):
    sup = Supervisor(layout, sleep_s=0)
    deadline = time.time() + timeout
    while time.time() < deadline:
        sup.once()
        if predicate():
            return sup
        time.sleep(0.1)
    raise AssertionError("condition never became true")


def test_pending_skips_roles_with_a_live_review_or_in_flight_job(layout):
    review_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    tasks.record_delivery(layout, "T", "d" * 64, actor="test", paths=["T.txt"])
    tasks.record_verification(layout, "T", "d" * 64, True, detail="ok")
    tasks.advance(layout, "T")   # -> WAITING_FOR_REVIEW (no review yet)
    assert review.pending(layout) == [(tasks.load(layout, "T"), "code_review")]
    tasks.record_review(layout, "T", "d" * 64, "code_review", "ACCEPT", vendor="claude")
    assert review.pending(layout) == []


def test_lane_for_falls_back_same_vendor_on_capacity_deferral(layout, monkeypatch):
    import yaml
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(yaml.safe_dump({"roles": {"code_review": {
        "adapter": "codex_cli", "fallback": {"adapter": "claude_cli", "model": "opus", "flag": "same_vendor"}}}}))

    def deny(layout_, engine):
        if engine == "codex":
            raise CapacityDeferred(0.0, "out")
    monkeypatch.setattr("supervisor.capacity.require", deny)
    adapter_name, overrides, same_vendor = review.lane_for(layout, "code_review")
    assert adapter_name == "claude_cli" and overrides.get("model") == "opus" and same_vendor is True


def test_lane_for_takes_an_explicit_primary_over_the_role_profiles_own_adapter(layout, monkeypatch):
    """A role's OWN delivery task may be routed onto its primary lane by job.adapter or a cost_lanes override,
    not only roles.<role>.adapter - scheduler.plan() must be able to ask lane_for() about THAT lane, not the one
    role_profile() would guess on its own."""
    import yaml
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(yaml.safe_dump({"roles": {"code_review": {
        "adapter": "claude_cli", "fallback": {"adapter": "claude_cli", "model": "opus", "flag": "same_vendor"}}}}))

    def deny(layout_, engine):
        if engine == "codex":
            raise CapacityDeferred(0.0, "out")
    monkeypatch.setattr("supervisor.capacity.require", deny)
    # role_profile's own adapter (claude_cli) has capacity; the EXPLICIT primary (codex_cli) does not
    adapter_name, overrides, same_vendor = review.lane_for(layout, "code_review", primary="codex_cli")
    assert adapter_name == "claude_cli" and overrides.get("model") == "opus" and same_vendor is True
    # and with no deferral on the explicit primary, it is returned unchanged
    adapter_name, overrides, same_vendor = review.lane_for(layout, "code_review", primary="claude_cli")
    assert adapter_name == "claude_cli" and overrides == {} and same_vendor is False


def test_review_deferred_is_logged_once_per_task_and_role_and_again_only_on_a_changed_reason(layout, monkeypatch):
    """`dispatch`'s own docstring already promises `review_deferred` is logged once per (task, role) so the
    reason shows on the event list instead of a dispatch that silently never happened -- but with no stored
    marker to compare against, every turn the lane's capacity stayed out logged the identical line again.
    `loop.launch`'s own `launch_held` compares the reason it is about to log against the one already recorded
    and logs only on a change; this dedupes the same way."""
    from supervisor._vendor.contract import CapacityDeferred

    class FakeSup:
        def __init__(self, layout):
            self.layout = layout

    make_task(layout, "T", reviewer=("code_review",))
    task = tasks.load(layout, "T")
    sup = FakeSup(layout)

    def deny_same(layout_, engine):
        raise CapacityDeferred(0.0, "lane is out of capacity")
    monkeypatch.setattr("supervisor.capacity.require", deny_same)
    for _ in range(5):
        assert review.dispatch(sup, task, "code_review") is None

    def deferred_events():
        lines = layout.log.read_text(encoding="utf-8").splitlines()
        return [json.loads(e) for e in lines if e.strip() and json.loads(e).get("event") == "review_deferred"]

    assert len(deferred_events()) == 1, "five identical deferrals must log once, not once per turn"

    def deny_other(layout_, engine):
        raise CapacityDeferred(0.0, "a different hold reason")
    monkeypatch.setattr("supervisor.capacity.require", deny_other)
    assert review.dispatch(sup, task, "code_review") is None
    assert len(deferred_events()) == 2, "a changed reason must still be logged, the same way launch_held's does"


def test_a_new_capacity_hold_after_a_successful_dispatch_is_logged_again(layout):
    """`_defer_once`'s `(task, role)` key was never cleared once a review did dispatch, so a genuinely new
    capacity hold later in the same process -- a second review round for the same task and role, even with the
    identical reason text as the first hold -- was silently never logged again for the rest of the process's
    life. `dispatch()` clears the entry on every lane it resolves without raising `CapacityDeferred` (the
    success path), so the next hold episode is reported exactly as the first one was."""
    make_task(layout, "T", reviewer=("code_review",))
    task = tasks.load(layout, "T")

    def deferred_events():
        lines = layout.log.read_text(encoding="utf-8").splitlines()
        return [json.loads(e) for e in lines if e.strip() and json.loads(e).get("event") == "review_deferred"]

    review._defer_once(layout, task, "code_review", "lane is out of capacity")
    assert len(deferred_events()) == 1
    review._clear_deferred(task, "code_review")               # what a successful lane resolution now does
    review._defer_once(layout, task, "code_review", "lane is out of capacity")
    assert len(deferred_events()) == 2, "a new hold episode after a successful dispatch must be logged again"


def test_full_cycle_implement_verify_review_complete(layout):
    review_task(layout, "T")
    os.environ["FAKE_REVIEW_VERDICT"] = "ACCEPT"
    run_until(layout, lambda: tasks.load(layout, "T").status == TaskStatus.COMPLETE)
    t = tasks.load(layout, "T")
    assert t.status == TaskStatus.COMPLETE
    assert len(t.delivery.reviews) == 1 and t.delivery.reviews[0].verdict.value == "ACCEPT"
    assert t.delivery.reviews[0].vendor == "claude"


def test_dispatch_computes_prior_round_context_once(layout, monkeypatch):
    """review.dispatch() needs the previous-round context for both the packet (review_brief) and the dispatch
    extra (prior_round/digest_diff) - one computation shared between the two, not one each -
    a frozen manifest, a text snapshot and a unified diff built twice is wasted work on
    every single review dispatch, not only a round with a prior round to show."""
    from supervisor import packets
    review_task(layout, "T")
    sup = Supervisor(layout, sleep_s=0)
    sup.once()                                                     # a1 delivery -> WAITING_FOR_REVIEW
    calls = []
    orig = packets.prior_round_context

    def counting(*a, **k):
        calls.append(1)
        return orig(*a, **k)
    monkeypatch.setattr(packets, "prior_round_context", counting)
    review.dispatch(sup, tasks.load(layout, "T"), "code_review")
    assert len(calls) == 1


def test_revise_verdict_dispatches_an_automatic_revision(layout):
    review_task(layout, "T")
    os.environ["FAKE_REVIEW_VERDICT"] = "REVISE"
    run_until(layout, lambda: len(jobs_mod.for_task(layout, "T")) >= 3, timeout=30)
    # a1 delivery, a2 review (REVISE), a3 the automatic revision re-dispatch
    recs = jobs_mod.for_task(layout, "T")
    assert [r.get("spec", {}).get("kind", "delivery") for r in recs[:2]] == ["delivery", "review"]
    assert any(r.get("spec", {}).get("kind", "delivery") == "delivery" and r["attempt_id"] != recs[0]["attempt_id"] for r in recs)


def test_a_revise_verdict_is_logged_as_the_verdict_it_was_not_a_collapsed_status(layout):
    """`REVIEW_STATUS` (adapters/claude_cli.py) maps REVISE and REJECT alike onto the adapter's own PARTIAL
    Result status - useful for the retry/escalation decision, but a `job_done` log line that simply reused it
    told REVISE and REJECT apart from each other, and from any other PARTIAL worker report, by nothing at
    all."""
    review_task(layout, "T")
    os.environ["FAKE_REVIEW_VERDICT"] = "REVISE"
    run_until(layout, lambda: len(jobs_mod.for_task(layout, "T")) >= 3, timeout=30)   # delivery, review, revision
    review_rec = next(r for r in jobs_mod.for_task(layout, "T") if (r.get("spec") or {}).get("kind") == "review")
    done = [json.loads(e) for e in layout.log.read_text().splitlines()
           if '"job_done"' in e and review_rec["attempt_id"] in e]
    assert done and done[-1]["result"] == "REVISE"


def test_frozen_input_change_invalidates_an_in_flight_review(layout):
    review_task(layout, "T")
    os.environ["FAKE_REVIEW_VERDICT"] = "ACCEPT"
    sup = Supervisor(layout, sleep_s=0)
    sup.once()                                                     # delivery a1 dispatched + settled synchronously
    assert tasks.load(layout, "T").status == TaskStatus.WAITING_FOR_REVIEW
    sup.dispatch_reviews()                                          # review a2 in flight, frozen on digest D1
    rec = jobs_mod.for_task(layout, "T")[-1]
    stale_digest = rec["review_digest"]
    # a brand-new delivery lands before the review is collected (digest moves to D2)
    tasks.record_delivery(layout, "T", "f" * 64, actor="test", paths=["T.txt"])
    assert tasks.load(layout, "T").delivery.digest == "f" * 64
    deadline = time.time() + 20
    while time.time() < deadline and jobs_mod.read(layout, rec["attempt_id"])["phase"] != "DONE":
        sup.once(); time.sleep(0.1)
    t = tasks.load(layout, "T")
    assert not any(r.digest == stale_digest for r in t.delivery.reviews)   # discarded, never recorded


def test_redispatch_after_invalidation_refreezes_drifted_bytes_under_the_stale_digest(layout):
    """a redispatch after invalidation freezes whatever is on disk *now* as the new
    baseline. If that baseline never matched the delivery digest in the first place (bytes drifted before the
    redispatch, not during it), the old check — comparing the baseline only against itself — could never catch
    it; a verdict on stale bytes would be recorded under the original digest."""
    review_task(layout, "T")
    os.environ["FAKE_REVIEW_VERDICT"] = "ACCEPT"
    sup = Supervisor(layout, sleep_s=0)
    sup.once()                                                     # delivery a1, digest D1
    digest = tasks.load(layout, "T").delivery.digest
    sup.dispatch_reviews()                                          # review a2 in flight, frozen on the real bytes
    a2 = jobs_mod.for_task(layout, "T")[-1]["attempt_id"]
    (layout.root / "T.txt").write_text("drifted while a2 was in flight, no new delivery")
    deadline = time.time() + 20
    while time.time() < deadline and jobs_mod.read(layout, a2)["phase"] != "DONE":
        sup.once(); time.sleep(0.1)
    assert jobs_mod.read(layout, a2).get("invalidated") is True
    assert tasks.load(layout, "T").delivery.reviews == []

    deadline = time.time() + 20                                     # a3: redispatched, freezes the DRIFTED bytes
    while time.time() < deadline and len(jobs_mod.for_task(layout, "T")) < 3:
        sup.once(); time.sleep(0.1)
    a3 = jobs_mod.for_task(layout, "T")[-1]["attempt_id"]
    assert jobs_mod.read(layout, a3)["review_digest"] == digest    # still the original, now-stale digest
    deadline = time.time() + 20
    while time.time() < deadline and jobs_mod.read(layout, a3)["phase"] != "DONE":
        sup.once(); time.sleep(0.1)
    t = tasks.load(layout, "T")
    assert t.delivery.reviews == []                                 # a3's own baseline never matched D1 either
    assert jobs_mod.read(layout, a3).get("invalidated") is True
    assert t.status == TaskStatus.BLOCKED                           # MAX_INVALIDATIONS (2) reached


def test_two_reviewers_revising_the_same_digest_cost_one_revision_not_two(layout):
    """two required reviewers both REVISE the same digest. Escalating per-reviewer
    (instead of once per digest round) used to charge two revisions for one failed round, so the real second
    (senior-model) attempt the budget was meant to buy never ran."""
    review_task(layout, "T", reviewer=("chief_architect", "code_review"))
    os.environ["FAKE_REVIEW_VERDICT"] = "REVISE"
    sup = Supervisor(layout, sleep_s=0)
    sup.once()                                                     # a1 delivery
    sup.dispatch_reviews()                                          # a2 + a3, both required roles, in flight together
    recs = jobs_mod.for_task(layout, "T")
    assert len(recs) == 3
    assert {r.get("review_role") for r in recs[1:]} == {"chief_architect", "code_review"}
    deadline = time.time() + 20
    while time.time() < deadline and any(jobs_mod.read(layout, r["attempt_id"])["phase"] != "DONE" for r in recs[1:]):
        sup.once(); time.sleep(0.1)
    deadline = time.time() + 20                                     # the automatic revision, once dispatched
    while time.time() < deadline and len(jobs_mod.for_task(layout, "T")) < 4:
        sup.once(); time.sleep(0.1)
    all_recs = jobs_mod.for_task(layout, "T")
    deliveries = [r for r in all_recs if (r.get("spec") or {}).get("kind", "delivery") == "delivery"]
    assert len(deliveries) == 2                                     # a1 + exactly one revision, not two
    assert escalation._load(layout, "T")["counters"]["review"] == 1   # R-14: review charges its own counter
    assert tasks.load(layout, "T").status != TaskStatus.BLOCKED     # budget not exhausted by a single round


def test_accept_with_a_blocking_finding_is_rejected_not_recorded(layout):
    """a schema-correct but self-contradictory ACCEPT (carrying a blocking finding) must
    never be recorded as a verdict — contract.review_result()'s cross-field rule existed but neither adapter
    enforced it on a reviewer's own answer."""
    review_task(layout, "T")
    os.environ["FAKE_REVIEW_VERDICT"] = "ACCEPT_INVALID"
    sup = Supervisor(layout, sleep_s=0)
    sup.once()
    sup.dispatch_reviews()
    rec = jobs_mod.for_task(layout, "T")[-1]
    deadline = time.time() + 20
    while time.time() < deadline and jobs_mod.read(layout, rec["attempt_id"])["phase"] != "DONE":
        sup.once(); time.sleep(0.1)
    t = tasks.load(layout, "T")
    assert t.delivery.reviews == []                                 # never recorded, despite the model's "ACCEPT"
    assert jobs_mod.read(layout, rec["attempt_id"])["result"] == "FAILED"


@pyad.job("missing_artifact")
def _missing_artifact(root, run_dir, **_):
    return {"status": "COMPLETE", "artifacts": ["missing.txt"], "notes": "claims complete; never wrote it"}


def test_mixed_round_with_accept_landing_last_still_escalates_once(layout):
    """ingest() used to return before the round-completion check whenever the
    verdict it had just ingested was ACCEPT, so a round whose last-landing verdict is ACCEPT (after an earlier
    required reviewer said REVISE) silently dropped the revision: no record_failure, no revision brief, no issue,
    no task note — the task sat IN_PROGRESS with nothing reported and nothing left to re-queue it."""
    review_task(layout, "T", reviewer=("code_review", "chief_architect"))
    os.environ["FAKE_REVIEW_VERDICT_CODE_REVIEW"] = "REVISE"
    os.environ["FAKE_REVIEW_VERDICT_CHIEF_ARCHITECT"] = "ACCEPT"
    sup = Supervisor(layout, sleep_s=0)
    sup.once()                                                     # a1 delivery
    sup.dispatch_reviews()                                          # a2 code_review, a3 chief_architect, together
    recs = jobs_mod.for_task(layout, "T")
    assert len(recs) == 3
    deadline = time.time() + 20
    while time.time() < deadline and any(jobs_mod.read(layout, r["attempt_id"])["phase"] != "DONE" for r in recs[1:]):
        sup.once(); time.sleep(0.1)
    deadline = time.time() + 20                                     # the automatic revision, once dispatched
    while time.time() < deadline and len(jobs_mod.for_task(layout, "T")) < 4:
        sup.once(); time.sleep(0.1)
    all_recs = jobs_mod.for_task(layout, "T")
    deliveries = [r for r in all_recs if (r.get("spec") or {}).get("kind", "delivery") == "delivery"]
    assert len(deliveries) == 2                                     # a1 + exactly one revision, not zero
    t = tasks.load(layout, "T")
    assert t.status == TaskStatus.IN_PROGRESS                       # not stranded with a stale WAITING_FOR_REVIEW


def test_first_listed_reviewer_revising_does_not_strand_the_round(layout):
    """_evaluate used to short-circuit on the first-listed role's
    non-ACCEPT verdict and move the task straight to IN_PROGRESS the instant that role reported, even though a
    later-listed required role's review had not been dispatched yet — pending() only dispatches for
    WAITING_FOR_REVIEW tasks, so the round could never complete at all."""
    review_task(layout, "T", reviewer=("code_review", "chief_architect"))
    os.environ["FAKE_REVIEW_VERDICT"] = "REVISE"
    sup = Supervisor(layout, sleep_s=0)
    sup.once()                                                     # a1 delivery
    assert tasks.load(layout, "T").status == TaskStatus.WAITING_FOR_REVIEW
    review.dispatch(sup, tasks.load(layout, "T"), "code_review")    # dispatch only the first-listed role
    a2 = jobs_mod.for_task(layout, "T")[-1]["attempt_id"]
    deadline = time.time() + 20                                     # settle only: never call dispatch_reviews()
    while time.time() < deadline and jobs_mod.read(layout, a2)["phase"] != "DONE":   # here, or chief_architect
        sup.settle(); time.sleep(0.1)                               # would get auto-dispatched too (masking the bug)
    t = tasks.load(layout, "T")
    assert t.status == TaskStatus.WAITING_FOR_REVIEW                # still waiting on chief_architect, not stranded
    assert review.pending(layout) == [(t, "chief_architect")]


def test_blocked_review_redispatches_the_role_instead_of_recording_a_verdict(layout):
    """BLOCKED is an interruption, not a judgement on the work (continuity
    protocol). Recording it as a ReviewRecord is a one-way door — pending() never re-dispatches a role with a
    live review for the digest — so the required verdict could never be obtained again by automation."""
    review_task(layout, "T")
    os.environ["FAKE_REVIEW_VERDICT"] = "BLOCKED"
    sup = Supervisor(layout, sleep_s=0)
    sup.once()                                                     # a1 delivery
    # dispatch + settle only, never sup.once()/dispatch_reviews() here: once() would re-dispatch code_review the
    # instant a2 settles, leaving it permanently "in flight" and masking what pending() reports in between.
    review.dispatch(sup, tasks.load(layout, "T"), "code_review")    # a2
    a2 = jobs_mod.for_task(layout, "T")[-1]["attempt_id"]
    deadline = time.time() + 20
    while time.time() < deadline and jobs_mod.read(layout, a2)["phase"] != "DONE":
        sup.settle(); time.sleep(0.1)
    t = tasks.load(layout, "T")
    assert t.delivery.reviews == []                                 # never recorded as a verdict
    assert t.status == TaskStatus.WAITING_FOR_REVIEW                # not permanently blocked after one interruption
    assert review.pending(layout) == [(t, "code_review")]           # re-dispatchable

    for _ in range(review.MAX_INVALIDATIONS - 1):                   # exhaust the remaining budget: repeated BLOCKED
        review.dispatch(sup, tasks.load(layout, "T"), "code_review")
        attempt = jobs_mod.for_task(layout, "T")[-1]["attempt_id"]
        deadline = time.time() + 20
        while time.time() < deadline and jobs_mod.read(layout, attempt)["phase"] != "DONE":
            sup.settle(); time.sleep(0.1)
    assert tasks.load(layout, "T").status == TaskStatus.BLOCKED     # cap reached: now it is left for the owner


def test_blocked_review_budget_is_not_double_charged_by_a_crash_replay(layout):
    """loop.ingest() calls review.ingest() (which may set blocked_review=True on the
    attempt) and only marks that same attempt DONE *after* review.ingest() returns (supervisor/loop.py ingest). A
    supervisor crash in that window, replayed against the same persisted record, must not count the one real
    interruption as two against MAX_INVALIDATIONS — or the role is never actually redispatched."""
    review_task(layout, "T")
    sup = Supervisor(layout, sleep_s=0)
    sup.once()                                                     # a1 delivery -> WAITING_FOR_REVIEW
    digest = tasks.load(layout, "T").delivery.digest
    attempt_id = "T.a2"
    jobs_mod.prepare(layout, "T", attempt_id, "claude_cli", {"kind": "review"},
                     review_role="code_review", review_digest=digest)
    jobs_mod.set_phase(layout, attempt_id, "RUNNING")               # in flight, same as a real review job
    rec = jobs_mod.read(layout, attempt_id)
    result = Result(status="BLOCKED", raw={"verdict": "BLOCKED", "summary": "cut off mid-review"})

    review.ingest(sup, rec, result)                                 # first ingestion; crash before loop marks DONE
    assert tasks.load(layout, "T").status == TaskStatus.WAITING_FOR_REVIEW
    rec = jobs_mod.read(layout, attempt_id)                          # the persisted record a replay would reload
    assert rec.get("blocked_review") is True and rec["phase"] != "DONE"   # not advanced to DONE by review.ingest itself

    review.ingest(sup, rec, result)                                 # replay: same attempt, same result, after "crash"
    t = tasks.load(layout, "T")
    assert t.status == TaskStatus.WAITING_FOR_REVIEW                # one real interruption, not two: budget intact
    jobs_mod.set_phase(layout, attempt_id, "DONE", result="BLOCKED")  # loop.ingest() finally closes the attempt out
    assert review.pending(layout) == [(t, "code_review")]           # still redispatchable, not stranded BLOCKED


def test_verification_failure_dispatches_a_revision_despite_its_own_attempt_still_being_open(layout, monkeypatch):
    """loop.ingest() calls escalation.record_failure()
    before marking the failing delivery DONE, so the failing attempt is still 'open' by jobs.open_records() at
    that moment. dispatch_revision's own-attempt exclusion must still let the revision through end to end
    through Supervisor.ingest, not just through the FakeSupervisor unit tests in test_escalation.py.

    A model lane may retry an unchanged brief after a failed verification (the same brief, run by a different
    session, can land differently); a deterministic lane cannot (R-12). This case is about the open-attempt
    race, not about that distinction, so the python adapter stands in for a model lane here the same way
    test_no_silent_failures.py's `test_a_failed_agent_run_is_retried_within_the_budget_then_diagnosed` does."""
    monkeypatch.setattr(Supervisor, "IMMEDIATE_RETRY_LANES", ("python",))     # stand in for a model lane
    make_task(layout, "T")
    def fn(doc):
        doc["job"] = {"adapter": "python", "fn": "missing_artifact"}
        doc["tests"] = []
    tasks._update(layout, "T", fn)
    sup = Supervisor(layout, sleep_s=0)
    deadline = time.time() + 20
    while time.time() < deadline and len(jobs_mod.for_task(layout, "T")) < 2:
        sup.once(); time.sleep(0.1)
    t = tasks.load(layout, "T")
    # the revision really was dispatched (not silently skipped as "attempt already open"): the task moved back
    # to IN_PROGRESS for the new attempt instead of sitting FAILED with nothing queued
    assert "revision after verification failure" in t.attempts[-1].jobs[-1]["note"]   # §4.6: note moved to jobs[]
    assert t.status == TaskStatus.IN_PROGRESS


def test_a_deterministic_job_s_failed_verification_is_not_relaunched_automatically(layout):
    """FL-05's second hole: a deterministic job's own output cannot change on an unchanged rerun, so relaunching
    it after a failed verification only repeats the same miss a second time. `python` is a non-model lane by
    default (`IMMEDIATE_RETRY_LANES` is `gate.MODEL_LANES`), so this is the production default, no stand-in."""
    make_task(layout, "T")
    def fn(doc):
        doc["job"] = {"adapter": "python", "fn": "missing_artifact"}
        doc["tests"] = []
    tasks._update(layout, "T", fn)
    sup = Supervisor(layout, sleep_s=0)
    deadline = time.time() + 20
    while time.time() < deadline and tasks.load(layout, "T").status not in (TaskStatus.BLOCKED, TaskStatus.FAILED):
        sup.once(); time.sleep(0.1)
    delivery_records = [r for r in jobs_mod.for_task(layout, "T") if (r.get("spec") or {}).get("kind", "delivery") == "delivery"]
    assert len(delivery_records) == 1                      # no second, identical launch
    # verification failure already leaves the task FAILED (tasks.advance()); escalate only moves a task off
    # IN_PROGRESS (R-18, see test_escalate_on_a_failed_task_adds_a_note_instead_of_an_illegal_transition), so
    # the no-retry decision adds a note here rather than a BLOCKED transition - FAILED already stops automatic work.
    assert tasks.load(layout, "T").status == TaskStatus.FAILED


# ------------------------------------------------------------------ review 1.10.0 round 4: one input for verdict and report

def _review_job(layout, sup, attempt_id, role, digest):
    run_dir = layout.runs / "T" / attempt_id
    run_dir.mkdir(parents=True, exist_ok=True)
    jobs_mod.prepare(layout, "T", attempt_id, "claude_cli", {"kind": "review", "run_dir": str(run_dir)},
                     review_role=role, review_digest=digest)
    jobs_mod.set_phase(layout, attempt_id, "RUNNING")
    return jobs_mod.read(layout, attempt_id), run_dir


def test_the_recorded_report_is_the_jobs_own_result_not_a_later_file(layout):
    """Review 1.10.0 round 4: result.json replaced between the job's end and ingestion. The verdict and the report
    that speaks for it both come from the collected result; the replacement is never recorded as the rationale."""
    import json
    review_task(layout, "T")
    sup = Supervisor(layout, sleep_s=0)
    sup.once()
    digest = tasks.load(layout, "T").delivery.digest
    rec, run_dir = _review_job(layout, sup, "T.a2", "code_review", digest)
    original = {"verdict": "ACCEPT", "summary": "ORIGINAL summary", "findings": []}
    (run_dir / "result.json").write_text(json.dumps(original), encoding="utf-8")
    (run_dir / "result.json").write_text(json.dumps({"verdict": "REJECT", "summary": "WINDOW FORGED"}), encoding="utf-8")
    review.ingest(sup, rec, Result(status="COMPLETE", raw=original))
    [r] = tasks.load(layout, "T").delivery.reviews
    assert r.verdict.value == "ACCEPT" and r.report.endswith("review_report.json")
    doc, state = tasks.review_report(layout, r)
    assert state == "ok" and doc["summary"] == "ORIGINAL summary"
    (layout.root / r.report).write_text(json.dumps({"verdict": "ACCEPT", "summary": "LATER FORGED"}), encoding="utf-8")
    assert tasks.review_report(layout, r) == (None, "changed")


@pytest.mark.parametrize("mode", ["edited", "link", "unhashed"])
def test_escalation_never_quotes_an_unverifiable_earlier_report(layout, monkeypatch, mode):
    """Review 1.10.0 round 4: reviewer A's report changes while B works; when B's verdict completes the round the
    revision brief quotes B verbatim and says A's rationale is unavailable — never the substituted text."""
    import json
    review_task(layout, "T", reviewer=("code_review", "senior_pm"))
    sup = Supervisor(layout, sleep_s=0)
    sup.once()
    digest = tasks.load(layout, "T").delivery.digest
    rec_a, _ = _review_job(layout, sup, "T.a2", "code_review", digest)
    a = {"verdict": "REVISE", "summary": "s", "findings": [{"category": "correctness", "blocking": True,
                                                             "message": "A REAL finding", "evidence": "x:1"}]}
    review.ingest(sup, rec_a, Result(status="COMPLETE", raw=a))
    jobs_mod.set_phase(layout, "T.a2", "DONE", result="COMPLETE")
    [ra] = tasks.load(layout, "T").delivery.reviews
    report = layout.root / ra.report
    forged = json.dumps({"verdict": "REVISE", "findings": [{"category": "x", "message": "FORGED finding",
                                                            "evidence": "y"}]})
    if mode == "edited":
        report.write_text(forged, encoding="utf-8")
    elif mode == "link":
        (layout.root / "forged.json").write_text(forged, encoding="utf-8")
        report.unlink()
        try:
            os.symlink(layout.root / "forged.json", report)
        except (OSError, AttributeError):
            pytest.skip("creating symlinks needs privileges here")
    else:
        report.write_text(forged, encoding="utf-8")
        def drop(doc):
            for r in doc["delivery"]["reviews"]:
                r.pop("report_sha256", None)
        tasks._update(layout, "T", drop)
    seen = []
    monkeypatch.setattr(escalation, "record_failure", lambda sup_, tid, kind, text, **kw: seen.append(text))
    rec_b, _ = _review_job(layout, sup, "T.a3", "senior_pm", digest)
    b = {"verdict": "REVISE", "summary": "s", "findings": [{"category": "quality", "blocking": True,
                                                             "message": "B REAL finding", "evidence": "z:2"}]}
    review.ingest(sup, rec_b, Result(status="COMPLETE", raw=b))
    [text] = seen
    assert "B REAL finding" in text and "FORGED" not in text and "A REAL finding" not in text
    # The role header sits on its own line (not merged with the first finding's own line): packets.cap_detail's
    # mandatory test reads a line's own first characters, and a merged line would hide a finding's own
    # BLOCKING/advisory marker behind the role prefix.
    assert "code_review (REVISE):\nverdict REVISE; rationale unavailable" in text


def test_a_queued_cli_review_is_bound_to_the_report_as_submitted(layout):
    """Review 1.10.0 round 4: the CLI hashes the report when the command is submitted; a replacement before the
    loop applies it shows as changed, not as the reviewer's text."""
    import json
    from supervisor import commands
    review_task(layout, "T")
    sup = Supervisor(layout, sleep_s=0)
    sup.once()
    digest = tasks.load(layout, "T").delivery.digest
    (layout.root / "manual.json").write_text(json.dumps({"verdict": "ACCEPT", "summary": "AS SUBMITTED"}),
                                             encoding="utf-8")
    sha = tasks.report_file_sha256(layout, "manual.json")
    commands.submit(layout, "task.review", {"task_id": "T", "digest": digest, "role": "code_review",
                                            "verdict": "ACCEPT", "report": "manual.json", "report_sha256": sha},
                    actor="review")
    (layout.root / "manual.json").write_text(json.dumps({"verdict": "ACCEPT", "summary": "SWAPPED"}), encoding="utf-8")
    commands.apply_all(layout)
    [r] = tasks.load(layout, "T").delivery.reviews
    assert r.report_sha256 == sha and tasks.review_report(layout, r) == (None, "changed")


# ------------------------------------------------------------------ review 1.10.0 round 5: no hash means no provenance

def _delivered_for_review(layout):
    review_task(layout, "T")
    sup = Supervisor(layout, sleep_s=0)
    sup.once()
    return tasks.load(layout, "T").delivery.digest


@pytest.mark.parametrize("case", ["missing", "link", "oversized"])
def test_the_cli_refuses_a_report_it_cannot_bind(layout, case):
    """Review 1.10.0 round 5: a report that cannot be hashed at submission is refused, so nothing is queued that a
    later file could be passed off as."""
    from typer.testing import CliRunner
    from supervisor.cli import app
    digest = _delivered_for_review(layout)
    rel = "report.json"
    if case == "link":
        (layout.root / "real.json").write_text('{"verdict": "ACCEPT"}', encoding="utf-8")
        try:
            os.symlink(layout.root / "real.json", layout.root / rel)
        except (OSError, AttributeError):
            pytest.skip("creating symlinks needs privileges here")
    elif case == "oversized":
        (layout.root / rel).write_bytes(b" " * (tasks.MAX_REPORT_BYTES + 1))
    result = CliRunner().invoke(app, ["task", "review", "T", digest, "code_review", "ACCEPT", "--report", rel])
    assert result.exit_code != 0 and "cannot be bound" in result.output
    assert not list(layout.commands.glob("*.json")) and not tasks.load(layout, "T").delivery.reviews


def test_an_explicit_null_hash_is_kept_and_never_replaced_by_a_later_file(layout):
    """A queued payload saying "no verifiable hash" stays unverified: a file that appears before the loop applies the
    command is not hashed in its place."""
    import json
    from supervisor import commands
    digest = _delivered_for_review(layout)
    commands.submit(layout, "task.review", {"task_id": "T", "digest": digest, "role": "code_review",
                                            "verdict": "ACCEPT", "report": "late.json", "report_sha256": None},
                    actor="review")
    (layout.root / "late.json").write_text(json.dumps({"verdict": "REJECT", "summary": "QUEUED FORGED"}),
                                           encoding="utf-8")
    commands.apply_all(layout)
    [r] = tasks.load(layout, "T").delivery.reviews
    assert r.report == "late.json" and r.report_sha256 is None
    assert tasks.review_report(layout, r) == (None, "unverified")


def test_record_review_without_provenance_still_hashes_the_file_now(layout):
    import hashlib
    digest = _delivered_for_review(layout)
    (layout.root / "r.json").write_text('{"verdict": "ACCEPT", "summary": "s"}', encoding="utf-8")
    tasks.record_review(layout, "T", digest, "code_review", "ACCEPT", report="r.json")
    [r] = tasks.load(layout, "T").delivery.reviews
    assert r.report_sha256 == hashlib.sha256((layout.root / "r.json").read_bytes()).hexdigest()
