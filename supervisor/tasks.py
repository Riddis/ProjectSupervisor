"""Task store: load/validate/import, eligibility, the single transition function `advance()`, manual transitions.

Rules:
- every status change happens here, inside the store lock, deciding from the freshly read document (no stale reads);
- `_evaluate()` is the one rule: verification ∧ every required review ACCEPT on the current digest ∧ (no approval
  needed ∨ owner ACCEPT for this digest) → COMPLETE. `advance()` applies it;
- a new delivery digest supersedes older verification/review/approval records;
- `set_status()` never reaches COMPLETE except when the owner forces it with a note (persisted, rendered, logged).
"""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional

import yaml
from pydantic import ValidationError

from . import gates as gates_mod
from . import policy as policy_mod
from . import store
from .models.task import (ALLOWED, EXCLUSIVE, TERMINAL, ApprovalRecord, ApprovalResponse, Attempt, HumanApproval,
                          JobPreflight, ReviewRecord, ReviewVerdict, Task, TaskStatus, VerificationRecord)
from .paths import Layout

ADVANCEABLE = {TaskStatus.IN_PROGRESS, TaskStatus.WAITING_FOR_REVIEW, TaskStatus.WAITING_FOR_HUMAN, TaskStatus.FAILED}
CONTRACT_FIELDS = ["phase", "title", "objective", "owner_role", "depends_on", "actions", "artifacts", "tests",
                   "checks", "owned_paths", "reviewer", "review_note", "acceptance", "escalation", "human_approval",
                   "approval_note", "cost_category", "evidence", "test_roots", "needs"]
# A refresh is a whole-contract replace: a seed row that omits a CONTRACT_FIELDS key clears it, by design —
# use patch_task for a change to one field without resending the rest). These four are the exception: once set,
# they outlive a seed row that does not mention them. evidence/test_roots joined CONTRACT_FIELDS in this change;
# without the exemption a refresh touching only an unrelated field would have silently reset them to their defaults.
REFRESH_STICKY_FIELDS = frozenset({"owned_paths", "checks", "evidence", "test_roots", "needs"})
# `needs` joins the sticky set because it coordinates a launch (a budget, a lane
# match) rather than describing the work's shape, exactly as `owned_paths` does, and a refresh that touches an
# unrelated field must never silently drop a declared duration back to the default cap. The only way to clear one
# is an explicit empty block, reported as `needs_cleared` (`needs.cleared_warning`) rather than refused.
# `job` names what a task runs, carried by create, import, refresh and patch,
# under a rule on who is writing, never on the field: kept out of
# CONTRACT_FIELDS/REFRESH_STICKY_FIELDS so the generic copy-or-clear loop never touches it — an omitted `job` is
# always left as it was, like a sticky field, whether or not the row that omits it is itself an owner's. Owner
# identity is `gates.is_owner_actor` — the framework's one such rule, not a second copy of it — so a bare queued
# command or a default parameter value (neither of which asserts an identity) never inherits it. For the same
# reason it is outside CONTRACT_FIELDS, `job` never moves `contract_rev` either: the counter
# answers whether the bar a delivery is judged against moved, and routing a task to a different adapter/template
# changes neither what must be delivered nor what a review reads. `plans._effect_set_job` and `commands.apply_job`
# (`task.set_job`) write it through `_write_job`/`_update` exactly like any other job write, deliberately never
# through `_bump_contract_rev` — this is the one declared exclusion, not an oversight.

# What a review is judged against: the subset of CONTRACT_FIELDS
# whose change makes a recorded ACCEPT/owner-approval stale. `actions` and `objective` move `contract_rev` like
# any other contract field but never supersede a review or approval — the work changed, not the bar it is judged
# against.
JUDGED_FIELDS = frozenset({"tests", "checks", "acceptance", "artifacts", "reviewer", "review_note", "evidence"})


def _contract_value(doc: dict, key: str):
    """`doc[key]`, or the `Task` model's own default for an absent one — so a patch that resends a field's
    schema default (`checks: []` on a document that never had a `checks` key at all) reads as "no change", the
    same as resending a value that IS on disk. Comparing raw `.get(k)` pairs made "the key is present" part of
    the diff by accident: a document with no `checks` key reads `None`, never equal to an explicitly-sent `[]`,
    even though both mean exactly the same contract."""
    if key in doc:
        return doc[key]
    field = Task.model_fields[key]
    return field.default_factory() if field.default_factory is not None else field.default


def _contract_fields_changed(doc: dict, before: dict) -> list[str]:
    """Sorted CONTRACT_FIELDS keys whose normalised value actually differs between the two documents — the one
    answer both `_bump_contract_rev` (does the counter move) and `patch_task` (is this write a no-op at all)
    read, so the two can never disagree about what "changed" means."""
    return sorted(k for k in CONTRACT_FIELDS if _contract_value(doc, k) != _contract_value(before, k))


def _bump_contract_rev(doc: dict, before: dict) -> None:
    """The one function that moves `contract_rev`: every writer of a CONTRACT_FIELDS value calls this last, after
    its own mutation — `_apply_patch`/`_refresh_contract` (the patch/seed-refresh path), and the one writer that
    sets a contract field without going through either, named at its own call site rather than through a
    generic chokepoint (`commands.apply_job`'s `cost_category`) — nowhere else bumps it by hand. Distinct from
    `rev`, which `store.update` bumps on every write including a status
    change, an attempt entry or a note (`rev` answers "did this document move"); `contract_rev` answers "did the
    brief move", and only a real value change in CONTRACT_FIELDS counts, each side read through
    `_contract_fields_changed`/`_contract_value` so an absent key and its own default compare equal.

    When the change touches JUDGED_FIELDS, every live review AND approval of the current delivery digest is
    superseded — exactly as a new delivery digest already supersedes both (`record_delivery`), never only the
    review: the ACCEPT either one recorded was read against a contract that no longer exists, so `_evaluate()`'s
    `not r.superseded`/`not a.superseded` filters (and `review.py`'s own copies of the review one) must stop
    counting it. Each record superseded this way carries `superseded_contract_rev` (the generation that did it)
    and `superseded_fields` (which judged fields moved), so a reader — `packets.prior_round_block`, in
    particular — can say what changed instead of the record going silently blank. Verification is deliberately
    left alone — it re-runs the CURRENT checks against the delivered bytes every time a digest is verified, so a
    contract edit cannot make a stale verification wrong, only a stale review's or approval's reading of it."""
    changed = _contract_fields_changed(doc, before)
    if not changed:
        return
    doc["contract_rev"] = int(doc.get("contract_rev") or 1) + 1
    judged_changed = sorted(set(changed) & JUDGED_FIELDS)
    if judged_changed:
        d = doc.get("delivery") or {}
        digest = d.get("digest")
        for r in d.get("reviews") or []:
            if r.get("digest") == digest and not r.get("superseded"):
                r["superseded"] = True
                r["superseded_contract_rev"] = doc["contract_rev"]
                r["superseded_fields"] = judged_changed
        for a in d.get("approvals") or []:
            if a.get("digest") == digest and not a.get("superseded"):
                a["superseded"] = True
                a["superseded_contract_rev"] = doc["contract_rev"]
                a["superseded_fields"] = judged_changed


def _job_writer_errors(actor: str, job_value: dict) -> list[str]:
    """The owner (`gates.is_owner_actor`: the CLI's `owner`, the Control Center's
    `owner-ui`, or any `owner-<channel>`) may write any job block, including a literal `argv`; a plan may write
    only a template id and typed params (RF-04); nothing else may write one at all."""
    if gates_mod.is_owner_actor(actor):
        return []
    if actor == "plan":
        extra = set(job_value) - {"template", "params"}
        if extra:
            return [f"a plan may set job.template and job.params only, not {', '.join(sorted(extra))}"]
        return []
    return [f"actor {actor!r} may not write a job block; only the owner or a plan may"]


def _write_job(layout: Layout, doc: dict, job_value: dict | None, actor: str) -> None:
    """The one chokepoint that sets `doc['job']` from a writer-controlled value, under the rule above: every write
    path whose job is the writer's own literal choice goes through here — a created row (`check_new`, which every
    `create()` and the queued `task.create` reach), a seed's create and refresh branches, a patch and
    `task.set_job`. A plan's own `set_job` effect (`plans._effect_set_job`) is not routed through this: its shape
    (an adapter inherited from the existing job or the template, never the writer's own choice) is pre-vetted by
    RF-04 at promotion time and is not the literal value this function judges.

    The block this write ends up carrying is preflighted here, once, against
    exactly what is about to be stored -- never left for the gate to discover wrong at the first launch."""
    errors = _job_writer_errors(actor, job_value or {})
    if errors:
        raise TaskError("; ".join(errors))
    doc["job"] = dict(job_value) if job_value else None
    if doc["job"] is not None:
        from . import preflight as preflight_mod
        preflight_mod.attach(layout, doc)


def job_schema_problems(layout: Layout, job) -> tuple[list[str], list[str]]:
    """(errors, warnings) for one already-typed `Job`'s adapter-specific keys: an
    unknown key is refused when `job.adapter` declared a schema through `registry.job_schema()`, and is only ever
    a warning when it did not — so a plugin written before this release still works unchanged."""
    if job is None or not job.adapter:
        return [], []
    extra = job.model_extra or {}
    if not extra:
        return [], []
    from . import plugins as plugins_mod
    reg = plugins_mod.load(layout)
    schema = reg.job_schemas.get(job.adapter)
    if schema is None:
        return [], [f"job for adapter {job.adapter!r} carries {', '.join(sorted(extra))}, which no schema "
                    f"declares (registry.job_schema); kept, but check for a misspelled key"]
    unknown = set(extra) - set(schema.model_fields)       # refused whatever the schema's own `extra` setting is
    if unknown:
        return [f"job for adapter {job.adapter!r} carries {', '.join(sorted(unknown))}, not declared by its "
                f"job_schema ({', '.join(sorted(schema.model_fields)) or 'no keys'})"], []
    try:
        schema.model_validate(extra)
    except ValidationError as exc:
        return [f"job for adapter {job.adapter!r}: {exc}"], []
    return [], []


class TaskError(ValueError):
    pass


def ownership_errors(tasks: Iterable[Task], layout: Layout | None = None) -> list[str]:
    """A task whose delivery runs on a model lane must say what it owns — explicit roots, or `["."]` for
    exclusive mode. Applied to tasks being created or imported — this has refused one lacking it since 1.0.0, so
    below the supported upgrade floor (2.0.0, docs/UPDATING.md) there is nothing left that could still lack it —
    and the runtime (supervisor.gate) treats a record without it as exclusive regardless."""
    from . import scheduler                      # local: scheduler imports this module
    return [f"{t.id}: a {scheduler.adapter_name(t, layout)} task must declare owned_paths (explicit roots, or ['.'] for exclusive mode)"
            for t in tasks if scheduler.writing_lane(t, layout) and not t.owned_paths]


# ------------------------------------------------------------------ loading

def path_for(layout: Layout, task_id: str) -> Path:
    return layout.tasks / f"{task_id}.yaml"


def load(layout: Layout, task_id: str) -> Task:
    p = path_for(layout, task_id)
    if not p.exists():
        raise TaskError(f"no such task {task_id}")
    try:
        doc = store.read(p)
    except Exception as exc:
        raise TaskError(f"{task_id}: unreadable: {exc}") from exc
    try:
        return Task.model_validate(doc)
    except ValidationError as exc:
        raise TaskError(f"{task_id}: {exc}") from exc


