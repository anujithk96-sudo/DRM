

# Telegram custom animated emoji support for HTML-formatted messages.
import re
_CUSTOM_EMOJI_IDS = {
    '🛡': '5197288647275071607',
    '✅': '5895231943955451762',
    '❌': '5465665476971471368',
    '🚫': '5872829476143894491',
    '⚡️': '5431449001532594346',
    '⌛': '5386367538735104399',
    '🔴': '5852753450382659113',
    '🔍': '5231012545799666522',
    '⛔️': '5370675038200541160',
    '#⃣': '5800835941543186089',
    '🔖': '5222444124698853913',
    '📢': '5771695636411847302',
    'ℹ️': '5334544901428229844',
    '🎬': '5375464961822695044',
    '🛜': '5839354140261619193',
    '😊': '5402549639771596623',
    '🔜': '5440621591387980068',
    '🗃': '5967456680940671207',
    '📥': '5443127283898405358',
    '📤': '5445355530111437729',
    '📷': '5890744068203352126',
    '⏱': '5382194935057372936',
}
_CUSTOM_EMOJI_PATTERN = re.compile("|".join(re.escape(item) for item in sorted(_CUSTOM_EMOJI_IDS, key=len, reverse=True)))

def custom_emoji_text(value):
    if not isinstance(value, str):
        return value
    return _CUSTOM_EMOJI_PATTERN.sub(
        lambda match: f'<tg-emoji emoji-id="{_CUSTOM_EMOJI_IDS[match.group(0)]}">{match.group(0)}</tg-emoji>',
        value,
    )

import os
import time
import logging
import asyncio
import threading
import aiohttp
import subprocess
import random
import string
import re
import pytz
import glob
import tempfile
import shutil
import html
import json
from datetime import datetime, timedelta
from urllib.parse import urlparse
from pyrogram import Client, filters, idle, StopPropagation
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove, InputMediaPhoto
from pyrogram.errors import UserNotParticipant, FloodWait, UserIsBlocked, InputUserDeactivated, PeerIdInvalid
import yt_dlp
from aiohttp import web

# Import Custom Handlers & Modules
from jiohotstar import register_jiohotstar_handlers
from SonyLIV import register_sonyliv_handlers, is_sonyliv_url
from Netflix import register_netflix_handlers
from recording import register_recording_handlers
from youtube_formats import (
    SUPPORTED_VIDEO_HEIGHTS,
    supported_quality_heights,
    extract_info_with_cookie_fallback,
    selected_video_height,
    youtube_format_for_height,
    estimate_quality_size,
)

# Added cloud-link downloader engine (GoFile).
from gofile_engine import GoFile
from gofile_uploading import GoFileUploader
from google_drive_uploading import GoogleDriveUploader
from leech import (
    has_google_drive_flag, remove_google_drive_flag,
    get_delivery_destination_from_text, remove_delivery_destination_flags,
)
from database.users_chats_db import db

# Logging Setup
logging.basicConfig(level=logging.INFO)

API_ID = int(os.environ.get("API_ID", "0"))
API_HASH = os.environ.get("API_HASH", "")
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")

# Channel IDs
DATABASE_CHANNEL_ID = -1003734307723
CLOUD_DB_CHANNEL_ID = -1003734307723
LOG_CHANNEL_ID = int(os.environ.get("LOG_CHANNEL_ID", "-1004441596603"))
ALLOWED_GROUP_ID = int(os.environ.get("ALLOWED_GROUP_ID", "0"))

ADMIN_ID = 1727225499
# Add extra trusted setup/admin user IDs in .env as ADMIN_IDS=123456,789012
_extra_admin_ids = {
    int(value.strip()) for value in os.environ.get("ADMIN_IDS", "").split(",")
    if value.strip().isdigit()
}
ADMINS = sorted({ADMIN_ID, *_extra_admin_ids})

# Footer Branding Blockquote Format
def get_branding_footer():
    return "\n\n> **Powered by Anujith & Vishnu❤️**\n> **@Allu_Otts**"

# Premium, Referral & Payment Variables
REFERAL_COUNT = int(os.environ.get('REFERAL_COUNT', '20'))
REFERAL_PREMEIUM_TIME = os.environ.get('REFERAL_PREMEIUM_TIME', '1month')
PAYMENT_QR = os.environ.get('PAYMENT_QR', 'https://ibb.co/678cqzZb')
PAYMENT_TEXT = os.environ.get('PAYMENT_TEXT', '<b>✨ ᴀᴠᴀɪʟᴀʙʟᴇ ᴘʟᴀɴꜱ ❤️ ✨\n\n• 20ʀs - 1 ᴅᴀʏ\n• 60ʀs - 7 ᴅᴀʏꜱ\n• 120ʀs - 12 ᴅᴀʏꜱ\n• 260ʀs - 28 ᴅᴀʏꜱ\n\n🎁 <u>ᴘʀᴇᴍɪᴜᴍ ғᴇᴀᴛᴜʀᴇs</u> 🎁\n\n• Full Admin Support\n• Full Quality\n• Direct Files\n\n🚀 If you are interested in taking these plans, please contact the admin via the button below! 👇</b>')
OWNER_USERNAME = os.environ.get('OWNER_USERNAME', 'Allu_Otts_Support')

# Command Image URLs & Text Configurations
START_IMAGE_URL = "https://ibb.co/pB9zTQLr"
OTTS_IMAGE_URL = "https://ibb.co/hx5pQv0L"
HELP_IMAGE_URL = "https://ibb.co/0jqt4Tj2"
SETTINGS_IMAGE_URL = "https://ibb.co/jvHTBZQg"
ID_IMAGE_URL = "https://ibb.co/S43bBY6t"

OTTS_TEXT = (
    "<b>🔥 ALLU OTT Downloader🔥</b>\n\n"
    "<b>✅ Supported OTTs:</b>\n\n"
    "🎬 JioHotstar / Hotstar\n"
    "🔥 Netflix\n"
    "📺 SonyLIV\n"
    "🎞️ Manorama Max\n"
    "🎭 YouTube\n"
    "🎥 Instagram\n"
    "🎬 Google Drive\n"
    "🎞️ Gofile\n"
    "❤️ Telegram Link Support\n"
    "🍿 M3U8\n"
    "🎵 MP4, MP3\n"
    "🎥 M3U8 Link Recording (Live TV Recording)"
    "😇Live Channel Recording (Channel ID Using Then Downloading)"
    "🥳 Zee5 Comming Soon 🔜"
    "🥰Sun NXT Comming Soon 🔜"
    "🎖️ Multi Link Support\n\n"
    "<b>Baki OTTS Coming... </b>\n\n"
    "<b>✅ Movies & Series Supported (where available)</b>\n\n"
    "✨ You can use the /plan command to check the plans. If you are interested, please DM @Allu_Otts_Support!"
)

app = Client("LeechBot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)
GoFileUploader.register_handlers(app, filters)
GoogleDriveUploader.register_handlers(app, filters)


# Force Subscribe: users must join the official updates channel before using the bot.
FORCE_SUB_CHANNEL = "@Allu_Otts"
FORCE_SUB_CHANNEL_URL = "https://t.me/Allu_Otts"
FORCE_SUB_IMAGE_URL = "https://ibb.co/Tqc32x6v"
_force_sub_direct_image_url = None

async def get_force_sub_image_url():
    """Resolve the ImgBB page to its direct image URL for Telegram sendPhoto."""
    global _force_sub_direct_image_url
    if _force_sub_direct_image_url:
        return _force_sub_direct_image_url
    try:
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(FORCE_SUB_IMAGE_URL) as response:
                page = await response.text()
        meta = re.search(
            r"""<meta[^>]*property=["']og:image["'][^>]*>""",
            page,
            flags=re.IGNORECASE
        )
        if meta:
            content = re.search(
                r"""content=["']([^"']+)["']""",
                meta.group(0),
                flags=re.IGNORECASE
            )
            if content:
                _force_sub_direct_image_url = html.unescape(content.group(1))
                return _force_sub_direct_image_url
    except Exception as e:
        logging.warning("Could not resolve Force Subscribe image URL: %s", e)
    return FORCE_SUB_IMAGE_URL

async def is_force_subscribed(client, user_id):
    try:
        member = await client.get_chat_member(FORCE_SUB_CHANNEL, user_id)
        status = str(member.status).upper().split(".")[-1]
        if status == "RESTRICTED":
            return bool(getattr(member, "is_member", False))
        return status in ("OWNER", "ADMINISTRATOR", "MEMBER")
    except UserNotParticipant:
        return False
    except Exception as e:
        logging.warning("Force Subscribe check failed for %s: %s", user_id, e)
        return False

async def send_force_sub_message(client, message):
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("ALLU OTT Update Channel", url=FORCE_SUB_CHANNEL_URL)],
        [InlineKeyboardButton("🔄 Try Again", callback_data="force_sub_check")]
    ])
    caption = (
        "⚠️ <b>Please join the channel before using the bot!</b>\n\n"
"Everyone must join the channel below to use this bot. "
"After joining, click the <b>Try Again</b> button."
    )
    try:
        photo = await get_force_sub_image_url()
        await message.reply_photo(photo=photo, caption=caption, reply_markup=keyboard)
    except Exception as e:
        logging.warning("Force Subscribe photo send failed: %s", e)
        await message.reply_text(caption, reply_markup=keyboard)

@app.on_message(
    (filters.private | filters.chat(ALLOWED_GROUP_ID)) & ~filters.service,
    group=-1
)
async def force_subscribe_message_guard(client, message):
    user = message.from_user
    if not user or user.is_bot:
        return
    if user.id in BANNED_USERS:
        raise StopPropagation
    if await is_force_subscribed(client, user.id):
        return
    await send_force_sub_message(client, message)
    raise StopPropagation

@app.on_callback_query(filters.regex("^force_sub_check$"), group=-1)
async def force_subscribe_retry_callback(client, query):
    user = query.from_user
    if not user:
        await query.answer("Unable to verify your account.", show_alert=True)
        return
    if await is_force_subscribed(client, user.id):
        await query.answer("✅ Subscription verified!")
        try:
            await query.message.delete()
        except Exception:
            pass
        await client.send_message(
            user.id,
            "✅ <b>You have successfully joined the channel. You can now use the bot!</b>"
        )
    else:
        await query.answer(
            "❌ ആദ്യം ALLU OTT Update Channel-ൽ ജോയിൻ ചെയ്യുക.",
            show_alert=True
        )


# Register plugin handlers immediately so OTT links/callbacks are matched before generic handlers.
register_jiohotstar_handlers(
    app,
    premium_check=lambda user_id: is_premium(user_id),
    admin_ids=ADMINS,
    settings_provider=lambda user_id: {
        "thumbnail": USER_THUMBNAILS.get(user_id),
        "format": get_user_video_format(user_id),
        "mode": USER_FILE_MODES.get(user_id, "video"),
        "release_tag": get_user_release_tag(user_id),
        "destination": get_user_delivery_destination(user_id),
    },
    database_channel_id=DATABASE_CHANNEL_ID,
    log_channel_id=LOG_CHANNEL_ID,
)

USER_THUMBNAILS = {}
WAITING_FOR_THUMB = set()
WAITING_FOR_RELEASE_TAG = set()
DEFAULT_RELEASE_TAG = "ALLU OTTS Support"
RELEASE_TAGS_FILE = "release_tags.json"

def load_release_tags():
    try:
        with open(RELEASE_TAGS_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
            return {int(uid): str(tag) for uid, tag in data.items() if str(tag).strip()}
    except (FileNotFoundError, json.JSONDecodeError, OSError, ValueError, TypeError):
        return {}

USER_RELEASE_TAGS = load_release_tags()

def save_release_tags():
    temp_path = RELEASE_TAGS_FILE + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as file:
        json.dump({str(uid): tag for uid, tag in USER_RELEASE_TAGS.items()},
                  file, ensure_ascii=False, indent=2)
    os.replace(temp_path, RELEASE_TAGS_FILE)

def get_user_release_tag(user_id):
    return USER_RELEASE_TAGS.get(user_id, DEFAULT_RELEASE_TAG)

def add_release_tag_to_file(file_path, user_id):
    if not file_path or not os.path.isfile(file_path):
        return file_path
    stem, extension = os.path.splitext(file_path)
    if extension.lower() not in {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v"}:
        return file_path
    tag = get_user_release_tag(user_id).strip()
    tag = re.sub(r'[\\\\/:*?"<>|]+', "_", tag).strip(" .")
    if not tag or os.path.basename(stem).endswith(tag):
        return file_path
    new_path = f"{stem} {tag}{extension}"
    if len(os.path.basename(new_path)) > 240:
        allowed = max(1, 240 - len(os.path.basename(stem)) - len(extension) - 1)
        new_path = f"{stem} {tag[:allowed]}{extension}"
    if os.path.abspath(new_path) == os.path.abspath(file_path):
        return file_path
    if os.path.exists(new_path):
        base, ext = os.path.splitext(new_path)
        new_path = f"{base}_{int(time.time())}{ext}"
    os.rename(file_path, new_path)
    return new_path


VIDEO_FORMATS_FILE = "video_formats.json"

def load_video_formats():
    try:
        with open(VIDEO_FORMATS_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
            return {
                int(uid): ("mkv" if str(fmt).lower() == "mkv" else "mp4")
                for uid, fmt in data.items()
            }
    except (FileNotFoundError, json.JSONDecodeError, OSError, ValueError, TypeError):
        return {}

USER_VIDEO_FORMATS = load_video_formats()

def save_video_formats():
    temp_path = VIDEO_FORMATS_FILE + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as file:
        json.dump({str(uid): fmt for uid, fmt in USER_VIDEO_FORMATS.items()},
                  file, ensure_ascii=False, indent=2)
    os.replace(temp_path, VIDEO_FORMATS_FILE)

def get_user_video_format(user_id):
    return USER_VIDEO_FORMATS.get(user_id, "mkv")

def convert_video_to_user_format(file_path, user_id):
    if not file_path or not os.path.isfile(file_path):
        return file_path
    extension = os.path.splitext(file_path)[1].lower()
    video_extensions = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".flv", ".ts"}
    if extension not in video_extensions:
        return file_path

    target_format = get_user_video_format(user_id)
    target_extension = "." + target_format
    if extension == target_extension:
        return file_path

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is required to convert videos to the selected " + target_format.upper() + " format.")

    target_path = os.path.splitext(file_path)[0] + target_extension
    if os.path.abspath(target_path) == os.path.abspath(file_path):
        return file_path
    if os.path.exists(target_path):
        target_path = os.path.splitext(target_path)[0] + f"_{int(time.time())}" + target_extension

    base_command = [ffmpeg, "-y", "-i", file_path, "-map", "0:v:0", "-map", "0:a?", "-sn"]
    copy_command = base_command + ["-c", "copy"]
    if target_format == "mp4":
        copy_command += ["-movflags", "+faststart"]
    copy_command += [target_path]
    result = subprocess.run(copy_command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    if result.returncode != 0:
        transcode_command = base_command + ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                                            "-c:a", "aac", "-b:a", "192k"]
        if target_format == "mp4":
            transcode_command += ["-movflags", "+faststart"]
        transcode_command += [target_path]
        result = subprocess.run(transcode_command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    if result.returncode != 0 or not os.path.isfile(target_path) or os.path.getsize(target_path) == 0:
        if os.path.exists(target_path):
            os.remove(target_path)
        detail = (result.stderr or "Unknown FFmpeg error")[-700:]
        raise RuntimeError("Could not convert video to " + target_format.upper() + ": " + detail)

    os.remove(file_path)
    return target_path

USER_DELIVERY_DESTINATIONS = {}
USER_YTDL_DESTINATIONS = {}

DELIVERY_DESTINATIONS = ("telegram", "gdrive", "gofile")
DELIVERY_LABELS = {
    "telegram": "Telegram",
    "gdrive": "Google Drive",
    "gofile": "Gofile",
}

def get_user_delivery_destination(user_id):
    destination = USER_DELIVERY_DESTINATIONS.get(user_id, "telegram")
    return destination if destination in DELIVERY_DESTINATIONS else "telegram"

def get_destination_from_flags(text, user_id=None):
    default_destination = (
        get_user_delivery_destination(user_id) if user_id is not None else "telegram"
    )
    return get_delivery_destination_from_text(text, default_destination)

def remove_delivery_flags(text):
    return remove_delivery_destination_flags(text)

def destination_upload_flags(destination):
    return destination == "gofile", destination == "gdrive"

def build_user_settings_keyboard(user_id):
    has_thumb = "Yes 🖼️" if user_id in USER_THUMBNAILS and USER_THUMBNAILS[user_id] else "No ❌"
    current_mode = USER_FILE_MODES.get(user_id, "video")
    mode_text = "📹 Video Format" if current_mode == "video" else "📁 Document Format"
    current_format = get_user_video_format(user_id).upper()
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"Thumbnail Set: {has_thumb}", callback_data="set_thumb")],
        [InlineKeyboardButton(f"Mode: {mode_text}", callback_data="toggle_mode")],
        [InlineKeyboardButton(
            f"☁️ Deliver to: {DELIVERY_LABELS[get_user_delivery_destination(user_id)]}",
            callback_data="toggle_delivery_destination",
        )],
        [InlineKeyboardButton("👁️ View Thumbnail", callback_data="view_thumb")],
        [InlineKeyboardButton("🏷️ Release Tag", callback_data="set_release_tag")],
        [InlineKeyboardButton(f"📁 Format: {current_format}", callback_data="toggle_video_format")],
        [InlineKeyboardButton("🗑️ Remove Thumbnail", callback_data="remove_thumb")]
    ])

