"""Which failures cost one test, which stop the run, and who is told what."""

import json
import os
from pathlib import Path

import pytest

from conftest import Grade
from crossgrade.adapters.gradescope import GradescopeAdapter


@pytest.fixture
def grade(grade_anywhere: Grade) -> Grade:
    """These rules are the same on every platform."""
    return grade_anywhere


def test_a_student_exception_fails_only_that_test(grade: Grade) -> None:
    outcome = grade(
        """
class TestSort(StudentTestCase):
    def test_empty(self):
        import student
        secret_expected_answer = []
        self.assertEqual(student.first([]), secret_expected_answer)

    def test_one(self):
        import student
        self.assertEqual(student.first([4]), 4)
""",
        student="def first(items):\n    return items[0]\n",
    )
    outcome.assert_graded(50)
    output = outcome.test("test_empty")["output"]
    assert output == (
        '  File "student.py", line 2, in first\n'
        "    return items[0]\n"
        "IndexError: list index out of range"
    )
    assert "secret_expected_answer" in outcome.stdout


@pytest.mark.parametrize("lookup", [
    "import student; solve = student.solve",
    "from student import solve",
])
def test_a_misnamed_function_fails_only_the_tests_that_use_it(
    grade: Grade, lookup: str,
) -> None:
    outcome = grade(
        f"""
class TestSolve(StudentTestCase):
    def test_solve(self):
        {lookup}
        self.assertEqual(solve(), 1)

    def test_other(self):
        import student
        self.assertEqual(student.other(), 2)
""",
        student="def slove(): return 1\ndef other(): return 2\n",
    )
    outcome.assert_graded(50)
    output = outcome.test("test_solve")["output"]
    assert "solve" in output
    assert "test_suite.py" not in output


def test_a_student_syntax_error_in_a_test_body_fails_that_test(grade: Grade) -> None:
    outcome = grade(
        """
class TestSyntax(StudentTestCase):
    def test_import(self):
        import student
    def test_other(self): pass
""",
        student="x = 1\ndef broken(:\n",
    )
    outcome.assert_graded(50)
    output = outcome.test("test_import")["output"]
    assert 'File "student.py", line 2' in output
    assert "def broken(:" in output


@pytest.mark.parametrize("raises", [
    "raise SystemExit(0)",
    "class Odd(Exception):\n        def __str__(self): raise ValueError\n    raise Odd",
    "import sys; sys.stdout.close(); raise ValueError",
    "raise ValueError('\\ud800')",
    "return run()",
    "assert False",
])
def test_unusual_student_exceptions_still_fail_only_that_test(
    grade: Grade, raises: str,
) -> None:
    outcome = grade(
        """
class TestRun(StudentTestCase):
    def test_a(self):
        import student
        student.run()
    def test_b(self): pass
""",
        student=f"def run():\n    {raises}\n",
    )
    outcome.assert_graded(50)
    assert 'File "student.py"' in outcome.test("test_a")["output"]
    assert_valid_unicode(outcome.results)


def assert_valid_unicode(results: object) -> None:
    """A platform's database can refuse anything else, and the grade with it."""
    json.dumps(results, ensure_ascii=False).encode()


def test_a_file_name_that_is_not_valid_unicode_can_be_reported(grade: Grade) -> None:
    def add_link(submission: Path) -> None:
        os.symlink(b"/etc/passwd", os.fsencode(submission) + b"/bad\xff")

    outcome = grade("""
class TestRun(CrossgradeTestCase):
    def test_a(self): pass
""", prepare=add_link)
    outcome.assert_submission_fault("lead out of it", "bad")
    assert_valid_unicode(outcome.results)


def test_a_student_thread_left_running_does_not_hang_the_run(grade: Grade) -> None:
    grade(
        """
class TestRun(StudentTestCase):
    def test_a(self):
        import student
""",
        student="import threading, time\n"
                "threading.Thread(target=lambda: time.sleep(1000)).start()\n",
    ).assert_graded(100)


def test_a_missing_file_stops_the_run_unless_the_test_checks_for_it(grade: Grade) -> None:
    guarded = """
class TestFile(StudentTestCase):
    def test_import(self):
        if not (self.student_dir / "student.py").exists():
            self.fail("no student.py was submitted")
        import student
    def test_other(self): pass
"""
    outcome = grade(guarded)
    outcome.assert_graded(50)
    assert outcome.test("test_import")["output"] == "no student.py was submitted"

    grade("""
class TestFile(StudentTestCase):
    def test_import(self):
        import student
""").assert_instructor_fault("ModuleNotFoundError", "Phase: test")


