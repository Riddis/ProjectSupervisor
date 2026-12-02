"""`supervisor` command line. All writes go through the library; the Control Center uses the same commands."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import typer
import yaml
from typer.core import TyperGroup

from . import __version__
from . import commands as commands_mod
from . import doctor as doctor_mod
from . import plugins as plugins_mod
from . import gates as gates_mod
from . import inbox as inbox_mod
from . import project as project_mod
from . import render, runtime
from . import tasks as tasks_mod
from .paths import Layout, NoProject, find_root

class _Commands(TyperGroup):
    """The top-level command group. Plugin command groups (`registry.cli`) are looked up only when a name is not a
    built-in command, or when the whole list is wanted (`--help`), however the CLI is invoked (a process, `app(...)`,
    a test runner): resolving a built-in command — `status` above all, which must change nothing — never sets up an
    plugin. Before 1.10.0 they were attached when this module was imported."""

    def get_command(self, ctx, name):
        return super().get_command(ctx, name) or _plugin_group().get_command(ctx, name)

    def list_commands(self, ctx):
        own = super().list_commands(ctx)
        return own + [n for n in _plugin_group().list_commands(ctx) if n not in own]


app = typer.Typer(help="Supervisor: run a project with AI agents under a deterministic supervisor and a Control Center.",
                  no_args_is_help=True, pretty_exceptions_enable=False, cls=_Commands)
task_app = typer.Typer(help="task store")
gate_app = typer.Typer(help="gates")
inbox_app = typer.Typer(help="owner inbox (machine/fallback path; normally answered in the Control Center)")
issue_app = typer.Typer(help="issues (state/issues/*.yaml; normally resolved in the Control Center)")
lane_app = typer.Typer(help="model/API lanes (routing.yaml adapters): forget a lane-level unavailability")
checkpoint_app = typer.Typer(help="accepted-work checkpoints (git commits of a COMPLETE task's own paths)")
plugin_app = typer.Typer(help="project plugins (plugins/*.py, listed in project.yaml)")
boundary_app = typer.Typer(help="framework boundary check (gate G1) - for framework contributors")
skills_app = typer.Typer(help="the framework's skills in this project: status and update")
plan_app = typer.Typer(help="recovery plans: validate, apply (the journalled, resumable "
                            "applier) and inspect state/plans/*.yaml")
app.add_typer(task_app, name="task")
app.add_typer(gate_app, name="gate")
app.add_typer(inbox_app, name="inbox")
app.add_typer(issue_app, name="issue")
app.add_typer(lane_app, name="lane")
app.add_typer(checkpoint_app, name="checkpoint")
app.add_typer(plugin_app, name="plugin")
app.add_typer(boundary_app, name="boundary")
app.add_typer(skills_app, name="skills")
app.add_typer(plan_app, name="plan")


def _layout(load: bool = True) -> Layout:
    """The project here. `load=False` sets no plugin up: `supervisor migrate` must work while a plugin fails to
    load (1.12.0), and its migrations need only the manifests."""
    root = find_root()
    if root is None:
        raise typer.BadParameter(str(NoProject("no project.yaml found here or above; run `supervisor init <dir>` "
                                               "or set SUPERVISOR_ROOT")))
    layout = Layout(root).ensure()
    if load:
        plugins_mod.load(layout)
    return layout


def _reader() -> Layout:
    """For read-only commands (`status`): the project as it is — no directories created (`Layout.ensure`), no plugin
    set up (setup is project code and may write; loading also reconciles state/runtime/projection_paths.json)."""
    root = find_root()
    if root is None:
        raise typer.BadParameter(str(NoProject("no project.yaml found here or above; run `supervisor init <dir>` "
                                               "or set SUPERVISOR_ROOT")))
    return Layout(root)


def _job_id() -> str | None:
    """`SUPERVISOR_ATTEMPT`, read once, here, at the CLI boundary: every `submit`/`submit_or_apply`
    call below passes its result on explicitly as `job_id`, so `commands.py` never reads the environment itself
    (a job's own `SUPERVISOR_ATTEMPT` leaks into this same process tree, so a read any deeper would
    mislabel a direct, interactive `commands.submit_or_apply(...)` call, the Control Center's `act()` among
    them, the moment it happened to run under one)."""
    return os.environ.get("SUPERVISOR_ATTEMPT") or None


def _echo_cmd(outcome: dict, task_id: str) -> None:
    """Print a command outcome; render projections when we applied it ourselves (a running loop renders on its own)."""
    if outcome.get("queued"):
        typer.echo(f"{task_id}: queued ({outcome['id']}) — the running supervisor applies it within one iteration")
        return
    if not outcome.get("ok", True):
        raise typer.BadParameter(f"{task_id}: {outcome.get('error')}")
    render.render_all(_layout())
    res = outcome.get("result") or {}
    typer.echo(f"{task_id}: {res.get('status', 'ok')}" + (f" ({res['skipped']})" if res.get("skipped") else ""))
    for w in res.get("warnings") or []:
        typer.echo(f"warning: {w}")


def _writer(load: bool = True) -> Layout:
    """For commands that mutate state/ directly: refuse while a supervisor holds the lock (single-writer rule)."""
    from .locks import holder
    layout = _layout(load=load)
    h = holder(layout.lock)
    if h is not None:
        raise typer.BadParameter(f"a supervisor holds state/.lock ({h.get('owner')}); use `supervisor cmd <kind> <json>` "
                                 "or the Control Center so the running loop applies the change")
    return layout


# ------------------------------------------------------------------ project lifecycle

@app.command()
def version():
    """Installed framework version."""
    typer.echo(__version__)


@app.command()
def init(directory: str = typer.Argument(".", help="project folder to create or fill (must be empty or have no project.yaml)"),
         name: str = typer.Option("", help="project name (defaults to the folder name)"),
         force: bool = typer.Option(False, help="write template files even if the folder already has a project.yaml")):
    """Create a thin project from the framework's template: project.yaml, config/, agents/, state/, docs/, plugins/,
    start scripts. Nothing project-specific is decided here — the setup skill (or you) fills the template in."""
    from . import template, updates
    target = Path(directory).resolve()
    fw = updates.framework_dir()
    if target == fw or (fw in target.parents and (fw / "runs") not in (target, *target.parents)):   # runs/ is scratch
        raise typer.BadParameter(f"{target} is inside the framework clone ({fw}); projects live in their own folder, "
                                 "never in the framework repository")
    if (target / "project.yaml").exists() and not force:
        raise typer.BadParameter(f"{target} already has a project.yaml (use --force to re-stamp template files)")
    written = template.stamp(target, name=name or target.name, force=force)
    for p in written:
        typer.echo(f"wrote {p.relative_to(target)}")
    typer.echo(f"\nproject '{name or target.name}' created at {target}\n"
               "next: fill in project.yaml, config/routing.yaml, agents/ and state/tasks_seed.yaml (the setup skill does this), "
               "then `supervisor doctor` and `supervisor task import`.")


migrate_app = typer.Typer(help="bring a project's state and config up to the installed framework version "
                              "(idempotent); `attempts` derives the attempt-identity migration's mapping "
                              "(--dry-run), writes a reviewed one onto the store "
                              "(--apply) or checks an applied store against it (--check)")
app.add_typer(migrate_app, name="migrate")


@migrate_app.callback(invoke_without_command=True)
def migrate(ctx: typer.Context,
           dry_run: bool = typer.Option(False, help="report what would change without writing")):
    """Bring a project's state and config up to the installed framework version (idempotent)."""
    if ctx.invoked_subcommand is not None:
        return
    from . import migrations
    layout = _writer(load=False)
    try:
        notes = migrations.run(layout, dry_run=dry_run)
    except migrations.MigrationError as exc:
        raise typer.BadParameter(str(exc))
    for n in notes:
        typer.echo(n)
    if not notes:
        typer.echo("nothing to migrate")


