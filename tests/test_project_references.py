"""The framework repository cited another project's own records as evidence inside comments
and docstrings -- a decision id (`D-0NN`), an inbox or issue id (`H-0NN`/`OT-0NN`/`I-0NN`), a task or attempt id
(`T<phase>-<nn>`, two or three digits, phase 1 and up), a plan or review document's bare filename
(`QUARTZ_PLAN.md`, `LEDGER_MODEL.md`, `SENTINEL_RULING.md`,
`HORIZON_REVIEW_*.md`, `HORIZON_PROMPT_*.md`, `LANTERN_REVIEW_*.md`, `LANTERN_RECORD*.md`,
`docs/plan/STAGE<n>.md`, and similar), or a record's own path (`docs/releases/<release>/<finding>.md`,
`docs/plan/<DOCUMENT>.md`). None of those records live in this repository: the framework repository never holds
another project's files or information, including a pointer into them.

The bare-filename shape is held by the question it actually asks -- "does this repository track that file?" --
not by an enumerated list of names: `MD_TOKEN` finds every `<name>.md` token (bare or path-qualified) in a line,
and `_scan` refuses it unless its basename is in `git ls-files`' own output (`TRACKED_BASENAMES`) or is one of
the small, closed set of names this framework's own code writes as a run's output and never commits
(`ALLOWED_RUNTIME_MD_NAMES`: `HANDOFF.md`, `OWNER_NOTE.md`, `STATE.md`, `TASKS.md`, `ISSUES.md`, `DECISIONS.md`,
`HUMAN_INBOX.md`, `OWNER_TASKS.md`, `REFERENCE.md`, `prompt.md`, `followup_prompt.md`, `summary.md` -- each a
literal path component a module under `supervisor/` or `examples/` writes into a project's own tree, checked by
`test_runtime_md_names_are_still_the_ones_the_package_writes`
below), or a small, named set of invented, illustrative filenames this repository's own documentation and code
already agree on for a legal-artifact-path or projection-path example (`ALLOWED_MD_PLACEHOLDERS`: `x.md`,
`Report.md`/`report.md`, `WEEKLY.md`, `D-001-project-setup.md`). A list of refused names can always miss the
next spelling by not being on it; a list of *trusted* ones, checked against what the repository actually
tracks, cannot. This check does not run over `tests/` (anywhere in the path, including a plugin package's own
`tests/`): a test invents and consumes its own throwaway fixture filename constantly (`D-1.md`, `zorblax_notes.md`,
`out.md`, dozens more, one test apiece) and none of them is a citation, so holding "untracked implies a pointer"
there would be the enumerated-list mistake in reverse -- an allow-list that could only ever grow. The other five
shapes above carry no such noise and are held in `tests/` exactly as everywhere else.

One kind of file is out of the whole scan rather than one shape of it: a third-party web asset this repository
ships verbatim from upstream (`VENDORED_ASSETS`). Such a file's own text points at its own project's
documentation, and there is no wording here that could fix it -- editing a vendored file to satisfy this check
would fork it from the version it is a copy of. The exception is bounded instead of trusted: every entry must be
tracked, live under `supervisor/ui/static/`, be a `.js` or `.css` asset, and not be one of the two assets this
repository writes itself, so the list can never excuse a module, a document, a configuration file or a test --
the places a citation of another project's records actually gets written
(`test_vendored_assets_are_only_third_party_web_assets`).

Three more shapes carry the identical pointer, found only in `supervisor/`, the tests and the documentation: a
review-finding id (a letter or two, a hyphen, then digits, in the several project-and-round notations this
corpus uses -- held by `FINDING_ID`'s own comment, not spelled out again here), a design-section citation (a
section sign, or the word "section"/"sec", before a number -- held by `DESIGN_SECTION`'s own comment), and a
phrase naming a specific past review round (a version tied to the word "review"/"round"/"finding"/"probe" by a
preposition, a possessive or apposition -- held by `NAMED_REVIEW`'s own comment; no version in this file is ever
a real one, since a real one would be the citation it is here to refuse).
Each of these was once a citation -- a bare code in parentheses beside a plain-English statement of the same
rule; the fix removes the citation and keeps the rule, exactly as for the first five shapes. A refusal *code* this framework
defines and documents itself (an `RF-` number, a bare gate-letter code, a gate name) is not one of these -- it is
this repository's own, versioned vocabulary, not a pointer into another project's private review history;
`supervisor.plans.REFUSAL_RULES`
and `docs/TASK_CONTRACT.md`'s own table (held equal by a test in `tests/test_plans.py`) are what make it safe to
keep. A shipped `CHANGELOG.md` entry for a released version is never rewritten for these three shapes (rewriting
published history is its own, separate decision); only the `## Unreleased` section is scanned for them, the one
part of the file this release still owns.

A seventh shape carries the same pointer in a different notation: a numbered step or phase of a plan that lives
only in a project's planning tree, pinned either to a release (a version followed by "step" and a number) or to
itself ("phase", a number, "step", a number), or named directly by the one fixed phrase this corpus uses for its
own plan -- held by `STEP_PHASE_PLAN`'s own comment, not spelled out again here. A bare "step" or "phase" with a
number but neither a release nor the other number beside it is held only
by inspection, not by this test, because it is this repository's own vocabulary just as often as a citation (see
`STEP_PHASE_PLAN`'s own comment for why); every site this release found, fixed or deliberately left bare, is
listed in the release record instead.

An eighth shape pins the same kind of record to a *date* instead of a version, a round or a filename: a bare
ISO date (`2099-01-15`, never the `T<time>` form a real timestamp carries) sitting within a few words of a noun
that names a record (`review`, `finding`, `decision`, `request`, `ruling`, `rule`, `note`, `plan`, singular or
plural), in either order -- the noun before the date or the date before the noun. Held by `DATE_RECORD` the
same way as the other shapes carrying a project-only pointer, and over the same scope (not the shipped
`CHANGELOG.md` history). A full timestamp (a test fixture's `now_iso()` value, a `g5_date` or similar data
field) is not this shape: it carries a time-of-day, which no record pointer here ever does. The regex itself
knows nothing about "a data value" -- it refuses any bare date within forty characters of the noun regardless
of what holds the date -- so a fixture that ever wrote a bare date beside such a noun (a `note` key next to a
date-only `at` value, say) would be refused the same as a real citation. Nothing in this repository does that
today only because this repository's own stores always write the full timestamp; if one ever wrote a bare date
there, the fix is to write the timestamp the store already writes everywhere else, not to allow-list the site.

A ninth shape names the record not by its filename, its id, its version or its date but by one of its own
*section headings*, quoted in prose ("see \"<heading>\""). Held by `QUOTED_HEADING` and the same question the
bare-filename shape asks: a quoted phrase after a word that points at a place to read is refused when that
phrase occurs nowhere in this repository except at the citing site, and passes when it is a heading of a
document this repository really holds.

The fifth shape the finding names is the project itself: its name, and the nicknames it gives the people and
agents who work in it. A literal name cannot be written down here -- the word list belongs in a local,
out-of-repository file (`SUPERVISOR_PROJECT_TERMS`, gate G1d), never in this repository, on the same rule this
test enforces -- but the *position* a name is used in can be. So the fifth shape is scanned structurally, in two
positions: a named identity credited with a record or an act of judgement (`<Name>'s probe`, `<Name> reviewed
...`), and a named identity standing in the one slot ordinary English never capitalises (`the <Name> project`,
held by `PROJECT_NAME_PHRASE` -- "a project", "the project", "this project" never capitalise the word before
"project", so a capital there is a name or nothing). In this framework an agent is named by its role
(`code_review`, "the reviewer", "the owner"); a nickname in that position is one project's own vocabulary, and
the note attributed to it is a pointer into that project's review records. G1d catches a name only when the
local word list happens to carry it, which is the owner's choice and not this repository's to rely on; this test
holds the structure instead.

The id and path shapes are the ones a word list cannot hold at all: a decision id, an inbox/issue id, a task id
and a record's path are generic patterns every project using this framework's planning convention produces, not
one project's distinctive vocabulary, so G1d catches them only for the few ids a particular local list happens
to name. A plan/review filename is the one of these a word list is not even the right tool for, since it is not
this framework's own vocabulary at all but a fact about one other repository's working tree -- `git ls-files`
already answers it exactly.

Scope: every tracked file in the repository, including this test's own file -- its own illustrative examples are
held by the same shapes as everyone else's text, each one a known row of `BASELINE` below rather than a second,
silent skip -- excluding only `supervisor/template/agents/schemas/` -- the placeholder and sample data a *new*
project fills in with records of its own (a `task_ref` pattern example, sample ids in `samples/*.json`), never a
citation of this repository's own development history. The rest of `supervisor/template/` *is* scanned: starter
content is copied into every new project, so a citation left there propagates out of this repository instead of
staying in it.

Allow-list, stated here and nowhere else:
- the documented neutral task-id convention `T0-<nn>` (docs/TASK_CONTRACT.md, "T0-01 is the convention"; also
  used as sample/fixture data throughout this suite);
- a handful of task ids this framework's own tests construct and consume entirely within themselves, never
  citing a record outside the repository: `T9-90`, `T9-99` (large round numbers used only as "a big id"
  placeholders), `T1-01`, `T1-02`, `T1-03` (arbitrary ids a test makes up for "some task" in its own fixture
  data), `T2-02` (an arbitrary `resolving_task` value one test passes to its own fixture and reads straight
  back);
- a handful of inbox/issue ids the framework's own tests generate and consume entirely within themselves --
  the first and second id a fresh test layout's own code assigns, never a citation of an external record:
  `H-001`, `H-002`, `I-001`, `I-002`;
- for a record's path, `docs/plan/PROJECT_PLAN.md` (the documented path a new project writes its own plan to)
  and `docs/plan/NOTE.md` (one fixture's invented artifact path, written and read inside that test alone);
- for the fifth shape, the words this repository legitimately uses where a name would otherwise stand: the role
  and generic nouns that own a record (`the reviewer's probe`, `the owner's note`), the capitalised nouns it
  names things by (a screen, a language, a library, a tool, a role, a concept), and the function words that
  precede an attribution verb (`already reviewed`, `is approved`). Each list is below. Adding an ordinary noun
  to one of them is a one-line edit; adding a name is not, and is the thing this test refuses.
A real historical citation is never allow-listed; it is fixed by restating the rule or behaviour inline.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import supervisor

REPO_ROOT = Path(supervisor.__file__).resolve().parent.parent
TEMPLATE_SAMPLES = REPO_ROOT / "supervisor" / "template" / "agents" / "schemas"
CHANGELOG = (REPO_ROOT / "CHANGELOG.md").resolve()

# Third-party web assets shipped verbatim: the next upstream version replaces such a file wholesale, so nothing
# in it is this repository's own wording to restate (htmx's own extension header points a reader at htmx's own
# documentation tree). Out of the scan entirely, and bounded by
# `test_vendored_assets_are_only_third_party_web_assets` rather than taken on trust -- see the module docstring.
VENDORED_ASSETS = {"supervisor/ui/static/htmx.min.js", "supervisor/ui/static/htmx-sse.js",
                   "supervisor/ui/static/idiomorph.min.js"}
# The two static assets this repository writes itself, named here only so the exception above cannot grow to
# cover one of them.
OWN_STATIC_ASSETS = {"supervisor/ui/static/live.js", "supervisor/ui/static/style.css"}

# `(?!\[)` excludes a glob character class immediately after the match (`T<n>-0[2-9].yaml`, a fixture's own
# filename pattern, not a task id at all): without it, the digits before the bracket still read as one.
TASK_ID = re.compile(r"\bT\d{1,2}-\d{1,3}(?!\[)(\.[a-z]\d+)*\b")
# The decision/inbox/issue counter is not capped at two digits: a project running long enough fills three digits
# and keeps going, and a decision/inbox id capped at two zero-padded digits once let every id past ninety-nine
# straight through. The id is the pointer regardless of how many digits it carries, so the digit run is
# open-ended now, held to the same three-digit floor (never a two-digit id, which this project's own ids never
# use).
DECISION_ID = re.compile(r"\bD-\d{3,}\b")
INBOX_ISSUE_ID = re.compile(r"\bH-\d{3,}\b|\bOT-\d{3,}\b|\bI-\d{3,}\b")
# A plan or review document's bare filename: held by the shape (any `<name>.md` token this repository does not
# track), not by a list of the names a past review happened to use -- an enumerated list only ever catches the
# names it was written against; the next one escapes by not being on it (exactly what once happened to a
# since-restated filename found cited in `supervisor/conversations.py` while naming no file this worktree's
# own `git ls-files` lists). `MD_TOKEN` finds the token; `TRACKED_BASENAMES` (every tracked file's own basename)
# and `ALLOWED_RUNTIME_MD_NAMES` (below) are the only two ways one is let through.
MD_TOKEN = re.compile(r"\b(?:[\w.\-]+/)*[\w.\-]+\.md\b")
# A record's path, not only its bare filename: this repository tracks no `docs/releases/<release>/...` and no
# `docs/plan/<DOCUMENT>.md` of its own (`git ls-files` has neither), so such a path is a pointer into the
# planning records of the project that commissions this framework's development. `docs/plan/PROJECT_PLAN.md` is
# the one exception and is allow-listed below: it is the documented path a *new* project writes its own plan to.
RECORD_PATH = re.compile(r"docs/(?:releases|reviews)/[\w.\-]+/|docs/plan/([A-Z][\w.\-]*\.md)")

# A review-finding id: a project's own review numbers a specific finding, never defined anywhere in this
# repository. A single capital letter, a hyphen, then digits, and the phase-round forms this corpus also uses
# (a phase letter and number, then a round letter and number, then the finding number) are the shapes a past
# review used, each sometimes carrying a trailing letter (a sub-point of the same numbered finding) or using a
# letter instead of a digit for the finding itself. Which letter stands in front of the hyphen decides nothing:
# every single-letter prefix is the same unfollowable pointer, so all are held, and a comment that once cited
# one in parentheses now says what the thing it described is for instead. A refusal *code* (`RF-\d+`) never
# matches *this* pattern -- the letter before the hyphen is never bare `R` or `C` -- so `FINDING_ID` needs no
# exclusion for it: it is this repository's own documented vocabulary (docs/TASK_CONTRACT.md), not a citation.
# `RELEASE_FINDING_CODE` below is a different pattern and makes no such promise: it reads any `[A-Z]{1,2}-?\d+`
# beside a version, so a refusal code and a release sitting immediately beside each other with no word between
# would be refused with no citation to remove.
# Nothing in this repository is spelled that way today (a refusal code beside its own release always has a word
# between them); a future one that drops the word between is fixed by putting one back, not by allow-listing the
# code -- the same choice this module already makes for `sec` (seconds) and for `P\d+-\d+` (a part number) below.
#
# Two breadths here are wider than the citation they are after. `\bP\d+-\d+[a-z]?\b` matches any
# `P<digits>-<digits>` token, so a part number, a pin label or a port range spelled that way would be refused
# with no citation to remove; and `C-\d+` matches a filename or an identifier built the same way (a fixture
# named after that shape). Both are reworded where they turn up -- spell the number out, or name the fixture
# after what it stands for -- never added to an allow-list, which is how the enumerated-name mistake this module
# already refuses gets back in.
#
# Two more shapes carry the identical pointer and were the guard's own blind spot (a probe of invented samples
# found 21 of 22 shapes passing through unheld): a *two-letter* finding family (two capital letters, a hyphen,
# then digits -- a project's own review growing a second letter once one family's numbers ran long) and a
# *round-number* finding, a single letter immediately followed by a round digit and a second hyphenated number
# -- a project's own "round N, finding M" notation. `RF-` and `OT-` are excluded from the two-letter family
# outright: `RF-\d+` is this repository's own refusal-code prefix (documented in `docs/TASK_CONTRACT.md`) and
# `OT-\d+` is this repository's own owner-task id (`supervisor/owner_tasks.py`, fixture data throughout `tests/`),
# neither a project's review label. A `T` immediately before a digit is excluded from the round-number form for
# the same reason `RELEASE_FINDING_CODE` excludes it elsewhere in this file -- it is this repository's own task-id
# convention -- and a letter-then-hyphen immediately before the match (`(?<![A-Za-z]-)`) is excluded too: a
# character class written the ordinary way (`[A-Z0-9]`, `[a-zA-Z0-9_]`) reads as a literal run of those
# characters, and without this guard the tail of that run is itself a one-letter-plus-round-digit-plus-hyphen-
# plus-digit match, found in `supervisor/boundary.py`, `supervisor/policy.py` and this repository's own template
# config purely as regex syntax, never a citation.
#
# A further round-number variant was this guard's own next blind spot: the plain two-letter family above and
# the single-letter round-number form above were each widened once already, but never combined -- a project's
# round-scoped review label routinely carries *two* letters before the round digit (the family letters the
# two-letter form already holds, immediately followed by the round number the single-letter form already holds,
# both at once). Exactly two letters, never three: a three-letter prefix immediately followed by a digit and a
# hyphen is this repository's own ordinary vocabulary far more often than a citation (an encoding name, a
# fixture id in an unrelated test), so it is left unheld here and inspected by hand instead, the same choice the
# bare-number carve-outs elsewhere in this module already make. The same `RF`/`OT`/`T` exclusions the
# single-letter round-number form already states are stated again here rather than left to that comment to
# cover, since neither prefix letter combination is ever followed by a digit before its own hyphen in this
# repository's documented vocabulary (`RF-\d+`, `OT-\d+`) -- naming them again costs this shape nothing.
FINDING_ID = re.compile(r"\bR-\d+[a-z]?(?:/[a-z])?\b|\bC-\d+[a-z]?\b"
                        r"|\bP\d+-R\d+-[0-9A-Z]+\b|\bP\d+-\d+[a-z]?\b"
                        r"|\b(?!RF-|OT-)[A-Z]{2}-\d{1,3}[a-z]?\b"
                        r"|(?<![A-Za-z]-)\b(?!T\d)[A-Z]\d{1,2}-\d{1,2}[a-z]?\b"
                        r"|(?<![A-Za-z]-)\b(?!RF\d|OT\d|T\d)[A-Z]{2}\d{1,2}-\d{1,3}[a-z]?\b")
# A *bare*, unhyphenated finding code (one of four letters, then one or two digits, then an optional sub-point
# letter) was once exempted here as "this repository's own shorthand for the Nth item of some past pass" -- the
# same blind-spot probe showed that claim does not hold: the
# package, the tests and the test file names in fact carry hundreds of these with nothing in the repository that
# defines what any of them means, each one a pointer into a review round recorded only in a project's own history.
# That exemption is withdrawn; a bare code is held exactly like a hyphenated one. Held to four letters only --
# `F`, `M`, `N`, `R`, the family this corpus actually uses bare -- never `G`: a bare `G<n>` is this repository's
# own gate name (`docs/BOUNDARY.md`'s `G1`-`G7` table), used constantly in prose with no release or finding code
# beside it, and is this repository's own permanent, defined vocabulary rather than transient review debt; folding
# it into this shape would turn every ordinary mention of a gate into a baseline row nothing in this release's plan
# ever removes. `T` immediately before a digit is excluded for the same task-id reason as above.
# `(?<!no )(?<!hit )(?<!press )` excludes the one ordinary technical use this letter set collides with: a
# keyboard key ("no F5", "hit F5", "press F5" -- the browser-refresh key, `docs/runbooks/control_center.md`'s own
# "no F5" among them), never a review finding.
BARE_FINDING_CODE = re.compile(r"(?<!no )(?<!hit )(?<!press )\b(?!T\d)[FMNR]\d{1,2}(?:\([a-z]\)|[a-z])?\b")
# A design-section citation, in any spelling: the section sign (a bare section sign followed by a number, with
# or without a space, with or without a sub-part after a dot), the word form with or without a dot or a space
# before the number, and the ASCII abbreviation with or without a dot or a space -- a numbered section of a
# design document that lives only in a project's own planning tree, none of which is spelled out literally here
# to avoid matching this shape's own pattern. Every spelling is the same pointer and is held the same way: a
# number is followable only where the document it numbers is here, and a design document that commissions this
# framework's development is not.
#
# Two forms are allowed, each because the document really is in this repository, and each held below rather than
# taken on trust:
#  - "plan §<n>" / "the plan's §<n>" / "§<n> of the plan" -- the project-plan template's eight numbered headings,
#    which a *new* project fills in as its own plan (`supervisor/template/docs/plan/PROJECT_PLAN.md`), cited that
#    way by this repository's setup documentation. Held by
#    `test_the_only_section_numbers_this_repository_allows_are_ones_it_defines`.
#  - a flat "section <n>" inside a prose document (`.md`) that numbers that section itself -- a
#    document referring to its own numbered parts, or to the same-numbered part of a sibling document written to
#    the same shape (the skills do both). Never in code: a module has no numbered sections to refer to, so every
#    "section <n>" in a `.py`, `.yaml` or `.toml` file points outside this repository.
#
# The ASCII branch is wider than the citation too: `\bsec\.?\s?\d+` also reads `sec` as the abbreviation for
# seconds, written as the word immediately followed by a bare number (no space or dot needed between them).
# Nothing in this repository spells a duration that way today, and a timeout comment that starts to is reworded
# ("30 seconds", "30s") rather than allow-listed -- there is no document behind such a match to follow, so
# nothing is lost by writing the word out.
DESIGN_SECTION = re.compile(r"§\s?\d+(?:\.\d+)*|(?i:\bsec(?:tions?)?\.?\s?\d+(?:\.\d+)*)")
PLAN_SECTION = re.compile(r"(?i:\bplan'?s?\s+(?:§\s?|sections?\s+)\d+(?:\.\d+)*"
                          r"|(?:§\s?|\bsections?\s+)\d+(?:\.\d+)*\s+of\s+the\s+plan\b)")
PLAN_TEMPLATE = REPO_ROOT / "supervisor" / "template" / "docs" / "plan" / "PROJECT_PLAN.md"
# A flat section number cited inside a prose document that numbers that section itself (a numbered Markdown
# heading, or a numbered clause in the licence). A sub-numbered form (a section number with a dot and a second
# number) is never a self-reference: no document in this repository numbers a sub-section.
PROSE_SUFFIXES = {".md"}
# The one tracked file that numbers its own clauses with no `.md` suffix to match on: scanning every tracked
# text file regardless of suffix means the licence is read for the first time, and its own clause-range phrase
# naming its own numbered terms is a self-reference, not a citation, exactly like a numbered Markdown heading
# -- named here explicitly, by path, rather than by widening `PROSE_SUFFIXES` to a suffix this repository's own
# code and scripts also use, which would start reading an ordinary numbered comment there as a document's own
# heading.
PROSE_NO_SUFFIX_FILES = frozenset({"LICENSE"})
OWN_SECTION_HEADING = re.compile(r"^\s{0,6}#{0,4}\s*(\d+)\.\s", re.M)
FLAT_SECTION = re.compile(r"(?i:\bsections?\s+(\d+)(?:\s*-\s*(\d+))?)(?!\.\d)")
# A project-only planning document named in prose rather than by filename: a hyphenated feature name plus
# "design" ("the <feature>-<aspect> design"), the bare noun used as a definite reference to one (preceded by
# "the", naming either a design or a ruling, never spelled out concretely here to avoid matching this shape's
# own pattern), and a numbered phase or decision of a named plan ("<name> plan phase 3", "phase 3 of the <name>
# plan"). A
# document this repository holds says where something stands, not in what order it was built: it numbers no
# phases and records no decisions, so a phase or decision number of a plan resolves nowhere here even when the
# plan's own subject has a document in `docs/`. Ordinary English about this codebase is not this shape: "by
# design", "a design question", "a design error", and a role's own act of judgement ("their ruling is binding")
# name no document at all. What this cannot hold is a *bare* "<name> plan" with no phase or decision number
# after it: "recovery plan", "project plan" and "the plan" are this framework's own vocabulary, so the noun
# alone says nothing about where the document is, and it is the number hanging off it that makes one a pointer.
DOC_PHRASE = re.compile(r"(?i:\bthe\s+(?:\w+\s+)?(?:design|ruling)(?:'s)?\b"
                        r"|\b[a-z]+-[a-z]+\s+design\b"
                        r"|\b[\w-]+\s+plan(?:'s)?\s+phase\s+\d+"
                        r"|\bphase\s+\d+\s+of\s+the\s+[\w-]+\s+plan\b"
                        r"|(?:\"\"\"|#\s*)rulings?\b)")
# A phrase naming a specific past review round. A release version is how such a review is named, and the shape is
# the version *tied to the review as its subject* -- by a preposition ("review of <version>", "finding on
# <version>"), by a possessive ("<version>'s review"), or by apposition ("review <version> <code>", "the
# <version> review", "<version> round <n>", "<version>, a trial finding", "<version>, second round"), none
# spelled out with a real-looking version here to avoid matching this shape's own pattern. The same words tied to
# a version as a *time* instead ("a review recorded before <version>", "a review from before <version>") are
# this framework's own behaviour, stated against the release that introduced it, and are not this shape. Also
# held: a round-scoped phrase with no version ("round-<n> review"), a round pinned to a finding code or an
# ordinal sub-point ("round-<n> <code>", "round <n> #<m>"), a numbered probe of a past pass ("probe <code>"),
# and the one-off phrase this file uses for its own kind of review -- while a bare "round <n>" with nothing
# pinning it to a specific past review is this repository's own generic vocabulary for "the Nth review pass on
# one task" and is not this shape.
#
# One alternative reaches past the citation: `<version>[,:] <word> (review|round|finding|probe)` also matches a
# sentence that names one of this framework's own shipped parts after the release that shipped it, when that
# part's name happens to end in one of those four nouns (a version, a comma, then a shipped part whose own name
# ends in "review-rounds plugin"). The scanned `## Unreleased` section is where such a sentence would be
# written, so the fix is to put the version somewhere else in the sentence ("the review-rounds plugin, shipped
# in <version>, ...") rather than to carve the name out: a carve-out would also let through the citation this
# alternative exists to catch.
_V = r"\d+\.\d+\.\d+(?:\.\d+)?"
# The one fixed, version-less phrase this corpus once used for its own kind of review is built from two
# fragments rather than written whole, so this pattern's own source is not itself an instance of the shape it
# holds -- `re.escape` turns the joined phrase back into the identical literal match at compile time.
_ONE_OFF_REVIEW_PHRASE = "the framework" + " review"
NAMED_REVIEW = re.compile(
    r"(?i:(?:release\s+)?reviews?\s+(?:of\s+|on\s+)?" + _V
    + r"|findings?\s+(?:of|on|in)\s+" + _V
    + r"|" + _V + r"'s\s+(?:own\s+)?(?:review|round|finding|probe)"
    + r"|" + _V + r"\s+review\b"
    + r"|" + _V + r"\s*,?\s*\bround[- ]?\d+\s+review"
    + r"|" + _V + r"\s*[,:]\s*(?:an?\s+)?[\w-]*\s*\b(?:review|round|finding|probe)s?\b"
    + r"|" + _V + r"\s*,?\s*\bround[- ]?\d+\b"
    + r"|\bround[- ]?\d+\s+review"
    + r"|\bround[- ]?\d+\s+F\d+\b"
    + r"|\bround[- ]?\d+\s*#\d+\b"
    + r"|\bprobes?\s+[a-z]\d+\b"
    + r"|" + re.escape(_ONE_OFF_REVIEW_PHRASE)
    # Two more forms carry the identical "a specific past round" pointer without a version at all: an ordinal
    # word standing in for the round number (an ordinal before "review round", held only when no ordinal pins
    # it to one specific pass -- a bare "review round" alone is this repository's own generic vocabulary) and a
    # round number used possessively (a round number's own apostrophe-s, naming a finding or standing alone)
    # rather than as the subject of "review"/"F<n>"/"#<n>" the existing alternatives above already read. Both
    # were the same blind-spot probe's own remaining gap.
    + r"|\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\s+review\s+round\b"
    + r"|\bround[- ]?\d+'s\b)"
)
# A twelfth shape names the project itself in prose rather than by a word G1d's own local list would have to
# name: "the" followed by a capitalised phrase (one or two Title-Case words) immediately before "project" (never
# spelled out with an invented name here, to avoid matching this shape's own pattern). The leading "the" is
# load-bearing, not decorative: countless lines in this
# repository start a sentence or a docstring with an ordinary capitalised word followed somewhere by the literal
# word "project" ("Nothing project-specific ...", "Two project Layouts ...", "Untitled project"), and without an
# anchor those would all be misread as a name; "the <Name> project" is the one English construction that only a
# real proper noun fills the middle of. A capitalised noun this repository already names itself by
# (`ALLOWED_PROPER_POSSESSIVES`, the same set `PROPER_POSSESSIVE` above checks) is not a nickname either ("every
# Supervisor project").
PROJECT_NAME_PHRASE = re.compile(r"\b[Tt]he\s+([A-Z][a-zA-Z]+(?:\s[A-Z][a-zA-Z]+)?)\s+project\b")
# A finding code pinned to a release, in any word order and any spelling the code and the release happen to
# sit next to each other in -- not only adjacent (the version immediately before or after the bare code, with or
# without parentheses) but with a sub-point letter in parentheses between the code and the version, or the two
# split across a line break inside the same parenthetical: the review of that release is what numbered
# the finding, so the code can only be resolved inside a review document that lives in a project's own history.
# Held by proximity, not by one adjacency or spelling, the way `DATE_RECORD` above holds a date beside a record
# noun -- scanned over the whole file's text, not line by line, with the code and the version allowed up to forty
# characters apart in either order -- because the citation decides nothing about which side it sits on, how it is
# punctuated, or whether a line break falls between the two; holding one adjacency only is how first twenty, then
# eight more, of these survived a sweep that reported the shape clean.
#
# A *bare, unhyphenated* code with a release beside it matches here too, through `_FINDING_CODE`'s
# optional hyphen (`-?`) -- this is no longer the special case it once was: `BARE_FINDING_CODE` above already holds
# a bare `F`/`M`/`N`/`R` code with or without a version nearby, so this branch is redundant with it exactly when
# the code is one of those four letters, and is still the only thing holding a bare code pinned to a version in
# every *other* letter. The exemption this paragraph once gave a bare code with no release beside
# it -- "this repository's own shorthand, naming no document at all" -- is withdrawn (see `BARE_FINDING_CODE`'s own
# comment); nothing here waves one through unheld any more. The *hyphenated* families are a different thing and are
# held by `FINDING_ID` above with no release needed: a single-letter-prefixed hyphenated id is how a review
# document numbers a finding regardless of which letter it uses, so the hyphen, not the letter, is the line.
#
# A forty-character window over whole-file text does not know a sentence from two unrelated ones sitting next to
# it, so it needs three narrower guards the tight, single-spelling version this shape replaced did not:
#  - This repository's own gate names (`G1`-`G7`, every one defined by `docs/BOUNDARY.md`'s own gate table) share
#    a spelling with a project's own release-review labels, so a bare gate name beside a version reads as a gate
#    to anyone who follows it and a citation to this scanner unless something tells them apart. The table's own
#    purpose is pairing a gate with the release that introduced or changed it, but only in
#    the handful of places that actually define, run or document the gates: the table itself, the contract that
#    describes what each gate checks, the CI workflow the gates run as, the release skill's own checklist, gate
#    G5's installed-package proof and its test, and the gate module's own docstring (`GATE_DEFINING_FILES`).
#    `GATE_NAMES` is read from the table (`test_gate_names_are_the_table_this_repository_really_defines` holds it
#    equal to what the table defines, so the set cannot silently grow past it); `GATE_DEFINING_FILES` is held to
#    the files this repository still tracks (`test_gate_self_reference_files_are_still_tracked`) and to every
#    legitimate pairing actually being inside one of them (`test_gate_self_reference_is_scoped_to_where_the_gates_are_actually_defined`).
#    `_is_gate_self_reference` skips a match only when the citing file is one of those and every code in it (a
#    slash-chain included) is a member of `GATE_NAMES` with nothing but an optional sub-point letter attached --
#    the identical spelling anywhere else in `supervisor/`, the documentation or a test's prose (where the 20
#    citations this shape was built to catch all sat) is still held, never waved through by spelling alone.
#  - `T` immediately followed by a hyphen-or-digit (`T0-13`, `T-01`) is excluded outright: `T<n>` and `T0-<nn>`
#    are this repository's own task-id convention (`TASK_ID`, `ALLOWED_TASK_IDS` above), used constantly as
#    fixture and illustrative data throughout `tests/`, and no real citation in this corpus has ever used `T` as
#    its finding-code letter (the family seen in practice is `F`, `G`, `M`, `N`, `R` bare). Excluding one
#    already-spoken-for letter is not the enumerated-name mistake this module refuses elsewhere -- the letter, not
#    a string, is what is excluded, and it is excluded everywhere, not only at the sites a sweep happened to find.
#  - The version side never matches inside a longer run of dot-separated numbers (`(?<!\d\.)` before it, `(?!\.\d)`
#    after): a four-part address reads as a three-part version on any three consecutive
#    octets without this guard, and such addresses are routine fixture data in `tests/test_boundary.py` and
#    `tests/test_migrations_plugin_config_sections.py`. No version in this repository's own history has ever had a
#    fourth segment either, so the guard costs this shape nothing it needs.
#
# `[A-Z]{1,2}-?\d+` also matches a refusal code beside a version, with nothing in the shape to tell the
# two apart -- a refusal code immediately beside its own release's version, with no word between, would be
# refused with no citation to remove. No site in this repository is spelled that way today (a refusal code
# beside its own release always has a word between them, e.g. the sentence just given); a future one that drops
# the word between is fixed by putting one back, the same choice this module
# makes for `sec` (seconds) and `P\d+-\d+` (a part number) elsewhere in this file, never by allow-listing the code.
_FINDING_CODE = (r"\b(?!T-?\d)[A-Z]{1,2}-?\d+(?:\([a-z]\)|[a-z])?"
                 r"(?:/[A-Z]{1,2}-?\d+(?:\([a-z]\)|[a-z])?)*(?![A-Za-z0-9])")
_RELEASE_VERSION = r"(?<!\d\.)\d+\.\d+\.\d+(?!\.\d)"
RELEASE_FINDING_CODE = re.compile(
    r"(?P<code1>" + _FINDING_CODE + r")[\s\S]{0,40}?\b" + _RELEASE_VERSION + r"\b"
    r"|\b" + _RELEASE_VERSION + r"\b(?:'s)?[\s\S]{0,40}?(?P<code2>" + _FINDING_CODE + r")"
)
GATE_TABLE = (REPO_ROOT / "docs" / "BOUNDARY.md")
GATE_NAMES = set(re.findall(r"\*\*G(\d+)\*\*", GATE_TABLE.read_text(encoding="utf-8")))
GATE_NAMES = {f"G{n}" for n in GATE_NAMES}
_GATE_CODE = re.compile(r"^(G\d+)(\([a-z]\)|[a-z])?$")
# The only places a gate name beside a version is this repository's own already-public history rather than a
# citation: the gate table itself, the contract row that describes what each gate checks, the CI workflow the
# gates run as, the release skill's own gate checklist, gate G5's installed-package proof and its test, and the
# boundary module's own docstring (gate G1's home). Held to the files this repository still tracks by
# `test_gate_self_reference_files_are_still_tracked`, and to every pairing this corpus actually has being inside
# one of them by `test_gate_self_reference_is_scoped_to_where_the_gates_are_actually_defined` -- not trusted by
# the file list alone.
GATE_DEFINING_FILES = frozenset({
    "docs/BOUNDARY.md",
    "docs/TASK_CONTRACT.md",
    ".github/workflows/ci.yml",
    ".claude/skills/framework-release/SKILL.md",
    "tools/ci_installed_plugin.py",
    "tests/test_ci_installed_plugin.py",
    "supervisor/boundary.py",
})
# The other side of that exclusion is held by shape, not by this list: every file this repository tracks and
# `GATE_DEFINING_FILES` does not name must be refused, which is what
# `test_gate_self_reference_is_scoped_to_where_the_gates_are_actually_defined` asserts over `git ls-files` --
# so no module, document, test or `CHANGELOG.md` section can sit outside both families and go unheld. This list
# is the evidence beside that shape, not a substitute for it: the files that really carried a gate name beside a
# version before this release restated them, each one held to be a path this repository still tracks and still
# outside the gates' own home (`test_gate_self_reference_samples_are_tracked_paths_outside_the_gates_own_home`).
# A path no file here has would prove nothing about the module it misnames, and a path belonging to a document
# that lives outside this repository would itself be the pointer this module refuses.
GATE_NON_DEFINING_SAMPLES = (
    "supervisor/models/task.py", "supervisor/packets.py", "supervisor/verify.py",
    "supervisor/tasks.py", "supervisor/gate.py", "supervisor/escalation.py", "supervisor/loop.py",
    "tests/test_plans.py", "docs/PLUGIN_API.md",
)


def _is_gate_self_reference(code_text: str, rel_path: str) -> bool:
    """True when `rel_path` is one of `GATE_DEFINING_FILES` and every code in `code_text` (a slash-chain
    included) names a gate this repository's own `docs/BOUNDARY.md` table really defines, with nothing but an
    optional sub-point letter attached -- the structural exclusion `RELEASE_FINDING_CODE`'s own comment explains.
    The identical spelling in any other file is not a self-reference: it is held exactly as any other finding
    code pinned to a release, which is why `GATE_NAMES` by itself was never enough to decide this."""
    if rel_path not in GATE_DEFINING_FILES:
        return False
    for part in code_text.split("/"):
        m = _GATE_CODE.match(part)
        if not m or m.group(1) not in GATE_NAMES:
            return False
    return True

# A numbered step or phase of a plan that lives only in a project's planning tree, held in the three forms a
# document cannot resolve on its own: a step or phase pinned to a release (a version followed by "step" and a
# number, or by "'s step" and a number -- the review that shipped that release numbered it, never a document in
# this repository), a phase-and-step combination ("phase", a number, "step", a number -- the plan's own
# two-level numbering, which no document here explains), and the phrase naming that plan directly by the one
# fixed wording this corpus uses. A *bare* "step" or "phase" with a number but neither a release
# nor the other number beside it is this repository's own vocabulary just as often as it is a citation -- a
# test's own fixture string, a comment numbering that test's own actions, this repository's own task-phase field,
# or a step genuinely defined by a document this repository holds (a skill's own numbered list, a sibling skill's
# matching section and step, `tools/ci_package.py`'s own `_step(n, ...)`) -- so a bare number is fixed by
# inspection, never matched here; every site this release found, held or not, is listed in the record.
#
# The inspection sweep that finds those bare sites must itself look past this regex's own spelling: a hyphen or
# underscore joins the word to the number as tightly as a space does ("a pre-step-15 writer", "the phase-2
# facade"), and the pointer is found in a path or an identifier exactly as often as in prose (a test file named
# `test_step15_...py`, a test function named `..._phase_4_...`). None of those four positions is a shape this
# module can hold mechanically without reopening the same false-positive hole the bare-number carve-out above
# already refuses (a filename or identifier containing a small integer is this repository's own vocabulary far
# more often than a citation), so each is swept and classified by hand; the full list, fixed or carved out, is in
# the release record rather than left for the next round to find by hand again.
STEP_PHASE_PLAN = re.compile(
    r"(?i:" + _V + r"(?:'s)?\s+steps?\s+\d+"
    r"|\bsteps?\s+\d+(?:-\d+)?\s+of\s+" + _V + r"\b"
    r"|\bphase\s+\d+\s+steps?\s+\d+"
    r"|\border of work\b)"
)

# An eighth shape: a project-only record pinned to a bare date rather than to a version, a round or a filename.
# `DATE_NOUN` is the small, closed set of record nouns a date pins down ("review", "finding", "decision",
# "request", "ruling", "rule", "note", "plan"); `DATE_RECORD` holds a bare `YYYY-MM-DD` date within a few words
# of one, in either order, and excludes a full timestamp (`(?!T\d)`: a real one always carries a time-of-day,
# which no record pointer here does) and a date that is part of a filename token (`notes.txt`, not the record
# noun "notes") rather than beside one. The gap between the date and the noun is bounded by characters, not
# words, so it tolerates the pointer sitting across a line break -- the noun on one line, its date on the next
# -- without also reaching across an unrelated date and noun several sentences apart.
DATE_NOUN = r"(?:review|finding|findings|decision|decisions|request|requests|ruling|rulings|rule|rules|note|notes|plan|plans)"
DATE_NOT_FILENAME = r"(?!\.[a-z]{2,4}\b)"
DATE_RECORD = re.compile(
    r"(?i:\b" + DATE_NOUN + r"\b" + DATE_NOT_FILENAME + r"[\s\S]{0,40}\d{4}-\d{2}-\d{2}\b(?!T\d)"
    r"|\d{4}-\d{2}-\d{2}\b(?!T\d)[\s\S]{0,40}\b" + DATE_NOUN + r"\b" + DATE_NOT_FILENAME + r")"
)

# A ninth shape cites a document by one of its own section headings instead of by its filename, its id or its
# date: a quoted phrase after a word that points at a place to read ("see", "under", "per", "named", "headed",
# "titled", "section", "in"). It is held by the same question the bare-filename shape asks -- "is that text
# anywhere in this repository?" -- and not by a list of headings: `QUOTED_HEADING` finds the quoted phrase and
# `_scan` refuses it only when it occurs nowhere in the repository but at the citing site itself. A heading of a
# document this repository really holds therefore passes untouched ("under \"Recovery plan refusal codes\" in
# docs/TASK_CONTRACT.md", "under \"Needs your attention\"", a heading of a sibling document), while a heading
# that exists only in a project's own release record resolves nowhere and is refused.
#
# The phrase must carry an internal space: a single quoted token in code is a string literal being compared,
# matched or logged far more often than a citation (`for tid in "ABCDEFG"`, `is not named "delivery"`), and a
# section heading is prose. That bound is why no allow-list is needed here; a one-word heading cited this way is
# the shape's known blind spot, and is fixed by inspection like the other bare notations above.
#
# `in` is the widest of the eight trigger words -- it precedes a multi-word quoted phrase after almost any verb,
# not only one that points at a place to read -- so a multi-word string literal logged or asserted right after
# "in" (with no document behind it) would be refused the same as a real heading citation. No site in this
# repository is spelled that way today, by the internal-space bound above and by this repository's own style of
# quoting a short code literal, not a sentence, after "in"; a future one is fixed by rewording the sentence so the
# quoted phrase does not immediately follow "in", not by narrowing the trigger word, which would also narrow the
# citations it is here to catch ("in \"Needs your attention\"" is exactly how this repository's own documentation
# points at a heading).
QUOTED_HEADING = re.compile(
    r"(?i:\b(?:see|under|per|in|named|headed|titled|sections?)\s+\"([A-Za-z][^\"\n]*\s[^\"\n]{2,70})\")"
)

# A tenth shape names a document by neither its filename, its id, its date nor a quoted heading, but by a bare,
# all-caps, underscore-joined word of its own sitting next to a word that points at a document, the trigger
# word coming either before it (listed, under, per, named, titled) or after it (document, doc, section, note,
# record); no real instance spelled out here to avoid matching this shape's own pattern. `MD_TOKEN` cannot
# hold this: there is no `.md` suffix to find. Held the same way as the bare-filename shape -- "does this
# repository track a file whose own name is this word?" -- `DOC_NAME_BARE` finds the token beside its trigger
# word and `_scan` refuses it unless its upper-cased form is the stem of a file this repository really tracks
# (`TRACKED_STEMS`) or is one of the same small, invented placeholders `ALLOWED_MD_PLACEHOLDERS` already allows
# (stripped of their suffix). The trigger words are the same reading-direction pair `QUOTED_HEADING` uses ("see",
# "under", "per", "listed in", "named", "titled" before the word; "document", "doc", "section", "note", "record"
# after it) so an ordinary multi-segment constant used as code is not this shape, since no trigger word sits
# immediately beside it this way anywhere in this repository's own source.
# `(?!\.\w)` keeps this shape to a name with *no* suffix: "see HUMAN_INBOX.md" is `MD_TOKEN`'s citation, not this
# one, and without the guard this shape would also report the word before the dot.
DOC_NAME_BARE = re.compile(
    r"\b(?:see|under|per|listed in|named|titled)\s+(?:the\s+)?([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\b(?!\.\w)"
    r"|\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\b(?!\.\w)\s+(?:document|doc|section|note|record)\b"
)

# An eleventh shape is a path or an address naming a particular workstation or a particular person rather than
# this repository's own tree: an absolute path rooted the way a contributor's own checkout is ("cloned to
# E:\Work\Framework", "/home/avery/repo", "/Users/avery/repo") and an email address reached for by name ("ask
# avery@example.org", "contact pat@example.org"). Both are held by the same trigger-word proximity every bare
# notation above uses, not by the bare shape alone: a Windows drive letter or a `/home/<user>` path is routine
# fixture data throughout `tests/test_boundary.py` and the adapters (a path *slot* being validated, not a
# contributor's own machine), and an `@`-address is routine fixture data for a login or notification feature: it
# is the verb naming a *place to reach something or someone* ("cloned to", "checked out at/to", "lives at/in",
# "installed at/in", "on this/my/your machine/workstation/laptop" for the path; "ask", "contact", "mail", "e-mail",
# "reach" for the address) that turns an ordinary path or address into a pointer at one contributor's own
# workstation or inbox, never the shape of the string by itself. Run over every tracked file this repository
# holds *outside* `tests/` -- `supervisor/`, `docs/`, `packages/`, the workflows, the root files -- the same
# `_scan` loop as every other shape here, not only `supervisor/` and not only `packages/`, because a workstation
# path or a personal address left in a document or a plugin package is the same pointer wherever it sits. `tests/`
# alone is out, and for the same reason `MD_TOKEN` already excuses it: `tests/test_boundary.py`'s own G1b/G1d
# fixtures invent exactly this shape ("ask jane.doe@acme-corp.com", "# mail noreply@example.org") to prove a
# *different*, pre-existing gate holds it -- not a citation of a contributor's own workstation or inbox, and
# holding "a fixture that proves another gate works" here would be the enumerated-list mistake in reverse.
WORKSTATION_PATH = re.compile(
    r"(?i:\b(?:cloned to|checked out (?:at|to)|lives?\s+(?:at|in)|installed (?:at|in)|"
    r"on (?:this|my|your)\s+(?:machine|workstation|laptop))\s+"
    r"(?:[A-Z]:[\\/][\w.\\/ -]+|/home/[a-z][\w./-]*|/Users/[A-Za-z][\w./-]*))"
)
PERSONAL_CONTACT = re.compile(
    r"(?i:\b(?:ask|contact|mail|e-?mail|reach)\s+([\w.+-]+@[\w-]+(?:\.[\w-]+)+))"
)

# The fifth shape: a named identity credited with a record or an act of judgement. Three positions a name is
# used in, each read as "whoever owns this must be a role or a thing this repository names, never a nickname".
# The attribution verbs are the review and approval ones only: "raised", "probed" and "flagged" are this
# codebase's ordinary words for an exception or a diagnosis, and say nothing about who judged anything.
RECORD_OWNER = re.compile(r"\b([\w-]+)'s\s+(?:probe|probes|review|reviews|round|rounds|finding|findings|"
                          r"question|questions|note|notes|ruling|rulings|report|reports)\b")
PROPER_POSSESSIVE = re.compile(r"\b([A-Z][a-z]{2,})'s\b")
ATTRIBUTION = re.compile(r"\b([\w-]+)\s+(?:reviewed|reviewing|approved|approves)\b")

# The only ids this test treats as the framework's own neutral examples, never another project's history.
ALLOWED_TASK_IDS = {"T9-90", "T9-99", "T1-01", "T1-02", "T1-03", "T2-02"}
# `DECISION_ID`/`INBOX_ISSUE_ID` widened past two digits to hold a real citation above ninety-nine; the same
# widening also newly matches a round, obviously-invented number a test already uses as its
# own throwaway fixture data (a decision or inbox/issue record the test creates, reads back and discards entirely
# within itself, never a citation of a record this repository holds) -- `H-999`/`H-777`/`H-901`/`I-999`/`I-500`
# (`tests/test_review_ui.py`, `test_hook_contracts.py`, `test_inbox.py`, `test_inbox_ui.py`, `test_render_safety.py`,
# `test_plugin_inbox.py`, `test_issue_resolve.py`, `test_cli_job_tag.py`) and `D-900`/`D-901`
# (`test_run_dir_artifacts.py`, `test_owner_decisions_and_contracts.py`, `test_acceptance_survives_replay.py`,
# `test_state_commits.py`, `test_migrations_plugin_config_sections.py`, `test_yaml_writers.py`).
ALLOWED_INBOX_ISSUE_IDS = {"H-001", "H-002", "I-001", "I-002", "H-999", "H-777", "H-901", "I-999", "I-500"}
# D-001 is the documented generic naming convention for a *new* project's own first decision record
# (`D-001-project-setup.md`, named that way in the setup skill and the interview doc for any project adopting
# the framework) -- never a citation of this repository's own D-001.
ALLOWED_DECISION_IDS = {"D-001", "D-900", "D-901"}
# Three algorithm names and a paper size fit `FINDING_ID`'s two-letter-hyphen-digits and single-letter-digit-
# hyphen-digits shapes by accident -- this repository's own ordinary vocabulary, never a citation. Freed by the
# literal, not by widening either shape: the shape still holds every other member of its own family (the nine
# invented controls `tests/test_commit_message_check.py` holds for exactly this reason).
ALLOWED_FINDING_ID_LITERALS = {"HS-256", "RS-256", "ES-256", "A4-10"}
# A pull-request reference: any digit run after `PR-` is this repository's own ordinary vocabulary regardless of
# its value, so the next pull request is never caught by surprise. A prefix check, not a widened shape -- `PR-`
# is excluded from `FINDING_ID`'s two-letter family the same way `RF-`/`OT-` already are, just checked here
# instead of inside the pattern, since it is this project-commissioning repository's own release process that
# writes "PR-<n>", not a shape every two-letter prefix shares.
FINDING_ID_SAFE_PREFIXES = ("PR-",)


def _is_allowed_finding_id(token: str) -> bool:
    return token in ALLOWED_FINDING_ID_LITERALS or token.startswith(FINDING_ID_SAFE_PREFIXES)


# `docs/plan/` documents a *new* project creates for itself, or a test's own invented artifact path: the
# documented plan path (the setup skill, the interview doc and the template all name it) and one fixture's
# stand-in document name, written and read inside that test alone.
ALLOWED_RECORD_PATHS = {"PROJECT_PLAN.md", "NOTE.md"}
# The bare filenames this framework's own code writes as a run's output -- a literal path component under
# `supervisor/handoff.py`, `loop.py`, `conversations.py`, `render.py` or an adapter, or under `examples/`, where
# the reference plugin writes the projection it declares -- and so never a citation of another project's document
# even though no such file is ever committed here (it lives only in a project's own `state/`/`runs/` tree). Held
# equal to what that code actually writes by `test_runtime_md_names_are_still_the_ones_the_package_writes`, so a
# name added here without a matching write site (or removed from the code without being removed here) fails.
ALLOWED_RUNTIME_MD_NAMES = {"HANDOFF.md", "OWNER_NOTE.md", "STATE.md", "TASKS.md", "ISSUES.md", "DECISIONS.md",
                            "HUMAN_INBOX.md", "OWNER_TASKS.md", "REFERENCE.md", "prompt.md", "followup_prompt.md",
                            "summary.md"}
# The roots whose own code may write one of those names: the package, and the example plugin that ships with it.
RUNTIME_WRITE_ROOTS = ("supervisor", "examples")
# An invented, illustrative filename a docstring or a documentation table uses to show a legal artifact path or
# a plugin-declared projection path -- never a citation, the same reasoning `NAMED_REVIEW`'s invented versions
# and `DOC_PHRASE`'s invented document name already rest on. Each is the *one* name this repository's own
# documentation and code agree on for that illustration (`supervisor/plans.py` and `docs/TASK_CONTRACT.md` both
# use "Final Report.md"; `docs/FRAMEWORK_VS_PLUGIN.md` and `docs/TASK_CONTRACT.md`'s `projection` row both use
# "WEEKLY.md"; `docs/SETUP_INTERVIEW.md` and the setup skill both use "D-001-project-setup.md" for a *new*
# project's own first decision record, the filename form of `ALLOWED_DECISION_IDS`'s "D-001"), not a private,
# per-site invention -- a test file's own one-off fixture name (`D-1.md`, `zorblax_notes.md`, ...) is a different
# thing entirely and is why this check does not run over `tests/` at all (see `is_test_file` below).
ALLOWED_MD_PLACEHOLDERS = {"x.md", "Report.md", "report.md", "WEEKLY.md", "D-001-project-setup.md"}
# `DOC_NAME_BARE`'s own trusted set, built once `TRACKED_BASENAMES` exists below: every tracked file's own stem,
# upper-cased, so a bare all-caps word that really is this repository's own file (`BOUNDARY` for
# `docs/BOUNDARY.md`) passes the same way a `.md`-suffixed citation does -- plus the invented placeholders above,
# stripped of their suffix, for the same one-off fixture and illustration uses they already cover.
ALLOWED_DOC_NAME_STEMS = {Path(name).stem.upper() for name in ALLOWED_MD_PLACEHOLDERS}

# Who may own a record here: a role, or the generic noun of the thing that produced it. A review finding this
# repository's own history recorded is written as a bare letter-and-digit code, a plain ordinal, or a
# one-letter placeholder for "some reviewer" -- this repository's own CHANGELOG holds those rounds,
# and a single letter names nobody, so neither is a pointer out of this repository.
ALLOWED_RECORD_OWNERS = {"check", "host", "one", "owner", "pass", "plan", "project", "producer", "release",
                         "review", "reviewer", "role", "round", "rule", "ruamel", "task", "worker"}
FINDING_NUMBER = re.compile(r"^(?:[A-Z]|[A-Z]-?\d+|\d+)$")
# Capitalised nouns this repository names things by: a screen, a language, a library, a vendor or model, a role,
# a concept. Never a person and never an agent's nickname.
ALLOWED_PROPER_POSSESSIVES = {"Architect", "Cancellation", "Center", "Claude", "Code", "Codex", "Console",
                             "Discovery", "Fable", "Hold", "Object", "Ollama", "Overview", "Owner", "Parity",
                             "Python", "Roadmap", "Starlette", "Supervisor", "Today"}
# What may stand in front of an attribution verb: a function word, or a role or generic noun (compared lowercase).
ALLOWED_ATTRIBUTION_SUBJECTS = {"a", "actually", "already", "an", "and", "are", "as", "be", "been", "def",
                                "digest", "each", "ever", "exact", "file", "from", "had", "has", "have",
                                "independently", "is", "it", "item", "maintainers", "never", "no", "once", "or",
                                "owner", "reviewer", "role", "skill", "that", "the", "this", "was", "were",
                                "who", "you"}


def _is_allowed_task_id(match_text: str) -> bool:
    base = match_text.split(".")[0]
    return base.startswith("T0-") or match_text in ALLOWED_TASK_IDS or base in ALLOWED_TASK_IDS


def _is_text_file(p: Path) -> bool:
    """Whether a tracked file counts as text for this scan -- not by an enumerated suffix list (a list of
    allowed suffixes can always miss the next one a script, a workflow file or a fixture happens to use, which
    is exactly how a shell script, a batch file and a PowerShell script all once walked straight through), but
    by the same question `_scan` already asks when it reads a file's own contents: does it decode as UTF-8, and
    does it carry no embedded NUL byte (the one thing a text decoder can accept but a real text file never
    contains, the usual mark of a binary asset that happens to decode anyway). A file that fails either check is
    skipped the same way a file `_scan` could not decode already was; nothing here is excluded by suffix."""
    try:
        data = p.read_bytes()
    except OSError:
        return False
    if b"\x00" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


# Two `.tsv` fixtures are this guard's own debt ledgers, not prose or code: scanning them would have them
# report their own enumerated rows as fresh hits against themselves, the same risk `TEXT_SUFFIXES` once avoided
# by never reading a `.tsv` suffix at all. Named out explicitly, by path (built the same way `BASELINE_PATH` and
# `PACKAGE_AREA_FINDING_CODE_EXCEPTIONS_PATH` below build the identical paths, defined here rather than after
# them so `_repo_files` below has no forward reference), the same way `VENDORED_ASSETS` and `TEMPLATE_SAMPLES`
# already are -- not by suffix, which would also exclude a real `.tsv` citation elsewhere.
NON_TEXT_LEDGERS = frozenset({
    REPO_ROOT / "tests" / "data" / "project_reference_baseline.tsv",
    REPO_ROOT / "tests" / "data" / "package_area_finding_code_exceptions.tsv",
})


def _repo_files() -> list[Path]:
    out = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files"], capture_output=True, text=True, check=True)
    files = []
    for rel in out.stdout.splitlines():
        if not rel or rel in VENDORED_ASSETS:
            continue
        p = REPO_ROOT / rel
        if TEMPLATE_SAMPLES in p.parents:
            continue
        if "__pycache__" in p.parts:
            continue
        if p in NON_TEXT_LEDGERS:
            continue
        if p.is_file() and _is_text_file(p):
            files.append(p)
    return files


def _tracked_paths() -> set[str]:
    """Every tracked file's own repository-relative path, the fact `VENDORED_ASSETS` is checked against."""
    out = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files"], capture_output=True, text=True, check=True)
    return {rel for rel in out.stdout.splitlines() if rel}


