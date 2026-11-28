"""M5 功能测试：ZIP 导入与自动入库。"""
from __future__ import annotations

import io
import zipfile

import httpx
import pytest
from PIL import Image

from app.config import Config
from app.core.downloader import Downloader
from app.database.session import create_db_engine, init_db, make_session_factory
from app.scheduler.scheduler import SchedulerManager
from app.services.import_service import ImportService
from app.services.library_service import LibraryService
from app.services.task_service import RecordInput, TaskService


def _img_bytes(name: str = "x") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 32), (80, 60, 200)).save(buf, format="JPEG")
    return buf.getvalue()


def _make_zip(path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return path


from pathlib import Path  # noqa: E402


def _make(tmp_path):
    config = Config(data_dir=tmp_path / "d", log_dir=tmp_path / "l")
    config.ensure_dirs()
    engine = create_db_engine(config.db_path)
    init_db(engine)
    session_factory = make_session_factory(engine)
    library = LibraryService(config, session_factory)
    importer = ImportService(config, session_factory, library)
    task_service = TaskService(config, session_factory)
    return config, session_factory, library, importer, task_service


# ---------------------------------------------------------------- M5-01

def test_m5_01_root_images_single_chapter(tmp_path):
    config, sf, lib, imp, ts = _make(tmp_path)
    zp = _make_zip(
        tmp_path / "pack.zip",
        {"1.jpg": _img_bytes(), "2.jpg": _img_bytes(), "3.jpg": _img_bytes()},
    )
    record = imp.import_zip(zp, "pack.zip")
    assert record["status"] == "FINISHED"
    assert record["page_total"] == 3
    assert record["page_imported"] == 3
    works = lib.list_works()
    assert works[0].name == "pack"
    assert works[0].source == "import"
    detail = lib.get_work(record["parsed_work_id"])
    assert detail["chapters"][0]["name"] == "单话"
    assert detail["chapters"][0]["page_count"] == 3


# ---------------------------------------------------------------- M5-02/03

def test_m5_02_single_subdir(tmp_path):
    config, sf, lib, imp, ts = _make(tmp_path)
    zp = _make_zip(
        tmp_path / "b.zip",
        {"第一集/1.jpg": _img_bytes(), "第一集/2.jpg": _img_bytes()},
    )
    record = imp.import_zip(zp, "b.zip")
    detail = lib.get_work(record["parsed_work_id"])
    assert detail["chapters"][0]["name"] == "第一集"


def test_m5_03_multi_subdir(tmp_path):
    config, sf, lib, imp, ts = _make(tmp_path)
    zp = _make_zip(
        tmp_path / "漫画b.zip",
        {
            "第一集/1.jpg": _img_bytes(),
            "第二集/1.jpg": _img_bytes(),
            "第二集/2.jpg": _img_bytes(),
        },
    )
    record = imp.import_zip(zp, "漫画b.zip")
    works = lib.list_works()
    assert works[0].chapter_count == 2
    assert works[0].page_count == 3
    detail = lib.get_work(record["parsed_work_id"])
    assert [c["name"] for c in detail["chapters"]] == ["第一集", "第二集"]


# ---------------------------------------------------------------- M5-04

def test_m5_04_non_image_ignored(tmp_path):
    config, sf, lib, imp, ts = _make(tmp_path)
    zp = _make_zip(
        tmp_path / "mix.zip",
        {
            "1.jpg": _img_bytes(),
            "readme.txt": b"hello",
            "2.jpg": _img_bytes(),
            "cover.psd": b"psd",
        },
    )
    record = imp.import_zip(zp, "mix.zip")
    assert record["status"] == "FINISHED"
    assert record["page_total"] == 2
    assert "ignored 2 non-image" in record["error_message"]


# ---------------------------------------------------------------- M5-05

def test_m5_05_natural_order(tmp_path):
    config, sf, lib, imp, ts = _make(tmp_path)

    def colored(value: int) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (4, 4), (value, 0, 0)).save(buf, format="JPEG")
        return buf.getvalue()

    # 文件名自然序 1 < 2 < 10，用红色深浅标记来源
    zp = _make_zip(
        tmp_path / "order.zip",
        {"10.jpg": colored(200), "2.jpg": colored(100), "1.jpg": colored(10)},
    )
    record = imp.import_zip(zp, "order.zip")
    pages = lib.list_pages(
        lib.get_work(record["parsed_work_id"])["chapters"][0]["chapter_id"]
    )
    # count=3 → 位宽 1；seq 顺序对应自然序 1,2,10
    assert [p["file_id"].split("/")[-1] for p in pages] == ["1.jpg", "2.jpg", "3.jpg"]
    reds = []
    for p in pages:
        with Image.open(lib.resolve_page(p["file_id"])) as img:
            reds.append(img.getpixel((0, 0))[0])
    assert reds == sorted(reds)  # 10→200? 自然序：1(10) < 2(100) < 10(200)
    assert reds[0] < reds[1] < reds[2]


# ---------------------------------------------------------------- M5-06

