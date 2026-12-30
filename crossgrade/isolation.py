"""Runs commands as the unprivileged `student` user (ADRs 0012, 0013 and 0017).

A local run uses the same code without the user switch, so it protects nothing.
"""

import errno
import getpass
import math
import os
import pwd
import selectors
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import IO

from crossgrade.errors import (
    CrossgradeError,
    StudentProgramError,
    UngradableSubmissionError,
    is_number,
)
from crossgrade.result import ProgramResult

type Command = str | Sequence[str | os.PathLike[str]]

_USER_NAME = "student"
_CANNOT_START = "could not be started. Check that its file can run on this computer"
_ENV = "/usr/bin/env"

# A path can have 4,096 bytes and a name 255, so everything in a directory whose own path
# is within this limit can be opened, checked and removed.
_MAX_DIRECTORY_PATH = 3800
_MAX_LINKS = 40  # The most that Linux follows.
_MAX_CHECK_SECONDS = 10
_LOCALE = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"

_CRASHES = {
    signal.SIGSEGV: "segmentation fault",
    signal.SIGABRT: "aborted",
    signal.SIGFPE: "arithmetic error, such as dividing by zero",
    signal.SIGBUS: "bus error",
    signal.SIGILL: "illegal instruction",
    signal.SIGTRAP: "trace trap",
    signal.SIGSYS: "forbidden system call",
    signal.SIGKILL: "killed",
}


@dataclass(frozen=True, kw_only=True)
class StudentUser:
    uid: int
    gid: int
    home: str

    def command(self, argv: Iterable[str]) -> list[str]:
        """The command that runs `argv` as this user, with no way to gain privileges.

        `setpriv` starts as root, so never give it an environment a test chose. A
        variable such as `LD_LIBRARY_PATH` would make root load a student's library.
        """
        return [
            "/usr/bin/setpriv", f"--reuid={self.uid}", f"--regid={self.gid}",
            "--clear-groups", "--inh-caps=-all", "--ambient-caps=-all",
            "--bounding-set=-all", "--no-new-privs", "--", *argv,
        ]

    def run(self, *argv: str, timeout: float | None = None) -> int:
        """Run one of our own helpers, and return its exit code."""
        return subprocess.run(
            self.command(argv), cwd="/", env={}, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout,
        ).returncode


def lock_down(private: Iterable[Path], *, if_still_reachable: str = "") -> StudentUser:
    """Make `private` directories unreachable, and return the user for student processes.

    `if_still_reachable` is advice for when locking a directory has no effect.
    """
    private = tuple(private)
    advice = (
        "Student programs can't be isolated, so nothing was graded. Build your image "
        "from the crossgrade-gradescope or crossgrade-prairielearn image, and don't change "
        "its user."
    )
    if os.geteuid() != 0:
        raise CrossgradeError(f"Crossgrade isn't running as root. {advice}")
    try:
        entry = pwd.getpwnam(_USER_NAME)
    except KeyError:
        raise CrossgradeError(f"The image has no user named {_USER_NAME}. {advice}") from None
    if entry.pw_uid == 0:
        raise CrossgradeError(f"The user named {_USER_NAME} is root. {advice}")
    user = StudentUser(uid=entry.pw_uid, gid=entry.pw_gid, home=entry.pw_dir)
    for directory in private:
        try:
            directory.chmod(0o700)
        except OSError as error:
            raise CrossgradeError(f"{directory} can't be locked: {error}. {advice}") from error
    try:
        works = user.run("/usr/bin/true") == 0
    except OSError as error:
        raise CrossgradeError(f"setpriv can't be run: {error}. {advice}") from error
    if not works:
        raise CrossgradeError(f"setpriv can't run a program as {_USER_NAME}. {advice}")
    for directory in private:
        # On some filesystems, such as a Windows drive in WSL, chmod reports success and does
        # nothing. `test` exits with 1 only if it ran and none of these are allowed.
        path = str(directory)
        exit_code = user.run("/usr/bin/test", "-r", path, "-o", "-w", path, "-o", "-x", path)
        if exit_code not in (0, 1):
            raise CrossgradeError(f"Nothing could check that {path} is locked. {advice}")
        if exit_code == 0:
            raise CrossgradeError(
                f"Student programs can reach {directory} even after it was locked, so nothing "
                f"was graded. {if_still_reachable}".rstrip()
            )
    return user


