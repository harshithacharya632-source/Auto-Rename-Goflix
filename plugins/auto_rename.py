import asyncio
import glob
import logging
import math
import os
import re
import shutil
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from html import escape

import pyrogram
from pyrogram import Client, filters, StopPropagation
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait, MessageIdInvalid, MessageNotModified, ChatWriteForbidden, ChatAdminRequired, ChannelPrivate, PeerIdInvalid
from pyrogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message,
)

from config import Config
from helper import task_store
from helper.database import rexbots
from helper.dump import get_dumps, copy_to_dump
from helper.fast_dl import fast_download
from helper.media import (
    apply_metadata, build_caption, load_meta, make_thumb, probe,
)
from helper.settings import PENDING, get_settings
from helper.tasks import MANAGER, fmt_size, render_panel

logger = logging.getLogger(__name__)

# -------------------------------------------------------------
# SETTINGS
# -------------------------------------------------------------
MAX_QUEUE = int(getattr(Config, "MAX_QUEUE_FILES", 0))        # 0 = unlimited
PARALLEL = int(getattr(Config, "MAX_PARALLEL_TASKS", 2))
GLOBAL_LIMIT = int(getattr(Config, "MAX_GLOBAL_TASKS", 6))
DL_WORKERS = int(getattr(Config, "DOWNLOAD_WORKERS", 16))
MAX_FILE_SIZE = 2000 * 1024 * 1024      # 2GB: Telegram's upload limit for a bot is 2000 MiB, bigger files fail at upload
RESUME_TASKS = bool(getattr(Config, "RESUME_TASKS", True))
MAX_RESUME_ATTEMPTS = int(getattr(Config, "MAX_RESUME_ATTEMPTS", 5))

MANAGER.configure(PARALLEL, GLOBAL_LIMIT)

DOWNLOAD_DIR = os.path.abspath("downloads")
THUMB_DIR = os.path.abspath("thumbs")

user_file_list = defaultdict(list)
detect_message = {}
detect_task = {}
big_files = defaultdict(list)   # files over the limit, waiting to be sent back to the user
big_last = {}                   # when the last big file of each user arrived
big_task = {}
big_sent = set()                # users whose "files detected" message must move below the files just sent back
BIG_DELETE_AFTER = 180          # seconds the files sent back stay in the chat (3 minutes), then they are deleted
_bg = set()                     # keeps background delete jobs alive until they finish
BIG_QUIET = 2.5                # seconds without a new big file before they are sent back
panel_message = {}         # last /tasks panel of each user, so it can be erased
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


async def get_peer_hash(client, uid):
    """access_hash of a user, saved with the queue so the bot can reach them again after a redeploy."""
    try:
        return getattr(await client.resolve_peer(uid), "access_hash", None)
    except Exception as e:
        logger.warning(f"could not read peer hash of {uid}: {e!r}")
        return None


async def seed_peer(client, uid, access_hash):
    """After a redeploy the session file (Pyrogram's peer cache) is gone, and a bot can not look a
    user up by id alone. Put the saved access_hash back so get_messages / send_message work."""
    if not access_hash:
        return
    try:
        await client.storage.get_peer_by_id(uid)            # already known: leave it alone
    except KeyError:
        try:
            await client.storage.update_peers([(uid, int(access_hash), "user", None, None)])
        except Exception as e:
            logger.warning(f"could not restore peer {uid}: {e!r}")
    except Exception as e:
        logger.warning(f"peer check failed for {uid}: {e!r}")


async def fetch_message(client, chat_id, msg_id, tries=3):
    """Fresh copy of a message (new file reference). None if it is gone or can not be loaded."""
    for attempt in range(tries):
        try:
            m = await client.get_messages(chat_id, msg_id)
            if m is None or m.empty or not (m.document or m.video or m.audio):
                return None
            return m
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)
        except Exception as e:
            logger.warning(f"get_messages({chat_id}, {msg_id}) try {attempt + 1}/{tries}: {e!r}")
            if attempt + 1 < tries:
                await asyncio.sleep(2 * (attempt + 1))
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


