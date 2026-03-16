import os
import re
import time
import json
import asyncio
import logging
import subprocess
from collections import defaultdict
from pyrogram import Client, filters
from pyrogram.errors import FloodWait
from pyrogram.types import Message
from helper.utils import progress_for_pyrogram, humanbytes, convert
from helper.database import rexbots

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# -------------------------------------------------------------
# USER DATA PERSISTENCE
# -------------------------------------------------------------
DATA_FILE = "user_settings.json"

def load_users():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}

def save_users():
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(user_data, f, indent=2, ensure_ascii=False)

user_data = load_users()

def get_user(uid):
    uid = str(uid)
    if uid not in user_data:
        user_data[uid] = {"prefix": "", "suffix": "", "thumb": ""}
    return user_data[uid]

user_file_list = defaultdict(list)
detect_message = {}
detect_task = {}
rename_cancel = {}

MAX_FILES = 30
MAX_FILE_SIZE = 2 * 1024 * 1024 * 1024  # 2GB

# -------------------------------------------------------------
# FILENAME CLEANING & METADATA
# -------------------------------------------------------------
QUALITY_PATTERNS = ["2160p", "1440p", "1080p", "720p", "480p", "360p"]

def remove_tags(name: str) -> str:
    if not name:
        return ""
    # Remove t.me links and @mentions more reliably
    name = re.sub(r'(https?://)?t\.me/\S+', '', name, flags=re.I)
    name = re.sub(r'@\w+(?:[\._]\w+)*', '', name)  # @user @channel @channel.name etc.
    # Clean leading/trailing junk
    name = re.sub(r'^[_\-\.\s]+', '', name)
    name = re.sub(r'[_\-\.\s]+$', '', name)
    return name.strip()

def extract_season_episode(name: str):
    m = re.search(r"S(\d{1,2})E(\d{1,4})", name, re.I)
    if m:
        return m.group(1).zfill(2), m.group(2).zfill(3)
    return None, None

def extract_quality(name: str) -> str:
    for q in QUALITY_PATTERNS:
        if re.search(q, name, re.I):
            return q
    return ""

def extract_bit(name: str) -> str:
    m = re.search(r"(10bit|8bit)", name, re.I)
    return m.group(1) if m else ""

def extract_extra(name: str) -> str:
    patterns = ["WEBRip", "HDRip", "BluRay", "x264", "x265", "HEVC", "PSA", "AAC", "2CH"]
    found = [p for p in patterns if re.search(p, name, re.I)]
    return " ".join(found)

def clean_title(name: str) -> str:
    if not name:
        return "file"

    base, _ = os.path.splitext(name)
    base = remove_tags(base)

    # Remove season/episode pattern to prevent duplication
    base = re.sub(r'\bS\d{1,2}E\d{1,4}\b', '', base, flags=re.I)
    base = re.sub(r'\b\d{1,2}[xX]\d{1,4}\b', '', base, flags=re.I)  # also 01x05 etc.

    # Normalize separators
    base = base.replace('.', ' ').replace('_', ' ').replace('-', ' ')
    base = re.sub(r'\s+', ' ', base).strip()

    return base

# -------------------------------------------------------------
# DURATION
# -------------------------------------------------------------
def get_duration(path: str) -> str:
    try:
        cmd = [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            path
        ]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        seconds = float(result.stdout.strip())
        return convert(int(seconds))
    except Exception:
        return ""

# -------------------------------------------------------------
# THUMBNAIL
# -------------------------------------------------------------
@Client.on_message(filters.photo & filters.private)
async def save_thumb(client, message: Message):
    uid = message.from_user.id
    os.makedirs("thumbs", exist_ok=True)
    path = f"thumbs/{uid}.jpg"
    await message.download(path)
    user = get_user(uid)
    user["thumb"] = path
    save_users()
    await message.reply_text("✅ Thumbnail saved successfully")

