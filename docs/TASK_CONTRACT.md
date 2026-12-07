# Records: tasks, gates, decisions, issues, inbox, owner tasks

Everything the supervisor decides from lives under `state/` as YAML (one file per record) and is rendered to the
markdown projections at the project root (`TASKS.md`, `STATE.md`, `ISSUES.md`, `DECISIONS.md`, `HUMAN_INBOX.md`,
`OWNER_TASKS.md`). Projections are never parsed back and must not be edited.

## Task (`state/tasks/<ID>.yaml`)

The **contract** fields (what the setup skill and the Senior PM write; `supervisor task import` refreshes them from
`state/tasks_seed.yaml` for the ids you name):

| Field | Meaning |
|---|---|
| `id` | `T<phase>-<nn>` by convention (`T0-01`); anything unique works |
| `phase` | integer; the task is eligible only while `state/gates.yaml` says its phase is open |
| `title`, `objective` | one line; one paragraph |
| `owner_role` | the role id (routing entry) that does the work |
| `depends_on` | task ids that must be COMPLETE first (same or earlier phase) |
| `actions` | the steps, as the worker should take them |
| `artifacts` | repo-relative file paths or globs (`*?[`, `**`) the delivery must produce — **the floor**: a worker may add, never omit. Every entry must be able to match a file. `task import` and `task create` **refuse** an entry no file can ever satisfy, because the floor would fail every delivery forever: absolute or escaping paths, directories (`src/` — write `src/**/*.py`) and characters no file name can hold (`<id>`). They **warn** about, but accept, a legal name that reads like prose or a placeholder (`contact sheets`, `K1..K6`, `trial_1xx`, `round_N`, `{x}`) — `Final Report.md` and `out/xx.json` are real file names; an entry that already matches a file raises no warning |
| `tests` | prose: what must be true (for the worker and reviewers) |
| `evidence` | `auto` (default) / `commands` / `review` — whether a delivery must report at least one re-run command. `auto` keeps the pre-2.4.0 rule: a command is required exactly when `tests` is non-empty and the job ran on a model lane. `commands` requires one on any lane, even with an empty `tests`. `review` requires none — the named reviewer or the owner judges `tests` by reading the artifacts; a command the worker reports anyway is still re-run and must pass |
| `checks` | executable: `[{command, timeout_s?, cwd?}]` the supervisor re-runs on every delivery, whatever the worker reports; commands must match `verification.allowed_test_commands`. `cwd` must be the project root or inside `test_roots` |
| `test_roots` | directories, root-relative or absolute, a declared command's own `cwd` may point into — empty (default) means the project root only. A command whose entry carries `cwd` runs there with that directory's own `.venv` interpreter if it has one, else the supervisor's own; `cwd` outside `test_roots` is refused, never a silent fallback to the project root |
| `owned_paths` | roots the worker may write; `["."]` = exclusive (whole tree, nothing else writes meanwhile). Required for every model-lane task |
| `reviewer` | role ids whose ACCEPT is required (each reviews frozen inputs in its own lane) |
| `review_note` | guidance for the reviewers |
| `acceptance` | one sentence a reviewer can check without asking what you meant |
| `escalation` | free text: who decides when this goes wrong |
| `human_approval` | `none` / `required` (owner must APPROVE the delivery in the inbox; ACCEPT is the same answer) / `gate` |
| `approval_note` | what the owner should look at when approving |
| `cost_category` | `deterministic` / `local` / `claude` / `codex` / `human` / `mixed` / `paid` → default adapter via `routing.yaml cost_lanes` |
| `priority` | higher first among eligible tasks |
| `needs` | optional: `{duration_min, network, resource, resumable}` (2.9.0) — what the work's delivery requires, matched against the dispatched lane's own declared capability data (`registry.capabilities`); an unknown key, or a value of the wrong type, is refused (RF-27). The owner may write it anywhere a contract is written (create, import, patch); a plan may declare it only on the task it creates (`create_task`'s own optional fields), never add it to one that already exists. Sticky like `owned_paths`: a refresh that omits it leaves it as it was; an explicit empty block clears it, reported as `needs_cleared` rather than refused |
| `job` | optional: `{adapter, ...}` overrides the lane — `{adapter: python, fn, params}`, `{adapter: process, argv, timeout_s}` (it runs in the project root and ends by writing `result.json`, `{status, artifacts, notes}`, into the folder `$SUPERVISOR_RUN_DIR` names; a python `fn` is one a plugin registers with `registry.python_job(name, fn)` in its `setup()`), `{adapter: claude_cli, model?, effort?, tools?, prompt?/prompt_file?, write_scope?, timeout_s?, idle_timeout_s?}` (`timeout_s` = hard cap, `idle_timeout_s` = stop after this long quiet, 0 = never; defaults from routing.yaml `timeouts`), `{adapter: human, subject, summary, allowed_responses?, free_text?}` (ACCEPT, APPROVE or free text completes it; any other answer fails it with the answer as the note), `{adapter: claude_api, role?, api_credits?, max_tokens?}` (metered Messages API; `api_credits: true` opts this one task into the unattended switch's metered lane — see `docs/runbooks/claude_api.md`), or a plugin lane. **Writer rule, not a rule on the field** (2.9.0): the owner — any actor `gates.is_owner_actor` recognises (the CLI's `owner`, the Control Center's `owner-ui`, or any `owner-<channel>`) — may write any job block this way, including a literal `argv`, through a create, a seed import, a patch or `task.set_job`; a plan may write only `job.template` and typed `job.params` (never a literal command, never a first job on a task it did not create); nothing else may write one at all. `job` stays outside the contract fields above and never moves `contract_rev`: it names what the task runs, not the bar a delivery is judged against |

### Job templates (`config/job_templates.yaml`)

A project's own file (never shipped by the framework — a fresh project's copy is a commented, empty skeleton) that
declares the executable line a `process`/`python` job may run by reference: `{adapter: process, template: <id>,
params: {...}}` or `{adapter: python, template: <id>, params: {...}}` in place of a literal `argv`/`fn`. The file is
`{version: 1, templates: {<id>: {adapter, argv|fn, may_be_set_by: [owner|plan, ...], params: {<name>: {type:
path|enum|int|str|port, ...}}, probe?, timeout_s?, needs?, resumable?}}}`; a template whose `argv[0]` is a shell
(`sh`, `bash`, `cmd`, `powershell`, `pwsh`, `zsh`) is refused unless it is owner-only (`may_be_set_by: [owner]`). A
plan's `set_job` may only *reference* a template already in the file, and only one whose `may_be_set_by` includes
`plan` — a plan never authors a template or a literal command.

Every `process`/`python` job block is checked at the moment it is written — a seed import, a patch, `task.set_job`,
or a plan — never at dispatch: an unknown template, an undeclared or wrongly-typed parameter, a path outside its
declared roots, a port not on the allowed list, an unregistered python `fn`, or a secret-shaped parameter value is
refused once, with its own code, instead of discovered by running it. The result is stored on the task as
`job.preflight: {ok, at, template, probe_digest, detail}`, and the launch gate refuses to launch a `process`/`python`
job whose stored preflight is absent, failed, or was recorded against a different job block (or a template whose own
body has since changed) than the one now on disk — a task held this way reports `preflight_failed` as its
`why_not_runnable` reason (below). A pre-release job block with no stored preflight is backfilled by a one-time
sweep the first time the upgraded loop runs, so an older project is not stopped outright on upgrade day.

### Resource claims (`needs.resource`)

A named, exclusive resource a project declares under `config/routing.yaml`'s `resources:` section (the same section
a machine-wide lease already lives under), each with its own `may_be_claimed_by` list (default `["owner"]`) saying
who may write a `needs.resource` naming it — the owner may claim any declared resource; a plan may claim one only
when its name's `may_be_claimed_by` includes `"plan"`, checked on the **effective** need (the task's own `needs`
merged with its job template's), so a plan cannot reach an owner-only resource merely by selecting a template that
declares it. Naming a resource `config/routing.yaml` does not declare is refused outright, for owner and plan alike.
While a task holding a claim is running, another task declaring the same resource is held at the launch gate — not
dispatched and not spent — reported as `resource_claimed`, naming the resource and its current holder.

