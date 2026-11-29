"""M3 API 测试：TestClient + MockTransport。"""
from __future__ import annotations

import io

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api.app import create_app
from app.config import Config
from app.core.downloader import Downloader


def _img() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (6, 6), (30, 30, 160)).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture()
def client(tmp_path):
    config = Config(data_dir=tmp_path / "d", log_dir=tmp_path / "l")
    config.ensure_dirs()
    app = create_app(config)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_img())

    app.state.task_service.downloader_factory = lambda: Downloader(
        config, transport=httpx.MockTransport(handler)
    )
    with TestClient(app) as c:
        yield c
    app.state.scheduler.shutdown()


CASE1 = {
    "name": "漫画a",
    "records": [
        {"name": "漫画a", "count": 200, "ref_url": "https://page.test.com/s/1001/1.jpg"}
    ],
}
CASE2 = {
    "name": "漫画b",
    "records": [
        {
            "name": "第一集",
            "count": 130,
            "ref_url": "https://page.test.com/s/2001/1.webp",
            "parent_dir": "漫画b",
        },
        {
            "name": "第二集",
            "count": 130,
            "ref_url": "https://page.test.com/s/2002/1.jpg",
            "parent_dir": "漫画b",
        },
    ],
}


# ---------------------------------------------------------------- M3-11/12

def test_m3_11_post_group_case1(client):
    resp = client.post("/api/download/groups", json=CASE1)
    assert resp.status_code == 201
    body = resp.json()
    assert body["name"] == "漫画a"
    assert body["status"] in ("WAITING", "RUNNING")  # 创建即派发（m7.2）
    assert len(body["tasks"]) == 1
    assert body["tasks"][0]["total_count"] == 200


def test_m3_12_post_group_case2(client):
    resp = client.post("/api/download/groups", json=CASE2)
    assert resp.status_code == 201
    body = resp.json()
    assert len(body["tasks"]) == 2
    assert [t["parent_dir"] for t in body["tasks"]] == ["漫画b", "漫画b"]
    assert [t["save_path"] for t in body["tasks"]] == ["漫画b/第一集", "漫画b/第二集"]


# ---------------------------------------------------------------- M3-13

def test_m3_13_list_groups_paging_filter(client):
    from app.services.task_service import RecordInput

    # 服务层建组（不派发），保证状态稳定在 WAITING 供过滤断言
    ts = client.app.state.task_service
    for case in (CASE1, CASE2):
        ts.create_group(case["name"], [RecordInput(**r) for r in case["records"]])
    resp = client.get("/api/download/groups", params={"limit": 1})
    body = resp.json()
    assert len(body["items"]) == 1
    assert body["next_cursor"] == 1
    resp2 = client.get("/api/download/groups", params={"status": "WAITING"})
    assert len(resp2.json()["items"]) == 2


# ---------------------------------------------------------------- M3-14

def test_m3_14_pause_resume_delete(client):
    gid = client.post("/api/download/groups", json=CASE1).json()["group_id"]
    assert client.post(f"/api/download/groups/{gid}/pause").status_code == 200
    assert client.get(f"/api/download/groups/{gid}").json()["status"] == "PAUSED"
    assert client.post(f"/api/download/groups/{gid}/resume").status_code == 200
    client.app.state.scheduler.wait_idle(60)  # 等下载完成后再删
    resp = client.delete(f"/api/download/groups/{gid}")
    assert resp.status_code == 204
    assert client.get(f"/api/download/groups/{gid}").status_code == 404


def test_m3_14b_delete_running_conflict(client, tmp_path):
    import threading
    import time

    gate = threading.Event()
    app = client.app

    def handler(r):
        gate.wait(10)
        return httpx.Response(200, content=_img())

    app.state.task_service.downloader_factory = lambda: Downloader(
        app.state.config, transport=httpx.MockTransport(handler)
    )
    gid = client.post("/api/download/groups", json=CASE1).json()["group_id"]
    app.state.scheduler.start_group(gid)
    deadline = time.time() + 10
    while time.time() < deadline:
        tasks = client.get(f"/api/download/groups/{gid}/tasks").json()["items"]
        if tasks and tasks[0]["status"] == "RUNNING":
            break
        time.sleep(0.02)
    resp = client.delete(f"/api/download/groups/{gid}")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"
    gate.set()
    app.state.scheduler.wait_idle(60)


# ---------------------------------------------------------------- M3-15

def test_m3_15_tasks_and_retry(client):
    from app.services.task_service import RecordInput

    ts = client.app.state.task_service
    group = ts.create_group(
        CASE2["name"],
        [RecordInput(**r) for r in CASE2["records"]],
    )
    gid = group.id
    tasks = client.get(f"/api/download/groups/{gid}/tasks").json()["items"]
    assert len(tasks) == 2
    tid = tasks[0]["task_id"]
    assert tasks[0]["total_count"] == 130
    resp = client.post(f"/api/download/tasks/{tid}/retry")
    assert resp.status_code == 200
    assert resp.json()["status"] == "WAITING"


# ---------------------------------------------------------------- M3-16

def test_m3_16_records(client):
    client.app.state.scheduler  # noqa
    gid = client.post("/api/download/groups", json=CASE1).json()["group_id"]
    # 跑完进入终态
    client.app.state.scheduler.start_group(gid)
    client.app.state.scheduler.wait_idle(60)
    resp = client.get("/api/download/records")
    items = resp.json()["items"]
    assert any(r["group_id"] == gid for r in items)
    resp2 = client.get("/api/download/records", params={"keyword": "漫画a"})
    assert any(r["name"] == "漫画a" for r in resp2.json()["items"])


# ---------------------------------------------------------------- M3-17

def test_m3_17_error_format(client):
    resp = client.get("/api/download/groups/999")
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["code"] == "not_found"
    assert body["error"]["request_id"].startswith("req_")

    resp2 = client.post(
        "/api/download/groups",
        json={"name": "x", "records": [{"name": "a", "count": 0, "ref_url": "u"}]},
    )
    assert resp2.status_code == 400
    assert resp2.json()["error"]["code"] == "bad_request"


# ---------------------------------------------------------------- M3-18

def test_m3_18_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["version"] == "0.1.0"
    assert "uptime_seconds" in body
