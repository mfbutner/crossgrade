# Output is compared by its words

A student program's output matches if it has the same words as the expected output, in the same order. A word is a run of characters with no whitespace in it. Spacing mistakes are hard for a student to see, and they rarely have anything to do with what an assignment teaches.

A diff follows the same rule. It still marks spaces and tabs with symbols, but highlights only what made the output wrong.

## Considered options

- **Exact text.** A missing final newline or a trailing space would fail an otherwise correct program.
- **Exact text except for trailing whitespace.** It still fails a student for printing two spaces instead of one.
- **An option for exact spacing.** No current assignment needs one, and adding it later wouldn't change any existing test.

## Consequences

- `1 2 3` matches the same numbers printed on separate lines, but not `123`.
- An assignment about spacing, such as printing a shape, can't use these comparisons. It can use `assertEqual(result.stdout, expected)`, which shows no diff. Adding one with `add_diff` wouldn't help, because it would say there are no differences.
- Students see spacing symbols that don't affect their result, so instructors should tell them that only words are compared.
- Changing the default later would change grades, so stricter matching has to be an option.