### Recovery plan refusal codes (`RF-nn`)

A recovery plan's validator (`supervisor.plans.validate`) and the write-time checks it shares code with refuse
whole on one of a closed set of named codes, each enforcing exactly one rule. `supervisor.plans.REFUSAL_RULES`
holds this same table in code; a test holds the two equal.

| Code | Rule |
|---|---|
| RF-01 | an operation's own `op` name, or a plan's `plan_schema`, is outside the closed vocabulary this release knows |
| RF-02 | a plan, an operation or one of its fields does not match the document shape this step declares (the wrong type, a missing key, or a key the shape forbids) |
| RF-03 | a field's own value carries a shell metacharacter, a line break, a carriage return or a NUL character, or a path separator outside a parameter declared as a path, or an operation not allowed to author executable content tries to. Six prose fields of a created or patched task — `title`, `objective`, `acceptance`, `review_note` and every entry of `actions` and `tests` — are screened for the NUL character only |
| RF-04 | `set_job`'s own operation document does not match its closed shape (exactly `op`, `task`, `template`, `params`, nothing else) |
| RF-05 | `set_job` names a template id that is not declared in `config/job_templates.yaml` |
| RF-06 | a templated parameter's value fails its slot's own declared type, range, pattern or allowed-values check |
| RF-07 | a path parameter resolves outside the roots its slot declares |
| RF-08 | a path parameter names something that does not exist, or a `set_job`'s simulated preflight fails |
| RF-09 | a plan's `set_job` names a template that is not declared `may_be_set_by: [plan]` |
| RF-10 | the plan as a whole exceeds a configured limit (`max_ops`, `max_creates`, or more than one `set_job`) |
| RF-11 | a `set_job` would give a task its first job, change an existing job's adapter or template, or replace a literal, owner-authored job block -- all owner-only moves |
| RF-12 | a `set_job` names a task that is neither the plan's subject nor one this same plan creates |
| RF-13 | an operation names a task outside the scope its kind may touch (the subject, a created task, or a direct neighbour) |
| RF-14 | an operation edits a task that has already reached a terminal status |
| RF-15 | a `create_task` sets one of the four fields a created task always inherits from its subject (`human_approval`, `escalation`, `phase`, `priority`), omits one of the four it must itself declare (`title`, `objective`, `owner_role`, `cost_category`), or a `patch_contract` touches any of the eight authority fields a plan may never set or revise |
| RF-16 | a `patch_contract` loosens a field that may only ever add, never remove or weaken (`checks`, `test_roots`, `evidence`, `owned_paths`), or touches `acceptance` at all, which a plan may never revise |
| RF-17 | the dependency graph a plan's edits would produce has a cycle, or leaves `resume.as: blocked_on_dependencies` waiting on nothing unfinished |
| RF-18 | a created or patched task's contract would park it with a warning (an unconfigured role, a check outside the allow-list) |
| RF-19 | the plan's subject no longer exists, or `expected_rev`/`subject.attempt` no longer matches the store -- the plan was proposed against a state that has since moved |
| RF-20 | the plan's subject has already reached a terminal status, or already has an open job |
| RF-21 | a field's own value is secret-shaped |
| RF-22 | the plan's subject is held by the owner |
| RF-23 | the role resolved to approve a plan is the same role that proposed it |
| RF-24 | an inbox answer names a choice the item does not carry |
| RF-25 | an inbox answer's `choices_digest` no longer matches the item as shown |
| RF-26 | an operation names one of the owner-only effects, never a plan operation |
| RF-27 | a task's `needs` block carries an unknown key, or a value of the wrong type |
| RF-28 | a declared `needs.duration_min` exceeds the lane's resolved timeout ceiling |
| RF-29 | `needs.resumable: true` is declared against a lane, or a job template, that does not support it |
| RF-30 | `needs.resource` names a resource `config/routing.yaml` does not declare |
| RF-31 | a plan selects a resource the project has not opened to a plan (`may_be_claimed_by` excludes `plan`) |
| RF-32 | an `agent.extend` command's result would push a job's total runtime past the lane's resolved ceiling |
| RF-33 | a task and its job's template both declare `needs.resource`, and the two disagree |
| RF-34 | two `create_task` operations in the same plan name the same task id |
| RF-35 | a plan's current operations no longer match the digest recorded when its approval was sought: the owner's, or the approval session's at its dispatch (the refusal's own text names the owner in both cases) |

