"""Packet construction: the brief, frozen inputs and result schema for a dispatch. Role cards and
the delivery brief are shared with the claude_cli/codex_cli adapters; review and revision briefs live here
because review dispatch and automatic revision are the supervisor's, not an adapter's.

A review packet freezes the reviewed inputs (sha256 manifest) and gives the reviewer the original contract plus
the producer's delivered artifacts — never the producer's own notes/self-assessment. A revision packet quotes the failure verbatim so the next attempt sees the
actual evidence, not a paraphrase."""
from __future__ import annotations

import difflib
import json

from . import jobs as jobs_mod
from . import policy, routing_config, verify
from ._vendor.contract import manifest
from .models.task import Task
from .paths import Layout
from .verify import normalise_command  # the one normaliser the allow-list and this brief both decide with


def result_contract_delivery(layout: Layout, task: Task, model_lane: bool = True) -> str:
    """The `## Result contract` block, rendered for this task's own case: whether a command is
    required, the project's configured limits, and its own allowed command list — never one constant string for
    every task."""
    requires = task.requires_commands(model_lane)
    evidence_sentence = (
        "This task needs command evidence: your result must report at least one command in `tests`. If every "
        "criterion is about a document, write a small pytest under your run directory that reads that document "
        "read-only and asserts what the criteria say, run it, and report it."
        if requires else
        "No command is required for this task. Report `tests: []`. Any command you do report is re-run here and "
        "must pass."
    )
    lim = verify.limits(layout)
    allowed = ", ".join(f"`{c}`" for c in verify.allowed_test_commands(layout))
    return (
        "## Result contract\nWhen finished, end your answer with exactly one fenced JSON block:\n"
        '```json\n{"kind":"delivery","schema_version":1,"status":"COMPLETE|PARTIAL|BLOCKED","artifacts":["relative/paths"],'
        '"tests":[{"command":"python -m pytest tests/test_x.py","exit_code":0}],"notes":"one paragraph","decisions":[]}\n```\n'
        f"{evidence_sentence}\n"
        f"Each command must finish in **{lim['per_command_timeout_s']} s** and all of them together in "
        f"**{lim['budget_s']} s**; at most **{lim['max_commands']}** commands are re-run. A full suite that cannot "
        "finish inside that is saved as a log under your run directory and cited in `notes` — never declared as a "
        "command.\n"
        f"Only these commands are re-run, matched by prefix: {allowed}. A helper script is never a command — wrap "
        "what it asserts in a pytest.\n"
        "Spelling does not matter for an allow-listed tool: `<tool>`, `python -m <tool>` and the task's own "
        "venv's `python.exe -m <tool>` are one lane (the same normaliser decides both what is allowed here and "
        f"what actually runs; `pytest` and `python -m pytest` both reduce to `{' '.join(normalise_command('python -m pytest'))}`).\n")


def role_card(layout: Layout, role: str) -> str:
    """Prompt card text for a role, or '' while the role is dormant/undefined."""
    roles = routing_config.load(layout).get("roles") or {}
    card = (roles.get(role) or {}).get("card")
    if not card:
        return ""
    p = layout.agents / card
    return p.read_text(encoding="utf-8") if p.exists() else ""


def frozen_inputs(layout: Layout, paths: list[str]) -> dict:
    """sha256 manifest of the given repo-relative paths, scoped to those that exist — a claimed-but-absent
    artifact is left out, never recorded as {"kind": "missing"}, and review_brief() documents that scoping so a
    reviewer rehashing the list reproduces this digest. A review bound to this manifest is invalidated the moment
    any of it changes."""
    existing = [p for p in paths if (layout.root / p).exists()]
    return manifest(existing, root=layout.root) if existing else {}


def _checks_block(task: Task) -> str:
    if not task.checks:
        return ""
    return ("\n\n## Required checks (fixed by the contract; the supervisor re-runs these, you cannot replace them)\n"
            + "\n".join(f"- `{c.command}`" for c in task.checks))


