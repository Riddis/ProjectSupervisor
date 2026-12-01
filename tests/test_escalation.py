import yaml

from supervisor import (commands as commands_mod, escalation, inbox as inbox_mod, jobs as jobs_mod,
                        packets as packets_mod, scheduler, tasks)
from supervisor.models.task import TaskStatus
from tests.conftest import make_task


class FakeSupervisor:
    """Records what escalation would have dispatched without launching anything real."""

    def __init__(self, layout):
        self.layout = layout
        self.calls = []
        self.diagnoses = []

    def dispatch(self, task, adapter_name, note="dispatch", **kw):
        if kw.get("kind") == "diagnosis":            # the exception route's job, counted separately
            self.diagnoses.append({"task": task, "adapter": adapter_name, "note": note, **kw})
            return {"attempt_id": f"{task.id}.diag{len(self.diagnoses)}"}
        self.calls.append({"task": task, "adapter": adapter_name, "note": note})
        return {"attempt_id": f"{task.id}.fake"}


def _senior_routing(layout, senior_model="opus"):
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text(yaml.safe_dump(
        {"roles": {"engineer": {"adapter": "claude_cli", "model": "sonnet", "senior_model": senior_model}}}))


def test_normalize_collapses_hashes_and_numbers():
    a = escalation.normalize("missing artifacts: out/9f8e7d6c5b4a3210.txt (attempt 1)")
    b = escalation.normalize("missing artifacts: out/aaaaaaaaaaaaaaaa.txt (attempt 2)")
    assert a == b


def test_signature_is_stable_and_order_independent_of_whitespace():
    assert escalation.signature("a  b\tc") == escalation.signature("a b c")


def test_open_issue_allocates_sequential_ids(layout):
    first = escalation.open_issue(layout, "first problem", "high", "engineer", "detail 1")
    second = escalation.open_issue(layout, "second problem", "high", "engineer", "detail 2")
    assert first["id"] == "I-001" and second["id"] == "I-002"
    assert (layout.issues / "I-001.yaml").exists()


def test_first_failure_retries_on_the_normal_model(layout):
    _senior_routing(layout)
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    outcome = escalation.record_failure(sup, "T", "verification", "missing artifacts: out.txt")
    assert outcome == {"action": "retry", "revision": 1, "senior": False, "signature": outcome["signature"]}
    assert len(sup.calls) == 1
    job = scheduler.job_spec(sup.calls[0]["task"])
    assert job.get("model") != "opus" and "Revision required" in job.get("prompt", "")


def test_second_revision_of_a_distinct_failure_uses_the_senior_model(layout):
    _senior_routing(layout)
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "verification", "missing artifacts: out.txt")
    outcome = escalation.record_failure(sup, "T", "verification", "a completely different problem: timeout in step 2")
    assert outcome["action"] == "retry" and outcome["senior"] is True
    job = scheduler.job_spec(sup.calls[1]["task"])
    assert job.get("model") == "opus"


def test_same_signature_twice_escalates_and_opens_an_issue(layout):
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "verification", "missing artifacts: out.txt")
    outcome = escalation.record_failure(sup, "T", "verification", "missing artifacts: out.txt")
    assert outcome["action"] == "escalate" and outcome["issue"] == "I-001"
    assert len(sup.calls) == 1                             # no second dispatch — retries stopped
    assert tasks.load(layout, "T").status == TaskStatus.BLOCKED
    assert (layout.issues / "I-001.yaml").exists()


def test_revision_budget_exhausted_escalates_even_with_distinct_signatures(layout):
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "verification", "problem one")
    escalation.record_failure(sup, "T", "verification", "problem two")
    outcome = escalation.record_failure(sup, "T", "verification", "problem three")
    assert outcome["action"] == "escalate" and len(sup.calls) == 2