# Last error per (project root, file name), so a file that keeps failing is logged once, not on every load --
# the same dedup render.py's _guarded already uses for a failing view.
_last_task_error: dict[tuple[str, str], str] = {}


def _report_unreadable(layout: Layout, path: Path, exc: Exception) -> None:
    msg = f"{type(exc).__name__}: {exc}"[:300]
    key = (str(layout.root), path.name)
    if _last_task_error.get(key) != msg:
        _last_task_error[key] = msg
        log(layout, "task_unreadable", "loop", path=path.name, error=msg)
    from . import inbox as inbox_mod  # local: inbox imports this module
    try:
        inbox_mod.create(layout, for_role="owner", subject=f"Task file unreadable: {path.name}",
                         summary=f"{path.name} could not be loaded and is skipped: {msg}", kind="question",
                         from_="loop", dedup_key=f"unreadable_task:{path.name}")
    except inbox_mod.InboxFull:
        pass


# The current loop turn's own in-memory copy of the store: while active, load_all() returns a snapshot of
# this dict instead of re-parsing every task file, and _update() keeps it in step with every write this turn makes,
# so a step that reads a task an earlier step of the SAME turn changed sees the change. None outside a turn (the
# CLI, a UI request, a test that never opens one): every caller there still gets a real, fresh scan.
_TURN_SNAPSHOT: contextvars.ContextVar[dict[str, Task] | None] = contextvars.ContextVar("supervisor_turn_tasks", default=None)


@contextlib.contextmanager
def turn_snapshot(tasks: dict[str, Task]):
    """Hold `tasks` (already loaded) as the store for every `load_all()` call made inside the block, in this
    thread, kept current by `_update()`. One loop turn opens this once, after its own single real load (`once()`);
    nothing inside the block pays for a second one."""
    token = _TURN_SNAPSHOT.set(tasks)
    try:
        yield
    finally:
        _TURN_SNAPSHOT.reset(token)


# A parse shared by every caller in the process, not only one turn's own snapshot: keyed by path, kept only
# while a file's size and mtime match the stamp it was parsed at. A Control Center request that follows an
# unchanged file pays for a stat, not a re-parse; the loop's own once-per-turn scan benefits the same way.
# Unbounded for the life of the process, same tradeoff `ui.live`'s own fingerprint cache already makes — a finished
# task's file stops changing, so this never grows faster than the store itself. An index that forgets a task once
# it is COMPLETE is a separate, larger change.
_PARSE_CACHE: dict[str, tuple[tuple[int, int], Task]] = {}
_PARSE_CACHE_LOCK = threading.Lock()


def _cached_task(p: Path) -> tuple[Task | None, Exception | None]:
    """(the parsed Task, None) or (None, the exception) for `p`, reusing `_PARSE_CACHE` while its stamp (mtime,
    size) has not moved. Raises OSError straight through (a vanished file mid-scan: the caller already handles
    that for its own glob)."""
    st = p.stat()
    stamp = (st.st_mtime_ns, st.st_size)
    key = str(p)
    with _PARSE_CACHE_LOCK:
        hit = _PARSE_CACHE.get(key)
    if hit and hit[0] == stamp:
        return hit[1], None
    try:
        t = Task.model_validate(store.read(p))
    except Exception as exc:                     # noqa: BLE001 - one bad file must never stop the loop
        return None, exc
    with _PARSE_CACHE_LOCK:
        _PARSE_CACHE[key] = (stamp, t)
    return t, None


def _scan_disk(layout: Layout) -> dict[str, Task]:
    """The real glob and parse: every task file read and validated once (reusing `_PARSE_CACHE` for one that has
    not changed). The only place `load_all()` actually touches the store — called once per turn_snapshot()
    block, never from inside one."""
    out = {}
    for p in sorted(layout.tasks.glob("*.yaml")):
        try:
            t, parse_exc = _cached_task(p)
        except OSError as stat_exc:
            _report_unreadable(layout, p, stat_exc)
            continue
        if parse_exc is not None:
            _report_unreadable(layout, p, parse_exc)
            continue
        out[t.id] = t
    return out


def load_all(layout: Layout) -> dict[str, Task]:
    """Every task that parses and validates. A file that does not is skipped, not raised: it is reported
    once (`_report_unreadable`) and left out of the graph, so a dependent's `unmet_dependency` falls through to
    `load()` and reports it as "<id> (unreadable)" rather than treating it as done. Use `unreadable()` for a view
    that must show the skipped file, not merely work around it.

    Inside an active `turn_snapshot()`, this returns a fresh dict copy of the shared snapshot instead of
    re-scanning the store: one loop turn calls nine functions that each used to load_all() on their own,
    parsing 365 files nine times over."""
    snap = _TURN_SNAPSHOT.get()
    return dict(snap) if snap is not None else _scan_disk(layout)


def unreadable(layout: Layout) -> dict[str, str]:
    """The task files `load_all` is currently skipping, as {file stem: short error} — for a page that must show a
    broken file as such. Shares `_PARSE_CACHE` with `load_all`/`_scan_disk`: called right after it (as
    `overview_context` does), this costs a stat per file, not a second parse of all 365."""
    out = {}
    for p in sorted(layout.tasks.glob("*.yaml")):
        try:
            _, parse_exc = _cached_task(p)
        except OSError as stat_exc:
            out[p.stem] = f"{type(stat_exc).__name__}: {stat_exc}"[:300]
            continue
        if parse_exc is not None:
            out[p.stem] = f"{type(parse_exc).__name__}: {parse_exc}"[:300]
    return out


def validate_graph(tasks: dict[str, Task]) -> list[str]:
    errors = []
    for t in tasks.values():
        for d in t.depends_on:
            if d not in tasks:
                errors.append(f"{t.id}: unknown dependency {d}")
            elif tasks[d].phase > t.phase:
                errors.append(f"{t.id}: depends on later-phase task {d}")
    seen: dict[str, int] = {}

    def visit(n, stack):
        if n in stack:
            errors.append(f"dependency cycle through {n}")
            return
        if seen.get(n):
            return
        for m in tasks[n].depends_on if n in tasks else []:
            visit(m, stack | {n})
        seen[n] = 1

    for n in tasks:
        visit(n, set())
    return errors


# {name}, stage1..stage6, JOB-1xx, P3-xx, round_N: shorthand a person reads — usually, but not always, never a file
# that will exist (`out/xx.json` and `round_N_results.txt` are legal names), so these are warnings, not refusals
_PLACEHOLDER = re.compile(r"[{}]|\.\.(?!/)|(?<![A-Za-z])[0-9]*xx(?![A-Za-z])|_N(?![A-Za-z0-9])")
# characters no file name can hold on Windows (`<id>` is the usual placeholder); `*?` are globs, `:` is checked as a drive
_ILLEGAL = re.compile(r'[<>"|\x00-\x1f]')


def _matches_on_disk(root: Path | None, a: str) -> bool:
    if root is None:
        return False
    try:
        if any(c in a for c in "*?["):
            return any(p.is_file() for p in root.glob(a))
        return (root / a).is_file()
    except (OSError, ValueError):
        return False


def _normalised_top_segments(rel: str) -> list[str]:
    """`rel` split on either separator, with a leading `./` segment dropped and the first remaining segment
    case-folded: on this project's own platform (Windows, case-insensitive paths) `./secrets/key.txt` and
    `Secrets/key.txt` name the same top-level folder `secrets/key.txt` does, so the refusal below must read a
    path the way the platform does rather than the way a contract happened to spell it. Only the first segment
    is folded — `state/decisions/` vs `state/Decisions/` is not this rule's concern."""
    segs = re.split(r"[\\/]", rel)
    if segs and segs[0] == ".":
        segs = segs[1:]
    if segs:
        segs = [segs[0].casefold(), *segs[1:]]
    return segs


def _store_scope_allowed(rel: str) -> bool:
    """True for anything not under `state/`, and for the one shape a contract may declare there: a decision
    record under `state/decisions/`, or a seed file sitting directly at the store root
    (`state/<name>_seed.yaml`). A bare `state/decisions/` names the folder itself, not a record in it, so it is
    not this shape either. Shared by `protected_scope_problems` (`owned_paths` and `artifacts` both,
    refused) and `artifact_problems` (`artifacts` only, where a path outside this one shape is refused as a run's
    own evidence rather than a deliverable) so the two checks agree about the same path."""
    segs = _normalised_top_segments(rel)
    if not segs or segs[0] != "state":
        return True
    decision_record = len(segs) >= 3 and segs[1] == "decisions" and segs[-1] != ""
    root_seed = len(segs) == 2 and segs[1].endswith("_seed.yaml")
    return decision_record or root_seed


def artifact_problems(tasks: Iterable[Task], root: Path | None = None) -> tuple[list[str], list[str]]:
    """(errors, warnings) for artifact entries. loop._expand_artifacts reads each entry as a file path relative to the
    root, or a glob when it contains *?[.

    Errors — structurally no file can ever satisfy the entry, so it would fail every delivery forever and a new or
    re-imported contract carrying one is refused: empty or padded entries, absolute or escaping paths, directories
    ("cycle_N/", or with `root` an existing directory), characters no file name can hold ("<id>"), and a path under
    `runs/` or under `state/` outside the one shape `_store_scope_allowed` permits — the loop keeps both as a
    run's own evidence and never as a deliverable, so no artifact entry there can ever be satisfied.

    Warnings — the spelling looks like prose or a placeholder ("renders thumbnails", "stage1..stage6", "JOB-1xx",
    "round_N") but is a legal file name, and real projects do name files "Final Report.md" or "out/xx.json". The
    contract is accepted and the warning returned to the caller; an entry that already matches a file under `root`
    raises none.

    The traversal segment is split on either separator (`re.split`, not `Path(a).parts`), the same reading
    `owned_path_problems` gives a patched write scope: a `\\`-joined entry (`..\\x`) is one literal path
    component to `pathlib.Path` on a POSIX worker, so the `..` segment it hides would otherwise pass there and
    only there."""
    errors, warnings = [], []
    for t in tasks:
        for a in t.artifacts:
            why = None
            if not a or a != a.strip():
                why = "is empty or has leading/trailing whitespace"
            elif a.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", a) or ".." in re.split(r"[\\/]", a):
                why = "must be a path relative to the project root"
            elif a.endswith(("/", "\\")) or (root is not None and not any(c in a for c in "*?[")
                                                and (root / a).is_dir()):
                why = "is a directory — list its files or a glob such as dir/*"
            elif a.startswith("runs/") or (a.startswith("state/") and not _store_scope_allowed(a)):
                why = ("is under runs/ or state/ (outside state/decisions/ or a seed file at the store root) — "
                       "a run's evidence, never a deliverable")
            elif _ILLEGAL.search(a):
                why = "has a placeholder or a character no file name can hold (<...>, \", |) — use a glob such as out/*/summary.json"
            if why:
                errors.append(f"{t.id}: artifact {a!r} {why}")
                continue
            if _matches_on_disk(root, a):
                continue
            if any(ch.isspace() for ch in a):
                warnings.append(f"{t.id}: artifact {a!r} contains spaces — fine for a real file name; if it is a "
                                "description, name the file or a glob instead")
            elif _PLACEHOLDER.search(a):
                warnings.append(f"{t.id}: artifact {a!r} looks like a placeholder ({{...}}, a..b, xx, _N) — fine if "
                                "that is the real file name; otherwise use a glob such as S[1-6].yaml")
    return errors, warnings


