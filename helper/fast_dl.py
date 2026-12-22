import asyncio
import json
import logging
import os
import threading
import time

from pyrogram.errors import FloodWait
from pyrogram.file_id import FileId

from config import Config
from helper.fast_transfer import get_pool

logger = logging.getLogger(__name__)

_announced_dc = set()     # print each Telegram data center only the first time it is used

CHUNK = 1024 * 1024      # Telegram get_file chunk used by Pyrogram
BLOCK = 4                # chunks per work item (4 MB)
BLOCK_RETRIES = 8        # tries in a row WITHOUT any progress before a block gives up
STALL_TIMEOUT = float(getattr(Config, "DOWNLOAD_STALL_TIMEOUT", 30))   # no data for this long = connection is hung


def _write_at(path, data, pos):
    """Runs in a thread. Opens the file itself for every write, so a cancelled task can never
    leave a thread writing into a file handle that was closed (or reused) in the meantime."""
    fd = os.open(path, os.O_WRONLY | getattr(os, "O_BINARY", 0))
    try:
        mv = memoryview(data)
        while len(mv):
            if hasattr(os, "pwrite"):
                n = os.pwrite(fd, mv, pos)
            else:
                os.lseek(fd, pos, os.SEEK_SET)
                n = os.write(fd, mv)
            mv = mv[n:]
            pos += n
    finally:
        os.close(fd)


# -------------------------------------------------------------
# RESUME STATE  ("<file>.parts" next to the partial file)
# -------------------------------------------------------------
def _sidecar(path):
    return path + ".parts"


def _load_state(path, size):
    """(finished_block_starts, complete) from the sidecar. Anything unclear = start from zero."""
    try:
        with open(_sidecar(path), "r", encoding="utf-8") as f:
            st = json.load(f)
        if st.get("size") != size or st.get("chunk") != CHUNK or st.get("block") != BLOCK:
            return set(), False
        if not os.path.isfile(path):
            return set(), False
        if st.get("complete"):
            # metadata may have rewritten the file since, so its size can differ: do not compare
            return set(), os.path.getsize(path) > 0
        if os.path.getsize(path) != size:
            return set(), False
        return {int(x) for x in st.get("done", [])}, False
    except (OSError, ValueError, TypeError):
        return set(), False


_save_lock = threading.Lock()


def _save_state(path, size, done_blocks, complete=False):
    tmp = _sidecar(path) + ".tmp"
    try:
        with _save_lock:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"size": size, "chunk": CHUNK, "block": BLOCK,
                           "complete": complete, "done": sorted(done_blocks)}, f)
            os.replace(tmp, _sidecar(path))
    except OSError as e:
        logger.warning(f"could not write resume state: {e!r}")


