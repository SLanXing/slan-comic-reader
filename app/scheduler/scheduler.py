"""下载调度器：group→task→item 双层并发、暂停/继续、崩溃恢复。"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from app.config import Config
from app.core.models import DownloadJob
from app.services.task_service import TaskService


@dataclass
class _GroupState:
    pause_event: threading.Event = field(default_factory=threading.Event)
    cancelled: bool = False

    def __post_init__(self):
        self.pause_event.set()  # set=继续，clear=暂停


class SchedulerManager:
    """调度管理器。item 级抓取交给线程池，状态一律经 TaskService。"""

    def __init__(self, config: Config, task_service: TaskService):
        self.config = config
        self.task_service = task_service
        self._executor = ThreadPoolExecutor(
            max_workers=config.group_concurrency * config.item_concurrency,
            thread_name_prefix="cr-dl",
        )
        self._groups: dict[int, _GroupState] = {}
        self._running_tasks: set[int] = set()
        self._lock = threading.Lock()
        self._active = 0
        self._idle_event = threading.Event()
        self._idle_event.set()

    # ---------------------------------------------------------------- 生命周期

    def start_group(self, group_id: int) -> None:
        """把 group 的全部 WAITING task 提交调度。"""
        with self._lock:
            state = self._groups.setdefault(group_id, _GroupState())
            state.cancelled = False
            state.pause_event.set()
        for task in self.task_service.list_tasks(group_id):
            if task.status in ("WAITING", "PENDING"):
                self._submit_task(group_id, task.id)

    def pause_group(self, group_id: int) -> None:
        self.task_service.pause_group(group_id)
        with self._lock:
            state = self._groups.get(group_id)
            if state:
                state.pause_event.clear()  # 停止派发新 item

    def resume_group(self, group_id: int) -> None:
        self.task_service.resume_group(group_id)
        with self._lock:
            state = self._groups.setdefault(group_id, _GroupState())
            state.pause_event.set()
        for task in self.task_service.list_tasks(group_id):
            if task.status == "WAITING":
                self._submit_task(group_id, task.id)

    def delete_group(self, group_id: int) -> None:
        self.task_service.delete_group(group_id)
        with self._lock:
            state = self._groups.get(group_id)
            if state:
                state.cancelled = True
            self._groups.pop(group_id, None)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=True)

    def wait_idle(self, timeout: float | None = None) -> bool:
        """测试同步点：全部在飞任务完成。"""
        return self._idle_event.wait(timeout)

    # ---------------------------------------------------------------- 内部

    def _submit_task(self, group_id: int, task_id: int) -> None:
        with self._lock:
            if task_id in self._running_tasks:
                return  # 同一 task 不重复派发（防止 pause/resume 双跑）
            self._running_tasks.add(task_id)
            self._active += 1
            self._idle_event.clear()
        self._executor.submit(self._run_task, group_id, task_id)

    def _run_task(self, group_id: int, task_id: int) -> None:
        try:
            try:
                self.task_service.start_task(task_id)
            except Exception:
                return  # 状态已变（如已暂停/已完成），放弃本次派发
            downloader = self.task_service.downloader_factory()
            try:
                for item in self.task_service.get_items(task_id, status="WAITING"):
                    with self._lock:
                        state = self._groups.get(group_id)
                    if state is None or state.cancelled:
                        break
                    state.pause_event.wait()  # 暂停时阻塞出队
                    if state.cancelled:
                        break
                    self._run_item(task_id, item.id, downloader)
            finally:
                downloader.close()
            self.task_service.refresh_group(group_id)
            # 下载完成自动入库（幂等；失败不阻塞下载结果）
            library_service = getattr(self, "library_service", None)
            if library_service is not None:
                try:
                    if self.task_service.get_task(task_id).status == "FINISHED":
                        library_service.ingest_task(task_id)
                except Exception:
                    pass
        finally:
            with self._lock:
                self._running_tasks.discard(task_id)
                self._active -= 1
                if self._active == 0:
                    self._idle_event.set()

    def _run_item(self, task_id: int, item_id: int, downloader) -> None:
        task = self.task_service.get_task(task_id)
        items = self.task_service.get_items(task_id)
        item = next(i for i in items if i.id == item_id)
        if self.task_service.item_exists(task, item.filename):
            self.task_service.skip_item(item_id)
            return
        self.task_service.mark_downloading(item_id)
        job = DownloadJob(
            seq=item.seq,
            url=item.url,
            url_prefix=task.url_prefix,
            ext=item.tried_ext or task.start_ext,
            filename=item.filename,
        )
        result = downloader.fetch_one(job)
        retry_budget = max(0, self.config.max_retry - 1 - item.retry_count)
        for _ in range(retry_budget):
            if result.ok:
                break
            result = downloader.fetch_one(job)
        self.task_service.finish_item(item_id, result)
