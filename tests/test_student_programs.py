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


def test_an_instructor_error_in_setupclass_shows_only_that_class_s_programs(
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


def test_an_instructor_error_in_a_test_shows_the_programs_behind_it(grade: Grade) -> None:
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