def owned_path_problems(tasks: Iterable[Task]) -> list[str]:
    """Errors for an `owned_paths` entry outside the project root — the write
    scope a model-lane job is dispatched with, so an entry a created task declares above the root would hand that
    job a write scope `verify.contained` never bounds to the tree. `EXCLUSIVE` ("."), meaning the whole tree, is
    not a path to resolve and is never flagged. Checked wherever a writer sets `owned_paths`: `check_new` (create
    time, both writers it serves), `patch_task` and `import_seed`'s own create and update branches alike — the
    three owner routes a contract's scope can ever move through — and `plans._monotonicity_refusals` for a
    patched value no existing scope of the task's own could already bound. A row already on disk keeps loading
    regardless of what its `owned_paths` says, same as `artifacts` — this is a write-time rule, never a
    load-time one.
    The traversal segment is split on either separator (`re.split`, not `Path(p).parts`): a `\\`-joined entry
    (`..\\x`) is one literal path component to `pathlib.Path` on a POSIX worker, so the `..` segment it hides
    would otherwise pass there and only there."""
    errors = []
    for t in tasks:
        for p in t.owned_paths:
            if p == EXCLUSIVE:
                continue
            if p.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", p) or ".." in re.split(r"[\\/]", p):
                errors.append(f"{t.id}: owned_paths {p!r} must be a path relative to the project root")
    return errors


def protected_scope_problems(tasks: Iterable[Task]) -> list[str]:
    """Errors for an `owned_paths` or `artifacts` entry naming a path no contract may claim: anywhere under the
    secrets folder or the version-control folder (never a deliverable, never even visible to verification — a
    write there must be refused outright, not merely kept off the allow-list), or under the store outside the
    one shape a contract may legitimately declare there: a decision record under `state/decisions/`, or a seed
    file directly at the store root (`state/<name>_seed.yaml`). Every other path under the store is runtime
    state a command writes, never a contract's own scope. The traversal segment is split on either separator,
    the same reading `owned_path_problems` gives a patched write scope, so a `\\`-joined entry hides nothing a
    POSIX worker would otherwise miss; the first segment is read the way this platform reads it too — a leading
    `./` and a differing case name the same folder here, so `./secrets/key.txt` and `Secrets/key.txt` are refused
    exactly as `secrets/key.txt` is. Checked wherever a contract is created or changed: `check_new` and
    `import_seed`'s own create and update branches."""
    errors = []
    for t in tasks:
        for field, entries in (("owned_paths", t.owned_paths), ("artifacts", t.artifacts)):
            for p in entries:
                segs = _normalised_top_segments(p)
                top = segs[0] if segs else ""
                if top == "secrets":
                    errors.append(f"{t.id}: {field} {p!r} is under the secrets folder — credentials are never a "
                                  f"contract's deliverable or write scope")
                elif top == ".git":
                    errors.append(f"{t.id}: {field} {p!r} is under the version-control folder — no contract may "
                                  f"own version history")
                elif top == "state" and not _store_scope_allowed(p):
                    errors.append(f"{t.id}: {field} {p!r} is under the store outside the one shape a "
                                  f"contract may declare there — a decision record under state/decisions/, "
                                  f"or a seed file directly at the store root")
    return errors


_WARNED_SCOPE_FOLDERS = ("config", "runs")


def _scope_warning_hit(p: str) -> bool:
    if p in (EXCLUSIVE, "*"):
        return True
    return re.split(r"[\\/]", p)[0] in _WARNED_SCOPE_FOLDERS


_SCOPE_WARNING_TAIL = "review what this contract can reach before accepting it"


def _protected_scope_warning(t: Task) -> str | None:
    """One warning, naming the first matching entry, for a contract whose `owned_paths` or `artifacts` cover the
    configuration folder, the run folder, or the whole root (declared as `.` or `*`): each is legitimate and in
    routine use, but each also reaches the project's own configuration or an attempt's own run directory, which
    is worth a human's look before the import is accepted. Warning, never an error, and at most one per
    contract regardless of how many entries match."""
    for field, entries in (("owned_paths", t.owned_paths), ("artifacts", t.artifacts)):
        for p in entries:
            if _scope_warning_hit(p):
                return (f"{t.id}: {field} {p!r} covers the project's configuration, an attempt's run directory, "
                       f"or the whole root — {_SCOPE_WARNING_TAIL}")
    return None


def is_protected_scope_warning(message: str) -> bool:
    """True for the one `contract_warnings` entry that must never be promoted to a plan refusal: the warning for
    a scope covering the configuration folder, the run folder, or the whole root. Every other entry
    `contract_warnings` returns names something that would actually park or fail the task, which is what a
    plan's own RF-18 exists to refuse (`plans.py`'s two call sites); this one is a human's own judgement call on
    an otherwise legal contract and must stay a warning on every route, including the plan one."""
    return message.endswith(_SCOPE_WARNING_TAIL)


NEW_ROW_STATUSES = frozenset({TaskStatus.NOT_STARTED.value, TaskStatus.READY.value, TaskStatus.BLOCKED.value})


def _new_row_status_errors(task_id: str, status) -> list[str]:
    """A brand-new row — a queued create or a seed row for an id that does not exist yet — may only be born at
    one of the three statuses that name a graph fact already true at creation (no unmet dependency; an owner
    hold): every other value is reached only once real work has happened (a delivery, a review, an owner's
    force), so a row born there would hand its dependents eligibility nothing was built for. Checked wherever a
    row is created: `check_new` (both its callers) and `import_seed`'s own create branch."""
    if status is None:
        return []
    value = getattr(status, "value", status)
    if value in NEW_ROW_STATUSES:
        return []
    return [f"{task_id}: a new task's status must be one of {sorted(NEW_ROW_STATUSES)}, not {value!r}"]


def _clear_runtime_blocks(doc: dict) -> dict:
    """A brand-new row never keeps whatever a create command or a seed row sent for the blocks only real work
    populates: a document built from a whole task (`Task.model_dump()`) names every field, these included, and
    a row with no history yet has nothing of its own to say about any of them."""
    doc.update({"delivery": {}, "history": [], "forced": None, "held": None, "counters": {}})
    return doc


def contract_warnings(tasks: Iterable[Task], layout: Layout) -> list[str]:
    """What a contract asks that the project cannot give, though the contract itself is valid (1.13.0):
    - an `owner_role` or a `reviewer` that config/routing.yaml does not configure (only when it configures roles);
    - one that is inactive (`active: false`), which parks the task until the role is activated;
    - a role whose routing entry declares a non-empty `result_kinds` (the one documented permission this
      project enforces) and would be asked to produce a kind outside it — the owner_role's own `job.result_kind`
      (default `delivery`), or `review` for a reviewer, which every reviewer dispatch produces regardless of the
      task (`review.py`'s own job spec) — a role with no `result_kinds` key at all, or `result_kinds: []`, is not
      checked (the shipped `owner` and `conversation` entries use `[]` for a lane whose adapter is `human`, or
      whose own job always sets a non-document `result_kind`, so there is no result document to hold to a list);
    - a check command outside `verification.allowed_test_commands`, which would fail only at verification;
    - a `job` whose adapter, or whose python `fn`, neither the framework nor a plugin's manifest provides, which
      would fail only when it ran. No plugin is set up for this (`_registered_lanes`).
    Warnings, not errors: a project whose seed already holds one keeps importing."""
    from . import gate, verify
    roles = gate.routing_doc(layout).get("roles")
    roles = roles if isinstance(roles, dict) else {}
    allowed = verify.allowed_test_commands(layout)
    out = []
    loaded = None
    for t in tasks:
        job = t.job
        if job is not None and job.adapter:
            if loaded is None:
                loaded = _registered_lanes(layout)
            lanes, python_jobs, unloaded = loaded
            if job.adapter not in lanes:
                out.append(f"{t.id}: job adapter {job.adapter!r} is not a registered lane{unloaded}; the job "
                           f"would fail when it ran")
            elif job.adapter == "python" and (job.fn or "noop") not in python_jobs:
                out.append(f"{t.id}: job fn {job.fn!r} is not a registered python job{unloaded}; the job "
                           f"would fail when it ran")
        named = [("owner_role", t.owner_role)] + [("reviewer", r) for r in t.reviewer]
        for field_name, role in named:
            if not role:
                continue
            if roles and role not in roles:
                out.append(f"{t.id}: {field_name} {role!r} is not a role in config/routing.yaml; the task would wait "
                           f"for it forever")
            elif gate.role_inactive(layout, role):
                out.append(f"{t.id}: {field_name} {role!r} is inactive (routing.yaml roles.{role}.active: false); "
                           f"the task waits until it is activated")
            else:
                entry = roles.get(role) if isinstance(roles, dict) else None
                permitted = entry.get("result_kinds") if isinstance(entry, dict) else None
                if isinstance(permitted, list) and permitted:
                    expected = "review" if field_name == "reviewer" else ((job.result_kind if job else None) or "delivery")
                    if expected not in permitted:
                        out.append(f"{t.id}: {field_name} {role!r} would produce a {expected!r} result, outside "
                                   f"routing.yaml roles.{role}.result_kinds {permitted!r}")
        out += _reviewer_independence_warnings(t, layout)
        for check in t.checks:
            if not verify.permitted(check.command, allowed):
                out.append(f"{t.id}: check {check.command!r} is not in verification.allowed_test_commands; "
                           f"verification would refuse it")
        scope_warning = _protected_scope_warning(t)
        if scope_warning:
            out.append(scope_warning)
    return out


def _reviewer_independence_warnings(t: Task, layout: Layout) -> list[str]:
    """A reviewer is meant to judge another role's delivery, not stand in for it: a warning (never a refusal, a
    project may accept the risk) when a reviewer role names the owner_role itself, and again when a reviewer
    role is distinct by name but configured (routing.yaml roles.<role>.adapter/model, defaulted the same way a
    dispatch resolves them) onto the very same adapter and model as the owner_role — a plain string match on
    the two roles' own configuration, not a live dispatch resolution, so it costs nothing and needs no capacity
    check at import or create time. The adapter/model comparison is limited to the agent lanes (MODEL_LANES):
    every other lane (`python`, `process`, `human`, ...) shares `role_profile`'s own model default regardless
    of what it runs, which would make an ordinary deterministic role and an ordinary reviewer role collide on
    a "model" neither one reads."""
    if not t.owner_role or not t.reviewer:
        return []
    from . import gate
    from .adapters.claude_cli import role_profile
    out = []
    owner_prof = role_profile(layout, t.owner_role)
    for r in t.reviewer:
        if r == t.owner_role:
            out.append(f"{t.id}: reviewer {r!r} is also the owner_role — not independent of the work it judges")
            continue
        r_prof = role_profile(layout, r)
        same = (r_prof.get("adapter"), r_prof.get("model")) == (owner_prof.get("adapter"), owner_prof.get("model"))
        if same and owner_prof.get("adapter") in gate.MODEL_LANES and r_prof.get("adapter") in gate.MODEL_LANES:
            out.append(f"{t.id}: reviewer {r!r} resolves to the same adapter and model as owner_role "
                       f"{t.owner_role!r} — not independent of the work it judges")
    return out


