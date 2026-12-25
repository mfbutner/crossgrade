# Python 3.14 is the minimum version

The typing mixins rely on default type parameters. Without a default, a mixin used without its parameter silently accepts any attribute name. Python added this natively in 3.13, and we build both container images, so we chose 3.14 over supporting older versions with `typing_extensions`.

## Consequences

- A course's local environment also needs Python 3.14.
- Python 3.14 defers annotations, so code that inspects them must use `annotationlib`. Reading `cls.__dict__` finds nothing and raises no error.

Full reasoning: [SPEC.md](../../SPEC.md) §3 "Python version".