def find_escapes(directory: Path) -> list[Path]:
    """Links that lead out of `directory`, named pipes, and directories nested too deeply.

    A test runs as root. It could follow such a link to a file the student can't read,
    or wait forever on a pipe. A path that is too long to check could be either, and a
    relative link can still reach it, so its directory counts too.

    Raises `UngradableSubmissionError` if there is too much to check.
    """
    root = os.path.realpath(directory)
    deadline = time.monotonic() + _MAX_CHECK_SECONDS
    found: list[Path] = []
    unvisited = [root]
    while unvisited:
        try:
            with os.scandir(unvisited.pop()) as scan:
                entries = list(scan)
        except (FileNotFoundError, PermissionError):
            continue  # Only possible locally, where nothing is protected.
        for entry in entries:
            if time.monotonic() > deadline:
                raise UngradableSubmissionError(
                    "Your submission has or creates too many files or links to check."
                )
            if entry.is_symlink():
                if _leads_out(entry.path, root):
                    found.append(Path(entry.path))
            elif entry.is_dir(follow_symlinks=False):
                if len(os.fsencode(entry.path)) > _MAX_DIRECTORY_PATH:
                    found.append(Path(entry.path))
                else:
                    unvisited.append(entry.path)
            elif Path(entry.path).is_fifo():
                found.append(Path(entry.path))
    return found


def _leads_out(link: str, root: str) -> bool:
    """Follow a link as the kernel would. One that can't be followed counts as leading out.

    `os.path.realpath` isn't safe here. It ignores errors by default, and has no limit on
    how many links it follows.
    """
    current = os.path.dirname(link)
    unread = [os.path.basename(link)]
    links_followed = 0
    while unread:
        name = unread.pop()
        if name in ("", "."):
            continue
        if name == "..":
            current = os.path.dirname(current)
            continue
        current = os.path.join(current, name)
        try:
            target = os.readlink(current)
        except FileNotFoundError:
            continue  # A test could still create a file there, so keep going.
        except OSError as error:
            if error.errno == errno.EINVAL:
                continue  # Not a link.
            return True
        links_followed += 1
        # A link outside can be changed later without this check seeing it.
        if links_followed > _MAX_LINKS or not _is_within(current, root):
            return True
        current = "/" if target.startswith("/") else os.path.dirname(current)
        unread += reversed(target.split("/"))
    return not _is_within(current, root)


def _is_within(path: str, root: str) -> bool:
    return path == root or path.startswith(root + os.sep)


@dataclass(frozen=True, kw_only=True)
class Request:
    """What a test asked to run. `run_student_program` explains each field."""

    command: Command
    shell: bool
    stdin: str | Path
    timeout: float
    cwd: str | Path | None
    env: Mapping[str, str] | None
    max_output: int


@dataclass(frozen=True, kw_only=True)
class Execution:
    """One finished command, and what was wrong with it if anything was."""

    result: ProgramResult
    ending: str
    problem: str | None
    escapes: tuple[str, ...]


