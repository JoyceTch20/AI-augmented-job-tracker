"""Real compilation with Tectonic: every template, both languages, and hostile text.

Needs the Tectonic binary: CP_TEST_TECTONIC=/path/to/tectonic. When CP_REQUIRE_TECTONIC=1 (CI)
a missing binary fails the run instead of skipping, so this can never be silently left out.
"""

import contextlib
import os
import shutil
from pathlib import Path

import pytest

from careerpilot.builder.application.ports import CompileError
from careerpilot.builder.domain.content import Template
from careerpilot.builder.domain.pdfcheck import PdfFacts, check_pdf
from careerpilot.builder.domain.selection import Posting, build_cv, build_letter
from careerpilot.builder.infrastructure.pdf import PypdfReader
from careerpilot.builder.infrastructure.render import render_cv, render_letter
from careerpilot.builder.infrastructure.tectonic import TectonicCompiler
from tests.matching_golden import JOBS, PERSONAS, TODAY
from tests.unit.test_builder import HOSTILE

BINARY = os.environ.get("CP_TEST_TECTONIC") or shutil.which("tectonic")

if BINARY is None:
    if os.environ.get("CP_REQUIRE_TECTONIC") == "1":
        raise RuntimeError("CP_REQUIRE_TECTONIC=1 but no Tectonic binary (set CP_TEST_TECTONIC)")
    pytest.skip("Tectonic not installed (set CP_TEST_TECTONIC)", allow_module_level=True)

COMPILER = TectonicCompiler(binary=str(BINARY), timeout_s=300)


def _posting() -> Posting:
    job = JOBS["senior_data_paris"]
    return Posting(job.title, job.company, job.description, job.location)


@pytest.mark.parametrize("language", ["en", "fr"])
@pytest.mark.parametrize("template", list(Template))
async def test_every_template_compiles_and_passes_pdf_checks(
    language: str, template: Template
) -> None:
    p = PERSONAS["data"]
    profile = p.profile.model_copy(update={"last_name": "Durand-Lefèvre", "city": "Paris"})
    cv = build_cv(p.facts, profile, _posting(), language=language, template=template)  # type: ignore[arg-type]
    result = await COMPILER.compile(render_cv(cv))
    text = PypdfReader().read(result.pdf)
    assert result.pdf.startswith(b"%PDF")
    assert check_pdf(cv, PdfFacts(text.pages, text.text, result.log), 1) == []


async def test_letter_compiles() -> None:
    p = PERSONAS["data"]
    cv = build_cv(p.facts, p.profile, _posting(), language="fr")
    letter = build_letter(cv, p.facts, _posting(), TODAY)
    result = await COMPILER.compile(render_letter(letter))
    text = PypdfReader().read(result.pdf)
    assert text.pages == 1 and "Fintechly" in text.text


async def test_hostile_text_compiles_and_prints_literally() -> None:
    p = PERSONAS["data"]
    profile = p.profile.model_copy(update={"headline": "Plain headline"})
    cv = build_cv(p.facts, profile, _posting())
    bullets = cv.experiences[0].bullets
    bullets[0].text = " ".join(HOSTILE[:9])[:600]
    cv.experiences[0].company = "Acme } \\end{document} {"
    result = await COMPILER.compile(render_cv(cv))
    text = PypdfReader().read(result.pdf).text
    # The text was typeset, not executed: the commands appear as characters on the page.
    assert "input{/etc/passwd}" in text.replace(" ", "")
    assert "write18" in text


async def test_invalid_latex_is_reported_not_crashing() -> None:
    with pytest.raises(CompileError) as info:
        await COMPILER.compile(
            r"\documentclass{article}\begin{document}\undefinedmacro\end{document}"
        )
    assert info.value.code == "COMPILE_FAILED"
    assert "Undefined control sequence" in info.value.log


async def test_shell_escape_is_refused() -> None:
    # Even if raw LaTeX reached the compiler, untrusted mode blocks shell escape.
    tex = r"\documentclass{article}\begin{document}\immediate\write18{touch /tmp/cp-pwned}ok\end{document}"
    with contextlib.suppress(CompileError):
        await COMPILER.compile(tex)
    assert not Path("/tmp/cp-pwned").exists()  # noqa: S108 - checking that nothing was written
