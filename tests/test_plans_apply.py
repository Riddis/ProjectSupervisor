"""supervisor/plans.py's applier: the plan is its own
journal, apply is ordered, idempotent and resumable, resume is always the last operation, and a plan that cannot
finish stops visibly instead of half-applying. No test here touches the validator's own refusal codes (test_plans.py
owns those); every plan here is otherwise clean and exercises the fixed operation order: create, dependency edits,
contract patches, set_job, resume."""
from __future__ import annotations

import sys

import pytest
import yaml

from supervisor import inbox as inbox_mod
from supervisor import plans, store, testing
from supervisor import tasks as tasks_mod
from supervisor.loop import Supervisor
from supervisor.models.task import TaskStatus

PLAN_ID = "T1.d1"
PY = sys.executable
# A real, passing argv: the preflight now runs against this, not just a
# resolve check): this release wires the applier's `set_job` into the real preflight, so a template too thin to
# pass it (no `argv` at all) would refuse every otherwise-clean plan in this file with RF-08.
TEMPLATE_YAML = yaml.safe_dump({"version": 1, "templates": {
    "noop": {"adapter": "process", "argv": [PY, "-c", "pass"], "may_be_set_by": ["owner", "plan"], "params": {}}}})


def _write_template(layout):
    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "job_templates.yaml").write_text(TEMPLATE_YAML, encoding="utf-8")


def _setup(layout, rev=1, subject_status="BLOCKED"):
    """T1 (the subject) and a five-operation plan exercising every category of the fixed order, in that same
    order, so each operation's original index equals its category rank: 0 create_task, 1 add_dependency,
    2 patch_contract, 3 set_job (the task this same plan creates, its first job), 4 resume.

    `subject_status` is the subject's own starting status: BLOCKED and FAILED are both first-class here (the
    stall lane dispatches on either, and the validator refuses neither), and both release to READY by an allowed
    transition."""
    from tests.conftest import make_task
    make_task(layout, "T1", status=subject_status, owned_paths=["."])
    _write_template(layout)
    ops = [
        {"op": "create_task", "task": {"id": "T2", "title": "T2", "objective": "o", "owner_role": "engineer",
                                        "cost_category": "deterministic", "artifacts": ["x"], "tests": ["t"],
                                        "actions": ["a"], "acceptance": "ok"}},
        {"op": "add_dependency", "task": "T1", "depends_on": ["T2"]},
        {"op": "patch_contract", "task": "T1", "fields": {"tests": ["t", "t2"]}},
        {"op": "set_job", "task": "T2", "template": "noop", "params": {}},
        {"op": "resume", "task": "T1", "as": "ready"},
    ]
    return {"plan_schema": 1, "id": PLAN_ID, "subject": {"task": "T1"}, "reason": "repair this task",
            "expected_rev": {"T1": rev}, "operations": ops}


def _release_entries(layout, task_id="T1"):
    """The subject's own history entries written by the applier's release: the only durable proof that this
    plan's `resume` operation actually ran, which the subject's current status cannot carry."""
    return [h for h in tasks_mod.load(layout, task_id).history
            if h.get("by") == "plan" and h.get("note") == f"released by plan {PLAN_ID}"]


def _approve(layout, plan_id=PLAN_ID):
    """Stand in for the owner's own apply_plan click, for a test that resumes a crashed plan past its first
    entry rather than exercising the owner's choice itself: every plan `_setup()` builds carries a create_task,
    which never classifies A, so a resumption found applying or stuck needs a recorded approval naming it before
    a second `apply()` call is honest."""
    doc = plans.load_plan(layout, plan_id)
    digest = plans.operations_digest(doc.get("operations") or [], doc.get("expected_rev") or {})
    return store.update(plans.path_for(layout, plan_id),
                        lambda d: {**d, "approval": {"item": "H-test-approval", "operations_digest": digest}})