def _test_roots_note(layout: Layout, task: Task) -> str:
    """Where a declared test command re-runs: named roots when the task sets any, else the one
    sentence that is true when it does not. Either way, the pinned (interpreter, cwd, PATH) default triple
    (`verify.declared_environment`) is stated verbatim — the same values `verification.json` records —
    so a disagreement between what the brief promises and what actually ran is visible, not inferred."""
    env = verify.declared_environment(layout)
    pinned = (f"Pinned and recorded in `verification.json`: interpreter `{env['interpreter']}`, cwd "
             f"`{env['cwd']}`, PATH `{env['path']}`.")
    if task.test_roots:
        example = task.test_roots[0]
        note = ("\n\n**Where your test commands re-run.** Verification re-runs each command you report from "
                f"`{layout.root}` by default. A command that must run in another directory names it as `cwd` in "
                "its own entry, and only these are allowed: " + ", ".join(task.test_roots) + ". The interpreter is "
                "chosen here — that directory's `.venv` if it has one, otherwise the supervisor's own — so what "
                "you write as the first word of the command does not select it.\n"
                '`{"command": "python -m pytest tests/test_widget.py", "cwd": ' + json.dumps(example) + ', "exit_code": 0}`'
                f"\nFor a command with no `cwd` of its own: {pinned}")
        if verify.any_test_root_outside_project(layout.root, task.test_roots):
            note += ("\n\n**Shell envelope for this work.** Your own work (not only a declared test) also reaches "
                      "one of the roots above, outside the project root a session's sandbox defaults to: run one "
                      "plain command per call there, its own argv, not a string a shell re-parses — no "
                      "`&&`/`;`/`|` chain, no heredoc, no `bash -c`/`sh -c`/`cmd /c`/`powershell -Command` "
                      "wrapper; chain steps as separate calls, never as separate clauses of one shell command. "
                      "A bare single command is only what is guaranteed to reach a root outside the project, not "
                      "a promise that an arbitrary one is then allowed to run there: three forms are — one plain "
                      "command from the ordinary allow-listed shell vocabulary, a commit of the form "
                      "`git -C <root> commit -F <message file>`, and a declared root's own interpreter invoked "
                      "by its absolute path."
                      "\n\nCommit inside one of the roots above with one plain command of the form "
                      "`git -C <root> commit -F <message file>`; a bare `git commit` is refused outright, and "
                      "a commit aimed at this project's own checkout is refused in each of the spellings the "
                      "deny rules name -- the exact path, that path with a wildcard suffix, a `-C` path "
                      "beginning with a dot, both `--git-dir` forms, and a `-c`, `--no-pager` or `--work-tree` "
                      "spelling and the lower-case drive and `/<drive>/` spellings of the path -- and a "
                      "spelling no prefix rule can enumerate, such as a relative subdirectory name or a "
                      "traversal from an allowed root, is not claimed to be refused.")
        return note
    return (f"\n\nVerification re-runs each command from `{layout.root}` with the supervisor's own interpreter. "
            f"{pinned}")


def _ownership_block(layout: Layout, task: Task) -> str:
    if task.exclusive() or not task.owned_paths:
        return ("\n\n## Write scope\nExclusive: you may edit anything in the repository; every change you make must be "
                "listed in `artifacts` (undeclared writes fail verification)." + _test_roots_note(layout, task))
    return ("\n\n## Write scope\nOnly these paths (anything written outside them fails verification):\n"
            + "\n".join(f"- {p}" for p in task.owned_paths) + _test_roots_note(layout, task))


GUIDANCE_HEADING = "## Guidance (read before starting; earlier attempts failed or were stopped)"
REVIEW_GUIDANCE_HEADING = "## Owner guidance for this review"
DELIVERY_GUIDANCE_HEADING = "## Owner guidance that scoped this delivery"


def _guidance_items(task: Task, scope: str, digest: str | None = None) -> list[dict]:
    """The task's LIVE `guidance` entries for one packet kind. A diagnosis requeue (no `scope`) and an owner REQUEUE
    of a task or a delivery address the next delivery; an owner REQUEUE of a review addresses the review of the digest
    it was given for (a new delivery makes it moot). An entry a newer owner entry retired
    (`tasks._supersede_owner_delivery_guidance`) is live for neither packet kind, so the next delivery brief and the
    review built for the delivery it produces (`_delivery_guidance_for_review`) read one and the same set — a worker
    is never narrowed by text no reviewer can see, nor a reviewer by text no worker was given.

    The last-three cap bounds only what someone other than the owner wrote. A diagnosis requeue appends after the
    owner's narrowing, so a cap keyed on recency across both authors would drop the owner's words first; and the
    owner's own set needs no cap, being bounded by supersession rather than by recency. Document order is kept: the
    cap removes the oldest of the other entries, it does not reorder what it keeps."""
    out = []
    for g in (task.model_extra or {}).get("guidance") or []:
        if not isinstance(g, dict) or not str(g.get("text") or "").strip() or g.get("superseded"):
            continue
        if (g.get("scope") or "delivery") != scope:
            continue
        if scope == "review" and g.get("digest") and g.get("digest") != digest:
            continue
        out.append(g)
    others = [i for i, g in enumerate(out) if g.get("by") != "owner"]
    dropped = set(others[:-3])
    return [g for i, g in enumerate(out) if i not in dropped]


def _format_guidance(items: list[dict]) -> str:
    return "\n\n".join(f"**{g.get('by', 'diagnosis')}** ({str(g.get('at', ''))[:10]}): {g.get('text', '')}" for g in items)


def guidance_block(task: Task) -> str:
    """Guidance for the next delivery attempt — written by a diagnosis requeue or by the owner's REQUEUE text after
    automatic retries stopped: the next attempt must read it."""
    items = _guidance_items(task, "delivery")
    return f"\n\n{GUIDANCE_HEADING}\n" + _format_guidance(items) if items else ""


_guidance_block = guidance_block                     # pre-1.4.1 name


def with_guidance(task: Task, prompt: str) -> str:
    """A delivery prompt that did not come from delivery_brief (a job's own `prompt`/`prompt_file`, an adapter's
    fallback) still carries the guidance: appended unless the prompt already has the block."""
    block = guidance_block(task)
    return prompt if not block or GUIDANCE_HEADING in prompt else prompt + block


