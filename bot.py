"""
🤖 Talaba AI — ko'p funksiyali Telegram bot.
Har bir funksiya (Universal chat, Kurs ishi, Tarjima, Suratlarni PDF qilish,
PDF tahrirlash, Qo'llanma tayyorlash) o'ziga alohida sozlanadigan AI (Gemini /
Groq / bepul zaxira) bilan ishlaydi. Render Free Web Service uchun HTTP
health-check server ham ishga tushiriladi.
"""

import asyncio
import base64
import json
import logging
import mimetypes
import os
import re
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from threading import Thread, Timer
from urllib.parse import urlparse, parse_qs

import telegram.error
from telegram import Update, BotCommand, BotCommandScopeDefault, BotCommandScopeAllGroupChats, BotCommandScopeChat, InlineQueryResultPhoto
import business_storage
from telegram.ext import (
    Application,
    ApplicationBuilder,
    ApplicationHandlerStop,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ConversationHandler,
    InlineQueryHandler,
    ChosenInlineResultHandler,
    ChatMemberHandler,
    BusinessConnectionHandler,
    TypeHandler,
    filters,
)

import config
import hisobchi
import storage
from config import TELEGRAM_TOKEN, PUBLIC_BASE_URL
import pending_input
import cancel_registry
import wallet
import webapp_security
import mobile_auth
import mobile_api
import inline_media
import movie_watch
import museum
import render_keepalive
import game
import chat_games
import drawing_game
import puzzle_master
import my_cabinet_db
from handlers import business_autoreply, al_yordamchi
from handlers import (
    menu, universal_chat, course_work, ai_image, translate as translate_handler, images_to_pdf,
    edit_pdf, guide, inline_query, developer, pptx_gen, essay, quiz, solve, summarize, managed_tests,
    grammar, citation, my_files, reminders, voice, wallet_ui, tabrik, rasim,
    vid, qoshiq, kino, hisobchi_cmd, mention_dispatch, pro_tabrik, my_cabinet, payment_notify, payment_auto,
)
from pdf_tools import make_pdf

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
# httpx/telegram kutubxonalari har 10 soniyada "getUpdates" so'rovini INFO
# darajasida yozib, logni to'ldirib yuboradi va botning O'Z harakatlari
# (kurs ishi bosqichlari, AI chaqiruvlari) shular orasida ko'zdan yo'qoladi.
# Shuning uchun bu kutubxonalarni WARNING darajasiga tushiramiz — faqat
# haqiqiy xatoliklar ko'rinadi, muvaffaqiyatli getUpdates spami yo'qoladi.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("telegram").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)
business_logger = logging.getLogger("business_autoreply")

# Telegram Business Auto Reply uchun alohida aylanuvchi log fayli.
# Shu yozuvlar stdout'ga ham chiqadi (Render/Replit loglarida ko'rinadi).
try:
    from logging.handlers import RotatingFileHandler
    os.makedirs("logs", exist_ok=True)
    _business_log_handler = RotatingFileHandler(
        os.getenv("BUSINESS_AUTOREPLY_LOG_FILE", "logs/business_autoreply.log"),
        maxBytes=3 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    _business_log_handler.setFormatter(logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    ))
    _business_logger = business_logger
    _business_logger.setLevel(logging.INFO)
    if not any(
        isinstance(h, RotatingFileHandler)
        and getattr(h, "baseFilename", "").endswith("business_autoreply.log")
        for h in _business_logger.handlers
    ):
        _business_logger.addHandler(_business_log_handler)
    _business_logger.propagate = True
    _business_logger.info("BUSINESS_AUTOREPLY_LOGGER_READY file=%s",
                          _business_log_handler.baseFilename)

    _al_logger = logging.getLogger("al_yordamchi")
    _al_logger.setLevel(logging.INFO)
    _al_log_handler = RotatingFileHandler(
        os.getenv("AL_YORDAMCHI_LOG_FILE", "logs/al_yordamchi.log"),
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    _al_log_handler.setFormatter(logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    ))
    if not any(
        isinstance(h, RotatingFileHandler)
        and getattr(h, "baseFilename", "").endswith("al_yordamchi.log")
        for h in _al_logger.handlers
    ):
        _al_logger.addHandler(_al_log_handler)
    _al_logger.propagate = True
    _al_logger.info("AL_YORDAMCHI_LOGGER_READY file=%s", _al_log_handler.baseFilename)
except Exception:
    logger.exception("BUSINESS_AUTOREPLY_FILE_LOGGER_INIT_FAILED; stdout logging remains active")


async def _track_user_message(update, context):
    """Har qanday oddiy Telegram xabaridan foydalanuvchi profilini saqlaydi.
    Handler block=False bo'lgani uchun asosiy funksiyalarni kutdirmaydi."""
    user = getattr(update, "effective_user", None)
    if not user:
        return
    # /start oldidan ro'yxatni tekshirish imkonini beramiz: shu sababli
    # /start xabari aynan shu handlerda oldindan qayd etilmaydi.
    message = getattr(update, "message", None)
    first_token = str(getattr(message, "text", "") or "").split(maxsplit=1)[:1]
    if message and first_token and (first_token[0].lower() == "/start" or first_token[0].lower().startswith("/start@")):
        return
    try:
        storage.record_user(
            user.id,
            getattr(user, "username", "") or "",
            getattr(user, "first_name", "") or "",
            getattr(user, "last_name", "") or "",
        )
    except Exception as exc:
        logger.debug("Foydalanuvchi profilini saqlashda xato: %s", exc)


async def _track_user_callback(update, context):
    await _track_user_message(update, context)


async def _track_user_inline(update, context):
    await _track_user_message(update, context)


BOT_COMMANDS = [
    BotCommand("start", "Botni ishga tushirish / asosiy menyu"),
    BotCommand("tabrik", "🎁 Chiroyli tabrik xabari yuborish"),
    BotCommand("rasim", "🎨 Mini App orqali rasm chizish"),
    BotCommand("muzey", "🏛 3D xotiralar muzeyi"),
    BotCommand("vid", "🎬 Video yuklab olish (havola bilan)"),
    # Eslatma: Telegram "/" buyruqlar ro'yxatida apostrofli nomlarga ruxsat
    # bermaydi, shuning uchun shu yerda ASCII "qoshiq" ko'rsatiladi — lekin
    # "/qo'shiq" (apostrof bilan) ham xuddi shunday ishlaydi (handlers/qoshiq.py).
    BotCommand("qoshiq", "🎵 Qo'shiq qidirish va yuborish"),
    BotCommand("kino", "🎬 Kino katalogi"),
    BotCommand("pro", "💎 Shaxsiy rasmli tabriknoma (Pro)"),
    BotCommand("my", "👤 Mening kabinetim"),
    BotCommand("yoqish", "Guruhda Universal chatni yoqish"),
    BotCommand("ochirish", "Guruhda Universal chatni o'chirish"),
    BotCommand("cancel", "Joriy amalni bekor qilish"),
]


async def _post_init(application):
    """Telegram '/' tugmasi bosilganda ko'rinadigan buyruqlar ro'yxatini o'rnatadi
    (shaxsiy chatlar va guruhlar uchun alohida-alohida). /developer buyrug'i
    BUNGA QO'SHILMAYDI — u faqat config.ADMIN_IDS ichidagi foydalanuvchilarning
    shaxsiy '/' menyusida (BotCommandScopeChat orqali) alohida ko'rsatiladi,
    boshqa hech kimga (oddiy foydalanuvchi yoki guruhlarga) ko'rinmaydi."""
    # 🖼 Slayd previewlarini fon oqimida oldindan tayyorlash (bot ishga tushishini kechiktirmaydi).
    if os.getenv("SLIDE_PREVIEW_PREWARM", "1").lower() in ("1", "true", "yes"):
        try:
            import threading
            import slide_previews
            threading.Thread(target=slide_previews.prewarm, name="slide-preview-prewarm", daemon=True).start()
        except Exception as e:
            logger.warning(f"🖼 Preview prewarm ishga tushmadi (muhim emas): {e}")

    logger.info("BOT_POST_INIT_START business_auto_reply_diagnostics=enabled")
    try:
        await application.bot.set_my_commands(BOT_COMMANDS, scope=BotCommandScopeDefault())
        logger.info("BOT_DEFAULT_COMMANDS_SET_OK count=%s", len(BOT_COMMANDS))
    except Exception:
        logger.exception("BOT_DEFAULT_COMMANDS_SET_FAILED")
    try:
        await application.bot.set_my_commands(BOT_COMMANDS, scope=BotCommandScopeAllGroupChats())
        logger.info("BOT_GROUP_COMMANDS_SET_OK count=%s", len(BOT_COMMANDS))
    except Exception:
        logger.exception("BOT_GROUP_COMMANDS_SET_FAILED")

    # 🧭 "@Bot /vid ..." kabi mention orqali kelgan buyruqlarni aniqlash
    # uchun HAQIQIY (Telegram tomonidan tasdiqlangan) bot username kerak —
    # config.BOT_USERNAME_FALLBACK faqat shu so'rov muvaffaqiyatsiz bo'lsa
    # ishlatiladi.
    try:
        me = await application.bot.get_me()
        if me and me.username:
            mention_dispatch.set_bot_username(me.username)
            drawing_game.set_bot_username(me.username)
            try:
                import game as _game_mod
                _game_mod.set_bot_username(me.username)
            except Exception:
                pass
    except Exception as e:
        logger.warning(f"🧭 Bot username'ni get_me() orqali olishda xato (fallback ishlatiladi): {e}")

    if config.ADMIN_IDS:
        admin_commands = BOT_COMMANDS + [
            BotCommand("developer", "🔧 AI sozlamalari (faqat admin)"),
            BotCommand("hisobchi", "🧮 Bot hisoboti (faqat admin)"),
        ]
        for admin_id in config.ADMIN_IDS:
            try:
                await application.bot.set_my_commands(
                    admin_commands, scope=BotCommandScopeChat(chat_id=admin_id)
                )
            except Exception as e:
                logger.warning(f"/developer buyrug'ini admin ({admin_id}) uchun o'rnatishda xato: {e}")

    # ⏰ Bot ishga tushganda (har qayta deployda ham) storage'da saqlangan
    # BARCHA eslatmalarni qayta rejalashtiramiz — shu orqali eslatmalar
    # deploy/restart paytida yo'qolmaydi (handlers/reminders.py'dagi izohga qarang).
    try:
        reminders.reschedule_all(application)
    except Exception as e:
        logger.error(f"⏰ Eslatmalarni qayta rejalashtirishda xato: {type(e).__name__}: {e}", exc_info=True)

    # ☁️ Deploy xabarnomasi: bot o'z deployi sabab qayta ishga tushgan bo'lsa,
    # storage'da qolgan deploy kuzatuvlarini qayta tiklaymiz.
    try:
        developer.resume_render_deploy_notifications(application)
    except Exception as e:
        logger.error("☁️ Deploy kuzatuvini tiklashda xato: %s", e, exc_info=True)

    # 😴 Render "Uxlamaslik": /developer > RENDER orqali yoqilgan servislarga
    # har 5 daqiqada so'rov yuborib turadigan fon tsikli (ro'yxat storage'da
    # saqlanadi, shuning uchun deploy/restartdan keyin ham davom etadi).
    try:
        render_keepalive.start()
    except Exception as e:
        logger.error(f"😴 Render keep-alive tsiklini ishga tushirishda xato: {type(e).__name__}: {e}", exc_info=True)

    # 📢 Guruh reklamalari (/developer > 📢 Reklama): saqlangan hammasini tiklaymiz.
    try:
        from handlers import ads as ads_scheduler
        ads_scheduler.reschedule_all(application)
    except Exception as e:
        logger.error(f"📢 Reklamalarni qayta rejalashtirishda xato: {type(e).__name__}: {e}", exc_info=True)

    # 🤖 Bot ishga tushganda (har qayta deployda ham) storage'da saqlangan
    # BARCHA 'auto_hold' to'lovlarni qayta rejalashtiramiz — shu orqali
    # 1 soatlik avtomatik qabul muddati deploy/restart paytida yo'qolmaydi
    # (handlers/payment_auto.py'dagi izohga qarang).
    try:
        payment_auto.reschedule_all(application)
    except Exception as e:
        logger.error(f"🤖 To'lovlarni qayta rejalashtirishda xato: {type(e).__name__}: {e}", exc_info=True)


    # Bot yangilangandan keyin avvaldan ulangan Business akkauntlari uchun
    # /bossiyons menyu buyrug'ini ham qayta tiklaymiz.
    try:
        active_connections = business_storage.get_active_connections()
        business_logger.info("BUSINESS_STARTUP_RESTORE_BEGIN active_connections=%s",
                    len(active_connections))
        for connection in active_connections:
            owner_id = connection.get("user_id")
            connection_id = connection.get("connection_id")
            if owner_id:
                business_logger.info(
                    "BUSINESS_STARTUP_RESTORE_CONNECTION user_id=%s connection_id=%s",
                    owner_id, connection_id,
                )
                ok = await business_autoreply.ensure_command_visible(
                    application.bot, int(owner_id)
                )
                business_logger.info(
                    "BUSINESS_STARTUP_RESTORE_RESULT user_id=%s success=%s",
                    owner_id, ok,
                )
            else:
                business_logger.error("BUSINESS_STARTUP_RESTORE_SKIP reason=MISSING_USER_ID entry=%s",
                             {k: v for k, v in connection.items() if k != "connection_id"})
        business_logger.info("BUSINESS_STARTUP_RESTORE_FINISHED")
    except Exception as e:
        business_logger.exception("BUSINESS_STARTUP_RESTORE_FAILED error=%s", e)


