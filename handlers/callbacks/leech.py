# handlers/callbacks/leech.py
"""
Callback query router for MTProto Leech buttons, queue controls,
status telemetry HUDs, ZIP archive choices, and per-channel delivery modes.
"""

import html
import logging

from telegram import Update
from telegram.constants import ChatType, ParseMode
from telegram.ext import ContextTypes

import db
from config import OWNER_ID
from handlers.leech_commands import status_command
from keyboards import build_channel_management_keyboard, build_channel_mode_keyboard
from leech.bridge import enqueue_leech_from_post, pyro_to_ptb_markup, resolve_post_for_leech
from leech.core.aria2_manager import aria2_manager
from leech.core.progress import render_global_status_text
from leech.core.queue_manager import queue_manager
from leech.url_utils import is_authorized

logger = logging.getLogger(__name__)


def _can_manage_channels(user_id: int | None) -> bool:
    owner_str = str(OWNER_ID).strip() if OWNER_ID is not None else ""
    if owner_str:
        return str(user_id) == owner_str
    return is_authorized(user_id)


async def handle_leech_callback(data: str, update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Handle leech & channel-mode callback queries. Returns True if handled."""
    query = update.callback_query
    if not query:
        return False

    user = query.from_user
    user_id = user.id if user else 0
    username = getattr(user, "username", None) if user else None
    msg = query.message
    chat_id = msg.chat_id if msg else user_id

    # 1. Main menu Leech Status shortcut
    if data == "cb_leech_status":
        await query.answer()
        await status_command(update, context)
        return True

    # 2. One-tap Card Download Video / Photos
    if data.startswith("leech:") or data.startswith("leech_photos:"):
        photos_only = data.startswith("leech_photos:")
        sid_str = data.split(":", 1)[1]
        if not sid_str.isdigit():
            await query.answer("⚠️ Invalid item reference.", show_alert=True)
            return True

        # Guard public channel posts so random subscribers cannot trigger channel uploads
        chat_type = getattr(getattr(msg, "chat", None), "type", None)
        if chat_type == ChatType.CHANNEL and not _can_manage_channels(user_id):
            await query.answer("⛔ Only channel admins/owner can trigger channel downloads.", show_alert=True)
            return True
        if not is_authorized(user_id):
            await query.answer("⛔ Access denied.", show_alert=True)
            return True

        short_id = int(sid_str)
        details = db.get_post_cache(short_id)
        if not details:
            url = db.get_url_from_short_id(short_id)
            if url:
                await query.answer("🔍 Refreshing post links...")
                details = await resolve_post_for_leech(url, user_id=user_id)
                if not details:
                    details = {"title": "Media Video", "post_url": url, "streaming_links": [url]}
        if not details:
            await query.answer("⚠️ Post cache expired. Please re-scrape this link.", show_alert=True)
            return True

        await query.answer("⚡ Queuing download...")
        await enqueue_leech_from_post(
            ptb_bot=context.bot,
            chat_id=chat_id,
            user_id=user_id,
            details=details,
            username=username,
            silent_progress=False,
            photos_only=photos_only,
        )
        return True

    # 3. Global Status Dashboard Refresh / Pagination
    if data.startswith("status:"):
        if not is_authorized(user_id):
            await query.answer("⛔ Access denied.", show_alert=True)
            return True
        parts = data.split(":")
        page = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 0
        active_tasks = [t for t in queue_manager.tasks.values() if t.status not in ("Done", "Failed", "Cancelled")]
        aria2_speed = await aria2_manager.get_global_speed()
        text, pyro_markup = render_global_status_text(active_tasks, aria2_speed_bps=aria2_speed, page=page)
        try:
            await query.edit_message_text(
                text,
                parse_mode=ParseMode.HTML,
                reply_markup=pyro_to_ptb_markup(pyro_markup),
            )
        except Exception:
            pass
        await query.answer("🔄 Status updated!", show_alert=False)
        return True

    # 4. Live Telemetry HUD Toast Badges
    if data.startswith("hud:"):
        if data.startswith("hud:speed:"):
            await query.answer("⚡ Multi-stream acceleration & live transfer rate active.", show_alert=False)
        elif data.startswith("hud:eta:"):
            await query.answer("⏱ Estimated time remaining based on current throughput.", show_alert=False)
        elif data.startswith("hud:size:"):
            await query.answer("💾 Downloaded payload size / Total stream file size.", show_alert=False)
        elif data.startswith("hud:batch_prog:"):
            await query.answer("📊 Pipeline completion progress across all queued album items.", show_alert=False)
        elif data.startswith("hud:batch_disk:"):
            await query.answer("💾 Free host disk buffer space remaining for active pipeline.", show_alert=False)
        elif data.startswith("hud:batch_albs:"):
            await query.answer("🎞 Telegram Media Group video packs delivered to chat.", show_alert=False)
        else:
            await query.answer("ℹ️ Telemetry Widget active.", show_alert=False)
        return True

    # 5. Task & Album Batch Cancellation
    if data.startswith("cancel:"):
        if not is_authorized(user_id):
            await query.answer("⛔ Access denied.", show_alert=True)
            return True
        task_id = data.split(":", 1)[1]
        if queue_manager.cancel_task(task_id):
            await query.answer("🛑 Task cancelled.", show_alert=False)
            try:
                await query.edit_message_text(
                    f"<blockquote>🚫 <b>Task Cancelled by user.</b>\n🆔 <code>{html.escape(task_id[:8])}</code></blockquote>",
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass
        else:
            await query.answer("Task is already finished or cannot be cancelled.", show_alert=True)
        return True

    if data.startswith("cancel_batch:"):
        if not is_authorized(user_id):
            await query.answer("⛔ Access denied.", show_alert=True)
            return True
        batch_id = data.split(":", 1)[1]
        if queue_manager.cancel_batch(batch_id):
            await query.answer("🛑 Album batch cancelled.", show_alert=False)
            try:
                await query.edit_message_text(
                    f"<blockquote>🚫 <b>Album Batch Cancelled by user.</b>\n🆔 <code>{html.escape(batch_id[:8])}</code></blockquote>",
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass
        else:
            await query.answer("Album batch is already finished or cannot be cancelled.", show_alert=True)
        return True

    # 6. Large Archive >50 Images Prompt Decision
    if data.startswith("zipchoice:"):
        parts = data.split(":")
        if len(parts) == 3:
            task_id, choice = parts[1], parts[2]
            fut = queue_manager.decision_futures.get(task_id)
            if fut and not fut.done():
                fut.set_result(choice)
                choice_labels = {
                    "images": "🖼️ Only Images (Chat me)",
                    "zip": "📦 Only ZIP File",
                    "both": "✨ Both (ZIP + Images)",
                }
                label = choice_labels.get(choice, choice)
                await query.answer(f"Option selected: {label}")
                try:
                    await query.edit_message_text(
                        f"✅ <b>Selected:</b> {html.escape(label)}\nUploading starting shortly...",
                        parse_mode=ParseMode.HTML,
                    )
                except Exception:
                    pass
            else:
                await query.answer("Option expired or already processed.", show_alert=True)
        return True

    # 7. Per-Channel Auto-Feed Delivery Mode Menu & Toggle
    if data.startswith("chmode_menu:"):
        if not _can_manage_channels(user_id):
            await query.answer("⛔ Owner only.", show_alert=True)
            return True
        ch_id = int(data.split(":", 1)[1])
        ch = db.get_channel(ch_id)
        if not ch:
            await query.answer("⚠️ Channel not found.", show_alert=True)
            return True
        await query.answer()
        curr = (ch.get("delivery_mode") or "card").lower().strip()
        title = html.escape(ch.get("title") or str(ch_id))
        await query.edit_message_text(
            f"<blockquote>🎛️ <b>Channel Auto-Feed Mode</b>\n\n"
            f"📢 <b>Channel:</b> {title} (<code>{ch_id}</code>)\n"
            f"⚙️ <b>Current Mode:</b> <code>{curr.upper()}</code>\n\n"
            "Select how new drops should be posted to this channel:</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=build_channel_mode_keyboard(ch_id, current_mode=curr),
        )
        return True

    if data.startswith("chmode:"):
        if not _can_manage_channels(user_id):
            await query.answer("⛔ Owner only.", show_alert=True)
            return True
        parts = data.split(":")
        if len(parts) == 3:
            ch_id = int(parts[1])
            new_mode = parts[2].lower().strip()
            if db.set_channel_delivery_mode(ch_id, new_mode):
                ch = db.get_channel(ch_id)
                title = html.escape((ch or {}).get("title") or str(ch_id))
                await query.answer(f"✅ Mode set to {new_mode.upper()}")
                await query.edit_message_text(
                    f"<blockquote>✅ <b>Channel Mode Updated!</b>\n\n"
                    f"📢 <b>Channel:</b> {title} (<code>{ch_id}</code>)\n"
                    f"⚙️ <b>Active Delivery Mode:</b> <code>{new_mode.upper()}</code></blockquote>",
                    parse_mode=ParseMode.HTML,
                    reply_markup=build_channel_mode_keyboard(ch_id, current_mode=new_mode),
                )
            else:
                await query.answer("❌ Failed to update channel mode.", show_alert=True)
        return True

    return False