@migrate_app.command("attempts")
def migrate_attempts(
       dry_run: bool = typer.Option(False, "--dry-run", help="derive the mapping and report it; writes nothing "
                                     "else"),
       apply: bool = typer.Option(False, "--apply", help="write a reviewed mapping's identity fields onto the "
                                  "store; refuses without --mapping"),
       check: bool = typer.Option(False, "--check", help="the migration's seven assertions against the store and "
                                  "the mapping's own report.json, read-only; refuses without --mapping"),
       out: Path = typer.Option(..., "--out", help="directory for this run's own files: mapping.json/report.json/"
                                "summary.md for --dry-run, apply_report.json for --apply, check_report.json for "
                                "--check"),
       mapping: Path = typer.Option(None, "--mapping", help="a reviewed dry run's mapping.json; required for "
                                    "--apply and --check"),
       overrides: Path = typer.Option(None, "--overrides", help="a YAML file of job id -> cause, forcing the "
                                      "mapping's detected cause for the named jobs (--dry-run only)"),
       compare: Path = typer.Option(None, "--compare", help="an earlier run's mapping.json; fails if a row "
                                    "changed, after writing this run's own files (--dry-run only)")):
    """Derive the attempt-identity mapping from the store as it stands, for a human
    to read before anything is migrated (--dry-run); write a reviewed one onto the store (--apply); or check an
    applied store against it (--check). Exactly one of the three is required; apply and check both refuse
    without --mapping, and apply never derives a mapping of its own."""
    modes = [name for name, flag in (("dry_run", dry_run), ("apply", apply), ("check", check)) if flag]
    if len(modes) != 1:
        raise typer.BadParameter("pass exactly one of --dry-run, --apply, --check")
    from . import migrations
    # --dry-run only derives and reports a mapping; it writes nothing to the store, so it needs no exclusive hold
    # on state/.lock and must still run while a supervisor is active. --apply and --check both belong to the
    # write path (one writes the store directly, the other is that write path's own read-only check) and keep
    # the single-writer guard.
    layout = _reader() if dry_run else _writer(load=False)
    try:
        if dry_run:
            report = migrations.dry_run_attempts(layout, out, overrides_path=overrides, compare_path=compare)
        elif apply:
            if mapping is None:
                raise typer.BadParameter("--apply refuses without --mapping")
            report = migrations.apply_attempts(layout, mapping, out)
        else:
            if mapping is None:
                raise typer.BadParameter("--check refuses without --mapping")
            report = migrations.check_attempts(layout, mapping, out)
    except migrations.MigrationError as exc:
        raise typer.BadParameter(str(exc))

    if dry_run:
        t = report["totals"]
        typer.echo(f"wrote mapping.json, report.json, summary.md to {out}")
        typer.echo(f"placed {t['placed']} of {t['records']} job record(s), {t['unplaced']} unplaced")
        if report["flags"]:
            typer.echo(f"flagged {len(report['flags'])}: see report.json")
        if "compare" in report:
            c = report["compare"]
            typer.echo(f"compared with {c['baseline']}: {c['unchanged']} unchanged, {len(c['added'])} added")
    elif apply:
        typer.echo(f"wrote apply_report.json to {out}")
        typer.echo(f"wrote {len(report['written'])}, already migrated {len(report['already_migrated'])}" +
                   (f", backed up to {report['backup']}" if report["backup"] else ""))
    else:
        typer.echo(f"wrote check_report.json to {out}")
        typer.echo("check passed" if report["ok"] else "check FAILED: see check_report.json")


