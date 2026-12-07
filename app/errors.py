"""Domain errors mapped to HTTP responses by the application factory."""

from __future__ import annotations


class DomainError(Exception):
    status_code = 400
    code = "domain_error"

    def __init__(self, message: str, *, details: list[str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class Unauthorized(DomainError):
    status_code = 401
    code = "unauthorized"


class Forbidden(DomainError):
    status_code = 403
    code = "forbidden"


class NotFound(DomainError):
    status_code = 404
    code = "not_found"


class Conflict(DomainError):
    status_code = 409
    code = "invalid_state_transition"


class ValidationFailed(DomainError):
    status_code = 422
    code = "validation_failed"


class ServiceUnavailable(DomainError):
    """Fail-closed response when a required platform service is not configured."""

    status_code = 503
    code = "iam_not_configured"