def _registered_lanes(layout: Layout) -> tuple[set[str], set[str], str]:
    """The adapter and python job names the framework registers, plus those each configured plugin's manifest
    declares (`provides`, which G5 holds to what its setup() registers), and a note for the warning naming any
    plugin whose names could not be read. Import-free: no plugin is set up, so `task import --dry-run` and
    `supervisor check` write nothing."""
    from . import plugins
    lanes, python_jobs = plugins._built_in("adapters"), plugins._built_in("python_jobs")
    unread = []
    found = plugins.approval(layout)
    for name, _required in found.entries:
        m = found.finds[name].manifest
        if name in found.refused or m is None:
            unread.append(name)
            continue
        lanes |= set(m.provides.get("adapters", ()))
        python_jobs |= set(m.provides.get("python_jobs", ()))
    note = (f" (not checked against {', '.join(sorted(unread))}: no usable manifest, see `supervisor doctor`)"
            if unread else "")
    return lanes, python_jobs, note


def unmet_dependency(layout: Layout, task: Task, tasks: dict[str, Task] | None = None) -> str | None:
    """The first entry of `task.depends_on` that is not COMPLETE, as "<id> (<status>)" — what the launch gate
    refuses a dispatch with while the work this task depends on is unfinished. A dependency
    this project has no task for is reported as "<id> (missing)", and one whose file exists but `load_all` skipped
 as "<id> (unreadable)", so a task waiting on a broken file stays waiting rather than being released as
    though the dependency did not exist. `tasks` is an optional preloaded graph (`eligible()`'s own cache); without
    it each dependency is loaded from disk."""
    for dep_id in task.depends_on:
        dep = (tasks or {}).get(dep_id)
        if dep is None:
            try:
                dep = load(layout, dep_id)
            except TaskError:
                return f"{dep_id} (unreadable)" if path_for(layout, dep_id).exists() else f"{dep_id} (missing)"
        if dep.status != TaskStatus.COMPLETE:
            return f"{dep_id} ({dep.status.value})"
    return None


def eligible(layout: Layout, tasks: dict[str, Task] | None = None) -> list[Task]:
    tasks = tasks or load_all(layout)
    gate_data = gates_mod.load(layout)
    out = [t for t in tasks.values()
           if t.status in (TaskStatus.NOT_STARTED, TaskStatus.READY)
           and unmet_dependency(layout, t, tasks) is None
           and gates_mod.phase_open(layout, t.phase, gate_data)]
    return sorted(out, key=lambda t: (-t.priority, t.phase, t.id))


def current_phase(tasks: dict[str, Task]) -> int:
    """The lowest phase with a task still open. COMPLETE and CANCELLED both close a task, so a cancelled leftover
    never holds the project in an earlier phase; once every task is closed it is the last phase that had tasks."""
    open_phases = [t.phase for t in tasks.values() if t.status not in TERMINAL]
    return min(open_phases, default=max((t.phase for t in tasks.values()), default=0))


def active(tasks: dict[str, Task]) -> list[Task]:
    """The tasks that count towards progress: every task except the CANCELLED ones."""
    return [t for t in tasks.values() if t.status != TaskStatus.CANCELLED]


_DOCUMENT_ONLY_SUFFIXES = frozenset({".md", ".txt", ".rst"})


def _document_only(doc: dict) -> bool:
    """A task whose declared `artifacts` are all documents and which adds no executable `checks`:
    the common planning/record task dispatched on a model lane, where
    the pydantic default (`evidence: auto`) demands a command the moment its own prose `tests` say anything —
    most reported "no test evidence" failures were exactly this shape."""
    artifacts = doc.get("artifacts") or []
    if doc.get("checks") or not artifacts:
        return False
    return all(Path(str(a)).suffix.lower() in _DOCUMENT_ONLY_SUFFIXES for a in artifacts)


def _default_evidence(doc: dict) -> dict:
    """A seed or a direct `create()` row that never mentions `evidence` gets the document-only default (step
    13) instead of silently inheriting `auto`; a row that does name it is never touched here."""
    if "evidence" not in doc and _document_only(doc):
        doc["evidence"] = "review"
    return doc


def check_new(layout: Layout, doc: dict, combined: dict[str, Task] | None = None,
              actor: str = "system") -> tuple[dict, list[str], list[str]]:
    """(the stored document, errors, warnings) for a task `create()` would add: the contract (pydantic), the graph
    with it in place, its ownership and its artifacts; `contract_warnings` stay warnings. `combined` (default: the
    store) is the graph to check it against, so a caller that changes another task in the same step
    (diagnosis.ingest's dependency) checks the graph as it will be. Raises ValidationError on a bad contract.

    A created row's `job` is the writer's own literal choice exactly like a refreshed or patched one, so it takes
    the same two checks here and nowhere else: `_write_job` for who may write it (`actor` is
    whoever asked for the create, and a caller that names none asserts no authority) and `job_schema_problems`
    for the adapter's own keys. A caller whose document may not name a job at all (a plan's `create_task`,
    restricted by its own field list — the only path a diagnosis reaches this through, since 2.9.0) never
    reaches either, and an empty one is not a write: a document built from a whole task (`Task.model_dump()`
    names every declared field) says nothing about what the row runs.

    A whole-task document names the runtime fields too (`status`, `delivery`, `history`, `forced`, `held`,
    `counters`): a created row's own `status` is refused outside the three values a brand-new row may carry
    (`_new_row_status_errors`), and the rest are cleared regardless of what the caller sent
    (`_clear_runtime_blocks`) — a document built from a whole task says nothing true about either, since neither
    can exist before the row does."""
    doc = dict(doc)
    status_errors = _new_row_status_errors(doc.get("id", "?"), doc.get("status"))
    doc.setdefault("status", "NOT_STARTED")
    doc.update({"attempts": [], "result": None, "paths": []})
    doc = _clear_runtime_blocks(doc)
    doc = _default_evidence(doc)
    if doc.get("job"):
        _write_job(layout, doc, doc["job"], actor)        # before pydantic: authority first, then the shape
    elif "job" in doc:
        doc["job"] = None
    task = Task.model_validate(doc)                       # fail before touching the graph or the disk
    combined = dict(load_all(layout) if combined is None else combined)
    combined[task.id] = task
    art_errors, warnings = artifact_problems([task], root=layout.root)
    art_errors += owned_path_problems([task])
    art_errors += protected_scope_problems([task])
    art_errors += status_errors
    warnings += contract_warnings([task], layout)
    job_errors, job_warnings = job_schema_problems(layout, task.job)
    art_errors += job_errors
    warnings += job_warnings
    from . import needs as needs_mod
    needs_errors, needs_warnings = needs_mod.write_check(layout, task)
    art_errors += needs_errors
    warnings += needs_warnings
    return doc, validate_graph(combined) + ownership_errors([task], layout) + art_errors, warnings


def create(layout: Layout, doc: dict, actor: str = "system") -> dict:
    """Add a task that is not in the seed (probes, owner-added work, Control Center conversions). Validated like
    the seed, `job` included (`check_new`, under the writer-authority rule); an existing id is a
    no-op, so a retried command (or a second click) is never a duplicate."""
    doc = dict(doc)
    path = path_for(layout, doc["id"])
    if path.exists():
        return {"skipped": "exists", "id": doc["id"]}
    doc, errors, warnings = check_new(layout, doc, actor=actor)
    if errors:
        raise TaskError("; ".join(errors))
    written = store.write_new(path, doc)
    _sync_turn_snapshot(Task.model_validate(written))     # a task created mid-turn must be visible inside it too
    log(layout, "task_created", actor, task=doc["id"], **({"warnings": warnings} if warnings else {}))
    out = {"id": doc["id"], "status": doc["status"]}
    if warnings:
        out["warnings"] = warnings
    return out


def import_seed(layout: Layout, seed_path: Path, update_ids: Iterable[str] = (), create: bool = True,
                actor: str = "cli", dry_run: bool = False) -> dict:
    """Create tasks that do not exist yet (unless `create` is False); refresh only the named tasks' contract fields.
    Idempotent. Runs in-process for the CLI when no supervisor is live, and as the `task.import` command otherwise.

    Validates the graph exactly as it will read once this call returns: a row this call does not create
    or refresh keeps its STORED contract for validation, never the seed's version of it — a seed cannot pass only
    because of a row it will not actually write. Current contract rules (artifacts, ownership, routing warnings)
    apply only to rows this call creates or changes, so an old row that predates a rule added since it was written
    is neither refused nor warned about just for being named in the seed. All or nothing: every row is validated
    before any row is written. `job` is a contract field too: a created row carries
    it like any other field; a seed row updating an existing task carries a job change only when `actor` is the
    owner's — anything else (a plan never imports a seed) is refused, named in `TaskError`, not silently dropped.

    `dry_run` runs the same validation and reports what would be created and updated, writing and logging
    nothing — safe while a supervisor runs."""
    seed = yaml.safe_load(Path(seed_path).read_text(encoding="utf-8"))["tasks"]
    update_ids = set(update_ids)
    existing = load_all(layout)
    resulting = dict(existing)            # the real graph this call will leave on disk, built up below
    changed: list[Task] = []              # rows being created or refreshed: only these take current contract rules
    new_docs: dict[str, dict] = {}        # id -> the document a create() would write
    cleared_checks: list[tuple[dict, dict]] = []   # (before_raw, seed row) for each updated row's needs_cleared check
    created, updated, untouched, ignored = [], [], [], []
    new_row_errors: list[str] = []        # a brand-new row's own status, refused exactly like check_new's own rule

    for t in seed:
        tid = t["id"]
        if tid not in existing:
            if not create:
                ignored.append(tid)
                continue
            doc = dict(t)
            if "job" in doc:
                _write_job(layout, doc, doc["job"], actor)               # the same chokepoint a refresh goes through
            new_row_errors += _new_row_status_errors(tid, doc.get("status"))
            doc.setdefault("status", TaskStatus.NOT_STARTED.value)      # the store keeps the runtime fields explicit
            doc.update({"attempts": [], "result": None, "paths": []})
            doc = _clear_runtime_blocks(doc)
            doc = _default_evidence(doc)
            task = Task.model_validate(doc)                              # fail before touching the graph or the disk
            resulting[tid], new_docs[tid] = task, doc
            changed.append(task)
            created.append(tid)
        elif tid in update_ids:
            before_raw = dict(store.read(path_for(layout, tid)))
            merged = _refresh_contract(layout, dict(before_raw), t, actor)   # validates in memory
            resulting[tid] = Task.model_validate(merged)
            changed.append(resulting[tid])
            cleared_checks.append((before_raw, t))
            updated.append(tid)
        else:
            untouched.append(tid)

    art_errors, warnings = artifact_problems(changed, root=layout.root)
    art_errors += owned_path_problems(changed)
    art_errors += protected_scope_problems(changed)
    art_errors += new_row_errors
    warnings += contract_warnings(changed, layout)
    from . import needs as needs_mod
    for task in changed:
        job_errors, job_warnings = job_schema_problems(layout, task.job)
        art_errors += job_errors
        warnings += job_warnings
        needs_errors, needs_warnings = needs_mod.write_check(layout, task)
        art_errors += needs_errors
        warnings += needs_warnings
    for before_raw, t in cleared_checks:
        warnings += needs_mod.cleared_warning(before_raw, t)
    errors = validate_graph(resulting) + ownership_errors(changed, layout) + art_errors
    if errors:
        raise TaskError("seed invalid: " + "; ".join(errors))   # nothing written

    if not dry_run:
        for tid in created:
            written = store.write_new(path_for(layout, tid), new_docs[tid])
            _sync_turn_snapshot(Task.model_validate(written))
        for t in seed:
            if t["id"] in updated:
                written = store.update(path_for(layout, t["id"]), lambda doc, t=t: _refresh_contract(layout, doc, t, actor),
                                       lock_path=layout.state / ".tasks.lock")
                _sync_turn_snapshot(Task.model_validate(written))
        log(layout, "task_import", actor, created=created, updated=updated, **({"warnings": warnings} if warnings else {}))

    out = {"created": created, "updated": updated, "untouched": untouched, "ignored": ignored}
    if dry_run:
        out["dry_run"] = True
    if warnings:
        out["warnings"] = warnings
    return out