async def _on_business_message(update, context):
    """📨 Connected Business account chatidagi incoming xabarni qayd etadi.

    Telegram Business `can_reply` huquqi aynan oxirgi 24 soatda incoming
    xabar bo'lgan private chatlarga bog'langan. `/tabrik` inline tugmasi
    bosilganda callback ichida `chat_id` kelmagani uchun shu update orqali
    peerning haqiqiy chat_id'sini oldindan saqlab boramiz.
    """
    message = update.business_message
    if message is None:
        business_logger.warning("BUSINESS_MESSAGE_UPDATE_EMPTY update_id=%s", update.update_id)
        return
    business_logger.info(
        "BUSINESS_MESSAGE_UPDATE_RECEIVED update_id=%s connection_id=%s chat_id=%s chat_type=%s",
        update.update_id, getattr(message, "business_connection_id", None),
        getattr(getattr(message, "chat", None), "id", None),
        getattr(getattr(message, "chat", None), "type", None),
    )
    if not message.business_connection_id or not message.chat:
        business_logger.error("BUSINESS_MESSAGE_UPDATE_INVALID update_id=%s", update.update_id)
        return
    business_storage.record_business_message(
        message.business_connection_id,
        message.chat.id,
        getattr(message, "date", None),
    )
    # AL YORDAMCHI yoqilgan foydalanuvchida u eski statik auto-reply'dan
    # ustun turadi. True qaytsa, update boshqa Business javobiga o'tmaydi.
    handled_by_ai = await al_yordamchi.process_business_message(message, context)
    if handled_by_ai:
        return
    await business_autoreply.process_business_message(message, context)


async def _on_business_connection(update, context):
    """📇 `business_connection` update — bot Telegram Business orqali
    ulanganda, uzilganda yoki huquqlari o'zgarganda keladi (uch holatni
    ham Telegram xuddi shu update turi orqali, `is_enabled` maydoni bilan
    farqlab yuboradi). Ma'lumot restart-safe saqlanadi (business_storage.py).
    """
    conn = update.business_connection
    if conn is None:
        business_logger.error("BUSINESS_CONNECTION_UPDATE_EMPTY update_id=%s", update.update_id)
        return
    business_logger.info(
        "BUSINESS_CONNECTION_UPDATE_RECEIVED update_id=%s user_id=%s connection_id=%s "
        "is_enabled=%s rights=%s",
        update.update_id, getattr(conn.user, "id", None), conn.id,
        conn.is_enabled, getattr(conn, "rights", None),
    )
    try:
        business_storage.save_connection(conn)
        business_logger.info(
            "BUSINESS_CONNECTION_PERSISTED user_id=%s connection_id=%s enabled=%s",
            conn.user.id, conn.id, conn.is_enabled,
        )
    except Exception:
        business_logger.exception(
            "BUSINESS_CONNECTION_PERSIST_FAILED user_id=%s connection_id=%s",
            conn.user.id, conn.id,
        )
        raise
    if conn.is_enabled:
        ok = await business_autoreply.ensure_command_visible(context.bot, conn.user.id)
        business_logger.info(
            "BUSINESS_CONNECTION_COMMAND_MENU_RESULT user_id=%s success=%s",
            conn.user.id, ok,
        )
    else:
        business_logger.warning(
            "BUSINESS_CONNECTION_DISABLED user_id=%s connection_id=%s",
            conn.user.id, conn.id,
        )


async def _intercept_pro_test_answer(update, context):
    """🛡️ \"/test pro\" javobini HAR QANDAY boshqa handlerdan OLDIN ushlaydi.

    MUAMMO: botdagi 15+ ta ConversationHandler'ning birortasida ham
    `conversation_timeout` yo'q — ya'ni foydalanuvchi biror wizard'ni
    (masalan /tabrik, /rasim, /vid, /pptx va h.k.) boshlab, TUGATMASDAN
    tashlab ketsa, o'sha holat o'sha (chat, user) juftligi uchun ABADIY
    \"faol\" bo'lib qoladi. ConversationHandler'lar bu botda
    `MessageHandler(filters.TEXT & ~filters.COMMAND, ...)`dan foydalanadi —
    demak keyinchalik yuborilgan HAR QANDAY oddiy matn (jumladan \"test
    pro\" rejimidagi savolga javob) o'sha eski, aloqasiz wizard holatiga
    \"yutilib\" ketadi va handlers/managed_tests.py hech qachon uni
    ko'rmaydi (buning uchun handlers/universal_chat.py hatto chaqirilmaydi,
    chunki ConversationHandler'lar bot.py'da undan OLDIN, group=0'da
    ro'yxatdan o'tgan — PTB har bir guruhda faqat BIRINCHI mos handlerni
    ishlatadi).

    YECHIM: shu handler group=-1 (ya'ni barcha group=0 handlerlardan,
    jumladan barcha ConversationHandler'lardan OLDIN) ishlaydi. Agar
    foydalanuvchi aynan \"test pro\" javobini kutayotgan bo'lsa — javob
    shu yerda ushlanadi va ApplicationHandlerStop bilan pastdagi barcha
    handlerlar (jumladan eskirib qolgan ConversationHandler holati)
    to'liq o'tkazib yuboriladi, shu bilan javob ikki marta qayta
    ishlanishining (yoki umuman ko'rinmay qolishining) oldi olinadi.
    Aks holda (kutilayotgan javob yo'q) — hech narsa qilmaydi, xabar
    odatdagidek pastga (group=0) o'tadi."""
    if not update.message or not update.effective_user:
        return
    if managed_tests.is_waiting_text_answer(context):
        await managed_tests.handle_pro_text_answer(update, context)
        raise ApplicationHandlerStop


async def _clear_pending_on_other_command(update, context):
    """"/qo'shiq" yoki "/vid" argumentsiz yuborilib, bot navbatdagi
    xabarni kutayotgan bo'lsa-yu, foydalanuvchi shu o'rniga BOSHQA
    buyruq ("/start", "/vid", "/help" va h.k.) yuborsa — eski kutish
    holati shu yerda bekor qilinadi (guruh=-1: har doim eng BIRINCHI
    ishlaydi, keyin oddiy add_handler(group=0) navbati bilan tegishli
    buyruq handleri — masalan CommandHandler("vid", ...) — normal davom
    etadi). Agar aynan "/qoshiq" yoki "/vid" qayta yuborilgan bo'lsa, bu
    shunchaki eski holatni tozalaydi — tegishli handler o'zi kerak
    bo'lsa YANGI kutish holatini qayta o'rnatadi, hech qanday
    ziddiyat yo'q."""
    if not update.message or not update.effective_chat or not update.effective_user:
        return
    pending_input.clear_pending(update.effective_chat.id, update.effective_user.id)


async def _al_private_text_router(update, context):
    """AL setup yoki AL private chat xabarini boshqa AI handlerlariga o'tkazmaydi."""
    handled = await al_yordamchi.receive_setup_text(update, context)
    if handled:
        logger.info(
            "AL_SETUP_INPUT_CONSUMED update_id=%s user_id=%s; downstream_handlers=STOPPED",
            getattr(update, "update_id", None),
            getattr(getattr(update, "effective_user", None), "id", None),
        )
        raise ApplicationHandlerStop


async def _error_handler(update, context):
    """Har qanday kutilmagan xatoni ushlaydi va logga yozadi — shu orqali
    foydalanuvchi hech qanday xabarsiz "osilib" qolmaydi, aksincha aniq
    xato xabarini oladi."""
    logger.error("Kutilmagan xato yuz berdi:", exc_info=context.error)
    try:
        if update and getattr(update, "effective_message", None):
            await update.effective_message.reply_text(
                "❌ Kutilmagan xatolik yuz berdi. Iltimos, qayta urinib ko'ring "
                "yoki /start bilan boshidan boshlang."
            )
    except Exception:
        pass


# ============================================================
# RENDER HTTP HEALTH SERVER + INLINE PLACEHOLDER PDF
# ============================================================
# Inline rejimda "kurs ishi" so'ralganda, Telegram'ga darhol (AI hali javob
# bermasdan turib) bitta "hujjat turidagi" natija ko'rsatishimiz kerak —
# aks holda keyinchalik uni haqiqiy PDF bilan almashtirib bo'lmaydi (Telegram
# matn xabarini hujjatga aylantirishga ruxsat bermaydi, lekin hujjatni
# boshqa hujjatga almashtirishga ruxsat beradi). Shuning uchun shu yerda
# kichik "⏳ tayyorlanmoqda..." PDF generatsiya qilib, health-server orqali
# ochiq (https) manzildan xizmat qilamiz — Telegram uni o'sha yerdan bir
# marta yuklab oladi.

_PLACEHOLDER_PDF_BYTES: bytes = b""
_PLACEHOLDER_PDF_PATH = "/placeholder.pdf"
# 🎨 Inline "rasm ..." uchun vaqtinchalik rasm (InlineQueryResultPhoto URL talab qiladi).
_PLACEHOLDER_IMG_BYTES: bytes = b""
_PLACEHOLDER_IMG_PATH = "/placeholder.png"


def _build_placeholder_png() -> bytes:
    try:
        import io as _io
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (512, 512), (42, 111, 176))
        d = ImageDraw.Draw(img)
        d.ellipse((176, 176, 336, 336), outline=(255, 255, 255), width=10)
        d.polygon([(226, 216), (226, 296), (296, 256)], fill=(255, 255, 255))
        buf = _io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception as e:
        logger.error(f"Placeholder rasm yaratishda xato: {e}")
        return b""

# ============================================================
# 💎 Inline "/pro" boshlang'ich audio xabari uchun (pro_tabrik_business.py)
# ============================================================
# InlineQueryResultAudio `audio_url` talab qiladi (fayl baytlarini
# to'g'ridan-to'g'ri biriktirib bo'lmaydi) — shuning uchun yuqoridagi
# placeholder PDF bilan BIR XIL naqsh: audio faylni shu health-server
# orqali ochiq (https) manzildan xizmat qilamiz. Fayl topilmasa (hali
# joylanmagan bo'lsa), bo'sh bayt bilan qoladi — HealthHandler.do_GET
# buni graceful 404'ga aylantiradi, handlers/inline_query.py esa
# pro_tabrik_business.audio_available()ni oldindan tekshirib, audio
# yo'q bo'lsa oddiy matn+tugma natijasiga qaytadi (7-band: audio
# ishlamasa ham oqim to'xtamasin).
_PRO_AUDIO_BYTES: bytes = b""
_PRO_AUDIO_PATH = "/pro_audio.mp3"


