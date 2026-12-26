# Student processes end before a result is returned

When the process a test started exits, or Crossgrade stops it, Crossgrade kills every other process owned by the `student` user and only then returns the result. A background process left behind could hold stdout open and stall the call, change files while a later test reads them, or swap in a link after the working copy has been checked (ADR 0013).

Killing the process group isn't enough, because a process can leave its group. In the container, Crossgrade kills by user, and repeats until none are left.

## Consequences

- A test can't start a student server in one call and talk to it in another.
- Two tests can't run student programs at the same time in one container.
- Locally, student processes run as the developer, so Crossgrade can only kill the process group. A process that leaves its group survives.

Full reasoning: [SPEC.md](../../SPEC.md) §8 "When a student process ends".