@app.command()
def status():
    """Print the live state summary: reads the store and `state/runtime/supervisor.json`, writes nothing (STATE.md is
    `supervisor render`'s job). Before 1.10.0 this rendered STATE.md, so a read command rewrote a file while the loop
    held `state/.lock`, and with no runtime record passed it always reported the loop as not running. It first names the
    project it reads and whether a loop holds `state/.lock` (1.13.0): a probe that takes and releases the lock at
    once, and reads its owner sidecar when it cannot."""
    from . import locks
    layout = _reader()
    typer.echo(f"project: {layout.root}")
    held = locks.holder(layout.lock) if layout.lock.exists() else None
    typer.echo("lock: free" if held is None else f"lock: held by {held.get('owner', 'unknown')}"
               + (f" on {held['host']}" if held.get("host") else ""))
    typer.echo("\n".join(render.state_lines(layout, runtime=runtime.read(layout))).rstrip())


@app.command("render")
def render_cmd():
    """Render every markdown projection from the store."""
    for p in render.render_all(_layout(), force=True):          # an explicit ask always does the full pass
        typer.echo(f"rendered {p.name}")


@app.command()
def doctor():
    """Health checks: project.yaml, Python, state store, routing/role cards, git, agent CLIs, plugins."""
    checks = doctor_mod.run(_layout())
    for c in checks:
        typer.echo(f"{'FAIL' if not c.ok else 'WARN' if c.warn else 'OK  '} {c.name}: {c.detail}")
    raise typer.Exit(0 if all(c.ok for c in checks) else 1)


@app.command()
def check():
    """Validate the task store (fields, enums, dependencies, cycles); warn about open tasks naming a role routing does
    not configure or has made inactive, about checks off the allowed list, and about jobs no lane or python job runs.
    Reads only: no plugin is set up and nothing is created."""
    layout = _reader()
    tasks = tasks_mod.load_all(layout)
    errors = tasks_mod.validate_graph(tasks)
    for e in errors:
        typer.echo(f"ERROR {e}")
    from .models.task import TERMINAL
    open_tasks = [t for t in tasks.values() if t.status not in TERMINAL]
    for w in tasks_mod.contract_warnings(open_tasks, layout):
        typer.echo(f"WARN {w}")
    typer.echo(f"{len(tasks)} tasks; eligible: {', '.join(t.id for t in tasks_mod.eligible(layout, tasks)) or 'none'}")
    raise typer.Exit(1 if errors else 0)


# ------------------------------------------------------------------ tasks

@task_app.command("show")
def task_show(task_id: str):
    typer.echo(json.dumps(tasks_mod.load(_layout(), task_id).model_dump(mode="json"), indent=2, ensure_ascii=False))


@task_app.command("set-status")
def task_set_status(task_id: str, status: str, note: str = "", actor: str = "cli", force: bool = False):
    """Manual transition. COMPLETE is not allowed here; use deliver/verify/review/approve (advance). `--force` needs
    --actor owner and a --note, is persisted on the task and rendered as (forced)."""
    _echo_cmd(commands_mod.submit_or_apply(_layout(), "task.set_status", {"task_id": task_id, "status": status, "note": note,
                                                                       "force": force}, actor, job_id=_job_id()), task_id)


