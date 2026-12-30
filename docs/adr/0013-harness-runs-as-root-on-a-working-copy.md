# The harness runs as root and grades a working copy

The harness must be able to read whatever a student's program leaves behind. The unprivileged student user owns those files and can make them unreadable to anyone but root, by accident or to avoid a zero. We therefore run the harness as root and drop privileges only for the student's process.

Each run copies the submission to a directory outside the platform's own tree and gives that copy to the student user. Changing ownership in place would also change the instructor's files on the host when a container is tested with a bind mount.

The working copy is `/student/submission`, and everything private is under a directory only root can enter: the platform's directory, `/crossgrade` and the installed `crossgrade` package. The working copy can't be under `/crossgrade`, because `student` couldn't reach it there. Locking `/crossgrade` and not `/crossgrade/course` also works when the course is mounted read-only.

Reading as root has a risk of its own. A student process can replace `out.txt` with a link to a hidden test, which it can't read but the test can. After every student process, and once before any test runs, the harness removes links that lead out of the working copy and named pipes, and reports a submission fault.

Locking a directory can have no effect. On a Windows drive mounted in WSL, `chmod` reports success and changes nothing, and a local PrairieLearn's jobs directory can be on one. After locking, the harness checks as the student that each private directory is out of reach, and otherwise stops the run as an instructor fault. A warning would be easy to miss.

## Considered options

- **Access control lists.** A file's owner can remove them.
- **A non-root user with extra Linux capabilities.** The platforms launch the container, so we don't control the flags this needs.

## Consequences

- Instructor test code runs as root.
- Tests must read the working copy, not the platform's directory.
- The working copy is recreated for each run, not each test, so tests can see each other's changes to it. Files left in `/tmp` or the `student` home directory also persist.
- A student program can't create a legitimate link out of the working copy, such as those in a Python virtual environment.

Full reasoning: [SPEC.md](../../SPEC.md) §8 (security and isolation), §4 "Filesystem paths a test may use". ADR 0017 explains why no student process is still running when links are checked.