NON_DELIVERY_KINDS = ("review", "diagnosis", "conversation", "plan_review")  # packets that never carry delivery guidance


def worker_prompt(task: Task, job: dict, prompt: str) -> str:
    """The prompt an adapter sends for this job: a delivery-kind job gets the task's guidance (with_guidance); a
    review, diagnosis or chat turn is sent as built."""
    return prompt if job.get("result_kind", "delivery") in NON_DELIVERY_KINDS else with_guidance(task, prompt)


def _delivery_guidance_for_review(task: Task) -> list[dict]:
    """The owner's own delivery-scope guidance, once `tasks.record_delivery` has stamped it with the digest of
    the delivery it first produced (it carries no digest at all before then, since that delivery did not exist
    yet) and as long as nothing has superseded it since. A `REVISE` round on its own supersedes nothing — the
    worker was still narrowed by this exact text when it produced the next delivery too, so that delivery's
    review keeps showing it; only a newer owner entry of the same scope (`tasks._supersede_owner_delivery_guidance`)
    retires it. Never capped: this set is already bounded by how much the owner wrote, not by recency across
    every digest, so an older entry still live is never the one a cap keyed on recency drops. Diagnosis-authored
    guidance (same scope, a different `by`) is excluded — it is never stamped with a digest in the first place
    (`record_delivery`), so it could not reach here even without the explicit check below."""
    return [g for g in (task.model_extra or {}).get("guidance") or []
           if isinstance(g, dict) and str(g.get("text") or "").strip()
           and g.get("by") == "owner" and (g.get("scope") or "delivery") == "delivery"
           and g.get("digest") and not g.get("superseded")]


def review_guidance_block(task: Task, digest: str) -> str:
    """The owner's own guidance for this review: a `review` REQUEUE of a spent retry budget, and the
    `delivery`-scoped text that narrowed the task before the delivery now under review was produced. Both are
    the owner's scope on the work, not a finding either reviewer raised, so neither is folded into the findings
    vocabulary (`FINDING_CATEGORY_LIST`) below it — each gets its own heading and its own plain instruction."""
    delivery_items = _delivery_guidance_for_review(task)
    review_items = _guidance_items(task, "review", digest)
    if not delivery_items and not review_items:
        return ""
    out = ""
    if delivery_items:
        out += (f"\n\n{DELIVERY_GUIDANCE_HEADING}\nBefore the delivery under review was produced, the owner "
               "narrowed this task's scope with the text below. It is the scope of this delivery, not a finding "
               "either reviewer is raising; judge the delivery against the contract as the owner narrowed it.\n"
               + _format_guidance(delivery_items))
    if review_items:
        out += (f"\n\n{REVIEW_GUIDANCE_HEADING}\nThe owner re-queued this review after its retry budget was spent "
               "and added the instructions below. Apply them when judging the delivery against the contract.\n"
               + _format_guidance(review_items))
    return out


def _tests_heading(task: Task) -> str:
    """The Tests section heading names whether a command is required — delivery_brief is only ever
    sent on a model lane (escalation.dispatch_revision, the claude_cli/claude_api adapters), so `model_lane=True`."""
    return ("## Tests (at least one of these must be a command the supervisor can re-run)" if task.requires_commands(True)
            else "## Tests (judged by reading the artifacts; no command is required)")


def delivery_brief(layout: Layout, task: Task) -> str:
    card = role_card(layout, task.owner_role)
    return policy.assert_packet_clean(((card + "\n\n") if card else "") + (
        f"# Task {task.id}: {task.title}\n\nRole: {task.owner_role}\nRepository: {layout.root}\n"
        f"Contract rev: {task.contract_rev}\n\n"
        f"## Objective\n{task.objective}\n\n## Actions\n" + "\n".join(f"- {a}" for a in task.actions) +
        review_round_block(task.job.review_round if task.job else None) +
        "\n\n## Expected artifacts (all of these; you may add more, never fewer)\n" + "\n".join(f"- {a}" for a in task.artifacts) +
        "\n\nFiles under `runs/` are this attempt's own working notes (handoff, logs, evidence): never list them in "
        "`artifacts` — they are dropped from the delivery. Cite their paths in `notes` instead.\n\n" +
        _tests_heading(task) + "\n" + "\n".join(f"- {t}" for t in task.tests) + _checks_block(task) +
        _ownership_block(layout, task) + _guidance_block(task) +
        f"\n\n## Acceptance\n{task.acceptance}\n\n" + result_contract_delivery(layout, task)),
        layout, f"delivery packet {task.id}")


def contract_block(task: Task) -> str:
    """The task contract a reviewer judges against — never the producer's own notes/self-assessment."""
    return (f"## Objective\n{task.objective}\n\n## Acceptance\n{task.acceptance}\n\n## Declared tests\n"
            + "\n".join(f"- {t}" for t in task.tests) + "\n"
            + ("## Required checks\n" + "\n".join(f"- `{c.command}`" for c in task.checks) + "\n" if task.checks else ""))


