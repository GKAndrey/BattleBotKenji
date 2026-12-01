import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message

from keys import BOT_TOKEN
from database.db import close_db, connect_db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)
dp = Dispatcher()


@dp.message(Command("start"))
async def start(message: Message) -> None:
    await message.answer(
        "Привет! Я бот для пошаговых PvP-дуэлей. Используй /help, чтобы узнать команды."
    )


@dp.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(
        "Доступные команды:\n"
        "/start — начать работу с ботом\n"
        "/help — показать это сообщение\n"
        "/top — посмотреть рейтинг (пока не реализован)"
    )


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