class Isolation:
    """Runs commands in one working copy, as `user` or, for a local run, as ourselves."""

    def __init__(self, student_dir: Path, user: StudentUser | None) -> None:
        self.student_dir = student_dir
        self.is_enforced = user is not None
        self._user = user
        # Ending one student process ends them all, so only one may run at a time.
        self._lock = threading.Lock()

    def execute(self, request: Request) -> Execution:
        """Raises `StudentProgramError` only if there is nothing to describe because the
        command never started."""
        shell, timeout, max_output = request.shell, request.timeout, request.max_output
        shown, argv = _parse(request.command, shell)
        if not (is_number(timeout) and 0 < timeout < math.inf):
            raise CrossgradeError(f"timeout must be a positive number, not {timeout!r}.")
        if not (is_number(max_output) and 1 <= max_output < math.inf):
            raise CrossgradeError(
                f"max_output must be a positive number of bytes, not {max_output!r}."
            )
        max_output = int(max_output)
        input_bytes = _read_stdin(request.stdin)
        environment = self._environment(request.env)
        with self._lock:
            directory = self._directory(request.cwd)
            is_students = self._check_command(argv[0], directory, environment)
            try:
                process = self._start(argv, directory, environment)
            except OSError as error:
                if is_students and self._user is None:
                    raise StudentProgramError(f"Your program {_CANNOT_START}.") from error
                raise CrossgradeError(
                    f"{argv[0]} could not be started: {error.strerror}."
                ) from error
            capture = _Capture(process, input_bytes, timeout, max_output)
            try:
                capture.until_exit()
            finally:
                self._stop_everything(process)
                capture.finish()
                escapes = self._remove_escapes()
        result = ProgramResult(
            command=shown, cwd=directory, env=MappingProxyType(environment),
            stdin=input_bytes.decode(errors="replace"), exit_code=process.returncode,
            timed_out=capture.timed_out, stdout_bytes=bytes(capture.stdout.data),
            stderr_bytes=bytes(capture.stderr.data),
        )
        ending = _ending(process.returncode, shell)
        problems: list[str] = []
        if is_students and self._user is not None and process.returncode in (126, 127) and (
            capture.stderr.data.startswith(f"{_ENV}: ".encode())
        ):
            # A student program can fake this, so still report what it did.
            ending = "could not be started"
            problems.append(_CANNOT_START)
        if capture.timed_out:
            ending = f"stopped after {_seconds(timeout)}"
            problems.append(f"was still running after {_seconds(timeout)}, so it was stopped")
        for name, stream in (("stdout", capture.stdout), ("stderr", capture.stderr)):
            if stream.overflowed:
                ending = f"stopped for writing too much to {name}"
                problems.append(f"wrote more than {max_output:,} bytes to {name}")
        if escapes:
            # Don't name them. A student program could choose a name that reveals
            # input the instructor hid.
            problems.append(
                "left behind a named pipe, a link that leads out of your submission, or "
                "directories nested too deeply, which isn't allowed"
            )
        return Execution(
            result=result, ending=ending, problem=" and ".join(problems) or None,
            escapes=tuple(escapes),
        )

    def _environment(self, env: Mapping[str, str] | None) -> dict[str, str]:
        """Built from nothing, because Gradescope gives the harness credentials."""
        added = dict(env) if env is not None else {}
        for name, value in added.items():
            if not name or "=" in _checked(name, "The name of an environment variable"):
                raise CrossgradeError(f"{name!r} can't be the name of an environment variable.")
            _checked(value, f"The environment variable {name}")
        # The course's Python comes first, since the image's own python3 is older. A
        # relative entry would find whatever the student put there.
        path = [str(Path(sys.executable).parent), *os.get_exec_path()]
        return {
            "PATH": os.pathsep.join(entry for entry in path if os.path.isabs(entry)),
            "HOME": self._user.home if self._user else str(Path.home()),
            "USER": _USER_NAME if self._user else getpass.getuser(),
            "LANG": _LOCALE,
        } | added

    def _directory(self, cwd: str | Path | None) -> Path:
        if cwd is None:
            return self.student_dir
        text = _checked(cwd, "cwd")
        directory = Path(os.path.abspath(self.student_dir / text))
        # Checked as the student. A process started inside a locked directory could
        # read the files in it, since only entering it is forbidden.
        if directory.is_dir() and self._may_execute(directory):
            return directory
        if self._is_inside(directory):
            raise StudentProgramError(
                f"Your submission has no usable directory named {self._name(directory)}."
            )
        raise CrossgradeError(f"cwd is {text}, which a student program can't use.")

    def _check_command(self, name: str, directory: Path, env: Mapping[str, str]) -> bool:
        """Check that `name` can be run, and return whether it is the student's file."""
        if os.sep in name:
            path = Path(os.path.abspath(directory / name))
        else:
            found = shutil.which(name, path=env["PATH"])
            if found is None:
                hint = f" Did you mean ./{name}?" if (directory / name).exists() else ""
                raise CrossgradeError(f"There is no command named {name}.{hint}")
            path = Path(found)
        if self._is_inside(path):
            if not path.is_file():
                raise StudentProgramError(f"There is no file named {self._name(path)} to run.")
            if not os.access(path, os.X_OK):
                raise StudentProgramError(f"{self._name(path)} is not an executable file.")
            return True
        if not (path.is_file() and self._may_execute(path)):
            raise CrossgradeError(f"{path} doesn't exist, or students can't run it.")
        return False

    def _may_execute(self, path: Path) -> bool:
        if self._user is None:
            return os.access(path, os.X_OK)
        return self._user.run("/usr/bin/test", "-x", str(path)) == 0

    def _start(
        self, argv: list[str], directory: Path, env: Mapping[str, str],
    ) -> subprocess.Popen[bytes]:
        outer_env: Mapping[str, str] = env
        if self._user is not None:
            if "=" in argv[0]:
                raise CrossgradeError(f"A command's name can't contain an equals sign: {argv[0]}")
            # `env` sets the variables after `setpriv` has given up root.
            assignments = [f"{name}={value}" for name, value in env.items()]
            argv = self._user.command([_ENV, "-i", *assignments, *argv])
            outer_env = {}
        return subprocess.Popen(
            argv, cwd=directory, env=outer_env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
            start_new_session=True,
        )

    def _stop_everything(self, process: subprocess.Popen[bytes]) -> None:
        """End the process and whatever it started. Its group is all we can find locally."""
        if self._user is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass  # Nothing is left in the group.
        if process.poll() is None:
            process.kill()
            process.wait()
        if self._user is not None:
            _kill_all_of(self._user)

    def _remove_escapes(self) -> list[str]:
        found = find_escapes(self.student_dir)
        if not found:
            return []
        # Moved and not deleted, since deleting a deep directory could fail or take long.
        removed = tempfile.mkdtemp(prefix="removed-", dir=self.student_dir.parent)
        for number, path in enumerate(found):
            try:
                path.rename(Path(removed, str(number)))
            except OSError as error:
                if self._user is not None:
                    raise UngradableSubmissionError(
                        "Your submission created a file that isn't allowed and can't be removed."
                    ) from error
        return [self._name(path) for path in found]

    def _is_inside(self, path: Path) -> bool:
        return path.is_relative_to(self.student_dir)

    def _name(self, path: Path) -> str:
        return str(path.relative_to(self.student_dir))


