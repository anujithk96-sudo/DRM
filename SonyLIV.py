"""SonyLIV-only link detection and quality-menu integration for the bot.

Actual media extraction/download is delegated to the bot's existing yt-dlp
process_download pipeline. DRM-protected streams are not bypassed.
"""

import asyncio
import html
import logging
import os
import re
from urllib.parse import urlparse

import yt_dlp
from pyrogram import filters, StopPropagation
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from youtube_formats import estimate_quality_size

logger = logging.getLogger(__name__)
SONYLIV_QUALITIES = (360, 480, 540, 720, 1080)


def is_sonyliv_url(url: str) -> bool:
    if not url:
        return False
    host = (urlparse(url).hostname or "").lower()
    return host == "sonyliv.com" or host.endswith(".sonyliv.com")


def parse_sonyliv_episode(title: str):
    raw = (title or "Video").strip()
    patterns = (
        r"(?i)(.*?)\s+S(\d{1,2})\s*E(\d{1,3})(?:[ ._-]+(.*))?$",
        r"(?i)(.*?)\s+Season\s*(\d{1,2})\s+Episode\s*(\d{1,3})(?:[ ._-]+(.*))?$",
        r"(?i)(.*?)\s+(\d{1,2})x(\d{1,3})(?:[ ._-]+(.*))?$",
    )
    for pattern in patterns:
        match = re.search(pattern, raw)
        if match:
            return (
                match.group(1).strip(" ._-"), int(match.group(2)),
                int(match.group(3)),
                (match.group(4) or f"Episode {match.group(3)}").strip(" ._-"),
            )
    return None, None, None, raw


def normalize_sonyliv_title(title: str, metadata=None):
    metadata = metadata or {}
    raw_title = str(title or metadata.get("title") or "Video").strip()
    series = (metadata.get("series") or metadata.get("series_title")
              or metadata.get("show") or metadata.get("show_name"))
    season = metadata.get("season_number") or metadata.get("season")
    episode = metadata.get("episode_number") or metadata.get("episode_num")
    parsed_series, parsed_season, parsed_episode, parsed_title = parse_sonyliv_episode(raw_title)
    season = season or parsed_season
    episode = episode or parsed_episode
    series = series or parsed_series
    if not season or not episode:
        return raw_title
    try:
        season, episode = int(season), int(episode)
    except (TypeError, ValueError):
        return raw_title
    episode_title = metadata.get("episode_title") or parsed_title or raw_title
    return f"{series or raw_title} S{season:02d}E{episode:02d} {episode_title}".strip()


def generate_sonyliv_filename(title: str, resolution: str, extension="mp4"):
    def clean(value):
        value = re.sub(r"[\\/:*?\"<>|\s.,()'\[\]-]+", ".", str(value or "Unknown"))
        return re.sub(r"[^A-Za-z0-9.]+", ".", value).strip(".") or "Unknown"
    quality = str(resolution or "best").upper()
    codec = "AAC" if quality == "AUDIO" else "AAC2.0.H.264"
    return f"{clean(title)}.{clean(quality)}.SONYLIV.WEB-DL.{codec}.{(extension or 'mp4').lstrip('.')}"


def build_sonyliv_caption(title: str, quality: str, size: int, format_size):
    series, season, episode, episode_title = parse_sonyliv_episode(title)
    if series and season and episode:
        return (
            f"🎬 **Serial Name:** {series}\n"
            f"📺 **Episode:** S{season:02d}E{episode:02d}\n"
            f"🎞 **Episode Title:** {episode_title}\n"
            f"📊 **Quality:** {quality}\n"
            f"📦 **Size:** {format_size(size)}\n"
            f"🌐 **Website:** SonyLIV"
        )
    return (
        f"🎬 **Title:** {title}\n"
        f"🎞 **Type:** Promo / Video\n"
        f"📊 **Quality:** {quality}\n"
        f"📦 **Size:** {format_size(size)}\n"
        f"🌐 **Website:** SonyLIV"
    )


def get_sonyliv_metadata(info: dict):
    title = info.get("title") or "Video"
    return {
        "title": normalize_sonyliv_title(title, info),
        "duration": info.get("duration") or 0,
        "thumbnail": info.get("thumbnail") or "",
        "description": (info.get("description") or "")[:300],
        "season": info.get("season_number"),
        "episode": info.get("episode_number"),
        "quality": f"{info.get('height')}p" if info.get("height") else "N/A",
    }


