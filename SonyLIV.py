import asyncio
import html
import logging
import os
import re
import subprocess
import time
import urllib.request
from urllib.parse import urlparse

import yt_dlp
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)

SONYLIV_USER_URLS = {}
SONYLIV_CANCEL_REQUESTS = set()
SONYLIV_ACTIVE_TASKS = set()
SONYLIV_QUALITIES = [280, 360, 480, 540, 720, 1080]
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")

COMMON_LANG_NAMES = {
    "af": "Afrikaans",
    "ar": "Arabic",
    "as": "Assamese",
    "bn": "Bengali",
    "bho": "Bhojpuri",
    "cs": "Czech",
    "da": "Danish",
    "de": "German",
    "el": "Greek",
    "en": "English",
    "es": "Spanish",
    "fa": "Persian",
    "fi": "Finnish",
    "fil": "Filipino",
    "fr": "French",
    "gu": "Gujarati",
    "he": "Hebrew",
    "hi": "Hindi",
    "hu": "Hungarian",
    "id": "Indonesian",
    "it": "Italian",
    "ja": "Japanese",
    "kn": "Kannada",
    "ko": "Korean",
    "mai": "Maithili",
    "ml": "Malayalam",
    "mr": "Marathi",
    "ms": "Malay",
    "ne": "Nepali",
    "nl": "Dutch",
    "no": "Norwegian",
    "or": "Odia",
    "pa": "Punjabi",
    "pl": "Polish",
    "pt": "Portuguese",
    "ro": "Romanian",
    "ru": "Russian",
    "sa": "Sanskrit",
    "si": "Sinhala",
    "sv": "Swedish",
    "ta": "Tamil",
    "te": "Telugu",
    "th": "Thai",
    "tl": "Tagalog",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "ur": "Urdu",
    "vi": "Vietnamese",
    "zh": "Chinese",
}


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


def _normalize_lang_code(raw_lang) -> str:
    if not raw_lang:
        return ""
    code = str(raw_lang).strip().lower().replace("_", "-")
    code = re.sub(r"[^a-z0-9-]", "", code)
    if not code or code in {"none", "null", "und", "unknown", "misc"}:
        return ""
    return code


def _format_lang_label(lang_code: str, lang_hint: str = "") -> str:
    code = _normalize_lang_code(lang_code)
    if not code or code == "default":
        return "Default"
    if lang_hint:
        return f"{lang_hint.strip()} ({code})"
    base = code.split("-")[0]
    name = COMMON_LANG_NAMES.get(code) or COMMON_LANG_NAMES.get(base)
    if name:
        return f"{name} ({code})"
    return code.upper()


def extract_available_languages(info: dict) -> tuple[list, dict]:
    """Automatically detect all available languages from yt-dlp info."""
    langs = []
    labels = {}
    seen = set()

    def _add_lang(raw_code, hint_text=""):
        code = _normalize_lang_code(raw_code)
        if not code:
            return
        if code not in seen:
            seen.add(code)
            langs.append(code)
        if hint_text and code not in labels:
            labels[code] = f"{hint_text.strip()} ({code})"
        elif code not in labels:
            labels[code] = _format_lang_label(code)

    def _inspect_dict(d: dict):
        if not isinstance(d, dict):
            return
        for fmt in d.get("formats") or []:
            if not isinstance(fmt, dict):
                continue
            vcodec = (fmt.get("vcodec") or "").lower()
            acodec = (fmt.get("acodec") or "").lower()
            lang_val = (
                fmt.get("language")
                or fmt.get("lang")
                or fmt.get("audio_lang")
                or ""
            )
            hint = fmt.get("language_name") or fmt.get("format_note") or ""
            clean_hint = ""
            if isinstance(hint, str) and re.search(r"[A-Za-z]{3,}", hint):
                if not re.fullmatch(r"[\d\spxkbaacmp4webmhdultrasd/+-]+", hint.strip(), re.I):
                    clean_hint = hint.strip()

            if vcodec == "none" and acodec and acodec != "none":
                _add_lang(lang_val, clean_hint)

        if not langs:
            for fmt in d.get("formats") or []:
                if isinstance(fmt, dict):
                    _add_lang(fmt.get("language") or fmt.get("lang") or "")

        entries = d.get("entries")
        if isinstance(entries, list):
            for ent in entries:
                if isinstance(ent, dict):
                    _inspect_dict(ent)

    _inspect_dict(info or {})

    if not langs:
        langs = ["default"]
        labels["default"] = "Default"

    return langs, labels


def _format_selected_summary(selected_langs: set, lang_labels: dict) -> str:
    if not selected_langs:
        return "None"
    return ", ".join(
        lang_labels.get(l) or _format_lang_label(l) for l in sorted(selected_langs)
    )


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


