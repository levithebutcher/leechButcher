# handlers/leech_commands.py
"""
PTB command handlers for MTProto Leech, Album Pipeline, Status Dashboard,
Custom Thumbnail/Caption, Auto-Delete, and Dump Relay Configuration.
"""

import asyncio
import html
import logging

from telegram import Update
from telegram.constants import ChatType, ParseMode
from telegram.ext import ContextTypes

from engines.base import parse_slicing_args, apply_slice
from engines.invision import get_forum_topics, is_forum_url
from engines.livecam import get_livecam_model_videos, is_livecam_model_url
from engines.tube import get_mmsvibex_listing_items, is_mmsvibex_listing_url
from engines.wordpress import get_wp_listing_posts, is_wp_locker_listing_url
from leech.bridge import (
    enqueue_urls_from_ptb,
    ensure_mtproto_ready,
    is_scraper_listing_url,
    pyro_to_ptb_markup,
)
from leech.config import DOWNLOAD_DIR
from leech.core.aria2_manager import aria2_manager
from leech.core.progress import render_global_status_text
from leech.core.queue_manager import queue_manager
from leech.core.telegram_manager import TelegramManager
from leech.database import (
    clear_user_thumb,
    get_dump_channel,
    get_user_settings,
    set_dump_channel,
    set_user_auto_delete_link,
    set_user_caption,
    set_user_thumb,
)
from leech.url_utils import extract_and_deduplicate_urls, is_authorized, resolve_dump_chat

logger = logging.getLogger(__name__)


def _extract_command_text_and_reply(message) -> str:
    """Gather command args text plus any replied message text/caption."""
    if not message:
        return ""
    raw = (message.text or message.caption or "").strip()
    parts = raw.split(maxsplit=1)
    arg_text = parts[1].strip() if len(parts) > 1 else ""
    replied = getattr(message, "reply_to_message", None)
    if replied:
        rep_txt = (getattr(replied, "text", None) or getattr(replied, "caption", None) or "").strip()
        if rep_txt:
            arg_text = f"{arg_text}\n{rep_txt}".strip() if arg_text else rep_txt
    return arg_text


async def _collect_listing_urls(target_url: str, tokens: list[str]) -> list[str]:
    """Fetch bounded item URLs from a forum/listing/model URL for batch /leech."""
    _, start_idx, end_idx, is_last_n = parse_slicing_args(tokens)
    limit = end_idx if (end_idx and end_idx <= 15) else 5

    items = []
    if is_forum_url(target_url):
        items = await asyncio.to_thread(get_forum_topics, target_url, "start_date", max(limit, 15), False)
    elif is_livecam_model_url(target_url):
        items = await asyncio.to_thread(get_livecam_model_videos, target_url, False, max(limit, 15))
    elif is_mmsvibex_listing_url(target_url):
        items = await asyncio.to_thread(get_mmsvibex_listing_items, target_url, 1, max(limit, 15))
    elif is_wp_locker_listing_url(target_url):
        items = await asyncio.to_thread(get_wp_listing_posts, target_url, 1, max(limit, 15))

    if not items:
        return []
    if start_idx is not None or end_idx is not None or is_last_n:
        items = apply_slice(items, start_idx, end_idx, is_last_n)
    else:
        items = items[:5]

    return [it.get("url") or it.get("video_url") for it in items if it.get("url") or it.get("video_url")][:10]


