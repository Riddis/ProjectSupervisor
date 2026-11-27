"""Review dispatch: `reviewer` on a task names a role, not a person. For every required role with no
live review bound to the task's current delivery digest, build a review packet on frozen inputs and dispatch to
that role's lane (cross-vendor by construction — code_review's primary adapter is codex_cli while the implementer
is claude_cli — with a same-vendor fallback, flagged, when the primary engine's capacity is out).

If the frozen digest moves before a dispatched review comes back (a new delivery arrived), the verdict is
discarded here (never recorded) and `pending()` queues a fresh review against the new digest on the next
iteration — nothing special to undo, tasks.record_review()'s own digest check would refuse it anyway.
"""
from __future__ import annotations

from pathlib import Path

from . import gate, policy
from . import jobs as jobs_mod
from . import tasks as tasks_mod
from ._vendor.contract import CapacityDeferred, digest as digest_of
from .adapters import REGISTRY
from .models.task import ReviewVerdict, Task, TaskStatus

VENDOR_OF_ADAPTER = {"codex_cli": "codex", "claude_cli": "claude", "claude_api": "claude"}

# A reviewer must not be able to write the repository it is judging, and the digest check does not cover it: a write
# outside the delivered artifacts leaves the digest intact and the ACCEPT stands.
# The review lane therefore narrows the job itself, independently of the role's ordinary (writing) profile — several
# roles both build and review (chief_architect, senior_pm). Defaults: read the repository, write only this attempt's
# run dir, which is what the continuity protocol needs for HANDOFF.md. A codex lane has no per-path write mode, so it
# runs read-only and its handoff is prose in result.txt (_vendor/handoff.instructions, last line).
# Overridable per role as data: routing.yaml roles.<role>.review: {tools: ..., sandbox: ..., write_scope: ...}.
REVIEW_LANE = {"tools": "reviewer", "sandbox": "read-only", "write_scope": "run_dir"}
LANE_KEYS = ("tools", "sandbox", "write_scope")


def _role_profile(layout, role: str) -> dict:
    from .adapters.claude_cli import role_profile
    return role_profile(layout, role)


def review_lane(layout, role: str) -> dict:
    """Confinement for this role's review job (routing.yaml roles.<role>.review over REVIEW_LANE)."""
    configured = (_role_profile(layout, role).get("review") or {})
    return {**REVIEW_LANE, **{k: v for k, v in configured.items() if k in LANE_KEYS}}


MAX_INVALIDATIONS = 2    # also the cap on BLOCKED interruptions per (task, role, digest) before the task is BLOCKED


def frozen(layout, paths) -> dict:
    """packets.frozen_inputs() that never raises: contract.manifest rejects links, and the same material yields the
    same sentinel at dispatch and at ingest, so the comparison still holds (such a delivery fails verification)."""
    from . import packets as packets_mod
    try:
        return packets_mod.frozen_inputs(layout, [str(p) for p in paths])
    except ValueError as exc:
        return {"_unhashable": {"error": str(exc)[:200]}}


def lane_for(layout, role: str, primary: str | None = None) -> tuple[str, dict, bool]:
    """(adapter_name, {model/effort overrides}, same_vendor_flag) for this role's lane. `primary`, when given,
    is the lane already resolved for this job (scheduler.adapter_name: job.adapter, a cost_lanes override, or the
    role's own roles.<role>.adapter) and is asked about instead of re-deriving the role's configured adapter - the
    same rule covers a role's OWN tasks, not only a review of another role's delivery. Falls back to
    the role's configured same-vendor lane on a capacity deferral (which a failed login now also raises,
    capacity.mark_login_failed); propagates CapacityDeferred if there is none."""
    from . import capacity
    prof = _role_profile(layout, role)
    adapter_name = prof.get("adapter", "claude_cli") if primary is None else primary
    engine = getattr(REGISTRY.get(adapter_name), "engine", None) if adapter_name in REGISTRY else None
    if engine:
        try:
            capacity.require(layout, engine)
        except CapacityDeferred:
            fb = prof.get("fallback")
            if not fb:
                raise
            return fb["adapter"], {k: v for k, v in fb.items() if k in ("model", "effort")}, fb.get("flag") == "same_vendor"
    return adapter_name, {}, False


