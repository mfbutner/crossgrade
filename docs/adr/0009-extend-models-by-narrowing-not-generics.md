# Projection models are extended by narrowing fields, not by type parameters

A course extends a projection model by subclassing it and narrowing its fields. The generic version worked, but every model, transform and chain had to repeat parameters that the class name already implied.

Narrowing depends on `DataModel` being declared frozen. A type checker rejects narrowing a mutable field. In our five-level test hierarchy, removing `frozen=True` took pyright from 0 errors to 16.

## Considered options

- **Mixins.** A mixin can't be the declared type of a course's shared model.
- **Generating combined classes at runtime.** Type checkers see them as unknown, which loses the field checks.

## Consequences

- A course targeting two platforms writes a small class that inherits from both sides. This diamond is expected.
- Transforms are bound to the capability they need, such as having points, and not to a platform.

Full reasoning: [SPEC.md](../../SPEC.md) §3 `projection/models.py`, §7 item 28 (whether data models should be generic).
