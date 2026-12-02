"""Command files: the UI/CLI never mutate state/ while the loop holds the lock; they drop
state/commands/<ulid>.json and the lock holder applies them, moving them to commands/applied/.

Exactly-once: handlers must be idempotent by command id (payload["_id"]) because a crash between the handler and the
applied-file write would re-run them; the applied-file check closes the second window (applied → unlink).

A file that is not readable JSON, or whose JSON is not an object, is not a handler failure: it is rejected before
any handler runs, with its bytes moved to commands/quarantine/ and a failed outcome in applied/, and every command
queued behind it in the same turn still applies."""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from . import gates as gates_mod
from . import inbox as inbox_mod
from . import jobs as jobs_mod
from . import owner_tasks as owner_tasks_mod
from . import tasks as tasks_mod
from ._vendor.contract import atomic_json
from .locks import FileLock, LockHeld
from .paths import Layout
from .store import now_iso


def new_id() -> str:
    return f"{int(time.time() * 1000):013d}-{uuid.uuid4().hex[:8]}"


def _submitted_by(actor: str, job_id: str | None) -> dict:
    """Who to notify about this command's outcome: the job attempt that queued it (explicit `job_id` only —
    never inferred from the calling process's own environment, which a job's `SUPERVISOR_ATTEMPT` can leak into
    unrelated work), else the interactive actor that submitted it. A job's result is not ingested as complete
    while one of its own commands is still unresolved (supervisor.loop.ingest); an interactive submission is simply
    reported back to whoever is watching the page. Every CLI verb that can queue a command reads
    `SUPERVISOR_ATTEMPT` once, at the CLI boundary (`cli._job_id()`), and passes it on, deliberately, as `job_id`
 — not only `supervisor cmd`, the one verb a process job's own argv invokes.

    Three escapes stay interactive even with `SUPERVISOR_ATTEMPT` set in the shell: running the CLI with the
    variable blanked or unset (`SUPERVISOR_ATTEMPT=`); the Control Center's own `act()`, which never reads it;
    and calling this module, or the plugin API's `submit_command()`, directly with no `job_id`."""
    return {"kind": "job", "id": job_id} if job_id else {"kind": "interactive", "actor": actor}


def submit(layout: Layout, kind: str, payload: dict, actor: str = "cli", command_id: str | None = None,
          job_id: str | None = None) -> Path:
    """Queue a command. `command_id` (default: a new id) names the command file and becomes `payload["_id"]`: a
    caller that resubmits with the same id gets the command applied once, because apply_all() skips a pending file
    whose applied record already exists. `job_id` names the job attempt this command is part of (default: `None`,
    tagging the command interactive) — this library reads no environment variable itself; the CLI is what
    reads `SUPERVISOR_ATTEMPT` and passes it in, at its own boundary — see `_submitted_by`."""
    layout.commands.mkdir(parents=True, exist_ok=True)
    cid = command_id or new_id()
    p = layout.commands / f"{cid}.json"
    atomic_json(p, {"id": cid, "kind": kind, "payload": payload, "actor": actor, "submitted": now_iso(),
                    "submitted_by": _submitted_by(actor, job_id)})
    # One line per queued file, before it is ever applied: the only durable record that this pending file arrived
    # through this module rather than being dropped straight into state/commands/ by whatever else can write a
    # file there (the three-surface watch, supervisor.verify's own authority_surface_violations, reads this).
    tasks_mod.log(layout, "command_queued", actor, kind=kind, id=cid)
    try:
        layout.wake.parent.mkdir(parents=True, exist_ok=True)
        layout.wake.write_text(now_iso(), encoding="utf-8")
    except OSError:
        pass
    return p


def _read_json(p: Path) -> dict | None:
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError):
        return None


def for_job(layout: Layout, job_id: str) -> list[dict]:
    """Every command job `job_id` submitted, pending or applied, oldest first: a pending entry carries
    `pending: True`; an applied one carries `ok` and, on failure, `error`."""
    out = []
    for p in sorted(layout.commands.glob("*.json")):
        cmd = _read_json(p)
        if cmd and (cmd.get("submitted_by") or {}).get("id") == job_id:
            out.append({**cmd, "pending": True})
    if layout.commands_applied.exists():
        for p in sorted(layout.commands_applied.glob("*.json")):
            cmd = _read_json(p)
            if cmd and (cmd.get("submitted_by") or {}).get("id") == job_id:
                out.append(cmd)
    return out


def outcome_for_job(layout: Layout, job_id: str) -> str | dict | None:
    """`None` when `job_id` queued no command; `"pending"` while any of them has not been applied yet; the first
    failed one's applied record (`ok: False`, with `kind`/`error`) once any has failed; `"ok"` when every one of
    them applied cleanly. A job's result must not be treated as complete on `"pending"`, and must be failed with
    the named command's error on anything but `None`/`"ok"`."""
    cmds = for_job(layout, job_id)
    if not cmds:
        return None
    if any(c.get("pending") for c in cmds):
        return "pending"
    failed = [c for c in cmds if not c.get("ok", True)]
    return failed[0] if failed else "ok"


HANDLERS = {}


