"""
🔍 INLINE REJIM — foydalanuvchi istalgan chatda (hatto botni a'zo qilmasdan,
hatto ikki oddiy foydalanuvchi orasidagi shaxsiy chatda ham) "@BotUsername
savol" deb yozib, botning javobini o'sha chatga to'g'ridan-to'g'ri yuborishi
uchun handlerlar.

To'rtta xil oqim qo'llab-quvvatlanadi:

  A) YENGIL (oddiy savol-javob) — TEZKOR:
     1. `on_inline_query` bitta "matn" natijasi (placeholder) qaytaradi.
     2. Foydalanuvchi tanlaydi -> Telegram placeholder matnni chatga joylaydi.
     3. `on_chosen_inline_result` AI'dan javob olib, matnni yangilaydi
        (`edit_message_text`).

  B) OG'IR (kurs ishi / PDF generatsiyasi) — UZOQ DAVOM ETADI:
     1. `on_inline_query` bitta "HUJJAT" turidagi natija qaytaradi — bu
        vaqtinchalik "⏳ tayyorlanmoqda..." PDF (bot.py'dagi health-server
        orqali xizmat qilinadi). MUHIM: Telegram matn xabarini keyinchalik
        hujjatga aylantirishga ruxsat BERMAYDI, shuning uchun boshidanoq
        "hujjat" turida natija berish SHART.
     2. Foydalanuvchi tanlaydi -> Telegram vaqtinchalik PDF'ni chatga
        joylaydi (jo'natuvchi sifatida so'ragan foydalanuvchi ko'rinadi).
     3. `on_chosen_inline_result` haqiqiy generatsiyani (course_work.py)
        ishga tushiradi — bu bir necha daqiqa davom etishi mumkin. Shu vaqt
        davomida xabarning "izohi" (caption) progress bilan yangilanib
        turadi (`edit_message_caption`, tez-tez emas — Telegram limitiga
        tushib qolmaslik uchun har necha soniyada bir marta).
     4. Generatsiya tugagach, vaqtinchalik PDF haqiqiy tayyor PDF bilan
        BIR MARTA almashtiriladi (`edit_message_media`) — shu bosqichda
        fayl to'g'ridan-to'g'ri (URL orqali emas) yuklanadi.

  C) OG'IR (video/audio yuklab olish — /vid, /qo'shiq) — B bilan BIR XIL
     naqsh, faqat PDF o'rniga video/audio:
     1. "/vid <havola>" — bitta HUJJAT-turidagi placeholder natija.
        Tanlangach, `_handle_vid` video_tools.download_video() bilan
        yuklaydi va `InputMediaVideo` bilan almashtiradi.
     2. "/qo'shiq <so'rov>" — video_tools.search_tracks() orqali topilgan
        HAR BIR qo'shiq uchun ALOHIDA placeholder natija qaytariladi
        (Telegram bularni gorizontal ro'yxat sifatida ko'rsatadi — shu
        orqali foydalanuvchi "qaysi qo'shiqni xohlaysiz" deb TANLAYDI,
        aynan shu tanlov orqali qaysi biri yuklanishi aniqlanadi). Tanlangan
        BITTASI uchun `_handle_qoshiq` yuklab, `InputMediaAudio` bilan
        almashtiradi.
     Ikkalasi ham PUBLIC_BASE_URL talab qiladi (B oqimidagi kabi sabab).

  D) OG'IR (/tabrik) — matn animatsiyasi, A bilan BIR XIL mexanizm (matnni
     matn bilan almashtirish), faqat bitta emas bir nechta bosqichma-bosqich
     `edit_message_text` chaqiruvi bilan (countdown + aylanuvchi doira,
     xuddi handlers/tabrik.py'dagi kabi — mantiq tabrik_logic.py'da umumiy).
     PUBLIC_BASE_URL talab qilinmaydi (fayl emas, faqat matn).

  E) MINI APP (/rasim) — A/B/C/D'dan BUTUNLAY BOSHQACHA mexanizm, chunki
     bu yerda "natija" oldindan noma'lum (foydalanuvchi Mini App'da nima
     chizishini bot bilmaydi):
     1. `on_inline_query` odatdagidek "natijalar" ro'yxati QAYTARMAYDI —
        buning o'rniga `answer_inline_query`ning maxsus `button` parametri
        orqali BITTA "🎨 Rasm chizish" tugmasini ko'rsatadi
        (`InlineQueryResultsButton(web_app=WebAppInfo(...))`). Bu tugma
        natijalar ro'yxatidan TASHQARIDA, alohida joylashadi.
     2. Foydalanuvchi tugmani bosadi -> Mini App (webapp/rasim/) OCHILADI
        (hech qanday xabar hali yuborilmaydi!). Telegram Mini App'ga
        maxfiy `query_id` beradi (initData ichida, imzolangan holda).
     3. Foydalanuvchi chizib "📤 Uzatish"ni bosadi -> rasm bizning
        serverga (`/miniapp/rasim/upload`) yuboriladi — xuddi oddiy
        /rasim kabi, lekin `rid` "in_" prefiksi bilan farqlanadi va
        chat_id o'RNIGA `query_id` ishlatiladi.
     4. Server rasmni vaqtincha OCHIQ URL orqali xizmat qiladi va
        Telegram'ning `answer_web_app_query(query_id, InlineQueryResultPhoto)`
        metodini chaqiradi — Telegram rasmni AVTOMATIK ravishda TO'G'RI
        (do'st bilan) chatga, foydalanuvchi nomidan joylaydi. Chat_id
        HECH QACHON bizga ma'lum bo'lmaydi va kerak ham emas.
     Bu oqim `chosen_inline_result` orqali UMUMAN ishlamaydi (shuning
     uchun on_chosen_inline_result'da /rasim uchun alohida branch YO'Q).

MUHIM SOZLASH (BotFather orqali, kod bilan bog'liq emas):
  /setinline           -> inline rejimni yoqish (placeholder matn so'raladi)
  /setinlinefeedback   -> "Enabled" qilib qo'yish SHART, aks holda 2-3
                           bosqich (chosen_inline_result) ishlamaydi.

MUHIM SOZLASH (config.py / .env orqali):
  PUBLIC_BASE_URL       -> botning ochiq https manzili (Render URL'i).
                           Bo'sh bo'lsa, OG'IR oqimlar (B, C, E) o'chiriladi va
                           foydalanuvchi botning shaxsiy chatiga yo'naltiriladi
                           — YENGIL oqim (A) va /tabrik (D) baribir to'liq
                           ishlayveradi.
  ffmpeg (serverda)     -> /qo'shiq uchun MP3'ga o'tkazish SHART (video_tools.py).
"""

import asyncio
import html
import io
import logging
import re
import shutil
import tempfile
import time
import uuid

