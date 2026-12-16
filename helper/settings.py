import logging

from helper.database import rexbots

logger = logging.getLogger(__name__)

DEFAULTS = {"prefix": "", "suffix": "", "remove_words": [], "upload_type": "document"}
MAX_WORDS = 50
PENDING = {}            # uid -> waiting for the user's next text (settings panel input)


def _col():
    return rexbots.database["user_settings"]


def _merge(doc):
    data = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}
    for k, v in (doc or {}).items():
        if k in DEFAULTS:
            data[k] = v
    return data


async def get_settings(uid):
    """Per-user settings from MongoDB (survive restarts). Falls back to defaults if DB is down."""
    try:
        return _merge(await _col().find_one({"_id": int(uid)}))
    except Exception as e:
        logger.warning(f"settings read failed for {uid}: {e!r}")
        return _merge(None)


async def save_settings(uid, **fields):
    """Raises if MongoDB refuses the write, so the caller can tell the user."""
    await _col().update_one({"_id": int(uid)}, {"$set": fields}, upsert=True)


async def add_words(uid, words):
    cur = (await get_settings(uid))["remove_words"]
    low = {w.lower() for w in cur}
    for w in words:
        if w.lower() not in low and len(cur) < MAX_WORDS:
            cur.append(w)
            low.add(w.lower())
    await save_settings(uid, remove_words=cur)
    return cur


async def del_word(uid, key):
    """key = list number (1-based) or the word itself. Returns removed word or None."""
    cur = (await get_settings(uid))["remove_words"]
    removed = None
    if str(key).isdigit() and 1 <= int(key) <= len(cur):
        removed = cur.pop(int(key) - 1)
    else:
        for w in cur:
            if w.lower() == str(key).lower():
                removed = w
                cur.remove(w)
                break
    if removed is not None:
        await save_settings(uid, remove_words=cur)
    return removed


async def clear_words(uid):
    await save_settings(uid, remove_words=[])


async def db_set_field(uid, field, value, username=None):
    """Sets a field on the main users document (thumbnail, caption, metadata flag).
    Creates the user record if missing and raises if MongoDB refuses the write."""
    uid = int(uid)
    res = await rexbots.col.update_one({"_id": uid}, {"$set": {field: value}})
    if res.matched_count == 0:
        await rexbots.ensure_user_exists(uid, username)
        res = await rexbots.col.update_one({"_id": uid}, {"$set": {field: value}})
        if res.matched_count == 0:
            raise RuntimeError("user record missing")


async def reset_user(uid):
    """Fresh start: removes every saved setting of the user (raises if MongoDB refuses)."""
    uid = int(uid)
    await _col().delete_one({"_id": uid})
    await rexbots.col.update_one(
        {"_id": uid},
        {"$set": {"file_id": None, "caption": None, "metadata": True},
         "$unset": {k: "" for k in ("dump_channel", "title", "author", "artist", "audio",
                                    "subtitle", "video", "encoded_by", "custom_tag")}},
    )
