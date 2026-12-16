import asyncio
import logging
import re
import time
from html import escape

from pyrogram import Client, filters, StopPropagation
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait, MessageNotModified
from pyrogram.types import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb

from helper.database import rexbots
from helper.dump import get_dumps, del_dump, connect_dump
from helper.settings import (
    MAX_WORDS, PENDING, add_words, clear_words, db_set_field, del_word, get_settings, reset_user, save_settings,
)

logger = logging.getLogger(__name__)
HTML = ParseMode.HTML

PENDING_TTL = 180

ASK = {
    "prefix": "✏️ Send the <b>prefix</b> now.\nExample: <code>[GOFLIX]</code>\n\n/cancel to stop.",
    "suffix": "✏️ Send the <b>suffix</b> now.\nExample: <code>GOFLIX</code>\nIt is added before the extension.\n\n/cancel to stop.",
    "words": ("✏️ Send the words to remove from file names.\nSeparate with commas.\n"
              "Example: <code>www.site.com, 1TamilMV, [HDHub]</code>\n\n/cancel to stop."),
    "caption": ("✏️ Send your new caption now.\n\nVariables: <code>{filename}</code> <code>{filesize}</code> "
                "<code>{duration}</code> <code>{audio}</code> <code>{subtitle}</code>\n\n/cancel to stop."),
    "dump": ("✏️ Send your channel ID (like <code>-1001234567890</code>) or @username.\n"
             "Add me to that channel as admin with permission to post first.\n\n/cancel to stop."),
}


def short(text, n=40):
    text = str(text)
    return text if len(text) <= n else text[:n] + "…"


async def meta_on(uid):
    try:
        return str(await rexbots.get_metadata(uid)).lower() in ("on", "true", "1")
    except Exception:
        return False


# -------------------------------------------------------------
# PANELS  (each returns text, keyboard)
# -------------------------------------------------------------
async def main_panel(uid, name):
    s = await get_settings(uid)
    thumb = bool(await rexbots.get_thumbnail(uid))
    dumps = await get_dumps(rexbots, uid)
    cap = await rexbots.get_caption(uid)
    media = s["upload_type"] == "media"
    n = len(s["remove_words"])

    text = (
        f"⚙️ <b>Settings for {escape(name or 'User')}</b>\n\n"
        f"Upload Type is <b>{'MEDIA' if media else 'DOCUMENT'}</b>\n"
        f"Prefix is <b>{escape(short(s['prefix'])) if s['prefix'] else 'None'}</b>\n"
        f"Suffix is <b>{escape(short(s['suffix'])) if s['suffix'] else 'None'}</b>\n"
        f"Remove Words is <b>{n} word{'s' if n != 1 else ''}</b>\n"
        f"Metadata is <b>{'ON' if await meta_on(uid) else 'OFF'}</b>\n"
        f"Thumbnail is <b>{'Set' if thumb else 'Not set'}</b>\n"
        f"Upload Chats: <b>{len(dumps) or 'None'}</b>\n"
        f"Caption is <code>{escape(short(cap, 60)) if cap else 'Default (name, size, audio, subtitle)'}</code>\n\n"
        "<i>All settings are saved and stay after restarts.</i>"
    )
    kb = Kb([
        [Btn("📄 Send As Document" if media else "🎬 Send As Media", callback_data="st:type")],
        [Btn(("✅ " if thumb else "") + "Thumbnail", callback_data="st:thumb"),
         Btn("Metadata", callback_data="st:meta")],
        [Btn(("✅ " if s["prefix"] else "") + "Prefix", callback_data="st:prefix"),
         Btn(("✅ " if s["suffix"] else "") + "Suffix", callback_data="st:suffix")],
        [Btn(("✅ " if n else "") + "Remove Words", callback_data="st:words"),
         Btn(("✅ " if cap else "") + "Caption", callback_data="st:caption")],
        [Btn(f"✅ {len(dumps)} Chat(s) Set" if dumps else "Upload Chat", callback_data="st:dump")],
        [Btn("Back", callback_data="help"), Btn("Close", callback_data="st:close")],
    ])
    return text, kb


