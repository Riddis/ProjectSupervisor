# Design: the shape of a module, and removing one

Read by the role deciding a module's shape or a removal, and by a reviewer for the advisory quality pass.

## Shape

- **Much behaviour behind a small interface.** The interface is everything a caller must know: the signature, and
  also invariants, ordering, error modes and required configuration. Reduce entry points and simplify parameters
  before adding either.
- **The deletion test.** Imagine the module gone. Complexity that vanishes with it was a pass-through; complexity
  that reappears in every caller was earning its place.
- **The interface is the test surface.** A test that has to reach past the interface says the module has the wrong
  shape.
- **One implementation behind an interface is a guess; two make it real.** Add an interface, a hook or an option
  when something actually varies across it.
- **A long-lived public interface is designed more than once.** Ask for two or three independent designs under
  different constraints (fewest entry points; the common caller made trivial; the most flexible), compare them on
  what a caller must learn and where a later change would concentrate, decide, and record the rejected designs in
  the decision.

## Removing or merging code

For each candidate, written down before the cut:

- what exactly goes: declarations, branches, configuration, documents, tests;
- the burden it creates today;
- who reaches it: production code, tests, fixtures, configuration, names built at run time or held in strings,
  stored data;
- why it exists, and whether that reason still holds;
- the capability or compatibility given up;
- the smallest check that would expose a wrong cut.

Keep the candidate when run-time reachability is unresolved or the check cannot tell success from breakage. Rank
confidence apart from benefit: a small proved cut outranks a large guess.

## Shortcuts

A deliberate shortcut carries the comment `shortcut: <its limit>, <when to replace it>`. One that names no
replacement trigger is a finding.

## Smells

Advisory, never blocking. A standard the project documents overrides this list.

- a name that does not say what the thing does or holds
- the same logic in more than one place in the change
- a function that works mostly on another object's data
- the same few fields always travelling together
- a plain string or number standing in for a concept
- the same branching on the same type in several places
- one logical change scattered across many files
- one file edited for unrelated reasons
- an abstraction, a parameter or a hook for a need the task does not have
- a long chain of calls the caller should not depend on
- a function or class that only delegates
- an implementation that ignores most of what it inherits
