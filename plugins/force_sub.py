```python
# pyrogram imports
from pyrogram import Client, filters, enums
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from pyrogram.errors import UserNotParticipant

# config import
from config import Config


# -----------------------------------------------------
# CHECK SUBSCRIPTION
# -----------------------------------------------------
async def is_subscribed(client, user_id):

    if not Config.FORCE_SUB:
        return True

    try:
        user = await client.get_chat_member(Config.FORCE_SUB, user_id)

        if user.status in [
            enums.ChatMemberStatus.MEMBER,
            enums.ChatMemberStatus.ADMINISTRATOR,
            enums.ChatMemberStatus.OWNER
        ]:
            return True

    except UserNotParticipant:
        pass

    return False


# -----------------------------------------------------
# FORCE SUB MESSAGE
# -----------------------------------------------------
async def forces_sub(client, message):

    buttons = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "📢 Join Channel",
                    url=f"https://t.me/{Config.FORCE_SUB}"
                )
            ],
            [
                InlineKeyboardButton(
                    "🔄 Try Again",
                    callback_data="checksub"
                )
            ]
        ]
    )

    text = (
        "❗ **You must join our update channel to use this bot**\n\n"
        "👉 Join the channel and press **Try Again**."
    )

    return await message.reply_text(text, reply_markup=buttons)


# -----------------------------------------------------
# CALLBACK CHECK
# -----------------------------------------------------
@Client.on_callback_query(filters.regex("checksub"))
async def checksub(client, query):

    user_id = query.from_user.id

    if await is_subscribed(client, user_id):

        await query.message.edit_text(
            "✅ Subscription verified!\n\nSend your file again."
        )

    else:

        await query.answer(
            "❌ You still haven't joined the channel!",
            show_alert=True
        )
```
