# The public plugin API (`supervisor.plugin`)

A plugin imports `supervisor.plugin` and nothing else from `supervisor` (besides `supervisor.testing` in its tests,
which is explicitly unstable). Everything listed here is a promise: gate G2 (`python -m supervisor.api_contract
check`, `docs/BOUNDARY.md`) keeps `supervisor.plugin.__all__` equal to the recorded contract in `docs/plugin_api.json`
and compares both it and this document with the last release's. A name is removed, or its signature changed in a way
that breaks a caller, only in a major release, after a minor release that warns; an addition comes in a minor release
with a "Plugin API" entry in `CHANGELOG.md`. Each name has its own `###` section here; a change to what a section
promises (types, data shapes, semantics, error cases) is named in a "Plugin API" entry too, marked `(editorial)`
for wording only, `(breaking)` for a major release, or unmarked for a compatible change. Anything not listed here is
internal and may change in any release.

```python
from supervisor.plugin import Adapter, Check, Layout, Result, atomic_json, gpu
```

**Internal imports are deprecated (1.11.0).** A plugin that still imports anything else from `supervisor`
(`supervisor.inbox`, `supervisor.ui.deps`, `supervisor._vendor.contract`, ...) loads and works, but the loader issues
a `DeprecationWarning` at that file and line, and `supervisor doctor` shows a WARN (`plugin_imports`) naming each
import. The scan reads the source of every module in the project's `plugins/` folder, helpers included, and of
installed plugin modules. A later major release turns the WARN into a FAIL.

The API is introduced in 1.11.0. Where a name is the framework's own object, re-exported unchanged, it says so: the
behaviour described is the framework's, and a test reaches it through `supervisor.plugin` (`tests/test_plugin_reexports.py`).

## Registration

### `Registry`

The object `setup(registry)` receives: a plugin registers everything through it, from `setup()` only. Importing
a plugin module must change nothing, no registered lane, job or command and no started process, because the
loader may import a module to inspect it before deciding to set it up. `supervisor.plugins.import_side_effects()`
imports a module in a fresh interpreter and names every lane, python job and command kind the import itself
registered; the reference plugin's test holds it to none. The `Registry` exported here is a `typing.Protocol`, for
type hints and documentation; the loader's own registry has exactly these signatures (a test keeps them equal).
Plugins never construct one.

| Hook | Registers |
|---|---|
| `layout` | the project's `Layout` (an attribute, not a hook) |
| `identity` | the identity of the plugin being set up: its manifest's `identity`, which is the name `project.yaml` uses (an attribute, since 1.12.0). Build namespaced identifiers from it, e.g. `registry.python_job(registry.identity + "_sync", fn)` |
| `config_sections(*names)` | the `config/routing.yaml` sections this plugin reads with `config()` |
| `adapter(adapter)` | a job lane under `adapter.name` (see `Adapter`) |
| `python_job(name, fn)` | a deterministic job `fn(root, run_dir, **params) -> {"status", "artifacts", "notes"}` for `job: {adapter: python, fn: <name>, params: {...}}` |
| `job_schema(adapter, model)` | a pydantic model for the keys a job for `adapter` adds beyond `job_spec`'s framework-known fields: refused when unknown and a schema is declared for the adapter, warned when none is declared at all |
| `capabilities(adapter, mapping)` | `adapter`'s own capability data (`durable`, `network`, `max_duration_min`): matched against a task's declared `needs` instead of leaving the lane warned as `needs_lane_unknown`. One of the framework's own five lane names (whose capability data is `supervisor.capabilities`'s own stated table) is refused |
| `doctor_check(fn)` | `fn(layout) -> Check` |
| `overview_panel(fn)` | `fn(layout) -> {"title", "rows": [(label, value)], "progress": (value, max)?}` on the Overview |
| `packet_screen(fn)` | `fn(layout, text, where, *, job=None, task=None, lane=None)`, raising to refuse a brief |
| `projection(fn, path=None, name=None)` | `fn(layout) -> Path`, an extra rendered markdown view |
| `cli(app, name)` | a Typer app as `supervisor <name> ...` |
| `command(kind, fn)` | an owner command kind `fn(layout, payload, actor) -> dict`, idempotent by `payload["_id"]` |
| `inbox_kind(kind, label, page=None, answerable=False, show_evidence=True, score_keys=())` | an inbox item kind the plugin creates and owns |
| `ui_router(router, label, path)` | a FastAPI router and its sidebar entry |
| `template_dir(path)` | Jinja templates, loaded after the framework's |
| `static_dir(path, prefix)` | static files at `/static/<prefix>/...` |

