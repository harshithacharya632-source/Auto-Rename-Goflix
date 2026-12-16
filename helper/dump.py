import asyncio
import logging

from pyrogram.errors import FloodWait, PeerIdInvalid

logger = logging.getLogger(__name__)


async def get_dump(db, uid):
    try:
        doc = await db.col.find_one({"_id": int(uid)}, {"dump_channel": 1})
        return doc.get("dump_channel") if doc else None
    except Exception as e:
        logger.warning(f"get_dump failed for {uid}: {e!r}")
        return None


async def set_dump(db, uid, chat_id):
    """False when the user has no database record yet (needs /start first)."""
    res = await db.col.update_one({"_id": int(uid)}, {"$set": {"dump_channel": int(chat_id)}})
    return res.matched_count > 0


async def del_dump(db, uid):
    await db.col.update_one({"_id": int(uid)}, {"$unset": {"dump_channel": ""}})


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
