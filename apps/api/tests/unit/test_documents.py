"""File acceptance, storage, the ClamAV protocol and the extraction child process."""

import asyncio
import struct
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest

from careerpilot.documents.application.ports import ScannerUnavailableError, TextExtractionError
from careerpilot.documents.domain.documents import ScanStatus, storage_key
from careerpilot.documents.domain.files import (
    MAX_FILE_BYTES,
    DocumentKind,
    MediaType,
    accept_file,
    display_filename,
    sniff,
)
from careerpilot.documents.infrastructure.scanner import ClamdScanner, parse_reply
from careerpilot.documents.infrastructure.storage import FilesystemStorage
from careerpilot.documents.infrastructure.text_extraction import SubprocessTextExtractor
from careerpilot.shared.errors import ValidationFailedError
from tests import samples

# --- what we accept ----------------------------------------------------------------------


def test_sniff_uses_content_not_names() -> None:
    assert sniff(samples.pdf()) is MediaType.PDF
    assert sniff(samples.docx()) is MediaType.DOCX
    assert sniff(samples.TEX_CV) is MediaType.TEX
    assert sniff(samples.PNG) is MediaType.PNG
    assert sniff(samples.JPEG) is MediaType.JPEG
    assert sniff(b"MZ\x90\x00 an executable") is None
    assert sniff(b"<html><script>alert(1)</script></html>") is None
    assert sniff(samples.zip_bytes({"a.txt": b"x"})) is None  # a ZIP that is not a Word file
    assert sniff(b"\\documentclass{x}\xff\xfe") is None  # TeX must be UTF-8 text


def test_accept_file_applies_kind_rules_and_limits() -> None:
    assert accept_file(DocumentKind.CV, samples.TEX_CV) is MediaType.TEX
    assert accept_file(DocumentKind.CERTIFICATE, samples.PNG) is MediaType.PNG

    def code(kind: DocumentKind, content: bytes) -> str:
        with pytest.raises(ValidationFailedError) as err:
            accept_file(kind, content)
        return err.value.code

    assert code(DocumentKind.CV, b"") == "FILE_EMPTY"
    assert code(DocumentKind.CV, b"%PDF-" + b"0" * MAX_FILE_BYTES) == "FILE_TOO_LARGE"
    assert code(DocumentKind.CV, samples.PNG) == "FILE_TYPE_REFUSED"  # an image is not a CV
    assert code(DocumentKind.CERTIFICATE, samples.TEX_CV) == "FILE_TYPE_REFUSED"
    assert code(DocumentKind.OTHER, b"#!/bin/sh\nrm -rf /") == "FILE_TYPE_REFUSED"


def test_docx_archives_are_bounded() -> None:
    def code(content: bytes) -> str:
        with pytest.raises(ValidationFailedError) as err:
            accept_file(DocumentKind.CV, content)
        return err.value.code

    word = {"[Content_Types].xml": b"<Types/>", "word/document.xml": b"<w:document/>"}
    assert code(samples.docx_bomb()) == "FILE_INVALID"
    assert code(samples.zip_bytes({**word, "../evil.xml": b"x"})) == "FILE_INVALID"
    many = {**word, **{f"word/p{i}.xml": b"x" for i in range(1001)}}
    assert code(samples.zip_bytes(many, zipfile.ZIP_STORED)) == "FILE_INVALID"
    huge = {**word, "word/big.bin": b"\0" * (51 * 1024 * 1024)}
    assert code(samples.zip_bytes(huge, zipfile.ZIP_STORED)) in ("FILE_INVALID", "FILE_TOO_LARGE")


def test_display_filename_is_safe() -> None:
    assert display_filename("CV Grace (2024).pdf", MediaType.PDF) == "CV Grace (2024).pdf"
    assert display_filename("../../etc/passwd", MediaType.PDF) == "passwd.pdf"
    assert display_filename("C:\\Users\\me\\cv.docx", MediaType.DOCX) == "cv.docx"
    assert display_filename('a"b\r\nc<script>.pdf', MediaType.PDF) == "a_b_c_script.pdf"
    assert display_filename("evil.exe", MediaType.PNG) == "evil.png"  # type from content
    assert display_filename(None, MediaType.JPEG) == "document.jpg"
    assert display_filename("...", MediaType.PDF) == "document.pdf"
    assert display_filename("Lebenslauf_Müller.pdf", MediaType.PDF) == "Lebenslauf_Müller.pdf"


# --- storage -----------------------------------------------------------------------------