`docs/FRAMEWORK_VS_PLUGIN.md` describes each hook in full. Names are unique: `adapter()` refuses a lane name
another lane already has, built in or another plugin's, and `python_job()`, `command()`, `inbox_kind()`,
`config_sections()`, `job_schema()` and `capabilities()` refuse a taken name the same way; `capabilities()` also
refuses one of the framework's own five lane names. A refusal is a `PluginError` from `setup()`: the plugin
does not load, and a required one blocks the loop. Registering the same object a second time is harmless, so an
plugin that still registers at import as well keeps working. Module-level `register(adapter)` and `@job(name)`
from the internal modules still work and are deprecated from 1.11.0.

### `PluginError`

A `RuntimeError`: what the registry raises for a refused registration, and what `config()` raises for a refused
read. Raised from `setup()`, it stops that plugin loading.

## Configuration

Until each plugin gets its own configuration (`plugins.<identity>` with a schema), a plugin
reads the sections of `config/routing.yaml` it declared, and the shared resource policy. The signatures below stay
when that change lands.

```python
from supervisor import plugin

def setup(registry):
    registry.config_sections("render", "encoder")      # this plugin's sections of config/routing.yaml

def render_config(layout):
    return plugin.config(layout, "render")               # {} when routing.yaml has no `render:` section
```

### `config`

`config(layout, section) -> dict`: the calling plugin's configuration, parsed for this call: a copy, so changing
it changes nothing, and a later call sees the file as it is then.

**A plugin whose manifest has a `config` table** (`docs/PLUGIN_STANDARD.md`, since 1.12.0) owns
`plugins.<identity>` in `config/routing.yaml`:
- `config(layout, <identity>)` is that whole section, validated by the pydantic model the manifest names, with the
  model's defaults filled in.
- `config(layout, <name>)` for a name in the manifest's `config.legacy_sections` is the sub-section of that name
  (`{}` when absent).

The section named like the identity merges in at the top, and any other nests under its own name. A section that
does not match the model is a `PluginError` naming every field. At load, that failure leaves nothing of the
plugin registered. (Before 2.9.0, until `supervisor migrate` had moved them, the values were also read from the
old top-level sections `config.legacy_sections` names, with a `DeprecationWarning` — gone below the supported
upgrade floor, `docs/UPDATING.md`: `config.legacy_sections` is still a manifest field, naming the sub-section
names above, just no longer a second place this reads from.)

**Any other plugin** reads the top-level `section` it declared with `registry.config_sections()`, as in 1.11.0.
`{}` when the file or the section is absent.

Raises `PluginError` when:

- the caller is not a plugin's code. The caller is the configured plugin whose module is running: a module
  listed under `plugins:` in `project.yaml` (recognised by its source file, so the same file imported under another
  name, as a project's tests may, is the same plugin), or a helper module it calls, which reads for that
  plugin;
- the section is not the calling plugin's: with a manifest `config` table, neither its identity nor one of its
  `config.legacy_sections`; otherwise not declared with `registry.config_sections()`, including a section another
  plugin declared and one the framework owns;
- the section does not match the manifest's model;
- the section is not a mapping, or `routing.yaml` is not valid YAML.

`registry.config_sections(*names)` takes routing.yaml keys (letters, digits, `_`, `-`). It refuses a framework
section (every top-level key of the template's `routing.yaml`, such as `roles`, `limits`, `capacity`, `timeouts`,
plus `gpu`, `resources` and `plugins`) and a section another plugin already declared: every setting has one
owner.

### `resources`

`resources(layout) -> dict`: the shared resource policy, `{"gpu": {...}}`, a copy parsed for this call. It is read
from `routing.yaml`'s `resources.gpu` (since 1.12.0), `{}` inside when absent. (Before 2.9.0, until `supervisor
migrate` had moved it, it also fell back to the old top-level `gpu` section with a `DeprecationWarning` — gone
below the supported upgrade floor, `docs/UPDATING.md`.)

A plugin with a manifest sees only the resources it declares in `requires.resources`: without `gpu` there, the
result is `{}`. A plugin without a manifest sees all of it, as in 1.11.0.

## Project paths

### `Layout`

`Layout(base: Path | None = None)`: the paths of one project. `base` is the project root (resolved to an absolute
path; a relative one against the current directory); without it, the root is found from `SUPERVISOR_ROOT` or the
nearest folder above the current directory holding `project.yaml`, and **falls back to the current working
directory when neither is found** (so `supervisor init .` can bootstrap an empty folder) — `Layout()` itself never
raises. `NoProject` exists for a caller that wants to refuse first: call `find_root()` and raise it yourself before
constructing a `Layout`, the pattern the CLI's own commands use. Every attribute is a `pathlib.Path` under `root`;
nothing is created until `ensure()`.

| Attribute | Path | Attribute | Path |
|---|---|---|---|
| `root` | the project root | `project_file` | `project.yaml` |
| `config` | `config/` | `agents` | `agents/` |
| `runs` | `runs/` (per-attempt run folders, git-ignored) | `docs` | `docs/` |
| `secrets` | `secrets/` | `uploads` | `uploads/` |
| `plugins` | `plugins/` | `state` | `state/` |
| `tasks` | `state/tasks/` | `decisions` | `state/decisions/` |
| `issues` | `state/issues/` | `inbox` | `state/inbox/` |
| `commands` | `state/commands/` | `commands_applied` | `state/commands/applied/` |
| `conversations` | `state/conversations/` | `gates` | `state/gates.yaml` |
| `owner_tasks` | `state/owner_tasks.yaml` | `log` | `state/log.jsonl` |
| `lock` | `state/.lock` | `render_lock` | `state/.render.lock` |
| `runtime` | `state/runtime/` | `jobs` | `state/runtime/jobs/` |
| `wake` | `state/runtime/wake` | | |

`ensure() -> Layout` creates the state folders and `runs/` and returns the layout. A plugin reads under `state/`
through the operations of this API, never by writing those files itself: the loop is their single writer.

## Files

The framework's own file primitives (`supervisor/_vendor/contract.py`), re-exported unchanged.

### `atomic_write_text`

`atomic_write_text(path, text, newline=None, keep=False) -> None`: writes `text` (UTF-8) to a fresh temporary file
beside `path` and replaces `path` with it in one step, so a reader never sees a half-written file and an interrupted
write leaves the old file whole. On Windows a replace is refused while another process holds the file open; the
write retries for about four seconds before raising. Missing parent folders are created. It prevents torn files, not
lost updates: two writers of one file must coordinate themselves.

- `newline`: as `open()`'s. `None` writes `"\n"` as the platform's line ending; `""` writes `text` exactly as given;
  `"\r\n"` or `"\n"` force one.
- `keep=True`: the new file keeps the old one's owner, group and permissions (POSIX mode bits and, on Linux, ACLs
  and extended attributes; the Windows DACL), a symlink's target is replaced and the link stays, and a file with
  several hard links is refused. When any of that cannot be done it raises a `PermissionError` subclass and leaves
  the old file as it was.
- Errors: the `OSError` of the failed write or replace; the temporary file is removed first.

### `atomic_json`

`atomic_json(path, data) -> None`: `data` as indented JSON (`json.dumps(data, indent=2)`), written with
`atomic_write_text`.

### `read_json`

`read_json(path)`: the parsed JSON of a UTF-8 file; a leading byte-order mark is accepted. Raises `OSError` when the
file cannot be read and `ValueError` (`json.JSONDecodeError`) when it is not JSON.

### `contained`

`contained(path, roots, root=None) -> bool`: whether `path` is one of `roots` or inside one. Relative paths (in
`path` and `roots`) resolve against `root`, or the current directory without it; `..` is resolved first, so a path
that climbs out of a root is not contained, and a sibling sharing a name prefix (`proj2` beside `proj`) is not inside
it. Raises `ValueError` when a path traverses a symbolic link or junction: containment is never decided through one.

## Job lanes

A plugin adds a lane with `registry.adapter(...)` from its `setup(registry)` (`docs/FRAMEWORK_VS_PLUGIN.md`).
The loop calls the methods below; it never calls them concurrently for one job.

Since 2.8.0, a process job's child does not inherit the loop's own environment: `ProcessAdapter.env()`'s
default is the declared allow-list (`config/routing.yaml`'s `env.base`, or `DEFAULT_BASE` when a project's
`routing.yaml` predates this release) plus this lane's own `env.lanes.<name>.add`/`.secrets`, keyed by the
adapter's own `name` — a project names an unusual variable there and every lane of that name gets it with no
code change. A vendor variable the loop's own launching environment happens to carry is not handed down unless
a project names it. A subclass that defines no `env()` gets this default, not the pre-2.8.0 full environment;
one whose child needs something the allow-list cannot express overrides `env()` (see `ProcessAdapter.env` below).

A dispatched job's own child process (`ProcessAdapter.env()` and its subclasses) carries `SUPERVISOR_ATTEMPT` as
before, `SUPERVISOR_JOB` added with the same value under its own name, and `SUPERVISOR_ATTEMPT_NO` added with the
integer the id's `.a<n>` suffix carries (`0` when it has none). `SUPERVISOR_ATTEMPT` keeps its value for one more
major version; code that still parses it, or a job id, for the attempt number should move to
`SUPERVISOR_ATTEMPT_NO` instead, since an id is no longer promised to carry that number in its own text.

### `Adapter`

The base class of every lane, for in-process or HTTP work (subclass `ProcessAdapter` for a subprocess).

| Member | Meaning |
|---|---|
| `name` | the lane's name: the adapter tasks and routing refer to (`job: {adapter: <name>}`) |
| `gpu` | `True` holds the project's single heavy-resource slot while a job runs (`limits.max_resource_jobs`) |
| `prepare(layout, task, attempt_id) -> dict` | the job's spec: a JSON-serialisable dict saved in the job record before launch. It must contain `adapter`, `task_id`, `attempt_id` and `run_dir` (usually `layout.runs / task.id / attempt_id`, created here). `attempt_id` is this job's own id, as before; it is no longer promised to parse as `<task>.a<n>`, so take `run_dir` from the spec `prepare()` itself built rather than rebuilding it from the id |
| `submit(spec) -> dict` | start the job; return a JSON-serialisable handle. Raise `CapacityDeferred` when it cannot start for now |
| `alive(handle) -> bool` | whether the job is still running |
| `collect(spec, handle) -> Result \| None` | `None` while running, else the `Result` |
| `recover(spec) -> dict \| None` | after a crash between `submit()` and the record of its handle: the handle of work already launched for this spec, or `None` when nothing was. Default `None` |
| `terminate(handle) -> None` | stop the job (owner cancel, timeout). Default: nothing |
| `lane_ready(layout) -> bool` | for a lane that deferred with lane-wide unavailability: whether it could serve now, before the saved time. Cheap and side-effect free. Default `False` |
| `reset_lane(layout) -> bool` | the owner command `lane.reset`: forget a lane-wide unavailability; whether there was one. Default `False` |

An exception from `prepare()`, `submit()`, `collect()` or `recover()` fails that one attempt (the job record is
`FAILED` with the exception text), not the loop.

### `ProcessAdapter`

An `Adapter` that runs a subprocess with crash-safe handles: the child's pid and creation time are kept in
`run_dir/status.json`, so a restarted loop re-adopts a running child (`recover`) instead of launching a second one.
Output goes to `run_dir/stdout.jsonl` and `run_dir/stderr.txt`; the job ends when the child writes
`run_dir/result.json` (`{"status", "artifacts", "notes", "error"}`) and exits, when it is idle for the spec's
`idle_s`, or at its hard cap (`timeout_s`). Override:

| Member | Meaning |
|---|---|
| `command(spec) -> list[str]` | the argv to run. Default `spec["argv"]` |
| `env(spec) -> dict` | the child's environment. Default (2.8.0): the declared allow-list (`env.base` plus this lane's own `env.lanes.<name>`, never the loop's own environment), plus the attempt id the recovery uses; keep those keys when overriding, and declare a name the allow-list does not carry in `env.lanes.<name>` rather than reading it from the loop's own environment |
| `parse_result(spec, handle) -> Result` | the `Result` after the child exits. Default: read `result.json`, or `FAILED` without one |
| `on_timeout(spec, handle) -> None` | salvage partial output before a timeout's `FAILED` result. Default: nothing |
| `limits(spec, handle) -> tuple` | `(hard-cap deadline epoch, idle seconds or None, idle CPU-seconds threshold)` |
| `handoff_before_cap` | `True` asks the job for a handoff shortly before its hard cap. Default `False` |

`prepare`, `submit`, `alive`, `collect`, `recover` and `terminate` are implemented; a subclass usually overrides
`prepare` (to build its spec, which `submit` reads: `run_dir`, `root` as the working directory, `timeout_s`,
optional `idle_s` and `stdin_file`) and `command`.

### `Result`

A dataclass, what `collect()` returns.

| Field | Meaning |
|---|---|
| `status: str` | `COMPLETE`, `PARTIAL`, `BLOCKED`, `FAILED`, or `DEFERRED` (re-queued, no attempt consumed) |
| `digest: str \| None` | **reserved, unset; deprecated.** The loop computes a delivery's digest itself from `artifacts`; nothing reads this field, and no lane need set it. Removal is announced for the next major version |
| `artifacts: list[str]` | root-relative paths of the files the job produced |
| `notes: str` | free text for the owner |
| `model`, `session_id: str \| None` | **reserved, unset.** No built-in lane forwards either onto the `Result` it returns any more: nothing in the framework ever read them there (the loop reads `status`, `error`, `artifacts`, `notes` and `raw` only), so only that unread assignment was removed. Each lane still parses the same session id and model id for its own `raw`/`result_meta.json`. A plugin lane may still set these fields for its own future reader |
| `usage: dict` | **reserved, unset** on `Result`, for the same reason as `model`/`session_id` above: the built-in lanes still parse and record token usage for their own ledgers (`record_usage`, `result_meta.json`), only the unread `Result.usage=` assignment is gone. A plugin lane may still set it for its own purposes -- one in-tree lane already does, for a reading that is not token usage at all |
| `error: str \| None` | why it failed |
| `raw: dict` | the lane's raw result, kept with the record |
| `reset_epoch: float \| None` | `DEFERRED` only: the earliest re-dispatch time |

### `job_spec`

`job_spec(task) -> dict`: a copy of the task's `job:` block (`{}` when it has none), what a lane's `prepare()` reads
to build its spec: `job: {adapter: render, scene: ...}` in the task contract. `task.job` is a typed `Job` model
(2.9.0); its framework-known keys are `adapter`, `template` (a plan's own writer: a reference, never a
command), `params`, `argv` (the owner's own writer only), `fn`, `timeout_s`, `idle_timeout_s`, `retry_on`,
`stdin_file`, `model`, `effort`, `prompt`, `result_kind` and `review_round` (a release-review task's own round
number, read to choose the first-round or later-round framing of its dispatch brief) — an adapter's own keys beyond these are declared
through `registry.job_schema()` above, not here. `job_spec()` still returns a copy of exactly the keys the stored
block carries, never a typed field's own default the block never named. The task `prepare()` receives also has
`id`, the attempt's run folder name; plugins read nothing else from it.

### `CapacityDeferred`

`CapacityDeferred(reset_epoch, message)`, a `RuntimeError`: raised from `submit()` when nothing was launched because
capacity is out for now. The loop keeps the job prepared, records `message` and `reset_epoch` (epoch seconds, the
earliest time it is tried again) and counts no attempt, however often it happens.

## Agent lanes

### `agent_lane`

`agent_lane(layout, name) -> AgentLane`: a read-only handle on the registered agent lane `name` (a lane that runs an
agent CLI), for a plugin that has to launch the agent itself in a way one job step cannot express, such as a
JSON-RPC session with the CLI or an exec that passes images. The plugin passes the lane's name; the framework's
code names none. Raises `PluginError` for a name that is no lane, or a lane that runs no agent.

### `AgentLane`

| Member | Meaning |
|---|---|
| `name` | the lane's name |
| `executable` | the agent's executable as the lane resolves it (routing.yaml's `executable` for the lane's engine, else the one on `PATH` or the vendor's default install location) |
| `model` | the model routing.yaml configures for the lane's engine (`<engine>: {model: ...}`), or `None` |
| `environment() -> dict` | a fresh copy of the environment the lane gives its own agents: the loop's environment with every API key, token and nesting marker removed (`process.scrub_env()`: the variables whose names end in a `config/policy.yaml` `secrets.env_key_suffixes` entry, and the variables that would make the agent a nested session). Pass it as the child's whole environment, so the agent runs on its subscription login and never on a key. Changing the copy changes nothing else |

The handle is read-only: setting an attribute raises `AttributeError`. A launch through it is the plugin's own
process, outside the loop's job records, capacity gate and timeouts; use a job lane (`Adapter`) for work the loop
should schedule and recover.

## Resource leases

A resource two projects' own supervisor loops might otherwise grab at once (two GPUs, one machine, each project
running its own loop) is shared through a lease, not a second lock grown in a package: one project at a time holds
it, re-entrantly across that project's own processes.

### `resource_lease`

`resource_lease(layout, name) -> ResourceLease`: the project's handle on `resources.<name>.lease` in
`config/routing.yaml`. Reads the configuration fresh each call; the returned handle acts for this process.

### `ResourceLease`

What `resource_lease` returns. Held per *project* (an opaque id derived from the project root, never a name the
framework writes; the `label` a project configures is that project's own value), not per process: `acquire` adds
this process's own entry when the resource is free or already this project's, so a job the loop launches and that
job's own long-lived server can hold the same lease re-entrantly, and one releasing never drops the other's hold.
An entry whose process has died, or whose `renew()` is older than `stale_after_s`, is pruned rather than honoured,
so a crash never wedges the lease. Absent `resources.<name>.lease` configuration, every method below is a no-op
that already has the resource — the behaviour of every project that configures nothing.

| Member | Meaning |
|---|---|
| `acquire(wait_s=None) -> bool` | True once this process holds an entry. Polls every 50 ms up to `wait_s` (the configuration's own `wait_s` by default; `0` tries once) before reporting unavailable: held by another project, or free but inside another project's hand-over window (see below) |
| `renew() -> bool` | refresh this process's own entry so it does not go stale while the work it covers continues; `True` when an entry was actually found and refreshed, `False` when this process holds none right now (never acquired, already released, or a restarted process that re-adopted an entry it did not itself write) — a caller that gets `False` and still needs the resource re-takes it with `acquire()` |
| `release() -> None` | drop this process's own entry; harmless when it holds none |
| `release_requested() -> bool` | True when another project is waiting: the holder's own long-lived code checks this to let go early rather than wait out its idle timeout |

**The hand-over window.** A project that cannot take a held lease records its own id as `release_requested_by`
(`acquire` does this automatically) so the holder's `release_requested()` sees it. Once the lease is free, the
*previous* holder's own next `acquire()` still yields to a fresh, unanswered request from another project — and
that request stays fresh for as long as the waiter keeps asking, since every refused `acquire()` renews it, not
just its first. A waiter still asking on every pass holds the previous holder back with no bound of its own, so
a chain of short jobs from one project cannot starve a quiet one that is still there asking; only once the
waiter has stopped asking — its loop gone, its task cancelled — does the request expire, `hand_over_timeout_s`
after its last ask, and the next `acquire()`, the original requester's own or another project's, clears it.

**Configuration**, under `resources.<name>.lease` in `config/routing.yaml`: `path` (required; a file outside
every repository, so the lease is visible to every project on the machine), `label` (this project's own name for
the lease file; defaults to `name`), `stale_after_s` (default 120), `wait_s` (default 60), `hand_over_timeout_s`
(default 900).

## Inbox items

A plugin that claims an inbox kind with `registry.inbox_kind(kind, ...)` owns the items of that kind: it creates
them through its jobs, and only it changes or closes them (a kind claimed with `answerable=False` cannot be closed
from the inbox form or the `inbox.answer` command). Every operation below acts for the calling plugin (the
configured plugin whose code is running, see `config()`), raises `PluginError` when the caller is not an
plugin's code, and raises `InboxError` when the item is missing or of a kind the caller did not claim. Items are
plain mappings as stored (`state/inbox/<id>.yaml`): `id`, `kind`, `status` (`open`, `answered`, ...), `subject`,
`summary`, the plugin's own fields, and `answer` once closed.

### `owned_items`

`owned_items(layout, kind=None) -> list[dict]`: the items of every kind the caller claimed, or of `kind` (which it
must have claimed), as read now, by id.

### `owned_item`

`owned_item(layout, item_id) -> dict`: one item, as read now.

### `open_owned_item`

`open_owned_item(layout, kind, dedup_key, *, subject, summary, for_role="owner", detail=None,
allowed_responses=None, free_text=True, extra=None) -> dict | None`: idempotently raise one item of a kind the
caller claimed. The first call for a given `dedup_key` creates the item (`extra["dedup_key"]`, alongside whatever
else `extra` carries); every later call with the same key - whether that item is still open or has already been
answered - returns it unchanged, so a plugin whose condition keeps holding reports it once per occurrence rather
than flooding the inbox. The dedup check and the write happen together under the inbox's own lock, so two
concurrent callers with the same key never both create one.

Raises InboxError when `kind` is not the caller's - its only error, but not its only way of not writing an item:
when `for_role`'s inbox is already at its per-role cap, this returns `None` instead (writing nothing) rather than
raising InboxFull, so a plugin reporting a condition that keeps holding is never crashed by someone else's
backlog. Call again later; the same `dedup_key` still applies once the owner has made room.

### `update_owned_item`

`update_owned_item(layout, item_id, fn) -> dict`: read-modify-write under the inbox lock (`state/.inbox.lock`, the
lock every inbox write takes), so concurrent updates of one item, from the loop, the Control Center and the CLI in
other processes, all land. `fn(doc)` receives the item as read under the lock, changes it in place or returns a new
mapping, and may raise to abort without writing anything. It may not change `id`, `kind`, `status`, `answer` or
`answered_at` (`InboxError`, nothing written): an update cannot turn an item into another kind or close it. Returns
the item as written. `fn` must not call another inbox operation (the lock is held).

### `close_owned_item`

`close_owned_item(layout, item_id, response, note="", by="owner", command_id=None) -> dict`: answer (close) the item,
the one path that closes an item of a kind claimed with `answerable=False`. `response` is the answer word or text,
checked against the item's `allowed_responses` unless the item allows free text. Idempotent by `command_id`: a
replay with the same id returns the item unchanged and logs nothing; closing an already closed item with another or
no id raises `InboxError`. Logged as `inbox_answer`.

### `InboxError`

A `ValueError`: an inbox item that does not exist, is not the caller's, or cannot take the change asked of it.

## Commands and the log

### `submit_command`

`submit_command(layout, kind, payload, actor="owner-ui", command_id=None, job_id=None) -> dict`: submit an owner
command, the way every Control Center action changes state: applied now when no loop holds the state lock,
otherwise queued for the loop, which applies it within one iteration. Returns the applied record (`{"id", "ok",
"result"}` or `{"id", "ok": False, "error"}`) or `{"id", "queued": True}`. The handler (registered with
`registry.command`) gets `payload` plus `_id`, the command id, and must be idempotent by it.

`command_id` makes a resubmission harmless, a form posted twice say: a command whose id was already submitted is not
applied again, and the answer is that command's record (or `queued`) with `"replayed": True`, whatever the second
`kind` and `payload` were. An id is letters, digits, `_`, `.` and `-`, at most 80 characters, not starting with `.`
or `-` (`ValueError` otherwise). Without `command_id` every call is a new command.

`job_id` names the job this call is part of (default `None`: the command stays interactive, as before 2.8.0) --
pass the id a lane's own `prepare()` was given, from a `python_job` function or a plugin-provided CLI a job runs,
so its failure reaches an owner issue and the job's own result waits on it, exactly as every framework CLI verb
already does. Never inferred from the calling process's own environment, since a job's
`SUPERVISOR_ATTEMPT` can leak into unrelated work the same process starts: name it explicitly.

### `log_event`

`log_event(layout, event, actor=None, **fields) -> None`: one line in `state/log.jsonl` through the framework's single
log path: `{"ts", "event", "actor", ...fields}`, with credentials redacted from every field. The actor is the calling
plugin's name, or `<plugin>:<actor>` when `actor` is given (`ballots:owner-ui`), so every line says which
plugin wrote it. Raises `PluginError` when the caller is not a plugin's code.

## Policy

### `policy`

A module: a plugin's own policy floor in `config/policy.yaml`, and the framework's policy diagnostics. Everything
it returns is a copy.

| Member | Meaning |
|---|---|
| `merge_floor(floor, configured) -> (dict, list[str])` | the framework's merge rule for a plugin's floor: section by section, a scalar from `configured` wins, a list is unioned with the floor's, and an entry whose kind differs from the floor entry it would replace (a string for a flag, `null` for a list) is dropped and reported as text. Neither input is changed |
| `load(layout) -> dict` | the effective `config/policy.yaml`: the framework's floor merged with the file, sections the framework has no floor for (a plugin's) as written |
| `section(layout, name) -> dict` | one section of `load()`, `{}` when absent or not a mapping |
| `config_problems(layout) -> list[str]` | the entries the framework rejected; each is a value the owner wrote that is not in effect |
| `secret_scan_problems(layout) -> list[str]` | why the credential store could not be screened completely; non-empty means every packet is refused |
| `PolicyViolation` | raised by a packet screen (`registry.packet_screen`) to refuse a brief; the loop refuses the job. `scope` says whose failure it is: `"task"` — the default, and what a screen refusing a packet's own text gets — fails that one task (BLOCKED, routed to the owner) and the loop keeps serving every other one; `"machine"`, for a condition that refuses every packet on the machine, stops the loop instead. The message reaches the log, a task note and the owner's inbox, so it names what kind of value was found, never the value |

## Control Center pages

### `ui`

A module, loaded on first use (it needs the framework's `ui` extra, FastAPI): what a plugin page registered with
`registry.ui_router` uses so it looks, authenticates and writes like the framework's own pages.

| Member | Meaning |
|---|---|
| `require_auth` | the page dependency: `layout: Layout = Depends(ui.require_auth)`; refuses a request from another host or origin and returns the project's `Layout` |
| `require_csrf(request, token)` | call first in every POST handler with the form's `csrf_token` field; a missing or wrong token is HTTP 403 |
| `render(request, template, context)` | a template response with the framework's context (`csrf_token`, `project_name`); a template `{% extends "base.html" %}` for the framework's chrome (registered with `registry.template_dir`) |
| `act(request, layout, kind, payload, redirect_to)` | submit an owner command as the Control Center does (actor `owner-ui`) and answer with the framework's banner: a fragment for an HTMX request, else a redirect to `redirect_to` with a flash |
| `flash(level, message) -> str` | the value of a `?flash=` query parameter for a redirect of your own (`applied`, `pending`, `error`) |
| `thumbnail(layout, path, size=(256, 256)) -> str \| None` | the key of a cached thumbnail of an image inside the project, served at `/thumb/<key>`; `None` for anything else |
| `is_image(path) -> bool` | whether the Control Center shows `path` as an image |

## Doctor checks

### `Check`

A dataclass `Check(name: str, ok: bool, detail: str, warn: bool = False)`: what a function registered with
`registry.doctor_check(fn)` returns, `fn(layout) -> Check`. `supervisor doctor` and the Control Center show it:
`ok=False` is a FAIL (doctor exits 1); `ok=True, warn=True` is a WARN, something to look at that fails nothing.

## The GPU probe

### `gpu`

The framework's NVIDIA memory probe (a module). `gpu.free_mb(index=None)`, `gpu.used_mb(index=None)`,
`gpu.total_mb(index=None) -> int | None` ask `nvidia-smi` for a GPU's memory in MiB; `gpu.available(index=None)
-> bool` is whether it answers at all. With no index, each asks for the first GPU, exactly as before. With an
integer index, each asks for that card by itself (`nvidia-smi -i <index> ...`) and reads its row. They never
raise: a missing driver, a timeout (10 s), an error exit, unreadable output, or an index that names no card is
`None` (`False`) — an unknown read, not another card and not a crash. Nothing here decides policy or validates a
device name; see `gpu_device` below for that.

### `gpu_device`

`gpu_device(policy, device) -> dict | None`: the card a plugin's own `device` setting names, resolved against
the shared GPU resource policy (`resources(layout)["gpu"]`) rather than probed. This is configuration, read
through `resources()`, not a probe.

`device` is `None` (every project that sets nothing: returns `None`, with no inspection of `policy` at all), a
bare non-negative integer (the index itself, returned as `{"name": None, "index": <int>, "vram_floor_mb":
None}` — never reverse-looked-up against `devices`), or a key of `policy["devices"]` (returned as
`{"name": <key>, "index": <its index>, "vram_floor_mb": <its own floor, or None when it declares none>}`).

Raises `PluginError` when `policy["devices"]` itself is not a mapping, when `device` names an entry it does not
hold, when that entry is not a mapping, when its `index` is missing, not an integer or negative, when its
declared `usable_vram_floor_mb` is not an integer, or when `device` itself is a bool or a negative integer: a
misconfigured device is a named refusal, never a silent fall back to the first card.

## Time

### `now_iso`

`now_iso() -> str`: the current UTC time as ISO 8601 to the second (`2026-10-27T09:30:00+00:00`), the format of
every timestamp the framework writes.

## The reference plugin

`examples/reference_plugin/reference/` is a working plugin that uses every registry hook and every operation
above, through `supervisor.plugin` only: a subprocess lane that defers when its config says so, a python job, a doctor
check that reports an agent lane, an Overview panel, a packet screen, a projection, a CLI group, two owner commands
over an inbox kind it owns, and a page with its templates and static files. Copy the folder to a project's
`plugins/reference/` and list `reference` in `project.yaml` to try it. `tests/test_hook_contracts.py` loads it
through the real loader and checks each hook's contract; a hook added to `Registry` without a check there fails.

## Testing plugins: `supervisor.testing` (unstable)

A plugin's behaviour tests may import `supervisor.testing`, the one other part of `supervisor` a plugin may
use. It is **explicitly unstable**: it can change in any release, minor ones included, G2 does not record it, and
nothing in it is promised. It is promoted from the framework's own test fixtures, which use it too.

| Helper | What it does |
|---|---|
| `project(root, *, name=None, plugins=None, modules=None, files=None, routing=None, policy=None) -> Layout` | a temporary project: state folders, phase 0 open, no owner tasks; `modules` writes `plugins/<name>.py` and lists them; `files`, `routing`, `policy` write files and config; forgets loaded plugins |
| `add_plugins(layout, modules, entries=None, files=None) -> Layout` | add plugin modules to a project and list them in `project.yaml`, keeping its other keys |
| `make_task(layout, tid, ..., **fields) -> dict` | a minimal valid task (cost category `deterministic`); any task field as a keyword (`job=`, `artifacts=`) |
| `FakeLane(name, *, status="COMPLETE", artifacts=(), notes="", error=None, defer=0, defer_until=0.0, gpu=False)` | an in-process lane that writes `artifacts` and finishes with `status`, or defers the first `defer` submits; `submitted` and `deferred` record what it did |
| `lane(adapter)` | a context manager registering a lane for the block |
| `drive(layout, iterations=10, until=None)` | run the loop without sleeping until `until()` holds |
| `ui_client(layout, csrf=CSRF)` | a Control Center test client with the CSRF cookie set (imported on use; needs the `ui` and `dev` extras) |
| `import_side_effects(layout, name)` | what importing a plugin module registers by itself, measured in a fresh interpreter |
| `reset()` | forget loaded plugins and what they registered |
| `load(layout)` | set the project's plugins up as the loop does; returns the loader's registry (`.loaded`, `.errors`) |
| `registered_lane(name) -> Adapter` | the lane registered under `name`, the object the loop calls (KeyError when none) |
| `task(layout, tid)` | the task as stored, the object a lane's `prepare()` is handed (`.status`, `.job`) |
| `job(layout, attempt_id) -> dict \| None` | one job record (`phase`, `result`, `spec`, `handle`), under either id shape; `None` on a miss instead of raising |
| `jobs(layout, task_id=None) -> list[dict]` | a task's records, oldest first by `(attempt, kind, seq)` with the id suffix as the fallback, or every record in that order when `task_id` is omitted |
| `running_job(layout, task_id, adapter, spec, handle, *, attempt_id=None, gpu=False, kind=None, attempt=None, seq=None, **fields) -> dict` | plant an open job record as the loop leaves one after `submit()` (RUNNING, the task IN_PROGRESS); `gpu=True` holds the resource slot; `kind`, `attempt` and `seq` are the attempt-identity fields, omitted (not written as null) by default |
| `settle(layout)` | one settle pass without dispatching: each open job record collected or adopted through its lane |
| `plan(layout) -> list[tuple[str, str]]` | what the loop would dispatch now, as (task id, lane), after the gate's checks |
| `inbox_item(layout, item_id) -> dict` | an inbox item as stored, any kind (InboxError when none) |
| `make_inbox_item(layout, *, kind="question", subject=..., summary=..., allowed_responses=None, for_role="owner", **fields) -> dict` | an open inbox item with extra fields (`items=[...]`) written on it |
| `answer(layout, item_id, response, note="", by="owner") -> dict` | the owner's generic answer (the inbox page's path); a kind claimed with `answerable=False` refuses it |
| `loop_lock(layout)` | a context manager holding the state lock as a running loop does, so owner commands queue |

Nothing in it launches a model client or reaches the network.