def test_replay_ignores_a_sibling_review_attempt_when_checking_whether_the_revision_already_dispatched(layout):
    """a crash between writing the decision and dispatching it replays through
    _replay(); a sibling REVIEW attempt numbered higher than the failing delivery must not be mistaken for the
    revision having already gone out — only a later DELIVERY attempt proves that (dispatch_revision's own guard
    already applies this filter; _replay must apply the same one)."""
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    outcome = escalation.record_failure(sup, "T", "verification", "missing artifacts: out.txt", event="T.a1")
    assert outcome["action"] == "retry" and len(sup.calls) == 1
    # simulate: the crash happened before the dispatch above was durable; meanwhile a review job (not the
    # revision) was queued for the same task and given a higher attempt number
    jobs_mod.prepare(layout, "T", "T.a2", "codex_cli", {"kind": "review", "run_dir": str(layout.runs / "T" / "T.a2")})
    replay = escalation.record_failure(sup, "T", "verification", "missing artifacts: out.txt", event="T.a1")
    assert replay["action"] == "retry" and len(sup.calls) == 2    # really re-dispatched, not assumed-already-sent


def test_escalate_on_a_failed_task_adds_a_note_instead_of_an_illegal_transition(layout):
    """verification failures leave the task FAILED (tasks.advance()); `_apply`'s escalate branch only moves a
    task off IN_PROGRESS, never a FAILED one (that is for the owner's own Hold to do) — a note is enough,
    since FAILED already stops automatic work."""
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    tasks.set_status(layout, "T", "FAILED")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "verification", "x")
    outcome = escalation.record_failure(sup, "T", "verification", "x")
    assert outcome["action"] == "escalate"
    assert tasks.load(layout, "T").status == TaskStatus.FAILED


# ---- retry budgets split by cause ----
#
# One counter used to charge infrastructure failures and content revisions alike: four infrastructure
# failures could spend the budget a content review needed, and every blocked review round cost a
# diagnosis session that only repeated what the review had already said. The fix splits one counter into
# three, by cause (`substance`, `infra`, `stall`), plus a `total` across all of them, with the limits and
# the cause table as data in config/routing.yaml, not constants.

def _budget_routing(layout, limits=None, causes=None):
    layout.config.mkdir(parents=True, exist_ok=True)
    budget = {}
    if limits:
        budget["limits"] = limits
    if causes:
        budget["causes"] = causes
    (layout.config / "routing.yaml").write_text(yaml.safe_dump({"escalation": {"budget": budget}}))


def test_four_infrastructure_failures_do_not_spend_the_content_review_budget(layout):
    """The recorded defect: a task's first content review arrived after four verifier-condition
    failures had already spent the one shared budget. With the budget split by cause, four `infra`
    failures leave the `substance` counter untouched, so the first content review still gets its own,
    full budget."""
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    # four distinct quoting failures — normalize() collapses digits, so these differ by word, not by number
    details = ["quoting failure in the basetemp argument", "quoting failure in the cwd argument",
              "quoting failure in the interpreter argument", "quoting failure in the allow-list match"]
    for detail in details:
        outcome = escalation.record_failure(sup, "T", "verification", detail, reason="infra")
        assert outcome["action"] == "retry"
    content_review = escalation.record_failure(sup, "T", "review", "finding: the brief is missing a section")
    assert content_review["action"] == "retry"
    assert not sup.diagnoses


def test_revise_with_new_findings_continues_without_diagnosis_while_substance_remains(layout):
    """Trigger 2's own boundary, from the other side: as long as `substance` is not yet spent, a REVISE
    round with a new finding each time is a plain retry — the counter is spent, the next brief is the
    reviewer's findings, and no diagnosis session is raised to decide what the review already said."""
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    first = escalation.record_failure(sup, "T", "review", "finding: missing error handling")
    second = escalation.record_failure(sup, "T", "review", "finding: missing a test for the edge case")
    assert first["action"] == "retry" and second["action"] == "retry"
    assert not sup.diagnoses


