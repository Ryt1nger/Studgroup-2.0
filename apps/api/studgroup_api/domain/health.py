from typing import Protocol


class DependencyUnavailable(Exception):
    """A required infrastructure dependency is not available."""


class ReadinessProbe(Protocol):
    def check(self) -> None: ...
