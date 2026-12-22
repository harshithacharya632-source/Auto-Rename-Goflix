"""
Faster Telegram downloads and uploads: many connections instead of one.

Why it was slow
---------------
Pyrogram (2.0.80) keeps ONE media connection per Telegram data center. Every download worker
shares it, so 8 "parallel" streams still travel through a single pipe, and a single
connection is limited by Telegram to roughly 10-15 MB/s. Uploads were no better: three fresh
connections were opened for every file, the file was read from disk inside the network loop,
and a part that failed was only written to the log, never retried.

What this file does
-------------------
* MediaPool: N connections to the same data center that behave like one session. It is put
  into client.media_sessions, so every download (the fast one and the normal fallback) is
  spread over all connections without any other code change.
* fast_upload: uploads big files part by part over the same pool, reads the disk in a
  thread, retries every failed part, and reports progress after each confirmed part.
* install(client): swaps client.save_file for the fast version. Small files, "missing part"
  re-uploads and anything unusual still go through Pyrogram's original code, and if the fast
  path can not start, the original code is used. So the bot is never worse than before.
"""
import asyncio
import inspect
import logging
import math
import os
import time
from pathlib import PurePath

from pyrogram import raw
from pyrogram.errors import AuthBytesInvalid, FloodWait, RPCError
from pyrogram.session import Auth, Session

from config import Config

logger = logging.getLogger(__name__)

PART_SIZE = 512 * 1024              # biggest upload part Telegram accepts
BIG_FILE = 10 * 1024 * 1024         # Telegram's own "big file" line; smaller files use the normal path
PER_CONNECTION = 4                  # requests allowed in flight on one connection
START_TIMEOUT = 45                  # seconds to open one connection before giving up on it
PART_RETRIES = 6
PENALTY_SECONDS = 20                # a connection that just failed or hung is skipped for this long
SLOW_CALL = 10                      # a request cancelled after this many seconds means a hung connection
REQUEST_TIMEOUT = float(os.environ.get("FAST_REQUEST_TIMEOUT", "30"))   # no answer for this long = dead connection: restart it


# -------------------------------------------------------------
# POOL OF CONNECTIONS
# -------------------------------------------------------------
class MediaPool:
    """
    Several started Pyrogram sessions to one data center, used as if they were one.

    Pyrogram only ever calls start / stop / invoke on a media session, so this object can
    stand in for it. Each request goes to the connection with the fewest requests running,
    and a gate keeps the total in flight sane, so many tasks at once do not time out.
    """

    is_media = True

    def __init__(self, dc_id, sessions, per_connection=PER_CONNECTION):
        self.dc_id = dc_id
        self.sessions = list(sessions)
        self._busy = {id(s): 0 for s in self.sessions}
        self._bad_until = {id(s): 0.0 for s in self.sessions}
        self._turn = 0
        self._gate = asyncio.Semaphore(max(1, len(self.sessions) * per_connection))
        self._restarting = set()            # connections being restarted right now (not used meanwhile)
        self._tasks = set()
        self.stalls = 0                     # how many times a connection stopped answering

    @property
    def size(self):
        return len(self.sessions)

    async def start(self):
        return None                         # every session is already started

    async def stop(self):
        await asyncio.gather(*(s.stop() for s in self.sessions), return_exceptions=True)

    def _pick(self):
        """
        The connection with the fewest requests running, skipping ones that just failed.
        Ties are shared out in turn. With "always the first one", the last blocks of a
        download (only 1-2 requests left, every connection idle) would all go to the same
        connection, and if that one is hung every retry would hit it again.
        """
        now = time.monotonic()
        alive = [s for s in self.sessions if id(s) not in self._restarting] or self.sessions
        usable = [s for s in alive if self._bad_until[id(s)] <= now] or alive
        least = min(self._busy[id(s)] for s in usable)
        ties = [s for s in usable if self._busy[id(s)] == least]
        self._turn += 1
        return ties[self._turn % len(ties)]

    def _restart(self, session):
        sid = id(session)
        if sid in self._restarting:
            return
        self._restarting.add(sid)
        task = asyncio.get_running_loop().create_task(self._do_restart(session))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _do_restart(self, session):
        """
        Replaces a dead connection with a new one. Restarting the same object can collide with
        Pyrogram's own restart ("read() called while another coroutine is already waiting").
        """
        sid = id(session)
        try:
            logger.warning(f"fast transfer: a connection to DC{self.dc_id} stopped answering, replacing it")
            fresh = Session(session.client, session.dc_id, session.auth_key, session.test_mode, is_media=True)
            if not await _start_session(fresh):
                self._bad_until[sid] = time.monotonic() + 60
                return
            self.sessions[self.sessions.index(session)] = fresh
            self._busy[id(fresh)] = 0
            self._bad_until[id(fresh)] = 0.0
            try:
                await asyncio.wait_for(session.stop(), START_TIMEOUT)
            except Exception as e:
                logger.warning(f"fast transfer: old connection did not close cleanly ({e!r})")
        except Exception as e:
            logger.warning(f"fast transfer: could not replace that connection ({e!r}), skipping it for a while")
            self._bad_until[sid] = time.monotonic() + 60
        finally:
            self._restarting.discard(sid)

    async def invoke(self, query, *args, **kwargs):
        async with self._gate:
            session = self._pick()
            sid = id(session)
            self._busy[sid] += 1
            started = time.monotonic()
            try:
                return await asyncio.wait_for(session.invoke(query, *args, **kwargs), REQUEST_TIMEOUT)
            except RPCError:
                raise                       # Telegram answered, so the connection itself is fine
            except asyncio.TimeoutError:
                # the connection stopped answering (silently dead): do not keep sending requests into
                # it for the next 20 s and then again and again, restart it and use the others
                self.stalls += 1
                self._bad_until[sid] = time.monotonic() + PENALTY_SECONDS
                self._restart(session)
                raise
            except asyncio.CancelledError:
                if time.monotonic() - started >= SLOW_CALL:     # gave up on a hung request
                    self._bad_until[sid] = time.monotonic() + PENALTY_SECONDS
                raise
            except Exception:
                self._bad_until[sid] = time.monotonic() + PENALTY_SECONDS
                raise
            finally:
                self._busy[sid] -= 1


