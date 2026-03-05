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

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

user_semaphores = defaultdict(lambda: asyncio.Semaphore(1))
user_modes = {}

# -------------------------------------------------------------
# ---------------- COMMANDS -----------------------------------
# -------------------------------------------------------------

@Client.on_message(filters.command("autorename") & filters.private)
async def autorename(client, message):

    buttons = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📺 Series", callback_data="rename_series"),
            InlineKeyboardButton("🎬 Movies", callback_data="rename_movie")
        ],
        [
            InlineKeyboardButton("🤖 Auto Detect", callback_data="rename_auto")
        ]
    ])

    await message.reply_text(
        "Choose Rename Mode",
        reply_markup=buttons
    )


@Client.on_callback_query(filters.regex("rename_"))
async def rename_mode(client, query):

    user_id = query.from_user.id
    mode = query.data.split("_")[1]

    user_modes[user_id] = mode

    await query.message.edit_text(
        f"✅ Rename mode enabled: **{mode.upper()}**"
    )


@Client.on_message(filters.command("close") & filters.private)
async def close_rename(client, message):

    user_id = message.from_user.id

    if user_id in user_modes:
        del user_modes[user_id]

    await message.reply_text("❌ Auto rename disabled.")


@Client.on_message(filters.command("status") & filters.private)
async def status(client, message):

    mode = user_modes.get(message.from_user.id)

    if not mode:
        await message.reply_text("⚠️ Auto rename is OFF")
    else:
        await message.reply_text(f"✅ Current Mode: **{mode.upper()}**")


# -------------------------------------------------------------
# ---------------- DETECTION ----------------------------------
# -------------------------------------------------------------

QUALITY_PATTERNS = [
    "2160p", "1440p", "1080p", "720p", "480p"
]

def extract_quality(name):

    for q in QUALITY_PATTERNS:
        if re.search(q, name, re.IGNORECASE):
            return q

    return ""


def extract_year(name):

    m = re.search(r"(19|20)\d{2}", name)
    return m.group(0) if m else ""


def extract_season_episode(name):

    m = re.search(r"S(\d+)E(\d+)", name, re.IGNORECASE)

    if m:
        return m.group(1).zfill(2), m.group(2).zfill(2)

    return None, None


def clean_title(name):

    base, _ = os.path.splitext(name)

    base = re.sub(r"S\d+E\d+", "", base, flags=re.I)
    base = re.sub(r"(19|20)\d{2}", "", base)
    base = re.sub(r"\d{3,4}p", "", base)

    base = base.replace(".", " ")
    base = base.replace("_", " ")

    return base.strip()


# -------------------------------------------------------------
# ---------------- THUMBNAIL ----------------------------------
# -------------------------------------------------------------

async def get_thumb(client, message):

    try:
        thumb = await rexbots.get_thumbnail(message.chat.id)

        if thumb:
            return await client.download_media(thumb)

        if message.video and message.video.thumbs:
            return await client.download_media(message.video.thumbs[0].file_id)

    except:
        pass

    return None


# -------------------------------------------------------------
# ---------------- MAIN RENAME --------------------------------
# -------------------------------------------------------------

@Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
async def rename_files(client, message):

    user_id = message.from_user.id

    if user_id not in user_modes:
        return

    async with user_semaphores[user_id]:

        msg = await message.reply_text("⬇️ Downloading...")

        media = message.document or message.video or message.audio
        original = media.file_name

        quality = extract_quality(original)
        year = extract_year(original)
        season, episode = extract_season_episode(original)

        title = clean_title(original)

        _, ext = os.path.splitext(original)

        mode = user_modes[user_id]

        # ---------- SERIES ----------
        if mode == "series":

            if season and episode:
                new_name = f"{title} S{season}E{episode}"

            else:
                new_name = title

        # ---------- MOVIES ----------
        elif mode == "movie":

            if year:
                new_name = f"{title} ({year})"

            else:
                new_name = title

        # ---------- AUTO ----------
        else:

            if season and episode:
                new_name = f"{title} S{season}E{episode}"

            else:
                if year:
                    new_name = f"{title} ({year})"
                else:
                    new_name = title

        if quality:
            new_name += f" {quality}"

        new_name = re.sub(r"\s+", " ", new_name).strip() + ext

        os.makedirs("downloads", exist_ok=True)

        path = os.path.join("downloads", new_name)

        path = await client.download_media(
            message,
            file_name=path,
            progress=progress_for_pyrogram,
            progress_args=("Downloading", msg, time.time())
        )

        caption_tpl = await rexbots.get_caption(message.chat.id)

        caption = caption_tpl.format(
            filename=new_name,
            filesize=humanbytes(media.file_size),
            duration="N/A"
        ) if caption_tpl else new_name

        thumb = await get_thumb(client, message)

        await msg.edit("⬆️ Uploading...")

        await client.send_document(
            chat_id=message.chat.id,
            document=path,
            caption=caption,
            thumb=thumb,
            progress=progress_for_pyrogram,
            progress_args=("Uploading", msg, time.time())
        )

        await msg.delete()

        if os.path.exists(path):
            os.remove(path)

# ======================= END =======================