def _tracked_basenames() -> set[str]:
    """Every tracked file's own basename, regardless of suffix or location -- the fact `MD_TOKEN` checks an
    `<name>.md` citation against, instead of an enumerated list of the names a past review happened to use."""
    out = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files"], capture_output=True, text=True, check=True)
    return {Path(rel).name for rel in out.stdout.splitlines() if rel}


TRACKED_BASENAMES = _tracked_basenames()
TRACKED_STEMS = {Path(name).stem.upper() for name in TRACKED_BASENAMES}

# This release widened five shapes at once (two-letter finding families, round-number findings, a bare finding
# code, an id past ninety-nine, a document named with no file suffix) and, in the same change, ran two more
# (a workstation path, a personal address) over the whole repository for the first time, plus two further forms
# of the pre-existing `NAMED_REVIEW` shape (an ordinal naming a round, a round's own possessive) the same probe
# counted as the same kind of gap, and stopped excusing this test's own file from the scan. A shape that wide,
# scanned that widely, does not land clean: the occurrences it newly catches are enumerated here, by file, line
# and the exact matched text, rather than silently exempted a second time -- the mistake this same module already
# refuses for a bare finding code. `BASELINE` is a debt list, not an allow-list: `_scan` still reports every one
# of these in the record this release writes, and refuses anything *not* already here, so a new occurrence
# introduced after this file was written still fails the suite. A large share of the rows are this file's own
# illustrative text (its docstrings and comments necessarily write out the shapes they describe, and its own
# regression fixture necessarily writes out matching sample text) -- held by row, the same way as every other
# file's debt, now that nothing skips this file. The baseline only ever shrinks -- a later change that restates
# one of these rows in plain English, or rewords one of this file's own examples out of the shape it illustrates,
# deletes that row, never edits or replaces it -- and
# `test_the_project_reference_baseline_cannot_grow_past_what_this_release_found` is what makes a row *added*
# instead of removed a failure here rather than something only a reviewer might notice.
BASELINE_PATH = REPO_ROOT / "tests" / "data" / "project_reference_baseline.tsv"
# The exact row count this release found and enumerated (counted once each `BASELINE`'s own set collapses a key
# the file lists more than once); the baseline file may now only shrink past it. Shrunk from 455 across three
# later changes: 328 once `supervisor/` and `packages/` restated their own citations inline, 174 once `tests/`
# did the same, 0 once this guard's own illustrative file stopped writing out the shapes it describes (the
# technique `test_commit_message_check.py` already used for its own sample ids, applied here too) and the small,
# named set of package-area non-citations moved to `PACKAGE_AREA_FINDING_CODE_EXCEPTIONS` below, which the main
# scan now also consults instead of carrying the same rows as a second, separate debt list.
BASELINE_MAX_ROWS = 0


