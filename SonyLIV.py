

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
import signal
import subprocess
import time
import urllib.request
import uuid
from urllib.parse import urlparse

import yt_dlp
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)

SONYLIV_USER_URLS = {}
SONYLIV_CANCEL_REQUESTS = set()
SONYLIV_ACTIVE_TASKS = set()
SONYLIV_ACTIVE_PROCS = {}
SONYLIV_QUALITIES = [280, 360, 480, 540, 720, 1080]
EPISODES_PER_PAGE = 10
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")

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


class TaskCancelledError(Exception):
    """Raised when a download or upload task is cancelled by user/admin."""


def _register_proc(user_id: int, proc: subprocess.Popen):
    procs = SONYLIV_ACTIVE_PROCS.setdefault(user_id, set())
    procs.add(proc)


def _unregister_proc(user_id: int, proc: subprocess.Popen):
    procs = SONYLIV_ACTIVE_PROCS.get(user_id)
    if procs:
        procs.discard(proc)


def _kill_user_procs(user_id: int):
    procs = list(SONYLIV_ACTIVE_PROCS.get(user_id) or [])
    for proc in procs:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:
            pass
    SONYLIV_ACTIVE_PROCS.pop(user_id, None)


def _check_cancelled(user_id: int):
    if user_id in SONYLIV_CANCEL_REQUESTS:
        _kill_user_procs(user_id)
        raise TaskCancelledError("Task cancelled by user.")


def _build_cancel_keyboard(target_uid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🛑 Cancel", callback_data=f"sl_cancel_{target_uid}")]
    ])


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


def _extract_episode_list(raw_info: dict, fallback_url: str) -> list[dict]:
    """Extract a clean list of episode items if raw_info contains entries."""
    if not isinstance(raw_info, dict):
        return []
    entries = raw_info.get("entries")
    if not isinstance(entries, list) or not entries:
        return []

    series_title = (
        raw_info.get("series")
        or raw_info.get("series_title")
        or raw_info.get("show")
        or raw_info.get("show_name")
        or raw_info.get("title")
        or "SonyLIV Series"
    )
    items = []
    for idx, ent in enumerate(entries, start=1):
        if not isinstance(ent, dict):
            continue
        ep_url = ent.get("webpage_url") or ent.get("url") or fallback_url
        if not str(ep_url).startswith(("http://", "https://")):
            ep_url = fallback_url
        ep_num = ent.get("episode_number") or ent.get("episode_num")
        try:
            ep_num_int = int(ep_num) if ep_num is not None else idx
        except (TypeError, ValueError):
            ep_num_int = idx
        season_num = ent.get("season_number") or ent.get("season") or raw_info.get("season_number") or 1
        try:
            season_num_int = max(1, int(season_num or 1))
        except (TypeError, ValueError):
            season_num_int = 1

        raw_ep_title = str(ent.get("title") or f"Episode {ep_num_int}").strip()
        if re.search(r"(?i)\bS\d{1,2}\s*E\d{1,3}\b", raw_ep_title):
            display_label = f"{ep_num_int}. {raw_ep_title}"
            norm_title = raw_ep_title
        else:
            display_label = f"{ep_num_int}. {series_title} S{season_num_int:02d}E{ep_num_int:02d}"
            norm_title = f"{series_title} S{season_num_int:02d}E{ep_num_int:02d} {raw_ep_title}".strip()

        merged_meta = dict(ent)
        for k in ("series", "series_title", "show", "show_name", "thumbnail"):
            if not merged_meta.get(k) and raw_info.get(k):
                merged_meta[k] = raw_info[k]
        merged_meta.setdefault("season_number", season_num_int)
        merged_meta.setdefault("episode_number", ep_num_int)

        items.append({
            "id": uuid.uuid4().hex[:8],
            "index": idx,
            "url": ep_url,
            "label": display_label[:64],
            "title": norm_title,
            "info": merged_meta,
        })
    return items


