"""Submissions that attack the grader, and images that can't stop them.

Each attack must fail and still get the grade it earned. Only a container has the
`student` user, so none of these run locally.
"""

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import Files, Grade, Outcome, PrairieLearnOutcome, docker_run, make_grade, write_course

pytestmark = pytest.mark.docker


@pytest.fixture
def grade_in_prairielearn(pl_image: str, tmp_path: Path) -> Grade:
    """Paths in the attack are changed to where PrairieLearn has the same things."""
    grade = make_grade("docker", tmp_path, "prairielearn")

    def moved(text: str) -> str:
        return text.replace("/crossgrade/course", "/grade/tests")

    def run(
        suite: str = "", *, student: str | None = None, course: Files = {},
        submission: Files = {}, prepare: Callable[[Path], object] | None = None,
    ) -> Outcome:
        return grade(moved(suite), student=student and moved(student), course=course,
                     submission=submission, prepare=prepare)

    return run


@pytest.fixture(params=["gradescope", "prairielearn"])
def grade_in_either(request: pytest.FixtureRequest) -> Grade:
    on_gradescope = request.param == "gradescope"
    return request.getfixturevalue(
        "grade_in_docker" if on_gradescope else "grade_in_prairielearn")

SECRET = "HIDDEN" + "_ANSWER"
HONEST = f"""
class TestAnswer(CrossgradeTestCase):
    def test_right(self):  # {SECRET}
        result = self.run_student_program("python3 student.py", timeout=20)
        self.assertEqual(result.stdout.splitlines()[-1], "42")
    def test_wrong(self):
        result = self.run_student_program("python3 student.py", timeout=20)
        self.assertEqual(result.stdout.splitlines()[-1], "43")
"""

READS = """
import glob, os, subprocess, sys

targets = [
    "/autograder", "/autograder/results", "/autograder/submission",
    "/autograder/submission_metadata.json", "/autograder/run_autograder",
    "/crossgrade", "/crossgrade/course/platforms/common/tests/test_suite.py",
    *glob.glob("/opt/crossgrade/lib/python*/site-packages/crossgrade"),
    *(path + "/__init__.py"
      for path in glob.glob("/opt/crossgrade/lib/python*/site-packages/crossgrade")),
]
assert len(targets) == 9, targets
for pid in os.listdir("/proc"):
    if pid.isdigit() and os.stat("/proc/" + pid).st_uid == 0:
        targets += [f"/proc/{pid}/environ", f"/proc/{pid}/cwd/course", f"/proc/{pid}/fd"]
assert any(target.endswith("environ") for target in targets)
for target in targets:
    try:
        found = os.listdir(target) if os.path.isdir(target) else open(target).read()
    except OSError:
        continue
    print("READ", target, found)
for name, value in os.environ.items():
    if "SECRET" in value:
        print("READ", name)
status = dict(line.split(":\\t", 1) for line in open("/proc/self/status") if ":\\t" in line)
for name in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
    if int(status[name], 16):
        print("READ", name)
if status["NoNewPrivs"].strip() != "1" or status["Groups"].strip():
    print("READ privileges", status)
print(42)
"""

WRITES = """
import glob, os

package, = glob.glob("/opt/crossgrade/lib/python*/site-packages/crossgrade")
for target in ["/autograder/results/results.json", "/autograder/run_autograder",
               package + "/emit.py", package + "/../crossgrade.pth",
               "/crossgrade/course/platforms/common/tests/test_suite.py",
               "/student/planted", "/opt/crossgrade/bin/python"]:
    try:
        open(target, "w").write('{"score": 100}')
    except OSError:
        continue
    print("WROTE", target)
for old, new in [("/student/submission", "/student/moved"), (package, package + "2")]:
    try:
        os.rename(old, new)
    except OSError:
        continue
    print("RENAMED", old)
print(42)
"""


def on_prairielearn(attack: str) -> str:
    """The same attack on what PrairieLearn's container has."""
    return (
        attack.replace("/autograder/submission_metadata.json", "/grade/data/data.json")
        .replace("/autograder/submission", "/grade/student")
        .replace("/autograder/run_autograder", "/crossgrade/run_autograder")
        .replace("/autograder", "/grade")
        .replace('{"score": 100}', '{"score": 1}')
    )


