"""MTProto Client Manager (no_updates Bot Transfer Engine + optional Premium User Session)."""

import inspect
import logging
from pyrogram import Client, enums

from leech.config import (
    API_ID,
    API_HASH,
    BOT_TOKEN,
    SESSION_STRING,
    USER_SESSION_STRING,
    HYBRID_LEECH,
    TELEGRAM_DC_ID,
    ROOT_DIR,
    MAX_SPLIT_SIZE_BYTES,
    PREMIUM_SPLIT_SIZE_BYTES,
)

logger = logging.getLogger(__name__)

DC_ADDRESSES = {
    1: "149.154.175.53",
    2: "149.154.167.51",
    3: "149.154.175.100",
    4: "149.154.167.91",
    5: "91.108.56.165",
}


def _filter_supported_client_kwargs(kwargs: dict) -> dict:
    """Filter Client constructor kwargs to parameters supported by installed Pyrogram/Kurigram."""
    try:
        sig = inspect.signature(Client.__init__)
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
            return kwargs
        supported = set(sig.parameters.keys())
        return {k: v for k, v in kwargs.items() if k in supported}
    except Exception:
        return kwargs


def _disabled_link_preview():
    try:
        from pyrogram.types import LinkPreviewOptions
        return LinkPreviewOptions(is_disabled=True)
    except Exception:
        return None


def patch_pyrogram_initial_dc(app: Client, target_dc: int = 5):
    """Initialize fresh MTProto sessions directly on the configured DC to bypass DC2 auth glitches."""
    orig_load_session = app.load_session

    async def custom_load_session():
        await app.storage.open()
        session_empty = any(
            [
                await app.storage.test_mode() is None,
                await app.storage.auth_key() is None,
                await app.storage.user_id() is None,
                await app.storage.is_bot() is None,
            ]
        )
        if session_empty:
            dc_ip = DC_ADDRESSES.get(target_dc, "91.108.56.165")
            logger.info(f"Initializing fresh MTProto session directly on DC{target_dc} ({dc_ip})...")
            from pyrogram.session.auth import Auth
            await app.storage.api_id(app.api_id)
            await app.storage.dc_id(target_dc)
            await app.storage.server_address(dc_ip)
            await app.storage.port(443)
            await app.storage.date(0)
            await app.storage.test_mode(False)
            auth_key = await Auth(app, target_dc, dc_ip, 443, False).create()
            await app.storage.auth_key(auth_key)
            await app.storage.user_id(None)
            await app.storage.is_bot(None)
        else:
            await orig_load_session()

    app.load_session = custom_load_session


