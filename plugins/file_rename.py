# ===================== FILE_RENAME.PY =====================

import os
import re
import json
import time
import shutil
import asyncio
import logging
from datetime import datetime, timedelta
from PIL import Image
from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup
from pyrogram.enums import ChatAction, ChatMemberStatus
from pyrogram.errors import UserNotParticipant, UserDeactivatedBan
from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict

from helper.utils import progress_for_pyrogram, humanbytes, convert
from helper.database import rexbots
from config import Config
from functools import wraps

# ----------------------------------------------------------

user_semaphores = defaultdict(lambda: asyncio.Semaphore(1))
thread_pool = ThreadPoolExecutor(max_workers=4)

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

# ----------------------------------------------------------
# ================= RENAME HANDLER =========================
# ----------------------------------------------------------

@Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
async def auto_rename_files(client, message: Message):

    user_id = message.from_user.id

    async with user_semaphores[user_id]:

        msg = None
        download_path = None
        metadata_path = None

        try:
            # ---------------- FILE INFO ----------------
            if message.document:
                file = message.document
                media_type = "document"
            elif message.video:
                file = message.video
                media_type = "video"
            elif message.audio:
                file = message.audio
                media_type = "audio"
            else:
                return

            file_name = file.file_name
            file_size = file.file_size

            if not file_name:
                return await message.reply_text("❌ Filename not detected")

            # ---------------- RENAME FORMAT ----------------
            format_template = await rexbots.get_format_template(user_id)
            if not format_template:
                return await message.reply_text("❌ Set rename format using /autorename")

            clean_title = os.path.splitext(file_name)[0]
            clean_title = re.sub(r'[._\-]+', ' ', clean_title).strip()

            new_file_name = f"{format_template}".replace("{filename}", clean_title)
            _, ext = os.path.splitext(file_name)
            new_file_name += ext

            # ---------------- DOWNLOAD ----------------
            msg = await message.reply_text("⬇️ Downloading file...")

            download_path = os.path.join("downloads", str(user_id), new_file_name)
            os.makedirs(os.path.dirname(download_path), exist_ok=True)

            file_path = await client.download_media(
                message,
                file_name=download_path,
                progress=progress_for_pyrogram,
                progress_args=("Downloading...", msg, time.time())
            )

            # ---------------- DURATION ----------------
            duration = 0
            if media_type in ["video", "audio"]:
                try:
                    duration = file.duration or 0
                except:
                    duration = 0

            # ==================================================
            # 🔧 CAPTION FIX START (ONLY CHANGE)
            # ==================================================

            user_caption = await rexbots.get_caption(message.chat.id)

            if user_caption:
                caption = user_caption.format(
                    filename=new_file_name,
                    filesize=humanbytes(file_size),
                    duration=convert(duration) if duration else "N/A"
                )
            else:
                caption = new_file_name  # fallback only

            # ==================================================
            # 🔧 CAPTION FIX END
            # ==================================================

            # ---------------- UPLOAD ----------------
            await msg.edit("⬆️ Uploading file...")

            if media_type == "document":
                await client.send_document(
                    chat_id=message.chat.id,
                    document=file_path,
                    caption=caption,
                    progress=progress_for_pyrogram,
                    progress_args=("Uploading...", msg, time.time())
                )

            elif media_type == "video":
                await client.send_video(
                    chat_id=message.chat.id,
                    video=file_path,
                    caption=caption,
                    duration=duration,
                    progress=progress_for_pyrogram,
                    progress_args=("Uploading...", msg, time.time())
                )

            elif media_type == "audio":
                await client.send_audio(
                    chat_id=message.chat.id,
                    audio=file_path,
                    caption=caption,
                    duration=duration,
                    progress=progress_for_pyrogram,
                    progress_args=("Uploading...", msg, time.time())
                )

            await msg.delete()

        except UserDeactivatedBan:
            return

        except Exception as e:
            if msg:
                await msg.edit(f"❌ Error: {e}")

        finally:
            for path in [download_path, metadata_path]:
                if path and os.path.exists(path):
                    try:
                        os.remove(path)
                    except:
                        pass

# ===================== END FILE =====================
