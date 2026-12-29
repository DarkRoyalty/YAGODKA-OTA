import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import ChannelRecord

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./yagodka_ota.db")
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def initialize_database() -> None:
    """Seed required release channels after schema migrations have been applied."""
    with SessionLocal() as session:
        defaults = (
            ("stable-akane", "stable", "akane"),
            ("stable-vk-stock", "stable", "vk-stock"),
            ("beta-akane", "beta", "akane"),
            ("beta-vk-stock", "beta", "vk-stock"),
        )
        for channel_id, track, variant in defaults:
            if session.get(ChannelRecord, channel_id) is None:
                session.add(ChannelRecord(id=channel_id, track=track, variant=variant))
        session.commit()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
