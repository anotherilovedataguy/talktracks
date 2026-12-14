"""Programmatic Alembic access, so `talktrack db upgrade` works from an installed package."""
from pathlib import Path

from alembic import command
from alembic.config import Config
from .db import normalize_url


def alembic_config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    cfg.set_main_option("sqlalchemy.url", normalize_url(url).replace("%", "%%"))
    return cfg


def upgrade(url: str, revision: str = "head"):
    command.upgrade(alembic_config(url), revision)


def downgrade(url: str, revision: str):
    command.downgrade(alembic_config(url), revision)
