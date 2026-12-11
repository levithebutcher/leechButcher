# db.py
"""
Lightweight SQLite database manager for FileScrapper bot.
Handles persistent channel links, auto-feed settings, and seen posts tracking.
Uses Python's standard sqlite3 library (zero external dependencies).
"""

import json
import os
import sqlite3
import logging
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

_BASE_DIR = Path(__file__).resolve().parent
_raw_db = os.getenv("DATABASE_PATH", "mixer.db").strip() or "mixer.db"
_db_candidate = Path(_raw_db)
DB_PATH = _db_candidate if _db_candidate.is_absolute() else (_BASE_DIR / _db_candidate)

VALID_CHANNEL_DELIVERY_MODES = ("card", "leech", "both")


@contextmanager
def get_connection():
    """Yield a managed SQLite connection that commits and always closes."""
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """Initialize database tables with indexes."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")

        # 1. Connected Channels / Groups table
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS channels (
                channel_id INTEGER PRIMARY KEY,
                title TEXT,
                username TEXT,
                category_url TEXT,
                delivery_mode TEXT DEFAULT 'card',
                is_active INTEGER DEFAULT 1,
                added_by INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cursor.execute("PRAGMA table_info(channels)")
        ch_cols = [r[1] for r in cursor.fetchall()]
        if "delivery_mode" not in ch_cols:
            cursor.execute("ALTER TABLE channels ADD COLUMN delivery_mode TEXT DEFAULT 'card'")

        # 2. Seen Posts (to prevent duplicate auto-posting to channels)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS seen_posts (
                post_url TEXT PRIMARY KEY,
                title TEXT,
                first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        # 3. Key-Value Bot Settings
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
            """
        )

        # 4. Short URL Reference Cache (to keep Telegram callback_data well under 64-byte limit)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS url_cache (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        # 5. User Host Preferences (e.g. streamtape, vidara, all - Default: streamtape)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS user_preferences (
                user_id INTEGER PRIMARY KEY,
                preferred_host TEXT DEFAULT 'streamtape',
                livecam_link_mode TEXT DEFAULT 'streaming',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        # Ensure livecam_link_mode column exists in user_preferences for existing databases
        cursor.execute("PRAGMA table_info(user_preferences)")
        cols = [r[1] for r in cursor.fetchall()]
        if "livecam_link_mode" not in cols:
            cursor.execute("ALTER TABLE user_preferences ADD COLUMN livecam_link_mode TEXT DEFAULT 'streaming'")

        # Auto-migrate any existing rows with legacy default 'vidara' to 'streamtape'
        cursor.execute("UPDATE user_preferences SET preferred_host = 'streamtape' WHERE preferred_host = 'vidara'")

        # 6. Post Payload Cache (stores scraped metadata & mirror links keyed by short_id for button leeching)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS post_cache (
                short_id INTEGER PRIMARY KEY,
                post_url TEXT UNIQUE,
                payload_json TEXT,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        conn.commit()
        logger.info("✅ Database initialized successfully at %s", DB_PATH)


# --- Channel Management ---

