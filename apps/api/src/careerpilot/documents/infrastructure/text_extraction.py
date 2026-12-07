"""Text extraction from PDF, DOCX and LaTeX, isolated in a child process.

Parsers for untrusted files are where memory blow-ups and hangs happen, so the parsing runs in
`python -m careerpilot.documents.infrastructure.extract_child`, which caps its own CPU time and
memory before reading any input. The parent adds a wall-clock timeout and only exchanges bytes
and JSON with it.
"""

import asyncio
import json
import os
import sys

import structlog

from careerpilot.documents.application.ports import TextExtractionError
from careerpilot.documents.domain.files import MediaType

log = structlog.get_logger(__name__)
CHILD_MODULE = "careerpilot.documents.infrastructure.extract_child"


class SubprocessTextExtractor:
    def __init__(
        self,
        timeout: float = 30.0,
        cpu_seconds: int = 20,
        memory_bytes: int = 1024**3,
        child_module: str = CHILD_MODULE,
    ) -> None:
        self._timeout, self._cpu, self._memory = timeout, cpu_seconds, memory_bytes
        self._module = child_module

    async def extract(self, media_type: MediaType, content: bytes) -> str:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            self._module,
            media_type.value,
            str(self._cpu),
            str(self._memory),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8"},
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(content), self._timeout)
        except TimeoutError as exc:
            process.kill()
            await process.wait()
            raise TextExtractionError("timeout") from exc
        if process.returncode != 0:
            log.warning("text_extraction.crashed", code=process.returncode, stderr=stderr[-500:])
            raise TextExtractionError("unreadable")
        try:
            result = json.loads(stdout)
        except ValueError as exc:
            raise TextExtractionError("unreadable") from exc
        if "error" in result:
            raise TextExtractionError(str(result["error"]))
        return str(result["text"])
