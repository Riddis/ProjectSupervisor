"""The recovery plan: a typed document a diagnosis may propose to
repair one stopped attempt, a closed six-operation vocabulary, and a deterministic validator that refuses whole on
any of 26 named codes. No applier lives here — `validate()` never writes to the store, never touches state/plans/,
and never mutates a task; a separate applier, run after this validator, builds the journal and the apply path.

The no-executable-value rule: no value a model produces ever becomes a program, an argument, a path outside a declared
root, or an operation the framework did not already know how to perform. `SetJobOp` is the one place this has to be
structural rather than a check (RF-04): the model declares exactly `op`, `task`, `template`, `params` and forbids
every other key, so there is no `argv`, `fn`, `cmd` or `shell` slot anywhere in the six operations for a value to
reach. Every other refusal is ordinary deterministic code.

That same rule reaches past the operations' own fields into the *contract* the two writing operations carry, because a contract
has executable content of its own: a check's `command` is a string verification re-runs, its `cwd` is where that
runs, and a test root is what bounds the `cwd`. A template reference is not a command, but a check is one, so
neither `create_task` nor `patch_contract` may author either, or a test root (`_executable_content_refusals`,
RF-03). An allow-listed command *prefix* would not do: the arguments after it would still be the model's, and the
rule names an argument beside a program.

A refusal never carries the value it refused. The refusal list is written to the store, rendered, and quoted into
the correction turn's brief, so every message here is built from field paths and counts and run through
`policy.redact` — never from the string representation of a validation error, which quotes the input. The two
value scans (RF-03, RF-21) therefore run on every operation whatever the shape check decided about it: an
operation refused for its shape is the one most likely to be carrying something that must not be logged.

Three refusal codes (RF-23, RF-24, RF-25) belong, by the plan model's own preamble, to the approval
lane and the inbox -- machinery that runs after this validator -- rather than to a plan document's own shape. Their rule is
already fully determined by this step's inputs, so the pure functions that decide them (`self_approval_refusal`,
`choice_not_offered_refusal`, `choice_stale_refusal`) live here, ahead of the machinery that will call them, so the
vocabulary of refusals has exactly one home.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import inbox as inbox_mod
from . import jobs as jobs_mod
from . import policy as policy_mod
from . import store
from . import tasks as tasks_mod
from .locks import FileLock, LockHeld
from .models.task import Check, Task, TaskStatus
from .paths import Layout

PLAN_SCHEMA = 1

OPERATIONS = ("create_task", "add_dependency", "remove_dependency", "patch_contract", "set_job", "resume")
OWNER_ONLY_EFFECTS = frozenset({"apply_plan", "cancel_plan", "cancel_task", "hold", "release_hold", "diagnose_now"})


# ----------------------------------------------------------------------- the six operations, typed, closed
#
# Every model forbids any key beyond the ones named: an operation is a selection from the vocabulary plus typed,
# bounded parameters, never an open document. `SetJobOp` is the one the no-executable-value rule binds structurally rather than by a check
# (RF-04) — it declares exactly `op`, `task`, `template`, `params`, so there is no `argv`, `fn`, `cmd` or `shell`
# key anywhere for a value to reach; `test_rf04_job_without_template_structural` constructs one to prove it.

class CreateTaskOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: str
    task: dict


class AddDependencyOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: str
    task: str
    depends_on: list[str]


class RemoveDependencyOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: str
    task: str
    depends_on: list[str]


class PatchContractOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: str
    task: str
    fields: dict


class SetJobOp(BaseModel):
    """The whole of what a plan may ever write towards running something: a template id and typed parameters.
    No other key — not `argv`, not `fn`, not `cmd`, not `shell` — is a field this model could ever hold."""
    model_config = ConfigDict(extra="forbid")
    op: str
    task: str
    template: str
    params: dict = Field(default_factory=dict)


class ResumeOp(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    op: str
    task: str
    as_: str = Field("ready", alias="as")


_OP_MODELS = {"create_task": CreateTaskOp, "add_dependency": AddDependencyOp, "remove_dependency": RemoveDependencyOp,
              "patch_contract": PatchContractOp, "set_job": SetJobOp, "resume": ResumeOp}

# What `patch_contract.fields` may name, before the monotonicity checks run. Anything outside this set is
# not a field this operation may touch at all (RF-02) except the two named elsewhere: the eight authority fields
# (RF-15) and `acceptance` (RF-16, "replaces acceptance").
AUTHORITY_FIELDS = frozenset({"human_approval", "escalation", "cost_category", "owner_role", "phase", "priority",
                              "title", "objective"})
PATCH_ALLOWED_FIELDS = frozenset({"tests", "checks", "test_roots", "artifacts", "reviewer", "evidence",
                                  "owned_paths", "actions", "review_note"})
PATCH_ADD_ONLY_FIELDS = frozenset({"tests", "checks", "test_roots", "artifacts", "reviewer"})

# `checks` and `test_roots` stay *named* above — a `checks` key is how `checks_to_tests` reaches the prose
# it moves to `tests`, and emptying one of them is a loosening RF-16 has to be able to see — but no content a plan
# proposes for either survives `_executable_content_refusals`. They are contract fields a human writes.
EXECUTABLE_CONTRACT_FIELDS = ("checks", "test_roots")

# What `create_task.task` may name: the four the created task must state, the four
# inherited from the subject and therefore forbidden here, and everything else a contract may optionally carry.
CREATE_REQUIRED_FIELDS = frozenset({"title", "objective", "owner_role", "cost_category"})
CREATE_FORBIDDEN_FIELDS = frozenset({"human_approval", "escalation", "phase", "priority"})
CREATE_OPTIONAL_FIELDS = frozenset({"id", "depends_on", "actions", "artifacts", "tests", "checks", "owned_paths",
                                    "reviewer", "review_note", "acceptance", "evidence", "test_roots",
                                    "approval_note", "needs"})
# `needs` is create_task-only: it is deliberately absent from PATCH_ALLOWED_FIELDS, so a plan
# has no operation that can write it onto a task it did not create -- the writer-authority rule
# holds by the ops vocabulary's own field lists, with no extra check needed.
CREATE_ALLOWED_FIELDS = CREATE_REQUIRED_FIELDS | CREATE_OPTIONAL_FIELDS

EXCLUSIVE = "."

# A string this long or longer is screened for shell metacharacters and path separators (RF-03); kept in one place
# so a future operation's field is covered automatically rather than by a per-operation allow-list of what to scan.
_SHELL_META = set(";&|`$><(){}\n\r\x00")
_PATH_SEP = set("/\\")

# What a prose field keeps screening for even once `_is_prose_field` frees it: a strict subset of `_SHELL_META`,
# derived from it rather than listed again, so this can only ever narrow that set, never name a character it does
# not already carry. `\x00` is the one member of `_SHELL_META` that is a control character rather than a shell
# operator or a line break, and it stays refused in every field, prose included.
_PROSE_KEPT_META = _SHELL_META - set(";&|`$><(){}\n\r")

EVIDENCE_ORDER = {"review": 0, "auto": 1, "commands": 2}

DEFAULT_MAX_OPS = 8
DEFAULT_MAX_CREATES = 2
DEFAULT_MAX_RESUMES = 3

PLAN_STATUSES = ("proposed", "refused", "awaiting_approval", "applying", "applied", "stuck", "abandoned")
TERMINAL_PLAN_STATUSES = frozenset({"applied", "abandoned", "refused"})


class PlanError(RuntimeError):
    """A plan document cannot be found, or an operation (`apply`, `cancel_plan`) was asked of it out of turn."""


@dataclass(frozen=True)
class Refusal:
    code: str
    op_index: int | None
    field: str | None
    message: str
    rule: str

    def as_dict(self) -> dict:
        return {"code": self.code, "op_index": self.op_index, "field": self.field, "message": self.message,
                "rule": self.rule}


@dataclass
class PlanReport:
    """What `validate()` returns beside the refusal list: the normalisations applied, the computed scope, (only
    for a plan with no refusals) the graph diff — edges added/removed and contract fields before/after, per task
    — and `preflight`: one entry per `set_job` operation actually preflighted (`{op_index, ok, digest}`). An
    operation already refused on an earlier ground in the same function (RF-06, RF-07, RF-09, RF-11, RF-14) or by
    the value scan that ran before it (RF-03, RF-21, ...) never reaches the preflight call, so it carries no
    entry; one that does is stored on the plan document regardless of whether the plan as a whole validates — the
    approver reading a `set_job` that passed needs the same transcript the refused-by-RF-08 reader gets."""
    normalised: list[dict] = field(default_factory=list)
    scope: list[str] = field(default_factory=list)
    graph_diff: dict[str, Any] = field(default_factory=dict)
    preflight: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"normalised": self.normalised, "scope": self.scope, "graph_diff": self.graph_diff,
                "preflight": self.preflight}


# The rule each refusal code enforces, in neutral words, independent of any one call site's own message. This
# table is `validate()`'s own half of the pair documented in full (every code the framework can produce, not only
# this module's) under "Recovery plan refusal codes" in docs/TASK_CONTRACT.md -- a docs test holds the two equal.
REFUSAL_RULES: dict[str, str] = {
    "RF-01": "an operation's own `op` name, or a plan's `plan_schema`, is outside the closed vocabulary this "
             "release knows",
    "RF-02": "a plan, an operation or one of its fields does not match the document shape this step declares "
             "(the wrong type, a missing key, or a key the shape forbids)",
    "RF-03": "a field's own value carries a shell metacharacter, a control character, or a path separator outside "
             "a parameter declared as a path, or an operation not allowed to author executable content tries to",
    "RF-04": "`set_job`'s own operation document does not match its closed shape (exactly `op`, `task`, "
             "`template`, `params`, nothing else)",
    "RF-05": "`set_job` names a template id that is not declared in `config/job_templates.yaml`",
    "RF-06": "a templated parameter's value fails its slot's own declared type, range, pattern or allowed-values "
             "check",
    "RF-07": "a path parameter resolves outside the roots its slot declares",
    "RF-08": "a path parameter names something that does not exist, or a `set_job`'s simulated preflight fails",
    "RF-09": "a plan's `set_job` names a template that is not declared `may_be_set_by: [plan]`",
    "RF-10": "the plan as a whole exceeds a configured limit (`max_ops`, `max_creates`, or more than one "
             "`set_job`)",
    "RF-11": "a `set_job` would give a task its first job, change an existing job's adapter or template, or "
             "replace a literal, owner-authored job block -- all owner-only moves",
    "RF-12": "a `set_job` names a task that is neither the plan's subject nor one this same plan creates",
    "RF-13": "an operation names a task outside the scope its kind may touch (the subject, a created task, or a "
             "direct neighbour)",
    "RF-14": "an operation edits a task that has already reached a terminal status",
    "RF-15": "a `create_task` sets one of the four fields a created task always inherits from its subject "
             "(`human_approval`, `escalation`, `phase`, `priority`), omits one of the four it must itself "
             "declare (`title`, `objective`, `owner_role`, `cost_category`), or a `patch_contract` touches any "
             "of the eight authority fields a plan may never set or revise",
    "RF-16": "a `patch_contract` loosens a field that may only ever add, never remove or weaken (`checks`, "
             "`test_roots`, `evidence`, `owned_paths`), or touches `acceptance` at all, which a plan may never "
             "revise",
    "RF-17": "the dependency graph a plan's edits would produce has a cycle, or leaves `resume.as: "
             "blocked_on_dependencies` waiting on nothing unfinished",
    "RF-18": "a created or patched task's contract would park it with a warning (an unconfigured role, a check "
             "outside the allow-list)",
    "RF-19": "the plan's subject no longer exists, or `expected_rev`/`subject.attempt` no longer matches the "
             "store -- the plan was proposed against a state that has since moved",
    "RF-20": "the plan's subject has already reached a terminal status, or already has an open job",
    "RF-21": "a field's own value is secret-shaped",
    "RF-22": "the plan's subject is held by the owner",
    "RF-23": "the role resolved to approve a plan is the same role that proposed it",
    "RF-24": "an inbox answer names a choice the item does not carry",
    "RF-25": "an inbox answer's `choices_digest` no longer matches the item as shown",
    "RF-26": "an operation names one of the owner-only effects, never a plan operation",
    "RF-27": "a task's `needs` block carries an unknown key, or a value of the wrong type",
    "RF-28": "a declared `needs.duration_min` exceeds the lane's resolved timeout ceiling",
    "RF-29": "`needs.resumable: true` is declared against a lane, or a job template, that does not support it",
    "RF-30": "`needs.resource` names a resource `config/routing.yaml` does not declare",
    "RF-31": "a plan selects a resource the project has not opened to a plan (`may_be_claimed_by` excludes "
             "`plan`)",
    "RF-32": "an `agent.extend` command's result would push a job's total runtime past the lane's resolved "
             "ceiling",
    "RF-33": "a task and its job's template both declare `needs.resource`, and the two disagree",
    "RF-34": "two `create_task` operations in the same plan name the same task id",
    "RF-35": "a plan's current operations no longer match the digest recorded when the owner's approval was "
             "sought for it",
}


def _rf(code: str, op_index: int | None, field_: str | None, message: str) -> Refusal:
    return Refusal(code=code, op_index=op_index, field=field_, message=message, rule=REFUSAL_RULES[code])


def _safe(message: str, layout: Layout) -> str:
    """Any message built from a value rather than written here passes through this. A refusal is written to the
    store, rendered, and quoted into the correction turn's brief, so a credential that reached a message
    would be published by the very path RF-21 exists to close."""
    return str(policy_mod.redact(message, layout))[:300]


def _shape_message(name: str, exc: ValidationError, layout: Layout) -> str:
    """A shape refusal built from the error locations alone: `str(ValidationError)` quotes every `input_value`,
    and the field is what a correction turn needs while the value is the thing that must not travel."""
    parts = []
    for e in exc.errors():
        loc = ".".join(str(x) for x in (e.get("loc") or ()))
        parts.append(f"{loc or '<operation>'} ({e.get('type')})")
    return _safe(f"{name} does not match its declared shape: " + "; ".join(dict.fromkeys(parts)), layout)


# ----------------------------------------------------------------------- scanning every string of every operation

def _iter_strings(value: Any, path: str):
    """Every string an operation carries, value and key alike: a credential- or command-shaped field *name* is as
    unscreened as a value in the same position would be, and RF-21/RF-03 bind "every string of every operation",
    not "every value"."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            child = f"{path}.{k}" if path else str(k)
            if isinstance(k, str):
                yield child, k
            yield from _iter_strings(v, child)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _iter_strings(v, f"{path}[{i}]")


def _path_param_fields(op: dict, templates: dict) -> set[str]:
    """Dotted paths, inside one `set_job` operation's own dict, that a declared `path`-typed template parameter
    may legitimately contain a path separator in (RF-03's one exemption). Empty for every other operation and for
    a `set_job` whose template is unknown (RF-05 refuses that on its own)."""
    if op.get("op") != "set_job":
        return set()
    tmpl = (templates.get(str(op.get("template"))) or {})
    params = tmpl.get("params") or {}
    out = set()
    for name, decl in params.items():
        if isinstance(decl, dict) and decl.get("type") == "path":
            out.add(f"params.{name}")
    return out


def _is_contract_content(field_path: str) -> bool:
    """A string that lives inside `create_task.task` or `patch_contract.fields` — a contract field, already
    legal to hold a path (`artifacts`, `owned_paths`) and already checked for that by
    `tasks.check_new`/`_apply_patch`. RF-03's path-separator clause (unlike its metacharacter clause, which still
    runs on this content too) is about a bare field growing a path it was never declared to carry — a task id, a
    template id, a dependency id, a `set_job` parameter — not about the contract's own path fields.

    This is a narrowing of the no-executable-value tripwire and so is stated with it: without it a `create_task` declaring
    `artifacts: ["docs/x.md"]` would be refused for the separator in a field whose whole content is a path. The
    two contract fields where a separator would have bounded or aimed an *execution* — `test_roots` and a check's
    `cwd` — are not covered by the narrowing at all, because no plan may propose either
    (`_executable_content_refusals`). `test_rf03_contract_path_fields_may_hold_a_path` and
    `test_rf03_a_path_outside_contract_content_is_refused` pin each side of the line."""
    return field_path.startswith("task.") or field_path.startswith("fields.")


# The closed, named field paths a prose sentence may be written into, exactly as a decision record spells them:
# a scalar field by its bare name, a list field by every one of its own indices. Nothing else is on this list.
_PROSE_SCALAR_FIELDS = frozenset({"title", "objective", "acceptance", "review_note"})
_PROSE_LIST_FIELDS = frozenset({"actions", "tests"})
_PROSE_LIST_INDEX_RE = re.compile(r"^(?:" + "|".join(sorted(_PROSE_LIST_FIELDS)) + r")\[\d+\]$")


def _is_prose_field(field_path: str) -> bool:
    """A string a human writes for another human to read, never a value anything runs: `task.title`,
    `task.objective`, `task.acceptance`, `task.review_note`, every `task.actions[i]`, every `task.tests[i]`, and
    the same six spellings under `fields.` instead of `task.`. Freeing one of these narrows only the
    metacharacter half of RF-03's value scan (`_command_shaped_refusals`'s own `_PROSE_KEPT_META`) — the
    control-character half, RF-21's secret-shaped scan, and RF-03's path-separator clause (already narrowed by
    `_is_contract_content`, on a different list, for a different reason) are none of them touched here.

    Five executed slots are never on this list, whatever a future field adds beside them: a check's own
    `command` and `cwd` (inside `checks[i]`, `_check_tuple`'s own shape — the string that is actually run, and
    the directory it runs in), a `set_job`'s `template` and every `params.<name>` it carries, including a slot
    declared `type: path` (`_path_param_fields` frees that slot from the separator clause only, never from this
    one), and `test_roots[i]`, the roots a check's own `cwd` is bounded by. A job's own argv is not a sixth slot
    to name: `SetJobOp` forbids the key outright (RF-04), so there is no field path here to free or keep."""
    for prefix in ("task.", "fields."):
        if not field_path.startswith(prefix):
            continue
        rest = field_path[len(prefix):]
        if rest in _PROSE_SCALAR_FIELDS or _PROSE_LIST_INDEX_RE.match(rest):
            return True
    return False


def _check_tuple(c: Any) -> tuple:
    """A check entry's whole content (command, cwd, timeout_s), whatever shape it arrives in — the task's own
    `Check` model, a plan's dict, or a bare command string — so a restatement is recognised by content and not by
    representation."""
    if isinstance(c, Check):
        return (c.command, c.cwd, c.timeout_s)
    if isinstance(c, dict):
        return (c.get("command"), c.get("cwd"), c.get("timeout_s"))
    return (c, None, None)


def _existing_contract(op: dict, tasks: dict[str, Task], created_tasks: dict[str, Task]) -> Task | None:
    tid = op.get("task")
    return tasks.get(tid) if tid in tasks else created_tasks.get(tid)