def _refresh_contract(layout: Layout, doc: dict, t: dict, actor: str = "cli") -> dict:
    """Copy the seed's contract fields onto a stored task document and validate the result. Whole-contract
    replace except REFRESH_STICKY_FIELDS: an omitted key elsewhere is cleared, an omitted sticky one is
    left at whatever the document already had. `job` is never cleared by omission either (it is not a
    CONTRACT_FIELDS key at all); when the seed row names one, the writer-authority rule decides
    whether it may be applied."""
    before = dict(doc)
    if "job" in t:
        _write_job(layout, doc, t["job"], actor)
    for k in CONTRACT_FIELDS:
        if k in t:
            doc[k] = t[k]
        elif k not in REFRESH_STICKY_FIELDS:
            doc.pop(k, None)
    _bump_contract_rev(doc, before)
    Task.model_validate(doc)
    return doc


PATCH_FIELDS = frozenset(CONTRACT_FIELDS) | {"add_dependency", "remove_dependency", "job"}


def _apply_patch(layout: Layout, doc: dict, fields: dict, actor: str = "cli") -> dict:
    """Apply one patch's fields onto a stored task document (mutates and returns it, validated): a direct
    CONTRACT_FIELDS assignment, `add_dependency`/`remove_dependency` (an id, or a list) against the document's
    OWN current `depends_on` — never a caller's possibly-stale copy of it, so two concurrent dependency edits
    cannot race each other — or `job`, under the writer-authority rule."""
    before = dict(doc)
    deps = list(doc.get("depends_on") or [])
    for dep in ([fields["add_dependency"]] if isinstance(fields.get("add_dependency"), str)
                else list(fields.get("add_dependency") or [])):
        if dep not in deps:
            deps.append(dep)
    for dep in ([fields["remove_dependency"]] if isinstance(fields.get("remove_dependency"), str)
                else list(fields.get("remove_dependency") or [])):
        if dep in deps:
            deps.remove(dep)
    if "add_dependency" in fields or "remove_dependency" in fields:
        doc["depends_on"] = deps
    if "job" in fields:
        _write_job(layout, doc, fields["job"], actor)
    for k, v in fields.items():
        if k in CONTRACT_FIELDS:
            doc[k] = v
    _bump_contract_rev(doc, before)
    Task.model_validate(doc)
    return doc


def patch_task(layout: Layout, task_id: str, fields: dict, actor: str = "cli") -> dict:
    """Change named contract fields of one existing task without resending the whole contract. Validated
    exactly like a refresh: the graph as it will actually be once this call returns, with current
    contract rules applied only to this one task."""
    bad = set(fields) - PATCH_FIELDS
    if bad:
        raise TaskError(f"{task_id}: patch may set only a contract field, add_dependency, remove_dependency or "
                        f"job, not {', '.join(sorted(bad))}")
    existing = load_all(layout)
    if task_id not in existing:
        raise TaskError(f"no such task {task_id}")
    before_raw = dict(store.read(path_for(layout, task_id)))
    merged = _apply_patch(layout, dict(before_raw), fields, actor)
    task = Task.model_validate(merged)
    combined = dict(existing)
    combined[task_id] = task
    art_errors, warnings = artifact_problems([task], root=layout.root)
    art_errors += owned_path_problems([task])
    warnings += contract_warnings([task], layout)
    job_errors, job_warnings = job_schema_problems(layout, task.job)
    art_errors += job_errors
    warnings += job_warnings
    from . import needs as needs_mod
    needs_errors, needs_warnings = needs_mod.write_check(layout, task)
    art_errors += needs_errors
    warnings += needs_warnings
    warnings += needs_mod.cleared_warning(before_raw, fields)
    errors = validate_graph(combined) + ownership_errors([task], layout) + art_errors
    if errors:
        raise TaskError("patch invalid: " + "; ".join(errors))

    def fn(doc):
        before = dict(doc)
        result = _apply_patch(layout, doc, fields, actor)
        # "job" is outside CONTRACT_FIELDS and always reattaches a fresh preflight (`_write_job`), so a job patch
        # is always a real write; everything else `_apply_patch` can touch (a CONTRACT_FIELDS key, or
        # add_dependency/remove_dependency's effect on `depends_on`, itself a CONTRACT_FIELDS member) is a no-op
        # exactly when `_contract_fields_changed` says so — the same normalised comparison `_bump_contract_rev`
        # already used above, not a second, stricter one: comparing raw dicts here made resending a field's own
        # default (an absent key explicitly set to it) look like a change and write anyway, bumping `rev` even
        # though `contract_rev` correctly did not move.
        if "job" not in fields and not _contract_fields_changed(result, before):
            raise _NoChange()
        return result
    try:
        store.update(path_for(layout, task_id), fn, lock_path=layout.state / ".tasks.lock")
    except _NoChange:
        # Resent fields that match the stored document exactly (a plan or operator replaying the same patch):
        # nothing to write, so neither `rev` nor `contract_rev` moves — the same "nothing to do" idiom
        # `set_status`/`hold` already use.
        out = {"id": task_id}
        if warnings:
            out["warnings"] = warnings
        return out
    log(layout, "task_patch", actor, task=task_id, fields=sorted(fields))
    out = {"id": task_id}
    if warnings:
        out["warnings"] = warnings
    return out




# ------------------------------------------------------------------ logging

_COMMAND: contextvars.ContextVar[dict | None] = contextvars.ContextVar("supervisor_command", default=None)


@contextlib.contextmanager
def command_scope(command_id: str | None):
    """While a queued command's handler runs (commands.apply_all), every log line it writes carries the command's
    id, and the yielded dict counts them: a handler that logged its own event needs no separate generic line."""
    scope = {"id": command_id, "logged": 0}
    token = _COMMAND.set(scope)
    try:
        yield scope
    finally:
        _COMMAND.reset(token)


def log(layout: Layout, event: str, actor: str = "system", **fields):
    """The single append path to state/log.jsonl. Everything a caller supplies is screened here: the log is read
    by the Control Center, quoted into revision packets and committed in projections, so a credential that
    reaches it has effectively left `secrets/`. Redacted, not refused — losing an audit record would be the
    worse failure.

    Named, not asserted in general: `**fields` and everything nested inside them go through `redact_fields()`,
    which also blanks any value long enough to be a credential while the store cannot be enumerated; `actor`
    and `event` go through `screen_log_identity()`, which screens them for literals and patterns but never
    blanks them, so the trail stays readable. `actor` needs it because it is data — `commands.apply_all()`
    reads it from a queued `state/commands/*.json` file. `ts` is this machine's clock and is the one value no
    caller supplies."""
    layout.log.parent.mkdir(parents=True, exist_ok=True)
    cmd = _COMMAND.get()
    if cmd is not None:                       # written while a command runs: carry its id (see command_scope)
        fields.setdefault("command", cmd["id"])
        cmd["logged"] += 1
    record = {"ts": store.now_iso(),
              "actor": policy_mod.screen_log_identity(actor, layout),
              "event": policy_mod.screen_log_identity(event, layout),
              **policy_mod.redact_fields(fields, layout)}
    store.rotate_log(layout.log)                                             # Before, not after — bounded
    store.append_line(layout.log, json.dumps(record, ensure_ascii=False))     # the log's own line endings


# ------------------------------------------------------------------ the rule

def _evaluate(task: Task) -> tuple[TaskStatus, str]:
    """Next status implied by the delivery records of the CURRENT digest (pure function)."""
    d = task.delivery
    if not d.digest:
        return task.status, "no delivery recorded"
    if not d.verification or d.verification.digest != d.digest:
        return task.status, "awaiting verification for the current digest"
    if not d.verification.ok:
        return TaskStatus.FAILED, "verification failed: " + (d.verification.detail or "")
    live = [r for r in d.reviews if r.digest == d.digest and not r.superseded]
    latest = {}
    for r in live:
        latest[r.role] = r
    # Every required role must report before the task leaves WAITING_FOR_REVIEW: short-circuiting on the first
    # role in listed order used to move the task to IN_PROGRESS/BLOCKED the instant that role reported, even
    # though a later-listed role's review had not been dispatched yet — pending() only dispatches for
    # WAITING_FOR_REVIEW tasks, so the round could never complete.
    missing = [role for role in task.reviewer if role not in latest]
    if missing:
        return TaskStatus.WAITING_FOR_REVIEW, f"awaiting review from {', '.join(missing)}"
    blocked = [role for role in task.reviewer if latest[role].verdict == ReviewVerdict.BLOCKED]
    if blocked:
        return TaskStatus.BLOCKED, f"review from {blocked[0]} is BLOCKED"
    failing = [role for role in task.reviewer if latest[role].verdict != ReviewVerdict.ACCEPT]
    if failing:
        return TaskStatus.IN_PROGRESS, f"review from {failing[0]} is {latest[failing[0]].verdict.value}"
    if task.human_approval != HumanApproval.none:
        approvals = [a for a in d.approvals if a.digest == d.digest and not a.superseded]
        if not approvals:
            return TaskStatus.WAITING_FOR_HUMAN, "awaiting owner approval for the current digest"
        if approvals[-1].response != ApprovalResponse.ACCEPT:
            return TaskStatus.IN_PROGRESS, f"owner response is {approvals[-1].response.value}"
    return TaskStatus.COMPLETE, "verified, reviewed and approved as required"



# ------------------------------------------------------------------ mutation helpers (all decide on the locked doc)

def _update(layout: Layout, task_id: str, fn: Callable[[dict], None]) -> Task:
    """`fn` mutates the locked document; a `job` block it leaves changed (content other than `preflight` itself
    differs from what was there before `fn` ran) is preflighted here before the write lands
    -- the one chokepoint every lower-level job mutation shares with `_write_job`'s own callers, so
    a diagnosis's or a plan's direct `doc['job'] = ...` is covered the same as a patch. An `fn` that leaves the
    job untouched never re-runs the probe: `tasks.hold`, a status transition and anything else that reaches
    `_update` without a job of its own interest pays nothing for it.

    Deliberately NOT a generic `_bump_contract_rev` chokepoint, even though it would be the cheapest way to close
    every stored writer at once: this is also the one function several test fixtures use to set up a document's
    `artifacts`/`owned_paths`/... directly as a shortcut, with no contract-change intent at all — bumping on
    every one of those would move `contract_rev` and, worse, supersede a live review for a reason no production
    writer ever gave. A caller whose write IS a real contract change (`commands.apply_job`'s `cost_category`)
    calls `_bump_contract_rev` itself, the same way `_apply_patch`/`_refresh_contract` do around their own
    mutation — named at its own call site, not folded in here."""
    def wrapped(doc):
        from . import preflight as preflight_mod
        before_job = preflight_mod.block_digest(doc.get("job") or {})
        fn(doc)
        job = doc.get("job") or {}
        if job and preflight_mod.block_digest(job) != before_job:
            preflight_mod.attach(layout, doc)
        Task.model_validate(doc)      # never persist an invalid task
        return doc
    doc = store.update(path_for(layout, task_id), wrapped, lock_path=layout.state / ".tasks.lock")
    t = Task.model_validate(doc)
    _sync_turn_snapshot(t)
    return t


