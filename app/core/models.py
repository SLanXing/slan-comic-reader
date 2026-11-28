"""下载核心数据模型与错误类型。"""
from __future__ import annotations

from dataclasses import dataclass, field


class DownloadError(Exception):
    """下载核心统一异常基类。"""

    code = "download_failed"

    def __init__(self, message: str, seq: int | None = None):
        super().__init__(message)
        self.message = message
        self.seq = seq


class UnknownImageTypeError(DownloadError):
    """整条后缀链全部 404。"""

    code = "unknown_image_type"


class UnknownException(DownloadError):
    """非 200 / 网络异常。"""

    code = "download_failed"


class ImageConvertError(DownloadError):
    """图片解码/转 JPEG 失败。"""

    code = "image_convert_failed"


@dataclass
class DownloadJob:
    """单页下载任务（纯数据，不含状态）。"""

    seq: int
    url: str
    url_prefix: str
    ext: str
    filename: str
    tried_exts: list[str] = field(default_factory=list)


@dataclass
class DownloadResult:
    """fetch_one 的返回结果。"""

    seq: int
    ok: bool
    data: bytes | None = None
    filename: str = ""
    ext_used: str = ""
    error_code: str | None = None
    error_message: str | None = None
    skipped: bool = False

    @classmethod
    def success(
        cls, seq: int, data: bytes, filename: str, ext_used: str
    ) -> "DownloadResult":
        return cls(
            seq=seq,
            ok=True,
            data=data,
            filename=filename,
            ext_used=ext_used,
        )

    @classmethod
    def failure(
        cls, seq: int, filename: str, error_code: str, error_message: str
    ) -> "DownloadResult":
        return cls(
            seq=seq,
            ok=False,
            filename=filename,
            error_code=error_code,
            error_message=error_message,
        )