@task_app.command("import")
def task_import(seed: str = "state/tasks_seed.yaml", update_contracts: str = "",
                dry_run: bool = typer.Option(False, "--dry-run", help="validate and report what would change; "
                                             "writes nothing, works while a supervisor runs")):
    """Create tasks from the seed that do not exist yet; refresh only the named ids' contract fields. Idempotent.
    Goes through the command queue, so it also works while a supervisor is running (it applies it next iteration)."""
    ids = [s for s in update_contracts.split(",") if s]
    if dry_run:
        layout = _reader()                         # reads only: no plugin set up, nothing created
        try:
            res = tasks_mod.import_seed(layout, commands_mod.seed_path(layout, seed), ids, dry_run=True, actor="owner")
        except (ValueError, tasks_mod.TaskError) as exc:
            raise typer.BadParameter(str(exc))
        typer.echo(f"dry run: would create {len(res['created'])} ({', '.join(res['created']) or '-'}), "
                   f"update {len(res['updated'])} ({', '.join(res['updated']) or '-'}); nothing written")
        for w in res.get("warnings") or []:
            typer.echo(f"warning: {w}")
        return
    r = commands_mod.submit_or_apply(_layout(), "task.import", {"seed": seed, "update_contracts": ids}, "owner", job_id=_job_id())
    if r.get("queued"):
        typer.echo(f"queued ({r['id']}) — the running supervisor applies it within one iteration")
        return
    if not r.get("ok", True):
        raise typer.BadParameter(str(r.get("error")))
    render.render_all(_layout())
    res = r.get("result") or {}
    typer.echo(f"created {len(res.get('created', []))}, updated {len(res.get('updated', []))}")
    for w in res.get("warnings") or []:
        typer.echo(f"warning: {w}")


@task_app.command("create")
def task_create(file: str):
    """Add one task from a YAML file (same fields as the seed) through the command queue."""
    doc = yaml.safe_load(Path(file).read_text(encoding="utf-8"))
    _echo_cmd(commands_mod.submit_or_apply(_layout(), "task.create", {"task": doc}, "owner", job_id=_job_id()), doc.get("id", "?"))


@task_app.command("set-job")
def task_set_job(task_id: str, job_json: str, cost_category: str = ""):
    """Replace the task's job block, e.g. '{"adapter":"python","fn":"my_job"}'."""
    _echo_cmd(commands_mod.submit_or_apply(_layout(), "task.set_job", {"task_id": task_id, "job": json.loads(job_json),
                                                                       "cost_category": cost_category or None}, "owner",
                                           job_id=_job_id()), task_id)


@task_app.command("digest")
def task_digest(task_id: str, paths: str = ""):
    """sha256 digest of the task's artifact paths (its `paths` field, or --paths) — the identity of a delivery."""
    from ._vendor.contract import digest, manifest
    layout = _layout()
    t = tasks_mod.load(layout, task_id)
    ps = [p for p in paths.split(",") if p] or t.paths
    if not ps:
        raise typer.BadParameter("no paths recorded for this task; pass --paths")
    typer.echo(digest(manifest([layout.root / p for p in ps], root=layout.root)))


@task_app.command("deliver")
def task_deliver(task_id: str, digest: str, result: str = "", paths: str = "", actor: str = "cli"):
    _echo_cmd(commands_mod.submit_or_apply(_layout(), "task.deliver", {"task_id": task_id, "digest": digest, "result": result or None,
                                                                    "paths": [p for p in paths.split(",") if p]}, actor,
                                           job_id=_job_id()), task_id)


@task_app.command("verify")
def task_verify(task_id: str, digest: str, ok: bool = True, report: str = "", detail: str = "", actor: str = "owner"):
    """`--actor` names who ran this by hand (default `owner`: the verb that writes an authority record names who
    wrote it); a job's own command never reaches this -- see the route rule in commands.py."""
    _echo_cmd(commands_mod.submit_or_apply(_layout(), "task.verify", {"task_id": task_id, "digest": digest, "ok": ok,
                                                                   "report": report or None, "detail": detail}, actor,
                                           job_id=_job_id()), task_id)


@task_app.command("review")
def task_review(task_id: str, digest: str, role: str, verdict: str, vendor: str = "", report: str = "",
                actor: str = "owner"):
    """`--actor` names who ran this by hand (default `owner`, for the same reason `task verify` takes one)."""
    from . import tasks as tasks_mod
    layout = _layout()
    sha = tasks_mod.report_file_sha256(layout, report) if report else None     # the report as submitted, not as applied
    if report and sha is None:
        raise typer.BadParameter(f"--report {report}: missing, a link, outside the project or larger than "
                                 f"{tasks_mod.MAX_REPORT_BYTES // (1024 * 1024)} MiB; it cannot be bound to this review")
    _echo_cmd(commands_mod.submit_or_apply(layout, "task.review", {"task_id": task_id, "digest": digest, "role": role,
                                                                   "verdict": verdict, "vendor": vendor or None,
                                                                   "report": report or None, "report_sha256": sha},
                                           actor, job_id=_job_id()), task_id)


