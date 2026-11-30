"""Temporary public media storage for Telegram inline messages.

Telegram Bot API does not allow uploading a new local file while editing an
inline message. The generated media therefore gets copied into this temporary
HTTP-served directory and the inline message is edited to that public URL.
"""

from __future__ import annotations

import logging
import mimetypes
import os
import shutil
import tempfile
import time
import uuid
from threading import Lock, Timer
from urllib.parse import urlparse

import config

logger = logging.getLogger(__name__)

MEDIA_TTL_SEC = int(os.getenv("INLINE_MEDIA_TTL_SEC", "1800"))
MEDIA_DIR = os.path.join(tempfile.gettempdir(), "student_ai_inline_media")
URL_PREFIX = "/inline-media/"

# Telegram Bot API URL orqali media olganda ~20 MB dan katta fayllarni
# qabul qilmasligi mumkin — faqat ogohlantirish uchun log yoziladi.
TELEGRAM_URL_FETCH_SOFT_LIMIT = 20 * 1024 * 1024
STREAM_CHUNK = 64 * 1024

_CONTENT_TYPES = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime",
    ".webm": "video/webm", ".mkv": "video/x-matroska", ".avi": "video/x-msvideo",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac",
    ".ogg": "audio/ogg", ".opus": "audio/ogg", ".wav": "audio/wav",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
}
_ALLOWED_SUFFIXES = tuple(_CONTENT_TYPES)

_lock = Lock()
_registry: dict[str, float] = {}


def _mask(token: str) -> str:
    """Tokenni logga to'liq chiqarmaslik uchun: faqat dastlabki 4 belgi."""
    return (token[:4] + "…") if token else "<bo'sh>"


def _safe_ext(filename: str, media_type: str) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    allowed = {
        ".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v",
        ".mp3", ".m4a", ".aac", ".ogg", ".wav", ".opus",
        ".jpg", ".jpeg", ".png", ".webp",
    }
    if ext in allowed:
        return ext
    if media_type == "video":
        return ".mp4"
    if media_type == "audio":
        return ".mp3"
    if media_type == "photo":
        return ".jpg"
    return ".bin"


def safe_url(url: str) -> str:
    """Logga yozish uchun: URL'dagi tokenni yashiradi (host/yo'l saqlanadi)."""
    if not url or URL_PREFIX not in url:
        return url or ""
    head, _, name = url.partition(URL_PREFIX)
    stem, ext = os.path.splitext(name)
    return f"{head}{URL_PREFIX}{_mask(stem)}{ext}"


def _cleanup_token(token: str) -> None:
    with _lock:
        _registry.pop(token, None)
    for path in (
        os.path.join(MEDIA_DIR, token),
        os.path.join(MEDIA_DIR, f"{token}.mp4"),
        os.path.join(MEDIA_DIR, f"{token}.mp3"),
        os.path.join(MEDIA_DIR, f"{token}.m4a"),
    ):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("🧹 Inline media cleanup xatosi: %s: %s", type(exc).__name__, exc)


def publish(filepath: str, media_type: str) -> str:
    """Copy a generated file to the public inline-media directory.

    Returns the full public URL (host: RENDER_EXTERNAL_URL, yoki zaxira
    PUBLIC_BASE_URL — qarang: config.resolve_public_base_url).
    """
    base = config.PUBLIC_BASE_URL
    if not base:
        raise RuntimeError(
            "Ommaviy manzil aniqlanmadi: RENDER_EXTERNAL_URL (Render avtomatik beradi) "
            "yoki PUBLIC_BASE_URL (https://...) sozlanmagan yoki noto'g'ri formatda"
        )
    if not filepath or not os.path.isfile(filepath):
        raise FileNotFoundError(filepath or "<bo'sh filepath>")

    os.makedirs(MEDIA_DIR, exist_ok=True)
    token = uuid.uuid4().hex
    ext = _safe_ext(filepath, media_type)
    name = token + ext
    target = os.path.join(MEDIA_DIR, name)
    shutil.copyfile(filepath, target)
    size = os.path.getsize(target)

    with _lock:
        _registry[name] = time.time()

    timer = Timer(MEDIA_TTL_SEC, _cleanup_token, args=(name,))
    timer.daemon = True
    timer.start()
    url = f"{base}{URL_PREFIX}{name}"
    source = getattr(config, "PUBLIC_BASE_URL_SOURCE", "") or "?"
    logger.info(
        "📦 Inline media: ommaviy URL yaratildi: type=%s token=%s size=%d bytes ttl=%ss host=%s (manba=%s)",
        media_type, _mask(token), size, MEDIA_TTL_SEC, urlparse(base).netloc, source,
    )
    if size > TELEGRAM_URL_FETCH_SOFT_LIMIT:
        logger.warning(
            "⚠️ Inline media katta (%.1f MB): Telegram URL orqali ~20 MB dan katta faylni olmasligi mumkin",
            size / 1024 / 1024,
        )
    return url


