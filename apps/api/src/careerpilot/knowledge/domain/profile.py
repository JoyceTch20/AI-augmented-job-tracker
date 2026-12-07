"""The user's profile and job search preferences: one validated document each per user."""

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from careerpilot.knowledge.domain.facts import Long, Short, WebUrl

Country = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]  # ISO 3166-1 alpha-2
Phone = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9 ().-]{6,30}$")]
Item = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
LinkedInUrl = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        max_length=300,
        pattern=r"^https://([a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9_%-]+/?$",
    ),
]


class ProfileFields(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    first_name: Short | None = None
    last_name: Short | None = None
    headline: Short | None = None
    summary: Long | None = None
    email_public: EmailStr | None = None  # the address to put on CVs (may differ from login)
    phone: Phone | None = None
    linkedin_url: LinkedInUrl | None = None
    website_url: WebUrl | None = None
    city: Short | None = None
    country: Country | None = None
    willing_to_relocate: bool | None = None
    relocation_regions: Annotated[list[Item], Field(max_length=20)] = []
    work_authorized_countries: Annotated[list[Country], Field(max_length=30)] = []


class ContractType(StrEnum):
    CDI = "cdi"  # permanent
    CDD = "cdd"  # fixed term
    FREELANCE = "freelance"
    INTERNSHIP = "internship"
    APPRENTICESHIP = "apprenticeship"
    INTERIM = "interim"


class RemotePolicy(StrEnum):
    ONSITE = "onsite"
    HYBRID = "hybrid"
    REMOTE = "remote"
    ANY = "any"


class Seniority(StrEnum):
    INTERN = "intern"
    JUNIOR = "junior"
    MID = "mid"
    SENIOR = "senior"
    LEAD = "lead"
    EXECUTIVE = "executive"


class SalaryPeriod(StrEnum):
    YEAR = "year"
    MONTH = "month"
    DAY = "day"
    HOUR = "hour"


class LocationPreference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    label: Item  # "Paris", "Île-de-France", "Lyon"
    radius_km: Annotated[int, Field(ge=0, le=500)] | None = None


class PreferenceFields(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    objectives: Long | None = None
    target_titles: Annotated[list[Item], Field(max_length=20)] = []
    industries: Annotated[list[Item], Field(max_length=20)] = []
    seniority: Annotated[list[Seniority], Field(max_length=6)] = []
    contract_types: Annotated[list[ContractType], Field(max_length=6)] = []
    remote_policy: RemotePolicy | None = None
    locations: Annotated[list[LocationPreference], Field(max_length=20)] = []
    salary_min: Annotated[int, Field(ge=0, le=10_000_000)] | None = None
    salary_currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] = "EUR"
    salary_period: SalaryPeriod = SalaryPeriod.YEAR
    preferred_companies: Annotated[list[Item], Field(max_length=50)] = []
    excluded_companies: Annotated[list[Item], Field(max_length=200)] = []
