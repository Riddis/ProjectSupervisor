"""1.4.0: owner decisions reach the inbox and take effect, long inbox text is kept, contract fixes reach a live loop.

- A long message used to be cut at MAX_SUMMARY_CHARS with the background first, so an escalation lost its question
  and options; inbox.fit() keeps the head as the summary and the full text as `detail`.
- The owner route of a diagnosis wrote a `question` item whose REQUEUE was recorded and ignored, and a task BLOCKED
  "owner decision needed" reached no one; both are now `decision` items acted on by inbox.apply_decision.
- `task import --update-contracts` refused while a supervisor held the lock, so a corrected seed could never be
  applied by anyone working under the loop; it is now the `task.import` command.
- Artifact entries the contract floor can never satisfy (escaping paths, directories, `<id>`) are refused up front;
  prose- or placeholder-like spellings that are still legal file names are accepted with a warning (1.4.1)."""
import pytest
import yaml
from fastapi.testclient import TestClient

from supervisor import commands, diagnosis, inbox, render, tasks
from supervisor.locks import FileLock
from supervisor.loop import Supervisor
from supervisor.models.task import Task, TaskStatus
from supervisor.ui.app import create_app
from supervisor.ui.auth import CSRF_COOKIE
from tests.conftest import make_task

LONG = " ".join(f"word{n}" for n in range(400))          # ~3,000 characters


def test_fit_keeps_short_text_and_moves_long_text_to_detail():
    assert inbox.fit("short") == ("short", None)
    summary, detail = inbox.fit(LONG)
    assert len(summary) <= inbox.MAX_SUMMARY_CHARS and summary.endswith("…")
    assert detail == LONG
    assert not summary[:-1].endswith("word")              # cut on a word boundary, not mid-word


def test_create_stores_detail_and_both_views_show_it(layout):
    summary, detail = inbox.fit(LONG)
    item = inbox.create(layout, for_role="owner", subject="s", summary=summary, detail=detail)
    assert item["detail"] == LONG
    assert "word399" in render.render_inbox(layout).read_text(encoding="utf-8")
    client = TestClient(create_app(layout), base_url="http://127.0.0.1")
    client.cookies.set(CSRF_COOKIE, "c")
    page = client.get("/inbox").text
    assert "Show full message" in page and "word399" in page


def test_short_items_carry_no_detail(layout):
    item = inbox.create(layout, for_role="owner", subject="s", summary="short", detail="short")
    assert "detail" not in item


def failed_task(layout, tid="T"):
    make_task(layout, tid)
    tasks.set_status(layout, tid, "IN_PROGRESS")
    tasks.set_status(layout, tid, "FAILED", note="verification failed")


def notes(layout, tid="T"):
    return [n["note"] for n in yaml.safe_load((layout.tasks / f"{tid}.yaml").read_text(encoding="utf-8")).get("notes") or []]


def test_owner_route_leads_with_the_question_and_keeps_the_whole_diagnosis(layout):
    failed_task(layout)
    out = diagnosis.route_to_owner(layout, tasks.load(layout, "T"), {"diag_role": "manager"}, LONG,
                                   "Fix the artifact glob?", "needs the owner")
    item = inbox.load(layout, out["inbox"])
    assert item["kind"] == inbox.DECISION_KIND and item["resume"] == "task"
    assert item["summary"].startswith("Fix the artifact glob? REQUEUE =")
    assert "CANCEL" in item["summary"] and "DEFER" in item["summary"]
    assert "word399" in item["detail"]


def test_requeue_with_text_puts_a_failed_task_back_with_the_guidance(layout):
    failed_task(layout)
    out = diagnosis.route_to_owner(layout, tasks.load(layout, "T"), {}, "s", "q", "why")
    inbox.answer(layout, out["inbox"], "REQUEUE contract fixed, deliver the existing outputs")   # button + typed text
    assert tasks.load(layout, "T").status == TaskStatus.READY
    assert any("contract fixed" in n for n in notes(layout))
    assert inbox.load(layout, out["inbox"])["applied"]["resumed"] == "task"


def test_an_ordinary_agent_question_is_not_a_decision(layout):
    failed_task(layout)
    item = inbox.create(layout, for_role="owner", subject="q", summary="s", kind="question", from_="engineer",
                        task_id="T", allowed_responses=["REQUEUE", "CANCEL", "DEFER"])
    inbox.answer(layout, item["id"], "REQUEUE")
    assert tasks.load(layout, "T").status == TaskStatus.FAILED