def handler(kind):
    def deco(fn):
        HANDLERS[kind] = fn
        return fn
    return deco


@handler("task.set_status")
def _set_status(layout, payload, actor):
    t = tasks_mod.set_status(layout, payload["task_id"], payload["status"], actor=actor, note=payload.get("note", ""),
                             force=bool(payload.get("force")))
    return {"status": t.status.value}


@handler("task.hold")
def _hold(layout, payload, actor):
    t = tasks_mod.hold(layout, payload["task_id"], actor, payload.get("note", ""))
    return {"status": t.status.value}


@handler("task.set_priority")
def _set_priority(layout, payload, actor):
    tasks_mod.set_priority(layout, payload["task_id"], int(payload["priority"]), actor)
    return {}


@handler("task.note")
def _note(layout, payload, actor):
    cid = payload.get("_id")
    want_guidance = bool(payload.get("guidance"))
    t = tasks_mod.load(layout, payload["task_id"])
    extra = t.model_extra or {}
    noted = bool(cid) and any(n.get("command_id") == cid for n in extra.get("notes", []))
    guided = bool(cid) and any(g.get("item") == f"note:{cid}" for g in (extra.get("guidance") or []) if isinstance(g, dict))
    if noted and (guided or not want_guidance):
        return {"skipped": "already applied"}
    # note + guidance in one idempotent update: a replay after an interruption completes what is missing
    tasks_mod.add_note(layout, payload["task_id"], payload["note"], actor, command_id=cid, guidance=want_guidance)
    return {"repaired": "guidance"} if noted else {}


@handler("task.approve")
def _approve(layout, payload, actor):
    """Idempotent by command id, and a replay always finishes the transition: a crash between the durable
    approval write and advance() must not strand the task WAITING_FOR_HUMAN forever with evidence that already
    says it is done — deduping the record is not enough on its own, so advance() runs whether or not this call
    wrote anything.

    The identity rule: an approval is the owner's signature on a delivery, so `actor` must be an owner identity
    (`gates.ack`'s own reason, generalised). Refused before anything is written -- the task stays
    WAITING_FOR_HUMAN, and this command's own failure, recorded by the caller, names the actor that was refused."""
    if not gates_mod.is_owner_actor(actor):
        raise tasks_mod.TaskError(f"{payload['task_id']}: the identity rule refuses task.approve from actor "
                                  f"{actor!r}, which is not an owner; the owner approves from the approval item, "
                                  f"or with --actor owner")
    cid = payload.get("_id")
    t = tasks_mod.load(layout, payload["task_id"])
    already = bool(cid) and any(a.command_id == cid for a in t.delivery.approvals)
    if not already:
        digest = payload["digest"]
        if t.delivery.digest != digest:
            raise tasks_mod.TaskError(f"{payload['task_id']}: the delivery changed since this approval was shown "
                                      f"(shown {digest[:12]}, now {(t.delivery.digest or 'none')[:12]}); reload and review it again")
        tasks_mod.record_approval(layout, payload["task_id"], digest, payload.get("response", "ACCEPT"), actor,
                                  payload.get("note", ""), command_id=cid, route="interactive")
    t = tasks_mod.advance(layout, payload["task_id"])
    return ({"skipped": "already applied"} if already else {}) | {"status": t.status.value}


@handler("plan.apply")
def _plan_apply(layout, payload, actor):
    """The one queued route onto `plans.apply` (ruling 3d of the project's own authority record, restated in
    neutral terms): applying a plan is the owner's approval of what it will do, the same signature `task.approve`
    is for a delivery, so `actor` must be an owner identity. Applied here, inside `apply_all`'s own call --
    under the loop's lock when the loop is running it, under `submit_or_apply`'s own direct-apply lock otherwise
    -- which is what makes this the one applier a project's tooling reaches: the in-process `plans.apply` stays
    callable directly for the loop's own sweep and for tests, but the CLI and every other caller outside this
    module now queue, never call it unsynchronised."""
    from . import plans as plans_mod
    if not gates_mod.is_owner_actor(actor):
        raise plans_mod.PlanError(f"the identity rule refuses plan.apply from actor {actor!r}, which is not an "
                                  f"owner; the owner applies a plan from its own apply_plan choice, or with "
                                  f"--actor owner")
    doc = plans_mod.apply(layout, payload["plan_id"])
    return {"status": doc.get("status"), "done": sorted(doc.get("done") or [])}


@handler("inbox.answer")
def _inbox_answer(layout, payload, actor):
    cid = payload.get("_id")
    item = inbox_mod.answer(layout, payload["item_id"], payload.get("response", ""), payload.get("note", ""), actor,
                            command_id=cid, digest=payload.get("digest"), choice=payload.get("choice"),
                            choices_digest=payload.get("choices_digest"))
    out = {"status": item.get("status")}
    try:
        t = tasks_mod.load(layout, item["task_id"]) if item.get("task_id") else None
    except tasks_mod.TaskError:
        t = None
    if t is not None:
        out["task_status"] = t.status.value
    if item.get("choice_applied") is not None:
        # Surfaced so a choice that failed to apply is visible in the command result, not only on the item's own
        # record — the Control Center flash (ui/deps.act) and the CLI both read this field.
        out["choice_applied"] = item["choice_applied"]
    return out


