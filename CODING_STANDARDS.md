# Coding standards

Rules for reviewing a change that `scripts/check` can't enforce.

## Student files and programs are hostile input

Everything in a submission, and everything a student program writes, prints or names, was chosen by someone who may be attacking the grader.

- **Fail closed.** When a check on student files can't finish, treat what it was checking as unsafe. That includes an unexpected `OSError`, a path too long to open, too many links to follow, and running out of time.
- **Bound every loop and read.** Work that grows with what a student supplies needs a limit on time, size or count.
- **Blame the submission.** When student input causes the problem, the run reports a submission fault, never an instructor's or Crossgrade's.
- **Test each limit from both sides**: the largest input that is allowed, and the smallest that isn't.
- **Test the attack, not only the function.** A test in `tests/test_hostile_submissions.py` submits the hostile file, then checks that the grade is right and the secret appears nowhere the student can see.

## What students can see

`results.json` holds hidden details, and only each entry's `visibility` keeps them from the student.

- **Trace every new piece of text to who sees it.** Tracebacks, test source, and anything `hide_details=True` covers go only in hidden entries and the instructor's log.
- **Test with a secret.** Put a marker in the input, then assert that it is in the hidden entry and in nothing visible, including the run's top-level message.

## Tests

- **Run a test in the images only if the container could change its result.** Otherwise use a local fixture, such as `grade_locally`.