def fallback_overrides(rec: dict) -> dict:
    """What a continuation of `rec` (the attempt being requeued, repaired or rebuilt) must carry forward: the
    fallback's own `model`/`effort`, already resolved into the record's own `spec` by the adapter's `prepare()`
    - not re-derived, since the role's fallback block could change under routing.yaml before the
    continuation dispatches and a continuation must replay what THIS attempt actually ran on, not whatever the
    config says now. The predicate is 'this attempt ran on a fallback lane', not the `same_vendor` flag's own
    truth value: `dispatch_delivery()`/`review.dispatch()`/`_lane_login_failed()`'s reroute write `same_vendor`
    (True or False, the flag's actual value) into the record only when they actually dispatched on a fallback -
    never on an ordinary attempt - so its mere PRESENCE on `rec`, not its truthiness, is what tells a flag-less
    fallback continuation (`same_vendor: False`, still a fallback) apart from an ordinary one (`same_vendor`
    absent, no fallback at all) (release review 2.2.0 F2). Empty when the key is absent, so an ordinary
    attempt's continuation is unchanged."""
    if "same_vendor" not in rec:
        return {}
    spec = rec.get("spec") or {}
    return {k: spec[k] for k in ("model", "effort") if k in spec}


def _review_task_view(layout, task: Task, role: str, adapter_name: str, brief: str, overrides: dict) -> Task:
    doc = task.model_dump(mode="json")
    doc["owner_role"] = role
    doc["job"] = {"adapter": adapter_name, "role": role, "prompt": brief, "result_kind": "review",
                  **review_lane(layout, role), **overrides}
    return Task.model_validate(doc)


def pending(layout, tasks: dict[str, Task] | None = None) -> list[tuple[Task, str]]:
    """(task, role) pairs needing a fresh review dispatch: WAITING_FOR_REVIEW, no live review for the current
    digest, no review job already in flight for this task+role."""
    tasks = tasks or tasks_mod.load_all(layout)
    in_flight = {(r["task_id"], r.get("review_role")) for r in jobs_mod.open_records(layout)
                if (r.get("spec") or {}).get("kind") == "review"}
    out = []
    for t in tasks.values():
        if t.status != TaskStatus.WAITING_FOR_REVIEW or not t.delivery.digest:
            continue
        live = {r.role for r in t.delivery.reviews if r.digest == t.delivery.digest and not r.superseded}
        for role in t.reviewer:
            if role in live or (t.id, role) in in_flight:
                continue
            if gate.role_inactive(layout, role):
                _skip_once(layout, t, role)
                continue
            out.append((t, role))
    return out


_skips_logged: set[tuple[str, str]] = set()


def _skip_once(layout, task: Task, role: str) -> None:
    """A review that cannot be dispatched because its reviewer role is `active: false`: logged once per process (the
    condition persists until the owner edits routing.yaml; the task waits in WAITING_FOR_REVIEW)."""
    key = (task.id, role)
    if key in _skips_logged:
        return
    _skips_logged.add(key)
    tasks_mod.log(layout, "review_skip", "loop", task=task.id, role=role, reason=gate.inactive_reason(role))


_deferred_logged: dict[tuple[str, str], str] = {}


def _defer_once(layout, task: Task, role: str, reason: str) -> None:
    """A review that cannot be dispatched because its lane's capacity is out: logged once per (task, role), and
    again only once the reason itself changes — the same shape `loop.launch`'s `launch_held` already uses for a
    held job record (compare against what was last logged, not a bare "ever logged" flag), so a capacity hold
    that turns into a different hold is still reported, not swallowed by the first dedupe. Without this, every
    turn the lane stayed out logged the identical line again (this function's whole reason to exist)."""
    key = (task.id, role)
    if _deferred_logged.get(key) == reason:
        return
    _deferred_logged[key] = reason
    tasks_mod.log(layout, "review_deferred", "loop", task=task.id, role=role, reason=reason)