def _executable_content_refusals(op_index: int, op: dict, tasks: dict[str, Task],
                                 created_tasks: dict[str, Task]) -> list[Refusal]:
    """RF-03 for the contract's own executable content: a check (a command verification re-runs, with its own
    `cwd`) or a test root (the directory set a declared command may `cwd` into). The `checks_to_tests` normalisation has
    already moved every prose entry out of `checks` by the time this runs, so what is left in it resolves to
    something executable — which is exactly what the no-executable-value rule says a model's output never becomes.

    What counts as *authored* is a diff against the contract the task already carries (its own on the store, or
    the one this same plan is creating): an entry identical to one already there is a restatement, never refused;
    an entry the plan adds is authored, and refused whole regardless of how many of its siblings are old. A
    `create_task` has no existing contract to restate, so every entry it proposes is authored. The refusal names
    the field and how many entries it added, never an entry."""
    if op.get("op") == "create_task":
        content, prefix, existing = op.get("task"), "task", None
    elif op.get("op") == "patch_contract":
        content, prefix, existing = op.get("fields"), "fields", _existing_contract(op, tasks, created_tasks)
    else:
        return []
    if not isinstance(content, dict):
        return []
    out = []
    for key in EXECUTABLE_CONTRACT_FIELDS:
        if key not in content:
            continue
        entries = content[key]
        entries = entries if isinstance(entries, list) else [entries]
        if not entries:
            continue                       # an empty list sets nothing executable; RF-16 judges what it removes
        if key == "checks":
            old = {_check_tuple(c) for c in (existing.checks if existing is not None else [])}
            authored = [e for e in entries if _check_tuple(e) not in old]
        else:
            old = set(existing.test_roots) if existing is not None else set()
            authored = [e for e in entries if e not in old]
        if not authored:
            continue                       # every entry restates one the task's own contract already carries
        what = "check command" if key == "checks" else "test root"
        out.append(_rf("RF-03", op_index, f"{prefix}.{key}",
                       f"{prefix}.{key} proposes {len(authored)} new {what}(s); a command the supervisor runs, "
                       f"the directory it runs in and the roots that bound it are human-written contract data"))
    return out


def _command_shaped_refusals(op_index: int, op: dict, templates: dict, layout: Layout) -> list[Refusal]:
    """`field_path` walks every key and value an operation carries (`_iter_strings`), so it is itself built from
    data a plan controls — a credential-shaped *key* makes `field_path` the thing that must not travel, exactly
    as much as a value would. Both the message and the refusal's own `field` go through `_safe`, never the raw
    path, for that reason.

    A prose field (`_is_prose_field`) is screened against `_PROSE_KEPT_META` rather than the whole of
    `_SHELL_META`: a human sentence's own semicolon, bracket, backtick or line break bounds nothing, but the one
    character of `_SHELL_META` that is a control character rather than punctuation stays refused there exactly
    as it does everywhere else."""
    allowed_path_fields = _path_param_fields(op, templates)
    out = []
    for field_path, s in _iter_strings(op, ""):
        if field_path == "op":
            continue
        safe_field = _safe(field_path, layout)
        meta = _PROSE_KEPT_META if _is_prose_field(field_path) else _SHELL_META
        if any(c in s for c in meta):
            out.append(_rf("RF-03", op_index, safe_field,
                           _safe(f"{field_path!r} contains a shell metacharacter or control character", layout)))
            continue
        if (any(c in s for c in _PATH_SEP) and field_path not in allowed_path_fields
                and not _is_contract_content(field_path)):
            out.append(_rf("RF-03", op_index, safe_field,
                           _safe(f"{field_path!r} contains a path separator outside a parameter declared as a "
                                 f"path", layout)))
    return out


def _secret_shaped_refusals(op_index: int, op: dict, layout: Layout) -> list[Refusal]:
    out = []
    for field_path, s in _iter_strings(op, ""):
        if field_path == "op":
            continue
        if policy_mod.find_secrets(s, layout):
            out.append(_rf("RF-21", op_index, _safe(field_path, layout),
                           _safe(f"{field_path!r} holds a secret-shaped value", layout)))
    return out


def _redacted_reason(reason: Any, layout: Layout) -> Any:
    """`reason` is free prose outside the operations `_secret_shaped_refusals` scans, but RF-21's own rationale
    ("a plan is written to the store, rendered, and quoted into packets") holds for it exactly the same. Unlike
    an operation's own values, free text is never executed, so there is no reason to refuse the whole plan over
    it: it is redacted the same way `policy.redact` already redacts everything else headed for those same three
    places, at the one point (here) both `propose()` and `revise()` write it, so the stored document, its later
    rendering and the owner's inbox summary — all three read this same stored field back — agree by
    construction.

    `policy.redact` already recurses into a `dict`/`list`/`tuple` (keys included) and falls back to `str()` for
    anything else (`policy.py`'s own `_redact`), so a non-string `reason` — a model emitting `reason: [...]`
    rather than free prose — is screened the same way, not passed through unchanged: the rule is redact,
    not refuse, for the string shape, and this is the identical treatment for its non-string lookalike,
    not a second rule."""
    return policy_mod.redact(reason, layout)


# ----------------------------------------------------------------------- normalisation, closed

def _resolves(command: str, layout: Layout) -> bool:
    """Whether `command` is a real command rather than prose: the sole test is the project's own allow-list
    (`supervisor.verify`, resolved from `layout`, never the process's own PATH or its own working directory) —
    the same allow-list verification itself runs a declared command against, so a `checks` entry is read as
    executable here exactly when it would also be accepted there."""
    from . import verify
    return verify.permitted(command, verify.allowed_test_commands(layout))


def _normalise_fields(fields: dict, op_index: int, normalised: list[dict], layout: Layout,
                      existing_tests: list[str] | None = None,
                      existing_checks: list[Check] | None = None) -> dict:
    """`checks_to_tests`: a `checks` entry that is not an allow-listed command moves to `tests`.
    `existing_tests` (the task's current contract, for `patch_contract` only) is the base the moved entries join
    when the operation's own `fields` does not already state `tests` — so the move itself never trips RF-16 by
    discarding what the contract already carries.

    `existing_checks` is the same correction for the field the move empties: a plan correcting prose it put in
    `checks` did not ask to remove the real command already there, so a check the task already carries and this
    operation does not otherwise restate is merged back into what the move leaves behind — the move itself is
    never read as the one correction turn a refused plan gets being spent on an entry nobody touched."""
    checks = fields.get("checks")
    if not checks:
        return fields
    kept, moved = [], []
    for c in checks:
        command = c.get("command") if isinstance(c, dict) else c
        (moved if not _resolves(str(command or ""), layout) else kept).append(c)
    if not moved:
        return fields
    seen = {_check_tuple(c) for c in kept}
    for ec in existing_checks or []:
        if _check_tuple(ec) not in seen:
            kept.append(ec.model_dump(mode="json"))
            seen.add(_check_tuple(ec))
    fields = dict(fields)
    fields["checks"] = kept
    base_tests = fields["tests"] if "tests" in fields else (existing_tests or [])
    fields["tests"] = list(base_tests or []) + [
        (m.get("command") if isinstance(m, dict) else m) for m in moved]
    normalised.append({"code": "checks_to_tests", "op_index": op_index,
                       "detail": f"moved {len(moved)} checks entry(ies) with no resolvable command to tests"})
    return fields


def _normalise_dependency_op(op: dict, op_index: int, tasks: dict[str, Task], normalised: list[dict]) -> dict:
    """`dedupe_dependencies`: a dependency already present, or listed twice. `drop_complete_waits`: a dependency
    naming a task already COMPLETE is dropped — the caller (`_graph_refusals`) is responsible for RF-17 when
    dropping would empty the release, which is checked AFTER normalisation, not here.

    "Already present" is seeded from the target's own `depends_on` for `add_dependency` only (re-adding an edge
    that is already there would be the duplicate): seeding `remove_dependency` the same way would dedupe away
    the one id a removal exists to name — every id worth removing is, by definition, already present. A
    `remove_dependency` therefore only dedupes a repeated id *within its own list* (an incidental fix: the
    four-category fixed-order fixture this module's own tests exercise had never removed a real edge before)."""
    deps = list(op.get("depends_on") or [])
    target = tasks.get(op.get("task"))
    existing = set(target.depends_on) if target is not None else set()
    seed = existing if op.get("op") == "add_dependency" else set()
    out, seen, dropped_dupe, dropped_complete = [], set(seed), [], []
    for d in deps:
        if d in seen:
            dropped_dupe.append(d)
            continue
        seen.add(d)
        t = tasks.get(d)
        if op.get("op") == "add_dependency" and t is not None and t.status == TaskStatus.COMPLETE:
            dropped_complete.append(d)
            continue
        out.append(d)
    if dropped_dupe:
        normalised.append({"code": "dedupe_dependencies", "op_index": op_index,
                           "detail": f"dropped already-present or duplicated id(s): {', '.join(dropped_dupe)}"})
    if dropped_complete:
        normalised.append({"code": "drop_complete_waits", "op_index": op_index,
                           "detail": f"dropped already-COMPLETE id(s): {', '.join(dropped_complete)}"})
    op = dict(op)
    op["depends_on"] = out
    return op


def normalise(doc: dict, tasks: dict[str, Task], layout: Layout) -> tuple[dict, list[dict]]:
    """(the normalised document, the normalisations applied) — a closed list, reported and never counted
    as a refusal. Called once, before any refusal is computed, so every refusal check sees the normalised form."""
    normalised: list[dict] = []
    ops = list(doc.get("operations") or [])
    out_ops = []
    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            out_ops.append(op)
            continue
        op = dict(op)
        if op.get("op") in ("add_dependency", "remove_dependency"):
            op = _normalise_dependency_op(op, i, tasks, normalised)
        if op.get("op") == "patch_contract" and isinstance(op.get("fields"), dict):
            target = tasks.get(op.get("task"))
            op["fields"] = _normalise_fields(op["fields"], i, normalised, layout,
                                             existing_tests=list(target.tests) if target is not None else None,
                                             existing_checks=list(target.checks) if target is not None else None)
        if op.get("op") == "create_task" and isinstance(op.get("task"), dict):
            op["task"] = _normalise_fields(op["task"], i, normalised, layout)
        out_ops.append(op)
    doc = dict(doc)
    doc["operations"] = out_ops
    return doc, normalised


# ----------------------------------------------------------------------- templates (a minimal, read-only lookup;
# the loader, the probe and `needs` matching are the applier's own work — this reads only what RF-05/06/07/08/09 need)

def _load_templates(layout: Layout) -> dict:
    p = layout.config / "job_templates.yaml"
    if not p.exists():
        return {}
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return {}
    templates = data.get("templates")
    return templates if isinstance(templates, dict) else {}


# ----------------------------------------------------------------------- the scope rule — from the store

def compute_scope(doc: dict, tasks: dict[str, Task]) -> dict[str, set[str]]:
    """Two scopes, computed from the store and never from the plan: `narrow` (subject + created — what
    `patch_contract` and `set_job` may touch) and `dependency` (narrow + the subject's direct neighbours — what
    `add_dependency`/`remove_dependency` may touch)."""
    subject_id = (doc.get("subject") or {}).get("task")
    created = {op.get("task", {}).get("id") for op in (doc.get("operations") or [])
               if isinstance(op, dict) and op.get("op") == "create_task" and isinstance(op.get("task"), dict)}
    created.discard(None)
    narrow = {subject_id} | created
    neighbours = set()
    if subject_id in tasks:
        neighbours |= set(tasks[subject_id].depends_on)
        neighbours |= {t.id for t in tasks.values() if subject_id in t.depends_on}
    return {"narrow": narrow, "dependency": narrow | neighbours}


# ----------------------------------------------------------------------- per-operation refusals

def _check_create_task(i: int, op: dict, layout: Layout, tasks: dict[str, Task], subject: Task | None) -> list[Refusal]:
    task_doc = op.get("task")
    if not isinstance(task_doc, dict):
        return [_rf("RF-02", i, "task", "create_task.task must be an object (a task contract)")]
    keys = set(task_doc)
    out = []
    forbidden = keys & CREATE_FORBIDDEN_FIELDS
    missing = CREATE_REQUIRED_FIELDS - keys
    if forbidden or missing:
        why = []
        if forbidden:
            why.append(f"sets {', '.join(sorted(forbidden))} (inherited from the subject)")
        if missing:
            why.append(f"is missing {', '.join(sorted(missing))}")
        out.append(_rf("RF-15", i, "task", "create_task.task " + "; ".join(why)))
    unknown = keys - CREATE_ALLOWED_FIELDS - CREATE_FORBIDDEN_FIELDS
    if unknown:
        out.append(_rf("RF-02", i, "task",
                       _safe(f"create_task.task carries {', '.join(sorted(unknown))}, not a contract field",
                             layout)))
    # A forbidden/missing/unknown field does not stop the checks below: the shape, resource-claim and contract
    # checks still run on what the document otherwise names, so one pass can report RF-15 beside RF-17/RF-18/RF-31
    # instead of truncating here and waiting for a second correction to reach them.
    tid = task_doc.get("id")
    if not tid or (tid in tasks):
        return out + [_rf("RF-02", i, "task.id",
                          _safe(f"create_task names id {tid!r}, already a task or empty", layout))]
    combined = dict(tasks)
    inherited = {"phase": subject.phase, "human_approval": subject.human_approval, "escalation": subject.escalation,
                "priority": subject.priority} if subject is not None else {"phase": 0}
    full_doc = {**inherited, **task_doc}
    try:
        # `full_doc` is reassigned to check_new's own returned document — already run through
        # `_clear_runtime_blocks`/`_default_evidence` and validated once inside `check_new` — so the later
        # `Task.model_validate` below reads exactly what that validation passed, never the raw merge a plan
        # could still make fail (an inherited-or-unknown field of the wrong type survives the shape check above,
        # which only screens field *names*).
        full_doc, errors, warnings = tasks_mod.check_new(layout, full_doc, combined)
    except ValidationError as exc:
        # `out` still holds whatever RF-15/RF-02 the field-set check above already found: this early return
        # is reached with it non-empty exactly when an operation both sets a forbidden/missing field and fails
        # the contract shape, and both belong in the one pass the correction turn reads.
        return out + [_rf("RF-02", i, "task", _shape_message("create_task.task", exc, layout))]
    except Exception as exc:                                  # anything else check_new raises
        return out + [_rf("RF-02", i, "task",
                          _safe(f"create_task.task is not a valid task contract: {type(exc).__name__}", layout))]
    for e in errors:
        code = "RF-17" if "cycle" in e else "RF-02"
        out.append(_rf(code, i, "task", _safe(e, layout)))
    # RF-31's `may_be_claimed_by` half: a plan may name only a resource the project opened to plans. Checked on
    # the **effective** need (no job block exists on a create_task, so this is the task's own `needs.resource`
    # alone) so the permission stays the project's line of data, never something this write grants itself. Run
    # regardless of any refusal already found above, so one pass can name it beside RF-15/RF-17/RF-18.
    from . import needs as needs_mod
    refusal = needs_mod.plan_claim_refusal(layout, needs_mod.effective(full_doc.get("needs") or {}, {}))
    if refusal:
        out.append(_rf("RF-31", i, "task.needs.resource", _safe(refusal, layout)))
    if warnings:
        task_obj = Task.model_validate(full_doc)
        refusals = tasks_mod.contract_warnings([task_obj], layout)
        for w in refusals:
            if tasks_mod.is_protected_scope_warning(w):
                continue
            out.append(_rf("RF-18", i, "task", _safe(w, layout)))
    return out


def _check_dependency_op(i: int, op: dict, layout: Layout, tasks: dict[str, Task],
                         scope: dict[str, set[str]]) -> list[Refusal]:
    """Scope bounds which task an `add_dependency`/`remove_dependency` may *edit* (`op.task`) — a direct
    neighbour, the subject or a task this plan created. A `depends_on` target is not itself scope-checked: adding
    or removing an edge never touches the target task's own contract or state, and a brand-new edge's far end is,
    by definition, not yet a neighbour."""
    out = []
    tid = op.get("task")
    deps = op.get("depends_on")
    if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
        return [_rf("RF-02", i, "depends_on", f"{op.get('op')}.depends_on must be a list of task ids")]
    if tid not in scope["dependency"]:
        out.append(_rf("RF-13", i, "task",
                       _safe(f"{op.get('op')} names {tid!r}, outside the plan's scope", layout)))
    t = tasks.get(tid)
    if t is not None and t.status in (TaskStatus.COMPLETE, TaskStatus.CANCELLED):
        out.append(_rf("RF-14", i, "task",
                       _safe(f"{op.get('op')} edits {tid!r}, which is {t.status.value}", layout)))
    return out


def _check_patch_contract(i: int, op: dict, layout: Layout, tasks: dict[str, Task],
                          scope: dict[str, set[str]], created_tasks: dict[str, Task]) -> list[Refusal]:
    """A patch to a task this same plan creates is checked against the contract the plan is creating it with —
    monotonicity, the RF-02 shape check and RF-18 all see the task as it would exist once applied, not as `None`
    (a created task parked forever on an unconfigured role is exactly what RF-18 refuses on `create_task` itself;
    the patch path offers the same stall through a second operation)."""
    out = []
    tid = op.get("task")
    fields = op.get("fields")
    if not isinstance(fields, dict):
        return [_rf("RF-02", i, "fields", "patch_contract.fields must be an object")]
    if tid not in scope["narrow"]:
        out.append(_rf("RF-13", i, "task", _safe(f"patch_contract names {tid!r}, outside the plan's scope", layout)))
    t = tasks.get(tid)
    if t is None:
        t = created_tasks.get(tid)
    if t is not None and t.status in (TaskStatus.COMPLETE, TaskStatus.CANCELLED):
        out.append(_rf("RF-14", i, "task",
                       _safe(f"patch_contract edits {tid!r}, which is {t.status.value}", layout)))
    for key in fields:
        if key in AUTHORITY_FIELDS:
            out.append(_rf("RF-15", i, _safe(f"fields.{key}", layout), f"patch_contract may not touch {key!r}"))
        elif key == "acceptance":
            out.append(_rf("RF-16", i, "fields.acceptance", "patch_contract may not revise acceptance"))
        elif key not in PATCH_ALLOWED_FIELDS:
            # `key` here is whatever the plan wrote as a fields dict key, screened like any other operation
            # value (RF-21) — now that an operation the value scan already refused still reaches this check,
            # the field path built from it must be screened the same way the message already is.
            out.append(_rf("RF-02", i, _safe(f"fields.{key}", layout),
                           _safe(f"patch_contract.fields may not set {key!r} (through the dependency ops only, "
                                 f"or not at all)", layout)))
    if out or t is None:
        return out
    out += _monotonicity_refusals(i, t, fields, layout)
    if out:
        return out
    out += _patched_contract_refusals(i, t, fields, layout)
    return out


