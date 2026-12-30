import asyncio
import logging
from datetime import datetime, timedelta, timezone
import os
import selectors
import secrets
import sys
import time
from collections import deque

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.dispatcher.middlewares.base import BaseMiddleware
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

try:
    from keys import BOT_TOKEN as LOCAL_BOT_TOKEN
except ModuleNotFoundError as exc:
    if exc.name != "keys":
        raise
    LOCAL_BOT_TOKEN = ""

BOT_TOKEN = os.environ.get("BOT_TOKEN", LOCAL_BOT_TOKEN)
if not BOT_TOKEN:
    raise RuntimeError("Set BOT_TOKEN as an environment variable or in keys.py.")
from database import (
    close_db,
    connect_db,
    get_game_nickname,
    get_active_battles,
    get_or_create_player,
    get_player_battle_history,
    get_player_stats,
    get_top_players,
    set_game_nickname,
)
from skill_info import register_skill_info_handlers
from admin import register_admin_handlers
from battle import Battle, RULES_VERSION
from database import (
    StaleBattleState,
    create_battle,
    finish_battle,
    persist_battle_action,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logging.getLogger("aiogram.event").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)
dp = Dispatcher()
register_skill_info_handlers(dp)


async def log_incoming_message(handler, event: Message, data: dict):
    sender_id = event.from_user.id if event.from_user else None
    text = event.text or event.caption or ""
    command = text.split(maxsplit=1)[0] if text.startswith("/") else None
    event_label = f"command={command}" if command else f"type={event.content_type}, chars={len(text)}"
    log_data = (sender_id, event.chat.id, event_label)
    try:
        result = await handler(event, data)
    except Exception:
        logger.exception(
            "Сообщение от user_id=%s | чат=%s | %s | обработка=ошибка",
            *log_data,
        )
        raise

    logger.info(
        "Сообщение от user_id=%s | чат=%s | %s | обработка=завершена",
        *log_data,
    )
    return result


class RateLimitMiddleware(BaseMiddleware):
    """Small per-user burst limiter for updates handled by this bot process."""

    def __init__(self, *, limit: int, period: float, warning: str) -> None:
        self.limit = limit
        self.period = period
        self.warning = warning
        self.events: dict[int, deque[float]] = {}
        self.last_cleanup = 0.0

    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user is None:
            return await handler(event, data)
        now = time.monotonic()
        if now - self.last_cleanup > 60:
            cutoff = now - 300
            self.events = {
                user_id: times
                for user_id, times in self.events.items()
                if times and times[-1] >= cutoff
            }
            self.last_cleanup = now
        times = self.events.setdefault(user.id, deque())
        cutoff = now - self.period
        while times and times[0] <= cutoff:
            times.popleft()
        if len(times) >= self.limit:
            try:
                await event.answer(self.warning, show_alert=isinstance(event, CallbackQuery))
            except Exception:
                logger.debug("Unable to send rate-limit response", exc_info=True)
            return None
        times.append(now)
        return await handler(event, data)


dp.message.outer_middleware(log_incoming_message)
dp.message.outer_middleware(RateLimitMiddleware(limit=20, period=10, warning="Слишком много сообщений. Подожди немного."))
dp.callback_query.outer_middleware(RateLimitMiddleware(limit=12, period=5, warning="Слишком много нажатий. Подожди немного."))

battle_setup: dict[tuple[int, int], dict[str, object]] = {}
matchmaking_queues: dict[str, list[int]] = {"random": [], "draft": []}
queueing_by_player: dict[int, str] = {}
queued_players: dict[int, dict[str, object]] = {}
active_matches: dict[int, int] = {}
online_matches: dict[int, dict[str, object]] = {}
invite_tokens: dict[str, dict[str, object]] = {}
pending_invites_by_player: dict[int, str] = {}
matchmaking_lock = asyncio.Lock()
next_match_id = 1
CHARACTER_BUTTONS = [
    ("vivian", "🟢 Вивиан"), ("lutius", "🟡 Люциус"),
    ("hades", "🔴 Хадес"), ("nokturt", "🟣 Ноктюрн"),
    ("morana", "🩸 Морана"),
]
BUTTON_CANCEL = "✖️ Отмена"
BUTTON_CANCEL_QUEUE = "✖️ Отменить поиск"
BUTTON_ACCEPT = "✅ Принять вызов"
BUTTON_DECLINE = "❌ Отклонить вызов"
BUTTON_MENU_BATTLE = "⚔️ Начать бой"
BUTTON_MENU_STATS = "📊 Статистика"
BUTTON_MENU_HISTORY = "📜 История"
BUTTON_MENU_NICKNAME = "✏️ Игровой ник"
BUTTON_MENU_HELP = "❔ Помощь"

# Интерфейс: клавиатуры и форматирование игровых подписей.
def battle_keyboard(labels: list[str], *, placeholder: str, footer: str | None = BUTTON_CANCEL) -> ReplyKeyboardMarkup:
    rows = [labels[i:i + 2] for i in range(0, len(labels), 2)]
    if footer:
        rows.append([footer])
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label) for label in row] for row in rows],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder=placeholder,
    )