def _nav(extra=None):
    rows = [list(r) for r in (extra or [])]
    rows.append([Btn("Back", callback_data="st:main"), Btn("Close", callback_data="st:close")])
    return Kb(rows)


async def thumb_panel(uid, name):
    has = bool(await rexbots.get_thumbnail(uid))
    text = (
        "🖼 <b>Thumbnail</b>\n\n"
        f"Status: <b>{'Saved ✅' if has else 'Not set ❌'}</b>\n\n"
        "Send me any <b>photo</b> and I will save it as your thumbnail.\n"
        "It is stored in the database, so it stays after restarts."
    )
    extra = [[Btn("👁 View", callback_data="st:thumb_view"), Btn("🗑 Delete", callback_data="st:thumb_del")]] if has else []
    return text, _nav(extra)


async def meta_panel(uid, name):
    getters = (("Title", rexbots.get_title), ("Author", rexbots.get_author), ("Artist", rexbots.get_artist),
               ("Video", rexbots.get_video), ("Audio", rexbots.get_audio), ("Subtitle", rexbots.get_subtitle),
               ("Encoded By", rexbots.get_encoded_by), ("Custom Tag", rexbots.get_custom_tag))
    # read everything at once instead of one by one
    on, *found = await asyncio.gather(meta_on(uid), *(g(uid) for _, g in getters), return_exceptions=True)
    vals = []
    for (label, _), v in zip(getters, found):
        if isinstance(v, Exception):
            v = None
        vals.append(f"{label}: <code>{escape(short(v, 40)) if v else 'Not set'}</code>")
    text = (
        f"🏷 <b>Metadata is {'ON' if on else 'OFF'}</b>\n\n" + "\n".join(vals) + "\n\n"
        "Change values with: /settitle /setauthor /setartist /setvideo /setaudio "
        "/setsubtitle /setencoded_by /setcustom_tag"
    )
    kb = _nav([[Btn("Turn OFF" if on else "Turn ON", callback_data="st:meta_off" if on else "st:meta_on")]])
    return text, kb


async def prefix_panel(uid, name):
    return await _text_panel(uid, "prefix", "Prefix", "added at the start of every file name")


async def suffix_panel(uid, name):
    return await _text_panel(uid, "suffix", "Suffix", "added at the end of every file name, before the extension")


async def _text_panel(uid, field, label, desc):
    val = (await get_settings(uid))[field]
    text = f"➕ <b>{label}</b>\n\nCurrent: <code>{escape(val) if val else 'None'}</code>\n\nIt is {desc}."
    row = [Btn("✏️ Change" if val else "✏️ Set", callback_data=f"st:ask_{field}")]
    if val:
        row.append(Btn("🗑 Remove", callback_data=f"st:clr_{field}"))
    return text, _nav([row])