def _patched_contract_refusals(i: int, t: Task, fields: dict, layout: Layout) -> list[Refusal]:
    """RF-18 on the patch path, not only on a created task. `patch_contract` may add a `reviewer`, and a role
    routing does not configure parks the patched task exactly as it would park a new one — the reason RF-18
    exists. Only what this patch *adds* is refused: a task already carrying a warning (its own role was
    deconfigured, a check a human wrote is outside the allow-list) is not made unpatchable by it.

    The patched contract is built by validating it, which is also how `tasks.patch_task` would see it, so a
    patch whose value is of the wrong type is RF-02 here rather than a failure at apply time. A patched `artifacts`
    entry that escapes the project root is refused the same way, with `artifact_problems`' own message — the check
    `create_task` already runs on the create side — rather than passing here and only failing once the applier's
    own write-time check sees it, after the owner has approved the plan."""
    try:
        patched = Task.model_validate({**t.model_dump(mode="json"), **fields})
    except ValidationError as exc:
        return [_rf("RF-02", i, "fields", _shape_message("patch_contract.fields", exc, layout))]
    art_errors, _ = tasks_mod.artifact_problems([patched], root=layout.root)
    if art_errors:
        return [_rf("RF-02", i, "fields.artifacts", _safe(art_errors[0], layout))]
    before = set(tasks_mod.contract_warnings([t], layout))
    return [_rf("RF-18", i, "fields", _safe(w, layout))
            for w in tasks_mod.contract_warnings([patched], layout)
            if w not in before and not tasks_mod.is_protected_scope_warning(w)]


def _monotonicity_refusals(i: int, t: Task, fields: dict, layout: Layout) -> list[Refusal]:
    out = []
    for key in PATCH_ADD_ONLY_FIELDS:
        if key not in fields:
            continue
        if key == "checks":
            old = {c.command for c in t.checks}
            new = {(c.get("command") if isinstance(c, dict) else c) for c in (fields[key] or [])}
        else:
            old = set(getattr(t, key) or [])
            new = set(fields[key] or [])
        if not old <= new:
            out.append(_rf("RF-16", i, f"fields.{key}",
                           f"patch_contract removes or replaces an existing {key} entry ({sorted(old - new)})"))
    if "evidence" in fields:
        old_v = EVIDENCE_ORDER.get(t.evidence.value if hasattr(t.evidence, "value") else t.evidence)
        new_val = EVIDENCE_ORDER.get(str(fields["evidence"]))
        if old_v is None or new_val is None or new_val < old_v:
            out.append(_rf("RF-16", i, "fields.evidence", "patch_contract loosens evidence"))
    if "owned_paths" in fields:
        new_paths = fields["owned_paths"] or []
        old_paths = t.owned_paths or []
        if not isinstance(new_paths, list) or not all(isinstance(p, str) for p in new_paths):
            # The shape first, because neither check below may read a value that is not a list of strings:
            # `owned_path_problems` calls `str.startswith` and `contained` calls `Path(p)`, so a non-string
            # entry — `[None]`, what a plain YAML `- ` with no item after it produces — would raise out of
            # `validate()`, whose own contract is that it never raises. Nothing before this branch types it
            # either: `fields` is a bare dict, the content checks exempt `fields.*` from the separator clause,
            # and `normalise` leaves `owned_paths` alone. Refused here rather than left to the patched
            # contract's own `Task.model_validate` a step later, because that one does not refuse every wrong
            # shape: `Task._owned` is a `mode="before"` validator whose `EXCLUSIVE in v` is a *substring* test
            # on a bare string, so a whole-list string containing a dot would be accepted as `["."]` — the
            # exclusive scope the branch below this one exists to refuse. The value itself is never quoted back.
            out.append(_rf("RF-02", i, "fields.owned_paths",
                           "patch_contract.fields.owned_paths must be a list of paths relative to the project "
                           "root"))
            return out
        if old_paths and not new_paths:
            # Clearing a scope a task already has is a loosening whichever lane the task is on: a model-lane
            # task would stall at apply once nothing bounds its dispatched write scope, and a non-writing lane
            # would have its scope silently dropped. Checked ahead of the exclusive case below so an existing
            # exclusive scope (`old_paths == [EXCLUSIVE]`) cleared to `[]`/`null` is caught here too, not only a
            # bounded one.
            out.append(_rf("RF-16", i, "fields.owned_paths", "patch_contract clears an existing owned_paths"))
        elif EXCLUSIVE in new_paths and EXCLUSIVE not in old_paths:
            out.append(_rf("RF-16", i, "fields.owned_paths", "patch_contract widens owned_paths to exclusive"))
        elif old_paths and EXCLUSIVE not in old_paths:
            from ._vendor.contract import contained
            for p in new_paths:
                try:
                    inside = contained(p, old_paths)
                except (ValueError, OSError, TypeError):
                    # Anything `contained` -> `resolve` cannot resolve is itself outside the monotonicity
                    # guarantee, not a crash: validate() never raises (d4c6802's own named follow-up
                    # for this call site). A link anywhere on `p`'s resolved chain raises a `ValueError`;
                    # a name the platform itself rejects is an `OSError`; `TypeError` is what `Path()`
                    # gives a value that is not a path at all, which the shape check at the top of this branch
                    # already keeps away from here — guarded anyway, so this call site does not depend on a
                    # caller's screening for its own contract.
                    inside = False
                if not inside:
                    out.append(_rf("RF-16", i, "fields.owned_paths",
                                   f"patch_contract widens owned_paths beyond {old_paths} ({p!r})"))
                    break
        else:
            # Neither branch above runs for a task with no owned_paths yet (a just-created task's own
            # default, `[]`) or one already exclusive — the one chokepoint `owned_path_problems` closes at
            # create time never ran for this task's own scope, so a patch is the only place left that
            # could still hand it an out-of-root one. Checked with the same function and the same
            # message `check_new` already uses for the identical rule, RF-02 (not RF-16: this is not a
            # widening relative to an old scope — there is none to widen from — it is the new value's own
            # validity, exactly as it is at create time).
            root_problems = tasks_mod.owned_path_problems([t.model_copy(update={"owned_paths": new_paths})])
            if root_problems:
                out.append(_rf("RF-02", i, "fields.owned_paths", _safe(root_problems[0], layout)))
    return out


def _set_job_block(existing: dict, tmpl: dict, template_id: Any, params: dict) -> dict:
    """The one block `set_job` ever writes — the existing job's own keys (a parameter diff's inherited
    `timeout_s`, `stdin_file`, ...; nothing at all for a task this plan created, its first job), `adapter`
    carried over or else taken from the template, `template`/`params` replaced by this operation's own, and
    `preflight` dropped (`tasks_mod._update` writes a fresh one once the block lands). `_check_set_job`'s own
    preflight simulation and `_effect_set_job`'s actual write both build this block the same way, so the
    transcript recorded on the plan is always the transcript for what the applier is actually about to run."""
    existing = dict(existing)
    existing.pop("preflight", None)
    return {**existing, "adapter": existing.get("adapter") or tmpl.get("adapter"),
            "template": template_id, "params": dict(params)}


