from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.database import Base, get_db
from app.main import create_app
from app.services.seed import seed_defaults


@pytest.fixture()
def db_session(tmp_path: Path):
    db_file = tmp_path / "test_careerpilot.db"
    os.environ["CAREERPILOT_DATABASE_URL"] = f"sqlite:///{db_file}"
    os.environ["CAREERPILOT_BACKUP_DIR"] = str(tmp_path / "backups")
    os.environ["CAREERPILOT_DOCUMENT_DIR"] = str(tmp_path / "documents")
    get_settings.cache_clear()

    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False}, future=True)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)
    Base.metadata.create_all(bind=engine)

    session = TestingSessionLocal()
    seed_defaults(session)
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db_session):
    app = create_app()

    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
