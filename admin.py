"""Administrator commands for the Telegram PvP bot.

Configure the allowlist as ADMIN_IDS="123456789,987654321" in the service
environment, or as ADMIN_IDS in the local keys.py file.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any, Callable

from aiogram import Dispatcher
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from battle import Battle as OnlineBattle
from database.db import (
    Battle,
    BattleAction,
    BattleParticipant,
    CharacterStats,
    Player,
    PlayerStats,
    get_session_factory,
    record_admin_action,
)

logger = logging.getLogger(__name__)

ADMIN_HELP = (
    "Команды администратора:\n"
    "/admin battles — активные бои\n"
    "/admin user <user_id или @username> — карточка игрока\n"
    "/admin force_end <battle_id> <winner_id> — завершить активный бой\n"
    "/admin log <battle_id> — история действий боя"
)


def _admin_ids() -> set[int]:
    value = os.environ.get("ADMIN_IDS")
    if value is None:
        try:
            import keys
        except ModuleNotFoundError as exc:
            if exc.name != "keys":
                raise
            value = ""
        else:
            value = getattr(keys, "ADMIN_IDS", "")
    if isinstance(value, int):
        return {value}
    if isinstance(value, (list, tuple, set)):
        raw_ids = value
    else:
        raw_ids = str(value).replace(";", ",").split(",")
    result: set[int] = set()
    for raw_id in raw_ids:
        try:
            candidate = int(str(raw_id).strip())
        except (TypeError, ValueError):
            continue
        if candidate > 0:
            result.add(candidate)
    return result


def _display_player(entry: dict[str, Any]) -> str:
    return str(
        entry.get("game_nickname")
        or entry.get("display_name")
        or (f"@{entry['username']}" if entry.get("username") else entry.get("telegram_id"))
    )


def _timestamp(value: datetime | None) -> str:
    if value is None:
        return "неизвестно"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


async def _send_chunks(message: Message, text: str) -> None:
    limit = 3800
    while text:
        if len(text) <= limit:
            await message.answer(text)
            break
        split_at = text.rfind("\n", 0, limit)
        if split_at < 1:
            split_at = limit
        await message.answer(text[:split_at])
        text = text[split_at:].lstrip("\n")


async def _show_battles(message: Message, matches: dict[int, dict[str, object]]) -> None:
    rows = []
    for runtime_id, match in sorted(matches.items()):
        battle = match.get("battle")
        players = match.get("player_data", [])
        if not isinstance(players, list):
            players = []
        names = [_display_player(item) for item in players if isinstance(item, dict)]
        names.extend(["неизвестный игрок"] * max(0, 2 - len(names)))
        selected = match.get("selected", [])
        character_codes = selected if isinstance(selected, list) else []
        char_text = ", ".join(str(code or "выбирает") for code in character_codes)
        if isinstance(battle, OnlineBattle):
            order = battle.declaration_order()
            active_index = order[len(battle.pending)] if len(battle.pending) < 2 else None
            current = names[active_index] if active_index is not None else "разрешение раунда"
            state = f"раунд {battle.round_no}; выбирает {current}"
        else:
            state = "выбор персонажей"
        battle_id = match.get("db_battle_id", runtime_id)
        rows.append(
            f"Бой #{battle_id}: {names[0]} vs {names[1]}\n"
            f"Персонажи: {char_text}; {state}\n"
            f"Последнее действие: {_timestamp(match.get('last_action_at'))}"
        )
    await _send_chunks(message, "\n\n".join(rows) if rows else "Активных боёв нет.")


async def _show_user(
    message: Message,
    selector: str,
    matches: dict[int, dict[str, object]],
) -> None:
    Session = get_session_factory()
    async with Session() as session:
        if selector.startswith("@"):
            username = selector[1:].casefold()
            player = await session.scalar(
                select(Player).where(func.lower(Player.username) == username)
            )
        else:
            try:
                telegram_id = int(selector)
            except ValueError:
                await message.answer("Укажи Telegram ID или @username игрока.")
                return
            player = await session.scalar(
                select(Player).where(Player.telegram_id == telegram_id)
            )
        if player is None:
            await message.answer("Игрок не найден в базе.")
            return

        stats = await session.get(PlayerStats, player.id)
        character_rows = list(
            (await session.scalars(
                select(CharacterStats)
                .where(CharacterStats.player_id == player.id)
                .order_by(CharacterStats.wins.desc())
            )).all()
        )
        battles = list(
            (await session.scalars(
                select(Battle)
                .join(BattleParticipant)
                .where(BattleParticipant.player_id == player.id)
                .options(
                    selectinload(Battle.participants).selectinload(BattleParticipant.player),
                    selectinload(Battle.actions),
                )
                .order_by(Battle.started_at.desc())
                .limit(50)
            )).unique().all()
        )
        summary = (
            f"Игрок: {player.game_nickname or 'без игрового ника'}\n"
            f"Telegram ID: {player.telegram_id}\n"
            f"Username: @{player.username or 'не задан'}\n"
            f"Результаты: {stats.wins if stats else 0} побед, "
            f"{stats.losses if stats else 0} поражений, {stats.draws if stats else 0} ничьих\n"
        )
        if character_rows:
            summary += "Персонажи: " + "; ".join(
                f"{row.character_code} ({row.wins}/{row.losses}/{row.draws})"
                for row in character_rows
            ) + "\n"
        completed = [item for item in battles if item.status == "completed"]
        if completed:
            average_actions = sum(len(item.actions) for item in completed) / len(completed)
            summary += f"Среднее действий за бой: {average_actions:.1f}\n"
        else:
            summary += "Среднее действий за бой: пока нет данных\n"
        active = [
            match
            for match in matches.values()
            if player.telegram_id in match.get("players", [])
        ]
        if active:
            ids = [str(match.get("db_battle_id", match.get("id", "?"))) for match in active]
            summary += "Активный бой: " + ", ".join(f"#{item}" for item in ids)
        else:
            summary += "Активный бой: нет"
        if battles:
            summary += "\nПоследние бои:"
            for item in battles[:10]:
                own = next(
                    (part for part in item.participants if part.player_id == player.id),
                    None,
                )
                outcome = own.outcome if own else "неизвестно"
                summary += (
                    f"\n#{item.id} — {outcome}, действий: {len(item.actions)}, "
                    f"начат: {_timestamp(item.started_at)}"
                )
    await _send_chunks(message, summary)


async def _show_battle_log(message: Message, battle_id: int) -> None:
    Session = get_session_factory()
    async with Session() as session:
        battle = await session.scalar(
            select(Battle)
            .where(Battle.id == battle_id)
            .options(
                selectinload(Battle.participants).selectinload(BattleParticipant.player),
                selectinload(Battle.actions)
                .selectinload(BattleAction.participant)
                .selectinload(BattleParticipant.player),
            )
        )
        if battle is None:
            await message.answer("Бой не найден в истории БД.")
            return
        names = ", ".join(
            f"{part.player.game_nickname or part.player.username or part.player.telegram_id}"
            f" ({part.character_code})"
            for part in battle.participants
        )
        lines = [
            f"Бой #{battle.id} — {battle.status}; результат: {battle.result_type or '—'}",
            f"Игроки: {names}",
            f"Правила: {battle.rules_version or 'не указаны'}; начало: {_timestamp(battle.started_at)}",
        ]
        if not battle.actions:
            lines.append("Записанных ходов нет.")
        for action in battle.actions:
            actor = action.participant.player
            actor_name = actor.game_nickname or actor.username or str(actor.telegram_id)
            details = action.details or {}
            lines.append(
                f"\nДействие #{action.action_no}, раунд {action.turn_no}: "
                f"{actor_name} — {action.action_code} ({_timestamp(action.created_at)})"
            )
            events = details.get("events", [])
            if events:
                lines.extend(f"  {event}" for event in events)
            if "hp" in details:
                lines.append(f"  HP после действия: {details['hp']}")
            if "cooldowns" in details:
                lines.append(f"  КД: {details['cooldowns']}")
    await _send_chunks(message, "\n".join(lines))


def register_admin_handlers(
    dp: Dispatcher,
    *,
    get_matches: Callable[[], dict[int, dict[str, object]]],
    finish_match: Callable[..., Any],
) -> None:
    @dp.message(Command("admin"))
    async def admin_command(message: Message) -> None:
        if message.from_user is None:
            await message.answer("Доступ запрещён.")
            return

        arguments = (message.text or "").partition(" ")[2].strip().split()
        command = arguments[0].lower() if arguments else "help"
        parameters = {"arguments": arguments[1:], "chat_id": message.chat.id}
        allowed = message.from_user.id in _admin_ids()
        if not allowed:
            parameters["denied"] = True
            logger.warning(
                "Admin command denied: user_id=%s command=%s",
                message.from_user.id,
                command,
            )
        await record_admin_action(
            message.from_user.id, f"/admin {command}", parameters
        )
        if not allowed:
            await message.answer("Доступ запрещён.")
            return

        matches = get_matches()
        if command in ("help", ""):
            await message.answer(ADMIN_HELP)
        elif command == "battles":
            await _show_battles(message, matches)
        elif command == "user":
            if len(arguments) != 2:
                await message.answer("Использование: /admin user <user_id или @username>")
            else:
                await _show_user(message, arguments[1], matches)
        elif command == "log":
            if len(arguments) != 2 or not arguments[1].isdigit():
                await message.answer("Использование: /admin log <battle_id>")
            else:
                await _show_battle_log(message, int(arguments[1]))
        elif command == "force_end":
            if len(arguments) != 3 or not all(item.isdigit() for item in arguments[1:]):
                await message.answer(
                    "Использование: /admin force_end <battle_id> <winner_id>"
                )
                return
            requested_id, winner_id = map(int, arguments[1:])
            match = next(
                (
                    item for runtime_id, item in matches.items()
                    if int(item.get("db_battle_id", runtime_id)) == requested_id
                ),
                None,
            )
            if match is None or not isinstance(match.get("battle"), OnlineBattle):
                await message.answer("Активный бой с таким ID не найден.")
                return
            players = match.get("players", [])
            if winner_id not in players:
                await message.answer("Победитель должен быть участником этого боя.")
                return
            async with match["lock"]:
                await finish_match(message.bot, match, list(players).index(winner_id), "admin_force_end")
            await message.answer(f"Бой #{requested_id} принудительно завершён.")
            admin_chat = os.environ.get("ADMIN_CHAT_ID")
            if not admin_chat:
                try:
                    import keys
                except ModuleNotFoundError as exc:
                    if exc.name != "keys":
                        raise
                else:
                    admin_chat = getattr(keys, "ADMIN_CHAT_ID", "")
            if admin_chat:
                try:
                    await message.bot.send_message(
                        int(admin_chat),
                        f"Администратор {message.from_user.id} завершил бой #{requested_id}; "
                        f"победитель ID {winner_id}.",
                    )
                except (TypeError, ValueError):
                    logger.error("ADMIN_CHAT_ID must be a Telegram chat ID")
                except Exception:
                    logger.exception("Unable to send critical admin notification")
        else:
            await message.answer("Неизвестная команда.\n\n" + ADMIN_HELP)
