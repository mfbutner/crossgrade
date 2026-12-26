# Weights are fractions of a scope, not points

A test's weight is a fraction of its section or of the whole submission, and its score is the fraction of that weight earned. With points, adding or removing a test means recalculating every other weight to keep proportions the instructor already decided.

The regular-credit pool in each scope must total exactly 1.0. Tests without a declared weight split what is left. Going over 1.0, or leaving a share that no test can earn, is a startup error because it would otherwise produce a wrong grade that looks right. Penalties and extra credit sit outside this pool.

## Considered options

- **Rescale weights that don't total 1.0.** A typo such as `0.015` for `0.15` would quietly change every other test's worth.
- **Per-test score floors and ceilings.** The cases that motivated them were penalties and extra credit, which needed to be outside the regular-credit pool, not bounded within it.

## Consequences

- `weight` is read-only once tests start, because the totals have already been checked.
- Points shown on Gradescope may not visibly add up to a section's total. We round only the numbers being written.
- "Exactly 1.0" allows a difference of up to `1e-9`. In floating point `0.1 + 0.2 + 0.7` is `0.9999999999999999`, so a strict comparison would reject a correct suite. Exact fractions would instead reject three tests at `1/3`.
- `@weight(5)`, which is valid in `gradescope-utils`, is an error here.

Full reasoning: [SPEC.md](../../SPEC.md) §4 "What a test is worth", §7 item 16 (finer-grained score bounds).
