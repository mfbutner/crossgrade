# Student-code isolation is offered, not enforced

The harness provides a utility that runs a submission as a separate process under an unprivileged user. Instructors choose whether to use it. The harness can't detect a test that runs student code some other way, such as with `import` or `subprocess.run`, so an enforcement check would promise protection it couldn't deliver.

On a platform, a run that can't provide this isolation stops as an instructor fault before any test runs. That happens when the `student` user is missing, the harness isn't root, or the private directories can't be locked. Running student code as root without saying so would be worse than not grading.

## Consequences

- Documentation must say that the boundary exists only for tests that use the utility.
- Importing student code gives it the harness's own permissions, which are root (ADR 0013).
- Local runs behave the same but don't drop privileges, so only a container run tests the boundary. The log says that isolation is off.
- Only the platform's directory, `/crossgrade` and the installed `crossgrade` package are locked. Student processes can read private files a course puts anywhere else in the image.
- Student processes can read anything a test copies into the working copy, such as a hidden `main.cpp`.
- Student processes can use the network wherever the platform allows it, so a student program could send its input elsewhere.

Full reasoning: [SPEC.md](../../SPEC.md) §8 (security and isolation).
