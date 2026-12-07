"""Knowledge base: profile, preferences, professional facts, suggestions, edit history.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-07

Facts live in one table with per-kind JSON validated by the application (ADR-0009). Parent
links (achievement -> experience) use a composite foreign key on (id, user_id), so a row can
never point at another user's fact, even though foreign key checks bypass row-level security.
"""

import os
import re
from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = ("experience", "achievement", "education", "project", "skill", "certification", "language")
PROVENANCES = ("user_provided", "document_extracted", "ai_inferred", "user_validated")
TENANT_TABLES = ("profiles", "job_preferences", "facts", "fact_suggestions", "fact_revisions")


def _app_role() -> str:
    role = os.environ.get("CP_APP_DB_ROLE", "careerpilot_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError(f"invalid role name: {role!r}")
    return role


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    role = _app_role()
    for table in ("profiles", "job_preferences"):
        op.execute(
            f"""
            create table {table} (
                user_id uuid primary key references users(id) on delete cascade,
                data jsonb not null check (jsonb_typeof(data) = 'object'),
                updated_at timestamptz not null
            )
            """
        )

    op.execute(
        f"""
        create table facts (
            id uuid primary key,
            user_id uuid not null references users(id) on delete cascade,
            kind varchar(20) not null check (kind in ({_in(KINDS)})),
            parent_id uuid,
            data jsonb not null check (jsonb_typeof(data) = 'object'),
            provenance varchar(20) not null check (provenance in ({_in(PROVENANCES)})),
            source_document_id uuid,
            source_span jsonb,
            confidence numeric(4, 3) check (confidence between 0 and 1),
            validated_at timestamptz,
            created_at timestamptz not null,
            updated_at timestamptz not null,
            constraint uq_facts_id_user unique (id, user_id),
            constraint fk_facts_parent foreign key (parent_id, user_id)
                references facts (id, user_id) on delete cascade,
            constraint ck_facts_parent check (
                (kind = 'achievement') = (parent_id is not null)
                and (kind <> 'achievement' or data->>'experience_id' = parent_id::text)
            ),
            constraint ck_facts_validated check (
                (provenance = 'user_validated') = (validated_at is not null)
            )
        )
        """
    )
    op.execute("create index ix_facts_user_kind on facts (user_id, kind)")
    op.execute("create index ix_facts_parent on facts (parent_id) where parent_id is not null")
    op.execute(
        "create unique index uq_facts_skill_name on facts (user_id, lower(data->>'name')) "
        "where kind = 'skill'"
    )
    op.execute(
        "create unique index uq_facts_language on facts (user_id, (data->>'language')) "
        "where kind = 'language'"
    )

    op.execute(
        f"""
        create table fact_suggestions (
            id uuid primary key,
            user_id uuid not null references users(id) on delete cascade,
            kind varchar(20) not null check (kind in ({_in(KINDS)})),
            target_id uuid,
            proposed jsonb not null check (jsonb_typeof(proposed) = 'object'),
            reason varchar(500) not null,
            provenance varchar(20) not null
                check (provenance in ('document_extracted', 'ai_inferred')),
            source_document_id uuid,
            source_span jsonb,
            confidence numeric(4, 3) check (confidence between 0 and 1),
            created_by varchar(60) not null check (created_by like 'agent:%'),
            status varchar(20) not null check (status in ('pending', 'accepted', 'rejected')),
            created_at timestamptz not null,
            decided_at timestamptz,
            fact_id uuid,
            constraint fk_fact_suggestions_target foreign key (target_id, user_id)
                references facts (id, user_id) on delete cascade
        )
        """
    )
    op.execute("create index ix_fact_suggestions_user_status on fact_suggestions (user_id, status)")

    op.execute(
        """
        create table fact_revisions (
            id bigserial primary key,
            user_id uuid not null references users(id) on delete cascade,
            entity varchar(20) not null check (entity in ('fact', 'profile', 'preferences')),
            entity_id uuid not null,
            op varchar(10) not null check (op in ('create', 'update', 'validate', 'delete')),
            before jsonb,
            after jsonb,
            actor varchar(60) not null,
            reason varchar(500),
            created_at timestamptz not null
        )
        """
    )
    op.execute(
        "create index ix_fact_revisions_entity on fact_revisions (user_id, entity, entity_id, id)"
    )

    for table in TENANT_TABLES:
        op.execute(f"alter table {table} enable row level security")
        op.execute(
            f"create policy tenant_isolation on {table} "
            "using (user_id = app_current_user_id()) "
            "with check (user_id = app_current_user_id())"
        )
    op.execute(f"grant select, insert, update on profiles, job_preferences to {role}")
    op.execute(f"grant select, insert, update, delete on facts to {role}")
    op.execute(f"grant select, insert, update on fact_suggestions to {role}")
    # Edit history is append-only for the application.
    op.execute(f"grant select, insert on fact_revisions to {role}")
    op.execute(f"grant usage on sequence fact_revisions_id_seq to {role}")


def downgrade() -> None:
    for table in ("fact_revisions", "fact_suggestions", "facts", "job_preferences", "profiles"):
        op.execute(f"drop table {table}")