def _clear_deferred(task: Task, role: str) -> None:
    """Forget this (task, role)'s last-logged capacity reason once a dispatch actually resolves a lane for it:
    without this, a hold episode that comes later in the same process — a second review attempt for the same
    task and role, even with the identical reason text as the first hold — would silently never be logged
    again, since `_defer_once` only compares against what it last logged, never against "has this lane
    recovered since". Cheap and safe to call on every successful resolution; a (task, role) never deferred
    simply is not in the dict."""
    _deferred_logged.pop((task.id, role), None)


def _delivery_for_digest(layout, task_id: str, digest: str | None) -> tuple[int | None, str | None]:
    """(attempt, delivery job id) for the digest under review: the most recently dispatched verify job whose
    `verify_digest` matches names its own `verify_delivery` and carries the same `attempt` — the same join
    §8.2's migration uses to place a review, read live instead of from history. `None, None` when no verify
    job has ever recorded this digest (a task that declares no test commands is verified without one, §4.1 of
    the attempt-identity design — in that case the review simply carries no attempt/parent of its own)."""
    if not digest:
        return None, None
    verifies = [r for r in jobs_mod.for_task(layout, task_id)
               if jobs_mod.kind_of(r) == "verify" and r.get("verify_digest") == digest]
    if not verifies:
        return None, None
    v = verifies[-1]          # for_task is oldest-first; the latest verify of this digest is the one still live
    return v.get("attempt"), v.get("verify_delivery")


def dispatch(supervisor, task: Task, role: str) -> dict | None:
    """Dispatch one review attempt, or None if the lane's capacity is out and there is no fallback (token-free
    wait, exactly like a primary dispatch deferral — nothing is consumed). Logged once per (task, role), and
    again only if the reason changes (`_defer_once`), so the reason shows on the Overview's event list once,
    not on every turn the lane stays out, instead of a dispatch that silently never happened (R-06/R-17)."""
    layout = supervisor.layout
    from . import packets as packets_mod
    prof = _role_profile(layout, role)
    try:
        adapter_name, overrides, same_vendor = lane_for(layout, role)
    except CapacityDeferred as exc:
        _defer_once(layout, task, role, str(exc)[:200])
        return None
    _clear_deferred(task, role)       # this lane just resolved; the next hold, if any, is a new episode
    # A fallback actually ran only when the resolved lane differs from the role's own primary, or it carried
    # overrides of its own (the "unattended switch" case, no `engine` at all, can only ever match the primary
    # and so never reaches here with overrides set) - the ordinary, non-fallback dispatch must never carry a
    # `same_vendor` key at all, or `fallback_overrides()` could no longer tell an ordinary continuation apart
    # from a flag-less fallback one by the key's presence (release review 2.2.0 F2).
    fell_back = bool(overrides) or adapter_name != prof.get("adapter", "claude_cli")
    digest = task.delivery.digest
    artifacts = task.paths or task.artifacts
    # Computed once: review_brief() needs it for the packet text, this function needs the same result again for
    # the dispatch extra (prior_round/digest_diff, below) — a frozen manifest, a text snapshot and a unified diff
    # built twice per dispatch would be wasted work on every review, not only one with a prior round to show.
    prior_ctx = packets_mod.prior_round_context(layout, task, digest, artifacts)
    try:
        brief = packets_mod.review_brief(layout, task, digest, artifacts, role, ctx=prior_ctx)
    except policy.PolicyViolation as exc:
        # This task's own refusal, not the loop's: caught at the dispatch boundary so it never raises out of
        # dispatch_reviews()'s own loop over every (task, role) pair, which must keep dispatching every other
        # task's review this turn regardless of this one.
        from . import escalation as escalation_mod
        escalation_mod.refuse_packet(supervisor, task, "review packet", exc)
        return None
    review_task = _review_task_view(layout, task, role, adapter_name, brief, overrides)
    note = f"review:{role}" + (" (same-vendor fallback)" if fell_back and same_vendor else "")
    # The frozen manifest, not just the digest: the digest only moves when a new delivery is recorded, so without the
    # content hashes an artifact edited under the reviewer would still collect an ACCEPT for bytes that are gone
    #. loop.dispatch writes it next to the run as frozen_inputs.json for the audit.
    # review_text_snapshot (R-15) rides the same durable record: a capped text copy of these
    # artifacts, so the NEXT round's review_brief() can diff against this one without ever reading a run directory.
    extra = {"review_role": role, "review_digest": digest, "review_frozen": frozen(layout, artifacts),
            "review_text_snapshot": packets_mod.text_snapshot(layout, artifacts)}
    if fell_back:
        extra["same_vendor"] = same_vendor
    if prior_ctx["rounds"]:
        # Written beside this review's own run (loop.dispatch) for audit — never read back from there: every
        # input that built them already came from the store (prior_round_context's own docstring).
        extra["prior_round"] = {"task_id": task.id, "digest": digest, "rounds": prior_ctx["rounds"],
                                "claim": prior_ctx["claim"], "responses": prior_ctx["responses"],
                                "change_list": prior_ctx["change_list"]}
        if prior_ctx["diff_text"]:
            extra["digest_diff"] = prior_ctx["diff_text"]
    prior_round = any(jobs_mod.kind_of(r) == "review" and r.get("review_role") == role and r.get("review_digest") == digest
                      for r in jobs_mod.for_task(layout, task.id))
    attempt, delivery_id = _delivery_for_digest(layout, task.id, digest)
    if attempt is None:
        # No tracked verify job for this digest (a task with no declared test commands, §4.1 of the
        # attempt-identity design): the review still belongs to the task's current attempt, it is only the
        # exact delivery job id that cannot be named this way — never task-scoped (§2.5 is diagnosis-only).
        attempt = tasks_mod.current_attempt(layout, task.id)
    return supervisor.dispatch(review_task, adapter_name, note=note, kind="review", extra=extra,
                               cause="rereview" if prior_round else None, attempt=attempt, parent=delivery_id)


