"""Alembic 환경. URL 우선순위: config.attributes["db_url"] > -x db_url=... > 앱 설정 app_db_url."""
from __future__ import annotations

from logging.config import fileConfig

from alembic import context

from footmemo.common.config import get_settings
from footmemo.db.models import Base
from footmemo.db.session import make_engine

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _resolve_url() -> str:
    url = config.attributes.get("db_url")
    if url:
        return url
    url = context.get_x_argument(as_dictionary=True).get("db_url")
    if url:
        return url
    return get_settings().app_db_url


def run_migrations_offline() -> None:
    context.configure(url=_resolve_url(), target_metadata=target_metadata,
                      literal_binds=True, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = make_engine(_resolve_url())
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata,
                              render_as_batch=True, compare_type=True)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
