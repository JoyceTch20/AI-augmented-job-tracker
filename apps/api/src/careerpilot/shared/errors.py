"""Domain/application errors. The API layer maps them to RFC 9457 problem responses."""

from typing import Any


class DomainError(Exception):
    """Base class. `code` is a stable machine-readable identifier."""

    code: str = "DOMAIN_ERROR"

    def __init__(self, detail: str = "", *, code: str | None = None) -> None:
        super().__init__(detail or self.__class__.__name__)
        self.detail = detail
        if code is not None:
            self.code = code


class NotFoundError(DomainError):
    code = "NOT_FOUND"


class ConflictError(DomainError):
    code = "CONFLICT"


class ValidationFailedError(DomainError):
    """`errors` lists invalid fields like request validation does: {loc, msg, type}."""

    code = "VALIDATION_FAILED"

    def __init__(
        self,
        detail: str = "",
        *,
        code: str | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(detail, code=code)
        self.errors = errors or []


class AuthenticationError(DomainError):
    code = "AUTHENTICATION_REQUIRED"


class PermissionDeniedError(DomainError):
    code = "PERMISSION_DENIED"


class TooManyRequestsError(DomainError):
    code = "TOO_MANY_REQUESTS"

    def __init__(self, detail: str = "", *, code: str | None = None, retry_after: int = 60) -> None:
        super().__init__(detail, code=code)
        self.retry_after = retry_after