def test_substance_exhausted_escalates_even_with_new_findings(layout):
    """Trigger 2: once `substance` (default budget 2) is spent, the next REVISE escalates even though its
    finding is new — "this contract is not landing" is more likely than "one more round will land it"."""
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "review", "finding: missing error handling")
    escalation.record_failure(sup, "T", "review", "finding: missing a test for the edge case")
    third = escalation.record_failure(sup, "T", "review", "finding: yet another, brand new issue")
    assert third["action"] == "escalate"


def test_a_repeated_finding_signature_escalates_at_any_count(layout):
    """Trigger 1: the same defect twice is the signal that another round will not fix it — it escalates
    immediately, however much of the budget remains (here, on the very first retry)."""
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "review", "finding: missing error handling")
    repeat = escalation.record_failure(sup, "T", "review", "finding: missing error handling")
    assert repeat["action"] == "escalate"


def test_a_reject_escalates_immediately_regardless_of_the_counters(layout):
    """Trigger 4: a REJECT is a verdict on the approach, not a list of repairs — it escalates at once even
    on the very first round, with the whole budget still unspent."""
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    outcome = escalation.record_failure(sup, "T", "review", "verdict REJECT: wrong approach entirely", immediate=True)
    assert outcome["action"] == "escalate" and len(sup.calls) == 0


def test_total_budget_exhausted_escalates_across_causes(layout):
    """Trigger 3: whatever the mix of causes, a `total` cap bounds the whole chain — set low here so it is
    reached before any single cause's own (much higher) limit would be."""
    _budget_routing(layout, limits={"substance": 100, "infra": 100, "stall": 100, "total": 3})
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "verification", "condition one", reason="infra")
    escalation.record_failure(sup, "T", "stalled", "stop one")
    escalation.record_failure(sup, "T", "review", "finding: something distinct")
    fourth = escalation.record_failure(sup, "T", "worker_failed", "crashed again, distinctly")
    assert fourth["action"] == "escalate"


def test_escalation_event_keys_are_never_rekeyed_by_the_budget_split(layout):
    """The event key stays the id of the job that failed (or the stall key) — durable, and the replay key
    for every decision already recorded. Splitting one counter into three must not touch it."""
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "verification", "problem one", event="T.a1", reason="infra")
    escalation.record_failure(sup, "T", "verification", "problem one", event="T.a1", reason="infra")  # replay
    state = escalation._load(layout, "T")
    assert list(state["events"].keys()) == ["T.a1"]


# ---- a review verdict charges a counter of its own, never the one worker/verification failures share ----
#
# `worker_failed`, `worker_blocked`, `verification` and `review` all charged the same `substance` counter
# (limit 2): two unrelated worker failures could already leave it spent, so a task's very first review verdict
# escalated straight to the owner with text claiming the review budget was spent, when no review round had
# actually run more than once.

def test_two_worker_failures_then_one_review_verdict_do_not_exhaust_the_review_budget(layout):
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "worker_failed", "crashed once")
    escalation.record_failure(sup, "T", "worker_failed", "crashed again, distinctly")
    outcome = escalation.record_failure(sup, "T", "review", "finding: first review verdict")
    assert outcome["action"] == "retry", (
        "a review's own, first failure must not already be the review budget spent by two unrelated worker failures")


def test_review_exhaustion_text_states_how_many_rounds_actually_ran(layout):
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "review", "finding: first, distinct")
    escalation.record_failure(sup, "T", "review", "finding: second, distinct")
    escalation.record_failure(sup, "T", "review", "finding: third, distinct")
    from supervisor import inbox as inbox_mod
    items = inbox_mod.open_items(layout, "owner")
    assert items, "expected an owner decision item once the review budget is spent"
    text = items[-1]["summary"] + (items[-1].get("detail") or "")
    assert "3 review" in text, (
        f"the owner text must state how many reviews actually ran, not a stock sentence: {text!r}")


