"""The template's two agent-entry files must not send a dispatched worker to read long projections before its
own packet, and must not repeat the same rules in both files; a contract-authoring skill and the role cards that
write long records must ask for a cited section rather than a whole document, and give a written record a length
budget; and a dispatched worker session must not auto-load the project's own operator skills, while nothing here
touches how an interactive, owner-run session behaves (this module never spawns one)."""
from __future__ import annotations

import re

from supervisor.adapters.claude_cli import ClaudeCliAdapter
from supervisor.skills import TEMPLATE_SKILLS
from supervisor.template import TEMPLATE_DIR

AGENTS_MD = TEMPLATE_DIR / "AGENTS.md"
CLAUDE_MD = TEMPLATE_DIR / "CLAUDE.md"
CARDS_DIR = TEMPLATE_DIR / "agents"
TASK_AUTHOR_SKILL = TEMPLATE_SKILLS / "task-author" / "SKILL.md"

PROJECTION_NAMES = ("readme.md", "state.md", "tasks.md")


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


def test_task_author_skill_asks_a_contract_to_cite_sections_and_budget_records():
    text = TASK_AUTHOR_SKILL.read_text(encoding="utf-8")
    low = text.lower()
    assert "section" in low and "cite" in low, "the skill should tell a contract to cite a section, not a whole file"
    assert re.search(r"length budget|word budget|under \d+\s*(words|characters)", low), \
        "the skill should tell a contract to give a written record a length budget"


def test_a_role_card_asks_its_own_written_record_to_cite_sections_and_stay_in_budget():
    combined = "\n".join(p.read_text(encoding="utf-8") for p in sorted(CARDS_DIR.glob("*.md")))
    low = combined.lower()
    assert "section" in low and "cite" in low, "a role card should tell its own record to cite a section, not a whole file"
    assert re.search(r"length budget|word budget|under \d+\s*(words|characters)", low), \
        "a role card should give its own written record (e.g. a decision record) a length budget"


def test_worker_dispatch_disables_operator_skills():
    argv = ClaudeCliAdapter().command(_base_spec())
    assert "--disable-slash-commands" in argv, "a dispatched worker should not auto-load the project's own skills"


def test_the_resume_follow_up_also_disables_operator_skills():
    argv = ClaudeCliAdapter().command(_base_spec(resume="22222222-2222-2222-2222-222222222222"))
    assert "--disable-slash-commands" in argv
