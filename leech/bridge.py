"""Unified Scraper <-> MTProto Leech Bridge.

Resolves scraped site URLs into multi-host mirror queues, builds PTB/MTProto
status markups, warms MTProto peers, and dispatches single, album, photo, and
auto-feed channel leech jobs into QueueManager.
"""

import asyncio
import html
import logging
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from telegram import InlineKeyboardButton as PtbButton
from telegram import InlineKeyboardMarkup as PtbMarkup
from telegram.constants import ParseMode

import db
from config import BASE_URL
from engines.base import SUPPORTED_SITE_DOMAINS, filter_links_by_preference
from engines.invision import get_post_details, is_forum_url, is_topic_url
from engines.kvs import get_kvs_video_details, is_kvs_url, is_kvs_video_url, is_kvs_listing_url
from engines.leakedzone import get_leakedzone_video_details, is_leakedzone_model_url, is_leakedzone_url, is_leakedzone_video_url
from engines.livecam import get_livecam_video_details, is_livecam_model_url, is_livecam_url, is_livecam_video_url
from engines.mmsdesi import get_mmsdesi_video_details, is_mmsdesi_listing_url, is_mmsdesi_url, is_mmsdesi_video_url
from engines.ripcams import get_ripcams_video_details, is_ripcams_url
from engines.thotchicks import get_thotchicks_video_details, is_thotchicks_actor_url, is_thotchicks_url, is_thotchicks_video_url
from engines.tube import get_mmsvibex_photo_details, get_mmsvibex_video_details, is_mmsvibex_listing_url, is_mmsvibex_photo_url, is_mmsvibex_url, is_mmsvibex_video_url
from engines.universal import get_universal_post_details
from engines.wordpress import get_wp_post_details, is_wp_locker_listing_url, is_wp_locker_post_url, is_wp_url
from leech.config import DOWNLOAD_DIR, MAX_USER_TASKS
from leech.core.cleaner import async_remove_path
from leech.core.downloader import download_direct_stream
from leech.core.queue_manager import BatchInfo, DownloadTask, queue_manager
from leech.core.telegram_manager import TelegramManager
from leech.core.uploader import upload_photo_albums
from leech.url_utils import extract_and_deduplicate_urls

logger = logging.getLogger(__name__)


def pyro_to_ptb_markup(pyro_markup: Any) -> PtbMarkup | None:
    """Convert a Pyrogram InlineKeyboardMarkup into a python-telegram-bot InlineKeyboardMarkup."""
    if pyro_markup is None:
        return None
    rows = getattr(pyro_markup, "inline_keyboard", None)
    if not rows:
        return None
    ptb_rows = []
    for row in rows:
        ptb_row = []
        for btn in row:
            text = getattr(btn, "text", "")
            cb = getattr(btn, "callback_data", None)
            url = getattr(btn, "url", None)
            if url:
                ptb_row.append(PtbButton(text=text, url=url))
            elif cb is not None:
                ptb_row.append(PtbButton(text=text, callback_data=str(cb)))
        if ptb_row:
            ptb_rows.append(ptb_row)
    return PtbMarkup(ptb_rows) if ptb_rows else None


def is_supported_scraper_url(url: str) -> bool:
    """Return True if URL belongs to any specialized scraper site/forum/tube/livecam."""
    if not url or not isinstance(url, str):
        return False
    low = url.lower().strip()
    if not low.startswith(("http://", "https://")):
        low = f"https://{low}"

    parsed_host = (urlparse(low).hostname or "").lower()
    if any(dom in parsed_host for dom in SUPPORTED_SITE_DOMAINS):
        return True

    base_host = (urlparse(BASE_URL).hostname or "").lower()
    if base_host and base_host in parsed_host:
        return True

    return any(
        fn(low)
        for fn in (
            is_topic_url,
            is_forum_url,
            is_wp_url,
            is_mmsvibex_url,
            is_livecam_url,
            is_leakedzone_url,
            is_kvs_url,
            is_thotchicks_url,
            is_mmsdesi_url,
            is_ripcams_url,
        )
    )


def is_scraper_listing_url(url: str) -> bool:
    """Return True if URL points to a multi-item listing, model profile, or forum category."""
    low = (url or "").lower().strip()
    return any(
        fn(low)
        for fn in (
            is_forum_url,
            is_wp_locker_listing_url,
            is_mmsvibex_listing_url,
            is_livecam_model_url,
            is_leakedzone_model_url,
            is_kvs_listing_url,
            is_thotchicks_actor_url,
            is_mmsdesi_listing_url,
        )
    )


