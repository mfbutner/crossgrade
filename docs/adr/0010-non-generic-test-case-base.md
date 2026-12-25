# `CrossgradeTestCase` has no type parameters

Types for the submission record and per-test results come from separate mixins, and `CrossgradeTestCase` itself is not generic. When it held those parameters, a shared base that fixed one of them conflicted with any subclass that wanted to vary another, because Python's type system rejects two different versions of one generic class in the same hierarchy.

## Consequences

- Leaving out a mixin loses static checking only. The attribute still works at runtime.
- A base class that fixes a mixin's type fixes it for every subclass. Shipped bases therefore fix only the types they have a useful value for, and every piece can also be imported on its own.

Full reasoning: [SPEC.md](../../SPEC.md) §4 "The four axes of a `TestCase`", §7 items 4 (per-class `F` with a shared schema) and 14 (platform `TestCase` bases).
