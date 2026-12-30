import logging
import os
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, selectinload

try:
    from keys import DATABASE_URL as LOCAL_DATABASE_URL
except ModuleNotFoundError as exc:
    if exc.name != "keys":
        raise
    LOCAL_DATABASE_URL = ""

DATABASE_URL = os.environ.get("DATABASE_URL", LOCAL_DATABASE_URL)

logger = logging.getLogger(__name__)
engine: AsyncEngine | None = None
session_factory: async_sessionmaker[AsyncSession] | None = None


class Base(DeclarativeBase):
    pass


class Player(Base):
    __tablename__ = "players"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    game_nickname: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    game_accounts: Mapped[list["GameAccount"]] = relationship(
        back_populates="player", cascade="all, delete-orphan"
    )


class GameAccount(Base):
    __tablename__ = "game_accounts"
    __table_args__ = (UniqueConstraint("external_id", name="uq_game_accounts_external_id"),)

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


class Battle(Base):
    __tablename__ = "battles"

    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(String(16), default="in_progress", index=True)
    result_type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    winner_player_id: Mapped[int | None] = mapped_column(
        ForeignKey("players.id", ondelete="SET NULL"), nullable=True
    )
    rules_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    state: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    state_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    participants: Mapped[list["BattleParticipant"]] = relationship(
        back_populates="battle", cascade="all, delete-orphan", order_by="BattleParticipant.seat"
    )
    actions: Mapped[list["BattleAction"]] = relationship(
        back_populates="battle", cascade="all, delete-orphan", order_by="BattleAction.action_no"
    )


