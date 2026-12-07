import uuid

import pytest

from careerpilot.shared.hashing import canonical_json, payload_sha256
from careerpilot.shared.ids import uuid7
from careerpilot.shared.logging import REDACTED, redact_sensitive


def test_uuid7_version_variant_and_order() -> None:
    ids = [uuid7() for _ in range(200)]
    assert all(i.version == 7 and i.variant == uuid.RFC_4122 for i in ids)
    assert len(set(ids)) == len(ids)
    # Millisecond prefix is non-decreasing.
    prefixes = [i.int >> 80 for i in ids]
    assert prefixes == sorted(prefixes)


def test_canonical_json_is_order_independent() -> None:
    a = {"b": 1, "a": {"y": [1, 2], "x": "é"}}
    b = {"a": {"x": "é", "y": [1, 2]}, "b": 1}
    assert canonical_json(a) == canonical_json(b) == '{"a":{"x":"é","y":[1,2]},"b":1}'
    assert payload_sha256(a) == payload_sha256(b)


def test_canonical_json_rejects_nan() -> None:
    with pytest.raises(ValueError):
        canonical_json({"x": float("nan")})


def test_payload_hash_changes_with_content() -> None:
    assert payload_sha256({"to": "a@x"}) != payload_sha256({"to": "b@x"})


def test_log_redaction() -> None:
    event = {"event": "x", "password": "p", "session_token": "t", "X-CSRF-Token": "c", "path": "/a"}
    out = redact_sensitive(None, "info", event)
    assert out["password"] == out["session_token"] == out["X-CSRF-Token"] == REDACTED
    assert out["path"] == "/a"