@task_app.command("approve")
def task_approve(task_id: str, digest: str, response: str = "ACCEPT", by: str = "owner", note: str = ""):
    _echo_cmd(commands_mod.submit_or_apply(_layout(), "task.approve", {"task_id": task_id, "digest": digest, "response": response,
                                                                    "note": note}, by, job_id=_job_id()), task_id)


@task_app.command("advance")
def task_advance(task_id: str):
    _echo_cmd(commands_mod.submit_or_apply(_layout(), "task.advance", {"task_id": task_id}, "owner", job_id=_job_id()), task_id)


@task_app.command("note")
def task_note(task_id: str, note: str, actor: str = "owner"):
    _echo_cmd(commands_mod.submit_or_apply(_layout(), "task.note", {"task_id": task_id, "note": note}, actor, job_id=_job_id()), task_id)


# ------------------------------------------------------------------ inbox, gates, plugins

@inbox_app.command("list")
def inbox_list(for_role: str = ""):
    """Open items (all roles by default)."""
    items = inbox_mod.open_items(_layout(), for_role or None)
    if not items:
        typer.echo("no open items")
        return
    for i in items:
        typer.echo(f"{i['id']} [{i.get('for')}] {i.get('subject')} - allowed: "
                   f"{', '.join(i.get('allowed_responses', [])) or 'free text'}")


@inbox_app.command("answer")
def inbox_answer(item_id: str, response: str, note: str = "", by: str = "owner"):
    """Record an answer (one of the item's allowed responses, or free text) and render HUMAN_INBOX.md. Calls
    `inbox.answer()` directly, with no command ever queued, so the route rule (`commands.py`'s own refusal for a
    job-tagged `inbox.answer`) never sees this verb at all -- a session carrying the job's own attempt marker
    must be refused here, before `_writer()`'s lock check, the same way a queued answer to an approval or a typed
    choice already is; an unmarked interactive session is untouched."""
    job_id = _job_id()
    if job_id:
        raise typer.BadParameter(f"a session submitting attempt {job_id} cannot answer an inbox item with this "
                                 "in-process verb and sign it as the owner; run `supervisor cmd inbox.answer "
                                 "--payload ...` instead, so the route rule judges it, or answer it interactively "
                                 "with SUPERVISOR_ATTEMPT unset")
    item = inbox_mod.answer(_writer(), item_id, response, note, by)
    render.render_all(_layout())
    typer.echo(f"{item_id}: {item.get('status')}")


@issue_app.command("resolve")
def issue_resolve(issue_id: str, resolution: str = "", resolving_task: str = "", by: str = "owner"):
    """Close an issue record: the only CLI verb that writes state/issues/, queued like every other command."""
    _echo_cmd(commands_mod.submit_or_apply(_layout(), "issue.resolve",
                                           {"issue_id": issue_id, "resolution": resolution,
                                            "resolving_task": resolving_task or None}, by, job_id=_job_id()), issue_id)


@lane_app.command("reset")
def lane_reset(lane: str, by: str = "owner"):
    """Forget a lane-level unavailability (a spent credit balance, say): `lane.reset`'s own CLI verb, queued like
    every other command, alongside `issue resolve` as the dead-code review's "handlers with no producer"."""
    outcome = commands_mod.submit_or_apply(_layout(), "lane.reset", {"lane": lane}, by, job_id=_job_id())
    if outcome.get("queued"):
        typer.echo(f"{lane}: queued ({outcome['id']}) — the running supervisor applies it within one iteration")
        return
    if not outcome.get("ok", True):
        raise typer.BadParameter(f"{lane}: {outcome.get('error')}")
    render.render_all(_layout())
    cleared = (outcome.get("result") or {}).get("cleared")
    typer.echo(f"{lane}: reset" + ("" if cleared else " (nothing to clear)"))


@checkpoint_app.command("retry")
def checkpoint_retry(task_id: str, by: str = "owner"):
    """Force one checkpoint attempt for a COMPLETE task right now, bypassing the automatic retry bound: `checkpoint.
    retry`'s own CLI verb, queued like every other command, alongside `lane reset` and `issue resolve`."""
    _echo_cmd(commands_mod.submit_or_apply(_layout(), "checkpoint.retry", {"task_id": task_id}, by,
                                           job_id=_job_id()), task_id)


@gate_app.command("show")
def gate_show():
    typer.echo(json.dumps(gates_mod.load(_layout()), indent=2))


@gate_app.command("set")
def gate_set(gate_id: str, status: str, evidence: str = "", actor: str = "cli"):
    """Record a gate status. An owner gate (owner_ack_required) needs --actor owner; an evidence gate needs --evidence."""
    try:
        gates_mod.set_status(_writer(), gate_id, status, [e for e in evidence.split(",") if e], actor)
    except gates_mod.GateError as exc:
        raise typer.BadParameter(str(exc))
    render.render_all(_layout())
    typer.echo(f"{gate_id}: {status}")


@gate_app.command("ack")
def gate_ack(gate_id: str, note: str = "", actor: str = "owner"):
    try:
        gates_mod.ack(_writer(), gate_id, actor, note)
    except gates_mod.GateError as exc:
        raise typer.BadParameter(str(exc))
    typer.echo(f"{gate_id}: acknowledged by {actor}")


