# Courses declare their platforms, and the active one is always stated

A course lists its platforms in a fixed `platforms/` package, and only the shared code and the active platform's code are imported. The active platform comes from configuration. We removed detection by path, because every course-defined platform would have needed to supply its own detector.

## Considered options

- **An enum of platforms owned by the harness.** Python doesn't allow extending an enum that has members, so courses couldn't add platforms. The harness ships string constants, and each course defines its own enum.
- **One chain that branches on the platform.** Its output type becomes a union, which defeats the checking described in ADR 0004. Each platform has its own chain instead.

## Consequences

- A platform directory missing from the declaration is an error. Otherwise a misspelled `gradscope/` would never be imported and its tests would never run.
- A hand-written Gradescope `run_autograder` must set `CROSSGRADE_PLATFORM`.

Full reasoning: [SPEC.md](../../SPEC.md) §3 "The course's `platforms/` package" and `__main__.py`, §7 item 26 (exposing the active platform).
