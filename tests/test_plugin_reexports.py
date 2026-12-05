"""supervisor.plugin, the names re-exported as they are: each is the framework's own object, and the
behaviour the dependency map says must survive holds when a plugin reaches it through supervisor.plugin: paths
resolved from the project root, atomic replace (also while a reader holds the file on Windows), `contained`
refusing a path outside the root, the GPU probe never raising, and a CapacityDeferred costing no attempt."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import threading
import time

import pytest

from supervisor import plugin, jobs, tasks
from supervisor.adapters.base import REGISTRY
from supervisor.loop import Supervisor
from supervisor.models.task import TaskStatus
from tests.conftest import make_task


def test_the_reexported_names_are_the_framework_objects():
    from supervisor import gpu, paths, store
    from supervisor._vendor import contract
    from supervisor.adapters import base, process
    assert plugin.job_spec is process.job_spec
    from supervisor.doctor import Check
    assert plugin.Layout is paths.Layout and plugin.now_iso is store.now_iso and plugin.gpu is gpu and plugin.Check is Check
    assert (plugin.atomic_json, plugin.read_json, plugin.atomic_write_text, plugin.contained, plugin.CapacityDeferred) == (
        contract.atomic_json, contract.read_json, contract.atomic_write_text, contract.contained,
        contract.CapacityDeferred)
    assert (plugin.Adapter, plugin.Result, plugin.ProcessAdapter) == (base.Adapter, base.Result, process.ProcessAdapter)
    reexported = {"Adapter", "CapacityDeferred", "Check", "Layout", "ProcessAdapter", "Result", "job_spec",
                  "atomic_json", "atomic_write_text", "contained", "gpu", "now_iso", "read_json"}
    assert reexported <= set(plugin.__all__)
    own = {"Registry", "PluginError", "InboxError", "config", "resources", "gpu_device", "AgentLane",
           "agent_lane", "ResourceLease", "resource_lease", "owned_items", "owned_item", "open_owned_item",
           "update_owned_item", "close_owned_item", "submit_command", "log_event", "policy", "ui"}
    assert set(plugin.__all__) - reexported == own                     # supervisor.plugin's own operations


def test_g2_api_contract_check_is_ok_for_this_worktree():
    """G2 bare (`python -m supervisor.api_contract check`) depends on whatever `supervisor` the ambient `python`
    happens to resolve first, which on this machine is not always this worktree - the same hazard applies to
    the package's own conformance test. Running the same check in-process,
    inside this test's own pytest session, resolves `supervisor` the way every test in this file already does -
    from the worktree - so this is the worktree's own contract, not whatever the ambient install's happens to be."""
    from supervisor import api_contract
    assert api_contract.run("check", echo=lambda *a, **k: None) == 0


def test_layout_resolves_every_path_from_the_project_root(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "proj").mkdir()
    lay = plugin.Layout("proj")                                   # a relative base is resolved, never kept relative
    assert lay.root == (tmp_path / "proj").resolve()
    assert (lay.state, lay.runs, lay.config, lay.tasks, lay.runtime) == (
        lay.root / "state", lay.root / "runs", lay.root / "config", lay.root / "state" / "tasks",
        lay.root / "state" / "runtime")


def test_an_atomic_write_replaces_the_whole_file_and_leaves_no_temporary(tmp_path):
    target = tmp_path / "out.txt"
    target.write_bytes(b"old\n")
    plugin.atomic_write_text(target, "new\nlines\n", newline="\r\n")
    assert target.read_bytes() == b"new\r\nlines\r\n"
    plugin.atomic_json(tmp_path / "data.json", {"a": [1, 2]})
    assert plugin.read_json(tmp_path / "data.json") == {"a": [1, 2]}
    (tmp_path / "bom.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"b": 1}).encode())
    assert plugin.read_json(tmp_path / "bom.json") == {"b": 1}   # a BOM from a Windows editor still reads
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bom.json", "data.json", "out.txt"]


def test_an_atomic_write_waits_out_a_reader_holding_the_file(tmp_path):
    """On Windows a replace is refused while another handle has the file open; the write retries briefly instead of
    failing (on POSIX the replace simply succeeds)."""
    target = tmp_path / "status.json"
    plugin.atomic_json(target, {"v": 1})
    reader = open(target, encoding="utf-8")                  # noqa: SIM115 - held open across the write, closed by the timer
    release = threading.Timer(0.4, reader.close)
    release.start()
    try:
        started = time.monotonic()
        plugin.atomic_json(target, {"v": 2})
    finally:
        release.join()
        reader.close()
    assert plugin.read_json(target) == {"v": 2}
    assert time.monotonic() - started < 10


def test_a_failed_atomic_write_leaves_the_old_file_whole(tmp_path, monkeypatch):
    from supervisor._vendor import contract
    target = tmp_path / "keep.txt"
    target.write_bytes(b"old content\n")

    def refuse(*_a, **_k):
        raise OSError("disk went away")
    monkeypatch.setattr(contract.os, "replace", refuse)
    with pytest.raises(OSError, match="disk went away"):
        plugin.atomic_write_text(target, "new content\n")
    monkeypatch.undo()
    assert target.read_bytes() == b"old content\n"
    assert [p.name for p in tmp_path.iterdir()] == ["keep.txt"]   # the temporary copy is gone too


def test_contained_refuses_a_path_outside_the_root(tmp_path):
    root = tmp_path / "proj"
    (root / "docs").mkdir(parents=True)
    (tmp_path / "proj2").mkdir()
    assert plugin.contained(root / "docs" / "a.md", [root])
    assert plugin.contained("docs/a.md", ["."], root=root)          # relative paths resolve against `root`
    assert not plugin.contained(root / ".." / "proj2" / "a.md", [root])
    assert not plugin.contained(tmp_path / "proj2" / "a.md", [root])   # a shared name prefix is not containment
    assert not plugin.contained("../outside.md", ["."], root=root)


@pytest.mark.parametrize("behaviour", ["missing", "timeout", "error_exit", "garbage"])
def test_the_gpu_probe_never_raises(monkeypatch, behaviour):
    def run(*_a, **_k):
        if behaviour == "missing":
            raise FileNotFoundError("nvidia-smi")
        if behaviour == "timeout":
            raise subprocess.TimeoutExpired("nvidia-smi", 10)
        return subprocess.CompletedProcess([], 1 if behaviour == "error_exit" else 0,
                                           stdout="N/A\n" if behaviour == "garbage" else "", stderr="")
    monkeypatch.setattr(plugin.gpu.subprocess, "run", run)
    assert (plugin.gpu.free_mb(), plugin.gpu.used_mb(), plugin.gpu.total_mb()) == (None, None, None)
    assert plugin.gpu.available() is False


def test_the_gpu_probes_argv_is_byte_identical_to_todays_with_no_index(monkeypatch):
    captured = []

    def run(argv, **_k):
        captured.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="100\n", stderr="")
    monkeypatch.setattr(plugin.gpu.subprocess, "run", run)
    plugin.gpu.free_mb()
    plugin.gpu.used_mb()
    plugin.gpu.total_mb()
    plugin.gpu.available()
    assert captured == [
        ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
        ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
    ]


def test_the_gpu_probe_inserts_the_index_right_after_the_executable(monkeypatch):
    captured = []

    def run(argv, **_k):
        captured.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="100\n", stderr="")
    monkeypatch.setattr(plugin.gpu.subprocess, "run", run)
    plugin.gpu.free_mb(3)
    plugin.gpu.used_mb(3)
    plugin.gpu.total_mb(3)
    plugin.gpu.available(3)
    assert captured == [
        ["nvidia-smi", "-i", "3", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
        ["nvidia-smi", "-i", "3", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        ["nvidia-smi", "-i", "3", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
        ["nvidia-smi", "-i", "3", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
    ]


def test_the_gpu_probe_with_an_index_parses_that_cards_own_row(monkeypatch):
    values = {"0": "100", "1": "200"}

    def run(argv, **_k):
        idx = argv[argv.index("-i") + 1]
        return subprocess.CompletedProcess(argv, 0, stdout=f"{values[idx]}\n", stderr="")
    monkeypatch.setattr(plugin.gpu.subprocess, "run", run)
    assert plugin.gpu.free_mb(0) == 100
    assert plugin.gpu.free_mb(1) == 200


@pytest.mark.parametrize("behaviour", ["error_exit", "garbage"])
def test_an_index_naming_no_card_reads_as_unknown_not_a_crash_or_another_card(monkeypatch, behaviour):
    def run(argv, **_k):
        return subprocess.CompletedProcess(argv, 1 if behaviour == "error_exit" else 0,
                                           stdout="N/A\n" if behaviour == "garbage" else "", stderr="")
    monkeypatch.setattr(plugin.gpu.subprocess, "run", run)
    assert (plugin.gpu.free_mb(9), plugin.gpu.used_mb(9), plugin.gpu.total_mb(9)) == (None, None, None)
    assert plugin.gpu.available(9) is False


def test_available_with_an_index_is_true_only_when_that_card_answers(monkeypatch):
    def run(argv, **_k):
        if "-i" in argv and argv[argv.index("-i") + 1] == "1":
            return subprocess.CompletedProcess(argv, 0, stdout="500\n", stderr="")
        return subprocess.CompletedProcess(argv, 6, stdout="", stderr="No devices were found\n")
    monkeypatch.setattr(plugin.gpu.subprocess, "run", run)
    assert plugin.gpu.available(1) is True
    assert plugin.gpu.available(2) is False


def test_now_iso_is_utc_with_microsecond_resolution():
    text = plugin.now_iso()
    fraction = text[text.index(".") + 1:text.index("+")]
    assert len(fraction) == 6 and fraction.isdigit()        # six-digit fractional part, not just present
    stamp = dt.datetime.fromisoformat(text)
    assert stamp.utcoffset() == dt.timedelta(0)


class DeferringLane(plugin.Adapter):
    """A lane written against supervisor.plugin only, whose submit() is always out of capacity."""
    name = "ext_deferring_lane"
    submits = 0

    def prepare(self, layout, task, attempt_id):
        run_dir = layout.runs / task.id / attempt_id
        run_dir.mkdir(parents=True, exist_ok=True)
        return {"adapter": self.name, "task_id": task.id, "attempt_id": attempt_id, "run_dir": str(run_dir)}

    def submit(self, spec):
        type(self).submits += 1
        raise plugin.CapacityDeferred(0.0, "out of capacity until the window resets")

    def alive(self, handle):
        return False

    def collect(self, spec, handle):
        return plugin.Result(status="COMPLETE")


def test_a_capacity_deferral_costs_no_attempt(layout, monkeypatch):
    monkeypatch.setitem(REGISTRY, DeferringLane.name, DeferringLane())
    make_task(layout, "X")
    tasks._update(layout, "X", lambda d: d.update(job={"adapter": DeferringLane.name}))
    sup = Supervisor(layout, sleep_s=0)
    for _ in range(5):                       # a counted attempt would fail the job after two launches
        sup.once()
    assert DeferringLane.submits >= 3
    recs = jobs.for_task(layout, "X")
    assert [r["attempt_id"] for r in recs] == ["X.a1.s1"]
    assert recs[0]["phase"] == "PREPARED" and int(recs[0].get("launch_attempts", 0)) == 0
    assert "out of capacity" in recs[0]["deferred_reason"]
    assert tasks.load(layout, "X").status not in (TaskStatus.FAILED, TaskStatus.BLOCKED)


def test_job_spec_is_a_copy_of_the_tasks_job_block(layout):
    """What a lane's prepare() reads from the task it is given: the task's `job:` block, {} without one."""
    make_task(layout, "J")
    tasks._update(layout, "J", lambda d: d.update(job={"adapter": "x", "scene": {"frames": 3}}))
    task = tasks.load(layout, "J")
    spec = plugin.job_spec(task)
    assert spec == {"adapter": "x", "scene": {"frames": 3}}
    spec["adapter"] = "changed"
    assert plugin.job_spec(task)["adapter"] == "x"
    make_task(layout, "K")
    assert plugin.job_spec(tasks.load(layout, "K")) == {}