def test_review_exhaustion_routes_to_owner_even_when_a_project_still_maps_review_to_substance(layout):
    """A project that already overrode `escalation.budget.causes` with its own copy of the old table keeps
    mapping `review` to `substance` until it adds the new line itself (the override always layers over this
    module's own table) -- the common way to retune one entry is to copy the whole table first, then edit it.
    Under that mapping a review exhaustion charges cause "substance" with trigger "substance_exhausted", not
    the default cause "review" with trigger "cause_exhausted"; the straight-to-owner route must still take it,
    on the strength of the escalation's own source, never by checking which cause string happened to be
    charged."""
    _budget_routing(layout, causes={"review": "substance"})
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "review", "finding: first, distinct")
    escalation.record_failure(sup, "T", "review", "finding: second, distinct")
    escalation.record_failure(sup, "T", "review", "finding: third, distinct")
    assert not sup.diagnoses, "a review exhaustion must never fall through to a diagnosis session"
    from supervisor import inbox as inbox_mod
    items = inbox_mod.open_items(layout, "owner")
    assert items, "expected an owner decision item once the review budget is spent"
    text = items[-1]["summary"] + (items[-1].get("detail") or "")
    assert "3 review" in text, (
        f"the owner text must state how many reviews actually ran even under a project's own cause override: {text!r}")


def test_a_legacy_shared_counter_upgrades_into_substance_not_a_fresh_budget(layout):
    """A task mid-flight when the split lands already spent part of the old single shared counter. The old
    field only ever charged the one counter the new `substance` now covers, so the upgrade must carry that
    spend over, not reset every counter to zero — a reset no diagnosis or owner REQUEUE ever granted."""
    from supervisor._vendor.contract import atomic_json
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    p = escalation._state_path(layout, "T")
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(p, {"revisions": 2, "events": {}})   # pre-2.8.0 document: the shared budget (default 2) already spent
    sup = FakeSupervisor(layout)
    # pre-2.8.0 only ever charged the single shared counter for a cause substance still covers today
    # (verification/worker failures) — review now charges its own, separate counter, so the carried-over
    # spend must still block one of substance's own causes, not a review verdict.
    outcome = escalation.record_failure(sup, "T", "verification", "finding: brand new issue")
    assert outcome["action"] == "escalate"           # a fresh budget would have retried instead
    assert "resets" not in escalation._load(layout, "T")   # carrying the spend over is not a grant


# ---- a second consecutive non-COMPLETE worker status goes straight to diagnosis ----
#
# A worker that cannot meet its contract inside its own envelope (a write outside owned_paths, a sandbox
# denial) was retried with the same brief as long as its own report kept changing enough to dodge the
# repeated-signature rule and stay under the cause budget - one recorded case ran 8 attempts over 129
# minutes before a worker read the loop's own source and reported BLOCKED on purpose, the one status that
# already skipped the retry. The worker's own report never becoming COMPLETE twice in a row is itself the
# signal that another identical attempt will not either.

def test_a_first_worker_failed_still_retries_as_before(layout):
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    outcome = escalation.record_failure(sup, "T", "worker_failed", "wrote outside owned_paths: out/extra.txt")
    assert outcome["action"] == "retry"
    assert len(sup.calls) == 1


def test_a_second_consecutive_worker_failed_escalates_instead_of_retrying(layout):
    """Two distinct messages (no repeated signature to catch this on its own) - the budget (default 2) would
    still have let a second retry through, with a third needed to escalate. The consecutive-status rule stops
    it one attempt sooner: the second non-COMPLETE report in a row, whatever its exact text, goes straight to
    diagnosis instead of spending that second retry."""
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "worker_failed", "wrote outside owned_paths: out/extra.txt", event="T.a1")
    outcome = escalation.record_failure(sup, "T", "worker_failed", "sandbox denied: tmp/scratch.log", event="T.a2")
    assert outcome["action"] == "escalate"
    assert escalation._load(layout, "T")["events"]["T.a2"]["trigger"] == "consecutive_non_complete"
    assert len(sup.calls) == 1                              # no second, identical retry spent
    assert sup.diagnoses                                     # reaches the exception route, not the owner directly


