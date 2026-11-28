"""下载域 Repository。

SQL 只出现在本模块；返回 Entity；异常用 RepositoryError 包装。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.database.entities import DownloadGroup, DownloadItem, DownloadTask
from app.database.session import RepositoryError


@dataclass
class TaskCreate:
    """一条下载记录的建任务参数。"""

    name: str
    url_prefix: str
    start_index: int
    start_ext: str
    count: int
    save_path: str
    parent_dir: str = ""
    max_retry: int = 3


def build_item_url(url_prefix: str, seq: int, ext: str) -> str:
    """拼接单页 URL：{prefix}{seq}.{ext}。"""
    return f"{url_prefix}{seq}.{ext}"


def build_filename(seq: int, count: int) -> str:
    """零填充文件名，位宽 = len(str(count))，同 main2.py。"""
    width = len(str(count))
    return f"{str(seq).zfill(width)}.jpg"


class DownloadRepository:
    """下载域持久化。"""

    def __init__(self, session: Session):
        self.session = session

    # ---- group

    def create_group(self, name: str, tasks: list[TaskCreate]) -> DownloadGroup:
        """事务内建 group + task + item（item 按 seq 1..count 展开）。"""
        if not tasks:
            raise RepositoryError("bad_request", "tasks must not be empty")
        group = DownloadGroup(name=name, status="PENDING", total_task_count=len(tasks))
        self.session.add(group)
        self.session.flush()
        for spec in tasks:
            task = DownloadTask(
                group_id=group.id,
                name=spec.name,
                parent_dir=spec.parent_dir,
                url_prefix=spec.url_prefix,
                start_index=spec.start_index,
                start_ext=spec.start_ext,
                save_path=spec.save_path,
                status="PENDING",
                total_count=spec.count,
                max_retry=spec.max_retry,
            )
            self.session.add(task)
            self.session.flush()
            for i in range(spec.count):
                seq = spec.start_index + i
                self.session.add(
                    DownloadItem(
                        task_id=task.id,
                        seq=seq,
                        url=build_item_url(spec.url_prefix, seq, spec.start_ext),
                        tried_ext=spec.start_ext,
                        filename=build_filename(i + 1, spec.count),
                        status="WAITING",
                        max_retry=spec.max_retry,
                    )
                )
        self.session.flush()
        return group

    def get_group(self, group_id: int) -> DownloadGroup:
        group = self.session.get(DownloadGroup, group_id)
        if group is None:
            raise RepositoryError("not_found", f"download_group {group_id} not found")
        return group

    def list_groups(
        self, status: str | None = None, limit: int = 50, offset: int = 0
    ) -> list[DownloadGroup]:
        stmt = select(DownloadGroup).order_by(DownloadGroup.id.desc())
        if status:
            stmt = stmt.where(DownloadGroup.status == status)
        return list(self.session.scalars(stmt.limit(limit).offset(offset)))

    def update_group_stats(self, group_id: int) -> DownloadGroup:
        """由子 task 汇总 group 计数与状态。"""
        group = self.get_group(group_id)
        tasks = list(
            self.session.scalars(
                select(DownloadTask).where(DownloadTask.group_id == group_id)
            )
        )
        group.total_task_count = len(tasks)
        group.finished_task_count = sum(1 for t in tasks if t.status == "FINISHED")
        group.failed_task_count = sum(1 for t in tasks if t.status == "FAILED")
        statuses = {t.status for t in tasks}
        if not tasks or statuses == {"FINISHED"}:
            group.status = "FINISHED"
        elif "RUNNING" in statuses:
            group.status = "RUNNING"
        elif statuses == {"PAUSED"}:
            group.status = "PAUSED"
        elif "FAILED" in statuses and not (statuses & {"RUNNING", "WAITING", "PENDING"}):
            group.status = "FAILED"
        elif statuses <= {"FINISHED", "PAUSED"}:
            group.status = "PAUSED"
        else:
            group.status = "RUNNING" if "RUNNING" in statuses else "PENDING"
        self.session.flush()
        return group

    def delete_group(self, group_id: int) -> None:
        """级联删除；存在 RUNNING task 时抛 conflict。"""
        group = self.get_group(group_id)
        running = self.session.scalar(
            select(func.count())
            .select_from(DownloadTask)
            .where(DownloadTask.group_id == group_id, DownloadTask.status == "RUNNING")
        )
        if running:
            raise RepositoryError("conflict", f"download_group {group_id} has RUNNING tasks")
        self.session.execute(
            delete(DownloadItem).where(
                DownloadItem.task_id.in_(
                    select(DownloadTask.id).where(DownloadTask.group_id == group_id)
                )
            )
        )
        self.session.execute(delete(DownloadTask).where(DownloadTask.group_id == group_id))
        self.session.delete(group)
        self.session.flush()

    # ---- task

    def get_task(self, task_id: int) -> DownloadTask:
        task = self.session.get(DownloadTask, task_id)
        if task is None:
            raise RepositoryError("not_found", f"download_task {task_id} not found")
        return task

    def list_tasks(self, group_id: int) -> list[DownloadTask]:
        return list(
            self.session.scalars(
                select(DownloadTask)
                .where(DownloadTask.group_id == group_id)
                .order_by(DownloadTask.id)
            )
        )

    def update_task(self, task_id: int, **fields: object) -> DownloadTask:
        task = self.get_task(task_id)
        for key, value in fields.items():
            if not hasattr(task, key):
                raise RepositoryError("bad_request", f"unknown task field {key}")
            setattr(task, key, value)
        self.session.flush()
        return task

    # ---- item

    def get_item(self, item_id: int) -> DownloadItem:
        item = self.session.get(DownloadItem, item_id)
        if item is None:
            raise RepositoryError("not_found", f"download_item {item_id} not found")
        return item

    def get_items(self, task_id: int, status: str | None = None) -> list[DownloadItem]:
        stmt = (
            select(DownloadItem)
            .where(DownloadItem.task_id == task_id)
            .order_by(DownloadItem.seq)
        )
        if status:
            stmt = stmt.where(DownloadItem.status == status)
        return list(self.session.scalars(stmt))

    def update_item(self, item_id: int, **fields: object) -> DownloadItem:
        item = self.get_item(item_id)
        for key, value in fields.items():
            if not hasattr(item, key):
                raise RepositoryError("bad_request", f"unknown item field {key}")
            setattr(item, key, value)
        self.session.flush()
        return item

    def count_items(self, task_id: int, status: str) -> int:
        return int(
            self.session.scalar(
                select(func.count())
                .select_from(DownloadItem)
                .where(DownloadItem.task_id == task_id, DownloadItem.status == status)
            )
            or 0
        )

    # ---- 恢复与记录

    def reset_active_to_waiting(self) -> int:
        """RUNNING→WAITING、DOWNLOADING→WAITING，返回修改行数。"""
        from app.database.session import reset_active_to_waiting

        return reset_active_to_waiting(self.session)

    def list_records(
        self,
        time_from: datetime | None = None,
        time_to: datetime | None = None,
        keyword: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[DownloadGroup]:
        """下载记录：终态 group 时间线。"""
        stmt = (
            select(DownloadGroup)
            .where(DownloadGroup.status.in_(["FINISHED", "FAILED"]))
            .order_by(DownloadGroup.update_time.desc())
        )
        if time_from:
            stmt = stmt.where(DownloadGroup.update_time >= time_from)
        if time_to:
            stmt = stmt.where(DownloadGroup.update_time <= time_to)
        if keyword:
            stmt = stmt.where(DownloadGroup.name.like(f"%{keyword}%"))
        return list(self.session.scalars(stmt.limit(limit).offset(offset)))