async def fast_download(client, media, path, on_bytes, workers=16):
    """
    Downloads one Telegram file with several get_file streams running at once.
    The file is split into 4 MB blocks, workers pull blocks from a queue and write
    each chunk straight to its offset. FloodWait and network errors retry only the
    part of the block that is still missing.

    The streams are spread over a pool of connections (see helper/fast_transfer.py): one
    connection alone is limited by Telegram to about 10-15 MB/s.

    Resumable: finished blocks are recorded in "<path>.parts". If the bot restarts, the
    next call with the same path fetches only the blocks that are missing, and a download
    that was already complete is not repeated.

    on_bytes(n) is called for every chunk, memory only.
    Raises on any failure so the caller can fall back to the normal download.
    """
    fid = FileId.decode(media.file_id)
    size = int(media.file_size or 0)
    t0 = time.monotonic()
    if fid.dc_id not in _announced_dc:
        _announced_dc.add(fid.dc_id)
        print(f"[speed] files are stored on Telegram DC{fid.dc_id}", flush=True)
    if size <= 0:
        raise ValueError("unknown file size")

    total_chunks = -(-size // CHUNK)
    os.makedirs(os.path.dirname(path), exist_ok=True)

    done_blocks, complete = _load_state(path, size)
    if complete:
        logger.info(f"download already complete, skipping: {os.path.basename(path)}")
        on_bytes(size)
        return path

    def block_bytes(start):
        count = min(BLOCK, total_chunks - start)
        return min((start + count) * CHUNK, size) - start * CHUNK

    if done_blocks:
        logger.info(f"resuming download {os.path.basename(path)}: "
                    f"{len(done_blocks)}/{-(-total_chunks // BLOCK)} blocks already on disk")
    else:
        with open(path, "wb") as f:
            f.truncate(size)
        _save_state(path, size, done_blocks)

    pool = None
    try:
        pool = await get_pool(client, fid.dc_id)
    except Exception as e:
        logger.warning(f"extra connections not available ({e!r}), using the single normal connection")

    stalls0 = getattr(pool, "stalls", 0)
    loop = asyncio.get_running_loop()
    blocks = asyncio.Queue()
    for start in range(0, total_chunks, BLOCK):
        if start not in done_blocks:
            blocks.put_nowait((start, min(BLOCK, total_chunks - start)))

    got = sum(block_bytes(s) for s in done_blocks)
    if got:
        on_bytes(got)
    resumed = got

    last_save = 0.0

    async def checkpoint():
        nonlocal last_save
        now = time.monotonic()
        if now - last_save >= 1.0:
            last_save = now
            # in a thread: on a slow disk this must not freeze the whole bot
            await asyncio.to_thread(_save_state, path, size, set(done_blocks))

    async def fetch_block(start, count):
        nonlocal got
        done = 0
        errors = 0
        while done < count:
            before = done
            try:
                stream = client.get_file(fid, size, limit=count - done, offset=start + done)
                try:
                    while True:
                        try:
                            # Pyrogram waits ~90 s on a hung connection before it gives up, and the last
                            # blocks of a download would sit there. Give up after STALL_TIMEOUT instead
                            # and ask again, which goes to a different connection.
                            chunk = await asyncio.wait_for(stream.__anext__(), STALL_TIMEOUT)
                        except StopAsyncIteration:
                            break
                        except asyncio.TimeoutError:
                            raise ConnectionError(f"no data for {STALL_TIMEOUT:.0f}s")
                        idx = start + done
                        expected = min(CHUNK, size - idx * CHUNK)
                        if len(chunk) != expected:
                            # a short chunk in the middle of the file would leave a hole that nothing
                            # notices: treat it as a failed read and ask for the same chunk again
                            raise ConnectionError(f"bad chunk {idx}: got {len(chunk)} of {expected} bytes")
                        await loop.run_in_executor(None, _write_at, path, chunk, idx * CHUNK)
                        done += 1
                        got += len(chunk)
                        on_bytes(len(chunk))
                finally:
                    try:
                        await stream.aclose()
                    except Exception:
                        pass
                if done < count:
                    # Pyrogram 2.0.80 hides network errors inside get_file and just stops the
                    # stream, so a stream that ends early means the connection dropped
                    raise ConnectionError("short block")
            except FloodWait as e:
                logger.warning(f"FloodWait {e.value}s while downloading, sleeping")
                await asyncio.sleep(e.value + 1)
            except Exception as e:
                if done > before:
                    errors = 0              # it moved forward: a flaky connection, not a stuck block
                errors += 1
                if errors > BLOCK_RETRIES:
                    raise
                logger.warning(f"Block {start} error ({e!r}), retry {errors}/{BLOCK_RETRIES}")
                await asyncio.sleep(min(2 * errors, 15))
        done_blocks.add(start)
        await checkpoint()

    async def worker():
        while True:
            try:
                start, count = blocks.get_nowait()
            except asyncio.QueueEmpty:
                return
            await fetch_block(start, count)

    n = max(1, min(int(workers), blocks.qsize()))
    tasks = [asyncio.create_task(worker()) for _ in range(n)]
    try:
        await asyncio.gather(*tasks)
    except BaseException:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        _save_state(path, size, done_blocks)   # keep every finished block for the next try
        raise

    if got != size:
        raise IOError(f"incomplete download {got}/{size}")
    await asyncio.to_thread(_save_state, path, size, done_blocks, True)
    secs = max(time.monotonic() - t0, 0.001)
    new_mb = (size - resumed) / 1048576
    print(f"[speed] download {new_mb:.0f} MB in {secs:.0f}s = {new_mb / secs:.1f} MB/s "
          f"(DC{fid.dc_id}, {n} workers, {getattr(pool, 'stalls', 0) - stalls0} dead connections restarted)", flush=True)
    return path
