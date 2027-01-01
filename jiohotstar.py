

# Telegram custom animated emoji support for HTML-formatted messages.
import re
_CUSTOM_EMOJI_IDS = {
    '🛡': '5197288647275071607',
    '✅': '5895231943955451762',
    '❌': '5465665476971471368',
    '🚫': '5872829476143894491',
    '⚡️': '5431449001532594346',
    '⌛': '5386367538735104399',
    '🔴': '5852753450382659113',
    '🔍': '5231012545799666522',
    '⛔️': '5370675038200541160',
    '#⃣': '5800835941543186089',
    '🔖': '5222444124698853913',
    '📢': '5771695636411847302',
    'ℹ️': '5334544901428229844',
    '🎬': '5375464961822695044',
    '🛜': '5839354140261619193',
    '😊': '5402549639771596623',
    '🔜': '5440621591387980068',
    '🗃': '5967456680940671207',
    '📥': '5443127283898405358',
    '📤': '5445355530111437729',
    '📷': '5890744068203352126',
    '⏱': '5382194935057372936',
}
_CUSTOM_EMOJI_PATTERN = re.compile("|".join(re.escape(item) for item in sorted(_CUSTOM_EMOJI_IDS, key=len, reverse=True)))

def custom_emoji_text(value):
    if not isinstance(value, str):
        return value
    return _CUSTOM_EMOJI_PATTERN.sub(
        lambda match: f'<tg-emoji emoji-id="{_CUSTOM_EMOJI_IDS[match.group(0)]}">{match.group(0)}</tg-emoji>',
        value,
    )

import asyncio
import html
import logging
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta
from urllib.parse import urlparse

import requests
import yt_dlp
from hachoir.metadata import extractMetadata
from hachoir.parser import createParser
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from gofile_uploading import GoFileUploader
from google_drive_uploading import GoogleDriveUploader

logger = logging.getLogger(__name__)

# ജിയോ ഹോസ്റ്റാർ പ്രീമിയം ആക്സസ് ഉള്ള യൂസർമാരുടെ IDs ഉം ആക്ടീവ് ടാസ്കുകളും
JIO_PREMIUM_USERS = set()
ACTIVE_JIO_TASKS = set()

USER_URLS = {}
USER_THUMBNAILS = {}
CANCEL_REQUESTS = set()

ORDERED_QUALITIES = [240, 360, 480, 576, 720, 1080, 1440, 2160]
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")


def clean_ansi(text_val) -> str:
    return ANSI_ESCAPE_RE.sub("", str(text_val or "")).strip()


def format_quality_label(q: int) -> str:
    if q == 1440:
        return "📹 1440p (2K)"
    if q == 2160:
        return "📹 2160p (4K)"
    return f"📹 {q}p"


def build_ascending_quality_buttons():
    rows = []
    for i in range(0, len(ORDERED_QUALITIES), 2):
        pair = ORDERED_QUALITIES[i : i + 2]
        rows.append([
            InlineKeyboardButton(format_quality_label(q), callback_data=f"dl|video|{q}")
            for q in pair
        ])
    rows.append([InlineKeyboardButton("🎵 Extract MP3 Audio", callback_data="dl|audio|mp3|all")])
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
    """
    Hotstar URL-ൽ നിന്ന് ഷോയുടെ പേരും എപ്പിസോഡ് പേരും കണ്ടെത്തുന്നു.
    ഉദാ: /shows/<show-slug>/<show-id>/<episode-slug>/<episode-id>/watch
    """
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
    """
    S, S0, S01, S1, Season 1 തുടങ്ങിയ സീസൺ രൂപങ്ങളും
    E, Episode, Episode 10, E108 തുടങ്ങിയ എപ്പിസോഡ് രൂപങ്ങളും തിരിച്ചറിയുന്നു.
    """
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


def resolve_hotstar_title_metadata(
    info=None, url="", web_title=None, season_num=None, episode_num=None
):
    """Resolve series/movie/episode naming from yt-dlp metadata and URL hints."""
    info = info or {}
    url_parts = extract_show_and_episode_from_url(url)

    s_num = season_num
    if s_num is None:
        s_num = info.get("season_number") or info.get("season")

    e_num = episode_num
    if e_num is None:
        e_num = info.get("episode_number") or info.get("episode_id")

    title_text = " ".join(str(info.get(k) or "") for k in ("title", "episode", "display_id"))
    parsed_s, parsed_e = parse_season_episode_from_text(title_text)
    if s_num is None:
        s_num = parsed_s
    if e_num is None:
        e_num = parsed_e

    series = (
        info.get("series")
        or info.get("show")
        or info.get("series_title")
        or url_parts.get("show_name")
        or ""
    )
    episode_title = (
        info.get("episode")
        or info.get("episode_title")
        or url_parts.get("episode_name")
        or ""
    )
    main_title = info.get("title") or web_title or episode_title or series or "OTT_Video"

    if series:
        return {
            "kind": "series",
            "series": str(series).replace(".", " ").strip(),
            "episode_title": str(episode_title).replace(".", " ").strip(),
            "title": str(series).replace(".", " ").strip(),
            "season_num": s_num,
            "episode_num": e_num,
        }

    year = info.get("release_year")
    if not year:
        release_date = info.get("release_date") or info.get("upload_date")
        if release_date and re.match(r"^\d{4}", str(release_date)):
            year = str(release_date)[:4]
    return {
        "kind": "movie",
        "series": "",
        "episode_title": "",
        "title": str(main_title).strip(),
        "year": str(year) if year else "",
        "season_num": s_num,
        "episode_num": e_num,
    }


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
                    r"\s*[|\-–—]\s*(?:JioHotstar|Hotstar|ZEE5|Sun NXT)\b",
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


def build_hotstar_output_name(
    original_filename,
    custom_name,
    quality,
    audio_tag,
    info=None,
    url="",
    web_title=None,
    season_num=None,
    episode_num=None,
):
    directory = os.path.dirname(original_filename) or "downloads"
    extension = os.path.splitext(original_filename)[1] or ".mp4"
    info = info or {}
    resolved = resolve_hotstar_title_metadata(
        info=info,
        url=url,
        web_title=web_title,
        season_num=season_num,
        episode_num=episode_num,
    )
    se_tag = _format_season_episode_tag(
        resolved.get("season_num"), resolved.get("episode_num")
    )

    if custom_name:
        base = os.path.basename(custom_name.strip())
        if os.path.splitext(base)[1].lower() in {".mp4", ".mkv", ".webm", ".mov", ".mp3", ".m4a"}:
            base = os.path.splitext(base)[0]
        base = sanitize_filename(base).replace(" ", ".")
        if se_tag and se_tag.lower() not in base.lower():
            base = f"{base}.{se_tag}"
    elif resolved.get("kind") == "series":
        chunks = [sanitize_filename(resolved.get("series") or "OTT_Series").replace(" ", ".")]
        if se_tag:
            chunks.append(se_tag)
        episode_title = resolved.get("episode_title") or ""
        if episode_title:
            clean_episode = sanitize_filename(episode_title).replace(" ", ".")
            if clean_episode.lower() not in chunks[0].lower():
                chunks.append(clean_episode)
        base = ".".join(chunks)
    else:
        movie_title = sanitize_filename(resolved.get("title") or "OTT_Video").replace(" ", ".")
        year = resolved.get("year")
        base = f"{movie_title}.({year})" if year and year not in movie_title else movie_title

    if not base:
        base = "OTT_Video"

    q_str = str(quality).rstrip("p")
    suffix = f".{q_str}p.HS.WEB-DL.{audio_tag}"
    if not base.lower().endswith(suffix.lower()):
        base += suffix
    final_base = re.sub(r"\.{2,}", ".", base).strip(".")
    return os.path.join(directory, final_base + extension)


