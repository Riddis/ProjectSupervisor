# Architecture

One Python package, one process per role of the system (loop, UI, CLI), one directory of YAML as the truth.

## Invariants

1. **Single writer.** Whoever holds `state/.lock` (normally the running loop) is the only process that mutates
   `state/`. Everyone else — CLI, Control Center — writes a command file (`state/commands/<id>.json`) that the lock
   holder applies within one iteration (`commands.py`). With no loop running, the CLI/UI take the lock and apply the
   command themselves. Handlers are idempotent by command id.
2. **One transition function.** `tasks.advance()` is the only path to COMPLETE through records; `tasks._evaluate()` is
   the rule. The one exception is an owner force (`tasks.set_status(..., force=True)` with `actor="owner"` and a
   note), which is persisted on the task as `forced`, rendered and logged.
   Every status change happens inside the store lock, deciding from the freshly read document.
3. **One launch gate.** Every job — delivery, review, revision, continuation, verify job, chat turn — reaches an
   adapter's `submit()` only through `Supervisor.launch()`, which asks `gate.check()`: owner decision, measured
   capacity, concurrency limits, file ownership. A refused job waits as PREPARED; nothing is dropped or spent.
4. **Verification trusts nothing it did not observe.** Artifacts are hashed; the working tree is compared before and
   after; declared tests and contract checks are re-run from an allow-list, never through a shell.
5. **Reviews are independent.** Frozen inputs (sha256 manifest), a different vendor lane than the producer, read-only
   tools, never the producer's self-assessment. A changed input invalidates the review.
6. **Credentials never reach a prompt or a log.** `policy.assert_packet_clean()` refuses; `tasks.log()` redacts;
   `process.scrub_env()` strips the child environment.
7. **Crash-safe at every point.** Job records are written before launch; adapters can `recover()` a handle after a
   crash; the loop reconciles open records before dispatching anything.
8. **Projections are views.** `render.py` rewrites the markdown files every iteration from the store; they are
   excluded from verification manifests and never parsed.

## Modules (supervisor/)

