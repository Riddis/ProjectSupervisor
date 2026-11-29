# Claude project entry point

Read @AGENTS.md; it is the shared instruction set for every agent CLI working in this project, Claude Code included,
and nothing below repeats what it already says — keep it that way in any future edit here.

A dispatched worker's session runs with its slash commands disabled, so the project's own operator skills (each one
also a slash command) never load into it; an interactive, owner-run session is unaffected.
