"""Deterministic post-delivery verification. `verify()` produces an Outcome bound to one artifact digest;
it never changes task status itself — only supervisor.tasks.record_verification() writes it into the task store, and only
tasks.advance() may move the task from it.

What is actually checked, and what is not:
  * every declared artifact exists — the task's own list is the floor, a worker can only add to it (loop.ingest);
  * every declared artifact lies inside the task's scoped owned_paths (no restriction in exclusive mode, `["."]`,
    where the whole tree is the task's to touch — but then nothing else writes concurrently, supervisor.gate);
  * no undeclared change inside the scoped owned_paths (sha256 manifest before/after);
  * no change anywhere else in the working tree (repo_manifest before/after) — for EVERY writing job, exclusive or
    scoped, whenever a pre-dispatch snapshot exists — except the volatile directories in EXCLUDED_DIRS at the ROOT of
    the walk only, the tool-managed trees in CACHE_DIR_NAMES at any depth, the `ignore` roots a caller passes for work
    running concurrently, and files above LARGE_FILE_BYTES which are compared by size+mtime instead of content. An
    agent can therefore still hide a write directly under runs/, state/ or models/ at the project's own root —
    those are the supervisor's own scratch, the task store and the model cache, all of which legitimately change
    while an attempt runs, but not inside a same-named folder nested anywhere else in the tree; a `.venv` or `.git`,
    by contrast, is pruned wherever it sits, since either churns on its own the same way a tool cache does;
  * for each of the task's own `test_roots` that carries its own `.venv` — the one route a declared command's
    `cwd` opens into an interpreter the tree-wide scan above can never see, since `.venv` is pruned from it at
    any depth — the digest of that interpreter's startup-executing surface alone (the interpreter binary, every
    `*.pth` file in its site-packages, `sitecustomize.py`, `usercustomize.py`), before/after (snapshot/
    _venv_startup_violations): tens of files, never the whole environment, and never asked of a test_roots entry
    that carries no `.venv` at all;
  * the task's fixed `checks` re-run here with exit 0 (always, whatever the worker reported), then the worker's
    reported tests, all from allow-listed commands, inside a bounded time budget, each refused outright if it only
    reports a version, prints help, lists what it would run, or would rewrite or exit-zero its way past a check -
    and, for a pytest or a unittest run, if its own summary reports no test actually run;
  * what those commands themselves write, once every one of them has run, on whichever lane ran them - inline,
    or the tracked verify job (supervisor.verify_job) this project's own default routes through
    (verification_job.as_job): a second repo_manifest, the same pruning as the scan above, compared against the
    first one (scan_command_writes, shared by both lanes, excused the same roots another job owns and the same
    recorded supervisor writes the scan above is) - an addition (a
    path absent from it) is recorded and never refused, a modification or a deletion of a path the first
    manifest already held is refused unless its root-relative key matches a glob in
    `verification.permitted_command_writes` (config/routing.yaml; empty until a project names one).
    `NO_EVIDENCE_TOKENS` below refuses a handful of spellings at zero cost to honest work and is kept for the
    better error message it gives when one of them fires, but it is a courtesy next to this scan, never the
    guarantee: the scan is the one check here that does not care what flag a command used to make the write, or
    whether the path is one the task owns, only whether a path the first manifest already held came out the
    other side unchanged.

A self-reported exit code is not a success marker: run_declared_tests() re-executes every command the delivery claims
to have run and trusts the observed exit code, never the agent's. The commands come from model output, so they are
matched against an allow-list (config/routing.yaml `verification.allowed_test_commands`) and executed as an argv list,
never through a shell. A command outside the allow-list is a verification failure, not a silent
skip — the same for a blank or malformed entry (code_review #3)."""
from __future__ import annotations

import fnmatch
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import routing_config
from ._vendor.contract import changed_paths, contained, manifest
from .models.task import Task
from .paths import Layout

TEST_TIMEOUT_S = 300          # per command
TEST_BUDGET_S = 900           # total for one verification: the loop is single-threaded and holds state/.lock
MAX_TEST_COMMANDS = 10
# Bare `ruff` (no subcommand) can format or fix instead of only checking, so it is not on this list - only its
# `check` form is; `permitted()` separately refuses `--fix` and the `format` subcommand even once `ruff check`
# itself matches, and refuses a command that only reports a version, prints help or lists what it would do.
ALLOWED_TEST_COMMANDS = ["pytest", "python -m pytest", "python3 -m pytest", "py -m pytest",
                         "python -m unittest", "ruff check"]
# Flags and subcommands that make a command's own exit code no evidence about the delivery: each only reports a
# version, prints help, or lists what pytest or ruff would run or how ruff is configured (`--collect-only`,
# `--co`, ruff's own `--show-files`, `--show-settings`), without running or checking anything - or (ruff's
# `--fix`, `--fix-only`, `format`, `--add-noqa`) rewrites the files it is pointed at instead of only reporting on
# them, or (ruff's `--exit-zero`, `-e`) makes its own exit code always 0 regardless of what it finds, so a clean
# exit is no evidence the check even passed, or (ruff's `--diff`) only previews the fixes it could make and exits
# non-zero only when there is a fixable finding, so a violation it cannot fix is neither reported nor counted -
# the same "checks nothing" harm as an always-0 exit, reached through a mode rather than a flag that disables
# reporting outright. Or (ruff's `--stdin-filename`, or a bare `-` naming the input itself) reads the code to
# check from standard input instead of from the path it names, and this module's own re-run gives the child no
# input of its own, so the check lints an empty stream and reports nothing about the file or package it was
# pointed at - the same "checks nothing" harm again, reached through where the input comes from rather than
# through a flag or a mode. Checked in `permitted()`, so none of these ever reaches a subprocess no matter which
# allow-list entry would otherwise match. What no token here can catch: a check narrowed by its own configuration
# until nothing can fire (ruff's `--ignore` of the one code that would fire, or an equivalently empty `--select`)
# - a legitimate narrowing and a neutered one share no flag a list could single out. None of this is about what a
# command writes outside the check it was declared for: that class is closed by the post-command scan
# (command_write_violations, below), which compares the tree itself rather than a token. This list is kept
# beside it as a courtesy - a refusal that names a flag is a better error message than one that only names a
# path - never as the guarantee the scan now is.
NO_EVIDENCE_TOKENS = {"--version", "--help", "-h", "--collect-only", "--co", "--fix", "--fix-only", "format",
                      "--exit-zero", "-e", "--add-noqa", "--show-files", "--show-settings", "--diff",
                      "--stdin-filename", "-"}
# Tool-managed trees the repo-wide scan prunes at ANY depth, however deeply a project nests one: a cache
# regenerates itself, and a git object store or a virtual environment churns on its own, wherever either sits -
# none of that is ever evidence about what an agent wrote, and pruning only the root copy would let a *nested*
# one's own churn read as a scoped task's undeclared write.
CACHE_DIR_NAMES = {".ruff_cache", ".pytest_cache", "__pycache__", "node_modules", ".git", ".venv", ".idea", ".vs"}
# The supervisor's own run dirs, task store, model cache and upload/secret scratch - pruned only at the ROOT of
# the walk (repo_manifest): a *nested* folder that happens to share one of these names (a package's own
# "src/models/", a plugin's own "state/") is an ordinary part of the tree, not the supervisor's scratch, and a
# write inside it must still be seen.
EXCLUDED_DIRS = {"runs", "state", "models", "secrets", "uploads"}
# Rendered views (supervisor.render): the supervisor rewrites these every iteration, so they are never evidence about
# what an agent wrote.
EXCLUDED_FILES = {"STATE.md", "TASKS.md", "ISSUES.md", "DECISIONS.md", "HUMAN_INBOX.md", "OWNER_TASKS.md"}
LARGE_FILE_BYTES = 32 * 1024 * 1024
# The supervisor's own writes into the working tree (the Control Center's Settings edits to config/routing.yaml), one
# JSON line each under state/runtime/. The owner changes settings while agents run; before 2.1.1 the next
# verification counted that edit as the running delivery's undeclared write, and the retry reverted it.
OWN_WRITES = "own_writes.jsonl"
# A dispatched job (or the loop process itself, via supervisor.launcher) carries these on its own os.environ:
# SUPERVISOR_ATTEMPT/SUPERVISOR_JOB/SUPERVISOR_ATTEMPT_NO/SUPERVISOR_RUN_DIR name *this* verification's own job
# (adapters/process.py), SUPERVISOR_ROOT is the loop's launch marker (launcher.py), SUPERVISOR_PROGRESS_FILE
# points at this job's own PROGRESS.json (progress.py). None of them are a declared command's business: seen
# once, a tool's self-tests wrote into the dispatched job's own run directory because SUPERVISOR_RUN_DIR had
# leaked into it. Kept for the names it already documents and for the plugin API (supervisor.testing checks the
# two it still carries); the actual filter below drops every `SUPERVISOR_*` name, not only these six, so a
# marker this release never named still cannot reach a declared command.
JOB_CONTROL_ENV_VARS = ("SUPERVISOR_ATTEMPT", "SUPERVISOR_JOB", "SUPERVISOR_ATTEMPT_NO", "SUPERVISOR_RUN_DIR",
                        "SUPERVISOR_ROOT", "SUPERVISOR_PROGRESS_FILE")