async def count_rename(uid):
    """Adds one finished file to the user's total (used by /leaderboard)."""
    try:
        await rexbots.ensure_user_exists(uid)
        await rexbots.col.update_one(
            {"_id": int(uid)},
            {"$inc": {"rename_count": 1}, "$set": {"rename_timestamp": datetime.now(timezone.utc)}},
        )
    except Exception as e:                  # a counting problem must never fail the rename
        logger.warning(f"could not count rename for {uid}: {e!r}")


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
# PANEL REFRESH
#   automatic: ONLY when a task changes stage (Download -> Metadata -> Upload -> finished)
#   manual:    the Refresh button, at most once every REFRESH_COOLDOWN seconds
# -------------------------------------------------------------
PANEL_DELAY = 0.5           # short wait first, so stage changes that happen together make ONE edit
PANEL_MIN_GAP = 3           # one user's panel is never edited more often than this (seconds)
REFRESH_COOLDOWN = 3        # seconds between two accepted clicks on the Refresh button

_panel_last_edit = {}       # uid -> when the panel was last edited
_panel_pending = {}         # uid -> the automatic refresh that is already scheduled
_refresh_clicked = {}       # uid -> when the last Refresh click was accepted
_bg_tasks = set()           # keeps the scheduled refreshes alive until they finish


def refresh_panel(uid):
    """Asks for an automatic refresh of the user's task panel. Cheap, and safe to call from
    anywhere as often as needed: calls that come close together are merged into one edit."""
    if uid not in panel_message or uid in _panel_pending:
        return
    t = asyncio.create_task(_refresh_panel_later(uid))
    _panel_pending[uid] = t
    _bg_tasks.add(t)
    t.add_done_callback(_bg_tasks.discard)


async def _refresh_panel_later(uid):
    msg = None
    try:
        wait = PANEL_MIN_GAP - (time.time() - _panel_last_edit.get(uid, 0))
        await asyncio.sleep(max(PANEL_DELAY, wait))
        _panel_pending.pop(uid, None)           # from here on, a new change can schedule the next refresh
        msg = panel_message.get(uid)
        if msg is None:
            return
        _panel_last_edit[uid] = time.time()
        text, kb = build_panel(uid)
        await msg.edit_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)
    except MessageNotModified:
        pass
    except FloodWait as e:                      # leave the panel alone until Telegram allows edits again
        _panel_last_edit[uid] = time.time() + e.value
    except MessageIdInvalid:                    # the user deleted the panel
        if panel_message.get(uid) is msg:
            panel_message.pop(uid, None)
    except Exception as e:
        logger.info(f"could not refresh the task panel: {e!r}")
    finally:
        if _panel_pending.get(uid) is asyncio.current_task():     # cancelled before it got to run
            _panel_pending.pop(uid, None)


# -------------------------------------------------------------
# FILE DETECTION
# -------------------------------------------------------------
async def send_detect_message(uid, delay=2.5):
    await asyncio.sleep(delay)
    bt = big_task.get(uid)
    if bt and not bt.done():                        # big files are being sent back: this message comes after them
        await asyncio.wait({bt})
    files = user_file_list.get(uid, [])
    if not files:
        return
    total = len(files)
    text = (
        f"📂 <b>{total} file{'s' if total > 1 else ''} detected</b>\n\n"
        + ("I will rename all these files one by one on my server.\n" if total > 1
           else "I will rename this file on my server.\n")
        + "Just send /done to start.\n\n"
        "➕ After /done you can add more files too."
    )
    try:
        if uid in big_sent and detect_message.get(uid):     # files were sent back after the old message: move it down
            try:
                await detect_message.pop(uid).delete()
            except Exception:
                pass
        big_sent.discard(uid)
        if detect_message.get(uid):
            await detect_message[uid].edit_text(text, parse_mode=ParseMode.HTML)
        else:
            detect_message[uid] = await files[-1].reply_text(text, parse_mode=ParseMode.HTML)
    except FloodWait as e:
        await asyncio.sleep(e.value + 1)
    except Exception:
        pass


async def send_one_back(client, m):
    """Sends one big file back to the user exactly as it was sent: same caption, nothing is uploaded again."""
    media = m.document or m.video or m.audio
    for _ in range(3):
        try:
            return await m.copy(m.chat.id)          # no caption given = the original caption is kept
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)
        except Exception as e:
            logger.warning(f"could not send a big file back, sending a text instead: {e!r}")
            break
    name = escape(media.file_name or "file")
    return await safe_send(client, m.chat.id, f"⚠️ <code>{name}</code>\nSize: {fmt_size(media.file_size)}",
                           parse_mode=ParseMode.HTML)