from telegram import (
    Update,
    InlineQueryResultArticle,
    InlineQueryResultAudio,
    InlineQueryResultDocument,
    InlineQueryResultPhoto,
    InlineQueryResultsButton,
    WebAppInfo,
    InputTextMessageContent,
    InputMediaDocument,
    InputMediaVideo,
    InputMediaAudio,
    InputMediaPhoto,
    InputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import ContextTypes
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.helpers import escape_markdown

import ai_draw
import config
from config import UNIVERSAL_CHAT_AI, PUBLIC_BASE_URL
from ai_clients import ask_ai
from handlers import course_work
import github_storage
import pro_tabrik_business
from pro_tabrik_business import PRO_AUDIO_PATH
import pro_tabrik_logic
import storage
import tabrik_logic
import tabrik_business
import video_tools
import inline_media
import webapp_security
import movie_watch
import game
import chat_games
import drawing_game

logger = logging.getLogger(__name__)

PLACEHOLDER_TEXT = "⏳ Javob tayyorlanmoqda..."
BOT_USERNAME = "Student_ai_uz_bot"  # faqat imzo/havola uchun, username o'zgarsa shu yerni yangilang


# ------------------------------------------------------------------
# 🔍📜 /developer > "🔍 Inline jurnali" uchun — foydalanuvchi botni
# GURUHGA A'ZO QILMASDAN yoki SHAXSIY chatda "@Student_ai_uz_bot ..."
# deb ishlatganda (inline rejim) shu yordamchilar orqali storage.py'ga
# qayd etiladi (qarang: storage.record_inline_log). Har bir chaqiruv
# nuqtasida "ishladimi/ishlamadimi va nima sababdan" aniq ko'rinadi.
# ------------------------------------------------------------------

def _user_label(user) -> str:
    if not user:
        return ""
    if user.username:
        return f"@{user.username}"
    return user.full_name or str(user.id)


def _log_inline(user, query: str, status: str, detail: str = "") -> None:
    if not user:
        return
    try:
        storage.record_inline_log(user.id, _user_label(user), query, status, detail)
    except Exception as e:
        logger.error(f"🔍 Inline jurnalga yozishda xato (e'tiborsiz qoldirildi): {type(e).__name__}: {e}")

_MAX_CACHE = 500  # eslab qolinadigan so'rovlar soni chegarasi (xotira toshib ketmasligi uchun)
MIN_CAPTION_EDIT_INTERVAL = 6  # soniya — progress xabarini juda tez-tez tahrirlamaslik uchun


# ============================================================
# MUHIM:
# Telegram ChosenInlineResult.inline_message_id ni faqat
# inline keyboard biriktirilgan xabar uchun yuboradi.
#
# Shu sababli mavjud tartibni buzmasdan inline natijaga
# bitta tugma qo'shamiz.
# ============================================================

INLINE_MESSAGE_MARKUP = InlineKeyboardMarkup([
    [
        InlineKeyboardButton(
            "🤖 Talaba AI",
            url=f"https://t.me/{BOT_USERNAME}",
        )
    ]
])


# Savol joy/manzil haqida ekanligini aniqlash uchun kalit so'zlar.
LOCATION_HINTS = re.compile(
    r"joylash|qayerda|lokatsiy|manzil|xarita|koordinat",
    re.IGNORECASE
)

LOC_TAG_RE = re.compile(
    r"\[LOC:\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]"
)

# Kurs ishi so'rovini aniqlash: "kurs ishi ... N bet/varoq/sahifa" shakli.
COURSE_WORK_HINTS = re.compile(
    r"kurs ishi|kurs loyihasi|kurs proyekti|diplom ishi",
    re.IGNORECASE
)

PAGE_RE = re.compile(
    r"(\d{1,3})\s*(bet|varoq|sahifa)",
    re.IGNORECASE
)

# Boshqa og'ir (hozircha inline'da qo'llab-quvvatlanmaydigan) vazifalar.
OTHER_HEAVY_HINTS = re.compile(
    r"tarjima qil|pdfni tahrir|pdf ni tahrir|hujjatni tuzat|suratlarni.*pdf|qollanma tayyorla",
    re.IGNORECASE,
)

# ------------------------------------------------------------------
# 🎬🎵🎁 /vid, /qo'shiq, /tabrik — inline matnda ("@Bot ..." qismi Telegram
# tomonidan avtomatik olib tashlanadi, `query`da FAQAT shundan keyingi matn
# keladi) shu buyruqlar bilan boshlanishini aniqlash uchun.
# ------------------------------------------------------------------
VID_BARE_RE = re.compile(r"^/vid(?:@\w+)?\s*$", re.IGNORECASE)
VID_WITH_URL_RE = re.compile(r"^/vid(?:@\w+)?\s+(https?://\S+)", re.IGNORECASE)


def _normalize_vid_url(url: str) -> str:
    """Inline /vid URL'ini xavfsiz normallashtiradi.
    Ba'zi inline mijozlarda bir xil URL ketma-ket ikki marta kelib qolishi
    mumkin; Telegram/yt-dlp ga bunday URL yuborilmasligi kerak.
    """
    url = (url or "").strip()
    if not url:
        return url
    # Exact duplicate: URL + URL
    if len(url) % 2 == 0:
        half = len(url) // 2
        if url[:half] == url[half:]:
            logger.warning("🎬 INLINE /vid URL DUPLICATE: bir xil URL ikki marta kelgan — bitta URL qoldirildi")
            return url[:half]
    return url

# Apostrofning barcha variantlari — handlers/qoshiq.py'dagi bilan bir xil.
QOSHIQ_BARE_RE = re.compile(r"^/(?:qo[`'\u00b4\u2018\u2019\u02bb\u02bc]shiq|qoshiq)(?:@\w+)?\s*$", re.IGNORECASE)
QOSHIQ_WITH_QUERY_RE = re.compile(r"^/(?:qo[`'\u00b4\u2018\u2019\u02bb\u02bc]shiq|qoshiq)(?:@\w+)?\s+(.+)$", re.IGNORECASE)

TABRIK_BARE_RE = re.compile(r"^/tabrik(?:@\w+)?\s*$", re.IGNORECASE)
# 🎬 /kino — inline katalog: "kino" barcha kinolarni, "kino ajdar uyi"
# nom bo'yicha katalogdan qidiradi.
KINO_RE = re.compile(r"^kino(?:\s+(.+))?$", re.IGNORECASE)
# 🎮 GAME — 1v1 shaxmat / rus shashkasi. "@Student_ai_uz_bot game"
# yozilganda aynan shu ikki o'yin ro'yxati chiqadi.
# "@Bot game" — barcha o'yinlar; "@Bot quoridor" (yoki kvoridor/koridor) — faqat Quoridor.
GAME_RE = re.compile(r"^(?:game|games|o['’‘`ʻ]?yin(?:lar)?)$", re.IGNORECASE)
QUORIDOR_RE = re.compile(r"^(?:quoridor|kvoridor|koridor|kuoridor|quorridor)$", re.IGNORECASE)

# 🎨 /rasim — ATAYLAB bo'sh query'ni ham qabul qiladi: do'st bilan chatda
# shunchaki "@Student_ai_uz_bot" deb yozib to'xtash eng qulay/tabiiy
# harakat (bo'sh inline so'rovning boshqa mazmunli natijasi yo'q — AI
# chatga bo'sh matn yuborish foydasiz), shuning uchun buni ham "rasm
# chizish" tugmasiga yo'naltiramiz. Aniq "/rasim" ham bir xil ishlaydi.
# 🎨 "@Bot rasm <tavsif>" — AI rasm chizdirish (pullik, har bir rasm uchun admin narxi).
IMAGE_INLINE_RE = re.compile(r"^(?:rasm|rasim|surat)\s*[:\-]?\s*(.*)$", re.IGNORECASE | re.DOTALL)
RASIM_RE = re.compile(r"^$|^/rasim(?:@\w+)?\s*$", re.IGNORECASE)

# 💎 /pro — /tabrik'ning shaxsiy-rasmli versiyasi (qarang: handlers/pro_tabrik.py)
PRO_WITH_TEXT_RE = re.compile(r"^/pro(?:@\w+)?\s+(.+)$", re.IGNORECASE)
PRO_BARE_RE = re.compile(r"^/pro(?:@\w+)?\s*$", re.IGNORECASE)


# ============================================================
# 1-BOSQICH: inline so'rovga TEZKOR javob
# ============================================================

async def on_inline_query(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    _raw_q = update.inline_query.query.strip()
    _first_word = _raw_q.split(" ", 1)[0].lower() if _raw_q else ""
    if _first_word in ("test", "testlar", "tests"):
        # "test", "test 10", "test pro", "test pro jas 17" va h.k. — to'liq
        # tahlil (raqam/pro/jas qo'shimchalari) handlers/managed_tests.py
        # ichida (parse_query) amalga oshiriladi; mos kelmasa jimgina hech
        # narsa qaytarilmaydi (aynan avvalgi xatti-harakat kabi).
        from handlers import managed_tests
        await managed_tests.on_inline(update, context)
        return

    # 📢 Reklama: /developer > 📢 Reklama akkaunt (Telethon) nomidan guruhga yuborayotganda
    # "@Bot ad:<id>" inline natijasini tanlaydi — shu tufayli xabar ostida botga o'tish
    # tugmasi bo'ladi (oddiy user akkaunt tugma qo'sha olmaydi). Boshqa hech qanday
    # oqimga (AI va h.k.) tushmaydi.
    if _raw_q.lower().startswith("ad:"):
        from handlers import ads as ads_ui
        await ads_ui.on_inline_ad_query(update, context)
        return

    query = update.inline_query.query.strip()
    user = update.inline_query.from_user
    logger.info("🔍 INLINE START: user_id=%s username=%s query=%r", getattr(user, "id", "?"), _user_label(user), query)

    # 🧩 PUZZLE MASTER
    # Oddiy "surat" — avvalgi kabi o'yin o'lchamlarini chiqaradi.
    # "surat 5" yoki "surat (5)" — faqat 5-suratni ko'rsatadi;
    # bu preview rejimida xona yaratilmaydi va o'yin ishga tushmaydi.
    if re.fullmatch(r"surat", query, re.IGNORECASE):
        if not PUBLIC_BASE_URL:
            await update.inline_query.answer([], cache_time=0, is_personal=True)
            return
        import puzzle_master
        shared_image = puzzle_master.choose_image(user.id)
        results = []
        for cols, rows in ((6, 4), (8, 6)):
            rid = puzzle_master.create_room(user.id, cols, shared_image)
            url = puzzle_master.room_url(rid, getattr(context.bot, "username", None))
            results.append(InlineQueryResultArticle(
                id=f"puzzle_{rid}", title=f"🧩 Puzzle Master — {cols}×{rows}",
                description=f"{cols*rows} bo‘lak • Har kim o‘z telefonida yig‘adi • Kam vaqt — 1-o‘rin",
                input_message_content=InputTextMessageContent(
                    f"🧩 <b>Puzzle Master</b>\n\n{cols}×{rows} — {cols*rows} bo‘lak.\n"
                    "Har kim o‘z telefonida, o‘z vaqtida yig‘adi. Birinchi bo‘lib kirish shart emas.\n"
                    "🏆 Reyting yig‘ishga ketgan vaqt bo‘yicha: kim kam vaqt sarflasa, 1-o‘rin!",
                    parse_mode="HTML"),
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🧩 O‘yinni boshlash", url=url)]])))
        await update.inline_query.answer(results, cache_time=0, is_personal=True)
        _log_inline(user, "surat", "queued", "Puzzle Master 6x4 / 8x6")
        return

    numbered_photo = re.fullmatch(r"surat\s*\(?\s*(\d+)\s*\)?", query, re.IGNORECASE)
    if numbered_photo:
        import puzzle_master
        requested_number = int(numbered_photo.group(1))
        photo_url, total_photos, selected_number = puzzle_master.choose_numbered_image(user.id, requested_number)
        if not photo_url:
            if total_photos:
                message = f"❌ Sizda {total_photos} ta surat bor. {requested_number}-surat topilmadi."
            else:
                message = "🗂 Hozircha suratlaringiz yo‘q. Avval /my orqali surat yuklang."
            await update.inline_query.answer([InlineQueryResultArticle(
                id=f"photo_missing_{user.id}_{requested_number}",
                title="🖼 Surat topilmadi", description=message,
                input_message_content=InputTextMessageContent(message),
            )], cache_time=0, is_personal=True)
            return
        caption = (
            f"🖼 <b>{selected_number}-surat</b> (jami {total_photos} ta)\n\n"
            "🧩 Puzzle o‘lchamlari: <b>6×4</b> (24 bo‘lak)  |  <b>8×6</b> (48 bo‘lak)"
        )
        await update.inline_query.answer([InlineQueryResultPhoto(
            id=f"photo_preview_{user.id}_{selected_number}",
            photo_url=photo_url, thumbnail_url=photo_url,
            title=f"🖼 Surat {selected_number}/{total_photos}",
            description="Faqat suratni ko‘rish uchun. 6×4 va 8×6 — mavjud puzzle o‘lchamlari.",
            caption=caption, parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("6×4 (24 bo‘lak)", callback_data=f"puzzlepick:{user.id}:{selected_number}:6"),
                InlineKeyboardButton("8×6 (48 bo‘lak)", callback_data=f"puzzlepick:{user.id}:{selected_number}:8"),
            ]]),
        )], cache_time=0, is_personal=True)
        _log_inline(user, f"surat {selected_number}", "queued", f"Photo preview {selected_number}/{total_photos}; no game created")
        return

    # --------------------------------------------------------
    # 🎨 MINI APP: /rasim (bo'sh query HAM shu yerga tushadi — yuqoridagi
    # RASIM_RE'ga izohga qarang). Boshqa hamma tekshiruvdan OLDIN, chunki
    # bo'sh query boshqa hech qanday regexga mos kelmaydi va aks holda
    # pastdagi "if not query: return" uni jimgina e'tiborsiz qoldirar edi.
    # --------------------------------------------------------

    if RASIM_RE.match(query):
        await _answer_rasim(update)
        return

    # 🏛 Shaxsiy Xotiralar muzeyini inline ulashish: @Student_ai_uz_bot muzey
    if re.fullmatch(r"muzey", query, re.IGNORECASE):
        try:
            import museum as museum_service
            conn = museum_service._db()
            row = conn.execute('SELECT id,title FROM museums WHERE owner_id=? ORDER BY created DESC LIMIT 1', (int(user.id),)).fetchone()
            invite_token = None
            if row:
                import secrets, time as _time
                invite_token = secrets.token_hex(32)
                conn.execute('INSERT INTO invites(token,museum_id,created,expires) VALUES(?,?,?,?)', (invite_token, row['id'], _time.time(), _time.time()+24*3600))
                conn.commit()
            conn.close()
            if row:
                deep_link = f"https://t.me/Student_ai_uz_bot?startapp=museum_{row['id']}_{invite_token}"
                result = InlineQueryResultArticle(
                    id=f"museum_{row['id']}",
                    title=f"🏛 {row['title']}",
                    description="Shaxsiy Xotiralar muzeyini ulashish",
                    input_message_content=InputTextMessageContent(
                        f"🏛 {row['title']}\n\nMening Xotiralar muzeyimga sayohat qiling: {deep_link}"
                    ),
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏛 Muzeyga kirish", url=deep_link)]])
                )
                await update.inline_query.answer([result], cache_time=0, is_personal=True)
            else:
                result = InlineQueryResultArticle(
                    id=f"museum-none-{user.id}", title="🏛 Avval shaxsiy muzey yarating",
                    description="/muzey buyrug‘i orqali muzey oching",
                    input_message_content=InputTextMessageContent("🏛 Shaxsiy muzeyimni hali yaratmadim. Men ham /muzey orqali yarataman.")
                )
                await update.inline_query.answer([result], cache_time=0, is_personal=True)
        except Exception as exc:
            logger.exception("Museum inline query failed: %s", type(exc).__name__)
            await update.inline_query.answer([], cache_time=0, is_personal=True)
        return

    if not query:
        return  # foydalanuvchi hali hech narsa yozmagan

    # --------------------------------------------------------
    # 🛑 QATTIQ HIMOYA (hamma narsadan OLDIN): "/tabrik" bilan boshlangan
    # HAR QANDAY so'rov faqat /tabrik funksiyasiga tegishli — pastdagi
    # boshqa hech qanday tarmoqqa (jumladan oxiridagi umumiy AI-javob
    # "chat" natijasiga) HECH QACHON tushmasligi kerak. Bu tekshiruv
    # pastdagi (asosiy) /tabrik blokidan MUSTAQIL, ATAYLAB DUBLIKAT —
    # agar u yerdagi shart negadir ishlamay qolsa ham (masalan kelajakda
    # kimdir kod tuzatib, chegara shartini buzib qo'ysa), so'rov baribir
    # shu yerda ushlanib qoladi va AI'ga umuman yuborilmaydi.
    # --------------------------------------------------------
    if re.match(r"^/tabrik(?:@\w+)?(\s|$)", query, re.IGNORECASE):
        raw_text = tabrik_logic.parse_tabrik_text(query)
        if not raw_text:
            await _answer_instruction(
                update, "🎁 /tabrik — tabrik matnini ham yozing",
                "Masalan: /tabrik Salom mening qadrli insonim...",
                query=query,
            )
            return
        custom_emojis, text = tabrik_logic.extract_emojis(raw_text)
        emojis = custom_emojis or tabrik_business.DEFAULT_EMOJIS
        short_id = tabrik_logic.store_greeting(text, emojis=emojis)
        tabrik_business.register_celebration(short_id, sender_user_id=update.inline_query.from_user.id)
        results = [
            InlineQueryResultArticle(
                id=str(uuid.uuid4()),
                title="🎁 Tabrik yuborish",
                description=text[:120],
                input_message_content=InputTextMessageContent(tabrik_logic.build_ready_card()),
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("🎁 Tabriknomani qabul qilish", callback_data=f"itabrik:claim:{short_id}")
                ]]),
            )
        ]
        await update.inline_query.answer(results, cache_time=0, is_personal=True)
        return

    cache = context.bot_data.setdefault("inline_queries", {})
    _trim_cache(cache)

    # --------------------------------------------------------
    # 🎮 1v1 O'YIN — "@Student_ai_uz_bot game"
    # Ikki natija chiqadi. Natijani chatga joylashtirganda xona allaqachon
    # yaratilgan bo'ladi; tugma shu xonani Direct Mini App sifatida ochadi.
    # Server barcha yurishlarni qayta tekshiradi.
    # --------------------------------------------------------
    if GAME_RE.match(query) or QUORIDOR_RE.match(query):
        # Shashka va X-O Telegram chatining o'zida ishlaydi.
        # Faqat Shaxmat uchun Mini App URL kerak bo'lishi mumkin.
        results=[]
        _only_quoridor = bool(QUORIDOR_RE.match(query))
        for gkey,title,desc,emoji in [
            ("chess","♟ Shaxmat","2 kishi • oq/qora • klassik yurish qoidalari","♟"),
            ("checkers","⚪ Rus shashkasi","2 kishi • majburiy urish • damka","⚪"),
            ("memory","🧠 Xotira o'yini","2 kishi • juftlik topish • katak/belgi tanlanadi","🧠"),
            ("tictactoe","❌⭕ X-O o'yini","2 kishi • 3x3 • qator/ustun/diagonal","❌"),
            ("quoridor","🧱 Quoridor","2 kishi • yo‘l topish • 10 ta devor","🧱"),
        ]:
            if _only_quoridor and gkey != "quoridor":
                continue
            rid=game.create_room(gkey,user.id)
            if not rid:
                continue
            if gkey == "quoridor":
                # Birinchi o'yinchining ismi/@username'i doskada ko'rinishi uchun.
                chat_games.q_set_profile(game.ROOMS.get(rid) or {}, user)
            if gkey == "quoridor":
                # 🧱 Quoridor — TELEGRAM MINI APP rejimida (Shaxmat kabi): natija chatga
                # tushgach "🎮 O'ynash" tugmasi xonani Direct Mini App sifatida ochadi.
                # Ikkinchi o'yinchi ham shu xabardagi tugma orqali kiradi va o'yin boshlanadi.
                # Havola uchun HAQIQIY bot username (context.bot) ishlatiladi; PUBLIC_BASE_URL
                # bo'lmasa ham natija chiqadi (Direct Mini App havolasi t.me orqali ishlaydi).
                _bun = getattr(getattr(context, "bot", None), "username", None)
                game.set_bot_username(_bun)
                url = game.room_url(gkey, rid, _bun)
                _p1 = (user.username and "@" + user.username) or user.full_name or "o‘yinchi"
                _qtext = (f"🧱 <b>QUORIDOR</b> 🏆\n\n"
                          f"🔵 1-o‘yinchi: {html.escape(str(_p1))}\n"
                          f"🔴 2-o‘yinchi: kutilmoqda…\n\n"
                          "9×9 doska • har kimda 10 ta devor • birinchi bo‘lib qarshi qatorga yetgan g‘olib.\n"
                          "👇 Tugmani bosib Mini App’da o‘ynang. Do‘stingiz ham shu xabardagi tugma orqali qo‘shiladi.\n"
                          "Agar Mini App ochilmasa — pastdagi “🤖 Bot orqali ochish” tugmasini bosing.")
                _qkb = [[InlineKeyboardButton("🎮 Quoridor o‘ynash", url=url)],
                        [InlineKeyboardButton("🤖 Bot orqali ochish (zaxira)", url=game.start_url(rid, _bun))]]
                results.append(InlineQueryResultArticle(
                    id=f"game_{gkey}_{uuid.uuid4().hex}", title=title, description=desc,
                    input_message_content=InputTextMessageContent(_qtext, parse_mode="HTML"),
                    reply_markup=InlineKeyboardMarkup(_qkb),
                ))
                continue
            if gkey in ("checkers", "tictactoe", "memory"):
                if gkey == "checkers":
                    kb = [[InlineKeyboardButton("⚪ Oq", callback_data=f"cg:side:{rid}:w"), InlineKeyboardButton("⚫ Qora", callback_data=f"cg:side:{rid}:b")], [InlineKeyboardButton("👥 Qo‘shilish", callback_data=f"cg:join:{rid}")]]
                    text = ("⚪ <b>Rus shashkasi</b>\n\n"
                            "👥 1v1 o‘yin chatning o‘zida.\n"
                            "Har bir yurish shu xabardagi tugmalar orqali qilinadi.\n"
                            "Avval rangni tanlang, sherigingiz qo‘shilsin.")
                elif gkey == "tictactoe":
                    kb = [[InlineKeyboardButton("❌ X", callback_data=f"cg:mark:{rid}:x"), InlineKeyboardButton("⭕ O", callback_data=f"cg:mark:{rid}:o")], [InlineKeyboardButton("👥 Qo‘shilish", callback_data=f"cg:join:{rid}")]]
                    text = ("❌⭕ <b>X-O o‘yini</b>\n\n"
                            "👥 1v1 o‘yin chatning o‘zida.\n"
                            "Har bir yurish shu xabardagi tugmalar orqali qilinadi.\n"
                            "Avval belgini tanlang, sherigingiz qo‘shilsin.")
                else:
                    kb = [[InlineKeyboardButton("👤 2 kishilik", callback_data=f"cg:mmode:{rid}:duel"),
                           InlineKeyboardButton("👥 Guruh bo‘lib", callback_data=f"cg:mmode:{rid}:teams")],
                          [InlineKeyboardButton("4×4", callback_data=f"cg:msize:{rid}:4x4"), InlineKeyboardButton("4×6", callback_data=f"cg:msize:{rid}:4x6"), InlineKeyboardButton("6×6", callback_data=f"cg:msize:{rid}:6x6")],
                          [InlineKeyboardButton("🍒 Mevalar", callback_data=f"cg:msym:{rid}:fruits"), InlineKeyboardButton("🔢 Raqamlar", callback_data=f"cg:msym:{rid}:numbers"), InlineKeyboardButton("🙃 Emoji", callback_data=f"cg:msym:{rid}:faces")],
                          [InlineKeyboardButton("🐇 Hayvonlar", callback_data=f"cg:msym:{rid}:animals"), InlineKeyboardButton("🚀 Kosmos", callback_data=f"cg:msym:{rid}:space"), InlineKeyboardButton("⚽ Sport", callback_data=f"cg:msym:{rid}:sports")],
                          [InlineKeyboardButton("👥 Qo‘shilish", callback_data=f"cg:join:{rid}")]]
                    text = ("🧠 <b>Aqil charxi</b>\n\n"
                            "O‘yin Telegram chatining o‘zida, Mini App’siz ishlaydi.\n"
                            "Avval 2 kishilik yoki guruh rejimini tanlang, katak va emoji turini sozlang, keyin <b>▶️ Boshlash</b> tugmasini bosing.")
                results.append(InlineQueryResultArticle(
                    id=f"game_{gkey}_{uuid.uuid4().hex}", title=title, description=desc,
                    input_message_content=InputTextMessageContent(text, parse_mode="HTML"),
                    reply_markup=InlineKeyboardMarkup(kb),
                ))
            else:
                # Shaxmat hozircha Mini App rejimida qoladi.
                if not PUBLIC_BASE_URL:
                    continue
                url=game.room_url(gkey,rid)
                results.append(InlineQueryResultArticle(
                    id=f"game_{gkey}_{uuid.uuid4().hex}", title=title, description=desc,
                    input_message_content=InputTextMessageContent(
                        f"{emoji} {title}\n\n👥 1v1 o'yin xonasi tayyor.\n👇 Ikkalangiz ham tugmani bosib Mini App'ga kiring va rang tanlang."
                    ),
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🎮 O‘yinni boshlash", url=url)]]),
                ))
        if not results:
            await _answer_instruction(update,"🎮 O'yin hozircha mavjud emas","Server sozlamasini tekshiring.",query=query)
            return
        await update.inline_query.answer(results,cache_time=0,is_personal=True)
        _log_inline(user,query,"queued","1v1 game ro'yxati ko'rsatildi")
        return

    # --------------------------------------------------------
    # 🎬 KINO — oldindan yuklangan katalogdan inline qidiruv.
    # Natija chatga tushgach, "▶️ Birga ko'rish" tugmasi orqali
    # ikki kishilik Watch Party Mini App ochiladi.
    # --------------------------------------------------------
    kino_match = KINO_RE.match(query)
    if kino_match:
        search_text = (kino_match.group(1) or "").strip()
        if not PUBLIC_BASE_URL:
            await _answer_redirect(update, query, "PUBLIC_BASE_URL sozlanmagan — Kino Mini App ochilmaydi")
            return

        movies = storage.search_movies(search_text)
        if not movies:
            await _answer_instruction(
                update,
                "🎬 Kino topilmadi",
                f"«{search_text}» bo'yicha katalogda kino yo'q." if search_text else "Katalog hali bo'sh. Admin /kino orqali kino yuklashi mumkin.",
                query=query,
            )
            return

        results = []
        for movie in movies[:10]:
            room_id = movie_watch.find_or_create_room(movie["id"], user.id)
            if not room_id:
                continue
            url = movie_watch.room_url(movie["id"], room_id)
            result_id = "kino_" + uuid.uuid4().hex
            results.append(
                InlineQueryResultArticle(
                    id=result_id,
                    title=f"🎬 {movie['title'][:80]}",
                    description="👥 2 kishi • ▶️ Birga tomosha qilish",
                    input_message_content=InputTextMessageContent(
                        f"🎬 {movie['title']}\n\n"
                        "👥 Birga tomosha qilish xonasi tayyor.\n"
                        "👇 Ikkalangiz ham «Birga ko'rish»ni bosing.",
                    ),
                    reply_markup=InlineKeyboardMarkup([[
                        InlineKeyboardButton("▶️ Birga ko'rish", url=url)
                    ]]),
                )
            )
        if not results:
            # Barcha xonalar yaratilmadi (faol xonalar limiti) — bo'sh ro'yxat o'rniga sababini ko'rsatamiz.
            await _answer_instruction(
                update, "🎬 Xonalar band",
                "Hozir faol xonalar juda ko'p. Birozdan keyin qayta urinib ko'ring.", query=query,
            )
            return
        await update.inline_query.answer(results, cache_time=3, is_personal=True)
        _log_inline(user, query, "queued", f"/kino katalog natijalari={len(results)}")
        return

    # --------------------------------------------------------
    # 🎬 OG'IR: /vid
    # --------------------------------------------------------

    if VID_WITH_URL_RE.match(query):
        if not PUBLIC_BASE_URL:
            await _answer_redirect(update, query, "PUBLIC_BASE_URL sozlanmagan — /vid inline rejimda ishlay olmaydi")
            return

        url = _normalize_vid_url(VID_WITH_URL_RE.match(query).group(1))
        result_id = str(uuid.uuid4())
        cache[result_id] = {"type": "vid", "url": url}

        results = [
            InlineQueryResultArticle(
                id=result_id,
                title="🎬 Video tayyorlanmoqda",
                description=url[:120],
                input_message_content=InputTextMessageContent(
                    f"⏳ Video yuklab olinmoqda...\n\n{url}"
                ),
                reply_markup=INLINE_MESSAGE_MARKUP,
            )
        ]
        try:
            await update.inline_query.answer(results, cache_time=0, is_personal=True)
            _log_inline(user, query, "queued", f"/vid tanlandi, download navbatga qo'yildi; result_id={result_id}")
        except Exception as e:
            logger.error("🔍 INLINE /vid answerInlineQuery XATO: %s: %s", type(e).__name__, e, exc_info=True)
            _log_inline(user, query, "error", f"answer_inline_query: {type(e).__name__}: {e}")
            raise
        return

    if VID_BARE_RE.match(query):
        await _answer_instruction(
            update, "🎬 /vid — video havolasini ham yozing",
            "Masalan: /vid https://www.youtube.com/watch?v=...",
            query=query,
        )
        return

    # --------------------------------------------------------
    # 🎵 OG'IR: /qo'shiq — har bir natija ALOHIDA tanlanadigan qilib
    # qaytariladi (Telegram ularni ro'yxat sifatida ko'rsatadi, foydalanuvchi
    # birini TANLAYDI — aynan shu orqali "qaysi qo'shiqni xohlaysiz" savolига
    # javob beriladi, alohida tugmalar shart emas).
    # --------------------------------------------------------

    if QOSHIQ_WITH_QUERY_RE.match(query):
        if not PUBLIC_BASE_URL:
            await _answer_redirect(update, query, "PUBLIC_BASE_URL sozlanmagan — /qo'shiq inline rejimda ishlay olmaydi")
            return

        search_text = QOSHIQ_WITH_QUERY_RE.match(query).group(1).strip()

        if re.match(r"^https?://\S+$", search_text, re.IGNORECASE):
            await _answer_instruction(
                update, "🎵 Bu havolaga o'xshaydi",
                "Video/audio havolasi uchun /qo'shiq emas, /vid dan foydalaning.",
                query=query,
            )
            return

        # Telegram har bir yozilgan belgi uchun inline query yuboradi. Juda
        # qisqa query'larni qidirish faqat serverni band qiladi va eski query
        # ID'si bilan answerInlineQuery qilishga olib kelishi mumkin.
        if len(search_text) < 3:
            await _answer_instruction(
                update,
                "🎵 Qidiruvni davom ettiring",
                "Kamida 3 ta harf yozing. Masalan: /qo'shiq ozodbek",
                query=query,
            )
            return

        # Bir xil query bir vaqtda ikki marta kelishi mumkin. Bitta worker
        # ishlasin, ikkala inline query esa o'sha natijani kutib ishlatsin.
        music_tasks = context.bot_data.setdefault("inline_music_tasks", {})
        task_key = search_text.casefold()
        started = time.monotonic()
        task = music_tasks.get(task_key)
        if task is None or task.done():
            task = asyncio.create_task(
                asyncio.to_thread(
                    video_tools.search_tracks_inline,
                    search_text,
                    config.QOSHIQ_SEARCH_COUNT,
                )
            )
            music_tasks[task_key] = task
            logger.info("🎵 INLINE /qo'shiq SEARCH START: user_id=%s query=%r", user.id, search_text)
        else:
            logger.info("🎵 INLINE /qo'shiq SEARCH JOIN: user_id=%s query=%r — mavjud qidiruv kutilmoqda", user.id, search_text)

        try:
            # Telegram query ID muddati tugashidan oldin javob berish uchun
            # qidiruvga qat'iy vaqt chegarasi qo'yiladi.
            tracks = await asyncio.wait_for(task, timeout=config.QOSHIQ_INLINE_SEARCH_TIMEOUT_SEC)
            logger.info(
                "🎵 INLINE /qo'shiq SEARCH OK: user_id=%s query=%r results=%d elapsed=%.2fs",
                user.id, search_text, len(tracks), time.monotonic() - started,
            )
        except asyncio.TimeoutError:
            logger.error(
                "🔴 INLINE /qo'shiq SEARCH TIMEOUT: user_id=%s query=%r elapsed=%.2fs",
                user.id, search_text, time.monotonic() - started,
            )
            await _answer_instruction(
                update,
                "🎵 Qidiruv juda sekinlashdi",
                "Qidiruv serveri vaqtida javob bermadi. Iltimos, so'rovni yana yuboring.",
                query=query,
            )
            return
        except video_tools.DownloadError as e:
            logger.error("🎵 INLINE /qo'shiq SEARCH ERROR: user_id=%s query=%r DownloadError=%s", user.id, search_text, e, exc_info=True)
            await _answer_instruction(update, "🎵 Qidiruvda xatolik", str(e), query=query)
            return
        except Exception as e:
            logger.error(f"🔍 Inline /qo'shiq qidiruvida kutilmagan xato ('{search_text}'): {type(e).__name__}: {e}", exc_info=True)
            await _answer_instruction(update, "🎵 Qidiruvda xatolik", f"Sabab: {type(e).__name__}: {e}", query=query)
            return

        results = []
        for t in tracks:
            result_id = str(uuid.uuid4())
            cache[result_id] = {"type": "qoshiq", "track": dict(t)}
            channel = video_tools.display_channel(t)
            # 🎧 Haqiqiy ("20-30 soniyalik") audio preview'ni bot ichida
            # ijro etib bo'lmaydi (Telegram inline natijalari faqat
            # HUJJAT/matn qaytara oladi, alohida audio-stream imkoniyati
            # yo'q) — shu sabab, foydalanuvchi hali yuklamasdan turib
            # eshitib ko'rishi uchun, ENG YAQIN haqiqiy yechim: manbaning
            # o'zidagi sahifaga (YouTube/SoundCloud/Telegram post) to'g'ridan
            # to'g'ri havola beramiz (talab #4 — "preview mavjud emas"
            # holatini soxta imkoniyat bilan almashtirmaslik).
            preview_markup = InlineKeyboardMarkup([
                [InlineKeyboardButton("⬇️ Yuklab olish", callback_data=f"iq:{result_id}")],
                [InlineKeyboardButton("🎧 Manbada eshitish", url=t["webpage_url"])],
                [InlineKeyboardButton("🤖 Talaba AI", url=f"https://t.me/{BOT_USERNAME}")],
            ])
            results.append(
                InlineQueryResultArticle(
                    id=result_id,
                    title=f"🎵 {video_tools.format_track_label(t, max_len=60)}",
                    description=f"{t['source_emoji']} {channel or t['source_label']}",
                    input_message_content=InputTextMessageContent(
                        f"⏳ \"{t['title']}\" yuklab olinmoqda..."
                    ),
                    reply_markup=preview_markup,
                )
            )
        try:
            await update.inline_query.answer(results, cache_time=5, is_personal=True)
        except BadRequest as e:
            # Telegram foydalanuvchi yozishni davom ettirib, query ID'si
            # eskirib qolgan bo'lsa "Query is too old..." qaytaradi. Bu
            # holatda botning o'zi yiqilmasin va aniq log qoldirsin.
            if "too old" in str(e).lower() or "query id is invalid" in str(e).lower():
                logger.warning(
                    "⚠️ INLINE /qo'shiq ANSWER EXPIRED: user_id=%s query=%r: %s",
                    user.id, search_text, e,
                )
                return
            logger.error(
                "🔴 INLINE /qo'shiq ANSWER ERROR: user_id=%s query=%r %s: %s",
                user.id, search_text, type(e).__name__, e, exc_info=True,
            )
            raise
        return

    if QOSHIQ_BARE_RE.match(query):
        await _answer_instruction(
            update, "🎵 /qo'shiq — ijrochi yoki qo'shiq nomini ham yozing",
            "Masalan: /qo'shiq Ozodbek Nazarbekov",
            query=query,
        )
        return

    # NOTE: /tabrik uchun alohida tarmoq bu yerda ATAYLAB YO'Q — bu
    # so'rovlar funksiya boshidagi "🛑 QATTIQ HIMOYA" bloki tomonidan
    # allaqachon to'liq qayta ishlanib, shu yergacha yetib kelmaydi.

    # --------------------------------------------------------
    # 💎 /pro — do'stning private chatiga Telegram BUSINESS API orqali
    # BOSQICHMA-BOSQICH (har bosishda bitta emoji) yuboriladigan tabriknoma
    # (qarang: pro_tabrik_business.py). Kontent modeli (matn + emoji)
    # /tabrik bilan AYNAN BIR XIL bo'lgani uchun bir xil `tabrik_logic`
    # ombori qayta ishlatiladi (rasm YO'Q — eski slайд-shou versiyasidan
    # farqli, shuning uchun PUBLIC_BASE_URL/GitHub rasmlari SHART EMAS).
    #
    # Boshlang'ich natija — AGAR audio fayl + PUBLIC_BASE_URL sozlangan
    # bo'lsa — "🎵 Ovozli xabar" (InlineQueryResultAudio, ▶️ Play bilan
    # ko'rinadi) va tagida "🎁 Tabriknomani qabul qilish" tugmasi BITTA
    # xabarda. Audio sozlanmagan bo'lsa — /tabrik bilan BIR XIL oddiy matn
    # natijasiga qaytadi (7-band: audio ishlamasa ham oqim to'xtamasin).
    # --------------------------------------------------------

    if PRO_WITH_TEXT_RE.match(query):
        raw_text = pro_tabrik_logic.parse_pro_text(query)
        if raw_text:
            custom_emojis, text = tabrik_logic.extract_emojis(raw_text)
            emojis = custom_emojis or pro_tabrik_business.DEFAULT_EMOJIS
            short_id = tabrik_logic.store_greeting(text, emojis=emojis)
            pro_tabrik_business.register_pro_celebration(short_id, sender_user_id=update.inline_query.from_user.id)
            ready_markup = InlineKeyboardMarkup([[
                InlineKeyboardButton("🎁 Tabriknomani qabul qilish", callback_data=f"iprotabrik:claim:{short_id}")
            ]])

            if PUBLIC_BASE_URL and pro_tabrik_business.audio_available():
                results = [
                    InlineQueryResultAudio(
                        id=str(uuid.uuid4()),
                        audio_url=f"{PUBLIC_BASE_URL}/pro_audio.mp3",
                        title="🎵 Ovozli xabar",
                        performer="Talaba AI",
                        caption=pro_tabrik_business.build_ready_card(),
                        reply_markup=ready_markup,
                    )
                ]
                logger.info(f"💎 Inline /pro: audio bilan natija ({PRO_AUDIO_PATH}).")
            else:
                logger.info("💎 Inline /pro: audio sozlanmagan (PUBLIC_BASE_URL yoki fayl yo'q) — faqat matn+tugma bilan davom etiladi.")
                results = [
                    InlineQueryResultArticle(
                        id=str(uuid.uuid4()),
                        title="💎 Pro tabrik yuborish",
                        description=text[:120],
                        input_message_content=InputTextMessageContent(pro_tabrik_business.build_ready_card()),
                        reply_markup=ready_markup,
                    )
                ]
            await update.inline_query.answer(results, cache_time=0, is_personal=True)
            return

    if PRO_BARE_RE.match(query):
        await _answer_instruction(
            update, "💎 /pro — tabrik matnini ham yozing",
            "Masalan: /pro Salom mening aziz do'stim...",
            query=query,
        )
        return

    # --------------------------------------------------------
    # 🎨 AI RASM CHIZDIRISH: "rasm quyosh botayotgan dengiz"
    # --------------------------------------------------------
    m_img = IMAGE_INLINE_RE.match(query)
    if m_img:
        desc = m_img.group(1).strip()
        price = ai_draw.image_price()
        if len(desc) < 3:
            await _answer_instruction(
                update, "🎨 Rasm chizdirish — tasvirni yozing",
                f"Masalan: rasm quyosh botayotgan dengiz • narxi: {ai_draw.fmt_sum(price)}",
                query=query,
            )
            return
        if not PUBLIC_BASE_URL:
            await _answer_redirect(update, query, "PUBLIC_BASE_URL sozlanmagan")
            return
        result_id = str(uuid.uuid4())
        cache[result_id] = {"type": "ai_image", "desc": desc[:500]}
        await update.inline_query.answer(
            [InlineQueryResultPhoto(
                id=result_id,
                photo_url=f"{PUBLIC_BASE_URL}/placeholder.png",
                thumbnail_url=f"{PUBLIC_BASE_URL}/placeholder.png",
                title=f"🎨 Rasm chizish — {ai_draw.fmt_sum(price)}" if price else "🎨 Rasm chizish",
                description=desc[:120],
                caption=f"⏳ Rasm chizilmoqda: {desc[:150]}",
                reply_markup=INLINE_MESSAGE_MARKUP,
            )],
            cache_time=0, is_personal=True,
        )
        return

    # --------------------------------------------------------
    # OG'IR: kurs ishi
    # --------------------------------------------------------

    if COURSE_WORK_HINTS.search(query):
        m = PAGE_RE.search(query)

        if m and PUBLIC_BASE_URL:
            pages = int(m.group(1))

            topic = course_work.clean_topic(
                (query[:m.start()] + query[m.end():]).strip()
            )

            if topic:
                result_id = str(uuid.uuid4())

                cache[result_id] = {
                    "type": "course_work",
                    "topic": topic,
                    "pages": pages,
                }

                results = [
                    InlineQueryResultDocument(
                        id=result_id,
                        title=f"📄 Kurs ishi: {topic}",
                        description=(
                            f"{pages}+ bet — bosing, "
                            f"generatsiya boshlanadi (bir necha daqiqa)"
                        ),
                        document_url=(
                            f"{PUBLIC_BASE_URL}/placeholder.pdf"
                        ),
                        mime_type="application/pdf",
                        caption=(
                            f"⏳ *{topic}*\n"
                            f"{pages}+ betlik kurs ishi tayyorlanmoqda... "
                            "Bu bir necha daqiqa davom etishi mumkin, "
                            "iltimos kuting."
                        ),
                        parse_mode=ParseMode.MARKDOWN,

                        # MUHIM:
                        # inline_message_id kelishi uchun keyboard
                        # biriktiriladi.
                        reply_markup=INLINE_MESSAGE_MARKUP,
                    )
                ]

                await update.inline_query.answer(
                    results,
                    cache_time=0,
                    is_personal=True
                )

                return

        # PUBLIC_BASE_URL sozlanmagan yoki bet soni topilmadi
        # -> shaxsiy chatga yo'naltiramiz
        reason = (
            "PUBLIC_BASE_URL sozlanmagan" if not PUBLIC_BASE_URL
            else "kurs ishi so'rovida bet soni yoki mavzu aniqlanmadi"
        )
        await _answer_redirect(update, query, reason)
        return

    # --------------------------------------------------------
    # Hozircha inline'da qo'llab-quvvatlanmaydigan boshqa
    # og'ir vazifalar
    # --------------------------------------------------------

    if OTHER_HEAVY_HINTS.search(query):
        await _answer_redirect(update, query, "bu vazifa turi hozircha inline rejimda qo'llab-quvvatlanmaydi")
        return

    # --------------------------------------------------------
    # YENGIL: oddiy savol-javob
    # --------------------------------------------------------

    result_id = str(uuid.uuid4())

    cache[result_id] = {
        "type": "chat",
        "query": query
    }

    results = [
        InlineQueryResultArticle(
            id=result_id,
            title="💬 Talaba AI javobi",
            description=query[:120],
            input_message_content=InputTextMessageContent(
                PLACEHOLDER_TEXT
            ),

            # MUHIM:
            # Shu keyboard sabab Telegram
            # chosen.inline_message_id beradi.
            reply_markup=INLINE_MESSAGE_MARKUP,
        )
    ]

    await update.inline_query.answer(
        results,
        cache_time=0,
        is_personal=True
    )