def declared_test_env(layout: Layout | None = None,
                      base_names: tuple[str, ...] | list[str] | None = None) -> dict[str, str]:
    """The environment a declared command runs under: the same declared
    *base* allow-list a process job's own subprocess starts from (`envconfig.base_names`) — never this
    process's whole `os.environ`, which is how a vendor variable the project never named in `config/routing.yaml`
    used to reach a declared command just because the loop's own launching session happened to carry it — with
    every `SUPERVISOR_*` name dropped regardless of whether it is on the base (the loop's own identity markers
    are never a declared command's business). `base_names`, when given (a dispatch-time conditions record,
    `resolved_conditions`), is used instead of reading `config/routing.yaml` live, so a base widened or
    narrowed after dispatch never reaches this attempt's own commands."""
    from . import envconfig
    base = base_names if base_names is not None else envconfig.base_names(layout)
    env = {k: os.environ[k] for k in base if k in os.environ and not k.startswith("SUPERVISOR_")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def declared_environment(layout: Layout | None = None) -> dict[str, str]:
    """The pinned (interpreter, cwd, PATH) a declared command with no `cwd` override runs under by default —
    the one triple `run_declared_tests` actually uses for that case, recorded on `verification.json` and stated
    verbatim in the worker's own brief (`packets.result_contract_delivery`), so a disagreement between what ran
    and what was promised is visible instead of inferred."""
    root = str(layout.root) if layout is not None else os.getcwd()
    env = declared_test_env(layout)
    return {"interpreter": sys.executable, "cwd": root, "path": env.get("PATH", "")}


def record_own_write(layout: Layout, rel: str, before: bytes | None, after: bytes | None, actor: str,
                     why: str = "") -> None:
    """Record that the supervisor replaces root-relative `rel`, holding `before` (None: absent), with `after`
    (None: the write deletes `rel` rather than leaving content, as a residue revert does). Called BEFORE the
    write: a crash between the two leaves a transition nothing took, never a supervisor write that verification
    blames on an agent."""
    import hashlib
    import json

    from .store import now_iso
    entry = {"ts": now_iso(), "path": rel, "before": hashlib.sha256(before).hexdigest() if before is not None else None,
             "after": hashlib.sha256(after).hexdigest() if after is not None else None, "actor": actor, "why": why}
    p = layout.runtime / OWN_WRITES
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
        f.flush()
        os.fsync(f.fileno())


def own_transitions(layout: Layout) -> dict[str, set[tuple[str | None, str | None]]]:
    """path -> {(sha256 before, sha256 after)} for every write record_own_write() recorded; a None entry is an
    absent path on that side (created from nothing, or deleted to nothing). An unreadable line is skipped: it
    explains nothing, so the change it would have explained still fails verification."""
    import json
    out: dict[str, set[tuple[str | None, str | None]]] = {}
    p = layout.runtime / OWN_WRITES
    try:
        lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    except OSError:
        return out
    for line in lines:
        try:
            e = json.loads(line)
            out.setdefault(str(e["path"]), set()).add((e.get("before"), e.get("after")))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def own_write_checkpoint_edges(layout: Layout) -> dict[str, set[tuple[str | None, str | None]]]:
    """path -> {(sha256 before, sha256 after)} for every record_own_write() entry whose actor is "checkpoint" -
    the narrower subset loop._revert_residue's equals-HEAD guard chains through, via `_supervisor_wrote`, from a
    residue entry's own `before` digest. Restricted to checkpoint-actor edges (never every own-write, and never
    just the set of `after` values alone) because a path whose current content happens to equal HEAD for some
    other reason (an attempt's own `git checkout`/`stash` undoing a stranger's dirty, uncommitted edit, or a
    stale edge left by an unrelated, earlier checkpoint of the same path) is not this, and must still be
    reported rather than waved through as explained."""
    import json
    out: dict[str, set[tuple[str | None, str | None]]] = {}
    p = layout.runtime / OWN_WRITES
    try:
        lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    except OSError:
        return out
    for line in lines:
        try:
            e = json.loads(line)
            if e.get("actor") == "checkpoint":
                out.setdefault(str(e["path"]), set()).add((e.get("before"), e.get("after")))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def own_write_checkpoint_explains(layout: Layout, rel: str, before: dict | None, after: dict | None) -> bool:
    """True when checkpoint-actor writes alone chain `before` (a residue entry's own snapshot of what `rel` held)
    to `after` (the content now on disk) — reusing `_supervisor_wrote`'s own reachability walk, restricted to
    `own_write_checkpoint_edges`'s narrower edge set so a checkpoint of some *other* edit of the same path, whose
    chain never reaches this `before`, cannot explain it."""
    return _supervisor_wrote(before, after, own_write_checkpoint_edges(layout).get(rel) or set())


def _supervisor_wrote(before: dict | None, after: dict | None, edges: set[tuple[str | None, str | None]]) -> bool:
    """True when recorded supervisor writes alone take a path from its snapshot content (`before`; absent counts) to
    its content now (`after`; absent counts — a supervisor write can delete, not just replace). An agent's
    edit anywhere in between breaks the chain, so the change stays its own. A link, a directory, a large-file entry
    or an unreadable one is never this mechanism's to explain, on either side."""
    b, a = before or {}, after or {}
    if not edges or a.get("kind") not in (None, "missing", "file") or b.get("kind") not in (None, "missing", "file"):
        return False
    start = b.get("sha256") if b.get("kind") == "file" else None
    target = a.get("sha256") if a.get("kind") == "file" else None
    seen, frontier = {start}, [start]
    while frontier:
        cur = frontier.pop()
        if cur == target:
            return True
        for src, dst in edges:
            if src == cur and dst not in seen:
                seen.add(dst)
                frontier.append(dst)
    return False


def excluded_files(layout: Layout | None = None) -> set[str]:
    """Root-relative files that are never evidence about what an agent wrote: the built-in rendered views plus
    every projection a project plugin registered (`registry.projection`, supervisor.plugins)."""
    out = set(EXCLUDED_FILES)
    if layout is not None:
        from . import plugins
        out |= plugins.load(layout).projection_paths | plugins.known_projection_paths(layout)
    return out


@dataclass
class Outcome:
    ok: bool
    detail: str
    report: dict = field(default_factory=dict)


def repo_manifest(root: Path, exclude: set[str] = EXCLUDED_DIRS, exclude_files: set[str] | None = None) -> dict:
    """Content manifest of the whole working tree with the rendered views in `exclude_files` (default
    EXCLUDED_FILES) skipped, root-relative POSIX keys. `exclude` is pruned only at the ROOT of the walk - a same-
    named folder nested anywhere else (an ordinary package's own `src/models/`) is an ordinary part of the tree
    and is walked and hashed like any other; CACHE_DIR_NAMES (the tool caches, the git object store, the venv,
    an IDE's own project folder) is pruned at every depth regardless of `exclude`, since each churns on its own
    wherever it sits and is never evidence about what an agent wrote. Links are recorded, never followed or
    hashed; files over LARGE_FILE_BYTES are recorded by size+mtime so one dropped checkpoint cannot make
    verification cost minutes."""
    import hashlib
    entries: dict[str, dict] = {}
    root = Path(root)
    skip = EXCLUDED_FILES if exclude_files is None else exclude_files
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        at_root = here == root
        dirnames[:] = sorted(d for d in dirnames if not d.endswith(".egg-info") and d not in CACHE_DIR_NAMES
                             and not (at_root and d in exclude))
        for name in sorted(filenames):
            p = here / name
            key = p.relative_to(root).as_posix()
            if key in skip:
                continue
            try:
                if p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction()):
                    entries[key] = {"kind": "link"}
                    continue
                st = p.stat()
                if st.st_size > LARGE_FILE_BYTES:
                    entries[key] = {"kind": "large", "size": st.st_size, "mtime_ns": st.st_mtime_ns}
                    continue
                h = hashlib.sha256()
                with p.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        h.update(chunk)
                entries[key] = {"kind": "file", "size": st.st_size, "sha256": h.hexdigest()}
            except OSError as exc:                 # a file being written/deleted under us is not a verdict
                entries[key] = {"kind": "unreadable", "error": str(exc)[:120]}
    return entries


def snapshot(layout: Layout, task: Task) -> dict:
    """Pre-dispatch state: the sha256 manifest of the task's owned paths plus a working-tree manifest, plus —
    for each of the task's own `test_roots` that carries a `.venv` — the digest of that interpreter's
    startup-executing surface (`_test_roots_venv_startup`), the one route a declared `cwd` opens that the
    working-tree manifest can never see, since `.venv` is pruned from it at any depth. A manifest error (a link
    or a path escaping the root inside owned_paths) is recorded, not raised: it is a verification failure, and
    raising here would kill the dispatch that is taking the snapshot."""
    out: dict = {"owned": {}, "repo": repo_manifest(layout.root, exclude_files=excluded_files(layout)),
                "venv_startup": _test_roots_venv_startup(layout.root, task.test_roots)}
    if task.scoped_paths():                       # exclusive mode owns the tree: the repo manifest is its manifest
        try:
            out["owned"] = manifest(task.scoped_paths(), root=layout.root)
        except ValueError as exc:
            out["error"] = f"owned_paths manifest: {exc}"
    return out