async def delete_later(client, chat_id, ids, delay):
    """Deletes the files sent back (and the note under them) after `delay` seconds."""
    try:
        await asyncio.sleep(delay)
        for i in range(0, len(ids), 100):           # Telegram deletes up to 100 messages per call
            chunk = ids[i:i + 100]
            for _ in range(3):
                try:
                    await client.delete_messages(chat_id, chunk)
                    break
                except FloodWait as e:
                    await asyncio.sleep(e.value + 1)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.warning(f"could not delete the files sent back: {e!r}")


async def send_back_big(client, uid):
    """Files above the limit can't be renamed. Once the user has stopped sending, every one of them
    goes back to the same chat with a message, then one line says how many were skipped."""
    try:
        while True:
            while time.time() - big_last.get(uid, 0) < BIG_QUIET:
                await asyncio.sleep(0.5)
            batch = big_files.pop(uid, [])
            if not batch:
                big_last.pop(uid, None)
                return
            ids = []                                # messages to delete after BIG_DELETE_AFTER seconds
            for m in batch:
                back = await send_one_back(client, m)
                if getattr(back, "id", None):
                    ids.append(back.id)
                await asyncio.sleep(0.4)            # gentle on Telegram's flood limits
            n = len(batch)
            one = n == 1
            mins = max(1, BIG_DELETE_AFTER // 60)
            note = await safe_send(
                client, batch[0].chat.id,
                "⚠️ <b>I am not able to rename 2GB+ files</b>\n"
                f"{n} file{' is' if one else 's are'} over 2GB and not added to the rename list. "
                f"I sent {'it' if one else 'them'} back above.\n\n"
                "📤 Files over 2GB are not supported here. Please use another 4GB rename bot: "
                f"forward {'it' if one else 'them'} there within "
                f"<b>{mins} minute{'' if mins == 1 else 's'}</b>. {'It' if one else 'They'} will be deleted after that.",
                parse_mode=ParseMode.HTML)
            if getattr(note, "id", None):
                ids.append(note.id)
            if ids:
                job = asyncio.create_task(delete_later(client, batch[0].chat.id, ids, BIG_DELETE_AFTER))
                _bg.add(job)
                job.add_done_callback(_bg.discard)
            big_sent.add(uid)
            if not big_files.get(uid):              # nothing new came while sending: finished
                big_last.pop(uid, None)
                if user_file_list.get(uid) and detect_message.get(uid):
                    # the old "files detected" message is now above the files sent back: post it again below them
                    if uid in detect_task:
                        detect_task[uid].cancel()
                    detect_task[uid] = asyncio.create_task(send_detect_message(uid, delay=0.5))
                return
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.warning(f"sending big files back failed: {e!r}")


@Client.on_message(filters.private & (filters.document | filters.video | filters.audio))
async def rename_files(client, message: Message):
    uid = message.from_user.id
    media = message.document or message.video or message.audio
    if media.file_size > MAX_FILE_SIZE:
        big_files[uid].append(message)
        big_last[uid] = time.time()
        task = big_task.get(uid)
        if task is None or task.done():
            big_task[uid] = asyncio.create_task(send_back_big(client, uid))
        return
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
    if uid in detect_task:
        detect_task.pop(uid).cancel()
    old = detect_message.pop(uid, None)         # the "files detected" message is not needed any more
    if old:
        try:
            await old.delete()
        except Exception as e:
            logger.info(f"could not delete the detected message: {e!r}")

    name = message.from_user.first_name or "User"

    # Save the queue BEFORE anything starts, so a restart at any moment can pick it up again.
    access_hash = await get_peer_hash(client, uid)
    base = time.time_ns()
    await task_store.save_many([
        {
            "_id": task_store.make_key(msg.chat.id, msg.id),
            "user_id": uid, "user_name": name, "chat_id": msg.chat.id, "msg_id": msg.id,
            "name": (msg.document or msg.video or msg.audio).file_name or "file",
            "seq": base + i, "access_hash": access_hash, "attempts": 0, "running": False,
        }
        for i, msg in enumerate(batch)
    ])

    for msg in batch:
        media = msg.document or msg.video or msg.audio
        t = MANAGER.add(uid, name, msg.chat.id, msg, media.file_name or "file")
        t.aio_task = asyncio.create_task(run_task(client, t))
    await task_store.save_stats(uid, MANAGER.stats.get(uid))

    if rest:
        await message.reply_text(f"⚠️ Queue limit reached. {len(rest)} file(s) are waiting, send /done again later.")
    await asyncio.sleep(2)          # let the first tasks start so the panel is not empty
    await show_panel_message(message)


@Client.on_message(filters.command("tasks") & filters.private)
async def tasks_cmd(client, message: Message):
    await show_panel_message(message)


async def show_panel_message(message: Message):
    uid = message.from_user.id
    old = panel_message.pop(uid, None)
    if old:
        try:
            await old.delete()
        except Exception as e:
            logger.info(f"could not delete the old task panel: {e!r}")
    text, kb = build_panel(uid)
    panel_message[uid] = await message.reply_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)