async def leech_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Force direct MTProto download & upload for any URL(s), including scraper posts/listings."""
    msg = update.effective_message
    user = update.effective_user
    user_id = user.id if user else msg.chat_id
    username = getattr(user, "username", None) if user else None

    if not is_authorized(user_id):
        await msg.reply_text("⛔ <b>Access Denied.</b> You are not authorized to use leech commands.", parse_mode=ParseMode.HTML)
        return

    target_text = _extract_command_text_and_reply(msg)
    urls = extract_and_deduplicate_urls(target_text, sort_urls=False)
    if not urls:
        await msg.reply_text(
            "<blockquote>"
            "📥 <b>/leech Usage</b>\n\n"
            "Force download &amp; Telegram upload for any post, host, or direct URL:\n"
            "• <code>/leech https://dropmms.com/topic/123-title/</code>\n"
            "• <code>/leech https://streamtape.com/v/xxx</code>\n"
            "• <code>/leech https://dropmms.com/forum/2-general/ 3</code>\n"
            "• Or reply to a message containing links with <code>/leech</code>"
            "</blockquote>",
            parse_mode=ParseMode.HTML,
        )
        return

    # Support category/model listing slice in /leech
    if len(urls) == 1 and is_scraper_listing_url(urls[0]):
        status = await msg.reply_text("🔍 <i>Scanning listing items for batch leech...</i>", parse_mode=ParseMode.HTML)
        try:
            tokens = target_text.split()
            item_urls = await _collect_listing_urls(urls[0], tokens)
            if not item_urls:
                await status.edit_text("⚠️ No items found in that listing to leech.")
                return
            await status.delete()
            await enqueue_urls_from_ptb(
                ptb_bot=context.bot,
                chat_id=msg.chat_id,
                user_id=user_id,
                target_text="\n".join(item_urls),
                is_album=False,
                username=username,
                user_msg_id=msg.message_id,
                resolve_scraper_posts=True,
            )
        except Exception as err:
            await status.edit_text(f"❌ Error scanning listing: <code>{html.escape(str(err))}</code>", parse_mode=ParseMode.HTML)
        return

    await enqueue_urls_from_ptb(
        ptb_bot=context.bot,
        chat_id=msg.chat_id,
        user_id=user_id,
        target_text=target_text,
        is_album=None,
        username=username,
        user_msg_id=msg.message_id,
        resolve_scraper_posts=True,
    )


async def album_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Force grouped Video Album leech pipeline for 1..100 URLs."""
    msg = update.effective_message
    user = update.effective_user
    user_id = user.id if user else msg.chat_id
    username = getattr(user, "username", None) if user else None

    if not is_authorized(user_id):
        await msg.reply_text("⛔ <b>Access Denied.</b> You are not authorized to use this command.", parse_mode=ParseMode.HTML)
        return

    target_text = _extract_command_text_and_reply(msg)
    urls = extract_and_deduplicate_urls(target_text, sort_urls=False)
    if not urls:
        await msg.reply_text(
            "<blockquote>"
            "ℹ️ <b>Album Mode Usage</b>\n\n"
            "Send video links along with the command:\n"
            "<code>/album &lt;url1&gt; &lt;url2&gt; ...</code>\n\n"
            "Or reply to a message containing links with <code>/album</code>.\n"
            "All downloaded videos are grouped into Telegram Video Albums (up to 10 per pack)."
            "</blockquote>",
            parse_mode=ParseMode.HTML,
        )
        return

    await enqueue_urls_from_ptb(
        ptb_bot=context.bot,
        chat_id=msg.chat_id,
        user_id=user_id,
        target_text=target_text,
        is_album=True,
        username=username,
        user_msg_id=msg.message_id,
        resolve_scraper_posts=True,
    )


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Display active/queued MTProto leech tasks and Aria2 throughput."""
    user_id = update.effective_user.id if update.effective_user else None
    if not is_authorized(user_id):
        return

    active_tasks = [t for t in queue_manager.tasks.values() if t.status not in ("Done", "Failed", "Cancelled")]
    aria2_speed = await aria2_manager.get_global_speed()
    text, pyro_markup = render_global_status_text(active_tasks, aria2_speed_bps=aria2_speed, page=0)
    await update.effective_message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=pyro_to_ptb_markup(pyro_markup),
    )


async def cancelall_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Cancel all active and queued leech tasks for the invoking user."""
    user_id = update.effective_user.id if update.effective_user else None
    if not is_authorized(user_id):
        return

    cancelled = queue_manager.cancel_all_for_user(user_id)
    if cancelled > 0:
        await update.effective_message.reply_text(f"🛑 Cancelled <b>{cancelled}</b> leech task(s)/batch(es).", parse_mode=ParseMode.HTML)
    else:
        await update.effective_message.reply_text("ℹ️ You have no active or pending leech tasks to cancel.")


