"""Configuration for the MTProto Leech & Download Engine."""

import os
from pathlib import Path
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
for env_candidate in (ROOT_DIR / ".env", Path.cwd() / ".env"):
    if env_candidate.exists():
        load_dotenv(env_candidate, override=True)
        break

# Telegram API, Bot Token & Session Strings
API_ID = os.getenv("API_ID", "").strip()
API_HASH = os.getenv("API_HASH", "").strip()
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
SESSION_STRING = os.getenv("SESSION_STRING", "").strip().strip("\"'")
USER_SESSION_STRING = os.getenv("USER_SESSION_STRING", "").strip().strip("\"'")
HYBRID_LEECH = os.getenv("HYBRID_LEECH", "true").strip().lower() in ("1", "true", "yes", "on")
TELEGRAM_DC_ID = int(os.getenv("TELEGRAM_DC_ID", "5") or "5")

if API_ID:
    try:
        API_ID = int(API_ID)
    except ValueError:
        API_ID = None
else:
    API_ID = None

# Admin & Authorized Users (empty set = open access unless configured)
raw_admins = os.getenv("ADMIN_IDS", "")
ADMIN_IDS: set[int] = set()
for item in raw_admins.replace(";", ",").split(","):
    clean_item = item.strip()
    if clean_item.isdigit():
        ADMIN_IDS.add(int(clean_item))

owner_id_env = os.getenv("OWNER_ID", "").strip()
if ADMIN_IDS and owner_id_env.isdigit():
    ADMIN_IDS.add(int(owner_id_env))

# Concurrency & Queue Configuration
MAX_CONCURRENT_TASKS = int(os.getenv("MAX_CONCURRENT_TASKS", "8"))
MAX_USER_TASKS = int(os.getenv("MAX_USER_TASKS", "50"))
PROGRESS_UPDATE_INTERVAL = float(os.getenv("PROGRESS_UPDATE_INTERVAL", "4.0"))
MIN_FREE_DISK_GB = float(os.getenv("MIN_FREE_DISK_GB", "3.0"))
ARIA2_CONNECTIONS = int(os.getenv("ARIA2_CONNECTIONS", "16"))
ARIA2_RPC_PORT = int(os.getenv("ARIA2_RPC_PORT", "6800"))
ARIA2_RPC_SECRET = os.getenv("ARIA2_RPC_SECRET", "").strip()
ALBUM_CONCURRENT_DOWNLOADS = int(os.getenv("ALBUM_CONCURRENT_DOWNLOADS", "8"))

# Optional Cookies File for yt-dlp
COOKIES_FILE = None
for candidate_cookie in (ROOT_DIR / "cookies.txt", Path.cwd() / "cookies.txt"):
    if candidate_cookie.exists() and candidate_cookie.stat().st_size > 0:
        COOKIES_FILE = str(candidate_cookie.resolve())
        break

# Dump Channel / Group Configuration (Option B Relay)
raw_dump = (os.getenv("DUMP_CHANNEL_ID") or "").strip().strip("\"'")
DUMP_CHANNEL_ID = None
if raw_dump and raw_dump.lower() not in ("none", "false", "0", "disabled"):
    try:
        DUMP_CHANNEL_ID = int(raw_dump)
    except ValueError:
        DUMP_CHANNEL_ID = raw_dump

# Paths & Directories
DOWNLOAD_DIR = ROOT_DIR / (os.getenv("DOWNLOAD_DIR", "downloads").strip() or "downloads")
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

TEMP_DIR = ROOT_DIR / "temp"
TEMP_DIR.mkdir(parents=True, exist_ok=True)

EXTRACT_DIR = ROOT_DIR / "extracted"
EXTRACT_DIR.mkdir(parents=True, exist_ok=True)

_db_raw = os.getenv("DATABASE_PATH", "mixer.db").strip() or "mixer.db"
_db_p = Path(_db_raw)
DATABASE_PATH = _db_p if _db_p.is_absolute() else (ROOT_DIR / _db_p)

# 1.95 GiB default limit for standard Bot uploads, 3.90 GiB with Premium user session
MAX_SPLIT_SIZE_BYTES = int(1.95 * 1024 * 1024 * 1024)
PREMIUM_SPLIT_SIZE_BYTES = int(3.90 * 1024 * 1024 * 1024)

# Optional Host API Credentials (blank by default; scraper fallback works automatically)
STREAMTAPE_LOGIN = os.getenv("STREAMTAPE_LOGIN", "").strip().strip("\"'")
STREAMTAPE_KEY = os.getenv("STREAMTAPE_KEY", "").strip().strip("\"'")
LPLAYGO_KEY = os.getenv("LPLAYGO_KEY", "").strip().strip("\"'")
STREAMFILE_KEY = os.getenv("STREAMFILE_KEY", "").strip().strip("\"'")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)