def _load_baseline() -> set[tuple[str, int, str]]:
    if not BASELINE_PATH.exists():
        return set()
    rows = set()
    for raw in BASELINE_PATH.read_text(encoding="utf-8").splitlines():
        if not raw:
            continue
        path, no, token = raw.split("\t", 2)
        rows.add((path, int(no), token))
    return rows


BASELINE = _load_baseline()

# The package (`supervisor/`) and the packages folder (`packages/`) once carried hundreds of review-finding
# citations -- a hyphenated id and a bare code -- exempted as debt; both areas now restate every one inline
# instead, so the only matches left standing there (and anywhere else this scan runs) are a small, named set
# that were never a citation to begin with: an SVG path's own "moveto" command, read by the bare-code shape as a
# letter plus digits, and a keyboard refresh key named in a UI comment that happens not to spell the three
# phrasings this shape's own lookbehind already excuses. That set is a `.tsv` fixture, not a Python literal: a
# path `NON_TEXT_LEDGERS` above excludes from the scan outright (the same reason `BASELINE_PATH` is excluded),
# so spelling either exception out for real here never asks this file to baseline its own illustration of
# it, the way a `.py`/`.md` example of any other shape above already must. `_scan` consults this set directly
# (not only the stricter, zero-tolerance test below) so a non-citation already proven sound is never also
# carried as a row of `BASELINE`.
PACKAGE_AREA_FINDING_CODE_EXCEPTIONS_PATH = REPO_ROOT / "tests" / "data" / "package_area_finding_code_exceptions.tsv"


