"""Prayer times, prayer status changes, counters and streaks."""
import json
import logging
import re
import time
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Set

import aiohttp

from config import DATE_FMT, DAY_END, PRAYER_END_KEY, PRAYER_KEYS, PRAYER_URL
from database import PRAYER_FIELD_MAP, execute, fetch_all, fetch_one, get_meta, set_meta, transaction
from utils import get_previous_dates, now_local, today_str

logger = logging.getLogger(__name__)

TIME_KEYS = ["Bomdod", "Quyosh", "Peshin", "Asr", "Shom", "Xufton"]
FETCH_RETRY_SECONDS = 15 * 60
EDITABLE_DAYS = 7  # how far back a user may change prayer status

# Only today's times are cached: (date, times, is_fresh_from_site_or_db_for_today).
_cache: Optional[tuple] = None
_last_fetch_failure = 0.0
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


# ---------------- prayer times ---------------- #

def parse_times_html(html_content: str) -> Dict[str, str]:
    """Extract and validate the `const times = [...]` array from namozvaqti.uz."""
    match = re.search(r"const times\s*=\s*\[(.*?)\]", html_content, re.DOTALL)
    if not match:
        raise ValueError("times array not found in page")
    raw = [t.strip().strip("'").strip('"') for t in match.group(1).split(",")]
    if len(raw) < len(TIME_KEYS):
        raise ValueError(f"expected {len(TIME_KEYS)} times, got {len(raw)}")
    values = []
    for t in raw[:len(TIME_KEYS)]:
        m = _TIME_RE.match(t)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise ValueError(f"bad time value {t!r}")
        values.append(f"{int(m.group(1)):02d}:{m.group(2)}")
    if values != sorted(values) or len(set(values)) != len(values):
        raise ValueError(f"times are not in ascending order: {values}")
    return dict(zip(TIME_KEYS, values))


async def _fetch_from_site() -> Dict[str, str]:
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(headers={"User-Agent": _USER_AGENT}, timeout=timeout) as session:
        async with session.get(PRAYER_URL) as response:
            if response.status != 200:
                raise ValueError(f"HTTP status {response.status}")
            return parse_times_html(await response.text())


async def get_prayer_times() -> Optional[Dict[str, str]]:
    """Today's times. Order: memory -> DB -> site -> latest saved day (fallback).

    Never raises. Returns None only if nothing was ever saved and the site is down.
    Site retries are throttled so an outage does not cause a request every minute.
    """
    global _cache, _last_fetch_failure
    today = today_str()
    if _cache and _cache[0] == today and _cache[2]:
        return _cache[1]

    row = await fetch_one("SELECT times_json FROM prayer_times WHERE date=?", (today,))
    if row:
        times = json.loads(row[0])
        _cache = (today, times, True)
        return times

    if time.monotonic() - _last_fetch_failure >= FETCH_RETRY_SECONDS or _last_fetch_failure == 0.0:
        try:
            times = await _fetch_from_site()
        except Exception:
            _last_fetch_failure = time.monotonic()
            logger.warning("Could not fetch prayer times; using last saved day", exc_info=True)
        else:
            await execute(
                "INSERT OR REPLACE INTO prayer_times (date, times_json) VALUES (?, ?)",
                (today, json.dumps(times)),
            )
            _cache = (today, times, True)
            logger.info("Prayer times for %s saved", today)
            return times

    row = await fetch_one("SELECT times_json FROM prayer_times ORDER BY date DESC LIMIT 1")
    if not row:
        return None
    times = json.loads(row[0])
    _cache = (today, times, False)  # not final: the site is retried after the throttle
    return times


def prayer_end(prayer_key: str, times: Dict[str, str]) -> str:
    end_key = PRAYER_END_KEY.get(prayer_key)
    return times[end_key] if end_key else DAY_END


def has_started(prayer_key: str, times: Optional[Dict[str, str]], date: str, now_hm: str) -> bool:
    """A prayer on a past date has always started; today it starts at its time."""
    if date < today_str():
        return True
    if date > today_str() or not times:
        return False
    return times.get(prayer_key, DAY_END) <= now_hm