def character_keyboard(excluded: str | None = None) -> ReplyKeyboardMarkup:
    labels = [label for code, label in CHARACTER_BUTTONS if code != excluded]
    return battle_keyboard(labels, placeholder="Выбери персонажа")


def matchmaking_keyboard() -> ReplyKeyboardMarkup:
    return battle_keyboard(
        ["🎲 Случайный выбор", "🐍 Змеиный пик", "👥 Пригласить друга"],
        placeholder="Выбери режим PvP",
    )


def invite_mode_keyboard() -> ReplyKeyboardMarkup:
    return battle_keyboard(
        ["🎲 Пригласить · случайный выбор", "🐍 Пригласить · змеиный пик"],
        placeholder="Выбери режим вызова",
    )


def queue_keyboard() -> ReplyKeyboardMarkup:
    return battle_keyboard([], placeholder="Ожидаем соперника", footer=BUTTON_CANCEL_QUEUE)


def main_menu_keyboard() -> ReplyKeyboardMarkup:
    return battle_keyboard(
        [
            BUTTON_MENU_BATTLE,
            BUTTON_MENU_STATS,
            BUTTON_MENU_HISTORY,
            BUTTON_MENU_NICKNAME,
            BUTTON_MENU_HELP,
        ],
        placeholder="Выбери действие",
        footer=None,
    )

def invite_accept_keyboard() -> ReplyKeyboardMarkup:
    return battle_keyboard([BUTTON_ACCEPT, BUTTON_DECLINE], placeholder="Вызов на бой", footer=None)


# Преобразование ответов игрока и игровых значений в подписи для сообщений.
def mode_for_button(value: str) -> str | None:
    if value in ("🎲 Случайный выбор", "🎲 Пригласить · случайный выбор"):
        return "random"
    if value in ("🐍 Змеиный пик", "🐍 Пригласить · змеиный пик"):
        return "draft"
    return None