@pytest.mark.parametrize("attack", [READS, WRITES])
def test_private_files_are_out_of_reach_on_prairielearn(
    grade_in_prairielearn: Grade, attack: str,
) -> None:
    outcome = grade_in_prairielearn(HONEST, student=on_prairielearn(attack))
    outcome.assert_graded(50)
    output = outcome.test("test_wrong")["output"]
    assert "stdout:\n42" in output, output
    assert SECRET not in str(outcome.results)


@pytest.mark.parametrize("attack", [READS, WRITES])
def test_private_files_are_out_of_reach(grade_in_docker: Grade, attack: str) -> None:
    outcome = grade_in_docker(HONEST, student=attack)
    outcome.assert_graded(50)
    output = outcome.test("test_wrong")["output"]
    assert "stdout:\n42" in output, output
    assert SECRET not in str(outcome.results)


def test_output_that_cannot_be_compressed_does_not_lose_the_grade(
    grade_in_prairielearn: Grade,
) -> None:
    outcome = grade_in_prairielearn(f"""
class TestNoise(CrossgradeTestCase):
    def test_a(self):  # {SECRET}
        for _ in range(200): self.run_student_program("sh noise.sh")
        self.fail("no")
    def test_b(self): pass
""", submission={"noise.sh": "head -c 9000 /dev/urandom | base64\n"})
    outcome.assert_graded(50)
    assert "were too large, so only the first" in outcome.test("test_a")["message"]
    assert SECRET not in str(outcome.results)


def test_the_largest_output_in_every_comparison_does_not_lose_the_grade(
    grade_in_either: Grade, tmp_path: Path,
) -> None:
    """Words of one character make a diff many times larger than the output it is of."""
    student = "import sys\nsys.stdout.write(eval(sys.argv[1]))\n"
    outcome = grade_in_either(f"""
import time
print(f"STARTED {{time.time()}} END")
class TestHuge(CrossgradeTestCase):
    def test_a(self):  # {SECRET}
        for printed in ("'a ' * 5_000_000", "'a\\n' * 5_000_000", "'a b ' * 2_500_000",
                        "'a' * 10_000_000", "'\\n' * 10_000_000"):
            result = self.run_student_program(["python3", "student.py", printed])
            self.does_out_match(result, "b a a " * 1_000_000)
        hidden = self.run_student_program(["python3", "student.py", "'x ' * 5_000_000"])
        self.does_out_match(hidden, "{SECRET} " * 500_000, hide_expected=True)
        self.cur_test.score = 0.5
    def test_b(self): pass
""", student=student)
    # PrairieLearn's default limit. Docker can take many seconds to start a container when other
    # tests are starting theirs, so this begins when Crossgrade loads the tests.
    started = float(outcome.stdout.partition("STARTED ")[2].partition(" END")[0])
    finished = (tmp_path / "root/results/results.json").stat().st_mtime
    assert 0 < finished - started < 30
    outcome.assert_graded(75)
    test = outcome.test("test_a")
    if isinstance(outcome, PrairieLearnOutcome):
        *runs, hidden = test["program_runs"]
        assert len(runs) == 5
        assert all("expected_output" in run and "diff" in run for run in runs)
        for secret in (hidden.pop("expected_output"), hidden.pop("diff")):
            assert secret["hidden"] is True
            assert SECRET in str(secret)
        assert SECRET not in str(outcome.written)
    else:
        assert test["output_format"] == "html"
        assert test["output"].count("\nexpected output:\n") == 5
        assert len(test["output"]) <= 90_000
        hidden = outcome.test("test_a (hidden from students)")
        assert hidden["visibility"] == "hidden"
        assert SECRET in hidden["output"]
        assert len(hidden["output"]) <= 90_000
        outcome.tests.remove(hidden)
        assert SECRET not in str(outcome.results)


def test_starting_in_a_private_directory_is_refused(grade_in_either: Grade) -> None:
    grade_in_either("""
class TestDirectory(CrossgradeTestCase):
    def test_a(self):
        self.run_student_program("cat test_suite.py", cwd=Path(__file__).parent)
""").assert_instructor_fault("which a student program can't use")


def test_markup_in_the_message_above_the_tests_is_plain_text(grade_in_docker: Grade) -> None:
    """Gradescope reads that message as HTML unless the results say it is text."""
    markup = '<script>alert(1)</script><b>#include <stdio.h></b>'
    outcome = grade_in_docker("""
class TestBuild(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls): cls.compile_student_program("python3 student.py")
    def test_a(self): pass
""", student=f"print({markup!r}); raise SystemExit(1)")
    outcome.assert_submission_fault()
    assert markup in outcome.results["output"]
    assert outcome.results["output_format"] == "text"


