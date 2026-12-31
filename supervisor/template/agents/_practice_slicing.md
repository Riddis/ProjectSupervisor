# Tasks: cutting work into them

Read by the role that decomposes a work package, and by anyone writing a task contract. The field list itself is the
framework's `docs/TASK_CONTRACT.md`.

- **A slice, not a layer.** Each task delivers one behaviour end to end, through every layer that behaviour needs,
  and can be verified alone. One task per layer verifies nothing until the last of them lands.
- **One fresh session.** A task fits a session that starts knowing nothing. Work too large to finish in one is
  split.
- **Make the change easy first.** When the existing code makes a change awkward, the restructuring is its own
  task, ahead of the change and named in its `depends_on`.
- **A wide mechanical change goes expand, migrate, contract.** For a rename or a retype that touches many call
  sites: (1) add the new form beside the old; (2) migrate the callers in batches by folder or package, each batch
  a task that depends on (1) and leaves the checks passing; (3) delete the old form in a task that depends on
  every batch, leaving no alias for the old name.
- **Behaviour, not procedure.** State what must be true afterwards and name the interfaces involved; the edit
  steps are the worker's. Cite a section of a document, never a line number.
- **Out of scope, in words.** `objective` ends with what the task must leave unchanged wherever a neighbouring
  change is tempting. A reviewer treats behaviour nobody asked for as a finding.
- **A bug task** states the current behaviour and the desired behaviour, and its `checks` run the regression test
  the task delivers: failing on today's code, passing after the fix.
- **Tests name where they go.** `tests` names the public interface the tests go through, and an existing test to
  model them on where there is one.
- **Only a sharp question becomes a task.** Work whose acceptance sentence cannot be written yet is an open
  question in the plan. A task that exists to answer a question (research, a throwaway prototype) delivers a
  decision record, never product code.
- **A stricter check arrives by ratchet.** Switch it on with a list of excepted files; each task takes one file
  or one folder off the list. The list only shrinks.
- **At a gate, look back.** A review finding that repeated across the phase's tasks becomes a check when a tool
  can detect it, and a line in the reviewing role's card when it takes judgement.
