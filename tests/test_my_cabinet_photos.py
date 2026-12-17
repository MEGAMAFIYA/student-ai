"""🗂 /my > Suratlarimni ko'rish va 🗑 o'chirish — mantiq testlari (Telegram va baza soxta)."""
import asyncio
import datetime
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, ".")
from _stub_telegram import install_stubs
install_stubs()

# Loyiha stub'ida yetishmaydigan nomlarni to'ldiramiz (faqat import o'tishi uchun)
import types as _t
_tg = sys.modules["telegram"]
for _n in ("Update",):
    if not hasattr(_tg, _n):
        setattr(_tg, _n, type(_n, (), {}))
for _mod, _names in (("telegram.constants", ("ParseMode",)), ("telegram.ext", ("ContextTypes",))):
    _m = sys.modules.get(_mod) or _t.ModuleType(_mod)
    sys.modules[_mod] = _m
    for _n in _names:
        if not hasattr(_m, _n):
            setattr(_m, _n, SimpleNamespace(MARKDOWN="Markdown", HTML="HTML", DEFAULT_TYPE=None) if _n != "ContextTypes" else SimpleNamespace(DEFAULT_TYPE=None))

# Og'ir bog'liqliklar (Google/AI kutubxonalari) bu testga kerak emas — yengil soxta modullar
for _name in ("ai_clients", "image_clients", "user_ai_keys"):
    sys.modules.setdefault(_name, _t.ModuleType(_name))
_dev = _t.ModuleType("handlers.developer")
_dev._esc = lambda x: str(x)
_dev._provider_label = lambda x: str(x)
_dev._mask_key = lambda x: str(x)
sys.modules["handlers.developer"] = _dev

import github_storage
import my_cabinet_db
from handlers import my_cabinet as mc

PID = lambda n: f"{n:032x}"


class FakeMsg:
    def __init__(self, chat_id=1):
        self.chat_id = chat_id
        self.deleted = False

    async def delete(self):
        self.deleted = True


class FakeQuery:
    def __init__(self, data):
        self.data = data
        self.message = FakeMsg()
        self.answers, self.edits = [], []

    async def answer(self, text=None, show_alert=False):
        self.answers.append(text)

    async def edit_message_text(self, text, **kw):
        self.edits.append((text, kw))

    async def edit_message_caption(self, **kw):
        self.edits.append(("caption", kw))


class FakeBot:
    def __init__(self):
        self.photos, self.texts = [], []

    async def send_photo(self, chat_id, photo, caption=None, reply_markup=None):
        self.photos.append((caption, reply_markup, photo.read()))

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.texts.append((text, reply_markup))


def mkupdate(data, uid=7):
    return SimpleNamespace(callback_query=FakeQuery(data), effective_user=SimpleNamespace(id=uid))


