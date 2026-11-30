"""SQLAlchemy PostgreSQL engine and session factory."""

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from dwg.config import settings


def _synchronous_database_url() -> str:
    if not settings.DATABASE_URL:
        raise RuntimeError("DATABASE_URL is required when REPOSITORY_BACKEND=postgres")

    url = settings.DATABASE_URL
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return url


engine = create_engine(_synchronous_database_url()) if settings.REPOSITORY_BACKEND.lower() == "postgres" else None
SessionLocal = sessionmaker(bind=engine, class_=Session, expire_on_commit=False) if engine is not None else None


def get_db() -> Iterator[Session | None]:
    if SessionLocal is None:
        yield None
        return

    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
