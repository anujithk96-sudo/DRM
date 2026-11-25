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
DEFAULT_LOG_CHANNEL_ID = -1003734307723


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


def _resolve_log_channel_id(channel_id: Optional[Any] = None) -> Optional[int]:
    raw = channel_id if channel_id is not None else os.getenv("GOFILE_LOG_CHANNEL_ID", "")
    if isinstance(raw, int):
        return raw
    text = str(raw).strip()
    if text:
        try:
            return int(text)
        except ValueError:
            LOGGER.warning("Invalid GOFILE_LOG_CHANNEL_ID value: %s", text)
    return DEFAULT_LOG_CHANNEL_ID


def _pick_origin_message(message: Any, status_message: Any = None) -> Any:
    candidates = [
        message,
        getattr(message, "reply_to_message", None) if message else None,
        status_message,
        getattr(status_message, "reply_to_message", None) if status_message else None,
        getattr(getattr(status_message, "reply_to_message", None), "reply_to_message", None) if status_message else None,
    ]
    for msg in candidates:
        if msg and getattr(msg, "from_user", None) is not None:
            return msg
    for msg in candidates:
        if msg and getattr(msg, "sender_chat", None) is not None:
            return msg
    return message or status_message


def _format_user_object(user: Any) -> tuple[str, str]:
    first_name = (getattr(user, "first_name", "") or "").strip()
    last_name = (getattr(user, "last_name", "") or "").strip()
    username = (getattr(user, "username", "") or "").strip()

    full_name = f"{first_name} {last_name}".strip()
    if full_name and username:
        label = f"{full_name} (@{username})"
    elif full_name:
        label = full_name
    elif username:
        label = f"@{username}"
    else:
        label = "User"

    user_id = getattr(user, "id", "Unknown")
    return f"<b>{html.escape(label)}</b>", str(user_id)


async def _extract_user_info(message: Any, status_message: Any = None, client: Any = None) -> tuple[str, str]:
    for msg in (
        message,
        getattr(message, "reply_to_message", None) if message else None,
        status_message,
        getattr(status_message, "reply_to_message", None) if status_message else None,
    ):
        user = getattr(msg, "from_user", None) if msg else None
        if user:
            return _format_user_object(user)

    for msg in (message, getattr(message, "reply_to_message", None) if message else None, status_message):
        sender_chat = getattr(msg, "sender_chat", None) if msg else None
        if sender_chat:
            title = html.escape(str(getattr(sender_chat, "title", None) or "Channel"))
            chat_id = getattr(sender_chat, "id", "Unknown")
            return f"<b>{title}</b>", str(chat_id)

    for msg in (message, status_message):
        chat = getattr(msg, "chat", None) if msg else None
        chat_id = getattr(chat, "id", None) if chat else None
        if isinstance(chat_id, int) and chat_id > 0:
            if client and hasattr(client, "get_users"):
                try:
                    fetched = await client.get_users(chat_id)
                    if isinstance(fetched, list) and fetched:
                        fetched = fetched[0]
                    if fetched:
                        return _format_user_object(fetched)
                except Exception:
                    LOGGER.debug("Could not fetch user details for %s", chat_id, exc_info=True)
            first_name = (getattr(chat, "first_name", "") or "").strip()
            last_name = (getattr(chat, "last_name", "") or "").strip()
            username = (getattr(chat, "username", "") or "").strip()
            label = f"{first_name} {last_name}".strip() or (f"@{username}" if username else "User")
            return f"<b>{html.escape(label)}</b>", str(chat_id)

    return "<b>User</b>", "Unknown"


def _extract_url_from_text(text_value: Optional[str]) -> Optional[str]:
    if not text_value:
        return None
    for token in str(text_value).split():
        cleaned = token.strip("<>()[]\"',")
        if cleaned.startswith(("http://", "https://")):
            return cleaned
    return None


def _extract_source_url(
    message: Any,
    status_message: Any,
    file_path: str,
    source_url: Optional[str] = None,
) -> str:
    if source_url:
        found = _extract_url_from_text(source_url) or str(source_url).strip()
        if found:
            return found

    candidates = [
        message,
        getattr(message, "reply_to_message", None) if message else None,
        status_message,
        getattr(status_message, "reply_to_message", None) if status_message else None,
    ]
    for item in candidates:
        if not item:
            continue
        for attr in ("text", "caption"):
            found = _extract_url_from_text(getattr(item, attr, None))
            if found:
                return found
    return Path(file_path).name