def test_propose_writes_refused_status_for_an_invalid_plan(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED")
    doc = {"plan_schema": 1, "id": "T1.bad", "subject": {"task": "T1"}, "reason": "x",
           "expected_rev": {"T1": 1}, "operations": [{"op": "bogus", "task": "T1"}]}
    result = plans.propose(layout, doc)
    assert result["status"] == "refused"
    assert any(r["code"] == "RF-01" for r in result["refusals"])
    assert plans.apply(layout, "T1.bad") == result             # terminal: a no-op, never half-applied


def test_apply_raises_for_an_unknown_plan(layout):
    with pytest.raises(plans.PlanError):
        plans.apply(layout, "nope")


def test_apply_twice_is_a_noop(layout):
    doc = _setup(layout)
    plans.propose(layout, doc)
    first = plans.apply(layout, PLAN_ID)
    assert first["status"] == "applied"
    before = store.read(plans.path_for(layout, PLAN_ID))

    second = plans.apply(layout, PLAN_ID)
    after = store.read(plans.path_for(layout, PLAN_ID))
    assert second["status"] == "applied"
    assert before == after, "apply() on an already-applied plan rewrote the journal"


@pytest.mark.parametrize("op_name,op_index", [("create_task", 0), ("add_dependency", 1), ("patch_contract", 2),
                                              ("set_job", 3), ("resume", 4)])
def test_a_crash_between_every_pair_of_operations_leaves_the_subject_stopped_and_resumes(
        layout, monkeypatch, op_name, op_index):
    """A crash (here: the operation's own effect raising once) between the previous operation's journal write and
    this one's leaves `done` exactly where it was and the subject exactly where it already was — never half
    released. The next turn (a second call to apply()) finishes the plan from the journal."""
    doc = _setup(layout)
    plans.propose(layout, doc)
    real = plans._EFFECTS[op_name]
    calls = {"n": 0}

    def flaky(layout_, op, plan_doc):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash")
        return real(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, op_name, flaky)

    first = plans.apply(layout, PLAN_ID)
    assert first["status"] == "applying"
    assert sorted(first["done"]) == list(range(op_index)), "an operation after the crash point was journalled"
    assert tasks_mod.load(layout, "T1").status == TaskStatus.BLOCKED, "the subject moved on a half-applied plan"
    _approve(layout)                   # stamped against the operations/expected_rev this crash left behind

    second = plans.apply(layout, PLAN_ID)
    assert second["status"] == "applied"
    assert sorted(second["done"]) == [0, 1, 2, 3, 4]
    assert tasks_mod.load(layout, "T1").status == TaskStatus.READY, "resume did not run last turn finished it"
    assert tasks_mod.load(layout, "T2").id == "T2"


def test_stale_expected_rev_refuses_with_rf19_before_the_first_mutation(layout):
    doc = _setup(layout)
    plans.propose(layout, doc)
    tasks_mod.add_note(layout, "T1", "an unrelated change", actor="owner")   # moves T1's rev under the plan
    result = plans.apply(layout, PLAN_ID)
    assert result["status"] == "refused"
    assert any(r["code"] == "RF-19" for r in result["refusals"])
    assert not (layout.tasks / "T2.yaml").exists(), "create_task ran despite the stale rev"
    assert tasks_mod.load(layout, "T1").status == TaskStatus.BLOCKED


def test_stuck_after_max_resumes_opens_one_owner_item_and_rolls_back_nothing(layout, monkeypatch):
    doc = _setup(layout)
    plans.propose(layout, doc)

    def always_fails(layout_, op, plan_doc):
        raise RuntimeError("permanent failure")
    monkeypatch.setitem(plans._EFFECTS, "patch_contract", always_fails)

    result = plans.apply(layout, PLAN_ID)              # first entry: create_task/add_dependency land, patch_contract fails
    _approve(layout)                                   # stamped against the operations/expected_rev that first entry left
    for _ in range(plans.DEFAULT_MAX_RESUMES - 1):
        result = plans.apply(layout, PLAN_ID)

    assert result["status"] == "stuck"
    assert sorted(result["done"]) == [0, 1], "an operation past the failing one was journalled"
    open_owner_items = [i for i in inbox_mod.all_items(layout) if i.get("status") == "open" and i.get("for") == "owner"]
    assert len(open_owner_items) == 1
    item = open_owner_items[0]
    assert PLAN_ID in item["summary"]
    assert "patch_contract" in item["summary"]
    assert tasks_mod.load(layout, "T2").id == "T2"                      # the completed create_task stays applied
    assert "T2" in tasks_mod.load(layout, "T1").depends_on              # the completed add_dependency stays applied
    assert tasks_mod.load(layout, "T1").status == TaskStatus.BLOCKED    # resume never ran — nothing released

    # a second round of failing attempts does not open a second item (dedup_key)
    for _ in range(plans.DEFAULT_MAX_RESUMES):
        plans.apply(layout, PLAN_ID)
    still_open = [i for i in inbox_mod.all_items(layout) if i.get("status") == "open" and i.get("for") == "owner"]
    assert len(still_open) == 1

    cancelled = plans.cancel_plan(layout, PLAN_ID)
    assert cancelled["status"] == "abandoned"
    assert sorted(cancelled["done"]) == [0, 1]
    assert tasks_mod.load(layout, "T2").id == "T2"
    assert "T2" in tasks_mod.load(layout, "T1").depends_on

    # cancel_plan is a no-op from here; apply() on an abandoned plan does nothing
    assert plans.apply(layout, PLAN_ID)["status"] == "abandoned"


def test_cancel_plan_refuses_off_a_plan_that_is_not_stuck(layout):
    doc = _setup(layout)
    plans.propose(layout, doc)
    with pytest.raises(plans.PlanError):
        plans.cancel_plan(layout, PLAN_ID)


def test_replayed_propose_and_apply_applies_the_plan_once(layout):
    doc = _setup(layout)
    first_propose = plans.propose(layout, doc)
    replay_propose = plans.propose(layout, doc)
    assert replay_propose == first_propose, "a second propose() of the same id re-validated or rewrote the plan"

    applied = plans.apply(layout, PLAN_ID)
    assert applied["status"] == "applied"

    replay_propose_after = plans.propose(layout, doc)
    assert replay_propose_after["status"] == "applied"
    replay_apply = plans.apply(layout, PLAN_ID)
    assert replay_apply["status"] == "applied"

    t1 = tasks_mod.load(layout, "T1")
    assert t1.depends_on.count("T2") == 1
    assert t1.tests.count("t2") == 1
    assert t1.status == TaskStatus.READY


def test_resume_plans_sweep_continues_an_applying_plan(layout, monkeypatch):
    doc = _setup(layout)
    plans.propose(layout, doc)
    real = plans._EFFECTS["resume"]
    calls = {"n": 0}

    def flaky(layout_, op, plan_doc):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash")
        return real(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, "resume", flaky)

    plans.apply(layout, PLAN_ID)                                         # stops with resume still pending
    assert store.read(plans.path_for(layout, PLAN_ID))["status"] == "applying"
    _approve(layout)                   # stamped against the operations/expected_rev this crash left behind

    acted = plans.resume_plans(layout)
    assert acted == [PLAN_ID]
    assert store.read(plans.path_for(layout, PLAN_ID))["status"] == "applied"
    assert tasks_mod.load(layout, "T1").status == TaskStatus.READY


def test_resume_plans_leaves_a_stuck_plan_for_the_owner(layout, monkeypatch):
    doc = _setup(layout)
    plans.propose(layout, doc)

    def always_fails(layout_, op, plan_doc):
        raise RuntimeError("permanent failure")
    monkeypatch.setitem(plans._EFFECTS, "patch_contract", always_fails)
    plans.apply(layout, PLAN_ID)              # first entry: create_task/add_dependency land, patch_contract fails
    _approve(layout)                          # stamped against the operations/expected_rev that first entry left
    for _ in range(plans.DEFAULT_MAX_RESUMES - 1):
        plans.apply(layout, PLAN_ID)
    assert store.read(plans.path_for(layout, PLAN_ID))["status"] == "stuck"

    acted = plans.resume_plans(layout)
    assert acted == [], "the sweep auto-retried a stuck plan instead of leaving it for the owner"
    assert store.read(plans.path_for(layout, PLAN_ID))["status"] == "stuck"


def test_the_loops_own_turn_resumes_an_applying_plan(layout, monkeypatch):
    doc = _setup(layout)
    plans.propose(layout, doc)
    real = plans._EFFECTS["resume"]
    calls = {"n": 0}

    def flaky(layout_, op, plan_doc):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash")
        return real(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, "resume", flaky)

    plans.apply(layout, PLAN_ID)                                         # stops with resume still pending
    assert store.read(plans.path_for(layout, PLAN_ID))["status"] == "applying"
    _approve(layout)                   # stamped against the operations/expected_rev this crash left behind

    Supervisor(layout, sleep_s=0).once()
    assert store.read(plans.path_for(layout, PLAN_ID))["status"] == "applied"
    assert tasks_mod.load(layout, "T1").status == TaskStatus.READY


def test_a_full_owner_inbox_does_not_crash_apply_and_the_plan_still_goes_stuck(layout, monkeypatch):
    """`_open_stuck_item`'s own `inbox.create` raises `InboxFull` whenever the owner's three-item cap
    (`inbox.MAX_OPEN_PER_ROLE`) is already spent -- a routine condition `loop.py` catches everywhere else it opens
    an item. `apply()` and `resume_plans()` must still reach `stuck` and never let that exception out; the item
    opens on a later sweep, once the inbox has room."""
    doc = _setup(layout)
    plans.propose(layout, doc)
    for i in range(inbox_mod.MAX_OPEN_PER_ROLE):
        inbox_mod.create(layout, for_role="owner", subject=f"unrelated {i}", summary=f"unrelated {i}", detail="",
                         kind="question", from_="test")

    def always_fails(layout_, op, plan_doc):
        raise RuntimeError("permanent failure")
    monkeypatch.setitem(plans._EFFECTS, "patch_contract", always_fails)

    result = plans.apply(layout, PLAN_ID)              # first entry: create_task/add_dependency land, patch_contract fails
    _approve(layout)                                   # stamped against the operations/expected_rev that first entry left
    for _ in range(plans.DEFAULT_MAX_RESUMES - 1):
        result = plans.apply(layout, PLAN_ID)              # must never raise InboxFull
    assert result["status"] == "stuck", "a full owner inbox stopped the plan from reaching stuck"
    assert not result.get("owner_item"), "an item was opened despite the cap being spent"

    acted = plans.resume_plans(layout)                      # the sweep retries the item; still must not raise
    assert acted == []
    still = store.read(plans.path_for(layout, PLAN_ID))
    assert still["status"] == "stuck"
    assert not still.get("owner_item")

    for item in inbox_mod.open_items(layout, "owner"):
        inbox_mod.answer(layout, item["id"], "ACCEPT", by="owner")        # the owner clears the inbox
    plans.resume_plans(layout)
    final = store.read(plans.path_for(layout, PLAN_ID))
    assert final.get("owner_item"), "the owner item was never opened once the inbox had room"
    open_owner_items = inbox_mod.open_items(layout, "owner")
    assert len(open_owner_items) == 1
    assert open_owner_items[0]["id"] == final["owner_item"]


def test_a_subject_held_after_promotion_is_never_released_by_resume(layout, monkeypatch):
    """RF-22 is only re-checked once, at awaiting_approval -> applying. A Hold placed afterwards -- the
    ordinary case for a plan `resume_plans` continues on a later turn, or a stuck plan the owner retries by hand
    -- must still stop the release, and the applier must never clear the Hold itself (`resume`'s own
    `actor="plan"` is outside `tasks.AUTOMATIC_ACTORS`, which is otherwise exactly what `set_status` would do)."""
    doc = _setup(layout)
    plans.propose(layout, doc)
    real = plans._EFFECTS["resume"]
    calls = {"n": 0}

    def flaky(layout_, op, plan_doc):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash")
        return real(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, "resume", flaky)

    plans.apply(layout, PLAN_ID)                              # stops with resume still pending
    _approve(layout)                   # stamped against the operations/expected_rev this crash left behind
    tasks_mod.hold(layout, "T1", actor="owner", note="owner wants to look first")

    result = plans.apply(layout, PLAN_ID)
    assert result["status"] in ("applying", "stuck"), "resume released a subject the owner now holds"
    t1 = tasks_mod.load(layout, "T1")
    assert t1.status == TaskStatus.BLOCKED, "resume moved a held subject off BLOCKED"
    assert t1.held is not None, "the applier cleared a Hold it has no authority to release"


def test_a_crash_after_resumes_effect_succeeds_before_done_is_persisted(layout, monkeypatch):
    """The window inside `resume`'s own effect, between the subject already moving to READY and `done`'s
    index being persisted. If the scheduler claims the now-READY subject before the retry runs (IN_PROGRESS by
    the time apply() is called again), replaying `resume` must find the subject already past the state it would
    have released it to, not try to force it back to READY and fail."""
    doc = _setup(layout)
    plans.propose(layout, doc)
    real_append = plans._append_done
    calls = {"n": 0}

    def flaky_append(layout_, plan_id_, idx):
        if idx == 4:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("simulated crash after the effect ran, before the journal caught up")
        return real_append(layout_, plan_id_, idx)
    monkeypatch.setattr(plans, "_append_done", flaky_append)

    first = plans.apply(layout, PLAN_ID)
    assert sorted(first["done"]) == [0, 1, 2, 3]
    assert tasks_mod.load(layout, "T1").status == TaskStatus.READY, "resume's own effect did not run"
    _approve(layout)                   # stamped against the operations/expected_rev this crash left behind

    tasks_mod.set_status(layout, "T1", TaskStatus.IN_PROGRESS, actor="loop")   # the scheduler claims it first

    second = plans.apply(layout, PLAN_ID)
    assert second["status"] == "applied", "a plan whose every operation already landed was recorded as stalled"
    assert sorted(second["done"]) == [0, 1, 2, 3, 4]
    assert tasks_mod.load(layout, "T1").status == TaskStatus.IN_PROGRESS, "resume forced the subject backwards"


def test_a_failed_subject_is_released_like_a_blocked_one(layout):
    """FAILED is the other first-class subject status for this capability -- the stall lane dispatches on
    FAILED as well as BLOCKED, the validator refuses neither, and FAILED -> READY is an allowed transition the
    framework's own repair path already makes. A plan reaching `applied` with its subject still FAILED is exactly
    the silent finish this step exists to eliminate: every operation ran, nothing stalled, nothing is visible."""
    doc = _setup(layout, subject_status="FAILED")
    plans.propose(layout, doc)

    result = plans.apply(layout, PLAN_ID)
    assert result["status"] == "applied"
    assert sorted(result["done"]) == [0, 1, 2, 3, 4]
    assert tasks_mod.load(layout, "T1").status == TaskStatus.READY, "the plan reported applied, subject unreleased"
    assert len(_release_entries(layout)) == 1, "no release was recorded against the subject"


def test_a_crash_before_the_journal_catches_up_on_a_failed_subject_replays_as_a_noop(layout, monkeypatch):
    """The crash row for a FAILED subject: the same window as the BLOCKED case (`resume`'s effect succeeds, `done` never catches up,
    the scheduler then claims the now-READY subject) over a FAILED subject. The retry must find this plan's own
    release already recorded and be a no-op, and it must not record a second release."""
    doc = _setup(layout, subject_status="FAILED")
    plans.propose(layout, doc)
    real_append = plans._append_done
    calls = {"n": 0}

    def flaky_append(layout_, plan_id_, idx):
        if idx == 4:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("simulated crash after the effect ran, before the journal caught up")
        return real_append(layout_, plan_id_, idx)
    monkeypatch.setattr(plans, "_append_done", flaky_append)

    first = plans.apply(layout, PLAN_ID)
    assert sorted(first["done"]) == [0, 1, 2, 3]
    assert tasks_mod.load(layout, "T1").status == TaskStatus.READY, "resume's own effect did not run"
    _approve(layout)                   # stamped against the operations/expected_rev this crash left behind

    tasks_mod.set_status(layout, "T1", TaskStatus.IN_PROGRESS, actor="loop")   # the scheduler claims it first

    second = plans.apply(layout, PLAN_ID)
    assert second["status"] == "applied", "a plan whose every operation already landed was recorded as stalled"
    assert sorted(second["done"]) == [0, 1, 2, 3, 4]
    assert tasks_mod.load(layout, "T1").status == TaskStatus.IN_PROGRESS, "resume forced the subject backwards"
    assert len(_release_entries(layout)) == 1, "the replayed release wrote a second history entry"


def test_a_subject_another_actor_moved_off_blocked_is_not_treated_as_released(layout, monkeypatch):
    """A second shape for the same FAILED-subject capability: `resume`'s effect never ran at all (it crashed), and some other actor then moved the
    subject off BLOCKED. The subject's status alone cannot tell that apart from this plan's own release having
    already landed -- only the subject's history can -- and a plan whose last operation never happened must stop
    visibly rather than report `applied`."""
    doc = _setup(layout)
    plans.propose(layout, doc)
    real = plans._EFFECTS["resume"]
    calls = {"n": 0}

    def flaky(layout_, op, plan_doc):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash")
        return real(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, "resume", flaky)

    plans.apply(layout, PLAN_ID)                              # stops with resume still pending, nothing released
    tasks_mod.set_status(layout, "T1", TaskStatus.IN_PROGRESS, actor="loop")   # another actor claims the subject

    result = plans.apply(layout, PLAN_ID)
    assert result["status"] != "applied", "a plan reported applied though its release never ran"
    assert 4 not in (result.get("done") or []), "resume was journalled without ever running"
    assert _release_entries(layout) == [], "a release was recorded that never happened"
    assert (result.get("last_error") or {}).get("op") == "resume", "the stall does not name the release"


@pytest.mark.parametrize("tampered", [[], [4, 0, 1, 2, 3]], ids=["truncated", "release_first"])
def test_a_stored_order_the_applier_disagrees_with_stops_the_plan(layout, monkeypatch, tampered):
    """The execution order was computed once at promotion and then trusted on every later call. A truncated
    one reaches `applied` with operations never attempted -- a silent finish, not a visible stop -- and one with
    the release moved to the front would release the subject before the work it releases has landed. The order is
    re-derived from the operations and cross-checked on every call, and a disagreement stops the plan instead of
    being executed. (`state/plans/` is written only by the applier today, so this stands in for a partial write
    rather than a reachable input.)"""
    doc = _setup(layout)
    plans.propose(layout, doc)
    real = plans._EFFECTS["create_task"]
    calls = {"n": 0}

    def flaky(layout_, op, plan_doc):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash")
        return real(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, "create_task", flaky)

    plans.apply(layout, PLAN_ID)                              # promoted to applying; nothing journalled yet
    assert store.read(plans.path_for(layout, PLAN_ID))["status"] == "applying"
    store.update(plans.path_for(layout, PLAN_ID), lambda d: {**d, "order": list(tampered)})

    result = plans.apply(layout, PLAN_ID)
    assert result["status"] != "applied", "the plan finished on an order the applier never computed"
    assert sorted(result.get("done") or []) == [], "an operation ran off an order the applier never computed"
    assert not (layout.tasks / "T2.yaml").exists()
    assert tasks_mod.load(layout, "T1").status == TaskStatus.BLOCKED, "the release ran before the work it releases"
    assert _release_entries(layout) == []


# ------------------------------------------------------------------ the applier re-checks a resumed plan's own
# history, its remaining operations and the digest its approval was sought on, every entry

def test_resuming_an_applying_plan_with_no_applier_written_history_is_refused_and_nothing_runs(layout):
    """A document found `applying` with no history entry showing `_promote_to_applying` ever wrote it — the
    shape a document dropped straight into state/plans/ would carry — is refused on that alone, before
    validate() is ever asked about its operations: nothing is created, the subject's own contract is untouched,
    and one owner item names the file."""
    doc = _setup(layout)
    order = plans._execution_order(doc["operations"])
    forged = dict(doc)
    forged.update(status="applying", done=[], order=order, resume_count=0, report={}, revisions=[],
                  history=[{"at": store.now_iso(), "by": "owner", "from": None, "to": "awaiting_approval"}])
    store.write_new(plans.path_for(layout, PLAN_ID), forged)

    result = plans.apply(layout, PLAN_ID)
    assert result["status"] == "refused"
    assert result["refusals"][0]["code"] == "plan-resume-forged"
    assert not (layout.tasks / "T2.yaml").exists(), "create_task ran off a forged document"
    assert tasks_mod.load(layout, "T1").status == TaskStatus.BLOCKED
    items = [i for i in inbox_mod.all_items(layout) if i.get("status") == "open" and i.get("for") == "owner"]
    assert len(items) == 1
    assert PLAN_ID in items[0]["summary"]
    assert plans.path_for(layout, PLAN_ID).name in (items[0].get("detail") or items[0]["summary"])


# ------------------------------------------------------------------ the other half of the same rule: a document
# found `applying` whose history does carry the applier's own promotion is resumed only if its class is A or a
# recorded approval names it -- a class above A with no approval was never asked, before this change, and the
# loop's own sweep (`resume_plans`) applied it anyway

def _forge_applying_with_genuine_history(layout, doc, plan_id=PLAN_ID):
    """The shape a document dropped straight into state/plans/ would carry if it also copied a correctly shaped
    promotion entry -- the one history line `_promote_to_applying` writes -- without ever having been through it:
    passes the history check alone, which is exactly the gap this leaves open for the class/approval check to
    close."""
    order = plans._execution_order(doc["operations"])
    forged = dict(doc)
    forged.update(status="applying", done=[], order=order, resume_count=0, report={}, revisions=[],
                  history=[{"at": store.now_iso(), "by": "diagnosis", "from": None, "to": "awaiting_approval"},
                           {"at": store.now_iso(), "by": "applier", "from": "awaiting_approval", "to": "applying"}])
    path = plans.path_for(layout, plan_id)
    if path.exists():
        store.update(path, lambda d: forged)
    else:
        store.write_new(path, forged)


def test_resuming_an_applying_owner_class_plan_with_no_approval_is_refused_through_resume_plans(layout):
    """The regression this round closes: a document found `applying`, one applier-written history line, no
    `approval` block and a `paid` create_task (class owner) -- driven through `resume_plans` itself, the sweep's
    own route, not a direct `apply()` call. Refused naming the rule and the document's path; one owner item
    raised the same way; nothing created; the waiting subject never released."""
    doc = _setup(layout)
    doc["operations"][0]["task"]["cost_category"] = "paid"
    doc["operations"][0]["task"]["owned_paths"] = ["docs/t2-scratch/"]
    assert plans.authority(doc, {}, None) == plans.CLASS_OWNER
    _forge_applying_with_genuine_history(layout, doc)

    acted = plans.resume_plans(layout)
    assert acted == [PLAN_ID]
    result = store.read(plans.path_for(layout, PLAN_ID))
    assert result["status"] == "refused"
    assert result["refusals"][0]["code"] == "plan-resume-unapproved"
    assert "class" in result["refusals"][0]["rule"] and "approval" in result["refusals"][0]["rule"]
    assert not (layout.tasks / "T2.yaml").exists(), "create_task ran off a plan never asked who approved it"
    assert tasks_mod.load(layout, "T1").status == TaskStatus.BLOCKED, "the waiting task was released anyway"
    items = [i for i in inbox_mod.all_items(layout) if i.get("status") == "open" and i.get("for") == "owner"]
    assert len(items) == 1
    assert PLAN_ID in items[0]["summary"]
    assert plans.path_for(layout, PLAN_ID).name in (items[0].get("detail") or items[0]["summary"])


def test_resuming_an_applying_class_b_plan_with_no_approval_is_refused_through_resume_plans(layout):
    """The same regression for a class-B operation rather than owner: `_setup()`'s own create_task is unmetered
    and so is already class B (`plans.authority`'s own floor for `create_task`, never A). Driven through
    `resume_plans` the same way."""
    doc = _setup(layout)
    assert plans.authority(doc, {}, None) == plans.CLASS_B
    _forge_applying_with_genuine_history(layout, doc)

    acted = plans.resume_plans(layout)
    assert acted == [PLAN_ID]
    result = store.read(plans.path_for(layout, PLAN_ID))
    assert result["status"] == "refused"
    assert result["refusals"][0]["code"] == "plan-resume-unapproved"
    assert not (layout.tasks / "T2.yaml").exists()
    assert tasks_mod.load(layout, "T1").status == TaskStatus.BLOCKED
    items = [i for i in inbox_mod.all_items(layout) if i.get("status") == "open" and i.get("for") == "owner"]
    assert len(items) == 1
    assert PLAN_ID in items[0]["summary"]


# ------------------------------------------------------------------ controls: what the fix above must leave alone

def test_control_a_class_a_plan_resumed_with_no_approval_still_applies(layout):
    """Control: class A is the one class `_open_owner_choice` never opens an item for, so a legitimately
    promoted class-A plan carries no approval honestly -- the case the history check (the first half of the same
    rule) was written for, and the fix above must not ask it for an approval it was never meant to have."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", owned_paths=["."])
    plan_id = "T1.classA"
    doc = {"plan_schema": 1, "id": plan_id, "subject": {"task": "T1"}, "reason": "repair",
           "expected_rev": {"T1": 1}, "operations": [{"op": "resume", "task": "T1", "as": "ready"}]}
    proposed = plans.propose(layout, doc)
    assert proposed["status"] == "awaiting_approval"
    assert plans.authority(proposed, tasks_mod.load_all(layout), layout) == plans.CLASS_A
    _forge_applying_with_genuine_history(layout, proposed, plan_id=plan_id)
    assert not store.read(plans.path_for(layout, plan_id)).get("approval")

    acted = plans.resume_plans(layout)
    assert acted == [plan_id]
    result = store.read(plans.path_for(layout, plan_id))
    assert result["status"] == "applied"
    assert tasks_mod.load(layout, "T1").status == TaskStatus.READY


def test_control_a_promoted_class_b_plan_with_approval_still_resumes_with_class_rederived(layout, monkeypatch):
    """Control: a legitimately promoted class-B plan always carries approval (`_open_owner_choice` stamps it
    before the owner ever answers), so the fix above must not refuse the case it was not written for -- and the
    pre-existing re-derivation (the digest-and-class comparison that runs `if approval:`) must still run
    unchanged, confirming the class an unmoved document still classifies at."""
    doc = _setup(layout)
    plans.propose(layout, doc)
    real = plans._EFFECTS["resume"]
    calls = {"n": 0}

    def flaky(layout_, op, plan_doc):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash")
        return real(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, "resume", flaky)

    plans.apply(layout, PLAN_ID)
    assert store.read(plans.path_for(layout, PLAN_ID))["status"] == "applying"
    doc_now = plans.load_plan(layout, PLAN_ID)
    digest = plans.operations_digest(doc_now["operations"], doc_now["expected_rev"])
    store.update(plans.path_for(layout, PLAN_ID),
                lambda d: {**d, "approval": {"item": "H-test", "operations_digest": digest, "class": plans.CLASS_B}})

    acted = plans.resume_plans(layout)
    assert acted == [PLAN_ID]
    result = store.read(plans.path_for(layout, PLAN_ID))
    assert result["status"] == "applied"
    assert result["approval"]["class"] == plans.CLASS_B, "an unmoved document re-derives to the same class"
    assert tasks_mod.load(layout, "T1").status == TaskStatus.READY


def test_control_a_concurrent_second_applier_is_still_refused(layout, monkeypatch):
    """Control: the one-applier-at-a-time lock is untouched by the fix above -- the second call is refused
    outright rather than reaching the approval check at all."""
    import threading
    doc = _setup(layout)
    plans.propose(layout, doc)
    real = plans._EFFECTS["create_task"]
    entered = threading.Event()
    release = threading.Event()

    def blocking(layout_, op, plan_doc):
        entered.set()
        assert release.wait(timeout=5), "the second applier never ran, so the first was never released"
        return real(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, "create_task", blocking)

    results: dict = {}

    def run_first():
        results["first"] = plans.apply(layout, PLAN_ID)
    t = threading.Thread(target=run_first)
    t.start()
    assert entered.wait(timeout=5), "the first call never reached its own effect"
    try:
        with pytest.raises(plans.PlanError, match="already being applied"):
            plans.apply(layout, PLAN_ID)
    finally:
        release.set()
        t.join(timeout=5)
    assert results["first"]["status"] == "applied"


def test_control_a_stuck_document_with_no_history_is_still_refused(layout):
    """Control: a `stuck` document with no applier-written history entry is refused by the first half of the
    same rule exactly as an `applying` one is -- the fix above adds a second check, never replaces the first."""
    doc = _setup(layout)
    order = plans._execution_order(doc["operations"])
    forged = dict(doc)
    forged.update(status="stuck", done=[0, 1], order=order, resume_count=plans.DEFAULT_MAX_RESUMES, report={},
                  revisions=[], last_error={"op_index": 2, "op": "patch_contract", "message": "x"},
                  history=[{"at": store.now_iso(), "by": "owner", "from": None, "to": "awaiting_approval"}])
    store.write_new(plans.path_for(layout, PLAN_ID), forged)

    result = plans.apply(layout, PLAN_ID)
    assert result["status"] == "refused"
    assert result["refusals"][0]["code"] == "plan-resume-forged"
    assert tasks_mod.load(layout, "T1").status == TaskStatus.BLOCKED


def test_control_the_frozen_forged_payloads_operations_are_still_refused_by_revalidation_once_history_is_added(layout):
    """Control: the other case for a frozen, invalid payload. Once a genuine-looking history line clears the
    first check, operations that do not validate are still refused by re-validation -- unmoved by the fix above.
    Class A (a `patch_contract` alone, never a `create_task`) isolates this from the second check, the same way
    the invalid-payload case is isolated from the digest check elsewhere in this module."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", owned_paths=["."])
    plan_id = "T1.frozenops"
    doc = {"plan_schema": 1, "id": plan_id, "subject": {"task": "T1"}, "reason": "repair",
           "expected_rev": {"T1": 1}, "operations": [{"op": "patch_contract", "task": "T1",
                                                        "fields": {"acceptance": "weaker"}}]}
    assert plans.authority(doc, {}, None) == plans.CLASS_A
    _forge_applying_with_genuine_history(layout, doc, plan_id=plan_id)

    result = plans.apply(layout, plan_id)
    assert result["status"] == "refused"
    assert any(r["code"] == "RF-16" for r in result["refusals"])
    assert tasks_mod.load(layout, "T1").status == TaskStatus.BLOCKED