@handler("inbox.snooze")
def _inbox_snooze(layout, payload, actor):
    item = inbox_mod.snooze(layout, payload["item_id"], actor, payload.get("note", ""))
    return {"status": item.get("status")}


@handler("inbox.reopen")
def _inbox_reopen(layout, payload, actor):
    item = inbox_mod.reopen(layout, payload["item_id"], actor)
    return {"status": item.get("status")}


@handler("task.create")
def _create(layout, payload, actor):
    """Add a task that is not in the seed (probes, owner-added work, Control Center conversions)."""
    return tasks_mod.create(layout, dict(payload["task"]), actor)


@handler("task.patch")
def _task_patch(layout, payload, actor):
    """Change named contract fields of one existing task (add/remove a dependency, retitle, ...) without resending
    the whole contract."""
    return tasks_mod.patch_task(layout, payload["task_id"], payload.get("fields") or {}, actor)


def seed_path(layout, seed: str | None) -> Path:
    """The seed file a `task.import` names, resolved against the project root; ValueError unless it is a file
    inside the project."""
    from ._vendor.contract import contained
    path = (layout.root / str(seed or "state/tasks_seed.yaml")).resolve()
    if not contained(path, [layout.root], root=layout.root) or not path.is_file():
        raise ValueError(f"seed {seed!r} is not a file inside the project")
    return path


@handler("task.import")
def _task_import(layout, payload, actor):
    """`supervisor task import` through the queue, so a corrected seed reaches a live supervisor. Before 1.4.0 the
    CLI refused while state/.lock was held, and since every agent runs under the supervisor no agent could ever
    apply a contract fix it had made in the seed."""
    seed = seed_path(layout, payload.get("seed"))
    ids = [str(i) for i in (payload.get("update_contracts") or [])]
    r = tasks_mod.import_seed(layout, seed, ids, create=bool(payload.get("create", True)), actor=actor)
    return {k: r[k] for k in ("created", "updated", "ignored", "warnings") if k in r}


def apply_job(layout: Layout, task_id: str, job: dict, actor: str, cost_category: str | None = None) -> tuple:
    """One of the owner's own writers of a task's `job` block: `task.set_job` (the Control Center's re-route),
    never state/ directly. A diagnosis
    cannot change a task's job; a wrong process command reaches the owner as a
    question naming this command instead. `tasks._write_job` refuses `actor` here exactly as it does for a seed
    import or a patch — this always carries a literal `argv`, so nothing but the owner may reach it. Returns (the
    task, warnings) — an unknown key for an adapter with no declared schema is kept and warned, never refused
    (`tasks.job_schema_problems`). `cost_category` is a CONTRACT_FIELDS member (routing, read by `gate`/`scheduler`
    the same as any other contract field), so a real change here bumps `contract_rev`
    exactly as a patch would — `job` itself never does (it is outside CONTRACT_FIELDS by
    design, `tasks.py`'s own comment above `JUDGED_FIELDS`)."""
    def fn(doc):
        before = dict(doc)
        tasks_mod._write_job(layout, doc, job, actor)
        if cost_category:
            doc["cost_category"] = cost_category
        tasks_mod._bump_contract_rev(doc, before)
    t = tasks_mod._update(layout, task_id, fn)
    errors, warnings = tasks_mod.job_schema_problems(layout, t.job)
    if errors:
        raise tasks_mod.TaskError("; ".join(errors))
    tasks_mod.log(layout, "task_job_set", actor, task=task_id, job=job)
    return t, warnings


@handler("task.set_job")
def _set_job(layout, payload, actor):
    """Replace a task's `job` block (adapter/fn/params/model/...): how the Control Center re-routes a task."""
    t, warnings = apply_job(layout, payload["task_id"], payload["job"], actor, payload.get("cost_category"))
    out = {"status": t.status.value}
    if warnings:
        out["warnings"] = warnings
    return out


@handler("checkpoint.retry")
def _checkpoint_retry(layout, payload, actor):
    """Force one checkpoint attempt for a COMPLETE task right now, bypassing the retry bound: for a `failed`
    record that has already spent its automatic retries, once the owner has dealt with whatever git problem caused
    them. `checkpoint()` itself still decides refused/failed/committed/unchanged — this only gets it called again."""
    from . import checkpoint as checkpoint_mod
    t = tasks_mod.load(layout, payload["task_id"])
    if t.status.value != "COMPLETE" or not (t.delivery and t.delivery.digest):
        raise ValueError(f"{payload['task_id']}: not a completed delivery, nothing to checkpoint")
    return checkpoint_mod.checkpoint(layout, t)


@handler("issue.resolve")
def _issue_resolve(layout, payload, actor):
    """The only writer that closes an issue record: nothing else touches state/issues/ (escalation.open_issue and
    diagnosis's own annotation only ever open or annotate one, never resolve it)."""
    from . import escalation
    return escalation.resolve_issue(layout, payload["issue_id"], payload["resolution"],
                                    payload.get("resolving_task"), actor)


@handler("task.advance")
def _advance(layout, payload, actor):
    """Re-evaluate the completion rule for the current digest (e.g. after the owner unblocks a task)."""
    t = tasks_mod.advance(layout, payload["task_id"], actor=actor)
    return {"status": t.status.value}


