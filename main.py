import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message

from keys import BOT_TOKEN
from database import (
    close_db,
    connect_db,
    get_or_create_player,
    get_player_battle_history,
    get_player_stats,
    set_game_nickname,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)
dp = Dispatcher()

CHARACTER_NAMES = {
    "vivian": "Вивиан",
    "lutius": "Люциус",
    "hades": "Хадес",
    "nokturt": "Ноктюрн",
    "nocturne": "Ноктюрн",
    "morana": "Морана",
}
OUTCOME_NAMES = {
    "win": "победа",
    "loss": "поражение",
    "draw": "ничья",
}


def character_name(code: str) -> str:
    normalized = code.strip().casefold().replace(" ", "_")
    return CHARACTER_NAMES.get(normalized, code)


@dp.message(Command("start"))
async def start(message: Message) -> None:
    if message.from_user is not None:
        await get_or_create_player(message.from_user.id, message.from_user.username)
    await message.answer(
        "Привет! Я бот для пошаговых PvP-дуэлей. Используй /help, чтобы узнать команды.\n"
        "Задай игровой ник командой /nick <ник>."
    )


@dp.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(
        "Доступные команды:\n"
        "/start — начать работу с ботом\n"
        "/help — показать это сообщение\n"
        "/nick <ник> — выбрать игровой ник\n"
        "/stats — посмотреть статистику\n"
        "/history — последние бои\n"
        "/top — посмотреть рейтинг (пока не реализован)"
    )


@dp.message(Command("nick"))
async def set_nickname(message: Message) -> None:
    if message.from_user is None:
        return
    nickname = (message.text or "").partition(" ")[2].strip()
    if not nickname:
        await message.answer("Укажи ник: /nick <ник>")
        return
    if len(nickname) > 32:
        await message.answer("Ник должен быть не длиннее 32 символов.")
        return

    await get_or_create_player(message.from_user.id, message.from_user.username)
    await set_game_nickname(message.from_user.id, nickname)
    await message.answer(f"Игровой ник установлен: {nickname}")


@dp.message(Command("stats"))
async def stats(message: Message) -> None:
    if message.from_user is None:
        return
    await get_or_create_player(message.from_user.id, message.from_user.username)
    overall, characters = await get_player_stats(message.from_user.id)
    if overall is None or not (overall.wins or overall.losses or overall.draws):
        await message.answer("Пока нет завершённых боёв.")
        return

    def line(label: str, wins: int, losses: int, draws: int) -> str:
        total = wins + losses + draws
        rate = wins / total * 100 if total else 0
        return f"{label}: {wins} побед, {losses} поражений, {draws} ничьих — {rate:.1f}% побед"

    output = [line("Всего", overall.wins, overall.losses, overall.draws)]
    output.extend(
        line(character_name(row.character_code), row.wins, row.losses, row.draws)
        for row in characters
    )
    await message.answer("\n".join(output))


@dp.message(Command("history"))
async def history(message: Message) -> None:
    if message.from_user is None:
        return
    battles = await get_player_battle_history(message.from_user.id, limit=10)
    if not battles:
        await message.answer("История боёв пока пуста.")
        return

    lines = []
    for battle in battles:
        own = next(
            participant for participant in battle.participants
            if participant.player.telegram_id == message.from_user.id
        )
        opponent = next(
            (participant for participant in battle.participants
                if participant.player.telegram_id != message.from_user.id),
            None,
        )
        if opponent is None:
            continue
        opponent_name = (
            opponent.player.game_nickname
            or opponent.player.username
            or str(opponent.player.telegram_id)
        )
        result = OUTCOME_NAMES.get(own.outcome or "", "идёт")
        lines.append(
            f"Бой №{battle.id}: {character_name(own.character_code)} против {opponent_name} "
            f"({character_name(opponent.character_code)}) — {result}, действий: {len(battle.actions)}"
        )
    await message.answer("\n".join(lines) or "История боёв пока пуста.")


@dp.message(Command("top"))
async def top(message: Message) -> None:
    await message.answer("Рейтинг пока не реализован.")


async def main() -> None:
    bot = Bot(token=BOT_TOKEN)
    try:
        await connect_db()
        logger.info("Bot started")
        await dp.start_polling(bot)
    finally:
        await close_db()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
