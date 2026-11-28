"""作品域 Repository：work / chapter / page / read_progress。"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.entities import Chapter, Page, ReadProgress, Work
from app.database.session import RepositoryError


class LibraryRepository:
    """作品域持久化。"""

    def __init__(self, session: Session):
        self.session = session

    # ---- work

    def create_work(self, name: str, dir_path: str, source: str = "download") -> Work:
        work = Work(name=name, dir_path=dir_path, source=source)
        self.session.add(work)
        self.session.flush()
        return work

    def get_work(self, work_id: int) -> Work:
        work = self.session.get(Work, work_id)
        if work is None:
            raise RepositoryError("not_found", f"work {work_id} not found")
        return work

    def list_works(self) -> list[Work]:
        return list(self.session.scalars(select(Work).order_by(Work.id.desc())))

    def set_work_cover(self, work_id: int, file_id: str) -> Work:
        work = self.get_work(work_id)
        work.cover_file_id = file_id
        self.session.flush()
        return work

    def delete_work(self, work_id: int) -> None:
        work = self.get_work(work_id)
        progress_ids = select(ReadProgress.id).where(
            ReadProgress.chapter_id.in_(
                select(Chapter.id).where(Chapter.work_id == work_id)
            )
        )
        self.session.query(ReadProgress).filter(ReadProgress.id.in_(progress_ids)).delete(
            synchronize_session=False
        )
        self.session.delete(work)  # 级联 chapter/page
        self.session.flush()

    # ---- chapter

    def create_chapter(
        self, work_id: int, name: str, dir_path: str, sort_order: int = 0
    ) -> Chapter:
        self.get_work(work_id)
        chapter = Chapter(
            work_id=work_id, name=name, dir_path=dir_path, sort_order=sort_order
        )
        self.session.add(chapter)
        self.session.flush()
        return chapter

    def get_chapter(self, chapter_id: int) -> Chapter:
        chapter = self.session.get(Chapter, chapter_id)
        if chapter is None:
            raise RepositoryError("not_found", f"chapter {chapter_id} not found")
        return chapter

    def list_chapters(self, work_id: int) -> list[Chapter]:
        return list(
            self.session.scalars(
                select(Chapter)
                .where(Chapter.work_id == work_id)
                .order_by(Chapter.sort_order, Chapter.id)
            )
        )

    def set_chapter_cover(self, chapter_id: int, file_id: str) -> Chapter:
        chapter = self.get_chapter(chapter_id)
        chapter.cover_file_id = file_id
        self.session.flush()
        return chapter

    def delete_chapter(self, chapter_id: int) -> None:
        chapter = self.get_chapter(chapter_id)
        self.session.query(ReadProgress).filter(
            ReadProgress.chapter_id == chapter_id
        ).delete(synchronize_session=False)
        self.session.delete(chapter)
        self.session.flush()

    # ---- page

    def add_page(
        self,
        chapter_id: int,
        seq: int,
        file_id: str,
        width: int | None = None,
        height: int | None = None,
    ) -> Page:
        self.get_chapter(chapter_id)
        page = Page(
            chapter_id=chapter_id, seq=seq, file_id=file_id, width=width, height=height
        )
        self.session.add(page)
        self.session.flush()
        return page

    def list_pages(self, chapter_id: int) -> list[Page]:
        return list(
            self.session.scalars(
                select(Page).where(Page.chapter_id == chapter_id).order_by(Page.seq)
            )
        )

    # ---- counts

    def update_counts(self, work_id: int) -> Work:
        """汇总章节数与页数。"""
        work = self.get_work(work_id)
        chapters = self.list_chapters(work_id)
        page_total = 0
        for chapter in chapters:
            count = int(
                self.session.scalar(
                    select(func.count()).select_from(Page).where(Page.chapter_id == chapter.id)
                )
                or 0
            )
            chapter.page_count = count
            page_total += count
        work.chapter_count = len(chapters)
        work.page_count = page_total
        self.session.flush()
        return work

    # ---- progress

    def get_progress(self, chapter_id: int) -> ReadProgress | None:
        return self.session.scalar(
            select(ReadProgress).where(ReadProgress.chapter_id == chapter_id)
        )

    def set_progress(self, chapter_id: int, last_page_seq: int) -> ReadProgress:
        """upsert：已有记录更新，不新增行。"""
        self.get_chapter(chapter_id)
        progress = self.get_progress(chapter_id)
        if progress is None:
            progress = ReadProgress(chapter_id=chapter_id, last_page_seq=last_page_seq)
            self.session.add(progress)
        else:
            progress.last_page_seq = last_page_seq
        self.session.flush()
        return progress

    def latest_progress(self) -> ReadProgress | None:
        return self.session.scalar(
            select(ReadProgress).order_by(ReadProgress.updated_at.desc()).limit(1)
        )
