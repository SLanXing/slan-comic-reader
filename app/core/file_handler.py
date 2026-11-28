"""文件处理：JPEG 统一、零填充命名、原子写盘。"""
from __future__ import annotations

import io
import os
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from app.core.models import ImageConvertError


def to_jpeg(data: bytes) -> bytes:
    """任意图片 bytes → JPEG bytes。

    P/LA/Palette/RGBA 带透明通道的模式先贴白底再转 RGB，避免黑边。
    """
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.mode in ("RGBA", "LA", "PA") or (
                img.mode == "P" and "transparency" in img.info
            ):
                rgba = img.convert("RGBA")
                background = Image.new("RGB", rgba.size, (255, 255, 255))
                background.paste(rgba, mask=rgba.getchannel("A"))
                rgb = background
            else:
                rgb = img.convert("RGB")
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=90)
            return buf.getvalue()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageConvertError(f"not a valid image: {exc}") from exc


def build_filename(seq: int, count: int) -> str:
    """零填充文件名，位宽 = len(str(count))，恒 .jpg（同 main2.py zfill）。"""
    width = len(str(count))
    return f"{str(seq).zfill(width)}.jpg"


def atomic_write(dest: Path, data: bytes) -> None:
    """写 .tmp 成功后 os.replace 原子改名（继承原项目约定）。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def exists(dest: Path) -> bool:
    """目标文件是否已存在（断点续传跳过判断）。"""
    return Path(dest).is_file()
