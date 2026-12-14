import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from talktrack import migrations
from talktrack.models import Base


def _cfg(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'm.db'}"
    return url, migrations.alembic_config(url)


def test_upgrade_creates_every_model_table_and_matches_models(tmp_path):
    url, cfg = _cfg(tmp_path)
    command.upgrade(cfg, "head")
    eng = sa.create_engine(url)
    assert set(Base.metadata.tables) <= set(sa.inspect(eng).get_table_names())
    with eng.connect() as c:
        diff = compare_metadata(MigrationContext.configure(c), Base.metadata)
    assert diff == [], f"models and migrations have drifted: {diff}"


def test_downgrade_to_base_removes_tables(tmp_path):
    url, cfg = _cfg(tmp_path)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    names = set(sa.inspect(sa.create_engine(url)).get_table_names())
    assert not (set(Base.metadata.tables) & names)


def test_upgrade_is_repeatable(tmp_path):
    _, cfg = _cfg(tmp_path)
    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")


def test_postgres_urls_use_psycopg3_driver():
    from talktrack.db import normalize_url
    assert normalize_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_url("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_url("postgresql+psycopg://u@/db?host=/cloudsql/x") == "postgresql+psycopg://u@/db?host=/cloudsql/x"
    assert normalize_url("sqlite:///x.db") == "sqlite:///x.db"
