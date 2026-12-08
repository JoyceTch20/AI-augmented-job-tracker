"""Account deletion: a narrow privileged function that removes one deleted user's data.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-08
"""

import os
import re
from collections.abc import Sequence

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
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
        "alter table users add constraint ck_users_status check "
        "(status in ('active', 'disabled', 'deleted'))"
    )
    # Runs as the owner (the migration role): it bypasses the app role's missing DELETE
    # grants, so it checks everything itself. Only the current tenant, only once marked deleted.
    op.execute(
        """
        create function purge_user(p_user_id uuid) returns integer
        language plpgsql security definer
        set search_path = public, pg_temp
        as $$
        declare
          v_count integer;
        begin
          if p_user_id is null or p_user_id is distinct from app_current_user_id() then
            raise exception 'purge_user: not the current user' using errcode = '42501';
          end if;
          if not exists (
            select 1 from users where id = p_user_id and status = 'deleted'
              and deleted_at is not null
          ) then
            raise exception 'purge_user: account not marked deleted' using errcode = '55000';
          end if;
          -- Workflow checkpoints have no user_id: they are keyed by run id.
          delete from langgraph.checkpoint_writes
            where thread_id in (select id::text from workflow_runs where user_id = p_user_id);
          delete from langgraph.checkpoint_blobs
            where thread_id in (select id::text from workflow_runs where user_id = p_user_id);
          delete from langgraph.checkpoints
            where thread_id in (select id::text from workflow_runs where user_id = p_user_id);
          delete from users where id = p_user_id;  -- every other table cascades
          get diagnostics v_count = row_count;
          return v_count;
        end
        $$
        """
    )
    op.execute("revoke all on function purge_user(uuid) from public")
    op.execute(f"grant execute on function purge_user(uuid) to {role}")


def downgrade() -> None:
    op.execute("drop function purge_user(uuid)")
    op.execute("alter table users drop constraint ck_users_status")