def backfill_job_preflight(layout: Layout, task_id: str) -> Optional[JobPreflight]:
    """The preflight's own backfill: writes a fresh preflight for a stored
    job block that predates the check -- called once per task, by the loop's bounded sweep (oldest task first,
    `preflight.pending_backfill`) or by the gate's own run-on-absent check (`gate.preflight_reason`, while
    `preflight.backfill_complete` is still false), whichever reaches it first. Goes through `_update`, the same
    chokepoint every other job mutation shares, so this is preflighted under the same lock and the same
    canonicalisation a real write gets. None when there is nothing to backfill: no job, a model lane's job, or
    one that already carries a preflight -- even a failed one, since this only ever fills an absence, it never
    retries a failure.

    Whether the block's lane binds at all -- its own `adapter` or the one the cost-category mapping resolves for
    it -- is `attach`'s own decision, not duplicated here: a guard on the literal `adapter` field alone used to
    skip this backfill outright for a block that reaches `process`/`python` only through the mapping, leaving it
    refused forever once the backfill window closed with no preflight ever recorded for it."""
    from . import preflight as preflight_mod
    result: dict | None = None

    def fn(doc):
        nonlocal result
        job = doc.get("job")
        if not job or job.get("preflight") is not None:
            return
        preflight_mod.attach(layout, doc)
        result = (doc.get("job") or {}).get("preflight")

    _update(layout, task_id, fn)
    return JobPreflight.model_validate(result) if result else None


def _sync_turn_snapshot(task: Task) -> None:
    """This turn's snapshot, if one is open, kept in step with a write `_update()` did not make — `create()` and
    `import_seed()`'s own new-row branch write with `store.write_new()` directly, not through `_update()`, so
    without this a task created mid-turn stayed invisible to `load_all()` for the rest of that turn even though
    `_update()`'s own writes were already promised to be seen by it: within one turn `load_all()` sees every row
    that turn wrote, whichever writer made it."""
    snap = _TURN_SNAPSHOT.get()
    if snap is not None:
        snap[task.id] = task


def _record_history(doc: dict, to: TaskStatus, by: str, note: str, forced: bool = False):
    entry = {"at": store.now_iso(), "by": by, "from": doc.get("status"), "to": to.value, "note": note}
    if forced:
        entry["forced"] = True
    doc.setdefault("history", []).append(entry)
    doc["status"] = to.value


class _NoChange(Exception):
    pass


# The loop's own automatic writers (the gate and `_ensure_in_progress` already refuse the launch, and
# `diagnosis.ingest` declines before this runs, so a held task's move off BLOCKED never comes from either in
# practice); named here so release stays a question of *which actors may decide to release a Hold*, not a prefix
# guess at "the owner" - anyone else moving the task off BLOCKED is a deliberate, non-automatic decision and
# releases it.
AUTOMATIC_ACTORS = frozenset({"loop", "escalation"})


def set_status(layout: Layout, task_id: str, status: TaskStatus | str, actor: str = "system", note: str = "",
               force: bool = False) -> Task:
    """Manual/loop transition following ALLOWED. COMPLETE is refused here (use advance()) unless the OWNER forces it
    with a note; a forced change is persisted on the task (`forced`), rendered, and logged. A BLOCKED set by any
    actor but the loop's own automatic writers, against a task with an open job, also sets the same durable `held`
    identity `hold()` uses, so the command's own BLOCKED outlasts that job; with nothing open there is nothing that
    would undo it, so this stays as it is today."""
    status = TaskStatus(status)
    if force and (actor != "owner" or not note.strip()):
        raise TaskError("forcing a status requires actor=owner and a non-empty note")
    if status == TaskStatus.COMPLETE and not force:
        raise TaskError(f"{task_id}: COMPLETE is only reachable through delivery records (advance) or an owner force")
    before = {}
    blocked_hold = False
    if status == TaskStatus.BLOCKED and actor not in AUTOMATIC_ACTORS:
        # A BLOCKED against a task with work still running must stay true once that work finishes, or the command
        # only looked like it succeeded: without a durable Hold, the loop's own launch path (which never reverses
        # an owner Hold) sees nothing to stop it, sets the task back to IN_PROGRESS the moment the open job
        # settles, and starts the next attempt the command just asked to stop. This is not conditioned on `force`:
        # IN_PROGRESS -> BLOCKED is already a legal transition (ALLOWED), so an unforced BLOCKED hits the very
        # same gap. A task with nothing running has nothing that would undo the status on its own, so this is
        # reached only when it matters, and the loop's own automatic BLOCKED writes (`AUTOMATIC_ACTORS`) never
        # qualify - a hold is a deliberate, non-automatic decision, the same line release() already draws.
        from . import jobs as jobs_mod
        blocked_hold = any(r["phase"] in jobs_mod.OPEN_PHASES for r in jobs_mod.for_task(layout, task_id))

    def fn(doc):
        current = TaskStatus(doc.get("status") or TaskStatus.NOT_STARTED.value)
        before["status"] = current.value
        if current == status:
            raise _NoChange()
        if status not in ALLOWED[current] and not force:
            raise TaskError(f"{task_id}: illegal transition {current.value} → {status.value}")
        _record_history(doc, status, actor, note, forced=force)
        if doc.get("held") and actor not in AUTOMATIC_ACTORS:
            doc["held"] = None    # any actor but the loop's own automatic writers releases a Hold on a move off BLOCKED
        if force:
            doc["forced"] = {"by": actor, "at": store.now_iso(), "to": status.value, "note": note}
        if blocked_hold:
            doc["held"] = {"by": actor, "at": store.now_iso(), "note": note}
    try:
        t = _update(layout, task_id, fn)
    except _NoChange:
        return load(layout, task_id)
    log(layout, "task_status", actor, task=task_id, **{"from": before.get("status"), "to": status.value}, note=note, forced=force)
    if status == TaskStatus.CANCELLED or (status == TaskStatus.COMPLETE and force):
        # a move to CANCELLED, or an owner-forced COMPLETE, must retire the task's own jobs in the same
        # breath — a queued one never launches, a running one is terminated — or a job dispatched before this
        # call still writes into the tree and spends a session on work the owner just stopped.
        from . import jobs as jobs_mod
        closed = jobs_mod.retire(layout, task_id, reason=f"task moved to {status.value}", actor=actor)
        if closed:
            log(layout, "jobs_retired", actor, task=task_id, jobs=closed, to=status.value)
        jobs_mod.archive_terminal(layout, task_id)        # After retire, so a just-closed record moves too
        from . import scratch as scratch_mod
        scratch_mod.clear_task(layout, task_id, actor=actor, why=f"task moved to {status.value}")
    return t


def hold(layout: Layout, task_id: str, actor: str, note: str = "") -> Task:
    """The owner's one explicit stop control (`ui/routes/tasks.py` `/hold`). Durable identity recorded on the
    task itself (`held`) rather than inferred from status, history order or an escalation event's `routed`
    flag - none of which can tell an owner's BLOCKED apart from the cap event's own BLOCKED - so
    the automatic path (`diagnosis.ingest`'s requeue, `loop._repair_capped_escalation`'s replay) can read it
    and refuse to undo it, even when the task is already BLOCKED, where `set_status()`'s same-status write
    would otherwise be a silent `_NoChange` with no history entry at all."""
    def fn(doc):
        current = TaskStatus(doc.get("status") or TaskStatus.NOT_STARTED.value)
        doc["held"] = {"by": actor, "at": store.now_iso(), "note": note}
        if current == TaskStatus.BLOCKED:
            doc.setdefault("history", []).append({"at": store.now_iso(), "by": actor, "from": current.value,
                                                   "to": current.value, "note": note or "held by owner"})
        else:
            if TaskStatus.BLOCKED not in ALLOWED[current]:
                raise TaskError(f"{task_id}: illegal transition {current.value} → {TaskStatus.BLOCKED.value}")
            _record_history(doc, TaskStatus.BLOCKED, actor, note or "held by owner")
    t = _update(layout, task_id, fn)
    log(layout, "task_held", actor, task=task_id, note=note)
    return t


def release_hold(layout: Layout, task_id: str, actor: str, note: str = "") -> Task:
    """The owner's `release_hold` effect: clear a Hold without otherwise moving
    the task. Distinct from `set_status()`'s own implicit clearing on a move off BLOCKED — a same-status call
    there raises `_NoChange` before it ever reaches that line, so a held task with nowhere else to go has, until
    now, had no way to be unheld without being moved. Idempotent: releasing a Hold that is not there is a no-op."""
    def fn(doc):
        if not doc.get("held"):
            raise _NoChange()
        doc["held"] = None
    try:
        t = _update(layout, task_id, fn)
    except _NoChange:
        return load(layout, task_id)
    log(layout, "task_hold_released", actor, task=task_id, note=note)
    return t


PAGE_ACTIONS = ("hold", "cancel", "requeue")


def action_blocked_reason(action: str, status: TaskStatus) -> Optional[str]:
    """None when the named task-page action would succeed for a task in `status` - i.e. hold()/set_status()
    would not raise an illegal-transition error - else the reason to show, greyed, instead of letting the page
    offer an action its status refuses (five of eight failed owner commands in the records were exactly
    that). `action` is one of PAGE_ACTIONS; `requeue`'s target mirrors the real route's own choice."""
    if action == "hold":
        ok = status == TaskStatus.BLOCKED or TaskStatus.BLOCKED in ALLOWED[status]
    elif action == "cancel":
        ok = status == TaskStatus.CANCELLED or TaskStatus.CANCELLED in ALLOWED[status]
    elif action == "requeue":
        target = TaskStatus.NOT_STARTED if status == TaskStatus.CANCELLED else TaskStatus.READY
        ok = status == target or target in ALLOWED[status]
    else:
        raise ValueError(action)
    return None if ok else f"not available while the task is {status.value}"


def add_attempt(layout: Layout, task_id: str, resource: str, note: str = "", seed: int = 0, **extra) -> tuple[Task, str]:
    """Allocate the task's next job number from its own counter and record the attempt, in the same locked
    update, so the job record and the task's own attempt list can never disagree. `seed` covers a task
    with no counter yet (one written before this field existed): pass the highest attempt number already on
    disk so the number allocated here is never one already used. Returns the updated task and the id it chose;
    `note` gets that id appended.

    Superseded, for a fresh dispatch, by `allocate_job` (the writer switch) — this
    function and the id shape it writes (`<task>.a<n>`, one flat counter) are kept only because an un-migrated
    document and a handful of narrow, unrelated tests still read and write it; `loop.dispatch` no longer calls
    it."""
    allocated: dict[str, str] = {}

    def fn(doc):
        n = max(int(doc.get("job_seq") or 0), len(doc.get("attempts", [])), seed) + 1
        doc["job_seq"] = n
        attempt_id = f"{task_id}.a{n}"
        allocated["id"] = attempt_id
        doc.setdefault("attempts", []).append(Attempt(id=attempt_id, resource=resource, at=store.now_iso(),
                                                      note=f"{note} {attempt_id}".strip(), **extra)
                                              .model_dump(exclude_none=True))
    t = _update(layout, task_id, fn)
    return t, allocated["id"]