def test_a_task_blocked_for_the_owner_reaches_the_inbox_once_and_requeue_resumes_it(layout):
    make_task(layout, "B")
    tasks.set_status(layout, "B", "IN_PROGRESS")
    tasks.set_status(layout, "B", "BLOCKED", note="B.a3: capacity handoff after 4 continuations — owner decision needed")
    sup = Supervisor(layout, sleep_s=0)
    sup.request_owner_decisions()
    sup.request_owner_decisions()
    items = [i for i in inbox.all_items(layout) if i.get("task_id") == "B"]
    assert len(items) == 1 and items[0]["kind"] == inbox.DECISION_KIND and items[0]["resume"] == "delivery"
    assert items[0]["summary"].startswith("REQUEUE = resume the work")
    inbox.answer(layout, items[0]["id"], "REQUEUE")
    assert tasks.load(layout, "B").status == TaskStatus.READY


def write_seed(layout, artifacts):
    doc = yaml.safe_load((layout.tasks / "T.yaml").read_text(encoding="utf-8"))
    seed = {k: v for k, v in doc.items() if k in tasks.CONTRACT_FIELDS or k in ("id", "status")}
    seed.update(artifacts=artifacts, owned_paths=["."])
    extra = dict(seed, id="NEW", status="NOT_STARTED")
    (layout.state / "tasks_seed.yaml").write_text(yaml.safe_dump({"tasks": [seed, extra]}), encoding="utf-8")


def test_task_import_reaches_a_live_supervisor_through_the_queue(layout):
    failed_task(layout)
    write_seed(layout, ["out/sheet*.png"])
    with FileLock(layout.lock, owner="supervisor"):          # a running loop holds the lock
        r = commands.submit_or_apply(layout, "task.import", {"update_contracts": ["T"], "create": False}, "owner")
        assert r.get("queued")
        out = commands.apply_all(layout)                     # what the loop does on its next iteration
    assert out[0]["ok"], out[0].get("error")
    assert out[0]["result"] == {"created": [], "updated": ["T"], "ignored": ["NEW"]}
    assert tasks.load(layout, "T").artifacts == ["out/sheet*.png"]
    assert not (layout.tasks / "NEW.yaml").exists()          # create=False touches only the named contract


def test_task_import_refuses_a_seed_outside_the_project(layout, tmp_path_factory):
    outside = tmp_path_factory.mktemp("elsewhere") / "seed.yaml"
    outside.write_text("tasks: []\n", encoding="utf-8")
    r = commands.submit_or_apply(layout, "task.import", {"seed": str(outside)}, "owner")
    assert not r["ok"] and "inside the project" in r["error"]


def contract(*artifacts):
    return Task.model_validate({"id": "C", "phase": 0, "title": "c", "objective": "o", "owner_role": "engineer",
                                "actions": ["a"], "artifacts": list(artifacts), "tests": ["t"], "acceptance": "ok",
                                "escalation": "none", "human_approval": "none", "cost_category": "claude"})


@pytest.mark.parametrize("bad", ["bench/runs/<id>/summary.json", "sims/cycle_N/", "/abs/file.txt", "../outside.txt",
                                 "C:/x.txt", "dir/", " padded.txt", ""])
def test_unsatisfiable_artifact_entries_are_named(bad):
    errors, _warnings = tasks.artifact_problems([contract(bad)])
    assert len(errors) == 1 and repr(bad) in errors[0]


@pytest.mark.parametrize("odd", ["out contact sheets", "tasks T10-xx", "experiments/EXP-1xx.yaml",
                                 "strategies/S1..S6.yaml", "cands/round_N/*", "Final Report.md", "out/xx.json",
                                 "out/round_N_results.txt", "cfg/{name}.yaml"])
def test_prose_or_placeholder_spellings_are_warnings_not_refusals(odd):
    """1.4.0 refused these outright, but each is also a legal file name (a project may well deliver "Final
    Report.md"): the contract is accepted and the caller warned."""
    errs, warns = tasks.artifact_problems([contract(odd)])
    assert errs == [] and len(warns) == 1 and repr(odd) in warns[0]


