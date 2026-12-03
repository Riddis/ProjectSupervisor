# Changelog

## 1.0.1

- A handful of comments and docstrings pointed at a section number or a decision id from this project's own
  private planning history, unreadable to anyone outside it; each is restated as the rule it stood for, in plain
  words. No identifier, config section or behaviour changed.
- **Migration:** none.
- **Rollback:** reinstall 1.0.0 and restore the project's pre-upgrade snapshot.

## 1.0.0

- Inbox kinds `round` and `labelling`, review commands, a `review` CLI, a `/review` route and its static
  assets, and a doctor check.
- An on-demand verdict migration (`supervisor review migrate-verdicts`) that is crash-safe: an interrupted run
  can simply be re-run to completion, and a completed item is never rewritten.

## 0.1.0

- Scaffolded by `supervisor plugin new review_rounds --package` (framework 2.0.0).
