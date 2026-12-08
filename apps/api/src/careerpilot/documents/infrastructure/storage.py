"""Object storage on a local directory (single-host deployment; a Docker volume in Compose).

Keys are generated from ids only (domain.documents.storage_key); they are still validated
here so that nothing can ever escape the root directory.
"""

import asyncio
import os
import re
import secrets
import shutil
from pathlib import Path

_KEY = re.compile(r"^[a-z0-9][a-z0-9/._-]{0,299}$")


class FilesystemStorage:
    def __init__(self, root: str | Path) -> None:
        self._root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        if not _KEY.fullmatch(key) or ".." in key.split("/") or "//" in key:
            raise ValueError(f"invalid storage key: {key!r}")
        path = (self._root / key).resolve()
        if not path.is_relative_to(self._root):
            raise ValueError(f"invalid storage key: {key!r}")
        return path

    async def put(self, key: str, content: bytes) -> None:
        await asyncio.to_thread(self._put, self._path(key), content)

    async def get(self, key: str) -> bytes:
        return await asyncio.to_thread(self._path(key).read_bytes)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, missing_ok=True)

    async def delete_prefix(self, prefix: str) -> None:
        """Remove a whole folder (an account's files). The root itself is never removed."""
        path = self._path(prefix)
        if path == self._root:
            raise ValueError("refusing to delete the storage root")
        if path.exists():
            await asyncio.to_thread(shutil.rmtree, path)

    def _put(self, path: Path, content: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(path)  # atomic: readers see the old file or the new one
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