def test_an_odd_name_that_exists_on_disk_raises_no_warning(layout):
    (layout.root / "out").mkdir()
    for name in ("Final Report.md", "out/xx.json", "out/round_N_results.txt"):
        (layout.root / name).write_text("real", encoding="utf-8")
        assert tasks.artifact_problems([contract(name)], root=layout.root) == ([], [])


@pytest.mark.parametrize("good", ["README.md", "experiments/EXP-1[0-9][0-9].yaml", "out/run/contact_sheet*.png",
                                  "bench/runs/*/summary.json", "strategies/S[1-6].yaml", "workflows/flow_v1.json",
                                  "state/decisions/D-900-widget.md"])
def test_real_paths_and_globs_pass(good):
    assert tasks.artifact_problems([contract(good)])[0] == []


def test_a_path_under_state_outside_decisions_is_refused_even_though_it_looks_like_a_real_path():
    """2.4.0, G4: no file under `state/` outside `state/decisions/` can ever be a deliverable — this used to be
    accepted as a merely odd-looking but legal artifact entry (`state/tasks/T10-0[2-9].yaml`)."""
    assert tasks.artifact_problems([contract("state/tasks/T10-0[2-9].yaml")])[0] != []


def test_an_existing_directory_is_refused_when_the_root_is_known(layout):
    (layout.root / "experiments").mkdir(exist_ok=True)
    assert tasks.artifact_problems([contract("experiments")], root=layout.root)[0]
    assert tasks.artifact_problems([contract("experiments")])[0] == []


def test_import_and_create_accept_an_odd_name_with_a_warning(layout):
    failed_task(layout)
    write_seed(layout, ["Final Report.md"])
    r = tasks.import_seed(layout, layout.state / "tasks_seed.yaml", ["T"], create=False)
    assert r["updated"] == ["T"] and "Final Report.md" in r["warnings"][0]
    assert tasks.load(layout, "T").artifacts == ["Final Report.md"]
    doc = contract("out/round_N_results.txt").model_dump(mode="json")
    doc.update(id="NEW2", owned_paths=["."])
    r = tasks.create(layout, doc)
    assert r["id"] == "NEW2" and "round_N_results.txt" in r["warnings"][0]


# ------------------------------------------------------------------ P2-2: owned_paths containment (beside
# artifact_problems's own rule above — P2-2, `tasks.check_new`)

def owned(*owned_paths):
    return Task.model_validate({"id": "C", "phase": 0, "title": "c", "objective": "o", "owner_role": "engineer",
                                "actions": ["a"], "artifacts": ["x"], "tests": ["t"], "acceptance": "ok",
                                "escalation": "none", "human_approval": "none", "cost_category": "claude",
                                "owned_paths": list(owned_paths)})


@pytest.mark.parametrize("bad", ["../sibling", "C:/Windows", "/etc", "..\\x"])
def test_owned_path_problems_names_the_path_and_the_rule(bad):
    errors = tasks.owned_path_problems([owned(bad)])
    assert len(errors) == 1 and repr(bad) in errors[0] and "project root" in errors[0]


@pytest.mark.parametrize("good", ["x", "x/y.txt", "a/b/c", "not/yet/created", "."])
def test_owned_path_problems_accepts_legitimate_shapes(good):
    assert tasks.owned_path_problems([owned(good)]) == []


@pytest.mark.parametrize("bad", ["../sibling", "C:/Windows", "/etc", "..\\x"])
def test_the_owners_task_create_refuses_owned_paths_outside_the_root(layout, bad):
    doc = {"id": "NEW", "phase": 0, "title": "t", "objective": "o", "owner_role": "engineer",
           "cost_category": "deterministic", "artifacts": ["x"], "owned_paths": [bad]}
    with pytest.raises(tasks.TaskError, match="project root"):
        tasks.create(layout, doc, actor="owner")
    assert not (layout.tasks / "NEW.yaml").exists()


@pytest.mark.parametrize("good", ["x", "x/y.txt", "a/b/c", "not/yet/created"])
def test_the_owners_task_create_accepts_legitimate_owned_paths(layout, good):
    doc = {"id": "NEW", "phase": 0, "title": "t", "objective": "o", "owner_role": "engineer",
           "cost_category": "deterministic", "artifacts": ["x"], "owned_paths": [good]}
    r = tasks.create(layout, doc, actor="owner")
    assert r["id"] == "NEW"