def _scrape_post_details_sync(url: str, allow_universal: bool = False) -> dict | None:
    """Synchronously scrape a single post/video/photo URL using the matching site engine."""
    target = url.strip()
    if is_mmsvibex_photo_url(target):
        return get_mmsvibex_photo_details(target)
    if is_mmsvibex_video_url(target):
        return get_mmsvibex_video_details(target)
    if is_wp_locker_post_url(target):
        return get_wp_post_details(target)
    if is_leakedzone_video_url(target):
        return get_leakedzone_video_details(target)
    if is_kvs_video_url(target):
        return get_kvs_video_details(target)
    if is_thotchicks_video_url(target):
        return get_thotchicks_video_details(target)
    if is_mmsdesi_video_url(target):
        return get_mmsdesi_video_details(target)
    if is_livecam_video_url(target):
        return get_livecam_video_details(target)
    if is_ripcams_url(target):
        return get_ripcams_video_details(target)
    if is_topic_url(target):
        return get_post_details(target)
    if allow_universal:
        return get_universal_post_details(target)
    return None


async def resolve_post_for_leech(url: str, user_id: int = 0) -> dict | None:
    """
    Resolve a supported scraper URL into ordered mirror links + title + photos.
    Returns None if URL is not a scraper post URL (so caller can leech it directly).
    """
    if not is_supported_scraper_url(url) or is_scraper_listing_url(url):
        return None

    details = await asyncio.to_thread(_scrape_post_details_sync, url, True)
    if not details:
        return None

    try:
        db.save_post_cache(details)
    except Exception:
        pass
    return details


def order_mirrors_for_user(details: dict, user_id: int = 0) -> list[str]:
    """Build ordered list of candidate download URLs honoring user's preferred streaming host."""
    raw_links: list[str] = []
    for link in (details.get("streaming_links") or []):
        if isinstance(link, str) and link.strip() and link.strip() not in raw_links:
            raw_links.append(link.strip())

    single_link = (details.get("streaming_link") or "").strip()
    if single_link and single_link not in raw_links:
        raw_links.insert(0, single_link)

    if not raw_links:
        fallback = (details.get("post_url") or details.get("video_url") or "").strip()
        return [fallback] if fallback else []

    user_pref = db.get_user_host_preference(user_id) if user_id else "streamtape"
    if user_pref and user_pref != "all":
        _, preferred, _ = filter_links_by_preference(raw_links, user_pref)
        ordered = list(preferred)
        for u in raw_links:
            if u not in ordered:
                ordered.append(u)
        return ordered
    return raw_links


def build_leech_caption_from_details(details: dict) -> str:
    """Build clean HTML caption for videos/albums leeched from a scraped post."""
    title = html.escape(str(details.get("title") or "Media Video"))
    platform = html.escape(str(details.get("platform_name") or details.get("platform") or ""))
    duration = html.escape(str(details.get("duration") or ""))
    quality = html.escape(str(details.get("quality") or ""))
    post_url = details.get("post_url") or details.get("video_url") or ""

    meta_parts = [p for p in (platform, quality, duration) if p]
    lines = [f"🎬 <b>{title}</b>"]
    if meta_parts:
        lines.append(" • ".join(meta_parts))
    if post_url:
        lines.append(f'🔗 <a href="{html.escape(post_url)}">Source</a>')
    return "\n".join(lines)


async def ensure_mtproto_ready(ptb_bot, chat_id: int, username: str | None = None) -> tuple[bool, str | None]:
    """Ensure MTProto transfer client is running and peer is pre-warmed."""
    if not TelegramManager.has_mtproto_credentials():
        return (
            False,
            "⚠️ <b>MTProto Leech Engine Not Configured</b>\n\n"
            "Set <code>API_ID</code> and <code>API_HASH</code> in <code>.env</code> "
            "(from my.telegram.org) and restart the bot to enable direct Telegram video uploads.",
        )

    if not TelegramManager.is_bot_ready():
        try:
            await TelegramManager.start_bot()
            if TelegramManager.bot is not None and not queue_manager._workers:
                await queue_manager.start_workers(TelegramManager.bot)
        except Exception as err:
            return False, f"❌ <b>MTProto client failed to connect:</b> <code>{html.escape(str(err))}</code>"

    await TelegramManager.ensure_peer(chat_id, username=username)
    return True, None


