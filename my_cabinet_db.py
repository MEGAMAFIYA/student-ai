"""My Kabinet uchun alohida PostgreSQL bazasi: foydalanuvchi rasmlarini BYTEA sifatida saqlaydi."""
import logging
import re
import uuid

import config

log = logging.getLogger(__name__)
_MAX_IMAGE_BYTES = 12 * 1024 * 1024

def is_configured() -> bool:
    return bool(config.USE_MY_CABINET_DB and config.PUBLIC_BASE_URL)

def _connect():
    if not is_configured():
        raise RuntimeError("MY_CABINET_DATABASE_URL sozlanmagan")
    import psycopg2
    return psycopg2.connect(config.MY_CABINET_DATABASE_URL, connect_timeout=10, sslmode="require")

def _ensure_table(conn):
    with conn.cursor() as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS my_cabinet_photos (
            photo_id VARCHAR(32) PRIMARY KEY,
            user_id BIGINT NOT NULL,
            image_data BYTEA NOT NULL,
            mime_type VARCHAR(40) NOT NULL DEFAULT 'image/jpeg',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )""")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_my_cabinet_photos_user_created ON my_cabinet_photos(user_id, created_at DESC)")
    conn.commit()

def save_photo(user_id: int, image_bytes: bytes, mime_type: str = "image/jpeg") -> tuple[str | None, str | None]:
    if not is_configured():
        return None, "MY_CABINET_DATABASE_URL yoki PUBLIC_BASE_URL sozlanmagan."
    if not image_bytes or len(image_bytes) > _MAX_IMAGE_BYTES:
        return None, "Rasm bo‘sh yoki 12 MB dan katta."
    if mime_type not in ("image/jpeg", "image/png", "image/webp"):
        mime_type = "image/jpeg"
    photo_id = uuid.uuid4().hex
    conn = None
    try:
        conn = _connect(); _ensure_table(conn)
        with conn.cursor() as cur:
            cur.execute("INSERT INTO my_cabinet_photos(photo_id,user_id,image_data,mime_type) VALUES(%s,%s,%s,%s)",
                        (photo_id, int(user_id), psycopg2_binary(image_bytes), mime_type))
        conn.commit()
        base = config.PUBLIC_BASE_URL.rstrip("/")
        return f"{base}/my-cabinet/photo/{photo_id}", None
    except Exception as exc:
        if conn:
            try: conn.rollback()
            except Exception: pass
        log.exception("My Kabinet rasm bazasiga yozishda xato (user_id=%s)", user_id)
        return None, f"Database xatosi: {type(exc).__name__}"
    finally:
        if conn:
            try: conn.close()
            except Exception: pass

def psycopg2_binary(data: bytes):
    from psycopg2 import Binary
    return Binary(data)

def list_user_photos(user_id: int) -> list[str]:
    if not is_configured() or not config.PUBLIC_BASE_URL:
        return []
    conn = None
    try:
        conn = _connect(); _ensure_table(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT photo_id FROM my_cabinet_photos WHERE user_id=%s ORDER BY created_at ASC", (int(user_id),))
            ids = [r[0] for r in cur.fetchall()]
        base = config.PUBLIC_BASE_URL.rstrip("/")
        return [f"{base}/my-cabinet/photo/{photo_id}" for photo_id in ids]
    except Exception:
        log.exception("My Kabinet rasmlarini o‘qishda xato (user_id=%s)", user_id)
        return []
    finally:
        if conn:
            try: conn.close()
            except Exception: pass

def get_photo(photo_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", photo_id or "") or not is_configured():
        return None
    conn = None
    try:
        conn = _connect(); _ensure_table(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT image_data,mime_type FROM my_cabinet_photos WHERE photo_id=%s", (photo_id,))
            row = cur.fetchone()
            return (bytes(row[0]), row[1]) if row else None
    except Exception:
        log.exception("My Kabinet rasmini olishda xato (photo_id=%s)", photo_id)
        return None
    finally:
        if conn:
            try: conn.close()
            except Exception: pass

def serve_photo(handler) -> bool:
    from urllib.parse import urlsplit
    path = urlsplit(handler.path).path
    prefix = "/my-cabinet/photo/"
    if not path.startswith(prefix): return False
    photo = get_photo(path[len(prefix):])
    if not photo:
        handler.send_response(404); handler.end_headers(); return True
    data, mime = photo
    handler.send_response(200)
    handler.send_header("Content-Type", mime)
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "private, max-age=3600")
    handler.end_headers(); handler.wfile.write(data)
    return True
