import os, json, time, sqlite3, logging, threading, shutil, mimetypes, re
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import quote
import requests
import subprocess
import boto3
from botocore.config import Config
from boto3.s3.transfer import TransferConfig

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("r2-video-bot")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "0").split(",") if x.strip().isdigit() and int(x.strip()) > 0}
API_ID = os.getenv("TELEGRAM_API_ID", "").strip()
API_HASH = os.getenv("TELEGRAM_API_HASH", "").strip()
LOCAL_API = os.getenv("LOCAL_BOT_API_URL", "http://127.0.0.1:8081").rstrip("/")
R2_ACCOUNT_ID = os.getenv("R2_ACCOUNT_ID", "").strip()
R2_ACCESS_KEY_ID = os.getenv("R2_ACCESS_KEY_ID", "").strip()
R2_SECRET_ACCESS_KEY = os.getenv("R2_SECRET_ACCESS_KEY", "").strip()
R2_BUCKET_NAME = os.getenv("R2_BUCKET_NAME", "videodownloader").strip()
R2_ENDPOINT = os.getenv("R2_ENDPOINT", "").strip()
R2_PUBLIC_BASE_URL = os.getenv("R2_PUBLIC_BASE_URL", "").strip().rstrip("/")
MAX_VIDEO_GB = float(os.getenv("MAX_VIDEO_GB", "4"))
MAX_DOWNLOAD_MINUTES = int(os.getenv("MAX_DOWNLOAD_MINUTES", "45"))
DB_PATH = os.getenv("DB_PATH", "/data/bot.sqlite3")
TMP_DIR = Path(os.getenv("TMP_DIR", "/data/uploads"))
TMP_DIR.mkdir(parents=True, exist_ok=True)

if not BOT_TOKEN:
    raise SystemExit("BOT_TOKEN is missing. Set it in Render Environment.")
if not API_ID or not API_HASH:
    raise SystemExit("TELEGRAM_API_ID and TELEGRAM_API_HASH are required for Local Bot API Server.")
if not all([R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET_NAME]):
    raise SystemExit("R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY and R2_BUCKET_NAME are required.")

API = f"{LOCAL_API}/bot{BOT_TOKEN}"
FILE_API = f"{LOCAL_API}/file/bot{BOT_TOKEN}"
session = requests.Session()
session.headers.update({"User-Agent": "Render-R2-Telegram-Bot/1.0"})

s3 = boto3.client(
    "s3",
    endpoint_url=R2_ENDPOINT or f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com",
    aws_access_key_id=R2_ACCESS_KEY_ID,
    aws_secret_access_key=R2_SECRET_ACCESS_KEY,
    region_name="auto",
    config=Config(signature_version="s3v4", retries={"max_attempts": 5, "mode": "standard"})
)
transfer_config = TransferConfig(
    multipart_threshold=64 * 1024 * 1024,
    multipart_chunksize=64 * 1024 * 1024,
    max_concurrency=3,
    use_threads=True
)

def db():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("""CREATE TABLE IF NOT EXISTS videos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        object_key TEXT NOT NULL UNIQUE,
        file_name TEXT NOT NULL,
        file_size INTEGER NOT NULL,
        mime_type TEXT,
        uploaded_by INTEGER NOT NULL,
        uploaded_at INTEGER NOT NULL,
        telegram_message_id INTEGER,
        chat_id INTEGER,
        expires_at INTEGER
    )""")
    cols = {row[1] for row in con.execute("PRAGMA table_info(videos)").fetchall()}
    if "chat_id" not in cols:
        con.execute("ALTER TABLE videos ADD COLUMN chat_id INTEGER")
    if "expires_at" not in cols:
        con.execute("ALTER TABLE videos ADD COLUMN expires_at INTEGER")
    con.commit()
    return con

def api(method, payload=None, timeout=60):
    url = f"{API}/{method}"
    r = session.post(url, json=payload or {}, timeout=timeout)
    try:
        data = r.json()
    except ValueError:
        r.raise_for_status()
        raise RuntimeError(f"Telegram API returned non-JSON response (HTTP {r.status_code}): {r.text[:500]}")
    if not r.ok or not data.get("ok"):
        description = data.get("description", f"Telegram API HTTP {r.status_code}")
        error_code = data.get("error_code", r.status_code)
        raise RuntimeError(f"Telegram API error {error_code}: {description}")
    return data.get("result")

