# Results flow through a linear run, collect, project, emit pipeline

One serializer function used to total, convert units, order, map to a platform, encode and shrink the output, so a course that disagreed with one step had to replace them all. We split the work into four stages: run the tests, collect a frozen record, project it through model-to-model transforms, and emit bytes.

## Considered options

- **Total in the collector, or as a derived property of the run result.** Neither lets a course say "use my total instead". As a transform, totalling can be replaced.
- **Re-run projection when the output is too large.** This repeats expensive work to change a decision only the encoder makes. The emitter shrinks and re-encodes its own output instead.
- **End each chain with a transform that produces the platform's wire format.** This puts two meanings of `score`, a fraction and GS points, in one type hierarchy. The emitter's `reshape` step does that conversion, so every transform takes a model and returns a model.

Full reasoning: [SPEC.md](../../SPEC.md) §3 "The output pipeline", §7 items 21 (splitting the serializer) and 29 (projection/emit boundary).