async def _answer_redirect(
    update: Update,
    query: str,
    reason: str = "og'ir vazifa inline rejimda bajarilmaydi — shaxsiy chatga yo'naltirildi",
):
    results = [
        InlineQueryResultArticle(
            id=str(uuid.uuid4()),
            title="📄 Bu vazifa botning shaxsiy chatida bajariladi",
            description="Bosing va botga o'ting, u yerda davom etadi",
            input_message_content=InputTextMessageContent(
                f"📄 \"{query}\" — bu vazifani bajarish uchun "
                f"botning shaxsiy chatiga o'ting: "
                f"https://t.me/{BOT_USERNAME}"
            ),
        )
    ]

    await update.inline_query.answer(
        results,
        cache_time=0,
        is_personal=True
    )
    _log_inline(update.inline_query.from_user, query, "redirect", reason)


async def _answer_instruction(update: Update, title: str, description: str, query: str | None = None):
    """Foydalanuvchi buyruqni to'liq yozmagan (masalan faqat "/vid",
    havolasiz) holatlarda ko'rsatiladigan, keshlanmaydigan ko'rsatma
    natijasi — tanlansa ham hech qanday og'ir ish boshlanmaydi, faqat
    o'sha ko'rsatma matni chatga joylanadi."""
    results = [
        InlineQueryResultArticle(
            id=str(uuid.uuid4()),
            title=title,
            description=description,
            input_message_content=InputTextMessageContent(f"{title}\n{description}"),
        )
    ]
    await update.inline_query.answer(results, cache_time=0, is_personal=True)
    _log_inline(update.inline_query.from_user, query if query is not None else title, "instruction", description)


