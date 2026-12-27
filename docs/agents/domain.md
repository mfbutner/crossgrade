# Domain docs

What to read before exploring the codebase, and which document wins.

- **[`GLOSSARY.md`](../../GLOSSARY.md)** has the project's terms. Read it first.
- **[`docs/adr/`](../adr/)** has the decisions. Read the ones that touch your area.
- **[`SPEC.md`](../../SPEC.md)** is the full design, most of which isn't built. The list at its top says what is. Find the section you need by its heading, because the whole file is about 100,000 tokens.

**The glossary and ADRs take precedence over the spec.** For what exists today, trust the code and its tests over all three.

## Use the glossary's vocabulary

Name domain concepts (in issue titles, proposals, test names) with the glossary's terms, and use its preferred word where it lists ones to avoid. If the concept isn't there, either use an existing term or note the gap for `/domain-modeling`.

## Flag ADR conflicts

If your output contradicts an ADR, say so:

> _Contradicts ADR 0007 (sections are objects, not test classes), but worth reopening because…_
