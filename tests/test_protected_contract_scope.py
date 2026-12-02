"""A contract's `owned_paths` and `artifacts` may not reach a path the project never meant to hand a model lane:
anywhere under the secrets folder or the version-control folder is refused outright, at creation and at seed
import; anywhere under the store is refused unless it is one of the two shapes the store itself tolerates (a
decision record, or a seed file sitting directly at the store root). Declaring the configuration folder, the run
folder, the whole root (`.`) or a bare wildcard (`*`) is legitimate and stays legal, but is warned once so a
human reads the import before it lands -- in both the creation path's own warnings and the store-wide reader."""
from __future__ import annotations

import pytest
import yaml

from supervisor import store, tasks, testing

ROUTING = {"roles": {"engineer": {"adapter": "python"}},
           "verification": {"allowed_test_commands": ["python -m pytest"]}}


def contract(tid: str, **fields) -> dict:
    doc = {"id": tid, "phase": 0, "title": tid, "objective": "o", "owner_role": "engineer", "depends_on": [],
           "actions": ["a"], "artifacts": [f"{tid}.txt"], "tests": ["t"], "checks": [], "owned_paths": ["x"],
           "reviewer": [], "acceptance": "a", "escalation": "e", "human_approval": "none",
           "cost_category": "deterministic", "job": {"adapter": "python", "fn": "noop"}}
    doc.update(fields)
    return doc


def project(tmp_path, *seed):
    lay = testing.project(tmp_path, routing=ROUTING)
    if seed:
        (lay.state / "tasks_seed.yaml").write_text(yaml.safe_dump({"tasks": list(seed)}, sort_keys=False),
                                                    encoding="utf-8")
    return lay


def seed_warnings(lay) -> list[str]:
    return tasks.import_seed(lay, lay.state / "tasks_seed.yaml", dry_run=True, actor="owner").get("warnings", [])


# ------------------------------------------------------------------ the secrets folder: refused outright

@pytest.mark.parametrize("bad", ["secrets/key.txt", "secrets/sub/key.txt"])
def test_create_refuses_a_path_under_secrets(tmp_path, bad):
    lay = project(tmp_path)
    with pytest.raises(tasks.TaskError) as exc:
        tasks.create(lay, contract("T1", owned_paths=[bad]), actor="owner")
    assert "T1" in str(exc.value) and "secrets" in str(exc.value) and bad in str(exc.value)


@pytest.mark.parametrize("bad", ["secrets/key.txt", "secrets/sub/key.txt"])
def test_seed_import_refuses_a_path_under_secrets(tmp_path, bad):
    lay = project(tmp_path, contract("T1", artifacts=[bad]))
    with pytest.raises(tasks.TaskError) as exc:
        tasks.import_seed(lay, lay.state / "tasks_seed.yaml", actor="owner")
    assert "T1" in str(exc.value) and "secrets" in str(exc.value) and bad in str(exc.value)


# ------------------------------------------------------------------ the version-control folder: refused outright

@pytest.mark.parametrize("bad", [".git/config", ".git/hooks/pre-commit"])
def test_create_refuses_a_path_under_version_control(tmp_path, bad):
    lay = project(tmp_path)
    with pytest.raises(tasks.TaskError) as exc:
        tasks.create(lay, contract("T1", owned_paths=[bad]), actor="owner")
    assert "T1" in str(exc.value) and "version-control" in str(exc.value) and bad in str(exc.value)


@pytest.mark.parametrize("bad", [".git/config", ".git/hooks/pre-commit"])
def test_seed_import_refuses_a_path_under_version_control(tmp_path, bad):
    lay = project(tmp_path, contract("T1", owned_paths=[bad]))
    with pytest.raises(tasks.TaskError) as exc:
        tasks.import_seed(lay, lay.state / "tasks_seed.yaml", actor="owner")
    assert "T1" in str(exc.value) and "version-control" in str(exc.value) and bad in str(exc.value)


# ------------------------------------------------------------------ the store: refused outside its one shape

STORE_BAD = ["state/commands/x.json", "state/gates.yaml", "state/plans/p.json", "state/inbox/i.json",
            "state/tasks/T9.yaml"]


