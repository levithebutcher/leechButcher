# bot.py
"""
MixerBot v3.0.0
Unified Telegram Media Scraper, Auto-Feed Broadcaster & 2GB/4GB MTProto Leech Bot.
PTB v22 handles interactive UI, search & channel updates; Kurigram MTProto (no_updates=True)
handles high-speed media downloads, archive extraction, splitting, and 2GB/4GB uploads.
"""

import argparse
import asyncio
import logging
import os
import sys

if sys.platform != "win32":
    try:
        import uvloop
        uvloop.install()
    except Exception:
        pass

from telegram import BotCommand, MenuButtonCommands, Update
from telegram.error import BadRequest, Conflict
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from config import BOT_NAME, BOT_TOKEN, BOT_VERSION
from handlers import (
    ACTIVE_SEARCH_MODE,
    album_command,
    auto_feed_loop,
    autodelete_command,
    callback_query_handler,
    cancel_scrape_for_chat,
    cancelall_command,
    cancellable_sleep,
    channelmode_command,
    channels_command,
    chat_member_updated,
    clearthumb_command,
    cleardump_command,
    domains_command,
    dump_command,
    end_scrape_for_chat,
    execute_platform_search,
    get_search_mode,
    handle_message,
    handle_raw_url,
    help_command,
    is_scrape_cancelled,
    latest_command,
    leech_command,
    process_livecam_scrape,
    process_topic_scrape,
    run_forum_category_scrape,
    run_livecam_model_scrape,
    run_mmsvibex_listing_scrape,
    run_wp_listing_scrape,
    scrape_command,
    search_command,
    searchmode_command,
    send_livecam_card,
    send_post_card,
    set_search_mode,
    setcaption_command,
    setchannel_command,
    setdump_command,
    sethost_command,
    setlink_command,
    setthumb_command,
    start_command,
    start_scrape_for_chat,
    status_command,
    stop_command,
    today_command,
)
from keyboards import build_card_keyboard, get_host_settings_keyboard, get_navigation_keyboard
from leech.core.aria2_manager import aria2_manager
from leech.core.cleaner import clean_temp_directories
from leech.core.queue_manager import queue_manager
from leech.core.telegram_manager import TelegramManager
from leech.database import get_dump_channel, init_db as init_leech_db, set_dump_channel
from scraper import (
    get_dropmms_category_stats,
    get_dropmms_forums,
    get_forum_topics,
    get_kvs_listing_items,
    get_kvs_video_details,
    get_leakedzone_model_videos,
    get_leakedzone_video_details,
    get_livecam_model_stats,
    get_livecam_model_videos,
    get_livecam_video_details,
    get_mmsdesi_category_videos,
    get_mmsdesi_video_details,
    get_mmstown_forums,
    get_mmsvibex_actor_videos,
    get_mmsvibex_listing_items,
    get_mmsvibex_photo_details,
    get_mmsvibex_video_details,
    get_post_details,
    get_thotchicks_listing_items,
    get_thotchicks_video_details,
    get_wp_categories,
    get_wp_listing_posts,
    get_wp_post_details,
)
from ui import format_post_card, group_links_by_host

import db

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# Initialize scraper DB schema immediately on import (preserved for tests)
db.init_db()


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    """Global error handler for telegram bot exceptions."""
    if isinstance(context.error, Conflict):
        logger.warning("⚠️ [Conflict] Another bot instance was running; this instance has taken over polling.")
        return
    if isinstance(context.error, BadRequest) and "Message is not modified" in str(context.error):
        return

    logger.error("Exception while handling update:", exc_info=context.error)
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text(
                "⚠️ A temporary error occurred while processing your request. Please try again."
            )
        except Exception:
            pass


async def post_init(application: Application):
    """Register commands, start MTProto leech workers + aria2, and launch auto-feed loop."""
    commands = [
        BotCommand("start", "Start the bot & main menu"),
        BotCommand("search", "Search videos/models across platforms"),
        BotCommand("today", "Today's fresh uploads"),
        BotCommand("latest", "Latest releases from forum"),
        BotCommand("scrape", "Scrape post/category as Cards"),
        BotCommand("leech", "Force download & upload video to Telegram"),
        BotCommand("album", "Download multiple videos into an album"),
        BotCommand("status", "View active leech queue & speed"),
        BotCommand("cancelall", "Cancel all active/queued downloads"),
        BotCommand("setthumb", "Reply to image for custom video thumbnail"),
        BotCommand("clearthumb", "Reset custom thumbnail"),
        BotCommand("setcaption", "Set custom upload caption template"),
        BotCommand("autodelete", "Toggle auto-delete source link"),
        BotCommand("setdump", "Set Option B Dump Relay channel"),
        BotCommand("dump", "View Dump Relay channel status"),
        BotCommand("cleardump", "Disable Dump Relay channel"),
        BotCommand("sethost", "Choose preferred video player"),
        BotCommand("setlink", "LiveCam link mode (streaming/both/page)"),
        BotCommand("mode", "Search mode for sites 1-4 (model/video)"),
        BotCommand("setchannel", "Link channel for 24/7 auto-feed"),
        BotCommand("channelmode", "Set channel mode (card/leech/both)"),
        BotCommand("channels", "View & manage auto-feed channels"),
        BotCommand("domains", "Supported streaming providers"),
        BotCommand("stop", "Stop active scraping"),
        BotCommand("help", "Help & full user manual"),
    ]
    try:
        await application.bot.set_my_commands(commands)
        await application.bot.set_chat_menu_button(menu_button=MenuButtonCommands())
        logger.info("✅ Telegram Bot Commands & Menu Button registered.")
    except Exception as e:
        logger.warning(f"Could not register commands with BotFather: {e}")

    # Initialize Leech DB, clean stale temp media, and apply CLI --dump override
    await init_leech_db()
    dump_override = application.bot_data.get("cli_dump_channel")
    if dump_override:
        await set_dump_channel(dump_override)
    clean_temp_directories()

    # Start aria2c RPC daemon (if installed) & MTProto transfer engine (no_updates=True)
    await aria2_manager.ensure_started()
    mtproto_bot = await TelegramManager.start_bot()
    if mtproto_bot is not None:
        await TelegramManager.start_user()
        await queue_manager.start_workers(mtproto_bot)
        dump_ch = await get_dump_channel()
        logger.info(f"⚡ MTProto Leech Workers active! Dump Relay: {dump_ch or 'Direct (Option A)'}")

    # Launch background auto-feed monitor
    asyncio.create_task(auto_feed_loop(application))


