"""User and group-membership queries."""
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from database import execute, fetch_all, fetch_one, fetch_value

VALID_STYLES = ('Option A', 'Option B')


async def get_user(user_id: int) -> Optional[tuple]:
    """(display_name, naming_style, prayer_streak, total_prayers) or None."""
    return await fetch_one(
        "SELECT display_name, naming_style, prayer_streak, total_prayers FROM users WHERE user_id=?",
        (user_id,),
    )


async def is_registered(user_id: int) -> bool:
    return await fetch_value("SELECT 1 FROM users WHERE user_id=?", (user_id,)) is not None


async def get_style(user_id: int) -> str:
    return await fetch_value("SELECT naming_style FROM users WHERE user_id=?", (user_id,), 'Option A')


async def register_user(user_id: int, username: Optional[str], display_name: str) -> bool:
    """Create or rename a user. Returns True if the user is new."""
    existed = await is_registered(user_id)
    await execute(
        """INSERT INTO users (user_id, username, display_name) VALUES (?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET
             username=excluded.username, display_name=excluded.display_name""",
        (user_id, username, display_name),
    )
    return not existed


async def touch_user(user_id: int, username: Optional[str]) -> None:
    """User is reachable again (/start): refresh username, re-enable private alerts."""
    await execute(
        "UPDATE users SET username=?, prayer_enabled=1 WHERE user_id=?",
        (username, user_id),
    )


async def set_style(user_id: int, style: str) -> bool:
    if style not in VALID_STYLES:
        return False
    await execute("UPDATE users SET naming_style=? WHERE user_id=?", (style, user_id))
    return True


async def disable_user(user_id: int) -> None:
    """User blocked the bot: stop private messages until they /start again."""
    await execute("UPDATE users SET prayer_enabled=0 WHERE user_id=?", (user_id,))


async def private_only_users() -> List[Tuple[int, str]]:
    """Users with private alerts on and no active group (groups get their own messages)."""
    return await fetch_all(
        """SELECT u.user_id, u.display_name FROM users u
           WHERE u.prayer_enabled=1 AND NOT EXISTS (
               SELECT 1 FROM group_prefs g WHERE g.user_id=u.user_id AND g.enable_notifications=1)"""
    )


# ---------------- groups ---------------- #

async def active_group_members(group_id: Optional[int] = None) -> Dict[int, List[Tuple[int, str, int]]]:
    """{group_id: [(user_id, display_name, prayer_streak), ...]} for active links."""
    sql = """SELECT g.group_id, u.user_id, u.display_name, u.prayer_streak
             FROM group_prefs g JOIN users u ON u.user_id = g.user_id
             WHERE g.enable_notifications=1"""
    params: tuple = ()
    if group_id is not None:
        sql += " AND g.group_id=?"
        params = (group_id,)
    sql += " ORDER BY g.group_id, u.display_name COLLATE NOCASE"
    groups: Dict[int, list] = defaultdict(list)
    for gid, uid, name, streak in await fetch_all(sql, params):
        groups[gid].append((uid, name, streak or 0))
    return dict(groups)


async def is_linked(user_id: int, group_id: int, active_only: bool = False) -> bool:
    sql = "SELECT 1 FROM group_prefs WHERE user_id=? AND group_id=?"
    if active_only:
        sql += " AND enable_notifications=1"
    return await fetch_value(sql, (user_id, group_id)) is not None


async def link_group(user_id: int, group_id: int, title: str) -> None:
    await execute(
        """INSERT INTO group_prefs (user_id, group_id, group_title, enable_notifications)
           VALUES (?, ?, ?, 1)
           ON CONFLICT(user_id, group_id) DO UPDATE SET
             group_title=excluded.group_title, enable_notifications=1""",
        (user_id, group_id, title),
    )


async def unlink_group(user_id: int, group_id: int) -> None:
    await execute("DELETE FROM group_prefs WHERE user_id=? AND group_id=?", (user_id, group_id))


async def toggle_group_notifications(user_id: int, group_id: int) -> None:
    await execute(
        "UPDATE group_prefs SET enable_notifications = 1 - enable_notifications "
        "WHERE user_id=? AND group_id=?",
        (user_id, group_id),
    )


async def disable_group(group_id: int) -> None:
    """Bot was removed from the group: stop sending there (users can re-enable later)."""
    await execute("UPDATE group_prefs SET enable_notifications=0 WHERE group_id=?", (group_id,))


async def migrate_group_id(old_id: int, new_id: int) -> None:
    """Group became a supergroup and got a new chat id."""
    await execute("UPDATE OR IGNORE group_prefs SET group_id=? WHERE group_id=?", (new_id, old_id))
    await execute("DELETE FROM group_prefs WHERE group_id=?", (old_id,))
    await execute("UPDATE OR IGNORE group_state SET group_id=? WHERE group_id=?", (new_id, old_id))
    await execute("DELETE FROM group_state WHERE group_id=?", (old_id,))


async def get_group_state(group_id: int, column: str) -> Optional[int]:
    if column not in ("last_message_id", "reminder_message_id"):
        raise ValueError(column)
    return await fetch_value(f"SELECT {column} FROM group_state WHERE group_id=?", (group_id,))


async def set_group_state(group_id: int, column: str, message_id: Optional[int]) -> None:
    if column not in ("last_message_id", "reminder_message_id"):
        raise ValueError(column)
    await execute(
        f"INSERT INTO group_state (group_id, {column}) VALUES (?, ?) "
        f"ON CONFLICT(group_id) DO UPDATE SET {column}=excluded.{column}",
        (group_id, message_id),
    )