@pytest.mark.parametrize("bad", STORE_BAD)
def test_create_refuses_a_store_path_outside_the_one_shape(tmp_path, bad):
    lay = project(tmp_path)
    with pytest.raises(tasks.TaskError) as exc:
        tasks.create(lay, contract("T1", owned_paths=[bad]), actor="owner")
    assert "T1" in str(exc.value) and "store" in str(exc.value) and bad in str(exc.value)


@pytest.mark.parametrize("bad", STORE_BAD)
def test_seed_import_refuses_a_store_path_outside_the_one_shape(tmp_path, bad):
    lay = project(tmp_path, contract("T1", owned_paths=[bad]))
    with pytest.raises(tasks.TaskError) as exc:
        tasks.import_seed(lay, lay.state / "tasks_seed.yaml", actor="owner")
    assert "T1" in str(exc.value) and "store" in str(exc.value) and bad in str(exc.value)


# ------------------------------------------------------------------ the store's two legitimate shapes import clean

ROOT_SEEDS = ["state/phase6_seed.yaml", "state/tasks_seed.yaml"]


@pytest.mark.parametrize("seed", ROOT_SEEDS)
def test_create_accepts_a_decision_record_and_a_root_seed_file(tmp_path, seed):
    lay = project(tmp_path)
    out = tasks.create(lay, contract("T1", owned_paths=["state/decisions/D-900-example.md", seed],
                                     artifacts=["state/decisions/D-900-example.md", seed]),
                       actor="owner")
    assert out["id"] == "T1"
    assert "warnings" not in out


@pytest.mark.parametrize("seed", ROOT_SEEDS)
def test_seed_import_accepts_a_decision_record_and_a_root_seed_file(tmp_path, seed):
    lay = project(tmp_path, contract("T1", owned_paths=["state/decisions/D-900-example.md", seed],
                                     artifacts=["state/decisions/D-900-example.md", seed]))
    out = tasks.import_seed(lay, lay.state / "tasks_seed.yaml", actor="owner")
    assert out["created"] == ["T1"]
    assert "warnings" not in out


# ------------------------------------------------------------------ the configuration folder, the run folder, the
# whole root and a bare wildcard: warned exactly once, both at creation and in the store-wide reader

WARNED = ["config/routing.yaml", "runs/T1.a1.s1/out.txt", ".", "*"]


@pytest.mark.parametrize("entry", WARNED)
def test_create_warns_exactly_once_naming_the_file(tmp_path, entry):
    lay = project(tmp_path)
    out = tasks.create(lay, contract("T1", owned_paths=[entry]), actor="owner")
    found = out.get("warnings", [])
    assert len(found) == 1, found
    assert "T1" in found[0] and repr(entry) in found[0], found


@pytest.mark.parametrize("entry", WARNED)
def test_the_store_wide_reader_shows_the_same_single_warning(tmp_path, entry):
    lay = project(tmp_path)
    tasks.create(lay, contract("T1", owned_paths=[entry]), actor="owner")
    found = tasks.contract_warnings(list(tasks.load_all(lay).values()), lay)
    assert len(found) == 1, found
    assert "T1" in found[0] and repr(entry) in found[0], found


# ------------------------------------------------------------------ an ordinary first segment that merely begins
# with one of the three refused names is a different folder and stays accepted

@pytest.mark.parametrize("ok", ["statements/x.md", "secretsauce/y.md"])
def test_create_accepts_a_first_segment_that_only_begins_with_a_refused_name(tmp_path, ok):
    lay = project(tmp_path)
    out = tasks.create(lay, contract("T1", owned_paths=[ok]), actor="owner")
    assert out["id"] == "T1"
    assert "warnings" not in out


# ------------------------------------------------------------------ lookalike spellings of the three refused
# folders that this platform (Windows, case-insensitive paths) reads as the same folder: a leading `./` and a
# differing case must be refused exactly as the plain spelling is, at both read points and on each of the three
# routes that write or read a contract's scope -- a direct create, a seed import, and the store-wide reader
# read directly over a row no writer would ever have let onto disk.

