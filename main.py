import asyncio
import logging
import os
import random
import selectors
import secrets
import sys

from aiogram import Bot, Dispatcher, F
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
    get_or_create_player,
    get_player_battle_history,
    get_player_stats,
    set_game_nickname,
)
from battle import (
    Battle, CHARACTER_ACTIONS, action_for_label, apply_online_action, available_actions,
    persist_online_battle_result, render_state, start_online_battle,
)
from skill_info import register_skill_info_handlers

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logging.getLogger("aiogram.event").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)
dp = Dispatcher()
register_skill_info_handlers(dp)


async def log_incoming_message(handler, event: Message, data: dict):
    sender = event.from_user
    if sender is None:
        sender_label = "неизвестный отправитель"
    else:
        sender_label = f"{sender.full_name} (id={sender.id}"
        if sender.username:
            sender_label += f", @{sender.username}"
        sender_label += ")"

    content = event.text or event.caption
    if content is None:
        content = f"[вложение: {event.content_type}]"
    elif event.text is None:
        content = f"[{event.content_type}] {content}"
    if len(content) > 300:
        content = content[:297] + "..."

    log_data = (sender_label, event.chat.id, content)
    try:
        result = await handler(event, data)
    except Exception:
        logger.exception(
            "Сообщение от %s | чат=%s | текст=%r | обработка=ошибка",
            *log_data,
        )
        raise

    logger.info(
        "Сообщение от %s | чат=%s | текст=%r | обработка=завершена",
        *log_data,
    )
    return result


dp.message.outer_middleware(log_incoming_message)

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
# Test override for the snake-draft D6. Keep None for a Telegram-generated roll.
DRAFT_DICE_OVERRIDE: int | None = None
CHARACTER_BUTTONS = [
    ("vivian", "🟢 Вивиан"), ("lutius", "🟡 Люциус"),
    ("hades", "🔴 Хадес"), ("nokturt", "🟣 Ноктюрн"),
    ("morana", "🩸 Морана"),
]
BUTTON_CANCEL = "✖️ Отмена"
BUTTON_SURRENDER = "🏳️ Сдаться"
BUTTON_CANCEL_QUEUE = "✖️ Отменить поиск"
BUTTON_ACCEPT = "✅ Принять вызов"
BUTTON_DECLINE = "❌ Отклонить вызов"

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


