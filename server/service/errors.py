from typing import Any


class ServiceError(Exception):
    """Business-rule failure translated to the API error contract."""

    status_code = 400
    code = "service_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        self.details = details or {}


class NotFoundError(ServiceError):
    status_code = 404
    code = "not_found"


class ConflictError(ServiceError):
    """The request is valid but conflicts with the current resource state."""

    status_code = 409
    code = "conflict"


class BusinessRuleError(ServiceError):
    """The request violates a domain rule, such as receiving more than ordered."""

    status_code = 422
    code = "business_rule_violation"
