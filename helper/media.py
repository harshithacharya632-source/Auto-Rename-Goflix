import asyncio
import json
import logging
import os
import re
from html import escape

from helper.utils import humanbytes, convert

logger = logging.getLogger(__name__)

LANGS = {
    "hin": "Hindi", "eng": "English", "tam": "Tamil", "tel": "Telugu", "kan": "Kannada",
    "mal": "Malayalam", "ben": "Bengali", "mar": "Marathi", "pan": "Punjabi", "guj": "Gujarati",
    "urd": "Urdu", "jpn": "Japanese", "kor": "Korean", "chi": "Chinese", "zho": "Chinese",
    "spa": "Spanish", "fre": "French", "fra": "French", "ger": "German", "deu": "German",
    "rus": "Russian", "ara": "Arabic", "por": "Portuguese", "ita": "Italian", "tha": "Thai",
    "ind": "Indonesian", "may": "Malay", "msa": "Malay", "tur": "Turkish", "vie": "Vietnamese",
    "fil": "Filipino", "nep": "Nepali", "sin": "Sinhala", "per": "Persian", "fas": "Persian",
    "heb": "Hebrew", "pol": "Polish", "dut": "Dutch", "nld": "Dutch", "swe": "Swedish",
    "gre": "Greek", "ell": "Greek", "ukr": "Ukrainian", "rum": "Romanian", "ron": "Romanian",
    "en": "English", "hi": "Hindi", "ta": "Tamil", "te": "Telugu", "kn": "Kannada",
    "ml": "Malayalam", "bn": "Bengali", "ja": "Japanese", "ko": "Korean", "zh": "Chinese",
    "es": "Spanish", "fr": "French", "de": "German", "ru": "Russian", "ar": "Arabic",
}

_ffmpeg_ver = None


# -------------------------------------------------------------
# SAFE CAPTION FORMAT  ({unknown} and stray braces never crash)
# -------------------------------------------------------------
def safe_format(template, **kw):
    return re.sub(
        r"\{(\w+)\}",
        lambda m: str(kw[m.group(1)]) if m.group(1) in kw else m.group(0),
        template,
    )


# -------------------------------------------------------------
# FFPROBE  (non-blocking)
# -------------------------------------------------------------
_NAMES = sorted({v for v in LANGS.values()}, key=len, reverse=True)
_NAME_RE = re.compile(r"\b(" + "|".join(re.escape(n) for n in _NAMES) + r")\b", re.I)
_CODE_RE = re.compile(r"\b(eng|hin|tam|tel|mal|kan|jpn|kor)\b", re.I)
_JUNK_RE = re.compile(
    r"(https?://\S+|www\.\S+|t\.me/\S+|@\w+|\b[\w-]+\.(?:com|net|org|re|in|xyz|to|cc|co|me|tv|vip|ws|ink|wtf|info|site|club|pro|biz|lol)\b)",
    re.I,
)


def _track_lang(stream):
    """
    Returns a language name for the track, or None.
    Channel names, links and other titles are never shown: only real languages.
    """
    tags = {str(k).lower(): str(v) for k, v in (stream.get("tags") or {}).items()}
    code = tags.get("language", "").lower().strip()
    if code in LANGS:
        return LANGS[code]
    if re.fullmatch(r"[a-z]{3}", code) and code != "und":
        return code.upper()
    title = _JUNK_RE.sub(" ", tags.get("title", ""))        # drop links / @channels first
    m = _NAME_RE.search(title)
    if m:
        return next(n for n in _NAMES if n.lower() == m.group(1).lower())
    m = _CODE_RE.search(title)
    if m:
        return LANGS[m.group(1).lower()]
    return None


async def probe(path):
    info = {"ok": False, "duration": 0, "audio": [], "subtitle": [], "has_video": False, "width": 0, "height": 0,
            "audio_count": 0, "subtitle_count": 0}
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", path,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=90)
        if proc.returncode != 0:
            return info
        data = json.loads(out.decode("utf-8", "ignore") or "{}")
    except asyncio.CancelledError:
        if proc and proc.returncode is None:
            proc.kill()
        raise
    except Exception as e:
        logger.warning(f"ffprobe failed: {e!r}")
        if proc and proc.returncode is None:
            proc.kill()
        return info

    audio, subs = [], []
    for st in data.get("streams", []):
        kind = st.get("codec_type")
        if kind == "audio":
            info["audio_count"] += 1
            lang = _track_lang(st)
            if lang:
                audio.append(lang)
        elif kind == "subtitle":
            info["subtitle_count"] += 1
            lang = _track_lang(st)
            if lang:
                subs.append(lang)
        elif kind == "video" and not (st.get("disposition") or {}).get("attached_pic"):
            if not info["has_video"]:
                info["width"] = int(st.get("width") or 0)
                info["height"] = int(st.get("height") or 0)
            info["has_video"] = True

    try:
        info["duration"] = int(float((data.get("format") or {}).get("duration") or 0))
    except (TypeError, ValueError):
        pass
    info["audio"] = list(dict.fromkeys(audio))
    info["subtitle"] = list(dict.fromkeys(subs))
    info["ok"] = bool(data.get("streams"))
    return info