def character_for_d20(roll: int) -> str:
    return ("vivian", "lutius", "hades", "nokturt", "morana")[(roll - 1) // 4]


def secure_d20_roll() -> int:
    return secrets.randbelow(20) + 1


def player_label(entry: dict[str, object]) -> str:
    return str(entry.get("display_name") or entry.get("username") or entry["telegram_id"])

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





# Общие команды бота.
@dp.message(Command("start"))
async def start(message: Message) -> None:
    db_id = None
    nickname = None
    if message.from_user is not None:
        if message.chat is not None:
            battle_setup.pop((message.chat.id, message.from_user.id), None)
        db_id = await get_or_create_player(message.from_user.id, message.from_user.username)
        nickname = await get_game_nickname(message.from_user.id)
    payload = (message.text or "").partition(" ")[2].strip()
    if payload.startswith("duel_") and db_id is not None:
        await offer_invite(message, payload.removeprefix("duel_"), db_id)
        return
    if nickname:
        text = (
            f"Привет, {nickname}! Я бот для пошаговых PvP-дуэлей.\n"
            "Выбери действие кнопкой ниже."
        )
    else:
        text = (
            "Привет! Я бот для пошаговых PvP-дуэлей.\n"
            "Выбери действие кнопкой ниже или задай игровой ник."
        )
    await message.answer(text, reply_markup=main_menu_keyboard())

@dp.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(
        "Доступные команды:\n"
        "/start — начать работу с ботом\n"
        "/help — показать это сообщение\n"
        "/nick <ник> — выбрать игровой ник\n"
        "/stats — посмотреть статистику\n"
        "/history — последние бои\n"
        "/battle — быстрый поиск, змеиный пик или приглашение друга\n"
        "/top — посмотреть рейтинг по учитываемым победам\n"
        "/surrender — сдаться в текущем бою"
    )

# Профиль игрока и просмотр результатов.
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
    leaders = await get_top_players(10)
    if not leaders:
        await message.answer("Рейтинг пока пуст: нужны завершённые бои длиной хотя бы 3 раунда.")
        return
    lines = ["🏆 Топ игроков"]
    lines.extend(f"{place}. {name} — {wins}" for place, (name, wins) in enumerate(leaders, start=1))
    await message.answer("\n".join(lines))


@dp.message(Command("surrender"))
async def surrender_command(message: Message) -> None:
    if message.from_user is None:
        return
    match_id = active_matches.get(message.from_user.id)
    match = online_matches.get(match_id) if match_id is not None else None
    if match is None or match.get("battle") is None:
        await message.answer("Активного боя нет.")
        return
    async with match["lock"]:
        player_index = match["players"].index(message.from_user.id)
        await finish_online_match(message.bot, match, 1 - player_index, "surrender")





async def finish_online_match(bot: Bot, match: dict[str, object], winner_index: int | None, result_type: str) -> None:
    for handle in match.get("timer_handles", []):
        handle.cancel()
    match["timer_key"] = None
    battle = match.get("battle")
    if isinstance(battle, Battle) and match.get("db_battle_id"):
        winner_db_id = None if winner_index is None else int(match["db_players"][winner_index])
        persisted = await finish_battle(int(match["db_battle_id"]), winner_db_id, result_type)
        if not persisted:
            for player_id in match["players"]:
                active_matches.pop(int(player_id), None)
            online_matches.pop(int(match["id"]), None)
            return
    players = match["players"]
    for player_id in players:
        active_matches.pop(int(player_id), None)
    online_matches.pop(int(match["id"]), None)
    summary = "Бой завершён. Ничья." if winner_index is None else (
        f"Бой завершён. Победитель: {player_label(match['player_data'][winner_index])}."
    )
    summary += "\n\n" + (battle.render() if isinstance(battle, Battle) else "")
    message_ids = match.get("combat_message_ids", {})
    for index, chat_id in enumerate(match["chats"]):
        old_id = message_ids.get(index) if isinstance(message_ids, dict) else None
        if old_id is not None:
            try:
                await bot.edit_message_text(
                    text=summary,
                    chat_id=int(chat_id),
                    message_id=int(old_id),
                    reply_markup=None,
                )
                continue
            except TelegramBadRequest as exc:
                reason = str(exc).casefold()
                if "message is not modified" in reason:
                    continue
                if "message to edit not found" not in reason and "message can't be edited" not in reason:
                    raise
                logger.info("Finished battle message is unavailable; sending a replacement")
        await bot.send_message(chat_id, summary, reply_markup=ReplyKeyboardRemove())


async def start_combat(bot: Bot, match: dict[str, object], first_turn: int) -> None:
    try:
        players = match["players"]
        selected = match["selected"]
        battle = Battle.create(str(selected[0]), str(selected[1]), first_turn)
        match["db_battle_id"] = await create_battle(
            [(int(players[i]), str(selected[i])) for i in range(2)],
            rules_version=RULES_VERSION,
            state=battle.snapshot(),
        )
        match["battle"] = battle
        for index, chat_id in enumerate(match["chats"]):
            await send_combat_state(bot, match, index, [])
        schedule_turn_timer(bot, match)
    except Exception:
        logger.exception("Unable to start online battle")
        for player_id in match["players"]:
            active_matches.pop(int(player_id), None)
        online_matches.pop(int(match["id"]), None)
        for chat_id in match["chats"]:
            await bot.send_message(chat_id, "Не удалось создать бой. Попробуй начать подбор ещё раз.")


def combat_keyboard(match: dict[str, object], player_index: int) -> InlineKeyboardMarkup | None:
    battle = match.get("battle")
    if not isinstance(battle, Battle) or battle.finished:
        return None
    order = battle.declaration_order()
    if player_index != order[len(battle.pending)]:
        return None
    rows = []
    for action, label in battle.actions_for(player_index):
        rows.append([InlineKeyboardButton(
            text=label,
            callback_data=f"combat:{match['id']}:{battle.round_no}:{action}:-",
        )])
    rune = battle.fighters[player_index].rune
    if rune:
        rune_label = {"impetus": "Импетуса", "blood": "Крови", "sabotage": "Саботажа", "fury": "Ярости"}[rune]
        for action, label in battle.actions_for(player_index):
            rows.append([InlineKeyboardButton(
                text=f"🔮 {label} + руна {rune_label}",
                callback_data=f"combat:{match['id']}:{battle.round_no}:{action}:{rune}",
            )])
    rows.append([InlineKeyboardButton(text="🏳️ Сдаться", callback_data=f"surrender:{match['id']}:{battle.round_no}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def schedule_turn_timer(bot: Bot, match: dict[str, object]) -> None:
    battle = match.get("battle")
    if not isinstance(battle, Battle) or battle.finished or len(battle.pending) >= 2:
        return
    handles = match.get("timer_handles", [])
    for handle in handles:
        handle.cancel()
    expected = battle.declaration_order()[len(battle.pending)]
    key = (battle.round_no, len(battle.pending), expected)
    match["timer_key"] = key
    loop = asyncio.get_running_loop()

    def warn() -> None:
        asyncio.create_task(_warn_turn_deadline(bot, match, key, expected))

    def expire() -> None:
        asyncio.create_task(_expire_turn(bot, match, key, expected))

    last_action = match.get("last_action_at", datetime.now(timezone.utc))
    if not isinstance(last_action, datetime):
        last_action = datetime.now(timezone.utc)
    if last_action.tzinfo is None:
        last_action = last_action.replace(tzinfo=timezone.utc)
    remaining = max(0, 12 * 60 * 60 - (datetime.now(timezone.utc) - last_action).total_seconds())
    warning_delay = max(0, remaining - 60 * 60)
    match["timer_handles"] = [loop.call_later(warning_delay, warn), loop.call_later(remaining, expire)]


async def _warn_turn_deadline(bot: Bot, match: dict[str, object], key: tuple[int, int, int], player_index: int) -> None:
    if online_matches.get(int(match["id"])) is not match or match.get("timer_key") != key:
        return
    name = player_label(match["player_data"][player_index])
    last_action = match.get("last_action_at", datetime.now(timezone.utc))
    if not isinstance(last_action, datetime):
        last_action = datetime.now(timezone.utc)
    if last_action.tzinfo is None:
        last_action = last_action.replace(tzinfo=timezone.utc)
    remaining = max(0, 12 * 60 * 60 - int((datetime.now(timezone.utc) - last_action).total_seconds()))
    time_left = "1 час" if remaining > 60 * 60 else f"около {max(1, (remaining + 59) // 60)} мин."
    for chat_id in match["chats"]:
        await bot.send_message(int(chat_id), f"⏳ Осталось {time_left} на ход игрока {name}.")


async def _expire_turn(bot: Bot, match: dict[str, object], key: tuple[int, int, int], player_index: int) -> None:
    if online_matches.get(int(match["id"])) is not match:
        return
    async with match["lock"]:
        battle = match.get("battle")
        if not isinstance(battle, Battle) or battle.finished or match.get("timer_key") != key:
            return
        await finish_online_match(bot, match, 1 - player_index, "timeout")


async def send_combat_state(bot: Bot, match: dict[str, object], player_index: int, events: list[str]) -> None:
    battle = match.get("battle")
    if not isinstance(battle, Battle):
        return
    message_ids = match.setdefault("combat_message_ids", {})
    state_text = "\n".join(events[-8:])
    prompt_index = battle.declaration_order()[len(battle.pending)] if len(battle.pending) < 2 else -1
    if prompt_index == player_index:
        prompt = "\n\nТвой выбор."
    elif battle.pending:
        declared_player, declared_action, _ = battle.pending[0]
        declared_label = battle.action_label(battle.fighters[declared_player].code, declared_action)
        if declared_player == player_index:
            prompt = f"\n\nТы объявил: {declared_label}. Ждём ответ соперника."
        else:
            prompt = f"\n\nСоперник объявил: {declared_label}. Выбери ответ."
    else:
        prompt = "\n\nОжидаем начало следующего раунда."
    intro = f"\n{match['intro']}\n" if match.get("intro") else "\n"
    text = f"⚔️ Бой #{match.get('db_battle_id', match['id'])}{intro}{battle.render()}"
    if state_text:
        text += "\n\n" + state_text
    text += prompt
    markup = combat_keyboard(match, player_index)
    old_id = message_ids.get(player_index)
    if old_id is not None:
        try:
            await bot.edit_message_text(
                text=text,
                chat_id=int(match["chats"][player_index]),
                message_id=int(old_id),
                reply_markup=markup,
            )
            return
        except TelegramBadRequest as exc:
            reason = str(exc).casefold()
            if "message is not modified" in reason:
                return
            if "message to edit not found" not in reason and "message can't be edited" not in reason:
                raise
            logger.info("Battle message is unavailable; sending a replacement")
    sent = await bot.send_message(int(match["chats"][player_index]), text, reply_markup=markup)
    message_ids[player_index] = sent.message_id


@dp.callback_query(F.data.startswith("combat:"))
async def combat_action_callback(query: CallbackQuery) -> None:
    if query.from_user is None:
        await query.answer()
        return
    try:
        _, raw_match_id, raw_round, action, raw_rune = (query.data or "").split(":", 4)
        match_id, round_no = int(raw_match_id), int(raw_round)
    except ValueError:
        await query.answer("Кнопка устарела. Обнови бой.", show_alert=True)
        return
    match = online_matches.get(match_id)
    if match is None or query.from_user.id not in match["players"]:
        await query.answer("Активный бой не найден.", show_alert=True)
        return
    async with match["lock"]:
        battle = match.get("battle")
        if not isinstance(battle, Battle) or battle.round_no != round_no:
            await query.answer("Этот ход уже завершён.", show_alert=True)
            return
        player_index = match["players"].index(query.from_user.id)
        if not 0 <= player_index < 2:
            await query.answer("Ты не участник этого боя.", show_alert=True)
            return
        if query.message is None or query.message.chat.id != int(match["chats"][player_index]):
            await query.answer("Эта кнопка не из твоего чата с ботом.", show_alert=True)
            return
        action_round = battle.round_no
        try:
            events = battle.submit(player_index, action, None if raw_rune == "-" else raw_rune)
        except ValueError as exc:
            await query.answer(str(exc), show_alert=True)
            return
        action_no = int(match.get("action_no", 0)) + 1
        match["last_action_at"] = datetime.now(timezone.utc)
        try:
            state_version = await persist_battle_action(
                int(match["db_battle_id"]),
                action_no,
                action_round,
                int(match["db_players"][player_index]),
                action,
                {"events": events, "state": battle.snapshot()},
                battle.snapshot(),
                int(match.get("state_version", 0)),
            )
        except StaleBattleState:
            saved = next(
                (item for item in await get_active_battles() if item.id == int(match["db_battle_id"])),
                None,
            )
            if saved is not None and saved.state:
                match["battle"] = Battle.restore(saved.state)
                match["state_version"] = saved.state_version
                match["action_no"] = max((item.action_no for item in saved.actions), default=0)
                match["last_action_at"] = max((item.created_at for item in saved.actions), default=saved.started_at)
                await query.answer("Бой обновился в другом процессе. Попробуй ещё раз.", show_alert=True)
                for index in range(2):
                    await send_combat_state(query.bot, match, index, ["Состояние боя синхронизировано."])
                schedule_turn_timer(query.bot, match)
                return
            await query.answer("Не удалось синхронизировать бой. Обратись к администратору.", show_alert=True)
            return
        match["action_no"] = action_no
        match["state_version"] = state_version
        await query.answer()
        for index in range(2):
            await send_combat_state(query.bot, match, index, events)
        schedule_turn_timer(query.bot, match)
        if battle.finished:
            await finish_online_match(query.bot, match, battle.winner, "draw" if battle.winner is None else "normal")


@dp.callback_query(F.data.startswith("surrender:"))
async def surrender_callback(query: CallbackQuery) -> None:
    if query.from_user is None:
        await query.answer()
        return
    try:
        _, raw_id, raw_round = (query.data or "").split(":", 2)
        match_id, round_no = int(raw_id), int(raw_round)
    except ValueError:
        await query.answer("Кнопка устарела.", show_alert=True)
        return
    match = online_matches.get(match_id)
    if match is None or query.from_user.id not in match["players"]:
        await query.answer("Активный бой не найден.", show_alert=True)
        return
    async with match["lock"]:
        player_index = match["players"].index(query.from_user.id)
        if query.message is None or query.message.chat.id != int(match["chats"][player_index]):
            await query.answer("Эта кнопка не из твоего чата с ботом.", show_alert=True)
            return
        battle = match.get("battle")
        if not isinstance(battle, Battle) or battle.round_no != round_no:
            await query.answer("Эта кнопка устарела. Используй /surrender, если хочешь сдаться.", show_alert=True)
            return
        await query.answer("Ты сдался.")
        await finish_online_match(query.bot, match, 1 - player_index, "surrender")


# Создание матча, подбор соперника и приглашения в бой.
async def create_online_match(
    bot: Bot,
    first: dict[str, object],
    second: dict[str, object],
    mode: str,
) -> None:
    global next_match_id
    match_id = next_match_id
    next_match_id += 1
    player_data = [first, second]
    match: dict[str, object] = {
        "id": match_id,
        "mode": mode,
        "players": [int(first["telegram_id"]), int(second["telegram_id"])],
        "db_players": [int(first["db_id"]), int(second["db_id"])],
        "player_data": player_data,
        "chats": [int(first["chat_id"]), int(second["chat_id"])],
        "selected": [None, None],
        "battle": None,
        "action_no": 0,
        "started_at": datetime.now(timezone.utc),
        "last_action_at": datetime.now(timezone.utc),
        "lock": asyncio.Lock(),
    }
    online_matches[match_id] = match
    for player_id in match["players"]:
        active_matches[player_id] = match_id
    for player_id, chat_id in zip(match["players"], match["chats"]):
        battle_setup.pop((int(chat_id), int(player_id)), None)
        pending_invites_by_player.pop(int(player_id), None)

    if mode == "random":
        rolls = [secure_d20_roll(), secure_d20_roll()]
        chosen = [character_for_d20(rolls[0]), character_for_d20(rolls[1])]
        while chosen[0] == chosen[1]:
            if rolls[0] == rolls[1]:
                rolls = [secure_d20_roll(), secure_d20_roll()]
                chosen = [character_for_d20(rolls[0]), character_for_d20(rolls[1])]
                continue
            loser = 0 if rolls[0] < rolls[1] else 1
            rolls[loser] = secure_d20_roll()
            chosen[loser] = character_for_d20(rolls[loser])
        initiative_rolls = [secure_d20_roll(), secure_d20_roll()]
        while initiative_rolls[0] == initiative_rolls[1]:
            initiative_rolls = [secure_d20_roll(), secure_d20_roll()]
        first_turn = 0 if initiative_rolls[0] > initiative_rolls[1] else 1
        match["selected"] = chosen
        match["rolls"] = rolls
        match["initiative_rolls"] = initiative_rolls
        match["intro"] = f"D20 персонажей: {rolls[0]} и {rolls[1]}. Броски инициативы: {initiative_rolls[0]} и {initiative_rolls[1]}."
        await start_combat(bot, match, first_turn)
        return

    rolls = [secure_d20_roll(), secure_d20_roll()]
    while rolls[0] == rolls[1]:
        rolls = [secure_d20_roll(), secure_d20_roll()]
    first_picker = 0 if rolls[0] > rolls[1] else 1
    match["rolls"] = rolls
    match["intro"] = f"Броски D20: {rolls[0]} и {rolls[1]}."
    match["draft_order"] = [first_picker, 1 - first_picker]
    for index, chat_id in enumerate(match["chats"]):
        result_text = (
            f"Броски D20: {rolls[0]} и {rolls[1]}. "
            f"Первым выбирает {player_label(player_data[first_picker])} "
            "и получает первый ход."
        )
        if index == first_picker:
            await bot.send_message(
                chat_id,
                f"{result_text}\nВыбирай персонажа.",
                reply_markup=character_keyboard(),
            )
        else:
            await bot.send_message(
                chat_id,
                f"{result_text}\nОжидай выбор соперника.",
                reply_markup=ReplyKeyboardRemove(),
            )
async def join_matchmaking(message: Message, mode: str, db_id: int) -> None:
    if message.from_user is None or message.chat is None:
        return
    user_id = message.from_user.id
    if user_id in active_matches:
        await message.answer("У тебя уже есть активный бой.")
        return
    entry: dict[str, object] = {
        "telegram_id": user_id,
        "db_id": db_id,
        "chat_id": message.chat.id,
        "username": message.from_user.username,
        "display_name": message.from_user.full_name,
    }
    async with matchmaking_lock:
        if user_id in queueing_by_player:
            await message.answer("Ты уже ожидаешь соперника.", reply_markup=queue_keyboard())
            return
        queue = matchmaking_queues[mode]
        opponent_id = next((candidate for candidate in queue if candidate != user_id), None)
        if opponent_id is None:
            queue.append(user_id)
            queueing_by_player[user_id] = mode
            queued_players[user_id] = entry
            await message.answer("Ищем соперника. Я сообщу, когда бой начнётся.", reply_markup=queue_keyboard())
            return
        queue.remove(opponent_id)
        queueing_by_player.pop(opponent_id, None)
        opponent = queued_players.pop(opponent_id)
    await create_online_match(message.bot, opponent, entry, mode)


async def cancel_matchmaking(message: Message) -> bool:
    if message.from_user is None:
        return False
    user_id = message.from_user.id
    async with matchmaking_lock:
        mode = queueing_by_player.pop(user_id, None)
        if mode is None:
            return False
        if user_id in matchmaking_queues[mode]:
            matchmaking_queues[mode].remove(user_id)
        queued_players.pop(user_id, None)
    await message.answer("Поиск соперника отменён.", reply_markup=ReplyKeyboardRemove())
    return True


async def create_friend_invite(message: Message, mode: str) -> None:
    if message.from_user is None or message.chat is None:
        return
    bot_user = await message.bot.get_me()
    if not bot_user.username:
        await message.answer("Для приглашений нужна публичная ссылка на бота.")
        return
    now = datetime.now(timezone.utc)
    for old_token, old_invite in tuple(invite_tokens.items()):
        expiry = old_invite.get("expires_at")
        if not isinstance(expiry, datetime) or expiry <= now:
            invite_tokens.pop(old_token, None)
    token = secrets.token_urlsafe(16)
    host = {
        "telegram_id": message.from_user.id,
        "db_id": await get_or_create_player(message.from_user.id, message.from_user.username),
        "chat_id": message.chat.id,
        "username": message.from_user.username,
        "display_name": message.from_user.full_name,
    }
    invite_tokens[token] = {
        "host": host,
        "mode": mode,
        "expires_at": datetime.now(timezone.utc) + timedelta(hours=24),
    }
    battle_setup[(message.chat.id, message.from_user.id)] = {"stage": "invite_wait", "token": token}
    link = f"https://t.me/{bot_user.username}?start=duel_{token}"
    await message.answer(
        f"Отправь другу эту ссылку. Вызов действует 24 часа:\n{link}",
        reply_markup=battle_keyboard([], placeholder="Ожидаем принятия вызова"),
    )


async def offer_invite(message: Message, token: str, db_id: int) -> None:
    if message.from_user is None or message.chat is None:
        return
    invite = invite_tokens.get(token)
    if invite is None:
        await message.answer("Приглашение не найдено или уже истекло.")
        return
    expires_at = invite.get("expires_at")
    if not isinstance(expires_at, datetime) or datetime.now(timezone.utc) >= expires_at:
        invite_tokens.pop(token, None)
        await message.answer("Срок приглашения истёк. Создай новое через /battle.")
        return
    host = invite["host"]
    if int(host["telegram_id"]) == message.from_user.id:
        await message.answer("Нельзя принять собственное приглашение.")
        return
    if message.from_user.id in active_matches or message.from_user.id in queueing_by_player:
        await message.answer("Сначала заверши текущий бой или отмени поиск соперника.")
        return
    pending_invites_by_player[message.from_user.id] = token
    await message.answer(
        f"Игрок {player_label(host)} вызывает тебя на бой.",
        reply_markup=invite_accept_keyboard(),
    )





# Обработчики PvP-команды и текстовых ответов на игровые клавиатуры.
# Текстовый обработчик принимает выбор в меню, персонажа и боевые действия.
@dp.message(Command("battle"))
async def battle_command(message: Message) -> None:
    if message.from_user is None or message.chat is None:
        return
    if message.chat.type != "private":
        await message.answer("Открой личный чат с ботом, чтобы начать PvP.")
        return
    await get_or_create_player(message.from_user.id, message.from_user.username)
    if message.from_user.id in active_matches:
        await message.answer("У тебя уже есть активный бой.")
        return
    if message.from_user.id in queueing_by_player:
        await message.answer("Ты уже ожидаешь соперника.", reply_markup=queue_keyboard())
        return
    battle_setup[(message.chat.id, message.from_user.id)] = {"stage": "menu"}
    await message.answer(
        "⚔️ PvP\nВыбери, как начать бой:",
        reply_markup=matchmaking_keyboard(),
    )


@dp.message(F.text & ~F.text.startswith("/"))
async def battle_button(message: Message) -> None:
    if message.from_user is None or message.chat is None or not message.text:
        return
    key = (message.chat.id, message.from_user.id)
    value = message.text
    if value == BUTTON_MENU_BATTLE:
        await battle_command(message)
        return
    if value == BUTTON_MENU_STATS:
        await stats(message)
        return
    if value == BUTTON_MENU_HISTORY:
        await history(message)
        return
    if value == BUTTON_MENU_HELP:
        await help_command(message)
        return
    if value == BUTTON_MENU_NICKNAME:
        battle_setup[key] = {"stage": "nickname"}
        await message.answer("Отправь игровой ник одним сообщением (до 32 символов).")
        return
    if value == BUTTON_CANCEL_QUEUE and await cancel_matchmaking(message):
        return

    nickname_state = battle_setup.get(key)
    if nickname_state is not None and nickname_state.get("stage") == "nickname":
        nickname = value.strip()
        if not nickname or len(nickname) > 32:
            await message.answer("Ник должен быть от 1 до 32 символов. Попробуй ещё раз.")
            return
        await get_or_create_player(message.from_user.id, message.from_user.username)
        await set_game_nickname(message.from_user.id, nickname)
        battle_setup.pop(key, None)
        await message.answer(f"Игровой ник установлен: {nickname}", reply_markup=main_menu_keyboard())
        return
    invite_token = pending_invites_by_player.get(message.from_user.id)
    if invite_token and value in (BUTTON_ACCEPT, BUTTON_DECLINE):
        pending_invites_by_player.pop(message.from_user.id, None)
        invite = invite_tokens.get(invite_token)
        if invite is None:
            await message.answer("Приглашение больше недоступно.", reply_markup=ReplyKeyboardRemove())
            return
        expiry = invite.get("expires_at")
        if not isinstance(expiry, datetime) or datetime.now(timezone.utc) >= expiry:
            invite_tokens.pop(invite_token, None)
            await message.answer("Срок приглашения истёк. Попроси прислать новое.", reply_markup=ReplyKeyboardRemove())
            return
        host = invite["host"]
        if value == BUTTON_DECLINE:
            invite_tokens.pop(invite_token, None)
            await message.bot.send_message(host["chat_id"], f"{message.from_user.username or message.from_user.id} отклонил вызов.")
            await message.answer("Вызов отклонён.", reply_markup=ReplyKeyboardRemove())
            return
        if message.from_user.id in active_matches or message.from_user.id in queueing_by_player:
            await message.answer("Сначала заверши текущий бой или отмени поиск.", reply_markup=ReplyKeyboardRemove())
            return
        if int(host["telegram_id"]) in active_matches or int(host["telegram_id"]) in queueing_by_player:
            invite_tokens.pop(invite_token, None)
            await message.answer("Создатель приглашения уже начал другой бой.", reply_markup=ReplyKeyboardRemove())
            return
        invite_tokens.pop(invite_token, None)
        await message.answer("Вызов принят. Подготавливаем бой…", reply_markup=ReplyKeyboardRemove())
        guest = {
            "telegram_id": message.from_user.id,
            "db_id": await get_or_create_player(message.from_user.id, message.from_user.username),
            "chat_id": message.chat.id,
            "username": message.from_user.username,
            "display_name": message.from_user.full_name,
        }
        await create_online_match(message.bot, host, guest, str(invite["mode"]))
        return

    if value == BUTTON_CANCEL and key in battle_setup:
        state = battle_setup.pop(key)
        token = state.get("token")
        if isinstance(token, str):
            invite_tokens.pop(token, None)
        await message.answer("Меню боя закрыто.", reply_markup=ReplyKeyboardRemove())
        return

    match_id = active_matches.get(message.from_user.id)
    if match_id is not None:
        match = online_matches.get(match_id)
        if match is None:
            active_matches.pop(message.from_user.id, None)
            await message.answer("Бой потерял состояние. Запусти новый подбор: /battle", reply_markup=ReplyKeyboardRemove())
            return
        async with match["lock"]:
            battle = match.get("battle")
            player_index = match["players"].index(message.from_user.id)
            if battle is None:
                order = match["draft_order"]
                picker = order[len([code for code in match["selected"] if code is not None])]
                if player_index != picker:
                    await message.answer("Сейчас выбирает соперник.", reply_markup=ReplyKeyboardRemove())
                    return
                selected = next((code for code, label in CHARACTER_BUTTONS if label == value), None)
                already_selected = [code for code in match["selected"] if code is not None]
                if selected is None or selected in already_selected:
                    await message.answer("Выбери свободного персонажа кнопкой под полем ввода.")
                    return
                match["selected"][player_index] = selected
                chosen_count = len([code for code in match["selected"] if code is not None])
                if chosen_count == 1:
                    next_picker = order[1]
                    for index, chat_id in enumerate(match["chats"]):
                        if index == next_picker:
                            await message.bot.send_message(
                                chat_id,
                                f"Соперник выбрал {CHARACTER_NAMES[selected]}. Теперь выбери своего персонажа.",
                                reply_markup=character_keyboard(excluded=selected),
                            )
                        else:
                            await message.bot.send_message(chat_id, f"Ты выбрал {CHARACTER_NAMES[selected]}. Ждём выбор соперника.", reply_markup=ReplyKeyboardRemove())
                    return
                await start_combat(message.bot, match, order[0])
                return
            await message.answer("Действия выполняются кнопками в игровом сообщении.")
        return

    state = battle_setup.get(key)
    if state is None:
        return
    stage = state.get("stage")
    if stage == "menu":
        mode = mode_for_button(value)
        if mode:
            battle_setup.pop(key, None)
            db_id = await get_or_create_player(message.from_user.id, message.from_user.username)
            await join_matchmaking(message, mode, db_id)
        elif value == "👥 Пригласить друга":
            state["stage"] = "invite_mode"
            await message.answer("Выбери режим вызова:", reply_markup=invite_mode_keyboard())
        else:
            await message.answer("Выбери режим кнопкой под полем ввода.", reply_markup=matchmaking_keyboard())
        return
    if stage == "invite_mode":
        mode = mode_for_button(value)
        if mode:
            battle_setup.pop(key, None)
            await create_friend_invite(message, mode)
        else:
            await message.answer("Выбери режим кнопкой ниже.", reply_markup=invite_mode_keyboard())
        return
    if stage == "invite_wait":
        await message.answer("Приглашение создано. Отправь другу ссылку или нажми «Отмена».")
        return

register_admin_handlers(
    dp,
    get_matches=lambda: online_matches,
    finish_match=finish_online_match,
)


async def restore_active_matches(bot: Bot) -> None:
    """Rebuild unfinished matches after a bot restart from their saved state."""
    global next_match_id
    for saved in await get_active_battles():
        if len(saved.participants) != 2 or not saved.state:
            logger.error("Skipping active battle %s with incomplete state", saved.id)
            continue
        participants = saved.participants
        players = [int(part.player.telegram_id) for part in participants]
        player_data = [
            {
                "telegram_id": int(part.player.telegram_id),
                "db_id": int(part.player_id),
                "username": part.player.username,
                "display_name": part.player.game_nickname or part.player.username or str(part.player.telegram_id),
            }
            for part in participants
        ]
        try:
            battle = Battle.restore(saved.state)
        except (KeyError, TypeError, ValueError):
            logger.exception("Unable to restore active battle %s", saved.id)
            continue
        match: dict[str, object] = {
            "id": int(saved.id),
            "db_battle_id": int(saved.id),
            "mode": "restored",
            "players": players,
            "db_players": [int(part.player_id) for part in participants],
            "player_data": player_data,
            "chats": players,
            "selected": [part.character_code for part in participants],
            "battle": battle,
            "action_no": max((item.action_no for item in saved.actions), default=0),
            "state_version": int(saved.state_version),
            "started_at": saved.started_at,
            "last_action_at": max((item.created_at for item in saved.actions), default=saved.started_at),
            "lock": asyncio.Lock(),
            "intro": "Бой восстановлен после перезапуска бота.",
        }
        online_matches[int(saved.id)] = match
        next_match_id = max(next_match_id, int(saved.id) + 1)
        for player_id in players:
            active_matches[player_id] = int(saved.id)
        for index in range(2):
            try:
                await send_combat_state(bot, match, index, ["Бой восстановлен после перезапуска бота."])
            except Exception:
                logger.exception("Unable to notify player about restored battle %s", saved.id)
        schedule_turn_timer(bot, match)

async def main() -> None:
    bot = Bot(token=BOT_TOKEN)
    try:
        await connect_db()
        await restore_active_matches(bot)
        logger.info("Bot started")
        await dp.start_polling(bot)
    finally:
        await close_db()
        await bot.session.close()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.run(
            main(),
            loop_factory=lambda: asyncio.SelectorEventLoop(
                selectors.SelectSelector()
            ),
        )
    else:
        asyncio.run(main())