def _load_pro_audio_bytes() -> bytes:
    try:
        import pro_tabrik_business
        if os.path.exists(pro_tabrik_business.PRO_AUDIO_PATH):
            with open(pro_tabrik_business.PRO_AUDIO_PATH, "rb") as f:
                return f.read()
        logger.info(f"💎 /pro audio fayli topilmadi ({pro_tabrik_business.PRO_AUDIO_PATH}) — inline /pro audiosiz ishlaydi.")
        return b""
    except Exception as e:
        logger.error(f"💎 /pro audio faylini o'qishda xato: {type(e).__name__}: {e}", exc_info=True)
        return b""


def _build_placeholder_pdf() -> bytes:
    try:
        buf = make_pdf(
            "Talaba AI",
            "Hujjat tayyorlanmoqda...\n\nBiroz kuting, tez orada shu joyga tayyor "
            "kurs ishi (PDF) qo'yiladi. Agar bu matn hali ham ko'rinayotgan bo'lsa, "
            "generatsiya davom etmoqda yoki xatolik yuz bergan bo'lishi mumkin.",
        )
        return buf.getvalue()
    except Exception as e:
        logger.error(f"Placeholder PDF yaratishda xato: {e}", exc_info=True)
        return b""


# ============================================================
# 🎵 Inline "/qo'shiq" natijalari uchun MUSIQA ikonkasi (thumbnail_url)
# ============================================================
# Inline natijalar `InlineQueryResultDocument` turida bo'lishi SHART
# (qarang: handlers/inline_query.py boshidagi izoh — bu keyinroq audio
# bilan almashtirilishi uchun texnik talab), shu sabab Telegram natija
# ro'yxatida ularni generik "hujjat" belgisi bilan ko'rsatadi (talab #2:
# "oddiy fayl ko'rinishidagi 📄 belgisini ishlatma"). Buni to'liq
# tuzatib bo'lmaydi (Document turi shu tarzda ko'rinadi), lekin
# `thumbnail_url` orqali o'zimizning mayda musiqa ikonkamizni
# ko'rsatib, "chiroyli musiqa menyusi" taassurotiga yaqinlashtiramiz.
_MUSIC_ICON_PNG_BYTES: bytes = b""
_MUSIC_ICON_PATH = "/music_icon.png"


def _build_music_icon_png() -> bytes:
    try:
        from PIL import Image, ImageDraw
        size = 128
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        # Doira fon (Telegram musiqa pleyerlariga o'xshash binafsha rang).
        draw.ellipse([2, 2, size - 2, size - 2], fill=(108, 92, 231, 255))
        # Oddiy "eighth note" (bitta nota) shakli — ikkita doira + tayoqcha.
        draw.ellipse([34, 78, 58, 98], fill=(255, 255, 255, 255))
        draw.ellipse([64, 66, 88, 86], fill=(255, 255, 255, 255))
        draw.rectangle([56, 30, 62, 88], fill=(255, 255, 255, 255))
        draw.rectangle([86, 22, 92, 76], fill=(255, 255, 255, 255))
        draw.line([56, 30, 92, 22], fill=(255, 255, 255, 255), width=6)
        import io as _io
        out = _io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()
    except Exception as e:
        logger.warning(f"🎵 Musiqa ikonkasini yaratib bo'lmadi (ahamiyatsiz — thumbnail'siz davom etadi): {type(e).__name__}: {e}")
        return b""


# ============================================================
# 🎨 /rasim MINI APP — statik fayllarni xizmat qilish + rasm yuklash
# ============================================================
# MUHIM: bu HTTP server ALOHIDA OS thread'da ishlaydi, lekin rasmni
# Telegram'ga YUBORISH uchun asyncio Bot obyekti (asosiy event loop) kerak —
# shuning uchun `_MAIN_LOOP`/`_BOT_INSTANCE` global o'zgaruvchilarga `main()`
# ichida `app`/`loop` tayyor bo'lgach yoziladi, bu yerdan esa
# `asyncio.run_coroutine_threadsafe()` orqali xavfsiz chaqiriladi.
_MAIN_LOOP = None
_BOT_INSTANCE = None

_WEBAPP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webapp", "rasim")
_WEBAPP_STATIC_FILES = {
    "/miniapp/rasim/": "index.html",
    "/miniapp/rasim/index.html": "index.html",
    "/miniapp/rasim/style.css": "style.css",
    "/miniapp/rasim/app.js": "app.js",
}
_WEBAPP_MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB — Mini App rasm yuklash chegarasi
_WEBAPP_UPLOAD_TMP_DIR = os.path.join(tempfile.gettempdir(), "rasim_uploads")

# 🔍 Inline rejim (/rasim do'st bilan chatda) uchun: Telegram'ning
# `answer_web_app_query`/`InlineQueryResultPhoto` mexanizmi rasmni FAYL
# sifatida emas, OCHIQ HTTPS URL orqali talab qiladi — shuning uchun
# yuklangan PNG shu papkaga saqlanadi va pastdagi GET route orqali qisqa
# muddat (bir necha daqiqa, Telegram uni yetib olib ulguradi) ochiq
# turadi, so'ng threading.Timer bilan avtomatik o'chiriladi.
_WEBAPP_GENERATED_DIR = os.path.join(tempfile.gettempdir(), "rasim_generated")
_WEBAPP_GENERATED_URL_PREFIX = "/miniapp/rasim/generated/"
_WEBAPP_GENERATED_TTL_SEC = 2 * 60 * 60  # PreparedInlineMessage bilan ulashish uchun 2 soat


def _serve_webapp_static(handler: "HealthHandler", path: str) -> bool:
    """`/miniapp/rasim/...` ostidagi statik fayllarni xizmat qiladi.
    Mos fayl topilmasa False qaytaradi (chaqiruvchi 404 qaytarsin)."""
    filename = _WEBAPP_STATIC_FILES.get(path)
    if not filename:
        return False
    file_path = os.path.join(_WEBAPP_DIR, filename)
    try:
        with open(file_path, "rb") as f:
            body = f.read()
    except OSError:
        return False
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    handler.send_response(200)
    handler.send_header("Content-Type", content_type + ("; charset=utf-8" if content_type.startswith("text") or filename.endswith(".js") else ""))
    handler.send_header("Content-Length", str(len(body)))
    # Mini App fayllari tez-tez o'zgarmaydi, lekin ishlab chiqish paytida
    # eskirgan versiyani ko'rsatib qolmasligi uchun keshni cheklaymiz.
    handler.send_header("Cache-Control", "no-cache")
    handler.end_headers()
    handler.wfile.write(body)
    return True


def _decode_data_url_image(data_url: str) -> bytes | None:
    """`data:image/png;base64,....` ko'rinishidagi satrni dekodlaydi va
    HAQIQIY PNG ekanini (magic bytes orqali) tekshiradi — front-end
    yuborgan Content-Type'ga (spoof qilinishi mumkin) ishonilmaydi."""
    try:
        header, b64data = data_url.split(",", 1)
    except (ValueError, AttributeError):
        return None
    if "image/png" not in header and "image/jpeg" not in header:
        return None
    try:
        raw = base64.b64decode(b64data, validate=True)
    except Exception:
        return None
    if len(raw) > _WEBAPP_MAX_UPLOAD_BYTES:
        return None
    is_png = raw.startswith(b"\x89PNG\r\n\x1a\n")
    is_jpeg = raw.startswith(b"\xff\xd8\xff")
    if not (is_png or is_jpeg):
        return None
    return raw



def _serve_drawing_generated(handler: "HealthHandler") -> bool:
    """Drawing duel rasmlarini Telegram fetch qilishi uchun vaqtincha beradi."""
    prefix = "/miniapp/rasim/generated/"
    path = urlparse(handler.path).path
    if not path.startswith(prefix):
        return False
    filename = path[len(prefix):]
    if not re.fullmatch(r"[0-9a-f]{32}\.(?:jpg|jpeg|png)", filename):
        handler.send_response(404); handler.end_headers(); return True
    file_path = os.path.join(_WEBAPP_GENERATED_DIR, filename)
    try:
        with open(file_path, "rb") as f:
            body = f.read()
    except OSError:
        handler.send_response(404); handler.end_headers(); return True
    ctype = "image/jpeg" if filename.lower().endswith((".jpg", ".jpeg")) else "image/png"
    handler.send_response(200)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "public, max-age=300")
    handler.end_headers()
    handler.wfile.write(body)
    return True


