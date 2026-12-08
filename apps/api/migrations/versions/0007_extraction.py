"""AI extraction: consent, LLM call log (budget), extraction runs, nested suggestions.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-07
"""

import os
import re
from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _app_role() -> str:
    role = os.environ.get("CP_APP_DB_ROLE", "careerpilot_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError(f"invalid role name: {role!r}")
    return role


def upgrade() -> None:
    role = _app_role()

    # Explicit consent before any document text is sent to the AI provider. Withdrawing it
    # deletes the row (and is audited); extraction checks it every time.
    op.execute(
        """
        create table ai_consents (
            user_id uuid primary key references users(id) on delete cascade,
            granted_at timestamptz not null,
            notice_version varchar(20) not null
        )
        """
    )

    # Every model call, for the per-user budget and for audit. Never the prompt or the output.
    op.execute(
        """
        create table llm_calls (
            id uuid primary key,
            user_id uuid not null references users(id) on delete cascade,
            purpose varchar(40) not null,
            model varchar(60) not null,
            request_id varchar(100),
            input_tokens integer not null default 0 check (input_tokens >= 0),
            output_tokens integer not null default 0 check (output_tokens >= 0),
            cache_read_tokens integer not null default 0 check (cache_read_tokens >= 0),
            cache_write_tokens integer not null default 0 check (cache_write_tokens >= 0),
            cost_microusd bigint not null default 0 check (cost_microusd >= 0),
            outcome varchar(30) not null,
            created_at timestamptz not null
        )
        """
    )
    op.execute("create index ix_llm_calls_user_created on llm_calls (user_id, created_at)")

    op.execute(
        """
        create table extraction_runs (
            id uuid primary key,
            user_id uuid not null references users(id) on delete cascade,
            document_id uuid not null,
            version_id uuid not null,
            status varchar(20) not null
                check (status in ('queued', 'running', 'done', 'failed')),
            proposed_count integer not null default 0,
            dropped_count integer not null default 0,
            error varchar(40),
            llm_call_id uuid references llm_calls(id) on delete set null,
            created_at timestamptz not null,
            finished_at timestamptz,
            constraint fk_extraction_runs_document foreign key (document_id, user_id)
                references documents (id, user_id) on delete cascade,
            constraint ck_extraction_runs_finished check (
                (status in ('done', 'failed')) = (finished_at is not null)
            )
        )
        """
    )
    # At most one run in flight per document version.
    op.execute(
        "create unique index uq_extraction_runs_active on extraction_runs (version_id) "
        "where status in ('queued', 'running')"
    )
    op.execute("create index ix_extraction_runs_document on extraction_runs (document_id)")

    # Achievements found under a new experience are proposed under that experience's suggestion.
    op.execute(
        "alter table fact_suggestions add constraint uq_fact_suggestions_id_user "
        "unique (id, user_id)"
    )
    op.execute("alter table fact_suggestions add column parent_suggestion_id uuid")
    op.execute(
        "alter table fact_suggestions add constraint fk_fact_suggestions_parent "
        "foreign key (parent_suggestion_id, user_id) "
        "references fact_suggestions (id, user_id) on delete cascade"
    )

    for table in ("ai_consents", "llm_calls", "extraction_runs"):
        op.execute(f"alter table {table} enable row level security")
        op.execute(
            f"create policy tenant_isolation on {table} "
            "using (user_id = app_current_user_id()) "
            "with check (user_id = app_current_user_id())"
        )
    op.execute(f"grant select, insert, delete on ai_consents to {role}")
    op.execute(f"grant select, insert on llm_calls to {role}")  # append-only: it is the bill
    op.execute(f"grant select, insert, update on extraction_runs to {role}")


def downgrade() -> None:
    op.execute("alter table fact_suggestions drop constraint fk_fact_suggestions_parent")
    op.execute("alter table fact_suggestions drop column parent_suggestion_id")
    op.execute("alter table fact_suggestions drop constraint uq_fact_suggestions_id_user")
    op.execute("drop table extraction_runs")
    op.execute("drop table llm_calls")
    op.execute("drop table ai_consents")
