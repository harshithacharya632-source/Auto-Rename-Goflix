import re
from html import escape

from pyrogram import Client, filters
from pyrogram.errors import FloodWait

from helper.database import rexbots
from helper.dump import get_dump, set_dump, del_dump

USAGE = (
    "<b>Usage:</b> <code>/setdump -1001234567890</code>\n\n"
    "1. Add this bot to your channel as <b>admin</b> with permission to post.\n"
    "2. Send the channel ID (or @username) with /setdump.\n\n"
    "All your renamed files will also be copied to that channel.\n"
    "/seedump to view, /deldump to remove."
)


@Client.on_message(filters.private & filters.command("setdump"))
async def set_dump_cmd(client, message):
    if len(message.command) < 2:
        return await message.reply_text(USAGE)

    raw = message.command[1].strip()
    target = int(raw) if re.fullmatch(r"-?\d+", raw) else raw

    try:
        chat = await client.get_chat(target)
    except FloodWait as e:
        return await message.reply_text(f"⏳ Too many requests, try again in {e.value}s")
    except Exception:
        return await message.reply_text(
            "❌ I can't find that chat.\nAdd me to the channel as admin first, then send the ID again."
        )

    # a real test message proves the bot can post there
    try:
        await client.send_message(chat.id, "✅ Dump channel connected. Your renamed files will be copied here.")
    except FloodWait as e:
        return await message.reply_text(f"⏳ Too many requests, try again in {e.value}s")
    except Exception as e:
        return await message.reply_text(
            f"❌ I can't post in <b>{escape(chat.title or str(chat.id))}</b>.\nMake me admin with 'Post messages' permission.\n\n<code>{str(e)[:150]}</code>"
        )

    if not await set_dump(rexbots, message.from_user.id, chat.id):
        return await message.reply_text("❌ Send /start first, then set the dump channel again.")
    await message.reply_text(f"✅ Dump channel set: <b>{escape(chat.title or str(chat.id))}</b>\n<code>{chat.id}</code>")


@Client.on_message(filters.private & filters.command(["seedump", "dump"]))
async def see_dump_cmd(client, message):
    cid = await get_dump(rexbots, message.from_user.id)
    if not cid:
        return await message.reply_text("❌ No dump channel set.\n\n" + USAGE)
    try:
        chat = await client.get_chat(cid)
        title = escape(chat.title or str(cid))
    except Exception:
        title = "unknown (check that I am still admin)"
    await message.reply_text(f"📤 Dump channel: <b>{title}</b>\n<code>{cid}</code>")


@Client.on_message(filters.private & filters.command("deldump"))
async def del_dump_cmd(client, message):
    if not await get_dump(rexbots, message.from_user.id):
        return await message.reply_text("❌ You have no dump channel set.")
    await del_dump(rexbots, message.from_user.id)
    await message.reply_text("🗑 Dump channel removed.")
