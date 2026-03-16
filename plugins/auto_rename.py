import os
import re
import time
import json
import asyncio
import logging
import subprocess
from collections import defaultdict

from pyrogram import Client, filters
from pyrogram.errors import FloodWait
from pyrogram.types import Message

from helper.utils import progress_for_pyrogram, humanbytes, convert
from helper.database import rexbots

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# -------------------------------------------------------------
# USER DATA (PERSIST AFTER RESTART)
# -------------------------------------------------------------

DATA_FILE = "user_settings.json"

def load_users():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE,"r") as f:
            return json.load(f)
    return {}

def save_users():
    with open(DATA_FILE,"w") as f:
        json.dump(user_data,f)

user_data = load_users()

def get_user(uid):
    uid=str(uid)
    if uid not in user_data:
        user_data[uid]={"prefix":"","suffix":"","thumb":""}
    return user_data[uid]

user_file_list = defaultdict(list)
detect_message = {}
detect_task = {}
rename_cancel = {}

MAX_FILES = 30
MAX_FILE_SIZE = 2 * 1024 * 1024 * 1024  # 2GB

# -------------------------------------------------------------
# DETECTION
# -------------------------------------------------------------

QUALITY_PATTERNS = ["2160p","1440p","1080p","720p","480p","360p"]

def remove_tags(name):

    # remove telegram links
    name = re.sub(r"t\.me/\S+", "", name, flags=re.I)

    # remove @channel tag only
    name = re.sub(r"@\w+", "", name)

    # remove leftover underscores at start
    name = re.sub(r"^[_\-\.]+", "", name)

    return name.strip()


def extract_season_episode(name):
    m = re.search(r"S(\d{1,2})E(\d{1,3})", name, re.I)
    if m:
        return m.group(1).zfill(2), m.group(2).zfill(2)
    return None, None


def extract_quality(name):
    for q in QUALITY_PATTERNS:
        if re.search(q, name, re.I):
            return q
    return ""


def extract_bit(name):
    m = re.search(r"(10bit|8bit)", name, re.I)
    return m.group(1) if m else ""


def extract_extra(name):
    patterns = ["WEBRip","HDRip","BluRay","x264","x265","HEVC","PSA","AAC","2CH"]
    found=[]
    for p in patterns:
        if re.search(p,name,re.I):
            found.append(p)
    return " ".join(found)


def clean_title(name):

    base,_ = os.path.splitext(name)

    base = remove_tags(base)

    base = re.sub(r"S\d{1,2}E\d{1,3}", "", base, flags=re.I)

    base = re.sub(r"(2160p|1440p|1080p|720p|480p|360p)","",base,flags=re.I)
    base = re.sub(r"(10bit|8bit)","",base,flags=re.I)

    base = re.sub(r"(WEBRip|HDRip|BluRay|x264|x265|HEVC|PSA|AAC|2CH|DUAL AUDIO|JAP|ENG)","",base,flags=re.I)

    base = base.replace("."," ")
    base = base.replace("_"," ")

    return re.sub(r"\s+"," ",base).strip()

# -------------------------------------------------------------
# DURATION
# -------------------------------------------------------------

def get_duration(path):
    try:
        cmd=[
        "ffprobe",
        "-v","error",
        "-show_entries","format=duration",
        "-of","default=noprint_wrappers=1:nokey=1",
        path
        ]

        result=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE)

        seconds=float(result.stdout.decode().strip())

        return convert(int(seconds))

    except:
        return ""

# -------------------------------------------------------------
# THUMBNAIL
# -------------------------------------------------------------

@Client.on_message(filters.photo & filters.private)
async def save_thumb(client,message):

    uid = message.from_user.id

    os.makedirs("thumbs",exist_ok=True)

    path = f"thumbs/{uid}.jpg"

    await message.download(path)

    user=get_user(uid)
    user["thumb"]=path
    save_users()

    await message.reply_text("✅ Thumbnail saved successfully")

# -------------------------------------------------------------
# PREFIX / SUFFIX
# -------------------------------------------------------------

@Client.on_message(filters.command("setprefix") & filters.private)
async def set_prefix(client,message):

    if len(message.command)<2:
        return await message.reply_text("Usage:\n/setprefix TEXT")

    uid=message.from_user.id

    user=get_user(uid)
    user["prefix"]=" ".join(message.command[1:])

    save_users()

    await message.reply_text("✅ Prefix enabled")


@Client.on_message(filters.command("setsuffix") & filters.private)
async def set_suffix(client,message):

    if len(message.command)<2:
        return await message.reply_text("Usage:\n/setsuffix TEXT")

    uid=message.from_user.id

    user=get_user(uid)
    user["suffix"]=" ".join(message.command[1:])

    save_users()

    await message.reply_text("✅ Suffix enabled")

# -------------------------------------------------------------
# CLEAR PREFIX + SUFFIX
# -------------------------------------------------------------

