"""Documents and their versions; facts and suggestions may cite a source document.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-07
"""

import os
import re
from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _app_role() -> str:
    role = os.environ.get("CP_APP_DB_ROLE", "careerpilot_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError(f"invalid role name: {role!r}")
    return role


def upgrade() -> None:
    role = _app_role()
    op.execute(
        """
        create table documents (
            id uuid primary key,
            user_id uuid not null references users(id) on delete cascade,
            kind varchar(20) not null check (kind in ('cv', 'certificate', 'evidence', 'other')),
            title varchar(200) not null,
            current_version_id uuid,
            created_at timestamptz not null,
            updated_at timestamptz not null,
            constraint uq_documents_id_user unique (id, user_id)
        )
        """
    )
    op.execute("create index ix_documents_user on documents (user_id, updated_at desc)")
    op.execute(
        """
        create table document_versions (
            id uuid primary key,
            document_id uuid not null,
            user_id uuid not null references users(id) on delete cascade,
            version_no integer not null check (version_no > 0),
            storage_key varchar(300) not null unique,
            filename varchar(200) not null,
            media_type varchar(100) not null,
            size_bytes bigint not null check (size_bytes > 0),
            sha256 char(64) not null,
            scan_status varchar(20) not null
                check (scan_status in ('pending', 'clean', 'infected', 'failed')),
            scan_engine varchar(40),
            scan_signature varchar(200),
            scanned_at timestamptz,
            text_status varchar(20) not null
                check (text_status in ('not_applicable', 'pending', 'done', 'failed')),
            text_key varchar(300),
            text_chars integer,
            text_error varchar(40),
            created_by varchar(60) not null,
            created_at timestamptz not null,
            constraint uq_document_versions_no unique (document_id, version_no),
            constraint fk_document_versions_document foreign key (document_id, user_id)
                references documents (id, user_id) on delete cascade,
            -- Text is only ever extracted from a file that was scanned clean.
            constraint ck_document_versions_text_after_scan check (
                text_status not in ('done', 'failed') or scan_status = 'clean'
            )
        )
        """
    )
    op.execute("create index ix_document_versions_user on document_versions (user_id)")

    # Facts and suggestions may cite their source; the user id is part of the key, so a row can
    # never cite another user's document. Deleting a document keeps the facts the user accepted
    # (their source becomes unknown) and drops pending suggestions made from it.
    op.execute(
        "alter table facts add constraint fk_facts_source_document "
        "foreign key (source_document_id, user_id) references documents (id, user_id) "
        "on delete set null (source_document_id)"
    )
    op.execute(
        "alter table fact_suggestions add constraint fk_fact_suggestions_source_document "
        "foreign key (source_document_id, user_id) references documents (id, user_id) "
        "on delete cascade"
    )

    for table in ("documents", "document_versions"):
        op.execute(f"alter table {table} enable row level security")
        op.execute(
            f"create policy tenant_isolation on {table} "
            "using (user_id = app_current_user_id()) "
            "with check (user_id = app_current_user_id())"
        )
    op.execute(f"grant select, insert, update, delete on documents, document_versions to {role}")


def downgrade() -> None:
    op.execute("alter table fact_suggestions drop constraint fk_fact_suggestions_source_document")
    op.execute("alter table facts drop constraint fk_facts_source_document")
    op.execute("drop table document_versions")
    op.execute("drop table documents")
