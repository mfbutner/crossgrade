# Courses declare their own data model and one projection chain per platform

A course declares the data it wants to track, then writes one projection chain for each platform it targets. We first treated those declarations as a mirror of `results.json`, but naming fields after one platform's schema ties the tests to that platform, which defeats the goal of tests that run anywhere.

## Consequences

- A chain that has no mapping for a course's field drops it silently. Leaving out the mapping is how the course says it doesn't want the field there.
- A harness-level feature that a platform can't represent is a startup error instead, such as extra credit on PrairieLearn.
- The shipped platform bundles need no setup, but adopting one gives up portability. Their names carry the platform's name so that choice is visible.

Full reasoning: [SPEC.md](../../SPEC.md) §3 "Why the data model comes first", §7 item 20 (what a course's schemas are for).