def cbdata(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


class PhotosViewTests(unittest.TestCase):
    def test_menu_has_photos_button(self):
        self.assertIn("mycab:photos", cbdata(mc._main_menu_keyboard()))

    def test_sends_each_photo_with_delete_button_and_back_at_bottom(self):
        now = datetime.datetime(2026, 12, 17, 18, 0)
        rows = [(PID(1), b"AAA", "image/jpeg", now), (PID(2), b"BBB", "image/png", now)]
        upd = mkupdate("mycab:photos")
        ctx = SimpleNamespace(user_data={}, bot=FakeBot())
        with patch.object(github_storage, "is_configured", return_value=True), \
             patch.object(github_storage, "list_user_photo_blobs", return_value=(rows, 2)):
            asyncio.run(mc.my_cabinet_callback(upd, ctx))
        self.assertEqual([p[2] for p in ctx.bot.photos], [b"AAA", b"BBB"])
        self.assertEqual(cbdata(ctx.bot.photos[0][1]), [f"mycab:pdel:{PID(1)}"])
        self.assertEqual(cbdata(ctx.bot.photos[1][1]), [f"mycab:pdel:{PID(2)}"])
        self.assertTrue(all(len(c.encode()) <= 64 for p in ctx.bot.photos for c in cbdata(p[1])))
        self.assertEqual(cbdata(ctx.bot.texts[-1][1]), ["mycab:back"])  # eng pastda — orqaga
        self.assertNotIn("photos_sending", ctx.user_data)

    def test_empty_list_shows_message_and_back(self):
        upd = mkupdate("mycab:photos")
        ctx = SimpleNamespace(user_data={}, bot=FakeBot())
        with patch.object(github_storage, "is_configured", return_value=True), \
             patch.object(github_storage, "list_user_photo_blobs", return_value=([], 0)):
            asyncio.run(mc.my_cabinet_callback(upd, ctx))
        self.assertIn("Hali surat", upd.callback_query.edits[-1][0])
        self.assertEqual(cbdata(upd.callback_query.edits[-1][1]["reply_markup"]), ["mycab:back"])
        self.assertEqual(ctx.bot.photos, [])

    def test_db_error_reports_and_keeps_back(self):
        upd = mkupdate("mycab:photos")
        ctx = SimpleNamespace(user_data={}, bot=FakeBot())
        with patch.object(github_storage, "is_configured", return_value=True), \
             patch.object(github_storage, "list_user_photo_blobs", return_value=None):
            asyncio.run(mc.my_cabinet_callback(upd, ctx))
        self.assertIn("olib bo'lmadi", upd.callback_query.edits[-1][0])
        self.assertNotIn("photos_sending", ctx.user_data)

    def test_double_tap_does_not_duplicate(self):
        upd = mkupdate("mycab:photos")
        ctx = SimpleNamespace(user_data={"photos_sending": True}, bot=FakeBot())
        with patch.object(github_storage, "is_configured", return_value=True):
            asyncio.run(mc.my_cabinet_callback(upd, ctx))
        self.assertEqual(ctx.bot.photos, [])


class PhotosDeleteTests(unittest.TestCase):
    def test_delete_removes_message_and_uses_caller_id(self):
        upd = mkupdate(f"mycab:pdel:{PID(5)}", uid=42)
        with patch.object(github_storage, "delete_user_photo", return_value=True) as d:
            asyncio.run(mc.my_cabinet_callback(upd, SimpleNamespace(user_data={}, bot=FakeBot())))
        d.assert_called_once_with(42, PID(5))  # egasi = bosgan odam
        self.assertTrue(upd.callback_query.message.deleted)

    def test_already_deleted_still_clears_message(self):
        upd = mkupdate(f"mycab:pdel:{PID(5)}")
        with patch.object(github_storage, "delete_user_photo", return_value=False):
            asyncio.run(mc.my_cabinet_callback(upd, SimpleNamespace(user_data={}, bot=FakeBot())))
        self.assertTrue(upd.callback_query.message.deleted)
        self.assertIn("allaqachon", upd.callback_query.answers[-1])

    def test_db_error_keeps_message(self):
        upd = mkupdate(f"mycab:pdel:{PID(5)}")
        with patch.object(github_storage, "delete_user_photo", return_value=None):
            asyncio.run(mc.my_cabinet_callback(upd, SimpleNamespace(user_data={}, bot=FakeBot())))
        self.assertFalse(upd.callback_query.message.deleted)


class DbDeleteTests(unittest.TestCase):
    def test_invalid_id_rejected_without_db(self):
        with patch.object(my_cabinet_db, "_connect", side_effect=AssertionError("DB'ga tegmasligi kerak")):
            self.assertFalse(my_cabinet_db.delete_photo(1, "x'; DROP TABLE"))

    def test_sql_filters_by_owner(self):
        calls = []

        class Cur:
            rowcount = 0
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def execute(self, sql, params=None): calls.append((sql, params))

        class Conn:
            def cursor(self): return Cur()
            def commit(self): pass
            def rollback(self): pass
            def close(self): pass

        with patch.object(my_cabinet_db, "_connect", return_value=Conn()), \
             patch.object(my_cabinet_db.config, "MY_CABINET_DATABASE_URL", "postgres://x"):
            res = my_cabinet_db.delete_photo(9, PID(3))
        sql, params = calls[-1]
        self.assertIn("user_id=%s", sql)
        self.assertEqual(params, (PID(3), 9))
        self.assertIs(res, False)  # rowcount 0 → boshqa birovniki / topilmadi


if __name__ == "__main__":
    unittest.main()
