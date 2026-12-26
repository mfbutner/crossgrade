# Exceptions are attributed by where they came from

An exception during a run is a submission fault, an instructor fault or a harness fault, and that decides whether the run continues and what the student is told. `unittest`'s split between errors and failures doesn't answer this: a student's function raising `IndexError` counts as an error, yet it should fail only that test. We look at whose code is in the traceback, and let instructors override the result.

Inside a test body, a failed assertion or an exception with student code in its traceback fails that test. Everything else halts the run as ungradable. So does a `CrossgradeError`, which means the course misused Crossgrade, even with student code in its traceback.

Student code counts as being in the traceback when a frame comes from the working copy, or when the exception itself points there: a `SyntaxError`'s `filename`, an `ImportError`'s `path`, or an `AttributeError` whose `obj` is a module from the working copy, a class defined in one, or an instance of such a class. The last two cover a student who misnames a required function or method. Python raises those exceptions from the test's own line, so there is no student frame to find.

A `StudentProgramError` also counts as student code in the traceback. The harness raises it when a student process times out, writes too much output, is missing from the working copy, leaves a link out of the working copy, or fails to compile. No student frame exists, because the student's code ran in another process. Without this rule, a timeout in `setUpClass` would be reported as a bug in Crossgrade. A crash or a nonzero exit raises nothing, because only the test knows whether it was expected.

A halt is attributed in this order:

1. `UngradableSubmissionError` or `UngradableInstructorError`, if raised, states the fault.
2. `CrossgradeError` means an instructor fault. Student code can be in the traceback only because it called back into the course's code, so the misuse is never the student's.
3. Student code in the traceback means a submission fault. The student is also told to contact the instructor if they believe their code is correct, because this is a guess.
4. Otherwise it is an instructor or harness fault, depending on whose code is innermost once library code is ignored.

## Considered options

- **Treat every exception other than a failed assertion as broken grading code.** This would refuse to grade the most common kind of broken submission.
- **Treat a failed assertion in `setUpClass` as a submission fault.** It could just as well be checking the instructor's own files. Wrongly sending a student to the instructor costs an email, while wrongly telling them to fix their code leaves them stuck.
- **Make `UngradableError` impossible to swallow.** This would change what `except` means in Python for every course, to protect a few from a rare mistake.

## Consequences

- `compile_student_program` in `setUpClass` stops the run as a submission fault, and in a test body it fails only that test. An instructor who checks compilation some other way in `setUpClass` must raise `UngradableSubmissionError` for the student to be told to fix it.
- A submission with several executables that compiles them in `setUpClass` isn't graded at all if one fails. Compiling in each test that needs an executable avoids this.
- A command that doesn't exist outside the working copy is a `CrossgradeError`, so it is an instructor fault. Inside a shell it is only exit code 127, which looks like the student's failure.
- An instructor who mistypes the name of a student's function or method fails that test for every student instead of halting the run. Running a passing fixture catches this.
- A missing submission file, or a student function that takes the wrong number of arguments, leaves nothing pointing at the working copy. Both halt the run as an instructor fault unless the test checks first and calls `self.fail()`.
- A broad `except Exception` in a test can swallow `UngradableError`. Documentation tells instructors to re-raise it first.

Full reasoning: [SPEC.md](../../SPEC.md) §5 "Attributing an exception", §7 items 18 (what makes a run ungradable) and 31 (three kinds of fault).
