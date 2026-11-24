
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

LOGGER = logging.getLogger(__name__)

GOFILE_UPLOAD_URL = "https://upload.gofile.io/uploadfile"
DEFAULT_TIMEOUT = (30, 3600)


class GofileUploadError(RuntimeError):
    """Gofile upload error."""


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

    try:
        with path.open("rb") as file_handle:

            response = requests.post(
                GOFILE_UPLOAD_URL,
                headers=headers,
                data=data,
                files={
                    "file": (
                        path.name,
                        file_handle,
                        content_type
                    )
                },
                timeout=timeout,
            )

        response.raise_for_status()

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
) -> dict:

    return await asyncio.to_thread(
        upload_file_sync,
        file_path,
        token,
        folder_id,
        timeout,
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
        "⏳ <b>Uploading to Gofile...</b>\n\n"
        "Please wait."
    )

    try:

        result = await upload_file(
            file_path,
            token=token,
            folder_id=folder_id,
        )

        await status_message.edit_text(
            format_gofile_message(result),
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


# Compatibility class for bot.py imports.
class GoFileUploader:

    upload_file = staticmethod(upload_file)

    upload_file_sync = staticmethod(upload_file_sync)

    upload_and_reply = staticmethod(upload_and_reply)

    handle_go_command = staticmethod(handle_go_command)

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
    "format_gofile_message",
    "gofile_upload",
]
