# Tests: what makes one worth keeping

Read by a worker before it writes or changes a test, and by a reviewer judging one.

- **Through the public interface.** A test calls what a caller calls and asserts what a caller can observe. Reading
  the store behind the interface, asserting on call counts or testing a private function ties the test to the
  implementation: it breaks on a refactor that changed no behaviour.
- **Expected values from an independent source.** A literal, a worked example, the task's own acceptance text. An
  assertion that recomputes the value the way the code does passes by construction. When one author writes both the
  code and its test, ask whether the two rest on the same assumption.
- **Mocks only at the system's edge.** Replace an external service, the clock, randomness; use the real thing for
  code this project owns. Take a mock's behaviour from a recorded response or the dependency's documentation, so
  the test never passes against behaviour that does not exist.
- **One at a time.** One failing test, then the code that makes it pass, then the next. Tests written in bulk
  before the code describe imagined behaviour.
- **Red first.** See the new test fail for the right reason before the change; for a bug, on the reported symptom.
- **Three questions for each test added or changed.** Which concrete mistake makes it fail? Would an equivalent
  refactor make it fail too? Does an existing check already catch that mistake?
- **Weakening a test changes what is protected.** A skip, a retry, a wider tolerance, a refreshed snapshot or a
  deleted test names the test that still catches the mistake the old one caught.
- **A green run proves only what ran.** Confirm the intended tests were collected and none was skipped.
- **Nowhere to put the test is a finding.** When a bug can only be reached by rebuilding the chain of calls that
  caused it, say so in `notes` rather than delivering a shallow test that could not have caught it.
