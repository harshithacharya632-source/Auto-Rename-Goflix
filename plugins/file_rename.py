# import os
# import re
# import time
# import json
# import asyncio
# import logging
# import subprocess
# from collections import defaultdict
# from pyrogram import Client, filters
# from pyrogram.errors import FloodWait
# from pyrogram.types import Message
# from helper.utils import progress_for_pyrogram, humanbytes, convert
# from helper.database import rexbots

# logging.basicConfig(level=logging.INFO)
# logger = logging.getLogger(__name__)

# # -------------------------------------------------------------
# # USER DATA (PERSISTENT STORAGE)
# # -------------------------------------------------------------
# DATA_FILE = "user_settings.json"

# def load_data():
#     if os.path.exists(DATA_FILE):
#         with open(DATA_FILE, "r", encoding="utf-8") as f:
#             return json.load(f)
#     return {}

# def save_data(data):
#     with open(DATA_FILE, "w", encoding="utf-8") as f:
#         json.dump(data, f, ensure_ascii=False, indent=2)

# user_settings = load_data()

# def get_user(uid):
#     uid = str(uid)
#     if uid not in user_settings:
#         user_settings[uid] = {"prefix": "", "suffix": "", "thumb": ""}
#     return user_settings[uid]

# user_file_list = defaultdict(list)
# user_batch_task = {}
# user_cancel_task = {}

# MAX_FILES = 30
# MAX_FILE_SIZE = 2 * 1024 * 1024 * 1024  # 2GB

# # -------------------------------------------------------------
# # DURATION
# # -------------------------------------------------------------
# def get_duration(path):
#     try:
#         cmd = [
#             "ffprobe",
#             "-v", "error",
#             "-show_entries", "format=duration",
#             "-of", "default=noprint_wrappers=1:nokey=1",
#             path
#         ]
#         result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
#         seconds = float(result.stdout.strip())
#         return convert(int(seconds))
#     except:
#         return ""

# # -------------------------------------------------------------
# # THUMBNAIL
# # -------------------------------------------------------------
# @Client.on_message(filters.photo & filters.private)
# async def save_thumb(client, message):
#     uid = message.from_user.id
#     os.makedirs("thumbs", exist_ok=True)
#     path = f"thumbs/{uid}.jpg"
#     await message.download(path)
#     user = get_user(uid)
#     user["thumb"] = path
#     save_data(user_settings)
#     await message.reply_text("✅ Thumbnail saved successfully")

# # -------------------------------------------------------------
# # PREFIX / SUFFIX
# # -------------------------------------------------------------
# @Client.on_message(filters.command("setprefix") & filters.private)
# async def set_prefix(client, message):
#     if len(message.command) < 2:
#         return await message.reply_text("Usage:\n/setprefix TEXT")
#     uid = message.from_user.id
#     user = get_user(uid)
#     user["prefix"] = " ".join(message.command[1:])
#     save_data(user_settings)
#     await message.reply_text("✅ Prefix set")

# @Client.on_message(filters.command("setsuffix") & filters.private)
# async def set_suffix(client, message):
#     if len(message.command) < 2:
#         return await message.reply_text("Usage:\n/setsuffix TEXT")
#     uid = message.from_user.id
#     user = get_user(uid)
#     user["suffix"] = " ".join(message.command[1:])
#     save_data(user_settings)
#     await message.reply_text("✅ Suffix set")

# # -------------------------------------------------------------
# # CLEAR COMMANDS
# # -------------------------------------------------------------
# @Client.on_message(filters.command("clear") & filters.private)
# async def clear_all(client, message):
#     uid = message.from_user.id
#     user = get_user(uid)
#     user["prefix"] = ""
#     user["suffix"] = ""
#     save_data(user_settings)
#     await message.reply_text("✅ Prefix and Suffix cleared")

# @Client.on_message(filters.command("clearlist") & filters.private)
# async def clear_list(client, message):
#     uid = message.from_user.id
#     user_cancel_task[uid] = True
#     if uid in user_file_list:
#         user_file_list.pop(uid)
#     if uid in user_batch_task:
#         user_batch_task.pop(uid)
#     await message.reply_text("🗑 Old file list cleared\n\nRenaming stopped.")

