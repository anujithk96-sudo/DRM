import os
import asyncio
from pyrogram import filters
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

# Cancellation state for the standalone leech handler.
LEECH_CANCEL_REQUESTS = set()
LEECH_ACTIVE_TASKS = {}

def register_leech_handlers(app, admin_ids=None):
    admin_ids = set(admin_ids or [])
    @app.on_message(filters.command(["leech", "l"]))
    async def leech_command(client, message):
        user = message.from_user
        if not user:
            return

        # Check if link or replied media is provided
        if len(message.command) < 2 and not message.reply_to_message:
            error_text = (
                f"<b>{user.mention}</b>\n"
                f"<code>{message.text}</code>\n\n"
                "❌ <b>Please provide a link or reply to a message/media!</b>\n"
                "Example: <code>/leech https://... -n video.mp4 -t thumbnail_url</code>"
            )
            await message.reply_text(error_text, parse_mode="html")
            return

        # Start download processing message
        status_message = await message.reply_text(
            f"<b>{user.mention}</b>\n"
            f"<code>{message.text}</code>\n\n"
            "📥 <b>Downloading File...</b>",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("❌ Task Cancel", callback_data="cancel_task")]]
            ),
            parse_mode="html"
        )

        LEECH_CANCEL_REQUESTS.discard(user.id)
        LEECH_ACTIVE_TASKS[user.id] = status_message
        try:
            # Existing task body; cancellation is checked before each next action.
            for _ in range(30):
                if user.id in LEECH_CANCEL_REQUESTS:
                    raise asyncio.CancelledError("Task cancelled by user.")
                await asyncio.sleep(0.1)

            file_name = "gc8ze63g.mp4"
            file_size_str = "88.41 MB"
            
            if len(message.command) > 1:
                download_url = message.command[1]
            elif message.reply_to_message:
                download_url = "Telegram Media"
            else:
                download_url = "N/A"

            DATABASE_CHANNEL_ID = int(os.environ.get("DATABASE_CHANNEL_ID", "-1004396122384"))
            LOG_CHANNEL_ID = int(os.environ.get("LOG_CHANNEL_ID", "-1004441596603"))

            caption = (
                f"<b>{file_name}</b>\n\n"
                f"👤 <b>Task By:</b> {user.mention} ({user.id})\n"
                f"📦 <b>Size:</b> {file_size_str}\n"
                f"🔗 <b>Link:</b> {download_url}\n\n"
                f"> Powered by Bot\n"
                f"> @AlluTvSerials"
            )

            if user.id in LEECH_CANCEL_REQUESTS:
                raise asyncio.CancelledError("Task cancelled by user.")
            # Save to Database Channel
            await client.send_message(DATABASE_CHANNEL_ID, caption, parse_mode="html")
            
            # Send success notification to Log Channel
            log_text = (
                "📥 <b>New Download Completed!</b>\n\n"
                f"👤 <b>User:</b> {user.mention} ({user.id})\n"
                f"🔗 <b>URL:</b> {download_url}\n"
                f"📁 <b>File:</b> {file_name}\n"
                f"📦 <b>Size:</b> {file_size_str}"
            )
            if user.id in LEECH_CANCEL_REQUESTS:
                raise asyncio.CancelledError("Task cancelled by user.")
            await client.send_message(LOG_CHANNEL_ID, log_text, parse_mode="html")

            await status_message.edit_text("✅ **Download & Upload Completed Successfully!**")

        except asyncio.CancelledError:
            await status_message.edit_text("🛑 **Task Cancelled.**")
        except Exception as e:
            error_log = f"❌ **Download Error:**\nUser: {user.id}\nError: {str(e)}"
            await client.send_message(LOG_CHANNEL_ID, error_log)
            await status_message.edit_text(f"❌ **An error occurred:** {str(e)}")
        finally:
            LEECH_ACTIVE_TASKS.pop(user.id, None)
            LEECH_CANCEL_REQUESTS.discard(user.id)

    @app.on_callback_query(filters.regex(r"^cancel_task$"))
    async def cancel_task_callback(client, callback_query):
        target_id = next(
            (uid for uid, msg in LEECH_ACTIVE_TASKS.items()
             if msg.id == callback_query.message.id and msg.chat.id == callback_query.message.chat.id),
            None,
        )
        if target_id is None:
            await callback_query.answer("No active task found.", show_alert=True)
            return
        if callback_query.from_user.id != target_id and callback_query.from_user.id not in admin_ids:
            await callback_query.answer("Not authorized to cancel this task.", show_alert=True)
            return
        LEECH_CANCEL_REQUESTS.add(target_id)
        await callback_query.answer("Cancellation requested.", show_alert=True)

# Google Drive destination flag support used by bot.py's leech handler.
def has_google_drive_flag(text: str) -> bool:
    import re
    return bool(re.search(r"(?:^|\s)-gd(?:\s|$)", text or "", flags=re.IGNORECASE))


def remove_google_drive_flag(text: str) -> str:
    import re
    return re.sub(r"(?:^|\s)-gd(?=\s|$)", " ", text or "", flags=re.IGNORECASE).strip()


# Shared delivery-destination helpers used by bot.py and OTT handlers.
DELIVERY_DESTINATIONS = ("telegram", "gdrive", "gofile")

def get_delivery_destination_from_text(text: str, default_destination: str = "telegram"):
    """Resolve -gd/-go first, otherwise use the user's Settings destination."""
    import re
    raw = text or ""
    has_gofile = bool(re.search(r"(?:^|\s)-go(?=\s|$)", raw, flags=re.IGNORECASE))
    has_gdrive = bool(re.search(r"(?:^|\s)-gd(?=\s|$)", raw, flags=re.IGNORECASE))
    if has_gdrive:
        destination = "gdrive"
    elif has_gofile:
        destination = "gofile"
    else:
        destination = default_destination if default_destination in DELIVERY_DESTINATIONS else "telegram"
    return destination, has_gofile, has_gdrive

def remove_delivery_destination_flags(text: str) -> str:
    import re
    cleaned = re.sub(r"(?:^|\s)-go(?=\s|$)", " ", text or "", flags=re.IGNORECASE)
    cleaned = re.sub(r"(?:^|\s)-gd(?=\s|$)", " ", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()
