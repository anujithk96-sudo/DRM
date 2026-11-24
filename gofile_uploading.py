"""
Gofile uploader module for Telegram / Pyrogram bots.

Requirements:
    pip install requests

Environment:
    GOFILE_TOKEN=your_gofile_api_token
    GOFILE_FOLDER_ID=optional_folder_uuid

Keep your Gofile token private.
"""

from __future__ import annotations

import asyncio
import html
import logging
import mimetypes
import os
from pathlib import Path
from typing import Any, Optional

import requests
from requests_toolbelt.multipart.encoder import MultipartEncoder, MultipartEncoderMonitor

try:
    from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
except Exception:
    InlineKeyboardButton = None
    InlineKeyboardMarkup = None

LOGGER = logging.getLogger(__name__)


def human_size(value: float) -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if amount < 1024 or unit == "TB":
            return f"{amount:.2f} {unit}"
        amount /= 1024


GOFILE_UPLOAD_URL = "https://upload.gofile.io/uploadfile"
DEFAULT_TIMEOUT = (30, 3600)
DEFAULT_BANNER_PATH = "gofile_banner.jpg"
DEFAULT_BANNER_URL = "https://ibb.co/Jwb7GHzZ"


class GofileUploadError(RuntimeError):
    """Gofile upload error."""


def _resolve_banner_photo(banner_path: Optional[str] = None) -> Optional[str]:
    raw = (
        banner_path
        or os.getenv("GOFILE_BANNER_PATH", "")
        or os.getenv("GOFILE_BANNER_IMAGE", "")
        or os.getenv("GOFILE_BANNER_URL", "")
        or ""
    ).strip()

    if raw:
        if raw.startswith(("http://", "https://")):
            return raw
        path = Path(raw).expanduser()
        if not path.is_absolute():
            candidate = Path(__file__).resolve().parent / path
            if candidate.exists():
                path = candidate
        if path.exists() and path.is_file():
            return str(path)

    local_default = Path(__file__).resolve().parent / DEFAULT_BANNER_PATH
    if local_default.exists() and local_default.is_file():
        return str(local_default)

    return DEFAULT_BANNER_URL or None


def _build_gofile_keyboard(link: str) -> Any:
    if InlineKeyboardMarkup and InlineKeyboardButton and link:
        return InlineKeyboardMarkup(
            [[InlineKeyboardButton("Open Gofile Link", url=link)]]
        )
    return None


def _get_token(token: Optional[str] = None) -> str:
    value = (token or os.getenv("GOFILE_TOKEN", "")).strip()

    if not value:
        raise GofileUploadError(
            "GOFILE_TOKEN is missing. Configure it in server environment."
        )

    return value