USER_YTDL_LINKS = {}
USER_YTDL_NAMES = {}
USER_YTDL_THUMBS = {}
USER_FILE_MODES = {}
USER_STATES = {}
RENAME_DATA = {}

ACTIVE_TASKS = {}
USER_TASK_LIMIT = 5
CANCEL_REQUESTS = set()
CANCEL_EVENTS = {}

def request_task_cancel(user_id):
    """Signal cancellation to async callbacks and worker-thread download hooks."""
    CANCEL_REQUESTS.add(user_id)
    event = CANCEL_EVENTS.get(user_id)
    if event is not None:
        event.set()

def task_cancelled(user_id):
    event = CANCEL_EVENTS.get(user_id)
    return user_id in CANCEL_REQUESTS or (event is not None and event.is_set())

def raise_if_task_cancelled(user_id):
    if task_cancelled(user_id):
        raise RuntimeError("Task cancelled by user/admin.")

def register_task(user_id):
    previous = ACTIVE_TASKS.get(user_id, 0)
    ACTIVE_TASKS[user_id] = previous + 1
    if previous == 0 or user_id not in CANCEL_EVENTS or CANCEL_EVENTS[user_id].is_set():
        CANCEL_EVENTS[user_id] = threading.Event()
    return CANCEL_EVENTS[user_id]

def finish_task(user_id):
    if user_id in ACTIVE_TASKS:
        ACTIVE_TASKS[user_id] -= 1
        if ACTIVE_TASKS[user_id] <= 0:
            del ACTIVE_TASKS[user_id]
            CANCEL_EVENTS.pop(user_id, None)
            CANCEL_REQUESTS.discard(user_id)

def parse_download_options(text):
    """Extract -n and -t options without leaving them in the source URL text."""
    source = (text or "").strip()
    options = {}
    for flag, key in (("-n", "name"), ("-t", "thumb")):
        pattern = rf'(?<!\S){re.escape(flag)}(?:\s+|=)(?:"([^"]+)"|\'([^\']+)\'|(.+?))(?=\s+-[A-Za-z]+(?:\s|=)|$)'
        match = re.search(pattern, source, flags=re.IGNORECASE)
        if match:
            options[key] = next((part for part in match.groups() if part is not None), "").strip()
            source = source[:match.start()] + " " + source[match.end():]
    return re.sub(r'\s+', ' ', source).strip(), options.get("name"), options.get("thumb")

def apply_custom_filename(file_path, custom_name, index=1, total=1):
    if not custom_name or not file_path or not os.path.isfile(file_path):
        return file_path
    requested = os.path.basename(str(custom_name).strip())
    requested = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", requested).strip(" .")
    if not requested:
        return file_path
    old_ext = os.path.splitext(file_path)[1]
    root, requested_ext = os.path.splitext(requested)
    if requested_ext:
        filename = requested if total == 1 else f"{root}_{index}{requested_ext}"
    else:
        filename = (requested if total == 1 else f"{requested}_{index}") + old_ext
    target = os.path.join(os.path.dirname(file_path), filename)
    if os.path.abspath(target) == os.path.abspath(file_path):
        return file_path
    if os.path.exists(target):
        base, ext = os.path.splitext(target)
        target = f"{base}_{int(time.time())}{ext}"
    os.replace(file_path, target)
    return target

PREMIUM_USERS = {}
BANNED_USERS = set()
REDEEM_CODE = {}

class TempHolder:
    def __init__(self):
        self.U_NAME = "ott_downloader5_bot"
temp = TempHolder()

PREMIUM_LOGS = LOG_CHANNEL_ID

def generate_code(length=10):
    letters_and_digits = string.ascii_letters + string.digits
    return ''.join(random.choice(letters_and_digits) for _ in range(length))

async def get_seconds(time_string):
    time_string = time_string.strip().lower()
    if time_string.endswith("min"):
        val = int(time_string[:-3])
        return val * 60
    elif time_string.endswith("m"):
        val = int(time_string[:-1])
        return val * 60
    elif time_string.endswith("hour") or time_string.endswith("hrs"):
        val = int(time_string[:-4]) if time_string.endswith("hour") else int(time_string[:-3])
        return val * 3600
    elif time_string.endswith("h"):
        val = int(time_string[:-1])
        return val * 3600
    elif time_string.endswith("day") or time_string.endswith("days"):
        val = int(time_string[:-3]) if time_string.endswith("day") else int(time_string[:-4])
        return val * 86400
    elif time_string.endswith("d"):
        val = int(time_string[:-1])
        return val * 86400
    elif time_string.endswith("month"):
        val = int(time_string[:-5])
        return val * 2592000
    else:
        if time_string.isdigit():
            return int(time_string) * 86400
    return 0

async def web_handler(request):
    return web.Response(text="Bot is Live! 🚀")

async def start_web_server():
    web_app = web.Application()
    web_app.add_routes([web.get("/", web_handler)])
    runner = web.AppRunner(web_app)
    await runner.setup()
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logging.info(f"Web server started on port {port}")

def human_bytes(size):
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    while size >= 1024 and i < len(units) - 1:
        size /= 1024
        i += 1
    return f"{size:.2f} {units[i]}"

async def log_download_completed(client, user_id, user_name, url, file_path, quality="Best / HD"):
    """Send a consistent successful-download record to the configured log channel."""
    try:
        filename = os.path.basename(file_path) if file_path else "Unknown file"
        size = os.path.getsize(file_path) if file_path and os.path.isfile(file_path) else 0
        message = (
            "📥 <b>New Download Completed!</b>\n\n"
            f"👤 <b>User:</b> {html.escape(str(user_name or 'User'))} "
            f"(<code>{int(user_id)}</code>)\n"
            f"🔗 <b>URL:</b> {html.escape(str(url or 'N/A'))}\n"
            f"📁 <b>File:</b> {html.escape(filename)}\n"
            f"📦 <b>Size:</b> {human_bytes(size)}\n"
            f"🎬 <b>Quality:</b> {html.escape(str(quality or 'N/A'))}"
        )
        await client.send_message(custom_emoji_text(LOG_CHANNEL_ID), message, parse_mode="html", disable_web_page_preview=True)
    except Exception:
        logging.exception("Could not send download-completed log")


async def log_download_error(client, user_id, user_name, url, error, service="Download"):
    """Send a consistent failure record to the configured log channel."""
    try:
        message = (
            f"⚠️ <b>{html.escape(str(service))} Failed / Error Occurred!</b>\n\n"
            f"👤 <b>User:</b> {html.escape(str(user_name or 'User'))} "
            f"(<code>{int(user_id)}</code>)\n"
            f"🔗 <b>URL:</b> {html.escape(str(url or 'N/A'))}\n"
            f"❗ <b>Error Details:</b> <code>{html.escape(str(error)[:2500])}</code>"
        )
        await client.send_message(custom_emoji_text(LOG_CHANNEL_ID), message, parse_mode="html", disable_web_page_preview=True)
    except Exception:
        logging.exception("Could not send download-error log")


def get_youtube_cookie_file():
    return "youtube_cookies.txt" if os.path.isfile("youtube_cookies.txt") else None

def is_premium(user_id):
    if user_id in ADMINS:
        return True
    if user_id in PREMIUM_USERS:
        if time.time() < PREMIUM_USERS[user_id]:
            return True
        else:
            del PREMIUM_USERS[user_id]
    return False

# SonyLIV-only URL/quality menu integration. Downloads reuse process_download
# and the existing Telegram upload, cancellation, thumbnail and delivery flow.
register_sonyliv_handlers(
    app,
    premium_check=is_premium,
    user_links=USER_YTDL_LINKS,
    user_names=USER_YTDL_NAMES,
    user_thumbs=USER_YTDL_THUMBS,
    user_destinations=USER_YTDL_DESTINATIONS,
    parse_options=parse_download_options,
    destination_from_flags=get_destination_from_flags,
)

# Register Netflix handlers so Netflix.py is loaded by the main bot process.
register_netflix_handlers(
    app,
    premium_check=is_premium,
    admin_ids=ADMINS,
    database_channel_id=DATABASE_CHANNEL_ID,
    log_channel_id=LOG_CHANNEL_ID,
    user_links=USER_YTDL_LINKS,
)

def get_video_info(file_path):
    duration = 0
    width = 0
    height = 0
    try:
        cmd = [
            "ffprobe", "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "format=duration:stream=width,height",
            "-of", "default=noprint_wrappers=1:nokey=1",
            file_path
        ]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        lines = result.stdout.strip().split("\n")
        if len(lines) >= 3:
            width = int(lines[0]) if lines[0].isdigit() else 0
            height = int(lines[1]) if lines[1].isdigit() else 0
            duration = int(float(lines[2])) if lines[2] else 0
    except Exception as e:
        logging.error(f"Error getting video info: {e}")
    return duration, width, height

def generate_thumbnail(video_path, user_id):
    os.makedirs("thumbnails", exist_ok=True)
    thumb_path = f"thumbnails/auto_{user_id}.jpg"
    try:
        cmd = [
            "ffmpeg", "-ss", "00:00:05", "-i", video_path,
            "-vframes", "1", "-q:v", "2", thumb_path, "-y"
        ]
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if os.path.exists(thumb_path) and os.path.getsize(thumb_path) > 0:
            return thumb_path
    except Exception as e:
        logging.error(f"Error generating thumbnail: {e}")
    return None

def download_youtube_thumbnail(thumbnail_url, user_id):
    os.makedirs("thumbnails", exist_ok=True)
    thumb_path = f"thumbnails/yt_{user_id}.jpg"
    try:
        import requests
        response = requests.get(thumbnail_url, timeout=10)
        if response.status_code == 200:
            with open(thumb_path, "wb") as f:
                f.write(response.content)
            if os.path.exists(thumb_path) and os.path.getsize(thumb_path) > 0:
                converted_thumb = f"thumbnails/thumb_{user_id}.jpg"
                result = subprocess.run(
                    ["ffmpeg", "-y", "-i", thumb_path, "-vf",
                     "scale=320:320:force_original_aspect_ratio=decrease",
                     "-q:v", "5", converted_thumb],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE
                )
                if os.path.exists(thumb_path):
                    os.remove(thumb_path)
                if result.returncode == 0 and os.path.exists(converted_thumb):
                    return converted_thumb
                elif os.path.exists(thumb_path):
                    return thumb_path
    except Exception as e:
        logging.error(f"Error downloading YouTube thumbnail: {e}")
    return None

def get_progress_bar(percentage):
    completed = int(percentage / 10)
    remaining = 10 - completed
    return "█" * completed + "░" * remaining

async def download_thumbnail_from_source(client, thumb_source, user_id):
    os.makedirs("thumbnails", exist_ok=True)
    custom_thumb_path = f"thumbnails/custom_{user_id}.jpg"
    try:
        if "t.me/" in thumb_source:
            parts = thumb_source.strip("/").split("/")
            msg_id = int(parts[-1])
            channel_username = parts[-2]
            target_msg = await client.get_messages(channel_username, msg_id)
            if target_msg and target_msg.media:
                downloaded_thumb = await client.download_media(target_msg, file_name=custom_thumb_path)
                if downloaded_thumb and os.path.exists(downloaded_thumb):
                    return downloaded_thumb
        else:
            async with aiohttp.ClientSession() as session:
                async with session.get(thumb_source) as resp:
                    if resp.status == 200:
                        with open(custom_thumb_path, "wb") as f:
                            f.write(await resp.read())
                        if os.path.exists(custom_thumb_path) and os.path.getsize(custom_thumb_path) > 0:
                            return custom_thumb_path
    except Exception as e:
        logging.error(f"Failed to fetch custom thumbnail from -t: {e}")
    return None

