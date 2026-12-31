"""Duration-limited HLS/HTTP recording and Telegram upload.

The /record handler is registered by bot.py. It captures only publicly
accessible, authorized streams; DRM protection is not bypassed.
"""

import asyncio
import logging
import os
import re
import shutil
import time
from urllib.parse import urlparse

from pyrogram import filters
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

log = logging.getLogger(__name__)


def _parse_duration(value: str) -> int:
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
    if not 1 <= total <= 3600:
        raise ValueError("Duration must be between 1 and 3600 seconds")
    return total


def _safe_title(value: str) -> str:
    value = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", value or "recording")
    value = re.sub(r"\s+", " ", value).strip(" ._")
    return (value or "recording")[:120]


def _progress_bar(percent: float, width: int = 10) -> str:
    filled = max(0, min(width, int((percent / 100) * width)))
    return "⬢" * filled + "⬡" * (width - filled)


def _format_bytes(value: int) -> str:
    size = float(max(0, value))
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
        size /= 1024


def _format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def register_recording_handlers(app, bot_globals):
    """Register /record using the bot's shared cancellation and upload helpers."""
    banned_users = bot_globals.get("BANNED_USERS", set())
    register_task = bot_globals["register_task"]
    finish_task = bot_globals["finish_task"]
    task_cancelled = bot_globals["task_cancelled"]
    raise_if_task_cancelled = bot_globals["raise_if_task_cancelled"]
    get_video_info = bot_globals["get_video_info"]
    generate_thumbnail = bot_globals["generate_thumbnail"]
    user_thumbnails = bot_globals.get("USER_THUMBNAILS", {})
    human_bytes = bot_globals["human_bytes"]
    footer = bot_globals["get_branding_footer"]

    @app.on_message(filters.command("record") & (filters.private | filters.group), group=1)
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
                "🎥 **M3U8 Recording**\n\n"
                "**Usage:**\n`/record URL DURATION TITLE`\n\n"
                "**Example:**\n"
                "`/record https://example.com/playlist.m3u8 00:00:10 test`\n\n"
                "⏱ Duration format: `HH:MM:SS`\n"
                "Maximum recording duration: `01:00:00`"
            )
            return

        url, duration_text, title = args[1], args[2], _safe_title(args[3])
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            await message.reply_text("❌ Please provide a valid public HTTP(S) M3U8/stream URL.")
            return
        try:
            seconds = _parse_duration(duration_text)
        except ValueError:
            await message.reply_text(
                "❌ Invalid duration. Use `HH:MM:SS`, for example `00:00:10`."
            )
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
        output_path = os.path.abspath(
            os.path.join("downloads", "recordings", f"{_safe_title(title)}_{user_id}_{int(time.time())}.mp4")
        )
        status = await message.reply_text(
            f"🔴 **Recording Starting...**\n"
            f"🎬 Title: `{title}`\n"
            f"⏱ Duration: `{_format_duration(seconds)}`\n\n"
            "📡 Connecting to stream...",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("✖️ Cancel Recording", callback_data=f"cancel_dl_{user_id}")
            ]])
        )

        process = None
        thumb_path = None
        try:
            raise_if_task_cancelled(user_id)
            await status.edit_text(
                f"🔴 **Recording in progress...**\n"
                f"🎬 Title: `{title}`\n"
                f"⏱ Target: `{_format_duration(seconds)}`\n\n"
                "📥 Capturing the live stream. Please wait.",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("✖️ Cancel Recording", callback_data=f"cancel_dl_{user_id}")
                ]])
            )

            # Capture the requested number of seconds from an accessible HLS/HTTP stream.
            command = [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-user_agent", "Mozilla/5.0",
                "-i", url,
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

            started_at = time.monotonic()
            while process.returncode is None:
                if task_cancelled(user_id) or task_event.is_set():
                    process.terminate()
                    try:
                        await asyncio.wait_for(process.wait(), timeout=5)
                    except asyncio.TimeoutError:
                        process.kill()
                        await process.wait()
                    raise RuntimeError("Recording cancelled by user")
                if time.monotonic() - started_at > seconds + 120:
                    process.kill()
                    await process.wait()
                    raise RuntimeError("Recording timed out while waiting for stream data")
                try:
                    await asyncio.wait_for(process.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    elapsed = min(seconds, time.monotonic() - started_at)
                    percent = min(99, (elapsed / max(1, seconds)) * 100)
                    progress_text = (
                        f"🔴 **Recording in progress...**\n"
                        f"🎬 Title: `{title}`\n"
                        f"⏱ `{_format_duration(int(elapsed))}` / `{_format_duration(seconds)}`\n"
                        f"{_progress_bar(percent)}  **{percent:.0f}%**\n\n"
                        "📥 Capturing the stream..."
                    )
                    try:
                        await status.edit_text(
                            progress_text,
                            reply_markup=InlineKeyboardMarkup([[
                                InlineKeyboardButton("✖️ Cancel Recording", callback_data=f"cancel_dl_{user_id}")
                            ]])
                        )
                    except Exception:
                        pass

            stderr = await process.stderr.read() if process.stderr else b""
            if process.returncode != 0:
                detail = stderr.decode("utf-8", "ignore").strip()[-900:]
                raise RuntimeError(detail or f"FFmpeg exited with code {process.returncode}")
            raise_if_task_cancelled(user_id)

            if not os.path.isfile(output_path) or os.path.getsize(output_path) < 1024:
                raise RuntimeError("No video was recorded. The stream may be offline, inaccessible, or unsupported.")

            size = os.path.getsize(output_path)
            duration, width, height = get_video_info(output_path)
            if duration <= 0:
                duration = seconds
            thumb_path = user_thumbnails.get(user_id)
            if not thumb_path or not os.path.isfile(thumb_path):
                thumb_path = generate_thumbnail(output_path, user_id)
            valid_thumb = thumb_path if thumb_path and os.path.isfile(thumb_path) else None

            caption = (
                "✅ **Recording uploaded!**\n"
                f"🎬 {title}\n"
                f"⏱ Duration: `{_format_duration(duration)}`\n"
                f"📦 Size: `{human_bytes(size)}`"
                f"{footer()}"
            )
            await status.edit_text(
                f"📤 **Uploading recorded video to Telegram...**\n"
                f"🎬 {title}\n📦 Size: `{human_bytes(size)}`",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("✖️ Cancel Upload", callback_data=f"cancel_dl_{user_id}")
                ]])
            )
            raise_if_task_cancelled(user_id)

            upload_started = time.monotonic()
            last_update = [0.0]

            async def upload_progress(current, total):
                raise_if_task_cancelled(user_id)
                if task_event.is_set():
                    raise RuntimeError("Upload cancelled by user")
                now = time.monotonic()
                if total and (now - last_update[0] >= 1.5 or current >= total):
                    elapsed = max(0.1, now - upload_started)
                    speed = current / elapsed
                    percent = min(100.0, (current / total) * 100)
                    upload_text = (
                        f"📤 **Uploading to Telegram...**\n"
                        f"🎬 {title}\n"
                        f"{_progress_bar(percent)}  **{percent:.1f}%**\n"
                        f"📦 `{_format_bytes(current)}` / `{_format_bytes(total)}`\n"
                        f"⚡ Speed: `{_format_bytes(speed)}/s`"
                    )
                    try:
                        await status.edit_text(
                            upload_text,
                            reply_markup=InlineKeyboardMarkup([[
                                InlineKeyboardButton("✖️ Cancel Upload", callback_data=f"cancel_dl_{user_id}")
                            ]])
                        )
                    except Exception:
                        pass
                    last_update[0] = now

            await client.send_video(
                chat_id=message.chat.id,
                video=output_path,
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
            error_text = "🛑 Recording cancelled." if cancelled else (
                f"❌ **Recording failed**\n\n`{str(exc)[:900]}`"
            )
            try:
                await status.edit_text(error_text, reply_markup=None)
            except Exception:
                pass
            log.exception("/record failed for user %s", user_id)
        finally:
            if process and process.returncode is None:
                try:
                    process.terminate()
                    await asyncio.wait_for(process.wait(), timeout=5)
                except Exception:
                    try:
                        process.kill()
                        await process.wait()
                    except Exception:
                        pass
            if os.path.isfile(output_path):
                try:
                    os.remove(output_path)
                except OSError:
                    log.warning("Could not remove recording temp file: %s", output_path)
            finish_task(user_id)

    log.info("Recording handlers registered successfully")
    return record_command