def get_updates(offset=None):
    payload = {"timeout": 45, "allowed_updates": ["message"]}
    if offset is not None:
        payload["offset"] = offset
    return api("getUpdates", payload, timeout=55)

def send_message(chat_id, text, reply_markup=None):
    data = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if reply_markup:
        data["reply_markup"] = reply_markup
    return api("sendMessage", data)

def is_admin(user_id):
    return user_id in ADMIN_IDS

def human_size(n):
    x = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if x < 1024 or unit == "TB":
            return f"{x:.2f} {unit}"
        x /= 1024
    return f"{x:.2f} TB"

def safe_name(name):
    name = Path(name or "video.mp4").name
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip(" .")
    return (name[:140] or "video.mp4")

def r2_link(object_key):
    if R2_PUBLIC_BASE_URL:
        return f"{R2_PUBLIC_BASE_URL}/{quote(object_key, safe='/')}"
    return s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": R2_BUCKET_NAME, "Key": object_key},
        ExpiresIn=7 * 24 * 60 * 60
    )

def media_from_message(message):
    if message.get("video"):
        v = message["video"]
        return v["file_id"], v.get("file_name") or f"video_{v['file_unique_id']}.mp4", int(v.get("file_size", 0)), "video/mp4"
    if message.get("document"):
        d = message["document"]
        mime = d.get("mime_type", "")
        name = d.get("file_name") or f"file_{d['file_unique_id']}"
        if not (mime.startswith("video/") or name.lower().endswith((".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v"))):
            return None
        return d["file_id"], name, int(d.get("file_size", 0)), mime or "application/octet-stream"
    return None

ALLOWED_VIDEO_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "youtube-nocookie.com",
    "facebook.com", "www.facebook.com", "m.facebook.com", "fb.watch", "web.facebook.com",
    "tiktok.com", "www.tiktok.com", "m.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"
}

def is_supported_video_url(value):
    from urllib.parse import urlparse
    try:
        parsed = urlparse(value.strip())
        host = (parsed.hostname or "").lower()
        return parsed.scheme in ("http", "https") and any(
            host == allowed or host.endswith("." + allowed)
            for allowed in ALLOWED_VIDEO_HOSTS
        )
    except Exception:
        return False

def download_video_url(url, user_id):
    output_template = str(TMP_DIR / f"url_{user_id}_{int(time.time())}.%(ext)s")
    cmd = [
        "yt-dlp",
        "--no-playlist",
        "--no-warnings",
        "--js-runtimes", "deno",
        "--restrict-filenames",
        "--max-filesize", f"{MAX_VIDEO_GB}G",
        "--merge-output-format", "mp4",
        "-f", "bv*+ba/b",
        "-o", output_template,
        url
    ]
    result = subprocess.run(
        cmd, capture_output=True, text=True,
        timeout=MAX_DOWNLOAD_MINUTES * 60
    )
    if result.returncode != 0:
        msg = (result.stderr or result.stdout or "yt-dlp download failed")[-1200:]
        raise RuntimeError(msg)
    candidates = sorted(
        TMP_DIR.glob(Path(output_template).name.replace("%(ext)s", "*")),
        key=lambda f: f.stat().st_mtime,
        reverse=True
    )
    candidates = [f for f in candidates if f.is_file() and f.suffix not in (".part", ".ytdl")]
    if not candidates:
        raise RuntimeError("Download finished but output video file was not found.")
    file_path = candidates[0]
    if file_path.stat().st_size > int(MAX_VIDEO_GB * 1024**3):
        file_path.unlink(missing_ok=True)
        raise RuntimeError(f"Video is larger than the {MAX_VIDEO_GB:g} GB limit.")
    return file_path