def _load_package_area_finding_code_exceptions() -> set[tuple[str, int, str]]:
    rows = set()
    for raw in PACKAGE_AREA_FINDING_CODE_EXCEPTIONS_PATH.read_text(encoding="utf-8").splitlines():
        if not raw:
            continue
        path, no, token = raw.split("\t", 2)
        rows.add((path, int(no), token))
    return rows


PACKAGE_AREA_FINDING_CODE_EXCEPTIONS = _load_package_area_finding_code_exceptions()


def _repo_text() -> str:
    """Every scanned file's text, lowercased, as one blob -- the fact a `QUOTED_HEADING` citation is checked
    against ("is that heading anywhere in this repository?"). This test's own file is not in it, so a citation
    can never be excused by quoting the heading in the docstring that describes the shape."""
    parts = []
    for p in _repo_files():
        try:
            parts.append(p.read_text(encoding="utf-8").lower())
        except (UnicodeDecodeError, OSError):
            continue
    return "\n".join(parts)


def _own_section_numbers(path: Path, text: str) -> set[str]:
    """The section numbers this file itself defines: a prose document's own numbered headings. Empty for code --
    a module defines no numbered sections, so nothing in it can be a self-reference."""
    if path.suffix.lower() not in PROSE_SUFFIXES and path.name not in PROSE_NO_SUFFIX_FILES:
        return set()
    return set(OWN_SECTION_HEADING.findall(text))