def _handle_draw_api(handler: "HealthHandler") -> None:
    """1v1 rasm o'yini API: join/status/submit/restart."""
    def reply(status: int, data=None, error: str = ""):
        body = json.dumps({"ok": status < 400, "data": data, "error": error}, ensure_ascii=False).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    path = urlparse(handler.path).path
    query = parse_qs(urlparse(handler.path).query)
    rid = (query.get("room") or [""])[0]
    init_data = handler.headers.get("X-Telegram-Init-Data", "")

    if handler.command == "GET":
        if path == "/api/draw/join":
            data, err = drawing_game.join(rid, init_data)
        elif path == "/api/draw/status":
            data, err = drawing_game.status(rid, init_data)
        else:
            reply(404, error="Draw API topilmadi."); return
        if data is None:
            reply(400, error=err or "Xatolik."); return
        reply(200, data=data); return

    try:
        length = int(handler.headers.get("Content-Length", 0))
        if length <= 0 or length > 8 * 1024 * 1024:
            reply(413, error="So'rov juda katta."); return
        payload = json.loads(handler.rfile.read(length).decode("utf-8"))
    except Exception:
        reply(400, error="Noto'g'ri JSON."); return

    rid = str(payload.get("room") or rid)
    init_data = str(payload.get("init_data") or init_data)
    if path == "/api/draw/submit":
        logger.info(
            "🎨 DRAW_API_SUBMIT_REQUEST room=%s init_data=%s payload_image=%s",
            rid, "present" if init_data else "missing", "present" if payload.get("image") else "missing",
        )
        image = str(payload.get("image") or "")
        m = re.fullmatch(r"data:image/(?:png|jpeg|jpg);base64,([A-Za-z0-9+/=]+)", image)
        if not m:
            logger.error("🎨 DRAW_API_SUBMIT_REJECT room=%s reason=invalid_image_data_url", rid)
            reply(400, error="Rasm formati noto'g'ri."); return
        try:
            image_bytes = base64.b64decode(m.group(1), validate=True)
        except Exception as e:
            logger.error("🎨 DRAW_API_SUBMIT_DECODE_ERROR room=%s type=%s detail=%s", rid, type(e).__name__, e, exc_info=True)
            reply(400, error="Rasmni o'qib bo'lmadi."); return
        result, err = drawing_game.submit(rid, init_data, image_bytes)
        if result is None:
            logger.error("🎨 DRAW_API_SUBMIT_REJECT room=%s reason=%s", rid, err or "unknown")
            reply(400, error=err or "Rasm yuborilmadi."); return
        logger.info(
            "🎨 DRAW_API_SUBMIT_ACCEPTED room=%s user_id=%s bytes=%d",
            rid, result["user_id"], len(image_bytes),
        )

        # Direct/Main Mini App user-user chatga answerWebAppQuery bilan
        # to'g'ridan-to'g'ri xabar yubora olmaydi. Shuning uchun rasmni Telegram
        # serveriga PreparedInlineMessage sifatida tayyorlab, frontenddagi
        # Telegram.WebApp.shareMessage() orqali native ulashish oynasiga beramiz.
        jpeg = result["image"]
        os.makedirs(_WEBAPP_GENERATED_DIR, exist_ok=True)
        filename = f"{uuid.uuid4().hex}.jpg"
        file_path = os.path.join(_WEBAPP_GENERATED_DIR, filename)
        with open(file_path, "wb") as f:
            f.write(jpeg)
        photo_url = f"{PUBLIC_BASE_URL}{_WEBAPP_GENERATED_URL_PREFIX}{filename}"

        # 🎯 HAR bir topshirish uchun (birinchi bo'lsin, ikkinchi bo'lsin)
        # AI shu rasmni DARHOL, do'stini kutmasdan, mustaqil baholaydi —
        # shu bilan "Berilgan shart: X / O'xshashi: Y%" rasm ostida
        # HAR DOIM chiqadi (avval faqat 2-chi rasm kelgach chiqar edi).
        prompt, img = result["single_eval"]
        logger.info(
            "🎨 DRAW_EVAL_DISPATCH room=%s user_id=%s prompt=%r",
            rid, result["user_id"], prompt,
        )
        try:
            future = asyncio.run_coroutine_threadsafe(
                drawing_game._evaluate_single(prompt, img), _MAIN_LOOP
            )
            score = future.result(timeout=max(130, int(os.getenv("DRAW_EVAL_TIMEOUT_SEC", "130"))))
        except Exception as e:
            logger.error("🎨 DRAW_EVAL_EXCEPTION room=%s user_id=%s type=%s detail=%s", rid, result["user_id"], type(e).__name__, e, exc_info=True)
            score = {
                "score": None,
                "comment": "AI vaqtida javob bermadi.",
                "ai_status": "timeout_or_exception",
                "ai_detail": f"{type(e).__name__}: {e}"[:300],
            }
        logger.info(
            "🎨 DRAW_EVAL_DONE room=%s user_id=%s status=%s score=%s detail=%s",
            rid, result["user_id"], score.get("ai_status"), score.get("score"), score.get("ai_detail"),
        )

        room, caption, summary = drawing_game.finish_single_evaluation(rid, str(result["user_id"]), score)
        if not caption:
            caption = f"🎯 Berilgan shart: {prompt}"

        async def _prepare():
            prepared = InlineQueryResultPhoto(
                id=uuid.uuid4().hex,
                photo_url=photo_url,
                thumbnail_url=photo_url,
                caption=caption[:1024],
            )
            return await _BOT_INSTANCE.save_prepared_inline_message(
                user_id=int(result["user_id"]),
                result=prepared,
                allow_user_chats=True,
                allow_bot_chats=False,
                allow_group_chats=False,
                allow_channel_chats=False,
            )

        logger.info("🎨 DRAW_SHARE_PREPARE_START room=%s user_id=%s", rid, result["user_id"])
        try:
            future = asyncio.run_coroutine_threadsafe(_prepare(), _MAIN_LOOP)
            prepared = future.result(timeout=30)
            prepared_id = getattr(prepared, "id", None)
            if not prepared_id:
                raise RuntimeError("Telegram PreparedInlineMessage ID qaytarmadi.")
        except Exception as e:
            logger.error("🎨 DRAW_SHARE_PREPARE_ERROR room=%s user_id=%s type=%s detail=%s", rid, result["user_id"], type(e).__name__, e, exc_info=True)
            try:
                os.remove(file_path)
            except OSError:
                pass
            reply(502, error="Rasmni Telegram ulashish oynasiga tayyorlab bo'lmadi.")
            return

        logger.info("🎨 DRAW_SHARE_PREPARE_SUCCESS room=%s user_id=%s prepared_id=%s", rid, result["user_id"], prepared_id)

        # 🏆 Yakuniy natija Mini App status API orqali ko'rsatiladi.
        # Inline rejimda bot foydalanuvchiga o'z-o'zidan private xabar yubora
        # olmaydi (Forbidden: bot can't initiate conversation with a user).
        # Shuning uchun send_message bilan majburan yuborish o'rniga frontend
        # polling orqali natijani oladi.
        if summary:
            logger.info(
                "🎨 DRAW_DUEL_SUMMARY_READY room=%s user_id=%s other_user_id=%s",
                rid, result["user_id"], result.get("other_user_id"),
            )

        Timer(
            _WEBAPP_GENERATED_TTL_SEC,
            lambda: os.path.exists(file_path) and os.remove(file_path)
        ).start()
        reply(
            200,
            data={
                "state": (room and drawing_game.public_state(room, str(result["user_id"]))) or result["state"],
                "status": "submitted",
                "both_submitted": bool(summary),
                "prepared_message_id": prepared_id,
            },
        )
        return

    if path == "/api/draw/restart":
        data, err = drawing_game.restart(rid, init_data)
        if data is None:
            reply(400, error=err or "Qayta boshlash amalga oshmadi."); return
        reply(200, data=data); return

    reply(404, error="Draw API topilmadi.")


def _handle_rasim_upload(handler: "HealthHandler") -> None:
    """POST /miniapp/rasim/upload — Mini App'dan chizilgan rasmni qabul
    qiladi, Telegram initData'ni tasdiqlaydi va rasmni TO'G'RI joyga
    yuboradi. `rid`ning turi (oddiy/"in_" prefiksli) qaysi yo'l
    tanlanishini aniqlaydi:

    - Oddiy rid (chatga bog'langan, /rasim guruh/shaxsiy chatda
      chaqirilganda) -> rasm to'g'ridan-to'g'ri fayl sifatida o'sha
      chatga yuboriladi (`send_photo`).
    - "in_" prefiksli rid (do'st bilan chatda "@Bot /rasim" — inline
      rejim) -> chat_id UMUMAN yo'q, shuning uchun rasm avval ochiq URL
      orqali xizmat qilinadi, so'ng Telegram'ning `answer_web_app_query`
      mexanizmi orqali (initData ichidagi `query_id`) TO'G'RI joyga
      o'zi yetkaziladi.

    Har bir qadam mustaqil ravishda rad etilishi mumkin — hech qanday
    bosqichda boshqa foydalanuvchining fayli/chatiga kirish imkoni yo'q."""
    def _json_error(status: int, message: str) -> None:
        body = json.dumps({"ok": False, "error": message}).encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    def _json_ok() -> None:
        body = json.dumps({"ok": True}).encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    try:
        length = int(handler.headers.get("Content-Length", 0))
    except ValueError:
        length = 0
    if length <= 0 or length > _WEBAPP_MAX_UPLOAD_BYTES * 2:  # base64 ~1.34x kattaroq
        _json_error(413, "Fayl juda katta.")
        return

    try:
        raw_body = handler.rfile.read(length)
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        _json_error(400, "Noto'g'ri so'rov.")
        return

    rid = payload.get("rid")
    init_data = payload.get("init_data")
    image_data_url = payload.get("image")
    if not rid or not init_data or not image_data_url:
        _json_error(400, "To'liq bo'lmagan so'rov.")
        return

    verified_user = webapp_security.verify_telegram_init_data(init_data, TELEGRAM_TOKEN)
    if not verified_user:
        logger.warning("🎨 /rasim upload: initData tasdiqlanmadi (imzo mos kelmadi yoki eskirgan).")
        _json_error(403, "Tasdiqlashda xatolik. Mini App'ni qayta oching.")
        return

    image_bytes = _decode_data_url_image(image_data_url)
    if image_bytes is None:
        _json_error(400, "Rasm formati noto'g'ri yoki juda katta.")
        return

    if _MAIN_LOOP is None or _BOT_INSTANCE is None:
        logger.error("🎨 /rasim upload: bot hali to'liq ishga tushmagan.")
        _json_error(503, "Server hali tayyor emas, birozdan so'ng urinib ko'ring.")
        return

    if rid.startswith("in_"):
        _handle_rasim_upload_inline(handler, rid, verified_user, image_bytes, _json_error, _json_ok)
    else:
        _handle_rasim_upload_classic(handler, rid, verified_user, image_bytes, _json_error, _json_ok)


def _handle_rasim_upload_classic(handler, rid, verified_user, image_bytes, _json_error, _json_ok) -> None:
    chat_id = webapp_security.consume_request(rid, verified_user_id=verified_user["id"])
    if chat_id is None:
        logger.warning(f"🎨 /rasim upload: rid yaroqsiz/eskirgan/ishlatilgan (user_id={verified_user['id']}).")
        _json_error(410, "So'rov muddati o'tgan. /rasim buyrug'ini qayta yuboring.")
        return

    os.makedirs(_WEBAPP_UPLOAD_TMP_DIR, exist_ok=True)
    tmp_path = os.path.join(_WEBAPP_UPLOAD_TMP_DIR, f"{uuid.uuid4().hex}.png")
    try:
        with open(tmp_path, "wb") as f:
            f.write(image_bytes)

        async def _send():
            with open(tmp_path, "rb") as fh:
                await _BOT_INSTANCE.send_photo(chat_id, photo=fh, caption="🎨 Mini App orqali chizilgan rasm.")

        future = asyncio.run_coroutine_threadsafe(_send(), _MAIN_LOOP)
        future.result(timeout=30)  # HTTP javobini foydalanuvchi kutayotgani uchun sinxron kutamiz
    except Exception as e:
        logger.error(f"🎨 /rasim rasmni yuborishda xato (chat_id={chat_id}): {type(e).__name__}: {e}", exc_info=True)
        _json_error(502, "Rasmni yuborishda xatolik yuz berdi.")
        return
    finally:
        # 🧹 Vaqtinchalik fayl albatta o'chiriladi — muvaffaqiyatli
        # yuborilgan yoki yubormaganida ham diskni ifloslantirmasligi kerak.
        try:
            os.remove(tmp_path)
        except OSError:
            pass

    logger.info(f"🎨 Mini App rasmi yuborildi: chat_id={chat_id}, user_id={verified_user['id']}.")
    _json_ok()


def _handle_rasim_upload_inline(handler, rid, verified_user, image_bytes, _json_error, _json_ok) -> None:
    if not webapp_security.consume_inline_request(rid, verified_user_id=verified_user["id"]):
        logger.warning(f"🎨 /rasim inline upload: rid yaroqsiz/eskirgan/ishlatilgan (user_id={verified_user['id']}).")
        _json_error(410, "So'rov muddati o'tgan. Mini App'ni qayta oching.")
        return

    query_id = verified_user.get("_query_id")
    if not query_id:
        logger.warning("🎨 /rasim inline upload: initData'da query_id yo'q (inline sessiya emas?).")
        _json_error(400, "Bu so'rov inline sessiyaga tegishli emas.")
        return

    if not PUBLIC_BASE_URL:
        _json_error(503, "Server hozircha bu funksiyani qo'llab-quvvatlamaydi.")
        return

    os.makedirs(_WEBAPP_GENERATED_DIR, exist_ok=True)
    filename = f"{uuid.uuid4().hex}.png"
    file_path = os.path.join(_WEBAPP_GENERATED_DIR, filename)
    try:
        with open(file_path, "wb") as f:
            f.write(image_bytes)
    except OSError as e:
        logger.error(f"🎨 /rasim inline: faylni saqlab bo'lmadi: {e}")
        _json_error(500, "Rasmni saqlashda xatolik yuz berdi.")
        return

    photo_url = f"{PUBLIC_BASE_URL}{_WEBAPP_GENERATED_URL_PREFIX}{filename}"

    async def _answer():
        result = InlineQueryResultPhoto(
            id=uuid.uuid4().hex,
            photo_url=photo_url,
            thumbnail_url=photo_url,
            caption="🎨 Mini App orqali chizilgan rasm.",
        )
        await _BOT_INSTANCE.answer_web_app_query(query_id, result)

    try:
        future = asyncio.run_coroutine_threadsafe(_answer(), _MAIN_LOOP)
        future.result(timeout=30)
    except Exception as e:
        logger.error(f"🎨 /rasim inline: answer_web_app_query xato (user_id={verified_user['id']}): {type(e).__name__}: {e}", exc_info=True)
        try:
            os.remove(file_path)
        except OSError:
            pass
        _json_error(502, "Rasmni yuborishda xatolik yuz berdi.")
        return

    # 🧹 Telegram fotoni yuklab olishi uchun bir necha daqiqa ochiq
    # turishi kerak — shuning uchun DARHOL emas, KECHIKTIRIB o'chiramiz.
    def _cleanup():
        try:
            os.remove(file_path)
        except OSError:
            pass
    Timer(_WEBAPP_GENERATED_TTL_SEC, _cleanup).start()

    logger.info(f"🎨 Mini App rasmi (inline) yuborildi: user_id={verified_user['id']}.")
    _json_ok()