def _verification_summary(layout: Layout, task: Task, digest: str) -> str:
    """The supervisor's own verification record for this digest, quoted verbatim. A read-only review lane has no
    Bash and no writable scratch directory, so it cannot re-run the declared tests itself; hand it the
    evidence instead of leaving it to discover it cannot execute anything."""
    v = task.delivery.verification
    if not v or v.digest != digest:
        return ""
    tests = []
    if v.report and (layout.root / v.report).exists():
        try:
            tests = json.loads((layout.root / v.report).read_text(encoding="utf-8")).get("tests") or []
        except (OSError, ValueError):
            tests = []
    lines = [f"- ok: {v.ok}", f"- detail: {v.detail}"] + [f"- `{t.get('command')}` exit {t.get('exit_code')}" for t in tests]
    return ("\n## Verification already performed\nThe supervisor already ran the declared tests for this digest "
           "and recorded the result below; re-running them yourself is optional, and some review lanes are "
           "read-only with no writable scratch directory and cannot execute anything at all — that is not a "
           "defect in the delivery.\n" + "\n".join(lines) + "\n")


# The vocabulary _vendor/contract.review_result accepts; told to the reviewer so a verdict is not lost over a
# category spelling the contract refuses.
FINDING_CATEGORY_LIST = "correctness | requirement | regression | architecture | quality | advisory"

# The cap bounding which text artifacts a review pass snapshots for a later diff: a mid-task
# attempt is never committed to git (only a COMPLETE task's bytes are checkpointed, checkpoint.py), so the only
# durable copy of what a prior pass actually saw is the one its own job record keeps — kept small on purpose.
TEXT_SNAPSHOT_CAP = 20_000
# The cap bounding how much of the combined unified diff a review packet quotes; a pass that changed more than
# this is still named in the artifact-level change list, just not diffed line by line in the prompt itself.
DIGEST_DIFF_CAP = 8_000

ROUND_1_INSTRUCTION = ("This is the first review pass for this delivery's current digest. Report every blocking "
                      "finding you find in this pass, not only the first one you hit — stopping early just "
                      "costs another pass to find the next defect.")

# A later round's own instruction: without this, every round after the first carries the same "report every
# blocking finding" framing with nothing telling the reviewer that earlier findings already exist and should
# be checked rather than re-derived from scratch, which is what let a later round spend its whole pass on one
# new blocker over text the diff below shows did not move.
LATER_ROUND_INSTRUCTION = (
    "This delivery has already been reviewed; the round(s) above show what was found and the producer's own "
    "claim about it. First confirm whether each earlier finding still applies to the artifacts as they stand "
    "now — the Delivered artifacts list above names the paths in scope, not their text, so open the ones an "
    "earlier finding touched; the unified diff below, when one is shown, is a starting point for the rest, not "
    "a substitute for opening a path it marks changed. Report a new blocking finding only on text that changed "
    "since the round(s) above, or on something that round could not have seen (an artifact nobody listed yet, "
    "a check that only runs now, and so on) — say which of those two reasons applies when you raise one. Do "
    "not reopen a passage neither an earlier round's own findings nor the diff shows has moved — except where "
    "the diff is truncated, empty or absent for a path the change list marks changed: there, open that path "
    "yourself rather than reading the diff's silence as nothing moved.")


def round_instruction(round_number: int) -> str:
    """ROUND_1_INSTRUCTION for the first round, LATER_ROUND_INSTRUCTION for every round after it — the one
    choice `prior_round_block` makes for a delivery review, pulled out so a round that is not tied to any one
    task's own delivery digest (a release review's own rounds, over a whole candidate head) can carry the
    same instruction instead of it staying stranded inside the single-task delivery review path."""
    return ROUND_1_INSTRUCTION if round_number <= 1 else LATER_ROUND_INSTRUCTION


def release_review_round_block(round_number: int) -> str:
    """The per-round instruction for a release review's own rounds — `round_instruction`'s text, under the same
    `## Round N` heading `prior_round_block` gives a delivery review, built from a bare round number because a
    release review has no single task's delivery digest to key off."""
    return f"\n\n## Round {round_number}\n{round_instruction(round_number)}\n"


def review_round_block(review_round: int | None) -> str:
    """`release_review_round_block`'s own text for a delivery task whose deliverable IS a review (`job.
    review_round`, set by whoever queues that round) — the one caller above round 1 this function otherwise has
    nowhere: a release review is a `delivery_brief()` packet (the role's own deliverable is the review document,
    not a verdict on someone else's), so `prior_round_block`'s digest-keyed rounds never apply to it and it
    would otherwise always read as round 1. `None` (an ordinary delivery, not a round of anything) emits
    nothing."""
    return release_review_round_block(review_round) if review_round is not None else ""


def _text_or_none(layout: Layout, rel: str, cap: int) -> str | None:
    """The text of `rel` for a snapshot or a diff — None only when there is nothing to read as text at all (not
    a file, or not UTF-8); a file above `cap` is read anyway and truncated to its first `cap` characters rather
    than excluded, so a file above that cap still gets a delta against the previous round instead of none at
    all. Both the round that snapshots a file and the later round that reads it again truncate at the same
    point, so the diff between them is accurate inside that shared window and silent past it — the change list
    still names the path either way, so a reader is told the diff may be partial, never told nothing changed."""
    p = layout.root / rel
    try:
        if not p.is_file():
            return None
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    if len(text) <= cap:
        return text
    return text[:cap] + "\n... (truncated at the snapshot cap; read the file itself for anything past this point)\n"


