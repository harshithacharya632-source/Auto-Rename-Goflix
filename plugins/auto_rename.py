import asyncio
import json
import logging
import os
import re
import shutil
from collections import defaultdict
from html import escape

import pyrogram
from pyrogram import Client, filters, StopPropagation
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait, MessageNotModified
from pyrogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message,
)

from config import Config
from helper.database import rexbots
from helper.dump import get_dump, copy_to_dump
from helper.fast_dl import fast_download
from helper.media import apply_metadata, build_caption, ffmpeg_version, load_meta, probe
from helper.tasks import MANAGER, render_panel

logger = logging.getLogger(__name__)

# -------------------------------------------------------------
# SETTINGS
# -------------------------------------------------------------
MAX_QUEUE = int(getattr(Config, "MAX_QUEUE_FILES", 20))
PARALLEL = int(getattr(Config, "MAX_PARALLEL_TASKS", 2))
GLOBAL_LIMIT = int(getattr(Config, "MAX_GLOBAL_TASKS", 6))
DL_WORKERS = int(getattr(Config, "DOWNLOAD_WORKERS", 8))
MAX_FILE_SIZE = 2 * 1024 * 1024 * 1024  # 2GB

MANAGER.configure(PARALLEL, GLOBAL_LIMIT)

DOWNLOAD_DIR = os.path.abspath("downloads")
THUMB_DIR = os.path.abspath("thumbs")

# -------------------------------------------------------------
# USER PREFIX / SUFFIX (persistent)
# -------------------------------------------------------------
DATA_FILE = "user_settings.json"


def load_users():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_users():
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(user_data, f, indent=2, ensure_ascii=False)


user_data = load_users()


def get_user(uid):
    uid = str(uid)
    if uid not in user_data:
        user_data[uid] = {"prefix": "", "suffix": "", "thumb": ""}
    return user_data[uid]


user_file_list = defaultdict(list)
detect_message = {}
detect_task = {}
_thumb_cache = {}
_thumb_locks = {}


