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

LOGGER = logging.getLogger(__name__)
SCOPES = ["https://www.googleapis.com/auth/drive.file"]
DEFAULT_FOLDER_ID = "1-Oes2Qw6cMmVNUMncRUBE1bPwcQ8Pd91"
DEFAULT_TOKEN_PATH = "token.pickle"


class GoogleDriveUploadError(RuntimeError):
    pass


def _resolve_token_path(token_path: Optional[str] = None) -> Path:
    raw = (
        token_path
        or os.environ.get("GDRIVE_TOKEN_PATH", "")
        or os.environ.get("GOOGLE_DRIVE_TOKEN_PATH", "")
        or DEFAULT_TOKEN_PATH
    ).strip()
    path = Path(raw).expanduser()
    if not path.is_absolute():
        base_dir = Path(__file__).resolve().parent
        candidate = base_dir / path
        if candidate.exists():
            return candidate
    return path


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


async def upload_and_reply(status_message: Any, file_path: str) -> dict:
    try:
        await status_message.edit_text(
            "📤 <b>Uploading to Google Drive...</b>\n\n"
            f"📁 <code>{html.escape(os.path.basename(file_path))}</code>",
            parse_mode="html",
        )
        result = await asyncio.to_thread(upload_file_sync, file_path)
        await status_message.reply_text(
            "✅ <b>Google Drive Upload Completed!</b>\n\n"
            f"📁 <b>File:</b> <code>{html.escape(result['name'])}</code>\n"
            f"🔗 <a href=\"{html.escape(result['link'], quote=True)}\">Open Google Drive File</a>",
            parse_mode="html",
            disable_web_page_preview=True,
        )
        return result
    except Exception as exc:
        LOGGER.exception("Google Drive upload failed")
        await status_message.reply_text(
            "❌ <b>Google Drive Upload Failed!</b>\n\n"
            f"<code>{html.escape(str(exc))}</code>",
            parse_mode="html",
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
            parse_mode="html",
        )
        return

    local_path = await client.download_media(replied)
    if not local_path:
        await message.reply_text("❌ Telegram media download failed.")
        return

    try:
        await upload_and_reply(message, local_path)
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
