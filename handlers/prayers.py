import html
import logging
from typing import Optional

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import PRAYER_KEYS
from handlers.common import BTN_MISSED, BTN_PRAYERS, BTN_SUMMARY, NOT_REGISTERED_TXT, require_user
from services.prayer_service import (
    get_missed_since, get_prayed_map, get_prayed_set, get_prayer_times, get_time_logic,
    get_user_summary_stats, has_started, is_editable_date, mark_all_started, prayer_end,
    set_prayer_status, toggle_prayer,
)
from services.task_service import count_today_tasks
from services.texts import group_progress_text, group_reminder_kb, group_reminder_text
from services.user_service import active_group_members, get_style, get_user, is_linked, set_group_state
from utils import (
    format_date_short, get_prayer_name_display, get_previous_dates, is_valid_date,
    make_inline_button, now_local, progress_bar, safe_name, today_str,
)

logger = logging.getLogger(__name__)
router = Router()

TIMES_UNAVAILABLE_TXT = "Could not load prayer times. Please try again later."
EXPIRED_TXT = "This button is no longer valid."


def _daily_greeting() -> str:
    hour = now_local().hour
    if hour < 6:
        return "🌙"
    if hour < 12:
        return "🌅"
    if hour < 17:
        return "☀️"
    if hour < 20:
        return "🌇"
    return "🌙"


def _now_hm() -> str:
    return now_local().strftime("%H:%M")


async def generate_prayer_ui(user_id: int):
    """(text, keyboard) of today's dashboard; (None, reason) if it cannot be built."""
    user_row = await get_user(user_id)
    if not user_row:
        return None, NOT_REGISTERED_TXT
    times = await get_prayer_times()
    if not times:
        return None, TIMES_UNAVAILABLE_TXT

    name, style, streak, total_prayers = user_row
    today = today_str()
    now_hm = _now_hm()
    prayed = await get_prayed_set(user_id, today)
    daily_done = len(prayed)
    active_p, end_t, next_p, start_t = get_time_logic(times, now_hm)

    streak_txt = f" 🔥 {streak}" if streak > 0 else ""
    total_txt = f"  •  🏅 {total_prayers}" if total_prayers > 0 else ""
    txt = (
        f"{_daily_greeting()} <b>Islamic Tracker</b>\n"
        "────────────\n"
        f"👤 <a href='tg://user?id={user_id}'>{html.escape(safe_name(name))}</a>{streak_txt}{total_txt}\n"
        f"📅 {today}  •  {progress_bar(daily_done, len(PRAYER_KEYS))}\n"
        "────────────\n"
    )
    if active_p:
        txt += f"▶ <b>Ongoing: {get_prayer_name_display(active_p, style)}</b>\n⏳ <b>Ends: {end_t}</b>\n"
    elif next_p:
        txt += f"⏭ <b>Next: {get_prayer_name_display(next_p, style)}</b>\n⏳ <b>Starts: {start_t}</b>\n"
    elif daily_done == len(PRAYER_KEYS):
        txt += "✨ <b>All prayers completed today!</b>\n"
    else:
        txt += "🌙 <b>Day complete</b>\n"
    txt += "\n<i>Update status:</i>"

    kb = InlineKeyboardBuilder()
    for key in PRAYER_KEYS:
        if key in prayed:
            icon = "✅"
        elif now_hm > prayer_end(key, times):
            icon = "❌"
        else:
            icon = "⏳"
        prefix = "▶ " if key == active_p else ""
        kb.add(make_inline_button(
            text=f"{prefix}{get_prayer_name_display(key, style)} {times[key]} | {icon}",
            callback_data=f"pray:toggle:{key}:{user_id}",
        ))
    kb.add(make_inline_button(text="🔄 Refresh", callback_data=f"pray:refresh:{user_id}"))
    kb.adjust(1)
    return txt, kb.as_markup()


