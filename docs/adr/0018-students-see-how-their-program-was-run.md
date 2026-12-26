# Students see how their program was run unless the test hides it

When a test fails, the student sees each student program that test ran: the command, environment variables the test added, stdin, stdout, stderr and how it ended. Without these, a student can't reproduce the failure. The list includes student programs the test's class ran in `setUpClass`, because several tests may check the output of one run. If a timeout or similar problem stops the whole run, the student's message has the same details. An instructor hides them for one call with `hide_details=True`, and the student then sees only how the student program ended.

## Considered options

- **Hide everything by default.** Forgetting an option could then never reveal a hidden input, but most students would be told they were wrong with no way to find out why.
- **Hide only stdin.** A student program can print its own input, so stdout and stderr would reveal it.

## Consequences

- A crash inside a shell pipe may appear only in stderr, so `hide_details=True` can hide it from the student.
- An instructor who forgets `hide_details=True` reveals that test's input.
- `hide_details` doesn't cover a test's own assertion messages. `assertEqual(result.stdout, expected)` still shows both values.
- The test always receives the complete result, and the instructor's hidden log always has the details of failed tests and of student programs run in `setUpClass`.

Full reasoning: [SPEC.md](../../SPEC.md) §8 "What the student sees".
