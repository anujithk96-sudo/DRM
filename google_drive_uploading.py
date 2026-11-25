"""
Google Drive uploader for the Telegram downloader bot using token.pickle.
"""
from __future__ import annotations

import asyncio
import html
import logging
import mimetypes
import os
import pickle
from pathlib import Path
from typing import Any, Callable, Optional

from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

try:
    from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
except Exception:
    InlineKeyboardButton = None
    InlineKeyboardMarkup = None

LOGGER = logging.getLogger(__name__)
SCOPES = ["https://www.googleapis.com/auth/drive.file"]
DEFAULT_FOLDER_ID = "1-Oes2Qw6cMmVNUMncRUBE1bPwcQ8Pd91"
DEFAULT_TOKEN_PATH = "token.pickle"
DEFAULT_BANNER_PATH = "gdrive_banner.jpg"
DEFAULT_BANNER_URL = "https://ibb.co/sd3vrLGx"
DEFAULT_LOG_CHANNEL_ID = -1003734307723


class GoogleDriveUploadError(RuntimeError):
    pass


def human_size(value: float) -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if amount < 1024 or unit == "TB":
            return f"{amount:.2f} {unit}"
        amount /= 1024


def _resolve_file(
    path_value: Optional[str],
    env_names: tuple[str, ...],
    fallback: str,
) -> Path:
    raw = (path_value or "").strip()
    if not raw:
        for env_name in env_names:
            val = os.environ.get(env_name, "").strip()
            if val:
                raw = val
                break
    if not raw:
        raw = fallback

    path = Path(raw).expanduser()
    if not path.is_absolute():
        base_dir = Path(__file__).resolve().parent
        candidate = base_dir / path
        if candidate.exists():
            return candidate
    return path


def _resolve_token_path(token_path: Optional[str] = None) -> Path:
    return _resolve_file(
        token_path,
        ("GDRIVE_TOKEN_PATH", "GOOGLE_DRIVE_TOKEN_PATH"),
        DEFAULT_TOKEN_PATH,
    )


def _resolve_banner_photo(banner_path: Optional[str] = None) -> Optional[str]:
    raw = (
        banner_path
        or os.environ.get("GDRIVE_BANNER_PATH", "")
        or os.environ.get("GDRIVE_BANNER_IMAGE", "")
        or os.environ.get("GDRIVE_BANNER_URL", "")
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


def _resolve_log_channel_id(channel_id: Optional[Any] = None) -> Optional[int]:
    raw = (
        channel_id
        if channel_id is not None
        else (
            os.environ.get("GDRIVE_LOG_CHANNEL_ID", "")
            or os.environ.get("GOFILE_LOG_CHANNEL_ID", "")
        )
    )
    if isinstance(raw, int):
        return raw
    text = str(raw).strip()
    if text:
        try:
            return int(text)
        except ValueError:
            LOGGER.warning("Invalid GDRIVE_LOG_CHANNEL_ID value: %s", text)
    return DEFAULT_LOG_CHANNEL_ID


def _pick_origin_message(status_message: Any, source_message: Any = None) -> Any:
    candidates = [
        source_message,
        getattr(source_message, "reply_to_message", None) if source_message else None,
        getattr(status_message, "reply_to_message", None) if status_message else None,
        getattr(getattr(status_message, "reply_to_message", None), "reply_to_message", None) if status_message else None,
        status_message,
    ]
    for msg in candidates:
        if msg and getattr(msg, "from_user", None) is not None:
            return msg
    for msg in candidates:
        if msg and getattr(msg, "sender_chat", None) is not None:
            return msg
    return source_message or status_message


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
    for msg in (message, getattr(message, "reply_to_message", None) if message else None, status_message, getattr(status_message, "reply_to_message", None) if status_message else None):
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
    status_message: Any,
    file_path: str,
    result: dict,
    banner: Optional[str],
    keyboard: Any,
    source_message: Any = None,
    source_url: Optional[str] = None,
    channel_id: Optional[Any] = None,
) -> None:
    target_channel = _resolve_log_channel_id(channel_id)
    if not target_channel:
        return

    origin = _pick_origin_message(status_message, source_message)
    client = (
        getattr(origin, "_client", None)
        or getattr(origin, "client", None)
        or getattr(status_message, "_client", None)
        or getattr(status_message, "client", None)
    )
    if not client:
        LOGGER.warning("Telegram client not found; skipping Google Drive channel log.")
        return

    user_caption = _build_gdrive_text(result)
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
        LOGGER.warning("Could not send Google Drive log to channel %s: %s", target_channel, exc)