async def enqueue_leech_from_post(
    ptb_bot,
    chat_id: int,
    user_id: int,
    details: dict,
    *,
    username: str | None = None,
    silent_progress: bool = False,
    photos_only: bool = False,
    user_msg_id: int = 0,
) -> dict:
    """
    Queue a scraped post's video mirrors (with multi-host fallback) or photo album
    into the MTProto Leech pipeline.
    """
    ok, err_html = await ensure_mtproto_ready(ptb_bot, chat_id, username=username)
    if not ok:
        if not silent_progress and ptb_bot:
            await ptb_bot.send_message(chat_id=chat_id, text=err_html, parse_mode=ParseMode.HTML)
        return {"started": False, "error": err_html}

    mtproto_client = TelegramManager.bot
    photos = [p for p in (details.get("attached_photos") or []) if isinstance(p, str) and p.strip()]
    mirrors = [] if photos_only else order_mirrors_for_user(details, user_id=user_id)

    # Photo-only post (or explicitly requested photo album)
    if (photos_only or not mirrors) and photos:
        asyncio.create_task(
            _leech_photo_album_task(
                ptb_bot=ptb_bot,
                mtproto_client=mtproto_client,
                chat_id=chat_id,
                photos=photos,
                title=details.get("title") or "Photo Album",
                silent_progress=silent_progress,
            )
        )
        return {"started": True, "mode": "photos", "count": len(photos)}

    if not mirrors:
        msg = "⚠️ No downloadable video links or photos were found in this post."
        if not silent_progress and ptb_bot:
            await ptb_bot.send_message(chat_id=chat_id, text=msg, parse_mode=ParseMode.HTML)
        return {"started": False, "error": msg}

    # Check user queue limit (skip limit enforcement for background channel auto-feed)
    if not silent_progress and user_id:
        current_active = queue_manager.get_user_active_count(user_id)
        if current_active >= MAX_USER_TASKS:
            msg = f"🚫 <b>Queue Limit Exceeded:</b> You already have {current_active} active/queued tasks. Use /cancelall or wait."
            if ptb_bot:
                await ptb_bot.send_message(chat_id=chat_id, text=msg, parse_mode=ParseMode.HTML)
            return {"started": False, "error": msg}

    task_id = str(uuid.uuid4())
    batch_id = str(uuid.uuid4())
    title = str(details.get("title") or "Media Video")
    safe_title = html.escape(title[:80])

    status_msg_id = 0
    if not silent_progress:
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup

        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("🛑 Cancel Task", callback_data=f"cancel:{task_id}")]
        ])
        mirror_note = f" ({len(mirrors)} mirrors)" if len(mirrors) > 1 else ""
        status_text = (
            f"<blockquote>"
            f"⚡ <b>MIXER LEECH QUEUED</b>{mirror_note}\n"
            f"🎬 <b>{safe_title}</b>\n"
            f"⏳ <i>Waiting for worker slot...</i>"
            f"</blockquote>"
        )
        sent = await mtproto_client.send_message(
            chat_id=chat_id,
            text=status_text,
            reply_markup=_ptb_to_pyro_markup(markup),
        )
        status_msg_id = getattr(sent, "id", 0) or 0

    queue_manager.register_batch(
        batch_id=batch_id,
        chat_id=chat_id,
        user_id=user_id,
        total_count=1,
        is_album=False,
        status_msg_id=status_msg_id,
        user_msg_id=user_msg_id,
    )

    task = DownloadTask(
        id=task_id,
        user_id=user_id,
        chat_id=chat_id,
        url=mirrors[0],
        status_msg_id=status_msg_id,
        batch_id=batch_id,
        fallback_urls=mirrors[1:],
        custom_title=title,
        custom_caption_override=build_leech_caption_from_details(details),
        silent_progress=silent_progress,
    )
    await queue_manager.enqueue_task(task)
    return {"started": True, "mode": "video", "task_id": task_id, "mirrors": len(mirrors)}


