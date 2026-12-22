"""
Speed fix: Pyrogram 2.0.80 encrypts and decrypts every packet on ONE thread, so all
connections share a single CPU core. TgCrypto releases the GIL, so more threads can
use more cores. Set CRYPTO_WORKERS in .env to change the thread count.
"""
import os
from concurrent.futures import ThreadPoolExecutor

import pyrogram

CRYPTO_WORKERS = max(1, int(os.environ.get("CRYPTO_WORKERS") or os.cpu_count() or 1))

pyrogram.crypto_executor = ThreadPoolExecutor(CRYPTO_WORKERS, thread_name_prefix="CryptoWorker")
print(f"[speed] encryption threads: {CRYPTO_WORKERS} (CPU cores: {os.cpu_count()})", flush=True)