async def post_shutdown(application: Application):
    """Gracefully stop MTProto clients and aria2 daemon on shutdown."""
    await TelegramManager.stop_user()
    await TelegramManager.stop_bot()
    await aria2_manager.close()


def main():
    """Application factory and polling runner."""
    parser = argparse.ArgumentParser(description="MixerBot — Unified Scraper & MTProto Leech Bot")
    parser.add_argument("--search-mode", choices=["model", "video"], default=None)
    parser.add_argument("--dump", "--dump-channel", "--channel", dest="dump_channel", default=None)
    args, _ = parser.parse_known_args()

    if not BOT_TOKEN or BOT_TOKEN == "your_bot_token_here":
        print("❌ ERROR: BOT_TOKEN not configured in .env file!")
        sys.exit(1)

    if args.search_mode:
        set_search_mode(args.search_mode)
        print(f"⚙️ Search Mode configured via CLI: {args.search_mode}")

    print(f"🤖 Initializing {BOT_NAME} v{BOT_VERSION} (Search Mode: {get_search_mode()})...")
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .concurrent_updates(True)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    if args.dump_channel:
        app.bot_data["cli_dump_channel"] = args.dump_channel

    # Scraper & Discovery Commands
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("today", today_command))
    app.add_handler(CommandHandler("latest", latest_command))
    app.add_handler(CommandHandler("sethost", sethost_command))
    app.add_handler(CommandHandler("setlink", setlink_command))
    app.add_handler(CommandHandler("mode", searchmode_command))
    app.add_handler(CommandHandler("searchmode", searchmode_command))
    app.add_handler(CommandHandler("search", search_command))
    app.add_handler(CommandHandler("scrape", scrape_command))
    app.add_handler(CommandHandler("domains", domains_command))
    app.add_handler(CommandHandler("setchannel", setchannel_command))
    app.add_handler(CommandHandler("channelmode", channelmode_command))
    app.add_handler(CommandHandler("channels", channels_command))
    app.add_handler(CommandHandler("stop", stop_command))
    app.add_handler(CommandHandler("cancel", stop_command))

    # MTProto Leech & Download Commands
    app.add_handler(CommandHandler("leech", leech_command))
    app.add_handler(CommandHandler("album", album_command))
    app.add_handler(CommandHandler("status", status_command))
    app.add_handler(CommandHandler("cancelall", cancelall_command))
    app.add_handler(CommandHandler("setthumb", setthumb_command))
    app.add_handler(CommandHandler("clearthumb", clearthumb_command))
    app.add_handler(CommandHandler("setcaption", setcaption_command))
    app.add_handler(CommandHandler("autodelete", autodelete_command))
    app.add_handler(CommandHandler(["setdump", "dumpchannel"], setdump_command))
    app.add_handler(CommandHandler(["dump", "getdump"], dump_command))
    app.add_handler(CommandHandler("cleardump", cleardump_command))

    # Automatic Channel Link Handler (when bot is added as Admin)
    app.add_handler(ChatMemberHandler(chat_member_updated, ChatMemberHandler.MY_CHAT_MEMBER))

    # Button Callbacks (Scraper + Leech)
    app.add_handler(CallbackQueryHandler(callback_query_handler))

    # Plain text links, captions & interactive range/search replies
    app.add_handler(MessageHandler((filters.TEXT | filters.CAPTION) & ~filters.COMMAND, handle_message))

    # Global Error Handler
    app.add_error_handler(error_handler)

    logger.info("✅ Bot initialized and listening for updates...")
    start_health_server()
    print("🚀 MixerBot is LIVE! Press Ctrl+C to stop.")
    app.run_polling()


def start_health_server():
    """Start a lightweight HTTP health-check server when PORT is set (e.g. on Render)."""
    port_str = os.getenv("PORT", "").strip()
    if not port_str:
        return None
    try:
        port = int(port_str)
    except ValueError:
        logger.warning(f"Invalid PORT value: {port_str!r}; skipping health server.")
        return None

    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    class _HealthHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"OK")

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("0.0.0.0", port), _HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    logger.info(f"🌐 Health-check server listening on 0.0.0.0:{port}")
    return server


if __name__ == "__main__":
    main()
