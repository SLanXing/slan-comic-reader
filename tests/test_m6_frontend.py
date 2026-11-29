"""M6 功能测试：前端页面结构与 API 流程契约。"""
from __future__ import annotations

import io
import zipfile

from fastapi.testclient import TestClient
from PIL import Image

from app.api.app import create_app
from app.config import Config
from app.services.task_service import RecordInput


def _img() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 32), (120, 40, 40)).save(buf, format="JPEG")
    return buf.getvalue()


def _make_zip(path) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("1.jpg", _img())
        zf.writestr("2.jpg", _img())


def _client(tmp_path):
    config = Config(data_dir=tmp_path / "d", log_dir=tmp_path / "l")
    config.ensure_dirs()
    app = create_app(config)
    client = TestClient(app)
    return client, app, config


def _build_library(app, config):
    """建库：漫画b 两章 + 阅读进度。"""
    ts = app.state.task_service
    lib = app.state.library_service
    read = app.state.read_service
    group = ts.create_group(
        "漫画b",
        [
            RecordInput(name="第一集", count=5, ref_url="https://x/1.jpg", parent_dir="漫画b"),
            RecordInput(name="第二集", count=5, ref_url="https://y/1.jpg", parent_dir="漫画b"),
        ],
    )
    t1, t2 = ts.list_tasks(group.id)
    for rel in ("漫画b/第一集", "漫画b/第二集"):
        d = config.library_dir / rel
        d.mkdir(parents=True, exist_ok=True)
        for i in range(1, 6):
            (d / f"{i}.jpg").write_bytes(_img())
    r1 = lib.ingest_task(t1.id)
    lib.ingest_task(t2.id)
    read.set_progress(r1["chapter_id"], 3)
    return r1


# ---------------------------------------------------------------- M6-01

def test_m6_01_pages_reachable(tmp_path):
    client, app, config = _client(tmp_path)
    for url in ("/", "/index.html", "/work.html", "/reader.html", "/download.html"):
        resp = client.get(url)
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/html")
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M6-02~05

def test_m6_02_index_structure(tmp_path):
    client, app, config = _client(tmp_path)
    html = client.get("/index.html").text
    assert 'id="work-grid"' in html
    assert "继续阅读" in html
    assert "api/library/works" in html
    app.state.scheduler.shutdown()


def test_m6_03_work_structure(tmp_path):
    client, app, config = _client(tmp_path)
    html = client.get("/work.html").text
    assert 'id="chapter-list"' in html
    assert "删除章节" in html
    assert "删除作品" in html
    app.state.scheduler.shutdown()


def test_m6_04_reader_structure(tmp_path):
    client, app, config = _client(tmp_path)
    html = client.get("/reader.html").text
    for needle in ('id="reader-img"', 'id="page-input"', 'id="btn-prev"', 'id="btn-next"'):
        assert needle in html
    assert "ArrowLeft" in html and "ArrowRight" in html  # 键盘翻页
    app.state.scheduler.shutdown()


def test_m6_05_download_structure(tmp_path):
    client, app, config = _client(tmp_path)
    html = client.get("/download.html").text
    for needle in ('id="record-rows"', 'id="group-list"', 'id="zip-file"', 'id="history-list"'):
        assert needle in html
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M6-06

def test_m6_06_api_endpoint_refs(tmp_path):
    client, app, config = _client(tmp_path)
    idx = client.get("/index.html").text
    assert "api/library/works" in idx
    reader = client.get("/reader.html").text
    assert "api/read/progress/" in reader
    assert "api/library/chapters/" in reader
    dl = client.get("/download.html").text
    assert "api/download/groups" in dl
    assert "api/download/records" in dl
    assert "api/import/zip" in dl
    assert "api/download/tasks/" in dl
    work = client.get("/work.html").text
    assert "api/library/works/" in work
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M6-07~10

def test_m6_07_shelf_data_contract(tmp_path):
    client, app, config = _client(tmp_path)
    _build_library(app, config)
    items = client.get("/api/library/works").json()["items"]
    assert items
    w = items[0]
    for key in ("work_id", "name", "cover_url", "chapter_count", "page_count", "source", "progress"):
        assert key in w
    assert w["progress"]["last_page_seq"] == 3
    app.state.scheduler.shutdown()


