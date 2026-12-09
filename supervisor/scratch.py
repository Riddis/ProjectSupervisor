"""Attempt scratch: the test-runner temp trees a task's jobs leave behind, removed once nothing can still need them.

Every agent session is told to run pytest with `--basetemp=<its run dir>/pytest_tmp` (`_vendor/handoff.py`), and
agents add their own variants (`pytest_full`, `pytest_final2`, ...). The verifier's own re-run uses
`runs/pytest_tmp/verify_<task>_<time>` and removes it only when verification passes. A framework test suite builds
thousands of small project trees per run, so a busy project accumulated millions of files under `runs/` that no
check ever saw: `runs/` is git-ignored and excluded from every manifest scan.

What counts as scratch, and nothing else:
- a top-level directory of an attempt's run directory (`runs/<task>/<job id>/`) named `pytest*` or `basetemp*`;
- the verifier's `runs/pytest_tmp/verify_<task>_<digits>` directories of that task.
Never a link or junction, never a file, never anything deeper or differently named: an attempt's own records
(HANDOFF.md, result.json, manifests, reports) are never touched.

When it is removed:
- `clear_task(..., keep=...)` when a new delivery attempt of the task is dispatched: the earlier attempts are closed,
  so a failed verification's scratch stays as evidence exactly until the retry starts;
- `clear_task(...)` when the task reaches COMPLETE or CANCELLED (beside `jobs.archive_terminal`);
- `sweep_terminal(...)` once per loop start, for terminal tasks that finished before this existed.
A job directory whose record is still PREPARED/SUBMITTED/RUNNING is always skipped."""
from __future__ import annotations

import os
import re
import shutil
import stat
from pathlib import Path

from .paths import Layout

SCRATCH_PREFIXES = ("pytest", "basetemp")
VERIFY_PARENT = "pytest_tmp"            # runs/pytest_tmp/, the verifier's own basetemp parent (verify._isolate_pytest)


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction())
    except OSError:
        return True


def _onerror(func, path, _exc):
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def _remove(p: Path) -> bool:
    shutil.rmtree(p, onerror=_onerror)
    return not p.exists()


def scratch_in(run_dir: Path) -> list[Path]:
    """The scratch directories directly inside one job's run directory."""
    try:
        entries = list(os.scandir(run_dir))
    except OSError:
        return []
    out = []
    for e in entries:
        p = Path(e.path)
        if e.name.lower().startswith(SCRATCH_PREFIXES) and e.is_dir(follow_symlinks=False) and not _is_link(p):
            out.append(p)
    return sorted(out)


def verify_scratch(layout: Layout, task_id: str) -> list[Path]:
    """The verifier's own leftover basetemps for `task_id` (kept by a failed verification)."""
    parent = layout.runs / VERIFY_PARENT
    pat = re.compile(r"^verify_" + re.escape(task_id) + r"_\d+$")
    try:
        entries = list(os.scandir(parent))
    except OSError:
        return []
    return sorted(Path(e.path) for e in entries
                  if pat.match(e.name) and e.is_dir(follow_symlinks=False) and not _is_link(Path(e.path)))


def _open_run_dirs(layout: Layout, task_id: str) -> set[str]:
    from . import jobs as jobs_mod
    out = set()
    for rec in jobs_mod.for_task(layout, task_id):
        if rec.get("phase") in jobs_mod.OPEN_PHASES:
            out.add(os.path.normcase(str(layout.runs / task_id / rec.get("attempt_id", ""))))
            rd = (rec.get("spec") or {}).get("run_dir")
            if rd:
                out.add(os.path.normcase(str(Path(rd))))
    return out


def clear_task(layout: Layout, task_id: str, keep: set[str] | frozenset = frozenset(), actor: str = "loop",
               why: str = "") -> int:
    """Remove the scratch of every job directory of `task_id` except those named in `keep` (job ids) and those with a
    job still open; with nothing open at all, also the verifier's leftovers. Returns how many directories went.
    Never raises: cleaning up must not stop the work it follows."""
    try:
        task_runs = layout.runs / task_id
        open_dirs = _open_run_dirs(layout, task_id)
        targets: list[Path] = []
        if task_runs.is_dir() and not _is_link(task_runs):
            for e in os.scandir(task_runs):
                job_dir = Path(e.path)
                if (not e.is_dir(follow_symlinks=False) or e.name in keep or _is_link(job_dir)
                        or os.path.normcase(str(job_dir)) in open_dirs):
                    continue
                targets.extend(scratch_in(job_dir))
        if not open_dirs:
            targets.extend(verify_scratch(layout, task_id))
        removed = sum(1 for p in targets if _remove(p))
        if removed:
            from . import tasks as tasks_mod
            tasks_mod.log(layout, "scratch_cleared", actor, task=task_id, dirs=removed, why=why or None)
        return removed
    except Exception:                                   # noqa: BLE001 - best effort, never in the way
        return 0


def sweep_terminal(layout: Layout) -> int:
    """Once per loop start: clear the scratch of every COMPLETE/CANCELLED task that still has a run directory."""
    from . import tasks as tasks_mod
    total = 0
    try:
        names = [e.name for e in os.scandir(layout.runs) if e.is_dir(follow_symlinks=False)]
    except OSError:
        return 0
    for name in names:
        try:
            status = tasks_mod.load(layout, name).status
        except Exception:                               # noqa: BLE001 - not a task directory (thumbs, tmp, ...)
            continue
        if status in tasks_mod.TERMINAL:
            total += clear_task(layout, name, why="start-up sweep of a finished task")
    return total