def test_a_bug_in_a_test_stops_the_run_and_hides_completed_tests(grade: Grade) -> None:
    outcome = grade("""
class TestBug(CrossgradeTestCase):
    def test_a(self): pass
    def test_b(self): self.fail("wrong")
    def test_c(self): {}["missing"]
    def test_d(self): print("RAN AFTER THE HALT")
""")
    outcome.assert_instructor_fault(
        "KeyError", "test_suite.TestBug.test_c", '{}["missing"]')
    assert [test["name"] for test in outcome.tests[1:]] == ["test_a", "test_b"]
    assert "Tests that ran: 2" in outcome.tests[0]["output"]
    assert "KeyError" not in outcome.results["output"]
    assert "\nRAN AFTER THE HALT" not in outcome.stdout


@pytest.mark.parametrize(("body", "message"), [
    ("with self.subTest(i=1): self.assertTrue(True)", "subTest"),
    ("with self.subTest(i=1): self.assertTrue(False)", "subTest"),
    ("self.skipTest('later')", "later"),
    ("raise unittest.SkipTest('later')", "later"),
    ("self.cur_test.score = 0.5", "cur_test"),
])
def test_unsupported_features_stop_the_run(grade: Grade, body: str, message: str) -> None:
    outcome = grade(f"""
class TestUnsupported(CrossgradeTestCase):
    def test_a(self):
        {body}
""")
    outcome.assert_instructor_fault(message, "supported yet")


@pytest.mark.parametrize(("decorator", "body"), [
    ("unittest.expectedFailure", "self.fail()"),
    ("unittest.expectedFailure", "pass"),
    ("unittest.skip('later')", "pass"),
])
def test_unsupported_decorators_stop_the_run(
    grade: Grade, decorator: str, body: str,
) -> None:
    grade(f"""
class TestUnsupported(CrossgradeTestCase):
    @{decorator}
    def test_a(self): {body}
""").assert_instructor_fault("supported yet")


def test_a_module_that_skips_itself_stops_the_run(grade: Grade) -> None:
    grade("raise unittest.SkipTest('later')").assert_instructor_fault("supported yet")


def test_a_test_that_is_not_a_crossgrade_test_stops_the_run(grade: Grade) -> None:
    grade("""
class TestPlain(unittest.TestCase):
    def test_a(self): pass
""").assert_instructor_fault("CrossgradeTestCase", "TestPlain")


@pytest.mark.parametrize("broken", [
    "import no_such_module\n",
    "def broken(:\n",
    "def load_tests(loader, tests, pattern): {}['missing']\n",
])
def test_one_broken_test_file_stops_the_whole_run(grade: Grade, broken: str) -> None:
    outcome = grade("""
class TestGood(CrossgradeTestCase):
    def test_a(self): print("A TEST RAN")
""", course={"platforms/common/tests/test_zbroken.py": broken})
    outcome.assert_instructor_fault("test_zbroken", "Fault: instructor")
    assert "\nA TEST RAN" not in outcome.stdout


@pytest.mark.parametrize("hook", [
    "@classmethod\n    def setUpClass(cls)",
    "@classmethod\n    def tearDownClass(cls)",
    "def setUp(self)",
    "def tearDown(self)",
])
def test_a_failed_assertion_outside_a_test_body_is_the_instructors(
    grade: Grade, hook: str,
) -> None:
    grade(f"""
class TestHook(CrossgradeTestCase):
    {hook}:
        assert False, "reference file is missing"
    def test_a(self): pass
""").assert_instructor_fault("reference file is missing", "TestHook")


def test_a_patched_setup_is_not_mistaken_for_a_patched_test_body(grade: Grade) -> None:
    grade("""
from unittest import mock

class TestPatched(CrossgradeTestCase):
    @mock.patch("os.getcwd")
    def setUp(self, _): assert False, "setup broke"
    @mock.patch("os.getcwd")
    def test_a(self, _): pass
""").assert_instructor_fault("setup broke")


def test_a_patched_test_can_still_fail_normally(grade: Grade) -> None:
    outcome = grade("""
from unittest import mock

class TestPatched(CrossgradeTestCase):
    @mock.patch("os.getcwd")
    @weight(1.0)
    def test_a(self, _): self.fail("wrong")
""")
    outcome.assert_graded(0)
    assert outcome.test("test_a")["output"] == "wrong"


