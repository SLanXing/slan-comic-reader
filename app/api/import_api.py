"""导入路由 /api/import/*。"""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Request, UploadFile

from app.database.session import RepositoryError

router = APIRouter(prefix="/api/import", tags=["import"])


def _service(request: Request):
    return request.app.state.import_service


@router.post("/zip", status_code=201)
async def upload_zip(request: Request, file: UploadFile = File(...)):
    service = _service(request)
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise RepositoryError("bad_request", "file must be a .zip")
    config = request.app.state.config
    dest = Path(config.upload_dir) / f"upload_{uuid.uuid4().hex[:8]}.zip"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as out:
        shutil.copyfileobj(file.file, out)
    return service.import_zip(dest, file.filename)


@router.get("/records")
def list_records(request: Request):
    return {"items": _service(request).list_records()}


@router.get("/records/{record_id}")
def get_record(record_id: int, request: Request):
    return _service(request).get_record(record_id)