def _kill_all_of(user: StudentUser) -> None:
    """Kill every process `user` owns, and return once none are left.

    `kill -1` ends them all at once, so a student program that keeps forking can't stay ahead
    of it. Starting it can fail while such a student program holds every process slot, which
    is why processes are also killed one at a time.
    """
    all_killed = False
    while True:
        any_left = _kill_each_of(user)
        if all_killed and not any_left:
            return
        try:
            # Exits with 1 when there was nothing to kill. A student process can stop
            # or kill this one, since they have the same owner.
            all_killed = user.run("/bin/sh", "-c", "kill -KILL -1", timeout=2) in (0, 1)
        except (OSError, subprocess.SubprocessError):
            all_killed = False
        time.sleep(0.001)


def _kill_each_of(user: StudentUser) -> bool:
    """Kill the processes `user` owns, and return whether there were any."""
    found = False
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            if os.stat(f"/proc/{name}").st_uid != user.uid:
                continue
            status = Path("/proc", name, "stat").read_text(errors="replace")
            if status.rpartition(")")[2].split()[0] in ("Z", "X"):
                # Already dead. Orphans are ours to reap if we are the container's
                # first process, and would otherwise count against a process limit.
                os.waitpid(pid, os.WNOHANG)
                continue
            found = True
            os.kill(pid, signal.SIGKILL)
        except (FileNotFoundError, ProcessLookupError, ChildProcessError):
            continue
    return found


@dataclass
class _Stream:
    limit: int
    data: bytearray = field(default_factory=bytearray)
    overflowed: bool = False

    def read(self, pipe: IO[bytes]) -> bool:
        """Read what is ready, and return whether there may be more later."""
        chunk = os.read(pipe.fileno(), 65536)
        self.data += chunk
        if len(self.data) > self.limit:
            self.overflowed = True
            del self.data[self.limit:]
        return bool(chunk) and not self.overflowed


class _Capture:
    """Feeds a process its stdin and collects its output, up to a limit."""

    def __init__(
        self, process: subprocess.Popen[bytes], stdin: bytes, timeout: float, limit: int,
    ) -> None:
        assert process.stdin and process.stdout and process.stderr
        self._process = process
        self._deadline = time.monotonic() + timeout
        self._stdin = process.stdin
        self._unsent = memoryview(stdin)
        self.stdout = _Stream(limit)
        self.stderr = _Stream(limit)
        self.timed_out = False
        self._outputs = {process.stdout: self.stdout, process.stderr: self.stderr}
        self._selector = selectors.DefaultSelector()
        for pipe in self._outputs:
            os.set_blocking(pipe.fileno(), False)
            self._selector.register(pipe, selectors.EVENT_READ)
        os.set_blocking(self._stdin.fileno(), False)
        self._selector.register(self._stdin, selectors.EVENT_WRITE)

    def until_exit(self) -> None:
        """Return when the process exits, runs out of time or writes too much.

        This doesn't wait for the output to close, because a background process can
        hold it open forever.
        """
        while self._process.poll() is None:
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                self.timed_out = True
                return
            if not self._selector.get_map():
                try:
                    self._process.wait(remaining)
                except subprocess.TimeoutExpired:
                    pass
                continue
            for key, _ in self._selector.select(min(remaining, 0.05)):
                if key.fileobj is self._stdin:
                    self._send()
                    continue
                for pipe, stream in self._outputs.items():
                    if key.fileobj is pipe and not stream.read(pipe):
                        self._selector.unregister(pipe)
                        if stream.overflowed:
                            return

    def finish(self) -> None:
        """Collect what was written but not read yet, then close the pipes."""
        self._selector.close()
        self._stdin.close()
        for pipe, stream in self._outputs.items():
            try:
                while not stream.overflowed and stream.read(pipe):
                    pass
            except BlockingIOError:
                pass  # Something still has it open, which can only happen locally.
            pipe.close()

    def _send(self) -> None:
        try:
            if self._unsent:
                self._unsent = self._unsent[os.write(self._stdin.fileno(), self._unsent):]
        except BlockingIOError:
            return
        except BrokenPipeError:
            self._unsent = memoryview(b"")  # The process stopped reading.
        if not self._unsent:
            self._selector.unregister(self._stdin)
            self._stdin.close()