@Client.on_message(filters.command("clearlist") & filters.private)
async def clear_list(client, message: Message):
    uid = message.from_user.id
    user_file_list[uid] = []
    detect_message.pop(uid, None)
    if uid in detect_task:
        detect_task.pop(uid).cancel()
    big_files.pop(uid, None)
    big_last.pop(uid, None)
    if uid in big_task:
        big_task.pop(uid).cancel()
    big_sent.discard(uid)
    for t in MANAGER.active(uid):
        t.cancel()
    await task_store.remove_user(uid)           # the user asked for this, so it must not come back after a restart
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
    big_files.pop(uid, None)
    big_last.pop(uid, None)
    if uid in big_task:
        big_task.pop(uid).cancel()
    big_sent.discard(uid)
    PENDING.pop(uid, None)
    _thumb_cache.pop(uid, None)

    await task_store.remove_user(uid)           # the user asked for this, so it must not come back after a restart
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
# PANEL BUTTONS  (Refresh has a cooldown; the panel also refreshes itself on every stage change)
# -------------------------------------------------------------
async def _answer(query, text=None):
    """A late or failed popup must never stop the real work of a button."""
    try:
        await query.answer(text)
    except Exception as e:
        logger.info(f"button popup not sent: {e!r}")


@Client.on_callback_query(filters.regex(r"^(refresh_tasks|ctask_\d+)$"), group=-1)
async def task_buttons(client, query: CallbackQuery):
    uid = query.from_user.id
    try:
        if query.data == "refresh_tasks":
            wait = REFRESH_COOLDOWN - (time.time() - _refresh_clicked.get(uid, 0))
            if wait > 0:
                # a small popup, not a chat message, so nothing piles up when someone taps fast
                await _answer(query, f"⏳ Don't spam! Wait {math.ceil(wait)}s and try again.")
            else:
                _refresh_clicked[uid] = time.time()
                # answer the tap FIRST: the button reacts at once, the list is redrawn after it
                await _answer(query, "♻️ Refreshing...")
                text, kb = build_panel(uid)
                try:
                    await query.message.edit_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)
                    _panel_last_edit[uid] = time.time()
                except MessageNotModified:
                    pass
                except FloodWait as e:
                    _panel_last_edit[uid] = time.time() + e.value
        else:
            task = MANAGER.get(uid, int(query.data.split("_", 1)[1]))
            if not task:
                await _answer(query, "Task already finished")
            else:
                task.cancel()
                await _answer(query, "⛔ Task cancelled")
                await task_store.remove(task.key)
    except Exception:
        logger.warning("task button error", exc_info=True)     # full details, to find the cause
    raise StopPropagation


# -------------------------------------------------------------
# DOWNLOAD that never hands back a half-finished file
# -------------------------------------------------------------
DL_ATTEMPTS = int(getattr(Config, "DOWNLOAD_ATTEMPTS", 5))      # fast downloads (each one resumes the last)
DL_FALLBACK_ATTEMPTS = 3                                         # normal single-stream downloads


def _media_of(m):
    return m.document or m.video or m.audio


def _remove_partial(path):
    for f in (path, path + ".parts", path + ".parts.tmp", path + ".temp"):
        try:
            os.remove(f)
        except OSError:
            pass


