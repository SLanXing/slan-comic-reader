"""M3 功能测试：TaskService + SchedulerManager（MockTransport 假站点）。"""
from __future__ import annotations

import io
import threading

import httpx
import pytest
from PIL import Image

from app.config import Config
from app.core.downloader import Downloader
from app.database.session import (
    RepositoryError,
    create_db_engine,
    init_db,
    make_session_factory,
    session_scope,
    reset_active_to_waiting,
)
from app.scheduler.scheduler import SchedulerManager
from app.services.task_service import RecordInput, TaskService


def _img() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (6, 6), (10, 120, 200)).save(buf, format="JPEG")
    return buf.getvalue()


def _make(tmp_path, handler, **cfg_kw):
    config = Config(
        data_dir=tmp_path / "d",
        log_dir=tmp_path / "l",
        group_concurrency=2,
        item_concurrency=3,
        max_retry=cfg_kw.pop("max_retry", 3),
        **cfg_kw,
    )
    config.ensure_dirs()
    engine = create_db_engine(config.db_path)
    init_db(engine)
    session_factory = make_session_factory(engine)
    service = TaskService(
        config,
        session_factory,
        downloader_factory=lambda: Downloader(
            config, transport=httpx.MockTransport(handler)
        ),
    )
    scheduler = SchedulerManager(config, service)
    return config, service, scheduler


REC1 = RecordInput(name="漫画a", count=200, ref_url="https://page.test.com/s/1001/1.jpg")
REC2 = [
    RecordInput(
        name="第一集",
        count=130,
        ref_url="https://page.test.com/s/2001/1.webp",
        parent_dir="漫画b",
    ),
    RecordInput(
        name="第二集",
        count=130,
        ref_url="https://page.test.com/s/2002/1.jpg",
        parent_dir="漫画b",
    ),
]


# ---------------------------------------------------------------- M3-01/02/03

def test_m3_01_create_case1(tmp_path):
    def handler(request):
        return httpx.Response(200, content=_img())

    config, service, scheduler = _make(tmp_path, handler)
    group = service.create_group("漫画a", [REC1])
    tasks = service.list_tasks(group.id)
    assert group.status == "WAITING"
    items = service.get_items(tasks[0].id)
    assert len(items) == 200
    assert all(i.status == "WAITING" for i in items)
    scheduler.shutdown()


def test_m3_02_create_case2_dirs(tmp_path):
    def handler(request):
        return httpx.Response(200, content=_img())

    config, service, scheduler = _make(tmp_path, handler)
    group = service.create_group("漫画b", REC2)
    tasks = service.list_tasks(group.id)
    assert [t.save_path for t in tasks] == ["漫画b/第一集", "漫画b/第二集"]
    assert all(t.parent_dir == "漫画b" for t in tasks)
    scheduler.shutdown()


def test_m3_03_create_validation(tmp_path):
    def handler(request):
        return httpx.Response(200, content=_img())

    config, service, scheduler = _make(tmp_path, handler)
    with pytest.raises(RepositoryError) as e:
        service.create_group("x", [RecordInput(name="a", count=0, ref_url="https://x/1.jpg")])
    assert e.value.code == "bad_request"
    with pytest.raises(RepositoryError):
        service.create_group("x", [RecordInput(name="a", count=5, ref_url="no-slash")])
    with pytest.raises(RepositoryError):
        service.create_group(
            "x", [RecordInput(name="../evil", count=5, ref_url="https://x/1.jpg")]
        )
    with pytest.raises(RepositoryError):
        service.create_group(
            "x",
            [
                RecordInput(
                    name="ok", count=5, ref_url="https://x/1.jpg", parent_dir="../etc"
                )
            ],
        )
    scheduler.shutdown()


# ---------------------------------------------------------------- M3-04

def test_m3_04_run_case1_to_finish(tmp_path):
    def handler(request):
        return httpx.Response(200, content=_img())

    config, service, scheduler = _make(tmp_path, handler)
    group = service.create_group("漫画a", [REC1])
    scheduler.start_group(group.id)
    assert scheduler.wait_idle(60)
    tasks = service.list_tasks(group.id)
    assert tasks[0].status == "FINISHED"
    assert service.get_group(group.id).status == "FINISHED"
    out = tmp_path / "d" / "library" / "漫画a"
    files = sorted(p.name for p in out.iterdir())
    assert files[0] == "001.jpg" and files[-1] == "200.jpg" and len(files) == 200
    scheduler.shutdown()


# ---------------------------------------------------------------- M3-05

def test_m3_05_ext_fallback_recorded(tmp_path):
    calls: list[str] = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path.endswith(".webp"):
            return httpx.Response(404)
        return httpx.Response(200, content=_img())

    config, service, scheduler = _make(tmp_path, handler)
    group = service.create_group(
        "漫画b", REC2[:1]  # 仅第一集 webp 起点
    )
    scheduler.start_group(group.id)
    assert scheduler.wait_idle(60)
    task = service.list_tasks(group.id)[0]
    items = service.get_items(task.id)
    # webp→404→jpg 命中
    assert all(i.status == "SUCCESS" for i in items)
    assert items[0].tried_ext == "jpg"
    scheduler.shutdown()