def test_a_worker_blocked_then_a_worker_failed_counts_as_consecutive_too(layout):
    """'Whatever the status is': a BLOCKED report already skips its own retry (no_retry); a differently-
    reported non-COMPLETE status right after it is still the second one in a row, not a fresh first."""
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "worker_blocked", "cannot reach the tool folder", retry=False, event="T.a1")
    outcome = escalation.record_failure(sup, "T", "worker_failed", "a completely different report this time", event="T.a2")
    assert outcome["action"] == "escalate"
    assert escalation._load(layout, "T")["events"]["T.a2"]["trigger"] == "consecutive_non_complete"
    assert len(sup.calls) == 0


def test_a_verification_failure_between_two_worker_failures_breaks_the_consecutive_streak(layout):
    """The worker reaching COMPLETE (even if verification then disagreed) is not a non-COMPLETE report - it
    must not count toward, or be counted against by, the consecutive-status rule. `substance`'s own cause
    budget is raised here so the ordinary cause-exhaustion rule (three `substance` calls, budget 2) cannot
    also explain an escalate, isolating the consecutive-status rule alone."""
    _budget_routing(layout, limits={"substance": 100})
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "worker_failed", "wrote outside owned_paths: out/extra.txt")
    escalation.record_failure(sup, "T", "verification", "missing artifacts: out.txt")
    outcome = escalation.record_failure(sup, "T", "worker_failed", "a completely different report this time")
    assert outcome["action"] == "retry"                      # the streak was broken, not still at one


def test_reset_retries_clears_the_consecutive_streak_too(layout):
    """A diagnosis or owner REQUEUE granting a fresh start must forgive this streak along with the ordinary
    counters - otherwise the very next report after a deliberate fresh start escalates on arrival."""
    make_task(layout, "T")
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = FakeSupervisor(layout)
    escalation.record_failure(sup, "T", "worker_failed", "wrote outside owned_paths: out/extra.txt")
    escalation.reset_retries(layout, "T", reason="diagnosis granted a fresh start")
    outcome = escalation.record_failure(sup, "T", "worker_failed", "a completely different report this time")
    assert outcome["action"] == "retry"


# ---- a non-ACCEPT owner answer on an approval must reach a worker, not dead-end ----
#
# `inbox.apply_approval` records the answer and `tasks.advance` moves the task back to IN_PROGRESS ("owner
# response is MODIFY") — and used to stop there: the eligibility walk only takes NOT_STARTED/READY tasks, the
# stall sweep only FAILED/BLOCKED ones, and the revision route was reached only through a recorded failure,
# which this path never recorded. The owner's note stayed on the approval record and reached no worker.

DIGEST = "d" * 64


def _ready_for_approval(layout, tid="T", note=""):
    """`tid` delivered, verified, with no reviewer, and an open approval card — exactly where a task sits
    once `tasks.advance()` first parks it WAITING_FOR_HUMAN."""
    _senior_routing(layout)
    make_task(layout, tid, human="required")
    tasks.set_status(layout, tid, "IN_PROGRESS")
    tasks.record_delivery(layout, tid, DIGEST, actor="test", paths=[])
    tasks.record_verification(layout, tid, DIGEST, ok=True)
    tasks.advance(layout, tid)
    assert tasks.load(layout, tid).status == TaskStatus.WAITING_FOR_HUMAN
    return inbox_mod.create(layout, for_role="owner", subject="Approve delivery", summary="needs approval",
                            kind=inbox_mod.APPROVAL_KIND, allowed_responses=inbox_mod.APPROVAL_RESPONSES,
                            free_text=True, from_="loop", task_id=tid, approval_digest=DIGEST)


