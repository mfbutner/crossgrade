"""MOCKUP: what a course author writes for a Gradescope assignment.

This is the file to read, judge, and edit. `crossgrade_stub.py` next to it is
throwaway scaffolding that makes this runnable:

    python3.14 exploring_ideas/mock_ups/gs_assignment.py

Organized by the four axes. The thing this version demonstrates that the last
one couldn't: TWO TestCases with genuinely DIFFERENT per-test vocabularies,
sharing one submission schema and one platform-data mixin through a single
course bundle. Names marked PROVISIONAL are up for debate -- see README.md.
"""

from dataclasses import dataclass

from crossgrade_stub import (
    GradescopePlatformData,
    GradescopeGradingFields,
    GradescopeSubmissionSchema,
    GradingData,
    CrossgradePolicy,
    CrossgradeTestCase,
    SubmissionData,
    describe_axes,
    display_order,
    hide_errors,
    max_points,
    name,
    output,
    run,
    tags,
    visibility,
)

# ===========================================================================
# AXIS 1 -- SUBMISSION-LEVEL OUTPUT DATA.  One per assignment.
# ===========================================================================


@dataclass
class HW3Submission(GradescopeSubmissionSchema):
    """Lands at the top of results.json, alongside tests[].

    Inherits Gradescope's own fields (score, output, leaderboard, ...) and adds
    this course's. Every field needs a default; the harness instantiates this
    with zero arguments.
    """

    style_bonus: float = 0.0


# ===========================================================================
# AXIS 1b -- SUBMISSION-LEVEL BEHAVIOR CONFIG.  One per assignment. Never
#            serialized. Deliberately not a TestCase base.
# ===========================================================================


class HW3Policy(CrossgradePolicy):  # PROVISIONAL NAME
    grading_typo_check = "warn"     # "warn" | "error" | "off"
    score_floor = 0.0               # None disables this side of the clamp
    score_ceiling = "max_points"    # None, a float, or "max_points"


# ===========================================================================
# AXIS 3 -- PER-TEST FIELD VOCABULARY.  One PER TESTCASE, and they differ.
#           Only types live here -- the harness builds the object per test and
#           the decorators supply the values.
# ===========================================================================


class ArithmeticFields(GradescopeGradingFields, total=False):
    partial_reason: str
    digits_correct: int


class StringFields(GradescopeGradingFields, total=False):
    similarity: float
    normalized: bool


# ===========================================================================
# THE COURSE BUNDLE.  Fixes axis 1 and axis 4; deliberately leaves axis 3 OPEN
# so each TestCase below can pick its own vocabulary.
#
# This is the whole payoff of the four-axis split: before, fixing the
# submission schema meant fixing the grading vocabulary too, and reaching for
# GradescopeTestCase to get submission_history meant fixing both.
# ===========================================================================


class HW3TestCase(GradescopePlatformData, SubmissionData[HW3Submission], CrossgradeTestCase):
    """axis 4 (submission_history) + axis 1 (HW3Submission). Axis 3 untouched."""


# ===========================================================================
# AXIS 2 -- TESTCASE-LEVEL CONFIG.  Plain class attributes, inheritance.
# ===========================================================================


class TestArithmetic(HW3TestCase, GradingData[ArithmeticFields]):
    class_display_order = 1     # this whole class shows before TestStrings

    @max_points(5)
    @name("Addition of two positive integers")
    @tags(["arithmetic", "easy"])          # GS field, static -> decorator
    @visibility("after_due_date")
    def test_addition(self):
        self.assertEqual(2 + 2, 4)

    @max_points(5)
    @name("Subtraction")
    def test_subtraction(self):
        self.assertEqual(5 - 3, 2)

    @max_points(10)
    @name("Long division")
    def test_division(self):
        # Non-binary partial credit: last write wins over the computed default.
        digits = 3
        self.grading.score = digits * 2
        self.grading["digits_correct"] = digits          # ArithmeticFields only
        self.grading["partial_reason"] = f"{digits}/5 digits correct"
        # Same GS field as the @tags decorator above, set dynamically instead.
        # Decorator seeds at class-definition time, assignment wins at run time.
        self.grading["tags"] = ["arithmetic", "hard"]
        self.assertEqual(digits, 5)

    @max_points(2)
    @display_order(0.5)          # hoists within THIS class, not the whole run
    @name("No banned imports")
    def test_no_banned_imports(self):
        # The penalty pattern (SPEC §7 item 12): a negative score set directly.
        # NOTE: this is why a *test-level* score_floor defaulting to 0.0 would
        # be wrong -- it would silently zero this out.
        self.grading.score = -2
        self.assertTrue(False, "student used a banned import")

    @classmethod
    def tearDownClass(cls):
        passed = [r for r in cls.test_results if r.status == "passed"]
        cls.submission.style_bonus = round(len(passed) / len(cls.test_results), 2)