async def download_file(client, task, msg, media, path, pyro):
    """
    Download one file and return the path of a COMPLETE copy, or raise.

    1. The fast parallel download, tried up to DL_ATTEMPTS times. It is resumable: blocks that
       are already on disk are kept, so every retry only fetches what is still missing instead
       of starting a 2 GB file again. Between tries the message is reloaded, which also gives
       a fresh file reference in case the old one expired.
    2. Only if that keeps failing: Pyrogram's normal download. It starts from zero, so the
       half-filled file of step 1 is deleted first. It is never trusted: the size on disk must
       match what Telegram says, and a download that returned nothing counts as a failure.
    """
    size = int(media.file_size or 0)

    # ---------- 1. fast parallel download ----------
    for attempt in range(1, DL_ATTEMPTS + 1):
        task.update(0)                  # fast_download counts the blocks it already has again
        try:
            await fast_download(client, media, path, task.add, DL_WORKERS)
            return path
        except ValueError as e:         # e.g. unknown file size: trying again will not change that
            logger.warning(f"fast download not possible ({e!r}), using normal download")
            break
        except Exception as e:
            logger.warning(f"fast download attempt {attempt}/{DL_ATTEMPTS} failed: {e!r}")
        if attempt < DL_ATTEMPTS:
            await asyncio.sleep(min(5 * attempt, 30))
            fresh = await fetch_message(client, task.chat_id, task.msg_id, tries=1)
            if fresh is not None:
                msg, media = fresh, _media_of(fresh)

    # ---------- 2. last resort: the normal download ----------
    task.set_stage("Download", size, f"{pyro} (normal)")

    async def dl_progress(current, total):
        task.update(current)

    got = 0
    for attempt in range(1, DL_FALLBACK_ATTEMPTS + 1):
        _remove_partial(path)           # never reuse the pre-allocated file of the fast attempt
        task.update(0)
        out = None
        try:
            out = await client.download_media(msg, file_name=path, progress=dl_progress)
        except Exception as e:
            logger.warning(f"normal download attempt {attempt}/{DL_FALLBACK_ATTEMPTS} failed: {e!r}")
        got = os.path.getsize(out) if out and os.path.isfile(out) else 0
        if got > 0 and (not size or got == size):
            return out
        logger.warning(f"normal download attempt {attempt}/{DL_FALLBACK_ATTEMPTS} incomplete: {got}/{size} bytes")
        if attempt < DL_FALLBACK_ATTEMPTS:
            await asyncio.sleep(5 * attempt)
            fresh = await fetch_message(client, task.chat_id, task.msg_id, tries=1)
            if fresh is not None:
                msg = fresh

    _remove_partial(path)
    raise IOError(f"incomplete download ({got}/{size} bytes) after several tries, please send the file again")


