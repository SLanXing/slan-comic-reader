"""FastAPI 应用工厂。"""
from __future__ import annotations

import time

from fastapi import FastAPI

from app.api.download_api import router as download_router
from app.api.errors import install_error_handlers
from app.api.import_api import router as import_router
from app.api.library_api import router as library_router
from app.api.read_api import router as read_router
from app.config import Config
from app.database.session import (
    create_db_engine,
    init_db,
    make_session_factory,
    reset_active_to_waiting,
    session_scope,
)
from app.scheduler.scheduler import SchedulerManager
from app.services.import_service import ImportService
from app.services.library_service import LibraryService
from app.services.read_service import ReadService
from app.services.task_service import TaskService

__version__ = "0.1.0"


def create_app(config: Config | None = None) -> FastAPI:
    config = config or Config.load()
    config.ensure_dirs()
    engine = create_db_engine(config.db_path)
    init_db(engine)
    session_factory = make_session_factory(engine)
    # 崩溃恢复：RUNNING/DOWNLOADING → WAITING
    with session_scope(session_factory) as session:
        reset_active_to_waiting(session)

    task_service = TaskService(config, session_factory)
    scheduler = SchedulerManager(config, task_service)
    library_service = LibraryService(config, session_factory)
    read_service = ReadService(session_factory)
    import_service = ImportService(config, session_factory, library_service)
    scheduler.library_service = library_service  # 下载完成自动入库挂钩

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        scheduler.shutdown()

    app = FastAPI(title="slan-comic-reader", version=__version__, lifespan=lifespan)
    app.state.config = config
    app.state.task_service = task_service
    app.state.scheduler = scheduler
    app.state.library_service = library_service
    app.state.read_service = read_service
    app.state.import_service = import_service
    app.state.start_time = time.monotonic()

    install_error_handlers(app)
    app.include_router(download_router)
    app.include_router(library_router)
    app.include_router(read_router)
    app.include_router(import_router)

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "summary": "comic-reader service healthy",
            "checks": [],
            "version": __version__,
            "uptime_seconds": time.monotonic() - app.state.start_time,
        }

    # 静态前端（注册在 API 之后，/api/*、/health 优先匹配）
    from pathlib import Path
    from fastapi.staticfiles import StaticFiles

    static_dir = Path(__file__).resolve().parents[1] / "static"
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

    return app
