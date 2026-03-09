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

        try:
            user_id = message.from_user.id
            user = await rexbots.col.find_one({"_id": user_id})

            if user and user.get("ban_status", {}).get("is_banned", False):

                keyboard = InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Contact Admin", url=ADMIN_URL)]]
                )

                return await message.reply_text(
                    "❌ You are banned from using this bot.\n"
                    "If this is a mistake contact admin.",
                    reply_markup=keyboard
                )

        except Exception as e:
            logger.error(f"Ban check error: {e}")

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

            except Exception as e:
                logger.warning(f"FSUB check error: {e}")
                return False

        try:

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

        except Exception as e:
            logger.error(f"Force sub error: {e}")

        return await func(client, message, *args, **kwargs)

    return wrapper


# ------------------------------------------------
# ADMIN CHECK
# ------------------------------------------------

async def check_admin(filter, client, update):

    try:
        user_id = update.from_user.id
        return user_id == OWNER_ID or await rexbots.admin_exist(user_id)

    except Exception as e:
        logger.error(f"Admin check error: {e}")
        return False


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

            except Exception as e:
                logger.warning(f"Membership check error: {e}")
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
            caption="Join required channels to use this bot.",
            reply_markup=InlineKeyboardMarkup(buttons)
        )

    except Exception as e:
        logger.error(f"not_joined error: {e}")
        await temp.edit("⚠️ Error occurred. Please contact admin.")


# ------------------------------------------------
# CLEAR AUTO RENAME
# ------------------------------------------------

@Client.on_message(filters.private & filters.command("clearall"))
@check_ban
@check_fsub
async def clear_all_command(client, message):

    user_id = message.from_user.id

    await rexbots.col.update_one(
        {"_id": user_id},
        {"$unset": {"format_template": ""}}
    )

    await message.reply_text(
        "✅ **Auto Rename Disabled**\n\n"
        "Use `/autorename` to enable again."
    )


# ------------------------------------------------
# AUTO RENAME TEMPLATE
# ------------------------------------------------

@Client.on_message(filters.private & filters.command("autorename"))
@check_ban
@check_fsub
async def auto_rename_command(client, message):

    user_id = message.from_user.id

    parts = message.text.split(maxsplit=1)

    if len(parts) < 2:

        return await message.reply_text(
            "**Usage Example**\n\n"
            "`/autorename {filename} S{season}E{episode} {quality}`\n\n"
            "`/autorename {filename} {quality}`"
        )

    template = parts[1].strip()

    await rexbots.set_format_template(user_id, template)

    await message.reply_text(
        f"✅ **Template Saved**\n\n"
        f"`{template}`\n\n"
        "Now send files to rename."
    )


# ------------------------------------------------
# SET MEDIA TYPE
# ------------------------------------------------

@Client.on_message(filters.private & filters.command("setmedia"))
@check_ban
@check_fsub
async def set_media_command(client, message):

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📄 Document", callback_data="setmedia_document")],
        [InlineKeyboardButton("🎥 Video", callback_data="setmedia_video")]
    ])

    await message.reply_text(
        "Select preferred media type:",
        reply_markup=keyboard
    )


# ------------------------------------------------
# HANDLE MEDIA SELECTION
# ------------------------------------------------

@Client.on_callback_query(filters.regex("^setmedia_"))
async def handle_media_selection(client, callback_query: CallbackQuery):

    try:

        user_id = callback_query.from_user.id
        media_type = callback_query.data.split("_", 1)[1]

        await rexbots.set_media_preference(user_id, media_type)

        await callback_query.answer("Saved")

        await callback_query.message.edit_text(
            f"✅ Media preference set to **{media_type}**"
        )

    except Exception as e:
        logger.error(f"Media callback error: {e}")
        await callback_query.answer("Error occurred", show_alert=True)
