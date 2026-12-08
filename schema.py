"""Database schema. Created automatically on the first run (see database.open_db)."""

SCHEMA_VERSION = 2

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    user_id        INTEGER PRIMARY KEY,
    username       TEXT,
    display_name   TEXT    NOT NULL,
    prayer_enabled INTEGER NOT NULL DEFAULT 1 CHECK (prayer_enabled IN (0, 1)),
    naming_style   TEXT    NOT NULL DEFAULT 'Option A'
                           CHECK (naming_style IN ('Option A', 'Option B')),
    prayer_streak  INTEGER NOT NULL DEFAULT 0 CHECK (prayer_streak >= 0),
    fajr           INTEGER NOT NULL DEFAULT 0 CHECK (fajr >= 0),
    dhuhr          INTEGER NOT NULL DEFAULT 0 CHECK (dhuhr >= 0),
    asr_prayer     INTEGER NOT NULL DEFAULT 0 CHECK (asr_prayer >= 0),
    maghrib        INTEGER NOT NULL DEFAULT 0 CHECK (maghrib >= 0),
    isha           INTEGER NOT NULL DEFAULT 0 CHECK (isha >= 0),
    total_prayers  INTEGER NOT NULL DEFAULT 0 CHECK (total_prayers >= 0)
);

CREATE TABLE IF NOT EXISTS group_prefs (
    user_id              INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    group_id             INTEGER NOT NULL,
    group_title          TEXT,
    enable_notifications INTEGER NOT NULL DEFAULT 1 CHECK (enable_notifications IN (0, 1)),
    PRIMARY KEY (user_id, group_id)
);
CREATE INDEX IF NOT EXISTS idx_group_prefs_group ON group_prefs(group_id);

CREATE TABLE IF NOT EXISTS group_state (
    group_id            INTEGER PRIMARY KEY,
    last_message_id     INTEGER,
    reminder_message_id INTEGER
);

CREATE TABLE IF NOT EXISTS prayer_times (
    date       TEXT PRIMARY KEY,
    times_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prayer_logs (
    user_id     INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    date        TEXT    NOT NULL,
    prayer_name TEXT    NOT NULL
                CHECK (prayer_name IN ('Bomdod', 'Peshin', 'Asr', 'Shom', 'Xufton')),
    status      TEXT    NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'prayed')),
    PRIMARY KEY (user_id, date, prayer_name)
);
CREATE INDEX IF NOT EXISTS idx_prayer_logs_date ON prayer_logs(date);

CREATE TABLE IF NOT EXISTS tasks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    task_name    TEXT    NOT NULL,
    task_type    TEXT    NOT NULL CHECK (task_type IN ('one_time', 'daily', 'weekly')),
    weekdays     TEXT    NOT NULL DEFAULT '',
    created_date TEXT    NOT NULL,
    done_date    TEXT    -- task counts as completed when done_date == today
);
CREATE INDEX IF NOT EXISTS idx_tasks_user ON tasks(user_id);
"""
