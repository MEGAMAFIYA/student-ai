"""My Kabinet PostgreSQL storage with complete, secret-safe diagnostics."""
import logging
import re
import uuid

import config

log = logging.getLogger(__name__)
_MAX_IMAGE_BYTES = 12 * 1024 * 1024


def is_configured() -> bool:
    ok = bool(config.USE_MY_CABINET_DB and config.MY_CABINET_DATABASE_URL and config.PUBLIC_BASE_URL)
    if not ok:
        missing = []
        if not config.MY_CABINET_DATABASE_URL:
            missing.append("MY_CABINET_DATABASE_URL")
        if not config.PUBLIC_BASE_URL:
            missing.append("PUBLIC_BASE_URL")
        log.warning("MY_CABINET_CONFIG_MISSING missing=%s", ",".join(missing) or "USE_MY_CABINET_DB")
    return ok


def _connect():
    if not config.MY_CABINET_DATABASE_URL:
        raise RuntimeError("MY_CABINET_DATABASE_URL is empty")
    import psycopg2
    log.debug("MY_CABINET_DB_CONNECT attempt")
    return psycopg2.connect(
        config.MY_CABINET_DATABASE_URL,
        connect_timeout=10,
        sslmode="require",
    )


def _ensure_table(conn):
    with conn.cursor() as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS my_cabinet_photos (
            photo_id VARCHAR(32) PRIMARY KEY,
            user_id BIGINT NOT NULL,
            image_data BYTEA NOT NULL,
            mime_type VARCHAR(40) NOT NULL DEFAULT 'image/jpeg',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )""")
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_my_cabinet_photos_user_created "
            "ON my_cabinet_photos(user_id, created_at DESC)"
        )
    conn.commit()


def save_photo(user_id: int, image_bytes: bytes, mime_type: str = "image/jpeg") -> tuple[str | None, str | None]:
    size = len(image_bytes) if image_bytes else 0
    log.info("MY_CABINET_UPLOAD_START user_id=%s bytes=%s mime=%s", user_id, size, mime_type)

    if not config.MY_CABINET_DATABASE_URL or not config.PUBLIC_BASE_URL:
        missing = []
        if not config.MY_CABINET_DATABASE_URL:
            missing.append("MY_CABINET_DATABASE_URL")
        if not config.PUBLIC_BASE_URL:
            missing.append("PUBLIC_BASE_URL")
        reason = "Missing environment: " + ",".join(missing)
        log.error("MY_CABINET_UPLOAD_FAILED user_id=%s reason=%s", user_id, reason)
        return None, reason

    if not image_bytes:
        log.error("MY_CABINET_UPLOAD_FAILED user_id=%s reason=empty_image", user_id)
        return None, "Rasm bo‘sh."
    if size > _MAX_IMAGE_BYTES:
        log.error("MY_CABINET_UPLOAD_FAILED user_id=%s reason=image_too_large bytes=%s max=%s",
                  user_id, size, _MAX_IMAGE_BYTES)
        return None, "Rasm 12 MB dan katta."

    if mime_type not in ("image/jpeg", "image/png", "image/webp"):
        log.warning("MY_CABINET_MIME_FALLBACK user_id=%s received=%s", user_id, mime_type)
        mime_type = "image/jpeg"

    photo_id = uuid.uuid4().hex
    conn = None
    try:
        conn = _connect()
        _ensure_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO my_cabinet_photos(photo_id,user_id,image_data,mime_type) "
                "VALUES(%s,%s,%s,%s)",
                (photo_id, int(user_id), psycopg2_binary(image_bytes), mime_type),
            )
        conn.commit()
        url = f"{config.PUBLIC_BASE_URL.rstrip('/')}/my-cabinet/photo/{photo_id}"
        log.info("MY_CABINET_UPLOAD_SUCCESS user_id=%s photo_id=%s bytes=%s",
                 user_id, photo_id, size)
        return url, None
    except Exception as exc:
        if conn:
            try:
                conn.rollback()
            except Exception:
                log.exception("MY_CABINET_ROLLBACK_FAILED user_id=%s", user_id)
        # Exception text is deliberately omitted: it can contain connection details.
        log.exception("MY_CABINET_UPLOAD_DB_ERROR user_id=%s exception_type=%s",
                      user_id, type(exc).__name__)
        return None, f"Database xatosi: {type(exc).__name__}"
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                log.exception("MY_CABINET_CONNECTION_CLOSE_FAILED user_id=%s", user_id)


def psycopg2_binary(data: bytes):
    from psycopg2 import Binary
    return Binary(data)


def list_user_photos(user_id: int) -> list[str]:
    if not config.MY_CABINET_DATABASE_URL or not config.PUBLIC_BASE_URL:
        log.warning("MY_CABINET_LIST_SKIPPED user_id=%s reason=configuration_missing", user_id)
        return []
    conn = None
    try:
        conn = _connect()
        _ensure_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT photo_id FROM my_cabinet_photos "
                "WHERE user_id=%s ORDER BY created_at ASC",
                (int(user_id),),
            )
            ids = [row[0] for row in cur.fetchall()]
        base = config.PUBLIC_BASE_URL.rstrip("/")
        log.info("MY_CABINET_LIST_SUCCESS user_id=%s count=%s", user_id, len(ids))
        return [f"{base}/my-cabinet/photo/{photo_id}" for photo_id in ids]
    except Exception as exc:
        log.exception("MY_CABINET_LIST_DB_ERROR user_id=%s exception_type=%s",
                      user_id, type(exc).__name__)
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                log.exception("MY_CABINET_LIST_CLOSE_FAILED user_id=%s", user_id)


def list_user_photo_blobs(user_id: int, limit: int = 30):
    """/my > 🖼 Suratlarimni ko'rish uchun: foydalanuvchining OXIRGI `limit` ta
    rasmi (eski → yangi tartibda) va jami rasmlar soni.
    Qaytaradi: ([(photo_id, bytes, mime, created_at), ...], total) yoki None (xato)."""
    if not config.MY_CABINET_DATABASE_URL:
        log.warning("MY_CABINET_BLOBS_SKIPPED user_id=%s reason=configuration_missing", user_id)
        return None
    conn = None
    try:
        conn = _connect()
        _ensure_table(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM my_cabinet_photos WHERE user_id=%s", (int(user_id),))
            total = int(cur.fetchone()[0])
            cur.execute(
                "SELECT photo_id,image_data,mime_type,created_at FROM ("
                "  SELECT photo_id,image_data,mime_type,created_at FROM my_cabinet_photos "
                "  WHERE user_id=%s ORDER BY created_at DESC LIMIT %s"
                ") t ORDER BY created_at ASC",
                (int(user_id), int(limit)),
            )
            rows = [(r[0], bytes(r[1]), r[2], r[3]) for r in cur.fetchall()]
        log.info("MY_CABINET_BLOBS_SUCCESS user_id=%s shown=%s total=%s", user_id, len(rows), total)
        return rows, total
    except Exception as exc:
        log.exception("MY_CABINET_BLOBS_DB_ERROR user_id=%s exception_type=%s", user_id, type(exc).__name__)
        return None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                log.exception("MY_CABINET_BLOBS_CLOSE_FAILED user_id=%s", user_id)


def delete_photo(user_id: int, photo_id: str):
    """Rasmni o'chiradi — FAQAT egasi (user_id mos kelsa). Boshqa birovning
    rasmini o'chirib bo'lmaydi.
    Qaytaradi: True — o'chirildi, False — topilmadi (allaqachon o'chirilgan yoki
    egasi boshqa), None — baza xatosi."""
    if not re.fullmatch(r"[a-f0-9]{32}", photo_id or ""):
        log.warning("MY_CABINET_DELETE_INVALID_ID user_id=%s", user_id)
        return False
    if not config.MY_CABINET_DATABASE_URL:
        log.error("MY_CABINET_DELETE_SKIPPED reason=configuration_missing")
        return None
    conn = None
    try:
        conn = _connect()
        _ensure_table(conn)
        with conn.cursor() as cur:
            cur.execute("DELETE FROM my_cabinet_photos WHERE photo_id=%s AND user_id=%s",
                        (photo_id, int(user_id)))
            deleted = cur.rowcount > 0
        conn.commit()
        log.info("MY_CABINET_DELETE user_id=%s photo_id=%s deleted=%s", user_id, photo_id, deleted)
        return deleted
    except Exception as exc:
        if conn:
            try:
                conn.rollback()
            except Exception:
                log.exception("MY_CABINET_DELETE_ROLLBACK_FAILED user_id=%s", user_id)
        log.exception("MY_CABINET_DELETE_DB_ERROR user_id=%s exception_type=%s", user_id, type(exc).__name__)
        return None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                log.exception("MY_CABINET_DELETE_CLOSE_FAILED user_id=%s", user_id)


def get_photo(photo_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", photo_id or ""):
        log.warning("MY_CABINET_GET_INVALID_ID")
        return None
    if not config.MY_CABINET_DATABASE_URL or not config.PUBLIC_BASE_URL:
        log.error("MY_CABINET_GET_SKIPPED reason=configuration_missing")
        return None
    conn = None
    try:
        conn = _connect()
        _ensure_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT image_data,mime_type FROM my_cabinet_photos WHERE photo_id=%s",
                (photo_id,),
            )
            row = cur.fetchone()
        if not row:
            log.warning("MY_CABINET_PHOTO_NOT_FOUND photo_id=%s", photo_id)
            return None
        log.info("MY_CABINET_GET_SUCCESS photo_id=%s", photo_id)
        return bytes(row[0]), row[1]
    except Exception as exc:
        log.exception("MY_CABINET_GET_DB_ERROR photo_id=%s exception_type=%s",
                      photo_id, type(exc).__name__)
        return None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                log.exception("MY_CABINET_GET_CLOSE_FAILED")


def serve_photo(handler) -> bool:
    from urllib.parse import urlsplit
    path = urlsplit(handler.path).path
    prefix = "/my-cabinet/photo/"
    if not path.startswith(prefix):
        return False
    photo = get_photo(path[len(prefix):])
    if not photo:
        handler.send_response(404)
        handler.end_headers()
        return True
    data, mime = photo
    handler.send_response(200)
    handler.send_header("Content-Type", mime)
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "private, max-age=3600")
    handler.end_headers()
    handler.wfile.write(data)
    return True