def process_url(message, chat_id, user_id, url):
    status = api("sendMessage", {"chat_id": chat_id, "text": "⏬ ভিডিও ডাউনলোড শুরু হয়েছে। বড় ভিডিও হলে কিছু সময় লাগতে পারে…"})
    status_id = status["message_id"]
    local_path = None
    try:
        local_path = download_video_url(url, user_id)
        size = local_path.stat().st_size
        filename = safe_name(local_path.name)
        object_key = f"videos/url_{int(time.time())}_{user_id}_{filename}"
        mime = mimetypes.guess_type(filename)[0] or "video/mp4"

        api("editMessageText", {"chat_id": chat_id, "message_id": status_id, "text": "☁️ ভিডিওটি Cloudflare R2-তে আপলোড হচ্ছে…"})
        s3.upload_file(
            str(local_path), R2_BUCKET_NAME, object_key,
            ExtraArgs={"ContentType": mime},
            Config=transfer_config
        )
        con = db()
        cur = con.execute(
            "INSERT INTO videos(object_key,file_name,file_size,mime_type,uploaded_by,uploaded_at,chat_id,expires_at) VALUES(?,?,?,?,?,?,?,?)",
            (object_key, filename, size, mime, user_id, int(time.time()), chat_id, int(time.time()) + 1800)
        )
        video_id = cur.lastrowid
        con.commit()
        con.close()

        if size <= 2_000_000_000:
            try:
                sent = api("sendVideo", {
                    "chat_id": chat_id,
                    "video": local_path.resolve().as_uri(),
                    "caption": f"🎬 {filename}\\n{human_size(size)}\\n⏳ ৩০ মিনিট পর মুছে যাবে।",
                    "supports_streaming": True
                }, timeout=900)
                con = db()
                con.execute("UPDATE videos SET telegram_message_id=? WHERE id=?", (sent["message_id"], video_id))
                con.commit()
                con.close()
                answer = f"✅ ভিডিও Telegram-এ পাঠানো হয়েছে!\\n⏳ ৩০ মিনিট পর ভিডিও এবং R2 কপি মুছে যাবে।"
            except Exception as exc:
                log.exception("Telegram sendVideo failed")
                answer = f"⚠️ R2-তে ভিডিও রাখা হয়েছে, কিন্তু Telegram-এ পাঠানো যায়নি।\\nকারণ: {str(exc)[:350]}\\nলিংক: {r2_link(object_key)}"
        else:
            answer = f"✅ ভিডিও ডাউনলোড ও R2 upload সম্পন্ন!\\nফাইল: {filename}\\nসাইজ: {human_size(size)}\\n📥 ডাউনলোড লিংক: {r2_link(object_key)}\\n⏳ ৩০ মিনিট পর R2 কপি মুছে যাবে।"

        api("editMessageText", {"chat_id": chat_id, "message_id": status_id, "text": answer, "disable_web_page_preview": True})
    except subprocess.TimeoutExpired:
        api("editMessageText", {"chat_id": chat_id, "message_id": status_id, "text": "❌ ডাউনলোডের সময়সীমা শেষ হয়েছে। পরে আবার চেষ্টা করো।"})
    except Exception as exc:
        log.exception("URL download failed")
        try:
            api("editMessageText", {"chat_id": chat_id, "message_id": status_id, "text": f"❌ ভিডিও আনা যায়নি। লিংকটি public কিনা এবং supported কিনা পরীক্ষা করো।\\nকারণ: {str(exc)[:700]}"})
        except Exception:
            send_message(chat_id, f"❌ Download failed: {str(exc)[:500]}")
    finally:
        if local_path and local_path.exists():
            try: local_path.unlink()
            except OSError: pass