@Client.on_message(filters.command("setprefix") & filters.private)
async def set_prefix(client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("Usage:\n/setprefix TEXT")
    get_user(message.from_user.id)["prefix"] = " ".join(message.command[1:])
    save_users()
    await message.reply_text("✅ Prefix set")


@Client.on_message(filters.command("setsuffix") & filters.private)
async def set_suffix(client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("Usage:\n/setsuffix TEXT")
    get_user(message.from_user.id)["suffix"] = " ".join(message.command[1:])
    save_users()
    await message.reply_text("✅ Suffix set")


@Client.on_message(filters.command("clear") & filters.private)
async def clear_all(client, message: Message):
    user = get_user(message.from_user.id)
    user["prefix"] = ""
    user["suffix"] = ""
    save_users()
    await message.reply_text("✅ Prefix and suffix cleared")


# -------------------------------------------------------------
# HELPERS
# -------------------------------------------------------------
async def safe_send(client, chat_id, text, **kw):
    for _ in range(3):
        try:
            return await client.send_message(chat_id, text, **kw)
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)
        except Exception as e:
            logger.warning(f"send_message failed: {e!r}")
            return None


def make_name(message, media, user):
    original = media.file_name
    if not original:
        ext = ".mp4" if message.video else ".mp3" if message.audio else ""
        original = f"file_{message.id}{ext}"

    stem, ext = os.path.splitext(original)
    if not re.fullmatch(r"\.\w{1,6}", ext):
        stem, ext = original, ""

    # only remove @tags and t.me links, keep the extension safe
    stem = re.sub(r"(https?://)?t\.me/\S+", "", stem, flags=re.I)
    stem = re.sub(r"@\w+(?:[._-]\w+)*\s*", "", stem)
    stem = re.sub(r"\s{2,}", " ", stem).strip() or f"file_{message.id}"

    if user.get("prefix"):
        stem = f"{user['prefix']} {stem}"
    if user.get("suffix"):
        stem = f"{stem} {user['suffix']}"
    stem = re.sub(r"\s{2,}", " ", stem).replace("/", "_").strip()

    name = stem + ext
    while len(name.encode("utf-8")) > 240:      # linux filename limit
        stem = stem[:-5]
        name = stem + ext
    return name


async def get_thumb(client, uid):
    """Thumbnail saved with the thumbnail plugin (file_id in DB), cached on disk."""
    try:
        fid = await rexbots.get_thumbnail(uid)
        if not fid:
            return None
        path = os.path.join(THUMB_DIR, f"{uid}.jpg")
        lock = _thumb_locks.setdefault(uid, asyncio.Lock())
        async with lock:
            if _thumb_cache.get(uid) == fid and os.path.isfile(path):
                return path
            os.makedirs(THUMB_DIR, exist_ok=True)
            out = await client.download_media(fid, file_name=path)
            _thumb_cache[uid] = fid
            return out or path
    except Exception as e:
        logger.warning(f"thumbnail unavailable: {e!r}")
        return None


def build_panel(uid):
    text, running = render_panel(MANAGER, uid, MAX_QUEUE)
    rows, row = [], []
    for i, t in enumerate(running, 1):
        row.append(InlineKeyboardButton(f"❌ Cancel Task {i}", callback_data=f"ctask_{t.id}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("♻️ Refresh", callback_data="refresh_tasks")])
    return text, InlineKeyboardMarkup(rows)


# -------------------------------------------------------------
# FILE DETECTION
# -------------------------------------------------------------
async def send_detect_message(uid):
    await asyncio.sleep(2.5)
    files = user_file_list.get(uid, [])
    if not files:
        return
    total = len(files)
    text = f"📂 {total} file{'s' if total > 1 else ''} detected\n\nSend /done to begin"
    try:
        if detect_message.get(uid):
            await detect_message[uid].edit_text(text)
        else:
            detect_message[uid] = await files[-1].reply_text(text)
    except FloodWait as e:
        await asyncio.sleep(e.value + 1)
    except Exception:
        pass


@Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
async def rename_files(client, message: Message):
    uid = message.from_user.id
    media = message.document or message.video or message.audio
    if media.file_size > MAX_FILE_SIZE:
        return await message.reply_text("⚠️ Files over 2GB are not supported.")
    if len(user_file_list[uid]) + len(MANAGER.active(uid)) >= MAX_QUEUE:
        return await message.reply_text(f"❌ Maximum {MAX_QUEUE} files in queue.")
    user_file_list[uid].append(message)
    if uid in detect_task:
        detect_task[uid].cancel()
    detect_task[uid] = asyncio.create_task(send_detect_message(uid))


# -------------------------------------------------------------
# /done  -> start queue
# -------------------------------------------------------------
@Client.on_message(filters.command(["done", "renamestart"]) & filters.private)
async def start_queue(client, message: Message):
    uid = message.from_user.id
    files = user_file_list.get(uid, [])
    if not files:
        if MANAGER.active(uid):
            return await show_panel_message(message)
        return await message.reply_text("❌ No files to rename. Send some first.")

    room = MAX_QUEUE - len(MANAGER.active(uid))
    if room <= 0:
        return await message.reply_text(f"❌ Queue is full ({MAX_QUEUE}). Wait for tasks to finish.")

    batch, rest = files[:room], files[room:]
    user_file_list[uid] = rest
    detect_message.pop(uid, None)
    if uid in detect_task:
        detect_task.pop(uid).cancel()

    name = message.from_user.first_name or "User"
    for msg in batch:
        media = msg.document or msg.video or msg.audio
        t = MANAGER.add(uid, name, msg.chat.id, msg, media.file_name or "file")
        t.aio_task = asyncio.create_task(run_task(client, t))

    if rest:
        await message.reply_text(f"⚠️ Queue limit reached. {len(rest)} file(s) are waiting, send /done again later.")
    await asyncio.sleep(2)          # let the first tasks start so the panel is not empty
    await show_panel_message(message)


@Client.on_message(filters.command("tasks") & filters.private)
async def tasks_cmd(client, message: Message):
    await show_panel_message(message)


async def show_panel_message(message: Message):
    text, kb = build_panel(message.from_user.id)
    await message.reply_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)


@Client.on_message(filters.command("clearlist") & filters.private)
async def clear_list(client, message: Message):
    uid = message.from_user.id
    user_file_list[uid] = []
    detect_message.pop(uid, None)
    if uid in detect_task:
        detect_task.pop(uid).cancel()
    for t in MANAGER.active(uid):
        t.cancel()
    await message.reply_text("🗑 File list cleared and all tasks cancelled.")


# -------------------------------------------------------------
# PANEL BUTTONS  (manual refresh only, nothing edits by itself)
# -------------------------------------------------------------
@Client.on_callback_query(filters.regex(r"^(refresh_tasks|ctask_\d+)$"), group=-1)
async def task_buttons(client, query: CallbackQuery):
    uid = query.from_user.id
    try:
        if query.data == "refresh_tasks":
            text, kb = build_panel(uid)
            try:
                await query.message.edit_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)
                await query.answer()
            except MessageNotModified:
                await query.answer("Already up to date ✅")
            except FloodWait as e:
                await query.answer(f"⏳ Too fast, wait {e.value}s", show_alert=True)
        else:
            task = MANAGER.get(uid, int(query.data.split("_", 1)[1]))
            if not task:
                await query.answer("Task already finished", show_alert=True)
            else:
                task.cancel()
                await query.answer("⛔ Task cancelled")
    except Exception as e:
        logger.warning(f"task button error: {e!r}")
    raise StopPropagation


# -------------------------------------------------------------
# ONE TASK:  Download -> Metadata -> Upload (+ dump channel)
# -------------------------------------------------------------
async def run_task(client, task):
    uid = task.user_id
    msg = task.message
    media = msg.document or msg.video or msg.audio
    work_dir = os.path.join(DOWNLOAD_DIR, f"{uid}_{task.id}")
    outcome = "failed"
    try:
        async with MANAGER.slot(uid):
            task.start()
            final_name = make_name(msg, media, get_user(uid))
            task.name = final_name
            os.makedirs(work_dir, exist_ok=True)
            path = os.path.join(work_dir, final_name)
            pyro = f"Pyrogram v{pyrogram.__version__}"

            # ---------- 1. DOWNLOAD (parallel) ----------
            task.set_stage("Download", media.file_size, f"{pyro} ({DL_WORKERS}x parallel)")
            try:
                await fast_download(client, media, path, task.add, DL_WORKERS)
            except Exception as e:
                logger.warning(f"fast download failed ({e!r}), using normal download")
                task.set_stage("Download", media.file_size, f"{pyro} (normal)")

                async def dl_progress(current, total):
                    task.update(current)

                out = await client.download_media(msg, file_name=path, progress=dl_progress)
                path = out or path

            size = os.path.getsize(path)
            info = await probe(path)

            # ---------- 2. METADATA (only if ON and file is media) ----------
            meta = await load_meta(rexbots, uid) if info["ok"] else None
            if meta:
                task.set_stage("Metadata", size, f"FFmpeg v{await ffmpeg_version()}")
                await apply_metadata(path, meta, task.update)
                size = os.path.getsize(path)

            # ---------- 3. CAPTION + THUMB ----------
            template = await rexbots.get_caption(uid)
            caption, use_html = build_caption(template, final_name, size, info)
            thumb = await get_thumb(client, uid)

            # ---------- 4. UPLOAD ----------
            task.set_stage("Upload", size, pyro)

            async def up_progress(current, total):
                task.update(current)

            sent = None
            for _ in range(6):
                try:
                    task.update(0)
                    sent = await client.send_document(
                        chat_id=task.chat_id,
                        document=path,
                        caption=caption,
                        parse_mode=ParseMode.HTML if use_html else None,
                        thumb=thumb,
                        progress=up_progress,
                    )
                    break
                except FloodWait as e:
                    logger.warning(f"FloodWait {e.value}s on upload, sleeping")
                    await asyncio.sleep(e.value + 1)
            if sent is None:
                raise RuntimeError("Upload failed (FloodWait or cancelled by Telegram)")

            # ---------- 5. DUMP CHANNEL ----------
            dump = await get_dump(rexbots, uid)
            if dump:
                err = await copy_to_dump(client, sent, dump)
                if err:
                    await safe_send(client, task.chat_id,
                                    f"⚠️ Could not copy <code>{escape(final_name)}</code> to your dump channel:\n<code>{escape(err)}</code>",
                                    parse_mode=ParseMode.HTML)
            outcome = "done"

    except asyncio.CancelledError:
        outcome = "cancelled"
    except Exception as e:
        logger.error(f"task {task.id} failed: {e!r}")
        task.error = str(e)[:150]
        await safe_send(client, task.chat_id, f"❌ <b>{escape(task.name)}</b> failed\n<code>{escape(task.error)}</code>",
                        parse_mode=ParseMode.HTML)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        stats = MANAGER.finish(task, outcome)
        if stats:
            await safe_send(
                client, task.chat_id,
                f"✅ <b>All tasks finished</b>\n\nDone: {stats['done']}   Failed: {stats['failed']}   Cancelled: {stats['cancelled']}",
                parse_mode=ParseMode.HTML)
