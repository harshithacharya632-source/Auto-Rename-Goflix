# ======================= FILE_RENAME.py =======================

import os
import re
import json
import time
import shutil
import asyncio
import logging
from datetime import datetime, timedelta
from collections import defaultdict
from PIL import Image

from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup
from pyrogram.enums import ChatAction, ChatMemberStatus
from pyrogram.errors import FloodWait, UserDeactivatedBan, UserNotParticipant

from helper.database import rexbots
from helper.utils import progress_for_pyrogram, humanbytes, convert
from config import Config
from functools import wraps

# -------------------------------------------------------------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# -------------------------------------------------------------
user_semaphores = defaultdict(lambda: asyncio.Semaphore(1))
upload_semaphore = asyncio.Semaphore(2)

# -------------------------------------------------------------
async def safe_await(coro):
    while True:
        try:
            return await coro
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)

# -------------------------------------------------------------
def check_ban(func):
    @wraps(func)
    async def wrapper(client, message, *args, **kwargs):
        data = await rexbots.col.find_one({"_id": message.from_user.id})
        if data and data.get("ban_status", {}).get("is_banned"):
            return await message.reply_text("🚫 You are banned.")
        return await func(client, message, *args, **kwargs)
    return wrapper

# -------------------------------------------------------------
def extract_clean_title(filename):
    name, _ = os.path.splitext(filename)
    name = re.sub(r'[._\-]+', ' ', name)
    name = re.sub(r'\b(360p|480p|720p|1080p|2160p|4k|x264|x265|web[- ]?dl|bluray)\b', '', name, flags=re.I)
    return re.sub(r'\s+', ' ', name).strip()

def extract_episode(filename):
    m = re.search(r'[Ee](\d{1,3})', filename)
    return int(m.group(1)) if m else 1

def extract_season(filename):
    m = re.search(r'[Ss](\d{1,2})', filename)
    return int(m.group(1)) if m else 1

def extract_quality(filename):
    m = re.search(r'(360p|480p|720p|1080p|2160p|4k)', filename, re.I)
    return m.group(1) if m else ""

# -------------------------------------------------------------
async def detect_duration(path):
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 0
    proc = await asyncio.create_subprocess_exec(
        ffprobe, "-v", "quiet", "-print_format", "json",
        "-show_format", path,
        stdout=asyncio.subprocess.PIPE
    )
    out, _ = await proc.communicate()
    try:
        return float(json.loads(out)["format"]["duration"])
    except:
        return 0

# -------------------------------------------------------------
async def add_metadata(input_path, output_path, user_id):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found")

    cmd = [
        ffmpeg,
        "-i", input_path,
        "-metadata", f"title={await rexbots.get_title(user_id)}",
        "-map", "0",
        "-c", "copy",
        "-y", output_path
    ]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE
    )
    _, err = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(err.decode())

# -------------------------------------------------------------
@Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
@check_ban
async def auto_rename_files(client: Client, message: Message):

    user_id = message.from_user.id

    async with user_semaphores[user_id]:

        msg = None
        raw_path = None
        final_path = None
        thumb_path = None

        try:
            template = await rexbots.get_format_template(user_id)
            if not template:
                return await message.reply_text("Set rename format using /autorename")

            media = message.document or message.video or message.audio
            original_name = media.file_name
            file_size = media.file_size

            clean_title = extract_clean_title(original_name)
            season = extract_season(original_name)
            episode = extract_episode(original_name)
            quality = extract_quality(original_name)

            new_name = template
            new_name = re.sub(r'\{filename\}', clean_title, new_name, flags=re.I)
            new_name = re.sub(r'\{season\}', f"{season:02}", new_name, flags=re.I)
            new_name = re.sub(r'\{episode\}', f"{episode:02}", new_name, flags=re.I)
            new_name = re.sub(r'\{quality\}', quality, new_name, flags=re.I)

            ext = os.path.splitext(original_name)[1]
            new_name = f"{new_name}{ext}"

            base = f"downloads/{user_id}"
            os.makedirs(base, exist_ok=True)

            raw_path = os.path.join(base, f"__raw__{new_name}")
            final_path = os.path.join(base, new_name)

            msg = await message.reply_text("⬇️ Downloading...")
            await safe_await(
                client.download_media(
                    message,
                    file_name=raw_path,
                    progress=progress_for_pyrogram,
                    progress_args=("Downloading", msg, time.time())
                )
            )

            duration = await detect_duration(raw_path)

            await msg.edit("🛠 Adding metadata...")
            await add_metadata(raw_path, final_path, user_id)

            c_thumb = await rexbots.get_thumbnail(message.chat.id)
            if c_thumb:
                thumb_path = await client.download_media(c_thumb)
                img = Image.open(thumb_path).convert("RGB")
                img.save(thumb_path, "JPEG")

            caption = f"**{new_name}**\n{humanbytes(file_size)}"
            if duration:
                caption += f"\n⏱ {convert(duration)}"

            async with upload_semaphore:
                await msg.edit("⬆️ Uploading...")
                await client.send_chat_action(message.chat.id, ChatAction.UPLOAD_DOCUMENT)

                await safe_await(
                    client.send_document(
                        message.chat.id,
                        final_path,
                        caption=caption,
                        thumb=thumb_path,
                        progress=progress_for_pyrogram,
                        progress_args=("Uploading", msg, time.time())
                    )
                )

            await msg.delete()

        except UserDeactivatedBan:
            return
        except Exception as e:
            logger.exception(e)
            if msg:
                await msg.edit(f"❌ Error: {e}")
        finally:
            for p in (raw_path, final_path, thumb_path):
                if p and os.path.exists(p):
                    try:
                        os.remove(p)
                    except:
                        pass

# ======================= END FILE =======================