| Module | Role |
|---|---|
| `paths.py`, `project.py` | project root discovery (`SUPERVISOR_ROOT` → nearest `project.yaml`), `project.yaml` access |
| `plugins.py` | loads a project's `plugins/`; the registry of hooks (adapters, checks, UI, screens, projections, CLI, python jobs, config sections); which plugin is calling; the internal-import scan |
| `plugin/` | the public plugin API (`docs/PLUGIN_API.md`): the only part of the framework a plugin imports; it may import internals, nothing imports it |
| `api_contract.py` | gate G2: records `supervisor.plugin`'s contract in `docs/plugin_api.json` and checks it against the code, the docs and the last release |
| `testing.py` | unstable helpers for plugins' tests (temporary project, fake lane, loop driver, UI client) |
| `yaml_edit.py` | edits to hand-authored YAML (routing.yaml, project.yaml) that change only what they edit |
| `store.py`, `locks.py` | YAML documents with revisions and compare-and-swap; the OS-level file lock |
| `models/` | pydantic schemas: `Task`, `Delivery`, records (`Decision`, `Issue`, `InboxItem`, `Gate`, `OwnerTask`) |
| `tasks.py` | the task store, `advance()`, delivery/verification/review/approval records, the single log path |
| `gates.py` | phase/gate eligibility |
| `scheduler.py`, `gate.py` | what to dispatch now; the one launch gate; ownership overlap |
| `needs.py` | declared task `needs` (`duration_min`, `network`, `resource`, `resumable`) matched against a lane's declared capability data (`capabilities.py`), the match's ceilings taken from `timeouts.py`; named resource claims (`config/routing.yaml resources:`, the same section a machine-wide `leases.py` lease lives under) |
| `capabilities.py` | a lane's own declared capability data (what `needs.py`'s match reads) |
| `timeouts.py` | the duration ceiling a `needs.duration_min` refusal and a job template's own `timeout_s` cap are both resolved against |
| `leases.py` | the machine-wide lease `config/routing.yaml resources:` also carries |
| `templates.py`, `preflight.py` | `config/job_templates.yaml` (project data; a fresh project's own copy, shipped by the template, is a commented, empty skeleton with no project's recipe in it): loads and validates it; checks a `process`/`python` job block against it at write time and stores the result as `job.preflight` |
| `why_not_runnable.py` | one computed reason a non-terminal task is not running, from the same primitives the launch gate checks — read by the idle alert, the Overview and a task's own page |
| `loop.py` | `Supervisor`: apply commands → honour decision → reconcile → settle → dispatch → render → sleep |
| `jobs.py` | durable job records (`state/runtime/jobs/`), phases PREPARED → SUBMITTED → RUNNING → DONE/FAILED |
| `adapters/` | `base` (interface), `python`, `process`, `claude_cli`, `claude_api`, `codex_cli`, `human` |
| `packets.py` | delivery/review/revision briefs (role card + contract + ownership + result contract) |
| `verify.py`, `verify_job.py` | deterministic verification; the tracked process job that runs the commands; the own-writes ledger (`state/runtime/own_writes.jsonl`) that excuses the supervisor's own edits to the working tree |
| `review.py` | review dispatch on frozen inputs, invalidation, same-vendor fallback |
| `escalation.py`, `diagnosis.py` | retry budgets, failure signatures, the manager → architect → owner exception route |
| `plans.py` | the recovery plan a diagnosis may propose: a typed document of six closed operations, validated, journalled and applied by the same mechanism an owner's own inbox choice uses |
| `inbox.py`, `owner_tasks.py`, `decisions.py`, `conversations.py` | the human-facing stores (an inbox item may carry typed `choices`, buttons backed by a checked effect); Control Center chat threads |
| `capacity.py`, `_vendor/usage_policy.py` | measured subscription windows and reserves per engine |
| `checkpoint.py` | commits exactly the accepted contents of a COMPLETE task |
| `state_commit.py` | commits the loop's own records (`state/` and the projections), only those paths, after a checkpoint and at most every 15 minutes (1.12.1) |
| `policy.py` | credential isolation (packets, logs, child env) + plugin packet screens |
| `commands.py` | command files and their handlers |
| `runtime.py`, `shutdown.py` | heartbeat/decision document; drain-then-power-off |
| `render.py` | the markdown projections |
| `settings.py` | the few routing.yaml knobs the UI may edit (round-trip YAML, comments preserved) |
| `doctor.py`, `migrations.py`, `template.py` | health checks; version migrations; `supervisor init` |
| `ui/` | FastAPI + Jinja + HTMX Control Center: overview, roadmap, tasks, agents, inbox, chat, log, owner tasks, settings |
| `cli.py` | `supervisor ...` |

## A job's life

```
scheduler.plan() ──▶ Supervisor.dispatch(task, adapter)
                       adapter.prepare()  → spec (packet written to runs/<task>/<attempt>/)
                                             a templated process/python job resolves its stored `job.preflight`
                                             here (preflight.resolve_for_launch); a stale or failed one raises
                                             rather than launching
                       jobs.prepare()     → durable record (PREPARED)            ← crash here: reconcile relaunches
                       Supervisor.launch() → gate.check() → adapter.submit() → handle (SUBMITTED)
                                             gate.check() also re-matches `needs` against the lane, and holds a job
                                             whose declared `needs.resource` is already claimed by another running
                                             task (why_not_runnable's `resource_claimed`)
                     … each iteration: adapter.collect(spec, handle) → None (RUNNING) | Result
                       Supervisor.ingest(rec, result)
                         delivery: digest artifacts → tasks.record_delivery → verify (inline file checks,
                                   commands as a tracked verify job) → tasks.record_verification → tasks.advance
                         review:   review.ingest → tasks.record_review → advance; REVISE → revision attempt
                         DEFERRED/handoff: requeue a continuation (bounded)
                       jobs DONE
                       tasks.advance() → COMPLETE ──▶ checkpoint.checkpoint(): commits exactly the accepted paths
```

A `process`/`python` job block is checked once, at write time (import, patch, `task.set_job`, or a plan), against
`config/job_templates.yaml` (`supervisor.preflight`) — never at dispatch — and the verdict stored as `job.preflight`;
the diagram's own resolve step above only re-reads that stored verdict, it never re-runs the check.

## A plan's life

A `defer` — the structural half of an escalation's diagnosis — names a `plan`: a reason plus `operations`, each one
of six typed, closed steps (`create_task`, `add_dependency`/`remove_dependency`, `patch_contract`, `set_job`, and
exactly one `resume`, always last). `supervisor.plans` validates the whole document, journals it, and applies it —
the same applier an owner's own typed inbox choice uses.

