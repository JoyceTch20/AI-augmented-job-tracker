"""Your data: export everything, delete everything, see what is connected (ADR-0016)."""

import io
import json
import re
import zipfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from careerpilot.account.application.ports import (
    AccountCloser,
    DataReader,
    Files,
    Integration,
    IntegrationSource,
    Purger,
)
from careerpilot.account.domain.datamap import EXPORT_FORMAT, EXPORTED, OWNER_COLUMN
from careerpilot.governance.application.ports import AuditEntry, AuditLog
from careerpilot.shared.application.transactions import Tx, TxFactory
from careerpilot.shared.clock import Clock, utcnow
from careerpilot.shared.logging import get_logger

log = get_logger(__name__)
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _json(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (UUID, Decimal)):
        return str(value)
    if isinstance(value, (bytes, memoryview)):
        return None  # no binary columns are meant to be exported
    raise TypeError(type(value).__name__)


def _safe_name(name: str) -> str:
    cleaned = _SAFE.sub("_", name).strip("._") or "file"
    return cleaned[-100:]


@dataclass(frozen=True, slots=True)
class Export:
    filename: str
    content: bytes
    tables: int
    rows: int
    files: int


@dataclass(slots=True)
class AccountService:
    tx: TxFactory
    reader: Callable[[Tx], DataReader]
    purger: Callable[[Tx], Purger]
    audit: Callable[[Tx], AuditLog]
    files: Files
    closer: AccountCloser
    integration_source: IntegrationSource
    clock: Clock = utcnow
    # Run before the rows go, e.g. revoke the Gmail token at Google. Failures are logged.
    before_delete: list[Callable[[UUID], Awaitable[None]]] = field(default_factory=list)

    async def export(self, user_id: UUID) -> Export:
        data: dict[str, list[dict[str, Any]]] = {}
        file_keys: list[tuple[str, str]] = []  # (storage key, path in the ZIP)
        async with self.tx(user_id) as tx:
            reader = self.reader(tx)
            for table, hidden in EXPORTED.items():
                rows = await reader.rows(table, OWNER_COLUMN.get(table, "user_id"), user_id)
                file_keys.extend(_files_of(table, rows))
                data[table] = [{k: v for k, v in r.items() if k not in hidden} for r in rows]
            await self.audit(tx).append(
                AuditEntry(
                    actor="user",
                    action="account.exported",
                    outcome="success",
                    user_id=user_id,
                    data={"rows": str(sum(len(v) for v in data.values()))},
                )
            )
        now = self.clock()
        buffer = io.BytesIO()
        written = 0
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            doc = {
                "format": EXPORT_FORMAT,
                "exported_at": now.isoformat(),
                "user_id": str(user_id),
                "tables": data,
            }
            zf.writestr("data.json", json.dumps(doc, default=_json, ensure_ascii=False, indent=1))
            for key, path in file_keys:
                try:
                    zf.writestr(path, await self.files.get(key))
                    written += 1
                except (FileNotFoundError, ValueError):
                    log.warning("export_file_missing", path=path)
            zf.writestr("README.txt", _README)
        return Export(
            filename=f"careerpilot-export-{now:%Y%m%d}.zip",
            content=buffer.getvalue(),
            tables=len(data),
            rows=sum(len(v) for v in data.values()),
            files=written,
        )

    async def delete_account(self, user_id: UUID, confirm_email: str) -> None:
        """Close the account (no more sign-in), then remove every row and file. Not reversible."""
        await self.closer.close_account(user_id, confirm_email)
        for hook in self.before_delete:
            try:
                await hook(user_id)
            except Exception:
                log.exception("account_before_delete_failed", user_id=str(user_id))
        async with self.tx(user_id) as tx:
            await self.audit(tx).append(
                AuditEntry(
                    actor="user",
                    action="account.deleted",
                    outcome="success",
                    user_id=user_id,
                    target_type="user",
                    target_id=str(user_id),
                )
            )
            await self.purger(tx).purge(user_id)
        try:
            await self.files.delete_prefix(f"users/{user_id}")
        except OSError:
            # Rows are gone: what is left is unreachable bytes. Logged for the operator.
            log.exception("account_files_not_deleted", user_id=str(user_id))

    async def integrations(self, user_id: UUID) -> list[Integration]:
        return await self.integration_source.integrations(user_id)


def _files_of(table: str, rows: list[dict[str, Any]]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if table == "document_versions":
        for r in rows:
            if r.get("scan_status") == "clean" and r.get("storage_key"):
                name = _safe_name(str(r.get("filename") or "file"))
                out.append(
                    (
                        r["storage_key"],
                        f"files/documents/{r['document_id']}/v{r['version_no']}-{name}",
                    )
                )
    elif table == "draft_versions":
        for r in rows:
            if r.get("pdf_key"):
                out.append(
                    (r["pdf_key"], f"files/drafts/{r['draft_id']}/{r['kind']}-v{r['number']}.pdf")
                )
    return out


_README = """CareerPilot data export

data.json  Every row CareerPilot holds about you, table by table.
           Left out: your password hash, session token hashes, internal file paths and the
           audit log's hash chain. Times are UTC (ISO 8601).
files/     Files you uploaded that passed the malware scan, and the PDFs of your drafts.
"""