async def _format_channel_log_message(
    message: Any,
    status_message: Any,
    client: Any,
    file_path: str,
    result: dict,
    source_url: Optional[str] = None,
) -> str:
    user_display, user_id = await _extract_user_info(message, status_message=status_message, client=client)
    resolved_url = html.escape(
        _extract_source_url(message, status_message, file_path, source_url=source_url),
        quote=True,
    )
    file_name = html.escape(str(result.get("name") or Path(file_path).name))
    size_val = result.get("size")
    if isinstance(size_val, int):
        size_display = human_size(size_val)
    elif Path(file_path).is_file():
        size_display = human_size(Path(file_path).stat().st_size)
    else:
        size_display = "Unknown"

    return (
        "📥 <b>New Download Completed!</b>\n\n"
        f"👤 <b>User:</b> {user_display}\n"
        f"({html.escape(user_id)})\n"
        f"🔗 <b>URL:</b> {resolved_url}\n"
        f"📁 <b>File:</b> {file_name}\n"
        f"📦 <b>Size:</b> {html.escape(size_display)}"
    )


async def _send_channel_log(
    message: Any,
    status_message: Any,
    file_path: str,
    result: dict,
    banner: Optional[str],
    keyboard: Any,
    source_url: Optional[str] = None,
    channel_id: Optional[Any] = None,
) -> None:
    target_channel = _resolve_log_channel_id(channel_id)
    if not target_channel:
        return

    origin = _pick_origin_message(message, status_message)
    client = (
        getattr(origin, "_client", None)
        or getattr(origin, "client", None)
        or getattr(status_message, "_client", None)
        or getattr(status_message, "client", None)
    )
    if not client:
        LOGGER.warning("Telegram client not found; skipping Gofile channel log.")
        return

    user_caption = format_gofile_message(result)
    channel_details = await _format_channel_log_message(
        origin,
        status_message,
        client,
        file_path,
        result,
        source_url=source_url,
    )
    combined_text = f"{user_caption}\n\n\n{channel_details}"

    try:
        if banner and hasattr(client, "send_photo"):
            try:
                await client.send_photo(
                    chat_id=target_channel,
                    photo=banner,
                    caption=combined_text,
                    reply_markup=keyboard,
                    disable_web_page_preview=True,
                )
                return
            except TypeError:
                await client.send_photo(
                    chat_id=target_channel,
                    photo=banner,
                    caption=combined_text,
                    reply_markup=keyboard,
                )
                return

        if hasattr(client, "send_message"):
            await client.send_message(
                chat_id=target_channel,
                text=combined_text,
                reply_markup=keyboard,
                disable_web_page_preview=True,
            )
    except Exception as exc:
        LOGGER.warning("Could not send Gofile log to channel %s: %s", target_channel, exc)


async def _delete_status_message(status_message: Any, message: Any = None) -> None:
    if not status_message:
        return
    await asyncio.sleep(0.5)
    try:
        if hasattr(status_message, "delete"):
            await status_message.delete()
            return
    except Exception as exc:
        LOGGER.debug("status_message.delete() failed, trying client.delete_messages: %s", exc)

    client = (
        getattr(status_message, "_client", None)
        or getattr(status_message, "client", None)
        or (getattr(message, "_client", None) if message else None)
        or (getattr(message, "client", None) if message else None)
    )
    chat = getattr(status_message, "chat", None) or (getattr(message, "chat", None) if message else None)
    chat_id = getattr(chat, "id", None) if chat else None
    msg_id = getattr(status_message, "id", None) or getattr(status_message, "message_id", None)
    if client and chat_id is not None and msg_id is not None and hasattr(client, "delete_messages"):
        try:
            await client.delete_messages(chat_id=chat_id, message_ids=[msg_id])
        except Exception as exc:
            LOGGER.warning("Could not delete Gofile status message %s in %s: %s", msg_id, chat_id, exc)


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
    log_channel_id: Optional[Any] = None,
    source_url: Optional[str] = None,
    url: Optional[str] = None,
    leech_url: Optional[str] = None,
) -> dict:

    resolved_url = source_url or url or leech_url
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
                await _delete_status_message(status_message, message=message)
        else:
            await status_message.edit_text(
                formatted_text,
                reply_markup=keyboard,
                disable_web_page_preview=True,
            )

        await _send_channel_log(
            message=message,
            status_message=status_message,
            file_path=file_path,
            result=result,
            banner=banner,
            keyboard=keyboard,
            source_url=resolved_url,
            channel_id=log_channel_id,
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