def _parse(command: Command, shell: bool) -> tuple[str | tuple[str, ...], list[str]]:
    """The command as it is reported, and as the arguments to run."""
    if isinstance(command, str):
        _checked(command, "The command")
        if not command.strip():
            raise CrossgradeError("The command is empty.")
        if shell:
            return command, ["/bin/sh", "-c", command]
        try:
            argv = shlex.split(command)
        except ValueError as error:
            raise CrossgradeError(f"The command {command!r} can't be split: {error}.") from error
        syntax = _shell_syntax(command.strip())
        if syntax is not None:
            raise CrossgradeError(
                f"The command {command!r} contains {syntax!r}, which only a shell "
                "understands. Add shell=True to use a shell. Otherwise quote it, or write "
                "the command as a list."
            )
        return command, argv
    if shell:
        raise CrossgradeError("shell=True needs the command as a string, not a list.")
    argv = [_checked(argument, "Each part of a command") for argument in command]
    if not argv or not argv[0]:
        raise CrossgradeError("The command is empty.")
    return tuple(argv), argv


def _shell_syntax(command: str) -> str | None:
    """The first character a shell would treat specially, ignoring quoted ones."""
    quote = ""
    escaped = False
    starts_word = True
    for char in command:
        if escaped:
            escaped = False
        elif char == "\\" and quote != "'":
            escaped = True
        elif quote:
            if char == quote:
                quote = ""
            elif quote == '"' and char in "$`":
                return char
        elif char in "'\"":
            quote = char
        elif char in "*?[|&;<>()$`\n" or (starts_word and char in "~#"):
            return char
        starts_word = char.isspace() and not quote
    return None


def _checked(value: object, what: str) -> str:
    """Reject what can't be passed to a process, which would look like our own bug."""
    text = str(value) if isinstance(value, Path) else value
    if not isinstance(text, str):  # A course may not be type checked.
        raise CrossgradeError(f"{what} must be text, not {value!r}.")
    try:
        encoded = os.fsencode(text)
    except UnicodeEncodeError:
        encoded = b"\0"
    if b"\0" in encoded:
        raise CrossgradeError(f"{what} contains a character that can't be used: {text!r}.")
    return text


def _read_stdin(stdin: object) -> bytes:
    if isinstance(stdin, Path):
        if not stdin.is_absolute():
            raise CrossgradeError(
                f"stdin is the relative path {stdin}. Use an absolute one, such as "
                f"Path(__file__).parent / {stdin.name!r}."
            )
        try:
            return stdin.read_bytes()
        except OSError as error:
            raise CrossgradeError(f"stdin could not be read: {error}.") from error
    if not isinstance(stdin, str):
        raise CrossgradeError(f"stdin must be text or a Path, not {type(stdin).__name__}.")
    return stdin.encode(errors="surrogatepass")


def _ending(exit_code: int, shell: bool) -> str:
    # A shell reports a command that a signal ended as 128 plus the signal's number.
    number = -exit_code if exit_code < 0 else exit_code - 128 if shell else 0
    for crash, description in _CRASHES.items():
        if number == crash:
            return f"crashed: {description}"
    if exit_code < 0:
        return f"crashed: {signal.strsignal(number) or f'signal {number}'}"
    return f"exited with code {exit_code}"


def _seconds(timeout: float) -> str:
    return "1 second" if timeout == 1 else f"{timeout:g} seconds"

