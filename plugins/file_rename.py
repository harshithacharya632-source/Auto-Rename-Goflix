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
from pyrogram.types import Message
from pyrogram.errors import UserDeactivatedBan

from helper.utils import progress_for_pyrogram, humanbytes, convert
from helper.database import rexbots

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# concurrency control per user
user_semaphores = defaultdict(lambda: asyncio.Semaphore(1))

# user settings
user_prefix = {}
user_suffix = {}
rename_active = {}

# task counter per user
user_tasks = defaultdict(int)

# -------------------------------------------------------------
# ---------------- DETECTION ----------------------------------
# -------------------------------------------------------------

QUALITY_PATTERNS = ["2160p","1440p","1080p","720p","480p","360p"]

LANGUAGE_PATTERNS = [
"Hindi","English","Tamil","Telugu","Kannada",
"Malayalam","Punjabi","Bengali","Marathi","Dual","Multi"
]


def remove_tags(name):

    name = re.sub(r"@\w+", "", name)
    name = re.sub(r"t\.me/\S+", "", name)

    return name


def extract_quality(name):

    for q in QUALITY_PATTERNS:
        if re.search(q, name, re.IGNORECASE):
            return q.upper()

    return ""


def extract_language(name):

    langs=[]

    for l in LANGUAGE_PATTERNS:
        if re.search(l,name,re.IGNORECASE):
            langs.append(l)

    return " / ".join(langs)


def extract_year(name):

    m=re.search(r"(19|20)\d{2}",name)

    return m.group(0) if m else ""


def extract_season_episode(name):

    m=re.search(r"S(\d{1,2})E(\d{1,3})",name,re.I)

    if m:
        return m.group(1).zfill(2),m.group(2).zfill(2)

    return None,None


def clean_title(name):

    base,_=os.path.splitext(name)

    base=remove_tags(base)

    base=re.sub(r"S\d+E\d+","",base,flags=re.I)
    base=re.sub(r"(19|20)\d{2}","",base)
    base=re.sub(r"\d{3,4}p","",base)

    base=base.replace("."," ")
    base=base.replace("_"," ")

    return re.sub(r"\s+"," ",base).strip()

# -------------------------------------------------------------
# ---------------- COMMANDS -----------------------------------
# -------------------------------------------------------------

@Client.on_message(filters.command("setprefix") & filters.private)
async def set_prefix(client,message):

    if len(message.command)<2:
        return await message.reply_text("Usage:\n/setprefix Goflix")

    prefix=" ".join(message.command[1:])

    user_prefix[message.from_user.id]=prefix
    rename_active[message.from_user.id]=True

    await message.reply_text(f"✅ Prefix enabled:\n{prefix}\n\nNow send files.")


@Client.on_message(filters.command("setsuffix") & filters.private)
async def set_suffix(client,message):

    if len(message.command)<2:
        return await message.reply_text("Usage:\n/setsuffix Goflix")

    suffix=" ".join(message.command[1:])

    user_suffix[message.from_user.id]=suffix
    rename_active[message.from_user.id]=True

    await message.reply_text(f"✅ Suffix enabled:\n{suffix}\n\nNow send files.")


@Client.on_message(filters.command("clearall") & filters.private)
async def clear_all(client,message):

    uid = message.from_user.id

    if uid in user_prefix:
        del user_prefix[uid]

    if uid in user_suffix:
        del user_suffix[uid]

    rename_active[uid] = False

    await message.reply_text(
        "🧹 All rename settings cleared.\n"
        "Auto rename stopped."
    )

# -------------------------------------------------------------
# ---------------- THUMBNAIL ----------------------------------
# -------------------------------------------------------------

async def get_thumb(client,message):

    try:

        thumb=await rexbots.get_thumbnail(message.chat.id)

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
async def rename_files(client,message):

    uid = message.from_user.id

    # allow rename even if user never set prefix/suffix
    if uid not in rename_active:
        rename_active[uid] = True

    user_tasks[uid] += 1

    async with user_semaphores[uid]:

        msg=await message.reply_text("⬇️ Downloading...")

        media=message.document or message.video or message.audio

        original=remove_tags(media.file_name)

        quality=extract_quality(original)
        language=extract_language(original)
        year=extract_year(original)

        season,episode=extract_season_episode(original)

        title=clean_title(original)

        _,ext=os.path.splitext(original)

        if season and episode:
            new_name=f"{title} S{season}E{episode}"
        else:
            new_name=f"{title} ({year})" if year else title

        if quality:
            new_name+=f" {quality}"

        if language:
            new_name+=f" {language}"

        if uid in user_prefix:
            new_name=f"{user_prefix[uid]} {new_name}"

        if uid in user_suffix:
            new_name=f"{new_name} {user_suffix[uid]}"

        new_name=re.sub(r"\s+"," ",new_name).strip()+ext

        os.makedirs("downloads",exist_ok=True)

        path=os.path.join("downloads",new_name)

        path=await client.download_media(
            message,
            file_name=path,
            progress=progress_for_pyrogram,
            progress_args=("Downloading",msg,time.time())
        )

        duration="N/A"

        if message.video and message.video.duration:
            duration=convert(int(message.video.duration))

        caption_tpl=await rexbots.get_caption(message.chat.id)

        caption=caption_tpl.format(
            filename=new_name,
            filesize=humanbytes(media.file_size),
            duration=duration
        ) if caption_tpl else new_name

        thumb=await get_thumb(client,message)

        await msg.edit("⬆️ Uploading...")

        media_pref = await rexbots.get_media_preference(uid)

        if media_pref == "document":

            await client.send_document(
                chat_id=message.chat.id,
                document=path,
                caption=caption,
                thumb=thumb,
                progress=progress_for_pyrogram,
                progress_args=("Uploading",msg,time.time())
            )

        elif media_pref == "video":

            await client.send_video(
                chat_id=message.chat.id,
                video=path,
                caption=caption,
                thumb=thumb,
                progress=progress_for_pyrogram,
                progress_args=("Uploading",msg,time.time())
            )

        else:

            if message.video:

                await client.send_video(
                    chat_id=message.chat.id,
                    video=path,
                    caption=caption,
                    thumb=thumb,
                    progress=progress_for_pyrogram,
                    progress_args=("Uploading",msg,time.time())
                )

            elif message.audio:

                await client.send_audio(
                    chat_id=message.chat.id,
                    audio=path,
                    caption=caption,
                    thumb=thumb,
                    progress=progress_for_pyrogram,
                    progress_args=("Uploading",msg,time.time())
                )

            else:

                await client.send_document(
                    chat_id=message.chat.id,
                    document=path,
                    caption=caption,
                    thumb=thumb,
                    progress=progress_for_pyrogram,
                    progress_args=("Uploading",msg,time.time())
                )

        await msg.delete()

        # task counter
        user_tasks[uid] -= 1

        if user_tasks[uid] == 0:
            await message.reply_text("✅ Your task finished.")

        if os.path.exists(path):
            os.remove(path)

# ======================= END =======================
