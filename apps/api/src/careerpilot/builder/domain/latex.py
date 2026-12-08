"""Turning user text into LaTeX that can only ever print that text.

Every value a template prints goes through `escape` (the template environment applies it to
every expression; templates cannot opt out). After escaping, no character can start a command,
open or close a group, switch to math, start a comment, or be read as an optional argument.
"""

import re
import unicodedata

_REPLACEMENTS = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "$": r"\$",
    "&": r"\&",
    "#": r"\#",
    "%": r"\%",
    "_": r"\_",
    "^": r"\textasciicircum{}",
    "~": r"\textasciitilde{}",
    # Brackets would be read as an optional argument right after \item or \\.
    "[": "{[}",
    "]": "{]}",
    # Typewriter-ish characters that some fonts map oddly.
    "<": r"\textless{}",
    ">": r"\textgreater{}",
    "|": r"\textbar{}",
    '"': "{\\textquotedbl}",
    # Ligatures that would turn two hyphens into a dash, or ?` and !` into inverted marks.
    "-": "-{}",
    "`": "{`}",
}
_SPECIAL = re.compile("|".join(re.escape(k) for k in _REPLACEMENTS))
_SPACES = re.compile("[ \t\r\n\f\v\u00a0\u2028\u2029]+")


def _printable(ch: str) -> bool:
    category = unicodedata.category(ch)
    # Control, format (zero-width, bidi overrides), surrogate, private use, unassigned.
    return not category.startswith("C")


def escape(value: object) -> str:
    """Plain text in, LaTeX that typesets exactly that text out. Line breaks become spaces."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFC", str(value))
    text = _SPACES.sub(" ", text)
    text = "".join(ch for ch in text if _printable(ch))
    return _SPECIAL.sub(lambda m: _REPLACEMENTS[m.group(0)], text).strip()


MONTHS = {
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "fr": [
        "janv.",
        "févr.",
        "mars",
        "avr.",
        "mai",
        "juin",
        "juil.",
        "août",
        "sept.",
        "oct.",
        "nov.",
        "déc.",
    ],
}
PRESENT = {"en": "present", "fr": "aujourd'hui"}


def month_label(ym: str | None, language: str) -> str:
    if not ym:
        return ""
    year, month = ym.split("-")
    return f"{MONTHS[language][int(month) - 1]} {year}"


def period(start: str | None, end: str | None, language: str, ongoing: bool = True) -> str:
    """'Mar 2021 - present' style (with an en dash); empty when nothing is known."""
    first = month_label(start, language)
    last = month_label(end, language) if end else (PRESENT[language] if ongoing and start else "")
    if first and last:
        return f"{first} \u2013 {last}"
    return first or last
