"""M1 功能测试：配置 / Entity / Repository / 恢复。"""
from __future__ import annotations

import pytest

from app.config import Config
from app.database.repositories.download_repository import (
    DownloadRepository,
    TaskCreate,
    build_filename,
)
from app.database.repositories.import_repository import ImportRepository
from app.database.repositories.library_repository import LibraryRepository
from app.database.session import RepositoryError

# ---------------------------------------------------------------- 情况①②数据

CASE1 = TaskCreate(
    name="漫画a",
    url_prefix="https://page.test.com/s/1001/",
    start_index=1,
    start_ext="jpg",
    count=200,
    save_path="漫画a",
)

CASE2_TASKS = [
    TaskCreate(
        name="第一集",
        url_prefix="https://page.test.com/s/2001/",
        start_index=1,
        start_ext="webp",
        count=130,
        save_path="漫画b/第一集",
        parent_dir="漫画b",
    ),
    TaskCreate(
        name="第二集",
        url_prefix="https://page.test.com/s/2002/",
        start_index=1,
        start_ext="jpg",
        count=130,
        save_path="漫画b/第二集",
        parent_dir="漫画b",
    ),
]


# ---------------------------------------------------------------- M1-01

def test_m1_01_entities_crud(session):
    repo = DownloadRepository(session)
    group = repo.create_group("测试组", [CASE1])
    assert group.id is not None
    assert repo.get_group(group.id).name == "测试组"
    assert len(repo.list_groups()) == 1

    lib = LibraryRepository(session)
    work = lib.create_work("作品", "作品")
    chapter = lib.create_chapter(work.id, "第一话", "作品/第一话", sort_order=1)
    page = lib.add_page(chapter.id, 1, "file-1")
    assert page.seq == 1
    assert lib.list_pages(chapter.id)[0].file_id == "file-1"

    imp = ImportRepository(session)
    record = imp.create_record("a.zip")
    assert imp.get_record(record.id).status == "PENDING"


# ---------------------------------------------------------------- M1-02

def test_m1_02_case1_items_expanded(session):
    repo = DownloadRepository(session)
    group = repo.create_group("漫画a", [CASE1])
    tasks = repo.list_tasks(group.id)
    assert len(tasks) == 1
    items = repo.get_items(tasks[0].id)
    assert len(items) == 200
    assert items[0].seq == 1
    assert items[0].url == "https://page.test.com/s/1001/1.jpg"
    assert items[0].filename == "001.jpg"
    assert items[-1].seq == 200
    assert items[-1].url == "https://page.test.com/s/1001/200.jpg"
    assert items[-1].filename == "200.jpg"
    assert all(i.status == "WAITING" for i in items)


# ---------------------------------------------------------------- M1-03

def test_m1_03_case2_two_level_dirs(session):
    repo = DownloadRepository(session)
    group = repo.create_group("漫画b", CASE2_TASKS)
    tasks = repo.list_tasks(group.id)
    assert [t.name for t in tasks] == ["第一集", "第二集"]
    assert all(t.parent_dir == "漫画b" for t in tasks)
    assert tasks[0].save_path == "漫画b/第一集"
    assert tasks[1].save_path == "漫画b/第二集"
    assert tasks[0].start_ext == "webp"
    items = repo.get_items(tasks[0].id)
    assert len(items) == 130
    assert items[0].url == "https://page.test.com/s/2001/1.webp"
    assert items[0].filename == "001.jpg"


# ---------------------------------------------------------------- M1-04

def test_m1_04_item_unique_seq(session):
    repo = DownloadRepository(session)
    group = repo.create_group("漫画a", [CASE1])
    task = repo.list_tasks(group.id)[0]
    from app.database.entities import DownloadItem

    session.add(DownloadItem(task_id=task.id, seq=1, url="x", filename="001.jpg"))
    with pytest.raises(Exception):
        session.flush()
    session.rollback()


# ---------------------------------------------------------------- M1-05

def test_m1_05_update_group_stats(session):
    repo = DownloadRepository(session)
    group = repo.create_group("漫画b", CASE2_TASKS)
    t1, t2 = repo.list_tasks(group.id)
    repo.update_task(t1.id, status="FINISHED")
    repo.update_task(t2.id, status="FAILED")
    g = repo.update_group_stats(group.id)
    assert g.total_task_count == 2
    assert g.finished_task_count == 1
    assert g.failed_task_count == 1
    assert g.status == "FAILED"

    repo.update_task(t2.id, status="RUNNING")
    assert repo.update_group_stats(group.id).status == "RUNNING"

    repo.update_task(t2.id, status="FINISHED")
    assert repo.update_group_stats(group.id).status == "FINISHED"