def rebuild(layout, rec: dict) -> Task | None:
    """Reconstruct the review-dispatch task view for a continuation (capacity/handoff requeue mid-review). None
    when the inputs moved on in the meantime — the caller drops the continuation and `pending()` queues a fresh
    review against the new digest instead."""
    from . import packets as packets_mod
    task = tasks_mod.load(layout, rec["task_id"])
    role, digest = rec.get("review_role"), rec.get("review_digest")
    if not role or task.delivery.digest != digest:
        return None
    adapter_name = (rec.get("spec") or {}).get("adapter", "codex_cli")
    artifacts = task.paths or task.artifacts
    brief = packets_mod.review_brief(layout, task, digest, artifacts, role)
    return _review_task_view(layout, task, role, adapter_name, brief, fallback_overrides(rec))


def ingest(supervisor, rec: dict, result) -> None:
    """Turn a finished review job into a ReviewRecord (or discard it if its frozen inputs are stale), then let
    tasks.advance() decide the task's next status. A REVISE/REJECT verdict hands off to escalation once every
    required role has reported for this digest. BLOCKED is an interruption, not a verdict on the work: it is
    re-dispatched (budgeted), never recorded as a ReviewRecord; the task is left for the owner only once the
    budget is exhausted."""
    from . import escalation as escalation_mod
    layout = supervisor.layout
    task_id = rec["task_id"]
    role, digest = rec.get("review_role"), rec.get("review_digest")
    task = tasks_mod.load(layout, task_id)
    if not role or task.delivery.digest != digest:
        tasks_mod.log(layout, "review_invalidated", "loop", task=task_id, role=role, digest=digest)
        return
    stale = rec.get("review_frozen")
    if stale and "_unhashable" not in stale:
        # Two independent drift checks, because a redispatch after the first one freezes whatever bytes are on
        # disk *right now* as the new baseline — comparing only against that baseline can never see bytes that
        # had already drifted before THIS dispatch even started. Comparing the
        # dispatch-time baseline's own digest against the delivery digest catches that case; comparing the
        # baseline against a fresh re-hash catches drift during this review's own flight (the original check).
        baseline_mismatch = digest_of(stale) != digest
        drifted_in_flight = frozen(layout, list(stale)) != stale
        if baseline_mismatch or drifted_in_flight:
            # the artifacts themselves changed without a new delivery to move the digest: the verdict covers bytes
            # that are no longer the delivered ones, so it is discarded and pending() queues a fresh review — at
            # most MAX_INVALIDATIONS times per digest; after that the task is BLOCKED for the owner.
            changed = [p for p in stale if frozen(layout, [p]).get(p) != stale.get(p)] if drifted_in_flight else list(stale)
            n = sum(1 for r in jobs_mod.for_task(layout, task_id)
                    if (r.get("spec") or {}).get("kind") == "review" and r.get("review_digest") == digest
                    and r.get("phase") == "DONE" and r.get("invalidated"))
            jobs_mod.set_phase(layout, rec["attempt_id"], rec["phase"], invalidated=True)
            reason = "frozen inputs changed" if drifted_in_flight else "frozen inputs never matched the delivery digest"
            tasks_mod.log(layout, "review_invalidated", "loop", task=task_id, role=role, digest=digest,
                          reason=reason, changed=changed[:10], count=n + 1)
            if n + 1 >= MAX_INVALIDATIONS:
                tasks_mod.set_status(layout, task_id, TaskStatus.BLOCKED, actor="loop",
                                     note=f"review of digest {digest[:12]} invalidated {n + 1}x (inputs keep changing: {changed[:5]}); owner decision needed")
            return
    obj = result.raw or {}
    verdict = obj.get("verdict")
    if result.status == "FAILED" or not verdict:
        # A reviewer that crashed, timed out or returned no verdict: pending() would re-dispatch the same role next
        # iteration forever. Budget it like an interruption: the same `phase == "DONE"` guard as below
        # keeps this attempt out of its own count; at the cap the task is BLOCKED and an issue carries the evidence.
        n = sum(1 for r in jobs_mod.for_task(layout, task_id)
                if (r.get("spec") or {}).get("kind") == "review" and r.get("review_role") == role
                and r.get("review_digest") == digest and r.get("phase") == "DONE" and r.get("failed_review"))
        jobs_mod.set_phase(layout, rec["attempt_id"], rec["phase"], failed_review=True)
        tasks_mod.log(layout, "review_attempt_failed", "loop", task=task_id, role=role, error=result.error, count=n + 1)
        if n + 1 >= MAX_INVALIDATIONS:
            detail = f"review of digest {digest[:12]} by {role} failed {n + 1}x without a verdict (last: {result.error or 'no verdict'})"
            tasks_mod.set_status(layout, task_id, TaskStatus.BLOCKED, actor="loop", note=detail + "; owner decision needed")
            sig = escalation_mod.signature(f"review_failure:{role}:{digest}")
            if escalation_mod.find_issue(layout, task_id, sig) is None:
                escalation_mod.open_issue(layout, title=f"{task_id}: {role} review keeps failing", severity="high",
                                          owner_role=task.owner_role, detail=detail, resolution_task=task_id, signature=sig)
        return
    if verdict == "BLOCKED":
        # An interruption, not a verdict on the work (continuity protocol: a read-only reviewer that gets cut off
        # returns BLOCKED). Recording it as a ReviewRecord would be a one-way door: pending() never re-dispatches a
        # role with a live review for the digest, so the required verdict could never be obtained again by
        # automation. Re-dispatch instead, budgeted the same way as an
        # invalidation; only BLOCK the task for the owner once the cap is reached.
        # `phase == "DONE"` (same guard the invalidation branch above already uses) excludes the current attempt
        # from its own count: loop.ingest() only marks this attempt DONE *after* this function returns, so a crash
        # replayed before that point would otherwise find its own already-persisted blocked_review=True flag and
        # count itself twice — one real interruption charging the budget as two.
        n = sum(1 for r in jobs_mod.for_task(layout, task_id)
                if (r.get("spec") or {}).get("kind") == "review" and r.get("review_role") == role
                and r.get("review_digest") == digest and r.get("phase") == "DONE" and r.get("blocked_review"))
        jobs_mod.set_phase(layout, rec["attempt_id"], rec["phase"], blocked_review=True)
        tasks_mod.log(layout, "review_interrupted", "loop", task=task_id, role=role, digest=digest,
                      summary=str(obj.get("summary") or "")[:300], count=n + 1)
        if n + 1 >= MAX_INVALIDATIONS:
            tasks_mod.set_status(layout, task_id, TaskStatus.BLOCKED, actor="loop",
                                 note=f"review of digest {digest[:12]} by {role} interrupted {n + 1}x; owner decision needed")
        return
    adapter_name = (rec.get("spec") or {}).get("adapter")
    vendor = VENDOR_OF_ADAPTER.get(adapter_name, adapter_name)
    run_dir = (rec.get("spec") or {}).get("run_dir")
    # The report is the review object this verdict came from, frozen and hashed here — not whatever result.json
    # holds by now (an external writer could have replaced it since the job ended).
    report, report_hash = tasks_mod.review_snapshot(layout, run_dir, obj) if run_dir else (None, None)
    try:
        tasks_mod.record_review(layout, task_id, digest, role, verdict, vendor=vendor, report=report, actor="loop",
                                report_sha256=report_hash, findings=[f for f in obj.get("findings") or [] if isinstance(f, dict)])
    except tasks_mod.TaskError:
        # the digest moved on in the instant between our check above and the lock-protected write: discard, same
        # as the ordinary invalidation path above.
        tasks_mod.log(layout, "review_invalidated", "loop", task=task_id, role=role, digest=digest)
        return
    task = tasks_mod.advance(layout, task_id, actor="advance")
    # Escalate once per digest, after every required role has reported — never gated on the verdict that happens to
    # land last. A round whose last-landing verdict is ACCEPT (while an earlier required role already said REVISE)
    # used to return here before the round-completion check below ever ran, dropping the revision silently: no
    # record_failure, no revision brief, no issue, no task note, and nothing left WAITING_FOR_REVIEW for pending()
    # to re-dispatch. Two reviewers each failing the same digest used to call
    # record_failure independently too: the first dispatched a revision, and the second's call still charged a
    # signature and a budget slot before dispatch_revision's one-open-attempt guard refused to spend it, silently
    # dropping that reviewer's findings and starving the senior-model revision the budget was supposed to buy
    #.
    live = {r.role: r for r in task.delivery.reviews if r.digest == digest and not r.superseded}
    if not all(required in live for required in task.reviewer):
        tasks_mod.log(layout, "review_round_pending", "loop", task=task_id, role=role, verdict=verdict,
                      awaiting=[r for r in task.reviewer if r not in live])
        return
    bad = [r for r in live.values() if r.verdict in (ReviewVerdict.REVISE, ReviewVerdict.REJECT)]
    if not bad:
        return                                             # the round completed clean; advance() already applied it
    combined = "\n\n".join(f"{r.role} ({r.verdict.value}):\n{_findings_block(layout, r)}" for r in bad)
    # R-14, trigger 4: a REJECT is a verdict on the approach, not a list of repairs — it escalates at once,
    # regardless of how much of the review budget remains.
    rejected = any(r.verdict == ReviewVerdict.REJECT for r in bad)
    escalation_mod.record_failure(supervisor, task_id, "review", combined, event=rec["attempt_id"], immediate=rejected)


