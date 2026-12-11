"""Async SQLite persistence for user leech preferences, dump relay config, and task history."""

import aiosqlite
from leech.config import DATABASE_PATH, DUMP_CHANNEL_ID


async def init_db():
    """Initialize leech database tables with WAL mode for safe concurrent access."""
    async with aiosqlite.connect(DATABASE_PATH, timeout=15.0) as db:
        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("PRAGMA synchronous=NORMAL")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_settings (
                user_id INTEGER PRIMARY KEY,
                custom_thumb TEXT,
                custom_caption TEXT,
                auto_extract_zip INTEGER DEFAULT 1,
                auto_delete_link INTEGER DEFAULT 1
            )
        """)
        try:
            await db.execute("ALTER TABLE user_settings ADD COLUMN auto_delete_link INTEGER DEFAULT 1")
        except Exception:
            pass

        await db.execute("""
            CREATE TABLE IF NOT EXISTS bot_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS task_history (
                task_id TEXT PRIMARY KEY,
                user_id INTEGER,
                url TEXT,
                status TEXT,
                file_name TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                completed_at TIMESTAMP
            )
        """)
        await db.commit()


async def get_user_settings(user_id: int) -> dict:
    """Retrieve leech settings for a user."""
    async with aiosqlite.connect(DATABASE_PATH, timeout=15.0) as db:
        async with db.execute(
            "SELECT custom_thumb, custom_caption, auto_extract_zip, auto_delete_link FROM user_settings WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return {
                    "custom_thumb": row[0],
                    "custom_caption": row[1],
                    "auto_extract_zip": bool(row[2]),
                    "auto_delete_link": bool(row[3]) if len(row) > 3 and row[3] is not None else True,
                }
            return {
                "custom_thumb": None,
                "custom_caption": None,
                "auto_extract_zip": True,
                "auto_delete_link": True,
            }


async def set_user_auto_delete_link(user_id: int, enabled: bool):
    """Update or toggle user auto-delete link setting."""
    async with aiosqlite.connect(DATABASE_PATH, timeout=15.0) as db:
        await db.execute("""
            INSERT INTO user_settings (user_id, auto_delete_link)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET auto_delete_link = excluded.auto_delete_link
        """, (user_id, 1 if enabled else 0))
        await db.commit()


async def set_user_thumb(user_id: int, thumb_path: str):
    """Update or insert user custom thumbnail path."""
    async with aiosqlite.connect(DATABASE_PATH, timeout=15.0) as db:
        await db.execute("""
            INSERT INTO user_settings (user_id, custom_thumb)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET custom_thumb = excluded.custom_thumb
        """, (user_id, thumb_path))
        await db.commit()


async def clear_user_thumb(user_id: int):
    """Clear custom thumbnail for user."""
    async with aiosqlite.connect(DATABASE_PATH, timeout=15.0) as db:
        await db.execute(
            "UPDATE user_settings SET custom_thumb = NULL WHERE user_id = ?",
            (user_id,),
        )
        await db.commit()


async def set_user_caption(user_id: int, caption_template: str):
    """Set custom caption template for user."""
    async with aiosqlite.connect(DATABASE_PATH, timeout=15.0) as db:
        await db.execute("""
            INSERT INTO user_settings (user_id, custom_caption)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET custom_caption = excluded.custom_caption
        """, (user_id, caption_template))
        await db.commit()


async def record_task_history(task_id: str, user_id: int, url: str, status: str, file_name: str = ""):
    """Persist completed/failed task metadata for auditability."""
    try:
        async with aiosqlite.connect(DATABASE_PATH, timeout=15.0) as db:
            await db.execute("""
                INSERT INTO task_history (task_id, user_id, url, status, file_name, completed_at)
                VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(task_id) DO UPDATE SET
                    status = excluded.status,
                    file_name = COALESCE(NULLIF(excluded.file_name, ''), task_history.file_name),
                    completed_at = CURRENT_TIMESTAMP
            """, (task_id, user_id, url, status, file_name))
            await db.commit()
    except Exception:
        pass


async def get_dump_channel() -> int | str | None:
    """Retrieve dump channel ID from database, falling back to DUMP_CHANNEL_ID config."""
    try:
        async with aiosqlite.connect(DATABASE_PATH, timeout=15.0) as db:
            async with db.execute("SELECT value FROM bot_settings WHERE key = 'dump_channel_id'") as cursor:
                row = await cursor.fetchone()
                if row:
                    val = str(row[0]).strip() if row[0] is not None else ""
                    if val.lower() in ("", "0", "none", "disabled", "false"):
                        return None
                    try:
                        return int(val)
                    except ValueError:
                        return val
    except Exception:
        pass
    return DUMP_CHANNEL_ID


async def set_dump_channel(channel_id: int | str | None):
    """Update or clear the dump channel ID in the database."""
    async with aiosqlite.connect(DATABASE_PATH, timeout=15.0) as db:
        if channel_id is None:
            await db.execute("""
                INSERT INTO bot_settings (key, value)
                VALUES ('dump_channel_id', 'disabled')
                ON CONFLICT(key) DO UPDATE SET value = 'disabled'
            """)
        else:
            await db.execute("""
                INSERT INTO bot_settings (key, value)
                VALUES ('dump_channel_id', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """, (str(channel_id).strip(),))
        await db.commit()
