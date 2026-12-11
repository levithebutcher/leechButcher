# messages.py
"""
Text Templates for MixerBot (Unified Media Scraper & MTProto Leech Bot).
Centralizes static command instructions (/start, /help) and interactive prompts.
"""

import html


def get_welcome_message(user_name: str, bot_name: str = "MixerBot") -> str:
    """Generate the sleek unified /start welcome card."""
    u_esc = html.escape(user_name or "Friend")
    b_esc = html.escape(bot_name)
    return (
        f"<blockquote>⚡ <b>{b_esc}</b> • <i>Scraper + 2GB/4GB MTProto Leech</i></blockquote>\n"
        f"✨ <b>Welcome, {u_esc}!</b>\n\n"
        "Search platforms, extract streaming mirrors, download &amp; upload playable videos "
        "directly to Telegram, and auto-broadcast to channels.\n\n"
        "<b>🔍 Scraper &amp; Discovery:</b>\n"
        "• <code>/search [query]</code> — Multi-platform &amp; global search\n"
        "• <code>/today [N]</code> — Today's fresh uploads\n"
        "• <code>/latest</code> — Latest forum releases\n"
        "• <code>/scrape &lt;url&gt;</code> — Scrape any topic, model or site\n"
        "• <code>/channels</code> • <code>/channelmode</code> — 24/7 Auto-Feed &amp; Auto-Leech\n\n"
        "<b>📥 Leech &amp; Direct Upload:</b>\n"
        "• <code>/leech &lt;url&gt;</code> — Force instant video download &amp; upload\n"
        "• <code>/album &lt;urls&gt;</code> — Multi-video grouped Telegram album\n"
        "• <code>/status</code> • <code>/cancelall</code> — Live queue &amp; task control\n"
        "• <code>/setthumb</code> • <code>/setcaption</code> • <code>/setdump</code> — Media settings\n\n"
        "<blockquote>💡 <i>Tip: Paste any supported site URL for a card with a 📥 Download button, "
        "or paste direct/host/multi-links to auto-leech immediately!</i></blockquote>"
    )


def get_help_message() -> str:
    """Generate the unified /help user manual."""
    return (
        "<blockquote>📖 <b>MixerBot Complete User Manual</b></blockquote>\n\n"
        "<b>1️⃣ Smart Link Handling (Auto-Router)</b>\n"
        "• <b>Supported Site URL:</b> Shows clean Post Card with <code>📥 Download Video</code> button.\n"
        "• <b>Direct / Host / Generic URL:</b> Auto-downloads &amp; uploads video directly (up to 2GB / 4GB).\n"
        "• <b>Multiple URLs (2+):</b> Auto-groups into balanced Video Albums (up to 10/pack).\n"
        "• <code>/leech &lt;url&gt;</code> — Force direct download on ANY URL (resolves forum mirrors automatically!).\n"
        "• <code>/scrape &lt;url&gt; [range]</code> — Scrape post/category/model as Cards.\n\n"
        "<b>2️⃣ Discovery &amp; Search</b>\n"
        "• <code>/today [N]</code> • <code>/latest</code> • <code>/search [keyword]</code>\n"
        "• <code>/sethost</code> — Preferred streaming mirror (auto-falls back to others on failure)\n"
        "• <code>/setlink</code> — LiveCam link display mode\n"
        "• <code>/mode</code> — Search mode (Model vs Direct Video)\n\n"
        "<b>3️⃣ Leech Customization &amp; Queue</b>\n"
        "• <code>/album &lt;u1&gt; &lt;u2&gt;</code> — Force grouped Video Album pipeline\n"
        "• <code>/status</code> • <code>/cancelall</code> • <code>/stop</code>\n"
        "• <code>/setthumb</code> / <code>/clearthumb</code> — Custom video thumbnail\n"
        "• <code>/setcaption &lt;text&gt;</code> — Custom upload caption\n"
        "• <code>/autodelete [on|off]</code> — Auto-delete source link after upload\n"
        "• <code>/setdump</code> / <code>/dump</code> / <code>/cleardump</code> — High-speed Dump Relay (4GB support)\n\n"
        "<b>4️⃣ 24/7 Channel Auto-Feed</b>\n"
        "1. Add bot to your channel as <b>Admin</b> (or run <code>/setchannel [url]</code>).\n"
        "2. Use <code>/channelmode &lt;card|leech|both&gt;</code> or <code>/channels</code> to pick Card vs Auto-Leech Video!"
    )


def msg_universal_search_prompt() -> str:
    """Prompt for /search with no arguments."""
    return (
        "<blockquote>"
        "🔍 <b>Universal Search Engine</b>\n\n"
        "Select a platform below or send a search keyword directly in chat:"
        "</blockquote>"
    )


def msg_mmsvibex_video_prompt(card_title: str) -> str:
    """Prompt asking user to choose between Normal Mode and Advance Mode."""
    return (
        "<blockquote>"
        "⚡ <b>MMSVibex Multi-Part Series</b>\n"
        f"🎬 <b>{html.escape(card_title)}</b>\n\n"
        "Select Extraction Mode:\n"
        "• <b>Normal Mode:</b> Single video card + <i>Extract All Parts</i> button\n"
        "• <b>Advance Mode:</b> Automatically extract all parts of this collection"
        "</blockquote>"
    )