def generate_stylish_filename(
    title: str,
    resolution: str,
    extension: str = "mp4",
    url: str = "",
    languages: list = None,
) -> str:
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
    lang_tag = ""
    if languages and languages != ["default"]:
        lang_tag = "." + ".".join(clean(l.upper()) for l in languages)
    codec = "MP3" if res == "MP3.AUDIO" else "AAC2.0.H.264"
    ext = (extension or "mp4").lstrip(".")

    if source == "SONYLIV":
        return f"{clean(title)}.{clean(res)}{lang_tag}.SONYLIV.WEB-DL.{codec}-Shitij.{ext}"

    series, season, episode, episode_title = parse_episode_details(title)
    return f"{clean(series)}.S{season:02d}E{episode:02d}.{clean(episode_title)}.{clean(res)}{lang_tag}.{source}.WEB-DL.{codec}-Shitij.{ext}"


def build_full_caption(
    title: str,
    quality: str,
    size: int,
    elapsed: float,
    url: str,
    languages: list = None,
    lang_labels: dict = None,
) -> str:
    source = get_source_tag(url)
    lang_labels = lang_labels or {}
    lang_text = (
        "Default"
        if not languages or languages == ["default"]
        else ", ".join(lang_labels.get(l) or _format_lang_label(l) for l in languages)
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
                f"🗣 **Audio:** {lang_text}\n"
                f"📊 **Quality:** {quality}\n"
                f"📦 **Size:** {format_size(size)}\n"
                f"🌐 **Website:** SonyLIV"
            )

        return (
            f"🎬 **Title:** {raw_title}\n"
            f"🎞 **Type:** Promo Clip\n"
            f"🗣 **Audio:** {lang_text}\n"
            f"📊 **Quality:** {quality}\n"
            f"📦 **Size:** {format_size(size)}\n"
            f"🌐 **Website:** SonyLIV"
        )

    series, season, episode, episode_title = parse_episode_details(title)
    return (
        f"🎬 **Serial Name:** {series}\n"
        f"📺 **Episode Title:** {episode_title}\n"
        f"🗣 **Audio:** {lang_text}\n"
        f"📊 **Quality:** {quality}\n"
        f"📦 **Size:** {format_size(size)}\n"
        f"📚 **Season:** {season}\n"
        f"🎞 **Episode:** {episode}\n"
        f"🌐 **Website:** {source}\n"
        f"⏱ **Time Taken:** {format_duration(int(elapsed))}"
    )


def build_sonyliv_format_string(quality: str, languages: list = None) -> str:
    """Build yt-dlp format selector supporting chosen resolution/audio and selected language(s)."""
    q = str(quality or "best").strip().lower().rstrip("p")
    selected_langs = [
        _normalize_lang_code(l)
        for l in (languages or [])
        if _normalize_lang_code(l) and _normalize_lang_code(l) != "default"
    ]

    if selected_langs:
        lang_clauses = []
        for l in selected_langs:
            base = l.split("-")[0]
            lang_clauses.append(f"bestaudio[language={l}]")
            lang_clauses.append(f"bestaudio[language^={base}]")
        lang_expr = "/".join(dict.fromkeys(lang_clauses))
    else:
        lang_expr = "bestaudio"

    if q in ("mp3", "audio"):
        return f"({lang_expr})/bestaudio/best"
    if q.isdigit():
        h = int(q)
        return (
            f"bestvideo[height<={h}]+({lang_expr})/"
            f"bestvideo[height<={h}]+bestaudio/"
            f"best[height<={h}]/best"
        )
    return f"bestvideo+({lang_expr})/bestvideo+bestaudio/best"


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
            InlineKeyboardButton(f"📹 {q}p", callback_data=f"sl_q|{q}")
            for q in pair
        ])
    rows.append([
        InlineKeyboardButton("🎵 MP3 Audio", callback_data="sl_q|mp3"),
        InlineKeyboardButton("🎬 Best Quality", callback_data="sl_q|best"),
    ])
    return InlineKeyboardMarkup(rows)


