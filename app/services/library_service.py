"""作品域服务：入库登记、书架/目录/页查询、封面、删除。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from app.config import Config
from app.core.file_handler import make_thumbnail, natural_key
from app.database.entities import Chapter, Page, Work
from app.database.repositories.library_repository import LibraryRepository
from app.database.session import RepositoryError, session_scope


@dataclass
class ProgressSummary:
    chapter_id: int
    chapter_name: str
    last_page_seq: int


@dataclass
class WorkDTO:
    work_id: int
    name: str
    cover_url: str
    chapter_count: int
    page_count: int
    source: str
    progress: ProgressSummary | None


@dataclass
class ChapterDTO:
    chapter_id: int
    name: str
    page_count: int
    cover_url: str
    is_finished: bool
    last_page_seq: int


class LibraryService:
    """作品域用例服务。"""

    def __init__(self, config: Config, session_factory):
        self.config = config
        self.session_factory = session_factory

    # ---------------------------------------------------------------- 入库

    def ingest_task(self, task_id: int) -> dict:
        """下载完成任务 → 作品域登记。幂等（同名 chapter 重建）。"""
        from app.database.repositories.download_repository import DownloadRepository

        with session_scope(self.session_factory) as session:
            dl_repo = DownloadRepository(session)
            lib = LibraryRepository(session)
            task = dl_repo.get_task(task_id)
            save_dir = Path(self.config.library_dir) / task.save_path
            files = sorted(
                (p for p in save_dir.iterdir() if p.suffix.lower() == ".jpg"),
                key=lambda p: natural_key(p.name),
            ) if save_dir.is_dir() else []

            if task.parent_dir:
                work_name, work_dir = task.parent_dir, task.parent_dir
                chapter_name = task.name
            else:
                work_name, work_dir = task.name, task.save_path
                chapter_name = task.name

            work = self._get_or_create_work(lib, work_name, work_dir)
            # 幂等：同名 chapter 先删再建
            for old in lib.list_chapters(work.id):
                if old.name == chapter_name:
                    lib.delete_chapter(old.id)
            chapter = lib.create_chapter(
                work.id, chapter_name, task.save_path, sort_order=len(lib.list_chapters(work.id))
            )
            for seq, path in enumerate(files, start=1):
                width = height = None
                try:
                    with Image.open(path) as img:
                        width, height = img.size
                except Exception:
                    pass
                file_id = path.relative_to(self.config.library_dir).as_posix()
                lib.add_page(chapter.id, seq, file_id, width, height)
            lib.update_counts(work.id)
            cover = self._ensure_cover(lib, work)
            if cover:
                lib.set_work_cover(work.id, cover)
            dl_repo.update_task(task_id, work_id=work.id, chapter_id=chapter.id)
            return {
                "work_id": work.id,
                "chapter_id": chapter.id,
                "page_count": len(files),
            }

    def _get_or_create_work(self, lib: LibraryRepository, name: str, dir_path: str) -> Work:
        for work in lib.list_works():
            if work.dir_path == dir_path and work.source == "download":
                return work
        return lib.create_work(name, dir_path, source="download")

    def _ensure_cover(self, lib: LibraryRepository, work: Work) -> str:
        """生成/复用封面缩略图，返回 cover_file_id。"""
        chapters = lib.list_chapters(work.id)
        if not chapters:
            return work.cover_file_id or ""
        pages = lib.list_pages(chapters[0].id)
        if not pages:
            return work.cover_file_id or ""
        cover_rel = f".covers/{work.id}.jpg"
        cover_path = Path(self.config.library_dir) / cover_rel
        if not cover_path.is_file():
            src = self.resolve_page(pages[0].file_id)
            cover_path.parent.mkdir(parents=True, exist_ok=True)
            cover_path.write_bytes(make_thumbnail(src.read_bytes(), width=480))
        return cover_rel

    # ---------------------------------------------------------------- 查询

    def list_works(self) -> list[WorkDTO]:
        with session_scope(self.session_factory) as session:
            lib = LibraryRepository(session)
            result: list[WorkDTO] = []
            for work in lib.list_works():
                progress = self._progress_summary(lib, work)
                result.append(
                    WorkDTO(
                        work_id=work.id,
                        name=work.name,
                        cover_url=work.cover_file_id,
                        chapter_count=work.chapter_count,
                        page_count=work.page_count,
                        source=work.source,
                        progress=progress,
                    )
                )
            return result

    def _progress_summary(self, lib: LibraryRepository, work: Work) -> ProgressSummary | None:
        latest = lib.latest_progress()
        if latest is None:
            return None
        chapter = lib.get_chapter(latest.chapter_id)
        if chapter.work_id != work.id:
            # 找该 work 下最近进度
            for ch in lib.list_chapters(work.id):
                p = lib.get_progress(ch.id)
                if p:
                    return ProgressSummary(ch.id, ch.name, p.last_page_seq)
            return None
        return ProgressSummary(chapter.id, chapter.name, latest.last_page_seq)

    def get_work(self, work_id: int) -> dict:
        with session_scope(self.session_factory) as session:
            lib = LibraryRepository(session)
            work = lib.get_work(work_id)
            chapters = []
            for ch in lib.list_chapters(work_id):
                pages = lib.list_pages(ch.id)
                progress = lib.get_progress(ch.id)
                last_seq = progress.last_page_seq if progress else 0
                chapters.append(
                    {
                        "chapter_id": ch.id,
                        "name": ch.name,
                        "page_count": ch.page_count,
                        "cover_url": ch.cover_file_id or (pages[0].file_id if pages else ""),
                        "is_finished": ch.page_count > 0 and last_seq >= ch.page_count,
                        "last_page_seq": last_seq,
                    }
                )
            return {
                "work_id": work.id,
                "name": work.name,
                "cover_url": work.cover_file_id,
                "source": work.source,
                "chapter_count": work.chapter_count,
                "page_count": work.page_count,
                "chapters": chapters,
            }

    def list_pages(self, chapter_id: int) -> list[dict]:
        with session_scope(self.session_factory) as session:
            lib = LibraryRepository(session)
            lib.get_chapter(chapter_id)  # 404 校验
            return [
                {
                    "seq": p.seq,
                    "file_id": p.file_id,
                    "width": p.width,
                    "height": p.height,
                }
                for p in lib.list_pages(chapter_id)
            ]

    def get_chapter_info(self, chapter_id: int) -> dict:
        """章节归属信息（work_id / chapter_name），供阅读页目录返回与标题用。"""
        with session_scope(self.session_factory) as session:
            chapter = LibraryRepository(session).get_chapter(chapter_id)
            return {"work_id": chapter.work_id, "chapter_name": chapter.name}

    def resolve_page(self, file_id: str) -> Path:
        """file_id → 绝对路径；拒绝路径穿越。"""
        if not file_id or ".." in file_id or file_id.startswith(("/", "\\")):
            raise RepositoryError("bad_request", f"invalid file_id: {file_id!r}")
        base = Path(self.config.library_dir).resolve()
        target = (base / file_id).resolve()
        if not str(target).startswith(str(base)):
            raise RepositoryError("bad_request", f"path traversal rejected: {file_id!r}")
        if not target.is_file():
            raise RepositoryError("not_found", f"page not found: {file_id}")
        return target

    # ---------------------------------------------------------------- 删除

    def delete_work(self, work_id: int) -> None:
        with session_scope(self.session_factory) as session:
            LibraryRepository(session).delete_work(work_id)

    def delete_chapter(self, chapter_id: int) -> None:
        with session_scope(self.session_factory) as session:
            lib = LibraryRepository(session)
            chapter = lib.get_chapter(chapter_id)
            lib.delete_chapter(chapter_id)
            lib.update_counts(chapter.work_id)
