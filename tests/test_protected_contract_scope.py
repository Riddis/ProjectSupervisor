"""A contract's `owned_paths` and `artifacts` may not reach a path the project never meant to hand a model lane:
anywhere under the secrets folder or the version-control folder is refused outright, at creation and at seed
import; anywhere under the store is refused unless it is one of the two shapes the store itself tolerates (a
decision record, or a seed file sitting directly at the store root). Declaring the configuration folder, the run
folder, the whole root (`.`) or a bare wildcard (`*`) is legitimate and stays legal, but is warned once so a
human reads the import before it lands -- in both the creation path's own warnings and the store-wide reader."""
from __future__ import annotations

import pytest
import yaml

from supervisor import tasks, testing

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

def test_create_accepts_a_decision_record_and_a_root_seed_file(tmp_path):
    lay = project(tmp_path)
    out = tasks.create(lay, contract("T1", owned_paths=["state/decisions/D-900-example.md", "state/a_seed.yaml"],
                                     artifacts=["state/decisions/D-900-example.md", "state/a_seed.yaml"]),
                       actor="owner")
    assert out["id"] == "T1"
    assert "warnings" not in out


def test_seed_import_accepts_a_decision_record_and_a_root_seed_file(tmp_path):
    lay = project(tmp_path, contract("T1", owned_paths=["state/decisions/D-900-example.md", "state/a_seed.yaml"],
                                     artifacts=["state/decisions/D-900-example.md", "state/a_seed.yaml"]))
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
