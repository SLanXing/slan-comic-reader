"""运行配置。

环境变量注入优先（PLAP 契约），本地开发回落到项目内 data/logs 目录。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_USER_AGENT = "comic-reader/0.1"


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if not (lo <= value <= hi):
        raise ValueError(f"{name} must be in [{lo}, {hi}], got {value}")
    return value


def _env_float(name: str, default: float, lo: float, hi: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc
    if not (lo <= value <= hi):
        raise ValueError(f"{name} must be in [{lo}, {hi}], got {value}")
    return value


@dataclass
class Config:
    """应用运行配置。"""

    data_dir: Path = field(default_factory=lambda: Path("./data"))
    log_dir: Path = field(default_factory=lambda: Path("./logs"))
    group_concurrency: int = 2
    item_concurrency: int = 3
    max_retry: int = 3
    request_timeout: float = 15.0
    proxy: str = ""
    user_agent: str = DEFAULT_USER_AGENT

    @property
    def db_path(self) -> Path:
        return self.data_dir / "comic.db"

    @property
    def library_dir(self) -> Path:
        return self.data_dir / "library"

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    def ensure_dirs(self) -> None:
        """创建运行所需目录（幂等）。"""
        for path in (self.data_dir, self.log_dir, self.library_dir, self.upload_dir):
            path.mkdir(parents=True, exist_ok=True)

    @classmethod
    def load(cls) -> "Config":
        """从环境变量加载配置并做范围校验。"""
        data_dir = Path(os.environ.get("PLAP_APP_DATA_DIR", "./data"))
        log_dir = Path(os.environ.get("PLAP_APP_LOG_DIR", "./logs"))
        config = cls(
            data_dir=data_dir,
            log_dir=log_dir,
            group_concurrency=_env_int("CR_GROUP_CONCURRENCY", 2, 1, 16),
            item_concurrency=_env_int("CR_ITEM_CONCURRENCY", 3, 1, 32),
            max_retry=_env_int("CR_MAX_RETRY", 3, 1, 10),
            request_timeout=_env_float("CR_REQUEST_TIMEOUT", 15.0, 1.0, 600.0),
            proxy=os.environ.get("CR_PROXY", "").strip(),
            user_agent=os.environ.get("CR_USER_AGENT", DEFAULT_USER_AGENT).strip()
            or DEFAULT_USER_AGENT,
        )
        config.ensure_dirs()
        return config