async def _leech_photo_album_task(
    ptb_bot,
    mtproto_client,
    chat_id: int,
    photos: list[str],
    title: str,
    silent_progress: bool = False,
):
    """Download scraped photo URLs and upload them as Telegram photo media groups."""
    job_dir = DOWNLOAD_DIR / f"photos_{uuid.uuid4().hex[:10]}"
    job_dir.mkdir(parents=True, exist_ok=True)
    status_msg = None
    try:
        if not silent_progress and ptb_bot:
            status_msg = await ptb_bot.send_message(
                chat_id=chat_id,
                text=f"🖼️ <i>Downloading {len(photos)} photo(s) for album...</i>",
                parse_mode=ParseMode.HTML,
            )

        downloaded_paths: list[Path] = []
        for idx, img_url in enumerate(photos, start=1):
            ext = Path(urlparse(img_url).path).suffix.lower()
            if ext not in {".jpg", ".jpeg", ".png", ".webp"}:
                ext = ".jpg"
            dest = job_dir / f"{idx:03d}{ext}"
            try:
                dl_path = await download_direct_stream(img_url, dest)
                if dl_path and dl_path.exists() and dl_path.stat().st_size > 200:
                    downloaded_paths.append(dl_path)
            except Exception as img_err:
                logger.debug(f"Photo download skipped ({img_url}): {img_err}")

        if not downloaded_paths:
            if not silent_progress and ptb_bot:
                await ptb_bot.send_message(
                    chat_id=chat_id,
                    text="❌ Could not download any photos from this post.",
                )
            return

        await upload_photo_albums(mtproto_client, chat_id, downloaded_paths)
        if not silent_progress:
            await mtproto_client.send_message(
                chat_id=chat_id,
                text=f"🖼️ <b>{html.escape(title)}</b> ({len(downloaded_paths)} photos)",
            )
    except Exception as err:
        logger.error(f"Photo album leech failed: {err}")
        if not silent_progress and ptb_bot:
            await ptb_bot.send_message(
                chat_id=chat_id,
                text=f"❌ Photo album download failed: <code>{html.escape(str(err))}</code>",
                parse_mode=ParseMode.HTML,
            )
    finally:
        if status_msg:
            try:
                await status_msg.delete()
            except Exception:
                pass
        await async_remove_path(job_dir)


def _ptb_to_pyro_markup(ptb_markup: PtbMarkup):
    """Convert PTB InlineKeyboardMarkup to Pyrogram InlineKeyboardMarkup for MTProto sends."""
    from pyrogram.types import InlineKeyboardButton as PyroBtn
    from pyrogram.types import InlineKeyboardMarkup as PyroMarkup

    rows = []
    for row in ptb_markup.inline_keyboard:
        pyro_row = []
        for btn in row:
            if btn.url:
                pyro_row.append(PyroBtn(btn.text, url=btn.url))
            elif btn.callback_data is not None:
                pyro_row.append(PyroBtn(btn.text, callback_data=btn.callback_data))
        if pyro_row:
            rows.append(pyro_row)
    return PyroMarkup(rows)