def text_snapshot(layout: Layout, artifacts: list[str]) -> dict:
    """path -> text, for every listed artifact that exists, is a plain file, decodes as UTF-8 and is within
    `TEXT_SNAPSHOT_CAP`. Kept on the dispatching review's own job record (review.dispatch) so a later round can
    diff against it without ever reading a run directory."""
    return {rel: text for rel in artifacts if (text := _text_or_none(layout, rel, TEXT_SNAPSHOT_CAP)) is not None}


def _change_list(prior_manifest: dict, current_manifest: dict) -> list[dict]:
    """Added/removed/changed, by path, between two frozen_inputs() manifests (hash+size — never file content)."""
    out = []
    for path in sorted(set(prior_manifest) | set(current_manifest)):
        before, after = prior_manifest.get(path), current_manifest.get(path)
        if before is None:
            out.append({"path": path, "change": "added"})
        elif after is None:
            out.append({"path": path, "change": "removed"})
        elif before != after:
            out.append({"path": path, "change": "changed"})
    return out


def _unified_diffs(layout: Layout, prior_snapshot: dict, change_list: list[dict]) -> str:
    """A unified diff per changed artifact for which both the previous round's own text snapshot and a current,
    in-cap text reading exist — never for a path only one side can show as text (binary, oversized, or added/
    removed, which the change list already names on its own)."""
    changed = [c["path"] for c in change_list if c["change"] == "changed" and c["path"] in prior_snapshot]
    parts = []
    for rel in changed:
        current = _text_or_none(layout, rel, TEXT_SNAPSHOT_CAP)
        if current is None:
            continue
        diff = "".join(difflib.unified_diff(prior_snapshot[rel].splitlines(keepends=True),
                                            current.splitlines(keepends=True),
                                            fromfile=f"a/{rel}", tofile=f"b/{rel}"))
        if diff:
            parts.append(diff)
    return "".join(parts)


def _prior_rounds(task: Task, digest: str) -> list[tuple[str, list]]:
    """(digest, ReviewRecords) for every digest this task's history (`task.delivery.reviews`, the store) has ever
    reviewed, oldest first, excluding the digest now under review — a round groups every role's verdict for the
    same past digest, however many roles were required."""
    order: list[str] = []
    by_digest: dict[str, list] = {}
    for r in task.delivery.reviews:
        if r.digest == digest:
            continue
        by_digest.setdefault(r.digest, []).append(r)
        if r.digest not in order:
            order.append(r.digest)
    return [(d, by_digest[d]) for d in order]


def _contract_superseded_reviews(task: Task, digest: str) -> list:
    """Reviews of THIS SAME digest that a contract change superseded (`tasks._bump_contract_rev`), not a later
    delivery: `_prior_rounds` excludes every record for `digest` on the assumption a same-digest record is
    always this round's own still-live verdict, which stopped holding once a judged-field change could
    supersede a review without a new delivery digest. Without this, the re-dispatched review for the same digest
    would render `## Round 1` (`prior_round_block`) as if no one had ever reviewed it — losing the only durable
    copy of a pass that read the contract before it changed."""
    return [r for r in task.delivery.reviews
           if r.digest == digest and r.superseded and r.superseded_contract_rev is not None]


def prior_round_context(layout: Layout, task: Task, digest: str, artifacts: list[str]) -> dict:
    """Everything a review packet needs about earlier rounds of this task: the
    findings and verdict of every previous round, what the producer's own delivery result claims about them, the
    artifact-level change list and a size-capped unified diff against the immediately preceding round — entirely
    from the task document and this task's job records (both the store), plus the current working tree; never a
    run directory. `snapshot` is this round's own text snapshot, for the round after THIS one to diff against."""
    rounds = [{"round": n, "attempt": jobs_mod.attempt_for_digest(layout, task.id, past_digest), "digest": past_digest,
              "reviews": [{"role": r.role, "verdict": r.verdict.value, "findings": list(r.findings)} for r in records]}
             for n, (past_digest, records) in enumerate(_prior_rounds(task, digest), start=1)]
    # The producer's own account of THIS delivery is the response to the round immediately before it; an earlier
    # round's own notes do not survive being superseded (task.result is overwritten on every delivery) — so
    # only the latest previous round ever has one, and it is said plainly rather than invented for the rest.
    claim = task.result if rounds else None
    # `responses`: the producer's own optional, per-finding reply (point 3), keyed by the finding id it answers —
    # `claim` (task.result) stays the one free-text account read for a finding this carries none of, or when a
    # producer gives none of these at all.
    responses = {str(r["id"]): {"status": r.get("status"), "note": r.get("note")}
                for r in (task.findings_response or []) if isinstance(r, dict) and r.get("id")} if rounds else {}
    change_list: list[dict] = []
    diff_text = ""
    if rounds:
        prior_digest = rounds[-1]["digest"]
        prior_manifest, prior_snapshot = {}, {}
        for rec in jobs_mod.for_task(layout, task.id):
            if jobs_mod.kind_of(rec) == "review" and rec.get("review_digest") == prior_digest:
                prior_manifest = rec.get("review_frozen") or prior_manifest
                prior_snapshot = rec.get("review_text_snapshot") or prior_snapshot
        change_list = _change_list(prior_manifest, frozen_inputs(layout, artifacts))
        diff_text = _unified_diffs(layout, prior_snapshot, change_list)
    same_digest_superseded = [{"role": r.role, "verdict": r.verdict.value, "findings": list(r.findings),
                               "contract_rev": r.superseded_contract_rev, "fields": list(r.superseded_fields)}
                              for r in _contract_superseded_reviews(task, digest)]
    return {"rounds": rounds, "claim": claim, "responses": responses, "change_list": change_list,
            "diff_text": diff_text, "snapshot": text_snapshot(layout, artifacts),
            "same_digest_superseded": same_digest_superseded}


