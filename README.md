# ⚡ MixerBot — Unified Media Scraper & MTProto Leech Bot

MixerBot fuses **FileScrapper** (multi-platform site discovery, in-bot federated search, date digests, and 24/7 auto-feed broadcasting) with the **Timepass MTProto Leech Engine** (multi-host resolution, `yt-dlp`, `gallery-dl`, `aria2`, Playwright sniffer, `ffmpeg` `.m3u8` remuxing & >1.95 GB auto-splitting, `.zip`/`.rar`/`.7z` archive extraction, and up to 2 GB / 4 GB Telegram uploads).

---

## ✨ Key Capabilities

### 1. Smart Link Auto-Router
- **Supported Site / Forum URLs** (`dropmms`, `mmstown`, `mmsvibex`, `livecamrips`, `leakedzone`, `x-video.tube`, `hornysapiens`, `thotchicks`, `mmsdesi`, `omaal63`, `desijugar`, `gulabihub`, `mmsmaza`, `ripcams`):
  Displays a clean **Post Card** with metadata, thumbnail, preferred streaming links, and a **`📥 Download Video`** button (`🖼️ Download Photos` when attached).
- **Direct / Host / Generic URLs** (`Streamtape`, `Vidara`, `Lplaygo`, `Streamfiles`, `Doodstream`, `Streamwish`, `FileLions`, `Mixdrop`, `MediaFire`, `Buzzheavier`, YouTube, `.mp4`, `.m3u8`, `.zip`, etc.):
  Auto-downloads and uploads directly to Telegram.
- **Multiple URLs (2+)** in one message:
  Automatically grouped into balanced **Telegram Video Albums** (up to 10 per pack) via the double-buffered album pipeline.

### 2. Multi-Host Fallback & Scraper Bridge (`/leech`)
- `/leech <url>` forces immediate download & upload on **any** URL — even forum/site posts!
- It scrapes all available mirrors for the post, prioritizes your preferred host (`/sethost`), and **automatically falls back to alternate mirrors** if the first host fails.

### 3. 24/7 Channel Auto-Feed with Per-Channel Mode (`/setchannel` & `/channelmode`)
- Add the bot to any channel as **Administrator** (or use `/setchannel`).
- Choose per-channel delivery mode in `/channels` or via `/channelmode <card|leech|both>`:
  - `card` *(default)* — Posts scraped cards with a `📥 Download Video` button.
  - `leech` — Silently downloads and uploads playable videos/albums directly to the channel.
  - `both` — Posts both the card and the direct video upload.

### 4. Hybrid Dual-Client MTProto Engine (2 GB / 4 GB)
- **PTB v22** handles all updates, interactive menus, search flows, and callbacks without `Conflict` errors.
- **Kurigram MTProto (`no_updates=True`)** powers 2 GB bot uploads, optional 4 GB Premium User Session (`USER_SESSION_STRING`) + Option B Dump Channel Relay (`/setdump`), live FloodWait-shielded progress bars, and `aria2` turbo acceleration.

---

## 📋 Commands

| Category | Commands |
| :--- | :--- |
| **Discovery & Search** | `/start`, `/search [query]`, `/today [slice]`, `/latest`, `/scrape <url> [slice]`, `/mode`, `/sethost`, `/setlink`, `/domains` |
| **Leech & Queue** | `/leech <url>`, `/album <urls>`, `/status`, `/cancelall`, `/stop` |
| **Media Settings** | `/setthumb`, `/clearthumb`, `/setcaption <text>`, `/autodelete [on\|off]` |
| **Channels & Relay** | `/setchannel [url]`, `/channelmode [id] <card\|leech\|both>`, `/channels`, `/setdump [id\|link]`, `/dump`, `/cleardump` |

---

## 🚀 Setup & Running

1. **Install prerequisites:** Python 3.10+, `ffmpeg` & `ffprobe` on `PATH` (optional `aria2c` for 16-stream downloads).
2. **Install Python dependencies:**
   ```bash
   pip install -r requirements.txt
   playwright install chromium
   ```
3. **Configure environment:**
   ```bash
   copy .env.example .env
   ```
   Fill in `BOT_TOKEN`, `API_ID`, `API_HASH` (and optional `OWNER_ID`, `ADMIN_IDS`, `USER_SESSION_STRING`, `DUMP_CHANNEL_ID`).
4. **Launch:**
   ```bash
   python bot.py
   ```

---

## 🧪 Testing & Security Checks

```bash
python check_leaks.py
python -m unittest discover -s tests
```
