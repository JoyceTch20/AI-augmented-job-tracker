"""Read back a compiled PDF: page count and text, for the checks in domain/pdfcheck.py."""

import io

from pypdf import PdfReader as _PyPdf

from careerpilot.builder.application.ports import PdfText


class PypdfReader:
    def read(self, pdf: bytes) -> PdfText:
        reader = _PyPdf(io.BytesIO(pdf))
        return PdfText(
            pages=len(reader.pages),
            text="\n".join(page.extract_text() or "" for page in reader.pages),
        )
