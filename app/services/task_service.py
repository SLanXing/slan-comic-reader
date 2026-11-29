"""下载域用例服务：状态流转唯一入口。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from app.config import Config
from app.core.downloader import Downloader
from app.core.file_handler import atomic_write, exists
from app.core.models import DownloadResult
from app.core.url_generator import parse_ref_url
from app.database.entities import DownloadGroup, DownloadTask
from app.database.repositories.download_repository import (
    DownloadRepository,
    TaskCreate,
    build_item_url,
)
from app.database.session import RepositoryError, session_scope

# 禁止字符：路径分隔/穿越 + Windows 非法文件名字符 + 控制字符
# 采用黑名单策略，日文假名、汉字、全角符号（・（）、全角空格等）均合法
_FORBIDDEN_NAME_CHARS = set('/\\:*?"<>|')


def _check_safe_name(value: str, field: str) -> str:
    if not value or not value.strip():
        raise RepositoryError("bad_request", f"invalid {field}: empty")
    if ".." in value:
        raise RepositoryError(
            "bad_request", f"invalid {field}: {value!r} (unsafe characters)"
        )
    for ch in value:
        if ch in _FORBIDDEN_NAME_CHARS or ord(ch) < 32:
            raise RepositoryError(
                "bad_request", f"invalid {field}: {value!r} (unsafe characters)"
            )
    return value


@dataclass
class RecordInput:
    """一条下载记录输入（API 层解析）。"""

    name: str
    count: int
    ref_url: str
    parent_dir: str = ""


class TaskService:
    """下载域用例服务。"""

    def __init__(
        self,
        config: Config,
        session_factory,
        downloader_factory: Callable[[], Downloader] | None = None,
    ):
        self.config = config
        self.session_factory = session_factory
        self.downloader_factory = downloader_factory or (lambda: Downloader(config))

    # ---------------------------------------------------------------- 创建

    def create_group(self, name: str, records: list[RecordInput]) -> DownloadGroup:
        if not records:
            raise RepositoryError("bad_request", "records must not be empty")
        _check_safe_name(name, "name")
        tasks: list[TaskCreate] = []
        for record in records:
            _check_safe_name(record.name, "record.name")
            if record.parent_dir:
                _check_safe_name(record.parent_dir, "parent_dir")
            if not (1 <= record.count <= 10000):
                raise RepositoryError(
                    "bad_request", f"count must be in [1, 10000], got {record.count}"
                )
            try:
                url_prefix, start_index, start_ext = parse_ref_url(record.ref_url)
            except ValueError as exc:
                raise RepositoryError("bad_request", str(exc)) from exc
            save_path = (
                f"{record.parent_dir}/{record.name}" if record.parent_dir else record.name
            )
            tasks.append(
                TaskCreate(
                    name=record.name,
                    url_prefix=url_prefix,
                    start_index=start_index,
                    start_ext=start_ext,
                    count=record.count,
                    save_path=save_path,
                    parent_dir=record.parent_dir,
                    max_retry=self.config.max_retry,
                )
            )
        with session_scope(self.session_factory) as session:
            repo = DownloadRepository(session)
            group = repo.create_group(name, tasks)
            for task in repo.list_tasks(group.id):
                repo.update_task(task.id, status="WAITING")
            group = repo.update_group_stats(group.id)
            return group

    # ---------------------------------------------------------------- 生命周期

    def start_task(self, task_id: int) -> DownloadTask:
        with session_scope(self.session_factory) as session:
            repo = DownloadRepository(session)
            task = repo.get_task(task_id)
            if task.status not in ("WAITING", "PENDING"):
                raise RepositoryError(
                    "invalid_state", f"task {task_id} is {task.status}, cannot start"
                )
            task = repo.update_task(task_id, status="RUNNING")
            repo.update_group_stats(task.group_id)
            return task

    def finish_item(self, item_id: int, result: DownloadResult) -> None:
        """落盘 + item 终态；失败写 error_message。"""
        with session_scope(self.session_factory) as session:
            repo = DownloadRepository(session)
            item = repo.get_item(item_id)
            task = repo.get_task(item.task_id)
            if result.ok and result.data is not None:
                dest = Path(self.config.library_dir) / task.save_path / result.filename
                atomic_write(dest, result.data)
                repo.update_item(
                    item_id,
                    status="SUCCESS",
                    tried_ext=result.ext_used or item.tried_ext,
                    file_path=str(dest),
                    error_message="",
                )
            else:
                repo.update_item(
                    item_id,
                    status="FAILED",
                    retry_count=item.retry_count + 1,
                    error_message=result.error_message,
                )
            self._refresh_task(session, task.id)
            repo.update_group_stats(task.group_id)

    def skip_item(self, item_id: int) -> None:
        """目标文件已存在 → SKIPPED（断点续传）。"""
        with session_scope(self.session_factory) as session:
            repo = DownloadRepository(session)
            item = repo.get_item(item_id)
            task = repo.get_task(item.task_id)
            repo.update_item(item_id, status="SKIPPED")
            self._refresh_task(session, task.id)
            repo.update_group_stats(task.group_id)

    def mark_downloading(self, item_id: int) -> None:
        with session_scope(self.session_factory) as session:
            repo = DownloadRepository(session)
            repo.update_item(item_id, status="DOWNLOADING")

    def _refresh_task(self, session, task_id: int) -> None:
        repo = DownloadRepository(session)
        task = repo.get_task(task_id)
        items = repo.get_items(task_id)
        done = [i for i in items if i.status in ("SUCCESS", "SKIPPED")]
        failed = [i for i in items if i.status == "FAILED"]
        active = [i for i in items if i.status in ("WAITING", "DOWNLOADING")]
        task.success_count = len(done)
        task.failed_count = len(failed)
        if not active:
            if failed:
                task.status = "FAILED"
            else:
                task.status = "FINISHED"
        session.flush()

    def refresh_group(self, group_id: int) -> DownloadGroup:
        with session_scope(self.session_factory) as session:
            repo = DownloadRepository(session)
            return repo.update_group_stats(group_id)

    # ---------------------------------------------------------------- 用户操作

    def pause_group(self, group_id: int) -> DownloadGroup:
        with session_scope(self.session_factory) as session:
            repo = DownloadRepository(session)
            group = repo.get_group(group_id)
            if group.status in ("FINISHED", "FAILED"):
                raise RepositoryError(
                    "invalid_state", f"group {group_id} is {group.status}, cannot pause"
                )
            for task in repo.list_tasks(group_id):
                if task.status in ("RUNNING", "WAITING", "PENDING"):
                    repo.update_task(task.id, status="PAUSED")
            return repo.update_group_stats(group_id)

    def resume_group(self, group_id: int) -> DownloadGroup:
        with session_scope(self.session_factory) as session:
            repo = DownloadRepository(session)
            group = repo.get_group(group_id)
            if group.status not in ("PAUSED", "PENDING", "WAITING"):
                raise RepositoryError(
                    "invalid_state", f"group {group_id} is {group.status}, cannot resume"
                )
            for task in repo.list_tasks(group_id):
                if task.status in ("PAUSED", "WAITING", "PENDING"):
                    items = repo.get_items(task.id, status="WAITING")
                    repo.update_task(task.id, status="WAITING" if items else "FINISHED")
            return repo.update_group_stats(group_id)

    def delete_group(self, group_id: int) -> None:
        """RUNNING 子任务 → conflict；其余级联删除（不动已落盘文件）。"""
        with session_scope(self.session_factory) as session:
            DownloadRepository(session).delete_group(group_id)

    def retry_task(self, task_id: int) -> DownloadTask:
        """FAILED item → WAITING，task → WAITING；WAITING 任务为幂等空操作。"""
        with session_scope(self.session_factory) as session:
            repo = DownloadRepository(session)
            task = repo.get_task(task_id)
            if task.status == "WAITING":
                return task  # 幂等
            if task.status not in ("FAILED", "PAUSED"):
                raise RepositoryError(
                    "invalid_state", f"task {task_id} is {task.status}, cannot retry"
                )
            for item in repo.get_items(task_id, status="FAILED"):
                repo.update_item(item.id, status="WAITING", retry_count=0)
            task = repo.update_task(task_id, status="WAITING", failed_count=0)
            repo.update_group_stats(task.group_id)
            return task

    def list_records(
        self,
        time_from=None,
        time_to=None,
        keyword: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ):
        with session_scope(self.session_factory) as session:
            return DownloadRepository(session).list_records(
                time_from, time_to, keyword, limit, offset
            )

    # ---------------------------------------------------------------- 查询

    def get_group(self, group_id: int) -> DownloadGroup:
        with session_scope(self.session_factory) as session:
            return DownloadRepository(session).get_group(group_id)

    def list_groups(self, status=None, limit=50, offset=0):
        with session_scope(self.session_factory) as session:
            return DownloadRepository(session).list_groups(status, limit, offset)

    def list_tasks(self, group_id: int):
        with session_scope(self.session_factory) as session:
            return DownloadRepository(session).list_tasks(group_id)

    def get_task(self, task_id: int) -> DownloadTask:
        with session_scope(self.session_factory) as session:
            return DownloadRepository(session).get_task(task_id)

    def get_items(self, task_id: int, status=None):
        with session_scope(self.session_factory) as session:
            return DownloadRepository(session).get_items(task_id, status)

    def target_path(self, task: DownloadTask, filename: str) -> Path:
        return Path(self.config.library_dir) / task.save_path / filename

    def item_exists(self, task: DownloadTask, filename: str) -> bool:
        return exists(self.target_path(task, filename))

    def next_item_url(self, task: DownloadTask, seq: int, ext: str) -> str:
        return build_item_url(task.url_prefix, seq, ext)
