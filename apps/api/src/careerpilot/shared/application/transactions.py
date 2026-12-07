"""Transaction port used by application services (implemented in shared.infrastructure.db)."""

from contextlib import AbstractAsyncContextManager
from typing import Protocol
from uuid import UUID


class Tx(Protocol):
    """An open database transaction. Repositories are built from it by infrastructure factories."""

    async def set_tenant(self, user_id: UUID) -> None:
        """Bind the transaction to one user (row-level security context)."""
        ...


class TxFactory(Protocol):
    def __call__(self, user_id: UUID | None = None) -> AbstractAsyncContextManager[Tx]:
        """Open a transaction, optionally already bound to `user_id`."""
        ...