def test_owner_modify_through_the_queued_command_dispatches_exactly_one_revision_with_the_note(layout):
    item = _ready_for_approval(layout)
    commands_mod.submit(layout, "inbox.answer",
                        {"item_id": item["id"], "response": "MODIFY", "note": "rename the output file"},
                        actor="owner", command_id="cmd-1")
    commands_mod.apply_all(layout)
    # the record landed and the task moved, but — before the fix — nothing dispatches anything further
    assert tasks.load(layout, "T").status == TaskStatus.IN_PROGRESS

    sup = FakeSupervisor(layout)
    escalation.route_approval_answers(sup)
    assert len(sup.calls) == 1
    job = scheduler.job_spec(sup.calls[0]["task"])
    assert "rename the output file" in job.get("prompt", "")
    assert "owner" in job.get("prompt", "")


def test_a_long_owner_note_is_wrapped_in_the_brief_rather_than_cut_or_dropped(layout):
    """The owner's note is the whole instruction the revision exists to carry out, so it belongs to the class
    `packets.cap_detail` never drops for size, beside a blocking review finding. Carried as ordinary droppable
    text it was dropped whole once it ran past the soft cap — and in the realistic shape of that, a pasted
    paragraph with no newline anywhere in it, the brief's quoted block came back holding nothing but the "left
    out at this brief's size cap" note: the worker is told the owner asked for something and not what, with no
    report path to read it at either. Wrapped across several marked lines is a bound that still carries the
    whole instruction; cutting it in place, like a truncated blocking finding, would lose the back half of a
    note no report path can point the worker back at."""
    item = _ready_for_approval(layout)
    # One physical line, well over the per-line cap, ending on a sentinel a truncation at the cap would drop.
    note = "rename every output file and keep the old one beside it. " * 120 + "KEEP-THE-TAIL-TOO"
    assert len(note) > packets_mod.DETAIL_CAP
    commands_mod.submit(layout, "inbox.answer", {"item_id": item["id"], "response": "MODIFY", "note": note},
                        actor="owner", command_id="cmd-1")
    commands_mod.apply_all(layout)

    sup = FakeSupervisor(layout)
    escalation.route_approval_answers(sup)
    assert len(sup.calls) == 1
    prompt = scheduler.job_spec(sup.calls[0]["task"]).get("prompt", "")
    assert "KEEP-THE-TAIL-TOO" in prompt, "the whole note, including its tail, must reach the brief wrapped, never cut"
    reconstructed = prompt.replace("\nowner: ", "")   # undo the wrap's own per-chunk marker, nothing else
    assert note in reconstructed, "the whole note survives, in order, once the wrap's own markers are undone"
    assert packets_mod.MANDATORY_LINE_TRUNCATION not in prompt, "an owner note is wrapped, not cut"


def test_owner_modify_charges_no_retry_budget(layout):
    item = _ready_for_approval(layout, note="")
    commands_mod.submit(layout, "inbox.answer", {"item_id": item["id"], "response": "MODIFY", "note": "tweak it"},
                        actor="owner", command_id="cmd-1")
    commands_mod.apply_all(layout)
    sup = FakeSupervisor(layout)
    escalation.route_approval_answers(sup)
    assert escalation._load(layout, "T")["counters"] == {"substance": 0, "infra": 0, "stall": 0, "review": 0, "total": 0}


def test_a_replayed_answer_launches_no_second_revision(layout):
    item = _ready_for_approval(layout)
    sup = FakeSupervisor(layout)
    for _ in range(2):                            # the same command id, submitted and applied twice (a retry)
        commands_mod.submit(layout, "inbox.answer", {"item_id": item["id"], "response": "MODIFY", "note": "tweak it"},
                            actor="owner", command_id="cmd-1")
        commands_mod.apply_all(layout)
        escalation.route_approval_answers(sup)
    assert len(sup.calls) == 1