# ---------------------------------------------------------------- M3-06

def test_m3_06_failure_then_retry(tmp_path):
    state = {"fail": True}

    def handler(request):
        if state["fail"] and request.url.path.endswith("5.jpg"):
            return httpx.Response(500)
        return httpx.Response(200, content=_img())

    config, service, scheduler = _make(tmp_path, handler)
    group = service.create_group(
        "小集", [RecordInput(name="小集", count=5, ref_url="https://page.test.com/s/3001/1.jpg")]
    )
    scheduler.start_group(group.id)
    assert scheduler.wait_idle(60)
    task = service.list_tasks(group.id)[0]
    items = service.get_items(task.id)
    failed = [i for i in items if i.status == "FAILED"]
    assert len(failed) == 1
    assert "500" in failed[0].error_message
    assert service.get_group(group.id).status == "FAILED"

    state["fail"] = False
    service.retry_task(task.id)
    scheduler.start_group(group.id)
    assert scheduler.wait_idle(60)
    assert service.get_task(task.id).status == "FINISHED"
    scheduler.shutdown()


# ---------------------------------------------------------------- M3-07

def test_m3_07_skip_existing(tmp_path):
    def handler(request):
        return httpx.Response(200, content=_img())

    config, service, scheduler = _make(tmp_path, handler)
    # 预置一个已存在文件
    dest_dir = tmp_path / "d" / "library" / "漫画a"
    dest_dir.mkdir(parents=True)
    (dest_dir / "001.jpg").write_bytes(b"old")
    group = service.create_group("漫画a", [REC1])
    scheduler.start_group(group.id)
    assert scheduler.wait_idle(60)
    items = service.get_items(service.list_tasks(group.id)[0].id)
    assert items[0].status == "SKIPPED"
    assert (dest_dir / "001.jpg").read_bytes() == b"old"  # 不重写
    assert items[1].status == "SUCCESS"
    scheduler.shutdown()


# ---------------------------------------------------------------- M3-08

def test_m3_08_pause_resume(tmp_path):
    gate = threading.Event()

    def handler(request):
        gate.wait(30)  # 拖慢下载，制造暂停窗口
        return httpx.Response(200, content=_img())

    config, service, scheduler = _make(tmp_path, handler)
    group = service.create_group("漫画a", [REC1])
    scheduler.start_group(group.id)
    scheduler.pause_group(group.id)
    assert service.get_group(group.id).status == "PAUSED"
    gate.set()
    scheduler.resume_group(group.id)
    scheduler.start_group(group.id)
    assert scheduler.wait_idle(60)
    assert service.get_group(group.id).status == "FINISHED"
    scheduler.shutdown()


def _wait_status(service, task_id: int, status: str, timeout: float = 10.0) -> bool:
    import time

    deadline = time.time() + timeout
    while time.time() < deadline:
        if service.get_task(task_id).status == status:
            return True
        time.sleep(0.02)
    return False


# ---------------------------------------------------------------- M3-09

def test_m3_09_delete_guard_and_cascade(tmp_path):
    gate = threading.Event()

    def handler(request):
        gate.wait(30)
        return httpx.Response(200, content=_img())

    config, service, scheduler = _make(tmp_path, handler)
    group = service.create_group("漫画a", [REC1])
    task = service.list_tasks(group.id)[0]
    scheduler.start_group(group.id)
    assert _wait_status(service, task.id, "RUNNING")  # 等调度真正开跑
    # 正在跑，不允许删
    with pytest.raises(RepositoryError) as e:
        service.delete_group(group.id)
    assert e.value.code == "conflict"
    gate.set()
    assert scheduler.wait_idle(60)

    group2 = service.create_group(
        "小集", [RecordInput(name="小集", count=3, ref_url="https://page.test.com/s/3001/1.jpg")]
    )
    scheduler.pause_group(group2.id)
    service.delete_group(group2.id)
    with pytest.raises(RepositoryError):
        service.get_group(group2.id)
    scheduler.shutdown()


# ---------------------------------------------------------------- M3-10

def test_m3_10_crash_recovery_reset(tmp_path):
    def handler(request):
        return httpx.Response(200, content=_img())

    config, service, scheduler = _make(tmp_path, handler)
    group = service.create_group("漫画a", [REC1])
    task = service.list_tasks(group.id)[0]
    service.start_task(task.id)
    service.mark_downloading(service.get_items(task.id)[0].id)
    with session_scope(service.session_factory) as session:
        changed = reset_active_to_waiting(session)
    assert changed == 2
    assert service.get_task(task.id).status == "WAITING"
    assert service.get_items(task.id)[0].status == "WAITING"
    scheduler.shutdown()