Whether a validated plan applies on its own or first needs one owner decision follows its authority class, the
highest of its own operations' (`config/routing.yaml`'s `plan.authority` may tighten any operation's class per
project, never loosen one). `add_dependency`, `remove_dependency`, `patch_contract` and `resume` are routine
repair and apply on the spot (class A). `create_task` is shaping work needing one approval session (class B)
unless the task it creates names a metered lane or a declared duration past the lane's own policy cap, which
raises that creation to the owner's own class instead.
`set_job` on a task the plan does not itself create is a parameter diff and applies on the spot (class A); on a
task the same plan creates it takes that creation's class.

The eight authority fields (`human_approval`, `escalation`, `cost_category`, `owner_role`, `phase`, `priority`
among them) are refused outright by the validator before any class is asked, and
none of the six operations can touch `config/routing.yaml` at all — "reaches the owner" and "refused outright"
are different outcomes, and routing/authority only ever gets the second.

Class B is judged by a dedicated review dispatch, not routed straight to the owner: `plan.approver` names, in
order, the role `open_plan_review`/`apply_plan_review` resolve to for a class B plan — a confined, read-only
session that approves it outright, sends it back with its own findings, or raises it to the owner when its
verdict says so. An approval is bound to the plan's operations, and to the task revisions they were written
against, as they stood when that session was dispatched: a plan changed since is refused (RF-35) and not
applied. Four things make a class B plan fall back to the owner's own `apply_plan` choice, the same one the
owner class always reaches, each with its reason named: no name on that list resolves to an available role, no
adapter is registered for the resolved role, the session ends without a usable decision, or no job is live
behind the plan's approval record.

A plan gets exactly one corrective session of the diagnosis job that proposed it, whether the validator refused
it or the approver sent it back; a corrected plan the approver sent back returns to the approver. Refused a
second time by either, it reaches the owner as a refused document with both refusal lists; a plan sent back
that no diagnosis proposed stays refused. A plan the applier refuses after an approving verdict gets no
correction and no owner item: the stall sweep picks its subject up after `escalation.stall_grace_s`.

## A resource claim

A project may declare a named, exclusive resource under `config/routing.yaml`'s `resources:` section (the same
section a machine-wide lease lives under), each with its own `may_be_claimed_by` (default `["owner"]`) saying who
may *write* a `needs.resource` naming it. That list binds only a plan's own write — checked on the task's effective
`needs.resource` (its own `needs` merged with its job template's) so a plan cannot reach an owner-only resource by
selecting a template that declares it — the owner may claim any declared resource no matter what the list says.
Naming a resource `config/routing.yaml` does not declare at all is refused outright, for owner and plan alike. That
write-time check is separate from the launch gate's own, which binds every writer alike but asks a different
question — not who may hold this claim, but who holds it now: while a task holding a claim is running, another task
declaring the same resource is not dispatched and not spent, reported as `why_not_runnable`'s `resource_claimed`,
naming the resource and its current holder, until the holder's own job ends.

## Data on disk (project)

```
state/tasks/*.yaml  state/gates.yaml  state/decisions/*.md  state/issues/*.yaml  state/inbox/*.yaml
state/owner_tasks.yaml  state/conversations/*.jsonl  state/log.jsonl
state/commands/*.json (+applied/)  state/runtime/{supervisor.json, usage_*.json, jobs/*.json, wake}
runs/<task>/<attempt>/{prompt.md, stdout.jsonl, stderr.txt, result.json, HANDOFF.md, verification.json, ...}
```

`runs/`, `state/runtime/`, `secrets/`, `uploads/` are git-ignored. A task's accepted work is committed by its checkpoint;
the loop's own records under `state/`, with the projections, by state commits; what `supervisor migrate` rewrites, by
its own commit. Each names its paths, so nothing else in the working tree (the owner's edits, work not yet accepted)
is ever swept in.

Test-runner scratch in run directories (`supervisor/scratch.py`): an attempt's top-level `pytest*`/`basetemp*`
directories (agents run pytest with `--basetemp` inside their own run directory) and the verifier's leftover
`runs/pytest_tmp/verify_<task>_<time>` are removed when the next delivery attempt of the task is dispatched, when
the task reaches COMPLETE or CANCELLED, and once per loop start for finished tasks. A job still open keeps its own;
nothing else in a run directory is touched. Because `runs/` is excluded from every manifest and from git, nothing
else would ever notice what accumulates there.
