"""M8 功能测试：阅读页体验优化。"""
from __future__ import annotations

import io

from fastapi.testclient import TestClient
from PIL import Image

from app.api.app import create_app
from app.config import Config
from app.services.task_service import RecordInput


def _img() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 60), (60, 60, 120)).save(buf, format="JPEG")
    return buf.getvalue()


def _client(tmp_path):
    config = Config(data_dir=tmp_path / "d", log_dir=tmp_path / "l")
    config.ensure_dirs()
    app = create_app(config)
    return TestClient(app), app, config


def _build_chapter(app, config):
    ts = app.state.task_service
    lib = app.state.library_service
    group = ts.create_group(
        "漫画b",
        [RecordInput(name="第一集", count=5, ref_url="https://x/1.jpg", parent_dir="漫画b")],
    )
    task = ts.list_tasks(group.id)[0]
    d = config.library_dir / "漫画b/第一集"
    d.mkdir(parents=True, exist_ok=True)
    for i in range(1, 6):
        (d / f"{i}.jpg").write_bytes(_img())
    return lib.ingest_task(task.id)


# ---------------------------------------------------------------- M8-01

def test_m8_01_single_screen_fit(tmp_path):
    client, app, config = _client(tmp_path)
    css = client.get("/app.css").text
    assert "max-height: calc(100vh" in css  # 单屏高度约束
    assert "object-fit: contain" in css  # 等比缩放不裁切
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M8-02

def test_m8_02_back_button_works(tmp_path):
    client, app, config = _client(tmp_path)
    html = client.get("/reader.html").text
    # 默认兜底 href（不再无 href 导致点击无效）
    assert 'id="btn-back" href="index.html"' in html
    # 拿到 work_id 后改写为作品详情页
    assert "work.html?work_id=" in html
    assert 'btn-back").href' in html
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M8-03

def test_m8_03_button_labels_unified(tmp_path):
    client, app, config = _client(tmp_path)
    html = client.get("/reader.html").text
    assert ">上一页</button>" in html
    assert ">下一页</button>" in html
    assert "← 上一页" not in html
    assert "下一页 →" not in html
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M8-04

def test_m8_04_click_zones(tmp_path):
    client, app, config = _client(tmp_path)
    html = client.get("/reader.html").text
    assert "clientX / window.innerWidth" in html
    assert "x < 1 / 3" in html
    assert "x > 2 / 3" in html
    assert 'querySelector(".reader-stage")' in html
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M8-05/06

def test_m8_05_pages_api_contract(tmp_path):
    client, app, config = _client(tmp_path)
    r = _build_chapter(app, config)
    body = client.get(f"/api/library/chapters/{r['chapter_id']}/pages").json()
    assert body["work_id"] == r["work_id"]
    assert body["chapter_name"] == "第一集"
    assert len(body["items"]) == 5
    assert {"seq", "file_id", "width", "height"} <= set(body["items"][0].keys())
    app.state.scheduler.shutdown()


def test_m8_06_title_contains_chapter_name(tmp_path):
    client, app, config = _client(tmp_path)
    html = client.get("/reader.html").text
    assert 'chapterName ? chapterName + " "' in html  # 标题拼接章节名
    assert "body.chapter_name" in html
    app.state.scheduler.shutdown()