@handler("task.deliver")
def _deliver(layout, payload, actor):
    cid = payload.get("_id")
    t = tasks_mod.load(layout, payload["task_id"])
    if cid and t.delivery and t.delivery.digest == payload["digest"]:
        return {"skipped": "already delivered", "status": t.status.value}
    t = tasks_mod.record_delivery(layout, payload["task_id"], payload["digest"], actor=actor, result=payload.get("result"),
                                  paths=payload.get("paths") or [], findings_response=payload.get("findings_response"),
                                  route="interactive")
    return {"status": t.status.value}


@handler("task.verify")
def _verify(layout, payload, actor):
    """Idempotent by digest+outcome, and a replay always finishes the transition (same shape as task.approve)."""
    t = tasks_mod.load(layout, payload["task_id"])
    v = t.delivery.verification if t.delivery else None
    already = bool(v and v.digest == payload["digest"] and v.ok == bool(payload.get("ok", True)))
    if not already:
        tasks_mod.record_verification(layout, payload["task_id"], payload["digest"], bool(payload.get("ok", True)),
                                      payload.get("report"), payload.get("detail", ""), actor=actor, route="interactive")
    t = tasks_mod.advance(layout, payload["task_id"])
    return ({"skipped": "already verified"} if already else {}) | {"status": t.status.value}


@handler("task.review")
def _review(layout, payload, actor):
    """Idempotent by digest+role+verdict, and a replay always finishes the transition (same shape as
    task.approve)."""
    t = tasks_mod.load(layout, payload["task_id"])
    already = bool(t.delivery and any(r.digest == payload["digest"] and r.role == payload["role"]
                                      and r.verdict.value == payload["verdict"] for r in t.delivery.reviews))
    if not already:
        # A payload that carries `report_sha256` (the CLI hashes at submission) keeps it, None included: a report
        # that could not be hashed when it was submitted is never authenticated by whatever the file holds when
        # this applies.
        provenance = {"report_sha256": payload["report_sha256"]} if "report_sha256" in payload else {}
        tasks_mod.record_review(layout, payload["task_id"], payload["digest"], payload["role"], payload["verdict"],
                                payload.get("vendor"), payload.get("report"), actor=actor, route="interactive",
                                **provenance)
    t = tasks_mod.advance(layout, payload["task_id"])
    return ({"skipped": "already reviewed"} if already else {}) | {"status": t.status.value}


@handler("gate.ack")
def _gate_ack(layout, payload, actor):
    gates_mod.ack(layout, payload["gate_id"], actor, payload.get("note", ""))
    return {}


@handler("gate.set")
def _gate_set(layout, payload, actor):
    gates_mod.set_status(layout, payload["gate_id"], payload["status"], payload.get("evidence", []), actor,
                         command_id=payload.get("_id"))
    return {}


@handler("capacity.reset")
def _capacity_reset(layout, payload, actor):
    from . import capacity
    cleared = capacity.owner_reset(layout, payload["engine"], payload.get("message", f"reset by {actor}"))
    return {"cleared": len(cleared)}


@handler("lane.reset")
def _lane_reset(layout, payload, actor):
    """Forget a lane-level unavailability (a spent credit balance, say): jobs that lane deferred are released on the
    loop's next launch of them when the lane reports itself ready (Adapter.lane_ready)."""
    from .adapters import REGISTRY
    lane = str(payload["lane"])
    if lane not in REGISTRY:
        raise ValueError(f"unknown lane {lane!r}")
    return {"cleared": bool(REGISTRY[lane].reset_lane(layout))}


@handler("settings.update_routing")
def _settings_update_routing(layout, payload, actor):
    from . import settings as settings_mod
    return settings_mod.update(layout, payload["field"], payload["value"], actor)


@handler("owner_task.set_status")
def _owner_task_set_status(layout, payload, actor):
    row = owner_tasks_mod.set_status(layout, payload["owner_task_id"], payload["status"], actor)
    out = {"status": row.get("status")}
    if row.get("released"):
        out["released"] = row["released"]                  # project tasks re-queued by this "done"
    return out


@handler("agent.terminate")
def _agent_terminate(layout, payload, actor):
    """Terminate a running job's process and fail its task (Control Center Agents panel, ). Applied only by
    the lock holder, same as every other command, so this never races the loop's own collect()/settle()."""
    from .adapters import REGISTRY
    attempt_id = payload["attempt_id"]
    try:
        rec = jobs_mod.read(layout, attempt_id)
    except (OSError, ValueError):
        return {"skipped": "no such job"}
    if rec.get("phase") not in ("PREPARED", "SUBMITTED", "RUNNING"):
        return {"skipped": "already finished", "phase": rec.get("phase")}
    ad = REGISTRY.get(rec["adapter"])
    if ad is not None and rec.get("handle"):
        ad.terminate(rec["handle"])
    jobs_mod.set_phase(layout, attempt_id, "FAILED", error=f"terminated by {actor}", finished=now_iso(),
                       release_reason="cancelled")
    try:
        tasks_mod.set_status(layout, rec["task_id"], "FAILED", actor=actor, note=f"{attempt_id}: terminated by {actor}")
    except tasks_mod.TaskError:
        pass  # task already in a terminal/unreachable state; the job record still reflects the termination
    return {"terminated": attempt_id}