@boundary_app.command("check")
def boundary_check(root: str = typer.Option("", help="framework checkout (default: the one running)"),
                   as_json: bool = typer.Option(False, "--json", help="machine-readable report")):
    """G1: no project or plugin import, no project-specific literal, no vendor name outside the listed files in
    supervisor/ (docs/BOUNDARY.md). Exit 0 clean, 1 violations, 2 when it cannot run. Needs no project."""
    from . import boundary
    raise typer.Exit(boundary.run(Path(root) if root else None, as_json=as_json, echo=typer.echo))


@boundary_app.command("words")
def boundary_words(targets: list[str] = typer.Argument(..., help="folders or built archives (a wheel, an sdist)")):
    """G1d's project words scan over any repository, folder or built archive, file names included: a plugin
    package and its wheel hold no project's information either. Uses the local word list
    (~/.config/supervisor/project-terms.toml). Exit 0 clean, 1 hits, 2 when it cannot run (no word list)."""
    from . import boundary
    raise typer.Exit(boundary.words([Path(t) for t in targets], echo=typer.echo))


@plan_app.command("validate")
def plan_validate(file: str, as_json: bool = typer.Option(False, "--json", help="machine-readable report")):
    """Validate a plan document against the store: refuses whole on any of the 26 named codes;
    writes nothing (`plans.propose` writes it; `plan apply` applies it). Exit 0 with an empty
    refusal list, 1 refused."""
    from . import plans as plans_mod
    doc = yaml.safe_load(Path(file).read_text(encoding="utf-8"))
    report, refusals = plans_mod.validate(doc, _reader())
    if as_json:
        typer.echo(json.dumps({"refusals": refusals, **report.as_dict()}, indent=2, ensure_ascii=False))
    else:
        if not refusals:
            typer.echo(f"valid: scope {report.scope}, {len(report.normalised)} normalisation(s)")
        for n in report.normalised:
            typer.echo(f"normalised: op {n['op_index']} {n['code']} -- {n['detail']}")
        for r in refusals:
            loc = f"op {r['op_index']}" if r["op_index"] is not None else "plan"
            typer.echo(f"{r['code']}: {loc} {r['field'] or ''} -- {r['message']}")
    raise typer.Exit(1 if refusals else 0)


@plan_app.command("apply")
def plan_apply(plan_id: str, as_json: bool = typer.Option(False, "--json", help="machine-readable report"),
               by: str = "owner"):
    """Queue `plan.apply` (proposes nothing: use `plan validate` plus `supervisor.plans.propose` to write one
    first) — applied by whichever process holds state/.lock: the loop, on its next iteration, when one is
    running it, or this invocation itself, inside the same lock, when none is. A human running this command is
    still the approval, exactly as the owner's own `apply_plan` choice is -- `--actor` defaults to `owner` for
    that reason, not to a role label. Needs an owner identity; refused from a job's own command. Exit 0 unless
    an immediately-applied plan ends `stuck` (a merely queued one is always 0: the loop decides its own exit)."""
    outcome = commands_mod.submit_or_apply(_layout(), "plan.apply", {"plan_id": plan_id}, by, job_id=_job_id())
    if outcome.get("queued"):
        typer.echo(f"{plan_id}: queued ({outcome['id']}) — the running supervisor applies it within one iteration")
        raise typer.Exit(0)
    if not outcome.get("ok", True):
        raise typer.BadParameter(f"{plan_id}: {outcome.get('error')}")
    result = outcome.get("result") or {}
    if as_json:
        typer.echo(json.dumps(outcome, indent=2, ensure_ascii=False, default=str))
    else:
        typer.echo(f"{plan_id}: {result.get('status')} (done {result.get('done') or []})")
    raise typer.Exit(1 if result.get("status") == "stuck" else 0)


@plan_app.command("show")
def plan_show(plan_id: str):
    """The stored plan document: status, journal (`done`, `order`), history and (once `stuck`) its owner item."""
    from . import plans as plans_mod
    doc = plans_mod.load_plan(_layout(load=False), plan_id)
    if doc is None:
        raise typer.BadParameter(f"no such plan {plan_id!r}")
    typer.echo(json.dumps(doc, indent=2, ensure_ascii=False, default=str))


@plan_app.command("cancel")
def plan_cancel(plan_id: str):
    """The owner's cancel_plan: abandon a `stuck` plan, keeping what already applied. Refused on any other status."""
    from . import plans as plans_mod
    try:
        doc = plans_mod.cancel_plan(_layout(), plan_id, by="cli")
    except plans_mod.PlanError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"{plan_id}: {doc['status']}")


@skills_app.command("status")
def skills_status():
    """Each skill the framework ships (or shipped) and its state here: current, missing, outdated, edited, retired."""
    from . import skills
    for e in skills.status(_layout(load=False).root):
        typer.echo(f"{e.state:<9} {e.rel}" + (f"  ({e.detail})" if e.detail else ""))


