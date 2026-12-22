import asyncio
try:                                    # faster network loop on Linux VPS; the bot works without it
    import uvloop
    asyncio.set_event_loop_policy(uvloop.EventLoopPolicy())
    asyncio.set_event_loop(asyncio.new_event_loop())    # newer Python (3.12+) needs a loop to exist before Pyrogram is imported
except ImportError:
    pass
import os
import time
import inspect
import pyromod.listen
from datetime import datetime, timedelta
from pytz import timezone
from pyrogram import Client, __version__
from pyrogram.raw.all import layer
from config import Config
from aiohttp import web
from route import web_server
from helper.tasks import MANAGER
from helper import fast_transfer
from helper import task_store
import pyrogram.utils
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, BotCommand, BotCommandScopeChat
# ----------------------------------------
# 𝐌𝐀𝐃𝐄 𝐁𝐘 𝐀𝐁𝐇𝐈
# 𝐓𝐆 𝐈𝐃 : @𝐂𝐋𝐔𝐓𝐂𝐇𝟎𝟎𝟖
# 𝐀𝐍𝐘 𝐈𝐒𝐒𝐔𝐄𝐒 𝐎𝐑 𝐀𝐃𝐃𝐈𝐍𝐆 𝐌𝐎𝐑𝐄 𝐓𝐇𝐈𝐍𝐆𝐬 𝐂𝐀𝐍 𝐂𝐎𝐍𝐓𝐀𝐂𝐓 𝐌𝐄
# --
pyrogram.utils.MIN_CHANNEL_ID = -1007852516352   # accepts new channel IDs (-1003...) for dump channels
# ----------------------------------------
# 𝐌𝐀𝐃𝐄 𝐁𝐘 𝐀𝐁𝐇𝐈
# 𝐓𝐆 𝐈𝐃 : @𝐂𝐋𝐔𝐓𝐂𝐇𝟎𝟎𝟖
# 𝐀𝐍𝐘 𝐈𝐒𝐒𝐔𝐄𝐒 𝐎𝐑 𝐀𝐃𝐃𝐈𝐍𝐆 𝐌𝐎𝐑𝐄 𝐓𝐇𝐈𝐍𝐆𝐬 𝐂𝐀𝐍 𝐂𝐎𝐍𝐓𝐀𝐂𝐓 𝐌𝐄
# --
PORT = Config.PORT

try:
    import tgcrypto  # noqa: F401
    print("TgCrypto: OK (fast encryption)")
except ImportError:
    print("WARNING: TgCrypto is missing. Transfers will be much slower. Run: pip install TgCrypto")

USER_COMMANDS = [
    ("start", "Start the bot"),
    ("settings", "Open settings (prefix, suffix, thumbnail...)"),
    ("done", "Start renaming the files you sent"),
    ("tasks", "Show running tasks"),
    ("clearlist", "Cancel all tasks and clear the list"),
    ("allclear", "Cancel everything and start fresh"),
    ("setprefix", "Set prefix for file names"),
    ("setsuffix", "Set suffix for file names"),
    ("removeword", "Add words to remove from file names"),
    ("words", "Show your remove-words list"),
    ("delword", "Delete one remove-word"),
    ("clear", "Clear prefix and suffix"),
    ("metadata", "Metadata on / off"),
    ("set_caption", "Set a custom caption"),
    ("see_caption", "View your caption"),
    ("del_caption", "Delete your caption"),
    ("view_thumb", "View your thumbnail"),
    ("del_thumb", "Delete your thumbnail"),
    ("setdump", "Set your dump channel"),
    ("seedump", "View your dump channel"),
    ("deldump", "Remove your dump channel"),
    ("myplan", "Check your plan"),
    ("plan", "See premium plans"),
    ("tutorial", "How to rename"),
    ("leaderboard", "Top users"),
]

ADMIN_COMMANDS = [
    ("stats", "Bot stats"),
    ("broadcast", "Broadcast a message (reply to it)"),
    ("ban", "Ban a user"),
    ("unban", "Unban a user"),
    ("banned", "List banned users"),
    ("add_premium", "Add premium to a user"),
    ("remove_premium", "Remove premium from a user"),
    ("premium_users", "List premium users"),
    ("restart", "Restart the bot"),
    ("add_admin", "Add an admin"),
    ("deladmin", "Remove an admin"),
    ("admins", "List admins"),
    ("fsub_mode", "Force-sub mode"),
    ("verify_settings", "Verification settings"),
]

# ----------------------------------------
# 𝐌𝐀𝐃𝐄 𝐁𝐘 𝐀𝐁𝐇𝐈
# 𝐓𝐆 𝐈𝐃 : @𝐂𝐋𝐔𝐓𝐂𝐇𝟎𝟎𝟖
# 𝐀𝐍𝐘 𝐈𝐒𝐒𝐔𝐄𝐒 𝐎𝐑 𝐀𝐃𝐃𝐈𝐍𝐆 𝐌𝐎𝐑𝐄 𝐓𝐇𝐈𝐍𝐆𝐬 𝐂𝐀𝐍 𝐂𝐎𝐍𝐓𝐀𝐂𝐓 𝐌𝐄
# --
async def watch_lag():
    """Writes a log line when the bot could not react for a while (slow buttons)."""
    while True:
        started = time.monotonic()
        await asyncio.sleep(1)
        late = time.monotonic() - started - 1
        if late >= 1:
            print(f"[lag] bot was frozen for {late:.1f}s", flush=True)