def test_the_loops_own_collection_of_an_answered_item_gives_the_same_result(layout):
    """The second route to the same place: an item already answered (e.g. by the Control Center) that the
    loop itself collects and applies (`inbox.apply_approval`, as `Supervisor.request_approvals` does for an
    item whose record never landed) must dispatch the identical, single revision."""
    item = _ready_for_approval(layout)
    answered = inbox_mod.answer(layout, item["id"], "MODIFY", "tweak it", by="owner")
    assert answered["status"] == "answered"
    # simulate the loop re-collecting an already-answered item, the same call request_approvals makes
    inbox_mod.apply_approval(layout, answered, by="loop")
    assert tasks.load(layout, "T").status == TaskStatus.IN_PROGRESS

    sup = FakeSupervisor(layout)
    escalation.route_approval_answers(sup)
    assert len(sup.calls) == 1
    job = scheduler.job_spec(sup.calls[0]["task"])
    assert "tweak it" in job.get("prompt", "")


def test_owner_accept_is_unaffected(layout):
    item = _ready_for_approval(layout)
    commands_mod.submit(layout, "inbox.answer", {"item_id": item["id"], "response": "ACCEPT"}, actor="owner")
    commands_mod.apply_all(layout)
    assert tasks.load(layout, "T").status == TaskStatus.COMPLETE
    sup = FakeSupervisor(layout)
    escalation.route_approval_answers(sup)
    assert not sup.calls


def test_owner_reject_ends_as_a_visible_owner_stop_not_in_progress_with_nothing_in_flight(layout):
    item = _ready_for_approval(layout)
    commands_mod.submit(layout, "inbox.answer",
                        {"item_id": item["id"], "response": "REJECT", "note": "wrong approach entirely"},
                        actor="owner")
    commands_mod.apply_all(layout)
    assert tasks.load(layout, "T").status == TaskStatus.IN_PROGRESS   # not yet routed

    sup = FakeSupervisor(layout)
    escalation.route_approval_answers(sup)
    t = tasks.load(layout, "T")
    assert t.status == TaskStatus.BLOCKED
    assert t.held, "a REJECT must leave a durable, visible owner stop, the same a deliberate Hold always is"
    assert not sup.calls, "a REJECT is a verdict on the approach, not a list of repairs — no revision is dispatched"
    # the stall sweep's own convention for an owner's deliberate stop: `held` excludes it outright
    assert t.held.get("by") == "owner"


# ---- a dispatch this turn could not land must not be recorded as done ----
#
# The first routing fix recorded the decision, then called dispatch_revision and threw its return value away.
# `dispatch_revision` returns {"skipped": ...} whenever another delivery attempt of this task is already open —
# a human-lane delivery still open while it waits on this very owner, a gate hold, or the same turn
# scheduler.plan() already dispatched one. Because the event was already in state["events"], the next turn's
# sweep saw it and skipped straight past it, forever: the owner's note never reached a worker.

def test_a_dispatch_that_cannot_land_this_turn_still_lands_on_a_later_one(layout):
    item = _ready_for_approval(layout)
    jobs_mod.write(layout, {"attempt_id": "T.a1", "task_id": "T", "phase": "RUNNING", "spec": {"kind": "delivery"}})
    commands_mod.submit(layout, "inbox.answer",
                        {"item_id": item["id"], "response": "MODIFY", "note": "rename the output file"},
                        actor="owner", command_id="cmd-1")
    commands_mod.apply_all(layout)

    sup = FakeSupervisor(layout)
    escalation.route_approval_answers(sup)
    assert not sup.calls, "a second open delivery attempt means dispatch_revision could not launch one yet"
    assert escalation.event_outcome(layout, "T", f"approval:{DIGEST}") == "pending", \
        "a dispatch that could not land must not be marked done, or the note is lost for good"

    jobs_mod.write(layout, {"attempt_id": "T.a1", "task_id": "T", "phase": "DONE", "spec": {"kind": "delivery"}})
    escalation.route_approval_answers(sup)
    assert len(sup.calls) == 1
    job = scheduler.job_spec(sup.calls[0]["task"])
    assert "rename the output file" in job.get("prompt", "")
    assert escalation.event_outcome(layout, "T", f"approval:{DIGEST}") == "routed"

    # a third turn (the open attempt long gone, the decision already routed) dispatches nothing further
    escalation.route_approval_answers(sup)
    assert len(sup.calls) == 1


