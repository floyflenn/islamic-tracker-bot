import html

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from handlers.common import BTN_ADD, BTN_TASKS, NOT_REGISTERED_TXT, require_user
from services.task_service import TASK_TYPES, add_task, delete_task, get_tasks, toggle_task
from services.user_service import is_registered
from utils import make_inline_button

router = Router()

WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MAX_TASK_NAME = 40
SESSION_EXPIRED_TXT = "This form has expired. Please start again with ➕ Add Task."


class TaskWizard(StatesGroup):
    name = State()
    schedule_type = State()
    weekdays = State()
    confirm = State()


def _cancel_kb():
    kb = InlineKeyboardBuilder()
    kb.add(make_inline_button(text="Cancel", callback_data="wiz:cancel"))
    return kb.as_markup()


async def generate_task_ui(user_id: int, delete_mode: bool = False):
    tasks = await get_tasks(user_id, delete_mode)
    kb = InlineKeyboardBuilder()
    if not tasks:
        kb.add(make_inline_button(text="➕ Add Task", callback_data="task:add_new"))
        return "🎉 <b>No tasks scheduled for today.</b>", kb.as_markup()

    if delete_mode:
        txt = "🗑 <b>Delete Tasks Mode</b>\nTap a task to remove it permanently."
    else:
        txt = "📋 <b>Your Tasks</b>\n<i>Tap to mark complete:</i>"
    for tid, name, done in tasks:
        if delete_mode:
            kb.add(make_inline_button(text=f"🗑 Delete: {name}", callback_data=f"task:delete:{tid}"))
        else:
            kb.add(make_inline_button(text=f"{name} | {'✅' if done else '⏳'}", callback_data=f"task:toggle:{tid}"))
    kb.adjust(1)
    mode_btn = (make_inline_button(text="🔙 Exit Delete Mode", callback_data="task:mode:view") if delete_mode
                else make_inline_button(text="🗑 Delete Tasks", callback_data="task:mode:delete"))
    kb.row(mode_btn, make_inline_button(text="🔄 Refresh", callback_data="task:refresh"))
    return txt, kb.as_markup()


@router.message(F.text == BTN_TASKS)
@router.message(Command("tasks"))
async def cmd_tasks(message: types.Message):
    if message.chat.type != "private" or not await require_user(message):
        return
    txt, kb = await generate_task_ui(message.from_user.id)
    await message.answer(txt, reply_markup=kb, parse_mode="HTML")


@router.message(F.text == BTN_ADD)
@router.message(Command("add"))
async def cmd_add_task(message: types.Message, state: FSMContext):
    if message.chat.type != "private" or not await require_user(message):
        return
    await message.answer("📝 <b>Step 1:</b> Enter task name:", reply_markup=_cancel_kb(), parse_mode="HTML")
    await state.set_state(TaskWizard.name)


@router.message(TaskWizard.name, F.chat.type == "private")
async def task_name_input(message: types.Message, state: FSMContext):
    name = " ".join((message.text or "").split())
    if not name:
        await message.answer("Task name cannot be empty.")
        return
    if len(name) > MAX_TASK_NAME:
        await message.answer(f"Task name is too long (maximum {MAX_TASK_NAME} characters). Please enter a shorter name:")
        return
    await state.update_data(name=name)
    kb = InlineKeyboardBuilder()
    kb.add(make_inline_button(text="📅 Today only", callback_data="wiz:type:one_time"))
    kb.add(make_inline_button(text="🔁 Every day", callback_data="wiz:type:daily"))
    kb.add(make_inline_button(text="📆 Specific weekdays", callback_data="wiz:type:weekly"))
    kb.add(make_inline_button(text="Cancel", callback_data="wiz:cancel"))
    kb.adjust(1)
    await message.answer("⏰ <b>Step 2:</b> When should this task run?", reply_markup=kb.as_markup(), parse_mode="HTML")
    await state.set_state(TaskWizard.schedule_type)


def get_weekday_kb(selected_days):
    kb = InlineKeyboardBuilder()
    for idx, name in enumerate(WEEKDAY_NAMES):
        kb.add(make_inline_button(text=f"{'✅' if idx in selected_days else '⬜'} {name}", callback_data=f"wiz:day:{idx}"))
    kb.adjust(3)
    if selected_days:
        kb.row(make_inline_button(text="✅ Confirm", callback_data="wiz:confirm_days"))
    kb.row(make_inline_button(text="Cancel", callback_data="wiz:cancel"))
    return kb.as_markup()