# ---- the attempt-identity allocator — not yet called from the loop.
# A job's id is derived from four fields, never parsed back out of the string: task id, kind, seq (the ordinal of
# that kind inside its attempt) and the attempt number itself, or no attempt at all for a task-scoped job: a
# diagnosis raised before any delivery ever exists, or a plan_review whose plan's own subject names no
# attempt either — attempt-scoped like any other job when it does.
_JOB_KIND_LETTERS = {"delivery": "s", "verify": "v", "review": "r", "diagnosis": "d", "plan_review": "p"}


@dataclass(frozen=True)
class JobId:
    """A job's identity exactly as `allocate_job` minted it. `id` is derived for a file name, a URL, a log line
    and a human — never parsed back into these fields; every reader takes them from the job record instead."""
    task_id: str
    kind: str
    seq: int
    attempt: Optional[int] = None
    scope: Optional[str] = None
    cause: Optional[str] = None

    @property
    def id(self) -> str:
        k = _JOB_KIND_LETTERS[self.kind]
        if self.attempt is None:
            return f"{self.task_id}.{k}{self.seq}"
        return f"{self.task_id}.a{self.attempt}.{k}{self.seq}"


def allocate_job(layout: Layout, task_id: str, kind: str, *, attempt: int | None = None,
                 cause: str | None = None, new_attempt: bool = False, resource: str | None = None,
                 parent: str | None = None, note: str | None = None) -> JobId:
    """The one function that may invent a job id: a seq drawn from the task's own `counters` block,
    allocated under the task lock in the same update that advances it. Counters are monotonic — nothing ever
    decrements them — so a job record lost between two allocations (a torn write, an antivirus lock, a manual
    cleanup) can never cause the next one to reuse an id. `attempt` names the delivery attempt this job
    belongs to; omitted (with `new_attempt=False`), the job is task-scoped (`scope="task"`), which today only a
    diagnosis raised before any delivery uses. `new_attempt=True` (only ever a fresh delivery) opens the
    next attempt number instead (`counters.attempt + 1`), ignoring whatever `attempt` was passed.

    Called by `loop.dispatch`, the writer switch. In the SAME locked update, when this job belongs to
    an attempt, the task's own `attempts[]` gains the delivery-attempt entry (opened now, if this is the first
    job of a fresh `attempt` number) and this job's row inside its `jobs[]` — never a second, separate
    write a crash between the two could tear apart. A task-scoped job (diagnosis before any delivery) is never
    added to `attempts[]`: it is shown as a task-level row above Attempt 1, not inside one."""
    if kind not in _JOB_KIND_LETTERS:
        raise ValueError(f"unknown job kind: {kind!r}")
    allocated: dict[str, int] = {}

    def fn(doc):
        nonlocal attempt
        counters = doc.setdefault("counters", {})
        if new_attempt:
            attempt = int(counters.get("attempt") or 0) + 1
        if attempt is None:
            task_jobs = counters.setdefault("task_jobs", {})
            seq = int(task_jobs.get(kind, 0)) + 1
            task_jobs[kind] = seq
        else:
            counters["attempt"] = max(int(counters.get("attempt") or 0), int(attempt))
            per_attempt = counters.setdefault("jobs", {}).setdefault(attempt, {})
            seq = int(per_attempt.get(kind, 0)) + 1
            per_attempt[kind] = seq
        allocated["seq"] = seq
        if attempt is not None:
            job_id = JobId(task_id=task_id, kind=kind, seq=seq, attempt=attempt, cause=cause).id
            attempts = doc.setdefault("attempts", [])
            entry = next((a for a in attempts if a.get("n") == attempt), None)
            if entry is None:
                entry = {"n": attempt, "opened": store.now_iso(), "closed": None, "cause": cause,
                         "outcome": "open", "jobs": []}
                attempts.append(entry)
            entry.setdefault("jobs", []).append({"id": job_id, "kind": kind, "seq": seq, "resource": resource,
                                                 "parent": parent, "result": None, "note": note or ""})

    _update(layout, task_id, fn)
    return JobId(task_id=task_id, kind=kind, seq=allocated["seq"], attempt=attempt,
                scope=None if attempt is not None else "task", cause=cause)


def annotate_attempt(layout: Layout, task_id: str, attempt_id: str, **fields) -> Task:
    """Fill in fields (`run_dir`, once it is known) on a job already recorded by `add_attempt` (the old,
    one-entry-per-job shape: `a.id == attempt_id`) or by `allocate_job` (the new shape: `attempt_id` inside one
    attempt's `jobs[]`) — never reallocates a number or an id, either shape."""
    def fn(doc):
        for a in doc.get("attempts", []):
            if a.get("id") == attempt_id:
                a.update(fields)
                return
            for j in a.get("jobs") or []:
                if j.get("id") == attempt_id:
                    j.update(fields)
                    return
    return _update(layout, task_id, fn)


def current_attempt(layout: Layout, task_id: str) -> int | None:
    """The highest attempt number this task's own `counters` block has ever opened, or `None` when it has none
    yet — the task document's own record, never a job-id suffix parse. Used only as the bounded fallback for a
    diagnosis whose triggering event does not name a resolvable job (a stall key, or one from before this
    field existed): the live writer places such a diagnosis on the task's newest attempt rather than
    reconstructing "the newest attempt open at the time", which only the migration needs to do, from
    historical evidence this call has no reason to re-read."""
    try:
        n = load(layout, task_id).counters.get("attempt")
    except TaskError:
        return None
    return int(n) if n else None


def _supersede_owner_delivery_guidance(doc) -> None:
    """A new owner delivery-scope guidance entry replaces every earlier one: only the newest is still the owner's
    live narrowing, so a `REVISE` round under the old one does not keep showing text the owner has since moved
    past, in the next delivery brief or in the review built for it. Diagnosis-authored guidance (same scope, a
    different `by`) is untouched — it was never the owner's narrowing to begin with."""
    for g in doc.get("guidance") or []:
        if isinstance(g, dict) and g.get("by") == "owner" and (g.get("scope") or "delivery") == "delivery":
            g["superseded"] = True


def add_note(layout: Layout, task_id: str, note: str, actor: str = "owner", command_id: str | None = None,
             guidance: bool = False) -> Task:
    """Append a note; with `guidance` also hand the text to the next delivery brief (packets.guidance_block). Both go
    in ONE task update and each is idempotent per `command_id`, so a replayed command completes whatever an
    interruption left missing instead of skipping it."""
    def fn(doc):
        notes = doc.setdefault("notes", [])
        if not command_id or not any(isinstance(n, dict) and n.get("command_id") == command_id for n in notes):
            entry = {"at": store.now_iso(), "by": actor, "note": note}
            if command_id:
                entry["command_id"] = command_id
            notes.append(entry)
        if guidance:
            items = doc.setdefault("guidance", [])
            key = f"note:{command_id}" if command_id else f"note:{store.now_iso()}"
            if not any(isinstance(g, dict) and g.get("item") == key for g in items):
                _supersede_owner_delivery_guidance(doc)
                items.append({"at": store.now_iso(), "by": "owner", "item": key, "text": note[:4000], "scope": "delivery"})
    return _update(layout, task_id, fn)


def set_priority(layout: Layout, task_id: str, priority: int, actor: str = "owner") -> Task:
    def fn(doc):
        doc["priority"] = int(priority)
    t = _update(layout, task_id, fn)
    log(layout, "task_priority", actor, task=task_id, priority=priority)
    return t


# ------------------------------------------------------------------ delivery records and advance()

# Authored records under state/: written by an agent or the owner as a deliverable and never rewritten by the loop,
# so they can be frozen in a delivery digest. Everything else under state/ is the store and changes every tick.
AUTHORED_STATE = ("state/decisions/",)


def volatile_state(rel: str) -> bool:
    """True for a store file under state/ — never a deliverable, never a frozen review input."""
    return rel.startswith("state/") and not rel.startswith(AUTHORED_STATE)


def record_delivery(layout: Layout, task_id: str, digest: str, actor: str = "system", result: str | None = None,
                    paths: Iterable[str] = (), findings_response: list[dict] | None = None,
                    route: str = "loop") -> Task:
    """A new artifact digest: earlier verification/reviews/approvals are superseded (kept in history). A task that was
    waiting on review/approval of the old digest returns to IN_PROGRESS.

    `findings_response`: the producer's own optional, per-finding reply
    to the previous round's own findings, kept the same way `result` already is — set when given, left as the
    last delivery's own value otherwise, so a producer that forgot to repeat it does not lose the one it gave.

    `route`: who is recording this delivery, named for the reader rather than left for the record to imply --
    the running loop's own ingestion of a finished job ("loop", the default and today's only legitimate path) or
    a queued `task.deliver` command applied outside any job's own attempt ("interactive"; never "job" -- that
    route is refused before a command reaches this call, see commands.py's route rule). `actor_class` is derived
    here, every time, from `gates.is_owner_actor(actor)` -- the framework's one identity rule, not a second copy
    of it."""
    def fn(doc):
        d = doc.setdefault("delivery", {}) or {}
        doc["delivery"] = d
        d["route"] = route
        d["actor_class"] = "owner" if gates_mod.is_owner_actor(actor) else "other"
        if d.get("digest") and d.get("digest") != digest:
            for r in d.get("reviews") or []:
                r["superseded"] = True
            for a in d.get("approvals") or []:
                a["superseded"] = True
            d["verification"] = None
            hist = doc.get("history") or []
            blocked_by_review = (doc["status"] == TaskStatus.BLOCKED.value and hist
                                 and hist[-1].get("by") == "advance" and "BLOCKED" in str(hist[-1].get("note", "")))
            if doc["status"] in (TaskStatus.WAITING_FOR_REVIEW.value, TaskStatus.WAITING_FOR_HUMAN.value,
                                 TaskStatus.FAILED.value) or blocked_by_review:
                _record_history(doc, TaskStatus.IN_PROGRESS, actor, f"re-delivery {digest[:12]}")
        d["digest"] = digest
        # The delivery-scoped guidance an owner REQUEUE left for "the next delivery" (inbox.add_guidance) names no
        # digest of its own, since the delivery it is for does not exist yet. This is the first moment that
        # delivery exists: stamp every such entry still unstamped with this digest, once, so packets.py can later
        # show it in review. Restricted to `by == "owner"`: a diagnosis requeue's own guidance (same scope, no
        # digest, written by the manager or architect role) is never the owner's narrowing and must never be
        # rendered as one.
        for g in doc.get("guidance") or []:
            if (isinstance(g, dict) and g.get("by") == "owner"
                    and (g.get("scope") or "delivery") == "delivery" and not g.get("digest")):
                g["digest"] = digest
        if result is not None:
            doc["result"] = result
        if findings_response is not None:
            doc["findings_response"] = findings_response
        if paths:
            # the delivery's own paths replace the previous delivery's (a review freezes on them; accumulated stale
            # entries — e.g. a state/ file listed once — kept invalidating reviews). state/ and projections never
            # count — the built-in views and every projection a plugin registered (verify.excluded_files), so
            # a rendered file is never frozen as a review input.
            doc["paths"] = sorted({str(x) for x in paths if not volatile_state(str(x))
                                   and str(x) not in volatile})
    from . import verify as verify_mod                   # local: verify imports this module
    volatile = verify_mod.excluded_files(layout)          # One set (built-in + plugin views), not two unioned
    t = _update(layout, task_id, fn)
    log(layout, "delivery", actor, task=task_id, digest=digest)
    return t


def _require_digest(doc: dict, task_id: str, digest: str, what: str):
    d = doc.setdefault("delivery", {}) or {}
    doc["delivery"] = d
    if d.get("digest") != digest:
        raise TaskError(f"{task_id}: {what} digest {digest[:12]} does not match the current delivery")
    return d


def record_verification(layout: Layout, task_id: str, digest: str, ok: bool, report: str | None = None,
                        detail: str = "", actor: str = "verify", route: str = "loop") -> Task:
    """`route`/`actor_class`: see `record_delivery`."""
    actor_class = "owner" if gates_mod.is_owner_actor(actor) else "other"

    def fn(doc):
        d = _require_digest(doc, task_id, digest, "verification")
        d["verification"] = VerificationRecord(digest=digest, ok=ok, at=store.now_iso(), report=report,
                                               detail=detail, route=route, actor_class=actor_class).model_dump()
    t = _update(layout, task_id, fn)
    log(layout, "verification", actor, task=task_id, ok=ok, digest=digest)
    return t


MAX_REPORT_BYTES = 4 * 1024 * 1024


def read_linkfree(layout: Layout, rel: str, limit: int) -> bytes | None:
    """Up to `limit` bytes of the project file `rel`, or None when it is missing, larger, outside the root or reached
    through a link (checked before it is opened). One read: a caller that hashes the result hashes what it uses."""
    from ._vendor.contract import contained, resolve as resolve_linkfree
    try:
        path = resolve_linkfree(layout.root / str(rel))
        if not contained(path, [layout.root], root=layout.root) or not path.is_file():
            return None
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    except (OSError, ValueError):
        return None
    return data if len(data) <= limit else None


def report_file_sha256(layout: Layout, rel: str | None) -> str | None:
    data = read_linkfree(layout, rel, MAX_REPORT_BYTES) if rel else None
    return hashlib.sha256(data).hexdigest() if data is not None else None


def read_verified(layout: Layout, rel: str, sha256: str | None, limit: int) -> bytes | None:
    """The bytes of `rel`, read once through a link-free path, only when they hash to `sha256`."""
    data = read_linkfree(layout, rel, limit) if sha256 else None
    return data if data is not None and hashlib.sha256(data).hexdigest() == sha256 else None


def review_report(layout: Layout, review: ReviewRecord) -> tuple[dict | None, str]:
    """A recorded review's own report, exactly as recorded: (review object, state). `state` is "ok", "none" (the
    review names no report), "unverified" (no hash was recorded: a review from before 1.10.0) or "changed" (the file
    no longer hashes to `report_sha256`, is gone, is a link or does not parse). Never the file's current content
    otherwise. The one reader for everything that shows or quotes a reviewer's rationale (the approval view,
    escalation). A lane's envelope around the review object (`{"status", ..., "result": {...}}`) is unwrapped."""
    if not review.report:
        return None, "none"
    if not review.report_sha256:
        return None, "unverified"
    data = read_verified(layout, review.report, review.report_sha256, MAX_REPORT_BYTES)
    if data is None:
        return None, "changed"
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None, "changed"
    if isinstance(doc, dict) and "verdict" not in doc and isinstance(doc.get("result"), dict):
        doc = doc["result"]
    return (doc, "ok") if isinstance(doc, dict) else (None, "changed")


def review_snapshot(layout: Layout, run_dir, review: dict) -> tuple[str, str]:
    """Freeze the structured review a job returned (the object its verdict was read from) as `review_report.json` in
    its run dir: the bytes are serialized once, written, and hashed in memory, so the recorded verdict and the
    report that speaks for it come from the same input, whatever happens to the file afterwards. Returns
    (root-relative path, sha256)."""
    from ._vendor.contract import atomic_write_text
    # Compact ASCII JSON: every newline and non-ASCII character is escaped, so text-mode writing (newline translation
    # on Windows) cannot make the bytes on disk differ from the bytes hashed here.
    text = json.dumps(review, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    path = Path(run_dir) / "review_report.json"
    atomic_write_text(path, text)
    return path.relative_to(layout.root).as_posix(), hashlib.sha256(text.encode("ascii")).hexdigest()


HASH_AT_RECORD = object()        # record_review(report_sha256=...) default: no provenance supplied, hash the file now


def record_review(layout: Layout, task_id: str, digest: str, role: str, verdict: str, vendor: str | None = None,
                  report: str | None = None, actor: str = "review", report_sha256=HASH_AT_RECORD,
                  findings: list[dict] | None = None, route: str = "loop") -> Task:
    """`report_sha256`: the hash of the report as the reviewer produced it, when the caller holds those bytes (the
    loop's snapshot of the job's result, a CLI review hashed at submission). An explicit None means the caller had no
    verifiable bytes: it is kept as None (the report is never shown as the reviewer's) and the file is NOT hashed
    later in its place. Omitted, the file is hashed now, at record time — which says what the file held then, not
    what the reviewer wrote.

    `findings`: the reviewer's own findings, already carrying `id` (contract.review_result's fallback),
    kept on the ReviewRecord itself so a later review pass can read this pass's findings from the task
    document alone, never from a run directory.

    `route`/`actor_class`: see `record_delivery`."""
    verdict_e = ReviewVerdict(verdict)              # strict: ACCEPT/REVISE/REJECT/BLOCKED only
    sha = report_file_sha256(layout, report) if report_sha256 is HASH_AT_RECORD else report_sha256
    actor_class = "owner" if gates_mod.is_owner_actor(actor) else "other"

    def fn(doc):
        d = _require_digest(doc, task_id, digest, "review")
        d.setdefault("reviews", []).append(ReviewRecord(digest=digest, role=role, verdict=verdict_e, at=store.now_iso(),
                                                        vendor=vendor, report=report, report_sha256=sha,
                                                        findings=findings or [], route=route,
                                                        actor_class=actor_class).model_dump(mode="json"))
    t = _update(layout, task_id, fn)
    log(layout, "review", actor, task=task_id, role=role, verdict=verdict_e.value, digest=digest)
    return t


def record_approval(layout: Layout, task_id: str, digest: str, response: str, by: str = "owner", note: str = "",
                    command_id: str | None = None, route: str = "loop", actor_class: str | None = None) -> Task:
    """`route`: see `record_delivery`. `actor_class`: "owner"/"other", defaulted from `gates.is_owner_actor(by)`
    -- except for the inbox route, where `by` on this record names the inbox item rather than the actor who
    answered it (`ApprovalRecord.by`'s own, pre-existing shape); `inbox.apply_approval` passes the actor's class
    explicitly there, computed from the actor who actually answered."""
    response_e = ApprovalResponse(response)
    if actor_class is None:
        actor_class = "owner" if gates_mod.is_owner_actor(by) else "other"

    def fn(doc):
        d = _require_digest(doc, task_id, digest, "approval")
        d.setdefault("approvals", []).append(ApprovalRecord(digest=digest, by=by, response=response_e, at=store.now_iso(),
                                                            note=note, command_id=command_id, route=route,
                                                            actor_class=actor_class).model_dump(mode="json"))
    t = _update(layout, task_id, fn)
    log(layout, "approval", by, task=task_id, response=response_e.value, digest=digest)
    return t


def _close_current_attempt(doc: dict, outcome: str) -> None:
    """Write `Attempt.outcome` (0 of ~1,400 records carried a real value before this):
    the migrated shape's most recently opened `attempts[]` entry (`n` set, still `outcome: "open"`) gets its
    `outcome` and `closed` here, by the one place that knows the current try is over. An un-migrated entry (no
    `n`) has nothing here to close; it stays exactly as the old writer left it."""
    for a in reversed(doc.get("attempts") or []):
        if a.get("n") is not None and a.get("outcome") == "open":
            a["outcome"] = outcome
            a["closed"] = store.now_iso()
            return


def advance(layout: Layout, task_id: str, actor: str = "advance", attempt_id: str | None = None) -> Task:
    """The only path to COMPLETE. Decides from the locked, freshly read document. `attempt_id`, when the caller
    knows which delivery attempt produced the digest now completing (loop.record_outcome does), is recorded on
    any issue this task's completion recovers (escalation.recover_issues_for_task).

    Three of the transitions here close the attempt that produced the current digest: verified and
    accepted, verification failed, or a review that was not ACCEPT sends the task back to IN_PROGRESS for a
    revision. A review-BLOCKED stop and a worker's own FAILED/BLOCKED result (classified before this ever runs,
    `loop.record_outcome`/escalation) are not covered here — the next release's supersede mechanism is where
    those close (deliberately left for a later release)."""
    outcome = {}

    def fn(doc):
        task = Task.model_validate(doc)
        if task.status not in ADVANCEABLE:
            raise _NoChange()
        target, note = _evaluate(task)
        if target == task.status:
            raise _NoChange()
        outcome.update({"from": task.status.value, "to": target.value, "note": note})
        if target == TaskStatus.COMPLETE:
            _close_current_attempt(doc, "accepted")
        elif target == TaskStatus.FAILED:
            _close_current_attempt(doc, "failed")
        elif target == TaskStatus.IN_PROGRESS and task.status == TaskStatus.WAITING_FOR_REVIEW:
            _close_current_attempt(doc, "rejected")
        _record_history(doc, target, actor, note)
    try:
        t = _update(layout, task_id, fn)
    except _NoChange:
        return load(layout, task_id)
    log(layout, "task_status", actor, task=task_id, **outcome)
    if outcome.get("to") == TaskStatus.COMPLETE.value:
        from . import escalation as escalation_mod
        from . import jobs as jobs_mod
        escalation_mod.recover_issues_for_task(layout, task_id, attempt_id, t.delivery.digest or "")
        jobs_mod.archive_terminal(layout, task_id)        # Out of the loop's own scans from here on
        from . import scratch as scratch_mod
        scratch_mod.clear_task(layout, task_id, actor=actor, why="task COMPLETE")
    return t


def reconcile_advance(layout: Layout, tasks: dict[str, Task] | None = None,
                       open_job_task_ids: Iterable[str] | None = None) -> list[str]:
    """Advance every task whose current records already satisfy the completion rule but whose status has not
    caught up: a crash, or any other missed call to advance() after a durable evidence write, leaves exactly
    this gap, and closing it must not depend on a replay ever arriving. Checked here from the in-memory snapshot
    (`_evaluate` is pure, no disk read) so a normal turn with nothing stuck pays for one pass over already-loaded
    tasks, not a second lock and read per task; `advance()` itself re-reads and re-decides, only for the few that
    actually need it. Returns the ids it advanced.

    Skips any task with an attempt still open (PREPARED/SUBMITTED/RUNNING, named by `open_job_task_ids`): its
    current digest's verification record belongs to the attempt that open job is replacing, so `_evaluate()` would
    read FAILED back onto a task that is, in fact, mid-revision or mid-retry -- nothing in `ADVANCEABLE`
    should move backwards onto evidence a running attempt has already superseded. A caller mid-turn (`loop.once()`)
    passes the turn's own already-scanned open-job ids; anyone else gets one fresh scan."""
    tasks = tasks if tasks is not None else load_all(layout)
    if open_job_task_ids is None:
        from . import jobs as jobs_mod
        open_job_task_ids = {r["task_id"] for r in jobs_mod.open_records(layout)}
    else:
        open_job_task_ids = set(open_job_task_ids)
    out = []
    for t in tasks.values():
        if t.status not in ADVANCEABLE or t.id in open_job_task_ids:
            continue
        target, _note = _evaluate(t)
        if target != t.status:
            advance(layout, t.id)
            out.append(t.id)
    return out
