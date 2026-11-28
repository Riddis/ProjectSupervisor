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
| `needs.py` | declared task `needs` (`duration_min`, `network`, `resource`, `resumable`) matched against a lane's declared capability data; named resource claims (`config/routing.yaml resources:`) |
| `templates.py`, `preflight.py` | `config/job_templates.yaml` (project data, never shipped by the framework): loads and validates it; checks a `process`/`python` job block against it at write time and stores the result as `job.preflight` |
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
the same applier an owner's own typed inbox choice uses. Whether a validated plan applies on its own or first needs
one owner approval session follows its authority class (`config/routing.yaml`'s `plan.authority`/`plan.approver`):
touching routing, authority or an existing task's own lane always reaches the owner; creating a task is class A
(applies on the spot) or class B (one approval session) by its own lane's metering. A plan the validator refuses
gets exactly one corrective session of the same diagnosis job before it reaches the owner as a refused document with
both refusal lists.

## A resource claim

A project may declare a named, exclusive resource under `config/routing.yaml`'s `resources:` section, each with its
own `may_be_claimed_by` (default `["owner"]`). A task's effective `needs.resource` (its own `needs` merged with its
job template's) is checked at write time against that list, and again by the launch gate at dispatch: a task
claiming an already-held resource is not dispatched and not spent, reported as `why_not_runnable`'s
`resource_claimed`, naming the resource and its current holder, until the holder's own job ends.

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
