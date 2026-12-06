from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.schemas.common import ErrorDetail, ErrorResponse
from service.errors import ServiceError


def error_response(status_code: int, error: ErrorDetail) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=ErrorResponse(error=error).model_dump(mode="json"),
    )


async def handle_service_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, ServiceError)
    return error_response(
        error.status_code,
        ErrorDetail(code=error.code, message=error.message, details=error.details),
    )


async def handle_validation_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)
    issues = [
        {
            "location": [str(part) for part in issue.get("loc", ())],
            "message": issue.get("msg", "Invalid value"),
            "type": issue.get("type", "value_error"),
        }
        for issue in error.errors()
    ]
    return error_response(
        422,
        ErrorDetail(
            code="validation_error",
            message="The request is invalid.",
            details={"issues": issues},
        ),
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ServiceError, handle_service_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