### Typed choices (inbox)

An inbox item may carry `choices`: typed buttons, each `{id, effect, preconditions?}`, checked when the item is
created against the exact operation(s) this release can apply (one or several plan operations as a single
journalled plan, or one owner-only effect) — never prose a caller writes beside it. Each choice's shown `label` and
`detail` are always derived from its own effect, never from whatever text the caller passed; `answer()` refuses a
choice the item does not offer, or one whose `choices_digest` is stale (the item's own operand changed underneath
it), on the typed-button path exactly as on the plain keyword path, since both name the same choice. Free text typed
alongside a choice is kept as a comment and never becomes an effect on its own.

Since 1.13.0 `task import` (and its `--dry-run`), `task create` and `supervisor check` also **warn** about a
contract the project cannot serve: an `owner_role` or `reviewer` routing does not configure or has made inactive, a
check outside `verification.allowed_test_commands`, and a `job` whose adapter or python `fn` neither the framework
nor a plugin's manifest (`provides`) declares. No plugin is set up for this, so `task import --dry-run` and
`supervisor check` write nothing. `supervisor check` warns only about open tasks.

The **runtime** fields the supervisor maintains: `status`, `attempts` (one per dispatch), `history` (status
changes), `delivery` (`digest`, `verification`, `reviews[]`, `approvals[]`, all bound to the digest of the current
artifacts), `result`, `paths`, `notes`, `guidance` (from a diagnosis requeue or the owner's REQUEUE text — the next packet carries it), `forced`, `rev`, `contract_rev` (2.9.0 — bumped only when a contract field above actually changes, never by a status change, an attempt entry or a note, which move `rev` instead; a review's ACCEPT or an owner's approval recorded against an older `contract_rev` is superseded the moment a judged field — `tests`, `checks`, `acceptance`, `artifacts`, `reviewer`, `review_note`, `evidence` — changes under it; `actions`/`objective`/`title` move it too but never supersede anything, since they describe the work, not the bar it is judged against), `created`, `updated`.

### Lifecycle

```
NOT_STARTED/READY ─dispatch─▶ IN_PROGRESS ─delivery+verify ok─▶ WAITING_FOR_REVIEW ─all ACCEPT─▶ WAITING_FOR_HUMAN ─owner ACCEPT─▶ COMPLETE
                                   │                                   │ REVISE/REJECT                 │ MODIFY        │ REJECT
                                   │ verify fails                      ▼                               ▼               ▼
                                   ▼                            IN_PROGRESS (revision)          IN_PROGRESS (revision)  held (owner)
                                FAILED ─retry budget─▶ BLOCKED (diagnosis → requeue / defer / architect / owner)
```

Only `tasks.advance()` reaches COMPLETE: verification ok ∧ every required review ACCEPT on the current digest ∧
(no approval needed ∨ owner ACCEPT for this digest). A new delivery digest supersedes older verification, reviews and
approvals. An owner may force a status with a note (`supervisor task set-status --force --actor owner`); it is
persisted and rendered as *(forced)*.

An owner's answer on a pending approval forks the same way a reviewer's own verdict does, but not identically: MODIFY
(or REDO) takes the revision route REVISE already takes (`escalation.dispatch_revision`, the owner named as its
source); REJECT is a verdict on the approach, not a list of repairs, and holds the task for the owner instead
(`tasks.hold`) — the same durable, visible stop a deliberate Hold always is, never a revision and never left
IN_PROGRESS with nothing in flight.

Retry budget: automatic revisions by cause (`substance`, `infra`, `stall`, `review`, plus a `total` across all of
them; limits and the cause table are data in `routing.yaml escalation.budget`), the second revision of a distinct
failure on the role's `senior_model`. Once a cause's counter (or `total`) is spent, or a failure repeats a
signature already seen, retries stop: a verification, worker or stall exhaustion gets one bounded diagnosis by
the manager role (`routing.yaml escalation`) which can requeue with guidance, defer, hand to the architect, or
open an owner inbox item; a review escalation skips the diagnosis once its own cause's counter is spent —
another round would only repeat what the review already found — and opens the owner inbox item directly,
naming how many review rounds actually ran.

A **defer** names what releases the task, structurally: a `plan` (2.9.0) — `reason` (one paragraph: what it
repairs) plus `operations`, drawn from a closed vocabulary of six typed
steps, in this order and shape: `create_task` (a contract, the fields `supervisor task create` takes, never a
`job`; `phase` and `priority` default to the deferred task's own and may not be named), `add_dependency`/
`remove_dependency` (edges among the subject, a task the plan creates, or the subject's direct neighbours),
`patch_contract` (named contract fields only, never loosened), `set_job` (a template id and typed params, never a
literal command) and exactly one `resume` (always last, always on this task). `supervisor.plans` validates,
journals and applies it — the same mechanism an owner's own inbox choice uses, never a second writer. A plan the
validator refuses gets exactly one more session of the SAME diagnosis job to correct (`cause: continuation`),
carrying only the frozen evidence, the refused plan verbatim and its refusal list; corrected and re-validated, it
is proposed and released — a fresh retry budget, the task back to READY. Still refused after that one correction
(or when the correction's own role has no adapter registered at all), it reaches the owner with both versions of
the plan and both refusal lists, as one inbox item offering `cancel_task`/`hold` — never `apply_plan`, since what
reaches the owner here is refused whole either way. Whether a validated plan applies on its own or first needs one
approval session follows its authority class (`routing.yaml`'s `plan.authority`/`plan.approver`): touching
routing, authority or an existing task's own lane always reaches the owner, and creating a task is class A
(applies on the spot) or class B (one approval session against the role `plan.approver` resolves to, which
approves the plan, sends it back or raises it to the owner by its own verdict) by its own lane's metering. A
plan the approver sends back gets the same one correction from the diagnosis job that proposed it, with what
that verdict found as its refusal list, and the corrected plan returns to the approver; a plan that already
spent its correction on the validator's refusal, or is sent back a second time, reaches the owner as above. An
approval is bound to the operations as they stood when the approval session was dispatched: a plan changed
since is refused (RF-35) and not applied, and a plan refused at that point gets no correction and no owner
item — the stall sweep picks its subject up after `escalation.stall_grace_s`. The owner's own `apply_plan`
choice is reached instead of the approval session when no configured role is available, no adapter is
registered for it, its session ends without a usable decision, or no job is live behind the plan's approval
record. A defer whose plan the
supervisor refuses twice, or whose correction could never be dispatched, opens one owner decision item that says
why instead of parking the task silently: prose in `blocked_on` alone is never acted on. Capacity limits never
spend an attempt: the job is DEFERRED and continued (max 3 continuations) from its `HANDOFF.md`.

Nothing stops silently. A worker that ends **BLOCKED** goes straight to that diagnosis (no blind retry of the same
brief). An agent run that ends FAILED/PARTIAL, crashes, times out or is lost gets the normal revision budget. A
deterministic lane (process/python/plugin adapters) that FAILED is retried by the stall sweep after the grace
period, which doubles as its back-off. The failure detail always carries the worker's own notes and the head of its
`HANDOFF.md`. An owner REJECT/MORE_LIKE on a `human` task stands and is never retried.

The stall sweep (every loop iteration): a FAILED or BLOCKED task with nothing in flight and no open owner item, past
`routing.yaml escalation.stall_grace_s` (default 600), is escalated once for that stop (FAILED → retry within budget,
BLOCKED → diagnosis); if it is still unrouted a grace period later, one owner decision item is opened. Deliberate holds
are left alone: a stop the owner made (Hold / set-status), an open or snoozed owner item, an owner answer after
the stop, or a failed `human` attempt (the owner's own REJECT/MORE_LIKE). A diagnosis `defer` is not a hold (it
releases the task behind its dependencies or goes to the owner), so a task left BLOCKED by an older prose-only defer
is swept like any other stall. When the whole pipeline is idle (nothing
running, nothing eligible, nothing waiting on the owner, work remaining) for twice the grace period, one
**Pipeline idle — nothing can run** item lists the stuck tasks and what each waits for (once per stuck set).

The loop itself also stops, separately from any one task: five loop errors inside ten minutes trips its own
breaker, which logs `loop_blocked`, opens a **Loop stopped: repeated error** owner item naming the last error, and
exits — never just a heartbeat left at BLOCKED with the cause inferred from a gap in the log.

A COMPLETE task's checkpoint commit that fails stays `failed` and is retried automatically, within its own bound;
past that bound, or a `refused` digest mismatch, it needs a person — the owner clears the record, or forces one
more attempt right away with `supervisor checkpoint retry <task_id>` (`checkpoint.retry`), bypassing the automatic
bound.

### Verification (2.4.0)

A delivery's `tests` entries (`{command, exit_code, cwd?, timeout_s?}`) may each carry a `cwd` naming one of the
task's own `test_roots` (G2) — the verifier resolves the interpreter itself and refuses a `cwd` outside them rather
than falling back to the project root. The three re-run limits — per-command timeout, overall budget, command count
— are `routing.yaml verification.per_command_timeout_s` / `budget_s` / `max_commands` (G3; default 300/900/10, the
pre-2.4.0 constants); the tracked verify job honours the configured values, the inline path (`verification_job.
as_job: false`) clamps the two time limits to that same built-in ceiling because it runs inside the loop, holding
`state/.lock`. A command outside `verification.allowed_test_commands` fails naming the allowed list, not just the
configuration key (G5); `python -m ruff`/`python3 -m ruff`/`py -m ruff` are in the framework's own default list
beside the bare `ruff` forms. A declared path under `runs/` is dropped from the recorded artifacts like a volatile
store file, logged `artifacts_dropped`, never a containment failure (G4); a **contract** artifact under `runs/` or
under `state/` outside `state/decisions/` is refused at `task import`/`task create` time, because no file there can
ever satisfy a delivery. An automatic revision for a task whose `depends_on` is not yet COMPLETE is queued but held
at the launch gate (`waiting on <id> (<status>)`) rather than dispatched; it launches, within the same attempt id,
once the dependency reaches COMPLETE (G6).

**The declared-write check (2.11.0).** Once every declared command in `checks`/`tests` has run, a second whole-tree
snapshot is compared against the one verification already took just before any of them started, with the same
pruning on both sides. An addition — a path the first snapshot did not hold at all — is kept only when it lies
inside the task's own `owned_paths` or matches a root-relative glob in `verification.permitted_command_writes`
(`config/routing.yaml`; empty by default); a modification or deletion of a path the first snapshot already held is
refused unless its own key matches one of those same globs. Either way, a refused write is quarantined under the
attempt's own run directory and restored from the project's git history once the delivery is rejected, never
silently deleted. The refusal's own report keys are `command_write_refused_additions` (an addition the scope and the
glob list both missed) and `residue` (every refused path, before and after); a kept addition is only ever listed
under `command_write_additions`, which nothing refuses. Two stated limits, not fixed: a declared `test_roots` entry
that resolves outside the project is not scanned by this check at all, in either snapshot — work there is protected
by its own commits, review and CI, never by verification. And an addition this check keeps, inside the task's own
scope, is kept without becoming part of the reviewed delivery itself; the owner is told once, on both a clean and a
refused outcome, whether it was kept or refused.

**Dispatch-time conditions (2.12.0).** The allow-listed test commands, the three re-run limits above, the
environment base names, the declared-environment triple and the post-command scan's own permitted-write globs are
resolved once, at dispatch, beside the attempt's own baseline manifest; both the inline path and the tracked verify
job judge the delivery, and what its declared commands were permitted to overwrite, from that stored record, never
from the live `config/routing.yaml` — so a delivery that widens its own allow-list after dispatch is judged by what
it was promised, not by what the configuration later becomes. A conditions record never written for this attempt —
never produced for this job's kind, or unreadable — falls back to the live configuration and says so in the outcome's
own detail rather than passing silently. One of the three dispatch-time records that WAS written and is later found
missing or changed before verification reads it refuses the delivery instead, naming which record and what is wrong
with it; the digest each one gets the moment it is written, carried on the job's own record rather than beside the
files themselves, is what makes that comparison possible regardless of when the job was dispatched.

**Record digests (2.12.1).** Each of the three dispatch-time run-directory records (`before_manifest.json`,
`authority_before.json`, `conditions.json`) gets a sha256 digest the moment it is written, carried on the job's own
record as `record_digests` — written on every dispatch, empty when none of the three was owed. Verification checks
each record's current bytes against its own dispatch-time digest before trusting anything the record holds, never
only comparing them to each other: one that no longer matches — deleted, or rewritten — refuses the delivery instead
of reading the record as it now stands or silently falling back. A job record with no `record_digests` block at all
is read exactly as verification has always read one, whatever its own dispatch date — a job kind that never owed one,
or a version that never wrote one; absence alone is never, by itself, a reason to refuse.

**Protected paths (2.12.0).** A contract's `owned_paths` may not name the project's own `secrets/`, `.git` or
`state/` folder — `state/` except a decision record (`state/decisions/`) and the seed file at the store root —
checked the way the platform does (a leading `./` and a differing case name the same folder), at `task
create`/`task import` and at a plan's seed import alike. Declaring the configuration folder, the run folder, the
whole root (`.`) or a bare wildcard (`*`) stays legal but warns exactly once, naming the entry, both at creation and
in the store-wide reader; a plan's own create/patch route is warned the same way and never refused.

## Gates (`state/gates.yaml`)

```yaml
phases:
  0: {requires: []}
  1: {requires: [G0]}
  2: {requires: [G1], note: "docs may start on G0"}
gates:
  G0: {status: OPEN, phase: 0, owner_ack_required: true, evidence_required: true, evidence: [], passed_at: null, owner_ack: null}
```

A phase is open when every gate in `requires` is open; an unlisted phase is closed. A gate is open when its status is
PASSED **and** its declared requirements are met: `evidence_required: true` needs a non-empty `evidence` list,
`owner_ack_required: true` needs an `owner_ack` recorded by an owner actor (`owner`, `owner-ui`). Both keys default
to false when absent. `supervisor gate set G0 PASSED --evidence path1,path2 --actor owner` and `supervisor gate ack
G0` (or the Control Center's *Acknowledge gate* button) record it; the set is refused with a clear error when the
evidence is missing or when a non-owner actor (an agent, the default `cli`) tries to pass an owner gate — an owner's
own PASSED doubles as the acknowledgement. `gate set` is refused the same way, naming the gate id, for a status
word outside the declared set, for a gate id the gate record never defined (`gate set` only records a status, it
never creates one), and for a second PASSED on a gate already PASSED (move it to OPEN or FAILED first if it
genuinely needs to be passed again — a replay of the exact same command is treated as a no-op, not a second
refusal). Gates are not necessarily linear — a phase may require a gate from a non-adjacent phase.

## Decisions (`state/decisions/D-nnn-<slug>.md`)

Markdown with YAML front matter (`id`, `date`, `title`, `status: proposed|accepted|superseded`, `decided_by`,
`supersedes?`) and sections *Context*, *Decision*, *Consequences*. Written by agents inside their owned paths, by the
owner, or from a Control Center chat reply ("convert to decision"). Rendered index: `DECISIONS.md`. A decision record
is the one kind of file under `state/` a task can deliver: listed in `artifacts`, it is frozen in the delivery digest
like any other file, so reviews and the owner's approval cover it (earlier versions dropped it as a store file).

## Issues (`state/issues/I-nnn.yaml`)

`id, created, status: open|resolved|wontfix, severity: blocking|high|medium|low, title, owner_role,
resolution_task?, systemic?, notes[]`. Escalation opens one when retries are exhausted; agents and the owner may add
them.

## Inbox (`state/inbox/H-nnn.yaml`)

`kind: question|decision|approval|gate|round|spend|policy`, `for` (role, normally `owner`), `from`, `subject`,
`summary` (≤ 600 chars, what the owner must act on first), `detail` (optional, ≤ 8000 chars: the full text when the
summary had to be cut — `inbox.fit()` makes the split; the Control Center shows it behind "Show full message"),
`allowed_responses` (default `ACCEPT, REJECT, MODIFY, REDO`), `free_text`, `evidence[]` (repo-relative paths: images
render as thumbnails, markdown inline), `items[]` (sub-options), `task_id`, `attempt_id`, `approval_digest`. At most 3
open items per role: the owner's attention is the scarce resource. A human gate never times out.

A `decision` item (`REQUEUE / CANCEL / DEFER`, plus `resume: review|delivery|task`) is opened for a task BLOCKED with
"owner decision needed" and when a diagnosis hands a FAILED task to the owner. REQUEUE resets the budget that stopped
the task — and the task's escalation budget (spent revisions, failure signatures), so the next failure gets the normal
revisions again — and puts it back where it stopped, CANCEL cancels it, DEFER leaves it. Text typed with the button
("REQUEUE use the cached outputs") is written to the task's `guidance`: the next delivery brief carries it (whatever
the prompt source — the default brief, a job's own `prompt`/`prompt_file`), or, for a review resume, the next review
brief of that digest. It is also kept as a note. The outcome is written to the item as `applied`; a re-applied item
never adds the guidance or the reset twice.

## Owner tasks (`state/owner_tasks.yaml`)

`id: OT-nnn, title, status: open|done|snoozed, priority, blocks: [task ids], guidance`. Things only the owner can
do (log in, install, pay, decide). Marking one `done` re-queues the FAILED/BLOCKED tasks it blocked.

## Seed file (`state/tasks_seed.yaml`)

```yaml
tasks:
  - id: T0-01
    phase: 0
    title: Project skeleton and test runner
    objective: ...
    owner_role: engineer
    depends_on: []
    actions: [...]
    artifacts: ["src/**/*.py", tests/test_smoke.py]
    tests: ["python -m pytest passes"]
    checks: ["python -m pytest -q"]
    owned_paths: ["."]
    reviewer: [code_review]
    acceptance: ...
    escalation: chief_architect
    human_approval: none
    cost_category: claude
```

`supervisor task import` is idempotent: it creates what does not exist and leaves existing tasks alone unless
`--update-contracts T0-01,T0-02` names them. It goes through the command queue (`task.import`), so a corrected seed
also reaches a running supervisor — an agent that fixes a contract in the seed can have it applied without anyone
stopping the loop. `--dry-run` runs the same validation and prints what would be created and refreshed, writing
nothing (safe while the loop runs; use it before an import into a live project).
