# ======================= FILE_RENAME.py =======================

import os
import re
import time
import json
import shutil
import asyncio
import logging
from datetime import datetime
from collections import defaultdict
from PIL import Image

from pyrogram import Client, filters
from pyrogram.types import Message
from pyrogram.errors import UserDeactivatedBan

from helper.utils import progress_for_pyrogram, humanbytes, convert
from helper.database import rexbots
from config import Config

# -------------------------------------------------------------

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

user_semaphores = defaultdict(lambda: asyncio.Semaphore(1))

# -------------------------------------------------------------
# -------------------- THUMBNAIL HELPER ------------------------
# -------------------------------------------------------------

async def get_valid_thumbnail(client, message, media_type):
    thumb_path = None
    try:
        # user custom thumbnail
        c_thumb = await rexbots.get_thumbnail(message.chat.id)
        if c_thumb:
            thumb_path = await client.download_media(c_thumb)

        # fallback to video thumb
        elif media_type == "video" and message.video and message.video.thumbs:
            thumb_path = await client.download_media(
                message.video.thumbs[0].file_id
            )

        # convert to jpeg
        if thumb_path:
            img = Image.open(thumb_path).convert("RGB")
            img.save(thumb_path, "JPEG", quality=85)
            return thumb_path

    except Exception as e:
        logger.error(f"Thumbnail error: {e}")

    return None

# -------------------------------------------------------------
# -------------------- RENAME HANDLER --------------------------
# -------------------------------------------------------------

@Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
async def auto_rename_files(client: Client, message: Message):

    user_id = message.from_user.id

    async with user_semaphores[user_id]:
        msg = None
        download_path = None

        try:
            # ---------------- MEDIA DETECT ----------------
            if message.document:
                media = message.document
                media_type = "document"
            elif message.video:
                media = message.video
                media_type = "video"
            elif message.audio:
                media = message.audio
                media_type = "audio"
            else:
                return

            file_name = media.file_name
            file_size = media.file_size

            if not file_name:
                return await message.reply_text("❌ Filename not found")

            # ---------------- FORMAT ----------------
            format_template = await rexbots.get_format_template(user_id)
            if not format_template:
                return await message.reply_text(
                    "❌ Please set rename format using /autorename"
                )

            name, ext = os.path.splitext(file_name)
            clean_title = re.sub(r"[._\-]+", " ", name).strip()

            new_file_name = format_template.replace("{filename}", clean_title) + ext

            # ---------------- DOWNLOAD ----------------
            msg = await message.reply_text("⬇️ Downloading…")

            base_dir = os.path.join("downloads", str(user_id))
            os.makedirs(base_dir, exist_ok=True)

            download_path = os.path.join(base_dir, new_file_name)

            file_path = await client.download_media(
                message,
                file_name=download_path,
                progress=progress_for_pyrogram,
                progress_args=("Downloading", msg, time.time())
            )

            # ---------------- DURATION ----------------
            duration = 0
            if media_type in ["video", "audio"]:
                try:
                    duration = media.duration or 0
                except:
                    duration = 0

            # ---------------- CAPTION (FIXED) ----------------
            user_caption = await rexbots.get_caption(message.chat.id)

            if user_caption:
                caption = user_caption.format(
                    filename=new_file_name,
                    filesize=humanbytes(file_size),
                    duration=convert(duration) if duration else "N/A"
                )
            else:
                caption = new_file_name  # fallback only

            # ---------------- THUMBNAIL ----------------
            thumb_path = await get_valid_thumbnail(client, message, media_type)

            # ---------------- UPLOAD ----------------
            await msg.edit("⬆️ Uploading…")

            if media_type == "document":
                await client.send_document(
                    chat_id=message.chat.id,
                    document=file_path,
                    caption=caption,
                    thumb=thumb_path,
                    progress=progress_for_pyrogram,
                    progress_args=("Uploading", msg, time.time())
                )

            elif media_type == "video":
                await client.send_video(
                    chat_id=message.chat.id,
                    video=file_path,
                    caption=caption,
                    duration=duration,
                    thumb=thumb_path,
                    progress=progress_for_pyrogram,
                    progress_args=("Uploading", msg, time.time())
                )

            elif media_type == "audio":
                await client.send_audio(
                    chat_id=message.chat.id,
                    audio=file_path,
                    caption=caption,
                    duration=duration,
                    thumb=thumb_path,
                    progress=progress_for_pyrogram,
                    progress_args=("Uploading", msg, time.time())
                )

            await msg.delete()

        except UserDeactivatedBan:
            return

        except Exception as e:
            logger.exception(e)
            if msg:
                await msg.edit(f"❌ Error: `{e}`")

        finally:
            if download_path and os.path.exists(download_path):
                try:
                    os.remove(download_path)
                except:
                    pass

# ======================= END FILE =======================
