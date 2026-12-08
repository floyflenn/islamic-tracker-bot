"""Background jobs: prayer alerts, 23:00 reminders, 23:59 reports, nightly rollover."""
import html
import logging
from datetime import datetime, timedelta

from aiogram import Bot
from aiogram.utils.keyboard import InlineKeyboardBuilder
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from config import DATE_FMT, TZ
from database import execute, fetch_all, get_meta, set_meta
from services.messaging import safe_delete, safe_send
from services.prayer_service import (
    current_prayer_start, get_prayed_map, get_prayer_times, pending_keys, reset_broken_streaks,
)
from services.task_service import count_today_tasks
from services.texts import (
    group_alert_kb, group_alert_text, group_reminder_kb, group_reminder_text,
    group_report_text, personal_report_text,
)
from services.user_service import active_group_members, get_group_state, private_only_users, set_group_state
from utils import make_inline_button, now_local, safe_name, today_str

logger = logging.getLogger(__name__)
scheduler = AsyncIOScheduler(timezone=TZ)

ALERT_CATCH_UP_MINUTES = 10  # after a restart, still send an alert this late
LAST_ALERT_KEY = "last_alert"  # meta value "YYYY-MM-DD|Prayer"


def start_scheduler(bot: Bot) -> None:
    common = {"replace_existing": True, "coalesce": True, "max_instances": 1}
    scheduler.add_job(check_alerts, "cron", second=5, args=[bot], id="prayer_check",
                      misfire_grace_time=30, **common)
    scheduler.add_job(send_2300_reminders, "cron", hour=23, minute=0, args=[bot], id="reminder_2300",
                      misfire_grace_time=600, **common)
    scheduler.add_job(send_daily_reports, "cron", hour=23, minute=59, args=[bot], id="daily_report",
                      misfire_grace_time=55, **common)
    scheduler.add_job(daily_rollover, "cron", hour=0, minute=5, id="daily_rollover",
                      misfire_grace_time=3600, **common)
    scheduler.start()


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)


# ---------------- prayer alerts ---------------- #

async def check_alerts(bot: Bot) -> None:
    """Every minute: send the current prayer's alert once (also after a short downtime)."""
    times = await get_prayer_times()
    if not times:
        return
    now = now_local()
    prayer = current_prayer_start(times, now.strftime("%H:%M"))
    if not prayer:
        return
    today = now.strftime(DATE_FMT)
    alert_id = f"{today}|{prayer}"
    if await get_meta(LAST_ALERT_KEY) == alert_id:
        return
    start = TZ.localize(datetime.strptime(f"{today} {times[prayer]}", f"{DATE_FMT} %H:%M"))
    # Mark first so a crash mid-way never causes a second round of messages.
    await set_meta(LAST_ALERT_KEY, alert_id)
    if now - start > timedelta(minutes=ALERT_CATCH_UP_MINUTES):
        return  # too late (e.g. bot was down); skip silently
    groups_ok, groups_total = await send_group_alerts(bot, prayer, times, today)
    users_ok, users_total = await send_private_alerts(bot, prayer, times, today)
    logger.info("%s alert: groups %d/%d, users %d/%d", prayer, groups_ok, groups_total, users_ok, users_total)


async def send_group_alerts(bot: Bot, prayer: str, times: dict, date: str):
    groups = await active_group_members()
    sent_count = 0
    for gid, members in groups.items():
        # Replace the previous prayer message (Bomdod starts a new day, keep yesterday's).
        if prayer != "Bomdod":
            await safe_delete(bot, gid, await get_group_state(gid, "last_message_id"))
        sent = await safe_send(bot, gid, group_alert_text(prayer, times, members),
                               reply_markup=group_alert_kb(prayer, date), parse_mode="HTML")
        if sent:
            sent_count += 1
            await set_group_state(sent.chat.id, "last_message_id", sent.message_id)
    return sent_count, len(groups)


