import os
import uuid
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PG_URL = os.environ.get("VSIM_TEST_POSTGRES_URL")  # e.g. postgresql+psycopg://user:pw@localhost:5432/postgres


@pytest.fixture
def repo_root() -> Path:
    return REPO


@pytest.fixture
def new_store_url(tmp_path):
    """Factory for a fresh, empty database URL: a SQLite file by default.

    With ``VSIM_TEST_POSTGRES_URL`` set, every call creates its own throw-away PostgreSQL database instead, so the
    store and API tests run unchanged against PostgreSQL (``make test-postgres``).
    """
    created: list[str] = []

    def make() -> str:
        if not PG_URL:
            return f"sqlite:///{tmp_path}/{uuid.uuid4().hex[:8]}.db"
        import sqlalchemy as sa

        name = "vsim_t_" + uuid.uuid4().hex[:10]
        admin = sa.create_engine(PG_URL, isolation_level="AUTOCOMMIT")
        with admin.connect() as c:
            c.execute(sa.text(f'CREATE DATABASE "{name}"'))
        admin.dispose()
        created.append(name)
        return sa.engine.make_url(PG_URL).set(database=name).render_as_string(hide_password=False)

    yield make
    if created:
        import sqlalchemy as sa

        admin = sa.create_engine(PG_URL, isolation_level="AUTOCOMMIT")
        with admin.connect() as c:
            for name in created:
                c.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
