"""Duration-limited HLS/HTTP recording, playlist management, and Telegram upload.

The recording handlers are registered by bot.py. It captures only publicly
accessible, authorized streams; DRM protection is not bypassed.
"""

import asyncio
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import time
import urllib.request
from urllib.parse import urljoin, urlparse

from pyrogram import filters
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

log = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "recordings")
DB_PATH = os.path.join(BASE_DIR, "recordings.sqlite3")

ADMINS = {1727225499}

SEGMENT_SECONDS = 40 * 60
MAX_URL_RECORD_SECONDS = 3600
MAX_RECORD_SECONDS = 24 * 60 * 60
MAX_PLAYLIST_BYTES = 30 * 1024 * 1024
MAX_USER_TASKS = 2
CHANNELS_PER_PAGE = 8
THUMB_SEEK_SECONDS = int(os.environ.get("THUMB_SEEK_SECONDS", "5"))
FORCE_SUB_CHANNEL = os.environ.get("FORCE_SUB_CHANNEL", "Allu_Otts").lstrip("@").strip()

NO_SUB_MESSAGE = (
    "🔒 You haven't subscribed yet.\n\n"
    "Check /plan and contact the owner to get a subscription."
)

os.makedirs(OUTPUT_DIR, exist_ok=True)

# Active recording/upload tasks keyed by (user_id, task_id) -> task_state dict
ACTIVE_RECORDING_TASKS = {}
CHANNEL_LIST_SESSIONS = {}