def _extract_upload_data(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise GofileUploadError("Invalid Gofile response.")

    if payload.get("status") != "ok":
        detail = (
            payload.get("message")
            or payload.get("status")
            or "Unknown Gofile error"
        )
        raise GofileUploadError(f"Gofile upload failed: {detail}")

    data = payload.get("data") or {}

    if not isinstance(data, dict):
        raise GofileUploadError("Invalid Gofile upload data.")

    code = data.get("code")
    link = data.get("downloadPage")

    if not link and code:
        link = f"https://gofile.io/d/{code}"

    if not link:
        raise GofileUploadError("Gofile did not return a download link.")

    return {
        "id": data.get("id"),
        "name": data.get("name"),
        "size": data.get("size"),
        "code": code,
        "link": link,
        "download_page": link,
        "parent_folder": data.get("parentFolder"),
        "parent_folder_code": data.get("parentFolderCode"),
        "raw": data,
    }


def upload_file_sync(
    file_path: str,
    token: Optional[str] = None,
    folder_id: Optional[str] = None,
    timeout: tuple = DEFAULT_TIMEOUT,
    progress: Optional[Any] = None,
) -> dict:

    path = Path(file_path).expanduser()

    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")

    auth_token = _get_token(token)

    headers = {
        "Authorization": f"Bearer {auth_token}"
    }

    selected_folder = (
        folder_id or os.getenv("GOFILE_FOLDER_ID", "")
    ).strip()

    data = {}

    if selected_folder:
        data["folderId"] = selected_folder

    content_type = (
        mimetypes.guess_type(path.name)[0]
        or "application/octet-stream"
    )
    file_size = path.stat().st_size

    try:
        # Use the standard multipart encoder instead of a hand-built streaming
        # body. Gofile validates multipart boundaries and content lengths; the
        # previous custom generator could be rejected with HTTP 400.
        with path.open("rb") as file_handle:
            fields = {}
            if selected_folder:
                fields["folderId"] = selected_folder
            fields["file"] = (path.name, file_handle, content_type)
            encoder = MultipartEncoder(fields=fields)

            def _monitor_callback(monitor):
                if callable(progress):
                    # Multipart bytes include headers; scale to the actual file size.
                    sent = min(file_size, int(file_size * monitor.bytes_read / max(1, monitor.len)))
                    try:
                        progress(sent, file_size)
                    except Exception:
                        LOGGER.debug("Gofile progress callback failed", exc_info=True)

            monitor = MultipartEncoderMonitor(encoder, _monitor_callback)
            upload_headers = dict(headers)
            upload_headers["Content-Type"] = monitor.content_type
            upload_headers["Content-Length"] = str(monitor.len)
            response = requests.post(
                GOFILE_UPLOAD_URL,
                headers=upload_headers,
                data=monitor,
                timeout=timeout,
            )
            if not response.ok:
                detail = (response.text or "").strip()[:1000]
                raise GofileUploadError(
                    f"Gofile HTTP {response.status_code}: {detail or response.reason}"
                )

        if callable(progress):
            try:
                progress(file_size, file_size)
            except Exception:
                LOGGER.debug("Gofile progress callback failed", exc_info=True)

        try:
            payload = response.json()
        except ValueError as exc:
            raise GofileUploadError(
                "Gofile returned an invalid JSON response."
            ) from exc

        result = _extract_upload_data(payload)

        LOGGER.info(
            "Gofile upload successful: %s",
            path.name
        )

        return result

    except requests.RequestException as exc:
        raise GofileUploadError(
            f"Network/upload error: {exc}"
        ) from exc


async def upload_file(
    file_path: str,
    token: Optional[str] = None,
    folder_id: Optional[str] = None,
    timeout: tuple = DEFAULT_TIMEOUT,
    progress: Optional[Any] = None,
) -> dict:

    return await asyncio.to_thread(
        upload_file_sync,
        file_path,
        token,
        folder_id,
        timeout,
        progress,
    )


def format_gofile_message(result: dict) -> str:

    name = html.escape(
        str(result.get("name") or "File")
    )

    link = html.escape(str(result["link"]), quote=True)

    size = result.get("size")

    size_text = ""

    if isinstance(size, int):
        size_text = f"\n📦 <b>Size:</b> {size:,} bytes"

    return (
        "✅ <b>Gofile Upload Completed!</b>\n\n"
        f"📁 <b>File:</b> {name}"
        f"{size_text}\n\n"
        f"🔗 <b>Download:</b> {link}"
    )


async def upload_and_reply(
    message: Any,
    file_path: str,
    token: Optional[str] = None,
    folder_id: Optional[str] = None,
    reply_to_message_id: Optional[int] = None,
) -> dict:

    status_message = await message.reply_text(
        "📤 <b>Uploading to Gofile...</b>\n\n"
        "📊 <b>Progress:</b> <code>0.0%</code>"
    )
    loop = asyncio.get_running_loop()
    started_at = loop.time()
    last_update = [0.0]

    def upload_progress(current: int, total: int) -> None:
        now = loop.time()
        if total <= 0 or (now - last_update[0] < 2.0 and current < total):
            return
        last_update[0] = now
        percent = min(100.0, current * 100.0 / total)
        elapsed = max(0.1, now - started_at)
        speed = current / elapsed
        eta = max(0, int((total - current) / speed)) if speed > 0 else 0
        text = (
            "📤 <b>Uploading to Gofile...</b>\n\n"
            f"📁 <b>File:</b> {html.escape(Path(file_path).name)}\n"
            f"📊 <b>Progress:</b> <code>{percent:.1f}%</code>\n"
            f"📦 <b>Size:</b> <code>{current:,} / {total:,} bytes</code>\n"
            f"⚡ <b>Speed:</b> <code>{human_size(current / elapsed)}/s</code>\n"
            f"⏱️ <b>ETA:</b> <code>{eta}s</code>"
        )

        async def update_status():
            try:
                await status_message.edit_text(text)
            except Exception:
                LOGGER.debug("Could not update Gofile upload progress", exc_info=True)

        asyncio.run_coroutine_threadsafe(update_status(), loop)

    try:

        result = await upload_file(
            file_path,
            token=token,
            folder_id=folder_id,
            progress=upload_progress,
        )

        formatted_text = format_gofile_message(result)
        keyboard = _build_gofile_keyboard(result["link"])
        banner = _resolve_banner_photo()

        if banner and hasattr(status_message, "reply_photo"):
            try:
                await status_message.reply_photo(
                    photo=banner,
                    caption=formatted_text,
                    reply_markup=keyboard,
                    disable_web_page_preview=True,
                )
            except TypeError:
                await status_message.reply_photo(
                    photo=banner,
                    caption=formatted_text,
                    reply_markup=keyboard,
                )
            except Exception as exc:
                LOGGER.warning("Could not send Gofile banner photo, falling back to text: %s", exc)
                await status_message.edit_text(
                    formatted_text,
                    reply_markup=keyboard,
                    disable_web_page_preview=True,
                )
        else:
            await status_message.edit_text(
                formatted_text,
                reply_markup=keyboard,
                disable_web_page_preview=True,
            )

        LOGGER.info(
            "Gofile link generated: %s",
            result["link"]
        )

        return result

    except Exception as exc:

        LOGGER.exception("Gofile upload failed")

        error_text = html.escape(str(exc))

        await status_message.edit_text(
            "❌ <b>Gofile Upload Failed!</b>\n\n"
            f"<code>{error_text}</code>"
        )

        raise


async def _download_replied_media(
    client: Any,
    replied_message: Any,
) -> str:

    supported_media = (
        "document",
        "video",
        "audio",
        "animation",
        "photo",
        "voice",
        "video_note",
    )

    if not replied_message or not any(
        getattr(replied_message, item, None)
        for item in supported_media
    ):
        raise GofileUploadError(
            "Reply to a Telegram media/file first, "
            "then send -go."
        )

    downloaded = await client.download_media(
        replied_message
    )

    if not downloaded:
        raise GofileUploadError(
            "Telegram media download failed."
        )

    return str(downloaded)


async def handle_go_command(
    client: Any,
    message: Any,
) -> None:

    replied = getattr(
        message,
        "reply_to_message",
        None
    )

    try:

        local_path = await _download_replied_media(
            client,
            replied,
        )

        await upload_and_reply(
            message,
            local_path,
        )

    except Exception as exc:

        LOGGER.exception("Manual Gofile upload failed")

        error_text = html.escape(str(exc))

        await message.reply_text(
            "❌ <b>Gofile Error:</b>\n\n"
            f"<code>{error_text}</code>"
        )


def register_handlers(app: Any, filters: Any) -> None:
    """Register the manual -go command with the bot application."""
    @app.on_message(
        filters.regex(r"^\s*-go(?:@\w+)?\s*$")
        & (filters.private | filters.group)
    )
    async def _go_command_handler(client: Any, message: Any) -> None:
        await handle_go_command(client, message)


# Compatibility class for bot.py imports.
class GoFileUploader:

    upload_file = staticmethod(upload_file)

    upload_file_sync = staticmethod(upload_file_sync)

    upload_and_reply = staticmethod(upload_and_reply)

    handle_go_command = staticmethod(handle_go_command)

    register_handlers = staticmethod(register_handlers)

    format_gofile_message = staticmethod(format_gofile_message)


# Compatibility alias.
gofile_upload = upload_file


__all__ = [
    "GoFileUploader",
    "GofileUploadError",
    "upload_file",
    "upload_file_sync",
    "upload_and_reply",
    "handle_go_command",
    "register_handlers",
    "format_gofile_message",
    "gofile_upload",
]
