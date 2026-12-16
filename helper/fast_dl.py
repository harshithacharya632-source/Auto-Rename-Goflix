import asyncio
import logging
import os

from pyrogram.errors import FloodWait
from pyrogram.file_id import FileId

logger = logging.getLogger(__name__)

CHUNK = 1024 * 1024      # Telegram get_file chunk used by Pyrogram
BLOCK = 4                # chunks per work item (4 MB)


def _write_at(fd, data, pos):
    mv = memoryview(data)
    while len(mv):
        if hasattr(os, "pwrite"):
            n = os.pwrite(fd, mv, pos)
        else:
            os.lseek(fd, pos, os.SEEK_SET)
            n = os.write(fd, mv)
        mv = mv[n:]
        pos += n


async def fast_download(client, media, path, on_bytes, workers=8):
    """
    Downloads one Telegram file with several get_file streams running at once.
    The file is split into 4 MB blocks, workers pull blocks from a queue and write
    each chunk straight to its offset. FloodWait and network errors retry only the
    part of the block that is still missing.
    on_bytes(n) is called for every chunk, memory only.
    Raises on any failure so the caller can fall back to the normal download.
    """
    fid = FileId.decode(media.file_id)
    size = int(media.file_size or 0)
    if size <= 0:
        raise ValueError("unknown file size")

    total_chunks = -(-size // CHUNK)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.truncate(size)

    fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
    blocks = asyncio.Queue()
    for start in range(0, total_chunks, BLOCK):
        blocks.put_nowait((start, min(BLOCK, total_chunks - start)))

    got = 0

    async def fetch_block(start, count):
        nonlocal got
        done = 0
        errors = 0
        while done < count:
            try:
                async for chunk in client.get_file(fid, size, limit=count - done, offset=start + done):
                    _write_at(fd, chunk, (start + done) * CHUNK)
                    done += 1
                    got += len(chunk)
                    on_bytes(len(chunk))
                if done < count:
                    raise ConnectionError("short block")
            except FloodWait as e:
                logger.warning(f"FloodWait {e.value}s while downloading, sleeping")
                await asyncio.sleep(e.value + 1)
            except Exception as e:
                errors += 1
                if errors > 5:
                    raise
                logger.warning(f"Block {start} error ({e!r}), retry {errors}/5")
                await asyncio.sleep(min(2 * errors, 10))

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
        raise
    finally:
        os.close(fd)

    if got != size:
        raise IOError(f"incomplete download {got}/{size}")
    return path