def _finding_line(f: dict, responses: dict | None = None) -> str:
    tag = "blocking" if f.get("blocking") else "advisory"
    resp = (responses or {}).get(f.get("id"))
    reply = ""
    if resp:
        reply = f" — producer: {resp.get('status')}" + (f" ({resp['note']})" if resp.get("note") else "")
    return (f"  - `{f.get('id', '')}` [{f.get('category', '')}, {tag}]: {f.get('message', '')} "
            f"(evidence: {f.get('evidence', '')}){reply}")


def _same_digest_superseded_block(same_digest: list[dict]) -> str:
    """The verdict(s) a contract change superseded for THIS SAME digest, named with the generation and the
    fields that moved — `_prior_rounds` never carries these (it groups by digest, and this digest is the one
    now under review), so without this block they would vanish from the packet the instant a judged field
    changed, even though the delivery being re-reviewed is identical."""
    last = same_digest[-1]
    lines = [(f"\n\n## This digest was already reviewed once; the contract changed before this pass\n"
             f"The task's contract moved to rev {last['contract_rev']} ({', '.join(last['fields'])} changed) "
             "after the verdict(s) below were recorded, superseding them. Judge this delivery against the "
             "contract as it stands now, not the one these read.")]
    for rv in same_digest:
        lines.append(f"- **{rv['role']}** verdict {rv['verdict']} (superseded)")
        lines.extend(_finding_line(f) for f in rv["findings"])
    return "\n".join(lines) + "\n"


def prior_round_block(ctx: dict) -> str:
    """The text the prior-round rule adds to a review packet from `prior_round_context()`."""
    lead = _same_digest_superseded_block(ctx["same_digest_superseded"]) if ctx.get("same_digest_superseded") else ""
    if not ctx["rounds"]:
        return lead + release_review_round_block(1)
    lines = ["\n\n## Previous rounds of this task (read before judging this delivery)"]
    for rnd in ctx["rounds"]:
        attempt = rnd["attempt"] if rnd["attempt"] is not None else "—"
        lines.append(f"\n### Round {rnd['round']} (attempt {attempt}, digest {rnd['digest'][:12]})")
        for rv in rnd["reviews"]:
            lines.append(f"- **{rv['role']}** verdict {rv['verdict']}")
            lines.extend(_finding_line(f, ctx["responses"]) for f in rv["findings"])
    lines.append("\n**What the producer's current delivery result claims about the above:**\n"
                 + (ctx["claim"] or "no notes were recorded."))
    if ctx["change_list"]:
        lines.append("\n**Artifact-level changes since the previous round:**\n"
                     + "\n".join(f"- {c['path']}: {c['change']}" for c in ctx["change_list"]))
    if ctx["diff_text"]:
        capped = ctx["diff_text"][:DIGEST_DIFF_CAP]
        note = "" if len(ctx["diff_text"]) <= DIGEST_DIFF_CAP else "\n(truncated at the packet's own size cap)"
        lines.append(f"\n**Unified diff of changed text artifacts:**\n```diff\n{capped}{note}\n```")
    lines.append(f"\n\n## This review\n{round_instruction(2)}")
    return lead + "\n".join(lines)


def _review_note_block(task: Task) -> str:
    if not task.review_note:
        return ""
    return f"\n\n## Owner's guidance for reviewers\n{task.review_note}\n"