@router.message(F.text.in_([BTN_PRAYERS, "📿 Today’s Prayers", "📿 Today's Prayers"]))
@router.message(Command("prayers"))
async def cmd_prayers(message: types.Message):
    txt, kb = await generate_prayer_ui(message.from_user.id)
    if txt:
        await message.answer(txt, reply_markup=kb, parse_mode="HTML")
    else:
        await message.answer(kb)


async def _refresh_dashboard(callback: types.CallbackQuery, user_id: int) -> None:
    txt, kb = await generate_prayer_ui(user_id)
    if txt:
        try:
            await callback.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
        except Exception:
            pass  # unchanged or too old


def _parse_date(value: Optional[str]) -> Optional[str]:
    """Date from callback data; None if missing (old buttons) means today."""
    if value is None:
        return today_str()
    return value if is_valid_date(value) else ""


@router.callback_query(F.data.startswith("pray:"))
async def prayer_callback(callback: types.CallbackQuery):
    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else ""
    try:
        if action == "grp_done":
            # pray:grp_done:PRAYER[:DATE]
            await handle_group_pray_click(callback, parts[2], _parse_date(parts[3] if len(parts) > 3 else None))
            return
        if action == "prayed_all_grp":
            # pray:prayed_all_grp:GID:DATE
            await handle_group_prayed_all(callback, int(parts[2]), _parse_date(parts[3]))
            return
        target_uid = int(parts[-1])
    except (IndexError, ValueError):
        await callback.answer(EXPIRED_TXT, show_alert=True)
        return

    if callback.from_user.id != target_uid:
        await callback.answer("This button is not for you.", show_alert=True)
        return
    if not await get_user(target_uid):
        await callback.answer(NOT_REGISTERED_TXT, show_alert=True)
        return

    if action == "toggle":
        # pray:toggle:PRAYER:UID (dashboard, always today)
        await _handle_toggle_today(callback, target_uid, parts[2])
        return
    if action == "set_prayed":
        # pray:set_prayed:PRAYER[:DATE]:UID
        date = _parse_date(parts[3] if len(parts) > 4 else None)
        await _handle_set_prayed(callback, target_uid, parts[2], date)
        return
    if action == "prayed_all_today":
        # pray:prayed_all_today[:DATE]:UID
        date = _parse_date(parts[2] if len(parts) > 3 else None)
        if not date or not is_editable_date(date):
            await callback.answer(EXPIRED_TXT, show_alert=True)
            return
        count = await mark_all_started(target_uid, date, await get_prayer_times())
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        await callback.answer(f"Marked {count} prayer(s) as prayed ✅" if count else "Already marked ✅")
        return

    # refresh and unknown actions just redraw the dashboard
    await _refresh_dashboard(callback, target_uid)
    await callback.answer()


async def _handle_toggle_today(callback: types.CallbackQuery, user_id: int, prayer: str) -> None:
    if prayer not in PRAYER_KEYS:
        await callback.answer(EXPIRED_TXT, show_alert=True)
        return
    today = today_str()
    prayed = prayer in await get_prayed_set(user_id, today)
    if not prayed and not has_started(prayer, await get_prayer_times(), today, _now_hm()):
        await callback.answer("This prayer has not started yet.", show_alert=True)
        return
    await toggle_prayer(user_id, today, prayer)
    await _refresh_dashboard(callback, user_id)
    await callback.answer()


async def _handle_set_prayed(callback: types.CallbackQuery, user_id: int, prayer: str, date: str) -> None:
    if prayer not in PRAYER_KEYS or not date or not is_editable_date(date):
        await callback.answer(EXPIRED_TXT, show_alert=True)
        return
    if not has_started(prayer, await get_prayer_times(), date, _now_hm()):
        await callback.answer("This prayer has not started yet.", show_alert=True)
        return
    await set_prayer_status(user_id, date, prayer, True)
    await callback.answer("Marked as prayed ✅")
    await _refresh_dashboard(callback, user_id)