# -------------------------------------------------------------
# CAPTION
# -------------------------------------------------------------
def build_caption(template, name, size_bytes, info):
    """
    Variables for custom captions: {filename} {filesize} {duration} {audio} {subtitle}
    Returns (caption, use_html). With no custom caption, a default one is built that
    shows size, duration, audio tracks and subtitle tracks.
    """
    size = humanbytes(size_bytes)
    duration = convert(info["duration"]) if info["duration"] else ""
    audio = ", ".join(info["audio"]) or ("Unknown" if info["audio_count"] else "N/A")
    subtitle = ", ".join(info["subtitle"]) or (
        "Unknown" if info["subtitle_count"] else ("None" if info["ok"] else "N/A"))

    if template:
        text = safe_format(
            template, filename=name, filesize=size, duration=duration,
            audio=audio, subtitle=subtitle, audios=audio, subtitles=subtitle,
        )
        return text[:1024], False

    lines = [f"<code>{escape(name)}</code>", "", f"📦 <b>Size :</b> {escape(size)}"]
    if duration:
        lines.append(f"⏱ <b>Duration :</b> {duration}")
    if info["audio_count"]:
        lines.append(f"🔊 <b>Audio :</b> {escape(audio)}")
    if info["has_video"]:
        lines.append(f"💬 <b>Subtitle :</b> {escape(subtitle)}")
    return "\n".join(lines)[:1024], True


# -------------------------------------------------------------
# METADATA (FFmpeg, stream copy, no re-encode)
# -------------------------------------------------------------
async def ffmpeg_version():
    global _ffmpeg_ver
    if _ffmpeg_ver:
        return _ffmpeg_ver
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-version",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
        m = re.search(r"version\s+(\S+)", out.decode("utf-8", "ignore"))
        _ffmpeg_ver = m.group(1).split("-")[0] if m else "N/A"
    except Exception:
        _ffmpeg_ver = "N/A"
    return _ffmpeg_ver


async def load_meta(db, uid):
    """Returns the user's metadata fields if metadata is ON, otherwise None."""
    try:
        flag = await db.get_metadata(uid)
        if str(flag).lower() not in ("on", "true", "1"):
            return None
        return {
            "title": await db.get_title(uid),
            "author": await db.get_author(uid),
            "artist": await db.get_artist(uid),
            "video": await db.get_video(uid),
            "audio": await db.get_audio(uid),
            "subtitle": await db.get_subtitle(uid),
            "encoded_by": await db.get_encoded_by(uid),
            "custom_tag": await db.get_custom_tag(uid),
        }
    except Exception as e:
        logger.warning(f"metadata settings not available for {uid}: {e!r}")
        return None


async def apply_metadata(path, meta, on_bytes):
    """
    Rewrites tags with -c copy into a temp file, then swaps it in.
    on_bytes(total_written) is called while ffmpeg runs (memory only).
    Returns True on success. On failure the original file is kept untouched.
    """
    base, ext = os.path.splitext(path)
    tmp = f"{base}.meta{ext}"
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostats",
           "-progress", "pipe:1", "-i", path]
    if ext.lower() == ".mkv":
        cmd += ["-map", "0"]
    else:
        cmd += ["-map", "0:v?", "-map", "0:a?", "-map", "0:s?"]
    cmd += ["-c", "copy"]

    for key, val in (("title", meta.get("title")), ("author", meta.get("author")),
                     ("artist", meta.get("artist")), ("encoded_by", meta.get("encoded_by")),
                     ("comment", meta.get("custom_tag"))):
        if val:
            cmd += ["-metadata", f"{key}={val}"]
    for stream, key in (("v", "video"), ("a", "audio"), ("s", "subtitle")):
        if meta.get(key):
            cmd += [f"-metadata:s:{stream}", f"title={meta[key]}"]
    cmd.append(tmp)

    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)

        async def read_progress():
            while True:
                line = await proc.stdout.readline()
                if not line:
                    return
                if line.startswith(b"total_size="):
                    try:
                        on_bytes(int(line.split(b"=", 1)[1]))
                    except ValueError:
                        pass

        _, err, _ = await asyncio.gather(read_progress(), proc.stderr.read(), proc.wait())
        if proc.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 0:
            os.replace(tmp, path)
            return True
        logger.warning(f"ffmpeg metadata failed: {err.decode('utf-8', 'ignore')[-300:]}")
        return False
    except asyncio.CancelledError:
        if proc and proc.returncode is None:
            proc.kill()
        raise
    except Exception as e:
        logger.warning(f"ffmpeg metadata error: {e!r}")
        return False
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# -------------------------------------------------------------
# THUMBNAIL  (Telegram needs a small JPEG, max 320px and under 200 KB)
# -------------------------------------------------------------
async def make_thumb(src, dst):
    """Resizes any image to a valid Telegram thumbnail. Returns True on success."""
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-loglevel", "error", "-i", src,
            "-vf", "scale=w=320:h=320:force_original_aspect_ratio=decrease",
            "-frames:v", "1", "-q:v", "5", dst,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=30)
        return proc.returncode == 0 and os.path.exists(dst) and 0 < os.path.getsize(dst) < 200 * 1024
    except asyncio.CancelledError:
        if proc and proc.returncode is None:
            proc.kill()
        raise
    except Exception as e:
        logger.warning(f"thumbnail resize failed: {e!r}")
        if proc and proc.returncode is None:
            proc.kill()
        return False