def get_video_duration(file_path):
    try:
        parser = createParser(file_path)
        if parser:
            metadata = extractMetadata(parser)
            if metadata and metadata.has("duration"):
                return int(metadata.get("duration").seconds)
    except Exception:
        pass
    return 0


def download_youtube_thumbnail(thumbnail_url, user_id):
    os.makedirs("thumbnails", exist_ok=True)
    thumb_path = f"thumbnails/yt_{user_id}.jpg"
    try:
        response = requests.get(thumbnail_url, timeout=10)
        if response.status_code == 200:
            with open(thumb_path, "wb") as f:
                f.write(response.content)
            if os.path.exists(thumb_path) and os.path.getsize(thumb_path) > 0:
                converted_thumb = f"thumbnails/thumb_{user_id}.jpg"
                result = subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-i",
                        thumb_path,
                        "-vf",
                        "scale=320:320:force_original_aspect_ratio=decrease",
                        "-q:v",
                        "5",
                        converted_thumb,
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                if os.path.exists(thumb_path):
                    os.remove(thumb_path)
                if result.returncode == 0 and os.path.exists(converted_thumb):
                    return converted_thumb
                elif os.path.exists(thumb_path):
                    return thumb_path
    except Exception as e:
        logger.error(f"Error downloading thumbnail: {e}")
    return None


def generate_thumbnail(video_path, user_id):
    os.makedirs("thumbnails", exist_ok=True)
    thumb_path = f"thumbnails/auto_{user_id}.jpg"
    try:
        cmd = [
            "ffmpeg",
            "-ss",
            "00:00:05",
            "-i",
            video_path,
            "-vframes",
            "1",
            "-q:v",
            "2",
            thumb_path,
            "-y",
        ]
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if os.path.exists(thumb_path) and os.path.getsize(thumb_path) > 0:
            return thumb_path
    except Exception as e:
        logger.error(f"Error generating thumbnail: {e}")
    return None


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


def get_progress_hook(client, message, user_id, title="Downloading"):
    last_update_time = 0

    def progress_hook(d):
        nonlocal last_update_time
        if user_id in CANCEL_REQUESTS:
            raise Exception("Task cancelled by user.")
        status = d.get("status")
        if status in ("downloading", "finished"):
            current_time = time.time()
            if status == "finished" or (current_time - last_update_time >= 2.5):
                raw_pct = "100.0%" if status == "finished" else d.get("_percent_str", "0%")
                percentage = clean_ansi(raw_pct) or ("100.0%" if status == "finished" else "0%")
                speed = clean_ansi(d.get("_speed_str", "N/A")) or "N/A"
                eta = clean_ansi(d.get("_eta_str", "00:00" if status == "finished" else "N/A")) or "N/A"
                bar = get_progress_bar(percentage)
                cancel_keyboard = InlineKeyboardMarkup([
                    [InlineKeyboardButton("✖️ Cancel Task", callback_data=f"cancel_dl_{user_id}")]
                ])
                text = (
                    f"📥 <b>{html.escape(title)}...</b>\n\n"
                    f"<code>[{bar}]</code> <b>{html.escape(percentage)}</b>\n"
                    f"🚀 <b>Speed:</b> <code>{html.escape(speed)}</code>\n"
                    f"⏱️ <b>ETA:</b> <code>{html.escape(eta)}</code>"
                )
                try:
                    asyncio.run_coroutine_threadsafe(
                        message.edit_text(
                            custom_emoji_text(text),
                            reply_markup=cancel_keyboard,
                            parse_mode=ParseMode.HTML,
                        ),
                        client.loop,
                    )
                except Exception:
                    pass
                last_update_time = current_time

    return progress_hook


def get_upload_progress_hook(client, message, user_id, title="Uploading to Telegram"):
    last_update_time = 0
    start_time = time.time()

    def progress_callback(current, total):
        nonlocal last_update_time
        if user_id in CANCEL_REQUESTS:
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
                [InlineKeyboardButton("✖️ Cancel Task", callback_data=f"cancel_dl_{user_id}")]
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
                        custom_emoji_text(text),
                        reply_markup=cancel_keyboard,
                        parse_mode=ParseMode.HTML,
                    ),
                    client.loop,
                )
            except Exception:
                pass
            last_update_time = current_time

    return progress_callback


def _resolve_downloaded_file(ydl, info, outtmpl_path):
    requested = info.get("requested_downloads") or []
    if requested:
        for item in requested:
            candidate = item.get("filepath") or item.get("_filename")
            if candidate and os.path.exists(candidate):
                return candidate
    candidate = info.get("_filename") or ydl.prepare_filename(info)
    if candidate and os.path.exists(candidate):
        return candidate
    stem = os.path.splitext(candidate or outtmpl_path)[0]
    for ext in (".mp4", ".mkv", ".webm", ".mov", ".m4a", ".mp3"):
        if os.path.exists(stem + ext):
            return stem + ext
    return candidate


def _resolve_cookie_file():
    cookie_file_path = os.getenv("JIOHOTSTAR_COOKIES")
    if cookie_file_path and os.path.isfile(cookie_file_path):
        return cookie_file_path
    if os.path.isfile("cookies.txt"):
        return "cookies.txt"
    return None


def _apply_optional_ydl_extras(opts: dict):
    cookie_path = _resolve_cookie_file()
    if cookie_path:
        opts["cookiefile"] = cookie_path
    proxy = os.getenv("JIOHOTSTAR_PROXY", "").strip()
    if proxy:
        opts["proxy"] = proxy