def _serve_kino_router(handler: "HealthHandler") -> bool:
    """Main Mini App router.

    Direct Mini App link `t.me/<bot>?startapp=room_...` ochilganda Telegram
    Main Mini App sifatida qaysi URL sozlanganidan qat'i nazar, shu router
    start_paramni o'qib `/miniapp/kino/` ga o'tkazadi. Bu `/` health endpoint
    avvalgi oddiy "bot ishlamoqda" matnini qaytarib, kino Mini App'ni sindirib
    qo'ygan holatni tuzatadi.
    """
    path = urlparse(handler.path).path
    if path not in ("/", "/miniapp", "/miniapp/"):
        return False
    router_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webapp", "index.html")
    try:
        with open(router_path, "rb") as f:
            body = f.read()
    except OSError:
        return False
    handler.send_response(200)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
    return True


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if my_cabinet_db.serve_photo(self):
            return
        if museum.handle_get(self, TELEGRAM_TOKEN):
            return
        if mobile_api.handle_get(self):
            return
        if self.path == _PLACEHOLDER_PDF_PATH and _PLACEHOLDER_PDF_BYTES:
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Length", str(len(_PLACEHOLDER_PDF_BYTES)))
            self.end_headers()
            self.wfile.write(_PLACEHOLDER_PDF_BYTES)
            return

        if self.path == _MUSIC_ICON_PATH and _MUSIC_ICON_PNG_BYTES:
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(_MUSIC_ICON_PNG_BYTES)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(_MUSIC_ICON_PNG_BYTES)
            return

        if self.path == _PRO_AUDIO_PATH and _PRO_AUDIO_BYTES:
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(_PRO_AUDIO_BYTES)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(_PRO_AUDIO_BYTES)
            return

        if self.path == _PLACEHOLDER_IMG_PATH and _PLACEHOLDER_IMG_BYTES:
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(_PLACEHOLDER_IMG_BYTES)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(_PLACEHOLDER_IMG_BYTES)
            return

        if self.path.startswith(inline_media.URL_PREFIX):
            self._serve_inline_media()
            return

        if self.path.startswith(_WEBAPP_GENERATED_URL_PREFIX):
            if _serve_drawing_generated(self):
                return
            self._serve_generated_image()
            return

        if self.path.startswith("/api/draw/"):
            _handle_draw_api(self)
            return

        if self.path.startswith("/api/game/"):
            game.handle_api(self)
            return

        if self.path.startswith("/api/puzzle/"):
            puzzle_master.handle_api(self)
            return

        if self.path.startswith("/miniapp/puzzle"):
            if puzzle_master.serve_static(self):
                return
            self.send_response(404); self.end_headers(); return

        if self.path.startswith("/miniapp/game"):
            if game.serve_static(self):
                return
            self.send_response(404)
            self.end_headers()
            return

        if self.path.startswith("/api/kino/stream/"):
            stream_key = self.path.split("/api/kino/stream/", 1)[1].split("?", 1)[0]
            parts = stream_key.split("/")
            if len(parts) == 2:
                movie_watch.serve_movie(self, parts[0], parts[1])
            else:
                self.send_response(404)
                self.end_headers()
            return

        if self.path.startswith("/api/kino/"):
            movie_watch.handle_api(self)
            return

        if self.path.startswith("/miniapp/kino"):
            if movie_watch.serve_static(self):
                return
            self.send_response(404)
            self.end_headers()
            return

        if self.path.startswith("/miniapp/rasim"):
            from urllib.parse import urlsplit
            path = urlsplit(self.path).path
            if path == "/miniapp/rasim":
                path = "/miniapp/rasim/"
            if _serve_webapp_static(self, path):
                return
            self.send_response(404)
            self.end_headers()
            return

        # Main Mini App router: / yoki /miniapp/ ga kirilganda Telegram
        # start_param orqali room_<id> aniqlanadi va kino Mini App ochiladi.
        if _serve_kino_router(self):
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Talaba AI bot ishlamoqda!")

    def _serve_inline_media(self, head: bool = False) -> None:
        """GET/HEAD /inline-media/<token> — /vid va /qoshiq uchun tayyor faylni
        Telegram serveriga vaqtincha ochiq URL orqali beradi (200/206/404/416,
        oqim bilan; logika inline_media.serve() da)."""
        inline_media.serve(self, head=head)

    def _serve_generated_image(self) -> None:
        """GET /miniapp/rasim/generated/<hex>.png — inline `/rasim` orqali
        chizilgan, hali Telegram tomonidan yuklab olinmagan rasmni bir
        martalik xizmat qiladi (qarang: _handle_rasim_upload_inline).
        Fayl nomi QAT'IY tekshiriladi (faqat 32 xonali hex + \".png\") —
        path traversal yoki boshqa papkalarga kirishning oldini olish uchun."""
        filename = self.path[len(_WEBAPP_GENERATED_URL_PREFIX):]
        if not re.fullmatch(r"[0-9a-f]{32}\.png", filename):
            self.send_response(404)
            self.end_headers()
            return
        file_path = os.path.join(_WEBAPP_GENERATED_DIR, filename)
        try:
            with open(file_path, "rb") as f:
                body = f.read()
        except OSError:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):
        if self.path.startswith(inline_media.URL_PREFIX):
            self._serve_inline_media(head=True)
            return
        if self.path.startswith("/api/kino/stream/"):
            stream_key = self.path.split("/api/kino/stream/", 1)[1].split("?", 1)[0]
            parts = stream_key.split("/")
            if len(parts) == 2:
                movie_watch.serve_movie_head(self, parts[0], parts[1])
            else:
                self.send_response(404)
                self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()

    def log_message(self, format, *args):
        return

    def do_POST(self):
        if museum.handle_post(self, TELEGRAM_TOKEN):
            return
        if mobile_api.handle_post(self):
            return

        # 🎨 /rasim Mini App rasm yuklash so'rovi shu yerga keladi
        # (to'lov endi Kapitalbank webhook'i orqali EMAS — chek + bot
        # tekshiruvi orqali amalga oshadi: handlers/wallet_ui.py va
        # handlers/payment_auto.py ga qarang).
        if self.path.startswith("/api/draw/"):
            _handle_draw_api(self)
            return

        if self.path.startswith("/api/game/"):
            game.handle_post(self)
            return

        if self.path.startswith("/api/puzzle/"):
            puzzle_master.handle_api(self)
            return

        if self.path.startswith("/api/kino/"):
            movie_watch.handle_post(self)
            return

        if self.path == "/miniapp/rasim/upload":
            _handle_rasim_upload(self)
            return

        self.send_response(404)
        self.end_headers()


async def _museum_command(update, context):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
    user = update.effective_user
    if not user:
        return
    url = museum.museum_command_url(PUBLIC_BASE_URL)
    if not url:
        await update.effective_message.reply_text("⚠️ Muzey Mini App manzili sozlanmagan. PUBLIC_BASE_URL ni Render sozlamalariga kiriting.")
        return
    await update.effective_message.reply_text(
        "🏛 Xotiralar muzeyi\n\nShaxsiy 3D muzey yarating, suratlaringizni devorlarga joylang va do‘stingizni taklif qilib, bir xonada birga sayr qiling.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏛 Muzeyni ochish", web_app=WebAppInfo(url=url))]])
    )


async def _chat_game_callback(update, context):
    q = update.callback_query
    if not q or not q.data or not q.data.startswith("cg:"): return
    parts = q.data.split(":")
    try: action, rid = parts[1], parts[2]
    except Exception:
        await q.answer("O‘yin tugmasi noto‘g‘ri.", show_alert=True); return
    user=q.from_user; room=chat_games._room(rid)
    if not room:
        await q.answer("O‘yin xonasi topilmadi yoki muddati o‘tgan.", show_alert=True); return
    try:
        if action == "join":
            if room.get("game") == "quoridor": ok,err=chat_games.quoridor_join(room,user.id,user)
            else: ok,err=chat_games.add_player(room,user.id,user)
        elif action == "side":
            ok,err=chat_games.add_player(room,user.id,user)
            if ok and room.get("status") == "lobby": ok,err=chat_games.choose_side(room,user.id,parts[3])
        elif action == "mark":
            ok,err=chat_games.add_player(room,user.id,user)
            if ok and room.get("status") == "lobby": ok,err=chat_games.choose_mark(room,user.id,parts[3])
        elif action == "c": ok,err=chat_games.checkers_move(room,user.id,int(parts[3]),int(parts[4]))
        elif action == "t": ok,err=chat_games.ttt_move(room,user.id,int(parts[3]))
        elif action == "msize": ok,err=chat_games.memory_config(room,user.id,"size",parts[3])
        elif action == "msym": ok,err=chat_games.memory_config(room,user.id,"symbols",parts[3])
        elif action == "mmode": ok,err=chat_games.memory_set_mode(room,user.id,parts[3])
        elif action == "mteam": ok,err=chat_games.memory_join_team(room,user.id,user,parts[3])
        elif action == "mready": ok,err=chat_games.memory_ready(room,user.id)
        elif action == "mf": ok,err=chat_games.memory_flip(room,user.id,int(parts[3]))
        elif action == "restart": ok,err=chat_games.restart_room(room,user.id)
        elif action == "refresh": ok,err=True,None
        elif action in chat_games.Q_ACTIONS: ok,err=chat_games.quoridor_dispatch(room,user,action,parts[3:])
        else: ok,err=False,"Noma’lum o‘yin tugmasi."
    except Exception:
        logger.exception("Chat game callback xatosi")
        ok,err=False,"O‘yinda texnik xato yuz berdi."
    if not ok:
        await q.answer(err or "Amal bajarilmadi.", show_alert=True); return
    text,kb=chat_games.render(room)
    try: await q.edit_message_text(text,reply_markup=kb,parse_mode="HTML")
    except Exception as e:
        # "message is not modified" — oddiy holat (masalan, Yangilash); boshqa xatolar jurnalga yoziladi.
        if "not modified" not in str(e).lower():
            logger.warning("Chat game edit_message_text xatosi (game=%s): %s", room.get("game"), e)
    await q.answer("✅" if action!="refresh" else "Yangilandi")
    # Xotira o'yinida mos kelmagan juftlik 1 soniya ko'rinadi, so'ng yopiladi.
    # Shu orada server memory_waiting orqali boshqa yurishlarni rad etadi.
    if action == "mf" and room.get("memory_waiting"):
        await asyncio.sleep(1.0)
        if chat_games.memory_hide_mismatch(room):
            text,kb=chat_games.render(room)
            try: await q.edit_message_text(text,reply_markup=kb,parse_mode="HTML")
            except Exception: pass


def start_health_server():
    global _PLACEHOLDER_PDF_BYTES, _MUSIC_ICON_PNG_BYTES, _PRO_AUDIO_BYTES, _PLACEHOLDER_IMG_BYTES
    _PLACEHOLDER_PDF_BYTES = _build_placeholder_pdf()
    _PLACEHOLDER_IMG_BYTES = _build_placeholder_png()
    _MUSIC_ICON_PNG_BYTES = _build_music_icon_png()
    _PRO_AUDIO_BYTES = _load_pro_audio_bytes()
    try:
        port = int(os.getenv("PORT", "10000"))
        server = ThreadingHTTPServer(("0.0.0.0", port), HealthHandler)
        print(f"🌐 HTTP server ishga tushdi: 0.0.0.0:{port}")
        if config.PUBLIC_BASE_URL:
            logger.info(
                "🌐 Ommaviy bazaviy URL: %s (manba: %s)",
                config.PUBLIC_BASE_URL, config.PUBLIC_BASE_URL_SOURCE,
            )
        else:
            logger.warning(
                "⚠️ Ommaviy URL aniqlanmadi: RENDER_EXTERNAL_URL (Render avtomatik beradi) "
                "yoki PUBLIC_BASE_URL sozlanmagan — inline /vid, /qo'shiq, /rasim ishlamaydi"
            )
        server.serve_forever()
    except Exception as e:
        logger.error(f"HTTP server xatosi: {e}", exc_info=True)


