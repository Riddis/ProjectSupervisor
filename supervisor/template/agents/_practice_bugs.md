# Bugs: the loop before the theory

Read by a worker whose task is a bug or a slowdown. The steps are in order; each ends on its own condition.

1. **Build the loop.** One command that fails on the reported symptom: a test, a command-line call on a fixture
   compared with known-good output, a replayed captured input, a small harness around the code path, a loop over
   many inputs for an intermittent fault, a bisection between two known states. Done when you have run it and it:
   - fails on this bug and would pass once it is fixed;
   - gives the same verdict every run (for an intermittent bug, a reproduction rate high enough to work against);
   - takes seconds, not minutes;
   - runs unattended.

   No such command, no hypothesis. If you cannot build one, deliver BLOCKED with what you tried and the access or
   the captured artifact that would make it possible.
2. **Reproduce and shrink.** Confirm the failure is the one reported, not a neighbour of it. Then remove inputs,
   callers, configuration and steps one at a time, re-running the loop after each. Done when removing any
   remaining element makes the loop pass.
3. **Rank three to five hypotheses,** each with its prediction: "if X is the cause, changing Y makes the failure
   disappear". A hypothesis with no prediction is discarded.
4. **Probe one variable at a time,** every probe tied to one prediction. Tag temporary log lines with one unique
   prefix, so a single search removes them all. For a slowdown: measure a baseline first, then bisect.
5. **Fix.** Turn the shrunk reproduction into a failing test (`agents/_practice_tests.md`) and see it fail. Fix
   the cause once, in the shared code, after checking every caller. See the test pass, then re-run the step 1
   command on the original, unshrunk case.
6. **Before you deliver.** The original reproduction passes; the regression test passes, or `notes` says why none
   could be written; every tagged probe is gone; `notes` names the hypothesis that turned out true.
