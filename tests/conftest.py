"""pytest 公共夹具：每测试独立 SQLite 会话。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database.session import (  # noqa: E402
    create_db_engine,
    init_db,
    make_session_factory,
    session_scope,
)


@pytest.fixture()
def session_factory():
    engine = create_db_engine(":memory:")
    init_db(engine)
    yield make_session_factory(engine)
    engine.dispose()


@pytest.fixture()
def session(session_factory):
    with session_scope(session_factory) as s:
        yield s
