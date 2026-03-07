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

from helper.utils import progress_for_pyrogram, humanbytes, convert
from helper.database import rexbots

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

user_semaphores = defaultdict(lambda: asyncio.Semaphore(1))

user_prefix = {}
user_suffix = {}
rename_active = {}

user_tasks = defaultdict(int)

# -------------------------------------------------------------
# DETECTION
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


def extract_season_episode(name):

    m=re.search(r"S(\d{1,2})E(\d{1,3})",name,re.I)

    if m:
        return m.group(1).zfill(2),m.group(2).zfill(2)

    return None,None


def extract_quality(name):

    for q in QUALITY_PATTERNS:
        if re.search(q,name,re.I):
            return q.upper()

    return ""


def extract_language(name):

    langs=[]

    for l in LANGUAGE_PATTERNS:
        if re.search(l,name,re.I):
            langs.append(l)

    return " / ".join(langs)


def extract_year(name):

    m=re.search(r"(19|20)\d{2}",name)

    return m.group(0) if m else ""


def clean_title(name):

    base,_=os.path.splitext(name)

    base=remove_tags(base)

    base=re.sub(r"S\d+E\d+","",base,flags=re.I)

    base=base.replace("."," ")
    base=base.replace("_"," ")

    return re.sub(r"\s+"," ",base).strip()


# -------------------------------------------------------------
# THUMBNAIL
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
# COMMANDS
# -------------------------------------------------------------

@Client.on_message(filters.command("setprefix") & filters.private)
async def set_prefix(client,message):

    if len(message.command)<2:
        return await message.reply_text("Usage:\n/setprefix TEXT")

    prefix=" ".join(message.command[1:])

    user_prefix[message.from_user.id]=prefix
    rename_active[message.from_user.id]=True

    await message.reply_text("Prefix set")


@Client.on_message(filters.command("setsuffix") & filters.private)
async def set_suffix(client,message):

    if len(message.command)<2:
        return await message.reply_text("Usage:\n/setsuffix TEXT")

    suffix=" ".join(message.command[1:])

    user_suffix[message.from_user.id]=suffix
    rename_active[message.from_user.id]=True

    await message.reply_text("Suffix set")


@Client.on_message(filters.command("clearall") & filters.private)
async def clear_all(client,message):

    uid=message.from_user.id

    user_prefix.pop(uid,None)
    user_suffix.pop(uid,None)

    rename_active[uid]=False

    await message.reply_text("Rename settings cleared")


# -------------------------------------------------------------
# MAIN RENAME
# -------------------------------------------------------------

@Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
async def rename_files(client,message):

    uid=message.from_user.id

    if uid not in rename_active:
        rename_active[uid]=True

    user_tasks[uid]+=1

    async with user_semaphores[uid]:

        msg=await message.reply_text("Downloading...")

        media=message.document or message.video or message.audio

        original=remove_tags(media.file_name)

        season,episode=extract_season_episode(original)

        quality=extract_quality(original)
        language=extract_language(original)
        year=extract_year(original)

        title=clean_title(original)

        _,ext=os.path.splitext(original)

        # remove episode from original
        remaining=re.sub(r"S\d+E\d+","",original,flags=re.I)

        # remove title
        remaining=re.sub(re.escape(title),"",remaining,flags=re.I)

        if season and episode:

            new_name=f"{title} S{season}E{episode} {remaining}"

        else:

            new_name=f"{title} {remaining}"

        if uid in user_prefix:
            new_name=f"{user_prefix[uid]} {new_name}"

        if uid in user_suffix:
            new_name=f"{new_name} {user_suffix[uid]}"

        new_name=re.sub(r"\s+"," ",new_name).strip()

        new_name=new_name+ext

        os.makedirs("downloads",exist_ok=True)

        path=os.path.join("downloads",new_name)

        path=await client.download_media(
            message,
            file_name=path,
            progress=progress_for_pyrogram,
            progress_args=("Downloading",msg,time.time())
        )

        duration=""

        if message.video and message.video.duration:
            duration=convert(int(message.video.duration))

        if message.audio and message.audio.duration:
            duration=convert(int(message.audio.duration))

        caption_tpl=await rexbots.get_caption(message.chat.id)

        caption=caption_tpl.format(
            filename=new_name,
            filesize=humanbytes(media.file_size),
            duration=duration
        ) if caption_tpl else new_name

        thumb=await get_thumb(client,message)

        await msg.edit("Uploading...")

        send_args=dict(
            chat_id=message.chat.id,
            caption=caption,
            progress=progress_for_pyrogram,
            progress_args=("Uploading",msg,time.time())
        )

        if thumb:
            send_args["thumb"]=thumb

        await client.send_document(
            document=path,
            **send_args
        )

        await msg.delete()

        user_tasks[uid]-=1

        if user_tasks[uid]==0:
            await message.reply_text("Your task finished.")

        if os.path.exists(path):
            os.remove(path)

# ======================= END =======================
