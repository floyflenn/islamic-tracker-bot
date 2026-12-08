from datetime import datetime, timedelta
from typing import List, Optional

from aiogram.types import InlineKeyboardButton, KeyboardButton

from config import DATE_FMT, PRAYER_KEYS, STYLE_A, STYLE_B, TZ

DEFAULT_NAME = "User"


def now_local() -> datetime:
    return datetime.now(TZ)


def today_str() -> str:
    return now_local().strftime(DATE_FMT)


def safe_name(name: Optional[str]) -> str:
    """Display name with a fallback, so a bad value can never crash a send loop."""
    return name if name and name.strip() else DEFAULT_NAME


def get_prayer_name_display(key: str, style: str = 'Option A') -> str:
    """Display name of a prayer key ('Bomdod', ...) in the user's naming style."""
    try:
        idx = PRAYER_KEYS.index(key)
    except ValueError:
        return key
    return STYLE_B[idx] if style == 'Option B' else STYLE_A[idx]


def get_previous_dates(days: int = 7) -> List[str]:
    """Dates (YYYY-MM-DD) for the last N days including today, newest first."""
    today = now_local()
    return [(today - timedelta(days=i)).strftime(DATE_FMT) for i in range(days)]


def format_date_short(date_str: str) -> str:
    """2025-01-30 -> 30.01"""
    return datetime.strptime(date_str, DATE_FMT).strftime('%d.%m')


def is_valid_date(date_str: str) -> bool:
    try:
        datetime.strptime(date_str, DATE_FMT)
        return True
    except (TypeError, ValueError):
        return False


def progress_bar(done: int, total: int) -> str:
    filled = max(0, min(done, total))
    return f"[{'█' * filled}{'░' * (total - filled)}] {done}/{total}"


def make_inline_button(text: str, *, callback_data: Optional[str] = None,
                       url: Optional[str] = None) -> InlineKeyboardButton:
    kwargs = {"text": text}
    if callback_data is not None:
        kwargs["callback_data"] = callback_data
    if url is not None:
        kwargs["url"] = url
    return InlineKeyboardButton(**kwargs)


def make_reply_button(text: str, *, request_contact: Optional[bool] = None,
                      request_location: Optional[bool] = None) -> KeyboardButton:
    kwargs = {"text": text}
    if request_contact is not None:
        kwargs["request_contact"] = request_contact
    if request_location is not None:
        kwargs["request_location"] = request_location
    return KeyboardButton(**kwargs)