# ----------------------------------------------------------------------- the three surfaces that decide things
# (a project's own authority ruling, restated in neutral terms): state/plans/, the pending half of
# state/commands/ and state/gates.yaml are pruned from repo_manifest at the root (EXCLUDED_DIRS above), which is
# right for state/ in general -- it is rewritten every turn -- and wrong for these three, the only places this
# release lets an attempt move the thing that decides what else may run. A second, tiny, named manifest watches
# exactly them.

def authority_surfaces_snapshot(layout: Layout) -> dict:
    """sha256 by root-relative path for every plan document (`state/plans/*.yaml`), every still-pending queued
    command (`state/commands/*.json` — never `commands/applied/` or `commands/quarantine/`, which the loop's own
    applier empties and fills on every turn and are not themselves an authority surface), and `state/gates.yaml`
    if it exists. Never recurses: a plan or a command file is never nested, and `commands/applied/` is a
    subdirectory `glob("*.json")` does not walk into."""
    import hashlib

    def _hash(p: Path) -> dict:
        try:
            h = hashlib.sha256()
            with p.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    h.update(chunk)
            return {"sha256": h.hexdigest()}
        except OSError as exc:
            return {"error": str(exc)[:120]}

    entries: dict[str, dict] = {}
    plans_dir = layout.state / "plans"
    if plans_dir.is_dir():
        for p in sorted(plans_dir.glob("*.yaml")):
            entries[p.relative_to(layout.root).as_posix()] = _hash(p)
    if layout.commands.is_dir():
        for p in sorted(layout.commands.glob("*.json")):
            entries[p.relative_to(layout.root).as_posix()] = _hash(p)
    if layout.gates.exists():
        entries[layout.gates.relative_to(layout.root).as_posix()] = _hash(layout.gates)
    return entries


def log_offset(layout: Layout) -> int:
    """`state/log.jsonl`'s own current byte length, the one marker `authority_surface_violations` reads events
    after: append-only, so it is exact where a timestamp is not -- `store.now_iso()` carries only second
    resolution, and a dispatch and the log line a `propose()` or a `submit()` just wrote can legitimately share
    one second, which a timestamp-only window would then misread as explaining a *later* change too. Rotation
    (`store.rotate_log`, past 10MB) truncates the file back to empty; an offset recorded before a rotation that
    then happens inside one attempt's own window is a known, accepted gap, not a case this reads correctly -- a
    file this release never expects one attempt to grow to."""
    return layout.log.stat().st_size if layout.log.exists() else 0