def test_remaining_operations_refused_on_resume_when_the_subject_moved_underneath_it(layout, monkeypatch):
    """Re-validation runs on every entry, not only at promotion: an external change to the subject during the
    applying window is RF-19 on the next resumption, exactly as it would be at the first entry — while this same
    plan's own earlier effect (op 0, already in `done`) is never read back as drift nobody asked about."""
    doc = _setup(layout)
    plans.propose(layout, doc)
    _approve(layout)
    real = plans._EFFECTS["add_dependency"]
    calls = {"n": 0}

    def flaky(layout_, op, plan_doc):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash")
        return real(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, "add_dependency", flaky)

    first = plans.apply(layout, PLAN_ID)
    assert first["status"] == "applying"
    assert sorted(first["done"]) == [0]

    tasks_mod.add_note(layout, "T1", "an unrelated external change", actor="owner")  # moves T1's rev outside the plan

    second = plans.apply(layout, PLAN_ID)
    assert second["status"] == "refused"
    assert any(r["code"] == "RF-19" for r in second["refusals"])
    assert tasks_mod.load(layout, "T2").id == "T2"                 # the completed create_task stays applied
    assert "T2" not in tasks_mod.load(layout, "T1").depends_on, "add_dependency ran off a stale revalidation"
    assert tasks_mod.load(layout, "T1").status == TaskStatus.BLOCKED


