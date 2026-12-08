"""Tasks. A task is 'completed' when done_date == today, so no nightly reset is needed."""
from typing import List, Optional, Sequence, Tuple

from database import execute, fetch_all
from utils import now_local, today_str

TASK_TYPES = ("one_time", "daily", "weekly")


async def add_task(user_id: int, name: str, t_type: str, weekdays: Optional[Sequence[int]] = None) -> None:
    if t_type not in TASK_TYPES:
        raise ValueError(f"unknown task type {t_type!r}")
    w_str = ",".join(str(d) for d in sorted(set(weekdays or [])) if 0 <= d <= 6)
    await execute(
        "INSERT INTO tasks (user_id, task_name, task_type, weekdays, created_date) VALUES (?, ?, ?, ?, ?)",
        (user_id, name, t_type, w_str, today_str()),
    )


async def get_tasks(user_id: int, delete_mode: bool = False) -> List[Tuple[int, str, bool]]:
    """[(id, name, done_today)]: today's tasks, or all tasks in delete mode."""
    today = today_str()
    rows = await fetch_all(
        "SELECT id, task_name, task_type, weekdays, created_date, done_date FROM tasks "
        "WHERE user_id=? ORDER BY id",
        (user_id,),
    )
    weekday = now_local().weekday()
    result = []
    for tid, name, t_type, weekdays, created, done in rows:
        if not delete_mode:
            if t_type == "one_time" and created != today:
                continue
            if t_type == "weekly" and str(weekday) not in (weekdays or "").split(","):
                continue
        result.append((tid, name, done == today))
    return result


async def count_today_tasks(user_id: int) -> Tuple[int, int]:
    """(done, total) for today's tasks."""
    tasks = await get_tasks(user_id)
    return sum(1 for t in tasks if t[2]), len(tasks)


async def toggle_task(task_id: int, user_id: int) -> bool:
    """Toggle today's completion. Returns False if the task is not the user's."""
    today = today_str()
    changed = await execute(
        "UPDATE tasks SET done_date = CASE WHEN done_date = ? THEN NULL ELSE ? END "
        "WHERE id=? AND user_id=?",
        (today, today, task_id, user_id),
    )
    return changed == 1


async def delete_task(task_id: int, user_id: int) -> bool:
    return await execute("DELETE FROM tasks WHERE id=? AND user_id=?", (task_id, user_id)) == 1