@skills_app.command("update")
def skills_update(dry_run: bool = typer.Option(False, help="report what would change without writing")):
    """Install missing skills and replace the ones nobody edited; an edited one is left, to merge by hand."""
    from . import skills
    for e in skills.update(_layout(load=False).root, dry_run=dry_run):
        typer.echo(f"{e.state:<9} {e.rel}" + (f"  ({e.detail})" if e.detail else ""))


@plugin_app.command("list")
def plugin_list():
    reg = plugins_mod.load(_layout())
    for name in reg.loaded:
        typer.echo(f"loaded {name}")
    for err in reg.errors:
        typer.echo(f"ERROR {err}")
    if not reg.loaded and not reg.errors:
        typer.echo("no plugins configured (project.yaml `plugins:`)")


@plugin_app.command("check")
def plugin_check_cmd(name: str):
    """Gate G5: whether plugin <name> conforms to the standard (docs/PLUGIN_STANDARD.md). Never runs its tests."""
    from . import plugin_check
    findings = plugin_check.run(_layout(load=False), name)
    for f in findings:
        typer.echo(f"{'OK  ' if f.ok else 'FAIL'} {f.name}: {f.detail}")
    raise typer.Exit(0 if all(f.ok for f in findings) else 1)


@plugin_app.command("new")
def plugin_new(name: str,
                  package: bool = typer.Option(False, "--package", help="create the standard plugin package "
                                               "(supervisor-plugin-<name>/) instead of a project-local module"),
                  directory: Path = typer.Option(None, "--dir", help="where --package creates it (default: here)")):
    """Scaffold plugins/<name>.py with its manifest and list it in project.yaml; with --package, the standard
    plugin package in its own folder (docs/PLUGIN_STANDARD.md)."""
    if package:
        from . import scaffold
        try:
            root = scaffold.package(directory or Path.cwd(), name)
        except (ValueError, FileExistsError) as exc:
            raise typer.BadParameter(str(exc)) from None
        typer.echo(f"created {root}: `pip install -e {root}` into a project's environment, list {name!r} under "
                   f"plugins: in its project.yaml, then `supervisor plugin check {name}` there")
        return
    layout = _layout()
    p = plugins_mod.scaffold_module(layout, name)
    doc = dict(project_mod.load(layout))
    exts = list(doc.get("plugins") or [])
    if name not in exts:
        exts.append(name)
        doc["plugins"] = exts
        project_mod.write(layout, doc)
    typer.echo(f"{p} ready; registered in project.yaml")


# ------------------------------------------------------------------ loop and control

@app.command()
def update(check_only: bool = typer.Option(False, "--check", help="report only; change nothing"),
           yes: bool = typer.Option(False, "--yes", "-y", help="apply without asking")):
    """Check the framework clone against origin; on yes: pull, reinstall, migrate, doctor, reload the loop."""
    from . import updates
    layout = _layout()
    status = updates.check(layout, fetch=True, max_age_s=0)
    if check_only or not status.available:
        for line in updates.describe(status):
            typer.echo(line)
        raise typer.Exit(0 if status.ok else 1)
    if yes:
        for line in updates.describe(status):
            typer.echo(line)
        result = updates.apply(layout, status)
        for step in result.steps:
            typer.echo("  " + step)
        if not result.ok:
            raise typer.BadParameter(result.error)
    else:
        result = updates.prompt_and_apply(layout, status, echo=typer.echo)
    if result and result.ok and result.restart_ui:
        typer.echo("restart any running Control Center so it imports the new code")


def _launch_update_check(layout: Layout, interactive: bool) -> None:
    """At launch: list what origin has that this clone does not; on a terminal, offer to update (fail-soft)."""
    from . import updates
    try:
        status = updates.check(layout, fetch=True)
    except Exception as exc:                                # noqa: BLE001 - never block a launch on the check
        typer.echo(f"update check skipped: {exc}")
        return
    if not status.available and not status.ok:
        typer.echo(updates.describe(status)[0])
        return
    if not status.available:
        if status.newer_release:                            # a pinned checkout: told, never offered a pull
            for line in updates.describe(status):
                typer.echo(line)
        return
    if not interactive:
        for line in updates.describe(status):
            typer.echo(line)
        typer.echo("run `supervisor update` (or use the Control Center banner) to apply")
        return
    result = updates.prompt_and_apply(layout, status, echo=typer.echo)
    if result and result.ok and result.restart_ui:
        typer.echo("updated: restarting on the new code (exit 3; a manual start needs to be run again)")
        raise typer.Exit(updates.RESTART_EXIT_CODE)