def download_instagram_photos(url, download_path):
    cookie_file_path = "instagram_com_cookies.txt" if os.path.exists("instagram_com_cookies.txt") else "cookies.txt"
    ydl_opts = {
        "outtmpl": os.path.join(download_path, "%(id)s_%(autonumber)03d.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": False,
        "noplaylist": False,
        "extract_flat": False,
        "retries": 5,
        "fragment_retries": 5,
        "extractor_retries": 5,
        "file_access_retries": 3,
        "socket_timeout": 30,
        "cookiefile": cookie_file_path if os.path.exists(cookie_file_path) else None,
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if not info:
            raise RuntimeError("Instagram did not return downloadable post information.")

    image_extensions = {".jpg", ".jpeg", ".png", ".webp"}
    images = []
    for root, _, files in os.walk(download_path):
        for filename in files:
            if os.path.splitext(filename)[1].lower() in image_extensions:
                image_path = os.path.join(root, filename)
                if os.path.isfile(image_path) and os.path.getsize(image_path) > 0:
                    images.append(image_path)

    return sorted(set(images), key=lambda path: os.path.relpath(path, download_path).lower())

@app.on_message(filters.command("id") & (filters.private | filters.chat(ALLOWED_GROUP_ID)))
async def id_command_handler(client: Client, message: Message):
    user_id = message.from_user.id
    if user_id in BANNED_USERS:
        return

    target_user = message.from_user
    chat_info = message.chat
    forward_info = message.forward_from_chat
    forward_sender_name = message.forward_sender_name
    forward_from = message.forward_from

    response_text = ""

    if forward_info:
        f_title = forward_info.title or "Unknown"
        f_username = f"@{forward_info.username}" if forward_info.username else "No Username"
        f_id = forward_info.id
        f_type = forward_info.type
        
        response_text = (
            f"📌 Forwarded Source Info:\n"
            f"📁 Title/Name: {f_title}\n"
            f"📁 Type: {f_type}\n"
            f"📁 Chat ID: {f_id}\n"
            f"📁 Username: {f_username}\n"
        )
    elif forward_from:
        response_text = (
            f"📌 Forwarded User Info:\n"
            f"📁 First Name: {forward_from.first_name}\n"
            f"📁 User ID: {forward_from.id}\n"
            f"📁 Username: @{forward_from.username if forward_from.username else 'None'}\n"
        )
    elif forward_sender_name:
        response_text = (
            f"📌 Forwarded Source Info:\n"
            f"📁 Sender Name: {forward_sender_name}\n"
        )

    elif message.reply_to_message and message.reply_to_message.from_user:
        target_user = message.reply_to_message.from_user
        first_name = target_user.first_name or "None"
        last_name = target_user.last_name or ""
        username = f"@{target_user.username}" if target_user.username else "No Username"
        user_id_target = target_user.id
        dc_id = getattr(target_user, "dc_id", "Unknown")

        response_text = (
            f"👤 Replied User Info:\n"
            f"📁 First Name: {first_name} {last_name}\n"
            f"📁 Username: {username}\n"
            f"📁 Telegram ID: {user_id_target}\n"
            f"📁 Data Centre: {dc_id}\n"
        )

    if chat_info.type.value in ["group", "supergroup"]:
        group_title = chat_info.title
        group_id = chat_info.id
        
        response_text += (
            f"\n🏢 Current Group Info:\n"
            f"📁 Group Name: {group_title}\n"
            f"📁 Group ID: {group_id}\n"
        )

    if not response_text or (not forward_info and not forward_from and not forward_sender_name and not message.reply_to_message):
        first_name = target_user.first_name or "None"
        last_name = target_user.last_name or ""
        username = f"@{target_user.username}" if target_user.username else "No Username"
        user_id_target = target_user.id
        dc_id = getattr(target_user, "dc_id", "Unknown")

        response_text = (
            f"📁 First Name: {first_name} {last_name}\n"
            f"📁 Last Name: {last_name}\n"
            f"📁 Username: {username}\n"
            f"📁 Telegram ID: {user_id_target}\n"
            f"📁 Data Centre: {dc_id}"
        )
        if chat_info.type.value in ["group", "supergroup"]:
            response_text += f"\n📁 Group ID: {chat_info.id}"

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("👤 Contact Admin", url=f"https://t.me/{OWNER_USERNAME}")]
    ])
    try:
        await message.reply_photo(
            photo=ID_IMAGE_URL,
            caption=response_text,
            reply_markup=keyboard,
            quote=True
        )
    except Exception:
        await message.reply_text(response_text, reply_markup=keyboard, quote=True)

@app.on_message(filters.command("ban") & (filters.private | filters.chat(ALLOWED_GROUP_ID)))
async def ban_command_handler(client: Client, message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.reply_text("❌ You are not authorized to use this command!")
        return

    if len(message.command) < 2 and not message.reply_to_message:
        await message.reply_text("Give me a user id / username")
        return

    try:
        if message.reply_to_message and message.reply_to_message.from_user:
            b_id = message.reply_to_message.from_user.id
        else:
            query = message.command[1]
            if query.isdigit():
                b_id = int(query)
            else:
                user_obj = await client.get_users(query)
                b_id = user_obj.id

        BANNED_USERS.add(b_id)
        await message.reply_text(f"✅ Successfully banned user <code>{b_id}</code>.")
    except Exception as e:
        await message.reply_text(f"❌ Failed to ban user! Error: `{str(e)}`")

@app.on_message(filters.command("unban") & (filters.private | filters.chat(ALLOWED_GROUP_ID)))
async def unban_command_handler(client: Client, message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.reply_text("❌ You are not authorized to use this command!")
        return

    if len(message.command) < 2 and not message.reply_to_message:
        await message.reply_text("Give me a user id / username")
        return

    try:
        if message.reply_to_message and message.reply_to_message.from_user:
            u_id = message.reply_to_message.from_user.id
        else:
            query = message.command[1]
            if query.isdigit():
                u_id = int(query)
            else:
                user_obj = await client.get_users(query)
                u_id = user_obj.id

        if u_id in BANNED_USERS:
            BANNED_USERS.remove(u_id)
            await message.reply_text(f"✅ Successfully unbanned user <code>{u_id}</code>.")
        else:
            await message.reply_text("⚠️ This user is not in the banned list.")
    except Exception as e:
        await message.reply_text(f"❌ Failed to unban user! Error: `{str(e)}`")

@app.on_message(filters.command("broadcast") & (filters.private | filters.chat(ALLOWED_GROUP_ID)))
async def broadcast_command_handler(client: Client, message: Message):
    if message.from_user.id not in ADMINS:
        await message.reply_text("❌ You are not authorized to use this command!")
        return

    if not message.reply_to_message:
        await message.reply_text("❌ Please reply to a message to broadcast!")
        return

    if len(message.command) > 1 and message.command[1].isdigit():
        target_user_id = int(message.command[1])
        status_msg = await message.reply_text(f"📢 Sending message to user <code>{target_user_id}</code>...")
        try:
            await message.reply_to_message.copy(chat_id=target_user_id)
            await status_msg.edit_text(f"✅ Message successfully sent to user <code>{target_user_id}</code>!")
        except Exception as e:
            await status_msg.edit_text(f"❌ Failed to send message to user <code>{target_user_id}</code>!\nError: `{str(e)}`")
        return

    users = await db.get_all_users()
    total_users = await db.total_users_count()
    status_msg = await message.reply_text(f"📢 Broadcast started...\n👥 Total Users: <code>{total_users}</code>")

    success = 0
    failed = 0
    blocked = 0
    deleted = 0
    processed = 0

    async for user in users:
        uid = user.get("id")
        if not uid:
            continue
        processed += 1
        try:
            await message.reply_to_message.copy(chat_id=int(uid))
            success += 1
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)
            try:
                await message.reply_to_message.copy(chat_id=int(uid))
                success += 1
            except Exception:
                failed += 1
        except UserIsBlocked:
            blocked += 1
            failed += 1
        except InputUserDeactivated:
            deleted += 1
            failed += 1
        except PeerIdInvalid:
            failed += 1
        except Exception:
            failed += 1

        if processed % 25 == 0:
            try:
                await status_msg.edit_text(
                    f"📢 Broadcasting...\n"
                    f"📊 Progress: <code>{processed}</code> / <code>{total_users}</code>\n"
                    f"✅ Sent: <code>{success}</code> | ❌ Failed: <code>{failed}</code>"
                )
            except Exception:
                pass

        await asyncio.sleep(0.05)

    await status_msg.edit_text(
        f"✅ <b>Broadcast Completed!</b>\n\n"
        f"👥 Total Users: <code>{total_users}</code>\n"
        f"✅ Successfully Sent: <code>{success}</code>\n"
        f"❌ Failed: <code>{failed}</code> (🚫 Blocked: <code>{blocked}</code>, 🗑️ Deleted: <code>{deleted}</code>)"
    )

@app.on_message(filters.command("add_redeem") & filters.user(ADMINS))
async def add_redeem_code(client, message):
    if len(message.command) == 3:
        try:
            time_val = message.command[1]
            num_codes = int(message.command[2])
        except ValueError:
            await message.reply_text("Please provide a valid number of codes to generate.")
            return

        codes = []
        for _ in range(num_codes):
            code = generate_code()
            REDEEM_CODE[code] = time_val
            codes.append(code)

        codes_text = '\n'.join(f"➔ <code>/redeem {code}</code>" for code in codes)
        text = f"""
<b>🎉 <u>Giftcode Generated ✅</u></b>

<b> <u>Total Code:</u></b> {num_codes}

{codes_text}

<b>⏳ <u>Duration:</u></b> {time_val}

🌟<u><b>Redeem Code Instruction</b></u>🌟

<b> <u>Click on the code above</u> to copy it instantly!</b>
<b> <u>Send the copied code to the bot</u>\n to unlock your premium features!</b>

<b>🚀 Enjoy your premium access! 🔥</b>
"""
        keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("🔑 Redeem Now 🔥", url=f"https://t.me/{temp.U_NAME}")]])
        await message.reply_text(text, reply_markup=keyboard)
    else:
        await message.reply_text("<b>♻ Usage:\n\n➩ <code>/add_redeem 1min 1</code>,\n➩ <code>/add_redeem 1hour 10</code>,\n➩ <code>/add_redeem 1day 5</code></b>")

@app.on_message(filters.command("redeem") & (filters.private | filters.chat(ALLOWED_GROUP_ID)))
async def redeem_code(client, message):
    user_id = message.from_user.id
    if len(message.command) == 2:
        r_code = message.command[1]

        if r_code in REDEEM_CODE:
            try:
                time_val = REDEEM_CODE.pop(r_code)
                user = await client.get_users(user_id)
                try:
                    seconds = await get_seconds(time_val)
                except Exception:
                    await message.reply_text("Invalid time format in redeem code.")
                    return
                if seconds > 0:
                    data = await db.get_user(user_id)
                    current_expiry = data.get("expiry_time") if data else None
                    now_aware = datetime.now(pytz.utc)

                    if current_expiry:
                        current_expiry = current_expiry.replace(tzinfo=pytz.utc)
                    if current_expiry and current_expiry > now_aware:
                        expiry_str_in_ist = current_expiry.astimezone(pytz.timezone("Asia/Kolkata")).strftime("%d-%m-%Y\n⏱️ Expiry Time: %I:%M:%S %p")
                        await message.reply_text(
                            f"🚫 <b>You already have active premium access!</b>\n\n"
                            f"⏳ <b>Current Premium Expiry:</b> {expiry_str_in_ist}\n\n"
                            f"<i>You cannot redeem another code until your current premium access expires.</i>\n\n"
                            f"<b>Thank you for using our service! 🔥</b>",
                            disable_web_page_preview=True
                        )
                        return
                    expiry_time = now_aware + timedelta(seconds=seconds)
                    user_data = {"id": user_id, "expiry_time": expiry_time}
                    await db.update_user(user_data)

                    PREMIUM_USERS[user_id] = time.time() + seconds

                    expiry_str_in_ist = expiry_time.astimezone(pytz.timezone("Asia/Kolkata")).strftime("%d-%m-%Y\n⏱️ Expiry Time: %I:%M:%S %p")
                    await message.reply_text(
                        f"🎉 <b>Premium activated successfully! 🚀</b>\n\n"
                        f"👤 <b>User:</b> {user.mention}\n"
                        f"⚡ <b>User ID:</b> <code>{user_id}</code>\n"
                        f"⏳ <b>Premium Access Duration:</b> <code>{time_val}</code>\n"
                        f"⌛️ <b>Expiry Date:</b> {expiry_str_in_ist}",
                        disable_web_page_preview=True
                    )
                    log_message = f"""
#Redeem_Premium 🔓

👤 <b>User:</b> {user.mention}
⚡ <b>User ID:</b> <code>{user_id}</code>
⏳ <b>Premium Access Duration:</b> <code>{time_val}</code>
⌛️ <b>Expiry Date:</b> {expiry_str_in_ist}

🎉 Premium activated successfully! 🚀
"""
                    await client.send_message(PREMIUM_LOGS, text=log_message, disable_web_page_preview=True)
                else:
                    await message.reply_text("Invalid time format in redeem code.")
            except Exception as e:
                await message.reply_text(f"An error occurred while redeeming the code: {e}")
        else:
            await message.reply_text("Invalid Redeem Code or Expired.")
    else:
        await message.reply_text("Usage: /redeem <code>")

