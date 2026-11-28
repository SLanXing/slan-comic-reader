"""M2 功能测试：URLGenerator / Downloader / FileHandler。"""
from __future__ import annotations

import io

import httpx
import pytest
from PIL import Image

from app.config import Config
from app.core.downloader import Downloader
from app.core.file_handler import atomic_write, build_filename, exists, to_jpeg
from app.core.models import ImageConvertError
from app.core.url_generator import expand, ext_fallback_chain, parse_ref_url


def _png_bytes(mode: str = "RGBA") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, (8, 8), (200, 30, 30, 128) if mode == "RGBA" else (200, 30, 30)).save(
        buf, format="PNG"
    )
    return buf.getvalue()


def _webp_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 200, 10)).save(buf, format="WEBP")
    return buf.getvalue()


# ---------------------------------------------------------------- M2-01/02/03

def test_m2_01_parse_ref_url_case1():
    prefix, start, ext = parse_ref_url("https://page.test.com/s/1001/1.jpg")
    assert prefix == "https://page.test.com/s/1001/"
    assert start == 1
    assert ext == "jpg"


def test_m2_02_parse_ref_url_case2_webp():
    prefix, start, ext = parse_ref_url("https://page.test.com/s/2001/1.webp")
    assert prefix == "https://page.test.com/s/2001/"
    assert start == 1
    assert ext == "webp"


def test_m2_03_parse_ref_url_invalid():
    with pytest.raises(ValueError):
        parse_ref_url("no-slash-here")
    with pytest.raises(ValueError):
        parse_ref_url("https://page.test.com/s/1001/noext")
    with pytest.raises(ValueError):
        parse_ref_url("https://page.test.com/s/1001/abc.jpg")


# ---------------------------------------------------------------- M2-04

def test_m2_04_ext_fallback_chain():
    assert ext_fallback_chain("jpg") == ["jpg", "png", "webp"]
    assert ext_fallback_chain("webp") == ["webp", "jpg", "png"]
    assert ext_fallback_chain("png") == ["png", "webp", "jpg"]
    with pytest.raises(ValueError):
        ext_fallback_chain("gif")


# ---------------------------------------------------------------- M2-05/06

def test_m2_05_expand_case1_200():
    prefix, start, ext = parse_ref_url("https://page.test.com/s/1001/1.jpg")
    jobs = expand(prefix, start, ext, 200)
    assert len(jobs) == 200
    assert jobs[0].seq == 1
    assert jobs[0].url == "https://page.test.com/s/1001/1.jpg"
    assert jobs[0].filename == "001.jpg"
    assert jobs[-1].seq == 200
    assert jobs[-1].url == "https://page.test.com/s/1001/200.jpg"
    assert jobs[-1].filename == "200.jpg"


def test_m2_06_expand_case2_130_webp():
    prefix, start, ext = parse_ref_url("https://page.test.com/s/2001/1.webp")
    jobs = expand(prefix, start, ext, 130)
    assert len(jobs) == 130
    assert jobs[0].url == "https://page.test.com/s/2001/1.webp"
    assert jobs[0].filename == "001.jpg"  # 位宽 3
    assert jobs[-1].filename == "130.jpg"


# ---------------------------------------------------------------- M2-07/08/09/10

def _downloader(handler) -> Downloader:
    cfg = Config(proxy="", request_timeout=5.0)
    return Downloader(cfg, transport=httpx.MockTransport(handler))


def test_m2_07_fetch_first_ext_200():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/1.jpg")
        return httpx.Response(200, content=_png_bytes())

    prefix, start, ext = parse_ref_url("https://page.test.com/s/1001/1.jpg")
    job = expand(prefix, start, ext, 200)[0]
    with _downloader(handler) as dl:
        result = dl.fetch_one(job)
    assert result.ok
    assert result.ext_used == "jpg"
    assert result.filename == "001.jpg"
    assert Image.open(io.BytesIO(result.data)).format == "JPEG"


def test_m2_08_fetch_404_then_fallback():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("1.jpg"):
            return httpx.Response(404)
        return httpx.Response(200, content=_png_bytes())

    prefix, start, ext = parse_ref_url("https://page.test.com/s/1001/1.jpg")
    job = expand(prefix, start, ext, 200)[0]
    with _downloader(handler) as dl:
        result = dl.fetch_one(job)
    assert result.ok
    assert result.ext_used == "png"
    assert calls == ["/s/1001/1.jpg", "/s/1001/1.png"]


def test_m2_09_fetch_all_exts_404():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(404)

    prefix, start, ext = parse_ref_url("https://page.test.com/s/2001/1.webp")
    job = expand(prefix, start, ext, 130)[0]
    with _downloader(handler) as dl:
        result = dl.fetch_one(job)
    assert not result.ok
    assert result.error_code == "unknown_image_type"
    assert len(calls) == 4  # webp→jpg→png→webp 共 4 次请求上限（同 main2.py）


def test_m2_10_fetch_500_no_fallback():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(500)

    prefix, start, ext = parse_ref_url("https://page.test.com/s/1001/1.jpg")
    job = expand(prefix, start, ext, 200)[0]
    with _downloader(handler) as dl:
        result = dl.fetch_one(job)
    assert not result.ok
    assert result.error_code == "download_failed"
    assert len(calls) == 1  # 非 404 不换后缀


# ---------------------------------------------------------------- M2-11/12

def test_m2_11_to_jpeg_modes():
    for raw in (_png_bytes("RGBA"), _png_bytes("P"), _webp_bytes()):
        out = to_jpeg(raw)
        img = Image.open(io.BytesIO(out))
        assert img.format == "JPEG"
        assert img.mode == "RGB"


def test_m2_12_to_jpeg_invalid():
    with pytest.raises(ImageConvertError):
        to_jpeg(b"not an image at all")


# ---------------------------------------------------------------- M2-13/14

def test_m2_13_atomic_write_and_exists(tmp_path):
    dest = tmp_path / "漫画a" / "001.jpg"
    atomic_write(dest, b"hello")
    assert exists(dest)
    assert dest.read_bytes() == b"hello"
    assert not dest.with_name(dest.name + ".tmp").exists()
    assert not exists(tmp_path / "missing.jpg")


def test_m2_14_build_filename_shared():
    assert build_filename(1, 200) == "001.jpg"
    assert build_filename(200, 200) == "200.jpg"
    assert build_filename(1, 130) == "001.jpg"
    from app.database.repositories.download_repository import (
        build_filename as repo_build_filename,
    )

    assert repo_build_filename is build_filename  # 单点实现复用