def action_keyboard(battle: Battle) -> InlineKeyboardMarkup:
    fighter = battle.current
    skill_numbers = {
        action: number
        for number, (action, _) in enumerate(CHARACTER_ACTIONS[fighter.code], 1)
    }
    rows = []
    for action, label in available_actions(battle):
        rows.append([
            InlineKeyboardButton(text=label, callback_data=f"действие {action}"),
            InlineKeyboardButton(
                text="⚙️",
                callback_data=f"информация {fighter.code} {skill_numbers[action]}",
            ),
        ])
    rows.append([InlineKeyboardButton(text=BUTTON_SURRENDER, callback_data="сдаться")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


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
        db_id = await get_or_create_player(message.from_user.id, message.from_user.username)
        nickname = await get_game_nickname(message.from_user.id)
    payload = (message.text or "").partition(" ")[2].strip()
    if payload.startswith("duel_") and db_id is not None:
        await offer_invite(message, payload.removeprefix("duel_"), db_id)
        return
    if nickname:
        await message.answer(
            f"Привет, {nickname}! Я бот для пошаговых PvP-дуэлей. "
            "Используй /help, чтобы узнать команды."
        )
    else:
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
        "/battle — быстрый поиск, змеиный пик или приглашение друга\n"
        "/top — посмотреть рейтинг (пока не реализован)"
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
    await message.answer("Рейтинг пока не реализован.")





# Игровая логика: матчи, подбор соперников и приглашения.
# Отправка состояния боя игрокам и завершение онлайн-матча.
async def send_match_turn(bot: Bot, match: dict[str, object], events: list[str] | None = None) -> None:
    battle = match["battle"]
    players = match["players"]
    chats = match["chats"]
    if not isinstance(battle, Battle):
        return
    await _clear_action_keyboards(bot, match)
    current_index = battle.turn_index
    snapshot = render_state(battle)
    event_text = "\n".join(events or [])
    for index, chat_id in enumerate(chats):
        if index == current_index:
            text = f"⚔️ Текущий бой\n{event_text + chr(10) + chr(10) if event_text else ''}{snapshot}\n\nВаш ход. Выберите действие кнопкой внизу чата."
            markup = action_keyboard(battle)
        else:
            active_name = player_label(match["player_data"][current_index])
            text = f"⚔️ Ваш бой\n{event_text + chr(10) + chr(10) if event_text else ''}{snapshot}\n\nСейчас ход соперника: {active_name}."
            markup = ReplyKeyboardRemove()
        sent = await bot.send_message(chat_id, text, reply_markup=markup)
        if index == current_index:
            match.setdefault("action_message_ids", {})[index] = sent.message_id


async def _clear_action_keyboards(bot: Bot, match: dict[str, object]) -> None:
    message_ids = match.pop("action_message_ids", {})
    for index, message_id in message_ids.items():
        try:
            await bot.edit_message_reply_markup(
                chat_id=int(match["chats"][index]),
                message_id=int(message_id),
                reply_markup=None,
            )
        except Exception:
            logger.debug("Unable to remove stale battle buttons", exc_info=True)


async def finish_online_match(bot: Bot, match: dict[str, object], winner_index: int | None, result_type: str) -> None:
    battle = match["battle"]
    players = match["players"]
    if not isinstance(battle, Battle):
        return
    await _clear_action_keyboards(bot, match)
    await persist_online_battle_result(match, winner_index, result_type)
    for player_id in players:
        active_matches.pop(int(player_id), None)
    online_matches.pop(int(match["id"]), None)
    snapshot = render_state(battle)
    if winner_index is None:
        winner_text = "Ничья."
    else:
        winner_name = player_label(match["player_data"][winner_index])
        winner_character = battle.fighters[winner_index].name
        winner_text = f"Победитель: {winner_name} — {winner_character}."
    for chat_id in match["chats"]:
        await bot.send_message(
            chat_id,
            f"🏁 Бой завершён. {winner_text}\n\n{snapshot}",
            reply_markup=ReplyKeyboardRemove(),
        )


async def start_combat(bot: Bot, match: dict[str, object], first_turn: int) -> None:
    players = match["players"]
    selected = match["selected"]
    try:
        battle = await start_online_battle(match, first_turn)
        rolls = match.get("rolls")
        intro = "Персонажи выбраны. Начинаем бой."
        if rolls:
            intro = f"Броски D20: {rolls[0]} и {rolls[1]}. Персонажи назначены случайно."
        for chat_id in match["chats"]:
            await bot.send_message(chat_id, intro)
        await send_match_turn(bot, match)
    except Exception:
        logger.exception("Unable to start online battle")
        for player_id in players:
            active_matches.pop(int(player_id), None)
        online_matches.pop(int(match["id"]), None)
        for chat_id in match["chats"]:
            await bot.send_message(chat_id, "Не удалось создать бой. Попробуй начать подбор ещё раз.", reply_markup=ReplyKeyboardRemove())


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
        "lock": asyncio.Lock(),
    }
    online_matches[match_id] = match
    for player_id in match["players"]:
        active_matches[player_id] = match_id
    for player_id, chat_id in zip(match["players"], match["chats"]):
        battle_setup.pop((int(chat_id), int(player_id)), None)
        pending_invites_by_player.pop(int(player_id), None)

    if mode == "random":
        rolls = [random.randint(1, 20), random.randint(1, 20)]
        chosen = [character_for_d20(rolls[0]), character_for_d20(rolls[1])]
        while chosen[0] == chosen[1]:
            loser = 0 if rolls[0] < rolls[1] else 1 if rolls[1] < rolls[0] else random.randrange(2)
            rolls[loser] = random.randint(1, 20)
            chosen[loser] = character_for_d20(rolls[loser])
        match["selected"] = chosen
        match["rolls"] = rolls
        first_turn = 0 if rolls[0] > rolls[1] else 1 if rolls[1] > rolls[0] else random.randrange(2)
        await start_combat(bot, match, first_turn)
        return

    heads_player = random.randrange(2)
    coin_sides = {"орёл": heads_player, "решка": 1 - heads_player}
    match["coin_sides"] = coin_sides
    for chat_id in match["chats"]:
        await bot.send_message(
            chat_id,
            "Жеребьёвка змеиного пика:\n"
            f"Орёл — {player_label(player_data[coin_sides['орёл']])}; "
            f"решка — {player_label(player_data[coin_sides['решка']])}.\n"
            "Бросаем кубик: 1–3 — орёл, 4–6 — решка.",
        )

    try:
        if DRAFT_DICE_OVERRIDE is not None:
            if DRAFT_DICE_OVERRIDE not in range(1, 7):
                raise ValueError("DRAFT_DICE_OVERRIDE must be between 1 and 6")
            dice_value = DRAFT_DICE_OVERRIDE
            roll_notice = f"Тестовый бросок кубика: {dice_value}."
        else:
            # Telegram returns the animated dice result in Message.dice.value.
            dice_message = await bot.send_dice(chat_id=int(match["chats"][0]), emoji="🎲")
            dice = dice_message.dice
            if dice is None or dice.value not in range(1, 7):
                raise RuntimeError("Telegram did not return a valid dice result")
            dice_value = dice.value
            roll_notice = ""
            try:
                await bot.copy_message(
                    chat_id=int(match["chats"][1]),
                    from_chat_id=int(match["chats"][0]),
                    message_id=dice_message.message_id,
                )
            except Exception:
                logger.exception("Unable to copy the dice animation to the second player")
                await bot.send_message(int(match["chats"][1]), f"🎲 Выпало {dice_value}.")
    except Exception:
        logger.exception("Unable to toss dice for snake draft")
        for player_id in match["players"]:
            active_matches.pop(int(player_id), None)
        online_matches.pop(match_id, None)
        for chat_id in match["chats"]:
            await bot.send_message(
                chat_id,
                "Не удалось провести жеребьёвку. Попробуй начать подбор ещё раз.",
                reply_markup=ReplyKeyboardRemove(),
            )
        return

    winning_side = "орёл" if dice_value <= 3 else "решка"
    first_picker = coin_sides[winning_side]
    match["draft_order"] = [first_picker, 1 - first_picker]
    for index, chat_id in enumerate(match["chats"]):
        result_text = (
            f"{roll_notice + ' ' if roll_notice else ''}Выпало {dice_value} — {winning_side}. "
            f"Первым выбирает {player_label(player_data[first_picker])}."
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
    token = secrets.token_urlsafe(8)
    host = {
        "telegram_id": message.from_user.id,
        "db_id": await get_or_create_player(message.from_user.id, message.from_user.username),
        "chat_id": message.chat.id,
        "username": message.from_user.username,
        "display_name": message.from_user.full_name,
    }
    invite_tokens[token] = {"host": host, "mode": mode}
    battle_setup[(message.chat.id, message.from_user.id)] = {"stage": "invite_wait", "token": token}
    link = f"https://t.me/{bot_user.username}?start=duel_{token}"
    await message.answer(
        f"Отправь другу эту ссылку. Вызов действует, пока бот запущен:\n{link}",
        reply_markup=battle_keyboard([], placeholder="Ожидаем принятия вызова"),
    )


async def offer_invite(message: Message, token: str, db_id: int) -> None:
    if message.from_user is None or message.chat is None:
        return
    invite = invite_tokens.get(token)
    if invite is None:
        await message.answer("Приглашение не найдено или уже истекло.")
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
@dp.callback_query(F.data == "сдаться")
async def surrender_callback(query: CallbackQuery) -> None:
    if query.from_user is None:
        await query.answer()
        return
    match_id = active_matches.get(query.from_user.id)
    match = online_matches.get(match_id) if match_id is not None else None
    if match is None:
        await query.answer("Активный бой не найден.", show_alert=True)
        return

    async with match["lock"]:
        player_index = match["players"].index(query.from_user.id)
        await query.answer("Ты сдался.")
        await finish_online_match(query.bot, match, 1 - player_index, "surrender")


@dp.callback_query(F.data.startswith("действие "))
async def battle_action_callback(query: CallbackQuery) -> None:
    if query.from_user is None:
        await query.answer()
        return
    match_id = active_matches.get(query.from_user.id)
    match = online_matches.get(match_id) if match_id is not None else None
    if match is None:
        await query.answer("Активный бой не найден.", show_alert=True)
        return

    async with match["lock"]:
        battle = match.get("battle")
        if not isinstance(battle, Battle):
            await query.answer("Бой ещё не начался.", show_alert=True)
            return
        player_index = match["players"].index(query.from_user.id)
        if player_index != battle.turn_index:
            await query.answer("Сейчас ход соперника.", show_alert=True)
            return

        action = (query.data or "").partition(" ")[2]
        try:
            events = await apply_online_action(match, player_index, action)
        except ValueError as exc:
            await query.answer(str(exc), show_alert=True)
            return

        await query.answer()
        if battle.finished:
            await finish_online_match(
                query.bot,
                match,
                battle.winner,
                "draw" if battle.winner is None else "normal",
            )
        else:
            await send_match_turn(query.bot, match, events)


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
    if value == BUTTON_CANCEL_QUEUE and await cancel_matchmaking(message):
        return

    invite_token = pending_invites_by_player.get(message.from_user.id)
    if invite_token and value in (BUTTON_ACCEPT, BUTTON_DECLINE):
        pending_invites_by_player.pop(message.from_user.id, None)
        invite = invite_tokens.get(invite_token)
        if invite is None:
            await message.answer("Приглашение больше недоступно.", reply_markup=ReplyKeyboardRemove())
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
            if not isinstance(battle, Battle):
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

            if value == BUTTON_SURRENDER:
                await finish_online_match(message.bot, match, 1 - player_index, "surrender")
                return
            if player_index != battle.turn_index:
                await message.answer("Сейчас ход соперника.", reply_markup=ReplyKeyboardRemove())
                return
            action = action_for_label(battle, value)
            if action is None:
                await message.answer("Выбери доступное действие кнопкой под полем ввода.", reply_markup=action_keyboard(battle))
                return
            try:
                events = await apply_online_action(match, player_index, action)
            except ValueError as exc:
                await message.answer(str(exc), reply_markup=action_keyboard(battle))
                return
            if battle.finished:
                await finish_online_match(message.bot, match, battle.winner, "draw" if battle.winner is None else "normal")
            else:
                await send_match_turn(message.bot, match, events)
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
    if sys.platform == "win32":
        asyncio.run(
            main(),
            loop_factory=lambda: asyncio.SelectorEventLoop(
                selectors.SelectSelector()
            ),
        )
    else:
        asyncio.run(main())
