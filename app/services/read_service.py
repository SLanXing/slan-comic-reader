"""阅读服务：已读位置、继续阅读。"""
from __future__ import annotations

from app.database.repositories.library_repository import LibraryRepository
from app.database.session import session_scope


class ReadService:
    """已读位置用例。"""

    def __init__(self, session_factory):
        self.session_factory = session_factory

    def get_progress(self, chapter_id: int) -> dict:
        with session_scope(self.session_factory) as session:
            lib = LibraryRepository(session)
            lib.get_chapter(chapter_id)
            progress = lib.get_progress(chapter_id)
            if progress is None:
                return {"chapter_id": chapter_id, "last_page_seq": 0, "updated_at": None}
            return {
                "chapter_id": chapter_id,
                "last_page_seq": progress.last_page_seq,
                "updated_at": progress.updated_at.isoformat() if progress.updated_at else None,
            }

    def set_progress(self, chapter_id: int, last_page_seq: int) -> dict:
        """upsert；只增不减（reset 除外）。"""
        with session_scope(self.session_factory) as session:
            lib = LibraryRepository(session)
            lib.get_chapter(chapter_id)
            current = lib.get_progress(chapter_id)
            if current and last_page_seq < current.last_page_seq:
                last_page_seq = current.last_page_seq  # 只增不减
            progress = lib.set_progress(chapter_id, last_page_seq)
            return {
                "chapter_id": chapter_id,
                "last_page_seq": progress.last_page_seq,
                "updated_at": progress.updated_at.isoformat() if progress.updated_at else None,
            }

    def reset_progress(self, chapter_id: int) -> dict:
        """从头开始。"""
        with session_scope(self.session_factory) as session:
            lib = LibraryRepository(session)
            lib.get_chapter(chapter_id)
            progress = lib.set_progress(chapter_id, 1)
            return {
                "chapter_id": chapter_id,
                "last_page_seq": progress.last_page_seq,
                "updated_at": progress.updated_at.isoformat() if progress.updated_at else None,
            }

    def continue_reading(self) -> dict | None:
        with session_scope(self.session_factory) as session:
            lib = LibraryRepository(session)
            latest = lib.latest_progress()
            if latest is None:
                return None
            chapter = lib.get_chapter(latest.chapter_id)
            work = lib.get_work(chapter.work_id)
            return {
                "work_id": work.id,
                "work_name": work.name,
                "chapter_id": chapter.id,
                "chapter_name": chapter.name,
                "last_page_seq": latest.last_page_seq,
            }
