import asyncio
import html
import logging
import os
import re
import shutil
import subprocess
import time
import urllib.request
from urllib.parse import urlparse

import requests
import yt_dlp
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from gofile_uploading import GoFileUploader
from google_drive_uploading import GoogleDriveUploader

logger = logging.getLogger(__name__)

SONYLIV_USER_URLS = {}
SONYLIV_CANCEL_REQUESTS = set()
SONYLIV_ACTIVE_TASKS = set()
SONYLIV_QUALITIES = [280, 360, 480, 540, 720, 1080]
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")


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


def format_bitrate(bytes_per_sec: float) -> str:
    bps = max(0.0, float(bytes_per_sec or 0.0))
    mbps = (bps * 8) / 1_000_000
    if mbps >= 1.0:
        return f"{mbps:.2f} Mbps ({format_size(int(bps))}/s)"
    kbps = (bps * 8) / 1_000
    return f"{kbps:.0f} kbps ({format_size(int(bps))}/s)"


def build_progress_bar(pct: float, length: int = 12) -> str:
    pct = max(0.0, min(100.0, float(pct or 0.0)))
    filled = int(round((pct / 100.0) * length))
    return "█" * filled + "░" * (length - filled)


def is_sonyliv_url(url: str) -> bool:
    """Check whether the given URL belongs to SonyLIV."""
    host = (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    return host.endswith("sonyliv.com")


def get_source_tag(url: str) -> str:
    """Return SONYLIV tag for SonyLIV URLs."""
    return "SONYLIV"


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
    """Build a stable Series SxxExx Episode Title from extractor metadata and SonyLIV URL slugs."""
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

    if "sonyliv.com" in (url or "").lower():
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
    """Build a release-style filename while preserving real SonyLIV episode/promo titles."""
    def clean(value):
        value = re.sub(r"[\s\-_.,():'\[\]]+", ".", str(value or "Unknown"))
        return re.sub(r"[^A-Za-z0-9.]+", ".", value).strip(".") or "Unknown"

    res = str(resolution or "best")
    if res == "best":
        res = "1080p"
    if res in ("audio", "mp3"):
        res = "MP3.AUDIO"
    source = get_source_tag(url)
    codec = "MP3" if res == "MP3.AUDIO" else "AAC2.0.H.264"
    ext = (extension or "mp4").lstrip(".")

    if source == "SONYLIV":
        return f"{clean(title)}.{clean(res)}.SONYLIV.WEB-DL.{codec}-Shitij.{ext}"

    series, season, episode, episode_title = parse_episode_details(title)
    return f"{clean(series)}.S{season:02d}E{episode:02d}.{clean(episode_title)}.{clean(res)}.{source}.WEB-DL.{codec}-Shitij.{ext}"


def build_full_caption(title: str, quality: str, size: int, elapsed: float, url: str) -> str:
    source = get_source_tag(url)
    footer = (
        "\n\n**Provided by Anujith & Vishnu❤️**\n"
        "**@Allu_Otts**"
    )

    if source == "SONYLIV":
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
                f"🌐 **Website:** SonyLIV"
                + footer
            )

        return (
            f"🎬 **Title:** {raw_title}\n"
            f"🎞 **Type:** Promo Clip\n"
            f"📊 **Quality:** {quality}\n"
            f"📦 **Size:** {format_size(size)}\n"
            f"🌐 **Website:** SonyLIV"
            + footer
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
        + footer
    )


def build_sonyliv_format_string(quality: str) -> str:
    """Fallback format selector so yt-dlp does not fail when a specific format is absent."""
    q = str(quality or "best").strip().lower().rstrip("p")
    if q in ("mp3", "audio"):
        return "bestaudio/best"
    if q.isdigit():
        h = int(q)
        return f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/bestvideo+bestaudio/best"
    return "bestvideo+bestaudio/best"