def _db_connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _init_db():
    with _db_connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS playlists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                url TEXT NOT NULL UNIQUE,
                added_by INTEGER NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                playlist_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                stream_url TEXT NOT NULL,
                headers TEXT DEFAULT '',
                group_title TEXT DEFAULT '',
                UNIQUE(playlist_id, name, stream_url),
                FOREIGN KEY(playlist_id) REFERENCES playlists(id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS premium_users (
                user_id INTEGER PRIMARY KEY,
                expires_at REAL NOT NULL,
                added_by INTEGER NOT NULL,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS rec_premium_users (
                user_id INTEGER PRIMARY KEY,
                added_by INTEGER NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()


def _parse_duration(value: str, max_seconds: int = MAX_RECORD_SECONDS) -> int:
    try:
        parts = [int(part) for part in value.split(":")]
    except (TypeError, ValueError):
        raise ValueError("Invalid duration")
    if len(parts) == 3:
        hours, minutes, seconds = parts
        if minutes > 59 or seconds > 59:
            raise ValueError("Invalid HH:MM:SS duration")
        total = hours * 3600 + minutes * 60 + seconds
    elif len(parts) == 2:
        minutes, seconds = parts
        if seconds > 59:
            raise ValueError("Invalid MM:SS duration")
        total = minutes * 60 + seconds
    elif len(parts) == 1:
        total = parts[0]
    else:
        raise ValueError("Invalid duration")
    if not 1 <= total <= max_seconds:
        raise ValueError(f"Duration must be between 1 and {max_seconds} seconds")
    return total


def _safe_title(value: str) -> str:
    value = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", value or "recording")
    value = re.sub(r"\s+", " ", value).strip(" ._")
    return (value or "recording")[:120]


def _format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _format_eta(seconds: float) -> str:
    if seconds is None or seconds < 0 or seconds == float("inf"):
        return "--:--"
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _build_hexagon_bar(percent: float, length: int = 12) -> str:
    clamped = max(0.0, min(100.0, float(percent)))
    filled = int(round((clamped / 100.0) * length))
    filled = max(0, min(length, filled))
    return ("⬢" * filled) + ("⬡" * (length - filled))


def _default_human_bytes(num_bytes: int) -> str:
    value = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return "0 B"


def _build_video_caption(
    title: str,
    channel_name: str,
    channel_id,
    duration_text: str,
    size_text: str,
    part_index=None,
    total_parts=None,
    footer_text: str = "",
):
    title_line = (
        f"{title} (Part {part_index}/{total_parts})"
        if total_parts and total_parts > 1
        else title
    )
    footer = footer_text or (
        "\n> Powered by Anujith & Vishnu❤️\n"
        "> @Allu_Otts"
    )
    return (
        f"🎬 Title: {title_line}\n\n"
        f"📺 Channel Name 😊 {channel_name}\n"
        f"🆔 Channel ID: `{channel_id}`\n"
        f"🕒 Time: {duration_text}\n"
        f"📦 Size: `{size_text}`"
        f"{footer}"
    )


def _save_playlist(title: str, url: str, added_by: int) -> int:
    with _db_connect() as conn:
        conn.execute(
            "INSERT INTO playlists(title,url,added_by) VALUES(?,?,?) "
            "ON CONFLICT(url) DO UPDATE SET title=excluded.title, added_by=excluded.added_by",
            (title, url, int(added_by)),
        )
        row = conn.execute("SELECT id FROM playlists WHERE url=?", (url,)).fetchone()
        conn.commit()
        return int(row["id"])


def _replace_channels(playlist_id: int, channels: list) -> int:
    with _db_connect() as conn:
        conn.execute("DELETE FROM channels WHERE playlist_id=?", (playlist_id,))
        conn.executemany(
            "INSERT OR IGNORE INTO channels(playlist_id,name,stream_url,headers,group_title) "
            "VALUES(?,?,?,?,?)",
            [(playlist_id, n, u, h, g) for n, u, h, g in channels],
        )
        count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM channels WHERE playlist_id=?", (playlist_id,)
        ).fetchone()["cnt"]
        conn.commit()
        return int(count)


def _search_channels(query: str):
    with _db_connect() as conn:
        return conn.execute(
            "SELECT c.id, c.name, c.group_title, p.title AS playlist_title "
            "FROM channels c JOIN playlists p ON p.id=c.playlist_id "
            "WHERE c.name LIKE ? OR c.group_title LIKE ? "
            "ORDER BY c.name COLLATE NOCASE",
            (f"%{query}%", f"%{query}%"),
        ).fetchall()


def _get_channel(channel_id: int):
    with _db_connect() as conn:
        return conn.execute(
            "SELECT c.id, c.name, c.stream_url, c.headers, c.group_title, p.title AS playlist_title "
            "FROM channels c JOIN playlists p ON p.id=c.playlist_id WHERE c.id=?",
            (int(channel_id),),
        ).fetchone()


def _parse_m3u(content: str, base_url: str):
    result = []
    pending_name = None
    group = ""
    headers = {}
    for raw in content.replace("\r", "").split("\n"):
        line = raw.strip().lstrip("\ufeff")
        if not line:
            continue
        if line.startswith("#EXTINF:"):
            meta = line[len("#EXTINF:"):]
            parts = meta.split(",", 1)
            pending_name = parts[-1].strip().strip('"') if len(parts) > 1 else "Unnamed channel"
            match = re.search(r'group-title="([^"]*)"', meta, re.I)
            group = match.group(1).strip() if match else ""
            headers = {}
        elif line.startswith("#EXTVLCOPT:"):
            option = line.split(":", 1)[1]
            if "=" in option:
                key, value = option.split("=", 1)
                key, value = key.strip().lower(), value.strip()
                if key in ("http-user-agent", "http-referrer", "http-referer"):
                    headers["User-Agent" if key == "http-user-agent" else "Referer"] = value
        elif line.startswith("#EXTHTTP:"):
            try:
                extra = json.loads(line.split(":", 1)[1])
                if isinstance(extra, dict):
                    headers.update({str(k): str(v) for k, v in extra.items()})
            except Exception:
                pass
        elif not line.startswith("#") and pending_name is not None:
            header_text = "\r\n".join(f"{k}: {v}" for k, v in headers.items())
            result.append(
                (
                    pending_name[:250] or "Unnamed channel",
                    urljoin(base_url, line),
                    header_text,
                    group[:120],
                )
            )
            pending_name, group, headers = None, "", {}
    return result


def _fetch_playlist(url: str) -> str:
    request = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 (compatible; PlaylistReader/1.0)"}
    )
    with urllib.request.urlopen(request, timeout=35) as response:
        raw = response.read(MAX_PLAYLIST_BYTES + 1)
    if len(raw) > MAX_PLAYLIST_BYTES:
        raise RuntimeError("Playlist exceeds the 30 MB import limit.")
    return raw.decode("utf-8-sig", errors="replace")


def _extract_thumbnail(video_path: str, seek_seconds: int = THUMB_SEEK_SECONDS):
    if not shutil.which("ffmpeg"):
        return None
    thumb_path = video_path + ".thumb.jpg"
    for ss in [max(1, int(seek_seconds)), 0]:
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-ss", str(ss),
            "-i", video_path,
            "-frames:v", "1",
            "-vf", "scale=640:-1:force_original_aspect_ratio=decrease",
            "-q:v", "2",
            thumb_path,
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=30)
            if res.returncode == 0 and os.path.isfile(thumb_path) and os.path.getsize(thumb_path) > 512:
                return thumb_path
        except Exception:
            log.exception("Thumbnail extraction failed at ss=%s", ss)
    return None