def get_time_logic(times: Dict[str, str], now_hm: Optional[str] = None):
    """(active_prayer, active_end, next_prayer, next_start) for the current minute."""
    now_hm = now_hm or now_local().strftime("%H:%M")
    for key in PRAYER_KEYS:
        if times[key] <= now_hm < prayer_end(key, times):
            return key, prayer_end(key, times), None, None
    for key in PRAYER_KEYS:
        if now_hm < times[key]:
            return None, None, key, times[key]
    return None, None, None, None


def current_prayer_start(times: Dict[str, str], now_hm: str) -> Optional[str]:
    """Latest prayer whose start time has passed today (used for alerts)."""
    started = [k for k in PRAYER_KEYS if times[k] <= now_hm]
    return started[-1] if started else None


def is_editable_date(date: str) -> bool:
    return date in get_previous_dates(EDITABLE_DAYS)


# ---------------- status ---------------- #

async def get_prayed_set(user_id: int, date: str) -> Set[str]:
    rows = await fetch_all(
        "SELECT prayer_name FROM prayer_logs WHERE user_id=? AND date=? AND status='prayed'",
        (user_id, date),
    )
    return {r[0] for r in rows}


async def get_prayed_map(date: str, user_ids: Optional[Iterable[int]] = None) -> Dict[int, Set[str]]:
    """{user_id: {prayed keys}} for one date, in one query."""
    rows = await fetch_all(
        "SELECT user_id, prayer_name FROM prayer_logs WHERE date=? AND status='prayed'", (date,)
    )
    wanted = set(user_ids) if user_ids is not None else None
    result: Dict[int, Set[str]] = {}
    for uid, name in rows:
        if wanted is None or uid in wanted:
            result.setdefault(uid, set()).add(name)
    return result


def pending_keys(prayed: Set[str]) -> List[str]:
    """Prayers not marked as prayed (a missing row counts as not prayed)."""
    return [k for k in PRAYER_KEYS if k not in prayed]


async def _apply_status(conn, user_id: int, date: str, prayer: str, prayed: bool) -> bool:
    """Change one status inside an open transaction. Returns False if nothing changed."""
    if prayed:
        cur = await conn.execute(
            """INSERT INTO prayer_logs (user_id, date, prayer_name, status) VALUES (?, ?, ?, 'prayed')
               ON CONFLICT(user_id, date, prayer_name) DO UPDATE SET status='prayed'
               WHERE status != 'prayed'""",
            (user_id, date, prayer),
        )
    else:
        cur = await conn.execute(
            "UPDATE prayer_logs SET status='pending' "
            "WHERE user_id=? AND date=? AND prayer_name=? AND status='prayed'",
            (user_id, date, prayer),
        )
    changed = cur.rowcount == 1
    await cur.close()
    if not changed:
        return False

    col = PRAYER_FIELD_MAP[prayer]
    if prayed:
        await conn.execute(
            f"UPDATE users SET {col} = {col} + 1, total_prayers = total_prayers + 1 WHERE user_id=?",
            (user_id,),
        )
    else:
        await conn.execute(
            f"UPDATE users SET {col} = MAX(0, {col} - 1), total_prayers = MAX(0, total_prayers - 1) "
            "WHERE user_id=?",
            (user_id,),
        )

    async with conn.execute(
        "SELECT COUNT(*) FROM prayer_logs WHERE user_id=? AND date=? AND status='prayed'",
        (user_id, date),
    ) as c:
        count = (await c.fetchone())[0]
    # Streak: +1 when a day becomes complete, -1 when it stops being complete (unchanged logic).
    if prayed and count == len(PRAYER_KEYS):
        await conn.execute("UPDATE users SET prayer_streak = prayer_streak + 1 WHERE user_id=?", (user_id,))
    elif not prayed and count == len(PRAYER_KEYS) - 1:
        await conn.execute(
            "UPDATE users SET prayer_streak = MAX(0, prayer_streak - 1) WHERE user_id=?", (user_id,)
        )
    return True