def _build_language_keyboard(available_langs: list, selected_langs: set, lang_labels: dict = None):
    """Build inline keyboard with tick toggle for multi-language + single-language quick download."""
    lang_labels = lang_labels or {}
    rows = []
    for lang in available_langs:
        is_checked = lang in selected_langs
        tick = "☑️" if is_checked else "⬜"
        label = lang_labels.get(lang) or _format_lang_label(lang)
        short_code = lang.split("-")[0].upper()[:6]
        rows.append([
            InlineKeyboardButton(f"{tick} {label}", callback_data=f"sl_ltog|{lang}"),
            InlineKeyboardButton(f"⚡ Only {short_code}", callback_data=f"sl_lsolo|{lang}"),
        ])

    rows.append([
        InlineKeyboardButton("✅ Select All", callback_data="sl_lall"),
        InlineKeyboardButton("🔄 Clear", callback_data="sl_lclr"),
    ])
    rows.append([
        InlineKeyboardButton("⬇️ Download Selected", callback_data="sl_ldone"),
        InlineKeyboardButton("⬅️ Back to Qualities", callback_data="sl_back_q"),
    ])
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
        url_match = re.search(r"https?://[^\s]*sonyliv\.com[^\s]*", message.text or "")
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
            available_langs, lang_labels = extract_available_languages(info)
            SONYLIV_USER_URLS[user_id] = {
                "url": url,
                "title": norm_title,
                "info": info,
                "available_langs": available_langs,
                "lang_labels": lang_labels,
                "selected_quality": None,
                "selected_langs": set(),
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

    @app.on_callback_query(filters.regex(r"^sl_q\|"))
    async def select_sonyliv_quality(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        quality = callback_query.data.split("|")[1]
        data = SONYLIV_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the URL again.", show_alert=True)
            return

        available_langs = data.get("available_langs") or ["default"]
        lang_labels = data.get("lang_labels") or {}
        data["selected_quality"] = quality
        data["selected_langs"] = {available_langs[0]} if available_langs else set()

        q_label = (
            "MP3 Audio"
            if str(quality).lower() in ("mp3", "audio")
            else ("Best Quality" if quality == "best" else f"{quality}p")
        )
        selected_text = _format_selected_summary(data["selected_langs"], lang_labels)

        await callback_query.message.edit_text(
            f"🎬 <b>{html.escape(data['title'])}</b>\n"
            f"📊 Quality: <b>{html.escape(q_label)}</b>\n"
            f"🗣 Selected: <b>{html.escape(selected_text)}</b>\n\n"
            f"Tick languages for <b>Multi-Language</b> or tap <b>Only</b> for <b>Single Language</b>:",
            reply_markup=_build_language_keyboard(available_langs, data["selected_langs"], lang_labels),
            parse_mode=ParseMode.HTML,
        )
        await callback_query.answer()

    @app.on_callback_query(filters.regex(r"^sl_back_q$"))
    async def back_to_sonyliv_qualities(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        data = SONYLIV_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the URL again.", show_alert=True)
            return
        await callback_query.message.edit_text(
            f"🎬 <b>{html.escape(data['title'])}</b>\n\n👇 <b>Select quality:</b>",
            reply_markup=_build_quality_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        await callback_query.answer()

    @app.on_callback_query(filters.regex(r"^sl_ltog\|"))
    async def toggle_sonyliv_language(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        lang = callback_query.data.split("|", 1)[1]
        data = SONYLIV_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the URL again.", show_alert=True)
            return

        selected = data.setdefault("selected_langs", set())
        if lang in selected:
            selected.remove(lang)
        else:
            selected.add(lang)

        available_langs = data.get("available_langs") or ["default"]
        lang_labels = data.get("lang_labels") or {}
        quality = data.get("selected_quality") or "best"
        q_label = (
            "MP3 Audio"
            if str(quality).lower() in ("mp3", "audio")
            else ("Best Quality" if quality == "best" else f"{quality}p")
        )
        selected_text = _format_selected_summary(selected, lang_labels)

        await callback_query.message.edit_text(
            f"🎬 <b>{html.escape(data['title'])}</b>\n"
            f"📊 Quality: <b>{html.escape(q_label)}</b>\n"
            f"🗣 Selected: <b>{html.escape(selected_text)}</b>\n\n"
            f"Tick languages for <b>Multi-Language</b> or tap <b>Only</b> for <b>Single Language</b>:",
            reply_markup=_build_language_keyboard(available_langs, selected, lang_labels),
            parse_mode=ParseMode.HTML,
        )
        await callback_query.answer()

    @app.on_callback_query(filters.regex(r"^sl_lall$"))
    async def select_all_sonyliv_languages(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        data = SONYLIV_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the URL again.", show_alert=True)
            return
        available_langs = data.get("available_langs") or ["default"]
        lang_labels = data.get("lang_labels") or {}
        data["selected_langs"] = set(available_langs)
        quality = data.get("selected_quality") or "best"
        q_label = (
            "MP3 Audio"
            if str(quality).lower() in ("mp3", "audio")
            else ("Best Quality" if quality == "best" else f"{quality}p")
        )
        selected_text = _format_selected_summary(data["selected_langs"], lang_labels)

        await callback_query.message.edit_text(
            f"🎬 <b>{html.escape(data['title'])}</b>\n"
            f"📊 Quality: <b>{html.escape(q_label)}</b>\n"
            f"🗣 Selected: <b>{html.escape(selected_text)}</b>\n\n"
            f"Tick languages for <b>Multi-Language</b> or tap <b>Only</b> for <b>Single Language</b>:",
            reply_markup=_build_language_keyboard(available_langs, data["selected_langs"], lang_labels),
            parse_mode=ParseMode.HTML,
        )
        await callback_query.answer("✅ All languages selected")

    @app.on_callback_query(filters.regex(r"^sl_lclr$"))
    async def clear_sonyliv_languages(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        data = SONYLIV_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the URL again.", show_alert=True)
            return
        available_langs = data.get("available_langs") or ["default"]
        lang_labels = data.get("lang_labels") or {}
        data["selected_langs"] = set()
        quality = data.get("selected_quality") or "best"
        q_label = (
            "MP3 Audio"
            if str(quality).lower() in ("mp3", "audio")
            else ("Best Quality" if quality == "best" else f"{quality}p")
        )

        await callback_query.message.edit_text(
            f"🎬 <b>{html.escape(data['title'])}</b>\n"
            f"📊 Quality: <b>{html.escape(q_label)}</b>\n"
            f"🗣 Selected: <b>None</b>\n\n"
            f"Tick languages for <b>Multi-Language</b> or tap <b>Only</b> for <b>Single Language</b>:",
            reply_markup=_build_language_keyboard(available_langs, set(), lang_labels),
            parse_mode=ParseMode.HTML,
        )
        await callback_query.answer("🔄 Selection cleared")

    @app.on_callback_query(filters.regex(r"^(sl_ldone|sl_lsolo\|)"))
    async def download_sonyliv_callback(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        data = SONYLIV_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the URL again.", show_alert=True)
            return
        if user_id in SONYLIV_ACTIVE_TASKS and user_id not in admin_ids:
            await callback_query.answer("⚠️ A task is already running.", show_alert=True)
            return

        quality = data.get("selected_quality") or "best"
        lang_labels = data.get("lang_labels") or {}
        if callback_query.data.startswith("sl_lsolo|"):
            solo_lang = callback_query.data.split("|", 1)[1]
            chosen_langs = [solo_lang] if solo_lang != "default" else ["default"]
        else:
            chosen_langs = sorted(data.get("selected_langs") or [])
            if not chosen_langs:
                chosen_langs = ["default"]

        SONYLIV_ACTIVE_TASKS.add(user_id)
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

        quality_label = "MP3 Audio" if str(quality).lower() in ("mp3", "audio") else str(quality)
        lang_summary = (
            "Default"
            if chosen_langs == ["default"]
            else ", ".join(l.upper() for l in chosen_langs)
        )
        status_msg = await client.send_message(
            chat_id=callback_query.message.chat.id,
            text=(
                f"⏳ Starting download ({html.escape(quality_label)}) "
                f"[{html.escape(lang_summary)}]..."
            ),
            parse_mode=ParseMode.HTML,
        )

        last_edit_ts = [0.0]

        async def _safe_edit(text_val: str):
            try:
                await status_msg.edit_text(text_val, parse_mode=ParseMode.HTML)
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
                    f"⬇️ <b>Downloading ({html.escape(quality_label)})...</b>\n"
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
                "format": build_sonyliv_format_string(quality, chosen_langs),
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

            ext = os.path.splitext(downloaded_file)[1].lstrip(".") or ("mp3" if is_audio else "mp4")
            final_title = normalize_media_title(
                (dl_info or {}).get("title") or norm_title,
                url=url,
                metadata=dl_info or info_meta,
            )
            styled_name = generate_stylish_filename(
                final_title, quality, extension=ext, url=url, languages=chosen_langs
            )
            final_path = os.path.join("downloads", styled_name)
            if os.path.abspath(downloaded_file) != os.path.abspath(final_path):
                if os.path.exists(final_path):
                    os.remove(final_path)
                os.rename(downloaded_file, final_path)
            file_path = final_path

            size_bytes = os.path.getsize(file_path)
            elapsed = time.time() - start_ts
            caption = build_full_caption(
                final_title,
                quality_label,
                size_bytes,
                elapsed,
                url,
                languages=chosen_langs,
                lang_labels=lang_labels,
            )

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
            SONYLIV_ACTIVE_TASKS.discard(user_id)
            SONYLIV_CANCEL_REQUESTS.discard(user_id)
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