class BattleParticipant(Base):
    __tablename__ = "battle_participants"
    __table_args__ = (
        UniqueConstraint("battle_id", "player_id", name="uq_battle_participant_player"),
        UniqueConstraint("battle_id", "seat", name="uq_battle_participant_seat"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    battle_id: Mapped[int] = mapped_column(ForeignKey("battles.id", ondelete="CASCADE"), index=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"), index=True)
    seat: Mapped[int] = mapped_column(Integer)
    character_code: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str | None] = mapped_column(String(8), nullable=True)

    battle: Mapped[Battle] = relationship(back_populates="participants")
    player: Mapped[Player] = relationship()


class BattleAction(Base):
    __tablename__ = "battle_actions"
    __table_args__ = (
        UniqueConstraint("battle_id", "action_no", name="uq_battle_action_order"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    battle_id: Mapped[int] = mapped_column(ForeignKey("battles.id", ondelete="CASCADE"), index=True)
    action_no: Mapped[int] = mapped_column(Integer)
    turn_no: Mapped[int] = mapped_column(Integer)
    participant_id: Mapped[int] = mapped_column(
        ForeignKey("battle_participants.id", ondelete="CASCADE"), index=True
    )
    action_code: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    battle: Mapped[Battle] = relationship(back_populates="actions")
    participant: Mapped[BattleParticipant] = relationship()


class PlayerStats(Base):
    __tablename__ = "player_stats"

    player_id: Mapped[int] = mapped_column(
        ForeignKey("players.id", ondelete="CASCADE"), primary_key=True
    )
    wins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    losses: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    draws: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    player: Mapped[Player] = relationship()


class CharacterStats(Base):
    __tablename__ = "character_stats"
    __table_args__ = (
        UniqueConstraint("player_id", "character_code", name="uq_character_stats_player_character"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(
        ForeignKey("players.id", ondelete="CASCADE"), index=True
    )
    character_code: Mapped[str] = mapped_column(String(64))
    wins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    losses: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    draws: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    player: Mapped[Player] = relationship()


class AdminLog(Base):
    __tablename__ = "admin_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_telegram_id: Mapped[int] = mapped_column(BigInteger, index=True)
    command: Mapped[str] = mapped_column(String(64), index=True)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


async def record_admin_action(
    admin_telegram_id: int, command: str, parameters: dict[str, Any] | None = None
) -> None:
    Session = get_session_factory()
    async with Session.begin() as session:
        session.add(
            AdminLog(
                admin_telegram_id=admin_telegram_id,
                command=command,
                parameters=parameters or {},
            )
        )

async def connect_db() -> AsyncEngine:
    global engine, session_factory

    if engine is None:
        if not DATABASE_URL or "USER:PASSWORD@HOST" in DATABASE_URL or "/DATABASE" in DATABASE_URL:
            raise RuntimeError(
                "Set DATABASE_URL in keys.py to your PostgreSQL connection string."
            )
        engine = create_async_engine(DATABASE_URL, pool_pre_ping=True)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.exec_driver_sql(
            "ALTER TABLE players ADD COLUMN IF NOT EXISTS game_nickname VARCHAR(32)"
        )
        await connection.exec_driver_sql(
            "ALTER TABLE players ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT FALSE"
        )
        await connection.exec_driver_sql(
            "ALTER TABLE players ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now()"
        )
        await connection.exec_driver_sql(
            "ALTER TABLE battles ADD COLUMN IF NOT EXISTS state JSONB"
        )
        await connection.exec_driver_sql(
            "ALTER TABLE battles ADD COLUMN IF NOT EXISTS state_version INTEGER NOT NULL DEFAULT 0"
        )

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


async def get_or_create_player(telegram_id: int, username: str | None) -> int:
    Session = get_session_factory()
    async with Session.begin() as session:
        statement = (
            insert(Player)
            .values(telegram_id=telegram_id, username=username)
            .on_conflict_do_update(
                index_elements=[Player.telegram_id], set_={"username": username}
            )
            .returning(Player.id)
        )
        return int(await session.scalar(statement))


async def get_game_nickname(telegram_id: int) -> str | None:
    Session = get_session_factory()
    async with Session() as session:
        return await session.scalar(
            select(Player.game_nickname).where(Player.telegram_id == telegram_id)
        )


async def set_game_nickname(telegram_id: int, nickname: str) -> None:
    Session = get_session_factory()
    async with Session.begin() as session:
        player = await session.scalar(
            select(Player).where(Player.telegram_id == telegram_id)
        )
        if player is None:
            raise LookupError("Player profile does not exist")
        player.game_nickname = nickname


async def get_player_stats(telegram_id: int) -> tuple[PlayerStats | None, list[CharacterStats]]:
    Session = get_session_factory()
    async with Session() as session:
        player = await session.scalar(
            select(Player).where(Player.telegram_id == telegram_id)
        )
        if player is None:
            return None, []
        overall = await session.get(PlayerStats, player.id)
        per_character = list(
            (await session.scalars(
                select(CharacterStats)
                .where(CharacterStats.player_id == player.id)
                .order_by(CharacterStats.character_code)
            )).all()
        )
        return overall, per_character


async def get_player_battle_history(telegram_id: int, limit: int = 20) -> list[Battle]:
    Session = get_session_factory()
    async with Session() as session:
        player = await session.scalar(
            select(Player).where(Player.telegram_id == telegram_id)
        )
        if player is None:
            return []
        result = await session.scalars(
            select(Battle)
            .join(BattleParticipant)
            .where(BattleParticipant.player_id == player.id)
            .options(
                selectinload(Battle.participants).selectinload(BattleParticipant.player),
                selectinload(Battle.actions).selectinload(BattleAction.participant),
            )
            .order_by(Battle.started_at.desc())
            .limit(max(1, min(limit, 100)))
        )
        return list(result.unique().all())


async def get_top_players(limit: int = 10) -> list[tuple[str, int]]:
    """Return wins eligible for /top, applying the daily opponent cap."""
    Session = get_session_factory()
    async with Session() as session:
        result = await session.scalars(
            select(Battle)
            .where(Battle.status == "completed", Battle.result_type == "normal")
            .options(
                selectinload(Battle.participants).selectinload(BattleParticipant.player),
                selectinload(Battle.actions),
            )
            .order_by(Battle.finished_at.asc())
        )
        pair_day_wins: dict[tuple[int, int, object], int] = {}
        scores: dict[int, tuple[str, int]] = {}
        for battle in result.unique().all():
            if not battle.actions or max(action.turn_no for action in battle.actions) < 3:
                continue
            winner = next((part for part in battle.participants if part.outcome == "win"), None)
            loser = next((part for part in battle.participants if part.outcome == "loss"), None)
            if winner is None or loser is None or battle.finished_at is None:
                continue
            day = battle.finished_at.date()
            opponent_pair = tuple(sorted((winner.player_id, loser.player_id)))
            key = (opponent_pair[0], opponent_pair[1], day)
            if pair_day_wins.get(key, 0) >= 5:
                continue
            pair_day_wins[key] = pair_day_wins.get(key, 0) + 1
            player = winner.player
            label = player.game_nickname or (f"@{player.username}" if player.username else str(player.telegram_id))
            old_label, points = scores.get(player.id, (label, 0))
            scores[player.id] = (old_label, points + 1)
        return sorted(scores.values(), key=lambda row: (-row[1], row[0].casefold()))[:max(1, min(limit, 100))]


async def create_battle(
    participants: list[tuple[int, str]], rules_version: str | None = None,
    state: dict[str, Any] | None = None,
) -> int:
    if len(participants) < 2:
        raise ValueError("A battle needs at least two participants")
    if len({telegram_id for telegram_id, _ in participants}) != len(participants):
        raise ValueError("A player cannot participate twice in the same battle")

    Session = get_session_factory()
    async with Session.begin() as session:
        telegram_ids = [telegram_id for telegram_id, _ in participants]
        players = list((await session.scalars(
            select(Player)
            .where(Player.telegram_id.in_(telegram_ids))
            .order_by(Player.id)
            .with_for_update()
        )).all())
        players_by_telegram_id = {player.telegram_id: player for player in players}
        missing_ids = set(telegram_ids) - set(players_by_telegram_id)
        if missing_ids:
            raise LookupError(f"Unregistered Telegram IDs: {sorted(missing_ids)}")
        active_id = await session.scalar(
            select(BattleParticipant.id)
            .join(Battle, Battle.id == BattleParticipant.battle_id)
            .where(
                BattleParticipant.player_id.in_([player.id for player in players]),
                Battle.status == "in_progress",
            )
            .limit(1)
        )
        if active_id is not None:
            raise ValueError("A player already has an active battle")

        battle = Battle(rules_version=rules_version, state=state)
        session.add(battle)
        await session.flush()
        for seat, (telegram_id, character_code) in enumerate(participants, start=1):
            player = players_by_telegram_id[telegram_id]
            session.add(
                BattleParticipant(
                    battle_id=battle.id,
                    player_id=player.id,
                    seat=seat,
                    character_code=character_code,
                )
            )
        return battle.id


class StaleBattleState(RuntimeError):
    """Another bot worker committed a newer action for this battle."""


async def persist_battle_action(
    battle_id: int,
    action_no: int,
    turn_no: int,
    player_id: int,
    action_code: str,
    details: dict[str, Any],
    state: dict[str, Any],
    expected_version: int,
) -> int:
    """Atomically store one action and the matching state snapshot."""
    Session = get_session_factory()
    async with Session.begin() as session:
        battle = await session.get(Battle, battle_id, with_for_update=True)
        if battle is None or battle.status != "in_progress":
            raise ValueError("Battle is missing or already completed")
        if battle.state_version != expected_version:
            raise StaleBattleState("Battle state changed in another worker")
        participant = await session.scalar(
            select(BattleParticipant).where(
                BattleParticipant.battle_id == battle_id,
                BattleParticipant.player_id == player_id,
            )
        )
        if participant is None:
            raise LookupError("Player is not a participant in this battle")
        session.add(BattleAction(
            battle_id=battle_id,
            action_no=action_no,
            turn_no=turn_no,
            participant_id=participant.id,
            action_code=action_code,
            details=details,
        ))
        battle.state = state
        battle.state_version += 1
        return battle.state_version


async def get_active_battles() -> list[Battle]:
    Session = get_session_factory()
    async with Session() as session:
        result = await session.scalars(
            select(Battle)
            .where(Battle.status == "in_progress", Battle.state.is_not(None))
            .options(
                selectinload(Battle.participants).selectinload(BattleParticipant.player),
                selectinload(Battle.actions),
            )
            .order_by(Battle.id)
        )
        return list(result.unique().all())


async def record_battle_action(
    battle_id: int,
    action_no: int,
    turn_no: int,
    player_id: int,
    action_code: str,
    details: dict[str, Any] | None = None,
) -> None:
    Session = get_session_factory()
    async with Session.begin() as session:
        battle = await session.get(Battle, battle_id)
        if battle is None or battle.status != "in_progress":
            raise ValueError("Battle is missing or already completed")
        participant = await session.scalar(
            select(BattleParticipant).where(
                BattleParticipant.battle_id == battle_id,
                BattleParticipant.player_id == player_id,
            )
        )
        if participant is None:
            raise LookupError("Player is not a participant in this battle")
        session.add(
            BattleAction(
                battle_id=battle_id,
                action_no=action_no,
                turn_no=turn_no,
                participant_id=participant.id,
                action_code=action_code,
                details=details or {},
            )
        )


async def finish_battle(
    battle_id: int, winner_player_id: int | None, result_type: str
) -> bool:
    Session = get_session_factory()
    async with Session.begin() as session:
        battle = await session.get(Battle, battle_id, with_for_update=True)
        if battle is None:
            raise LookupError(f"Battle {battle_id} does not exist")
        if battle.status == "completed":
            return False

        participants = list(
            (await session.scalars(
                select(BattleParticipant)
                .where(BattleParticipant.battle_id == battle_id)
                .order_by(BattleParticipant.seat)
            )).all()
        )
        if len(participants) < 2:
            raise ValueError("A battle needs at least two participants to finish")
        if winner_player_id is not None and all(
            participant.player_id != winner_player_id for participant in participants
        ):
            raise ValueError("Winner must be a participant in this battle")

        battle.status = "completed"
        battle.result_type = result_type
        battle.winner_player_id = winner_player_id
        battle.finished_at = func.now()

        for participant in participants:
            outcome = (
                "draw" if winner_player_id is None
                else "win" if participant.player_id == winner_player_id
                else "loss"
            )
            participant.outcome = outcome

            counter = {"win": "wins", "loss": "losses", "draw": "draws"}[outcome]
            stats_increment = {"wins": 0, "losses": 0, "draws": 0}
            stats_increment[counter] = 1
            await session.execute(
                insert(PlayerStats)
                .values(player_id=participant.player_id, **stats_increment)
                .on_conflict_do_update(
                    index_elements=[PlayerStats.player_id],
                    set_={counter: getattr(PlayerStats, counter) + 1},
                )
            )
            await session.execute(
                insert(CharacterStats)
                .values(
                    player_id=participant.player_id,
                    character_code=participant.character_code,
                    **stats_increment,
                )
                .on_conflict_do_update(
                    index_elements=[CharacterStats.player_id, CharacterStats.character_code],
                    set_={counter: getattr(CharacterStats, counter) + 1},
                )
            )

    return True
