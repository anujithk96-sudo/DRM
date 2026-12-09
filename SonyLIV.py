import asyncio
import html
import logging
import os
import re
import time
from urllib.parse import urlparse

import yt_dlp
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)

SONYLIV_USER_URLS = {}
SONYLIV_CANCEL_REQUESTS = set()
SONYLIV_ACTIVE_TASKS = set()
SONYLIV_QUALITIES = [360, 480, 720, 1080]
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")

MANORAMAMAX_URL_PATTERN = r"https?://(?:[a-zA-Z0-9-]+\.)*manoramamax\.com[^\s]*"


def clean_ansi(text_val) -> str:
    return ANSI_ESCAPE_RE.sub("", str(text_val or "")).strip()


def format_size(size_bytes: int) -> str:
    size_bytes = max(0, int(size_bytes or 0))
    if size_bytes >= 1024 ** 3:
        return f"{size_bytes / (1024 ** 3):.2f} GB"
    if size_bytes >= 1024 ** 2:
        return f"{size_bytes / (1024 ** 2):.2f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes} B"


def format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds or 0))
    mins, secs = divmod(seconds, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def is_sonyliv_url(url: str) -> bool:
    """Check whether the given URL belongs to ManoramaMAX (kept name for compatibility)."""
    host = (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    return host == "manoramamax.com" or host.endswith(".manoramamax.com")


def get_source_tag(url: str) -> str:
    """Return MANORAMAMAX tag for ManoramaMAX URLs."""
    return "MANORAMAMAX"


def parse_episode_details(title: str):
    """Best-effort SxxExx / season-episode parser from a media title."""
    raw = (title or "Video").strip()
    patterns = [
        r"(?i)(?:^|[ ._\-])S(\d{1,2})[ ._\-]*E(\d{1,3})(?:[ ._\-]+(.*))?$",
        r"(?i)(?:^|[ ._\-])Season[ ._\-]*(\d{1,2})[ ._\-]+Episode[ ._\-]*(\d{1,3})(?:[ ._\-]+(.*))?$",
        r"(?i)(?:^|[ ._\-])(\d{1,2})x(\d{1,3})(?:[ ._\-]+(.*))?$",
    ]
    season = episode = None
    ep_title = raw
    for pat in patterns:
        m = re.search(pat, raw)
        if m:
            season, episode = int(m.group(1)), int(m.group(2))
            ep_title = (m.group(3) or "Episode").strip(" ._-:") or "Episode"
            break
    if season is None:
        m = re.search(r"(?i)(?:season|s)[ ._-]*(\d{1,2})", raw)
        season = int(m.group(1)) if m else 1
    if episode is None:
        m = re.search(r"(?i)(?:episode|ep|e)[ ._-]*(\d{1,3})", raw)
        episode = int(m.group(1)) if m else 1
    series = re.sub(
        r"(?i)[ ._-]*(?:S\d{1,2}[ ._\-]*E\d{1,3}|Season[ ._\-]*\d{1,2}[ ._\-]*Episode[ ._\-]*\d{1,3}|\d{1,2}x\d{1,3}).*$",
        "",
        raw,
    ).strip(" ._-")
    if not series:
        series = raw
    return series or "Unknown Serial", season, episode, ep_title


def normalize_media_title(title: str, url: str = "", metadata: dict = None) -> str:
    """Build a stable Series SxxExx Episode Title from extractor metadata and ManoramaMAX URLs."""
    metadata = metadata or {}
    raw_title = str(title or metadata.get("title") or "Video").strip()
    series = (
        metadata.get("series")
        or metadata.get("series_title")
        or metadata.get("show")
        or metadata.get("show_name")
    )
    season = metadata.get("season_number") or metadata.get("season")
    episode = metadata.get("episode_number") or metadata.get("episode_num")
    episode_title = metadata.get("episode") or raw_title

    if isinstance(episode_title, (int, float)):
        episode_title = raw_title

    if is_sonyliv_url(url):
        has_explicit_episode = bool(
            season
            and episode
            or re.search(
                r"(?i)(?:\bS\d{1,2}\s*E\d{1,3}\b|\bSeason\s*\d+\s+Episode\s*\d+\b|\b\d{1,2}x\d{1,3}\b)",
                raw_title,
            )
        )
        if not has_explicit_episode:
            return raw_title

    parsed_series, parsed_season, parsed_episode, parsed_title = parse_episode_details(raw_title)
    if not season:
        season = parsed_season
    if not episode:
        episode = parsed_episode
    if not series:
        series = parsed_series
    if not episode_title or episode_title == raw_title:
        episode_title = parsed_title

    try:
        season = max(1, int(season or 1))
    except (TypeError, ValueError):
        season = 1
    try:
        episode = max(1, int(episode or 1))
    except (TypeError, ValueError):
        episode = 1

    return f"{series} S{season:02d}E{episode:02d} {episode_title}".strip()


def generate_stylish_filename(title: str, resolution: str, extension: str = "mp4", url: str = "") -> str:
    """Build a release-style filename while preserving real ManoramaMAX episode/promo titles."""
    def clean(value):
        value = re.sub(r"[\s\-_.,():'\[\]]+", ".", str(value or "Unknown"))
        return re.sub(r"[^A-Za-z0-9.]+", ".", value).strip(".") or "Unknown"

    res = str(resolution or "best")
    if res == "best":
        res = "1080p"
    if res == "audio":
        res = "AUDIO"
    source = get_source_tag(url)
    codec = "AAC" if res == "AUDIO" else "AAC2.0.H.264"
    ext = (extension or "mp4").lstrip(".")

    if source == "MANORAMAMAX":
        return f"{clean(title)}.{clean(res)}.MANORAMAMAX.WEB-DL.{codec}-MANORAMAMAX.{ext}"

    series, season, episode, episode_title = parse_episode_details(title)
    return f"{clean(series)}.S{season:02d}E{episode:02d}.{clean(episode_title)}.{clean(res)}.{source}.WEB-DL.{codec}-MANORAMAMAX.{ext}"


def build_full_caption(title: str, quality: str, size: int, elapsed: float, url: str) -> str:
    source = get_source_tag(url)

    if source == "MANORAMAMAX":
        raw_title = (title or "Video").strip()

        episode_patterns = [
            r"(?i)^(.*?)\s+S(\d{1,2})\s*E(\d{1,3})(?:[ ._-]+(.*))?$",
            r"(?i)^(.*?)\s+Season\s*(\d{1,2})\s+Episode\s*(\d{1,3})(?:[ ._-]+(.*))?$",
            r"(?i)^(.*?)\s+(\d{1,2})x(\d{1,3})(?:[ ._-]+(.*))?$",
        ]
        match = None
        for pattern in episode_patterns:
            match = re.search(pattern, raw_title)
            if match:
                break

        if match:
            series_name = match.group(1).strip(" ._-") or raw_title
            season_no = int(match.group(2))
            episode_no = int(match.group(3))
            episode_name = (match.group(4) or f"Episode {episode_no}").replace(".", " ").strip(" ._-")
            if not episode_name:
                episode_name = f"Episode {episode_no}"

            return (
                f"🎬 **Serial Name:** {series_name}\n"
                f"📺 **Episode:** S{season_no:02d}E{episode_no:02d} - {episode_name}\n"
                f"📊 **Quality:** {quality}\n"
                f"📦 **Size:** {format_size(size)}\n"
                f"🌐 **Website:** ManoramaMAX"
            )

        return (
            f"🎬 **Title:** {raw_title}\n"
            f"🎞 **Type:** Promo Clip\n"
            f"📊 **Quality:** {quality}\n"
            f"📦 **Size:** {format_size(size)}\n"
            f"🌐 **Website:** ManoramaMAX"
        )

    series, season, episode, episode_title = parse_episode_details(title)
    return (
        f"🎬 **Serial Name:** {series}\n"
        f"📺 **Episode Title:** {episode_title}\n"
        f"📊 **Quality:** {quality}\n"
        f"📦 **Size:** {format_size(size)}\n"
        f"📚 **Season:** {season}\n"
        f"🎞 **Episode:** {episode}\n"
        f"🌐 **Website:** {source}\n"
        f"⏱ **Time Taken:** {format_duration(int(elapsed))}"
    )


def build_sonyliv_format_string(quality: str) -> str:
    """Fallback format selector so yt-dlp does not fail when a specific format is absent."""
    q = str(quality or "best").strip().lower().rstrip("p")
    if q.isdigit():
        h = int(q)
        return f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/bestvideo+bestaudio/best"
    return "bestvideo+bestaudio/best"


def _resolve_downloaded_file(ydl, info, outtmpl_path):
    skip_exts = {".part", ".ytdl", ".temp", ".tmp"}
    requested = info.get("requested_downloads") or []
    for item in requested:
        candidate = item.get("filepath") or item.get("_filename")
        if candidate and os.path.exists(candidate) and os.path.splitext(candidate)[1].lower() not in skip_exts:
            return candidate
    candidate = info.get("_filename") or ydl.prepare_filename(info)
    if candidate and os.path.exists(candidate) and os.path.splitext(candidate)[1].lower() not in skip_exts:
        return candidate
    stem = os.path.splitext(candidate or outtmpl_path)[0]
    for ext in (".mp4", ".mkv", ".webm", ".mov", ".m4a", ".mp3"):
        if os.path.exists(stem + ext):
            return stem + ext
    if os.path.isdir("downloads"):
        files = [
            os.path.join("downloads", f)
            for f in os.listdir("downloads")
            if os.path.isfile(os.path.join("downloads", f))
            and os.path.splitext(f)[1].lower() not in skip_exts
        ]
        if files:
            files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
            return files[0]
    return candidate


def _build_quality_keyboard():
    rows = []
    for i in range(0, len(SONYLIV_QUALITIES), 2):
        pair = SONYLIV_QUALITIES[i : i + 2]
        rows.append([
            InlineKeyboardButton(f"📹 {q}p", callback_data=f"sl_dl|{q}")
            for q in pair
        ])
    rows.append([InlineKeyboardButton("🎬 Best Quality", callback_data="sl_dl|best")])
    return InlineKeyboardMarkup(rows)


def register_sonyliv_handlers(
    app: Client,
    premium_check=None,
    admin_ids=None,
    settings_provider=None,
    database_channel_id=None,
    log_channel_id=None,
    user_links=None,
    **kwargs,
):
    """Register ManoramaMAX URL and download handlers (handler name kept for compatibility)."""
    admin_ids = set(admin_ids or [])
    if isinstance(user_links, dict):
        SONYLIV_USER_URLS.update(user_links)

    @app.on_callback_query(filters.regex(r"^sl_cancel_"))
    async def cancel_sonyliv_task(client, callback_query: CallbackQuery):
        uid = callback_query.from_user.id
        target_uid = int(callback_query.data.split("_")[2])
        if uid == target_uid or uid in admin_ids:
            SONYLIV_CANCEL_REQUESTS.add(target_uid)
            await callback_query.answer("⚠️ Cancellation requested...", show_alert=True)
        else:
            await callback_query.answer("❌ Not authorized.", show_alert=True)

    @app.on_message(
        filters.private
        & filters.regex(MANORAMAMAX_URL_PATTERN)
        & ~filters.command(["start", "help", "settings", "cancel", "status"])
    )
    async def handle_sonyliv_url(client, message):
        user_id = message.from_user.id
        url_match = re.search(MANORAMAMAX_URL_PATTERN, message.text or "")
        if not url_match:
            return
        url = url_match.group(0).rstrip(".,)")
        status_msg = await message.reply_text("⏳ Fetching ManoramaMAX video info...")
        try:
            opts = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "noplaylist": True,
                "nocheckcertificate": True,
            }

            def extract():
                with yt_dlp.YoutubeDL(opts) as ydl:
                    return ydl.extract_info(url, download=False)

            info = await asyncio.to_thread(extract)
            norm_title = normalize_media_title(
                info.get("title") or "ManoramaMAX Video", url=url, metadata=info
            )
            SONYLIV_USER_URLS[user_id] = {
                "url": url,
                "title": norm_title,
                "info": info,
            }
            await status_msg.edit_text(
                f"🎬 <b>{html.escape(norm_title)}</b>\n\n👇 <b>Select quality:</b>",
                reply_markup=_build_quality_keyboard(),
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            await status_msg.edit_text(
                f"❌ Could not fetch ManoramaMAX info: <code>{html.escape(clean_ansi(exc)[:500])}</code>",
                parse_mode=ParseMode.HTML,
            )

    @app.on_callback_query(filters.regex(r"^sl_dl\|"))
    async def download_sonyliv_callback(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        quality = callback_query.data.split("|")[1]
        data = SONYLIV_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the ManoramaMAX URL again.", show_alert=True)
            return
        if user_id in SONYLIV_ACTIVE_TASKS and user_id not in admin_ids:
            await callback_query.answer("⚠️ A ManoramaMAX task is already running.", show_alert=True)
            return

        SONYLIV_ACTIVE_TASKS.add(user_id)
        start_ts = time.time()
        url = data["url"]
        norm_title = data["title"]
        info_meta = data.get("info") or {}
        os.makedirs("downloads", exist_ok=True)
        outtmpl_path = "downloads/%(title)s.%(ext)s"
        file_path = None

        try:
            await callback_query.message.delete()
        except Exception:
            pass

        status_msg = await client.send_message(
            chat_id=callback_query.message.chat.id,
            text=f"⏳ Downloading ManoramaMAX ({html.escape(str(quality))})...",
            parse_mode=ParseMode.HTML,
        )

        try:
            opts = {
                "format": build_sonyliv_format_string(quality),
                "outtmpl": outtmpl_path,
                "noplaylist": True,
                "nocheckcertificate": True,
            }

            def run_dl():
                with yt_dlp.YoutubeDL(opts) as ydl:
                    inf = ydl.extract_info(url, download=True)
                    return _resolve_downloaded_file(ydl, inf, outtmpl_path), inf

            downloaded_file, dl_info = await asyncio.to_thread(run_dl)
            if not downloaded_file or not os.path.exists(downloaded_file):
                raise RuntimeError("Downloaded file not found.")

            ext = os.path.splitext(downloaded_file)[1].lstrip(".") or "mp4"
            final_title = normalize_media_title(
                (dl_info or {}).get("title") or norm_title,
                url=url,
                metadata=dl_info or info_meta,
            )
            styled_name = generate_stylish_filename(final_title, quality, extension=ext, url=url)
            final_path = os.path.join("downloads", styled_name)
            if os.path.abspath(downloaded_file) != os.path.abspath(final_path):
                if os.path.exists(final_path):
                    os.remove(final_path)
                os.rename(downloaded_file, final_path)
            file_path = final_path

            size_bytes = os.path.getsize(file_path)
            elapsed = time.time() - start_ts
            caption = build_full_caption(final_title, str(quality), size_bytes, elapsed, url)

            sent_msg = await client.send_video(
                chat_id=callback_query.message.chat.id,
                video=file_path,
                file_name=styled_name,
                caption=caption,
            )
            if sent_msg and database_channel_id:
                try:
                    await sent_msg.copy(chat_id=database_channel_id)
                except Exception:
                    logger.exception("MANORAMAMAX: failed to copy to database channel")
            await status_msg.delete()
        except Exception as exc:
            await status_msg.edit_text(
                f"❌ ManoramaMAX download failed: <code>{html.escape(clean_ansi(exc)[:600])}</code>",
                parse_mode=ParseMode.HTML,
            )
        finally:
            SONYLIV_ACTIVE_TASKS.discard(user_id)
            SONYLIV_CANCEL_REQUESTS.discard(user_id)
            if file_path and os.path.exists(file_path):
                try:
                    os.remove(file_path)
                except OSError:
                    pass
