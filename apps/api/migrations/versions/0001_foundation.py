"""Foundation: users, sessions, permission policies, approvals, append-only audit log, RLS.

Revision ID: 0001
Revises:
Create Date: 2026-12-07
"""

import os
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = ("permission_policies", "approval_requests")
AUDIT_ARGS = "uuid, text, text, text, text, text, uuid, text, jsonb"


def _app_role() -> str:
    role = os.environ.get("CP_APP_DB_ROLE", "careerpilot_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError(f"invalid role name: {role!r}")
    return role


def _ts(name: str, nullable: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    role = _app_role()

    op.create_table(
        "users",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255)),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("locale", sa.String(10), nullable=False, server_default="fr"),
        sa.Column("role", sa.String(20), nullable=False, server_default="user"),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        _ts("email_verified_at", True),
        _ts("created_at"),
        _ts("updated_at"),
        _ts("deleted_at", True),
        sa.CheckConstraint("role in ('user','admin')", name="role"),
        sa.CheckConstraint("email = lower(email)", name="email_lowercase"),
    )
    op.create_table(
        "sessions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("csrf_hash", sa.String(64), nullable=False),
        _ts("created_at"),
        _ts("last_seen_at"),
        _ts("idle_expires_at"),
        _ts("absolute_expires_at"),
        _ts("revoked_at", True),
    )
    op.create_table(
        "permission_policies",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("constraints", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("user_id", "action"),
        sa.CheckConstraint("mode in ('deny','ask_each_time','allow')", name="mode"),
    )
    op.create_table(
        "approval_requests",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("run_id", UUID(as_uuid=True)),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("preview", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(20), nullable=False),
        _ts("created_at"),
        _ts("expires_at"),
        _ts("decided_at", True),
        _ts("executed_at", True),
        sa.Column("decision_note", sa.Text),
        sa.Column("result", JSONB),
        sa.CheckConstraint(
            "status in ('pending','approved','rejected','executing','executed','failed')",
            name="status",
        ),
    )
    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        _ts("created_at"),
        sa.Column(
            "user_id", UUID(as_uuid=True), index=True
        ),  # no FK: survives (pseudonymised) user deletion
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("target_type", sa.String(100)),
        sa.Column("target_id", sa.String(200)),
        sa.Column("outcome", sa.String(40), nullable=False),
        sa.Column("approval_request_id", UUID(as_uuid=True)),
        sa.Column("request_id", sa.String(64)),
        sa.Column("data", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("prev_hash", sa.String(64), nullable=False),
        sa.Column("hash", sa.String(64), nullable=False),
    )

    # ---- Row-level security ---------------------------------------------------------------
    op.execute(
        """
        create function app_current_user_id() returns uuid
        language sql stable as
        $$ select nullif(current_setting('app.user_id', true), '')::uuid $$
        """
    )
    for table in TENANT_TABLES:
        op.execute(f"alter table {table} enable row level security")
        op.execute(
            f"create policy tenant_isolation on {table} "
            "using (user_id = app_current_user_id()) "
            "with check (user_id = app_current_user_id())"
        )
    op.execute("alter table audit_log enable row level security")
    op.execute(
        "create policy tenant_read on audit_log for select using (user_id = app_current_user_id())"
    )

    # ---- Append-only, hash-chained audit log ----------------------------------------------
    op.execute(
        """
        create function audit_row_hash(
            p_prev text, p_created_at timestamptz, p_user_id uuid, p_actor text, p_action text,
            p_target_type text, p_target_id text, p_outcome text, p_approval_request_id uuid,
            p_request_id text, p_data jsonb
        ) returns text language sql stable as
        $$
          select encode(sha256(convert_to(concat_ws('|',
            p_prev,
            to_char(p_created_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
            coalesce(p_user_id::text, ''), p_actor, p_action,
            coalesce(p_target_type, ''), coalesce(p_target_id, ''), p_outcome,
            coalesce(p_approval_request_id::text, ''), coalesce(p_request_id, ''),
            p_data::text), 'UTF8')), 'hex')
        $$
        """
    )
    op.execute(
        f"""
        create function append_audit({AUDIT_ARGS}) returns bigint
        language plpgsql security definer set search_path = public, pg_temp as
        $$
        declare
          p_user_id alias for $1; p_actor alias for $2; p_action alias for $3;
          p_target_type alias for $4; p_target_id alias for $5; p_outcome alias for $6;
          p_approval_request_id alias for $7; p_request_id alias for $8; p_data alias for $9;
          v_prev text; v_now timestamptz := clock_timestamp(); v_id bigint;
          v_data jsonb := coalesce(p_data, '{{}}'::jsonb);
        begin
          -- A tenant can only write audit rows about itself (or anonymous rows, e.g. failed login).
          if p_user_id is not null and p_user_id is distinct from app_current_user_id() then
            raise exception 'audit user_id does not match tenant context' using errcode = '42501';
          end if;
          -- Serialise appends so the chain is linear.
          perform pg_advisory_xact_lock(hashtext('careerpilot.audit_log'));
          select hash into v_prev from audit_log order by id desc limit 1;
          v_prev := coalesce(v_prev, repeat('0', 64));
          insert into audit_log (created_at, user_id, actor, action, target_type, target_id,
                                 outcome, approval_request_id, request_id, data, prev_hash, hash)
          values (v_now, p_user_id, p_actor, p_action, p_target_type, p_target_id, p_outcome,
                  p_approval_request_id, p_request_id, v_data, v_prev,
                  audit_row_hash(v_prev, v_now, p_user_id, p_actor, p_action, p_target_type,
                                 p_target_id, p_outcome, p_approval_request_id, p_request_id, v_data))
          returning id into v_id;
          return v_id;
        end
        $$
        """
    )
    op.execute(
        """
        create function audit_chain_first_break() returns bigint language plpgsql stable as
        $$
        declare r record; v_prev text := repeat('0', 64);
        begin
          for r in select * from audit_log order by id loop
            if r.prev_hash <> v_prev or r.hash <> audit_row_hash(r.prev_hash, r.created_at,
                 r.user_id, r.actor, r.action, r.target_type, r.target_id, r.outcome,
                 r.approval_request_id, r.request_id, r.data) then
              return r.id;
            end if;
            v_prev := r.hash;
          end loop;
          return null;
        end
        $$
        """
    )

    # ---- Grants for the runtime role (least privilege) ------------------------------------
    op.execute(f"grant usage on schema public to {role}")
    op.execute(f"grant select, insert, update on users, sessions to {role}")
    op.execute(
        f"grant select, insert, update, delete on permission_policies, approval_requests to {role}"
    )
    op.execute(
        f"grant select on audit_log to {role}"
    )  # no insert/update/delete: append_audit() only
    op.execute(f"revoke all on function append_audit({AUDIT_ARGS}) from public")
    op.execute(f"grant execute on function append_audit({AUDIT_ARGS}) to {role}")
    op.execute("revoke all on function audit_chain_first_break() from public")


def downgrade() -> None:
    op.execute("drop function if exists audit_chain_first_break()")
    op.execute(f"drop function if exists append_audit({AUDIT_ARGS})")
    op.execute(
        "drop function if exists audit_row_hash(text, timestamptz, uuid, text, text, text, text, text, uuid, text, jsonb)"
    )
    for table in ("audit_log", "approval_requests", "permission_policies", "sessions", "users"):
        op.drop_table(table)
    op.execute("drop function if exists app_current_user_id()")
