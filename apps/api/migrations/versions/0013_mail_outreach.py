"""Gmail connections (encrypted tokens) and outreach messages.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-08
"""

import os
import re
from collections.abc import Sequence

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("mail_connections", "outreach_messages")


def _app_role() -> str:
    role = os.environ.get("CP_APP_DB_ROLE", "careerpilot_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError(f"invalid role name: {role!r}")
    return role


def upgrade() -> None:
    role = _app_role()
    op.execute(
        """
        create table mail_connections (
            id uuid primary key,
            user_id uuid not null references users(id) on delete cascade,
            provider varchar(20) not null check (provider in ('gmail')),
            status varchar(20) not null check (status in ('connected', 'expired')),
            account_email varchar(320) not null,
            scopes text[] not null,
            token_ciphertext bytea not null,
            wrapped_key bytea not null,
            token_key_id varchar(40) not null,
            access_expires_at timestamptz,
            connected_at timestamptz not null,
            updated_at timestamptz not null,
            last_used_at timestamptz,
            last_error varchar(100),
            constraint uq_mail_connections_provider unique (user_id, provider)
        )
        """
    )
    op.execute(
        """
        create table outreach_messages (
            id uuid primary key,
            user_id uuid not null references users(id) on delete cascade,
            application_id uuid not null,
            channel varchar(20) not null check (channel in (
                'email', 'follow_up', 'linkedin_note', 'linkedin_message')),
            language varchar(2) not null check (language in ('en', 'fr')),
            recipient_email varchar(320),
            recipient_name varchar(200),
            recipient_source varchar(10) check (recipient_source in ('posting', 'user')),
            linkedin_url varchar(300),
            subject varchar(300),
            body text not null check (char_length(body) <= 20000),
            attach_documents boolean not null default false,
            status varchar(20) not null check (status in (
                'draft', 'awaiting_approval', 'sending', 'gmail_draft', 'sent',
                'sent_manually', 'failed')),
            approval_id uuid,
            external_id varchar(200),
            sent_at timestamptz,
            copied_at timestamptz,
            last_error varchar(100),
            created_at timestamptz not null,
            updated_at timestamptz not null,
            constraint fk_outreach_application foreign key (application_id, user_id)
                references applications (id, user_id) on delete cascade,
            constraint ck_outreach_recipient_source check (
                (recipient_email is null) = (recipient_source is null)
            ),
            constraint ck_outreach_sent check (
                (status in ('sent', 'sent_manually')) = (sent_at is not null)
            )
        )
        """
    )
    op.execute(
        "create index ix_outreach_messages_app on outreach_messages "
        "(user_id, application_id, created_at)"
    )
    op.execute("create index ix_outreach_messages_sent on outreach_messages (user_id, sent_at)")
    for table in TABLES:
        op.execute(f"alter table {table} enable row level security")
        op.execute(
            f"create policy tenant_isolation on {table} "
            "using (user_id = app_current_user_id()) "
            "with check (user_id = app_current_user_id())"
        )
    op.execute(f"grant select, insert, update, delete on mail_connections to {role}")
    op.execute(f"grant select, insert, update, delete on outreach_messages to {role}")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"drop table {table}")
