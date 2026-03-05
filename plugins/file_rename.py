# ======================= FILE_RENAME.py =======================

import os
import re
import time
import asyncio
import logging
import shutil
from collections import defaultdict
from PIL import Image

from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from pyrogram.errors import UserDeactivatedBan

from helper.utils import progress_for_pyrogram, humanbytes, convert
from helper.database import rexbots

# -------------------------------------------------------------

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

user_semaphores = defaultdict(lambda: asyncio.Semaphore(1))
user_modes = {}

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

def extract_quality(name: str):
    for q in QUALITY_PATTERNS:
        if re.search(rf"\b{q}\b", name, re.IGNORECASE):
            return q.upper()
    return ""

def extract_language(name: str):
    found = []
    for lang in LANGUAGE_PATTERNS:
        if re.search(rf"\b{lang}\b", name, re.IGNORECASE):
            found.append(lang)
    return " / ".join(found)

def extract_year(name: str):
    match = re.search(r"(19|20)\d{2}", name)
    return match.group(0) if match else ""

def extract_season_episode(name: str):

    patterns = [
        r"S(\d{1,2})E(\d{1,3})",
        r"Season\s*(\d{1,2}).*Episode\s*(\d{1,3})",
        r"\bE(\d{1,3})\b"
    ]

    for p in patterns:
        m = re.search(p, name, re.IGNORECASE)
        if m:
            if len(m.groups()) == 2:
                return m.group(1).zfill(2), m.group(2).zfill(2)
            else:
                return "01", m.group(1).zfill(2)

    return None, None

def clean_title(name: str):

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
# ---------------- MODE COMMAND -------------------------------
# -------------------------------------------------------------

@Client.on_message(filters.command("autorename") & filters.private)
async def autorename_menu(client, message):

    buttons = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📺 Series", callback_data="mode_series"),
            InlineKeyboardButton("🎬 Movies", callback_data="mode_movie")
        ],
        [
            InlineKeyboardButton("🤖 Auto Detect", callback_data="mode_auto")
        ]
    ])

    await message.reply_text(
        "Choose rename mode:",
        reply_markup=buttons
    )


@Client.on_callback_query(filters.regex("mode_"))
async def set_mode(client, query):

    user_id = query.from_user.id
    mode = query.data.split("_")[1]

    user_modes[user_id] = mode

    await query.message.edit_text(
        f"✅ Rename mode set to **{mode.upper()}**\n\nNow send files."
    )

# -------------------------------------------------------------
# ---------------- DURATION (SAFE) ----------------------------
# -------------------------------------------------------------

async def get_duration_safe(message: Message, file_path: str):

    if message.video and message.video.duration:
        return convert(int(message.video.duration))

    if message.audio and message.audio.duration:
        return convert(int(message.audio.duration))

    try:
        ffprobe = shutil.which("ffprobe")
        if not ffprobe or not os.path.exists(file_path):
            return "N/A"

        cmd = [
            ffprobe,
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            file_path
        ]

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )

        stdout, _ = await proc.communicate()
        raw = stdout.decode().strip()

        if not raw:
            return "N/A"

        seconds = int(float(raw))
        return convert(seconds)

    except Exception:
        return "N/A"

# -------------------------------------------------------------
# ---------------- THUMBNAIL ----------------------------------
# -------------------------------------------------------------

async def get_valid_thumbnail(client: Client, message: Message, media_type: str):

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

    except Exception:
        return None

# -------------------------------------------------------------
# ---------------- MAIN HANDLER -------------------------------
# -------------------------------------------------------------

@Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
async def auto_rename(client: Client, message: Message):

    user_id = message.from_user.id
    mode = user_modes.get(user_id, "auto")

    async with user_semaphores[user_id]:

        msg = None
        download_path = None

        try:

            media = message.document or message.video or message.audio
            media_type = "document" if message.document else "video" if message.video else "audio"

            original = media.file_name
            size = media.file_size

            quality = extract_quality(original)
            language = extract_language(original)
            season, episode = extract_season_episode(original)
            year = extract_year(original)
            title = clean_title(original)

            _, ext = os.path.splitext(original)

            # ---------------------------------------------------------
            # ---------------- RENAME LOGIC ---------------------------
            # ---------------------------------------------------------

            if mode == "series":

                if season and episode:
                    new_name = f"{title} S{season}E{episode}"
                else:
                    new_name = title

            elif mode == "movie":

                if year:
                    new_name = f"{title} ({year})"
                else:
                    new_name = title

            else:  # auto detect

                if season and episode:
                    new_name = f"{title} S{season}E{episode}"
                else:
                    if year:
                        new_name = f"{title} ({year})"
                    else:
                        new_name = title

            if quality:
                new_name += f" {quality}"

            if language:
                new_name += f" {language}"

            new_name = re.sub(r"\s+", " ", new_name).strip() + ext

            # ---------------------------------------------------------

            msg = await message.reply_text("⬇️ Downloading...")

            os.makedirs("downloads", exist_ok=True)

            download_path = os.path.join("downloads", new_name)

            path = await client.download_media(
                message,
                file_name=download_path,
                progress=progress_for_pyrogram,
                progress_args=("Downloading", msg, time.time())
            )

            duration_text = await get_duration_safe(message, path)

            caption_tpl = await rexbots.get_caption(message.chat.id)

            caption = (
                caption_tpl.format(
                    filename=new_name,
                    filesize=humanbytes(size),
                    duration=duration_text
                )
                if caption_tpl else new_name
            )

            thumb = await get_valid_thumbnail(client, message, media_type)

            await msg.edit("⬆️ Uploading...")

            send_args = dict(
                chat_id=message.chat.id,
                caption=caption,
                thumb=thumb,
                progress=progress_for_pyrogram,
                progress_args=("Uploading", msg, time.time())
            )

            if media_type == "document":
                await client.send_document(document=path, **send_args)

            elif media_type == "video":
                await client.send_video(video=path, **send_args)

            else:
                await client.send_audio(audio=path, **send_args)

            await msg.delete()

        except UserDeactivatedBan:
            return

        except Exception as e:
            if msg:
                await msg.edit(f"❌ Error: {e}")

        finally:
            if download_path and os.path.exists(download_path):
                os.remove(download_path)

# ======================= END =======================
