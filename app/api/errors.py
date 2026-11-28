"""统一错误响应（core errors.md 格式）。"""
from __future__ import annotations

import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.database.session import RepositoryError

STATUS_BY_CODE = {
    "bad_request": 400,
    "not_found": 404,
    "conflict": 409,
    "invalid_state": 409,
    "internal": 500,
}


def error_body(code: str, message: str, request_id: str | None = None) -> dict:
    return {
        "error": {
            "code": code,
            "message": message,
            "request_id": request_id or f"req_{uuid.uuid4().hex[:12]}",
        }
    }


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RepositoryError)
    async def _repo_error(_request: Request, exc: RepositoryError):
        status = STATUS_BY_CODE.get(exc.code, 500)
        return JSONResponse(status_code=status, content=error_body(exc.code, exc.message))

    @app.exception_handler(ValueError)
    async def _value_error(_request: Request, exc: ValueError):
        return JSONResponse(
            status_code=400, content=error_body("bad_request", str(exc))
        )

    @app.exception_handler(Exception)
    async def _internal(_request: Request, exc: Exception):
        return JSONResponse(
            status_code=500, content=error_body("internal", f"unexpected error: {exc}")
        )