async def _apply_user_format_and_tag(filename: str, prefs: dict) -> str:
    wanted_format = str(prefs.get("format") or "").lower()
    if wanted_format in {"mp4", "mkv"} and os.path.splitext(filename)[1].lower() != "." + wanted_format:
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            converted = os.path.splitext(filename)[0] + "." + wanted_format
            command = [
                ffmpeg,
                "-y",
                "-i",
                filename,
                "-map",
                "0:v:0",
                "-map",
                "0:a?",
                "-sn",
                "-c",
                "copy",
            ]
            if wanted_format == "mp4":
                command += ["-movflags", "+faststart"]
            command += [converted]
            result = await asyncio.to_thread(
                subprocess.run,
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            if result.returncode == 0 and os.path.isfile(converted) and os.path.getsize(converted) > 0:
                os.remove(filename)
                filename = converted
            else:
                logger.warning(
                    "JioHotstar format remux failed; keeping original: %s",
                    (result.stderr or "")[-500:],
                )

    release_tag = str(prefs.get("release_tag") or "").strip()
    if release_tag:
        stem, extension = os.path.splitext(filename)
        safe_tag = re.sub(r'[\\/:*?"<>|]+', "_", release_tag).strip(" .")
        if safe_tag and not os.path.basename(stem).endswith(safe_tag):
            tagged = stem + "." + safe_tag + extension
            if not os.path.exists(tagged):
                os.rename(filename, tagged)
                filename = tagged
    return filename


def parse_jio_delivery_flags(text: str, default_destination: str = "telegram"):
    """Use -gd/-go when present; otherwise honor the user's Settings choice."""
    raw = text or ""
    has_gofile = bool(re.search(r"(?:^|\s)-go(?=\s|$)", raw, flags=re.IGNORECASE))
    has_gdrive = bool(re.search(r"(?:^|\s)-gd(?=\s|$)", raw, flags=re.IGNORECASE))
    if has_gdrive:
        destination = "gdrive"
    elif has_gofile:
        destination = "gofile"
    else:
        destination = (
            default_destination
            if default_destination in {"telegram", "gdrive", "gofile"}
            else "telegram"
        )
    cleaned = re.sub(r"(?:^|\s)-go(?=\s|$)", " ", raw, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?:^|\s)-gd(?=\s|$)", " ", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip(), destination


def register_jiohotstar_handlers(
    app: Client,
    premium_check=None,
    admin_ids=None,
    settings_provider=None,
    database_channel_id=None,
    log_channel_id=None,
):
    """Register JioHotstar handlers with the bot's shared subscription system."""
    premium_check = premium_check or (lambda _user_id: False)
    admin_ids = set(admin_ids or [])
    target_log_channel = log_channel_id or -1004441596603

    def is_admin(user_id):
        return user_id in admin_ids

    def has_jio_access(user_id):
        try:
            return is_admin(user_id) or user_id in JIO_PREMIUM_USERS or bool(premium_check(user_id))
        except Exception:
            logger.exception("Could not verify premium status for user %s", user_id)
            return False

    def task_limit_reached(user_id):
        return not is_admin(user_id) and user_id in ACTIVE_JIO_TASKS

    def reserve_task(user_id):
        if not is_admin(user_id):
            ACTIVE_JIO_TASKS.add(user_id)

    async def _get_user_display_name(client, uid: int) -> str:
        try:
            u = await client.get_users(uid)
            if u:
                full_name = " ".join(p for p in [u.first_name, u.last_name] if p).strip()
                if full_name:
                    return html.escape(full_name)
        except Exception:
            pass
        return str(uid)

    @app.on_message(filters.command("addjiopremium") & filters.private)
    async def add_jio_premium(client, message):
        if not is_admin(message.from_user.id):
            await message.reply_text("⛔ Only admins can grant JioHotstar access.")
            return
        args = message.command[1:]
        if not args:
            await message.reply_text("❌ Usage: /addjiopremium <user_id> [days]")
            return

        try:
            target_id = int(args[0])
            days = int(args[1]) if len(args) > 1 else 1
            if days <= 0:
                await message.reply_text("❌ Days must be greater than 0.")
                return

            JIO_PREMIUM_USERS.add(target_id)
            now_dt = datetime.now()
            exp_dt = now_dt + timedelta(days=days)
            day_word = "day" if days == 1 else "days"
            user_label = await _get_user_display_name(client, target_id)

            await message.reply_text(
                custom_emoji_text(f"✅ Successfully added user <code>{target_id}</code> to JioHotstar Premium access for <b>{days} {day_word}</b>."),
                parse_mode=ParseMode.HTML,
            )

            premium_card = (
                "#Added_Premium\n\n"
                f"👤 USER : {user_label}\n"
                f"⚡ USER ID : {target_id}\n"
                f"⏰ PREMIUM ACCESS : {days} {day_word}\n\n"
                f"⏳ JOINING DATE : {now_dt.strftime('%d-%m-%Y')}\n"
                f"🕒 JOINING TIME : {now_dt.strftime('%I:%M:%S %p')}\n\n"
                f"⏳ EXPIRY DATE : {exp_dt.strftime('%d-%m-%Y')}\n"
                f"🕒 EXPIRY TIME : {exp_dt.strftime('%I:%M:%S %p')}"
            )

            try:
                dm_text = f"🎉 <b>JioHotstar Premium Activated!</b>\n\n{premium_card}"
                await client.send_message(custom_emoji_text(target_id), dm_text, parse_mode=ParseMode.HTML)
            except Exception:
                logger.warning("JioHotstar: could not send DM to user %s", target_id)

            try:
                await client.send_message(custom_emoji_text(target_log_channel), premium_card, parse_mode=ParseMode.HTML)
            except Exception:
                logger.exception("JioHotstar: failed to send #Added_Premium log")
        except ValueError:
            await message.reply_text("❌ Invalid User ID or days format.")

    @app.on_message(filters.command("removejiopremium") & filters.private)
    async def remove_jio_premium(client, message):
        if not is_admin(message.from_user.id):
            await message.reply_text("⛔ Only admins can remove JioHotstar access.")
            return
        args = message.command[1:]
        if not args:
            await message.reply_text("❌ Usage: /removejiopremium <user_id>")
            return

        try:
            target_id = int(args[0])
            JIO_PREMIUM_USERS.discard(target_id)
            now_dt = datetime.now()
            user_label = await _get_user_display_name(client, target_id)

            await message.reply_text(
                custom_emoji_text(f"✅ Successfully removed user <code>{target_id}</code> from JioHotstar Premium access."),
                parse_mode=ParseMode.HTML,
            )

            removed_card = (
                "#Removed_Premium\n\n"
                f"👤 USER : {user_label}\n"
                f"⚡ USER ID : {target_id}\n\n"
                f"⏳ REMOVED DATE : {now_dt.strftime('%d-%m-%Y')}\n"
                f"🕒 REMOVED TIME : {now_dt.strftime('%I:%M:%S %p')}"
            )

            try:
                dm_text = f"⚠️ <b>JioHotstar Premium Removed!</b>\n\n{removed_card}"
                await client.send_message(custom_emoji_text(target_id), dm_text, parse_mode=ParseMode.HTML)
            except Exception:
                logger.warning("JioHotstar: could not send DM to user %s", target_id)

            try:
                await client.send_message(custom_emoji_text(target_log_channel), removed_card, parse_mode=ParseMode.HTML)
            except Exception:
                logger.exception("JioHotstar: failed to send #Removed_Premium log")
        except ValueError:
            await message.reply_text("❌ Invalid User ID format.")

    @app.on_callback_query(filters.regex("^cancel_dl_"))
    async def cancel_task_callback(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        target_user_id = int(callback_query.data.split("_")[2])
        if user_id == target_user_id:
            CANCEL_REQUESTS.add(target_user_id)
            await callback_query.answer("⚠️ Task cancellation requested...", show_alert=True)
        else:
            await callback_query.answer(
                "❌ You are not authorized to cancel this task!", show_alert=True
            )

    @app.on_message(
        filters.private
        & filters.regex(r"https?://[^\s]*(?:hotstar\.com|jiocinema\.com|jiohotstar\.com)")
        & ~filters.command([
            "start",
            "help",
            "platforms",
            "rip",
            "status",
            "cancel",
            "addjiopremium",
            "removejiopremium",
        ])
    )
    async def handle_user_inputs(client, message):
        user_id = message.from_user.id
        text = message.text.strip() if message.text else ""
        user_prefs = (settings_provider(user_id) or {}) if settings_provider else {}
        default_destination = user_prefs.get("destination", "telegram")
        cleaned_text, destination = parse_jio_delivery_flags(text, default_destination)
        url_match = re.search(r"https?://[^\s]+", cleaned_text)
        extracted_url = url_match.group(0) if url_match else cleaned_text

        if any(p in extracted_url for p in ["hotstar.com", "jiocinema.com", "jiohotstar.com"]):
            if not has_jio_access(user_id):
                await message.reply_text(
                    "🔒 You haven't subscribed yet.\n\n"
                    "Check /plan and contact the owner to get a subscription."
                )
                return

            if task_limit_reached(user_id):
                await message.reply_text(
                    "⚠️ Task Limit Reached! You can download only one JioHotstar video at a time. "
                    "Please wait for your current task to finish."
                )
                return

            name_match = re.search(
                r"(?:^|\s)-n(?:\s+|=)(.+?)(?=\s+(?:(?:season|s)\b|(?:episode|ep|e)\b)|$)",
                cleaned_text,
                flags=re.IGNORECASE,
            )
            url = url_match.group(0).rstrip(".,)") if url_match else cleaned_text.strip()
            custom_name = name_match.group(1).strip() if name_match else None
            if custom_name:
                custom_name = re.sub(r"\s+", " ", custom_name).strip()

            remainder_for_se = cleaned_text.replace(url, "", 1)
            if name_match:
                remainder_for_se = remainder_for_se.replace(name_match.group(0), " ", 1)
            season_num, episode_num = parse_season_episode_from_text(remainder_for_se)

            status_msg = await message.reply_text(
                "⏳ Fetching video info, thumbnail & auto-detecting audio languages..."
            )

            try:
                ydl_opts = {
                    "quiet": True,
                    "no_warnings": True,
                    "skip_download": True,
                    "noplaylist": True,
                    "nocheckcertificate": True,
                }
                _apply_optional_ydl_extras(ydl_opts)

                def extract_info_fast():
                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                        return ydl.extract_info(url, download=False)

                info = await asyncio.to_thread(extract_info_fast)
                web_title = await asyncio.to_thread(fetch_title_from_webpage, url)
                title_meta = resolve_hotstar_title_metadata(
                    info=info,
                    url=url,
                    web_title=web_title,
                    season_num=season_num,
                    episode_num=episode_num,
                )
                season_num = title_meta.get("season_num")
                episode_num = title_meta.get("episode_num")
                title = title_meta.get("series") or title_meta.get("title") or "OTT Video"
                thumbnail_url = info.get("thumbnail")
                if not thumbnail_url and "thumbnails" in info:
                    thumbnails = info.get("thumbnails", [])
                    if thumbnails:
                        thumbnail_url = thumbnails[-1].get("url")

                formats = info.get("formats", [])
                extracted_langs = set()
                for f in formats:
                    lang = f.get("language")
                    if lang and lang.strip():
                        extracted_langs.add(lang.lower())

                if not extracted_langs:
                    detected_langs = ["mal", "tam", "hin", "eng", "tel", "kan"]
                else:
                    detected_langs = list(extracted_langs)

                try:
                    if log_channel_id:
                        await client.send_message(
                            custom_emoji_text(log_channel_id),
                            f"🔗 <b>JioHotstar Link Submitted</b>\n👤 {html.escape(message.from_user.first_name or 'User')} "
                            f"(<code>{user_id}</code>)\n{html.escape(url)}",
                            parse_mode=ParseMode.HTML,
                        )
                except Exception:
                    logger.exception("JioHotstar: failed to log submitted link")

                USER_URLS[user_id] = {
                    "url": url,
                    "custom_name": custom_name,
                    "season_num": season_num,
                    "episode_num": episode_num,
                    "languages": detected_langs,
                    "selected_langs": [],
                    "destination": destination,
                    "info": info,
                    "web_title": web_title,
                }

                yt_thumb_path = None
                if thumbnail_url:
                    yt_thumb_path = await asyncio.to_thread(
                        download_youtube_thumbnail, thumbnail_url, user_id
                    )
                if yt_thumb_path:
                    USER_THUMBNAILS[f"yt_{user_id}"] = yt_thumb_path

                keyboard_markup = build_ascending_quality_buttons()
                caption_text = (
                    f"🎬 <b>{html.escape(str(title))}</b>\n\n"
                    f"✅ <b>Auto-detected Audio Languages:</b> {', '.join([l.upper() for l in detected_langs])}\n\n"
                    f"👇 <b>Select your preferred quality:</b>"
                )

                if thumbnail_url:
                    try:
                        await message.reply_photo(
                            photo=thumbnail_url,
                            caption=custom_emoji_text(caption_text),
                            reply_markup=keyboard_markup,
                            parse_mode=ParseMode.HTML,
                        )
                        await status_msg.delete()
                        return
                    except Exception:
                        pass

                await status_msg.edit_text(
                    custom_emoji_text(caption_text),
                    reply_markup=keyboard_markup,
                    parse_mode=ParseMode.HTML,
                )

            except Exception as e:
                logger.exception("Info extraction error: %s", e)
                await status_msg.edit_text(
                    custom_emoji_text(f"❌ Could not fetch video info.\n\nReason: <code>{html.escape(clean_ansi(e)[:500])}</code>"),
                    parse_mode=ParseMode.HTML,
                )
        else:
            return

    @app.on_callback_query(filters.regex(r"^back_to_quality$"))
    async def back_to_quality(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        user_data = USER_URLS.get(user_id)
        if not user_data:
            await callback_query.answer("Session expired. Send the link again.", show_alert=True)
            return
        await callback_query.message.edit_reply_markup(
            reply_markup=build_ascending_quality_buttons()
        )
        await callback_query.answer()

    @app.on_callback_query(filters.regex(r"^dl\|video\|"))
    async def select_audio_languages(client, callback_query: CallbackQuery):
        if not has_jio_access(callback_query.from_user.id):
            await callback_query.answer(
                "🔒 You haven't subscribed yet. Check /plan and contact the owner.",
                show_alert=True,
            )
            return
        data_parts = callback_query.data.split("|")
        quality = data_parts[2]

        user_id = callback_query.from_user.id
        user_data = USER_URLS.get(user_id)

        if not user_data:
            await callback_query.message.edit_text("❌ Link expired. Please send the link again.")
            return

        user_data["quality"] = quality
        detected_langs = user_data.get("languages", ["mal", "tam", "hin", "eng", "tel", "kan"])
        selected_langs = user_data.get("selected_langs", [])

        audio_buttons = []
        for lang in detected_langs:
            lang_name = lang.upper()
            is_selected = lang in selected_langs
            checkbox = "✅ " if is_selected else "☑️ "
            audio_buttons.append([
                InlineKeyboardButton(
                    f"{checkbox}{lang_name} Audio", callback_data=f"toggle_lang|{quality}|{lang}"
                )
            ])

        audio_buttons.append([
            InlineKeyboardButton(
                "🚀 Start Download with Selected", callback_data=f"dl_final_multi|{quality}"
            )
        ])
        audio_buttons.append([
            InlineKeyboardButton(
                "🌐 Download All Audio (Multi-Audio)", callback_data=f"dl_final|{quality}|all"
            )
        ])
        audio_buttons.append([
            InlineKeyboardButton("🔙 Back to Quality", callback_data="back_to_quality")
        ])

        await callback_query.message.edit_reply_markup(
            reply_markup=InlineKeyboardMarkup(audio_buttons)
        )
        await callback_query.answer("Select audio language(s):")

    @app.on_callback_query(filters.regex(r"^toggle_lang\|"))
    async def toggle_language_selection(client, callback_query: CallbackQuery):
        data_parts = callback_query.data.split("|")
        quality = data_parts[1]
        lang = data_parts[2]

        user_id = callback_query.from_user.id
        user_data = USER_URLS.get(user_id)
        if not user_data:
            await callback_query.answer("❌ Session expired!", show_alert=True)
            return

        if "selected_langs" not in user_data:
            user_data["selected_langs"] = []

        if lang in user_data["selected_langs"]:
            user_data["selected_langs"].remove(lang)
            await callback_query.answer(f"Removed {lang.upper()} audio")
        else:
            user_data["selected_langs"].append(lang)
            await callback_query.answer(f"Selected {lang.upper()} audio ✅")

        detected_langs = user_data.get("languages", [])
        selected_langs = user_data["selected_langs"]

        audio_buttons = []
        for l in detected_langs:
            lang_name = l.upper()
            is_selected = l in selected_langs
            checkbox = "✅ " if is_selected else "☑️ "
            audio_buttons.append([
                InlineKeyboardButton(
                    f"{checkbox}{lang_name} Audio", callback_data=f"toggle_lang|{quality}|{l}"
                )
            ])

        audio_buttons.append([
            InlineKeyboardButton(
                "🚀 Start Download with Selected", callback_data=f"dl_final_multi|{quality}"
            )
        ])
        audio_buttons.append([
            InlineKeyboardButton(
                "🌐 Download All Audio (Multi-Audio)", callback_data=f"dl_final|{quality}|all"
            )
        ])
        audio_buttons.append([
            InlineKeyboardButton("🔙 Back to Quality", callback_data="back_to_quality")
        ])

        await callback_query.message.edit_reply_markup(
            reply_markup=InlineKeyboardMarkup(audio_buttons)
        )

    @app.on_callback_query(filters.regex(r"^dl\|audio\|mp3\|"))
    async def download_mp3_audio(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        if not has_jio_access(user_id):
            await callback_query.answer(
                "🔒 You haven't subscribed yet. Check /plan and contact the owner.",
                show_alert=True,
            )
            return
        user_data = USER_URLS.get(user_id)
        if not user_data:
            await callback_query.answer("Link expired. Send it again.", show_alert=True)
            return
        if task_limit_reached(user_id):
            await callback_query.answer(
                "⚠️ Task Limit Reached! Finish your current JioHotstar download before starting another.",
                show_alert=True,
            )
            return
        reserve_task(user_id)
        url = user_data["url"]
        custom_name = user_data.get("custom_name")
        season_num = user_data.get("season_num")
        episode_num = user_data.get("episode_num")
        info_meta = user_data.get("info") or {}
        web_title = user_data.get("web_title")
        status_msg = await callback_query.message.reply_text("⏳ Preparing MP3 audio download...")
        filename = None
        try:
            os.makedirs("downloads", exist_ok=True)
            outtmpl_path = "downloads/%(title)s.%(ext)s"
            opts = {
                "format": "bestaudio/best",
                "outtmpl": outtmpl_path,
                "noplaylist": True,
                "progress_hooks": [
                    get_progress_hook(client, status_msg, user_id, "Extracting MP3")
                ],
                "postprocessors": [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "mp3",
                        "preferredquality": "192",
                    }
                ],
            }
            _apply_optional_ydl_extras(opts)

            def do_download():
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=True)
                    prepared = _resolve_downloaded_file(ydl, info, outtmpl_path)
                    return prepared, info

            prepared_file, dl_info = await asyncio.to_thread(do_download)
            raw_mp3_path = os.path.splitext(prepared_file)[0] + ".mp3"
            if not os.path.isfile(raw_mp3_path):
                raise RuntimeError(
                    "MP3 output was not created. This stream may not provide a downloadable audio format."
                )

            final_mp3_path = build_hotstar_output_name(
                raw_mp3_path,
                custom_name,
                "AUDIO",
                "MP3",
                info=dl_info or info_meta,
                url=url,
                web_title=web_title,
                season_num=season_num,
                episode_num=episode_num,
            )
            if os.path.abspath(raw_mp3_path) != os.path.abspath(final_mp3_path):
                if os.path.exists(final_mp3_path):
                    os.remove(final_mp3_path)
                os.rename(raw_mp3_path, final_mp3_path)
            filename = final_mp3_path

            destination = user_data.get("destination", "telegram")
            sent_msg = None
            if destination == "gdrive":
                await GoogleDriveUploader.upload_and_reply(
                    status_msg, filename, log_channel_id=database_channel_id, source_url=url
                )
            elif destination == "gofile":
                await GoFileUploader.upload_and_reply(
                    status_msg, filename, log_channel_id=database_channel_id
                )
            else:
                await status_msg.edit_text("📤 Uploading MP3 to Telegram...")
                sent_msg = await client.send_audio(
                    chat_id=callback_query.message.chat.id,
                    audio=filename,
                    title=os.path.basename(filename),
                    caption=custom_emoji_text(f"🎵 <b>{html.escape(os.path.basename(filename))}</b>\n🎧 Format: <b>MP3</b>"),
                    parse_mode=ParseMode.HTML,
                    progress=get_upload_progress_hook(
                        client, status_msg, user_id, "Uploading MP3 to Telegram"
                    ),
                )
                try:
                    if sent_msg and database_channel_id:
                        await sent_msg.copy(chat_id=database_channel_id)
                except Exception:
                    logger.exception("JioHotstar MP3: failed to copy media to database channel")
            try:
                if log_channel_id:
                    size = os.path.getsize(filename) if filename and os.path.isfile(filename) else 0
                    await client.send_message(
                        custom_emoji_text(log_channel_id),
                        "📥 <b>New Download Completed!</b>\n\n"
                        f"👤 <b>User:</b> {html.escape(callback_query.from_user.first_name or 'User')} (<code>{user_id}</code>)\n"
                        f"🔗 <b>URL:</b> {html.escape(url)}\n"
                        f"📁 <b>File:</b> {html.escape(os.path.basename(filename))}\n"
                        f"📦 <b>Size:</b> {size / (1024 * 1024):.2f} MB\n🎵 <b>Format:</b> MP3",
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
            except Exception:
                logger.exception("JioHotstar MP3: failed to send completion log")
            await status_msg.delete()
        except Exception as exc:
            try:
                if log_channel_id:
                    await client.send_message(
                        custom_emoji_text(log_channel_id),
                        "⚠️ <b>JioHotstar MP3 Download Failed / Error Occurred!</b>\n\n"
                        f"👤 <b>User:</b> {html.escape(callback_query.from_user.first_name or 'User')} (<code>{user_id}</code>)\n"
                        f"🔗 <b>URL:</b> {html.escape(str(url or 'N/A'))}\n"
                        f"❗ <b>Error Details:</b> <code>{html.escape(clean_ansi(exc)[:2500])}</code>",
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
            except Exception:
                logger.exception("JioHotstar MP3: failed to send failure log")
            await status_msg.edit_text(
                custom_emoji_text(f"❌ MP3 download failed: {html.escape(clean_ansi(exc)[:700])}"),
                parse_mode=ParseMode.HTML,
            )
        finally:
            ACTIVE_JIO_TASKS.discard(user_id)
            if filename and os.path.isfile(filename):
                try:
                    os.remove(filename)
                except OSError:
                    pass
            CANCEL_REQUESTS.discard(user_id)

    @app.on_callback_query(filters.regex(r"^dl_final_multi\|"))
    async def download_multi_selected_media(client, callback_query: CallbackQuery):
        if not has_jio_access(callback_query.from_user.id):
            await callback_query.answer(
                "🔒 You haven't subscribed yet. Check /plan and contact the owner.",
                show_alert=True,
            )
            return
        data_parts = callback_query.data.split("|")
        quality = data_parts[1]

        user_id = callback_query.from_user.id

        if task_limit_reached(user_id):
            await callback_query.answer(
                "⚠️ Task Limit Reached! Finish your current JioHotstar download before starting another.",
                show_alert=True,
            )
            return
        reserve_task(user_id)

        user_data = USER_URLS.get(user_id)
        if not user_data:
            ACTIVE_JIO_TASKS.discard(user_id)
            await callback_query.message.edit_text("❌ Link expired. Please send the link again.")
            return

        selected_langs = user_data.get("selected_langs", [])
        if not selected_langs:
            ACTIVE_JIO_TASKS.discard(user_id)
            await callback_query.answer(
                "⚠️ Please select at least one language using checkboxes first!", show_alert=True
            )
            return

        url = user_data["url"]
        custom_name = user_data["custom_name"]
        season_num = user_data.get("season_num")
        episode_num = user_data.get("episode_num")
        info_meta = user_data.get("info") or {}
        web_title = user_data.get("web_title")

        try:
            await callback_query.message.delete()
        except Exception:
            pass

        cancel_keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("✖️ Cancel Task", callback_data=f"cancel_dl_{user_id}")]
        ])

        langs_str = ", ".join([l.upper() for l in selected_langs])
        status_msg = await client.send_message(
            chat_id=callback_query.message.chat.id,
            text=f"⏳ Initializing download for {quality}p (Selected Audios: {langs_str})... Please wait.",
            reply_markup=cancel_keyboard,
        )

        LANGUAGE_ALIASES = {
            "hin": {"hin", "hi", "hindi"},
            "tam": {"tam", "ta", "tamil"},
            "kan": {"kan", "kn", "kannada"},
            "mal": {"mal", "ml", "malayalam"},
            "tel": {"tel", "te", "telugu"},
            "eng": {"eng", "en", "english"},
        }

        def _lang_key(value):
            value = str(value or "").strip().lower().replace("_", "-")
            value = value.split("-")[0]
            for key, aliases in LANGUAGE_ALIASES.items():
                if value in aliases:
                    return key
            return value

        def _safe_number(value):
            try:
                return float(value)
            except (TypeError, ValueError):
                return 0.0

        selected_lang_keys = {_lang_key(lang) for lang in selected_langs}
        audio_progress = {lang: 0.0 for lang in selected_langs}
        audio_format_language = {}
        video_progress_box = [0.0]
        progress_last_update = [0.0]

        def multi_audio_progress_hook(d):
            if user_id in CANCEL_REQUESTS:
                raise Exception("Task cancelled by user.")
            if d.get("status") not in ("downloading", "finished"):
                return
            fmt_id = str((d.get("info_dict") or {}).get("format_id") or "")
            raw = 100.0 if d.get("status") == "finished" else (
                d.get("downloaded_bytes", 0)
                * 100.0
                / max(1, d.get("total_bytes") or d.get("total_bytes_estimate") or 1)
            )
            pct = max(0.0, min(100.0, float(raw)))
            lang = audio_format_language.get(fmt_id)
            if lang:
                audio_progress[lang] = max(audio_progress.get(lang, 0.0), pct)
            else:
                video_progress_box[0] = max(video_progress_box[0], pct)
            now = time.time()
            if d.get("status") == "finished" or now - progress_last_update[0] >= 2.0:
                lines = [f"📥 <b>Downloading {quality}p Video: {video_progress_box[0]:.1f}%</b>"]
                lines.extend(
                    f"🔊 <b>{html.escape(lang.upper())}:</b> {audio_progress.get(lang, 0.0):.1f}%"
                    for lang in selected_langs
                )
                try:
                    asyncio.run_coroutine_threadsafe(
                        status_msg.edit_text(
                            custom_emoji_text("\n".join(lines)), reply_markup=cancel_keyboard, parse_mode=ParseMode.HTML
                        ),
                        client.loop,
                    )
                except Exception:
                    pass
                progress_last_update[0] = now

        outtmpl_path = "downloads/%(title)s.%(ext)s"
        video_progress_box = [0.0]
        ydl_opts = {
            "format": "bestvideo[height<=" + str(quality) + "]+bestaudio",
            "outtmpl": outtmpl_path,
            "noplaylist": True,
            "merge_output_format": "mkv",
            "progress_hooks": [multi_audio_progress_hook],
            "quiet": True,
            "no_warnings": True,
        }
        _apply_optional_ydl_extras(ydl_opts)

        thumb_path = None
        filename = None
        try:
            os.makedirs("downloads", exist_ok=True)

            def run_download():
                if user_id in CANCEL_REQUESTS:
                    raise Exception("Task cancelled by user.")

                probe_opts = {
                    "quiet": True,
                    "no_warnings": True,
                    "skip_download": True,
                    "noplaylist": True,
                }
                _apply_optional_ydl_extras(probe_opts)
                with yt_dlp.YoutubeDL(probe_opts) as probe:
                    fresh_info = probe.extract_info(url, download=False)

                fresh_formats = fresh_info.get("formats", [])
                available_by_lang = {}
                for fmt in fresh_formats:
                    if fmt.get("vcodec") not in (None, "none"):
                        continue
                    if fmt.get("acodec") in (None, "none") or fmt.get("format_id") is None:
                        continue
                    raw_lang = fmt.get("language")
                    key = _lang_key(raw_lang)
                    if key not in selected_lang_keys:
                        continue
                    available_by_lang.setdefault(key, []).append(fmt)

                missing = [lang for lang in selected_langs if _lang_key(lang) not in available_by_lang]
                if missing:
                    available = sorted({
                        str(f.get("language")) for f in fresh_formats if f.get("language")
                    })
                    raise RuntimeError(
                        "Selected audio track(s) not exposed by JioHotstar: "
                        + ", ".join(missing)
                        + (
                            ". Available language tags: " + ", ".join(available)
                            if available
                            else ". No language-tagged audio-only tracks were returned."
                        )
                    )

                chosen_ids = []
                for lang in selected_langs:
                    key = _lang_key(lang)
                    chosen = max(
                        available_by_lang[key],
                        key=lambda f: (_safe_number(f.get("abr")), _safe_number(f.get("filesize"))),
                    )
                    fmt_id = str(chosen["format_id"])
                    if fmt_id not in chosen_ids:
                        chosen_ids.append(fmt_id)
                        audio_format_language[fmt_id] = lang

                video_selector = f"bestvideo[height<={quality}]"
                ydl_opts["format"] = "+".join([video_selector] + chosen_ids)
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    if user_id in CANCEL_REQUESTS:
                        raise Exception("Task cancelled by user.")
                    inf = ydl.extract_info(url, download=True)
                    result_file = _resolve_downloaded_file(ydl, inf, outtmpl_path)
                    return result_file, inf

            filename, dl_info = await asyncio.to_thread(run_download)

            if user_id in CANCEL_REQUESTS:
                raise Exception("Task cancelled by user.")

            if filename and os.path.exists(filename):
                audio_tag = ".".join([l.upper() for l in selected_langs])
                new_filename = build_hotstar_output_name(
                    filename,
                    custom_name,
                    quality,
                    audio_tag,
                    info=dl_info or info_meta,
                    url=url,
                    web_title=web_title,
                    season_num=season_num,
                    episode_num=episode_num,
                )
                if os.path.abspath(filename) != os.path.abspath(new_filename):
                    if os.path.exists(new_filename):
                        os.remove(new_filename)
                    os.rename(filename, new_filename)
                filename = new_filename

            prefs = (settings_provider(user_id) or {}) if settings_provider else {}
            filename = await _apply_user_format_and_tag(filename, prefs)

            destination = user_data.get("destination", "telegram")
            sent_msg = None
            if destination == "gdrive":
                await GoogleDriveUploader.upload_and_reply(
                    status_msg, filename, log_channel_id=database_channel_id, source_url=url
                )
            elif destination == "gofile":
                await GoFileUploader.upload_and_reply(
                    status_msg, filename, log_channel_id=database_channel_id
                )
            else:
                await status_msg.edit_text("📤 Uploading to Telegram...", reply_markup=cancel_keyboard)

            if destination == "telegram" and user_id in USER_THUMBNAILS and os.path.exists(USER_THUMBNAILS[user_id]):
                thumb_path = USER_THUMBNAILS[user_id]
            elif destination == "telegram" and f"yt_{user_id}" in USER_THUMBNAILS and os.path.exists(
                USER_THUMBNAILS[f"yt_{user_id}"]
            ):
                thumb_path = USER_THUMBNAILS[f"yt_{user_id}"]

            file_name = os.path.basename(filename)
            ext_label = os.path.splitext(file_name)[1].lstrip(".").upper() or "MP4"
            duration = get_video_duration(filename)

            if destination == "telegram":
                if not thumb_path or not os.path.exists(thumb_path):
                    thumb_path = generate_thumbnail(filename, user_id)
                sent_msg = await client.send_video(
                    chat_id=callback_query.message.chat.id,
                    video=filename,
                    file_name=file_name,
                    duration=duration,
                    thumb=thumb_path,
                    caption=(
                        custom_emoji_text(f"📹 <b>{html.escape(file_name)}</b>\n"
                        f"🎯 Quality: <b>{quality}p</b> | 🔊 Audio: <b>{langs_str}</b> | 📁 Format: <b>{ext_label}</b>\n\n"
                        f"&gt; <b>Powered by Anujith &amp; Vishnu❤️</b>\n"
                        f"&gt; <b>@Allu_Otts</b>")
                    ),
                    parse_mode=ParseMode.HTML,
                    progress=get_upload_progress_hook(
                        client, status_msg, user_id, "Uploading Video to Telegram"
                    ),
                )
                try:
                    if sent_msg and database_channel_id:
                        await sent_msg.copy(chat_id=database_channel_id)
                except Exception:
                    logger.exception("JioHotstar multi-audio: failed to copy media to database channel")
            try:
                if log_channel_id:
                    size = os.path.getsize(filename) if filename and os.path.isfile(filename) else 0
                    await client.send_message(
                        custom_emoji_text(log_channel_id),
                        "📥 <b>New Download Completed!</b>\n\n"
                        f"👤 <b>User:</b> {html.escape(callback_query.from_user.first_name or 'User')} (<code>{user_id}</code>)\n"
                        f"🔗 <b>URL:</b> {html.escape(url)}\n"
                        f"📁 <b>File:</b> {html.escape(file_name)}\n"
                        f"📦 <b>Size:</b> {size / (1024 * 1024):.2f} MB\n"
                        f"🎬 <b>Quality:</b> {html.escape(str(quality))}p | 🔊 <b>Audio:</b> {html.escape(langs_str)}",
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
            except Exception:
                logger.exception("JioHotstar multi-audio: failed to send completion log")

            await status_msg.delete()

        except Exception as e:
            if user_id in CANCEL_REQUESTS or "cancelled" in str(e).lower():
                error_title = "JioHotstar Task Cancelled"
            else:
                error_title = "JioHotstar Download Failed / Error Occurred!"
            try:
                if log_channel_id:
                    await client.send_message(
                        custom_emoji_text(log_channel_id),
                        f"⚠️ <b>{error_title}</b>\n\n"
                        f"👤 <b>User:</b> {html.escape(callback_query.from_user.first_name or 'User')} "
                        f"(<code>{user_id}</code>)\n"
                        f"🔗 <b>URL:</b> {html.escape(str(url or 'N/A'))}\n"
                        f"❗ <b>Error Details:</b> <code>{html.escape(clean_ansi(e)[:2500])}</code>",
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
            except Exception:
                logger.exception("JioHotstar: failed to send failure log")
            try:
                if error_title.endswith("Cancelled"):
                    await status_msg.edit_text("❌ Task Cancelled successfully!")
                else:
                    await status_msg.edit_text(f"❌ Download failed: {html.escape(clean_ansi(e))}")
            except Exception:
                logger.exception("JioHotstar: could not update task status message")
        finally:
            ACTIVE_JIO_TASKS.discard(user_id)
            if filename and os.path.exists(filename):
                try:
                    os.remove(filename)
                except Exception:
                    pass
            if thumb_path and "thumbnails/auto_" in thumb_path and os.path.exists(thumb_path):
                try:
                    os.remove(thumb_path)
                except Exception:
                    pass
            if f"yt_{user_id}" in USER_THUMBNAILS:
                try:
                    os.remove(USER_THUMBNAILS[f"yt_{user_id}"])
                    del USER_THUMBNAILS[f"yt_{user_id}"]
                except Exception:
                    pass
            CANCEL_REQUESTS.discard(user_id)

    @app.on_callback_query(filters.regex(r"^dl_final\|"))
    async def download_final_media(client, callback_query: CallbackQuery):
        if not has_jio_access(callback_query.from_user.id):
            await callback_query.answer(
                "🔒 You haven't subscribed yet. Check /plan and contact the owner.",
                show_alert=True,
            )
            return
        data_parts = callback_query.data.split("|")
        quality = data_parts[1]
        selected_audio = data_parts[2]

        user_id = callback_query.from_user.id

        if task_limit_reached(user_id):
            await callback_query.answer(
                "⚠️ Task Limit Reached! Finish your current JioHotstar download before starting another.",
                show_alert=True,
            )
            return
        reserve_task(user_id)

        user_data = USER_URLS.get(user_id)
        if not user_data:
            ACTIVE_JIO_TASKS.discard(user_id)
            await callback_query.message.edit_text("❌ Link expired. Please send the link again.")
            return

        url = user_data["url"]
        custom_name = user_data["custom_name"]
        season_num = user_data.get("season_num")
        episode_num = user_data.get("episode_num")
        info_meta = user_data.get("info") or {}
        web_title = user_data.get("web_title")

        try:
            await callback_query.message.delete()
        except Exception:
            pass

        cancel_keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("✖️ Cancel Task", callback_data=f"cancel_dl_{user_id}")]
        ])

        status_msg = await client.send_message(
            chat_id=callback_query.message.chat.id,
            text=f"⏳ Initializing download for {quality}p (Audio: {selected_audio.upper()})... Please wait.",
            reply_markup=cancel_keyboard,
        )

        if selected_audio == "all":
            format_str = (
                f"bestvideo[height<={quality}]+bestaudio"
                f"/best[height<={quality}]/best"
            )
        else:
            format_str = (
                f"bestvideo[height<={quality}]+bestaudio[language*={selected_audio}]"
                f"/bestvideo[height<={quality}]+bestaudio"
                f"/best[height<={quality}]/best"
            )

        outtmpl_path = "downloads/%(title)s.%(ext)s"
        ydl_opts = {
            "format": format_str,
            "outtmpl": outtmpl_path,
            "noplaylist": True,
            "progress_hooks": [
                get_progress_hook(client, status_msg, user_id, f"Downloading {quality}p Video")
            ],
        }
        _apply_optional_ydl_extras(ydl_opts)

        thumb_path = None
        filename = None
        try:
            os.makedirs("downloads", exist_ok=True)

            def run_download():
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    if user_id in CANCEL_REQUESTS:
                        raise Exception("Task cancelled by user.")
                    inf = ydl.extract_info(url, download=True)
                    return _resolve_downloaded_file(ydl, inf, outtmpl_path), inf

            filename, dl_info = await asyncio.to_thread(run_download)

            if user_id in CANCEL_REQUESTS:
                raise Exception("Task cancelled by user.")

            if filename and os.path.exists(filename):
                audio_str = "Multi-Audio" if selected_audio == "all" else selected_audio.upper()
                new_filename = build_hotstar_output_name(
                    filename,
                    custom_name,
                    quality,
                    audio_str,
                    info=dl_info or info_meta,
                    url=url,
                    web_title=web_title,
                    season_num=season_num,
                    episode_num=episode_num,
                )
                if os.path.abspath(filename) != os.path.abspath(new_filename):
                    if os.path.exists(new_filename):
                        os.remove(new_filename)
                    os.rename(filename, new_filename)
                filename = new_filename

            prefs = (settings_provider(user_id) or {}) if settings_provider else {}
            filename = await _apply_user_format_and_tag(filename, prefs)

            destination = user_data.get("destination", "telegram")
            sent_msg = None
            if destination == "gdrive":
                await GoogleDriveUploader.upload_and_reply(
                    status_msg, filename, log_channel_id=database_channel_id, source_url=url
                )
            elif destination == "gofile":
                await GoFileUploader.upload_and_reply(
                    status_msg, filename, log_channel_id=database_channel_id
                )
            else:
                await status_msg.edit_text("📤 Uploading to Telegram...", reply_markup=cancel_keyboard)

            if destination == "telegram" and user_id in USER_THUMBNAILS and os.path.exists(USER_THUMBNAILS[user_id]):
                thumb_path = USER_THUMBNAILS[user_id]
            elif destination == "telegram" and f"yt_{user_id}" in USER_THUMBNAILS and os.path.exists(
                USER_THUMBNAILS[f"yt_{user_id}"]
            ):
                thumb_path = USER_THUMBNAILS[f"yt_{user_id}"]

            custom_thumb = prefs.get("thumbnail")
            if destination == "telegram" and custom_thumb and os.path.isfile(custom_thumb):
                thumb_path = custom_thumb

            if destination == "telegram" and (not thumb_path or not os.path.exists(thumb_path)):
                thumb_path = generate_thumbnail(filename, user_id)

            file_name = os.path.basename(filename)
            ext_label = os.path.splitext(file_name)[1].lstrip(".").upper() or "MP4"
            duration = get_video_duration(filename)

            release_tag = str(prefs.get("release_tag") or "").strip()
            caption = (
                f"📹 <b>{html.escape(file_name)}</b>\n"
                f"🎯 Quality: <b>{quality}p</b> | 🔊 Audio: <b>{html.escape(audio_str)}</b> | 📁 Format: <b>{ext_label}</b>\n"
                f"📦 <b>Size:</b> {os.path.getsize(filename) / (1024 * 1024):.2f} MB\n"
                f"👤 <b>Task By:</b> {html.escape(callback_query.from_user.first_name or 'User')} "
                f"(<code>{user_id}</code>)\n"
                f"🔗 <b>Link:</b> {html.escape(url)}\n"
                + (f"🏷️ <b>Release Tag:</b> {html.escape(release_tag)}\n" if release_tag else "")
                + "\n&gt; <b>Powered by Anujith &amp; Vishnu❤️</b>\n&gt; <b>@Allu_Otts</b>"
            )
            if destination == "telegram":
                sent_msg = await client.send_video(
                    chat_id=callback_query.message.chat.id,
                    video=filename,
                    file_name=file_name,
                    duration=duration,
                    thumb=thumb_path,
                    caption=custom_emoji_text(caption),
                    parse_mode=ParseMode.HTML,
                    progress=get_upload_progress_hook(
                        client, status_msg, user_id, "Uploading Video to Telegram"
                    ),
                )
                try:
                    if database_channel_id:
                        await sent_msg.copy(chat_id=database_channel_id)
                except Exception:
                    logger.exception("JioHotstar: failed to copy media to database channel")
            try:
                if log_channel_id:
                    file_size = os.path.getsize(filename) if filename and os.path.isfile(filename) else 0
                    await client.send_message(
                        custom_emoji_text(log_channel_id),
                        "📥 <b>New Download Completed!</b>\n\n"
                        f"👤 <b>User:</b> {html.escape(callback_query.from_user.first_name or 'User')} "
                        f"(<code>{user_id}</code>)\n"
                        f"🔗 <b>URL:</b> {html.escape(url)}\n"
                        f"📁 <b>File:</b> {html.escape(file_name)}\n"
                        f"📦 <b>Size:</b> {file_size / (1024 * 1024):.2f} MB\n"
                        f"🎬 <b>Quality:</b> {html.escape(str(quality))}p",
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
            except Exception:
                logger.exception("JioHotstar: failed to send completion log")

            await status_msg.delete()

        except Exception as e:
            if user_id in CANCEL_REQUESTS or "cancelled" in str(e).lower():
                await status_msg.edit_text("❌ Task Cancelled successfully!")
                error_title = "JioHotstar Task Cancelled"
            else:
                await status_msg.edit_text(f"❌ Download failed: {html.escape(clean_ansi(e))}")
                error_title = "JioHotstar Download Failed / Error Occurred!"
            try:
                if log_channel_id:
                    await client.send_message(
                        custom_emoji_text(log_channel_id),
                        f"⚠️ <b>{error_title}</b>\n\n"
                        f"👤 <b>User:</b> {html.escape(callback_query.from_user.first_name or 'User')} "
                        f"(<code>{user_id}</code>)\n"
                        f"🔗 <b>URL:</b> {html.escape(str(url or 'N/A'))}\n"
                        f"❗ <b>Error Details:</b> <code>{html.escape(clean_ansi(e)[:2500])}</code>",
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
            except Exception:
                logger.exception("JioHotstar: failed to send failure log")
        finally:
            ACTIVE_JIO_TASKS.discard(user_id)
            if filename and os.path.exists(filename):
                try:
                    os.remove(filename)
                except Exception:
                    pass
            if thumb_path and "thumbnails/auto_" in thumb_path and os.path.exists(thumb_path):
                try:
                    os.remove(thumb_path)
                except Exception:
                    pass
            if f"yt_{user_id}" in USER_THUMBNAILS:
                try:
                    os.remove(USER_THUMBNAILS[f"yt_{user_id}"])
                    del USER_THUMBNAILS[f"yt_{user_id}"]
                except Exception:
                    pass
            CANCEL_REQUESTS.discard(user_id)