def _get_service(token_path: Optional[str] = None) -> Any:
    try:
        tok_file = _resolve_token_path(token_path)
        if not tok_file.exists():
            raise GoogleDriveUploadError(f"token.pickle not found at: {tok_file}")

        with tok_file.open("rb") as token_handle:
            creds = pickle.load(token_handle)

        if creds and getattr(creds, "expired", False) and getattr(creds, "refresh_token", None):
            creds.refresh(Request())
            with tok_file.open("wb") as token_handle:
                pickle.dump(creds, token_handle)

        if not creds or not getattr(creds, "valid", False):
            raise GoogleDriveUploadError(f"Invalid or expired token in {tok_file}")

        return build("drive", "v3", credentials=creds, cache_discovery=False)
    except GoogleDriveUploadError:
        raise
    except Exception as exc:
        raise GoogleDriveUploadError(f"Could not load Google Drive token: {exc}") from exc


def _resolve_folder_id(folder_id: Optional[str] = None) -> str:
    return (
        folder_id
        or os.environ.get("GDRIVE_FOLDER_ID", "")
        or os.environ.get("GOOGLE_DRIVE_FOLDER_ID", "")
        or DEFAULT_FOLDER_ID
    ).strip()


def upload_file_sync(
    file_path: str,
    progress_callback: Optional[Callable] = None,
    folder_id: Optional[str] = None,
    token_path: Optional[str] = None,
) -> dict:
    if not file_path or not os.path.isfile(file_path):
        raise GoogleDriveUploadError("The file to upload was not found.")

    try:
        service = _get_service(token_path=token_path)
        mime_type = mimetypes.guess_type(file_path)[0] or "application/octet-stream"
        metadata: dict[str, Any] = {"name": os.path.basename(file_path)}

        target_folder = _resolve_folder_id(folder_id)
        if target_folder:
            metadata["parents"] = [target_folder]

        media = MediaFileUpload(
            file_path,
            mimetype=mime_type,
            resumable=True,
            chunksize=8 * 1024 * 1024,
        )
        request = service.files().create(
            body=metadata,
            media_body=media,
            fields="id,name,mimeType,size,webViewLink",
        )

        response = None
        while response is None:
            status, response = request.next_chunk()
            if status and progress_callback:
                try:
                    progress_callback(int(status.progress() * 100))
                except Exception:
                    LOGGER.debug("Google Drive progress callback failed", exc_info=True)

        file_id = response.get("id") if isinstance(response, dict) else None
        if not file_id:
            raise GoogleDriveUploadError("Google Drive did not return a file ID.")

        try:
            service.permissions().create(
                fileId=file_id,
                body={"type": "anyone", "role": "reader"},
                fields="id",
            ).execute()
        except Exception as exc:
            LOGGER.warning("Could not set public permission on Drive file: %s", exc)

        link = (
            response.get("webViewLink")
            or f"https://drive.google.com/file/d/{file_id}/view"
        )
        return {
            "id": file_id,
            "name": response.get("name", os.path.basename(file_path)),
            "size": response.get("size"),
            "link": link,
        }
    except GoogleDriveUploadError:
        raise
    except Exception as exc:
        raise GoogleDriveUploadError(f"Google Drive upload failed: {exc}") from exc


async def upload_file(
    file_path: str,
    progress_callback: Optional[Callable] = None,
    folder_id: Optional[str] = None,
    token_path: Optional[str] = None,
) -> dict:
    return await asyncio.to_thread(
        upload_file_sync,
        file_path,
        progress_callback,
        folder_id,
        token_path,
    )


