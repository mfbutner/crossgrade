from dataclasses import dataclass, replace


@dataclass(frozen=True)
class User:
    name: str
    role: str


# 1. Create initial frozen instance
user_v1 = User(name="Alice", role="User")

# 2. Use replace to create a new instance with a modified role
user_v2 = replace(user_v1, role="Admin")

print(user_v2)  # Output: User(name='Alice', role='Admin')

# 3. Attempting to mutate the new instance will fail
try:
    user_v2.role = "Superadmin"
    # Raises dataclasses.FrozenInstanceError
except Exception as e:
    print(f"Error: {e}")  # Output: Error: cannot assign to field
