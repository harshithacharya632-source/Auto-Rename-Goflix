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
# PROCESS SINGLE FILE  ←  FIXED: ONLY REMOVE @TAG + ADD PREFIX/SUFFIX
# -------------------------------------------------------------
async def process_file(client, message: Message):
    uid = message.from_user.id
    media = message.document or message.video or message.audio

    original_name = media.file_name
    if not original_name:
        original_name = f"file_{int(time.time())}.mkv"  # fallback

    # Only remove @channel / @username tags and t.me links
    cleaned_name = re.sub(r'(https?://)?t\.me/\S+', '', original_name, flags=re.I)
    cleaned_name = re.sub(r'@\w+(?:[._-]\w+)*\s*', '', cleaned_name)
    cleaned_name = re.sub(r'\s{2,}', ' ', cleaned_name).strip()

    # Apply prefix & suffix if set
    user = get_user(uid)
    final_name = cleaned_name

    if user.get("prefix"):
        final_name = f"{user['prefix']} {final_name}"

    if user.get("suffix"):
        final_name = f"{final_name} {user['suffix']}"

    final_name = re.sub(r'\s{2,}', ' ', final_name).strip()

    # Download + Upload
    os.makedirs("downloads", exist_ok=True)
    path = os.path.join("downloads", final_name)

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
            filename=final_name,
            filesize=humanbytes(media.file_size),
            duration=duration
        ) if caption_tpl else final_name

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
                logger.warning(f"Upload failed: {e}")
                break

    except Exception as e:
        logger.error(f"Processing failed for {final_name}: {e}")
        await status_msg.edit_text(f"❌ Error: {str(e)[:150]}")

    finally:
        if status_msg:
            try:
                await status_msg.delete()
            except:
                pass
        if os.path.exists(path):
            try:
                os.remove(path)
            except:
                pass