async def _answer_rasim(update: Update) -> None:
    """🎨 Rasm chizish 1v1 o'yini uchun inline natija.

    Natija chatga joylashtiriladi va ikkala tomon aynan shu xabardagi
    bitta tugma orqali bir xil Direct Mini App xonasiga kiradi.
    """
    if not PUBLIC_BASE_URL:
        await _answer_redirect(update, "/rasim")
        return

    user_id = update.inline_query.from_user.id
    rid = drawing_game.create_room(user_id)
    try:
        url = drawing_game.room_url(rid)
    except ValueError as e:
        logger.error("🎨 /rasim: Direct Mini App URL yaratilmadi: %s", e, exc_info=True)
        await _answer_redirect(update, "/rasim")
        return

    result = InlineQueryResultArticle(
        id=f"draw_{rid}",
        title="🎨 Rasm chizish — 1v1",
        description="👥 Do'stingiz bilan bir xil topshiriqni chizing • AI hakam baholaydi",
        input_message_content=InputTextMessageContent(
            "🎨 Rasm chizish — 1v1\n\n"
            "👥 Ikkingizga ham bir xil topshiriq beriladi.\n"
            "✏️ Har kim o'z rasmini alohida chizadi.\n"
            "🏆 Ikkala rasm yuborilgach AI hakam natijani chiqaradi."
        ),
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("🎨 Rasm chizishni boshlash", url=url)
        ]]),
    )
    await update.inline_query.answer(
        [result],
        cache_time=0,
        is_personal=True,
    )
    _log_inline(update.inline_query.from_user, "/rasim", "queued", f"1v1 drawing room={rid}")