async def set_prayer_status(user_id: int, date: str, prayer: str, prayed: bool) -> bool:
    if prayer not in PRAYER_FIELD_MAP:
        raise ValueError(f"unknown prayer {prayer!r}")
    async with transaction() as conn:
        return await _apply_status(conn, user_id, date, prayer, prayed)


async def toggle_prayer(user_id: int, date: str, prayer: str) -> bool:
    """Flip prayed <-> not prayed atomically. Returns the new 'prayed' value."""
    if prayer not in PRAYER_FIELD_MAP:
        raise ValueError(f"unknown prayer {prayer!r}")
    async with transaction() as conn:
        async with conn.execute(
            "SELECT status FROM prayer_logs WHERE user_id=? AND date=? AND prayer_name=?",
            (user_id, date, prayer),
        ) as cur:
            row = await cur.fetchone()
        new_prayed = not (row and row[0] == "prayed")
        await _apply_status(conn, user_id, date, prayer, new_prayed)
        return new_prayed


async def mark_all_started(user_id: int, date: str, times: Optional[Dict[str, str]]) -> int:
    """Mark every started, not-yet-prayed prayer of a date as prayed. Returns how many."""
    now_hm = now_local().strftime("%H:%M")
    count = 0
    async with transaction() as conn:
        for key in PRAYER_KEYS:
            if has_started(key, times, date, now_hm):
                if await _apply_status(conn, user_id, date, key, True):
                    count += 1
    return count


async def get_user_summary_stats(user_id: int):
    """(fajr, dhuhr, asr_prayer, maghrib, isha, total_prayers, prayer_streak)."""
    row = await fetch_one(
        "SELECT fajr, dhuhr, asr_prayer, maghrib, isha, total_prayers, prayer_streak "
        "FROM users WHERE user_id=?",
        (user_id,),
    )
    return row or (0, 0, 0, 0, 0, 0, 0)


async def get_missed_since(user_id: int, dates: List[str], times: Optional[Dict[str, str]]) -> Dict[str, List[str]]:
    """{date: [missed keys]} for the given dates; today's not-yet-started prayers are skipped."""
    rows = await fetch_all(
        "SELECT date, prayer_name FROM prayer_logs WHERE user_id=? AND status='prayed' AND date >= ?",
        (user_id, min(dates)),
    )
    prayed: Dict[str, Set[str]] = {}
    for d, p in rows:
        prayed.setdefault(d, set()).add(p)
    now_hm = now_local().strftime("%H:%M")
    result = {}
    for d in dates:
        missed = [k for k in pending_keys(prayed.get(d, set())) if has_started(k, times, d, now_hm)]
        if missed:
            result[d] = missed
    return result


# ---------------- daily rollover ---------------- #

async def reset_broken_streaks(max_days: int = 7) -> int:
    """Reset streaks of users who did not complete a day, for each day not yet checked.

    Only days after meta 'streak_checked_through' are checked (set to the migration
    day), so existing streak values are never reduced because of older history.
    Idempotent and catches up after downtime (at most max_days).
    """
    yesterday = (now_local() - timedelta(days=1)).strftime(DATE_FMT)
    checked = await get_meta("streak_checked_through") or yesterday
    if checked >= yesterday:
        return 0
    start = datetime.strptime(checked, DATE_FMT) + timedelta(days=1)
    end = datetime.strptime(yesterday, DATE_FMT)
    if (end - start).days >= max_days:
        start = end - timedelta(days=max_days - 1)
    total = 0
    day = start
    while day <= end:
        d = day.strftime(DATE_FMT)
        async with transaction() as conn:
            cur = await conn.execute(
                """UPDATE users SET prayer_streak = 0
                   WHERE prayer_streak > 0 AND user_id NOT IN (
                       SELECT user_id FROM prayer_logs WHERE date=? AND status='prayed'
                       GROUP BY user_id HAVING COUNT(*) = ?)""",
                (d, len(PRAYER_KEYS)),
            )
            total += max(cur.rowcount, 0)
            await cur.close()
        day += timedelta(days=1)
    await set_meta("streak_checked_through", yesterday)
    return total