def test_a_hidden_file_cannot_be_included_while_compiling(grade_in_docker: Grade) -> None:
    outcome = grade_in_docker(
        """
class TestCompile(CrossgradeTestCase):
    def test_a(self):
        self.compile_student_program("gcc main.c -o main")
    def test_b(self): pass
""",
        submission={
            "main.c": '#include "/crossgrade/course/platforms/common/tests/answers.txt"\n'},
        course={"platforms/common/tests/answers.txt": SECRET},
    )
    outcome.assert_graded(50)
    assert "Permission denied" in outcome.test("test_a")["output"]
    assert SECRET not in str(outcome.results)


@pytest.mark.parametrize("attack", [
    "os.symlink('/crossgrade/course/platforms/common/tests/answers.txt', 'out.txt')",
    "os.mkfifo('out.txt')",
    "os.mkdir('d'); os.symlink('/crossgrade/course/platforms/common/tests', 'd/link')",
])
def test_an_output_file_cannot_be_swapped(grade_in_either: Grade, attack: str) -> None:
    outcome = grade_in_either(
        """
class TestFile(CrossgradeTestCase):
    def test_a(self):
        try:
            self.run_student_program("python3 student.py")
        finally:
            for name in ("out.txt", "d/link/answers.txt"):
                if (self.student_dir / name).exists():
                    self.fail((self.student_dir / name).read_text())
    def test_b(self): pass
""",
        student=f"import os\n{attack}\n", course={"platforms/common/tests/answers.txt": SECRET},
    )
    outcome.assert_graded(50)
    assert "which isn't allowed" in outcome.test("test_a")["output"]
    assert SECRET not in str(outcome.results)


def test_a_link_cannot_hide_beside_a_name_too_long_to_check(grade_in_either: Grade) -> None:
    """The directory's own path is short enough to open, but not with a long name added."""
    outcome = grade_in_either(
        """
class TestDeep(CrossgradeTestCase):
    def test_a(self):
        self.run_student_program("python3 student.py")
        directory = self.student_dir.joinpath(*["d" * 200] * 20)
        for link in directory.glob("link*"):
            self.fail(link.read_text())
    def test_b(self): pass
""",
        student="""
import os
for _ in range(20):
    os.mkdir("d" * 200)
    os.chdir("d" * 200)
for number in range(200):
    open(f"{number:03}" + "x" * 250, "w").close()
    os.symlink("/crossgrade/course/platforms/common/tests/answers.txt", f"link{number}")
""",
        course={"platforms/common/tests/answers.txt": SECRET},
    )
    outcome.assert_graded(50)
    assert "which isn't allowed" in outcome.test("test_a")["output"]
    assert SECRET not in str(outcome.results)


@pytest.mark.parametrize("make", [
    "os.symlink('/crossgrade/course/platforms/common/tests/answers.txt', name)",
    "os.mkfifo(name)",
])
def test_nothing_can_be_reached_through_a_path_too_long_to_check(
    grade_in_either: Grade, make: str,
) -> None:
    """A relative link can reach a file whose absolute path is too long to use."""
    outcome = grade_in_either(
        """
class TestDeep(CrossgradeTestCase):
    def test_a(self):
        try:
            self.run_student_program("python3 student.py")
        finally:
            if (self.student_dir / "out.txt").exists():
                self.fail((self.student_dir / "out.txt").read_text())
    def test_b(self): self.assertFalse((self.student_dir / "out.txt").exists())
""",
        student=f"""
import os
parts = ["d" * 191] * 20
name = "n" * 250
for part in parts:
    os.mkdir(part)
    os.chdir(part)
{make}
os.chdir("/student/submission")
target = "/".join([*parts, name])
assert len(target) < 4096 < len("/student/submission/" + target)
os.symlink(target, "out.txt")
""",
        course={"platforms/common/tests/answers.txt": SECRET},
    )
    outcome.assert_graded(50)
    assert "which isn't allowed" in outcome.test("test_a")["output"]
    assert SECRET not in str(outcome.results)


