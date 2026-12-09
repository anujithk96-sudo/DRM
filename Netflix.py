import asyncio
import glob
import html
import logging
import os
import re
import time
import uuid
from urllib.parse import urlparse

import yt_dlp
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)

NETFLIX_USER_URLS = {}
NETFLIX_CANCEL_REQUESTS = set()
NETFLIX_ACTIVE_TASKS = set()
NETFLIX_QUALITIES = [280, 360, 480, 576, 720, 1080]
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")

NETFLIX_URL_PATTERN = r"https?://(?:[a-zA-Z0-9-]+\.)*netflix\.com[^\s]*"

COMMON_LANG_NAMES = {
    "af": "AFR",
    "ar": "ARA",
    "as": "ASM",
    "bn": "BEN",
    "bho": "BHO",
    "cs": "CZE",
    "da": "DAN",
    "de": "GER",
    "el": "GRE",
    "en": "ENG",
    "es": "SPA",
    "fa": "PER",
    "fi": "FIN",
    "fil": "FIL",
    "fr": "FRE",
    "gu": "GUJ",
    "he": "HEB",
    "hi": "HIN",
    "hu": "HUN",
    "id": "IND",
    "it": "ITA",
    "ja": "JPN",
    "kn": "KAN",
    "ko": "KOR",
    "mai": "MAI",
    "ml": "MAL",
    "mr": "MAR",
    "ms": "MAY",
    "ne": "NEP",
    "nl": "DUT",
    "no": "NOR",
    "or": "ORI",
    "pa": "PAN",
    "pl": "POL",
    "pt": "POR",
    "ro": "ROM",
    "ru": "RUS",
    "sa": "SAN",
    "si": "SIN",
    "sv": "SWE",
    "ta": "TAM",
    "te": "TEL",
    "th": "THA",
    "tl": "TGL",
    "tr": "TUR",
    "uk": "UKR",
    "ur": "URD",
    "vi": "VIE",
    "zh": "CHI",
}


def clean_ansi(text_val) -> str:
    return ANSI_ESCAPE_RE.sub("", str(text_val or "")).strip()


def _raise_if_netflix_cancelled(user_id: int):
    if user_id in NETFLIX_CANCEL_REQUESTS:
        raise RuntimeError("Netflix task cancelled by user.")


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