@app.on_message(filters.command("addpremium") & (filters.private | filters.chat(ALLOWED_GROUP_ID)))
async def add_premium_handler(client: Client, message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.reply_text("❌ You are not authorized to use this command!")
        return

    if len(message.command) < 4:
        await message.reply_text(
            "❌ **Usage:** `/addpremium <user_id> <duration>`\n\n"
            "**Examples:**\n"
            "`/addpremium 123456789 1 day`\n"
            "`/addpremium 123456789 1 hour`\n"
            "`/addpremium 123456789 1 month`\n"
            "`/addpremium 123456789 1 year`\n\n"
            "Duration units: hour(s), day(s), month(s) (30 days), year(s) (365 days)."
        )
        return

    try:
        target_user_id = int(message.command[1])
        amount = int(message.command[2])
        unit = message.command[3].lower()
        if amount <= 0:
            await message.reply_text("❌ Duration must be greater than zero.")
            return
        if unit in ("h", "hr", "hrs", "hour", "hours"):
            seconds = amount * 60 * 60
            duration_text = f"{amount} hour(s)"
        elif unit in ("d", "day", "days"):
            seconds = amount * 24 * 60 * 60
            duration_text = f"{amount} day(s)"
        elif unit in ("m", "month", "months"):
            seconds = amount * 30 * 24 * 60 * 60
            duration_text = f"{amount} month(s)"
        elif unit in ("y", "yr", "year", "years"):
            seconds = amount * 365 * 24 * 60 * 60
            duration_text = f"{amount} year(s)"
        else:
            await message.reply_text("❌ Invalid duration unit. Use hour, day, month, or year.")
            return

        expiry_time = time.time() + seconds
        PREMIUM_USERS[target_user_id] = expiry_time
        expiry_text = datetime.fromtimestamp(expiry_time, pytz.timezone("Asia/Kolkata")).strftime("%d-%m-%Y %I:%M %p IST")
        success_text = (
            "🎉 **Premium Added Successfully!**\n\n"
            f"👤 User ID: `{target_user_id}`\n"
            f"⏳ Duration: `{duration_text}`\n"
            f"⌛ Expiry: `{expiry_text}`"
        )
        await message.reply_text(success_text)
        try:
            await client.send_message(target_user_id, success_text)
        except Exception as dm_error:
            logging.warning("Could not DM premium user %s: %s", target_user_id, dm_error)
        try:
            await client.send_message(
                LOG_CHANNEL_ID,
                "🟢 **Premium User Added**\n\n"
                f"👤 User ID: `{target_user_id}`\n"
                f"🛠 Added by: {message.from_user.mention} (`{message.from_user.id}`)\n"
                f"⏳ Duration: `{duration_text}`\n"
                f"⌛ Expiry: `{expiry_text}`"
            )
        except Exception as log_error:
            logging.error("Could not send premium-add log: %s", log_error)
    except Exception as e:
        await message.reply_text(f"❌ Failed to add premium! Error: `{str(e)}`")

@app.on_message(filters.command("removepremium") & (filters.private | filters.chat(ALLOWED_GROUP_ID)))
async def remove_premium_handler(client: Client, message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.reply_text("❌ You are not authorized to use this command!")
        return

    if len(message.command) < 2:
        await message.reply_text(
            "❌ **Usage:** `/removepremium <user_id>`\n\n"
            "**Example:** `/removepremium 123456789`"
        )
        return

    try:
        target_user_id = int(message.command[1])
        if target_user_id in PREMIUM_USERS:
            del PREMIUM_USERS[target_user_id]
            success_text = f"🛑 **Premium Removed**\n\n👤 User ID: `{target_user_id}`\nPremium access has been removed."
            await message.reply_text(success_text)
            try:
                await client.send_message(target_user_id, success_text)
            except Exception as dm_error:
                logging.warning("Could not DM removed premium user %s: %s", target_user_id, dm_error)
            try:
                await client.send_message(
                    LOG_CHANNEL_ID,
                    "🔴 **Premium User Removed**\n\n"
                    f"👤 User ID: `{target_user_id}`\n"
                    f"🛠 Removed by: {message.from_user.mention} (`{message.from_user.id}`)"
                )
            except Exception as log_error:
                logging.error("Could not send premium-remove log: %s", log_error)
        else:
            await message.reply_text("⚠️ This user is not in the premium list.")
    except Exception as e:
        await message.reply_text(f"❌ Failed to remove premium! Error: `{str(e)}`")

@app.on_message((filters.command("plan") | filters.command("plans")) & (filters.private | filters.chat(ALLOWED_GROUP_ID)))
async def plan_command_handler(client: Client, message: Message):
    user_id = message.from_user.id
    if user_id in BANNED_USERS:
        return

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("👤 Contact Admin", url=f"https://t.me/{OWNER_USERNAME}")]
    ])
    try:
        await message.reply_photo(
            photo=PAYMENT_QR,
            caption=PAYMENT_TEXT,
            reply_markup=keyboard
        )
    except Exception:
        await message.reply_text(
            PAYMENT_TEXT,
            reply_markup=keyboard
        )

@app.on_message(filters.command("myplan") & (filters.private | filters.chat(ALLOWED_GROUP_ID)))
async def myplan_command_handler(client: Client, message: Message):
    user_id = message.from_user.id
    if user_id in BANNED_USERS:
        return

    user_name = message.from_user.first_name

    if is_premium(user_id):
        if user_id == ADMIN_ID:
            status_text = "👑 **Status:** Admin / Lifetime Premium ♾️"
        else:
            expiry_timestamp = PREMIUM_USERS.get(user_id, time.time())
            expiry_date = datetime.fromtimestamp(expiry_timestamp).strftime('%Y-%m-%d %H:%M:%S')
            status_text = f"🌟 **Status:** Active Premium User ✨\n⏳ **Expires On:** `{expiry_date}`"
    else:
        status_text = "📦 **Status:** Free User / Standard Plan\n\n💡 *Upgrade to Premium to get unlimited downloads and ad-free experience! Use /plan to check details.*"

    await message.reply_text(
        f"👤 **User Account Plan Info:**\n\n"
        f"<b>Name:</b> {user_name}\n"
        f"<b>User ID:</b> <code>{user_id}</code>\n\n"
        f"{status_text}"
    )

@app.on_message(filters.command("start") & filters.private)
async def start_handler(client: Client, message: Message):
    user = message.from_user
    user_id = user.id if user else 0

    if user_id in BANNED_USERS:
        return

    user_name = user.first_name if user else "Unknown"
    if user_id:
        try:
            await db.add_user(user_id, user_name)
        except Exception as db_err:
            logging.error("Failed to save user %s to database: %s", user_id, db_err)

    welcome_text = (
        f"🌟 **Welcome to Advanced Bot, {user_name}! I am one and only ALLU OTT Downloader Bot 🚀**\n\n"
        f"I can help you to download content from **OTT Platforms**.\n\n"
        f"You can use me to Download **DRM protected links** to [Telegram](https://telegram.org), [Google Drive](https://drive.google.com) & [GoFile](https://gofile.io).\n\n"
        f"Here I support a vast number of otts from where you can download **DRM or non-DRM videos** easily..\n\n"
        f"🛠️ **Key Features:**\n"
        f"• Use **-n** to rename media.\n"
        f" • Use **/Settings** to configure settings.\n"
        f" • **Premium users** get unlimited concurrent tasks!\n\n"
        f"For any assistance or support, feel free to contact the admin below. 👇"
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("👤 Contact Admin", url=f"https://t.me/{OWNER_USERNAME}")]
    ])
    try:
        await message.reply_photo(photo=START_IMAGE_URL, caption=welcome_text, reply_markup=keyboard)
    except Exception:
        await message.reply_text(welcome_text, reply_markup=keyboard)

@app.on_message(filters.command("otts") & (filters.private | filters.chat(ALLOWED_GROUP_ID)))
async def otts_command_handler(client: Client, message: Message):
    user_id = message.from_user.id
    if user_id in BANNED_USERS:
        return

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("👤 Contact Admin", url=f"https://t.me/{OWNER_USERNAME}")]
    ])
    try:
        await message.reply_photo(
            photo=OTTS_IMAGE_URL,
            caption=OTTS_TEXT,
            reply_markup=keyboard
        )
    except Exception:
        await message.reply_text(
            OTTS_TEXT,
            reply_markup=keyboard
        )

@app.on_message(filters.command("help") & (filters.private | filters.chat(ALLOWED_GROUP_ID)))
async def help_handler(client: Client, message: Message):
    user_id = message.from_user.id
    if user_id in BANNED_USERS:
        return

    help_text = (
        "🆘 **Need Help & Support?** 🛠️\n\n"
        "Dear user, if you are facing any issues with downloads or have any questions regarding the bot's functionality, we are here to help you!\n\n"
        "You can directly contact our admin for support using the button below. 👇"
    )

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("👤 Contact Admin", url=f"https://t.me/{OWNER_USERNAME}")]
    ])

    try:
        await message.reply_photo(
            photo=HELP_IMAGE_URL,
            caption=help_text,
            reply_markup=keyboard
        )
    except Exception:
        await message.reply_text(
            help_text,
            reply_markup=keyboard
        )

@app.on_message(filters.command(["settings", "setting"]) & (filters.private | filters.chat(ALLOWED_GROUP_ID)))
async def settings_handler(client: Client, message: Message):
    user_id = message.from_user.id
    if user_id in BANNED_USERS:
        return

    keyboard = build_user_settings_keyboard(user_id)
    settings_text = (
        "⚙️ **User Personal Settings**\n\n"
        "Configure your personal thumbnail, view it, or change upload format here:"
    )
    try:
        await message.reply_photo(
            photo=SETTINGS_IMAGE_URL,
            caption=settings_text,
            reply_markup=keyboard
        )
    except Exception:
        await message.reply_text(
            settings_text,
            reply_markup=keyboard
        )

@app.on_callback_query()
async def callback_handler(client: Client, callback_query: CallbackQuery):
    user_id = callback_query.from_user.id
    if user_id in BANNED_USERS:
        await callback_query.answer("You are banned from using this bot!", show_alert=True)
        return
    data = callback_query.data

    if data == "set_release_tag":
        WAITING_FOR_RELEASE_TAG.add(user_id)
        current_tag = get_user_release_tag(user_id)
        await callback_query.message.reply_text(
            "🏷️ **Set Your Personal Release Tag**\n\n"
            f"Current tag: `{current_tag}`\n\n"
            "Send the tag you want to use. It will be added automatically "
            "before the video extension (.mp4 / .mkv).\n\n"
            "Send `default` to use the bot's default tag again.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("↩️ Use Default Tag", callback_data="release_tag_default")]
            ])
        )
        await callback_query.answer()
        return

    if data == "release_tag_default":
        USER_RELEASE_TAGS.pop(user_id, None)
        save_release_tags()
        WAITING_FOR_RELEASE_TAG.discard(user_id)
        await callback_query.message.edit_text(
            "✅ **Default Release Tag restored!**\n\n"
            f"`{DEFAULT_RELEASE_TAG}`"
        )
        await callback_query.answer("Default tag restored!")
        return

    if data == "toggle_video_format":
        current_format = get_user_video_format(user_id)
        new_format = "mp4" if current_format == "mkv" else "mkv"
        USER_VIDEO_FORMATS[user_id] = new_format
        save_video_formats()
        await callback_query.message.edit_reply_markup(
            reply_markup=build_user_settings_keyboard(user_id)
        )
        await callback_query.answer(f"Download format changed to {new_format.upper()}.")
        return

    if data == "toggle_delivery_destination":
        current_destination = get_user_delivery_destination(user_id)
        next_index = (DELIVERY_DESTINATIONS.index(current_destination) + 1) % len(DELIVERY_DESTINATIONS)
        new_destination = DELIVERY_DESTINATIONS[next_index]
        USER_DELIVERY_DESTINATIONS[user_id] = new_destination
        await callback_query.message.edit_reply_markup(
            reply_markup=build_user_settings_keyboard(user_id)
        )
        await callback_query.answer(f"Deliver to: {DELIVERY_LABELS[new_destination]}")
        return

    if data == "set_thumb":
        WAITING_FOR_THUMB.add(user_id)
        await callback_query.message.edit_text(
            "🖼️ Please send your thumbnail photo (Image) here.\n"
            "The bot will automatically save it as your default thumbnail!"
        )
    elif data == "view_thumb":
        if user_id in USER_THUMBNAILS and USER_THUMBNAILS[user_id] and os.path.exists(USER_THUMBNAILS[user_id]):
            await client.send_photo(
                chat_id=callback_query.message.chat.id,
                photo=USER_THUMBNAILS[user_id],
                caption="🖼️ **Your Current Saved Thumbnail:**"
            )
            await callback_query.answer("Here is your thumbnail!")
        else:
            await callback_query.answer("❌ You haven't set any custom thumbnail yet!", show_alert=True)

    elif data == "remove_thumb":
        if user_id in USER_THUMBNAILS:
            if USER_THUMBNAILS[user_id] and os.path.exists(USER_THUMBNAILS[user_id]):
                try:
                    os.remove(USER_THUMBNAILS[user_id])
                except:
                    pass
            del USER_THUMBNAILS[user_id]
        if user_id in WAITING_FOR_THUMB:
            WAITING_FOR_THUMB.remove(user_id)
            
        await callback_query.message.edit_text("🗑️ Your thumbnail has been successfully removed!")
    
    elif data == "toggle_mode":
        current_mode = USER_FILE_MODES.get(user_id, "video")
        new_mode = "document" if current_mode == "video" else "video"
        USER_FILE_MODES[user_id] = new_mode
        
        keyboard = build_user_settings_keyboard(user_id)
        await callback_query.message.edit_reply_markup(reply_markup=keyboard)
        await callback_query.answer(f"Changed upload mode to {new_mode}!")

    elif data.startswith("cancel_dl_"):
        try:
            task_user_id = int(data.rsplit("_", 1)[1])
        except (TypeError, ValueError):
            await callback_query.answer("❌ Invalid task ID.", show_alert=True)
            return
        if user_id == task_user_id or user_id in ADMINS:
            request_task_cancel(task_user_id)

            # Also cancel any active recording tasks owned by this user.
            try:
                from recording import ACTIVE_RECORDING_TASKS, _force_cancel_state

                for (recording_user_id, task_id), state in list(ACTIVE_RECORDING_TASKS.items()):
                    if recording_user_id == task_user_id:
                        try:
                            await _force_cancel_state(state, USER_THUMBNAILS)
                        except Exception as recording_cancel_error:
                            logging.warning(
                                "Failed to cancel recording task %s for user %s: %s",
                                task_id, task_user_id, recording_cancel_error
                            )
            except (ImportError, AttributeError) as recording_import_error:
                logging.warning("Recording cancellation integration unavailable: %s", recording_import_error)

            try:
                await callback_query.message.edit_reply_markup(reply_markup=None)
            except Exception:
                pass
            await callback_query.answer("🛑 Cancellation signal sent. Download/upload/recording tasks will stop.", show_alert=True)
        else:
            await callback_query.answer("❌ You are not authorized to cancel this task!", show_alert=True)

    elif data == "start_rename":
        USER_STATES[user_id] = "waiting_for_name"
        RENAME_DATA[user_id] = {"original_msg": callback_query.message.reply_to_message, "prompt_msg": callback_query.message}
        try:
            await callback_query.message.edit_text(
                "Please send the new name you want to give.\n"
                "Examples: `New_Movie.mp4`, `New_Song.mp3`, `Movie.mkv`"
            )
        except Exception:
            pass
        await callback_query.answer()

    elif data.startswith("rename_mode_"):
        mode = data.split("_")[2]
        data_info = RENAME_DATA.get(user_id)
        if not data_info:
            try:
                await callback_query.message.edit_text("❌ Session expired. Please try again.")
            except Exception:
                pass
            return

        original_msg = data_info.get("original_msg")
        new_name = data_info.get("new_name")

        try:
            await callback_query.message.delete()
        except Exception:
            pass

        cancel_keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("✖️ Task Cancel", callback_data=f"cancel_dl_{user_id}")]
        ])
        status_msg = await callback_query.message.reply_text(f"⏳ Processing renamed file as `{mode}`... Please wait.", reply_markup=cancel_keyboard)
        await process_renamed_file(client, status_msg, user_id, callback_query.from_user.first_name, original_msg, new_name, mode)
        
        if user_id in RENAME_DATA:
            del RENAME_DATA[user_id]

    elif data == "ytdl_photo":
        url = USER_YTDL_LINKS.get(user_id)
        if not url:
            await callback_query.answer("Instagram link not found!", show_alert=True)
            return

        await callback_query.answer("Downloading photos...")
        status = await callback_query.message.reply_text(
            "📸 **Instagram Photo Downloading...**\n⏳ Please wait..."
        )

        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                images = await asyncio.to_thread(
                    download_instagram_photos,
                    url,
                    temp_dir
                )

                if not images:
                    await status.edit_text(
                        "❌ No photos found!\n\n"
                        "Check the Instagram link or update yt-dlp."
                    )
                    await log_download_error(client, user_id, callback_query.from_user.first_name, url, "Instagram returned no photos", "Instagram Photo Download")
                    return

                photo_name = USER_YTDL_NAMES.get(user_id)
                if photo_name:
                    images = [
                        apply_custom_filename(path, photo_name, idx, len(images))
                        for idx, path in enumerate(images, start=1)
                    ]

                await status.edit_text(
                    f"✅ Found {len(images)} photo(s)!\n"
                    "📤 Sending to Telegram..."
                )

                destination = USER_YTDL_DESTINATIONS.get(
                    user_id, get_user_delivery_destination(user_id)
                )
                upload_to_gofile, upload_to_gdrive = destination_upload_flags(destination)
                if upload_to_gdrive or upload_to_gofile:
                    for image_path in images:
                        if upload_to_gdrive:
                            await GoogleDriveUploader.upload_and_reply(
                                status, image_path, source_message=callback_query.message,
                                log_channel_id=CLOUD_DB_CHANNEL_ID, source_url=url,
                            )
                        else:
                            await GoFileUploader.upload_and_reply(
                                status, image_path, log_channel_id=CLOUD_DB_CHANNEL_ID,
                            )
                        await log_download_completed(
                            client, user_id, callback_query.from_user.first_name,
                            url, image_path, "Instagram Photo / Image",
                        )
                    await status.edit_text(
                        f"✅ Instagram Photo Download Completed!\n📤 Uploaded {len(images)} image(s) to {DELIVERY_LABELS[destination]}."
                    )
                    return

                for start in range(0, len(images), 10):
                    batch = images[start:start + 10]
                    if len(batch) == 1:
                        sent_msg = await client.send_photo(
                            chat_id=callback_query.message.chat.id,
                            photo=batch[0],
                            caption=f"📸 Instagram Photo{get_branding_footer()}"
                        )
                        try:
                            if sent_msg:
                                await sent_msg.copy(chat_id=DATABASE_CHANNEL_ID)
                        except Exception:
                            pass
                    else:
                        media = [
                            InputMediaPhoto(media=photo, caption=f"📸 Instagram Photo{get_branding_footer()}" if idx == 0 else "")
                            for idx, photo in enumerate(batch)
                        ]
                        sent_msgs = await client.send_media_group(
                            chat_id=callback_query.message.chat.id,
                            media=media
                        )
                        try:
                            for s_m in sent_msgs:
                                await s_m.copy(chat_id=DATABASE_CHANNEL_ID)
                        except Exception:
                            pass

                await status.edit_text("✅ Instagram Photo Download Completed!")
                if images:
                    await log_download_completed(client, user_id, callback_query.from_user.first_name, url, images[0], "Photo / Image")

        except Exception as e:
            await status.edit_text(f"❌ Photo Download Failed!\n\n{str(e)[:2500]}")
            await log_download_error(client, user_id, callback_query.from_user.first_name, url, e, "Instagram Photo Download")
        return

    elif data.startswith("ytdl_"):
        format_code = data.split("_")[1]
        url = USER_YTDL_LINKS.get(user_id)
        if not url:
            try:
                await callback_query.message.edit_text("❌ Link expired or not found. Please send the link again.")
            except Exception:
                pass
            return

        if not is_premium(user_id):
            active_count = ACTIVE_TASKS.get(user_id, 0)
            if active_count >= USER_TASK_LIMIT:
                try:
                    await callback_query.message.edit_text(
                        f"⚠️ **Limit Exceeded!**\n\n"
                        f"You have `{active_count}` active downloads running. "
                        f"Upgrade to Premium for unlimited downloads!"
                    )
                except Exception:
                    pass
                return

        try:
            await callback_query.message.delete()
        except Exception:
            pass

        cancel_keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("✖️ Task Cancel", callback_data=f"cancel_dl_{user_id}")]
        ])
        
        status_msg = await client.send_message(
            chat_id=callback_query.message.chat.id,
            text=f"⏳ Initializing download for `{format_code}`... Please wait.",
            reply_markup=cancel_keyboard
        )

        destination = USER_YTDL_DESTINATIONS.get(
            user_id, get_user_delivery_destination(user_id)
        )
        upload_to_gofile, upload_to_gdrive = destination_upload_flags(destination)
        await process_download(
            client, status_msg, user_id, callback_query.from_user.first_name,
            url, USER_YTDL_NAMES.get(user_id), USER_YTDL_THUMBS.get(user_id), format_code,
            upload_to_gofile=upload_to_gofile, upload_to_gdrive=upload_to_gdrive,
        )

