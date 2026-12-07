"""Orchestration: workflow runs, steps, activity outbox, task queue, workflow checkpoints.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07

Third-party schemas:
- procrastinate (task queue) tables live in `public` with a `procrastinate_` prefix. Upgrading
  procrastinate requires a new Alembic revision that applies its bundled migration files.
- LangGraph checkpoints live in their own schema `langgraph`. They have no user_id column, so
  no RLS: they are only reachable through a run id, and runs are under RLS. Upgrading
  langgraph-checkpoint-postgres requires a new revision that calls setup() again.
"""

import os
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.util import await_only

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = ("workflow_runs", "workflow_steps", "outbox_events")


def _app_role() -> str:
    role = os.environ.get("CP_APP_DB_ROLE", "careerpilot_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError(f"invalid role name: {role!r}")
    return role


def _ts(name: str, nullable: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _run_script(sql: str) -> None:
    """Run a multi-statement SQL script on the raw asyncpg connection (no bind parsing)."""
    driver_conn = op.get_bind().connection.driver_connection
    await_only(driver_conn.execute(sql))


def _libpq_url() -> str:
    url = sa.engine.make_url(os.environ["CP_MIGRATION_DATABASE_URL"]).set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


def upgrade() -> None:
    role = _app_role()

    op.create_table(
        "workflow_runs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("workflow", sa.String(100), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("input", JSONB, nullable=False),
        sa.Column("output", JSONB),
        sa.Column("error", JSONB),
        sa.Column("waiting_for", JSONB),
        _ts("created_at"),
        _ts("updated_at"),
        _ts("started_at", True),
        _ts("finished_at", True),
        sa.CheckConstraint(
            "status in ('queued','running','waiting_user','succeeded','failed','cancelled')",
            name="status",
        ),
    )
    op.create_index("ix_workflow_runs_user_created", "workflow_runs", ["user_id", "created_at"])
    op.create_table(
        "workflow_steps",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        sa.Column(
            "run_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("user_id", UUID(as_uuid=True), nullable=False),
        sa.Column("node", sa.String(100), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        _ts("started_at"),
        _ts("finished_at", True),
        sa.Column("error", JSONB),
    )
    op.create_table(
        "outbox_events",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("type", sa.String(60), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        _ts("created_at"),
    )
    op.create_index("ix_outbox_events_user_id_id", "outbox_events", ["user_id", "id"])

    for table in TENANT_TABLES:
        op.execute(f"alter table {table} enable row level security")
        op.execute(
            f"create policy tenant_isolation on {table} "
            "using (user_id = app_current_user_id()) "
            "with check (user_id = app_current_user_id())"
        )
    op.execute(f"grant select, insert, update on workflow_runs, workflow_steps to {role}")
    op.execute(f"grant select, insert on outbox_events to {role}")

    # ---- Task queue (procrastinate) ---------------------------------------------------------
    from procrastinate.schema import SchemaManager

    _run_script(SchemaManager.get_schema())
    op.execute(
        f"""
        do $$
        declare r record;
        begin
          for r in select tablename from pg_tables
                   where schemaname = 'public' and tablename like 'procrastinate%' loop
            execute format('grant select, insert, update, delete on public.%I to {role}', r.tablename);
          end loop;
          for r in select sequencename from pg_sequences
                   where schemaname = 'public' and sequencename like 'procrastinate%' loop
            execute format('grant usage, select on sequence public.%I to {role}', r.sequencename);
          end loop;
          for r in select p.oid::regprocedure as sig from pg_proc p
                   join pg_namespace n on n.oid = p.pronamespace
                   where n.nspname = 'public' and p.proname like 'procrastinate%' loop
            execute format('grant execute on function %s to {role}', r.sig);
          end loop;
        end $$
        """
    )

    # ---- Workflow checkpoints (LangGraph) ---------------------------------------------------
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg import Connection
    from psycopg.rows import dict_row

    with Connection.connect(
        _libpq_url(),
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
        options="-c search_path=langgraph",
    ) as conn:
        # Separate autocommit connection (psycopg): these objects are committed immediately and
        # are not rolled back with this migration; setup() is idempotent, so a re-run is safe.
        conn.execute("create schema if not exists langgraph")
        PostgresSaver(conn).setup()  # type: ignore[arg-type]
    op.execute(f"grant usage on schema langgraph to {role}")
    op.execute(f"grant select, insert, update, delete on all tables in schema langgraph to {role}")


def downgrade() -> None:
    op.execute("drop schema if exists langgraph cascade")
    op.execute(
        """
        do $$
        declare r record;
        begin
          for r in select tablename from pg_tables
                   where schemaname = 'public' and tablename like 'procrastinate%' loop
            execute format('drop table if exists public.%I cascade', r.tablename);
          end loop;
          for r in select p.oid::regprocedure as sig from pg_proc p
                   join pg_namespace n on n.oid = p.pronamespace
                   where n.nspname = 'public' and p.proname like 'procrastinate%' loop
            execute format('drop function if exists %s cascade', r.sig);
          end loop;
          for r in select t.typname from pg_type t join pg_namespace n on n.oid = t.typnamespace
                   where n.nspname = 'public' and t.typname like 'procrastinate%' and t.typtype in ('e', 'c') loop
            execute format('drop type if exists public.%I cascade', r.typname);
          end loop;
        end $$
        """
    )
    for table in ("outbox_events", "workflow_steps", "workflow_runs"):
        op.drop_table(table)