class TelegramManager:
    """
    Manages the MTProto transfer Bot client (no_updates=True alongside PTB)
    and optional Premium User session client for 4GB hybrid leech uploads.
    """

    bot: Client = None
    user: Client = None
    is_premium_user: bool = False
    max_split_size: int = MAX_SPLIT_SIZE_BYTES

    @classmethod
    def has_mtproto_credentials(cls) -> bool:
        return bool(API_ID and API_HASH and (SESSION_STRING or BOT_TOKEN))

    @classmethod
    def is_bot_ready(cls) -> bool:
        return cls.bot is not None and bool(getattr(cls.bot, "is_connected", False))

    @classmethod
    def get_effective_split_limit(cls, chat_id: int = 0, dump_channel=None) -> int:
        """Return effective split threshold (3.90 GiB when Premium user session reaches target)."""
        if cls.user and cls.is_premium_user and (dump_channel or (chat_id and int(chat_id) < 0)):
            return PREMIUM_SPLIT_SIZE_BYTES
        return MAX_SPLIT_SIZE_BYTES

    @classmethod
    def get_upload_client(cls, file_size: int, fallback_client: Client, chat_id: int = 0, dump_channel=None) -> Client:
        """Select Premium User client for >1.95 GiB uploads when eligible, else Bot client."""
        if (
            HYBRID_LEECH
            and cls.user is not None
            and cls.is_premium_user
            and file_size > MAX_SPLIT_SIZE_BYTES
            and (dump_channel or (chat_id and int(chat_id) < 0))
        ):
            return cls.user
        return fallback_client

    @classmethod
    def create_bot_client(cls) -> Client | None:
        """Instantiate an MTProto Bot Client in no_updates mode so PTB owns getUpdates."""
        if not cls.has_mtproto_credentials():
            return None

        client_kwargs = dict(
            name=str(ROOT_DIR / "mixer_mtproto_session"),
            api_id=API_ID,
            api_hash=API_HASH,
            no_updates=True,
            workers=16,
            max_concurrent_transmissions=10,
            max_message_cache_size=15000,
            max_topic_cache_size=15000,
            sleep_threshold=15,
            parse_mode=enums.ParseMode.HTML,
        )
        lp = _disabled_link_preview()
        if lp is not None:
            client_kwargs["link_preview_options"] = lp

        if SESSION_STRING:
            logger.info("Creating MTProto transfer client via SESSION_STRING (no_updates=True).")
            client_kwargs["session_string"] = SESSION_STRING
        else:
            client_kwargs["bot_token"] = BOT_TOKEN

        app = Client(**_filter_supported_client_kwargs(client_kwargs))
        if not SESSION_STRING:
            patch_pyrogram_initial_dc(app, TELEGRAM_DC_ID)
        return app

    @classmethod
    async def start_bot(cls) -> Client | None:
        """Start the MTProto transfer Bot client if API_ID and API_HASH are configured."""
        if not cls.has_mtproto_credentials():
            logger.warning(
                "MTProto Leech Engine disabled: configure API_ID and API_HASH in .env "
                "to enable 2GB/4GB downloads and uploads."
            )
            cls.bot = None
            return None

        app = cls.create_bot_client()
        if app is None:
            return None

        await app.start()
        cls.bot = app
        logger.info("MTProto transfer Bot client started successfully (no_updates=True).")
        return app

    @classmethod
    async def stop_bot(cls):
        if cls.bot is not None:
            try:
                await cls.bot.stop()
            except Exception:
                pass
            cls.bot = None

    @classmethod
    async def ensure_peer(cls, chat_id: int | str, username: str | None = None) -> bool:
        """Warm MTProto peer cache for chat_id (falling back to @username) when triggered from PTB."""
        client = cls.bot
        if client is None or not getattr(client, "is_connected", False):
            return False
        try:
            await client.resolve_peer(chat_id)
            return True
        except Exception as err:
            if username:
                uname = username if username.startswith("@") else f"@{username}"
                try:
                    await client.resolve_peer(uname)
                    return True
                except Exception:
                    pass
            logger.debug(f"Could not pre-warm MTProto peer {chat_id}: {err}")
            return False

    @classmethod
    async def start_user(cls):
        """Initialize optional USER_SESSION_STRING client and inspect Telegram Premium status."""
        if not USER_SESSION_STRING or not API_ID or not API_HASH:
            cls.user = None
            cls.is_premium_user = False
            cls.max_split_size = MAX_SPLIT_SIZE_BYTES
            return

        logger.info("Initializing optional User session (HYBRID_LEECH / 4GB Premium support)...")
        raw_kwargs = dict(
            name=str(ROOT_DIR / "mixer_user_session"),
            api_id=API_ID,
            api_hash=API_HASH,
            session_string=USER_SESSION_STRING,
            no_updates=True,
            workers=16,
            max_concurrent_transmissions=10,
            max_message_cache_size=15000,
            max_topic_cache_size=15000,
            sleep_threshold=60,
            parse_mode=enums.ParseMode.HTML,
        )
        lp = _disabled_link_preview()
        if lp is not None:
            raw_kwargs["link_preview_options"] = lp

        try:
            user_client = Client(**_filter_supported_client_kwargs(raw_kwargs))
            await user_client.start()
            cls.user = user_client
            me = getattr(user_client, "me", None) or await user_client.get_me()
            cls.is_premium_user = bool(getattr(me, "is_premium", False))
            cls.max_split_size = PREMIUM_SPLIT_SIZE_BYTES if cls.is_premium_user else MAX_SPLIT_SIZE_BYTES
            logger.info(
                f"User session active: @{getattr(me, 'username', None) or getattr(me, 'id', '?')} | "
                f"Premium={cls.is_premium_user} | Max Upload={cls.max_split_size / (1024**3):.2f} GiB"
            )
        except Exception as e:
            logger.warning(f"Failed to start USER_SESSION_STRING client: {e}. Continuing in standard Bot mode.")
            cls.user = None
            cls.is_premium_user = False
            cls.max_split_size = MAX_SPLIT_SIZE_BYTES

    @classmethod
    async def stop_user(cls):
        if cls.user is not None:
            try:
                await cls.user.stop()
            except Exception:
                pass
            cls.user = None
            cls.is_premium_user = False
            cls.max_split_size = MAX_SPLIT_SIZE_BYTES
