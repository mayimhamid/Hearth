"""Domain errors that map to consistent API error responses."""

from __future__ import annotations


class HubError(Exception):
    """An expected failure with a stable code and a message that is safe to show to users."""

    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class NotFoundError(HubError):
    status_code = 404
    code = "not_found"


class ConflictError(HubError):
    status_code = 409
    code = "conflict"


class ForbiddenError(HubError):
    status_code = 403
    code = "forbidden"


class TooManyRequestsError(HubError):
    status_code = 429
    code = "too_many_requests"


class PeerUnavailableError(HubError):
    """Another hub could not be reached or gave an unusable answer."""

    status_code = 502
    code = "peer_unavailable"
