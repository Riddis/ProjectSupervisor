"""The suite "names its tests after review rounds" -- a test file called after the review pass that
found the defect (`test_review_1_12_0_r2_...py`) or the release that wrote it (`test_..._2_9_0.py`) rather than
what it tests. A *round* or *release* number baked into a file name is the mistake, because the next round or
release makes the name wrong forever.

The same mistake has a second spelling: a file named after a numbered *step* or *phase* of a plan that lives
only in a project's planning tree (`test_step15_...py`, `test_migrations_phase3.py`) rather than what it tests
-- found and renamed once already, held here so the next one is caught mechanically instead of by the next
review round reading every file name by hand.

A third spelling was found later and is wider than either: a file named after a short identifier-family letter
(or two) immediately followed by a number -- `test_f9_...py`, `test_g1_...py`, `test_m11a_...py`,
`test_p3_r2_3_...py` -- standing in for the file's subject instead of naming it. An earlier version of this
guard treated such a prefix as a stable, permanent label when it happened to match a one- or two-letter code
this project documents (a gate name among them) and let it through; nothing in this repository defines what
the letter-plus-number pairing means on its own, so a reader with no other document open cannot tell a stable
label from a review's own numbering scheme, and the guard no longer tries to tell them apart -- a subject-named
file never starts this way, so nothing legitimate is lost by refusing the shape outright."""
from __future__ import annotations

import re
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent

ROUND_OR_RELEASE_NUMBER = re.compile(r"review_\d+_\d+_\d+|_\d+_\d+_\d+\.py$")
STEP_OR_PHASE_NUMBER = re.compile(r"(?i)(?:^|_)(?:step|phase)\d+(?:_|\.py$)")
# A leading one- or two-letter family immediately followed by a number, in any of the forms this guard knows:
# bare (`f9`, `g1`, `r05`), lettered (`m11a`), or chained with further underscore-number groups (`p1_1`, `p3_r2_3`).
IDENTIFIER_FAMILY_AND_NUMBER = re.compile(r"^test_[a-z]{1,2}\d{1,3}[a-z]?(?:_[a-z]?\d{1,3})*_")


def test_no_test_file_name_carries_a_review_round_or_release_number():
    offenders = sorted(p.name for p in TESTS_DIR.glob("test_*.py") if ROUND_OR_RELEASE_NUMBER.search(p.name))
    assert offenders == [], ("named after a review round or release, not its subject: " + ", ".join(offenders))


def test_no_test_file_name_carries_a_project_plan_step_or_phase_number():
    offenders = sorted(p.name for p in TESTS_DIR.glob("test_*.py") if STEP_OR_PHASE_NUMBER.search(p.name))
    assert offenders == [], ("named after a project-only plan's step or phase, not its subject: "
                             + ", ".join(offenders))


def test_no_test_file_name_carries_an_identifier_family_and_a_number():
    offenders = sorted(p.name for p in TESTS_DIR.glob("test_*.py") if IDENTIFIER_FAMILY_AND_NUMBER.search(p.name))
    assert offenders == [], ("named after an identifier family and a number, not its subject: "
                             + ", ".join(offenders))
