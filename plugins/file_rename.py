# ======================= FILE_RENAME.py =======================

import os
import re
import time
import asyncio
import logging
import subprocess
from collections import defaultdict

from pyrogram import Client, filters
from pyrogram.types import Message

from helper.utils import progress_for_pyrogram, humanbytes, convert
from helper.database import rexbots

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# -------------------------------------------------------------
# USER STORAGE
# -------------------------------------------------------------

user_semaphores = defaultdict(lambda: asyncio.Semaphore(2))
user_prefix = {}
user_suffix = {}
rename_active = {}
user_tasks = defaultdict(int)
user_thumb = {}

# -------------------------------------------------------------
# DETECTION
# -------------------------------------------------------------

QUALITY_PATTERNS = ["2160p","1440p","1080p","720p","480p","360p"]
BIT_PATTERNS = ["10bit","8bit","x264","x265","HEVC"]

LANGUAGE_PATTERNS = [
"Hindi","English","Tamil","Telugu","Kannada",
"Malayalam","Punjabi","Bengali","Marathi","Dual","Multi"
]

# -------------------------------------------------------------
# CLEAN TAGS
# -------------------------------------------------------------

def remove_tags(name):

    name = re.sub(r"@\w+", "", name)
    name = re.sub(r"t\.me/\S+", "", name)

    return name.strip()

# -------------------------------------------------------------
# SEASON EPISODE
# -------------------------------------------------------------

def extract_season_episode(name):

    m = re.search(r"S(\d{1,2})E(\d{1,3})", name, re.I)

    if m:
        return m.group(1).zfill(2), m.group(2).zfill(2)

    return None, None

# -------------------------------------------------------------
# QUALITY
# -------------------------------------------------------------

def extract_quality(name):

    for q in QUALITY_PATTERNS:
        if re.search(q, name, re.I):
            return q

    return ""

# -------------------------------------------------------------
# BIT DEPTH
# -------------------------------------------------------------

def extract_bit(name):

    for b in BIT_PATTERNS:
        if re.search(b, name, re.I):
            return b

    return ""

# -------------------------------------------------------------
# CLEAN TITLE
# -------------------------------------------------------------

def clean_title(name):

    base,_ = os.path.splitext(name)

    base = remove_tags(base)

    base = re.sub(r"S\d+E\d+", "", base, flags=re.I)
    base = re.sub(r"\(.*?\)", "", base)

    base = base.replace(".", " ")
    base = base.replace("_", " ")

    base = re.sub(r"\s+", " ", base)

    return base.strip()

# -------------------------------------------------------------
# FAST DURATION
# -------------------------------------------------------------

def get_duration(path):

    try:

        cmd = [
        "ffprobe",
        "-v","error",
        "-show_entries","format=duration",
        "-of","default=noprint_wrappers=1:nokey=1",
        path
        ]

        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        seconds = float(result.stdout)

        return convert(int(seconds))

    except:

        return "Unknown"

# -------------------------------------------------------------
# PREFIX
# -------------------------------------------------------------

@Client.on_message(filters.command("setprefix") & filters.private)
async def set_prefix(client,message):

    prefix = " ".join(message.command[1:])

    user_prefix[message.from_user.id] = prefix
    rename_active[message.from_user.id] = True

    await message.reply_text("✅ Prefix Enabled")

# -------------------------------------------------------------
# SUFFIX
# -------------------------------------------------------------

@Client.on_message(filters.command("setsuffix") & filters.private)
async def set_suffix(client,message):

    suffix = " ".join(message.command[1:])

    user_suffix[message.from_user.id] = suffix
    rename_active[message.from_user.id] = True

    await message.reply_text("✅ Suffix Enabled")

# -------------------------------------------------------------
# THUMBNAIL
# -------------------------------------------------------------

@Client.on_message(filters.photo & filters.private)
async def save_thumb(client, message):

    uid = message.from_user.id

    os.makedirs("thumbs", exist_ok=True)

    path = f"thumbs/{uid}.jpg"

    await message.download(path)

    user_thumb[uid] = path

    await message.reply_text("🖼 Thumbnail Saved Successfully")

# -------------------------------------------------------------
# CLEAR
# -------------------------------------------------------------

@Client.on_message(filters.command("clearall") & filters.private)
async def clear_all(client,message):

    uid = message.from_user.id

    user_prefix.pop(uid,None)
    user_suffix.pop(uid,None)

    rename_active[uid] = False

    await message.reply_text("❌ Rename settings cleared")

# -------------------------------------------------------------
# MAIN RENAME
# -------------------------------------------------------------

@Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
async def rename_files(client,message):

    uid = message.from_user.id

    if uid not in rename_active:
        rename_active[uid] = True

    user_tasks[uid] += 1

    async with user_semaphores[uid]:

        msg = await message.reply_text("📥 Downloading...")

        media = message.document or message.video or message.audio

        original = remove_tags(media.file_name)

        season,episode = extract_season_episode(original)
        quality = extract_quality(original)
        bit = extract_bit(original)

        title = clean_title(original)

        _,ext = os.path.splitext(original)

        name_parts = [title]

        if season and episode:
            name_parts.append(f"S{season}E{episode}")

        if quality:
            name_parts.append(quality)

        if bit:
            name_parts.append(bit)

        new_name = " ".join(name_parts)

        if uid in user_prefix:
            new_name = f"{user_prefix[uid]} {new_name}"

        if uid in user_suffix:
            new_name = f"{new_name} {user_suffix[uid]}"

        new_name = re.sub(r"\s+"," ",new_name).strip() + ext

        os.makedirs("downloads",exist_ok=True)

        path = os.path.join("downloads",new_name)

        path = await client.download_media(
            message,
            file_name=path,
            progress=progress_for_pyrogram,
            progress_args=("Downloading",msg,time.time())
        )

        duration = get_duration(path)

        caption_tpl = await rexbots.get_caption(message.chat.id)

        caption = caption_tpl.format(
            filename=new_name,
            filesize=humanbytes(media.file_size),
            duration=duration
        ) if caption_tpl else f"📂 {new_name}\n⏱ Duration : {duration}"

        await msg.edit("📤 Uploading...")

        thumb = user_thumb.get(uid, None)

        await client.send_document(
            chat_id=message.chat.id,
            document=path,
            caption=caption,
            thumb=thumb,
            progress=progress_for_pyrogram,
            progress_args=("Uploading",msg,time.time())
        )

        await msg.delete()

        user_tasks[uid] -= 1

        if user_tasks[uid] == 0:
            await message.reply_text("✔️ Your task finished")

        if os.path.exists(path):
            os.remove(path)

# ======================= END =======================