# -------------------------------------------------------------
# PREFIX / SUFFIX
# -------------------------------------------------------------
@Client.on_message(filters.command("setprefix") & filters.private)
async def set_prefix(client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("Usage:\n/setprefix TEXT")
    uid = message.from_user.id
    user = get_user(uid)
    user["prefix"] = " ".join(message.command[1:])
    save_users()
    await message.reply_text("✅ Prefix set")

@Client.on_message(filters.command("setsuffix") & filters.private)
async def set_suffix(client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("Usage:\n/setsuffix TEXT")
    uid = message.from_user.id
    user = get_user(uid)
    user["suffix"] = " ".join(message.command[1:])
    save_users()
    await message.reply_text("✅ Suffix set")

@Client.on_message(filters.command("clear") & filters.private)
async def clear_all(client, message: Message):
    uid = message.from_user.id
    user = get_user(uid)
    user["prefix"] = ""
    user["suffix"] = ""
    save_users()
    await message.reply_text("✅ Prefix and suffix cleared")

# -------------------------------------------------------------
# CLEAR LIST / STOP
# -------------------------------------------------------------
@Client.on_message(filters.command("clearlist") & filters.private)
async def clear_list(client, message: Message):
    uid = message.from_user.id
    rename_cancel[uid] = True
    user_file_list[uid].clear()
    detect_message.pop(uid, None)
    detect_task.pop(uid, None)
    await message.reply_text("🗑 File list cleared and renaming stopped.")

# -------------------------------------------------------------
# FILE DETECTION + DELAYED MESSAGE
# -------------------------------------------------------------
async def send_detect_message(uid):
    await asyncio.sleep(2.5)
    files = user_file_list.get(uid, [])
    if not files:
        return
    total = len(files)
    text = f"📂 {total} file{'s' if total > 1 else ''} detected\n\nSend /renamestart to begin"
    try:
        if uid in detect_message and detect_message[uid]:
            await detect_message[uid].edit_text(text)
        else:
            msg = await files[-1].reply_text(text)
            detect_message[uid] = msg
    except Exception:
        pass

@Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
async def rename_files(client, message: Message):
    uid = message.from_user.id
    media = message.document or message.video or message.audio

    if media.file_size > MAX_FILE_SIZE:
        await message.reply_text("⚠️ Files over 2GB are not supported.")
        return

    if len(user_file_list[uid]) >= MAX_FILES:
        await message.reply_text("❌ Maximum 30 files per batch.")
        return

    user_file_list[uid].append(message)

    if uid in detect_task:
        detect_task[uid].cancel()

    detect_task[uid] = asyncio.create_task(send_detect_message(uid))

# -------------------------------------------------------------
# START RENAME
# -------------------------------------------------------------
@Client.on_message(filters.command("renamestart") & filters.private)
async def start_rename(client, message: Message):
    uid = message.from_user.id
    files = user_file_list.get(uid, [])

    if not files:
        await message.reply_text("❌ No files to rename. Send some first.")
        return

    rename_cancel[uid] = False
    await message.reply_text("🚀 Renaming started...")

    for msg in files:
        if rename_cancel.get(uid, False):
            await message.reply_text("⛔ Renaming stopped.")
            break
        await process_file(client, msg)

    await message.reply_text("✅ Renaming finished")
    user_file_list[uid].clear()
    detect_message.pop(uid, None)
    detect_task.pop(uid, None)

# -------------------------------------------------------------
# PROCESS SINGLE FILE
# -------------------------------------------------------------
async def process_file(client, message: Message):
    uid = message.from_user.id
    media = message.document or message.video or message.audio

    original_name = media.file_name or f"file_{int(time.time())}"

    # Clean base name (without season/episode part)
    clean_base = clean_title(original_name)
    _, ext = os.path.splitext(original_name)

    # Extract metadata from ORIGINAL name
    season, episode = extract_season_episode(original_name)
    quality = extract_quality(original_name)
    bit = extract_bit(original_name)
    extra = extract_extra(original_name)

    # Build final name
    name_parts = [clean_base]
    if season and episode:
        name_parts.append(f"S{season}E{episode}")
    if extra:
        name_parts.append(extra)
    if quality:
        name_parts.append(quality)
    if bit:
        name_parts.append(bit)

    new_name = " ".join(filter(None, name_parts))
    new_name = re.sub(r'\s+', ' ', new_name).strip()

    user = get_user(uid)
    if user.get("prefix"):
        new_name = f"{user['prefix']} {new_name}"
    if user.get("suffix"):
        new_name = f"{new_name} {user['suffix']}"

    new_name = re.sub(r'\s+', ' ', new_name).strip() + ext

    # Download + Upload
    os.makedirs("downloads", exist_ok=True)
    path = os.path.join("downloads", new_name)

    status_msg = await message.reply_text("⬇️ Downloading...")

    try:
        await client.download_media(
            message,
            file_name=path,
            progress=progress_for_pyrogram,
            progress_args=("Downloading", status_msg, time.time())
        )

        duration = get_duration(path)

        caption_tpl = await rexbots.get_caption(message.chat.id)
        caption = caption_tpl.format(
            filename=new_name,
            filesize=humanbytes(media.file_size),
            duration=duration
        ) if caption_tpl else new_name

        await status_msg.edit_text("⬆️ Uploading...")

        thumb_path = user.get("thumb")
        thumb = thumb_path if thumb_path and os.path.isfile(thumb_path) else None

        while True:
            try:
                await client.send_document(
                    chat_id=message.chat.id,
                    document=path,
                    caption=caption,
                    thumb=thumb,
                    progress=progress_for_pyrogram,
                    progress_args=("Uploading", status_msg, time.time())
                )
                break
            except FloodWait as e:
                await asyncio.sleep(e.value)
            except Exception as e:
                logger.warning(f"Upload retry failed: {e}")
                break

    except Exception as e:
        logger.error(f"File processing failed: {e}")
        await status_msg.edit_text(f"❌ Error: {str(e)[:180]}")

    finally:
        if status_msg:
            await status_msg.delete()
        if os.path.exists(path):
            try:
                os.remove(path)
            except:
                pass
