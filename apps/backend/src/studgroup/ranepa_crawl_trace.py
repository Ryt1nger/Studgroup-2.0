"""Only the trace contract is needed. No legacy database writes."""

from typing import Protocol


class CrawlTrace(Protocol):
    def record(self, step: str) -> None: ...
