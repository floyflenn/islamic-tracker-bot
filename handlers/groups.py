import html
import logging

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import JOIN_TRANSITION, LEAVE_TRANSITION, ChatMemberUpdatedFilter, Command
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import PRAYER_KEYS
from database import fetch_all, fetch_one, fetch_value
from handlers.common import BTN_GROUPS, require_user
from services.prayer_service import get_prayed_map
from services.user_service import (
    active_group_members, disable_group, is_linked, is_registered, link_group,
    toggle_group_notifications, unlink_group,
)
from utils import make_inline_button, safe_name, today_str

logger = logging.getLogger(__name__)
router = Router()

GROUP_TYPES = {"group", "supergroup"}
ALLOWED_GROUP_COMMANDS = {"/start", "/prayers", "/groupleaderboard"}


async def _build_groups_menu(user_id: int):
    groups = await fetch_all(
        "SELECT group_id, group_title, enable_notifications FROM group_prefs "
        "WHERE user_id=? ORDER BY group_title COLLATE NOCASE",
        (user_id,),
    )
    kb = InlineKeyboardBuilder()
    if not groups:
        kb.add(make_inline_button(text="No groups connected yet", callback_data="grp:noop"))
        return ("📢 <b>Manage Groups</b>\n\nNo connected groups yet.\nUse /start in a group and tap Connect.",
                kb.as_markup())
    for gid, title, enabled in groups:
        t = (title[:20] + "..") if title and len(title) > 22 else (title or "Group")
        kb.add(make_inline_button(text=f"{t} | {'ON' if enabled else 'OFF'}", callback_data=f"grp:open:{gid}"))
    kb.add(make_inline_button(text="🔄 Refresh", callback_data="grp:refresh"))
    kb.adjust(1)
    return "📢 <b>Manage Groups</b>\n\nTap a group to open controls.", kb.as_markup()


async def _build_group_detail(user_id: int, group_id: int, bot: Bot):
    row = await fetch_one(
        "SELECT group_title, enable_notifications FROM group_prefs WHERE user_id=? AND group_id=?",
        (user_id, group_id),
    )
    if not row:
        return None, None
    stored_title, enabled = row
    members_count = await fetch_value(
        "SELECT COUNT(*) FROM group_prefs WHERE group_id=? AND enable_notifications=1", (group_id,), 0
    )
    title = stored_title or "Group"
    try:
        title = (await bot.get_chat(group_id)).title or title
    except TelegramAPIError:
        pass
    total_done = await fetch_value(
        "SELECT COUNT(*) FROM prayer_logs p JOIN group_prefs g ON p.user_id=g.user_id "
        "WHERE g.group_id=? AND g.enable_notifications=1 AND p.date=? AND p.status='prayed'",
        (group_id, today_str()), 0,
    )
    txt = (
        f"📢 <b>{html.escape(title)}</b>\n"
        f"<b>ID:</b> <code>{group_id}</code>\n"
        f"<b>Notifications:</b> {'ON' if enabled else 'OFF'}\n"
        f"<b>Active members:</b> {members_count}\n"
        f"<b>Today prayed entries:</b> {total_done}"
    )
    kb = InlineKeyboardBuilder()
    kb.add(make_inline_button(text="Turn OFF" if enabled else "Turn ON", callback_data=f"grp:toggle:{group_id}"))
    kb.add(make_inline_button(text="Today Report", callback_data=f"grp:report:{group_id}"))
    kb.add(make_inline_button(text="Disconnect Group", callback_data=f"grp:unlink:{group_id}"))
    kb.add(make_inline_button(text="Back", callback_data="grp:back"))
    kb.adjust(1)
    return txt, kb.as_markup()


async def _edit(callback: types.CallbackQuery, txt, markup) -> None:
    if not txt:
        return
    try:
        await callback.message.edit_text(txt, reply_markup=markup, parse_mode="HTML")
    except Exception:
        pass  # unchanged or too old


@router.message(F.text == BTN_GROUPS)
@router.message(Command("groups"))
async def cmd_groups(message: types.Message):
    if message.chat.type != "private" or not await require_user(message):
        return
    txt, markup = await _build_groups_menu(message.from_user.id)
    await message.answer(txt, reply_markup=markup, parse_mode="HTML")