def _log_events_since(layout: Layout, since_offset: int) -> list[dict]:
    """Every `state/log.jsonl` record written at or after byte offset `since_offset`: an unreadable or
    non-object line is skipped rather than failing the scan it would explain nothing about."""
    import json
    if not layout.log.exists():
        return []
    with layout.log.open("rb") as f:
        f.seek(max(0, since_offset))
        tail = f.read()
    out = []
    for line in tail.decode("utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def authority_surface_violations(layout: Layout, before: dict, since_offset: int) -> list[str]:
    """Root-relative paths among the three authority surfaces that changed since `since_offset` (an attempt's
    own dispatch, `log_offset()`) with nothing in `state/log.jsonl` to explain the change: a plan's own path is
    explained by any event naming that plan (every `plans.py` mutation already logs one, whether the loop's own
    sweep made it or a queued command did); a pending command file's own path is explained by its own command
    id being queued (`commands.submit`'s own `command_queued` line) or applied (`commands.apply_all`'s own
    `command` line, or any event logged while that command's own scope was open, which carries it as `command`
    rather than `id`); `state/gates.yaml` is explained by an applied `gate.set`/`gate.ack`. This is a presence
    check against the log, not a byte-level provenance chain: it answers "did something the framework's own
    code logged touch this file", never "what exactly changed it" -- the store is not made tamper-proof by it
    (see the project's own record for what is not closed)."""
    after = authority_surfaces_snapshot(layout)
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    if not changed:
        return []
    events = _log_events_since(layout, since_offset)
    gates_rel = layout.gates.relative_to(layout.root).as_posix()
    violations = []
    for rel in changed:
        if rel == gates_rel:
            if any(e.get("event") == "command" and e.get("kind") in ("gate.set", "gate.ack") for e in events):
                continue
        elif rel.startswith("state/plans/") and rel.endswith(".yaml"):
            plan_id = rel[len("state/plans/"):-len(".yaml")]
            if any(e.get("plan") == plan_id for e in events):
                continue
        elif rel.startswith("state/commands/") and rel.endswith(".json"):
            cmd_id = rel[len("state/commands/"):-len(".json")]
            if any(e.get("id") == cmd_id or e.get("command") == cmd_id for e in events):
                continue
        violations.append(rel)
    return violations


def containment_violations(paths: list[str], owned_paths: list[str], root: Path) -> list[str]:
    """Declared paths lying outside every owned root. No restriction without scoped roots (exclusive mode or a
    deterministic job that owns nothing) — the repo-wide scan still applies to those."""
    if not owned_paths:
        return []
    return [p for p in paths if not contained(p, owned_paths, root)]


def limits(layout: Layout) -> dict:
    """The three test-evidence limits a project may configure: `verification.per_command_timeout_s`, `budget_s` and
    `max_commands`, each falling back to this module's own constant when unconfigured or malformed."""
    out = {"per_command_timeout_s": TEST_TIMEOUT_S, "budget_s": TEST_BUDGET_S, "max_commands": MAX_TEST_COMMANDS}
    v = routing_config.load(layout).get("verification") or {}
    for key in ("per_command_timeout_s", "budget_s", "max_commands"):
        if key in v:
            try:
                out[key] = int(v[key])
            except (TypeError, ValueError):
                pass
    return out


def allowed_test_commands(layout: Layout) -> list[str]:
    configured = (routing_config.load(layout).get("verification") or {}).get("allowed_test_commands")
    if configured:
        return [str(c) for c in configured]
    return list(ALLOWED_TEST_COMMANDS)


# The five values a dispatched attempt is promised it will be judged by: the allow-listed commands, the three
# limits, the declared environment's own base names, the pinned (interpreter, cwd, PATH) triple, and the
# post-command write scan's own permitted-write globs. A project whose own contract legitimately owns
# config/routing.yaml can widen or narrow any of these while an attempt is in flight; resolved_conditions() is
# what a dispatch freezes, once, so neither read point that judges the attempt later decides from whatever the
# file holds by the time it is asked.
CONDITIONS_KEYS = ("allowed_test_commands", "limits", "env_base_names", "declared_environment",
                   "permitted_command_writes")


def resolved_conditions(layout: Layout) -> dict:
    """The current value of every key in CONDITIONS_KEYS, read live from config/routing.yaml — the one
    function both the dispatch-time freeze (supervisor.loop, beside before_manifest.json) and this module's
    own fallback call to judge a delivery with no recorded conditions."""
    from . import envconfig
    return {"allowed_test_commands": allowed_test_commands(layout), "limits": limits(layout),
           "env_base_names": list(envconfig.base_names(layout)), "declared_environment": declared_environment(layout),
           "permitted_command_writes": permitted_command_writes(layout)}


def conditions_digest(conditions: dict) -> str:
    """sha256 of the resolved conditions (sorted keys) — recorded on verification.json so a reader can see
    which conditions a delivery was actually judged by, without a second full copy of the dict on every record."""
    import hashlib
    import json
    return hashlib.sha256(json.dumps(conditions, sort_keys=True).encode("utf-8")).hexdigest()[:16]


# The three dispatch-time run-directory records a delivery is judged by (supervisor.loop, beside each other):
# the pre-dispatch snapshot, the authority-surfaces baseline and the resolved conditions above. All three sit
# inside the attempt's own run directory, which the attempt itself can write — so a digest of each, taken the
# moment it was written and carried on the job's own record under state/ instead, is what lets verification
# tell a record the worker edited (or deleted) from one that still reads exactly as dispatch left it.
RECORD_DIGEST_FILES = ("before_manifest.json", "authority_before.json", "conditions.json")


def file_digest(path) -> str | None:
    """sha256 of `path`'s raw bytes, or `None` when it cannot be read (missing, or any other OSError) — the
    one shape `record_digest_mismatches` needs to tell "still there, unchanged" from everything else."""
    import hashlib
    try:
        with open(path, "rb") as stream:
            return hashlib.sha256(stream.read()).hexdigest()
    except OSError:
        return None


def record_digests(run_dir) -> dict[str, str]:
    """The digest block a dispatch writes onto the job's own record: one entry per file in
    `RECORD_DIGEST_FILES` that exists right now under `run_dir` (every one of them, called immediately after
    `supervisor.loop` writes all three) — never a partial entry for a file that failed to write, which would
    read as "matches nothing" instead of "wasn't written"."""
    from pathlib import Path
    run_dir = Path(run_dir)
    out = {}
    for name in RECORD_DIGEST_FILES:
        dg = file_digest(run_dir / name)
        if dg is not None:
            out[name] = dg
    return out


def record_digest_mismatches(run_dir, digests: dict[str, str]) -> list[str]:
    """Which of `digests`' own files no longer match the digest recorded for them, as "`<file>`: missing" or
    "`<file>`: changed since dispatch" — empty when `digests` is empty (nothing was owed: a non-writing job, or
    one dispatched before this record existed) or every file it names still matches."""
    from pathlib import Path
    run_dir = Path(run_dir) if run_dir else None
    out = []
    for name, expected in (digests or {}).items():
        actual = file_digest(run_dir / name) if run_dir else None
        if actual != expected:
            out.append(f"{name}: {'missing' if actual is None else 'changed since dispatch'}")
    return out


def conditions_or_fallback(layout: Layout, conditions: dict | None) -> tuple[dict, str]:
    """`conditions` as given, when it carries every key in CONDITIONS_KEYS (a dispatch-time record read from
    disk), else resolved_conditions(layout) read live right now — with a note the caller folds into its own
    Outcome.detail. A missing or unreadable conditions record must fall back and say so, never judge the
    delivery silently on whatever the live file holds."""
    if isinstance(conditions, dict) and all(k in conditions for k in CONDITIONS_KEYS):
        return conditions, ""
    return resolved_conditions(layout), ("no recorded conditions for this attempt (missing or unreadable); "
                                         "verification fell back to the current configuration")


# The post-command scan's own default, empty until a project names one in its own config/routing.yaml
# (`verification.permitted_command_writes`): a census of what this project's own declared commands write found
# none that modifies or deletes a tracked path outside the caches and runs/ the existing pruning already frees,
# so nothing is owed here by default. A project whose honest report file or coverage output lands at a tracked
# path outside runs/ adds its own root-relative glob - a write the scan would otherwise refuse every time that
# path already existed, which is exactly the project's own choice this list exists to carry.
PERMITTED_COMMAND_WRITES: list[str] = []


def permitted_command_writes(layout: Layout) -> list[str]:
    configured = (routing_config.load(layout).get("verification") or {}).get("permitted_command_writes")
    if isinstance(configured, str):           # one glob, not a list - never iterated into one glob per character
        return [configured]
    if configured:
        return [str(g) for g in configured]
    return list(PERMITTED_COMMAND_WRITES)


def command_write_violations(before: dict, after: dict, permitted: list[str], ignore: tuple[str, ...] = (),
                             root: Path | None = None,
                             own: dict[str, set] | None = None,
                             owned_paths: list[str] | None = None) -> tuple[list[str], list[str]]:
    """Classify what a round of declared commands changed in the tree: `before` is verify()'s own post-delivery,
    pre-command repo_manifest; `after` is the same function called again once every declared command has run,
    with the same pruning on both sides (a cache or a `.venv`, at any depth; `runs/`, `state/`, `models/`,
    `secrets/`, `uploads/` at the walk's root) - so what reaches this function at all is already pruned for
    free. Two exemptions, both of them the pre-command scan's own (`_undeclared`) rather than a second, narrower
    idea of whose write this is: `ignore` (with `root`) excludes the roots another, concurrently running job owns
    (`supervisor.loop.concurrent_owned_roots`), and `own` (`own_transitions`) excludes a path the supervisor's
    own recorded writes account for, by the same `_supervisor_wrote` chain - a residue revert, a settings
    rewrite, a checkpoint - which land in whatever window happens to be open and belong to no attempt at all.
    What is left sorts into an
    addition - a path `before` does not hold at all - kept when it lies inside the task's own declared, narrower
    scope (`owned_paths`) or matches one of `permitted`'s globs, and refused otherwise; and a modification or a
    deletion of a path `before` already held - refused unless its root-relative key matches one of `permitted`'s
    globs (`fnmatch.fnmatchcase`, 3.11-compatible; `*` and `?` cross a path separator exactly like any other
    character, so a glob ending `/**` reaches every file under a directory). `owned_paths` is empty for two
    unrelated shapes - exclusive mode (`Task.exclusive()`, the whole tree is the concurrency lock, not a
    declared scope for what a command may safely leave behind) and a task that declared no scope at all - and
    both are treated the same here: a declared command's own addition earns no free pass from either shape, only
    from a genuinely narrower `owned_paths` or a configured glob. Whether the task that planted an addition
    "owned" the tree when it ran is irrelevant to the harm it can do to a LATER task that collects it; the
    concurrency lock that exclusivity grants ends when this attempt does, but the addition stays."""
    additions, refused = [], []
    for p in changed_paths(before, after):
        if ignore and root is not None and contained(p, list(ignore), root):
            continue
        if own and _supervisor_wrote(before.get(p), after.get(p), own.get(p) or set()):
            continue
        entry = before.get(p)
        permitted_here = any(fnmatch.fnmatchcase(p, glob) for glob in permitted)
        if entry is None or entry.get("kind") in (None, "missing"):
            if permitted_here or (owned_paths and root is not None and contained(p, owned_paths, root)):
                additions.append(p)
            else:
                refused.append(p)
            continue
        if permitted_here:
            continue
        refused.append(p)
    return additions, refused


def _excused_roots(layout: Layout, task_id: str, started: str, carried: tuple[str, ...]) -> tuple[str, ...]:
    """The roots another job owns, for the window the post-command scan judges - which OPENS at the moment the
    pre-command manifest is taken and closes only once the last declared command has run. `carried` is what the
    caller already knew at that opening moment (the pre-command scan's own `ignore`, enumerated from the job
    records that existed then); a job dispatched afterwards, inside the window, is in no snapshot taken then,
    so the same enumeration runs once more here against the store as it is now, and the two are unioned -
    otherwise a neighbour's honest, in-flight work inside the roots it declares would be refused, reverted and
    quarantined under this attempt's own run directory. `started` is the window's opening timestamp, which is
    what bounds the enumeration's own "overlapped" test.

    The import is local, and the enumeration stays where the ownership rules it reads already live
    (supervisor.loop, which imports this module): the tracked verify job runs this in its own process, where
    there is no Supervisor to ask. A store this cannot read excuses no more than `carried` - reading it is
    another process's write away at any moment, and a scan that died here would fail the delivery for it."""
    roots = set(carried)
    if task_id:
        try:
            from .loop import concurrent_owned_roots
            roots |= set(concurrent_owned_roots(layout, task_id, started))
        except Exception:                 # noqa: BLE001 - unreadable mid-write; `carried` still holds
            pass
    return tuple(sorted(roots))


def scan_command_writes(layout: Layout, before_repo: dict, outcome: Outcome, to_run: list[dict], permitted: list[str],
                        ignore: tuple[str, ...] = (), task_id: str = "", started: str = "",
                        owned_paths: list[str] | None = None) -> Outcome:
    """The post-command scan, shared by the inline path (verify(), below) and the tracked verify job
    (supervisor.verify_job): a third repo_manifest, taken now that every declared command in `to_run` has had
    its chance to run, compared against `before_repo` - the same manifest verify() already took just before
    those commands started, carried unchanged into this call (across a process boundary, for the tracked job)
    so both lanes judge the identical baseline rather than two different ones. Folds the verdict into `outcome`
    (already the commands' own pass/fail): a refusal replaces it outright and keeps its residue, whether the
    refused path is one the baseline already held or one the declared command added outside the task's own
    scope; a kept addition is only ever added to its report.

    `permitted` is the dispatch-time `permitted_command_writes` list (part of the conditions record both
    callers already resolved via `conditions_or_fallback`), never read fresh from config/routing.yaml here -
    the live file may have widened since dispatch, and this scan must judge the attempt by what it was promised,
    the same way the allow-listed commands and the three limits already do. `owned_paths` is the task's own
    declared, narrower scope (`Task.scoped_paths()` - empty in exclusive mode too, which grants an addition no
    more of a pass here than an undeclared scope does), carried the same way: an addition outside it, that no
    glob in `permitted` names, is refused rather than silently kept.

    Whose write it is, is decided with both of the pre-command scan's own exemptions, at this end of the window
    rather than the other: `task_id`/`started` re-enumerate the concurrently owned roots (`_excused_roots`,
    unioned with `ignore`), and the own-writes ledger is read fresh here, from the file under `layout.runtime`,
    because a supervisor write recorded while the commands ran is not in any set a caller could have passed."""
    try:
        post = repo_manifest(layout.root, exclude_files=excluded_files(layout))
    except OSError as exc:
        return Outcome(False, f"post-command snapshot failed: {exc}")
    additions, refused = command_write_violations(before_repo, post, permitted,
                                                  ignore=_excused_roots(layout, task_id, started, ignore),
                                                  root=layout.root, own=own_transitions(layout),
                                                  owned_paths=owned_paths)
    if refused:
        residue = {p: {"before": before_repo.get(p), "after": post.get(p)} for p in refused}
        cmds = "; ".join(str(c.get("command", "")).strip() for c in to_run if isinstance(c, dict) and c.get("command"))
        changed = sorted(p for p in refused if p in before_repo)
        added = sorted(p for p in refused if p not in before_repo)
        bits = []
        if changed:
            bits.append("modified or deleted a path that already existed before it ran: " + ", ".join(changed[:20]))
        if added:
            bits.append("added a path outside the task's own declared scope: " + ", ".join(added[:20]))
        detail = ("declared command " + "; and ".join(bits) +
                  f" (one of the declared commands: {cmds}; add its own "
                  "root-relative glob to verification.permitted_command_writes in config/routing.yaml to allow it)")
        report = dict(outcome.report)
        report["residue"] = {**report.get("residue", {}), **residue}
        if additions:
            report["command_write_additions"] = sorted(additions)
        if added:
            report["command_write_refused_additions"] = added
        return Outcome(False, detail, report=report)
    if additions:
        outcome.report = {**outcome.report, "command_write_additions": sorted(additions)}
    return outcome


def _unquote(t: str) -> str:
    """Strip one pair of matching quotes wrapping the whole of `t`, never an inner one."""
    return t[1:-1] if len(t) > 1 and t[0] == t[-1] in "\"'" else t


def test_argv(command: str) -> list[str]:
    """argv for a declared test command — no shell, quotes stripped (Windows paths keep their backslashes).
    `shlex.split(posix=False)` quotes a whole token (`"a b"` -> one token) but never unquotes one: an option's own
    value after its first `=` (`--basetemp="…"`) survives as one token whose own first character is `-`, not a
    quote, so the old whole-token check never matched it and the inner quotes reached pytest's own argv.
    The part after the first `=` in an option token (one starting with `-`) is unquoted the same way the
    whole token already is."""
    tokens = shlex.split(command, posix=False)
    out = []
    for t in tokens:
        if t.startswith("-") and "=" in t:
            key, _, val = t.partition("=")
            out.append(f"{_unquote(key)}={_unquote(val)}")
        else:
            out.append(_unquote(t))
    return out


def _basename(path: str) -> str:
    """Last path component for either separator (a Windows path must parse the same on the Linux test VM)."""
    return re.split(r"[\\/]", path)[-1]


def _module_form(argv: list[str]) -> list[str]:
    """Drop a leading interpreter's own `-m`: `python -m ruff check` and `ruff check` are the same tool for
    matching, whichever spelling the allow-list names. This never widens what may run — the remaining
    argv (the tool name and its own arguments) still has to match some allowed entry exactly; a different module
    (`python -m pip ...` against an allow-list that only names `pytest`/`ruff`) still mismatches."""
    if len(argv) >= 3 and argv[0] in ("python", "python3", "py") and argv[1] == "-m":
        return argv[2:]
    return argv


def _normalised(argv: list[str]) -> list[str]:
    """Lowercase, basename the first token (an interpreter or tool invoked by its full path reads the same as one
    found on PATH) and strip a `python -m` prefix, in that order."""
    norm = [_basename(argv[0]).lower()] + [a.lower() for a in argv[1:]]
    if norm[0].endswith(".exe"):
        norm[0] = norm[0][:-4]
    return _module_form(norm)


def normalise_command(command: str) -> list[str]:
    """The one normaliser `permitted()` matches an allow-list with and `packets.py` states the brief with (step
    13): `<tool>`, `python -m <tool>` and `<venv>/python.exe -m <tool>` all reduce to the same argv, so the two
    can never silently disagree about what spelling is admitted — there is only this one function to ask."""
    return _normalised(test_argv(command))


_CLUSTERED_SHORT_FLAGS = re.compile(r"^-[A-Za-z]{2,}$")


def _no_evidence_refusal(argv: list[str]) -> tuple[str, str] | None:
    """The first refusal in `argv[1:]` (never `argv[0]`, the tool itself) as (the refused flag, the argv token it
    was read out of), or None. Shared by
    `permitted()`'s own refusal and by `run_declared_tests()`'s message for it: the allow-list-miss message
    lists every allowed tool, including the one this very token's own command names, which reads as though the
    command were not recognised at all.
    For a token starting with `-`, only the option name before its first `=` is compared - the same split
    `test_argv` already makes to unquote a value - so a refused flag written with a value attached
    (`--add-noqa=true`) is matched by its own name and not let through as a different, longer token. A token
    with no leading `-` (the `format` subcommand) is matched whole, as before. For either of those reads the
    refused flag and the token it was read out of are the same token.
    A single dash followed by two or more letters and nothing else (`-qe`, never a `--` long flag and never one
    carrying its own `=value`) is a cluster of that many one-letter flags rather than one flag of that name - the
    reads above compare it only as a whole and find no match, no matter which of its letters is itself refused.
    Each letter is tested in turn, in the case the declaration wrote it, as its own short flag (`-q`, then
    `-e`, ...) against the same refused set - every member of which is lowercase - and the first one found,
    as `-<letter>`, is the refused flag - not the cluster token itself - so the refusal names the one flag it
    actually refused, beside the token that letter was read out of, which is the only spelling of it the
    command itself carries. An uppercase letter matches no lowercase member of the refused set and is not
    refused by this read: pytest's own `-r` report-character option takes its value in the same token
    (`-rfE`), and the value's case picks which outcome each letter means, so folding it first would mistake an
    honest `E` for the refused `-e`."""
    for a in argv[1:]:
        low = a.lower()
        key = low.partition("=")[0] if low.startswith("-") else low
        if key in NO_EVIDENCE_TOKENS:
            return a, a
        if _CLUSTERED_SHORT_FLAGS.match(low):
            for letter in a[1:]:
                if f"-{letter}" in NO_EVIDENCE_TOKENS:
                    return f"-{letter}", a
    return None


def _no_evidence_token(argv: list[str]) -> str | None:
    """The refused flag half of `_no_evidence_refusal` alone - the whole token for every read but the clustered
    one, which answers the single letter it refused - for a caller that needs no more than whether a refusal
    exists and which flag it is."""
    found = _no_evidence_refusal(argv)
    return found[0] if found is not None else None


def permitted(command: str, allowed: list[str]) -> bool:
    """True when the command's argv matches an allow-listed prefix, with the interpreter compared by basename so
    `.venv/Scripts/python.exe -m pytest tests` and `python -m pytest tests` are the same lane, and the module-
    invocation spelling normalised on both sides so a command and an allow-list entry naming the same tool match
    whichever of `python -m ruff check` / `ruff check` each one spells. A command carrying any token in
    `NO_EVIDENCE_TOKENS` is refused outright, before the allow-list is even consulted: it would only report a
    version, print help, list what it would run, rewrite files instead of checking them, or (ruff's
    `--exit-zero`/`-e`) exit 0 regardless of what it finds, whichever allow-listed tool it otherwise names.
    Total, never raising: `test_argv`'s `shlex.split` chokes on an unclosed quote, and an apostrophe inside
    ordinary prose (`"the team's own..."`) is exactly that — one quote character with no partner later in the
    string — so an unparsable `command` is simply not permitted, the same answer a parsable one outside the
    allow-list gets. `run_declared_tests` asks `test_argv` itself, in its own try/except, before it ever reaches
    this call, so its "unparsable command" message is unaffected; the two callers with no such guard of their
    own (`plans._resolves`, `tasks.py`'s contract lint) get a plain False instead of an exception."""
    try:
        argv = test_argv(command)
    except ValueError:
        return False
    if not argv or any(re.search(r"[;&|<>`$]", a) for a in argv):   # no shell operators, even though no shell runs it
        return False
    if _no_evidence_token(argv) is not None:
        return False
    norm = normalise_command(command)
    for entry in allowed:
        want = normalise_command(entry) if test_argv(entry) else []
        if want and norm[:len(want)] == want:
            return True
    return False


_PYTEST_RAN_RE = re.compile(r"\b\d+\s+(?:passed|failed)\b")
_UNITTEST_RAN_RE = re.compile(r"\bRan\s+(\d+)\s+tests?\b")
_UNITTEST_NOT_RAN_RE = re.compile(r"\b(?:skipped|expected failures|unexpected successes)=(\d+)\b")


def _pytest_ran_a_test(output: str) -> bool:
    """True when pytest's own summary reports at least one test that actually passed or failed - a skip, an
    expected (x)fail/(x)pass or a test merely collected and then filtered out is none of those, however many of
    them the summary counts. A self-reported exit code of 0 is not trusted alone: a plugin or a future pytest
    release could make "nothing ran" exit 0 the way `--collect-only` already does, and this is the independent
    check against that, not a restatement of it."""
    return bool(_PYTEST_RAN_RE.search(output))


def _unittest_ran_a_test(output: str) -> bool:
    """True when unittest's own summary reports at least one test that actually passed or failed, the same
    reading `_pytest_ran_a_test` gives the other runner. "Ran N test(s)" alone is not enough: a run every one of
    whose N tests was skipped (or an expected (x)fail/(x)pass, named the same way `OK`'s own parenthetical names
    them) reports that same N, so the skipped/expected-failure/unexpected-success counts are subtracted from it;
    unittest's `main()` exits non-zero only on a genuine failure or error, never on a discovery that matches no
    file or a module every test of which skips, so a mistyped `-p`, an emptied-out discovery root and an all-skip
    module all report the same clean exit a real run would - this is the independent check against that, the
    same role `_pytest_ran_a_test` plays for the other runner."""
    m = _UNITTEST_RAN_RE.search(output)
    if not m:
        return False
    ran = int(m.group(1))
    not_ran = sum(int(n) for n in _UNITTEST_NOT_RAN_RE.findall(output))
    return ran > 0 and not_ran < ran


def _isolate_pytest(argv: list[str], root: Path, tag: str) -> list[str]:
    """Concurrent pytest runs (two agents, or an agent and this verifier) sharing a --basetemp wipe each other's temp
    dirs on Windows; every run gets its own. The vendored handoff text tells every agent to supply its
    own `--basetemp` for its own run — right advice for that run, which stays unchanged — but this is the
    verifier's re-run of a declared command, in the verifier's own process, and an agent-supplied basetemp here
    would point back at the agent's own evidence directory, which pytest clears on use. So this always replaces
    any `--basetemp=X` or `--basetemp X` an agent declared (both forms stripped) rather than only filling one in
    when none is present: the agent's basetemp is that agent's evidence, the verifier's scratch is the verifier's,
    and the verifier's wins every time, unconditionally."""
    if "pytest" not in " ".join(argv[:3]):
        return argv
    cleaned, skip_next = [], False
    for a in argv:
        if skip_next:
            skip_next = False
            continue
        if a.startswith("--basetemp="):
            continue
        if a == "--basetemp":
            skip_next = True
            continue
        cleaned.append(a)
    parent = root / "runs" / "pytest_tmp"
    parent.mkdir(parents=True, exist_ok=True)               # pytest makes the basetemp, never a missing parent (1.13.0)
    return cleaned + [f"--basetemp={(parent / tag).as_posix()}"]


def _pin_ruff_no_fix(argv: list[str]) -> list[str]:
    """ruff's own documented overrides: a `--no-fix` wins over an earlier `--fix`, over an inline
    `--config fix=true`, and over a project's own `ruff.toml` or `pyproject.toml` setting `fix = true` - but only
    where ruff still reads it as an option. Fixing is not one setting but two - `fix-only` is a separate
    top-level setting with its own separate CLI pair (`--fix-only`/`--no-fix-only`), turned on the same three ways
    (`--config fix-only=true`, or `fix-only = true` in `ruff.toml` or `pyproject.toml`) and, like `fix`, left
    untouched by `--no-fix` alone: `--no-fix` only ever sets `fix` to false, and ruff fixes (and exits 0 without
    reporting what it left) when either setting is on. So both overrides are inserted immediately before the
    declaration's own `--` end-of-options separator, when it carries one, and appended after everything else when
    it does not, as before: past that separator ruff reads every token as a path, not an option, so an override
    appended there would itself become an extra path ruff cannot find, leaving the setting it was meant to
    override standing. A declared `ruff check` never rewrites the tree it is pointed at, whatever the project
    configures, through whichever of the two settings. Fixing also
    gates ruff's `unsafe-fixes` (an additional, no safer than, category of fix that only ever applies once fixing
    itself is on), so turning fixing off this way needs no second override for it - probed directly, with
    `unsafe-fixes = true` beside `fix = true` in the project's own configuration: the file came out unchanged
    either way. Only the `check` subcommand fixes, so only that argv is touched - `ruff format` is untouched, as
    before - and each override already spelled before the declaration's own `--` is left alone rather than
    doubled, which ruff rejects outright as a usage error (exit 2), not a lint finding; one spelled past that
    separator is a path to ruff, not an option already present, so it is not counted and the pin is inserted
    beside it as for any other declaration."""
    if len(argv) < 4 or argv[1] != "-m":
        return argv
    if _basename(argv[2]).lower().removesuffix(".exe") != "ruff" or argv[3].lower() != "check":
        return argv
    insert_at = len(argv)
    for i, a in enumerate(argv[4:], start=4):
        if a == "--":
            insert_at = i
            break
    tail = [a.lower() for a in argv[4:insert_at]]
    extra = [flag for flag in ("--no-fix", "--no-fix-only") if flag.lower() not in tail]
    return argv[:insert_at] + extra + argv[insert_at:]


def _cwd_interpreter(cwd: Path) -> str:
    """The interpreter a command's `cwd` runs under: that directory's own `.venv` if it has one, else
    the supervisor's own — never whatever the declared command's argv[0] spells."""
    venv_py = cwd / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(venv_py) if venv_py.exists() else sys.executable


def _venv_site_packages(venv_dir: Path) -> Path | None:
    """The one `site-packages` folder inside `venv_dir`: `Lib/site-packages` on Windows, `lib/pythonX.Y/
    site-packages` elsewhere — the version segment is read by globbing it rather than asked of an interpreter
    this process does not itself run."""
    win = venv_dir / "Lib" / "site-packages"
    if win.is_dir():
        return win
    for p in sorted(venv_dir.glob("lib/python*/site-packages")):
        if p.is_dir():
            return p
    return None


def venv_startup_files(venv_dir: Path) -> list[Path]:
    """The handful of files that run when the interpreter chosen for `venv_dir` (`_cwd_interpreter`) starts:
    the interpreter binary itself, every `*.pth` file in its site-packages (each one is read, and can `import`,
    at startup by Python's own `site` module), and the two startup-customisation modules `site` imports by name
    if present, `sitecustomize.py` and `usercustomize.py`. Never the rest of the environment — an ordinary
    installed dependency runs only when something imports it, not at interpreter startup, and is the honest
    case this surface leaves alone."""
    files = []
    py = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if py.exists():
        files.append(py)
    site = _venv_site_packages(venv_dir)
    if site is not None:
        files.extend(sorted(site.glob("*.pth")))
        for name in ("sitecustomize.py", "usercustomize.py"):
            p = site / name
            if p.exists():
                files.append(p)
    return files


def venv_startup_manifest(venv_dir: Path) -> dict[str, str]:
    """sha256 of every file `venv_startup_files` names, keyed by its path relative to `venv_dir` (POSIX) — tens
    of entries at most, never the thousands a whole-environment hash would read."""
    import hashlib
    out: dict[str, str] = {}
    for p in venv_startup_files(venv_dir):
        key = p.relative_to(venv_dir).as_posix()
        try:
            out[key] = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            out[key] = ""
    return out


def _test_roots_venv_startup(root: Path, test_roots: list[str]) -> dict[str, dict[str, str]]:
    """`{declared test_roots entry: venv_startup_manifest(entry/.venv)}` for every entry that carries its own
    `.venv` — an entry with none costs nothing here and is unaffected by what this record compares, now or at
    verification."""
    out: dict[str, dict[str, str]] = {}
    for r in test_roots or []:
        try:
            resolved = _resolve_root_relative(str(r), root).resolve()
        except OSError:
            continue
        venv_dir = resolved / ".venv"
        if venv_dir.is_dir():
            out[str(r)] = venv_startup_manifest(venv_dir)
    return out


def _venv_startup_violations(before: dict, after: dict) -> list[str]:
    """Every file under a declared test root's own `.venv` whose startup-executing surface differs between the
    two `snapshot()` calls that bracket an attempt, named `"<test_roots entry>/.venv/<relative path>"` so the
    detail points at the one file rather than at the whole environment. A test_roots entry present only in
    `after` (a `.venv` built during the attempt where none existed before) is not compared here: there is no
    baseline for it, and leaving an entry with no recorded `.venv` unaffected is the explicit honest case this
    mechanism carries, not an oversight."""
    out = []
    for root, files_before in before.items():
        files_after = after.get(root, {})
        for name in sorted(set(files_before) | set(files_after)):
            if files_before.get(name) != files_after.get(name):
                out.append(f"{root}/.venv/{name}")
    return out


def _resolve_root_relative(p: str, root: Path) -> Path:
    path = Path(p)
    return path if path.is_absolute() else root / path


def _cwd_allowed(resolved: Path, root: Path, roots: tuple[str, ...]) -> bool:
    """True when `resolved` is the project root itself or lies inside one resolved entry of `roots`."""
    if resolved == root:
        return True
    for r in roots:
        try:
            base = _resolve_root_relative(r, root).resolve()
        except OSError:
            continue
        if resolved == base or resolved.is_relative_to(base):
            return True
    return False


def any_test_root_outside_project(root: Path, test_roots: list[str]) -> bool:
    """True when at least one of `test_roots` resolves outside `root` itself. A root-relative entry
    (`docs/TASK_CONTRACT.md` allows either form) can name a directory inside the project the same sandbox
    already reaches; only an entry that resolves outside it needs the shell-envelope warning a dispatched
    brief carries, since only that case is where the sandbox's own default stops applying."""
    root = Path(root).resolve()
    for r in test_roots or []:
        try:
            resolved = _resolve_root_relative(str(r), root).resolve()
        except OSError:
            continue
        if resolved != root and not resolved.is_relative_to(root):
            return True
    return False


def run_declared_tests(root: Path, declared: list[dict], allowed: list[str] | None = None, tag: str = "verify",
                       roots: tuple[str, ...] = (), timeout_s: int = TEST_TIMEOUT_S, budget_s: int = TEST_BUDGET_S,
                       max_commands: int = MAX_TEST_COMMANDS, layout: Layout | None = None,
                       env_base_names: tuple[str, ...] | list[str] | None = None,
                       current_allowed: list[str] | None = None) -> tuple[bool, list[dict]]:
    """Re-run each declared command; returns (all passed, observations). Bounded by `max_commands`, `timeout_s`
    per command and `budget_s` overall (each limit is a project's own `verification` setting, falling back to this
    module's constant). Each entry's own `cwd`, when given, must resolve inside `roots` (the task's own
    `test_roots`) or the project root itself;
    otherwise the command is refused and never run. The supervisor is single-threaded and the owner's PAUSE/STOP
    cannot be applied while this runs. Every command runs under `declared_test_env(layout, env_base_names)` (the
    declared base, never this process's own job-control variables) and its own observation names the interpreter,
    cwd and PATH it ran with. `env_base_names` and `current_allowed`, when given, come from a dispatch-time
    conditions record rather than a live read of `config/routing.yaml`: `current_allowed` is folded into the
    allow-list-miss message alongside `allowed` itself only when the two differ, so a refusal under a frozen
    list also names what the live configuration would have let through. A pytest command's own `--basetemp` scratch directory is removed once every
    command has passed; a failing verification keeps each command's directory, named by its own
    `obs["basetemp"]`. A pytest or a unittest command that exits 0 but whose own summary reports no test run
    (`_pytest_ran_a_test`, `_unittest_ran_a_test`) is refused the same as one outside the allow-list. A `ruff
    check` command's own fixing is pinned off the same way its basetemp is rewritten for pytest
    (`_pin_ruff_no_fix`): whatever the project's command line, `ruff.toml` or `pyproject.toml` otherwise say about
    `fix` or `fix-only`, the command re-run here only ever checks. Every child's own stdin is the null device,
    never this process's: a command that read from the stream would read nothing honest here anyway, and this
    way a declared command cannot inherit a terminal and block on it until its own timeout. The observation also
    carries `argv`: the exact list `subprocess.run` was given, after every pin above and the interpreter
    substitution two lines below it - so a declaration this function left alone records an `argv` equal to its
    own parsed tokens, and one it rewrote records the rewrite, rather than leaving either to be re-derived from
    this module's own source."""
    allowed = allowed if allowed is not None else list(ALLOWED_TEST_COMMANDS)
    root = Path(root).resolve()
    ok, results = True, []
    scratch_dirs: list[Path] = []
    env = declared_test_env(layout, env_base_names)
    deadline = time.monotonic() + budget_s
    for entry in declared[:max_commands]:
        command = str((entry or {}).get("command", "")).strip() if isinstance(entry, dict) else ""
        if not command:
            results.append({"command": "", "exit_code": None, "error": "malformed test entry: no command"})
            ok = False
            continue
        try:
            argv = test_argv(command)            # shlex chokes on an unclosed quote: a failed observation, not a crash
        except ValueError as exc:
            results.append({"command": command, "exit_code": None, "error": f"unparsable command: {exc}"[:300]})
            ok = False
            continue
        if not permitted(command, allowed):
            refusal = _no_evidence_refusal(argv)
            if refusal is not None:
                flag, token = refusal
                # A cluster is refused for one of its letters, which is a flag the command does not itself
                # spell: name the token that letter was read out of, or the message points at nothing visible.
                carried = f"{flag!r}" if token == flag else f"{flag!r}, read as one letter of {token!r}"
                results.append({"command": command, "exit_code": None,
                                "error": f"command carries the no-evidence flag {carried}, refused before the "
                                         "allow-list is even checked"})
            else:
                widened = ("; the current configuration also allows: " + ", ".join(current_allowed)
                          if current_allowed is not None and list(current_allowed) != list(allowed) else "")
                results.append({"command": command, "exit_code": None,
                                "error": "command not in verification.allowed_test_commands; allowed at dispatch: "
                                         + ", ".join(allowed) + widened
                                         + " (config/routing.yaml verification.allowed_test_commands)"})
            ok = False
            continue
        cwd = root
        declared_cwd = (entry or {}).get("cwd") if isinstance(entry, dict) else None
        if declared_cwd:
            try:
                resolved = _resolve_root_relative(str(declared_cwd), root).resolve()
            except OSError:
                resolved = _resolve_root_relative(str(declared_cwd), root)
            if not resolved.is_dir() or not _cwd_allowed(resolved, root, roots):
                results.append({"command": command, "exit_code": None,
                                "error": f"cwd not inside the task's test_roots: {resolved}; allowed: "
                                         + ", ".join([str(root), *roots])})
                ok = False
                continue
            cwd = resolved
        interpreter = _cwd_interpreter(cwd) if declared_cwd else sys.executable
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            results.append({"command": command, "exit_code": None, "error": "test budget exhausted; not run"})
            ok = False
            continue
        argv = test_argv(command)
        if _basename(argv[0]).lower().removesuffix(".exe") in ("python", "python3", "py"):
            argv[0] = interpreter               # the resolved interpreter, never whatever `python` is on PATH
        elif _basename(argv[0]).lower().removesuffix(".exe") in ("pytest", "ruff"):
            argv = [interpreter, "-m", _basename(argv[0]).lower().removesuffix(".exe")] + argv[1:]
        argv = _isolate_pytest(argv, root, f"{tag}_{int(time.time())}")
        argv = _pin_ruff_no_fix(argv)
        basetemp = next((a[len("--basetemp="):] for a in argv if a.startswith("--basetemp=")), None)
        if basetemp:
            scratch_dirs.append(Path(basetemp))
        per_command = int(entry.get("timeout_s") or timeout_s) if isinstance(entry, dict) else timeout_s
        try:
            proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=min(per_command, remaining),
                                  env=env, stdin=subprocess.DEVNULL)
            code = proc.returncode
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            results.append({"command": command, "exit_code": None, "error": str(exc)[:300]})
            ok = False
            continue
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        runner = normalise_command(command)[:1]
        ran_a_test = (_pytest_ran_a_test(combined) if runner == ["pytest"] else
                     _unittest_ran_a_test(combined) if runner == ["unittest"] else True)
        if code == 0 and not ran_a_test:
            results.append({"command": command, "exit_code": None,
                            "error": "test runner reported no test run"})
            ok = False
            continue
        # argv is the exact child-process list, after `_isolate_pytest`'s basetemp rewrite and
        # `_pin_ruff_no_fix`'s overrides above: recorded whole, the same way `command` itself already is,
        # since both are the declared text (plus, here, a verifier-appended path or flag) rather than a tool's
        # own output - this route carries nothing a credential scan would need to screen that `command` was not
        # already carrying unscreened. No bound either, for the same reason `command` has none; only
        # `output_tail` below, which can hold arbitrary subprocess output, is capped.
        obs = {"command": command, "exit_code": code, "interpreter": argv[0], "cwd": str(cwd),
              "path": env.get("PATH", ""), "argv": list(argv)}
        if basetemp:
            obs["basetemp"] = basetemp
        if code != 0:
            obs["output_tail"] = combined[-1500:]
        results.append(obs)
        if code != 0:
            ok = False
    if len(declared) > max_commands:
        results.append({"command": f"[{len(declared) - max_commands} further command(s)]", "exit_code": None,
                        "error": f"more than {max_commands} commands declared (verification.max_commands); not run"})
        ok = False
    if ok:                           # a passing verification leaves no scratch directory behind; a
        for d in scratch_dirs:        # failing one keeps every command's own, already named by obs["basetemp"]
            shutil.rmtree(d, ignore_errors=True)
    return ok, results


