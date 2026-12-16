import asyncio
import glob
import logging
import os
import re
import shutil
import time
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
from helper.media import (
    apply_metadata, build_caption, ffmpeg_version, load_meta, make_thumb, probe,
)
from helper.settings import PENDING, get_settings
from helper.tasks import MANAGER, render_panel

logger = logging.getLogger(__name__)

# -------------------------------------------------------------
# SETTINGS
# -------------------------------------------------------------
MAX_QUEUE = int(getattr(Config, "MAX_QUEUE_FILES", 0))        # 0 = unlimited
PARALLEL = int(getattr(Config, "MAX_PARALLEL_TASKS", 2))
GLOBAL_LIMIT = int(getattr(Config, "MAX_GLOBAL_TASKS", 6))
DL_WORKERS = int(getattr(Config, "DOWNLOAD_WORKERS", 8))
MAX_FILE_SIZE = 2 * 1024 * 1024 * 1024  # 2GB

MANAGER.configure(PARALLEL, GLOBAL_LIMIT)

DOWNLOAD_DIR = os.path.abspath("downloads")
THUMB_DIR = os.path.abspath("thumbs")

user_file_list = defaultdict(list)
detect_message = {}
detect_task = {}
_thumb_cache = {}
_thumb_locks = {}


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


def make_name(message, media, s):
    """s = user settings: prefix, suffix, remove_words."""
    original = media.file_name
    if not original:
        ext = ".mp4" if message.video else ".mp3" if message.audio else ""
        original = f"file_{message.id}{ext}"

    stem, ext = os.path.splitext(original)
    if not re.fullmatch(r"\.\w{1,6}", ext):
        stem, ext = original, ""

    # remove t.me links, @tags and the user's remove-words (extension stays safe)
    stem = re.sub(r"(https?://)?t\.me/\S+", "", stem, flags=re.I)
    stem = re.sub(r"@\w+(?:[._-]\w+)*\s*", "", stem)
    for w in sorted(s.get("remove_words") or [], key=len, reverse=True):
        stem = re.sub(re.escape(w), "", stem, flags=re.I)
    stem = re.sub(r"\[\s*\]|\(\s*\)|\{\s*\}", "", stem)       # empty brackets left behind
    stem = re.sub(r"([ ._-])\1+", r"\1", stem)                 # repeated separators
    stem = re.sub(r"\s{2,}", " ", stem).strip(" ._-") or f"file_{message.id}"

    if s.get("prefix"):
        stem = f"{s['prefix']} {stem}"
    if s.get("suffix"):
        stem = f"{stem} {s['suffix']}"
    stem = re.sub(r"\s{2,}", " ", stem).replace("/", "_").strip()

    name = stem + ext
    while len(name.encode("utf-8")) > 240:      # linux filename limit
        stem = stem[:-5]
        name = stem + ext
    return name


def pick_kind(upload_type, info):
    """document (default) or, when the user chose 'Send As Media', video / audio."""
    if upload_type != "media" or not info["ok"]:
        return "document"
    if info["has_video"]:
        return "video"
    if info["audio"]:
        return "audio"
    return "document"


async def get_thumb(client, uid):
    """Thumbnail saved in MongoDB (file_id), resized to a valid Telegram thumb and cached on disk."""
    try:
        fid = await rexbots.get_thumbnail(uid)
        if not fid:
            return None
        out = os.path.join(THUMB_DIR, f"{uid}.jpg")
        lock = _thumb_locks.setdefault(uid, asyncio.Lock())
        async with lock:
            if _thumb_cache.get(uid) == fid and os.path.isfile(out):
                return out
            os.makedirs(THUMB_DIR, exist_ok=True)
            raw = await client.download_media(fid, file_name=os.path.join(THUMB_DIR, f"{uid}_src.jpg"))
            if not raw:
                return None
            ok = await make_thumb(raw, out)
            _thumb_cache[uid] = fid
            return out if ok else raw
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
    if MAX_QUEUE and len(user_file_list[uid]) + len(MANAGER.active(uid)) >= MAX_QUEUE:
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

    if MAX_QUEUE:
        room = MAX_QUEUE - len(MANAGER.active(uid))
        if room <= 0:
            return await message.reply_text(f"❌ Queue is full ({MAX_QUEUE}). Wait for tasks to finish.")
    else:
        room = len(files)                       # unlimited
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


@Client.on_message(filters.command("allclear") & filters.private)
async def all_clear(client, message: Message):
    """Cancels everything for this user and wipes all temporary state, so they can start fresh.
    Saved settings (prefix, suffix, thumbnail...) are kept unless the user taps the reset button."""
    uid = message.from_user.id
    tasks = MANAGER.active(uid)
    waiting = len(user_file_list.get(uid, []))

    for t in tasks:
        t.silent = True                         # no "all tasks finished" message for a manual clear
        t.cancel()
    user_file_list.pop(uid, None)
    detect_message.pop(uid, None)
    if uid in detect_task:
        detect_task.pop(uid).cancel()
    PENDING.pop(uid, None)
    _thumb_cache.pop(uid, None)

    running = [t.aio_task for t in tasks if t.aio_task]
    if running:
        await asyncio.wait(running, timeout=15)
    for d in glob.glob(os.path.join(DOWNLOAD_DIR, f"{uid}_*")):
        shutil.rmtree(d, ignore_errors=True)

    await message.reply_text(
        "🧹 <b>All clear!</b>\n\n"
        f"Cancelled tasks: <b>{len(tasks)}</b>\n"
        f"Cleared waiting files: <b>{waiting}</b>\n"
        "Temporary files deleted.\n\n"
        "You can start fresh now: send your files, then /done.\n"
        "<i>Your saved settings (prefix, suffix, thumbnail, caption...) were kept.</i>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🗑 Also reset my settings", callback_data="st:reset_ask")]]),
    )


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
            if time.time() - task.created > 600:    # waited long in a big queue: refresh the file reference
                try:
                    fresh = await client.get_messages(task.chat_id, msg.id)
                    media = fresh.document or fresh.video or fresh.audio or media
                except Exception as e:
                    logger.warning(f"could not refresh message {msg.id}: {e!r}")
            settings = await get_settings(uid)
            final_name = make_name(msg, media, settings)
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
            kind = pick_kind(settings["upload_type"], info)

            # ---------- 4. UPLOAD ----------
            task.set_stage("Upload", size, pyro)

            async def up_progress(current, total):
                task.update(current)

            common = dict(
                chat_id=task.chat_id, caption=caption,
                parse_mode=ParseMode.HTML if use_html else None,
                thumb=thumb, progress=up_progress,
            )
            sent = None
            for _ in range(6):
                try:
                    task.update(0)
                    if kind == "video":
                        sent = await client.send_video(
                            video=path, duration=info["duration"], width=info["width"],
                            height=info["height"], supports_streaming=True, **common)
                    elif kind == "audio":
                        sent = await client.send_audio(audio=path, duration=info["duration"], **common)
                    else:
                        sent = await client.send_document(document=path, **common)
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
        if stats and not task.silent:
            await safe_send(
                client, task.chat_id,
                f"✅ <b>All tasks finished</b>\n\nDone: {stats['done']}   Failed: {stats['failed']}   Cancelled: {stats['cancelled']}",
                parse_mode=ParseMode.HTML)