def test_a_task_already_in_the_store_with_an_unusual_owned_paths_entry_still_loads(layout):
    """check_new's new containment rule governs what may be created, not a migration: a row already on disk
    (written before this rule existed, or by hand) must keep loading unchanged."""
    make_task(layout, "OLD", owned_paths=["../legacy"])
    assert tasks.load(layout, "OLD").owned_paths == ["../legacy"]


# ------------------------------------------------------------------ P2-R2-1: round 2's full shape table (the
# four round-1 shapes plus the seven cross-platform ones `020d6a1` added) against `owned_path_problems` itself,
# beside the four-shape tests above.

@pytest.mark.parametrize("bad", ["../sibling", "C:/Windows", "/etc", "..\\x", "..", "x/..", "a/../../b", "./..",
                                 "x\\..\\y", "\\\\server\\share", "D:relative"])
def test_owned_path_problems_names_the_path_and_the_rule_full_shape_table(bad):
    errors = tasks.owned_path_problems([owned(bad)])
    assert len(errors) == 1 and repr(bad) in errors[0] and "project root" in errors[0]


@pytest.mark.parametrize("good", ["x", "x/y.txt", "a/b/c", "not/yet/created", ".", "..x", "x..", "x/..y", "x/./y",
                                  ".hidden", "dir.with.dots/file", "a b/c d.txt"])
def test_owned_path_problems_accepts_legitimate_shapes_full_shape_table(good):
    assert tasks.owned_path_problems([owned(good)]) == []


def test_import_and_create_still_refuse_an_unsatisfiable_artifact(layout):
    failed_task(layout)
    write_seed(layout, ["runs/<id>/summary.json"])
    with pytest.raises(tasks.TaskError, match="summary.json"):
        tasks.import_seed(layout, layout.state / "tasks_seed.yaml", ["T"], create=False)
    doc = contract("out/").model_dump(mode="json")
    doc.update(id="NEW2", owned_paths=["."])
    with pytest.raises(tasks.TaskError, match="directory"):
        tasks.create(layout, doc)


# ------------------------------------------------------------------ P3-R2-6: artifact_problems's own traversal
# check read `".." in Path(a).parts` (supervisor/tasks.py:394) — the same form `020d6a1` replaced for
# owned_path_problems, invisible to a `\`-joined traversal on a POSIX worker, where
# `PurePosixPath("..\\x").parts == ("..\\x",)` is one literal component; `pathlib.Path` already splits on `\` on
# this (Windows) workstation, so these tests force the POSIX reading with `monkeypatch` — the one that actually
# exercised the bug on `G3 suite (ubuntu-latest)` — rather than depending on which platform happens to run them.

def _as_posix_worker(monkeypatch, module=tasks):
    import pathlib
    monkeypatch.setattr(module, "Path", pathlib.PurePosixPath)


@pytest.mark.parametrize("bad", ["..\\x", "x\\..\\y"])
def test_artifact_problems_names_a_backslash_joined_traversal(bad, monkeypatch):
    _as_posix_worker(monkeypatch)
    errors, _warnings = tasks.artifact_problems([contract(bad)])
    assert len(errors) == 1 and repr(bad) in errors[0] and "project root" in errors[0]


@pytest.mark.parametrize("good", ["x", "x/y.txt", "a/b/c", "not/yet/created", "..x", "x..", "x/..y", "x/./y",
                                  ".hidden", "dir.with.dots/file", "a b/c d.txt"])
def test_artifact_problems_still_accepts_every_legitimate_shape_beside_the_traversal_fix(good):
    assert tasks.artifact_problems([contract(good)])[0] == []


@pytest.mark.parametrize("bad", ["..\\x", "x\\..\\y"])
def test_the_owners_task_create_refuses_a_backslash_joined_traversal_artifact(layout, bad, monkeypatch):
    _as_posix_worker(monkeypatch)
    doc = {"id": "NEW", "phase": 0, "title": "t", "objective": "o", "owner_role": "engineer",
           "cost_category": "deterministic", "artifacts": [bad], "owned_paths": ["."]}
    with pytest.raises(tasks.TaskError, match="project root"):
        tasks.create(layout, doc, actor="owner")
    assert not (layout.tasks / "NEW.yaml").exists()


# ------------------------------------------------------------------ the owner's three writers all check owned_paths
# containment through the same function (`owned_path_problems`), so the same eleven shapes and the same message
# everywhere: create (already covered above, four shapes) and, full shape table, all three writers here.

