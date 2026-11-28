"""ZIP 导入服务：解析 zip → 统一 JPEG → 建库登记。"""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

from app.config import Config
from app.core.file_handler import build_filename, natural_key, to_jpeg
from app.database.repositories.import_repository import ImportRepository
from app.database.repositories.library_repository import LibraryRepository
from app.database.session import RepositoryError, session_scope
from app.services.library_service import LibraryService

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
DEFAULT_CHAPTER = "单话"


class ImportService:
    """ZIP 导入用例服务。"""

    def __init__(self, config: Config, session_factory, library_service: LibraryService):
        self.config = config
        self.session_factory = session_factory
        self.library_service = library_service

    # ---------------------------------------------------------------- 导入

    def import_zip(self, zip_path: Path, filename: str) -> dict:
        """解析 zip 并入库（同步）。返回 record dict。"""
        with session_scope(self.session_factory) as session:
            record = ImportRepository(session).create_record(filename)
            record_id = record.id

        if not zipfile.is_zipfile(zip_path):
            with session_scope(self.session_factory) as session:
                repo = ImportRepository(session)
                repo.update_record(
                    record_id, status="FAILED", error_message="not a valid zip file"
                )
                return self._record_dict(repo.get_record(record_id))
        try:
            return self._parse_and_store(zip_path, filename, record_id)
        except Exception as exc:  # noqa: BLE001 — 记录失败原因
            with session_scope(self.session_factory) as session:
                repo = ImportRepository(session)
                repo.update_record(record_id, status="FAILED", error_message=str(exc))
                return self._record_dict(repo.get_record(record_id))

    def _parse_and_store(self, zip_path: Path, filename: str, record_id: int) -> dict:
        work_name = Path(filename).stem or "未命名"
        tmp_dir = Path(self.config.upload_dir) / f"tmp_{record_id}"
        warnings: list[str] = []
        try:
            entries = self._safe_extract(zip_path, tmp_dir, warnings)
            chapters = self._classify(tmp_dir, entries, warnings)
            page_total = sum(len(v) for v in chapters.values())

            with session_scope(self.session_factory) as session:
                ImportRepository(session).update_record(
                    record_id, status="RUNNING", page_total=page_total
                )

            imported = 0
            work_id = None
            chapter_ids = []
            for chapter_name, files in chapters.items():
                count = len(files)
                out_dir = Path(self.config.library_dir) / work_name / chapter_name
                out_dir.mkdir(parents=True, exist_ok=True)
                for seq, src in enumerate(files, start=1):
                    data = to_jpeg(src.read_bytes())
                    dest = out_dir / build_filename(seq, count)
                    dest.write_bytes(data)
                    imported += 1
                # 建库登记
                with session_scope(self.session_factory) as session:
                    lib = LibraryRepository(session)
                    work = self._get_or_create_work(lib, work_name)
                    work_id = work.id
                    for old in lib.list_chapters(work.id):
                        if old.name == chapter_name:
                            lib.delete_chapter(old.id)
                    chapter = lib.create_chapter(
                        work.id,
                        chapter_name,
                        f"{work_name}/{chapter_name}",
                        sort_order=len(lib.list_chapters(work.id)),
                    )
                    chapter_ids.append(chapter.id)
                    for seq in range(1, count + 1):
                        file_id = f"{work_name}/{chapter_name}/{build_filename(seq, count)}"
                        lib.add_page(chapter.id, seq, file_id)
                    lib.update_counts(work.id)
                    cover = self.library_service._ensure_cover(lib, work)
                    if cover:
                        lib.set_work_cover(work.id, cover)

            message = ("; ".join(warnings)) if warnings else ""
            with session_scope(self.session_factory) as session:
                repo = ImportRepository(session)
                repo.update_record(
                    record_id,
                    status="FINISHED",
                    parsed_work_id=work_id,
                    page_imported=imported,
                    error_message=message,
                )
                return self._record_dict(repo.get_record(record_id))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _safe_extract(
        self, zip_path: Path, tmp_dir: Path, warnings: list[str]
    ) -> list[tuple[str, Path]]:
        """安全解压：拒绝 .. 与绝对路径；返回 (条目相对路径, 解压路径)。"""
        extracted: list[tuple[str, Path]] = []
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                name = info.filename
                if name.endswith("/"):
                    continue
                pure = Path(name)
                if pure.is_absolute() or ".." in pure.parts or name.startswith(("\\", "/")):
                    raise RepositoryError(
                        "bad_request", f"unsafe zip entry rejected: {name}"
                    )
                target = tmp_dir / pure
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                extracted.append((name, target))
        return extracted

    def _classify(
        self, tmp_dir: Path, entries: list[tuple[str, Path]], warnings: list[str]
    ) -> dict[str, list[Path]]:
        """ZIP 结构识别 → {章节名: [图片文件…]}（自然序）。"""
        chapters: dict[str, list[Path]] = {}
        root_images: list[Path] = []
        sub_dirs: set[str] = set()
        ignored = 0
        for name, path in entries:
            rel = Path(name)
            if path.suffix.lower() not in IMAGE_EXTS:
                ignored += 1
                continue
            if len(rel.parts) == 1:
                root_images.append(path)
            else:
                sub_dirs.add(rel.parts[0])
                if len(rel.parts) > 2:
                    warnings.append(f"nested dir flattened: {name}")
                chapters.setdefault(rel.parts[0], []).append(path)
        if ignored:
            warnings.append(f"ignored {ignored} non-image file(s)")

        if root_images and not sub_dirs:
            chapters[DEFAULT_CHAPTER] = root_images
        elif root_images and sub_dirs:
            warnings.append("root images mixed with subdirs, assigned to 单话")
            chapters.setdefault(DEFAULT_CHAPTER, []).extend(root_images)
        for key in chapters:
            chapters[key] = sorted(chapters[key], key=lambda p: natural_key(p.name))
        return chapters

    def _get_or_create_work(self, lib: LibraryRepository, name: str):
        for work in lib.list_works():
            if work.dir_path == name and work.source == "import":
                return work
        return lib.create_work(name, name, source="import")

    # ---------------------------------------------------------------- 记录

    def list_records(self) -> list[dict]:
        with session_scope(self.session_factory) as session:
            return [
                self._record_dict(r) for r in ImportRepository(session).list_records()
            ]

    def get_record(self, record_id: int) -> dict:
        with session_scope(self.session_factory) as session:
            return self._record_dict(ImportRepository(session).get_record(record_id))

    @staticmethod
    def _record_dict(record) -> dict:
        return {
            "record_id": record.id,
            "filename": record.filename,
            "status": record.status,
            "parsed_work_id": record.parsed_work_id,
            "page_total": record.page_total,
            "page_imported": record.page_imported,
            "error_message": record.error_message,
            "create_time": record.create_time.isoformat() if record.create_time else None,
        }
