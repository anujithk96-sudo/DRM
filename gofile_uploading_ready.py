"""
Gofile uploader module for Telegram/Pyrogram leech bots.

Requirements:
    pip install requests

Environment:
    GOFILE_TOKEN=your_gofile_api_token
    GOFILE_FOLDER_ID=optional_existing_gofile_folder_uuid

IMPORTANT:
- Keep GOFILE_TOKEN private. Never commit it to GitHub.
- This module uploads a LOCAL file that your leech process has already downloaded.
- For automatic uploads, call `upload_and_reply(...)` from the successful-download
  part of your existing leech handler.
- For manual `-go`, register `handle_go_command` in your Pyrogram app. By default,
  it uploads the media/document you replied to.
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
from pathlib import Path
from typing import Any, Optional

import requests

LOGGER = logging.getLogger(__name__)

GOFILE_UPLOAD_URL = "https://upload.gofile.io/uploadfile"
DEFAULT_TIMEOUT = (30, 60 * 60)  # connect timeout, read timeout


class GofileUploadError(RuntimeError):
    """Raised when Gofile rejects an upload or returns an invalid response."""


def _get_token(token: Optional[str] = None) -> str:
    value = (token or os.getenv("GOFILE_TOKEN", "")).strip()
    if not value:
        raise GofileUploadError(
            "GOFILE_TOKEN is missing. Add it to your server environment/.env file."
        )
    return value


def _extract_upload_data(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise GofileUploadError("Gofile returned an invalid response.")

    status = payload.get("status")
    if status != "ok":
        detail = payload.get("message") or payload.get("status") or "unknown error"
        raise GofileUploadError(f"Gofile upload failed: {detail}")

    data = payload.get("data") or {}
    if not isinstance(data, dict):
        raise GofileUploadError("Gofile response did not contain upload data.")

    code = data.get("code")
    link = data.get("downloadPage")
    if not link and code:
        link = f"https://gofile.io/d/{code}"

    if not link:
        raise GofileUploadError(
            "Upload response did not contain a share link. Check the Gofile API response."
        )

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
    file_path: str | os.PathLike[str],
    token: Optional[str] = None,
    folder_id: Optional[str] = None,
    timeout: tuple[int, int] = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """
    Upload one local file to the authenticated Gofile account.

    Returns a dict containing `link`, `id`, `name`, `size`, and other metadata.
    """
    path = Path(file_path).expanduser()
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Upload file does not exist: {path}")

    auth_token = _get_token(token)
    headers = {"Authorization": f"Bearer {auth_token}"}
    data = {}
    selected_folder = (folder_id or os.getenv("GOFILE_FOLDER_ID", "")).strip()
    if selected_folder:
        data["folderId"] = selected_folder

    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"

    try:
        with path.open("rb") as file_handle:
            response = requests.post(
                GOFILE_UPLOAD_URL,
                headers=headers,
                data=data,
                files={"file": (path.name, file_handle, content_type)},
                timeout=timeout,
            )
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise GofileUploadError(
                f"Gofile returned non-JSON response (HTTP {response.status_code})."
            ) from exc
        result = _extract_upload_data(payload)
        LOGGER.info("Uploaded %s to Gofile: %s", path.name, result["link"])
        return result
    except requests.RequestException as exc:
        raise GofileUploadError(f"Network/upload error: {exc}") from exc


async def upload_file(
    file_path: str | os.PathLike[str],
    token: Optional[str] = None,
    folder_id: Optional[str] = None,
    timeout: tuple[int, int] = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Async wrapper; safe to call from an async Pyrogram handler."""
    return await asyncio.to_thread(
        upload_file_sync, file_path, token, folder_id, timeout
    )


def format_gofile_message(result: dict[str, Any]) -> str:
    """Create a simple Telegram message for a successful upload."""
    name = result.get("name") or "File"
    link = result["link"]
    size = result.get("size")
    size_text = f"\nSize: {size:,} bytes" if isinstance(size, int) else ""
    return (
        "✅ <b>Gofile upload completed!</b>\n\n"
        f"📁 <b>File:</b> {name}{size_text}\n"
        f"🔗 <b>Download:</b> {link}"
    )


async def upload_and_reply(
    message: Any,
    file_path: str | os.PathLike[str],
    token: Optional[str] = None,
    folder_id: Optional[str] = None,
    reply_to_message_id: Optional[int] = None,
) -> dict[str, Any]:
    """
    Upload a downloaded local file and send its Gofile link in Telegram.

    Call this after the leech/downloader has finished writing the file:
        from gofile_uploading import upload_and_reply
        await upload_and_reply(message, downloaded_file_path)
    """
    status_message = await message.reply_text(
        "⏳ Uploading to Gofile. Please wait..."
    )
    try:
        result = await upload_file(file_path, token=token, folder_id=folder_id)
        await status_message.edit_text(
            format_gofile_message(result),
            disable_web_page_preview=True,
        )
        return result
    except Exception as exc:
        LOGGER.exception("Gofile upload failed")
        await status_message.edit_text(
            f"❌ <b>Gofile upload failed:</b>\n<code>{str(exc)}</code>"
        )
        raise


async def _download_replied_media(client: Any, replied_message: Any) -> str:
    """Download a replied Telegram media/document to a local temporary path."""
    if not replied_message or not (
        getattr(replied_message, "document", None)
        or getattr(replied_message, "video", None)
        or getattr(replied_message, "audio", None)
        or getattr(replied_message, "animation", None)
    ):
        raise GofileUploadError(
            "Reply to a Telegram video/document/audio first, then send -go."
        )

    downloaded = await client.download_media(replied_message)
    if not downloaded:
        raise GofileUploadError("Telegram media download failed.")
    return str(downloaded)


async def handle_go_command(client: Any, message: Any) -> None:
    """
    Pyrogram handler for manual `-go`.

    Register in your main bot file:
        from pyrogram import filters
        from gofile_uploading import handle_go_command
        app.add_handler(
            MessageHandler(handle_go_command, filters.command("go", prefixes="-"))
        )

    Usage: reply to an existing Telegram video/document with `-go`.
    This handler downloads that replied Telegram media, uploads it to Gofile,
    and replies with the Gofile link.
    """
    replied = getattr(message, "reply_to_message", None)
    try:
        local_path = await _download_replied_media(client, replied)
        await upload_and_reply(message, local_path)
    except Exception as exc:
        LOGGER.exception("Manual -go upload failed")
        await message.reply_text(
            f"❌ <b>Gofile:</b> <code>{str(exc)}</code>"
        )


# Compatibility alias for projects that prefer this function name.
gofile_upload = upload_file


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Upload a local file to Gofile.")
    parser.add_argument("file", help="Path to a local file")
    parser.add_argument("--folder-id", default=None, help="Optional Gofile folder UUID")
    args = parser.parse_args()

    uploaded = upload_file_sync(args.file, folder_id=args.folder_id)
    print(uploaded["link"])