# -------------------------------------------------------------
# ONE TASK:  Download -> Metadata -> Upload (+ dump channel)
# -------------------------------------------------------------
async def run_task(client, task):
    uid = task.user_id
    # Same folder name before and after a restart, so a half-finished download can be continued.
    work_dir = os.path.join(DOWNLOAD_DIR, f"{uid}_{task.msg_id}")
    # Stays "interrupted" when the bot is stopped or restarted: the task is then kept in
    # MongoDB and continues on the next start. Only a finish, a real failure, or the USER
    # cancelling it removes the task.
    outcome = "interrupted"
    try:
        async with MANAGER.slot(uid):
            task.start()
            if MANAGER.shutting_down:       # a slot freed up while the bot is stopping: do not start new work
                return
            await task_store.mark_running(task.key)
            msg = task.message
            # restored after a restart, or waited long in a big queue: get a fresh file reference
            if msg is None or time.time() - task.created > 600:
                fresh = await fetch_message(client, task.chat_id, task.msg_id, tries=3 if msg is None else 1)
                if fresh is not None:
                    msg = fresh
            if msg is None:
                raise RuntimeError("the original file message was deleted or can't be loaded")
            media = msg.document or msg.video or msg.audio
            if media is None:
                raise RuntimeError("the original message has no file any more")
            settings = await get_settings(uid)
            final_name = make_name(msg, media, settings)
            task.name = final_name
            os.makedirs(work_dir, exist_ok=True)
            path = os.path.join(work_dir, final_name)
            pyro = f"Pyrogram v{pyrogram.__version__}"

            # ---------- 1. DOWNLOAD (parallel, retried, always verified) ----------
            task.set_stage("Download", media.file_size, f"{pyro} ({DL_WORKERS}x parallel)")
            refresh_panel(uid)
            path = await download_file(client, task, msg, media, path, pyro)

            size = os.path.getsize(path)
            info = await probe(path)

            # ---------- 2. METADATA (only if ON and file is media) ----------
            meta = await load_meta(rexbots, uid) if info["ok"] else None
            if not info["ok"]:
                task.meta_status = "Skipped (not a media file)"
            elif not meta:
                task.meta_status = "Off"
            elif not any(meta.values()):
                task.meta_status = "ON, but all fields are empty"
            else:
                task.set_stage("Metadata", size, "FFmpeg")
                refresh_panel(uid)

                def meta_engine(name):
                    task.engine = task.meta_engine = name

                def meta_progress(written, total=size):
                    # output size can differ a bit from the input: hold at 99% until it really finished
                    task.update(min(written, int(total * 0.99)))

                added = await apply_metadata(path, meta, meta_progress, info, meta_engine)
                task.meta_time = time.time() - task.stage_start
                if added:
                    task.update(size)
                task.meta_status = "✅ Added" if added else "⚠️ Failed, file sent without it"
                size = os.path.getsize(path)
                task.meta_size = size

            # ---------- 3. CAPTION + THUMB ----------
            template = await rexbots.get_caption(uid)
            caption, use_html = build_caption(template, final_name, size, info)
            thumb = await get_thumb(client, uid)
            kind = pick_kind(settings["upload_type"], info)

            # ---------- 4. UPLOAD ----------
            task.set_stage("Upload", size, pyro)
            refresh_panel(uid)

            async def up_progress(current, total):
                task.update(current)

            # ---------- DUMP CHANNELS: if set, files go there, not to the bot PM ----------
            async def dump_failed(dump_id, error):
                await safe_send(client, task.chat_id,
                                f"⚠️ Could not send <code>{escape(final_name)}</code> to channel "
                                f"<code>{dump_id}</code>\n<code>{escape(str(error)[:120])}</code>",
                                parse_mode=ParseMode.HTML)

            targets = []
            for dump_id in await get_dumps(rexbots, uid):
                try:
                    await client.get_chat(dump_id)      # also re-caches the channel after a restart
                    targets.append(dump_id)
                except Exception as e:
                    await dump_failed(dump_id, e)

            common = dict(
                caption=caption,
                parse_mode=ParseMode.HTML if use_html else None,
                thumb=thumb, progress=up_progress,
            )

            async def upload(target):
                for _ in range(6):
                    try:
                        task.update(0)
                        if kind == "video":
                            return await client.send_video(
                                chat_id=target, video=path, duration=info["duration"], width=info["width"],
                                height=info["height"], supports_streaming=True, **common)
                        if kind == "audio":
                            return await client.send_audio(
                                chat_id=target, audio=path, duration=info["duration"], **common)
                        return await client.send_document(chat_id=target, document=path, **common)
                    except FloodWait as e:
                        logger.warning(f"FloodWait {e.value}s on upload, sleeping")
                        await asyncio.sleep(e.value + 1)
                return None

            # Upload once, to the first channel that accepts it. The bot PM is used only if none does.
            sent, used = None, None
            for target in targets:
                try:
                    sent, used = await upload(target), target
                    break
                except (ChatWriteForbidden, ChatAdminRequired, ChannelPrivate, PeerIdInvalid) as e:
                    await dump_failed(target, e)
            if used is None:
                sent = await upload(task.chat_id)
            if sent is None:
                raise RuntimeError("Upload failed (FloodWait or cancelled by Telegram)")

            # The other channels get a copy: no second upload, so it is fast.
            if used is not None:
                for dump_id in targets[targets.index(used) + 1:]:
                    err = await copy_to_dump(client, sent, dump_id)
                    if err:
                        await dump_failed(dump_id, err)
            outcome = "done"
            await count_rename(uid)

    except asyncio.CancelledError:
        # cancel() is only called by user actions; anything else is the bot shutting down
        outcome = "cancelled" if task.user_cancelled else "interrupted"
    except Exception as e:
        if MANAGER.shutting_down:
            outcome = "interrupted"         # connection closed by the shutdown, not a real failure
        else:
            outcome = "failed"
            logger.error(f"task {task.id} failed: {e!r}")
            task.error = str(e)[:150]
            await safe_send(client, task.chat_id, f"❌ <b>{escape(task.name)}</b> failed\n<code>{escape(task.error)}</code>",
                            parse_mode=ParseMode.HTML)
    finally:
        if outcome == "interrupted":
            # keep the MongoDB record AND the partial download: the task continues after the restart
            logger.info(f"task {task.key} interrupted by shutdown, kept for resume")
        else:
            shutil.rmtree(work_dir, ignore_errors=True)
            await task_store.remove(task.key)
            stats = MANAGER.finish(task, outcome)
            refresh_panel(uid)                  # the finished task leaves the panel, the next one shows up
            if stats:
                await task_store.clear_stats(uid)
            else:
                await task_store.save_stats(uid, MANAGER.stats.get(uid))
            if stats and not task.silent:
                await safe_send(
                    client, task.chat_id,
                    f"✅ <b>All tasks finished</b>\n\nDone: {stats['done']}   Failed: {stats['failed']}   Cancelled: {stats['cancelled']}",
                    parse_mode=ParseMode.HTML)


