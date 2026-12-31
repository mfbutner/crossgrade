"""What a gradable run reports, and which weights are accepted."""

import pytest

from conftest import Grade


def test_a_passing_submission_earns_every_point(grade: Grade) -> None:
    outcome = grade(
        """
class TestAdd(StudentTestCase):
    @weight(0.2)
    def test_small(self):
        import student
        self.assertEqual(student.add(1, 2), 3)

    def test_large(self):
        import student
        self.assertEqual(student.add(1000, 2000), 3000)

    def test_negative(self):
        import student
        self.assertEqual(student.add(-1, -2), -3)
""",
        student="def add(a, b): return a + b\n",
    )
    outcome.assert_graded(100)
    assert outcome.results["stdout_visibility"] == "hidden"
    # Execution order is alphabetical; the undeclared pair splits the other 0.8.
    assert outcome.tests == [
        {"name": "test_large", "score": 40, "max_score": 40, "status": "passed",
         "visibility": "visible", "output": "", "output_format": "text"},
        {"name": "test_negative", "score": 40, "max_score": 40, "status": "passed",
         "visibility": "visible", "output": "", "output_format": "text"},
        {"name": "test_small", "score": 20, "max_score": 20, "status": "passed",
         "visibility": "visible", "output": "", "output_format": "text"},
    ]


def test_a_partly_failing_submission_loses_only_the_failed_weight(grade: Grade) -> None:
    outcome = grade(
        """
class TestAdd(StudentTestCase):
    @weight(0.2)
    def test_small(self):
        import student
        self.assertEqual(student.add(1, 2), 3, "adding 1 and 2")

    def test_large(self):
        import student
        self.assertEqual(student.add(5, 0), 5)
""",
        student="def add(a, b): return a - b\n",
    )
    outcome.assert_graded(80)
    small = outcome.test("test_small")
    assert (small["score"], small["max_score"], small["status"]) == (0, 20, "failed")
    assert small["output"] == "-1 != 3 : adding 1 and 2"
    assert "self.assertEqual(student.add(1, 2)" in outcome.stdout


def test_written_numbers_are_rounded_but_the_total_is_not_a_sum_of_rounded_numbers(
    grade: Grade,
) -> None:
    outcome = grade("""
class TestThirds(CrossgradeTestCase):
    def test_a(self): pass
    def test_b(self): pass
    def test_c(self): pass
""")
    outcome.assert_graded(100)
    assert [test["score"] for test in outcome.tests] == [33.33, 33.33, 33.33]


def test_weights_with_floating_point_error_are_accepted(grade: Grade) -> None:
    outcome = grade("""
class TestTenths(CrossgradeTestCase):
    @weight(0.1)
    def test_a(self): pass
    @weight(0.2)
    def test_b(self): pass
    @weight(0.7)
    def test_c(self): pass
""")
    outcome.assert_graded(100)


def test_a_zero_weight_test_reports_without_counting(grade: Grade) -> None:
    outcome = grade("""
class TestZero(CrossgradeTestCase):
    @weight(0.0)
    def test_advice(self): self.fail("consider adding comments")
    def test_rest(self): pass
""")
    outcome.assert_graded(100)
    assert outcome.test("test_advice")["output"] == "consider adding comments"
    assert outcome.test("test_advice")["max_score"] == 0


@pytest.mark.parametrize(("suite", "message"), [
    ("""
    @weight(5)
    def test_a(self): print("A TEST RAN")
""", "fraction"),
    ("""
    @weight(0.6)
    def test_a(self): print("A TEST RAN")
    @weight(0.6)
    def test_b(self): print("A TEST RAN")
""", "more than 1.0"),
    ("""
    @weight(1.0)
    def test_a(self): print("A TEST RAN")
    def test_b(self): print("A TEST RAN")
""", "test_b"),
    ("""
    @weight(0.6)
    def test_a(self): print("A TEST RAN")
""", "less than 1.0"),
    ("""
    @weight(True)
    def test_a(self): print("A TEST RAN")
""", "fraction"),
    ("""
    @weight(float("nan"))
    def test_a(self): print("A TEST RAN")
""", "fraction"),
    ("    pass\n", "no tests"),
])
def test_invalid_weights_stop_the_run_before_any_test(
    grade: Grade, suite: str, message: str,
) -> None:
    outcome = grade("class TestBad(CrossgradeTestCase):\n" + suite)
    outcome.assert_instructor_fault(message)
    assert len(outcome.tests) == 1
    assert "A TEST RAN\n" not in outcome.stdout.splitlines(keepends=True)


def test_weight_on_a_class_is_rejected(grade: Grade) -> None:
    grade("""
@weight(0.5)
class TestBad(CrossgradeTestCase):
    def test_a(self): pass
""").assert_instructor_fault("@weight")


def test_shared_and_platform_tests_both_run_in_that_order(grade: Grade) -> None:
    extra = """
from crossgrade import CrossgradeTestCase

class TestExtra(CrossgradeTestCase):
    def test_{name}(self): pass
"""
    outcome = grade("""
class TestShared(CrossgradeTestCase):
    def test_shared(self): pass
""", course={
        "platforms/gradescope/tests/test_gs.py": extra.format(name="gradescope_only"),
        # No __init__.py anywhere here: a nested test must still be found.
        "platforms/common/tests/unit/deep/test_nested.py": extra.format(name="nested"),
    })
    outcome.assert_graded(100)
    assert [test["name"] for test in outcome.tests] == [
        "test_shared", "test_nested", "test_gradescope_only"]


def test_a_test_collected_twice_stops_the_run(grade: Grade) -> None:
    # Its weight would be checked once and earned twice, for a score of 150.
    outcome = grade("""
class TestShared(CrossgradeTestCase):
    @weight(0.5)
    def test_a(self): pass
""", course={"platforms/gradescope/tests/test_gs.py": """
from platforms.common.tests.test_suite import TestShared

class TestExtra(TestShared): pass
"""})
    outcome.assert_instructor_fault("more than once", "TestShared.test_a")


@pytest.mark.parametrize("test", [
    "async def test_a(self): self.fail()",
    "def test_a(self): yield self.fail()",
    "async def test_a(self): yield self.fail()",
])
def test_a_test_whose_body_would_never_run_stops_the_run(grade: Grade, test: str) -> None:
    grade(f"""
class TestNeverRuns(CrossgradeTestCase):
    {test}
""").assert_instructor_fault("TestNeverRuns.test_a", "never run")


def test_an_async_test_case_works(grade: Grade) -> None:
    grade("""
class TestAsync(CrossgradeTestCase, unittest.IsolatedAsyncioTestCase):
    async def test_a(self): self.fail("wrong")
    async def test_b(self): pass
""").assert_graded(50)
