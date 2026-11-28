"""阅读路由 /api/read/*。"""
from __future__ import annotations

from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/read", tags=["read"])


def _service(request: Request):
    return request.app.state.read_service


@router.get("/progress/{chapter_id}")
def get_progress(chapter_id: int, request: Request):
    return _service(request).get_progress(chapter_id)


@router.put("/progress/{chapter_id}")
def put_progress(chapter_id: int, payload: dict, request: Request):
    seq = int(payload.get("last_page_seq", 0))
    if seq < 1:
        from app.database.session import RepositoryError

        raise RepositoryError("bad_request", "last_page_seq must be >= 1")
    return _service(request).set_progress(chapter_id, seq)


@router.post("/progress/{chapter_id}/reset")
def reset_progress(chapter_id: int, request: Request):
    return _service(request).reset_progress(chapter_id)


@router.get("/continue")
def continue_reading(request: Request):
    result = _service(request).continue_reading()
    return result if result is not None else {"result": None}