async def words_panel(uid, name):
    words = (await get_settings(uid))["remove_words"]
    listing = "\n".join(f"{i}. <code>{escape(w)}</code>" for i, w in enumerate(words, 1)) or "None yet"
    text = (
        "🧹 <b>Remove Words</b>\n\n"
        f"{listing}\n\n"
        "These words are deleted from every file name (any letter case).\n"
        f"Tap a word below to remove it. Up to {MAX_WORDS} words."
    )
    rows, row = [], []
    for i, w in enumerate(words[:20]):
        row.append(Btn(f"✖ {short(w, 16)}", callback_data=f"st:dw:{i + 1}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    ctl = [Btn("➕ Add Words", callback_data="st:ask_words")]
    if words:
        ctl.append(Btn("🗑 Clear All", callback_data="st:clr_words"))
    rows.append(ctl)
    return text, _nav(rows)


async def caption_panel(uid, name):
    cap = await rexbots.get_caption(uid)
    text = (
        "💬 <b>Caption</b>\n\n"
        f"Current: <code>{escape(short(cap, 300)) if cap else 'Default (name, size, audio, subtitle)'}</code>\n\n"
        "Variables:\n<code>{filename}</code> <code>{filesize}</code> <code>{duration}</code> "
        "<code>{audio}</code> <code>{subtitle}</code>"
    )
    row = [Btn("✏️ Change" if cap else "✏️ Set", callback_data="st:ask_caption")]
    if cap:
        row.append(Btn("🗑 Delete", callback_data="st:del_caption"))
    return text, _nav([row])


async def dump_panel(uid, name, client=None):
    dumps = await get_dumps(rexbots, uid)
    lines, rows = [], []
    for i, cid in enumerate(dumps, 1):
        title = str(cid)
        if client:
            try:
                title = (await client.get_chat(cid)).title or title
            except Exception:
                title = "unknown (is the bot still admin?)"
        lines.append(f"{i}. <b>{escape(title)}</b> <code>{cid}</code>")
        rows.append([Btn(f"🗑 Remove {i}. {short(title, 25)}", callback_data=f"st:del_dump:{cid}")])
    current = "\n".join(lines) or "<b>None</b>"
    text = (
        "📤 <b>Upload Chats (Dump Channels)</b>\n\n"
        f"{current}\n\n"
        "Every renamed file is sent to all these channels, not to the bot PM.\n"
        "Add me to a channel as admin (post permission) first."
    )
    rows.append([Btn("➕ Add Chat", callback_data="st:ask_dump")])
    if len(dumps) > 1:
        rows.append([Btn("🗑 Remove All", callback_data="st:del_dump")])
    return text, _nav(rows)


async def rename_panel(uid, name):
    """What the 'Auto Rename Format' button in the help menu shows."""
    s = await get_settings(uid)
    words = ", ".join(s["remove_words"]) or "None"
    text = (
        "✏️ <b>File Rename Settings</b>\n\n"
        f"Prefix: <code>{escape(s['prefix']) if s['prefix'] else 'None'}</code>\n"
        f"Suffix: <code>{escape(s['suffix']) if s['suffix'] else 'None'}</code>\n"
        f"Remove words: <code>{escape(short(words, 120))}</code>\n\n"
        "<b>How to rename</b>\n1. Send me your files\n2. Send /done\n\n"
        "I delete @tags, t.me links and your remove-words from the name, then add the prefix at the "
        "start and the suffix before the extension."
    )
    kb = Kb([
        [Btn("➕ Prefix", callback_data="st:prefix"), Btn("➕ Suffix", callback_data="st:suffix")],
        [Btn("🧹 Remove Words", callback_data="st:words")],
        [Btn("⚙️ All Settings", callback_data="st:main")],
        [Btn("Close", callback_data="st:close"), Btn("Back", callback_data="help")],
    ])
    return text, kb


PANELS = {
    "main": main_panel, "thumb": thumb_panel, "meta": meta_panel, "prefix": prefix_panel,
    "suffix": suffix_panel, "words": words_panel, "caption": caption_panel, "dump": dump_panel,
}


async def render(kind, client, uid, name):
    if kind == "dump":
        return await dump_panel(uid, name, client)
    return await PANELS[kind](uid, name)


async def safe_edit(client, chat_id, msg_id, text, kb):
    for _ in range(2):
        try:
            await client.edit_message_text(chat_id, msg_id, text, reply_markup=kb, parse_mode=HTML,
                                           disable_web_page_preview=True)
            return
        except MessageNotModified:
            return
        except FloodWait as e:
            await asyncio.sleep(min(e.value + 1, 10))
        except Exception as e:
            logger.warning(f"panel edit failed: {e!r}")
            return


# -------------------------------------------------------------
# /settings and rename commands
# -------------------------------------------------------------
@Client.on_message(filters.private & filters.command("settings"))
async def settings_cmd(client, message):
    uid = message.from_user.id
    try:
        await rexbots.ensure_user_exists(uid, message.from_user.username)
    except Exception as e:
        logger.warning(f"ensure_user_exists failed: {e!r}")
    text, kb = await main_panel(uid, message.from_user.first_name)
    await message.reply_text(text, reply_markup=kb, parse_mode=HTML, disable_web_page_preview=True)


async def _save_reply(message, coro, ok_text):
    try:
        await coro
        await message.reply_text(ok_text, parse_mode=HTML)
    except Exception as e:
        logger.error(f"settings save failed: {e!r}")
        await message.reply_text(f"❌ Could not save to the database:\n<code>{escape(str(e)[:150])}</code>", parse_mode=HTML)


@Client.on_message(filters.private & filters.command("setprefix"))
async def set_prefix(client, message):
    if len(message.command) < 2:
        return await message.reply_text("Usage:\n/setprefix TEXT")
    val = message.text.split(None, 1)[1].strip()[:100]
    await _save_reply(message, save_settings(message.from_user.id, prefix=val), "✅ Prefix saved")


@Client.on_message(filters.private & filters.command("setsuffix"))
async def set_suffix(client, message):
    if len(message.command) < 2:
        return await message.reply_text("Usage:\n/setsuffix TEXT")
    val = message.text.split(None, 1)[1].strip()[:100]
    await _save_reply(message, save_settings(message.from_user.id, suffix=val), "✅ Suffix saved")


@Client.on_message(filters.private & filters.command("clear"))
async def clear_all(client, message):
    await _save_reply(message, save_settings(message.from_user.id, prefix="", suffix=""),
                      "✅ Prefix and suffix cleared")


def split_words(text):
    parts = re.split(r"[,\n]", text) if ("," in text or "\n" in text) else text.split()
    return [w.strip()[:60] for w in parts if w.strip()]


@Client.on_message(filters.private & filters.command(["removeword", "addword"]))
async def remove_word_cmd(client, message):
    if len(message.command) < 2:
        return await message.reply_text(
            "Usage:\n<code>/removeword word1, word2</code>\n\nThese words are deleted from every file name.\n"
            "/words to see the list, /delword WORD to delete one.", parse_mode=HTML)
    words = split_words(message.text.split(None, 1)[1])
    try:
        cur = await add_words(message.from_user.id, words)
        await message.reply_text(f"✅ Saved. Remove list now has <b>{len(cur)}</b> word(s).\n/words to view it.", parse_mode=HTML)
    except Exception as e:
        await message.reply_text(f"❌ Could not save to the database:\n<code>{escape(str(e)[:150])}</code>", parse_mode=HTML)


@Client.on_message(filters.private & filters.command("words"))
async def words_cmd(client, message):
    text, kb = await words_panel(message.from_user.id, "")
    await message.reply_text(text, reply_markup=kb, parse_mode=HTML)


@Client.on_message(filters.private & filters.command("delword"))
async def del_word_cmd(client, message):
    if len(message.command) < 2:
        return await message.reply_text("Usage:\n/delword WORD  or  /delword NUMBER (from /words)")
    try:
        removed = await del_word(message.from_user.id, message.text.split(None, 1)[1].strip())
        await message.reply_text(f"🗑 Removed <code>{escape(removed)}</code>" if removed else "❌ Word not found. Check /words",
                                 parse_mode=HTML)
    except Exception as e:
        await message.reply_text(f"❌ Could not save to the database:\n<code>{escape(str(e)[:150])}</code>", parse_mode=HTML)


@Client.on_message(filters.private & filters.command("clearwords"))
async def clear_words_cmd(client, message):
    await _save_reply(message, clear_words(message.from_user.id), "🗑 Remove-words list cleared")


# -------------------------------------------------------------
# THUMBNAIL: send a photo -> saved in MongoDB
# -------------------------------------------------------------
@Client.on_message(filters.private & filters.photo, group=-1)
async def save_thumbnail(client, message):
    uid = message.from_user.id
    try:
        if await rexbots.is_banned(uid):
            raise StopPropagation
    except StopPropagation:
        raise
    except Exception:
        pass
    try:
        await db_set_field(uid, "file_id", message.photo.file_id, message.from_user.username)
        await message.reply_text(
            "✅ <b>Thumbnail saved.</b>\nIt will be used on every file I send you and stays after restarts.",
            parse_mode=HTML,
            reply_markup=Kb([[Btn("👁 View", callback_data="st:thumb_view"), Btn("🗑 Delete", callback_data="st:thumb_del")]]),
        )
    except Exception as e:
        logger.error(f"thumbnail save failed: {e!r}")
        await message.reply_text(f"❌ Could not save the thumbnail:\n<code>{escape(str(e)[:150])}</code>", parse_mode=HTML)
    raise StopPropagation


# -------------------------------------------------------------
# TEXT INPUT after tapping Set / Change
# -------------------------------------------------------------
async def _is_pending(_, __, m):
    p = PENDING.get(m.from_user.id) if m.from_user else None
    if p and time.time() - p["ts"] > PENDING_TTL:
        PENDING.pop(m.from_user.id, None)
        return False
    return bool(p)


pending = filters.create(_is_pending)


@Client.on_message(filters.private & filters.text & pending, group=-2)
async def got_input(client, message):
    uid = message.from_user.id
    text = message.text.strip()
    p = PENDING.pop(uid, None)
    if not p:
        return
    name = message.from_user.first_name

    if text.startswith("/"):
        if text.split()[0].lower().split("@")[0] == "/cancel":
            ptext, pkb = await render(p["kind"], client, uid, name)
            await safe_edit(client, p["chat_id"], p["msg_id"], ptext + "\n\n↩️ Cancelled", pkb)
            raise StopPropagation
        return          # any other command: drop the waiting state and let the command run

    kind, note = p["kind"], ""
    try:
        if kind == "prefix":
            await save_settings(uid, prefix=text[:100])
            note = "✅ Prefix saved"
        elif kind == "suffix":
            await save_settings(uid, suffix=text[:100])
            note = "✅ Suffix saved"
        elif kind == "words":
            cur = await add_words(uid, split_words(text))
            note = f"✅ Saved ({len(cur)} words in list)"
        elif kind == "caption":
            await db_set_field(uid, "caption", text[:1000], message.from_user.username)
            note = "✅ Caption saved"
        elif kind == "dump":
            ok, note = await connect_dump(client, rexbots, uid, text)
    except Exception as e:
        logger.error(f"input save failed: {e!r}")
        note = f"❌ Could not save to the database: <code>{escape(str(e)[:120])}</code>"

    try:
        await message.delete()
    except Exception:
        pass
    ptext, pkb = await render(kind, client, uid, name)
    await safe_edit(client, p["chat_id"], p["msg_id"], f"{ptext}\n\n{note}", pkb)
    raise StopPropagation


# -------------------------------------------------------------
# BUTTONS
# -------------------------------------------------------------
@Client.on_callback_query(filters.regex(r"^(st:.*|file_names)$"), group=-1)
async def st_buttons(client, query):
    uid = query.from_user.id
    name = query.from_user.first_name
    data = query.data
    msg = query.message
    text = kb = None
    note = None
    close = False

    try:
        if data == "file_names":
            text, kb = await rename_panel(uid, name)
        elif data == "st:close":
            PENDING.pop(uid, None)
            close = True
        elif data == "st:cancel":
            p = PENDING.pop(uid, None)
            text, kb = await render(p["kind"] if p else "main", client, uid, name)
        elif data == "st:reset_ask":
            text = ("⚠️ <b>Reset all my settings?</b>\n\nThis deletes your prefix, suffix, remove words, upload type, "
                    "caption, thumbnail and dump channel, and puts metadata back to the default.\n\n"
                    "<b>This cannot be undone.</b>")
            kb = Kb([[Btn("✅ Yes, reset", callback_data="st:reset_yes"), Btn("Cancel", callback_data="st:close")]])
        elif data == "st:reset_yes":
            await reset_user(uid)
            PENDING.pop(uid, None)
            note = "✅ All settings reset"
            text, kb = await main_panel(uid, name)
        elif data == "st:type":
            s = await get_settings(uid)
            new = "document" if s["upload_type"] == "media" else "media"
            await save_settings(uid, upload_type=new)
            note = f"Upload type: {new.upper()}"
            text, kb = await main_panel(uid, name)
        elif data == "st:thumb_view":
            fid = await rexbots.get_thumbnail(uid)
            if fid:
                await client.send_photo(uid, fid, caption="🖼 Your current thumbnail")
            else:
                note = "No thumbnail set"
        elif data == "st:thumb_del":
            await db_set_field(uid, "file_id", None)
            note = "🗑 Thumbnail deleted"
            text, kb = await thumb_panel(uid, name)
        elif data in ("st:meta_on", "st:meta_off"):
            await db_set_field(uid, "metadata", "On" if data.endswith("on") else "Off")
            note = "Metadata " + ("ON" if data.endswith("on") else "OFF")
            text, kb = await meta_panel(uid, name)
        elif data.startswith("st:ask_"):
            kind = data[len("st:ask_"):]
            PENDING[uid] = {"kind": kind, "chat_id": msg.chat.id, "msg_id": msg.id, "ts": time.time()}
            text, kb = ASK[kind], Kb([[Btn("Cancel", callback_data="st:cancel")]])
        elif data in ("st:clr_prefix", "st:clr_suffix"):
            field = data.split("_", 1)[1]
            await save_settings(uid, **{field: ""})
            note = f"{field.title()} removed"
            text, kb = await render(field, client, uid, name)
        elif data == "st:clr_words":
            await clear_words(uid)
            note = "Remove list cleared"
            text, kb = await words_panel(uid, name)
        elif data.startswith("st:dw:"):
            removed = await del_word(uid, data.split(":")[2])
            note = f"Removed {short(removed, 20)}" if removed else "Already removed"
            text, kb = await words_panel(uid, name)
        elif data == "st:del_caption":
            await db_set_field(uid, "caption", None)
            note = "Caption deleted"
            text, kb = await caption_panel(uid, name)
        elif data == "st:del_dump":
            await del_dump(rexbots, uid)
            note = "All dump chats removed"
            text, kb = await dump_panel(uid, name, client)
        elif data.startswith("st:del_dump:"):
            await del_dump(rexbots, uid, int(data.split(":")[2]))
            note = "Dump chat removed"
            text, kb = await dump_panel(uid, name, client)
        else:                                   # st:main, st:thumb, st:meta, st:prefix, ...
            kind = data[3:]
            if kind in PANELS:
                PENDING.pop(uid, None)
                text, kb = await render(kind, client, uid, name)
    except StopPropagation:
        raise
    except Exception as e:
        logger.error(f"settings button error: {e!r}")
        note = f"❌ {str(e)[:150]}"
        text = kb = None

    try:
        if close:
            await msg.delete()
        elif text is not None:
            await msg.edit_text(text, reply_markup=kb, parse_mode=HTML, disable_web_page_preview=True)
        await query.answer(note, show_alert=bool(note and note.startswith("❌")))
    except MessageNotModified:
        await query.answer(note or "Already up to date")
    except FloodWait as e:
        await query.answer(f"⏳ Too fast, wait {e.value}s", show_alert=True)
    except Exception as e:
        logger.warning(f"settings answer failed: {e!r}")
    raise StopPropagation