def _build_gdrive_keyboard(link: str) -> Any:
    if InlineKeyboardMarkup and InlineKeyboardButton and link:
        return InlineKeyboardMarkup(
            [[InlineKeyboardButton("Open Google Drive File", url=link)]]
        )
    return None


def _build_gdrive_text(result: dict) -> str:
    safe_name = html.escape(str(result["name"]))
    safe_link = html.escape(str(result["link"]), quote=True)
    return (
        "✅ <b>Google Drive Upload Completed!</b>\n\n"
        f"📁 <b>File:</b> <code>{safe_name}</code>\n"
        f"🔗 <a href=\"{safe_link}\">Open Google Drive File</a>"
    )


async def upload_and_reply(
    status_message: Any,
    file_path: str,
    source_message: Any = None,
    log_channel_id: Optional[Any] = None,
    source_url: Optional[str] = None,
    url: Optional[str] = None,
    leech_url: Optional[str] = None,
) -> dict:
    resolved_url = source_url or url or leech_url
    try:
        await status_message.edit_text(
            "📤 <b>Uploading to Google Drive...</b>\n\n"
            f"📁 <code>{html.escape(os.path.basename(file_path))}</code>",
        )
        result = await asyncio.to_thread(upload_file_sync, file_path)
        text = _build_gdrive_text(result)
        keyboard = _build_gdrive_keyboard(result["link"])
        banner = _resolve_banner_photo()

        if banner and hasattr(status_message, "reply_photo"):
            try:
                await status_message.reply_photo(
                    photo=banner,
                    caption=text,
                    reply_markup=keyboard,
                    disable_web_page_preview=True,
                )
            except TypeError:
                await status_message.reply_photo(
                    photo=banner,
                    caption=text,
                    reply_markup=keyboard,
                )
            except Exception as exc:
                LOGGER.warning("Could not send banner photo, falling back to text: %s", exc)
                await status_message.reply_text(
                    text,
                    reply_markup=keyboard,
                    disable_web_page_preview=True,
                )
        else:
            await status_message.reply_text(
                text,
                reply_markup=keyboard,
                disable_web_page_preview=True,
            )

        await _send_channel_log(
            status_message=status_message,
            file_path=file_path,
            result=result,
            banner=banner,
            keyboard=keyboard,
            source_message=source_message,
            source_url=resolved_url,
            channel_id=log_channel_id,
        )

        return result
    except Exception as exc:
        LOGGER.exception("Google Drive upload failed")
        await status_message.reply_text(
            "❌ <b>Google Drive Upload Failed!</b>\n\n"
            f"<code>{html.escape(str(exc))}</code>",
        )
        raise


async def handle_gd_command(client: Any, message: Any) -> None:
    replied = getattr(message, "reply_to_message", None)
    if not replied or not any(
        getattr(replied, key, None)
        for key in ("document", "video", "audio", "photo", "voice", "video_note", "animation")
    ):
        await message.reply_text(
            "❌ Reply to a Telegram media/file first, then send <code>-gd</code>.",
        )
        return

    local_path = await client.download_media(replied)
    if not local_path:
        await message.reply_text("❌ Telegram media download failed.")
        return

    try:
        await upload_and_reply(message, local_path, source_message=message)
    finally:
        if os.path.isfile(local_path):
            os.remove(local_path)


def register_handlers(app: Any, filters: Any) -> None:
    @app.on_message(
        filters.regex(r"^\s*-gd(?:@\w+)?\s*$") & (filters.private | filters.group)
    )
    async def _gd_command_handler(client: Any, message: Any) -> None:
        try:
            await handle_gd_command(client, message)
        except Exception:
            LOGGER.exception("Manual Google Drive upload failed")


class GoogleDriveUploader:
    upload_file = staticmethod(upload_file)
    upload_file_sync = staticmethod(upload_file_sync)
    upload_and_reply = staticmethod(upload_and_reply)
    handle_gd_command = staticmethod(handle_gd_command)
    register_handlers = staticmethod(register_handlers)
