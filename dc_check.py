"""
Run this on your VPS:   python3 dc_check.py

It measures how fast your server can reach each Telegram data center (DC).
Lower ms = closer = faster downloads and uploads for files stored on that DC.

No Telegram login needed, it only opens a normal TCP connection to port 443.
"""
import asyncio
import statistics
import time

# Official production addresses (same list Pyrogram uses)
DCS = {
    1: ("149.154.175.53", "Miami, USA"),
    2: ("149.154.167.51", "Amsterdam, Europe"),
    3: ("149.154.175.100", "Miami, USA"),
    4: ("149.154.167.91", "Amsterdam, Europe"),
    5: ("91.108.56.130", "Singapore, Asia"),
}
SAMPLES = 5
TIMEOUT = 5


async def ping(ip):
    t = time.perf_counter()
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(ip, 443), TIMEOUT)
    except Exception:
        return None
    ms = (time.perf_counter() - t) * 1000
    w.close()
    try:
        await w.wait_closed()
    except Exception:
        pass
    return ms


async def main():
    print(f"{'DC':<5}{'Location':<22}{'Median':>9}{'Best':>9}")
    print("-" * 45)
    results = {}
    for dc, (ip, place) in DCS.items():
        times = [t for t in [await ping(ip) for _ in range(SAMPLES)] if t is not None]
        if times:
            results[dc] = statistics.median(times)
            print(f"DC{dc:<3}{place:<22}{results[dc]:>7.0f}ms{min(times):>7.0f}ms")
        else:
            print(f"DC{dc:<3}{place:<22}{'no reply':>9}")
    if results:
        best = min(results, key=results.get)
        print("-" * 45)
        print(f"Closest to this server: DC{best} ({DCS[best][1]}, about {results[best]:.0f} ms)")
        print("\nNow compare with the line in your bot log:")
        print("  [speed] files are stored on Telegram DC?")
        print("If your files are on a DC that is far from this server (over 100 ms),")
        print("that is the reason for slow speed, and a VPS near that DC will be faster.")


asyncio.run(main())
