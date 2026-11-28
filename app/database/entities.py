"""数据库 Entity 定义。

字段与 docs/2.产品架构设计/数据库设计.md 一致；状态取值见状态设计文档，
由 Service 层保证，DB 层不加 CheckConstraint。
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    """UTC 当前时间。"""
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """声明式基类。"""


# ---------------------------------------------------------------- 下载域


class DownloadGroup(Base):
    """下载项（一次提交的记录列表）。"""

    __tablename__ = "download_group"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    total_task_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    finished_task_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_task_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    create_time: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    update_time: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    tasks: Mapped[list["DownloadTask"]] = relationship(
        back_populates="group",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class DownloadTask(Base):
    """单条下载记录展开后的任务。"""

    __tablename__ = "download_task"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(
        ForeignKey("download_group.id"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    parent_dir: Mapped[str] = mapped_column(Text, nullable=False, default="")
    url_prefix: Mapped[str] = mapped_column(Text, nullable=False)
    start_index: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    start_ext: Mapped[str] = mapped_column(String(8), nullable=False, default="jpg")
    save_path: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING", index=True)
    total_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    success_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_retry: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    work_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chapter_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finish_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    update_time: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    group: Mapped[DownloadGroup] = relationship(back_populates="tasks")
    items: Mapped[list["DownloadItem"]] = relationship(
        back_populates="task",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class DownloadItem(Base):
    """单张图片下载项。"""

    __tablename__ = "download_item"
    __table_args__ = (UniqueConstraint("task_id", "seq", name="uk_item_task_seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("download_task.id"), nullable=False, index=True
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    tried_ext: Mapped[str] = mapped_column(String(8), nullable=False, default="")
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False, default="")
    file_ext: Mapped[str] = mapped_column(String(8), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="WAITING", index=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_retry: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    create_time: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    update_time: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )
    finish_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    task: Mapped[DownloadTask] = relationship(back_populates="items")


# ---------------------------------------------------------------- 作品域


class Work(Base):
    """作品（书架条目）。"""

    __tablename__ = "work"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    dir_path: Mapped[str] = mapped_column(Text, nullable=False, default="")
    cover_file_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    chapter_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="download")
    create_time: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    update_time: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    chapters: Mapped[list["Chapter"]] = relationship(
        back_populates="work",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class Chapter(Base):
    """章节。"""

    __tablename__ = "chapter"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    work_id: Mapped[int] = mapped_column(ForeignKey("work.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    dir_path: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cover_file_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    create_time: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    update_time: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    work: Mapped[Work] = relationship(back_populates="chapters")
    pages: Mapped[list["Page"]] = relationship(
        back_populates="chapter",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class Page(Base):
    """页面。"""

    __tablename__ = "page"
    __table_args__ = (UniqueConstraint("chapter_id", "seq", name="uk_page_chapter_seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chapter_id: Mapped[int] = mapped_column(ForeignKey("chapter.id"), nullable=False, index=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    file_id: Mapped[str] = mapped_column(Text, nullable=False)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    chapter: Mapped[Chapter] = relationship(back_populates="pages")


class ReadProgress(Base):
    """章节阅读进度。"""

    __tablename__ = "read_progress"
    __table_args__ = (UniqueConstraint("chapter_id", name="uk_progress_chapter"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chapter_id: Mapped[int] = mapped_column(ForeignKey("chapter.id"), nullable=False)
    last_page_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


# ---------------------------------------------------------------- 导入


class ImportRecord(Base):
    """ZIP 导入记录。"""

    __tablename__ = "import_record"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    parsed_work_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    page_imported: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    create_time: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    update_time: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )
