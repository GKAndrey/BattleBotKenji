from __future__ import annotations

from aiogram import Dispatcher, F
from aiogram.types import CallbackQuery

from persons.hades import Hades
from persons.lutius import Lutius
from persons.morana import Morana
from persons.nokturt import Nokturt
from persons.vivian import Vivian


CHARACTER_CLASSES = {
    "vivian": Vivian,
    "lutius": Lutius,
    "hades": Hades,
    "nokturt": Nokturt,
    "morana": Morana,
}


def get_skill_description(character: str, number: int) -> str | None:
    character_class = CHARACTER_CLASSES.get(character)
    if character_class is None:
        return None
    return character_class().skill_description(number)


def register_skill_info_handlers(dispatcher: Dispatcher) -> None:
    @dispatcher.callback_query(F.data.startswith("информация "))
    async def skill_info_callback(query: CallbackQuery) -> None:
        parts = (query.data or "").split(maxsplit=2)
        if len(parts) != 3:
            await query.answer("Не удалось определить навык.", show_alert=True)
            return

        _, character, raw_number = parts
        try:
            number = int(raw_number)
        except ValueError:
            await query.answer("Не удалось определить навык.", show_alert=True)
            return

        description = get_skill_description(character, number)
        if description is None:
            await query.answer("Описание этого навыка пока не добавлено.", show_alert=True)
            return

        if query.message is not None:
            await query.message.answer(f"ℹ️ {description}")
        await query.answer()