# -------------------------------------------------------------
# RESUME AFTER A RESTART / REDEPLOY
# -------------------------------------------------------------
async def resume_tasks(client):
    """Called once when the bot starts: queue again everything the last run did not finish,
    in the original order. Nothing is stopped except by the user's own commands."""
    try:
        await _resume_tasks(client)
    except Exception:
        logger.exception("resuming saved tasks failed")


async def _resume_tasks(client):
    if not RESUME_TASKS:
        return
    docs = await task_store.load_all()
    if docs is None:                    # database not readable: change nothing, delete nothing
        return

    keep, dropped = [], []
    for d in docs:
        # only a task that was RUNNING when the bot died counts as an attempt (queued ones are innocent)
        d["attempts"] = int(d.get("attempts", 0)) + (1 if d.get("running") else 0)
        (dropped if d["attempts"] > MAX_RESUME_ATTEMPTS else keep).append(d)
    await task_store.count_attempt([d["_id"] for d in keep if d.get("running")])
    for d in dropped:
        await task_store.remove(d["_id"])

    # delete leftover folders that belong to no saved task (keeps the disk from filling up)
    valid = {f"{d['user_id']}_{d['msg_id']}" for d in keep}
    if os.path.isdir(DOWNLOAD_DIR):
        for entry in os.listdir(DOWNLOAD_DIR):
            if entry not in valid:
                shutil.rmtree(os.path.join(DOWNLOAD_DIR, entry), ignore_errors=True)

    saved_stats = await task_store.load_stats()
    by_user = {}
    for d in keep:
        by_user.setdefault(d["user_id"], []).append(d)

    for uid, items in by_user.items():
        await seed_peer(client, uid, next((d.get("access_hash") for d in items if d.get("access_hash")), None))
        st = Counter(saved_stats.get(uid) or {})
        st["total"] = max(st["total"], len(items))
        MANAGER.stats[uid] = st
        for d in items:                                   # already sorted by "seq"
            t = MANAGER.restore(uid, d.get("user_name") or "User", d["chat_id"], d["msg_id"], d.get("name") or "file")
            t.aio_task = asyncio.create_task(run_task(client, t))

    total = sum(len(v) for v in by_user.values())
    if total or dropped:
        logger.info(f"resumed {total} task(s) for {len(by_user)} user(s), dropped {len(dropped)}")

    for uid, items in by_user.items():
        await safe_send(
            client, uid,
            f"♻️ <b>Bot restarted</b>\n\nYour {len(items)} unfinished file{'s' if len(items) > 1 else ''} "
            "will continue from where they stopped.\nSend /tasks to see the progress.",
            parse_mode=ParseMode.HTML)
        await asyncio.sleep(0.1)

    gone = {}
    for d in dropped:
        gone.setdefault(d["user_id"], []).append(d.get("name") or "file")
    for uid, names in gone.items():
        shown = "\n".join(f"• <code>{escape(n[:60])}</code>" for n in names[:5])
        more = f"\n…and {len(names) - 5} more" if len(names) > 5 else ""
        await safe_send(
            client, uid,
            f"⚠️ <b>{len(names)} task(s) were dropped</b>: they were running every time the bot "
            f"crashed ({MAX_RESUME_ATTEMPTS + 1} times).\n{shown}{more}\n\nPlease send them again.",
            parse_mode=ParseMode.HTML)
        await asyncio.sleep(0.1)
