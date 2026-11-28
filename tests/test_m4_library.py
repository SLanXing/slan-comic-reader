"""M4 功能测试：LibraryService / ReadService。"""
from __future__ import annotations

import io

import pytest
from PIL import Image

from app.config import Config
from app.database.session import (
    RepositoryError,
    create_db_engine,
    init_db,
    make_session_factory,
)
from app.services.library_service import LibraryService
from app.services.read_service import ReadService
from app.services.task_service import RecordInput, TaskService


def _write_pages(root, rel: str, count: int, start: int = 1):
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    for i in range(start, start + count):
        buf = io.BytesIO()
        Image.new("RGB", (40, 60), (i % 255, 40, 90)).save(buf, format="JPEG")
        (d / f"{str(i).zfill(len(str(count)))}.jpg").write_bytes(buf.getvalue())


def _make(tmp_path):
    config = Config(data_dir=tmp_path / "d", log_dir=tmp_path / "l")
    config.ensure_dirs()
    engine = create_db_engine(config.db_path)
    init_db(engine)
    session_factory = make_session_factory(engine)
    task_service = TaskService(config, session_factory)
    library = LibraryService(config, session_factory)
    read = ReadService(session_factory)
    return config, task_service, library, read


# ---------------------------------------------------------------- M4-01

def test_m4_01_ingest_case1(tmp_path):
    config, ts, lib, read = _make(tmp_path)
    group = ts.create_group(
        "漫画a",
        [RecordInput(name="漫画a", count=200, ref_url="https://page.test.com/s/1001/1.jpg")],
    )
    task = ts.list_tasks(group.id)[0]
    _write_pages(config.library_dir, "漫画a", 200)
    result = lib.ingest_task(task.id)
    assert result["page_count"] == 200
    works = lib.list_works()
    assert len(works) == 1
    assert works[0].name == "漫画a"
    assert works[0].chapter_count == 1
    assert works[0].page_count == 200
    pages = lib.list_pages(result["chapter_id"])
    assert pages[0]["file_id"] == "漫画a/001.jpg"
    assert pages[0]["width"] == 40
    assert pages[-1]["seq"] == 200


# ---------------------------------------------------------------- M4-02

def test_m4_02_ingest_case2_two_chapters(tmp_path):
    config, ts, lib, read = _make(tmp_path)
    group = ts.create_group(
        "漫画b",
        [
            RecordInput(
                name="第一集", count=130,
                ref_url="https://page.test.com/s/2001/1.webp", parent_dir="漫画b",
            ),
            RecordInput(
                name="第二集", count=130,
                ref_url="https://page.test.com/s/2002/1.jpg", parent_dir="漫画b",
            ),
        ],
    )
    t1, t2 = ts.list_tasks(group.id)
    _write_pages(config.library_dir, "漫画b/第一集", 130)
    _write_pages(config.library_dir, "漫画b/第二集", 130)
    r1 = lib.ingest_task(t1.id)
    r2 = lib.ingest_task(t2.id)
    assert r1["work_id"] == r2["work_id"]
    works = lib.list_works()
    assert works[0].chapter_count == 2
    assert works[0].page_count == 260
    detail = lib.get_work(r1["work_id"])
    assert [c["name"] for c in detail["chapters"]] == ["第一集", "第二集"]


# ---------------------------------------------------------------- M4-03

def test_m4_03_ingest_idempotent(tmp_path):
    config, ts, lib, read = _make(tmp_path)
    group = ts.create_group(
        "漫画a",
        [RecordInput(name="漫画a", count=5, ref_url="https://page.test.com/s/1001/1.jpg")],
    )
    task = ts.list_tasks(group.id)[0]
    _write_pages(config.library_dir, "漫画a", 5)
    r1 = lib.ingest_task(task.id)
    r2 = lib.ingest_task(task.id)
    works = lib.list_works()
    assert works[0].chapter_count == 1
    assert works[0].page_count == 5
    detail = lib.get_work(r1["work_id"])
    assert len(detail["chapters"]) == 1
    assert detail["chapters"][0]["page_count"] == 5  # 不重复 page


# ---------------------------------------------------------------- M4-04

def test_m4_04_cover_generated(tmp_path):
    config, ts, lib, read = _make(tmp_path)
    group = ts.create_group(
        "漫画a",
        [RecordInput(name="漫画a", count=5, ref_url="https://page.test.com/s/1001/1.jpg")],
    )
    task = ts.list_tasks(group.id)[0]
    _write_pages(config.library_dir, "漫画a", 5)
    result = lib.ingest_task(task.id)
    cover = config.library_dir / f".covers/{result['work_id']}.jpg"
    assert cover.is_file()
    with Image.open(cover) as img:
        assert img.width == 480


# ---------------------------------------------------------------- M4-05/06

