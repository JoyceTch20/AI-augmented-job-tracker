"""Child process for text extraction: bytes on stdin, JSON on stdout. Never imported by the API.

Usage: python -m careerpilot.documents.infrastructure.extract_child <media type> <cpu s> <bytes>
"""

import contextlib
import io
import json
import re
import resource
import sys
import unicodedata

MAX_PDF_PAGES = 30
MAX_CHARS = 100_000


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\x00", "")
    text = re.sub(r"[ \t\N{NO-BREAK SPACE}]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:MAX_CHARS]


def from_pdf(content: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
    if reader.is_encrypted:
        raise ValueError("encrypted")
    pages = reader.pages[:MAX_PDF_PAGES]
    return "\n\n".join(page.extract_text() or "" for page in pages)


def from_docx(content: bytes) -> str:
    from docx import Document

    doc = Document(io.BytesIO(content))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            parts.append(" | ".join(c for c in dict.fromkeys(cells) if c))
    return "\n".join(parts)


def from_tex(content: bytes) -> str:
    from pylatexenc.latex2text import LatexNodes2Text

    source = content.decode("utf-8")
    # Comments may hold notes the user never meant to share; drop them before conversion.
    source = re.sub(r"(?<!\\)%.*", "", source)
    return str(LatexNodes2Text(math_mode="verbatim").latex_to_text(source))


EXTRACTORS = {
    "application/pdf": from_pdf,
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": from_docx,
    "application/x-tex": from_tex,
}


def limit_resources(cpu_seconds: int, memory_bytes: int) -> None:
    """Applied before any input is read. The kernel kills the process past either limit."""
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    # Enforced on Linux (the deployment target); macOS ignores or refuses RLIMIT_AS.
    with contextlib.suppress(ValueError, OSError):
        resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))


def main() -> int:
    if len(sys.argv) != 4:
        return 2
    media_type = sys.argv[1]
    limit_resources(int(sys.argv[2]), int(sys.argv[3]))
    extractor = EXTRACTORS.get(media_type)
    if extractor is None:
        print(json.dumps({"error": "unsupported"}))
        return 0
    content = sys.stdin.buffer.read()
    try:
        text = normalise(extractor(content))
    except ValueError as exc:
        reason = str(exc) if str(exc) == "encrypted" else "unreadable"
        print(json.dumps({"error": reason}))
        return 0
    except Exception:
        print(json.dumps({"error": "unreadable"}))
        return 0
    if len(text) < 20:
        print(json.dumps({"error": "no_text"}))  # e.g. a scanned PDF without a text layer
        return 0
    print(json.dumps({"text": text}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