def _get_format_info(url):
    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "nocheckcertificate": True,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        return ydl.extract_info(url, download=False)


def _quality_keyboard(formats, duration):
    rows = []
    for height in SONYLIV_QUALITIES:
        candidates = [f for f in formats if f.get("height") == height
                      and f.get("vcodec") not in (None, "none")]
        if not candidates:
            continue
        size, exact = estimate_quality_size(
            formats, height, duration, can_merge=bool(__import__("shutil").which("ffmpeg"))
        )
        size_label = f" · {' ' if exact else '~'}{size / (1024 * 1024):.2f} MB" if size else " · Size N/A"
        rows.append([InlineKeyboardButton(
            f"📥 {height}p{size_label}", callback_data=f"ytdl_{height}"
        )])
    rows.append([InlineKeyboardButton("🎵 MP3 Audio", callback_data="ytdl_mp3")])
    return InlineKeyboardMarkup(rows), len(rows) > 1


def register_sonyliv_handlers(
    app, *, premium_check, user_links, user_names, user_thumbs,
    user_destinations, parse_options, destination_from_flags,
):
    """Register only SonyLIV URL handling; existing callback handles download."""

    @app.on_message(
        filters.regex(r"(?i)https?://(?:[A-Za-z0-9-]+\.)*sonyliv\.com(?:[/:?#\s]|$)") & (filters.group | filters.private),
        group=0,
    )
    async def sonyliv_link_handler(client, message):
        user = message.from_user
        if not user or user.is_bot:
            return
        raw_text = (message.text or message.caption or "").strip()
        url_match = re.search(r"https?://[^\s<>]+", raw_text)
        if not url_match:
            return
        url = url_match.group(0).rstrip(".,;:!?)\\]}")
        if not is_sonyliv_url(url):
            return
        if not premium_check(user.id):
            await message.reply_text(
                "🔒 **You haven't subscribed yet.**\n\n"
                "Check /plan and contact the owner to get a subscription."
            )
            raise StopPropagation

        cleaned, custom_name, custom_thumb = parse_options(raw_text)
        destination, _, _ = destination_from_flags(raw_text, user.id)
        user_links[user.id] = url
        user_names[user.id] = custom_name
        user_thumbs[user.id] = custom_thumb
        user_destinations[user.id] = destination

        status = await message.reply_text(
            "⏳ **SonyLIV link detected!**\nFetching available video qualities...",
            quote=True,
        )
        try:
            info = await asyncio.to_thread(_get_format_info, url)
            formats = info.get("formats") or []
            playable = [f for f in formats if f.get("vcodec") not in (None, "none")]
            if not playable:
                raise RuntimeError(
                    "SonyLIV did not provide a downloadable video format. "
                    "The title may be DRM-protected, subscription-restricted, or unavailable."
                )
            metadata = get_sonyliv_metadata(info)
            if not custom_name:
                user_names[user.id] = metadata["title"]
            keyboard, has_video_quality = _quality_keyboard(formats, info.get("duration"))
            if not has_video_quality:
                raise RuntimeError("No supported video qualities (360p–1080p) were returned by SonyLIV.")
            title = html.escape(metadata["title"])
            caption = f"🎬 <b>{title}</b>\n\n👇 <b>Select your preferred quality:</b>\n🌐 <b>Website:</b> SonyLIV"
            thumbnail = metadata.get("thumbnail")
            if thumbnail:
                try:
                    await message.reply_photo(
                        photo=thumbnail, caption=caption,
                        reply_markup=keyboard, parse_mode="html",
                    )
                    await status.delete()
                except Exception:
                    await status.edit_text(caption, reply_markup=keyboard, parse_mode="html")
            else:
                await status.edit_text(caption, reply_markup=keyboard, parse_mode="html")
        except Exception as exc:
            logger.exception("SonyLIV format extraction failed")
            await status.edit_text(
                "❌ **SonyLIV format extraction failed.**\n\n"
                f"`{str(exc)[:1200]}`\n\n"
                "Only formats SonyLIV makes available to yt-dlp can be downloaded. "
                "DRM-protected streams cannot be downloaded by this integration."
            )
        raise StopPropagation