def _own_section_spans(line: str, own_sections: set[str]) -> list[tuple[int, int]]:
    """The spans of `line` holding a flat section citation this file's own headings answer for (a range form
    needs both ends to resolve). Empty when the file numbers no sections of its own."""
    if not own_sections:
        return []
    spans = []
    for m in FLAT_SECTION.finditer(line):
        cited = [n for n in m.groups() if n]
        if all(n in own_sections for n in cited):
            spans.append(m.span())
    return spans


CHANGELOG_CUTOFF_VERSION = "2.10.0"


def _changelog_unreleased_end_line() -> int:
    """The line number of the `## 2.10.0` header, fixed at that release rather than searched for dynamically.
    A search for the first version header after `## Unreleased` stops checking a release the instant it ships:
    once a release's own `## Unreleased` section is retitled with its version number, that header is
    itself the "first version header" the old search found, so the cutoff moved to the top of the file the
    moment 2.11.0 and 2.12.0 were each tagged, and neither release's own CHANGELOG section was ever checked
    again. Pinning the cutoff to a named release instead means every later release's own section is scanned
    until a future task deliberately moves the pin forward; everything from the 2.10.0 header on is this
    repository's own already-published history and is never rewritten for a citation inside it (see the module
    docstring)."""
    lines = CHANGELOG.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines, 1):
        if line.startswith(f"## {CHANGELOG_CUTOFF_VERSION}"):
            return i
    raise AssertionError(f"CHANGELOG.md no longer has a `## {CHANGELOG_CUTOFF_VERSION}` header to pin the cutoff to")


