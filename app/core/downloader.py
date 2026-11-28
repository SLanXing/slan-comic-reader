"""HTTP 下载器：httpx 抓取 + 404 后缀回退链。不落盘、不落库。"""
from __future__ import annotations

import httpx

from app.config import Config
from app.core.file_handler import to_jpeg
from app.core.models import (
    DownloadJob,
    DownloadResult,
    ImageConvertError,
    UnknownImageTypeError,
)
from app.core.url_generator import MAX_ATTEMPTS, ext_fallback_chain


class Downloader:
    """单页抓取。复用 httpx.Client 连接池。"""

    def __init__(self, config: Config, transport: httpx.BaseTransport | None = None):
        self.config = config
        proxies = config.proxy or None
        self._client = httpx.Client(
            timeout=config.request_timeout,
            proxy=proxies,
            headers={"User-Agent": config.user_agent},
            transport=transport,
            follow_redirects=True,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "Downloader":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def fetch_one(self, job: DownloadJob) -> DownloadResult:
        """按后缀链抓取一页；404 换后缀，链耗尽报 unknown_image_type。"""
        chain = ext_fallback_chain(job.ext)
        tried: list[str] = []
        for attempt in range(MAX_ATTEMPTS):
            ext = chain[attempt % len(chain)]
            url = f"{job.url_prefix}{job.seq}.{ext}"
            tried.append(ext)
            try:
                response = self._client.get(url)
            except httpx.HTTPError as exc:
                return DownloadResult.failure(
                    job.seq,
                    job.filename,
                    "download_failed",
                    f"network error on {url}: {exc}",
                )
            if response.status_code == 200:
                try:
                    data = to_jpeg(response.content)
                except ImageConvertError as exc:
                    return DownloadResult.failure(
                        job.seq,
                        job.filename,
                        exc.code,
                        f"{exc.message} (seq={job.seq}, ext={ext})",
                    )
                result = DownloadResult.success(job.seq, data, job.filename, ext)
                result.ext_used = ext
                return result
            if response.status_code == 404:
                continue  # 换下一个后缀
            return DownloadResult.failure(
                job.seq,
                job.filename,
                "download_failed",
                f"unexpected status {response.status_code} on {url}",
            )
        return DownloadResult.failure(
            job.seq,
            job.filename,
            UnknownImageTypeError.code,
            f"all exts tried {tried} still 404 (seq={job.seq})",
        )