ELEVEN_BAD_OWNED_PATHS = ["../sibling", "C:/Windows", "/etc", "..\\x", "..", "x/..", "a/../../b", "./..",
                          "x\\..\\y", "\\\\server\\share", "D:relative"]


@pytest.mark.parametrize("bad", ELEVEN_BAD_OWNED_PATHS)
def test_the_owners_task_create_refuses_owned_paths_outside_the_root_full_shape_table(layout, bad):
    doc = {"id": "NEW", "phase": 0, "title": "t", "objective": "o", "owner_role": "engineer",
           "cost_category": "deterministic", "artifacts": ["x"], "owned_paths": [bad]}
    with pytest.raises(tasks.TaskError, match="project root"):
        tasks.create(layout, doc, actor="owner")
    assert not (layout.tasks / "NEW.yaml").exists()


@pytest.mark.parametrize("bad", ELEVEN_BAD_OWNED_PATHS)
def test_patch_task_refuses_owned_paths_outside_the_root(layout, bad):
    make_task(layout, "A")
    with pytest.raises(tasks.TaskError, match="project root"):
        tasks.patch_task(layout, "A", {"owned_paths": [bad]}, actor="owner")
    assert tasks.load(layout, "A").owned_paths != [bad]


def _seed_row(tid, owned_paths, **fields):
    row = {"id": tid, "phase": 0, "title": "t", "objective": "o", "owner_role": "engineer",
          "cost_category": "deterministic", "artifacts": ["x"], "owned_paths": owned_paths}
    row.update(fields)
    return row


@pytest.mark.parametrize("bad", ELEVEN_BAD_OWNED_PATHS)
def test_import_seed_refuses_owned_paths_outside_the_root_on_create(layout, bad, tmp_path):
    seed = tmp_path / "seed.yaml"
    seed.write_text(yaml.safe_dump({"tasks": [_seed_row("NEW", [bad])]}), encoding="utf-8")
    with pytest.raises(tasks.TaskError, match="project root"):
        tasks.import_seed(layout, seed, actor="owner")
    assert not (layout.tasks / "NEW.yaml").exists()


@pytest.mark.parametrize("bad", ELEVEN_BAD_OWNED_PATHS)
def test_import_seed_refuses_owned_paths_outside_the_root_on_update(layout, bad, tmp_path):
    make_task(layout, "A")
    doc = yaml.safe_load((layout.tasks / "A.yaml").read_text(encoding="utf-8"))
    row = {k: v for k, v in doc.items() if k in tasks.CONTRACT_FIELDS or k == "id"}
    row["owned_paths"] = [bad]
    seed = tmp_path / "seed.yaml"
    seed.write_text(yaml.safe_dump({"tasks": [row]}), encoding="utf-8")
    with pytest.raises(tasks.TaskError, match="project root"):
        tasks.import_seed(layout, seed, ["A"], create=False, actor="owner")
    assert tasks.load(layout, "A").owned_paths != [bad]


# ------------------------------------------------------------------ a created row starts at one of three statuses
# only, and carries none of the blocks only real work (a delivery, a status move, an owner force or hold) produces

NEW_ROW_BAD_STATUSES = ["IN_PROGRESS", "WAITING_FOR_REVIEW", "WAITING_FOR_HUMAN", "COMPLETE", "FAILED", "CANCELLED"]


@pytest.mark.parametrize("bad", NEW_ROW_BAD_STATUSES)
def test_the_owners_task_create_refuses_a_status_a_new_task_may_not_carry(layout, bad):
    doc = {"id": "NEW", "phase": 0, "title": "t", "objective": "o", "owner_role": "engineer",
           "cost_category": "deterministic", "artifacts": ["x"], "owned_paths": ["."], "status": bad}
    with pytest.raises(tasks.TaskError, match="NOT_STARTED"):
        tasks.create(layout, doc, actor="owner")
    assert not (layout.tasks / "NEW.yaml").exists()


@pytest.mark.parametrize("good", ["NOT_STARTED", "READY", "BLOCKED"])
def test_the_owners_task_create_accepts_the_three_statuses_a_new_task_may_carry(layout, good):
    doc = {"id": "NEW", "phase": 0, "title": "t", "objective": "o", "owner_role": "engineer",
           "cost_category": "deterministic", "artifacts": ["x"], "owned_paths": ["."], "status": good}
    r = tasks.create(layout, doc, actor="owner")
    assert r["id"] == "NEW" and r["status"] == good


