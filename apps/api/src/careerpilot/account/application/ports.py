from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID


class DataReader(Protocol):
    async def rows(self, table: str, owner_column: str, user_id: UUID) -> list[dict[str, Any]]:
        """Every row of `table` owned by the user, all columns, oldest first."""
        ...


class Purger(Protocol):
    async def purge(self, user_id: UUID) -> int: ...


class Files(Protocol):
    async def get(self, key: str) -> bytes: ...
    async def delete_prefix(self, prefix: str) -> None: ...


class AccountCloser(Protocol):
    async def close_account(self, user_id: UUID, confirm_email: str) -> None: ...


@dataclass(frozen=True, slots=True)
class Integration:
    key: str
    name: str
    state: str  # connected | not_connected | configured | not_configured | planned
    detail: str


class IntegrationSource(Protocol):
    async def integrations(self, user_id: UUID) -> list[Integration]: ...