UNAVAILABLE = {"none": "no review report was recorded",
               "unverified": "the review report was recorded without a hash (before 1.10.0), so it is not quoted",
               "changed": "the review report changed (or became a link) after it was recorded, so it is not quoted"}


def _flatten(text) -> str:
    """Free text (a finding's `message`/`evidence`) collapsed to one physical line: cap_detail's mandatory test
    reads the first character of a *line*, so a message or evidence string that itself contains a newline would
    otherwise split one finding into several lines, of which only the first carries the `BLOCKING`/`advisory`
    marker — the rest droppable, a blocking finding cut mid-way. The same collapse also stops the inverse: an
    advisory finding whose free text happens to contain a line starting with `BLOCKING` can no longer be read as
    a marker of its own."""
    return " ".join(str(text or "").split())


def _findings_block(layout, review) -> str:
    """Findings (or the summary) of a recorded review's own report, verbatim and verified (tasks.review_report) —
    reused so a revision brief quotes every required reviewer's evidence, not just the one that happened to complete
    the round. A report that cannot be verified is never quoted: the brief says the rationale is unavailable.

    One finding per line, each prefixed `BLOCKING` or `advisory` (`packets.cap_detail` reads the former as
    never to be cut) with `message`/`evidence` flattened to that one line (`_flatten`), ending with the report's
    own path on its own `report: ...` line — the other thing a capped brief must always keep, so a brief that
    had to drop an advisory finding still says where the whole round's findings are recorded. The caller joins
    one of these per reviewer behind a role header on ITS OWN line, never on the same line as this block's first
    finding — otherwise that finding's line would start with the role, not the marker, and read as droppable."""
    obj, state = tasks_mod.review_report(layout, review)
    if obj is None:
        return f"verdict {review.verdict.value}; rationale unavailable: {UNAVAILABLE.get(state, state)}"
    # The id (R-15): carried here too, not only in a later round's own packet, so the next delivery can name a
    # specific finding in its own optional findings_response instead of only one undifferentiated paragraph.
    findings = [f for f in obj.get("findings") or [] if isinstance(f, dict)]
    if not findings:
        return str(obj.get("summary") or "") or f"verdict {review.verdict.value} (the report gives no text)"
    lines = [f"{'BLOCKING' if f.get('blocking') else 'advisory'} [{f.get('category')}] {f.get('id', '')}: "
            f"{_flatten(f.get('message'))} ({_flatten(f.get('evidence'))})" for f in findings]
    if review.report:
        lines.append(f"report: {review.report}")
    return "\n".join(lines)


