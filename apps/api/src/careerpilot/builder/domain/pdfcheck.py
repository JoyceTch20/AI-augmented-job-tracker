"""Checks on the compiled PDF: did everything make it onto the page, and does it fit?"""

import re
from dataclasses import dataclass

from careerpilot.builder.domain.content import CvContent, LetterContent
from careerpilot.builder.domain.validation import Issue, IssueCode
from careerpilot.matching.domain.skills import fold


@dataclass(frozen=True, slots=True)
class PdfFacts:
    pages: int
    text: str  # extracted text of every page
    log: str  # the compiler's log


def _squash(text: str) -> str:
    # PDF text extraction loses spaces and hyphenation: compare letters and digits only.
    return re.sub(r"[^a-z0-9]", "", fold(text))


def _expected(content: CvContent | LetterContent) -> list[tuple[str, str]]:
    if isinstance(content, CvContent):
        out = [("identity.name", content.identity.name)]
        out += [(f"experiences[{i}].company", e.company) for i, e in enumerate(content.experiences)]
        out += [
            (f"education[{i}].institution", e.institution) for i, e in enumerate(content.education)
        ]
        out += [
            (f"skills[{g}].skills[{i}].name", s.name)
            for g, group in enumerate(content.skills)
            for i, s in enumerate(group.skills)
        ]
        return out
    return [("sender.name", content.sender.name), ("company", content.company)]


def check_pdf(content: CvContent | LetterContent, pdf: PdfFacts, max_pages: int) -> list[Issue]:
    issues: list[Issue] = []
    if pdf.pages > max_pages:
        issues.append(
            Issue(
                IssueCode.TOO_LONG,
                "warning",
                "",
                f"The document runs to {pdf.pages} pages; you asked for {max_pages}. "
                "Remove a few lines.",
            )
        )
    text = _squash(pdf.text)
    for path, value in _expected(content):
        needle = _squash(value)
        if needle and needle not in text:
            issues.append(
                Issue(
                    IssueCode.MISSING_FROM_PDF, "error", path, f"“{value}” is missing from the PDF."
                )
            )
    missing = sorted(set(re.findall(r"Missing character: There is no (.) ", pdf.log)))
    if missing:
        issues.append(
            Issue(
                IssueCode.MISSING_GLYPHS,
                "warning",
                "",
                "Some characters cannot be printed with this font and were left out: "
                + " ".join(missing),
            )
        )
    return issues
