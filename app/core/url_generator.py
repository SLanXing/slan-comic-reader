"""URL 展开：参考地址 → 下载任务序列。纯函数，无 IO。"""
from __future__ import annotations

from app.core.file_handler import build_filename
from app.core.models import DownloadJob

# 404 换后缀循环映射，与 main2.py ImageFileTypeJson 一致
EXT_FALLBACK: dict[str, str] = {
    "webp": "jpg",
    "jpg": "png",
    "png": "webp",
}

# 每个 job 的最大请求数（首后缀 + 3 次 404 换后缀），与 main2.py retry 上限一致
MAX_ATTEMPTS = len(EXT_FALLBACK) + 1


def parse_ref_url(ref_url: str) -> tuple[str, int, str]:
    """参考地址 → (url_prefix, start_index, start_ext)。

    按最后一个 '/' 拆前缀；文件名按 '.' 拆序号与后缀。
    """
    if not ref_url or "/" not in ref_url or "." not in ref_url.rsplit("/", 1)[-1]:
        raise ValueError(f"invalid ref_url: {ref_url!r}")
    slash = ref_url.rfind("/")
    url_prefix = ref_url[: slash + 1]
    name = ref_url[slash + 1 :]
    if "." not in name:
        raise ValueError(f"ref_url has no extension: {ref_url!r}")
    index_part, ext = name.rsplit(".", 1)
    if not index_part.isdigit() or not ext:
        raise ValueError(f"invalid image name in ref_url: {ref_url!r}")
    return url_prefix, int(index_part), ext.lower()


def ext_fallback_chain(start_ext: str) -> list[str]:
    """404 换后缀尝试序列：起点 + 循环映射展开，长度 3。"""
    ext = start_ext.lower()
    if ext not in EXT_FALLBACK:
        raise ValueError(f"unsupported image ext: {start_ext!r}")
    chain = [ext]
    for _ in range(len(EXT_FALLBACK) - 1):
        chain.append(EXT_FALLBACK[chain[-1]])
    return chain


def expand(
    url_prefix: str,
    start_index: int,
    start_ext: str,
    count: int,
    offset: int = 0,
) -> list[DownloadJob]:
    """生成 count 个 DownloadJob，seq 从 start_index 递增。"""
    if count <= 0:
        raise ValueError("count must be positive")
    chain = ext_fallback_chain(start_ext)  # 校验后缀合法
    jobs: list[DownloadJob] = []
    for i in range(count):
        seq = start_index + i
        ext = chain[0]
        jobs.append(
            DownloadJob(
                seq=seq,
                url=f"{url_prefix}{seq}.{ext}",
                url_prefix=url_prefix,
                ext=ext,
                filename=build_filename(offset + i + 1, count),
                tried_exts=[],
            )
        )
    return jobs