def _undeclared(before: dict, after: dict, declared: set[str], owned_paths: list[str], root: Path,
               ignore: tuple[str, ...], skip: set[str] = frozenset(),
               own: dict[str, set] | None = None) -> tuple[list[str], list[str]]:
    """(changes inside owned_paths, changes outside it) that the delivery did not declare. `skip` names rendered
    views (excluded_files) — also filtered here, because a projection first learned after the `before` snapshot
    was taken is in that snapshot and not in the next one. `own` (own_transitions) explains a change the
    supervisor's own writes account for."""
    inside, outside = [], []
    for p in changed_paths(before, after):
        if p in declared or p in skip or (ignore and contained(p, list(ignore), root)):
            continue
        if own and _supervisor_wrote(before.get(p), after.get(p), own.get(p) or set()):
            continue
        kinds = {(before.get(p) or {}).get("kind"), (after.get(p) or {}).get("kind")}
        if kinds <= {"directory", "missing", None}:
            continue                    # a folder appearing or going away is no delivery; its files are judged (1.13.0)
        (inside if contained(p, owned_paths, root) else outside).append(p)
    return inside, outside


def undeclared_residue(before: dict, after: dict, outside: list[str]) -> dict[str, dict]:
    """The `before`/`after` manifest entry for each of `_undeclared()`'s own `outside`
    paths — a rejected attempt's writes to paths it did not own. `supervisor.loop` reverts these at the moment the
    attempt is rejected, before the retry dispatches, so there is nothing left to clean up (and be blamed for
    cleaning up). No second definition of "unowned change": `outside` is exactly what `verify()` already computed
    to fail the delivery."""
    return {p: {"before": before.get(p), "after": after.get(p)} for p in outside}


