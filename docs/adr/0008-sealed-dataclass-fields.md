# Every recorded value is a declared field on a sealed dataclass

Tests record values by ordinary attribute assignment on mutable dataclasses, and assigning an undeclared name raises immediately. This replaced an open-ended dictionary side typed with `TypedDict`, which needed a wrapper class and a runtime "did you mean" check to approximate what a type checker already does for attributes.

The runtime check is a `__setattr__` defined under `if not TYPE_CHECKING:`. **Don't move it out of that block.** If pyright can see it, pyright stops reporting misspelled attributes on every subclass.

## Considered options

- **`__slots__`.** Python can't combine two slotted sibling classes that each add fields, and a course targeting two platforms needs to do exactly that.
- **Scan for stray attributes after each test.** It reports the mistake later than the line that made it.

## Consequences

- Instructors can't record an ad hoc value without declaring a field for it.

Full reasoning: [SPEC.md](../../SPEC.md) §4 "Everything is a dataclass field" and "Sealed models", §7 items 27 (`TypedDict` versus dataclass fields) and 30 (undeclared field names).