def add_or_update_channel(
    channel_id: int,
    title: str,
    username: str = None,
    category_url: str = None,
    added_by: int = None,
    delivery_mode: str = None,
) -> bool:
    """Link a channel with a target category URL and delivery mode ('card', 'leech', or 'both')."""
    clean_mode = (delivery_mode or "card").lower().strip()
    if clean_mode not in VALID_CHANNEL_DELIVERY_MODES:
        clean_mode = "card"
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO channels (channel_id, title, username, category_url, delivery_mode, is_active, added_by, created_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(channel_id) DO UPDATE SET
                    title = excluded.title,
                    username = COALESCE(excluded.username, channels.username),
                    category_url = COALESCE(excluded.category_url, channels.category_url),
                    delivery_mode = CASE
                        WHEN ? IS NOT NULL THEN excluded.delivery_mode
                        ELSE COALESCE(channels.delivery_mode, 'card')
                    END,
                    is_active = 1
                """,
                (channel_id, title, username, category_url, clean_mode, added_by, delivery_mode),
            )
            conn.commit()
            return True
    except Exception as e:
        logger.error(f"Error adding channel {channel_id}: {e}")
        return False


def set_channel_delivery_mode(channel_id: int, delivery_mode: str) -> bool:
    """Update auto-feed delivery mode ('card', 'leech', or 'both') for a linked channel."""
    clean_mode = (delivery_mode or "").lower().strip()
    if clean_mode not in VALID_CHANNEL_DELIVERY_MODES:
        return False
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE channels SET delivery_mode = ? WHERE channel_id = ?",
                (clean_mode, channel_id),
            )
            conn.commit()
            return cursor.rowcount > 0
    except Exception as e:
        logger.error(f"Error setting delivery_mode for channel {channel_id}: {e}")
        return False


def get_channel_delivery_mode(channel_id: int) -> str:
    """Return configured delivery mode ('card', 'leech', or 'both') for channel_id."""
    ch = get_channel(channel_id)
    if not ch:
        return "card"
    mode = (ch.get("delivery_mode") or "card").lower().strip()
    return mode if mode in VALID_CHANNEL_DELIVERY_MODES else "card"


def get_channel(channel_id: int):
    """Fetch single channel configuration."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM channels WHERE channel_id = ?", (channel_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_all_active_channels() -> list[dict]:
    """Retrieve all active channels configured for auto-feed."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM channels WHERE is_active = 1")
        return [dict(row) for row in cursor.fetchall()]


def remove_channel(channel_id: int) -> bool:
    """Unlink and delete a channel from auto-feed."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM channels WHERE channel_id = ?", (channel_id,))
            conn.commit()
            return cursor.rowcount > 0
    except Exception as e:
        logger.error(f"Error removing channel {channel_id}: {e}")
        return False


# --- Seen Posts Tracker ---

def is_post_seen(post_url: str) -> bool:
    """Check if a post has already been posted to channels."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM seen_posts WHERE post_url = ?", (post_url,))
        return cursor.fetchone() is not None


def mark_post_seen(post_url: str, title: str = ""):
    """Record a post as posted to avoid duplicates."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT OR IGNORE INTO seen_posts (post_url, title, first_seen) VALUES (?, ?, CURRENT_TIMESTAMP)",
                (post_url, title),
            )
            conn.commit()
    except Exception as e:
        logger.error(f"Error marking post as seen: {e}")


# --- Bot Settings (Key-Value) ---

def get_setting(key: str, default: str = None) -> str:
    """Fetch setting value."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = cursor.fetchone()
        return row["value"] if row else default


def set_setting(key: str, value: str):
    """Persist setting value."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        conn.commit()


# --- URL Short Reference Cache ---

def get_or_create_short_id(url: str) -> int:
    """
    Get or create integer ID for a URL so it fits easily within Telegram's 64-byte callback_data.
    """
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM url_cache WHERE url = ?", (url,))
            row = cursor.fetchone()
            if row:
                return row["id"]
            cursor.execute("INSERT OR IGNORE INTO url_cache (url) VALUES (?)", (url,))
            conn.commit()
            if cursor.lastrowid:
                return cursor.lastrowid
            # In case of race condition
            cursor.execute("SELECT id FROM url_cache WHERE url = ?", (url,))
            row = cursor.fetchone()
            return row["id"] if row else 0
    except Exception as e:
        logger.error(f"Error getting short_id for url {url}: {e}")
        return 0


def get_url_from_short_id(short_id: int) -> str | None:
    """Retrieve full URL from short reference ID."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT url FROM url_cache WHERE id = ?", (short_id,))
            row = cursor.fetchone()
            return row["url"] if row else None
    except Exception as e:
        logger.error(f"Error resolving short_id {short_id}: {e}")
        return None


# --- Post Payload Cache (Scraper -> Leech Bridge) ---

def save_post_cache(details: dict) -> int:
    """Persist scraped post metadata & mirror links keyed by short_id for instant button leeching."""
    if not isinstance(details, dict):
        return 0
    post_url = (details.get("post_url") or details.get("video_url") or details.get("url") or "").strip()
    streaming_links = [
        u for u in (details.get("streaming_links") or [])
        if isinstance(u, str) and u.strip()
    ]
    if not post_url and details.get("streaming_link"):
        post_url = str(details["streaming_link"]).strip()
    if not post_url and streaming_links:
        post_url = streaming_links[0]
    if not post_url:
        return 0

    short_id = get_or_create_short_id(post_url)
    if not short_id:
        return 0

    compact = {
        "short_id": short_id,
        "post_url": post_url,
        "title": details.get("title") or details.get("model_name") or "Media Video",
        "site": details.get("site") or "",
        "platform_name": details.get("platform_name") or details.get("platform") or "",
        "duration": details.get("duration") or "",
        "quality": details.get("quality") or "",
        "streaming_links": streaming_links,
        "streaming_link": details.get("streaming_link") or "",
        "attached_photos": list(details.get("attached_photos") or []),
        "thumbnail": details.get("thumbnail") or "",
        "collection_url": details.get("collection_url") or "",
    }
    try:
        payload_str = json.dumps(compact, ensure_ascii=False)
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO post_cache (short_id, post_url, payload_json, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(short_id) DO UPDATE SET
                    post_url = excluded.post_url,
                    payload_json = excluded.payload_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (short_id, post_url, payload_str),
            )
            conn.commit()
    except Exception as e:
        logger.debug(f"Error saving post_cache for {post_url}: {e}")
    return short_id


def get_post_cache(short_id: int) -> dict | None:
    """Retrieve cached post metadata & mirror links by short_id."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT payload_json FROM post_cache WHERE short_id = ?", (int(short_id),))
            row = cursor.fetchone()
            if row and row["payload_json"]:
                return json.loads(row["payload_json"])
    except Exception as e:
        logger.debug(f"Error reading post_cache {short_id}: {e}")
    return None


