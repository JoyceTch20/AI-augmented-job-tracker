"""Matching: one result per (user, posting), the user's preset, a score summary on postings.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-08
"""

import os
import re
from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("match_results", "match_settings")


def _app_role() -> str:
    role = os.environ.get("CP_APP_DB_ROLE", "careerpilot_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError(f"invalid role name: {role!r}")
    return role


def upgrade() -> None:
    role = _app_role()
    # A summary for sorting the feed; the full result lives in match_results.
    op.execute("alter table job_postings add column match_score smallint")
    op.execute("alter table job_postings add column match_confidence real")
    op.execute(
        "alter table job_postings add constraint ck_job_postings_match_score "
        "check (match_score between 0 and 100)"
    )
    op.execute(
        "create index ix_job_postings_score on job_postings (user_id, match_score desc nulls last)"
    )
    op.execute(
        """
        create table match_results (
            id uuid primary key,
            user_id uuid not null,
            posting_id uuid not null,
            score smallint check (score between 0 and 100),
            confidence real not null check (confidence between 0 and 1),
            preset varchar(30) not null,
            result jsonb not null,
            profile_hash char(64) not null,
            posting_hash char(64) not null,
            created_at timestamptz not null,
            updated_at timestamptz not null,
            constraint fk_match_results_posting foreign key (posting_id, user_id)
                references job_postings (id, user_id) on delete cascade,
            constraint uq_match_results_posting unique (user_id, posting_id)
        )
        """
    )
    op.execute(
        """
        create table match_settings (
            user_id uuid primary key references users(id) on delete cascade,
            preset varchar(30) not null,
            updated_at timestamptz not null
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
    op.execute(f"grant select, insert, update on match_results, match_settings to {role}")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"drop table {table}")
    op.execute("drop index ix_job_postings_score")
    op.execute("alter table job_postings drop constraint ck_job_postings_match_score")
    op.execute("alter table job_postings drop column match_confidence")
    op.execute("alter table job_postings drop column match_score")
