# Sections are objects, not `TestCase` classes

A section is a named object that tests join with a decorator. Using `TestCase` classes as sections looks simpler, but instructors split classes for reasons unrelated to grading, such as sharing an expensive `setUpClass`. That split would then silently change what tests are worth.

## Consequences

- Section membership is recorded by name, so a platform can override a section's weight without the shared tests changing.
- Results are displayed by section first and class second.
- Sections don't nest.

Full reasoning: [SPEC.md](../../SPEC.md) §4 "What a test is worth" and "Test display order", §7 item 16 (finer-grained score bounds).