def test_a_legitimately_resumed_plan_with_a_done_journal_still_finishes_past_revalidation(layout, monkeypatch):
    """Re-validation does not defeat itself: this plan's own earlier effects (already in `done`) advance its own
    `expected_rev` as they land, so resuming past them re-validates clean and the plan still finishes."""
    doc = _setup(layout)
    plans.propose(layout, doc)
    real = plans._EFFECTS["resume"]
    calls = {"n": 0}

    def flaky(layout_, op, plan_doc):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash")
        return real(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, "resume", flaky)

    first = plans.apply(layout, PLAN_ID)
    assert first["status"] == "applying"
    assert sorted(first["done"]) == [0, 1, 2, 3]
    _approve(layout)                   # stamped against the operations/expected_rev this crash left behind

    second = plans.apply(layout, PLAN_ID)
    assert second["status"] == "applied"
    assert sorted(second["done"]) == [0, 1, 2, 3, 4]
    assert tasks_mod.load(layout, "T1").status == TaskStatus.READY


def test_operations_digest_mismatch_refuses_the_applier_and_creates_nothing(layout):
    """The equality check in the applier: a plan whose operations no longer hash to the digest its approval
    recorded is refused (RF-35) before anything is created, whatever route reaches `apply()` — this is the
    direct route; `test_inbox_choices.py` owns the inbox-mediated one."""
    doc = _setup(layout)
    plans.propose(layout, doc)
    proposed = plans.load_plan(layout, PLAN_ID)
    digest = plans.operations_digest(proposed["operations"], proposed["expected_rev"])
    store.update(plans.path_for(layout, PLAN_ID),
                lambda d: {**d, "approval": {"item": "H-999", "operations_digest": digest}})
    store.update(plans.path_for(layout, PLAN_ID), lambda d: {
        **d, "operations": [d["operations"][0], d["operations"][1],
                            {**d["operations"][2], "fields": {"tests": ["t", "t2", "sneaked-in"]}},
                            d["operations"][3], d["operations"][4]]})

    result = plans.apply(layout, PLAN_ID)
    assert result["status"] == "refused"
    assert any(r["code"] == "RF-35" for r in result["refusals"])
    assert not (layout.tasks / "T2.yaml").exists()
    assert tasks_mod.load(layout, "T1").status == TaskStatus.BLOCKED


