"""Running and compiling student programs, and what each person sees when one misbehaves."""

import subprocess
from pathlib import Path

import pytest

from conftest import Grade

DOUBLES = "print(int(input()) * 2)\n"
SEGFAULT = "int main(void) { volatile int *p = 0; return *p; }\n"
BACKGROUND = """
import subprocess, time
subprocess.Popen(["sleep", "300"])
print("done", flush=True)
"""


def test_output_is_graded_and_a_wrong_answer_shows_how_the_program_ran(
    grade: Grade,
) -> None:
    outcome = grade(
        """
class TestDoubles(CrossgradeTestCase):
    def test_right(self):
        result = self.run_student_program("python3 student.py", stdin="21\\n")
        self.assertEqual((result.exit_code, result.stdout), (0, "42\\n"))

    def test_wrong(self):
        result = self.run_student_program(
            ["python3", "student.py", "two words"], stdin="5\\n", env={"MODE": "fast"})
        self.assertEqual(result.stdout, "11\\n", "not doubled")
""",
        student=DOUBLES + "import sys; print('a warning', file=sys.stderr)\n",
    )
    outcome.assert_graded(50)
    assert outcome.test("test_right")["output"] == ""
    output = outcome.test("test_wrong")["output"]
    assert output.index("not doubled") < output.index("python3 student.py 'two words'")
    assert "MODE=fast" in output
    assert "stdin:\n5\n" in output
    assert "stdout:\n10\n" in output
    assert "stderr:\na warning" in output
    assert "exited with code 0" in output
    assert "stdin:\n5\n" in outcome.stdout


def test_a_crash_or_nonzero_exit_is_returned_for_the_test_to_judge(grade: Grade) -> None:
    outcome = grade(
        """
class TestExit(CrossgradeTestCase):
    def test_expected_exit(self):
        self.assertEqual(self.run_student_program("python3 student.py").exit_code, 3)

    def test_crash(self):
        self.compile_student_program("gcc crash.c -o crash")
        self.assertEqual(self.run_student_program("./crash").exit_code, -11)
        self.fail("it crashed")
""",
        student="raise SystemExit(3)\n", submission={"crash.c": SEGFAULT},
    )
    outcome.assert_graded(50)
    output = outcome.test("test_crash")["output"]
    assert "crashed: segmentation fault" in output
    assert "gcc" not in output, "a successful compile is left out"


def test_a_crash_inside_a_shell(grade: Grade) -> None:
    outcome = grade(
        """
class TestShell(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.compile_student_program("gcc *.c -o crash", shell=True)

    def test_direct(self):
        self.assertEqual(self.run_student_program("./crash; exit $?", shell=True).exit_code, 0)

    def test_pipe(self):
        result = self.run_student_program("./crash | sort", shell=True)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stderr, "")
""",
        submission={"crash.c": SEGFAULT},
    )
    outcome.assert_graded(0)
    assert "139 != 0" in outcome.test("test_direct")["output"]
    assert "crashed: segmentation fault" in outcome.test("test_direct")["output"]
    assert "Segmentation fault" in outcome.test("test_pipe")["output"]


def test_a_timeout_fails_only_its_test_and_can_be_caught(grade: Grade) -> None:
    outcome = grade(
        """
class TestSlow(CrossgradeTestCase):
    def test_uncaught(self):
        self.run_student_program("python3 student.py", timeout=1)

    def test_caught(self):
        with self.assertRaises(StudentProgramError) as caught:
            self.run_student_program("python3 student.py", timeout=1)
        self.assertTrue(caught.exception.result.timed_out)
        self.assertEqual(caught.exception.result.stdout, "partial\\n")
""",
        student="print('partial', flush=True)\nwhile True: pass\n",
    )
    outcome.assert_graded(50)
    output = outcome.test("test_uncaught")["output"]
    assert output.startswith("Your program was still running after 1 second")
    assert "stopped after 1 second" in output
    assert "partial" in output


@pytest.mark.parametrize("hidden", [False, True])
def test_a_timeout_in_setupclass_stops_the_run_and_describes_the_program(
    grade: Grade, hidden: bool,
) -> None:
    outcome = grade(
        f"""
class TestSlow(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_student_program("python3 student.py SECRET_ARGUMENT", stdin="SECRET_INPUT",
                                timeout=1, hide_details={hidden})
    def test_a(self): pass
""",
        student="print('hello ' + input(), flush=True)\nwhile True: pass\n",
    )
    outcome.assert_submission_fault("StudentProgramError", "Phase: setUpClass")
    message = outcome.results["output"]
    assert "stopped after 1 second" in message
    assert ("SECRET_ARGUMENT" in message) is not hidden
    assert ("hello SECRET_INPUT" in message) is not hidden
    assert "hello SECRET_INPUT" in outcome.stdout
    explanation = outcome.tests[0]["output"]
    assert "SECRET_ARGUMENT" in explanation
    assert "stdout:\nhello SECRET_INPUT" in explanation