def review_brief(layout: Layout, task: Task, digest: str, artifacts: list[str], role: str, ctx: dict | None = None) -> str:
    """`ctx`, when given, is this call's own `prior_round_context()` result, already computed by the caller (e.g.
    `review.dispatch()`, which also needs it for the dispatch extra) — passed through rather than built again here
    a second time for the same dispatch. Built fresh when omitted, as every existing caller still does."""
    card = role_card(layout, role)
    example = json.dumps({"kind": "review", "schema_version": 1, "verdict": "ACCEPT|REVISE|REJECT|BLOCKED",
                          "findings": [], "summary": "...", "reviewed": artifacts, "digest": digest})
    ctx = ctx if ctx is not None else prior_round_context(layout, task, digest, artifacts)
    return policy.assert_packet_clean(((card + "\n\n") if card else "") + (
        f"# Review {task.id}: {task.title}\n\nRepository: {layout.root}\n\n"
        f"You are reviewing frozen inputs bound to digest `{digest}`. If any of the listed files change before "
        "you finish, your verdict will be discarded and a fresh review dispatched against the new digest. This "
        "digest is sha256 of a JSON manifest built only from the exact paths listed below under 'Delivered "
        "artifacts': each keyed by its root-relative POSIX path, each file recorded as the three-key object "
        "{\"kind\": \"file\", \"size\": <byte size>, \"sha256\": <hex digest of its bytes>} — a listed path that "
        "does not exist when the manifest is taken is left out of it entirely rather than recorded as missing, and "
        "a directory is {\"kind\": \"directory\"} followed by its children visited the same way — the manifest "
        "dumped with sorted keys and no extra whitespace (json.dumps(..., sort_keys=True, "
        "separators=(\",\", \":\"))), then hashed again. Hashing anything outside this list (another file you "
        "also read, a schema, a prior HANDOFF.md), adding an entry for a listed path that is not on disk, "
        "omitting the \"kind\" key, or using a different order or path form, will not reproduce it — a mismatch "
        "there is not evidence the frozen inputs are wrong.\n\n"
        + contract_block(task) +
        "\n## Delivered artifacts (frozen inputs — read these, not the producer's notes)\n"
        + "\n".join(f"- {a}" for a in artifacts) +
        _verification_summary(layout, task, digest) + review_guidance_block(task, digest) +
        _review_note_block(task) + prior_round_block(ctx) +
        "\n\n## Result contract\nEnd your answer with exactly one fenced JSON block:\n```json\n" + example + "\n```\n"
        "Each entry in `findings` is an object {\"category\": one of " + FINDING_CATEGORY_LIST + ", \"blocking\": "
        "true|false, \"message\": \"...\", \"evidence\": \"file:line, command output or quote\", \"id\": \"...\"}. "
        "Use exactly those category names. `advisory` findings are never blocking; an ACCEPT carries no blocking "
        "finding. `id` is optional — name the same id again when a finding repeats from a previous round shown "
        "above; omit it on a new finding and one is derived for you.\n"),
        layout, f"review packet {task.id}")


DETAIL_CAP = 4000
# The outer bound on the whole capped text, mandatory lines included. `DETAIL_CAP` bounds only the droppable
# class, so without this the size of a brief's quoted failure would be set entirely by text no part of this
# code authors or limits — a reviewer's finding count times each finding's message and evidence length times
# the number of reviewers who failed the round — and each diagnosis render then embeds that same string again.
# Three times the soft cap: enough for every blocking finding of a review several times larger than any the
# recorded cases produced, while still a number rather than none.
DETAIL_HARD_CAP = 12_000
# A single mandatory line longer than this is shortened in place (an owner's own line wrapped instead) rather
# than dropped: one finding's own free text can exceed the whole ceiling by itself, and dropping it would lose
# exactly the line that must not be lost. Generous enough that no finding of ordinary length is ever touched.
MANDATORY_LINE_CAP = 2_000
MANDATORY_LINE_TRUNCATION = " ... (this line shortened at the per-line cap)"
# Room held back inside `DETAIL_HARD_CAP` for the note below, so the ceiling bounds the returned text and not
# merely the content it was assembled from.
_DROP_NOTE_RESERVE = 400
_REPORT_REF_CAP = 200
# The marker a finding-bearing `detail` string (review.py's own combine) puts at the start of a blocking
# finding's own line; cap_detail() keeps a line carrying it ahead of every droppable line, however far over
# `cap` the blocking content alone runs, and shortens it rather than dropping it when it alone will not fit.
# Cutting a blocking finding out of a capped brief, rather than an advisory one, is what let a real blocking
# finding vanish from a revision and come back with the same id next round with nothing in the brief to say it
# had never actually been shown.
BLOCKING_LINE_MARKER = "BLOCKING"
REPORT_LINE_MARKER = "report:"
# A human's own answer, carried into a brief as the thing that brief exists to carry out — the same standing a
# blocking finding has, and lost for the same reason if it is dropped for size: a revision whose instruction
# went missing is a worker told that someone asked for something and not what. Unlike a review, this route
# records no report anywhere, so the drop note cannot even say where the whole text is.
OWNER_LINE_MARKER = "owner:"
MANDATORY_LINE_MARKERS = (BLOCKING_LINE_MARKER, REPORT_LINE_MARKER, OWNER_LINE_MARKER)


def _drop_note(dropped: int, shortened: int, wrapped: int, report_ref: str | None) -> str:
    """The one line cap_detail appends wherever it removed something, so a brief never comes back quietly
    short: what went, how much of it, and where the whole thing can still be read. The two other caps on this
    path (the text snapshot and the quoted diff) already say so in their own text; this is the same courtesy."""
    what = [part for part in (f"{dropped} line(s) left out" if dropped else "",
                              f"{shortened} over-long line(s) shortened" if shortened else "",
                              f"{wrapped} over-long line(s) wrapped" if wrapped else "") if part]
    where = f"the whole text is in {report_ref}" if report_ref else "read the whole text at its source"
    return f"\n... ({', '.join(what)} at this brief's size cap; {where})\n"


