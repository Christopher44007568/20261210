"""Exception types used by the permutation tester."""

from __future__ import annotations


class PermutationTestError(ValueError):
    """Base class for all user-facing permutation-test errors."""


class EmptyGroupError(PermutationTestError):
    """Raised when one of the declared comparison groups has no observations."""

    def __init__(self, group_name: object, group_index: int | None = None) -> None:
        self.group_name = group_name
        self.group_index = group_index
        location = f" (group index {group_index})" if group_index is not None else ""
        super().__init__(f"Group {group_name!r}{location} is empty; every comparison group must contain at least one value.")


class InvalidParameterError(PermutationTestError):
    """Raised when an option or input value is invalid."""


class QuantileError(PermutationTestError):
    """Raised when a quantile cannot be computed."""
