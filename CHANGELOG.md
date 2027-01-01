# Changelog

All notable changes to the framework. Versions follow semver: patch = fix, minor = feature or new plugin hook,
major = a change that needs `supervisor migrate` (and says so under **Migration**).

## 2.14.0 — 2026-12-31

**No state or config shape change.** No stored document's shape moves in this release, so `supervisor migrate`
is unchanged and this release adds no migration step. A new project gets everything below from `supervisor init`;
a project set up before this release takes the changed skills with `supervisor skills update` and copies the
practice files and the card sentences it wants by hand (the last entry says why and how).

- **Added: four practice files beside the role cards, and the cards point at them.** `agents/_practice_tests.md`
  (what makes a test worth keeping: expected values from an independent source, mocks only at the system's edge,
  a failing run before the change, what weakening a test owes), `agents/_practice_bugs.md` (one failing command
  before any theory, then shrink, ranked hypotheses, one variable at a time), `agents/_practice_design.md` (a
  module's shape, the record a removal needs before the cut, the `shortcut:` comment, an advisory smell list) and
  `agents/_practice_slicing.md` (cutting a work package into tasks: a slice that can be verified alone, one fresh
  session each, a wide rename as expand / migrate / contract, what stays an open question). Nothing appends them
  to a brief: a role reads one only when its card sends it there, so a task that touches no test does not carry
  the test rules. The suite holds every pointer to a shipped file, and every shipped file to a pointer and a line
  in `agents/README.md`.
- **Changed: the template's engineer, code review, senior PM and chief architect cards.** The engineer lists
  every place a change must reach before writing, starts a bug or a slowdown from one command that fails on the
  reported symptom (this replaces "Reproduce a bug before fixing it"), keeps error handling and validation on
  code it moves, and marks a deliberate shortcut with a `shortcut:` comment. The reviewer reads the callers of
  what changed, gives a defect its concrete case (this input or situation, this wrong result), tries the values
  either side of each limit, reports behaviour nobody asked for, says what happens if a finding is left, and ends
  its summary with a `Not checked:` line. The senior PM and the chief architect each gain one sentence pointing
  at their practice file. Nothing else the cards carried was removed.
- **Changed: the engineer and code review cards put their practice files first.** The pointer is now the first
  step of "How you work", one line per file with the condition that calls for it, and the role names each file
  it read: the engineer in its result's `notes`, the reviewer in its summary. A pointer in the middle of a
  paragraph was passed over; as a first step it is read. Reading is not following, though: nothing yet checks
  that a regression test was seen failing before the fix it guards, so a reviewer who cannot run the new test
  against the earlier code says so under `Not checked:`. The suite holds both cards to the first-step position
  and to the sentence that asks for the files read to be named.
- **Changed: a role card may be 500 words, up from 400.** The four cards above needed the room. The limit is
  stated in the template's `agents/README.md`, `docs/SETUP_INTERVIEW.md`, and the supervisor-setup and
  role-change skills, and the suite enforces it for the template's own cards.
- **Changed: the task-author skill sends its reader to `_practice_slicing.md` before the field list,** and the
  setup interview keeps the practice files when it removes the cards of roles a project drops.
- **Fixed: `supervisor/skills_history.json` had not been rewritten since several releases back.** It now holds
  every version of every template skill the release tags shipped, this release's predecessor included, so
  `supervisor skills update` counts an untouched older copy as outdated instead of as edited by the project.
- **For a project set up before this release.** `supervisor skills update` brings the changed task-author and
  role-change skills. The practice files and the card changes are not copied for you: a project's `agents/`
  folder is its own from the day it is set up. Copy `_practice_*.md` from the framework's
  `supervisor/template/agents/` into the project's `agents/` first, then take the card sentences you want; a
  card that points at a practice file the project does not hold sends a worker to nothing.
- **Plugin API:** unchanged.

## 2.13.2 — 2026-12-09

**Patch: the loop now removes the test-runner scratch attempts leave in their run directories.** No stored
document changes shape, so a project takes it by the ordinary update and runs nothing extra.

- **Fixed: test-runner scratch accumulated in run directories without limit.** Every agent session runs pytest
  with `--basetemp` inside its own run directory (the handoff instructions ask for it, against concurrent runs
  colliding), agents add variants of the name, and the verifier keeps its own basetemp under `runs/pytest_tmp/`
  whenever a verification fails. Nothing removed any of them, and a framework-style test suite builds thousands of
  small project trees per run, so a busy project reached millions of files under `runs/` - invisible to every
  check, since `runs/` is git-ignored and excluded from the manifest scans. The loop now removes an attempt's
  top-level `pytest*`/`basetemp*` directories and the task's own `verify_<task>_<time>` leftovers when the next
  delivery attempt of the task is dispatched (so a failed verification's scratch stays as evidence until the
  retry), when the task reaches COMPLETE or CANCELLED, and once per loop start for tasks that finished before
  this release. A job still PREPARED/SUBMITTED/RUNNING keeps its own; links are never followed; nothing else in a
  run directory is touched. Each removal is logged as `scratch_cleared`.

## 2.13.1 — 2026-12-07

**Patch: fixes to the plan checker, the plan-approval route and the result reader that 2.13.0
shipped. One dispatch is new: the correction that follows an approver's revising verdict.** No stored
document's shape moves in this release, so `supervisor migrate` is unchanged and this release adds no
migration step: a project takes it by the ordinary update and runs nothing extra.

- **Stated, not changed: absence of a digest block on a job record is read as owing nothing; this is a
  limit of the threat model rather than a check.** No code changed for this. The digests are taken at
  dispatch and written in the block itself, so a session that deletes its own `record_digests` block
  deletes the marker with it, and the record reads as one that never owed a block in the first place —
  refusing that would only catch a careless bypass while making a limit read as closed. What a bypass
  cannot also forge is a digest already taken: a record the block does name, found missing or changed
  since dispatch, is still compared and refused on any mismatch whenever it is present.

- **Fixed: the plan checker reported one layer of refusals per pass on a `create_task`.** An operation
  the value scan refused was not checked further, and a forbidden or unknown field stopped the contract
  checks behind it, so a plan with a defect in each layer needed one correction per layer and gets only
  one. Those layers are now reported together in a single pass. Four combinations still take two
  passes: a `patch_contract` that names an authority field and also drops an existing entry; a
  `patch_contract` that drops an existing entry and also names an unconfigured reviewer; a
  `create_task` whose id is already taken, whose contract checks are then not run; and a `set_job` on
  a task outside the plan's scope that also names an unknown template. A refusal message or field path
  built from a value the plan wrote now passes through the same redaction as the value scan's own.

- **Fixed: six prose fields of a plan were refused for a shell metacharacter the field never runs as a
  command.** The shell-metacharacter scan no longer reaches `title`, `objective`, `acceptance`,
  `review_note` and the entries of `actions` and `tests` in a `create_task` or `patch_contract`
  operation; a NUL character and a secret-shaped value are still refused there. Every other field,
  `approval_note` among them, is screened exactly as before. A `checks` entry that is not an
  allow-listed command is moved to `tests`, as before, and is read as prose there.

- **Fixed: a fenced result block that failed to parse was reported only as a count of zero results
  found, with nothing saying why.** A fenced block whose text starts with a brace and fails to parse is
  now reported with the parser's own error message. Still reported as zero found: a block whose text
  starts with anything else, a fence that never closes around an incomplete object, a `~~~` fence, and
  a broken object outside any fence. A brace-opened code fence in an answer that carries no result
  block at all is reported as an unparsable result block.

- **Changed: a revising verdict from the configured approver left the plan refused with nothing acting
  on it next.** A revising verdict now dispatches a correction to the diagnosis job that proposed the
  plan, the same one-correction turn a checker's own refusal already gets, with what that verdict found
  as the refusal list; the corrected plan returns to the approver. A plan that already spent its
  correction on a checker's refusal, or is sent back a second time, reaches the owner as a
  twice-refused plan does, with `cancel_task`/`hold`; a plan that no diagnosis proposed stays refused.
  A revised plan drops the approval recorded for its superseded operations, and the correction brief
  prints a refusal that carries no operation index, field or rule by its code and message alone.

- **Fixed: an approving verdict from the configured approver did not bind to the exact operations the
  approver was shown.** The approval is now bound, when the approver's session is dispatched, to the
  plan's operations and the task revisions they were written against; a plan changed after that
  dispatch is refused (RF-35) when the verdict is read, and is not applied. The refusal's text names
  the owner's approval on this route too. A plan refused at that point gets no correction and no owner
  item: the stall sweep picks its subject up after the stall grace.

- **Fixed: the project-information guard's pull-request prefix exception let a prefix followed by
  digits and a trailing letter pass as safe.** The exception is narrowed to a digit run only, so a
  prefix followed by digits and one further letter is refused again.

  The previous section's statements that a revising verdict leaves the plan refused with the subject
  free to leave that state by itself, and that the safe prefix frees whatever follows it rather than a
  digit run, no longer describe the current behaviour: a revising verdict now dispatches a correction
  to the role that proposed the plan, and the prefix frees a digit run only.

  This release also corrected text that had already shipped: in the 2.13.0 section its date and several
  of its sentences; in the 2.12.1 section its first bullet, restored to what 2.12.1 shipped; and the
  comment on the template's `plan.approver` line, together with the two documents that described the
  approval dispatch as not built.

  The wording of this section, two sentences of the 2.13.0 section and the documentation of the
  approval route were corrected after the tag, on the main branch, with no code change and no new
  release.

## 2.13.0 — 2026-12-06

**No state or config shape change.** No stored document's shape moves in this release, so `supervisor migrate`
is unchanged and this release adds no migration step: a project takes it by the ordinary update and runs
nothing extra.

- **Added: a class B recovery plan inside a task's own scope is judged by a configured approver instead of
  waiting for the owner.** The plan-review dispatch sends a confined, read-only job against the plan's subject
  task the same way a delivery, a review or a diagnosis already is routed; an approving verdict applies the
  plan with no owner item created at any point, a revising verdict leaves the plan refused with the approver's
  own findings and the subject task free to leave that state by itself, and an owner-class plan still reaches
  the owner exactly as before. A role never approves its own plan, and a plan re-classified above its own
  recorded approval at apply time stops and reopens the owner's item instead of applying silently. A capacity
  deferral, a hard time limit, an incomplete handoff and a login reroute each now carry the same approval
  forward to its own successor rather than falling through to an ordinary write attempt on the subject task; a
  closed job that never recorded a verdict is noticed by the plan sweep, which runs every loop turn that is
  neither paused nor draining, and that sweep opens an owner item for it rather than reading the plan as still
  open. The owner is told afterward by
  three records they can read — the plan document, one log event, and a note on the subject task naming the
  plan, the approving role and what it created — never by an item they must answer. A project whose
  `config/routing.yaml` already carries a `plan.approver` line has had this route live since this release, the
  template's own default list included: nothing about that project's own configuration changed for that to be
  true.

- **Fixed: a BLOCKED set by any actor but the loop's own automatic writers, against a task with an open job,
  did not durably hold, and a deterministic job's own first failure waited out a long stall grace instead of
  being routed at once.** Forcing BLOCKED on a task whose job was still running looked like it worked, then
  silently stopped the moment that job finished and the task kept going; an ordinary, unforced BLOCKED on a
  running task never held at all either, whichever actor set it — the command line's own default actor
  qualifies the same as a named one. Both forms now hold: the task stays exactly where it was put, held, until
  released by an actor outside the loop's own automatic writers, whether or not the command carried a force
  flag. Separately, a deterministic job that fails outright, or one whose failure already
  carries a classified outcome, is now retried or diagnosed within the same turn instead of sitting failed for
  up to ten minutes with nothing visibly happening. That same-turn routing made a retry's own failure land
  inside the same wall-clock second as the failure that caused it a common case rather than a rare one, and a
  timestamp with only a second of resolution could then make the sweep mistake the second stop for the first
  one already decided; a timestamp now carries microsecond resolution, so the two stops are never mistaken for
  each other and the second one is routed exactly like the first.

- **Fixed: a session was judged by the literal last result event in its own transcript, even one that carried
  no structured result at all, and a BLOCKED result could be mistaken for a capacity handoff.** A session's
  outcome is now read from the last result event that actually parses as a complete, structured result of the
  declared kind, falling back to the literal last event only when none of them qualify; a BLOCKED result is
  never treated as a capacity or time-limit handoff, whatever its own handoff file's first line happens to say.

- **Fixed: the commit-permission rule's wildcard deny for this project's own checkout had no path-separator
  boundary, so a repository whose path merely began with this project's own could never receive a commit
  either.** A session dispatched to a task naming an external root among its own declared test roots may now
  commit there with any `git -C <root> commit ...` invocation, not only the `-F <message file>` form, even when
  that root's own path happens to begin with this project's; a commit aimed at this project's own checkout is
  still refused, now described as a guard against an accidental commit there rather than a claim that every
  spelling of that path is caught. One spelling was dropped from the deny list by this release, and
  none was added: the `/<drive>/` form was also built for a path without a drive letter, from that path's
  own first characters, and is now built only for a path that has one. Such a path therefore carries one deny
  spelling fewer than before this release: one when it is already all lower-case, two otherwise, because the
  lower-cased form is built for every path and kept only when lower-casing it changes something. A path with
  a drive letter carries the spellings it carried before. No configuration key was added.

- **Fixed: the project-information guard's required check held an algorithm name, a paper size and a
  pull-request reference by accident, because any two capital letters, a hyphen and digits read as a
  review-finding id.** Three algorithm names and one paper size are now freed by a named literal, and a
  pull-request reference by a safe prefix that frees whatever follows it, not only digits; two file names
  carrying a toolchain tag are freed in the file-name rule's own exceptions. No shape rule was dropped, loosened, widened or added, and every
  other member of the same shape family still refuses exactly as before. A split document name, a
  commit-message test's own pointer into this repository's history, and two shorthand comments in the task
  module are each restated as invented, neutral examples that still illustrate the same shape.

- **Fixed: a dispatch-conditions paragraph, the addition check's two stated limits, and the record-digest
  section lagged the code in the task-contract document; the digest check's calendar cutoff could refuse an
  honest record dated after its own release; and four package releases carried no title.** The documentation
  now matches what shipped; a missing record-digest block is read the same way regardless of a job's own
  dispatch date, and only a digest that is present and no longer matches still refuses a delivery; the four
  package releases are titled, and the plugin-release checklist now asks for a title as one of its own closing
  checks.

## 2.12.1 — 2026-12-03

- **Fixed: a worker could not commit inside a declared release worktree with a plain command, and a disguised
  spelling of this project's own checkout could still receive one.** A session dispatched to a task naming an
  external root among its own declared test roots may now commit there with exactly `git -C <root> commit -F
  <message file>`; a commit aimed at this project's own checkout is refused in each of the spellings the deny
  rules name -- the exact path, that path with a wildcard suffix, a `-C` path beginning with a dot, both
  `--git-dir` forms, and a `-c`, `--no-pager` or `--work-tree` spelling and the lower-case drive and
  `/<drive>/` spellings of the path -- and a spelling no prefix rule can enumerate, such as a relative
  subdirectory name or a traversal from an allowed root, is not claimed to be refused. No configuration key
  added.

- **Fixed: a confined write rule named a tool the command-line tool does not honour, a declared test root's own
  interpreter could not be run by its absolute path, and a later review round never got its own instruction.**
  A session confined to writing inside its own run folder now gets a rule built on the tool that actually
  governs a write; a declared test root's own interpreter, invoked by its absolute path, is now allowed when
  nothing else is; the dispatch brief's own sentence about what a bare command may reach now names the three
  forms that work instead of reading as a wider promise; and a review task on a later round of the same work
  now carries that round's own framing rather than always the first one.

- **Fixed: a dispatch-time run-directory record could be edited by the very attempt it was meant to witness,
  with nothing checking it.** Verification now refuses a delivery whose own `before_manifest.json`,
  `authority_before.json` or `conditions.json` no longer matches a digest taken at dispatch, instead of falling
  back to live configuration or trusting the record unseen; a record from before this change, with no digest to
  check, is read exactly as before, unless its own dispatch time falls at or after this release's cutoff, when
  it is refused naming the digests it has none of. A capacity hold now logs itself once rather than never; a
  report cut at its own length limit now names the path where the rest of it can be read.

- **Fixed: a declared test command could leave a new file anywhere in the tree and keep it.** A file a command
  adds outside the task's own declared scope is now refused unless it matches a configured glob of paths a
  command may freely write, including when that scope is empty because the task holds the whole tree as a lock
  rather than because it declared a narrower one. The owner is now told, once, whether such an addition was
  kept or refused, on both a clean and a refused outcome, and a replayed verification of the same delivery
  never repeats the note.

- **Fixed: the project-information guard missed a shape of finding id, a file's own name, most non-code text
  files, and checked only the unreleased section of the changelog, and its own baseline carried rows of debt
  instead of starting clean.** The guard now also reads a two-letter, round-numbered finding family; scans a
  tracked file's own name, not only its contents; treats every tracked file it can read as text rather than
  checking a fixed list of suffixes; fixes its changelog cutoff to a named, already-released version instead of
  searching for the first unreleased header; and its own baseline is now empty, with eighteen illustrative rows
  carried instead as named exceptions. Two prose sites that pointed at an earlier review are restated in
  neutral words.

- **Fixed: the commit-message check did not gate a merge the documentation already said it did, the release
  checklists never asked for a tag message or a pull request's own text to be checked, and five already-shipped
  behaviour changes had no documentation at all.** The commit-message check now also runs on a push and is a
  required input to the aggregator job that gates a merge; the release and plugin-release checklists now each
  ask for the tag message and, where one exists, the pull request's own title and body to be checked the same
  way; and the declared-write check's refusal keys, the commit-message check itself, the authority rules for
  who may do what, dispatch-time conditions and protected paths each now have their own section in the
  documentation that already covers that subject.

- **Plugin API (editorial):** `job_spec`'s documented list of the `Job` model's framework-known keys now also
  names `review_round`, the field a later-round review task carries; the field itself shipped earlier on this
  branch, this only corrects the documentation that had fallen out of step with it. This adds one optional
  documented key to the `Job` contract and its documented key list; no plugin hook, configuration key or
  routing surface changed, and a block that does not carry the key behaves exactly as before.

## 2.12.0 — 2026-12-01

- **Fixed: a plan's own applier now re-checks what it is about to run, every time, and the owner's approval
  binds to the operations it approved, not only the plan's name.** A document found `applying` or `stuck` with
  no history entry showing the applier itself promoted it there is refused outright, before anything on it is
  executed; the same resumption is also refused, opening a fresh owner item naming it and executing nothing,
  when the document classifies above the one class that needs no approval and carries no recorded approval
  naming it (`plan-resume-unapproved`) — a class A plan never carries an approval to begin with, so this never
  catches one of those. A resumed plan's remaining operations are re-validated against the current store on
  every entry,
  not only once at promotion, so a plan that has gone stale while parked stops rather than finishing on stale
  grounds — a plan whose own prior effects already landed, by contrast, still finishes past this check, since
  its own `done` journal and `expected_rev` already account for them. A Hold the owner places on the subject
  after the plan was promoted defers that one re-validation (a pause is not a defect in the plan, and the
  `resume` operation re-reads the subject itself and stalls visibly rather than releasing it); it never defers
  the approval-digest comparison below, which runs on every entry whatever the subject's state. Two
  `create_task` operations naming the same task id are now refused at proposal, before any item is
  opened, since the class a duplicate would be approved under otherwise depends on which of the two the
  applier happens to create. And the `apply_plan` choice the owner answers now carries the digest of the
  operations it approves: editing a plan's operations after the owner's item was opened is refused as a
  staleness mismatch — at the inbox, reusing the existing stale-choice refusal, which reopens the item naming
  the mismatch; for a direct apply, which has no owner item to reopen, by the applier's own equality check
  against the approval it recorded, leaving the refusal on the plan's own record and in the log. Either route,
  nothing is created. **Migration:** an `apply_plan` item still open from before this release carries no such
  digest and is stale by construction; rather than require `supervisor migrate` before the loop may start, it
  is handled forward-only — the first time it is answered, the plan's current operations are re-read, the
  digest is stamped onto the plan, and the answer is refused once so the owner re-confirms under the new rule;
  `supervisor migrate` stamps the same still-open plan the same way, idempotently, and — while the item it was
  opened on is still open — the item's own effect too, so running it ahead of the next answer skips that one
  extra confirmation. Two new refusal codes (`RF-34`, `RF-35`); one existing table row (`RF-15`) corrected to
  what the code already did.

- **Fixed: a queued command tagged as a job's own attempt, or an actor that is not the owner, could carry a
  task through verification, review and approval to COMPLETE, force a status straight to COMPLETE with nothing
  delivered, or apply one of the six owner-only plan effects, with no human at the keyboard.** A command whose
  own submitting route is tagged as a job's is now refused for `task.deliver`, `task.verify`, `task.review`,
  `task.approve`, and a `task.set_status` whose own payload carries `force` — the same kind with no `force` is
  unaffected, since every ordinary manual transition a job makes is still legitimate traffic. A queued
  `inbox.answer` from a job is refused when its payload names a choice — by the `choice` key or by a response
  equal to a choice the item carries — or when the item is an approval, naming the kind and the submitting
  attempt, and opening the same owner issue a failed job command already opens; the same kinds run interactively,
  a job's free-text answer to a plain question put to its own role, and a keyword an item's own choices do not
  carry, are unaffected. Independently,
  `task.approve`, an inbox answer that resolves into an approval, and each of `apply_plan`/`cancel_plan`/
  `cancel_task`/`hold`/`release_hold`/`diagnose_now` now require an owner actor and are refused before anything
  is written. **Neither check is a boundary against a deliberate actor:** a session that clears its own job tag
  and claims an owner identity satisfies both and still reaches a terminal status with nothing delivered — what
  the two checks raise is the cost of the accidental path, not the deliberate one, and that residual is not
  closed here. Every
  verification, review, delivery and approval record now also names the route it arrived by (`loop` or
  `interactive`, never `job`) and its actor's identity class, and `supervisor task verify`/`review` grow their
  own `--actor`, defaulting to `owner`, so the record no longer carries a bare role label.

- **Fixed: a recognised acceptance word on an item that was never an approval no longer signs a delivery.**
  Whether an answered item could ever complete a task's approval was decided by looking up the answer's own
  first word before asking what kind of item it was, so a bare `OK`/`ACCEPT`/`YES`/`APPROVE`/`LGTM` on a plain
  question or a decision item — opened by the loop or by the escalation path, never by the owner's own approval
  card — signed whatever delivery that task happened to be waiting on, while the very same word's absence on
  the same item was correctly kept as a note. The item's own declared kind is now read first: only an item of
  the approval kind can ever be read as a verdict; a recognised word on any other kind is kept as the note it
  is, and the task stays waiting for a human. Nothing is stamped onto an item at creation to make this work —
  the digest an approval item binds to is still resolved only when the item is answered, from the task as it
  stands at that moment, exactly as before. The owner approves a delivery from its own approval card, opened
  for every verified, reviewed delivery that needs one; answering a question an agent asks is now just an answer.

- **Fixed: a plan's own class now reads the lane a created task's role would actually run on, re-derives it on
  every resumption, and the three places a plan's authority lives are watched for a change the command queue
  never recorded; applying a plan is now a queued command.** `authority()`'s own class for a `create_task` was
  the declared `cost_category` label alone; it is now the higher of that label's class and the class of the
  lane `scheduler.adapter_name` resolves for the role, read from the project's own routing configuration — a
  role may legitimately sit on a lane its label does not read as, in either direction, and the mismatch itself
  is never refused. `apply()` re-derives this class on every entry an already-open approval covers, not only
  the operations the earlier digest check already re-validates: a class that has risen past what the stored
  approval names stops the plan, clears that approval and opens a fresh item at today's class, rather than
  finishing under a class the owner never saw. One applier at a time, per plan — a non-blocking lock held for
  the whole of `apply()`, so a second concurrent call on the same plan is refused outright instead of left
  waiting behind the first. **Operator habit:** `supervisor plan apply` now queues `plan.apply` (reporting
  "queued" when a running loop will pick it up, applying at once only when nothing currently holds the lock)
  and needs an owner actor; refused outright from a job's own command. Beside `before_manifest.json`, a
  dispatched job's own before-snapshot now also covers `state/plans/`, the pending half of `state/commands/`
  and `state/gates.yaml` — pruned from the ordinary repo-wide scan because `state/` is rewritten every turn,
  and the only three places this release lets an attempt move what decides what else may run; a change to any
  of them with nothing in the event log to explain it fails that attempt's own verification, naming the file,
  while a gate set through the queue during the same attempt still passes. **What this does not do:** the
  store is not made tamper-proof by any of it — `state/tasks/`, `state/inbox/` and `state/issues/` stay
  writable by anything that can write a file, outside the repo-wide scan, and a file dropped straight into the
  owner's inbox is a later subject for detection, not something this closes.

- **Fixed: a delivery that owns `config/routing.yaml` could widen what counts as proof it worked after the
  work was dispatched, and a contract could declare a write scope that is never a deliverable or is invisible
  to verification.** The allow-listed test commands, the three limits (`per_command_timeout_s`, `budget_s`,
  `max_commands`), the environment base names, the declared-environment triple and the post-command write
  scan's own permitted-write globs are now resolved once, at dispatch, beside the attempt's own baseline
  manifest — both the loop's own inline read and the tracked verify job's own later, separate read judge the
  delivery, and what its own declared commands were permitted to overwrite, from that stored record, never from
  the live file, and a missing or unreadable record, or one written before this release that carries the first
  four values but not the fifth, falls back to the live configuration and says so in the outcome's own detail
  rather than passing silently on the delivery's own terms; the record's own digest is carried on the
  verification record and into the tracked job's input, so a reader can see which conditions a round was
  actually judged by. Independently, a contract may not own the project's own `secrets/`, `.git` or `state/`
  folder — `state/` except a decision record and a seed at the store root — and the refusal reads the path
  the way the platform does: a leading `./` and a differing case name the same folder. Checked at both the
  direct creation path and a seed import, naming the folder and the rule — no contract here has ever declared
  one; declaring the configuration folder, the run folder, the whole root (`.`) or a bare wildcard (`*`)
  stays legal but now warns exactly once, naming the entry, in both the creation path's own warnings and the
  store-wide reader, and stays merely warned, never refused, on a plan's own create/patch route too.

- **Fixed: an in-process `inbox answer` from a session running inside an attempt no longer signs as the owner.**
  This CLI verb writes an answer directly, with no command ever queued, so the route rule that already refuses a
  job-tagged `inbox.answer` sent through the command queue never saw it — only the single-writer lock stood in
  its way, and a session carrying the job's own attempt marker, with no loop holding that lock, could still sign
  an approval and carry a task to COMPLETE. Such a session is now refused outright, naming the marker it saw and
  pointing at `supervisor cmd inbox.answer --payload ...`, the queued form the route rule already judges. An
  unmarked interactive session, and the loop's or a test's own direct call to the same answer function, are both
  unaffected.

## 2.11.0 — 2026-12-01

**No state or config shape change.** No stored document's shape moves in this release, so `supervisor migrate`
is unchanged and this release adds no migration step: a project takes it by the ordinary update and runs
nothing extra. One entry below carries its own **Migration** note, and it is not a step `supervisor migrate`
runs or could run — it asks a project whose own declared command writes a report or coverage file outside
`runs/` to name that path in `verification.permitted_command_writes`; most projects need no change. A second
entry's own note states explicitly that it needs none.

- **Fixed: a declared command's own writes, re-run by verification, were never compared with anything.** The
  previous release's own stated limit was that the undeclared-write scan runs *before* the declared commands do,
  so whatever one of them writes while it is re-run — including a write that a legitimate option redirects onto
  a file outside the task's own scope — was outside what verification compares. Verification now takes a second
  whole-tree snapshot once every declared command has finished and compares it against the one already taken
  before any of them ran, with the same pruning (a tool cache or a virtual environment, at any depth; the
  supervisor's own scratch, task store and model cache, at the tree's root) on both sides — on every lane a
  project's declared commands can run on, including the tracked verify job a project's own default routes
  commands through, not only the inline call. What changed sorts
  into two kinds: an addition — a path the first snapshot did not hold at all — is recorded and never refused,
  because an honest declared command's own evidence (a report file, a coverage file, a tool cache, the
  verifier's own pinned scratch) routinely adds exactly this kind of path and none of it is a reason to refuse a
  delivery; a modification or a deletion of a path the first snapshot already held is refused outright, naming
  the path, the command and the rule it failed, unless the path matches one of the project's own
  `verification.permitted_command_writes` entries (root-relative globs in `config/routing.yaml`; empty by
  default). A refused write is handled exactly as any other write a delivery did not declare: quarantined under
  the attempt's own run directory and restored from the project's git history once the delivery is rejected,
  never silently deleted. The existing refused-flag list (`--collect-only`, `--co`, `--fix`, and the rest) is
  unchanged and still refuses what it always refused, but it is now a courtesy next to this scan — a better
  error message where it already fires — rather than the guarantee against a declared command's own writes,
  which this scan now is on its own terms, independent of which flag or option made the write. Whose write a
  change is, is decided the same way the scan before the commands already decided it, and asked again at the
  far end of the window rather than only at its start: a root another job declares it owns is excused, including
  one dispatched after this delivery's own baseline was taken, and so is a path the supervisor's own recorded
  writes account for — a residue revert, a settings rewrite, a checkpoint — none of which belongs to any
  attempt. A second task's honest, in-flight work is therefore not refused, reverted or quarantined because it
  happened to run while another task's declared commands did.

  **Migration:** a declared command accepted before this release because its own write landed on a path outside
  the task's scope — a report file, a cache override or a loaded plugin module aimed at a path that already
  existed — is refused from this release on unless that path is covered by a glob in the project's own
  `verification.permitted_command_writes`. A project whose honest evidence writes a report or coverage file to a
  path outside its own `runs/` directory should add that path's own glob there; most projects need no change,
  since a test runner's ordinary report, cache and scratch output already lands under the pruned paths this
  release leaves untouched. The scan compares the tree itself and knows nothing of a project's ignore rules, so
  a path the project's own version control ignores is covered by this too — and, since the restore step cannot
  ask history what such a file held, each refusal also leaves it exactly as found, with its reason on the task
  and one owner item, on every verification until the glob is added.

- **Fixed: a declared test root's own virtual environment could be rewritten before the interpreter it
  chooses ever started.** The previous release's own stated limit was that where a declared command names its
  own working directory, the interpreter it is re-run under is that directory's own virtual environment when
  one exists — and that virtual environment is pruned from every undeclared-write scan at any depth, so a
  write arming it, landing before the declared commands run, was invisible to every check this project makes.
  Verification now records, for each of a task's own `test_roots` that carries its own virtual environment, the
  digest of the handful of files that run when that environment's interpreter starts — the interpreter binary
  itself, every `*.pth` file in its site-packages, and the two startup-customisation modules read by name if
  either is present, `sitecustomize.py` and `usercustomize.py` — and compares that recording at verification,
  refusing outright and naming the one file, not the whole environment, the moment any of them differs between
  dispatch and verification. A test_roots entry with no virtual environment of its own costs nothing here and
  is unaffected; an ordinary dependency installed into that environment's site-packages is not one of the four
  kinds this hashes and is left alone, so a sub-project whose suite needs its own dependencies keeps working
  exactly as it does today. The route this closes is pre-existing, not new to this release; what is new is that
  it is now refused rather than only named as a limit.

  **Migration:** none. Nothing a project already declares writes into its own `test_roots`'s `.venv` during an
  honest verification re-run, so no delivery accepted before this release is refused by it; the refusal reaches
  only an attempt that rewrites one of these four files before the declared commands using that interpreter
  run.

- **Fixed: the project-reference guard (the check this repository runs on its own tree, never on a consuming
  project) missed several identifier shapes and exempted its own file and a bare finding code from the scan.**
  A two-letter finding family, an identifier above ninety-nine, a document name with no file suffix, a
  workstation path or a personal address anywhere outside `tests/`, and a bare (unhyphenated) finding code are
  all held now; the guard's own file is scanned like every other and names nothing of this project's own
  history in its sample text. Every citation the widened guard newly caught in `supervisor/`, `packages/`,
  `tests/`, the workflow files, the templates and the docs was restated as the plain-English rule it already
  stood for, and the 36 test files the guard's widened naming rule also catches were renamed to match.

- **Added: a commit's subject and body are held to the same guard.** A local `commit-msg` hook and a
  pull-request workflow step both refuse a commit message naming a task id, a decision/inbox id, a finding
  code, a release or review document, or a personal address, by calling the one checker the rest of the
  repository already uses; history is not rewritten. `CONTRIBUTING.md` states the rule and the one-time
  `git config core.hooksPath .githooks` that turns both hooks on.

- **Fixed: a review budget spent on genuinely new ground every round kept sending the same task back for
  another round that could just as easily raise a third blocker.** A budget whose last two rounds each raised a
  blocking finding no earlier round had raised now escalates once, to the architect role, with a scope question
  naming the unseen ids, rather than opening another owner item; a budget spent on a repeating defect keeps the
  existing straight-to-owner route, and an architect lane that cannot run the question still reaches the owner
  rather than going silent.

- **Fixed: the owner's own scope guidance on a delivery could vanish from the next review or the next brief
  while the other still showed it.** A review of the delivery that guidance scoped, and of every later delivery
  produced while it is still live, now carries it under its own heading; it drops out of both the review and the
  brief together only once a newer owner entry supersedes it, and a diagnosis-authored entry of the same shape
  is never shown as the owner's.

- **Fixed: a capacity-deferred dispatch read as an idle loop, and an open idle alert never withdrew on its
  own.** A job the launch gate holds for a named capacity reset no longer counts as abandoned; an open idle
  alert now closes itself, with its own logged event, the moment any task it named moves, instead of sitting
  open and suppressing every later alert.

- **Fixed: three small failure-logic gaps.** A worker whose turn ended waiting for a notification this
  environment never sends now gets told so plainly in its one follow-up, instead of a bare schema complaint; a
  shutdown cancel now reports success only when a shutdown is actually still pending, instead of trusting a flag
  that can outlive the window it named; the plugins-folder migration's rename now retries briefly on a transient
  Windows refusal instead of failing outright.

- **Added: the lint job now blocks the merge it previously could not.** `all gates` — already one of the base
  branch's required contexts — now lists the lint job in its own `needs:` as well as the package jobs, so a
  failing lint job now fails that required context too, instead of going red beside it with nothing to stop a
  merge. **Fixed:** the linter is
  pinned to an exact version instead of a floor; the two locally-ignored working folders (`.worktrees/`,
  `.scratch/`) are now in the tracked `.gitignore`, not only the local, per-clone exclude file; an owner's
  over-long note in a revision brief is now wrapped across several marked lines instead of being cut; a task
  whose declared root resolves outside the project is now told so in its own brief, naming the shell envelope
  (one command per call, no chaining, no heredoc, no shell wrapper) its declared commands run under; five
  documentation paragraphs that had drifted from the code they described are corrected, and the shipped
  quick-start template opens with the packet-is-the-brief rule instead of sending every session to read two
  projections whole first.

- **Repository: the fourth plugin package's GitHub release is titled**, matching the other three; the two
  remaining merged-and-closed branches are cleaned up where their tip is confirmed contained in `main`.

## 2.10.0 — 2026-11-29

**No state or config shape change.** No stored document's shape moved in this release, so `supervisor migrate`
is unchanged and this release adds no migration step: a project takes it by the ordinary update and runs
nothing extra. Three entries below carry their own **Migration** note, and none of the three is a step
`supervisor migrate` runs or could run — each asks a project to change something it owns itself: how it creates
a task or scopes one, how its own verification allow-list (or a task's own declared `checks`/`tests`) spells a
`ruff` or a `unittest` command, or what a declared test command's own run reports. Read those three notes if a
project's own configuration or task text names bare `ruff`, `ruff check --fix`/`--fix-only`/`--add-noqa`/`--exit-zero`/`-e`/`--diff`/`--stdin-filename`,
a declared command whose own argument is a bare `-`,
`python -m unittest`, a declared test command that is a module every test of which skips or is marked an expected
failure on the platform it runs on, a task created directly at a status only a delivery or a review can reach, or
a write scope outside the project root; nothing else about taking this version changes.

- **Fixed: a worker that reported a structural failure the ordinary budget cannot fix was retried blind, a
  deterministic job's own decided failure was treated as a lost process, and a crash during a job's own
  recovery buried its real error.** A second consecutive worker-reported failure now escalates immediately,
  ahead of the ordinary cause budget, instead of retrying again on a report that merely worded itself
  differently each time; a recorded case that once cost eight attempts over two hours now costs two. A
  `process`/`python` job whose own `result.json` already decided `status: FAILED` is no longer classified as a
  lost or crashed handle and given an automatic retry; a deterministic job that reports COMPLETE and then fails
  verification is no longer relaunched unchanged a second time, since its own output cannot change on an
  unchanged rerun — a model-lane delivery keeps its usual retry. A crash between a `prepare()` failure's own
  write and the next write that moves the record on now recovers the original error instead of a new one about
  a stub's missing field; the adapter's own observed exit code is now logged for a human to audit.

- **Fixed: the loop's own error breaker stopped with a bare heartbeat and no trace, and a record's own repeated
  ingest exception replayed on every tick it stayed open.** The breaker's trip now logs its own event and opens
  one owner item per distinct underlying cause, not only the first trip ever recorded; a record already closed
  by the time a later call raises further down is left alone rather than reopened and mis-stamped FAILED; a
  record whose own ingest call keeps raising is bounded at a small, fixed number of recorded outcomes by its
  error's own normalized signature, not by exact byte match, before the job record closes FAILED; a breaker
  item dropped by a full owner inbox is now logged rather than silently swallowed.

- **Fixed: a diagnosis's own prose check could still be read as an authored command, decided against the
  running process instead of the project.** The check that decides whether a diagnosis's proposed `checks`
  entry is a real command or prose used to resolve a path against the process's own current working directory
  and a word against the process's own `PATH`, so a prose line that happened to name a file or a tool beside
  the process — not the project the plan is validated against — was kept and refused as an authored command
  instead of moved to the plan's own test list. It now resolves through the same allow-list check live
  verification itself uses, read from the project's own configuration; a prose line that cannot be parsed as a
  command (a bare apostrophe, for instance) no longer crashes plan validation, matching its own documented
  never-raises contract.

- **Fixed: four small residues in plan validation.** A patched `artifacts` entry escaping the project root now
  fails validation outright instead of only stalling at apply after an owner had already approved it; clearing
  a scoped task's write scope to empty or null is now refused the same way widening it already was, rather than
  silently dropping the scope; the parameter guard behind a path-typed template slot now catches the same
  exception types its neighbouring monotonicity guard already does, instead of escaping validation's own
  never-raises contract on two of them; and the idle alert's own docstring no longer names a stale count for
  its reason code set.

- **Added: a `checkpoint retry <task_id>` CLI subcommand**, queuing `checkpoint.retry` the way every other
  owner command is queued; the existing `supervisor cmd checkpoint.retry` path is unchanged. **Added: a Reset
  control for each configured lane on the Settings page**, beside `lane.reset`'s existing CLI verb. **Fixed:**
  `migrate attempts --dry-run` no longer needs the single-writer lock a running supervisor holds, since it
  writes nothing to the store (`--apply` and `--check` still do); a package generated by `supervisor plugin new
  --package` now passes its own `tests/test_conformance.py` without a hand edit, in an environment where
  `supervisor` and the package are importable only through an in-process `sys.path` change rather than an
  inherited `PYTHONPATH`; a checkpoint of a status the owner forced now states that the status was forced,
  rather than printing the ordinary acceptance wording that claims verification, review and approval all cover
  the digest.

- **Added: a shipped, commented skeleton for `config/job_templates.yaml`.** A fresh project created by
  `supervisor init` now gets an empty, documented skeleton for its own job templates instead of no file at all;
  the loader accepts that skeleton as "no templates declared" rather than raising against it. The last
  release's own features — job templates and the preflight, the why-not-runnable codes, `checkpoint.retry`, the
  own-writes ledger, plans and their authority classes, resource claims, and inbox's typed choices — are now
  documented in `docs/TASK_CONTRACT.md`, `docs/ARCHITECTURE.md`, `docs/runbooks/supervisor.md` and the shipped
  skills, matching the behaviour the CHANGELOG already recorded; no behaviour changes beyond the loader fix.

- **Added: a lint gate.** CI now runs an error-classes-only lint selection as its own job (a job of its own,
  not yet a context the base branch's own protection requires, which is a repository setting rather than a
  change to this repository's files); the two
  scaffold folders (the project template and the plugin template) are excluded from the linter's own config
  discovery, which previously crashed outright on a templated `pyproject.toml` that is not valid TOML. The
  pre-existing findings this selection found (unused imports, redefinitions, unused variables, an f-string with
  no placeholder — none of them a logic defect) are all cleared by editing, not by suppression.

- **The plugin catalog's fourth entry: `llm_endpoint` (`supervisor-plugin-llm-endpoint`) 1.0.0** — a generic
  OpenAI-compatible chat-completions lane with a server watchdog and a doctor check, tagged and released with
  its wheel attached, checked by the installed-plugin gate against both ends of its declared framework range.

- **Fixed: a non-ACCEPT owner answer on an approval now reaches a worker.** A request-for-changes answer
  dispatches exactly one revision carrying the owner's own note — uncharged to the ordinary retry budget, kept
  in the class a brief's size cap never drops, and retried on a later turn if the dispatch cannot land on this
  one; a reject answer stops the task as a visible, durable owner hold. Neither answer is left in progress with
  nothing in flight, as both used to be, and neither can raise into the loop's own turn or open a fresh attempt
  on a task an operator already moved to a terminal status by hand.

- **New, both off by default: a bound on context growth and a one-sentence request to batch independent tool
  calls, for the `claude_cli` adapter.** Setting `routing.yaml claude.autocompact_tokens` to a token count now
  passes `--autocompact <n>` on the dispatched command line; setting `claude.batch_tool_calls: true` adds one
  sentence to the dispatched instructions asking the model to batch independent tool calls into one message
  rather than spending one turn per call. Neither key is set by the template, and an unconfigured project
  dispatches exactly what it did before this change — both are estimates from a token-savings review, still
  to be trialled on a handful of tasks before either default moves.

- **CI: a superseded run is now cancelled, every job is bounded, and a plugin package directory with no project
  file now fails the listing instead of dropping its legs silently.** `.github/workflows/ci.yml` had no
  top-level `concurrency` group, so a later push to the same branch or pull request left the earlier run's jobs
  all still running instead of replacing them; it now groups by ref and cancels the superseded run outright for
  a pull request (a branch push's superseded run still serialises behind the newer one and spends its own
  runner minutes, since `main` has no later run to report a result against once it is gone, but it no longer
  runs alongside the newer one). No job carried `timeout-minutes` either, so a hung step held its runner for the
  platform's own multi-hour default; every job now has one, sized to the work it actually does (the suite
  longest, a single gate check shortest). Separately, `tools/ci_package.py`'s `packages()` only ever listed a
  folder under `packages/` that already had a `pyproject.toml`, so a folder that already looked like a plugin
  package by name but had not finished being scaffolded lost its CI job with nothing in the listing step's own
  output to say so; it now raises on one of those instead.

- **The template's two agent-entry files no longer contradict the packet, and a dispatched worker no longer
  auto-loads the project's own operator skills.** `AGENTS.md` told every agent to read `README.md`, `STATE.md`
  and `TASKS.md` before its own packet, even though the packet already names the role, the contract, the
  artifacts and the paths it may touch; `CLAUDE.md` then repeated `AGENTS.md`'s whole body instead of pointing at
  it, so every worker loaded the same rules twice. `AGENTS.md` now says a projection is read only for the section
  the packet names, never whole and never first; `CLAUDE.md` is a one-line pointer at `AGENTS.md` plus a note
  that nothing below it should repeat what that file already says, and no role card sends its reader to a
  projection either. Separately, the `claude_cli` adapter's `command()` now passes `--disable-slash-commands`
  (on both the ordinary and the `--resume` follow-up argv) for a dispatched worker, so the project's operator
  skills, written for a session the owner drives, are not available in one; a chat turn
  (`result_kind: conversation`) comes through the same adapter and keeps them, and an interactive session never
  reaches it at all. What that saves a worker is the frontmatter description the CLI indexes per skill, not a
  skill body: no role's tool list carries a tool that could run one, so no body ever loaded. Last, the
  `task-author` skill and two role cards (Chief Architect, Senior PM) now ask a contract, and a written record a
  session produces under it, to cite the section of a document it needs rather than say "read it whole", and to
  give any written record (a decision, a diagnosis, a design note) a length budget naming a number.

- **Plugin API: `ProcessAdapter`, `Result`, `job_spec` and `submit_command`'s own doc corrected, not changed
  (editorial).** `docs/PLUGIN_API.md`'s sections for these four named a specific past review round or finding
  as the reason for a behaviour instead of just stating the behaviour; the prose now says the same rule with no
  such pointer. No signature, type, shape or error case changed.

- **The refusal-code table now matches what this package can actually raise, and shipped text states a rule
  instead of pointing at the round that decided it.** `docs/TASK_CONTRACT.md`'s refusal-code table (33 `RF-nn`
  codes, the sentence each one carries on a refusal) and `supervisor.plans.REFUSAL_RULES` are now held equal to
  each other *and* to the codes this package itself names — a check that could not fail before, because the
  scan behind it read the rule table's own literal as proof that a code was reachable. Once it could fail, it
  surfaced one real fact now written down: six of the codes are enforced outside plan validation (the needs
  matcher's own refusal dict, a model's forbidden-extra validation error, and a refusal raised by the command
  bus), and each is cross-referenced where it is actually enforced rather than implying a plan-validation call
  site that does not exist. `RF-16`'s own sentence gained the case it had omitted — a contract patch that
  touches `acceptance` at all is refused, in either direction, not only one that loosens `checks`,
  `test_roots`, `evidence` or `owned_paths` — which is what the code already did. Separately, wherever shipped
  documentation, a role card, a skill or a code comment stated a rule by naming the particular past review
  round, finding or design section that decided it, the rule itself is now written out in plain words with no
  such pointer. No behaviour, signature or refusal changed with any of it.

- **Fixed: a review verdict charged the same retry budget as a worker or verification failure, a capacity
  deferral for a review was logged every turn, and a job record archived mid-scan was logged as an error.**
  `worker_failed`, `worker_blocked`, a failed verification and a REVISE/REJECT review all spent one `substance`
  counter (default limit 2), so two unrelated worker failures could already leave it spent before a task's very
  first review ran, reaching the owner with text claiming "the review budget is spent" while naming no actual
  review round. A review now charges a `review` counter of its own (`escalation.budget`, default limit 2, same
  as `substance` before it), and the owner text on exhaustion states how many review rounds actually ran. A
  project that already overrode `escalation.budget.causes` with its own copy of the old table keeps charging a
  review verdict to `substance` until it adds a `review: review` line of its own — the override always wins over
  the shipped default, by design (`escalation._budget_config` layers the project's own table over this one).
  Separately, a review whose lane sat out of capacity logged `review_deferred` on every dispatch attempt instead
  of once per (task, role) as the function's own docstring already promised — deduped the same way a held launch
  already is, logged again only once the reason itself changes — and the same hold now says so in the
  why-not-runnable explanation a pending review shows, instead of only "not yet dispatched" regardless of why. A
  job record that moved to the archive between the open-jobs scan finding its name and reading its contents
  (the ordinary shape of that race) raised `FileNotFoundError`, caught by the same branch as a genuinely corrupt
  file and logged as `job_unreadable`; it is now read as moved, not broken, and produces no event. The same
  race sat unfixed on three more readers that glob the same directory on their own: the task page's own
  Attempts table (`jobs.for_task`, which also used to find the real record a second time once its own archive
  glob caught up, so one attempt could appear twice), the bulk continuation-repair grouping (`jobs.all_grouped`)
  and the broken-record listing (`jobs.unreadable`). All five readers now share one boundary function. Also,
  the owner route for a spent review budget keyed on the exhaustion's cause string being exactly `"review"`; a
  project whose own `escalation.budget.causes` override still maps `review` to `substance` (the ordinary way to
  retune one entry — the whole table copied first, then edited) charges `substance` instead and used to miss
  the branch, falling into a diagnosis session that could only repeat what the review already said. The route
  now keys on the escalation's own source, so either shape of the exhaustion reaches the owner directly, and
  the review round count it states is read from whichever counter the exhaustion actually charged. Last, the
  capacity-deferral dedupe recorded a reason but never cleared it once a review did dispatch, so a later, new
  hold with the same reason text — a second review round that also found no capacity — was silently never
  logged; the entry is now cleared on every dispatch that resolves a lane, exactly where the first hold would
  need to recur to be worth reporting again.

- **Fixed: a revision or diagnosis brief cut the reviewer's findings list wherever its length cap happened to
  fall, every round after the first carried the first round's own instruction, and a reviewed file above the
  text-snapshot cap got no delta at all.** The brief's quoted failure was one fixed-length slice of the
  evidence, with no regard for where a finding ended inside it, whether the part cut off was a blocking one, or
  whether the review report's own path survived to say where the rest could be read — so a blocking finding
  could vanish from the next attempt's brief and come back in the next round with the same id and nothing to
  show it had never been delivered. A failing round's evidence is now rendered one finding per line, marked
  blocking or advisory and ending with the report's own path, and capped by line rather than by character:
  blocking lines and the report path are kept ahead of the droppable ones, free text is flattened so one
  finding is always exactly one line, and each reviewer's role header sits on its own line instead of hiding
  the first finding's marker behind it. The cap has an outer bound as well as a floor — a ceiling three times
  the soft cap, against which a single over-long blocking line is shortened in place and marked rather than
  dropped — and wherever anything was removed the text now ends with a note naming how many lines went and the
  report path, in place of coming back quietly short. The same rule applies at all three sites that quote such
  a failure (the revision brief and the two diagnosis renders), while a diagnosis job record now stores the
  full evidence uncapped, since the cap belongs at render time and a capacity continuation's later rebuild used
  to re-render from an already-lossy copy. Separately, a review packet for any round after the first now
  carries its own instruction — confirm whether each earlier finding still applies before raising a new
  blocking one, and raise one only on text that changed or on something the earlier round could not have seen,
  saying which — and a text artifact above the snapshot cap is read and truncated at that point for both the
  snapshotting round and the round that diffs against it, rather than excluded, so a file above that cap still
  gets a delta. Round 1's own packet is unchanged.

- **Fixed: the launch gate carried no rule for a task's own phase, and a job's preflight bound only when it
  spelled out its own adapter.** A delivery record queued while a task's phase was open still launched once the
  gate that phase needed was set FAILED; an automatic revision queued the same way launched too; and the stall
  sweep relaunched a FAILED task sitting in a phase that was never open at all — the phase gate had only ever
  been checked once, at `tasks.eligible()`'s first pick, never again at launch. `gate.check` now carries the
  same phase rule its dependency rule already does, checked on every launch attempt, mirrored in
  `Supervisor._ensure_in_progress` for the one other entry point that can flip a task's status outside
  `gate.check`'s own call. Separately, a `process`/`python` job that left its own `adapter` field unset and
  reached that lane only through `config/routing.yaml`'s `cost_lanes` mapping was never preflighted at write
  time and never bound by the launch gate at dispatch time, so a command that would be refused on an
  adapter-spelled job of the identical shape launched unchecked; the preflight write path and the launch gate's
  own binding now both resolve the job's actual adapter — its own field when spelled out, else the cost-lane
  fallback — before deciding whether, and against what, to preflight it. Neither case reports a new reason: a
  task held by the phase rule reports the same `phase_gate` classification the Overview and task page already
  computed for a closed phase, and a job refused by the cost-mapped preflight reports the same preflight-failure
  shape a spelled-adapter job's refusal already used.

- **Fixed: a record the launch gate itself was holding (the phase rule above, or an unmet dependency) read as
  "this task has a job running right now" on every owner-facing surface, and the cost-mapped preflight rule
  stopped short of the two older call sites built for the same absent-preflight case.** Such a record stays
  open at PREPARED with its own `held` reason, never advancing — which the task page, the Overview, the idle
  alert and the stall sweep all used to read exactly like a job genuinely in flight: the task page showed no
  reason at all, the Overview listed the record "about to launch" while leaving the task out of its own
  blocked-task preview, the idle alert could never fire while the record stayed open, and the stall sweep
  treated the task as busy and skipped it, whatever its status. All four now read the record's own `held` field
  first: the task page and the idle alert compute the structural reason as if the record were not there, the
  Overview's row says "held" with the gate's own reason instead of "about to launch", and the stall sweep's busy
  set excludes it. Separately, `preflight.pending_backfill` and `tasks.backfill_job_preflight` — the one-time
  sweep's own queue and the gate's run-on-absent fallback — still bound a job's preflight only on its literal
  `adapter` field, the same gap the write-time and launch-time binding above already closed; a block that
  predates both the preflight check and its own `adapter` field, reached only through the cost-category mapping,
  was never queued by the sweep and never filled by the fallback, so the backfill window could close with no
  preflight ever recorded for it and the gate's "preflight missing" refusal became permanent. Both now resolve
  the same fallback adapter `preflight.attach` already does.

- **Fixed: a new task could be born already finished, two of the three writers that create or move a task's
  own write scope skipped the containment check the third already enforced, and a reviewer equal to (or
  configured identically to) the role it reviews imported with no word said about it.** A queued `task.create`
  or a seed row for an id that does not exist yet is now refused unless its `status` is one of the three values
  a brand-new row may ever carry (`NOT_STARTED`, `READY`, `BLOCKED`); every other value — reachable in the
  ordinary course of work only through a delivery, a review, an owner's force or hold — used to be accepted
  outright, including by any actor, making the row's own dependents eligible with nothing built. A created
  document also no longer keeps whatever the caller sent for `delivery`, `history`, `forced`, `held` or
  `counters`; each starts empty regardless, the same as a brand-new row's `attempts`/`result` already did.
  Separately, `patch_task` and the update branch of `import_seed` now refuse an `owned_paths` entry outside the
  project root exactly as `check_new` already does on create (the same function, the same message, the same
  eleven refused shapes) — until now, only a *new* task's scope was checked; an *existing* task's scope could be
  patched or re-imported straight out of the root. Finally, importing a contract whose `reviewer` names the
  `owner_role` itself, or a `reviewer` configured onto the very same adapter and model as `owner_role` (an agent
  lane only — a shared default on a non-agent lane does not count), now reports a warning; neither case is
  refused, since a project may accept the risk knowingly, but until now neither was even named. **Stricter for
  the owner's own routes only:** a status or a write-scope value an owner could previously set by `task.create`,
  a seed, a direct patch or a re-import is now refused in the four shapes above; nothing a plan can reach changes
  (a plan's own `create_task` and `patch_contract` already validate and re-validate before `patch_task` or
  `import_seed` ever see the value). **Migration:** a project that already relies on creating a task directly at
  `COMPLETE`, or on patching/re-importing an `owned_paths` entry outside the root, must build the task through
  its ordinary lifecycle (delivery, verification, review, approval) instead, or keep the scope inside the root.

- **Fixed: three gaps in what verification accepts as evidence.** `repo_manifest`'s project-level excluded
  directory names (`state`, `models`, `secrets`, `runs`, `uploads`) now prune only at the root of the project
  tree, not at every depth, so a write inside a same-named folder nested anywhere else (an ordinary package's
  own `src/models/`) is reported as an undeclared write instead of being invisible; the tool-managed trees that
  churn on their own wherever they sit (`__pycache__`, `.pytest_cache`, `.ruff_cache`, `node_modules`, `.git`,
  `.venv`, `.idea`, `.vs`) still prune at any depth, including a nested one. A declared command that only reports
  a version, prints help, or lists what it would run or how it is configured (pytest's `--collect-only`/`--co`;
  ruff's `--show-files`, `--show-settings`), or (ruff) exits 0 regardless of what it finds (`--exit-zero`, `-e`),
  or (ruff's `--diff`) only previews the fixes it could make and so reports nothing about a violation it cannot
  fix, exiting non-zero only when there is one it can, or (ruff's `--stdin-filename`) reads the code to check
  from standard input and only names the path afterward — and this re-run gives it no input of its own, so the
  check lints nothing and reports nothing about the file it names —
  is refused as evidence outright, in each spelling named here — bare, with a value written after
  an `=`, or, for a short flag (`-e`, or `--help`'s own `-h`), as one letter of a clustered short flag (`-qe`,
  `-eq`, `-sh`) — and a pytest or `python -m unittest`
  re-run whose own summary reports no test
  actually run — meaning at least one test that passed or failed, not merely one that was collected, skipped, or
  marked an expected (x)fail/(x)pass, however many of those the summary counts — is refused even where its exit
  code is 0. A bare `-` as a declared command's own argument — ruff's own spelling of the same "read from
  standard input" shape, with no path named at all — is refused the same way and for the same reason, for every
  tool the allow-list admits. Every declared command's own child process is now given an explicit, empty standard input
  (`subprocess.DEVNULL`) rather than whatever this process's own happens to be, so a command re-run under
  verification can no longer inherit an open terminal and block on it until its own timeout; probed against one
  honest declaration of each of this framework's own three default allow-listed runners (`pytest`,
  `python -m unittest`, `ruff check`), none of which reads its own input from the stream, so none of those three
  is affected — a project's own configured allow-list entry, or its own test code that reads standard input
  under an honest runner declaration, is not probed here and this change reaches it too. A clustered short flag
  is read letter by letter, in the case the declaration wrote it: a token that is a single dash followed only
  by letters is tested one letter at a time against the flags refused above — `-e` and `-h`, both lowercase —
  whichever tool the command names, and the refusal names both the letter it refused and the token that letter
  was read out of; an uppercase letter matches neither and is not refused by this read. One consequence is
  worth stating plainly, because it refuses a command that carries no refused flag of its own: a one-letter
  option whose own value is written inside that same token, with neither `=` nor a space (`-kverify`, `-Werror`),
  is read the same way, so such a command is refused as soon as any letter of the value, in the case it was
  written, is `-e` or `-h` — a report-character spelling such as pytest's own `-rfE` carries no lowercase `e`
  or `h` and is unaffected — spell the value as a separate argument (`-k verify`, `-W error`) and the command
  is unaffected regardless of its case.
  A check narrowed by its own configuration until nothing can fire, or pointed at a path that holds
  nothing of what it checks — ruff's own `--ignore` of the one code that would fire, an equivalently empty
  `--select`, or a declared path under which ruff finds no file of the language it checks and says so on its own
  stderr — still passes as evidence exactly as before: no flag list can tell either shape apart from the honest
  form it resembles, a deliberate narrowing or a path that genuinely holds nothing to check, so this refusal does
  not reach it. Bare `ruff` (no subcommand) is dropped from the default allow-list — it
  can format or fix instead of only checking — and `ruff check --fix` / `--fix-only` / `--add-noqa` / `ruff format`
  are refused even once `ruff check` itself matches, in each spelling named here — the bare flag and the form
  that writes it with a value attached (`--add-noqa=true`), refused the same as the bare flag. A declared
  `ruff check` itself now runs with fixing pinned off in both of ruff's own fixing settings — `--no-fix` and
  `--no-fix-only` inserted immediately before the command's own `--` end-of-options separator when it carries
  one, appended after everything else when it does not — so a project's own
  `--config fix=true` or `--config fix-only=true` on the command line, or `fix = true` or `fix-only = true` in
  its `ruff.toml` or `pyproject.toml`, no longer has the re-run rewrite the file the check is pointed at instead
  of only reporting on it; the check still runs and still fails on what it finds, and a declared command that
  already carries either override itself, before its own `--`, is unaffected.

  **What the refusals and the fixing pin promise, and what they do not.** The refused-flag list and the fixing
  pin are a list of forms, not a property of the tool. A declared `ruff check` is re-run with its own fixing
  turned off and with the flags named above refused in the spellings named above; what verification then holds
  is evidence of what that tool's exit code means under the project's own configuration and options, and
  nothing more. The verifier reads no tool's argument grammar and no tool's configuration schema: a setting in
  a project's own configuration file, or a spelling of an option this list does not name, can still put a
  declared check into a mode that rewrites what it checks, or into one that reports nothing, and verification
  accepts the exit code it is given. Two further limits follow from where these checks sit rather than from the
  list. The undeclared-write scan runs before the declared commands do, so whatever a declared command itself
  writes while it is re-run is outside what verification compares — including a write that a legitimate option
  redirects onto the very file the command was told to check. And where a declared command names its own
  working directory, the interpreter it is re-run under is that directory's own virtual environment when one
  exists; that directory belongs to the project, so the interpreter does too, along with anything that runs
  when it starts. Read every clause above as covering the forms it names.

  **Migration for a project that relies
  on its own configured `fix = true` or `fix-only = true` (command line, `ruff.toml` or `pyproject.toml`) during
  verification:** the re-run declared check no longer applies either; run a separate, explicitly declared
  fixing step outside verification instead. **Migration for an allow-list or a task's own
  `checks`/`tests` that name bare `ruff` today:** spell it `ruff check` (or `python -m ruff check`); the bare form
  no longer matches `verification.allowed_test_commands`'s default and is refused as evidence from this release
  on. **Migration for one that names `ruff check --fix`, `--fix-only`, `--add-noqa`, `--exit-zero` or `-e`
  today:** drop the flag, in every spelling named here — the bare flag, the form with a value written after
  an `=` (`--add-noqa=true`), and, for a short flag (`-e`, or `--help`'s own `-h`), one letter of a clustered
  short flag (`-qe`, `-eq`, `-sh`) — none of
  which changes the refusal; none of the five is accepted as test evidence from this release on, each for one
  of two reasons (the first three rewrite files the task's own checks never do; the last two make a failing
  check impossible to observe). **Migration for one that names `ruff check --diff` today:** drop the flag; a
  declared check in a mode that only previews the fixes it could make is refused as evidence from this release
  on, because it reports nothing about a finding it could not fix — declare the plain check instead.
  **Migration for one that names `ruff check --stdin-filename` today, or whose own argument is a bare
  `-`:** name the file or directory to check as an ordinary path argument instead; a declared check whose input
  is read from the stream rather than from the path it names is refused as evidence from this release on, since
  verification gives a re-run command no input of its own.
  **Migration for a command that writes a one-letter option's own value inside
  that option's own token, with neither `=` nor a space (`-kverify`, `-Werror`):** a token that is a single dash
  followed only by letters is read letter by letter, in the case it was written, so such a value is read as
  further short flags and the command is refused as soon as any letter of it, in that case, is `-e` or `-h`;
  an uppercase letter matches neither, so a report-character spelling such as pytest's own `-rfE` is unaffected
  — spell the value as a separate argument (`-k verify`, `-W error`) and the command is accepted exactly as
  before regardless of its case. **Migration for a declared command
  that is a
  module every test of which skips or is marked an expected failure on the platform the check runs on:** that
  command is refused as evidence from this
  release on, with the same message a clean-exit command that runs nothing at all gets; declare a command that
  runs at least one test on that platform, or carry that module's criteria as a reviewer's read instead of as a
  declared test.

- **Fixed: a verification record named a declared command's own text, its interpreter, its cwd and its PATH,
  never what the command actually ran.** A declared `ruff check` whose fixing this release pins off, or a
  declared test command whose own `--basetemp` this release rewrites, left no trace of either pin on the record
  once it ran, so telling a pinned command apart from the one it was declared as meant reading this module's own
  source rather than the record it produced. Each observation in `verification.json`'s own `tests` list whose own
  exit code is recorded now also carries `argv`, the exact list the child process was given, after every pin
  above: before this entry, one such observation read `{"command": "ruff check --select F pkg", "exit_code": 1,
  "interpreter": "<python>", "cwd": "<dir>", "path": "<PATH>"}`; after it, the same observation also carries
  `"argv": ["<python>", "-m", "ruff", "check", "--select", "F", "pkg", "--no-fix", "--no-fix-only"]`, naming both
  overrides this release appends. A declaration neither pin touches records an `argv` equal to its own parsed
  tokens, rather than nothing. A command this release refuses outright, cannot parse, finds no command text for,
  finds a bad `cwd` for, runs out of budget before spawning, or whose spawn fails, times out, or is read as
  having run no test at all, still records only `command`, `exit_code: None` and `error`, exactly as before this
  entry — an observation that was never given an exit code never had an `argv` worth recording either. `argv`
  is recorded whole and unscreened, the same way `command` already is — both are the declared text (plus, here,
  whatever this module itself appended), never a tool's own output, so this addition needed no screening the
  record did not already forgo. No verification behaviour changes: nothing about what passes or fails moves, and
  every existing key on the observation still carries what it carried before.

- **Fixed: the no-test-run check now covers `python -m unittest`, not only pytest, and a no-evidence refusal
  names its own flag.** The "did a test actually run" check that already refused a clean-exit pytest command
  reporting no test now does the same for `python -m unittest`, reading its own summary line ("Ran N tests") the
  way the pytest check reads pytest's; a discovery that matches no file is refused as evidence even where
  unittest's own exit code is 0. A command refused for carrying a no-evidence flag (`--fix`, `--version`,
  `--collect-only`, ...) now gets its own message naming that flag, instead of the same "not in
  `verification.allowed_test_commands`" message a command simply missing from the allow-list gets — which used to
  list every allowed tool, including the one the refused command's own argv names. **Migration for an allow-list
  or a task's own `checks`/`tests` that already name `python -m unittest` today:** no change unless the declared
  discovery itself matches no file, or every test it discovers skips or is marked an expected failure; either
  case now reports "test runner reported no test run" instead of passing. A declared command already refused for
  a no-evidence flag now gets a different message naming the flag; no change in which commands are accepted or
  refused.

- **Fixed: a verification no longer reverts another task's accepted, checkpointed work as its own residue.**
  Two tasks running side by side used to trip over each other: one was accepted and its paths committed to git
  while the other's own attempt, baselined before that commit, was still being verified — the commit's paths read
  as the still-verifying attempt's undeclared writes, failing it for work it never touched and reverting the
  other task's already-accepted files (deleting a new one, flagging an edited one for an owner decision). A
  checkpoint now records what it commits in the same ledger an owner's Settings edit already uses, so a change an
  accepted checkpoint explains is never charged to a different attempt; independently, the residue revert itself
  now refuses to delete or overwrite a path a checkpoint has already made part of git's own history — whether
  its current content already matches that history or a checkpoint created the path after the attempt's own
  baseline. A genuine undeclared write — including one layered on top of another task's checkpointed path —
  still fails verification.

- **Fixed: two gaps in the fix above.** The own-writes ledger entry a checkpoint commits is written only once
  that commit itself runs, the last step of a turn — a verification landing between the other task's own
  COMPLETE (its job record already archived) and that checkpoint actually committing was still charged for the
  accepted content, unbounded for as long as checkpointing stays disabled, skipped, or past its own retry bound;
  the concurrent-ownership scan now also excuses a task whose checkpoint is pending, and a task whose own
  COMPLETE transition finished after the verifying attempt started, neither of which needs a live job record.
  Separately, the residue revert's "current content already matches HEAD" guard took matching bytes alone as
  proof a checkpoint produced them, so an attempt that reset a stranger's dirty, uncommitted edit back to HEAD's
  own bytes (a stray `git checkout`/`stash`) was waved through with no task note and no owner item; the guard now
  fires only when the own-writes ledger itself names a checkpoint that produced that exact content, and a git
  call that fails or times out while reading HEAD is told apart from "no such path there" instead of being read
  as the same thing — a checkpoint-created path is no longer deleted when git itself cannot be asked.

- **Fixed: `gate.set` no longer creates an undefined gate, and a gate already PASSED can no longer be silently
  re-stamped.** Setting a gate id the record did not already declare used to write one on the spot, PASSED, for
  any actor — opening any phase that named it with none of that gate's own requirement flags ever in force.
  `gate.set` now refuses a gate id the record does not define, with nothing written. Separately, passing a gate
  that is already PASSED used to overwrite its recorded `passed_at`/`passed_by` with the new call's, discarding
  the first pass with no trace; `gate.set` now refuses a second PASSED on a gate already PASSED, leaving its
  recorded time and actor untouched — every other status transition, into or out of PASSED, still moves exactly
  as before, and an operator who genuinely needs to re-pass a gate moves it to OPEN or FAILED first, then passes
  it again. Last, an evidence entry that does not resolve to a real path under the project root used to go
  unexamined; it is still accepted as recorded (evidence is free text and a URL is a legal entry), but the gate
  record now carries a warning naming which entry could not be found and why. The owner-acknowledgement rules
  (`owner_ack_required`, `is_owner_actor`) are unchanged.

- **Fixed: two more routes to the same hole the entry above closed.** Acknowledging a gate id the record did not
  already declare created one on the spot too, through `gate.ack` rather than `gate.set` — it now refuses exactly
  the way `gate.set` does, with nothing written. Separately, the command bus replays a handler whenever a crash
  lands between the handler's own write and the record of having applied it; `gate.set`'s handler ignored its own
  command id, so a replayed PASSED on a gate already PASSED by that same command was read as a second, genuine
  pass and refused — correct for two different commands trying to re-pass the same gate, wrong for the same
  command seen twice. `gate.set` now carries its command id through, and a replay with a matching id is a no-op;
  a different or missing id against an already-PASSED gate is still refused exactly as before. An operator who
  genuinely needs to re-pass a gate still moves it to OPEN or FAILED first, then passes it again — unchanged by
  either fix.

- **Fixed: the boundary gate skipped any file it could not decode, its vendor term list had fallen behind, a
  built-in secret pattern matched ordinary prose, and a configured pattern reusing a built-in's name was never
  reported.** A packaged text file saved in an encoding other than UTF-8 (a script written by a shell whose own
  default is UTF-16, a stray byte from a single-byte encoding) raised `UnicodeDecodeError` in both the
  literal-scanning and the vendor-scanning loop, and both treated that exactly as they treat a file that
  vanished between listing and reading: they moved on. So the one kind of file neither rule ever read could
  carry a real host name or a drive path and pass the gate unseen. Such a file is now a violation of the
  no-project-literals rule in its own right, reported once, and — like every other hit of that rule — excused
  only by an explicit entry in `boundary.toml` naming the file and the text the finding reports, never by
  widening the rule. The import rule read its files through the same call inside a `try` that caught only
  `SyntaxError`, so an undecodable `.py` file aborted the whole gate before any of this ran; it is now skipped
  there and reported by the literal rule instead. The vendor-and-model term list gained several model names in
  current use that were missing from it, which means a file outside the explicitly listed ones that names one of
  them now fails the gate where it used to pass. Separately, the two built-in secret patterns whose prefix is
  `sk-` kept refusing a match that starts mid-word but still matched a word that begins with that prefix at a
  genuine boundary and continues as a long run of lowercase words joined by hyphens — the shape of an ordinary
  path segment or hyphenated identifier. Since a packet carrying a credential pattern is refused, a task whose
  own text happened to contain such a phrase could be blocked by it. Both patterns now exclude a run made only
  of lowercase letters and hyphens, while any run carrying a digit, an underscore or an uppercase letter — every
  real key shape — still matches: **a deliberate narrowing of a detection**, the one change here that could in
  principle miss a credential, and it can only miss one that is all lowercase and hyphens for its whole length.
  Last, `secrets.patterns` is unioned by the whole `(name, regex)` pair rather than keyed by name, so giving a
  configured entry a built-in's own name adds a second, independent pattern under that name instead of
  overriding the built-in, and both run. `supervisor doctor`'s policy check now **warns** when that has happened,
  naming the pattern and both regexes, and stays silent when the two agree. **For owners:** the project template
  `supervisor init` stamps shipped a `config/policy.yaml` that restated those two `sk-` patterns under their
  built-in names with the older, unbounded expressions; both entries are gone from it (they come from the
  built-in floor now) and a third entry's regex is requoted to match the floor's text exactly, so a project
  created from here on gets a credential policy that neither reopens the exclusion above nor trips the new
  warning. An existing project still carrying that older stamped file will see exactly that warning on its next
  `supervisor doctor`: deleting the two named entries from its own `config/policy.yaml` takes the floor's
  patterns and clears it.

## 2.9.0 — 2026-11-23

- **A supported upgrade floor, and the compatibility shims it makes dead.** `supervisor migrate` still carries a
  project of any recorded version forward — the migration transforms themselves are unaffected — but a project
  must run it before it runs the loop: below framework 2.0.0 (the plugin rename, whose own warning promised "a
  later major release reads only the new names"), the doctor's project check and the Control Center's Start now
  name the floor and the path through it (`docs/UPDATING.md`, "Supported upgrade floor") rather than the ordinary
  version-mismatch note. Seven runtime fallbacks that existed only to carry a shape a migration already rewrites
  are gone, each checked against the floor on its own terms: `gate.limits()`'s pre-1.0 `max_gpu_jobs` reader, the
  1.2.1 flat/by-plugin projection-cache shapes (self-heals regardless), a model lane's pre-1.7.0 spec missing
  `idle_s` (such a job cannot still be open), a pre-1.4.0 question-shaped inbox decision item, a release tag
  naming only the pre-2.0.0 contract file names, and the one-off `tasks.migrate_ownership` / `task
  migrate-ownership` (import has refused a task with no `owned_paths` since 1.0.0).
- **Plugin API: `config()` and `resources()` no longer fall back to the pre-1.12.0 config shapes (compatible).**
  Until `supervisor migrate` had moved them, `config(layout, <legacy section>)` also read the manifest's
  `config.legacy_sections` straight off their old top-level routing.yaml sections, and `resources(layout)` fell
  back to an old top-level `gpu`, each with a `DeprecationWarning`. Below the supported upgrade floor (2.0.0)
  neither fallback is reached any more; both functions read only `plugins.<identity>` / `resources.gpu`, exactly
  as documented for a project already migrated. `config.legacy_sections` is still a manifest field (it still
  names a section's own sub-parts); it is simply no longer a second place either function reads from.
- **`supervisor lane reset <lane>` and the generic command's own entry point.** `lane.reset` had no CLI
  subcommand and no button, only `supervisor cmd lane.reset` (the framework review's "Handlers with no
  producer", alongside `issue.resolve`, which got its own entry point in an earlier release). Queued like every
  other command; the generic path keeps working unchanged.

- **Fixed: five small items from the framework review (R-28).** `runtime.heartbeat` now records the writer's
  own `{pid, create_time}`; `runtime.is_live` believes a document with that recorded only while the exact
  process is still running, so a turn of any length (a repo-wide snapshot, a git commit, a whole verification)
  is never reported offline while its process is actually alive, the Control Center's Start button stays
  disabled while the loop is actually live, and a process that has died is never read as live no matter how
  long its last turn was. `loop.RENDERED_PROJECTIONS` and `tasks.VOLATILE_PROJECTIONS`, literal copies of
  `verify.EXCLUDED_FILES` each redundantly unioned with a function that already contains it, are gone; both call
  sites read `verify.excluded_files()` directly. A new `supervisor.routing_config` module is the one place
  `config/routing.yaml` is opened and parsed; the three routing loaders and about a dozen inline readers across
  the tree now delegate to it instead of each re-implementing the same read. `/tasks?phase=<value>` no longer
  raises on a superscript, subscript or circled digit (`isdigit()` accepted them; `int()` did not) — the filter
  now uses `isdecimal()`, exactly the predicate `int()` itself parses.

- **Fixed: `migrate attempts --apply` rewrote an allocator-written record's own `cause` back to `scheduled`
  instead of verifying it, and `check_attempts` named a deleted job record under two assertions instead of one
  (both carried from the 2.8.0 round-2 review).** Apply now classifies a resolved record into three buckets —
  stamped, allocator-written-but-unstamped (verified on `attempt`/`kind`/`seq`/`parent` only, never on
  `cause`/`scope`), and bare — so a record the allocator already wrote keeps the `cause` it was opened with.
  `check_attempts`'s assertion 2 is skipped for a job id that does not resolve at all: assertion 1 has already
  named it, and a missing record is not a second, different kind of failure. A conversation thread past nine
  turns now has its own ordered reader, `conversations.turn_jobs(layout, thread_id)` — additive; the Control
  Center's chat view already reads a thread's turns from its own file in file order, so nothing production calls
  it yet, but it is the reader available wherever one needs a thread's own order.

- **Fixed: the start-up guard read and parsed every archived job record on every `supervisor run` process start,
  with no way to tell an already-known-migrated archive from one that still needed checking, and its refusal
  message named only `state/runtime/jobs/` even though the same message's `bad[]` list already named archived
  files (both carried from the 2.8.0 round-2 review).** A stat-only fingerprint of the archive's own listing —
  never a bare existence flag — lets a start-up skip re-reading every file an earlier start-up already found
  clean; a restored backup, an out-of-band write into an already-archived folder, or an existing archived
  record's own bytes changing underneath it each change that listing and are caught on the next comparison, not
  trusted on the marker's word alone. The refusal message now names the archive alongside the live job
  directory.

- **Plugin API: `Layout`'s own doc corrected, not changed (editorial, R-27/F21).** `docs/PLUGIN_API.md` said
  `NoProject` is raised when no `project.yaml` is found and `SUPERVISOR_ROOT` is unset; `Layout()` has never done
  that — it falls back to the current working directory, exactly as `supervisor.paths`'s own module docstring
  already said (so `supervisor init .` can bootstrap an empty folder). The doc now says so. `NoProject` is for a
  caller that wants to refuse before building a `Layout` at all, the CLI's own pattern (`find_root()` is `None` ->
  raise, before `Layout(root)`); nothing about `Layout()`'s behaviour changes.

- **Plugin API: `Result.model`, `.session_id` and `.usage` are reserved now, not populated (R-25).** Every
  built-in lane (`claude_cli`, `claude_api`, `codex_cli`) used to forward the model id, the CLI/API session id and
  the measured token usage into the `Result` it returned; nothing in the framework ever had a reader for any of
  the three (the loop reads `status`, `error`, `artifacts`, `notes` and `raw` only), so that `Result(...)`
  assignment cost a dict lookup for no one. Each lane still parses the same session id, model id and usage it
  always did, for its own `raw`/`result_meta.json`/usage-ledger purposes; only the unread copy onto `Result` is
  gone. The three fields stay declared, with their documented defaults (`None`/`None`/`{}`), so a plugin lane
  that already sets them keeps working unchanged; the built-in lanes simply stop setting them. `docs/PLUGIN_API.md`'s
  `Result` section says so. This follows `Result.digest`'s own precedent for a public field nothing reads: the
  signature stays and only the behaviour behind it changes, so no major version is needed.

- **Plugin API: `Registry.job_schema(adapter, model)`.** Additive. A plugin
  adapter may now declare a pydantic model for the keys its own job adds beyond `job_spec`'s framework-known
  fields; an unknown key is refused once a schema is declared for that adapter, and only ever a warning with no
  schema declared at all, so an installed plugin from before this release keeps working unchanged. Every
  built-in lane but `process` (`claude_cli`, `claude_api`, `codex_cli`, `human`) now declares its own, so a
  misspelled key on one of those is refused the same way, not only warned. A lane that can review declares the
  confinement keys the framework composes into a review or diagnosis job itself (`tools`, `sandbox`,
  `write_scope`, all three overridable per role in `config/routing.yaml`) whether or not it reads them, so that
  documented shape stays writable by hand; a lane with its own schema that ignores a key ignores it, as before.
  **Behaviour change a plugin's own
  code can rely on, not only its registration:** `task.job` is a declared field now (next entry), not a key of
  `task.model_extra` — a lane that read `task.model_extra["job"]` or subscripted `task.job` itself reads nothing
  there any more; `job_spec(task)` (`supervisor.plugin.job_spec`, unchanged) is and remains the one documented way
  to read it, and still returns a copy of exactly the keys the document carries, never a typed field's default
  the block never named. The reference plugin declares a schema for its own lane, so `examples/` shows the hook
  in use.

- **Plugin API: `Registry.capabilities(adapter, mapping)`.**
  Additive. A plugin lane may now declare its own capability data in the same closed, framework-known vocabulary
  the framework states for its own five lanes (`durable`, `network`, `max_duration_min`): read by
  `supervisor.capabilities.for_lane` and matched against a task's declared `needs` exactly as a built-in lane is,
  instead of only ever drawing the `needs_lane_unknown` warning a lane with no declaration at all still does. An
  unknown key, a value of the wrong type, or one of the framework's own five lane names (their capability data is
  `supervisor.capabilities`'s own stated table, not a plugin's to declare) is refused. The reference plugin
  declares its lane's capability data, so `examples/` shows the hook in use.

- **Fixed: `job` was not a declared field, so a misspelled key was silently ignored and a seed could not carry
  one (R-11).** `Task.job` is now a typed `Job` model (`adapter`, `template`, `params`, `argv`, `fn`, `timeout_s`,
  `idle_timeout_s`, `retry_on`, `stdin_file`, `model`, `effort`, `prompt`, `result_kind`); a wrong type is refused
  the moment a document carrying it is written. `job` now joins the contract fields that create, import, refresh
  and patch carry (`tasks.CONTRACT_FIELDS`'s sibling list), under a rule on who is writing rather than on the
  field: the owner — any actor `gates.is_owner_actor` recognizes
  (the CLI's `owner`, the Control Center's `owner-ui`, or any `owner-<channel>`), through a create, a seed
  import, `task.set_job` or a patch — may write any job block, including a literal `argv`; a plan may write only
  a template id and typed params; nothing else may write one at all, `task.set_job` and `task.create` included.
  A seed row updating an existing task now applies the job it carries like any other field instead of reporting
  `job_not_applied`, which is gone from the tree. **Behaviour change for a caller of `task.create`:** a created
  task's `job` is checked like every other write path's — an envelope whose `actor` is neither the owner's nor a
  plan's is refused where it used to be applied, and the created row's adapter keys are schema-checked too. Every
  real submitter already names an owner identity (the CLI's `task create`, the Control Center's routes), and the
  one caller that builds a document itself (a plan's `create_task` — the only path a diagnosis reaches this
  through) may not name `job` at all.

- **Plugin API: `job_spec`'s own section names the typed `Job`'s framework-known keys (editorial).** The section
  described `job:` as an arbitrary mapping (`{adapter: render, scene: ...}`); the entry above already made the
  keys fixed and typed, this just names them where a plugin author actually reads `job_spec`'s own doc. No
  behaviour changes: `job_spec()` still returns a copy of exactly the keys the stored block carries, never a typed
  field's own default the block never named.

- **`config/job_templates.yaml`, the preflight, and a launch gate that requires one.** A project's own template file declares the executable line a `process`/`python` job may
  reference (`supervisor.templates`): an argv whose slots are one argv element each, typed parameters, a probe,
  `may_be_set_by`, a timeout cap and a `needs` block — the framework ships none of its own, and a template
  whose `argv[0]` is a shell (`sh`, `bash`, `cmd`, `powershell`, `pwsh`, `zsh`) is refused unless it is marked
  `may_be_set_by: [owner]`. Whenever a `process`/`python` job block is written — by a create, a seed, a patch,
  `task.set_job`, or a plan — `supervisor.preflight` checks it once (a wrong path, a wrong port, an
  unregistered `python` `fn`, a parameter that does not match its declared type or its callable's signature, an
  executable that does not resolve, a `timeout_s` above the lane's or the template's own cap, a `timeout_s`
  below the template's `needs.duration_min`, a secret-shaped value, or a failing/escaping probe — each its own
  code) and stores the result on the task as `job.preflight: {ok, at, template, probe_digest, detail}`; the
  gate refuses to launch a `process`/`python` job whose stored preflight is absent, failed, or was recorded
  against a different job block than the one on disk. A job block carrying a literal `argv`/`fn` declares no
  parameter slots at all, so nothing in it is required to exist. The probe (when a template declares one) runs
  under the same declared base environment (R-24) the launch itself would get. **Behaviour change:** a
  pre-existing `process`/`python` job block with no stored preflight does not launch after this release; the
  backfill that preflights one at the gate on its first launch, until a one-time sweep is recorded complete,
  ships in a follow-on step of the same release.

- **Upgrading in place: a one-time sweep preflights every pre-release `process`/`python` job block, no
  `supervisor migrate` needed.** The first loop turn after this release backfills `job.preflight` onto every
  existing `process`/`python` task with none (oldest first, bounded per turn), so the launch gate above does not
  stop a store written before this release; before the sweep completes, an absent preflight is instead checked
  synchronously at that task's own first launch. A block that fails gets no retry loop: one deduped owner item
  names the task and the refusal, and a task still able to launch shows `preflight_failed` as its reason; a
  task already terminal (`COMPLETE`, `CANCELLED`) is swept the same way with no owner item, since none could act
  on it. The sweep rewrites each touched task's whole stored `job` block (the canonical dump the preflight ran
  against, not merely an added key), so an operator auditing the upgrade's own git history should expect one
  large, mechanical commit across every legacy task file, not a small one.

- **A task declares `needs: {duration_min, network, resource, resumable}`, matched against lane capability data
  at the write; a job's time budget derives from a declared duration instead of a fixed default; Extend takes a
  duration.** `needs` is a new, optional, sticky contract field (an absent block is exactly today's
  behaviour everywhere): a key outside the four-key vocabulary, or a value of the wrong type, is refused; a task
  and its job's template naming different resources is refused (`resource_conflict`). The match
  (`supervisor.needs`) runs at every write that creates or changes a task's contract or job — refusing the row at
  an import or a patch, storing the refusal in the preflight for the owner's `set_job` on a live task, refusing
  the plan at a plan's `set_job` — against the framework's own five-lane capability table
  (`supervisor.capabilities`): a declared duration above the lane's resolved ceiling (`timeouts.ceiling_s`,
  `max_hard_cap_s` default 24h) is refused; `resumable: true` against a lane declaring `durable: false`, or
  against a present template that does not itself declare `resumable: true`, is refused; `network: true` against
  a lane declaring `network: false` is refused. Where the lane declares nothing at all, or declares no `network`
  key, the mismatch is a warning instead (`needs_lane_unknown`, `needs_unverifiable`), so a plugin lane from
  before this release keeps working unchanged; clearing a sticky `needs` block explicitly is reported as
  `needs_cleared`. The gate re-matches the same function against the lane a task actually dispatches to (routing
  can move after the write) and stalls a refusal-tier mismatch as its own `why_not_runnable` reason
  (`needs_mismatch`, admitting `cancel_task`/`hold`, never `resume`), logged once per task rather than every
  tick. A declaration describes the task's own delivery alone — a review, a verify job and a chat turn match
  nothing and derive no budget (`needs.applies_to`), so a declaration can never stall or misbudget the task's own
  review.
  `timeouts.resolve` takes additive `needs=`/`lane=`/`capabilities=` arguments: a declared `duration_min` derives
  a budget (`duration_min * 60 * timeouts.needs_headroom`, default ×1.25) when no explicit `timeout_s` is set,
  clamped to the same resolved ceiling; an explicit `timeout_s` above the ceiling is clamped and logged
  (`timeout_clamped`) rather than refused, since the write-time refusal (RF-08) binds only the `process`/`python`
  row of the preflight. All three lanes that have a work deadline — `claude_cli`, `codex_cli` and `process` —
  resolve their budget through one shared path, so the derived cap, the one composed ceiling and that log line
  reach every one of them: `ProcessAdapter.prepare` now calls the resolver (`lane="plain"`) instead of computing
  its own cap, and its unconfigured default (3600s, no idle limit) is unchanged. The ceiling itself is composed
  from one place for every reader (the cost category, the role profile and the lane's capability mapping), so a
  project setting `timeouts.max_hard_cap_s` per cost category or per role cannot have a write-time refusal and a
  launch-time clamp disagree. `python` and `claude_api` stay off the resolver (no work deadline to derive).
  A `process`-lane hard-cap stop on a job whose task declares `needs.resumable: true`, on a
  template that declares `resumable: true`, is recorded as a continuation instead of a failed attempt — the
  recorded loss was 8.0h of agent work killed at a policy cap nobody could describe as long; this is the budget
  side of the same fix.
  `agent.extend` now reads a declared offer set (`timeouts.extend_offers`, default `[3600]` — a project
  configuring nothing sees exactly today's single +1h), refuses past the lane's resolved ceiling
  (`timeouts.ceiling_s`, naming it rather than silently clamping), and dedupes a second extension of the same
  duration on the same job inside `timeouts.extend_dedupe_s` (default 10s) as a no-op reporting the existing
  deadline (`job_extend_deduped`) — closing the recorded burst of seventeen clicks on one job, ten of them inside
  two seconds. The Control Center's agent page now renders one **Extend** control per declared offer (a project
  configuring nothing still sees exactly one, **Extend +1h**) and every answer, including the dedupe window's
  no-op, states the resulting deadline. The unattended credit preference now skips (never refuses) moving a task
  onto `claude_api` when its own declared need would be refused there. A plan's `create_task` may declare `needs`
  on the task it creates; a `duration_min` above `plan.max_duration_min` (unconfigured default: that lane's own
  resolved policy cap) raises the plan to the owner authority class instead of refusing it.

- **A named external resource, declared by the project, serialises two tasks that would otherwise both publish to
  the same target.** A project declares `resources.<name>` under `config/routing.yaml` (the section
  the machine-wide lease already lives under), optionally naming `description` and `may_be_claimed_by` (default
  `[owner]`); a task claims it with `needs.resource: <name>`, already shaped and conflict-checked by the previous
  entry. An undeclared name is refused at the write (`claim_unknown`); a plan may name only a resource the project
  opened to it, whether it writes the name itself or selects a template that carries it. The launch gate holds the
  claim to one open job record at a time, modelled on the owned-path overlap clause it already runs: a second
  claimant stays PREPARED and is retried, with `why_not_runnable`'s `resource_claimed` naming the claim and its
  holder; a task's own continuation is never blocked by the record it replaces. There is no new store, TTL,
  heartbeat or reaper — the claim is the open job record and nothing else, so every way a job already stops
  (finishing, its task reaching COMPLETE/CANCELLED, the owner terminating it, or a crash `reconcile()` finds)
  releases it, each logged (`claim_taken`/`claim_released`, with its reason), and a loop restart with the holder
  still running does not. Across projects, the machine-wide lease (R4) now serves a claim too: a claim whose own
  declaration configures a `lease:` block is leased under its own name; a job holding the resource slot (the `gpu`
  flag) keeps the literal `"gpu"` lease exactly as before, including one that also carries a leaseless claim. A
  project that declares no resource sees no behaviour change, and the framework ships no resource name.
  `supervisor doctor` lists each declared resource with its current holder and waiter, and names a plan-selectable
  template whose own claim the project has not opened to a plan.

- **Fixed: thirteen settings a `project.yaml` or `routing.yaml` could carry had no reader anywhere, and two
  settings the loader already read had no documentation (R-26).** `description`, `repo.*`, `ui.title` and
  `owner.name` (`project.yaml`), and `version`, `roles.<role>.active_from`, `roles.<role>.second_opinion` and
  `resources.<name>.single_job` (`routing.yaml`) are gone from the loader, every shipped template and the setup
  docs; the "one job at a time" rule `single_job` looked like it configured stays exactly what it already was,
  `limits.max_resource_jobs` plus a job's own `gpu` flag — the two in-repo GPU-lane plugins now name that
  rule in their own docstrings instead of the key nothing read. `roles.<role>.result_kinds` — documented as a
  permission and, until now, never enforced — is implemented: `task import`, `task create` and `supervisor check`
  warn, and a plan's `create_task`/`patch_contract` refuse (RF-18, the same as any other contract warning on that
  path), when a role whose `result_kinds` is a non-empty list would be asked to produce a kind outside it; a role
  with no `result_kinds` key at all, or an explicit `result_kinds: []` (the shipped `owner` and `conversation`
  entries' own idiom for a lane with no result document — `adapter: human`, or a job that always sets a
  non-document `result_kind`), is not checked. `claude_api.eligible_roles` and `job.api_credits`, already read,
  are now documented (`docs/runbooks/claude_api.md`, `docs/TASK_CONTRACT.md`).

  **Migration:** none added; `supervisor migrate` is unchanged. A `project.yaml` or `routing.yaml` carrying any of
  the ten removed keys (`repo.*` is three) keeps loading exactly as before — the loader never read the key and
  still does not — `doctor` now names it and says it is safe to delete, a warning and never a refusal.

- **A diagnosis (or a human) can now propose a `plan` — a typed, six-operation document the framework itself
  validates, journals and applies — instead of writing `new_task`/`wait_for` prose a human had to turn into tasks
  by hand.** `supervisor.plans` is a closed vocabulary (`create_task`, `add_dependency`, `remove_dependency`,
  `patch_contract`, `set_job`, `resume`) over a plan's own scope and monotonicity rules: `validate()` refuses the
  whole document on any of 26 named codes — a plan authors no executable string (no `argv`/`cmd`/`fn`/`shell`
  field exists anywhere in the schema for one to reach), a secret- or path-shaped value is refused and never
  echoed back in the refusal, and a loosened contract field, a stale rev, a held subject or a graph cycle is
  refused the same way. A validated plan is written to its own journal (`state/plans/<id>.yaml`) before anything
  else is touched; `apply()` runs the applier's fixed order (create, dependency edits, contract patches, `set_job`,
  `resume` — always last, so nothing is released before every other operation has landed) idempotently, persisting
  each operation's own index to `done` before the next one starts, so a crash between any two operations resumes
  on the next turn exactly where it stopped; a plan that cannot finish after `plan.max_resumes` attempts goes
  `stuck` with one deduped owner item, nothing rolled back, and `cancel_plan` is the only way out of it. `set_job`
  is the one operation that can change what a task runs, and it is bound to the same real preflight
  (`config/job_templates.yaml`) a write-time job block gets, with the preflight transcript's own digest recorded on
  the plan. `supervisor plan validate|apply|cancel|show <id>` (CLI) and a read-only `/plans`/`/plans/<id>` Control
  Center page read and drive it.

- **An inbox item's buttons now carry a typed effect, not a keyword a human-written label merely hinted at.** A
  choice's label and detail are always rendered from its own effect (`plans.render_choice`, over a closed
  twelve-effect vocabulary) rather than trusted as the caller's prose; an owner-only effect (`apply_plan`,
  `cancel_plan`, `cancel_task`, `hold`, `release_hold`, `diagnose_now`) is checked for its required operand at
  creation, and a plan-tier effect is validated as the exact plan `apply_choice` would propose, so a choice
  already refused can never be offered. An answer reaches an effect only by naming a choice and carrying the
  digest of the choices it was shown (refused otherwise as `choice_not_offered` or `choice_stale`, "reload");
  free text that merely begins with a choice's own keyword names nothing and is recorded as a comment, which
  reopens the item exactly as before — on a `decision`-kind item as on any other, so a choice carried there is no
  longer a second way for the same prose to read as an effect. A failed effect is recorded
  (`choice_applied: {ok: false, error}`) before any reopen is attempted, so an answered item can no longer go
  quiet with neither an effect nor a record of why.

- **A plan now carries one of three authority classes — routine repair applies on the validator's word alone,
  shaping work and spend each reach a human — instead of a validated plan applying itself the instant it
  validates.** `plans.authority()` classifies a plan by the highest-ranked class among its own operations; class
  A applies immediately once `resume_plans()` routes it. Class B (shaping work: creating a task on an unmetered
  lane) and the owner authority class (spend) each reach the owner's one typed `apply_plan` choice — never prose
  — the moment `resume_plans()` routes them; class B is designed to wait instead for one other configured
  `plan.approver` role's own `plan_review` verdict (`plans.open_plan_review`/`apply_plan_review`,
  `APPROVE`/`REVISE`/`OWNER`), but nothing in this release dispatches that job to an adapter yet — no packet
  builder, no loop ingest hook, no result schema — so `resume_plans()` does not route a class B plan there until
  that dispatch exists; a class B plan for which no approver is configured reaches the owner the same way. A
  plan already found `awaiting_approval` with a `plan_review` record that names a job with no live record behind
  it at all — a store an earlier version wrote, or a job lost — is noticed by the same sweep and escalated to
  the owner too, exactly once. `why_not_runnable` now names a subject's own waiting plan directly (its id and
  what it is waiting on) rather than reporting the unclaimed-resource fallback. `supervisor doctor` warns when
  `plan.approver` names a role `routing.yaml` does not configure.