LOOKALIKES = [
    "./.git/config",
    "./secrets/key.txt",
    "./state/plans/p.yaml",
    ".GIT/config",
    "Secrets/key.txt",
    "State/plans/p.yaml",
]


def _write_raw(lay, tid: str, **fields) -> None:
    """Write a task straight to the store, bypassing `check_new`/`import_seed` entirely, so the store-wide
    reader route can be exercised against a row no writer would have accepted in the first place."""
    doc = contract(tid, **fields)
    doc.update({"status": "NOT_STARTED", "attempts": [], "result": None, "paths": [],
                "delivery": {}, "history": [], "forced": None, "held": None, "counters": {}})
    store.write_new(tasks.path_for(lay, tid), doc)


@pytest.mark.parametrize("bad", LOOKALIKES)
def test_a_lookalike_spelling_is_refused_in_owned_paths_on_every_route(tmp_path, bad):
    create_lay = project(tmp_path / "create")
    with pytest.raises(tasks.TaskError) as exc:
        tasks.create(create_lay, contract("T1", owned_paths=[bad]), actor="owner")
    assert "T1" in str(exc.value) and bad in str(exc.value)

    seed_lay = project(tmp_path / "seed", contract("T2", owned_paths=[bad]))
    with pytest.raises(tasks.TaskError) as exc2:
        tasks.import_seed(seed_lay, seed_lay.state / "tasks_seed.yaml", actor="owner")
    assert "T2" in str(exc2.value) and bad in str(exc2.value)

    reader_lay = project(tmp_path / "reader")
    _write_raw(reader_lay, "T3", owned_paths=[bad])
    found = tasks.protected_scope_problems(list(tasks.load_all(reader_lay).values()))
    assert any("T3" in e and bad in e for e in found), found


@pytest.mark.parametrize("bad", LOOKALIKES)
def test_a_lookalike_spelling_is_refused_in_artifacts_on_every_route(tmp_path, bad):
    create_lay = project(tmp_path / "create")
    with pytest.raises(tasks.TaskError) as exc:
        tasks.create(create_lay, contract("T1", artifacts=[bad]), actor="owner")
    assert "T1" in str(exc.value) and bad in str(exc.value)

    seed_lay = project(tmp_path / "seed", contract("T2", artifacts=[bad]))
    with pytest.raises(tasks.TaskError) as exc2:
        tasks.import_seed(seed_lay, seed_lay.state / "tasks_seed.yaml", actor="owner")
    assert "T2" in str(exc2.value) and bad in str(exc2.value)

    reader_lay = project(tmp_path / "reader")
    _write_raw(reader_lay, "T3", artifacts=[bad])
    found = tasks.protected_scope_problems(list(tasks.load_all(reader_lay).values()))
    assert any("T3" in e and bad in e for e in found), found


# ------------------------------------------------------------------ the trailing-separator decisions folder: named
# by the folder alone, with no record in it, is not "a decision record under state/decisions/" -- it is the
# folder itself, which is wider than the one shape the store allows a contract to declare, so it is refused;
# a contract naming an actual file under the folder is unaffected.

def test_the_bare_decisions_folder_with_a_trailing_separator_is_refused(tmp_path):
    lay = project(tmp_path)
    with pytest.raises(tasks.TaskError) as exc:
        tasks.create(lay, contract("T1", owned_paths=["state/decisions/"]), actor="owner")
    assert "T1" in str(exc.value) and "state/decisions/" in str(exc.value)


def test_the_decisions_folder_with_no_trailing_separator_is_refused(tmp_path):
    lay = project(tmp_path)
    with pytest.raises(tasks.TaskError) as exc:
        tasks.create(lay, contract("T1", owned_paths=["state/decisions"]), actor="owner")
    assert "T1" in str(exc.value) and "state/decisions" in str(exc.value)


def test_a_decision_record_file_under_the_decisions_folder_is_still_accepted(tmp_path):
    lay = project(tmp_path)
    out = tasks.create(lay, contract("T1", owned_paths=["state/decisions/D-900-example.md"]), actor="owner")
    assert out["id"] == "T1"
    assert "warnings" not in out
