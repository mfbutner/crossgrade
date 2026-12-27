# Ungradable runs use a separate projection chain

A plausible score from broken grading code is worse than no score. An ungradable run therefore goes through its own chain, which contains no transform that totals or converts a score, rather than through the normal chain with a flag set. Nobody has to remember to suppress the grade, because nothing on that path can compute one.

## Consequences

- The ungradable chain leaves tests in execution order, so the last entry belongs to the last test that finished. On Gradescope, that can be the hidden entry with that test's details (ADR 0018).
- If the ungradable chain or an emitter fails, the adapter's emergency writer reports the run. There is no third chain.

Full reasoning: [SPEC.md](../../SPEC.md) §3 "`ProjectionSet`", §5 (reliability requirements).
