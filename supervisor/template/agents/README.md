# agents/

A role is a card plus a routing entry (`config/routing.yaml`). Nothing else makes a role, and an inactive role
costs nothing.

- `<role>.md` — the role card: mandate, authority, escalation path, how the role works, what it delivers, and the
  lines it does not cross. Cards are short on purpose (≤ 500 words): the packet builder prepends the card to every
  dispatch for that role, so length is paid for on every turn.
- `schemas/*.json` — the result and document schemas (draft 2020-12). An agent's fenced JSON result is validated
  against the schema named by its `result_kind`.
- `schemas/samples/` — one valid and one invalid document per schema (see `schemas/samples/README.md`).
- `_owner_note_protocol.md` — appended to every brief: how a running agent picks up a note the owner drops from the
  Control Center.
- `_practice_*.md` — working practice a card points at and a role reads only when the work calls for it, kept out
  of the cards so the cards stay short: `_practice_tests.md` (what makes a test worth keeping), `_practice_bugs.md`
  (the loop that comes before a theory), `_practice_design.md` (a module's shape, removing code, advisory smells)
  and `_practice_slicing.md` (cutting a work package into tasks). Nothing appends them to a brief.

## Cards name no models

A card describes judgement; `config/routing.yaml` decides which provider, model, effort and tool set serves it. That
split is the point: the same card can run on a different lane next month without being rewritten, and a role can
never argue for a model. The framework's test suite fails if a model or vendor name appears in a card.

Where independence matters, the card says "a different vendor lane than the implementer" rather than naming the lane.

## The starting roles

The template ships five generic roles — `senior_pm` (priorities, decomposition, proposals), `chief_architect`
(design, standards, adjudication), `engineer` (implementation), `code_review` (independent review on a different
vendor lane), `research_strategist` (evidence) — plus `owner` (the human; inbox only, no model, no card) and
`conversation` (the Control Center chat lane, not an org-chart role).

The setup skill adds, removes or renames roles for the project at hand: a project that ships documents instead of
code may want a `writer` and an `editor`; a project with a domain tool may want a specialist role whose card names the
tool's conventions. Every role you add needs a card here, a routing entry, and `result_kinds` it is allowed to
produce. Dormant roles keep `card: null`, `active: false` and a `note` saying when the card comes.

## Result kinds

| Schema | Written by | Read by |
|---|---|---|
| `delivery.json` | every implementing role | verification, `tasks.advance()` |
| `review.json` | `code_review` and any named reviewer role | review records, escalation |
| `research_report.json` | `research_strategist` | reviewers, the owner |
| `assessment.json` | any role asked to score candidates independently | the manager's reconciliation |

Each role's permitted kinds are listed as `result_kinds` in its routing entry, and enforced when the list is
non-empty: a role whose `result_kinds` would be asked to produce a kind outside it — its own delivery's
`job.result_kind` (default `delivery`), or `review` for a reviewer — is named, with the kind and the list it fell
outside. That is a warning (not a refusal) from `task import`, `task create` and `supervisor check`; a plan's
`create_task` or `patch_contract` turns the same line into a hard refusal (RF-18), the same as any other contract
warning on the plan-apply path — a plan never creates or patches a task into a contract that would park it.

A role with no `result_kinds` key at all, or with `result_kinds: []`, is not checked: `[]` is for a lane with no
result document to hold to a list, such as `owner` (`adapter: human` never produces one) or `conversation` (its
job always sets a non-document `result_kind`), not for "may produce nothing".
