"""Jinja-LaTeX rendering (ADR-0004): content models in, a .tex document out.

The environment escapes every printed value (`finalize=escape`), raises on undefined names,
and has no access to the file system beyond the bundled templates.
"""

from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from careerpilot.builder.domain.content import (
    CvContent,
    CvEducation,
    CvIdentity,
    CvLanguage,
    LetterContent,
)
from careerpilot.builder.domain.latex import escape, month_label, period

TEMPLATES = Path(__file__).parent / "templates"

HEADINGS = {
    "en": {
        "profile": "Profile",
        "experience": "Experience",
        "education": "Education",
        "projects": "Projects",
        "skills": "Skills",
        "more": "Languages and certifications",
        "languages": "Languages",
        "subject": "Application:",
    },
    "fr": {
        "profile": "Profil",
        "experience": "Expérience",
        "education": "Formation",
        "projects": "Projets",
        "skills": "Compétences",
        "more": "Langues et certifications",
        "languages": "Langues",
        "subject": "Candidature :",
    },
}

LANGUAGE_NAMES = {
    "en": {
        "en": "English",
        "fr": "French",
        "de": "German",
        "es": "Spanish",
        "it": "Italian",
        "pt": "Portuguese",
        "nl": "Dutch",
        "ar": "Arabic",
        "zh": "Chinese",
        "ja": "Japanese",
    },
    "fr": {
        "en": "Anglais",
        "fr": "Français",
        "de": "Allemand",
        "es": "Espagnol",
        "it": "Italien",
        "pt": "Portugais",
        "nl": "Néerlandais",
        "ar": "Arabe",
        "zh": "Chinois",
        "ja": "Japonais",
    },
}
NATIVE = {"en": "native", "fr": "langue maternelle"}


def _environment() -> Environment:
    return Environment(
        loader=FileSystemLoader(TEMPLATES),
        block_start_string=r"\BLOCK{",
        block_end_string="}",
        variable_start_string=r"\VAR{",
        variable_end_string="}",
        comment_start_string=r"\#{",
        comment_end_string="}",
        trim_blocks=True,
        lstrip_blocks=True,
        autoescape=False,  # noqa: S701 - HTML escaping is wrong for LaTeX; `finalize` escapes
        finalize=escape,
        undefined=StrictUndefined,
        keep_trailing_newline=True,
    )


_ENV = _environment()


def _helpers(language: str) -> dict[str, Any]:
    def contact(identity: CvIdentity) -> str:
        parts = [identity.location, identity.email, identity.phone, *identity.links]
        return "  ·  ".join(p for p in parts if p)

    def degree(edu: CvEducation) -> str:
        return " \u2013 ".join(p for p in (edu.degree, edu.field) if p) or edu.institution

    def languages(items: list[CvLanguage]) -> str:
        names = LANGUAGE_NAMES[language]
        out = []
        for item in items:
            name = names.get(item.language, item.language.upper())
            level = NATIVE[language] if item.level == "native" else item.level
            out.append(f"{name} ({level})" if level else name)
        return ", ".join(out)

    return {
        "t": HEADINGS[language],
        "period": lambda start, end, ongoing=True: period(start, end, language, ongoing),
        "month": lambda ym: month_label(ym, language),
        "contact": contact,
        "degree": degree,
        "languages": languages,
    }


def render_cv(cv: CvContent) -> str:
    template = _ENV.get_template(f"{cv.template.value}.tex.j2")
    return template.render(cv=cv, **_helpers(cv.language))


def render_letter(letter: LetterContent) -> str:
    template = _ENV.get_template("letter.tex.j2")
    return template.render(letter=letter, **_helpers(letter.language))
