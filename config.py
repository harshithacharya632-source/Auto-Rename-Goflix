import re, os, time
id_pattern = re.compile(r'^.\d+$') 
# ----------------------------------------
# --
class Config(object):
    # pyro client config
    API_ID    = os.environ.get("API_ID", "")
    API_HASH  = os.environ.get("API_HASH", "")
    BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
    STRING_SESSION = os.environ.get("STRING_SESSION", "")
    PORT = os.environ.get("PORT", "8980")

    # database config
    DB_NAME = os.environ.get("DB_NAME", "Joogoflixbot")     
    DB_URL  = os.environ.get("DB_URL", "")
 
    # other configs
    ADMIN_URL = "https://t.me/Goflix_AdminBot"
    # ---- your links: change them here and every button uses them ----
    UPDATES_URL   = os.environ.get("UPDATES_URL", "https://t.me/trendi_Backup")
    SUPPORT_URL   = os.environ.get("SUPPORT_URL", "https://t.me/Goflix_AdminBot")
    DEVELOPER_URL = os.environ.get("DEVELOPER_URL", "https://t.me/Goflix_AdminBot")
    FORCE_SUB = os.environ.get("FORCE_SUB", "trendi_Backup").replace("@", "")
    # DUMP_CHANNEL = int(os.environ.get("DUMP_CHANNEL", "-1003605145954"))
    DUMP = False
    BOT_UPTIME  = time.time()
    START_PIC   = os.environ.get("START_PIC", "https://ibb.co/0RQMzgyB")
    LEADERBOARD_PIC = os.environ.get("LEADERBOARD_PIC", "https://ibb.co/0RQMzgyB")
    OWNER_ID = int(os.environ.get("OWNER_ID", ""))
    SUPPORT_CHAT = int(os.environ.get("SUPPORT_CHAT", "-1002954653440"))
    LOG_CHANNEL = int(os.environ.get("LOG_CHANNEL", "-1005630222920"))
    FSUB_PIC = os.environ.get("FSUB_PIC", "")
    BOT_USERNAME = os.environ.get("BOT_USERNAME", "@Autorename_goflixx_bot")
    LEADERBOARD_DELETE_TIMER = 30

    # queue / speed settings
    MAX_PARALLEL_TASKS = int(os.environ.get("MAX_PARALLEL_TASKS", "2"))      # tasks running at once per user
    MAX_QUEUE_FILES = int(os.environ.get("MAX_QUEUE_FILES", "0"))            # files per user queue, 0 = unlimited
    MAX_GLOBAL_TASKS = int(os.environ.get("MAX_GLOBAL_TASKS", "100"))          # tasks running at once for all users
    DOWNLOAD_WORKERS = int(os.environ.get("DOWNLOAD_WORKERS", "10"))         # parallel streams per download
    DOWNLOAD_STALL_TIMEOUT = int(os.environ.get("DOWNLOAD_STALL_TIMEOUT", "30"))  # seconds without data before a stream is dropped and retried
    UPLOAD_WORKERS = int(os.environ.get("UPLOAD_WORKERS", "20"))             # parallel parts per upload
    TRANSFER_CONNECTIONS = int(os.environ.get("TRANSFER_CONNECTIONS", "10"))  # connections to Telegram shared by all downloads and uploads
    MAX_CONCURRENT_TRANSMISSIONS = int(os.environ.get("MAX_CONCURRENT_TRANSMISSIONS", "32"))
    # resume the queue after a restart / redeploy
    RESUME_TASKS = os.environ.get("RESUME_TASKS", "True").strip().lower() in ("1", "true", "yes", "on")
    MAX_RESUME_ATTEMPTS = int(os.environ.get("MAX_RESUME_ATTEMPTS", "5"))   # a task that was RUNNING during this many crashes is dropped
    # wes response configuration     
    WEBHOOK = bool(os.environ.get("WEBHOOK", "True"))
    
    #========================================================================================   
    START_TXT = """<b>ʜᴇʏ! {mention}  

» ɪ ᴀᴍ ᴀᴅᴠᴀɴᴄᴇᴅ ʀᴇɴᴀᴍᴇ ʙᴏᴛ! ᴡʜɪᴄʜ ᴄᴀɴ ᴀᴜᴛᴏʀᴇɴᴀᴍᴇ ʏᴏᴜʀ ғɪʟᴇs ᴡɪᴛʜ ᴄᴜsᴛᴏᴍ ᴄᴀᴘᴛɪᴏɴ ᴀɴᴅ ᴛʜᴜᴍʙɴᴀɪʟ ᴀɴᴅ ᴀʟsᴏ sᴇǫᴜᴇɴᴄᴇ ᴛʜᴇᴍ ᴘᴇʀғᴇᴄᴛʟʏ.I ᴀʟsᴏ ʜᴀᴠᴇ sᴇᴀsᴏɴ, ᴀᴜᴅɪᴏ, ǫᴜᴀʟɪᴛʏ, ᴇᴘɪsᴏᴅᴇ ᴇxᴛʀᴀᴄᴛɪᴏɴ sʏsᴛᴇᴍ ᴀɴᴅ ᴀʟsᴏ sᴜᴘᴘᴏʀᴛs ᴀᴅᴠᴀɴᴄᴇ ғᴇᴀᴛᴜʀᴇs.</b>"""
    
    # NOTE: this text goes through str.format(format_template=...), so it must not contain { or }
    FILE_NAME_TXT = """<b>» <u>File Rename Settings</u></b>

<b>How to rename:</b>
1. Send me your files
2. Send /done

<b>Commands:</b>
➲ /settings - open the settings panel (all options as buttons)
➲ /setprefix TEXT - add text at the start of every file name
➲ /setsuffix TEXT - add text at the end of every file name (before the extension)
➲ /removeword word1, word2 - remove words from file names
➲ /words - show your remove-words list
➲ /delword WORD - delete one word from the list
➲ /clear - clear prefix and suffix
➲ /allclear - cancel all tasks, clear the file list and start fresh

I also remove @tags and t.me links from the names automatically."""

    ABOUT_TXT = f"""<b><blockquote expandable>❍ <u>ᴍʏ ɴᴀᴍᴇ</u> : <b><i>ᴀᴜᴛᴏ ʀᴇɴᴀᴍᴇ</i></b>
❍ ᴅᴇᴠᴇʟᴏᴩᴇʀ : <a href="{DEVELOPER_URL}">ᴄʟɪᴄᴋ ʜᴇʀᴇ</a>
❍ ʟᴀɴɢᴜᴀɢᴇ : <a href="https://www.python.org/">ᴄʟɪᴄᴋ ʜᴇʀᴇ</a>
❍ ᴅᴀᴛᴀʙᴀꜱᴇ : <a href="https://www.mongodb.com/">ᴄʟɪᴄᴋ ʜᴇʀᴇ</a>
❍ ʜᴏꜱᴛᴇᴅ ᴏɴ : <a href="{UPDATES_URL}">ᴄʟɪᴄᴋ ʜᴇʀᴇ</a>
❍ ᴍᴀɪɴ ᴄʜᴀɴɴᴇʟ : <a href="{UPDATES_URL}">ᴄʟɪᴄᴋ ʜᴇʀᴇ</a>

➻ ᴄʟɪᴄᴋ ᴏɴ ᴛʜᴇ ʙᴜᴛᴛᴏɴs ɢɪᴠᴇɴ ʙᴇʟᴏᴡ ғᴏʀ ɢᴇᴛᴛɪɴɢ ʙᴀsɪᴄ ʜᴇʟᴩ ᴀɴᴅ ɪɴғᴏ ᴀʙᴏᴜᴛ ᴍᴇ.</blockquote></b>"""

    
    THUMBNAIL_TXT = """<b><u>» ᴛᴏ ꜱᴇᴛ ᴄᴜꜱᴛᴏᴍ ᴛʜᴜᴍʙɴᴀɪʟ</u></b>
    
➲ /start: ꜱᴇɴᴅ ᴀɴʏ ᴘʜᴏᴛᴏ ᴛᴏ ᴀᴜᴛᴏᴍᴀᴛɪᴄᴀʟʟʏ ꜱᴇᴛ ɪᴛ ᴀꜱ ᴀ ᴛʜᴜᴍʙɴᴀɪʟ..
➲ /del_thumb: ᴜꜱᴇ ᴛʜɪꜱ ᴄᴏᴍᴍᴀɴᴅ ᴛᴏ ᴅᴇʟᴇᴛᴇ ʏᴏᴜʀ ᴏʟᴅ ᴛʜᴜᴍʙɴᴀɪʟ.
➲ /view_thumb: ᴜꜱᴇ ᴛʜɪꜱ ᴄᴏᴍᴍᴀɴᴅ ᴛᴏ ᴠɪᴇᴡ ʏᴏᴜʀ ᴄᴜʀʀᴇɴᴛ ᴛʜᴜᴍʙɴᴀɪʟ.

ɴᴏᴛᴇ: ɪꜰ ɴᴏ ᴛʜᴜᴍʙɴᴀɪʟ ꜱᴀᴠᴇᴅ ɪɴ ʙᴏᴛ ᴛʜᴇɴ, ɪᴛ ᴡɪʟʟ ᴜꜱᴇ ᴛʜᴜᴍʙɴᴀɪʟ ᴏꜰ ᴛʜᴇ ᴏʀɪɢɪɴɪᴀʟ ꜰɪʟᴇ ᴛᴏ ꜱᴇᴛ ɪɴ ʀᴇɴᴀᴍᴇᴅ ꜰɪʟᴇ"""

    CAPTION_TXT = """<b><u>» ᴛᴏ ꜱᴇᴛ ᴄᴜꜱᴛᴏᴍ ᴄᴀᴘᴛɪᴏɴ</u></b>

<b>ᴠᴀʀɪᴀʙʟᴇꜱ :</b>
<code>{filename}</code> - file name
<code>{filesize}</code> - file size
<code>{duration}</code> - duration
<code>{audio}</code> - audio languages available
<code>{subtitle}</code> - subtitle languages available

➲ /set_caption: ᴛᴏ ꜱᴇᴛ ᴀ ᴄᴜꜱᴛᴏᴍ ᴄᴀᴘᴛɪᴏɴ.
➲ /see_caption: ᴛᴏ ᴠɪᴇᴡ ʏᴏᴜʀ ᴄᴜꜱᴛᴏᴍ ᴄᴀᴘᴛɪᴏɴ.
➲ /del_caption: ᴛᴏ ᴅᴇʟᴇᴛᴇ ʏᴏᴜʀ ᴄᴜꜱᴛᴏᴍ ᴄᴀᴘᴛɪᴏɴ.

» ꜰᴏʀ ᴇx:- <code>/set_caption 📕 {filename}

📦 Size: {filesize}
⏰ Duration: {duration}
🔊 Audio: {audio}
💬 Subtitle: {subtitle}</code>

ɪꜰ ɴᴏ ᴄᴀᴘᴛɪᴏɴ ɪꜱ ꜱᴇᴛ, ᴀ ᴅᴇꜰᴀᴜʟᴛ ᴏɴᴇ ꜱʜᴏᴡɪɴɢ ꜱɪᴢᴇ, ᴀᴜᴅɪᴏ ᴀɴᴅ ꜱᴜʙᴛɪᴛʟᴇ ɪꜱ ᴜꜱᴇᴅ."""

    PROGRESS_BAR = """
    
╭━━━━━━━━◉🚀◉━━━━━━━━╮
┃   𝗚𝗢𝗙𝗟𝗜𝗫 𝗣𝗥𝗢𝗖𝗘𝗦𝗦𝗜𝗡𝗚....❱━➣  
┣━━━━━━━━━━━━━━━━━━━━╯
┣⪼ 📦 <b>𝗦𝗜𝗭𝗘</b>: {1} | {2}
┣⪼ 📊 <b>𝗗𝗢𝗡𝗘</b>: {0}%
┣⪼ 🚀 <b>𝗦𝗣𝗘𝗘𝗗</b>: {3}/s
┣⪼ ⏰ <b>𝗘𝗧𝗔</b>: {4}
╰━━━━━━━━◉🔥◉━━━━━━━━╯
"""
    
    
    
    DONATE_TXT = """<blockquote> ᴛʜᴀɴᴋs ғᴏʀ sʜᴏᴡɪɴɢ ɪɴᴛᴇʀᴇsᴛ ɪɴ ᴅᴏɴᴀᴛɪᴏɴ</blockquote>

<b><i>💞  ɪꜰ ʏᴏᴜ ʟɪᴋᴇ ᴏᴜʀ ʙᴏᴛ ꜰᴇᴇʟ ꜰʀᴇᴇ ᴛᴏ ᴅᴏɴᴀᴛᴇ ᴀɴʏ ᴀᴍᴏᴜɴᴛ ₹𝟷𝟶, ₹𝟸𝟶, ₹𝟻𝟶, ₹𝟷𝟶𝟶, ᴇᴛᴄ.</i></b>

ᴅᴏɴᴀᴛɪᴏɴs ᴀʀᴇ ʀᴇᴀʟʟʏ ᴀᴘᴘʀᴇᴄɪᴀᴛᴇᴅ ɪᴛ ʜᴇʟᴘs ɪɴ ʙᴏᴛ ᴅᴇᴠᴇʟᴏᴘᴍᴇɴᴛ

 <u>ʏᴏᴜ ᴄᴀɴ ᴀʟsᴏ ᴅᴏɴᴀᴛᴇ ᴛʜʀᴏᴜɢʜ ᴜᴘɪ</u>

 ᴜᴘɪ ɪᴅ : 404.....

ɪғ ʏᴏᴜ ᴡɪsʜ ʏᴏᴜ ᴄᴀɴ sᴇɴᴅ ᴜs ss
ᴏɴ - 404...."""

    
    HELP_TXT = """<b>ʜᴇʀᴇ ɪꜱ ʜᴇʟᴘ ᴍᴇɴᴜ ɪᴍᴘᴏʀᴛᴀɴᴛ ᴄᴏᴍᴍᴀɴᴅꜱ:

ᴀᴡᴇsᴏᴍᴇ ғᴇᴀᴛᴜʀᴇs🫧

ʀᴇɴᴀᴍᴇ ʙᴏᴛ ɪꜱ ᴀ ʜᴀɴᴅʏ ᴛᴏᴏʟ ᴛʜᴀᴛ ʜᴇʟᴘꜱ ʏᴏᴜ ʀᴇɴᴀᴍᴇ ᴀɴᴅ ᴍᴀɴᴀɢᴇ ʏᴏᴜʀ ꜰɪʟᴇꜱ ᴇꜰꜰᴏʀᴛʟᴇꜱꜱʟʏ.

➲ /settings: ᴏᴘᴇɴ ᴀʟʟ ꜱᴇᴛᴛɪɴɢꜱ (ᴘʀᴇꜰɪx, ꜱᴜꜰꜰɪx, ᴛʜᴜᴍʙɴᴀɪʟ...).
➲ /done: ꜱᴛᴀʀᴛ ʀᴇɴᴀᴍɪɴɢ ᴛʜᴇ ꜰɪʟᴇꜱ ʏᴏᴜ ꜱᴇɴᴛ.
➲ /tasks: ꜱʜᴏᴡ ʀᴜɴɴɪɴɢ ᴛᴀꜱᴋꜱ.
➲ /allclear: ᴄᴀɴᴄᴇʟ ᴇᴠᴇʀʏᴛʜɪɴɢ ᴀɴᴅ ꜱᴛᴀʀᴛ ꜰʀᴇꜱʜ.
➲ /setprefix  /setsuffix: ᴀᴅᴅ ᴛᴇxᴛ ᴛᴏ ꜰɪʟᴇ ɴᴀᴍᴇꜱ.
➲ /removeword: ʀᴇᴍᴏᴠᴇ ᴡᴏʀᴅꜱ ꜰʀᴏᴍ ꜰɪʟᴇ ɴᴀᴍᴇꜱ.
➲ /metadata: ᴛᴜʀɴ ᴏɴ ᴏғғ ᴍᴇᴛᴀᴅᴀᴛᴀ.
➲ /set_caption: ꜱᴇᴛ ᴄᴀᴘᴛɪᴏɴ.
➲ /setdump: ꜱᴇᴛ ʏᴏᴜʀ ᴅᴜᴍᴘ ᴄʜᴀɴɴᴇʟ.
➲ ꜱᴇɴᴅ ᴀ ᴘʜᴏᴛᴏ: ꜱᴀᴠᴇ ɪᴛ ᴀꜱ ʏᴏᴜʀ ᴛʜᴜᴍʙɴᴀɪʟ.</b>"""
#================================================================================


# ----------------------------------------
