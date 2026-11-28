"""导入记录 Repository。"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.entities import ImportRecord
from app.database.session import RepositoryError


class ImportRepository:
    """import_record 持久化。"""

    def __init__(self, session: Session):
        self.session = session

    def create_record(self, filename: str) -> ImportRecord:
        record = ImportRecord(filename=filename, status="PENDING")
        self.session.add(record)
        self.session.flush()
        return record

    def get_record(self, record_id: int) -> ImportRecord:
        record = self.session.get(ImportRecord, record_id)
        if record is None:
            raise RepositoryError("not_found", f"import_record {record_id} not found")
        return record

    def update_record(self, record_id: int, **fields: object) -> ImportRecord:
        record = self.get_record(record_id)
        for key, value in fields.items():
            if not hasattr(record, key):
                raise RepositoryError("bad_request", f"unknown import_record field {key}")
            setattr(record, key, value)
        self.session.flush()
        return record

    def list_records(self) -> list[ImportRecord]:
        return list(
            self.session.scalars(select(ImportRecord).order_by(ImportRecord.id.desc()))
        )
