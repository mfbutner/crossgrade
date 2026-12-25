# Student-code isolation is offered, not enforced

The harness provides a utility that runs a submission as a separate process under an unprivileged user. Instructors choose whether to use it. The harness can't detect a test that runs student code some other way, such as with `import` or `subprocess.run`, so an enforcement check would promise protection it couldn't deliver.

## Consequences

- Documentation must say that the boundary exists only for tests that use the utility.
- Importing student code gives it the harness's own permissions, which are root (ADR 0013).
- Local runs behave the same but don't drop privileges, so only a container run tests the boundary.

Full reasoning: [SPEC.md](../../SPEC.md) §8 (security and isolation).