def process_admin_upload(message, chat_id, user_id):
    media = media_from_message(message)
    if not media:
        send_message(chat_id, "ভিডিও হিসেবে MP4/MKV/MOV/WEBM ফাইল পাঠাও।")
        return
    file_id, original_name, stated_size, mime = media
    max_bytes = int(MAX_VIDEO_GB * 1024**3)
    if stated_size and stated_size > max_bytes:
        send_message(chat_id, f"ফাইলটি {human_size(stated_size)}। সর্বোচ্চ সীমা {MAX_VIDEO_GB:g} GB।")
        return

    status = api("sendMessage", {"chat_id": chat_id, "text": "ভিডিও গ্রহণ করা হয়েছে। R2-তে multipart upload শুরু হচ্ছে…"})
    status_id = status["message_id"]
    local_path = None
    try:
        info = api("getFile", {"file_id": file_id})
        file_path = info.get("file_path", "")
        # Local Bot API returns an absolute path for files it has downloaded.
        if os.path.isabs(file_path) and os.path.exists(file_path):
            local_path = Path(file_path)
        else:
            # Fallback: download via the local file endpoint.
            url = f"{FILE_API}/{file_path.lstrip('/')}"
            local_path = TMP_DIR / safe_name(original_name)
            with session.get(url, stream=True, timeout=(30, 600)) as response:
                response.raise_for_status()
                with open(local_path, "wb") as out:
                    for chunk in response.iter_content(8 * 1024 * 1024):
                        if chunk:
                            out.write(chunk)

        size = local_path.stat().st_size
        if size > max_bytes:
            raise ValueError(f"File exceeds configured limit ({MAX_VIDEO_GB:g} GB).")
        if size <= 0:
            raise ValueError("Downloaded file is empty.")

        filename = safe_name(original_name)
        object_key = f"videos/{int(time.time())}_{user_id}_{filename}"
        s3.upload_file(
            str(local_path), R2_BUCKET_NAME, object_key,
            ExtraArgs={"ContentType": mime or mimetypes.guess_type(filename)[0] or "application/octet-stream"},
            Config=transfer_config
        )

        con = db()
        cur = con.execute(
            "INSERT INTO videos(object_key,file_name,file_size,mime_type,uploaded_by,uploaded_at,chat_id,expires_at) VALUES(?,?,?,?,?,?,?,?)",
            (object_key, filename, size, mime, user_id, int(time.time()), chat_id, int(time.time()) + 1800)
        )
        video_id = cur.lastrowid
        con.commit()
        con.close()

        link = r2_link(object_key)
        result = (
            f"✅ R2 upload complete!\n\n"
            f"ID: {video_id}\n"
            f"File: {filename}\n"
            f"Size: {human_size(size)}\n"
            f"⏳ এই ভিডিওটি ৩০ মিনিট পর স্বয়ংক্রিয়ভাবে মুছে যাবে।\n"
            f"Share link (private bucket link expires in 7 days unless R2_PUBLIC_BASE_URL is set):\n{link}"
        )

        # Local Bot API upload ceiling is 2000 MB. Larger files are shared from R2 only.
        if size <= 2_000_000_000:
            try:
                sent = api("sendVideo", {
                    "chat_id": chat_id,
                    "video": local_path.resolve().as_uri(),
                    "caption": f"📹 {filename}\n{human_size(size)}",
                    "supports_streaming": True
                }, timeout=900)
                con = db()
                con.execute("UPDATE videos SET telegram_message_id=? WHERE id=?", (sent["message_id"], video_id))
                con.commit()
                con.close()
                result += "\n\n📤 Telegram-এ ভিডিও হিসেবেও পাঠানো হয়েছে।"
            except Exception as exc:
                log.exception("Telegram sendVideo failed")
                result += f"\n\n⚠️ R2 upload হয়েছে, কিন্তু Telegram video send হয়নি: {str(exc)[:300]}"
        else:
            result += "\n\n📎 2 GB-এর বেশি হওয়ায় Telegram video হিসেবে পাঠানো হয়নি; R2 link ব্যবহার করো।"

        api("editMessageText", {"chat_id": chat_id, "message_id": status_id, "text": result, "disable_web_page_preview": True})
    except Exception as exc:
        log.exception("Upload failed")
        try:
            api("editMessageText", {"chat_id": chat_id, "message_id": status_id, "text": f"❌ Upload failed: {str(exc)[:700]}"})
        except Exception:
            send_message(chat_id, f"❌ Upload failed: {str(exc)[:700]}")
    finally:
        # Telegram Bot API manages its own downloaded files under /data/tg-bot-api.
        # Only remove our own fallback download.
        if local_path and str(local_path).startswith(str(TMP_DIR)) and local_path.exists():
            try: local_path.unlink()
            except OSError: pass

def cleanup_expired_videos():
    while True:
        try:
            con = db()
            rows = con.execute(
                "SELECT id,object_key,chat_id,telegram_message_id,file_name FROM videos WHERE expires_at IS NOT NULL AND expires_at<=?",
                (int(time.time()),)
            ).fetchall()
            for vid, key, chat_id, message_id, filename in rows:
                try:
                    s3.delete_object(Bucket=R2_BUCKET_NAME, Key=key)
                except Exception:
                    log.exception("R2 auto-delete failed for video id %s; will retry", vid)
                    continue
                if chat_id and message_id:
                    try:
                        api("deleteMessage", {"chat_id": chat_id, "message_id": message_id})
                    except Exception:
                        log.warning("Could not delete Telegram message for video id %s", vid)
                con.execute("DELETE FROM videos WHERE id=?", (vid,))
                con.commit()
                log.info("Auto-deleted expired video id %s (%s)", vid, filename)
            con.close()
        except Exception:
            log.exception("Expiry cleanup loop failed")
        time.sleep(30)


