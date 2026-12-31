# Diffs are computed in the grading container

A single difficult diff can take ten seconds. A PrairieLearn element has 5 to 10 seconds to render the whole page, while the grading container can be allowed up to 600. We compute each diff once while grading. PrairieLearn receives the structured result for our element to render, and Gradescope receives HTML because its `output` field is a string.

## Considered options

- **Compute in the PrairieLearn element and cache it.** The first view, by the student who just submitted, would still be too slow.
- **Send HTML to both platforms.** HTML is 5 to 9 times larger than its input, and PrairieLearn rejects results over 1MB.

## Consequences

- Diff time counts against the grading timeout, so it is limited: by default, 2 seconds for each diff and 10 for all of them. PrairieLearn's default timeout is 30 seconds. A course that raises these limits may need to raise its timeout too.
- Diffs are computed after every test has finished, so a slow one can't take time from a test.
- A diff that runs out of time is less detailed and says that it is approximate. One that never started says that it was skipped. Neither changes the grade.
- The limit covers a whole diff, not one call to `diff-match-patch`, whose own timeout applies to each call. With only that timeout set to 2 seconds, one diff took about 100.
- `diff-match-patch` is Crossgrade's first runtime dependency.
- Gradescope removes scripts and cuts a test's output at 100,000 characters. Its diffs therefore have no Prev/Next buttons, and leave out whole lines to stay under 90,000.

Full reasoning: [SPEC.md](../../SPEC.md) §3 `targets/`, §4 "Diffing student output", §6 item 4 (PrairieLearn's 1MB limit).