# ============================================================
# ❌ BEKOR QILISH (markaziy)
# ============================================================

def _cancel_fallbacks(command_callback=None):
    """Har bir ConversationHandler uchun bir xil fallback'lar: /cancel buyrug'i VA har bir
    xabar ostidagi '❌ Bekor qilish' tugmasi (callback_data="cancel:all")."""
    return [
        CommandHandler("cancel", command_callback or menu.cancel_cmd),
        CallbackQueryHandler(menu.cancel_cb, pattern=r"^cancel:all$"),
    ]


class CancellableApplication(Application):
    """Har bir update'ni qayta ishlayotgan vazifani (asyncio.Task) cancel_registry'da qayd etadi —
    shu orqali '❌ Bekor qilish' / /cancel ishlab turgan jarayonning o'zini ham to'xtata oladi
    (faqat user_data tozalanib, vazifa davom etib ketmaydi)."""

    async def process_update(self, update):
        chat_id = user_id = None
        try:
            chat = getattr(update, "effective_chat", None)
            user = getattr(update, "effective_user", None)
            chat_id = chat.id if chat else None
            user_id = user.id if user else None
        except Exception:
            pass
        task = asyncio.current_task() if user_id is not None else None
        if task is not None:
            cancel_registry.track(chat_id, user_id, task)
        try:
            await super().process_update(update)
        finally:
            if task is not None:
                cancel_registry.untrack(chat_id, user_id, task)


# ============================================================
# CONVERSATION HANDLERLAR
# ============================================================

def build_kino_conv():
    return ConversationHandler(
        entry_points=[CommandHandler("kino", kino.kino_entry)],
        states={
            kino.KINO_MENU: [
                CallbackQueryHandler(kino.kino_menu_callback, pattern=r"^kino:(?:upload|list)$"),
                CallbackQueryHandler(kino.kino_open_callback, pattern=r"^kino:open:"),
            ],
            kino.KINO_WAIT_VIDEO: [
                MessageHandler(filters.VIDEO | filters.Document.ALL, kino.kino_receive_video),
            ],
            kino.KINO_WAIT_TITLE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, kino.kino_receive_title),
            ],
        },
        fallbacks=_cancel_fallbacks(kino.kino_cancel),
        name="kino_conv",
        allow_reentry=True,
    )


def build_course_work_conv():
    return ConversationHandler(
        # 💰 To'lov bu yerda emas — bet soni va rasm soni tanlangach, mavzu
        # yuborilganda (course_work.receive_topic_and_generate) band qilinadi.
        entry_points=[CallbackQueryHandler(course_work.entry, pattern="^menu:course_work$")],
        states={
            course_work.CW_PAGES: [CallbackQueryHandler(course_work.pages_chosen, pattern="^cwpages:")],
            course_work.CW_TOPIC: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, course_work.receive_topic_and_generate),
                CallbackQueryHandler(course_work.img_settings_callback, pattern="^cwimg:"),
                CallbackQueryHandler(course_work.upload_open, pattern="^cwup:open$"),
            ],
            course_work.CW_UPLOAD: [
                MessageHandler(filters.PHOTO | filters.Document.IMAGE, course_work.upload_receive),
                CallbackQueryHandler(course_work.upload_done, pattern="^cwup:(confirm|cancel)$"),
            ],
        },
        fallbacks=_cancel_fallbacks(),
        name="course_work_conv",
        allow_reentry=True,
    )


def build_translate_conv():
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(wallet_ui.require_payment("translate")(translate_handler.entry), pattern="^menu:translate$")],
        states={
            translate_handler.TR_WAIT_CONTENT: [
                MessageHandler((filters.TEXT | filters.Document.PDF) & ~filters.COMMAND, translate_handler.receive_content)
            ],
            translate_handler.TR_WAIT_LANG: [
                CallbackQueryHandler(translate_handler.lang_chosen, pattern="^trlang:")
            ],
            translate_handler.TR_WAIT_CUSTOM_LANG: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, translate_handler.custom_lang_chosen)
            ],
        },
        fallbacks=_cancel_fallbacks(),
        name="translate_conv",
        allow_reentry=True,
    )


def build_images_pdf_conv():
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(wallet_ui.require_payment("images_pdf")(images_to_pdf.entry), pattern="^menu:images_pdf$")],
        states={
            images_to_pdf.IMG_COLLECTING: [
                MessageHandler(filters.PHOTO, images_to_pdf.receive_photo),
                CallbackQueryHandler(images_to_pdf.confirm, pattern="^imgpdf:confirm$"),
            ],
        },
        fallbacks=_cancel_fallbacks(),
        name="images_pdf_conv",
        allow_reentry=True,
    )


def build_edit_pdf_conv():
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(wallet_ui.require_payment("edit_pdf")(edit_pdf.entry), pattern="^menu:edit_pdf$")],
        states={
            edit_pdf.EP_WAIT_PDF: [MessageHandler(filters.Document.PDF, edit_pdf.receive_pdf)],
            edit_pdf.EP_WAIT_INSTRUCTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_pdf.receive_instruction)],
        },
        fallbacks=_cancel_fallbacks(),
        name="edit_pdf_conv",
        allow_reentry=True,
    )


def build_guide_conv():
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(wallet_ui.require_payment("guide")(guide.entry), pattern="^menu:guide$")],
        states={
            guide.GD_COLLECTING: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, guide.receive_questions),
                CallbackQueryHandler(guide.finish, pattern="^guide:finish$"),
            ],
        },
        fallbacks=_cancel_fallbacks(),
        name="guide_conv",
        allow_reentry=True,
    )


def build_pptx_conv():
    # Slayd ustasi: har bir tanlov bosqichi VIZUAL NAMUNA (callback_data "px:<bosqich>:<amal>:<indeks>").
    # Har bir bosqich o'z holatida ro'yxatdan o'tgan; fallbacks: bekor qilish va eskirgan tugmalar.
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(wallet_ui.require_payment("pptx")(pptx_gen.entry), pattern="^menu:pptx$")],
        states={
            pptx_gen.PX_TOPIC: [MessageHandler(filters.TEXT & ~filters.COMMAND, pptx_gen.receive_topic)],
            pptx_gen.PX_COUNT: [CallbackQueryHandler(pptx_gen.receive_count, pattern=r"^px:cnt:")],
            pptx_gen.PX_DESIGN: [CallbackQueryHandler(pptx_gen.choose_design, pattern=r"^px:dsg:")],
            pptx_gen.PX_FRAME: [CallbackQueryHandler(pptx_gen.choose_frame, pattern=r"^px:frm:")],
            pptx_gen.PX_PALETTE: [CallbackQueryHandler(pptx_gen.choose_palette, pattern=r"^px:pal:")],
            pptx_gen.PX_CUSTOM_COLOR: [MessageHandler(filters.TEXT & ~filters.COMMAND, pptx_gen.receive_custom_color)],
            pptx_gen.PX_FONT: [CallbackQueryHandler(pptx_gen.choose_font, pattern=r"^px:fnt:")],
            pptx_gen.PX_CONFIRM: [CallbackQueryHandler(pptx_gen.choose_export, pattern=r"^pptx:pdf:")],
        },
        fallbacks=[
            # Rasmli xabar uchun maxsus bekor qilish (matnni tahrirlab bo'lmaydi) — umumiyidan OLDIN turadi.
            CallbackQueryHandler(pptx_gen.cancel_cb, pattern=r"^cancel:all$"),
            *_cancel_fallbacks(),
            # Boshqa bosqichdan qolgan eskirgan tugma — bot yiqilmaydi, holat o'zgarmaydi.
            CallbackQueryHandler(pptx_gen.stale_cb, pattern=r"^(px|pptx):"),
        ],
        name="pptx_conv",
        allow_reentry=True,
    )


def build_essay_conv():
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(wallet_ui.require_payment("essay")(essay.entry), pattern="^menu:essay$")],
        states={
            essay.ES_TYPE: [CallbackQueryHandler(essay.receive_type, pattern="^essay:type:")],
            essay.ES_PAGES: [MessageHandler(filters.TEXT & ~filters.COMMAND, essay.receive_pages)],
            essay.ES_TOPIC: [MessageHandler(filters.TEXT & ~filters.COMMAND, essay.receive_topic_and_generate)],
        },
        fallbacks=_cancel_fallbacks(),
        name="essay_conv",
        allow_reentry=True,
    )


def build_quiz_conv():
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(wallet_ui.require_payment("quiz")(quiz.entry), pattern="^menu:quiz$")],
        states={
            quiz.QZ_TOPIC: [MessageHandler(filters.TEXT & ~filters.COMMAND, quiz.receive_topic)],
            quiz.QZ_COUNT: [CallbackQueryHandler(quiz.receive_count, pattern="^quiz:count:")],
            quiz.QZ_ACTIVE: [
                CallbackQueryHandler(quiz.receive_answer, pattern="^quiz:ans:"),
            ],
        },
        fallbacks=_cancel_fallbacks(),
        name="quiz_conv",
        allow_reentry=True,
    )


def build_solve_conv():
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(wallet_ui.require_payment("solve")(solve.entry), pattern="^menu:solve$")],
        states={
            solve.SV_WAIT: [
                MessageHandler(filters.PHOTO, solve.receive_photo),
                MessageHandler(filters.TEXT & ~filters.COMMAND, solve.receive_text),
            ],
        },
        fallbacks=_cancel_fallbacks(),
        name="solve_conv",
        allow_reentry=True,
    )


def build_summarize_conv():
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(wallet_ui.require_payment("summarize")(summarize.entry), pattern="^menu:summarize$")],
        states={
            summarize.SM_WAIT: [
                MessageHandler((filters.TEXT | filters.Document.PDF) & ~filters.COMMAND, summarize.receive_content),
            ],
        },
        fallbacks=_cancel_fallbacks(),
        name="summarize_conv",
        allow_reentry=True,
    )


def build_grammar_conv():
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(wallet_ui.require_payment("grammar")(grammar.entry), pattern="^menu:grammar$")],
        states={
            grammar.GR_WAIT: [MessageHandler(filters.TEXT & ~filters.COMMAND, grammar.receive_text)],
        },
        fallbacks=_cancel_fallbacks(),
        name="grammar_conv",
        allow_reentry=True,
    )


def build_citation_conv():
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(wallet_ui.require_payment("citation")(citation.entry), pattern="^menu:citation$")],
        states={
            citation.CT_FORMAT: [CallbackQueryHandler(citation.receive_format, pattern="^cite:fmt:")],
            citation.CT_TYPE: [CallbackQueryHandler(citation.receive_type, pattern="^cite:type:")],
            citation.CT_DETAILS: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, citation.receive_details),
                CallbackQueryHandler(citation.add_more, pattern="^cite:more$"),
                CallbackQueryHandler(citation.finish, pattern="^cite:finish$"),
            ],
        },
        fallbacks=_cancel_fallbacks(),
        name="citation_conv",
        allow_reentry=True,
    )