def as_job(layout: Layout) -> bool:
    """run the command part of verification as a tracked process job (default) instead of inside the loop."""
    v = routing_config.load(layout).get("verification_job") or {}
    if "as_job" in v:
        return bool(v["as_job"])
    return True


# A command result with no exit_code never ran to a verdict (not allow-listed, a bad cwd, an unparsable or
# malformed entry, the test budget exhausted, more commands than the cap) — a verifier-condition failure,
# this module's own `infra` cause, never one on the work itself. These three detail substrings are the same kind
# of failure outside the command path (verify()'s own pre/post/post-command snapshot, the last one shared with
# scan_command_writes() and so with the tracked verify job too).
_INFRA_DETAIL_MARKERS = ("pre-dispatch snapshot failed", "post-delivery snapshot failed", "post-command snapshot failed")


def failure_reason(outcome: Outcome) -> str | None:
    """Classify a failed Outcome for escalation.record_failure's `reason`: `"infra"` for a
    verifier-condition failure (interpreter, cwd, PATH, allow-list, basetemp, a malformed entry, a lost
    command, the test budget) that says nothing about the delivered work; `None` (the default,
    `escalation.classify`'s "substance") once a declared command actually ran and disagreed, or the
    delivery itself failed a structural check (missing artifact, undeclared write). A passing Outcome
    classifies as `None` too — the caller only asks this of a failure."""
    if outcome.ok:
        return None
    tests = (outcome.report or {}).get("tests")
    if tests:
        failed = [r for r in tests if r.get("exit_code") != 0]
        if failed and all(r.get("exit_code") is None for r in failed):
            return "infra"
        return None
    if any(marker in outcome.detail for marker in _INFRA_DETAIL_MARKERS):
        return "infra"
    return None


