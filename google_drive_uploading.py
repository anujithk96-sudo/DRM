"""Google Drive uploader for the Telegram downloader bot.

Configure either GOOGLE_SERVICE_ACCOUNT_JSON (full service-account JSON) or
GOOGLE_DRIVE_CREDENTIALS (path to its JSON file). Optionally set
GOOGLE_DRIVE_FOLDER_ID to upload into a folder shared with the service account.
"""
import asyncio
import html
import json
import logging
import os
from typing import Any, Callable, Optional

LOGGER = logging.getLogger(__name__)
SCOPES = ["https://www.googleapis.com/auth/drive"]


class GoogleDriveUploadError(RuntimeError):
    pass


def _get_service():
    try:
        from google.oauth2.service_account import Credentials
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise GoogleDriveUploadError(
            "Google Drive packages are missing. Install requirements.txt again."
        ) from exc

    raw_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    credentials_path = os.environ.get("GOOGLE_DRIVE_CREDENTIALS", "").strip()
    try:
        if raw_json:
            info = json.loads(raw_json)
            credentials = Credentials.from_service_account_info(info, scopes=SCOPES)
        elif credentials_path and os.path.isfile(credentials_path):
            credentials = Credentials.from_service_account_file(credentials_path, scopes=SCOPES)
        else:
            raise GoogleDriveUploadError(
                "Google Drive credentials are not configured. Set "
                "GOOGLE_SERVICE_ACCOUNT_JSON or GOOGLE_DRIVE_CREDENTIALS."
            )
        return build("drive", "v3", credentials=credentials, cache_discovery=False)
    except GoogleDriveUploadError:
        raise
    except Exception as exc:
        raise GoogleDriveUploadError(f"Could not load Google Drive credentials: {exc}") from exc


def upload_file_sync(file_path: str, progress_callback: Optional[Callable] = None) -> dict:
    if not file_path or not os.path.isfile(file_path):
        raise GoogleDriveUploadError("The file to upload was not found.")

    try:
        from googleapiclient.http import MediaFileUpload
        service = _get_service()
        metadata: dict[str, Any] = {"name": os.path.basename(file_path)}
        folder_id = os.environ.get("GOOGLE_DRIVE_FOLDER_ID", "").strip()
        if folder_id:
            metadata["parents"] = [folder_id]

        media = MediaFileUpload(file_path, resumable=True, chunksize=8 * 1024 * 1024)
        request = service.files().create(
            body=metadata, media_body=media,
            fields="id,name,mimeType,size,webViewLink"
        )
        response = None
        while response is None:
            status, response = request.next_chunk()
            if status and progress_callback:
                try:
                    progress_callback(int(status.progress() * 100))
                except Exception:
                    LOGGER.debug("Google Drive progress callback failed", exc_info=True)

        file_id = response.get("id")
        if not file_id:
            raise GoogleDriveUploadError("Google Drive did not return a file ID.")

        # Make the uploaded file accessible through its share link.
        service.permissions().create(
            fileId=file_id,
            body={"type": "anyone", "role": "reader"},
            fields="id",
        ).execute()
        link = response.get("webViewLink") or f"https://drive.google.com/file/d/{file_id}/view"
        return {"id": file_id, "name": response.get("name", os.path.basename(file_path)), "link": link}
    except GoogleDriveUploadError:
        raise
    except Exception as exc:
        raise GoogleDriveUploadError(f"Google Drive upload failed: {exc}") from exc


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
            parse_mode="html", disable_web_page_preview=True,
        )
        return result
    except Exception as exc:
        LOGGER.exception("Google Drive upload failed")
        await status_message.reply_text(
            "❌ <b>Google Drive Upload Failed!</b>\n\n"
            f"<code>{html.escape(str(exc))}</code>", parse_mode="html",
        )
        raise


async def handle_gd_command(client: Any, message: Any) -> None:
    replied = getattr(message, "reply_to_message", None)
    if not replied or not any(getattr(replied, key, None) for key in (
        "document", "video", "audio", "photo", "voice", "video_note", "animation"
    )):
        await message.reply_text("❌ Reply to a Telegram media/file first, then send <code>-gd</code>.", parse_mode="html")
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
    @app.on_message(filters.regex(r"^\s*-gd(?:@\w+)?\s*$") & (filters.private | filters.group))
    async def _gd_command_handler(client: Any, message: Any) -> None:
        try:
            await handle_gd_command(client, message)
        except Exception:
            LOGGER.exception("Manual Google Drive upload failed")


class GoogleDriveUploader:
    upload_file_sync = staticmethod(upload_file_sync)
    upload_and_reply = staticmethod(upload_and_reply)
    handle_gd_command = staticmethod(handle_gd_command)
    register_handlers = staticmethod(register_handlers)