def build_reminders_conv():
    return ConversationHandler(
        entry_points=[
            CallbackQueryHandler(reminders.entry, pattern="^menu:remind$"),
            CallbackQueryHandler(reminders.back_to_menu, pattern="^remind:menu$"),
            CallbackQueryHandler(reminders.new_reminder, pattern="^remind:new$"),
        ],
        states={
            reminders.RM_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, reminders.receive_text)],
            reminders.RM_TIME: [MessageHandler(filters.TEXT & ~filters.COMMAND, reminders.receive_time)],
        },
        fallbacks=_cancel_fallbacks(),
        name="reminders_conv",
        allow_reentry=True,
    )


def build_wallet_topup_conv():
    """➕ Balansni to'ldirish — summa tanlash -> to'lov usuli -> chek qabul
    qilish. "Chek yuborish" usulida bot chekni o'zi tekshiradi (karta/ism/
    summa) va mos kelsa admin javobini yoki 1 soatlik avtomatik qabulni
    kutadi; "To'g'ridan admin tekshiradi" usulida bot tekshiruvi
    o'tkazilmaydi (to'g'ridan-to'g'ri manual_review)."""
    return ConversationHandler(
        entry_points=[CallbackQueryHandler(wallet_ui.entry_topup, pattern="^menu:wallet_topup$")],
        states={
            wallet_ui.WT_AMOUNT: [CallbackQueryHandler(wallet_ui.amount_chosen, pattern="^wallet:amt:")],
            wallet_ui.WT_CUSTOM_AMOUNT: [MessageHandler(filters.TEXT & ~filters.COMMAND, wallet_ui.custom_amount_received)],
            wallet_ui.WT_METHOD: [CallbackQueryHandler(wallet_ui.method_chosen, pattern="^wallet:method:")],
            wallet_ui.WT_RECEIPT: [MessageHandler(filters.PHOTO | filters.Document.ALL, wallet_ui.receive_receipt)],
        },
        fallbacks=_cancel_fallbacks(),
        name="wallet_topup_conv",
        allow_reentry=True,
    )


def build_developer_conv():
    """👨‍💻 /developer — faqat adminlar uchun AI sozlamalari menyusi.
    Ruxsat tekshiruvi handlers/developer.py ichida (_is_admin) amalga oshadi —
    admin bo'lmagan foydalanuvchi buyruqni chaqirsa, darhol rad javobi olib
    conversation tugaydi."""
    return ConversationHandler(
        entry_points=[CommandHandler("developer", developer.entry)],
        states={
            developer.DEV_MENU: [
                CallbackQueryHandler(developer.on_callback, pattern="^dev:"),
            ],
            developer.DEV_WAIT_TEXT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, developer.on_text),
                CallbackQueryHandler(developer.on_callback, pattern="^dev:"),
            ],
            developer.DEV_WAIT_AUDIO: [
                MessageHandler(filters.AUDIO | filters.Document.ALL, developer.on_audio),
                CallbackQueryHandler(developer.on_callback, pattern="^dev:"),
            ],
            developer.DEV_WAIT_BULK_MODEL: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, developer.on_bulk_text),
                CallbackQueryHandler(developer.on_callback, pattern="^dev:"),
            ],
            developer.DEV_WAIT_GITHUB: [
                MessageHandler((filters.TEXT & ~filters.COMMAND) | filters.Document.ALL, developer.on_github_input),
                CallbackQueryHandler(developer.on_callback, pattern="^dev:"),
            ],
            developer.DEV_WAIT_ENVPDF: [
                MessageHandler((filters.TEXT & ~filters.COMMAND) | filters.Document.ALL, developer.on_env_pdf_input),
                CallbackQueryHandler(developer.on_callback, pattern="^dev:"),
            ],
        },
        fallbacks=_cancel_fallbacks(developer.cancel),
        name="developer_conv",
        # allow_reentry=True: agar admin /developer buyrug'ini istalgan
        # bosqichda (masalan "yangi kalit yuboring" kutib turganida) qayta
        # yuborsa, conversation qotib qolmasdan DARHOL qayta boshdan ochiladi.
        allow_reentry=True,
    )


# ============================================================
# ISHGA TUSHIRISH
# ============================================================