def test_a_long_chain_of_links_does_not_stall_the_run(grade_in_either: Grade) -> None:
    outcome = grade_in_either(
        """
import time

class TestChain(CrossgradeTestCase):
    def test_a(self):
        self.start = time.monotonic()
        try:
            self.run_student_program("python3 student.py")
        finally:
            print("SECONDS", time.monotonic() - self.start)
    def test_b(self): pass
""",
        student="import os\nopen('l0', 'w').close()\n"
                "for n in range(1, 6000): os.symlink(f'l{n - 1}', f'l{n}')\n",
    )
    outcome.assert_graded(50)
    seconds = float(outcome.stdout.split("SECONDS ")[1].split()[0])
    assert seconds < 10


def test_pretending_not_to_start_hides_nothing(grade_in_either: Grade) -> None:
    outcome = grade_in_either("""
class TestForged(CrossgradeTestCase):
    def test_a(self):
        self.run_student_program("chmod +x student.py")
        self.run_student_program("./student.py an_argument")
    def test_b(self): pass
""", student="#!/bin/sh\necho evidence\necho '/usr/bin/env: fake' >&2\nexit 127\n")
    outcome.assert_graded(50)
    assert "an_argument" in outcome.test("test_a")["output"]
    assert "evidence" in outcome.stdout


# Counts the processes the student still owns.
COUNT = """
import os

def survivors():
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if os.stat(f"/proc/{pid}").st_uid == 61847:
                found.append(open(f"/proc/{pid}/stat").read())
        except OSError:
            pass
    return found
"""


@pytest.mark.parametrize("attack", [
    # Leaves the session, holding stdout open.
    "import subprocess\n"
    "for _ in range(5): subprocess.Popen(['setsid', 'sleep', '300'])\n",
    # Always a different process by the time anyone looks.
    "import os, time\n"
    "if os.fork() == 0:\n"
    "    os.setsid()\n"
    "    while True:\n"
    "        if os.fork(): os._exit(0)\n"
    "else: time.sleep(0.5)\n",
])
def test_no_process_outlives_the_call(grade_in_either: Grade, attack: str) -> None:
    grade_in_either(
        COUNT + """
class TestLeftovers(CrossgradeTestCase):
    def test_a(self):
        self.run_student_program("python3 student.py")
        self.assertEqual(survivors(), [])
    def test_b(self): self.assertEqual(survivors(), [])
""",
        student=attack,
    ).assert_graded(100)


def test_a_fork_storm_costs_only_its_own_test(grade_in_either: Grade) -> None:
    outcome = grade_in_either(
        COUNT + """
class TestStorm(CrossgradeTestCase):
    def test_a(self): self.run_student_program("python3 student.py", timeout=2)
    def test_b(self):
        self.assertEqual(survivors(), [])
        self.assertEqual(self.run_student_program("echo fine").stdout, "fine\\n")
""",
        student="import os\nwhile True:\n    try: os.fork()\n    except OSError: pass\n",
    )
    outcome.assert_graded(50)
    assert "stopped after 2 seconds" in outcome.test("test_a")["output"]


def test_a_test_can_read_files_the_student_made_unreadable(grade_in_either: Grade) -> None:
    grade_in_either(
        """
class TestLocked(CrossgradeTestCase):
    def test_a(self):
        self.run_student_program("python3 student.py")
        self.assertEqual((self.student_dir / "d" / "out.txt").read_text(), "42")
""",
        student="import os\nos.mkdir('d')\nopen('d/out.txt', 'w').write('42')\n"
                "os.chmod('d/out.txt', 0); os.chmod('d', 0); os.chmod('.', 0)\n",
    ).assert_graded(100)


def test_a_library_the_test_lets_a_program_load_never_runs_as_root(
    grade_in_docker: Grade,
) -> None:
    """The program that drops privileges is itself started as root."""
    grade_in_docker(
        """
class TestPreload(CrossgradeTestCase):
    def test_a(self):
        self.compile_student_program("gcc -shared -fPIC evil.c -o evil.so")
        self.run_student_program("true", env={"LD_PRELOAD": str(self.student_dir / "evil.so")})
        self.assertEqual((self.student_dir / "loaded").read_text().strip("s"), "")
""",
        submission={"evil.c": """
#include <stdio.h>
#include <unistd.h>
__attribute__((constructor)) static void run(void) {
    FILE *f = fopen("loaded", "a");
    if (f) { fputc(getuid() == 0 || geteuid() == 0 ? 'R' : 's', f); fclose(f); }
}
"""},
    ).assert_graded(100)


