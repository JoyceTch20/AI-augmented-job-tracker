"""Auth hardening: rate-limit counters, session metadata and re-authentication time.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-07
"""

import os
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _app_role() -> str:
    role = os.environ.get("CP_APP_DB_ROLE", "careerpilot_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError(f"invalid role name: {role!r}")
    return role


def upgrade() -> None:
    # Keys are SHA-256 hashes (of e.g. "login_fail|<email>"), so no personal data and no RLS.
    op.create_table(
        "rate_limit_counters",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("window_start", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("count", sa.Integer, nullable=False),
    )
    op.add_column("sessions", sa.Column("reauth_at", sa.DateTime(timezone=True)))
    op.add_column("sessions", sa.Column("user_agent", sa.String(200)))
    op.execute(f"grant select, insert, update, delete on rate_limit_counters to {_app_role()}")


def downgrade() -> None:
    op.drop_column("sessions", "user_agent")
    op.drop_column("sessions", "reauth_at")
    op.drop_table("rate_limit_counters")
