# tests/test_mixer_integration.py
"""
Comprehensive integration tests for MixerBot (Unified Scraper + MTProto Leech Engine):
- Post payload caching & Leech button injection
- Multi-host mirror ordering & QueueManager fallback retries
- Smart URL routing (2+ links -> album/batch, scraper link -> card, direct link -> auto-leech)
- /leech command resolving scraper posts into multi-mirror DownloadTasks
- Per-channel auto-feed delivery modes ('card', 'leech', 'both')
- Unified callback dispatcher (leech:*, cancel:*, cancel_batch:*, zipchoice:*, hud:*, chmode:*)
- MTProto TelegramManager no_updates=True verification
"""

import asyncio
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import db
from handlers.callbacks import callback_query_handler
from handlers.commands import channelmode_command, channels_command
from handlers.leech_commands import leech_command
from handlers.messages_handler import handle_message
from keyboards import build_card_keyboard, build_leech_card_keyboard
from leech.bridge import (
    enqueue_leech_from_post,
    is_supported_scraper_url,
    order_mirrors_for_user,
    pyro_to_ptb_markup,
)
from leech.core.queue_manager import DownloadTask, QueueManager, queue_manager, resolve_clean_title
from leech.core.telegram_manager import TelegramManager


class TestMixerIntegration(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()

    def test_post_cache_and_leech_keyboard_injection(self):
        details = {
            "title": "Sample Release <HD>",
            "post_url": f"https://dropmms.com/topic/999-{uuid.uuid4().hex[:6]}/",
            "streaming_links": [
                "https://doodstream.com/d/abc",
                "https://streamtape.com/e/xyz",
            ],
            "attached_photos": ["https://img.example.com/1.jpg", "https://img.example.com/2.jpg"],
        }
        sid = db.save_post_cache(details)
        self.assertGreater(sid, 0)

        cached = db.get_post_cache(sid)
        self.assertIsNotNone(cached)
        self.assertEqual(cached["title"], "Sample Release <HD>")
        self.assertEqual(len(cached["streaming_links"]), 2)
        self.assertEqual(len(cached["attached_photos"]), 2)

        kb = build_leech_card_keyboard(details, short_id=sid, include_nav=True)
        cb_data = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertIn(f"leech:{sid}", cb_data)
        self.assertIn(f"leech_photos:{sid}", cb_data)
        self.assertIn("cb_search", cb_data)
        self.assertIn("sp_cancel", cb_data)

        # Ensure legacy build_card_keyboard remains strictly compliant for sites 1-4
        legacy_kb = build_card_keyboard({"site": "leakedzone", "post_url": "https://leakedzone.com/v/1"})
        self.assertEqual(len(legacy_kb.inline_keyboard), 1)

    def test_order_mirrors_respects_user_preference(self):
        uid = int(uuid.uuid4().int % 900000000) + 1000
        db.set_user_host_preference(uid, "doodstream")
        details = {
            "streaming_links": [
                "https://streamtape.com/e/one",
                "https://doodstream.com/d/two",
                "https://vidara.to/v/three",
            ]
        }
        ordered = order_mirrors_for_user(details, user_id=uid)
        self.assertEqual(ordered[0], "https://doodstream.com/d/two")
        self.assertEqual(len(ordered), 3)

    def test_channel_delivery_mode_persistence(self):
        ch_id = -1000000000 - (int(uuid.uuid4().int) % 999999)
        self.assertTrue(
            db.add_or_update_channel(
                channel_id=ch_id,
                title="Mixer Feed",
                category_url="https://dropmms.com/forum/2-general/",
            )
        )
        self.assertEqual(db.get_channel_delivery_mode(ch_id), "card")

        self.assertTrue(db.set_channel_delivery_mode(ch_id, "leech"))
        self.assertEqual(db.get_channel_delivery_mode(ch_id), "leech")

        self.assertTrue(db.set_channel_delivery_mode(ch_id, "both"))
        self.assertEqual(db.get_channel_delivery_mode(ch_id), "both")

        self.assertFalse(db.set_channel_delivery_mode(ch_id, "invalid_mode"))
        db.remove_channel(ch_id)

    def test_resolve_clean_title_uses_custom_title(self):
        resolved = resolve_clean_title(
            {"url": "https://cdn.example.com/master.m3u8", "title": "master.mp4"},
            "https://streamtape.com/e/123",
            custom_title="Episode 04: Final Cut?",
        )
        self.assertEqual(resolved, "Episode 04 Final Cut.mp4")

    def test_telegram_manager_uses_no_updates_mode(self):
        with patch("leech.core.telegram_manager.API_ID", 123456), \
             patch("leech.core.telegram_manager.API_HASH", "dummyhash"), \
             patch("leech.core.telegram_manager.BOT_TOKEN", "dummy:token"), \
             patch("leech.core.telegram_manager.SESSION_STRING", ""), \
             patch("leech.core.telegram_manager.Client") as mock_client:
            TelegramManager.create_bot_client()
            mock_client.assert_called_once()
            self.assertTrue(mock_client.call_args.kwargs.get("no_updates"))

    async def test_smart_url_routing_in_handle_message(self):
        def _make_update(text_val: str):
            msg = MagicMock()
            msg.text = text_val
            msg.caption = None
            msg.reply_to_message = None
            msg.message_id = 55
            msg.reply_text = AsyncMock()
            upd = MagicMock()
            upd.message = msg
            upd.effective_message = msg
            upd.effective_chat.id = 12345
            upd.effective_user.id = 12345
            upd.effective_user.username = "tester"
            return upd

        ctx = MagicMock()
        ctx.bot = AsyncMock()
        ctx.user_data = {}

        # 1. Supported scraper URL -> routes to handle_raw_url (Post Card)
        with patch("handlers.messages_handler.is_authorized", return_value=True), \
             patch("bot.handle_raw_url", new_callable=AsyncMock) as mock_bot_raw, \
             patch("handlers.messages_handler.handle_raw_url", new_callable=AsyncMock) as mock_raw, \
             patch("handlers.messages_handler.enqueue_urls_from_ptb", new_callable=AsyncMock) as mock_leech:
            await handle_message(_make_update("https://dropmms.com/topic/123-demo/"), ctx)
            self.assertTrue(mock_bot_raw.await_count == 1 or mock_raw.await_count == 1)
            mock_leech.assert_not_awaited()

        # 2. Direct / host URL -> auto-leeches directly
        with patch("handlers.messages_handler.is_authorized", return_value=True), \
             patch("bot.handle_raw_url", new_callable=AsyncMock) as mock_bot_raw, \
             patch("handlers.messages_handler.handle_raw_url", new_callable=AsyncMock) as mock_raw, \
             patch("handlers.messages_handler.enqueue_urls_from_ptb", new_callable=AsyncMock) as mock_leech:
            await handle_message(_make_update("https://streamtape.com/v/AbCdEf123"), ctx)
            mock_bot_raw.assert_not_awaited()
            mock_raw.assert_not_awaited()
            mock_leech.assert_awaited_once()
            self.assertFalse(mock_leech.call_args.kwargs["is_album"])

        # 3. Multiple URLs -> routes to multi-link / album leech pipeline
        with patch("handlers.messages_handler.is_authorized", return_value=True), \
             patch("bot.handle_raw_url", new_callable=AsyncMock) as mock_bot_raw, \
             patch("handlers.messages_handler.handle_raw_url", new_callable=AsyncMock) as mock_raw, \
             patch("handlers.messages_handler.enqueue_urls_from_ptb", new_callable=AsyncMock) as mock_leech:
            await handle_message(
                _make_update("https://streamtape.com/v/one\nhttps://mixdrop.co/e/two"),
                ctx,
            )
            mock_bot_raw.assert_not_awaited()
            mock_raw.assert_not_awaited()
            mock_leech.assert_awaited_once()
            self.assertIsNone(mock_leech.call_args.kwargs["is_album"])

    async def test_leech_command_resolves_scraper_post_with_mirrors(self):
        msg = MagicMock()
        msg.text = "/leech https://dropmms.com/topic/888-test/"
        msg.caption = None
        msg.reply_to_message = None
        msg.chat_id = 12345
        msg.message_id = 77
        msg.reply_text = AsyncMock()

        upd = MagicMock()
        upd.effective_message = msg
        upd.effective_user.id = 12345
        upd.effective_user.username = "tester"

        ctx = MagicMock()
        ctx.bot = AsyncMock()

        fake_details = {
            "title": "Topic Title 1080p",
            "post_url": "https://dropmms.com/topic/888-test/",
            "streaming_links": [
                "https://streamtape.com/e/mirror1",
                "https://doodstream.com/d/mirror2",
            ],
        }
        status_msg = MagicMock(id=9001)
        mtproto_mock = MagicMock()
        mtproto_mock.send_message = AsyncMock(return_value=status_msg)

        db.set_user_host_preference(12345, "doodstream")

        with patch("handlers.leech_commands.is_authorized", return_value=True), \
             patch("leech.bridge.ensure_mtproto_ready", new_callable=AsyncMock, return_value=(True, None)), \
             patch("leech.bridge.TelegramManager.bot", mtproto_mock), \
             patch("leech.bridge._scrape_post_details_sync", return_value=fake_details), \
             patch("leech.bridge.queue_manager.enqueue_task", new_callable=AsyncMock) as mock_enqueue:
            await leech_command(upd, ctx)
            mock_enqueue.assert_awaited_once()
            task = mock_enqueue.call_args[0][0]
            self.assertEqual(task.url, "https://doodstream.com/d/mirror2")
            self.assertEqual(task.fallback_urls, ["https://streamtape.com/e/mirror1"])
            self.assertEqual(task.custom_title, "Topic Title 1080p")

    async def test_queue_manager_multi_host_fallback_and_silent_mode(self):
        qm = QueueManager()
        batch = qm.register_batch("b_fallback", chat_id=-100555, user_id=0, total_count=1, is_album=False)
        task = DownloadTask(
            id=f"t_fb_{uuid.uuid4().hex[:6]}",
            user_id=0,
            chat_id=-100555,
            url="https://dead-host.example/1",
            status_msg_id=0,
            batch_id=batch.batch_id,
            fallback_urls=["https://good-host.example/2"],
            custom_title="Recovered Video",
            silent_progress=True,
        )
        qm.tasks[task.id] = task

        with tempfile.TemporaryDirectory() as tmpdir:
            sample_mp4 = Path(tmpdir) / "out.mp4"
            sample_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 512)

            async def fake_extract(u):
                if "dead-host" in u:
                    raise RuntimeError("Dead mirror")
                return {"type": "direct", "url": "https://cdn.good/video.mp4", "title": "video.mp4", "headers": {}}

            async def fake_dl(url, target_path, headers=None, progress_callback=None, cancel_event=None):
                target_path.parent.mkdir(parents=True, exist_ok=True)
                target_path.write_bytes(sample_mp4.read_bytes())
                return target_path

            client = MagicMock()
            with patch("leech.core.queue_manager.DOWNLOAD_DIR", Path(tmpdir)), \
                 patch("leech.core.queue_manager.extract_media_link", side_effect=fake_extract), \
                 patch("leech.core.queue_manager.download_direct_stream", side_effect=fake_dl), \
                 patch("leech.core.queue_manager.get_user_settings", new_callable=AsyncMock, return_value={"auto_extract_zip": True}), \
                 patch("leech.core.queue_manager.get_dump_channel", new_callable=AsyncMock, return_value=None), \
                 patch("leech.core.queue_manager.upload_file", new_callable=AsyncMock) as mock_upload, \
                 patch("leech.core.queue_manager.update_status_message", new_callable=AsyncMock) as mock_status:
                await qm._process_task(client, task)
                self.assertEqual(task.status, "Done")
                self.assertEqual(task.url, "https://good-host.example/2")
                mock_upload.assert_awaited_once()
                # silent_progress=True must NOT edit any status message in channel
                mock_status.assert_not_awaited()

    async def test_leech_callbacks_and_channelmode_flow(self):
        ch_id = -100777888999
        db.add_or_update_channel(ch_id, "Alpha Feed", category_url="https://dropmms.com/forum/2-general/")
        try:
            # 1. /channelmode command
            upd = MagicMock()
            upd.effective_chat.id = 12345
            upd.effective_user.id = 12345
            upd.effective_message = AsyncMock()
            ctx = MagicMock()
            ctx.args = [str(ch_id), "both"]
            with patch("handlers.commands.OWNER_ID", "12345"):
                await channelmode_command(upd, ctx)
            self.assertEqual(db.get_channel_delivery_mode(ch_id), "both")

            # 2. chmode callback toggle
            query = AsyncMock()
            query.data = f"chmode:{ch_id}:leech"
            query.from_user.id = 12345
            query.from_user.username = "owner"
            query.message.chat_id = 12345
            cb_upd = MagicMock()
            cb_upd.callback_query = query
            with patch("handlers.callbacks.leech.OWNER_ID", "12345"):
                await callback_query_handler(cb_upd, ctx)
            self.assertEqual(db.get_channel_delivery_mode(ch_id), "leech")

            # 3. hud:speed toast callback
            hud_q = AsyncMock()
            hud_q.data = "hud:speed:1"
            hud_q.from_user.id = 12345
            hud_upd = MagicMock()
            hud_upd.callback_query = hud_q
            await callback_query_handler(hud_upd, ctx)
            hud_q.answer.assert_awaited()
            self.assertIn("throughput" if "throughput" in hud_q.answer.call_args[0][0] else "Multi-stream", hud_q.answer.call_args[0][0])

            # 4. leech:<short_id> callback triggers enqueue_leech_from_post
            sid = db.save_post_cache({
                "title": "Cached Clip",
                "post_url": "https://dropmms.com/topic/999-cached/",
                "streaming_links": ["https://streamtape.com/e/c999"],
            })
            lq = AsyncMock()
            lq.data = f"leech:{sid}"
            lq.from_user.id = 12345
            lq.from_user.username = "tester"
            lq.message.chat_id = 12345
            lq.message.chat.type = "private"
            l_upd = MagicMock()
            l_upd.callback_query = lq
            with patch("handlers.callbacks.leech.is_authorized", return_value=True), \
                 patch("handlers.callbacks.leech.enqueue_leech_from_post", new_callable=AsyncMock) as mock_enq:
                await callback_query_handler(l_upd, ctx)
                mock_enq.assert_awaited_once()
                self.assertEqual(mock_enq.call_args.kwargs["details"]["title"], "Cached Clip")

            # 5. zipchoice:<task_id>:images resolves future
            loop = asyncio.get_running_loop()
            fut = loop.create_future()
            queue_manager.decision_futures["task_zip_1"] = fut
            zq = AsyncMock()
            zq.data = "zipchoice:task_zip_1:images"
            zq.from_user.id = 12345
            zq.message.chat_id = 12345
            z_upd = MagicMock()
            z_upd.callback_query = zq
            await callback_query_handler(z_upd, ctx)
            self.assertTrue(fut.done())
            self.assertEqual(fut.result(), "images")
            queue_manager.decision_futures.pop("task_zip_1", None)
        finally:
            db.remove_channel(ch_id)

    def test_pyro_to_ptb_markup_conversion(self):
        from pyrogram.types import InlineKeyboardButton as PBtn
        from pyrogram.types import InlineKeyboardMarkup as PMarkup

        pm = PMarkup([[PBtn("Refresh", callback_data="status:refresh:0"), PBtn("Site", url="https://example.com")]])
        ptb = pyro_to_ptb_markup(pm)
        self.assertIsNotNone(ptb)
        self.assertEqual(ptb.inline_keyboard[0][0].callback_data, "status:refresh:0")
        self.assertEqual(ptb.inline_keyboard[0][1].url, "https://example.com")

    def test_is_supported_scraper_url(self):
        self.assertTrue(is_supported_scraper_url("https://dropmms.com/topic/123-abc/"))
        self.assertTrue(is_supported_scraper_url("https://x-video.tube/video/729090/demo/"))
        self.assertTrue(is_supported_scraper_url("https://mmsdesi.me/2026/01/clip/"))
        self.assertFalse(is_supported_scraper_url("https://streamtape.com/v/abc123"))
        self.assertFalse(is_supported_scraper_url("https://youtube.com/watch?v=dQw4w9WgXcQ"))

    async def test_auto_feed_loop_respects_channel_delivery_modes(self):
        from handlers.feed import auto_feed_loop

        app_mock = MagicMock()
        app_mock.bot = MagicMock()

        channels = [
            {"channel_id": -100111, "category_url": "https://dropmms.com/forum/2-general/", "delivery_mode": "card", "added_by": 10},
            {"channel_id": -100222, "category_url": "https://dropmms.com/forum/2-general/", "delivery_mode": "leech", "added_by": 10},
            {"channel_id": -100333, "category_url": "https://dropmms.com/forum/2-general/", "delivery_mode": "both", "added_by": 10},
        ]
        topics = [{"title": "Drop 1", "url": "https://dropmms.com/topic/500-drop/"}]
        details = {
            "title": "Drop 1",
            "post_url": "https://dropmms.com/topic/500-drop/",
            "streaming_links": ["https://streamtape.com/e/d1"],
        }

        sleep_calls = 0

        async def stop_after_one_cycle(sec):
            nonlocal sleep_calls
            sleep_calls += 1
            if sleep_calls >= 5:
                raise asyncio.CancelledError()

        with patch("handlers.feed.db.get_all_active_channels", return_value=channels), \
             patch("handlers.feed.db.is_post_seen", return_value=False), \
             patch("handlers.feed.db.mark_post_seen") as mock_seen, \
             patch("handlers.feed._get_target_func", side_effect=lambda name, fb: (
                 (lambda *a, **kw: topics) if name == "get_forum_topics"
                 else (lambda *a, **kw: details) if name == "get_post_details"
                 else fb
             )), \
             patch("handlers.feed.send_post_card", new_callable=AsyncMock) as mock_card, \
             patch("handlers.feed.enqueue_leech_from_post", new_callable=AsyncMock) as mock_leech, \
             patch("handlers.feed.asyncio.sleep", side_effect=stop_after_one_cycle):
            try:
                await auto_feed_loop(app_mock)
            except asyncio.CancelledError:
                pass

            # card + both -> 2 card sends; leech + both -> 2 silent leech enqueues
            self.assertEqual(mock_card.await_count, 2)
            self.assertEqual(mock_leech.await_count, 2)
            for call in mock_leech.await_args_list:
                self.assertTrue(call.kwargs.get("silent_progress"))
            self.assertEqual(mock_seen.call_count, 3)


if __name__ == "__main__":
    unittest.main()
