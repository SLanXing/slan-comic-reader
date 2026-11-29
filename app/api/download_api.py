"""下载管理路由 /api/download/*。"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Query, Request

from app.services.task_service import RecordInput, TaskService

router = APIRouter(prefix="/api/download", tags=["download"])


def _service(request: Request) -> TaskService:
    return request.app.state.task_service


def group_dto(group, tasks=None) -> dict:
    dto = {
        "group_id": group.id,
        "name": group.name,
        "status": group.status,
        "total_task_count": group.total_task_count,
        "finished_task_count": group.finished_task_count,
        "failed_task_count": group.failed_task_count,
        "create_time": group.create_time.isoformat() if group.create_time else None,
        "update_time": group.update_time.isoformat() if group.update_time else None,
    }
    if tasks is not None:
        dto["tasks"] = [task_dto(t) for t in tasks]
    return dto


def task_dto(task) -> dict:
    return {
        "task_id": task.id,
        "group_id": task.group_id,
        "name": task.name,
        "parent_dir": task.parent_dir,
        "save_path": task.save_path,
        "status": task.status,
        "total_count": task.total_count,
        "success_count": task.success_count,
        "failed_count": task.failed_count,
        "url_prefix": task.url_prefix,
        "start_index": task.start_index,
        "start_ext": task.start_ext,
    }


def record_dto(group) -> dict:
    elapsed = None
    if group.create_time and group.update_time:
        elapsed = (group.update_time - group.create_time).total_seconds()
    return {
        "group_id": group.id,
        "name": group.name,
        "status": group.status,
        "total_task_count": group.total_task_count,
        "finished_task_count": group.finished_task_count,
        "failed_task_count": group.failed_task_count,
        "create_time": group.create_time.isoformat() if group.create_time else None,
        "update_time": group.update_time.isoformat() if group.update_time else None,
        "elapsed_seconds": elapsed,
    }


class RecordIn:
    """创建请求的一条记录（手动解析以兼容旧版 pydantic 风格）。"""

    def __init__(self, name: str, count: int, ref_url: str, parent_dir: str = ""):
        self.input = RecordInput(
            name=name, count=count, ref_url=ref_url, parent_dir=parent_dir
        )


@router.post("/groups", status_code=201)
def create_group(payload: dict, request: Request):
    service = _service(request)
    name = payload.get("name", "")
    records_raw = payload.get("records", [])
    records = [
        RecordInput(
            name=r.get("name", ""),
            count=int(r.get("count", 0)),
            ref_url=r.get("ref_url", ""),
            parent_dir=r.get("parent_dir", ""),
        )
        for r in records_raw
    ]
    group = service.create_group(name, records)
    # 创建即派发调度（否则任务停在 WAITING 无人执行）
    scheduler = getattr(request.app.state, "scheduler", None)
    if scheduler is not None:
        scheduler.start_group(group.id)
    return group_dto(group, service.list_tasks(group.id))


@router.get("/groups")
def list_groups(
    request: Request,
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    service = _service(request)
    groups = service.list_groups(status, limit, offset)
    items = [group_dto(g) for g in groups]
    next_cursor = offset + len(items) if len(items) == limit else None
    return {"items": items, "next_cursor": next_cursor}


@router.get("/groups/{group_id}")
def get_group(group_id: int, request: Request):
    service = _service(request)
    group = service.get_group(group_id)
    return group_dto(group, service.list_tasks(group_id))


@router.post("/groups/{group_id}/pause")
def pause_group(group_id: int, request: Request):
    service = _service(request)
    scheduler = getattr(request.app.state, "scheduler", None)
    if scheduler is not None:
        scheduler.pause_group(group_id)
    else:
        service.pause_group(group_id)
    return group_dto(service.get_group(group_id))


@router.post("/groups/{group_id}/resume")
def resume_group(group_id: int, request: Request):
    service = _service(request)
    scheduler = getattr(request.app.state, "scheduler", None)
    if scheduler is not None:
        scheduler.resume_group(group_id)  # 内部恢复状态并重新调度
    else:
        service.resume_group(group_id)
    return group_dto(service.get_group(group_id))


@router.delete("/groups/{group_id}", status_code=204)
def delete_group(group_id: int, request: Request):
    service = _service(request)
    scheduler = getattr(request.app.state, "scheduler", None)
    if scheduler is not None:
        scheduler.delete_group(group_id)
    else:
        service.delete_group(group_id)
    return None


@router.get("/groups/{group_id}/tasks")
def list_tasks(group_id: int, request: Request):
    service = _service(request)
    service.get_group(group_id)  # 404 校验
    return {"items": [task_dto(t) for t in service.list_tasks(group_id)]}


@router.post("/tasks/{task_id}/retry")
def retry_task(task_id: int, request: Request):
    service = _service(request)
    task = service.retry_task(task_id)
    scheduler = getattr(request.app.state, "scheduler", None)
    if scheduler is not None:
        scheduler.start_group(task.group_id)
    return task_dto(task)


@router.get("/records")
def list_records(
    request: Request,
    time_from: datetime | None = Query(default=None),
    time_to: datetime | None = Query(default=None),
    keyword: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    service = _service(request)
    records = service.list_records(time_from, time_to, keyword, limit, offset)
    return {"items": [record_dto(g) for g in records]}