class TestStrings(HW3TestCase, GradingData[StringFields]):
    class_display_order = 2

    @max_points(4)
    @name("Reverse a string")
    def test_reverse(self):
        self.grading["similarity"] = 1.0                 # StringFields only
        self.assertEqual("abc"[::-1], "cba")

    @max_points(4)
    @name("Palindrome detection")
    @hide_errors("Your palindrome check failed. Check the empty-string case.")
    def test_palindrome(self):
        self.assertTrue("" == ""[::-1])
        self.assertTrue(False)

    @max_points(6)
    @name("Word frequency counts")
    @output("Compares your word counts against a reference implementation.")
    def test_word_frequency(self):
        # AXIS 4 in use: platform-provided input, available here only because
        # HW3TestCase mixes in GradescopePlatformData. Under the old design this
        # required inheriting GradescopeTestCase, which would have forced
        # GradescopeSubmissionSchema and GradescopeGradingFields on us.
        attempts = [
            s for s in self.submission_history.get("previous_submissions", [])
            if not s.get("autograder_error")
        ]
        self.grading["normalized"] = True
        self.grading.output = f"Graded attempt #{len(attempts) + 1}."
        self.assertEqual({"a": 1}, {"a": 1})


# ===========================================================================
# THINGS TO PLAY WITH -- uncomment one at a time and re-run.
# ===========================================================================

# (1) The axes are independent. Each TestCase gets its own F while sharing Sub
#     and the platform mixin -- run the file and read the table at the top.
#
#     Swapping GradingData[StringFields] for GradingData[ArithmeticFields] on
#     TestStrings is a STATIC error only. The runtime backstop catches typos,
#     not wrong-vocabulary use, and it catches them by edit distance, so it
#     fires here only by coincidence:
#         "similarity" against ArithmeticFields -> WARNED (resembles
#                                                  "visibility", inherited)
#         "partial_reason" against StringFields -> silent
#     That asymmetry is the point: a type checker is what enforces the axis
#     split; the runtime check is a partial fallback for when none is running.
#     It is also live evidence for why the default is "warn" and not "error"
#     -- "similarity" would be a perfectly legitimate key, flagged only for
#     looking like "visibility".


# (2) Bundle terminality. GradescopeTestCase fixes all three type-carrying axes,
#     so it is zero-ceremony for a course customising nothing, and terminal for
#     everyone else. That is accepted, not a defect -- see README. Simple case:
#
from crossgrade_stub import GradescopeTestCase
class TestSimple(GradescopeTestCase):
    class_display_order = 3
    @max_points(1)
    def test_trivial(self):
        self.grading["tags"] = ["simple"]     # GS vocabulary, checked
        self.assertTrue(True)

#     A course wanting GradescopeTestCase *and* custom F would be claiming
#     GradingData twice. Runtime cannot see that; only a type checker can.


# (3) Submission-scoped config on a TestCase is a loud error, not a no-op:
#
# class TestBroken(HW3TestCase, GradingData[ArithmeticFields]):
#     score_ceiling = None
#     def test_x(self): pass


# (4) The typo backstop. Add `self.grading["parital_reason"] = "oops"` to a
#     TestArithmetic test -> warns. Flip HW3Policy to "error" -> raises. A
#     genuinely novel key (`self.grading["notes"]`) is NOT flagged: the bracket
#     side is freeform by design, and only near-misses are caught.


# (4b) The three spellings of axis 3. Uncomment each in turn:
#
#      class TestBare(HW3TestCase, GradingData):        # bare -> the DEFAULT,
#          ...                                          # i.e. empty vocabulary.
#                                                       # Same as omitting it.
#
#      class TestOptOut(HW3TestCase, GradingData[Any]): # deliberate opt-out:
#          ...                                          # backstop DISABLED, no
#                                                       # warnings, no scolding.
#
#      Only the last is silent about typos, and that is the course's call. Bare
#      and omitted behave identically -- that is what the PEP 696 default buys,
#      and why no import-time completeness check is needed.


# (4c) The declaration-site name check. In crossgrade_stub.py, change
#      `field("tags", GradescopeGradingFields)` to `field("tagz", ...)` ->
#      TypeError at IMPORT, naming the known keys. A decorator can never
#      reference a key its TypedDict lacks.


# (5) The clamp. Total max_points is 36. Set score_ceiling = 20 on HW3Policy
#     and watch the total get clamped; set score_floor = None and the penalty
#     test can drag it negative.


# (6) Ordering. Class grouping is absolute -- swap the two class_display_order
#     values and the whole blocks trade places. Comment one out entirely and
#     that class drops to the back, since unset classes follow set ones.


if __name__ == "__main__":
    describe_axes(TestArithmetic, TestStrings)
    print()
    run()
