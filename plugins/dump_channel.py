from html import escape

from pyrogram import Client, filters

from helper.database import rexbots
from helper.dump import get_dumps, del_dump, connect_dump

USAGE = (
    "<b>Usage:</b> <code>/setdump -1001234567890</code>\n\n"
    "1. Add this bot to your channel as <b>admin</b> with permission to post.\n"
    "2. Send the channel ID (or @username) with /setdump.\n\n"
    "You can add many channels, one /setdump for each.\n"
    "Renamed files go to these channels only.\n"
    "/seedump to view, <code>/deldump ID</code> to remove one, <code>/deldump all</code> to remove all."
)


@Client.on_message(filters.private & filters.command("setdump"))
async def set_dump_cmd(client, message):
    if len(message.command) < 2:
        return await message.reply_text(USAGE)
    ok, text = await connect_dump(client, rexbots, message.from_user.id, message.command[1])
    await message.reply_text(text)


@Client.on_message(filters.private & filters.command(["seedump", "dump"]))
async def see_dump_cmd(client, message):
    dumps = await get_dumps(rexbots, message.from_user.id)
    if not dumps:
        return await message.reply_text("❌ No dump channel set.\n\n" + USAGE)
    lines = []
    for i, cid in enumerate(dumps, 1):
        try:
            title = escape((await client.get_chat(cid)).title or str(cid))
        except Exception:
            title = "unknown (check that I am still admin)"
        lines.append(f"{i}. <b>{title}</b>\n<code>{cid}</code>")
    await message.reply_text("📤 <b>Your dump channels</b>\n\n" + "\n".join(lines))


@Client.on_message(filters.private & filters.command("deldump"))
async def del_dump_cmd(client, message):
    uid = message.from_user.id
    dumps = await get_dumps(rexbots, uid)
    if not dumps:
        return await message.reply_text("❌ You have no dump channel set.")
    arg = message.command[1].lower() if len(message.command) > 1 else ""
    if arg == "all":
        await del_dump(rexbots, uid)
        return await message.reply_text("🗑 All dump channels removed.")
    if arg.lstrip("-").isdigit() and int(arg) in dumps:
        await del_dump(rexbots, uid, int(arg))
        return await message.reply_text("🗑 Dump channel removed.")
    ids = "\n".join(f"<code>/deldump {d}</code>" for d in dumps)
    await message.reply_text(f"Choose what to remove:\n\n{ids}\n<code>/deldump all</code>")
