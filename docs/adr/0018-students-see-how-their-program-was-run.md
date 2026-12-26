# Students see how their program was run unless the test hides it

When a test fails, the student sees each student program that test ran: the command, environment variables the test added, stdin, stdout, stderr and how it ended. Without these, a student can't reproduce the failure. An instructor hides them for one call with `hide_details=True`, and the student then sees only how the student program ended.

## Considered options

- **Hide everything by default.** Forgetting an option could then never reveal a hidden input, but most students would be told they were wrong with no way to find out why.
- **Hide only stdin.** A student program can print its own input, so stdout and stderr would reveal it.

## Consequences

- An instructor who forgets `hide_details=True` reveals that test's input.
- `hide_details` doesn't cover a test's own assertion messages. `assertEqual(result.stdout, expected)` still shows both values.
- The test always receives the complete result, and the instructor's hidden log always has the details of a failed test.

Full reasoning: [SPEC.md](../../SPEC.md) §8 "What the student sees".