def _add(hits: list, rel: str, no: int, token: str, message: str) -> None:
    """Record one hit as its baseline key (`rel`, `no`, the exact matched text) beside the message a failing
    assertion prints -- `BASELINE` is checked against the key alone, never against the message's own wording."""
    hits.append(((rel, no, token), message))


# A filename cannot carry a real hyphenated id's own hyphen (a Python module name, in particular, is never
# hyphenated), so a citation embedded in a filename is written with the underscore Python's own naming rules
# force it to become instead (a letter family, a round digit and a finding number, each underscore-joined,
# for what would be hyphen-joined in prose). Matched here by
# reading the stem's own underscore back as the hyphen it stands for, then applying the same `FINDING_ID`/
# `TASK_ID`/`DECISION_ID`/`INBOX_ISSUE_ID` patterns -- minus one piece each cannot carry over: the
# character-class-escape guard (`(?<![A-Za-z]-)`) exists only to keep this module's own regex syntax from
# reading as a citation, and a filename has no such syntax to guard against -- an ordinary word boundary
# (`\b`) already sits before an id however many other hyphenated words come before it in the same name.
FINDING_ID_IN_FILENAME = re.compile(
    r"\bR-\d+[A-Z]?\b|\bC-\d+[A-Z]?\b"
    r"|\bP\d+-R\d+-[0-9A-Z]+\b|\bP\d+-\d+[A-Z]?\b"
    r"|\b(?!RF-|OT-)[A-Z]{2}-\d{1,3}[A-Z]?\b"
    r"|\b(?!RF\d|OT\d|T\d|V\d)[A-Z]{1,2}\d{1,2}-\d{1,2}[A-Z]?\b"
)
TASK_ID_IN_FILENAME = re.compile(r"\bT\d{1,2}-\d{1,3}\b")
DECISION_ID_IN_FILENAME = re.compile(r"\bD-\d{3,}\b")
INBOX_ISSUE_ID_IN_FILENAME = re.compile(r"\bH-\d{3,}\b|\bOT-\d{3,}\b|\bI-\d{3,}\b")
# A Python version marker and a processor architecture, read back through the same underscore-to-hyphen
# translation as a real id, fit `FINDING_ID_IN_FILENAME`'s letter-digit-hyphen-digit shape by accident -- not an
# id at all, so freed here by the literal rather than by widening the shape every other filename of that shape
# is still held by. Built by concatenation, like the content-shape samples elsewhere in this file, so the
# content-scanning `FINDING_ID` shape below does not also read this literal, uppercased exceptions list as a
# citation in its own right.
ALLOWED_FINDING_ID_FILENAME_LITERALS = {"PY" + "3-11", "X86" + "-64"}

TEMPLATE_SAMPLES_REL = "supervisor/template/agents/schemas/"


def _scan_filenames(hits: list) -> None:
    """The structural gap a file's own *name* opened: every shape above reads a file's contents, never the
    path it is tracked under, so a review-finding id or a task id spelled into a filename (a test module named
    after the finding it was written for, a document named after the task that produced it) passed through
    unheld no matter how the content-scanning shapes below were widened. Run over every tracked path, not only
    the ones `_repo_files` reads as text, since a filename is a pointer regardless of what the file holds."""
    for rel in sorted(_tracked_paths()):
        if rel in VENDORED_ASSETS or rel.startswith(TEMPLATE_SAMPLES_REL) or "__pycache__" in rel:
            continue
        name_text = Path(rel).stem.replace("_", "-").upper()
        for rx, label in (
            (TASK_ID_IN_FILENAME, "task id"),
            (DECISION_ID_IN_FILENAME, "decision id"),
            (INBOX_ISSUE_ID_IN_FILENAME, "inbox/issue id"),
            (FINDING_ID_IN_FILENAME, "review-finding id"),
            (BARE_FINDING_CODE, "a bare review-finding code"),
        ):
            for m in rx.finditer(name_text):
                token = m.group(0)
                if rx is TASK_ID_IN_FILENAME and _is_allowed_task_id(token):
                    continue
                if rx is DECISION_ID_IN_FILENAME and token in ALLOWED_DECISION_IDS:
                    continue
                if rx is INBOX_ISSUE_ID_IN_FILENAME and token in ALLOWED_INBOX_ISSUE_IDS:
                    continue
                if rx is FINDING_ID_IN_FILENAME and token in ALLOWED_FINDING_ID_FILENAME_LITERALS:
                    continue
                _add(hits, rel, 0, token, f"{rel}: {label} in the file name, {token!r}")


def _scan() -> list[tuple[tuple[str, int, str], str]]:
    hits: list = []
    _scan_filenames(hits)
    changelog_cutoff = _changelog_unreleased_end_line()
    repo_text = _repo_text()
    for p in _repo_files():
        rel = p.relative_to(REPO_ROOT).as_posix()
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        is_changelog = p.resolve() == CHANGELOG
        is_test_file = "tests" in p.parts
        own_sections = _own_section_numbers(p, text)
        # DATE_RECORD and RELEASE_FINDING_CODE are matched against the whole file, not line by line: the pointer
        # each holds can sit across a line break -- a record noun then a line break then its date, or a bare
        # finding code then a line break then its release -- which a per-line scan would never join.
        for m in DATE_RECORD.finditer(text):
            date_no = text.count("\n", 0, m.start()) + 1
            if is_changelog and date_no >= changelog_cutoff:
                continue
            line_text = text.splitlines()[date_no - 1].strip()
            # This release's own version header carries a real release date ("## 2.12.0 -- 2026-12-01"), never a
            # project-only record citation, however close the next bullet's own ordinary word for a plan or a
            # rule happens to land within the forty-character window: a changelog header is excluded by shape
            # (the line the date itself sits on), not by the cutoff, so it is excluded whether it falls before
            # or after `changelog_cutoff`.
            if is_changelog and line_text.startswith("## "):
                continue
            snippet = m.group(0).replace("\n", " ")
            _add(hits, rel, date_no, snippet, f"{rel}:{date_no}: a project-only record dated {snippet!r}: {line_text!r}")
        for m in RELEASE_FINDING_CODE.finditer(text):
            code = m.group("code1") or m.group("code2")
            if _is_gate_self_reference(code, rel):
                continue
            code_no = text.count("\n", 0, m.start()) + 1
            if is_changelog and code_no >= changelog_cutoff:
                continue
            snippet = m.group(0).replace("\n", " ")
            line_text = text.splitlines()[code_no - 1].strip()
            _add(hits, rel, code_no, snippet,
                 f"{rel}:{code_no}: a finding code pinned to a release, {snippet!r}: {line_text!r}")
        for no, line in enumerate(text.splitlines(), 1):
            shipped_changelog_history = is_changelog and no >= changelog_cutoff
            if not shipped_changelog_history:
                for m in FINDING_ID.finditer(line):
                    if _is_allowed_finding_id(m.group(0)):
                        continue
                    _add(hits, rel, no, m.group(0), f"{rel}:{no}: review-finding id {m.group(0)!r}: {line.strip()!r}")
                for m in BARE_FINDING_CODE.finditer(line):
                    if (rel, no, m.group(0)) in PACKAGE_AREA_FINDING_CODE_EXCEPTIONS:
                        continue
                    _add(hits, rel, no, m.group(0),
                         f"{rel}:{no}: a bare review-finding code {m.group(0)!r}: {line.strip()!r}")
                allowed_sections = [m.span() for m in PLAN_SECTION.finditer(line)]
                allowed_sections += _own_section_spans(line, own_sections)
                for m in DESIGN_SECTION.finditer(line):
                    if any(a <= m.start() and m.end() <= b for a, b in allowed_sections):
                        continue
                    _add(hits, rel, no, m.group(0),
                         f"{rel}:{no}: a design-section citation {m.group(0)!r}: {line.strip()!r}")
                for m in DOC_PHRASE.finditer(line):
                    _add(hits, rel, no, m.group(0), f"{rel}:{no}: a document named in prose, {m.group(0)!r}: "
                         f"{line.strip()!r}")
                for m in NAMED_REVIEW.finditer(line):
                    _add(hits, rel, no, m.group(0), f"{rel}:{no}: a phrase naming a review, {m.group(0)!r}: "
                         f"{line.strip()!r}")
                for m in STEP_PHASE_PLAN.finditer(line):
                    _add(hits, rel, no, m.group(0),
                         f"{rel}:{no}: a numbered step or phase of a project-only plan, {m.group(0)!r}: "
                         f"{line.strip()!r}")
                for m in QUOTED_HEADING.finditer(line):
                    heading = m.group(1).lower()
                    # Resolvable when the heading is written somewhere other than this citation itself: the
                    # citing line is in `repo_text` too, so its own occurrences are discounted first.
                    if repo_text.count(heading) > line.lower().count(heading):
                        continue
                    _add(hits, rel, no, m.group(1), f"{rel}:{no}: a section heading no file here holds, "
                         f"{m.group(1)!r}: {line.strip()!r}")
                for m in DOC_NAME_BARE.finditer(line):
                    token = m.group(1) or m.group(2)
                    if token.upper() in TRACKED_STEMS or token.upper() in ALLOWED_DOC_NAME_STEMS:
                        continue
                    _add(hits, rel, no, token, f"{rel}:{no}: a document named with no file suffix, {token!r}: "
                         f"{line.strip()!r}")
                for m in PROJECT_NAME_PHRASE.finditer(line):
                    word = m.group(1).split()[0]
                    if word in ALLOWED_PROPER_POSSESSIVES:
                        continue
                    _add(hits, rel, no, m.group(1), f"{rel}:{no}: the project named in prose, {m.group(1)!r}: "
                         f"{line.strip()!r}")
                if not is_test_file:
                    for m in WORKSTATION_PATH.finditer(line):
                        _add(hits, rel, no, m.group(0), f"{rel}:{no}: a workstation's own path, {m.group(0)!r}: "
                             f"{line.strip()!r}")
                    for m in PERSONAL_CONTACT.finditer(line):
                        _add(hits, rel, no, m.group(1), f"{rel}:{no}: a personal address, {m.group(1)!r}: "
                             f"{line.strip()!r}")
                    for m in MD_TOKEN.finditer(line):
                        name = m.group(0).rsplit("/", 1)[-1]
                        if (name not in TRACKED_BASENAMES and name not in ALLOWED_RUNTIME_MD_NAMES
                                and name not in ALLOWED_MD_PLACEHOLDERS):
                            _add(hits, rel, no, m.group(0), f"{rel}:{no}: a document this repository does not "
                                 f"track, {m.group(0)!r}: {line.strip()!r}")
            for m in TASK_ID.finditer(line):
                if not _is_allowed_task_id(m.group(0)):
                    _add(hits, rel, no, m.group(0), f"{rel}:{no}: task id {m.group(0)!r}: {line.strip()!r}")
            for m in DECISION_ID.finditer(line):
                if m.group(0) not in ALLOWED_DECISION_IDS:
                    _add(hits, rel, no, m.group(0), f"{rel}:{no}: decision id {m.group(0)!r}: {line.strip()!r}")
            for m in INBOX_ISSUE_ID.finditer(line):
                if m.group(0) not in ALLOWED_INBOX_ISSUE_IDS:
                    _add(hits, rel, no, m.group(0), f"{rel}:{no}: inbox/issue id {m.group(0)!r}: {line.strip()!r}")
            for m in RECORD_PATH.finditer(line):
                if m.group(1) not in ALLOWED_RECORD_PATHS:
                    _add(hits, rel, no, m.group(0), f"{rel}:{no}: a record's path {m.group(0)!r}: {line.strip()!r}")
            for m in RECORD_OWNER.finditer(line):
                owner = m.group(1)
                if owner.lower() not in ALLOWED_RECORD_OWNERS and not FINDING_NUMBER.match(owner):
                    _add(hits, rel, no, owner, f"{rel}:{no}: a record owned by {owner!r}: {line.strip()!r}")
            for m in PROPER_POSSESSIVE.finditer(line):
                if m.group(1) not in ALLOWED_PROPER_POSSESSIVES:
                    _add(hits, rel, no, m.group(1), f"{rel}:{no}: a name in the possessive, {m.group(1)!r}: "
                         f"{line.strip()!r}")
            for m in ATTRIBUTION.finditer(line):
                if m.group(1).lower() not in ALLOWED_ATTRIBUTION_SUBJECTS:
                    _add(hits, rel, no, m.group(1), f"{rel}:{no}: {m.group(1)!r} credited with a judgement: "
                         f"{line.strip()!r}")
    return hits


