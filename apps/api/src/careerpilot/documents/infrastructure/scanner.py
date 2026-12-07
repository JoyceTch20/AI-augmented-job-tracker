"""Malware scanning with ClamAV (clamd's INSTREAM protocol over TCP)."""

import asyncio
import struct

import structlog

from careerpilot.documents.application.ports import ScannerUnavailableError
from careerpilot.documents.domain.documents import ScanResult, ScanStatus

log = structlog.get_logger(__name__)
CHUNK = 64 * 1024


class ClamdScanner:
    def __init__(self, host: str, port: int = 3310, timeout: float = 60.0) -> None:
        self._host, self._port, self._timeout = host, port, timeout

    async def scan(self, content: bytes) -> ScanResult:
        try:
            reply = await asyncio.wait_for(self._instream(content), self._timeout)
        except (OSError, TimeoutError, asyncio.IncompleteReadError) as exc:
            log.warning("clamav.unavailable", error=type(exc).__name__)
            raise ScannerUnavailableError(type(exc).__name__) from exc
        return parse_reply(reply)

    async def _instream(self, content: bytes) -> str:
        reader, writer = await asyncio.open_connection(self._host, self._port)
        try:
            writer.write(b"zINSTREAM\0")
            for i in range(0, len(content), CHUNK):
                chunk = content[i : i + CHUNK]
                writer.write(struct.pack("!I", len(chunk)) + chunk)
                await writer.drain()
            writer.write(struct.pack("!I", 0))
            await writer.drain()
            data = await reader.readuntil(b"\0")
            return data.rstrip(b"\0").decode("utf-8", "replace")
        finally:
            writer.close()
            await writer.wait_closed()


def parse_reply(reply: str) -> ScanResult:
    """`stream: OK`, `stream: <signature> FOUND`, or `... ERROR`."""
    body = reply.split(":", 1)[1].strip() if ":" in reply else reply.strip()
    if body == "OK":
        return ScanResult(ScanStatus.CLEAN, "clamav")
    if body.endswith(" FOUND"):
        return ScanResult(ScanStatus.INFECTED, "clamav", body.removesuffix(" FOUND"))
    log.warning("clamav.error", reply=reply[:200])
    return ScanResult(ScanStatus.FAILED, "clamav")


class NoScanner:
    """Development only, when no ClamAV is running: marks files clean, labelled as unscanned.

    The container refuses to use it in production (bootstrap).
    """

    async def scan(self, content: bytes) -> ScanResult:
        return ScanResult(ScanStatus.CLEAN, "none")