def _preflight_transcript_entry(i: int, layout: Layout, block: dict, task=None) -> tuple[Refusal | None, dict]:
    """Runs the real preflight (`supervisor.preflight.run`, the same check a write-time job block gets) against
    `block` — the exact block this operation would write, built by `_set_job_block` — never the weaker
    standalone checks this validator used to run on its own: a template whose declared probe fails, whose argv
    does not resolve, or whose inherited `timeout_s`/`stdin_file` no longer holds is otherwise invisible until
    the applier's own write triggers it — a stall, not a named refusal (RF-08). `task` is the stored task this
    operation writes onto, or None for one the plan creates in the same document: the preflight's declared-needs
    match reads the task's own `needs` beside the block's template, so a block whose effective need the lane
    contradicts is refused with the plan and stores nothing on any
    task. The transcript is never stored
    whole (it can carry a probe's own stdout); only its digest travels, onto `PlanReport.preflight` and from
    there onto the plan document itself, so the record a plan's own row promises survives a refusal
    as well as a pass."""
    from . import preflight as preflight_mod
    pf = preflight_mod.run(layout, block, task)
    digest = hashlib.sha256(json.dumps(pf, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    entry = {"op_index": i, "ok": bool(pf.get("ok")), "digest": digest}
    if pf.get("ok"):
        return None, entry
    detail = pf.get("detail") or {}
    refusal = _rf("RF-08", i, "template",
                 _safe(f"set_job's preflight failed ({detail.get('code', 'unknown')}): {detail.get('message', '')}",
                       layout))
    return refusal, entry


def _check_set_job(i: int, op: dict, layout: Layout, tasks: dict[str, Task], scope: dict[str, set[str]],
                   created: set[str], templates: dict, scanned: list[Refusal]) -> tuple[list[Refusal], dict | None]:
    tid = op.get("task")
    template_id = op.get("template")
    params = op.get("params")
    out = []
    if not isinstance(params, dict):
        return [_rf("RF-02", i, "params", "set_job.params must be an object")], None
    if tid not in scope["narrow"]:
        return ([_rf("RF-12", i, "task",
                     _safe(f"set_job names {tid!r}, neither the subject nor created by this plan", layout))], None)
    t = tasks.get(tid)
    if t is not None and t.status in (TaskStatus.COMPLETE, TaskStatus.CANCELLED):
        out.append(_rf("RF-14", i, "task", _safe(f"set_job edits {tid!r}, which is {t.status.value}", layout)))
    tmpl = templates.get(str(template_id))
    if tmpl is None:
        out.append(_rf("RF-05", i, "template",
                       _safe(f"template {template_id!r} is not in config/job_templates.yaml", layout)))
        return out, None
    may = tmpl.get("may_be_set_by") or []
    if "plan" not in may:
        out.append(_rf("RF-09", i, "template", _safe(f"template {template_id!r} is not may_be_set_by: [plan]", layout)))
    existing_job: dict | None = None
    if tid not in created and t is not None:
        existing_job = t.job.model_dump(exclude_none=True) if t.job is not None else None
        if not isinstance(existing_job, dict) or not existing_job.get("adapter"):
            out.append(_rf("RF-11", i, "task",
                           _safe(f"{tid!r} has no existing job; set_job may not give it a first one", layout)))
        elif not existing_job.get("template") or existing_job.get("argv") or existing_job.get("fn"):
            # A job with no `template` is a literal, owner-authored block (a bare argv or fn, never a plan's
            # own to replace): the two RF-11 branches below both guard on the existing value, so a job that
            # carries none would trip neither, and the applier would write the new template/params beside the
            # stale literal it never removes — a third shape the frontier does not admit.
            out.append(_rf("RF-11", i, "template",
                           _safe(f"{tid!r}'s existing job carries no template (a literal, owner-authored block); "
                                 "set_job may not replace it", layout)))
        else:
            if tmpl.get("adapter") and existing_job["adapter"] != tmpl["adapter"]:
                out.append(_rf("RF-11", i, "template", _safe(f"set_job would change {tid!r}'s adapter", layout)))
            existing_template = existing_job.get("template")
            if existing_template != template_id:
                out.append(_rf("RF-11", i, "template",
                               _safe(f"set_job would change {tid!r}'s template from {existing_template!r}", layout)))
    decl = tmpl.get("params") or {}
    unknown = set(params) - set(decl)
    if unknown:
        out.append(_rf("RF-06", i, "params",
                       _safe(f"set_job.params names {', '.join(sorted(unknown))}, not declared by {template_id!r}",
                             layout)))
    for name, value in params.items():
        slot = decl.get(name)
        if not isinstance(slot, dict):
            continue
        out += _param_refusals(i, name, value, slot, layout)
    preflight_entry = None
    if not out:
        # RF-31's `may_be_claimed_by` half: checked on the
        # **effective** need -- the task's own `needs.resource` (when `t` is stored; a task this same plan is
        # also creating has none visible here, the existing gap `needs.results_for(layout, None, ...)` already
        # has below) beside *this* template's own, so a plan cannot launder an owner-only claim onto itself by
        # selecting a template that carries it, even though the plan itself writes no resource name.
        from . import needs as needs_mod
        template_needs = tmpl.get("needs") if isinstance(tmpl.get("needs"), dict) else {}
        task_needs = t.needs.model_dump(exclude_none=True) if (t is not None and t.needs) else {}
        refusal = needs_mod.plan_claim_refusal(layout, needs_mod.effective(task_needs, template_needs))
        if refusal:
            out.append(_rf("RF-31", i, "template.needs.resource", _safe(refusal, layout)))
    if not out and not scanned:
        # Every earlier check in this function passed, so this is the one shape worth the cost of actually
        # running the preflight: an operation already refused on another ground (RF-06, RF-07, RF-09, RF-11,
        # RF-14) would only have that same underlying problem reported twice, under two codes, for one cause.
        # `scanned` (the value scan's own refusals, run before this check and no longer an early exit from the
        # loop) must hold the preflight back the same way: its own RF-03/RF-21 found an operation value the
        # preflight's `_substitute` would otherwise splice into a probe argv a subprocess actually runs, and a
        # refused value must never reach that subprocess merely because this function's own checks all passed.
        # The block simulated here is `_set_job_block`'s own merge, the same one `_effect_set_job` writes, so
        # whatever the existing job inherited (a parameter diff) or the template declares (a created task's
        # first job) is exactly what gets preflighted.
        block = _set_job_block(existing_job or {}, tmpl, template_id, params)
        refusal, preflight_entry = _preflight_transcript_entry(i, layout, block, t)
        if refusal is not None:
            out.append(refusal)
    return out, preflight_entry


def _param_refusals(op_index: int, name: str, value: Any, slot: dict, layout: Layout) -> list[Refusal]:
    out = []
    field_path = f"params.{name}"
    ptype = slot.get("type")
    if isinstance(value, str) and value.startswith("-") and not slot.get("allow_leading_dash"):
        out.append(_rf("RF-06", op_index, field_path, f"{field_path!r} begins with '-', not allowed for this slot"))
        return out
    if ptype == "enum" and value not in (slot.get("values") or []):
        out.append(_rf("RF-06", op_index, field_path, f"{field_path!r} is not one of {slot.get('values')}"))
    elif ptype == "int":
        if not isinstance(value, int) or isinstance(value, bool):
            out.append(_rf("RF-06", op_index, field_path, f"{field_path!r} must be an int"))
        else:
            if slot.get("min") is not None and value < slot["min"]:
                out.append(_rf("RF-06", op_index, field_path, f"{field_path!r} is below min {slot['min']}"))
            if slot.get("max") is not None and value > slot["max"]:
                out.append(_rf("RF-06", op_index, field_path, f"{field_path!r} is above max {slot['max']}"))
    elif ptype == "path":
        from ._vendor.contract import contained
        roots = slot.get("roots") or []
        try:
            inside = isinstance(value, str) and roots and contained(value, roots, layout.root)
        except (ValueError, OSError, TypeError):
            # A link anywhere on the resolved chain (`contained` -> `resolve`) is the `ValueError` case; a name
            # the platform itself rejects is an `OSError`; a value that is not a path at all is the `TypeError`
            # `Path()` gives it. None of the three is a crash: `validate()` never raises.
            inside = False
        if not inside:
            out.append(_rf("RF-07", op_index, field_path, f"{field_path!r} does not resolve inside its declared roots"))
        elif slot.get("must_exist") and not (layout.root / value).exists():
            out.append(_rf("RF-08", op_index, field_path, f"{field_path!r} does not exist"))
    pattern = slot.get("pattern")
    if pattern and isinstance(value, str):
        import re
        if not re.fullmatch(pattern, value):
            out.append(_rf("RF-06", op_index, field_path, f"{field_path!r} does not match the declared pattern"))
    return out


def _check_resume(i: int, op: dict, subject_id: str, layout: Layout) -> list[Refusal]:
    out = []
    if op.get("task") != subject_id:
        out.append(_rf("RF-13", i, "task", "resume must name the subject"))
    as_ = op.get("as", "ready")
    if as_ not in ("ready", "blocked_on_dependencies"):
        out.append(_rf("RF-02", i, "as",
                       _safe(f"resume.as {as_!r} is not ready or blocked_on_dependencies", layout)))
    return out


def _build_created_tasks(doc: dict, tasks: dict[str, Task]) -> dict[str, Task]:
    """Every `create_task` operation's task, built once as the `Task` it would be once applied — the same object
    a patch to it (RF-18, monotonicity, RF-02) and the dependency graph (`_graph_refusals`) both need, built once
    so the two never disagree about what a created task's contract holds. An operation whose own `task` does not
    validate contributes nothing here; `_check_create_task` is what refuses it."""
    subject_id = (doc.get("subject") or {}).get("task")
    subject = tasks.get(subject_id)
    inherited = {"phase": subject.phase, "human_approval": subject.human_approval, "escalation": subject.escalation,
                "priority": subject.priority} if subject is not None else {"phase": 0}
    created: dict[str, Task] = {}
    for op in doc.get("operations") or []:
        if not isinstance(op, dict):
            continue
        if op.get("op") == "create_task" and isinstance(op.get("task"), dict) and op["task"].get("id"):
            try:
                created[op["task"]["id"]] = Task.model_validate({**inherited, **op["task"], "status": "NOT_STARTED",
                                                                  "attempts": [], "result": None, "paths": []})
            except Exception:
                continue
    return created


def _graph_refusals(doc: dict, tasks: dict[str, Task], created_tasks: dict[str, Task]) -> list[Refusal]:
    """Simulate every add_dependency/remove_dependency on a copy of the graph and check for a cycle, or a subject
    left waiting on nothing (or only on tasks already COMPLETE) when `resume.as == blocked_on_dependencies`."""
    out = []
    graph = dict(tasks)
    graph.update(created_tasks)
    subject_id = (doc.get("subject") or {}).get("task")
    for op in doc.get("operations") or []:
        if not isinstance(op, dict) or op.get("op") not in ("add_dependency", "remove_dependency"):
            continue
        tid = op.get("task")
        if tid not in graph:
            continue
        deps = list(graph[tid].depends_on)
        for d in op.get("depends_on") or []:
            if op["op"] == "add_dependency" and d not in deps:
                deps.append(d)
            elif op["op"] == "remove_dependency" and d in deps:
                deps.remove(d)
        graph[tid] = graph[tid].model_copy(update={"depends_on": deps})
    for e in tasks_mod.validate_graph(graph):
        if "cycle" in e:
            out.append(_rf("RF-17", None, "operations", e))
    resume_ops = [op for op in doc.get("operations") or [] if isinstance(op, dict) and op.get("op") == "resume"]
    if resume_ops and resume_ops[-1].get("as") == "blocked_on_dependencies" and subject_id in graph:
        waits = graph[subject_id].depends_on
        live = [d for d in waits if d not in graph or graph[d].status != TaskStatus.COMPLETE]
        if not live:
            out.append(_rf("RF-17", None, "operations",
                           "resume.as is blocked_on_dependencies but the subject would wait on nothing unfinished"))
    return out


# ----------------------------------------------------------------------- the envelope and the entry point

def _envelope_refusals(doc: Any) -> list[Refusal]:
    if not isinstance(doc, dict):
        return [_rf("RF-02", None, None, "a plan must be a document (a mapping)")]
    out = []
    if not isinstance(doc.get("id"), str) or not doc.get("id", "").strip():
        out.append(_rf("RF-02", None, "id", "a plan must carry a non-empty id"))
    subject = doc.get("subject")
    if not isinstance(subject, dict) or not isinstance(subject.get("task"), str) or not subject.get("task"):
        out.append(_rf("RF-02", None, "subject", "a plan must carry subject.task"))
    if not isinstance(doc.get("operations"), list):
        out.append(_rf("RF-02", None, "operations", "operations must be a list"))
    if doc.get("plan_schema") != PLAN_SCHEMA:
        out.append(_rf("RF-01", None, "plan_schema", f"plan_schema {doc.get('plan_schema')!r} is not one this release knows"))
    return out


def validate(doc: dict, layout: Layout, tasks: dict[str, Task] | None = None,
            done: frozenset[int] | set[int] = frozenset()) -> tuple[PlanReport, list[dict]]:
    """(report, refusals) for `doc` (a plan document, already loaded from YAML). `tasks` defaults to the live
    store (`tasks_mod.load_all`); passing a snapshot lets a caller validate against the graph as it will be after
    an earlier step of the same turn, exactly as `tasks.check_new` already allows. Never raises on a malformed
    document — malformed is RF-02, not an exception — and never writes anything, anywhere: there is no applier in
    this module. A plan tripping any refusal is reported refused whole: `refusals` is non-empty and nothing in
    `report.graph_diff` should be read as describing an applied change.

    `done`: operation indices the applier has already run (the re-validation on a resumed plan,
    `_revalidate_pending` below). Skipped for their own, per-operation checks — a done `create_task`'s id now
    really is in the store, and re-checking it would refuse an operation that already succeeded — while scope
    and `created_tasks` are still built from every operation, done or not, so a later op naming what a done
    `create_task` created still resolves. The plan-level checks (exactly one `resume`, the limits, RF-34's
    duplicate id) are unaffected either way: they read the whole document, as they always have."""
    tasks = tasks_mod.load_all(layout) if tasks is None else tasks
    refusals = _envelope_refusals(doc)
    if refusals:
        return PlanReport(), [r.as_dict() for r in refusals]

    normalised_doc, normalised = normalise(doc, tasks, layout)
    ops = normalised_doc.get("operations") or []
    templates = _load_templates(layout)
    subject_id = normalised_doc["subject"]["task"]
    scope = compute_scope(normalised_doc, tasks)
    # scope["narrow"] carries every create_task id named, whether or not that op itself is a valid create (an id
    # already in the store is refused on its own ground, RF-02's own check); excluding what the store already
    # knows keeps set_job's RF-11 identity block closed on its own, not only as a side effect of that refusal.
    # A done create_task's own id is put back: by the time a resumed plan is re-validated, this same plan's
    # earlier operation really did put it in the store, and that is progress, not a collision with a task this
    # plan never asked to create.
    done_create_ids = {ops[i].get("task", {}).get("id") for i in done
                       if i < len(ops) and isinstance(ops[i], dict) and ops[i].get("op") == "create_task"
                       and isinstance(ops[i].get("task"), dict)}
    created = ((scope["narrow"] - {subject_id}) - set(tasks)) | (done_create_ids & scope["narrow"])
    created_tasks = _build_created_tasks(normalised_doc, tasks)

    out: list[Refusal] = []
    preflight_entries: list[dict] = []
    for i, op in enumerate(ops):
        if i in done:
            continue
        if not isinstance(op, dict) or not isinstance(op.get("op"), str):
            out.append(_rf("RF-02", i, "op", "every operation must be an object naming op"))
            continue
        name = op["op"]
        if name in OWNER_ONLY_EFFECTS:
            out.append(_rf("RF-26", i, "op", f"{name!r} is an owner-only effect, never a plan operation"))
            continue
        if name not in OPERATIONS:
            out.append(_rf("RF-01", i, "op", f"{name!r} is outside the closed vocabulary"))
            continue
        # The value scans first, and whatever the shape check then decides: RF-03 runs on every string of every
        # operation, which an operation skipped for its shape would not be, and an operation carrying a
        # credential must reach RF-21 before anything builds a message out of it.
        scanned = (_command_shaped_refusals(i, op, templates, layout) + _secret_shaped_refusals(i, op, layout)
                   + _executable_content_refusals(i, op, tasks, created_tasks))
        out += scanned
        try:
            _OP_MODELS[name].model_validate(op)
        except ValidationError as exc:
            code = "RF-04" if name == "set_job" else "RF-02"
            out.append(_rf(code, i, None, _shape_message(name, exc, layout)))
            continue
        # A value the scan already refused does not stop the check below: one pass should name RF-03 beside
        # whatever RF-15/RF-17/RF-18/... the operation's own check finds, not one layer at a time across
        # successive corrections. Every message built below from a plan-controlled value (`tid`, `template_id`,
        # `key`, `as_`) passes through `_safe`, so a value the scan refused is never quoted unredacted into the
        # refusal list it now shares a pass with; `_check_set_job` is also handed `scanned` itself, so a value
        # the scan refused never reaches the preflight's own subprocess either.
        if name == "create_task":
            out += _check_create_task(i, op, layout, tasks, tasks.get(subject_id))
        elif name in ("add_dependency", "remove_dependency"):
            out += _check_dependency_op(i, op, layout, tasks, scope)
        elif name == "patch_contract":
            out += _check_patch_contract(i, op, layout, tasks, scope, created_tasks)
        elif name == "set_job":
            job_refusals, pf_entry = _check_set_job(i, op, layout, tasks, scope, created, templates, scanned)
            out += job_refusals
            if pf_entry is not None:
                preflight_entries.append(pf_entry)
        elif name == "resume":
            out += _check_resume(i, op, subject_id, layout)

    # The plan-level refusals run on every document, including one carrying an owner-only effect: one correction
    # turn on this list is all the proposer gets, and a list truncated by the first refusal found spends it.
    resume_ops = [op for op in ops if isinstance(op, dict) and op.get("op") == "resume"]
    if len(resume_ops) != 1:
        out.append(_rf("RF-02", None, "operations", "a plan must carry exactly one resume operation"))
    set_job_ops = [op for op in ops if isinstance(op, dict) and op.get("op") == "set_job"]
    creates = [op for op in ops if isinstance(op, dict) and op.get("op") == "create_task"]
    # RF-34: the class a create_task op is given is keyed by its own id (authority()'s created_class), so two
    # creates naming the same id would let the second op's class quietly stand in for the first's -- refused
    # at propose(), before any item names either one.
    create_ids = [op.get("task", {}).get("id") for op in creates if isinstance(op.get("task"), dict)]
    dupes = sorted({tid for tid in create_ids if tid and create_ids.count(tid) > 1})
    if dupes:
        out.append(_rf("RF-34", None, "operations", f"create_task names {', '.join(dupes)} more than once"))
    cfg = _plan_limits(layout)
    if len(ops) > cfg["max_ops"]:
        out.append(_rf("RF-10", None, "operations", f"{len(ops)} operations exceeds plan.max_ops ({cfg['max_ops']})"))
    if len(creates) > cfg["max_creates"]:
        out.append(_rf("RF-10", None, "operations", f"{len(creates)} creates exceeds plan.max_creates ({cfg['max_creates']})"))
    if len(set_job_ops) > 1:
        out.append(_rf("RF-10", None, "operations", "more than one set_job in a plan"))
    out += _graph_refusals(normalised_doc, tasks, created_tasks)
    out += _subject_refusals(normalised_doc, layout, tasks, resume_ops[0] if resume_ops else None)

    refusal_dicts = [r.as_dict() for r in out]
    report = PlanReport(normalised=normalised, scope=sorted(scope["dependency"]), preflight=preflight_entries)
    if not refusal_dicts:
        report.graph_diff = _graph_diff(normalised_doc, tasks)
    return report, refusal_dicts


def _plan_limits(layout: Layout) -> dict:
    from . import gate as gate_mod
    doc = gate_mod.routing_doc(layout).get("plan") or {}
    return {"max_ops": int(doc.get("max_ops") or DEFAULT_MAX_OPS),
            "max_creates": int(doc.get("max_creates") or DEFAULT_MAX_CREATES),
            "max_resumes": int(doc.get("max_resumes") or DEFAULT_MAX_RESUMES)}


def _subject_refusals(doc: dict, layout: Layout, tasks: dict[str, Task],
                      resume_op: dict | None = None) -> list[Refusal]:
    """`resume_op` is this plan's own resume operation (there is always exactly one, or the plan is already
    refused on that alone): proof, via `_already_released`, that it already landed on an earlier call -- the
    crash window between the effect and `done` being journalled -- means this subject is released and no longer
    this plan's to watch. Resume is always the applier's last operation, so nothing else is still pending once it
    has; whatever happens to the subject next (the scheduler claiming it, another plan) is the next thing's
    staleness to judge, not a re-validation of a release this plan already made and proved."""
    from . import jobs as jobs_mod
    out = []
    subject = doc["subject"]
    subject_id = subject["task"]
    t = tasks.get(subject_id)
    if t is None:
        return [_rf("RF-19", None, "subject", f"subject {subject_id!r} no longer exists")]
    released = False
    if resume_op is not None:
        target = TaskStatus.BLOCKED if resume_op.get("as", "ready") == "blocked_on_dependencies" else TaskStatus.READY
        released = _already_released(t, str(doc.get("id")), target)
    if not released:
        if t.held:
            out.append(_rf("RF-22", None, "subject", f"subject {subject_id!r} is held by the owner"))
        if t.status in (TaskStatus.COMPLETE, TaskStatus.CANCELLED):
            out.append(_rf("RF-20", None, "subject", f"subject {subject_id!r} is {t.status.value}"))
        elif any(r.get("phase") in jobs_mod.OPEN_PHASES for r in jobs_mod.for_task(layout, subject_id)):
            out.append(_rf("RF-20", None, "subject", f"subject {subject_id!r} has an open job"))
    expected = doc.get("expected_rev") or {}
    if subject_id not in expected:
        # A plan that declares no rev for its own subject got no staleness check at all. `expected_rev` must name
        # every task the plan reads or writes, and the subject is read and written by every plan.
        out.append(_rf("RF-19", None, "expected_rev",
                       f"expected_rev does not name the subject {subject_id!r}, so nothing checks it is unchanged"))
    for tid, rev in expected.items():
        if tid == subject_id and released:
            continue                           # this plan's own release already landed; see the docstring above
        if tid not in tasks or tasks[tid].rev != rev:
            out.append(_rf("RF-19", None, "expected_rev",
                           f"expected_rev names {tid!r} at rev {rev}, the store disagrees"))
    current = tasks_mod.current_attempt(layout, subject_id)
    if (not released and current is not None and subject.get("attempt") is not None
            and current != subject["attempt"]):
        out.append(_rf("RF-19", None, "subject.attempt",
                       f"subject.attempt {subject['attempt']} is no longer the newest ({current})"))
    return out


def _plain(value: Any) -> Any:
    """`before`, straight off the `Task` model, is whatever pydantic actually built — a list of `Check` model
    objects for `checks`, an `Evidence` enum member for `evidence` — not the plain data `yaml.safe_dump` (what
    `store.dump` runs on the whole plan document) can write. The same conversion `_normalise_fields` already
    applies to `existing_checks`, generalised to every value a patch's `before` can hold: every member of
    PATCH_ALLOWED_FIELDS is a plain string, a list of plain strings, a list of `Check`, or an `Evidence` member —
    checked against the `Task` model directly rather than assumed — so a list is walked, a `BaseModel` is
    `model_dump(mode="json")`, an `Enum` member is its `.value`, and anything else (already plain) passes through."""
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Enum):
        return value.value
    return value


def _graph_diff(doc: dict, tasks: dict[str, Task]) -> dict:
    added, removed, patched, created = [], [], [], []
    for op in doc.get("operations") or []:
        if not isinstance(op, dict):
            continue
        if op.get("op") == "add_dependency":
            for d in op.get("depends_on") or []:
                added.append([op.get("task"), d])
        elif op.get("op") == "remove_dependency":
            for d in op.get("depends_on") or []:
                removed.append([op.get("task"), d])
        elif op.get("op") == "patch_contract":
            t = tasks.get(op.get("task"))
            before = {k: _plain(getattr(t, k)) for k in (op.get("fields") or {})} if t else {}
            patched.append({"task": op.get("task"), "before": before, "after": op.get("fields")})
        elif op.get("op") == "create_task":
            created.append((op.get("task") or {}).get("id"))
    return {"edges_added": added, "edges_removed": removed, "contract_patches": patched, "created": created}


# ----------------------------------------------------------------------- RF-23, RF-24, RF-25 — pure, ahead of
# the approval lane and the inbox's typed choices, which will call these once they exist.

def self_approval_refusal(proposer_role: str, approver_role: str) -> dict | None:
    """RF-23 `self_approval`: the approver resolved for a plan is never the role that proposed it."""
    if proposer_role == approver_role:
        return _rf("RF-23", None, "approver", f"{approver_role!r} proposed this plan and may not approve it").as_dict()
    return None


def choice_not_offered_refusal(choice_ids: list[str], answered: str) -> dict | None:
    """RF-24 `choice_not_offered`: an inbox answer naming a choice the item does not carry."""
    if answered not in choice_ids:
        return _rf("RF-24", None, "choice", f"{answered!r} is not one of this item's choices {choice_ids}").as_dict()
    return None


def choice_stale_refusal(shown_digest: str, answered_digest: str) -> dict | None:
    """RF-25 `choice_stale`: an answer whose choices_digest no longer matches the item as shown."""
    if shown_digest != answered_digest:
        return _rf("RF-25", None, "choices_digest", "this item changed, reload").as_dict()
    return None


def choices_digest(choices: list[dict]) -> str:
    return hashlib.sha256(yaml.safe_dump(choices, sort_keys=True).encode("utf-8")).hexdigest()


def operations_digest(operations: list[dict], expected_rev: dict) -> str:
    """What an `apply_plan` approval actually binds to: the operations themselves plus the store state they were
    read against, not the plan's own id. Two documents with the same operations and the same `expected_rev` hash
    equal whatever their id; changing either changes the digest."""
    payload = {"operations": operations, "expected_rev": expected_rev}
    return hashlib.sha256(yaml.safe_dump(payload, sort_keys=True).encode("utf-8")).hexdigest()


def operations_stale_refusal(approved_digest: str, current_digest: str) -> dict | None:
    """RF-35 `operations_stale`: a plan's current operations no longer hash to the digest its approval recorded."""
    if approved_digest != current_digest:
        return _rf("RF-35", None, "operations", "this plan's operations changed since the owner's approval was "
                                                  "sought; re-approve it").as_dict()
    return None


def stamp_approval(layout: Layout, plan_id: str, item_id: str, digest: str) -> dict:
    """Backfill `approval` onto a plan written before this release carried one: idempotent, and never overwrites
    an approval already recorded (by this call, by `_open_owner_choice`, or by the migration), so calling it
    twice on the same plan stamps once."""
    def fn(d):
        if not d.get("approval"):
            d["approval"] = {"item": item_id, "operations_digest": digest}
        return d
    return store.update(path_for(layout, plan_id), fn)


# ----------------------------------------------------------------------- a choice's label and detail, rendered
# from its own effect ("the label is rendered *from* the effect") — the one
# function `inbox.create()` calls for every choice it is offered, so a stored label can never promise more than
# its own effect performs. Covers the closed, twelve-effect vocabulary (OPERATIONS, OWNER_ONLY_EFFECTS) only;
# `None` for anything else, which `inbox.create()` turns into a refusal rather than a blank button.

def _op_phrase(op: dict) -> str | None:
    name = op.get("op")
    if name == "create_task":
        tid = (op.get("task") if isinstance(op.get("task"), str) else (op.get("task") or {}).get("id")) or "?"
        return f"create {tid}"
    if name == "add_dependency":
        return f"make {op.get('task', '?')} depend on {', '.join(op.get('depends_on') or []) or '?'}"
    if name == "remove_dependency":
        return f"remove {op.get('task', '?')}'s dependency on {', '.join(op.get('depends_on') or []) or '?'}"
    if name == "patch_contract":
        fields = ", ".join(sorted((op.get("fields") or {}).keys())) or "?"
        return f"update {op.get('task', '?')}'s contract ({fields})"
    if name == "set_job":
        return f"set {op.get('task', '?')}'s job to {op.get('template', '?')}"
    if name == "resume":
        as_ = op.get("as", "ready")
        if as_ == "ready":
            return f"resume {op.get('task', '?')}"
        if as_ == "blocked_on_dependencies":
            return f"unblock {op.get('task', '?')} once its dependencies finish"
        return f"resume {op.get('task', '?')} ({as_})"
    if name == "apply_plan":
        return f"apply plan {op.get('plan', '?')}"
    if name == "cancel_plan":
        return f"cancel plan {op.get('plan', '?')}"
    if name == "cancel_task":
        return f"cancel {op.get('task', '?')}"
    if name == "hold":
        return f"hold {op.get('task', '?')}"
    if name == "release_hold":
        return f"release the hold on {op.get('task', '?')}"
    if name == "diagnose_now":
        return f"run diagnosis on {op.get('task', '?')} now"
    return None


def render_choice(effect: Any) -> tuple[str | None, str | None]:
    """(label, detail) for a choice's `effect` — one operation, an owner-only effect on its own, or a list of
    plan operations applied as one transaction — derived entirely from the operation(s) it names. A single
    operation's phrase, capitalised, is the label; two or more are joined "; then " for the label and numbered
    for the detail. `(None, None)` when `effect` is not a non-empty operation or list of them, or names an
    operation outside the closed vocabulary — never a guess at what an unknown operation might mean."""
    if isinstance(effect, dict):
        ops = [effect]
    elif isinstance(effect, list) and effect:
        ops = list(effect)
    else:
        return None, None
    if any(not isinstance(op, dict) or not isinstance(op.get("op"), str) for op in ops):
        return None, None
    phrases = [_op_phrase(op) for op in ops]
    if any(p is None for p in phrases):
        return None, None
    sentences = [p[0].upper() + p[1:] for p in phrases]
    if len(sentences) == 1:
        return sentences[0], None
    return "; then ".join(sentences), "\n".join(f"{i + 1}. {s}" for i, s in enumerate(sentences))


# ----------------------------------------------------------------------- the authority classes and the approval
# lane: validation proves a plan is
# permitted, never that it is the right one, so a second, cheap reader sits between a validated plan and the
# applier for everything but routine repair. Three classes, the mapping held in `config/routing.yaml` under
# `plan.authority` so a project may tighten it without a release (never loosen: `_tightened` only ever raises an
# operation's class, never lowers one the vocabulary itself fixed).

CLASS_A, CLASS_B, CLASS_OWNER = "A", "B", "owner"
_CLASS_RANK = {CLASS_A: 0, CLASS_B: 1, CLASS_OWNER: 2}
# The four dependency/contract/release operations are routine repair (A); create_task is shaping work (B) unless
# the lane it names is metered, which raises it to the owner class; set_job is a parameter diff on an
# existing task (A, RF-11 having already refused anything else) or takes the class of the create_task it
# accompanies on a task this same plan creates — a `set_job` takes the class of the `create_task` it
# accompanies on a created one. An operation outside this table is not this release's to classify.
_BASE_OPERATION_CLASS = {"add_dependency": CLASS_A, "remove_dependency": CLASS_A, "patch_contract": CLASS_A,
                         "resume": CLASS_A, "create_task": CLASS_B, "set_job": CLASS_A}
# "Metered": paid (API credits) and human (the owner's own hours) always are; anything else a
# project lists under `limits.resource_cost_categories` (the project's single resource slot) is too.
BUILTIN_METERED_CATEGORIES = frozenset({"paid", "human"})


def metered(layout: Layout | None, cost_category: Any) -> bool:
    cat = str(getattr(cost_category, "value", cost_category) or "")
    if cat in BUILTIN_METERED_CATEGORIES:
        return True
    if layout is None:
        return False
    from . import gate as gate_mod
    return cat in gate_mod.limits(layout)["resource_cost_categories"]


def _configured_class(layout: Layout | None, op_name: str) -> str | None:
    if layout is None:
        return None
    from . import gate as gate_mod
    cfg = (gate_mod.routing_doc(layout).get("plan") or {}).get("authority") or {}
    cls = cfg.get(op_name) if isinstance(cfg, dict) else None
    return cls if cls in _CLASS_RANK else None


def _tightened(layout: Layout | None, op_name: str, cls: str) -> str:
    configured = _configured_class(layout, op_name)
    return configured if configured is not None and _CLASS_RANK[configured] > _CLASS_RANK[cls] else cls


def _plan_duration_limit_min(layout: Layout | None, task_doc: dict) -> int | None:
    """`plan.max_duration_min`, or its unconfigured default
    -- the created task's own lane policy cap in minutes, from `timeouts.resolve` called with no `needs` and no
    `job` block, so the limit is the policy cap the chain yields and never the plan's own declared duration
    (passing the declaration would make the limit equal it, so it could never bind). `None` when `layout` is not
    given: no project to resolve a lane's policy against."""
    if layout is None:
        return None
    from . import gate as gate_mod
    from . import scheduler as scheduler_mod
    from . import timeouts as timeouts_mod
    from . import capabilities as capabilities_mod
    routing = gate_mod.routing_doc(layout)
    configured = (routing.get("plan") or {}).get("max_duration_min")
    if isinstance(configured, int) and not isinstance(configured, bool) and configured > 0:
        return configured
    adapter = scheduler_mod.default_adapter_for(layout, task_doc.get("cost_category"))
    lane_shape = "plain" if adapter in ("process", "python") else "model"
    caps = capabilities_mod.for_lane(layout, adapter)
    return timeouts_mod.resolve(routing, lane=lane_shape, capabilities=caps)["hard_cap_s"] // 60


def _lane_authority_class(layout: Layout | None, task_doc: dict) -> str:
    """`CLASS_OWNER` when the lane this `create_task` op's role would actually be dispatched on --
    `scheduler.adapter_name`, built from the op's own `owner_role`/`cost_category`/`job` as a throwaway `Task`,
    the same shape `_build_created_tasks` already builds -- is one a metered cost category's own current mapping
    (built-in or a project's `cost_lanes` override) resolves to; `CLASS_B` otherwise, including when the document
    does not even validate as a task (`validate()`'s own checks are what refuse that, not this). This is the
    other half of `authority()`'s maximum, computed from what will run rather than from the `cost_category`
    label the plan's author chose: a project may route a declared-unmetered category onto a metered lane, or a
    declared-metered one onto an unmetered lane, with `cost_lanes` (`config/routing.yaml`), and either pairing
    is read here, never refused for the mismatch."""
    if not isinstance(task_doc, dict):
        return CLASS_B
    from . import scheduler as scheduler_mod
    try:
        task = Task.model_validate({"phase": 0, "title": "x", "objective": "x", **task_doc, "status": "NOT_STARTED",
                                    "attempts": [], "result": None, "paths": []})
    except Exception:
        return CLASS_B
    lane = scheduler_mod.adapter_name(task, layout)
    lanes = scheduler_mod.cost_lanes(layout)
    if any(mapped == lane and metered(layout, cat) for cat, mapped in lanes.items()):
        return CLASS_OWNER
    return CLASS_B


def authority(plan: dict, tasks: dict[str, Task], layout: Layout | None = None) -> str:
    """A | B | owner: the highest class of `plan`'s own operations. Total over the closed, six-operation
    vocabulary — an operation this table does not name (a seventh operation, or one of the owner-only effects
    `validate()` already refuses as RF-26) fires the assertion rather than falling through to a default class, so
    nothing a `validate()` bug let through reaches the applier unclassified. `tasks` is accepted for the same
    shape every other reader of a plan takes, though no operation's class depends on the store today; `layout`,
    when given, resolves a project's metered lanes, a project's configured tightening, and the lane a created
    task's role would actually be dispatched on — omitted, every create_task is judged against the built-in
    metered categories and the built-in cost lanes alone. A `create_task`'s own class is the higher of its
    declared `cost_category`'s class and its resolved lane's class (`_lane_authority_class`); the mismatch
    itself is never refused."""
    ops = [op for op in (plan.get("operations") or []) if isinstance(op, dict)]
    assert ops, "plans.authority: a plan with no operations cannot be classified"
    created_class: dict[str, str] = {}
    for op in ops:
        if op.get("op") == "create_task" and isinstance(op.get("task"), dict):
            tid = op["task"].get("id")
            cls = CLASS_OWNER if metered(layout, op["task"].get("cost_category")) else CLASS_B
            if _CLASS_RANK[_lane_authority_class(layout, op["task"])] > _CLASS_RANK[cls]:
                cls = _lane_authority_class(layout, op["task"])
            duration = (op["task"].get("needs") or {}).get("duration_min")
            if isinstance(duration, int) and not isinstance(duration, bool):
                limit = _plan_duration_limit_min(layout, op["task"])
                if limit is not None and duration > limit:
                    # Not a refusal -- raised to the owner authority class, exactly as a
                    # created task on a metered lane already is.
                    cls = CLASS_OWNER
            if tid:
                created_class[tid] = _tightened(layout, "create_task", cls)
    classes = []
    for op in ops:
        name = op.get("op")
        assert name in _BASE_OPERATION_CLASS, f"plans.authority cannot classify operation {name!r}"
        if name == "create_task":
            task = op.get("task")
            tid = task.get("id") if isinstance(task, dict) else None
            assert tid in created_class, \
                f"plans.authority cannot classify a create_task op with no id to classify ({task!r})"
            classes.append(created_class[tid])
        elif name == "set_job":
            classes.append(_tightened(layout, "set_job", created_class.get(op.get("task"), CLASS_A)))
        else:
            classes.append(_tightened(layout, name, _BASE_OPERATION_CLASS[name]))
    return max(classes, key=lambda c: _CLASS_RANK[c])


def approver_role(layout: Layout, proposer_role: str | None) -> tuple[str | None, str | None]:
    """(role, None) for class B's one approval session: the first role in `config/routing.yaml` `plan.approver`
    (an ordered list) that is not `proposer_role` (RF-23), that the project actually configures under `roles:`
    when it configures that section at all, and whose lane is not configured inactive. (None, reason) when no
    candidate qualifies — the caller raises the plan to the owner with that reason named, never silently.

    A role absent from `roles:` is unavailable here exactly as tasks.py's own contract_warnings treats it ("the
    task would wait for it forever"): a project that configures `roles:` at all and lists a `plan.approver` the
    section does not name must escalate to the owner, never mint a job for a role nothing will ever route to. A
    project that configures no `roles:` section at all skips this check, same as that other reader does."""
    from . import gate as gate_mod
    candidates = [str(r) for r in ((gate_mod.routing_doc(layout).get("plan") or {}).get("approver") or [])]
    roles_cfg = gate_mod.routing_doc(layout).get("roles")
    roles_cfg = roles_cfg if isinstance(roles_cfg, dict) else {}
    tried = []
    for role in candidates:
        refusal = self_approval_refusal(proposer_role, role) if proposer_role else None
        if refusal is not None:
            tried.append(f"{role} ({refusal['code']})")
            continue
        if roles_cfg and role not in roles_cfg:
            tried.append(f"{role} (not configured in routing.yaml roles:)")
            continue
        if gate_mod.role_inactive(layout, role):
            tried.append(f"{role} (inactive)")
            continue
        return role, None
    reason = f"no configured approver available ({'; '.join(tried)})" if tried else \
        "no configured approver available (plan.approver is empty)"
    return None, reason


# ======================================================================= the journal and the applier:
# the store holds one document per task and no multi-file transaction, so
# the plan is its own journal instead — written before the first mutation, applied in the applier's own fixed
# order (never the plan's), each operation individually idempotent, its index appended to `done` before the next
# one starts. `resume` is always last, so a crash at any point leaves the subject exactly where it already was:
# stopped. WHO may call apply() on a given plan is `authority()` above: the loop calls it directly
# for class A, holds it for a `plan_review` verdict or an owner's own `apply_plan` choice otherwise; this module
# only guarantees that whoever does, the result is ordered, idempotent and visibly stuck rather than half-applied.
#
# Status machine: proposed -> refused | awaiting_approval -> applying -> applied | stuck -> abandoned. `refused`
# and `applied` are reached from validation alone; `abandoned` is reached from `stuck` alone, and only by
# cancel_plan — the one terminal state that records a deliberate stop instead of a finish.

def plans_dir(layout: Layout) -> Path:
    return layout.state / "plans"


def path_for(layout: Layout, plan_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(plan_id))
    return plans_dir(layout) / f"{safe}.yaml"


def load_plan(layout: Layout, plan_id: str) -> dict | None:
    p = path_for(layout, plan_id)
    return store.read(p) if p.exists() else None


def all_plans(layout: Layout) -> list[dict]:
    d = plans_dir(layout)
    return [store.read(p) for p in sorted(d.glob("*.yaml"))] if d.exists() else []


def _history(doc: dict, by: str, to: str) -> list[dict]:
    hist = list(doc.get("history") or [])
    hist.append({"at": store.now_iso(), "by": by, "from": doc.get("status"), "to": to})
    return hist


def propose(layout: Layout, doc: dict, by: str = "diagnosis", proposer_role: str | None = None) -> dict:
    """Write the plan a proposing job's result names, exactly once for its whole life: a
    repeat call with the same id — a replayed ingest — returns the plan already on disk, unchanged, never a
    second validation and never a second write. What is stored as `operations` is the normalised form: the
    applier later executes exactly what was checked, never the raw proposal. The one correction turn (a
    `revisions[]` entry replacing a refused `operations`) is `revise()`'s own job; this function always writes a
    fresh plan once and leaves `revisions` empty.

    `proposer_role` is stored on the plan: the role `approver_role()` must never resolve to for this plan
    (RF-23), carried here rather than re-derived later so a plan's own approval lane always answers "never the
    proposer" from one recorded fact instead of whoever happens to call `open_plan_review()`."""
    plan_id = str(doc.get("id") or "").strip()
    if not plan_id:
        raise PlanError("a plan must carry a non-empty id")
    existing = load_plan(layout, plan_id)
    if existing is not None:
        return existing
    tasks_now = tasks_mod.load_all(layout)
    normalised_doc, _ = normalise(doc, tasks_now, layout)
    report, refusals = validate(doc, layout, tasks=tasks_now)
    base = {"plan_schema": doc.get("plan_schema"), "id": plan_id, "subject": doc.get("subject"),
            "reason": _redacted_reason(doc.get("reason"), layout), "expected_rev": doc.get("expected_rev"),
            "operations": normalised_doc.get("operations"), "revisions": [], "proposer_role": proposer_role,
            # Written whether or not the plan validates: a `set_job` refused for a failed preflight (RF-08) is
            # refused *because* this ran, and the approver of a plan that does validate needs the same transcript
            # for the one that passed — neither reader gets it from a run directory.
            "report": report.as_dict()}
    to = "refused" if refusals else "awaiting_approval"
    base["history"] = [{"at": store.now_iso(), "by": by, "from": None, "to": to}]
    if refusals:
        base["status"], base["refusals"] = "refused", refusals
    else:
        base.update({"status": "awaiting_approval", "refusals": [], "done": [], "resume_count": 0})
    store.write_new(path_for(layout, plan_id), base)
    tasks_mod.log(layout, "plan_refused" if refusals else "plan_proposed", by, plan=plan_id,
                  **({"refusals": [r["code"] for r in refusals]} if refusals else {"scope": report.scope}))
    return load_plan(layout, plan_id)


def revise(layout: Layout, plan_id: str, doc: dict, by: str) -> dict:
    """The correction turn: a plan already `refused` gets
    exactly one more proposal from the SAME job, under the same id. The refused `operations`, its own refusal
    list and its normalisations are moved into a `revisions[]` entry before the corrected form overwrites them
    — "both plans and both refusal lists" stays one document, never a sibling file. `doc` is a fresh raw
    proposal, the same shape `propose()` takes; how many times this may be called for one plan is the caller's
    own rule (`diagnosis.py` dispatches at most one correction session), not this function's — it corrects
    whatever `refused` plan it is given, however many times it is asked to."""
    existing = load_plan(layout, plan_id)
    if existing is None:
        raise PlanError(f"no such plan {plan_id!r}")
    if existing.get("status") != "refused":
        raise PlanError(f"plan {plan_id!r} is {existing.get('status')!r}, not refused; nothing to revise")
    tasks_now = tasks_mod.load_all(layout)
    normalised_doc, _ = normalise(doc, tasks_now, layout)
    report, refusals = validate(doc, layout, tasks=tasks_now)
    revision_entry = {"at": store.now_iso(), "session": by, "operations": existing.get("operations"),
                      "refusals": existing.get("refusals"),
                      "normalised": (existing.get("report") or {}).get("normalised")}

    def fn(d):
        d["revisions"] = list(d.get("revisions") or []) + [revision_entry]
        d["operations"] = normalised_doc.get("operations")
        d["reason"] = _redacted_reason(doc.get("reason"), layout)
        d["expected_rev"] = doc.get("expected_rev")
        d["report"] = report.as_dict()
        to = "refused" if refusals else "awaiting_approval"
        d["history"] = _history(d, by, to)
        d["status"] = to
        # A prior `plan_review` (its job finished, its REVISE already recorded on the plan that is now being
        # corrected) answers for the OLD operations, never these — cleared here so a corrected plan that
        # reaches `awaiting_approval` is routed by `resume_plans`'s own fresh-plan branch (a new class, a new
        # approval session if it is class B) rather than read by `_plan_review_job_live` as a parked approval
        # with nothing left to continue it. Its `approval` digest answers for those same old operations and is
        # cleared beside it — left in place, `rebind_plan_review_job`'s fresh dispatch would read it as already
        # stamped and never bind the corrected operations at all, so the plan carried a stranger's approval.
        d.pop("plan_review", None)
        d.pop("approval", None)
        if refusals:
            d["refusals"] = refusals
        else:
            d.update({"refusals": [], "done": [], "resume_count": 0})
        return d
    doc_out = store.update(path_for(layout, plan_id), fn)
    tasks_mod.log(layout, "plan_refused" if refusals else "plan_revised", by, plan=plan_id,
                  **({"refusals": [r["code"] for r in refusals]} if refusals else {"scope": report.scope}))
    return doc_out


# ----------------------------------------------------------------------- the applier's own fixed order

_EXEC_CATEGORY = {"create_task": 0, "add_dependency": 1, "remove_dependency": 1, "patch_contract": 2,
                  "set_job": 3, "resume": 4}


def _execution_order(ops: list[dict]) -> list[int]:
    """The original index of every operation, sorted by the applier's own category — never the plan's listed
    order — and stable within a category, so two operations of the same kind keep the order the plan gave them."""
    return sorted(range(len(ops)), key=lambda i: (_EXEC_CATEGORY.get(ops[i].get("op"), 99), i))


# ----------------------------------------------------------------------- one operation's effect, each idempotent
# by construction (reusing the store's own idempotent writers): a create whose id exists is a no-op
# (tasks.create), a dependency edit is a set operation (tasks.patch_task), a contract patch is an assignment
# (tasks.patch_task), set_job writes the same block again, resume is a status transition that is already a
# no-op from the target status (tasks.set_status's _NoChange).

def _effect_create_task(layout: Layout, op: dict, plan_doc: dict) -> None:
    subject_id = (plan_doc.get("subject") or {}).get("task")
    try:
        # model_dump(mode="json"): plain strings, never the enum members Task.phase/human_approval/... are typed
        # as — this document is about to be written through to YAML (tasks.create -> store.write_new), unlike
        # validate()'s own _check_create_task/_build_created_tasks, which only ever hand it to pydantic.
        subject = tasks_mod.load(layout, subject_id).model_dump(mode="json")
        inherited = {k: subject[k] for k in ("phase", "human_approval", "escalation", "priority")}
    except tasks_mod.TaskError:
        inherited = {"phase": 0}
    full_doc = {**inherited, **(op.get("task") or {})}
    tasks_mod.create(layout, full_doc, actor="plan")


def _effect_add_dependency(layout: Layout, op: dict, plan_doc: dict) -> None:
    tasks_mod.patch_task(layout, op["task"], {"add_dependency": list(op.get("depends_on") or [])}, actor="plan")


def _effect_remove_dependency(layout: Layout, op: dict, plan_doc: dict) -> None:
    tasks_mod.patch_task(layout, op["task"], {"remove_dependency": list(op.get("depends_on") or [])}, actor="plan")


def _effect_patch_contract(layout: Layout, op: dict, plan_doc: dict) -> None:
    tasks_mod.patch_task(layout, op["task"], dict(op.get("fields") or {}), actor="plan")


def _effect_set_job(layout: Layout, op: dict, plan_doc: dict) -> None:
    """The one place a plan's `set_job` becomes a stored job block: a template id and typed params only — RF-04
    already refuses anything else at validate() time, so there is nothing else here to write. The adapter is the
    one the task's existing job already names (a parameter diff, RF-11), or — on a task this plan created — the
    template's own declared adapter (its first job). Built by `_set_job_block`, the same merge `_check_set_job`
    simulated at validate() time, so the preflight transcript recorded on the plan is the transcript for this
    exact block. This does not go through `tasks._write_job`: that chokepoint judges a
    writer-supplied value, and `adapter` here is never one — it is carried over from the existing job or the
    template, not chosen by this op — so a plan's own writer-authority bound is RF-04 itself, already enforced
    before this effect ever runs."""
    templates = _load_templates(layout)
    tmpl = templates.get(str(op.get("template"))) or {}

    def fn(doc):
        doc["job"] = _set_job_block(doc.get("job") or {}, tmpl, op.get("template"), op.get("params") or {})
        # `tasks_mod._update` preflights the changed block itself.
    tasks_mod._update(layout, op["task"], fn)


def _release_note(plan_id: str) -> str:
    """The release's own signature on the subject: the note `_effect_resume` writes, and the one `_already_released`
    looks for. One string, so a retry can never disagree with what the first attempt recorded."""
    return f"released by plan {plan_id}"


def _already_released(subject: Task, plan_id: str, target: TaskStatus) -> bool:
    """Proof, not a guess, that *this* plan's release already landed on an earlier call: the subject's own
    history entry, written by `_effect_resume` with `by: plan` and this plan's note. A status check cannot carry
    that proof in either direction — a subject that is FAILED is a release this plan still owes (FAILED -> READY
    is an allowed transition, and the repair lane's subjects arrive FAILED as often as BLOCKED), while a subject
    some other actor moved off BLOCKED while `resume` was still pending was never released by this plan at all."""
    note = _release_note(plan_id)
    return any(h.get("by") == "plan" and h.get("note") == note and h.get("to") == target.value
               for h in (subject.history or []))


def _effect_resume(layout: Layout, op: dict, plan_doc: dict) -> None:
    """The release itself, always the applier's last operation — re-reads the subject fresh rather
    than trusting `plan_doc`, for two reasons a single validate() at promotion cannot cover: a Hold the
    owner places after promotion must still stop the release, and must never be cleared by this call — `resume`'s
    own `actor="plan"` is outside `tasks.AUTOMATIC_ACTORS`, which is exactly what would otherwise erase it
    (tasks.set_status) on the way to BLOCKED -> READY; and a retry that lands after this same effect already
    succeeded (the crash window between the effect and `done`) must not force the subject backwards into an
    illegal transition. Anything short of that proof is a release this plan still owes: the transition is made,
    and if the store refuses it the plan stalls visibly rather than reporting a release it never performed."""
    subject_id = (plan_doc.get("subject") or {}).get("task")
    plan_id = str(plan_doc.get("id"))
    target = TaskStatus.BLOCKED if op.get("as", "ready") == "blocked_on_dependencies" else TaskStatus.READY
    subject = tasks_mod.load(layout, subject_id)
    if subject.held:
        raise PlanError(f"subject {subject_id!r} is held by the owner; resume refused")
    if _already_released(subject, plan_id, target):
        return
    tasks_mod.set_status(layout, subject_id, target, actor="plan", note=_release_note(plan_id))


_EFFECTS = {"create_task": _effect_create_task, "add_dependency": _effect_add_dependency,
           "remove_dependency": _effect_remove_dependency, "patch_contract": _effect_patch_contract,
           "set_job": _effect_set_job, "resume": _effect_resume}


# ----------------------------------------------------------------------- the applier itself

def _log_quiet(layout: Layout, event: str, **fields) -> None:
    """Every log line inside `apply()`'s own call tree goes through here: `tasks.log` does its own file I/O on a
    lock that can time out, and each of these lines is written *after* the status write it records has already
    landed. A lost line costs the trail, never the plan — and nothing inside this call tree may raise, or one bad
    plan takes the loop's whole turn with it. `propose()`'s own line is deliberately not
    routed here: it has no status write to protect and its caller should see the failure."""
    try:
        tasks_mod.log(layout, event, "applier", **fields)
    except Exception:                                  # noqa: BLE001 - a record, never a reason to raise
        pass


def _fail_refused(layout: Layout, plan_id: str, refusals: list[dict], report: dict | None = None) -> dict:
    def fn(d):
        d["history"] = _history(d, "applier", "refused")
        d["status"] = "refused"
        d["refusals"] = refusals
        if report is not None:
            d["report"] = report               # re-validation at promotion: the same preflight transcript rule
        return d
    doc = store.update(path_for(layout, plan_id), fn)
    _log_quiet(layout, "plan_refused", plan=plan_id, refusals=[r["code"] for r in refusals])
    return doc


def _promote_to_applying(layout: Layout, plan_id: str, order: list[int], report: dict) -> dict:
    def fn(d):
        d["history"] = _history(d, "applier", "applying")
        d["status"] = "applying"
        d["done"] = []
        d["order"] = order
        d["resume_count"] = 0
        d["report"] = report
        if not d.get("approval"):
            # Reached with no approval already recorded by either human-facing route that skips
            # `_open_owner_choice`: the owner's own hand-apply route (`plan.apply`, gated to an owner identity the
            # same way `_open_owner_choice`'s button is) and a role's own `plan_review` APPROVE
            # (`apply_plan_review`, which stamps `plan_review.verdict` but never this `approval` field). Either
            # way promotion records here what `_open_owner_choice` would have stamped: the digest and the
            # re-derived class, no item id, since no inbox item was ever opened for this route — this is exactly
            # the stamp the re-classification check below later compares a resumption's class against, whichever
            # route wrote it. Left unset for class A, which asks for none of this.
            cls = authority(d, tasks_mod.load_all(layout), layout)
            if cls != CLASS_A:
                digest = operations_digest(d.get("operations") or [], d.get("expected_rev") or {})
                d["approval"] = {"operations_digest": digest, "class": cls}
        return d
    doc = store.update(path_for(layout, plan_id), fn)
    _log_quiet(layout, "plan_applying", plan=plan_id)
    return doc


def _append_done(layout: Layout, plan_id: str, idx: int) -> dict:
    def fn(d):
        done = list(d.get("done") or [])
        if idx not in done:
            done.append(idx)
        d["done"] = done
        # Absorbed in the same write, the idiom open_plan_review's own allocation uses: the only mutation
        # between this resumption and the next that re-validation should not read back as drift nobody asked
        # about is this plan's own effect, just journalled, so the rev it moved is folded in right here.
        d["expected_rev"] = _advance_expected_rev(layout, d.get("expected_rev") or {})
        # The approval's own digest is folded in the same way, for the same reason: it binds to `operations`
        # plus `expected_rev` together (`operations_digest`), so the rev just absorbed above would otherwise
        # make the next entry's digest check (`_apply_pending`, `if approval:`) read this plan's own
        # just-journalled effect as if the owner's approval had gone stale — on a plan whose operations never
        # moved. A digest changed by anything else between two resumptions (a swapped operation, an expected_rev
        # the plan itself never advanced) is still caught there, unabsorbed, on the very next entry.
        approval = d.get("approval")
        if approval and approval.get("operations_digest"):
            approval["operations_digest"] = operations_digest(d.get("operations") or [], d["expected_rev"])
        return d
    return store.update(path_for(layout, plan_id), fn)


def _advance_expected_rev(layout: Layout, expected_rev: dict) -> dict:
    """Refreshed to the store's current rev for every task this plan's own `expected_rev` already names, called
    right after one of this same plan's operations just moved one of them — the only mutation between one
    resumption and the next that re-validation (below) should not read as drift nobody asked about. A task
    `expected_rev` names that no longer loads is left exactly as stale as it truthfully is; re-validation's own
    RF-19 is what answers for it."""
    out = dict(expected_rev)
    for tid in list(out):
        try:
            out[tid] = tasks_mod.load(layout, tid).rev
        except tasks_mod.TaskError:
            continue
    return out


def _note_owner_record(layout: Layout, plan_id: str, doc: dict, role: str | None) -> None:
    """The record the owner reads instead of an item, once a class B plan applies under a role's own approval:
    a note on the subject task naming the plan, the approving role and what the plan created — so the page the
    owner already reads for that task shows it, with nothing to answer. Beside the plan document's own
    `plan_review.role` and the `plan_review_approved` log event, this is the third of the three places this
    record is kept, so the owner can read it without answering anything. Best-effort: a lock timeout here is
    never a reason to leave the plan itself unmarked applied."""
    subject_id = (doc.get("subject") or {}).get("task")
    if not subject_id or not role:
        return
    created = [p for p in (_op_phrase(op) for op in doc.get("operations") or []
                          if isinstance(op, dict) and op.get("op") != "resume") if p]
    what = "; ".join(created) or "repaired its own scope"
    try:
        tasks_mod.add_note(layout, subject_id, f"plan {plan_id} approved by {role}: {what}",
                          actor=f"plan_review:{role}")
    except Exception:                                  # noqa: BLE001 - a record, never a reason to fail apply()
        pass


def _finish_applied(layout: Layout, plan_id: str) -> dict:
    def fn(d):
        d["history"] = _history(d, "applier", "applied")
        d["status"] = "applied"
        return d
    doc = store.update(path_for(layout, plan_id), fn)
    _log_quiet(layout, "plan_applied", plan=plan_id)
    review = doc.get("plan_review") or {}
    if review.get("verdict") == "APPROVE":
        _note_owner_record(layout, plan_id, doc, review.get("role"))
    return doc


def _try_open_stuck_item(layout: Layout, plan_id: str, doc: dict) -> dict:
    """Best-effort: a `stuck` plan with no `owner_item` yet gets exactly one the moment the owner's inbox has
    room. `inbox.create` raises `InboxFull` whenever the owner's three-item cap (inbox.MAX_OPEN_PER_ROLE) is
    already spent — a routine condition, not a crash — so this never raises: the plan stays `stuck` without
    an item, and `resume_plans` retries this same call on a later turn until it succeeds. The dedup_key makes a
    retry (or a second call that races this one) return the same item rather than open a second."""
    if doc.get("owner_item"):
        return doc
    ops = doc.get("operations") or []
    completed = [f"{ops[i].get('op')}#{i}" for i in sorted(doc.get("done") or []) if i < len(ops)]
    err = doc.get("last_error") or {}
    summary, detail = inbox_mod.fit(
        f"Plan {plan_id} is stuck after {doc.get('resume_count')} attempt(s). Completed: "
        f"{', '.join(completed) or 'none'}. Failed at operation {err.get('op_index')} ({err.get('op')}): "
        f"{err.get('message')}")
    subject_id = (doc.get("subject") or {}).get("task")
    try:
        item = inbox_mod.create(layout, for_role="owner", subject=f"Plan {plan_id} is stuck", summary=summary,
                                detail=detail, kind=inbox_mod.DECISION_KIND, allowed_responses=[], free_text=True,
                                from_="applier", task_id=subject_id, dedup_key=f"plan:{plan_id}")
    except inbox_mod.InboxFull:
        _log_quiet(layout, "inbox_full", reason="plan_stuck", plan=plan_id)
        return doc
    except Exception:                                  # noqa: BLE001 - a lock timeout here is not this plan's
        _log_quiet(layout, "plan_apply_stall_unrecorded", plan=plan_id)
        return doc

    def fn(d):
        d["owner_item"] = item["id"]
        return d
    try:
        doc = store.update(path_for(layout, plan_id), fn)
    except Exception:                                  # noqa: BLE001 - the item exists (dedup_key) either way
        _log_quiet(layout, "plan_apply_stall_unrecorded", plan=plan_id)
        return doc
    _log_quiet(layout, "plan_stuck_item_opened", plan=plan_id, owner_item=item["id"],
               op_index=err.get("op_index"))
    return doc


def _mark_stuck(layout: Layout, plan_id: str, doc: dict) -> dict:
    """`status: stuck` is written on its own, before an owner item is even attempted: the owner item is a
    courtesy the inbox's own cap may defer, never a precondition for the plan itself being visibly stopped."""
    if doc.get("status") != "stuck":
        def fn(d):
            d["history"] = _history(d, "applier", "stuck")
            d["status"] = "stuck"
            return d
        try:
            doc = store.update(path_for(layout, plan_id), fn)
        except Exception:                              # noqa: BLE001 - never let a lock timeout out of apply()
            _log_quiet(layout, "plan_apply_stall_unrecorded", plan=plan_id)
            return load_plan(layout, plan_id) or doc
        _log_quiet(layout, "plan_stuck", plan=plan_id,
                   op_index=(doc.get("last_error") or {}).get("op_index"))
    return _try_open_stuck_item(layout, plan_id, doc)


def _record_stall(layout: Layout, plan_id: str, idx: int | None, op: dict | None, exc: Exception) -> dict:
    """Record one operation's failure against the plan and, past `plan.max_resumes`, mark it `stuck` — never
    letting a second failure (a full inbox, a lock timeout) escape this call and take the loop's own turn down
    with it. `idx`/`op` are `None` for a failure outside any one operation (promotion's own re-validation,
    a write the applier makes between operations) rather than inside an effect."""
    op_name = (op or {}).get("op")
    message = _safe((f"operation {idx} ({op_name}) failed: {exc}" if idx is not None else f"apply() failed: {exc}"),
                    layout)

    def fn(d):
        d["resume_count"] = int(d.get("resume_count") or 0) + 1
        d["last_error"] = {"op_index": idx, "op": op_name, "message": message}
        return d
    try:
        doc = store.update(path_for(layout, plan_id), fn)
    except Exception:                                  # noqa: BLE001 - left for the next turn to retry
        _log_quiet(layout, "plan_apply_stall_unrecorded", plan=plan_id)
        return load_plan(layout, plan_id) or {}
    limits = _plan_limits(layout)
    if doc["resume_count"] >= limits["max_resumes"]:
        return _mark_stuck(layout, plan_id, doc)
    _log_quiet(layout, "plan_apply_stalled", plan=plan_id, op_index=idx, resume_count=doc["resume_count"])
    return doc


def apply(layout: Layout, plan_id: str) -> dict:
    """Progress one plan as far as it can go in one call: `awaiting_approval` is re-validated fresh against the
    current store before the journal is written (a stale `expected_rev`, or any other refusal, is RF-19/etc.
    here, before the first mutation); `applying` resumes from `done`; `stuck` is retried the same
    way (the one effect `apply_plan` would have). `applied`, `abandoned` and `refused` are terminal and this
    is a no-op on them — calling apply() twice, or replaying the proposing job's ingest, changes nothing the
    second time. An operation's own failure (a store write that raises) is never let out of this call: it is
    recorded (`resume_count`, `last_error`) and, past `plan.max_resumes`, turned into exactly one owner item
    (`stuck`) — never re-raised, so one bad plan can never take an entire turn down with it.

    One applier at a time, per plan: a non-blocking file lock held for this whole call, so a second `apply()` on
    the same `plan_id` -- another process's direct call, a retried queued command, a resumed sweep racing the
    owner's own click -- is refused outright rather than left to wait behind the first (nothing here would ever
    release it, since nothing queues a retry of this specific call). Scoped to the plan, not the store: an
    unrelated plan's own `apply()` is untouched, and the lock is never the `store.update` lock `plans.py`'s
    individual writes already take beneath it."""
    doc = load_plan(layout, plan_id)
    if doc is None:
        raise PlanError(f"no such plan {plan_id!r}")
    status = doc.get("status")
    if status in TERMINAL_PLAN_STATUSES:
        return doc
    if status not in ("awaiting_approval", "applying", "stuck"):
        raise PlanError(f"plan {plan_id!r} is {status!r}, not ready to apply")
    lock_path = path_for(layout, plan_id).with_suffix(".applying.lock")
    try:
        lock = FileLock(lock_path, owner="plan-apply", timeout=0.0).acquire()
    except LockHeld as exc:
        raise PlanError(f"plan {plan_id!r} is already being applied by another call; refusing to run a second "
                        f"applier concurrently rather than queue behind it ({exc})") from exc
    try:
        return _apply_pending(layout, plan_id, doc, status)
    except Exception as exc:                          # noqa: BLE001 - a write between operations (promotion,
        # done, applied) failed rather than an operation's own effect: recorded the same defensive way, so a
        # lock timeout here can never take the loop's own turn down with it either.
        return _record_stall(layout, plan_id, None, None, exc)
    finally:
        lock.release()


def _history_carries_applying(doc: dict) -> bool:
    """Whether this document's own `history` carries the `applying` transition only `_promote_to_applying`
    writes. A plan found `applying` or `stuck` with no such entry was not promoted by this applier at all — it
    is either a forgery dropped straight into the store, or a document this release's own shape no longer
    recognises — and is refused on that alone, before `validate()` is ever asked about its operations."""
    return any(h.get("by") == "applier" and h.get("to") == "applying" for h in (doc.get("history") or []))


def _refuse_forged_resumption(layout: Layout, plan_id: str, doc: dict) -> dict:
    refusal = {"code": "plan-resume-forged", "op_index": None, "field": "history",
               "message": "no applier-written history entry promoted this plan to its current status; refusing "
                          "to execute it",
               "rule": "a plan found applying or stuck is resumed only when its own history carries the "
                       "applier's own promotion to that status"}
    out = _fail_refused(layout, plan_id, [refusal])
    path = path_for(layout, plan_id)
    try:
        rel = path.relative_to(layout.root).as_posix()
    except ValueError:
        rel = str(path)
    summary, detail = inbox_mod.fit(
        f"Plan {plan_id} was found {doc.get('status')!r} with no history entry showing the applier put it "
        f"there. Its document ({rel}) was refused without anything in it being executed.")
    try:
        inbox_mod.create(layout, for_role="owner", subject=f"Plan {plan_id} was not written by the applier",
                         summary=summary, detail=detail, kind=inbox_mod.DECISION_KIND, allowed_responses=[],
                         free_text=True, from_="applier", dedup_key=f"plan-forged:{plan_id}")
    except inbox_mod.InboxFull:
        _log_quiet(layout, "inbox_full", reason="plan_forged", plan=plan_id)
    return out


def _refuse_unapproved_resumption(layout: Layout, plan_id: str, doc: dict, current_class: str) -> dict:
    refusal = {"code": "plan-resume-unapproved", "op_index": None, "field": "approval",
               "message": f"this plan classifies {current_class!r}, above the one class that needs no approval, "
                          f"and carries no recorded approval naming it; refusing to execute it",
               "rule": "a plan found applying or stuck is resumed only when its class is A or a recorded "
                       "approval names it"}
    out = _fail_refused(layout, plan_id, [refusal])
    path = path_for(layout, plan_id)
    try:
        rel = path.relative_to(layout.root).as_posix()
    except ValueError:
        rel = str(path)
    summary, detail = inbox_mod.fit(
        f"Plan {plan_id} was found {doc.get('status')!r} classifying {current_class!r} with no recorded "
        f"approval naming it. Its document ({rel}) was refused without anything in it being executed.")
    try:
        inbox_mod.create(layout, for_role="owner", subject=f"Plan {plan_id} resumed above class A with no approval",
                         summary=summary, detail=detail, kind=inbox_mod.DECISION_KIND, allowed_responses=[],
                         free_text=True, from_="applier", dedup_key=f"plan-unapproved:{plan_id}")
    except inbox_mod.InboxFull:
        _log_quiet(layout, "inbox_full", reason="plan_unapproved", plan=plan_id)
    return out


def _refuse_reclassified_plan(layout: Layout, plan_id: str, doc: dict, approved_class: str, current_class: str) -> dict:
    """The operations did not change (RF-35's own digest already proved that) but what they now classify as has
    risen past the class the owner's approval covers -- a routing change moved the lane a created task's role
    would actually run on, say, between the approval and this entry. Never applied under the lower class: the
    stale approval is cleared and the plan goes back to `awaiting_approval` with a fresh owner item, at the
    class the plan reads today, exactly as a freshly validated plan would be routed (`resume_plans`)."""
    def fn(d):
        d["history"] = _history(d, "applier", "awaiting_approval")
        d["status"] = "awaiting_approval"
        d["owner_item"] = None
        d["approval"] = None
        return d
    doc = store.update(path_for(layout, plan_id), fn)
    _log_quiet(layout, "plan_reclassified", plan=plan_id, approved_class=approved_class, current_class=current_class)
    reason = f"this plan now classifies {current_class!r}, above the {approved_class!r} class it was approved at"
    return _open_owner_choice(layout, plan_id, doc, reason=reason, dedup_suffix=current_class)


def _revalidate_remaining(layout: Layout, plan_id: str, doc: dict) -> tuple[PlanReport, list[dict]]:
    """Validate what is left to do, against the store as it stands right now — not only at promotion, which is
    all today's applier ever re-checked. The full document is still what is validated (a later operation naming
    what a done `create_task` created must still resolve), but `validate()`'s own `done` carries which indices
    already ran, so an operation already in `done` is skipped for its own refusal (the id a done `create_task`
    already claimed, chief among them) before that refusal can fire on work that already ran; the plan-level
    checks this still carries (the subject's own staleness, the one-resume rule) are exactly the ones a resumed
    plan must still answer to."""
    tasks_now = tasks_mod.load_all(layout)
    done = frozenset(doc.get("done") or [])
    probe = {"plan_schema": doc.get("plan_schema"), "id": plan_id, "subject": doc.get("subject"),
            "reason": doc.get("reason"), "expected_rev": doc.get("expected_rev"),
            "operations": doc.get("operations")}
    return validate(probe, layout, tasks=tasks_now, done=done)


def _apply_pending(layout: Layout, plan_id: str, doc: dict, status: str) -> dict:
    order = _execution_order(doc.get("operations") or [])
    if status in ("applying", "stuck") and not _history_carries_applying(doc):
        return _refuse_forged_resumption(layout, plan_id, doc)
    if status in ("applying", "stuck") and not doc.get("approval"):
        # The other half of the same "resumed only if" test: class A is the one class `_open_owner_choice` never
        # opens an item for, so a legitimately promoted class A plan carries no approval and that is exactly
        # honest. Anything above A found here with no recorded approval naming it was never routed through the
        # owner's choice -- forged or not, the resumption condition this rule states is unmet either way, and it
        # is asked before validate() for the same reason the history check already is.
        resuming_class = authority(doc, tasks_mod.load_all(layout), layout)
        if resuming_class != CLASS_A:
            return _refuse_unapproved_resumption(layout, plan_id, doc, resuming_class)

    # Re-validated on every entry, not only at promotion: a plan whose remaining operations no longer validate
    # stops here rather than resuming on stale grounds. A Hold placed after promotion is not that:
    # `_refuse_held_subject` already answers for RF-22 before promotion, a Hold is a pause the owner lifts rather
    # than a defect in the plan, and `_effect_resume` below already re-reads the subject fresh and stalls visibly
    # rather than releasing it (and never clears the Hold itself) -- so a Hold placed mid-plan is left to that
    # effect, past the first entry, rather than re-validated into a terminal refusal here.
    subject_id = (doc.get("subject") or {}).get("task")
    held = status != "awaiting_approval" and getattr(tasks_mod.load_all(layout).get(subject_id), "held", False)
    report = PlanReport()
    if not held:
        report, refusals = _revalidate_remaining(layout, plan_id, doc)
        if refusals:
            return _fail_refused(layout, plan_id, refusals, report.as_dict())

    # The approval's own binding is outside that skip, held or not. Whether the owner has paused the subject says
    # nothing about whether these operations are still the ones the approval was given for, and a plan parked
    # `applying` is re-entered on every sweep -- so leaving the comparison inside the skip would make holding the
    # subject enough to walk a swapped document past its own approval.
    approval = doc.get("approval")
    if approval:
        current_digest = operations_digest(doc.get("operations") or [], doc.get("expected_rev") or {})
        stale = operations_stale_refusal(approval.get("operations_digest"), current_digest)
        if stale is not None:
            return _fail_refused(layout, plan_id, [stale], report.as_dict())
        # The class is re-derived the same way, and for the same reason: the operations did not move (the digest
        # above already proved that), but `authority()` also reads the live store and routing.yaml, and either
        # can move the lane a create_task's role would actually run on between the owner's approval and this
        # entry. An approval recorded with no class at all predates this check (stamp_approval's own migration
        # shape) and is left alone -- there is nothing to compare it against, and refusing it would refuse an
        # approval the owner already gave honestly, under the only rule that existed when they gave it.
        approved_class = approval.get("class")
        if approved_class in _CLASS_RANK:
            current_class = authority(doc, tasks_mod.load_all(layout), layout)
            if _CLASS_RANK[current_class] > _CLASS_RANK[approved_class]:
                return _refuse_reclassified_plan(layout, plan_id, doc, approved_class, current_class)

    if status == "awaiting_approval":
        doc = _promote_to_applying(layout, plan_id, order, report.as_dict())
    elif status == "stuck":
        doc = _try_open_stuck_item(layout, plan_id, doc)       # retry a deferred item before trying an effect

    if list(doc.get("order") or []) != order:
        # The stored order is re-derived from the operations and cross-checked on every call, never computed once
        # at promotion and then trusted: a truncated one would reach `applied` with operations never
        # attempted, and a reordered one would put the release before the work it releases. Neither is reachable
        # from any input today — only the applier writes this document — so a disagreement means the document is
        # not what the applier wrote, and the plan stops visibly instead of executing it.
        raise PlanError(f"plan {plan_id!r}: the stored operation order is not the one the applier computes from "
                        f"these operations; refusing to apply it")
    ops = doc.get("operations") or []
    done = set(doc.get("done") or [])
    for idx in order:
        if idx in done:
            continue
        op = ops[idx]
        try:
            _EFFECTS[op["op"]](layout, op, doc)
            doc = _append_done(layout, plan_id, idx)
        except Exception as exc:                      # noqa: BLE001 - any op (or persisting it) may fail;
            # recorded against this same op_index whether the effect itself raised or only the journal write
            # after it did (the same crash window is the effect succeeding and this write failing) - never
            # silent either way.
            return _record_stall(layout, plan_id, idx, op, exc)
        done.add(idx)
    return _finish_applied(layout, plan_id)


def cancel_plan(layout: Layout, plan_id: str, by: str = "owner") -> dict:
    """The owner's one terminal exit from `stuck`: what is in `done` stays applied, the rest
    is never attempted, and nothing is undone. Refused off any status but `stuck` — there is nothing to abandon
    on a plan that already finished, was refused, or has not started."""
    doc = load_plan(layout, plan_id)
    if doc is None:
        raise PlanError(f"no such plan {plan_id!r}")
    if doc.get("status") != "stuck":
        raise PlanError(f"plan {plan_id!r} is {doc.get('status')!r}, not stuck; cancel_plan only abandons a "
                        f"stuck plan")

    def fn(d):
        d["history"] = _history(d, by, "abandoned")
        d["status"] = "abandoned"
        return d
    doc = store.update(path_for(layout, plan_id), fn)
    tasks_mod.log(layout, "plan_abandoned", by, plan=plan_id, done=sorted(doc.get("done") or []))
    return doc


# ----------------------------------------------------------------------- routing a freshly validated plan by its
# own authority class: class A is applied on the spot (below, in `resume_plans`); the owner class opens
# exactly one inbox item carrying the `apply_plan` choice and waits for the owner. Class B opens one
# `plan_review` job, dispatched to the role `plan.approver` resolves exactly like any other agent job (prepared
# through `supervisor.dispatch`, read back by `ingest_plan_review` below, applied or refused through
# `apply_plan_review`) and waits for its typed verdict; no owner item is ever opened for it on the way in. Each
# of the two owner-facing entry points here is idempotent on the field it writes (`owner_item`), so calling
# either again once that field is set is a no-op — the sweep that drives them may run every turn without ever
# opening a second item.

def _open_owner_choice(layout: Layout, plan_id: str, doc: dict, *, reason: str | None = None,
                       dedup_suffix: str = "") -> dict:
    """Exactly one inbox item carrying the owner-only `apply_plan` choice, the owner class's own typed
    choice — a typed button, never prose. Reached by a plan whose own class is `owner` (a metered
    `create_task`); by a class B plan for which `approver_role()` found nobody available (if none is,
    the plan goes to the owner with the reason named); by a class B plan whose own approval session could not
    produce a usable decision (`ingest_plan_review`'s own fallback); by a plan found `awaiting_approval` with a
    `plan_review` naming a job
    that is not live (`_plan_review_job_live`, below) — a store written by an earlier version, a job lost, or a
    session that finished with no verdict and nothing left to continue it;
    and by `_refuse_reclassified_plan` once a prior approval no longer covers the class the plan now reads at
    (`dedup_suffix` there is the new class, so the fresh item's `dedup_key` never collides with the stale one it
    replaces — `inbox.create`'s own dedup_key rule returns an already-answered item unchanged, which would
    silently hand the owner yesterday's button instead of today's).

    The class recorded on the approval is read fresh here, from the document plus the live store, never carried
    in from a caller: the one case that matters is `_refuse_reclassified_plan`'s own reopen, where the caller's
    job was only ever to notice the drift, not to re-decide it."""
    if doc.get("owner_item"):
        return doc
    # The approval binds to what it approves, not to the plan's name: the digest is read off the document at
    # the moment it is offered, carried inside the effect the owner's button renders from (never its label —
    # a digest is provenance, never prose the owner is asked to read), and recorded here on the plan itself, so
    # the applier can re-check it at apply time without needing the inbox item at all. The class is recorded
    # beside it for the same reason: `apply()`'s own re-classification check (below) compares against this, not
    # against whatever the owner happened to see rendered in the summary.
    digest = operations_digest(doc.get("operations") or [], doc.get("expected_rev") or {})
    cls = authority(doc, tasks_mod.load_all(layout), layout)
    effect = {"op": "apply_plan", "plan": plan_id, "operations_digest": digest}
    label, _ = render_choice(effect)
    assert label is not None, "apply_plan is in OPERATIONS/OWNER_ONLY_EFFECTS; render_choice must name it"
    why = f" ({reason})" if reason else ""
    summary, detail = inbox_mod.fit(f"Plan {plan_id} needs the owner's approval{why}. {doc.get('reason') or ''}")
    subject_id = (doc.get("subject") or {}).get("task")
    dedup_key = f"plan-approval:{plan_id}" + (f":{dedup_suffix}" if dedup_suffix else "")
    try:
        item = inbox_mod.create(layout, for_role="owner", subject=f"Approve plan {plan_id}", summary=summary,
                                detail=detail, kind=inbox_mod.DECISION_KIND, choices=[{"id": "apply_plan",
                                "effect": effect}], free_text=True, from_="applier", task_id=subject_id,
                                dedup_key=dedup_key)
    except inbox_mod.InboxFull:
        _log_quiet(layout, "inbox_full", reason="plan_owner_approval", plan=plan_id)
        return doc

    def fn(d):
        d["owner_item"] = item["id"]
        d["approval"] = {"item": item["id"], "operations_digest": digest, "class": cls}
        return d
    try:
        doc = store.update(path_for(layout, plan_id), fn)
    except Exception:                                  # noqa: BLE001 - the item exists (dedup_key) either way
        _log_quiet(layout, "plan_apply_stall_unrecorded", plan=plan_id)
        return doc
    _log_quiet(layout, "plan_owner_item_opened", plan=plan_id, owner_item=item["id"])
    return doc


def _open_owner_question(layout: Layout, plan_id: str, doc: dict, role: str, question: str) -> dict:
    """The plan's other owner path: a `plan_review` verdict of `OWNER` is a question, never an
    effect — distinct from `_open_owner_choice`'s typed `apply_plan` button. Free text on the item it opens is an
    ordinary comment; the plan itself is left `awaiting_approval`, exactly where the review found it."""
    if doc.get("owner_item"):
        return doc
    summary, detail = inbox_mod.fit(question or f"{role} has a question about plan {plan_id}")
    subject_id = (doc.get("subject") or {}).get("task")
    try:
        item = inbox_mod.create(layout, for_role="owner", subject=f"{role}'s question on plan {plan_id}",
                                summary=summary, detail=detail, kind=inbox_mod.DECISION_KIND,
                                allowed_responses=[], free_text=True, from_=role, task_id=subject_id,
                                dedup_key=f"plan-review-question:{plan_id}")
    except inbox_mod.InboxFull:
        _log_quiet(layout, "inbox_full", reason="plan_review_owner", plan=plan_id)
        return doc

    def fn(d):
        d["owner_item"] = item["id"]
        d["plan_review"] = {**(d.get("plan_review") or {}), "verdict": "OWNER"}
        return d
    doc = store.update(path_for(layout, plan_id), fn)
    _log_quiet(layout, "plan_review_owner_question", plan=plan_id, role=role, owner_item=item["id"])
    return doc


PLAN_REVIEW_RESULT_CONTRACT = (
    "## Result contract\nEnd your answer with exactly one fenced JSON block:\n"
    '```json\n{"kind":"plan_review","schema_version":1,"decision":"APPROVE|REVISE|OWNER",'
    '"findings":[{"code":"...","message":"..."}],"summary":"one paragraph",'
    '"question":"(OWNER) the one decision only the owner can take"}\n```\n'
    "`APPROVE` applies every operation exactly as proposed, through the same applier the owner's own `apply_plan` "
    "choice uses. `REVISE` returns the plan refused, with `findings` quoted to whoever corrects it next — a free "
    "`message` on each is enough, a `code` is optional. `OWNER` is for a plan you cannot judge alone; `question` "
    "names the one decision only the owner can take, and the plan is left waiting for them, never refused. Do "
    "not modify anything; judge the operations as written.\n")


def _plan_review_brief(layout: Layout, doc: dict, role: str) -> str:
    """The one packet a `plan_review` job ever sends: the plan's own `reason` and normalised `operations`,
    nothing else — no role card, no attempt history — because what this session judges is the document, not the
    task's story. Screened through the same packet gate every other dispatched prompt passes (a credential- or
    secret-shaped value already cannot reach a plan's own fields, RF-21/RF-03, but the gate is the one chokepoint
    every packet goes through regardless of what wrote it)."""
    plan_id = doc.get("id")
    subject_id = (doc.get("subject") or {}).get("task")
    ops_yaml = yaml.safe_dump({"operations": doc.get("operations")}, sort_keys=False)
    text = (
        f"# Plan review for {plan_id}\n\nRole: {role}. Repository: {layout.root}\n\n"
        f"A recovery plan proposes to repair {subject_id} inside its own scope. Judge it: `APPROVE` applies it "
        "exactly as written, `REVISE` sends it back with findings naming what is wrong, `OWNER` raises the one "
        "question only the owner can answer.\n\n"
        f"## Why this plan exists\n{doc.get('reason') or ''}\n\n"
        f"## Operations\n```yaml\n{ops_yaml}```\n\n" + PLAN_REVIEW_RESULT_CONTRACT)
    return policy_mod.assert_packet_clean(text, layout, f"plan_review packet {plan_id}")


def _plan_review_task_view(layout: Layout, subject_id: str, role: str, adapter_name: str, prompt: str,
                           overrides: dict) -> Task:
    """The subject task, dispatched as the approver's own job — the same shape `diagnosis._task_view` and
    `review._review_task_view` build for their own roles: `owner_role` becomes the approver's, `job` carries the
    prompt and a `result_kind` the adapter and the ingest side both read, and the lane is confined read-only
    (`review.review_lane`) because judging a plan is reading, never writing to the repository it judges."""
    from . import review as review_mod
    task = tasks_mod.load(layout, subject_id)
    task_doc = task.model_dump(mode="json")
    task_doc["owner_role"] = role
    task_doc["job"] = {"adapter": adapter_name, "role": role, "prompt": prompt, "result_kind": "plan_review",
                       **review_mod.review_lane(layout, role), **overrides}
    return Task.model_validate(task_doc)


def rebuild_plan_review(layout: Layout, rec: dict) -> Task | None:
    """Task view for a capacity continuation or a login-failure reroute of a `plan_review` job — built the same
    way `diagnosis.rebuild` is, and read by the loop through the same `_rebuild_or_refuse` wrapper: the plan
    must still be waiting on exactly this job (the same drift guard `ingest_plan_review` applies against
    `plan_review.job`) and the subject task must still be readable, or the continuation ends with no successor,
    exactly as a diagnosis whose task moved on already does. The adapter stays the one the original job's own
    spec named (continuations and reroutes keep the approver's role; `reroute()` itself is what actually moves
    the dispatch to a different lane, by passing that lane as `loop.dispatch`'s own `adapter_name`, never by
    anything this view carries), matching `requeue()`'s own diagnosis branch, which applies no override either."""
    plan_id = rec.get("plan_review_plan")
    role = rec.get("plan_review_role")
    if not plan_id or not role:
        return None
    doc = load_plan(layout, plan_id)
    if doc is None or (doc.get("plan_review") or {}).get("job") != rec["attempt_id"]:
        return None
    subject_id = (doc.get("subject") or {}).get("task")
    try:
        tasks_mod.load(layout, subject_id)
    except tasks_mod.TaskError:
        return None
    adapter_name = (rec.get("spec") or {}).get("adapter", "claude_cli")
    prompt = _plan_review_brief(layout, doc, role)
    return _plan_review_task_view(layout, subject_id, role, adapter_name, prompt, {})


def rebind_plan_review_job(layout: Layout, plan_id: str, subject_id: str, pre_rev: int | None, new_job: str,
                           role: str) -> None:
    """A continuation or a reroute gives a `plan_review` job a fresh attempt id — `loop.dispatch`'s own
    allocation never reuses one — so the plan's own stamped job id moves with it: the same write
    `open_plan_review`'s first dispatch makes, done again here for its successor.

    `pre_rev` is the subject's own rev read before the FIRST write this whole dispatching call makes to it
    (by the caller — `loop.requeue`/`loop.reroute` each have their own earliest such write, never only the one
    inside `loop.dispatch`): `expected_rev` is refreshed to the subject's current rev only when the plan's own
    recorded value still equals `pre_rev`, the same CAS `open_plan_review`'s first dispatch uses, so a move
    something else made in this same window is never silently absorbed (`test_open_plan_review_absorbs_only_
    its_own_rev_bump...`). `None` skips the CAS and refreshes unconditionally, the same trust
    `_advance_expected_rev` already places in one of this plan's own operations — the one call site this
    covers is `_repair_reroutes()`'s torn-write recovery, where the original dispatching call's own `pre_rev`
    was only ever a local variable, lost with the process that held it, and the subject has been pinned behind
    this exact job (RF-20) the whole time since, so nothing else could have moved it in the meantime for an
    unconditional refresh to hide. Keeps `ingest_plan_review`'s drift guard recognising the session that
    actually answers for this plan, and `_plan_review_job_live` finding it, across however many continuations
    or reroutes it takes to get a verdict.

    Also where this job's own approval first binds to what it was dispatched against, and where that binding is
    carried forward rather than dropped: the very first call here (from `open_plan_review`'s own dispatch) finds
    no `approval` yet and stamps one — the digest and class `_open_owner_choice` would have stamped for the
    owner's own route, over the operations and `expected_rev` exactly as they stand at that moment, before the
    approver has read a word of them. A later call (a continuation or a reroute of the same session) finds that
    stamp already there and folds in only the one mutation this call itself may just have caused — the CAS
    absorption two lines above — and only once it has proved that mutation is ALL that moved: the stored digest
    must still match the operations as they stand now hashed against the expected_rev as it stood before this
    call touched it, the same proof `_append_done` already demands before it folds a rev bump into an approval
    mid-apply. A mismatch there means something besides the subject's rev moved since the last stamp, and the
    digest is left exactly as it was — unabsorbed, so the next comparison (RF-35, when the verdict is read) still
    catches it."""
    def fn(d):
        d["plan_review"] = {"job": new_job, "role": role}
        expected = dict(d.get("expected_rev") or {})
        old_expected = dict(expected)
        moved = False
        if subject_id in expected and (pre_rev is None or expected.get(subject_id) == pre_rev):
            try:
                current_rev = tasks_mod.load(layout, subject_id).rev
            except tasks_mod.TaskError:
                current_rev = None
            if current_rev is not None and current_rev != expected[subject_id]:
                expected[subject_id] = current_rev
                moved = True
        d["expected_rev"] = expected
        approval = d.get("approval")
        if approval and approval.get("operations_digest"):
            if moved and approval["operations_digest"] == operations_digest(d.get("operations") or [], old_expected):
                approval["operations_digest"] = operations_digest(d.get("operations") or [], expected)
        elif not approval:
            cls = authority(d, tasks_mod.load_all(layout), layout)
            if cls != CLASS_A:
                d["approval"] = {"operations_digest": operations_digest(d.get("operations") or [], expected),
                                 "class": cls}
        return d
    store.update(path_for(layout, plan_id), fn)


def open_plan_review(supervisor, plan_id: str, *, by: str = "loop") -> dict:
    """Class B's one approval session: resolve `plan.approver` (never the proposer, RF-23) and dispatch exactly
    one `plan_review` job against the plan's subject task through `supervisor.dispatch` — the same path every
    other agent job (a delivery, a review, a diagnosis) is prepared and launched by, never a second mechanism
    beside it. A new job kind, additive to the existing id derivation (`tasks.JobId`/`tasks.allocate_job`):
    attempt-scoped when the subject names an attempt (RF-19 already compares it with current_attempt),
    task-scoped like a diagnosis raised before any delivery exists only when it does not.

    `supervisor` (the running loop, not only its `layout`) is what lets this dispatch for real rather than only
    mint an id nothing would ever submit. No approver available, no adapter registered for the resolved role, or
    a packet this plan's own reason cannot pass, each escalate to the owner instead, with the reason named, never
    silently dropped; a capacity deferral caught HERE, before the job is even dispatched (`lane_for`'s own
    `CapacityDeferred`), is not one of those — it costs no attempt, no record is ever written, and the plan is
    simply revisited by a later sweep, same as any other job a lane cannot serve this turn. A deferral reported
    mid-session, once the job is already dispatched, is a different story — `loop.requeue` queues a continuation
    for the SAME `plan_review` job (`rebuild_plan_review`, `rebind_plan_review_job`), never the owner and never
    a silent stall.

    Idempotent: a plan that already carries `plan_review` or `owner_item` is returned unchanged, so a repeated
    call from the sweep never opens a second job."""
    layout = supervisor.layout
    doc = load_plan(layout, plan_id)
    if doc is None:
        raise PlanError(f"no such plan {plan_id!r}")
    if doc.get("plan_review") or doc.get("owner_item"):
        return doc
    subject = doc.get("subject") or {}
    subject_id = subject.get("task")
    role, reason = approver_role(layout, doc.get("proposer_role"))
    if role is None:
        return _open_owner_choice(layout, plan_id, doc, reason=reason)
    from . import review as review_mod
    from ._vendor.contract import CapacityDeferred
    try:
        adapter_name, overrides, _ = review_mod.lane_for(layout, role)
    except CapacityDeferred:
        tasks_mod.log(layout, "plan_review_deferred", by, plan=plan_id, role=role, reason="capacity")
        return doc                     # waits, token-free, for a later sweep -- never a reason to reach the owner
    from .adapters import REGISTRY
    if adapter_name not in REGISTRY:
        return _open_owner_choice(layout, plan_id, doc, reason=f"no adapter is registered for the {role!r} role")
    try:
        prompt = _plan_review_brief(layout, doc, role)
    except policy_mod.PolicyViolation as exc:
        from . import escalation as escalation_mod
        escalation_mod.refuse_packet(supervisor, tasks_mod.load(layout, subject_id), "plan_review packet", exc)
        return doc
    # allocate_job's own write (inside supervisor.dispatch, below) bumps the subject's rev (its job counter
    # lives there) — a mutation this function makes, not one the store owner made, so it must never read back
    # as RF-19 staleness when the review's own APPROVE later promotes this plan. `rebind_plan_review_job`
    # absorbs it (and stamps the job id), the same way for a continuation or a reroute of this exact dispatch
    # (`loop.requeue`/`loop.reroute`) later — never a second, drifting copy of this bookkeeping.
    pre_rev = tasks_mod.load(layout, subject_id).rev
    view = _plan_review_task_view(layout, subject_id, role, adapter_name, prompt, overrides)
    rec = supervisor.dispatch(view, adapter_name, note=f"plan_review:{role}", kind="plan_review",
                              extra={"plan_review_plan": plan_id, "plan_review_role": role},
                              cause="plan_review", attempt=subject.get("attempt"), parent=subject.get("job"))
    job_id = rec["attempt_id"]
    rebind_plan_review_job(layout, plan_id, subject_id, pre_rev, job_id, role)
    tasks_mod.log(layout, "plan_review_opened", by, plan=plan_id, job=job_id, role=role)
    return load_plan(layout, plan_id)


def apply_plan_review(layout: Layout, plan_id: str, verdict: str, role: str, *,
                      findings: list[dict] | None = None, question: str | None = None,
                      by: str | None = None) -> dict:
    """The `plan_review` job's typed result, applied: `APPROVE` stamps the verdict on the plan document, then
    runs the same applier an owner's `apply_plan` choice uses — once the plan actually reaches `applied`
    (`_finish_applied`), the owner's own record is written from that stamp: a note on the subject task naming
    the plan, the approving role and what it created, beside the `plan_review_approved` log event and the
    `plan_review.role` already on the document, so the owner reads this instead of answering an item. `REVISE`
    records refusal-shaped `findings` and returns the plan to `refused`, exactly as a validator's own refusal
    would — the subject task itself is left untouched, in whatever state it can leave by itself. `OWNER` opens
    one free-text item carrying the approver's `question` (`_open_owner_question`), never an effect. Refuses
    (RF-23) a verdict from any role but the one `open_plan_review` actually sent this plan to — self-approval
    under a borrowed role name is the same refusal as self-approval under the proposer's own."""
    doc = load_plan(layout, plan_id)
    if doc is None:
        raise PlanError(f"no such plan {plan_id!r}")
    review = doc.get("plan_review") or {}
    if review.get("role") != role:
        raise PlanError(f"plan {plan_id!r} was not sent to {role!r} for review")
    refusal = self_approval_refusal(doc.get("proposer_role"), role) if doc.get("proposer_role") else None
    if refusal is not None:
        raise PlanError(refusal["message"])
    by = by or f"plan_review:{role}"
    if verdict == "APPROVE":
        if review.get("verdict") != "APPROVE":
            # Stamped once, before apply() so _finish_applied can read it whichever call (this one or a later
            # resume_plans sweep) is the one that actually finishes the plan — idempotent on purpose: a repeat
            # APPROVE on an already-stamped plan writes nothing, so replaying this call on an already-applied
            # plan changes nothing either, the same guarantee apply() itself already makes.
            def fn(d):
                d["plan_review"] = {**review, "verdict": "APPROVE"}
                return d
            store.update(path_for(layout, plan_id), fn)
        tasks_mod.log(layout, "plan_review_approved", by, plan=plan_id, role=role)
        return apply(layout, plan_id)
    if verdict == "REVISE":
        refusals = list(findings or [])

        def fn(d):
            d["history"] = _history(d, by, "refused")
            d["status"] = "refused"
            d["refusals"] = refusals
            d["plan_review"] = {**review, "verdict": "REVISE"}
            return d
        doc = store.update(path_for(layout, plan_id), fn)
        tasks_mod.log(layout, "plan_refused", by, plan=plan_id, refusals=[r.get("code") for r in refusals])
        return doc
    if verdict == "OWNER":
        return _open_owner_question(layout, plan_id, doc, role, question or "")
    raise PlanError(f"plan_review verdict {verdict!r} is not APPROVE, REVISE or OWNER")


def _correction_after_revise(supervisor, task_id: str, plan_id: str, doc: dict) -> None:
    """The approver's REVISE reaches the plan's own proposing diagnosis the same way a validator's own
    refusal already does: `diagnosis._dispatch_correction`, on the SAME job. That job is terminal by now,
    but still findable by this plan's own id -- `diagnosis.dispatch` names a diagnosis job after the plan it
    goes on to propose, so `jobs.resolve` reads its `diag_*` extras back from the plan's id alone, no fresh
    lookup needed. A plan that already carries `revisions` has spent its one correction already (a checker's
    refusal, or an earlier REVISE) and goes to the owner instead, exactly as a twice-refused plan does today;
    the same route when no adapter is registered for the proposing role at all. A plan with no
    `proposer_role`, or none findable by this id (proposed some other way than a diagnosis), is left exactly
    as `apply_plan_review`'s own REVISE already left it -- a state the subject can leave by itself."""
    layout = supervisor.layout
    proposer_role = doc.get("proposer_role")
    if not proposer_role:
        return
    diag_rec = jobs_mod.resolve(layout, plan_id)
    if diag_rec is None:
        return
    try:
        task = tasks_mod.load(layout, task_id)
    except tasks_mod.TaskError:
        return
    from . import diagnosis as diagnosis_mod
    if doc.get("revisions"):
        diagnosis_mod._route_plan_to_owner(layout, task, diag_rec, proposer_role, doc,
                                           "the corrected plan was refused again")
        return
    if diagnosis_mod._dispatch_correction(supervisor, task, diag_rec, proposer_role, doc) is None:
        diagnosis_mod._route_plan_to_owner(layout, task, diag_rec, proposer_role, doc,
                                           f"no adapter is registered for the {proposer_role!r} role; the "
                                           "correction turn could not be dispatched")


def ingest_plan_review(supervisor, rec: dict, result) -> None:
    """The `plan_review` job's result, read back and handed to `apply_plan_review` — the loop's own ingest
    hook for this kind, built the same way `review.ingest`/`diagnosis.ingest` are: find the plan this job
    answers for (its own `plan_review_plan` extra), read the typed `decision`, and let `apply_plan_review`
    decide what it means. A plan no longer naming this exact job (a stale or replayed record) is discarded, the
    same drift guard `review.ingest` runs against a moved digest. A crashed, timed out or malformed decision
    never loops silently `awaiting_approval` forever: it escalates straight to the owner, the same fallback
    `diagnosis.ingest` takes for its own unusable result. `REVISE` additionally hands the now-refused
    document to `_correction_after_revise`, which finds the plan's own proposing diagnosis and gives it the
    one correction turn a checker's refusal already gets.

    RF-20 refuses a subject with any open job, and this `plan_review` job is itself the open one until it
    closes — closed here, before `apply_plan_review`'s own `APPROVE` path ever calls `apply()`, exactly as
    `diagnosis.ingest` closes its own record before `plans.propose`/`revise` run for the same reason."""
    layout = supervisor.layout
    plan_id = rec.get("plan_review_plan")
    role = rec.get("plan_review_role")
    task_id = rec["task_id"]
    doc = load_plan(layout, plan_id) if plan_id else None
    if doc is None or (doc.get("plan_review") or {}).get("job") != rec["attempt_id"]:
        tasks_mod.log(layout, "plan_review_invalidated", "loop", task=task_id, plan=plan_id)
        return
    jobs_mod.set_phase(layout, rec["attempt_id"], "DONE", result=result.status, finished=store.now_iso())
    obj = (result.raw or {}) if isinstance(result.raw, dict) else {}
    decision = str(obj.get("decision") or "").upper()
    if result.status == "FAILED" or decision not in ("APPROVE", "REVISE", "OWNER"):
        why = result.error or (f"decision {decision!r} is not APPROVE, REVISE or OWNER" if decision else
                               "no structured plan_review decision")
        tasks_mod.log(layout, "plan_review_failed", "loop", task=task_id, plan=plan_id, role=role,
                      error=str(why)[:300])
        _open_owner_choice(layout, plan_id, doc, reason=f"the {role} review did not produce a usable decision "
                                                        f"({why})")
        return
    findings = [f for f in obj.get("findings") or [] if isinstance(f, dict)]
    question = str(obj.get("question") or "")
    doc = apply_plan_review(layout, plan_id, decision, role, findings=findings or None, question=question or None,
                            by=f"plan_review:{role}")
    if decision == "REVISE":
        _correction_after_revise(supervisor, task_id, plan_id, doc)


def _refuse_held_subject(layout: Layout, plan_id: str, subject_id: str) -> dict:
    """RF-22, re-checked immediately before routing opens any approval record — a hold placed after validate()
    and before this turn must refuse here exactly as validate() itself would, never reach a human (an approver's
    `plan_review` job, an owner's `apply_plan` button) as a choice apply()'s own re-validation would refuse
    anyway (only a choice the underlying command would accept is ever offered)."""
    refusal = _rf("RF-22", None, "subject", f"subject {subject_id!r} is held by the owner").as_dict()

    def fn(d):
        d["history"] = _history(d, "loop", "refused")
        d["status"] = "refused"
        d["refusals"] = [refusal]
        return d
    doc = store.update(path_for(layout, plan_id), fn)
    tasks_mod.log(layout, "plan_refused", "loop", plan=plan_id, refusals=["RF-22"])
    return doc


def _plan_review_job_live(layout: Layout, doc: dict) -> bool:
    """Whether the job id a plan's own `plan_review` names is still open (`jobs.OPEN_PHASES`: `jobs.prepare` was
    called for it — `open_plan_review`'s own dispatch, a continuation or a reroute still in flight, or a job
    about to be launched — and nothing has closed it yet). `False` for a plan document carrying `plan_review`
    with no job behind it at all (a store an earlier version wrote before this dispatch existed, or a job lost
    after it was prepared) and equally `False` once that job's own record is `DONE` — a crash, a usage-limit
    requeue, a login-failure reroute or a malformed result each close the record one way or another
    (`ingest_plan_review`, `loop.requeue`, `loop.reroute`), and every one of them either dispatches a fresh job
    under the SAME id this field still names (never DONE while that successor is in flight) or ends the attempt
    for good — so a `DONE` record here means the session genuinely finished with nothing left to continue it,
    not merely that a record for this id exists somewhere, open or archived. `jobs.for_task` reads the archive
    too (a terminal subject's own history), which existence alone could never tell apart from a live one — this
    is what lets `resume_plans` notice and escalate rather than leaving the plan `awaiting_approval` forever with
    nothing watching it."""
    review = doc.get("plan_review") or {}
    job_id = review.get("job")
    subject_id = (doc.get("subject") or {}).get("task")
    if not job_id or not subject_id:
        return False
    return any(r.get("attempt_id") == job_id and r.get("phase") in jobs_mod.OPEN_PHASES
              for r in jobs_mod.for_task(layout, subject_id))


def resume_plans(supervisor) -> list[str]:
    """The loop's own turn: route every plan still `awaiting_approval` and
    not yet routed, then continue every plan still `applying` from its own journal. Class A applies on the spot.
    The owner class reaches the owner's one typed `apply_plan` choice (`_open_owner_choice`). Class B reaches its
    one approval session instead (`open_plan_review`) — `supervisor`, not only a `layout`, is what this needs: an
    agent job is actually dispatched here, the same way a delivery, a review or a diagnosis is. A plan already
    found `awaiting_approval` with a `plan_review` naming a job that turns out not to be live —
    `_plan_review_job_live` above — is noticed here too and escalated to the owner the same way, exactly once,
    however many sweeps run (the `owner_item` field it writes is the same idempotence guard every other entry
    point here already uses). A `stuck` plan's operations are left alone — only the owner's
    apply_plan/cancel_plan choice decides what happens to them next, never an automatic retry that would keep
    reopening the question the owner item already asked — but a `stuck` plan still missing its owner item (
    the inbox was full when it first tried) gets one more attempt to open it, independent of and never re-running
    any operation. One plan's own exception (a lock timeout `apply()` itself did not already contain) is logged
    and never stops the sweep through the rest."""
    layout = supervisor.layout
    acted = []
    tasks_now = None
    for doc in all_plans(layout):
        plan_id = doc.get("id")
        try:
            status = doc.get("status")
            if (status == "awaiting_approval" and doc.get("plan_review") and not doc.get("owner_item")
                   and not _plan_review_job_live(layout, doc)):
                _open_owner_choice(layout, plan_id, doc,
                                  reason="no plan_review job is live behind this approval record")
                acted.append(plan_id)
            elif status == "awaiting_approval" and not doc.get("plan_review") and not doc.get("owner_item"):
                tasks_now = tasks_mod.load_all(layout) if tasks_now is None else tasks_now
                subject_id = (doc.get("subject") or {}).get("task")
                subject_task = tasks_now.get(subject_id)
                if subject_task is not None and subject_task.held:
                    _refuse_held_subject(layout, plan_id, subject_id)
                    acted.append(plan_id)
                    continue
                cls = authority(doc, tasks_now, layout)
                if cls == CLASS_A:
                    apply(layout, plan_id)
                elif cls == CLASS_B:
                    open_plan_review(supervisor, plan_id)
                else:
                    _open_owner_choice(layout, plan_id, doc)
                acted.append(plan_id)
            elif status == "applying":
                apply(layout, plan_id)
                acted.append(plan_id)
            elif status == "stuck" and not doc.get("owner_item"):
                _try_open_stuck_item(layout, plan_id, doc)
        except Exception:                              # noqa: BLE001 - one plan's own failure, never the sweep's
            _log_quiet(layout, "plan_resume_error", plan=plan_id)
            continue
    return acted
