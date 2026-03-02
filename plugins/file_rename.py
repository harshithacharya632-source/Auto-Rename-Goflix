# ======================= FILE_RENAME.py =======================

import os
import re
import time
import asyncio
import logging
from collections import defaultdict
from PIL import Image

from pyrogram import Client, filters
from pyrogram.types import Message
from pyrogram.errors import UserDeactivatedBan

from helper.utils import progress_for_pyrogram, humanbytes, convert
from helper.database import rexbots

# -------------------------------------------------------------

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

user_semaphores = defaultdict(lambda: asyncio.Semaphore(1))

# -------------------------------------------------------------
# ---------------- DETECTION HELPERS --------------------------
# -------------------------------------------------------------

QUALITY_PATTERNS = [
    "2160p", "1440p", "1080p", "720p", "480p", "360p",
    "4k", "2k", "HDRip", "WEB-DL", "WEBRip", "BluRay"
]

LANGUAGE_PATTERNS = [
    "Hindi", "English", "Tamil", "Telugu", "Kannada",
    "Malayalam", "Punjabi", "Bengali", "Marathi",
    "Dual", "Multi"
]

def extract_quality(name):
    for q in QUALITY_PATTERNS:
        if re.search(rf"\b{q}\b", name, re.IGNORECASE):
            return q.upper()
    return ""

def extract_language(name):
    found = []
    for lang in LANGUAGE_PATTERNS:
        if re.search(rf"\b{lang}\b", name, re.IGNORECASE):
            found.append(lang)
    return " / ".join(found)

def extract_season_episode(name):
    patterns = [
        r"S(\d{1,2})E(\d{1,3})",
        r"Season\s*(\d{1,2}).*Episode\s*(\d{1,3})",
        r"\bE(\d{1,3})\b"
    ]

    for p in patterns:
        m = re.search(p, name, re.IGNORECASE)
        if m:
            season = m.group(1) if len(m.groups()) > 1 else "01"
            episode = m.group(2) if len(m.groups()) > 1 else m.group(1)
            return season.zfill(2), episode.zfill(2)

    return None, None

def clean_title(name):
    base, _ = os.path.splitext(name)

    base = re.sub(
        r"(S\d+E\d+|Season\s*\d+|Episode\s*\d+|\bE\d+\b)",
        "",
        base,
        flags=re.IGNORECASE
    )

    for w in QUALITY_PATTERNS + LANGUAGE_PATTERNS:
        base = re.sub(rf"\b{w}\b", "", base, flags=re.IGNORECASE)

    base = re.sub(r"[._\-]+", " ", base)
    return re.sub(r"\s+", " ", base).strip()

# -------------------------------------------------------------
# ---------------- THUMBNAIL ----------------------------
# -------------------------------------------------------------

async def get_valid_thumbnail(client, message, media_type):
    try:
        thumb = await rexbots.get_thumbnail(message.chat.id)
        if thumb:
            path = await client.download_media(thumb)
        elif media_type == "video" and message.video and message.video.thumbs:
            path = await client.download_media(message.video.thumbs[0].file_id)
        else:
            return None

        img = Image.open(path).convert("RGB")
        img.save(path, "JPEG", quality=85)
        return path
    except:
        return None

# -------------------------------------------------------------
# ---------------- MAIN HANDLER -------------------------
# -------------------------------------------------------------

@Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
async def auto_rename(client: Client, message: Message):

    async with user_semaphores[message.from_user.id]:

        msg = None
        download_path = None

        try:
            media = message.document or message.video or message.audio
            media_type = "document" if message.document else "video" if message.video else "audio"

            original = media.file_name
            size = media.file_size
            duration = media.duration if hasattr(media, "duration") and media.duration else 0

            quality = extract_quality(original)
            language = extract_language(original)
            season, episode = extract_season_episode(original)
            title = clean_title(original)

            _, ext = os.path.splitext(original)

            # AUTO FORMAT
            if season and episode:
                new_name = f"{title} S{season}E{episode} {quality} {language}".strip()
            else:
                new_name = f"{title} {quality} {language}".strip()

            new_name = re.sub(r"\s+", " ", new_name) + ext

            msg = await message.reply_text("⬇️ Downloading…")

            os.makedirs("downloads", exist_ok=True)
            download_path = f"downloads/{new_name}"

            path = await client.download_media(
                message,
                file_name=download_path,
                progress=progress_for_pyrogram,
                progress_args=("Downloading", msg, time.time())
            )

            caption_tpl = await rexbots.get_caption(message.chat.id)
            caption = caption_tpl.format(
                filename=new_name,
                filesize=humanbytes(size),
                duration=convert(duration) if duration else ""
            ) if caption_tpl else new_name

            thumb = await get_valid_thumbnail(client, message, media_type)

            await msg.edit("⬆️ Uploading…")

            send = dict(
                chat_id=message.chat.id,
                caption=caption,
                thumb=thumb,
                progress=progress_for_pyrogram,
                progress_args=("Uploading", msg, time.time())
            )

            if media_type == "document":
                await client.send_document(document=path, **send)
            elif media_type == "video":
                await client.send_video(video=path, duration=duration, **send)
            else:
                await client.send_audio(audio=path, duration=duration, **send)

            await msg.delete()

        except UserDeactivatedBan:
            return
        except Exception as e:
            if msg:
                await msg.edit(f"❌ Error: {e}")
        finally:
            if download_path and os.path.exists(download_path):
                os.remove(download_path)

# ======================= END =======================S