async def _start_session(session):
    try:
        await asyncio.wait_for(session.start(), START_TIMEOUT)
        return True
    except Exception as e:
        logger.warning(f"could not open a media connection: {e!r}")
        try:
            await session.stop()
        except Exception:
            pass
        return False


async def get_pool(client, dc_id, size=None):
    """
    The MediaPool for this data center (created once, then reused by every task).
    Pyrogram's own media connection, if it already exists, becomes one member of the pool.
    """
    cur = client.media_sessions.get(dc_id)
    if isinstance(cur, MediaPool):
        return cur

    size = max(1, int(size or getattr(Config, "TRANSFER_CONNECTIONS", 8)))
    async with client.media_sessions_lock:          # same lock Pyrogram uses, so no duplicate sessions
        cur = client.media_sessions.get(dc_id)
        if isinstance(cur, MediaPool):
            return cur
        if cur is not None and getattr(cur, "is_cdn", False):
            raise RuntimeError("data center is served through a CDN session")

        test_mode = await client.storage.test_mode()
        sessions = []

        if cur is not None:                         # Pyrogram already opened one: keep it
            sessions.append(cur)
            auth_key = cur.auth_key
        elif dc_id == await client.storage.dc_id():
            auth_key = await client.storage.auth_key()
        else:                                       # file lives on another data center: same steps Pyrogram uses
            auth_key = await Auth(client, dc_id, test_mode).create()
            first = Session(client, dc_id, auth_key, test_mode, is_media=True)
            await first.start()
            for _ in range(3):
                exported = await client.invoke(raw.functions.auth.ExportAuthorization(dc_id=dc_id))
                try:
                    await first.invoke(raw.functions.auth.ImportAuthorization(
                        id=exported.id, bytes=exported.bytes))
                except AuthBytesInvalid:
                    continue
                break
            else:
                await first.stop()
                raise AuthBytesInvalid
            sessions.append(first)

        extra = [Session(client, dc_id, auth_key, test_mode, is_media=True)
                 for _ in range(max(0, size - len(sessions)))]
        started = await asyncio.gather(*(_start_session(s) for s in extra))
        sessions += [s for s, ok in zip(extra, started) if ok]
        if not sessions:
            raise RuntimeError("could not open any media connection")

        pool = MediaPool(dc_id, sessions)
        client.media_sessions[dc_id] = pool
        logger.info(f"fast transfer: {pool.size} connections open to DC{dc_id}")
        return pool