def test_a_held_subject_is_no_excuse_for_the_approval_digest(layout, monkeypatch):
    """A Hold placed after promotion skips the subject's own staleness checks -- a pause the owner lifts is not a
    defect in the plan -- but it is no excuse for the approval's own binding. A plan parked `applying` whose
    operations were swapped while it sat there is still refused (RF-35) on the next entry, held or not, and the
    swapped operation never runs: otherwise holding the subject would be enough to walk any document past the
    digest its approval was given for."""
    doc = _setup(layout)
    plans.propose(layout, doc)
    real = plans._EFFECTS["add_dependency"]
    calls = {"n": 0}

    def flaky(layout_, op, plan_doc):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash")
        return real(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, "add_dependency", flaky)

    first = plans.apply(layout, PLAN_ID)                       # parks `applying` with operations 1-4 pending
    assert first["status"] == "applying"
    assert sorted(first["done"]) == [0]
    digest = plans.operations_digest(first["operations"], first["expected_rev"])
    store.update(plans.path_for(layout, PLAN_ID),
                 lambda d: {**d, "approval": {"item": "H-999", "operations_digest": digest}})

    tasks_mod.hold(layout, "T1", actor="owner", note="owner wants to look first")
    store.update(plans.path_for(layout, PLAN_ID), lambda d: {
        **d, "operations": [d["operations"][0], d["operations"][1],
                            {**d["operations"][2], "fields": {"tests": ["t", "t2", "sneaked-in"]}},
                            d["operations"][3], d["operations"][4]]})

    second = plans.apply(layout, PLAN_ID)
    assert second["status"] == "refused"
    assert any(r["code"] == "RF-35" for r in second["refusals"])
    t1 = tasks_mod.load(layout, "T1")
    assert "sneaked-in" not in t1.tests, "the swapped operation ran because the subject was held"
    assert "T2" not in t1.depends_on, "a pending operation ran off a document the approval never covered"
    assert t1.status == TaskStatus.BLOCKED


