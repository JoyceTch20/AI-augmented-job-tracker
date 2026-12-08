"""Application drafts: a CV and a letter per job, versioned, with their checks and PDFs.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-08
"""

import os
import re
from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("application_drafts", "draft_versions")


def _app_role() -> str:
    role = os.environ.get("CP_APP_DB_ROLE", "careerpilot_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError(f"invalid role name: {role!r}")
    return role


def upgrade() -> None:
    role = _app_role()
    op.execute(
        """
        create table application_drafts (
            id uuid primary key,
            user_id uuid not null references users(id) on delete cascade,
            posting_id uuid not null,
            language varchar(2) not null check (language in ('en', 'fr')),
            template varchar(20) not null,
            max_pages smallint not null check (max_pages between 1 and 2),
            status varchar(20) not null
                check (status in ('building', 'review', 'approved', 'failed', 'discarded')),
            run_id uuid,
            error varchar(100),
            approved_cv_version_id uuid,
            approved_letter_version_id uuid,
            approved_at timestamptz,
            created_at timestamptz not null,
            updated_at timestamptz not null,
            constraint uq_application_drafts_id_user unique (id, user_id),
            constraint fk_application_drafts_posting foreign key (posting_id, user_id)
                references job_postings (id, user_id) on delete cascade,
            constraint ck_application_drafts_approved check (
                status <> 'approved'
                or (approved_cv_version_id is not null and approved_letter_version_id is not null)
            )
        )
        """
    )
    # One live draft per job; discarded ones are kept as history.
    op.execute(
        "create unique index uq_application_drafts_active on application_drafts "
        "(user_id, posting_id) where status <> 'discarded'"
    )
    op.execute(
        """
        create table draft_versions (
            id uuid primary key,
            user_id uuid not null,
            draft_id uuid not null,
            kind varchar(10) not null check (kind in ('cv', 'letter')),
            number integer not null check (number >= 1),
            edited boolean not null,
            content jsonb not null,
            content_sha256 char(64) not null,
            validation jsonb not null,
            render_status varchar(10) not null
                check (render_status in ('pending', 'ready', 'failed')),
            pdf_key varchar(200),
            pdf_sha256 char(64),
            pdf_pages smallint,
            pdf_checks jsonb not null default '[]',
            render_error varchar(100),
            created_at timestamptz not null,
            rendered_at timestamptz,
            constraint fk_draft_versions_draft foreign key (draft_id, user_id)
                references application_drafts (id, user_id) on delete cascade,
            constraint uq_draft_versions_number unique (draft_id, kind, number)
        )
        """
    )
    for table in TABLES:
        op.execute(f"alter table {table} enable row level security")
        op.execute(
            f"create policy tenant_isolation on {table} "
            "using (user_id = app_current_user_id()) "
            "with check (user_id = app_current_user_id())"
        )
    # No delete for the app role: drafts are discarded, versions are history.
    op.execute(f"grant select, insert, update on application_drafts, draft_versions to {role}")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"drop table {table}")