def _trim_cache(cache: dict):
    if len(cache) > _MAX_CACHE:
        for old_key in list(cache.keys())[
            :len(cache) - _MAX_CACHE
        ]:
            cache.pop(old_key, None)


# ============================================================
# 2-BOSQICH: foydalanuvchi natijani tanlagach
# ============================================================

async def on_chosen_inline_result(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    chosen = update.chosen_inline_result

    inline_message_id = chosen.inline_message_id

    # 🎬 /kino natijalari faqat Watch Party Mini App uchun mo'ljallangan.
    # Tanlangan kino hech qachon Universal AI oqimiga tushmasligi kerak.
    # Kesh server restartidan keyin yo'qolgan bo'lsa ham `chosen.query`
    # orqali bu maxsus oqimni aniqlab, shu yerning o'zida to'xtatamiz.
    special_query = (chosen.query or "").strip()

    # 🧩🎨 Puzzle/rasm inline natijalari hech qachon oddiy matnli AI savoliga
    # aylanmasin. Cache server restartida yo'qolgan bo'lsa ham result_id/query
    # orqali taniladi va pastdagi fallback _handle_chat() ga o'tkazilmaydi.
    result_id = str(chosen.result_id or "")
    if (
        result_id.startswith(("puzzle_", "draw_", "photo_preview_", "photo_missing_"))
        or re.fullmatch(r"surat", special_query, re.IGNORECASE)
        or RASIM_RE.match(special_query)
    ):
        logger.info(
            "🧩🎨 [CHOSEN_INLINE] Puzzle/Rasm natijasi — matnli AI bloklandi "
            "(user_id=%s result_id=%s query=%r)",
            getattr(chosen.from_user, "id", "?"), result_id, special_query[:100],
        )
        return
    # 📝 TEST INLINE NATIJASI: hech qachon universal AI oqimiga tushmasin.
    # Cache yo‘qolgan yoki restart bo‘lgan taqdirda ham query/result_id orqali
    # qat’iy to‘xtatiladi.
    if chosen.result_id.startswith("managed-tests") or re.match(r"^test(?:lar|s)?(?:\s|$)", special_query, re.IGNORECASE):
        logger.info("📝 [CHOSEN_INLINE] test natijasi tanlandi — AI ga yuborilmaydi")
        return

    # 📢 Reklama natijasi tanlanganda ham AI/edit oqimiga tushmaydi.
    if chosen.result_id.startswith("ads_") or special_query.lower().startswith("ad:"):
        logger.info("📢 [CHOSEN_INLINE] reklama natijasi yuborildi (user_id=%s)", getattr(chosen.from_user, "id", "?"))
        return

    # 🎮 GAME ham og'ir/AI oqim emas: natija tanlanganda AI chaqirilmasin.
    # Cache restart bo'lsa ham query/result_id orqali aniqlanadi.
    if chosen.result_id.startswith("game_") or re.match(r"^game(?:\s+|$)", special_query, re.IGNORECASE):
        logger.info(
            "🎮 [CHOSEN_INLINE] /game natijasi tanlandi — AI'ga YUBORILMAYDI "
            "(user_id=%s, query=%r, result_id=%s)",
            getattr(chosen.from_user, "id", "?"), special_query[:120], chosen.result_id,
        )
        return

    if chosen.result_id.startswith("kino_") or re.match(r"^kino(?:\s+|$)", special_query, re.IGNORECASE):
        logger.info(
            "🎬 [CHOSEN_INLINE] /kino natijasi tanlandi — AI'ga YUBORILMAYDI "
            "(user_id=%s, query=%r, result_id=%s)",
            getattr(chosen.from_user, "id", "?"), special_query[:120], chosen.result_id,
        )
        # Kino natijasi xabar sifatida yuborilgach, uning ichidagi
        # "▶️ Birga ko'rish" direct Mini App tugmasi ishlaydi. Bu yerda
        # hech qanday edit/AI chaqiruvi kerak emas.
        return

    cache = context.bot_data.get("inline_queries", {})
    entry = cache.pop(chosen.result_id, None)

    if not inline_message_id:
        # Telegram hujjatlariga ko'ra inline_message_id faqat inline natija
        # inline keyboard bilan yuborilganda keladi. Biz /qo'shiq natijasiga
        # fallback callback tugmasini ham qo'shamiz, shuning uchun bitta
        # Telegram/client holati inline_message_id bermasa ham tanlangan trek
        # yo'qolib ketmaydi: foydalanuvchi "⬇️ Yuklab olish"ni bosishi mumkin.
        # Bu yerda cache entry'ni qayta saqlaymiz, chunki callback keyin
        # result_id orqali aynan shu trekni oladi.
        if entry:
            cache[chosen.result_id] = entry
        logger.warning(
            "⚠️ CHOSEN INLINE: inline_message_id kelmadi. result_id=%s query=%r user_id=%s. "
            "Fallback callback orqali davom etish mumkin.",
            chosen.result_id, chosen.query, getattr(chosen.from_user, "id", "?"),
        )
        _log_inline(
            chosen.from_user,
            chosen.query or "",
            "warning",
            "chosen_inline_result: inline_message_id yo'q; fallback tugmasi mavjud",
        )
        return

    # 🔍📜 /developer > "🔍 Inline jurnali" uchun — natijani TANLAGAN
    # foydalanuvchi (ChosenInlineResult'ning o'zida keladi, qayta so'rash
    # shart emas).
    user = chosen.from_user

    # --------------------------------------------------------
    # KURS ISHI
    # --------------------------------------------------------

    if entry and entry.get("type") == "course_work":
        await _handle_course_work(
            context,
            inline_message_id,
            entry["topic"],
            entry["pages"],
            user,
        )
        return

    # --------------------------------------------------------
    # 🎬 /vid
    # --------------------------------------------------------

    if entry and entry.get("type") == "ai_image":
        await _handle_ai_image(context, inline_message_id, entry.get("desc", ""), user)
        return

    # Cache yo'qolgan bo'lsa ham "rasm <tavsif>" oddiy chat AI'ga yuborilmaydi.
    # Inline AI rasm generatsiyasi faqat yuqoridagi ai_image cache bilan bajariladi.
    if IMAGE_INLINE_RE.match(special_query):
        logger.warning(
            "🎨 [CHOSEN_INLINE] Rasm generatsiyasi cache topilmadi — matnli AI bloklandi "
            "(user_id=%s result_id=%s query=%r)",
            getattr(user, "id", "?"), result_id, special_query[:100],
        )
        return

    if entry and entry.get("type") == "vid":
        await _handle_vid(context, inline_message_id, entry["url"], user)
        return

    # --------------------------------------------------------
    # 🎵 /qo'shiq
    # --------------------------------------------------------

    if entry and entry.get("type") == "qoshiq":
        await _handle_qoshiq(context, inline_message_id, entry.get("track") or {}, user)
        return

    # 🎁 /tabrik va 💎 /pro uchun bu yerda ATAYLAB hech narsa yo'q —
    # ikkalasi ham animatsiyani xabar TANLANGANDA emas, faqat "🎁/💎
    # Tabriknomani qabul qilish" tugmasi bosilganda (mos claim_callback
    # orqali) boshlaydi.
    #
    # 🐞 TOPILGAN HAQIQIY XATO (va uning UMUMLASHTIRILGAN yechimi): AGAR
    # biror sababdan (server qayta ishga tushishi, kesh tozalanishi,
    # _MAX_CACHE chegarasidan chiqib ketishi va h.k.) `entry` shu yerda
    # YO'Q bo'lib qolsa, pastdagi "ODDIY AI SAVOL" bo'limi `chosen.query`ni
    # (ya'ni butun "/buyruq <matn>" satrini) AI'ga SAVOL sifatida yuborib
    # yuborardi. Bu FAQAT /tabrik uchun emas — /pro (kesh UMUMAN ishlatmaydi,
    # shuning uchun bu holat har doim yuz beradi), /vid va /qo'shiq
    # (kesh yo'qolib qolsa) uchun ham AYNAN shu xato takrorlanardi. Shu
    # sabab BARCHA maxsus buyruqlar bu yerda ANIQ to'xtatiladi — hech
    # qachon AI'ga yuborilmaydi:
    if re.match(r"^/tabrik(?:@\w+)?(\s|$)", special_query, re.IGNORECASE):
        logger.info(
            f"🎁 [CHOSEN_INLINE] /tabrik natijasi tanlandi — AI'ga YUBORILMAYDI "
            f"(user_id={user.id if user else '?'}, query='{special_query[:80]}')"
        )
        return

    if re.match(r"^/pro(?:@\w+)?(\s|$)", special_query, re.IGNORECASE):
        # 💎 /pro ham /tabrik kabi FAQAT tugma orqali (inline_pro_claim_callback)
        # ishlaydi — kesh UMUMAN yozilmaydi, shuning uchun `entry` bu yerda
        # HAR DOIM None. Avval shu holat guardsiz to'g'ridan-to'g'ri
        # AI'ga ketardi ("/pro salom do'stim..." matni savol sifatida
        # yuborilardi) — aynan foydalanuvchi duch kelgan xato shu edi.
        logger.info(
            f"💎 [CHOSEN_INLINE] /pro natijasi tanlandi — AI'ga YUBORILMAYDI "
            f"(user_id={user.id if user else '?'}, query='{special_query[:80]}')"
        )
        return

    if VID_WITH_URL_RE.match(special_query):
        # 🎬 /vid uchun, agar kesh (masalan server qayta ishga tushgani
        # sabab) yo'qolgan bo'lsa ham, havolaning o'zi so'rov matnida
        # bor — shuning uchun AI'ga yuborish o'rniga yuklab olishni shu
        # yerdan qayta tiklab ishga tushiramiz (foydalanuvchi uchun
        # ko'rinmas tarzda tuzatiladi).
        if not entry:
            url = _normalize_vid_url(VID_WITH_URL_RE.match(special_query).group(1))
            logger.warning(
                f"🎬 [CHOSEN_INLINE] /vid uchun kesh topilmadi — URL so'rovdan "
                f"qayta tiklanib, yuklash boshlanmoqda (url={url})."
            )
            await _handle_vid(context, inline_message_id, url, user)
            return

    if re.match(r"^/vid(?:@\w+)?(\s|$)", special_query, re.IGNORECASE):
        logger.warning(
            f"🎬 [CHOSEN_INLINE] /vid natijasi tanlandi, lekin havola "
            f"aniqlanmadi — AI'ga YUBORILMAYDI (query='{special_query[:80]}')."
        )
        return

    if re.match(r"^/(?:qo[`'\u00b4\u2018\u2019\u02bb\u02bc]shiq|qoshiq)(?:@\w+)?(\s|$)", special_query, re.IGNORECASE):
        # 🎵 /qo'shiq uchun kesh yo'qolgan bo'lsa, aynan qaysi qo'shiq
        # tanlanganini (uning yuklab olish havolasini) qayta tiklab
        # bo'lmaydi — shu sabab AI'ga yuborish o'rniga foydalanuvchiga
        # qayta urinib ko'rishni so'raymiz.
        logger.warning(
            f"🎵 [CHOSEN_INLINE] /qo'shiq uchun kesh topilmadi — AI'ga "
            f"YUBORILMAYDI (query='{special_query[:80]}')."
        )
        try:
            await context.bot.edit_message_caption(
                inline_message_id=inline_message_id,
                caption=(
                    "❌ Bu so'rov muddati o'tib ketgan (server qayta ishga "
                    "tushgan bo'lishi mumkin). Iltimos, qidiruvni qaytadan "
                    f"boshlang: /qo'shiq ...\n\n🤖 Talaba AI — @{BOT_USERNAME}"
                ),
                reply_markup=INLINE_MESSAGE_MARKUP,
            )
        except Exception as e:
            logger.warning(f"🎵 Inline /qo'shiq kesh-yo'q xabarini caption orqali yangilab bo'lmadi: {type(e).__name__}: {e}")
        _log_inline(user, special_query, "error", "kesh topilmadi (server qayta ishga tushgan yoki muddati o'tgan)")
        return

    # --------------------------------------------------------
    # ODDIY AI SAVOL
    # --------------------------------------------------------

    query = (
        (entry or {}).get("query")
        or chosen.query
    )

    if not query:
        return

    await _handle_chat(
        context,
        inline_message_id,
        query,
        user,
    )


# ============================================================
# YENGIL OQIM:
# oddiy savol-javob
# ============================================================

async def _handle_chat(
    context: ContextTypes.DEFAULT_TYPE,
    inline_message_id: str,
    query: str,
    user=None,
):
    wants_location = bool(
        LOCATION_HINTS.search(query)
    )

    system = (
        "Siz do'stona va bilimdon AI yordamchisiz "
        "(ismingiz — Dase). O'zbek tilida "
        "(agar savol boshqa tilda bo'lmasa), aniq va "
        "Telegram xabari uchun mos qisqalikda "
        "(taxminan 3-8 gap) javob bering."
    )

    if wants_location:
        system += (
            " Savolda aniq geografik joy so'ralgan bo'lsa, "
            "javob oxiriga ANIQ shu formatda koordinata "
            "qo'shing: [LOC: kenglik,uzunlik] "
            "(masalan [LOC: 41.311081,69.240562]). "
            "Bu texnik belgi — uni matn ichida boshqa joyda "
            "ishlatmang, faqat eng oxiriga bir marta qo'shing."
        )

    answer = await ask_ai(
        UNIVERSAL_CHAT_AI,
        query,
        system
    )

    if not answer:
        logger.error(
            f"🔍 Inline javob QAYTMADI: "
            f"query='{query[:80]}' — sababi yuqoridagi "
            f"ai_clients loglarida."
        )

        await _safe_edit_text(
            context,
            inline_message_id,
            (
                f"❌ Javob berib bo'lmadi. "
                f"Botning shaxsiy chatida qayta urinib ko'ring: "
                f"https://t.me/{BOT_USERNAME}"
            ),
            reply_markup=INLINE_MESSAGE_MARKUP,
        )

        _log_inline(user, query, "error", "AI javob qaytarmadi (ai_clients loglariga qarang)")
        return

    # --------------------------------------------------------
    # LOCATION
    # --------------------------------------------------------

    maps_line = ""

    m = LOC_TAG_RE.search(answer)

    if m:
        lat = m.group(1)
        lon = m.group(2)

        answer = LOC_TAG_RE.sub(
            "",
            answer
        ).strip()

        maps_line = (
            f"\n\n📍 [Xaritada ko'rish]"
            f"(https://www.google.com/maps?q={lat},{lon})"
        )

    # --------------------------------------------------------
    # YAKUNIY JAVOB
    # --------------------------------------------------------

    final_text = (
        f"{answer}"
        f"{maps_line}"
        f"\n\n🤖 Talaba AI — @{BOT_USERNAME}"
    )

    await _safe_edit_text(
        context,
        inline_message_id,
        final_text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=INLINE_MESSAGE_MARKUP,
    )
    _log_inline(user, query, "ok")


# ============================================================
# XAVFSIZ TEXT EDIT
# ============================================================

async def _safe_edit_text(
    context,
    inline_message_id,
    text,
    parse_mode=None,
    reply_markup=None
):
    try:
        await context.bot.edit_message_text(
            inline_message_id=inline_message_id,
            text=text,
            parse_mode=parse_mode,
            reply_markup=reply_markup
        )

    except BadRequest as e:

        if "not modified" in str(e).lower():
            return

        logger.error(
            f"Inline matnni tahrirlashda xato: {e}"
        )

        # Markdown xato bo'lsa oddiy matn bilan qayta urinib ko'ramiz
        if parse_mode:
            try:
                await context.bot.edit_message_text(
                    inline_message_id=inline_message_id,
                    text=text,
                    reply_markup=reply_markup
                )

            except Exception as e2:
                logger.error(
                    f"Inline matnni tahrirlashda "
                    f"takroriy xato: {e2}"
                )

    except Exception as e:
        logger.error(
            f"Inline matnni tahrirlashda xato: {e}"
        )


# ============================================================
# OG'IR OQIM:
# kurs ishi / PDF
# ============================================================

class _InlineCaptionStatus:
    """
    course_work.generate_course_work() ga 'status_msg' sifatida beriladi —
    Telegram Message obyektiga o'xshab '.edit_text(text, parse_mode=...)'
    metodiga ega, lekin ichida haqiqatda xabarning CAPTION'ini
    tahrirlaydi.

    Telegram edit limitiga tushib qolmaslik uchun tez-tez
    chaqirilgan yangilanishlarni o'zi siqib qoldiradi.
    """

    def __init__(
        self,
        bot,
        inline_message_id: str
    ):
        self._bot = bot
        self._id = inline_message_id
        self._last_edit = 0.0

    async def edit_text(
        self,
        text: str,
        parse_mode=None
    ):
        now = time.monotonic()

        if now - self._last_edit < MIN_CAPTION_EDIT_INTERVAL:
            return

        self._last_edit = now

        try:
            await self._bot.edit_message_caption(
                inline_message_id=self._id,
                caption=text[:1024],
                parse_mode=parse_mode
            )

        except BadRequest as e:

            if "not modified" not in str(e).lower():
                logger.warning(
                    "Inline caption tahrirlashda xato "
                    f"(e'tiborsiz qoldirildi): {e}"
                )

        except Exception as e:
            logger.warning(
                "Inline caption tahrirlashda xato "
                f"(e'tiborsiz qoldirildi): {e}"
            )


async def _handle_ai_image(context: ContextTypes.DEFAULT_TYPE, inline_message_id: str, desc: str, user=None):
    """🎨 Inline AI rasm: pul band qilinadi → rasm chiziladi → xabar rasm bilan
    almashtiriladi → pul yechiladi. Xatoda pul yechilmaydi."""
    async def _fail(text: str):
        try:
            await context.bot.edit_message_caption(inline_message_id=inline_message_id, caption=text,
                                                   reply_markup=INLINE_MESSAGE_MARKUP)
        except Exception as e:
            logger.error(f"🎨 Inline xato xabarini yozib bo'lmadi: {e}")

    uid = getattr(user, "id", None)
    if not uid:
        await _fail("❌ Foydalanuvchi aniqlanmadi.")
        return
    hold = ai_draw.reserve(uid, ai_draw.IMAGE_FEATURE_ID, ai_draw.image_price())
    if hold.status == "insufficient":
        await _fail(f"❌ Balans yetarli emas: kerak {ai_draw.fmt_sum(hold.amount)}, mavjud {ai_draw.fmt_sum(hold.available)}. "
                    f"Balansni to'ldirish: https://t.me/{BOT_USERNAME}")
        _log_inline(user, f"rasm: {desc}", "error", "balans yetarli emas")
        return
    if hold.status == "disabled":
        await _fail("🚫 Rasm chizdirish hozircha o'chirilgan.")
        return

    data = await ai_draw.draw_image(uid, desc)
    if not data:
        ai_draw.release(hold, "inline rasm chizilmadi")
        await _fail("❌ Rasmni chizib bo'lmadi. Pul yechilmadi.")
        _log_inline(user, f"rasm: {desc}", "error", "rasm chizilmadi")
        return
    path = None
    try:
        import os
        fd, path = tempfile.mkstemp(suffix=".jpg")
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        url = inline_media.publish(path, "photo")
        await context.bot.edit_message_media(
            inline_message_id=inline_message_id,
            media=InputMediaPhoto(media=url, caption=f"🎨 {desc[:200]}\n\n🤖 Talaba AI — @{BOT_USERNAME}"),
            reply_markup=INLINE_MESSAGE_MARKUP,
        )
    except Exception as e:
        logger.error(f"🎨 Inline rasmni joylashda xato: {type(e).__name__}: {e}", exc_info=True)
        ai_draw.release(hold, "inline rasm joylanmadi")
        await _fail("❌ Rasmni shu yerga joylab bo'lmadi. Pul yechilmadi.")
        _log_inline(user, f"rasm: {desc}", "error", f"joylashda xato: {type(e).__name__}")
        return
    finally:
        if path:
            try:
                import os
                os.remove(path)
            except OSError:
                pass
    ai_draw.commit(hold)
    _log_inline(user, f"rasm: {desc}", "ok")



async def _handle_course_work(
    context: ContextTypes.DEFAULT_TYPE,
    inline_message_id: str,
    topic: str,
    pages: int,
    user=None,
):
    status_proxy = _InlineCaptionStatus(
        context.bot,
        inline_message_id
    )

    try:
        result = await course_work.generate_course_work(
            topic,
            pages,
            status_proxy
        )

    except Exception as e:
        logger.error(
            f"Inline kurs ishi generatsiyasida xato "
            f"('{topic}'): {e}",
            exc_info=True
        )

        result = None

    # --------------------------------------------------------
    # GENERATSIYA XATOSI
    # --------------------------------------------------------

    if not result:

        try:
            await context.bot.edit_message_caption(
                inline_message_id=inline_message_id,
                caption=(
                    f"❌ \"{topic}\" uchun kurs ishini "
                    f"yaratib bo'lmadi — AI xizmatlari hozir "
                    f"javob bermayapti. Botning shaxsiy chatida "
                    f"qayta urinib ko'ring: "
                    f"https://t.me/{BOT_USERNAME}"
                ),
                reply_markup=INLINE_MESSAGE_MARKUP,
            )

        except Exception as e:
            logger.error(
                f"Xato xabarini yozishda muammo: {e}"
            )

        _log_inline(user, f"kurs ishi: {topic} ({pages}+ bet)", "error", "AI xizmatlari javob bermadi (generatsiya muvaffaqiyatsiz)")
        return

    # --------------------------------------------------------
    # TAYYOR PDF
    # --------------------------------------------------------

    sections, pdf_buf, actual_pages = result

    pdf_buf.seek(0)

    try:

        await context.bot.edit_message_media(
            inline_message_id=inline_message_id,
            media=InputMediaDocument(
                media=InputFile(
                    pdf_buf,
                    filename=f"{topic[:40]}.pdf"
                ),
                caption=(
                    f"📄 {topic}\n"
                    f"📎 {actual_pages} bet "
                    f"(so'ralgan: {pages}+)\n"
                    f"✅ Titul, mundarija, kirish, "
                    f"3 bob, xulosa va adabiyotlar "
                    f"ro'yxati bilan.\n\n"
                    f"🤖 Talaba AI — @{BOT_USERNAME}"
                ),
            ),
            reply_markup=INLINE_MESSAGE_MARKUP,
        )
        _log_inline(user, f"kurs ishi: {topic} ({pages}+ bet)", "ok")

    except Exception as e:

        logger.error(
            f"Tayyor PDF'ni inline xabarga joylashda xato "
            f"('{topic}'): {e}",
            exc_info=True
        )

        try:
            await context.bot.edit_message_caption(
                inline_message_id=inline_message_id,
                caption=(
                    f"✅ \"{topic}\" kurs ishi tayyor bo'ldi, "
                    f"lekin uni shu yerga joylashda xatolik "
                    f"yuz berdi. Botning shaxsiy chatida "
                    f"qayta urinib ko'ring: "
                    f"https://t.me/{BOT_USERNAME}"
                ),
                reply_markup=INLINE_MESSAGE_MARKUP,
            )

        except Exception:
            pass

        _log_inline(user, f"kurs ishi: {topic} ({pages}+ bet)", "error", f"PDF tayyor bo'ldi, lekin joylashda xatolik: {type(e).__name__}: {e}")


# ============================================================
# 🎬 OG'IR OQIM: /vid
# ============================================================

async def _fail_inline_media(context: ContextTypes.DEFAULT_TYPE, inline_message_id: str, error_text: str) -> None:
    """Inline xatoni placeholder media upload qilmasdan matn sifatida ko'rsatadi."""
    try:
        await context.bot.edit_message_text(
            inline_message_id=inline_message_id,
            text=error_text[:4096],
            reply_markup=INLINE_MESSAGE_MARKUP,
        )
        logger.info("🔍 Inline error message ko'rsatildi: inline_message_id=%s", inline_message_id)
    except BadRequest as e:
        logger.error("🔴 Inline error message tahrirlashda Telegram BadRequest: %s: %s", type(e).__name__, e, exc_info=True)
    except Exception as e:
        logger.error("🔴 Inline error message tahrirlashda kutilmagan xato: %s: %s", type(e).__name__, e, exc_info=True)


async def _handle_vid(
    context: ContextTypes.DEFAULT_TYPE,
    inline_message_id: str,
    url: str,
    user=None,
):
    dest_dir = tempfile.mkdtemp(prefix="inline_vid_")
    started = time.monotonic()
    try:
        logger.info("🎬 INLINE /vid START: user_id=%s url=%s inline_message_id=%s", getattr(user, "id", "?"), url, inline_message_id)
        filepath = await asyncio.to_thread(
            video_tools.download_video, url, dest_dir, config.VID_MAX_MB, config.VID_DOWNLOAD_TIMEOUT_SEC,
        )
        logger.info("🎬 INLINE /vid DOWNLOAD OK: filepath=%s size=%d bytes elapsed=%.2fs", filepath, __import__("os").path.getsize(filepath), time.monotonic() - started)
        media_url = inline_media.publish(filepath, "video")
        logger.info("🎬 INLINE /vid EDIT: Telegramga ommaviy URL beriladi: %s", inline_media.safe_url(media_url))
        await context.bot.edit_message_media(
            inline_message_id=inline_message_id,
            media=InputMediaVideo(
                media=media_url,
                caption=f"✅ Video tayyor.\n\n🤖 Talaba AI — @{BOT_USERNAME}",
            ),
            reply_markup=INLINE_MESSAGE_MARKUP,
        )
        logger.info("✅ INLINE /vid SUCCESS: user_id=%s url=%s total=%.2fs", getattr(user, "id", "?"), url, time.monotonic() - started)
        _log_inline(user, f"/vid {url}", "ok", f"media_url={inline_media.safe_url(media_url)}; total={time.monotonic()-started:.2f}s")
    except video_tools.DownloadError as e:
        logger.error("🔴 INLINE /vid DOWNLOAD ERROR: user_id=%s url=%s reason=%s", getattr(user, "id", "?"), url, e, exc_info=True)
        await _fail_inline_media(context, inline_message_id, str(e))
        _log_inline(user, f"/vid {url}", "error", str(e))
    except BadRequest as e:
        # Telegram ommaviy URL'dan videoni ololmadi (masalan "Failed to get http url content").
        logger.error(
            "🔴 INLINE /vid TELEGRAM BadRequest: user_id=%s detail=%s | Telegram olishi kerak bo'lgan URL=%s "
            "(host manbasi: %s). Servis manzili/ochiqligi va fayl hajmini tekshiring.",
            getattr(user, "id", "?"), e, inline_media.safe_url(locals().get("media_url", "")),
            getattr(config, "PUBLIC_BASE_URL_SOURCE", "") or "?", exc_info=True,
        )
        await _fail_inline_media(context, inline_message_id, "❌ Telegram videoni yuklab ololmadi. Birozdan keyin qayta urinib ko'ring.")
        _log_inline(user, f"/vid {url}", "error", f"Telegram BadRequest: {e}")
    except Exception as e:
        logger.error("🔴 INLINE /vid ERROR: user_id=%s url=%s type=%s detail=%s", getattr(user, "id", "?"), url, type(e).__name__, e, exc_info=True)
        await _fail_inline_media(context, inline_message_id, "❌ Video yuborishda kutilmagan xatolik yuz berdi.")
        _log_inline(user, f"/vid {url}", "error", f"{type(e).__name__}: {e}")
    finally:
        shutil.rmtree(dest_dir, ignore_errors=True)


# ============================================================
# 🎵 OG'IR OQIM: /qo'shiq
# ============================================================

async def _handle_qoshiq(
    context: ContextTypes.DEFAULT_TYPE,
    inline_message_id: str,
    track: dict,
    user=None,
):
    dest_dir = tempfile.mkdtemp(prefix="inline_qoshiq_")
    title = (track.get("title") or "Noma'lum").strip()
    started = time.monotonic()
    try:
        logger.info(
            "🎵 INLINE /qo'shiq START: user_id=%s source=%s title=%r url=%s inline_message_id=%s",
            getattr(user, "id", "?"), track.get("source_id"), title, track.get("webpage_url"), inline_message_id,
        )
        if not track.get("webpage_url"):
            raise video_tools.DownloadError("❌ Qo'shiq natijasida yuklash havolasi topilmadi.")
        if track.get("source_id") == "telegram":
            filepath = await asyncio.to_thread(
                video_tools.download_telegram_audio, track, dest_dir, config.QOSHIQ_MAX_MB,
            )
        else:
            filepath = await asyncio.to_thread(
                video_tools.download_audio, track["webpage_url"], dest_dir, config.QOSHIQ_MAX_MB, config.QOSHIQ_DOWNLOAD_TIMEOUT_SEC,
            )
        logger.info("🎵 INLINE /qo'shiq DOWNLOAD OK: filepath=%s size=%d bytes elapsed=%.2fs", filepath, __import__("os").path.getsize(filepath), time.monotonic() - started)
        media_url = inline_media.publish(filepath, "audio")
        logger.info("🎵 INLINE /qo'shiq EDIT: Telegramga ommaviy URL beriladi: %s", inline_media.safe_url(media_url))
        await context.bot.edit_message_media(
            inline_message_id=inline_message_id,
            media=InputMediaAudio(
                media=media_url,
                title=title[:64],
                performer=(track.get("uploader") or None),
                caption=f"✅ Tayyor.\n\n🤖 Talaba AI — @{BOT_USERNAME}",
            ),
            reply_markup=INLINE_MESSAGE_MARKUP,
        )
        logger.info("✅ INLINE /qo'shiq SUCCESS: user_id=%s title=%r source=%s total=%.2fs", getattr(user, "id", "?"), title, track.get("source_id"), time.monotonic() - started)
        _log_inline(user, f"/qo'shiq {title}", "ok", f"source={track.get('source_id')}; media_url={inline_media.safe_url(media_url)}; total={time.monotonic()-started:.2f}s")
    except video_tools.DownloadError as e:
        logger.error("🔴 INLINE /qo'shiq DOWNLOAD ERROR: user_id=%s source=%s title=%r reason=%s", getattr(user, "id", "?"), track.get("source_id"), title, e, exc_info=True)
        await _fail_inline_media(context, inline_message_id, str(e))
        _log_inline(user, f"/qo'shiq {title}", "error", str(e))
    except Exception as e:
        logger.error("🔴 INLINE /qo'shiq ERROR: user_id=%s source=%s title=%r type=%s detail=%s", getattr(user, "id", "?"), track.get("source_id"), title, type(e).__name__, e, exc_info=True)
        await _fail_inline_media(context, inline_message_id, "❌ Qo'shiqni yuborishda kutilmagan xatolik yuz berdi.")
        _log_inline(user, f"/qo'shiq {title}", "error", f"{type(e).__name__}: {e}")
    finally:
        shutil.rmtree(dest_dir, ignore_errors=True)


# ============================================================
# 🎵 INLINE /qo'shiq FALLBACK CALLBACK
# ============================================================

async def inline_qoshiq_download_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """ChosenInlineResult inline_message_id bermagan holat uchun zaxira.

    Natijaga qo'shilgan ``⬇️ Yuklab olish`` tugmasi callback_query sifatida
    keladi va odatda shu inline xabarning ``inline_message_id`` sini beradi.
    Shunday qilib /setinlinefeedback/Telegram clientdagi vaqtinchalik
    metadata muammosi qo'shiq oqimini to'liq to'xtatmaydi.
    """
    callback = update.callback_query
    if callback is None:
        return
    result_id = (callback.data or "")[3:]
    if not result_id:
        await callback.answer("Natija identifikatori topilmadi.", show_alert=True)
        return

    cache = context.bot_data.get("inline_queries", {})
    entry = cache.pop(result_id, None)
    if not entry or entry.get("type") != "qoshiq":
        await callback.answer("Bu natijaning muddati o'tgan. Qidiruvni qaytadan boshlang.", show_alert=True)
        logger.warning("🎵 Inline /qo'shiq fallback: result_id topilmadi: %s", result_id)
        return

    inline_message_id = callback.inline_message_id
    if not inline_message_id:
        # Noodatiy holatda callback ham inline_message_id bermasa, natijani
        # o'chirib yubormaymiz — foydalanuvchi boshqa qurilmadan/tugmadan
        # qayta urinishi mumkin.
        cache[result_id] = entry
        await callback.answer(
            "Inline xabar identifikatori topilmadi. Iltimos, natijani qaytadan tanlang.",
            show_alert=True,
        )
        logger.warning(
            "🎵 Inline /qo'shiq fallback: callback'da inline_message_id ham yo'q, result_id=%s",
            result_id,
        )
        return

    await callback.answer("⬇️ Qo'shiq yuklanmoqda...")
    await _handle_qoshiq(context, inline_message_id, entry.get("track") or {}, callback.from_user)


# ============================================================
# 🎁 OG'IR OQIM: /tabrik (matn animatsiyasi) — GURUH bilan BIR XIL
# tartibda: on_inline_query FAQAT tugmani ko'rsatadi (yuqoriga qarang),
# animatsiya FAQAT quyidagi `inline_tabrik_claim_callback` orqali,
# "🎁 Tabriknomani qabul qilish" bosilganda boshlanadi.
# ============================================================

# NOTE: TABRIK_COUNTDOWN_DELAY / TABRIK_FRAME_DELAY / PRO_SLIDESHOW_DELAY /
# _ACTIVE_INLINE_TABRIK / _INLINE_TABRIK_REVERT_TASKS / _ACTIVE_INLINE_PRO /
# _INLINE_PRO_REVERT_TASKS konstantalari endi bu yerda YO'Q — ular faqat
# eski (countdown+aylanuvchi-naqsh / rasm-slайд-shou + 120s revert) inline
# /tabrik va /pro animatsiyalari uchun kerak edi. /tabrik allaqachon
# tabrik_business.py'ga, /pro esa endi pro_tabrik_business.py'ga
# topshirildi (grep bilan tekshirilgan: boshqa hech kim ishlatmaydi).


async def inline_tabrik_claim_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """"🎁 Tabriknomani qabul qilish" tugmasi INLINE xabarda bosilganda
    (do'st bilan chatda) chaqiriladi.

    ESKI (countdown/aylanuvchi-naqsh, `edit_message_text` bilan emoji
    almashtirish) mexanizm BU YERDA ENDI ISHLATILMAYDI — u faqat
    `handlers/tabrik.py` (guruh/oddiy chat) va `/pro` oqimlarida, ular
    o'zlarining bevosita `Message` obyektiga ega bo'lgani va Business API
    kerak bo'lmagani uchun qoladi. Inline (do'stlar orasidagi private chat)
    oqimi endi to'liq `tabrik_business.handle_claim`ga topshiriladi — u
    Telegram Business API orqali AYNAN o'sha private chatga audio + 5
    emoji (message_effect_id bilan, ketma-ket o'chiriladigan) + yakuniy
    matn yuboradi (batafsili: tabrik_business.py docstring'i).
    """
    await tabrik_business.handle_claim(update, context)

# ============================================================
# 💎 OG'IR OQIM: /pro (inline) — endi to'liq `pro_tabrik_business.py`ga
# topshirilgan: HAR bosish FAQAT BITTA bosqichni bajaradi (audio + 6
# bosqichli emoji/final-matn ketma-ketligi, Business API orqali, ASL
# tabrik_business.py naqshiga o'xshab — batafsili: pro_tabrik_business.py
# docstring'i). ESKI (countdown + aylanuvchi-naqsh + rasm slайд-shou +
# 120s avtomatik revert) mexanizm BU YERDA ENDI ISHLATILMAYDI (21-band:
# eski bosqichlar yangi state machine bilan almashtirildi) — lekin
# handlers/pro_tabrik.py'dagi ODDIY (Business bo'lmagan, guruh/shaxsiy
# chat) `/pro <matn>` buyrug'i BUTUNLAY DAXLSIZ qoladi (u hali ham
# rasm-slайд-shouli eski oqimni ishlatadi, chunki Business API'ga
# umuman muhtoj emas).
# ============================================================


async def inline_pro_claim_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await pro_tabrik_business.handle_stage_click(update, context)


async def puzzle_image_pick_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """"surat N" previewidagi o'lcham tugmasi: xona ochib, boshlash havolasini chiqaradi."""
    query = update.callback_query
    match = re.fullmatch(r"puzzlepick:(\d+):(\d+):(6|8)", query.data or "")
    if not match:
        await query.answer("Tugma ma'lumoti noto‘g‘ri.", show_alert=True)
        return
    owner_id, number, cols = map(int, match.groups())
    if query.from_user.id != owner_id:
        await query.answer("O‘lchamni faqat surat egasi tanlaydi.", show_alert=True)
        return

    import puzzle_master
    await query.answer("⏳ Puzzle tayyorlanmoqda...")
    photo_url, _, _ = await asyncio.to_thread(puzzle_master.choose_numbered_image, owner_id, number)
    if not photo_url:
        await query.edit_message_caption(caption="❌ Surat topilmadi. Qaytadan urinib ko‘ring.")
        return
    rid = await asyncio.to_thread(puzzle_master.create_room, owner_id, cols, photo_url)
    rows = 4 if cols == 6 else 6
    url = puzzle_master.room_url(rid, getattr(context.bot, "username", None))
    await query.edit_message_caption(
        caption=f"🧩 <b>Puzzle Master</b>\n\n{cols}×{rows} — {cols * rows} bo‘lak.\n"
                "🏆 Kim tezroq yig‘sa, o‘sha 1-o‘rin!",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🧩 O‘yinni boshlash", url=url)]]),
    )