def main():
    if not TELEGRAM_TOKEN:
        print("❌ TELEGRAM_TOKEN o'rnatilmagan!")
        return

    print("🤖 Bot ishga tushmoqda...")

    Thread(target=start_health_server, daemon=True).start()

    # ============================================================
    # CONCURRENCY: bir nechta foydalanuvchi bir vaqtda ishlashi uchun
    # ============================================================
    # PTB'ning STANDART sozlamasi concurrent_updates=False — bu degani,
    # bot kiruvchi update'larni BIR-BIRIDAN KEYIN, TO'LIQ KUTIB ishlaydi
    # (hatto ular sof tarmoq so'rovi/AI javobi kutish bo'lsa ham). Aynan
    # shu sozlama "1-foydalanuvchi tugamaguncha 2-chi kuta beradi" degan
    # muammoning bevosita sababi edi.
    #
    # concurrent_updates(N) — PTB ICHIDA asyncio.Semaphore(N) orqali
    # ishlaydi: bir vaqtning o'zida ko'pi bilan N ta update parallel
    # qayta ishlanadi, N+1-chisi esa BOSHQA FOYDALANUVCHILARNI emas,
    # faqat navbatdagi update'ni bir oz kutadi. Bu — "cheksiz parallel
    # task" emas, balki aynan talab qilingan semaphore/worker-limit
    # yondashuvi (global navbat emas).
    #
    # N=32 qiymati: Python'ning standart ThreadPoolExecutor hajmi bilan
    # (pastga qarang) muvofiqlashtirilgan — 10-20 ta faol foydalanuvchi
    # bemalol sig'adi, shu bilan birga bitta jarayonni cheksiz sonli
    # oqim (thread)/vazifa bilan ortiqcha yuklab yubormaydi.
    CONCURRENT_UPDATES = 32

    app = (
        ApplicationBuilder()
        .application_class(CancellableApplication)
        .token(TELEGRAM_TOKEN)
        .concurrent_updates(CONCURRENT_UPDATES)
        .connect_timeout(60)
        .read_timeout(60)
        .write_timeout(60)
        .pool_timeout(60)
        .post_init(_post_init)
        .build()
    )

    # PDF yaratish/o'qish kabi CPU-bog'liq vazifalar (pdf_tools.py) endi
    # asyncio.to_thread() orqali shu executor'da bajariladi (handlerlarga
    # qarang). Standart executor hajmi ba'zi hosting muhitlarida (masalan,
    # 1 vCPU'li Render Free) faqat 5 ga teng bo'lishi mumkin
    # (min(32, os.cpu_count()+4)) — bu bir nechta foydalanuvchi bir vaqtda
    # PDF generatsiya qilganda navbatga sabab bo'lishi mumkin, shuning
    # uchun uni CONCURRENT_UPDATES bilan mos hajmga kengaytiramiz.
    # Python 3.13+ da main thread uchun implicit event loop har doim ham
    # yaratilmaydi. Loop'ni o'zimiz aniq yaratish `DeprecationWarning`ni
    # yo'qotadi va PTB run_polling() aynan shu loop'dan foydalanishini
    # kafolatlaydi.
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    loop.set_default_executor(ThreadPoolExecutor(max_workers=CONCURRENT_UPDATES))

    # 🎨 /rasim Mini App'ining upload endpoint'i (alohida HTTP thread'da)
    # rasmni Telegram'ga yuborish uchun shu bot instansi/asosiy event
    # loop'ga muhtoj — yuqoridagi HealthHandler.do_POST'ga qarang.
    global _MAIN_LOOP, _BOT_INSTANCE
    _MAIN_LOOP = loop
    _BOT_INSTANCE = app.bot
    mobile_api.set_application(app, loop)

    # 👥 Moliya > Foydalanuvchilar uchun barcha bot foydalanuvchilarini
    # doimiy qayd etamiz. Profil (username/ism) keyinchalik admin ro'yxatida
    # ko'rsatiladi; handler block=False bo'lgani uchun asosiy oqimni kutdirmaydi.
    # 🧮 Hisobchi: har bir update uchun AI-iz (trace). block=True, lekin faqat xotirada
    # kichik lug'at yaratadi (mikrosekund) — hech narsani kutmaydi va hech qachon xato bermaydi.
    app.add_handler(TypeHandler(Update, hisobchi_cmd.begin_trace), group=-3)
    app.add_handler(MessageHandler(filters.ALL, _track_user_message, block=False), group=-2)
    app.add_handler(CallbackQueryHandler(_chat_game_callback, pattern=r"^cg:", block=True), group=0)
    app.add_handler(CallbackQueryHandler(_track_user_callback, pattern=".*", block=False), group=-2)
    app.add_handler(InlineQueryHandler(_track_user_inline, block=False), group=-2)

    # 🛡️ "test pro" javobini BARCHA ConversationHandler'lardan (group=0)
    # OLDIN ushlaydi — aks holda eskirib qolgan/tugallanmagan boshqa
    # wizard holati bu javobni "yutib" yuborishi mumkin edi (qarang:
    # _intercept_pro_test_answer izohi). ApplicationHandlerStop tufayli
    # javob faqat BIR MARTA qayta ishlanadi.
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, _intercept_pro_test_answer), group=-1)

    # ⏳ "/qoshiq"/"/vid" ikki bosqichli kiritishning kutish holatini
    # BOSHQA istalgan buyruq kelganda bekor qiladi — group=-1 bo'lgani
    # uchun BARCHA quyidagi (group=0) buyruq handlerlaridan OLDIN, lekin
    # ularni to'xtatmasdan (block qilmasdan) ishlaydi.
    app.add_handler(MessageHandler(filters.COMMAND, _clear_pending_on_other_command), group=-1)

    app.add_handler(CommandHandler("start", menu.start_cmd))
    app.add_handler(CommandHandler("cancel", menu.cancel_cmd))
    # Telegram Business Auto Reply — faqat Business akkaunt egasining bot bilan
    # shaxsiy chatida sozlanadi; javoblar incoming BUSINESS_MESSAGE update'da yuboriladi.
    app.add_handler(CommandHandler("bossiyons", business_autoreply.bossiyons_cmd, filters=filters.ChatType.PRIVATE), group=-4)
    app.add_handler(CommandHandler("al_yordamchi", al_yordamchi.al_yordamchi_cmd, filters=filters.ChatType.PRIVATE), group=-4)
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, _al_private_text_router), group=-4)
    app.add_handler(CallbackQueryHandler(business_autoreply.choice_callback, pattern=r"^bar:"), group=-4)
    app.add_handler(CallbackQueryHandler(al_yordamchi.callback, pattern=r"^al:"), group=-4)
    app.add_handler(CommandHandler("cancel", al_yordamchi.cancel_cmd, filters=filters.ChatType.PRIVATE), group=-4)
    app.add_handler(CommandHandler("cancel", business_autoreply.cancel_cmd, filters=filters.ChatType.PRIVATE), group=-4)
    business_logger.info("BUSINESS_AUTOREPLY_HANDLERS_REGISTERED group=-4 commands=bossiyons,al_yordamchi,cancel text=private callbacks=bar:*,al:*")
    logger.info("AL_ROUTER_REGISTERED group=-4 priority=before_conversations_and_universal_chat private_text_handler=_al_private_text_router stop_mode=ApplicationHandlerStop")
    # ❌ Conversation tashqarisida ishlayotgan jarayonlar uchun ham (conversation fallback'lari bundan OLDIN tekshiriladi).
    app.add_handler(CallbackQueryHandler(menu.cancel_cb, pattern=r"^cancel:all$"))
    app.add_handler(CommandHandler("yoqish", menu.group_enable_cmd))
    app.add_handler(CommandHandler("ochirish", menu.group_disable_cmd))
    # 🎁 /tabrik — private va group ikkalasida ham (filtersiz CommandHandler
    # standart holatda BARCHA chat turlarida ishlaydi, shu jumladan
    # "/tabrik@Student_ai_uz_bot ..." formatida ham).
    app.add_handler(CommandHandler("tabrik", tabrik.tabrik_cmd))
    app.add_handler(CallbackQueryHandler(tabrik.tabrik_claim_callback, pattern="^tabrik:claim:"))
    # 🔍 Xuddi shu, lekin do'st bilan chatda inline rejimda kelgan /tabrik
    # uchun (inline_message_id bilan ishlaydi, oddiy Message emas).
    app.add_handler(CallbackQueryHandler(inline_query.inline_tabrik_claim_callback, pattern="^itabrik:claim:"))
    app.add_handler(CallbackQueryHandler(inline_query.inline_qoshiq_download_callback, pattern=r"^iq:"))
    # 📇 Telegram Business — foydalanuvchi botni Settings → Telegram
    # Business → Chatbots orqali ulaganda/uzganda/sozlamasini
    # o'zgartirganda keladigan update. /tabrik'ning Business oqimi
    # (tabrik_business.py) shu saqlangan ma'lumotdan foydalanadi.
    app.add_handler(BusinessConnectionHandler(_on_business_connection), group=-5)
    app.add_handler(MessageHandler(filters.UpdateType.BUSINESS_MESSAGE, _on_business_message), group=-5)
    business_logger.info("BUSINESS_UPDATE_HANDLERS_REGISTERED group=-5 updates=business_connection,business_message")
    # 🎨 /rasim — Telegram Mini App orqali rasm chizish.
    app.add_handler(CommandHandler("rasim", rasim.rasim_cmd))
    app.add_handler(CommandHandler("muzey", _museum_command))
    # 🎬 /vid — video yuklab olish (ASCII buyruq, Privacy Mode'dan qat'i
    # nazar barcha chat turlarida ishlaydi).
    app.add_handler(CommandHandler("vid", vid.vid_cmd))
    # 🎵 /qoshiq — ASCII alias ("/qo'shiq" apostrof bilan HAM ishlaydi,
    # lekin apostrof borligi uchun Telegram uni haqiqiy buyruq deb
    # belgilamaydi — shuning uchun u universal_chat.handle_message orqali,
    # handlers/mention_dispatch.py yordamida qayta ishlanadi, qarang:
    # handlers/qoshiq.py boshidagi izoh).
    app.add_handler(CommandHandler("qoshiq", qoshiq.qoshiq_cmd))
    app.add_handler(CallbackQueryHandler(qoshiq.qoshiq_choice_callback, pattern="^song:"))
    app.add_handler(CallbackQueryHandler(qoshiq.qoshiq_page_callback, pattern="^songpage:"))

    # 💎 /pro — /tabrik'ning shaxsiy rasmli versiyasi.
    app.add_handler(CommandHandler("pro", pro_tabrik.pro_cmd))
    app.add_handler(CallbackQueryHandler(pro_tabrik.pro_claim_callback, pattern="^protabrik:claim:"))
    app.add_handler(CallbackQueryHandler(inline_query.inline_pro_claim_callback, pattern="^iprotabrik:claim:"))

    # 👤 /my — "Mening kabinetim" (rasim yuklash, Pro obuna).
    app.add_handler(CommandHandler("my", my_cabinet.my_cabinet_cmd))
    app.add_handler(CallbackQueryHandler(my_cabinet.my_cabinet_callback, pattern="^mycab:"))
    # 💎 Admin: Pro obunani tasdiqlash/rad etish — DM tugmasi VA
    # /developer > 💎 Pro obunalar bo'limi IKKALASI HAM shu bitta
    # handlerni chaqiradi (callback_data bir xil).
    app.add_handler(CallbackQueryHandler(my_cabinet.prosub_decision_callback, pattern="^prosub:"))
    # 💳 Admin: balans to'ldirish xabaridagi ✅ Tasdiqlash / ❌ Rad etish tugmalari.
    app.add_handler(CallbackQueryHandler(payment_notify.admin_payment_decision_callback, pattern="^payn:"))
    # 🖼 Kabinetga rasm yuklash — ALOHIDA guruhda (group=1), shunda
    # boshqa (masalan "Suratlarni PDF qilish") conversation'lardagi rasm
    # handlerlariga (asosiy guruh — group=0) XALAQIT bermaydi; ikkalasi
    # mustaqil ishlaydi, on_kabinet_photo esa faqat foydalanuvchi "🖼 Rasim
    # yuklash"ni bosgan bo'lsagina (user_data bayrog'i orqali) amal qiladi.
    app.add_handler(MessageHandler(filters.PHOTO, my_cabinet.on_kabinet_photo), group=1)
    # Bot biror guruhga QO'SHILGANDA avtomatik xush kelibsiz xabari va
    # standart FAOL holatni bildirish uchun (guruh holati doimiy
    # saqlanadi — batafsili storage.py > "Guruhlarda Universal chat holati").
    app.add_handler(ChatMemberHandler(menu.my_chat_member_update, ChatMemberHandler.MY_CHAT_MEMBER))

    # Har bir funksiya uchun alohida conversation (bosqichma-bosqich so'rov-javob)
    app.add_handler(build_course_work_conv())
    app.add_handler(build_essay_conv())
    app.add_handler(build_translate_conv())
    app.add_handler(build_pptx_conv())
    # Suhbat tugagach qolib ketgan eski taqdimot tugmalari (Telegram "yuklanmoqda"da qotib qolmasin).
    app.add_handler(CallbackQueryHandler(pptx_gen.stale_cb, pattern=r"^(px|pptx):"))
    app.add_handler(build_quiz_conv())
    app.add_handler(build_solve_conv())
    app.add_handler(build_summarize_conv())
    app.add_handler(build_grammar_conv())
    app.add_handler(build_citation_conv())
    app.add_handler(build_images_pdf_conv())
    app.add_handler(build_edit_pdf_conv())
    app.add_handler(build_guide_conv())
    app.add_handler(build_reminders_conv())
    app.add_handler(build_wallet_topup_conv())
    app.add_handler(build_developer_conv())
    app.add_handler(build_kino_conv())
    # Admin kino buyruqlari (conversation emas). Avval /kino_migration yozilgan edi,
    # lekin hech qachon ro'yxatga olinmagan — bot unga javob bermasdi.
    app.add_handler(CommandHandler("kino_migration", kino.kino_migration))
    app.add_handler(CommandHandler("kino_check", kino.kino_check))
    app.add_handler(CommandHandler("kino_quality", kino.kino_quality))
    # 🧮 /hisobchi — faqat admin (handler ichida ham tekshiriladi)
    app.add_handler(CommandHandler("hisobchi", hisobchi_cmd.hisobchi_cmd))
    app.add_handler(CallbackQueryHandler(hisobchi_cmd.hisobchi_callback, pattern=r"^hsb:"))

    app.add_handler(CallbackQueryHandler(menu.universal_selected, pattern="^menu:universal$"))
    app.add_handler(CallbackQueryHandler(menu.back_to_menu, pattern="^menu:back$"))

    # 💰 Balansim / 🧾 To'lovlar tarixi — conversation emas, oddiy callback
    app.add_handler(CallbackQueryHandler(wallet_ui.entry_balance, pattern="^menu:wallet_balance$"))
    app.add_handler(CallbackQueryHandler(wallet_ui.entry_history, pattern="^menu:wallet_history$"))
    app.add_handler(CallbackQueryHandler(wallet_ui.entry_invite, pattern="^menu:wallet_invite$"))

    # 🗂 Mening fayllarim — conversation emas, oddiy callback (ro'yxat + qayta yuborish)
    app.add_handler(CallbackQueryHandler(my_files.entry, pattern="^menu:myfiles$"))
    app.add_handler(CallbackQueryHandler(my_files.open_file, pattern="^myfiles:open:"))

    # 📋 Test natijasini PDF qilish — test tugagandan KEYIN (conversation allaqachon
    # tugagan holatda) bosiladigan tugma, shuning uchun ALOHIDA (conv tashqarisida) handler
    app.add_handler(CallbackQueryHandler(quiz.export_pdf, pattern="^quiz:pdf$"))

    # ⏰ Eslatmalar ro'yxati/o'chirish — reminders_conv tashqarisida ham ishlashi kerak
    app.add_handler(CallbackQueryHandler(reminders.list_reminders, pattern="^remind:list$"))
    app.add_handler(CallbackQueryHandler(reminders.delete_reminder, pattern="^remind:del:"))

    # 🎙 Ovozli xabar — istalgan paytda (hech qanday menyu tanlanmagan bo'lsa ham)
    app.add_handler(MessageHandler(filters.VOICE, voice.handle_voice))

    # 🎨 Universal chatdagi rasm chizdirish tasdig'i (✅ Ha / ❌ Yo'q)
    app.add_handler(CallbackQueryHandler(ai_image.confirm_callback, pattern="^aiimg:"))

    # UNIVERSAL CHAT — hech qanday conversation faol bo'lmaganda ishlaydi
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, universal_chat.handle_message))

    # INLINE REJIM — "@Student_ai_uz_bot savol" deb istalgan chatda yozilganda
    # (bot o'sha chatga a'zo bo'lmasa ham) ishlaydi. BotFather'da /setinline va
    # /setinlinefeedback (Enabled) sozlangan bo'lishi SHART — inline_query.py
    # faylidagi izohga qarang.
    # managed_tests inline so‘rovlari inline_query.on_inline_query ichida boshqariladi.
    app.add_handler(InlineQueryHandler(inline_query.on_inline_query))
    app.add_handler(CallbackQueryHandler(inline_query.puzzle_image_pick_callback, pattern=r"^puzzlepick:"))
    app.add_handler(ChosenInlineResultHandler(inline_query.on_chosen_inline_result))
    app.add_handler(CallbackQueryHandler(managed_tests.callback, pattern=r"^mt:"))

    app.add_error_handler(_error_handler)

    print("✅ Bot tayyor! /start yuboring.")
    # Render'da deploy almashayotganda eski instance hali bir necha soniya
    # getUpdates qilayotgan bo'lishi mumkin. PTB'ning bootstrap_retries
    # parametri aynan ishga tushirish bosqichidagi Telegram xatolarini qayta
    # urinib ko'rish uchun mo'ljallangan. Bu transient Conflict'ni botni
    # yiqitmasdan kutib o'tishga imkon beradi.
    #
    # `drop_pending_updates` faqat navbatdagi eski update'larni tozalaydi;
    # Conflict'ning o'zini hal qilmaydi. Agar boshqa instance doimiy ravishda
    # shu token bilan polling qilsa, retries tugagach xato ataylab ko'rinadi.
    try:
        # Render rolling deploy paytida eski process hali polling qilayotganida
        # yangisi ham start olishi mumkin. GitHub lease-lock yangi processni
        # eskisi to'liq to'xtab lockni bo'shatguncha kutdiradi. Lease heartbeat
        # bilan yangilanadi; SIGTERM/graceful stop'da finally lock bo'shatiladi.
        with config.github_distributed_lock(
            "telegram_polling", lease_seconds=180, wait_timeout=600, heartbeat=True
        ) as polling_lock_acquired:
            if not polling_lock_acquired:
                raise RuntimeError(
                    "Telegram polling uchun yagona instance lock olinmadi. "
                    "Eski instance to'xtaganini va GitHub ulanishini tekshiring."
                )
            logger.info("BOT_POLLING_LOCK_ACQUIRED; allowed_updates=ALL_TYPES")
            app.run_polling(
                drop_pending_updates=True,
                bootstrap_retries=config.POLLING_BOOTSTRAP_RETRIES,
                # Telegram Business ulanishi va shaxsiy Business xabarlari
                # polling orqali ham aniq so'ralishi kerak.
                allowed_updates=Update.ALL_TYPES,
            )
    except telegram.error.Conflict as e:
        logger.critical(
            "🚫 Telegram Conflict: distributed polling lock mavjud bo'lsa ham "
            "getUpdates Conflict qaytdi. Bu shu token bilan ishlayotgan boshqa "
            "tashqi server/process yoki webhook/polling aralashuvi bo'lishi mumkin. "
            f"Tafsilot: {e}"
        )
        raise


if __name__ == "__main__":
    main()