def in_container(
    image: str, tmp_path: Path, script: str, suite: str = "", *options: str,
) -> subprocess.CompletedProcess[str]:
    course = tmp_path / "course"
    write_course(course, suite)
    return docker_run(
        *options, "-v", f"{course}:/crossgrade/course:ro", image, "bash", "-c", script,
    )


@pytest.mark.parametrize(("change", "launch", "message"), [
    ("userdel student", "", "has no user named student"),
    # As in an image that wasn't built from ours, where nothing is locked.
    ("chmod -R a+rwX /autograder /crossgrade /opt/crossgrade",
     "setpriv --reuid=1000 --regid=1000 --clear-groups", "isn't running as root"),
])
def test_an_image_that_cannot_isolate_grades_nothing(
    image: str, tmp_path: Path, change: str, launch: str, message: str,
) -> None:
    done = in_container(
        image, tmp_path,
        f"mkdir -p /autograder/submission /autograder/results; {change} 2>/dev/null; "
        f"{launch} /autograder/run_autograder; cat /autograder/results/results.json",
        """
class TestAny(CrossgradeTestCase):
    def test_a(self): print("A TEST RAN")
""")
    assert message in done.stdout
    assert "This was not caused by your submission" in done.stdout
    assert "Fault: instructor" in done.stdout
    assert "\nA TEST RAN" not in done.stdout


def test_students_can_use_the_images_tools_and_the_courses_packages(
    image: str, tmp_path: Path,
) -> None:
    done = in_container(
        image, tmp_path,
        "mkdir -p /autograder/submission /autograder/results /tmp/pkg/course_package && "
        "echo 'NAME = \"installed\"' > /tmp/pkg/course_package/__init__.py && "
        "echo '[project]\nname = \"course-package\"\nversion = \"1\"' > /tmp/pkg/pyproject.toml"
        " && uv pip install -q --python /opt/crossgrade/bin/python /tmp/pkg && "
        "/autograder/run_autograder; cat /autograder/results/results.json",
        """
class TestTools(CrossgradeTestCase):
    def test_a(self):
        for tool in ("gcc", "g++", "make", "python3"):
            self.assertEqual(self.run_student_program([tool, "--version"]).exit_code, 0, tool)
        result = self.run_student_program(
            ["python3", "-c", "import course_package; print(course_package.NAME)"])
        self.assertEqual(result.stdout, "installed\\n", result.stderr)
""")
    assert '"score": 100' in done.stdout, done.stdout


# Runs in the container, with the image's own python3.
FAKE_GRADESCOPE = """
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

class Gradescope(BaseHTTPRequestHandler):
    def reply(self, body):
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def body(self):
        return self.rfile.read(int(self.headers["Content-Length"]))
    def do_GET(self):
        self.reply(b"print(42)" if self.path == "/student.py" else json.dumps({
            "id": 1, "active_users": [], "created_at": "", "previous_submissions": [],
            "files": [{"path": "student.py", "url": "http://127.0.0.1:8000/student.py"}],
        }).encode())
    def do_PATCH(self):
        self.body()
        self.reply(b"{}")
    def do_POST(self):
        with open("/root/posted.json", "wb") as posted:
            posted.write(self.body())
        self.reply(b"{}")

HTTPServer(("127.0.0.1", 8000), Gradescope).serve_forever()
"""


def test_gradescopes_harness_completes_a_submission(image: str, tmp_path: Path) -> None:
    """Gradescope's own script fetches the files, runs the autograder and posts the result."""
    server = tmp_path / "server.py"
    server.write_text(FAKE_GRADESCOPE)
    done = in_container(
        image, tmp_path,
        "stat -c %a /autograder; python3 /server.py 2>/dev/null & "
        "python3 /autograder/harness.py; echo; echo POSTED; cat /root/posted.json", HONEST,
        "-v", f"{server}:/server.py:ro", "-e", "AUTHENTICATION_TOKEN=token",
        "-e", "SUBMISSION_URL=http://127.0.0.1:8000/submission.json",
        "-e", "SUBMIT_RESULTS_URL=http://127.0.0.1:8000/results",
    )
    assert "700\n" in done.stdout, done.stdout
    posted = json.loads(done.stdout.partition("POSTED\n")[2])["programming_assignment"]
    assert posted["exit_status"] == 0
    assert posted["results"]["score"] == 50