async def handle_group_pray_click(callback: types.CallbackQuery, prayer: str, date: str) -> None:
    """'I've prayed' in a group alert: sets (never unsets) the prayer, then redraws progress."""
    uid = callback.from_user.id
    gid = callback.message.chat.id
    if prayer not in PRAYER_KEYS or not date or not is_editable_date(date):
        await callback.answer(EXPIRED_TXT, show_alert=True)
        return
    if not await is_linked(uid, gid, active_only=True):
        await callback.answer("Link this group first with /start.", show_alert=True)
        return
    times = await get_prayer_times()
    if not has_started(prayer, times, date, _now_hm()):
        await callback.answer("This prayer has not started yet.", show_alert=True)
        return

    changed = await set_prayer_status(uid, date, prayer, True)
    members = (await active_group_members(gid)).get(gid, [])
    if members and times:
        prayed_map = await get_prayed_map(date, [m[0] for m in members])
        text = group_progress_text(prayer, times, members, prayed_map)
        kb = InlineKeyboardBuilder()
        kb.add(make_inline_button(text="I've prayed ✅", callback_data=f"pray:grp_done:{prayer}:{date}"))
        try:
            await callback.message.edit_text(text, reply_markup=kb.as_markup(), parse_mode="HTML")
        except Exception:
            pass
    await callback.answer("Updated." if changed else "Already marked ✅")


async def handle_group_prayed_all(callback: types.CallbackQuery, gid: int, date: str) -> None:
    """'Прочитал все' in the 23:00 group reminder: mark all started prayers, redraw or delete."""
    uid = callback.from_user.id
    if not date or not is_editable_date(date):
        await callback.answer(EXPIRED_TXT, show_alert=True)
        return
    if not await is_linked(uid, gid, active_only=True):
        await callback.answer("Ты не привязан к этой группе.", show_alert=True)
        return

    await mark_all_started(uid, date, await get_prayer_times())
    await callback.answer("Отмечено ✅")

    members = (await active_group_members(gid)).get(gid, [])
    text = group_reminder_text(members, await get_prayed_map(date, [m[0] for m in members]))
    if text is None:
        try:
            await callback.message.delete()
        except Exception:
            try:
                await callback.message.edit_reply_markup(reply_markup=None)
            except Exception:
                pass
        await set_group_state(gid, "reminder_message_id", None)
        return
    try:
        await callback.message.edit_text(text, reply_markup=group_reminder_kb(gid, date), parse_mode="HTML")
    except Exception:
        pass


@router.message(F.text == BTN_SUMMARY)
@router.message(Command("summary"))
async def cmd_summary(message: types.Message):
    if message.chat.type != "private" or not await require_user(message):
        return
    uid = message.from_user.id
    fajr, dhuhr, asr_p, maghrib, isha, total_prayers, streak = await get_user_summary_stats(uid)
    style = await get_style(uid)
    tasks_done, tasks_total = await count_today_tasks(uid)
    daily_done = len(await get_prayed_set(uid, today_str()))
    counts = {"Bomdod": fajr, "Peshin": dhuhr, "Asr": asr_p, "Shom": maghrib, "Xufton": isha}

    txt = "📊 <b>Your Summary</b>\n\n"
    txt += f"📅 <b>Today:</b> {progress_bar(daily_done, len(PRAYER_KEYS))}\n"
    if streak > 0:
        txt += f"🔥 <b>Current Streak:</b> {streak} days\n"
    txt += f"🏅 <b>Lifetime Prayers:</b> {total_prayers}\n\n<b>Prayers by Type:</b>\n"
    for key in PRAYER_KEYS:
        txt += f"  {get_prayer_name_display(key, style)}: {counts[key]}\n"
    txt += f"\n<b>Tasks Completed Today:</b> {tasks_done} / {tasks_total}"
    await message.answer(txt, parse_mode="HTML")