def test_a_plan_approved_at_one_class_that_now_classifies_owner_stops_and_reopens_the_owner_item(layout):
    """The re-classification check: the operations never changed (the digest above still matches), but
    `authority()` also reads the live routing configuration, and that moved between the owner's approval and
    this entry -- a project that newly treats this plan's own cost category as metered, say. Applying it under
    the lower, stale class is refused; the plan goes back to `awaiting_approval` with a fresh owner item at the
    class it reads today, and nothing is created."""
    doc = _setup(layout)
    plans.propose(layout, doc)
    proposed = plans.load_plan(layout, PLAN_ID)
    digest = plans.operations_digest(proposed["operations"], proposed["expected_rev"])
    item = inbox_mod.create(layout, for_role="owner", subject="Approve plan", summary="needs approval",
                            kind=inbox_mod.DECISION_KIND, free_text=True, from_="applier",
                            choices=[{"id": "apply_plan",
                                     "effect": {"op": "apply_plan", "plan": PLAN_ID, "operations_digest": digest}}],
                            dedup_key=f"plan-approval:{PLAN_ID}")
    store.update(plans.path_for(layout, PLAN_ID), lambda d: {
        **d, "status": "awaiting_approval", "owner_item": item["id"],
        "approval": {"item": item["id"], "operations_digest": digest, "class": plans.CLASS_B}})
    # The owner's own click on the original item is what reaches apply() in real use, through apply_choice();
    # this test exercises the applier's own entry point directly, as test_operations_digest_mismatch above does
    # for the sibling (digest) check -- the item is answered first, so it is not left open as a stray afterwards.
    inbox_mod.answer(layout, item["id"], response="answered elsewhere", by="owner")

    layout.config.mkdir(parents=True, exist_ok=True)
    (layout.config / "routing.yaml").write_text("limits:\n  resource_cost_categories: [deterministic]\n",
                                                encoding="utf-8")

    result = plans.apply(layout, PLAN_ID)
    assert result["status"] == "awaiting_approval"
    assert result["approval"]["class"] == plans.CLASS_OWNER, "the fresh approval is recorded at today's class"
    assert result["owner_item"] != item["id"]
    assert not (layout.tasks / "T2.yaml").exists(), "the plan applied under the stale, lower-class approval"
    assert tasks_mod.load(layout, "T1").status == TaskStatus.BLOCKED

    open_items = inbox_mod.open_items(layout, "owner")
    assert len(open_items) == 1
    new_item = open_items[0]
    assert new_item["id"] == result["owner_item"]
    assert new_item["choices"][0]["effect"]["operations_digest"] == digest
    assert "now classifies" in new_item["summary"], new_item["summary"]

    # idempotent on a repeat sweep at the same new class: never a second item
    again = plans.apply(layout, PLAN_ID)
    assert again["owner_item"] == result["owner_item"]
    assert len(inbox_mod.open_items(layout, "owner")) == 1