async def test_filesystem_storage_round_trip_and_key_validation(tmp_path: Path) -> None:
    storage = FilesystemStorage(tmp_path)
    key = storage_key(uuid4(), uuid4(), uuid4())
    await storage.put(key, b"hello")
    assert await storage.get(key) == b"hello"
    await storage.put(key, b"replaced")
    assert await storage.get(key) == b"replaced"
    path = tmp_path / key
    assert path.stat().st_mode & 0o777 == 0o600
    assert not [p for p in path.parent.iterdir() if p.name.endswith(".tmp")]
    await storage.delete(key)
    await storage.delete(key)  # idempotent
    assert not path.exists()

    for bad in ("../escape", "/etc/passwd", "users/../../x", "users//x", "Users/X", "", "a\0b"):
        with pytest.raises(ValueError, match="invalid storage key"):
            await storage.get(bad)


# --- ClamAV ------------------------------------------------------------------------------


def test_parse_reply() -> None:
    assert parse_reply("stream: OK").status is ScanStatus.CLEAN
    infected = parse_reply("stream: Win.Test.EICAR_HDB-1 FOUND")
    assert infected.status is ScanStatus.INFECTED and infected.signature == "Win.Test.EICAR_HDB-1"
    assert parse_reply("INSTREAM size limit exceeded. ERROR").status is ScanStatus.FAILED
    assert parse_reply("").status is ScanStatus.FAILED


@pytest.fixture
async def fake_clamd() -> AsyncIterator[tuple[int, list[bytes], list[bytes]]]:
    """A local server speaking clamd's INSTREAM protocol; replies are queued by the test."""
    received: list[bytes] = []
    replies: list[bytes] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        assert await reader.readexactly(10) == b"zINSTREAM\0"
        data = bytearray()
        while size := struct.unpack("!I", await reader.readexactly(4))[0]:
            data += await reader.readexactly(size)
        received.append(bytes(data))
        writer.write(replies.pop(0))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        yield port, received, replies


async def test_clamd_scanner_protocol(fake_clamd: tuple[int, list[bytes], list[bytes]]) -> None:
    port, received, replies = fake_clamd
    scanner = ClamdScanner("127.0.0.1", port, timeout=5)
    content = b"x" * (200 * 1024)  # several chunks
    replies += [b"stream: OK\0", b"stream: Eicar-Signature FOUND\0", b"stream: oops ERROR\0"]
    assert (await scanner.scan(content)).status is ScanStatus.CLEAN
    assert received[0] == content
    found = await scanner.scan(b"eicar")
    assert (found.status, found.signature) == (ScanStatus.INFECTED, "Eicar-Signature")
    assert (await scanner.scan(b"x")).status is ScanStatus.FAILED


async def test_clamd_scanner_unavailable_is_retryable() -> None:
    probe = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port = probe.sockets[0].getsockname()[1]
    probe.close()
    await probe.wait_closed()
    with pytest.raises(ScannerUnavailableError):
        await ClamdScanner("127.0.0.1", port, timeout=2).scan(b"x")


# --- text extraction (real child process) ------------------------------------------------


async def test_extracts_pdf_docx_and_tex() -> None:
    extractor = SubprocessTextExtractor()
    text = await extractor.extract(MediaType.PDF, samples.pdf())
    assert all(line in text for line in samples.CV_LINES)

    text = await extractor.extract(MediaType.DOCX, samples.docx())
    assert all(line in text for line in samples.CV_LINES)
    assert "Languages | French, English" in text

    text = await extractor.extract(MediaType.TEX, samples.TEX_CV)
    assert "Senior engineer at Acme" in text and "Python, SQL" in text
    assert "\\section" not in text
    assert "70k" not in text  # LaTeX comments are dropped


@pytest.mark.parametrize(
    ("media_type", "content", "reason"),
    [
        (MediaType.PDF, samples.encrypted_pdf(), "encrypted"),
        (MediaType.PDF, samples.blank_pdf(), "no_text"),
        (MediaType.PDF, b"%PDF-1.4 garbage", "unreadable"),
        (MediaType.DOCX, b"PK\x03\x04 not a zip", "unreadable"),
        (MediaType.PNG, samples.PNG, "unsupported"),
    ],
)
async def test_extraction_failures_have_reasons(
    media_type: MediaType, content: bytes, reason: str
) -> None:
    with pytest.raises(TextExtractionError) as err:
        await SubprocessTextExtractor().extract(media_type, content)
    assert err.value.reason == reason


async def test_extraction_timeout_kills_the_child() -> None:
    extractor = SubprocessTextExtractor(timeout=1, child_module="tests.unit.hostile_child")
    started = asyncio.get_running_loop().time()
    with pytest.raises(TextExtractionError) as err:
        await extractor.extract(MediaType.PDF, b"sleep")
    assert err.value.reason == "timeout"
    assert asyncio.get_running_loop().time() - started < 5


async def test_cpu_limit_kills_a_spinning_child() -> None:
    extractor = SubprocessTextExtractor(
        timeout=20, cpu_seconds=1, child_module="tests.unit.hostile_child"
    )
    with pytest.raises(TextExtractionError) as err:
        await extractor.extract(MediaType.PDF, b"spin")
    assert err.value.reason == "unreadable"  # killed by the kernel (SIGXCPU), not the timeout
