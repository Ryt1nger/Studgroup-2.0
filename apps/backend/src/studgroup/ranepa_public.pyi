from datetime import date
from typing import Any
from uuid import UUID

async def read_public_browser(page: Any, code: str, group_uuid: UUID, today: date, *, selected: bool = ...) -> tuple[Any, ...]: ...