async def setthumb_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Set a custom thumbnail image for uploaded videos."""
    msg = update.effective_message
    user_id = update.effective_user.id if update.effective_user else 0
    if not is_authorized(user_id):
        return

    replied = getattr(msg, "reply_to_message", None)
    target_msg = None
    for cand in (replied, msg):
        if not cand:
            continue
        if getattr(cand, "photo", None):
            target_msg = cand
            break
        doc = getattr(cand, "document", None)
        if doc and str(getattr(doc, "mime_type", "")).startswith("image/"):
            target_msg = cand
            break

    if not target_msg:
        await msg.reply_text("⚠️ Please <b>reply to an image</b> or send an image with <code>/setthumb</code>.", parse_mode=ParseMode.HTML)
        return

    thumb_dir = DOWNLOAD_DIR / "thumbnails"
    thumb_dir.mkdir(parents=True, exist_ok=True)
    thumb_path = thumb_dir / f"thumb_{user_id}.jpg"

    status_msg = await msg.reply_text("⏳ Saving custom thumbnail...")
    try:
        if getattr(target_msg, "photo", None):
            tg_file = await target_msg.photo[-1].get_file()
        else:
            tg_file = await target_msg.document.get_file()
        await tg_file.download_to_drive(custom_path=str(thumb_path))
        await set_user_thumb(user_id, str(thumb_path))
        await status_msg.edit_text("✅ <b>Custom thumbnail saved successfully!</b>", parse_mode=ParseMode.HTML)
    except Exception as err:
        logger.error(f"Failed to save thumbnail: {err}")
        await status_msg.edit_text(f"❌ Failed to save thumbnail: <code>{html.escape(str(err))}</code>", parse_mode=ParseMode.HTML)


async def clearthumb_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Clear user's custom video thumbnail."""
    user_id = update.effective_user.id if update.effective_user else 0
    if not is_authorized(user_id):
        return

    await clear_user_thumb(user_id)
    await update.effective_message.reply_text("🗑️ Custom thumbnail cleared. Auto-generated thumbnails will be used.")


async def setcaption_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Configure custom upload caption template for user."""
    msg = update.effective_message
    user_id = update.effective_user.id if update.effective_user else 0
    if not is_authorized(user_id):
        return

    caption = " ".join(context.args).strip() if context.args else ""
    if not caption:
        await msg.reply_text("⚠️ Usage: <code>/setcaption Your Custom Caption Here</code>", parse_mode=ParseMode.HTML)
        return

    await set_user_caption(user_id, caption)
    await msg.reply_text(f"✅ <b>Custom caption saved:</b>\n<code>{html.escape(caption)}</code>", parse_mode=ParseMode.HTML)


async def autodelete_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Toggle or set auto-deletion of user source link messages after 100% leech success."""
    msg = update.effective_message
    user_id = update.effective_user.id if update.effective_user else 0
    if not is_authorized(user_id):
        return

    user_settings = await get_user_settings(user_id)
    current = user_settings.get("auto_delete_link", True)

    if context.args:
        arg = context.args[0].strip().lower()
        if arg in ("on", "true", "enable", "yes", "1"):
            new_val = True
        elif arg in ("off", "false", "disable", "no", "0"):
            new_val = False
        else:
            await msg.reply_text("⚠️ Usage: <code>/autodelete on</code> or <code>/autodelete off</code> or <code>/autodelete</code>.", parse_mode=ParseMode.HTML)
            return
    else:
        new_val = not current

    await set_user_auto_delete_link(user_id, new_val)
    status_str = (
        "🟢 <b>ENABLED (Default)</b>\n<i>User link messages are deleted after successful upload.</i>"
        if new_val
        else "🔴 <b>DISABLED</b>\n<i>User link messages are kept in chat.</i>"
    )
    await msg.reply_text(
        f"<blockquote>🗑️ <b>AUTO-DELETE LINK SETTING</b>\n\n• <b>Status:</b> {status_str}</blockquote>",
        parse_mode=ParseMode.HTML,
    )


