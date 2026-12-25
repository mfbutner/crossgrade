# Projection chains compose with a typed `|` operator

Transforms are typed by input and output and joined with `|`, so a mismatched pair is a type error where the chain is written. A chain that needs parameters is built by an ordinary function that returns it.

## Considered options

- **A list of transforms.** Easier to read, but a type checker can't relate one element's output to the next one's input.
- **Field names as strings.** A typo would survive until a student's submission is graded.
- **A configuration file.** It loses the same checks.

Full reasoning: [SPEC.md](../../SPEC.md) §3 `projection/transform.py`, §7 item 22 (declarative projections).
