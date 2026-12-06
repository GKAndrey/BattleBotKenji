import asyncio
import logging
import random
import secrets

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
    create_battle,
    record_battle_action,
    finish_battle,
)
from battle import ABILITY_SLOT, Battle, RULES_VERSION, render_state

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)
dp = Dispatcher()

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
CHARACTER_ACTIONS = {
    "vivian": [("shield", "🛡 Щит"), ("attack", "⚔️ Меч"), ("dodge", "💨 Уворот"), ("ultimate", "✨ Ульта")],
    "lutius": [("shoulder", "🛡 Плечо"), ("attack", "⚔️ Меч"), ("shot", "🏹 Выстрел"), ("ultimate", "✨ Ульта")],
    "hades": [("shot", "🏹 Выстрел"), ("attack", "🗡 Оружие"), ("helmet", "⛑ Шлем"), ("ultimate", "🔥 Ульта")],
    "nokturt": [("sacrifice", "🩸 Жертвенная рука"), ("attack", "⚔️ Меч"), ("dodge", "💨 Уворот"), ("ultimate", "🌑 Тень смерти")],
    "morana": [("bite", "🩸 Укус"), ("grip", "🩸 Кровавая хватка"), ("fog", "🌫 Туман"), ("ultimate", "🌕 Кровавая луна")],
}


BUTTON_CANCEL = "✖️ Отмена"
BUTTON_SURRENDER = "🏳️ Сдаться"
BUTTON_CANCEL_QUEUE = "✖️ Отменить поиск"
BUTTON_ACCEPT = "✅ Принять вызов"
BUTTON_DECLINE = "❌ Отклонить вызов"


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
    return battle_keyboard(actions, placeholder=f"Ходит {fighter.name}", footer=BUTTON_SURRENDER)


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


async def send_match_turn(bot: Bot, match: dict[str, object], events: list[str] | None = None) -> None:
    battle = match["battle"]
    players = match["players"]
    chats = match["chats"]
    if not isinstance(battle, Battle):
        return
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
        await bot.send_message(chat_id, text, reply_markup=markup)


async def finish_online_match(bot: Bot, match: dict[str, object], winner_index: int | None, result_type: str) -> None:
    battle = match["battle"]
    players = match["players"]
    if not isinstance(battle, Battle):
        return
    winner_db_id = None if winner_index is None else int(match["db_players"][winner_index])
    await finish_battle(int(match["db_battle_id"]), winner_db_id, result_type)
    for player_id in players:
        active_matches.pop(int(player_id), None)
    online_matches.pop(int(match["id"]), None)
    snapshot = render_state(battle)
    winner_name = "Ничья" if winner_index is None else player_label(match["player_data"][winner_index])
    for chat_id in match["chats"]:
        await bot.send_message(
            chat_id,
            f"🏁 Бой завершён. Победитель: {winner_name}.\n\n{snapshot}",
            reply_markup=ReplyKeyboardRemove(),
        )


async def start_combat(bot: Bot, match: dict[str, object], first_turn: int) -> None:
    players = match["players"]
    selected = match["selected"]
    try:
        db_battle_id = await create_battle(
            [(int(players[i]), str(selected[i])) for i in range(2)],
            rules_version=RULES_VERSION,
        )
        battle = Battle.create(str(selected[0]), str(selected[1]))
        battle.turn_index = first_turn
        battle.round_start_index = first_turn
        match["db_battle_id"] = db_battle_id
        match["battle"] = battle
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

    rolls = [random.randint(1, 20), random.randint(1, 20)]
    while rolls[0] == rolls[1]:
        rolls = [random.randint(1, 20), random.randint(1, 20)]
    first_picker = 0 if rolls[0] > rolls[1] else 1
    match["rolls"] = rolls
    match["draft_order"] = [first_picker, 1 - first_picker]
    for index, chat_id in enumerate(match["chats"]):
        if index == first_picker:
            await bot.send_message(
                chat_id,
                f"Змеиный пик: ваш бросок {rolls[index]} против {rolls[1-index]}. Вы выбираете персонажа первым.",
                reply_markup=character_keyboard(),
            )
        else:
            await bot.send_message(
                chat_id,
                f"Змеиный пик: ожидайте выбор соперника. Ваш бросок: {rolls[index]}.",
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
    db_id = None
    if message.from_user is not None:
        db_id = await get_or_create_player(message.from_user.id, message.from_user.username)
    payload = (message.text or "").partition(" ")[2].strip()
    if payload.startswith("duel_") and db_id is not None:
        await offer_invite(message, payload.removeprefix("duel_"), db_id)
        return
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
            action_map = dict(CHARACTER_ACTIONS[battle.current.code])
            action = next((code for code, label in action_map.items() if label == value), None)
            if action is None:
                await message.answer("Выбери доступное действие кнопкой под полем ввода.", reply_markup=action_keyboard(battle))
                return
            action_no = int(match["action_no"]) + 1
            turn_no = battle.turn_no
            try:
                events = battle.act(action)
                match["action_no"] = action_no
                await record_battle_action(
                    int(match["db_battle_id"]),
                    action_no,
                    turn_no,
                    int(match["db_players"][player_index]),
                    action,
                    {"events": events, "hp": [fighter.hp for fighter in battle.fighters]},
                )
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
