"""Compile LaTeX to PDF with Tectonic, contained (ADR-0004).

- `--untrusted`: no shell escape and no other insecure engine features, whatever the input.
- `--only-cached` (production): no network; the bundle is baked into the image.
- A fresh temporary directory per compile, a clean environment, a wall-clock timeout, and
  CPU-time and file-size limits on the child process.
- Input is only ever produced by our templates from escaped text; these limits are the second
  line of defence.
"""

import asyncio
import contextlib
import os
import resource
import tempfile
from dataclasses import dataclass
from pathlib import Path

from careerpilot.builder.application.ports import CompileError, CompileResult

MAX_PDF_BYTES = 5 * 1024 * 1024
MAX_LOG_CHARS = 20_000


def _limits(cpu_seconds: int) -> None:  # pragma: no cover - runs in the child process
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(resource.RLIMIT_FSIZE, (64 * 1024 * 1024, 64 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


@dataclass(frozen=True, slots=True)
class TectonicCompiler:
    binary: str
    only_cached: bool = False
    timeout_s: float = 90.0
    cpu_seconds: int = 60

    async def compile(self, tex: str) -> CompileResult:
        with tempfile.TemporaryDirectory(prefix="cp-tex-") as work:
            root = Path(work)
            (root / "main.tex").write_text(tex, encoding="utf-8")
            argv = [
                self.binary,
                "-X",
                "compile",
                "--untrusted",
                "--keep-logs",
                "--outdir",
                str(root),
            ]
            if self.only_cached:
                argv.append("--only-cached")
            argv.append(str(root / "main.tex"))
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": os.environ.get("HOME", work),
                "LANG": "C.UTF-8",
            }
            if "XDG_CACHE_HOME" in os.environ:
                env["XDG_CACHE_HOME"] = os.environ["XDG_CACHE_HOME"]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    cwd=work,
                    env=env,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    preexec_fn=lambda: _limits(self.cpu_seconds),
                )
            except FileNotFoundError as exc:
                raise CompileError(
                    "COMPILER_MISSING", "The PDF compiler is not installed."
                ) from exc
            try:
                output, _ = await asyncio.wait_for(proc.communicate(), self.timeout_s)
            except TimeoutError as exc:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
                raise CompileError("COMPILE_TIMEOUT", "The PDF took too long to build.") from exc
            log_path = root / "main.log"
            log = log_path.read_text("utf-8", "replace") if log_path.exists() else ""
            log = (log or output.decode("utf-8", "replace"))[-MAX_LOG_CHARS:]
            pdf_path = root / "main.pdf"
            if proc.returncode != 0 or not pdf_path.exists():
                raise CompileError("COMPILE_FAILED", "The PDF could not be built.", log)
            pdf = pdf_path.read_bytes()
            if len(pdf) > MAX_PDF_BYTES:
                raise CompileError("PDF_TOO_LARGE", "The PDF is unexpectedly large.", log)
            return CompileResult(pdf=pdf, log=log)