def test_a_student_error_outside_a_test_body_is_inferred_to_be_the_submissions(
    grade: Grade,
) -> None:
    outcome = grade(
        """
class TestImport(StudentTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import student
    def test_a(self): pass
""",
        student="def broken(:\n",
    )
    outcome.assert_submission_fault("SyntaxError", "Phase: setUpClass")
    assert "SyntaxError" in outcome.results["output"]
    assert "contact your instructor" in outcome.results["output"]


def test_an_instructor_can_declare_a_submission_ungradable(grade: Grade) -> None:
    outcome = grade("""
class TestCompile(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        raise UngradableSubmissionError("main.c doesn't compile")
    def test_a(self): pass
""")
    outcome.assert_submission_fault("main.c doesn't compile")
    assert "main.c doesn't compile" in outcome.results["output"]
    assert "contact" not in outcome.results["output"]


@pytest.mark.parametrize("error", ["UngradableInstructorError", "UngradableError"])
def test_an_instructor_can_declare_their_own_environment_broken(
    grade: Grade, error: str,
) -> None:
    # Raised with student code on the stack, which would otherwise blame the student.
    outcome = grade(
        f"""
class TestEnvironment(StudentTestCase):
    def test_a(self):
        import student
        def helper(): raise {error}("the reference binary is missing")
        student.call(helper)
""",
        student="def call(f): return f()\n",
    )
    outcome.assert_instructor_fault("the reference binary is missing")
    assert "reference binary" not in outcome.results["output"]


@pytest.mark.parametrize("lookup", [
    "import package; package.solve", "from package import solve",
])
def test_a_misnamed_function_in_a_package_without_an_init_file(
    grade: Grade, lookup: str,
) -> None:
    grade(f"""
class TestPackage(StudentTestCase):
    def test_a(self):
        {lookup}
    def test_b(self): pass
""", submission={"package/part.py": ""}).assert_graded(50)


def test_a_deleted_working_directory_still_produces_a_result(grade: Grade) -> None:
    grade(
        """
class TestGone(StudentTestCase):
    def test_a(self):
        import student
        student.run()
    def test_b(self): pass
""",
        student="""
import os, tempfile
def run():
    with tempfile.TemporaryDirectory() as directory:
        os.chdir(directory)
    exec(compile("1 / 0", "generated.py", "exec"))
""",
    ).assert_graded(50)


def test_a_link_to_a_test_file_does_not_show_its_source(grade: Grade) -> None:
    outcome = grade(
        """
import os

class TestLink(StudentTestCase):
    def test_a(self):
        os.symlink(__file__, self.student_dir / "leak.py")
        import student
        student.run()

def helper(): raise ValueError("SECRET" + "_ANSWER")
""",
        student="""
def run():
    import leak
    leak.helper()
""",
    )
    output = outcome.test("test_a")["output"]
    assert "leak.helper()" in output
    assert '"SECRET" +' not in output


def test_misusing_crossgrade_in_a_callback_is_not_blamed_on_the_student(
    grade: Grade,
) -> None:
    grade(
        """
class TestCallback(StudentTestCase):
    def test_a(self):
        import student
        student.call(lambda: self.subTest(i=1))
""",
        student="def call(f): return f()\n",
    ).assert_instructor_fault("subTest")


@pytest.mark.parametrize("call", [
    "student.Stack().push(1)",
    "student.Stack.empty()",
])
def test_a_missing_method_fails_only_the_tests_that_use_it(grade: Grade, call: str) -> None:
    outcome = grade(
        f"""
class TestStack(StudentTestCase):
    def test_a(self):
        import student
        {call}
    def test_b(self): pass
""",
        student="class Stack:\n    def psuh(self, item): pass\n",
    )
    outcome.assert_graded(50)
    output = outcome.test("test_a")["output"]
    assert "Stack" in output
    assert "test_suite.py" not in output


@pytest.mark.parametrize("call", ["student.make().push(1)", "self.helper()"])
def test_a_missing_method_on_anything_else_stops_the_run(grade: Grade, call: str) -> None:
    grade(
        f"""
class TestStack(StudentTestCase):
    def test_a(self):
        import student
        {call}
""",
        student="def make(): return None\n",
    ).assert_instructor_fault("AttributeError")


def test_a_missing_method_outside_a_test_body_stops_the_run(grade: Grade) -> None:
    grade(
        """
class TestStack(StudentTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import student
        student.Stack().push(1)
    def test_a(self): pass
""",
        student="class Stack: pass\n",
    ).assert_submission_fault("AttributeError", "Phase: setUpClass")


def test_gradescopes_last_resort_is_a_valid_result_in_plain_text() -> None:
    results = json.loads(GradescopeAdapter.last_resort)
    assert (results["score"], results["output_format"]) == (0, "text")
