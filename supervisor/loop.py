"""The supervisor loop: token-free; holds state/.lock; one iteration =
apply commands → honour decision (pause/stop/reload) → reconcile job records → settle finished jobs → dispatch →
render → sleep (wake file shortens the sleep). Resumable after a kill at any point (jobs.py)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

from . import capacity, checkpoint as checkpoint_mod, commands as commands_mod, conversations as conversations_mod
from . import diagnosis as diagnosis_mod
from . import escalation as escalation_mod
from . import plans as plans_mod
from . import policy as policy_mod
from . import progress as progress_mod
from . import gate, gates as gates_mod, inbox as inbox_mod, jobs as jobs_mod, leases, needs as needs_mod, preflight as preflight_mod
from . import render, review as review_mod
from . import routing_config
from . import runtime, scheduler, shutdown as shutdown_mod, state_commit as state_commit_mod, tasks as tasks_mod
from . import verify as verify_mod
from . import why_not_runnable as why_not_runnable_mod
from ._vendor.contract import CapacityDeferred, LaneUnavailable, atomic_json, digest as digest_of, manifest, read_json
from ._vendor import handoff
from .adapters import REGISTRY, Result
from .locks import FileLock, LockHeld
from .models.task import HumanApproval, TERMINAL, Task, TaskStatus
from .paths import Layout
from .store import now_iso

EXIT_RELOAD = 3

MAX_INGEST_ERRORS = 3    # a record whose own ingest() call raises the same exception this many times is failed
                         # outright (see Supervisor._ingest_failed) rather than replayed forever

# The release that made every dispatch write a `record_digests` block on the job's own record (even empty, when
# nothing was owed). The job record form at this head carries no framework-version field, so a record with no
# block at all is bound by the one dating field every record already carries instead: `jobs.prepare`'s own
# `created` dispatch timestamp (jobs.py, `now_iso()`). One dispatched before this date predates the field and
# is read exactly as it always was, with a note, no migration owed; one dispatched at or after it with no block
# is the shape a bypass would produce, and is refused — absence alone is never read as "this job predates it".
RECORD_DIGESTS_SINCE = "2026-12-02T00:00:00+00:00"

GIT_UNAVAILABLE = object()      # `_git_blob_at_head_now`'s sentinel: git itself could not be asked (an OSError, a
                                # SubprocessError, the timeout), distinct from the ordinary `None` that means git ran
                                # and reports no such path at HEAD - the two must never be read alike (see there)


class UnmigratedJobsError(RuntimeError):
    """The writer switch's start-up guard: a job record under `state/runtime/jobs/` or its archive
    (`jobs.archive_dir`, the retention work) is neither migration-stamped nor allocator-written, so
    it has no `attempt`/`kind`/`seq` for the writer switch's readers to sort or group it by. Checks both: a
    record that moved into the archive before `migrate attempts` ever ran is exactly the shape this guard exists
    to catch, not a reason to stop looking. Raised by `cli.run()` before it ever constructs a `Supervisor` or
    enters the loop — "start-up" names the supervisor *process*, not a `Supervisor` object: a test (or a library
    caller) that builds one directly, the way the suite's own fixtures plant a bare, un-migrated job record for a
    dozen unrelated scenarios, is not the thing this guard exists to stop. `python -m supervisor.boundary` and
    similar one-shot tools construct no `Supervisor` either and are likewise untouched by it."""


def _bad_job_files(paths: list[Path]) -> tuple[list[str], bool]:
    """Returns the unmigrated names in `paths`, and whether every one of `paths` was actually read: a file this
    could not parse is skipped either way (not this guard's concern), but the caller must know it happened
    -- a clean-looking scan that quietly skipped a file is not a scan anything should be trusted on."""
    bad = []
    all_read = True
    for p in paths:
        try:
            rec = read_json(p)
        except (OSError, ValueError):
            all_read = False
            continue           # an unreadable record is jobs.py's own concern, not this guard's
        if jobs_mod.kind_of(rec) == "conversation":
            continue           # backs no Task document; stays outside this model entirely, always has
        if (rec.get("migrated") or {}).get("attempts"):
            continue
        if rec.get("kind") is not None and isinstance(rec.get("seq"), int):
            continue
        bad.append(p.name)
    return bad, all_read


def _unmigrated_job_files(layout: Layout) -> list[str]:
    """The live top level is bounded by work in flight, not by the
    project's whole history, so it is scanned every start-up regardless. The archive only grows, one finished
    task at a time, and a record in it never changes once written — once a full scan has found it entirely
    migration-stamped/allocator-written, `jobs.mark_archive_migrated` fingerprints that listing so every later
    start-up can trust it, stat-only, instead of re-reading every file again; `jobs.archive_known_migrated`
    re-verifies the fingerprint against the archive's current listing every time, so any change since -- a new
    file `archive_terminal` moved in, an out-of-band write, a restored backup -- is caught without this needing to
    invalidate anything itself. A scan that had to skip a file it could not read never marks the archive clean."""
    bad, _ = _bad_job_files(sorted(layout.jobs.glob("*.json")))
    archive_paths = sorted(layout.jobs.glob("archive/*/*.json"))
    if jobs_mod.archive_known_migrated(layout, archive_paths):
        return bad
    archive_bad, all_read = _bad_job_files(archive_paths)
    if not archive_bad and all_read:
        jobs_mod.mark_archive_migrated(layout, archive_paths)
    return bad + archive_bad


def _check_writer_guard(layout: Layout) -> None:
    bad = _unmigrated_job_files(layout)
    if not bad:
        return
    shown = ", ".join(bad[:10]) + (f" and {len(bad) - 10} more" if len(bad) > 10 else "")
    raise UnmigratedJobsError(
        f"{len(bad)} job record(s) under state/runtime/jobs/ or its archive (state/runtime/jobs/archive/) carry "
        f"neither a migration stamp (migrated.attempts) nor an allocator-written kind/seq: {shown}. Run "
        f"`supervisor migrate attempts --dry-run --out <dir>`, review the mapping, then "
        f"`supervisor migrate attempts --apply --mapping <dir>/mapping.json --out <dir>` and "
        f"`supervisor migrate attempts --check --mapping <dir>/mapping.json --out <dir>` before dispatch resumes.")


class ForeignEnvironmentError(RuntimeError):
    """A start-up guard: the launching environment this `supervisor run` process was
    started with already carries a job's own identity markers (`envconfig.FOREIGN_MARKERS`) — the shape
    found by hand once ("the loop had been launched from the desktop session with that session's environment"), a
    shell or a session that still holds another job's `SUPERVISOR_ATTEMPT`/`SUPERVISOR_JOB`/`SUPERVISOR_RUN_DIR`/
    `SUPERVISOR_PROGRESS_FILE` from earlier. Raised by `cli.run()` before it ever constructs a `Supervisor`, the
    same point `UnmigratedJobsError` is raised from — a test (or a library caller) that builds one directly is
    not the thing this guard exists to stop. `SUPERVISOR_ROOT` is never one of these markers: it is this loop's
    own self-reference (`envconfig.FOREIGN_MARKERS` excludes it), set by its own launcher or the owner to point
    this very process at a project, never evidence of being nested inside another supervisor's job."""


def _check_launch_environment_guard() -> None:
    from . import envconfig
    found = envconfig.foreign_markers()
    if not found:
        return
    raise ForeignEnvironmentError(
        f"this process's own launching environment already carries {', '.join(found)} — another supervisor's "
        "job identity, not this loop's own. Start the loop from a clean shell (or one that never ran a job), "
        "not from inside an agent session or a terminal that still holds a finished job's environment.")


def _job_fingerprint(task: Task) -> str:
    """A stable fingerprint of the one contract a delivery attempt actually runs under: its own job block
    and its dependencies. `dispatch()` stamps it on the attempt from the task's STORED document, never a caller's
    decorated view (a revision's prompt, a fallback's model/effort override): those change what the SAME attempt
    carries, not the contract a later `task.patch`/`task.set_job` could change out from under it. Compared again
    every turn (`supersede_changed_attempts`) against the task as it is now."""
    payload = {"job": scheduler.job_spec(task), "depends_on": sorted(task.depends_on)}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def _output_tail(run_dir: Path, lines: int = 40) -> str:
    """The tail of a process job's own stdout/stderr: what a plain subprocess leaves behind when it never
    wrote a HANDOFF.md or self-reported notes of its own — the only account of why it failed that exists."""
    parts = []
    for name in ("stderr.txt", "stdout.jsonl"):
        try:
            text = (run_dir / name).read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if text:
            parts.append(f"{name}:\n" + "\n".join(text.splitlines()[-lines:]))
    return "\n\n".join(parts)


def worker_report(result, run_dir: str | None, limit: int = 2500, lane_adapter: str | None = None) -> str:
    """What the worker said about why it stopped — its notes, the head of its HANDOFF.md, or the tail of
    its own stdout/stderr when it left neither — so the failure detail (revision brief, diagnosis brief, task
    record, owner item) carries the reason, not just "status BLOCKED". The output-tail fallback is scoped to a
    plain-process lane (`lane_adapter in gate.PLAIN_PROCESS_LANES`: `process`/`python`), not merely "not a model
    lane" — a plugin model lane or `human` is neither, and leaking its own raw transcript (e.g. an
    incidental "run /login" line) is exactly the leak this scoping exists to prevent."""
    parts = []
    if getattr(result, "notes", None):
        parts.append(str(result.notes).strip())
    if run_dir:
        hp = Path(run_dir) / "HANDOFF.md"
        try:
            if hp.exists():
                parts.append(hp.read_text(encoding="utf-8", errors="replace").strip())
        except OSError:
            pass
        if not parts and lane_adapter in gate.PLAIN_PROCESS_LANES:
            tail = _output_tail(Path(run_dir))
            if tail:
                parts.append(tail)
    text = "\n\n".join(p for p in parts if p)
    if len(text) <= limit:
        return text
    # Cut, not dropped: a revision brief, diagnosis brief or owner item built from this string must still name
    # where the rest of the report lives, or the next attempt (or the owner) has no way to read past the cut.
    # The rest lives in HANDOFF.md only when that file is what got cut; the output-tail path never writes one,
    # so there the rest lives in the run directory itself (stdout.jsonl / stderr.txt).
    pointer = ""
    if run_dir:
        hp = Path(run_dir) / "HANDOFF.md"
        pointer = f" [full report: {hp if hp.exists() else Path(run_dir)}]"
    head = max(0, limit - 1 - len(pointer))
    return text[:head] + "…" + pointer


def _handoff_reason(run_dir) -> str | None:
    """Why the supervisor asked this session for a handoff (`HANDOFF_REQUEST.json`), if it did."""
    try:
        return str(read_json(Path(run_dir) / "HANDOFF_REQUEST.json").get("reason") or "") or None
    except (OSError, ValueError, AttributeError):
        return None


def _epoch(iso: str) -> float:
    import datetime as _dt
    try:
        return _dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return time.time()                       # unparseable: treat as "just now" (never acts early)


def _declared_owned_paths(task: Task) -> list[str]:
    """A task's own declared `owned_paths` only — never `gate.owned_for`'s undeclared-model-lane EXCLUSIVE ('.')
    fallback, which exists for a *running* job the overlap rule in `gate.check` still bounds. A task whose
    checkpoint is merely pending, or one that went COMPLETE after this attempt started, is bounded only by the
    timing check its own caller already applied — nothing here stops it being true for the whole life of a
    stuck checkpoint, so letting it fall back to "." would silence every other attempt's undeclared-write scan,
    for every path, for as long as that checkpoint stays unresolved."""
    return list(task.owned_paths) if task.owned_paths else []


def concurrent_owned_roots(layout: Layout, task_id: str, started: str) -> tuple[str, ...]:
    """Ownership of OTHER tasks' delivery jobs that overlapped the window opening at `started`: their writes are not
    this delivery's undeclared changes (supervisor.verify `ignore`). Reviews and chat turns own nothing. A live,
    running exclusive job (only possible next to a deterministic job) yields "." — the scan then proves nothing and
    says so, bounded by `gate.check`'s own exclusivity rule refusing a second job over the same ground while
    that one is still running.

    A job record alone understates this: a task that reached COMPLETE has its job records archived the
    moment it goes terminal, so a verification landing in the gap between that COMPLETE and the checkpoint commit
    that later writes the own-writes ledger entry would otherwise read the accepted content as its own undeclared
    write, exactly as if the job record had never archived. Two more sources close that gap, independent of the
    live job scan above: a task whose checkpoint is still pending (`checkpoint.pending`), bounded here to one
    that went COMPLETE on or after `started` — an older, merely stuck checkpoint (a crash left `committing`
    with nothing on disk, or a `failed` attempt still under its retry bound) never overlapped this attempt and
    must not excuse it forever; and a task whose own COMPLETE transition finished after `started`, excused
    even with checkpointing disabled, skipped, or already past its retry bound, where `checkpoint.pending`
    alone would not see it at all. Neither of these two sources is bounded by a live job the way the first
    loop is, so neither may fall back to `gate.owned_for`'s undeclared-model-lane EXCLUSIVE ('.') default —
    only a task's own *declared* `owned_paths` narrows anything here; an undeclared model-lane task (or one
    declaring `["."]` itself) is left for the first loop, while it is actually running, to excuse.

    Module-level, and reading nothing but `layout` and the store: the post-command write scan
    (`verify._excused_roots`) asks the same question again from inside the tracked verify job's own process,
    where there is no Supervisor to ask it of, for a window that opens — rather than closes — when the loop
    last asked."""
    out: list[str] = []
    all_tasks = tasks_mod.load_all(layout)
    for other in jobs_mod.all_records(layout):
        if other["task_id"] == task_id or (other.get("spec") or {}).get("kind", "delivery") != "delivery":
            continue
        if other["phase"] == "DONE" and str(other.get("finished") or "") < started:
            continue
        task = all_tasks.get(other["task_id"])
        if task is None:
            try:
                task = tasks_mod.load(layout, other["task_id"])
            except Exception:                        # noqa: BLE001 - a task we cannot read narrows nothing
                continue
        out += gate.owned_for(task, other.get("adapter", ""), "delivery")
    for task in checkpoint_mod.pending(layout, all_tasks):
        if task.id == task_id or checkpoint_mod.completed_at(task) < started:
            continue
        out += _declared_owned_paths(task)
    for task in all_tasks.values():
        if task.id == task_id or task.status != TaskStatus.COMPLETE or not task.delivery.digest:
            continue
        if checkpoint_mod.completed_at(task) >= started:
            out += _declared_owned_paths(task)
    return tuple(sorted(set(out)))


def _residue_reasons(by_reason: dict[str, list[str]]) -> str:
    """The paths a revert left exactly as found, each under its own reason — one shared rendering for the task note
    and the owner item, so the two can never drift into saying different things about the same residue."""
    return "; ".join(f"{reason}: {', '.join(sorted(paths))}" for reason, paths in sorted(by_reason.items()))


def _restore_current_bytes(path: Path, current: bytes | None) -> bool:
    """Best-effort: put `path` back to hold exactly `current` (None: absent), after an `OSError` struck once a
    quarantine or restore step had already moved, copied, written or deleted something. Called only when a
    mutation actually happened — a failure before any of them already leaves the path exactly as found, nothing
    to undo. True when `path` now matches `current` (the "quarantine or restore error" reason stays honest);
    false when even this fails, so the caller can say the path is in an unknown state rather than call it found."""
    try:
        if current is None:
            if path.exists():
                path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(current)
        return True
    except OSError:
        return False


def scheduler_routing(layout: Layout) -> dict:
    """config/routing.yaml as a mapping; delegates to `routing_config.load` (one routing loader)."""
    return routing_config.load(layout)


class Supervisor:
    def __init__(self, layout: Layout, sleep_s: float = 5.0, render_every: int = 1, unattended: bool = False):
        from . import plugins
        self.layout = layout.ensure()
        plugins.load(self.layout)                           # project lanes/checks register before any dispatch
        self.sleep_s = sleep_s
        self.render_every = render_every
        self.unattended = unattended
        self.iteration = 0
        self.errors: list[float] = []

    def plugins_blocked(self) -> str | None:
        """Why this loop must not dispatch, or None: a required plugin (project.yaml `plugins:`) failed to
        load, so the lane, screen or check it provides is missing. `supervisor doctor` shows the error; the owner
        fixes the module or marks it `required: false`."""
        from . import plugins
        return plugins.load(self.layout).blocking_reason()

    def _require_plugins(self) -> None:
        from . import plugins
        reason = self.plugins_blocked()
        if reason:
            raise plugins.PluginError(reason)

    # ------------------------------------------------------------ dispatch and ingestion

    def _adapter_failed(self, rec: dict, stage: str, exc: BaseException) -> None:
        """An adapter call raised: that is this attempt's failure (recorded on the job and the task through the
        normal FAILED path), never a loop error — a broken or flaky lane must not spend the loop's error budget."""
        error = f"adapter {rec['adapter']}.{stage}() raised {type(exc).__name__}: {exc}"[:1000]
        tasks_mod.log(self.layout, "adapter_error", "loop", task=rec["task_id"], attempt=rec["attempt_id"],
                      adapter=rec["adapter"], stage=stage, error=error, traceback=traceback.format_exc()[-2000:])
        rec = jobs_mod.set_phase(self.layout, rec["attempt_id"], rec["phase"], error=error, failed_stage=stage)
        self.ingest(rec, Result(status="FAILED", error=error))

    def _ingest_failed(self, rec: dict, exc: BaseException) -> None:
        """`self.ingest(rec, result)` itself raised: this is the record's own failure, not the loop's — the same
        principle `_adapter_failed` already applies to a raising adapter call. Retrying it blind would only
        replay whatever `ingest()` had already written to the task (a review verdict, a delivery digest) once
        per tick forever, since a record that never reaches DONE is handed to `ingest()` again on the very next
        `settle()`. Bounded instead, by the record's own stored count of this exact exception's signature
        (durable on the job, so it survives a loop restart; normalized the way `escalation.signature` already
        is, so a message carrying a growing counter or timestamp still collapses onto the same count): past
        `MAX_INGEST_ERRORS` identical repeats the job record closes FAILED, the error attached, and nothing
        further is written to either it or its task.

        `rec` is `settle()`'s own snapshot, taken before `ingest()` ran, and never refreshed — `ingest()` can
        raise from deep inside a call that had already closed this very record first (a reroute, a capped
        continuation whose own escalation call then fails): the record the store holds right now, not `rec`'s
        stale phase, is read back before anything here is written. A record no longer open at that point already
        has its real outcome on file; re-asserting `rec`'s own pre-ingest phase over it would reopen a record
        `ingest()` had already finished with (replayed again next tick, the very thing this method exists to
        stop) or, past the bound, stamp FAILED over a closed, successful outcome. Only a record still open is
        this call's own failure to count or fail.

        The task itself follows to BLOCKED, not FAILED: `tasks.ADVANCEABLE` (the set `reconcile_advance`'s
        own evidence-driven re-evaluation ever revisits) includes FAILED but not BLOCKED, and this task's
        stored evidence (the review verdict `ingest()` already recorded before it raised) still points to
        IN_PROGRESS on its own — a FAILED task here would be flipped straight back by that very next check,
        the same reason `escalation.refuse_packet` already leaves its own contained task BLOCKED, never
        FAILED."""
        text = f"{type(exc).__name__}: {exc}"
        sig = escalation_mod.signature(text)
        tb = traceback.format_exc()
        tasks_mod.log(self.layout, "ingest_error", "loop", task=rec["task_id"], attempt=rec["attempt_id"],
                      error=text[:500], signature=sig, traceback=tb[-2000:])
        current = jobs_mod.read(self.layout, rec["attempt_id"])
        if current.get("phase") not in jobs_mod.OPEN_PHASES:
            return                           # ingest() already closed this record before something it called
                                              # further down raised; that closed outcome is real and stays put
        count = (current.get("ingest_error_count") or 0) + 1 if current.get("ingest_error") == sig else 1
        if count < MAX_INGEST_ERRORS:
            jobs_mod.set_phase(self.layout, rec["attempt_id"], current["phase"], ingest_error=sig,
                               ingest_error_text=text[:500], ingest_error_count=count)
            return
        jobs_mod.set_phase(self.layout, rec["attempt_id"], "FAILED", error=text[:500],
                           ingest_error=sig, ingest_error_text=text[:500], ingest_error_count=count)
        note = f"{rec['attempt_id']}: ingest() failed {count}x with the same error, rather than retrying it blind: {text[:300]}"
        try:
            tasks_mod.set_status(self.layout, rec["task_id"], TaskStatus.BLOCKED, actor="loop", note=note)
        except tasks_mod.TaskError:
            tasks_mod.add_note(self.layout, rec["task_id"], note, actor="loop")

    def dispatch(self, task: Task, adapter_name: str, deferred_until: float | None = None, note: str = "dispatch",
                kind: str = "delivery", extra: dict | None = None, reason: str | None = None,
                cause: str | None = None, attempt: int | None = None, parent: str | None = None) -> dict:
        """`cause` is why this job exists; `attempt` is the delivery
        attempt it belongs to (omitted for a fresh delivery — allocate_job's `new_attempt` then opens the next
        one — or for a diagnosis raised before any delivery, which stays task-scoped); `parent` is the job
        this one's cause names. Every caller that already knows these (a continuation, a reroute, a revision, a
        verify or a review attached to a known delivery, a diagnosis resolved from its failing job) passes them;
        one that has none to give (an ordinary scheduled delivery, a conversation turn) leaves them unset."""
        self._require_plugins()
        ad = REGISTRY[adapter_name]
        # `reason` (scheduler.resolve_lane) is the one line naming why this lane and model: durable on the
        # job record and the task's own attempt entry alike, so a model change (a senior revision, the return to
        # the base model, a fallback) is never silent again. Omitted, not written as a null, when a caller (a
        # review, a verify, a diagnosis, a conversation) has none to give — those records stay exactly as narrow
        # as before this.
        job_extra = {**(extra or {}), "reason": reason} if reason else dict(extra or {})
        # Present on every dispatch from here on, even empty, never omitted: a job that writes nothing (a
        # review, a diagnosis, a conversation) or that fails before `gate.owned_for` is even asked has nothing
        # to digest, but still carries the key, so a reader can tell "nothing was owed" from "this predates the
        # field" (jobs.prepare's own `created` timestamp is what tells those two apart later, in verify_mod's
        # own check, never the key's absence alone).
        job_extra["record_digests"] = {}
        # prior_round/digest_diff are this dispatch's own audit output, written beside
        # the run below; review_text_snapshot is the one of the three a LATER round still needs, so it alone stays
        # on the durable job record.
        run_dir_payload = {k: job_extra.pop(k) for k in ("prior_round", "digest_diff") if k in job_extra}
        if kind == "conversation":          # no Task document backs a conversation thread; nothing to count on
            n = len(jobs_mod.for_task(self.layout, task.id)) + 1
            attempt_id = f"{task.id}.a{n}"
            job_attempt = job_seq = job_scope = None
        else:
            # The id comes from the task's own `counters` block, allocated and recorded in one locked update
            # that also appends the attempt/job entry (`tasks.allocate_job`), so the job record and the
            # task's own attempt list can never disagree — the id itself is monotonic, so a lost record
            # between two allocations can never cause the next one to reuse it.
            new_attempt = kind == "delivery" and attempt is None
            job_id = tasks_mod.allocate_job(self.layout, task.id, kind, attempt=attempt, cause=cause,
                                            new_attempt=new_attempt, resource=adapter_name, parent=parent, note=note)
            attempt_id = job_id.id
            job_attempt, job_seq, job_scope = job_id.attempt, job_id.seq, job_id.scope
            # the STORED contract, re-read after allocate_job's own write — a
            # revision's prompt or a fallback's model override decorates the SAME attempt, never changes what a
            # `task.patch`/`task.set_job` could. `contract_rev` names the generation this job's brief was built
            # from, on every kind that has a task; `job_fingerprint` stays delivery-only (a narrower use than `contract_rev`).
            stored = tasks_mod.load(self.layout, task.id)
            job_extra["contract_rev"] = stored.contract_rev
            if kind == "delivery":
                job_extra["job_fingerprint"] = _job_fingerprint(stored)
        claim = needs_mod.claim_for(self.layout, task, kind)
        run_dir = self.layout.runs / task.id / attempt_id
        try:
            if run_dir.exists():            # never launch a second job into a directory one left behind
                raise FileExistsError(f"run directory already exists: {run_dir}")
            spec = ad.prepare(self.layout, task, attempt_id)
        except Exception as exc:                              # noqa: BLE001 - the attempt fails, the loop goes on
            spec = {"adapter": adapter_name, "task_id": task.id, "attempt_id": attempt_id, "kind": kind}
            rec = jobs_mod.prepare(self.layout, task.id, attempt_id, adapter_name, spec,
                                   gpu=gate.holds_resource(self.layout, task, adapter_name, kind), claim=claim,
                                   kind=kind, attempt=job_attempt, seq=job_seq, parent=parent, cause=cause,
                                   scope=job_scope, **job_extra)
            self._adapter_failed(rec, "prepare", exc)
            return jobs_mod.read(self.layout, attempt_id)
        spec["kind"] = kind
        if job_attempt is not None:
            spec["attempt"] = job_attempt           # process.job_identity_env: SUPERVISOR_ATTEMPT_NO, no id parse
        if gate.owned_for(task, adapter_name, kind):          # every writing job: declared roots or exclusive
            atomic_json(Path(spec["run_dir"]) / "before_manifest.json", verify_mod.snapshot(self.layout, task))
            atomic_json(Path(spec["run_dir"]) / "authority_before.json",
                       {"snapshot": verify_mod.authority_surfaces_snapshot(self.layout),
                        "since_offset": verify_mod.log_offset(self.layout)})
            # The conditions this attempt is promised it will be judged by: the allow-list, the three limits,
            # the environment base names and the declared-environment triple, resolved once here and read from
            # this record at both points that judge the delivery later, never from config/routing.yaml as the
            # attempt leaves it.
            atomic_json(Path(spec["run_dir"]) / "conditions.json", verify_mod.resolved_conditions(self.layout))
            # A digest of each of the three records just written, taken from the bytes on disk and carried on
            # the job's own record under state/ rather than beside them in the run directory the attempt itself
            # can write: the one thing an edited or deleted record cannot also forge, since the digest never
            # sits where the edit happens. Always set, even empty, once this branch runs at all.
            job_extra["record_digests"] = verify_mod.record_digests(spec["run_dir"])
        if extra and extra.get("review_frozen") is not None and spec.get("run_dir"):
            atomic_json(Path(spec["run_dir"]) / "frozen_inputs.json", extra["review_frozen"])   # audit trail
        if run_dir_payload.get("prior_round") is not None and spec.get("run_dir"):
            atomic_json(Path(spec["run_dir"]) / "prior_round.json", run_dir_payload["prior_round"])   # audit trail
        if run_dir_payload.get("digest_diff") and spec.get("run_dir"):
            (Path(spec["run_dir"]) / "digest_diff.patch").write_text(run_dir_payload["digest_diff"], encoding="utf-8")
        # One durable write carries everything a continuation or ingestion needs: a crash between prepare() and a
        # second record write used to leave a review job without its role and discard the finished verdict.
        rec = jobs_mod.prepare(self.layout, task.id, attempt_id, adapter_name, spec,
                               gpu=gate.holds_resource(self.layout, task, adapter_name, kind), claim=claim,
                               kind=kind, attempt=job_attempt, seq=job_seq, parent=parent, cause=cause,
                               scope=job_scope, env_digest=spec.get("env_digest"),
                               **job_extra)                   # durable BEFORE launch
        if claim:
            tasks_mod.log(self.layout, "claim_taken", "loop", claim=claim, task=task.id, attempt=attempt_id)
        if kind != "conversation":            # the attempt itself was already recorded when the id was allocated
            tasks_mod.annotate_attempt(self.layout, task.id, attempt_id, run_dir=spec.get("run_dir"))
        if deferred_until:
            return jobs_mod.set_phase(self.layout, attempt_id, "PREPARED", deferred_until=deferred_until, deferred_reason=note)
        return self.launch(rec)

    def dispatch_delivery(self, task: Task, name: str) -> dict:
        """A scheduled delivery job on `name` - scheduler.plan() already resolved the owner role's own fallback
        when its primary lane was unavailable, the same rule a fallback review already
        applies. Re-derive the fallback's model/effort overrides the same way plan() picked `name`, so a role's
        own task runs with the fallback's own keys whatever `flag: same_vendor` says on the block - the flag
        decides only the attempt note and the `same_vendor` extra on the record (review.dispatch() and
        _lane_login_failed()'s reroute already work this way). An ordinary pick with no
        overrides at all (e.g. the unattended claude_api switch, which is a different kind of lane change)
        dispatches with no job override.

        `home` (scheduler.adapter_name(task), ignoring the unattended switch) can disagree with `name` (what
        plan() actually picked, e.g. claude_api, whose own lane_for() call saw no `engine` and so no capacity
        check at all): the overrides and the same-vendor flag are only ever this job's own if the lane they
        were resolved for is the lane it is actually dispatching on.

        `scheduler.resolve_lane` is the one answer this, an automatic revision, a continuation and a
        fallback all ask the same way; its `reason` is stored on the job record and shown where the job is
        listed."""
        role = scheduler.job_spec(task).get("role") or task.owner_role
        resolved = scheduler.resolve_lane(self.layout, task, role=role)
        if not (resolved.model or resolved.effort) or resolved.adapter != name:
            reason = resolved.reason if resolved.adapter == name else f"scheduled on {name}"
            return self.dispatch(task, name, reason=reason, cause="scheduled")
        overrides = {k: v for k, v in (("model", resolved.model), ("effort", resolved.effort)) if v}
        doc = task.model_dump(mode="json")
        doc["job"] = {**scheduler.job_spec(task), "adapter": name, **overrides}
        view = Task.model_validate(doc)
        note = f"dispatch:{role}" + (" (same-vendor fallback)" if resolved.same_vendor else "")
        return self.dispatch(view, name, note=note, reason=resolved.reason, extra={"same_vendor": resolved.same_vendor},
                             cause="scheduled")

    MAX_CONTINUATIONS = 3

    @staticmethod
    def _continuations(recs: list[dict], attempt: int | None = None) -> list[dict]:
        """Continuation sessions among `recs`: the `cause` field, fields only (the `deferred_reason` prefix
        fallback is deleted — the start-up guard already refuses to dispatch on a store holding a record with no
        `cause` field at all). `attempt`, when given, scopes the count to that delivery attempt's own sessions
        instead of every continuation the task ever queued."""
        out = [r for r in recs if r.get("cause") == "continuation"]
        if attempt is not None:
            out = [r for r in out if r.get("attempt", attempt) == attempt]
        return out

    def requeue(self, rec: dict, result: Result, reason: str) -> None:
        """Capacity limit or handoff-incomplete: queue a continuation attempt FIRST (crash-safe), then close this attempt
        without a delivery; the adapter's prepare() points the fresh session at the prior HANDOFF.md. Capped per task:
        after MAX_CONTINUATIONS the task is BLOCKED for the owner."""
        task_id = rec["task_id"]
        all_recs = jobs_mod.for_task(self.layout, task_id)
        if any(r.get("parent") == rec["attempt_id"] for r in all_recs):
            jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result=result.status, finished=now_iso(),
                               error=result.error, continued=True)       # continuation already queued before a crash
            return
        prior = self._continuations(all_recs, rec.get("attempt"))
        n = len(prior)
        until = result.reset_epoch or time.time()
        if result.status == "DEFERRED" and not result.raw.get("measured_window"):
            until = max(until, time.time() + 3600 * (2 ** n))              # synthetic window grows per repeat
        tasks_mod.log(self.layout, "job_requeued", "loop", task=task_id, attempt=rec["attempt_id"], reason=reason,
                      result=result.status, error=result.error, until=until, continuation=n + 1)
        if n >= self.MAX_CONTINUATIONS:
            # This used to go BLOCKED-for-owner directly, bypassing the manager's diagnosis.
            # retry=False because a blind re-dispatch of the same brief needs a continuation chain too — the
            # diagnosis route (bounded by its own DIAGNOSIS_BUDGET) decides requeue/defer/architect/owner instead.
            # `continued`+`capped`: an intentionally capped attempt, never a torn write repair_continuations()
            # must re-dispatch — a fresh continuation grant (escalation.grant_continuations) is the only way past it.
            jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result=result.status, finished=now_iso(),
                               error=result.error, continued=True, capped=True)
            escalation_mod.record_failure(self, task_id, "continuations_exhausted",
                                          f"{rec['attempt_id']}: {reason} after {n} continuations",
                                          event=f"{rec['attempt_id']}:continuations", retry=False)
            return
        # Tagged with the task's CURRENT grant generation, not whatever a later replay of some other call
        # finds: grant_continuations() only ever retires a marker whose own tag is older than the generation in
        # force when it runs, so a fresh continuation this chain just earned can never be mistaken for one an
        # earlier, unrelated grant left behind.
        grant = escalation_mod.current_grant(self.layout, task_id)
        kind = (rec.get("spec") or {}).get("kind", "delivery")
        plan_review_rebind = None    # (plan_id, task_id, pre_rev, new_job, role), set below; applied once
                                      # this whole call's bookkeeping is done (the closing add_note included),
                                      # never mid-way -- rebind_plan_review_job's own CAS reads the subject's
                                      # rev fresh at that point, covering every bump this call makes
        if kind == "review":
            task = self._rebuild_or_refuse(review_mod.rebuild, rec, "review packet")
            if task is None:                                  # inputs moved on; pending() queues a fresh review instead
                jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result=result.status, finished=now_iso(), error=result.error)
                return
            extra = {k: rec[k] for k in ("review_role", "review_digest", "same_vendor", "review_frozen") if k in rec}
            extra["continuation_grant"] = grant
            note = f"continuation after {reason}" + (" (same-vendor fallback)" if rec.get("same_vendor") else "")
            self.dispatch(task, rec["adapter"], deferred_until=until, note=note, kind="review", extra=extra,
                         cause="continuation", attempt=rec.get("attempt"), parent=rec["attempt_id"])
        elif kind == diagnosis_mod.KIND:
            task = self._rebuild_or_refuse(diagnosis_mod.rebuild, rec, "diagnosis packet")
            if task is None:
                jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result=result.status, finished=now_iso(), error=result.error)
                return
            extra = {k: rec[k] for k in rec if k.startswith("diag_")}
            extra["continuation_grant"] = grant
            self.dispatch(task, rec["adapter"], deferred_until=until, note=f"continuation after {reason}", kind=diagnosis_mod.KIND, extra=extra,
                         cause="continuation", attempt=rec.get("attempt"), parent=rec["attempt_id"])
        elif kind == "plan_review":
            task = self._rebuild_or_refuse(plans_mod.rebuild_plan_review, rec, "plan_review packet")
            if task is None:
                jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result=result.status, finished=now_iso(), error=result.error)
                return
            extra = {k: rec[k] for k in ("plan_review_plan", "plan_review_role") if k in rec}
            extra["continuation_grant"] = grant
            pre_rev = tasks_mod.load(self.layout, task_id).rev   # before dispatch(); nothing in this branch writes earlier
            new_rec = self.dispatch(task, rec["adapter"], deferred_until=until, note=f"continuation after {reason}", kind="plan_review",
                                    extra=extra, cause="continuation", attempt=rec.get("attempt"), parent=rec["attempt_id"])
            plan_review_rebind = (extra["plan_review_plan"], task_id, pre_rev, new_rec["attempt_id"], extra["plan_review_role"])
        else:
            task = tasks_mod.load(self.layout, task_id)
            overrides = review_mod.fallback_overrides(rec)
            if overrides:
                doc = task.model_dump(mode="json")
                doc["job"] = {**scheduler.job_spec(task), **overrides, "adapter": rec["adapter"]}
                task = Task.model_validate(doc)
            extra = {"continuation_grant": grant}
            note = f"continuation after {reason}"
            lane_reason = f"role {task.owner_role}'s own attempt, continued on its lane ({rec['adapter']})"
            if "same_vendor" in rec:
                extra["same_vendor"] = rec["same_vendor"]
                if rec["same_vendor"]:
                    note += " (same-vendor fallback)"
                    lane_reason += "; same-vendor fallback, carried over from the attempt being continued"
            self.dispatch(task, rec["adapter"], deferred_until=until, note=note, extra=extra, reason=lane_reason,
                         cause="continuation", attempt=rec.get("attempt"), parent=rec["attempt_id"])
        jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result=result.status, finished=now_iso(), error=result.error,
                           continued=True)
        # The continuation is queued either way (crash-safe, same as before): a held task's queued record simply
        # never launches (gate.check's held condition, below) until the owner releases it, so the note says so
        # instead of leaving the queue silent about why nothing ran.
        held = tasks_mod.load(self.layout, task_id).held
        held_note = ""
        if held:
            held_detail = f" ({held['note']})" if held.get("note") else ""
            held_note = f" — held by the owner{held_detail}; it will launch once they release the Hold"
        tasks_mod.add_note(self.layout, task_id, f"{rec['attempt_id']}: {reason}; continuation {n + 1} queued{held_note}", actor="loop")
        if plan_review_rebind is not None:
            # Applied last, once every write this call makes to the subject (this `add_note` included) is
            # already done: `rebind_plan_review_job`'s own refresh reads the subject's rev as it stands THEN,
            # covering every bump this whole continuation makes, not only the one inside `dispatch()`.
            plans_mod.rebind_plan_review_job(self.layout, *plan_review_rebind)

    def _rebuild_or_refuse(self, rebuild, rec: dict, where: str) -> Task | None:
        """`rebuild(layout, rec)` for a continuation or a reroute, or None when its own brief refused.

        A rebuilt brief goes through `policy.assert_packet_clean` exactly like the first one did, so a review or
        diagnosis whose brief quotes a key-shaped artifact refuses here too - and this one is reached from
        `settle()` with nothing between it and `once()`'s error budget: unguarded, the same turn raised again on
        every tick until the "5 loop errors in 10 minutes" breaker stopped the loop, which is the incident this
        release closes, on the path any ordinary capacity deferral of such a job takes.

        None is what both callers already handle - the record closes with no successor, the same as inputs that
        moved on - and `escalation.refuse_packet` takes the task off the path for the owner, so `pending()` does
        not simply queue a fresh job that refuses the same way next turn. A machine-wide violation still raises
        (refuse_packet's own rule): one misconfigured machine is not this task's failure."""
        try:
            return rebuild(self.layout, rec)
        except policy_mod.PolicyViolation as exc:
            escalation_mod.refuse_packet(self, tasks_mod.load(self.layout, rec["task_id"]), where, exc)
            return None

    def home_lane(self, rec: dict) -> str | None:
        """The lane a delivery runs on when nothing moved it (scheduler.adapter_name: the task's job.adapter, role or
        cost lane), if that is not the lane of `rec` — i.e. the unattended switch put it on `rec`'s lane — and is
        registered. None for every other job: a review, a diagnosis or a task pinned to this lane waits instead."""
        if (rec.get("spec") or {}).get("kind", "delivery") != "delivery":
            return None
        try:
            lane = scheduler.adapter_name(tasks_mod.load(self.layout, rec["task_id"]), self.layout)
        except tasks_mod.TaskError:
            return None
        return lane if lane != rec["adapter"] and lane in REGISTRY else None

    def reroute(self, rec: dict, lane: str, reason: str, job_overrides: dict | None = None,
               extra: dict | None = None, kind: str = "delivery") -> dict:
        """The lane refused every job for now (LaneUnavailable: no model ran, nothing was spent) and the task has a lane
        of its own: close the refused record FIRST, naming where the work goes, then queue it there. No attempt failed,
        so nothing escalates. The new attempt names the refused one (`rerouted_from`), so repair_continuations()
        can tell a reroute whose successor exists from one a crash interrupted before it, and queues only the
        latter; the refused record is never launched on its old lane again. `job_overrides` (a role's fallback's
        own model/effort) are merged into the dispatched job; `extra` (`same_vendor`) reaches
        the new job record the same way a fallback review's does. Both are written into the SAME set_phase that
        names the lane (`rerouted_job`, `rerouted_extra`), so a crash before the successor lands leaves them as
        durable as `rerouted_to` itself: `_repair_reroutes()` replays them instead of launching the fallback lane
        with the role profile's own model and no flag — an attempt that fails and spends a revision slot, in the
        one path that exists to recover a reroute.

        `kind`, when `diagnosis_mod.KIND`, rebuilds the record's own diagnosis the way `requeue()`'s diagnosis
        branch does (`diagnosis_mod.rebuild`, carrying every `diag_*` extra) instead of re-dispatching the task
        as a fresh plain delivery attempt — a diagnosis has its own prompt and decision to make, not the task's
        original brief. `job_overrides` is not applied there, matching `requeue()`'s own diagnosis branch (a
        continuation already loses it the same way). If the task has moved on and nothing rebuilds, the refused
        record simply closes with no successor, exactly as `requeue()`'s diagnosis branch does. The per-kind
        rebuild itself (`_reroute_rebuild`) is shared with `_repair_reroutes()`, so a crash between this
        record's own close and its successor's write recovers exactly the same way."""
        # Read before ANY write this call makes to the subject (the note just below included): a plan_review's
        # CAS (`rebind_plan_review_job`) must see the rev as it stood before this whole reroute started, or its
        # own earlier note would already read as drift nothing else made and the CAS would refuse to absorb it.
        pre_rev = tasks_mod.load(self.layout, rec["task_id"]).rev if kind == "plan_review" else None
        rec = jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result="REROUTED", finished=now_iso(),
                                 error=reason, rerouted_to=lane, rerouted_job=job_overrides or None,
                                 rerouted_extra=extra or None)
        tasks_mod.log(self.layout, "lane_rerouted", "loop", task=rec["task_id"], attempt=rec["attempt_id"],
                      adapter=rec["adapter"], to=lane, reason=reason)
        try:
            tasks_mod.add_note(self.layout, rec["task_id"], f"{rec['attempt_id']}: {rec['adapter']} unavailable "
                               f"({reason}); rerouted to {lane}", actor="loop")
        except Exception:                             # noqa: BLE001 - the record is already closed REROUTED;
            pass                                       # an unreadable task file must not raise past this turn
        task, kind_extra = self._reroute_rebuild(rec, kind)
        if task is None:
            jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", continued=True)
            return jobs_mod.read(self.layout, rec["attempt_id"])
        new_rec = self.dispatch(task, lane, note=f"rerouted from {rec['adapter']}", kind=kind,
                                extra={"rerouted_from": rec["attempt_id"], **kind_extra},
                                reason=f"fallback: {rec['adapter']} unavailable ({reason}); rerouted to {lane}",
                                cause="reroute", attempt=rec.get("attempt"), parent=rec["attempt_id"])
        if kind == "plan_review" and kind_extra.get("plan_review_plan"):
            plans_mod.rebind_plan_review_job(self.layout, kind_extra["plan_review_plan"], rec["task_id"], pre_rev,
                                             new_rec["attempt_id"], kind_extra["plan_review_role"])
        jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", continued=True)
        return jobs_mod.read(self.layout, rec["attempt_id"])

    def _reroute_rebuild(self, rec: dict, kind: str) -> tuple[Task | None, dict]:
        """The task and extras a reroute's successor dispatches with, by `kind` - diagnosis rebuilds via
        `diagnosis_mod.rebuild` (it tolerates a BLOCKED task on purpose, the common status for one, and returns
        None only once the task has moved past it: COMPLETE or CANCELLED, or when its own brief refused —
        `_rebuild_or_refuse`) and carries its `diag_*` extras; `plan_review` rebuilds via
        `plans_mod.rebuild_plan_review` the same way and carries its `plan_review_plan`/`plan_review_role`
        extras - `reroute()` itself rebinds the plan's own stamped job id to the successor once this returns;
        every other kind just reloads the task, with the fallback's own model/effort (`rerouted_job`) merged
        into its job block. Both shapes carry the dispatch extras the reroute resolved (`rerouted_extra`:
        the same-vendor flag). All of it is read back from the refused record, where `reroute()` wrote
        it in the one set_phase that named the lane, so `reroute()` (the live path) and `_repair_reroutes()`
        (torn-write recovery) can never drift about what a reroute's successor carries - not its kind, not its
        extras and not its job. A review never reaches either (reroute() is never called for one).

        `rerouted_job` is not applied to a diagnosis or a plan_review, matching `requeue()`'s own branches for
        each (their prompt and lane keys come from the diagnosis or the plan itself, not the task's job block)."""
        extra = dict(rec.get("rerouted_extra") or {})
        if kind == diagnosis_mod.KIND:
            task = self._rebuild_or_refuse(diagnosis_mod.rebuild, rec, "diagnosis packet")
            if task is None:
                return None, {}
            return task, {**{k: rec[k] for k in rec if k.startswith("diag_")}, **extra}
        if kind == "plan_review":
            task = self._rebuild_or_refuse(plans_mod.rebuild_plan_review, rec, "plan_review packet")
            if task is None:
                return None, {}
            return task, {**{k: rec[k] for k in ("plan_review_plan", "plan_review_role") if k in rec}, **extra}
        task = tasks_mod.load(self.layout, rec["task_id"])
        overrides = rec.get("rerouted_job") or {}
        if overrides:
            doc = task.model_dump(mode="json")
            doc["job"] = {**scheduler.job_spec(task), **overrides, "adapter": rec["rerouted_to"]}
            task = Task.model_validate(doc)
        return task, extra

    def _ensure_in_progress(self, task_id: str, note: str, kind: str = "delivery") -> None:
        t = tasks_mod.load(self.layout, task_id)
        if t.held:
            return     # an owner Hold is durable on the task - the loop's own launch never reverses it
        if kind == "delivery" and tasks_mod.unmet_dependency(self.layout, t) is not None:
            return     # the gate refuses the launch that follows an unmet dependency; never flip FAILED/BLOCKED first
        if kind == "delivery" and not gates_mod.phase_open(self.layout, t.phase):
            return     # mirrors the gate's own phase rule: never flip FAILED/BLOCKED ahead of a refused launch
        if t.status in (TaskStatus.NOT_STARTED, TaskStatus.READY, TaskStatus.FAILED, TaskStatus.BLOCKED):
            tasks_mod.set_status(self.layout, task_id, TaskStatus.IN_PROGRESS, actor="loop", note=note)

    @staticmethod
    def _agent_role(rec: dict, kind: str) -> str | None:
        """The role a job record runs as, for the gate's `active: false` check: a review's reviewer, a diagnosis's
        diagnosing role; a delivery defaults to the task's owner role inside the gate. A verify job runs for no agent
        role, and neither does a chat turn: the `conversation` lane is the owner's own channel, not a role that has
        or lacks work, so its `active` flag means nothing (1.2.2 read it and parked every reply)."""
        if kind == "review":
            return rec.get("review_role")
        if kind == diagnosis_mod.KIND:
            return rec.get("diag_role")
        if kind == "plan_review":
            return rec.get("plan_review_role")
        return None

    def launch(self, rec: dict) -> dict:
        ad = REGISTRY[rec["adapter"]]
        job_kind = (rec.get("spec") or {}).get("kind", "delivery")
        conversation = job_kind == "conversation"
        if rec.get("failed_stage") == "prepare":
            # `ad.prepare()` already failed for this exact record (`_adapter_failed`, below) and left it
            # PREPARED with the real error but a stub spec too incomplete for `recover()` to use (no `run_dir`:
            # prepare() never finished building one) — a crash between that write and ingest()'s own DONE write
            # is the only way reconcile() finds it here again. Replay the original failure rather than let
            # recover() raise a new, unrelated KeyError about the missing key and bury the real one under it.
            self.ingest(rec, Result(status="FAILED", error=rec.get("error") or "prepare() failed"))
            return jobs_mod.read(self.layout, rec["attempt_id"])
        try:
            handle = ad.recover(rec["spec"])                  # a previous loop may have launched it already
        except Exception as exc:                              # noqa: BLE001 - this attempt's failure, not the loop's
            self._adapter_failed(rec, "recover", exc)
            return jobs_mod.read(self.layout, rec["attempt_id"])
        if handle is not None:
            rec = jobs_mod.set_phase(self.layout, rec["attempt_id"], "SUBMITTED", handle=handle, submitted=now_iso(), recovered=True)
            tasks_mod.log(self.layout, "job_recovered", "loop", task=rec["task_id"], attempt=rec["attempt_id"])
            return rec
        if rec.get("deferred_until") and float(rec["deferred_until"]) > time.time():
            engine = getattr(ad, "engine", None)
            hold_reason, hold_reset = None, None
            try:
                if engine:
                    capacity.require(self.layout, engine)     # measured/owner state is authoritative over the hint
                elif not (rec.get("deferred_lane") and ad.lane_ready(self.layout)):
                    hold_reason = "a timed wait, or the lane still unavailable"
            except CapacityDeferred as exc:
                hold_reason, hold_reset = f"capacity: {exc}", exc.reset_epoch
            except Exception as exc:                          # noqa: BLE001 - a broken readiness check means wait
                hold_reason = f"a readiness check failed, treated as still waiting: {exc}"
            if hold_reason is not None:
                # One event per hold, not one per turn: logged only the first turn this exact reason appears,
                # same dedup the gate's own hold (below) already uses - a 29-minute wait on this branch used to
                # leave the log with nothing to show for it at all.
                if rec.get("held") != hold_reason:
                    tasks_mod.log(self.layout, "launch_held", "loop", task=rec["task_id"], attempt=rec["attempt_id"],
                                  reason=hold_reason)
                return jobs_mod.set_phase(self.layout, rec["attempt_id"], "PREPARED", held=hold_reason,
                                          held_reset_epoch=hold_reset)
            jobs_mod.set_phase(self.layout, rec["attempt_id"], "PREPARED", deferred_until=0, deferred_lane=None)
        # The one gate: decision, capacity, limits and ownership — for every launch path alike. A refused
        # record stays PREPARED and is retried by reconcile() each iteration; the reason is recorded once per change.
        kind = job_kind
        try:
            task = None if conversation else tasks_mod.load(self.layout, rec["task_id"])
        except tasks_mod.TaskError:                           # record without a readable task: owns nothing, still gated
            task = None
        running = [r for r in jobs_mod.open_records(self.layout)
                   if r["phase"] in gate.ACTIVE_PHASES and r["attempt_id"] != rec["attempt_id"]]
        reset_epoch = None
        try:
            reason = gate.check(self.layout, task, rec["adapter"], kind, running, role=self._agent_role(rec, kind))
        except CapacityDeferred as exc:
            # gate.check raises rather than flattening this one reason to a string: reset_epoch is the datum
            # that bounds the hold, and it travels with the record so a later idle check can tell a capacity
            # wait that will clear on its own from one that never will (alert_if_idle reads it back).
            reason, reset_epoch = f"capacity: {exc}", exc.reset_epoch
        if reason:
            if rec.get("held") != reason:
                tasks_mod.log(self.layout, "launch_held", "loop", task=rec["task_id"], attempt=rec["attempt_id"], reason=reason)
            return jobs_mod.set_phase(self.layout, rec["attempt_id"], "PREPARED", held=reason, held_reset_epoch=reset_epoch)
        # Captured before the reset below rebinds `rec` to a record whose `held` is already None - every
        # later refusal in this method compares against this, not against `rec.get("held")`, so each one still
        # logs once per reason, not once per turn for as long as the same refusal repeats.
        prior_held = rec.get("held")
        if prior_held:
            rec = jobs_mod.set_phase(self.layout, rec["attempt_id"], "PREPARED", held=None, held_reset_epoch=None)
        lease_name = leases.lease_name_for(self.layout, bool(rec.get("gpu")), rec.get("claim"))
        if lease_name and not leases.resource_lease(self.layout, lease_name).acquire(wait_s=0):
            # gate.lease_blocked() already peeked this a moment ago; taking it for real happens only here, right
            # before submit(), so a job that never reaches this line never claims a lease gate.check() did not mean.
            reason = f"{lease_name} lease unavailable: another project holds it"
            if prior_held != reason:
                tasks_mod.log(self.layout, "launch_held", "loop", task=rec["task_id"], attempt=rec["attempt_id"], reason=reason)
            return jobs_mod.set_phase(self.layout, rec["attempt_id"], "PREPARED", held=reason)
        if not conversation and job_kind not in (diagnosis_mod.KIND, "plan_review"):   # a diagnosis or a plan_review judges a BLOCKED task
            try:
                self._ensure_in_progress(rec["task_id"], f"launch {rec['attempt_id']} via {rec['adapter']}", kind=job_kind)
            except tasks_mod.TaskError as exc:
                # The task file itself is unreadable (an editor's mid-write save, most likely on an active
                # task - exactly this one). load_all()'s own turn scan already reports and dedupes the owner
                # item; this record is simply held until the file is readable again, the same shape gate.check's
                # own held branch above uses, rather than spending the loop's error budget on a bad input file.
                # Run only after the one gate and the GPU lease both pass: a refused launch must never flip a
                # FAILED/BLOCKED task's status when nothing is actually about to run.
                reason = f"task file unreadable: {exc}"
                if prior_held != reason:
                    tasks_mod.log(self.layout, "launch_held", "loop", task=rec["task_id"], attempt=rec["attempt_id"], reason=reason)
                return jobs_mod.set_phase(self.layout, rec["attempt_id"], "PREPARED", held=reason)
        attempts = int(rec.get("launch_attempts", 0)) + 1
        jobs_mod.set_phase(self.layout, rec["attempt_id"], "PREPARED", launch_attempts=attempts)
        if attempts > 2:
            jobs_mod.set_phase(self.layout, rec["attempt_id"], "FAILED", error="launch attempted twice without obtaining a handle")
            if conversation:
                conversations_mod.fail(self.layout, rec, "launch attempted twice without obtaining a handle")
            else:
                tasks_mod.set_status(self.layout, rec["task_id"], TaskStatus.FAILED, actor="loop",
                                     note=f"{rec['attempt_id']}: launch attempted twice without a handle (submit error or repeated crash)")
            return rec
        runtime.heartbeat(self.layout, "RUNNING", busy=rec["attempt_id"])   # synchronous adapters may take a while
        try:
            handle = ad.submit(rec["spec"])
        except CapacityDeferred as exc:                       # no model was launched; not an attempt
            lane = self.home_lane(rec) if isinstance(exc, LaneUnavailable) else None
            if lane:
                return self.reroute(rec, lane, str(exc))
            # deferred_lane: the lane, not the clock, gates this record, so lane_ready() may release it early.
            rec = jobs_mod.set_phase(self.layout, rec["attempt_id"], "PREPARED", launch_attempts=attempts - 1,
                                     deferred_until=exc.reset_epoch, deferred_reason=str(exc),
                                     deferred_lane=isinstance(exc, LaneUnavailable) or None)
            tasks_mod.log(self.layout, "capacity_deferred", "loop", task=rec["task_id"], attempt=rec["attempt_id"], until=exc.reset_epoch)
            return rec
        except Exception as exc:                              # noqa: BLE001 - nothing launched: the attempt fails here
            self._adapter_failed(rec, "submit", exc)
            return jobs_mod.read(self.layout, rec["attempt_id"])
        rec = jobs_mod.set_phase(self.layout, rec["attempt_id"], "SUBMITTED", handle=handle, submitted=now_iso())
        tasks_mod.log(self.layout, "job_submitted", "loop", task=rec["task_id"], attempt=rec["attempt_id"], adapter=rec["adapter"])
        return rec

    def _expand_artifacts(self, patterns: list[str]) -> tuple[list[str], list[str]]:
        """Glob-expand artifact patterns relative to the root; returns (files, patterns_without_match)."""
        files, missing = [], []
        for pat in patterns:
            matches = sorted(p for p in self.layout.root.glob(pat) if p.is_file()) if any(ch in pat for ch in "*?[") else \
                      ([self.layout.root / pat] if (self.layout.root / pat).is_file() else [])
            if matches:
                files += [str(m.relative_to(self.layout.root).as_posix()) for m in matches]
            elif (self.layout.root / pat).is_dir():                 # a directory never matches: say so, not "missing"
                missing.append(f"{pat} (a directory — the task contract must name files or a glob)")
            else:
                missing.append(pat)
        return sorted(set(files)), missing

    def _before_manifest(self, rec: dict) -> dict | None:
        run_dir = (rec.get("spec") or {}).get("run_dir")
        if not run_dir:
            return None
        p = Path(run_dir) / "before_manifest.json"
        return read_json(p) if p.exists() else None

    def _authority_before(self, rec: dict) -> dict | None:
        run_dir = (rec.get("spec") or {}).get("run_dir")
        if not run_dir:
            return None
        p = Path(run_dir) / "authority_before.json"
        return read_json(p) if p.exists() else None

    def _resolved_conditions(self, rec: dict) -> dict | None:
        """The dispatch-time conditions record beside this attempt's own before_manifest.json, or None when it
        is missing or unreadable (an old attempt from before this record existed, or a corrupted file) — caught
        explicitly, unlike `_before_manifest`'s own bare read, because a missing conditions record must fall
        back to the live configuration and say so (verify.conditions_or_fallback), never raise and never pass
        silently on whatever the file last held."""
        run_dir = (rec.get("spec") or {}).get("run_dir")
        if not run_dir:
            return None
        p = Path(run_dir) / "conditions.json"
        if not p.exists():
            return None
        try:
            return read_json(p)
        except (OSError, ValueError):
            return None

    def _record_digest_problem(self, rec: dict) -> str | None:
        """None when this attempt's three dispatch-time run-directory records still match the digest
        `record_digests` took of them at dispatch, or when this record is bound to carry none. Otherwise the
        one mismatch found, naming the record and what is wrong with it, for the caller to fold into a refusal
        before `verify_mod.verify` ever reads the (possibly forged) record itself.

        `record_digests` missing from the job record entirely (not merely empty) is read as "nothing was owed"
        only when none of `RECORD_DIGEST_FILES` exists under this run directory either — a job kind that never
        wrote any of them (review, diagnosis, a pre-attempt-model record), never the live risk this check
        exists for. One that DOES hold at least one of the three, with no digest block to check it against, is
        bound by `jobs.prepare`'s own `created` dispatch timestamp (the job record form at this head carries no
        framework-version field): before `RECORD_DIGESTS_SINCE` it predates the field and is read exactly as it
        always was, no migration owed before the loop may start; at or after it, the absence is itself the
        shape a bypass would produce, and is refused."""
        run_dir = (rec.get("spec") or {}).get("run_dir")
        digests = rec.get("record_digests")
        if digests is None:
            has_records = run_dir and any((Path(run_dir) / name).exists() for name in verify_mod.RECORD_DIGEST_FILES)
            if not has_records or _epoch(rec.get("created") or "") < _epoch(RECORD_DIGESTS_SINCE):
                return None
            return ("this attempt's own job record carries no record_digests block for the run-directory "
                    "records it does hold, and was created at or after the release that always writes one")
        mismatches = verify_mod.record_digest_mismatches(run_dir, digests)
        return mismatches[0] if mismatches else None

    def _revert_residue(self, task_id: str, residue: dict[str, dict], run_dir: str | None) -> None:
        """Restore the unowned paths a rejected attempt changed, now, before the retry's
        own baseline is taken, so a rejection's own cleanup is never itself charged as an undeclared write.
        Nothing is deleted: the path's current content is quarantined under
        `<run dir>/undeclared/<path>` first — moved there when the attempt created the path, copied there when it
        changed one that already existed — so the owner can audit and undo every action. A path is restored only
        when `git`'s own content for it at HEAD hashes to the `before` digest the snapshot recorded (never guessed
        at); a link, a directory, a file above LARGE_FILE_BYTES, one git cannot account for, or one a quarantine/
        restore OSError hit is left exactly as found instead — one reason string per cause (not one blended
        sentence), because the next attempt will otherwise fail on something it cannot fix. A quarantine/restore
        OSError raised after a move, copy, write or unlink already happened (the created-path move in particular,
        which takes the path out of the tree before the error can strike) is put back to the content it held
        before this call, so "left exactly as found" stays true of it too; only when that put-back itself fails
        does the reason say the path's state is no longer known, rather than call it found regardless.

        Each restore is itself a supervisor write into the working tree, at a path outside the rejected attempt's
        owned roots — exactly the paths a second, concurrently writing task's own verification also scans and is
        not excused on (its `ignore` only covers the roots another job *owns*, never a stranger's residue). Left
        unrecorded, this write re-creates the class of repair this residue revert itself is: a rejection of one attempt inside another's
        verification window would charge that attempt for the revert. So the current content is read and the
        transition recorded through `verify.record_own_write()` — which can now express a deletion (`after=None`)
        as well as a replacement — before the quarantine copy and the restore/unlink, per that function's own
        contract (a crash between the record and the write leaves a transition nothing took, never one blamed on
        an agent). The quarantine copy itself is not recorded: it is written under the run directory, which
        `repo_manifest`'s `EXCLUDED_DIRS` already prunes from every scan, so no concurrent verification ever sees
        it. After each filesystem write this re-reads what was just written and compares it to the bytes it was
        meant to hold; a mismatch is folded into the same "a quarantine or restore error" case as an `OSError`,
        since a silently truncated copy or restore is exactly that kind of failure with no exception raised.

        Which case gets which record. A path that *was* reverted: one
        `residue_reverted` event carrying both of the snapshot's digests and the quarantine location, and its name
        in one note on the task — and no owner item, because an automatic repair that files an inbox item against
        itself is not a repair. A path left exactly as found: its own reason in that task's "not reverted" note and
        one deduped owner decision item, and no `residue_reverted` event, because a half-repair is not silently
        called a repair. A third case, checked first and independent of everything above: a path whose current
        content already equals what HEAD holds right now, AND whose own-writes ledger holds a `checkpoint`
        edge that chains this residue entry's own `before` digest through to that exact content, needs no
        repair at all (concurrent-checkpoint residue) — one `residue_left_explained` log line and nothing else;
        it is neither this attempt's residue to revert nor, because it is explained rather than merely
        unresolved, the owner's problem. The ledger gate here is load-bearing, and the chain through it: bytes
        matching HEAD on their own are not proof a checkpoint produced them — an attempt's own `git checkout`/
        `stash` undoing a stranger's dirty, uncommitted edit lands on the same bytes with no checkpoint involved
        at all, and must still fall through to an ordinary "left, with an owner item" case rather than being
        waved through as explained; and a checkpoint of some *other* edit of this same path, whose own edge never
        reaches this entry's own `before`, must not explain it either — a stale ledger entry from an earlier,
        unrelated checkpoint of the same path is exactly that case. A fourth, narrower case:
        the snapshot's own `before` says the path was missing (the attempt's baseline predates it), yet HEAD
        holds content there anyway and the third case's disk/HEAD check has already failed (so this attempt, or
        something after it, wrote something else on top). Since a rejected attempt is never itself checkpointed,
        the only way history can hold a path no baseline saw is another task's checkpoint landing after this
        baseline was taken; the created-path branch below, left to run, would read that as "the attempt made
        this" and delete tracked, accepted work by the same unlink it uses for a path that really is the
        attempt's own litter. Caught before it gets there and left exactly as found, with its own reason and
        owner item like any other path this mechanism cannot account for — never silently repaired, because
        there is no `before` digest to repair it *to* without guessing."""
        root = self.layout.root
        quarantine = Path(run_dir) / "undeclared" if run_dir else None
        reverted: list[tuple[str, str | None, str | None]] = []
        left: list[tuple[str, str]] = []
        for rel, entry in residue.items():
            before_e, after_e = entry.get("before") or {}, entry.get("after") or {}
            path = root / rel
            head_now = self._git_blob_at_head_now(rel)
            if head_now is GIT_UNAVAILABLE:
                # git itself could not be answered (an OSError, a timeout), not "no such path at HEAD" - the
                # one case `_git_blob_at_head_now` now tells apart from an ordinary miss. Nothing below this
                # point can be decided without git, least of all the created-path branch's delete/move; treated
                # exactly like any other path this mechanism cannot account for.
                left.append((rel, "a path git cannot account for"))
                continue
            try:
                disk_now = path.read_bytes() if path.is_file() else None
            except OSError:
                disk_now = None
            disk_now_e = {"kind": "file", "sha256": hashlib.sha256(disk_now).hexdigest()} if disk_now is not None else {}
            if (head_now is not None and disk_now == head_now
                    and verify_mod.own_write_checkpoint_explains(self.layout, rel, before_e, disk_now_e)):
                # "current content matches HEAD" is self-explanatory only when a checkpoint edge chains THIS
                # residue entry's own `before` through to that exact content - never merely because the bytes
                # happen to agree with HEAD for some other reason (an attempt's own `git checkout`/`stash`
                # resetting a stranger's dirty, uncommitted work back to what HEAD already held is exactly that
                # other reason; a stale edge left by an earlier, unrelated checkpoint of the same path is
                # another) and must still be reported, not waved through as explained. Reverting a path a real
                # checkpoint explains (to this residue entry's own `before`, which can be older than that
                # checkpoint) would destroy another task's already-accepted work; leaving it untouched never
                # needs a quarantine, is never this attempt's own residue to answer for, and is nobody's
                # decision to make - so it opens no owner item on its own.
                tasks_mod.log(self.layout, "residue_left_explained", "loop", task=task_id, path=rel,
                              reason="current content matches HEAD (a checkpoint's own ledger entry)")
                continue
            if quarantine is None:
                left.append((rel, "no run directory to quarantine the current content into"))
                continue
            kinds = {before_e.get("kind"), after_e.get("kind")}
            if kinds - {None, "missing", "file"}:
                reason = "a file above LARGE_FILE_BYTES" if "large" in kinds else "a link or a directory"
                left.append((rel, reason))             # not this mechanism's to restore
                continue
            if before_e.get("kind") in (None, "missing") and head_now is not None:
                # The baseline that produced this residue entry recorded no path here - but HEAD now holds
                # content at `rel` anyway, and the disk/HEAD guard above already ruled out "they agree". The
                # only way history can hold a path a baseline never saw is a checkpoint that committed it after
                # this attempt's own baseline was taken (this attempt itself was never checkpointed - a
                # rejected delivery never is); treating it as "the attempt created this" and unlinking it, as
                # the created-path branch below would, deletes another task's accepted, committed work. The
                # baseline is stale for this path: it is left exactly as found, same as any other path the
                # revert cannot account for.
                left.append((rel, "a path a checkpoint committed after this attempt's baseline"))
                continue
            content = None
            if before_e.get("kind") == "file":
                content = self._git_blob_at_head(rel, str(before_e.get("sha256") or ""))
                if content is None:
                    left.append((rel, "a path git cannot account for"))   # never guessed at
                    continue
            current = None
            mutated = False                         # set just before a move/copy/unlink/write starts, not after
                                                      # it returns, so a failure inside the call still counts
            try:
                current = path.read_bytes() if path.exists() else None
                verify_mod.record_own_write(self.layout, rel, before=current, after=content, actor="loop",
                                            why=f"residue revert for {task_id}")
                if current is not None:
                    dest = quarantine / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    mutated = True              # set before the move/copy, not after: a failure inside it
                    if before_e.get("kind") in (None, "missing"):
                        path.replace(dest)          # the attempt created it: moved, nothing is deleted
                    else:
                        shutil.copy2(path, dest)    # the attempt changed it: copied before the restore
                    if dest.read_bytes() != current:
                        raise OSError("quarantine copy does not match the content it was meant to hold")
                if content is None:                 # before == missing: restoring means the path does not exist
                    if path.exists():
                        mutated = True               # set before the unlink, not after
                        path.unlink()
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    mutated = True                   # set before the write, not after: a partial write still counts
                    path.write_bytes(content)
                    if path.read_bytes() != content:
                        raise OSError("restored content does not match the content it was meant to hold")
            except OSError:
                # a failure before any mutation already leaves the path exactly as found; a failure after one
                # (the created-path move, in particular, already took the path out of the tree) is put back to
                # `current` before this is called "found" rather than described wrongly.
                if mutated and not _restore_current_bytes(path, current):
                    reason = ("a quarantine or restore error, and the path could not be put back as it stood "
                              "before the revert")
                    left.append((rel, reason))
                else:
                    left.append((rel, "a quarantine or restore error"))
                continue
            reverted.append((rel, before_e.get("sha256"), after_e.get("sha256")))
        for rel, before_sha, after_sha in reverted:
            tasks_mod.log(self.layout, "residue_reverted", "loop", task=task_id, path=rel,
                          before_sha256=before_sha, after_sha256=after_sha,
                          quarantine=(quarantine / rel).as_posix() if quarantine else None)
        if reverted and quarantine is not None:    # a revert needs a quarantine: with no run directory nothing moves
            tasks_mod.add_note(self.layout, task_id,
                               f"residue reverted ({', '.join(rel for rel, _, _ in reverted)}); the content found "
                               f"there is quarantined under {quarantine.as_posix()}", actor="loop")
        if left:
            by_reason: dict[str, list[str]] = {}
            for rel, reason in left:
                by_reason.setdefault(reason, []).append(rel)
            tasks_mod.add_note(self.layout, task_id, f"residue not reverted ({_residue_reasons(by_reason)})",
                               actor="loop")
            self._notify_residue_left(task_id, by_reason)

    def _notify_residue_left(self, task_id: str, by_reason: dict[str, list[str]]) -> None:
        """A path left exactly as found needs an owner decision, because
        the next attempt will otherwise fail on something it cannot fix. One deduped item per (task, this exact set
        of left paths) — not one per rejection, so a retry rejected again for the same untouched residue does not
        stack a second identical question (the login-required notice, `_notify_login_required`, is the same shape).
        The item names each path under its own reason, as the task note does: the reason is the thing the owner has
        to act on, and it is this item, not the note, that the Limits row exists to route."""
        key = sorted(rel for paths in by_reason.values() for rel in paths)
        if any(i.get("task_id") == task_id and (i.get("residue_left") or []) == key
               for i in inbox_mod.open_items(self.layout, "owner")):
            return
        summary, detail = inbox_mod.fit(
            f"{task_id}'s rejected delivery left {len(key)} unowned path(s) exactly as found — "
            f"{_residue_reasons(by_reason)}. "
            "The next attempt will fail on this residue unless it is cleared by hand.")
        try:
            inbox_mod.create(self.layout, for_role="owner", subject=f"Residue left on {task_id}",
                             summary=summary, detail=detail, kind="question", from_="loop", task_id=task_id,
                             extra={"residue_left": key})
        except inbox_mod.InboxFull:
            tasks_mod.log(self.layout, "inbox_full", "loop", reason="residue_left", task=task_id)

    def _git_blob_at_head(self, rel: str, before_sha256: str) -> bytes | None:
        """`rel`'s content at HEAD, gated on its own digest matching `before_sha256` — the snapshot's own claim about
        what the path held before the rejected attempt touched it. None when git has no such path, the read fails,
        or the content does not hash to the digest the snapshot recorded: a restore never guesses."""
        import hashlib
        import subprocess
        try:
            proc = subprocess.run(["git", "-C", str(self.layout.root), "show", f"HEAD:{rel}"],
                                  capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            return None
        content = proc.stdout
        if hashlib.sha256(content).hexdigest() != before_sha256:
            return None
        return content

    def _git_blob_at_head_now(self, rel: str) -> bytes | None:
        """`rel`'s content at HEAD right now, whatever it is - unlike `_git_blob_at_head`, not gated on matching
        any particular digest: this asks "is the path's current content already explained by git history", not
        "does history still hold what a snapshot once recorded". `None` when git ran and reports no such path
        there; `GIT_UNAVAILABLE` when git itself could not be asked (an OSError, a SubprocessError, the timeout) -
        a distinct result, never folded into `None`: a caller that read "git could not run" as "no such path"
        would treat a checkpoint-created path the same as one this attempt genuinely invented, and delete it."""
        import subprocess
        try:
            proc = subprocess.run(["git", "-C", str(self.layout.root), "show", f"HEAD:{rel}"],
                                  capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.SubprocessError):
            return GIT_UNAVAILABLE
        return proc.stdout if proc.returncode == 0 else None

    def _concurrent_owned(self, rec: dict) -> tuple[str, ...]:
        """`concurrent_owned_roots` for one job record: the window opens when the attempt was created."""
        return concurrent_owned_roots(self.layout, rec["task_id"], str(rec.get("created") or ""))

    def _notify_login_required(self, layout: Layout, engine: str | None, until: float, error: str) -> None:
        """A credential only the owner can renew. One deduped item per engine per login
        window - not one per failed attempt, since mark_login_failed() moves `until` forward on every call and
        fingerprinting on it would stack one item per failure. Every branch of _lane_login_failed calls this
        alike (review / fallback reroute / no-fallback wait), so a role with a fallback configured no longer
        spends the Claude subscription silently once Codex's free month lapses. A full owner inbox must never
        turn this token-free notification into anything that touches the attempt budget.

        The dedupe only ever matches an item that named this `engine` by itself: with `engine` None (an
        adapter with no `engine` of its own), `.get("login_engine")` returns None for any ordinary item that
        never carried the key at all, and `None == None` would silently swallow this notice behind whatever
        unrelated question the owner already had open."""
        if engine is not None and any(i.get("login_engine") == engine for i in inbox_mod.open_items(layout, "owner")):
            return
        summary, detail = inbox_mod.fit(
            f"{engine or 'a lane'} reports it is not logged in; dispatch to it waits (or hands over to the "
            f"configured fallback) until the credential is renewed. Run the login the error names, on the "
            f"workstation, to clear this. {error}")
        try:
            inbox_mod.create(layout, for_role="owner", subject=f"Login needed: {engine or 'lane'}",
                             summary=summary, detail=detail, kind="question", from_="loop",
                             extra={"login_engine": engine, "login_until": until})
        except inbox_mod.InboxFull:
            tasks_mod.log(layout, "inbox_full", "loop", reason="login_required", engine=engine)

    def _lane_login_failed(self, rec: dict, result: Result, kind: str) -> None:
        """The lane's own login failed (adapters' AUTH_FAILURE_RE, matched only against
        diagnostics - stderr, system/error events - never a model's ordinary answer, so a real failure or an
        answer that merely mentions a login never reaches here). Unavailable, not failed: mark the engine so
        every capacity.require() caller (review.lane_for, gate.check, scheduler.plan) treats it exactly like a
        measured usage window, then hand off with no attempt spent, and tell the owner a credential needs
        renewing - once per engine per login window, whichever branch below is taken.
        A review just closes: pending()/dispatch_reviews() redispatch it next tick and lane_for() resolves the
        fallback itself (or returns None, token-free, exactly as a capacity-deferred review already does with
        none). A delivery with a configured fallback reroutes to it with the fallback's own model/effort and the
        same-vendor flag; a diagnosis with one reroutes keeping its own kind, prompt and diag_* extras
        (reroute()'s `kind` parameter); with none, either waits on the same lane through the ordinary
        continuation path - the same one an ordinary capacity deferral already uses.

        An adapter with no `engine` (REGISTRY is a plugin surface; the two shipped CLI adapters both have one)
        is treated the same as 'no fallback configured' rather than asked about through `lane_for(primary=...)`:
        that call's own capacity check is skipped whenever `engine` is falsy (review.py), so it would simply
        hand the adapter_name straight back - rerouting the job right back to the lane that just refused it,
        with nothing marked unavailable and no deferral."""
        layout = self.layout
        task_id = rec["task_id"]
        engine = getattr(REGISTRY.get(rec["adapter"]), "engine", None)
        until = capacity.mark_login_failed(layout, engine, result.error) if engine else time.time() + 900
        spec = rec.get("spec") or {}
        role = rec.get("review_role") or rec.get("diag_role") or spec.get("role") or tasks_mod.load(layout, task_id).owner_role
        tasks_mod.log(layout, "lane_login_required", "loop", task=task_id, attempt=rec["attempt_id"],
                      adapter=rec["adapter"], role=role, error=result.error, until=until)
        self._notify_login_required(layout, engine, until, str(result.error))
        if kind == "review":
            jobs_mod.set_phase(layout, rec["attempt_id"], "DONE", result="DEFERRED", finished=now_iso(),
                               error=result.error, login_required=True)
            return
        if not engine:
            return self.requeue(rec, Result(status="DEFERRED", error=result.error, reset_epoch=until,
                                            raw={"measured_window": True}), "login required")
        try:
            lane, overrides, same_vendor = review_mod.lane_for(layout, role, primary=rec["adapter"])
        except CapacityDeferred as exc:
            return self.requeue(rec, Result(status="DEFERRED", error=result.error, reset_epoch=exc.reset_epoch,
                                            raw={"measured_window": True}), "login required")
        # Reached only via lane_for()'s own fallback branch: mark_login_failed() just made `require()` raise for
        # this engine, so a normal return here (not the `except CapacityDeferred` above) can only be the fallback
        # tuple - `same_vendor` (True or False, the flag's actual value) is therefore always this reroute's own,
        # matching dispatch_delivery()/review.dispatch() (never absent on a fallback dispatch, whatever the
        # fallback's own vendor turns out to be).
        extra = {"same_vendor": same_vendor}
        self.reroute(rec, lane, f"login required ({result.error})", job_overrides=overrides, extra=extra, kind=kind)

    def ingest(self, rec: dict, result: Result) -> None:
        """Turn an adapter Result into task records, then advance(). A delivery job gets a delivery (digest over
        artifacts) and a verification record (supervisor.verify); a review job gets a review record (supervisor.review).
        Either kind of substantive failure hands off to supervisor.escalation for the retry/issue decision."""
        task_id = rec["task_id"]
        kind = (rec.get("spec") or {}).get("kind", "delivery")
        # `settle()` already wrote the "dying" prefix onto `result.error`
        # once `collect()` found the process gone, so this is the one place `ingest()` can tell a claim's holder
        # died from an ordinary finish, without a second liveness check of its own.
        release_reason = "dead" if isinstance(result.error, str) and result.error.startswith("lost:") else None
        if kind == "conversation":
            # No Task backs a thread and no retry chain applies (supervisor.conversations.ingest handles COMPLETE/
            # DEFERRED/FAILED itself, straight into the thread file) — bypass the delivery/review machinery below.
            conversations_mod.ingest(self.layout, rec, result)
            jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result=result.status, finished=now_iso())
            tasks_mod.log(self.layout, "job_done", "loop", task=task_id, attempt=rec["attempt_id"], result=result.status, error=result.error)
            return
        try:
            terminal = tasks_mod.load(self.layout, task_id).status in TERMINAL
        except tasks_mod.TaskError:
            terminal = False
        if terminal:
            # the task was cancelled (or owner-force-completed) after this job was dispatched - tasks.set_status
            # already tried to retire it; reaching a result here means the race window between that write and this
            # one. Record the result on the job alone: no delivery, verification, review or diagnosis for a task
            # that is already done.
            jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result=result.status, finished=now_iso(),
                               error=result.error, release_reason=release_reason)
            tasks_mod.log(self.layout, "job_done", "loop", task=task_id, attempt=rec["attempt_id"], result=result.status,
                          error=result.error, terminal_task=True)
            return
        job_outcome = commands_mod.outcome_for_job(self.layout, rec["attempt_id"])
        if job_outcome == "pending":
            # The job itself finished, but a command it queued (SUPERVISOR_ATTEMPT at submit time) has not been
            # applied yet: declaring this result done now would complete the task before its own queued work is
            # known to have worked. Leave the record open; collect() is idempotent and tries again next turn.
            return
        if isinstance(job_outcome, dict):
            # One of the job's own queued commands failed after the job itself returned; nothing else saw that
            # (the owner item an interactive-less failure needs is opened in commands.apply_all). The job's result
            # fails with the command's own error instead of whatever the job otherwise reported.
            tasks_mod.log(self.layout, "job_command_failed", "loop", task=task_id, attempt=rec["attempt_id"],
                          command=job_outcome.get("kind"), error=job_outcome.get("error"))
            result = Result(status="FAILED", error=f"{job_outcome.get('kind')} failed: {job_outcome.get('error')}")
        if kind not in (diagnosis_mod.KIND, "plan_review"):
            try:
                self._ensure_in_progress(task_id, f"ingest {rec['attempt_id']}", kind=kind)
            except tasks_mod.TaskError:
                # The task file turned unreadable while this job ran (e.g. the job itself wrote a broken
                # document before returning). Close the record with the result that did arrive, the same shape
                # the terminal-task branch above already uses, rather than raising past once().
                jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result=result.status, finished=now_iso(),
                                   error=result.error, release_reason=release_reason)
                tasks_mod.log(self.layout, "job_done", "loop", task=task_id, attempt=rec["attempt_id"], result=result.status,
                              error=result.error, task_unreadable=True)
                return
        if result.status == "FAILED" and str(result.error or "").startswith("login_required:"):
            return self._lane_login_failed(rec, result, kind)
        run_dir = (rec.get("spec") or {}).get("run_dir")
        if result.status == "DEFERRED":
            return self.requeue(rec, result, "capacity limit")
        timed_out = (result.raw or {}).get("timeout") if result.status == "FAILED" else None
        # A `process`-lane hard-cap stop on a declared-resumable job
        # (`adapters.process._time_out`'s own `raw["resumable"]`) is a continuation too, never a spent attempt --
        # an idle stop on that lane stays a failure, so only `timed_out == "cap"` ever carries the flag at all.
        resumable_cap = (timed_out == "cap" and bool((result.raw or {}).get("resumable"))
                        and rec.get("adapter") not in gate.MODEL_LANES)
        if timed_out and (rec.get("adapter") in gate.MODEL_LANES or resumable_cap) and kind != self.VERIFY_KIND:
            # 1.7.0: a session stopped by its time limit (supervisor.timeouts) was busy or stalled, not wrong — a
            # fresh session continues from its HANDOFF.md instead of spending a revision.
            return self.requeue(rec, result, "time limit (hard cap)" if timed_out == "cap" else "time limit (idle)")
        # A BLOCKED result is never a handoff, whatever HANDOFF.md's first line says: the worker said it cannot
        # proceed, not that it ran out of room, and re-sending the same brief into the same environment reproduces
        # the same block -- it is routed as any other BLOCKED result is, below.
        if result.status == "PARTIAL" and run_dir and handoff.incomplete(Path(run_dir)):
            return self.requeue(rec, result, "time limit handoff" if _handoff_reason(run_dir) == "time limit" else "capacity handoff")
        if kind == "review":
            review_mod.ingest(self, rec, result)
        elif kind == diagnosis_mod.KIND:
            if diagnosis_mod.ingest(self, rec, result) is None:
                return      # diagnosis.ingest() already closed the record itself (task file unreadable)
        elif kind == "plan_review":
            plans_mod.ingest_plan_review(self, rec, result)
        elif kind == self.VERIFY_KIND:
            self.ingest_verify(rec, result)
        else:
            task = tasks_mod.load(self.layout, task_id)
            # The contract is the floor: every declared artifact is expected whatever the worker reports;
            # a worker may add deliverables, never narrow the list.
            patterns = list(dict.fromkeys(list(task.artifacts) + list(result.artifacts or [])))
            files, missing = self._expand_artifacts(patterns)
            rendered = verify_mod.excluded_files(self.layout)      # built-in and plugin views (one set, not two unioned)
            volatile = [f for f in files if tasks_mod.volatile_state(f) or f in rendered]
            if volatile:                                           # the store/projections change on every tick: never an
                files = [f for f in files if f not in volatile]    # artifact, never a frozen review input
                tasks_mod.log(self.layout, "artifacts_dropped", "loop", task=task_id, dropped=volatile,
                              reason="state/ and rendered projections are not deliverables")
            in_run_dir = [f for f in files if f == "runs" or f.startswith("runs/")]
            if in_run_dir:                                          # a run's own evidence (handoff, logs), never a
                files = [f for f in files if f not in in_run_dir]  # deliverable — admitting it would make ownership
                tasks_mod.log(self.layout, "artifacts_dropped", "loop", task=task_id, dropped=in_run_dir,
                              reason="run-directory files are evidence, not deliverables; cite them in notes")
            try:
                dg = digest_of(manifest([self.layout.root / a for a in files], root=self.layout.root)) if files else digest_of({"attempt": rec["attempt_id"]})
            except ValueError as exc:
                dg, result = digest_of({"attempt": rec["attempt_id"]}), Result(status="FAILED", error=f"manifest: {exc}")
            findings_response = [r for r in (result.raw or {}).get("findings_response") or [] if isinstance(r, dict)]
            tasks_mod.record_delivery(self.layout, task_id, dg, actor="loop", result=result.notes or None,
                                      findings_response=findings_response or None, paths=files)
            if result.status == "COMPLETE" and not missing:
                # a model lane must show its work: the brief asks for the commands it ran
                # (packets.result_contract_delivery(layout, task)), and a task that declares tests is not verified
                # without them. Deterministic adapters (python/process/...) declare no tests and are judged on
                # their artifacts.
                model_lane = rec["adapter"] in gate.MODEL_LANES
                tracked = verify_mod.as_job(self.layout) and "process" in REGISTRY
                digest_problem = self._record_digest_problem(rec)
                if digest_problem:
                    # Refused here, before the (possibly forged) record is ever read for real: a record this
                    # attempt could itself write is never trusted once it disagrees with the digest taken of
                    # it at dispatch. The owner re-dispatches the attempt; a planner that sees this repeat
                    # across attempts should treat the task as needing a fresh run directory, not a retry.
                    outcome = verify_mod.Outcome(
                        False, "a dispatch-time run-directory record no longer matches what was recorded at "
                              f"dispatch ({digest_problem}); re-dispatch this attempt rather than trust a "
                              "record the attempt itself could write")
                else:
                    outcome = verify_mod.verify(self.layout, task, files, (result.raw or {}).get("tests") or [],
                                                self._before_manifest(rec),
                                                require_tests=task.requires_commands(model_lane),
                                                ignore=self._concurrent_owned(rec),
                                                checks=[c.model_dump() for c in task.checks], run_commands=not tracked,
                                                conditions=self._resolved_conditions(rec))
                    authority_before = self._authority_before(rec)
                    if outcome.ok and authority_before:
                        surface_violations = verify_mod.authority_surface_violations(
                            self.layout, authority_before.get("snapshot") or {}, authority_before.get("since_offset") or 0)
                        if surface_violations:
                            outcome = verify_mod.Outcome(
                                False, "an authority surface changed during the attempt with nothing in the "
                                      "command queue's own record explaining it: " + ", ".join(surface_violations))
                if outcome.ok and outcome.report.get("pending_commands"):
                    # the file checks passed now; the commands run in a tracked process job so the loop stays
                    # responsive and PAUSE/DRAIN/STOP apply while tests run. Verification is recorded when it returns.
                    # `command_write_before`/`command_write_ignore`/`command_write_started` carry this call's own
                    # pre-command baseline, the concurrent-ownership excuse it had, and when it opened that window,
                    # so the job's post-command scan judges the same window the inline path would have - and can
                    # re-ask who owns what at the far end of it, which only the job itself is there to see.
                    self.dispatch_verify(task, rec, dg, outcome.report["pending_commands"], outcome.report.get("fixed") or [],
                                         outcome.report.get("command_write_before"), outcome.report.get("command_write_ignore") or [],
                                         outcome.report.get("command_write_started") or "", outcome.report.get("conditions"))
                    jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result=result.status, finished=now_iso())
                    tasks_mod.log(self.layout, "job_done", "loop", task=task_id, attempt=rec["attempt_id"], result=result.status,
                                  error=result.error, verification="pending")
                    return
            else:
                head = result.error or f"status {result.status}" + (f"; missing: {', '.join(missing)}" if missing else "")
                report = worker_report(result, run_dir, lane_adapter=rec["adapter"]) if result.status != "COMPLETE" else ""
                outcome = verify_mod.Outcome(False, head + (f"\n\nWorker report:\n{report}" if report else ""))
            self.record_outcome(task_id, dg, outcome, rec, substantive=result.status == "COMPLETE",
                                worker_status=result.status, worker_raw=result.raw)
        jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result=result.status, finished=now_iso(),
                           release_reason=release_reason)
        # A review's own verdict (ACCEPT/REVISE/REJECT/BLOCKED), not the adapter Result status REVIEW_STATUS
        # (adapters/claude_cli.py) collapsed it onto for the retry/escalation decision - that mapping sends
        # REVISE and REJECT alike to PARTIAL, so the log line told neither apart from the other, or from any
        # other PARTIAL worker report, once it simply reused the same collapsed value here.
        logged_result = (result.raw or {}).get("verdict") if kind == "review" else None
        # A job-authored result.json (process.ProcessAdapter.parse_result) carries the adapter's own
        # captured exit code only in memory otherwise - the one place `_process_failure_retryable` never reads
        # it (it returns on `job_authored` first). Logged here so a human auditing a deterministic failure can
        # see the exit code the adapter actually observed, not just that the job decided its own outcome.
        exit_code = (result.raw or {}).get("exit_code") if isinstance(result.raw, dict) else None
        tasks_mod.log(self.layout, "job_done", "loop", task=task_id, attempt=rec["attempt_id"],
                      result=logged_result or result.status, error=result.error,
                      **({"exit_code": exit_code} if exit_code is not None else {}))

    def record_outcome(self, task_id: str, dg: str, outcome, rec: dict, substantive: bool, event: str | None = None,
                       worker_status: str | None = None, worker_raw: dict | None = None) -> None:
        """Write a verification Outcome for digest `dg` into the task store, advance, and hand EVERY failure to
        escalation (keyed by the delivery attempt, `event`, so a replay never spends a second revision).

        Before 1.6.0 only a substantive failure (the worker claimed COMPLETE, verification disagreed) reached
        escalation; a worker that ended BLOCKED/FAILED/PARTIAL, or crashed, timed out or was lost, left the task
        FAILED with no retry, no diagnosis and no owner item.

        When the rejection is for writes outside owned paths, `outcome.report["residue"]`
        (verify.undeclared_residue) names each one with its before/after entry. Reverted here, once, before the
        verification record is written — not at the retry's dispatch — so a rejected attempt's residue never reaches
        the next attempt's own `before_manifest.json` baseline at all; there is nothing left for it to clean up, and
        so nothing it can be blamed for cleaning up."""
        if not outcome.ok and (getattr(outcome, "report", None) or {}).get("residue"):
            self._revert_residue(task_id, outcome.report["residue"], (rec.get("spec") or {}).get("run_dir"))
        report_path = None
        if getattr(outcome, "report", None) and (rec.get("spec") or {}).get("run_dir"):
            rp = Path(rec["spec"]["run_dir"]) / "verification.json"
            atomic_json(rp, {"ok": outcome.ok, "detail": outcome.detail, **outcome.report})
            report_path = rp.relative_to(self.layout.root).as_posix() if rp.is_relative_to(self.layout.root) else str(rp)
        delivering_attempt = event or rec["attempt_id"]       # the delivery attempt this digest belongs to, whether
        report = getattr(outcome, "report", None) or {}
        kept = report.get("command_write_additions") or []
        swept = report.get("command_write_refused_additions") or []
        if kept or swept:
            # A declared command's own addition is kept (inside the task's own scope, or a configured glob) or
            # refused (neither) by the scan above - either way the owner sees the list here, once, rather than
            # only inside a verification.json report nothing else reads.
            bits = []
            if kept:
                bits.append("kept: " + ", ".join(kept[:20]))
            if swept:
                bits.append("refused: " + ", ".join(swept[:20]))
            # command_id keys this the same way escalation keys its own record (`event=delivering_attempt`
            # above): a replayed verification of the same digest must land this note once, not append a
            # duplicate every time the same outcome is recorded again.
            tasks_mod.add_note(self.layout, task_id,
                               f"{delivering_attempt}: a declared command added path(s) outside what it already "
                               "held (" + "; ".join(bits) + ")", actor="loop",
                               command_id=f"command-write-additions:{delivering_attempt}:{dg}")
        tasks_mod.record_verification(self.layout, task_id, dg, outcome.ok, report=report_path, detail=outcome.detail,
                                      actor="loop")           # `rec` is that job itself or its separate verify job
        tasks_mod.advance(self.layout, task_id, actor="advance", attempt_id=delivering_attempt)
        if outcome.ok:
            return
        # On the tracked-verify path `rec` is the verify job, always the `process` adapter — the lane that
        # actually delivered the work (and whose retry this decision is about) is the job `delivering_attempt`
        # names, resolved here rather than assumed to be `rec` itself.
        delivering_rec = rec if delivering_attempt == rec["attempt_id"] else (jobs_mod.resolve(self.layout, delivering_attempt) or rec)
        lane = delivering_rec.get("adapter", "")
        if substantive:
            # the agent believed it was done and deterministic verification disagreed; `reason` tells
            # a verifier-condition failure (interpreter, cwd, allow-list, basetemp, a timed-out budget) apart
            # from one on the work itself, so it charges its own counter instead of the review budget.
            # A deterministic lane's own output cannot change on an unchanged brief: relaunching it
            # would relaunch the identical job, not try anything different, so it skips the blind retry and
            # goes straight to the exception route — a model lane may still land differently on a retry.
            escalation_mod.record_failure(self, task_id, "verification", outcome.detail, event=delivering_attempt,
                                          reason=verify_mod.failure_reason(outcome),
                                          retry=lane in self.IMMEDIATE_RETRY_LANES)
        elif lane == "human":
            # the owner answered REJECT / MORE_LIKE: that is the owner's decision, never auto-retried
            return
        elif worker_status == "BLOCKED":
            # the worker says it cannot proceed: no blind retry, straight to the exception route (diagnosis → owner)
            escalation_mod.record_failure(self, task_id, "worker_blocked", outcome.detail, event=delivering_attempt,
                                          retry=False)
        elif lane in self.IMMEDIATE_RETRY_LANES:
            # an agent run that ended FAILED/PARTIAL, crashed, timed out or was lost: retried within the revision
            # budget, then the exception route. (Capacity limits never get here — DEFERRED and handoff-incomplete runs
            # are continuations, see requeue().)
            escalation_mod.record_failure(self, task_id, "worker_failed", outcome.detail, event=delivering_attempt)
        else:
            # A deterministic lane (process/python/plugin adapters) that FAILED is left to sweep_stalled(): its
            # grace period is the back-off. Classified now, while the worker's own report is still in
            # hand, so the sweep's later retry never repeats a run that cannot pass twice — a timeout, a lost
            # process (no exit code ever came back) or an exit code the job's own `retry_on` names is transient
            # and gets the one retry as before; any other reported exit goes straight to the exception route.
            escalation_mod.note_process_outcome(self.layout, task_id, delivering_attempt,
                                                retryable=self._process_failure_retryable(rec, worker_raw))

    @staticmethod
    def _process_failure_retryable(rec: dict, raw: dict | None) -> bool:
        """Whether a deterministic lane's FAILED result is worth the stall sweep's one automatic retry: a
        timeout, an exit the adapter never captured (lost — a crash, an adopted handle after a restart, the loop's
        own termination), or an exit code the job's own `retry_on` names. Any other captured exit is assumed to
        repeat itself. A job that wrote its own `result.json` (`raw["job_authored"]`) decided this outcome
        itself — never "lost" for carrying no adapter-observed exit code, whatever that exit code turns out to
        be, so it never reaches the `exit_code is None` branch below that a genuine crash or adoption needs."""
        raw = raw or {}
        if raw.get("job_authored"):
            return False
        if raw.get("timeout"):
            return True
        exit_code = raw.get("exit_code")
        if exit_code is None:
            return True
        return exit_code in ((rec.get("spec") or {}).get("retry_on") or [])

    VERIFY_KIND = "verify"
    IMMEDIATE_RETRY_LANES = gate.MODEL_LANES

    def dispatch_verify(self, task: Task, delivery_rec: dict, dg: str, commands: list[dict], fixed: list[str],
                        command_write_before: dict | None = None, command_write_ignore: list[str] | None = None,
                        command_write_started: str = "", conditions: dict | None = None) -> dict:
        """Queue the tracked verify job for one delivery digest: a `process` job running supervisor.verify_job
        on an input file written next to the delivery's run. It owns nothing and passes the gate under DRAIN too, so a
        drain finishes verifying what was delivered before stopping. `command_write_before` is the pre-command
        repo_manifest verify() already took (and `command_write_ignore` the concurrent-ownership roots excused at
        the same moment) - carried into the job's own input so its post-command write scan judges the identical
        baseline the inline path would have, not a fresh one taken whenever this job happens to start.
        `command_write_started` is when that baseline was taken: the job re-asks which roots another job owns as
        of its own end of that window, since a neighbour dispatched after this call is in no set written here.
        `conditions` is this delivery's own dispatch-time conditions record (or None, when it was missing or
        unreadable) carried into the job's input exactly as given, so its own call to `verify.conditions_or_fallback`
        reads from the same stored record this call did, or falls back and says so on its own terms - never a
        fresh read of config/routing.yaml as the file stands when this job happens to start."""
        run_dir = Path((delivery_rec.get("spec") or {}).get("run_dir") or (self.layout.runs / task.id / delivery_rec["attempt_id"]))
        run_dir.mkdir(parents=True, exist_ok=True)
        input_path = run_dir / "verify_input.json"
        atomic_json(input_path, {"root": str(self.layout.root), "task_id": task.id, "digest": dg, "commands": commands,
                                 "fixed": fixed, "delivery_attempt": delivery_rec["attempt_id"],
                                 "roots": list(task.test_roots), "command_write_before": command_write_before,
                                 "command_write_ignore": command_write_ignore or [],
                                 "command_write_started": command_write_started, "conditions": conditions,
                                 "owned_paths": task.scoped_paths()})
        # The child runs with the task root as cwd, which need not contain the supervisor package: import it by path.
        pkg_parent = str(Path(verify_mod.__file__).resolve().parents[1])
        code = (f"import sys; sys.path.insert(0, {pkg_parent!r}); from supervisor.verify_job import main; "
                f"sys.exit(main(['verify_job', {str(input_path)!r}]))")
        doc = task.model_dump(mode="json")
        doc["job"] = {"adapter": "process", "argv": [sys.executable, "-c", code],
                      "timeout_s": verify_mod.limits(self.layout)["budget_s"] + 120, "result_kind": "verify"}
        view = Task.model_validate(doc)
        prior_verify = any(jobs_mod.kind_of(r) == "verify" and r.get("verify_delivery") == delivery_rec["attempt_id"]
                          for r in jobs_mod.for_task(self.layout, task.id))
        rec = self.dispatch(view, "process", note=f"verify delivery {delivery_rec['attempt_id']}", kind=self.VERIFY_KIND,
                            extra={"verify_digest": dg, "verify_delivery": delivery_rec["attempt_id"], "verify_commands": len(commands)},
                            cause="reverify" if prior_verify else None, attempt=delivery_rec.get("attempt"),
                            parent=delivery_rec["attempt_id"])
        tasks_mod.log(self.layout, "verify_dispatched", "loop", task=task.id, attempt=rec.get("attempt_id"), digest=dg, commands=len(commands))
        return rec

    def ingest_verify(self, rec: dict, result: Result) -> None:
        """A finished verify job: record the verification for its digest (unless a newer delivery superseded it)."""
        task_id, dg = rec["task_id"], rec.get("verify_digest")
        task = tasks_mod.load(self.layout, task_id)
        if task.delivery.digest != dg:
            tasks_mod.log(self.layout, "verify_stale", "loop", task=task_id, attempt=rec["attempt_id"], digest=dg)
            return
        payload = (result.raw or {}).get("verification") if result.status == "COMPLETE" and isinstance(result.raw, dict) else None
        if payload is None:
            outcome = verify_mod.Outcome(False, f"verify job {result.status}: {result.error or 'no verification payload'}")
        else:
            outcome = verify_mod.Outcome(bool(payload.get("ok")), str(payload.get("detail") or ""), dict(payload.get("report") or {}))
        self.record_outcome(task_id, dg, outcome, rec, substantive=True, event=rec.get("verify_delivery"))

    def supersede_changed_attempts(self) -> list[str]:
        """A task's job or dependencies changed (`task.patch`, `task.set_job`) while one of its delivery attempts,
        dispatched under the OLD contract, was still open: close it as SUPERSEDED before it does more work on
        inputs that no longer apply — a queued one simply never launches, a running one is terminated first — and
        spend no retry budget on it. Called before `reconcile()` so a now-stale PREPARED record is never
        launched and a RUNNING one is stopped before this turn collects it. Every other open record (no
        `job_fingerprint`: a review, a verify, a diagnosis, a conversation, or a delivery from before this fix)
        is left alone.

        Closing the task's only open attempt must never park it IN_PROGRESS with nothing routing it — neither
        `tasks.eligible()` (NOT_STARTED/READY only) nor `sweep_stalled()` (FAILED/BLOCKED only) ever revisits an
        IN_PROGRESS task on its own. So, exactly when no other open record is left for the task, this releases
        it the same way a diagnosis `defer` already does (`escalation._release`): IN_PROGRESS -> BLOCKED ->
        READY, the only legal route (`models.task.ALLOWED` has no direct IN_PROGRESS -> READY edge). `eligible()`
        then holds the task behind whatever dependency just changed, same as any other READY task, or — if the
        change was to `job` alone — dispatches it again next turn with the new contract. Returns the attempt ids
        closed."""
        acted = []
        for rec in jobs_mod.open_records(self.layout):
            fp = rec.get("job_fingerprint")
            if fp is None:
                continue
            try:
                task = tasks_mod.load(self.layout, rec["task_id"])
            except tasks_mod.TaskError:
                continue
            if _job_fingerprint(task) == fp:
                continue
            if rec["phase"] in ("SUBMITTED", "RUNNING") and rec.get("handle"):
                ad = REGISTRY.get(rec["adapter"])
                if ad is not None:
                    try:
                        ad.terminate(rec["handle"])
                    except Exception:                       # noqa: BLE001 - the record closes regardless
                        pass
            jobs_mod.set_phase(self.layout, rec["attempt_id"], "DONE", result="SUPERSEDED", finished=now_iso(),
                               error="superseded: the task's job or dependencies changed while this attempt was open")
            tasks_mod.log(self.layout, "attempt_superseded", "loop", task=rec["task_id"], attempt=rec["attempt_id"])
            note = f"{rec['attempt_id']}: superseded — its job or dependencies changed while it was open"
            tasks_mod.add_note(self.layout, rec["task_id"], note, actor="loop")
            acted.append(rec["attempt_id"])
            still_open = [r for r in jobs_mod.for_task(self.layout, rec["task_id"]) if r["phase"] in jobs_mod.OPEN_PHASES]
            if still_open or task.status != TaskStatus.IN_PROGRESS:
                continue
            tasks_mod.set_status(self.layout, rec["task_id"], TaskStatus.BLOCKED, actor="loop", note=note)
            tasks_mod.set_status(self.layout, rec["task_id"], TaskStatus.READY, actor="loop", note=note)
        return acted

    def reconcile(self) -> None:
        """Before any dispatch: settle every non-DONE job record (crash-safe)."""
        for rec in jobs_mod.open_records(self.layout):
            if rec["phase"] == "PREPARED" and rec["adapter"] in REGISTRY:
                self.launch(rec)                                      # same attempt id: never a duplicate
        self.settle()
        self.repair_continuations()
        self._renew_gpu_lease_if_active()
        self._release_gpu_lease_if_idle()

    def _active_lease_names(self) -> set[str]:
        """Every machine-wide lease name one of this project's own open records currently takes
        (`leases.lease_name_for`), from exactly the two fields dispatch wrote
        onto each record (`gpu`, `claim`) — never a second derivation of the same two facts `gate.lease_blocked`'s
        own peek already makes from `holds_resource`/`needs.claim_for`, so the peek and this sweep can never
        disagree about which lease a job takes."""
        return {name for r in jobs_mod.open_records(self.layout) if r["phase"] in gate.ACTIVE_PHASES
               for name in [leases.lease_name_for(self.layout, bool(r.get("gpu")), r.get("claim"))] if name}

    def _renew_gpu_lease_if_active(self) -> None:
        """Refresh this project's own entry in every machine-wide lease one of its own open records currently
        takes, each `reconcile()`, for as long as that record still holds it — so a job that outlives
        `stale_after_s` (a render, a local-model benchmark, a long claim) is not pruned as abandoned while it is
        still running. The same set `_release_gpu_lease_if_idle()` computes right after decides whether to renew
        or to let go for each name, so the two can never disagree about whether this project is still active. A
        record that has left RUNNING (settled into SUBMITTED only transiently, or gone to DONE/FAILED) drops out
        of `open_records()` and is never renewed, and — for the same reason — never re-taken below.

        The entry `launch()` wrote names the pid of the process that called `submit()`; a loop that
        restarts while that job is still RUNNING (`supervisor stop`/start, a crash, a runtime move) is a new
        process, so `renew()` finds no `(holder, pid)` match on its first tick and reports False — not because
        the job ended, but because this entry was never this process's to begin with. `leases._reclaim()` is
        the re-take: re-entrant within the project, so it succeeds at once whenever the cards are still this
        project's (no other project's live entry contests it) and re-establishes exactly the entry renew()
        could not refresh — unlike the ordinary `acquire()` a brand-new launch uses, it is never refused merely
        because another project's hand-over request stands, since that request is about this project yielding
        the job it is already holding, not a free slot up for grabs. It is a private function of `leases`, not
        a method of the plugin-facing `ResourceLease` (the same reasoning as `leases._record_waiting_from_peek`):
        a plugin must never be handed an operation that silently skips the fairness window `acquire()`
        documents. A refusal means another project's own entry is already live there — the job already lost
        the cards to someone else — and is logged with whatever holder the peek finds rather than passed over
        in silence; the job record itself is not touched either way, so a refusal never wedges it."""
        for name in self._active_lease_names():
            lease = leases.resource_lease(self.layout, name)
            if lease.renew():
                continue
            if not leases._reclaim(self.layout, name):
                tasks_mod.log(self.layout, "gpu_lease_retake_refused", "loop", lease=name,
                              holder=leases.holder_label(self.layout, name))

    def _release_gpu_lease_if_idle(self) -> None:
        """Let go of every machine-wide lease name none of this project's own open records takes any more (the
        `gpu` slot's own literal lease, and any claim's own configured one): a quiet project never keeps another
        one waiting longer than its own last job's work. Every declared resource name is tried (`release()` is a
        no-op when unconfigured or not held, the same bargain the single `"gpu"` release already made), not only
        the ones a record of this turn happens to carry, so a name a crash dropped from `open_records()` without
        ever reaching `collect()` is still released."""
        from . import needs as needs_mod
        active = self._active_lease_names()
        for name in {"gpu"} | set(needs_mod.resources_declared(self.layout)):
            if name not in active:
                leases.resource_lease(self.layout, name).release()

    def dispatch_reviews(self) -> None:
        """Review dispatch: one review job per (WAITING_FOR_REVIEW task, missing reviewer role) under
        the same agent-job concurrency limit as primary dispatch — reviews and deliveries share one budget."""
        lim = scheduler.limits(self.layout)
        agent_busy = sum(1 for r in jobs_mod.open_records(self.layout) if r.get("adapter") in gate.MODEL_LANES)
        for task, role in review_mod.pending(self.layout):
            if review_mod.salvage(self, task, role):                 # a verdict already on disk costs no new review
                continue
            if agent_busy >= lim["max_agent_jobs"]:
                break
            if review_mod.dispatch(self, task, role) is not None:
                agent_busy += 1

    def dispatch_conversations(self) -> None:
        """Conversation turns: dispatched like any other claude_cli job, sharing the same
        agent-job budget and the same measured capacity reserve (`capacity.require()` inside the adapter's
        `submit()`) — a chat turn never bypasses the 10 % handoff reserve other dispatch goes through."""
        lim = scheduler.limits(self.layout)
        agent_busy = sum(1 for r in jobs_mod.open_records(self.layout) if r.get("adapter") in gate.MODEL_LANES)
        for thread_id, idx in conversations_mod.pending_turns(self.layout):
            if agent_busy >= lim["max_agent_jobs"]:
                break
            if conversations_mod.dispatch(self, thread_id, idx) is not None:
                agent_busy += 1

    def repair_continuations(self) -> None:
        """A requeue that crashed after queuing nothing (pre-fix records or a torn write): the last record of a task is
        DONE with result DEFERRED but no continuation exists and the task is still IN_PROGRESS → queue it now.

        A reroute (result REROUTED) not yet marked `continued`: when an attempt names it (`rerouted_from`), or any
        later attempt exists, the work already went on and the record is only marked; when it is the task's newest
        attempt, a crash came before its successor was written and it is queued on `rerouted_to` now. Attempts are
        ordered by number (jobs.for_task), so attempt 10 is newer than attempt 9.

        The cap branches below (here and in requeue()) both mark an attempt DONE/continued/capped BEFORE calling
        escalation.record_failure() for it, so a crash between those two writes leaves a capped attempt with
        `continued` already set — invisible to the torn-write repair above, which skips anything already
        `continued` — while the task is still IN_PROGRESS with no issue or diagnosis to show for it. Nothing else
        ever revisits such a record (it is not open, not a reroute, and the stall sweep excludes IN_PROGRESS
        tasks), so _repair_capped_escalation() finishes it here: the task being stuck IN_PROGRESS behind its own
        last, capped record is exactly the symptom of that missing call, whichever cap branch left it, and
        record_failure() is itself replay-safe, so finishing it again when it already succeeded is a no-op."""
        # One pass over the job directory, grouped by task: this used to call jobs_mod.for_task() once per
        # task seen, each call re-globbing the whole directory — 352 globs of 1,380 files on a store this task's
        # own evidence sized, for work this one grouped scan already did.
        for task_id, recs in jobs_mod.all_grouped(self.layout).items():
            last = recs[-1]
            if self._repair_reroutes(task_id, recs):
                continue
            if last["phase"] == "DONE" and last.get("capped") and last.get("continued"):
                self._repair_capped_escalation(task_id, last, recs)
                continue
            run_dir = (last.get("spec") or {}).get("run_dir")
            # A BLOCKED record is never a handoff to recover here either -- same rule as ingest()'s own check,
            # whatever HANDOFF.md's first line says.
            needs = last.get("result") == "DEFERRED" or (last.get("result") == "PARTIAL" and run_dir
                                                           and handoff.incomplete(Path(run_dir)))
            if last["phase"] == "DONE" and needs and not last.get("continued") and last["adapter"] in REGISTRY:
                try:
                    task = tasks_mod.load(self.layout, task_id)
                except Exception:
                    continue
                if task.status != TaskStatus.IN_PROGRESS:
                    continue
                prior = self._continuations(recs, last.get("attempt"))
                if len(prior) >= self.MAX_CONTINUATIONS:
                    # Recovery enforces the same cap as requeue() — a torn write exactly at the cap boundary is
                    # still a capped attempt, never a fresh continuation repair may dispatch past the budget.
                    jobs_mod.set_phase(self.layout, last["attempt_id"], "DONE", continued=True, capped=True)
                    escalation_mod.record_failure(self, task_id, "continuations_exhausted",
                                                  f"{last['attempt_id']}: capacity limit after {len(prior)} continuations (recovered)",
                                                  event=f"{last['attempt_id']}:continuations", retry=False)
                    continue
                overrides = review_mod.fallback_overrides(last)
                if overrides:
                    doc = task.model_dump(mode="json")
                    doc["job"] = {**scheduler.job_spec(task), **overrides, "adapter": last["adapter"]}
                    task = Task.model_validate(doc)
                extra = {"continuation_grant": escalation_mod.current_grant(self.layout, task_id)}
                note = "continuation after capacity limit"
                lane_reason = f"role {task.owner_role}'s own attempt, continued on its lane ({last['adapter']})"
                if "same_vendor" in last:
                    extra["same_vendor"] = last["same_vendor"]
                    if last["same_vendor"]:
                        note += " (same-vendor fallback)"
                        lane_reason += "; same-vendor fallback, carried over from the attempt being continued"
                self.dispatch(task, last["adapter"], deferred_until=time.time(), note=note, extra=extra, reason=lane_reason,
                             cause="continuation", attempt=last.get("attempt"), parent=last["attempt_id"])
                jobs_mod.set_phase(self.layout, last["attempt_id"], "DONE", continued=True)

    def _repair_capped_escalation(self, task_id: str, last: dict, recs: list[dict]) -> None:
        """Finish a capped attempt (requeue()'s or repair_continuations()'s own cap branch) whose
        escalation.record_failure() call never completed. That call's own side effects — the issue, the
        IN_PROGRESS->BLOCKED transition, and the diagnosis or owner routing that follows — do not all land in one
        write (escalation.py's `_apply`), so leaving IN_PROGRESS is not proof the event is finished: a crash
        between the issue write and the status write leaves the task IN_PROGRESS with the issue already open, and
        a crash between the status write and the routing leaves it BLOCKED with nothing routing it.
        `escalation.event_outcome` reads the event's own durable record instead of the task's current status, so
        a BLOCKED task whose routing already landed is told apart from one still owed its routing: only the
        latter — pending, and still sitting in the one status (IN_PROGRESS) or two statuses (IN_PROGRESS,
        BLOCKED) this event itself can leave it in — is replayed here. A deliberate later cancellation is told
        apart the same way CANCELLED always is: it is outside `allowed` below. A deliberate later Hold is a
        separate, durable record on the task itself (`held`) - `event_outcome`'s pending/routed
        carries no such information, and BLOCKED is this event's own intermediate state as much as it is a stop
        for any other reason, so `held` is checked directly rather than inferred from the event's outcome or the
        task's status. record_failure() replays its own durable decision instead of repeating it, so calling it
        again — whether this is the first real attempt or a replay of one a crash interrupted — never opens a
        second issue or dispatches a second diagnosis."""
        try:
            task = tasks_mod.load(self.layout, task_id)
        except Exception:
            return
        event = f"{last['attempt_id']}:continuations"
        outcome = escalation_mod.event_outcome(self.layout, task_id, event)
        if outcome == "routed":
            return                                        # the cap's own routing already landed
        if task.held:
            return                                        # an owner Hold is durably on the task - not ours to replay over
        allowed = (TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED) if outcome == "pending" else (TaskStatus.IN_PROGRESS,)
        if task.status not in allowed:
            return                                        # a cancellation (or anything else) moved it since - not ours
        prior = self._continuations(recs, last.get("attempt"))
        escalation_mod.record_failure(self, task_id, "continuations_exhausted",
                                      f"{last['attempt_id']}: capacity limit after {len(prior)} continuations (recovered)",
                                      event=event, retry=False)

    def _repair_reroutes(self, task_id: str, recs: list[dict]) -> bool:
        """repair_continuations() for REROUTED records; True when the task's newest record was one (handled here).

        A diagnosis or a plan_review reroute's successor is rebuilt the same way `reroute()`'s own live path
        does (`_reroute_rebuild`, sharing one mechanism between the two callers): neither is ever gated on
        IN_PROGRESS (`diagnosis.rebuild` tolerates a BLOCKED task on purpose, the common status for one, and a
        plan's own subject is routinely BLOCKED or FAILED too — the state a recovery plan exists to repair) and
        both are always marked `continued` once rebuilt — the diagnosis-shaped bug this guards against had two
        faces: a task that WAS IN_PROGRESS got redispatched through the plain delivery branch below (losing the
        diagnosis's own kind and every `diag_*` extra), and a task that was BLOCKED, as a diagnosis or a
        plan_review subject more commonly is, hit the delivery branch's `continue` before ever reaching the
        `continued` write and was revisited, unrepaired, on every later tick. A plan_review's own job id is
        rebound on the plan the same way the live path does, once its successor is actually dispatched. A
        delivery reroute keeps its own, narrower rule unchanged: it is only ever redispatched while the task is
        still IN_PROGRESS.

        Either shape dispatches the payload the refused record itself carries - the fallback's own model and
        effort (`rerouted_job`) and the same-vendor flag (`rerouted_extra`) - not a plain attempt on the
        fallback lane with the role profile's model: that one fails and spends a revision slot, exactly the
        "no attempt spent" guarantee this path exists to preserve."""
        last = recs[-1]
        for r in recs:
            if r["phase"] != "DONE" or r.get("result") != "REROUTED" or r.get("continued"):
                continue
            succeeded = r is not last or any(o.get("rerouted_from") == r["attempt_id"] for o in recs)
            lane = r.get("rerouted_to")
            if not succeeded:
                if lane not in REGISTRY:
                    continue
                kind = (r.get("spec") or {}).get("kind", "delivery")
                if kind not in (diagnosis_mod.KIND, "plan_review"):
                    try:
                        status = tasks_mod.load(self.layout, task_id).status
                    except Exception:
                        continue
                    if status != TaskStatus.IN_PROGRESS:
                        continue
                task, kind_extra = self._reroute_rebuild(r, kind)
                if task is not None:
                    new_rec = self.dispatch(task, lane, note=f"rerouted from {r['adapter']}", kind=kind,
                                            extra={"rerouted_from": r["attempt_id"], **kind_extra},
                                            reason=f"fallback: {r['adapter']} unavailable ({r.get('error')}); rerouted to {lane}",
                                            cause="reroute", attempt=r.get("attempt"), parent=r["attempt_id"])
                    if kind == "plan_review" and kind_extra.get("plan_review_plan"):
                        # No CAS here (`pre_rev=None`): the crashed call's own pre_rev was only ever a local
                        # variable, lost with the process that held it, never durable anywhere to read back.
                        plans_mod.rebind_plan_review_job(self.layout, kind_extra["plan_review_plan"], r["task_id"],
                                                         None, new_rec["attempt_id"], kind_extra["plan_review_role"])
            jobs_mod.set_phase(self.layout, r["attempt_id"], "DONE", continued=True)
        return last.get("result") == "REROUTED"

    def request_owner_decisions(self) -> None:
        """A task BLOCKED with "owner decision needed" (review budget spent, continuations exhausted, ...) gets exactly
        one `decision` inbox item per block (keyed by the history entry's timestamp), so the owner actually hears
        about it; inbox.apply_decision acts on the answer. Before 1.4.0 such a task only had an issue and a note —
        nothing reached the inbox. Also re-applies an answered item whose effect never landed."""
        items = [i for i in inbox_mod.all_items(self.layout) if inbox_mod.is_decision(i)]
        for i in items:
            if i.get("status") == "answered" and not i.get("applied"):
                inbox_mod.apply_decision(self.layout, i, by="loop")
        for task in tasks_mod.load_all(self.layout).values():
            if task.status != TaskStatus.BLOCKED:
                continue
            history = task.history or []
            last = next((h for h in reversed(history) if h.get("to") == TaskStatus.BLOCKED.value), None)
            note = str((last or {}).get("note") or "")
            if not last or inbox_mod.OWNER_DECISION_MARK not in note:
                continue
            if any(i.get("task_id") == task.id and i.get("blocked_at") == last.get("at") for i in items):
                continue
            # an invalidated review means the delivered files changed after delivery: re-reviewing the same digest can
            # only be invalidated again, so REQUEUE re-runs the task to record a fresh delivery instead
            if note.startswith("review of digest") and "invalidated" not in note:
                resume = "review"
            else:
                resume = "delivery" if "continuations" in note else "task"
            action = {"review": "run the review again (its retry budget is reset)",
                      "delivery": "resume the work with a fresh continuation budget",
                      "task": "re-run the task so it records a fresh delivery" if "invalidated" in note
                              else "put the task back in the queue"}[resume]
            # the options lead: a long block note must never push them out of the summary (fit() keeps the rest)
            summary, detail = inbox_mod.fit(
                f"REQUEUE = {action}; CANCEL = cancel the task; DEFER = leave it blocked. "
                "Text you add is passed on as guidance. "
                f"{task.id} is blocked: {note.replace('; ' + inbox_mod.OWNER_DECISION_MARK, '')}.")
            try:
                inbox_mod.create(self.layout, for_role="owner", subject=f"Decision needed: {task.id} — {task.title}",
                                 summary=summary, detail=detail, kind=inbox_mod.DECISION_KIND,
                                 allowed_responses=list(inbox_mod.DECISION_RESPONSES), free_text=True,
                                 from_="loop", task_id=task.id,
                                 extra={"resume": resume, "blocked_at": last.get("at")})
            except inbox_mod.InboxFull:
                return                                            # try again next iteration

    # ------------------------------------------------------------ nothing stops silently

    def resume_plans(self) -> list[str]:
        """Every plan still `applying` (a crash, or an operation that stalled and
        has not yet exhausted `plan.max_resumes`) is continued from its own journal. A `stuck` plan is left alone
        here — only the owner's apply_plan/cancel_plan choice decides what happens to it next. A class B plan
        still `awaiting_approval` is routed to its one approval session (`plans.open_plan_review`), which needs
        this supervisor instance to actually dispatch the job, not only the layout."""
        return plans_mod.resume_plans(self)

    def preflight_backfill(self) -> list[str]:
        """The preflight's own one-time sweep: the first turns after an
        upgrade preflight every existing `process`/`python` job block that predates the check -- oldest task
        first, a bounded number per turn (`preflight.BACKFILL_BATCH`) -- and record the sweep's own completion
        once nothing is left pending (`preflight.mark_backfill_complete`), so the gate's run-on-absent rule
        (`gate.preflight_reason`) is a bounded migration window rather than a permanent one, and no store stops
        on upgrade day with no `supervisor migrate` step to run. A block that fails gets no retry loop here,
        only one deduped owner item (`preflight.report_backfill_failure`); the block itself is never touched
        again -- this fills an absence, it does not retry a failure. A task already in `TERMINAL` (`COMPLETE`
        has no route back to launching at all; `CANCELLED` is swept the same as any other so it is never
        locked out if it later returns to `NOT_STARTED`) still gets its result stored, just no owner item: one
        nobody can act on now is noise, not a finding. The count this records at completion is the sweep's own
        running total across every turn, not just this one's batch. Returns the task ids this turn wrote a
        preflight for."""
        if preflight_mod.backfill_complete(self.layout):
            return []
        pending = preflight_mod.pending_backfill(self.layout, tasks_mod.load_all(self.layout))
        if not pending:
            preflight_mod.mark_backfill_complete(self.layout, swept=preflight_mod.backfill_progress(self.layout))
            return []
        batch = pending[:preflight_mod.BACKFILL_BATCH]
        acted = []
        for task in batch:
            pf = tasks_mod.backfill_job_preflight(self.layout, task.id)
            if pf is None:
                continue
            acted.append(task.id)
            if not pf.ok and task.status not in TERMINAL:
                preflight_mod.report_backfill_failure(self.layout, task, pf)
        total = preflight_mod.record_backfill_progress(self.layout, swept_this_turn=len(acted))
        if len(batch) == len(pending):
            preflight_mod.mark_backfill_complete(self.layout, swept=total)
        return acted

    STALL_GRACE_S = 600

    def _stall_grace(self) -> float:
        esc = (scheduler_routing(self.layout).get("escalation") or {})
        try:
            return float(esc.get("stall_grace_s", self.STALL_GRACE_S))
        except (TypeError, ValueError):
            return float(self.STALL_GRACE_S)

    def sweep_stalled(self, now: float | None = None) -> list[str]:
        """Safety net under escalation: a task FAILED or BLOCKED with nothing in flight for it and nothing waiting on
        the owner is a silent stall, whatever left it there (an adapter that vanished, a launch that never got a
        handle, a diagnosis deferred for capacity, a record from before this sweep existed). After a grace period
        - except a deterministic lane's own FAILED result, already classified the moment it happened and routed
        here at once, exactly as a failed model-lane job already is elsewhere:

          1. no escalation since it stopped → escalation.record_failure("stalled"), keyed by the stop, so it is
             decided once: a FAILED task gets a retry within the budget, a BLOCKED one goes to diagnosis;
          2. escalated since it stopped and still nothing routing it → one owner decision item.

        Deliberate holds are left alone: a stop the owner made themselves (Hold / set-status), an open or snoozed owner
        item for the task, a failure of the task's `human` attempt (the owner's REJECT/MORE_LIKE — linked through
        the attempt, not by comparing timestamps, because the loop collects the answer after it was given). A
        REQUEUE or CANCEL answer moves the task off FAILED/BLOCKED at once (inbox.apply_decision), so it is never
        seen here at all — this sweep only ever loads tasks still FAILED/BLOCKED. A DEFER or free-text answer is
        the opposite: it is recorded as a comment and the task does not move, so it is never treated as a resolved
        stop here, whether or not the fresh decision item that answer tries to open could itself be opened — that
        create() can fail for want of room in the owner's inbox, and this sweep's guarantee must not depend on it
        succeeding. A diagnosis `defer` is not a hold either: it either releases the task to READY behind
        the dependencies it named or goes to the owner (supervisor.diagnosis), so a task still stopped after one —
        a defer recorded before that handling existed, parked on prose that nothing acts on — is a stall like any other.
        Returns the task ids acted on."""
        now = time.time() if now is None else now
        grace = self._stall_grace()
        # A record the launch gate itself is holding (`held` set) is not in flight -- it is the refusal this
        # sweep exists to act on when nothing else is (a phase that closed, a dependency still unmet); counting
        # it as busy would skip the very task the sweep is for, forever.
        busy = {r["task_id"] for r in jobs_mod.open_records(self.layout) if not r.get("held")}
        items = inbox_mod.all_items(self.layout)
        acted = []
        for task in tasks_mod.load_all(self.layout).values():
            if task.status not in (TaskStatus.FAILED, TaskStatus.BLOCKED) or task.id in busy:
                continue
            stop = next((h for h in reversed(task.history or []) if h.get("to") == task.status.value), None)
            at = str((stop or {}).get("at") or task.updated or "")
            if not at:
                continue
            records = jobs_mod.for_task(self.layout, task.id)
            deliveries = [r for r in records if jobs_mod.kind_of(r) == "delivery"]
            # the newest attempt's newest session: jobs_mod.sort_key (attempt, kind, seq fields only, no
            # id-suffix fallback) is already oldest-first, so the max is the newest.
            latest_delivery = max(deliveries, key=jobs_mod.sort_key) if deliveries else None
            state = escalation_mod._load(self.layout, task.id)
            # A deterministic lane's FAILED result is classified the moment it happens (loop.record_outcome's
            # own note_process_outcome) - a known exit code, same as a failed model job already routed on the
            # spot. The grace below is the back-off for a SILENT stall nothing has looked at yet; a failure
            # this sweep can already name needs none of it.
            classified = bool(latest_delivery) and latest_delivery["attempt_id"] in state.get("process_outcomes", {})
            if now - _epoch(at) < grace and not classified:
                continue
            if task.held:
                continue                                          # a deliberate hold, durable on the task itself, by
                                                                    # any actor, not just a guess at the actor's name
            if str((stop or {}).get("by") or "").startswith("owner"):
                continue                      # a `set-status` stop by the owner leaves no `held`: their call too
            mine = [i for i in items if i.get("task_id") == task.id]
            if any(i.get("status") in ("open", "snoozed") for i in mine):
                continue                                          # waiting on the owner (a snooze defers, it is not a stall)
            if any(max(str((i.get("applied") or {}).get("at") or ""), str(i.get("answered_at") or "")) >= at
                   and (i.get("applied") or {}).get("skipped") != "deferred" for i in mine):
                continue          # a REQUEUE/CANCEL answered this stop; a DEFER/free-text one is a comment, not one
            if latest_delivery and latest_delivery.get("adapter") == "human":
                continue                                          # the owner's own answer (REJECT/MORE_LIKE) failed it
            key = f"stall:{at}"
            last_note = str((stop or {}).get("note") or "")
            run_dir = next((a.run_dir for a in reversed(task.attempts) if a.run_dir), None)
            report = worker_report(Result(status=task.status.value), run_dir,
                                   lane_adapter=latest_delivery.get("adapter") if latest_delivery else None)
            detail = (f"{task.id} has been {task.status.value} since {at} with nothing in flight and no owner item. "
                      f"Last status note: {last_note or '(none)'}" + (f"\n\nLatest run report:\n{report}" if report else ""))
            if key not in state["events"] and escalation_mod.last_decision_at(self.layout, task.id) < at:
                tasks_mod.log(self.layout, "stall_detected", "loop", task=task.id, status=task.status.value, since=at)
                # a FAILED task's own deterministic failure was already classified (loop.record_outcome) —
                # a timeout, a lost process or a declared retryable exit still gets the one retry here; anything
                # else goes straight to the exception route instead of relaunching a run that cannot pass twice.
                # No delivery record at all (a path that routes nothing - an adapter that vanished, a crash
                # before launch) carries no classification either way, so it keeps today's default: retry.
                retryable = (not latest_delivery) or escalation_mod.process_outcome_retryable(
                    self.layout, task.id, latest_delivery["attempt_id"])
                escalation_mod.record_failure(self, task.id, "stalled", detail, event=key,
                                              retry=task.status == TaskStatus.FAILED and retryable)
                acted.append(task.id)
                continue
            if state.get("stall_owner", {}).get(at):
                continue                                          # already handed to the owner for this stop
            if now - _epoch(escalation_mod.last_decision_at(self.layout, task.id) or at) < grace:
                continue                                          # the escalation is still settling
            out = diagnosis_mod.route_to_owner(self.layout, task, {"diag_role": "supervisor"}, detail, "",
                                               "escalated, but nothing picked it up")
            if out.get("inbox"):
                state = escalation_mod._load(self.layout, task.id)
                state.setdefault("stall_owner", {})[at] = out["inbox"]
                escalation_mod._save(self.layout, task.id, state)
                tasks_mod.log(self.layout, "stall_to_owner", "loop", task=task.id, item=out["inbox"])
                acted.append(task.id)
        return acted

    def commit_state(self, after_checkpoint: bool) -> dict | None:
        """The loop's own records to git (state_commit.py): at once after a checkpoint, else at most every
        `checkpoint.state_interval_minutes`. A git problem is logged and never stops the loop."""
        try:
            return state_commit_mod.maybe(self.layout, after_checkpoint=after_checkpoint)
        except Exception as exc:                            # noqa: BLE001 - git trouble must never kill the loop
            tasks_mod.log(self.layout, "state_commit_error", "state_commit", error=str(exc)[:300])
            return None

    def _withdraw_idle_alert_if_moved(self, state: dict, tasks: dict, path) -> dict:
        """An open alert names a fixed set of tasks, each pinned to its (status, `updated`) at the moment raised.
        `updated` moves on any write to the task, not only a status change — a note an agent left, a delivery
        recorded, not just a move between statuses — so the snapshot can go stale, and the alert close with it,
        on a write that never actually resolved anything; harmless here, since a later idle period gets its own
        grace and its own item the same way. The claim "nothing can happen for these" goes stale the instant any
        one of them changes — a status the owner forced, a delivery that landed, a task that went terminal —
        whether or not the pipeline as a whole is still idle; a diagnosis the pipeline itself already acted on is
        not something only the owner can see. Closes the stale item (never one the owner already answered — that
        is not this alert's to touch), logs why, and returns a cleared state so the next idle period starts its
        own clock rather than being read as a continuation of one already settled."""
        item_id, snapshot = state.get("item"), state.get("stuck")
        if not item_id or not snapshot:
            return state
        moved = next((tid for tid, prior in snapshot.items()
                     if (f"{tasks[tid].status.value}:{tasks[tid].updated}" if tid in tasks else "(gone)") != prior),
                    None)
        if moved is None:
            return state
        try:
            inbox_mod.answer(self.layout, item_id, response="moved", by="loop",
                             note=f"withdrawn: {moved} changed since this alert was raised")
        except inbox_mod.InboxError:
            # already answered or reopened by the owner: not ours to touch, and not a withdrawal this loop
            # performed -- say so distinctly, so the log never claims a close that did not happen.
            tasks_mod.log(self.layout, "idle_alert_close_skipped", "loop", item=item_id, moved=moved)
            atomic_json(path, {})
            return {}
        tasks_mod.log(self.layout, "idle_alert_closed", "loop", item=item_id, moved=moved)
        atomic_json(path, {})
        return {}

    def alert_if_idle(self, now: float | None = None) -> dict | None:
        """The whole pipeline stopped: nothing running or queued, nothing eligible, nothing waiting on the owner, yet
        work remains. One owner item per distinct stuck set (fingerprint), raised after twice the stall grace so the
        per-task sweep gets its chance first. It lists every non-terminal task that is not an owner hold (the
        pre-1.7.0 version counted only FAILED/BLOCKED/WAITING_FOR_HUMAN, so an IN_PROGRESS or WAITING_FOR_REVIEW task
        with nothing actually running for it never appeared; and a task the owner is deliberately holding is the
        owner's own call, not the pipeline's problem, so it is excluded from both the idle test and the list). A
        paused, draining or stopped loop is excluded the same way (`why_not_runnable.decision_blocked`): the owner
        put it there, so this never fires while it holds, rather than raising with every task's reason wrongly
        computed as if the loop's decision were still RUN.

        A record the launch gate itself is holding only for lack of measured capacity (`gate.check`'s own
        "capacity: ..." reason) is not a stall either, but only while the reset it names is still ahead (plus
        this same stall grace): it will resume by itself once the window clears, the same way a timed
        `deferred_until` wait already does, so until then it still counts as in flight here. Once that named
        reset has passed and the record is still held, the exemption lifts and it is a stall again, read exactly
        as any other one would be — a hold with no expiry would otherwise make a real stall permanently
        invisible, the one thing this check exists to catch. Every other held reason (a lease another project
        holds, a role turned off, a gate that will never reopen itself) was never exempt, and keeps raising this
        the way it always has.

        The reason named for each task is `why_not_runnable`'s own
        — a computed sentence from its own closed code set, the same one the Overview and the task page read,
        never a quoted note an agent wrote about something else. The item's own buttons are the choices that
        reason admits (`why_not_runnable.choices_for`), never the four legacy keywords: none of ACCEPT/REJECT/
        MODIFY/REDO does anything for "nothing can run"."""
        now = time.time() if now is None else now
        path = self.layout.runtime / "idle_alert.json"
        state = read_json(path) if path.exists() else {}
        tasks = tasks_mod.load_all(self.layout)
        state = self._withdraw_idle_alert_if_moved(state, tasks, path)
        remaining = [t for t in tasks.values() if t.status not in TERMINAL]
        waiting = [t for t in remaining if not t.held]
        # A paused, draining or stopped loop is the owner's own call, exactly as a held task is: never raised
        # as "idle" while it holds, so no task is ever classified by why_not_runnable
        # while gate.check's own decision != RUN refusal would apply identically to every one of them.
        # A record the launch gate itself is holding (`held` set) is not in flight either -- if it were, nothing
        # could ever tell the owner the whole pipeline stopped behind a gate that will never reopen itself. A
        # capacity hold is the one exception (see the docstring), and only while its own named reset is still
        # ahead of now (plus the grace below) -- past that point it is excluded from the exclusion no longer,
        # since nothing else is watching a hold that never actually clears.
        grace = self._stall_grace()
        open_jobs = [r for r in jobs_mod.open_records(self.layout)
                    if not r.get("held")
                    or (str(r.get("held")).startswith("capacity:")
                        and now < float(r.get("held_reset_epoch") or 0) + grace)]
        idle = (not open_jobs and not tasks_mod.eligible(self.layout, tasks)
                and not inbox_mod.open_items(self.layout, "owner") and waiting
                and why_not_runnable_mod.decision_blocked(self.layout) is None)
        if not idle:
            if state.get("idle_since"):
                atomic_json(path, {k: v for k, v in state.items() if k != "idle_since"})
            return None
        if not state.get("idle_since"):
            state["idle_since"] = now
            atomic_json(path, state)
            return None
        if now - float(state["idle_since"]) < 2 * grace:
            return None
        stuck = sorted(waiting, key=lambda t: t.id)
        fingerprint = "|".join(f"{t.id}:{t.status.value}:{t.updated}" for t in stuck) or "deps-or-gates"
        if state.get("fingerprint") == fingerprint:
            return None
        lines, choices = [], []
        for t in stuck[:8]:
            why = why_not_runnable_mod.why_not_runnable(t, tasks, self.layout)
            # Never cut short here: `inbox.fit` bounds the whole item below, so a long reason still reaches the
            # alert byte-identical to the Overview and the task page (a per-line cut here would not).
            lines.append(f"{t.id} {t.status.value}: {why_not_runnable_mod.render_reason(why)}")
            choices += [{**c, "id": f"{t.id}.{c['id']}"} for c in why_not_runnable_mod.choices_for(t, why)]
        held_ct = len(remaining) - len(waiting)
        held_note = f" ({held_ct} held by you, not listed)" if held_ct else ""
        summary, detail = inbox_mod.fit(
            f"Nothing can run: {len(waiting)} task(s) remain{held_note}, none is eligible, nothing is in flight. "
            + " · ".join(lines))
        try:
            item = inbox_mod.create(self.layout, for_role="owner", subject="Pipeline idle — nothing can run",
                                    summary=summary, detail=detail, kind="question", from_="loop",
                                    allowed_responses=[], choices=choices or None,
                                    extra={"idle_fingerprint": fingerprint})
        except inbox_mod.InboxFull:
            return None
        state.update(fingerprint=fingerprint, item=item["id"], raised=now_iso(),
                     stuck={t.id: f"{t.status.value}:{t.updated}" for t in stuck})
        atomic_json(path, state)
        tasks_mod.log(self.layout, "pipeline_idle", "loop", item=item["id"], stuck=[t.id for t in stuck])
        return item

    def request_approvals(self) -> None:
        """Owner approval dispatch: a task that advance() parked in
        WAITING_FOR_HUMAN because its current digest is verified and reviewed but unapproved gets exactly one `approval`
        inbox item per digest. Answering that item (inbox.apply_approval) writes the digest-bound ApprovalRecord and
        re-advances the task. Also self-heals: an already-answered approval item whose record never landed (crash
        between the two writes) is re-applied here. Human-adapter tasks are not touched — their open attempt's
        collect() resumes them. Respects the per-role inbox cap: a full inbox means try again next iteration."""
        for task in tasks_mod.load_all(self.layout).values():
            if task.status != TaskStatus.WAITING_FOR_HUMAN or task.human_approval == HumanApproval.none:
                continue
            digest = task.delivery.digest
            if not digest or any(a.digest == digest and not a.superseded for a in task.delivery.approvals):
                continue
            if any(r["task_id"] == task.id and r.get("adapter") == "human" for r in jobs_mod.open_records(self.layout)):
                continue
            items = [i for i in inbox_mod.all_items(self.layout)
                     if i.get("task_id") == task.id and i.get("approval_digest") == digest]
            if any(i.get("status") == "open" for i in items):
                continue
            answered = [i for i in items if i.get("status") == "answered"]
            if answered:
                # Self-heal re-applies the item's own already-durable answer (a crash between the two writes),
                # never a new one: the identity rule must see who actually answered it, not this re-driver.
                healed_by = (answered[-1].get("answer") or {}).get("by") or "loop"
                inbox_mod.apply_approval(self.layout, answered[-1], by=healed_by)
                continue
            reviews = ", ".join(f"{r.role} {r.verdict.value}" for r in task.delivery.reviews
                                if r.digest == digest and not r.superseded) or "none required"
            summary, detail = inbox_mod.fit(
                f"{task.id} is verified and reviewed ({reviews}) on digest {digest[:12]} and needs your approval "
                f"to complete. {task.approval_note or ''} Acceptance: {task.acceptance} Artifacts: "
                + ", ".join(task.artifacts))
            try:
                inbox_mod.create(self.layout, for_role="owner", subject=f"Approve delivery: {task.id} — {task.title}",
                                 summary=summary, detail=detail, kind=inbox_mod.APPROVAL_KIND,
                                 allowed_responses=inbox_mod.APPROVAL_RESPONSES, free_text=True, from_="loop",
                                 task_id=task.id, approval_digest=digest)
            except inbox_mod.InboxFull:
                continue                                      # owner attention is the scarce resource: wait

    def settle(self) -> None:
        """Collect finished jobs; adopt running ones."""
        for rec in jobs_mod.open_records(self.layout):
            ad = REGISTRY.get(rec["adapter"])
            if ad is None:
                jobs_mod.set_phase(self.layout, rec["attempt_id"], "FAILED", error="adapter unavailable")
                if (rec.get("spec") or {}).get("kind") == "conversation":
                    conversations_mod.fail(self.layout, rec, f"adapter {rec['adapter']} unavailable")
                else:
                    tasks_mod.set_status(self.layout, rec["task_id"], TaskStatus.FAILED, actor="loop", note=f"{rec['attempt_id']}: adapter {rec['adapter']} unavailable")
                continue
            if rec["phase"] == "PREPARED":
                continue
            handle = rec.get("handle") or {}
            try:
                result = ad.collect(rec["spec"], handle)
                if result is None:
                    if rec["phase"] == "SUBMITTED":
                        rec = jobs_mod.set_phase(self.layout, rec["attempt_id"], "RUNNING")
                elif result.status == "FAILED" and result.error and "without result" in result.error and not ad.alive(handle):
                    result.error = f"lost: {result.error}"
            except Exception as exc:                          # noqa: BLE001 - the job's failure, not the loop's
                self._adapter_failed(rec, "collect", exc)
                continue
            if result is None:
                # Outside the adapter boundary above: a job's own progress report is advisory and must never be
                # mistaken for the adapter failing (observe() does not raise; this keeps it that way structurally).
                progress_mod.observe(self.layout, rec)         # one log line per reported stage
                continue
            try:
                self.ingest(rec, result)
            except Exception as exc:                          # noqa: BLE001 - the record's failure, not the loop's
                self._ingest_failed(rec, exc)

    # ------------------------------------------------------------ one iteration

    def once(self) -> str:
        """One iteration; returns the decision in force (RUN/PAUSE/STOP/RELOAD). Raises PluginError (before
        touching anything) while a required plugin is missing: `run()` reports that as BLOCKED instead."""
        start = time.perf_counter()

        def turn_s() -> float:
            return round(time.perf_counter() - start, 3)

        self._require_plugins()
        self.iteration += 1
        commands_mod.apply_all(self.layout)
        decision = runtime.read(self.layout).get("decision", "RUN")
        if decision in ("STOP", "RELOAD"):
            runtime.heartbeat(self.layout, "STOPPED" if decision == "STOP" else "RUNNING", iteration=self.iteration,
                              turn_s=turn_s())
            return decision
        # One real load of the store and one real scan of the open jobs for the whole turn: every step
        # below that used to call tasks_mod.load_all()/jobs_mod.open_records() on its own now works from this
        # same snapshot, and a write any step makes is visible to every step after it (tasks._update(),
        # jobs.write()) — never a second parse of 365 task files or a second scan of 1,380 job files per turn.
        tasks_snapshot = tasks_mod.load_all(self.layout)
        jobs_snapshot = jobs_mod.open_records(self.layout)
        with tasks_mod.turn_snapshot(tasks_snapshot), jobs_mod.turn_snapshot(jobs_snapshot):
            self.supersede_changed_attempts()  # Before reconcile ever launches or collects a now-stale attempt
            self.reconcile()             # collects finished work under every decision; launches only when the gate allows
            tasks_mod.reconcile_advance(self.layout, tasks_snapshot, {r["task_id"] for r in jobs_snapshot})
            # evidence-complete tasks never wait on a replay; a task with an open attempt stays put
            self.poll_capacity()
            if decision in ("PAUSE", "DRAIN"):
                if decision == "PAUSE":
                    runtime.heartbeat(self.layout, "PAUSED", iteration=self.iteration, turn_s=turn_s())
                else:
                    decision = self.drain()
                # Commits launch nothing, so they go on while paused or draining (1.13.0): the owner's commands and
                # the work reconcile() collected are records too, and a completed drain commits its last ones at once.
                done = checkpoint_mod.run(self.layout)
                self.commit_state(after_checkpoint=bool(done) or decision == "STOP")
            else:
                for task, name in scheduler.plan(self.layout, unattended=self.unattended):
                    self.dispatch_delivery(task, name)
                self.dispatch_reviews()
                self.dispatch_conversations()
                self.settle()                                             # synchronous adapters finish at once
                self.request_approvals()
                escalation_mod.route_approval_answers(self)
                self.request_owner_decisions()
                self.resume_plans()                                       # a crashed or stalled plan finishes here
                self.preflight_backfill()                                 # the preflight's own one-time sweep
                self.sweep_stalled()                                      # nothing stops silently
                self.alert_if_idle()
                done = checkpoint_mod.run(self.layout)                    # accepted work → git, exactly as accepted
                self.commit_state(after_checkpoint=bool(done))           # the loop's own records → git (1.12.1)
                runtime.heartbeat(self.layout, "RUNNING", iteration=self.iteration, busy=None,
                                  open_jobs=[r["attempt_id"] for r in jobs_mod.open_records(self.layout)],
                                  turn_s=turn_s())
            if getattr(self, "_lock", None):
                self._lock.touch()                                # cross-host liveness of the lock (locks.foreign_holder)
            if self.iteration % self.render_every == 0:
                render.render_all(self.layout, runtime=runtime.read(self.layout))
        return decision

    def drain(self) -> str:
        """DRAIN: nothing launches (the gate refuses every path), running jobs are collected and ingested by
        reconcile(); once no job is SUBMITTED/RUNNING the decision becomes STOP — and the workstation powers off when
        the owner asked for that (`shutdown_on_drain`). Held PREPARED records simply wait for the next start."""
        # A `human` adapter record waits for the owner, not for a machine: it must never keep the PC on.
        active = [r["attempt_id"] for r in jobs_mod.open_records(self.layout)
                  if r["phase"] in gate.ACTIVE_PHASES and r.get("adapter") != "human"]
        doc = runtime.read(self.layout)
        if active:
            runtime.heartbeat(self.layout, "DRAINING", iteration=self.iteration, open_jobs=active,
                              shutdown_on_drain=bool(doc.get("shutdown_on_drain")))
            return "DRAIN"
        tasks_mod.log(self.layout, "drain_complete", "loop", shutdown=bool(doc.get("shutdown_on_drain")))
        if doc.get("shutdown_on_drain"):
            shutdown_mod.schedule(self.layout, actor="loop")
        runtime.set_decision(self.layout, "STOP", "loop-drain")
        runtime.heartbeat(self.layout, "STOPPED", iteration=self.iteration, reason="drain complete", open_jobs=[])
        return "STOP"

    def poll_capacity(self) -> None:
        """Token-free codex window refresh (app-server RPC) when the observation is stale and something could send work
        to the Codex lane (scheduler.lane_in_use); claude windows arrive via streams."""
        try:
            from .adapters import codex_cli
            if "codex_cli" in REGISTRY and scheduler.lane_in_use(self.layout, "codex_cli"):
                codex_cli.poll_capacity(self.layout, max_age_s=codex_cli.POLL_MAX_AGE_S)
        except Exception as exc:                         # never let a usage probe kill the loop
            tasks_mod.log(self.layout, "capacity_poll_error", "loop", error=str(exc)[:200])

    def sleep(self) -> None:
        deadline = time.monotonic() + self.sleep_s
        while time.monotonic() < deadline:
            if self.layout.wake.exists():
                try:
                    self.layout.wake.unlink()
                except OSError:
                    pass
                return
            time.sleep(0.2)

    def run(self, max_iterations: int | None = None, reset_decision: bool = False) -> int:
        try:
            lock = FileLock(self.layout.lock, owner=f"supervisor pid {os.getpid()}").acquire()
            self._lock = lock
        except LockHeld:
            print("another supervisor holds state/.lock", file=sys.stderr)
            return 2
        try:
            blocked = self.plugins_blocked()
            if blocked:                                       # a missing protection is not a loop error to budget: refuse
                tasks_mod.log(self.layout, "plugins_blocked", "loop", reason=blocked)
                runtime.heartbeat(self.layout, "BLOCKED", reason=blocked)
                print(f"supervisor refuses to run: {blocked}", file=sys.stderr)
                return 1
            runtime.write(self.layout, status="RUNNING", pid=os.getpid(), started=now_iso(), decision=runtime.read(self.layout).get("decision", "RUN"))
            doc = runtime.read(self.layout)
            if reset_decision and doc.get("decision") == "RELOAD":     # a reload the loop never got to finish
                runtime.set_decision(self.layout, doc.get("after_reload") or "RUN", "loop-start", after_reload=None)
            elif reset_decision and doc.get("decision") == "STOP":
                runtime.set_decision(self.layout, "RUN", "loop-start")   # `supervisor run` = owner Start
            while True:
                try:
                    decision = self.once()
                except Exception:  # noqa: BLE001 - loop error budget
                    tb = traceback.format_exc()
                    tasks_mod.log(self.layout, "loop_error", "loop", traceback=tb[-2000:])
                    self.errors = [t for t in self.errors if time.time() - t < 600] + [time.time()]
                    if len(self.errors) >= 5:
                        # The breaker itself used to leave no trace beyond a bare heartbeat: log the trip as its
                        # own event (not just the five "loop_error" entries that led to it) and tell the owner
                        # what kept repeating, before returning — a human watching only the log or the inbox
                        # must see this stop, not just infer it from a gap. `dedup_key` is scoped to this trip's
                        # own cause (its normalized signature), the same way every other dedup_key in this
                        # codebase names its own subject (a task id, a plan id, ...) rather than one constant
                        # shared forever: a second trip with the SAME cause still opens no second item, but a
                        # later trip over a DIFFERENT cause is not silently dropped just because the owner
                        # already answered an earlier, unrelated one.
                        reason = "5 loop errors in 10 minutes"
                        last_error = tb.strip().splitlines()[-1][:300] if tb.strip() else "unknown error"
                        sig = escalation_mod.signature(last_error)
                        tasks_mod.log(self.layout, "loop_blocked", "loop", reason=reason, error=last_error,
                                      signature=sig, traceback=tb[-2000:])
                        summary, _ = inbox_mod.fit(f"The loop stopped itself after {reason}. Last error: {last_error}")
                        try:
                            inbox_mod.create(self.layout, for_role="owner", kind="question",
                                             subject="Loop stopped: repeated error",
                                             summary=summary, detail=tb[-4000:], free_text=True, from_="loop",
                                             dedup_key=f"loop_error_breaker:{sig}")
                        except inbox_mod.InboxFull:
                            # The owner's attention is already exhausted (MAX_OPEN_PER_ROLE): the heartbeat alone
                            # would otherwise be the only remaining trace of this trip.
                            tasks_mod.log(self.layout, "loop_blocked_item_dropped", "loop", reason="owner inbox full")
                        runtime.heartbeat(self.layout, "BLOCKED", reason=reason)
                        return 1
                    decision = "RUN"
                if decision == "STOP":
                    runtime.heartbeat(self.layout, "STOPPED")
                    return 0
                if decision == "RELOAD":
                    runtime.heartbeat(self.layout, "STOPPED", reason="reload requested")
                    # back with the decision the reload replaced: a paused loop stays paused (1.13.0)
                    after = runtime.read(self.layout).get("after_reload") or "RUN"
                    runtime.set_decision(self.layout, after, "loop-reload", after_reload=None)
                    return EXIT_RELOAD
                if max_iterations is not None and self.iteration >= max_iterations:
                    runtime.heartbeat(self.layout, "STOPPED", reason="max iterations")
                    return 0
                self.sleep()
        finally:
            lock.release()
