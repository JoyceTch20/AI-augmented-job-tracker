from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from careerpilot.identity.domain.model import (
    Session,
    SessionPolicy,
    normalize_email,
    validate_password,
)
from careerpilot.shared.errors import ValidationFailedError

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
POLICY = SessionPolicy(idle=timedelta(days=14), absolute=timedelta(days=30))


def _session(**kw: object) -> Session:
    idle, absolute = POLICY.new_expiries(NOW)
    base: dict[str, object] = dict(
        id=uuid4(),
        user_id=uuid4(),
        token_hash="t",
        csrf_hash="c",
        created_at=NOW,
        last_seen_at=NOW,
        idle_expires_at=idle,
        absolute_expires_at=absolute,
    )
    base.update(kw)
    return Session(**base)  # type: ignore[arg-type]


def test_normalize_email() -> None:
    assert normalize_email("  Jane.Doe@Example.FR ") == "jane.doe@example.fr"
    with pytest.raises(ValidationFailedError):
        normalize_email("not-an-email")


@pytest.mark.parametrize("pw", ["short", "x" * 11, "x" * 1025])
def test_password_policy_rejects(pw: str) -> None:
    with pytest.raises(ValidationFailedError):
        validate_password(pw)


def test_password_policy_accepts() -> None:
    validate_password("x" * 12)


def test_session_activity_rules() -> None:
    s = _session()
    assert s.is_active(NOW)
    assert not s.is_active(NOW + timedelta(days=14))  # idle expiry
    assert not _session(revoked_at=NOW).is_active(NOW)


def test_sliding_never_exceeds_absolute() -> None:
    s = _session()
    late = NOW + timedelta(days=25)
    assert POLICY.slide(s, late) == s.absolute_expires_at
    assert POLICY.slide(s, NOW + timedelta(days=1)) == NOW + timedelta(days=15)


def test_touch_interval() -> None:
    s = _session()
    assert not POLICY.needs_touch(s, NOW + timedelta(minutes=1))
    assert POLICY.needs_touch(s, NOW + timedelta(minutes=5))
