import asyncio
import logging

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import KeyboardButton, Message, ReplyKeyboardMarkup, ReplyKeyboardRemove

from keys import BOT_TOKEN
from database import (
    close_db,
    connect_db,
    get_or_create_player,
    get_player_battle_history,
    get_player_stats,
    set_game_nickname,
)
from battle import ABILITY_SLOT, Battle, render_state

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)
dp = Dispatcher()

battle_setup: dict[tuple[int, int], dict[str, object]] = {}
CHARACTER_BUTTONS = [
    ("vivian", "🟢 Вивиан"), ("lutius", "🟡 Люциус"),
    ("hades", "🔴 Хадес"), ("nokturt", "🟣 Ноктюрн"),
    ("morana", "🩸 Морана"),
]
CHARACTER_ACTIONS = {
    "vivian": [("shield", "🛡 Щит"), ("attack", "⚔️ Меч"), ("dodge", "💨 Уворот"), ("ultimate", "✨ Ульта")],
    "lutius": [("shoulder", "🛡 Плечо"), ("attack", "⚔️ Меч"), ("shot", "🏹 Выстрел"), ("ultimate", "✨ Ульта")],
    "hades": [("shot", "🏹 Выстрел"), ("attack", "🗡 Оружие"), ("helmet", "⛑ Шлем"), ("ultimate", "🔥 Ульта")],
    "nokturt": [("sacrifice", "🩸 Жертвенная рука"), ("attack", "⚔️ Меч"), ("dodge", "💨 Уворот"), ("ultimate", "🌑 Тень смерти")],
    "morana": [("bite", "🩸 Укус"), ("grip", "🩸 Кровавая хватка"), ("fog", "🌫 Туман"), ("ultimate", "🌕 Кровавая луна")],
}


BUTTON_CANCEL = "✖️ Отмена"
BUTTON_SURRENDER = "🏳️ Сдаться"


def battle_keyboard(labels: list[str], *, placeholder: str) -> ReplyKeyboardMarkup:
    rows = [labels[i:i + 2] for i in range(0, len(labels), 2)]
    rows.append([BUTTON_CANCEL if placeholder.startswith("Выбери") else BUTTON_SURRENDER])
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label) for label in row] for row in rows],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder=placeholder,
    )


def character_keyboard(excluded: str | None = None) -> ReplyKeyboardMarkup:
    labels = [label for code, label in CHARACTER_BUTTONS if code != excluded]
    return battle_keyboard(labels, placeholder="Выбери персонажа")


def action_keyboard(battle: Battle) -> ReplyKeyboardMarkup:
    fighter = battle.current
    actions = []
    for action, label in CHARACTER_ACTIONS[fighter.code]:
        slot = ABILITY_SLOT.get((fighter.code, action))
        if slot and fighter.cooldowns.get(slot, 0) > 0:
            continue
        if action == "ultimate" and fighter.used_ultimate:
            continue
        actions.append(label)
    keyboard = battle_keyboard(actions, placeholder=f"Ходит {fighter.name}")
    keyboard.keyboard[-1] = [BUTTON_SURRENDER]
    return keyboard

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
        "/battle — открыть пробный бой с кнопками\n"
        "/top — посмотреть рейтинг (пока не реализован)"
    )


@dp.message(Command("battle"))
async def battle_command(message: Message) -> None:
    if message.from_user is None or message.chat is None:
        return
    battle_setup[(message.chat.id, message.from_user.id)] = {"stage": "p1"}
    await message.answer(
        "⚔️ Пробный бой\nВыбери персонажа, который будет ходить первым:",
        reply_markup=character_keyboard(),
    )


@dp.message(F.text & ~F.text.startswith("/"))
async def battle_button(message: Message) -> None:
    if message.from_user is None or message.chat is None or not message.text:
        return
    key = (message.chat.id, message.from_user.id)
    state = battle_setup.get(key)
    if state is None:
        return

    value = message.text
    if value == BUTTON_CANCEL:
        battle_setup.pop(key, None)
        await message.answer("Настройка боя отменена.", reply_markup=ReplyKeyboardRemove())
        return

    stage = state.get("stage")
    if stage == "p1":
        selected = next((code for code, label in CHARACTER_BUTTONS if label == value), None)
        if selected is None:
            await message.answer("Выбери персонажа кнопкой под полем ввода.")
            return
        state.update(stage="p2", first=selected)
        await message.answer(
            f"Первый боец: {CHARACTER_NAMES[selected]}. Теперь выбери соперника:",
            reply_markup=character_keyboard(excluded=selected),
        )
        return

    if stage == "p2":
        selected = next((code for code, label in CHARACTER_BUTTONS if label == value), None)
        first = state.get("first")
        if selected is None or selected == first:
            await message.answer("Выбери другого персонажа кнопкой под полем ввода.")
            return
        try:
            battle = Battle.create(str(first), selected)
        except ValueError as exc:
            await message.answer(str(exc))
            return
        state.update(stage="fight", battle=battle)
        await message.answer(
            f"Бой начался! {battle.current.name}, твой ход. Выбери действие:",
            reply_markup=action_keyboard(battle),
        )
        return

    if stage == "fight":
        battle = state.get("battle")
        if not isinstance(battle, Battle):
            battle_setup.pop(key, None)
            await message.answer("Состояние боя потеряно. Начни заново: /battle", reply_markup=ReplyKeyboardRemove())
            return
        current_actions = dict(CHARACTER_ACTIONS[battle.current.code])
        action = next((code for code, label in current_actions.items() if label == value), None)
        if value == BUTTON_SURRENDER:
            winner = battle.opponent.name
            battle_setup.pop(key, None)
            await message.answer(f"🏳️ {battle.current.name} сдался. Победитель: {winner}.", reply_markup=ReplyKeyboardRemove())
            return
        if action is None:
            await message.answer(f"Сейчас ходит {battle.current.name}. Выбери действие на клавиатуре ниже.")
            return
        try:
            events = battle.act(action)
        except ValueError as exc:
            await message.answer(f"{exc}\nВыбери доступное действие:", reply_markup=action_keyboard(battle))
            return
        report = ["\n".join(events), render_state(battle)]
        if battle.finished:
            winner = "Ничья" if battle.winner is None else battle.fighters[battle.winner].name
            battle_setup.pop(key, None)
            report.append(f"🏁 Бой завершён. {winner}.")
            await message.answer("\n\n".join(report), reply_markup=ReplyKeyboardRemove())
            return
        report.append(f"Ход {battle.current.name}: выбери действие внизу чата.")
        await message.answer("\n\n".join(report), reply_markup=action_keyboard(battle))
        return

    battle_setup.pop(key, None)
    await message.answer("Сценарий боя сбросился. Начни заново: /battle", reply_markup=ReplyKeyboardRemove())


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