@router.callback_query(F.data.startswith("grp:"))
async def grp_callbacks(callback: types.CallbackQuery, bot: Bot):
    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else ""
    uid = callback.from_user.id

    if action in {"noop", "refresh", "back"}:
        await _edit(callback, *(await _build_groups_menu(uid)))
        await callback.answer()
        return
    try:
        gid = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer()
        return
    if not await is_linked(uid, gid):
        await callback.answer("Group is not linked to your profile.", show_alert=True)
        return

    if action == "open":
        await _edit(callback, *(await _build_group_detail(uid, gid, bot)))
        await callback.answer()
    elif action == "toggle":
        await toggle_group_notifications(uid, gid)
        await _edit(callback, *(await _build_group_detail(uid, gid, bot)))
        await callback.answer("Updated.")
    elif action == "report":
        members = (await active_group_members(gid)).get(gid, [])
        prayed_map = await get_prayed_map(today_str(), [m[0] for m in members])
        total = len(PRAYER_KEYS)
        lines = []
        for member_uid, name, _ in members:
            prayed = len(prayed_map.get(member_uid, set()))
            lines.append(f"{'✅' if prayed == total else '⏳'} {html.escape(safe_name(name))}: {prayed}/{total}")
        await callback.answer()
        await callback.message.answer("<b>Today Report</b>\n" + ("\n".join(lines) if lines else "No active members."),
                                      parse_mode="HTML")
    elif action == "unlink":
        kb = InlineKeyboardBuilder()
        kb.add(make_inline_button(text="Yes, disconnect", callback_data=f"grp:unlink_confirm:{gid}"))
        kb.add(make_inline_button(text="Cancel", callback_data=f"grp:open:{gid}"))
        kb.adjust(1)
        try:
            await callback.message.edit_text(
                "Disconnect this group from your profile?\nYou can reconnect later with /start in the group.",
                reply_markup=kb.as_markup(),
            )
        except Exception:
            pass
        await callback.answer()
    elif action == "unlink_confirm":
        await unlink_group(uid, gid)
        await _edit(callback, *(await _build_groups_menu(uid)))
        await callback.answer("Disconnected.")
    else:
        await callback.answer()


@router.callback_query(F.data.startswith("join:"))
async def join_group(callback: types.CallbackQuery):
    chat = callback.message.chat  # trust the chat the button lives in, not the callback data
    if chat.type not in GROUP_TYPES:
        await callback.answer()
        return
    if not await is_registered(callback.from_user.id):
        await callback.answer("Register first: open me in private and send /start.", show_alert=True)
        return
    await link_group(callback.from_user.id, chat.id, chat.title or "Group")
    await callback.answer("Connected.", show_alert=True)


@router.message(Command("groupleaderboard"))
async def cmd_groupleaderboard(message: types.Message):
    # Registered before group_cleaner, otherwise the cleaner would swallow it.
    if message.chat.type == "private":
        return
    leaders = await fetch_all(
        """SELECT u.display_name, u.prayer_streak, u.total_prayers
           FROM group_prefs g JOIN users u ON g.user_id = u.user_id
           WHERE g.group_id=? AND g.enable_notifications=1
           ORDER BY u.prayer_streak DESC, u.total_prayers DESC LIMIT 10""",
        (message.chat.id,),
    )
    if not leaders:
        await message.answer("No completed profiles yet. Connect your profile first!")
        return
    lines = ["🏆 <b>Group Leaderboard</b>\n"]
    for idx, (name, streak, total) in enumerate(leaders, start=1):
        medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(idx, f"{idx}.")
        lines.append(f"{medal} {html.escape(safe_name(name))} — 🔥{streak}  •  🏅{total}")
    await message.answer("\n".join(lines), parse_mode="HTML")


@router.message(F.chat.type.in_(GROUP_TYPES))
async def group_cleaner(message: types.Message):
    """Delete unknown commands in groups to keep the chat clean."""
    if message.text and message.text.startswith("/"):
        command = message.text.split()[0].split("@")[0]
        if command not in ALLOWED_GROUP_COMMANDS:
            try:
                await message.delete()
            except TelegramAPIError:
                pass


@router.my_chat_member(F.chat.type.in_(GROUP_TYPES), ChatMemberUpdatedFilter(JOIN_TRANSITION))
async def bot_join(event: types.ChatMemberUpdated, bot: Bot):
    kb = InlineKeyboardBuilder()
    kb.add(make_inline_button(text="Connect me", callback_data=f"join:{event.chat.id}"))
    welcome_txt = (
        f"As-salamu alaykum <b>{html.escape(event.chat.title or 'everyone')}</b>! 👋\n\n"
        "Here I will remind you when it's time for Salah and keep track of everyone's prayers.\n\n"
        "By praying collectively as a community, we encourage one another!\n"
        "Tap below to connect your profile to this group so your progress is tracked here."
    )
    try:
        await bot.send_message(event.chat.id, welcome_txt, reply_markup=kb.as_markup(), parse_mode="HTML")
    except TelegramAPIError as e:
        logger.warning("Could not send welcome to group %s: %s", event.chat.id, e)


@router.my_chat_member(F.chat.type.in_(GROUP_TYPES), ChatMemberUpdatedFilter(LEAVE_TRANSITION))
async def bot_left(event: types.ChatMemberUpdated):
    await disable_group(event.chat.id)
    logger.info("Bot removed from group %s; its notifications were disabled", event.chat.id)
