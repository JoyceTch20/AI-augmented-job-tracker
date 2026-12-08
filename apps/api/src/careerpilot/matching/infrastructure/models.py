from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, Float, SmallInteger, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from careerpilot.shared.infrastructure.db import Base


class MatchResultRow(Base):
    __tablename__ = "match_results"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID]
    posting_id: Mapped[UUID]
    score: Mapped[int | None] = mapped_column(SmallInteger)
    confidence: Mapped[float] = mapped_column(Float)
    preset: Mapped[str] = mapped_column(String(30))
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    profile_hash: Mapped[str] = mapped_column(String(64))
    posting_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MatchSettingsRow(Base):
    __tablename__ = "match_settings"

    user_id: Mapped[UUID] = mapped_column(primary_key=True)
    preset: Mapped[str] = mapped_column(String(30))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