def _resolve_downloaded_file(ydl, info, outtmpl_path):
    requested = info.get("requested_downloads") or []
    for item in requested:
        candidate = item.get("filepath") or item.get("_filename")
        if candidate and os.path.exists(candidate):
            return candidate
    candidate = info.get("_filename") or ydl.prepare_filename(info)
    if candidate and os.path.exists(candidate):
        return candidate
    stem = os.path.splitext(candidate or outtmpl_path)[0]
    for ext in (".mp3", ".mp4", ".mkv", ".webm", ".mov", ".m4a", ".opus"):
        if os.path.exists(stem + ext):
            return stem + ext
    return candidate


def _get_video_duration_and_dims(file_path: str, meta: dict = None):
    """Return (duration_sec, width, height) using metadata first, falling back to ffprobe."""
    meta = meta or {}
    duration = int(round(float(meta.get("duration") or 0)))
    width = int(meta.get("width") or 0)
    height = int(meta.get("height") or 0)

    if duration <= 0 or width <= 0 or height <= 0:
        try:
            cmd = [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height:format=duration",
                "-of",
                "default=noprint_wrappers=1",
                file_path,
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    if "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    v = v.strip()
                    if k == "duration" and duration <= 0:
                        try:
                            duration = int(round(float(v)))
                        except ValueError:
                            pass
                    elif k == "width" and width <= 0:
                        try:
                            width = int(float(v))
                        except ValueError:
                            pass
                    elif k == "height" and height <= 0:
                        try:
                            height = int(float(v))
                        except ValueError:
                            pass
        except Exception:
            pass

    return max(0, duration), max(0, width), max(0, height)


def _fit_jpeg_thumb(src_image_path: str, dst_jpeg_path: str) -> str:
    """Convert/scale image to Telegram-friendly JPEG (<=320px side, <200KB)."""
    try:
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            src_image_path,
            "-vf",
            "scale='if(gt(iw,ih),320,-2)':'if(gt(iw,ih),-2,320)'",
            "-q:v",
            "4",
            dst_jpeg_path,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        if res.returncode == 0 and os.path.exists(dst_jpeg_path) and os.path.getsize(dst_jpeg_path) > 0:
            return dst_jpeg_path
    except Exception:
        pass
    return None


def _prepare_video_thumbnail(file_path: str, meta: dict = None, duration_sec: int = 0, out_dir: str = "downloads"):
    """Prefer original thumbnail; if unavailable, extract a frame at ~10s from the video."""
    meta = meta or {}
    base_name = f"thumb_{os.getpid()}_{int(time.time() * 1000)}"
    raw_thumb = os.path.join(out_dir, f"{base_name}_raw")
    final_thumb = os.path.join(out_dir, f"{base_name}.jpg")

    thumb_urls = []
    if meta.get("thumbnail"):
        thumb_urls.append(meta["thumbnail"])
    thumbs_list = meta.get("thumbnails") or []
    if isinstance(thumbs_list, list):
        sorted_thumbs = sorted(
            [t for t in thumbs_list if isinstance(t, dict) and t.get("url")],
            key=lambda x: ((x.get("width") or 0) * (x.get("height") or 0)),
            reverse=True,
        )
        for t in sorted_thumbs:
            if t["url"] not in thumb_urls:
                thumb_urls.append(t["url"])

    for t_url in thumb_urls:
        try:
            req = urllib.request.Request(t_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp, open(raw_thumb, "wb") as out_f:
                out_f.write(resp.read())
            fitted = _fit_jpeg_thumb(raw_thumb, final_thumb)
            if fitted:
                return fitted
        except Exception:
            pass
        finally:
            if os.path.exists(raw_thumb):
                try:
                    os.remove(raw_thumb)
                except OSError:
                    pass

    seek_sec = 10
    if duration_sec > 0 and duration_sec <= 10:
        seek_sec = max(1, duration_sec // 2)

    try:
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            str(seek_sec),
            "-i",
            file_path,
            "-frames:v",
            "1",
            "-vf",
            "scale='if(gt(iw,ih),320,-2)':'if(gt(iw,ih),-2,320)'",
            "-q:v",
            "4",
            final_thumb,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
        if res.returncode == 0 and os.path.exists(final_thumb) and os.path.getsize(final_thumb) > 0:
            return final_thumb
    except Exception:
        pass

    return None


def _build_quality_keyboard():
    rows = []
    for i in range(0, len(SONYLIV_QUALITIES), 2):
        pair = SONYLIV_QUALITIES[i : i + 2]
        rows.append([
            InlineKeyboardButton(f"📹 {q}p", callback_data=f"sl_dl|{q}")
            for q in pair
        ])
    rows.append([
        InlineKeyboardButton("🎵 MP3 Audio", callback_data="sl_dl|mp3"),
        InlineKeyboardButton("🎬 Best Quality", callback_data="sl_dl|best"),
    ])
    return InlineKeyboardMarkup(rows)


def sanitize_filename(name_str: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", str(name_str or "")).strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:120] or "OTT_Video"


def _slug_to_dotted_title(slug: str) -> str:
    if not slug:
        return ""
    words = [w for w in re.split(r"[-_\s]+", slug.strip()) if w and not w.isdigit()]
    return ".".join(w.capitalize() for w in words)


def _format_season_episode_tag(season_num, episode_num) -> str:
    parts = []
    if season_num is not None and str(season_num).strip() != "":
        try:
            s_val = int(re.findall(r"\d+", str(season_num))[0])
            parts.append(f"S{s_val:02d}")
        except (ValueError, IndexError):
            pass

    if episode_num is not None and str(episode_num).strip() != "":
        try:
            e_val = int(re.findall(r"\d+", str(episode_num))[0])
            parts.append(f"E{e_val:02d}" if e_val < 100 else f"E{e_val}")
        except (ValueError, IndexError):
            pass

    return "".join(parts)


def extract_show_and_episode_from_url(url: str) -> dict:
    try:
        parsed = urlparse(url)
        segments = [seg for seg in (parsed.path or "").split("/") if seg]
        show_slug = ""
        episode_slug = ""

        if "shows" in segments:
            idx = segments.index("shows")
            if idx + 1 < len(segments) and not re.fullmatch(r"[\d\-]+", segments[idx + 1]):
                show_slug = segments[idx + 1]
            if (
                idx + 3 < len(segments)
                and segments[idx + 3].lower() != "watch"
                and not re.fullmatch(r"[\d\-]+", segments[idx + 3])
            ):
                episode_slug = segments[idx + 3]

        return {
            "show_name": _slug_to_dotted_title(show_slug),
            "episode_name": _slug_to_dotted_title(episode_slug),
        }
    except Exception:
        return {"show_name": "", "episode_name": ""}


def parse_season_episode_from_text(text: str) -> tuple:
    raw = text or ""
    season_num = None
    episode_num = None

    s_match = re.search(
        r"(?<![A-Za-z0-9_])(?:season|s)\s*0*(\d+)?(?![A-Za-z0-9_])",
        raw,
        flags=re.IGNORECASE,
    )
    if s_match:
        raw_s = s_match.group(1)
        season_num = 1 if (raw_s is None or raw_s == "" or int(raw_s) == 0) else int(raw_s)

    e_match = re.search(
        r"(?<![A-Za-z0-9_])(?:episode|ep|e)\s*0*(\d+)?(?![A-Za-z0-9_])",
        raw,
        flags=re.IGNORECASE,
    )
    if e_match:
        raw_e = e_match.group(1)
        episode_num = 1 if (raw_e is None or raw_e == "" or int(raw_e) == 0) else int(raw_e)

    return season_num, episode_num


def fetch_title_from_webpage(url: str):
    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Linux; Android 13; Pixel 7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Mobile Safari/537.36"
            )
        }
        resp = requests.get(url, headers=headers, timeout=8)
        if resp.status_code == 200 and resp.text:
            og_match = re.search(
                r'<meta[^>]+(?:property|name)=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
                resp.text,
                re.IGNORECASE,
            )
            if og_match:
                return html.unescape(og_match.group(1)).strip()
            title_match = re.search(
                r"<title[^>]*>(.*?)</title>", resp.text, re.IGNORECASE | re.DOTALL
            )
            if title_match:
                raw_t = re.sub(r"\s+", " ", html.unescape(title_match.group(1))).strip()
                raw_t = re.split(
                    r"\s*[|\-–—]\s*(?:SonyLIV|JioHotstar|Hotstar|ZEE5|Sun NXT)\b",
                    raw_t,
                    maxsplit=1,
                )[0].strip()
                if raw_t:
                    return raw_t
    except Exception:
        pass
    return None


def extract_serial_name_from_url(url: str) -> str:
    url_parts = extract_show_and_episode_from_url(url)
    if url_parts["show_name"]:
        return url_parts["show_name"].replace(".", " ")
    return "OTT_Video"


def parse_jio_delivery_flags(text: str, default_destination: str = "telegram"):
    raw = text or ""
    has_gofile = bool(re.search(r"(?:^|\s)-go(?=\s|$)", raw, flags=re.IGNORECASE))
    has_gdrive = bool(re.search(r"(?:^|\s)-gd(?=\s|$)", raw, flags=re.IGNORECASE))
    if has_gdrive:
        destination = "gdrive"
    elif has_gofile:
        destination = "gofile"
    else:
        destination = default_destination if default_destination in {"telegram", "gdrive", "gofile"} else "telegram"
    cleaned = re.sub(r"(?:^|\s)-go(?=\s|$)", " ", raw, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?:^|\s)-gd(?=\s|$)", " ", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip(), destination


def get_progress_bar(percentage):
    clean_pct_str = clean_ansi(percentage).replace("%", "").strip()
    match = re.search(r"(\d+(?:\.\d+)?)", clean_pct_str)
    try:
        pct = float(match.group(1)) if match else 0.0
    except Exception:
        pct = 0.0
    pct = max(0.0, min(100.0, pct))
    completed = 10 if pct >= 100.0 else int(pct // 10)
    completed = max(0, min(10, completed))
    remaining = 10 - completed
    return ("█" * completed) + ("░" * remaining)


def get_upload_progress_hook(client, message, user_id, title="Uploading to Telegram"):
    last_update_time = 0
    start_time = time.time()

    def progress_callback(current, total):
        nonlocal last_update_time
        if user_id in SONYLIV_CANCEL_REQUESTS:
            raise Exception("Task cancelled by user.")
        current_time = time.time()
        is_done = bool(total and total > 0 and current >= total)
        if is_done or (current_time - last_update_time >= 2.5):
            pct = (current / total * 100.0) if total and total > 0 else 0.0
            pct = max(0.0, min(100.0, pct))
            percentage_str = f"{pct:.1f}%"
            bar = get_progress_bar(percentage_str)

            elapsed = max(current_time - start_time, 0.001)
            speed_bps = current / elapsed
            if speed_bps >= 1024 * 1024:
                speed_str = f"{speed_bps / (1024 * 1024):.2f} MB/s"
            elif speed_bps >= 1024:
                speed_str = f"{speed_bps / 1024:.1f} KB/s"
            else:
                speed_str = f"{speed_bps:.0f} B/s"

            if is_done:
                eta_str = "00:00"
            elif speed_bps > 0 and total and total > current:
                rem_sec = int((total - current) / speed_bps)
                mins, secs = divmod(rem_sec, 60)
                hours, mins = divmod(mins, 60)
                eta_str = f"{hours:02d}:{mins:02d}:{secs:02d}" if hours else f"{mins:02d}:{secs:02d}"
            else:
                eta_str = "N/A"

            cancel_keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("✖️ Cancel Task", callback_data=f"sl_cancel_{user_id}")]
            ])
            text = (
                f"📤 <b>{html.escape(title)}...</b>\n\n"
                f"<code>[{bar}]</code> <b>{html.escape(percentage_str)}</b>\n"
                f"🚀 <b>Speed:</b> <code>{html.escape(speed_str)}</code>\n"
                f"⏱️ <b>ETA:</b> <code>{html.escape(eta_str)}</code>"
            )
            try:
                asyncio.run_coroutine_threadsafe(
                    message.edit_text(
                        text,
                        reply_markup=cancel_keyboard,
                        parse_mode=ParseMode.HTML,
                    ),
                    client.loop,
                )
            except Exception:
                pass
            last_update_time = current_time

    return progress_callback