def _resolve_target_info(info: dict) -> dict:
    """If yt-dlp returns a playlist/collection/series container, pick the first playable entry."""
    if not isinstance(info, dict):
        return {}
    entries = info.get("entries")
    if isinstance(entries, list):
        for ent in entries:
            if isinstance(ent, dict) and (ent.get("formats") or ent.get("url") or ent.get("webpage_url") or ent.get("title")):
                merged = dict(ent)
                for k in ("series", "series_title", "show", "show_name", "thumbnail"):
                    if not merged.get(k) and info.get(k):
                        merged[k] = info[k]
                if not merged.get("title") and info.get("title"):
                    merged["title"] = info["title"]
                return merged
    return info


def _normalize_lang_code(raw_lang) -> str:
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


def extract_available_languages(info: dict) -> tuple[list, dict]:
    """Automatically detect all available languages in order from yt-dlp info."""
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
                    _add_lang(fmt.get("language") or fmt.get("lang") or "")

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


def _build_language_prompt_text(available_langs: list, lang_tags: dict) -> str:
    lang_tags = lang_tags or {}
    lang_list_str = ", ".join(
        lang_tags.get(l) or _lang_short_tag(l) for l in available_langs
    )
    return (
        f"✅ <b>Auto-detected Audio Languages:</b>\n"
        f"{html.escape(lang_list_str)}\n\n"
        f"👇 <b>Select your preferred quality:</b>"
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
        lang_tag = "." + ".".join(clean(_lang_short_tag(l)) for l in languages)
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
    lang_tags: dict = None,
) -> str:
    source = get_source_tag(url)
    lang_tags = lang_tags or {}
    lang_text = (
        "Default"
        if not languages or languages == ["default"]
        else ", ".join(lang_tags.get(l) or _lang_short_tag(l) for l in languages)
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


def build_sonyliv_format_string(quality: str, languages: list = None, all_audio: bool = False) -> str:
    """Build yt-dlp format selector supporting chosen resolution/audio and selected language(s)."""
    q = str(quality or "best").strip().lower().rstrip("p")
    selected_langs = [
        _normalize_lang_code(l)
        for l in (languages or [])
        if _normalize_lang_code(l) and _normalize_lang_code(l) != "default"
    ]

    if all_audio:
        lang_expr = "bestaudio"
    elif selected_langs:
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


def _run_cancellable_subprocess(cmd: list, user_id: int, timeout: int = 25):
    """Run subprocess (ffprobe/ffmpeg) that immediately terminates if cancelled."""
    _check_cancelled(user_id)
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    _register_proc(user_id, proc)
    deadline = time.time() + timeout
    try:
        while proc.poll() is None:
            if user_id in SONYLIV_CANCEL_REQUESTS:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise TaskCancelledError("Task cancelled by user.")
            if time.time() > deadline:
                proc.kill()
                raise TimeoutError("Subprocess timed out.")
            time.sleep(0.1)
        out, err = proc.communicate(timeout=2)
        _check_cancelled(user_id)
        return proc.returncode, out, err
    finally:
        _unregister_proc(user_id, proc)


def _get_video_duration_and_dims(file_path: str, meta: dict = None, user_id: int = None):
    """Return (duration_sec, width, height) using metadata first, falling back to ffprobe."""
    if user_id is not None:
        _check_cancelled(user_id)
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
            if user_id is not None:
                rc, stdout, _ = _run_cancellable_subprocess(cmd, user_id, timeout=20)
            else:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
                rc, stdout = res.returncode, res.stdout
            if rc == 0:
                for line in stdout.splitlines():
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
        except TaskCancelledError:
            raise
        except Exception:
            pass

    return max(0, duration), max(0, width), max(0, height)


def _fit_jpeg_thumb(src_image_path: str, dst_jpeg_path: str, user_id: int = None) -> str:
    """Convert/scale image to Telegram-friendly JPEG (<=320px side, <200KB)."""
    if user_id is not None:
        _check_cancelled(user_id)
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
        if user_id is not None:
            rc, _, _ = _run_cancellable_subprocess(cmd, user_id, timeout=20)
        else:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            rc = res.returncode
        if rc == 0 and os.path.exists(dst_jpeg_path) and os.path.getsize(dst_jpeg_path) > 0:
            return dst_jpeg_path
    except TaskCancelledError:
        raise
    except Exception:
        pass
    return None


def _prepare_video_thumbnail(
    file_path: str,
    meta: dict = None,
    duration_sec: int = 0,
    out_dir: str = "downloads",
    user_id: int = None,
):
    """Prefer original thumbnail; if unavailable, extract a frame at ~10s from the video."""
    if user_id is not None:
        _check_cancelled(user_id)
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
        if user_id is not None:
            _check_cancelled(user_id)
        try:
            req = urllib.request.Request(t_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp, open(raw_thumb, "wb") as out_f:
                out_f.write(resp.read())
            fitted = _fit_jpeg_thumb(raw_thumb, final_thumb, user_id=user_id)
            if fitted:
                return fitted
        except TaskCancelledError:
            raise
        except Exception:
            pass
        finally:
            if os.path.exists(raw_thumb):
                try:
                    os.remove(raw_thumb)
                except OSError:
                    pass

    if user_id is not None:
        _check_cancelled(user_id)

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
        if user_id is not None:
            rc, _, _ = _run_cancellable_subprocess(cmd, user_id, timeout=25)
        else:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
            rc = res.returncode
        if rc == 0 and os.path.exists(final_thumb) and os.path.getsize(final_thumb) > 0:
            return final_thumb
    except TaskCancelledError:
        raise
    except Exception:
        pass

    return None


def _build_episode_list_keyboard(episodes: list, selected_ids: set, page: int = 0) -> InlineKeyboardMarkup:
    """Build interactive episode checklist with pagination and page download button."""
    total_pages = max(1, (len(episodes) + EPISODES_PER_PAGE - 1) // EPISODES_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    start = page * EPISODES_PER_PAGE
    end = start + EPISODES_PER_PAGE
    page_items = episodes[start:end]

    rows = []
    for ep in page_items:
        ep_id = ep["id"]
        checked = ep_id in selected_ids
        mark = "☑️" if checked else "⬜"
        rows.append([
            InlineKeyboardButton(f"{mark} {ep['label']}", callback_data=f"sl_eptog|{ep_id}|{page}")
        ])

    rows.append([
        InlineKeyboardButton(
            f"⬇️ Download Selected ({len(selected_ids)})",
            callback_data=f"sl_epdl|{page}",
        )
    ])

    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton("«", callback_data=f"sl_eppg|{page - 1}"))
    nav_row.append(InlineKeyboardButton(f"Page {page + 1}/{total_pages}", callback_data="sl_epnoop"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton("»", callback_data=f"sl_eppg|{page + 1}"))
    rows.append(nav_row)

    return InlineKeyboardMarkup(rows)


def _build_episode_list_text(title: str, total_episodes: int, selected_count: int) -> str:
    return (
        f"🎬 <b>{html.escape(title)}</b>\n"
        f"📺 <b>Total Episodes Found:</b> {total_episodes}\n"
        f"☑️ <b>Selected:</b> {selected_count}\n\n"
        f"👇 <b>Tick episodes to download:</b>"
    )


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


def _build_language_keyboard(available_langs: list, selected_langs: set, lang_tags: dict = None):
    """Build ordered language buttons one below another (e.g., MAL Audio, then TAM Audio)."""
    lang_tags = lang_tags or {}
    rows = []
    for lang in available_langs:
        is_checked = lang in selected_langs
        mark = "☑️" if is_checked else "⬜"
        short_tag = lang_tags.get(lang) or _lang_short_tag(lang)
        rows.append([
            InlineKeyboardButton(f"{mark} {short_tag} Audio", callback_data=f"sl_ltog|{lang}")
        ])

    rows.append([
        InlineKeyboardButton("🚀 Start Download with Selected", callback_data="sl_ldone")
    ])
    rows.append([
        InlineKeyboardButton("🌐 Download All Audio (Multi-Audio)", callback_data="sl_lall_dl")
    ])
    rows.append([
        InlineKeyboardButton("⬅️ Back to Quality", callback_data="sl_back_q")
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
            _kill_user_procs(target_uid)
            await callback_query.answer("🛑 Cancelling download/upload...", show_alert=False)
            try:
                await callback_query.message.edit_text(
                    custom_emoji_text("🛑 <b>Cancelling task...</b>"),
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass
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
                "nocheckcertificate": True,
            }

            def extract():
                with yt_dlp.YoutubeDL(opts) as ydl:
                    raw_info = ydl.extract_info(url, download=False)
                    episodes = _extract_episode_list(raw_info, url)
                    first_info = _resolve_target_info(raw_info)
                    return episodes, first_info, raw_info

            episodes, info, raw_info = await asyncio.to_thread(extract)
            available_langs, lang_tags = extract_available_languages(raw_info or info)

            if len(episodes) > 1:
                series_title = str(
                    (raw_info or {}).get("series")
                    or (raw_info or {}).get("title")
                    or info.get("title")
                    or "SonyLIV Web Series"
                ).strip()
                SONYLIV_USER_URLS[user_id] = {
                    "url": url,
                    "title": series_title,
                    "info": info,
                    "episodes": episodes,
                    "selected_episodes": set(),
                    "download_queue": [],
                    "available_langs": available_langs,
                    "lang_tags": lang_tags,
                    "selected_quality": None,
                    "selected_langs": {available_langs[0]} if available_langs else set(),
                }
                await status_msg.edit_text(
                    custom_emoji_text(_build_episode_list_text(series_title, len(episodes), 0)),
                    reply_markup=_build_episode_list_keyboard(episodes, set(), page=0),
                    parse_mode=ParseMode.HTML,
                )
                return

            target_info = episodes[0]["info"] if len(episodes) == 1 else info
            target_url = (episodes[0]["url"] if len(episodes) == 1 else None) or target_info.get("webpage_url") or target_info.get("url") or url
            if not str(target_url).startswith(("http://", "https://")):
                target_url = url
            norm_title = normalize_media_title(
                target_info.get("title") or (raw_info or {}).get("title") or "SonyLIV Video",
                url=url,
                metadata=target_info,
            )
            SONYLIV_USER_URLS[user_id] = {
                "url": target_url,
                "title": norm_title,
                "info": target_info,
                "episodes": [],
                "selected_episodes": set(),
                "download_queue": [],
                "available_langs": available_langs,
                "lang_tags": lang_tags,
                "selected_quality": None,
                "selected_langs": {available_langs[0]} if available_langs else set(),
            }
            await status_msg.edit_text(
                custom_emoji_text(f"🎬 <b>{html.escape(norm_title)}</b>\n\n👇 <b>Select quality:</b>"),
                reply_markup=_build_quality_keyboard(),
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            await status_msg.edit_text(
                custom_emoji_text(f"❌ Could not fetch SonyLIV info: <code>{html.escape(clean_ansi(exc)[:500])}</code>"),
                parse_mode=ParseMode.HTML,
            )

    @app.on_callback_query(filters.regex(r"^sl_epnoop$"))
    async def noop_sonyliv_episode_page(client, callback_query: CallbackQuery):
        await callback_query.answer()

    @app.on_callback_query(filters.regex(r"^sl_eppg\|"))
    async def paginate_sonyliv_episodes(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        page = int(callback_query.data.split("|")[1])
        data = SONYLIV_USER_URLS.get(user_id)
        if not data or not data.get("episodes"):
            await callback_query.answer("❌ Link expired. Send the URL again.", show_alert=True)
            return

        episodes = data["episodes"]
        selected = data.setdefault("selected_episodes", set())
        await callback_query.message.edit_text(
            custom_emoji_text(_build_episode_list_text(data["title"], len(episodes), len(selected))),
            reply_markup=_build_episode_list_keyboard(episodes, selected, page=page),
            parse_mode=ParseMode.HTML,
        )
        await callback_query.answer()

    @app.on_callback_query(filters.regex(r"^sl_eptog\|"))
    async def toggle_sonyliv_episode(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        parts = callback_query.data.split("|")
        ep_id = parts[1]
        page = int(parts[2]) if len(parts) > 2 else 0
        data = SONYLIV_USER_URLS.get(user_id)
        if not data or not data.get("episodes"):
            await callback_query.answer("❌ Link expired. Send the URL again.", show_alert=True)
            return

        selected = data.setdefault("selected_episodes", set())
        if ep_id in selected:
            selected.remove(ep_id)
        else:
            selected.add(ep_id)

        episodes = data["episodes"]
        await callback_query.message.edit_text(
            custom_emoji_text(_build_episode_list_text(data["title"], len(episodes), len(selected))),
            reply_markup=_build_episode_list_keyboard(episodes, selected, page=page),
            parse_mode=ParseMode.HTML,
        )
        await callback_query.answer()

    @app.on_callback_query(filters.regex(r"^sl_epdl\|"))
    async def proceed_selected_sonyliv_episodes(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        parts = callback_query.data.split("|")
        page = int(parts[1]) if len(parts) > 1 else 0
        data = SONYLIV_USER_URLS.get(user_id)
        if not data or not data.get("episodes"):
            await callback_query.answer("❌ Link expired. Send the URL again.", show_alert=True)
            return

        episodes = data["episodes"]
        selected_ids = data.get("selected_episodes") or set()
        if not selected_ids:
            start = page * EPISODES_PER_PAGE
            end = start + EPISODES_PER_PAGE
            chosen_eps = episodes[start:end]
        else:
            chosen_eps = [ep for ep in episodes if ep["id"] in selected_ids]

        if not chosen_eps:
            await callback_query.answer("⚠️ No episodes found to download.", show_alert=True)
            return

        data["download_queue"] = chosen_eps
        first_ep = chosen_eps[0]
        data["url"] = first_ep["url"]
        data["title"] = first_ep["title"]
        data["info"] = first_ep["info"]

        header = (
            f"🎬 <b>{html.escape(first_ep['title'])}</b>\n"
            f"📦 <b>Queued Episodes:</b> {len(chosen_eps)}\n\n"
            f"👇 <b>Select quality:</b>"
        )
        await callback_query.message.edit_text(
            custom_emoji_text(header),
            reply_markup=_build_quality_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        await callback_query.answer()

    @app.on_callback_query(filters.regex(r"^sl_q\|"))
    async def select_sonyliv_quality(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        quality = callback_query.data.split("|")[1]
        data = SONYLIV_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the URL again.", show_alert=True)
            return

        available_langs = data.get("available_langs") or ["default"]
        lang_tags = data.get("lang_tags") or {}
        data["selected_quality"] = quality
        if not data.get("selected_langs"):
            data["selected_langs"] = {available_langs[0]}

        await callback_query.message.edit_text(
            custom_emoji_text(_build_language_prompt_text(available_langs, lang_tags)),
            reply_markup=_build_language_keyboard(available_langs, data["selected_langs"], lang_tags),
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
            custom_emoji_text(f"🎬 <b>{html.escape(data['title'])}</b>\n\n👇 <b>Select quality:</b>"),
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
        lang_tags = data.get("lang_tags") or {}

        await callback_query.message.edit_text(
            custom_emoji_text(_build_language_prompt_text(available_langs, lang_tags)),
            reply_markup=_build_language_keyboard(available_langs, selected, lang_tags),
            parse_mode=ParseMode.HTML,
        )
        await callback_query.answer()

    @app.on_callback_query(filters.regex(r"^(sl_ldone|sl_lall_dl)$"))
    async def download_sonyliv_callback(client, callback_query: CallbackQuery):
        user_id = callback_query.from_user.id
        data = SONYLIV_USER_URLS.get(user_id)
        if not data:
            await callback_query.answer("❌ Link expired. Send the URL again.", show_alert=True)
            return
        if user_id in SONYLIV_ACTIVE_TASKS and user_id not in admin_ids:
            await callback_query.answer("⚠️ A task is already running.", show_alert=True)
            return

        SONYLIV_CANCEL_REQUESTS.discard(user_id)
        _kill_user_procs(user_id)
        SONYLIV_ACTIVE_TASKS.add(user_id)

        quality = data.get("selected_quality") or "best"
        available_langs = data.get("available_langs") or ["default"]
        lang_tags = data.get("lang_tags") or {}
        download_all_audio = callback_query.data == "sl_lall_dl"

        if download_all_audio:
            chosen_langs = list(available_langs)
        else:
            chosen_langs = [l for l in available_langs if l in (data.get("selected_langs") or set())]
            if not chosen_langs:
                chosen_langs = ["default"]

        queue_items = data.get("download_queue") or [
            {
                "url": data["url"],
                "title": data["title"],
                "info": data.get("info") or {},
            }
        ]
        os.makedirs("downloads", exist_ok=True)
        cancel_markup = _build_cancel_keyboard(user_id)

        try:
            await callback_query.message.delete()
        except Exception:
            pass

        quality_label = "MP3 Audio" if str(quality).lower() in ("mp3", "audio") else str(quality)
        lang_summary = (
            "Multi-Audio"
            if download_all_audio
            else ("Default" if chosen_langs == ["default"] else ", ".join(lang_tags.get(l) or _lang_short_tag(l) for l in chosen_langs))
        )
        status_msg = await client.send_message(
            chat_id=callback_query.message.chat.id,
            text=(
                custom_emoji_text(f"⏳ Starting download ({html.escape(quality_label)}) "
                f"[{html.escape(lang_summary)}]...")
            ),
            reply_markup=cancel_markup,
            parse_mode=ParseMode.HTML,
        )

        cancel_watcher = None

        async def _safe_edit(text_val: str, reply_markup=cancel_markup):
            if user_id in SONYLIV_CANCEL_REQUESTS:
                return
            try:
                await status_msg.edit_text(custom_emoji_text(text_val), reply_markup=reply_markup, parse_mode=ParseMode.HTML)
            except Exception:
                pass

        async def _watch_cancel_flag():
            """Poll cancel flag so cancellation triggers even between progress ticks."""
            while user_id in SONYLIV_ACTIVE_TASKS:
                if user_id in SONYLIV_CANCEL_REQUESTS:
                    _kill_user_procs(user_id)
                    return
                await asyncio.sleep(0.25)

        cancel_watcher = asyncio.create_task(_watch_cancel_flag())

        try:
            for item_idx, item in enumerate(queue_items, start=1):
                _check_cancelled(user_id)
                start_ts = time.time()
                url = item["url"]
                norm_title = item["title"]
                info_meta = item.get("info") or {}
                outtmpl_path = f"downloads/{user_id}_{item_idx}_%(title)s.%(ext)s"
                file_path = None
                thumb_path = None
                last_edit_ts = [0.0]
                batch_prefix = f"[{item_idx}/{len(queue_items)}] " if len(queue_items) > 1 else ""

                def _dl_progress_hook(d: dict):
                    _check_cancelled(user_id)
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
                            f"⬇️ <b>{html.escape(batch_prefix)}Downloading ({html.escape(quality_label)})...</b>\n"
                            f"<code>[{bar}] {pct:.1f}%</code>\n"
                            f"📦 <b>Size:</b> {format_size(downloaded)} / {format_size(total) if total else 'Unknown'}\n"
                            f"🚀 <b>Bitrate / Speed:</b> {html.escape(format_bitrate(speed))}\n"
                            f"⏳ <b>ETA:</b> {eta_str}"
                        )
                        try:
                            asyncio.run_coroutine_threadsafe(_safe_edit(msg_text), asyncio.get_running_loop())
                        except RuntimeError:
                            pass
                    elif status == "finished":
                        _check_cancelled(user_id)
                        msg_text = (
                            f"⚙️ <b>{html.escape(batch_prefix)}Processing downloaded file ({html.escape(quality_label)})...</b>\n"
                            f"<code>[████████████] 100.0%</code>"
                        )
                        try:
                            asyncio.run_coroutine_threadsafe(_safe_edit(msg_text), asyncio.get_running_loop())
                        except RuntimeError:
                            pass

                up_state = {"last_ts": 0.0, "last_bytes": 0}

                async def _upload_progress(current: int, total: int):
                    _check_cancelled(user_id)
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
                        f"⬆️ <b>{html.escape(batch_prefix)}Uploading to Telegram ({html.escape(quality_label)})...</b>\n"
                        f"<code>[{bar}] {pct:.1f}%</code>\n"
                        f"📦 <b>Uploaded:</b> {format_size(current)} / {format_size(total) if total else 'Unknown'}\n"
                        f"📡 <b>Upload Bitrate / Speed:</b> {html.escape(format_bitrate(speed))}"
                    )
                    await _safe_edit(msg_text)

                try:
                    _check_cancelled(user_id)
                    is_audio = str(quality).lower() in ("mp3", "audio")
                    opts = {
                        "format": build_sonyliv_format_string(quality, chosen_langs, all_audio=download_all_audio),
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
                        _check_cancelled(user_id)
                        with yt_dlp.YoutubeDL(opts) as ydl:
                            inf = ydl.extract_info(url, download=True)
                            _check_cancelled(user_id)
                            resolved_inf = _resolve_target_info(inf)
                            return _resolve_downloaded_file(ydl, resolved_inf, outtmpl_path), resolved_inf

                    downloaded_file, dl_info = await asyncio.to_thread(run_dl)
                    _check_cancelled(user_id)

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

                    _check_cancelled(user_id)
                    size_bytes = os.path.getsize(file_path)
                    elapsed = time.time() - start_ts
                    caption = build_full_caption(
                        final_title,
                        quality_label,
                        size_bytes,
                        elapsed,
                        url,
                        languages=chosen_langs,
                        lang_tags=lang_tags,
                    )

                    _check_cancelled(user_id)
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
                            _get_video_duration_and_dims, file_path, merged_meta, user_id
                        )
                        _check_cancelled(user_id)
                        thumb_path = await asyncio.to_thread(
                            _prepare_video_thumbnail, file_path, merged_meta, video_duration, "downloads", user_id
                        )
                        _check_cancelled(user_id)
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

                    _check_cancelled(user_id)
                    if sent_msg and database_channel_id:
                        try:
                            await sent_msg.copy(chat_id=database_channel_id)
                        except Exception:
                            logger.exception("SonyLIV: failed to copy to database channel")
                finally:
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

            try:
                await status_msg.delete()
            except Exception:
                pass
        except TaskCancelledError:
            try:
                await status_msg.edit_text(custom_emoji_text("🛑 <b>Download / Upload cancelled.</b>"), parse_mode=ParseMode.HTML)
            except Exception:
                pass
        except Exception as exc:
            if user_id in SONYLIV_CANCEL_REQUESTS:
                try:
                    await status_msg.edit_text(custom_emoji_text("🛑 <b>Download / Upload cancelled.</b>"), parse_mode=ParseMode.HTML)
                except Exception:
                    pass
            else:
                try:
                    await status_msg.edit_text(
                        custom_emoji_text(f"❌ SonyLIV download failed: <code>{html.escape(clean_ansi(exc)[:600])}</code>"),
                        parse_mode=ParseMode.HTML,
                    )
                except Exception:
                    pass
        finally:
            if cancel_watcher and not cancel_watcher.done():
                cancel_watcher.cancel()
            _kill_user_procs(user_id)
            SONYLIV_ACTIVE_TASKS.discard(user_id)
            SONYLIV_CANCEL_REQUESTS.discard(user_id)