async def send_private_alerts(bot: Bot, prayer: str, times: dict, date: str):
    users = await private_only_users()
    sent_count = 0
    for uid, name in users:
        kb = InlineKeyboardBuilder()
        kb.add(make_inline_button(text=f"I prayed {prayer} ✅", callback_data=f"pray:set_prayed:{prayer}:{date}:{uid}"))
        msg = f"🕌 <b>{html.escape(safe_name(name))}</b>\nTime for <b>{prayer}</b> ({times[prayer]})"
        if await safe_send(bot, uid, msg, reply_markup=kb.as_markup(), parse_mode="HTML"):
            sent_count += 1
    return sent_count, len(users)


# ---------------- 23:00 reminders ---------------- #

async def send_2300_reminders(bot: Bot) -> None:
    """One message per group listing members with unmarked prayers; private ones for others."""
    today = today_str()
    prayed_map = await get_prayed_map(today)

    groups_sent = 0
    for gid, members in (await active_group_members()).items():
        text = group_reminder_text(members, prayed_map)
        if text is None:
            continue  # everyone prayed
        await safe_delete(bot, gid, await get_group_state(gid, "reminder_message_id"))
        sent = await safe_send(bot, gid, text, reply_markup=group_reminder_kb(gid, today), parse_mode="HTML")
        if sent:
            groups_sent += 1
            await set_group_state(sent.chat.id, "reminder_message_id", sent.message_id)

    users_sent = 0
    for uid, _name in await private_only_users():
        pending = pending_keys(prayed_map.get(uid, set()))
        if not pending:
            continue
        kb = InlineKeyboardBuilder()
        kb.add(make_inline_button(text="Прочитал все ✅", callback_data=f"pray:prayed_all_today:{today}:{uid}"))
        msg = f"⏳ <b>Один час до конца дня!</b>\nВы ещё не отметили: <b>{', '.join(pending)}</b>"
        if await safe_send(bot, uid, msg, reply_markup=kb.as_markup(), parse_mode="HTML"):
            users_sent += 1
    logger.info("23:00 reminders sent: groups %d, users %d", groups_sent, users_sent)


# ---------------- 23:59 reports ---------------- #

async def send_daily_reports(bot: Bot) -> None:
    """One combined report per group; a personal report for users without an active group."""
    today = today_str()
    prayed_map = await get_prayed_map(today)

    groups = await active_group_members()
    groups_sent = 0
    for gid, members in groups.items():
        if await safe_send(bot, gid, group_report_text(today, members, prayed_map), parse_mode="HTML"):
            groups_sent += 1

    private_ids = {uid for uid, _ in await private_only_users()}
    users_sent = 0
    if private_ids:
        rows = await fetch_all("SELECT user_id, display_name, prayer_streak, total_prayers FROM users")
        for uid, name, streak, total in rows:
            if uid not in private_ids:
                continue
            done, total_tasks = await count_today_tasks(uid)
            text = personal_report_text(today, name, streak, total, prayed_map.get(uid, set()), done, total_tasks)
            if await safe_send(bot, uid, text, parse_mode="HTML"):
                users_sent += 1
    logger.info("Daily reports sent: groups %d/%d, users %d/%d",
                groups_sent, len(groups), users_sent, len(private_ids))


# ---------------- nightly rollover ---------------- #

async def daily_rollover() -> None:
    """Reset broken streaks (catches up after downtime) and prune old data. Idempotent."""
    reset = await reset_broken_streaks()
    now = now_local()
    log_cutoff = (now - timedelta(days=30)).strftime(DATE_FMT)
    cache_cutoff = (now - timedelta(days=7)).strftime(DATE_FMT)
    today = now.strftime(DATE_FMT)
    logs = await execute("DELETE FROM prayer_logs WHERE date < ?", (log_cutoff,))
    await execute("DELETE FROM prayer_times WHERE date < ?", (cache_cutoff,))
    tasks = await execute("DELETE FROM tasks WHERE task_type='one_time' AND created_date < ?", (today,))
    await execute(
        "DELETE FROM group_state WHERE group_id NOT IN "
        "(SELECT group_id FROM group_prefs WHERE enable_notifications=1)"
    )
    logger.info("Daily rollover: %d streak(s) reset, %d old log(s), %d old task(s) removed", reset, logs, tasks)