def _split_recording(path: str):
    if not shutil.which("ffmpeg"):
        return [path]
    stem, _ = os.path.splitext(path)
    pattern = stem + ".part%03d.mp4"
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", path, "-map", "0:v?", "-map", "0:a?", "-c", "copy",
        "-f", "segment", "-segment_time", str(SEGMENT_SECONDS),
        "-reset_timestamps", "1", "-segment_format", "mp4", pattern,
    ]
    try:
        completed = subprocess.run(cmd, capture_output=True, timeout=1800)
        parent = os.path.dirname(path) or "."
        parts = sorted(
            os.path.join(parent, n)
            for n in os.listdir(parent)
            if n.startswith(os.path.basename(stem) + ".part") and n.endswith(".mp4")
        )
        parts = [p for p in parts if os.path.isfile(p) and os.path.getsize(p) > 1024]
        if completed.returncode == 0 and parts:
            return parts
    except Exception:
        log.exception("Could not split recording")
    return [path]


def _channel_list_keyboard(token: str, rows, page: int) -> InlineKeyboardMarkup:
    start = page * CHANNELS_PER_PAGE
    visible = rows[start : start + CHANNELS_PER_PAGE]
    keyboard = []
    for row in visible:
        channel_id = row["id"]
        name = row["name"]
        group = row["group_title"]
        label = f"🆔 {channel_id} — {name}"
        if group:
            label += f" [{group}]"
        keyboard.append(
            [InlineKeyboardButton(label[:60], callback_data=f"cl|s|{token}|{channel_id}")]
        )

    total_pages = max(1, (len(rows) + CHANNELS_PER_PAGE - 1) // CHANNELS_PER_PAGE)
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("❮ BACK", callback_data=f"cl|p|{token}|{page - 1}"))
    nav.append(InlineKeyboardButton("PAGE", callback_data="cl|noop"))
    nav.append(InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="cl|noop"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton("NEXT ❯", callback_data=f"cl|p|{token}|{page + 1}"))
    if nav:
        keyboard.append(nav)
    return InlineKeyboardMarkup(keyboard)


def _cancel_keyboard(user_id: int, task_id: str, label: str = "✖️ Cancel Recording") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(label, callback_data=f"cancel_rec_{user_id}_{task_id}")]]
    )


async def _terminate_process(process):
    if process and process.returncode is None:
        try:
            process.terminate()
            await asyncio.wait_for(process.wait(), timeout=3)
        except Exception:
            try:
                process.kill()
                await process.wait()
            except Exception:
                pass


def _cleanup_task_files(state: dict, user_thumbnails: dict):
    for thumb in list(state.get("thumbs") or ()):
        try:
            if thumb and os.path.isfile(thumb) and thumb not in user_thumbnails.values():
                os.remove(thumb)
        except OSError:
            pass
    output_path = state.get("output_path")
    for item in list(state.get("parts") or ()):
        if item != output_path and item and os.path.isfile(item):
            try:
                os.remove(item)
            except OSError:
                pass
    if output_path and os.path.isfile(output_path):
        try:
            os.remove(output_path)
        except OSError:
            pass


async def _force_cancel_state(state: dict, user_thumbnails: dict):
    """Stop the recorder and uploader before removing temporary files."""
    state["cancelled"] = True

    cancel_event = state.get("event")
    if cancel_event:
        try:
            cancel_event.set()
        except Exception:
            log.exception("Could not signal recording cancellation")

    # Stop ffmpeg first so it cannot keep writing to files during cleanup.
    await _terminate_process(state.get("process"))

    current = asyncio.current_task()
    upload_task = state.get("upload_task")
    if upload_task and upload_task is not current and not upload_task.done():
        upload_task.cancel()
        try:
            await asyncio.wait_for(asyncio.gather(upload_task, return_exceptions=True), timeout=5)
        except asyncio.TimeoutError:
            log.warning("Upload task did not stop promptly after cancellation")

    worker_task = state.get("worker_task")
    if worker_task and worker_task is not current and not worker_task.done():
        worker_task.cancel()
        try:
            await asyncio.wait_for(asyncio.gather(worker_task, return_exceptions=True), timeout=5)
        except asyncio.TimeoutError:
            log.warning("Recording worker did not stop promptly after cancellation")

    _cleanup_task_files(state, user_thumbnails)


def _data_prefix_filter(prefix: str):
    if hasattr(filters, "create"):
        return filters.create(
            lambda _, __, q: bool(getattr(q, "data", None) and str(q.data).startswith(prefix))
        )
    escaped = re.escape(prefix)
    return filters.regex(rf"^{escaped}")