def test_a_queued_create_by_a_non_owner_actor_cannot_be_born_complete(layout):
    """The shape a probe found: a plain task.create command by a non-owner actor must not hand a born-COMPLETE
    task to its dependents."""
    make_task(layout, "DOWN", deps=["BORN"])
    out = commands.submit_or_apply(layout, "task.create", {"task": {
        "id": "BORN", "phase": 0, "title": "t", "objective": "o", "owner_role": "engineer",
        "artifacts": ["never_made.txt"], "owned_paths": ["z"], "status": "COMPLETE"}}, actor="engineer")
    assert not out["ok"] and "NOT_STARTED" in out["error"]
    assert not (layout.tasks / "BORN.yaml").exists()
    assert "BORN" not in [t.id for t in tasks.eligible(layout)]


@pytest.mark.parametrize("bad", NEW_ROW_BAD_STATUSES)
def test_a_seed_row_that_does_not_exist_yet_cannot_be_born_at_a_status_only_real_work_reaches(layout, bad, tmp_path):
    seed = tmp_path / "seed.yaml"
    seed.write_text(yaml.safe_dump({"tasks": [_seed_row("SEEDED", ["a.txt"], artifacts=["a.txt"], status=bad)]}),
                    encoding="utf-8")
    with pytest.raises(tasks.TaskError, match="NOT_STARTED"):
        tasks.import_seed(layout, seed, actor="owner")
    assert not (layout.tasks / "SEEDED.yaml").exists()


def test_a_created_document_carries_none_of_the_blocks_only_real_work_produces(layout):
    doc = {"id": "NEW", "phase": 0, "title": "t", "objective": "o", "owner_role": "engineer",
           "cost_category": "deterministic", "artifacts": ["x"], "owned_paths": ["."],
           "delivery": {"digest": "a" * 64}, "history": [{"fake": True}],
           "forced": {"by": "intruder"}, "held": {"by": "intruder"}, "counters": {"attempt": 9}}
    tasks.create(layout, doc, actor="owner")
    task = tasks.load(layout, "NEW")
    assert task.delivery.digest is None and task.history == [] and task.forced is None
    assert task.held is None and task.counters == {}


def test_a_seed_created_document_carries_none_of_the_blocks_only_real_work_produces(layout, tmp_path):
    seed = tmp_path / "seed.yaml"
    seed.write_text(yaml.safe_dump({"tasks": [_seed_row(
        "SEEDED", ["a.txt"], artifacts=["a.txt"], delivery={"digest": "a" * 64}, history=[{"fake": True}],
        forced={"by": "intruder"}, held={"by": "intruder"}, counters={"attempt": 9})]}), encoding="utf-8")
    tasks.import_seed(layout, seed, actor="owner")
    task = tasks.load(layout, "SEEDED")
    assert task.delivery.digest is None and task.history == [] and task.forced is None
    assert task.held is None and task.counters == {}


def test_odd_names_verify_against_real_files(layout):
    """The reviewer's case: these names verify fine, so refusing them at create time was the bug."""
    from supervisor import verify
    (layout.root / "out").mkdir()
    doc = contract("Final Report.md", "out/xx.json", "out/round_N_results.txt").model_dump(mode="json")
    doc.update(id="ODD", owned_paths=["."])
    assert tasks.create(layout, doc)["id"] == "ODD"
    task = tasks.load(layout, "ODD")
    before = verify.snapshot(layout, task)
    for name in task.artifacts:
        (layout.root / name).write_text("real", encoding="utf-8")
    outcome = verify.verify(layout, task, list(task.artifacts), before=before)
    assert outcome.ok, outcome.detail


# ------------------------------------------------------------------ 1.4.1: REQUEUE text reaches the next packet

def test_requeue_text_reaches_the_next_delivery_packet(layout):
    """The owner's REQUEUE text used to be stored only as a note, which no packet reads: the item was applied, the task
    went READY, and the next worker never saw the correction. It must be in the brief the worker actually gets."""
    from supervisor import packets
    from supervisor.adapters import REGISTRY
    failed_task(layout)
    out = diagnosis.route_to_owner(layout, tasks.load(layout, "T"), {}, "s", "q", "why")
    inbox.answer(layout, out["inbox"], "REQUEUE use cached output from approved experiment ZEBRA")
    task = tasks.load(layout, "T")
    assert task.status == TaskStatus.READY
    assert "experiment ZEBRA" in packets.delivery_brief(layout, task)
    spec = REGISTRY["claude_cli"].prepare(layout, task, "T.a9")                 # the prompt file the agent reads
    assert "experiment ZEBRA" in open(spec["stdin_file"], encoding="utf-8").read()
    inbox.apply_decision(layout, {**inbox.load(layout, out["inbox"]), "applied": None})   # a replay adds nothing
    assert len(tasks.load(layout, "T").model_extra["guidance"]) == 1


