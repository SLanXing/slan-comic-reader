"""M4 API 测试：书架/目录/大图/进度。"""
from __future__ import annotations

import io

from fastapi.testclient import TestClient
from PIL import Image

from app.api.app import create_app
from app.config import Config


def _write_pages(root, rel: str, count: int):
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    for i in range(1, count + 1):
        buf = io.BytesIO()
        Image.new("RGB", (40, 60), (i % 255, 20, 70)).save(buf, format="JPEG")
        (d / f"{str(i).zfill(len(str(count)))}.jpg").write_bytes(buf.getvalue())


def _fixture(tmp_path):
    from app.services.task_service import RecordInput

    config = Config(data_dir=tmp_path / "d", log_dir=tmp_path / "l")
    config.ensure_dirs()
    app = create_app(config)
    client = TestClient(app)
    # 建库：漫画b 两章
    ts = app.state.task_service
    lib = app.state.library_service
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
    return client, app, r1, r2


# ---------------------------------------------------------------- M4-12/13

def test_m4_12_works_list(tmp_path):
    client, app, r1, r2 = _fixture(tmp_path)
    body = client.get("/api/library/works").json()
    assert len(body["items"]) == 1
    w = body["items"][0]
    assert w["name"] == "漫画b"
    assert w["chapter_count"] == 2
    assert w["cover_url"] == f".covers/{w['work_id']}.jpg"
    app.state.scheduler.shutdown()


def test_m4_13_work_detail(tmp_path):
    client, app, r1, r2 = _fixture(tmp_path)
    body = client.get(f"/api/library/works/{r1['work_id']}").json()
    assert len(body["chapters"]) == 2
    assert body["chapters"][0]["page_count"] == 30
    assert body["chapters"][0]["is_finished"] is False
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M4-14

def test_m4_14_pages_and_content(tmp_path):
    client, app, r1, r2 = _fixture(tmp_path)
    pages = client.get(f"/api/library/chapters/{r1['chapter_id']}/pages").json()["items"]
    assert len(pages) == 30
    assert pages[0]["file_id"] == "漫画b/第一集/01.jpg"  # count=30 → 位宽 2
    resp = client.get(f"/api/library/pages/{pages[0]['file_id']}")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/jpeg")
    assert Image.open(io.BytesIO(resp.content)).format == "JPEG"
    thumb = client.get(f"/api/library/pages/{pages[0]['file_id']}/thumb")
    assert thumb.status_code == 200
    assert Image.open(io.BytesIO(thumb.content)).width == 480
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M4-15

def test_m4_15_progress_and_continue(tmp_path):
    client, app, r1, r2 = _fixture(tmp_path)
    cid = r1["chapter_id"]
    assert client.put(f"/api/read/progress/{cid}", json={"last_page_seq": 12}).status_code == 200
    assert client.get(f"/api/read/progress/{cid}").json()["last_page_seq"] == 12
    cont = client.get("/api/read/continue").json()
    assert cont["chapter_name"] == "第一集"
    assert cont["last_page_seq"] == 12
    assert client.post(f"/api/read/progress/{cid}/reset").json()["last_page_seq"] == 1
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M4-16/17

def test_m4_16_delete_work(tmp_path):
    client, app, r1, r2 = _fixture(tmp_path)
    assert client.delete(f"/api/library/works/{r1['work_id']}").status_code == 204
    assert client.get(f"/api/library/works/{r1['work_id']}").status_code == 404
    app.state.scheduler.shutdown()


def test_m4_17_traversal_attack(tmp_path):
    client, app, r1, r2 = _fixture(tmp_path)
    resp = client.get("/api/library/pages/..%2F..%2Fetc%2Fpasswd")
    assert resp.status_code in (400, 404)
    body = resp.json()
    assert body["error"]["code"] in ("bad_request", "not_found")
    app.state.scheduler.shutdown()