def test_m4_05_progress_summary(tmp_path):
    config, ts, lib, read = _make(tmp_path)
    group = ts.create_group(
        "漫画b",
        [
            RecordInput(name="第一集", count=30, ref_url="https://x/1.jpg", parent_dir="漫画b"),
            RecordInput(name="第二集", count=30, ref_url="https://y/1.jpg", parent_dir="漫画b"),
        ],
    )
    t1, t2 = ts.list_tasks(group.id)
    _write_pages(config.library_dir, "漫画b/第一集", 30)
    _write_pages(config.library_dir, "漫画b/第二集", 30)
    r1 = lib.ingest_task(t1.id)
    r2 = lib.ingest_task(t2.id)
    read.set_progress(r1["chapter_id"], 12)
    works = lib.list_works()
    assert works[0].progress is not None
    assert works[0].progress.chapter_name == "第一集"
    assert works[0].progress.last_page_seq == 12

    read.set_progress(r1["chapter_id"], 30)  # 读完
    detail = lib.get_work(r1["work_id"])
    c1 = next(c for c in detail["chapters"] if c["chapter_id"] == r1["chapter_id"])
    assert c1["is_finished"] is True
    c2 = next(c for c in detail["chapters"] if c["chapter_id"] == r2["chapter_id"])
    assert c2["is_finished"] is False


# ---------------------------------------------------------------- M4-07

def test_m4_07_traversal_rejected(tmp_path):
    config, ts, lib, read = _make(tmp_path)
    with pytest.raises(RepositoryError) as e:
        lib.resolve_page("../etc/passwd")
    assert e.value.code == "bad_request"
    with pytest.raises(RepositoryError):
        lib.resolve_page("/etc/passwd")
    with pytest.raises(RepositoryError) as e2:
        lib.resolve_page("missing/001.jpg")
    assert e2.value.code == "not_found"


# ---------------------------------------------------------------- M4-08

def test_m4_08_delete_cascade(tmp_path):
    config, ts, lib, read = _make(tmp_path)
    group = ts.create_group(
        "漫画a",
        [RecordInput(name="漫画a", count=5, ref_url="https://page.test.com/s/1001/1.jpg")],
    )
    task = ts.list_tasks(group.id)[0]
    _write_pages(config.library_dir, "漫画a", 5)
    result = lib.ingest_task(task.id)
    lib.delete_chapter(result["chapter_id"])
    assert lib.get_work(result["work_id"])["chapter_count"] == 0
    lib.delete_work(result["work_id"])
    with pytest.raises(RepositoryError):
        lib.get_work(result["work_id"])
    assert (config.library_dir / "漫画a/1.jpg").is_file()  # 文件保留（count=5 → 位宽 1）


# ---------------------------------------------------------------- M4-09

def test_m4_09_natural_key(tmp_path):
    config, ts, lib, read = _make(tmp_path)
    group = ts.create_group(
        "漫画a",
        [RecordInput(name="漫画a", count=10, ref_url="https://page.test.com/s/1001/1.jpg")],
    )
    task = ts.list_tasks(group.id)[0]
    _write_pages(config.library_dir, "漫画a", 10)  # 001..010 零填充
    # 再放一个非零填充命名集合验证自然序
    from app.core.file_handler import natural_key

    d = config.library_dir / "乱序"
    d.mkdir()
    for n in ("10.jpg", "2.jpg", "1.jpg"):
        buf = io.BytesIO()
        Image.new("RGB", (4, 4)).save(buf, format="JPEG")
        (d / n).write_bytes(buf.getvalue())
    import os

    rels = sorted(os.listdir(d), key=natural_key)
    assert rels == ["1.jpg", "2.jpg", "10.jpg"]


# ---------------------------------------------------------------- M4-10/11

def test_m4_10_progress_monotonic_and_reset(tmp_path):
    config, ts, lib, read = _make(tmp_path)
    group = ts.create_group(
        "漫画a",
        [RecordInput(name="漫画a", count=5, ref_url="https://page.test.com/s/1001/1.jpg")],
    )
    task = ts.list_tasks(group.id)[0]
    _write_pages(config.library_dir, "漫画a", 5)
    result = lib.ingest_task(task.id)
    cid = result["chapter_id"]
    read.set_progress(cid, 4)
    read.set_progress(cid, 2)  # 回退被忽略
    assert read.get_progress(cid)["last_page_seq"] == 4
    read.reset_progress(cid)
    assert read.get_progress(cid)["last_page_seq"] == 1


def test_m4_11_continue_reading(tmp_path):
    config, ts, lib, read = _make(tmp_path)
    assert read.continue_reading() is None
    group = ts.create_group(
        "漫画b",
        [RecordInput(name="第一集", count=30, ref_url="https://x/1.jpg", parent_dir="漫画b")],
    )
    task = ts.list_tasks(group.id)[0]
    _write_pages(config.library_dir, "漫画b/第一集", 30)
    result = lib.ingest_task(task.id)
    read.set_progress(result["chapter_id"], 12)
    cont = read.continue_reading()
    assert cont["work_name"] == "漫画b"
    assert cont["chapter_name"] == "第一集"
    assert cont["last_page_seq"] == 12