- **A diagnosis `defer` now proposes a `plan` instead of a `new_task`/`wait_for` block a human had to act on by
  hand.** A refused proposal gets exactly one more session of the same diagnosis job (`cause: continuation`,
  carrying only the frozen evidence, the refused plan and its refusal list — never a fresh look at the store) to
  correct it once; a plan refused a second time, or one the first session could not itself normalise into
  something valid, reaches the owner with both versions and both refusal lists, and never offers `apply_plan` for
  a plan already known to be refused. `diagnosis.RESULT_CONTRACT`'s `new_task`/`wait_for` keys,
  `diagnosis.NEW_TASK_FIELDS`, `diagnosis.release_plan` and the defer-counting half of `DIAGNOSIS_BUDGET` are
  retired; nothing reads them.

- **The idle alert, the Overview's "Up next" card and a task's own page now all read one computed reason for why
  a non-terminal task is not running, instead of the idle alert quoting an agent's last note about something else
  while the other two said nothing at all.** `supervisor.why_not_runnable.why_not_runnable()` computes one of ten
  closed codes (`unmet_dependency`, `phase_gate`, `role_inactive`, `lane_unregistered`, `preflight_failed`,
  `capacity_floor`, `resource_claimed`, `awaiting_review`, `awaiting_approval`, `needs_mismatch`) from the same
  deterministic primitives a delivery launch's own gate uses, with the same choices (`diagnose_now`, `cancel_task`, `hold`)
  offered everywhere that code is read; the loop's own PAUSE/DRAIN/STOP decision is read once as a caller guard
  ahead of it, never as an eleventh code, since it blocks every task identically rather than naming a fact about the
  one task shown.

