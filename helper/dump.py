import asyncio
import logging
import re
from html import escape

from pyrogram.errors import FloodWait, PeerIdInvalid

logger = logging.getLogger(__name__)


MAX_DUMPS = 10


async def get_dumps(db, uid):
    """All dump channels of the user. An old single-channel value still works."""
    try:
        doc = await db.col.find_one({"_id": int(uid)}, {"dump_channel": 1})
        value = doc.get("dump_channel") if doc else None
        if not value:
            return []
        return list(value) if isinstance(value, list) else [value]
    except Exception as e:
        logger.warning(f"get_dumps failed for {uid}: {e!r}")
        return []


async def _save_dumps(db, uid, dumps):
    """False when the user has no database record yet (needs /start first)."""
    change = {"$set": {"dump_channel": dumps}} if dumps else {"$unset": {"dump_channel": ""}}
    res = await db.col.update_one({"_id": int(uid)}, change)
    return res.matched_count > 0


async def del_dump(db, uid, chat_id=None):
    """Removes one channel, or all of them when chat_id is None."""
    dumps = [] if chat_id is None else [d for d in await get_dumps(db, uid) if int(d) != int(chat_id)]
    await _save_dumps(db, uid, dumps)


async def copy_to_dump(client, sent, dump_id):
    """
    Copies the finished file to the user's dump channel (no re-upload, no forward tag).
    Returns None on success, or a short error text.
    """
    for attempt in range(4):
        try:
            await sent.copy(chat_id=dump_id)
            return None
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)
        except PeerIdInvalid:
            try:
                await client.get_chat(dump_id)      # re-cache the channel after a restart
            except Exception as e:
                return str(e)[:120]
        except Exception as e:
            return str(e)[:120]
    return "FloodWait, try again later"


async def connect_dump(client, db, uid, target):
    """
    Validates a dump channel (bot must be able to post) and saves it for the user.
    Returns (ok, html_text).
    """
    raw = str(target).strip()
    target = int(raw) if re.fullmatch(r"-?\d+", raw) else raw

    try:
        chat = await client.get_chat(target)
    except FloodWait as e:
        return False, f"⏳ Too many requests, try again in {e.value}s"
    except Exception:
        return False, "❌ I can't find that chat.\nAdd me to the channel as admin first, then send the ID again."

    title = escape(chat.title or str(chat.id))
    try:        # a real test message proves the bot can post there
        await client.send_message(chat.id, "✅ Dump channel connected. Your renamed files will be sent here.")
    except FloodWait as e:
        return False, f"⏳ Too many requests, try again in {e.value}s"
    except Exception as e:
        return False, (f"❌ I can't post in <b>{title}</b>.\nMake me admin with 'Post messages' permission."
                       f"\n\n<code>{escape(str(e)[:150])}</code>")

    try:
        dumps = await get_dumps(db, uid)
        if chat.id in dumps:
            return True, f"ℹ️ Already added: <b>{title}</b>"
        if len(dumps) >= MAX_DUMPS:
            return False, f"❌ Maximum {MAX_DUMPS} dump channels. Remove one first."
        saved = await _save_dumps(db, uid, dumps + [chat.id])
        if not saved:
            await db.ensure_user_exists(uid)
            saved = await _save_dumps(db, uid, dumps + [chat.id])
    except Exception as e:
        return False, f"❌ Database error, could not save:\n<code>{escape(str(e)[:150])}</code>"
    if not saved:
        return False, "❌ Send /start first, then set the dump channel again."
    return True, f"✅ Dump channel added: <b>{title}</b>\n<code>{chat.id}</code>"
