"""Application tracking: applications, their status history, interviews and notes.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-08
"""

import os
import re
from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("applications", "application_events", "interviews", "application_notes")
STATUSES = (
    "qualified",
    "documents_generated",
    "awaiting_user_validation",
    "ready_to_apply",
    "manual_action_required",
    "submitted",
    "interview",
    "offer_received",
    "rejected",
    "closed",
)
_IN_STATUSES = "(" + ", ".join(f"'{s}'" for s in STATUSES) + ")"


def _app_role() -> str:
    role = os.environ.get("CP_APP_DB_ROLE", "careerpilot_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError(f"invalid role name: {role!r}")
    return role


def upgrade() -> None:
    role = _app_role()
    op.execute(
        f"""
        create table applications (
            id uuid primary key,
            user_id uuid not null references users(id) on delete cascade,
            posting_id uuid not null,
            status varchar(30) not null check (status in {_IN_STATUSES}),
            close_reason varchar(20) check (close_reason in (
                'accepted_offer', 'declined_offer', 'withdrew', 'no_response',
                'not_applying', 'other')),
            submitted_at timestamptz,
            documents_used varchar(20) check (documents_used in ('approved_draft', 'own')),
            submitted_draft_id uuid,
            evidence_document_id uuid,
            submission_note varchar(1000),
            created_at timestamptz not null,
            updated_at timestamptz not null,
            status_changed_at timestamptz not null,
            constraint uq_applications_id_user unique (id, user_id),
            constraint uq_applications_posting unique (user_id, posting_id),
            constraint fk_applications_posting foreign key (posting_id, user_id)
                references job_postings (id, user_id) on delete cascade,
            constraint fk_applications_draft foreign key (submitted_draft_id, user_id)
                references application_drafts (id, user_id),
            constraint ck_applications_close_reason check (
                (status = 'closed') = (close_reason is not null)
            )
        )
        """
    )
    op.execute("create index ix_applications_user_status on applications (user_id, status)")
    op.execute(
        f"""
        create table application_events (
            id uuid primary key,
            user_id uuid not null,
            application_id uuid not null,
            from_status varchar(30) check (from_status in {_IN_STATUSES}),
            to_status varchar(30) not null check (to_status in {_IN_STATUSES}),
            actor varchar(30) not null check (actor in ('user', 'agent:builder')),
            forced boolean not null default false,
            reason varchar(500),
            created_at timestamptz not null,
            constraint fk_application_events_app foreign key (application_id, user_id)
                references applications (id, user_id) on delete cascade,
            constraint ck_application_events_forced check (not forced or reason is not null)
        )
        """
    )
    op.execute(
        "create index ix_application_events_app on application_events "
        "(user_id, application_id, created_at)"
    )
    op.execute(
        """
        create table interviews (
            id uuid primary key,
            user_id uuid not null,
            application_id uuid not null,
            scheduled_at timestamptz not null,
            duration_minutes smallint check (duration_minutes between 5 and 600),
            kind varchar(20) not null
                check (kind in ('phone', 'video', 'onsite', 'technical', 'hr', 'other')),
            location varchar(300),
            interviewers jsonb not null default '[]',
            notes varchar(5000),
            outcome varchar(20) not null
                check (outcome in ('pending', 'passed', 'failed', 'cancelled')),
            created_at timestamptz not null,
            updated_at timestamptz not null,
            constraint fk_interviews_app foreign key (application_id, user_id)
                references applications (id, user_id) on delete cascade
        )
        """
    )
    op.execute("create index ix_interviews_user_when on interviews (user_id, scheduled_at)")
    op.execute(
        """
        create table application_notes (
            id uuid primary key,
            user_id uuid not null,
            application_id uuid not null,
            body varchar(5000) not null check (length(btrim(body)) > 0),
            created_at timestamptz not null,
            updated_at timestamptz not null,
            constraint fk_application_notes_app foreign key (application_id, user_id)
                references applications (id, user_id) on delete cascade
        )
        """
    )
    op.execute(
        "create index ix_application_notes_app on application_notes "
        "(user_id, application_id, created_at)"
    )
    for table in TABLES:
        op.execute(f"alter table {table} enable row level security")
        op.execute(
            f"create policy tenant_isolation on {table} "
            "using (user_id = app_current_user_id()) "
            "with check (user_id = app_current_user_id())"
        )
    # Applications are closed, not deleted. History is append-only.
    op.execute(f"grant select, insert, update on applications to {role}")
    op.execute(f"grant select, insert on application_events to {role}")
    op.execute(f"grant select, insert, update, delete on interviews, application_notes to {role}")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"drop table {table}")
