# ----------------------------------------
# 𝐌𝐀𝐃𝐄 𝐁𝐘 𝐀𝐁𝐇𝐈
# 𝐓𝐆 𝐈𝐃 : @𝐂𝐋𝐔𝐓𝐂𝐇𝟎𝟎𝟖
# ----------------------------------------

from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery
from pyrogram.enums import ChatAction, ChatMemberStatus
from pyrogram.errors import UserNotParticipant
from datetime import datetime, timedelta
from helper.database import rexbots
from functools import wraps
from config import Config
import asyncio
import logging

logger = logging.getLogger(__name__)

chat_data_cache = {}

ADMIN_URL = Config.ADMIN_URL
FSUB_PIC = Config.FSUB_PIC
BOT_USERNAME = Config.BOT_USERNAME
OWNER_ID = Config.OWNER_ID

FSUB_LINK_EXPIRY = 10


# ------------------------------------------------
# BAN CHECK
# ------------------------------------------------

def check_ban(func):
    @wraps(func)
    async def wrapper(client, message, *args, **kwargs):

        user_id = message.from_user.id
        user = await rexbots.col.find_one({"_id": user_id})

        if user and user.get("ban_status", {}).get("is_banned", False):

            keyboard = InlineKeyboardMarkup(
                [[InlineKeyboardButton("Contact Admin", url=ADMIN_URL)]]
            )

            return await message.reply_text(
                "❌ You are banned from using this bot.\n"
                "If you think this is a mistake contact admin.",
                reply_markup=keyboard
            )

        return await func(client, message, *args, **kwargs)

    return wrapper


# ------------------------------------------------
# FORCE SUB CHECK
# ------------------------------------------------

def check_fsub(func):
    @wraps(func)
    async def wrapper(client, message, *args, **kwargs):

        user_id = message.from_user.id

        async def is_sub(channel_id):

            try:
                member = await client.get_chat_member(channel_id, user_id)

                return member.status in {
                    ChatMemberStatus.OWNER,
                    ChatMemberStatus.ADMINISTRATOR,
                    ChatMemberStatus.MEMBER
                }

            except UserNotParticipant:

                mode = await rexbots.get_channel_mode(channel_id)

                if mode == "on":
                    exists = await rexbots.req_user_exist(channel_id, user_id)
                    return exists

                return False

            except Exception:
                return False

        channels = await rexbots.show_channels()

        if not channels or user_id == OWNER_ID:
            return await func(client, message, *args, **kwargs)

        for cid in channels:

            if not await is_sub(cid):

                mode = await rexbots.get_channel_mode(cid)

                if mode == "on":
                    await asyncio.sleep(2)

                    if await is_sub(cid):
                        continue

                return await not_joined(client, message)

        return await func(client, message, *args, **kwargs)

    return wrapper


# ------------------------------------------------
# NOT JOINED MESSAGE
# ------------------------------------------------

async def not_joined(client: Client, message: Message):

    temp = await message.reply("Checking subscription...")

    user_id = message.from_user.id
    buttons = []

    try:

        channels = await rexbots.show_channels()

        for chat_id in channels:

            await message.reply_chat_action(ChatAction.TYPING)

            try:
                member = await client.get_chat_member(chat_id, user_id)

                is_member = member.status in {
                    ChatMemberStatus.OWNER,
                    ChatMemberStatus.ADMINISTRATOR,
                    ChatMemberStatus.MEMBER
                }

            except UserNotParticipant:
                is_member = False

            except Exception:
                is_member = False

            if not is_member:

                if chat_id in chat_data_cache:
                    data = chat_data_cache[chat_id]
                else:
                    data = await client.get_chat(chat_id)
                    chat_data_cache[chat_id] = data

                name = data.title

                if data.username:
                    link = f"https://t.me/{data.username}"
                else:
                    invite = await client.create_chat_invite_link(
                        chat_id,
                        expire_date=datetime.utcnow() + timedelta(seconds=FSUB_LINK_EXPIRY)
                    )
                    link = invite.invite_link

                buttons.append([InlineKeyboardButton(name, url=link)])

        buttons.append([
            InlineKeyboardButton(
                "I've Joined",
                url=f"https://t.me/{BOT_USERNAME}?start=true"
            )
        ])

        await temp.delete()

        await message.reply_photo(
            photo=FSUB_PIC,
            caption="Join required channels to use the bot.",
            reply_markup=InlineKeyboardMarkup(buttons)
        )

    except Exception as e:

        await temp.edit(f"Error: {e}")


# ------------------------------------------------
# CALLBACK HANDLER (THIS FIXES YOUR ERROR)
# ------------------------------------------------

@Client.on_callback_query()
async def cb_handler(client: Client, query: CallbackQuery):

    data = query.data

    try:

        # MEDIA SELECTION
        if data.startswith("setmedia_"):

            user_id = query.from_user.id
            media_type = data.split("_", 1)[1]

            await rexbots.set_media_preference(user_id, media_type)

            await query.answer("Saved")

            await query.message.edit_text(
                f"✅ Media preference set to **{media_type}**"
            )

    except Exception as e:

        logger.error(f"Callback error: {e}")
        await query.answer("Error occurred", show_alert=True)
