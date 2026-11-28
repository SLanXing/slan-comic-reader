"""数据库会话与初始化。"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.database.entities import Base


class RepositoryError(Exception):
    """持久化层统一异常。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def create_db_engine(db_path: Path | str = ":memory:") -> Engine:
    """创建 SQLite 引擎；文件库启用 WAL 与外键。"""
    if db_path != ":memory:":
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{path}"
    else:
        url = "sqlite:///:memory:"
    engine = create_engine(
        url,
        future=True,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _set_pragmas(dbapi_connection, _record):  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        if url != "sqlite:///:memory:":
            cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    return engine


def init_db(engine: Engine) -> None:
    """建表（幂等）。"""
    Base.metadata.create_all(engine)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    """会话工厂。"""
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """事务上下文：异常回滚并抛出，正常提交。"""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def reset_active_to_waiting(session: Session) -> int:
    """启动恢复：RUNNING/DOWNLOADING 一律重置为 WAITING，返回修改行数。"""
    from sqlalchemy import update

    from app.database.entities import DownloadItem, DownloadTask

    task_result = session.execute(
        update(DownloadTask)
        .where(DownloadTask.status == "RUNNING")
        .values(status="WAITING")
    )
    item_result = session.execute(
        update(DownloadItem)
        .where(DownloadItem.status == "DOWNLOADING")
        .values(status="WAITING")
    )
    session.flush()
    return int(task_result.rowcount or 0) + int(item_result.rowcount or 0)