async def _expire(callback: types.CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    try:
        await callback.message.edit_text(SESSION_EXPIRED_TXT)
    except Exception:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("wiz:"))
async def wizard_callbacks(callback: types.CallbackQuery, state: FSMContext):
    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else ""

    if action == "cancel":
        await state.clear()
        try:
            await callback.message.edit_text("Cancelled.")
        except Exception:
            pass
        await callback.answer()
        return

    # Any other step needs the in-memory wizard data (lost after a restart or double tap).
    data = await state.get_data()
    if "name" not in data:
        await _expire(callback, state)
        return

    if action == "type" and len(parts) > 2 and parts[2] in TASK_TYPES:
        t_type = parts[2]
        await state.update_data(type=t_type, days=[])
        if t_type == "weekly":
            await callback.message.edit_text("📆 Select days:", reply_markup=get_weekday_kb([]))
            await state.set_state(TaskWizard.weekdays)
        else:
            await show_confirmation(callback.message, state)
    elif action == "day" and len(parts) > 2 and parts[2].isdigit() and int(parts[2]) < 7:
        day_idx = int(parts[2])
        days = list(data.get("days", []))
        if day_idx in days:
            days.remove(day_idx)
        else:
            days.append(day_idx)
        days.sort()
        await state.update_data(days=days)
        try:
            await callback.message.edit_reply_markup(reply_markup=get_weekday_kb(days))
        except Exception:
            pass
    elif action == "confirm_days" and data.get("days"):
        await show_confirmation(callback.message, state)
    elif action == "save" and "type" in data:
        await state.clear()  # clear first so a double tap cannot create a duplicate
        if not await is_registered(callback.from_user.id):
            await callback.answer(NOT_REGISTERED_TXT, show_alert=True)
            return
        await add_task(callback.from_user.id, data["name"], data["type"], data.get("days"))
        await callback.message.edit_text(f"✅ Task <b>{html.escape(data['name'])}</b> created!", parse_mode="HTML")
    await callback.answer()


async def show_confirmation(message: types.Message, state: FSMContext) -> None:
    data = await state.get_data()
    t_type = data["type"]
    if t_type == "daily":
        desc = "Every day"
    elif t_type == "weekly":
        desc = ", ".join(WEEKDAY_NAMES[i] for i in data.get("days", []))
    else:
        desc = "Today only"
    txt = f"📋 <b>Confirm Task</b>\nName: {html.escape(data['name'])}\nSchedule: {desc}"
    kb = InlineKeyboardBuilder()
    kb.add(make_inline_button(text="Create", callback_data="wiz:save"))
    kb.add(make_inline_button(text="Cancel", callback_data="wiz:cancel"))
    await message.answer(txt, reply_markup=kb.as_markup(), parse_mode="HTML")
    await state.set_state(TaskWizard.confirm)


@router.callback_query(F.data.startswith("task:"))
async def task_action(callback: types.CallbackQuery, state: FSMContext):
    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else ""
    uid = callback.from_user.id

    if action == "add_new":
        if not await is_registered(uid):
            await callback.answer(NOT_REGISTERED_TXT, show_alert=True)
            return
        try:
            await callback.message.delete()
        except Exception:
            pass
        await callback.message.answer("📝 <b>Step 1:</b> Enter task name:", reply_markup=_cancel_kb(), parse_mode="HTML")
        await state.set_state(TaskWizard.name)
        await callback.answer()
        return

    notice = None
    if action in ("toggle", "delete"):
        if len(parts) < 3 or not parts[2].isdigit():
            await callback.answer("Not allowed.", show_alert=True)
            return
        tid = int(parts[2])
        ok = await toggle_task(tid, uid) if action == "toggle" else await delete_task(tid, uid)
        if not ok:
            await callback.answer("Not allowed.", show_alert=True)
            return
        if action == "delete":
            notice = "Task deleted."

    is_delete = action == "mode" and len(parts) > 2 and parts[2] == "delete"
    txt, kb = await generate_task_ui(uid, delete_mode=is_delete)
    try:
        await callback.message.edit_text(txt, reply_markup=kb, parse_mode="HTML")
    except Exception:
        pass
    await callback.answer(notice)  # answered exactly once
