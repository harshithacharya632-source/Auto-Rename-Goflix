from html import escape

from pyrogram import Client, filters

from helper.database import rexbots
from helper.dump import get_dump, del_dump, connect_dump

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
    ok, text = await connect_dump(client, rexbots, message.from_user.id, message.command[1])
    await message.reply_text(text)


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
