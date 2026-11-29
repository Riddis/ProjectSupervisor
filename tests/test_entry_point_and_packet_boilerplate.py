"""The template's agent text must not send a dispatched worker to read long projections before its own packet —
not in either entry file and not in a role card either — and the two entry files must not repeat each other; a
contract-authoring skill and the role cards that write long records must ask for a cited section rather than a
whole document, and give a written record a budget a reader can actually apply; and a dispatched worker session
must not auto-load the project's own operator skills, while the owner's own sessions keep them (an interactive
session never reaches this adapter, but the owner's chat lane does, so the chat lane is pinned here)."""
from __future__ import annotations

import re

from supervisor.adapters.claude_cli import DEFAULT_TOOLS, ClaudeCliAdapter
from supervisor.skills import TEMPLATE_SKILLS
from supervisor.template import TEMPLATE_DIR

AGENTS_MD = TEMPLATE_DIR / "AGENTS.md"
CLAUDE_MD = TEMPLATE_DIR / "CLAUDE.md"
CARDS_DIR = TEMPLATE_DIR / "agents"
TASK_AUTHOR_SKILL = TEMPLATE_SKILLS / "task-author" / "SKILL.md"

PROJECTION_NAMES = ("readme.md", "state.md", "tasks.md")
# The cards that write a standalone prose record themselves, and so carry the rule in their own words; every other
# role gets it from the contract instead (the task-author skill's field list).
RECORD_WRITING_CARDS = ("chief_architect.md", "senior_pm.md")
# A budget a reader can apply names a number: "its own length budget" defers to nothing a worker can look up.
BUDGET = re.compile(r"under \d+\s*(words|characters)")
CITES_A_SECTION = "cites the section"


def _role_cards() -> list:
    """The role cards, by shape rather than by name: the directory also holds a README and a shared fragment."""
    return [p for p in sorted(CARDS_DIR.glob("*.md")) if "**Mandate.**" in p.read_text(encoding="utf-8")]


def _base_spec(**overrides) -> dict:
    spec = {"executable": "claude", "model": "sonnet", "effort": "high", "tools": ["Read"],
            "session_id": "11111111-1111-1111-1111-111111111111", "write_confined": False,
            "write_scope": None, "add_dirs": [], "bash_allow": []}
    spec.update(overrides)
    return spec


def test_agents_md_does_not_send_a_worker_to_the_projections_before_its_packet():
    text = AGENTS_MD.read_text(encoding="utf-8").lower()
    for name in PROJECTION_NAMES:
        assert name not in text, f"AGENTS.md still tells a worker to read {name} before its own packet"


def test_claude_md_does_not_repeat_agents_md():
    agents_lines = [l for l in AGENTS_MD.read_text(encoding="utf-8").splitlines() if l.strip().startswith("-")]
    claude_text = CLAUDE_MD.read_text(encoding="utf-8")
    assert agents_lines, "AGENTS.md should still carry its own bulleted rules"
    repeated = [l for l in agents_lines if l in claude_text]
    assert not repeated, f"CLAUDE.md repeats line(s) AGENTS.md already carries: {repeated}"
    assert len(claude_text) < len(AGENTS_MD.read_text(encoding="utf-8")) // 2, \
        "CLAUDE.md should point at AGENTS.md, not carry a near-duplicate of its body"


def test_no_role_card_sends_its_reader_to_a_whole_projection():
    for card in _role_cards():
        low = card.read_text(encoding="utf-8").lower()
        for name in PROJECTION_NAMES:
            assert name not in low, f"{card.name} still sends its reader to {name} rather than to a named section"


def test_task_author_skill_asks_a_contract_to_cite_sections_and_budget_records():
    text = TASK_AUTHOR_SKILL.read_text(encoding="utf-8")
    low = text.lower()
    assert "section it actually" in low or CITES_A_SECTION in low, \
        "the skill should tell a contract to name the section a worker needs, not a whole file"
    assert BUDGET.search(low), "the skill should tell a contract to give a written record a length budget"


def test_each_record_writing_role_card_cites_a_section_and_names_a_budget():
    """Per card, and on wording the cards did not already carry: 'section' and 'cite' appear in these cards for
    unrelated reasons (a consequences section, a cited source), so a substring search over all of them together
    passes whatever the rule says."""
    for name in RECORD_WRITING_CARDS:
        low = (CARDS_DIR / name).read_text(encoding="utf-8").lower()
        assert CITES_A_SECTION in low, f"{name} should tell its own record to cite the section it rests on"
        assert BUDGET.search(low), f"{name} should give its own written record a budget naming a number"


def test_worker_dispatch_disables_operator_skills():
    argv = ClaudeCliAdapter().command(_base_spec())
    assert "--disable-slash-commands" in argv, "a dispatched worker should not auto-load the project's own skills"


def test_the_resume_follow_up_also_disables_operator_skills():
    argv = ClaudeCliAdapter().command(_base_spec(resume="22222222-2222-2222-2222-222222222222"))
    assert "--disable-slash-commands" in argv


def test_the_owner_chat_lane_keeps_its_operator_skills():
    """The chat lane is the owner asking a role a question through this same adapter, so it is an owner session in
    every sense but the executable's: the skills it would reach for are exactly the ones the flag would remove."""
    for spec in (_base_spec(result_kind="conversation"),
                 _base_spec(result_kind="conversation", resume="22222222-2222-2222-2222-222222222222")):
        argv = ClaudeCliAdapter().command(spec)
        assert "--disable-slash-commands" not in argv, "the owner's chat lane should keep the project's own skills"


def test_no_worker_role_carries_a_tool_that_could_run_a_skill():
    """What the flag can save is bounded by this: `--tools` names the built-in tools a session may use, no worker
    role is given one that runs a skill, and so a skill's body was never read into a worker's context — only the
    frontmatter description the CLI indexes for every skill it knows about."""
    for role, tools in DEFAULT_TOOLS.items():
        assert not [t for t in tools if "skill" in t.lower()], f"role lane {role} could run a skill: {tools}"