def test_an_instructor_error_in_setupclass_shows_only_that_class_s_student_programs(
    grade: Grade,
) -> None:
    outcome = grade(
        """
class TestA(CrossgradeTestCase):
    def test_a(self): pass
    @classmethod
    def tearDownClass(cls): cls.run_student_program("python3 student.py", stdin="4")

class TestB(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        result = cls.run_student_program("python3 student.py", stdin="21", hide_details=True)
        assert result.stdout == "wrong"
    def test_b(self): pass
""",
        student=DOUBLES,
    )
    outcome.assert_ungradable("Phase: setUpClass", "stdin:\n21\nstdout:\n42")
    assert "stdout:\n8" not in outcome.tests[0]["output"]
    assert "42" not in outcome.results["output"]


def test_an_instructor_error_in_a_test_shows_the_student_programs_behind_it(grade: Grade) -> None:
    outcome = grade(
        """
class TestA(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls): cls.run_student_program("python3 student.py", stdin="4")
    def test_a(self):
        self.run_student_program("python3 student.py", stdin="21", hide_details=True)
        raise UngradableInstructorError("broken")
""",
        student=DOUBLES,
    )
    outcome.assert_ungradable("Phase: test", "stdout:\n8", "stdout:\n42")
    assert "42" not in outcome.results["output"]


def test_a_program_run_in_setupclass_is_shown_in_each_failure_of_that_class_only(
    grade: Grade,
) -> None:
    outcome = grade(
        """
class TestA(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = cls.run_student_program("python3 student.py FROM_SETUP", stdin="2")
    @classmethod
    def tearDownClass(cls):
        cls.run_student_program("python3 student.py FROM_TEARDOWN", stdin="2")
    def test_one(self): self.assertEqual(self.result.stdout, "5\\n")
    def test_two(self):
        self.run_student_program("python3 student.py FROM_TEST", stdin="3")
        self.fail("no")

class TestB(CrossgradeTestCase):
    def test_other(self): self.fail("no")
""",
        student=DOUBLES,
    )
    outcome.assert_graded(0)
    one, two = outcome.test("test_one")["output"], outcome.test("test_two")["output"]
    assert "run before the tests" in one
    assert "FROM_SETUP" in one
    assert "FROM_TEST" not in one
    assert two.index("FROM_SETUP") < two.index("FROM_TEST")
    assert outcome.test("test_other")["output"] == "no"


def test_a_program_run_in_setupclass_is_logged_even_if_every_test_passes(
    grade: Grade,
) -> None:
    outcome = grade(
        """
class TestA(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls): cls.run_student_program("python3 student.py", stdin="21")
    def test_one(self): pass
""",
        student=DOUBLES,
    )
    outcome.assert_graded(100)
    assert "stdout:\n42" in outcome.stdout


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_too_much_output_stops_the_program(grade: Grade, stream: str) -> None:
    outcome = grade(
        f"""
class TestLoud(CrossgradeTestCase):
    def test_a(self):
        try:
            self.run_student_program("python3 student.py", max_output=50_000)
        except StudentProgramError as error:
            self.assertEqual(len(error.result.{stream}_bytes), 50_000)
            raise
    def test_exactly_the_limit(self):
        result = self.run_student_program(["python3", "-c", "print('x' * 99, end='')"],
                                          max_output=99)
        self.assertEqual(len(result.stdout), 99)
""",
        student=f"import sys\nwhile True: sys.{stream}.write('spam' * 1000)\n",
    )
    outcome.assert_graded(50)
    output = outcome.test("test_a")["output"]
    assert f"wrote more than 50,000 bytes to {stream}" in output
    assert "40,000 characters left out" in output
    assert len(output) < 15_000


def test_a_compile_failure_in_setupclass_stops_the_run(grade: Grade) -> None:
    outcome = grade(
        """
class TestCompile(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.compile_student_program("gcc main.c -o main", hide_details=True)
    def test_a(self): pass
""",
        submission={"main.c": "int main(void) { return missing_name; }\n"},
    )
    outcome.assert_submission_fault("missing_name")
    assert "missing_name" in outcome.results["output"]


