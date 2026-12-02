"""Entry point of a tracked verify job: `python -m supervisor.verify_job <input.json>`.

The loop has already done the fast part of verification (artifacts present, containment, before/after scan) and
hands the slow part — re-running the task's checks and the worker's reported test commands — to this process, so the
supervisor never blocks on a test budget and PAUSE/DRAIN/STOP keep working while tests run. Once those commands have
run, this is also where the post-command write scan lands for this lane (the project's own default,
verification_job.as_job): `spec["command_write_before"]` is the pre-command repo_manifest the loop already took,
carried here across the process boundary, and verify.scan_command_writes() takes the matching post-command one and
folds the same verdict into the outcome the inline path would have reached. Whose write a change is, is not carried:
`spec["command_write_started"]` (when that baseline was taken) lets the scan ask the store itself, in this process,
which roots another job owns and what the supervisor recorded writing — the window this job holds open is one the
loop could not have enumerated before dispatching it. The result goes to result.json in this
job's own run dir (SUPERVISOR_RUN_DIR, the same env var any process job's adapter already sets, one less id to
parse), as {"status": "COMPLETE", "verification": {"ok", "detail", "report"}};
a crash or timeout surfaces as a FAILED job and the loop records a failed verification with that reason.

`spec["conditions"]` carries the dispatch-time conditions record (the allow-list, the three limits, the
environment base names, the declared-environment triple, and the post-command scan's own permitted-write globs)
exactly as the loop's own call to `verify.verify()` had it — None when nothing was recorded for this attempt.
This is the second of config/routing.yaml's own two read points for verification's settings: judging the
commands, and the writes they make, by what the file holds *now*, in this separate process, after the loop's
own read, is exactly the route a delivery that owns `config/routing.yaml` could otherwise widen its own
evidence through. `verify.conditions_or_fallback` resolves `spec["conditions"]` the same way the loop's call
does — live, with a note in the detail — when it is missing, so neither half of the tracked lane decides this
attempt's verdict, or what its commands were allowed to overwrite, from the live file."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import verify
from ._vendor.contract import atomic_json
from .paths import Layout


def run(input_path: Path) -> dict:
    spec = json.loads(Path(input_path).read_text(encoding="utf-8"))
    layout = Layout(Path(spec["root"]))
    to_run = list(spec.get("commands") or [])
    cond, fallback_note = verify.conditions_or_fallback(layout, spec.get("conditions"))
    lim = cond["limits"]                  # the tracked job honours the configured limits, no inline-path clamp (G3)
    ok, results = verify.run_declared_tests(layout.root, to_run, cond["allowed_test_commands"],
                                            tag=f"verify_{spec['task_id']}", roots=tuple(spec.get("roots") or ()),
                                            timeout_s=lim["per_command_timeout_s"], budget_s=lim["budget_s"],
                                            max_commands=lim["max_commands"], layout=layout,
                                            env_base_names=cond["env_base_names"],
                                            current_allowed=verify.allowed_test_commands(layout))
    outcome = verify.commands_outcome(ok, results, list(spec.get("fixed") or []), bool(spec.get("fixed")),
                                      environment=cond["declared_environment"],
                                      conditions_digest=verify.conditions_digest(cond), fallback_note=fallback_note)
    before_repo = spec.get("command_write_before")
    if before_repo is not None:
        outcome = verify.scan_command_writes(layout, before_repo, outcome, to_run,
                                             cond["permitted_command_writes"],
                                             tuple(spec.get("command_write_ignore") or ()),
                                             task_id=spec["task_id"],
                                             started=str(spec.get("command_write_started") or ""),
                                             owned_paths=spec.get("owned_paths"))
    return {"status": "COMPLETE", "verification": {"ok": outcome.ok, "detail": outcome.detail, "report": outcome.report},
            "digest": spec.get("digest"), "task_id": spec["task_id"]}


def main(argv: list[str]) -> int:
    input_path = Path(argv[1])
    run_dir = Path(os.environ["SUPERVISOR_RUN_DIR"])
    run_dir.mkdir(parents=True, exist_ok=True)
    try:
        payload = run(input_path)
    except Exception as exc:                      # noqa: BLE001 - report, never die silently
        payload = {"status": "FAILED", "error": f"verify job crashed: {type(exc).__name__}: {exc}"[:500]}
    atomic_json(run_dir / "result.json", payload)
    return 0 if payload.get("status") == "COMPLETE" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