def resolve_path(token_with_ext: str) -> tuple[str, str] | None:
    """Return (path, content_type) for a safe token or None if missing."""
    if not token_with_ext or "/" in token_with_ext or "\\" in token_with_ext or len(token_with_ext) > 80:
        return None
    name = os.path.basename(token_with_ext)
    if name != token_with_ext:
        return None
    if not name.endswith(_ALLOWED_SUFFIXES):
        return None
    with _lock:
        created = _registry.get(name)
    if created is None or time.time() - created > MEDIA_TTL_SEC:
        return None
    path = os.path.join(MEDIA_DIR, name)
    if not os.path.isfile(path):
        return None
    ext = os.path.splitext(name)[1].lower()
    content_type = _CONTENT_TYPES.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"
    return path, content_type


def cleanup_expired() -> int:
    now = time.time()
    removed = 0
    with _lock:
        expired = [k for k, created in _registry.items() if now - created > MEDIA_TTL_SEC]
        for key in expired:
            _registry.pop(key, None)
    for key in expired:
        path = os.path.join(MEDIA_DIR, key)
        try:
            os.remove(path)
            removed += 1
        except FileNotFoundError:
            pass
        except OSError:
            pass
    return removed


def parse_range(header: str, size: int):
    """Range sarlavhasini tahlil qiladi.

    Qaytaradi: None (Range yo'q yoki qo'llab bo'lmaydi -> to'liq 200),
    (start, end) (yaroqli bitta diapazon, 206), yoki "invalid" (416).
    """
    if not header:
        return None
    header = header.strip()
    if not header.lower().startswith("bytes="):
        return None
    spec = header[6:].strip()
    if "," in spec:  # ko'p diapazon: to'liq javob beramiz (RFC ruxsat beradi)
        return None
    if "-" not in spec:
        return "invalid"
    a, b = (x.strip() for x in spec.split("-", 1))
    try:
        if a == "":
            n = int(b)
            if n <= 0:
                return "invalid"
            start, end = max(size - n, 0), size - 1
        else:
            start = int(a)
            end = int(b) if b else size - 1
    except ValueError:
        return "invalid"
    if size <= 0 or start < 0 or start >= size or end < start:
        return "invalid"
    return start, min(end, size - 1)


def _plain(handler, status: int, text: str, head: bool) -> None:
    body = text.encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "text/plain; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    if not head:
        handler.wfile.write(body)


def serve(handler, head: bool = False) -> None:
    """GET/HEAD /inline-media/<token> — Telegram serveriga faylni beradi.

    200 yoki 206 (Range), Content-Type/Content-Length/Accept-Ranges,
    404 (yo'q/muddati o'tgan/noto'g'ri token), 416 (yaroqsiz Range).
    Fayl xotiraga to'liq o'qilmaydi — 64 KB bo'laklarda oqim bilan uzatiladi.
    """
    method = "HEAD" if head else "GET"
    raw_path = getattr(handler, "path", "") or ""
    token = raw_path[len(URL_PREFIX):].split("?", 1)[0].split("#", 1)[0]
    peer = (getattr(handler, "client_address", None) or ("?",))[0]
    logger.info("📥 Inline media %s so'rovi: token=%s peer=%s range=%s",
                method, _mask(token), peer, handler.headers.get("Range", "-") if getattr(handler, "headers", None) else "-")

    resolved = resolve_path(token)
    if not resolved:
        logger.warning("🔴 Inline media %s 404: token=%s topilmadi yoki muddati o'tgan", method, _mask(token))
        _plain(handler, 404, "Inline media not found or expired", head)
        return
    file_path, content_type = resolved
    try:
        f = open(file_path, "rb")
    except OSError as exc:
        logger.warning("🔴 Inline media %s 404: token=%s fayl ochilmadi (%s)", method, _mask(token), type(exc).__name__)
        _plain(handler, 404, "Inline media not found or expired", head)
        return

    sent = 0
    try:
        size = os.fstat(f.fileno()).st_size
        rng = parse_range(handler.headers.get("Range", "") if getattr(handler, "headers", None) else "", size)
        if rng == "invalid":
            handler.send_response(416)
            handler.send_header("Content-Range", f"bytes */{size}")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            logger.warning("🔴 Inline media %s 416: token=%s size=%d", method, _mask(token), size)
            return
        if rng:
            start, end = rng
            status = 206
        else:
            start, end = 0, size - 1
            status = 200
        length = max(end - start + 1, 0) if size else 0

        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(length))
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Cache-Control", "public, max-age=300")
        if status == 206:
            handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        handler.end_headers()

        if not head and length:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(STREAM_CHUNK, remaining))
                if not chunk:
                    break
                handler.wfile.write(chunk)
                sent += len(chunk)
                remaining -= len(chunk)
        logger.info("📤 Inline media %s %d: token=%s type=%s bytes=%d/%d size=%d",
                    method, status, _mask(token), content_type, sent if not head else 0, length, size)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
        logger.info("ℹ️ Inline media: mijoz ulanishni uzdi token=%s (%s), yuborildi=%d", _mask(token), type(exc).__name__, sent)
        handler.close_connection = True
    except OSError as exc:
        logger.error("🔴 Inline media %s xatosi: token=%s %s: %s", method, _mask(token), type(exc).__name__, exc, exc_info=True)
        handler.close_connection = True
    finally:
        f.close()