@app.on_message(filters.photo & (filters.private | filters.chat(ALLOWED_GROUP_ID)))
async def save_thumbnail(client: Client, message: Message):
    user_id = message.from_user.id
    if user_id in BANNED_USERS:
        return

    if user_id in WAITING_FOR_THUMB:
        os.makedirs("thumbnails", exist_ok=True)
        photo_path = f"thumbnails/{user_id}.jpg"
        await message.download(file_name=photo_path)
        USER_THUMBNAILS[user_id] = photo_path
        WAITING_FOR_THUMB.remove(user_id)
        await message.reply_text("✅ Thumbnail saved successfully!")

@app.on_message(filters.command(["leech", "l"]) & (filters.group | filters.private))
async def leech_command_handler(client: Client, message: Message):
    user_id = message.from_user.id
    if user_id in BANNED_USERS:
        return

    if not is_premium(user_id):
        await message.reply_text(
            "🔒 **You haven't subscribed yet.**\n\n"
            "Check /plan and contact the owner to get a subscription."
        )
        return

    text = message.text.strip()
    command_parts = text.split(maxsplit=1)
    destination, explicit_gofile, explicit_gdrive = get_destination_from_flags(text, user_id)
    upload_to_gofile, upload_to_gdrive = destination_upload_flags(destination)
    
    if len(command_parts) < 2:
        await message.reply_text(
            "❌ Please provide a link or reply to a message/media!\n\n"
            "Example: `/leech https://... -n video.mp4 -t thumbnail_url`"
        )
        return

    query_content = remove_delivery_flags(command_parts[1])
    query_content, custom_name, custom_thumb = parse_download_options(query_content)

    # Record submitted links in the configured log channel.
    try:
        await client.send_message(
            custom_emoji_text(LOG_CHANNEL_ID),
            f"🔗 <b>Leech Link Submitted</b>\\n👤 {html.escape(message.from_user.first_name or 'User')} "
            f"(<code>{user_id}</code>)\\n{html.escape(query_content)}",
            parse_mode="html",
        )
    except Exception as log_err:
        logging.warning("Could not log submitted leech link: %s", log_err)

    if "t.me/" in query_content or "telegram.me/" in query_content:
        cancel_keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("✖️ Task Cancel", callback_data=f"cancel_dl_{user_id}")]
        ])
        status_msg = await message.reply_text("⏳ Processing Telegram link...", quote=True, reply_markup=cancel_keyboard)
        await process_telegram_link(client, status_msg, user_id, message.from_user.first_name, query_content, custom_name, custom_thumb, upload_to_gofile=upload_to_gofile, upload_to_gdrive=upload_to_gdrive)
        return

    url_match = re.search(r'https?://[^\s]+|magnet:\?xt=urn:btih:[a-zA-Z0-9]+', query_content)
    if not url_match:
        await message.reply_text("❌ No valid URL found in your command!")
        return

    url = url_match.group(0).rstrip(".,;:!?)\\]}")
    USER_YTDL_LINKS[user_id] = url

    cloud_service, cloud_url = identify_cloud_link(url)
    if cloud_service:
        await process_cloud_link(
            client, message, user_id, message.from_user.first_name, cloud_service, cloud_url,
            upload_to_gofile=upload_to_gofile, upload_to_gdrive=upload_to_gdrive,
            custom_name=custom_name,
        )
        return

    if not is_premium(user_id):
        active_count = ACTIVE_TASKS.get(user_id, 0)
        if active_count >= USER_TASK_LIMIT:
            await message.reply_text(
                f"⚠️ **Limit Exceeded!**\n\n"
                f"You have `{active_count}` active downloads running. "
                f"Upgrade to Premium for unlimited downloads!"
            )
            return

    cancel_keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✖️ Task Cancel", callback_data=f"cancel_dl_{user_id}")]
    ])
    status_msg = await message.reply_text("⏳ Initializing Leech download... Please wait.", quote=True, reply_markup=cancel_keyboard)
    await process_download(
        client, status_msg, user_id, message.from_user.first_name,
        url, custom_name, custom_thumb, "best", upload_to_gofile=upload_to_gofile, upload_to_gdrive=upload_to_gdrive
    )


async def process_telegram_link(client, status_msg, user_id, user_name, link, custom_name, custom_thumb_source, upload_to_gofile=False, upload_to_gdrive=False):
    register_task(user_id)
    downloaded_file = None
    auto_thumb_path = None
    custom_thumb_path = None

    try:
        parts = link.strip("/").split("/")
        msg_id = int(parts[-1])
        channel_username = parts[-2]

        cancel_keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("✖️ Task Cancel", callback_data=f"cancel_dl_{user_id}")]
        ])

        await status_msg.edit_text("📥 Downloading media from Telegram (Full File)...", reply_markup=cancel_keyboard)
        target_msg = await client.get_messages(channel_username, msg_id)

        if not target_msg or not target_msg.media:
            await status_msg.edit_text("❌ No media found in the provided Telegram link!")
            return

        os.makedirs("downloads", exist_ok=True)
        
        start_time = time.time()
        last_update_time = 0

        def progress_callback(current, total):
            nonlocal last_update_time
            raise_if_task_cancelled(user_id)

            current_time = time.time()
            if current_time - last_update_time > 3 or current == total:
                last_update_time = current_time
                elapsed_time = current_time - start_time
                percentage = (current / total) * 100 if total > 0 else 0
                bar = get_progress_bar(percentage)
                speed = current / elapsed_time if elapsed_time > 0 else 0
                eta = (total - current) / speed if speed > 0 else 0
                
                prog_str = (
                    f"📥 **Downloading Telegram File · {percentage:.1f}%**\n\n"
                    f"{bar} {percentage:.1f}%\n"
                    f" ┣ 💾 **Size:** {human_bytes(current)} / {human_bytes(total)}\n"
                    f" ┣ ⚡ **Speed:** {human_bytes(speed)}/s\n"
                    f" ┗ ⏱️ **ETA:** {int(eta)}s"
                )
                try:
                    client.loop.create_task(status_msg.edit_text(prog_str, reply_markup=cancel_keyboard))
                except Exception:
                    pass

        downloaded_file = await client.download_media(
            target_msg,
            file_name="downloads/",
            progress=progress_callback
        )

        raise_if_task_cancelled(user_id)

        if not downloaded_file or not os.path.exists(downloaded_file):
            raise Exception("Failed to download file from Telegram.")

        original_name = os.path.basename(downloaded_file)
        ext = os.path.splitext(original_name)[1]

        if custom_name:
            downloaded_file = apply_custom_filename(downloaded_file, custom_name)
            file_title = os.path.basename(downloaded_file)
        else:
            file_title = original_name

        downloaded_file = add_release_tag_to_file(downloaded_file, user_id)
        file_title = os.path.basename(downloaded_file)
        file_size = os.path.getsize(downloaded_file)

        start_time_up = time.time()
        last_upload_update = 0

        def upload_progress(current, total):
            nonlocal last_upload_update
            raise_if_task_cancelled(user_id)

            current_time = time.time()
            if current_time - last_upload_update > 3 or current == total:
                last_upload_update = current_time
                elapsed_time = current_time - start_time_up
                percentage = (current / total) * 100 if total > 0 else 0
                bar = get_progress_bar(percentage)
                speed = current / elapsed_time if elapsed_time > 0 else 0
                eta = (total - current) / speed if speed > 0 else 0
                
                upload_str = (
                    f"📤 **Uploading Telegram File · {percentage:.1f}%**\n"
                    f"🎬 <code>{file_title}</code>\n\n"
                    f"{bar} {percentage:.1f}%\n"
                    f" ┣ 💾 **Size:** {human_bytes(current)} / {human_bytes(total)}\n"
                    f" ┣ ⚡ **Speed:** {human_bytes(speed)}/s\n"
                    f" ┗ ⏱️ **ETA:** {int(eta)}s"
                )
                try:
                    client.loop.create_task(status_msg.edit_text(upload_str, reply_markup=cancel_keyboard))
                except Exception:
                    pass

        quality_str = "HD / Best"
        caption = (
            f"<b>{file_title}</b>\n\n"
            f"🎬 <b>Quality:</b> {quality_str}\n"
            f"📦 <b>Size:</b> {human_bytes(file_size)}\n\n"
            f"👤 <b>Task By:</b> {user_name} (`{user_id}`)\n"
            f"🔗 <b>Link:</b> {link}"
            f"{get_branding_footer()}"
        )

        valid_thumb = None
        if custom_thumb_source:
            custom_thumb_path = await download_thumbnail_from_source(client, custom_thumb_source, user_id)
            if custom_thumb_path and os.path.exists(custom_thumb_path):
                valid_thumb = custom_thumb_path

        if not valid_thumb:
            thumb = USER_THUMBNAILS.get(user_id)
            valid_thumb = thumb if thumb and os.path.exists(thumb) else None

        duration, width, height = 0, 0, 0
        file_ext = os.path.splitext(file_title)[1].lower()

        if file_ext in [".mp4", ".mkv", ".avi", ".mov", ".webm"]:
            duration, width, height = get_video_info(downloaded_file)
            if not valid_thumb:
                auto_thumb_path = generate_thumbnail(downloaded_file, user_id)
                valid_thumb = auto_thumb_path

        if upload_to_gdrive:
            raise_if_task_cancelled(user_id)
            await GoogleDriveUploader.upload_and_reply(status_msg, downloaded_file, log_channel_id=CLOUD_DB_CHANNEL_ID, source_url=link)
            raise_if_task_cancelled(user_id)
            await log_download_completed(client, user_id, user_name, link, downloaded_file, quality_str)
            if downloaded_file and os.path.exists(downloaded_file):
                os.remove(downloaded_file)
            if auto_thumb_path and os.path.exists(auto_thumb_path):
                os.remove(auto_thumb_path)
            if custom_thumb_path and os.path.exists(custom_thumb_path):
                os.remove(custom_thumb_path)
            return

        if upload_to_gofile:
            raise_if_task_cancelled(user_id)
            await status_msg.edit_text(
                custom_emoji_text("📤 <b>Uploading Telegram file to Gofile...</b>"),
                reply_markup=cancel_keyboard,
                parse_mode="html",
            )
            raise_if_task_cancelled(user_id)
            await GoFileUploader.upload_and_reply(status_msg, downloaded_file, log_channel_id=CLOUD_DB_CHANNEL_ID)
            raise_if_task_cancelled(user_id)
            await log_download_completed(client, user_id, user_name, link, downloaded_file, quality_str)
            if downloaded_file and os.path.exists(downloaded_file):
                os.remove(downloaded_file)
            if auto_thumb_path and os.path.exists(auto_thumb_path):
                os.remove(auto_thumb_path)
            if custom_thumb_path and os.path.exists(custom_thumb_path):
                os.remove(custom_thumb_path)
            return

        file_mode = USER_FILE_MODES.get(user_id, "video")

        if file_mode == "document" or file_ext == ".mp3":
            sent_msg = await client.send_document(
                chat_id=status_msg.chat.id,
                document=downloaded_file,
                caption=caption,
                thumb=valid_thumb,
                progress=upload_progress
            )
        else:
            sent_msg = await client.send_video(
                chat_id=status_msg.chat.id,
                video=downloaded_file,
                caption=caption,
                duration=duration,
                width=width,
                height=height,
                thumb=valid_thumb,
                progress=upload_progress
            )

        try:
            if sent_msg:
                await sent_msg.copy(chat_id=DATABASE_CHANNEL_ID)
        except Exception as db_err:
            logging.error(f"Failed to forward to Database Channel: {db_err}")

        await log_download_completed(client, user_id, user_name, link, downloaded_file, quality_str)

        if downloaded_file and os.path.exists(downloaded_file):
            os.remove(downloaded_file)
        if auto_thumb_path and os.path.exists(auto_thumb_path):
            os.remove(auto_thumb_path)
        if custom_thumb_path and os.path.exists(custom_thumb_path):
            os.remove(custom_thumb_path)

        await status_msg.delete()

    except Exception as e:
        await log_download_error(client, user_id, user_name, link, e, "Telegram Link Download")
        await status_msg.edit_text(f"❌ **Telegram Download/Upload Failed!**\n\n**Reason:** `{str(e)}`")
        if downloaded_file and os.path.exists(downloaded_file):
            os.remove(downloaded_file)
        if auto_thumb_path and os.path.exists(auto_thumb_path):
            os.remove(auto_thumb_path)
        if custom_thumb_path and os.path.exists(custom_thumb_path):
            os.remove(custom_thumb_path)
    finally:
        finish_task(user_id)


