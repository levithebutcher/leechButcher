"""URL normalization, canonical deduplication, authorization, and dump-chat resolution helpers."""

import re
import logging
from urllib.parse import urlparse

from leech.config import ADMIN_IDS
from leech.core.sorter import natural_sort_urls

logger = logging.getLogger(__name__)

URL_REGEX = re.compile(r"(https?://[^\s<>\"']+|www\.[^\s<>\"']+)", re.IGNORECASE)


def is_authorized(user_id: int | None) -> bool:
    """Check if user_id is authorized for leech operations (open when ADMIN_IDS is empty)."""
    if not ADMIN_IDS:
        return True
    if user_id is None:
        return False
    return int(user_id) in ADMIN_IDS


def get_canonical_url_key(url: str) -> str:
    """Compute a normalized key for video URLs to deduplicate identical videos/truncated links."""
    u_clean = url.strip()
    parsed = urlparse(u_clean)
    netloc = parsed.netloc.lower().split(":")[0]
    path = parsed.path

    if "streamtape" in netloc or "strtape" in netloc or "watchadsontape" in netloc:
        m = re.search(r"/v/([a-zA-Z0-9]+)", path)
        if m:
            return f"streamtape:{m.group(1)}"
    if "uqload" in netloc:
        m = re.search(r"(?:embed-)?([a-zA-Z0-9]+)", path)
        if m:
            return f"uqload:{m.group(1)}"
    if "abstream" in netloc:
        m = re.search(r"(?:embed-)?([a-zA-Z0-9]+)", path)
        if m:
            return f"abstream:{m.group(1)}"
    if "vidara" in netloc or "gasobni" in netloc:
        parts = [p for p in path.split("/") if p and p not in ("v", "e", "embed", "download")]
        if parts:
            return f"vidara:{parts[0]}"
    if any(k in netloc for k in ("mixdrop", "mdzsmutpcvykb", "mxcontent")):
        m = re.search(r"/(?:e|f)/([a-zA-Z0-9]+)", path)
        if m:
            return f"mixdrop:{m.group(1)}"
    if "streamcash" in netloc:
        m = re.search(r"/(?:embed/)?([a-zA-Z0-9\-]+)", path)
        if m:
            return f"streamcash:{m.group(1)}"
    if "livecamrips" in netloc:
        m = re.search(r"/video/([a-zA-Z0-9]+)", path)
        if m:
            return f"livecamrips:{m.group(1)}"
    if any(k in netloc for k in ("luluvdo", "luluvideo", "lulustream", "luluvid", "lplaygo")):
        parts = [p for p in path.split("/") if p and p not in ("v", "e", "embed", "d")]
        if parts:
            file_id = parts[0].rsplit(".", 1)[0]
            return f"lulustream:{file_id}"
    if "thotplay" in netloc:
        parts = [p for p in path.split("/") if p and p not in ("e", "v", "d", "embed")]
        if parts:
            return f"thotplay:{parts[0]}"
    if "x-video.tube" in netloc or "xvideo.tube" in netloc:
        m = re.search(r"/video/(\d+)", path)
        if m:
            return f"xvideotube:{m.group(1)}"
    if "leakedzone" in netloc:
        m = re.search(r"/video/(\d+)", path)
        if m:
            return f"leakedzone:{m.group(1)}"
    return u_clean


def extract_and_deduplicate_urls(target_text: str, sort_urls: bool = True) -> list[str]:
    """Extract URLs from freeform text, normalize schemes, deduplicate mirrors, and naturally sort."""
    raw_urls = URL_REGEX.findall(target_text or "")
    best_urls_by_key: dict[str, str] = {}
    key_order: list[str] = []

    for u in raw_urls:
        if isinstance(u, tuple):
            u = u[0]
        if not u.startswith(("http://", "https://")):
            u = "http://" + u
        ck = get_canonical_url_key(u)
        if ck not in best_urls_by_key:
            best_urls_by_key[ck] = u
            key_order.append(ck)
        elif len(u) > len(best_urls_by_key[ck]):
            best_urls_by_key[ck] = u

    clean_urls = [best_urls_by_key[k] for k in key_order]
    if sort_urls and clean_urls:
        clean_urls = natural_sort_urls(clean_urls)
    return clean_urls


