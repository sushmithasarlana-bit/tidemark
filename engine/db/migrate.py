from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

from engine.config import get_settings

ROOT = Path(__file__).resolve().parents[2]


def run_migrations(url: str | None = None) -> None:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "engine" / "db" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", (url or get_settings().sqlalchemy_url).replace("%", "%%"))
    command.upgrade(cfg, "head")