# ---- neither side effect may raise into the loop ----
#
# `tasks.hold` raises TaskError on a transition BLOCKED does not allow (COMPLETE allows none; CANCELLED allows
# only NOT_STARTED) — exactly the state of a task the owner REJECTed and someone then cancelled or
# force-completed. `packets.revision_brief` raises PolicyViolation on owner-authored note text that trips the
# packet screener. Both must end the way `_apply`/`refuse_packet` already end them for every other failure
# source, never as an uncaught exception out of the loop's own turn.

def test_a_reject_on_a_task_since_cancelled_leaves_a_note_not_a_raise(layout):
    _ready_for_approval(layout)
    decision = {"action": "hold", "event": "approval:x", "note": "wrong approach entirely"}
    state = escalation._load(layout, "T")
    state["events"]["approval:x"] = decision          # the decision record() itself already makes durable
    escalation._save(layout, "T", state)
    tasks.set_status(layout, "T", "CANCELLED", actor="owner", note="cancelled by the owner")
    sup = FakeSupervisor(layout)
    escalation._apply_approval_answer(sup, tasks.load(layout, "T"), decision)   # must not raise TaskError
    t = tasks.load(layout, "T")
    assert t.status == TaskStatus.CANCELLED
    assert any("wrong approach entirely" in n.get("note", "") for n in (t.notes or []))
    assert escalation.event_outcome(layout, "T", "approval:x") == "routed"


def test_a_modify_whose_revision_packet_is_refused_ends_blocked_not_raised(layout, monkeypatch):
    from supervisor import packets as packets_mod, policy

    item = _ready_for_approval(layout)
    commands_mod.submit(layout, "inbox.answer",
                        {"item_id": item["id"], "response": "MODIFY", "note": "tweak it"},
                        actor="owner", command_id="cmd-1")
    commands_mod.apply_all(layout)

    def _refuse(*a, **kw):
        raise policy.PolicyViolation("a matched pattern")
    monkeypatch.setattr(packets_mod, "revision_brief", _refuse)

    sup = FakeSupervisor(layout)
    escalation.route_approval_answers(sup)       # must not raise PolicyViolation
    t = tasks.load(layout, "T")
    assert t.status == TaskStatus.BLOCKED
    assert not sup.calls
    assert escalation.event_outcome(layout, "T", f"approval:{DIGEST}") == "routed"


# ---- a task already terminal when the sweep runs is left alone ----
#
# With no status filter, `tasks.load_all` hands the sweep every task, including one an operator moved out of
# IN_PROGRESS as a workaround (CANCELLED, or an owner-forced COMPLETE) while this gap stood open. Dispatching a
# revision into it opens a fresh attempt the launch gate then refuses forever; holding it raises. Skip it
# outright, the same way `gate.check` already treats a terminal task as refused rather than retried.

def test_a_cancelled_task_is_skipped_outright_by_the_sweep(layout):
    item = _ready_for_approval(layout)
    commands_mod.submit(layout, "inbox.answer",
                        {"item_id": item["id"], "response": "MODIFY", "note": "tweak it"},
                        actor="owner", command_id="cmd-1")
    commands_mod.apply_all(layout)
    tasks.set_status(layout, "T", "CANCELLED", actor="owner", note="worked around by hand")

    sup = FakeSupervisor(layout)
    escalation.route_approval_answers(sup)
    assert not sup.calls, "a cancelled task gets no fresh attempt dispatched into it"
    assert tasks.load(layout, "T").status == TaskStatus.CANCELLED
