import logging
import os

from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

load_dotenv()

logger = logging.getLogger(__name__)
engine: AsyncEngine | None = None
session_factory: async_sessionmaker[AsyncSession] | None = None


def get_database_url() -> str:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and configure it.")
    if database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return database_url


async def connect_db() -> AsyncEngine:
    global engine, session_factory

    if engine is None:
        engine = create_async_engine(
            get_database_url(),
            pool_size=int(os.getenv("DB_POOL_SIZE", "10")),
            max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "10")),
            pool_pre_ping=True,
        )
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with engine.connect() as connection:
        await connection.exec_driver_sql("SELECT 1")

    logger.info("Connected to PostgreSQL")
    return engine


async def close_db() -> None:
    global engine, session_factory

    if engine is not None:
        await engine.dispose()
        engine = None
        session_factory = None
        logger.info("PostgreSQL connection pool closed")


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    if session_factory is None:
        raise RuntimeError("Database is not connected. Call connect_db() first.")
    return session_factory


from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

class Base(DeclarativeBase):
    pass

class Player(Base):
    __tablename__ = "players"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)

    game_accounts: Mapped[list["GameAccount"]] = relationship(
        back_populates="player", cascade="all, delete-orphan"
    )


class GameAccount(Base):
    __tablename__ = "game_accounts"
    __table_args__ = (
        UniqueConstraint("external_id", name="uq_game_accounts_external_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(
        ForeignKey("players.id", ondelete="CASCADE"), index=True
    )
    external_id: Mapped[str] = mapped_column(String(128))
    nickname: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    player: Mapped[Player] = relationship(back_populates="game_accounts")