def test_m6_08_work_detail_contract(tmp_path):
    client, app, config = _client(tmp_path)
    r1 = _build_library(app, config)
    w = client.get(f"/api/library/works/{r1['work_id']}").json()
    c = w["chapters"][0]
    for key in ("chapter_id", "name", "page_count", "cover_url", "is_finished", "last_page_seq"):
        assert key in c
    app.state.scheduler.shutdown()


def test_m6_09_reader_data_contract(tmp_path):
    client, app, config = _client(tmp_path)
    r1 = _build_library(app, config)
    pages = client.get(f"/api/library/chapters/{r1['chapter_id']}/pages").json()["items"]
    p = pages[0]
    for key in ("seq", "file_id", "width", "height"):
        assert key in p
    resp = client.get(f"/api/library/pages/{p['file_id']}")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/jpeg")
    app.state.scheduler.shutdown()


def test_m6_10_progress_flow_contract(tmp_path):
    client, app, config = _client(tmp_path)
    r1 = _build_library(app, config)
    cid = r1["chapter_id"]
    client.put(f"/api/read/progress/{cid}", json={"last_page_seq": 4})
    assert client.get(f"/api/read/progress/{cid}").json()["last_page_seq"] == 4
    cont = client.get("/api/read/continue").json()
    assert cont["chapter_id"] == cid
    assert cont["last_page_seq"] == 4
    assert "work_id" in cont and "work_name" in cont
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M6-11/12

def test_m6_11_download_flow_contract(tmp_path):
    import httpx

    from app.core.downloader import Downloader

    client, app, config = _client(tmp_path)
    app.state.task_service.downloader_factory = lambda: Downloader(
        config, transport=httpx.MockTransport(lambda r: httpx.Response(200, content=_img()))
    )
    # 情况① payload（前端表单同构）
    case1 = {
        "name": "漫画a",
        "records": [
            {"name": "漫画a", "count": 3, "ref_url": "https://page.test.com/s/1001/1.jpg", "parent_dir": ""}
        ],
    }
    resp = client.post("/api/download/groups", json=case1)
    assert resp.status_code == 201
    gid = resp.json()["group_id"]
    # 情况② payload
    case2 = {
        "name": "漫画b",
        "records": [
            {"name": "第一集", "count": 3, "ref_url": "https://page.test.com/s/2001/1.webp", "parent_dir": "漫画b"},
            {"name": "第二集", "count": 3, "ref_url": "https://page.test.com/s/2002/1.jpg", "parent_dir": "漫画b"},
        ],
    }
    assert client.post("/api/download/groups", json=case2).status_code == 201
    assert len(client.get("/api/download/groups").json()["items"]) == 2
    assert client.post(f"/api/download/groups/{gid}/pause").status_code == 200
    assert client.post(f"/api/download/groups/{gid}/resume").status_code == 200
    app.state.scheduler.wait_idle(30)  # resume 自动开跑，等完成再删
    assert client.delete(f"/api/download/groups/{gid}").status_code == 204
    records = client.get("/api/download/records").json()["items"]
    assert isinstance(records, list)
    app.state.scheduler.shutdown()


def test_m6_12_import_flow_contract(tmp_path):
    client, app, config = _client(tmp_path)
    zp = tmp_path / "pack.zip"
    _make_zip(zp)
    with open(zp, "rb") as f:
        resp = client.post("/api/import/zip", files={"file": ("pack.zip", f, "application/zip")})
    assert resp.status_code == 201
    assert resp.json()["status"] == "FINISHED"
    records = client.get("/api/import/records").json()["items"]
    assert records and records[0]["status"] == "FINISHED"
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M6-13/14

def test_m6_13_api_not_shadowed_by_static(tmp_path):
    client, app, config = _client(tmp_path)
    resp = client.get("/api/download/groups")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/json")
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    app.state.scheduler.shutdown()
