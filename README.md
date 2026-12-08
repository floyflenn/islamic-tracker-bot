# Islamic Tracker Bot

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)
![aiogram 3](https://img.shields.io/badge/aiogram-3.x-2CA5E0.svg)

A Telegram bot for tracking the five daily prayers, alone or together with a group,
plus a simple daily task list. Built with [aiogram 3](https://docs.aiogram.dev/) and SQLite.

## Features

- **Prayer dashboard**: today's prayer times, the current/next prayer, one tap to mark a prayer as prayed
- **Alerts** at the start of each prayer, privately or in connected groups
- **Group mode**: one alert per prayer with a live "who has prayed" list, a 23:00 reminder
  for anyone with unmarked prayers, and a combined end-of-day report
- **Streaks and stats**: consecutive perfect days, lifetime count per prayer, 7-day missed history
- **Tasks**: one-time, daily or specific-weekday tasks
- Two naming styles: `Bomdod, Peshin, …` or `Fajr, Zuhr, …`

Prayer times are fetched once a day from [namozvaqti.uz](https://namozvaqti.uz) (Uzbekistan)
and cached; if the site is unavailable, the last saved day is used.

## Quick start

Requires Python 3.10+.

```bash
git clone https://github.com/floyflenn/islamic-tracker-bot.git
cd islamic-tracker-bot
pip install -r requirements.txt
cp .env.example .env      # then put your BOT_TOKEN from @BotFather into .env
python main.py
```

On the first run the bot creates `praying.db` (SQLite) next to `main.py` with the full schema.
No manual database setup is needed.

To receive group messages (for cleaning up commands), disable privacy mode for the bot in
@BotFather (`/setprivacy` → Disable) and add the bot to the group.

## Configuration

All settings are environment variables (or entries in `.env`):

| Variable | Default | Description |
|---|---|---|
| `BOT_TOKEN` | *(required)* | Token from @BotFather |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `BOT_TIMEZONE` | `Asia/Tashkent` | Timezone for prayer times and daily jobs |
| `PRAYER_URL` | `https://namozvaqti.uz/uz` | Page with the prayer times |
| `DB_PATH` | `praying.db` next to `main.py` | SQLite database file |

## Commands

Set these in @BotFather with `/setcommands`:

```text
start - Register or open the main menu
prayers - Today's prayers: mark what you prayed
missed - Missed prayers in the last 7 days
summary - Your stats: streak, lifetime prayers, today
tasks - Today's task list
add - Add a new task
groups - Manage connected groups
settings - Prayer naming style (Bomdod or Fajr)
groupleaderboard - Group leaderboard (use in a group)
```

## Schedule

| Time | Job |
|---|---|
| every minute | Send the alert for a prayer that just started (caught up for 10 min after a restart, never sent twice) |
| 23:00 | Reminder for unmarked prayers |
| 23:59 | Daily report (one per group, personal for others) |
| 00:05 | Reset broken streaks, remove old data (logs older than 30 days) |

## Project structure

```text
main.py            entry point, logging, startup/shutdown
config.py          settings from environment
schema.py          SQLite schema (created on first run)
database.py        shared connection and query helpers
scheduler.py       background jobs
handlers/          Telegram handlers (menu, prayers, tasks, groups)
services/          business logic, texts, safe message sending
utils.py           small helpers
```

## Notes

- Built to run on small shared hosting: a single SQLite connection, no heavy background work,
  short logs to stdout.
- Never commit your `.env` file or the database (both are in `.gitignore`).

## License

[MIT](LICENSE) © 2026 floyflenn