@handler("agent.extend")
def _agent_extend(layout, payload, actor):
    """Give a running job more time (Control Center **Extend**, 1.7.0): pushes its effective hard cap
    (timeouts.effective_limits — for a job prepared before activity limits, the current policy's cap, not the old
    hour still in its handle) back by `seconds` (default one hour, supervisor.timeouts.EXTEND_STEP_S). The idle limit
    is unchanged — a job that stops working is still stopped. A pending time-limit handoff request is withdrawn when
    the new cap is far enough away, so the session keeps working instead of wrapping up.

    Idempotent by command id, and a replay repairs: the job record is written first, then status.json and the
    handoff request. A crash between those writes leaves the hour recorded in the job but not in status.json (which
    recover() re-adopts from) and the stop request still in place; replaying the command re-applies those two
    effects from the job record without adding the hour again."""
    from . import timeouts
    attempt_id = payload["attempt_id"]
    try:
        rec = jobs_mod.read(layout, attempt_id)
    except (OSError, ValueError):
        return {"skipped": "no such job"}
    if rec.get("phase") not in ("SUBMITTED", "RUNNING") or not rec.get("handle"):
        return {"skipped": "not running", "phase": rec.get("phase")}
    seconds = int(payload.get("seconds") or timeouts.EXTEND_STEP_S)
    if seconds <= 0 or seconds > 24 * 3600:
        raise ValueError("extend by 1 s to 24 h")
    spec = rec.get("spec") or {}
    base = timeouts.effective_limits(rec.get("adapter"), spec, rec["handle"])[0]
    # The dedupe window (RF-32): a second extension of the SAME duration on
    # the SAME job inside `timeouts.extend_dedupe_s` is a no-op that reports the existing deadline -- the recorded
    # burst was ten clicks inside two seconds, each its own command id, so the existing per-command-id idempotence
    # (`timeouts.extend`'s own check) cannot see it on its own.
    from . import gate as gate_mod
    routing_cfg = gate_mod.routing_doc(layout)
    exts = list((rec["handle"] or {}).get("extensions") or [])
    last = exts[-1] if exts else None
    command_id = payload.get("_id")
    replay = last is not None and command_id is not None and last.get("command_id") == command_id
    if last is not None and not replay and int(last.get("seconds") or 0) == seconds:
        last_at = timeouts._epoch(last.get("at"))
        if last_at is not None and time.time() - last_at < timeouts.extend_dedupe_s(routing_cfg):
            deadline = timeouts.effective_limits(rec.get("adapter"), spec, rec["handle"])[0]
            tasks_mod.log(layout, "job_extend_deduped", actor, task=rec.get("task_id"), attempt=attempt_id,
                          seconds=seconds)
            return {"skipped": "already extended", "deadline": deadline}
    # RF-32: an Extend whose result would push the job's total duration (its own resolved cap,
    # plus every extension granted including this one) past the lane's resolved ceiling is refused, naming the
    # ceiling -- a clamp would report success for a request it did not grant. Measured from the job's own
    # `spec["timeout_s"]` (the cap `timeout_s` is relative to at launch, `adapters.process.submit`) and the
    # extensions the handle already records, never from a wall-clock "launched at" lookup: a record's `created`/
    # `handle["started"]` need not be real launch time (an adopted legacy record, a test fixture) and a wrong
    # reading there must never manufacture a refusal for a job that never came near the ceiling.
    task = None
    try:
        task = tasks_mod.load(layout, rec.get("task_id"))
    except tasks_mod.TaskError:
        pass
    # The same composed ceiling the budget was resolved against (`timeouts.ceiling_inputs`):
    # the running job's own spec carries the role it was prepared under, so an extension is bounded by exactly
    # the number that bounded the cap it is extending -- never by a project-wide one the lane never read.
    ceiling = timeouts.ceiling_for(layout, task, rec.get("adapter"), spec)
    total_duration = int(spec.get("timeout_s") or 0) + sum(int(e.get("seconds") or 0) for e in exts) + seconds
    if total_duration > ceiling:
        raise ValueError(f"extend refused (RF-32): the result would reach {total_duration} s since launch, past "
                         f"{rec.get('adapter')}'s ceiling of {ceiling} s; current effective deadline {base}")
    handle, changed = timeouts.extend(rec["handle"], seconds, payload.get("_id"), actor, now_iso(), base=base)
    if changed:
        jobs_mod.set_phase(layout, attempt_id, rec["phase"], handle=handle)
    deadline = timeouts.effective_limits(rec.get("adapter"), spec, handle)[0]
    repaired = _sync_extension(spec, handle, deadline)
    if not changed:
        if repaired:
            tasks_mod.log(layout, "job_extend_repaired", actor, task=rec.get("task_id"), attempt=attempt_id,
                          repaired=repaired, deadline=deadline)
        return {"skipped": "already applied", "deadline": deadline, "repaired": repaired}
    tasks_mod.log(layout, "job_extended", actor, task=rec.get("task_id"), attempt=attempt_id, seconds=seconds,
                  deadline=deadline)
    return {"attempt_id": attempt_id, "extended_s": seconds, "deadline": deadline}