- **A task's contract now carries its own generation counter, `contract_rev`, bumped only by a real
  contract-field change — and a recorded ACCEPT or owner approval is superseded the instant a judged-set field
  (`tests`, `checks`, `acceptance`, `artifacts`, `reviewer`, `review_note`, `evidence`) changes under it.** This
  closes a gap left open before the plan applier existed, when nothing yet wrote a task's contract without a
  human in the loop: without a counter, an ACCEPT given under a looser contract would still count after a plan
  tightened it. A non-judged contract field (`actions`,
  `depends_on`, and the scope/routing/authority fields) still moves `contract_rev` but never supersedes anything
  already recorded; `job` is outside `CONTRACT_FIELDS` entirely and never moves it. Every non-conversation job
  record and the delivery brief state the `contract_rev` the dispatch was built from; a review packet's
  prior-round block now names the contract change that superseded a pass instead of rendering the re-dispatched
  review as if it were the digest's first.

- **Fixed: an ordinary hyphenated or underscored word could trip the secret scanner, and a packet it refused
  could stop the loop entirely.** The built-in `openai_api_key`, `anthropic_api_key`, `github_token`,
  `slack_token`, `aws_access_key_id`, `google_api_key`, `meta_graph_token` and `jwt` patterns now carry a left
  boundary: a match may
  not start mid-word, so a word that merely glues a key-shaped tail onto an unrelated head is no longer mistaken
  for a credential, while every real shape in its real place (line start, after a space, quote, backtick, `=`,
  `:`, `(`, `KEY=sk-...`, `"Bearer sk-..."`) is still caught and redacted exactly as before. Separately, a
  genuine refusal building one task's own packet (a revision, review or diagnosis brief, including the rebuild of
  one for a continuation after a capacity deferral or a lane reroute) is now caught at the dispatch boundary that
  raised it: that one task stops for the owner (BLOCKED, with the one owner decision card a stopped task already
  gets — not a fresh card per turn, so one task's refusal can no longer spend the shared per-role inbox budget
  every other task's decisions and approvals need) carrying the refusal's own message, never the matched text,
  and every other task keeps dispatching. A false positive on one task can no longer raise out of `settle()` on
  every later turn until the loop-error breaker stops the loop, and nothing re-offers the refused packet next
  turn. The two fail-closed conditions that are *not* about one packet's text — the credential store could not be
  enumerated, and a required packet-screen plugin would not load — still stop the loop rather than walking the
  task list one BLOCKED task at a time: nothing dispatches either way, and a machine-wide misconfiguration is
  reported as one. Plugin API (additive, compatible): `policy.PolicyViolation` now carries `scope`, `"task"` for
  a screen's own refusal of a packet (the default, and what a plugin screen raising one gets) or `"machine"` for
  a condition that refuses every packet on the machine.

## 2.8.0 — 2026-11-16

- **Plugin API: additive, for the attempt-identity change.**
  `submit_command(..., job_id=None)` gains the one thing P3-R2-3 found missing: a job can tag its own command, so
  its failure reaches an owner issue and the job's own result waits on it, exactly as every CLI verb has since
  R-19 — the default stays interactive and the library still reads no environment variable. `Adapter`'s
  documented `prepare(layout, task, attempt_id)` keeps its signature; `attempt_id` is no longer promised to parse
  as `<task>.a<n>`, so a lane takes its `run_dir` from the spec it built, not from the id. `Result.digest` is
  documented reserved and unset, deprecated for removal in the next major version. `SUPERVISOR_ATTEMPT` keeps its
  value; `SUPERVISOR_JOB` is added with the same value and `SUPERVISOR_ATTEMPT_NO` with the integer, for anything
  that parsed the old id suffix; removing `SUPERVISOR_ATTEMPT` and the `attempt_id` parameter name is announced
  for 3.0.0. `supervisor.testing`'s `job`, `jobs` and `running_job` (unstable, G2 does not record them) follow the
  same rule: `job()` returns `None` on a miss instead of raising, under either id shape; `jobs()` orders every
  record by `(attempt, kind, seq)` even without a `task_id`; `running_job()` gains `kind=`, `attempt=` and
  `seq=`, each omitted by default. No name is removed and no signature breaks a caller. **Migration note for a
  plugin's own tests, not only its runtime code:** the same rule applies to anything a plugin's test suite reads
  off disk — a first attempt's run directory is no longer guaranteed to be `<layout.runs>/<task_id>/<task_id>.a1`;
  take it from the job record a test already has in hand (`supervisor.testing.jobs(layout, task_id)[-1]["spec"]`
  `["run_dir"]`), never by formatting the id. This is additive and compatible on the framework's own documented
  contract (G2 passes unchanged); G2 compares `Adapter`/`ProcessAdapter`/`Result`/`submit_command` as declared,
  not a downstream package's test bodies, so it neither flagged nor could flag a plugin test that still guesses
  the old id shape — that is this note's own job.

- **Plugin API: `ProcessAdapter.env()`'s default changes.** A
  process job's child no longer inherits the loop's own environment; the default is now the declared allow-list
  (`config/routing.yaml`'s `env.base`, or a built-in default for a project that predates this release) plus the
  lane's own `env.lanes.<name>.add`/`.secrets`. `env(spec)`'s signature is unchanged and a subclass that already
  overrides it is unaffected, but one that defined none — relying on the old default to see the loop's launching
  environment — now sees only the allow-list instead; declare an unusual name under `env.lanes.<name>` rather
  than reading it from the loop's own environment. The two in-repo HTTP-worker lanes under `packages/` that
  defined no `env()` now declare one explicitly: both take everything their worker needs from a request file,
  never from an inherited variable, so neither needed any addition. The job record gains `env_digest` (sorted
  declared names plus a hash of values, never a value itself).

- **Added: stable attempt identity for every job, so one attempt owns its own delivery, verification, review and
  diagnosis (C-3).** A job's `attempt`, `kind`, `seq`, `parent`, `cause` and `scope` are now derived by one
  allocator from a locked, monotonic counter the task document itself carries, never by counting job files, so a
  lost job record can no longer make the next dispatch reuse an id. The Overview's "now running" panel, the task
  page's Attempts table and the Control Center read these fields first, falling back to the old id-suffix count
  only for a job record nobody has migrated yet (labelled by its own job id, never a borrowed attempt number). A
  new `supervisor migrate attempts` subcommand (`--dry-run`, `--apply`, `--mapping`, `--compare`) derives, and then
  writes, this identity onto every job record a project already has; the loop refuses to dispatch on a store
  holding a record that is neither migration-stamped nor allocator-written, naming the file and the command that
  fixes it.

- **Fixed: a review round always started from zero, and a task's own `review_note` never reached one (R-15).** A
  second or later review round's packet now carries the previous round's findings (each with a stable `id`), the
  producer's own response to them and what changed since; `Task.review_note` now reaches the packet it was
  written for. A continuation's or a revision's handoff is now selected by the job's own dispatch kind, never by
  the newest file's mtime across every run directory or by a job's result-schema name, so a reviewer or a revision
  after a non-delivery schema (an assessment, a research report) is handed the producer's actual last notes
  instead of a stranger's run directory or none at all.

- **Fixed: one shared retry budget let an infrastructure failure spend what a content review needed (R-14).**
  A failure is now classified by its own cause and charged against a separate budget per cause, so repeated
  verifier-condition failures (a quoting mismatch, a bad cwd, an allow-list miss) no longer exhaust the budget a
  review round needs before the review itself has even run.

- **Fixed: the verifier's test environment and allow-list still depended on whatever this process happened to
  inherit (R-13, the remainder).** A declared command now runs under the same declared base allow-list a job's own
  process lane uses, with every `SUPERVISOR_*` name dropped by prefix instead of a fixed list of six; the
  interpreter, working directory and `PATH` a command actually runs under are now one pinned, named triple,
  recorded on `verification.json` and quoted in the review packet's own brief; the allow-list now matches a
  command and each of its own entries through the same normaliser.

- **Fixed: an idle turn re-rendered every projection, and nothing was ever retired from the job store (R-09 step
  2, R-22, R-23).** A markdown projection is now rewritten only when its own content actually changed; a job
  record moves to an on-disk archive once its task is terminal and old enough, read back through one resolver so
  nothing that reads a job by id needs to know whether it is still live; the event log now rotates instead of
  growing forever and being read in full before every tail or append.

- **Fixed: a directory named like a command file blocked the loop, and bytes that were not UTF-8 were dropped
  with no quarantine copy (F8, F9).** `commands.apply_all()` now rejects a directory before any read or unlink is
  attempted, reporting it once and leaving it in place; a command file's bytes are captured before a UTF-8 decode
  is attempted, so a decode failure still quarantines the file with its own bytes intact.

- **Fixed: a login failure on a diagnosis lane could raise past the loop's own turn, a refused launch still
  flipped a failed or blocked task's status, and an agent-written approval card carried no digest to bind to
  (F10, the PAUSE observation, F3).** `reroute()` now tolerates an unreadable task file the way its own
  neighbours already do, instead of raising past the turn; `launch()` now checks the one gate, the resource lease
  and an unreadable task file before it ever changes a task's status, so a refusal — PAUSE among the reasons — no
  longer moves a FAILED or BLOCKED task to IN_PROGRESS with nothing launched, and logs the refusal once per
  reason rather than once per turn it stays open. An agent-written question that is itself an approval target now
  shows the digest it binds to, so Approve refuses a stale delivery for it exactly as it already did for a
  loop-opened card.

- **Clarification, 2.6.1's own entry above:** "now has that job held, if it has not yet launched, or closed with
  whatever result did arrive, if it has" describes the delivery, verify and review kinds. A diagnosis-kind job
  record for an unreadable task file is always closed, never held — neither `launch()` nor `ingest()` ever holds
  that kind open waiting on one (F7).

**Migration:** `supervisor migrate` itself is unchanged. The new, separate `migrate attempts` subcommand backfills
the attempt-identity fields above onto a project's existing job records; it is not required for this release to
run (an un-migrated record is still read, by its own job id, through the fallback above), but the loop's own
start-up guard refuses to dispatch once any job record exists that is neither migration-stamped nor
allocator-written, so a project upgrading in place runs `migrate attempts --dry-run` then `--apply` (reviewed
first) in the same stopped window it upgrades in, before restarting the loop.

## 2.7.0 — 2026-11-15

- **Added: a one-field contract patch, so adding a dependency no longer means resending a task's whole contract.**
  `tasks.patch_task(layout, task_id, fields, actor)` changes named fields of one existing task directly —
  `add_dependency`/`remove_dependency` (one id or a list) edit `depends_on` against the task's own stored list —
  validated against the graph as it will actually read, current rules applied only to the one task touched.
  `supervisor/commands.py` adds the `task.patch` handler. A seed import also now validates the graph it will
  actually write (not every row the seed happens to carry) and `CONTRACT_FIELDS` gained `evidence`/`test_roots`,
  both newly exempt from a refresh's clear-on-omission alongside the existing `owned_paths`/`checks`, so a refresh
  entry that omits them no longer silently resets a task's evidence mode or test roots.

- **Added: a `checkpoint.retry` command, for a checkpoint that has spent its automatic attempts.**
  `checkpoint.pending()` now retries a transient `failed` checkpoint automatically, up to a bound, and a crash-
  interrupted `committing` record the same way; once that bound is spent, a new deduped owner issue names
  `checkpoint.retry` as the way forward. Acceptance (`task.approve`/`task.verify`/`task.review`) now calls
  `advance()` unconditionally, even on a replay, closing the window where a crash between the durable write and
  the transition stranded a task with nothing watching it; a new `reconcile_advance()` runs every turn as a
  safety net for the same window. A checkpoint record that reads `refused` (a digest mismatch) now keeps a task's
  delivered paths protected from a later state commit, where before any checkpoint record released them.

- **Added: a `supervisor issue resolve` CLI verb and an `/issues` Control Center page.** A task reaching COMPLETE
  through `advance()` now recovers (not silently closes) every open issue naming it, carrying the completing
  attempt and digest; an explicit resolve still moves a recovered issue to `resolved`. The new CLI verb and page
  both queue the same `issue.resolve` command the raw `supervisor cmd issue.resolve` already could, giving it a
  real entry point for the first time.

- **Fixed: a queued command's failure never reached the job or loop that queued it.** A command now carries
  `submitted_by` (a job's attempt id, or an interactive actor); a job's own result is held pending until every
  command it queued has resolved, failing the task and naming the command's own error on a failed one, with
  exactly one deduped owner issue for a job-submitted failure and none for an interactive one. The Control
  Center's action result now polls `/commands/{id}/status` until a queued command resolves, instead of showing
  "queued" forever.

- **Fixed: a free-text or DEFER answer could park a task with nothing watching it, and the idle alert named only
  three of seven non-terminal statuses.** The stall sweep itself, not a reopened inbox item, now carries the
  guarantee that a stopped task stays visibly watched after any answer that is not REQUEUE/CANCEL — whether or
  not a fresh item meant to show that can itself be opened against a full inbox. The idle alert now names every
  non-terminal, non-held task with its status and reason, never fires for an owner hold alone, and drops the
  ACCEPT/REJECT/MODIFY/REDO buttons that did nothing for it.

- **Fixed: Hold refused a failed task, and the task page offered actions the command would refuse.**
  `ALLOWED[FAILED]` gains `BLOCKED`, so the owner can hold a task right after it fails, before an automatic retry
  races whatever they are about to repair; a queued retry record stays parked while the hold is on and proceeds
  within the same budget once released. The task page now greys Hold, Cancel and Re-queue, with a reason, whenever
  the underlying command would refuse them.

- **Fixed: a failed deterministic job was always relaunched unchanged, and a contract change did not stop a
  running attempt.** A deterministic lane's FAILED result is now classified once, by its own real exit code or a
  declared `retry_on` list, and the stall sweep only retries a transient one — a plain deterministic exit goes to
  diagnosis instead, carrying the job's own output. A running attempt whose `job` or dependencies change
  underneath it is terminated and its task released to READY at once, instead of left to run on stale inputs or
  parked indefinitely once terminated; a zero exit with no `result.json` of its own is now captured as a failure,
  not misread as a lost process.

- **Fixed: the verifier refused a declared command the worker itself could run, leaked job-control environment
  variables into it, and left every verification's scratch directory behind.** `permitted()` now normalises both
  spellings of an allow-listed tool (`python -m ruff check` / `ruff check`) before matching, without widening what
  may run; a declared command's environment drops `SUPERVISOR_ATTEMPT`, `SUPERVISOR_RUN_DIR`, `SUPERVISOR_ROOT`
  and `SUPERVISOR_PROGRESS_FILE`, and each observation now names the interpreter, working directory and `PATH` it
  ran with; a passing verification's `--basetemp` scratch directory is removed, a failing one's is kept and named.

## 2.6.1 — 2026-11-15

- **Fixed: a streamed log or transcript line reached the browser unescaped, and the Control Center allowed inline
  script execution.** `supervisor/ui/sse.py`'s `_format()` now escapes every streamed line before framing it;
  htmx's `allowScriptTags` is disabled; every route serving `text/html` now carries a `Content-Security-Policy`
  with no `unsafe-inline`/`unsafe-eval` in `script-src`, and every inline event handler in `supervisor/ui/templates`
  moved to a delegated listener in `static/live.js`.

- **Fixed: one unreadable task file or malformed command file stopped the whole loop, including when the task
  already had a job dispatched or a result arriving for it.** `tasks.load_all()` skips a file that fails to parse
  (reported once, through a deduped owner inbox item) instead of raising past it; a task whose file turns
  unreadable while it already has a job record open now has that job held, if it has not yet launched, or closed
  with whatever result did arrive, if it has, instead of leaving the loop blocked a few turns later.
  `commands.apply_all()` rejects and quarantines a command file that is not a JSON object, or whose `kind` or
  `payload` is the wrong type, instead of raising on it, so a `loop.pause` queued behind a bad file still applies
  in the same turn. `/overview`, `/tasks` and `/roadmap` now show a broken task file as "(unreadable)" instead of
  500ing.

- **Fixed: a lost or unreadable job record could have its id reused, overwriting a finished job's record.** Job
  numbers are now allocated from a counter held on the task document itself (`job_seq`), not by counting job
  files; `jobs.open_records()`/`for_task()` are now read-only and never delete or rewrite a record that fails to
  parse, reporting it once instead. The task page now shows an unreadable job record as such.

- **Fixed: cancelling a task did not stop its jobs.** A cancelled task's queued job no longer launches on the next
  turn, and a running one is terminated at once (`jobs.retire()`); `gate.check()` now refuses any job kind for a
  task that has already reached a terminal status, and a result that arrives for an already-terminal task is
  closed without recording a delivery, verification, review or diagnosis.

- **Fixed: an approval could bind to a delivery newer than the one the page showed.** The task page's and the
  inbox's approval forms now carry the delivery digest they rendered; an approval posted with a stale digest is
  refused instead of silently binding to whatever delivery is current.

- **Performance: one idle loop turn parsed the whole task store and scanned the job directory many times over.**
  A turn now loads the task store and the open job list once each (a turn-scoped snapshot that still sees a write
  made earlier in the same turn), cutting one measured idle turn on a 350-task, 1,400-job project from 44.8s to
  about 11s; `supervisor/store.py` also parses with the C YAML loader when available.

- **Performance/Fixed: every Control Center page re-parsed the whole task store and job directory from scratch,
  and the page-wide refresh stalled while the Overview's 5-second poll was in flight.** Parsed task and job
  records are now cached across requests (invalidated by each file's own mtime/size); the Overview's own
  live-fragment poll no longer counts as "busy" for the rest of the page; the Agents page's "Recent" list is
  sorted by when a job finished rather than by file name; and a running job's transcript stream now replays what
  is already on disk instead of starting empty. A page reload triggered by a restart or a changed stylesheet is
  now held back while a field is dirty, so an owner typing is never silently reloaded out from under their own
  input.

- **Fixed: an automatic revision ignored a role's own configured adapter lane.** `dispatch_revision` resolved the
  adapter with no layout, so a role routed to a non-default lane had its revision silently fall back to the cost
  category's default one; a revision (and the role's own senior-model substitution) now resolves the lane the
  same way the first dispatch does, and every automatic revision, continuation and fallback redispatch now
  records a `reason` naming which lane and model it picked and why, shown on the task page's Attempts table.

- **Changed: three unused runtime dependencies dropped, two moved to the extras that actually need them.**
  `portalocker`, `python-ulid` and `sse-starlette` are no longer declared (nothing imports them); `jsonschema`
  moves to the `dev` extra and `pillow` to the `ui` extra, matching which code actually imports each;
  `packages/supervisor-plugin-llm-endpoint` now declares the `psutil` dependency its own server process already
  imports. A repository-wide re-check also removed one dead module (`supervisor/models/records.py`), a dozen
  unreferenced symbols/imports, two permanently-skipped test files, one broken helper script, and two unused
  pytest marker registrations; nothing in the public plugin API changed.

## 2.6.0 — 2026-11-11

- **Added: a machine-wide, re-entrant, project-held resource lease, `supervisor.leases`.** Two projects' own
  supervisor loops sharing one physical resource (two GPUs on one machine, each project running its own loop)
  previously had only a VRAM-floor preflight — a read, not a reservation, and no way to make a resident holder
  give anything back. A project opts in with `resources.<name>.lease` in its own `config/routing.yaml` (`path`,
  `label`, `stale_after_s`, `wait_s`, `hand_over_timeout_s`); absent that block every operation is a no-op that
  already has the resource, so this is a drop-in for every project that configures nothing. The lease is held per
  *project* (an id derived from its root, never a name the framework writes), not per process, so a job the loop
  launches and that job's own long-lived server can hold it re-entrantly; a hand-over window stops a busy project
  starving a quiet one. **Plugin API:** `resource_lease` (`supervisor.plugin.resource_lease(layout, name) ->
  ResourceLease`) and `ResourceLease` (`acquire`, `renew`, `release`, `release_requested`) are new, documented in
  `docs/PLUGIN_API.md` under "Resource leases".

- **Added: a way for a plugin to raise one idempotent owner inbox item for a condition that keeps holding.**
  `owned_item`, `owned_items`, `update_owned_item` and `close_owned_item` read, update and close items a plugin
  already has; none of them create one, so a plugin with no other inbox-owning job (the local model lane's
  deferral budget) had no way to tell the owner at all without importing the framework's internal
  `inbox` module directly, which G5's plugin check already refuses. **Plugin API:** `open_owned_item`
  (`supervisor.plugin.open_owned_item(layout, kind, dedup_key, *, subject, summary, for_role="owner", detail=None,
  allowed_responses=None, free_text=True, extra=None) -> dict | None`) is new, documented in `docs/PLUGIN_API.md`
  under "Inbox items": the first call for a given `dedup_key` creates the item, every later call with the same
  key returns it unchanged. When the owner's own role is already at its per-role cap this returns `None` instead
  of raising `InboxFull` - the dedup check and the cap check now happen together under `inbox.create`'s own
  lock - so a plugin reporting a condition that keeps holding can never have its own retry turned into a failed
  attempt by a backlog it did not cause (found in this same lane's F9 round: an unguarded call raised InboxFull
  out of `submit()`, which the loop turned into a failed attempt instead of a deferral).

- **Hardened before release: the lease protocol's own loop integration, caught during review before release.**
  The loop now renews a running `gpu` record's lease
  entry on every `reconcile()`, so a job that outlives `stale_after_s` does not go stale under another project
  still holding it; a loop that is only ever peek-refused still records its own release request against the
  holder, so a blocked loop's ask has a sender and the holder's watchdog can see it; and a release request older
  than `hand_over_timeout_s` is now treated as expired rather than read forever, so a waiter that gave up does
  not keep stopping the holder's server on every poll. All three were caught before this feature's first release
  - never shipped broken - by the chain of fixes this CHANGELOG entry now names.

- **The bundled `supervisor-plugin-llm-endpoint` package (new in this release) carries its own round-2 fixes**
  before its first tag: the VRAM floors gate a start rather than every request against a server already healthy
  (F3), its watchdog honours a refused lease acquire instead of starting anyway (F4), a hard-killed watchdog no
  longer leaks a resident server that nothing notices or stops (F5/F14), its worker fails loudly on a truncated
  or broken stream instead of reporting it COMPLETE (F6), its context-budget ratio is a conservative, overridable
  setting instead of a flat guess (F7), and a lane that defers for two continuous hours raises one idempotent
  owner inbox item instead of staying silent (F9, using the `open_owned_item` API above). Each finding has its
  own record, kept with the planning records of the project that commissioned the work, not here.

- **Hardened once more before release: the round-2 review's five remaining findings on the lease hand-over
  protocol and the bundled package.** The package's
  watchdog now finishes an in-flight request before it yields a release request, honouring one only once the
  worker's own activity file has sat quiet for a new `Settings` key, `hand_over_grace_s` (default 3.0 seconds),
  itself bounded by `hand_over_timeout_s` so a wedged generation still cannot hold the cards past the window
  (F18); a loop that restarts while its own GPU job still runs now re-takes that job's lease entry rather than
  losing visibility of a job the cards still belong to, logging a refused re-take rather than wedging the record
  (F19); the hand-over window itself now expires from a waiter's latest ask rather than its first, so a holder
  whose job outlives the window is not told nobody is waiting while a waiter is still asking, with the no-restart
  guarantee (F2) unchanged (F20); the bundled package's README now documents every `Settings` key, including
  `defer_budget_s` and `hand_over_grace_s`, and the check that enforces it runs in both directions (F21); and a
  failed Windows Job Object assignment is now logged with its own error code, with the doctor's healthy line
  saying plainly whether the running server is tied (F22, advisory). Each finding has its own record, kept with
  the planning records of the project that commissioned the work, not here.

## 2.5.1 — 2026-11-10

- **Changed: the Overview's task card and Phase & gates panel.** The task card is now the last metric card and
  counts the current phase's tasks only ("Phase N tasks completed"); it links to the task list filtered to that
  phase (`/tasks?phase=N`, new). Phase & gates lists every gate in phase order, passed ones included, instead of
  the first five from the current phase on. Its Eligible tasks list also shows tasks that open once the in-flight
  ones finish (every dependency still open is IN_PROGRESS, WAITING_FOR_REVIEW or WAITING_FOR_HUMAN), each marked
  with the tasks it waits on.

- **Fixed: the Overview's Current phase and task cards, and STATE.md, counted a CANCELLED task as unfinished.** The
  current phase was the lowest phase with any task not COMPLETE, so one cancelled leftover held a project in an
  earlier phase after its gate had passed. `tasks.current_phase()` now treats COMPLETE and CANCELLED both as closed
  (once every task is closed it is the last phase that had tasks), and STATE.md, the Overview and the chat state
  packet all use it. Task totals leave cancelled tasks out (`tasks.active()`); STATE.md's Tasks line says how many
  were cancelled.

- **Fixed: the Overview's metric cards only changed on a page reload.** They are now a partial
  (`partials/overview_metrics.html`) that the five-second `/overview/live` poll swaps out-of-band, like the
  Supervisor card.

- **Fixed: `boundary-review/SKILL.md` never named gate G6 for a plugin-package review.** Section 3's gate list and
  the closing "Checks it ends with" summary now both carry G6, matching `docs/BOUNDARY.md`'s own table (a
  `plugin-new`/`plugin-promote`/`plugin-release` review needs it); a reviewer following the skill as written would
  otherwise never re-run `supervisor doctor` in a disposable project using the package. Docs only; merged to `main`
  after `v2.5.0` was tagged (pull request #25), so it ships here instead.

- **Fixed: `framework-change/SKILL.md` told a contributor to add a CHANGELOG entry "under `## Unreleased`", a
  heading this file no longer carries once a release has stamped it closed.** Followed literally after such a
  stamp the instruction breaks `tests/test_changelog_stamp.py`; leaving the entry out instead breaks
  `tests/test_changelog_entries_2_5_0.py`. Step 5 now names the file's topmost heading instead, whatever release
  it names, tagged or not. Docs only; merged to `main` after this head was cut (pull request #26), so it ships
  here instead.

## 2.5.0 — 2026-11-10

- **Added: the contributor opening.** `CONTRIBUTING.md` states the framework's three layers and their one-way
  dependency ("project → plugin packages → framework"), rule 1 (the second user) and rule 3, the gate table by
  kind of change, the review order, and the owner's licence (Apache 2.0 with the Commons Clause, no CLA). The
  pull-request template (`.github/pull_request_template.md`) is a template of prose questions covering rule 1, the
  second user, API/migration/docs impact, a gates-run table and the plugin-package-home section. `.github/
  CODEOWNERS` keeps its `v2.4.0` line (`/packages/ @Riddis`) and extends to the rest of the plugin surface.

- **Added: the plugin catalog, `plugins-catalog/index.yaml`, and its validator, `tools/catalog_check.py`.** One
  `version: 1` file holding one `plugins:` list, sorted by identity, naming a plugin either as a package kept in
  this repository or as a foreign package by its own home URL, tag and wheel digest. `catalog_check.py` validates
  both home shapes and refuses eleven distinct ways an entry can be malformed, each naming the field it refused on;
  it reuses `tools/ci_package.py`'s own release reading (`releases()`, `oldest_in_range()`, `manifest()`) rather
  than parsing a version or a tag itself. The G1d word allowance for an in-repo package's own name is now scoped to
  each catalog entry's own `distribution:`, not the whole file (`supervisor/boundary.py`). CI's `suite` job now
  fetches tags (`fetch-depth: 0`) so the real index is actually checked, not vacuously. The `catalog-review` skill
  is the human half of a listing: a candidate needs both the validator's own exit 1 (or a clean pass) and the
  skill's own written refusal, because the two answer different questions. `plugins-catalog/README.md` describes
  both home shapes, and `CONTRIBUTING.md` now points a contributor at the listing procedure.

- **Added: the catalog's first listings.** `plugins-catalog/index.yaml` names the three packages already kept
  under this repository's own `packages/`, each hashed against the artifact it lists.

- **Added: reproducible package wheels, and the matrix's missing leg.** `tools/ci_package.py`'s package job now
  exports `SOURCE_DATE_EPOCH` (from `commit_epoch()`, path-scoped for the package and unscoped for the ref) and
  builds the package wheel twice, refusing on a digest mismatch — "two builds, one toolchain, one run, one digest",
  proven within a run and a toolchain, never across machines or days. The per-package matrix (`matrix()`) now also
  runs the newest framework release in its own supported range (`newest_in_range()`), deduplicated by
  `(package, framework)` so a package whose oldest-in-range release is already the newest gets no duplicate leg.

- **Added: one `all gates` job, replacing six churning `package …` required contexts, and a per-package `os`
  axis.** `.github/workflows/ci.yml` gains job `all_gates` (`name: all gates`, `needs: [packages, package],
  if: always()`), green exactly when `packages` and `package` both succeed, or `package` is skipped with a zero
  count — the one context branch protection now needs instead of a `packages (list)` context plus one `package …`
  context per matrix leg, which else churns on every matrix change. The package job's matrix also crosses a named
  `os` array against its existing legs (no `include:`, so it multiplies rather than merging), running every package
  leg on both `ubuntu-latest` and `windows-latest`.

- **Fixed: the `G5 reference plugin` job's own scratch package failed `commit_epoch()` because it was never
  committed.** The job scaffolds a disposable package purely to exercise `tools/ci_package.py run()`'s path; once
  that function started reading `SOURCE_DATE_EPOCH` from the package's own commit history (the entry above), the
  scaffolded, uncommitted package had none, and the job failed with "no commit found for SOURCE_DATE_EPOCH". The
  workflow now commits the scaffolded package, in the runner's own checkout only, before building it;
  `tools/ci_package.py` itself is unchanged.

- **Fixed: a rejected attempt's own undeclared writes stayed in the tree and were blamed on the next retry.**
  `supervisor/loop.py` now reverts that residue itself, at the moment an attempt is rejected, before the retry's
  own baseline is taken: each undeclared path is quarantined (moved or copied into the attempt's own run
  directory, nothing deleted) and restored from git only when git's content for it hashes to the snapshot's own
  recorded digest, otherwise left exactly as found and reported. A successful revert logs one `residue_reverted`
  event per path with both digests and the quarantine location and opens no owner item; a path that cannot be
  restored (too large, or one git cannot account for) opens one deduped owner item instead. `residue_reverted` is
  a new log event that other projects' own tooling may see. Attribution between two attempts running concurrently,
  and a human edit made outside Settings, are unchanged — this reverts the first attempt's own leftover, not a
  dispute between two writers.

- **Fixed: the stall sweep could reopen a task a manager had explicitly held.** `supervisor/loop.py`'s
  `sweep_stalled` now reads `task.held` as its own clause before it checks the stalled actor's name, so a
  non-owner hold on a task stays respected by the sweep exactly as it already is everywhere else a hold is read.

- **Fixed: a declared pytest command's own `--basetemp` could be split into a bogus positional, or silently
  ignored.** `supervisor/verify.py`'s `test_argv` now unquotes the part of an option token after its first `=`
  before splitting it, and `_isolate_pytest` always strips a `--basetemp=X` or `--basetemp X` an agent declared and
  appends its own, instead of sometimes honouring the agent's value.

- **Fixed: the delivery brief's Write-scope sentences rendered the literal placeholder `<project root>` instead of
  the task's own root.** `supervisor/packets.py` now renders `layout.root` in both sentences, so a worker reads the
  path verification actually checks against, not a placeholder that never resolves to one.

- **Fixed: `supervisor.boundary.check()`'s `terms` and `allowed` parameters shared one sentinel, so passing `terms=`
  alone silently dropped the package word allowances.** Each parameter now defaults off its own `...` sentinel,
  decided independently; a caller that passes one without the other now gets the same package allowances a caller
  passing neither gets.

- **Added: a version-stamp test.** `tests/test_version_stamp.py` pins `__version__` against `pyproject.toml`'s own
  `version` and against this file's topmost **version** heading (`## Unreleased` is skipped), so the three
  disagreeing — as they did at the `v2.4.0` tag, which this release's own branch-opening entry above restamps — is
  caught before a release, not after. It deliberately does not compare against the newest tag, since a release
  branch's `HEAD` is ahead of the newest tag by design.

- **Fixed: the `boundary-review` skill's own gate list never named G6.** `.claude/skills/boundary-review/SKILL.md`
  section 3 ("The gates, re-run") and its closing "Checks it ends with" list re-ran G1, G2, G3 and G5 but never
  G6, even though `docs/BOUNDARY.md`'s own gate table requires G6 (project compatibility) for a
  `plugin-new`/`plugin-promote`/`plugin-release` review. A reviewer following the skill as written for a plugin
  package would never re-run `supervisor doctor` in a disposable project using it. Docs only, no code or gate
  behaviour changed; found and contributed through the contributor opening above, maintainer-merged against a
  freshly re-run G1/G2/G3.

- **Fixed: `framework-change/SKILL.md` told a contributor to add a CHANGELOG entry "under `## Unreleased`",
  a heading this file no longer carries once a release has stamped it closed.** Followed literally after such a
  stamp, the instruction breaks `tests/test_changelog_stamp.py`; leaving the entry out instead breaks
  `tests/test_changelog_entries_2_5_0.py`. Step 5 now says the entry
  goes under the file's topmost heading, whatever release that names, tagged or not - not a literal string that
  is not always there.

## 2.4.0 — 2026-11-08

The tag `v2.4.0` was cut before this heading moved, so its own released tree still reads `## Unreleased` over
these six entries; the tag is not re-cut, and this heading is the whole remedy.

- **Task contract: `evidence` separates "what a reviewer judges" from "must a delivery report a command".**
  `Task.evidence: "auto" | "commands" | "review" = "auto"` and the new `task.requires_commands(model_lane)`
  replace the inferred rule (`bool(model_lane and task.tests)`) everywhere a caller decided whether a delivery
  needed command evidence. `auto` is the pre-2.4.0 rule, unchanged; `commands` requires one on any lane, even with
  an empty `tests`; `review` requires none (a command the worker reports anyway is still re-run and must pass). The
  delivery brief's Tests heading and Result contract block now name which case the task is.

- **Task contract: `test_roots` and `Check.cwd` let a declared command run outside the project.** A `tests` entry
  (or a contract `checks` entry) may carry `"cwd"`, naming one of the task's own `test_roots` (root-relative or
  absolute) or the project root; the verifier resolves it itself, picking that directory's own `.venv` interpreter
  when it has one, else the supervisor's own, and refuses a `cwd` outside the allowed roots (naming them in the
  failure) rather than silently falling back to the project root. Empty `test_roots` (the default) is today's
  behaviour exactly: the project root only, the supervisor's own interpreter.

- **Configuration: the three test-evidence limits are now `routing.yaml verification.*`.**
  `per_command_timeout_s` (default 300), `budget_s` (default 900) and `max_commands` (default 10) replace the
  `supervisor.verify` module constants as the tunable surface; the constants remain as the fallbacks. The tracked
  verify job (`verification_job.as_job: true`, still the default) honours the configured values and its own
  process timeout becomes `budget_s + 120`; the inline path (`as_job: false`) clamps the two time limits to the
  built-in 300/900 ceiling because it runs inside the loop, holding `state/.lock`.

- **Fixed: a run-directory artifact failed containment instead of being dropped.** `loop.ingest()` now drops any
  declared artifact under `runs/` the same way it already drops a volatile `state/` file or a rendered projection —
  logged `artifacts_dropped`, never a verification failure — so a worker that lists its own `HANDOFF.md` or
  evidence files (as the brief tells it to) is not punished for it. A **contract** artifact under `runs/`, or under
  `state/` outside `state/decisions/`, is now refused at `task import`/`task create` time (`tasks.artifact_
  problems`'s error criterion): no file there can ever satisfy a delivery.

- **Fixed: a refused test command's message named the configuration key but not the allowed list.** The
  observation is now `"command not in verification.allowed_test_commands; allowed: <list> (config/routing.yaml
  verification.allowed_test_commands)"`, and the delivery brief states the project's own list verbatim.
  `python -m ruff`, `python3 -m ruff` and `py -m ruff` join the default `verification.allowed_test_commands`
  alongside the bare `ruff` forms already there (an asymmetry with `pytest`'s own `python -m pytest` forms that
  was never a decision).

- **Fixed: an automatic revision could launch before the work it depends on finished.** `tasks.unmet_dependency()`
  is now the one predicate for "this task's dependencies are met", read by `gate.check()` (refuses a `delivery`
  launch — scheduled, a revision, or a capacity continuation — while a dependency is not COMPLETE, returning
  `"waiting on <id> (<status>)"`), by `loop._ensure_in_progress()` (leaves a FAILED/BLOCKED task's status alone
  while it is set, rather than flipping it to IN_PROGRESS ahead of a refusal that follows) and by `tasks.
  eligible()` (refactored onto it). The queued record stays PREPARED and retries itself every `reconcile()`, so
  the same attempt id launches the moment the dependency completes — no second revision spent.
  `escalation.dispatch_revision` also adds one note on the task at queue time naming the unmet dependency.

## 2.3.0 — 2026-11-07

- **Plugin API: the shared GPU probe takes an optional device, and a new resolver reads a project's own device
  policy.** `` `gpu` `` (`` `gpu.free_mb` ``, `` `gpu.used_mb` ``, `` `gpu.total_mb` ``, `` `gpu.available` ``)
  each gain one optional parameter, `index: int | None = None`: unset, the argv and the parse are byte-identical
  to before; given, `-i <index>` is inserted and that card's own row is read. The probe's contract is unchanged —
  it never raises, and an index that names no card reads as unknown (`None`), not another card and not a crash.
  A new name, `` `gpu_device` ``, is exported on `supervisor.plugin`: a pure function of the shared GPU resource
  policy (`resources(layout)["gpu"]`) and a plugin's own `device` setting, returning the resolved card's name,
  index and own floor, `None` when the setting is unset, and raising `PluginError` when the setting names
  nothing the policy's `devices` mapping holds. Every 2.0..2.2 caller of all five names is unaffected: an unset
  device is `None` throughout, and every probe call with no index behaves exactly as before.

- **Fixed: a diagnosis `defer` parked its task on prose that nothing acted on.** The manager (or architect) could
  describe, under `blocked_on`, a fix task that did not exist yet; `diagnosis.ingest` only wrote that on the task
  and left it BLOCKED, the stall sweep skipped it as "parked on purpose", and the loop went idle until the owner
  wrote the task into the seed, imported it, added the dependency and set the task READY by hand. The result
  contract now has two structured ways to say what releases a deferred task: `new_task`, a task contract (the
  fields of `supervisor task create`, no `job`; phase and priority default to the deferred task's), and
  `wait_for`, ids of existing unfinished tasks. The supervisor creates the new task through the `task create`
  checks (`tasks.check_new`, now shared with `tasks.create`) against the graph with the new dependency in place,
  refuses one whose contract warnings say it would wait forever (an unconfigured or inactive role, a check
  verification refuses, an unregistered lane), adds both to the task's `depends_on`, grants a fresh retry budget
  (once per diagnosis job, replay-safe) and sets the task READY; the scheduler runs it once they complete. Two such
  releases per task, then the owner decides. A defer that names nothing, or a refused proposal, now opens one
  owner decision item saying why, instead of parking silently. An owner Hold still declines it, as it declines a
  requeue. The stall sweep no longer exempts a task a diagnosis deferred, so a task parked by an older prose-only
  defer is escalated after the grace period like any other stall.

- **Fixed: a package's archive allowance did not read CRLF metadata.** `_archive_distribution` matched the wheel's
  `METADATA` and the sdist's `PKG-INFO` with `^Name:[ \t]*(\S+)[ \t]*$` under `re.MULTILINE`, which cannot match a
  CRLF-terminated line (`\r` is not `\S`, and `$` matches only before `\n`); a setuptools-backend wheel built on
  Windows writes that metadata through a text-mode handle, so the allowance read `None` for it and every word in
  the archive was a hit, though the same package's folder scanned clean. The declared `Name:` header is now read
  line by line (`splitlines()`, each line's trailing `\r` stripped), so a `\n`- or `\r\n`-terminated header parses
  alike. The same function also stopped discarding a wheel's metadata the moment more than one top-level
  `*.dist-info/METADATA` member matched: it now prefers the member whose directory stem normalises to the file
  name's distribution, and returns `None` only when none does.

## 2.2.0 — 2026-11-02

The fallback now covers a
role's own tasks, not only a review of another role's delivery, and a failed login counts as unavailable
instead of a failed attempt.

**Migration:** none.

- **Fixed: the review role's own release-review tasks waited for Codex however long it took, with no fallback.**
  `review.lane_for()` always re-derived the adapter from the role's own `roles.<role>.adapter`, so it could only
  ever answer "is this role's configured lane available" - not "is the lane this job actually resolved to
  (`job.adapter`, a `cost_lanes` override) available". It now takes an optional `primary` adapter to ask about
  instead. `scheduler.plan()` asks it for every delivery pick: a capacity deferral with a configured fallback
  runs the task on it, flagged `same_vendor` exactly as a fallback review already is, with the fallback's own
  model and effort (`Supervisor.dispatch_delivery()`); a role with none still just waits, token-free, as before.
- **Fixed: a lapsed login failed the task and spent a retry instead of handing off to the fallback.**
  `adapters/claude_cli.py` and `adapters/codex_cli.py` already told a real authentication failure apart from an
  answer that merely mentions a login (`AUTH_FAILURE_RE` matched only against diagnostics); that `FAILED
  login_required: ...` result still reached the ordinary retry/escalation path. `capacity.mark_login_failed()`
  now records it the way a CLI-reported usage limit already is (a synthetic window `capacity.require()` raises
  on), so every existing fallback caller treats a lapsed login exactly like exhausted capacity.
  `Supervisor._lane_login_failed()` hands the result off before it reaches the ordinary failure path: a review
  just closes and is redispatched by `pending()` next tick; a delivery (or diagnosis) with a fallback reroutes
  to it (`reroute()`, now taking optional job overrides and a `kind`; the lane, those overrides and the
  same-vendor flag are all written in the one record update that closes the refused attempt, and
  `_repair_reroutes()` replays them from it, so a crash before the successor lands can never launch the
  fallback lane with the role profile's own model, without the flag, or as a plain delivery attempt of a
  diagnosis); one with none waits on the same lane through the ordinary continuation path. Every branch alike raises one owner inbox question per engine
  per login window (`Supervisor._notify_login_required()`, deduped so a lapsed login that is never renewed
  does not stack a second item on every later failure) - the owner hears about the credential within one tick,
  not only once continuations run out. An adapter with no `engine` of its own (a plugin lane) is treated as "no
  fallback configured" rather than asked about through `lane_for()`, which would otherwise reroute it straight
  back to the lane that just refused it.
- **Fixed: a continuation of a fallen-back attempt (a usage limit, a time limit, a `PARTIAL` handoff, and the
  torn-write repair of each, plus a fallback review's own rebuild) reloaded the task fresh and lost the
  fallback's model, effort and `same_vendor` flag, landing on the fallback lane with the role profile's own
  model it cannot run.** `review.fallback_overrides(rec)` reads the fallback's resolved `model`/`effort` and
  `same_vendor` back off the record `dispatch_delivery()`/`review.dispatch()` already wrote - what the attempt
  actually ran with, not the current config - and `requeue()`'s delivery branch, `repair_continuations()`'s
  torn-write recovery of it, and `review.rebuild()` all merge it into the rebuilt task and the continuation's
  note, the same way `_reroute_rebuild()` already carries a reroute's own payload.
- **Fixed: a `fallback:` block without `flag: same_vendor` kept its model and effort on a review and a login
  reroute, but dropped them on a role-owned delivery - and on every continuation of either.**
  `dispatch_delivery()` now applies a non-empty override whenever the lane matches, flag or no flag, the same
  rule the other two callers already followed; `fallback_overrides()`'s predicate is "this record carries
  `same_vendor` at all" (present, `True` or `False`), not the flag's own truth value, so a flag-less fallback's
  continuation is told apart from an ordinary, non-fallback attempt - the one case the first fix left open.
- `supervisor.testing`: no new read helper. A real port of one
  plugin package's tests, read against the other two, found the gap list already empty; this release confirms
  it again and ships the two fixes above instead.

## 2.1.1 — 2026-11-02

**Migration:** none. The new record `state/runtime/own_writes.jsonl` is created on the first Settings edit;
an older framework ignores it.

- **Fixed: an owner's Settings edit during a delivery failed that delivery, and the retry reverted the edit.**
  Verification diffs the whole working tree from the attempt's dispatch to its delivery, so a Control Center
  Settings change to `config/routing.yaml` made while an agent ran was reported as the agent's "undeclared write
  outside owned paths". The retry was told so and put the old values back, which failed the same way. The
  supervisor now records each of its own writes to the tree (path, sha256 before and after) before making it
  (`verify.record_own_write`; `settings.update` is the writer today), and verification skips a change those
  recorded writes alone explain: a chain of them from the snapshot's content to the content now. An agent's own
  edit of the same file, before or after the owner's, or an agent putting the owner's values back, breaks the
  chain and still fails.
- **Fixed: the Capacity page showed Claude's `seven_day_overage_included` window by its raw key.** It is the
  window Claude reports once Fable runs, now labelled "Fable". Its gating is unchanged: a label other than
  "5-hour" or "7-day" takes no owner floor, so it holds dispatch only when exhausted, and the 7-day floor is not
  applied to it a second time.

## 2.1.0 — 2026-10-31

The continuation cap now
goes through the manager's diagnosis route instead of around it, and the first command that closes an issue
record. Round-1 review found four gaps before the tag — two CI jobs red
on the exact reviewed head, `issue.resolve` accepting a path outside `state/issues/`, a continuation grant that
recovery could bypass after a manager requeue, and the diagnosis `job_fix` interface this release no longer
carries — each closed by its own commit before round 2. Round-2 review
found three more gaps in those same fixes — a continuation grant
whose retirement a crash-and-replay could leave unfinished or redo, a capped attempt a crash could strand before
its own escalation was durable, and a manager-to-architect hand-off that lost its grant generation and reused an
already-spent architect answer — each closed by its own commit too; a fourth gap in
that round (a Windows command form that still let a diagnosis replace the program being run) was in the same
`job_fix` interface rounds 1 through 8 kept finding gaps in, and is moot now that the interface is gone. What
follows already describes the corrected shape after both rounds, not either round's gap. Since then
the `job_fix` interface named above is itself gone — see the "Removed" bullet below.

**Migration:** none added. `supervisor migrate` records the new version; nothing moves or renames. **Rollback**
to v2.0.0, in a maintenance window: drain, stop, check out `v2.0.0`, `supervisor migrate` (records 2.0.0 again),
`supervisor doctor`, start. An issue resolved under 2.1.0, or a continuation job record carrying its grant
generation (`continuation_grant`), is plain state either way; 2.0.0 reads it as an ordinary issue and job field
it already understood.

- **Changed: continuations exhausted routes through the manager's diagnosis, not straight to the owner.**
  `Supervisor.requeue()`'s `MAX_CONTINUATIONS` branch now calls `escalation.record_failure(..., retry=False)`
  instead of setting the task `BLOCKED` with an owner-decision note itself, so the diagnosis route's own budget
  (two requeues, then the owner) governs it like every other stopped retry chain.
- **Changed: a manager-granted continuation chain is explicit, its retirement is resumable, and a capped attempt
  stays recoverable until its escalation is durable.** A manager `requeue` tags every continuation attempt it
  dispatches with the grant generation it belongs to (`continuation_grant`) and retires every marker from an
  older generation, read fresh on each call rather than gated on whether that call happened to be the one that
  made the grant — so a crash between the grant's own durable write and its retirement loop, or partway through
  that loop, is finished by whichever later replay (a fresh `settle()`, a re-applied owner delivery-REQUEUE
  decision) reaches it next, never under-retiring an old marker or over-retiring a fresh one. `Supervisor.
  repair_continuations` enforces the same `MAX_CONTINUATIONS` cap `requeue()` does, so a torn write landing
  exactly at the cap boundary is repaired as a capped stop, not redispatched past it; both of `loop.py`'s cap
  branches (the ordinary cap and the recovery-cap) now leave a crash between marking the attempt handled and
  recording its escalation in a shape plain `reconcile()` finds and finishes on its own, instead of a terminal
  job record no recovery path ever revisits. That recovery finishes the cap event's own issue, status transition
  and routing individually and idempotently too, not only reaching `escalation.record_failure()` once: a crash
  between the issue write and the task's own BLOCKED transition, or between that transition and the manager
  dispatch that follows it, is also completed by the next plain `reconcile()` — read from the event's own durable
  record of what it has routed so far, never from the task's current status alone (round-3 review F6). A
  deliberate later cancellation is left untouched because CANCELLED is outside the statuses this recovery ever
  revisits; a deliberate later Hold is told apart by its own durable identity recorded on the task itself
  (`held`), not inferred from the event's outcome or the task's status, so `ingest()`'s ordinary manager requeue
  and the recovery guard above both decline to move a held task back to READY, and a Hold on a task the cap
  already moved to BLOCKED still leaves a durable history entry rather than a silent no-op (round-4 review F9).
  The decline is itself a recorded action, not the manager's proposed `requeue`: the job record's own
  `diag_action` is corrected to `"held"`, so it costs no `DIAGNOSIS_BUDGET` slot and is never matched by
  `already()` as the answer to a later identical escalation under the same grant — the owner's own release is
  followed by a fresh manager diagnosis again, not nothing until `sweep_stalled`'s grace period (round-5
  review F12).
  That identity is now read by every automatic path that can move a task, not only the manager's requeue and the
  recovery guard: `requeue()`'s own continuation dispatch and `launch()`'s `_ensure_in_progress` call never move
  a held task off BLOCKED, and the one launch gate (`gate.check`) refuses a `delivery` launch outright while the
  task is held, so a continuation already queued before or during a Hold stays `PREPARED` — retried every
  `reconcile()`, never started — until the owner releases it (round-5 review F11).
  Releasing a Hold is now a question of which actors may decide to, not a name-prefix guess at "the owner": any
  actor but the loop's own automatic writers (`loop`, `escalation`) clears `held` on a move off BLOCKED, so a
  manual release through the CLI (or any other actor that does not happen to start with "owner") no longer
  leaves the task READY with `held` still set for a later automatic requeue to decline against a Hold nobody
  holds (round-5 review F13).
  A manager-to-architect hand-off carries the originating diagnosis's
  own grant generation through `dispatch()`, so a fresh escalation after a spent grant reaches its own architect
  diagnosis instead of the already-answered record from the generation that granted it; and when `dispatch()`
  instead finds an architect job already durable for that SAME (signature, level, grant) — a replay of the hand-off
  itself, interrupted after the architect record was written but before the manager's own `ingest()` call
  returned, never a stale generation — it now returns that existing record rather than the same `None` an
  unavailable lane or a spent capacity floor returns, so the replay reuses the existing transition instead of
  creating a second architect job or reading its own dedup as the lane being unavailable (round-3 review F7).
  Together these close the race CI's two `G3 suite` jobs hit against the first candidate head (round-1 review R2,
  R4) and the five replay/recovery/routing gaps round-2 and round-3 review found in that same mechanism (F2, F3,
  F4, F7): the recorded `escalation -> READY` transition, a generation-scoped retirement boundary, and a
  generation- and dispatch-state-aware architect hand-off are what now make the grant replay-safe end to end, not
  only across the one crash point the first attempt covered.
- **Removed: the diagnosis `job_fix` interface.** A manager diagnosis cannot change a task's
  job in 2.1.0. Rounds 1 through 8 of review kept finding gaps in the bounded correction this interface once
  offered a process job's command (R1, F1, F5, F8, F10, F14-F17) — nine of the release's seventeen findings, for
  a case seen once whose cause phase 2 already removed. A process job whose own command is wrong now
  reaches the owner as a question naming the `task.set_job` change the task needs; `task.set_job`
  (`commands.apply_job`) stays the only writer of a job block. The removed commits, symbols and files are listed
  in that release's own scope-cut record, with the regression that proves a `job_fix` on a `requeue` now changes
  nothing.
- **Added: `issue.resolve`, the only command that closes an issue record.** Confined to a valid `I-<digits>` id
  whose resolved path is contained inside `state/issues/` and whose parsed record is actually shaped like an
  issue (a `severity` field, an `open`/`resolved` status) before any write — a malformed, traversal (`../tasks/T`)
  or absolute id, or a contained file that is not shaped like an issue, is refused with nothing written (round-1
  review R3). `ISSUES.md` gained **Resolved by** and **Resolving task** columns and shows the recorded
  `resolution` text once one is closed.

## 2.0.0 — 2026-10-29

Phase 5 of the boundary plan (docs/BOUNDARY.md), the framework part, and a rename. "Extension" is now "plugin"
everywhere, as a clean break the owner chose (2026-10-29): a major version, with `supervisor migrate` moving a
project to the new names. Around it, what the first plugin packages need before they are released and tested as
built wheels: plugin packages may live in this repository under `packages/` with their own CI and tags, their tests
get read helpers in `supervisor.testing`, the installed-package proof takes their config and python jobs, and a
project words scan covers any package and its wheel.

**Migration:** `supervisor migrate` renames `extensions:` to `plugins:` in project.yaml and config/routing.yaml,
moves `extensions/` to `plugins/` and rewrites the local manifests (the first entry below has the table). It stops,
with nothing written and a message saying what to do by hand, when a project has both the old and the new name
(keys, folders, or a package's two manifest file names), when a manifest holds the old names in a form it cannot
rename, or when project.yaml lists a plugin by the old folder's dotted name (`extensions.<name>`). It names, without editing them, the
project's Python that imports `supervisor.ext` or the old folder, and a local manifest whose `framework` range leaves
out 2.0.0: both are the project's to change before its plugins load. Then it records 2.0.0.

**Rollback** to v1.13.0, in a maintenance window: stop, restore the project from the window's snapshot (the folder
move and the key renames are not reversed by 1.13.0's migrate, which knows only the old names), check out
`v1.13.0`, `supervisor doctor`, start. A project that installed a plugin package needing 2.0.0 uninstalls it.

**Plugin API:** the deprecation release a major version normally follows was skipped by the owner's decision; the
reviewer checks each entry below.
- **Plugin API (breaking):** the module `supervisor.ext` is `supervisor.plugin`: every name moved with it.
  `ExtensionError` is `PluginError` (removed and added under the new name). `Layout.extensions` is
  `Layout.plugins` (removed and added). `Registry`, `agent_lane`, `config` and `log_event` raise `PluginError`;
  `config` reads `plugins.<identity>` (was `extensions.<identity>`).
- **Plugin API (editorial):** `AgentLane`, `job_spec`, `policy`, `resources` and `ui`: "extension" reads
  "plugin" in their sections, nothing else.
- `supervisor.testing` (not part of the contract, unstable) gains helpers, below, and `project(plugins=...)`
  replaces `extensions=`.

- **Changed (breaking): "extension" is now "plugin", everywhere, with no old names kept.** The owner's
  decision (2026-10-29): a clean break, released as a major version. What changes for a project, and what
  `supervisor migrate` does about it (refusing, before it writes anything, a project that has both the old
  and the new name):

  | Before | Now | Migrate |
  | --- | --- | --- |
  | `project.yaml` `extensions:` | `plugins:` | renames the key |
  | `config/routing.yaml` `extensions.<identity>` | `plugins.<identity>` | renames the key |
  | the project's folder `extensions/` | `plugins/` | moves it |
  | a local manifest's `[requires] extensions`, `section = "extensions.<identity>"` | `plugins` | rewrites them; names a manifest whose `framework` range leaves out 2.0.0 |
  | a package's `supervisor-extension.toml` (local packages) | `supervisor-plugin.toml` | renames it |
  | `from supervisor import ext`, `supervisor.ext.*` | `supervisor.plugin` | names the files; the code is the project's to change |
  | `ExtensionError` | `PluginError` | (code) |
  | `supervisor extension new / check / list` | `supervisor plugin ...` | — |
  | entry-point group `supervisor.extensions` | `supervisor.plugins` | an installed package needs a new release |
  | distributions `supervisor-ext-<name>`, modules `supervisor_ext_<name>` | `supervisor-plugin-<name>`, `supervisor_plugin_<name>` | (new packages) |
  | doctor checks `extensions`, `extension_manifests`, `extension_imports` | `plugins`, `plugin_manifests`, `plugin_imports` | — |
  | log event `extension_error` | `plugin_error` | old lines stay as written |
  | `testing.project(..., extensions=...)` | `plugins=` | — |

  The framework's own names follow: `docs/PLUGIN_API.md`, `docs/plugin_api.json` (G2 reads a release from before
  the rename under its old file names), `docs/PLUGIN_STANDARD.md`, `docs/FRAMEWORK_VS_PLUGIN.md`, the reference
  plugin in `examples/reference_plugin/`, the scaffold in `supervisor/plugin_template/`, the skills plugin-new,
  plugin-promote and plugin-release, `tools/ci_installed_plugin.py`, and the CI jobs "G2 plugin API" and "G5
  reference plugin" (branch protection names the new jobs). "Extensions" of a job's time limit (the owner's Extend)
  keep their name: that is another word.
- **Fixed: `supervisor skills update --dry-run` said "would installe"** for a skill it would install (the past
  tense cut by one letter). It says "would install" and "would update".
- **Fixed: a package's tag is never taken for a framework release.** Plugin packages kept in this repository tag
  their releases `<identity>-vX.Y.Z`; only `vX.Y.Z` is a framework release. `supervisor doctor` read any tag at the
  runtime checkout's HEAD as its release (a package released on the framework's merge commit could stand in for
  it, and a checkout at a package tag alone passed), G2 compared with the nearest `v[0-9]*` tag (a package `v2`
  tags `v2-v1.0.0`), and `tools/skills_history.py` read every `v*` tag (a package `vision` tags `vision-v1.0.0`).
  Each now takes the newest `vX.Y.Z` tag only. The pinned update check already did.
- **Fixed: `supervisor migrate`'s manifest rewrite reached text it never names.** Matching on text, not structure,
  let a legacy `extensions.<name>` command identifier kept on purpose (in `[provides]`/`[legacy_ids]`), or a
  syntax-looking string inside a `requires = {...}` inline table, be rewritten along with the key the migration
  actually renames. The rewrite now reads each table structurally — key by key for an inline table, by table span
  for a plain one — and refuses, before any write, if the result differs from `requires.extensions` →
  `requires.plugins` and `config.section`'s `extensions.` prefix anywhere else.
- **Fixed: `supervisor migrate`'s structural rewrite (the previous entry) stopped recognizing manifest forms it
  used to migrate.** The value-span comparison included the whitespace in front of a `,`/`}`, so ordinary inline
  formatting (a space before the comma, `section` listed last) left the value looking unquoted and the whole
  migration was refused; a quoted table header (`["config"]`), a quoted `section` key, and `config.section`
  written as a top-level dotted key were not located at all. Each was valid 1.13.0 TOML that migrated before the
  previous entry's fix. The value token is now read apart from its trailing whitespace, which is preserved
  unchanged, and the table-header, section-line and dotted-section locators recognize the quoted and dotted
  spellings as the same TOML fields. Both parsed-document safeguards are unchanged, and no global string
  replacement was reintroduced.
- **Fixed: a project's package-name allowance in the words scan was not contained to `packages/`.** `supervisor
  boundary --words` (and G1d) split every scanned path on its first `!` before checking the package allowance,
  though `!` is also a legal character in an ordinary folder name; a folder named `outside!packages/<distribution>/
  ...` then passed as if it were really inside `packages/<distribution>/`. The allowance decision now reads a
  member's real path; `!` is only ever a display separator for an archive member's label, never a scope boundary.
- **Fixed: `supervisor migrate` accepted a rewrite that produced invalid TOML.** A manifest's `[requires]` table
  holding both `extensions` and `plugins` is valid TOML; renaming `extensions` to `plugins` produced a table with
  two `plugins` keys, which does not parse — and the check meant to catch an unmigrated manifest read that parse
  error as "already renamed", so migrate announced the rename instead of refusing it. Any rewrite that turns
  parseable TOML unparseable is now refused before any write, naming the manifest.
- **Fixed: the words scan over a tar archive skipped a link member's name and target.** A symbolic- or hard-link
  member contributed nothing, though the archive still publishes its name and the path it points at. Both are now
  scanned, as the link member's own name and one line of content; nothing is followed or extracted.
- **Added: the project words scan for any repository: `supervisor boundary words <target>...`** (also
  `python -m supervisor.boundary --words <target>`). G1d's local word list over any folder (what git tracks or would
  add there, else every file) or built archive (a wheel with its `METADATA`, an sdist), file names included. An
  plugin package's folder and its wheel hold no project's information either; plugin-release runs it. Unlike
  G1d in the framework check, it fails (exit 2) without the local word list: a release check that did not run has
  not passed.
- **Added: `supervisor.testing` read helpers** for a plugin package's own tests, which may use only
  `supervisor.plugin` and `supervisor.testing`: `load`, `registered_lane`, `task`, `job`, `jobs`, `running_job` (an
  open job record planted as the loop leaves one), `settle`, `plan`, `inbox_item`, `make_inbox_item`, `answer` and
  `loop_lock`. They are what porting the first packages' tests needed (docs/PLUGIN_API.md, "Testing
  plugins"). The module stays unstable.
- **Added: `tools/ci_installed_plugin.py --config <file>`, `--python-job <name>` and `--workdir <folder>`.**
  The installed-package proof (G5 in CI) now serves a package whose config has a required field (`--config`
  writes the plugin's section) and a package without a lane (`--python-job` completes a task on a python job
  it registers). Its temporary project goes in a `g5-installed-*` folder under the current folder (or
  `--workdir`), never the system's temporary folder, removed after a pass and kept after a failure. CI's G5 job
  also completes the reference plugin's python job.
- **Added: plugin packages may live in this repository, under `packages/<distribution>/`**, each a
  distribution of its own (its `pyproject.toml`, version, CHANGELOG and tests) and released with its own tag
  `<identity>-vX.Y.Z`. The framework's wheel still holds `supervisor*` only. CI gains a job per package
  (`tools/ci_package.py`): the framework's wheel built from the oldest release in the package's `framework` range
  and from HEAD, the package's wheel, a fresh environment, the installed proof and the package's own suite with no
  source on the path. A generated package names its python job for that job in `[tool.supervisor.ci]`. The G5 job
  proves the path on a package scaffolded in the runner. docs/PLUGIN_STANDARD.md ("Where a package lives"),
  `packages/README.md` and the plugin skills describe both homes (here, or a repository of its own) and the
  release tag for each; `.github/CODEOWNERS` names the reviewer for `packages/`.
- **Added: a package's own name may be allowed in that package.** A package promoted from a project keeps its
  identity, which can be one of the project's words. The local word list's `[projects.<name>.packages]` table
  (`<distribution> = ["<word>"]`) allows those words inside `packages/<distribution>/` at the top of the git
  repository (scanned from the root or as that folder), and in that distribution's own wheel or sdist (its file name
  and its metadata's `Name:` both say so). Anywhere else, a lookalike path or archive included, they are still G1d
  hits. Each allowed word must be one of the project's terms.
- **Changed: G1d reads file names as well as contents.** A module or data file named after a project is project
  information too.

## 1.13.0 — 2026-10-29

Phase 4 of the boundary plan (docs/BOUNDARY.md): the skills. The project-side skills reach a project with
`supervisor init` and, from now on, `supervisor skills update`; the contributor skills live in the framework repo.
Each skill was followed by a fresh session on a throwaway project, and what those trials found is fixed below.

**Migration:** none added. `supervisor migrate` records the new version; its dry run on a project at 1.12.1 lists
only `project.yaml: framework_version 1.12.1 → 1.13.0`. After it, `supervisor skills status` shows the skills this
release ships, and `supervisor skills update` installs them (the project-upgrade skill).

**Rollback** to v1.12.1, in a maintenance window: stop, check out `v1.12.1`, run `supervisor migrate` (it records
1.12.1 again), restore the skills folder from the window's snapshot (1.12.1 has no `skills` command, and ignores
`.claude/supervisor-skills.json`), `supervisor doctor`, start. Nothing else 1.13.0 writes is new to 1.12.1: the
reload's `after_reload` field in the runtime record is ignored there, and the commits made while paused are
ordinary state commits.

**Extension API:** unchanged (G2 compared with v1.12.1).

- **Changed: commits go on while the loop is paused or draining.** In 1.12.1 only a running iteration checkpointed
  accepted work and committed the loop's records, so the records made while paused (an owner's command, the work
  `reconcile()` collected) waited for the first running iteration. PAUSE and DRAIN iterations now checkpoint and
  commit too, since a commit launches nothing. A drain that completes commits its last records at once, before the
  loop stops.
- **Added: `supervisor skills status` and `supervisor skills update`** (`supervisor/skills.py`). The framework's
  skills reach a project when `supervisor init` stamps the template. Until now a later release's newer skills never
  did.
  - `supervisor init` records the hash of each skill file it writes in `.claude/supervisor-skills.json`.
  - `skills status` reports each shipped skill as current, missing, outdated (unedited, but the template moved on),
    edited (changed in the project) or retired (no longer shipped).
  - `skills update` installs the missing ones and replaces the outdated ones. It never touches an edited copy, which
    it flags for a merge by hand, nor a retired one.
  - Hashes ignore line endings. A project from before 1.13.0 has no record yet: an identical copy counts as current,
    a copy an earlier release shipped counts as outdated (`supervisor/skills_history.json`, written from the release
    tags by `tools/skills_history.py`), and any other as edited.
  - `skills update` commits what it wrote and nothing else: no record under `state/`, no projection, and no file
    someone else staged. Its dry run says "would install" or "would update".
- **Fixed: `supervisor reload` keeps a paused loop paused.** The reload command replaced the decision with RELOAD,
  and the loop came back with RUN. A project left PAUSED for the owner, as every maintenance window leaves it, then
  started dispatching on a reload. The command now records the decision it replaced (`after_reload`), and the loop
  restores it, also when it starts on a RELOAD it never finished: PAUSE stays PAUSE, DRAIN stays DRAIN. A second
  reload requested before the first is done keeps the decision the first one saved.
- **Fixed: pytest checks in a fresh project.** Verification gives each pytest run its own
  `--basetemp=runs/pytest_tmp/<tag>`. Nothing created `runs/pytest_tmp/`, and pytest creates the basetemp but never a
  missing parent. So in a new project every task with a pytest check failed verification. The parent is created
  first now.
- **Added: `SUPERVISOR_RUN_DIR` for process jobs.** A `process` job must write `result.json` into its run folder,
  and it could find that folder only as the parent of `$SUPERVISOR_PROGRESS_FILE`. The adapter now names the folder
  itself. `docs/TASK_CONTRACT.md` says what the job writes, and how a python job's `fn` is registered.
- **Fixed: the template.**
  - Its `.gitignore` ignores `secrets/*` but keeps `secrets/README.md`, so that note reaches a new project's first
    commit.
  - `supervisor extension new`'s commented example lane is `<identity>_lane`, namespaced as G5 requires, instead of
    `my_lane`.
  - `docs/BOUNDARY.md` says what G1d scans: every file git tracks, or without git, every file but caches, `runs/`
    and `.git/`.
  - The extension package scaffold (`supervisor extension new --package`) ships a `.gitignore` for `build/`,
    `dist/`, `*.egg-info/` and caches, which a build or an editable install in the package's repository left
    untracked.
- **Fixed: G1d checks a new file before it is added.** It read only what git tracks, so a new file in uncommitted
  work was never checked, and a clean G1d prints nothing. It now also reads every untracked file git does not
  ignore.
- **Fixed: a new owned folder no longer fails the first delivery.** A task whose `owned_paths` named a folder that
  did not exist yet failed its first verification with "undeclared changes inside owned paths: <folder>", and spent a
  revision. The delivery manifest recorded the folder as missing before the job and as a directory after it, and
  that counted as a write. Only file changes count now. A file replaced by a folder still does.
- **Changed: `supervisor status` names the project and the lock's holder.** It first prints `project: <root>`, so a
  session working on a copy can confirm `SUPERVISOR_ROOT`. Then `lock: free`, or `lock: held by <owner>` for a loop
  holding `state/.lock`: a probe takes and releases the lock at once, and reads its owner sidecar when it cannot.
  Before, no command said whether a loop held the lock, and the file stays after the loop stops.
- **Added: contract warnings** (`tasks.contract_warnings`). `supervisor task import` (and its `--dry-run`),
  `supervisor task create` and `supervisor check` now warn when a contract asks for something the project cannot give:
  - an `owner_role` or `reviewer` that routing.yaml does not configure;
  - a role that is inactive;
  - a check command outside `verification.allowed_test_commands`;
  - a `job` whose adapter, or whose python `fn`, neither the framework nor an extension's manifest (`provides`)
    declares. No extension is set up for this: `task import --dry-run`, `supervisor check` and `supervisor
    supervisor` now read the project without setting its extensions up, so they write nothing, even when an
    extension fails (`doctor` and `extension list` still set them up, to report on them).

  `supervisor check` warns only about open tasks. These are warnings, not refusals, so an existing seed keeps
  importing. Until now, all four passed in silence, and the task then waited forever, failed at verification or
  failed when its job ran.
- **Added: the project-side skills, wave 1** (`supervisor/template/.claude/skills/`, delivered by `supervisor init`
  and `supervisor skills update`):
  - `maintenance-window`: drain, confirm nothing is open, snapshot, the change, migrate, doctor, the suite, start
    paused;
  - `rehearsal`: the change and its rollback on a copy, never with real lanes;
  - `project-upgrade`: a new release, from reading its CHANGELOG to `supervisor skills update`;
  - `project-restore`: rollback A, or B with the owner deciding on the work done since;
  - `runtime-diagnose`: read-only evidence, the failing layer, a supported recovery or a reproducible issue;
  - `task-author`: the contract fields that decide whether a task can work;
  - `stuck-task`: why one task stopped, and how it continues through owner commands;
  - `role-change`: card, routing and schemas in agreement.
- **Added: the contributor skills** (the framework repo's `.claude/skills/`):
  - `extension-new`: rule 1, the standard shape, G5;
  - `extension-promote`: one copy afterwards, identifiers kept, the project switched in the same change;
  - `extension-release`: test the built wheel against the oldest and newest framework in range, and identify the
    artifact;
  - `boundary-review`: the G7 questions and every gate re-run.

  `supervisor-setup` now looks for an existing package before writing an extension, holds each extension to G5,
  and leaves the shipped skills as they are. `catalog-review` waits for the catalog index (phase 6).

  Every skill was followed by a fresh session on a throwaway project, twice. What those trials found unclear,
  missing or wrong is fixed in the text: among others, the order of the task checks (`check` reads the store, so
  it runs after the import), who commits the seed and a role change, the retire order, an interpreter for a
  `process` job, the uninstall for a target folder, the code change prepared on a branch, the package searched for
  project information, a project with no agent role, and a safe way to get "the commit before" for a review.
  `docs/SETUP_INTERVIEW.md` allows two phases, and says who plans when no planning role is kept.
- **Tests:** `tests/test_skill_catalog.py` checks every planned skill: its place, its front matter, the checks it ends
  with, that every `supervisor` command it names exists, and that it holds no machine path or host.
- **Fixed (docs):** the runbooks show `supervisor cmd <kind> --payload '<json>'`, the form the CLI takes.

## 1.12.1 — 2026-10-28

Fixes only, found by running a live project on 1.12.0:
- the framework repository held project information;
- the supervisor never committed its own records;
- its state writers turned LF files into CRLF on Windows.

**Migration:** none added. `supervisor migrate` records the new version, and now commits what it rewrote (see below).
Its dry run on a project at 1.12.0 lists only `project.yaml: framework_version 1.12.0 → 1.12.1`.

**Rollback** to v1.12.0, in a maintenance window: stop, check out `v1.12.0`, run `supervisor migrate` (it records 1.12.0
again), `supervisor doctor`, start. Nothing 1.12.1 writes is new to 1.12.0. The state commits it made stay in the
project's history, and they are ordinary commits.

- **Fixed: no project information in the framework repository.** The framework repo never contains a project's files
  or information. It held none of a project's files, but some of one project's information:
  - `boundary.toml` listed its words, and the setup skill was designed to add every new project's words there;
  - docs examples, CHANGELOG lines, test fixtures and comments used its names, decision ids and record names;
  - the guard tests' forbidden-word lists were its vocabulary.

  The examples and fixtures now use invented names, and the sentences are reworded.
  - **Added: gate G1d** (`supervisor/boundary.py`). Every tracked text file is scanned for the words of each project,
    read from a local file outside every repository: `SUPERVISOR_PROJECT_TERMS`, else
    `~/.config/supervisor/project-terms.toml`, as `[projects.<name>] terms = [...]`. A hit is a violation, and so is a
    `[projects]` table in `boundary.toml`. Without the local file, as in CI, G1d says it did not run, and CI keeps G1a
    to G1c. The old word scan checked only `supervisor/` and never failed. It is gone, and so is the report's
    `evidence` field; `skipped` lists the rules that could not run.
  - The pre-commit hook runs G1d, and the framework-change and supervisor-setup skills say where the local list lives.
- **Fixed: the supervisor commits its own records** (`supervisor/state_commit.py`). A checkpoint commits exactly a
  completed task's accepted paths and its record. Nothing committed the rest the loop keeps in tracked files:
  - the other task records, the inbox, issues, gates, applied commands, the seed and the decision records;
  - the projections;
  - a checkpoint's own final record (`committed` and the hash, written after its commit);
  - what `supervisor migrate` rewrote.

  A live project collected over a hundred uncommitted changes that way, while `docs/ARCHITECTURE.md` said "the rest
  is committed by checkpoints".
  - A state commit names its paths (`git commit -- <paths>`), so the owner's edits elsewhere, staged or not, stay as
    they are.
  - It commits `state/` and the projections only when something under `state/` changed: a projection carries a render
    stamp, so projections alone would make a commit on every render.
  - The loop makes one right after a checkpoint, and otherwise at most every `checkpoint.state_interval_minutes` (15).
  - It never commits a path a task has delivered but not yet had accepted, nor anything under one (a task may
    deliver a directory). Each path is resolved as the delivery manifest resolves it, so `state/./decisions` or
    `state//decisions` covers `state/decisions/`. That task's checkpoint commits them. Nor does it commit a path someone else has staged. It
    commits only in a project that is its own repository's top level.
  - It builds each commit in a temporary index of its own, and sets the project's index for its paths only once the
    commit exists. A failed commit (a hook refusing it, say) leaves the project's index exactly as it was.
  - Limits: the loop owns the files under `state/`, so an edit someone makes inside one of them by hand is committed
    with the loop's. The staged-path check is made before the commit, so someone staging one of those paths at that
    very moment is not detected.
  - `supervisor migrate` commits the files it rewrote, as `migrate: framework <version>`. A config file that already
    had uncommitted changes is left for the owner, and the note says so.
  - `checkpoint.state_commits: false` (routing.yaml) turns all of this off.
- **Fixed: the state writers keep each file's line endings.** The store (`store.write_new`, `store.update`), the
  projections, decision records, conversations and the event log wrote with the platform's newline, so on Windows a
  rewrite turned an LF file into CRLF. A one-line change then showed in git as the whole file changed: in one
  project's task seed, 5222 lines showed as changed and 26 of them were real.
  - `store.write_text()` and `store.append_line()` keep a file's own line endings, and a new file gets LF.
  - A file that is CRLF now stays CRLF.
- **Extension API (editorial): `log_event`.** Its documented example actor now uses an invented extension name
  (the project information above). Nothing else in the API changed.

## 1.12.0 — 2026-10-28

Phase 3 of the boundary plan (docs/BOUNDARY.md): the extension standard (docs/EXTENSION_STANDARD.md).
- **Manifests:** every extension has a manifest, `supervisor-extension.toml`, read before anything it ships is
  imported.
- **Installed packages:** they are found through the entry point group `supervisor.extensions`.
- **Loading** is approved first (framework range, collisions, requirements), then all or nothing.
- **Configuration:** an extension owns `extensions.<identity>`, validated by its schema; the shared resource policy
  is `resources.gpu`.
- **Gate G5,** `supervisor extension check`, proves an extension conforms, and `extension new --package` scaffolds
  the standard package.

Also: the update check on a pinned framework checkout, carried from the unreleased 1.11.1. A minor release:
everything that works on 1.11.0 keeps working, with warnings (owner decision D1).

**Migration:** `supervisor migrate` moves configuration to its owners, keeping comments and every other line of
`config/routing.yaml` as written:
- `gpu` to `resources.gpu`;
- each configured extension's manifest's `config.legacy_sections` into `extensions.<identity>`.

Then the migrations extension manifests name run. Its dry run lists each move. Running it is not required: the old
sections are still read, with a DeprecationWarning and a doctor WARN. The update-check cache gains fields that 1.11.0
discards.

**Rollback** to v1.11.0, in a maintenance window: restore the snapshot of `config/`, `state/` and `project.yaml`
taken before `supervisor migrate`. v1.11.0 does not read `extensions.<identity>` or `resources.gpu`. Then check out
`v1.11.0`, run `supervisor migrate` (it records 1.11.0 again) and `supervisor doctor`, and start. Manifests are
ignored by 1.11.0. An extension that calls `registry.identity` does not load there. Once work has run on 1.12.0,
reconcile first (rollback B).

**Extension authors:**
- Add a manifest beside your module (`extensions/<name>.toml`) or in your package. It declares everything `setup()`
  registers, with the identifiers older than the namespace rule as `legacy_ids`.
- Name a pydantic schema for your section, and list the old top-level sections as `config.legacy_sections`.
- Run `supervisor extension check <name>`.

An extension without a manifest still loads in 1.12.x, with a doctor WARN; a later major release requires one.

**Review:** the G4 review covers `v1.11.0..` this release commit, including the carried pinned-checkout commits.
The independent review covered `v1.11.0..a212283` in two rounds, and every finding is fixed. Round 1, on
`f8b0e52`, closed the pinned-checkout findings R2-1 and R2-2 and found four issues in the extension standard. Round 2,
on `92caa7c`, closed two of them and found three gaps in the other two. Each is fixed below with regression tests.

- **Added: the extension manifest** (`supervisor/manifest.py`, `docs/EXTENSION_STANDARD.md`).
  `supervisor-extension.toml` declares an extension's identity, its version, the framework versions it supports,
  what it registers (`provides`, with `legacy_ids`), its configuration section and schema, what it requires, and
  its migrations.
  - It is read without importing anything the extension ships.
  - Parsing is strict, and every problem is reported at once.
  - The framework range is compared by version number.
  - The loader does not read manifests yet.
  - New dependency: `packaging` (version ranges, PEP 440), already present wherever pip is.
- **Added: discovery without import** (`supervisor/discovery.py`). Each name in `project.yaml: extensions` is found
  with its manifest, executing nothing the extension ships:
  - project-local, beside the module or inside the package folder;
  - installed, through the entry point group `supervisor.extensions` and the distribution's file list, or, for an
    editable install, beside the package `find_spec` locates.

  The same name from two sources is refused, and so is a manifest naming another identity. An extension without a
  manifest is found as legacy.
- **Changed: loading is all or nothing** (`supervisor/extensions.py`). `setup()` registers into a staging area, and
  the lanes, python jobs and command kinds reach the process-wide tables only in one commit after it returns.
  Nothing an extension registered remains, required or optional, when any of these happens:
  - `setup()` raises;
  - `setup()` registers something its manifest does not declare;
  - discovery refuses its manifest;
  - its import fails.

  The project's registry is put back exactly, and the module is dropped from `sys.modules`. Before, whatever
  `setup()` registered before failing stayed. The loader now finds each extension through discovery: the same name
  from two sources is refused, where a project-local file used to win silently. `registry.manifests` and
  `registry.unmanifested` list who has a manifest.
- **Added: approval before import.** From the manifests alone, before any extension module is imported, the loader
  refuses:
  - an extension whose framework range excludes the installed framework;
  - a manifest claiming a built-in identifier;
  - an identifier two manifests claim (both are refused);
  - a `requires.extensions` entry `project.yaml` does not list, or a cycle.

  Extensions load after the ones they require, and one whose requirement did not load is refused. Refusals are load
  failures: a required one blocks the loop.
- **Extension API: `Registry.identity`.** During `setup()`, `registry.identity` is the identity of the extension
  being set up: its manifest's `identity`, which discovery holds equal to the name `project.yaml` uses. An
  extension builds its namespaced identifiers from it. The `Registry` section of `docs/EXTENSION_API.md` gains
  the attribute; this is a compatible addition.
- **Extension API: `config` and `resources`, configuration ownership.** An extension whose manifest has a `config`
  table owns `extensions.<identity>` in `routing.yaml`, validated by its pydantic model before `setup()` runs.
  Invalid configuration is a load failure that leaves nothing registered. `config(layout, <identity>)` is the
  validated section, and `config(layout, <legacy section>)` a part of it. Until `supervisor migrate` moves
  them, values are read from the old top-level sections in `config.legacy_sections` (new manifest field),
  with a DeprecationWarning.

  `resources()` reads `resources.gpu`, else the old `gpu` (warned), and an extension with a manifest sees
  only what it declares in `requires.resources`. Extensions without a manifest see no change, and the
  signatures are unchanged.
- **Added: the configuration move and extension migrations** (`supervisor/migrations.py`, `supervisor/yaml_edit.py`).
  `supervisor migrate` moves routing.yaml's `gpu` to `resources.gpu`, and each configured extension's
  `config.legacy_sections` into `extensions.<identity>`: the section named like the identity at the top, any other
  nested under its own name. Both are driven by the manifests discovery reads, so no extension code runs.
  - `yaml_edit.move_sections` cuts each section's lines and re-indents them under the destination. Comments move
    with the lines, the one on the key line included, and every other line stays byte for byte, in the file's own
    line endings.
  - Where lines cannot be moved (a flow-style parent), a comment-keeping round trip is used instead.
  - Either way the result must read back as the same values moved, or nothing is written.

  Then the migrations each manifest names (`migrations = "<module>"`, exposing `MIGRATIONS`) run, importing only
  that module, never `setup()`. Rollback: the maintenance window's snapshot. v1.11.0 does not read the new places.
- **Changed: doctor and migrate do not depend on loading.** `supervisor migrate` no longer sets extensions up.
  `supervisor doctor` gains the check `extension_manifests` (G6), read from the manifests alone:
  - FAIL for a refused manifest or an excluded framework range;
  - WARN for an extension without a manifest, or for configuration not yet moved.

  An extension's doctor check must report a name its manifest declares in `provides.doctor_checks`.
- **Added: gate G5, `supervisor extension check <name>`** (`supervisor/extension_check.py`). It checks whether
  one extension conforms to the standard:
  - its manifest;
  - its framework range;
  - imports of `supervisor.ext` only;
  - no registration at import (in a fresh interpreter);
  - `setup()` registering exactly what `provides` declares, the same on a second run, against a staging registry
    never committed;
  - its configuration against the schema.

  It never runs the extension's tests.
- **Added: `supervisor extension new <name> --package`**, the standard extension package from
  `supervisor/extension_template/`. It holds `pyproject.toml` with the entry point, the package with its manifest
  and a pydantic config model, a generated conformance test, a behaviour test, a README and a CHANGELOG. It passes
  G5 and its own suite as generated.
- **Changed: `supervisor extension new <name>`** writes the manifest beside the module, and accepts only an identity
  the manifest accepts (lower case, digits, `_`).
- **Changed: the reference extension is a package** (`examples/reference_extension/`). It gains a manifest, a
  pydantic schema for `extensions.reference` and a `pyproject.toml` (entry point `reference`). Its projection is
  named `reference_notes`, so every identifier it registers is namespaced. It passes G5.
- **Added: CI job "G5 reference extension"** (`tools/ci_installed_extension.py`). In a fresh environment with the
  framework built rather than editable, it installs the reference extension as a wheel, with its source moved out
  of reach, and then as an editable install. Each time it shows that:
  - the extension is found through its entry point;
  - it loads, and passes `supervisor extension check`;
  - it completes a task on its lane.

  A package generated by `supervisor extension new --package` runs its complete suite. It is a required check from
  this release.
- **Fixed (review 1.12.0 R1): `supervisor migrate` follows approval.** Migrate used discovery alone, so an
  extension the loader refuses (an excluded framework range, a claimed identifier) still directed configuration moves
  and had its migration module imported. Loader and migrate now share one import-free approval,
  `extensions.approval()`. An extension requiring a refused one is refused too. A `setup()` failure is not a refusal:
  migrate never runs `setup()`.
- **Fixed (review 1.12.0 R2): an unfinished load is private.** The registry was published before its extensions were
  set up, so another thread could read a half-loaded project as loaded. It is now published when the load finishes,
  under a reentrant load lock that other threads wait on. `ext.config()` inside `setup()` reads the load in progress,
  and G5's staging registry is visible only to its own thread.
- **Fixed (review 1.12.0 R3): a refused extension's code does not run.** The loader skipped only its own import, so a
  sibling's `from . import <refused>`, the package initializer or a schema module still ran the refused module. An
  import-system guard now refuses those modules, from before the first import until `testing.reset()`.
- **Fixed (review 1.12.0 R4): G5 sets an extension up with its dependencies' context.** G5's staging registry knew
  only the extension checked, so a dependency's function called from `setup()` failed to read the dependency's
  configuration and resources. It now holds each declared dependency's manifest, schema and origin, transitively,
  and reports a refused dependency.
- **Fixed (review 1.12.0 round 2, R2-1): G5 runs no code of a refused extension.** G5 guarded only its own process,
  and started the fresh interpreter for `import_side_effects` before looking at the approval. It now reports a refused
  target as "not run: refused before import" without importing it, even when another project already imported it.
  The fresh interpreter takes the project's approval and guard before its first import.
- **Fixed (review 1.12.0 round 2, R2-2): a refusal belongs to its project.** The guard banned a refused installed
  module for the whole process, so a project whose own approval accepts that package could not load it after another
  project refused it. Imports made for a project (its load, G5, migrate) now follow that project's approval. Outside
  any project, a refused installed module stays closed unless a project in the process accepts it. Round 3 (R3-1):
  discovery's import-free spec lookup for an editable install passes the guard by, so a refusal elsewhere no longer
  hides the package's manifest from an accepting project.
- **Fixed (review 1.12.0 round 2, R2-3): a load that does not finish blocks.** A load interrupted by SystemExit or
  KeyboardInterrupt, or broken outside an extension's own handler, was published as complete. The interrupted
  extension is now rolled back, and the registry is published as blocking until the process restarts.
- **Fixed: an installed extension is imported by its entry point's module.** Discovery reports the module the entry
  point names (`supervisor_ext_notes` for identity `notes`), and the loader, G5 and the import-side-effect probe
  import that. Before, they imported the identity as a module name.
- **Fixed: the update check on a pinned checkout** (`supervisor/updates.py`). A live project runs a framework
  worktree detached at a release tag (docs/UPDATING.md, "Pinned checkouts"). The check treated detached `HEAD` as a
  branch named `HEAD` and compared it with `origin/HEAD`, which a worktree of a development clone does not have.
  Every launch printed "update check skipped: origin/HEAD unknown: fatal: ambiguous argument…", and nothing
  reported a newer release.
  - A detached checkout is now *pinned*. Both releases come from origin's own tag list (`git ls-remote --tags`,
    each tag peeled to its commit) and are compared by version number (v1.10.0 is above v1.9.0):
    - the release it runs is the newest one origin publishes at its commit;
    - the newer release is the newest one origin publishes.

    Other tag names are not releases, and neither is a tag that exists only locally, wherever it points. When
    origin publishes no release at the commit, the check says so and announces nothing. It fetches only the newer
    release's objects, writing no local ref, and says whether its changelog mentions a migration.
  - Without a fetch (the overview), the last result from origin is shown, with the time of that check. A failed
    refresh does not erase it: the overview adds "the latest refresh failed (<reason>)".
  - The launch check says nothing when the checkout is pinned at the newest release. It names a newer release and
    the maintenance-window steps, `git fetch origin tag vX.Y.Z` included, and never offers a pull.
  - The Control Center's overview shows "Framework release available" with no Update button.
  - `apply` (`supervisor update`, `/overview/update`) inspects the checkout itself. It refuses a detached checkout,
    and a status that no longer describes the checkout (another branch or commit), whatever status it is given, and
    changes nothing. A cached check is reused only while the checkout is still at the branch and commit it was taken
    of.
  - A detached checkout not at a release tag is reported plainly; `supervisor doctor` already fails it.
  - docs/UPDATING.md and the framework-change skill add `git fetch origin tag vX.Y.Z` before the checkout, since the
    check no longer creates the tag locally.

## 1.11.0 — 2026-10-27

Phase 2 of the boundary plan (docs/BOUNDARY.md): the public extension API `supervisor.ext`, gate G2 recording its
contract, the deprecation of internal imports in extensions, a reference extension with hook contract tests, and the
unstable `supervisor.testing`. Also: capacity floors that take effect (Settings offers the 7-day floor, a change
applies without a restart, a held job names its window and setting), and YAML writers that change only what they
edit. A minor release: everything added is new surface, and existing extensions keep working, with a doctor WARN for
each import of a framework internal.

**Migration:** none added; `supervisor migrate` records the new version and now changes only project.yaml's
`framework_version` line. Its dry run on a project at 1.10.1 lists only `project.yaml: framework_version 1.10.1 →
1.11.0`. No state or config shape change: `capacity.<engine>.weekly_gate_percent` already existed (Settings now edits
it), and `registry.config_sections()` declares sections routing.yaml already has.

**Rollback** to v1.10.1, in a maintenance window: drain, stop, check out `v1.10.1`, `supervisor migrate` (records
1.10.1 again), `supervisor doctor`, start. Nothing 1.11.0 writes is new to 1.10.1. An extension already moved to
`supervisor.ext` does not load on 1.10.1 (the package does not exist there), so roll its project change back with
the framework: the commit before the project's merge of its own change.

**Extension authors:** import `supervisor.ext` only (docs/EXTENSION_API.md; examples/reference_extension/ uses all
of it) and register everything in `setup()`. Imports of framework internals and module-level `register()` / `@job`
keep working in 1.11.x with a DeprecationWarning and a doctor WARN; a later major release refuses them. Write tests
against `supervisor.testing`, which promises nothing.

- **Gate G2: the extension API contract** (`supervisor/api_contract.py`). `python -m supervisor.api_contract record`
  writes `docs/extension_api.json` from `supervisor.ext.__all__`: every public name with its kind and signature
  (parameter names, kinds, defaults and annotations; for a class its constructor, public bases, methods, properties
  and fields). `python -m supervisor.api_contract check` fails when that file does not describe the code, when a
  public name has no section of its own in `docs/EXTENSION_API.md`, and when the difference from the last release
  tag's contract breaks the version rule. Both halves are compared with the tag's (`git show <last v* tag>:...`):
  the signatures, where a removal or a change that breaks a caller (a removed or renamed parameter, a new required
  one, a lost default, a moved positional, a positional-only name `**kwargs` used to collect, a keyword-only
  parameter moved where an old positional argument lands) needs a major version
  and an addition or a compatible change at least a minor version with an "Extension API" entry naming it; and each
  name's documented section, where a change must be named in an "Extension API" entry marked `(editorial)` (any
  version), `(breaking)` (major) or neither (compatible: at least minor), since no program can prove prose
  compatible. A shallow clone fails instead of passing unchecked. CI runs it as the job `G2 extension API`, with the
  full history; 1.11.0 records the first contract, so the comparison starts with the release after it.
- **Extension API:** the package `supervisor.ext`, documented in `docs/EXTENSION_API.md`; its `__all__` is the
  contract. Re-exported unchanged, with tests through `supervisor.ext` for the behaviour extensions rely on: `Layout`
  (paths from the project root), the file helpers `atomic_write_text`, `atomic_json`, `read_json` and `contained`
  (atomic replace that waits out a reader on Windows; a path outside the root is not contained), the lane classes
  `Adapter`, `ProcessAdapter` and `Result`, `CapacityDeferred` (a deferral costs no attempt), the doctor's `Check`,
  the GPU probe `gpu` (never raises) and `now_iso`. `Layout`'s paths and `CapacityDeferred.reset_epoch` are now
  declared on their classes, so the contract records them; nothing else about them changes.
- **Extension API:** `Registry`, the hooks `setup(registry)` receives, as a documented `typing.Protocol`; the
  loader's registry keeps exactly its signatures (tested), so G2 now covers the hook signatures too.
- **Extension API: the config facade.** `registry.config_sections(*names)` in `setup()` declares the
  `config/routing.yaml` sections an extension reads; `config(layout, section)` returns one of them and
  `resources(layout)` the shared resource policy (`{"gpu": ...}`, routing.yaml's `gpu`), both as copies parsed for
  the call. `config()` refuses a caller that is not an extension's code and a section the calling extension did not
  declare; `config_sections()` refuses a framework section (the template routing.yaml's keys, `gpu`, `resources`,
  `extensions`) and one another extension declared. `ExtensionError` is exported for both refusals. This replaces
  reading routing.yaml through the claude_cli adapter's `routing()`; phase 3 keeps these signatures and moves the
  values to `extensions.<identity>` and `resources.gpu`. No config shape change.
- **Extension API: purpose-named operations** for what extensions reached private helpers for, each acting for the
  calling extension and tested for the behaviour that must survive:
  - inbox items of a kind the extension claimed: `owned_items`, `owned_item`, `update_owned_item` (read-modify-write
    under `state/.inbox.lock`, so concurrent updates from two processes both land; it cannot change the item's id,
    kind, status or answer) and `close_owned_item` (idempotent by command id); another extension's item is refused
    (`InboxError`, exported);
  - `submit_command(layout, kind, payload, actor, command_id=None)`: an owner command, applied now or queued for
    the loop; with a `command_id`, a resubmission is applied once and reported as `"replayed"`
    (`commands.submit` and `submit_or_apply` take the optional `command_id`);
  - `log_event(layout, event, actor=None, **fields)`: the framework's log path, the actor prefixed with the
    extension's name (`<extension>:<actor>`);
  - `policy`: `merge_floor` (the framework's merge rule for an extension's floor: lists unioned, a wrong-kinded
    entry dropped and reported), `load` and `section` as copies, `config_problems`, `secret_scan_problems`,
    `PolicyViolation`;
  - `ui`, loaded on first use: `require_auth`, `require_csrf`, `render`, `act`, `flash`, `thumbnail`, `is_image`;
  - `agent_lane(layout, name) -> AgentLane`: a read-only handle on an agent lane (owner decision 2026-10-27,
    option B) with `executable`, `model` and `environment()`, the lane's scrubbed environment; no credential that
    `process.scrub_env()` strips reaches a child launched with it. The two agent CLI lanes serve it through a new
    internal `agent_handle(layout)` method; `codex_env()` takes an optional layout.
- **Extension API:** `job_spec(task)`, the copy of a task's `job:` block a lane's `prepare()` reads (the framework's
  own helper; project lanes kept copies of it).
- **Registration only in `setup()`.** `registry.adapter()` and `registry.python_job()` are how an extension adds a
  lane or a python job, and importing an extension module should change nothing. Both now refuse a name another lane
  or job already has, built in or another extension's (before, an extension could silently replace the `process` or
  `python` lane, or another extension's); registering the same object again is still harmless, so an extension that
  also registers at import keeps working. The registry lists what each extension registered (`adapters`,
  `python_jobs`), and `extensions.import_side_effects(layout, name)` imports a module in a fresh interpreter and
  names every lane, python job and command kind the import itself registered. Module-level `register()` and `@job`
  keep working and are deprecated (the loader warns, next entry). `supervisor extension new` writes a module
  that imports `supervisor.ext`. A name stays the registering extension's until the loader is reset, so the same
  extension may register it again after a reload; an extension is its source file, so one file configured under two names
  (a project's own tests import `extensions.<name>`, the loader `<name>`) is one extension. Tests:
  `extensions.reset()` keeps registered lanes and python jobs, as before (a project's suite looks them up after a reset); `supervisor.testing.reset()` forgets them too.
- **Internal imports in extensions are deprecated (gate G6).** After loading, the loader reads the source (AST) of
  every module in the project's `extensions/` folder, helpers included, and of installed extension modules, for
  imports from `supervisor` other than `supervisor.ext` and `supervisor.testing`. Each one gets a `DeprecationWarning`
  at its own file and line (once per process) and is listed by the new doctor check `extension_imports` as a WARN;
  the extension still loads and works. A later major release refuses them. Owners: expect this WARN for extensions
  not yet moved to `supervisor.ext`; it fails nothing.
- **Doctor has a WARN level.** `Check` gains `warn: bool = False` (**Extension API**: `Check.warn`): `ok=True,
  warn=True` prints `WARN` in `supervisor doctor` and the Control Center and does not change doctor's exit code.
- **The reference extension** (`examples/reference_extension/reference/`): every registry hook and every
  `supervisor.ext` operation, used through `supervisor.ext` only. `tests/test_hook_contracts.py` copies it into a
  temporary project, loads it through the real loader and checks each hook's contract (its lane completes a task and
  defers without spending an attempt, its python job runs, its check, panel, screen, projection, CLI group, commands,
  inbox kind, page, templates and static files work as documented); importing any of its modules registers nothing;
  a hook added to `ext.Registry` without a contract check fails the suite.
- **`supervisor.testing`, explicitly unstable,** for extensions' behaviour tests: `project`, `add_extensions`,
  `make_task`, an in-process `FakeLane` and `lane()`, the loop driver `drive`, `ui_client` (imported on use),
  `import_side_effects`, `reset`. Promoted from the framework's test fixtures, which now use it; no compatibility
  promise, not recorded by G2.
- **Settings offers both capacity floors.** Each engine has a 5-hour reserve (`capacity.<engine>.reserve_percent`)
  and a 7-day floor (`capacity.<engine>.weekly_gate_percent`); Settings offered only the first, so a 7-day window
  at its floor held dispatch while the floor the owner could see was far lower. Both are editable now (0-100), and
  the page labels each field by its window ("Claude: 7-day floor (% remaining)").
- **Fixed: a capacity floor changed in Settings applies without a restart.** `capacity.configure()` read
  `config/routing.yaml` once per process, so a floor the owner lowered in Settings (or by hand) reached a running
  supervisor only after a restart, and jobs kept waiting. The floors are now read again whenever routing.yaml
  changes (its modification time and size), and a Settings save reconfigures the running process directly.
- **A capacity hold says what holds it.** The deferral read "claude capacity reserve reached", naming neither the
  window nor the setting. It now names each window that holds dispatch, its remaining share, the floor and the
  routing.yaml key that sets it, and when it resets ("claude capacity held: 7-day window at 18% remaining, at or
  below its floor 20% (routing.yaml capacity.claude.weekly_gate_percent); resets 2026-10-29 19:00 UTC"). The
  Overview's "Dispatch held" tag names the floor and the setting too. A stale reading still gates, as before: a
  7-day window's remaining share only falls until it resets, so an old reading never overstates what is left.
- **Fixed: a Settings save no longer rewrites routing.yaml.** `settings.update` dumped the whole file through ruamel:
  every line ending rewritten in place (non-atomically) and long lines reflowed at 80 columns (a long
  `claude.bash_allow`). It now replaces only the edited value's token, located by the YAML parser, and replaces the
  file atomically in its own line-ending style (`store.rewrite_text`); a setting the file does not have yet is
  added through a round trip that keeps long lines whole, `null` as `null` and lists indented as the file indents
  them (new internal module `supervisor/yaml_edit.py`).
- **Fixed: `supervisor migrate` no longer reformats project.yaml.** `project.write()`, which every migrate with a
  version change calls, dumped the whole file through ruamel: a long `description` reflowed at 80 columns, `null`
  written as an empty value, list items moved to the parent's indentation. It now goes through the same writer as
  Settings: a version update changes only the version's token, and a structural change (`supervisor extension new`
  appending to `extensions:`) keeps long lines, `null`, flow-style items, blank lines and indentation. Files an
  earlier migrate already reformatted stay as they are; nothing rewrites them back.
- **Both writers verify what they write.** A result is kept only when it reads back as the requested document,
  types included. An anchor edited under one of its keys, for example, cannot change the other key. A string the
  framework's YAML 1.1 reader would take as another type (`on`, `no`, `~`, `1_000`) is written quoted. When no
  rewrite reads back as the requested document, the write is refused and the file stays as it was:
  `yaml_edit.EditRefused`, which Settings reports as a settings error.

## 1.10.1 — 2026-10-25

Fixes only: a migration that rewrote current approval items on every run, a human job failing on `APPROVE`, an
interrupted migrate able to empty a file, and a racy test.

**Migration:** none added. `supervisor migrate` records the new version and, unlike 1.10.0, leaves approval items
the loop opened alone. Its dry run on a project at 1.10.0 lists only `project.yaml: framework_version 1.10.0 →
1.10.1` (plus any pre-1.0.0 response it would still map). **Rollback** to v1.10.0, in a maintenance window: drain,
stop, check out `v1.10.0`, `supervisor migrate` (records 1.10.0 again, and rewrites `APPROVE` in approval items as
1.10.0 always did), `supervisor doctor`, start; nothing 1.10.1 writes is new to 1.10.0.

- **Fixed: `supervisor migrate` no longer rewrites the approvals the framework opens.** The 1.1.1 migration
  (`migrations._approval_responses`) mapped `APPROVE` → `ACCEPT` in every inbox item's `allowed_responses`, but
  `APPROVE` is the current spelling there: the loop writes `inbox.APPROVAL_RESPONSES` (`APPROVE`, `REJECT`, `MODIFY`)
  into every approval item it opens. So every `supervisor migrate` rewrote, and re-dumped, each approval item opened
  since the last run, answered ones included. The migration now maps only the pre-1.0.0 `MORE_LIKE` and `REGENERATE`
  there; `APPROVE` → `ACCEPT` in a recorded approval response (`ApprovalResponse` has no `APPROVE`) is unchanged.
  Items an earlier run already rewrote are left as they are: their buttons read `ACCEPT`, which answers an approval
  the same way (`inbox.APPROVAL_ALIASES`), and answered items are history. No state or config shape change.
- **Fixed: a human job that offers `APPROVE` completes on it.** A `human` job may offer the approval list
  (`job.allowed_responses: [APPROVE, REJECT, MODIFY]`). Its inbox item belongs to the attempt, so the approval aliases
  never applied, and the adapter completed only on `ACCEPT` or free text: answering `APPROVE` failed the job. 1.10.0's
  migrate hid this by turning such a list into `ACCEPT`; with that rewrite gone the adapter now reads `APPROVE` as
  `ACCEPT` itself (`adapters/human.py`). Other custom words keep their meaning: anything but `ACCEPT`, `APPROVE` or
  free text still fails the job, with the answer as the note.
- **Fixed: an interrupted `supervisor migrate` can no longer empty a file.** `store.rewrite_text`, which migrations and
  `project.write` use (the `framework_version` update, `supervisor extension new`), truncated the file and then wrote
  it, so a process stopped in between left an empty file. A rerun then read it as an empty document and had nothing
  to migrate, so the content was lost (since 1.8.4). It now writes a temporary file and replaces the original
  atomically, like every store write, keeping the file's LF or CRLF; an interruption leaves the old file whole, and
  the rerun finishes the job. The rewritten file keeps what the old one had, as the in-place write did: its owner,
  group and permissions (POSIX mode bits and, on Linux, POSIX ACLs and every other extended attribute, so a
  directory's default ACL cannot add a grant the old file did not have; on Windows the DACL, including protection
  from inheritance; other POSIX systems keep owner, group and mode bits only), and its links
  (a symlink's target is rewritten and the link stays). The temporary file is private from its creation (POSIX mode
  0600; on Windows a DACL granting only its owner, set in the call that creates it), so the new content is never
  open to other accounts before the old file's access is applied, nor in a temporary file a killed process leaves
  behind. When that cannot be kept — a file owned by another account,
  a group the writer is not in, a file with several hard links, a file the account may write but not delete (the
  in-place write of 1.10.0 could rewrite that one; a replace cannot) — the file is not rewritten: `supervisor migrate`
  stops with an error naming it, the file is left exactly as it was, and a rerun after fixing it finishes the job.
  The temporary copy is removed; on Windows an old DACL that denies even its owner the right to change it (an OWNER
  RIGHTS entry) can prevent that, and the error then names the copy left behind, which has the old file's access.
  Extension authors: `atomic_write_text` (`_vendor/contract.py`) takes two optional arguments, `newline` (as
  `open()`'s) and `keep` (keep the existing file's access and links, or raise the new `CannotKeep`); both default to
  the old behaviour.

- **Tests: the diagnosis launch test no longer races its fake agent.**
  `test_a_diagnosis_launch_does_not_flip_the_blocked_task_to_in_progress` asserted that a diagnosis job was still in
  flight right after launch, but the fake manager could answer, and the same loop iteration ingest its diagnosis,
  before the assertion ran (reproducible on 1.9.0 and 1.10.0 by holding `submit()` until the fake exits). The fake
  (`tests/fixtures/fake_diagnosis.py`) now waits for a release file when `FAKE_DIAGNOSIS_HOLD` is set; the test checks
  the launch state while it is held, then releases it and waits for the job to finish. The same race, and the same
  hold, in `test_exhausted_retries_dispatch_one_manager_diagnosis_not_an_owner_item`, whose fake manager could requeue
  the task before it was checked as stopped. Test-only: no framework code changes.

## 1.10.0 — 2026-10-25

Approval evidence, one log line per owner action, progress reports from long jobs, a `claude_api` lane that reroutes
work when the prepaid credit is spent, and two status/render fixes first prepared as 1.9.1. A feature release ahead
of phase 2 of the boundary plan, so the public extension API and gate G2 move to 1.11.0 and extension packages (G5)
to 1.12.0 (`docs/BOUNDARY.md`, the framework skills). No extension hook added or changed; extensions need no change
(the `Adapter` base class gains two optional methods with defaults, below).

**Migration:** none; `supervisor migrate` only records the new version. No state or config shape change needs one: a
job record gains the optional `progress_stage`, `deferred_lane`, and `rerouted_to` / `rerouted_from` on a reroute; a
task's review record gains the optional `report_sha256`; log lines written by a command gain `command`;
`routing.yaml` gains the optional `claude_api.exhausted_recheck_hours`; `state/runtime/claude_api_credit.json`
exists only after a credit refusal; renders take the new lock file `state/.render.lock` (covered by the template's
`state/.*.lock` ignore rule).

**Rollback** to v1.9.0, in a maintenance window: (1) with 1.10.0 still checked out, drain (`supervisor drain`) until
no job is running — every iteration 1.10.0 re-queues a reroute a crash interrupted, which v1.9.0 cannot do; (2)
`supervisor doctor` must show `jobs` OK (no task's newest record is an un-requeued `REROUTED`); (3) stop, check out
`v1.9.0`, `supervisor migrate` (records `framework_version` 1.9.0 again), `supervisor doctor`, start. What 1.10.0
wrote stays readable by 1.9.0: the extra job-record and review-record fields are ignored, a closed `REROUTED` record
is a finished attempt, a successor it queued is an ordinary PREPARED record, and a record waiting on a spent lane
waits for its time. Or restore the snapshot taken before the upgrade.

- **An approval shows what it approves.** A delivery approval in the inbox used to show a one-paragraph summary and
  the artifact patterns, so the owner approved without seeing the result. The card now renders, from the task record
  at view time (so items already open show it too): every file frozen in the digest (text in place, images as
  thumbnails, each openable by index at `/tasks/<id>/files/<n>`, never by a browser-supplied path), the verification,
  and each live review's verdict, summary and findings. A declared artifact the digest does not cover is named in a
  warning, since a later change to it would not invalidate the approval. An approval whose digest is no longer the
  task's current one says so and shows no files. What is shown is what was frozen: the delivered paths must still hash
  to the digest and each file's bytes are checked against their manifest entry before they are shown, thumbnailed or
  served (`/tasks/<id>/files/<n>?digest=`); otherwise the card says the files changed and shows none. An approval's
  own `evidence` list never reads files: references outside the delivery are listed by name only. A review's summary
  and findings come from the review job's own structured result — the object its verdict was read from, frozen when
  the review is ingested (`review_report.json` in the run dir, hashed from the bytes written;
  `ReviewRecord.report_sha256`); a `supervisor task review` report is hashed when the command is submitted, and a
  report it cannot hash (missing, a link, over 4 MiB) is refused; a command carrying an explicit null hash is recorded
  without one. They are shown, and quoted to escalation's revision brief, only while that file still hashes to it
  (`tasks.review_report`, which also unwraps the `claude_api` result envelope); a changed or linked report, or a
  review recorded before 1.10.0, keeps its verdict and says the rationale is unavailable. The verification shown is
  the recorded outcome and detail. The task page's artifact list is replaced by the same view
  (`supervisor/ui/delivery.py`, `partials/delivery.html`).
- **Decision records are frozen in the delivery digest.** Every declared artifact under `state/` was dropped as a
  store file, including `state/decisions/*.md`, so a task whose acceptance is "decision recorded" was reviewed and
  approved without its decision record in the digest. `state/decisions/` is now authored state
  (`tasks.AUTHORED_STATE`, used by both the loop and `record_delivery`); the rest of `state/` is still dropped.
- **One log line per owner action.** Every command wrote a generic `command` line next to the handler's own event,
  so one **+1h** click logged twice (`job_extended` + `command`). Lines written while a command runs now carry its
  id (`tasks.command_scope`), and the generic line is written only for a failed command or a handler that logged
  nothing.
- **Progress reports from long jobs** (`supervisor/progress.py`). A job writes `<run dir>/PROGRESS.json`
  (`stage`, `detail`, optional `done`/`total`); delivery briefs for `claude_cli` and `codex_cli` ask for it before
  any step longer than a few minutes, and every subprocess job (the `process`, `claude_cli` and `codex_cli` lanes,
  and what it starts) inherits `SUPERVISOR_PROGRESS_FILE` for `progress.report()`; an in-process `python` job can
  pass its run dir's file to `report(file=...)`. The *Now running* row and the agent page show the stage and a
  bar; the loop logs `job_progress` once per stage change. Advisory only: never evidence for verification, and a
  malformed or oversized report (it is the job's file) shows nothing and never fails the job or a page.
- **Fixed: `supervisor status` is a read.** It rendered STATE.md and printed the result, so asking for the status
  rewrote a file while the loop held `state/.lock`, and since no runtime record was passed it always reported the loop
  as not running. It now prints the same lines (`render.state_lines`, with the live `state/runtime/supervisor.json`)
  and changes nothing in the project: it creates no directory and sets up no extension (setup is project code, and
  loading reconciles `state/runtime/projection_paths.json`), and extension command groups (`registry.cli`) are now
  looked up when a command name is not a built-in one, or when the whole command list is wanted (`supervisor --help`,
  top-level shell completion), however the CLI is invoked (a process, `app(...)`, a test runner) — before, every
  import of the CLI set the extensions up. Resolving a built-in command never sets an extension up; running one may (a
  writing command loads the project's extensions, `status` does not). The groups are kept per project root and rebuilt
  when that root's extension registry is reloaded. `supervisor render` still re-renders the files.
- **Fixed: a slower render can no longer overwrite a fresher one.** Every projection — the six built-in views and each
  one an extension registers (`registry.projection`) — reads and writes under `state/.render.lock`
  (`render.render_lock`), so two renderers (the loop and an owner command, say) are ordered: the one that enters
  second reads only after the first has written. It is a separate lock from `state/.lock`, which the loop holds while
  it renders, and it is reentrant within a thread, so a registered projection may call a built-in `render_*` function.
  A projection that cannot get the lock within 30 s (a wait for the lock, not a budget for the render) is skipped and
  logged (`render_error`, `projection_error`) and its previous file stays; `render_all` goes on with the next one. The
  lock orders each projection's own read and write; it does not make the set of files one snapshot.
  `render.phase_and_gates_passed()` is an internal helper (STATE.md's phase and passed gates, used by `state_lines`),
  not part of the extension API that 1.11.0 defines.
- **`claude_api`: a spent credit balance moves work instead of failing it.** The Console's "credit balance is too
  low" refusal (nothing billed) used to be an HTTP-error FAILED attempt, which the loop then retried and escalated.
  Now `submit()` raises the new `LaneUnavailable` (a `CapacityDeferred` subclass in `_vendor/contract.py`: no model
  ran, no attempt consumed) and marks the lane spent in `state/runtime/claude_api_credit.json` until
  `claude_api.exhausted_recheck_hours` (default 24, new optional key) have passed; a served request clears it.
  While spent, `credits_remaining()` is false, so `--unattended` stops switching `claude_cli` picks onto credits.
  The loop (`Supervisor.launch`) handles `LaneUnavailable` for a delivery whose own lane differs (the switch had
  moved it): the record is closed `DONE`/`REROUTED` with `rerouted_to`, the task is dispatched on that lane, and
  `repair_continuations()` finishes a reroute a crash interrupted. Anything else (a task pinned to `claude_api`, a
  review) waits PREPARED until the recheck. A reached `monthly_budget_usd` is the same gate (lifts next calendar
  month) instead of a FAILED attempt; `monthly_budget_usd: 0` still disables the lane. Such a wait ends early once
  the lane reports itself ready: the new owner command `lane.reset {"lane": "claude_api"}` (after a top-up or a
  new billing cycle) or a raised budget releases the waiting records on the next iteration. Extension authors: two
  optional `Adapter` methods back this, `lane_ready(layout)` and `reset_lane(layout)`, both defaulting to "no".
  The refusal is matched exactly (HTTP 400, JSON `error.type` `invalid_request_error`, the credit message);
  anything else stays an ordinary FAILED attempt.
  No migration: the new key is optional and the state file is absent until a refusal.

## 1.9.0 — 2026-10-25

Boundary baseline: phase 1 of the boundary plan (`docs/BOUNDARY.md`), reviewed in three rounds and accepted.

No state or config shape change; `supervisor migrate` only records the new version.

- **Gate G1, the boundary check.** `supervisor boundary check` / `python -m supervisor.boundary` (standard library
  only, so it runs from a bare checkout) over `supervisor/`: (a) no static import of a project or extension module
  and dynamic loading only in the extension loader; (b) no drive-letter or home-directory path, non-loopback host,
  e-mail address or registered user name; (c) model and vendor names only in the files `boundary.toml` lists (the
  baseline recorded by this first run: 33 files). Every exception is an explicit, commented entry in
  `boundary.toml`; registered projects' domain words are reported as supporting evidence, never as a failure.
  Exit 0 clean, 1 violations, 2 when it cannot run. `tests/test_boundary.py` holds a prohibited and a legitimate
  example for every rule. Review round (REVISE, three P2 on G1): a loader function is judged wherever it is
  referenced, however it is named (`import_module as load`, assigned, `getattr`, `functools.partial`, passed to
  `map`, `runpy`); `.local` (multicast DNS: a real machine) is no longer a reserved name, the schemas' `$id` host
  `supervisor.local` is listed explicitly; a root without the `supervisor/` package exits 2 instead of passing.
  Second round (REVISE, one P2 here): the alias analysis only grows (a name keeps every loader any binding gives
  it), so a rebinding or a cycle can no longer keep it from ending; a name that may be a path loader is judged as one.
- **CI** (`.github/workflows/ci.yml`): G1, and the suite on Linux and Windows (G3), on every push to `main` and
  every pull request; meant as required checks under branch protection on `main`.
- **Template smoke test** (`tests/test_template_smoke.py`): `supervisor init` → `supervisor doctor` → one task on the
  `process` lane through the loop to COMPLETE.
- **Pre-commit hook** `.githooks/pre-commit` runs G1; a clone opts in with `git config core.hooksPath .githooks`.
- **Skills:** `framework-change` replaces `supervisor-update` (whose rollout step, `git pull` in the framework clone,
  contradicted the tag-only rule doctor enforces since 1.8.0); `framework-release` (G4: version rule, changelog,
  gates on the release commit, review checklist, tag after ACCEPT) and `migration-author` (dry run, idempotent,
  changes only what it names, line endings kept, interruption-safe, stated rollback) arrive with it.
- **Docs:** `docs/BOUNDARY.md` (layers, rules, gates and which apply when); `UPDATING.md` gains "Pinned checkouts",
  the maintenance-window path for a project on a tagged worktree.

## 1.8.4 — 2026-10-25

Fixes from a project migration's rehearsal (findings F2–F5), plus the licence.
No state or config shape change; `supervisor migrate` only records the new version.

- **The loop polls Codex capacity only when something can use the Codex lane** (F2). `codex_cli` is always
  registered, so every iteration asked the installed CLI for its usage windows (an app-server RPC) whatever the
  project's config said — a rehearsal copy with only fake lanes still reached it. `scheduler.lane_in_use()` now
  decides: an active role whose `adapter` or `fallback.adapter` is the lane, a `cost_lanes` override naming it, a
  live task that resolves to it, or an open job record on it. The adapters' own capacity checks before a launch are
  unchanged.
- **`supervisor doctor` names the project root** in the `project` check (F3), so a rehearsal can show which tree it
  examined.
- **`supervisor task import --dry-run`** (F4): the import's full validation (seed contracts, graph, ownership,
  artifacts, and each `--update-contracts` refresh), then what would be created and updated; writes nothing and
  logs nothing, so it is safe while a supervisor runs. `commands.seed_path()` is the one seed-path check for both.
- **Migrations change and report only what they change, and keep line endings** (F5). The 1.0.0 `local_gpu → local`
  migration reported (and rewrote) any file that mentioned `local_gpu` anywhere, so a second `migrate` reported the
  same files again; it now rewrites only a task's own `cost_category` field, found through the YAML node tree, so
  an example of the old value inside a note or a quoted string stays as written. Each field is rewritten once, in file order
  (a YAML alias shares its anchor's span), and only the value's own scalar token (from the YAML scanner),
  replaced in its quoting style: an anchor or tag before it keeps its name, and an escaped or folded spelling of the
  value is rewritten whole. Every migration write, and `project.write()`,
  goes through `store.rewrite_text()`, which writes only when the content changes and keeps the file's LF or CRLF
  style (`Path.write_text` turned LF files into CRLF on Windows).
- Tests: `test_capacity_poll.py`; the owner decision-item tests a project carried (REQUEUE salvage, DEFER, CANCEL on
  a review-blocked task) moved here as `test_owner_decision_items.py`.
- **Licence.** The framework is licensed under Apache License 2.0 with the Commons Clause (`LICENSE`): free to use,
  modify and share; not to be sold, nor offered as a product or service whose value derives substantially from it.
  `pyproject.toml` declares it; the README explains it. No code change.

## 1.8.3 — 2026-10-24

Review round on 1.8.2: `tools/test_windows.ps1` did not parse — `"$out:"` inside a string is read by PowerShell as a
scope qualifier. Now `${out}:`; the other `$out` interpolations are braced too. No other change.

## 1.8.2 — 2026-10-24

Review round on 1.8.1 (verdict REVISE, one remaining finding on the Windows validation script).

- **`tools/test_windows.ps1` fails loudly when its results file cannot be written.** `Set-Content`/`Out-File`
  errors are non-terminating by default, so a busy `runs/pytest_windows.txt` (another run holding it) let the
  script continue, show the previous run's output and exit 0 — a false pass. Every write to the results file is
  now a terminating error: a busy or unwritable log ends the run with exit 2 before pytest starts (or voids it if
  the file becomes unwritable mid-run); a log that ends without a pytest summary exits 3; otherwise the exit code
  is pytest's own. `tools/test_windows_selfcheck.ps1` holds the results file open, runs the script and expects
  exit 2 with the file untouched.

## 1.8.1 — 2026-10-24

Review round on 1.8.0 (verdict REVISE): two reproduced findings.

- **A failed required extension no longer unlocks the inbox items it owns.** When a required extension failed to
  import, its `inbox_kind()` registrations never ran, and the generic answer path read the missing metadata as
  permission: a `labelling` item could be closed by `inbox.answer()`, the `inbox.answer` command or the inbox form
  without the extension's per-option validation, and the inbox page rendered its blind rows. Now a kind that is
  neither built in nor claimed, while any required extension is blocking, has an owner that cannot be established
  (`inbox.ownership_unknown`): the generic path refuses (the error names the failed extension), the card is rendered
  blind and without a form and says why. Built-in kinds (`gate`, `decision`, `approval`, …) stay answerable, so the
  owner can still act; with every extension loaded, an unclaimed kind is ordinary data as before.
- **`doctor`'s framework check counts untracked files.** `updates.runtime_checkout()` ran `git status
  --untracked-files=no`, so a tagged checkout with an extra, untracked Python module was reported clean — and an
  editable install imports that module like any other. The status now includes non-ignored untracked files
  (`untracked` lists them, the check names them), and a `git status` that fails is a failed verification
  (`status_error`, `dirty: None`, FAIL "could not be verified"), never "clean".
- `tools/test_windows.ps1` sets `PYTHONPATH` to the checkout for the run (process-local, so a venv that does not
  have the framework installed can still run the updater tests, whose subprocesses import `supervisor`) and exits
  with pytest's exit code instead of 0.
- Tests: the owned item after its extension stops loading (API, command, UI render and UI answer), the unclaimed
  kind with everything loaded, and a real tagged temporary repository for the cleanliness check (untracked file,
  ignored file, failing `git status`).

## 1.8.0 — 2026-10-24

Seven extension hooks and three fixes, for a project whose work runs on one heavy local resource, reviews images in
its own Control Center pages and screens content by what a job *is*. Nothing in them is specific to any project.

- **A model-lane job can hold the resource lock** — `limits.resource_cost_categories` (routing.yaml, default `[]`).
  The single resource slot (`max_resource_jobs`) used to be held only by adapters declared `gpu = True`; an agent
  session doing the resource's own engineering work (installing into it, starting it, benchmarking it) ran on
  `claude_cli` and could overlap with a lane job on the same card. Listing a cost category (`[local]`) makes the
  *delivery* of such a task hold the slot on any lane (`gate.holds_resource`), the scheduler counts it in a plan,
  and the job record's `gpu` flag follows the same rule so a restarted loop re-adopts the lock.
- **`registry.command(kind, fn)`** — an extension's owner command kind, applied by the loop, the Control Center's
  direct path and the CLI like a built-in; a kind that already exists is an error, never a silent overwrite.
- **`registry.inbox_kind(kind, label, page=, answerable=, show_evidence=, score_keys=)`** — an inbox item kind an
  extension owns. The inbox page groups it under its label, links the extension's page, hides the per-option rows
  and their scores when `show_evidence=False` (blind labelling: the card shows a count), and drops the generic form
  when `answerable=False`; `inbox.answer()`, the `inbox.answer` command and the UI route refuse to close such an
  item (the error names the page), while the extension finalises it with `inbox.answer(..., internal=True)`.
  Before, unknown kinds fell under "Agent questions" with their scores visible and a working answer form.
- **Job-aware packet screens** — `assert_packet_clean(text, layout, where, *, job=None, task=None, lane=None)`.
  The hosted lanes (`claude_cli`, `codex_cli`, `claude_api`) pass the task's `job` block, the Task and the lane name
  from `prepare()`; a screen receives exactly the keyword arguments it declares (`**kwargs` gets all), so a screen
  can refuse on a job's channel or measured content classes, and `fn(layout, text, where)` screens keep working.
  Decided from the signature, never by catching `TypeError`.
- **`registry.template_dir(path)`** — extension Jinja templates behind the framework's own in a ChoiceLoader, so an
  extension page can `{% extends "base.html" %}` and a framework template can never be shadowed.
- **`registry.static_dir(path, prefix)`** — extension assets at `/static/<prefix>/...`, mounted ahead of the
  framework's `/static`.
- **`supervisor.gpu`** — the shared nvidia-smi probe (`free_mb`, `used_mb`, `total_mb`, `available`): lanes,
  doctor checks, overview panels and tools outside the framework import it from one place; it never raises.
- Fix: a `required: false` extension that fails to load is logged once per process (`extension_error`) and said on
  stderr; before, it showed only in `supervisor doctor`, indistinguishable from an extension left out on purpose.
- Fix: `supervisor --help` no longer silently drops a broken extension's command group — the CLI says on stderr
  which extension did not load and that its commands are missing.
- Fix: `supervisor doctor` has a `framework` check: the installed version plus, for an editable install of a git
  checkout, its commit and tag, FAILING when the checkout is dirty or not exactly at a tag — a project must run from
  code a review accepted and a CHANGELOG names, never a working tree being edited. An installed package (no
  checkout) reports its version only. `updates.runtime_checkout()` is the underlying probe.
- Docs: `docs/FRAMEWORK_VS_EXTENSION.md` lists the new hooks; the routing template documents
  `limits.resource_cost_categories`.
- Tests: `tests/test_hooks_180.py` (hooks 1–7 and the three fixes, 17 tests).

## 1.7.3 — 2026-10-24

Migration plan phase 1b (periphery modules of the drift ledger): one port.

- **Control Center timestamps in local time.** Store values are ISO-8601 UTC; every timestamp the Control Center
  shows (activity table, log page, inbox answers, task history, notes, approvals, attempts, the heartbeat tooltip
  and the live log stream) now renders as the machine's local `YYYY-MM-DD HH:MM` through the `localtime` Jinja
  filter (`supervisor/ui/timefmt.local_stamp`; a value that does not parse is shown unchanged). Before, pages
  showed raw UTC ISO strings or a clipped slice of one.

## 1.7.2 — 2026-10-24

Fixes ported from the project the framework was extracted from (migration plan phase 1a: the drift ledger's
"upstream" rows). Generic hardening the project had made after the extraction and the framework lacked.

- **`claude_api` results were read as empty.** `collect()` returned the result-file envelope as `Result.raw`, while
  `review.ingest` reads the verdict, `loop.ingest` the declared `tests` and a diagnosis its decision off `raw`
  — so every API-lane review came back "no verdict" and every API-lane delivery lost its test evidence. `raw` is
  now the structured object itself (the envelope only when there is none, so the error still travels).
- **One paid POST per attempt, ever.** The response body is persisted (`response.json`) before the ledger append
  and the result write; a submit re-entered after a kill in that window finishes from the saved body instead
  of calling the API again, and the ledger entry is keyed by the response id so it is never billed twice
  (`claude_api.entries`, `recorded`, `record_usage(..., response_id=)`).
- **The unattended switch only moves work the tool-less lane can do.** `claude_api.unattended_eligible`: the pick
  must be the cost-category default (an explicit `job.adapter` is never overridden), the contract must declare no
  artifacts, tests or executable checks (there is no Read/Write/Bash through the Messages API), and the task or
  its role must be opted in (`job.api_credits: true` or routing.yaml `claude_api.eligible_roles`). Before, any
  `claude_cli` pick was switched once credits were available, engineering tasks included.
- **Fail-closed credential scanning** (`policy`). *There is no credential store* (absent `secrets/`, the normal
  state of a fresh clone) is now distinct from *the store could not be read*: an unreadable directory or file,
  a non-regular entry, a file too large to scan, one that is not UTF-8, a half-written `.json` token file or a
  relocated `secrets.dir` that does not exist is a scan failure (`secret_scan_problems()`), never cached, and
  while one stands `assert_packet_clean()` refuses every dispatch and the log redactor withholds every field
  value long enough to be a credential (`policy_unscreened` names why). Both halves of the packet judgement
  come from one scan. A config file that cannot be stat-ed is reported and never served from cache.
- **Numeric credentials and credential keys.** A digit-only password stored as a JSON number is collected (in
  both the file's literal and the canonical `str()` form) and screened wherever it appears — a packet, a log
  value, a log key, a numeric field name — while unrelated numbers keep their value and their type. Mapping
  keys are redacted like values; two keys that redact alike both keep their record (`[REDACTED]#2`).
- **The log's `actor` and `event` are screened.** `tasks.log()` passes both through `screen_log_identity()`:
  screened for literals and patterns, never blanked (the trail stays readable while the store is unreadable).
  `actor` is data — `commands.apply_all()` reads it from a queued command file.
- **Review verdicts are not lost over a category spelling.** `_vendor/contract` maps the near-misses reviewers
  write ("acceptance", "requirements", "bug", …) onto the canonical categories and names the offending finding
  in its error; `packets.review_brief` tells the reviewer the vocabulary; `claude_cli.follow_up(error)` quotes
  the contract's own error back to the model so it fixes only that; and `review.salvage()` ingests a finished
  review attempt whose answer parses now, before paying for a fresh review (`review_salvaged` event, `salvaged`
  on the job record).
- `tasks.record_delivery` filters the delivery's paths through `verify.excluded_files`, so an extension
  projection is never frozen as a review input (the loop already dropped it from the artifact list).
- Tests: `test_policy_hardening.py` (40), `test_review_salvage.py`, `test_delivery_paths.py`, the `claude_api`
  resume/ledger/eligibility cases, the follow-up prompt and the review-brief vocabulary.

## 1.7.1 — 2026-10-24

Review round on 1.7.0 (verdict REVISE): three time-limit edges around upgraded and interrupted jobs.

- **The first activity sample no longer kills a busy job.** `timeouts.last_active` dated a job's first record back
  to its launch, so a session adopted after the upgrade (no `activity.json` yet) that had already run longer than
  the idle limit was stopped as idle on its very first look, while its output was still growing — and so was any
  job whose first collection came late. The first sample now opens the observation window at that moment; idleness
  is judged only from two samples. A quiet job is still stopped one full idle window later.
- **One authoritative deadline.** `timeouts.effective_limits` returns what the adapter enforces (for a job prepared
  before 1.7.0, `claude_cli.model_limits` moves it onto the current policy). `agent.extend`, `status.json`, the
  time-limit handoff withdrawal, the *Now running* row and the agent page all use it; before, Extend added its hour
  to the obsolete one-hour deadline still in the handle, so the effective cap moved but the recorded one stayed in
  the past and the session was still told to stop and hand off. Extend now writes the effective deadline + 1 h to
  the handle, so the recorded and effective caps agree from then on.
- **Replaying Extend repairs an interrupted update.** The job record is written first, then `status.json` and the
  handoff request. A crash between those writes made the replay skip the rest (*already applied*): the hour was
  in the job, not in the `status.json` that `recover()` re-adopts from, and the stop request survived. A replay
  now re-applies both from the job record without adding the hour again, reports `repaired`, and logs
  `job_extend_repaired`.
- Tests: a busy legacy session through the real `ProcessAdapter` subprocess path with the real `model_limits`
  survives its first collect, a quiet one is still stopped after a full window; Extend on a session 5h55m into a
  pre-1.7.0 run; fault injection between the job write and the status write, then replay.

## 1.7.0 — 2026-10-24

Agent sessions are no longer killed at one hour while they are still working.

- **Activity-based time limits** (`supervisor/timeouts.py`). A `claude_cli`/`codex_cli` job used to get one fixed
  deadline, 3600 s after launch, and long sessions were killed mid-work. Now a job is stopped only when it is
  **idle** — its `stdout.jsonl`/`stderr.txt` have not grown and its process tree has used less than `idle_cpu_s`
  CPU seconds for `idle_s` (default 20 min; Claude Code's 30 s tool heartbeats and any child process doing work count
  as activity) — or when it reaches its **hard cap** (default 6 h). Measured per run dir in `activity.json`, so a
  restarted loop keeps measuring where the last one stopped.
- **Configurable** in `routing.yaml` `timeouts` (`idle_s`, `idle_cpu_s`, `hard_cap_s`, `by_cost.<cost_category>`),
  per role (`roles.<role>.timeouts`) and per task (`job.timeout_s` = hard cap, `job.idle_timeout_s` = idle limit,
  0 = none). Plain `process` jobs keep `job.timeout_s` (default 3600) and get an idle limit only when they ask.
- **Extend.** `agent.extend` (Control Center **+1h** on a *Now running* row, **Extend +1h** on the agent page)
  raises one running job's hard cap by an hour; idempotent per command id, written to the job record and
  `status.json` (so a re-adopted child keeps it), and it withdraws a pending time-limit handoff request. The row
  shows elapsed time against the cap and, after two quiet minutes, how long the job has been quiet.
- **A timeout is a continuation, not a failure.** A model-lane job stopped on time is requeued like a capacity
  limit (`Supervisor.requeue`, reason *time limit (idle)* / *time limit (hard cap)*): a fresh session picks up the
  `HANDOFF.md`, no revision is spent, the usual continuation cap (3, then an owner decision) applies. Ten minutes
  before the cap the session gets `HANDOFF_REQUEST.json` with reason `time limit`; a handoff written in answer is
  requeued as *time limit handoff*.
- Jobs already running when the loop is updated carry no idle limit in their spec: model lanes move them onto the
  current policy (`claude_cli.model_limits`) instead of killing them at the old hour; a deliberate cap (a chat
  turn's 600 s) is kept.
- No migration. Add a `timeouts:` block to `config/routing.yaml` only to change the defaults (the template shows it).

## 1.6.1 — 2026-10-23

Review round on 1.6.0 (verdict REVISE): owner intent wins over the stall sweep, the live refresh keeps the page
structure, and the suite can no longer start a real model session.

- **Stall sweep respects deliberate holds.** A stop the owner made (Control Center **Hold**, `set-status` by an
  `owner*` actor), a **snoozed** decision item, and a task whose latest delivery attempt is on the `human` lane (the
  owner's REJECT/MORE_LIKE) are never retried or diagnosed. The human case is linked through the attempt, not by
  comparing timestamps: the loop collects an answer after it was given, so the answer always predates the stop.
- **Live refresh no longer nests `<main>`/`<nav>`.** `live.js` handed idiomorph the parsed wrapper element; even with
  `morphStyle: "innerHTML"` that element *is* the new content, so every refresh inserted a second `<main>` (and
  `<nav>`) inside the first and shifted the page. The child nodes are now passed as an array. Checked in Chromium
  against a scratch project: before the fix 2 `<main>`/2 `<nav>` after one refresh; after it 1/1 through an automatic
  refresh, a held-then-applied refresh (draft kept in its own form) and three more in a row, with no layout shift.
- **`task.note {guidance: true}` is one idempotent write.** Note and guidance go in a single task update
  (`tasks.add_note(guidance=True)`), each keyed by the command id; a replay of a command whose note exists but whose
  guidance is missing completes the guidance (`{"repaired": "guidance"}`) instead of answering "already applied".
- **No real model client in the test suite.** An autouse guard (`tests/conftest.py`) refuses any launch of the
  installed `claude`/`codex` CLI (version/help probes allowed) and fails the test with the command it tried;
  `@pytest.mark.model_integration` opts out (`capacity_integration` does not). The tests that reached a real client
  now use fake lanes: the two loop-command tests run a python worker, and the Codex failure tests stub the diagnosis
  dispatch.
- `loop.py`: removed the duplicated `_epoch`/`scheduler_routing` helpers (`ruff check --select F supervisor` clean).

## 1.6.0 — 2026-10-23

Nothing stops silently: every failure is retried or escalated; the owner hears about it only when an action is theirs.

- A worker that ended **BLOCKED**, FAILED or PARTIAL (or crashed, timed out, was lost) used to leave its task FAILED
  with no retry, no diagnosis and no owner item — only "the worker claimed COMPLETE and verification disagreed"
  reached escalation. Now: BLOCKED → straight to the manager diagnosis (`escalation.record_failure(retry=False)`;
  re-sending the same brief reproduces the same block); a model-lane FAILED/PARTIAL → the normal revision budget,
  then diagnosis; an owner REJECT/MORE_LIKE on a `human` task stands. Issues are titled by cause (*worker reported
  BLOCKED*, *worker run failed repeatedly*, *stopped with nothing routing it*).
- The failure detail carries the worker's notes and the head of its `HANDOFF.md` (`loop.worker_report`), so revision
  briefs, diagnosis briefs, issues and owner items say *why*, not just `status BLOCKED; missing:`.
- **Stall sweep** (`Supervisor.sweep_stalled`, every iteration): a FAILED/BLOCKED task with nothing in flight and no
  open owner item, past `routing.yaml escalation.stall_grace_s` (default 600 s), is escalated once per stop (FAILED →
  retry within budget, BLOCKED → diagnosis); still unrouted a grace period later → one owner decision item.
  Deterministic lanes (process/python/extensions) are retried this way, so the grace period is their back-off.
  Owner answers and diagnosis `defer` after the stop are respected as deliberate holds.
- **Idle alert** (`Supervisor.alert_if_idle`): nothing running, nothing eligible, nothing waiting on the owner, work
  remaining, for twice the grace period → one *Pipeline idle — nothing can run* owner item listing the stuck tasks
  and their last note; once per stuck set (`state/runtime/idle_alert.json`).
- Agent sessions can be given folders outside the repository: role `add_dirs` and
  `claude.add_dirs_by_cost.<cost_category>` in `routing.yaml` (Claude Code `--add-dir`; relative entries resolve
  against the project root). Without them the CLI denies even `ls` there and the worker can only end BLOCKED.
- `task.note` with `"guidance": true` also hands the text to the next delivery brief.
- Escalation decisions carry `at` (used by the sweep). No migration; existing escalation state files are read as
  before.

## 1.5.0 — 2026-10-23

Live Control Center: open pages keep themselves current; no more F5.

- Every page polls `GET /live/version` every 2 s (only while its tab is visible). The value is a stat-only
  fingerprint of `state/` (minus applied commands, lock/temp/log files and the update-check cache), `config/` and
  `project.yaml`, cached for 1 s so many tabs cost one scan (`supervisor/ui/live.py`). `state/runtime/supervisor.json`
  counts by content without its heartbeat fields: a loop tick is not a change, a status or decision change is.
- When it moves, `static/live.js` re-fetches the page and morphs `<main>` and the sidebar (inbox badge) into place
  with the vendored idiomorph 0.7.4 (0BSD, `static/idiomorph.min.js`). Scroll position, focus and opened
  `<details>` survive. Pages also refresh every 30 s regardless, so ages and timers stay current.
- Nothing the owner is doing is lost: while a form field has been changed, a file is chosen or text is selected,
  the update is held back and the new **Live** badge in the top bar says **Updates waiting — apply**; clicking it
  applies the update and keeps typed values in their own form (matched by form action and field name). Elements
  marked `data-live-keep` (the Overview's action result) and SSE streams (log and transcript tails) are never
  touched. Inbox items, owner tasks and roadmap gates carry stable ids so a morph never pairs one item's form with
  another's.
- Clicking **Live** pauses updates in that browser (remembered); clicking again resumes. **Reconnecting…** shows
  while the Control Center does not answer; when it comes back as a new process (an update, a restart) or its
  stylesheet changed, open pages reload fully onto the new templates.
- A page that keeps its own client-side state opts out with any element carrying `data-live-off`: it is never
  refreshed and the badge reads **Live off on this page**.
- Each page is stamped (`<meta name="live-version">`) with the fingerprint taken in middleware before the route reads
  any state, so a change landing mid-render refreshes the page once more instead of being missed.

**Upgrade note.** No migration. Extension pages get the same behaviour; an extension page that renders from files
outside `state/` and `config/` refreshes on the 30 s fallback (or when project state changes). Mark any element an
extension fills in client-side with `data-live-keep`.

## 1.4.1 — 2026-10-23

Fixes from the independent review of 1.4.0.

- Fix: the owner's REQUEUE text never reached the next worker. It was saved only as a task note, which no packet
  reads, so the item was applied and the task went READY while the agent got none of the correction. It is now
  written to the task's `guidance` (as the diagnosis requeue already was), and the delivery brief carries it under
  "Guidance". Adapters also append it to a delivery prompt that did not come from the default brief (a job's own
  `prompt`/`prompt_file`, the codex fallback prompt). A review resume scopes the text to the review of that digest
  ("Owner guidance for this review"); it never reaches a delivery brief. Re-applying an item never adds it twice.
- Fix: REQUEUE did not reset an exhausted escalation budget. The spent revisions and failure signatures survived, so
  the next failure escalated at once. Every owner REQUEUE now resets them (`escalation.reset_retries`, keyed by the
  inbox item so a replay after a crash never grants a second reset).
- Fix: valid artifact paths were refused. Spaces and placeholder-like spellings (`Final Report.md`, `out/xx.json`,
  `round_N_results.txt`) are legal file names that verify fine, but `task create` and `task import` rejected them.
  `tasks.artifact_problems()` now splits **errors** (no file can ever match: absolute/escaping paths, directories,
  `<>"|` and control characters, padded or empty entries) from **warnings** (prose- or placeholder-like but legal;
  none when the entry already matches a file). Warnings are returned as `warnings`, logged, and printed by the CLI.
- Fix: projection exclusions outlived their registration. Declared paths accumulated, so changing `path=` from
  WEEKLY.md to REPORT.md kept both excluded; a projection removed from a still-configured extension stayed excluded;
  and with no projection registered, 1.2.1 legacy entries were never dropped. `extensions.load()` now reconciles the
  record with what each successfully loaded extension registers: unregistered keys go, declared paths are replaced
  (a rendered path learned from the old declaration goes with it), and legacy entries go when nothing is registered.
  Entries of an extension that failed to load, or that is not configured, are kept (re-adding one restores them).
- Fix: distinct projections with the same `__name__` (two lambdas, two closures from one factory) shared one record
  key, so rendering the second retired the first. Keys are now unique (`<lambda>`, `<lambda>#2`, ...);
  `registry.projection(fn, path=None, name=None)` takes an explicit `name` for an identity that survives reordering
  (a duplicate `name` within one extension is a setup error).
- Tests: the Windows recovery adoption test holds its child on a release flag instead of a 1.5 s sleep (a child that
  finished during the process scan was correctly adopted as finished, and the test failed). The suite no longer calls
  the workstation's real Codex usage RPC: a nearly spent real window gated the fake jobs of `test_codex_cli`. An
  autouse fixture reports the RPC unavailable; `@pytest.mark.capacity_integration` opts a test back in.

**Upgrade note.** No migration. Existing `guidance` entries (diagnosis) are read as before. A seed entry 1.4.0
refused for its spelling alone now imports with a warning.

## 1.4.0 — 2026-10-23

Owner decisions that actually reach the owner and take effect; inbox text that is never cut short; contract fixes
that reach a running loop.

- Inbox items keep their full text. `inbox.fit()` splits long prose into a `summary` (≤ 600 chars, cut on a word
  boundary) and a `detail` (≤ 8000 chars); `create(detail=...)` stores it, the Control Center shows it behind
  **Show full message** and `HUMAN_INBOX.md` renders the full text. Before, every writer hard-cut at 600 characters
  and whatever came last was lost — for an escalation that was the question and the options. Diagnosis owner route,
  delivery approvals and the human adapter all use it; a diagnosis summary is kept up to 4000 characters (was 1500).
- New `decision` inbox kind (`REQUEUE / CANCEL / DEFER`, "Stopped tasks — your decision" in the inbox). The loop
  opens one per block for a task BLOCKED with "owner decision needed" (review budget spent, continuations
  exhausted, review invalidated) — before, such a task only had an issue and a note and nothing reached the owner.
  The diagnosis owner route opens one for the FAILED task, with the question and the options first.
  `inbox.apply_decision` acts on the answer: REQUEUE resets the budget that stopped the task and resumes it
  (`resume: review | delivery | task`), CANCEL cancels, DEFER annotates; the outcome is recorded as `applied`, and
  the loop re-applies an answered item whose effect never landed.
- Fix: REQUEUE/CANCEL on a diagnosis escalation did nothing — it was a `question` item, so the answer was recorded
  and ignored. Such items written by earlier versions are recognised (from `escalation`, REQUEUE/CANCEL/DEFER) and
  acted on when answered.
- Fix: text typed next to a button ("REQUEUE use the cached outputs", the Control Center sends both as one
  response) was dropped; it is now added to the task as owner guidance.
- `supervisor task import [--update-contracts ...]` goes through the command queue (`task.import`, payload
  `{seed?, update_contracts?, create?}`), so it works while a supervisor runs. Before, it refused while
  `state/.lock` was held — and since every agent works under the loop, no agent could ever apply a contract fix it
  had made in the seed. The seed must be a file inside the project.
- Task contracts: artifact entries the floor can never satisfy are refused by `task import` and `task create`
  (`tasks.artifact_errors`): prose ("contact sheets"), placeholders (`<id>`, `{x}`, `S1..S6`, `EXP-1xx`, `round_N`),
  directories (`src/`, or an existing directory named without a glob) and absolute or escaping paths. Such an entry
  failed every delivery with "missing: …" forever. A non-glob entry that names a directory now says so in the
  verification detail instead of plain "missing". `docs/TASK_CONTRACT.md` documents the rule; its seed example
  (`src/`) is now `src/**/*.py`.

**Upgrade note.** No migration. A project whose seed still contains such an entry gets a clear error from
`task import` naming each one — fix the seed (glob or file path) and import again. Stored contracts are not
re-checked; run `supervisor task import --update-contracts <ids>` after fixing the seed to refresh live tasks.

## 1.3.0 — 2026-10-23

Control Center Overview: clearer controls and a live view of current work.

- Control row: no button is highlighted any more. The purple "suggested next action" (Pause while running) read as
  the current state. Each button is now enabled only when it applies (Start only while offline, Pause only while
  running, Resume only while paused or draining, Stop/Reload only while live) and a disabled one says why on hover.
  A decision the loop has not applied yet already counts, so Pause greys out the moment it is clicked.
- Supervisor card: the "Current task" cell is gone, so the uptime no longer sits beside a task and reads as the
  task's age. The card shows Workspace, Process (PID), **Supervisor uptime** (with "Running since HH:MM") and Open
  jobs; draining, a pending power-off and pause show as a note under the details.
- New **Now running** panel under the metric cards: every open agent/process job (owner jobs excepted; they are
  counted as "waiting for you") with task title and ID, what it is doing (Working / Reviewing / Diagnosing a
  failure / Answering chat / Verifying), role, model and effort, attempt number, running time against the job
  timeout, and a link to the live transcript; deferred jobs show when they retry. An **Up next** column lists the
  next eligible tasks.
- The panel and the Supervisor card refresh themselves every 5 s (`GET /overview/live`, card swapped out-of-band;
  polling pauses while the tab is hidden) and right after any control is clicked. Action results are kept.
- Fix: a view that cannot render no longer fails the loop iteration. A YAML record caught half-written (an agent
  editing it) made `render_all` raise on every pass; five in ten minutes stopped the supervisor BLOCKED with the
  agent's delivery still uncollected. Each built-in view is now rendered on its own: a failure skips that view
  (its previous file stays), logs `render_error` once per distinct message and `render_recovered` when it renders
  again. Extension projections already behaved this way.

## 1.2.3 — 2026-10-23

Fourth review round (on 1.2.2, commit 52c639e).

- Fix: chat replies stalled on a freshly stamped project — 1.2.2 made the gate read the `conversation` lane's
  `active` flag and the template ships it as false. The chat lane is owner-driven, not a role that has or lacks
  work, so `active` is ignored for it (projects stamped by 1.2.2 or earlier need no change; the template now says
  `active: true` with a note that it is informational).
- Fix: projection exclusions are recorded per projection (`state/runtime/projection_paths.json` `projections`:
  `<extension>:<function>` → declared paths + last rendered path). A projection that starts writing REPORT.md
  instead of WEEKLY.md retires the old file (1.2.2 kept both excluded forever). A 1.2.1 flat `paths` list and the
  1.2.2 `by_extension` map are read as unattributed entries and honoured until every projection has rendered once
  on the new code, so an upgrade never rejects an untouched view before the first render.

## 1.2.2 — 2026-10-23

Third review round (on 1.2.1, commit c7274b9).

- Fix: the launch gate receives the role of every agent job kind — a diagnosis runs as its `diag_role`, a chat
  turn as the `conversation` lane role, a review as its reviewer — so `active: false` holds diagnoses too (they
  used to go SUBMITTED).
- Fix (process adapter): `recover()` looks for `result.json` again after the process scan. A child that finished
  while the scan ran was reported lost and launched a second time (duplicate execution of one attempt).
- Fix: recorded projection paths are keyed by the extension that rendered them (`state/runtime/projection_paths.json`
  `by_extension`); removing the extension from project.yaml removes its exclusions, so a hand edit to a former
  projection file is an undeclared write again.

## 1.2.1 — 2026-10-23

Second review round (on 1.2.0, commit 52cf048).

- Fix: a role configured `active: false` is refused by the launch gate itself (`gate.check`), not only by the
  scheduler's plan — a job queued before the role was disabled, a review for a dormant reviewer role (skipped in
  `review.pending`, logged once as `review_skip`) and a direct dispatch all stay PREPARED/waiting instead of going
  RUNNING/SUBMITTED.
- Fix (updater): a doctor child that exits non-zero without printing a FAIL line (an exception on the new code),
  and a pip reinstall that fails with empty output, fail the update; the exit code is the verdict, FAIL lines are
  detail.
- Fix: a `project.yaml` that cannot be parsed blocks the loop and the packet screens like a failed required
  extension (its `extensions:` list — and the policy screens it names — cannot be read), instead of loading no
  extensions at all.
- Control Center: the Roadmap has a **Pass gate** action (with the evidence an evidence gate requires); the
  Control Center acts as owner, so an owner gate is passed and acknowledged in one step and needs no CLI.
- Fix: projection files learned at render time are recorded in `state/runtime/projection_paths.json`, so the
  verify child and a restarted loop exclude them too (an untouched WEEKLY.md came back as an undeclared write
  after a restart). Declaring `registry.projection(fn, path=...)` remains the explicit form.
- Tests: scratch projects under `runs/` are fenced from the framework clone's git (`GIT_CEILING_DIRECTORIES`), so
  the suite passes with its default in-repo basetemp.

## 1.2.0 — 2026-10-23

Review round on 1.1.0 (seven blocking, eleven should-fix findings). No state migration is needed for projects
created with 1.0.0 or later; the one migration below only touches approvals recorded before 1.0.0.

- Fix (Control Center): Stop/Pause/Resume and every other HTMX action returned HTTP 500 on current Starlette
  (`TemplateResponse(name, context)` was removed upstream) although the command had been applied. The action
  helper now renders request-first like every page. The test suite exercises real HTMX requests and never fetches
  `origin` (`SUPERVISOR_UPDATE_CHECK=0`, also honoured by `supervisor ui` on offline machines).
- Fix (scheduler): `roles.<role>.adapter` in routing.yaml now decides the provider of agent work (model cost
  categories); it used to be ignored in favour of `cost_lanes`, so an engineer configured for Codex still ran on
  Claude. A role with `active: false` is never dispatched: its tasks are parked with a `schedule_skip` log entry.
- Fix (scheduler): the unattended `claude_cli → claude_api` switch is opt-in through
  `capacity.unattended_prefers_api_credits: true`; it used to spend API credits whenever a key was present.
- Fix (extensions): a configured extension that fails to import now blocks the loop (`BLOCKED`, reason names the
  extension) and makes `assert_packet_clean` refuse every packet, instead of silently running without the hooks
  it provides (a failed privacy screen let customer text through). `extensions: [{name: x, required: false}]`
  opts an extension out of blocking. Extensions load by file path under a per-project namespace
  (`supervisor_ext.<hash>.<name>`), no `sys.path` mutation: two projects' same-named extensions no longer share an
  implementation and an extension called `json` no longer resolves to the standard library.
- Fix (loop): an adapter that raises in `prepare/recover/submit/collect` fails that attempt (error on the job and
  the task) instead of consuming the loop's error budget and blocking the whole project.
- Fix (verify): extension-registered projections (`registry.projection(fn, path=...)`) are excluded from
  "undeclared writes" like the built-in views; a projection re-rendered during an attempt no longer fails it.
- Fix (gates): gates declare `owner_ack_required` / `evidence_required` (the template's G0 sets both). A gate is
  open only when PASSED and those are satisfied; an agent actor cannot pass an owner gate and PASSED without
  evidence is refused. Absent keys keep the old behaviour. `supervisor gate set` takes `--actor owner`.
- Fix (store): atomic writes use `tempfile.mkstemp` temp names; PID + `time_ns()` collided between threads on
  Windows (PermissionError on replace). The concurrency test fails on worker exceptions.
- Doctor: new `policy` check (`policy.config_problems()`), as the policy runbook already claimed.
- Docs/template: agents never commit (the supervisor checkpoints); the setup skill interviews and writes the plan
  before `supervisor init` and says which steps are CLI and which are file authoring; architecture/runbook
  statements corrected (owner-forced COMPLETE, `.jsonl` conversations, which commands queue vs refuse while the
  loop runs, what drain does); the Control Center launcher sets project-local TMP/TEMP; remaining references to
  the framework's source project removed and the blacklist test now covers `_vendor` and the template.

- Fix (updater): the updater stops a running loop (`loop.stop`, waits for `state/.lock` with a bounded timeout) before
  pulling and migrating — `supervisor migrate` refuses while the loop holds the lock, and the update used to report
  success anyway. A failing reinstall, migration or newly failing doctor check now fails the update (no restart,
  the error says what to do); a stopped loop is started again on the new code.
- `supervisor.launcher`: restart-on-exit-3 wrapper for the loop; the Control Center's Start button launches
  through it, so a UI-started loop survives Reload and framework updates like the console launchers.
- **Migration**: owner approval responses recorded before 1.0.0 are mapped to `ApprovalResponse`:
  `MORE_LIKE` → `REDO`, `REGENERATE` → `REDO` (both asked for another attempt at the same deliverable),
  `APPROVE` → `ACCEPT` (the inbox spelling). A task holding an old value could not be loaded. Inbox items'
  `allowed_responses` are mapped the same way. `supervisor migrate` applies it.
- Doctor: a malformed `project.yaml` or one without `framework_version` fails the project check (it used to pass
  on defaults); `supervisor migrate` refuses without a usable `project.yaml` instead of reporting a version change.
- `project.write` (migrations, `supervisor extension new`) preserves the comments and layout of `project.yaml`
  (ruamel round-trip, as Settings does for routing.yaml) instead of rewriting it from scratch.

## 1.1.0 — 2026-10-23

- Framework update check (`supervisor/updates.py`): at launch, `supervisor ui` fetches `origin`, lists the commits
  the clone is behind (with the version change and a migration hint from the changelog) and, on a terminal, asks
  whether to apply; `supervisor run` only reports. The Control Center shows the same as a banner with an **Update
  now** button (a background thread refreshes the check every 30 min). Applying = `git pull --ff-only`, reinstall
  the package, `supervisor migrate` + `supervisor doctor` in a child on the new code, `loop.reload` if a loop is
  live, and the UI exits with code 3 so the launcher restarts it. New CLI: `supervisor update [--check] [--yes]`.
  A dirty framework clone blocks the update and says so.
- Template: `tools/run_control_center.ps1` (restart-on-exit-3 wrapper); `start_control_center.bat` uses it.
- Guard rails: `supervisor init` refuses a target inside the framework clone; the framework `.gitignore` ignores
  project-shaped paths at its root so project work cannot be committed to the framework repo by accident.
- Fix: the Overview's Disk bar filled with the free fraction while its caption said "used"; it now fills with the
  used fraction (extension panels pass their own `progress` and are unaffected).
- Fix: `tasks.import_seed` now writes `status: NOT_STARTED` and the runtime fields explicitly, so a hand-written
  seed dispatches on the first run (the first launch used to crash on a missing `status` key).

## 1.0.0 — 2026-10-22

Initial release, extracted and generalised from a project-specific supervisor.

- `supervisor` package: loop, task store with the single `advance()` rule, one launch gate (decision, capacity,
  limits, file ownership), deterministic verification with a tracked verify job, independent reviews on frozen
  inputs with same-vendor fallback, retry budgets and the manager → architect → owner diagnosis route, owner inbox
  with digest-bound approvals, owner tasks, decisions, issues, chat threads, accepted-work git checkpoints, drain
  and shut-down-when-idle, credential policy (packet refusal, log redaction, child-env scrubbing).
- Adapters: `python`, `process`, `claude_cli`, `claude_api`, `codex_cli`, `human`.
- Control Center (FastAPI/HTMX): overview, roadmap, tasks, agents (live transcript, terminate, note), inbox
  (answer/snooze/reopen/gate ack/upload), chat with convert-to-task/decision/issue/owner-task, log, owner tasks,
  settings.
- Project boundary: `project.yaml` discovery (`SUPERVISOR_ROOT` or nearest ancestor), `supervisor init` from a
  packaged template, `extensions/` with a registry (adapters, doctor checks, overview panels, UI routers, packet
  screens, projections, CLI groups, python jobs), `supervisor doctor`, `supervisor migrate`, version check.
- Generic template: five role cards (senior_pm, chief_architect, engineer, code_review, research_strategist),
  four result schemas with samples, routing/policy/gates/seed templates, Windows launchers and a POSIX setup script.
- Setup skill (`.claude/skills/supervisor-setup`) wrapping `docs/SETUP_INTERVIEW.md`; `supervisor-update` skill.

**Migration** (from the pre-1.0 project-specific supervisor, if you ever point it at such a state directory):
`limits.max_gpu_jobs` → `limits.max_resource_jobs`; `cost_category: local_gpu` → `local`; inbox responses
`MORE_LIKE`/`REGENERATE` → `REDO`. `supervisor migrate` handles the first two.