@Client.on_message(filters.command("clear") & filters.private)
async def clear_all(client,message):

    uid = message.from_user.id

    user=get_user(uid)

    user["prefix"]=""
    user["suffix"]=""

    save_users()

    await message.reply_text("✅ Prefix and Suffix cleared")

# -------------------------------------------------------------
# CLEAR LIST (STOP RENAME)
# -------------------------------------------------------------

@Client.on_message(filters.command("clearlist") & filters.private)
async def clear_list(client,message):

    uid=message.from_user.id

    rename_cancel[uid]=True

    user_file_list[uid].clear()

    await message.reply_text("🗑 File list cleared and renaming stopped.")

# -------------------------------------------------------------
# FILE DETECTION (SMART SINGLE MESSAGE)
# -------------------------------------------------------------

async def send_detect_message(uid):

    await asyncio.sleep(2)

    files = user_file_list.get(uid, [])

    total_files = len(files)

    if total_files == 0:
        return

    text = f"📂 {total_files} files detected\n\nSend /renamestart to begin renaming"

    if uid in detect_message:
        try:
            await detect_message[uid].edit_text(text)
        except:
            msg = await files[-1].reply_text(text)
            detect_message[uid] = msg
    else:
        msg = await files[-1].reply_text(text)
        detect_message[uid] = msg


@Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
async def rename_files(client,message):

    uid = message.from_user.id

    media = message.document or message.video or message.audio

    if media.file_size > MAX_FILE_SIZE:
        return await message.reply_text("⚠️ 2GB+ files not supported. Skipped.")

    if len(user_file_list[uid]) >= MAX_FILES:
        return await message.reply_text("❌ Maximum 30 files allowed.")

    user_file_list[uid].append(message)

    if uid in detect_task:
        detect_task[uid].cancel()

    detect_task[uid] = asyncio.create_task(send_detect_message(uid))

# -------------------------------------------------------------
# START RENAME COMMAND
# -------------------------------------------------------------

@Client.on_message(filters.command("renamestart") & filters.private)
async def start_rename(client,message):

    uid = message.from_user.id

    files = user_file_list.get(uid,[])

    if not files:
        return await message.reply_text("❌ Send files first.")

    rename_cancel[uid]=False

    await message.reply_text("🚀 Rename process started...")

    for msg in files:

        if rename_cancel.get(uid):
            await message.reply_text("⛔ Rename stopped.")
            break

        await process_file(client,msg)

    await message.reply_text("✅ Rename completed")

    user_file_list[uid].clear()

    if uid in detect_message:
        detect_message.pop(uid)

    if uid in detect_task:
        detect_task.pop(uid)

# -------------------------------------------------------------
# PROCESS FILE
# -------------------------------------------------------------

async def process_file(client,message):

    uid=message.from_user.id

    media=message.document or message.video or message.audio

    original=remove_tags(media.file_name)

    season,episode=extract_season_episode(original)
    quality=extract_quality(original)
    bit=extract_bit(original)
    extra=extract_extra(original)

    title=clean_title(original)

    _,ext=os.path.splitext(original)

    if season and episode:
        parts=re.split(r"S\d{1,2}E\d{1,3}", original, flags=re.I)
        series_name=clean_title(parts[0])
        rest_title=title.replace(series_name,"").strip()

        if rest_title:
            new_title=f"{series_name} S{season}E{episode} {rest_title}"
        else:
            new_title=f"{series_name} S{season}E{episode}"
    else:
        new_title=title

    name_parts=[new_title]

    if extra:
        name_parts.append(extra)

    if quality:
        name_parts.append(quality)

    if bit:
        name_parts.append(bit)

    new_name=" ".join(name_parts)

    user=get_user(uid)

    if user["prefix"]:
        new_name=f'{user["prefix"]} {new_name}'

    if user["suffix"]:
        new_name=f'{new_name} {user["suffix"]}'

    new_name=re.sub(r"\s+"," ",new_name).strip()+ext

    os.makedirs("downloads",exist_ok=True)

    path=os.path.join("downloads",new_name)

    msg=await message.reply_text("⬇️ Downloading...")

    path=await client.download_media(
        message,
        file_name=path,
        progress=progress_for_pyrogram,
        progress_args=("Downloading",msg,time.time())
    )

    duration=get_duration(path)

    caption_tpl=await rexbots.get_caption(message.chat.id)

    caption=caption_tpl.format(
        filename=new_name,
        filesize=humanbytes(media.file_size),
        duration=duration
    ) if caption_tpl else new_name

    await msg.edit("⬆️ Uploading...")

    thumb=user.get("thumb")

    while True:

        try:

            await client.send_document(
                chat_id=message.chat.id,
                document=path,
                caption=caption,
                thumb=thumb,
                progress=progress_for_pyrogram,
                progress_args=("Uploading",msg,time.time())
            )

            break

        except FloodWait as e:

            await asyncio.sleep(e.value)

    await msg.delete()

    if os.path.exists(path):
        os.remove(path)
