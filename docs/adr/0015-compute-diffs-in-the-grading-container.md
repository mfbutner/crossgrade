# Diffs are computed in the grading container

A single difficult diff can take ten seconds. A PrairieLearn element has 5 to 10 seconds to render the whole page, while the grading container can be allowed up to 600. We compute each diff once while grading. PrairieLearn receives the structured result for our element to render, and Gradescope receives HTML because its `output` field is a string.

## Considered options

- **Compute in the PrairieLearn element and cache it.** The first view, by the student who just submitted, would still be too slow.
- **Send HTML to both platforms.** HTML is 5 to 9 times larger than its input, and PrairieLearn rejects results over 1MB.

## Consequences

- Diff time counts against the grading timeout, so courses that use diffs need to raise it.

Full reasoning: [SPEC.md](../../SPEC.md) §3 `targets/`, §4 "Diffing student output", §6 item 4 (PrairieLearn's 1MB limit).