# ---------------------------------------------------------------- M1-06

def test_m1_06_delete_group_cascade_and_guard(session):
    repo = DownloadRepository(session)
    group = repo.create_group("漫画a", [CASE1])
    task = repo.list_tasks(group.id)[0]
    repo.update_task(task.id, status="RUNNING")
    with pytest.raises(RepositoryError) as exc:
        repo.delete_group(group.id)
    assert exc.value.code == "conflict"

    repo.update_task(task.id, status="PAUSED")
    repo.delete_group(group.id)
    assert repo.list_groups() == []
    assert session.query(type(task)).count() == 0  # 级联删除


# ---------------------------------------------------------------- M1-07

def test_m1_07_reset_active_to_waiting(session):
    repo = DownloadRepository(session)
    group = repo.create_group("漫画a", [CASE1])
    task = repo.list_tasks(group.id)[0]
    items = repo.get_items(task.id)
    repo.update_task(task.id, status="RUNNING")
    repo.update_item(items[0].id, status="DOWNLOADING")
    repo.update_item(items[1].id, status="SUCCESS")

    changed = repo.reset_active_to_waiting()
    assert changed == 2
    assert repo.get_task(task.id).status == "WAITING"
    assert repo.get_item(items[0].id).status == "WAITING"
    assert repo.get_item(items[1].id).status == "SUCCESS"


# ---------------------------------------------------------------- M1-08

def test_m1_08_library_counts(session):
    lib = LibraryRepository(session)
    work = lib.create_work("漫画b", "漫画b")
    c1 = lib.create_chapter(work.id, "第一集", "漫画b/第一集", 1)
    c2 = lib.create_chapter(work.id, "第二集", "漫画b/第二集", 2)
    for seq in range(1, 4):
        lib.add_page(c1.id, seq, f"f-{seq}")
    lib.add_page(c2.id, 1, "f-b1")
    work = lib.update_counts(work.id)
    assert work.chapter_count == 2
    assert work.page_count == 4
    assert lib.get_chapter(c1.id).page_count == 3


# ---------------------------------------------------------------- M1-09

def test_m1_09_progress_upsert_and_latest(session):
    lib = LibraryRepository(session)
    work = lib.create_work("漫画a", "漫画a")
    chapter = lib.create_chapter(work.id, "漫画a", "漫画a", 1)
    lib.set_progress(chapter.id, 5)
    lib.set_progress(chapter.id, 12)
    assert session.query(type(lib.get_progress(chapter.id))).count() == 1
    assert lib.get_progress(chapter.id).last_page_seq == 12

    chapter2 = lib.create_chapter(work.id, "第二话", "漫画a/第二话", 2)
    lib.set_progress(chapter2.id, 3)
    latest = lib.latest_progress()
    assert latest.chapter_id == chapter2.id


# ---------------------------------------------------------------- M1-10

def test_m1_10_import_record_lifecycle(session):
    imp = ImportRepository(session)
    record = imp.create_record("pack.zip")
    imp.update_record(record.id, status="RUNNING", page_total=10)
    imp.update_record(record.id, status="FINISHED", page_imported=10)
    got = imp.get_record(record.id)
    assert got.status == "FINISHED"
    assert got.page_total == 10
    assert got.page_imported == 10
    assert imp.list_records()[0].id == record.id


# ---------------------------------------------------------------- M1-11

def test_m1_11_config_load(monkeypatch, tmp_path):
    monkeypatch.setenv("PLAP_APP_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("PLAP_APP_LOG_DIR", str(tmp_path / "l"))
    monkeypatch.setenv("CR_GROUP_CONCURRENCY", "5")
    monkeypatch.setenv("CR_PROXY", "http://127.0.0.1:10808")
    cfg = Config.load()
    assert cfg.group_concurrency == 5
    assert cfg.proxy == "http://127.0.0.1:10808"
    assert cfg.db_path.parent == tmp_path / "d"
    assert cfg.library_dir.is_dir()
    assert cfg.upload_dir.is_dir()

    monkeypatch.setenv("CR_GROUP_CONCURRENCY", "999")
    with pytest.raises(ValueError):
        Config.load()


def test_m1_11b_build_filename_width():
    assert build_filename(1, 200) == "001.jpg"
    assert build_filename(200, 200) == "200.jpg"
    assert build_filename(1, 130) == "001.jpg"
