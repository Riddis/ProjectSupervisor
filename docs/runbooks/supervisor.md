# Runbook — supervisor loop

- Start: the project's `tools\run_supervisor.ps1` (restarts the loop when it exits with code 3 = reload) or directly
  `.venv\Scripts\python.exe -m supervisor run` from the project folder (holds `state/.lock`; exit 0 = stopped, 3 =
  reload requested, 2 = another supervisor runs, 1 = blocked after 5 loop errors in 10 min). `start_supervisor.bat`
  does this plus the Control Center.
- Which project: `SUPERVISOR_ROOT` if set, else the nearest ancestor of the working directory with a `project.yaml`.
- Single writer, two kinds of mutating CLI command. Most task commands (`task set-status/create/set-job/deliver/
  verify/review/approve/advance/note/import`, `pause/resume/stop/reload/drain`, `cmd <kind> <json>`) go through
  `submit_or_apply`: with a loop running they queue a command file the loop applies; without one the CLI applies
  them directly. The few that write `state/` themselves (`gate set/ack`, `inbox answer`, `migrate`) refuse while a
  supervisor holds `state/.lock`; stop the loop first, or use the Control Center / `supervisor cmd` equivalents
  (`gate.set`, `gate.ack`). `inbox answer` also refuses outright for a session that carries the job's own attempt
  marker (`SUPERVISOR_ATTEMPT`), lock or no lock: it writes directly, with no command ever queued, so it is not
  routed through the owner-only rules the command queue's own `inbox.answer` is judged by; such a session is
  pointed at `supervisor cmd inbox.answer --payload ...` instead, the queued form those rules do judge. An
  unmarked interactive session answers exactly as before.
- Authority rules for who may do what (2.12.0): a queued command whose own submitting route is tagged as a job's
  own attempt is refused for `task.deliver`, `task.verify`, `task.review`, `task.approve`, `plan.apply`, and a
  `task.set_status` whose payload carries `force` (the same kind with no `force` is unaffected — every ordinary
  manual transition a job makes is still legitimate traffic). A queued `inbox.answer` from a job is refused the
  same way when its payload names a choice, or when the item it answers is an approval; a job's free-text answer
  to a plain question put to its own role, and an answer naming no choice an item actually carries, are
  unaffected. Independently, `task.approve`, an inbox answer that resolves into an approval, and each of the six
  owner-only plan effects (`apply_plan`, `cancel_plan`, `cancel_task`, `hold`, `release_hold`, `diagnose_now`)
  require an owner actor and are refused before anything is written. Neither check is a boundary against a
  deliberate actor: a session that clears its own job tag and claims an owner identity satisfies both. Every
  verification, review, delivery and approval record also names the route it arrived by (`loop` or
  `interactive`, never `job`) and its actor's
  identity class.
- Control (any shell or the Control Center): `supervisor pause` (dispatch stops at the next iteration, running jobs
  finish), `resume`, `stop`, `reload`, `drain [--shutdown]`. These queue command files in `state/commands/`; the loop
  applies them within one iteration (≤ 5 s; immediately via the wake file). With no loop running the CLI applies
  them directly.
- Any other owner action is also a command: `supervisor cmd task.note --payload '{"task_id":"T0-01","note":"..."}'`,
  `task.set_priority`, `task.set_status`, `task.approve`, `gate.ack`, `gate.set`, `capacity.reset`,
  `lane.reset` (`{"lane": "<adapter>"}`), `owner_task.set_status`, `agent.terminate`, `agent.note`, `conversation.*`, `system.shutdown[_cancel]`.
- Jobs: every attempt has `state/runtime/jobs/<task>.a<n>.json` (PREPARED → SUBMITTED → RUNNING → DONE/FAILED). On
  start the loop reconciles these before dispatching: PREPARED is launched under the same id, live children are
  adopted, finished ones ingested, dead ones marked lost. Never delete these files while a job may be running.
- A task's `job` block selects the adapter (`docs/TASK_CONTRACT.md`); without one, `cost_category` →
  `routing.yaml cost_lanes`, except that a model category (claude/codex/mixed/paid) runs on the owner role's own
  lane (`routing.yaml roles.<owner_role>.adapter`) when the role configures one. A role
  with `active: false` is never dispatched: its tasks are parked with a `schedule_skip` log entry until the owner
  activates the role.
- Limits (`config/routing.yaml: limits`): `max_agent_jobs` (model-lane jobs of any kind), `max_resource_jobs`
  (plugin lanes with `gpu = True`). Tasks whose `owned_paths` overlap a running job's are never dispatched together.
- Capacity: `state/runtime/usage_claude.json` / `usage_codex.json` hold the measured windows; a lane below its
  reserve defers (no attempt spent) until the reset or an owner `capacity.reset`.
- `--unattended`: a `claude_cli` pick becomes `claude_api` while API credits remain, but only when
  `routing.yaml capacity.unattended_prefers_api_credits` is true (needs a key; see `claude_api.md`). With the
  preference off the pick stays on `claude_cli` and waits on its capacity gate. Interactive runs never take this
  branch.
- Observability: `supervisor status` (STATE.md's summary with the live runtime record; writes nothing), `supervisor
  supervisor` (runtime JSON), `state/log.jsonl` (events, redacted), `runs/<task>/<attempt>/` (prompt, stdout,
  result.json, verification.json, HANDOFF.md).
- Loop error budget: five exceptions in ten minutes → status BLOCKED, exit 1; read the `loop_error` events.
- Checkpoint: the moment a task reaches COMPLETE the loop commits exactly its accepted paths (`git add`/`git commit`
  scoped to those paths plus the task's own record), recorded on the task as `checkpoint: {status, ...}`
  (`committed`/`unchanged`/`refused`/`skipped`/`failed`). A transient `failed` (an `index.lock`, say) and a crash-
  interrupted `committing` are retried automatically up to three times; past that, or on a `refused` digest mismatch
  (the accepted bytes changed after acceptance), an owner issue names the fix. Once the owner has dealt with the
  underlying problem, force one more attempt with `supervisor cmd checkpoint.retry --payload '{"task_id": "<id>"}'`
  (or the Control Center) — `checkpoint()` itself still decides refused/failed/committed/unchanged; the command only
  gets it called again. Any write the checkpoint itself makes to a path another task's own in-flight verification is
  scanning is recorded first in the own-writes ledger (`state/runtime/own_writes.jsonl`, one JSON line per write,
  `{path, before, after, actor, why}` as sha256 digests) — the same mechanism that already excuses an owner's
  Settings edit made mid-delivery — so that change is attributed to the checkpoint, never charged to, or reverted
  by, a different attempt's verification.
- Why a task is not running: the idle alert, the Overview's "Up next" card and a task's own page all read one
  computed reason, `supervisor.why_not_runnable`, one of ten closed codes — `unmet_dependency`, `phase_gate`,
  `role_inactive`, `lane_unregistered`, `preflight_failed`, `capacity_floor`, `resource_claimed`, `awaiting_review`,
  `awaiting_approval`, `needs_mismatch` — computed from the same primitives the launch gate itself checks, so the
  reason shown can never drift from the reason the task is actually held for. The loop's own PAUSE/DRAIN/STOP
  decision is read once, ahead of this, as a separate reason that blocks every task identically; a held task is
  excluded before this is ever computed, since a hold is the owner's own call. Each code offers only the choices
  (`diagnose_now`, `cancel_task`, `hold`) that could actually change it — `resume` is never one of them, since every
  code names a structural fact a bare status change does not clear.