def register_recording_handlers(app, bot_globals):
    """Register recording, playlist, premium, and instant-cancel handlers on Pyrogram app."""
    _init_db()

    banned_users = bot_globals.get("BANNED_USERS", set())
    admin_ids = set(ADMINS)
    for item in bot_globals.get("ADMIN_IDS", set()) or ():
        try:
            admin_ids.add(int(item))
        except (TypeError, ValueError):
            pass
    owner_id = int(bot_globals.get("OWNER_ID", 0) or 0)
    if owner_id:
        admin_ids.add(owner_id)

    register_task = bot_globals["register_task"]
    finish_task = bot_globals["finish_task"]
    task_cancelled = bot_globals["task_cancelled"]
    raise_if_task_cancelled = bot_globals["raise_if_task_cancelled"]
    get_video_info = bot_globals["get_video_info"]
    generate_thumbnail = bot_globals["generate_thumbnail"]
    user_thumbnails = bot_globals.get("USER_THUMBNAILS", {})
    human_bytes = bot_globals.get("human_bytes", _default_human_bytes)
    footer = bot_globals.get("get_branding_footer", lambda: "\n> Powered by Anujith & Vishnu❤️\n> @Allu_Otts")
    is_user_subscribed = bot_globals.get("is_user_in_force_sub_channel")

    def is_admin(uid: int) -> bool:
        return int(uid or 0) in admin_ids

    def add_premium(user_id: int, days: int, added_by: int) -> float:
        expires_at = time.time() + (days * 86400)
        with _db_connect() as conn:
            conn.execute(
                "INSERT INTO premium_users(user_id, expires_at, added_by) VALUES(?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET expires_at=excluded.expires_at, "
                "added_by=excluded.added_by, updated_at=CURRENT_TIMESTAMP",
                (int(user_id), float(expires_at), int(added_by)),
            )
            conn.commit()
        return expires_at

    def remove_premium(user_id: int) -> bool:
        with _db_connect() as conn:
            cur = conn.execute("DELETE FROM premium_users WHERE user_id=?", (int(user_id),))
            conn.commit()
            return cur.rowcount > 0

    def has_active_premium(user_id: int) -> bool:
        uid = int(user_id or 0)
        if is_admin(uid):
            return True
        now = time.time()
        with _db_connect() as conn:
            row = conn.execute(
                "SELECT expires_at FROM premium_users WHERE user_id=?", (uid,)
            ).fetchone()
            if not row:
                return False
            if float(row["expires_at"]) <= now:
                conn.execute("DELETE FROM premium_users WHERE user_id=?", (uid,))
                conn.commit()
                return False
            return True

    def add_rec_premium(user_id: int, added_by: int):
        with _db_connect() as conn:
            conn.execute(
                "INSERT INTO rec_premium_users(user_id, added_by) VALUES(?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET added_by=excluded.added_by",
                (int(user_id), int(added_by)),
            )
            conn.commit()

    def remove_rec_premium(user_id: int) -> bool:
        with _db_connect() as conn:
            cur = conn.execute("DELETE FROM rec_premium_users WHERE user_id=?", (int(user_id),))
            conn.commit()
            return cur.rowcount > 0

    def has_rec_access(user_id: int) -> bool:
        uid = int(user_id or 0)
        if has_active_premium(uid):
            return True
        with _db_connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM rec_premium_users WHERE user_id=?", (uid,)
            ).fetchone()
            return row is not None

    async def check_access(client, message, require_rec: bool = True) -> bool:
        user = message.from_user
        if not user:
            return False
        uid = user.id
        if is_admin(uid):
            return True
        if uid in banned_users:
            await message.reply_text("🚫 You are not allowed to use this bot.")
            return False
        if callable(is_user_subscribed) and FORCE_SUB_CHANNEL:
            try:
                ok = await is_user_subscribed(client, uid)
            except Exception:
                ok = True
            if not ok:
                await message.reply_text(
                    f"🔒 **Join Our Channel First!**\n\n"
                    f"You must join @{FORCE_SUB_CHANNEL} to use this bot.",
                    reply_markup=InlineKeyboardMarkup(
                        [[InlineKeyboardButton("📢 Update Channel", url=f"https://t.me/{FORCE_SUB_CHANNEL}")]]
                    ),
                )
                return False
        if require_rec and not has_rec_access(uid):
            await message.reply_text(NO_SUB_MESSAGE)
            return False
        return True

    async def run_recording_job(
        client,
        message,
        user_id: int,
        stream_url: str,
        seconds: int,
        title: str,
        channel_name: str = "Direct Stream",
        channel_id="URL",
        headers: str = "",
    ):
        max_tasks = min(MAX_USER_TASKS, int(bot_globals.get("USER_TASK_LIMIT", MAX_USER_TASKS)))
        active_tasks = bot_globals.get("ACTIVE_TASKS", {})
        if not is_admin(user_id) and active_tasks.get(user_id, 0) >= max_tasks:
            await message.reply_text(
                f"⏳ Task limit reached! You can run at most {max_tasks} recording tasks at once."
            )
            return
        if not shutil.which("ffmpeg"):
            await message.reply_text("❌ FFmpeg is not installed on the server.")
            return

        task_id = secrets.token_hex(4)
        task_key = (user_id, task_id)
        task_event = register_task(user_id)
        safe_title = _safe_title(title)
        output_path = os.path.abspath(
            os.path.join(OUTPUT_DIR, f"{safe_title}_{user_id}_{int(time.time())}.mp4")
        )

        state = {
            "cancelled": False,
            "process": None,
            "event": task_event,
            "user_id": user_id,
            "chat_id": message.chat.id,
            "status_msg": None,
            "output_path": output_path,
            "parts": [],
            "thumbs": [],
            "upload_task": None,
            "worker_task": asyncio.current_task(),
        }
        ACTIVE_RECORDING_TASKS[task_key] = state

        def is_cancelled() -> bool:
            return bool(state["cancelled"] or task_cancelled(user_id) or task_event.is_set())

        try:
            status = await message.reply_text(
                f"🔴 **Recording Starting...**\n"
                f"🎬 Title: `{title}`\n"
                f"📺 Channel: `{channel_name}` (`{channel_id}`)\n"
                f"⏱ Duration: `{_format_duration(seconds)}`\n\n"
                "📡 Connecting to stream...",
                reply_markup=_cancel_keyboard(user_id, task_id),
            )
            state["status_msg"] = status

            if is_cancelled():
                raise asyncio.CancelledError()

            await status.edit_text(
                f"🔴 **Recording in progress...**\n"
                f"🎬 Title: `{title}`\n"
                f"📺 Channel: `{channel_name}` (`{channel_id}`)\n"
                f"⏱ Target: `{_format_duration(seconds)}`\n\n"
                "📥 Capturing the live stream. Please wait.",
                reply_markup=_cancel_keyboard(user_id, task_id),
            )

            command = [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
                "-user_agent", "Mozilla/5.0",
            ]
            if headers:
                command += ["-headers", headers.rstrip("\r\n") + "\r\n"]
            command += [
                "-i", stream_url,
                "-t", str(seconds),
                "-map", "0:v:0", "-map", "0:a?",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
                "-avoid_negative_ts", "make_zero",
                "-movflags", "+faststart",
                output_path,
            ]

            process = await asyncio.create_subprocess_exec(
                *command,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            state["process"] = process

            started_at = time.monotonic()
            while process.returncode is None:
                if is_cancelled():
                    await _terminate_process(process)
                    raise asyncio.CancelledError()
                if time.monotonic() - started_at > seconds + 120:
                    await _terminate_process(process)
                    raise RuntimeError("Recording timed out while waiting for stream data")
                try:
                    await asyncio.wait_for(process.wait(), timeout=0.4)
                except asyncio.TimeoutError:
                    pass

            stderr = await process.stderr.read() if process.stderr else b""
            if is_cancelled():
                raise asyncio.CancelledError()
            if process.returncode != 0:
                detail = stderr.decode("utf-8", "ignore").strip()[-900:]
                raise RuntimeError(detail or f"FFmpeg exited with code {process.returncode}")
            raise_if_task_cancelled(user_id)

            if not os.path.isfile(output_path) or os.path.getsize(output_path) < 1024:
                raise RuntimeError("No video was recorded. Stream may be offline or unsupported.")

            parts = await asyncio.to_thread(_split_recording, output_path)
            state["parts"] = parts
            total_parts = len(parts)
            recorded_duration, width, height = get_video_info(output_path)
            if recorded_duration <= 0:
                recorded_duration = seconds

            for index, part_path in enumerate(parts, 1):
                if is_cancelled():
                    raise asyncio.CancelledError()

                part_size = os.path.getsize(part_path)
                part_duration = max(1, recorded_duration // total_parts)
                caption = _build_video_caption(
                    title=title,
                    channel_name=channel_name,
                    channel_id=channel_id,
                    duration_text=_format_duration(part_duration),
                    size_text=human_bytes(part_size),
                    part_index=index if total_parts > 1 else None,
                    total_parts=total_parts if total_parts > 1 else None,
                    footer_text=footer(),
                )

                thumb_path = user_thumbnails.get(user_id)
                if not thumb_path or not os.path.isfile(thumb_path):
                    thumb_path = await asyncio.to_thread(_extract_thumbnail, part_path, THUMB_SEEK_SECONDS)
                    if not thumb_path:
                        thumb_path = generate_thumbnail(part_path, user_id)
                if thumb_path:
                    state["thumbs"].append(thumb_path)
                valid_thumb = thumb_path if thumb_path and os.path.isfile(thumb_path) else None

                upload_state = {"last_edit": 0.0, "start": time.monotonic()}

                async def upload_progress(current, total):
                    if is_cancelled():
                        raise asyncio.CancelledError()
                    now = time.monotonic()
                    if now - upload_state["last_edit"] < 2.0 and current < total:
                        return
                    upload_state["last_edit"] = now

                    pct = (current / total * 100.0) if total > 0 else 0.0
                    elapsed = max(0.001, now - upload_state["start"])
                    speed = current / elapsed
                    eta = (total - current) / speed if speed > 0 else float("inf")
                    bar = _build_hexagon_bar(pct, length=12)

                    part_label = f" (Part {index}/{total_parts})" if total_parts > 1 else ""
                    text = (
                        f"📤 **Uploading{part_label}...**\n"
                        f"🎬 `{title}`\n"
                        f"`{bar}` **{pct:.1f}%**\n"
                        f"📦 `{human_bytes(current)}` / `{human_bytes(total)}`\n"
                        f"⚡ Speed: `{human_bytes(int(speed))}/s` | ⏳ ETA: `{_format_eta(eta)}`"
                    )
                    try:
                        await status.edit_text(
                            text,
                            reply_markup=_cancel_keyboard(user_id, task_id, "✖️ Cancel Upload"),
                        )
                    except Exception:
                        pass

                upload_coro = client.send_video(
                    chat_id=message.chat.id,
                    video=part_path,
                    caption=caption,
                    duration=part_duration,
                    width=width or 0,
                    height=height or 0,
                    thumb=valid_thumb,
                    supports_streaming=True,
                    progress=upload_progress,
                )
                upload_task = asyncio.create_task(upload_coro)
                state["upload_task"] = upload_task
                try:
                    await upload_task
                finally:
                    state["upload_task"] = None

            if state["status_msg"]:
                try:
                    await state["status_msg"].delete()
                except Exception:
                    pass

        except asyncio.CancelledError:
            if state["status_msg"]:
                try:
                    await state["status_msg"].delete()
                except Exception:
                    pass
        except Exception as exc:
            cancelled = is_cancelled() or "cancel" in str(exc).lower()
            if cancelled:
                if state["status_msg"]:
                    try:
                        await state["status_msg"].delete()
                    except Exception:
                        pass
            else:
                error_text = f"❌ **Recording failed**\n\n`{str(exc)[:900]}`"
                if state["status_msg"]:
                    try:
                        await state["status_msg"].edit_text(error_text, reply_markup=None)
                    except Exception:
                        pass
                else:
                    await message.reply_text(error_text)
            log.exception("Recording task %s failed for user %s", task_id, user_id)
        finally:
            await _terminate_process(state.get("process"))
            _cleanup_task_files(state, user_thumbnails)
            ACTIVE_RECORDING_TASKS.pop(task_key, None)
            finish_task(user_id)

    @app.on_message(
        filters.command(["record", "rec", "recording"]) & (filters.private | filters.group),
        group=1,
    )
    async def record_command(client, message):
        if not await check_access(client, message, require_rec=True):
            return
        user_id = message.from_user.id
        parts = (message.text or "").strip().split(maxsplit=3)
        if len(parts) < 4:
            await message.reply_text(
                "🎥 M3U8 Recording\n\n"
                "Usage:\n"
                "/record URL DURATION TITLE\n\n"
                "Example:\n"
                "/record https://example.com/playlist.m3u8 00:00:10 test\n\n"
                "⏱ Duration format: HH:MM:SS\n"
                "Maximum recording duration: 01:00:00"
            )
            return

        url, duration_text, title = parts[1], parts[2], _safe_title(parts[3])
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            await message.reply_text("❌ Please provide a valid public HTTP(S) M3U8/stream URL.")
            return
        try:
            seconds = _parse_duration(duration_text, max_seconds=MAX_URL_RECORD_SECONDS)
        except ValueError:
            await message.reply_text(
                "❌ Invalid duration. Use `HH:MM:SS`, for example `00:00:10` (max `01:00:00`)."
            )
            return

        await run_recording_job(
            client=client,
            message=message,
            user_id=user_id,
            stream_url=url,
            seconds=seconds,
            title=title,
            channel_name=parsed.hostname,
            channel_id="URL",
            headers="",
        )

    @app.on_message(filters.command("liverecord") & (filters.private | filters.group), group=1)
    async def liverecord_command(client, message):
        if not await check_access(client, message, require_rec=True):
            return
        user_id = message.from_user.id
        parts = (message.text or "").strip().split(maxsplit=3)
        if len(parts) < 4 or not parts[1].isdigit():
            await message.reply_text(
                "🎥 Stream Recording\n\n"
                "Usage:\n"
                "/liverecord CHANNEL_ID HH:MM:SS Title\n"
                "Examples:\n"
                "/liverecord 123 00:01:00 News"
            )
            return

        channel_id = int(parts[1])
        duration_text = parts[2]
        title = _safe_title(parts[3])
        try:
            seconds = _parse_duration(duration_text, max_seconds=MAX_RECORD_SECONDS)
        except ValueError:
            await message.reply_text("❌ Invalid duration. Use `HH:MM:SS` (max `24:00:00`).")
            return

        channel = _get_channel(channel_id)
        if not channel:
            await message.reply_text(
                f"❌ Channel ID `{channel_id}` not found. Use `/Channel_list NAME`."
            )
            return

        await run_recording_job(
            client=client,
            message=message,
            user_id=user_id,
            stream_url=channel["stream_url"],
            seconds=seconds,
            title=title,
            channel_name=channel["name"],
            channel_id=channel["id"],
            headers=channel["headers"] or "",
        )

    @app.on_message(filters.command("addplaylist") & (filters.private | filters.group), group=1)
    async def add_playlist_cmd(client, message):
        user = message.from_user
        if not user or not is_admin(user.id):
            await message.reply_text("⛔ Only admins can import a playlist.")
            return
        args = (message.text or "").split(maxsplit=1)
        if len(args) < 2:
            await message.reply_text("Usage: `/addplaylist https://example.com/list.m3u`")
            return
        url = args[1].strip()
        if urlparse(url).scheme not in ("http", "https"):
            await message.reply_text("❌ Enter a valid HTTP/HTTPS M3U or M3U8 URL.")
            return
        status = await message.reply_text("🔎 Importing M3U/M3U8 channel list...")
        try:
            content = await asyncio.to_thread(_fetch_playlist, url)
            channels = _parse_m3u(content, url)
            if not channels:
                raise RuntimeError("No channel entries found in the playlist.")
            title = urlparse(url).hostname or "M3U Playlist"
            playlist_id = _save_playlist(title, url, user.id)
            count = _replace_channels(playlist_id, channels)
            await status.edit_text(
                f"✅ **Playlist imported**\n📚 `{title}`\n🆔 Playlist ID: `{playlist_id}`\n"
                f"📺 Channels: `{count}`\n\nUse `/Channel_list NAME` to search."
            )
        except Exception as exc:
            await status.edit_text(f"❌ Import failed: `{str(exc)[:300]}`")

    @app.on_message(filters.command("Channel_list") & (filters.private | filters.group), group=1)
    async def channel_list_cmd(client, message):
        if not await check_access(client, message, require_rec=True):
            return
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) < 2 or not parts[1].strip():
            await message.reply_text(
                "🔎 **Search channels and show IDs**\n\n"
                "Usage: `/Channel_list NAME`\nExample: `/Channel_list Sun`"
            )
            return
        query = parts[1].strip()
        rows = _search_channels(query)
        if not rows:
            await message.reply_text("🔎 No matching channels. Admin can import one with `/addplaylist URL`.")
            return

        token = secrets.token_hex(4)
        CHANNEL_LIST_SESSIONS[token] = {
            "user_id": message.from_user.id,
            "query": query,
            "rows": rows,
            "created": time.time(),
        }
        total_pages = max(1, (len(rows) + CHANNELS_PER_PAGE - 1) // CHANNELS_PER_PAGE)
        await message.reply_text(
            f"🔎 Channels matching: `{query}`\n📺 Found: `{len(rows)}`\n"
            f"Page 1/{total_pages}\n\nSelect a channel below.",
            reply_markup=_channel_list_keyboard(token, rows, 0),
        )

    @app.on_message(filters.command("addpremium") & (filters.private | filters.group), group=1)
    async def add_premium_cmd(client, message):
        user = message.from_user
        if not user or not is_admin(user.id):
            await message.reply_text("⛔ Only admins can use /addpremium.")
            return
        parts = (message.text or "").split()
        if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
            await message.reply_text("Usage: `/addpremium USER_ID DAYS`")
            return
        target_id, days = int(parts[1]), int(parts[2])
        expires_at = add_premium(target_id, days, user.id)
        exp_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(expires_at))
        await message.reply_text(f"✅ Premium added for `{target_id}` ({days} days).\nExpires: `{exp_str}`")

    @app.on_message(filters.command("removepremium") & (filters.private | filters.group), group=1)
    async def remove_premium_cmd(client, message):
        user = message.from_user
        if not user or not is_admin(user.id):
            await message.reply_text("⛔ Only admins can use /removepremium.")
            return
        parts = (message.text or "").split()
        if len(parts) != 2 or not parts[1].isdigit():
            await message.reply_text("Usage: `/removepremium USER_ID`")
            return
        removed = remove_premium(int(parts[1]))
        await message.reply_text(
            f"✅ Premium removed for `{parts[1]}`." if removed else f"ℹ️ No active premium for `{parts[1]}`."
        )

    @app.on_message(filters.command("addrecpremium") & (filters.private | filters.group), group=1)
    async def add_rec_premium_cmd(client, message):
        user = message.from_user
        if not user or not is_admin(user.id):
            await message.reply_text("⛔ Only admins can use /addrecpremium.")
            return
        parts = (message.text or "").split()
        if len(parts) != 2 or not parts[1].isdigit():
            await message.reply_text("Usage: `/addrecpremium USER_ID`")
            return
        add_rec_premium(int(parts[1]), user.id)
        await message.reply_text(f"✅ Recording access granted to `{parts[1]}`.")

    @app.on_message(filters.command("removerecpremium") & (filters.private | filters.group), group=1)
    async def remove_rec_premium_cmd(client, message):
        user = message.from_user
        if not user or not is_admin(user.id):
            await message.reply_text("⛔ Only admins can use /removerecpremium.")
            return
        parts = (message.text or "").split()
        if len(parts) != 2 or not parts[1].isdigit():
            await message.reply_text("Usage: `/removerecpremium USER_ID`")
            return
        removed = remove_rec_premium(int(parts[1]))
        await message.reply_text(
            f"✅ Recording access removed from `{parts[1]}`."
            if removed
            else f"ℹ️ No recording access entry for `{parts[1]}`."
        )

    @app.on_callback_query(_data_prefix_filter("cancel_rec_"), group=-1)
    async def cancel_recording_callback(client, callback_query: CallbackQuery):
        m = re.match(r"^cancel_rec_(\d+)_([0-9a-fA-F]+)$", callback_query.data or "")
        if not m:
            await callback_query.answer("Invalid cancel button.", show_alert=True)
            return
        target_uid = int(m.group(1))
        task_id = m.group(2)
        clicker_uid = callback_query.from_user.id if callback_query.from_user else 0

        if clicker_uid != target_uid and not is_admin(clicker_uid):
            await callback_query.answer("You can only cancel your own task.", show_alert=True)
            return

        state = ACTIVE_RECORDING_TASKS.get((target_uid, task_id))
        if not state:
            try:
                await callback_query.message.delete()
            except Exception:
                pass
            await callback_query.answer("🛑 Cancelled & deleted!", show_alert=False)
            return

        await _force_cancel_state(state, user_thumbnails)
        try:
            await callback_query.message.delete()
        except Exception:
            try:
                await callback_query.message.edit_text("🛑 **Cancelled!**", reply_markup=None)
            except Exception:
                pass
        await callback_query.answer("🛑 Task cancelled!", show_alert=False)

    @app.on_callback_query(_data_prefix_filter("cl|"), group=-1)
    async def channel_list_callback(client, callback_query: CallbackQuery):
        data = (callback_query.data or "").split("|")
        if len(data) == 2 and data[1] == "noop":
            await callback_query.answer()
            return
        if len(data) != 4:
            await callback_query.answer("Invalid menu.", show_alert=True)
            return

        action, token, value = data[1], data[2], data[3]
        session = CHANNEL_LIST_SESSIONS.get(token)
        if not session or time.time() - session["created"] > 1800:
            CHANNEL_LIST_SESSIONS.pop(token, None)
            await callback_query.answer("Channel list expired. Run /Channel_list again.", show_alert=True)
            return
        clicker_uid = callback_query.from_user.id if callback_query.from_user else 0
        if clicker_uid != session["user_id"] and not is_admin(clicker_uid):
            await callback_query.answer("Run /Channel_list yourself to use these buttons.", show_alert=True)
            return

        rows = session["rows"]
        if action == "p":
            page = int(value)
            total_pages = max(1, (len(rows) + CHANNELS_PER_PAGE - 1) // CHANNELS_PER_PAGE)
            if not 0 <= page < total_pages:
                await callback_query.answer("Invalid page.", show_alert=True)
                return
            await callback_query.message.edit_text(
                f"🔎 Channels matching: `{session['query']}`\n📺 Found: `{len(rows)}`\n"
                f"Page {page + 1}/{total_pages}\n\nSelect a channel below.",
                reply_markup=_channel_list_keyboard(token, rows, page),
            )
            await callback_query.answer()
            return

        if action == "s":
            channel_id = int(value)
            selected = next((r for r in rows if int(r["id"]) == channel_id), None)
            if not selected:
                await callback_query.answer("Channel not found.", show_alert=True)
                return
            safe_title = re.sub(r"\s+", " ", selected["name"]).strip()[:100]
            await callback_query.message.edit_text(
                f"✅ **Selected channel**\n📺 `{selected['name']}`\n🆔 `{channel_id}`\n"
                f"📂 `{selected['group_title'] or selected['playlist_title']}`\n\n"
                f"To record, send:\n`/liverecord {channel_id} 00:01:00 {safe_title}`\n\n"
                "Change 00:01:00 to your required duration and edit the title if needed.",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("🔙 Back to channel list", callback_data=f"cl|p|{token}|0")]]
                ),
            )
            await callback_query.answer("Channel selected")

    log.info("Recording handlers registered successfully")
    return record_command
