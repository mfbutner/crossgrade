from typing import TYPE_CHECKING
from attrs import define, frozen, make_class


# 1. Define the mutable class as your single source of truth
@define
class MutableUser:
    name: str
    age: int


# 2. Prevent Pylance from complaining about frozen-inheriting-mutable
if TYPE_CHECKING:
    # Statically, Pylance sees an identical class that "inherits" properly.
    # We use a type-ignore just to clear the static check's rule.
    @frozen  # type: ignore[misc]
    class FrozenUser(MutableUser):
        pass

else:
    # At runtime, we create a completely separate, perfectly mirrored,
    # frozen copy of the mutable class. No inheritance conflicts.
    FrozenUser = make_class(
        name="FrozenUser",
        fields={},  # No new fields
        bases=(MutableUser,),
        frozen=True,
    )

a = MutableUser("Janet", 3)
b = FrozenUser("Matt", 7)
b.age = 99