# --- User Preferences (Preferred Host) ---

def get_user_host_preference(user_id: int) -> str:
    """
    Get user's preferred streaming host (default: 'streamtape').
    Possible values: 'streamtape', 'vidara', 'streamfiles', 'iplaygo', 'abstream', 'uqload', 'doodstream', 'streamwish', 'all'
    """
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT preferred_host FROM user_preferences WHERE user_id = ?", (user_id,))
            row = cursor.fetchone()
            return row["preferred_host"] if row and row["preferred_host"] else "streamtape"
    except Exception as e:
        logger.error(f"Error fetching user preference for {user_id}: {e}")
        return "streamtape"


def set_user_host_preference(user_id: int, host: str) -> bool:
    """Save user's preferred streaming host."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO user_preferences (user_id, preferred_host, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    preferred_host = excluded.preferred_host,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (user_id, host.lower().strip()),
            )
            conn.commit()
            return True
    except Exception as e:
        logger.error(f"Error saving host preference for {user_id}: {e}")
        return False


def get_user_link_mode(user_id: int | str) -> str:
    """
    Get user's preferred LiveCam link display mode (default: 'streaming').
    Possible values: 'streaming', 'both', 'page'
    """
    try:
        uid = int(user_id)
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT livecam_link_mode FROM user_preferences WHERE user_id = ?", (uid,))
            row = cursor.fetchone()
            if row and row["livecam_link_mode"]:
                return row["livecam_link_mode"].lower().strip()
            return "streaming"
    except Exception as e:
        logger.error(f"Error fetching livecam link mode for {user_id}: {e}")
        return "streaming"


def set_user_link_mode(user_id: int | str, mode: str) -> bool:
    """
    Save user's preferred LiveCam link display mode ('streaming', 'both', or 'page').
    """
    try:
        uid = int(user_id)
        clean_mode = mode.lower().strip()
        if clean_mode not in ["streaming", "both", "page"]:
            clean_mode = "streaming"

        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO user_preferences (user_id, livecam_link_mode, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    livecam_link_mode = excluded.livecam_link_mode,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (uid, clean_mode),
            )
            conn.commit()
            return True
    except Exception as e:
        logger.error(f"Error saving livecam link mode for {user_id}: {e}")
        return False


def get_or_record_first_seen(url: str, title: str = "") -> datetime:
    """
    Get or record the first seen timestamp for a URL in UTC and return as datetime.
    Used for platforms without native publication timestamps (e.g. MMSVibex).
    """
    from datetime import timezone
    clean_url = url.strip()
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT first_seen FROM seen_posts WHERE post_url = ?", (clean_url,))
            row = cursor.fetchone()
            if row and row["first_seen"]:
                try:
                    return datetime.strptime(row["first_seen"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                except Exception:
                    pass
            now_utc = datetime.now(timezone.utc)
            cursor.execute(
                """
                INSERT OR IGNORE INTO seen_posts (post_url, title, first_seen)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                """,
                (clean_url, title or "Discovered Media"),
            )
            conn.commit()
            return now_utc
    except Exception as e:
        logger.warning(f"Error in get_or_record_first_seen for {url}: {e}")
        from datetime import timezone
        return datetime.now(timezone.utc)