def test_a_compile_failure_in_a_test_fails_only_that_test(grade: Grade) -> None:
    outcome = grade(
        """
class TestCompile(CrossgradeTestCase):
    def test_bad(self): self.compile_student_program("gcc bad.c -o bad")
    def test_good(self):
        self.compile_student_program("gcc good.c -o good")
        self.assertEqual(self.run_student_program("./good").exit_code, 7)
    def test_silent(self): self.compile_student_program("false")
""",
        submission={"bad.c": "int main(void) { return missing_name; }\n",
                    "good.c": "int main(void) { return 7; }\n"},
    )
    assert [test["status"] for test in outcome.tests] == ["failed", "passed", "failed"]
    output = outcome.test("test_bad")["output"]
    assert output.count("error:") == 1, "the compiler's output is shown once"
    assert "gcc bad.c -o bad" in output
    assert "didn't compile" in outcome.test("test_silent")["output"]


def test_hidden_details_reach_only_the_instructor_and_the_test(grade: Grade) -> None:
    outcome = grade(
        """
class TestHidden(CrossgradeTestCase):
    def test_a(self):
        result = self.run_student_program(
            ["python3", "student.py", "ARG" + "_SECRET"], stdin="STDIN" + "_SECRET",
            env={"MODE": "ENV" + "_SECRET"}, hide_details=True)
        self.assertEqual(result.stdout, "OUT_STDIN_SECRET\\n")
        self.fail("wrong")
""",
        student="import sys\nprint('OUT_' + input())\nprint('ERR_SECRET', file=sys.stderr)\n"
                "sys.exit(4)\n",
    )
    outcome.assert_graded(0)
    assert "exited with code 4" in outcome.test("test_a")["output"]
    details = outcome.test("test_a (hidden from students)")
    assert details["visibility"] == "hidden"
    assert "in test_a" in details["output"], "it has the traceback"
    for secret in ("ARG", "STDIN", "ENV", "OUT_STDIN", "ERR"):
        assert f"{secret}_SECRET" in outcome.stdout
        assert f"{secret}_SECRET" in details["output"]
    outcome.tests.remove(details)
    assert "SECRET" not in str(outcome.results)


HIDES_DETAILS = """
class TestHidden(CrossgradeTestCase):
    def double(self, number, **options):
        return self.run_student_program("python3 student.py", stdin=number, **options).stdout

    def test_a_hidden(self): self.assertTrue(self.double("2", hide_details=True) == "5\\n")
    def test_b_passes(self): self.assertTrue(self.double("3", hide_details=True) == "6\\n")
    def test_c_shown(self): self.assertTrue(self.double("4") == "9\\n")
"""


def test_only_a_failure_with_hidden_details_gets_a_hidden_entry_after_it(grade: Grade) -> None:
    outcome = grade(HIDES_DETAILS, student=DOUBLES)
    outcome.assert_graded(33.33)
    assert [test["name"] for test in outcome.tests] == [
        "test_a_hidden", "test_a_hidden (hidden from students)", "test_b_passes", "test_c_shown",
    ]
    details = outcome.tests[1]
    assert (details["score"], details["max_score"]) == (0, 0)
    assert "stdout:\n4" in details["output"]


def test_hidden_details_are_kept_when_a_later_test_stops_the_run(grade: Grade) -> None:
    outcome = grade(
        HIDES_DETAILS + "    def test_d_stops(self): raise UngradableSubmissionError('stop')\n",
        student=DOUBLES,
    )
    assert "stdout:\n4" in outcome.test("test_a_hidden (hidden from students)")["output"]
    assert {test["visibility"] for test in outcome.tests} == {"hidden"}
    assert "Tests that ran: 3" in outcome.tests[0]["output"]


def test_ways_to_write_a_command(grade: Grade) -> None:
    grade(
        """
class TestCommands(CrossgradeTestCase):
    def args(self, command, **options):
        return self.run_student_program(command, **options).stdout.splitlines()

    def test_list(self):
        self.assertEqual(self.args(["python3", "student.py", "a b", "*", "|"]), ["a b", "*", "|"])
        self.assertEqual(self.args(["python3", self.student_dir / "student.py", "a"]), ["a"])
    def test_string(self):
        self.assertEqual(self.args("python3 student.py 'a b' \\"*\\" \\\\* \\"it's\\""),
                         ["a b", "*", "*", "it's"])
    def test_shell(self):
        self.assertEqual(self.args("python3 student.py s*.py | sort", shell=True), ["student.py"])
    def test_bash(self):
        self.assertEqual(self.args(["bash", "-c", "[[ a == a ]] && echo yes"]), ["yes"])
""",
        student="import sys\nprint(*sys.argv[1:], sep='\\n')\n",
    ).assert_graded(100)


