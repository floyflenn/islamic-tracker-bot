"""Message texts and keyboards shared by handlers and scheduled jobs."""
import html
from typing import Dict, List, Optional, Set, Tuple

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import PRAYER_KEYS
from services.prayer_service import pending_keys, prayer_end
from utils import make_inline_button, progress_bar, safe_name

PRAYER_EMOJI = {"Bomdod": "🌅", "Peshin": "☀️", "Asr": "🌤", "Shom": "🌇", "Xufton": "🌙"}
Member = Tuple[int, str, int]  # (user_id, display_name, streak)


def mention(user_id: int, name: Optional[str]) -> str:
    return f"<a href='tg://user?id={user_id}'>{html.escape(safe_name(name))}</a>"


def group_alert_text(prayer: str, times: Dict[str, str], members: List[Member]) -> str:
    mentions = ", ".join(mention(uid, name) for uid, name, _ in members)
    return (
        f"{PRAYER_EMOJI.get(prayer, '🕌')} <b>{prayer}</b>  •  {times[prayer]} — {prayer_end(prayer, times)}\n\n"
        f"{mentions}\n\n<i>Tap below after you've prayed</i>"
    )


def group_alert_kb(prayer: str, date: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.add(make_inline_button(text="I've prayed ✅", callback_data=f"pray:grp_done:{prayer}:{date}"))
    return kb.as_markup()


def group_progress_text(prayer: str, times: Dict[str, str], members: List[Member],
                        prayed_map: Dict[int, Set[str]]) -> str:
    done_lines, wait_lines = [], []
    for uid, name, streak in members:
        streak_txt = f" 🔥{streak}" if streak > 0 else ""
        line = f"{mention(uid, name)}{streak_txt}"
        if prayer in prayed_map.get(uid, set()):
            done_lines.append(f"  ✅ {line}")
        else:
            wait_lines.append(f"  ⏳ {line}")
    total = len(members)
    msg = f"🕌 <b>{prayer}</b>  ({times.get(prayer, '??:??')} — {prayer_end(prayer, times)})\n"
    msg += f"{progress_bar(len(done_lines), total)}\n\n"
    if done_lines:
        msg += "<b>Completed:</b>\n" + "\n".join(done_lines) + "\n"
    if wait_lines:
        if done_lines:
            msg += "\n"
        msg += "<b>Waiting:</b>\n" + "\n".join(wait_lines) + "\n"
    if total and len(done_lines) == total:
        msg += "\n🎉 <i>Everyone has prayed — jazakAllahu khairan!</i>"
    return msg


def group_reminder_text(members: List[Member], prayed_map: Dict[int, Set[str]]) -> Optional[str]:
    """23:00 group reminder; None when everyone has prayed everything."""
    lines = []
    for uid, name, _ in members:
        pending = pending_keys(prayed_map.get(uid, set()))
        if pending:
            lines.append(f"⏳ {mention(uid, name)}: {', '.join(pending)}")
    if not lines:
        return None
    return (
        "🌙 <b>1 час до конца дня!</b>\n"
        "Следующие братья ещё не отметили намаз:\n\n"
        + "\n".join(lines)
        + "\n\n<i>Нажмите кнопку, когда прочитали все намазы</i>"
    )


def group_reminder_kb(group_id: int, date: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.add(make_inline_button(text="Прочитал все ✅", callback_data=f"pray:prayed_all_grp:{group_id}:{date}"))
    return kb.as_markup()


def personal_report_text(date: str, name: str, streak: int, total_prayers: int,
                         prayed: Set[str], tasks_done: int, tasks_total: int) -> str:
    done_list = [p for p in PRAYER_KEYS if p in prayed]
    missed = pending_keys(prayed)
    daily_done = len(done_list)
    txt = f"📋 <b>Daily Report</b> — {date}\n"
    txt += f"👤 <b>{html.escape(safe_name(name))}</b>\n\n"
    txt += f"📊 {progress_bar(daily_done, len(PRAYER_KEYS))}\n"
    if streak > 0:
        txt += f"🔥 Streak: {streak} days\n"
    if total_prayers > 0:
        txt += f"🏅 Lifetime: {total_prayers}\n"
    txt += "\n"
    if done_list:
        txt += f"✅ {', '.join(done_list)}\n"
    if missed:
        txt += f"❌ {', '.join(missed)}\n"
    if daily_done == len(PRAYER_KEYS):
        txt += "\n✨ <i>Perfect day — may Allah accept your prayers!</i>\n"
    elif daily_done >= 3:
        txt += "\n💪 <i>Good effort — keep it up tomorrow!</i>\n"
    if tasks_total > 0:
        txt += f"\n<b>Tasks:</b> {tasks_done}/{tasks_total}\n"
    return txt


def group_report_text(date: str, members: List[Member], prayed_map: Dict[int, Set[str]]) -> str:
    """One combined end-of-day report per group, best first."""
    rows = sorted(members, key=lambda m: len(prayed_map.get(m[0], set())), reverse=True)
    lines = [f"📋 <b>Daily Report</b> — {date}\n"]
    for uid, name, streak in rows:
        prayed = prayed_map.get(uid, set())
        streak_txt = f" 🔥{streak}" if streak > 0 else ""
        line = f"{progress_bar(len(prayed), len(PRAYER_KEYS))}  <b>{html.escape(safe_name(name))}</b>{streak_txt}"
        missed = pending_keys(prayed)
        if missed:
            line += f"\n      ❌ {', '.join(missed)}"
        lines.append(line)
    if rows and all(len(prayed_map.get(m[0], set())) == len(PRAYER_KEYS) for m in rows):
        lines.append("\n✨ <i>Everyone had a perfect day — may Allah accept your prayers!</i>")
    return "\n".join(lines)