async def enqueue_urls_from_ptb(
    ptb_bot,
    chat_id: int,
    user_id: int,
    target_text: str,
    *,
    is_album: bool | None = None,
    username: str | None = None,
    user_msg_id: int = 0,
    resolve_scraper_posts: bool = True,
) -> dict:
    """
    Parse URLs from text/command, resolve any supported scraper post URLs if requested,
    and submit either an Album Pipeline or single/multi DownloadTasks via QueueManager.
    """
    clean_urls = extract_and_deduplicate_urls(target_text)
    if not clean_urls:
        return {"started": False, "reason": "no_urls"}

    ok, err_html = await ensure_mtproto_ready(ptb_bot, chat_id, username=username)
    if not ok:
        if ptb_bot:
            await ptb_bot.send_message(chat_id=chat_id, text=err_html, parse_mode=ParseMode.HTML)
        return {"started": False, "error": err_html}

    mtproto_client = TelegramManager.bot

    # If single supported scraper post URL is explicitly leeched (/leech <post_url>),
    # use scraper bridge so all multi-host mirrors & title metadata are preserved!
    if resolve_scraper_posts and len(clean_urls) == 1 and is_supported_scraper_url(clean_urls[0]) and not is_album:
        details = await resolve_post_for_leech(clean_urls[0], user_id=user_id)
        if details:
            return await enqueue_leech_from_post(
                ptb_bot=ptb_bot,
                chat_id=chat_id,
                user_id=user_id,
                details=details,
                username=username,
                silent_progress=False,
                user_msg_id=user_msg_id,
            )

    # Resolve any scraper post URLs inside a multi-link album/batch to their primary stream mirror
    resolved_urls: list[str] = []
    for u in clean_urls:
        if resolve_scraper_posts and is_supported_scraper_url(u) and not is_scraper_listing_url(u):
            try:
                details = await resolve_post_for_leech(u, user_id=user_id)
                if details:
                    mirrors = order_mirrors_for_user(details, user_id=user_id)
                    if mirrors:
                        resolved_urls.append(mirrors[0])
                        continue
            except Exception as err:
                logger.debug(f"Scraper resolution skipped for {u}: {err}")
        resolved_urls.append(u)

    if is_album is None:
        is_album = len(resolved_urls) > 1

    effective_max_tasks = max(MAX_USER_TASKS, 100) if is_album else MAX_USER_TASKS
    if len(resolved_urls) > effective_max_tasks:
        await ptb_bot.send_message(
            chat_id=chat_id,
            text=f"⚠️ You sent {len(resolved_urls)} links. Only the first {effective_max_tasks} will be processed.",
        )
        resolved_urls = resolved_urls[:effective_max_tasks]

    current_active = queue_manager.get_user_active_count(user_id)
    available_slots = effective_max_tasks - current_active
    if available_slots <= 0:
        await ptb_bot.send_message(
            chat_id=chat_id,
            text=(
                f"🚫 <b>Queue Limit Exceeded:</b> You already have {current_active} active or queued tasks. "
                "Please wait or use <code>/cancelall</code>."
            ),
            parse_mode=ParseMode.HTML,
        )
        return {"started": False, "reason": "queue_limit"}

    if len(resolved_urls) > available_slots:
        await ptb_bot.send_message(
            chat_id=chat_id,
            text=f"⚠️ Queue limit: Only {available_slots} slot(s) left. Processing first {available_slots} link(s).",
        )
        resolved_urls = resolved_urls[:available_slots]

    from pyrogram.types import InlineKeyboardButton as PyroBtn
    from pyrogram.types import InlineKeyboardMarkup as PyroMarkup

    if is_album:
        batch_id = str(uuid.uuid4())
        status_text = (
            "<blockquote>"
            "🎬 <b>VIDEO ALBUM QUEUE</b>\n"
            f"📦 <b>Accepted:</b> {len(resolved_urls)} video links\n"
            "⏳ <i>Starting download &amp; upload pipeline...</i>"
            "</blockquote>"
        )
        reply_markup = PyroMarkup([
            [PyroBtn("🛑 Cancel Entire Album", callback_data=f"cancel_batch:{batch_id}")]
        ])
        status_msg = await mtproto_client.send_message(
            chat_id=chat_id,
            text=status_text,
            reply_markup=reply_markup,
        )
        status_msg_id = getattr(status_msg, "id", 0) or 0
        batch: BatchInfo = queue_manager.register_batch(
            batch_id=batch_id,
            chat_id=chat_id,
            user_id=user_id,
            total_count=len(resolved_urls),
            is_album=True,
            status_msg_id=status_msg_id,
            user_msg_id=user_msg_id,
        )
        asyncio.create_task(
            queue_manager.process_album_pipeline(
                client=mtproto_client,
                batch=batch,
                urls=resolved_urls,
                status_msg_id=status_msg_id,
            )
        )
        return {"started": True, "mode": "album", "batch_id": batch_id, "count": len(resolved_urls)}

    batch_id = str(uuid.uuid4())
    queue_manager.register_batch(
        batch_id=batch_id,
        chat_id=chat_id,
        user_id=user_id,
        total_count=len(resolved_urls),
        is_album=False,
        user_msg_id=user_msg_id,
    )

    task_ids = []
    for url in resolved_urls:
        task_id = str(uuid.uuid4())
        reply_markup = PyroMarkup([
            [PyroBtn("🛑 Cancel Task", callback_data=f"cancel:{task_id}")]
        ])
        safe_url = html.escape(url[:45])
        status_text = (
            "<blockquote>"
            "⚡ <b>MIXER LEECH</b>\n"
            f"🔗 <code>{safe_url}...</code>\n"
            "⏳ <i>Waiting for worker slot in queue...</i>"
            "</blockquote>"
        )
        status_msg = await mtproto_client.send_message(
            chat_id=chat_id,
            text=status_text,
            reply_markup=reply_markup,
        )
        status_msg_id = getattr(status_msg, "id", 0) or 0
        task = DownloadTask(
            id=task_id,
            user_id=user_id,
            chat_id=chat_id,
            url=url,
            status_msg_id=status_msg_id,
            batch_id=batch_id,
        )
        await queue_manager.enqueue_task(task)
        task_ids.append(task_id)

    return {"started": True, "mode": "single", "batch_id": batch_id, "task_ids": task_ids}