def _sync_extension(spec: dict, handle: dict, deadline: float) -> list[str]:
    """Bring the run dir in line with the job record after an Extend (first run or replay): status.json carries the
    handle's deadline and extensions (recover() re-adopts from it after a loop restart), and a time-limit handoff
    request is withdrawn while the effective cap is more than HANDOFF_WARN_S away. Returns what it changed."""
    from . import timeouts
    from ._vendor.contract import read_json
    run_dir = spec.get("run_dir")
    if not run_dir:
        return []
    repaired = []
    status_path = Path(run_dir) / "status.json"
    try:
        st = read_json(status_path)
        if (isinstance(st, dict) and st.get("status") == "RUNNING"
                and (st.get("deadline") != handle.get("deadline") or st.get("extensions") != handle.get("extensions"))):
            atomic_json(status_path, {**st, "deadline": handle.get("deadline"), "extensions": handle.get("extensions")})
            repaired.append("status")
    except (OSError, ValueError):
        pass
    req = Path(run_dir) / "HANDOFF_REQUEST.json"
    try:
        if read_json(req).get("reason") == "time limit" and deadline - time.time() > timeouts.HANDOFF_WARN_S:
            req.unlink()
            repaired.append("handoff_request")
    except (OSError, ValueError, AttributeError):
        pass
    return repaired


@handler("agent.note")
def _agent_note(layout, payload, actor):
    """Write a message to a running agent's run dir (Control Center Agents panel, ): cooperative, not
    guaranteed delivered — the agent checks `OWNER_NOTE.md` between steps per `agents/_owner_note_protocol.md`."""
    from . import conversations as conversations_mod
    attempt_id = payload["attempt_id"]
    try:
        rec = jobs_mod.read(layout, attempt_id)
    except (OSError, ValueError):
        return {"skipped": "no such job"}
    run_dir = (rec.get("spec") or {}).get("run_dir")
    if not run_dir:
        return {"skipped": "job has no run directory"}
    conversations_mod.write_owner_note(run_dir, payload["text"], by=actor)
    tasks_mod.log(layout, "owner_note", actor, attempt=attempt_id)
    return {"attempt_id": attempt_id, "status": "pending"}


@handler("conversation.create")
def _conversation_create(layout, payload, actor):
    from . import conversations as conversations_mod
    return conversations_mod.create(layout, payload.get("role", conversations_mod.DEFAULT_ROLE), actor)


@handler("conversation.ask")
def _conversation_ask(layout, payload, actor):
    from . import conversations as conversations_mod
    turn = conversations_mod.ask(layout, payload["thread_id"], payload["text"], actor,
                                 task_ref=payload.get("task_ref"), decision_ref=payload.get("decision_ref"),
                                 command_id=payload.get("_id"))
    return {"status": turn.get("status")}


@handler("conversation.convert")
def _conversation_convert(layout, payload, actor):
    from . import conversations as conversations_mod
    return conversations_mod.convert(layout, payload["thread_id"], int(payload["turn"]), payload["into"], actor,
                                     **(payload.get("fields") or {}))


@handler("loop.pause")
@handler("loop.resume")
@handler("loop.stop")
@handler("loop.reload")
@handler("loop.drain")
def _loop_control(layout, payload, actor):
    # Interpreted by the loop itself (runtime.py); applying it here just records the decision. `loop.drain` with
    # payload {"shutdown": true} arms the workstation power-off that follows the drain; any other decision
    # disarms it, and `loop.resume` also aborts an OS shutdown already counting down.
    from . import runtime, shutdown as shutdown_mod
    decision = {"loop.pause": "PAUSE", "loop.resume": "RUN", "loop.stop": "STOP", "loop.reload": "RELOAD",
                "loop.drain": "DRAIN"}[payload["_kind"]]
    extra = {"shutdown_on_drain": bool(payload.get("shutdown"))} if decision == "DRAIN" else {}
    if decision == "RELOAD":                       # the loop comes back with the decision it had (1.13.0)
        doc = runtime.read(layout)
        before = doc.get("decision")
        if before == "RELOAD":                     # one still pending: keep the decision it saved
            before = doc.get("after_reload")
        extra["after_reload"] = before if before in ("PAUSE", "DRAIN") else "RUN"
    runtime.set_decision(layout, decision, actor, **extra)
    out = {"decision": decision, **extra}
    if decision == "RUN":
        out["shutdown"] = shutdown_mod.cancel(layout, actor)
    return out


@handler("system.shutdown")
def _system_shutdown(layout, payload, actor):
    """Power the workstation off now (grace period first). Only sensible when nothing is running — the Control Center
    offers it while the supervisor is offline; with a live supervisor use loop.drain {"shutdown": true}."""
    from . import runtime, shutdown as shutdown_mod
    if runtime.is_live(layout) and not payload.get("force"):
        raise ValueError("supervisor is live: drain it (loop.drain shutdown=true) instead of powering off under it")
    return shutdown_mod.schedule(layout, actor=actor)