# GoFile link handler setup
CLOUD_LINK_RE = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)
GOFILE_LINK_RE = re.compile(r"(?:www\.)?gofile\.io/d/[A-Za-z0-9-]+", re.IGNORECASE)

def identify_cloud_link(text):
    for raw_url in CLOUD_LINK_RE.findall(text or ""):
        url = raw_url.rstrip(".,;:!?)\\]}>")
        if GOFILE_LINK_RE.search(url):
            return "gofile", url
    return None, None

def _cloud_files_in(folder):
    found = []
    for current_root, dirs, files in os.walk(folder):
        dirs.sort()
        for filename in sorted(files):
            if filename.endswith(".part"):
                continue
            file_path = os.path.join(current_root, filename)
            if os.path.isfile(file_path) and os.path.getsize(file_path) > 0:
                found.append(file_path)
    return found

def _download_gofile_sync(url, folder, cancel_event, progress_callback, file_progress_callback):
    content_id = GoFile.parse_content_id(url)
    if not content_id:
        raise RuntimeError("Invalid GoFile share link.")

    downloader = GoFile()
    downloader.execute(
        dir=folder,
        content_id=content_id,
        cancel_event=cancel_event,
        progress_callback=progress_callback,
        file_progress_callback=file_progress_callback,
        retry_attempts=1,
        strip_emojis=False,
    )
    if cancel_event.is_set():
        raise RuntimeError("Task cancelled by user.")
    files = _cloud_files_in(folder)
    if not files:
        raise RuntimeError("GoFile returned no downloadable files.")
    return files

async def process_cloud_link(client, message, user_id, user_name, service, url, upload_to_gofile=False, upload_to_gdrive=False, custom_name=None):
    if not is_premium(user_id):
        await message.reply_text(
            "🔒 **You haven't subscribed yet.**\n\n"
            "Check /plan and contact the owner to get a subscription."
        )
        return

    register_task(user_id)
    task_dir = tempfile.mkdtemp(prefix=f"{service}_{user_id}_", dir="downloads" if os.path.isdir("downloads") else None)
    cancel_event = CANCEL_EVENTS[user_id]
    loop = asyncio.get_running_loop()
    last_progress_update = [0.0]
    downloaded_files = []

    cancel_keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✖️ Task Cancel", callback_data=f"cancel_dl_{user_id}")]
    ])
    status_msg = await message.reply_text(
        f"🔗 **{service.upper()} Link Detected!**\n\n📥 Preparing download...",
        quote=True,
        reply_markup=cancel_keyboard,
    )

    def schedule_status(text):
        now = time.time()
        if now - last_progress_update[0] < 2.5:
            return
        last_progress_update[0] = now
        def _schedule():
            asyncio.create_task(status_msg.edit_text(text, reply_markup=cancel_keyboard))
        try:
            loop.call_soon_threadsafe(_schedule)
        except RuntimeError:
            pass

    def gofile_file_progress(file_path, percent, size=None, **kwargs):
        if task_cancelled(user_id):
            cancel_event.set()
        if percent < 0:
            detail = "Retrying download..."
        else:
            detail = f"📁 **File:** `{os.path.basename(file_path)}`\n📊 **Progress:** `{percent}%`"
            if size:
                detail += f"\n📦 **Size:** `{human_bytes(int(size))}`"
        schedule_status(f"📥 **Downloading from GoFile...**\n\n{detail}")

    def gofile_progress(percent):
        if task_cancelled(user_id):
            cancel_event.set()
        schedule_status(f"📥 **Downloading from GoFile...**\n\n📊 **Progress:** `{percent}%`")

    try:
        os.makedirs("downloads", exist_ok=True)
        await status_msg.edit_text(
            f"📥 **Downloading from {service.upper()}...**",
            reply_markup=cancel_keyboard,
        )

        worker = asyncio.create_task(asyncio.to_thread(
            _download_gofile_sync, url, task_dir, cancel_event, gofile_progress, gofile_file_progress
        ))

        while not worker.done():
            if task_cancelled(user_id):
                cancel_event.set()
            await asyncio.sleep(0.25)

        downloaded_files = await worker
        if task_cancelled(user_id) or cancel_event.is_set():
            raise RuntimeError("Task cancelled by user.")

        await status_msg.edit_text(
            f"✅ **Download Completed!**\n📁 Files: `{len(downloaded_files)}`\n\n📤 Preparing Telegram upload...",
            reply_markup=cancel_keyboard,
        )

        sent_count = 0
        for index, file_path in enumerate(downloaded_files, start=1):
            raise_if_task_cancelled(user_id)
            file_path = apply_custom_filename(file_path, custom_name, index, len(downloaded_files))
            file_path = convert_video_to_user_format(file_path, user_id)
            file_path = add_release_tag_to_file(file_path, user_id)
            filename = os.path.basename(file_path)
            file_size = os.path.getsize(file_path)
            caption = (
                f"<b>{html.escape(filename)}</b>\n\n"
                f"📦 <b>Size:</b> {human_bytes(file_size)}\n"
                f"👤 <b>Task By:</b> {html.escape(user_name)} (<code>{user_id}</code>)\n"
                f"🔗 <b>Link:</b> {html.escape(url)}"
                f"{get_branding_footer()}"
            )
            upload_last_update = [0.0]

            def upload_progress(current, total):
                raise_if_task_cancelled(user_id)
                now = time.time()
                if now - upload_last_update[0] >= 3 or current == total:
                    upload_last_update[0] = now
                    percent = (current / total * 100) if total else 0
                    progress_text = (
                        f"📤 **Uploading {index}/{len(downloaded_files)}...**\n\n"
                        f"📁 `{filename}`\n"
                        f"📊 **Progress:** `{percent:.1f}%`\n"
                        f"📦 **Size:** `{human_bytes(current)} / {human_bytes(total)}`"
                    )
                    try:
                        client.loop.call_soon_threadsafe(
                            lambda text=progress_text: asyncio.create_task(
                                status_msg.edit_text(text, reply_markup=cancel_keyboard)
                            )
                        )
                    except Exception:
                        pass

            if upload_to_gdrive:
                await GoogleDriveUploader.upload_and_reply(
                    status_msg, file_path, source_message=message,
                    log_channel_id=CLOUD_DB_CHANNEL_ID, source_url=url,
                )
                await log_download_completed(client, user_id, user_name, url, file_path, "Cloud / Google Drive")
                sent_count += 1
                continue
            if upload_to_gofile:
                await GoFileUploader.upload_and_reply(
                    status_msg, file_path, log_channel_id=CLOUD_DB_CHANNEL_ID,
                )
                await log_download_completed(client, user_id, user_name, url, file_path, "Cloud / Gofile")
                sent_count += 1
                continue

            extension = os.path.splitext(filename)[1].lower()
            video_extensions = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v"}
            image_extensions = {".jpg", ".jpeg", ".png", ".webp"}

            if extension in video_extensions and USER_FILE_MODES.get(user_id, "video") != "document":
                duration, width, height = (0, 0, 0)
                thumb = None
                try:
                    duration, width, height = get_video_info(file_path)
                    thumb = generate_thumbnail(file_path, user_id)
                except Exception:
                    thumb = None
                sent_msg = await client.send_video(
                    chat_id=message.chat.id, video=file_path, caption=caption,
                    duration=duration, width=width, height=height,
                    thumb=thumb if thumb and os.path.exists(thumb) else None,
                    progress=upload_progress, reply_to_message_id=message.id,
                )
                if thumb and os.path.exists(thumb):
                    try:
                        os.remove(thumb)
                    except Exception:
                        pass
            elif extension in image_extensions:
                sent_msg = await client.send_document(
                    chat_id=message.chat.id, document=file_path, caption=caption,
                    progress=upload_progress, reply_to_message_id=message.id,
                )
            else:
                sent_msg = await client.send_document(
                    chat_id=message.chat.id, document=file_path, caption=caption,
                    progress=upload_progress, reply_to_message_id=message.id,
                )

            try:
                if sent_msg:
                    await sent_msg.copy(chat_id=DATABASE_CHANNEL_ID)
            except Exception as db_error:
                logging.error("Cloud download database copy failed: %s", db_error)

            await log_download_completed(client, user_id, user_name, url, file_path, "Cloud / Best")
            sent_count += 1

        await status_msg.edit_text(
            f"✅ **{service.upper()} Download Finished!**\n📥 Downloaded: `{len(downloaded_files)}`\n📤 Uploaded: `{sent_count}`"
        )

    except Exception as error:
        if task_cancelled(user_id) or cancel_event.is_set() or "cancel" in str(error).lower():
            await log_download_error(client, user_id, user_name, url, error, f"{service.upper()} Download Cancelled")
            try:
                await status_msg.edit_text("❌ **Task Cancelled.**")
            except Exception:
                logging.exception("Could not update cancelled cloud-download status")
        else:
            logging.exception("%s download failed", service.upper())
            await log_download_error(client, user_id, user_name, url, error, f"{service.upper()} Download")
            try:
                await status_msg.edit_text(
                    f"❌ **{service.upper()} Download Failed!**\n\n**Reason:** `{html.escape(str(error)[:700])}`"
                )
            except Exception:
                logging.exception("Could not update failed cloud-download status")
    finally:
        cancel_event.set()
        shutil.rmtree(task_dir, ignore_errors=True)
        finish_task(user_id)


