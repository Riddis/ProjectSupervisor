"""The suite "names its tests after review rounds" -- a test file called after the review pass that
found the defect (`test_review_1_12_0_r2_...py`) or the release that wrote it (`test_..._2_9_0.py`) rather than
what it tests. A finding's own identifier (`F9`, gate names `G1`-`G6`) is a stable, permanent label used
throughout this project's own documentation and is not what this guards against; a *round* or *release* number
baked into a file name is, because the next round or release makes the name wrong forever.

The same mistake has a second spelling: a file named after a numbered *step* or *phase* of a plan that lives
only in a project's planning tree (`test_step15_...py`, `test_migrations_phase3.py`) rather than what it tests
-- found and renamed once (release 2.10.0's own record), held here so the next one is caught mechanically
instead of by the next review round reading every file name by hand."""
from __future__ import annotations

import re
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent

ROUND_OR_RELEASE_NUMBER = re.compile(r"review_\d+_\d+_\d+|_\d+_\d+_\d+\.py$")
STEP_OR_PHASE_NUMBER = re.compile(r"(?i)(?:^|_)(?:step|phase)\d+(?:_|\.py$)")


def test_no_test_file_name_carries_a_review_round_or_release_number():
    offenders = sorted(p.name for p in TESTS_DIR.glob("test_*.py") if ROUND_OR_RELEASE_NUMBER.search(p.name))
    assert offenders == [], ("named after a review round or release, not its subject: " + ", ".join(offenders))


def test_no_test_file_name_carries_a_project_plan_step_or_phase_number():
    offenders = sorted(p.name for p in TESTS_DIR.glob("test_*.py") if STEP_OR_PHASE_NUMBER.search(p.name))
    assert offenders == [], ("named after a project-only plan's step or phase, not its subject: "
                             + ", ".join(offenders))