def test_the_framework_repository_cites_no_other_project_history():
    """The framework repository never holds another project's files or information. A task id, a decision id, an
    inbox or issue id, a plan/review document's filename or path, a review-finding id, a design-section citation,
    a phrase naming a specific past review round, a finding code pinned to a release in either word order, a
    numbered step or phase of a project-only plan, a project-only record pinned to a bare date, a section heading
    no document here holds, or a named identity credited with a record, found anywhere in
    this repository (excluding the sample data under `supervisor/template/agents/schemas/` and a shipped
    `CHANGELOG.md` entry for an already-released version -- this test's own file is scanned like any other),
    is a pointer into a record that lives only in that other project's own state -- never something this
    repository may cite as its own evidence.
    Every one of these was once a citation like a document name with a section number and a decision number in
    parentheses, or a name's own probe in quotes, or a review citation with a bare code in parentheses -- none
    spelled out literally here to avoid matching this test's own assertion -- beside a plain-English statement
    of the same rule; the fix removes the citation and
    keeps the rule. A name this test cannot name is still held here by the position it is used in: gate G1d's
    word list is the owner's local file, and catches a name only if that list happens to carry it (see the
    module docstring). A hit whose own (path, line, matched text) is a row of `BASELINE` is debt this release
    enumerated rather than fixed -- still printed below if it fails for an unrelated reason, never silently
    dropped, but not what fails this assertion by itself."""
    hits = _scan()
    unbaselined = [message for key, message in hits if key not in BASELINE]
    assert not unbaselined, "project-history references found in the repository:\n" + "\n".join(unbaselined)


# The 22 invented samples a blind-spot probe once found 21 of passing unheld (one of the four named classes --
# a two-letter family, a round-number finding, a bare code, a task id above one digit or above phase nine, an
# inbox/decision id above ninety-nine, a document with no file suffix, or the fifth, identifier shape's own bare
# forms -- or the path/address class, a workstation path or a personal e-mail), each an invented, neutral text
# with nothing of this repository's own history in it. The remaining three (a project's own name used in prose,
# an ordinal naming a review round, a round number's own possessive) are not one of the four named classes or
# the identifier shape either, but the same probe counted them as the same kind of gap; closing them needed one
# further shape (`PROJECT_NAME_PHRASE`) and two further forms of the already-existing `NAMED_REVIEW` shape, both
# kept to the narrowest pattern that still holds every sample -- see the release record for the full accounting.
# Each sample's matching token is built from two halves joined below (never written whole), so this file's own
# source carries none of the shapes its regression proves hold -- the same technique `test_commit_message_check.py`
# already uses for its own sample ids.
TWENTY_TWO_SAMPLES = [
    ("hyphen finding, two letters", "closes a gap in the pipeline (" + "VX" + "-06)", True),
    ("hyphen finding, two letters B", "ZQ" + "-05" + "'s second hole: a flaky retry", True),
    ("hyphen finding, two letters C", "the ledger (" + "QK" + "-06) is held equal", True),
    ("round-number finding", "the queue drains strictly in order (" + "Q3" + "-2)", True),
    ("round-number finding F", "the pin (" + "S9" + "-4) is recorded", True),
    ("two-digit round finding", "must mean not checked (" + "V26" + "-01)", True),
    ("bare code M", "the class " + "M" + "11(a) repairs", True),
    ("bare code F", "an owner Hold is durable (" + "F" + "9)", True),
    ("bare code R", "the shared lease (" + "R" + "4)", True),
    ("task id phase 10+", "see " + "T10" + "-01 for the contract", True),
    ("task id one digit", "see " + "T21" + "-4 for the contract", True),
    ("inbox id above 099", "answered in " + "H-13" + "5", True),
    ("decision id above 099", "decided in " + "D-13" + "1", True),
    ("doc name, no suffix", "listed in " + "ORBIT" + "_STAGE4 sec" + "tion 5", True),
    ("doc name, no suffix 2", "per the " + "LEDGER" + "_NOTES document", True),
    ("workstation path", "cloned to " + r"E:\Work\Framework", True),
    ("personal e-mail", "ask " + "jordan@coldmail.test", True),
    ("bare round beside a bare code", "an earlier review (round 4, under " + "F" + "9)", True),
    ("priority label beside a bare code", "F" + "12 (P3): an unknown profile is refused", True),
    ("project name", "as " + "the Example Harbor" + " project does", True),
    ("round by ordinal", "the gap the " + "second review" + " round found", True),
    ("round N's finding", "Round 5" + "'s own finding (lead_reviewer)", True),
]


def _is_held(text: str) -> bool:
    """True when at least one of this module's own shapes matches `text`, applying the same allow-list checks
    `_scan` does line-by-line -- the same question the blind-spot probe asks of each invented sample."""
    for rx, group in ((TASK_ID, 0), (DECISION_ID, 0), (INBOX_ISSUE_ID, 0), (FINDING_ID, 0),
                      (BARE_FINDING_CODE, 0), (WORKSTATION_PATH, 0), (PERSONAL_CONTACT, 0)):
        for m in rx.finditer(text):
            if rx is TASK_ID and _is_allowed_task_id(m.group(0)):
                continue
            if rx is DECISION_ID and m.group(0) in ALLOWED_DECISION_IDS:
                continue
            if rx is INBOX_ISSUE_ID and m.group(0) in ALLOWED_INBOX_ISSUE_IDS:
                continue
            if rx is FINDING_ID and _is_allowed_finding_id(m.group(0)):
                continue
            return True
    for m in DOC_NAME_BARE.finditer(text):
        token = m.group(1) or m.group(2)
        if token.upper() in TRACKED_STEMS or token.upper() in ALLOWED_DOC_NAME_STEMS:
            continue
        return True
    for m in NAMED_REVIEW.finditer(text):
        return True
    for m in PROJECT_NAME_PHRASE.finditer(text):
        word = m.group(1).split()[0]
        if word in ALLOWED_PROPER_POSSESSIVES:
            continue
        return True
    return False


def test_the_widened_shapes_refuse_the_blind_spot_probes_invented_samples():
    """Regression for the review's own blind-spot probe (21 of 22 invented samples passing through unheld): all
    22 are now held by name, each by the specific shape responsible rather than by accident (`DESIGN_SECTION`
    incidentally matching the section number inside the "doc name" sample was the one pre-existing hit the
    probe already counted, and is not what holds it now)."""
    unheld = [label for label, text, should_hold in TWENTY_TWO_SAMPLES if should_hold and not _is_held(text)]
    assert not unheld, f"still passes through unheld: {unheld}"
    assert all(should_hold for _, _, should_hold in TWENTY_TWO_SAMPLES)


def test_the_project_reference_baseline_cannot_grow_past_what_this_release_found():
    """`BASELINE` is the enumerated debt this release found, not a budget to spend: a row may be deleted as a
    later task restates the occurrence it names in plain English, but nothing may be added past the count this
    release committed. A baseline that grew would be a widened shape quietly handed a second, larger exemption --
    the same mistake this module's bare-finding-code exemption already was."""
    assert len(BASELINE) <= BASELINE_MAX_ROWS, (
        f"the baseline holds {len(BASELINE)} rows, more than the {BASELINE_MAX_ROWS} this release found; "
        "a baseline may only shrink")


def test_the_baseline_is_zero_rows():
    """The baseline is debt this release found, not a permanent allowance: it must reach zero, with the
    guard's own illustrative text restated on invented codes that cannot match the shapes they describe,
    instead of being carried here forever as the one file nothing ever asks to clean up."""
    assert BASELINE_MAX_ROWS == 0


def test_the_changelog_cutoff_is_pinned_to_the_2_10_0_header_not_searched_for():
    """`_changelog_unreleased_end_line` returns the real `## 2.10.0` header's own line number -- proving the
    cutoff is a fixed pin, not a search for the first header after `## Unreleased` (which would have returned
    the top of the file today, since this release's own CHANGELOG section already carries its real version
    number and no `## Unreleased` header remains above it)."""
    lines = CHANGELOG.read_text(encoding="utf-8").splitlines()
    expected = next(i for i, line in enumerate(lines, 1) if line.startswith(f"## {CHANGELOG_CUTOFF_VERSION}"))
    assert _changelog_unreleased_end_line() == expected