def get_user_sonyliv_settings(settings_provider, user_id: int) -> dict:
    if callable(settings_provider):
        try:
            prefs = settings_provider(user_id)
            if isinstance(prefs, dict):
                return prefs
        except Exception:
            logger.exception("SonyLIV: failed to read settings for user %s", user_id)
    return {}


def is_sonyliv_task_limit_reached(user_id: int, admin_ids=None) -> bool:
    admins = set(admin_ids or [])
    return user_id not in admins and user_id in SONYLIV_ACTIVE_TASKS


def reserve_sonyliv_task(user_id: int, admin_ids=None):
    admins = set(admin_ids or [])
    if user_id not in admins:
        SONYLIV_ACTIVE_TASKS.add(user_id)


def release_sonyliv_task(user_id: int):
    SONYLIV_ACTIVE_TASKS.discard(user_id)
    SONYLIV_CANCEL_REQUESTS.discard(user_id)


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
    """Register SonyLIV URL and download handlers."""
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
        & filters.regex(r"https?://[^\s]*sonyliv\.com[^\s]*")
        & ~filters.command(["start", "help", "settings", "cancel", "status"])
    )
    async def handle_sonyliv_url(client, message):
        user_id = message.from_user.id
        raw_text = message.text or ""
        prefs = get_user_sonyliv_settings(settings_provider, user_id)
        default_dest = prefs.get("destination", "telegram")
        cleaned_text, destination = parse_jio_delivery_flags(raw_text, default_dest)
        url_match = re.search(r"https?://[^\s]*sonyliv\.com[^\s]*", cleaned_text or raw_text)
        if not url_match:
            return
        url = url_match.group(0).rstrip(".,)")
        status_msg = await message.reply_text("⏳ Fetching SonyLIV video info...")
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
                info.get("title") or "SonyLIV Video", url=url, metadata=info
            )
            SONYLIV_USER_URLS[user_id] = {
                "url": url,
                "title": norm_title,
                "info": info,
                "destination": destination,
            }
            await status_msg.edit_text(
                f"🎬 <b>{html.escape(norm_title)}</b>\n\n👇 <b>Select quality:</b>",
                reply_markup=_build_quality_keyboard(),
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            await status_msg.edit_text(
                f"❌ Could not fetch SonyLIV info: <code>{html.escape(clean_ansi(exc)[:500])}</code>",
                parse_mode=ParseMode.HTML,
            )

    @app.on_callback_query(filters.regex(r"^sl_dl\|"))
    async def download_sonyliv_callback(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        quality = callback_query.data.split("|")[1]
        data = SONYLIV_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the SonyLIV URL again.", show_alert=True)
            return
        if is_sonyliv_task_limit_reached(user_id, admin_ids):
            await callback_query.answer("⚠️ A SonyLIV task is already running.", show_alert=True)
            return

        reserve_sonyliv_task(user_id, admin_ids)
        start_ts = time.time()
        url = data["url"]
        norm_title = data["title"]
        info_meta = data.get("info") or {}
        os.makedirs("downloads", exist_ok=True)
        outtmpl_path = "downloads/%(title)s.%(ext)s"
        file_path = None
        thumb_path = None
        loop = asyncio.get_running_loop()

        try:
            await callback_query.message.delete()
        except Exception:
            pass

        cancel_keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("✖️ Cancel Task", callback_data=f"sl_cancel_{user_id}")]
        ])
        quality_label = "MP3 Audio" if str(quality).lower() in ("mp3", "audio") else str(quality)
        status_msg = await client.send_message(
            chat_id=callback_query.message.chat.id,
            text=f"⏳ Starting SonyLIV download ({html.escape(quality_label)})...",
            reply_markup=cancel_keyboard,
            parse_mode=ParseMode.HTML,
        )

        last_edit_ts = [0.0]

        async def _safe_edit(text_val: str, reply_markup=cancel_keyboard):
            try:
                await status_msg.edit_text(text_val, reply_markup=reply_markup, parse_mode=ParseMode.HTML)
            except Exception:
                pass

        def _dl_progress_hook(d: dict):
            if user_id in SONYLIV_CANCEL_REQUESTS:
                raise RuntimeError("Download cancelled by user.")
            status = d.get("status")
            now = time.time()
            if status == "downloading":
                if now - last_edit_ts[0] < 2.0:
                    return
                last_edit_ts[0] = now
                downloaded = d.get("downloaded_bytes") or 0
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                speed = d.get("speed") or 0.0
                eta = d.get("eta")
                pct = (downloaded / total * 100.0) if total > 0 else 0.0
                bar = build_progress_bar(pct)
                eta_str = format_duration(int(eta)) if eta is not None else "N/A"
                msg_text = (
                    f"⬇️ <b>Downloading SonyLIV ({html.escape(quality_label)})...</b>\n"
                    f"<code>[{bar}] {pct:.1f}%</code>\n"
                    f"📦 <b>Size:</b> {format_size(downloaded)} / {format_size(total) if total else 'Unknown'}\n"
                    f"🚀 <b>Bitrate / Speed:</b> {html.escape(format_bitrate(speed))}\n"
                    f"⏳ <b>ETA:</b> {eta_str}"
                )
                asyncio.run_coroutine_threadsafe(_safe_edit(msg_text), loop)
            elif status == "finished":
                msg_text = (
                    f"⚙️ <b>Processing downloaded file ({html.escape(quality_label)})...</b>\n"
                    f"<code>[████████████] 100.0%</code>"
                )
                asyncio.run_coroutine_threadsafe(_safe_edit(msg_text), loop)

        up_state = {"last_ts": 0.0, "last_bytes": 0}

        async def _upload_progress(current: int, total: int):
            if user_id in SONYLIV_CANCEL_REQUESTS:
                raise RuntimeError("Upload cancelled by user.")
            now = time.time()
            if now - up_state["last_ts"] < 2.0 and current < total:
                return
            dt = max(0.001, now - up_state["last_ts"]) if up_state["last_ts"] else max(0.001, now - start_ts)
            delta_bytes = max(0, current - up_state["last_bytes"]) if up_state["last_ts"] else current
            speed = delta_bytes / dt
            up_state["last_ts"] = now
            up_state["last_bytes"] = current
            pct = (current / total * 100.0) if total > 0 else 0.0
            bar = build_progress_bar(pct)
            msg_text = (
                f"⬆️ <b>Uploading to Telegram ({html.escape(quality_label)})...</b>\n"
                f"<code>[{bar}] {pct:.1f}%</code>\n"
                f"📦 <b>Uploaded:</b> {format_size(current)} / {format_size(total) if total else 'Unknown'}\n"
                f"📡 <b>Upload Bitrate / Speed:</b> {html.escape(format_bitrate(speed))}"
            )
            await _safe_edit(msg_text)

        try:
            is_audio = str(quality).lower() in ("mp3", "audio")
            opts = {
                "format": build_sonyliv_format_string(quality),
                "outtmpl": outtmpl_path,
                "noplaylist": True,
                "nocheckcertificate": True,
                "progress_hooks": [_dl_progress_hook],
            }
            if is_audio:
                opts["postprocessors"] = [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "mp3",
                        "preferredquality": "192",
                    }
                ]

            def run_dl():
                with yt_dlp.YoutubeDL(opts) as ydl:
                    inf = ydl.extract_info(url, download=True)
                    return _resolve_downloaded_file(ydl, inf, outtmpl_path), inf

            downloaded_file, dl_info = await asyncio.to_thread(run_dl)
            if not downloaded_file or not os.path.exists(downloaded_file):
                raise RuntimeError("Downloaded file not found.")

            prefs = get_user_sonyliv_settings(settings_provider, user_id)
            if not is_audio:
                wanted_format = str(prefs.get("format") or "").lower()
                if wanted_format in {"mp4", "mkv"} and os.path.splitext(downloaded_file)[1].lower() != "." + wanted_format:
                    ffmpeg = shutil.which("ffmpeg")
                    if ffmpeg:
                        converted = os.path.splitext(downloaded_file)[0] + "." + wanted_format
                        command = [
                            ffmpeg, "-y", "-i", downloaded_file,
                            "-map", "0:v:0", "-map", "0:a?", "-sn", "-c", "copy",
                        ]
                        if wanted_format == "mp4":
                            command += ["-movflags", "+faststart"]
                        command += [converted]
                        result = await asyncio.to_thread(
                            subprocess.run, command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
                        )
                        if result.returncode == 0 and os.path.isfile(converted) and os.path.getsize(converted) > 0:
                            os.remove(downloaded_file)
                            downloaded_file = converted

            ext = os.path.splitext(downloaded_file)[1].lstrip(".") or ("mp3" if is_audio else "mp4")
            final_title = normalize_media_title(
                (dl_info or {}).get("title") or norm_title,
                url=url,
                metadata=dl_info or info_meta,
            )
            styled_name = generate_stylish_filename(final_title, quality, extension=ext, url=url)
            release_tag = str(prefs.get("release_tag") or "").strip()
            if release_tag:
                stem_part, ext_part = os.path.splitext(styled_name)
                safe_tag = sanitize_filename(release_tag).replace(" ", ".")
                if safe_tag and not stem_part.endswith("." + safe_tag):
                    styled_name = f"{stem_part}.{safe_tag}{ext_part}"

            final_path = os.path.join("downloads", styled_name)
            if os.path.abspath(downloaded_file) != os.path.abspath(final_path):
                if os.path.exists(final_path):
                    os.remove(final_path)
                os.rename(downloaded_file, final_path)
            file_path = final_path

            size_bytes = os.path.getsize(file_path)
            elapsed = time.time() - start_ts
            caption = build_full_caption(final_title, quality_label, size_bytes, elapsed, url)

            destination = data.get("destination") or prefs.get("destination", "telegram")
            sent_msg = None
            if destination == "gdrive":
                await GoogleDriveUploader.upload_and_reply(
                    status_msg, file_path, log_channel_id=database_channel_id, source_url=url
                )
            elif destination == "gofile":
                await GoFileUploader.upload_and_reply(
                    status_msg, file_path, log_channel_id=database_channel_id
                )
            else:
                if is_audio:
                    sent_msg = await client.send_audio(
                        chat_id=callback_query.message.chat.id,
                        audio=file_path,
                        file_name=styled_name,
                        caption=caption,
                        progress=_upload_progress,
                    )
                else:
                    merged_meta = dict(info_meta)
                    merged_meta.update(dl_info or {})
                    video_duration, video_width, video_height = await asyncio.to_thread(
                        _get_video_duration_and_dims, file_path, merged_meta
                    )
                    custom_thumb = prefs.get("thumbnail")
                    if custom_thumb and os.path.isfile(custom_thumb):
                        thumb_path = _fit_jpeg_thumb(custom_thumb, os.path.join("downloads", f"custom_thumb_{user_id}_{int(time.time())}.jpg"))
                    if not thumb_path:
                        thumb_path = await asyncio.to_thread(
                            _prepare_video_thumbnail, file_path, merged_meta, video_duration, "downloads"
                        )
                    send_kwargs = {
                        "chat_id": callback_query.message.chat.id,
                        "video": file_path,
                        "file_name": styled_name,
                        "caption": caption,
                        "progress": _upload_progress,
                    }
                    if video_duration > 0:
                        send_kwargs["duration"] = video_duration
                    if video_width > 0:
                        send_kwargs["width"] = video_width
                    if video_height > 0:
                        send_kwargs["height"] = video_height
                    if thumb_path and os.path.exists(thumb_path):
                        send_kwargs["thumb"] = thumb_path

                    sent_msg = await client.send_video(**send_kwargs)

            if sent_msg and database_channel_id:
                try:
                    await sent_msg.copy(chat_id=database_channel_id)
                except Exception:
                    logger.exception("SonyLIV: failed to copy to database channel")
            await status_msg.delete()
        except Exception as exc:
            await status_msg.edit_text(
                f"❌ SonyLIV download failed: <code>{html.escape(clean_ansi(exc)[:600])}</code>",
                parse_mode=ParseMode.HTML,
            )
        finally:
            release_sonyliv_task(user_id)
            if thumb_path and os.path.exists(thumb_path):
                try:
                    os.remove(thumb_path)
                except OSError:
                    pass
            if file_path and os.path.exists(file_path):
                try:
                    os.remove(file_path)
                except OSError:
                    pass