@pytest.mark.parametrize("call", [
    '"python3 *.py"',
    '"python3 student.py | sort"',
    '"python3 student.py > out.txt"',
    '''"python3 student.py \\"$HOME\\""''',
    '"python3 student.py; ls"',
])
def test_shell_syntax_without_a_shell_is_the_instructors_mistake(
    grade: Grade, call: str,
) -> None:
    grade(f"""
class TestCommands(CrossgradeTestCase):
    def test_a(self): self.run_student_program({call})
""", student="").assert_instructor_fault("shell=True")


@pytest.mark.parametrize(("call", "message"), [
    ('"gccc main.c"', "no command named gccc"),
    ('"student.py"', "Did you mean ./student.py?"),
    ('"/no/such/tool"', "/no/such/tool"),
    ('""', "empty"),
    ('[]', "empty"),
    ('"echo \'"', "can't be split"),
    ('["echo", 3]', "must be text"),
    ('["echo", "\\0"]', "can't be used"),
    ('["echo"], shell=True', "as a string"),
    ('"echo", timeout=0', "timeout"),
    ('"echo", max_output=0', "max_output"),
    ('"echo", stdin=b"x"', "stdin must be text"),
    ('"echo", stdin=Path("input.txt")', "absolute"),
    ('"echo", stdin=Path("/no/such/input")', "/no/such/input"),
    ('"echo", cwd="/no/such/directory"', "/no/such/directory"),
    ('"echo", env={"A=B": "C"}', "A=B"),
    ('"echo", env={"A": 1}', "must be text"),
])
def test_a_mistake_in_a_call_is_the_instructors(
    grade: Grade, call: str, message: str,
) -> None:
    grade(f"""
class TestCalls(CrossgradeTestCase):
    def test_a(self): self.run_student_program({call})
""", student="").assert_instructor_fault(message, "Fault: instructor")


def test_stdin_can_be_a_file_kept_with_the_tests(grade: Grade) -> None:
    grade(
        """
class TestInput(CrossgradeTestCase):
    def test_a(self):
        result = self.run_student_program(
            "python3 student.py", stdin=Path(__file__).parent / "input.txt")
        self.assertEqual(result.stdout, "42\\n")
        self.assertEqual(result.stdin, "21\\n")
""",
        student=DOUBLES, course={"platforms/common/tests/input.txt": "21\n"},
    ).assert_graded(100)


def test_a_large_stdin_and_output_do_not_deadlock(grade: Grade) -> None:
    grade("""
class TestLarge(CrossgradeTestCase):
    def test_echoed(self):
        text = "x" * 3_000_000
        self.assertEqual(len(self.run_student_program("cat", stdin=text).stdout), len(text))
    def test_ignored(self):
        self.assertEqual(self.run_student_program("true", stdin="x" * 3_000_000).exit_code, 0)
""").assert_graded(100)


@pytest.mark.parametrize(("call", "message"), [
    ('"./main"', "no file named main"),
    ('"./student.py"', "student.py is not an executable file"),
    ('"python3 student.py", cwd="src"', "no usable directory named src"),
])
def test_something_missing_from_the_submission_fails_the_test(
    grade: Grade, call: str, message: str,
) -> None:
    outcome = grade(f"""
class TestMissing(CrossgradeTestCase):
    def test_a(self): self.run_student_program({call})
    def test_b(self): pass
""", student="#!/usr/bin/env python3\n")
    outcome.assert_graded(50)
    assert message in outcome.test("test_a")["output"]


def test_a_script_with_a_missing_interpreter_fails_the_test(grade: Grade) -> None:
    outcome = grade("""
class TestScript(CrossgradeTestCase):
    def test_a(self):
        self.run_student_program("chmod +x student.py")
        self.run_student_program("./student.py")
    def test_b(self): pass
""", student="#!/no/such/interpreter\n")
    outcome.assert_graded(50)
    assert "could not be started" in outcome.test("test_a")["output"]


def test_output_that_is_not_text(grade: Grade) -> None:
    grade(
        """
class TestBinary(CrossgradeTestCase):
    def test_a(self):
        result = self.run_student_program("python3 student.py")
        self.assertEqual(result.stdout, "a\\ufffdb\\r\\n")
        self.assertEqual(result.stdout_bytes, b"a\\xffb\\r\\n")
""",
        student="import sys\nsys.stdout.buffer.write(b'a\\xffb\\r\\n')\n",
    ).assert_graded(100)


