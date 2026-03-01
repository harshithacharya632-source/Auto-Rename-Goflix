# FILE_RENAME.py (FULL SAFE VERSION)

import os
import re
import time
import json
import shutil
import asyncio
import logging
from datetime import datetime, timedelta
from collections import defaultdict
from PIL import Image

from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import FloodWait, UserDeactivatedBan, UserNotParticipant

from helper.database import rexbots
from helper.utils import progress_for_pyrogram, humanbytes, convert
from config import Config
from functools import wraps

# ==========================================================
# LOGGING
# ==========================================================

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ==========================================================
# GLOBAL SAFETY LIMITS
# ==========================================================

user_semaphores = defaultdict(lambda: asyncio.Semaphore(1))
GLOBAL_UPLOAD_SEM = asyncio.Semaphore(2)

# ==========================================================
# FLOODWAIT SAFE WRAPPER
# ==========================================================

async def safe_await(coro):
    while True:
        try:
            return await coro
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)

# ==========================================================
# BAN CHECK
# ==========================================================

def check_ban(func):
    @wraps(func)
    async def wrapper(client, message, *args, **kwargs):
        data = await rexbots.col.find_one({"_id": message.from_user.id})
        if data and data.get("ban_status", {}).get("is_banned"):
            return await message.reply_text(
                "🚫 You are banned.\nContact admin if this is a mistake."
            )
        return await func(client, message, *args, **kwargs)
    return wrapper

# ==========================================================
# SAFE FSUB (NO INVITES, NO SPAM)
# ==========================================================

def check_fsub(func):
    @wraps(func)
    async def wrapper(client, message, *args, **kwargs):
        user_id = message.from_user.id
        channels = await rexbots.show_channels()
        if not channels or user_id == Config.OWNER_ID:
            return await func(client, message, *args, **kwargs)

        for cid in channels:
            try:
                member = await safe_await(client.get_chat_member(cid, user_id))
                if member.status not in (
                    ChatMemberStatus.OWNER,
                    ChatMemberStatus.ADMINISTRATOR,
                    ChatMemberStatus.MEMBER
                ):
                    raise UserNotParticipant
            except Exception:
                chat = await client.get_chat(cid)
                if not chat.username:
                    continue
                return await message.reply_text(
                    "🔒 Please join required channel to use this bot.",
                    reply_markup=InlineKeyboardMarkup(
                        [[InlineKeyboardButton(chat.title, url=f"https://t.me/{chat.username}")]]
                    )
                )

        return await func(client, message, *args, **kwargs)
    return wrapper

# ==========================================================
# HELPER FUNCTIONS (UNCHANGED LOGIC)
# ==========================================================

def extract_clean_title(name):
    name = os.path.splitext(name)[0]
    name = re.sub(r'[._\-]+', ' ', name)
    name = re.sub(r'\b(720p|1080p|2160p|4k|x264|x265|web[- ]?dl|bluray)\b', '', name, flags=re.I)
    return re.sub(r'\s+', ' ', name).strip()

def extract_episode_number(name):
    m = re.search(r'[Ee](\d{1,3})', name)
    return int(m.group(1)) if m else None

def extract_season_number(name):
    m = re.search(r'[Ss](\d{1,2})', name)
    return int(m.group(1)) if m else None

def extract_quality(name):
    m = re.search(r'(360p|480p|720p|1080p|2160p|4k)', name, re.I)
    return m.group(1) if m else ""

async def detect_duration(path):
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 0
    p = await asyncio.create_subprocess_exec(
        ffprobe, "-v", "quiet", "-print_format", "json",
        "-show_format", path,
        stdout=asyncio.subprocess.PIPE
    )
    out, _ = await p.communicate()
    try:
        return float(json.loads(out)["format"]["duration"])
    except:
        return 0

# ==========================================================
# MAIN AUTO RENAME HANDLER
# ==========================================================

@Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
@check_ban
@check_fsub
async def auto_rename(client: Client, message: Message):

    user_id = message.from_user.id

    async with user_semaphores[user_id]:

        msg = None
        download_path = meta_path = None

        try:
            template = await rexbots.get_format_template(user_id)
            if not template:
                return await message.reply_text(
                    "⚠️ Set rename format first using /autorename"
                )

            media = message.document or message.video or message.audio
            original_name = media.file_name
            size = media.file_size

            clean_title = extract_clean_title(original_name)
            season = extract_season_number(original_name) or 1
            episode = extract_episode_number(original_name) or 1
            quality = extract_quality(original_name)

            new_name = template
            new_name = re.sub(r'\{filename\}', clean_title, new_name, flags=re.I)
            new_name = re.sub(r'\{season\}', str(season).zfill(2), new_name, flags=re.I)
            new_name = re.sub(r'\{episode\}', str(episode).zfill(2), new_name, flags=re.I)
            new_name = re.sub(r'\{quality\}', quality, new_name, flags=re.I)

            ext = os.path.splitext(original_name)[1]
            new_name = f"{new_name}{ext}"

            base = f"downloads/{user_id}"
            os.makedirs(base, exist_ok=True)

            download_path = os.path.join(base, new_name)
            meta_path = os.path.join(base, f"meta_{new_name}")

            msg = await message.reply_text("⬇️ Downloading...")
            path = await safe_await(
                client.download_media(
                    message,
                    file_name=download_path,
                    progress=progress_for_pyrogram,
                    progress_args=("Downloading...", msg, time.time())
                )
            )

            duration = await detect_duration(path)

            await msg.edit("🛠 Adding metadata...")
            await add_metadata(path, meta_path, user_id)
            path = meta_path

            caption = f"**{new_name}**\n{humanbytes(size)}"
            if duration:
                caption += f"\n⏱ {convert(duration)}"

            async with GLOBAL_UPLOAD_SEM:
                await msg.edit("⬆️ Uploading...")
                if message.document:
                    await safe_await(client.send_document(message.chat.id, path, caption=caption))
                elif message.video:
                    await safe_await(client.send_video(message.chat.id, path, caption=caption, duration=int(duration)))
                else:
                    await safe_await(client.send_audio(message.chat.id, path, caption=caption, duration=int(duration)))

            await msg.delete()

        except UserDeactivatedBan:
            return
        except Exception as e:
            logger.exception(e)
            if msg:
                await msg.edit(f"❌ Error: {e}")
        finally:
            for p in (download_path, meta_path):
                if p and os.path.exists(p):
                    try:
                        os.remove(p)
                    except:
                        pass

# ==========================================================
# FFMPEG METADATA
# ==========================================================

async def add_metadata(inp, out, user_id):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg missing")

    cmd = [
        ffmpeg, "-i", inp,
        "-metadata", f"title={await rexbots.get_title(user_id)}",
        "-map", "0",
        "-c", "copy",
        "-y", out
    ]

    p = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE
    )
    _, err = await p.communicate()
    if p.returncode != 0:
        raise RuntimeError(err.decode())
