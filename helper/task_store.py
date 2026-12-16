"""
Persistent task queue (MongoDB).

A document is written when files are queued with /done, and deleted only when the
task finishes, fails, or the USER cancels it (/clearlist, /allclear, Cancel button).
A bot restart or redeploy never deletes anything, so whatever is still in the
collection when the bot starts was interrupted and is queued again.

Every function is best-effort: a database hiccup is logged and never kills a task.
"""
import logging

from helper.database import rexbots

logger = logging.getLogger(__name__)


def _tasks():
    return rexbots.database["pending_tasks"]


def _stats():
    return rexbots.database["pending_task_stats"]


def make_key(chat_id, msg_id):
    return f"{chat_id}:{msg_id}"


# -------------------------------------------------------------
# TASKS
# -------------------------------------------------------------
async def save_many(docs):
    """Insert or replace queued tasks. Returns True on success."""
    if not docs:
        return True
    try:
        # two round trips for any queue size, and works with every pymongo version
        await _tasks().delete_many({"_id": {"$in": [d["_id"] for d in docs]}})
        await _tasks().insert_many(docs, ordered=False)
        return True
    except Exception as e:
        logger.warning(f"could not save {len(docs)} task(s) for resume: {e!r}")
        return False


async def mark_running(key):
    """A task that was RUNNING when the bot died is the only kind that counts as an attempt."""
    try:
        await _tasks().update_one({"_id": key}, {"$set": {"running": True}})
    except Exception as e:
        logger.warning(f"mark_running failed for {key}: {e!r}")


async def clear_running():
    """Graceful stop (SIGTERM / redeploy / admin restart): the interruption was planned, so it must
    not count as a crash attempt. After a real crash this is never reached, so the flags stay set."""
    try:
        await _tasks().update_many({"running": True}, {"$set": {"running": False}})
    except Exception as e:
        logger.warning(f"clear_running failed: {e!r}")


async def remove(key):
    try:
        await _tasks().delete_one({"_id": key})
    except Exception as e:
        logger.warning(f"could not remove task {key}: {e!r}")


async def remove_user(user_id):
    try:
        await _tasks().delete_many({"user_id": int(user_id)})
    except Exception as e:
        logger.warning(f"could not remove tasks of {user_id}: {e!r}")


async def load_all():
    """All saved tasks in queue order, or None when the database could not be read."""
    try:
        return await _tasks().find({}).sort("seq", 1).to_list(None)
    except Exception as e:
        logger.warning(f"could not load saved tasks: {e!r}")
        return None


async def count_attempt(keys):
    """Called once per start for tasks that were running at the crash."""
    if not keys:
        return
    try:
        await _tasks().update_many(
            {"_id": {"$in": list(keys)}},
            {"$inc": {"attempts": 1}, "$set": {"running": False}})
    except Exception as e:
        logger.warning(f"count_attempt failed: {e!r}")


# -------------------------------------------------------------
# BATCH STATS  (for the final "All tasks finished" summary)
# -------------------------------------------------------------
async def save_stats(user_id, counter):
    if not counter:
        return
    try:
        doc = {k: int(v) for k, v in dict(counter).items()}
        doc["_id"] = int(user_id)
        await _stats().replace_one({"_id": int(user_id)}, doc, upsert=True)
    except Exception as e:
        logger.warning(f"could not save stats of {user_id}: {e!r}")


async def clear_stats(user_id):
    try:
        await _stats().delete_one({"_id": int(user_id)})
    except Exception as e:
        logger.warning(f"could not clear stats of {user_id}: {e!r}")


async def load_stats():
    try:
        return {d["_id"]: {k: v for k, v in d.items() if k != "_id"}
                for d in await _stats().find({}).to_list(None)}
    except Exception as e:
        logger.warning(f"could not load stats: {e!r}")
        return {}
