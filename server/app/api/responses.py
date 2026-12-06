from typing import Any

from app.schemas.common import ErrorResponse

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse, "description": "Resource not found"},
    409: {"model": ErrorResponse, "description": "Invalid state transition or duplicate"},
    422: {"model": ErrorResponse, "description": "Validation or business-rule failure"},
}