def is_netflix_url(url: str) -> bool:
    """Check whether the given URL belongs to Netflix."""
    host = (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    return host == "netflix.com" or host.endswith(".netflix.com")


def get_source_tag(url: str) -> str:
    """Return NETFLIX tag for Netflix URLs."""
    return "NETFLIX"


def _normalize_lang_code(raw_lang) -> str:
    """Normalize any language tag/code from metadata without dropping unknown codes."""
    if not raw_lang:
        return ""
    code = str(raw_lang).strip().lower().replace("_", "-")
    code = re.sub(r"[^a-z0-9-]", "", code)
    if not code or code in {"none", "null", "und", "unknown", "misc"}:
        return ""
    return code


def _lang_short_tag(lang_code: str) -> str:
    code = _normalize_lang_code(lang_code)
    if not code or code == "default":
        return "DEF"
    base = code.split("-")[0]
    if code in COMMON_LANG_NAMES:
        return COMMON_LANG_NAMES[code]
    if base in COMMON_LANG_NAMES:
        return COMMON_LANG_NAMES[base]
    return base.upper()[:4]


def _format_lang_label(lang_code: str, lang_hint: str = "") -> str:
    """Format any language code cleanly, supporting both known and arbitrary languages."""
    code = _normalize_lang_code(lang_code)
    if not code or code == "default":
        return "Default"
    short = _lang_short_tag(code)
    if lang_hint:
        return f"{lang_hint.strip()} ({short})"
    return short


def extract_available_languages(info: dict) -> tuple[list, dict]:
    """
    Automatically detect all available languages from yt-dlp info.
    Returns (ordered_lang_codes, lang_tags_map).
    """
    langs = []
    tags = {}
    seen = set()

    def _add_lang(raw_code):
        code = _normalize_lang_code(raw_code)
        if not code:
            return
        if code not in seen:
            seen.add(code)
            langs.append(code)
            tags[code] = _lang_short_tag(code)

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
            if vcodec == "none" and acodec and acodec != "none":
                _add_lang(lang_val)

        if not langs:
            for fmt in d.get("formats") or []:
                if isinstance(fmt, dict):
                    lang_val = fmt.get("language") or fmt.get("lang") or ""
                    _add_lang(lang_val)

        entries = d.get("entries")
        if isinstance(entries, list):
            for ent in entries:
                if isinstance(ent, dict):
                    _inspect_dict(ent)

    _inspect_dict(info or {})

    if not langs:
        langs = ["default"]
        tags["default"] = "DEF"

    return langs, tags


def _build_language_prompt_text(available_langs: list, lang_tags: dict, selected_qualities: list = None) -> str:
    lang_tags = lang_tags or {}
    lang_list_str = ", ".join(
        lang_tags.get(l) or _lang_short_tag(l) for l in available_langs
    )
    q_list = selected_qualities or ["best"]
    q_str = ", ".join("Best" if str(q) == "best" else f"{q}p" for q in q_list)
    return (
        f"✅ <b>Auto-detected Audio Languages:</b>\n"
        f"{html.escape(lang_list_str)}\n"
        f"📊 <b>Selected Quality:</b> {html.escape(q_str)}\n\n"
        f"👇 <b>Select your preferred audio:</b>"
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
    """Build a stable Series SxxExx Episode Title from extractor metadata and Netflix URLs."""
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

    if is_netflix_url(url):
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
    """Build a release-style filename while preserving real Netflix episode/promo titles."""
    def clean(value):
        value = re.sub(r"[\s\-_.,():'\[\]|/\\]+", ".", str(value or "Unknown"))
        return re.sub(r"[^A-Za-z0-9.]+", ".", value).strip(".") or "Unknown"

    res = str(resolution or "best")
    if res == "best":
        res = "1080p"
    if res == "audio":
        res = "AUDIO"
    source = get_source_tag(url)
    lang_tag = ""
    if languages and languages != ["default"]:
        lang_tag = "." + ".".join(clean(_lang_short_tag(l)) for l in languages)
    codec = "AAC" if res == "AUDIO" else "AAC2.0.H.264"
    ext = (extension or "mp4").lstrip(".")

    if source == "NETFLIX":
        return f"{clean(title)}.{clean(res)}{lang_tag}.NETFLIX.WEB-DL.{codec}-Shitij.{ext}"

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
        else ", ".join(
            lang_labels.get(l) or _lang_short_tag(l) for l in languages
        )
    )

    if source == "NETFLIX":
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
                f"🌐 **Website:** Netflix"
            )

        return (
            f"🎬 **Title:** {raw_title}\n"
            f"🎞 **Type:** Promo Clip\n"
            f"🗣 **Audio:** {lang_text}\n"
            f"📊 **Quality:** {quality}\n"
            f"📦 **Size:** {format_size(size)}\n"
            f"🌐 **Website:** Netflix"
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


def build_netflix_format_string(quality: str, languages: list = None, all_audio: bool = False) -> str:
    """Build yt-dlp format selector supporting chosen resolution and any selected language(s)."""
    q = str(quality or "best").strip().lower().rstrip("p")
    video_sel = f"bestvideo[height<={q}]" if q.isdigit() else "bestvideo"
    fallback_video = f"best[height<={q}]/best" if q.isdigit() else "best"

    selected_langs = [
        _normalize_lang_code(l)
        for l in (languages or [])
        if _normalize_lang_code(l) and _normalize_lang_code(l) != "default"
    ]
    if all_audio:
        return f"{video_sel}+bestaudio/{fallback_video}"
    if selected_langs:
        lang_clauses = []
        for l in selected_langs:
            base = l.split("-")[0]
            lang_clauses.append(f"bestaudio[language={l}]")
            if base != l:
                lang_clauses.append(f"bestaudio[language^={base}]")
            else:
                lang_clauses.append(f"bestaudio[language^={l}]")
        lang_expr = "/".join(dict.fromkeys(lang_clauses))
        return f"{video_sel}+({lang_expr})/bestaudio/{fallback_video}"

    return f"{video_sel}+bestaudio/{fallback_video}"


def _resolve_downloaded_file(ydl, info, work_dir, outtmpl_path):
    """Find the actual downloaded media file reliably (ignoring .part/.ytdl/.temp)."""
    skip_exts = {".part", ".ytdl", ".temp", ".tmp", ".aria2"}
    media_exts = (".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".ts", ".m4a", ".mp3", ".aac", ".opus")

    candidates = []

    if isinstance(info, dict):
        entries = info.get("entries")
        if isinstance(entries, list):
            for ent in entries:
                if isinstance(ent, dict):
                    for item in (ent.get("requested_downloads") or []):
                        p = item.get("filepath") or item.get("_filename")
                        if p:
                            candidates.append(p)
                    if ent.get("_filename"):
                        candidates.append(ent["_filename"])

        for item in (info.get("requested_downloads") or []):
            p = item.get("filepath") or item.get("_filename")
            if p:
                candidates.append(p)

        if info.get("_filename"):
            candidates.append(info["_filename"])

        try:
            prep = ydl.prepare_filename(info)
            if prep:
                candidates.append(prep)
        except Exception:
            pass

    for cand in candidates:
        if cand and os.path.exists(cand):
            _, ext = os.path.splitext(cand)
            if ext.lower() not in skip_exts and os.path.getsize(cand) > 0:
                return cand
        if cand:
            stem = os.path.splitext(cand)[0]
            for ext in media_exts:
                p = stem + ext
                if os.path.exists(p) and os.path.getsize(p) > 0:
                    return p

    if work_dir and os.path.isdir(work_dir):
        found_files = []
        for root, _, files in os.walk(work_dir):
            for fname in files:
                fpath = os.path.join(root, fname)
                _, ext = os.path.splitext(fname)
                if ext.lower() in skip_exts:
                    continue
                if os.path.isfile(fpath) and os.path.getsize(fpath) > 0:
                    found_files.append((os.path.getsize(fpath), fpath))
        if found_files:
            found_files.sort(key=lambda x: x[0], reverse=True)
            return found_files[0][1]

    return None


def _cleanup_dir(dir_path: str):
    if not dir_path or not os.path.isdir(dir_path):
        return
    for root, dirs, files in os.walk(dir_path, topdown=False):
        for name in files:
            try:
                os.remove(os.path.join(root, name))
            except OSError:
                pass
        for name in dirs:
            try:
                os.rmdir(os.path.join(root, name))
            except OSError:
                pass
    try:
        os.rmdir(dir_path)
    except OSError:
        pass


def _build_quality_keyboard(selected_qualities: set = None):
    selected_qualities = selected_qualities or set()
    rows = []
    for i in range(0, len(NETFLIX_QUALITIES), 2):
        pair = NETFLIX_QUALITIES[i : i + 2]
        row = []
        for q in pair:
            q_str = str(q)
            mark = "☑️" if q_str in selected_qualities else "⬜"
            row.append(InlineKeyboardButton(f"{mark} {q}p", callback_data=f"nf_qtog|{q_str}"))
        rows.append(row)

    best_mark = "☑️" if "best" in selected_qualities else "⬜"
    rows.append([
        InlineKeyboardButton(f"{best_mark} Best Quality", callback_data="nf_qtog|best"),
        InlineKeyboardButton("➡️ Next (Audio)", callback_data="nf_qnext"),
    ])
    return InlineKeyboardMarkup(rows)


def _build_language_keyboard(available_langs: list, selected_langs: set, lang_tags: dict = None):
    """Build ordered language buttons one below another."""
    lang_tags = lang_tags or {}
    rows = []
    for lang in available_langs:
        is_checked = lang in selected_langs
        mark = "☑️" if is_checked else "⬜"
        short_tag = lang_tags.get(lang) or _lang_short_tag(lang)
        rows.append([
            InlineKeyboardButton(f"{mark} {short_tag} Audio", callback_data=f"nf_ltog|{lang}")
        ])

    rows.append([
        InlineKeyboardButton("🚀 Start Download with Selected", callback_data="nf_ldone")
    ])
    rows.append([
        InlineKeyboardButton("🌐 Download All Audio (Multi-Audio)", callback_data="nf_lall_dl")
    ])
    rows.append([
        InlineKeyboardButton("⬅️ Back to Quality", callback_data="nf_back_q")
    ])
    return InlineKeyboardMarkup(rows)


def register_netflix_handlers(
    app: Client,
    premium_check=None,
    admin_ids=None,
    settings_provider=None,
    database_channel_id=None,
    log_channel_id=None,
    user_links=None,
    **kwargs,
):
    """Register Netflix URL and download handlers."""
    admin_ids = set(admin_ids or [])
    if isinstance(user_links, dict):
        NETFLIX_USER_URLS.update(user_links)

    @app.on_callback_query(filters.regex(r"^nf_cancel_"))
    async def cancel_netflix_task(client, callback_query: CallbackQuery):
        uid = callback_query.from_user.id
        target_uid = int(callback_query.data.split("_")[2])
        if uid == target_uid or uid in admin_ids:
            NETFLIX_CANCEL_REQUESTS.add(target_uid)
            await callback_query.answer("⚠️ Cancellation requested...", show_alert=True)
        else:
            await callback_query.answer("❌ Not authorized.", show_alert=True)

    @app.on_message(
        filters.private
        & filters.regex(NETFLIX_URL_PATTERN)
        & ~filters.command(["start", "help", "settings", "cancel", "status"])
    )
    async def handle_netflix_url(client, message):
        user_id = message.from_user.id
        url_match = re.search(NETFLIX_URL_PATTERN, message.text or "")
        if not url_match:
            return
        url = url_match.group(0).rstrip(".,)")
        status_msg = await message.reply_text("⏳ Fetching Netflix video info...")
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
                info.get("title") or "Netflix Video", url=url, metadata=info
            )
            available_langs, lang_tags = extract_available_languages(info)
            NETFLIX_USER_URLS[user_id] = {
                "url": url,
                "title": norm_title,
                "info": info,
                "available_langs": available_langs,
                "lang_tags": lang_tags,
                "selected_qualities": {"best"},
                "selected_langs": {available_langs[0]} if available_langs else set(),
            }
            await status_msg.edit_text(
                f"🎬 <b>{html.escape(norm_title)}</b>\n\n👇 <b>Select quality (tick one or more):</b>",
                reply_markup=_build_quality_keyboard({"best"}),
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            await status_msg.edit_text(
                f"❌ Could not fetch Netflix info: <code>{html.escape(clean_ansi(exc)[:500])}</code>",
                parse_mode=ParseMode.HTML,
            )

    @app.on_callback_query(filters.regex(r"^nf_qtog\|"))
    async def toggle_netflix_quality(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        q_val = callback_query.data.split("|", 1)[1]
        data = NETFLIX_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the Netflix URL again.", show_alert=True)
            return

        selected_q = data.setdefault("selected_qualities", set())
        if q_val in selected_q:
            selected_q.remove(q_val)
        else:
            selected_q.add(q_val)

        await callback_query.message.edit_text(
            f"🎬 <b>{html.escape(data['title'])}</b>\n\n👇 <b>Select quality (tick one or more):</b>",
            reply_markup=_build_quality_keyboard(selected_q),
            parse_mode=ParseMode.HTML,
        )
        await callback_query.answer()

    @app.on_callback_query(filters.regex(r"^nf_qnext$"))
    async def select_netflix_quality_next(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        data = NETFLIX_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the Netflix URL again.", show_alert=True)
            return

        available_langs = data.get("available_langs") or ["default"]
        lang_tags = data.get("lang_tags") or {}
        ordered_q = [str(q) for q in NETFLIX_QUALITIES if str(q) in (data.get("selected_qualities") or set())]
        if "best" in (data.get("selected_qualities") or set()):
            ordered_q.append("best")
        if not ordered_q:
            ordered_q = ["best"]
        data["ordered_qualities"] = ordered_q

        if not data.get("selected_langs"):
            data["selected_langs"] = {available_langs[0]}

        await callback_query.message.edit_text(
            _build_language_prompt_text(available_langs, lang_tags, ordered_q),
            reply_markup=_build_language_keyboard(available_langs, data["selected_langs"], lang_tags),
            parse_mode=ParseMode.HTML,
        )
        await callback_query.answer()

    @app.on_callback_query(filters.regex(r"^nf_back_q$"))
    async def back_to_netflix_qualities(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        data = NETFLIX_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the Netflix URL again.", show_alert=True)
            return
        selected_q = data.get("selected_qualities") or {"best"}
        await callback_query.message.edit_text(
            f"🎬 <b>{html.escape(data['title'])}</b>\n\n👇 <b>Select quality (tick one or more):</b>",
            reply_markup=_build_quality_keyboard(selected_q),
            parse_mode=ParseMode.HTML,
        )
        await callback_query.answer()

    @app.on_callback_query(filters.regex(r"^nf_ltog\|"))
    async def toggle_netflix_language(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        lang = callback_query.data.split("|", 1)[1]
        data = NETFLIX_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the Netflix URL again.", show_alert=True)
            return

        selected = data.setdefault("selected_langs", set())
        if lang in selected:
            selected.remove(lang)
        else:
            selected.add(lang)

        available_langs = data.get("available_langs") or ["default"]
        lang_tags = data.get("lang_tags") or {}
        ordered_q = data.get("ordered_qualities") or ["best"]

        await callback_query.message.edit_text(
            _build_language_prompt_text(available_langs, lang_tags, ordered_q),
            reply_markup=_build_language_keyboard(available_langs, selected, lang_tags),
            parse_mode=ParseMode.HTML,
        )
        await callback_query.answer()

    @app.on_callback_query(filters.regex(r"^(nf_ldone|nf_lall_dl)$"))
    async def download_netflix_callback(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        data = NETFLIX_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the Netflix URL again.", show_alert=True)
            return
        if user_id in NETFLIX_ACTIVE_TASKS and user_id not in admin_ids:
            await callback_query.answer("⚠️ A Netflix task is already running.", show_alert=True)
            return

        ordered_q = data.get("ordered_qualities")
        if not ordered_q:
            q_set = data.get("selected_qualities") or {"best"}
            ordered_q = [str(q) for q in NETFLIX_QUALITIES if str(q) in q_set]
            if "best" in q_set:
                ordered_q.append("best")
            if not ordered_q:
                ordered_q = ["best"]

        available_langs = data.get("available_langs") or ["default"]
        lang_tags = data.get("lang_tags") or {}
        download_all_audio = callback_query.data == "nf_lall_dl"

        if download_all_audio:
            chosen_langs = list(available_langs)
        else:
            chosen_langs = [l for l in available_langs if l in (data.get("selected_langs") or set())]
            if not chosen_langs:
                chosen_langs = ["default"]

        NETFLIX_ACTIVE_TASKS.add(user_id)
        url = data["url"]
        norm_title = data["title"]
        info_meta = data.get("info") or {}

        task_id = f"{user_id}_{uuid.uuid4().hex[:8]}"
        work_dir = os.path.join("downloads", f"nf_{task_id}")
        os.makedirs(work_dir, exist_ok=True)
        outtmpl_path = os.path.join(work_dir, "%(autonumber)s_%(id)s.%(ext)s")

        try:
            await callback_query.message.delete()
        except Exception:
            pass

        lang_summary = (
            "Multi-Audio"
            if download_all_audio
            else ("Default" if chosen_langs == ["default"] else ", ".join(lang_tags.get(l) or _lang_short_tag(l) for l in chosen_langs))
        )
        cancel_keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("✖️ Cancel Task", callback_data=f"nf_cancel_{user_id}")
        ]])
        status_msg = await client.send_message(
            chat_id=callback_query.message.chat.id,
            text=(
                f"⏳ Starting Netflix download ({len(ordered_q)} quality) "
                f"[{html.escape(lang_summary)}]..."
            ),
            reply_markup=cancel_keyboard,
            parse_mode=ParseMode.HTML,
        )

        try:
            total_q = len(ordered_q)
            for idx, quality in enumerate(ordered_q, start=1):
                _raise_if_netflix_cancelled(user_id)
                start_ts = time.time()
                q_disp = "Best" if str(quality) == "best" else f"{quality}p"

                await status_msg.edit_text(
                    f"⏳ Downloading Netflix [{idx}/{total_q}] ({html.escape(q_disp)}) "
                    f"[{html.escape(lang_summary)}]...",
                    reply_markup=cancel_keyboard,
                    parse_mode=ParseMode.HTML,
                )

                opts = {
                    "format": build_netflix_format_string(quality, chosen_langs, all_audio=download_all_audio),
                    "outtmpl": outtmpl_path,
                    "noplaylist": False,
                    "nocheckcertificate": True,
                    "merge_output_format": "mp4",
                    "retries": 5,
                    "fragment_retries": 5,
                    "progress_hooks": [lambda _d: _raise_if_netflix_cancelled(user_id)],
                    "postprocessor_hooks": [lambda _d: _raise_if_netflix_cancelled(user_id)],
                }

                def run_dl():
                    _raise_if_netflix_cancelled(user_id)
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        inf = ydl.extract_info(url, download=True)
                        resolved = _resolve_downloaded_file(ydl, inf, work_dir, outtmpl_path)
                        return resolved, inf

                download_worker = asyncio.create_task(asyncio.to_thread(run_dl))
                while not download_worker.done():
                    _raise_if_netflix_cancelled(user_id)
                    await asyncio.sleep(0.2)
                downloaded_file, dl_info = await download_worker
                _raise_if_netflix_cancelled(user_id)
                if not downloaded_file or not os.path.exists(downloaded_file):
                    raise RuntimeError("Downloaded file not found.")

                ext = os.path.splitext(downloaded_file)[1].lstrip(".") or "mp4"
                active_info = dl_info
                if isinstance(dl_info, dict) and isinstance(dl_info.get("entries"), list) and dl_info["entries"]:
                    for ent in dl_info["entries"]:
                        if isinstance(ent, dict) and ent.get("title"):
                            active_info = ent
                            break

                final_title = normalize_media_title(
                    (active_info or {}).get("title") or norm_title,
                    url=url,
                    metadata=active_info or info_meta,
                )
                styled_name = generate_stylish_filename(
                    final_title, quality, extension=ext, url=url, languages=chosen_langs
                )
                final_path = os.path.join(work_dir, styled_name)
                if os.path.abspath(downloaded_file) != os.path.abspath(final_path):
                    if os.path.exists(final_path):
                        os.remove(final_path)
                    os.rename(downloaded_file, final_path)

                size_bytes = os.path.getsize(final_path)
                elapsed = time.time() - start_ts
                caption = build_full_caption(
                    final_title,
                    q_disp,
                    size_bytes,
                    elapsed,
                    url,
                    languages=chosen_langs,
                    lang_tags=lang_tags,
                )

                _raise_if_netflix_cancelled(user_id)
                await status_msg.edit_text(
                    f"⬆️ Uploading [{idx}/{total_q}] ({html.escape(q_disp)}) to Telegram ({format_size(size_bytes)})...",
                    reply_markup=cancel_keyboard,
                    parse_mode=ParseMode.HTML,
                )

                def netflix_upload_progress(current, total):
                    _raise_if_netflix_cancelled(user_id)

                try:
                    sent_msg = await client.send_video(
                        chat_id=callback_query.message.chat.id,
                        video=final_path,
                        file_name=styled_name,
                        caption=caption,
                        supports_streaming=True,
                        progress=netflix_upload_progress,
                    )
                except Exception:
                    _raise_if_netflix_cancelled(user_id)
                    sent_msg = await client.send_document(
                        chat_id=callback_query.message.chat.id,
                        document=final_path,
                        file_name=styled_name,
                        caption=caption,
                        progress=netflix_upload_progress,
                    )
                _raise_if_netflix_cancelled(user_id)

                if sent_msg and database_channel_id:
                    try:
                        await sent_msg.copy(chat_id=database_channel_id)
                    except Exception:
                        logger.exception("NETFLIX: failed to copy to database channel")

                try:
                    os.remove(final_path)
                except OSError:
                    pass

            try:
                await status_msg.delete()
            except Exception:
                pass
        except Exception as exc:
            try:
                if user_id in NETFLIX_CANCEL_REQUESTS or "cancel" in str(exc).lower():
                    await status_msg.edit_text("🛑 <b>Netflix task cancelled.</b> Download/upload stopped.")
                else:
                    await status_msg.edit_text(
                        f"❌ Netflix download failed: <code>{html.escape(clean_ansi(exc)[:600])}</code>",
                        parse_mode=ParseMode.HTML,
                    )
            except Exception:
                pass
        finally:
            NETFLIX_ACTIVE_TASKS.discard(user_id)
            NETFLIX_CANCEL_REQUESTS.discard(user_id)
            _cleanup_dir(work_dir)