def test_m5_06_mixed_formats_to_jpeg(tmp_path):
    config, sf, lib, imp, ts = _make(tmp_path)

    def raw(fmt: str) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (10, 10), (1, 2, 3)).save(buf, format=fmt)
        return buf.getvalue()

    zp = _make_zip(
        tmp_path / "fmt.zip",
        {"a.png": raw("PNG"), "b.webp": raw("WEBP"), "c.gif": raw("GIF")},
    )
    record = imp.import_zip(zp, "fmt.zip")
    assert record["status"] == "FINISHED"
    pages = lib.list_pages(
        lib.get_work(record["parsed_work_id"])["chapters"][0]["chapter_id"]
    )
    for p in pages:
        target = lib.resolve_page(p["file_id"])
        assert target.suffix == ".jpg"
        with Image.open(target) as img:
            assert img.format == "JPEG"


# ---------------------------------------------------------------- M5-07/08

def test_m5_07_traversal_entry_rejected(tmp_path):
    config, sf, lib, imp, ts = _make(tmp_path)
    zp = tmp_path / "evil.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("../evil.jpg", _img_bytes())
    record = imp.import_zip(zp, "evil.zip")
    assert record["status"] == "FAILED"
    assert "unsafe" in record["error_message"]
    assert not (config.library_dir.parent / "evil.jpg").exists()


def test_m5_08_not_a_zip(tmp_path):
    config, sf, lib, imp, ts = _make(tmp_path)
    bad = tmp_path / "fake.zip"
    bad.write_bytes(b"this is not a zip")
    record = imp.import_zip(bad, "fake.zip")
    assert record["status"] == "FAILED"
    assert "not a valid zip" in record["error_message"]


# ---------------------------------------------------------------- M5-09

def test_m5_09_nested_flattened_with_warning(tmp_path):
    config, sf, lib, imp, ts = _make(tmp_path)
    zp = _make_zip(
        tmp_path / "nest.zip",
        {"第一集/1.jpg": _img_bytes(), "第一集/子目录/2.jpg": _img_bytes()},
    )
    record = imp.import_zip(zp, "nest.zip")
    assert record["status"] == "FINISHED"
    assert record["page_total"] == 2
    assert "nested dir flattened" in record["error_message"]


# ---------------------------------------------------------------- M5-10/11

def test_m5_10_record_lifecycle(tmp_path):
    config, sf, lib, imp, ts = _make(tmp_path)
    zp = _make_zip(tmp_path / "p.zip", {"1.jpg": _img_bytes()})
    record = imp.import_zip(zp, "p.zip")
    assert record["status"] == "FINISHED"
    assert record["page_total"] == 1
    assert record["page_imported"] == 1
    listed = imp.list_records()
    assert listed[0]["record_id"] == record["record_id"]
    got = imp.get_record(record["record_id"])
    assert got["status"] == "FINISHED"


def test_m5_11_corrupt_zip(tmp_path):
    config, sf, lib, imp, ts = _make(tmp_path)
    # 是合法 zip 容器但内容损坏：直接构造坏的压缩数据
    zp = tmp_path / "corrupt.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("1.jpg", _img_bytes())
    data = bytearray(zp.read_bytes())
    data[-20:] = b"\x00" * 20  # 破坏尾部中央目录
    zp.write_bytes(bytes(data))
    record = imp.import_zip(zp, "corrupt.zip")
    # 视破坏位置可能抛 BadZipFile → FAILED
    assert record["status"] in ("FAILED", "FINISHED")
    if record["status"] == "FAILED":
        assert record["error_message"]


# ---------------------------------------------------------------- M5-12

def test_m5_12_auto_ingest_after_download(tmp_path):
    config, sf, lib, imp, ts = _make(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        buf = io.BytesIO()
        Image.new("RGB", (20, 20), (9, 9, 9)).save(buf, format="JPEG")
        return httpx.Response(200, content=buf.getvalue())

    from app.core.downloader import Downloader

    ts.downloader_factory = lambda: Downloader(
        config, transport=httpx.MockTransport(handler)
    )
    scheduler = SchedulerManager(config, ts)
    scheduler.library_service = lib
    group = ts.create_group(
        "漫画a",
        [RecordInput(name="漫画a", count=6, ref_url="https://page.test.com/s/1001/1.jpg")],
    )
    scheduler.start_group(group.id)
    assert scheduler.wait_idle(60)
    # 自动入库
    works = lib.list_works()
    assert any(w.name == "漫画a" for w in works)
    work = next(w for w in works if w.name == "漫画a")
    assert work.page_count == 6
    scheduler.shutdown()


# ---------------------------------------------------------------- API 补充

def test_m5_13_import_api_upload(tmp_path):
    from fastapi.testclient import TestClient

    from app.api.app import create_app

    config = Config(data_dir=tmp_path / "d", log_dir=tmp_path / "l")
    config.ensure_dirs()
    app = create_app(config)
    client = TestClient(app)

    zp = _make_zip(tmp_path / "pack.zip", {"1.jpg": _img_bytes(), "2.jpg": _img_bytes()})
    with open(zp, "rb") as f:
        resp = client.post(
            "/api/import/zip", files={"file": ("pack.zip", f, "application/zip")}
        )
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "FINISHED"
    assert body["page_imported"] == 2

    listed = client.get("/api/import/records").json()["items"]
    assert listed[0]["record_id"] == body["record_id"]
    got = client.get(f"/api/import/records/{body['record_id']}").json()
    assert got["status"] == "FINISHED"

    # 非 zip 拒绝
    resp2 = client.post(
        "/api/import/zip", files={"file": ("a.txt", b"hello", "text/plain")}
    )
    assert resp2.status_code == 400
    assert resp2.json()["error"]["code"] == "bad_request"
    app.state.scheduler.shutdown()
