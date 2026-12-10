"""Duration-limited recording for accessible, authorized HTTP(S) media streams.

Registered by bot.py through register_recording_handlers(). Uses the bot's
existing Pyrogram client, task cancellation helpers, thumbnail helpers and
branding utilities. DRM-protected streams are not bypassed.
"""

import asyncio
import glob
import logging
import os
import re
import shutil
import time
from urllib.parse import urlparse

import yt_dlp
from pyrogram import filters
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

log = logging.getLogger(__name__)


def _parse_duration(value: str) -> int:
    parts = [int(part) for part in value.split(":")]
    if len(parts) == 3:
        seconds = parts[0] * 3600 + parts[1] * 60 + parts[2]
    elif len(parts) == 2:
        seconds = parts[0] * 60 + parts[1]
    elif len(parts) == 1:
        seconds = parts[0]
    else:
        raise ValueError("Invalid duration")
    if not 1 <= seconds <= 3600:
        raise ValueError("Duration must be between 1 and 3600 seconds")
    return seconds


def _safe_title(value: str) -> str:
    value = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", value or "recording")
    value = re.sub(r"\s+", " ", value).strip(" ._")
    return (value or "recording")[:140]


def _find_output(info: dict, ydl, output_template: str) -> str | None:
    candidates = []
    requested = info.get("requested_downloads") or []
    for item in requested:
        path = item.get("filepath") or item.get("_filename")
        if path:
            candidates.append(path)
    try:
        candidates.append(ydl.prepare_filename(info))
    except Exception:
        pass
    for path in candidates:
        if path and os.path.isfile(path):
            return path
        if path:
            root, _ = os.path.splitext(path)
            for ext in (".mp4", ".mkv", ".webm", ".mov", ".ts"):
                if os.path.isfile(root + ext):
                    return root + ext
    root = os.path.splitext(output_template)[0]
    matches = [p for p in glob.glob(root + ".*") if os.path.isfile(p) and not p.endswith((".part", ".ytdl"))]
    return max(matches, key=os.path.getmtime) if matches else None


