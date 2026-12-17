"""Legacy-compatible wrapper: kabinet rasmlari endi alohida My Kabinet PostgreSQL bazasida saqlanadi."""
import logging
import my_cabinet_db

logger = logging.getLogger(__name__)

def is_configured() -> bool:
    return my_cabinet_db.is_configured()

def upload_user_photo(user_id: int, image_bytes: bytes) -> tuple[str | None, str | None]:
    return my_cabinet_db.save_photo(user_id, image_bytes)

def list_user_photos(user_id: int) -> list[str]:
    return my_cabinet_db.list_user_photos(user_id)

def list_user_photo_blobs(user_id: int, limit: int = 30):
    return my_cabinet_db.list_user_photo_blobs(user_id, limit)

def delete_user_photo(user_id: int, photo_id: str):
    return my_cabinet_db.delete_photo(user_id, photo_id)
