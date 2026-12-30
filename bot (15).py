import asyncio
import itertools
import json
import logging
import os
import random
import re
import subprocess
import ast
import difflib
import glob
import operator
import string
import sys
import threading
import time
import urllib.error
import zlib
import urllib.request
from urllib.parse import quote, unquote
from collections import defaultdict
from html import escape as esc, unescape
from typing import Dict, List, Optional

import psutil
from dotenv import load_dotenv
from pyrogram import Client, filters, idle
from pyrogram.enums import ChatMemberStatus, ChatMembersFilter, ChatType, ParseMode
from pyrogram.errors import (
    FloodWait,
    MessageNotModified,
    PasswordHashInvalid,
    PhoneCodeExpired,
    PhoneCodeInvalid,
    PhoneNumberInvalid,
    SessionPasswordNeeded,
    UserAlreadyParticipant,
)
from pyrogram.types import (
    ChatPermissions,
    InlineKeyboardButton as IKB,
    InlineKeyboardMarkup as IKM,
    Message,
)
from pytgcalls import PyTgCalls
from pytgcalls import filters as fl
from pytgcalls.types import AudioQuality, MediaStream, Update, VideoQuality


def _update_ytdlp(timeout: int = 180) -> bool:
    """yt-dlp ko latest version par update karta hai. True = update hua / chala."""
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-U", "--quiet",
             "--disable-pip-version-check", "yt-dlp[default]"],
            capture_output=True, text=True, timeout=timeout,
        )
        return r.returncode == 0
    except Exception as e:
        print(f"yt-dlp auto-update skip: {e}")
        return False


if os.getenv("AUTO_UPDATE_YTDLP", "1") != "0":
    _update_ytdlp()

from yt_dlp import YoutubeDL

load_dotenv()

# ───────────────────────── CONFIG ─────────────────────────
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
MUSIC_API_BASE = os.getenv(
    "MUSIC_API_BASE", "https://api.typetube.xyz"
).rstrip("/")
MUSIC_API_KEY = os.getenv("MUSIC_API_KEY", "")
COOKIES_FILE = os.getenv("COOKIES_FILE", "")
_yt_cookies = os.getenv("YT_COOKIES", "").strip()
if _yt_cookies:  # Railway: cookies ka poora text variable mein paste karein
    with open("/tmp/yt_cookies.txt", "w", encoding="utf-8") as _f:
        _f.write("# Netscape HTTP Cookie File\n")
        for _line in _yt_cookies.splitlines():
            _p = _line.split(None, 6)  # paste mein tab space ban jaye to bhi chale
            if len(_p) >= 6 and _p[1] in ("TRUE", "FALSE"):
                _f.write("\t".join(_p + [""] * (7 - len(_p))) + "\n")
    COOKIES_FILE = "/tmp/yt_cookies.txt"
if COOKIES_FILE.startswith("/etc/secrets/") and os.path.exists(COOKIES_FILE):
    # Render secret file read-only hoti hai, yt-dlp ko likhne layak copy chahiye
    with open(COOKIES_FILE, "rb") as _src, open("/tmp/yt_cookies.txt", "wb") as _dst:
        _dst.write(_src.read())
    COOKIES_FILE = "/tmp/yt_cookies.txt"
DATA_DIR = os.getenv("DATA_DIR", ".")
LOG_GROUP_ID = int(os.getenv("LOG_GROUP_ID") or os.getenv("LOGGER_ID") or 0)
ENV_SESSION = os.getenv("SESSION_STRING", "").strip()
os.makedirs(DATA_DIR, exist_ok=True)
SESSION_FILE = os.path.join(DATA_DIR, "assistant_session.json")
LOG_FILE = os.path.join(DATA_DIR, "log.txt")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    handlers=[logging.StreamHandler(), logging.FileHandler(LOG_FILE)],
)
log = logging.getLogger("MusicBot")

MAIN_LOOP = None
_last_err = [0.0]


_err_seen: Dict[str, float] = {}


class TgErrHandler(logging.Handler):
    """ERROR logs ko log group me simple bhasha me bhejta hai (same error 2 min me ek hi baar)."""

    def emit(self, record):
        try:
            if record.levelno < logging.ERROR or MAIN_LOOP is None:
                return
            if record.name.startswith("pyrogram") and record.name != "pyrogram.dispatcher":
                return
            exc = record.exc_info[1] if record.exc_info else None
            where = getattr(record, "where", "")
            key = f"{where}|{type(exc).__name__}|{str(exc or record.getMessage())[:60]}"
            now = time.time()
            if now - _err_seen.get(key, 0) < 120 or now - _last_err[0] < 1:
                return
            _err_seen[key] = _last_err[0] = now
            if len(_err_seen) > 200:
                _err_seen.clear()
            asyncio.run_coroutine_threadsafe(
                _tg_error_log(self.format(record), exc, record.getMessage(), where,
                              getattr(record, "chat_id", None)), MAIN_LOOP)
        except Exception:
            pass


_eh = TgErrHandler()
_eh.setFormatter(logging.Formatter("%(name)s | %(message)s"))
log.addHandler(_eh)
logging.getLogger("pyrogram.dispatcher").addHandler(_eh)



if not (API_ID and API_HASH and BOT_TOKEN and OWNER_ID):
    raise SystemExit("❌ Please set API_ID, API_HASH, BOT_TOKEN and OWNER_ID!")

SUDO = {OWNER_ID} | {
    int(x)
    for x in os.getenv("SUDO_USERS", "").replace(",", " ").split()
    if x.lstrip("-").isdigit()
}

OWNER_URL = "https://t.me/ll_YOUR_NAGUMO_ll"
WEBSITE_URL = "https://ashish-intro-web.netlify.app/"
SUPPORT_URL = "https://t.me/ll_ASHISH_SUPPORT_ll"
NETWORK_URL = "https://t.me/RGN_NET"
TUNES_URL = "https://ashish-tunexsiesta-music.netlify.app"
HOME_URL = "https://t.me/+gCQ4kgEvubliYzA1"
# Player card ke video (catbox)
CATBOX_FIRST = "https://files.catbox.moe/9mwmbg.mp4"  # VC ka 1st song
CATBOX_NEXT = "https://files.catbox.moe/9mwmbg.mp4"   # 2nd song se aage (alag video chahiye to yahan badlo)
START_TIME = time.time()
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) MusicBot/1.0"}
YT_ID_RE = re.compile(r"(?:v=|youtu\.be/|/live/|/shorts/|/embed/)([A-Za-z0-9_-]{11})")
BOT_NAME = "Music Bot"
BOT_USER = ""


# ───────────────────────── STORE (JSON) ─────────────────────────
MONGO_URI = os.getenv("MONGO_DB_URI", "").strip()
_mongo_col = None
_mongo_next_try = 0.0
_mongo_lock = threading.Lock()


def _mongo():
    """MongoDB collection (agar MONGO_DB_URI set hai), warna None."""
    global _mongo_col, _mongo_next_try
    if _mongo_col is None and MONGO_URI and time.time() >= _mongo_next_try:
        try:
            from pymongo import MongoClient
            cli = MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)
            cli.admin.command("ping")
            _mongo_col = cli["musicbot"]["store"]
            logging.getLogger("MusicBot").info("✅ MongoDB connected")
        except Exception as e:
            _mongo_next_try = time.time() + 60
            logging.getLogger("MusicBot").error("MongoDB connect failed: %s", e)
    return _mongo_col


def _push_mongo(d: dict):
    col = _mongo()
    if col is None:
        return
    with _mongo_lock:
        try:
            col.replace_one({"_id": "main"}, {**d, "_id": "main"}, upsert=True)
        except Exception as e:
            logging.getLogger("MusicBot").warning("mongo save fail: %s", e)


class Store:
    SETS = ("bl_chats", "bl_users", "gbanned", "chats", "users", "sudo_users", "autoplay_chats")

    def __init__(self, path: str):
        self.path = path
        d = {}
        from_mongo = False
        col = _mongo()
        if col is not None:
            try:
                d = col.find_one({"_id": "main"}) or {}
                from_mongo = bool(d)
            except Exception as e:
                logging.getLogger("MusicBot").warning("mongo load fail: %s", e)
                d = {}
        if not d:
            try:
                with open(path) as f:
                    d = json.load(f)
            except Exception:
                pass
        for k in self.SETS:
            setattr(self, k, set(d.get(k, [])))
        self.auth = {int(k): set(v) for k, v in d.get("auth", {}).items()}
        self.cplay = {int(k): v for k, v in d.get("cplay", {}).items()}
        self.photo = d.get("photo", "")
        self.sticker = d.get("sticker", "")  # /start par pehle bhejne wala sticker (file_id)
        self.maintenance = d.get("maintenance", False)
        self.logger = d.get("logger", False)
        self.session = d.get("session", "")
        self.afk = {int(k): v for k, v in d.get("afk", {}).items()}
        self._reset_ap = os.getenv("RESET_AUTOPLAY") == "1"
        if self._reset_ap:  # env RESET_AUTOPLAY=1 ke saath ek baar chalao: sab chats me autoplay OFF
            self.autoplay_chats = set()
        if _mongo() is not None and not from_mongo:  # pehli baar: JSON data Mongo me daalo
            threading.Thread(target=_push_mongo, args=(self._dump(),), daemon=True).start()

    def _dump(self) -> dict:
        d = {k: list(getattr(self, k)) for k in self.SETS}
        d["auth"] = {str(k): list(v) for k, v in self.auth.items()}
        d["cplay"] = {str(k): v for k, v in self.cplay.items()}
        d["photo"] = self.photo
        d["sticker"] = self.sticker
        d["maintenance"] = self.maintenance
        d["logger"] = self.logger
        d["session"] = self.session
        d["afk"] = {str(k): v for k, v in self.afk.items()}
        return d

    def save(self):
        d = self._dump()
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, self.path)
        if MONGO_URI:
            threading.Thread(target=_push_mongo, args=(d,), daemon=True).start()


store = Store(os.path.join(DATA_DIR, "store.json"))
if store._reset_ap:
    store.save()
SUDO |= set(store.sudo_users)


async def _is_sudo(_, __, m):
    return bool(m.from_user and m.from_user.id in SUDO)


SUDO_F = filters.create(_is_sudo)  # /addsudo ke baad restart ki zaroorat nahi

# ───────────────────────── CLIENTS / STATE ─────────────────────────
bot = Client(
    "music_bot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
    parse_mode=ParseMode.HTML,
)
assistant: Optional[Client] = None
calls: Optional[PyTgCalls] = None

queues: Dict[int, List[dict]] = {}
first_card_sent: set = set()  # jin VC me is session ka 1st card ja chuka hai
notify: Dict[int, int] = {}  # vc chat -> chat jaha message bhejna hai
loops: Dict[int, int] = {}
speeds: Dict[int, float] = {}
login_state: Dict[int, dict] = {}
watchers: Dict[int, asyncio.Task] = {}
last_wd: Dict[int, float] = {}
locks = defaultdict(asyncio.Lock)
TID = itertools.count(1)
seen_users: Dict[int, Dict[int, object]] = defaultdict(dict)  # chat -> recent speakers
fail_streak: Dict[int, int] = defaultdict(int)  # lagataar play fail (spam/loop rokne ke liye)
_err_last: Dict[int, float] = {}  # chat -> last error message time


# ───────────────────────── SMALL HELPERS ─────────────────────────
MONO = str.maketrans("0123456789", "𝟶𝟷𝟸𝟹𝟺𝟻𝟼𝟽𝟾𝟿")


AUDIO_Q = getattr(AudioQuality, os.getenv("AUDIO_QUALITY", "HIGH").upper(), AudioQuality.HIGH)


def mono(x) -> str:
    return str(x).translate(MONO)


def qt(text: str) -> str:
    return f"<blockquote expandable>{text}</blockquote>"


def mention(u) -> str:
    if not u:
        return "ᴜsᴇʀ"
    return f'<a href="tg://user?id={u.id}">{esc(u.first_name or "User")}</a>'


def short_title(t: str, n: int = 23) -> str:
    """'Kudi Nu Nachne De:Angrezi Medium|Anushka,...' -> 'Kudi Nu Nachne De:'"""
    t = (t or "").strip().split("|")[0].strip()
    if ":" in t[:n + 20]:
        t = t[:t.index(":") + 1]
    return t[:n]


def fmt_mmss(sec) -> str:
    sec = max(0, int(sec or 0))
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def close_kb() -> IKM:
    return IKM([[IKB("✧ ᴄʟᴏsᴇ ✧", callback_data="cls:x")]])


def fmt_duration(sec) -> str:
    if not sec:
        return "0:00"
    sec = int(sec)
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def run(fn, *a):
    return asyncio.get_running_loop().run_in_executor(None, fn, *a)


def _bot_api(method: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read() or b"{}")
        except Exception:
            return {"ok": False}
    except Exception as e:
        return {"ok": False, "description": str(e)}


async def send_colored(chat_id: int, text: str, rows: list, reply_to: int = None):
    """Coloured (red/danger) inline buttons Bot API se. Na chale to normal buttons."""
    payload = {
        "chat_id": chat_id, "text": text, "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},
        "reply_markup": {"inline_keyboard": rows},
    }
    if reply_to:
        payload["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    r = await run(_bot_api, "sendMessage", payload)
    if not r.get("ok"):
        log.warning("colored send fail: %s", r)
        for row in rows:
            for b in row:
                b.pop("style", None)
        r = await run(_bot_api, "sendMessage", payload)
    if not r.get("ok"):
        kb = IKM([[IKB(b["text"], url=b.get("url"), callback_data=b.get("callback_data")) for b in row] for row in rows])
        return await bot.send_message(chat_id, text, reply_markup=kb,
                                      disable_web_page_preview=True)
    return r


async def safe_delete(msg):
    try:
        await msg.delete()
    except Exception:
        pass


async def rsay(m: Message, text: str, **kw):
    """Reply without quoting (the command message may already be deleted)."""
    return await m.reply_text(text, quote=False, **kw)


P, S, D = "primary", "success", "danger"  # blue, green, red
NOPREVIEW = {"is_disabled": True}


async def bapi(method: str, **payload):
    res = await run(_bot_api, method, payload)
    if not res.get("ok"):
        raise RuntimeError(res.get("description", "Bot API error"))
    return res["result"]


def B(text: str, url: str = None, cb: str = None, style: str = None) -> dict:
    d = {"text": text}
    if url:
        d["url"] = url
    if cb:
        d["callback_data"] = cb
    if style:
        d["style"] = style
    return d


def KB(rows: list) -> dict:
    return {"inline_keyboard": rows}


def sys_stats() -> str:
    up = int(time.time() - START_TIME)
    h, rem = divmod(up, 3600)
    m, s = divmod(rem, 60)
    return (
        f"➥ᴜᴘᴛɪᴍᴇ: {mono(h)}ʜ:{mono(m)}ᴍ:{mono(s)}\n"
        f"➥sᴇʀᴠᴇʀ sᴛᴏʀᴀɢᴇ: {mono(psutil.disk_usage('/').percent)}%\n"
        f"➥ᴄᴘᴜ ʟᴏᴀᴅ: {mono(psutil.cpu_percent())}%\n"
        f"➥ʀᴀᴍ ᴄᴏɴsᴜᴍᴘᴛɪᴏɴ: {mono(psutil.virtual_memory().percent)}%"
    )


def save_session(session: str) -> None:
    store.session = session
    store.save()
    with open(SESSION_FILE, "w") as f:
        json.dump({"session": session}, f)


def load_session() -> Optional[str]:
    if ENV_SESSION:
        return ENV_SESSION
    if store.session:
        return store.session
    if os.path.exists(SESSION_FILE):
        with open(SESSION_FILE) as f:
            return json.load(f).get("session")
    return None


async def log_event(text: str):
    log.info(text)
    if not store.logger:
        return
    try:
        await bot.send_message(LOG_GROUP_ID or OWNER_ID, f"📝 {text}")
    except Exception:
        pass


def assistant_ready() -> bool:
    return assistant is not None and calls is not None


# ───────────────────────── MUSIC API / YT-DLP ─────────────────────────
def _ydl_opts(**extra) -> dict:
    o = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True}
    if COOKIES_FILE and os.path.exists(COOKIES_FILE):
        o["cookiefile"] = COOKIES_FILE
    o.update(extra)
    return o


_meta_cache: Dict[str, tuple] = {}


def _meta(query: str) -> dict:
    """Same query dobara aaye to YouTube search dobara nahi (1 ghanta cache)."""
    key = query.strip().lower()
    c = _meta_cache.get(key)
    if c and time.time() - c[0] < 3600:
        return dict(c[1])
    res = _meta_raw(query)
    if len(_meta_cache) > 300:
        _meta_cache.clear()
    _meta_cache[key] = (time.time(), res)
    return dict(res)


def _meta_raw(query: str) -> dict:
    m = YT_ID_RE.search(query)
    try:  # tez raasta: YouTube web API (yt-dlp se kaafi jaldi), fail ho to purana tareeka
        if not query.startswith("http"):
            for e in _yt_search_web(query, 5):
                if e.get("id") and e.get("title") and e.get("duration"):
                    vid = e["id"]
                    return {"vid": vid, "title": e["title"], "duration": e["duration"],
                            "link": f"https://youtu.be/{vid}",
                            "thumb": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"}
        elif m:
            title, dur = _yt_video_info(m.group(1))
            vid = m.group(1)
            return {"vid": vid, "title": title, "duration": dur, "link": f"https://youtu.be/{vid}",
                    "thumb": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"}
    except Exception as e:
        log.info("fast meta skip: %s", e)
    target = query if query.startswith("http") else f"ytsearch1:{query}"
    try:
        with YoutubeDL(_ydl_opts(extract_flat=True)) as ydl:
            info = ydl.extract_info(target, download=False)
            if "entries" in info:
                info = info["entries"][0]
        vid = info.get("id") or (m.group(1) if m else None)
        title = info.get("title") or vid
        dur = info.get("duration")
    except Exception:
        if not m:
            raise
        vid, title, dur = m.group(1), m.group(1), None
    return {
        "vid": vid,
        "title": title,
        "duration": dur,
        "link": f"https://youtu.be/{vid}",
        "thumb": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
    }


def _find_url(obj) -> Optional[str]:
    keys = ("url", "stream_url", "streamUrl", "stream", "audio_url", "audioUrl",
            "video_url", "videoUrl", "audio", "video", "link", "download_url",
            "downloadUrl", "src")
    if isinstance(obj, str):
        return obj if obj.startswith("http") else None
    if isinstance(obj, dict):
        for k in keys:
            if k in obj:
                u = _find_url(obj[k])
                if u:
                    return u
        for v in obj.values():
            u = _find_url(v)
            if u:
                return u
    if isinstance(obj, list):
        for v in obj:
            u = _find_url(v)
            if u:
                return u
    return None


def _typetube_pick(data, kind: str) -> Optional[str]:
    """TypeTube ke JSON me se stream URL chunta hai (page/thumbnail link chhod kar)."""
    want = "audio" if kind == "audio" else "video"
    found = []  # (score, url)

    def walk(obj, path):
        if isinstance(obj, dict):
            kind_hint = " ".join(str(obj.get(k, "")) for k in ("mimeType", "mime_type", "mime", "type")).lower()
            for k, v in obj.items():
                walk(v, f"{path} {k} {kind_hint}".lower())
        elif isinstance(obj, list):
            for v in obj:
                walk(v, path)
        elif isinstance(obj, str) and obj.startswith("http"):
            if re.search(r"ytimg\.com|ggpht\.com|youtu\.be/|youtube\.com/(watch|channel|@)|\.(jpe?g|png|webp)(\?|$)", obj):
                return
            score = 0
            if want in path:
                score += 2
            if "googlevideo" in obj or "stream" in path or "download" in path:
                score += 1
            if score:
                found.append((score, obj))

    walk(data, "")
    return max(found, key=lambda x: x[0])[1] if found else None


def _typetube_stream(kind: str, vid: str) -> str:
    link = quote(f"https://youtu.be/{vid}", safe="")
    req = urllib.request.Request(
        f"{MUSIC_API_BASE}/youtube?url={link}", headers={**UA, "x-api-key": MUSIC_API_KEY}
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read(2_000_000).decode("utf-8", "ignore"))
    url = _typetube_pick(data, kind)
    if not url:
        keys = list(data)[:10] if isinstance(data, dict) else type(data).__name__
        raise RuntimeError(f"TypeTube response me stream URL nahi mila, keys: {keys}")
    return url


def _api_stream(kind: str, vid: str) -> str:
    """kind = audio | video | live"""
    if not MUSIC_API_KEY:
        raise RuntimeError("MUSIC_API_KEY is not set")
    if "typetube" in MUSIC_API_BASE:
        return _typetube_stream(kind, vid)
    req = urllib.request.Request(
        f"{MUSIC_API_BASE}/{kind}/{vid}?key={MUSIC_API_KEY}", headers=UA
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        ctype = resp.headers.get("Content-Type", "").lower()
        if "json" in ctype or "text" in ctype:
            body = resp.read(1_000_000).decode("utf-8", "ignore")
            try:
                url = _find_url(json.loads(body))
            except ValueError:
                url = body.strip() if body.strip().startswith("http") else None
            if not url:
                raise RuntimeError(f"API response has no URL: {body[:150]}")
            return url
        return resp.geturl()


# YouTube kabhi kisi ek client ko tod deta hai (jaise "Failed to extract any player response"),
# isliye ek ek karke alag clients try hote hain. Jo chal jaye wahi sahi.
_YT_CLIENT_TRIES = (
    None,                       # yt-dlp ka default
    ["android_vr"],
    ["tv"],
    ["web_safari"],
    ["mweb"],
    ["ios"],
)


def _soundcloud_fallback(title: str, duration: Optional[int]) -> str:
    """YouTube bilkul block ho to SoundCloud par same gaana dhundh kar stream deta hai."""
    q = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", title or "")  # (Official Video) wagairah hata do
    q = re.sub(r"\s+", " ", q).strip() or title
    with YoutubeDL(_ydl_opts(format="bestaudio/best")) as y:
        info = y.extract_info(f"scsearch3:{q}", download=False)
    entries = [e for e in (info.get("entries") or []) if e and e.get("url")]
    if not entries:
        raise RuntimeError("SoundCloud par gaana nahi mila")
    if duration:
        close = [e for e in entries if e.get("duration") and abs(e["duration"] - duration) <= 25]
        if close:
            entries = close
    return entries[0]["url"]


def _ytdlp_stream(vid: str, video: bool, title: Optional[str] = None,
                  duration: Optional[int] = None) -> str:
    fmt = "best[height<=720]/best" if video else "bestaudio/best"
    last = None
    for clients in _YT_CLIENT_TRIES:
        extra = {"format": fmt}
        if clients:
            extra["extractor_args"] = {"youtube": {"player_client": clients}}
        try:
            with YoutubeDL(_ydl_opts(**extra)) as ydl:
                return ydl.extract_info(f"https://youtu.be/{vid}", download=False)["url"]
        except Exception as e:
            last = e
            log.warning("yt-dlp client %s fail (%s): %s", clients or "default", vid, str(e)[:120])
    if title and not video:  # aakhri raasta: SoundCloud (sirf audio)
        try:
            log.info("YouTube fail, SoundCloud fallback: %s", title)
            return _soundcloud_fallback(title, duration)
        except Exception as e:
            log.warning("SoundCloud fallback fail: %s", e)
    raise last or RuntimeError("yt-dlp: no stream")


def _probe_duration(url: str) -> Optional[int]:
    """Duration pata na ho to ffprobe se stream ki asli duration nikalta hai."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", url],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
        return int(float(out))
    except Exception as e:
        log.warning("ffprobe fail: %s", e)
        return None


def _resolve(track: dict) -> str:
    if track.get("path"):  # Telegram file
        return track["path"]
    if track.get("src") == "direct":  # m3u8 / direct link
        return track["url"]
    if track.get("src") == "url":  # soundcloud etc.
        return _generic_stream(track["url"])
    kind = "live" if track["live"] else ("video" if track["video"] else "audio")
    try:
        return _api_stream(kind, track["vid"])
    except Exception as e:
        log.warning("API fail (%s): %s -> yt-dlp fallback", track["vid"], e)
        return _ytdlp_stream(track["vid"], track["video"], track.get("title"), track.get("duration"))


def _download(url: str, kind: str, vid: str) -> str:
    folder = os.path.join(DATA_DIR, "dl")
    os.makedirs(folder, exist_ok=True)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        ct = r.headers.get("Content-Type", "").split(";")[0].lower()
        ext = {"audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/webm": ".webm",
               "video/webm": ".webm"}.get(ct, ".mp3" if kind == "audio" else ".mp4")
        path = os.path.join(folder, f"{vid}{ext}")
        size = 0
        try:
            with open(path, "wb") as f:
                while True:
                    chunk = r.read(1 << 16)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > 49 * 1024 * 1024:
                        raise RuntimeError("File is larger than 50MB")
                    f.write(chunk)
        except Exception:
            try:
                os.remove(path)  # adhuri file na bachi rahe
            except OSError:
                pass
            raise
    return path


# ───────────────────────── PLAY SOURCES (files / playlists / spotify / links) ─────────────────────────
PLAY_PFX = ["/", "!", "%", ",", ".", "@", "#", ""]
PLAYLIST_LIMIT = int(os.getenv("PLAYLIST_LIMIT", "20"))
TG_FILE_LIMIT = int(os.getenv("TG_FILE_LIMIT_MB", "150")) * 1024 * 1024
SPOTIFY_ID = os.getenv("SPOTIFY_CLIENT_ID", "").strip()
SPOTIFY_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET", "").strip()
URL_RE = re.compile(r"https?://\S+", re.I)
MEDIA_EXT = (".m3u8", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac",
             ".mp4", ".mkv", ".webm", ".mov", ".ts")


def title_html(t: dict, n: int = 23) -> str:
    """Title chhota (23 chars) + link."""
    title = esc((t.get("title") or "")[:n])
    return f'<a href="{t["link"]}">{title}</a>' if t.get("link") else title


def cleanup_track(t: dict):
    p = t.get("path")  # sirf Telegram se download ki hui file; audio cache (c_*) LRU se saaf hota hai
    if p:
        try:
            os.remove(p)
        except OSError:
            pass


def _mk_meta(vid, title, duration, link, thumb=None, **extra) -> dict:
    return {"vid": vid, "title": title or str(vid), "duration": duration,
            "link": link, "thumb": thumb, **extra}


def _yt_playlist(url: str) -> list:
    with YoutubeDL(_ydl_opts(extract_flat=True, noplaylist=False, playlistend=PLAYLIST_LIMIT)) as y:
        info = y.extract_info(url, download=False)
    ents = [e for e in (info.get("entries") or []) if e and e.get("id")]
    if not ents:
        raise RuntimeError("Playlist is empty or private.")
    return [_mk_meta(e["id"], e.get("title"), e.get("duration"), f"https://youtu.be/{e['id']}",
                     f"https://i.ytimg.com/vi/{e['id']}/hqdefault.jpg") for e in ents[:PLAYLIST_LIMIT]]


def _generic_stream(url: str) -> str:
    with YoutubeDL(_ydl_opts(format="bestaudio/best")) as y:
        info = y.extract_info(url, download=False)
    if "entries" in info:
        info = info["entries"][0]
    return info["url"]


def _generic_meta(url: str) -> dict:
    """SoundCloud / baaki yt-dlp sites."""
    with YoutubeDL(_ydl_opts(format="bestaudio/best")) as y:
        info = y.extract_info(url, download=False)
    if "entries" in info:
        info = info["entries"][0]
    return _mk_meta(info.get("id") or "url", info.get("title"), info.get("duration"),
                    info.get("webpage_url") or url, info.get("thumbnail"),
                    stream=info["url"], src="url", url=url)


def _direct_meta(url: str) -> dict:
    name = unquote(url.split("?")[0].rstrip("/").split("/")[-1]) or "Stream"
    return _mk_meta("url", name, None, url, None, stream=url, src="direct", url=url,
                    live=".m3u8" in url.lower())


def _spotify_queries(url: str) -> list:
    m = re.search(r"open\.spotify\.com/(?:intl-[a-z]+/)?(track|album|playlist)/([A-Za-z0-9]+)", url)
    if not m:
        raise RuntimeError("Invalid Spotify link.")
    kind, sid = m.groups()
    if not (SPOTIFY_ID and SPOTIFY_SECRET):
        if kind != "track":
            raise RuntimeError("Spotify playlists/albums need SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET.")
        j = json.loads(_http("https://open.spotify.com/oembed?url=" + quote(url)))
        return [j.get("title") or sid]
    import base64
    auth = base64.b64encode(f"{SPOTIFY_ID}:{SPOTIFY_SECRET}".encode()).decode()
    req = urllib.request.Request(
        "https://accounts.spotify.com/api/token", data=b"grant_type=client_credentials",
        headers={"Authorization": "Basic " + auth, "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=15) as r:
        tok = json.loads(r.read())["access_token"]

    def api(path):
        rq = urllib.request.Request("https://api.spotify.com/v1/" + path,
                                    headers={"Authorization": "Bearer " + tok})
        with urllib.request.urlopen(rq, timeout=15) as r:
            return json.loads(r.read())

    def nm(t):
        return f"{t['name']} {t['artists'][0]['name']}" if t.get("artists") else t["name"]

    if kind == "track":
        return [nm(api(f"tracks/{sid}"))]
    if kind == "album":
        return [nm(t) for t in api(f"albums/{sid}")["tracks"]["items"]][:PLAYLIST_LIMIT]
    items = api(f"playlists/{sid}/tracks?limit={PLAYLIST_LIMIT}")["items"]
    return [nm(i["track"]) for i in items if i.get("track")]


def _og_title(url: str) -> str:
    page = _http(url)
    m = (re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', page)
         or re.search(r"<title>([^<]+)</title>", page))
    if not m:
        raise RuntimeError("Couldn't read this link.")
    t = unescape(m.group(1))
    return re.sub(r"\s*[-|]\s*(Apple Music|Resso).*$", "", t, flags=re.I).strip()


def _resolve_query(q: str) -> list:
    """Query / link ko track metas me badalta hai (playlist me kai)."""
    q = q.strip()
    mu = URL_RE.search(q)
    if not mu:
        return [_meta(q)]
    url, low = mu.group(0), mu.group(0).lower()
    if "spotify.com" in low:
        return [_meta(x) for x in _spotify_queries(url)[:10]]
    if "music.apple.com" in low or "resso" in low:
        if "/playlist/" in low or ("/album/" in low and "?i=" not in low):
            raise RuntimeError("Apple Music / Resso playlists and albums aren't supported.")
        return [_meta(_og_title(url))]
    if "soundcloud.com" in low:
        return [_generic_meta(url)]
    if "youtube.com" in low or "youtu.be" in low:
        if "/playlist" in low or ("list=" in low and "watch?v=" not in low and "youtu.be/" not in low):
            return _yt_playlist(url)
        return [_meta(url)]
    if any(x in low.split("?")[0] for x in MEDIA_EXT):
        return [_direct_meta(url)]
    return [_generic_meta(url)]


def _tg_media(rep):
    """Replied message me audio/video file ho to (media, is_video, ext)."""
    if not rep:
        return None
    if rep.audio:
        return rep.audio, False, ".mp3"
    if rep.voice:
        return rep.voice, False, ".ogg"
    if rep.video:
        return rep.video, True, ".mp4"
    if rep.video_note:
        return rep.video_note, True, ".mp4"
    if rep.animation:
        return rep.animation, True, ".mp4"
    d = rep.document
    if d:
        mime = (d.mime_type or "").lower()
        name = (d.file_name or "").lower()
        ext = os.path.splitext(name)[1]
        if mime.startswith("video") or name.endswith((".mp4", ".mkv", ".webm", ".mov", ".avi")):
            return d, True, ext or ".mp4"
        if mime.startswith("audio") or name.endswith((".mp3", ".m4a", ".ogg", ".wav", ".flac", ".aac", ".opus")):
            return d, False, ext or ".mp3"
    return None


async def _tg_meta(rep, media, is_video: bool, ext: str) -> dict:
    if (getattr(media, "file_size", 0) or 0) > TG_FILE_LIMIT:
        raise RuntimeError(f"File is too large (limit {TG_FILE_LIMIT // 1048576}MB).")
    folder = os.path.join(DATA_DIR, "dl")
    os.makedirs(folder, exist_ok=True)
    path = await rep.download(file_name=os.path.join(folder, f"tg_{rep.chat.id}_{rep.id}{ext}"))
    if not path:
        raise RuntimeError("Download failed.")
    title = (getattr(media, "title", None) or getattr(media, "file_name", None)
             or ("Telegram Video" if is_video else "Telegram Audio"))
    try:
        link = rep.link
    except Exception:
        link = None
    return _mk_meta(f"tg{rep.id}", title, getattr(media, "duration", None), link, None,
                    stream=path, path=path, src="file")


# ───────────────────────── ASSISTANT / CALLS ─────────────────────────
async def start_assistant(session: str) -> None:
    global assistant, calls
    if assistant:
        try:
            await assistant.stop()
        except Exception:
            pass
    assistant = Client(
        "assistant", api_id=API_ID, api_hash=API_HASH,
        session_string=session, in_memory=True,
    )
    await assistant.start()
    calls = PyTgCalls(assistant)

    flt = fl.stream_end
    if isinstance(flt, type):
        flt = flt()

    @calls.on_update(flt)
    async def _on_end(_, update: Update):
        try:
            t = update.chat_id
            log.info("stream_end event aaya (chat %s)", t)
            if time.time() - last_wd.get(t, 0) < 12:
                return  # watchdog already next track chala chuka
            qu = queues.get(t)
            # seek/speed fail hua (stream turant khatam) -> normal play pe wapas
            if qu and qu[0].get("special") and time.time() - qu[0].get("started", 0) < 4:
                qu[0]["special"] = False
                speeds[t] = 1.0
                await bot.send_message(
                    notify.get(t, t),
                    "⚠️ sᴇᴇᴋ/sᴘᴇᴇᴅ ᴘᴀʀᴀᴍᴇᴛᴇʀ ɪsɴ'ᴛ ᴡᴏʀᴋɪɴɢ, ɢᴏɪɴɢ ʙᴀᴄᴋ ᴛᴏ ɴᴏʀᴍᴀʟ ᴘʟᴀʏ.",
                )
                return await begin(t, qu[0])
            await advance(t, from_end=True)
        except Exception as e:
            log.error("stream_end handler error: %s", e)

    await calls.start()
    me = await assistant.get_me()
    log.info("✅ Assistant: %s (%s)", me.first_name, me.id)
    asyncio.create_task(send_log("ᴀssɪsᴛᴀɴᴛ sᴛᴀʀᴛᴇᴅ", [("ɴᴀᴍᴇ", esc(me.first_name or "")), ("ɪᴅ", f"<code>{me.id}</code>")]))


_asst_in: Dict[int, float] = {}


async def assistant_in_chat(target: int) -> bool:
    if time.time() - _asst_in.get(target, 0) < 600:
        return True
    try:
        await assistant.get_chat_member(target, "me")
        _asst_in[target] = time.time()
        return True
    except Exception:
        _asst_in.pop(target, None)
        return False


async def join_assistant(target: int) -> bool:
    try:
        link = await bot.export_chat_invite_link(target)
        await assistant.join_chat(link)
        return True
    except UserAlreadyParticipant:
        return True
    except Exception as e:
        log.warning("invite link join fail: %s", e)
    try:
        chat = await bot.get_chat(target)
        if chat.username:
            await assistant.join_chat(chat.username)
            return True
    except UserAlreadyParticipant:
        return True
    except Exception as e:
        log.warning("username join fail: %s", e)
    return False


# ───────────────────────── PERMISSIONS ─────────────────────────
_auth_cache: Dict[tuple, tuple] = {}
AUTH_TTL = 60


async def _admin_cached(chat_id: int, uid: int) -> bool:
    key = (chat_id, uid)
    c = _auth_cache.get(key)
    if c and time.time() - c[0] < AUTH_TTL:
        return c[1]
    try:
        mem = await bot.get_chat_member(chat_id, uid)
    except Exception:
        return False
    ok = mem.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    _auth_cache[key] = (time.time(), ok)
    return ok


async def is_auth(chat_id: int, uid: int) -> bool:
    if uid in SUDO or uid in store.auth.get(chat_id, set()):
        return True
    return await _admin_cached(chat_id, uid)


async def is_chat_admin(chat_id: int, uid: int) -> bool:
    if uid in SUDO:
        return True
    return await _admin_cached(chat_id, uid)


async def check_m(m: Message) -> bool:
    if not m.from_user:  # anonymous admin
        return bool(m.sender_chat and m.sender_chat.id == m.chat.id)
    return await is_auth(m.chat.id, m.from_user.id)


async def get_target_user(m: Message):
    if m.reply_to_message and m.reply_to_message.from_user:
        return m.reply_to_message.from_user
    if len(m.command) > 1:
        arg = m.command[1].lstrip("@")
        try:
            return await bot.get_users(int(arg) if arg.lstrip("-").isdigit() else arg)
        except Exception:
            return None
    return None


# ───────────────────────── UI TEXTS ─────────────────────────
STYLE_NAME = "𓍼 ໋݊♩ 𝛢 𝐒 𝐇 𝐈 𝐒 𝐇‌ ᯤ‌™"
DEV_NAME = "𝐀ꜱʜɪꜱʜ"

POWERED = (
    "•──────────────────────•\n"
    f'⌯ ᴩᴏᴡєʀєᴅ ʙʏ »  <a href="{OWNER_URL}">{STYLE_NAME}</a>\n'
    "•──────────────────────•"
)


def start_caption(user) -> str:
    return (
        qt(f"<b>ʜᴇʏ ʙᴀʙʏ ♡ {mention(user)}</b>") + "\n\n"
        + qt(
            f"<b>⊙ ɪ'ᴍ {esc(BOT_NAME)} ~ ꜰᴀsᴛ &amp; ᴘᴏᴡᴇʀꜰᴜʟ ᴠᴄ ᴍᴜsɪᴄ ʙᴏᴛ ꜰᴏʀ ᴛᴇʟᴇɢʀᴀᴍ.\n"
            "⊙ ᴄʀʏsᴛᴀʟ ᴄʟᴇᴀʀ ǫᴜᴀʟɪᴛʏ • ᴢᴇʀᴏ ʟᴀɢ • ɴᴏɴ-sᴛᴏᴘ ᴍᴜsɪᴄ ꜰʟᴏᴡ.\n"
            "⊙ ᴘᴏᴡᴇʀᴇᴅ ʙʏ ʟɪɢʜᴛɴɪɴɢ-ꜰᴀsᴛ ʏᴏᴜᴛᴜʙᴇ ᴀᴘɪ.</b>"
        ) + "\n"
        + qt(f"<b>{sys_stats()}</b>") + "\n"
        + POWERED + "\n"
        + qt(
            "<b>⊙ ᴛᴀᴘ ᴛʜᴇ ʜᴇʟᴘ ʙᴜᴛᴛᴏɴ ᴛᴏ ᴇxᴘʟᴏʀᴇ ᴀʟʟ ᴍʏ ᴍᴏᴅᴜʟᴇs ᴀɴᴅ ᴄᴏᴍᴍᴀɴᴅs.</b>"
        )
    )


def start_markup() -> dict:
    add = (f"https://t.me/{BOT_USER}?startgroup=true"
           "&admin=invite_users+manage_video_chats+delete_messages+pin_messages")
    return KB([
        [B("˹ ᴛᴧᴘ ᴛσσ sєє ϻᴧɢɪᴄ ˼", url=add, style=P)],
        [B("˹ ηєᴛᴡσʀᴋ ˼", url=NETWORK_URL, style=P), B("˹ ᴧsʜɪsʜ ᴛυηєs ˼", url=TUNES_URL, style=P)],
        [B("˹ sυᴘᴘσʀᴛ ˼", url=SUPPORT_URL), B("˹ ϻʏ ʜσϻє ˼", url=HOME_URL)],
        [B("˹ ʜєʟᴘ ᴧηᴅ ᴄσϻϻᴧηᴅs ˼", cb="help:main")],
        [B("˹ ϻʏ ϻᴧsᴛєʀ ˼", url=OWNER_URL, style=D)],
    ])


HELP_MAIN = (
    "ᴄʜᴏᴏsᴇ ᴛʜᴇ ᴄᴀᴛᴇɢᴏʀʏ ғᴏʀ ᴡʜɪᴄʜ ʏᴏᴜ ᴡᴀɴɴᴀ ɢᴇᴛ ʜᴇʟᴩ.\n"
    f'ᴀsᴋ ʏᴏᴜʀ ᴅᴏᴜʙᴛs ᴀᴛ <a href="{SUPPORT_URL}">sᴜᴘᴘᴏʀᴛ ᴄʜᴀᴛ</a>\n\n'
    "ᴀʟʟ ᴄᴏᴍᴍᴀɴᴅs ᴄᴀɴ ʙᴇ ᴜsᴇᴅ ᴡɪᴛʜ : /"
)

# Sirf button labels ka font badla hai (help text / commands ka font same hai)
HELP_BTNS = [
    ("ᴀᴅᴍɪɴ", "admin"), ("ᴀᴜᴛʜ", "auth"), ("ɢ-ᴄᴀsᴛ", "gcast"),
    ("ʙʟ-ᴄʜᴀᴛ", "blchat"), ("ʙʟ-ᴜsᴇʀs", "bluser"), ("ᴄ-ᴘʟᴀʏ", "cplay"),
    ("ɢ-ʙᴀɴ", "gban"), ("ʟᴏᴏᴘ", "loop"), ("ʟᴏɢ", "log"),
    ("ᴘɪɴɢ", "ping"), ("ᴘʟᴀʏ", "play"), ("sʜᴜғғʟᴇ", "shuffle"),
    ("sᴇᴇᴋ", "seek"), ("ᴀᴜᴛᴏᴘʟᴀʏ", "autoplay"), ("sᴘᴇᴇᴅ", "speed"),
    ("ᴛᴀɢ ᴀʟʟ", "tag"), ("ᴛᴏᴏʟs", "tools"), ("sᴜᴅᴏ", "sudo"),
]
HELP_ORDER = [k for _, k in HELP_BTNS] + ["mass"]  # prev/next isi order me chalte hain
HELP_PER_PAGE = 15


def help_markup(page: int = 1) -> dict:
    pages = [HELP_BTNS[i:i + HELP_PER_PAGE] for i in range(0, len(HELP_BTNS), HELP_PER_PAGE)]
    page = max(1, min(page, len(pages)))
    items = pages[page - 1]
    rows = []
    for i in range(0, len(items), 3):
        rows.append([B(n, cb=f"help:{k}") for n, k in items[i:i + 3]])
    if page == len(pages):  # last page: mass action + owner
        rows.append([B("ᴍᴀss ᴀᴄᴛɪᴏɴ", cb="help:mass"), B("ᴏᴡɴᴇʀ", url=OWNER_URL)])
    prev_p = len(pages) if page == 1 else page - 1
    next_p = 1 if page == len(pages) else page + 1
    rows.append([
        B("<🔘", cb=f"help:pg{prev_p}"),
        B("◉ ʙᴀᴄᴋ ◉", cb="help:back"),
        B("🔘>", cb=f"help:pg{next_p}", style=P),
    ])
    return KB(rows)


def back_markup(key: str = None) -> dict:
    """Help detail page: < prev | back | next >  (menu me wapas gaye bina category badal sakte ho)."""
    if key in HELP_ORDER:
        i = HELP_ORDER.index(key)
        prev_k = HELP_ORDER[i - 1]
        next_k = HELP_ORDER[(i + 1) % len(HELP_ORDER)]
        return KB([[
            B("<🔘", cb=f"help:{prev_k}"),
            B("◉ ʙᴀᴄᴋ ◉", cb=f"help:pg{i // HELP_PER_PAGE + 1}"),  # usi page par wapas
            B("🔘>", cb=f"help:{next_k}", style=P),
        ]])
    return KB([[B("◉ ʙᴀᴄᴋ ◉", cb="help:main")]])


HELP = {
"admin": """<b>ᴀᴅᴍɪɴ ᴄᴏᴍᴍᴀɴᴅs :</b>

ᴊᴜsᴛ ᴀᴅᴅ ᴄ ɪɴ ᴛʜᴇ sᴛᴀʀᴛɪɴɢ ᴏғ ᴛʜᴇ ᴄᴏᴍᴍᴀɴᴅs ᴛᴏ ᴜsᴇ ᴛʜᴇᴍ ғᴏʀ ᴄʜᴀɴɴᴇʟ.

/pause : ᴩᴀᴜsᴇ ᴛʜᴇ ᴄᴜʀʀᴇɴᴛ ᴩʟᴀʏɪɴɢ sᴛʀᴇᴀᴍ.

/resume : ʀᴇsᴜᴍᴇ ᴛʜᴇ ᴩᴀᴜsᴇᴅ sᴛʀᴇᴀᴍ.

/skip : sᴋɪᴩ ᴛʜᴇ ᴄᴜʀʀᴇɴᴛ ᴩʟᴀʏɪɴɢ sᴛʀᴇᴀᴍ ᴀɴᴅ sᴛᴀʀᴛ sᴛʀᴇᴀᴍɪɴɢ ᴛʜᴇ ɴᴇxᴛ ᴛʀᴀᴄᴋ ɪɴ ǫᴜᴇᴜᴇ.

/end ᴏʀ /stop : ᴄʟᴇᴀʀs ᴛʜᴇ ǫᴜᴇᴜᴇ ᴀɴᴅ ᴇɴᴅ ᴛʜᴇ ᴄᴜʀʀᴇɴᴛ ᴩʟᴀʏɪɴɢ sᴛʀᴇᴀᴍ.

/player : ɢᴇᴛ ᴀ ɪɴᴛᴇʀᴀᴄᴛɪᴠᴇ ᴩʟᴀʏᴇʀ ᴩᴀɴᴇʟ.

/queue : sʜᴏᴡs ᴛʜᴇ ǫᴜᴇᴜᴇᴅ ᴛʀᴀᴄᴋs ʟɪsᴛ.""",
"auth": """<b>ᴀᴜᴛʜ ᴜsᴇʀs :</b>

ᴀᴜᴛʜ ᴜsᴇʀs ᴄᴀɴ ᴜsᴇ ᴀᴅᴍɪɴ ʀɪɢʜᴛs ɪɴ ᴛʜᴇ ʙᴏᴛ ᴡɪᴛʜᴏᴜᴛ ᴀᴅᴍɪɴ ʀɪɢʜᴛs ɪɴ ᴛʜᴇ ᴄʜᴀᴛ.

/auth [ᴜsᴇʀɴᴀᴍᴇ/ᴜsᴇʀ_ɪᴅ] : ᴀᴅᴅ ᴀ ᴜsᴇʀ ᴛᴏ ᴀᴜᴛʜ ʟɪsᴛ ᴏғ ᴛʜᴇ ʙᴏᴛ.
/unauth [ᴜsᴇʀɴᴀᴍᴇ/ᴜsᴇʀ_ɪᴅ] : ʀᴇᴍᴏᴠᴇ ᴀ ᴀᴜᴛʜ ᴜsᴇʀs ғʀᴏᴍ ᴛʜᴇ ᴀᴜᴛʜ ᴜsᴇʀs ʟɪsᴛ.
/authusers : sʜᴏᴡs ᴛʜᴇ ʟɪsᴛ ᴏғ ᴀᴜᴛʜ ᴜsᴇʀs ᴏғ ᴛʜᴇ ɢʀᴏᴜᴩ.""",
"gcast": """<b>ʙʀᴏᴀᴅᴄᴀsᴛ ғᴇᴀᴛᴜʀᴇ [ᴏɴʟʏ ғᴏʀ sᴜᴅᴏᴇʀs] :</b>

/broadcast [ᴍᴇssᴀɢᴇ ᴏʀ ʀᴇᴩʟʏ ᴛᴏ ᴀ ᴍᴇssᴀɢᴇ] : ʙʀᴏᴀᴅᴄᴀsᴛ ᴀ ᴍᴇssᴀɢᴇ ᴛᴏ sᴇʀᴠᴇᴅ ᴄʜᴀᴛs ᴏғ ᴛʜᴇ ʙᴏᴛ.

<b>ʙʀᴏᴀᴅᴄᴀsᴛɪɴɢ ᴍᴏᴅᴇs :</b>
-pin : ᴩɪɴs ʏᴏᴜʀ ʙʀᴏᴀᴅᴄᴀsᴛᴇᴅ ᴍᴇssᴀɢᴇs ɪɴ sᴇʀᴠᴇᴅ ᴄʜᴀᴛs.
-pinloud : ᴩɪɴs ʏᴏᴜʀ ʙʀᴏᴀᴅᴄᴀsᴛᴇᴅ ᴍᴇssᴀɢᴇ ɪɴ sᴇʀᴠᴇᴅ ᴄʜᴀᴛs ᴀɴᴅ sᴇɴᴅ ɴᴏᴛɪғɪᴄᴀᴛɪᴏɴ ᴛᴏ ᴛʜᴇ ᴍᴇᴍʙᴇʀs.
-user : ʙʀᴏᴀᴅᴄᴀsᴛs ᴛʜᴇ ᴍᴇssᴀɢᴇ ᴛᴏ ᴛʜᴇ ᴜsᴇʀs ᴡʜᴏ ʜᴀᴠᴇ sᴛᴀʀᴛᴇᴅ ʏᴏᴜʀ ʙᴏᴛ.
-assistant : ʙʀᴏᴀᴅᴄᴀsᴛ ʏᴏᴜʀ ᴍᴇssᴀɢᴇ ғʀᴏᴍ ᴛʜᴇ ᴀssɪsᴛᴀɴᴛ ᴀᴄᴄᴏᴜɴᴛ ᴏғ ᴛʜᴇ ʙᴏᴛ.
-nobot : ғᴏʀᴄᴇs ᴛʜᴇ ʙᴏᴛ ᴛᴏ ɴᴏᴛ ʙʀᴏᴀᴅᴄᴀsᴛ ᴛʜᴇ ᴍᴇssᴀɢᴇ..

<b>ᴇxᴀᴍᴩʟᴇ:</b> /broadcast -user -assistant -pin ᴛᴇsᴛɪɴɢ ʙʀᴏᴀᴅᴄᴀsᴛ""",
"blchat": """<b>ᴄʜᴀᴛ ʙʟᴀᴄᴋʟɪsᴛ ғᴇᴀᴛᴜʀᴇ : [ᴏɴʟʏ ғᴏʀ sᴜᴅᴏᴇʀs]</b>

ʀᴇsᴛʀɪᴄᴛ sʜɪᴛ ᴄʜᴀᴛs ᴛᴏ ᴜsᴇ ᴏᴜʀ ᴘʀᴇᴄɪᴏᴜs ʙᴏᴛ.

/blacklistchat [ᴄʜᴀᴛ ɪᴅ] : ʙʟᴀᴄᴋʟɪsᴛ ᴀ ᴄʜᴀᴛ ғʀᴏᴍ ᴜsɪɴɢ ᴛʜᴇ ʙᴏᴛ.
/whitelistchat [ᴄʜᴀᴛ ɪᴅ] : ᴡʜɪᴛᴇʟɪsᴛ ᴛʜᴇ ʙʟᴀᴄᴋʟɪsᴛᴇᴅ ᴄʜᴀᴛ.
/blacklistedchat : sʜᴏᴡs ᴛʜᴇ ʟɪsᴛ ᴏғ ʙʟᴀᴄᴋʟɪsᴛᴇᴅ ᴄʜᴀᴛs.""",
"bluser": """<b>ʙʟᴏᴄᴋ ᴜsᴇʀs: [ᴏɴʟʏ ғᴏʀ sᴜᴅᴏᴇʀs]</b>

sᴛᴀʀᴛs ɪɢɴᴏʀɪɴɢ ᴛʜᴇ ʙʟᴀᴄᴋʟɪsᴛᴇᴅ ᴜsᴇʀ, sᴏ ᴛʜᴀᴛ ʜᴇ ᴄᴀɴ'ᴛ ᴜsᴇ ʙᴏᴛ ᴄᴏᴍᴍᴀɴᴅs.

/block [ᴜsᴇʀɴᴀᴍᴇ ᴏʀ ʀᴇᴩʟʏ ᴛᴏ ᴀ ᴜsᴇʀ] : ʙʟᴏᴄᴋ ᴛʜᴇ ᴜsᴇʀ ғʀᴏᴍ ᴏᴜʀ ʙᴏᴛ.
/unblock [ᴜsᴇʀɴᴀᴍᴇ ᴏʀ ʀᴇᴩʟʏ ᴛᴏ ᴀ ᴜsᴇʀ] : ᴜɴʙʟᴏᴄᴋs ᴛʜᴇ ʙʟᴏᴄᴋᴇᴅ ᴜsᴇʀ.
/blockedusers : sʜᴏᴡs ᴛʜᴇ ʟɪsᴛ ᴏғ ʙʟᴏᴄᴋᴇᴅ ᴜsᴇʀs.""",
"cplay": """<b>ᴄʜᴀɴɴᴇʟ ᴩʟᴀʏ ᴄᴏᴍᴍᴀɴᴅs:</b>

ʏᴏᴜ ᴄᴀɴ sᴛʀᴇᴀᴍ ᴀᴜᴅɪᴏ/ᴠɪᴅᴇᴏ ɪɴ ᴄʜᴀɴɴᴇʟ.

/cplay : sᴛᴀʀᴛs sᴛʀᴇᴀᴍɪɴɢ ᴛʜᴇ ʀᴇǫᴜᴇsᴛᴇᴅ ᴀᴜᴅɪᴏ ᴛʀᴀᴄᴋ ᴏɴ ᴄʜᴀɴɴᴇʟ's ᴠɪᴅᴇᴏᴄʜᴀᴛ.
/cvplay : sᴛᴀʀᴛs sᴛʀᴇᴀᴍɪɴɢ ᴛʜᴇ ʀᴇǫᴜᴇsᴛᴇᴅ ᴠɪᴅᴇᴏ ᴛʀᴀᴄᴋ ᴏɴ ᴄʜᴀɴɴᴇʟ's ᴠɪᴅᴇᴏᴄʜᴀᴛ.
/cplayforce or /cvplayforce : sᴛᴏᴩs ᴛʜᴇ ᴏɴɢᴏɪɴɢ sᴛʀᴇᴀᴍ ᴀɴᴅ sᴛᴀʀᴛs sᴛʀᴇᴀᴍɪɴɢ ᴛʜᴇ ʀᴇǫᴜᴇsᴛᴇᴅ ᴛʀᴀᴄᴋ.

/channelplay [ᴄʜᴀᴛ ᴜsᴇʀɴᴀᴍᴇ ᴏʀ ɪᴅ] ᴏʀ [ᴅɪsᴀʙʟᴇ] : ᴄᴏɴɴᴇᴄᴛ ᴄʜᴀɴɴᴇʟ ᴛᴏ ᴀ ɢʀᴏᴜᴩ ᴀɴᴅ sᴛᴀʀᴛs sᴛʀᴇᴀᴍɪɴɢ ᴛʀᴀᴄᴋs ʙʏ ᴛʜᴇ ʜᴇʟᴩ ᴏғ ᴄᴏᴍᴍᴀɴᴅs sᴇɴᴛ ɪɴ ɢʀᴏᴜᴩ.""",
"gban": """<b>ɢʟᴏʙᴀʟ ʙᴀɴ ғᴇᴀᴛᴜʀᴇ [ᴏɴʟʏ ғᴏʀ sᴜᴅᴏᴇʀs] :</b>

/gban [ᴜsᴇʀɴᴀᴍᴇ ᴏʀ ʀᴇᴩʟʏ ᴛᴏ ᴀ ᴜsᴇʀ] : ɢʟᴏʙᴀʟʟʏ ʙᴀɴs ᴛʜᴇ ᴜsᴇʀ ғʀᴏᴍ ᴀʟʟ ᴛʜᴇ sᴇʀᴠᴇᴅ ᴄʜᴀᴛs ᴀɴᴅ ʙʟᴀᴄᴋʟɪsᴛ ʜɪᴍ ғʀᴏᴍ ᴜsɪɴɢ ᴛʜᴇ ʙᴏᴛ.
/ungban [ᴜsᴇʀɴᴀᴍᴇ ᴏʀ ʀᴇᴩʟʏ ᴛᴏ ᴀ ᴜsᴇʀ] : ɢʟᴏʙᴀʟʟʏ ᴜɴʙᴀɴs ᴛʜᴇ ɢʟᴏʙᴀʟʟʏ ʙᴀɴɴᴇᴅ ᴜsᴇʀ.
/gbannedusers : sʜᴏᴡs ᴛʜᴇ ʟɪsᴛ ᴏғ ɢʟᴏʙᴀʟʟʏ ʙᴀɴɴᴇᴅ ᴜsᴇʀs.""",
"loop": """<b>ʟᴏᴏᴘ sᴛʀᴇᴀᴍ :</b>

sᴛᴀʀᴛs sᴛʀᴇᴀᴍɪɴɢ ᴛʜᴇ ᴏɴɢᴏɪɴɢ sᴛʀᴇᴀᴍ ɪɴ ʟᴏᴏᴘ

/loop [enable/disable] : ᴇɴᴀʙʟᴇs/ᴅɪsᴀʙʟᴇs ʟᴏᴏᴘ ғᴏʀ ᴛʜᴇ ᴏɴɢᴏɪɴɢ sᴛʀᴇᴀᴍ
/loop [1, 2, 3, ...] : ᴇɴᴀʙʟᴇs ᴛʜᴇ ʟᴏᴏᴘ ғᴏʀ ᴛʜᴇ ɢɪᴠᴇɴ ᴠᴀʟᴜᴇ.""",
"log": """<b>ᴍᴀɪɴᴛᴇɴᴀɴᴄᴇ ᴍᴏᴅᴇ [ᴏɴʟʏ ғᴏʀ sᴜᴅᴏᴇʀs] :</b>

/logs : ɢᴇᴛ ʟᴏɢs ᴏғ ᴛʜᴇ ʙᴏᴛ.

/logger [ᴇɴᴀʙʟᴇ/ᴅɪsᴀʙʟᴇ] : ʙᴏᴛ ᴡɪʟʟ sᴛᴀʀᴛ ʟᴏɢɢɪɴɢ ᴛʜᴇ ᴀᴄᴛɪᴠɪᴛɪᴇs ʜᴀᴩᴩᴇɴ ᴏɴ ʙᴏᴛ.

/maintenance [ᴇɴᴀʙʟᴇ/ᴅɪsᴀʙʟᴇ] : ᴇɴᴀʙʟᴇ ᴏʀ ᴅɪsᴀʙʟᴇ ᴛʜᴇ ᴍᴀɪɴᴛᴇɴᴀɴᴄᴇ ᴍᴏᴅᴇ ᴏғ ʏᴏᴜʀ ʙᴏᴛ.""",
"ping": """<b>ᴘɪɴɢ &amp; sᴛᴀᴛs :</b>

/start : sᴛᴀʀᴛs ᴛʜᴇ ᴍᴜsɪᴄ ʙᴏᴛ.
/help : ɢᴇᴛ ʜᴇʟᴩ ᴍᴇɴᴜ ᴡɪᴛʜ ᴇxᴩʟᴀɴᴀᴛɪᴏɴ ᴏғ ᴄᴏᴍᴍᴀɴᴅs.

/ping : sʜᴏᴡs ᴛʜᴇ ᴩɪɴɢ ᴀɴᴅ sʏsᴛᴇᴍ sᴛᴀᴛs ᴏғ ᴛʜᴇ ʙᴏᴛ.

/stats : sʜᴏᴡs ᴛʜᴇ ᴏᴠᴇʀᴀʟʟ sᴛᴀᴛs ᴏғ ᴛʜᴇ ʙᴏᴛ.""",
"play": """<b>ᴩʟᴀʏ ᴄᴏᴍᴍᴀɴᴅs :</b>

v : sᴛᴀɴᴅs ғᴏʀ ᴠɪᴅᴇᴏ ᴩʟᴀʏ.
force : sᴛᴀɴᴅs ғᴏʀ ғᴏʀᴄᴇ ᴩʟᴀʏ.

/play ᴏʀ /vplay : sᴛᴀʀᴛs sᴛʀᴇᴀᴍɪɴɢ ᴛʜᴇ ʀᴇǫᴜᴇsᴛᴇᴅ ᴛʀᴀᴄᴋ ᴏɴ ᴠɪᴅᴇᴏᴄʜᴀᴛ.

/playforce ᴏʀ /vplayforce : sᴛᴏᴩs ᴛʜᴇ ᴏɴɢᴏɪɴɢ sᴛʀᴇᴀᴍ ᴀɴᴅ sᴛᴀʀᴛs sᴛʀᴇᴀᴍɪɴɢ ᴛʜᴇ ʀᴇǫᴜᴇsᴛᴇᴅ ᴛʀᴀᴄᴋ.

/live [ʟɪɴᴋ] : sᴛʀᴇᴀᴍ ᴀ ʟɪᴠᴇ ʟɪɴᴋ.

<b>ʏᴏᴜ ᴄᴀɴ ᴩʟᴀʏ ғʀᴏᴍ :</b>
• ʏᴏᴜᴛᴜʙᴇ (sᴇᴀʀᴄʜ, ʟɪɴᴋ, ᴩʟᴀʏʟɪsᴛ)
• sᴩᴏᴛɪғʏ, ᴀᴩᴩʟᴇ ᴍᴜsɪᴄ, ʀᴇssᴏ
• sᴏᴜɴᴅᴄʟᴏᴜᴅ
• ᴍ3ᴜ8 / ᴅɪʀᴇᴄᴛ ᴍᴇᴅɪᴀ ʟɪɴᴋs
• ʀᴇᴩʟʏ ᴛᴏ ᴀɴ ᴀᴜᴅɪᴏ / ᴠɪᴅᴇᴏ ғɪʟᴇ ᴡɪᴛʜ /play""",
"shuffle": """<b>sʜᴜғғʟᴇ ǫᴜᴇᴜᴇ :</b>

/shuffle : sʜᴜғғʟᴇ's ᴛʜᴇ ǫᴜᴇᴜᴇ.
/queue : sʜᴏᴡs ᴛʜᴇ sʜᴜғғʟᴇᴅ ǫᴜᴇᴜᴇ.""",
"seek": """<b>sᴇᴇᴋ sᴛʀᴇᴀᴍ :</b>

/seek [ᴅᴜʀᴀᴛɪᴏɴ ɪɴ sᴇᴄᴏɴᴅs] : sᴇᴇᴋ ᴛʜᴇ sᴛʀᴇᴀᴍ ᴛᴏ ᴛʜᴇ ɢɪᴠᴇɴ ᴅᴜʀᴀᴛɪᴏɴ.
/seekback [ᴅᴜʀᴀᴛɪᴏɴ ɪɴ sᴇᴄᴏɴᴅs] : ʙᴀᴄᴋᴡᴀʀᴅ sᴇᴇᴋ ᴛʜᴇ sᴛʀᴇᴀᴍ ᴛᴏ ᴛʜᴇ ɢɪᴠᴇɴ ᴅᴜʀᴀᴛɪᴏɴ.""",
"tag": """<b>Tᴀɢ ᴄᴏᴍᴍᴀɴᴅs :</b>

✿ ᴄʜᴏᴏsᴇ ᴛᴀɢ ɪɴ ʏᴏᴜʀ ᴄʜᴀᴛ ✿

๏ /gmtag ➛ ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ ᴛᴀɢ
ᴛᴀɢ sᴛᴏᴘ ⇴ /gmstop

๏ /gntag ➛ ɢᴏᴏᴅ ɴɪɢʜᴛ ᴛᴀɢ
ᴛᴀɢ sᴛᴏᴘ ⇴ /gnstop

๏ /tagall [ᴛᴇxᴛ] ➛ ᴛᴀɢ ᴀʟʟ ᴍᴇᴍʙᴇʀs
ᴛᴀɢ sᴛᴏᴘ ⇴ /alloff /tagoff /tagstop /cancel

๏ /hitag ➛ ʀᴀɴᴅᴏᴍ ʜɪɴᴅɪ ᴍᴇssᴀɢᴇ ᴛᴀɢ
ᴛᴀɢ sᴛᴏᴘ ⇴ /histop

๏ /lifetag ➛ ʀᴀɴᴅᴏᴍ ᴠᴄ ɪɴᴠɪᴛᴇ ᴛᴀɢ
ᴛᴀɢ sᴛᴏᴘ ⇴ /lifestop

๏ /shayari ➛ ʀᴀɴᴅᴏᴍ sʜᴀʏᴀʀɪ ᴛᴀɢ
ᴛᴀɢ sᴛᴏᴘ ⇴ /shstop

๏ /utag [ᴛᴇxᴛ] ➛ ᴀɴʏ ᴡʀɪᴛᴛᴇɴ ᴛᴇxᴛ ᴛᴀɢ
ᴛᴀɢ sᴛᴏᴘ ⇴ /cancel

๏ /admintag [ᴛᴇxᴛ] ➛ ᴛᴀɢ ᴀʟʟ ᴀᴅᴍɪɴs
๏ /atag ➛ ᴍᴇɴᴛɪᴏɴ ᴀʟʟ ᴀᴅᴍɪɴs""",
"tools": """<b>ᴛᴏᴏʟs :</b>

/id : ɢᴇᴛ ᴄʜᴀᴛ / ᴜsᴇʀ ɪᴅ.
/info [ʀᴇᴘʟʏ] : ᴜsᴇʀ ɪɴғᴏ.
/weather [ᴄɪᴛʏ] : ᴡᴇᴀᴛʜᴇʀ ɪɴғᴏ.
/tr [ʟᴀɴɢ] [ᴛᴇxᴛ] : ᴛʀᴀɴsʟᴀᴛᴇ ᴛᴇxᴛ.
/tts [ᴛᴇxᴛ] : ᴛᴇxᴛ ᴛᴏ sᴘᴇᴇᴄʜ.
/qr [ᴛᴇxᴛ] : ᴍᴀᴋᴇ ǫʀ ᴄᴏᴅᴇ.
/password [ʟᴇɴɢᴛʜ] : ʀᴀɴᴅᴏᴍ ᴘᴀssᴡᴏʀᴅ.
/calc [ᴇxᴘʀᴇssɪᴏɴ] : ᴄᴀʟᴄᴜʟᴀᴛᴏʀ.
/github [ᴜsᴇʀɴᴀᴍᴇ] : ɢɪᴛʜᴜʙ ᴘʀᴏғɪʟᴇ.
/search [ǫᴜᴇʀʏ] : ʏᴏᴜᴛᴜʙᴇ sᴇᴀʀᴄʜ.
/song [ǫᴜᴇʀʏ] : ᴅᴏᴡɴʟᴏᴀᴅ ᴀ sᴏɴɢ.""",
"sudo": """<b>sᴜᴅᴏ ᴄᴏᴍᴍᴀɴᴅs :</b>

/addsudo /delsudo /delallsudo : ᴍᴀɴᴀɢᴇ sᴜᴅᴏ ᴜsᴇʀs [ᴏᴡɴᴇʀ ᴏɴʟʏ].
/sudolist : sʜᴏᴡ sᴜᴅᴏ ᴜsᴇʀs.
/activevc /activevideo /ac : ᴀᴄᴛɪᴠᴇ ᴠᴏɪᴄᴇ ᴄʜᴀᴛs.
/logger [ᴇɴᴀʙʟᴇ/ᴅɪsᴀʙʟᴇ] : ᴘʟᴀʏ ʟᴏɢs.
/maintenance [ᴇɴᴀʙʟᴇ/ᴅɪsᴀʙʟᴇ] : ᴍᴀɪɴᴛᴇɴᴀɴᴄᴇ ᴍᴏᴅᴇ.
/logs : ɢᴇᴛ ʙᴏᴛ ʟᴏɢs.
/broadcast : ʙʀᴏᴀᴅᴄᴀsᴛ ᴍᴇssᴀɢᴇ.
/restart : ʀᴇsᴛᴀʀᴛ ᴛʜᴇ ʙᴏᴛ.
/leavegroup [ᴄʜᴀᴛ ɪᴅ] : ʟᴇᴀᴠᴇ ᴀ ɢʀᴏᴜᴘ [ᴏᴡɴᴇʀ ᴏɴʟʏ].
/setpfp /delpfp /setbio /setname : ᴀssɪsᴛᴀɴᴛ ᴘʀᴏғɪʟᴇ [ᴏᴡɴᴇʀ ᴏɴʟʏ].""",
"speed": """<b>sᴘᴇᴇᴅ ᴄᴏᴍᴍᴀɴᴅs :</b>

ʏᴏᴜ ᴄᴀɴ ᴄᴏɴᴛʀᴏʟ ᴛʜᴇ ᴘʟᴀʏʙᴀᴄᴋ sᴘᴇᴇᴅ ᴏғ ᴛʜᴇ ᴏɴɢᴏɪɴɢ sᴛʀᴇᴀᴍ. [ᴀᴅᴍɪɴs ᴏɴʟʏ]

/speed or /playback : ғᴏʀ ᴀᴅᴊᴜsᴛɪɴɢ ᴛʜᴇ ᴀᴜᴅɪᴏ ᴘʟᴀʏʙᴀᴄᴋ sᴘᴇᴇᴅ ɪɴ ɢʀᴏᴜᴘ.
/cspeed or /cplayback : ғᴏʀ ᴀᴅᴊᴜsᴛɪɴɢ ᴛʜᴇ ᴀᴜᴅɪᴏ ᴘʟᴀʏʙᴀᴄᴋ sᴘᴇᴇᴅ ɪɴ ᴄʜᴀɴɴᴇʟ.""",
"autoplay": """<b>ᴀᴜᴛᴏ ᴘʟᴀʏ :</b>

/autoplay : ᴏᴘᴇɴ ᴛʜᴇ ᴀᴜᴛᴏ ᴘʟᴀʏ sᴇᴛᴛɪɴɢs ᴘᴀɴᴇʟ ғᴏʀ ᴛʜɪs ɢʀᴏᴜᴘ.

ᴡʜᴇɴ ᴇɴᴀʙʟᴇᴅ, ᴛʜᴇ ʙᴏᴛ ᴀᴜᴛᴏᴍᴀᴛɪᴄᴀʟʟʏ ᴘʟᴀʏs ʀᴇʟᴀᴛᴇᴅ sᴏɴɢs ᴡʜᴇɴ ᴛʜᴇ ǫᴜᴇᴜᴇ ᴇɴᴅs.""",
"mass": """<b>ᴍᴀꜱꜱ ᴀᴄᴛɪᴏɴ ᴄᴏᴍᴍᴀɴᴅs :</b>

ɴᴏᴛᴇ : ᴏɴʟʏ ɢʀᴏᴜᴘ ᴏᴡɴᴇʀ ᴏʀ ʙᴏᴛ ᴏᴡɴᴇʀ/sᴜᴅᴏ ᴄᴀɴ ᴜsᴇ ᴍᴀss ᴀᴄᴛɪᴏɴ.

/banall : ʙᴀɴ ᴀʟʟ ɢʀᴏᴜᴘ ᴍᴇᴍʙᴇʀꜱ.
/unbanall : ᴜɴʙᴀɴ ᴀʟʟ ʙᴀɴɴᴇᴅ ɢʀᴏᴜᴘ ᴍᴇᴍʙᴇʀꜱ.
/muteall : ᴍᴜᴛᴇ ᴀʟʟ ɢʀᴏᴜᴘ ᴍᴇᴍʙᴇʀꜱ.
/unmuteall : ᴜɴᴍᴜᴛᴇ ᴀʟʟ ᴍᴜᴛᴇᴅ ɢʀᴏᴜᴘ ᴍᴇᴍʙᴇʀꜱ.
/kickall : ᴋɪᴄᴋ ᴀʟʟ ɢʀᴏᴜᴘ ᴍᴇᴍʙᴇʀꜱ.
/unpinall : ᴜɴᴘɪɴᴅ ᴀʟʟ ᴘɪɴɴᴇᴅ ᴍᴇꜱꜱᴇɢᴇꜱ ɪɴ ɢʀᴏᴜᴘ.""",
}


# ───────────────────────── LOGGER / ERROR REPORTING ─────────────────────────
ERR_TXT = "» sᴏᴍᴇᴛʜɪɴɢ ᴡᴇɴᴛ ᴡʀᴏɴɢ ᴡʜɪʟᴇ ᴘʀᴏᴄᴇssɪɴɢ ʏᴏᴜʀ ǫᴜᴇʀʏ.\n\nᴇxᴄᴇᴘᴛɪᴏɴ : {}"


def log_target() -> int:
    return LOG_GROUP_ID or (OWNER_ID if store.logger else 0)


_EXPLAIN = [
    (("ChatAdminRequired", "NoActiveGroupCall", "GroupCall", "GroupcallForbidden"),
     "No voice chat is running, or the bot/assistant doesn't have the admin right it needs.",
     "Start a voice chat in the group and give the bot admin rights (Manage video chats, Invite users via link)."),
    (("FloodWait", "FLOOD_WAIT"),
     "Telegram told the bot to slow down (too many requests in a short time).",
     "Nothing needed, it fixes itself. Avoid sending many commands quickly."),
    (("PeerIdInvalid", "ChannelInvalid", "ChatInvalid"),
     "The bot doesn't know this chat or user yet.",
     "Make sure the bot is added to the group (as admin), or the user has started the bot."),
    (("UserNotParticipant", "UserBannedInChannel", "ChannelPrivate", "ChatForbidden"),
     "The bot or the assistant was removed or banned from the chat, or can't access it.",
     "Add them again or unban them."),
    (("ChatWriteForbidden", "MessageWriteForbidden", "SlowmodeWait"),
     "The bot is not allowed to send messages in that chat.",
     "Check the group permissions for the bot."),
    (("MessageNotModified",),
     "The bot tried to edit a message with the same content (harmless).",
     "No action needed."),
    (("MessageIdInvalid", "MessageDeleteForbidden", "MessageNotFound"),
     "The message was already deleted or can't be changed.",
     "Usually harmless. If deleting fails, give the bot the 'Delete messages' right."),
    (("Failed to extract any player response", "Unable to extract", "Requested format is not available"),
     "YouTube changed something and the bot's downloader (yt-dlp) is out of date.",
     "The bot updates yt-dlp by itself on restart. Restart the bot, or set COOKIES_FILE."),
    (("Sign in to confirm", "not a bot", "cookies"),
     "YouTube is blocking the bot (it asks to prove it's not a robot).",
     "Add fresh YouTube cookies (COOKIES_FILE) or use the music API."),
    (("Video unavailable", "Private video", "has been removed", "unavailable"),
     "That video can't be played (removed, private, or blocked in the region).",
     "Try a different song."),
    (("HTTP Error 429", "Too Many Requests"),
     "The music API or YouTube said there were too many requests (limit reached).",
     "Wait a few minutes, or add another API key."),
    (("HTTP Error 403", "HTTP Error 401", "Unauthorized"),
     "The music API or YouTube refused the request.",
     "Check MUSIC_API_KEY and try again later."),
    (("timed out", "TimeoutError", "ReadTimeout", "ConnectTimeout"),
     "A server took too long to answer.",
     "Usually temporary. Try again."),
    (("ConnectionError", "URLError", "Name or service not known", "Temporary failure"),
     "The bot couldn't reach the internet or a server.",
     "Usually temporary. Check the hosting service if it keeps happening."),
    (("ffmpeg", "ffprobe"),
     "ffmpeg is missing or failed (it is needed to play audio/video).",
     "Deploy with the Dockerfile that installs ffmpeg."),
    (("MongoDB", "ServerSelectionTimeout", "pymongo", "OperationFailure"),
     "The bot couldn't talk to MongoDB.",
     "Check MONGO_DB_URI, and in Atlas allow access from anywhere (0.0.0.0/0)."),
    (("API response has no URL",),
     "The music API replied without a playable link.",
     "The bot switches to yt-dlp by itself. If it keeps happening, check the API."),
    (("File is larger", "File is too large"),
     "The file is too big to play.",
     "Use a smaller file."),
    (("KeyError", "AttributeError", "TypeError", "ValueError", "IndexError", "NameError",
      "UnboundLocalError"),
     "A bug in the bot's code.",
     "Send the technical details below to the developer."),
]
_WHERE = {
    "play": "Playing a song", "ctrl": "A player command (pause / skip / seek ...)",
    "tag": "Tagging members", "broadcast": "Broadcast", "admintag": "Tagging admins",
    "info": "/info", "weather": "/weather", "tr": "/tr", "tts": "/tts", "qr": "/qr",
    "github": "/github", "search": "/search", "joke": "/joke", "leavegroup": "/leavegroup",
    "setpfp": "Assistant profile photo", "delpfp": "Assistant profile photo",
    "setbio": "Assistant bio", "setname": "Assistant name",
}


def explain_error(name: str, text: str):
    hay = f"{name}: {text}".lower()
    for keys, simple, fix in _EXPLAIN:
        if any(k.lower() in hay for k in keys):
            return simple, fix
    return ("Something unexpected went wrong.",
            "Check the technical details below. If it keeps happening, send them to the developer.")


async def _tg_error_log(tb: str, exc, msg: str, where: str = "", chat_id=None):
    target = log_target()
    if not target:
        return
    name = type(exc).__name__ if exc else "Error"
    detail = f"{name}: {exc}" if exc else msg
    simple, fix = explain_error(name, str(exc) if exc else msg)
    chat_line = ""
    if chat_id:
        try:
            ch = await bot.get_chat(chat_id)
            title = ch.title or ch.first_name or str(chat_id)
            uname = f" @{ch.username}" if getattr(ch, "username", None) else ""
            chat_line = f"💬 <b>ᴄʜᴀᴛ :</b> {esc(title)}{esc(uname)} (<code>{chat_id}</code>)\n"
        except Exception:
            chat_line = f"💬 <b>ᴄʜᴀᴛ ɪᴅ :</b> <code>{chat_id}</code>\n"
    text = (
        "<b>❌ ʙᴏᴛ ᴇʀʀᴏʀ</b>\n\n"
        f"📍 <b>ᴡʜᴇʀᴇ :</b> {esc(_WHERE.get(where, where or 'The bot'))}\n{chat_line}\n"
        f"📝 <b>ᴡʜᴀᴛ ʜᴀᴘᴘᴇɴᴇᴅ :</b>\n{simple}\n\n"
        f"💡 <b>ᴡʜᴀᴛ ᴛᴏ ᴅᴏ :</b>\n{fix}\n\n"
        f"<blockquote expandable>🔧 <b>ᴛᴇᴄʜɴɪᴄᴀʟ :</b>\n<code>{esc(detail[:300])}</code>\n\n"
        f"<code>{esc((tb or '')[-1500:])}</code></blockquote>"
    )
    try:
        await bapi("sendMessage", chat_id=target, parse_mode="HTML", text=text[:4000])
    except Exception:
        pass


async def send_log(title: str, rows: list):
    """Log group me sundar event log (sirf jab /logger enable ho)."""
    if not store.logger:
        log.warning("logger off hai: /logger enable bhejo")
        return
    target = LOG_GROUP_ID or OWNER_ID
    body = "\n".join(f"<b>● {label} ➠</b> {value}" for label, value in rows)
    try:
        await bot.send_message(target, f"<blockquote><b>❖ {title}</b>\n\n{body}</blockquote>",
                               disable_web_page_preview=True)
    except Exception as e:
        log.warning("logger send fail (chat %s): %s", target, e)


_BOT_ID = [0]


async def bot_id() -> int:
    if not _BOT_ID[0]:
        _BOT_ID[0] = (await bot.get_me()).id
    return _BOT_ID[0]


async def log_chat_added(m: Message):
    try:
        count = await bot.get_chat_members_count(m.chat.id)
    except Exception:
        count = "?"
    uname = f"@{m.chat.username}" if m.chat.username else "ᴘʀɪᴠᴀᴛᴇ ɢʀᴏᴜᴘ 🔒"
    await send_log("ɴᴇᴡ ɢʀᴏᴜᴘ — ʙᴏᴛ ᴀᴅᴅᴇᴅ", [
        ("ᴄʜᴀᴛ ɴᴀᴍᴇ", esc(m.chat.title or "")), ("ᴄʜᴀᴛ ɪᴅ", f"<code>{m.chat.id}</code>"),
        ("ᴜsᴇʀɴᴀᴍᴇ", esc(uname)), ("ᴍᴇᴍʙᴇʀs", f"<code>{count}</code>"),
        ("ᴀᴅᴅᴇᴅ ʙʏ", mention(m.from_user) if m.from_user else "ᴜɴᴋɴᴏᴡɴ"),
        ("ᴛᴏᴛᴀʟ ɢʀᴏᴜᴘs", f"<code>{len(store.chats)}</code>"),
    ])


async def log_new_user(u):
    await send_log("ɴᴇᴡ ᴜsᴇʀ sᴛᴀʀᴛᴇᴅ ᴛʜᴇ ʙᴏᴛ", [
        ("ɴᴀᴍᴇ", mention(u)), ("ᴜsᴇʀ ɪᴅ", f"<code>{u.id}</code>"),
        ("ᴜsᴇʀɴᴀᴍᴇ", esc(f"@{u.username}" if u.username else "No Username")),
        ("ᴛᴏᴛᴀʟ ᴜsᴇʀs", f"<code>{len(store.users)}</code>"),
    ])


async def report_error(chat_id: int, e: Exception, where: str = ""):
    """User ko exception ka naam batata hai, poora traceback log group me jata hai."""
    log.error("%s error: %s: %s", where, type(e).__name__, e, exc_info=e,
              extra={"where": where, "chat_id": chat_id})
    try:
        await bot.send_message(chat_id, ERR_TXT.format(esc(type(e).__name__)))
    except Exception:
        pass


async def play_log(m: Message, query: str, kind: str, title: str = ""):
    if not store.logger:
        return
    target = LOG_GROUP_ID or OWNER_ID
    if m.chat.id == target:
        return
    u = m.from_user
    chat_user = f"@{m.chat.username}" if m.chat.username else "ᴘʀɪᴠᴀᴛᴇ ɢʀᴏᴜᴘ 🔒"
    user_name = f"@{u.username}" if u and u.username else "No Username"
    title_line = f"<b>● ᴛʀᴀᴄᴋ ➠</b> {esc(title[:120])}\n" if title else ""
    text = (
        f"<blockquote><b>❖ {esc(BOT_NAME)} ᴘʟᴀʏ ʟᴏɢ</b>\n\n"
        f"<b>● ᴄʜᴀᴛ ɪᴅ ➠</b> <code>{m.chat.id}</code>\n"
        f"<b>● ᴄʜᴀᴛ ɴᴀᴍᴇ ➠</b> {esc(m.chat.title or '')}\n"
        f"<b>● ᴄʜᴀᴛ ᴜsᴇʀɴᴀᴍᴇ ➠</b> {esc(chat_user)}\n\n"
        f"<b>● ᴜsᴇʀ ɪᴅ ➠</b> <code>{u.id if u else 0}</code>\n"
        f"<b>● ɴᴀᴍᴇ ➠</b> {mention(u)}\n"
        f"<b>● ᴜsᴇʀɴᴀᴍᴇ ➠</b> {esc(user_name)}\n\n"
        f"<b>● ǫᴜᴇʀʏ ➠</b> {esc(query[:200])}\n{title_line}"
        f"<b>● sᴛʀᴇᴀᴍᴛʏᴘᴇ ➠</b> {kind}</blockquote>"
    )
    try:
        await bot.send_message(target, text, disable_web_page_preview=True)
    except Exception:
        pass


async def startup_log():
    if not LOG_GROUP_ID:
        return
    try:
        await bot.send_message(
            LOG_GROUP_ID,
            f"✅ <b>{esc(BOT_NAME)} sᴛᴀʀᴛᴇᴅ</b>\n\n"
            f"<b>ᴍᴏɴɢᴏᴅʙ :</b> {'ᴄᴏɴɴᴇᴄᴛᴇᴅ' if _mongo() is not None else 'ɴᴏᴛ sᴇᴛ (ᴜsɪɴɢ ᴊsᴏɴ ғɪʟᴇ)'}\n"
            f"<b>ʟᴏɢɢᴇʀ :</b> {'ᴇɴᴀʙʟᴇᴅ' if store.logger else 'ᴅɪsᴀʙʟᴇᴅ'}",
        )
    except Exception as e:
        log.warning("startup log fail: %s", e)


# ───────────────────────── PANEL SENDER ─────────────────────────
def plain_len(text: str) -> int:
    return len(re.sub(r"<[^>]+>", "", text))


WELCOME_VIDEO = "https://files.catbox.moe/mlqjjt.mp4"  # /start (welcome) message ka video
STICKER_SECONDS = 1  # sticker itni der dikhega, phir delete hoke welcome message aayega
WELCOME_STICKER = ""  # chaho to yahan sticker ka file_id daalo (ya bot me /add_sticker se set karo)


async def send_panel(chat_id: int, text: str, markup: dict, reply_to: int = None):
    base = {"chat_id": chat_id, "parse_mode": "HTML", "reply_markup": markup}
    if reply_to:  # user ke message pe reply
        base["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    if plain_len(text) <= 1024:
        if WELCOME_VIDEO:
            try:
                return await bapi("sendVideo", video=WELCOME_VIDEO, caption=text,
                                  supports_streaming=True, **base)
            except Exception as e:
                log.warning("panel video fail (photo/text par ja raha): %s", e)
        if store.photo:
            try:
                return await bapi("sendPhoto", photo=store.photo, caption=text, **base)
            except Exception as e:
                log.warning("panel photo fail: %s", e)
    return await bapi("sendMessage", text=text, link_preview_options=NOPREVIEW, **base)


async def show_panel(cq, text: str, markup: dict):
    msg = cq.message
    has_media = bool(msg.photo or msg.video or msg.animation)
    want_photo = bool(WELCOME_VIDEO or store.photo) and plain_len(text) <= 1024  # photo ya video wala panel
    base = {"chat_id": msg.chat.id, "message_id": msg.id,
            "parse_mode": "HTML", "reply_markup": markup}
    try:
        if has_media and want_photo:
            await bapi("editMessageCaption", caption=text, **base)
        elif (not has_media) and not want_photo:
            await bapi("editMessageText", text=text, link_preview_options=NOPREVIEW, **base)
        else:
            await msg.delete()
            await send_panel(msg.chat.id, text, markup)
    except RuntimeError as e:
        if "not modified" not in str(e).lower():
            raise


# ───────────────────────── GUARD (blacklist / maintenance) ─────────────────────────
@bot.on_message(filters.incoming, group=-1)
async def guard(_, m: Message):
    uid = m.from_user.id if m.from_user else 0
    if m.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP) and m.from_user and not m.from_user.is_bot:
        seen_users[m.chat.id][m.from_user.id] = m.from_user
    if m.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        if m.chat.id not in store.chats:
            store.chats.add(m.chat.id)
            store.save()
    elif m.chat.type == ChatType.PRIVATE and uid not in store.users:
        store.users.add(uid)
        store.save()
        if m.from_user:
            asyncio.create_task(log_new_user(m.from_user))
    if uid in SUDO:
        return
    if m.chat.id in store.bl_chats:
        try:
            await bot.leave_chat(m.chat.id)
        except Exception:
            pass
        m.stop_propagation()
    if uid in store.bl_users or uid in store.gbanned:
        m.stop_propagation()
    if store.maintenance and (m.text or "").startswith("/"):
        await m.reply_text("🛠 ʙᴏᴛ ɪs ᴜɴᴅᴇʀ ᴍᴀɪɴᴛᴇɴᴀɴᴄᴇ, ᴘʟᴇᴀsᴇ ᴛʀʏ ʟᴀᴛᴇʀ.")
        m.stop_propagation()


@bot.on_callback_query(group=-1)
async def cb_guard(_, cq):
    uid = cq.from_user.id
    if uid in SUDO:
        return
    if uid in store.bl_users or uid in store.gbanned:
        await cq.answer("❌ ʏᴏᴜ ᴀʀᴇ ʙʟᴏᴄᴋᴇᴅ.", show_alert=True)
        cq.stop_propagation()


@bot.on_message(filters.left_chat_member)
async def left_member(_, m: Message):
    lm = m.left_chat_member
    if lm and lm.id == await bot_id():
        store.chats.discard(m.chat.id)
        store.save()
        await send_log("ʙᴏᴛ ʀᴇᴍᴏᴠᴇᴅ ғʀᴏᴍ ᴀ ɢʀᴏᴜᴘ", [
            ("ᴄʜᴀᴛ ɴᴀᴍᴇ", esc(m.chat.title or "")), ("ᴄʜᴀᴛ ɪᴅ", f"<code>{m.chat.id}</code>"),
            ("ʀᴇᴍᴏᴠᴇᴅ ʙʏ", mention(m.from_user) if m.from_user else "ᴜɴᴋɴᴏᴡɴ"),
            ("ᴛᴏᴛᴀʟ ɢʀᴏᴜᴘs", f"<code>{len(store.chats)}</code>"),
        ])


@bot.on_message(filters.new_chat_members)
async def new_members(_, m: Message):
    my_id = await bot_id()
    for u in m.new_chat_members:
        if u.id == my_id:
            asyncio.create_task(log_chat_added(m))
        elif u.id in store.gbanned:
            try:
                await bot.ban_chat_member(m.chat.id, u.id)
            except Exception:
                pass


# ───────────────────────── START / HELP ─────────────────────────
@bot.on_message(filters.command("start"))
async def start_cmd(_, m: Message):
    # 1) pehle sticker (user ke message pe reply), 2) ~1 sec baad sticker delete, 3) phir welcome message (reply me)
    sticker = store.sticker or WELCOME_STICKER
    if sticker:
        try:
            sent = await bapi("sendSticker", chat_id=m.chat.id, sticker=sticker,
                              reply_parameters={"message_id": m.id, "allow_sending_without_reply": True})
            await asyncio.sleep(STICKER_SECONDS)
            try:
                await bapi("deleteMessage", chat_id=m.chat.id, message_id=sent["message_id"])
            except Exception as e:
                log.warning("start sticker delete fail: %s", e)
        except Exception as e:
            log.warning("start sticker fail: %s", e)
    await send_panel(m.chat.id, start_caption(m.from_user), start_markup(), reply_to=m.id)


@bot.on_message(filters.command("help"))
async def help_cmd(_, m: Message):
    await send_panel(m.chat.id, HELP_MAIN, help_markup())


@bot.on_callback_query(filters.regex(r"^help:"))
async def help_cb(_, cq):
    key = cq.data.split(":", 1)[1]
    if key == "main":
        await show_panel(cq, HELP_MAIN, help_markup())
    elif key.startswith("pg") and key[2:].isdigit():
        await show_panel(cq, HELP_MAIN, help_markup(int(key[2:])))
    elif key == "back":
        await show_panel(cq, start_caption(cq.from_user), start_markup())
    elif key in HELP:
        await show_panel(cq, HELP[key], back_markup(key))
    await cq.answer()


@bot.on_message(filters.command("add_sticker") & SUDO_F)
async def add_sticker(_, m: Message):
    src = m if m.sticker else m.reply_to_message
    if not src or not src.sticker:
        return await m.reply_text("❌ ʀᴇᴘʟʏ ᴛᴏ ᴀ sᴛɪᴄᴋᴇʀ ᴡɪᴛʜ <code>/add_sticker</code>.")
    store.sticker = src.sticker.file_id
    store.save()
    await m.reply_text("✅ sᴛᴀʀᴛ sᴛɪᴄᴋᴇʀ ʜᴀs ʙᴇᴇɴ sᴇᴛ.")


@bot.on_message(filters.command("add_photo") & SUDO_F)
async def add_photo(_, m: Message):
    src = m if m.photo else m.reply_to_message
    if not src or not src.photo:
        return await m.reply_text("❌ ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴘʜᴏᴛᴏ ᴡɪᴛʜ <code>/add_photo</code> ᴏʀ sᴇɴᴅ ᴀ ᴘʜᴏᴛᴏ ᴡɪᴛʜ ɪᴛ ɪɴ ᴛʜᴇ ᴄᴀᴘᴛɪᴏɴ.")
    store.photo = src.photo.file_id
    store.save()
    await m.reply_text("✅ sᴛᴀʀᴛ ᴘʜᴏᴛᴏ ʜᴀs ʙᴇᴇɴ sᴇᴛ.")


@bot.on_message(filters.command("ping"))
async def ping_cmd(_, m: Message):
    t0 = time.time()
    r = await m.reply_text("🏓 ...")
    ms = round((time.time() - t0) * 1000)
    await r.edit_text(qt(f"🏓 <b>ᴘɪɴɢ:</b> {mono(ms)} ᴍs") + "\n" + qt(sys_stats()))


@bot.on_message(filters.command("stats"))
async def stats_cmd(_, m: Message):
    await m.reply_text(
        qt(
            f"<b>ᴄʜᴀᴛs:</b> {mono(len(store.chats))}\n"
            f"<b>ᴜsᴇʀs:</b> {mono(len(store.users))}\n"
            f"<b>ᴀᴄᴛɪᴠᴇ sᴛʀᴇᴀᴍs:</b> {mono(len(queues))}\n"
            f"<b>ʙʟᴀᴄᴋʟɪsᴛᴇᴅ ᴄʜᴀᴛs:</b> {mono(len(store.bl_chats))}\n"
            f"<b>ʙʟᴏᴄᴋᴇᴅ ᴜsᴇʀs:</b> {mono(len(store.bl_users))}\n"
            f"<b>ɢʙᴀɴɴᴇᴅ ᴜsᴇʀs:</b> {mono(len(store.gbanned))}"
        ) + "\n" + qt(sys_stats())
    )


# ───────────────────────── PLAYER CORE ─────────────────────────
def played(t: dict, spd: float = 1.0) -> float:
    if t.get("paused") or not t.get("t0"):
        return t.get("pos", 0)
    return t.get("pos", 0) + (time.time() - t["t0"]) * spd


def track_ended(t: dict, spd: float = 1.0) -> bool:
    if t.get("live") or not t.get("duration") or t.get("paused"):
        return False
    return played(t, spd) >= t["duration"] + 5


async def real_time(target: int):
    """py-tgcalls se asli played-time (seconds). Na mile to None."""
    for name in ("time", "played_time"):
        fn = getattr(calls, name, None)
        if fn is None:
            continue
        try:
            return int(await fn(target))
        except Exception:
            return None
    return None


async def stream_stalled(target: int, track: dict) -> bool:
    """Gaana pehle chal raha tha (time badh raha tha) par ab ruk gaya = stream khatam."""
    if track.get("paused") or not track.get("rt_moved"):
        return False
    d = track.get("duration")
    if d and played(track, speeds.get(target, 1.0)) < d - 20:
        return False  # gaana abhi beech me hai, khatam nahi: naya gaana queue me jayega
    a = await real_time(target)
    await asyncio.sleep(1.2)  # time poore seconds me aata hai: 0.5s me chalte gaane par bhi same dikhta tha
    b = await real_time(target)
    return a is not None and a == b


async def _watch(target: int, track: dict):
    """stream_end event miss ho jaye to bhi gaana khatam hote hi queue aage badhe."""
    last_pt, still = None, 0
    try:
        while True:
            await asyncio.sleep(3)
            qu = queues.get(target)
            if not qu or qu[0] is not track:
                return
            if track.get("paused"):
                last_pt, still = None, 0
                continue
            if track_ended(track, speeds.get(target, 1.0)):
                break
            pt = await real_time(target)
            if pt is not None:
                if last_pt is not None and pt != last_pt:
                    track["rt_moved"] = True
                    still = 0
                elif last_pt is not None and track.get("rt_moved"):
                    still += 1
                last_pt = pt
                if track.get("rt_moved") and still >= 3 and time.time() - track.get("started", 0) > 12:
                    log.info("stream ruk gayi (time=%s) chat %s", pt, target)
                    break
        last_wd[target] = time.time()
        log.info("watchdog: track khatam, next chala raha hu (chat %s)", target)
        await advance(target, from_end=True)
    except asyncio.CancelledError:
        pass
    except Exception as e:
        log.error("watchdog error: %s", e)


def cancel_watch(target: int):
    w = watchers.pop(target, None)
    if w and w is not asyncio.current_task():
        w.cancel()


def schedule_watch(target: int, track: dict):
    cancel_watch(target)
    watchers[target] = asyncio.create_task(_watch(target, track))


def card_text(t: dict, link: str = None) -> str:
    """Card text. link do to video preview ka chhupa link pehli line ke ㅤ me rehta hai (alag line nahi)."""
    dur = "ʟɪᴠᴇ" if t.get("live") else f"{fmt_duration(t['duration'])} ᴍɪɴᴜᴛᴇs"
    mark = f'<a href="{link}">▣</a>' if link else "▣"  # video preview ka link ▣ par: koi extra space nahi
    return (
        qt(
            f"{mark} <b>ᴛɪᴛʟᴇ:</b> {title_html(t, 23)}\n"
            f"▣ <b>ᴅᴜʀᴀᴛɪᴏɴ:</b> {dur}\n"
            f"▣ <b>ʀᴇǫᴜᴇsᴛᴇᴅ:</b> {t['by']}"
        ) + "\n"
        + qt(f'❖ <b>ᴅᴇᴠᴇʟᴏᴘᴇʀ »</b> <a href="{OWNER_URL}">{DEV_NAME}</a>')
    )


def player_markup(target: int, first: bool = False) -> dict:
    """Inline keyboard (message ke bahar). first=True: ▷ II ▢ + ᴀᴜᴛᴏᴘʟᴀʏ + close."""
    if first:
        return KB([
            [
                B("▷", cb=f"ply:resume:{target}", style=P),
                B("II", cb=f"ply:pause:{target}", style=P),
                B("▢", cb=f"ply:stop:{target}", style=P),
            ],
            [B("ᴀᴜᴛᴏᴘʟᴀʏ", cb=f"ply:autoplay:{target}", style=S)],
            [B("◉ ᴄʟᴏsᴇ ◉", cb=f"ply:close:{target}", style=D)],
        ])
    # 2nd song se aage: normal buttons (message ke neeche), autoplay nahi
    return KB([
        [
            B("▷", cb=f"ply:resume:{target}"),
            B("II", cb=f"ply:pause:{target}"),
            B("▢", cb=f"ply:stop:{target}"),
        ],
        [B("˹ ᴍʏ ʜσᴍє ˼", url=HOME_URL, style=P), B("˹ ᴍʏ ᴍᴧsᴛєʀ ˼", url=OWNER_URL, style=P)],
        [B("◉ ᴄʟᴏsᴇ ◉", cb=f"ply:close:{target}", style=D)],
    ])


# ───────── Telegram RICH MESSAGE (Bot API 10.3: sendRichMessage) ─────────
WAVE = "•ıı|ı|ıı||||ııı|ıı|ı|ıı||||ıı|ıı•"


def resc(x) -> str:
    """Rich HTML text escape (sirf & < >)."""
    return str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def rattr(x) -> str:
    return resc(x).replace('"', "&quot;")


def rbtn(text: str, data: str, style: str = None) -> str:
    """Message ke ANDAR wala button (callback)."""
    st = f' style="{style}"' if style else ""
    return f'<tg-button type="callback_data"{st} data="{rattr(data)}">{resc(text)}</tg-button>'


def rrow(*btns: str) -> str:
    return "<tg-button-row>" + "".join(btns) + "</tg-button-row>"


async def send_rich(chat_id: int, html: str, reply_markup: dict = None, media: list = None,
                    reply_to: int = None):
    kw = {"reply_markup": reply_markup} if reply_markup else {}
    if reply_to:
        kw["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    rm = {"html": html, "skip_entity_detection": True}
    if media:
        rm["media"] = media
    return await bapi("sendRichMessage", chat_id=chat_id, rich_message=rm, **kw)


def _title_link(t: dict, n: int = 0) -> str:
    title = resc((t.get("title") or "")[:n] if n else (t.get("title") or ""))
    return f'<a href="{rattr(t["link"])}">{title}</a>' if t.get("link") else title


NEXT_BUTTONS_INSIDE = False  # False = 2nd song ke buttons message ke neeche (normal). True = andar
_rich_err_t = [0.0]


def rich_first_variants(t: dict, target: int) -> list:
    """VC ka 1st song: quote(video + title) / centered quote / waveform / buttons andar."""
    live = bool(t.get("live"))
    dur = "ʟɪᴠᴇ" if live else fmt_duration(t.get("duration"))
    dur_q = "ʟɪᴠᴇ" if live else f"{dur} ᴍɪɴ"
    info = (
        f"<blockquote>✦ <b><u>ᴅᴜʀᴀᴛɪᴏɴ</u></b>: <i>{dur_q}</i><br>"
        f"✦ <b><u>ʀᴇǫᴜᴇsᴛᴇᴅ</u></b>: {t['by']}</blockquote>"
        f"<pre>» {resc(WAVE)} {dur}</pre>"
    )
    btns = (
        rrow(rbtn("▷", f"ply:resume:{target}", P),
             rbtn("II", f"ply:pause:{target}", P),
             rbtn("▢", f"ply:stop:{target}", P))
        + rrow(rbtn("ᴀᴜᴛᴏᴘʟᴀʏ", f"ply:autoplay:{target}", S))
        + rrow(rbtn("◉ ᴄʟᴏsᴇ ◉", f"ply:close:{target}", D))
    )
    vid = f'<video src="{rattr(CATBOX_FIRST)}"></video>'
    ttl = f"<p>ㅤ▣ <b>ᴛɪᴛʟᴇ:</b> {_title_link(t, 23)}</p>"
    return [
        f"<blockquote>{vid}{ttl}</blockquote>" + info + btns,   # 1) screenshot jaisa
        vid + ttl + info + btns,                                 # 2) blockquote reject ho to
        f"<blockquote>{ttl}</blockquote>" + info + btns,        # 3) video na chale tab bhi layout + buttons andar
    ]


NEXT_AS_MEDIA = True  # 2nd song se aage: purane code jaisa media-message card (True) ya rich message (False)
NEXT_VIDEO_W, NEXT_VIDEO_H = 240, 135  # 2nd card ka media size (chhota chahiye to ghatao, bada chahiye to badhao)


def _draw_player_card(art_bytes: bytes, title: str, by: str, total: str) -> bytes:
    """Gaane ke art se player-style thumbnail (1280x720) banata hai."""
    import io
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

    art = Image.open(io.BytesIO(art_bytes)).convert("RGB")
    bg = ImageOps.fit(art, (1280, 720)).filter(ImageFilter.GaussianBlur(45))
    img = ImageEnhance.Brightness(bg).enhance(0.3)
    cover = ImageOps.fit(art, (500, 500))
    mask = Image.new("L", cover.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, 499, 499), 45, fill=255)
    img.paste(cover, (100, 110), mask)
    d = ImageDraw.Draw(img)
    font = lambda n: ImageFont.load_default(size=n)

    def cut(text, f, width=480):
        text = " ".join(str(text).split())
        if d.textlength(text, font=f) <= width:
            return text
        while text and d.textlength(text + "...", font=f) > width:
            text = text[:-1]
        return text + "..."

    by = "".join(c for c in str(by) if ord(c) < 0x250).strip() or "Now Playing"  # font me na hone wale akshar hatao
    title = str(title).split("(")[0].split("|")[0].strip() or str(title)
    grey = (170, 170, 170)

    def bold(xy, text, f, fill):
        d.text(xy, text, font=f, fill=fill, stroke_width=1, stroke_fill=fill)

    bold((720, 135), cut(title, font(42), 330), font(42), "white")
    bold((720, 190), cut(by, font(26), 440), font(26), grey)
    for x in (1096, 1165):  # star aur menu ke gol button
        d.ellipse((x - 23, 140, x + 23, 186), fill=(60, 55, 58))
    star = [(1096, 150), (1099, 159), (1109, 159), (1101, 165), (1104, 175),
            (1096, 169), (1088, 175), (1091, 165), (1083, 159), (1093, 159)]
    d.line(star + star[:1], fill="white", width=2)
    for x in (1154, 1165, 1176):
        d.ellipse((x - 3, 160, x + 3, 166), fill="white")
    d.rounded_rectangle((718, 225, 1186, 234), 4, fill=(150, 130, 130))
    d.rounded_rectangle((718, 225, 820, 234), 4, fill="white")
    bold((720, 248), "0:00", font(22), "white")
    bold((1184 - d.textlength(total, font=font(22)), 248), total, font(22), "white")
    for x, way in ((800, -1), (1104, 1)):  # pichla / agla
        for off in (-13, 13):
            c = x + off
            d.polygon([(c - 15 * way, 345), (c - 15 * way, 377), (c + 15 * way, 361)], fill="white")
    d.rounded_rectangle((932, 333, 947, 389), 3, fill="white")
    d.rounded_rectangle((958, 333, 973, 389), 3, fill="white")

    def speaker(x):
        d.polygon([(x, 480), (x + 5, 480), (x + 13, 473), (x + 13, 495), (x + 5, 488), (x, 488)], fill="white")

    speaker(721)
    speaker(1155)
    for r in (7, 13):
        d.arc((1168 - r, 484 - r, 1168 + r, 484 + r), -55, 55, fill="white", width=2)
    d.rounded_rectangle((755, 480, 1137, 489), 4, fill=(150, 130, 130))
    d.rounded_rectangle((755, 480, 835, 489), 4, fill="white")
    d.rounded_rectangle((822, 553, 864, 586), 8, outline=grey, width=4)  # lyrics
    d.polygon([(832, 585), (846, 585), (832, 596)], fill=grey)
    for x in (833, 847):
        d.rectangle((x, 563, x + 6, 572), fill=grey)
    for r in (10, 19):  # cast
        d.arc((952 - r, 571 - r, 952 + r, 571 + r), 140, 40, fill=grey, width=4)
    d.polygon([(952, 574), (940, 593), (964, 593)], fill=grey)
    for y in (557, 573, 589):  # list
        d.ellipse((1035, y - 3, 1041, y + 3), fill=grey)
        d.rectangle((1050, y - 2, 1076, y + 2), fill=grey)
    out = io.BytesIO()
    img.crop((0, 29, 1280, 691)).resize((640, 331), Image.LANCZOS).save(out, "JPEG", quality=92)  # chhota card
    return out.getvalue()


def _make_card_url(thumb: str, title: str, by: str, total: str) -> str:
    """Card banakar catbox par upload karta hai aur uska link deta hai."""
    with urllib.request.urlopen(urllib.request.Request(thumb, headers=UA), timeout=6) as r:
        card = _draw_player_card(r.read(5_000_000), title, by, total)
    edge = "----card" + str(int(time.time() * 1000))
    body = (
        f'--{edge}\r\nContent-Disposition: form-data; name="reqtype"\r\n\r\nfileupload\r\n'
        f'--{edge}\r\nContent-Disposition: form-data; name="fileToUpload"; filename="card.jpg"\r\n'
        "Content-Type: image/jpeg\r\n\r\n"
    ).encode() + card + f"\r\n--{edge}--\r\n".encode()
    req = urllib.request.Request(
        "https://catbox.moe/user/api.php", data=body,
        headers={**UA, "Content-Type": f"multipart/form-data; boundary={edge}"})
    for attempt in (1, 2, 3):  # catbox kabhi kabhi fail hota hai
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                url = r.read(300).decode().strip()
            break
        except Exception:
            if attempt == 3:
                raise
            time.sleep(1)
    if not url.startswith("https://"):
        raise RuntimeError(f"upload fail: {url[:100]}")
    return url


def _is_image(url: str) -> bool:
    return url.lower().split("?")[0].endswith((".jpg", ".jpeg", ".png", ".webp"))


def rich_next_variants(t: dict, target: int) -> list:
    """2nd song se aage: video quote + expandable details + developer (+ buttons andar)."""
    dur = "ʟɪᴠᴇ" if t.get("live") else f"{fmt_duration(t['duration'])} ᴍɪɴᴜᴛᴇs"
    body = (
        "<blockquote expandable>"
        f"▣ <b>ᴛɪᴛʟᴇ:</b> {_title_link(t, 23)}<br>"
        f"▣ <b>ᴅᴜʀᴀᴛɪᴏɴ:</b> {dur}<br>"
        f"▣ <b>ʀᴇǫᴜᴇsᴛᴇᴅ:</b> {t['by']}"
        "</blockquote>"
        f'<blockquote>❖ <b>ᴅᴇᴠᴇʟᴏᴘᴇʀ »</b> <a href="{rattr(OWNER_URL)}">{resc(DEV_NAME)}</a></blockquote>'
    )
    btns = ""
    if NEXT_BUTTONS_INSIDE:
        btns = (
            rrow(rbtn("▷", f"ply:resume:{target}"), rbtn("II", f"ply:pause:{target}"),
                 rbtn("▢", f"ply:stop:{target}"))
            + rrow(f'<tg-button type="url" style="primary" url="{rattr(HOME_URL)}">˹ ᴍʏ ʜσᴍє ˼</tg-button>',
                   f'<tg-button type="url" style="primary" url="{rattr(OWNER_URL)}">˹ ᴍʏ ᴍᴧsᴛєʀ ˼</tg-button>')
            + rrow(rbtn("◉ ᴄʟᴏsᴇ ◉", f"ply:close:{target}", D))
        )
    url = CATBOX_NEXT
    plain = (f'<img src="{rattr(url)}"/>' if _is_image(url)
             else f'<video src="{rattr(url)}"></video>')
    out = []
    thumb = str(t.get("card") or t.get("thumb") or "")
    if thumb.startswith("http"):  # gaane ka thumbnail quote ke andar
        out.append((f'<blockquote><img src="{rattr(thumb)}"/></blockquote>' + body + btns, None))
        out.append(out[-1])  # Telegram kabhi pehli baar link nahi utha pata: ek baar aur
        raw = str(t.get("thumb") or "")
        if raw.startswith("http") and raw != thumb:  # card reject ho to sada thumbnail, video nahi
            out.append((f'<blockquote><img src="{rattr(raw)}"/></blockquote>' + body + btns, None))
    if not _is_image(url):
        # chhota size (Tidal jaisa): width/height hint ke saath
        sized = '<video src="tg://video?id=nv"></video>'
        media = [{"id": "nv", "media": {"type": "video", "media": url,
                                        "width": NEXT_VIDEO_W, "height": NEXT_VIDEO_H}}]
        out.append((f"<blockquote>{sized}</blockquote>" + body + btns, media))
    out.append((f"<blockquote>{plain}</blockquote>" + body + btns, None))
    out.append((body + btns, None))  # media bilkul na chale tab bhi layout
    return out


async def _rich_fail_report(errs: list, note: str = "Rich card fail hua, purana card bheja."):
    """Rich card reject hua to asli Telegram error owner/log group ko (har 60 sec me ek baar)."""
    if time.time() - _rich_err_t[0] < 60:
        return
    _rich_err_t[0] = time.time()
    try:
        await bot.send_message(
            LOG_GROUP_ID or OWNER_ID,
            f"⚠️ <b>{esc(note)}</b>\nTelegram error:\n<code>"
            + esc(" | ".join(dict.fromkeys(errs))[:900]) + "</code>")
    except Exception:
        pass


async def send_card(target: int, t: dict, first: Optional[bool] = None):
    """first=None: auto (VC session ka 1st card = style 1, uske baad hamesha style 2)."""
    chat = notify.get(target, target)
    if first is None:
        first = target not in first_card_sent
        if first:
            first_card_sent.add(target)  # pehle mark: race me 2 baar 1st card na aaye
    if not first and not t.get("card") and str(t.get("thumb") or "").startswith("http"):
        try:
            total = "LIVE" if t.get("live") else str(fmt_duration(t["duration"]))
            who = unescape(re.sub(r"<[^>]+>", "", str(t.get("by") or "")))
            t["card"] = await asyncio.wait_for(
                run(_make_card_url, t["thumb"], t.get("title") or "",
                    str(t.get("channel") or t.get("uploader") or who), total), 40)
        except Exception as e:  # card na bane to seedha thumbnail
            log.warning("thumbnail card fail: %s", e)
    variants = rich_first_variants(t, target) if first else rich_next_variants(t, target)
    markup = None if (first or NEXT_BUTTONS_INSIDE) else player_markup(target, False)
    errs = []
    if not first and NEXT_AS_MEDIA:
        # purane code jaisa: media message (video + caption + neeche inline buttons) -> chhota, Tidal jaisa
        pic = str(t.get("card") or t.get("thumb") or "")
        pic = pic if pic.startswith("http") else CATBOX_NEXT
        try:  # 1) demo jaisa: link preview (video chhota, bubble narrow) + neeche normal buttons
            return await bapi(
                "sendMessage", chat_id=chat, parse_mode="HTML",
                text=card_text(t, link=rattr(pic)),
                link_preview_options={"url": pic, "show_above_text": True,
                                      "prefer_large_media": True},
                reply_markup=player_markup(target, False))
        except Exception as e:
            errs.append(str(e))
            log.warning("preview card fail: %s", e)
        try:  # 2) media message (video + caption)
            base = {"chat_id": chat, "parse_mode": "HTML", "caption": card_text(t),
                    "reply_markup": player_markup(target, False)}
            if pic != CATBOX_NEXT or _is_image(pic):
                return await bapi("sendPhoto", photo=pic, **base)
            return await bapi("sendVideo", video=CATBOX_NEXT, supports_streaming=True, **base)
        except Exception as e:
            errs.append(str(e))
            log.warning("media card fail: %s", e)
    for v in variants:
        h, media = v if isinstance(v, tuple) else (v, None)
        try:
            return await send_rich(chat, h, reply_markup=markup, media=media)
        except Exception as e:
            errs.append(str(e))
            log.warning("rich card variant fail: %s", e)
    asyncio.create_task(_rich_fail_report(errs))
    # aakhri fallback: purana card (thumbnail photo + inline buttons)
    base = {"chat_id": chat, "parse_mode": "HTML", "reply_markup": player_markup(target, first)}
    try:
        await bapi("sendPhoto", photo=t["thumb"], caption=card_text(t), **base)
    except Exception as e:
        log.warning("card photo fail: %s", e)
        await bapi("sendMessage", text=card_text(t), link_preview_options=NOPREVIEW, **base)


def skip_ended_text(who: str, chat_title) -> str:
    return (f"➡️ sᴛʀᴇᴀᴍ sᴋɪᴩᴩᴇᴅ\n│ \n└👤 ʙʏ : {who}\n\n"
            f"<b>⚠️ ɴᴏ ᴍᴏʀᴇ ǫᴜᴇᴜᴇᴅ ᴛʀᴀᴄᴋs ɪɴ</b> {esc(chat_title or '')}, <b>ʟᴇᴀᴠɪɴɢ ᴠɪᴅᴇᴏᴄʜᴀᴛ.</b>")


# ───────────────────────── SONG DATABASE (sirf padhna, save dusra bot karta hai) ─────────────────────────
SONG_DB_URL = os.getenv("SONG_DB_URL", "").strip()
SONG_CHANNEL_ID = int(os.getenv("SONG_CHANNEL_ID", "0"))
_song_col = None


def _songs():
    global _song_col
    if _song_col is None:
        from pymongo import MongoClient
        cli = MongoClient(SONG_DB_URL, serverSelectionTimeoutMS=4000)
        _song_col = cli["songcache"]["songs"]
    return _song_col


async def _song_msg(message_id: int):
    """Song wala message assistant account se. -> (msg, kisne, errors)"""
    errors = []
    for name, cl in (("assistant", assistant),):
        if cl is None:
            errors.append(f"{name}: login nahi")
            continue
        try:
            try:
                msg = await cl.get_messages(SONG_CHANNEL_ID, message_id)
            except Exception:
                async for _ in cl.get_dialogs(limit=200):  # naye session ko chat pehchanwao
                    pass
                msg = await cl.get_messages(SONG_CHANNEL_ID, message_id)
            if msg and (msg.audio or msg.document):
                return msg, name, errors
            errors.append(f"{name}: message khali / audio nahi")
        except Exception as e:
            errors.append(f"{name}: {type(e).__name__}: {str(e)[:100]}")
    return None, None, errors


async def db_song(vid: str):
    """Database me gaana ho to channel se file laata hai, warna None (phir API chalegi)."""
    if not (SONG_DB_URL and SONG_CHANNEL_ID and _YT11.match(str(vid or ""))):
        return None
    try:
        path = _cache_get(vid)
        if path:
            return path  # source start_track me "server cache" likha jata hai

        async def fetch():
            doc = await run(lambda: _songs().find_one({"_id": vid}))
            if not doc:
                return None
            msg, _who, errors = await _song_msg(doc["message_id"])
            if not msg:
                log.warning("song database: file nahi mili (%s): %s", vid, "; ".join(errors))
                return None
            media = msg.audio or msg.document
            ext = os.path.splitext(media.file_name or "")[1] or ".mp3"
            os.makedirs(CACHE_DIR, exist_ok=True)
            tmp = os.path.join(CACHE_DIR, f"c_{vid}_tmp{ext}")
            got = await msg.download(file_name=os.path.abspath(tmp))
            if not got:
                return None
            final = os.path.join(CACHE_DIR, f"c_{vid}{ext}")
            os.replace(got, final)
            _cache_trim()
            log.warning("song database se play: %s", vid)
            return final

        return await asyncio.wait_for(fetch(), 12)
    except Exception as e:
        log.warning("song database se nahi mila (%s): %r", vid, e)
        return None


@bot.on_message(filters.command("dbcheck") & filters.user(OWNER_ID), group=-5)
async def dbcheck_cmd(_, m: Message):
    """Owner ke liye: song database wala raasta kahan atak raha hai."""
    out = [f"SONG_DB_URL: {'laga hai' if SONG_DB_URL else 'NAHI LAGA'}",
           f"SONG_CHANNEL_ID: {SONG_CHANNEL_ID or 'NAHI LAGA'}"]
    docs = []
    if SONG_DB_URL:
        try:
            total = await run(lambda: _songs().count_documents({}))
            docs = await run(lambda: list(_songs().find().sort("added_at", -1).limit(3)))
            out.append(f"Database me gaane: {total}")
        except Exception as e:
            out.append(f"Mongo FAIL: {type(e).__name__}: {str(e)[:150]}")
    if SONG_CHANNEL_ID:
        try:
            chat = await bot.get_chat(SONG_CHANNEL_ID)
            out.append(f"Song chat: {chat.title} ({chat.type.name})")
        except Exception as e:
            out.append(f"Song chat FAIL: {type(e).__name__}: {str(e)[:100]}")
    if SONG_CHANNEL_ID and docs:
        msg, who, errors = await _song_msg(docs[0]["message_id"])
        out.append(f"Channel se file: mil gayi ({who} se)" if msg else "Channel se file: NAHI mili")
        out.extend(errors)
    for d in docs:
        out.append(f"/play https://youtu.be/{d['_id']}")
    await m.reply_text("\n".join(out), parse_mode=ParseMode.DISABLED, disable_web_page_preview=True)
    m.stop_propagation()


async def resolve_stream(track: dict) -> str:
    """Stream link jaldi se jaldi: API 3 second me jawab de to wahi, warna yt-dlp ek saath chalu
    aur jo pehle kaamyab ho (pehle bahut der API ka intezaar hota tha)."""
    if track.get("path"):
        return track["path"]
    if track.get("src") == "direct":
        return track["url"]
    if track.get("src") == "url":
        return await run(_generic_stream, track["url"])
    kind = "live" if track["live"] else ("video" if track["video"] else "audio")
    vid = track["vid"]
    if kind == "audio":
        cached = _cache_get(vid)
        saved = await db_song(vid)
        if saved:
            track["_via"] = "sᴇʀᴠᴇʀ ᴄᴀᴄʜᴇ" if cached else "ᴅᴀᴛᴀʙᴀsᴇ"
            return saved
    pending = set()
    last_err = None
    if MUSIC_API_KEY:
        api = asyncio.ensure_future(run(_api_stream, kind, vid))
        try:
            url = await asyncio.wait_for(asyncio.shield(api), 3)
            track["_via"] = "ᴀᴘɪ"
            return url
        except Exception as e:
            last_err = e
            if not api.done():
                pending.add(api)  # slow hai, chalne do
            else:
                api.exception()
    yt = asyncio.ensure_future(run(_ytdlp_stream, vid, track["video"], track.get("title"), track.get("duration")))
    pending.add(yt)
    while pending:
        done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
        for f in done:
            err = f.exception()
            if err is None:
                for p in pending:
                    p.cancel()
                    p.add_done_callback(lambda fu: fu.cancelled() or fu.exception())
                track["_via"] = "ʏᴛ-ᴅʟᴘ" if f is yt else "ᴀᴘɪ"
                return f.result()
            last_err = err
            log.warning("stream source fail (%s): %s: %s", vid, type(err).__name__, err)
    raise last_err or RuntimeError("no stream found")


def _yt_video_info(vid: str):
    """YouTube link ka title + duration (YouTube web API se, yt-dlp se kaafi tez)."""
    d = _innertube("player", {"videoId": vid, "contentCheckOk": True, "racyCheckOk": True})
    v = d.get("videoDetails") or {}
    if not v.get("title") or v.get("isLive") or v.get("isLiveContent"):
        raise RuntimeError("no details")
    return v["title"], int(v.get("lengthSeconds") or 0) or None


async def start_track(target: int, track: dict, seek: int = 0):
    t_start = time.time()
    if (not track.get("stream") and not track.get("video") and not track.get("live")
            and track.get("src") not in ("file", "url", "direct")):
        cp = _cache_get(track.get("vid"))  # pehle save kiya hua audio: resolve/network nahi
        if cp:
            track["stream"] = cp
            track["seek_path"] = cp
            track["_via"] = "sᴇʀᴠᴇʀ ᴄᴀᴄʜᴇ"
    if not track.get("stream"):
        t_res = time.time()
        track["stream"] = await resolve_stream(track)
        track["_took"] = time.time() - t_res
    spd = speeds.get(target, 1.0)
    params = []
    if seek:
        params.append(f"-ss {int(seek)}")
    if spd != 1.0:
        params.append(f"-filter:a atempo={spd}")
        if track["video"]:
            params.append(f"-filter:v setpts={round(1 / spd, 3)}*PTS")
    fp = " ".join(params) or None
    src = track["stream"]
    sp = track.get("seek_path")
    if seek and sp and os.path.exists(sp):  # seek/speed: local file = turant (network ki zaroorat nahi)
        src = sp
    if track["video"]:
        ms = MediaStream(src, audio_parameters=AUDIO_Q,
                         video_parameters=VideoQuality.HD_720p, ffmpeg_parameters=fp)
    else:
        ms = MediaStream(src, audio_parameters=AUDIO_Q,
                         video_flags=MediaStream.Flags.IGNORE, ffmpeg_parameters=fp)
    await calls.play(target, ms)
    now = time.time()
    track.update(pos=seek, t0=now, paused=False, special=bool(fp), started=now)
    schedule_watch(target, track)
    if not seek and not track.get("_logged"):
        track["_logged"] = True
        took = track.get("_took")
        asyncio.create_task(send_log("sᴏɴɢ sᴏᴜʀᴄᴇ", [
            ("sᴏɴɢ", esc(str(track.get("title") or "?"))),
            ("ᴄʜᴀᴛ ɪᴅ", f"<code>{target}</code>"),
            ("sᴏᴜʀᴄᴇ", track.get("_via") or "ғɪʟᴇ / ʟɪɴᴋ"),
            ("sᴏᴜʀᴄᴇ ᴛɪᴍᴇ", f"{took:.2f} sᴇᴄ" if took is not None else "0 sᴇᴄ (ᴘᴇʜʟᴇ sᴇ ᴛᴀɪʏᴀʀ)"),
            ("ᴘʟᴀʏ sᴛᴀʀᴛ ᴛɪᴍᴇ", f"{time.time() - t_start:.2f} sᴇᴄ"),
        ]))
    if not track.get("duration") and not track.get("live"):
        track["_dur_task"] = asyncio.create_task(_set_duration(track))  # play ke baad, peeche se


CACHE_DIR = os.path.join(DATA_DIR, "dl")
CACHE_MAX_FILES = 40
CACHE_MAX_BYTES = 300 * 1024 * 1024


def _cache_get(vid):
    """Pehle save kiya hua audio (Alisa ke downloads/ jaisa) ho to uska path."""
    if not _YT11.match(str(vid or "")):
        return None
    for p in glob.glob(os.path.join(CACHE_DIR, f"c_{vid}.*")):
        try:
            if os.path.getsize(p) > 0:
                os.utime(p, None)
                return p
        except OSError:
            pass
    return None


def _cache_trim():
    files = []
    for p in glob.glob(os.path.join(CACHE_DIR, "c_*")):
        if "_tmp" in os.path.basename(p):
            continue
        try:
            files.append((os.path.getmtime(p), os.path.getsize(p), p))
        except OSError:
            pass
    files.sort()  # purani pehle
    total = sum(f[1] for f in files)
    while files and (len(files) > CACHE_MAX_FILES or total > CACHE_MAX_BYTES):
        _, sz, p = files.pop(0)
        try:
            os.remove(p)
        except OSError:
            pass
        total -= sz


def _cache_audio_sync(vid: str, url: str):
    p = _cache_get(vid)
    if p:
        return p
    tmp = _download(url, "audio", f"c_{vid}_tmp")  # tmp me download, phir rename (aadhi file na padhi jaye)
    final = os.path.join(CACHE_DIR, f"c_{vid}{os.path.splitext(tmp)[1]}")
    os.replace(tmp, final)
    _cache_trim()
    return final


async def cache_audio(vid, url):
    if not _YT11.match(str(vid or "")) or not url or not str(url).startswith("http"):
        return None
    try:
        return await run(_cache_audio_sync, vid, url)
    except Exception as e:
        log.info("audio cache skip: %s", e)
        return None


async def _cache_for_seek(target: int, track: dict):
    """Gaana chalne ke baad peeche se audio save, taaki seek / dobara play turant ho."""
    if track.get("seek_path") or not track.get("stream"):
        return
    p = await cache_audio(track.get("vid"), track["stream"])
    if p:
        track["seek_path"] = p


async def _set_duration(track: dict):
    d = await run(_probe_duration, track["stream"])
    if d:
        track["duration"] = d


async def _preresolve(t: dict):
    """Queue ke agle gaane ka stream pehle se nikaal lo (skip/end par turant chale)."""
    if t.get("stream") or t.get("path") or t.get("live"):
        return
    try:
        t_res = time.time()
        t["stream"] = await resolve_stream(t)
        t["_took"] = time.time() - t_res
    except Exception as e:
        log.warning("preresolve fail: %s", e)


async def stop_call(target: int):
    cancel_watch(target)
    first_card_sent.discard(target)  # VC/stream khatam: agla 1st song phir se 1st card
    for t_ in queues.get(target, []):
        cleanup_track(t_)
    queues.pop(target, None)
    loops.pop(target, None)
    speeds.pop(target, None)
    fail_streak.pop(target, None)
    autoplay_ready.pop(target, None)
    try:
        await calls.leave_call(target)
    except Exception:
        pass


def autoplay_off(target: int):
    """VC band / end / stop par is chat ka autoplay bhi band."""
    ids = {target, notify.get(target, target)}
    autoplay_ready.pop(target, None)
    last_played.pop(target, None)
    if ids & store.autoplay_chats:
        for i in ids:
            store.autoplay_chats.discard(i)
        store.save()


NO_VC_ERRS = ("GroupCall", "GroupcallForbidden", "ChatAdminRequired")  # VC chalu hi nahi hai
NO_VC_TXT = (
    "<b>Nᴏ ᴀᴄᴛɪᴠᴇ ᴠɪᴅᴇᴏᴄʜᴀᴛ ғᴏᴜɴᴅ.</b>\n\n"
    "Pʟᴇᴀsᴇ sᴛᴀʀᴛ ᴠɪᴅᴇᴏᴄʜᴀᴛ ɪɴ ʏᴏᴜʀ ɢʀᴏᴜᴘ/ᴄʜᴀɴɴᴇʟ ᴀɴᴅ ᴛʀʏ ᴀɢᴀɪɴ."
)
MAX_FAILS = 3


def _err_gate(chat: int, secs: float = 10.0) -> bool:
    """Ek chat me error message spam na ho."""
    now = time.time()
    if now - _err_last.get(chat, 0) < secs:
        return False
    _err_last[chat] = now
    return True


async def begin(target: int, track: dict):
    chat = notify.get(target, target)
    try:
        await start_track(target, track)
    except Exception as e:
        name = type(e).__name__
        log.error("play error: %s: %s", name, e, exc_info=e, extra={"where": "play", "chat_id": chat})
        # VC band / start hi nahi hai: queue saaf, sirf ek message, aage koi gaana try nahi
        if any(k in name for k in NO_VC_ERRS):
            await stop_call(target)
            if _err_gate(chat):
                await bot.send_message(chat, NO_VC_TXT)
            return
        # baaki errors: lagataar MAX_FAILS baar fail hua to loop samajh ke sab band
        fail_streak[target] += 1
        if fail_streak[target] >= MAX_FAILS:
            await stop_call(target)
            if _err_gate(chat):
                await bot.send_message(chat, ERR_TXT.format(esc(name)))
            return
        if _err_gate(chat, 3):
            await bot.send_message(chat, ERR_TXT.format(esc(name)))
        return await advance(target, failed=True)
    fail_streak.pop(target, None)
    dt = track.pop("_dur_task", None)
    if dt:
        try:
            await asyncio.wait_for(asyncio.shield(dt), 3)  # card me duration ke liye (play ho chuka)
        except Exception:
            pass
    await send_card(target, track)
    log.info("Playing '%s' in %s", track["title"], target)
    if (not track.get("video") and not track.get("live") and not track.get("path")
            and track.get("src") != "direct" and 0 < (track.get("duration") or 0) <= 1500):
        asyncio.create_task(_cache_for_seek(target, track))
    qu_ = queues.get(target, [])
    if len(qu_) > 1:
        asyncio.create_task(_preresolve(qu_[1]))
    if _YT11.match(str(track.get("vid") or "")):
        _ap_remember(target, track.get("vid"), track.get("title"))  # Alisa: har bajne wala gaana yaad
        _ap_note_user(target, track)  # user ka apna gaana = autoplay ka anchor
    last_played[target] = {"track": {k: track.get(k) for k in ("vid", "title", "src", "live")},
                           "ts": time.time()}
    if autoplay_on(target) and len(queues.get(target, [])) <= 1:
        asyncio.create_task(autoplay_prefetch(target, track))  # agla gaana pehle se tayyar


async def advance(target: int, from_end: bool = False, failed: bool = False):
    qu = queues.get(target)
    if not qu:
        return await stop_call(target)
    if from_end and loops.get(target, 0) > 0:
        loops[target] -= 1
        return await begin(target, qu[0])
    old = qu.pop(0)
    cleanup_track(old)
    if not qu:
        # gaana fail hua ho to autoplay nahi (warna infinite error loop)
        if not failed and autoplay_on(target) and not old.get("live") and old.get("src") != "direct":
            nxt = await autoplay_next(target, old)
            for _ in range(2):  # aakhri suraksha: haal ke gaane se milta ho to dobara chuno
                if nxt and _ap_is_repeat(target, nxt):
                    log.info("autoplay repeat pakda: %s -> dobara", nxt.get("title"))
                    nxt = await autoplay_pick(target, old)
                else:
                    break
            if nxt:
                qu.append(nxt)
                return await begin(target, nxt)
        return await stop_call(target)
    await begin(target, qu[0])


# ───────────────────────── PLAY COMMANDS ─────────────────────────
PLAY_CMDS = ["play", "vplay", "playforce", "vplayforce",
             "cplay", "cvplay", "cplayforce", "cvplayforce", "live"]


@bot.on_message(filters.command(PLAY_CMDS, prefixes=PLAY_PFX) & filters.group)
async def play_cmd(_, m: Message):
    if m.command[0].lower() == "live" and not (m.text or "").startswith(tuple(p for p in PLAY_PFX if p)):
        return  # bina prefix ke "live" word ignore
    if not assistant_ready():
        return await m.reply_text("⚠️ ᴀssɪsᴛᴀɴᴛ ɪsɴ'ᴛ ᴀᴅᴅᴇᴅ. ᴏᴡɴᴇʀ sʜᴏᴜʟᴅ ᴜsᴇ <code>/add_assistant</code>.")
    cmd = m.command[0].lower()
    live = cmd == "live"
    channel = cmd.startswith("c") and not live
    base = cmd[1:] if channel else cmd
    video = base.startswith("v")
    force = base.endswith("force")

    target = m.chat.id
    if channel:
        target = store.cplay.get(m.chat.id)
        if not target:
            return await m.reply_text("❌ ᴄʜᴀɴɴᴇʟ ɪsɴ'ᴛ ʟɪɴᴋᴇᴅ. ғɪʀsᴛ ᴜsᴇ <code>/channelplay [channel id/username]</code>.")
    if force and not await check_m(m):
        return await m.reply_text("❌ ғᴏʀᴄᴇ ᴘʟᴀʏ ɪs ᴏɴʟʏ ғᴏʀ ᴀᴅᴍɪɴs ᴀɴᴅ ᴀᴜᴛʜ ᴜsᴇʀs.")

    query = " ".join(m.command[1:])
    tgfile = None
    if not query and m.reply_to_message:
        tgfile = _tg_media(m.reply_to_message)  # audio/video file par reply
        if not tgfile:
            query = m.reply_to_message.text or m.reply_to_message.caption or ""
    if not query and not tgfile:
        return await m.reply_text("<b>ᴜsᴀɢᴇ :</b> /play [sᴏɴɢ ɴᴀᴍᴇ/ʏᴏᴜᴛᴜʙᴇ ᴜʀʟ/ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴀᴜᴅɪᴏ/ᴠɪᴅᴇᴏ ғɪʟᴇ]")

    meta_fut = None
    if not tgfile:  # search/resolve abhi se shuru, assistant check ke saath-saath
        meta_fut = asyncio.ensure_future(run(_resolve_query, query))
        meta_fut.add_done_callback(lambda f: f.cancelled() or f.exception())

    if not await assistant_in_chat(target):
        st = await m.reply_text(
            f"🕐 ᴘʟᴇᴀsᴇ ᴡᴀɪᴛ...\n\n👤 ɪɴᴠɪᴛɪɴɢ {esc(BOT_NAME)} ᴀssɪsᴛᴀɴᴛ ᴛᴏ ʏᴏᴜʀ ᴄʜᴀᴛ..."
        )
        if not await join_assistant(target):
            return await st.edit_text(
                "» ʙᴏᴛ ʀᴇǫᴜɪʀᴇs <b>ɪɴᴠɪᴛᴇ ᴜsᴇʀs ᴠɪᴀ ʟɪɴᴋ</b> ᴘᴇʀᴍɪssɪᴏɴ ᴛᴏ ɪɴᴠɪᴛᴇ ᴀssɪsᴛᴀɴᴛ ᴛᴏ ʏᴏᴜʀ ᴄʜᴀᴛ."
            )
        await st.edit_text("🎵 ᴘʀᴇᴘᴀʀɪɴɢ ʏᴏᴜʀ ᴛʀᴀᴄᴋ...")
    else:
        st = await m.reply_text("🎵 ᴘʀᴇᴘᴀʀɪɴɢ ʏᴏᴜʀ ᴛʀᴀᴄᴋ...")

    await safe_delete(m)  # command message delete
    try:
        if tgfile:
            await st.edit_text("📥 ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ʏᴏᴜʀ ғɪʟᴇ...")
            media, is_video, ext = tgfile
            metas = [await _tg_meta(m.reply_to_message, media, is_video, ext)]
            video = is_video
        else:
            metas = await meta_fut
    except Exception as e:
        if isinstance(e, RuntimeError):
            return await st.edit_text(f"» {esc(str(e))}")
        log.error("play query error: %s", e, exc_info=e, extra={"where": "play", "chat_id": m.chat.id})
        return await st.edit_text("⚠️ ғᴀɪʟᴇᴅ ᴛᴏ ᴘʀᴏᴄᴇss ǫᴜᴇʀʏ.")

    by = mention(m.from_user) if m.from_user else "ᴀᴅᴍɪɴ"
    by_id = m.from_user.id if m.from_user else 0
    tracks = [{**meta, "video": video, "live": live or bool(meta.get("live")), "tid": next(TID),
               "by": by, "by_id": by_id} for meta in metas]
    track = tracks[0]
    notify[target] = m.chat.id
    asyncio.create_task(play_log(m, query or "Telegram file",
                                 "Video" if video else ("Live" if live else "Audio"), track["title"]))
    async with locks[target]:
        cur = queues.get(target)
        if cur and (track_ended(cur[0], speeds.get(target, 1.0))
                    or await stream_stalled(target, cur[0])):
            log.info("purana khatam gaana hataya (chat %s)", target)
            await advance(target, failed=True)  # khatam ho chuka purana gaana hatao (autoplay nahi)
        elif cur:
            w = watchers.get(target)
            if w is None or w.done():
                schedule_watch(target, cur[0])  # watcher mar gaya ho to dobara
        qu = queues.setdefault(target, [])
        if force:
            for old in qu:
                cleanup_track(old)
            queues[target] = list(tracks)
            await safe_delete(st)
            await begin(target, tracks[0])
            if len(tracks) > 1:
                await bot.send_message(m.chat.id, f"🎵 ᴀᴅᴅᴇᴅ {mono(len(tracks) - 1)} ᴍᴏʀᴇ ᴛʀᴀᴄᴋs ᴛᴏ ǫᴜᴇᴜᴇ.")
            return
        pos = len(qu)
        qu.extend(tracks)
        if pos == 1:
            asyncio.create_task(_preresolve(tracks[0]))
        if pos == 0:
            await safe_delete(st)
            await begin(target, tracks[0])
            if len(tracks) > 1:
                await bot.send_message(m.chat.id, f"🎵 ᴀᴅᴅᴇᴅ {mono(len(tracks) - 1)} ᴍᴏʀᴇ ᴛʀᴀᴄᴋs ᴛᴏ ǫᴜᴇᴜᴇ.")
            return
    await safe_delete(st)
    if len(tracks) > 1:
        return await bot.send_message(
            m.chat.id, f"🎵 ᴀᴅᴅᴇᴅ {mono(len(tracks))} ᴛʀᴀᴄᴋs ᴛᴏ ǫᴜᴇᴜᴇ ᴀᴛ #{mono(pos)}.")
    dur_q = "ʟɪᴠᴇ" if track.get("live") else f"{fmt_duration(track['duration'])} ᴍɪɴᴜᴛᴇs"
    def _qhtml(spacer: str) -> str:
        return (
            f"<blockquote><p>⚡ <b><u>Aᴅᴅᴇᴅ Tᴏ Qᴜᴇᴜᴇ Aᴛ #{mono(pos)}</u></b></p>"
            f"<p>ㅤ▣ <b>ᴛɪᴛʟᴇ:</b> {_title_link(track, 23)}</p></blockquote>"
            + spacer +
            f"<blockquote>▣ <b>ᴅᴜʀᴧᴛιση</b>: <i>{dur_q}</i><br>"
            f"▣ <b>ʀєǫᴜєsᴛєᴅ</b>: {track['by']}</blockquote>"
            + rrow(rbtn("▷ ᴘʟᴀʏ ɴᴏᴡ", f"qnow:{target}:{track['tid']}", P),
                   rbtn("II ᴘᴀᴜsᴇ", f"ply:pause:{target}", P),
                   rbtn("▢ sᴛᴏᴘ", f"ply:stop:{target}", P))
            + rrow(rbtn("◉ ᴄʟᴏsᴇ ◉", "cls:x", D))
        )
    btns_q = (
        rrow(rbtn("▷ ᴘʟᴀʏ ɴᴏᴡ", f"qnow:{target}:{track['tid']}", P),
             rbtn("II ᴘᴀᴜsᴇ", f"ply:pause:{target}", P),
             rbtn("▢ sᴛᴏᴘ", f"ply:stop:{target}", P))
        + rrow(rbtn("◉ ᴄʟᴏsᴇ ◉", "cls:x", D))
    )
    def _one_box(blank: str) -> str:
        # sirf documented tareeka: blockquote ke andar inline text + <br>. Khali line = <br>(blank)<br>
        return (
            f"<blockquote>⚡ <b><u>Aᴅᴅᴇᴅ Tᴏ Qᴜᴇᴜᴇ Aᴛ #{mono(pos)}</u></b><br>"
            f"ㅤ▣ <b>ᴛɪᴛʟᴇ:</b> {_title_link(track, 23)}<br>{blank}<br>"
            f"▣ <b>ᴅᴜʀᴧᴛιση</b>: <i>{dur_q}</i><br>"
            f"▣ <b>ʀєǫᴜєsᴛєᴅ</b>: {track['by']}</blockquote>"
        ) + btns_q
    errs = []
    # buttons HAMESHA message ke andar. 1) khali line braille-blank se 2) ㅤ se 3) purana 2-box
    for i, html_q in enumerate((_one_box("⠀"), _one_box("ㅤ"), _qhtml("<p>ㅤ</p>"), _qhtml(""))):
        try:
            res = await send_rich(m.chat.id, html_q)
            if i:  # pehla tareeka reject hua tha: asli error owner ko (taaki theek ho sake)
                asyncio.create_task(_rich_fail_report(errs, f"queue message variant {i + 1} se gaya"))
            return res
        except Exception as e:
            errs.append(str(e))
            log.warning("rich queue msg fail: %s", e)
    asyncio.create_task(_rich_fail_report(errs))
    text = (
        qt(f"⚡ <b><u>Aᴅᴅᴇᴅ Tᴏ Qᴜᴇᴜᴇ Aᴛ #{mono(pos)}</u></b>\nㅤ▣ <b>ᴛɪᴛʟᴇ:</b> {title_html(track, 23)}") + "\n"
        + qt(f"▣ <b>ᴅᴜʀᴧᴛιση</b>: <i>{dur_q}</i>\n▣ <b>ʀєǫᴜєsᴛєᴅ</b>: {track['by']}")
    )
    rows = [
        [
            {"text": "▷ ᴘʟᴀʏ ɴᴏᴡ", "callback_data": f"qnow:{target}:{track['tid']}", "style": "primary"},
            {"text": "II ᴘᴀᴜsᴇ", "callback_data": f"ply:pause:{target}", "style": "primary"},
            {"text": "▢ sᴛᴏᴘ", "callback_data": f"ply:stop:{target}", "style": "primary"},
        ],
        [{"text": "◉ ᴄʟᴏsᴇ ◉", "callback_data": "cls:x", "style": "danger"}],
    ]
    await send_colored(m.chat.id, text, rows)


@bot.on_callback_query(filters.regex(r"^qnow:"))
async def qnow_cb(_, cq):
    _, tgt, tid = cq.data.split(":")
    target, tid = int(tgt), int(tid)
    if not await is_auth(cq.message.chat.id, cq.from_user.id):
        return await cq.answer("❌ ꜱɪʀғ ᴀᴅᴍɪɴs / ᴀᴜᴛʜ ᴜsᴇʀs.", show_alert=True)
    async with locks[target]:
        qu = queues.get(target) or []
        track = next((x for x in qu if x.get("tid") == tid), None)
        if not track:
            return await cq.answer("❌ ᴛʜɪs sᴏɴɢ ɪs ɴᴏ ʟᴏɴɢᴇʀ ɪɴ ᴛʜᴇ ǫᴜᴇᴜᴇ.", show_alert=True)
        if qu[0] is track:
            return await cq.answer("▶️ ᴀʟʀᴇᴀᴅʏ ᴘʟᴀʏɪɴɢ.", show_alert=True)
        qu.remove(track)
        cleanup_track(qu[0])
        qu[0] = track  # abhi wala gaana replace, baaki queue same
        await cq.answer("▶️ ᴘʟᴀʏɪɴɢ ɴᴏᴡ")
        try:
            await cq.message.edit_text(
                f"▷ <b>ᴘʟᴀʏɪɴɢ ɴᴏᴡ:</b> {esc(short_title(track['title']))}", disable_web_page_preview=True
            )
        except Exception:
            pass
        await begin(target, track)


@bot.on_callback_query(filters.regex(r"^cls:"))
async def close_cb(_, cq):
    await safe_delete(cq.message)
    await cq.answer()


# ───────────────────────── CONTROL COMMANDS ─────────────────────────
CTRL = {"pause", "resume", "skip", "end", "stop", "queue", "player",
        "shuffle", "loop", "seek", "seekback", "speed", "playback", "next"}
CTRL_CMDS = list(CTRL) + ["c" + c for c in CTRL]
SPEEDS = [0.5, 0.75, 1.0, 1.5, 2.0]


ADMIN_DEL = set(CTRL)


@bot.on_message(filters.command(CTRL_CMDS, prefixes=["/", "!"]) & filters.group)
async def ctrl_cmd(_, m: Message):
    base = m.command[0].lower()
    if base in ADMIN_DEL or (base[:1] == "c" and base[1:] in ADMIN_DEL):
        await safe_delete(m)  # admin command message delete
    try:
        await _ctrl_impl(m)
    except Exception as e:
        await report_error(m.chat.id, e, "ctrl")


async def _ctrl_impl(m: Message):
    if not assistant_ready():
        return await rsay(m, "⚠️ ᴀssɪsᴛᴀɴᴛ ɪsɴ'ᴛ ᴀᴅᴅᴇᴅ.")
    cmd = m.command[0].lower()
    target = m.chat.id
    if cmd not in CTRL and cmd[1:] in CTRL:
        cmd = cmd[1:]
        target = store.cplay.get(m.chat.id)
        if not target:
            return await rsay(m, "❌ ᴄʜᴀɴɴᴇʟ ɪsɴ'ᴛ ʟɪɴᴋᴇᴅ. ᴜsᴇ <code>/channelplay</code>.")
    if cmd == "next":  # /next = /skip
        cmd = "skip"
    qu = queues.get(target)

    if cmd not in ("queue", "player") and not await check_m(m):
        return await rsay(m, "» ʏᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ ᴘᴇʀᴍɪssɪᴏɴs ᴛᴏ ᴍᴀɴᴀɢᴇ ᴠɪᴅᴇᴏ ᴄʜᴀᴛs.")
    if not qu:
        return await rsay(m, "» ʙᴏᴛ ɪsɴ'ᴛ sᴛʀᴇᴀᴍɪɴɢ ᴏɴ ᴠɪᴅᴇᴏᴄʜᴀᴛ.")
    t = qu[0]
    spd = speeds.get(target, 1.0)
    who = mention(m.from_user) if m.from_user else "ᴀᴅᴍɪɴ"

    if cmd == "queue":
        text = f"🎶 <b>ɴᴏᴡ:</b> {esc(t['title'])}\n"
        if len(qu) > 1:
            text += "\n📜 <b>ᴜᴘ ɴᴇxᴛ:</b>\n"
            for i, x in enumerate(qu[1:16], 1):
                text += f"{mono(i)}. {esc(x['title'])} ({fmt_duration(x['duration'])})\n"
        return await rsay(m, qt(text), reply_markup=close_kb())
    if cmd == "player":
        return await send_card(target, t, first=False)
    if cmd == "pause":
        if t.get("paused"):
            return await rsay(m, "» ᴅɪᴅ ʏᴏᴜ ʀᴇᴍᴇᴍʙᴇʀ ᴛʜᴀᴛ ʏᴏᴜ'ᴠᴇ ʀᴇsᴜᴍᴇᴅ ᴛʜᴇ sᴛʀᴇᴀᴍ ?", reply_markup=close_kb())
        await calls.pause(target)
        t.update(pos=played(t, spd), t0=None, paused=True)
        return await rsay(m, f"<i><blockquote>🎵 sᴛʀᴇᴀᴍ ᴘᴀᴜsᴇᴅ\n│ \n└👤 ʙʏ : {who}</blockquote></i>",
                          reply_markup=close_kb())
    if cmd == "resume":
        if not t.get("paused"):
            return await rsay(m, "» ᴅɪᴅ ʏᴏᴜ ʀᴇᴍᴇᴍʙᴇʀ ᴛʜᴀᴛ ʏᴏᴜ'ᴠᴇ ᴘᴀᴜsᴇᴅ ᴛʜᴇ sᴛʀᴇᴀᴍ ?", reply_markup=close_kb())
        await calls.resume(target)
        t.update(t0=time.time(), paused=False)
        return await rsay(m, f"▶️ sᴛʀᴇᴀᴍ ʀᴇsᴜᴍᴇᴅ\n│ \n└👤 ʙʏ : {who}", reply_markup=close_kb())
    if cmd == "skip":
        if len(m.command) > 1:  # /skip 3 (Alisa jaisa)
            if loops.get(target, 0):
                return await rsay(m, "» ᴘʟᴇᴀsᴇ ᴅɪsᴀʙʟᴇ ʟᴏᴏᴘ ᴘʟᴀʏ ᴠɪᴀ <code>/loop disable</code> ᴀɴᴅ ᴛʜᴇɴ ᴛʀʏ ᴛᴏ sᴋɪᴘ ᴀɢᴀɪɴ.",
                                  reply_markup=close_kb())
            arg = m.command[1].strip()
            if not arg.isnumeric():
                return await rsay(m, "ᴘʟᴇᴀsᴇ ᴜsᴇ sᴘᴇᴄɪғɪᴄ ɴᴜᴍʙᴇʀs ғᴏʀ sᴋɪᴘ, ʟɪᴋᴇ 1, 2, 4...", reply_markup=close_kb())
            n = int(arg)
            if len(qu) > 2:
                if 1 <= n <= len(qu) - 1:
                    for old in qu[:n]:
                        cleanup_track(old)
                    del qu[:n]
                    return await begin(target, qu[0])  # naya card, koi "skipped" text nahi
                return await rsay(m, "» ɴᴏᴛ ᴇɴᴏᴜɢʜ ᴛʀᴀᴄᴋs ɪɴ ǫᴜᴇᴜᴇ ғᴏʀ sᴘᴇᴄɪғɪᴄ sᴋɪᴘ.\n\n"
                                     f"ᴘʟᴇᴀsᴇ sᴋɪᴘ ʙᴇᴛᴡᴇᴇɴ 1 ᴀɴᴅ {len(qu) - 1}", reply_markup=close_kb())
            return await rsay(m, "ᴀᴛʟᴇᴀsᴛ 2 ᴛʀᴀᴄᴋs ɴᴇᴇᴅᴇᴅ ɪɴ ǫᴜᴇᴜᴇ ғᴏʀ sᴘᴇᴄɪғɪᴄ sᴋɪᴘ.\n\nᴄʜᴇᴄᴋ ᴛʜᴇ ǫᴜᴇᴜᴇ ʙʏ : /queue",
                              reply_markup=close_kb())
        # plain /skip: agla gaana ho to seedha uska card; khatam ho to autoplay, warna "no more queued tracks"
        last = len(qu) == 1
        if last and not autoplay_on(target):
            await rsay(m, skip_ended_text(who, m.chat.title), reply_markup=close_kb())
            return await stop_call(target)
        await advance(target)
        if last and not queues.get(target):  # autoplay ko kuch nahi mila
            await rsay(m, skip_ended_text(who, m.chat.title), reply_markup=close_kb())
        return
    if cmd in ("end", "stop"):
        autoplay_off(target)
        await stop_call(target)
        return await rsay(m, f"➻ sᴛʀᴇᴀᴍ ᴇɴᴅᴇᴅ/sᴛᴏᴩᴩᴇᴅ 🎄\n│ \n└ʙʏ : {who} 🥀", reply_markup=close_kb())
    if cmd == "shuffle":
        if len(qu) < 3:
            return await rsay(m, "» ғᴀɪʟᴇᴅ ᴛᴏ sʜᴜғғʟᴇ.\n\n<b>ᴄʜᴇᴄᴋ ǫᴜᴇᴜᴇ ʙʏ :</b> /queue", reply_markup=close_kb())
        rest = qu[1:]
        random.shuffle(rest)
        queues[target] = [qu[0]] + rest
        return await rsay(m, f"🔄 ǫᴜᴇᴜᴇ sʜᴜғғʟᴇᴅ ʙʏ {who}.\n\n<b>📝 ᴄʜᴇᴄᴋ sʜᴜғғʟᴇᴅ ǫᴜᴇᴜᴇ ʙʏ :</b> /queue",
                          reply_markup=close_kb())
    if cmd == "loop":
        arg = m.command[1].lower() if len(m.command) > 1 else ""
        if arg == "enable":
            n = 10
        elif arg == "disable":
            n = 0
        elif arg.isdigit() and 0 <= int(arg) <= 10:
            n = int(arg)
        else:
            return await rsay(m, "<b>ᴇxᴀᴍᴘʟᴇ :</b>\n\n/loop <code>enable</code>/<code>disable</code>\n"
                                 "/loop <code>10</code>/<code>9</code>/<code>8</code>/<code>7</code>",
                              reply_markup=close_kb())
        loops[target] = n
        return await rsay(
            m, f"🔄 ʟᴏᴏᴘ ᴇɴᴀʙʟᴇᴅ ғᴏʀ <code>{n}</code> ᴛɪᴍᴇs ʙʏ : {who}." if n
            else f"✖️ ʟᴏᴏᴘ ᴘʟᴀʏ ʜᴀs ʙᴇᴇɴ ᴅɪsᴀʙʟᴇᴅ ʙʏ : {who}.", reply_markup=close_kb())
    if cmd in ("seek", "seekback"):
        if len(m.command) < 2:
            return await rsay(m, "<b>ᴇxᴀᴍᴘʟᴇ :</b>\n\n/seek ᴏʀ /seekback [ᴅᴜʀᴀᴛɪᴏɴ ɪɴ sᴇᴄᴏɴᴅs]", reply_markup=close_kb())
        if not m.command[1].isdigit():
            return await rsay(m, "» ᴘʟᴇᴀsᴇ ᴜsᴇ ɴᴜᴍᴇʀɪᴄ ᴅɪɢɪᴛs ғᴏʀ sᴇᴇᴋɪɴɢ ɪɴ sᴇᴄᴏɴᴅs.", reply_markup=close_kb())
        if t["live"] or not t["duration"]:
            return await rsay(m, "» ʟɪᴠᴇ sᴛʀᴇᴀᴍs ᴄᴀɴ'ᴛ ʙᴇ sᴇᴇᴋᴇᴅ.", reply_markup=close_kb())
        n = int(m.command[1])
        cur = int(played(t, spd))
        dur = int(t["duration"])
        if cmd == "seekback":
            too_far = (cur - n) <= 10
            new = cur - n + 1
        else:
            too_far = (dur - (cur + n)) <= 10
            new = cur + n + 1
        if too_far:
            return await bot.send_message(
                m.chat.id,
                "<blockquote>» ᴛʀʏ sᴇᴇᴋɪɴɢ ᴡɪᴛʜ ᴀ ʟᴏᴡᴇʀ ᴅᴜʀᴀᴛɪᴏɴ.\n\n"
                f"ᴘʟᴀʏᴇᴅ {fmt_mmss(cur)} ᴏᴜᴛ ᴏғ {fmt_duration(dur)} ᴍɪɴᴜᴛᴇs.</blockquote>",
                reply_markup=close_kb())
        seek_msg = asyncio.ensure_future(bot.send_message(
            m.chat.id, "<blockquote><b>sᴇᴇᴋɪɴɢ...</b>\n\n\nᴘʟᴇᴀsᴇ ʜᴏʟᴅ ᴏɴ...</blockquote>"))
        try:
            await start_track(target, t, seek=int(new))  # message bhejne ke saath-saath
        except Exception as e:
            st = await seek_msg
            return await st.edit_text(ERR_TXT.format(esc(type(e).__name__)), reply_markup=close_kb())
        st = await seek_msg
        return await st.edit_text(
            "<blockquote>» sᴛʀᴇᴀᴍ sᴜᴄᴄᴇssғᴜʟʟʏ sᴇᴇᴋᴇᴅ.</blockquote>\n\n"
            f"<b>ᴅᴜʀᴀᴛɪᴏɴ :</b> {fmt_mmss(new)} ᴍɪɴᴜᴛᴇs\n<b>ʙʏ :</b> {who}",
            reply_markup=close_kb())
    if cmd in ("speed", "playback"):
        if t["live"]:
            return await rsay(m, "❌ ᴄᴀɴ'ᴛ ᴄʜᴀɴɢᴇ ᴛʜᴇ sᴘᴇᴇᴅ ᴏғ ᴀ ʟɪᴠᴇ sᴛʀᴇᴀᴍ.")
        row = [IKB(("✅ " if v == spd else "") + f"{v}x", callback_data=f"spd:{target}:{v}")
               for v in SPEEDS]
        return await rsay(m, 
            f"<b><u>{esc(BOT_NAME)} sᴘᴇᴇᴅ ᴄᴏɴᴛʀᴏʟ ᴘᴀɴᴇʟ</u></b>\n\nᴄʟɪᴄᴋ ᴏɴ ᴛʜᴇ ʙᴜᴛᴛᴏɴs ʙᴇʟᴏᴡ ᴛᴏ ᴄʜᴀɴɢᴇ ᴛʜᴇ sᴘᴇᴇᴅ ᴏғ ᴄᴜʀʀᴇɴᴛʟʏ ᴘʟᴀʏɪɴɢ sᴛʀᴇᴀᴍ ᴏɴ ᴠɪᴅᴇᴏᴄʜᴀᴛ.\n\n<b>ᴄᴜʀʀᴇɴᴛ :</b> {spd}x", reply_markup=IKM([row, [IKB("✧ ᴄʟᴏsᴇ ✧", callback_data="cls:x")]])
        )


@bot.on_message(filters.command("dbg") & filters.group)
async def dbg_cmd(_, m: Message):
    if not await check_m(m):
        return
    qu = queues.get(m.chat.id)
    if not qu:
        return await m.reply_text("queue: empty")
    t, spd = qu[0], speeds.get(m.chat.id, 1.0)
    w = watchers.get(m.chat.id)
    await m.reply_text(
        "<code>"
        f"queue   : {len(qu)}\n"
        f"current : {esc(t['title'][:40])}\n"
        f"duration: {t.get('duration')}\n"
        f"played  : {int(played(t, spd))}\n"
        f"ended   : {track_ended(t, spd)}\n"
        f"paused  : {t.get('paused')}\n"
        f"watcher : {'alive' if w and not w.done() else 'NONE'}\n"
        f"realtime: {await real_time(m.chat.id)}\n"
        f"loop    : {loops.get(m.chat.id, 0)}"
        "</code>"
    )


@bot.on_callback_query(filters.regex(r"^spd:"))
async def speed_cb(_, cq):
    _, tgt, val = cq.data.split(":")
    target, val = int(tgt), float(val)
    if not await is_auth(cq.message.chat.id, cq.from_user.id):
        return await cq.answer("❌ ᴀᴅᴍɪɴs ᴏɴʟʏ.", show_alert=True)
    qu = queues.get(target)
    if not qu:
        return await cq.answer("» ʙᴏᴛ ɪsɴ'ᴛ sᴛʀᴇᴀᴍɪɴɢ ᴏɴ ᴠɪᴅᴇᴏᴄʜᴀᴛ.", show_alert=True)
    t = qu[0]
    cur = played(t, speeds.get(target, 1.0))
    speeds[target] = val
    try:
        await start_track(target, t, seek=int(cur))
    except Exception as e:
        speeds[target] = 1.0
        return await cq.answer(f"Error: {str(e)[:150]}", show_alert=True)
    await cq.answer(f"✅ Speed {val}x")
    await cq.message.edit_text(f"» ᴄʜᴀɴɢᴇᴅ ᴛʜᴇ sᴘᴇᴇᴅ ᴏғ ᴛʜᴇ ᴏɴɢᴏɪɴɢ sᴛʀᴇᴀᴍ ᴛᴏ {val}x\n\n<b>ʀᴇǫᴜᴇsᴛᴇᴅ ʙʏ :</b> {mention(cq.from_user)}")


@bot.on_callback_query(filters.regex(r"^ply:"))
async def player_cb(_, cq):
    _, act, tgt = cq.data.split(":")
    target = int(tgt)
    if not await is_auth(cq.message.chat.id, cq.from_user.id):
        return await cq.answer("❌ ꜱɪʀғ ᴀᴅᴍɪɴs / ᴀᴜᴛʜ ᴜsᴇʀs.", show_alert=True)
    if act == "close":
        await cq.message.delete()
        return
    if act == "autoplay":  # button sirf panel kholta hai
        text, kb = autoplay_panel(cq.message.chat.id)  # seedha on/off nahi, pehle panel
        await send_panel(cq.message.chat.id, text, kb)
        return await cq.answer()
    qu = queues.get(target)
    if not qu:
        return await cq.answer("» ʙᴏᴛ ɪsɴ'ᴛ sᴛʀᴇᴀᴍɪɴɢ ᴏɴ ᴠɪᴅᴇᴏᴄʜᴀᴛ.", show_alert=True)
    t = qu[0]
    try:
        if act == "pause":
            await calls.pause(target)
            t.update(pos=played(t, speeds.get(target, 1.0)), t0=None, paused=True)
        elif act == "resume":
            await calls.resume(target)
            t.update(t0=time.time(), paused=False)
        elif act == "replay":
            t.pop("stream", None)
            await start_track(target, t)
        elif act == "skip":
            last = len(qu) == 1
            if last and not autoplay_on(target):
                await bot.send_message(cq.message.chat.id,
                                       skip_ended_text(mention(cq.from_user), cq.message.chat.title),
                                       reply_markup=close_kb())
                await stop_call(target)
            else:
                await advance(target)  # agla gaana: naya card; autoplay: apna card
                if last and not queues.get(target):
                    await bot.send_message(cq.message.chat.id,
                                           skip_ended_text(mention(cq.from_user), cq.message.chat.title),
                                           reply_markup=close_kb())
        elif act == "stop":
            autoplay_off(target)
            await stop_call(target)
            await bot.send_message(cq.message.chat.id,
                                   f"➻ sᴛʀᴇᴀᴍ ᴇɴᴅᴇᴅ/sᴛᴏᴩᴩᴇᴅ 🎄\n│ \n└ʙʏ : {mention(cq.from_user)} 🥀",
                                   reply_markup=close_kb())
    except Exception as e:
        return await cq.answer(f"Error: {str(e)[:150]}", show_alert=True)
    await cq.answer("✅")


# ───────────────────────── CHANNEL PLAY ─────────────────────────
@bot.on_message(filters.command("channelplay") & filters.group)
async def channelplay_cmd(_, m: Message):
    if not await is_chat_admin(m.chat.id, m.from_user.id if m.from_user else 0):
        return await m.reply_text("❌ ꜱɪʀғ ᴀᴅᴍɪɴs.")
    if len(m.command) < 2:
        return await m.reply_text("❌ Usage: <code>/channelplay [channel id/username]</code> ᴏʀ <code>disable</code>")
    arg = m.command[1].lstrip("@")
    if arg.lower() == "disable":
        store.cplay.pop(m.chat.id, None)
        store.save()
        return await m.reply_text("✅ ᴄʜᴀɴɴᴇʟ ᴘʟᴀʏ ᴅɪsᴀʙʟᴇᴅ.")
    try:
        ch = await bot.get_chat(int(arg) if arg.lstrip("-").isdigit() else arg)
    except Exception:
        return await m.reply_text("❌ ᴄʜᴀɴɴᴇʟ ɴᴏᴛ ғᴏᴜɴᴅ. ᴍᴀᴋᴇ ᴛʜᴇ ʙᴏᴛ ᴀɴ ᴀᴅᴍɪɴ ɪɴ ᴛʜᴇ ᴄʜᴀɴɴᴇʟ.")
    if ch.type != ChatType.CHANNEL:
        return await m.reply_text("❌ ᴛʜɪs ɪsɴ'ᴛ ᴀ ᴄʜᴀɴɴᴇʟ.")
    store.cplay[m.chat.id] = ch.id
    store.save()
    await m.reply_text(f"✅ ᴄʜᴀɴɴᴇʟ ᴘʟᴀʏ ᴄᴏɴɴᴇᴄᴛᴇᴅ: <b>{esc(ch.title)}</b>")


# ───────────────────────── AUTH USERS ─────────────────────────
@bot.on_message(filters.command(["auth", "unauth", "authusers"]) & filters.group)
async def auth_cmd(_, m: Message):
    cmd = m.command[0].lower()
    uid = m.from_user.id if m.from_user else 0
    if cmd == "authusers":
        ids = store.auth.get(m.chat.id, set())
        if not ids:
            return await m.reply_text("📭 ᴛʜᴇʀᴇ ᴀʀᴇ ɴᴏ ᴀᴜᴛʜ ᴜsᴇʀs.")
        return await m.reply_text(qt("<b>ᴀᴜᴛʜ ᴜsᴇʀs:</b>\n" + "\n".join(
            f'• <a href="tg://user?id={i}">{i}</a>' for i in ids)))
    if not await is_chat_admin(m.chat.id, uid):
        return await m.reply_text("❌ ꜱɪʀғ ᴀᴅᴍɪɴs.")
    user = await get_target_user(m)
    if not user:
        return await m.reply_text(f"❌ Usage: <code>/{cmd} [username/user_id]</code> ᴏʀ ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴜsᴇʀ.")
    s = store.auth.setdefault(m.chat.id, set())
    if cmd == "auth":
        s.add(user.id)
        txt = f"✅ {mention(user)} ᴡᴀs ᴀᴅᴅᴇᴅ ᴛᴏ ᴛʜᴇ ᴀᴜᴛʜ ʟɪsᴛ."
    else:
        s.discard(user.id)
        txt = f"✅ {mention(user)} ᴡᴀs ʀᴇᴍᴏᴠᴇᴅ ғʀᴏᴍ ᴛʜᴇ ᴀᴜᴛʜ ʟɪsᴛ."
    store.save()
    await m.reply_text(txt)


# ───────────────────────── SUDO: BLACKLIST / BLOCK / GBAN ─────────────────────────
# SUDO_F upar define hai (dynamic sudo list)


@bot.on_message(filters.command(["blacklistchat", "blchat", "whitelistchat"]) & SUDO_F)
async def blchat_cmd(_, m: Message):
    if len(m.command) < 2 or not m.command[1].lstrip("-").isdigit():
        return await m.reply_text("❌ Usage: <code>/blacklistchat [chat id]</code>")
    cid = int(m.command[1])
    if m.command[0].lower() in ("blacklistchat", "blchat"):
        store.bl_chats.add(cid)
        txt = f"🚫 <code>{cid}</code> ʙʟᴀᴄᴋʟɪsᴛᴇᴅ."
    else:
        store.bl_chats.discard(cid)
        txt = f"✅ <code>{cid}</code> ᴡʜɪᴛᴇʟɪsᴛᴇᴅ."
    store.save()
    await m.reply_text(txt)


@bot.on_message(filters.command("blacklistedchat") & SUDO_F)
async def blchats_cmd(_, m: Message):
    if not store.bl_chats:
        return await m.reply_text("📭 ᴛʜᴇʀᴇ ᴀʀᴇ ɴᴏ ʙʟᴀᴄᴋʟɪsᴛᴇᴅ ᴄʜᴀᴛs.")
    await m.reply_text(qt("\n".join(f"• <code>{c}</code>" for c in store.bl_chats)))


@bot.on_message(filters.command(["block", "unblock"]) & SUDO_F)
async def block_cmd(_, m: Message):
    user = await get_target_user(m)
    if not user:
        return await m.reply_text("❌ Usage: <code>/block [username/id]</code> ᴏʀ ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴜsᴇʀ.")
    if m.command[0].lower() == "block":
        if user.id in SUDO:
            return await m.reply_text("❌ ᴄᴀɴ'ᴛ ʙʟᴏᴄᴋ ᴀ sᴜᴅᴏ ᴜsᴇʀ.")
        store.bl_users.add(user.id)
        txt = f"🚫 {mention(user)} ʙʟᴏᴄᴋᴇᴅ."
    else:
        store.bl_users.discard(user.id)
        txt = f"✅ {mention(user)} ᴜɴʙʟᴏᴄᴋᴇᴅ."
    store.save()
    await m.reply_text(txt)


@bot.on_message(filters.command(["blockedusers", "blocked", "blusers"]) & SUDO_F)
async def blocked_cmd(_, m: Message):
    if not store.bl_users:
        return await m.reply_text("📭 ᴛʜᴇʀᴇ ᴀʀᴇ ɴᴏ ʙʟᴏᴄᴋᴇᴅ ᴜsᴇʀs.")
    await m.reply_text(qt("\n".join(
        f'• <a href="tg://user?id={u}">{u}</a>' for u in store.bl_users)))


@bot.on_message(filters.command(["gban", "ungban"]) & SUDO_F)
async def gban_cmd(_, m: Message):
    user = await get_target_user(m)
    if not user:
        return await m.reply_text("❌ Usage: <code>/gban [username/id]</code> ᴏʀ ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴜsᴇʀ.")
    ban = m.command[0].lower() == "gban"
    if ban and user.id in SUDO:
        return await m.reply_text("❌ ᴄᴀɴ'ᴛ ɢʙᴀɴ ᴀ sᴜᴅᴏ ᴜsᴇʀ.")
    st = await m.reply_text("⏳ ᴘʀᴏᴄᴇssɪɴɢ...")
    (store.gbanned.add if ban else store.gbanned.discard)(user.id)
    store.save()
    done = 0
    for cid in list(store.chats):
        try:
            if ban:
                await bot.ban_chat_member(cid, user.id)
            else:
                await bot.unban_chat_member(cid, user.id)
            done += 1
        except FloodWait as e:
            await asyncio.sleep(e.value)
        except Exception:
            pass
        await asyncio.sleep(0.2)
    word = "ɢʙᴀɴɴᴇᴅ" if ban else "ᴜɴɢʙᴀɴɴᴇᴅ"
    await st.edit_text(f"✅ {mention(user)} {word} ɪɴ {mono(done)} ᴄʜᴀᴛs.")


@bot.on_message(filters.command(["gbannedusers", "gbanlist"]) & SUDO_F)
async def gbanned_cmd(_, m: Message):
    if not store.gbanned:
        return await m.reply_text("📭 ᴛʜᴇʀᴇ ᴀʀᴇ ɴᴏ ɢʙᴀɴɴᴇᴅ ᴜsᴇʀs.")
    await m.reply_text(qt("\n".join(
        f'• <a href="tg://user?id={u}">{u}</a>' for u in store.gbanned)))


# ───────────────────────── SUDO: LOGS / LOGGER / MAINTENANCE ─────────────────────────
@bot.on_message(filters.command(["logs", "getlog", "getlogs"]) & SUDO_F)
async def logs_cmd(_, m: Message):
    if os.path.exists(LOG_FILE):
        await m.reply_document(LOG_FILE, caption="📄 ʙᴏᴛ ʟᴏɢs")
    else:
        await m.reply_text("❌ ʟᴏɢ ғɪʟᴇ ɴᴏᴛ ғᴏᴜɴᴅ.")


@bot.on_message(filters.command(["logger", "maintenance"]) & SUDO_F)
async def toggle_cmd(_, m: Message):
    name = m.command[0].lower()
    arg = m.command[1].lower() if len(m.command) > 1 else ""
    if arg not in ("enable", "disable"):
        return await m.reply_text(f"❌ Usage: <code>/{name} enable|disable</code>")
    setattr(store, "logger" if name == "logger" else "maintenance", arg == "enable")
    store.save()
    asyncio.create_task(send_log("sᴇᴛᴛɪɴɢ ᴄʜᴀɴɢᴇᴅ", [("sᴇᴛᴛɪɴɢ", name), ("sᴛᴀᴛᴇ", arg + "d"), ("ʙʏ", mention(m.from_user))]))
    await m.reply_text(f"✅ {name} {arg}d.")


# ───────────────────────── SUDO: BROADCAST ─────────────────────────
FLAG_RE = re.compile(r"(?<!\S)-(pinloud|pin|user|assistant|nobot)\b")
IS_BROADCASTING = False


async def _bc_send(cl, chat_id: int, rep, text: str):
    if rep:
        if cl is assistant:  # assistant bot ke private chat ka message forward nahi kar sakta
            return await cl.send_message(chat_id, rep.text or rep.caption or text or ".")
        return await cl.forward_messages(chat_id, rep.chat.id, rep.id)
    return await cl.send_message(chat_id, text)


@bot.on_message(filters.command("broadcast") & SUDO_F)
async def broadcast_cmd(_, m: Message):
    global IS_BROADCASTING
    rep = m.reply_to_message
    raw = " ".join(m.command[1:])
    flags = set(FLAG_RE.findall(raw))
    text = FLAG_RE.sub("", raw).strip()
    if not rep and len(m.command) < 2:
        return await rsay(m, "<b>ᴇxᴀᴍᴘʟᴇ :</b>\n\n/broadcast [-pin -pinloud -user -assistant -nobot] [message] ᴏʀ ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴍᴇssᴀɢᴇ")
    if not rep and not text:
        return await rsay(m, "» ᴘʟᴇᴀsᴇ ᴘʀᴏᴠɪᴅᴇ sᴏᴍᴇ ᴛᴇxᴛ ᴛᴏ ʙʀᴏᴀᴅᴄᴀsᴛ.")
    if IS_BROADCASTING:
        return await rsay(m, "⚠️ ᴀ ʙʀᴏᴀᴅᴄᴀsᴛ ɪs ᴀʟʀᴇᴀᴅʏ ʀᴜɴɴɪɴɢ.")
    IS_BROADCASTING = True
    await rsay(m, "🔔 sᴛᴀʀᴛᴇᴅ ʙʀᴏᴀᴅᴄᴀsᴛɪɴɢ...")
    try:
        if "nobot" not in flags:
            sent = pin = 0
            for cid in list(store.chats):
                try:
                    msg = await _bc_send(bot, cid, rep, text)
                    sent += 1
                    if flags & {"pin", "pinloud"}:
                        try:
                            await msg.pin(disable_notification="pinloud" not in flags)
                            pin += 1
                        except Exception:
                            pass
                    await asyncio.sleep(0.2)
                except FloodWait as fw:
                    if fw.value > 200:
                        continue
                    await asyncio.sleep(fw.value)
                except Exception:
                    continue
            await rsay(m, f"✅ ʙʀᴏᴀᴅᴄᴀsᴛᴇᴅ ᴍᴇssᴀɢᴇ ɪɴ {mono(sent)} ᴄʜᴀᴛs ᴡɪᴛʜ {mono(pin)} ᴘɪɴs ғʀᴏᴍ ʙᴏᴛ.")
        if "user" in flags:
            n = 0
            for uid in list(store.users):
                try:
                    await _bc_send(bot, uid, rep, text)
                    n += 1
                    await asyncio.sleep(0.2)
                except FloodWait as fw:
                    if fw.value > 200:
                        continue
                    await asyncio.sleep(fw.value)
                except Exception:
                    pass
            await rsay(m, f"✅ ʙʀᴏᴀᴅᴄᴀsᴛᴇᴅ ᴍᴇssᴀɢᴇ ᴛᴏ {mono(n)} ᴜsᴇʀs.")
        if "assistant" in flags and assistant_ready():
            aw = await rsay(m, "🔔 ᴀssɪsᴛᴀɴᴛ ʙʀᴏᴀᴅᴄᴀsᴛ sᴛᴀʀᴛᴇᴅ...")
            n = 0
            async for d in assistant.get_dialogs():
                if d.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP, ChatType.CHANNEL):
                    continue
                try:
                    await _bc_send(assistant, d.chat.id, rep, text)
                    n += 1
                    await asyncio.sleep(3)
                except FloodWait as fw:
                    if fw.value > 200:
                        continue
                    await asyncio.sleep(fw.value)
                except Exception:
                    continue
            try:
                await aw.edit_text(f"<b>ᴀssɪsᴛᴀɴᴛ ʙʀᴏᴀᴅᴄᴀsᴛ :</b>\n\n↬ ʙʀᴏᴀᴅᴄᴀsᴛᴇᴅ ɪɴ {mono(n)} ᴄʜᴀᴛs.")
            except Exception:
                pass
    except Exception as e:
        await report_error(m.chat.id, e, "broadcast")
    finally:
        IS_BROADCASTING = False


# ───────────────────────── MASS ACTION (GROUP OWNER) ─────────────────────────
MASS = ["banall", "unbanall", "muteall", "unmuteall", "kickall", "unpinall"]


@bot.on_message(filters.command(MASS) & filters.group)
async def mass_cmd(_, m: Message):
    if not m.from_user:
        return
    if m.from_user.id not in SUDO:  # bot owner / sudo kisi bhi group me use kar sakte hain
        try:
            mem = await bot.get_chat_member(m.chat.id, m.from_user.id)
        except Exception:
            return
        if mem.status != ChatMemberStatus.OWNER:
            return await m.reply_text("❌ ᴏɴʟʏ ᴛʜᴇ ɢʀᴏᴜᴘ ᴏᴡɴᴇʀ ᴏʀ ʙᴏᴛ ᴏᴡɴᴇʀ ᴄᴀɴ ᴜsᴇ ᴛʜɪs.")
    cmd = m.command[0].lower()
    await m.reply_text(
        f"⚠️ <b>/{cmd}</b> — ᴀʀᴇ ʏᴏᴜ sᴜʀᴇ?",
        reply_markup=IKM([[
            IKB("✅ ʏᴇs", callback_data=f"mass:{cmd}:{m.from_user.id}"),
            IKB("❌ ɴᴏ", callback_data=f"mass:no:{m.from_user.id}"),
        ]]),
    )


@bot.on_callback_query(filters.regex(r"^mass:"))
async def mass_cb(_, cq):
    _, act, uid = cq.data.split(":")
    if cq.from_user.id != int(uid):
        return await cq.answer("❌ ᴛʜɪs ɪsɴ'ᴛ ғᴏʀ ʏᴏᴜ.", show_alert=True)
    if act == "no":
        return await cq.message.edit_text("❎ ᴄᴀɴᴄᴇʟʟᴇᴅ.")
    chat_id = cq.message.chat.id
    await cq.message.edit_text("⏳ ᴘʀᴏᴄᴇssɪɴɢ, ᴘʟᴇᴀsᴇ ᴡᴀɪᴛ...")
    me = (await bot.get_me()).id
    count = 0
    try:
        if act == "unpinall":
            await bot.unpin_all_chat_messages(chat_id)
            return await cq.message.edit_text("✅ ᴀʟʟ ᴍᴇssᴀɢᴇs ᴜɴᴘɪɴɴᴇᴅ.")
        flt = {"unbanall": ChatMembersFilter.BANNED,
               "unmuteall": ChatMembersFilter.RESTRICTED}.get(act, ChatMembersFilter.SEARCH)
        perms = (await bot.get_chat(chat_id)).permissions
        async for mem in bot.get_chat_members(chat_id, filter=flt):
            u = mem.user
            if not u or u.id == me or u.id == int(uid):
                continue
            if act in ("banall", "kickall", "muteall") and mem.status in (
                ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER
            ):
                continue
            for attempt in range(2):
                try:
                    if act == "banall":
                        await bot.ban_chat_member(chat_id, u.id)
                    elif act == "kickall":
                        await bot.ban_chat_member(chat_id, u.id)
                        await bot.unban_chat_member(chat_id, u.id)
                    elif act == "unbanall":
                        await bot.unban_chat_member(chat_id, u.id)
                    elif act == "muteall":
                        await bot.restrict_chat_member(chat_id, u.id, ChatPermissions())
                    elif act == "unmuteall":
                        await bot.restrict_chat_member(chat_id, u.id, perms)
                    count += 1
                    break
                except FloodWait as e:
                    await asyncio.sleep(e.value)
                except Exception:
                    break
            await asyncio.sleep(0.1)
    except Exception as e:
        return await cq.message.edit_text(f"❌ ᴇʀʀᴏʀ: <code>{esc(str(e)[:200])}</code>\nᴘʟᴇᴀsᴇ ᴄʜᴇᴄᴋ ᴛʜᴇ ʙᴏᴛ's ᴀᴅᴍɪɴ ʀɪɢʜᴛs.")
    await cq.message.edit_text(f"✅ <b>{act}</b> ᴅᴏɴᴇ ғᴏʀ {mono(count)} ᴍᴇᴍʙᴇʀs.")


# ───────────────────────── SONG DOWNLOAD ─────────────────────────
@bot.on_message(filters.command("song"))
async def song_cmd(_, m: Message):
    query = " ".join(m.command[1:]) or (m.reply_to_message.text if m.reply_to_message else "")
    if not query:
        return await m.reply_text("❌ Usage: <code>/song song name or YouTube link</code>")
    st = await m.reply_text("🎵 ᴘʀᴇᴘᴀʀɪɴɢ ʏᴏᴜʀ ᴛʀᴀᴄᴋ...")
    try:
        meta = await run(_meta, query)
    except Exception:
        return await st.edit_text("❌ sᴏɴɢ ɴᴏᴛ ғᴏᴜɴᴅ.")
    await st.delete()
    await safe_delete(m)  # /song message delete
    caption = f"{meta['title']}\n⏱ {fmt_duration(meta['duration'])}"
    kb = IKM([[IKB("🎧 ᴍᴘ3", callback_data=f"sng:mp3:{meta['vid']}"),
               IKB("🎬 ᴍᴘ4", callback_data=f"sng:mp4:{meta['vid']}")],
              [IKB("◉ ᴄʟᴏsᴇ ◉", callback_data="cls:x")]])
    try:
        await bot.send_photo(m.chat.id, meta["thumb"], caption=esc(caption), reply_markup=kb)
    except Exception:
        await bot.send_message(m.chat.id, esc(caption), reply_markup=kb)


@bot.on_callback_query(filters.regex(r"^sng:"))
async def song_cb(_, cq):
    _, kind, vid = cq.data.split(":")
    await cq.answer("⬇️ Downloading...")
    title = ((cq.message.caption or cq.message.text or vid).splitlines() or [vid])[0]
    st = await cq.message.reply_text("⬇️ ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ, ᴘʟᴇᴀsᴇ ᴡᴀɪᴛ...")
    path = None
    try:
        video = kind == "mp4"
        url = await run(_api_stream, "video" if video else "audio", vid)
        path = await run(_download, url, "video" if video else "audio", vid)
        cap = f"🎶 {esc(title)}\n\n❖ ᴅᴇᴠᴇʟᴏᴘᴇʀ » {STYLE_NAME}"
        if video:
            await cq.message.reply_video(path, caption=cap)
        else:
            await cq.message.reply_audio(path, caption=cap, title=title)
        await st.delete()
    except Exception as e:
        log.error("song dl error: %s", e, exc_info=e)
        await st.edit_text(ERR_TXT.format(esc(type(e).__name__)))
    finally:
        if path and os.path.exists(path):
            os.remove(path)


# ───────────────────────── ASSISTANT LOGIN (OWNER) ─────────────────────────
@bot.on_message(filters.command("add_assistant") & filters.private & filters.user(OWNER_ID))
async def add_assistant_cmd(_, m: Message):
    login_state[m.from_user.id] = {"step": "phone"}
    await m.reply_text(
        "📱 <b>Assistant Login</b>\n\nSend the assistant account's phone number "
        "with country code.\nExample: <code>+919876543210</code>\n\n"
        "Cancel: /cancel"
    )


@bot.on_message(filters.command("remove_assistant") & filters.private & filters.user(OWNER_ID))
async def remove_assistant_cmd(_, m: Message):
    global assistant, calls
    if assistant:
        try:
            await assistant.stop()
        except Exception:
            pass
    assistant, calls = None, None
    queues.clear()
    store.session = ""
    store.save()
    if os.path.exists(SESSION_FILE):
        os.remove(SESSION_FILE)
    await m.reply_text("🗑 Assistant removed.")


@bot.on_message(filters.command("cancel") & filters.private & filters.user(OWNER_ID))
async def cancel_cmd(_, m: Message):
    st = login_state.pop(m.from_user.id, None)
    if st and st.get("client"):
        try:
            await st["client"].disconnect()
        except Exception:
            pass
    await m.reply_text("❎ Cancelled.")


@bot.on_message(
    filters.private & filters.user(OWNER_ID) & filters.text & ~filters.regex(r"^/")
)
async def login_flow(_, m: Message):
    uid = m.from_user.id
    st = login_state.get(uid)
    if not st:
        return
    text = m.text.strip()

    if st["step"] == "phone":
        client = Client(f"login_{uid}", api_id=API_ID, api_hash=API_HASH, in_memory=True)
        try:
            await client.connect()
            sent = await client.send_code(text)
        except PhoneNumberInvalid:
            return await m.reply_text("❌ Wrong number. Please send it again.")
        except Exception as e:
            return await m.reply_text(f"❌ Error: <code>{esc(str(e))}</code>")
        st.update(step="code", client=client, phone=text, hash=sent.phone_code_hash)
        return await m.reply_text(
            "📩 Telegram sent you an OTP.\n\n⚠️ Send the OTP <b>with spaces</b>, "
            "like <code>1 2 3 4 5</code>."
        )

    if st["step"] == "code":
        client: Client = st["client"]
        try:
            await client.sign_in(st["phone"], st["hash"], text.replace(" ", ""))
        except SessionPasswordNeeded:
            st["step"] = "password"
            return await m.reply_text("🔐 Send your 2-Step Verification password.")
        except PhoneCodeInvalid:
            return await m.reply_text("❌ Wrong OTP. Please send it again.")
        except PhoneCodeExpired:
            login_state.pop(uid, None)
            await client.disconnect()
            return await m.reply_text("⌛ OTP expired. Run /add_assistant again.")
        except Exception as e:
            return await m.reply_text(f"❌ Error: <code>{esc(str(e))}</code>")
        return await finish_login(m, uid, client)

    if st["step"] == "password":
        client = st["client"]
        try:
            await client.check_password(text)
        except PasswordHashInvalid:
            return await m.reply_text("❌ Wrong password. Please send it again.")
        except Exception as e:
            return await m.reply_text(f"❌ Error: <code>{esc(str(e))}</code>")
        return await finish_login(m, uid, client)


async def finish_login(m: Message, uid: int, client: Client) -> None:
    session = await client.export_session_string()
    await client.disconnect()
    login_state.pop(uid, None)
    save_session(session)
    try:
        await start_assistant(session)
        me = await assistant.get_me()
        await m.reply_text(
            f"✅ <b>Assistant logged in!</b>\n👤 {esc(me.first_name)} (<code>{me.id}</code>)"
        )
        await m.reply_text(
            "🔑 <b>SESSION_STRING</b> (save it in Render Environment Variables, then delete this message):\n\n"
            f"<code>{session}</code>\n\n⚠️ Treat this like a password, don't show it to anyone."
        )
    except Exception as e:
        await m.reply_text(f"❌ Assistant failed to start: <code>{esc(str(e))}</code>")


# ───────────────────────── TAG MODULE ─────────────────────────
tag_tasks: Dict[int, asyncio.Task] = {}

GM_MSGS = [
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ ☀️ Subah ki pehli chai se pehle tumhari yaad aa gayi 😘",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 🌸 Uth jao, tumhari smile ke bina din shuru hi nahi hota 😍",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 🌞 Aaj ka din bhi tumse hi sundar lagega, bas ek smile de do 😉",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ ❤️ Suraj nikal gaya hai par meri nazar abhi bhi tumpe ruki hai 🙈",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 😘 Neend khul gayi ho to ek msg kar do, mera din ban jayega",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ ☕ Chai thandi ho rahi hai, tum bhi uth jao warna main yahin se awaaz lagata rahunga 😜",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 💕 Subah subah tum yaad aate ho, phir poora din dil ko chain nahi aata",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 🌼 Phool bhi tumhe dekh ke khil jaate hain, uth jao aur bagiya mehka do 😍",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 🌅 Aankhein kholo, nayi subah tumhara intezaar kar rahi hai, aur main bhi 😉",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 😍 Kaash har subah tumhara chehra dekh ke hi shuru ho 💖",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 🤗 Aaj bhi tum hi meri pehli dua ho, uth jao jaan 😘",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 🌻 Tumhari ek muskurahat se meri poori subah ban jaati hai",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 🙈 Raat bhar sapno me aaye the tum, ab subah ko bhi sataoge kya? 😜",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 💌 Aaj ka pehla msg tumhare naam, baaki din ki baaten baad me 😘",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ ☀️ Dhoop bhi tumse jalti hai, kyunki tum usse zyada chamakte ho ✨",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 🌹 Ek gulab tumhare liye, ek smile mere liye, deal? 😉",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 🥰 Tum uthoge tabhi to meri subah hogi, jaldi aao na",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 😇 Bhagwan se kuch nahi maanga aaj, bas tumhari khushi maangi hai 💕",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 🐦 Chidiya bhi tumhare liye gaana gaa rahi hai, sun lo zara 🎶",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 💫 Aaj ka din tumhare naam, jo chaho maango, bas ek smile pehle 😘",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 😏 Itni der tak soye ho, kahin sapno me kisi aur ke saath to nahi the? 🙄",
    "ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ 🌄 Subah ki hawa me bhi tumhari khushboo hai, jaan 💖",
]

GN_MSGS = [
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 🌙 Aankhein band karo aur sapno me mujhse milne aa jana 😘",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 💤 Chand ko bol diya hai tumhe thandi roshni dena, main to sapno me milunga 😉",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ ✨ Tumhare bina raat adhoori lagti hai, par sapne me to aaoge na? 🙈",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ ❤️ Aaj raat ek hi dua hai, sapne me bhi tum hi aao 💕",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 😴 Itni der tak jaag ke kya karogi/karoge, aao dil me so jao 😘",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 🌌 Taare gin rahi thi? Mere paas aao, tumhari aankhon me hi saare taare hain ✨",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 🥰 Meri aakhri soch bhi tum, meri pehli soch bhi tum 💖",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 🌜 Chaand se kaha hai tumhari raat meethi bana de, ab so jao jaan",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 😍 Raat bahut lambi hai, par tumhari yaad usse bhi lambi hai 🙈",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 💋 Ek virtual kiss maathe pe, ab chup chap so jao 😘",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 🌠 Tootte taare se tumhe hi maang liya aaj raat 😉",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 🛏️ Blanket odh lo, aur sapne me mera haath thaam lena 🤗",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 😘 Subah uthte hi pehla msg mujhe karna, warna main roothunga 🙄",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 💫 Tum so jaoge to chaand bhi tumhe dekhte dekhte so jayega",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 🌹 Meethe sapne, pyaari neend, aur sapno me sirf main 😜",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 😇 Din bhar ki thakaan bhool jao, bas meri yaad le ke so jao 💕",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 🌙 Tumhari neend me bhi main hi hoon, aur sapno me bhi 😏",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 💞 Aaj raat ka chand bhi tumse jalta hai, so jao ab 😘",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 🥱 Aankhein bhaari ho gayi hain? Meri baahon me aake so jao 🤗",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ ⭐ Duniya ke saare taare tumhare liye, aur tum mere liye 💖",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 😴 Sapne me milte hain, wahan koi rok-tok nahi hogi 😉",
    "ɢᴏᴏᴅ ɴɪɢʜᴛ 🌃 Raat ki khamoshi me bhi tumhari hansi goonjti hai, sweet dreams jaan",
]

TAG_MSGS = [
    "❤️ Kahan ho tum, kab se tumhari raah dekh raha hoon 🙈",
    "😘 Aaj bahut yaad aayi tumhari, kuch bolo na",
    "✨ Group me tumhare bina ronak hi nahi aati, active ho jao 😍",
    "🙄 Itni der se chup ho, naraz ho kya mujhse?",
    "💕 Aaj tumhari smile dekhne ka mann hai, ek msg kar do",
    "😜 Chalo ek game khelte hain, pehle jo msg karega wo jeetega",
    "🌸 Kuch to bolo, warna main tumhe baar baar tag karta rahunga 😏",
    "😍 Tum online aate ho to group ki raunak badh jaati hai",
    "🤗 Aao baatein karte hain, aaj ka din kaisa tha?",
    "💫 Bata do aaj kis ke baare me soch rahe ho? Kahin mere baare me to nahi? 😉",
    "🥰 Tum sabse special ho is group me, ye bata raha hoon taaki ghamand na ho 😜",
    "😎 Kaun kaun active hai? Haath khade karo 🙋",
    "💌 Ek msg de do, dil ko sukoon mil jayega",
    "🍫 Chocolate loge ya meri baatein? Dono milegi, aao to sahi 😘",
    "🎶 Koi gaana suna do, mood ban jayega",
    "🙈 Chhup chhup ke dekhte ho par bolte nahi, aaj to bolna padega",
    "🔥 Group ko garam karo, aaj tumhari baari hai",
    "😏 Tumhe tag kiya hai, ab bachke nahi nikal sakte",
    "🌹 Tumhare bina ye group adhoora hai, aa jao na jaan",
    "😇 Jo online hai wo reply kare, jo offline hai wo sapne me milega",
]

HI_MSGS = [
    "Aree suno to sahi, ek baat bolni thi tumse 😘",
    "Dil ki baat dil me mat rakho, bol do na 💕",
    "Kya haal hai janab, bahut din ho gaye baat kiye 🙈",
    "Aaj mausam bhi pyaara hai aur tum bhi, bas thodi si baat kar lo 😍",
    "Khaana khaya ya nahi? Warna main bhookha rahunga 😜",
    "Itna kyun sharmaate ho, hum bhi to tumhare apne hain 🤗",
    "Kabhi hamare liye bhi time nikal liya karo, hum bhi insaan hain 😏",
    "Tumhari yaad aati hai to chai me bhi cheeni kam lagti hai ☕",
    "Aao na, thodi der baith ke baatein karte hain 💫",
    "Bina bataye gayab ho jaate ho, ye kaunsi baat hui? 🙄",
    "Tumhare liye kuch special socha hai, pehle msg to karo 😉",
    "Dil to bahut kuch kehta hai, par tum sunte hi nahi ❤️",
    "Aaj ka din to tumhare naam kar diya, ab tum jaano 😘",
    "Online aao ya na aao, yaad to tumhari aani hi hai 🥰",
    "Itna bhaav mat khao, thoda hamare liye bhi bachao 😜",
    "Chalo ek sach batao, kitni baar socha hamare baare me? 🙈",
    "Tum jaisa koi nahi, ye line sabko nahi bolta, sirf tumhe 💖",
    "Raat ho ya din, tumhara naam hi zubaan pe rehta hai 😍",
    "Apna khayal rakhna, warna main fikar me dubla ho jaunga 🤗",
    "Hamari dosti pe poora bharosa hai, par pyaar pe bhi thoda mauka do 😏",
]

SHAYARI = [
    "Tere bina ye zindagi adhoori si lagti hai,\nteri ek jhalak se meri duniya poori si lagti hai 💕",
    "Teri aankhon me kho jaane ko dil karta hai,\nbas tujhe hi dekhte rehne ko dil karta hai 😍",
    "Mohabbat me kuch bhi mushkil nahi hota,\nbas tera saath ho to har raasta aasan hota 🌹",
    "Dil ne tujhe chaha hai bahut shiddat se,\nab tu bhi bol de, hum tere hain isi chaahat se ❤️",
    "Chaand bhi sharma jaata hai tujhe dekh ke,\nkahin tu uss se bhi zyada roshan to nahi 🌙",
    "Tere naam se din shuru hota hai mera,\nteri yaad pe hi raat ka sawera 😘",
    "Tum mile to jaise saari kaayanaat mil gayi,\nteri ek muskaan se meri duniya khil gayi 💫",
    "Pyaar ka matlab sirf tera saath hai,\nbaaki duniya to bas ek ehsaas hai ✨",
    "Kuch to baat hai tujhme jo sabse alag hai,\nteri har ada me ek naya rang hai 🥰",
    "Ishq ki raah me tera haath thaama hai,\nab to zindagi ka har safar tere naam hai 💞",
    "Teri yaadon ka mausam ab bhi mehkta hai,\nharr gali harr mod pe tera naam dikhta hai 🌸",
    "Aankhon ne aankhon se jaane kya kaha,\ndil ne dil se bas tujhe hi chaha 🙈",
    "Tujhe paane ki chaahat me sab kuch haar gaye,\nphir bhi dil ne kaha, tujhpe sab kuch vaar gaye 💔",
    "Raat ke andhere me bhi tera chehra dikhta hai,\nmera dil bas tujhi pe marta hai 😏",
    "Dosti me pyaar ho ya pyaar me dosti,\ntere saath ho to har baat lagti hai masti 😜",
    "Teri muskurahat meri sabse badi daulat hai,\nbaaki duniya ki har cheez sab faltu hai 💖",
]

VC_MSGS = [
    "🎙 VC me aao na, tumhare bina maza nahi aa raha 😘",
    "🎧 Voice chat shuru ho gayi hai, jaldi join karo ❤️",
    "🔥 VC me gaane chal rahe hain, tum bhi aa jao 💃",
    "😍 Tumhari awaaz sunne ka mann hai, VC join karo na",
    "🥰 Sab VC me hain, bas tumhari kami hai, aa jao jaan",
    "🎶 Mic on karo aur VC me ronak laga do ✨",
    "🙈 Sharmao mat, VC me aake baat karo, hum kuch nahi kahenge 😜",
    "💫 VC ka mood hai, tumhare bina adhoora hai, jaldi aao",
    "🤗 Aaj ki raat VC me jamegi mehfil, tum bhi aana 🌙",
    "😎 Jo VC me nahi aayega usse hum naraz ho jayenge 🙄",
]

ALISA_GM = ['**➠ ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ, ᴋᴇsᴇ ʜᴏ 🐱**', '**➠ ɢᴍ, sᴜʙʜᴀ ʜᴏ ɢʏɪ ᴜᴛʜɴᴀ ɴᴀʜɪ ʜᴀɪ ᴋʏᴀ 🌤️**', '**➠ ɢᴍ ʙᴀʙʏ, ᴄʜᴀɪ ᴘɪ ʟᴏ ☕**', '**➠ ᴊᴀʟᴅɪ ᴜᴛʜᴏ, sᴄʜᴏᴏʟ ɴᴀʜɪ ᴊᴀɴᴀ ᴋʏᴀ 🏫**', '**➠ ɢᴍ, ᴄʜᴜᴘ ᴄʜᴀᴘ ʙɪsᴛᴇʀ sᴇ ᴜᴛʜᴏ ᴠʀɴᴀ ᴘᴀɴɪ ᴅᴀʟ ᴅᴜɴɢɪ 🧊**', '**➠ ʙᴀʙʏ ᴜᴛʜᴏ ᴀᴜʀ ᴊᴀʟᴅɪ ғʀᴇsʜ ʜᴏ ᴊᴀᴏ, ɴᴀsᴛᴀ ʀᴇᴀᴅʏ ʜᴀɪ 🫕**', '**➠ ᴏғғɪᴄᴇ ɴᴀʜɪ ᴊᴀɴᴀ ᴋʏᴀ ᴊɪ ᴀᴀᴊ, ᴀʙʜɪ ᴛᴀᴋ ᴜᴛʜᴇ ɴᴀʜɪ 🏣**', '**➠ ɢᴍ ᴅᴏsᴛ, ᴄᴏғғᴇᴇ/ᴛᴇᴀ ᴋʏᴀ ʟᴏɢᴇ ☕🍵**', '**➠ ʙᴀʙʏ 8 ʙᴀᴊɴᴇ ᴡᴀʟᴇ ʜᴀɪ, ᴀᴜʀ ᴛᴜᴍ ᴀʙʜɪ ᴛᴋ ᴜᴛʜᴇ ɴᴀʜɪ 🕖**', '**➠ ᴋʜᴜᴍʙʜᴋᴀʀᴀɴ ᴋɪ ᴀᴜʟᴀᴅ ᴜᴛʜ ᴊᴀᴀ... ☃️**', '**➠ ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ ʜᴀᴠᴇ ᴀ ɴɪᴄᴇ ᴅᴀʏ... 🌄**', '**➠ ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ, ʜᴀᴠᴇ ᴀ ɢᴏᴏᴅ ᴅᴀʏ... 🪴**', '**➠ ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ, ʜᴏᴡ ᴀʀᴇ ʏᴏᴜ ʙᴀʙʏ 😇**', '**➠ ᴍᴜᴍᴍʏ ᴅᴇᴋʜᴏ ʏᴇ ɴᴀʟᴀʏᴋ ᴀʙʜɪ ᴛᴀᴋ sᴏ ʀʜᴀ ʜᴀɪ... 😵\u200d💫**', '**➠ ʀᴀᴀᴛ ʙʜᴀʀ ʙᴀʙᴜ sᴏɴᴀ ᴋʀ ʀʜᴇ ᴛʜᴇ ᴋʏᴀ, ᴊᴏ ᴀʙʜɪ ᴛᴋ sᴏ ʀʜᴇ ʜᴏ ᴜᴛʜɴᴀ ɴᴀʜɪ ʜᴀɪ ᴋʏᴀ... 😏**', '**➠ ʙᴀʙᴜ ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ ᴜᴛʜ ᴊᴀᴏ ᴀᴜʀ ɢʀᴏᴜᴘ ᴍᴇ sᴀʙ ғʀɪᴇɴᴅs ᴋᴏ ɢᴍ ᴡɪsʜ ᴋʀᴏ... 🌟**', '**➠ ᴘᴀᴘᴀ ʏᴇ ᴀʙʜɪ ᴛᴀᴋ ᴜᴛʜ ɴᴀʜɪ, sᴄʜᴏᴏʟ ᴋᴀ ᴛɪᴍᴇ ɴɪᴋᴀʟᴛᴀ ᴊᴀ ʀʜᴀ ʜᴀɪ... 🥲**', '**➠ ᴊᴀɴᴇᴍᴀɴ ɢᴏᴏᴅ ᴍᴏʀɴɪɴɢ, ᴋʏᴀ ᴋʀ ʀʜᴇ ʜᴏ ... 😅**', '**➠ ɢᴍ ʙᴇᴀsᴛɪᴇ, ʙʀᴇᴀᴋғᴀsᴛ ʜᴜᴀ ᴋʏᴀ... 🍳**']
ALISA_GN = [' **➠ ɢᴏᴏᴅ ɴɪɢʜᴛ 🌚** ', ' **➠ ᴄʜᴜᴘ ᴄʜᴀᴘ sᴏ ᴊᴀ 🙊** ', ' **➠ ᴘʜᴏɴᴇ ʀᴀᴋʜ ᴋᴀʀ sᴏ ᴊᴀ, ɴᴀʜɪ ᴛᴏ ʙʜᴏᴏᴛ ᴀᴀ ᴊᴀʏᴇɢᴀ..👻** ', ' **➠ ᴀᴡᴇᴇ ʙᴀʙᴜ sᴏɴᴀ ᴅɪɴ ᴍᴇɪɴ ᴋᴀʀ ʟᴇɴᴀ ᴀʙʜɪ sᴏ ᴊᴀᴏ..?? 🥲** ', ' **➠ ᴍᴜᴍᴍʏ ᴅᴇᴋʜᴏ ʏᴇ ᴀᴘɴᴇ ɢғ sᴇ ʙᴀᴀᴛ ᴋʀ ʀʜᴀ ʜ ʀᴀᴊᴀɪ ᴍᴇ ɢʜᴜs ᴋᴀʀ, sᴏ ɴᴀʜɪ ʀᴀʜᴀ 😜** ', ' **➠ ᴘᴀᴘᴀ ʏᴇ ᴅᴇᴋʜᴏ ᴀᴘɴᴇ ʙᴇᴛᴇ ᴋᴏ ʀᴀᴀᴛ ʙʜᴀʀ ᴘʜᴏɴᴇ ᴄʜᴀʟᴀ ʀʜᴀ ʜᴀɪ 🤭** ', ' **➠ ᴊᴀɴᴜ ᴀᴀᴊ ʀᴀᴀᴛ ᴋᴀ sᴄᴇɴᴇ ʙɴᴀ ʟᴇ..?? 🌠** ', ' **➠ ɢɴ sᴅ ᴛᴄ.. 🙂** ', ' **➠ ɢᴏᴏᴅ ɴɪɢʜᴛ sᴡᴇᴇᴛ ᴅʀᴇᴀᴍ ᴛᴀᴋᴇ ᴄᴀʀᴇ..?? ✨** ', ' **➠ ʀᴀᴀᴛ ʙʜᴜᴛ ʜᴏ ɢʏɪ ʜᴀɪ sᴏ ᴊᴀᴏ, ɢɴ..?? 🌌** ', ' **➠ ᴍᴜᴍᴍʏ ᴅᴇᴋʜᴏ 11 ʙᴀᴊɴᴇ ᴡᴀʟᴇ ʜᴀɪ ʏᴇ ᴀʙʜɪ ᴛᴀᴋ ᴘʜᴏɴᴇ ᴄʜᴀʟᴀ ʀʜᴀ ɴᴀʜɪ sᴏ ɴᴀʜɪ ʀʜᴀ 🕦** ', ' **➠ ᴋᴀʟ sᴜʙʜᴀ sᴄʜᴏᴏʟ ɴᴀʜɪ ᴊᴀɴᴀ ᴋʏᴀ, ᴊᴏ ᴀʙʜɪ ᴛᴀᴋ ᴊᴀɢ ʀʜᴇ ʜᴏ 🏫** ', ' **➠ ʙᴀʙᴜ, ɢᴏᴏᴅ ɴɪɢʜᴛ sᴅ ᴛᴄ..?? 😊** ', ' **➠ ᴀᴀᴊ ʙʜᴜᴛ ᴛʜᴀɴᴅ ʜᴀɪ, ᴀᴀʀᴀᴍ sᴇ ᴊᴀʟᴅɪ sᴏ ᴊᴀᴛɪ ʜᴏᴏɴ 🌼** ', ' **➠ ᴊᴀɴᴇᴍᴀɴ, ɢᴏᴏᴅ ɴɪɢʜᴛ 🌷** ', ' **➠ ᴍᴇ ᴊᴀ ʀᴀʜɪ sᴏɴᴇ, ɢɴ sᴅ ᴛᴄ 🏵️** ', ' **➠ ʜᴇʟʟᴏ ᴊɪ ɴᴀᴍᴀsᴛᴇ, ɢᴏᴏᴅ ɴɪɢʜᴛ 🍃** ', ' **➠ ʜᴇʏ, ʙᴀʙʏ ᴋᴋʀʜ..? sᴏɴᴀ ɴᴀʜɪ ʜᴀɪ ᴋʏᴀ ☃️** ', ' **➠ ɢᴏᴏᴅ ɴɪɢʜᴛ ᴊɪ, ʙʜᴜᴛ ʀᴀᴀᴛ ʜᴏ ɢʏɪ..? ⛄** ', ' **➠ ᴍᴇ ᴊᴀ ʀᴀʜɪ ʀᴏɴᴇ, ɪ ᴍᴇᴀɴ sᴏɴᴇ ɢᴏᴏᴅ ɴɪɢʜᴛ ᴊɪ 😁** ', ' **➠ ᴍᴀᴄʜʜᴀʟɪ ᴋᴏ ᴋᴇʜᴛᴇ ʜᴀɪ ғɪsʜ, ɢᴏᴏᴅ ɴɪɢʜᴛ ᴅᴇᴀʀ ᴍᴀᴛ ᴋʀɴᴀ ᴍɪss, ᴊᴀ ʀʜɪ sᴏɴᴇ 🌄** ', ' **➠ ɢᴏᴏᴅ ɴɪɢʜᴛ ʙʀɪɢʜᴛғᴜʟʟ ɴɪɢʜᴛ 🤭** ', ' **➠ ᴛʜᴇ ɴɪɢʜᴛ ʜᴀs ғᴀʟʟᴇɴ, ᴛʜᴇ ᴅᴀʏ ɪs ᴅᴏɴᴇ,, ᴛʜᴇ ᴍᴏᴏɴ ʜᴀs ᴛᴀᴋᴇɴ ᴛʜᴇ ᴘʟᴀᴄᴇ ᴏғ ᴛʜᴇ sᴜɴ... 😊** ', ' **➠ ᴍᴀʏ ᴀʟʟ ʏᴏᴜʀ ᴅʀᴇᴀᴍs ᴄᴏᴍᴇ ᴛʀᴜᴇ ❤️** ', ' **➠ ɢᴏᴏᴅ ɴɪɢʜᴛ sᴘʀɪɴᴋʟᴇs sᴡᴇᴇᴛ ᴅʀᴇᴀᴍ 💚** ', ' **➠ ɢᴏᴏᴅ ɴɪɢʜᴛ, ɴɪɴᴅ ᴀᴀ ʀʜɪ ʜᴀɪ 🥱** ', ' **➠ ᴅᴇᴀʀ ғʀɪᴇɴᴅ ɢᴏᴏᴅ ɴɪɢʜᴛ 💤** ', ' **➠ ʙᴀʙʏ ᴀᴀᴊ ʀᴀᴀᴛ ᴋᴀ sᴄᴇɴᴇ ʙɴᴀ ʟᴇ 🥰** ', ' **➠ ɪᴛɴɪ ʀᴀᴀᴛ ᴍᴇ ᴊᴀɢ ᴋᴀʀ ᴋʏᴀ ᴋᴀʀ ʀʜᴇ ʜᴏ sᴏɴᴀ ɴᴀʜɪ ʜᴀɪ ᴋʏᴀ 😜** ', ' **➠ ᴄʟᴏsᴇ ʏᴏᴜʀ ᴇʏᴇs sɴᴜɢɢʟᴇ ᴜᴘ ᴛɪɢʜᴛ,, ᴀɴᴅ ʀᴇᴍᴇᴍʙᴇʀ ᴛʜᴀᴛ ᴀɴɢᴇʟs, ᴡɪʟʟ ᴡᴀᴛᴄʜ ᴏᴠᴇʀ ʏᴏᴜ ᴛᴏɴɪɢʜᴛ... 💫** ']
ALISA_HI = [' **❅ बेबी कहा हो। 🤗** ', ' **❅ ओए सो गए क्या, ऑनलाइन आओ ।😊** ', ' **❅ ओए वीसी आओ बात करते हैं । 😃** ', ' **❅ खाना खाया कि नही। 🥲** ', ' **❅ घर में सब कैसे हैं। 🥺** ', ' **❅ पता है बहुत याद आ रही आपकी। 🤭** ', ' **❅ और बताओ कैसे हो।..?? 🤨** ', ' **❅ मेरी भी सैटिंग करवा दो प्लीज..?? 🙂** ', ' **❅ आपका नाम क्या है।..?? 🥲** ', ' **❅ नाश्ता हो गया..?? 😋** ', ' **❅ मुझे अपने ग्रूप में ऐड कर लो। 😍** ', ' **❅ आपका दोस्त आपको बुला रहा है। 😅** ', ' **❅ मुझसे शादी करोगे ..?? 🤔** ', ' **❅ सोने चले गए क्या 🙄** ', ' **❅ अरे यार कोई AC चला दो 😕** ', ' **❅ आप कहा से हो..?? 🙃** ', ' **❅ हेलो जी नमस्ते 😛** ', ' **❅ BABY क्या कर रही हो..? 🤔** ', ' **❅ क्या आप मुझे जानते हो .? ☺️** ', ' **❅ आओ baby Ludo खेलते है .🤗** ', ' **❅ चलती है क्या 9 से 12... 😇** ', ' **❅ आपके पापा क्या करते है 🤭** ', ' **❅ आओ baby बाजार चलते है गोलगप्पे खाने। 🥺** ', ' **❅ अकेली ना बाजार जाया करो, नज़र लग जायेगी। 😶** ', ' **❅ और बताओ BF कैसा है ..?? 🤔** ', ' **❅ गुड मॉर्निंग 😜** ', ' **❅ मेरा एक काम करोगे। 🙂** ', ' **❅ DJ वाले बाबू मेरा गाना चला दो। 😪** ', ' **❅ आप से मिलकर अच्छा लगा।☺** ', ' **❅ मेरे बाबू ने थाना थाया।..? 🙊** ', ' **❅ पढ़ाई कैसी चल रही हैं ? 😺** ', ' **❅ हम को प्यार हुआ। 🥲** ', ' **❅ Nykaa कौन है...? 😅** ', ' **❅ तू खींच मेरी फ़ोटो ..? 😅** ', ' **❅ Phone काट मम्मी आ गई क्या। 😆** ', ' **❅ और भाबी से कब मिल वा रहे हो । 😉** ', ' **❅ क्या आप मुझसे प्यार करते हो 💚** ', ' **❅ मैं तुम से बहुत प्यार करती हूं..? 👀** ', ' **❅ बेबी एक kiss दो ना..?? 🙉** ', ' **❅ एक जॉक सुनाऊं..? 😹** ', ' **❅ vc पर आओ कुछ दिखाती हूं  😻** ', ' **❅ क्या तुम instagram चलते हो..?? 🙃** ', ' **❅ whatsapp नंबर दो ना अपना..? 😕** ', ' **❅ आप की दोस्त से मेरी सेटिंग करा दो ..? 🙃** ', ' **❅ सारा काम हो गया हो तो ऑनलाइन आ जाओ।..? 🙃** ', ' **❅ कहा से हो आप 😊** ', ' **❅ जा तुझे आज़ाद कर दिया मैंने मेरे दिल से। 🥺** ', ' **❅ मेरा एक काम करोगे, ग्रूप मे कुछ मेंबर ऐड कर दो ..? ♥️** ', ' **❅ मैं तुमसे नाराज़ हूं 😠** ', ' **❅ आपकी फैमिली कैसी है..? ❤** ', ' **❅ क्या हुआ..? 🤔** ', ' **❅ बहुत याद आ रही है आपकी 😒** ', ' **❅ भूल गए मुझे 😏** ', ' **❅ झूठ क्यों बोला आपने मुझसे 🤐** ', ' **❅ इतना भाव मत खाया करो, रोटी खाया करो कम से कम मोटी तो हो जाओगी 😒** ', ' **❅ ये attitude किसे दिखा रहे हो 😮** ', ' **❅ हेमलो कहा busy ho 👀** ', ' **❅ आपके जैसा दोस्त पाकर मे बहुत खुश हूं। 🙈** ', ' **❅ आज मन बहुत उदास है ☹️** ', ' **❅ मुझसे भी बात कर लो ना 🥺** ', ' **❅ आज खाने में क्या बनाया है 👀** ', ' **❅ क्या चल रहा है 🙂** ', ' **❅ message क्यों नहीं करती हो..🥺** ', ' **❅ मैं मासूम हूं ना 🥺** ', ' **❅ कल मज़ा आया था ना 😅** ', ' **❅ कल कहा busy थे 😕** ', ' **❅ आप relationship में हो क्या..? 👀** ', ' **❅ कितने शांत रहते हो यार आप 😼** ', ' **❅ आपको गाना, गाना आता है..? 😸** ', ' **❅ घूमने चलोगे मेरे साथ..?? 🙈** ', ' **❅ हमेशा हैप्पी रहा करो यार 🤞** ', ' **❅ क्या हम दोस्त बन सकते है...? 🥰** ', ' **❅ आप का विवाह हो गया क्या.. 🥺** ', ' **❅ कहा busy the इतने दिनों से 🥲** ', ' **❅ single हो या mingle 😉** ', ' **❅ आओ पार्टी करते है 🥳** ', ' **❅ Bio में link हैं join कर लो 🧐** ', ' **❅ मैं तुमसे प्यार नहीं करती, 🥺** ', ' **❅ यहां आ जाओ ना ( @MASTIWITHFRIENDSXD ) मस्ती करेंगे 🤭** ', ' **❅ भूल जाओ मुझे,..? 😊** ', ' **❅ अपना बना ले पिया, अपना बना ले 🥺** ', ' **❅ मेरा ग्रुप भी join कर लो ना 🤗** ', ' **❅ मैने तेरा नाम Dil rakh diya 😗** ', ' **❅ तुमारे सारे दोस्त कहा गए 🥺** ', ' **❅ my cute owner @ITSZSHUKLA 🥰** ', ' **❅ किसकी याद मे खोए हो जान 😜** ', ' **❅ गुड नाईट जी बहुत रात हो गई 🥰** ']
ALISA_LIFE = ['**❅ ɪғ ʏᴏᴜ ᴅᴏ ɴᴏᴛ sᴛᴇᴘ ғᴏʀᴡᴀʀᴅ ʏᴏᴜ ᴡɪʟʟ ʀᴇᴍᴀɪɴ ɪɴ ᴛʜᴇ sᴀᴍᴇ ᴘʟᴀᴄᴇ.**', '**❅ ʟɪғᴇ ɪs ʜᴀʀᴅ ʙᴜᴛ ɴᴏᴛ ɪᴍᴘᴏssɪʙʟᴇ.**', '**❅ ʟɪғᴇ’s ᴛᴏᴏ sʜᴏʀᴛ ᴛᴏ ᴀʀɢᴜᴇ ᴀɴᴅ ғɪɢʜᴛ.**', '**❅ ᴅᴏɴ’ᴛ ᴡᴀɪᴛ ғᴏʀ ᴛʜᴇ ᴘᴇʀғᴇᴄᴛ ᴍᴏᴍᴇɴᴛ ᴛᴀᴋᴇ ᴍᴏᴍᴇɴᴛ ᴀɴᴅ ᴍᴀᴋᴇ ɪᴛ ᴘᴇʀғᴇᴄᴛ.**', '**❅ sɪʟᴇɴᴄᴇ ɪs ᴛʜᴇ ʙᴇsᴛ ᴀɴsᴡᴇʀ ᴛᴏ sᴏᴍᴇᴏɴᴇ ᴡʜᴏ ᴅᴏᴇsɴ’ᴛ ᴠᴀʟᴜᴇ ʏᴏᴜʀ ᴡᴏʀᴅs.**', '**❅ ᴇᴠᴇʀʏ ɴᴇᴡ ᴅᴀʏ ɪs ᴀ ᴄʜᴀɴᴄᴇ ᴛᴏ ᴄʜᴀɴɢᴇ ʏᴏᴜʀ ʟɪғᴇ.**', '**❅ ᴛᴏ ᴄʜᴀɴɢᴇ ʏᴏᴜʀ ʟɪғᴇ, ʏᴏᴜ ɴᴇᴇᴅ ᴛᴏ ᴄʜᴀɴɢᴇ ʏᴏᴜʀ ᴘʀɪᴏʀɪᴛɪᴇs.**', '**❅ ʟɪғᴇ ɪs ᴀ ᴊᴏᴜʀɴᴇʏ, ɴᴏᴛ ᴀ ʀᴀᴄᴇ..**', '**❅ sᴍɪʟᴇ ᴀɴᴅ ᴅᴏɴ’ᴛ ᴡᴏʀʀʏ, ʟɪғᴇ ɪs ᴀᴡᴇsᴏᴍᴇ.**', '**❅ ᴅᴏ ɴᴏᴛ ᴄᴏᴍᴘᴀʀᴇ ʏᴏᴜʀsᴇʟғ ᴛᴏ ᴏᴛʜᴇʀs ɪғ ʏᴏᴜ ᴅᴏ sᴏ ʏᴏᴜ ᴀʀᴇ ɪɴsᴜʟᴛɪɴɢ ʏᴏᴜʀsᴇʟғ.**', '**❅ ɪ ᴀᴍ ɪɴ ᴛʜᴇ ᴘʀᴏᴄᴇss ᴏғ ʙᴇᴄᴏᴍɪɴɢ ᴛʜᴇ ʙᴇsᴛ ᴠᴇʀsɪᴏɴ ᴏғ ᴍʏsᴇʟғ.**', '**❅ ʟɪғᴇ ɪs ʟɪᴋᴇ ɪᴄᴇ ᴇɴᴊᴏʏ ɪᴛ ʙᴇғᴏʀᴇ ɪᴛ ᴍᴇʟᴛs.**', '**❅ ʙᴇ ғʀᴇᴇ ʟɪᴋᴇ ᴀ ʙɪʀᴅ.**', '**❅ ɴᴏ ᴏɴᴇ ɪs ᴄᴏᴍɪɴɢ ᴛᴏ sᴀᴠᴇ ʏᴏᴜ. ᴛʜɪs ʟɪғᴇ ᴏғ ʏᴏᴜʀ ɪs 100% ʏᴏᴜʀ ʀᴇsᴘᴏɴsɪʙɪʟɪᴛʏ..**', '**❅ ʟɪғᴇ ᴀʟᴡᴀʏs ᴏғғᴇʀs ʏᴏᴜ ᴀ sᴇᴄᴏɴᴅ ᴄʜᴀɴᴄᴇ. ɪᴛ’s ᴄᴀʟʟᴇᴅ ᴛᴏᴍᴏʀʀᴏᴡ.**', '**❅ ʟɪғᴇ ʙᴇɢɪɴs ᴀᴛ ᴛʜᴇ ᴇɴᴅ ᴏғ ʏᴏᴜʀ ᴄᴏᴍғᴏʀᴛ ᴢᴏɴᴇ.**', '**❅ ᴀʟʟ ᴛʜᴇ ᴛʜɪɴɢs ᴛʜᴀᴛ ʜᴜʀᴛ ʏᴏᴜ, ᴀᴄᴛᴜᴀʟʟʏ ᴛᴇᴀᴄʜ ʏᴏᴜ.**', '**❅ ʟɪғᴇ ɪs ʟɪᴋᴇ ᴀ ᴄᴀᴍᴇʀᴀ. sᴏ ғᴀᴄᴇ ɪᴛ ᴡɪᴛʜ ᴀ sᴍɪʟᴇ.**', '**❅ ʟɪғᴇ ɪs 10% ᴏғ ᴡʜᴀᴛ ʜᴀᴘᴘᴇɴs ᴛᴏ ʏᴏᴜ ᴀɴᴅ 90% ᴏғ ʜᴏᴡ ʏᴏᴜ ʀᴇsᴘᴏɴᴅ ᴛᴏ ɪᴛ.**', '**❅ ʟɪғᴇ ᴀʟᴡᴀʏs ᴏғғᴇʀs ʏᴏᴜ ᴀ sᴇᴄᴏɴᴅ ᴄʜᴀɴᴄᴇ. ɪᴛ’s ᴄᴀʟʟᴇᴅ ᴛᴏᴍᴏʀʀᴏᴡ.**', '**❅ ɴᴏ ᴏɴᴇ ɪs ᴄᴏᴍɪɴɢ ᴛᴏ sᴀᴠᴇ ʏᴏᴜ. ᴛʜɪs ʟɪғᴇ ᴏғ ʏᴏᴜʀ ɪs 100% ʏᴏᴜʀ ʀᴇsᴘᴏɴsɪʙɪʟɪᴛʏ..**', '**❅ ʟɪғᴇ ɪs ɴᴏᴛ ᴀɴ ᴇᴀsʏ ᴛᴀsᴋ.**', '**❅ ʟɪғᴇ ɪs ᴀ ᴡᴏɴᴅᴇʀғᴜʟ ᴀᴅᴠᴇɴᴛᴜʀᴇ.**', '**❅ ʟɪғᴇ ʙᴇɢɪɴs ᴏɴ ᴛʜᴇ ᴏᴛʜᴇʀ sɪᴅᴇ ᴏғ ᴅᴇsᴘᴀɪʀ.**', '**❅ ʟɪғᴇ ɪs ɴᴏᴛ ᴀ ᴘʀᴏʙʟᴇᴍ ᴛᴏ ʙᴇ sᴏʟᴠᴇᴅ ʙᴜᴛ ᴀ ʀᴇᴀʟɪᴛʏ ᴛᴏ ʙᴇ ᴇxᴘᴇʀɪᴇɴᴄᴇᴅ.**', '**❅ ʟɪғᴇ ᴅᴏᴇs ɴᴏᴛ ʜᴀᴠᴇ ᴀ ʀᴇᴍᴏᴛᴇ; ɢᴇᴛ ᴜᴘ ᴀɴᴅ ᴄʜᴀɴɢᴇ ɪᴛ ʏᴏᴜʀsᴇʟғ.**', '**❅ sᴛᴀʀᴛ ᴛʀᴜsᴛɪɴɢ ʏᴏᴜʀsᴇʟғ, ᴀɴᴅ ʏᴏᴜ’ʟʟ ᴋɴᴏᴡ ʜᴏᴡ ᴛᴏ ʟɪᴠᴇ.**', '**❅ ʜᴇᴀʟᴛʜ ɪs ᴛʜᴇ ᴍᴏsᴛ ɪᴍᴘᴏʀᴛᴀɴᴛ ɢᴏᴏᴅ ᴏғ ʟɪғᴇ.**', '**❅ ᴛɪᴍᴇ ᴄʜᴀɴɢᴇ ᴘʀɪᴏʀɪᴛʏ ᴄʜᴀɴɢᴇs.**', '**❅ ᴛᴏ sᴇᴇ ᴀɴᴅ ᴛᴏ ғᴇᴇʟ ᴍᴇᴀɴs ᴛᴏ ʙᴇ, ᴛʜɪɴᴋ ᴀɴᴅ ʟɪᴠᴇ.**', '**❅ ʙᴇ ᴡɪᴛʜ sᴏᴍᴇᴏɴᴇ ᴡʜᴏ ʙʀɪɴɢs ᴏᴜᴛ ᴛʜᴇ ʙᴇsᴛ ᴏғ ʏᴏᴜ.**', '**❅ ʏᴏᴜʀ ᴛʜᴏᴜɢʜᴛs ᴀʀᴇ ʏᴏᴜʀ ʟɪғᴇ.**', '**❅ ᴘᴇᴏᴘʟᴇ ᴄʜᴀɴɢᴇ, ᴍᴇᴍᴏʀɪᴇs ᴅᴏɴ’ᴛ.**', '**❅ ᴏᴜʀ ʟɪғᴇ ɪs ᴡʜᴀᴛ ᴡᴇ ᴛʜɪɴᴋ ɪᴛ ɪs.**', '**❅ ʟɪɢʜᴛ ʜᴇᴀʀᴛ ʟɪᴠᴇs ʟᴏɴɢᴇʀ.**', '**❅ ᴅᴇᴘʀᴇssɪᴏɴ ᴇᴠᴇɴᴛᴜᴀʟʟʏ ʙᴇᴄᴏᴍᴇs ᴀ ʜᴀʙɪᴛ.**', '**❅ ʟɪғᴇ ɪs ᴀ ɢɪғᴛ. ᴛʀᴇᴀᴛ ɪᴛ ᴡᴇʟʟ.**', '**❅ ʟɪғᴇ ɪs ᴡʜᴀᴛ ᴏᴜʀ ғᴇᴇʟɪɴɢs ᴅᴏ ᴡɪᴛʜ ᴜs.**', '**❅ ᴡʀɪɴᴋʟᴇs ᴀʀᴇ ᴛʜᴇ ʟɪɴᴇs ᴏғ ʟɪғᴇ ᴏɴ ᴛʜᴇ ғᴀᴄᴇ.**', '**❅ ʟɪғᴇ ɪs ᴍᴀᴅᴇ ᴜᴘ ᴏғ sᴏʙs, sɴɪғғʟᴇs, ᴀɴᴅ sᴍɪʟᴇs.**', '**❅ ɴᴏᴛ ʟɪғᴇ, ʙᴜᴛ ɢᴏᴏᴅ ʟɪғᴇ, ɪs ᴛᴏ ʙᴇ ᴄʜɪᴇғʟʏ ᴠᴀʟᴜᴇᴅ.**', '**❅ ʏᴏᴜ ᴄʜᴀɴɢᴇ ʏᴏᴜʀ ʟɪғᴇ ʙʏ ᴄʜᴀɴɢɪɴɢ ʏᴏᴜʀ ʜᴇᴀʀᴛ.', '**❅ ʟɪғᴇ ɪs ɴᴏᴛʜɪɴɢ ᴡɪᴛʜᴏᴜᴛ ᴛʀᴜᴇ ғʀɪᴇɴᴅsʜɪᴘ.**', '**❅ ɪғ ʏᴏᴜ ᴀʀᴇ ʙʀᴀᴠᴇ ᴛᴏ sᴀʏ ɢᴏᴏᴅ ʙʏᴇ, ʟɪғᴇ ᴡɪʟʟ ʀᴇᴡᴀʀᴅ ʏᴏᴜ ᴡɪᴛʜ ᴀ ɴᴇᴡ ʜᴇʟʟᴏ.**', '**❅ ᴛʜᴇʀᴇ ɪs ɴᴏᴛʜɪɴɢ ᴍᴏʀᴇ ᴇxᴄɪᴛɪɴɢ ɪɴ ᴛʜᴇ ᴡᴏʀʟᴅ, ʙᴜᴛ ᴘᴇᴏᴘʟᴇ.**', '**❅ ʏᴏᴜ ᴄᴀɴ ᴅᴏ ᴀɴʏᴛʜɪɴɢ, ʙᴜᴛ ɴᴏᴛ ᴇᴠᴇʀʏᴛʜɪɴɢ.**', '**❅ ʟɪғᴇ ʙᴇᴄᴏᴍᴇ ᴇᴀsʏ ᴡʜᴇɴ ʏᴏᴜ ʙᴇᴄᴏᴍᴇ sᴛʀᴏɴɢ.**', '**❅ ᴍʏ ʟɪғᴇ ɪsɴ’ᴛ ᴘᴇʀғᴇᴄᴛ ʙᴜᴛ ɪᴛ ᴅᴏᴇs ʜᴀᴠᴇ ᴘᴇʀғᴇᴄᴛ ᴍᴏᴍᴇɴᴛs.**', '**❅ ʟɪғᴇ ɪs ɢᴏᴅ’s ɴᴏᴠᴇʟ. ʟᴇᴛ ʜɪᴍ ᴡʀɪᴛᴇ ɪᴛ.**', '**❅ ᴏᴜʀ ʟɪғᴇ ɪs ᴀ ʀᴇsᴜʟᴛ ᴏғ ᴏᴜʀ ᴅᴏᴍɪɴᴀɴᴛ ᴛʜᴏᴜɢʜᴛs.**', '**❅ ʟɪғᴇ ɪs ᴀ ᴍᴏᴛɪᴏɴ ғʀᴏᴍ ᴀ ᴅᴇsɪʀᴇ ᴛᴏ ᴀɴᴏᴛʜᴇʀ ᴅᴇsɪʀᴇ.**', '**❅ ᴛᴏ ʟɪᴠᴇ ᴍᴇᴀɴs ᴛᴏ ғɪɢʜᴛ.**', '**❅ ʟɪғᴇ ɪs ʟɪᴋᴇ ᴀ ᴍᴏᴜɴᴛᴀɪɴ, ɴᴏᴛ ᴀ ʙᴇᴀᴄʜ.**', '**❅ ᴛʜᴇ ᴡᴏʀsᴛ ᴛʜɪɴɢ ɪɴ ʟɪғᴇ ɪs ᴛʜᴀᴛ ɪᴛ ᴘᴀssᴇs.**', '**❅ ʟɪғᴇ ɪs sɪᴍᴘʟᴇ ɪғ ᴡᴇ ᴀʀᴇ sɪᴍᴘʟᴇ.**', '**❅ ᴀʟᴡᴀʏs ᴛʜɪɴᴋ ᴛᴡɪᴄᴇ, sᴘᴇᴀᴋ ᴏɴᴄᴇ.**', '**❅ ʟɪғᴇ ɪs sɪᴍᴘʟᴇ, ᴡᴇ ᴍᴀᴋᴇ ɪᴛ ᴄᴏᴍᴘʟɪᴄᴀᴛᴇᴅ.**', '**❅ ʟɪғᴇ ɪs ɴᴏᴛ ᴍᴜᴄʜ ᴏʟᴅᴇʀ ᴛʜᴀɴ ᴛʜᴇ ᴅᴇᴀᴛʜ.**', '**❅ ᴛʜᴇ sᴇᴄʀᴇᴛ ᴏғ ʟɪғᴇ ɪs ʟᴏᴡ ᴇxᴘᴇᴄᴛᴀᴛɪᴏɴs!**', '**❅ ʟɪғᴇ ɪs ᴀ ᴛᴇᴀᴄʜᴇʀ..,ᴛʜᴇ ᴍᴏʀᴇ ᴡᴇ ʟɪᴠᴇ, ᴛʜᴇ ᴍᴏʀᴇ ᴡᴇ ʟᴇᴀʀɴ.**', '**❅ ʜᴜᴍᴀɴ ʟɪғᴇ ɪs ɴᴏᴛʜɪɴɢ ʙᴜᴛ ᴀɴ ᴇᴛᴇʀɴᴀʟ ɪʟʟᴜsɪᴏɴ.**', '**❅ ᴛʜᴇ ʜᴀᴘᴘɪᴇʀ ᴛʜᴇ ᴛɪᴍᴇ, ᴛʜᴇ sʜᴏʀᴛᴇʀ ɪᴛ ɪs.**', '**❅ ʟɪғᴇ ɪs ʙᴇᴀᴜᴛɪғᴜʟ ɪғ ʏᴏᴜ  ᴋɴᴏᴡ ᴡʜᴇʀᴇ ᴛᴏ ʟᴏᴏᴋ.**', '**❅ ʟɪғᴇ ɪs ᴀᴡᴇsᴏᴍᴇ ᴡɪᴛʜ ʏᴏᴜ ʙʏ ᴍʏ sɪᴅᴇ.**', '**❅ ʟɪғᴇ – ʟᴏᴠᴇ = ᴢᴇʀᴏ**', '**❅ ʟɪғᴇ ɪs ғᴜʟʟ ᴏғ sᴛʀᴜɢɢʟᴇs.**', '**❅ ɪ ɢᴏᴛ ʟᴇss ʙᴜᴛ ɪ ɢᴏᴛ ʙᴇsᴛ **', '**❅ ʟɪғᴇ ɪs 10% ᴡʜᴀᴛ ʏᴏᴜ ᴍᴀᴋᴇ ɪᴛ, ᴀɴᴅ 90% ʜᴏᴡ ʏᴏᴜ ᴛᴀᴋᴇ ɪᴛ.**', '**❅ ᴛʜᴇʀᴇ ɪs sᴛɪʟʟ sᴏ ᴍᴜᴄʜ ᴛᴏ sᴇᴇ**', '**❅ ʟɪғᴇ ᴅᴏᴇsɴ’ᴛ ɢᴇᴛ ᴇᴀsɪᴇʀ ʏᴏᴜ ɢᴇᴛ sᴛʀᴏɴɢᴇʀ.**', '**❅ ʟɪғᴇ ɪs ᴀʙᴏᴜᴛ ʟᴀᴜɢʜɪɴɢ & ʟɪᴠɪɴɢ.**', '**❅ ᴇᴀᴄʜ ᴘᴇʀsᴏɴ ᴅɪᴇs ᴡʜᴇɴ ʜɪs ᴛɪᴍᴇ ᴄᴏᴍᴇs.**']
ALISA_SH = [' 🌺**बहुत अच्छा लगता है तुझे सताना और फिर प्यार से तुझे मनाना।**🌺 \n\n**🥀Bahut aacha lagta hai tujhe satana Aur fir pyar se tujhe manana.🥀** ', ' 🌺**मेरी जिंदगी मेरी जान हो तुम मेरे सुकून का दुसरा नाम हो तुम।**🌺 \n\n**🥀Meri zindagi Meri jaan ho tum Mere sukoon ka Dusra naam ho tum.🥀** ', ' 🌺**तुम मेरी वो खुशी हो जिसके बिना, मेरी सारी खुशी अधूरी लगती है।**🌺 \n\n**🥀**Tum Meri Wo Khushi Ho Jiske Bina, Meri Saari Khushi Adhuri Lagti Ha.🥀** ', ' 🌺**काश वो दिन जल्दी आए,जब तू मेरे साथ सात फेरो में बन्ध जाए।**🌺 \n\n**🥀Kash woh din jldi aaye Jb tu mere sath 7 feron me bndh jaye.🥀** ', ' 🌺**अपना हाथ मेरे दिल पर रख दो और अपना दिल मेरे नाम कर दो।**🌺 \n\n**🥀apna hath mere dil pr rakh do aur apna dil mere naam kar do.🥀** ', ' 🌺**महादेव ना कोई गाड़ी ना कोई बंगला चाहिए सलामत रहे मेरा प्यार बस यही दुआ चाहिए।**🌺 \n\n**🥀Mahadev na koi gadi na koi bangla chahiye salamat rhe mera pyar bas yahi dua chahiye.🥀** ', ' 🌺**फिक्र तो होगी ना तुम्हारी इकलौती मोहब्बत हो तुम मेरी।**🌺 \n\n**🥀Fikr to hogi na tumhari ikloti mohabbat ho tum meri.🥀** ', ' 🌺**सुनो जानू आप सिर्फ किचन संभाल लेना आप को संभालने के लिए मैं हूं ना।**🌺 \n\n**🥀suno jaanu aap sirf kitchen sambhal lena ap ko sambhlne ke liye me hun naa.🥀** ', ' 🌺**सौ बात की एक बात मुझे चाहिए बस तेरा साथ।**🌺 \n\n**🥀So bat ki ek bat mujhe chahiye bas tera sath.🥀** ', ' 🌺**बहुत मुश्किलों से पाया हैं तुम्हें, अब खोना नहीं चाहते,कि तुम्हारे थे तुम्हारे हैं अब किसी और के होना नहीं चाहते।**🌺 \n\n**🥀Bahut muskilon se paya hai tumhe Ab khona ni chahte ki tumhare they tumhare hai ab kisi or k hona nhi chahte.🥀** ', ' 🌺**बेबी बातें तो रोज करते है चलो आज रोमांस करते है।**🌺 \n\n**🥀Baby baten to roj karte haichalo aaj romance karte hai..🥀** ', ' 🌺**सुबह शाम तुझे याद करते है हम और क्या बताएं की तुमसे कितना प्यार करते है हम।**🌺 \n\n**🥀subha sham tujhe yad karte hai hum aur kya batayen ki tumse kitna pyar karte hai hum.🥀** ', ' 🌺**किसी से दिल लग जाने को मोहब्बत नहीं कहते जिसके बिना दिल न लगे उसे मोहब्बत कहते हैं।**🌺 \n\n**🥀Kisi se dil lag jane ko mohabbat nahi kehte jiske nina dil na lage use mohabbat kehte hai.🥀** ', ' 🌺**मेरे दिल के लॉक की चाबी हो तुम क्या बताएं जान मेरे जीने की एकलौती वजह हो तुम।**🌺 \n\n**🥀mere dil ke lock ki chabi ho tum kya batayen jaan mere jeene ki eklauti wajah ho tum..🥀** ', ' 🌺**हम आपकी हर चीज़ से प्यार कर लेंगे, आपकी हर बात पर ऐतबार कर लेंगे, बस एक बार कह दो कि तुम सिर्फ मेरे हो, हम ज़िन्दगी भर आपका इंतज़ार कर लेंगे।**🌺 \n\n**🥀Hum apki har cheez se pyar kar lenge apki har baat par etvar kar lenge bas ek bar keh do ki tum sirf mere ho hum zindagi bhar apka intzaar kar lenge..🥀** ', ' 🌺**मोहब्बत कभी स्पेशल लोगो से नहीं होती जिससे होती है वही स्पेशल बन जाता है।**🌺 \n\n**🥀Mohabbat kabhi special logo se nahi hoti jisse bhi hoti hai wahi special ban jate hai,.🥀**', ' 🌺**तू मेरी जान है इसमें कोई शक नहीं तेरे अलावा मुझ पर किसी और का हक़ नहीं।**🌺 \n\n**🥀Tu meri jaan hai isme koi shak nahi tere alawa mujhe par kisi aur ka hak nhi..🥀** ', ' 🌺**पहली मोहब्बत मेरी हम जान न सके, प्यार क्या होता है हम पहचान न सके, हमने उन्हें दिल में बसा लिया इस कदर कि, जब चाहा उन्हें दिल से निकाल न सके।**🌺 \n\n**🥀Pehli mohabbat meri hum jaan na sake pyar kya hota hai hum pehchan na sake humne unhe dil me basa liya is kadar ki jab chaha unhe dil se nikal na sake.🥀** ', ' 🌺**खुद नहीं जानती वो कितनी प्यारी हैं , जान है हमारी पर जान से प्यारी हैं, दूरियों के होने से कोई फर्क नहीं पड़ता वो कल भी हमारी थी और आज भी हमारी है.**🌺 \n\n**🥀khud nahi janti vo kitni pyari hai jan hai hamari par jan se jyda payari hai duriya ke hone se frak nahi pdta vo kal bhe hamari the or aaj bhe hamari hai.🥀** ', ' 🌺**चुपके से आकर इस दिल में उतर जाते हो, सांसों में मेरी खुशबु बनके बिखर जाते हो, कुछ यूँ चला है तेरे इश्क का जादू, सोते-जागते तुम ही तुम नज़र आते हो।**🌺 \n\n**🥀Chupke Se Aakar Iss Dil Mein Utar Jate Ho, Saanso Mein Meri Khushbu BanKe Bikhar Jate Ho,Kuchh Yun Chala Hai Tere Ishq Ka Jadoo, Sote-Jagte Tum Hi Tum Najar Aate Ho..🥀** ', ' 🌺**प्यार करना सिखा है नफरतो का कोई ठौर नही, बस तु ही तु है इस दिल मे दूसरा कोई और नही.**🌺 \n\n**🥀Pyar karna sikha hai naftaro ka koi thor nahi bas tu hi tu hai is dil me dusra koi aur nahi hai.🥀** ', ' 🌺**रब से आपकी खुशीयां मांगते है, दुआओं में आपकी हंसी मांगते है, सोचते है आपसे क्या मांगे,चलो आपसे उम्र भर की मोहब्बत मांगते है।**🌺\n\n**🥀Rab se apki khushiyan mangte hai duao me apki hansi mangte hai sochte hai apse kya mange chalo apse umar bhar ki mohabbat mangte hai..🥀** ', ' 🌺**काश मेरे होंठ तेरे होंठों को छू जाए देखूं जहा बस तेरा ही चेहरा नज़र आए हो जाए हमारा रिश्ता कुछ ऐसा होंठों के साथ हमारे दिल भी जुड़ जाए.**🌺\n\n**🥀kash mere hoth tere hontho ko chu jayen dekhun jaha bas teri hi chehra nazar aaye ho jayen humara rishta kuch easa hothon ke sath humare dil bhi jud jaye.🥀** ', ' 🌺**आज मुझे ये बताने की इजाज़त दे दो, आज मुझे ये शाम सजाने की इजाज़त दे दो, अपने इश्क़ मे मुझे क़ैद कर लो,आज जान तुम पर लूटाने की इजाज़त दे दो.**🌺\n\n**🥀Aaj mujhe ye batane ki izazat de do, aaj mujhe ye sham sajane ki izazat de do, apne ishq me mujhe ked kr lo aaj jaan tum par lutane ki izazat de do..🥀** ', ' 🌺**जाने लोग मोहब्बत को क्या क्या नाम देते है, हम तो तेरे नाम को ही मोहब्बत कहते है.**🌺\n\n**🥀Jane log mohabbat ko kya kya naam dete hai hum to tere naam ko hi mohabbat kehte hai..🥀** ', ' 🌺**देख के हमें वो सिर झुकाते हैं। बुला के महफिल में नजर चुराते हैं। नफरत हैं हमसे तो भी कोई बात नहीं। पर गैरो से मिल के दिल क्यों जलाते हो।**🌺\n\n**🥀Dekh Ke Hame Wo Sir Jhukate Hai Bula Ke Mahfhil Me Najar Churate Hai Nafrat Hai Hamse To Bhi Koei Bat Nhi Par Gairo Se Mil Ke Dil Kyo Jalate Ho.🥀** ', ' 🌺**तेरे बिना टूट कर बिखर जायेंगे,तुम मिल गए तो गुलशन की तरह खिल जायेंगे, तुम ना मिले तो जीते जी ही मर जायेंगे, तुम्हें जो पा लिया तो मर कर भी जी जायेंगे।**🌺\n\n**🥀Tere bina tut kar bikhar jeynge tum mil gaye to gulshan ki tarha khil jayenge tum na mile to jite ji hi mar jayenge tumhe jo pa liya to mar kar bhi ji jayenge..🥀** ', ' 🌺**सनम तेरी कसम जेसे मै जरूरी हूँ तेरी ख़ुशी के लिये, तू जरूरी है मेरी जिंदगी के लिये.**🌺\n\n**🥀Sanam teri kasam jese me zaruri hun teri khushi ke liye tu zaruri hai meri zindagi ke liye.🥀** ', ' 🌺**तुम्हारे गुस्से पर मुझे बड़ा प्यार आया हैं इस बेदर्द दुनिया में कोई तो हैं जिसने मुझे पुरे हक्क से धमकाया हैं.**🌺\n\n**🥀Tumharfe gusse par mujhe pyar aaya hai is bedard duniya me koi to hai jisne mujhe pure hakk se dhamkaya hai.🥀** ', ' 🌺**पलको से आँखो की हिफाजत होती है धडकन दिल की अमानत होती है ये रिश्ता भी बडा प्यारा होता है कभी चाहत तो कभी शिकायत होती है.**🌺\n\n**🥀Palkon se Aankho ki hifajat hoti hai dhakad dil ki Aamanat hoti hai, ye rishta bhi bada pyara hota hai, kabhi chahat to kabhi shikayat hoti hai.🥀** ', ' 🌺**मुहब्बत को जब लोग खुदा मानते हैं प्यार करने वाले को क्यों बुरा मानते हैं। जब जमाना ही पत्थर दिल हैं। फिर पत्थर से लोग क्यों दुआ मांगते है।**🌺\n\n**🥀Muhabbt Ko Hab Log Khuda Mante Hai, Payar Karne Walo Ko Kyu Bura Mante Hai,Jab Jamana Hi Patthr Dil Hai,Fhir Patthr Se Log Kyu Duaa Magte Hai.🥀** ', ' 🌺**हुआ जब इश्क़ का एहसास उन्हें आकर वो पास हमारे सारा दिन रोते रहे हम भी निकले खुदगर्ज़ इतने यारो कि ओढ़ कर कफ़न, आँखें बंद करके सोते रहे।**🌺\n\n**🥀Hua jab ishq ka ehsaas unhe akar wo pass humare sara din rate rahe, hum bhi nikale khudgarj itne yaro ki ood kar kafan ankhe band krke sote rhe.🥀** ', ' 🌺**दिल के कोने से एक आवाज़ आती हैं। हमें हर पल उनकी याद आती हैं। दिल पुछता हैं बार -बार हमसे के जितना हम याद करते हैं उन्हें क्या उन्हें भी हमारी याद आती हैं।**🌺\n\n**🥀Dil Ke Kone Se Ek Aawaj Aati Hai, Hame Har Pal Uaski Yad Aati Hai, Dil Puchhta Hai Bar Bar Hamse Ke, Jitna Ham Yad Karte Hai Uanhe, Kya Uanhe Bhi Hamari Yad Aati Hai,🥀** ', ' 🌺**कभी लफ्ज़ भूल जाऊं कभी बात भूल जाऊं, तूझे इस कदर चाहूँ कि अपनी जात भूल जाऊं, कभी उठ के तेरे पास से जो मैं चल दूँ, जाते हुए खुद को तेरे पास भूल जाऊं।**🌺\n\n**🥀Kabhi Lafz Bhool Jaaun Kabhi Baat Bhool Jaaun, Tujhe Iss Kadar Chahun Ki Apni Jaat Bhool Jaaun, Kabhi Uthh Ke Tere Paas Se Jo Main Chal Dun, Jaate Huye Khud Ko Tere Paas Bhool Jaaun..🥀** ', ' 🌺**आईना देखोगे तो मेरी याद आएगी साथ गुज़री वो मुलाकात याद आएगी पल भर क लिए वक़्त ठहर जाएगा, जब आपको मेरी कोई बात याद आएगी.**🌺\n\n**🥀Aaina dekhoge to meri yad ayegi sath guzari wo mulakat yad ayegi pal bhar ke waqt thahar jayega jab apko meri koi bat yad ayegi.🥀** ', ' 🌺**प्यार किया तो उनकी मोहब्बत नज़र आई दर्द हुआ तो पलके उनकी भर आई दो दिलों की धड़कन में एक बात नज़र आई दिल तो उनका धड़का पर आवाज़ इस दिल की आई.**🌺\n\n**🥀Pyar kiya to unki mohabbat nazar aai dard hua to palke unki bhar aai do dilon ki dhadkan me ek baat nazar aai dil to unka dhadka par awaz dil ki aai.🥀** ', ' 🌺**कई चेहरे लेकर लोग यहाँ जिया करते हैं हम तो बस एक ही चेहरे से प्यार करते हैं ना छुपाया करो तुम इस चेहरे को,क्योंकि हम इसे देख के ही जिया करते हैं.**🌺\n\n**🥀Kai chehre lekar log yahn jiya karte hai hum to bas ek hi chehre se pyar karte hai na chupaya karo tum is chehre ko kyuki hum ise dekh ke hi jiya karte hai.🥀** ', ' 🌺**सबके bf को अपनी gf से बात करके नींद आजाती है और मेरे वाले को मुझसे लड़े बिना नींद नहीं आती।**🌺\n\n**🥀Sabke bf ko apni gf se baat karke nind aajati hai aur mere wale ko mujhse lade bina nind nhi aati.🥀** ', ' 🌺**सच्चा प्यार कहा किसी के नसीब में होता है. एसा प्यार कहा इस दुनिया में किसी को नसीब होता है.**🌺\n\n**🥀Sacha pyar kaha kisi ke nasib me hota hai esa pyar kahan is duniya me kisi ko nasib hota hai.🥀** ']
ALISA_EMOJI = ['🦋🦋🦋🦋🦋', '🧚🌸🧋🍬🫖', '🥀🌷🌹🌺💐', '🌸🌿💮🌱🌵', '❤️💚💙💜🖤', '💓💕💞💗💖', '🌸💐🌺🌹🦋', '🍔🦪🍛🍲🥗', '🍎🍓🍒🍑🌶️', '🧋🥤🧋🥛🍷', '🍬🍭🧁🎂🍡', '🍨🧉🍺☕🍻', '🥪🥧🍦🍥🍚', '🫖☕🍹🍷🥛', '☕🧃🍩🍦🍙', '🍁🌾💮🍂🌿', '🌨️🌥️⛈️🌩️🌧️', '🌷🏵️🌸🌺💐', '💮🌼🌻🍀🍁', '🧟🦸🦹🧙👸', '🧅🍠🥕🌽🥦', '🐷🐹🐭🐨🐻\u200d❄️', '🦋🐇🐀🐈🐈\u200d⬛', '🌼🌳🌲🌴🌵', '🥩🍋🍐🍈🍇', '🍴🍽️🔪🍶🥃', '🕌🏰🏩⛩️🏩', '🎉🎊🎈🎂🎀', '🪴🌵🌴🌳🌲', '🎄🎋🎍🎑🎎', '🦅🦜🕊️🦤🦢', '🦤🦩🦚🦃🦆', '🐬🦭🦈🐋🐳', '🐔🐟🐠🐡🦐', '🦩🦀🦑🐙🦪', '🐦🦂🕷️🕸️🐚', '🥪🍰🥧🍨🍨', '🥬🍉🧁🧇🔮']


MD = ParseMode.MARKDOWN
TAG_PFX = ["/", "@", "#"]
TAG_POOLS = {
    "gmtag": ALISA_GM, "gntag": ALISA_GN, "tagmember": ALISA_GN,
    "hitag": ALISA_HI, "lifetag": ALISA_LIFE, "vctag": ALISA_LIFE,
    "shayari": ALISA_SH,
}
TAG_ALL = ["all", "allmention", "mentionall", "tagall"]
TAG_ADMIN = ["admintag", "adminmention", "admins", "report"]
TAG_STOPS = ["gmstop", "gnstop", "cancle", "cancel", "histop", "lifestop", "shstop",
             "shayarioff", "stopmention", "cancelmention", "offmention", "mentionoff",
             "cancelall", "tagstop", "tagoff", "alloff", "vcstop"]
TAG_ONE_EMOJI = ["🦋", "🌸", "💖", "✨", "🌹", "💫", "🍬", "🌷", "🧚", "💘"]


async def get_tag_users(chat_id: int) -> list:
    """Backup member list (assistant + recent speakers), jab bot list na de paye."""
    found: Dict[int, object] = {}
    if assistant_ready():
        try:
            if not await assistant_in_chat(chat_id):
                await join_assistant(chat_id)
            async for mem in assistant.get_chat_members(chat_id):
                u = mem.user
                if u and not u.is_bot and not getattr(u, "is_deleted", False):
                    found.setdefault(u.id, u)
        except Exception as e:
            log.warning("assistant members fetch fail: %s", e)
    for uid, u in seen_users.get(chat_id, {}).items():
        found.setdefault(uid, u)
    return list(found.values())


def _md_clean(text: str) -> str:
    return re.sub(r'([_*()~`>#+\-=|{}.!\[\]])', r'\\\1', text or "")


def _mdlink(u, label: str = None) -> str:
    name = label or re.sub(r"[\[\]()`*_~|\\]", "", u.first_name or "").strip()[:30] or "User"
    return f"[{name}](tg://user?id={u.id})"


def _md2html(text: str) -> str:
    """Markdown (**bold**) ko Bot API HTML me badalta hai (fallback ke liye)."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc(text or ""), flags=re.S)


def _mdname(u) -> str:
    return re.sub(r"[\[\]()`*_~|\\]", "", u.first_name or "").strip()[:30] or "User"


async def _send_pair(chat_id: int, md: str, html: str, replied=None):
    """Pehle pyrogram (Markdown); mention fail ho to Bot API (HTML) se bhejta hai."""
    for _ in range(2):
        try:
            if replied:
                return await replied.reply_text(md, parse_mode=MD, disable_web_page_preview=True)
            return await bot.send_message(chat_id, md, parse_mode=MD, disable_web_page_preview=True)
        except FloodWait as e:
            await asyncio.sleep(e.value + 2)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("tag md send fail (%s), Bot API try", type(e).__name__)
            break
    payload = {"chat_id": chat_id, "text": html, "parse_mode": "HTML",
               "link_preview_options": NOPREVIEW}
    if replied:
        payload["reply_parameters"] = {"message_id": replied.id, "allow_sending_without_reply": True}
    for _ in range(3):
        try:
            return await bapi("sendMessage", **payload)
        except RuntimeError as e:
            mt = re.search(r"retry after (\d+)", str(e))
            if mt:
                await asyncio.sleep(int(mt.group(1)) + 2)
                continue
            log.warning("tag Bot API send fail: %s", e)
            return None
    return None


async def _members(chat_id: int, admins: bool = False):
    """Members stream (bot se). Fail ho to assistant / recent speakers se."""
    try:
        kw = {"filter": ChatMembersFilter.ADMINISTRATORS} if admins else {}
        got = False
        async for mem in bot.get_chat_members(chat_id, **kw):
            u = mem.user
            if not u or u.is_bot or getattr(u, "is_deleted", False):
                continue
            got = True
            yield u
        if got or admins:
            return
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.warning("bot members fetch fail: %s", e)
    for u in await get_tag_users(chat_id):
        yield u


def _tag_done(chat_id: int):
    if tag_tasks.get(chat_id) is asyncio.current_task():
        tag_tasks.pop(chat_id, None)


async def _tag_single(chat_id: int, pool: list, replied):
    """Ek message me ek member, 4 sec gap (gmtag / gntag / hitag / lifetag / shayari)."""
    try:
        async for u in _members(chat_id):
            name = _mdname(u)
            if replied:
                em = random.choice(TAG_ONE_EMOJI)
                md = f"[{em}](tg://user?id={u.id})"
                html = f'<a href="tg://user?id={u.id}">{em}</a>'
            else:
                msg = random.choice(pool)
                md = f"[{name}](tg://user?id={u.id}) {msg}"
                html = f'<a href="tg://user?id={u.id}">{esc(name)}</a> {_md2html(msg)}'
            await _send_pair(chat_id, md, html, replied)
            await asyncio.sleep(4)
    except asyncio.CancelledError:
        pass
    except Exception as e:
        await report_error(chat_id, e, "tag")
    finally:
        _tag_done(chat_id)


STOP_LINE = "Use /alloff to stop"
HEART_FIRE = "\u2764\ufe0f\u200d\U0001F525"  # heart on fire emoji


async def _total_count(chat_id: int, admins: bool):
    """Group ke asli total members (bots / deleted bhi gine jaate hain). Fail ho to None."""
    try:
        if admins:
            n = 0
            async for _ in bot.get_chat_members(chat_id, filter=ChatMembersFilter.ADMINISTRATORS):
                n += 1
            return n
        return await bot.get_chat_members_count(chat_id)
    except Exception as e:
        log.warning("member count fail: %s", e)
        return None


async def _tag_batches(chat_id: int, admins: bool, text, replied):
    """5 members per message, har naam alag line me (⊚ naam), neeche spoiler me stop line."""
    total = tagged = 0
    try:
        members = [u async for u in _members(chat_id, admins)]
        real_total = await _total_count(chat_id, admins)  # group ke asli members
        total = max(real_total or 0, len(members))

        async def flush(batch):
            md_lines = "\n\n".join(f"⊚ [{_mdname(u)}](tg://user?id={u.id})" for u in batch)
            html_lines = "\n\n".join(f'⊚ <a href="tg://user?id={u.id}">{esc(_mdname(u))}</a>' for u in batch)
            md = f"{md_lines}\n\n||{STOP_LINE}||"
            html = f"{html_lines}\n\n<tg-spoiler>{STOP_LINE}</tg-spoiler>"
            if not replied and text:
                md = f"{text}\n\n{md}"
                html = f"{esc(text.replace(chr(92), ''))}\n\n{html}"
            return await _send_pair(chat_id, md, html, replied)

        for i in range(0, len(members), 5):
            batch = members[i:i + 5]
            if await flush(batch):  # sirf wahi gine jo sach me send hue
                tagged += len(batch)
            await asyncio.sleep(2)
        who = "ᴀᴅᴍɪɴ" if admins else "ᴍᴇᴍʙᴇʀ"
        await bot.send_message(
            chat_id,
            f"✅ 🌟 <b>{'ᴀᴅᴍɪɴ ' if admins else ''}ᴛᴀɢɢɪɴɢ ᴄᴏᴍᴘʟᴇᴛᴇᴅ!</b>\n\n"
            f"{HEART_FIRE} <b>ᴛᴏᴛᴀʟ {who}s :</b> <code>{total}</code>\n"
            f"{HEART_FIRE} <b>ᴛᴀɢɢᴇᴅ {who}s :</b> <code>{tagged}</code>",
        )
    except asyncio.CancelledError:
        pass
    except Exception as e:
        await report_error(chat_id, e, "tag")
    finally:
        _tag_done(chat_id)


async def _tag_utag(chat_id: int, text, replied):
    """utag: 5 members per message, 2 sec gap."""
    try:
        batch = []

        async def flush():
            md = " ".join(f"[{_mdname(u)}](tg://user?id={u.id})" for u in batch)
            html = " ".join(f'<a href="tg://user?id={u.id}">{esc(_mdname(u))}</a>' for u in batch)
            if not replied:
                md = f"{md}\n\n{text}"
                html = f"{html}\n\n{esc(text)}"
            await _send_pair(chat_id, md, html, replied)

        async for u in _members(chat_id):
            batch.append(u)
            if len(batch) == 5:
                await flush()
                batch = []
                await asyncio.sleep(2)
        if batch:
            await flush()
    except asyncio.CancelledError:
        pass
    except Exception as e:
        await report_error(chat_id, e, "tag")
    finally:
        _tag_done(chat_id)


async def _tag_guard(m: Message) -> bool:
    if not m.from_user or not await check_m(m):
        await m.reply_text("🚫 <b>ʏᴏᴜ ᴀʀᴇ ɴᴏᴛ ᴀᴅᴍɪɴ ʙᴀʙʏ, ᴏɴʟʏ ᴀᴅᴍɪɴs ᴄᴀɴ ᴛᴀɢ ᴍᴇᴍʙᴇʀs</b>")
        return False
    cur = tag_tasks.get(m.chat.id)
    if cur and not cur.done():
        await m.reply_text("⚠️ <b>ᴘʟᴇᴀsᴇ sᴛᴏᴘ ᴄᴜʀʀᴇɴᴛ ᴘʀᴏᴄᴇss ғɪʀsᴛ...</b>")
        return False
    return True


def _tag_start(chat_id: int, coro):
    tag_tasks[chat_id] = asyncio.create_task(coro)


@bot.on_message(filters.command(list(TAG_POOLS), prefixes=TAG_PFX) & filters.group)
async def tag_single_cmd(_, m: Message):
    if not await _tag_guard(m):
        return
    pool = TAG_POOLS[m.command[0].lower()]
    _tag_start(m.chat.id, _tag_single(m.chat.id, pool, m.reply_to_message))


@bot.on_message(filters.command(TAG_ALL + TAG_ADMIN, prefixes=["/", "@"]) & filters.group)
async def tag_batches_cmd(_, m: Message):
    admins = m.command[0].lower() in TAG_ADMIN
    if not await _tag_guard(m):
        return
    replied = m.reply_to_message
    if len(m.command) < 2 and not replied:
        what, ex = ("ᴀᴅᴍɪɴs", "@admins Hi Friends") if admins else ("ᴀʟʟ", "@all Hi Friends")
        return await m.reply_text(f"👑 <b>ɢɪᴠᴇ sᴏᴍᴇ ᴛᴇxᴛ ᴛᴏ ᴛᴀɢ {what}, ʟɪᴋᴇ:</b> <code>{ex}</code>")
    text = None if replied else _md_clean(m.text.split(None, 1)[1])
    _tag_start(m.chat.id, _tag_batches(m.chat.id, admins, text, replied))


@bot.on_message(filters.command("utag", prefixes=["/"]) & filters.group)
async def utag_cmd(_, m: Message):
    if not await _tag_guard(m):
        return
    text = m.text.split(None, 1)[1] if len(m.command) > 1 else None
    replied = m.reply_to_message
    if text and replied:
        return await m.reply_text("__Give me one argument!__", parse_mode=MD)
    if not text and not replied:
        return await m.reply_text("__Reply to a message or give me some text to mention others!__", parse_mode=MD)
    _tag_start(m.chat.id, _tag_utag(m.chat.id, text, replied))


@bot.on_message(filters.command("atag", prefixes=["/"]) & filters.group)
async def atag_cmd(_, m: Message):
    if not m.from_user or not await check_m(m):
        return await m.reply_text("❌ Only admins can use this command.")
    names = []
    try:
        async for u in _members(m.chat.id, admins=True):
            names.append(_mdlink(u))
    except Exception:
        return await m.reply_text("__Failed to fetch participants!__", parse_mode=MD)
    if not names:
        return await m.reply_text("__No admins found in this group or channel!__", parse_mode=MD)
    head = ", ".join(names)
    if len(m.command) > 1:
        await m.reply_text(f"{head}\n\n{m.text.split(None, 1)[1]}", parse_mode=MD, disable_web_page_preview=True)
    elif m.reply_to_message:
        await m.reply_to_message.reply_text(head, parse_mode=MD, disable_web_page_preview=True)
    else:
        await m.reply_text(head, parse_mode=MD, disable_web_page_preview=True)


@bot.on_message(filters.command(TAG_STOPS, prefixes=TAG_PFX) & filters.group)
async def tag_stop_cmd(_, m: Message):
    if not m.from_user or not await check_m(m):
        return await m.reply_text("🚫 <b>ᴏɴʟʏ ᴀᴅᴍɪɴs ᴄᴀɴ ᴜsᴇ ᴛʜɪs ᴄᴏᴍᴍᴀɴᴅ</b>")
    t = tag_tasks.pop(m.chat.id, None)
    if t and not t.done():
        t.cancel()
        return await m.reply_text("✅ <b>ᴛᴀɢɢɪɴɢ ᴘʀᴏᴄᴇss sᴜᴄᴄᴇssғᴜʟʟʏ sᴛᴏᴘᴘᴇᴅ!</b>")
    await m.reply_text("⚠️ <b>ɴᴏ ᴛᴀɢɢɪɴɢ ᴘʀᴏᴄᴇss ɪs ᴄᴜʀʀᴇɴᴛʟʏ ʀᴜɴɴɪɴɢ!</b>")


# ───────────────────────── EXTRA TOOLS / FUN ─────────────────────────
def _http(url: str, timeout: int = 15) -> str:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


@bot.on_message(filters.command("id"))
async def id_cmd(_, m: Message):
    lines = []
    if m.from_user:
        lines.append(f"<b>ʏᴏᴜʀ ɪᴅ :</b> <code>{m.from_user.id}</code>")
    lines += [f"<b>ᴄʜᴀᴛ ɪᴅ :</b> <code>{m.chat.id}</code>",
              f"<b>ᴍᴇssᴀɢᴇ ɪᴅ :</b> <code>{m.id}</code>"]
    r = m.reply_to_message
    if r and r.from_user:
        lines.append(f"<b>ʀᴇᴘʟɪᴇᴅ ᴜsᴇʀ ɪᴅ :</b> <code>{r.from_user.id}</code>")
    await m.reply_text(qt("\n".join(lines)))


@bot.on_message(filters.command("info"))
async def info_cmd(_, m: Message):
    try:
        u = await get_target_user(m) or m.from_user
        if not u:
            return
        uname = f"@{u.username}" if u.username else "ɴᴏɴᴇ"
        await m.reply_text(qt(
            "<b>👤 ᴜsᴇʀ ɪɴғᴏ</b>\n\n"
            f"<b>ɪᴅ :</b> <code>{u.id}</code>\n"
            f"<b>ɴᴀᴍᴇ :</b> {mention(u)}\n"
            f"<b>ᴜsᴇʀɴᴀᴍᴇ :</b> {esc(uname)}\n"
            f"<b>ʙᴏᴛ :</b> {'ʏᴇs' if u.is_bot else 'ɴᴏ'}"
        ))
    except Exception as e:
        await report_error(m.chat.id, e, "info")


@bot.on_message(filters.command("weather"))
async def weather_cmd(_, m: Message):
    city = " ".join(m.command[1:])
    if not city:
        return await m.reply_text("<b>ᴜsᴀɢᴇ :</b> /weather city name")
    try:
        j = json.loads(await run(_http, "https://wttr.in/" + quote(city) + "?format=j1"))
        c = j["current_condition"][0]
        area = j["nearest_area"][0]
        place = f"{area['areaName'][0]['value']}, {area['country'][0]['value']}"
        await m.reply_text(qt(
            f"🌦 <b>ᴡᴇᴀᴛʜᴇʀ ɪɴ {esc(place)}</b>\n\n"
            f"<b>ᴄᴏɴᴅɪᴛɪᴏɴ :</b> {esc(c['weatherDesc'][0]['value'])}\n"
            f"<b>ᴛᴇᴍᴘ :</b> {c['temp_C']}°C (ғᴇᴇʟs {c['FeelsLikeC']}°C)\n"
            f"<b>ʜᴜᴍɪᴅɪᴛʏ :</b> {c['humidity']}%\n"
            f"<b>ᴡɪɴᴅ :</b> {c['windspeedKmph']} km/h"
        ))
    except Exception as e:
        await report_error(m.chat.id, e, "weather")


@bot.on_message(filters.command(["tr", "translate"]))
async def tr_cmd(_, m: Message):
    args = m.command[1:]
    r = m.reply_to_message
    lang, text = "en", ""
    if r and (r.text or r.caption):
        text = r.text or r.caption
        if args:
            lang = args[0]
    elif len(args) >= 2:
        lang, text = args[0], " ".join(args[1:])
    if not text:
        return await m.reply_text("<b>ᴜsᴀɢᴇ :</b> /tr hi hello world — ᴏʀ ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴍᴇssᴀɢᴇ ᴡɪᴛʜ /tr hi")
    try:
        url = ("https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl="
               + quote(lang) + "&dt=t&q=" + quote(text))
        j = json.loads(await run(_http, url))
        out = "".join(part[0] for part in j[0] if part and part[0])
        await m.reply_text(qt(f"🌐 <b>ᴛʀᴀɴsʟᴀᴛᴇᴅ</b> ({esc(str(j[2]))} → {esc(lang)})\n\n{esc(out)}"))
    except Exception as e:
        await report_error(m.chat.id, e, "tr")


@bot.on_message(filters.command("tts"))
async def tts_cmd(_, m: Message):
    args = m.command[1:]
    r = m.reply_to_message
    lang = "en"
    if args and len(args[0]) == 2 and (len(args) > 1 or (r and (r.text or r.caption))):
        lang, args = args[0], args[1:]
    text = " ".join(args) or ((r.text or r.caption) if r else "")
    if not text:
        return await m.reply_text("<b>ᴜsᴀɢᴇ :</b> /tts hello — ᴏʀ /tts hi नमस्ते")
    path = os.path.join(DATA_DIR, f"tts_{m.id}.mp3")
    try:
        def _mk():
            from gtts import gTTS
            gTTS(text=text[:500], lang=lang).save(path)
        await run(_mk)
        await m.reply_voice(path)
    except Exception as e:
        await report_error(m.chat.id, e, "tts")
    finally:
        if os.path.exists(path):
            os.remove(path)


@bot.on_message(filters.command("qr"))
async def qr_cmd(_, m: Message):
    text = " ".join(m.command[1:]) or ((m.reply_to_message.text or "") if m.reply_to_message else "")
    if not text:
        return await m.reply_text("<b>ᴜsᴀɢᴇ :</b> /qr text or link")
    try:
        await m.reply_photo("https://api.qrserver.com/v1/create-qr-code/?size=500x500&data=" + quote(text),
                            caption="✅ ǫʀ ᴄᴏᴅᴇ ʀᴇᴀᴅʏ")
    except Exception as e:
        await report_error(m.chat.id, e, "qr")


@bot.on_message(filters.command(["password", "pass"]))
async def password_cmd(_, m: Message):
    n = 12
    if len(m.command) > 1 and m.command[1].isdigit():
        n = max(6, min(int(m.command[1]), 64))
    chars = string.ascii_letters + string.digits + "!@#$%^&*"
    pw = "".join(random.SystemRandom().choice(chars) for _ in range(n))
    await m.reply_text(f"🔐 <b>ʏᴏᴜʀ ᴘᴀssᴡᴏʀᴅ :</b> <code>{esc(pw)}</code>")


_CALC_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
             ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod,
             ast.FloorDiv: operator.floordiv, ast.USub: operator.neg, ast.UAdd: operator.pos}


def _calc_eval(n):
    if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
        return n.value
    if isinstance(n, ast.BinOp) and type(n.op) in _CALC_OPS:
        a, b = _calc_eval(n.left), _calc_eval(n.right)
        if isinstance(n.op, ast.Pow) and abs(b) > 100:
            raise ValueError("power too large")
        return _CALC_OPS[type(n.op)](a, b)
    if isinstance(n, ast.UnaryOp) and type(n.op) in _CALC_OPS:
        return _CALC_OPS[type(n.op)](_calc_eval(n.operand))
    raise ValueError("unsupported expression")


@bot.on_message(filters.command(["calc", "math"]))
async def calc_cmd(_, m: Message):
    expr = " ".join(m.command[1:])
    if not expr:
        return await m.reply_text("<b>ᴜsᴀɢᴇ :</b> /calc 2+2*5")
    try:
        res = _calc_eval(ast.parse(expr, mode="eval").body)
        await m.reply_text(f"🧮 <code>{esc(expr)}</code> = <b>{res}</b>")
    except ZeroDivisionError:
        await m.reply_text("⚠️ ᴄᴀɴ'ᴛ ᴅɪᴠɪᴅᴇ ʙʏ ᴢᴇʀᴏ.")
    except Exception:
        await m.reply_text("⚠️ ɪɴᴠᴀʟɪᴅ ᴇxᴘʀᴇssɪᴏɴ.")


@bot.on_message(filters.command("github"))
async def github_cmd(_, m: Message):
    if len(m.command) < 2:
        return await m.reply_text("<b>ᴜsᴀɢᴇ :</b> /github username")
    try:
        j = json.loads(await run(_http, "https://api.github.com/users/" + quote(m.command[1])))
        cap = qt(
            f"<b>🐙 {esc(j.get('name') or j['login'])}</b> (@{esc(j['login'])})\n\n"
            f"<b>ʙɪᴏ :</b> {esc(j.get('bio') or '—')}\n"
            f"<b>ʀᴇᴘᴏs :</b> {j['public_repos']}  |  <b>ғᴏʟʟᴏᴡᴇʀs :</b> {j['followers']}  |  "
            f"<b>ғᴏʟʟᴏᴡɪɴɢ :</b> {j['following']}\n"
            f'<a href="{j["html_url"]}">ᴘʀᴏғɪʟᴇ ʟɪɴᴋ</a>'
        )
        try:
            await m.reply_photo(j["avatar_url"], caption=cap)
        except Exception:
            await m.reply_text(cap, disable_web_page_preview=True)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return await m.reply_text("⚠️ ɢɪᴛʜᴜʙ ᴜsᴇʀ ɴᴏᴛ ғᴏᴜɴᴅ.")
        await report_error(m.chat.id, e, "github")
    except Exception as e:
        await report_error(m.chat.id, e, "github")


def _yt_search(q: str) -> list:
    with YoutubeDL(_ydl_opts(extract_flat=True)) as y:
        return (y.extract_info(f"ytsearch5:{q}", download=False) or {}).get("entries") or []


@bot.on_message(filters.command("search"))
async def search_cmd(_, m: Message):
    q = " ".join(m.command[1:])
    if not q:
        return await m.reply_text("<b>ᴜsᴀɢᴇ :</b> /search song name")
    try:
        res = await run(_yt_search, q)
        if not res:
            return await m.reply_text("⚠️ ɴᴏ ʀᴇsᴜʟᴛs ғᴏᴜɴᴅ.")
        lines = []
        for i, r in enumerate(res, 1):
            lines.append(f'{mono(i)}. <a href="https://youtu.be/{r["id"]}">{esc(r.get("title") or r["id"])}</a>'
                         f" ({fmt_duration(r.get('duration'))})")
        await m.reply_text(qt("🔎 <b>sᴇᴀʀᴄʜ ʀᴇsᴜʟᴛs</b>\n\n" + "\n".join(lines)), disable_web_page_preview=True)
    except Exception as e:
        await report_error(m.chat.id, e, "search")


# ---- SUDO MANAGEMENT ----
@bot.on_message(filters.command(["addsudo", "delsudo", "rmsudo"]) & filters.user(OWNER_ID))
async def sudo_cmd(_, m: Message):
    user = await get_target_user(m)
    if not user:
        return await m.reply_text("<b>ᴜsᴀɢᴇ :</b> /addsudo [username/id] ᴏʀ ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴜsᴇʀ")
    add = m.command[0].lower() == "addsudo"
    if add:
        if user.id in SUDO:
            return await m.reply_text(f"» {mention(user)} ɪs ᴀʟʀᴇᴀᴅʏ ɪɴ sᴜᴅᴏ ᴜsᴇʀs ʟɪsᴛ.")
        SUDO.add(user.id)
        store.sudo_users.add(user.id)
        store.save()
        return await m.reply_text(f"✅ ᴀᴅᴅᴇᴅ {mention(user)} ᴛᴏ sᴜᴅᴏ ᴜsᴇʀs ʟɪsᴛ.")
    if user.id not in store.sudo_users:
        return await m.reply_text(f"» {mention(user)} ɪs ɴᴏᴛ ɪɴ sᴜᴅᴏ ᴜsᴇʀs ʟɪsᴛ.")
    SUDO.discard(user.id)
    store.sudo_users.discard(user.id)
    store.save()
    await m.reply_text(f"✖️ ʀᴇᴍᴏᴠᴇᴅ {mention(user)} ғʀᴏᴍ sᴜᴅᴏ ᴜsᴇʀs ʟɪsᴛ.")


@bot.on_message(filters.command("sudolist") & SUDO_F)
async def sudolist_cmd(_, m: Message):
    text = f"<u><b>🥀 ᴏᴡɴᴇʀ :</b></u>\n• <a href=\"tg://user?id={OWNER_ID}\">{OWNER_ID}</a>\n"
    others = [u for u in SUDO if u != OWNER_ID]
    if others:
        text += "\n<u><b>✨ sᴜᴅᴏ ᴜsᴇʀs :</b></u>\n" + "\n".join(
            f'• <a href="tg://user?id={u}">{u}</a>' for u in others)
    else:
        text += "\n» ɴᴏ sᴜᴅᴏ ᴜsᴇʀs ғᴏᴜɴᴅ."
    await m.reply_text(qt(text))


@bot.on_message(filters.command(["activevc", "activevoice", "vc"]) & SUDO_F)
async def activevc_cmd(_, m: Message):
    if not queues:
        return await m.reply_text("⚠️ ɴᴏ ᴀᴄᴛɪᴠᴇ ᴠᴏɪᴄᴇ ᴄʜᴀᴛs.")
    lines = [f"{mono(i)}. <code>{cid}</code> — {esc(q[0]['title'][:40])}" for i, (cid, q) in enumerate(queues.items(), 1) if q]
    await m.reply_text(qt(f"🎧 <b>ᴀᴄᴛɪᴠᴇ ᴠᴏɪᴄᴇ ᴄʜᴀᴛs :</b> {mono(len(lines))}\n\n" + "\n".join(lines)))


# ───────────────────────── AUTOPLAY ─────────────────────────
_ap_hist: Dict[int, list] = defaultdict(list)    # chat -> recent video ids
_ap_titles: Dict[int, list] = defaultdict(list)  # chat -> recent titles (same song dobara na aaye)
autoplay_ready: Dict[int, dict] = {}             # chat -> {"seed": vid, "track": next track} (pehle se tayyar)
last_played: Dict[int, dict] = {}                # chat -> last gaana (idle me autoplay shuru karne ke liye)
_ap_busy: set = set()
AP_HISTORY_LIMIT = 300                           # itne gaane yaad: dobara nahi aayenge
AP_TITLES_LIMIT = 80
AP_RECENT_N = 40                                 # haal ke itne gaane kabhi repeat nahi
AP_MIN_DUR, AP_MAX_DUR = 60, 900                 # 1 min se 15 min (mashup/hour-long mix nahi)
_ap_anchor: Dict[int, list] = defaultdict(list)  # chat -> user ke khud play kiye gaane (autoplay inhi se related chunta hai)
_YT11 = re.compile(r"^[A-Za-z0-9_-]{11}$")
_BAD_TITLES = ("[private video]", "[deleted video]")
_NOISE = re.compile(
    r"\b(official|videos?|music|lyrics?|lyrical|audio|songs?|full|hd|4k|hq|remix|remastered|version|"
    r"feat|ft|prod|produced|new|latest|visualizer|status|reprise|cover|slowed|reverb|8d|nightcore|"
    r"sped|speed|lofi|lo|fi|loop|bass|boosted|instrumental|karaoke|acoustic|live|reel|shorts|"
    r"whatsapp|original|ost|soundtrack|movie|film|from|the|a|an|of|by|and|with|up)\b")
_BAD_WORDS = re.compile(
    r"(jukebox|non ?stop|mashup|full album|podcast|interview|reaction|trailer|teaser|dialogue|"
    r"scene|episode|\b\d+ ?(hours?|hrs?)\b|best of|top ?\d+|playlist|mix 20|compilation|1 hour|10 hour)", re.I)


def autoplay_on(target: int) -> bool:
    return target in store.autoplay_chats or notify.get(target, target) in store.autoplay_chats


def _norm_title(t: str) -> str:
    t = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", (t or "").lower())
    t = _NOISE.sub(" ", t)
    t = re.sub(r"[^\w ]+|_", " ", t)  # har script ke letters rakho (pehle sirf English/Hindi the)
    return re.sub(r"\s+", " ", t).strip()


def _same_song(a: str, b: str, strict: bool = False) -> bool:
    """Do titles ek hi gaane ke versions / alag uploads hain? (slowed, lyrics, official, audio... sab ek)"""
    na, nb = _norm_title(a), _norm_title(b)
    if not na or not nb:
        return False
    ta, tb = set(na.split()), set(nb.split())
    if na == nb or ta == tb:
        return True
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(small) >= 2 and small <= big:  # ek title doosre me poora (artist/extra words ke saath)
        return True
    if len(small) == 1 and small <= big and len(next(iter(small))) >= 5:
        return True
    if len(ta | tb) and len(ta & tb) / len(ta | tb) >= 0.6:
        return True
    if min(len(na), len(nb)) >= 8 and (na in nb or nb in na):
        return True
    if strict and difflib.SequenceMatcher(None, na, nb).ratio() >= 0.85:
        return True
    return False


# ── language / type: user jaise gaane sunta hai (Hindi/Punjabi, English, ...) wahi aaye ──
_HI_WORDS = frozenset("""tum tera teri tere mera meri mere tujhe mujhe tumhe hum dil ishq ishqa pyaar pyar mohabbat
jaan jaana zindagi aankhon aankhen raat baarish barish bewafa bewafai kabhi kaise kaisa kyun kya kaun mein hai hain
nahi nahin woh yeh liye aaj phir sanam sajna sajan saajan mahi mahiya yaar yaara dost dosti judaai tanha sapna sapne
khwab dua rab rabba khuda saathiya sathiya humsafar pal lamhe waqt safar zaroori ijazat bekhayali tareef ghar mitti
desi punjabi hindi bollywood haryanvi bhojpuri tujh tujhse tumse humse hamesha dekha dekho chalo bhula bhoola
aana aaja aaya dilbar dilruba janam meherbani mehfil mohabbatein barsaat sawan zara bas bhi""".split())
_HI_ARTISTS = ("arijit", "atif", "jubin", "neha kakkar", "shreya ghoshal", "sonu nigam", "badshah", "honey singh",
               "diljit", "dosanjh", "ap dhillon", "sidhu", "moose wala", "aujla", "afusic", "talha anjum",
               "ali soomro", "mohit chauhan", "armaan malik", "darshan raval", "b praak", "jass manak",
               "guru randhawa", "tulsi kumar", "vishal mishra", "pritam", "a r rahman", "ar rahman",
               "amit trivedi", "kumar sanu", "udit narayan", "alka yagnik", "lata mangeshkar", "kishore kumar",
               "mohammad rafi", "nusrat", "rahat fateh", "t-series", "t series", "tseries", "zee music",
               "saregama", "sony music india", "tips official", "speed records", "white hill")
_EN_WORDS = frozenset("""the you your love my me i we they baby girl boy night heart never forever feel like just
dont don't cant can't all with this that are is be it to in on for not no one time life world know got want need say
make back down again cry fire rain dance tonight somebody nobody without about because every think better""".split())
_EN_ARTISTS = ("ed sheeran", "the weeknd", "justin bieber", "taylor swift", "billie eilish", "ariana grande",
               "dua lipa", "imagine dragons", "maroon 5", "coldplay", "alan walker", "chainsmokers", "bruno mars",
               "adele", "shawn mendes", "post malone", "selena gomez", "katy perry", "rihanna", "eminem", "drake",
               "charlie puth", "onerepublic", "linkin park", "camila cabello", "harry styles", "sam smith",
               "david guetta", "calvin harris", "marshmello", "zayn", "lewis capaldi", "doja cat", "olivia rodrigo",
               "travis scott", "kanye", "sia", "lady gaga", "beyonce", "bts", "blackpink", "vevo", "nf", "juice wrld",
               "kygo", "avicii", "martin garrix", "tones and i", "lil nas x", "ellie goulding", "james arthur")
_HI_STYLE = re.compile(r"\b(lyrical|video song|full video|full song|bollywood|hindi|punjabi|haryanvi|bhojpuri|"
                       r"from ['\"\u201c]|t-?series)\b")
_NONLATIN = re.compile(r"[\u0600-\u06ff\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff\u0e00-\u0e7f]")


def _title_lang(title: str) -> str:
    """'hi' (Hindi/Punjabi/Urdu-roman/Devanagari) | 'en' | 'other' | '?' (pata nahi)."""
    t = title or ""
    if re.search(r"[\u0900-\u097f\u0a00-\u0a7f]", t):
        return "hi"
    if _NONLATIN.search(t):
        return "other"
    low = t.lower()
    words = re.findall(r"[a-z']+", low)
    hi = sum(1 for w in words if w in _HI_WORDS) + sum(2 for a in _HI_ARTISTS if a in low)
    hi += len(_HI_STYLE.findall(low))  # "lyrical", "video song", "from 'movie'", ...
    en = sum(1 for w in words if w in _EN_WORDS) + sum(2 for a in _EN_ARTISTS if re.search(r"\b" + re.escape(a) + r"\b", low))
    if hi and hi >= en:
        return "hi"
    if en >= 2 and not hi:
        return "en"
    return "?"


def _ap_profile(target: int):
    """User ke haal ke gaano ki language: 'hi' / 'en' / 'other' / None (pata nahi)."""
    langs = [_title_lang(a["title"]) for a in _ap_anchor[target][-5:]]
    known = [l for l in langs if l in ("hi", "en", "other")]
    if not known:
        return None
    best = max(set(known), key=lambda l: (known.count(l), len(known) - known[::-1].index(l)))
    return best


def _ap_note_user(target: int, track: dict):
    """User ne khud jo gaana chalaya wo 'anchor' (autoplay inhi se related gaane chunta hai)."""
    if str(track.get("by", "")).startswith("ᴀᴜᴛᴏᴘʟᴀʏ"):
        return
    vid, title = track.get("vid"), (track.get("title") or "").strip()
    if not (vid and _YT11.match(str(vid)) and title):
        return
    an = _ap_anchor[target]
    an[:] = [a for a in an if a["vid"] != vid]
    an.append({"vid": vid, "title": title})
    del an[:-6]


_GENERIC = frozenset("""tum tera mera teri meri tere mere hai hain hi ho tu mai main mein se ko ka ki ke ye woh yeh
dil ishq love you me my aur kya kuch bas phir aaj kal sad best top hits hindi english punjabi mix pal na ni nu da di de
tujhe mujhe hum humein aaja aana jaana jaan yaar yara pyar pyaar zindagi mohabbat sanam""".split())


def _sig_tokens(title: str, common=frozenset()) -> set:
    """Gaane ke khaas shabd (artist/common shabd nikaal ke)."""
    return {w for w in _norm_title(title).split() if len(w) >= 3 and w not in _GENERIC and w not in common}


def _ap_context(titles: list) -> dict:
    """Haal ke titles ke token sets. Jo shabd 3+ titles me hain (artist/label) unhe overlap me nahi gino."""
    recent = titles[-80:]
    sets = [set(_norm_title(t).split()) for t in recent]
    cnt = {}
    for st in sets:
        for w in st:
            cnt[w] = cnt.get(w, 0) + 1
    common = frozenset(w for w, c in cnt.items() if c >= 3)
    toks = [_sig_tokens(t, common) for t in recent]
    return {"common": common, "toks": toks}


def _overlaps(title: str, ctx: dict, level: int) -> bool:
    """level 0: haal ke 40 titles se koi bhi khaas shabd milta ho -> reject.
    level 1: 80 titles me se kisi ek ke saath 2+ khaas shabd milte ho -> reject. level 2: koi check nahi."""
    if level >= 2 or not ctx:
        return False
    mine = _sig_tokens(title, ctx["common"])
    if not mine:
        return False
    toks = ctx["toks"]
    if level == 0:
        pool = set().union(*toks[-40:]) if toks else set()
        return bool(mine & pool)
    return any(len(mine & t) >= 2 for t in toks)


def _artist_of(title: str) -> str:
    t = re.sub(r"[\(\[].*?[\)\]]", " ", title or "")
    for sep in (" - ", " – ", " | ", " : "):
        if sep in t:
            left = t.split(sep)[0].strip()
            if 2 <= len(left) <= 40:
                return left
    return ""


def _ap_remember(target: int, vid, title: str = ""):
    if vid:
        h = _ap_hist[target]
        if vid in h:
            h.remove(vid)
        h.append(vid)
        del h[:-AP_HISTORY_LIMIT]
    if title:
        tl = _ap_titles[target]
        if title in tl:
            tl.remove(title)
        tl.append(title)
        del tl[:-AP_TITLES_LIMIT]


_YT_KEY = "AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8"  # YouTube web ki public key
_YT_CLIENT = {"clientName": "WEB", "clientVersion": "2.20240730.01.00", "hl": "en", "gl": "US"}


def _innertube(endpoint: str, payload: dict) -> dict:
    """YouTube ka apna web API (cookies ki zaroorat nahi), yt-dlp block ho tab bhi chalta hai."""
    body = json.dumps({"context": {"client": _YT_CLIENT}, **payload}).encode()
    req = urllib.request.Request(
        f"https://www.youtube.com/youtubei/v1/{endpoint}?key={_YT_KEY}&prettyPrint=false",
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": UA["User-Agent"],
                 "Origin": "https://www.youtube.com", "X-Youtube-Client-Name": "1",
                 "X-Youtube-Client-Version": _YT_CLIENT["clientVersion"]})
    with urllib.request.urlopen(req, timeout=12) as r:
        return json.loads(r.read())


def _yt_text(x) -> str:
    if not x:
        return ""
    if x.get("simpleText"):
        return x["simpleText"]
    return "".join(r.get("text", "") for r in x.get("runs", []))


def _yt_secs(txt: str):
    try:
        sec = 0
        for p in txt.split(":"):
            sec = sec * 60 + int(p)
        return sec
    except Exception:
        return None


def _yt_next_mix(vid: str, limit: int = 25) -> list:
    """Seed video ka YouTube Mix (jo YouTube 'up next' me dikhata hai)."""
    data = _innertube("next", {"videoId": vid, "playlistId": f"RD{vid}"})
    watch = (data.get("contents") or {}).get("twoColumnWatchNextResults") or {}
    out = []
    for it in ((watch.get("playlist") or {}).get("playlist") or {}).get("contents") or []:
        r = it.get("playlistPanelVideoRenderer")
        if r and r.get("videoId"):
            out.append({"id": r["videoId"], "title": _yt_text(r.get("title")),
                        "duration": _yt_secs(_yt_text(r.get("lengthText")))})
    if not out:  # mix na mile to related videos
        res = ((watch.get("secondaryResults") or {}).get("secondaryResults") or {}).get("results") or []
        for it in res:
            r = it.get("compactVideoRenderer")
            if r and r.get("videoId"):
                out.append({"id": r["videoId"], "title": _yt_text(r.get("title")),
                            "duration": _yt_secs(_yt_text(r.get("lengthText")))})
    return out[:limit]


def _yt_search_web(q: str, limit: int = 20) -> list:
    data = _innertube("search", {"query": q, "params": "EgIQAQ%3D%3D"})  # sirf videos
    out = []
    sections = ((((data.get("contents") or {}).get("twoColumnSearchResultsRenderer") or {})
                 .get("primaryContents") or {}).get("sectionListRenderer") or {}).get("contents") or []
    for sec in sections:
        for it in (sec.get("itemSectionRenderer") or {}).get("contents") or []:
            r = it.get("videoRenderer")
            if r and r.get("videoId"):
                out.append({"id": r["videoId"], "title": _yt_text(r.get("title")),
                            "duration": _yt_secs(_yt_text(r.get("lengthText")))})
    return out[:limit]


def _mix_sync(vid: str, limit: int = 20) -> list:
    """Alisa wala tareeka: yt-dlp se Mix (RD playlist)."""
    url = f"https://www.youtube.com/watch?v={vid}&list=RD{vid}"
    with YoutubeDL(_ydl_opts(extract_flat=True, noplaylist=False, playlistend=limit)) as y:
        info = y.extract_info(url, download=False)
    return list((info or {}).get("entries") or [])


def _search_sync(q: str, limit: int = 20) -> list:
    with YoutubeDL(_ydl_opts(extract_flat=True)) as y:
        info = y.extract_info(f"ytsearch{limit}:{q}", download=False)
    return list((info or {}).get("entries") or [])


def _recent_ids(target: int) -> set:
    """Abhi / haal me bajne wale + queue ke gaane: ye kabhi dobara autoplay me nahi aayenge."""
    ids = set(_ap_hist[target][-AP_RECENT_N:])
    for t in queues.get(target, []):
        if t.get("vid"):
            ids.add(t["vid"])
    return ids


def _ap_candidates(entries: list, hist: list, titles: list, seed_title: str,
                   strict: bool = False, recent=frozenset(), profile=None, level: int = 2, ctx=None) -> list:
    """Sirf asli gaane: id+title ho, history/recent me na ho, ek hi gaane ka koi version na ho,
    music jaisa ho (jukebox/mashup/podcast nahi) aur user ki language se mele."""
    out = []
    for e in entries or []:
        if not e:
            continue
        vid, title = e.get("id"), e.get("title")
        if not (vid and title and _YT11.match(str(vid))):
            continue
        if title.strip().lower() in _BAD_TITLES or _BAD_WORDS.search(title):
            continue
        if e.get("live_status") in ("is_live", "is_upcoming") or e.get("is_live"):
            continue
        dur = e.get("duration")
        if dur and not (AP_MIN_DUR <= dur <= AP_MAX_DUR):
            continue
        if vid in hist or vid in recent:
            continue
        if seed_title and _same_song(title, seed_title, strict):
            continue
        if any(_same_song(title, t, strict) for t in titles):
            continue
        if _overlaps(title, ctx, level):
            continue
        if profile:
            cl = _title_lang(title)
            if cl in ("hi", "en", "other") and cl != profile:
                continue
        out.append(e)
    return out


def _ap_choose(cands: list, profile) -> dict:
    """Jinki language pakki user ke jaisi hai unhe pehle; pata na chale wale baad me. Upar ke relevant me se random."""
    if profile:
        sure = [c for c in cands if _title_lang(c.get("title") or "") == profile]
        if sure:
            cands = sure
    return random.choice(cands[:8])


async def _ap_scan(sources: list) -> list:
    """Sources ek saath chalao; priority order me [(kind, strict, entries)] lautao."""
    futs = [asyncio.ensure_future(run(fn, arg)) for _, fn, arg, _ in sources]
    for f in futs:
        f.add_done_callback(lambda fu: fu.cancelled() or fu.exception())
    res = []
    try:
        for (kind, _, _, strict), fut in zip(sources, futs):
            try:
                res.append((kind, strict, await fut))
            except Exception as e:
                log.warning("autoplay %s fail: %s: %s", kind, type(e).__name__, e)
    finally:
        for f in futs:
            if not f.done():
                f.cancel()
    return res


async def autoplay_pick(target: int, old: dict):
    """Next track: user ke khud chalaye gaano (anchor) se related, same language/type,
    koi gaana (ya uska version) dobara nahi. Koi message nahi bhejta."""
    old_vid = old.get("vid") if _YT11.match(str(old.get("vid") or "")) else None
    old_title = (old.get("title") or "").strip()
    hist = _ap_hist[target]
    _ap_remember(target, old_vid, old_title)
    anchors = list(reversed(_ap_anchor[target]))            # naya pehle
    old_is_user = bool(old_vid) and not str(old.get("by", "")).startswith("ᴀᴜᴛᴏᴘʟᴀʏ") and old_vid in {a["vid"] for a in anchors}
    if anchors and not old_is_user:
        # autoplay wale gaane se chain nahi (Hindi->English drift): user ke gaane se hi chuno
        seeds = anchors[:3]
        k = len(hist) % len(seeds)  # seeds me ghumao: variety
        seeds = seeds[k:] + seeds[:k]
    else:
        seeds = [{"vid": old_vid, "title": old_title}] + [a for a in anchors if a["vid"] != old_vid][:2]
    seed_title = seeds[0]["title"] if seeds else old_title
    profile = _ap_profile(target)
    recent = _recent_ids(target)
    titles = list(_ap_titles[target]) + [t.get("title") or "" for t in queues.get(target, [])]

    tier1, tier2 = [], []
    for i, sd in enumerate(seeds):
        if sd.get("vid"):
            tier1.append((f"mix{i}", _yt_next_mix, sd["vid"], False))
        art = _artist_of(sd.get("title") or "")
        if art:
            tier1.append((f"artist{i}", _yt_search_web, f"{art} songs", True))
    if seeds and seeds[0].get("vid"):
        tier2.append(("mix-ytdlp", _mix_sync, seeds[0]["vid"], False))
    if old_vid and old_vid not in {sd.get("vid") for sd in seeds}:
        tier2.append(("mix-chain", _yt_next_mix, old_vid, False))
    lang_q = {"hi": "latest hindi songs", "en": "top english songs", "other": ""}.get(profile or "", "")
    if lang_q:
        tier2.append(("lang-search", _yt_search_web, lang_q, True))

    seen_entries, pick = [], None
    for ti, tier in enumerate((tier1, tier2)):
        if not tier:
            continue
        scanned = await _ap_scan(tier)
        if not profile and ti == 0:
            # user ke gaano se language na pata chale to uske mix ke gaano ki majority se (YouTube mix mostly same language)
            cls = [_title_lang(e.get("title") or "") for k, _, ents in scanned if k.startswith("mix") for e in ents or []]
            known = [c for c in cls if c in ("hi", "en", "other")]
            if len(known) >= 6:
                top = max(set(known), key=known.count)
                if known.count(top) / len(known) >= 0.6:
                    profile = top
        for kind, strict, entries in scanned:
            seen_entries.append((strict, entries))
        ctx = _ap_context(titles)
        # pehle sabse sakht filter (ek jaise shabd wala koi gaana nahi), na mile to dheere dheere dheel
        for prof in ((profile, None) if profile else (None,)):
            for level in (0, 1, 2):
                for kind, strict, entries in scanned:
                    cands = _ap_candidates(entries, hist, titles, seed_title, strict, recent, prof, level, ctx)
                    if cands:
                        pick = _ap_choose(cands, prof)
                        log.info("autoplay %s: %d entries, %d candidates (lang=%s, filter-level=%d) -> %s",
                                 kind, len(entries), len(cands), prof, level, pick.get("title"))
                        break
                if pick:
                    break
            if pick:
                break
        if pick:
            break
    if not pick:
        # sab purane gaane aa chuke: sirf haal ke 30 gaane/10 titles roko, language ab bhi wahi
        h2, t2 = hist[-30:], titles[-10:]
        for relax_profile in (profile, None):
            for strict, entries in seen_entries:
                cands = _ap_candidates(entries, h2, t2, seed_title, strict, frozenset(hist[-10:]), relax_profile)
                if cands:
                    pick = _ap_choose(cands, relax_profile)
                    break
            if pick:
                break
    if not pick:
        return None
    _ap_remember(target, pick["id"], pick["title"])
    return {**_mk_meta(pick["id"], pick["title"], pick.get("duration"), f"https://youtu.be/{pick['id']}",
                       f"https://i.ytimg.com/vi/{pick['id']}/hqdefault.jpg"),
            "video": False, "live": False, "tid": next(TID),
            "by": "ᴀᴜᴛᴏᴘʟᴀʏ 🎧", "by_id": 0}


def _ap_is_repeat(target: int, trk: dict) -> bool:
    vid, title = trk.get("vid"), trk.get("title") or ""
    hist = _ap_hist[target]
    # pick khud history me daal chuka hai, isliye uske alawa pichle gaane dekho
    if vid in hist[:-1][-AP_RECENT_N:]:
        return True
    return any(_same_song(title, t) for t in _ap_titles[target][:-1][-25:])


async def autoplay_log(chat_id: int, title: str):
    if not store.logger:
        return
    target = LOG_GROUP_ID or OWNER_ID
    if chat_id == target:
        return
    try:
        chat = await bot.get_chat(chat_id)
        name = chat.title or "Unknown Chat"
        uname = f"@{chat.username}" if chat.username else "ᴘʀɪᴠᴀᴛᴇ ɢʀᴏᴜᴘ 🔒"
    except Exception:
        name, uname = "Unknown Chat", "ᴘʀɪᴠᴀᴛᴇ ɢʀᴏᴜᴘ 🔒"
    try:
        await bot.send_message(
            target,
            f"<blockquote><b>❖ {esc(BOT_NAME)} ᴀᴜᴛᴏᴘʟᴀʏ ʟᴏɢ</b>\n\n"
            f"<b>● ᴄʜᴀᴛ ɪᴅ ➠</b> <code>{chat_id}</code>\n"
            f"<b>● ᴄʜᴀᴛ ɴᴀᴍᴇ ➠</b> {esc(name)}\n"
            f"<b>● ᴄʜᴀᴛ ᴜsᴇʀɴᴀᴍᴇ ➠</b> {esc(uname)}\n\n"
            f"<b>● ᴛʀᴀᴄᴋ ➠</b> {esc(title[:200])}\n"
            f"<b>● sᴛʀᴇᴀᴍᴛʏᴘᴇ ➠</b> ᴀᴜᴛᴏᴘʟᴀʏ</blockquote>",
            disable_web_page_preview=True,
        )
    except Exception:
        pass


async def autoplay_prefetch(target: int, cur: dict):
    """Chal rahe gaane ka agla related gaana pehle se chun leta hai (skip/end par turant)."""
    if target in _ap_busy or cur.get("live") or cur.get("src") == "direct":
        return
    rd = autoplay_ready.get(target)
    if rd and rd["seed"] == cur.get("vid"):
        return
    _ap_busy.add(target)
    try:
        nxt = await autoplay_pick(target, cur)
        qu = queues.get(target)
        if not (nxt and qu and qu[0] is cur and autoplay_on(target)):
            return
        autoplay_ready[target] = {"seed": cur.get("vid"), "track": nxt}  # turant tayyar: skip ko rukna nahi
        _ap_busy.discard(target)
        try:  # baaki taiyari peeche se (stream link, audio save, duration)
            t_res = time.time()
            nxt["stream"] = await resolve_stream(nxt)
            nxt["_took"] = time.time() - t_res
            cp = await cache_audio(nxt["vid"], nxt["stream"])
            if cp:
                nxt["stream"] = nxt["seek_path"] = cp
            if not nxt.get("duration"):
                nxt["duration"] = await run(_probe_duration, nxt["stream"])
        except Exception as e:
            log.warning("autoplay prefetch resolve fail: %s", e)
            nxt.pop("stream", None)
    except Exception as e:
        log.warning("autoplay prefetch fail: %s: %s", type(e).__name__, e)
    finally:
        _ap_busy.discard(target)


async def autoplay_next(target: int, old: dict):
    """Queue khatam / skip par agla gaana (Alisa jaisa). Kisi ka intezaar nahi."""
    chat = notify.get(target, target)
    rd = autoplay_ready.pop(target, None)
    if rd and rd["seed"] == old.get("vid") and rd.get("track"):
        asyncio.create_task(autoplay_log(chat, rd["track"]["title"]))
        return rd["track"]
    st = None
    try:
        st = await bot.send_message(chat, "ʜᴏʟᴅ ᴏɴ...\n\nᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ɴᴇxᴛ ᴍᴇᴅɪᴀ ғʀᴏᴍ ᴛʜᴇ ǫᴜᴇᴜᴇ.")
    except Exception:
        pass
    nxt = await autoplay_pick(target, old)
    if st:
        await safe_delete(st)
    if nxt:
        asyncio.create_task(autoplay_log(chat, nxt["title"]))
    return nxt


async def autoplay_kick(chat_id: int):
    """/autoplay Enable karte hi: kuch chal raha ho to agla gaana abhi se tayyar,
    idle ho (haal hi me gaana chala tha) to last gaane se related gaana turant shuru."""
    qu = queues.get(chat_id)
    if qu:
        asyncio.create_task(autoplay_prefetch(chat_id, qu[0]))
        return
    last = last_played.get(chat_id)
    if not last or time.time() - last["ts"] > 900 or not assistant_ready():
        return
    async with locks[chat_id]:
        if queues.get(chat_id):
            return
        nxt = await autoplay_pick(chat_id, last["track"])
        if not nxt:
            return
        notify[chat_id] = chat_id
        queues[chat_id] = [nxt]
        asyncio.create_task(autoplay_log(chat_id, nxt["title"]))
        await begin(chat_id, nxt)


def autoplay_result(on: bool, user) -> str:
    who = mention(user) if user else "ᴀᴅᴍɪɴ"
    if on:
        head = "🟢  ᴧυᴛσᴘʟᴧʏ sʏsᴛєϻ"
        body = "ᴧυᴛσᴘʟᴧʏ ғσʀ ᴛʜɪs ɢʀσυᴘ ɪs ησᴡ єηᴧʙʟєᴅ 🟢."
    else:
        head = "🔴  ᴧυᴛσᴘʟᴧʏ sʏsᴛєϻ"
        body = "ᴧυᴛσᴘʟᴧʏ ғσʀ ᴛʜɪs ɢʀσυᴘ ɪs ησᴡ ᴅɪsᴧʙʟєᴅ 🔴."
    return f"<blockquote><b>{head}</b>\n\n<b>{body}</b>\n└ <b>ʙʏ :</b> {who}</blockquote>"


def autoplay_close_kb() -> dict:
    return KB([[B("✧ ᴄʟᴏsᴇ ✧", cb="cls:x")]])


def autoplay_panel(chat_id: int):
    on = chat_id in store.autoplay_chats
    status = "🟢 ᴇɴᴀʙʟᴇᴅ" if on else "🔴 ᴅɪsᴀʙʟᴇᴅ"
    text = (
        "<b>🎵 ᴀᴜᴛᴏ ᴘʟᴀʏ sᴇᴛᴛɪɴɢs</b>\n\n"
        "➻ ᴍᴀɴᴀɢᴇ ᴀᴜᴛᴏ ᴘʟᴀʏ ғᴇᴀᴛᴜʀᴇ ғᴏʀ ᴛʜɪs ɢʀᴏᴜᴘ.\n\n"
        f"<b>✦ ᴄᴜʀʀᴇɴᴛ sᴛᴀᴛᴜs</b>\n{status}\n━━━━━━━━━━━━━━━"
    )
    kb = KB([
        [B("ᴇɴᴀʙʟᴇ", cb=f"AUTOPLAY_ENABLE|{chat_id}", style=S),
         B("ᴅɪsᴀʙʟᴇ", cb=f"AUTOPLAY_DISABLE|{chat_id}", style=D)],
        [B(f"ᴀᴜᴛᴏ ᴘʟᴀʏ : {status}", cb="AUTOPLAY_STATUS")],
    ])
    return text, kb


@bot.on_message(filters.command("autoplay") & filters.group)
async def autoplay_cmd(_, m: Message):
    await safe_delete(m)
    if not await check_m(m):
        return await bot.send_message(m.chat.id, "» ʏᴏᴜ ᴅᴏɴ'ᴛ ʜᴀᴠᴇ ᴘᴇʀᴍɪssɪᴏɴs ᴛᴏ ᴍᴀɴᴀɢᴇ ᴠɪᴅᴇᴏ ᴄʜᴀᴛs.")
    arg = m.command[1].lower() if len(m.command) > 1 else ""
    if arg in ("on", "enable", "off", "disable"):  # /autoplay on | off
        on = arg in ("on", "enable")
        (store.autoplay_chats.add if on else store.autoplay_chats.discard)(m.chat.id)
        store.save()
        if on:
            asyncio.create_task(autoplay_kick(m.chat.id))
        return await send_panel(m.chat.id, autoplay_result(on, m.from_user), autoplay_close_kb())
    text, kb = autoplay_panel(m.chat.id)
    await send_panel(m.chat.id, text, kb)


@bot.on_callback_query(filters.regex(r"^AUTOPLAY_(ENABLE|DISABLE)\|"))
async def autoplay_cb(_, cq):
    act, cid = cq.data.split("|")
    cid = int(cid)
    if not await is_auth(cid, cq.from_user.id):
        return await cq.answer("❌ ʏᴏᴜ ᴍᴜsᴛ ʙᴇ ᴀɴ ᴀᴅᴍɪɴ ᴛᴏ ᴄʜᴀɴɢᴇ ᴛʜɪs sᴇᴛᴛɪɴɢ!", show_alert=True)
    on = act == "AUTOPLAY_ENABLE"
    (store.autoplay_chats.add if on else store.autoplay_chats.discard)(cid)
    store.save()
    if on:
        asyncio.create_task(autoplay_kick(cid))  # Enable karte hi shuru
    try:
        await show_panel(cq, autoplay_result(on, cq.from_user), autoplay_close_kb())
    except Exception:
        pass
    await cq.answer()


@bot.on_callback_query(filters.regex(r"^AUTOPLAY_STATUS$"))
async def autoplay_status_cb(_, cq):
    await cq.answer("ᴀᴜᴛᴏ ᴘʟᴀʏ sᴛᴀᴛᴜs ᴘᴀɴᴇʟ")


# ───────────────────────── VC START / END / INVITE MESSAGES ─────────────────────────
def _vc_who(m: Message) -> str:
    if m.from_user:
        return mention(m.from_user)
    if m.sender_chat:
        return esc(m.sender_chat.title or "ᴀᴅᴍɪɴ")
    return "ᴀᴅᴍɪɴ"


@bot.on_message(filters.video_chat_started)
async def vc_started(_, m: Message):
    try:
        await m.reply_text("<b>ᴠᴏɪᴄᴇ ᴄʜᴀᴛ sᴛᴀʀᴛᴇᴅ</b>")
    except Exception as e:
        log.warning("vc started msg fail: %s", e)


@bot.on_message(filters.video_chat_ended)
async def vc_ended(_, m: Message):
    first_card_sent.discard(m.chat.id)
    autoplay_off(m.chat.id)
    if queues.get(m.chat.id):  # VC band ho gaya, stream aur queue bhi band
        try:
            await stop_call(m.chat.id)
        except Exception:
            pass
    try:
        await m.reply_text("<b>ᴠᴏɪᴄᴇ ᴄʜᴀᴛ ᴇɴᴅᴇᴅ</b>")
    except Exception as e:
        log.warning("vc ended msg fail: %s", e)


_VC_INV = (getattr(filters, "video_chat_members_invited", None)
           or getattr(filters, "video_chat_participants_invited", None))


async def vc_join_link(m: Message):
    """Join VC button ka link: public group = t.me/username?videochat, private = invite link."""
    if m.chat.username:
        return f"https://t.me/{m.chat.username}?videochat"
    try:
        return await bot.export_chat_invite_link(m.chat.id)
    except Exception:
        pass
    try:
        return m.link
    except Exception:
        return None


if _VC_INV is not None:
    @bot.on_message(_VC_INV)
    async def vc_invited(_, m: Message):
        data = (getattr(m, "video_chat_members_invited", None)
                or getattr(m, "video_chat_participants_invited", None))
        users = (getattr(data, "users", None) or []) if data else []
        if not users:
            return
        text = (f"<blockquote>{_vc_who(m)} invited " + " ".join(mention(u) for u in users)
                + " to Voicechat, Click button below to quickly join VC</blockquote>")
        link = await vc_join_link(m)
        rows = [[B("Join VC", url=link, style=S)]] if link else []
        try:  # naya: centered quote + Join VC button message ke ANDAR (rich message), service message pe reply
            who = " ".join(mention(u) for u in users)
            html = (f"<aside><i>{_vc_who(m)} invited {who} to Voicechat, "
                    "Click button below to quickly join VC</i></aside>")
            if link:
                html += rrow(f'<tg-button type="url" style="success" url="{rattr(link)}">Join VC</tg-button>')
            return await send_rich(m.chat.id, html, reply_to=m.id)
        except Exception as e:
            log.warning("rich vc invite fail, purana tareeka: %s", e)
        try:
            if rows:
                await send_colored(m.chat.id, text, rows, reply_to=m.id)
            else:
                await m.reply_text(text)
        except Exception as e:
            log.warning("vc invite msg fail: %s", e)


# ───────────────────────── MORE OWNER / SUDO ─────────────────────────
@bot.on_message(filters.command("delallsudo") & filters.user(OWNER_ID))
async def delallsudo_cmd(_, m: Message):
    if not store.sudo_users:
        return await m.reply_text("» ɴᴏ sᴜᴅᴏ ᴜsᴇʀs ғᴏᴜɴᴅ.")
    for u in list(store.sudo_users):
        SUDO.discard(u)
    store.sudo_users.clear()
    store.save()
    await m.reply_text("✅ ʀᴇᴍᴏᴠᴇᴅ ᴀʟʟ sᴜᴅᴏ ᴜsᴇʀs.")


@bot.on_message(filters.command(["activevideo", "vvc"]) & SUDO_F)
async def activevideo_cmd(_, m: Message):
    lines = [f"{mono(i)}. <code>{cid}</code> — {esc(q[0]['title'][:40])}"
             for i, (cid, q) in enumerate([(c, q) for c, q in queues.items() if q and q[0].get("video")], 1)]
    if not lines:
        return await m.reply_text("⚠️ ɴᴏ ᴀᴄᴛɪᴠᴇ ᴠɪᴅᴇᴏ ᴄʜᴀᴛs.")
    await m.reply_text(qt(f"🎬 <b>ᴀᴄᴛɪᴠᴇ ᴠɪᴅᴇᴏ ᴄʜᴀᴛs :</b> {mono(len(lines))}\n\n" + "\n".join(lines)))


@bot.on_message(filters.command("ac") & SUDO_F)
async def ac_cmd(_, m: Message):
    vids = sum(1 for q in queues.values() if q and q[0].get("video"))
    total = sum(1 for q in queues.values() if q)
    await m.reply_text(qt(
        "<b>✅ ᴀᴄᴛɪᴠᴇ ᴄʜᴀᴛs ɪɴғᴏ :</b>\n\n"
        f"🎧 <b>ᴀᴜᴅɪᴏ :</b> {mono(total - vids)}\n🎬 <b>ᴠɪᴅᴇᴏ :</b> {mono(vids)}"
    ))


@bot.on_message(filters.command("restart") & SUDO_F)
async def restart_cmd(_, m: Message):
    await m.reply_text("♻️ ʀᴇsᴛᴀʀᴛɪɴɢ ʙᴏᴛ...")
    store.save()
    await asyncio.sleep(1)
    os.execv(sys.executable, [sys.executable] + sys.argv)


@bot.on_message(filters.command("leavegroup") & filters.user(OWNER_ID))
async def leavegroup_cmd(_, m: Message):
    if len(m.command) < 2 or not m.command[1].lstrip("-").isdigit():
        return await m.reply_text("<b>ᴜsᴀɢᴇ :</b> /leavegroup [chat id]")
    cid = int(m.command[1])
    try:
        await bot.leave_chat(cid)
    except Exception as e:
        return await report_error(m.chat.id, e, "leavegroup")
    if assistant_ready():
        try:
            await assistant.leave_chat(cid)
        except Exception:
            pass
    await m.reply_text(f"✅ ʟᴇғᴛ <code>{cid}</code>.")


@bot.on_message(filters.command(["setpfp", "asspfp"]) & filters.user(OWNER_ID))
async def setpfp_cmd(_, m: Message):
    if not assistant_ready():
        return await m.reply_text("⚠️ ᴀssɪsᴛᴀɴᴛ ɪsɴ'ᴛ ᴀᴅᴅᴇᴅ.")
    r = m.reply_to_message
    if not r or not (r.photo or r.document):
        return await m.reply_text("» ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴘʜᴏᴛᴏ.")
    path = None
    try:
        path = await r.download()
        await assistant.set_profile_photo(photo=path)
        await m.reply_text("✅ ᴀssɪsᴛᴀɴᴛ ᴘʀᴏғɪʟᴇ ᴘɪᴄᴛᴜʀᴇ ᴜᴘᴅᴀᴛᴇᴅ.")
    except Exception as e:
        await report_error(m.chat.id, e, "setpfp")
    finally:
        if path and os.path.exists(path):
            os.remove(path)


@bot.on_message(filters.command(["delpfp", "delasspfp"]) & filters.user(OWNER_ID))
async def delpfp_cmd(_, m: Message):
    if not assistant_ready():
        return await m.reply_text("⚠️ ᴀssɪsᴛᴀɴᴛ ɪsɴ'ᴛ ᴀᴅᴅᴇᴅ.")
    try:
        ids = [p.file_id async for p in assistant.get_chat_photos("me")]
        if ids:
            await assistant.delete_profile_photos(ids)
        await m.reply_text("✅ ᴀssɪsᴛᴀɴᴛ ᴘʀᴏғɪʟᴇ ᴘɪᴄᴛᴜʀᴇs ᴅᴇʟᴇᴛᴇᴅ.")
    except Exception as e:
        await report_error(m.chat.id, e, "delpfp")


@bot.on_message(filters.command(["setbio", "assbio"]) & filters.user(OWNER_ID))
async def setbio_cmd(_, m: Message):
    if not assistant_ready():
        return await m.reply_text("⚠️ ᴀssɪsᴛᴀɴᴛ ɪsɴ'ᴛ ᴀᴅᴅᴇᴅ.")
    text = " ".join(m.command[1:]) or ((m.reply_to_message.text or "") if m.reply_to_message else "")
    if not text:
        return await m.reply_text("<b>ᴜsᴀɢᴇ :</b> /setbio your bio")
    try:
        await assistant.update_profile(bio=text[:70])
        await m.reply_text("✅ ᴀssɪsᴛᴀɴᴛ ʙɪᴏ ᴜᴘᴅᴀᴛᴇᴅ.")
    except Exception as e:
        await report_error(m.chat.id, e, "setbio")


@bot.on_message(filters.command(["setname", "assname"]) & filters.user(OWNER_ID))
async def setname_cmd(_, m: Message):
    if not assistant_ready():
        return await m.reply_text("⚠️ ᴀssɪsᴛᴀɴᴛ ɪsɴ'ᴛ ᴀᴅᴅᴇᴅ.")
    text = " ".join(m.command[1:]) or ((m.reply_to_message.text or "") if m.reply_to_message else "")
    if not text:
        return await m.reply_text("<b>ᴜsᴀɢᴇ :</b> /setname new name")
    try:
        await assistant.update_profile(first_name=text[:64])
        await m.reply_text("✅ ᴀssɪsᴛᴀɴᴛ ɴᴀᴍᴇ ᴜᴘᴅᴀᴛᴇᴅ.")
    except Exception as e:
        await report_error(m.chat.id, e, "setname")


# ───────────────────────── RENDER WEB SERVER ─────────────────────────
async def health_server():
    """Render Web Service ko PORT pe HTTP response chahiye, warna deploy fail hota hai."""
    port = int(os.getenv("PORT", "10000"))

    async def handle(reader, writer):
        try:
            await reader.read(1024)
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"
                b"Content-Length: 2\r\nConnection: close\r\n\r\nOK"
            )
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    await asyncio.start_server(handle, "0.0.0.0", port)
    log.info("🌐 Health server port %s pe chal raha hai", port)


async def keep_alive():
    """Render free plan 15 min idle pe so jata hai, isliye khud ko ping karta rehta hai."""
    url = os.getenv("RENDER_EXTERNAL_URL", "").strip()
    if not url:
        return
    while True:
        await asyncio.sleep(600)  # har 10 min
        try:
            await run(lambda: urllib.request.urlopen(url, timeout=15).read())
        except Exception as e:
            log.warning("keep-alive fail: %s", e)


# ───────────────────────── BOT COMMAND MENU ─────────────────────────
_SC = dict(zip("abcdefghijklmnopqrstuvwxyz", "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢ"))


def smallcaps(text: str) -> str:
    return "".join(_SC.get(ch.lower(), ch) for ch in text)


USER_CMDS = [
    ("start", "Starts the music bot."),
    ("help", "Get help menu with explanation of commands."),
    ("ping", "Shows the ping and system stats of the bot."),
    ("play", "Starts streaming the requested track on videochat."),
    ("vplay", "Starts streaming the requested video track on videochat."),
    ("cplay", "Starts streaming requested audio track on channel's videochat."),
    ("cvplay", "Starts streaming requested video track on channel's videochat."),
    ("pause", "Pause the current playing stream."),
    ("resume", "Resume the paused stream."),
    ("skip", "Skips the current playing stream and starts streaming the next track in queue."),
    ("stop", "Clears the queue and ends the current playing stream."),
    ("queue", "Shows the queued tracks list."),
    ("player", "Get an interactive player panel."),
    ("shuffle", "Shuffles the queue."),
    ("loop", "Enables/disables loop for the ongoing stream."),
    ("seek", "Seek the stream to the given duration."),
    ("seekback", "Backward seek the stream to the given duration."),
    ("speed", "Control the playback speed of the ongoing stream."),
    ("autoplay", "Open the auto play settings panel."),
    ("song", "Download any track from youtube in mp3 or mp4 formats."),
    ("search", "Search a song on youtube."),
    ("auth", "Adds a user in auth users list of the group."),
    ("unauth", "Removes a user from auth users list of the group."),
    ("authusers", "Shows the list of auth users of the group."),
    ("channelplay", "Connect channel to a group and stream tracks via group commands."),
    ("gmtag", "Good morning tag, tags members one by one."),
    ("gntag", "Good night tag, tags members one by one."),
    ("tagall", "Tag all members of the group."),
    ("hitag", "Tag members with random hindi messages."),
    ("shayari", "Tag members with random shayari."),
    ("utag", "Tag members with your own written text."),
    ("admintag", "Tag all admins of the group."),
    ("alloff", "Stop the ongoing tagging process."),
    ("id", "Get chat and user id."),
    ("info", "Get info of a user."),
    ("weather", "Get the weather of a city."),
    ("tr", "Translate a text to any language."),
    ("tts", "Convert text to speech."),
    ("qr", "Make a QR code of a text or link."),
    ("password", "Generate a random password."),
    ("calc", "Simple calculator."),
    ("github", "Get a GitHub profile."),
    ("stats", "Shows the overall stats of the bot."),
]
OWNER_CMDS = [
    ("broadcast", "Broadcast a message to served chats of the bot."),
    ("addsudo", "Add a user in sudo users list of the bot."),
    ("delsudo", "Remove a user from sudo users list of the bot."),
    ("delallsudo", "Remove all sudo users."),
    ("sudolist", "Shows the list of sudo users."),
    ("block", "Block a user from using the bot."),
    ("unblock", "Unblock a blocked user."),
    ("blockedusers", "Shows the list of blocked users."),
    ("gban", "Globally ban a user from all served chats."),
    ("ungban", "Globally unban a user."),
    ("gbannedusers", "Shows the list of globally banned users."),
    ("blacklistchat", "Blacklist a chat from using the bot."),
    ("whitelistchat", "Whitelist a blacklisted chat."),
    ("blacklistedchat", "Shows the list of blacklisted chats."),
    ("logger", "Enable or disable the activity logger."),
    ("maintenance", "Enable or disable the maintenance mode."),
    ("logs", "Get the logs of the bot."),
    ("activevc", "Shows the active voice chats."),
    ("activevideo", "Shows the active video chats."),
    ("ac", "Shows the count of active chats."),
    ("restart", "Restart the bot."),
    ("leavegroup", "Make the bot leave a group."),
    ("add_assistant", "Login the assistant account."),
    ("remove_assistant", "Remove the assistant account."),
    ("add_photo", "Set the start panel photo."),
    ("add_sticker", "Set the sticker sent before the start message."),
    ("setpfp", "Set the assistant profile photo."),
    ("delpfp", "Delete the assistant profile photos."),
    ("setbio", "Set the assistant bio."),
    ("setname", "Set the assistant name."),
]


async def setup_commands():
    """Telegram me '/' likhte hi commands ki list (description ke saath) dikhane ke liye."""
    try:
        from pyrogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault
        base = [BotCommand(c, smallcaps(d)[:250]) for c, d in USER_CMDS]
        await bot.set_bot_commands(base, scope=BotCommandScopeDefault())
        extra = base + [BotCommand(c, smallcaps(d)[:250]) for c, d in OWNER_CMDS]
        for uid in SUDO:  # owner / sudo ko apne private chat me extra commands
            try:
                await bot.set_bot_commands(extra, scope=BotCommandScopeChat(chat_id=uid))
            except Exception as e:
                log.warning("owner commands scope fail (%s): %s", uid, e)
        log.info("✅ bot command menu set (%d + %d)", len(USER_CMDS), len(OWNER_CMDS))
    except Exception as e:
        log.warning("set_bot_commands fail: %s", e)


# ───────────────────────── MAIN ─────────────────────────
def _reload_ytdlp():
    """Naya yt-dlp bina bot restart kiye load karta hai."""
    import importlib
    global YoutubeDL
    # yt-dlp import hote waqt urllib3 ka regex patch karta hai. Reload se pehle wo patch
    # hatana zaroori hai, warna double patch ho kar "no attribute 'sub'" error aata hai.
    try:
        import urllib3.util.url as _u
        for _name in ("_PERCENT_RE", "PERCENT_RE"):
            _v = getattr(_u, _name, None)
            while _v is not None and type(_v).__name__ == "Urllib3PercentREOverride":
                _v = _v.re
                setattr(_u, _name, _v)
    except Exception as e:
        log.warning("urllib3 unpatch fail: %s", e)
    for m in [m for m in sys.modules if m == "yt_dlp" or m.startswith("yt_dlp.")]:
        del sys.modules[m]
    importlib.invalidate_caches()
    from yt_dlp import YoutubeDL as _Y
    YoutubeDL = _Y


async def ytdlp_auto_updater(every_hours: float = 6):
    """Har kuch ghante me yt-dlp update + reload, taaki YouTube badalne par manually kuch na karna pade."""
    while True:
        await asyncio.sleep(every_hours * 3600)
        try:
            if await run(_update_ytdlp):
                await run(_reload_ytdlp)
                log.info("yt-dlp auto-updated + reloaded")
        except Exception as e:
            log.warning("yt-dlp auto-update fail: %s", e)


async def main():
    global BOT_NAME, BOT_USER, MAIN_LOOP
    if os.getenv("AUTO_UPDATE_YTDLP", "1") != "0":
        asyncio.create_task(ytdlp_auto_updater())
    await health_server()                  # Render port bind (bot.start se pehle)
    asyncio.create_task(keep_alive())      # self-ping
    await bot.start()
    MAIN_LOOP = asyncio.get_running_loop()
    me = await bot.get_me()
    BOT_NAME, BOT_USER = me.first_name, me.username
    psutil.cpu_percent()  # prime
    log.info("🤖 Bot started: @%s", BOT_USER)
    asyncio.create_task(startup_log())
    asyncio.create_task(setup_commands())

    session = load_session()
    if session:
        try:
            await start_assistant(session)
        except Exception as e:
            log.error("Saved session fail: %s", e)
    else:
        log.info("Assistant nahi hai — owner /add_assistant kare.")

    await idle()
    await bot.stop()


if __name__ == "__main__":
    asyncio.get_event_loop().run_until_complete(main())