class Bot(Client):
    def __init__(self):
        extra = {}
        # newer Pyrogram forks limit parallel transfers to 1 by default, raise it
        if "max_concurrent_transmissions" in inspect.signature(Client.__init__).parameters:
            extra["max_concurrent_transmissions"] = Config.MAX_CONCURRENT_TRANSMISSIONS
        super().__init__(
            name="rexbots",
            api_id=Config.API_ID,
            api_hash=Config.API_HASH,
            bot_token=Config.BOT_TOKEN,
            workers=200,
            plugins={"root": "plugins"},
            sleep_threshold=180,   # FloodWait up to 3 min is handled automatically
            **extra,
        )
        self.start_time = time.time()
        self.premium_client = None
        if Config.STRING_SESSION:
            self.premium_client = Client(
                name="premium_session",
                api_id=Config.API_ID,
                api_hash=Config.API_HASH,
                session_string=Config.STRING_SESSION,
                no_updates=True
            )

# ----------------------------------------
# 𝐌𝐀𝐃𝐄 𝐁𝐘 𝐀𝐁𝐇𝐈
# 𝐓𝐆 𝐈𝐃 : @𝐂𝐋𝐔𝐓𝐂𝐇𝟎𝟎𝟖
# 𝐀𝐍𝐘 𝐈𝐒𝐒𝐔𝐄𝐒 𝐎𝐑 𝐀𝐃𝐃𝐈𝐍𝐆 𝐌𝐎𝐑𝐄 𝐓𝐇𝐈𝐍𝐆𝐬 𝐂𝐀𝐍 𝐂𝐎𝐍𝐓𝐀𝐂𝐓 𝐌𝐄
# --
    async def start(self):
        await super().start()
        fast_transfer.install(self)
        self._lag_watch = asyncio.create_task(watch_lag())
        self._warmup = asyncio.create_task(fast_transfer.prewarm(self))
        if self.premium_client:
            await self.premium_client.start()
            fast_transfer.install(self.premium_client)
            print("Premium Client Started")

        me = await self.get_me()
        self.mention = me.mention
        self.username = me.username
        self.uptime = Config.BOT_UPTIME
        if Config.WEBHOOK:
            app = web.AppRunner(await web_server())
            await app.setup()
            await web.TCPSite(app, "0.0.0.0", PORT).start()
        print(f"{me.first_name} Is Started.....✨️")

        # Continue every file that was still queued or running when the bot last stopped.
        # Runs in the background so the notices below are not delayed by it.
        try:
            from plugins.auto_rename import resume_tasks
            self._resume_job = asyncio.create_task(resume_tasks(self))
        except Exception as e:
            print(f"Could not resume saved tasks: {e}")

        # command menu shown next to the message box (the "Menu" button)
        try:
            await self.set_bot_commands([BotCommand(c, d) for c, d in USER_COMMANDS])
            try:
                await self.set_bot_commands(
                    [BotCommand(c, d) for c, d in USER_COMMANDS + ADMIN_COMMANDS],
                    scope=BotCommandScopeChat(chat_id=Config.OWNER_ID),
                )
            except Exception as e:
                print(f"Owner command menu not set (open the bot once as owner): {e}")
        except Exception as e:
            print(f"Failed to set bot commands: {e}")
        uptime_seconds = int(time.time() - self.start_time)
        uptime_string = str(timedelta(seconds=uptime_seconds))
        for chat_id in [Config.LOG_CHANNEL, Config.SUPPORT_CHAT]:
            try:
                curr = datetime.now(timezone("Asia/Kolkata"))
                date = curr.strftime('%d %B, %Y')
                time_str = curr.strftime('%I:%M:%S %p')
                await self.send_photo(
                    chat_id=chat_id,
                    photo=Config.START_PIC,
                    caption=(
                        "**I ʀᴇsᴛᴀʀᴛᴇᴅ ᴀɢᴀɪɴ !**\n\n"
                        f"ɪ ᴅɪᴅɴ'ᴛ sʟᴇᴘᴛ sɪɴᴄᴇ​: `{uptime_string}`"
                    ),
                    reply_markup=InlineKeyboardMarkup(
                        [[InlineKeyboardButton("ᴜᴘᴅᴀᴛᴇs", url=Config.UPDATES_URL)]]
                    )
                )
            except Exception as e:
                print(f"Failed to send message in chat {chat_id}: {e}")

    async def stop(self, *args):
        # Tasks that fail while the connection closes are NOT real failures: they stay saved
        # and continue on the next start.
        MANAGER.shutting_down = True
        await task_store.clear_running()        # planned stop: does not count as a crash attempt
        if self.premium_client:
            await self.premium_client.stop()
        await super().stop()

Bot().run()