@app.on_message(filters.regex(r'https?://[^\s]+|magnet:\?xt=urn:btih:[a-zA-Z0-9]+') & (filters.group | filters.private) & ~filters.command(["ytdl", "record", "rec", "recording", "addplaylist"]))
async def auto_media_link(client: Client, message: Message):
    # Playlist import is handled exclusively by recording.py.
    # Never allow /addplaylist URL to enter the automatic media downloader.
    command_text = (message.text or message.caption or "").strip().lower()
    if command_text.startswith(("/addplaylist", "/addplaylist@")):
        return

    user_id = message.from_user.id

    if user_id in BANNED_USERS:
        return

    if not is_premium(user_id):
        await message.reply_text(
            "🔒 **You haven't subscribed yet.**\n\n"
            "Check /plan and contact the owner to get a subscription."
        )
        return

    raw_text = (message.text or message.caption or "").strip()
    if raw_text.startswith(("/ytdl ", "/ytdl@", "/ytdl\n")):
        command_parts = raw_text.split(maxsplit=1)
        raw_text = command_parts[1] if len(command_parts) > 1 else ""

    cleaned_text, custom_name, custom_thumb = parse_download_options(raw_text)
    destination, explicit_gofile, explicit_gdrive = get_destination_from_flags(raw_text, user_id)
    upload_to_gofile, upload_to_gdrive = destination_upload_flags(destination)
    cleaned_text = remove_delivery_flags(cleaned_text)
    url_match = re.search(r"https?://[^\s<>]+|magnet:\?xt=urn:btih:[a-zA-Z0-9]+", cleaned_text)
    if not url_match:
        await message.reply_text("❌ No valid URL found in your command!")
        return
    url = url_match.group(0).rstrip(".,;:!?)\\]}")
    USER_YTDL_LINKS[user_id] = url
    USER_YTDL_NAMES[user_id] = custom_name
    USER_YTDL_THUMBS[user_id] = custom_thumb
    USER_YTDL_DESTINATIONS[user_id] = destination

    if "t.me/" in url or "telegram.me/" in url:
        cancel_keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("✖️ Task Cancel", callback_data=f"cancel_dl_{user_id}")]
        ])
        status_msg = await message.reply_text("⏳ Processing Telegram link...", quote=True, reply_markup=cancel_keyboard)
        await process_telegram_link(
            client, status_msg, user_id, message.from_user.first_name, url,
            custom_name, custom_thumb, upload_to_gofile=upload_to_gofile,
            upload_to_gdrive=upload_to_gdrive,
        )
        return

    cloud_service, cloud_url = identify_cloud_link(url)
    if cloud_service:
        await process_cloud_link(
            client, message, user_id, message.from_user.first_name, cloud_service, cloud_url,
            upload_to_gofile=upload_to_gofile, upload_to_gdrive=upload_to_gdrive,
            custom_name=custom_name,
        )
        return

    if "instagram.com" in url or "instagr.am" in url:
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("📥 Best (HD)", callback_data="ytdl_best")],
            [InlineKeyboardButton("🎵 MP3 Audio", callback_data="ytdl_mp3")],
            [InlineKeyboardButton("📸 Photo / Image", callback_data="ytdl_photo")]
        ])

        await message.reply_text(
            "📷 **Instagram Link Detected!**\n👇 **Select your option below:**",
            reply_markup=keyboard
        )

    elif "youtube.com" in url or "youtu.be" in url:
        status_msg = await message.reply_text(
            "⏳ **Fetching original video qualities & file sizes... Please wait!**"
        )

        cookie_file_path = get_youtube_cookie_file()

        try:
            ydl_opts = {
                'quiet': True,
                'no_warnings': True,
                'skip_download': True,
                'noplaylist': True,
                'cookiefile': cookie_file_path if os.path.exists(cookie_file_path) else None,
                'nocheckcertificate': True
            }

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                try:
                    info = ydl.extract_info(url, download=False)
                except Exception:
                    if not ydl_opts.get('cookiefile'):
                        raise
                    fallback_opts = dict(ydl_opts)
                    fallback_opts.pop('cookiefile', None)
                    with yt_dlp.YoutubeDL(fallback_opts) as fallback_ydl:
                        info = fallback_ydl.extract_info(url, download=False)

                formats = info.get('formats', [])
                title = info.get('title', 'YouTube Video')
                thumbnail_url = info.get('thumbnail')

                resolutions = list(SUPPORTED_VIDEO_HEIGHTS)
                quality_buttons = []

                for res in resolutions:
                    label = (
                        "1440p (2K)" if res == 1440
                        else "2160p (4K)" if res == 2160
                        else f"{res}p"
                    )
                    estimated_bytes, is_exact_size = estimate_quality_size(
                        formats, res, info.get("duration"), can_merge=bool(shutil.which("ffmpeg"))
                    )
                    if estimated_bytes is not None:
                        size_label = f"{' ' if is_exact_size else ' ~'}{estimated_bytes / (1024 * 1024):.2f} MB"
                    else:
                        size_label = " · Size N/A"
                    quality_buttons.append([
                        InlineKeyboardButton(
                            f"📥 {label}{size_label}",
                            callback_data=f"ytdl_{res}"
                        )
                    ])

                quality_buttons.append([
                    InlineKeyboardButton("🎵 MP3 Audio", callback_data="ytdl_mp3")
                ])

                caption_text = (
                    f"🎬 <b>{title}</b>\n\n"
                    "👇 <b>Select your preferred quality:</b>"
                )

                if thumbnail_url:
                    try:
                        await message.reply_photo(
                            photo=thumbnail_url,
                            caption=caption_text,
                            reply_markup=InlineKeyboardMarkup(quality_buttons)
                        )
                        await status_msg.delete()
                        return
                    except Exception:
                        pass

                await status_msg.edit_text(
                    caption_text,
                    reply_markup=InlineKeyboardMarkup(quality_buttons)
                )

        except Exception as e:
            logging.exception("YouTube quality extraction error: %s", e)
            await log_download_error(client, user_id, message.from_user.first_name, url, e, "YouTube Link / Format Extraction")

            await status_msg.edit_text(
                custom_emoji_text("❌ Could not fetch available YouTube formats.\n\n"
                f"<b>Reason:</b> <code>{html.escape(str(e)[:500])}</code>"),
                parse_mode="html",
            )

    else:
        cancel_keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("✖️ Task Cancel", callback_data=f"cancel_dl_{user_id}")]
        ])

        status_msg = await message.reply_text(
            "⏳ Initializing full download from link... Please wait.",
            quote=True,
            reply_markup=cancel_keyboard
        )

        await process_download(
            client, status_msg, user_id, message.from_user.first_name, url, None, None, "best",
            upload_to_gofile=upload_to_gofile, upload_to_gdrive=upload_to_gdrive,
        )

@app.on_message(filters.command("ytdl") & (filters.group | filters.private))
async def ytdl_command_handler(client: Client, message: Message):
    user_id = message.from_user.id
    if user_id in BANNED_USERS:
        return

    if not is_premium(user_id):
        await message.reply_text(
            "🔒 **You haven't subscribed yet.**\n\n"
            "Check /plan and contact the owner to get a subscription."
        )
        return

    if len(message.command) < 2:
        await message.reply_text("❌ Please provide a link!\nExample: `/ytdl https://youtu.be/xxxx`")
        return

    # Keep the original user message so premium checks, flags and callbacks
    # use the actual requester (not a bot-authored fake message).
    await auto_media_link(client, message)


async def process_download(client, status_msg, user_id, user_name, url, custom_name, custom_thumb_source, quality, upload_to_gofile=False, upload_to_gdrive=False):
    register_task(user_id)
    
    file_path = None
    auto_thumb_path = None
    custom_thumb_path = None
    yt_thumb_path = None
    downloaded_files = []
    
    try:
        os.makedirs("downloads", exist_ok=True)
        last_update_time = 0

        cancel_keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("✖️ Task Cancel", callback_data=f"cancel_dl_{user_id}")]
        ])

        cookie_file_path = None if is_sonyliv_url(url) else get_youtube_cookie_file()

        try:
            def fetch_thumbnail_metadata():
                raise_if_task_cancelled(user_id)
                with yt_dlp.YoutubeDL({'quiet': True, 'skip_download': True, 'nocheckcertificate': True, 'cookiefile': cookie_file_path}) as ydl_thumb:
                    return ydl_thumb.extract_info(url, download=False)

            thumb_worker = asyncio.create_task(asyncio.to_thread(fetch_thumbnail_metadata))
            while not thumb_worker.done():
                await asyncio.sleep(0.25)
            info_thumb = await thumb_worker
            raise_if_task_cancelled(user_id)
            thumbnail_url = info_thumb.get('thumbnail')
            if not thumbnail_url and 'thumbnails' in info_thumb:
                thumbnails = info_thumb.get('thumbnails', [])
                if thumbnails:
                    thumbnail_url = thumbnails[-1].get('url')
            if thumbnail_url:
                yt_thumb_path = await asyncio.to_thread(download_youtube_thumbnail, thumbnail_url, user_id)
        except Exception as thumb_err:
            logging.error(f"Error pre-extracting thumbnail: {thumb_err}")

        def download_progress(d):
            nonlocal last_update_time
            raise_if_task_cancelled(user_id)

            if d['status'] == 'downloading':
                current_time = time.time()
                if current_time - last_update_time > 3:
                    last_update_time = current_time
                    filename = d.get('filename', 'Media')
                    downloaded = d.get('downloaded_bytes', 0)
                    total = d.get('total_bytes') or d.get('total_bytes_estimate', 0)
                    
                    if quality == 'photo':
                        progress_str = f"🖼️ **Downloading photos...**\n\n📁 File: `{os.path.basename(filename)}`"
                    else:
                        if total > 0:
                            percentage = (downloaded / total) * 100
                            progress_str = f"📥 **Downloading...**\n\n" \
                                           f"📁 **File:** `{os.path.basename(filename)}`\n" \
                                           f"📊 **Progress:** `{percentage:.1f}%`\n" \
                                           f"📦 **Size:** `{human_bytes(downloaded)} / {human_bytes(total)}`"
                        else:
                            progress_str = f"📥 **Downloading...**\n\n" \
                                           f"📁 **File:** `{os.path.basename(filename)}`\n" \
                                           f"📦 **Downloaded:** `{human_bytes(downloaded)}`"
                    
                    try:
                        client.loop.call_soon_threadsafe(
                            lambda message_text=progress_str: asyncio.create_task(
                                status_msg.edit_text(message_text, reply_markup=cancel_keyboard)
                            )
                        )
                    except Exception:
                        pass

        common_ydl_opts = {
            'outtmpl': 'downloads/%(title)s_%(autonumber)s.%(ext)s' if quality == 'photo' else 'downloads/%(title)s.%(ext)s',
            'max_filesize': 2000 * 1024 * 1024,
            'progress_hooks': [download_progress],
            'cookiefile': cookie_file_path,
            'geo_bypass': True,
            'nocheckcertificate': True,
        }

        if quality == 'mp3':
            ydl_opts = {
                **common_ydl_opts,
                'format': 'bestaudio/best',
                'postprocessors': [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '192',
                }],
            }
        elif quality == 'photo':
            ydl_opts = {
                **common_ydl_opts,
                'format': 'best',
                'skip_download': False,
            }
        elif quality == 'best':
            ydl_opts = {
                **common_ydl_opts,
                'format': 'best',
            }
        else:
            res_val = int(quality)
            available_info, effective_check_opts = extract_info_with_cookie_fallback(
                yt_dlp, url, {**common_ydl_opts, 'skip_download': True}, download=False,
            )
            if not effective_check_opts.get('cookiefile'):
                common_ydl_opts['cookiefile'] = None
            if not available_info.get('formats') and available_info.get('entries'):
                available_info = next(
                    (entry for entry in available_info['entries'] if entry and entry.get('formats')),
                    available_info,
                )
            fmt_selector = youtube_format_for_height(
                available_info.get('formats', []), res_val, can_merge=bool(shutil.which('ffmpeg')),
            )
            ydl_opts = {
                **common_ydl_opts,
                'format': fmt_selector,
                'merge_output_format': get_user_video_format(user_id),
            }

        def run_ytdlp_download():
            raise_if_task_cancelled(user_id)
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                result = ydl.extract_info(url, download=True)
            raise_if_task_cancelled(user_id)
            return result

        download_worker = asyncio.create_task(asyncio.to_thread(run_ytdlp_download))
        while not download_worker.done():
            if task_cancelled(user_id):
                # yt-dlp progress hook observes the shared Event and aborts the worker.
                raise_if_task_cancelled(user_id)
            await asyncio.sleep(0.2)
        info_dict = await download_worker
        raise_if_task_cancelled(user_id)

        def prepare_download_filename(entry_info):
            with yt_dlp.YoutubeDL(ydl_opts) as filename_ydl:
                return filename_ydl.prepare_filename(entry_info)

        if 'entries' in info_dict:
            entries_list = info_dict['entries']
            total_media_count = len(entries_list)
            if quality == 'photo':
                try:
                    await status_msg.edit_text(f"🖼️ **Total Photos: {total_media_count}**\n🔄 Downloading and uploading...", reply_markup=cancel_keyboard)
                except Exception:
                    pass

            for entry in entries_list:
                if entry:
                    p = prepare_download_filename(entry)
                    if os.path.exists(p):
                        downloaded_files.append(p)
                    else:
                        for ext_c in ['.jpg', '.jpeg', '.png', '.webp', '.mp4', '.mkv']:
                            cand = os.path.splitext(p)[0] + ext_c
                            if os.path.exists(cand) and cand not in downloaded_files:
                                downloaded_files.append(cand)
                                break
            if not downloaded_files and 'requested_downloads' in info_dict:
                for rd in info_dict['requested_downloads']:
                    if 'filepath' in rd and os.path.exists(rd['filepath']):
                        downloaded_files.append(rd['filepath'])
        
        if not downloaded_files:
            file_path = prepare_download_filename(info_dict)
            if quality == 'mp3':
                file_path = os.path.splitext(file_path)[0] + ".mp3"
            elif quality == 'photo' and not os.path.exists(file_path):
                for ext_candidate in ['.jpg', '.jpeg', '.png', '.webp']:
                    candidate = os.path.splitext(file_path)[0] + ext_candidate
                    if os.path.exists(candidate):
                        file_path = candidate
                        break
            if os.path.exists(file_path):
                downloaded_files.append(file_path)

        original_title = (
            os.path.splitext(os.path.basename(downloaded_files[0]))[0]
            if custom_name and downloaded_files
            else info_dict.get('title', 'Media')
        )

        if not yt_thumb_path:
            thumb_url_fallback = info_dict.get('thumbnail')
            if not thumb_url_fallback and 'thumbnails' in info_dict:
                thumbs_list = info_dict.get('thumbnails', [])
                if thumbs_list:
                    thumb_url_fallback = thumbs_list[-1].get('url')
            if thumb_url_fallback:
                yt_thumb_path = download_youtube_thumbnail(thumb_url_fallback, user_id)

        raise_if_task_cancelled(user_id)

        if not downloaded_files:
            raise Exception("No media files found to download!")

        if custom_name:
            downloaded_files = [
                apply_custom_filename(path, custom_name, index, len(downloaded_files))
                for index, path in enumerate(downloaded_files, start=1)
            ]
            original_title = os.path.splitext(os.path.basename(downloaded_files[0]))[0]

        start_time = time.time()
        last_upload_update = 0

        if quality == 'mp3':
            display_quality = "MP3 Audio"
        elif quality == 'photo':
            display_quality = "Photo / Image"
        elif quality == 'best':
            display_quality = "Best (HD)"
        else:
            quality_info = info_dict
            if info_dict.get('entries'):
                quality_info = next((entry for entry in info_dict['entries'] if entry), info_dict)
            actual_height = selected_video_height(quality_info)
            display_quality = f"{actual_height}p" if actual_height else f"Up to {quality}p"

        downloaded_files = [
            add_release_tag_to_file(convert_video_to_user_format(path, user_id), user_id)
            for path in downloaded_files
        ]
        if downloaded_files:
            original_title = os.path.basename(downloaded_files[0])
        file_path_for_size = downloaded_files[0]
        actual_file_size = os.path.getsize(file_path_for_size) if os.path.exists(file_path_for_size) else 0

        caption = (
            f"<b>{original_title}</b>\n\n"
            f"🎬 <b>Quality:</b> {display_quality}\n"
            f"📦 <b>Size:</b> {human_bytes(actual_file_size)}\n\n"
            f"👤 <b>Task By:</b> {user_name} (`{user_id}`)\n"
            f"🔗 <b>Link:</b> {url}"
            f"{get_branding_footer()}"
        )

        file_ext = os.path.splitext(downloaded_files[0])[1].lower()

        if upload_to_gdrive:
            total_files = len(downloaded_files)
            for index, drive_path in enumerate(downloaded_files, start=1):
                raise_if_task_cancelled(user_id)
                await status_msg.edit_text(
                    f"📤 **Uploading to Google Drive ({index}/{total_files})...**\n\n"
                    f"📁 **File:** `{os.path.basename(drive_path)}`",
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("✖️ Task Cancel", callback_data=f"cancel_dl_{user_id}")]
                    ])
                )
                raise_if_task_cancelled(user_id)
                await GoogleDriveUploader.upload_and_reply(status_msg, drive_path, log_channel_id=CLOUD_DB_CHANNEL_ID, source_url=url)
                raise_if_task_cancelled(user_id)

        elif upload_to_gofile:
            total_files = len(downloaded_files)
            for index, gofile_path in enumerate(downloaded_files, start=1):
                raise_if_task_cancelled(user_id)
                await status_msg.edit_text(
                    f"📤 **Uploading to Gofile ({index}/{total_files})...**\n\n"
                    f"📁 **File:** `{os.path.basename(gofile_path)}`",
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("✖️ Task Cancel", callback_data=f"cancel_dl_{user_id}")]
                    ])
                )
                raise_if_task_cancelled(user_id)
                await GoFileUploader.upload_and_reply(status_msg, gofile_path, log_channel_id=CLOUD_DB_CHANNEL_ID)
                raise_if_task_cancelled(user_id)

        elif quality == 'photo' or file_ext in ['.jpg', '.jpeg', '.png', '.webp']:
            if len(downloaded_files) > 1:
                media_group = []
                for i, f_p in enumerate(downloaded_files[:10]):
                    media_group.append(InputMediaPhoto(media=f_p, caption=caption if i == 0 else ""))
                sent_msgs = await client.send_media_group(
                    chat_id=status_msg.chat.id, media=media_group, reply_to_message_id=status_msg.reply_to_message_id
                )
                raise_if_task_cancelled(user_id)
                try:
                    for s_m in sent_msgs:
                        await s_m.copy(chat_id=DATABASE_CHANNEL_ID)
                except Exception:
                    pass
            else:
                sent_msg = await client.send_photo(
                    chat_id=status_msg.chat.id, photo=downloaded_files[0], caption=caption,
                    reply_to_message_id=status_msg.reply_to_message_id
                )
                raise_if_task_cancelled(user_id)
                try:
                    if sent_msg:
                        await sent_msg.copy(chat_id=DATABASE_CHANNEL_ID)
                except Exception:
                    pass
        else:
            file_path = downloaded_files[0]
            file_size = os.path.getsize(file_path) if os.path.exists(file_path) else 0
            
            def upload_progress(current, total):
                nonlocal last_upload_update
                raise_if_task_cancelled(user_id)

                current_time = time.time()
                if current_time - last_upload_update > 3 or current == total:
                    last_upload_update = current_time
                    elapsed_time = time.time() - start_time
                    
                    percentage = (current / total) * 100 if total > 0 else 0
                    bar = get_progress_bar(percentage)
                    
                    speed = current / elapsed_time if elapsed_time > 0 else 0
                    eta = (total - current) / speed if speed > 0 else 0
                    
                    upload_str = (
                        f"📤 **Uploading · {percentage:.1f}%**\n"
                        f"🎬 <code>{os.path.basename(file_path)}</code>\n\n"
                        f"{bar} {percentage:.1f}%\n"
                        f" ┣ 💾 **Size:** {human_bytes(current)} / {human_bytes(total)}\n"
                        f" ┣ ⚡ **Speed:** {human_bytes(speed)}/s\n"
                        f" ┗ ⏱️ **ETA:** {int(eta)}s"
                    )
                    try:
                        client.loop.create_task(
                            status_msg.edit_text(
                                upload_str,
                                reply_markup=InlineKeyboardMarkup([
                                    [InlineKeyboardButton("✖️ Task Cancel", callback_data=f"cancel_dl_{user_id}")]
                                ])
                            )
                        )
                    except Exception:
                        pass

            valid_thumb = None
            if custom_thumb_source:
                custom_thumb_path = await download_thumbnail_from_source(client, custom_thumb_source, user_id)
                if custom_thumb_path and os.path.exists(custom_thumb_path):
                    valid_thumb = custom_thumb_path

            if not valid_thumb:
                thumb = USER_THUMBNAILS.get(user_id)
                if thumb and os.path.exists(thumb):
                    valid_thumb = thumb

            if not valid_thumb and yt_thumb_path and os.path.exists(yt_thumb_path):
                valid_thumb = yt_thumb_path

            if not valid_thumb and quality != 'mp3' and file_path:
                auto_thumb_path = generate_thumbnail(file_path, user_id)
                if auto_thumb_path and os.path.exists(auto_thumb_path):
                    valid_thumb = auto_thumb_path

            duration, width, height = 0, 0, 0
            if quality != 'mp3' and file_path and os.path.exists(file_path):
                duration, width, height = get_video_info(file_path)

            if quality == 'mp3':
                audio_title = os.path.splitext(os.path.basename(file_path))[0]
                sent_msg = await client.send_audio(
                    chat_id=status_msg.chat.id, audio=file_path, caption=caption,
                    title=audio_title[:64], thumb=valid_thumb, progress=upload_progress,
                    reply_to_message_id=status_msg.reply_to_message_id
                )
            elif USER_FILE_MODES.get(user_id, "video") == "document":
                sent_msg = await client.send_document(
                    chat_id=status_msg.chat.id, document=file_path, caption=caption,
                    thumb=valid_thumb, progress=upload_progress, reply_to_message_id=status_msg.reply_to_message_id
                )
            else:
                sent_msg = await client.send_video(
                    chat_id=status_msg.chat.id, video=file_path, caption=caption,
                    duration=duration, width=width, height=height, thumb=valid_thumb,
                    progress=upload_progress, reply_to_message_id=status_msg.reply_to_message_id
                )

            try:
                if sent_msg:
                    await sent_msg.copy(chat_id=DATABASE_CHANNEL_ID)
            except Exception as db_err:
                logging.error(f"Failed to forward to Database Channel: {db_err}")

        for completed_path in downloaded_files:
            await log_download_completed(client, user_id, user_name, url, completed_path, display_quality)

        for f_p in downloaded_files:
            if os.path.exists(f_p):
                os.remove(f_p)
        if auto_thumb_path and os.path.exists(auto_thumb_path):
            os.remove(auto_thumb_path)
        if custom_thumb_path and os.path.exists(custom_thumb_path):
            os.remove(custom_thumb_path)
        if yt_thumb_path and os.path.exists(yt_thumb_path):
            os.remove(yt_thumb_path)
            
        await status_msg.delete()

    except Exception as e:
        await log_download_error(client, user_id, user_name, url, e, "Download")
        
        try:
            if task_cancelled(user_id) or "cancel" in str(e).lower():
                await status_msg.edit_text("🛑 **Task Cancelled.** Download/upload stopped and temporary files are being cleaned.")
            else:
                await status_msg.edit_text(f"❌ **Task Failed!**\n\n**Reason:** `{str(e)}`")
        except Exception:
            pass

        for f_p in downloaded_files:
            if os.path.exists(f_p):
                os.remove(f_p)
        if auto_thumb_path and os.path.exists(auto_thumb_path):
            os.remove(auto_thumb_path)
        if custom_thumb_path and os.path.exists(custom_thumb_path):
            os.remove(custom_thumb_path)
        if yt_thumb_path and os.path.exists(yt_thumb_path):
            os.remove(yt_thumb_path)
            
    finally:
        finish_task(user_id)

