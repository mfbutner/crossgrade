# Exceptions are attributed by where they came from

An exception during a run is a submission fault, an instructor fault or a harness fault, and that decides whether the run continues and what the student is told. `unittest`'s split between errors and failures doesn't answer this: a student's function raising `IndexError` counts as an error, yet it should fail only that test. We look at whose code is in the traceback, and let instructors override the result.

Inside a test body, a failed assertion or an exception with student code in its traceback fails that test. Everything else halts the run as ungradable. A halt is attributed in this order:

1. `UngradableSubmissionError` or `UngradableInstructorError`, if raised, states the fault.
2. Student code in the traceback means a submission fault. The student is also told to contact the instructor if they believe their code is correct, because this is a guess.
3. Otherwise it is an instructor or harness fault, depending on whose code is innermost once library code is ignored.

## Considered options

- **Treat every exception other than a failed assertion as broken grading code.** This would refuse to grade the most common kind of broken submission.
- **Treat a failed assertion in `setUpClass` as a submission fault.** It could just as well be checking the instructor's own files. Wrongly sending a student to the instructor costs an email, while wrongly telling them to fix their code leaves them stuck.
- **Make `UngradableError` impossible to swallow.** This would change what `except` means in Python for every course, to protect a few from a rare mistake.

## Consequences

- An instructor who checks compilation in `setUpClass` must raise `UngradableSubmissionError` for the student to be told to fix it.
- A broad `except Exception` in a test can swallow `UngradableError`. Documentation tells instructors to re-raise it first.

Full reasoning: [SPEC.md](../../SPEC.md) §5 "Attributing an exception", §7 items 18 (what makes a run ungradable) and 31 (three kinds of fault).