def mark_owner_note(note: str) -> str:
    """An owner's note as a `cap_detail` detail: every non-blank line marked, not only the first, because the
    mandatory test reads one line at a time — mark only the opening line and the rest of a pasted paragraph is
    still the droppable part of it. The marker stays in the text the worker reads, the way the report line's
    does: it says whose words these are."""
    return "\n".join(f"{OWNER_LINE_MARKER} {line}" if line.strip() else line for line in note.splitlines())


def cap_detail(detail: str, cap: int = DETAIL_CAP, hard_cap: int = DETAIL_HARD_CAP) -> str:
    """Bounds `detail` without ever cutting one of its lines in half, and never silently. Two bounds, because
    the two classes of line are not equally droppable:

    `cap` bounds the droppable class. A line beginning with one of `MANDATORY_LINE_MARKERS` — a blocking
    finding, the review report's own path, or a human's own note (`mark_owner_note`) — is not in it: those are
    kept, in full, in their original place, however far over `cap` they run on their own — the soft cap bounds
    the advisory tail and the header lines around them, never the blocking findings a revision exists to fix
    nor the instruction it was asked to carry out. Every other line is kept, in original order, only while the
    running total still fits in `cap`.

    `hard_cap` is the ceiling on the result, and is what the mandatory class degrades against: a single
    blocking-finding or report line longer than `MANDATORY_LINE_CAP` is shortened in place (marked, so the
    reader sees it); an owner's own line is wrapped into several marked lines, none of them over the per-line
    cap, instead — the whole instruction is still there, just no longer one line, since it is acted on directly
    rather than re-derived the way a finding's own report is — and once the ceiling is reached the
    mandatory lines still to come are left out too. Both bounds can only ever reach the blocking list after the
    droppable class is already gone, so the ordering of loss is unchanged — what is new is that there is an end
    to it.

    Whatever was removed, the returned text ends with a note (`_drop_note`) naming how many lines went and the
    review report's own path when the text carried one — the path is named even when its own line was past the
    ceiling, since that path is what makes a dropped finding recoverable. Text with no marked line at all (a
    plain verification or infra failure) is capped the same way minus the special-casing, note included.

    `len(cap_detail(text)) <= max(cap, hard_cap)` for every input."""
    if len(detail) <= cap:
        return detail
    ceiling = max(cap, hard_cap - _DROP_NOTE_RESERVE)
    out: list[str] = []
    total = dropped = shortened = wrapped = 0
    report_ref: str | None = None
    for line in detail.splitlines(keepends=True):
        stripped = line.lstrip()
        if stripped.startswith(REPORT_LINE_MARKER) and report_ref is None:
            report_ref = stripped[len(REPORT_LINE_MARKER):].strip()[:_REPORT_REF_CAP] or None
        if stripped.startswith(MANDATORY_LINE_MARKERS):
            body = line.rstrip("\r\n")
            eol = line[len(body):]
            kept = line
            is_owner_line = stripped.startswith(OWNER_LINE_MARKER)
            if len(body) > MANDATORY_LINE_CAP and is_owner_line:
                pieces = [body[i:i + MANDATORY_LINE_CAP] for i in range(0, len(body), MANDATORY_LINE_CAP)]
                kept = ("\n".join([pieces[0]] + [f"{OWNER_LINE_MARKER} {p}" for p in pieces[1:]])) + eol
            elif len(body) > MANDATORY_LINE_CAP:
                kept = body[:MANDATORY_LINE_CAP] + MANDATORY_LINE_TRUNCATION + eol
            if total + len(kept) > ceiling:
                dropped += 1
                continue
            out.append(kept)
            total += len(kept)
            if kept is not line:
                if is_owner_line:
                    wrapped += 1
                else:
                    shortened += 1
        elif total + len(line) <= cap:
            out.append(line)
            total += len(line)
        else:
            dropped += 1
    if dropped or shortened or wrapped:
        out.append(_drop_note(dropped, shortened, wrapped, report_ref))
    return "".join(out)


def revision_brief(task: Task, prior_brief: str, source: str, detail: str) -> str:
    """Appended ahead of the next delivery attempt after a REVISE/failed verification: the failure quoted
    verbatim, never softened — never cut inside its own findings list, and never longer than `cap_detail`'s
    own ceiling, which is the only thing bounding it: the quoted failure is agent-authored text, and nothing
    downstream of here looks at the packet's size. The quoted failure is
    the one piece of packet text the supervisor did not author — a reviewer or a test output could have echoed
    a credential into it — so it is screened too."""
    return policy.assert_packet_clean(
        prior_brief + f"\n\n## Revision required\nThe previous attempt was rejected ({source}):\n\n"
        f"```\n{cap_detail(detail)}\n```\n\nFix this. Do not restate the original brief back; show what changed.\n",
        None, f"revision packet {task.id}")