def commands_outcome(ok: bool, results: list[dict], fixed: list[str], checks_declared: bool,
                     environment: dict[str, str] | None = None, conditions_digest: str | None = None,
                     fallback_note: str = "") -> Outcome:
    """The Outcome for a finished command run — shared by the inline path and the verify job (supervisor.verify_job).
    `environment` (declared_environment()), when given, is carried on the report as-is: the same pinned
    (interpreter, cwd, PATH) triple the worker's own brief states, so verification.json and the brief can be
    compared directly instead of inferred to agree. `conditions_digest`, when given, names which resolved
    conditions (verify.resolved_conditions) this round judged the delivery by. `fallback_note`, when non-empty
    (no recorded conditions for this attempt), is folded into the detail — never left for the report alone to
    carry, so a reader of the verdict sees it without opening a second file."""
    report_extra = {}
    if environment is not None:
        report_extra["environment"] = environment
    if conditions_digest is not None:
        report_extra["conditions_digest"] = conditions_digest
    if not ok:
        failed = [r for r in results if r.get("exit_code") != 0]
        fixed_set = {c.strip() for c in fixed}
        label = "required check failed: " if any(str(r.get("command", "")).strip() in fixed_set for r in failed) else "declared test failed: "
        detail = (label
                 + "; ".join(f"{r['command']} -> {r.get('exit_code') if r.get('exit_code') is not None else r.get('error')}"
                             for r in failed))
    else:
        detail = "artifacts present; " + ("required checks and " if checks_declared else "") + "declared tests passed"
    if fallback_note:
        detail = f"{detail} ({fallback_note})"
    return Outcome(ok, detail, report={"tests": results, **report_extra})