async def resolve_dump_chat(client, raw_input: str = "", reply_to=None):
    """
    Resolve a Telegram channel/group target via forwarded message, t.me/c/ link,
    private invite link, @username, or numeric chat ID using an MTProto client.
    """
    if reply_to:
        fwd_chat = getattr(reply_to, "forward_from_chat", None)
        if not fwd_chat and getattr(reply_to, "forward_origin", None):
            fwd_chat = getattr(reply_to.forward_origin, "chat", None)
        if fwd_chat:
            try:
                return await client.get_chat(fwd_chat.id)
            except Exception:
                return fwd_chat
        if not raw_input:
            if getattr(reply_to, "text", None):
                raw_input = reply_to.text.strip()
            elif getattr(reply_to, "caption", None):
                raw_input = reply_to.caption.strip()

    if not raw_input:
        return None

    target = raw_input.strip().strip("'\"")

    c_match = re.search(r"(?:https?://)?(?:www\.)?t(?:elegram)?\.me/c/(\d+)(?:/\d+)?", target)
    if c_match:
        raw_num = c_match.group(1)
        full_id = int(f"-100{raw_num}")
        return await client.get_chat(full_id)

    invite_match = re.search(r"(?:https?://)?(?:www\.)?t(?:elegram)?\.me/(?:\+|joinchat/)([a-zA-Z0-9_\-]+)", target)
    if not invite_match and target.startswith("+") and len(target) > 5:
        invite_match = re.search(r"\+([a-zA-Z0-9_\-]+)", target)

    if invite_match:
        invite_hash = invite_match.group(1)
        full_invite = f"https://t.me/+{invite_hash}"
        is_bot = True
        try:
            me = await client.get_me()
            is_bot = getattr(me, "is_bot", True)
        except Exception:
            pass

        if not is_bot:
            try:
                chat = await client.join_chat(full_invite)
                if chat:
                    return chat
            except Exception:
                pass

        try:
            from pyrogram.raw.functions.messages import CheckChatInvite
            from pyrogram.raw.types import ChatInvite, ChatInviteAlready
            from pyrogram.utils import get_channel_id

            res = await client.invoke(CheckChatInvite(hash=invite_hash))
            if isinstance(res, ChatInviteAlready):
                target_id = get_channel_id(res.chat.id)
                return await client.get_chat(target_id)
            if isinstance(res, ChatInvite):
                ch_title = getattr(res, "title", None) or "Private Channel"
                raise RuntimeError(
                    f"Bot channel '<b>{ch_title}</b>' me added nahi hai! "
                    "Add the bot as Administrator with Post Messages permission and try again."
                )
        except Exception as check_err:
            if "Bot channel" in str(check_err):
                raise
            raise RuntimeError(f"Could not resolve invite link ({check_err}).")

    pub_match = re.search(r"(?:https?://)?(?:www\.)?t(?:elegram)?\.me/([a-zA-Z0-9_]{4,})(?:/\d+)?", target)
    if pub_match:
        uname = pub_match.group(1)
        if uname.lower() not in ("c", "joinchat", "share", "addstickers", "setlanguage"):
            return await client.get_chat(f"@{uname}")

    if target.startswith("@"):
        return await client.get_chat(target)

    clean_num = target.replace(" ", "")
    if clean_num.startswith("-100") and clean_num[4:].isdigit():
        return await client.get_chat(int(clean_num))
    if clean_num.startswith("-") and clean_num[1:].isdigit():
        try:
            return await client.get_chat(int(clean_num))
        except Exception:
            return await client.get_chat(int(f"-100{clean_num[1:]}"))
    if clean_num.isdigit():
        try:
            return await client.get_chat(int(f"-100{clean_num}"))
        except Exception:
            return await client.get_chat(int(clean_num))

    return await client.get_chat(target)