def register_recording_handlers(app, bot_globals):
    """Attach /record handler; bot_globals supplies existing shared bot helpers."""
    banned_users = bot_globals.get("BANNED_USERS", set())
    admins = set(bot_globals.get("ADMINS", []))
    register_task = bot_globals["register_task"]
    finish_task = bot_globals["finish_task"]
    task_cancelled = bot_globals["task_cancelled"]
    raise_if_task_cancelled = bot_globals["raise_if_task_cancelled"]
    get_video_info = bot_globals["get_video_info"]
    generate_thumbnail = bot_globals["generate_thumbnail"]
    user_thumbnails = bot_globals.get("USER_THUMBNAILS", {})
    human_bytes = bot_globals["human_bytes"]
    footer = bot_globals["get_branding_footer"]

    @app.on_message(filters.command("record") & (filters.private | filters.group))
    async def record_command(client, message):
        user = message.from_user
        if not user:
            return
        user_id = user.id
        if user_id in banned_users:
            await message.reply_text("🚫 You are not allowed to use this bot.")
            return

        args = (message.text or "").split(maxsplit=3)
        if len(args) < 4:
            await message.reply_text(
                "❌ **Usage:**\n`/record URL 00:00:10 title`\n\n"
                "Duration: 1 second to 1 hour."
            )
            return

        url, duration_text, title = args[1], args[2], _safe_title(args[3])
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            await message.reply_text("❌ Please provide a valid public HTTP(S) URL.")
            return
        try:
            seconds = _parse_duration(duration_text)
        except (TypeError, ValueError):
            await message.reply_text("❌ Duration must be 1–3600 seconds, e.g. `00:00:10`.")
            return

        max_tasks = int(bot_globals.get("USER_TASK_LIMIT", 5))
        active_tasks = bot_globals.get("ACTIVE_TASKS", {})
        if active_tasks.get(user_id, 0) >= max_tasks:
            await message.reply_text("⏳ Your active task limit has been reached. Please wait.")
            return
        if not shutil.which("ffmpeg"):
            await message.reply_text("❌ FFmpeg is not installed on the server. Install FFmpeg and try again.")
            return

        os.makedirs("downloads/recordings", exist_ok=True)
        task_event = register_task(user_id)
        status = await message.reply_text(
            f"🎥 **Recording started**\n🎬 {title}\n⏱ Duration: `{duration_text}`\n\n🔎 Reading stream information...",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✖️ Cancel Recording", callback_data=f"cancel_dl_{user_id}")]])
        )
        output_template = os.path.abspath(
            os.path.join("downloads", "recordings", f"record_{user_id}_{int(time.time())}.%(ext)s")
        )
        downloaded_path = None
        thumb_path = None
        worker = None
        try:
            def check_cancel():
                if task_cancelled(user_id) or task_event.is_set():
                    raise yt_dlp.utils.DownloadError("Recording cancelled by user")

            def progress_hook(_data):
                check_cancel()

            ydl_opts = {
                "format": "bestvideo*+bestaudio/best",
                "outtmpl": output_template,
                "merge_output_format": "mp4",
                "noplaylist": True,
                "quiet": True,
                "no_warnings": True,
                "overwrites": True,
                "continuedl": False,
                "download_ranges": lambda _info, _ydl: [{"start_time": 0, "end_time": seconds}],
                "force_keyframes_at_cuts": True,
                "progress_hooks": [progress_hook],
                "socket_timeout": 20,
                "retries": 3,
                "fragment_retries": 3,
            }

            await status.edit_text(
                f"🎥 **Recording:** {title}\n⏱ Requested duration: `{duration_text}`\n⬇️ Downloading the requested segment...",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✖️ Cancel Recording", callback_data=f"cancel_dl_{user_id}")]])
            )

            def do_download():
                check_cancel()
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=True)
                    path = _find_output(info, ydl, output_template)
                check_cancel()
                return info, path

            worker = asyncio.create_task(asyncio.to_thread(do_download))
            while not worker.done():
                if task_cancelled(user_id) or task_event.is_set():
                    raise_if_task_cancelled(user_id)
                await asyncio.sleep(0.4)
            info, downloaded_path = await worker
            raise_if_task_cancelled(user_id)
            if not downloaded_path or not os.path.isfile(downloaded_path):
                raise RuntimeError("The recorder finished but no output video was created.")

            size = os.path.getsize(downloaded_path)
            duration, width, height = get_video_info(downloaded_path)
            if duration <= 0:
                duration = min(seconds, int(info.get("duration") or seconds))
            thumb_path = user_thumbnails.get(user_id)
            if not thumb_path or not os.path.isfile(thumb_path):
                thumb_path = generate_thumbnail(downloaded_path, user_id)
            valid_thumb = thumb_path if thumb_path and os.path.isfile(thumb_path) else None

            filename = f"{title}.mp4" if downloaded_path.lower().endswith(".mp4") else f"{title}{os.path.splitext(downloaded_path)[1]}"
            caption = (
                "✅ **Recording uploaded!**\n"
                f"🎬 {title}\n"
                f"⏱ Duration: `{duration:02d}s`\n"
                f"📦 Size: `{human_bytes(size)}`\n\n"
                f"📁 `{filename}`{footer()}"
            )
            await status.edit_text(
                f"📤 **Uploading recording...**\n🎬 {title}\n📦 Size: `{human_bytes(size)}`",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✖️ Cancel Upload", callback_data=f"cancel_dl_{user_id}")]])
            )
            raise_if_task_cancelled(user_id)
            async def upload_progress(current, total):
                # The existing bot cancellation button is honored during upload too.
                raise_if_task_cancelled(user_id)
                if task_event.is_set():
                    raise RuntimeError("Task cancelled by user.")

            await client.send_video(
                chat_id=message.chat.id,
                video=downloaded_path,
                caption=caption,
                duration=max(1, duration),
                width=width or 0,
                height=height or 0,
                thumb=valid_thumb,
                supports_streaming=True,
                progress=upload_progress,
            )
            await status.delete()
        except Exception as exc:
            cancelled = task_cancelled(user_id) or "cancel" in str(exc).lower()
            text = "🛑 Recording cancelled." if cancelled else f"❌ Recording failed:\n`{str(exc)[:700]}`"
            try:
                await status.edit_text(text, reply_markup=None)
            except Exception:
                pass
            log.exception("/record failed for user %s", user_id)
        finally:
            if worker and not worker.done():
                # yt-dlp progress hook observes the shared cancellation event.
                try:
                    await asyncio.wait_for(worker, timeout=5)
                except Exception:
                    pass
            for path in (downloaded_path,):
                if path and os.path.isfile(path):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            # Remove partial files created by this recording only.
            for path in glob.glob(os.path.splitext(output_template)[0] + ".*"):
                if os.path.isfile(path):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            finish_task(user_id)

    log.info("Recording handlers registered successfully")
    return record_command
