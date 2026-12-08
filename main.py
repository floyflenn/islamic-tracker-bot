import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher

from config import LOG_LEVEL, TOKEN
from database import close_db, open_db
from handlers import setup_routers
from scheduler import daily_rollover, start_scheduler, stop_scheduler

logger = logging.getLogger("bot")

# Third-party loggers that are chatty at INFO (per update / per job run).
NOISY_LOGGERS = ("aiogram", "aiogram.event", "aiogram.dispatcher", "apscheduler",
                 "aiohttp", "aiosqlite", "asyncio", "urllib3")


def setup_logging() -> None:
    """Minimal stdout logging; level from LOG_LEVEL env var (default INFO)."""
    level = getattr(logging, LOG_LEVEL, logging.INFO)
    logging.basicConfig(
        level=level,
        stream=sys.stdout,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


async def main() -> None:
    if not TOKEN:
        logger.error("BOT_TOKEN is not set (environment or .env)")
        return
    bot = Bot(token=TOKEN)  # validates the token format before anything is opened
    dp = Dispatcher()
    dp.include_router(setup_routers())
    try:
        await open_db()
        await daily_rollover()  # catch up if the bot was down at 00:05
        start_scheduler(bot)
        await bot.delete_webhook(drop_pending_updates=True)
        me = await bot.get_me()
        logger.info("Bot started as @%s", me.username)
        await dp.start_polling(bot)
    finally:
        stop_scheduler()
        await bot.session.close()
        await close_db()
        logger.info("Bot stopped")


if __name__ == "__main__":
    setup_logging()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
    except Exception:
        logger.exception("Bot crashed")
        sys.exit(1)
