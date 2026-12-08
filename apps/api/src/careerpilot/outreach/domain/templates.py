"""First drafts from fixed English and French templates (ADR-0017). No model writes them.

Every sentence uses only the job, the application and your profile. A missing fact drops its
sentence or line: nothing is invented, and no "[placeholder]" is left for you to catch.
"""

from dataclasses import dataclass
from datetime import datetime

from careerpilot.outreach.domain.context import OutreachContext
from careerpilot.outreach.domain.messages import Channel, Language

_MONTHS = {
    Language.EN: (
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ),
    Language.FR: (
        "janvier",
        "février",
        "mars",
        "avril",
        "mai",
        "juin",
        "juillet",
        "août",
        "septembre",
        "octobre",
        "novembre",
        "décembre",
    ),
}


@dataclass(frozen=True, slots=True)
class Draft:
    subject: str | None
    body: str


def format_date(value: datetime, language: Language) -> str:
    return f"{value.day} {_MONTHS[language][value.month - 1]} {value.year}"


def _greeting(name: str | None, language: Language) -> str:
    if language is Language.FR:
        return f"Bonjour {name}," if name else "Bonjour,"
    return f"Hello {name}," if name else "Hello,"


def _signature(ctx: OutreachContext, language: Language, *, contacts: bool) -> list[str]:
    s = ctx.sender
    lines = ["Bien cordialement," if language is Language.FR else "Best regards,"]
    if s.full_name:
        lines.append(s.full_name)
    if contacts:
        lines.extend(x for x in (s.phone, s.email, s.linkedin_url) if x)
    return lines


def _headline(ctx: OutreachContext, language: Language) -> str | None:
    h = ctx.sender.headline
    if not h:
        return None
    return f"En bref : {h}." if language is Language.FR else f"In short: {h}."


def _email(ctx: OutreachContext, language: Language, name: str | None, attach: bool) -> Draft:
    t, c, fr = ctx.job_title, ctx.company, language is Language.FR
    who = ctx.sender.full_name
    subject = (f"Candidature : {t}" if fr else f"Application: {t}") + (
        f" \u2013 {who}" if who else ""
    )
    lines = [_greeting(name, language), ""]
    lines.append(
        f"Je vous écris au sujet du poste de {t} chez {c}."
        if fr
        else f"I am writing about the {t} position at {c}."
    )
    if ctx.submitted_at:
        d = format_date(ctx.submitted_at, language)
        lines.append(
            f"J'ai postulé le {d} et souhaitais me présenter directement."
            if fr
            else f"I applied on {d} and wanted to introduce myself directly."
        )
    if attach:
        lines.append(
            "Vous trouverez mon CV et ma lettre de motivation en pièces jointes."
            if fr
            else "My CV and cover letter are attached."
        )
    headline = _headline(ctx, language)
    if headline:
        lines.append(headline)
    lines += [
        "",
        (
            f"Je serais ravi(e) d'échanger sur la façon dont je pourrais contribuer chez {c}."
            if fr
            else f"I would welcome the chance to discuss how I could contribute at {c}."
        ),
        "",
        *_signature(ctx, language, contacts=True),
    ]
    return Draft(subject, "\n".join(lines))


def _follow_up(ctx: OutreachContext, language: Language, name: str | None) -> Draft:
    t, c, fr = ctx.job_title, ctx.company, language is Language.FR
    subject = f"Suivi de ma candidature : {t}" if fr else f"Following up: {t} application"
    if ctx.submitted_at:
        d = format_date(ctx.submitted_at, language)
        opening = (
            f"J'ai postulé au poste de {t} chez {c} le {d} et me permets de revenir vers vous."
            if fr
            else f"I applied for the {t} position at {c} on {d} and wanted to follow up."
        )
    else:
        opening = (
            f"Je me permets de revenir vers vous au sujet du poste de {t} chez {c}."
            if fr
            else f"I wanted to follow up about the {t} position at {c}."
        )
    lines = [
        _greeting(name, language),
        "",
        opening,
        (
            "Ce poste m'intéresse toujours beaucoup, et je serais heureux(se) de vous transmettre "
            "toute information utile."
            if fr
            else "I remain very interested in the role and would be happy to share anything "
            "else that helps."
        ),
        "",
        *_signature(ctx, language, contacts=True),
    ]
    return Draft(subject, "\n".join(lines))


def _note(ctx: OutreachContext, language: Language, name: str | None) -> Draft:
    t, c, fr = ctx.job_title, ctx.company, language is Language.FR
    first = ctx.sender.first_name
    applied = ctx.submitted_at is not None
    if fr:
        core = (
            f"j'ai postulé au poste de {t} chez {c} et serais ravi(e) d'échanger."
            if applied
            else f"le poste de {t} chez {c} m'intéresse et je serais ravi(e) d'échanger."
        )
        text = f"Bonjour {name}, {core}" if name else f"Bonjour, {core}"
    else:
        core = (
            f"I applied for the {t} role at {c} and would be glad to connect."
            if applied
            else f"I am interested in the {t} role at {c} and would be glad to connect."
        )
        text = f"Hello {name}, {core}" if name else f"Hello, {core}"
    return Draft(None, f"{text} {first}" if first else text)


def _linkedin_message(ctx: OutreachContext, language: Language, name: str | None) -> Draft:
    email = _email(ctx, language, name, attach=False)
    # No subject and no contact block: LinkedIn shows who you are.
    body_lines = email.body.split("\n")
    signature_at = len(body_lines) - len(_signature(ctx, language, contacts=True))
    lines = body_lines[:signature_at] + _signature(ctx, language, contacts=False)
    return Draft(None, "\n".join(lines))


def compose(
    channel: Channel,
    language: Language,
    ctx: OutreachContext,
    *,
    recipient_name: str | None,
    attach: bool,
) -> Draft:
    name = (recipient_name or "").strip() or None
    if channel is Channel.EMAIL:
        return _email(ctx, language, name, attach)
    if channel is Channel.FOLLOW_UP:
        return _follow_up(ctx, language, name)
    if channel is Channel.LINKEDIN_NOTE:
        return _note(ctx, language, name)
    return _linkedin_message(ctx, language, name)