async def setdump_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Configure Dump Channel for Option B high-speed relay and 4GB Premium uploads."""
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    user_id = user.id if user else 0

    if chat and chat.type in (ChatType.CHANNEL, ChatType.GROUP, ChatType.SUPERGROUP):
        if user_id and not is_authorized(user_id):
            return
        await set_dump_channel(chat.id)
        title = html.escape(chat.title or "Dump Channel")
        await msg.reply_text(
            f"<blockquote>✅ <b>DUMP CHANNEL CONFIGURED!</b>\n\n• <b>Title:</b> {title}\n• <b>ID:</b> <code>{chat.id}</code>\n• <b>Mode:</b> Server-to-Server High-Speed Relay (Option B)</blockquote>",
            parse_mode=ParseMode.HTML,
        )
        return

    if not is_authorized(user_id):
        return

    raw_input = " ".join(context.args).strip() if context.args else ""
    reply_to = getattr(msg, "reply_to_message", None)

    if not raw_input and not reply_to:
        await msg.reply_text(
            "<blockquote>"
            "⚠️ <b>Usage:</b> <code>/setdump &lt;link / @username / ID&gt;</code>\n\n"
            "• Run <code>/setdump</code> directly inside your Dump Channel\n"
            "• Or pass <code>-100xxxxxxxxxx</code>, <code>@mychannel</code>, or a <code>t.me/c/...</code> link\n"
            "• Or forward any post from the channel and reply <code>/setdump</code>\n\n"
            "<i>Note: Use /setchannel for Scraper Auto-Feed channels, and /setdump for the Leech Relay channel.</i>"
            "</blockquote>",
            parse_mode=ParseMode.HTML,
        )
        return

    ok, err_html = await ensure_mtproto_ready(context.bot, msg.chat_id, username=getattr(user, "username", None))
    if not ok:
        await msg.reply_text(err_html, parse_mode=ParseMode.HTML)
        return

    status_msg = await msg.reply_text("🔍 <i>Verifying Dump Channel via MTProto...</i>", parse_mode=ParseMode.HTML)
    try:
        resolved = await resolve_dump_chat(TelegramManager.bot, raw_input=raw_input, reply_to=reply_to)
        if not resolved:
            raise ValueError("Could not identify a valid channel/group from your input.")

        await set_dump_channel(resolved.id)
        title = html.escape(getattr(resolved, "title", None) or "Dump Channel")
        await status_msg.edit_text(
            f"<blockquote>✅ <b>DUMP CHANNEL CONFIGURED!</b>\n\n• <b>Title:</b> {title}\n• <b>ID:</b> <code>{resolved.id}</code>\n• <b>Mode:</b> Server-to-Server Instant Relay (Option B)</blockquote>",
            parse_mode=ParseMode.HTML,
        )
    except Exception as err:
        await status_msg.edit_text(
            f"<blockquote>❌ <b>Could Not Connect to Dump Channel</b>\n\n<b>Reason:</b> <code>{html.escape(str(err))}</code></blockquote>",
            parse_mode=ParseMode.HTML,
        )


async def dump_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Check current Dump Channel configuration."""
    user_id = update.effective_user.id if update.effective_user else 0
    if not is_authorized(user_id):
        return

    dump_id = await get_dump_channel()
    if not dump_id:
        await update.effective_message.reply_text(
            "<blockquote>📢 <b>DUMP CHANNEL STATUS</b>\n\n• <b>Status:</b> Not configured\n• <b>Mode:</b> Direct Local Pipeline (Option A)\n\n💡 <i>Run <code>/setdump -100xxxxxxxxxx</code> to enable Option B Relay!</i></blockquote>",
            parse_mode=ParseMode.HTML,
        )
        return

    title = "Connected"
    if TelegramManager.is_bot_ready():
        try:
            chat = await TelegramManager.bot.get_chat(dump_id)
            title = chat.title or title
        except Exception:
            pass

    await update.effective_message.reply_text(
        f"<blockquote>📢 <b>DUMP CHANNEL STATUS</b>\n\n• <b>Title:</b> {html.escape(str(title))}\n• <b>ID:</b> <code>{html.escape(str(dump_id))}</code>\n• <b>Mode:</b> Server-to-Server Instant Relay (Option B)\n\n<i>Send <code>/cleardump</code> to switch back to Direct Local Pipeline.</i></blockquote>",
        parse_mode=ParseMode.HTML,
    )


async def cleardump_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Clear Dump Channel configuration and revert to Direct Local Pipeline."""
    user_id = update.effective_user.id if update.effective_user else 0
    if not is_authorized(user_id):
        return

    await set_dump_channel(None)
    await update.effective_message.reply_text(
        "<blockquote>🗑️ <b>DUMP CHANNEL CLEARED</b>\n\nReverted to <b>Direct Local Pipeline (Option A)</b>.</blockquote>",
        parse_mode=ParseMode.HTML,
    )
