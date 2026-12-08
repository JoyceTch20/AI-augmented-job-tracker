"""What you need to apply: how, with which documents, and answers to common form fields.

Everything here is deterministic. Answers come only from the profile and preferences; a missing
value is reported as missing, never filled in.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from careerpilot.tracking.domain.applications import ApplyMethod

_ATS_HOSTS: dict[ApplyMethod, tuple[str, ...]] = {
    ApplyMethod.GREENHOUSE: ("greenhouse.io",),
    ApplyMethod.LEVER: ("lever.co",),
    ApplyMethod.ASHBY: ("ashbyhq.com",),
}


@dataclass(frozen=True, slots=True)
class MethodGuess:
    method: ApplyMethod
    url: str | None
    reason: str


def _host_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def detect_method(apply_url: str | None, sources: Sequence[str]) -> MethodGuess:
    """From the apply link first (it is where you will go), then from where the job was found.

    Only http(s) and mailto links are ever returned: anything else is dropped."""
    url: str | None = None
    if apply_url:
        candidate = apply_url.strip()
        parts = urlsplit(candidate)
        host = (parts.hostname or "").lower()
        if parts.scheme == "mailto" and parts.path:
            return MethodGuess(ApplyMethod.EMAIL, candidate, "The apply link is an email address.")
        if parts.scheme in ("http", "https") and host:
            url = candidate
            for method, domains in _ATS_HOSTS.items():
                if any(_host_matches(host, d) for d in domains):
                    return MethodGuess(
                        method, url, f"The apply link is on {method.value.title()} ({host})."
                    )
            return MethodGuess(
                ApplyMethod.EXTERNAL_FORM, url, f"The apply link is a page on {host}."
            )
    for method in _ATS_HOSTS:
        if method.value in sources:
            return MethodGuess(method, url, f"The job was found on a {method.value.title()} board.")
    return MethodGuess(
        ApplyMethod.UNKNOWN,
        url,
        "The job has no usable apply link. Check the posting for how to apply.",
    )


INSTRUCTIONS: dict[ApplyMethod, list[str]] = {
    ApplyMethod.GREENHOUSE: [
        "Open the apply link. Greenhouse forms ask for your CV and often a cover letter.",
        "Upload the PDFs from this package, then copy the answers below into the form.",
        "Answer any extra questions yourself. CareerPilot has not seen them.",
        "Submit on the employer's site, then come back and mark the application as submitted.",
    ],
    ApplyMethod.LEVER: [
        "Open the apply link. Lever forms ask for your CV, links and an optional note.",
        "Upload the CV, paste the letter into the note if there is no letter field.",
        "Answer any extra questions yourself. CareerPilot has not seen them.",
        "Submit on the employer's site, then mark the application as submitted.",
    ],
    ApplyMethod.ASHBY: [
        "Open the apply link. Ashby forms ask for your CV and sometimes a letter.",
        "Upload the PDFs from this package and copy the answers below.",
        "Answer any extra questions yourself. CareerPilot has not seen them.",
        "Submit on the employer's site, then mark the application as submitted.",
    ],
    ApplyMethod.EMAIL: [
        "Write the email from your own mailbox. CareerPilot does not send email in this version.",
        "Attach the CV and letter PDFs from this package.",
        "Send it yourself, then mark the application as submitted.",
    ],
    ApplyMethod.EXTERNAL_FORM: [
        "Open the apply link. It is the employer's own site, so the form may ask for an account.",
        "Upload the PDFs from this package and copy the answers below where they fit.",
        "Submit on the employer's site, then mark the application as submitted.",
    ],
    ApplyMethod.UNKNOWN: [
        "Read the posting to find how to apply (a link, an email address, or a recruiter).",
        "Use the PDFs and answers from this package.",
        "Once you have applied, mark the application as submitted.",
    ],
}


@dataclass(frozen=True, slots=True)
class Answer:
    key: str
    label: str
    value: str | None  # None: not set in your profile
    source: str  # where the value comes from, e.g. "profile.phone"


_SALARY_PERIODS = {"year": "per year", "month": "per month", "day": "per day", "hour": "per hour"}


def _join(values: Sequence[str]) -> str | None:
    return ", ".join(values) if values else None


def _yes_no(value: Any) -> str | None:
    return None if value is None else ("Yes" if value else "No")


def prepared_answers(
    profile: dict[str, Any], preferences: dict[str, Any], languages: Sequence[str]
) -> list[Answer]:
    """Common application form fields, filled only from what you entered."""
    p, q = profile, preferences
    name = " ".join(x for x in (p.get("first_name"), p.get("last_name")) if x) or None
    location = ", ".join(x for x in (p.get("city"), p.get("country")) if x) or None
    salary = None
    if q.get("salary_min") is not None:
        period = _SALARY_PERIODS.get(str(q.get("salary_period") or "year"), "")
        salary = f"{q['salary_min']:,} {q.get('salary_currency') or 'EUR'} {period}".strip()
    return [
        Answer("full_name", "Full name", name, "profile.first_name, profile.last_name"),
        Answer("email", "Email", p.get("email_public"), "profile.email_public"),
        Answer("phone", "Phone", p.get("phone"), "profile.phone"),
        Answer("location", "Current location", location, "profile.city, profile.country"),
        Answer("linkedin", "LinkedIn profile", p.get("linkedin_url"), "profile.linkedin_url"),
        Answer("website", "Website or portfolio", p.get("website_url"), "profile.website_url"),
        Answer(
            "work_authorization",
            "Countries where you can work",
            _join(p.get("work_authorized_countries") or []),
            "profile.work_authorized_countries",
        ),
        Answer(
            "relocation",
            "Willing to relocate",
            _yes_no(p.get("willing_to_relocate")),
            "profile.willing_to_relocate",
        ),
        Answer(
            "salary",
            "Minimum salary (from your preferences)",
            salary,
            "preferences.salary_min",
        ),
        Answer("languages", "Languages", _join(languages), "background.languages"),
    ]


@dataclass(frozen=True, slots=True)
class CheckItem:
    key: str
    label: str
    done: bool


def checklist(
    *, documents_approved: bool, answers: Sequence[Answer], has_apply_link: bool, submitted: bool
) -> list[CheckItem]:
    missing = [a.label.lower() for a in answers if a.value is None and a.key in _CORE]
    return [
        CheckItem("documents", "CV and letter approved", documents_approved),
        CheckItem(
            "profile",
            "Contact details complete" + (f" (missing: {', '.join(missing)})" if missing else ""),
            not missing,
        ),
        CheckItem("apply_link", "Apply link or method known", has_apply_link),
        CheckItem("submitted", "Applied and marked as submitted", submitted),
    ]


_CORE = frozenset({"full_name", "email", "phone"})
