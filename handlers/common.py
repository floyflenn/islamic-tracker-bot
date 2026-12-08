import html
import logging
from typing import Optional

from aiogram import F, Router, types
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from services.user_service import (
    get_style, get_user, is_linked, register_user, set_style, touch_user,
)
from utils import make_inline_button, make_reply_button, safe_name

logger = logging.getLogger(__name__)
router = Router()

# Explicit unicode escapes keep the apostrophe a straight U+0027.
BTN_PRAYERS = "\U0001F4FF Today's Prayers"
BTN_TASKS = "\u2705 My Tasks"
BTN_MISSED = "\U0001F4C5 Missed"
BTN_SUMMARY = "\U0001F4CA Summary"
BTN_ADD = "\u2795 Add Task"
BTN_GROUPS = "\U0001F4E2 Manage Groups"
BTN_SETTINGS = "\u2699\uFE0F Settings"
MENU_BUTTONS = {BTN_PRAYERS, BTN_TASKS, BTN_MISSED, BTN_SUMMARY, BTN_ADD, BTN_GROUPS, BTN_SETTINGS}

MAX_NAME_LEN = 64
NOT_REGISTERED_TXT = "You are not registered yet. Send /start in a private chat with me first."


class Onboarding(StatesGroup):
    name = State()


async def require_user(message: types.Message) -> Optional[tuple]:
    """Return the user row, or reply with a registration hint and return None."""
    user = await get_user(message.from_user.id)
    if not user:
        await message.answer(NOT_REGISTERED_TXT)
    return user


def validate_display_name(text: Optional[str]) -> Optional[str]:
    """Cleaned name, or None if not acceptable."""
    name = " ".join((text or "").split())
    if not name or len(name) > MAX_NAME_LEN or name.startswith("/") or name in MENU_BUTTONS:
        return None
    return name


@router.message(CommandStart())
async def start(message: types.Message, state: FSMContext):
    user = await get_user(message.from_user.id)

    if message.chat.type in ("group", "supergroup"):
        if not user:
            bot_info = await message.bot.get_me()
            kb = InlineKeyboardBuilder()
            kb.add(make_inline_button(text="Register in private", url=f"https://t.me/{bot_info.username}?start=reg"))
            await message.reply("You are not registered.\nStart the bot in private first.", reply_markup=kb.as_markup())
            return
        name = html.escape(safe_name(user[0]))
        if await is_linked(message.from_user.id, message.chat.id):
            await message.reply(f"\u2705 <b>{name}</b>, you are already connected to this group.", parse_mode="HTML")
        else:
            kb = InlineKeyboardBuilder()
            kb.add(make_inline_button(text="Connect me", callback_data=f"join:{message.chat.id}"))
            await message.reply(f"Hello <b>{name}</b>!\nTap to connect.", reply_markup=kb.as_markup(), parse_mode="HTML")
        return

    if not user:
        await message.answer("Assalomu alaykum!\nEnter your display name:")
        await state.set_state(Onboarding.name)
    else:
        await touch_user(message.from_user.id, message.from_user.username)
        await show_main_menu(message, user[0])


async def show_main_menu(message: types.Message, name: str):
    kb = ReplyKeyboardBuilder()
    for text in (BTN_PRAYERS, BTN_TASKS, BTN_MISSED, BTN_SUMMARY, BTN_ADD, BTN_GROUPS, BTN_SETTINGS):
        kb.add(make_reply_button(text=text))
    kb.adjust(2, 2, 3)
    txt = (
        f"Welcome back, <b>{html.escape(safe_name(name))}</b>\n\n"
        "/prayers - Prayer dashboard\n"
        "/missed - 7-day history\n"
        "/tasks - Task list\n"
        "/settings - Preferences"
    )
    await message.answer(txt, reply_markup=kb.as_markup(resize_keyboard=True), parse_mode="HTML")


@router.message(Onboarding.name, F.chat.type == "private")
async def save_name(message: types.Message, state: FSMContext):
    name = validate_display_name(message.text)
    if not name:
        await message.answer(f"Please send your name as text (1-{MAX_NAME_LEN} characters, not a command).")
        return
    is_new = await register_user(message.from_user.id, message.from_user.username, name)
    await state.clear()
    if is_new:
        logger.info("New user registered: %s", message.from_user.id)
    await show_main_menu(message, name)


def _style_kb(current: str):
    kb = InlineKeyboardBuilder()
    for style, example in (("Option A", "Bomdod"), ("Option B", "Fajr")):
        mark = "✅ " if current == style else ""
        kb.add(make_inline_button(text=f"{mark}{style} ({example}, ...)", callback_data=f"set:style:{style}"))
    kb.adjust(1)
    return kb.as_markup()


@router.message(F.text == BTN_SETTINGS)
@router.message(Command("settings"))
async def cmd_settings(message: types.Message):
    if message.chat.type != "private" or not await require_user(message):
        return
    current = await get_style(message.from_user.id)
    await message.answer("\u2699\uFE0F <b>Preferences</b>\nChoose prayer naming style:",
                         reply_markup=_style_kb(current), parse_mode="HTML")


@router.callback_query(F.data.startswith("set:style:"))
async def set_style_cb(callback: types.CallbackQuery):
    new_style = callback.data.split(":", 2)[2]
    if not await set_style(callback.from_user.id, new_style):
        await callback.answer("Unknown option.", show_alert=True)
        return
    await callback.answer("Saved.")
    try:
        await callback.message.edit_reply_markup(reply_markup=_style_kb(new_style))
    except Exception:
        pass  # message unchanged or too old