# # -------------------------------------------------------------
# # BATCH FILE DETECTION
# # -------------------------------------------------------------
# @Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
# async def rename_files(client, message):
#     uid = message.from_user.id
#     media = message.document or message.video or message.audio

#     if media.file_size > MAX_FILE_SIZE:
#         return await message.reply_text("⚠️ 2GB+ files not supported. Skipped.")

#     if len(user_file_list[uid]) >= MAX_FILES:
#         return await message.reply_text(
#             "❌ Maximum 30 files allowed per batch.\nPlease wait until current task finishes."
#         )

#     user_file_list[uid].append(message)

#     if uid in user_batch_task:
#         return

#     user_batch_task[uid] = True
#     await asyncio.sleep(3)

#     files = user_file_list[uid]
#     total_files = len(files)
#     await message.reply_text(
#         f"📂 {total_files} files detected\n\nSend /renamestart to begin renaming"
#     )

# # -------------------------------------------------------------
# # START RENAME
# # -------------------------------------------------------------
# @Client.on_message(filters.command("renamestart") & filters.private)
# async def start_rename(client, message):
#     uid = message.from_user.id
#     files = user_file_list.get(uid, [])

#     if not files:
#         return await message.reply_text("❌ No files found")

#     user_cancel_task[uid] = False
#     await message.reply_text("🚀 Rename process started...")

#     for msg in files:
#         if user_cancel_task.get(uid, False):
#             await message.reply_text("⛔ Task stopped.")
#             break
#         await process_file(client, msg)

#     await message.reply_text("✅ Your task finished")
#     user_file_list[uid].clear()
#     user_batch_task.pop(uid, None)

# # -------------------------------------------------------------
# # PROCESS SINGLE FILE   ←   FIXED: ONLY REMOVE @TAG + PREFIX/SUFFIX
# # -------------------------------------------------------------
# async def process_file(client, message):
#     uid = message.from_user.id
#     media = message.document or message.video or message.audio

#     original_name = media.file_name or f"file_{int(time.time())}"

#     # 1. Remove only Telegram tags (@channel, @username, t.me links)
#     cleaned_name = re.sub(r'(https?://)?t\.me/\S+', '', original_name, flags=re.I)
#     cleaned_name = re.sub(r'@\w+(?:[\._]\w+)*\s*', '', cleaned_name)
#     # Normalize multiple spaces (very common after tag removal)
#     cleaned_name = re.sub(r'\s{2,}', ' ', cleaned_name).strip()

#     # 2. Apply prefix & suffix (only if set)
#     user = get_user(uid)
#     new_name = cleaned_name

#     if user["prefix"]:
#         new_name = f"{user['prefix']} {new_name}"

#     if user["suffix"]:
#         new_name = f"{new_name} {user['suffix']}"

#     new_name = re.sub(r'\s{2,}', ' ', new_name).strip()

#     # Download + Upload
#     os.makedirs("downloads", exist_ok=True)
#     path = os.path.join("downloads", new_name)

#     msg = await message.reply_text("⬇️ Downloading...")

#     try:
#         path = await client.download_media(
#             message,
#             file_name=path,
#             progress=progress_for_pyrogram,
#             progress_args=("Downloading", msg, time.time())
#         )

#         duration = get_duration(path)

#         caption_tpl = await rexbots.get_caption(message.chat.id)
#         caption = caption_tpl.format(
#             filename=new_name,
#             filesize=humanbytes(media.file_size),
#             duration=duration
#         ) if caption_tpl else new_name

#         await msg.edit("⬆️ Uploading...")

#         thumb = user.get("thumb")
#         thumb_file = thumb if thumb and os.path.exists(thumb) else None

#         while True:
#             try:
#                 await client.send_document(
#                     chat_id=message.chat.id,
#                     document=path,
#                     caption=caption,
#                     thumb=thumb_file,
#                     progress=progress_for_pyrogram,
#                     progress_args=("Uploading", msg, time.time())
#                 )
#                 break
#             except FloodWait as e:
#                 await asyncio.sleep(e.value)

#     except Exception as e:
#         logger.error(f"Error processing {new_name}: {e}")
#         await msg.edit_text(f"❌ Error: {str(e)[:180]}")

#     finally:
#         await msg.delete()
#         if os.path.exists(path):
#             os.remove(path)