def _salvage_sort_key(r: dict) -> tuple:
    """Newest first: `jobs.sort_key`'s own `(attempt, kind order, seq)` fields, no id-suffix fallback (§6) —
    the same rule every reader of this step shares, not a second one of its own. `seq` alone cannot order
    these records: it is only the ordinal of a kind inside one attempt, so two attempts'
    review jobs for the same role and digest (a revision that re-delivers a byte-identical answer keeps the
    digest) can both carry `seq == 1`, and only the `attempt` field tells them apart."""
    return jobs_mod.sort_key(r)


def salvage(supervisor, task: Task, role: str) -> bool:
    """Before paying for a fresh review: a finished review attempt for this digest and role whose answer was thrown
    away as unreadable (no result.json) may parse now that the contract accepts category near-misses (a reviewer
    that wrote "acceptance" for "requirement" lost a whole REVISE verdict that way). The newest readable answer is
    ingested exactly as if it had parsed the first time; True when one was."""
    import json as _json
    from ._vendor.contract import atomic_json, structured_result
    from .adapters.base import Result
    from .adapters.claude_cli import classify_status
    layout = supervisor.layout
    digest = task.delivery.digest
    recs = [r for r in jobs_mod.for_task(layout, task.id)
            if (r.get("spec") or {}).get("kind") == "review" and r.get("review_role") == role
            and r.get("review_digest") == digest and r.get("phase") in ("DONE", "FAILED") and not r.get("salvaged")]
    recs.sort(key=_salvage_sort_key, reverse=True)   # newest first
    for r in recs:
        run_dir = Path((r.get("spec") or {}).get("run_dir") or "")
        if not str(run_dir) or not run_dir.is_dir() or (run_dir / "result.json").exists():
            continue
        texts = []
        follow = run_dir / "followup_stdout.jsonl"
        if follow.exists():
            for line in reversed(follow.read_text(encoding="utf-8-sig", errors="replace").splitlines()):
                try:
                    e = _json.loads(line)
                except ValueError:
                    continue
                if e.get("type") == "result":
                    texts.append(e.get("result") or "")
                    break
        if (run_dir / "result.txt").exists():
            texts.append((run_dir / "result.txt").read_text(encoding="utf-8", errors="replace"))
        for text in texts:
            try:
                obj = structured_result(text, "review")
            except ValueError:
                continue
            atomic_json(run_dir / "result.json", obj)
            rec = jobs_mod.set_phase(layout, r["attempt_id"], r["phase"], salvaged=True)
            tasks_mod.log(layout, "review_salvaged", "loop", task=task.id, role=role, attempt=r["attempt_id"],
                          verdict=obj.get("verdict"))
            ingest(supervisor, rec, Result(status=classify_status(obj), raw=obj, notes=str(obj.get("summary") or "")))
            return True
    return False