@handler("system.shutdown_cancel")
def _system_shutdown_cancel(layout, payload, actor):
    from . import shutdown as shutdown_mod
    return shutdown_mod.cancel(layout, actor)


# The route rule (decision 2a of the project's own authority ruling on who may do what, restated here in neutral
# terms): none of these kinds, and no `inbox.answer` carrying a typed choice or answering an approval-kind item,
# has any legitimate traffic from a job's own command -- the loop records delivery, verification and review
# through `tasks` directly, never by queuing one of these, and the only submitters anywhere in the tree are a
# human's CLI invocation or the Control Center's interactive `act()`. This refuses the accidental route: a job
# session that inherited `SUPERVISOR_ATTEMPT` the ordinary way. A session that deliberately blanks the variable
# is tagged interactive before this ever runs, by `_submitted_by`'s own documented escape, and survives it --
# which is the point: this is a refusal on a route with no legitimate traffic, not a boundary against a
# deliberate actor. `plan.apply` joins this list for the same reason `task.approve` is on it: applying a plan is
# the owner's own signature, and nothing in the loop's own sweep reaches it by queuing a command -- `plans.apply`
# is called directly there (ruling 3d of the project's own authority record, restated in neutral terms).
JOB_ROUTE_REFUSED_KINDS = frozenset({"task.verify", "task.review", "task.deliver", "task.approve", "plan.apply"})


def _is_job_route_refused(kind: str, payload: dict) -> bool:
    """`task.set_status` joins the kinds above only when its own payload carries `force`: forcing a status is the
    owner's own override (`tasks.set_status`'s own identity check), and no job legitimately queues one -- the same
    reason 2a gives for the five kinds themselves. A job-tagged `task.set_status` with no `force` is every ordinary
    manual transition a job makes and is untouched."""
    return kind in JOB_ROUTE_REFUSED_KINDS or (kind == "task.set_status" and bool(payload.get("force")))


class RouteRefusal(ValueError):
    pass


def _names_a_carried_choice_by_keyword(item: dict, response: str) -> bool:
    """A response that is nothing but one of the item's own carried choice ids -- upper-cased, with no other word
    before or after it -- names that choice the same way the `choice` key would, whatever the item's own
    `allowed_responses` happen to list. This does not read `allowed_responses` at all, unlike `inbox.answer()`'s
    own resolution (`inbox.py:268-279`): it is a strict superset of what that function resolves, refusing
    everything it would apply by keyword and some it would not, so a later change there cannot open a gap here
    that this check fails to catch. Prose that merely begins with such a keyword is not this; neither is a
    keyword the item's own choices do not carry."""
    response = (response or "").strip()
    if not response:
        return False
    token = response.split(None, 1)[0].upper()
    if response.upper() != token:
        return False
    carried = [str(c.get("id")) for c in (item.get("choices") or []) if isinstance(c, dict)]
    return any(c.upper() == token for c in carried)


def _route_rule_refusal(layout: Layout, kind: str, payload: dict, submitted_by: dict) -> str | None:
    """None when this command's own route is allowed; otherwise a message naming the rule, the route it saw and
    where the owner does the thing instead."""
    if (submitted_by or {}).get("kind") != "job":
        return None
    job_id = submitted_by.get("id")
    if _is_job_route_refused(kind, payload):
        return (f"the route rule refuses {kind!r} from a job's own command (submitting attempt {job_id}); "
                f"the owner runs it interactively instead -- by hand on the CLI, or from the Control Center")
    if kind == "inbox.answer":
        item_id = payload.get("item_id")
        item = None
        if item_id:
            try:
                item = inbox_mod.load(layout, item_id)
            except inbox_mod.InboxError:
                item = None
        if payload.get("choice") or (item is not None
                                     and _names_a_carried_choice_by_keyword(item, payload.get("response") or "")):
            return (f"the route rule refuses a typed choice answered from a job's own command (submitting "
                    f"attempt {job_id}); the owner answers it interactively instead")
        if item is not None and item.get("kind") == inbox_mod.APPROVAL_KIND:
            return (f"the route rule refuses an answer to an approval item from a job's own command (submitting "
                    f"attempt {job_id}); the owner answers it interactively instead")
    return None


def _open_job_command_issue(layout: Layout, cmd: dict) -> None:
    """A failed command with no interactive submitter: the job that queued it has already finished and
    moved on to its own result, so nothing short of an owner item names the command and its error. Deduped like
    every other escalation issue, by the task (or, with none, the command kind) and a signature of the error."""
    from . import escalation
    key = str((cmd.get("payload") or {}).get("task_id") or f"command:{cmd.get('kind')}")
    sig = escalation.signature(f"job_command_failed:{cmd.get('kind')}:{cmd.get('error')}")
    if escalation.find_issue(layout, key, sig) is not None:
        return
    job_id = (cmd.get("submitted_by") or {}).get("id")
    detail = f"{cmd.get('kind')} ({cmd.get('id')}), queued by job {job_id}, failed: {cmd.get('error')}"
    escalation.open_issue(layout, title=f"a queued command failed: {cmd.get('kind')}", severity="medium",
                          owner_role="owner", detail=detail, resolution_task=key, signature=sig)