async def prewarm(client):
    """Open the connections at startup so the first file does not wait for them."""
    try:
        pool = await get_pool(client, await client.storage.dc_id())
        print(f"Fast transfer ready: {pool.size} connections to Telegram DC{pool.dc_id}", flush=True)
    except Exception as e:
        print(f"Fast transfer could not start, normal speed will be used: {e!r}")


# -------------------------------------------------------------
# UPLOAD
# -------------------------------------------------------------
def _read_part(path, offset, size):
    """Runs in a thread. Opens the file itself, so there is no shared handle to close."""
    with open(path, "rb") as f:
        f.seek(offset)
        data = f.read(size)
        while len(data) < size:
            more = f.read(size - len(data))
            if not more:
                break
            data += more
    return data


async def _send_part(pool, rpc, part_no):
    for attempt in range(PART_RETRIES):
        try:
            ok = await pool.invoke(rpc, sleep_threshold=60)
            if ok:
                return
            raise IOError("Telegram refused the part")
        except FloodWait as e:
            logger.warning(f"FloodWait {e.value}s while uploading, sleeping")
            await asyncio.sleep(e.value + 1)
        except Exception as e:
            if attempt + 1 >= PART_RETRIES:
                raise
            logger.warning(f"upload part {part_no} error ({e!r}), retry {attempt + 1}/{PART_RETRIES - 1}")
            await asyncio.sleep(min(attempt + 1, 5))
    raise IOError(f"upload part {part_no} kept hitting FloodWait")


async def fast_upload(client, pool, path, progress=None, progress_args=(), workers=None):
    """Uploads one big file over the pool. Returns the InputFileBig that send_* methods need."""
    file_size = os.path.getsize(path)
    is_premium = bool(getattr(getattr(client, "me", None), "is_premium", False))
    limit_mib = 4000 if is_premium else 2000
    if file_size > limit_mib * 1024 * 1024:
        raise ValueError(f"Can't upload files bigger than {limit_mib} MiB")

    total_parts = math.ceil(file_size / PART_SIZE)
    file_id = client.rnd_id()
    workers = max(1, min(int(workers or getattr(Config, "UPLOAD_WORKERS", 16)), total_parts))
    loop = asyncio.get_running_loop()
    state = {"next": 0, "sent": 0}
    t0 = time.monotonic()
    stalls0 = pool.stalls

    async def report():
        if progress:
            res = progress(min(state["sent"], file_size), file_size, *progress_args)
            if inspect.isawaitable(res):
                await res

    async def worker():
        while True:
            part_no = state["next"]
            if part_no >= total_parts:
                return
            state["next"] = part_no + 1
            offset = part_no * PART_SIZE
            want = min(PART_SIZE, file_size - offset)
            data = await loop.run_in_executor(None, _read_part, path, offset, want)
            if len(data) != want:
                raise IOError(f"could not read part {part_no} of {path}")
            await _send_part(pool, raw.functions.upload.SaveBigFilePart(
                file_id=file_id, file_part=part_no, file_total_parts=total_parts, bytes=data), part_no)
            state["sent"] += want
            await report()

    tasks = [asyncio.ensure_future(worker()) for _ in range(workers)]
    try:
        await asyncio.gather(*tasks)
    except BaseException:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    secs = max(time.monotonic() - t0, 0.001)
    print(f"[speed] upload {file_size / 1048576:.0f} MB in {secs:.0f}s = {file_size / 1048576 / secs:.1f} MB/s "
          f"(DC{pool.dc_id}, {workers} workers, {pool.size} connections, {pool.stalls - stalls0} dead connections restarted)", flush=True)
    return raw.types.InputFileBig(id=file_id, parts=total_parts, name=os.path.basename(path))


def install(client):
    """Make client.save_file use the pool for big files. Safe to call more than once."""
    if getattr(client, "_fast_transfer_installed", False):
        return
    original = client.save_file

    async def save_file(path, file_id=None, file_part=0, progress=None, progress_args=()):
        fast = (
            file_id is None and file_part == 0
            and isinstance(path, (str, PurePath)) and os.path.isfile(path)
            and os.path.getsize(path) > BIG_FILE
        )
        if not fast:
            return await original(path, file_id, file_part, progress, progress_args)
        try:
            pool = await get_pool(client, await client.storage.dc_id())
        except Exception as e:
            logger.warning(f"fast upload not available ({e!r}), using the normal upload")
            return await original(path, file_id, file_part, progress, progress_args)
        return await fast_upload(client, pool, str(path), progress, progress_args)

    client.save_file = save_file
    client._fast_transfer_installed = True