def verify(layout: Layout, task: Task, files: list[str], declared_tests: list[dict] | None = None,
          before: dict | None = None, require_tests: bool = False, ignore: tuple[str, ...] = (),
          checks: list[dict] | None = None, run_commands: bool = True,
          conditions: dict | None = None) -> Outcome:
    """Verify one delivery. `before` is a snapshot() taken before dispatch (present for every writing job); `ignore`
    names roots that other work was writing during the attempt (concurrent jobs), which this delivery is not
    answerable for; `checks` are the task contract's own executable checks, re-run before the worker's evidence.
    `conditions` is the dispatch-time record (supervisor.loop's conditions.json, read beside before_manifest.json)
    this delivery is promised it is judged by — the allow-list, the three limits, the environment base names and
    the declared-environment triple; `conditions_or_fallback` reads live and names that fallback in the detail of
    the returned Outcome when it is missing or unreadable, rather than judging silently on whatever
    config/routing.yaml holds right now.
    With `run_commands=False` the file checks run now and the commands are returned as `report["pending_commands"]`
    for a tracked verify job to execute — the Outcome is then provisional (ok=True, nothing recorded) and its
    report also carries `command_write_before` (this call's own pre-command repo_manifest),
    `command_write_ignore` (`ignore`, unchanged), `command_write_started` (the moment that baseline was
    taken) and `conditions` (the parameter as given, unresolved — None stays None, so the tracked job falls
    back and says so on its own terms rather than inheriting this call's fallback) across, so that job's own
    post-command scan (supervisor.verify_job, scan_command_writes) judges the identical baseline this call
    would have, and can re-ask which roots another job owns for the window that opens here."""
    missing = [f for f in files if not (layout.root / f).exists()]
    if missing:
        return Outcome(False, "missing artifacts: " + ", ".join(missing))
    scoped = task.scoped_paths()
    violations = containment_violations(files, scoped, layout.root)
    if violations:
        return Outcome(False, "writes outside owned paths: " + ", ".join(violations))
    if before and before.get("error"):
        return Outcome(False, f"pre-dispatch snapshot failed: {before['error']}")
    window_open = ""                  # when the post-command scan's own window opens: before its baseline is read
    if before:
        from .store import now_iso
        window_open = now_iso()
        try:
            after = snapshot(layout, task)
        except OSError as exc:
            return Outcome(False, f"post-delivery snapshot failed: {exc}")
        if after.get("error"):
            return Outcome(False, f"post-delivery snapshot failed: {after['error']}")
        venv_violations = _venv_startup_violations(before.get("venv_startup") or {}, after.get("venv_startup") or {})
        if venv_violations:
            return Outcome(False, "a declared test root's own virtual environment startup surface changed "
                           "during the attempt: " + ", ".join(venv_violations))
        skip = excluded_files(layout)
        own = own_transitions(layout)
        if scoped:
            inside, _ = _undeclared(before.get("owned") or {}, after.get("owned") or {}, set(files), scoped, layout.root,
                                    ignore, skip, own)
            if inside:
                return Outcome(False, "undeclared changes inside owned paths: " + ", ".join(inside))
        inside_repo, outside_repo = _undeclared(before.get("repo") or {}, after.get("repo") or {}, set(files),
                                                scoped, layout.root, ignore, skip, own)
        undeclared = outside_repo if scoped else inside_repo + outside_repo
        if undeclared:
            what = "undeclared writes outside owned paths: " if scoped else "undeclared writes: "
            residue = undeclared_residue(before.get("repo") or {}, after.get("repo") or {}, outside_repo)
            return Outcome(False, what + ", ".join(sorted(undeclared)[:20]),
                           report={"residue": residue} if residue else {})
    checks = list(checks or [])
    if not declared_tests and require_tests:
        if task.evidence == "commands":
            why = "this task requires command evidence (`evidence: commands`)"
        else:
            why = "this task declares tests on a model lane"
        return Outcome(False, f"no test evidence: {why}, so the delivery must report the commands "
                              "it ran as `tests: [{command, exit_code}]` and they must pass when re-run here")
    to_run = checks + [t for t in (declared_tests or [])
                       if not any(str((t or {}).get("command", "")).strip() == c["command"].strip() for c in checks)]
    if to_run:
        fixed = [c["command"] for c in checks]
        if not run_commands:
            # The tracked lane (supervisor.verify_job) runs these commands in a separate process, possibly long
            # after this call returns - its own post-command scan needs the same pre-command baseline and the
            # same `ignore` this call already has, carried here rather than re-snapshotted once the job starts
            # (a second snapshot would race the first instead of bracketing the same window it does). `conditions`
            # is carried exactly as given (None stays None) rather than resolved here, so a missing record falls
            # back and says so independently in the tracked job's own process too.
            return Outcome(True, "artifacts present; commands pending",
                           report={"pending_commands": to_run, "fixed": fixed,
                                    "command_write_before": (after.get("repo") or {}) if before else None,
                                    "command_write_ignore": list(ignore),
                                    "command_write_started": window_open,
                                    "conditions": conditions})
        cond, fallback_note = conditions_or_fallback(layout, conditions)
        lim = cond["limits"]              # the inline path clamps the two time limits (G3): it holds state/.lock
        ok, results = run_declared_tests(layout.root, to_run, cond["allowed_test_commands"], tag=f"verify_{task.id}",
                                         roots=tuple(task.test_roots), timeout_s=min(lim["per_command_timeout_s"], TEST_TIMEOUT_S),
                                         budget_s=min(lim["budget_s"], TEST_BUDGET_S), max_commands=lim["max_commands"],
                                         layout=layout, env_base_names=cond["env_base_names"],
                                         current_allowed=allowed_test_commands(layout))
        outcome = commands_outcome(ok, results, fixed, bool(checks), environment=cond["declared_environment"],
                                   conditions_digest=conditions_digest(cond), fallback_note=fallback_note)
        if before:
            outcome = scan_command_writes(layout, after.get("repo") or {}, outcome, to_run,
                                          cond["permitted_command_writes"], ignore,
                                          task_id=task.id, started=window_open, owned_paths=scoped)
        return outcome
    return Outcome(True, "artifacts present" if files else "no artifacts declared")