@app.command()
def run(sleep: float = 5.0, once: bool = False, max_iterations: int = 0, unattended: bool = False,
        no_update_check: bool = typer.Option(False, help="skip the origin check at launch")):
    """Run the supervisor loop (holds state/.lock). Exit code 3 = reload requested."""
    from .loop import ForeignEnvironmentError, Supervisor, UnmigratedJobsError, _check_launch_environment_guard, \
        _check_writer_guard
    layout = _layout()
    try:
        _check_launch_environment_guard()   # refuse a foreign job's own identity first
        _check_writer_guard(layout)       # before anything below can ever dispatch
    except (ForeignEnvironmentError, UnmigratedJobsError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    if not no_update_check and not once and not max_iterations:
        _launch_update_check(layout, interactive=False)     # the loop never blocks on a prompt: the UI asks
    sup = Supervisor(layout, sleep_s=sleep, unattended=unattended)
    code = sup.run(max_iterations=1 if once else (max_iterations or None), reset_decision=True)
    raise typer.Exit(code)


def _control(kind: str, actor: str):
    r = commands_mod.submit_or_apply(_layout(), kind, {}, actor, job_id=_job_id())
    typer.echo(json.dumps(r))


@app.command()
def pause(actor: str = "owner"):
    """Pause dispatch at the next safe point (running jobs finish)."""
    _control("loop.pause", actor)


@app.command()
def resume(actor: str = "owner"):
    _control("loop.resume", actor)


@app.command()
def stop(actor: str = "owner"):
    _control("loop.stop", actor)


@app.command()
def reload(actor: str = "owner"):
    _control("loop.reload", actor)


@app.command()
def drain(shutdown: bool = False, actor: str = "owner"):
    """Launch nothing more; let running jobs finish and be verified, then stop (--shutdown: then power the PC off)."""
    typer.echo(json.dumps(commands_mod.submit_or_apply(_layout(), "loop.drain", {"shutdown": shutdown}, actor, job_id=_job_id())))


@app.command()
def cmd(kind: str, payload: str = "{}", actor: str = "owner"):
    """Submit any command (JSON payload) — applied by the running supervisor, or directly if none runs. Run from
    inside a job's own argv (its process inherits `SUPERVISOR_ATTEMPT`), the command is tagged as that job's own:
    the job's result then waits on it, and a failure with no interactive submitter opens an owner item.
    Every other verb below is tagged the same way — `cmd` was only ever the first of them."""
    typer.echo(json.dumps(commands_mod.submit_or_apply(_layout(), kind, json.loads(payload), actor, job_id=_job_id())))


@app.command()
def supervisor():
    """Show runtime state. Reads only: no plugin set up."""
    typer.echo(json.dumps(runtime.read(_reader()), indent=2))


@app.command()
def ui(host: str = "127.0.0.1", port: int = 0,
       no_update_check: bool = typer.Option(False, help="skip the origin check at launch")):
    """Start the Control Center (FastAPI + Uvicorn), loopback-only by default; port from project.yaml unless given.
    At launch, lists framework updates available on origin and offers to apply them (exit 3 = restart on new code)."""
    import sys
    from .ui.app import run as run_ui
    layout = _layout()
    if not no_update_check:
        _launch_update_check(layout, interactive=sys.stdin.isatty())
    run_ui(layout, host=host, port=port or project_mod.ui_port(layout))


def main():
    app()


_plugins_cli: dict[str, tuple[object, TyperGroup]] = {}    # project root -> (its registry, its command groups)


def _plugin_group():
    """The current project's plugin command groups as one click group, built on first use (see _Commands). Kept
    per project root and only while that root's plugin registry is the one they were built from: another project
    (SUPERVISOR_ROOT or the working directory changed) or a reloaded registry (plugins.reset) builds them again.
    Each is mounted exactly as `app.add_typer(ext_app, name=name)` would mount it."""
    root = find_root()
    key = str(Layout(root).root) if root is not None else ""
    cached = _plugins_cli.get(key)
    if cached is not None and (root is None or plugins_mod.loaded(root) is cached[0]):
        return cached[1]
    holder = typer.Typer()
    reg = None
    if root is not None:
        try:
            reg = plugins_mod.load(Layout(root))
        except Exception as exc:                            # noqa: BLE001 - a broken plugin must not break the CLI
            print(f"warning: plugins not loaded, their command groups are missing from this CLI: {exc}", file=sys.stderr)
        for err in (reg.errors if reg else []):             # a failed plugin's `supervisor <name>` group is absent: say so
            print(f"warning: plugin not loaded ({err}); its commands are missing from this CLI", file=sys.stderr)
        for ext_app, name in (reg.cli_apps if reg else []):
            try:
                holder.add_typer(ext_app, name=name)
            except Exception as exc:                        # noqa: BLE001
                print(f"warning: command group {name!r} could not be attached: {exc}", file=sys.stderr)
    try:
        group = typer.main.get_group(holder) if holder.registered_groups else TyperGroup(name=None)
    except Exception as exc:                                # noqa: BLE001
        print(f"warning: plugin command groups could not be built: {exc}", file=sys.stderr)
        group = TyperGroup(name=None)
    _plugins_cli[key] = (reg, group)
    return group


if __name__ == "__main__":                                  # last: everything main() can reach is defined above
    main()