def pending(layout: Layout) -> list[Path]:
    return sorted(p for p in layout.commands.glob("*.json"))


def apply_all(layout: Layout, actor_override: str | None = None) -> list[dict]:
    """Apply every pending command exactly once (caller must hold the state lock). Returns outcomes."""
    outcomes = []
    layout.commands_applied.mkdir(parents=True, exist_ok=True)
    quarantine_dir = layout.commands / "quarantine"
    for p in pending(layout):
        done = layout.commands_applied / p.name
        if done.exists():                          # crash after applied-file write, before unlink
            if p.is_file():
                p.unlink(missing_ok=True)
            continue
        if p.is_dir():
            # A directory named like a command file: there are no bytes to quarantine and nothing here
            # to apply, so report it once, the same as any other rejected envelope, and leave it in place —
            # unlink() raises on a directory (PermissionError on Windows, IsADirectoryError on POSIX), which
            # must not be the thing that stops every command queued behind it.
            atomic_json(done, {"id": p.stem, "ok": False,
                                "error": "rejected command envelope: a directory, not a file", "applied": now_iso()})
            continue
        raw = None
        try:
            raw = p.read_bytes()
            cmd = json.loads(raw.decode("utf-8"))
            if not isinstance(cmd, dict):
                raise ValueError(f"a command envelope must be an object, not {type(cmd).__name__}")
            if not isinstance(cmd.get("kind"), str):
                raise ValueError(f"a command envelope's kind must be a string, not {type(cmd.get('kind')).__name__}")
            if not isinstance(cmd.get("payload") or {}, dict):
                raise ValueError(f"a command envelope's payload must be an object, not {type(cmd.get('payload')).__name__}")
        except (OSError, ValueError) as exc:
            # The envelope itself is rejected, not one handler's work inside it: quarantine the file with
            # its bytes intact, so the owner can see what a plugin or a hand-edit actually wrote, and move on —
            # one bad file must not stop every command queued behind it, loop.pause among them. `raw` is read as
            # bytes before any UTF-8 decode is attempted, so a file that is not valid UTF-8 is quarantined
            # too, not only one whose bytes decode but fail to parse as JSON.
            if raw is not None:
                quarantine_dir.mkdir(parents=True, exist_ok=True)
                (quarantine_dir / p.name).write_bytes(raw)
            atomic_json(done, {"id": p.stem, "ok": False, "error": f"rejected command envelope: {exc}", "applied": now_iso()})
            p.unlink(missing_ok=True)
            continue
        fn = HANDLERS.get(cmd.get("kind"))
        payload = dict(cmd.get("payload") or {}, _kind=cmd.get("kind"), _id=cmd.get("id"))
        with tasks_mod.command_scope(cmd.get("id")) as scope:
            try:
                if fn is None:
                    raise KeyError(f"unknown command {cmd.get('kind')!r}")
                refusal = _route_rule_refusal(layout, cmd.get("kind"), cmd.get("payload") or {},
                                              cmd.get("submitted_by") or {})
                if refusal is not None:
                    raise RouteRefusal(refusal)
                result = fn(layout, payload, actor_override or cmd.get("actor", "cli"))
                cmd.update({"applied": now_iso(), "ok": True, "result": result})
            except Exception as exc:  # noqa: BLE001 - a bad command must not kill the loop
                cmd.update({"applied": now_iso(), "ok": False, "error": f"{type(exc).__name__}: {exc}"})
        # One line per action: a handler that logged its own event (job_extended, status, ...) already wrote it,
        # tagged with this command's id. The generic line remains for failures and for handlers that log nothing.
        if not cmd["ok"] or not scope["logged"]:
            tasks_mod.log(layout, "command", cmd.get("actor", "cli"), kind=cmd.get("kind"), id=cmd.get("id"),
                          ok=cmd["ok"], error=cmd.get("error"))
        if not cmd["ok"] and (cmd.get("submitted_by") or {}).get("kind") == "job":
            # The job that queued this is already gone - nobody but an owner item is watching the result.
            _open_job_command_issue(layout, cmd)
        atomic_json(layout.commands_applied / p.name, cmd)
        try:
            p.unlink()
        except OSError:
            pass
        outcomes.append(cmd)
    return outcomes


def submit_or_apply(layout: Layout, kind: str, payload: dict, actor: str = "cli", command_id: str | None = None,
                    job_id: str | None = None) -> dict:
    """CLI/UI entry point: queue the command; if no loop holds the lock, take it and apply immediately."""
    p = submit(layout, kind, payload, actor, command_id=command_id, job_id=job_id)
    try:
        with FileLock(layout.lock, owner=f"{actor}-direct"):
            outcomes = apply_all(layout)
            mine = [o for o in outcomes if o.get("id") == p.stem]
            return mine[0] if mine else {"id": p.stem, "queued": True}
    except LockHeld:
        return {"id": p.stem, "queued": True, "note": "a supervisor holds the lock; it will apply the command"}


def status_of(layout: Layout, command_id: str) -> dict | None:
    p = layout.commands_applied / f"{command_id}.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    if (layout.commands / f"{command_id}.json").exists():
        return {"id": command_id, "pending": True}
    return None
