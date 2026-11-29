"""M7 功能测试：下载表单单集/合集流程。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.config import Config
from app.services.task_service import RecordInput


def _client(tmp_path):
    config = Config(data_dir=tmp_path / "d", log_dir=tmp_path / "l")
    config.ensure_dirs()
    app = create_app(config)
    return TestClient(app), app


# ---------------------------------------------------------------- M7-01

def test_m7_01_default_single_structure(tmp_path):
    client, app = _client(tmp_path)
    html = client.get("/download.html").text
    # 单集行：名称/数量/参考地址
    assert 'placeholder="名称"' in html or "placeholder=\"名称${n}\"" in html
    assert "添加子集" in html
    # 不再有「下载组名称」「归属目录」输入
    assert 'id="group-name"' not in html
    assert "归属目录" not in html
    assert 'class="r-parent"' not in html
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M7-02

def test_m7_02_collection_structure(tmp_path):
    client, app = _client(tmp_path)
    html = client.get("/download.html").text
    assert 'id="collection-name"' in html
    assert 'id="btn-single-mode"' in html
    assert "合集名称" in html
    assert "回到单集" in html
    # 序号占位符逻辑（名称1/数量1/参考地址1）
    assert 'placeholder="名称${n}"' in html
    assert 'placeholder="数量${n}"' in html
    assert 'placeholder="参考地址${n}"' in html
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M7-03

def test_m7_03_collection_validation(tmp_path):
    client, app = _client(tmp_path)
    html = client.get("/download.html").text
    assert "合集子集数量必须大于 1" in html  # 校验提示
    assert "form.rows.length < 2" in html  # 子集数量 > 1 判定
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M7-04

def test_m7_04_mode_switch_logic(tmp_path):
    client, app = _client(tmp_path)
    html = client.get("/download.html").text
    # 添加子集：单集→合集切换 / 合集追加行
    assert 'form.mode = "collection"' in html
    assert "form.rows.push" in html
    # 回到单集：保留第一行
    assert "form.rows = [form.rows[0]]" in html
    # 合集名称即归属目录映射
    assert "parent_dir: form.collectionName" in html
    # 单集提交 parent_dir 为空
    assert 'parent_dir: ""' in html
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M7-05

def test_m7_05_single_payload_contract(tmp_path):
    """单集映射（情况①）：name=名称，parent_dir=""。"""
    client, app = _client(tmp_path)
    payload = {
        "name": "漫画a",
        "records": [
            {"name": "漫画a", "count": 5, "ref_url": "https://page.test.com/s/1001/1.jpg", "parent_dir": ""}
        ],
    }
    resp = client.post("/api/download/groups", json=payload)
    assert resp.status_code == 201
    body = resp.json()
    assert body["name"] == "漫画a"
    assert body["tasks"][0]["save_path"] == "漫画a"
    assert body["tasks"][0]["parent_dir"] == ""
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M7-06

def test_m7_06_collection_payload_contract(tmp_path):
    """合集映射（情况②）：name=合集名称=parent_dir。"""
    client, app = _client(tmp_path)
    payload = {
        "name": "漫画b",
        "records": [
            {"name": "第一集", "count": 5, "ref_url": "https://page.test.com/s/2001/1.webp", "parent_dir": "漫画b"},
            {"name": "第二集", "count": 5, "ref_url": "https://page.test.com/s/2002/1.jpg", "parent_dir": "漫画b"},
        ],
    }
    resp = client.post("/api/download/groups", json=payload)
    assert resp.status_code == 201
    body = resp.json()
    assert body["name"] == "漫画b"
    assert [t["save_path"] for t in body["tasks"]] == ["漫画b/第一集", "漫画b/第二集"]
    assert all(t["parent_dir"] == "漫画b" for t in body["tasks"])
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- 示例按钮

def test_m7_07_example_buttons(tmp_path):
    client, app = _client(tmp_path)
    html = client.get("/download.html").text
    assert "情况①" in html and "情况②" in html
    assert 'id="btn-case1"' in html and 'id="btn-case2"' in html
    # 示例数据与验收用例一致
    assert "https://page.test.com/s/1001/1.jpg" in html
    assert "https://page.test.com/s/2001/1.webp" in html
    app.state.scheduler.shutdown()


# ---------------------------------------------------------------- M7-08/09（修订：名称字符集）

def test_m7_08_japanese_names_accepted(tmp_path):
    """日文假名/汉字/全角符号（・（）、全角空格）均应作为名称合法。"""
    from app.services.task_service import _check_safe_name

    for name in ("ワンピース", "進撃の巨人", "鬼滅の刃・前編", "第一巻(前編)",
                 "タイトル　スペース", "その着せ替え人形は恋をする"):
        assert _check_safe_name(name, "name") == name

    client, app = _client(tmp_path)
    payload = {
        "name": "鬼滅の刃・前編",
        "records": [
            {"name": "鬼滅の刃・前編", "count": 3,
             "ref_url": "https://page.test.com/s/1001/1.jpg", "parent_dir": ""}
        ],
    }
    resp = client.post("/api/download/groups", json=payload)
    assert resp.status_code == 201
    assert resp.json()["name"] == "鬼滅の刃・前編"
    app.state.scheduler.shutdown()


def test_m7_09_dangerous_names_still_rejected(tmp_path):
    from app.database.session import RepositoryError
    from app.services.task_service import _check_safe_name

    for bad in ("../evil", "a/b", "a\\b", "C:evil", "x?y", 'a"b', "a*b", "a<b"):
        with pytest.raises(RepositoryError):
            _check_safe_name(bad, "name")
    with pytest.raises(RepositoryError):
        _check_safe_name("", "name")


# ---------------------------------------------------------------- M7-10/11（修订 m7.2：创建即调度）

def test_m7_10_create_auto_dispatches(tmp_path):
    """创建下载项后应自动开始下载，不停留在 WAITING。"""
    import io

    import httpx
    from PIL import Image

    from app.core.downloader import Downloader

    client, app = _client(tmp_path)
    config = app.state.config
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (5, 5, 5)).save(buf, format="JPEG")
    app.state.task_service.downloader_factory = lambda: Downloader(
        config, transport=httpx.MockTransport(
            lambda r: httpx.Response(200, content=buf.getvalue())
        )
    )
    resp = client.post("/api/download/groups", json={
        "name": "ワンピース",
        "records": [{"name": "ワンピース", "count": 3,
                     "ref_url": "https://page.test.com/s/1001/1.jpg", "parent_dir": ""}],
    })
    assert resp.status_code == 201
    assert app.state.scheduler.wait_idle(30)
    tasks = client.get(f"/api/download/groups/{resp.json()['group_id']}/tasks").json()["items"]
    assert tasks[0]["status"] == "FINISHED"   # 自动跑完，而非卡在 WAITING
    app.state.scheduler.shutdown()


def test_m7_11_waiting_group_can_resume(tmp_path):
    """存量卡 WAITING 的下载项可点「继续」补救（不再报 invalid_state，且能派发）。"""
    import io

    import httpx
    from PIL import Image

    from app.core.downloader import Downloader

    client, app = _client(tmp_path)
    config = app.state.config
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (5, 5, 5)).save(buf, format="JPEG")
    app.state.task_service.downloader_factory = lambda: Downloader(
        config, transport=httpx.MockTransport(
            lambda r: httpx.Response(200, content=buf.getvalue())
        )
    )
    # 绕过 API 直接建组，模拟“只创建未派发”的存量卡 WAITING 项
    group = app.state.task_service.create_group(
        "小集",
        [RecordInput(name="小集", count=2,
                     ref_url="https://page.test.com/s/1001/1.jpg", parent_dir="")],
    )
    assert group.status == "WAITING"
    resp2 = client.post(f"/api/download/groups/{group.id}/resume")
    assert resp2.status_code == 200  # 原缺陷：报 invalid_state 409
    assert app.state.scheduler.wait_idle(30)
    assert client.get(f"/api/download/groups/{group.id}").json()["status"] == "FINISHED"
