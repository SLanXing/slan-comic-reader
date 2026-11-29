"""漫画库路由 /api/library/*。"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from app.services.library_service import LibraryService

router = APIRouter(prefix="/api/library", tags=["library"])


def _service(request: Request) -> LibraryService:
    return request.app.state.library_service


def _chapter_dto(c) -> dict:
    return {
        "chapter_id": c.chapter_id,
        "name": c.name,
        "page_count": c.page_count,
        "cover_url": c.cover_url,
        "is_finished": c.is_finished,
        "last_page_seq": c.last_page_seq,
    }


@router.post("/ingest/{task_id}")
def ingest_task(task_id: int, request: Request):
    return _service(request).ingest_task(task_id)


@router.get("/works")
def list_works(request: Request):
    works = _service(request).list_works()
    return {
        "items": [
            {
                "work_id": w.work_id,
                "name": w.name,
                "cover_url": w.cover_url,
                "chapter_count": w.chapter_count,
                "page_count": w.page_count,
                "source": w.source,
                "progress": (
                    {
                        "chapter_id": w.progress.chapter_id,
                        "chapter_name": w.progress.chapter_name,
                        "last_page_seq": w.progress.last_page_seq,
                    }
                    if w.progress
                    else None
                ),
            }
            for w in works
        ]
    }


@router.get("/works/{work_id}")
def get_work(work_id: int, request: Request):
    return _service(request).get_work(work_id)


@router.get("/chapters/{chapter_id}/pages")
def list_pages(chapter_id: int, request: Request):
    service = _service(request)
    info = service.get_chapter_info(chapter_id)
    return {
        "items": service.list_pages(chapter_id),
        "work_id": info["work_id"],
        "chapter_name": info["chapter_name"],
    }


@router.get("/pages/{file_id:path}/thumb")
def page_thumb(file_id: str, request: Request):
    from app.core.file_handler import make_thumbnail

    service = _service(request)
    target = service.resolve_page(file_id)
    cache = target.parent / f".thumb_{target.name}"
    if not cache.is_file():
        cache.write_bytes(make_thumbnail(target.read_bytes(), width=480))
    return FileResponse(cache, media_type="image/jpeg")


@router.get("/pages/{file_id:path}")
def page_content(file_id: str, request: Request):
    target = _service(request).resolve_page(file_id)
    return FileResponse(target, media_type="image/jpeg")


@router.delete("/works/{work_id}", status_code=204)
def delete_work(work_id: int, request: Request):
    _service(request).delete_work(work_id)
    return None


@router.delete("/chapters/{chapter_id}", status_code=204)
def delete_chapter(chapter_id: int, request: Request):
    _service(request).delete_chapter(chapter_id)
    return None