def handle_message(message):
    chat = message.get("chat", {})
    chat_id = chat.get("id")
    user = message.get("from", {})
    user_id = user.get("id")
    text = (message.get("text") or "").strip()

    if not chat_id or not user_id:
        return
    if text.startswith("/start"):
        send_message(chat_id,
            "👋 Welcome to R2 Video Bot!\n\n"
            "Admin: send a video file here to upload it to Cloudflare R2.\n"
            "Users: /videos to browse saved videos.\n"
            "Commands: /videos, /help"
        )
        return
    if text.startswith("/help"):
        send_message(chat_id, "YouTube/Facebook/TikTok public video link পাঠাও। Bot download করে 2 GB পর্যন্ত Telegram-এ video পাঠাবে; 2 GB-এর বেশি হলে R2 link দেবে। প্রতিটি video 30 মিনিট পর delete হবে।")
        return
    if text.startswith("/admin"):
        if is_admin(user_id):
            send_message(chat_id, f"✅ Admin access enabled.\nAdmin IDs configured: {len(ADMIN_IDS)}\nMax file size: {MAX_VIDEO_GB:g} GB")
        else:
            send_message(chat_id, "⛔ তুমি admin নও।")
        return
    if text.startswith("/stats"):
        if not is_admin(user_id):
            send_message(chat_id, "⛔ Admin only.")
            return
        con = db()
        count, total = con.execute("SELECT COUNT(*), COALESCE(SUM(file_size),0) FROM videos").fetchone()
        con.close()
        send_message(chat_id, f"📊 Videos: {count}\nTotal stored: {human_size(total)}")
        return
    if text.startswith("/videos"):
        con = db()
        rows = con.execute("SELECT id,file_name,file_size,object_key FROM videos ORDER BY id DESC LIMIT 20").fetchall()
        con.close()
        if not rows:
            send_message(chat_id, "এখনও কোনো ভিডিও আপলোড হয়নি।")
            return
        for vid, name, size, key in rows:
            send_message(chat_id, f"🎬 #{vid} — {name}\n{human_size(size)}\n{r2_link(key)}")
        return
    if text.startswith("/delete"):
        if not is_admin(user_id):
            send_message(chat_id, "⛔ Admin only.")
            return
        parts = text.split(maxsplit=1)
        if len(parts) != 2 or not parts[1].isdigit():
            send_message(chat_id, "ব্যবহার: /delete VIDEO_ID")
            return
        vid = int(parts[1])
        con = db()
        row = con.execute("SELECT object_key,file_name FROM videos WHERE id=?", (vid,)).fetchone()
        if not row:
            con.close()
            send_message(chat_id, "এই ID পাওয়া যায়নি।")
            return
        try:
            s3.delete_object(Bucket=R2_BUCKET_NAME, Key=row[0])
            con.execute("DELETE FROM videos WHERE id=?", (vid,))
            con.commit()
            send_message(chat_id, f"🗑️ Deleted: {row[1]}")
        except Exception as exc:
            send_message(chat_id, f"Delete failed: {str(exc)[:300]}")
        finally:
            con.close()
        return

    if text and is_supported_video_url(text):
        process_url(message, chat_id, user_id, text)
        return

    if text and re.match(r"^https?://", text, re.I):
        send_message(chat_id, "এই বটে আপাতত YouTube, Facebook এবং TikTok-এর public video link সাপোর্ট করে।")
        return

    if media_from_message(message):
        if not is_admin(user_id):
            send_message(chat_id, "⛔ শুধু Admin ভিডিও আপলোড করতে পারবে।")
            return
        process_admin_upload(message, chat_id, user_id)
        return

def health_server():
    port = int(os.getenv("PORT", "10000"))
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path in ("/", "/healthz"):
                body = b"OK - Telegram R2 bot is running"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404); self.end_headers()
        def log_message(self, *args): pass
    HTTPServer(("0.0.0.0", port), Handler).serve_forever()

def main():
    threading.Thread(target=health_server, daemon=True).start()
    threading.Thread(target=cleanup_expired_videos, daemon=True).start()
    log.info("Bot starting. Admin IDs configured: %s", sorted(ADMIN_IDS))
    offset = None
    while True:
        try:
            updates = get_updates(offset)
            for upd in updates:
                offset = upd["update_id"] + 1
                if "message" in upd:
                    try:
                        handle_message(upd["message"])
                    except Exception:
                        log.exception("Message handler failed")
        except requests.exceptions.RequestException:
            log.exception("Telegram API network error")
            time.sleep(5)
        except Exception:
            log.exception("Polling error")
            time.sleep(5)

if __name__ == "__main__":
    main()