def test_requeue_text_reaches_a_job_with_its_own_prompt(layout):
    from supervisor.adapters import REGISTRY
    failed_task(layout)
    tasks._update(layout, "T", lambda d: d.update(job={"adapter": "claude_cli", "prompt": "# custom brief"}))
    out = diagnosis.route_to_owner(layout, tasks.load(layout, "T"), {}, "s", "q", "why")
    inbox.answer(layout, out["inbox"], "REQUEUE write the summary in French")
    spec = REGISTRY["claude_cli"].prepare(layout, tasks.load(layout, "T"), "T.a9")
    text = open(spec["stdin_file"], encoding="utf-8").read()
    assert text.startswith("# custom brief") and "write the summary in French" in text
    spec = REGISTRY["codex_cli"].prepare(layout, tasks.load(layout, "T"), "T.a10")
    assert "write the summary in French" in open(spec["stdin_file"], encoding="utf-8").read()


def test_review_requeue_text_reaches_the_review_of_that_digest_only(layout):
    from supervisor import packets
    make_task(layout, "R")
    tasks._update(layout, "R", lambda d: d.update(delivery={"digest": "d1"}))
    tasks.set_status(layout, "R", "IN_PROGRESS")
    tasks.set_status(layout, "R", "BLOCKED", note="review of digest d1 failed 3 times; owner decision needed")
    Supervisor(layout, sleep_s=0).request_owner_decisions()
    item = next(i for i in inbox.all_items(layout) if i.get("task_id") == "R")
    assert item["resume"] == "review"
    inbox.answer(layout, item["id"], "REQUEUE the flaky benchmark is known; judge the report only")
    task = tasks.load(layout, "R")
    assert task.status == TaskStatus.WAITING_FOR_REVIEW
    assert "judge the report only" in packets.review_brief(layout, task, "d1", ["x"], "reviewer")
    assert "judge the report only" not in packets.review_brief(layout, task, "d2", ["x"], "reviewer")
    assert "judge the report only" not in packets.delivery_brief(layout, task)


# ------------------------------------------------------------------ 1.4.1: REQUEUE resets the escalation budget

def test_owner_requeue_restores_the_revision_budget(layout, monkeypatch):
    """An exhausted escalation record (revisions spent, signatures kept) survived the owner's REQUEUE, so the next
    failure escalated at once instead of getting the normal revision budget."""
    from supervisor import escalation
    failed_task(layout)
    state = escalation._load(layout, "T")
    state.update(counters={"substance": 3, "infra": 0, "stall": 0, "total": 3}, signatures=["a", "b", "c"])
    escalation._save(layout, "T", state)
    out = diagnosis.route_to_owner(layout, tasks.load(layout, "T"), {}, "s", "q", "why")
    inbox.answer(layout, out["inbox"], "REQUEUE")
    state = escalation._load(layout, "T")
    assert state["counters"]["substance"] == 0 and state["signatures"] == [] and state["resets"] == 1
    monkeypatch.setattr(escalation, "_apply", lambda sup, task, source, detail, decision: decision)   # no dispatch
    tasks.set_status(layout, "T", "IN_PROGRESS")
    sup = Supervisor(layout, sleep_s=0)
    assert escalation.record_failure(sup, "T", "verify", "c missing", event="T.a5")["action"] == "retry"
    assert escalation.record_failure(sup, "T", "verify", "d missing", event="T.a6")["action"] == "retry"
    assert escalation.record_failure(sup, "T", "verify", "e missing", event="T.a7")["action"] == "escalate"
    item = {**inbox.load(layout, out["inbox"]), "applied": None}
    tasks._update(layout, "T", lambda d: d.update(status="FAILED"))
    inbox.apply_decision(layout, item)                                        # a replay of the same decision
    assert escalation._load(layout, "T")["resets"] == 1                       # never a second grant