def test_two_concurrent_appliers_on_the_same_plan_the_second_is_refused_not_queued(layout, monkeypatch):
    """One applier at a time, per plan: the second concurrent call is refused outright rather than left
    waiting (nothing would ever release it, since nothing retries this specific call on its own)."""
    import threading
    doc = _setup(layout)
    plans.propose(layout, doc)
    real = plans._EFFECTS["create_task"]
    entered = threading.Event()
    release = threading.Event()

    def blocking(layout_, op, plan_doc):
        entered.set()
        assert release.wait(timeout=5), "the second applier never ran, so the first was never released"
        return real(layout_, op, plan_doc)
    monkeypatch.setitem(plans._EFFECTS, "create_task", blocking)

    results: dict = {}

    def run_first():
        results["first"] = plans.apply(layout, PLAN_ID)
    t = threading.Thread(target=run_first)
    t.start()
    assert entered.wait(timeout=5), "the first call never reached its own effect"
    try:
        with pytest.raises(plans.PlanError, match="already being applied"):
            plans.apply(layout, PLAN_ID)
    finally:
        release.set()
        t.join(timeout=5)
    assert results["first"]["status"] == "applied"


def test_a_failing_log_write_in_the_stall_chain_never_escapes_apply(layout, monkeypatch):
    """The residual case: three `tasks.log` lines in the stall chain sat outside the try blocks that contain
    everything else, and `log()` does its own file I/O on a lock that can time out. Each sits after its own status
    write has already landed, so a lost line costs the record and never the plan -- but it would still traceback
    out of a hand-run apply."""
    doc = _setup(layout)
    plans.propose(layout, doc)

    def always_fails(layout_, op, plan_doc):
        raise RuntimeError("permanent failure")
    monkeypatch.setitem(plans._EFFECTS, "patch_contract", always_fails)
    real_log = tasks_mod.log
    stall_events = {"plan_apply_stalled", "plan_stuck", "plan_stuck_item_opened"}

    def flaky_log(layout_, event, actor, **fields):
        if event in stall_events:
            raise RuntimeError("the log's own lock timed out")
        return real_log(layout_, event, actor, **fields)
    monkeypatch.setattr(tasks_mod, "log", flaky_log)

    result = plans.apply(layout, PLAN_ID)                 # first entry: create_task/add_dependency land, patch_contract fails
    _approve(layout)                                      # stamped against the operations/expected_rev that first entry left
    for _ in range(plans.DEFAULT_MAX_RESUMES - 1):
        result = plans.apply(layout, PLAN_ID)                 # must never raise
    assert result["status"] == "stuck", "a failing log line stopped the plan from reaching stuck"
    assert result.get("owner_item"), "the owner item was lost with the log line that records it"
    assert sorted(result["done"]) == [0, 1]


