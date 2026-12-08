"""Jobs: followed ATS boards, postings (per user), sightings, discovery runs.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-08
"""

import os
import re
from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("job_boards", "job_postings", "job_sightings", "discovery_runs")


def _app_role() -> str:
    role = os.environ.get("CP_APP_DB_ROLE", "careerpilot_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError(f"invalid role name: {role!r}")
    return role


def upgrade() -> None:
    role = _app_role()
    op.execute(
        """
        create table job_boards (
            id uuid primary key,
            user_id uuid not null references users(id) on delete cascade,
            kind varchar(20) not null check (kind in ('greenhouse', 'lever', 'ashby')),
            token varchar(100) not null,
            name varchar(200) not null,
            enabled boolean not null default true,
            created_at timestamptz not null,
            last_run_at timestamptz,
            last_error varchar(60),
            last_count integer
        )
        """
    )
    op.execute(
        "create unique index uq_job_boards_user_kind_token on job_boards "
        "(user_id, kind, lower(token))"
    )
    # Postings are per user (ADR-0012): row-level security covers them like every other table.
    op.execute(
        """
        create table job_postings (
            id uuid primary key,
            user_id uuid not null references users(id) on delete cascade,
            title varchar(300) not null,
            company varchar(200) not null,
            company_norm varchar(200) not null,
            description text not null,
            fingerprint char(64) not null,
            simhash bigint not null,
            location varchar(300),
            remote varchar(10) not null
                check (remote in ('onsite', 'hybrid', 'remote', 'unknown')),
            employment_type varchar(100),
            apply_url varchar(2000),
            posted_at timestamptz,
            status varchar(10) not null check (status in ('open', 'closed')),
            decision varchar(15) not null check (decision in ('new', 'shortlisted', 'dismissed')),
            starred boolean not null default false,
            discovered_via varchar(20) not null,
            first_seen_at timestamptz not null,
            last_seen_at timestamptz not null,
            constraint uq_job_postings_id_user unique (id, user_id),
            constraint uq_job_postings_fingerprint unique (user_id, fingerprint)
        )
        """
    )
    op.execute("create index ix_job_postings_company on job_postings (user_id, company_norm)")
    op.execute("create index ix_job_postings_seen on job_postings (user_id, last_seen_at desc)")
    op.execute(
        """
        create table job_sightings (
            id uuid primary key,
            user_id uuid not null,
            posting_id uuid not null,
            source varchar(20) not null
                check (source in ('greenhouse', 'lever', 'ashby', 'url', 'paste')),
            external_id varchar(500) not null,
            source_url varchar(2000),
            source_ref varchar(200),
            collected_at timestamptz not null,
            last_seen_at timestamptz not null,
            constraint fk_job_sightings_posting foreign key (posting_id, user_id)
                references job_postings (id, user_id) on delete cascade,
            constraint uq_job_sightings_source unique (user_id, source, external_id)
        )
        """
    )
    op.execute("create index ix_job_sightings_posting on job_sightings (posting_id)")
    op.execute(
        """
        create table discovery_runs (
            id uuid primary key,
            user_id uuid not null references users(id) on delete cascade,
            trigger varchar(10) not null check (trigger in ('manual', 'scheduled')),
            status varchar(10) not null check (status in ('running', 'done', 'failed')),
            boards integer not null default 0,
            fetched integer not null default 0,
            new integer not null default 0,
            updated integer not null default 0,
            filtered_out integer not null default 0,
            closed integer not null default 0,
            errors jsonb not null default '[]'::jsonb,
            created_at timestamptz not null,
            finished_at timestamptz
        )
        """
    )
    op.execute("create index ix_discovery_runs_user on discovery_runs (user_id, created_at desc)")
    for table in TABLES:
        op.execute(f"alter table {table} enable row level security")
        op.execute(
            f"create policy tenant_isolation on {table} "
            "using (user_id = app_current_user_id()) "
            "with check (user_id = app_current_user_id())"
        )
    op.execute(f"grant select, insert, update, delete on job_boards to {role}")
    op.execute(
        f"grant select, insert, update on job_postings, job_sightings, discovery_runs to {role}"
    )

    # The daily scheduler runs without a tenant. This function tells it whose discovery is due,
    # and nothing else: user ids only, no board or posting data.
    op.execute(
        """
        create function due_discovery_users(p_older_than timestamptz, p_limit integer)
        returns setof uuid
        language sql stable security definer set search_path = public, pg_temp as
        $$
          select distinct b.user_id from job_boards b
          where b.enabled
            and not exists (
              select 1 from discovery_runs r
              where r.user_id = b.user_id and r.created_at > p_older_than
            )
          limit least(p_limit, 1000)
        $$
        """
    )
    op.execute("revoke all on function due_discovery_users(timestamptz, integer) from public")
    op.execute(f"grant execute on function due_discovery_users(timestamptz, integer) to {role}")


def downgrade() -> None:
    op.execute("drop function due_discovery_users(timestamptz, integer)")
    for table in reversed(TABLES):
        op.execute(f"drop table {table}")
