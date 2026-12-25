# We write our own PrairieLearn results element

PrairieLearn requires only `score` in `results.json`. The rest of the familiar format is what its standard `pl-external-grader-results` element happens to read. We will write our own question element, so we choose the rest of the file's shape and can send structured data instead of rendered markup.

## Consequences

- The standard element is unsupported.
- Sending structured diffs and compressed output both depend on our element existing. The standard renderer understands neither.

Full reasoning: [SPEC.md](../../SPEC.md) §2 (platform facts), §6 item 1 (custom `pl-question-element` design).