def test_the_control_center_plans_page_shows_the_current_status(layout):
    doc = _setup(layout)
    plans.propose(layout, doc)
    client = testing.ui_client(layout)

    listing = client.get("/plans")
    assert listing.status_code == 200
    assert PLAN_ID in listing.text

    detail = client.get(f"/plans/{PLAN_ID}")
    assert detail.status_code == 200
    assert "awaiting_approval" in detail.text

    plans.apply(layout, PLAN_ID)
    detail = client.get(f"/plans/{PLAN_ID}")
    assert "applied" in detail.text

    missing = client.get("/plans/nope")
    assert missing.status_code == 404


# ======================================================================= `before`, on a `patch_contract`,
# is whatever `getattr(task, k)` returns -- `Check` model objects for `checks`, an `Evidence` enum member for
# `evidence` -- and `propose()`/`revise()` write it onto the plan document through `yaml.safe_dump`. Serialised,
# not raised, each on a plan that validates clean.

def test_propose_serialises_the_before_value_of_a_checks_patch_over_an_existing_check(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"], tests=["t0"],
              checks=[{"command": f"{PY} -c pass"}])
    rev = tasks_mod.load(layout, "T1").rev
    doc = {"plan_schema": 1, "id": "T1.d1", "subject": {"task": "T1"}, "reason": "r",
           "expected_rev": {"T1": rev},
           "operations": [{"op": "patch_contract", "task": "T1", "fields": {"checks": ["prose, not a command"]}},
                          {"op": "resume", "task": "T1", "as": "ready"}]}
    report, refusals = plans.validate(doc, layout)
    assert refusals == [], refusals
    before = report.graph_diff["contract_patches"][0]["before"]
    yaml.safe_dump(before)                     # must not raise: this is what store.dump does to it
    assert before["checks"] == [{"command": f"{PY} -c pass", "timeout_s": None, "cwd": None}]
    proposed = plans.propose(layout, doc)
    assert proposed["status"] == "awaiting_approval"
    assert plans.load_plan(layout, "T1.d1") is not None


def test_propose_serialises_the_before_value_of_an_evidence_tightening(layout):
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"], tests=["t0"])
    rev = tasks_mod.load(layout, "T1").rev
    doc = {"plan_schema": 1, "id": "T1.d1", "subject": {"task": "T1"}, "reason": "r",
           "expected_rev": {"T1": rev},
           "operations": [{"op": "patch_contract", "task": "T1", "fields": {"evidence": "commands"}},
                          {"op": "resume", "task": "T1", "as": "ready"}]}
    report, refusals = plans.validate(doc, layout)
    assert refusals == [], refusals
    before = report.graph_diff["contract_patches"][0]["before"]
    yaml.safe_dump(before)                     # must not raise
    assert before["evidence"] == "auto"
    proposed = plans.propose(layout, doc)
    assert proposed["status"] == "awaiting_approval"
    assert plans.load_plan(layout, "T1.d1") is not None


def test_a_patch_contract_with_no_executable_or_enum_field_is_unaffected(layout):
    """The control: a patch naming only plain-string/list fields -- no existing check, no `evidence` key --
    behaved like this before this fix and must behave identically after it."""
    from tests.conftest import make_task
    make_task(layout, "T1", status="BLOCKED", owned_paths=["x"], tests=["t0"])
    rev = tasks_mod.load(layout, "T1").rev
    doc = {"plan_schema": 1, "id": "T1.d1", "subject": {"task": "T1"}, "reason": "r",
           "expected_rev": {"T1": rev},
           "operations": [{"op": "patch_contract", "task": "T1", "fields": {"tests": ["t0", "t1"]}},
                          {"op": "resume", "task": "T1", "as": "ready"}]}
    report, refusals = plans.validate(doc, layout)
    assert refusals == [], refusals
    before = report.graph_diff["contract_patches"][0]["before"]
    assert before == {"tests": ["t0"]}
    proposed = plans.propose(layout, doc)
    assert proposed["status"] == "awaiting_approval"


# ------------------------------------------------------------------ the write scope a plan can hand a delivery

def _create_then_patch_scope(value, plan_id):
    """One document that creates a task and then patches the scope it was created without — the sequence a
    create-time-only root check cannot see, since the task's `owned_paths` is still the model's own `[]` default
    when the patch is checked."""
    return {"plan_schema": 1, "id": plan_id, "subject": {"task": "T1"}, "reason": "repair this task",
            "expected_rev": {"T1": 1},
            "operations": [{"op": "create_task", "task": {"id": "T2", "title": "T2", "objective": "o",
                                                           "owner_role": "engineer",
                                                           "cost_category": "deterministic", "artifacts": ["x"]}},
                           {"op": "patch_contract", "task": "T2", "fields": {"owned_paths": [value]}},
                           {"op": "resume", "task": "T1", "as": "ready"}]}


def test_no_sequence_of_operations_gives_a_plan_created_task_a_scope_above_the_root(layout):
    """What the patch-time root check is *for*: `gate.owned_for` is the write scope a dispatched delivery is
    given, so the guarantee is not only that the document is refused but that no task in the store can hand that
    function a path outside the project root. Both halves run here: the out-of-root document is refused and
    applies nothing, and its in-root twin applies and really does reach `owned_for` — without that second half
    the assertion over the store would pass on an empty store and prove nothing."""
    from tests.conftest import make_task
    from supervisor import gate
    from supervisor._vendor.contract import contained
    make_task(layout, "T1", status="BLOCKED")

    refused = plans.propose(layout, _create_then_patch_scope("../sibling", "T1.d1"))
    assert refused["status"] == "refused"
    assert [r["code"] for r in refused["refusals"]] == ["RF-02"]
    assert plans.apply(layout, "T1.d1")["status"] == "refused"          # terminal: never half-applied
    assert not (layout.tasks / "T2.yaml").exists(), "the plan created the task it was refused for"
    for task in tasks_mod.load_all(layout).values():
        for owned in gate.owned_for(task, "claude_cli", "delivery"):
            assert contained(owned, [layout.root], layout.root), (task.id, owned)

    # The same document, one character of its scope different: it applies, and the scope it applied is what a
    # delivery on that task would own.
    good = plans.propose(layout, _create_then_patch_scope("inside/dir", "T1.d2"))
    assert good["status"] == "awaiting_approval", good.get("refusals")
    assert plans.apply(layout, "T1.d2")["status"] == "applied"
    created = tasks_mod.load(layout, "T2")
    assert created.owned_paths == ["inside/dir"]
    assert gate.owned_for(created, "claude_cli", "delivery") == ["inside/dir"]
    assert contained("inside/dir", [layout.root], layout.root)