def test_a_planted_id_above_the_changelog_cutoff_is_found_one_below_it_is_not(monkeypatch, tmp_path):
    """The old search stopped checking a release's own CHANGELOG section the moment it was tagged, since a
    tagged section's own header is itself "the first version header after `## Unreleased`". A review-finding
    id planted in a synthetic, already-released section that still sits above the pinned `## 2.10.0` cutoff is
    a hit; the same id planted below the cutoff, inside 2.10.0's own shipped history, is not -- proven against
    the real scan, with a fake `CHANGELOG.md` and a fake repository file list standing in for this repository's
    own so neither invented id is ever written to the real, shipped file."""
    import tests.test_project_references as guard
    planted_above = "R" + "-404"
    planted_below = "R" + "-405"
    fake_changelog = tmp_path / "CHANGELOG.md"
    fake_changelog.write_text(
        "# Changelog\n\n"
        f"## 2.12.0 — 2026-12-01\n\n- see {planted_above} for the trace\n\n"
        f"## {CHANGELOG_CUTOFF_VERSION} — 2026-11-29\n\n- see {planted_below} for the trace\n",
        encoding="utf-8")
    monkeypatch.setattr(guard, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(guard, "CHANGELOG", fake_changelog.resolve())
    monkeypatch.setattr(guard, "_repo_files", lambda: [fake_changelog])
    monkeypatch.setattr(guard, "_tracked_paths", lambda: {"CHANGELOG.md"})
    hits = guard._scan()
    tokens = {key[2] for key, _ in hits}
    assert planted_above in tokens
    assert planted_below not in tokens


def test_is_text_file_decides_by_content_not_suffix(tmp_path):
    """`_is_text_file` -- decodes as UTF-8, no embedded NUL byte -- is the rule `_repo_files` now asks instead
    of checking an enumerated suffix list: a suffix this list never carried (one a past sweep found a shell
    script, a batch file and a PowerShell script all walking straight through unscanned on) still counts as
    text when it decodes cleanly, and a file that does not decode -- the one honest signal of a binary asset --
    never does, whatever suffix either one carries."""
    text_file = tmp_path / "zz.an-unlisted-suffix"
    text_file.write_text("just an ordinary comment\n", encoding="utf-8")
    binary_file = tmp_path / "zz.md"
    binary_file.write_bytes(b"\x00\x01\x02not actually text")
    assert _is_text_file(text_file)
    assert not _is_text_file(binary_file)


def test_a_review_finding_id_in_a_file_name_is_found(monkeypatch, tmp_path):
    """Every shape above reads a file's contents, never the path it is tracked under: a review-finding id
    spelled into a filename (the only way Python's own module-name rules let an id's hyphen survive is as an
    underscore, lower-cased) passed through unheld no matter how widely the content shapes were drawn. Proven
    against the real scan, with a fake tracked-path list standing in for this repository's own so the invented
    id is never a real tracked file name."""
    import tests.test_project_references as guard
    fake_changelog = tmp_path / "CHANGELOG.md"
    fake_changelog.write_text(f"# Changelog\n\n## {CHANGELOG_CUTOFF_VERSION} — 2026-11-29\n",
                              encoding="utf-8")
    planted_rel = "tests/test_" + "zq2_01" + "_lease.py"
    monkeypatch.setattr(guard, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(guard, "CHANGELOG", fake_changelog.resolve())
    monkeypatch.setattr(guard, "_repo_files", lambda: [fake_changelog])
    monkeypatch.setattr(guard, "_tracked_paths", lambda: {"CHANGELOG.md", planted_rel})
    hits = guard._scan()
    tokens = {key[2] for key, _ in hits}
    assert "ZQ" + "2-01" in tokens


def test_a_version_token_in_a_file_name_is_not_mistaken_for_a_finding_id(monkeypatch, tmp_path):
    """`FINDING_ID_IN_FILENAME`'s last alternative excludes `RF\\d`, `OT\\d` and `T\\d` so this repository's
    own task-id and refusal-code vocabulary is never misread as a review-finding id in a filename -- but not
    a lower-case version letter immediately before a round digit, so an honest version-stamped name (two
    underscore-joined digit groups after the letter, the same shape with a bare hyphen instead, and the
    `py311`-style neighbour that was never held either way) reads as one. Asserted on the name strings `_scan`
    itself produces, with a fake tracked-path list standing in for this repository's own so none of these
    honest names is ever a real tracked file -- alongside the shapes this alternative, and the two beside it,
    exist to hold and must keep holding: a two-letter round-numbered family (this alternative's own), a
    single-letter round form, and the plain two-letter family (the two combined into this alternative)."""
    import tests.test_project_references as guard
    fake_changelog = tmp_path / "CHANGELOG.md"
    fake_changelog.write_text(f"# Changelog\n\n## {CHANGELOG_CUTOFF_VERSION} — 2026-11-29\n",
                              encoding="utf-8")
    not_held = {
        "tests/test_zz_honest_v2_12_1_stamp.py",
        "docs/zz_honest_v2-12_release.md",
        "tests/test_zz_honest_py311_venv.py",
    }
    still_held = {
        "tests/test_zq2_01_stub.py": "ZQ" + "2-01",
        "docs/zz_p3_05_notes.md": "P" + "3-05",
        "docs/zz_zq_05_notes.md": "ZQ" + "-05",
    }
    monkeypatch.setattr(guard, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(guard, "CHANGELOG", fake_changelog.resolve())
    monkeypatch.setattr(guard, "_repo_files", lambda: [fake_changelog])
    monkeypatch.setattr(guard, "_tracked_paths",
                         lambda: {"CHANGELOG.md"} | not_held | set(still_held))
    hits = guard._scan()
    held_rels = {key[0] for key, _ in hits}
    tokens = {key[2] for key, _ in hits}
    assert held_rels.isdisjoint(not_held), held_rels & not_held
    for rel, expected_token in still_held.items():
        assert rel in held_rels, rel
        assert expected_token in tokens, expected_token


def test_a_python_version_marker_and_an_architecture_in_a_file_name_pass(monkeypatch, tmp_path):
    """Two filename rows a required check once refused by accident: a Python version marker (`py3_11`) and a
    processor architecture (`x86_64`) are not ids, but the underscore each one carries reads back as a hyphen
    the same way a real id's would,
    landing on `FINDING_ID_IN_FILENAME`'s letter-digit-hyphen-digit shape by accident. Freed by the literal in
    the file-name rule itself, with the shape left to hold every other filename of its own pattern -- proven
    against the real scan the same way the honest-version-token regression above is."""
    import tests.test_project_references as guard
    fake_changelog = tmp_path / "CHANGELOG.md"
    fake_changelog.write_text(f"# Changelog\n\n## {CHANGELOG_CUTOFF_VERSION} — 2026-11-29\n",
                              encoding="utf-8")
    freed = {
        "tools/zz_py3_11_shim.py",
        "tools/zz_x86_64_build.py",
    }
    monkeypatch.setattr(guard, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(guard, "CHANGELOG", fake_changelog.resolve())
    monkeypatch.setattr(guard, "_repo_files", lambda: [fake_changelog])
    monkeypatch.setattr(guard, "_tracked_paths", lambda: {"CHANGELOG.md"} | freed)
    hits = guard._scan()
    held_rels = {key[0] for key, _ in hits}
    assert held_rels.isdisjoint(freed), held_rels & freed


def test_gate_names_are_the_table_this_repository_really_defines():
    """`GATE_NAMES` is what lets `RELEASE_FINDING_CODE` skip a gate beside its own release as a self-reference
    instead of a citation -- held equal to the gate table `docs/BOUNDARY.md` actually defines, a literal `G1`-`G7`,
    rather than trusted: a gate added to that table without a matching change here would silently widen the
    exclusion, and this assertion is what stops that happening unnoticed."""
    assert GATE_NAMES == {"G1", "G2", "G3", "G4", "G5", "G6", "G7"}, GATE_NAMES


def test_gate_self_reference_is_scoped_to_where_the_gates_are_actually_defined():
    """A gate name beside a version is this repository's own history only in the handful of places that define,
    run or document the gates themselves (`docs/BOUNDARY.md`'s table, `docs/TASK_CONTRACT.md`,
    `.github/workflows/ci.yml`, the release skill, gate G5's installed-package proof and its test, and
    `supervisor/boundary.py`'s own docstring); the same spelling, a gate name immediately beside a version,
    anywhere else in `supervisor/` or in a test's prose is indistinguishable from a project's own release-review
    label and must still be held.
    `_is_gate_self_reference` therefore needs the citing file's own path, not the code text alone -- a two-line
    comment restating the exclusion in `supervisor/models/task.py`, say, is not one of these places and must not
    be waved through.

    The complement is held by shape rather than by a list of example paths: every file this repository tracks
    that `GATE_DEFINING_FILES` does not name is asserted to be refused, so there is no third family of paths in
    neither set and no example that can go stale or be quietly chosen for being convenient. `_tracked_paths` is
    what both sides are read from, so adding a file to `GATE_DEFINING_FILES` moves it between the two sides of
    this one assertion instead of out of its reach."""
    for rel in GATE_DEFINING_FILES:
        assert _is_gate_self_reference("G1", rel), rel
        assert _is_gate_self_reference("G1/G3/G5", rel), rel
    others = sorted(_tracked_paths() - GATE_DEFINING_FILES)
    assert len(others) > 100, f"only {len(others)} tracked files outside the gates' own home; is the scan working?"
    for rel in others:
        assert not _is_gate_self_reference("G1", rel), rel
        assert not _is_gate_self_reference("G1/G3/G5", rel), rel


def test_gate_self_reference_samples_are_tracked_paths_outside_the_gates_own_home():
    """`GATE_NON_DEFINING_SAMPLES` records where a gate name beside a version actually sat before this release
    restated those citations -- the only place in this repository that says so -- and it is worth no more than
    the paths it names. Every entry must therefore be a file this repository really tracks and must be outside
    `GATE_DEFINING_FILES`, which is exactly what puts it inside the complement the scoping assertion holds by
    shape: a renamed or deleted module leaves a name here that stands for nothing, and an entry naming a
    document that lives outside this repository would itself be the pointer this module exists to refuse.
    Neither is caught anywhere else -- the scoping assertion reads `git ls-files`, not this list, and a bare
    path string in this list carries no gate code or version for `RELEASE_FINDING_CODE` to find."""
    tracked = _tracked_paths()
    missing = [rel for rel in GATE_NON_DEFINING_SAMPLES if rel not in tracked]
    assert not missing, f"names no file this repository tracks, so it stands for nothing: {missing}"
    inside = sorted(set(GATE_NON_DEFINING_SAMPLES) & GATE_DEFINING_FILES)
    assert not inside, f"the gates' own home, so not where a restated citation sat: {inside}"


def test_gate_self_reference_files_are_still_tracked():
    """`GATE_DEFINING_FILES` names the gates' own home, not a path trusted by assertion -- every entry must still
    be a file this repository tracks, so a rename or removal that leaves a stale path here fails loudly instead
    of silently widening the exclusion to nothing."""
    tracked = _tracked_paths()
    missing = sorted(rel for rel in GATE_DEFINING_FILES if rel not in tracked)
    assert not missing, f"GATE_DEFINING_FILES names a path this repository no longer tracks: {missing}"


def test_runtime_md_names_are_still_the_ones_the_package_writes():
    """`ALLOWED_RUNTIME_MD_NAMES` is let through because this repository's own code really does write a file by
    that exact name, not because the set says so: every name in it must be a quoted string literal somewhere
    under one of `RUNTIME_WRITE_ROOTS` (outside `tests/`), and none of them is already a document this repository
    tracks -- a tracked name needs no exception, since `TRACKED_BASENAMES` already lets it through. A name kept
    here after the line that wrote it is gone, or a name added here that nothing ever writes, fails."""
    blob = "\n".join(p.read_text(encoding="utf-8")
                     for root in RUNTIME_WRITE_ROOTS for p in (REPO_ROOT / root).rglob("*.py")
                     if "__pycache__" not in p.parts and "tests" not in p.parts)
    missing = [name for name in ALLOWED_RUNTIME_MD_NAMES if f'"{name}"' not in blob and f"'{name}'" not in blob]
    assert not missing, f"no literal write site found under {'/, '.join(RUNTIME_WRITE_ROOTS)}/ for: {missing}"
    already_tracked = ALLOWED_RUNTIME_MD_NAMES & TRACKED_BASENAMES
    assert not already_tracked, f"already tracked, so no exception is needed: {already_tracked}"


def test_vendored_assets_are_only_third_party_web_assets():
    """`VENDORED_ASSETS` takes whole files out of the scan, so what may go on it is held here rather than left to
    the next author's judgement: every entry is a tracked file, under `supervisor/ui/static/`, with a `.js` or
    `.css` suffix, and is none of the static assets this repository writes itself. A module, a document, a
    configuration file or a test can therefore never be excused this way -- for those, a citation is removed by
    restating the rule it stood for, which is this module's whole subject."""
    missing = sorted(rel for rel in VENDORED_ASSETS if rel not in _tracked_paths())
    assert not missing, f"not tracked, so nothing is being excused: {missing}"
    misplaced = sorted(rel for rel in VENDORED_ASSETS
                       if not rel.startswith("supervisor/ui/static/") or not rel.endswith((".js", ".css")))
    assert not misplaced, f"only a third-party web asset may be skipped whole: {misplaced}"
    own = sorted(VENDORED_ASSETS & OWN_STATIC_ASSETS)
    assert not own, f"this repository writes these itself, so their wording is its own to fix: {own}"


def test_the_only_section_numbers_this_repository_allows_are_ones_it_defines():
    """Only one design-section form is ever allowed here, "plan §<n>" -- a section of
    the project-plan template a *new* project fills in as its own plan -- and that form is followable only for
    as long as this
    repository really defines those sections. Every number cited that way must be a numbered heading of
    `supervisor/template/docs/plan/PROJECT_PLAN.md`. Nothing else here defines a section by number: no `docs/*.md`
    heading, no module docstring, no table. That is the whole justification for the allow-list, and for reading
    every other `§<n>` as a pointer into a design document that lives only in a project's own planning tree -- so
    it is held here rather than taken on trust. A citation naming a decimal sub-section of the plan fails this
    test too: the template has eight flat sections and no sub-sections for one to name."""
    headings = set(re.findall(r"^#{2,3}\s+(\d+)\.\s", PLAN_TEMPLATE.read_text(encoding="utf-8"), re.M))
    assert headings, f"{PLAN_TEMPLATE} defines no numbered sections, so no `plan §<n>` citation is followable"
    cited: dict[str, str] = {}
    for p in _repo_files():
        rel = p.relative_to(REPO_ROOT).as_posix()
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for no, line in enumerate(text.splitlines(), 1):
            for m in PLAN_SECTION.finditer(line):
                cited[re.search(r"\d+(?:\.\d+)*", m.group(0)).group(0)] = f"{rel}:{no}"
    assert cited, "no `plan §<n>` citation left in the repository: drop the allow-list with it"
    unknown = {n: where for n, where in cited.items() if n not in headings}
    assert not unknown, ("a `plan §<n>` citation naming a section the plan template does not define: "
                         + repr(unknown) + f"; the template's own sections are {sorted(headings)}")


def test_the_package_and_the_packages_folder_carry_no_finding_code_citation():
    """`supervisor/` and `packages/` restate every review-finding citation -- hyphenated (`FINDING_ID`) or bare
    (`BARE_FINDING_CODE`) -- inline, rather than carrying it as `BASELINE` debt: scanned here with no baseline
    exemption at all, so a row deleted from `BASELINE` but left in the source (the restatement half-done) still
    fails this test even though it no longer fails the debt-tolerant one above. The only matches left standing
    are `PACKAGE_AREA_FINDING_CODE_EXCEPTIONS`, loaded above -- not a citation at either site."""
    hits = [key for key, message in _scan()
           if (key[0].startswith("supervisor/") or key[0].startswith("packages/"))
           and (": review-finding id " in message or ": a bare review-finding code " in message)]
    unexplained = sorted(set(hits) - PACKAGE_AREA_FINDING_CODE_EXCEPTIONS)
    assert not unexplained, f"a finding-code citation remains in the package or the packages folder: {unexplained}"


# This file's own illustrative text (docstrings, comments, and the `TWENTY_TWO_SAMPLES` fixture) necessarily
# writes out the shapes it describes -- baselined above like every other file's debt, not exempted here. No
# later task in this release's plan rewords it, so the test below excludes it by name rather than by a growing
# exceptions file.
TESTS_AND_WORKFLOWS_SELF_FILE = "tests/test_project_references.py"


def test_tests_and_workflows_carry_no_finding_code_citation():
    """`tests/` (this file's own illustrative samples excepted) and `.github/workflows/` restate every
    review-finding citation -- hyphenated (`FINDING_ID`) or bare (`BARE_FINDING_CODE`) -- inline, in whatever
    docstring, comment, test name or workflow step name already explains the rule, rather than carrying it as
    `BASELINE` debt: scanned here with no baseline exemption at all, so a row deleted from `BASELINE` but left
    in the source (the restatement half-done) still fails this test even though it no longer fails the
    debt-tolerant one above."""
    hits = [key for key, message in _scan()
           if (key[0].startswith("tests/") or key[0].startswith(".github/workflows/"))
           and key[0] != TESTS_AND_WORKFLOWS_SELF_FILE
           and (": review-finding id " in message or ": a bare review-finding code " in message)]
    assert not hits, f"a finding-code citation remains in tests/ or .github/workflows/: {sorted(hits)}"
