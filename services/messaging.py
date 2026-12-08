"""Safe Telegram sending for background jobs: handles blocked users, kicked bot, flood limits."""
import asyncio
import logging
from typing import Optional

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramForbiddenError,
    TelegramMigrateToChat,
    TelegramRetryAfter,
)
from aiogram.types import Message

from services.user_service import disable_group, disable_user, migrate_group_id

logger = logging.getLogger(__name__)
SEND_DELAY = 0.05  # gentle pacing between bulk messages


async def _on_forbidden(chat_id: int) -> None:
    if chat_id > 0:
        await disable_user(chat_id)
    else:
        await disable_group(chat_id)
    logger.warning("Chat %s is not reachable (blocked/removed); notifications disabled", chat_id)


async def safe_send(bot: Bot, chat_id: int, text: str, **kwargs) -> Optional[Message]:
    """Send a message; returns None on failure (already logged/handled)."""
    for attempt in range(2):
        try:
            msg = await bot.send_message(chat_id, text, **kwargs)
            await asyncio.sleep(SEND_DELAY)
            return msg
        except TelegramRetryAfter as e:
            if attempt:
                break
            await asyncio.sleep(min(e.retry_after, 30))
        except TelegramMigrateToChat as e:
            await migrate_group_id(chat_id, e.migrate_to_chat_id)
            logger.warning("Group %s migrated to %s", chat_id, e.migrate_to_chat_id)
            chat_id = e.migrate_to_chat_id
        except TelegramForbiddenError:
            await _on_forbidden(chat_id)
            return None
        except TelegramAPIError as e:
            logger.warning("Send to %s failed: %s", chat_id, e)
            return None
    logger.warning("Send to %s failed after retry", chat_id)
    return None


async def safe_delete(bot: Bot, chat_id: int, message_id: Optional[int]) -> None:
    if not message_id:
        return
    try:
        await bot.delete_message(chat_id, message_id)
    except TelegramAPIError:
        pass  # already deleted or too old: nothing to do