def test_a_background_process_does_not_delay_the_result(grade: Grade) -> None:
    grade(
        """
import time

class TestBackground(CrossgradeTestCase):
    def test_a(self):
        start = time.monotonic()
        result = self.run_student_program("python3 student.py", timeout=30)
        self.assertEqual(result.stdout, "done\\n")
        self.assertLess(time.monotonic() - start, 10)
""",
        student=BACKGROUND,
    ).assert_graded(100)


def test_the_environment_is_built_from_scratch(
    grade: Grade, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BASIC_AUTH", "HARNESS_SECRET")
    grade(
        """
import json, os

class TestEnvironment(CrossgradeTestCase):
    def test_a(self):
        self.assertEqual(os.environ["BASIC_AUTH"], "HARNESS_SECRET")
        result = self.run_student_program("python3 student.py", env={"ADDED": "yes"})
        env = json.loads(result.stdout)
        self.assertEqual(env.pop("ADDED"), "yes")
        env.pop("LC_CTYPE", None)
        env.pop("__CF_USER_TEXT_ENCODING", None)
        self.assertEqual(set(env), {"PATH", "HOME", "USER", "LANG"})
        self.assertEqual(result.env["ADDED"], "yes")

    def test_python_is_the_courses(self):
        result = self.run_student_program(
            ["python3", "-c", "import sys; print(sys.version_info[:2])"])
        self.assertEqual(result.stdout, f"{sys.version_info[:2]}\\n")
""",
        student="import json, os\nprint(json.dumps(dict(os.environ)))\n",
    ).assert_graded(100)


def test_a_program_can_start_in_a_subdirectory(grade: Grade) -> None:
    outcome = grade(
        """
class TestDirectory(CrossgradeTestCase):
    def test_a(self):
        result = self.run_student_program("python3 main.py", cwd="src")
        self.assertEqual(result.cwd, self.student_dir / "src")
        self.assertEqual(result.stdout, "here\\n")
        self.fail("no")
""",
        submission={"src/main.py": "print(open('data.txt').read())\n", "src/data.txt": "here"},
    )
    outcome.assert_graded(0)
    assert "Directory: src" in outcome.test("test_a")["output"]


@pytest.mark.parametrize("make", [
    "ln -s /etc/passwd out.txt",
    "ln -s ../submission_metadata.json out.txt",
    "mkfifo out.txt",
])
def test_a_submission_with_an_escaping_link_or_a_pipe_is_not_graded(
    grade: Grade, make: str,
) -> None:
    outcome = grade("""
class TestAny(CrossgradeTestCase):
    def test_a(self): print("A TEST RAN")
""", prepare=lambda root: subprocess.run(make, shell=True, cwd=root, check=True))
    outcome.assert_submission_fault("out.txt")
    assert "out.txt" in outcome.results["output"]
    assert "\nA TEST RAN" not in outcome.stdout


def test_a_submission_nested_too_deeply_is_the_students_to_fix(grade: Grade) -> None:
    def nest(root: Path) -> None:
        for depth in range(1, 1201):
            (root / ("d/" * depth)).mkdir()

    grade("""
class TestAny(CrossgradeTestCase):
    def test_a(self): pass
""", prepare=nest).assert_submission_fault("nested too deeply")


def test_a_link_within_the_submission_is_kept(grade: Grade) -> None:
    def link(root: Path) -> None:
        (root / "alias.txt").symlink_to("student.py")

    grade("""
class TestAny(CrossgradeTestCase):
    def test_a(self):
        self.run_student_program("true")
        self.assertEqual((self.student_dir / "alias.txt").read_text(), "text")
""", student="text", prepare=link).assert_graded(100)


@pytest.mark.parametrize("make", ["ln -s /etc/passwd out.txt", "mkfifo out.txt"])
def test_a_link_or_pipe_a_program_leaves_is_removed_and_fails_the_test(
    grade: Grade, make: str,
) -> None:
    outcome = grade(f"""
class TestLeft(CrossgradeTestCase):
    def test_a(self): self.run_student_program("{make}")
    def test_b(self): self.assertFalse((self.student_dir / "out.txt").is_symlink())
    def test_c(self): self.assertFalse((self.student_dir / "out.txt").exists())
""")
    assert [test["status"] for test in outcome.tests] == ["failed", "passed", "passed"]
    assert "named pipe, a link" in outcome.test("test_a")["output"]
    assert "'out.txt'" in outcome.stdout


def test_an_assertion_about_a_crash_in_setupclass_is_still_the_instructors(
    grade: Grade,
) -> None:
    grade("""
class TestSetUp(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        assert cls.run_student_program("false").exit_code == 0, "it failed"
    def test_a(self): pass
""").assert_instructor_fault("it failed")


def test_the_log_says_when_isolation_is_off(grade: Grade, request: pytest.FixtureRequest) -> None:
    outcome = grade("""
class TestAny(CrossgradeTestCase):
    def test_a(self): pass
""")
    is_local = request.node.name.endswith("[local]")
    assert ("Isolation is off" in outcome.stdout) is is_local


SLOW = "print('hello ' + input(), flush=True)\nwhile True: pass\n"
TIMES_OUT = """run_student_program("python3 student.py", stdin="SECRET", timeout=1, hide_details=True)"""


@pytest.mark.parametrize("suite", [
    f"""
def setUpModule(): CrossgradeTestCase.{TIMES_OUT}
class TestA(CrossgradeTestCase):
    def test_a(self): pass
""",
    f"""
CrossgradeTestCase.{TIMES_OUT}
class TestA(CrossgradeTestCase):
    def test_a(self): pass
""",
    f"""
class Base(CrossgradeTestCase):
    @classmethod
    def helper(cls): cls.{TIMES_OUT}
class TestA(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls): Base.helper()
    def test_a(self): pass
""",
], ids=["setUpModule", "import", "another class"])
def test_a_stopped_run_always_shows_the_instructor_the_student_program(
    grade: Grade, suite: str,
) -> None:
    outcome = grade(suite, student=SLOW)
    outcome.assert_ungradable("stdin:\nSECRET\nstdout:\nhello SECRET")
    assert "SECRET" not in outcome.results["output"]


def test_a_student_program_run_through_another_class_belongs_to_the_class_being_set_up(
    grade: Grade,
) -> None:
    outcome = grade(
        """
class Base(CrossgradeTestCase):
    @classmethod
    def double(cls, number):
        return cls.run_student_program("python3 student.py", stdin=number, hide_details=True)

class TestA(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls): cls.result = Base.double("21")
    def test_a(self): self.fail("no")

class TestB(TestA):
    @classmethod
    def setUpClass(cls): super().setUpClass()
    def test_b(self): self.fail("no")
""",
        student=DOUBLES,
    )
    outcome.assert_graded(0)
    shown = [test for test in outcome.tests if test["visibility"] == "visible"]
    hidden = [test for test in outcome.tests if test["visibility"] == "hidden"]
    assert len(shown) == len(hidden) == 3
    assert all(test["output"].count("run before the tests") == 1 for test in shown)
    assert all(test["output"].count("stdout:\n42") == 1 for test in hidden)


def test_a_failure_in_teardownclass_shows_what_setupclass_ran(grade: Grade) -> None:
    outcome = grade(
        """
class TestA(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = cls.run_student_program("python3 student.py", stdin="21", hide_details=True)
    @classmethod
    def tearDownClass(cls):
        cls.run_student_program("python3 student.py", stdin="4")
        assert cls.result.stdout == "wrong"
    def test_a(self): pass
""",
        student=DOUBLES,
    )
    outcome.assert_ungradable("Phase: tearDownClass", "run before the tests", "stdout:\n42",
                              "run after the tests", "stdout:\n8")
    assert "42" not in outcome.results["output"]


def test_an_error_in_teardown_keeps_the_test_s_own_failure(grade: Grade) -> None:
    outcome = grade("""
class TestA(CrossgradeTestCase):
    def test_a(self): self.fail("FIRST_PROBLEM")
    def tearDown(self): raise RuntimeError("SECOND_PROBLEM")
""")
    outcome.assert_instructor_fault("FIRST_PROBLEM", "SECOND_PROBLEM")
    assert "PROBLEM" not in outcome.results["output"]


@pytest.mark.parametrize("definition", ["@classmethod\n    def setUpClass(): pass",
                                        "def setUpClass(self): pass"])
def test_a_setupclass_that_cannot_be_called_is_the_instructor_s_mistake(
    grade: Grade, definition: str,
) -> None:
    grade(f"""
class TestA(CrossgradeTestCase):
    {definition}
    def test_a(self): pass
""").assert_instructor_fault("Fault: instructor", "TypeError")


def test_the_score_is_not_given_away_when_a_course_hides_a_real_test(grade: Grade) -> None:
    outcome = grade(
        HIDES_DETAILS,
        student=DOUBLES,
        course={"platforms/gradescope/projections.py": """
from dataclasses import replace

from crossgrade.projection.common import denominate, sum_weighted
from crossgrade.projection.projection_set import ProjectionSet
from crossgrade.projection.transform import start
from crossgrade.targets.gradescope import (
    GradescopeModel, add_hidden_details, gradescope_ungradable, tell_withheld_total,
)

def hide_last(model):
    *others, last = model.tests
    return replace(model, tests=(*others, replace(last, visibility="hidden")))

PROJECTIONS = ProjectionSet(
    normal=(start(GradescopeModel) | sum_weighted() | denominate(100) | hide_last
            | tell_withheld_total() | add_hidden_details()),
    ungradable=start(GradescopeModel) | gradescope_ungradable(),
)
"""},
    )
    assert outcome.results["score"] == 33.33
    assert outcome.results["output"] == ""


def test_long_details_are_shortened_in_each_entry_but_not_in_the_log(grade: Grade) -> None:
    outcome = grade(
        """
class TestA(CrossgradeTestCase):
    def test_a(self):
        for number in range(8):
            self.run_student_program(["python3", "student.py", str(number)], hide_details=True)
        self.fail("no")
""",
        student="import sys\nprint(f'START_{sys.argv[1]}' + 'x' * 9_000)\n",
    )
    outcome.assert_graded(0)
    details = outcome.test("test_a (hidden from students)")["output"]
    assert details.startswith("Traceback")
    assert "characters left out" in details
    assert "START_7" in details
    assert len(details) < 21_000
    assert "START_" not in outcome.test("test_a")["output"]
    assert all(f"START_{number}" in outcome.stdout for number in range(8))


def test_a_test_s_whole_output_is_shortened_only_past_its_limit(grade: Grade) -> None:
    outcome = grade("""
class TestA(CrossgradeTestCase):
    def test_at_the_limit(self): self.fail("x" * 20_000)
    def test_past_the_limit(self): self.fail("x" * 20_001)
""")
    assert outcome.test("test_at_the_limit")["output"] == "x" * 20_000
    assert "[... 1 characters left out ...]" in outcome.test("test_past_the_limit")["output"]


def test_a_super_call_in_a_class_hook_does_not_lose_the_class(grade: Grade) -> None:
    outcome = grade(
        """
class TestA(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls): pass
    @classmethod
    def tearDownClass(cls): pass
    def test_a(self): pass

class TestB(TestA):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        TestA.setUpClass()
        cls.run_student_program("python3 student.py", stdin="21", hide_details=True)
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        raise RuntimeError
    def test_b(self): self.fail("no")
""",
        student=DOUBLES,
    )
    outcome.assert_instructor_fault("Phase: tearDownClass", "stdout:\n42")
    assert "stdout:\n42" in outcome.test("test_b (hidden from students)")["output"]
    assert "42" not in outcome.results["output"] + outcome.test("test_b")["output"]


def test_unusual_class_hooks_run_as_unittest_runs_them(grade: Grade) -> None:
    """Each of these broke when Crossgrade wrapped the hooks to see which class was running."""
    outcome = grade(
        """
from unittest import mock

class TestA(CrossgradeTestCase):
    def test_a(self): pass
class Files(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls): cls.files = "ready"
class TestB(TestA, Files):
    def test_b(self): self.assertEqual(self.files, "ready")

class Helper:
    @classmethod
    def prepare(cls): cls.prepared_by = cls.__name__
class TestC(CrossgradeTestCase):
    setUpClass = Helper.prepare
    def test_c(self): self.assertEqual(Helper.prepared_by, "Helper")

class TestD(CrossgradeTestCase):
    @classmethod
    @mock.patch("os.getlogin")
    def setUpClass(cls, getlogin):
        cls.run_student_program("python3 student.py", stdin="21", hide_details=True)
    def test_d(self): self.fail("no")
""",
        student=DOUBLES,
    )
    outcome.assert_graded(80)
    assert "stdout:\n42" in outcome.test("test_d (hidden from students)")["output"]
    assert "42" not in outcome.test("test_d")["output"]


def test_a_library_error_before_a_class_hook_starts_is_the_instructor_s_mistake(
    grade: Grade,
) -> None:
    grade("""
from unittest import mock

class TestA(CrossgradeTestCase):
    @classmethod
    @mock.patch("os.nonexistent", new=3)
    def setUpClass(cls): pass
    def test_a(self): pass
""").assert_instructor_fault("Fault: instructor", "AttributeError")


def test_a_failing_class_cleanup_shows_what_setupclass_ran(grade: Grade) -> None:
    outcome = grade(
        """
class TestA(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_student_program("python3 student.py", stdin="21", hide_details=True)
        cls.addClassCleanup(cls.clean_up)
    @classmethod
    def clean_up(cls):
        cls.run_student_program("python3 student.py", stdin="4")
        raise RuntimeError
    def test_a(self): pass
""",
        student=DOUBLES,
    )
    outcome.assert_instructor_fault("run before the tests", "stdout:\n42",
                                    "run after the tests", "stdout:\n8")
    assert "42" not in outcome.results["output"]


def test_a_student_exiting_in_teardownclass_still_shows_what_setupclass_ran(
    grade: Grade,
) -> None:
    outcome = grade(
        """
class TestA(StudentTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.run_student_program(["python3", "-c", "print(6 * 7)"], hide_details=True)
    @classmethod
    def tearDownClass(cls): import student
    def test_a(self): pass
""",
        student="raise SystemExit\n",
    )
    outcome.assert_ungradable("stdout:\n42")
    assert "42" not in outcome.results["output"]


@pytest.mark.parametrize("course", [
    {}, {"platforms/gradescope/projections.py": "raise ValueError('x' * 100_000)\n"},
], ids=["usual writer", "emergency writer"])
def test_a_huge_error_message_is_shortened(grade: Grade, course: dict[str, str]) -> None:
    outcome = grade(
        """
class TestA(StudentTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import student
    def test_a(self): pass
""",
        student="raise ValueError('x' * 100_000)\n", course=course,
    )
    texts = [outcome.results["output"], *(test["output"] for test in outcome.tests)]
    assert all(len(text) < 21_000 for text in texts)
    assert "not a grade" in outcome.results["output"]


def test_a_student_program_run_in_setupmodule_is_listed_under_the_first_class(
    grade: Grade,
) -> None:
    outcome = grade(
        """
def setUpModule(): CrossgradeTestCase.run_student_program("python3 student.py", stdin="21")
class TestA(CrossgradeTestCase):
    def test_a(self): self.fail("no")
class TestB(CrossgradeTestCase):
    def test_b(self): self.fail("no")
""",
        student=DOUBLES,
    )
    outcome.assert_graded(0)
    assert "stdout:\n42" in outcome.test("test_a")["output"]
    assert outcome.test("test_b")["output"] == "no"


def test_a_class_that_load_tests_returns_to_keeps_its_student_programs_apart(
    grade: Grade,
) -> None:
    outcome = grade(
        """
class TestA(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_student_program("python3 student.py", stdin="1")
        cls.addClassCleanup(cls.run_student_program, "python3 student.py", stdin="4")
    @classmethod
    def tearDownClass(cls): cls.run_student_program("python3 student.py", stdin="2")
    def test_first(self): pass
    def test_last(self): self.fail("no")
class TestB(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls): cls.run_student_program("python3 student.py", stdin="3")
    def test_b(self): self.fail("no")
class TestC(CrossgradeTestCase):
    def test_c(self): self.fail("no")

def load_tests(loader, tests, pattern):
    return unittest.TestSuite(
        [TestA("test_first"), TestB("test_b"), TestA("test_last"), TestC("test_c")])
""",
        student=DOUBLES,
    )
    outcome.assert_graded(25)
    shown = {name: outcome.test(name)["output"] for name in ("test_b", "test_last", "test_c")}
    assert "stdout:\n6" in shown["test_b"]
    assert "stdout:\n2" in shown["test_last"]
    assert shown["test_c"] == "no"
    assert all(output.count("Student program") <= 1 for output in shown.values())


def test_a_course_s_own_addclasscleanup_is_left_alone(grade: Grade) -> None:
    grade("""
class TestA(CrossgradeTestCase):
    @classmethod
    def addClassCleanup(cls, path): raise AssertionError("Crossgrade called this")
    def test_a(self): pass
""").assert_graded(100)


def test_a_student_program_run_during_import_is_not_listed_under_a_test(grade: Grade) -> None:
    outcome = grade(
        """
CrossgradeTestCase.run_student_program("python3 student.py", stdin="21")
class TestA(CrossgradeTestCase):
    def test_a(self): self.fail("no")
""",
        student=DOUBLES,
    )
    outcome.assert_graded(0)
    assert outcome.test("test_a")["output"] == "no"
    assert "stdout:\n42" in outcome.stdout


def test_a_test_the_student_interrupts_still_shows_what_it_ran(grade: Grade) -> None:
    outcome = grade(
        """
class TestA(StudentTestCase):
    def test_a(self):
        self.run_student_program(["python3", "-c", "print(6 * 7)"], hide_details=True)
        import student
""",
        student="raise KeyboardInterrupt\n",
    )
    outcome.assert_ungradable("stdout:\n42")
    assert "42" not in outcome.results["output"]