@app.on_message((filters.document | filters.video) & (filters.chat(ALLOWED_GROUP_ID) | filters.private))
async def send_rename_button(client, message):
    user_id = message.from_user.id
    if user_id in BANNED_USERS:
        return
    if not is_premium(user_id):
        await message.reply_text(
            "🔒 **You haven't subscribed yet.**\n\n"
            "Check /plan and contact the owner to get a subscription."
        )
        return
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ File Renaming", callback_data="start_rename")]
    ])
    await message.reply_text("Click the button below if you want to rename this file:", reply_markup=keyboard)

@app.on_message(filters.text & (filters.chat(ALLOWED_GROUP_ID) | filters.private) & ~filters.command("/"))
async def handle_new_name(client, message: Message):
    user_id = message.from_user.id
    if user_id in BANNED_USERS:
        return
    
    if user_id in WAITING_FOR_RELEASE_TAG:
        new_tag = (message.text or "").strip()
        WAITING_FOR_RELEASE_TAG.discard(user_id)
        if not new_tag:
            await message.reply_text("❌ Please send a non-empty Release Tag.")
            return
        if new_tag.lower() == "default":
            USER_RELEASE_TAGS.pop(user_id, None)
            save_release_tags()
            await message.reply_text(
                "✅ Default Release Tag restored!\n\n"
                f"`{DEFAULT_RELEASE_TAG}`"
            )
            return
        if len(new_tag) > 80 or any(ch in new_tag for ch in "\r\n"):
            await message.reply_text("❌ Tag must be a single line and no longer than 80 characters.")
            return
        USER_RELEASE_TAGS[user_id] = new_tag
        save_release_tags()
        await message.reply_text(
            "✅ **Your Release Tag has been saved!**\n\n"
            f"Your tag: `{new_tag}`\n\n"
            "It will be added automatically before the video extension in your downloads."
        )
        return

    if USER_STATES.get(user_id) == "waiting_for_name":
        new_name = message.text.strip()
        USER_STATES[user_id] = None
        
        data_info = RENAME_DATA.get(user_id)
        
        try:
            await message.delete()
        except Exception as e:
            logging.error(f"Error deleting user input message: {e}")

        if data_info and data_info.get("prompt_msg"):
            try:
                await data_info.get("prompt_msg").delete()
            except Exception as e:
                logging.error(f"Error deleting prompt message: {e}")
            
        if not data_info:
            await message.reply_text("❌ Session expired. Please try again.")
            return

        RENAME_DATA[user_id]["new_name"] = new_name
        
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("📹 Video Format", callback_data="rename_mode_video"),
                InlineKeyboardButton("📁 Document Format", callback_data="rename_mode_document")
            ]
        ])
        
        await message.reply_text(
            f"✨ **New Name set to:** `{new_name}`\n\n"
            f"👇 **Choose upload format:**",
            reply_markup=keyboard
        )

async def process_renamed_file(client, status_msg, user_id, user_name, original_msg, new_name, mode):
    if not original_msg or not original_msg.media:
        await status_msg.edit_text("❌ Original media message not found or invalid!")
        return
    register_task(user_id)

    downloaded_file = None
    auto_thumb_path = None
    try:
        os.makedirs("downloads", exist_ok=True)
        
        cancel_keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("✖️ Task Cancel", callback_data=f"cancel_dl_{user_id}")]
        ])
        await status_msg.edit_text("📥 Downloading file for renaming (Full File)...", reply_markup=cancel_keyboard)
        
        def rename_download_progress(current, total):
            raise_if_task_cancelled(user_id)

        downloaded_file = await client.download_media(
            original_msg,
            file_name="downloads/",
            progress=rename_download_progress,
        )

        raise_if_task_cancelled(user_id)

        if not downloaded_file or not os.path.exists(downloaded_file):
            raise Exception("Failed to download file.")

        ext = os.path.splitext(new_name)[1]
        if not ext:
            old_ext = os.path.splitext(downloaded_file)[1]
            file_title = new_name + old_ext
        else:
            file_title = new_name

        new_file_path = os.path.join("downloads", file_title)
        if downloaded_file != new_file_path:
            if os.path.exists(new_file_path):
                os.remove(new_file_path)
            os.rename(downloaded_file, new_file_path)
            downloaded_file = new_file_path
            
        downloaded_file = add_release_tag_to_file(downloaded_file, user_id)
        file_title = os.path.basename(downloaded_file)
        file_size = os.path.getsize(downloaded_file)

        start_time = time.time()
        last_upload_update = 0

        def upload_progress(current, total):
            nonlocal last_upload_update
            raise_if_task_cancelled(user_id)

            current_time = time.time()
            if current_time - last_upload_update > 3 or current == total:
                last_upload_update = current_time
                elapsed_time = current_time - start_time
                percentage = (current / total) * 100 if total > 0 else 0
                bar = get_progress_bar(percentage)
                speed = current / elapsed_time if elapsed_time > 0 else 0
                eta = (total - current) / speed if speed > 0 else 0
                
                upload_str = (
                    f"📤 **Uploading Renamed File · {percentage:.1f}%**\n"
                    f"🎬 <code>{file_title}</code>\n\n"
                    f"{bar} {percentage:.1f}%\n"
                    f" ┣ 💾 **Size:** {human_bytes(current)} / {human_bytes(total)}\n"
                    f" ┣ ⚡ **Speed:** {human_bytes(speed)}/s\n"
                    f" ┗ ⏱️ **ETA:** {int(eta)}s"
                )
                try:
                    client.loop.create_task(status_msg.edit_text(upload_str, reply_markup=cancel_keyboard))
                except Exception:
                    pass

        caption = (
            f"<b>{file_title}</b>\n\n"
            f"📦 <b>Size:</b> {human_bytes(file_size)}\n"
            f"👤 <b>Task By:</b> {user_name} (`{user_id}`)"
            f"{get_branding_footer()}"
        )

        thumb = USER_THUMBNAILS.get(user_id)
        valid_thumb = thumb if thumb and os.path.exists(thumb) else None

        duration, width, height = 0, 0, 0
        file_ext = os.path.splitext(file_title)[1].lower()

        if file_ext in [".mp4", ".mkv", ".avi", ".mov", ".webm"]:
            duration, width, height = get_video_info(downloaded_file)
            if not valid_thumb:
                auto_thumb_path = generate_thumbnail(downloaded_file, user_id)
                valid_thumb = auto_thumb_path

        if mode == "document" or file_ext == ".mp3":
            sent_msg = await client.send_document(
                chat_id=status_msg.chat.id, document=downloaded_file, caption=caption,
                thumb=valid_thumb, progress=upload_progress
            )
        else:
            sent_msg = await client.send_video(
                chat_id=status_msg.chat.id, video=downloaded_file, caption=caption,
                duration=duration, width=width, height=height, thumb=valid_thumb,
                progress=upload_progress
            )

        try:
            if sent_msg:
                await sent_msg.copy(chat_id=DATABASE_CHANNEL_ID)
        except Exception as db_err:
            logging.error(f"Failed to forward to Database Channel: {db_err}")

        if downloaded_file and os.path.exists(downloaded_file):
            os.remove(downloaded_file)
        if auto_thumb_path and os.path.exists(auto_thumb_path):
            os.remove(auto_thumb_path)

        await status_msg.delete()

    except Exception as e:
        await status_msg.edit_text(f"❌ **Rename & Upload Failed!**\n\n**Reason:** `{str(e)}`")
        if downloaded_file and os.path.exists(downloaded_file):
            os.remove(downloaded_file)
        if auto_thumb_path and os.path.exists(auto_thumb_path):
            os.remove(auto_thumb_path)
    finally:
        finish_task(user_id)

# Register duration-limited recording handlers.
register_recording_handlers(app, globals())


async def main():
    await start_web_server()
    await app.start()
    
    try:
        startup_msg = "🤖 **Bot Started Successfully! 🚀**"
        await app.send_message(chat_id=LOG_CHANNEL_ID, text=startup_msg)
    except Exception as e:
        logging.error(f"Failed to send startup message to LOG_CHANNEL: {e}")

    print("🤖 Bot Started Successfully...")
    await idle()

if __name__ == "__main__":
    app.run(main())