@router.message(F.text == BTN_MISSED)
@router.message(Command("missed"))
async def cmd_missed(message: types.Message):
    if message.chat.type != "private":
        await message.answer("This command is for private chat only.")
        return
    if await require_user(message):
        await show_missed_dashboard(message, message.from_user.id)


async def show_missed_dashboard(item, user_id: int) -> None:
    dates = sorted(get_previous_dates(7))
    style = await get_style(user_id)
    missed_by_date = await get_missed_since(user_id, dates, await get_prayer_times())

    if missed_by_date:
        history_txt = "<b>Missed Prayers:</b>\n" + "".join(
            f"📅 {format_date_short(d)} - {', '.join(get_prayer_name_display(p, style) for p in missed_by_date[d])}\n"
            for d in dates if d in missed_by_date
        )
    else:
        history_txt = "✅ <b>No missed prayers in the last 7 days.</b>\n"

    kb = InlineKeyboardBuilder()
    for d in dates:
        kb.add(make_inline_button(text=format_date_short(d), callback_data=f"missed:select:{d}:{user_id}"))
    kb.adjust(4, 3)
    txt = f"📅 <b>Missed Prayers Dashboard</b>\n\n{history_txt}\n<i>Select a date to view/update status:</i>"
    if isinstance(item, types.Message):
        await item.answer(txt, reply_markup=kb.as_markup(), parse_mode="HTML")
    else:
        try:
            await item.message.edit_text(txt, reply_markup=kb.as_markup(), parse_mode="HTML")
        except Exception:
            pass


async def show_missed_detail(callback: types.CallbackQuery, user_id: int, date_str: str) -> None:
    style = await get_style(user_id)
    prayed = await get_prayed_set(user_id, date_str)
    times = await get_prayer_times()
    now_hm = _now_hm()

    kb = InlineKeyboardBuilder()
    for key in PRAYER_KEYS:
        if not has_started(key, times, date_str, now_hm):
            continue
        icon = "✅" if key in prayed else "❌"
        kb.add(make_inline_button(
            text=f"{get_prayer_name_display(key, style)} | {icon}",
            callback_data=f"missed:toggle:{date_str}:{key}:{user_id}",
        ))
    kb.add(make_inline_button(text="⬅ Back", callback_data=f"missed:back:{user_id}"))
    kb.adjust(2)
    try:
        await callback.message.edit_text(
            f"📊 <b>Prayer Log: {format_date_short(date_str)}</b>\nTap to toggle status:",
            reply_markup=kb.as_markup(), parse_mode="HTML",
        )
    except Exception:
        pass


@router.callback_query(F.data.startswith("missed:"))
async def missed_callback(callback: types.CallbackQuery):
    parts = callback.data.split(":")
    try:
        action = parts[1]
        target_uid = int(parts[-1])
    except (IndexError, ValueError):
        await callback.answer(EXPIRED_TXT, show_alert=True)
        return
    if callback.from_user.id != target_uid:
        await callback.answer("Not allowed.", show_alert=True)
        return
    if not await get_user(target_uid):
        await callback.answer(NOT_REGISTERED_TXT, show_alert=True)
        return

    if action == "back":
        await show_missed_dashboard(callback, target_uid)
        await callback.answer()
        return

    date_str = parts[2] if len(parts) > 3 else ""
    if not is_editable_date(date_str):
        await callback.answer("This date can no longer be changed.", show_alert=True)
        return

    if action == "toggle" and len(parts) == 5:
        prayer = parts[3]
        if prayer not in PRAYER_KEYS or not has_started(prayer, await get_prayer_times(), date_str, _now_hm()):
            await callback.answer(EXPIRED_TXT, show_alert=True)
            return
        await toggle_prayer(target_uid, date_str, prayer)
    await show_missed_detail(callback, target_uid, date_str)
    await callback.answer()
