"""
Sozlamalar: har bir funksiya uchun alohida AI provider/model/key, PLYUS har
bir provider (gemini, groq) uchun bir nechta API kalitdan iborat "kalitlar
to'plami" (KEY_POOLS) — biri kunlik/oylik limitga urilganda ai_clients.py
avtomatik ravishda navbatdagi kalitga o'tadi.

Ishga tushganda .env fayldan (yoki Render Environment Variables'dan) o'qiladi,
so'ng runtime_ai_config.json (agar mavjud bo'lsa) ustidan qo'yiladi — bu fayl
Telegram botidagi /developer buyrug'i orqali AI sozlamalari o'zgartirilganda
avtomatik yaratiladi/yangilanadi, shunda o'zgarishlar bot qayta ishga tushganda
ham saqlanib qoladi. Ya'ni AI kalit/model/provider'larni ENDI to'g'ridan-to'g'ri
.env faylni tahrirlamasdan, botdagi /developer menyusi orqali boshqarish mumkin.
"""

import json
import logging
import os
import base64
import re
import threading
import atexit
import time
import uuid
from contextlib import contextmanager
import httpx
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")

# ============================================================
# ☁️ RENDER API — /developer > RENDER
# ============================================================
# Render API key Account Settings > API Keys'dan olinadi. Hech qachon
# kodga hardcode qilinmaydi yoki GitHub'ga commit qilinmaydi.
#
# Bir nechta Render hisobini ulash uchun .env (yoki Render Environment
# Variables) ichida ketma-ket raqamlangan kalitlarni qo'ying:
#   RENDER_API_KEY=...      (1-hisob, raqamsiz — orqaga moslik uchun)
#   RENDER_API_KEY2=...     (2-hisob)
#   RENDER_API_KEY3=...     (3-hisob)
#   ...                     (xohlagancha davom ettirish mumkin)
# Har bir kalitga mos ixtiyoriy sozlamalar ham xuddi shu tartibda raqamlanadi:
#   RENDER_OWNER_ID / RENDER_OWNER_ID2 / RENDER_OWNER_ID3 ...
#   RENDER_SERVICE_ID / RENDER_SERVICE_ID2 / RENDER_SERVICE_ID3 ...
#   RENDER_ACCOUNT_NAME / RENDER_ACCOUNT_NAME2 / ... (panelda ko'rinadigan nom)
RENDER_API_KEY = os.getenv("RENDER_API_KEY", "").strip()
# Ixtiyoriy: tea-... workspace ID. Bo'sh bo'lsa /developer > RENDER
# API orqali ko'rinadigan servislarning ownerId qiymatidan avtomatik aniqlaydi.
RENDER_OWNER_ID = os.getenv("RENDER_OWNER_ID", "").strip()
# Ixtiyoriy: standart servisni oldindan tanlash uchun.
RENDER_SERVICE_ID = os.getenv("RENDER_SERVICE_ID", "").strip()
# PDF uchun qancha vaqt ichidagi Render loglari olinadi. Render log retention
# workspace rejasiga bog'liq; API mavjud bo'lgan davr ichidan shu oynani oladi.
RENDER_LOG_PDF_HOURS = max(1, int(os.getenv("RENDER_LOG_PDF_HOURS", "168")))


def _load_render_accounts() -> list[dict[str, str]]:
    """RENDER_API_KEY, RENDER_API_KEY2, RENDER_API_KEY3, ... dan bir nechta
    Render hisobini o'qiydi va har biri uchun mustaqil sozlamalar to'plamini
    qaytaradi. Kalitlar tugagunga qadar (bo'sh qiymat topilguncha) davom
    ettiriladi, shuning uchun xohlagancha hisob qo'shish mumkin.
    """
    accounts: list[dict[str, str]] = []

    if RENDER_API_KEY:
        accounts.append({
            "id": "1",
            "label": os.getenv("RENDER_ACCOUNT_NAME", "").strip() or "Render #1",
            "key": RENDER_API_KEY,
            "owner_id": RENDER_OWNER_ID,
            "service_id": RENDER_SERVICE_ID,
        })

    n = 2
    while True:
        key = os.getenv(f"RENDER_API_KEY{n}", "").strip()
        if not key:
            break
        accounts.append({
            "id": str(n),
            "label": os.getenv(f"RENDER_ACCOUNT_NAME{n}", "").strip() or f"Render #{n}",
            "key": key,
            "owner_id": os.getenv(f"RENDER_OWNER_ID{n}", "").strip(),
            "service_id": os.getenv(f"RENDER_SERVICE_ID{n}", "").strip(),
        })
        n += 1

    return accounts


# Ulangan barcha Render hisoblari ro'yxati (har biri {id, label, key, owner_id,
# service_id}). Bo'sh bo'lishi ham mumkin — /developer > RENDER shuni tekshiradi.
RENDER_ACCOUNTS: list[dict[str, str]] = _load_render_accounts()


def get_render_account(account_id: str) -> dict[str, str] | None:
    """Berilgan id ('1', '2', ...) bo'yicha Render hisobini qaytaradi."""
    account_id = str(account_id)
    for account in RENDER_ACCOUNTS:
        if account["id"] == account_id:
            return account
    return None


# /developer buyrug'iga faqat shu Telegram user_id'larga ruxsat beriladi.
# .env da: ADMIN_IDS=123456789,987654321 (vergul bilan, bo'sh joysiz ham bo'ladi)
ADMIN_IDS = {
    int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.strip()
}

# Standart (umumiy) bepul kalitlar — funksiyaga alohida kalit berilmasa shular ishlatiladi
DEFAULT_GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
DEFAULT_GROQ_KEY = os.getenv("GROQ_API_KEY", "")
# Groq modellari tez-tez eskirib(deprecated) qolishi mumkin (masalan
# llama-3.3-70b-versatile 2026-yil iyunida o'chirildi) — shuning uchun
# zaxira model .env orqali sozlanadi, kodni o'zgartirish shart emas.
GROQ_FALLBACK_MODEL = os.getenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-120b")

# Botning ochiq (https://...) manzili — Render'da "Settings" sahifasida
# ko'rsatilgan URL (masalan https://talaba-ai.onrender.com, OXIRIDA "/" YO'Q).
# Bu FAQAT inline rejimda "og'ir" vazifalar (kurs ishi/PDF) uchun kerak —
# Telegram vaqtinchalik PDF faylni shu manzildan yuklab oladi. Agar bo'sh
# qoldirilsa, inline orqali PDF generatsiyasi ishlamaydi (foydalanuvchi
# botning shaxsiy chatiga yo'naltiriladi), lekin qolgan hamma narsa
# (oddiy savol-javob) baribir ishlayveradi.
#
# Tanlash tartibi (qo'lda o'zgartirish SHART EMAS):
#   1) RENDER_EXTERNAL_URL — Render har deployda o'zi beradi (servis manzili
#      o'zgarsa ham avtomatik yangilanadi);
#   2) PUBLIC_BASE_URL — Render bo'lmagan hostinglar uchun zaxira;
#   3) ikkalasi ham yo'q/noto'g'ri bo'lsa — bo'sh qator (inline media
#      yuborilganda aniq xato xabari chiqadi).
_LOCAL_HOSTS_FOR_BASE_URL = {"localhost", "127.0.0.1", "::1"}


def _normalize_base_url(raw: str, name: str = "") -> str:
    """Bazaviy URL'ni tekshiradi va normallashtiradi; yaroqsiz bo'lsa '' qaytaradi.

    - bo'shliqlar va oxiridagi "/" olib tashlanadi;
    - sxema yo'q bo'lsa https:// qo'shiladi;
    - faqat http(s), hostname majburiy, login/parol, query va fragment taqiqlangan;
    - ochiq hostlar uchun faqat https (http faqat localhost uchun).
    """
    from urllib.parse import urlparse

    raw = (raw or "").strip()
    if not raw:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        raw = "https://" + raw
    try:
        parsed = urlparse(raw)
        hostname = parsed.hostname
    except ValueError:
        hostname = None
        parsed = None
    if (
        parsed is None
        or parsed.scheme not in ("http", "https")
        or not hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        logger.warning("⚠️ %s noto'g'ri formatda — e'tiborga olinmadi", name or "Base URL")
        return ""
    if parsed.scheme == "http" and hostname not in _LOCAL_HOSTS_FOR_BASE_URL:
        logger.warning("⚠️ %s: ochiq manzil uchun https talab qilinadi — e'tiborga olinmadi", name or "Base URL")
        return ""
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"


def resolve_public_base_url(environ=None) -> tuple[str, str]:
    """(url, manba) qaytaradi. manba: 'RENDER_EXTERNAL_URL' | 'PUBLIC_BASE_URL' | ''."""
    env = os.environ if environ is None else environ
    for name in ("RENDER_EXTERNAL_URL", "PUBLIC_BASE_URL"):
        url = _normalize_base_url(env.get(name, ""), name)
        if url:
            return url, name
    return "", ""


PUBLIC_BASE_URL, PUBLIC_BASE_URL_SOURCE = resolve_public_base_url()

# ============================================================
# 🎬 /kino — kino katalogi + Mini App
# ============================================================
# Kino fayli uchun alohida upload-limit yo'q: media Telegram source message sifatida qoladi.
# Xona FAOL BO'LMAY qolgach (hech kim so'rov yubormasa) shuncha soniyadan keyin o'chadi.
# Film davomida mijozlar har soniya so'rov yuborgani uchun xona faol hisoblanadi.
KINO_ROOM_TTL_SEC = int(os.getenv("KINO_ROOM_TTL_SEC", str(6 * 60 * 60)))
# Faol xona ham shu umrdan oshib ketmasin (xotira oqib ketmasligi uchun).
KINO_ROOM_MAX_AGE_SEC = max(KINO_ROOM_TTL_SEC, int(os.getenv("KINO_ROOM_MAX_AGE_SEC", str(24 * 60 * 60))))
# Mini App initData'si kino sessiyasi davomida shuncha vaqt yaroqli hisoblanadi.
# Telegram initData'ni Mini App ochiq turganda yangilamaydi, shuning uchun 1 soatlik
# umumiy limit uzun filmlarni (2-3 soat) o'rtasida uzib qo'yardi.
KINO_INIT_DATA_MAX_AGE_SEC = max(3600, int(os.getenv("KINO_INIT_DATA_MAX_AGE_SEC", str(24 * 60 * 60))))
# Stream tokenining umri. Haqiqiy himoya xona + ishtirokchi tekshiruvi; token faqat
# qo'shimcha imzo. Eng uzun film + zaxira bo'lishi uchun xona TTL'idan kam bo'lmasin.
KINO_STREAM_TOKEN_TTL_SEC = max(3600, int(os.getenv("KINO_STREAM_TOKEN_TTL_SEC", str(12 * 60 * 60))))
# Ixtiyoriy: BotFather > Mini App uchun short name. Bo'sh bo'lsa Main Mini App ishlatiladi.
KINO_APP_SHORT_NAME = os.getenv("KINO_APP_SHORT_NAME", "").strip()
# Ixtiyoriy WebRTC TURN. STUN ko‘p tarmoqlarda yetarli, lekin mobil/operator NAT
# holatlarida TURN relay kerak bo‘lishi mumkin.
KINO_TURN_URL = os.getenv("KINO_TURN_URL", "").strip()
# Bir nechta TURN URL ni vergul yoki yangi qatorda berish mumkin.
# Masalan Metered bergan UDP/TCP/TLS URL'larini shu yerga qo'shish mumkin.
KINO_TURN_URLS = tuple(dict.fromkeys(
    x.strip() for x in re.split(r"[,\n]+", os.getenv("KINO_TURN_URLS", KINO_TURN_URL)) if x.strip()
))
KINO_TURN_USERNAME = os.getenv("KINO_TURN_USERNAME", "").strip()
KINO_TURN_CREDENTIAL = os.getenv("KINO_TURN_CREDENTIAL", "").strip()

GAME_TURN_URL = os.getenv("GAME_TURN_URL", "").strip()
GAME_TURN_USERNAME = os.getenv("GAME_TURN_USERNAME", "").strip()
GAME_TURN_CREDENTIAL = os.getenv("GAME_TURN_CREDENTIAL", "").strip()


# ============================================================
# 🤖 Bot mention orqali kelgan buyruqlarni aniqlash uchun username.
# ============================================================
# Ishga tushganda bot.py (_post_init) `application.bot.get_me()` orqali
# HAQIQIY (Telegram'dan tasdiqlangan) usernameni oladi va
# handlers/mention_dispatch.py ichiga yozadi — bu yerdagi qiymat FAQAT
# o'sha so'rov biror sababga ko'ra muvaffaqiyatsiz bo'lsa ishlatiladigan
# zaxira (fallback) qiymat.
BOT_USERNAME_FALLBACK = os.getenv("BOT_USERNAME", "Student_ai_uz_bot").lstrip("@")
DRAWING_APP_SHORT_NAME = os.getenv("DRAWING_APP_SHORT_NAME", "rasim").strip().strip("/")
# 1v1 rasm uchun avval Main Mini App deep-linkidan foydalanamiz. Bu alohida
# BotFather Direct Mini App short_name sozlanmagan holatda ham ishlaydi.
# Agar alohida /rasim Direct Mini App (`short_name=rasim`) sozlangan bo'lsa,
# `DRAWING_USE_DIRECT_APP_LINK=1` qilib yoqish mumkin.
DRAWING_USE_DIRECT_APP_LINK = os.getenv("DRAWING_USE_DIRECT_APP_LINK", "0").strip().lower() in (
    "1", "true", "yes", "on"
)

# ============================================================
# 🎬 /vid — video yuklab olish (yt-dlp)
# ============================================================
# Telegram Bot API oddiy (local bot API server'siz) botlar uchun ~50MB
# fayl yuklash chegarasini qo'yadi — shuning uchun undan xavfsiz pastroq
# chegara bilan cheklaymiz, aks holda yuklab olingandan keyin yuborishda
# xato chiqadi (vaqt va trafik behuda ketadi).
VID_MAX_MB = int(os.getenv("VID_MAX_MB", "45"))
VID_DOWNLOAD_TIMEOUT_SEC = int(os.getenv("VID_DOWNLOAD_TIMEOUT_SEC", "180"))

# ============================================================
# 🎵 /qo'shiq — musiqa qidirish va audio yuborish (yt-dlp, ytsearch)
# ============================================================
# MUHIM: bu son FAOL manba TOIFALARI orasida taqsimlanadi (video_tools.py >
# search_tracks), keyin dublikatlar olib tashlanadi va oxirida shu son
# bilan cheklanadi — shuning uchun "kamida 10 ta natija" maqsadiga
# yetish uchun bufer bilan (10 dan sal yuqori) belgilangan: ba'zi
# natijalar dublikat/yaroqsiz (masalan bloklangan SoundCloud treki)
# sifatida chiqarib tashlanishi mumkin.
QOSHIQ_SEARCH_COUNT = int(os.getenv("QOSHIQ_SEARCH_COUNT", "14"))
QOSHIQ_DOWNLOAD_TIMEOUT_SEC = int(os.getenv("QOSHIQ_DOWNLOAD_TIMEOUT_SEC", "120"))
# Inline /qo'shiq qidiruvi Telegram inline query muddati tugashidan oldin
# javob berishi kerak. 8.5 soniya — qidiruvni 7 soniyada bekor qilib yuborishdan
# ko'ra biroz ko'proq imkon beradi, lekin Telegram javob muddati uchun xavfsiz
# zaxira qoldiradi. Render/Telegram tarmog'i sekin bo'lsa ham, qiymatni ENV orqali
# 5-9 soniya oralig'ida sozlash mumkin.
try:
    QOSHIQ_INLINE_SEARCH_TIMEOUT_SEC = min(
        9.0, max(5.0, float(os.getenv("QOSHIQ_INLINE_SEARCH_TIMEOUT_SEC", "8.5")))
    )
except (TypeError, ValueError):
    QOSHIQ_INLINE_SEARCH_TIMEOUT_SEC = 8.5

# Render'da yangi deploy ishga tushayotgan paytda eski instance bir necha soniya
# hali getUpdates qilayotgan bo'lishi mumkin. PTB bootstrapping bosqichida qayta
# urinish shu qisqa overlap sababli keladigan Telegram Conflict'ni yumshatadi.
# Bu duplicate bot instance'ni yashirmaydi: retries tugasa xato yana ko'rinadi.
try:
    POLLING_BOOTSTRAP_RETRIES = max(
        0, int(os.getenv("POLLING_BOOTSTRAP_RETRIES", "10"))
    )
except (TypeError, ValueError):
    POLLING_BOOTSTRAP_RETRIES = 10
# 🐞 MUHIM TUZATISH: bu qiymat avval BU YERDA UMUMAN YO'Q edi, lekin
# handlers/qoshiq.py va handlers/inline_query.py uni `config.QOSHIQ_MAX_MB`
# sifatida ishlatadi — natijada HAR BIR "/qo'shiq" yuklab olish urinishi
# (natija tanlangan zahoti) `AttributeError: module 'config' has no
# attribute 'QOSHIQ_MAX_MB'` bilan yiqilardi (bu argument sifatida
# `asyncio.to_thread(...)`ga uzatilishidan OLDIN, chaqiruv joyida
# baholanadi). Telegram Bot API oddiy bot uchun ~50MB yuborish chegarasi
# qo'yadi (qarang: VID_MAX_MB yuqorida) — audio uchun ham xuddi shu
# xavfsiz chegara qo'llaniladi.
QOSHIQ_MAX_MB = int(os.getenv("QOSHIQ_MAX_MB", "45"))
# Qidiruv natijalari xotirada shuncha soniya saqlanadi (tugmalar shundan
# keyin "muddati o'tgan" bo'lib qoladi) — xotira cheksiz o'sib ketmasligi uchun.
QOSHIQ_SESSION_TTL_SEC = int(os.getenv("QOSHIQ_SESSION_TTL_SEC", "600"))

# ============================================================
# ⏳ "/qoshiq" va "/vid" — ikki bosqichli kiritish
# ============================================================
# "/qoshiq" yoki "/vid" argumentsiz yuborilsa, bot so'rov matnini
# so'raydi va KEYINGI oddiy xabarni shu son soniya davomida kutadi
# (qarang: pending_input.py). Vaqt o'tsa, kutish holati bekor bo'ladi —
# foydalanuvchi qaytadan buyruqni yozishi kerak bo'ladi.
PENDING_INPUT_TTL_SEC = int(os.getenv("PENDING_INPUT_TTL_SEC", "300"))

# ============================================================
# 📡 Telegram public kontentidan qidirish (MTProto, Telethon) — IXTIYORIY
# ============================================================
# Bu FAQAT foydalanuvchi (bot EMAS) hisobi orqali, Telegram tomonidan
# PUBLIC deb belgilangan kanal/guruhlarni qidirish uchun — yopiq/xususiy
# guruhlarga ruxsatsiz kirish YOKI Telegram cheklovlarini chetlab
# o'tish UCHUN EMAS. Quyidagi 4 ta sozlama HAMMASI to'ldirilmaguncha
# (TG_API_ID, TG_API_HASH, TG_SESSION, TG_SEARCH_CHANNELS) bu manba
# butunlay O'CHIRILGAN holda qoladi — "/qo'shiq" avvalgidek faqat
# YouTube + SoundCloud bilan ishlayveradi, hech narsa buzilmaydi.
#
#   TG_API_ID / TG_API_HASH — https://my.telegram.org/apps dan olinadigan,
#       SHAXSIY Telegram user account'ga tegishli MTProto ilova
#       kalitlari (bot tokeni EMAS).
#   TG_SESSION — Telethon StringSession qiymati (oldindan, LOKAL
#       muhitda, bir marta login qilib olinadi — pastdagi eslatmaga
#       qarang). Hech qachon kodga hardcode qilinmaydi, faqat Render
#       Environment Variable / Secret sifatida saqlanadi.
#   TG_SEARCH_CHANNELS — qidiriladigan PUBLIC kanal/guruh username'lari,
#       vergul bilan ajratilgan (masalan: "ozbek_qoshiqlari,musiqa_arxivi").
#       Aniq shu ro'yxatdagilar (yoki foydalanuvchi hisobi allaqachon
#       a'zo bo'lgan public kanallar) qidiriladi — Telegram'da GLOBAL
#       qidiruv MTProto orqali ham imkonsiz, shu sababli ro'yxat SHART.
# Kino MTProto ham shu mavjud Telethon credentiallarini ishlatadi.
# Yangi nomlar TELEGRAM_* ham qabul qilinadi; eski TG_* nomlari
# backward-compatible qoladi.
TG_API_ID = os.getenv("TELEGRAM_API_ID", os.getenv("TG_API_ID", ""))
TG_API_HASH = os.getenv("TELEGRAM_API_HASH", os.getenv("TG_API_HASH", ""))
TG_SESSION = os.getenv("TELEGRAM_SESSION", os.getenv("TG_SESSION", ""))


def _collect_extra_tg_accounts() -> dict:
    """Qo'shimcha Telegram akkauntlar (2, 3, 4, ...): TG_SESSION_2, TG_SESSION_3 ...

    Har bir raqamli akkaunt uchun:
      TG_SESSION_<N>   (yoki TG_SESSION<N>, TELEGRAM_SESSION_<N>) — majburiy
      TG_API_ID_<N>, TG_API_HASH_<N> — ixtiyoriy; berilmasa 1-akkauntnikidan (TG_API_ID/TG_API_HASH)
          foydalaniladi (bitta my.telegram.org ilovasi bilan ko'p akkaunt ulash mumkin).
    Qaytaradi: {N: {"api_id": str, "api_hash": str, "session": str}}
    """
    import re
    pat = re.compile(r"^(?:TG|TELEGRAM)_SESSION_?(\d+)$")
    found = {}
    for key, value in os.environ.items():
        m = pat.match(key)
        if not m or not (value or "").strip():
            continue
        n = int(m.group(1))
        if n >= 2:
            found[n] = value.strip()
    extra = {}
    for n in sorted(found):
        def _env(*names):
            for name in names:
                v = os.getenv(name, "").strip()
                if v:
                    return v
            return ""
        extra[n] = {
            "session": found[n],
            "api_id": _env(f"TG_API_ID_{n}", f"TG_API_ID{n}", f"TELEGRAM_API_ID_{n}", f"TELEGRAM_API_ID{n}"),
            "api_hash": _env(f"TG_API_HASH_{n}", f"TG_API_HASH{n}", f"TELEGRAM_API_HASH_{n}", f"TELEGRAM_API_HASH{n}"),
        }
    return extra


# 2-, 3-, ... akkauntlar (1-akkaunt — yuqoridagi TG_API_ID/TG_API_HASH/TG_SESSION).
TG_EXTRA_ACCOUNTS = _collect_extra_tg_accounts()
TG_SEARCH_CHANNELS = [
    c.strip().lstrip("@") for c in os.getenv("TG_SEARCH_CHANNELS", "").split(",") if c.strip()
]
TG_SEARCH_TIMEOUT_SEC = int(os.getenv("TG_SEARCH_TIMEOUT_SEC", "15"))
# 🎬 Kino saqlash kanali. /kino orqali yuborilgan video avval shu kanalga
# copy qilinadi; katalog va MTProto streaming aynan kanal xabarini manba qiladi.
# Bot API supergroup/channel ID odatda -100 bilan boshlanadi.
KINO_STORAGE_CHANNEL_ID = int(os.getenv("KINO_STORAGE_CHANNEL_ID", "-1003928732681"))
KINO_STORAGE_CHANNEL_USERNAME = os.getenv("KINO_STORAGE_CHANNEL_USERNAME", "Student_ai_uz_kanal").strip().lstrip("@")

KINO_STREAM_TOKEN_SECRET = os.getenv("KINO_STREAM_TOKEN_SECRET", "")
# Kino stream xavfsizligi/performance sozlamalari. Media fayli diskka
# yozilmaydi; bu limitlar faqat bir vaqtdagi RAM/chunk yuklamasini boshqaradi.
KINO_STREAM_CHUNK_SIZE = max(64 * 1024, int(os.getenv("KINO_STREAM_CHUNK_SIZE", str(1024 * 1024))))
KINO_STREAM_MAX_CONCURRENT = max(1, int(os.getenv("KINO_STREAM_MAX_CONCURRENT", "8")))
KINO_STREAM_TIMEOUT_SEC = max(5, int(os.getenv("KINO_STREAM_TIMEOUT_SEC", "35")))
# Oldindan yuklanadigan chunklar soni (har biri KINO_STREAM_CHUNK_SIZE). RAM: prefetch * chunk * oqimlar.
KINO_STREAM_PREFETCH = max(1, min(16, int(os.getenv("KINO_STREAM_PREFETCH", "4"))))
# Bitta Range javobi shuncha baytdan oshmaydi: brauzer qolganini keyingi so'rov bilan oladi.
# Bu bitta ulanish butun filmni ushlab turishini (va umumiy oqim limitini band qilishini) oldini oladi.
KINO_STREAM_MAX_RESPONSE_BYTES = max(256 * 1024, int(os.getenv("KINO_STREAM_MAX_RESPONSE_BYTES", str(32 * 1024 * 1024))))
# Xotiradagi xonalar soni cheklovi va hech kim kirmagan xonalar uchun qisqa umr (inline natijalar uchun).
KINO_MAX_ROOMS = max(10, int(os.getenv("KINO_MAX_ROOMS", "500")))
# Egalik: vaqtinchalik egalik muddati, so'rov kutish muddati, onlayn deb hisoblash oynasi (soniya).
KINO_TEMP_OWNER_SEC = max(10, int(os.getenv("KINO_TEMP_OWNER_SEC", "60")))
KINO_OWNER_REQUEST_TTL_SEC = max(10, int(os.getenv("KINO_OWNER_REQUEST_TTL_SEC", "45")))
KINO_PRESENCE_SEC = max(8, int(os.getenv("KINO_PRESENCE_SEC", "25")))
KINO_UNUSED_ROOM_TTL_SEC = max(60, int(os.getenv("KINO_UNUSED_ROOM_TTL_SEC", str(30 * 60))))

TG_SEARCH_ENABLED = bool(TG_API_ID and TG_API_HASH and TG_SESSION and TG_SEARCH_CHANNELS)

# ============================================================
# 🎵 /qo'shiq — qidiruv manbalarini alohida YOQISH/O'CHIRISH
# (/developer > 🎵 Qo'shiq qidirish)
# ============================================================
# Admin har bir manbani (YouTube, Web — hozircha SoundCloud, Telegram)
# mustaqil yoqib/o'chira oladi. Bu FAQAT ko'rinish emas — video_tools.py
# ichidagi search_tracks() OFF qilingan manbaga UMUMAN so'rov yubormaydi
# (qarang: video_tools.py > SEARCH_SOURCES va search_tracks()).
#
# MUHIM: Telegram manbasi bu yerda ON bo'lsa ham, u baribir
# TG_SEARCH_ENABLED (yuqoridagi 4 ta ENV to'liq sozlanganmi) bilan BIRGA
# ishlaydi — ikkalasi ham True bo'lgandagina haqiqatan qidiriladi.
#
# Qiymatlar boshqa runtime AI sozlamalari bilan bir xil mexanizm orqali
# (_load_runtime_overrides/_save_runtime_overrides, pastga qarang) doimiy
# saqlanadi — bot restart/redeploy qilinganda yo'qolmaydi (agar Upstash/
# Neon/GitHub sozlangan bo'lsa).
MUSIC_SEARCH_SOURCE_IDS = ("youtube", "web", "telegram")
MUSIC_SEARCH_SOURCE_LABELS = {
    "youtube": "🎬 YouTube",
    "web": "🌐 Web",
    "telegram": "📱 Telegram",
}
# Default holat — hammasi YOQILGAN.
MUSIC_SEARCH_SOURCES: dict[str, bool] = {sid: True for sid in MUSIC_SEARCH_SOURCE_IDS}

# ============================================================
# 🎁 /tabrik + /pro — umumiy admin sozlamalari
# ============================================================
# Bu sozlamalar /developer > 💎 Pro/Tabrik orqali boshqariladi va
# runtime_ai_config.json/Upstash/Neon/GitHub orqali doimiy saqlanadi.
DEFAULT_TABRIK_EMOJIS = ["😍", "🥳", "🎉", "❤️", "✨"]
TABRIK_EMOJI_DELAY_SEC = int(os.getenv("TABRIK_EMOJI_DELAY_SEC", "2"))
TABRIK_REVERT_MINUTES = int(os.getenv("TABRIK_REVERT_MINUTES", "2"))
TABRIK_AUDIO_FILE_ID = os.getenv("TABRIK_AUDIO_FILE_ID", "")

def get_tabrik_settings() -> dict:
    return {
        "emojis": list(DEFAULT_TABRIK_EMOJIS),
        "emoji_delay": TABRIK_EMOJI_DELAY_SEC,
        "revert_minutes": TABRIK_REVERT_MINUTES,
        "audio_file_id": TABRIK_AUDIO_FILE_ID,
    }

def set_tabrik_setting(key: str, value) -> bool:
    global TABRIK_EMOJI_DELAY_SEC, TABRIK_REVERT_MINUTES, TABRIK_AUDIO_FILE_ID
    if key == "emojis":
        if not isinstance(value, list) or len(value) != 5 or any(not str(x).strip() for x in value):
            return False
        DEFAULT_TABRIK_EMOJIS[:] = [str(x) for x in value]
    elif key == "emoji_delay":
        value = int(value)
        if value not in range(1, 7): return False
        TABRIK_EMOJI_DELAY_SEC = value
    elif key == "revert_minutes":
        value = int(value)
        if value not in range(1, 5): return False
        TABRIK_REVERT_MINUTES = value
    elif key == "audio_file_id":
        TABRIK_AUDIO_FILE_ID = str(value or "")
    else:
        return False
    _save_runtime_overrides()
    logger.info(f"[DEVELOPER] tabrik/pro sozlamasi '{key}' yangilandi.")
    return True


def is_music_source_enabled(source_id: str) -> bool:
    """Noma'lum source_id uchun ham xavfsiz — ON deb hisoblaydi (yangi
    manba qo'shilib, sozlama hali saqlanmagan bo'lsa ham /qo'shiq
    ishlashda davom etishi uchun)."""
    return bool(MUSIC_SEARCH_SOURCES.get(source_id, True))


def set_music_search_source(source_id: str, enabled: bool) -> bool:
    """/developer > 🎵 Qo'shiq qidirish orqali bitta manbani yoqadi/
    o'chiradi va darhol doimiy saqlashga yozadi. Muvaffaqiyatli bo'lsa True."""
    if source_id not in MUSIC_SEARCH_SOURCES:
        return False
    MUSIC_SEARCH_SOURCES[source_id] = bool(enabled)
    _save_runtime_overrides()
    logger.info(f"[DEVELOPER] Qo'shiq qidirish manbasi '{source_id}' -> {'ON' if enabled else 'OFF'}.")
    return True


def _cfg(prefix: str, default_model: str, default_provider: str = "gemini") -> dict:
    """
    <PREFIX>_PROVIDER, <PREFIX>_MODEL, <PREFIX>_API_KEY, <PREFIX>_BASE_URL
    environment o'zgaruvchilaridan har bir funksiya uchun sozlama yig'adi.
    Bular FAQAT ishga tushishdagi BOSHLANG'ICH (fallback) qiymatlar —
    keyinchalik /developer orqali o'zgartirilgan bo'lsa, runtime_ai_config.json
    dagi qiymatlar bular ustidan qo'yiladi (pastga, _load_runtime_overrides()
    ga qarang). Bu qiymatlar faqat KEY_POOLS bo'sh bo'lgan providerlar uchun
    ishlatiladi — agar providerga kalitlar to'plami qo'shilgan bo'lsa, ai_clients.py
    o'sha to'plamni ustuvor qiladi (pastga qarang).
    """
    provider = os.getenv(f"{prefix}_PROVIDER", default_provider).lower()

    if provider == "groq":
        default_key = DEFAULT_GROQ_KEY
    else:
        default_key = DEFAULT_GEMINI_KEY

    # Maxsus funksiya kaliti umumiy GEMINI_API_KEY dan ustun turadi.
    # Masalan VISION_API_KEY berilgan bo'lsa, rasm baholash aynan shu
    # kalitdan foydalanadi. Bu Render konfiguratsiyasini aniq va bashoratli
    # qiladi.
    function_key = os.getenv(f"{prefix}_API_KEY", "").strip()
    if not function_key and prefix == "VISION":
        function_key = os.getenv("VISION_API_KEY", "").strip()
    return {
        "provider": provider,
        "api_key": function_key or default_key,
        "model": os.getenv(f"{prefix}_MODEL", default_model),
        "base_url": os.getenv(f"{prefix}_BASE_URL", ""),
    }


# Har bir funksiya uchun mustaqil AI sozlamasi (dict OBYEKTLARI — boshqa
# modullar shu OBYEKTNI import qiladi, shuning uchun keyinchalik dict ICHIDAGI
# qiymatlarni o'zgartirish [cfg["model"] = ...] barcha joyda avtomatik ko'rinadi,
# lekin dict'ni BUTUNLAY qayta yaratib almashtirish (config.X_AI = {...}) BOSHQA
# modullardagi eski referensga ta'sir qilmaydi — shu sabab update_ai_field()
# har doim MAVJUD dict'ni .update() bilan o'zgartiradi, hech qachon qayta
# yaratmaydi.)
UNIVERSAL_CHAT_AI = _cfg("UNIVERSAL_CHAT", "gemini-3.6-flash")
COURSE_WORK_AI = _cfg("COURSE_WORK", "gemini-3.6-flash")
TRANSLATE_AI = _cfg("TRANSLATE", "gemini-3.6-flash")
EDIT_PDF_AI = _cfg("EDIT_PDF", "gemini-3.6-flash")
GUIDE_AI = _cfg("GUIDE", "gemini-3.6-flash")
VISION_AI = _cfg("VISION", "gemini-3.6-flash")

# ---- Yangi funksiyalar uchun AI sozlamalari ----
# PPTX/QUIZ/ESSAY/SUMMARY/GRAMMAR/CITATION — matn asosida ishlaydi, istalgan
# providerga o'tkazish mumkin (/developer orqali). SOLVE va VOICE — rasm/audio
# qabul qiladi, shuning uchun HAR DOIM Gemini bo'lishi kerak (multimodal —
# boshqa provayderlar bu loyihada rasm/audio qabul qilmaydi), lekin ADMIN
# xohlasa boshqa Gemini kalitiga/modeliga almashtirishi mumkin.
PPTX_AI = _cfg("PPTX", "gemini-3.6-flash")
QUIZ_AI = _cfg("QUIZ", "gemini-3.6-flash")
ESSAY_AI = _cfg("ESSAY", "gemini-3.6-flash")
SUMMARY_AI = _cfg("SUMMARY", "gemini-3.6-flash")
GRAMMAR_AI = _cfg("GRAMMAR", "gemini-3.6-flash")
CITATION_AI = _cfg("CITATION", "gemini-3.6-flash")
SOLVE_AI = _cfg("SOLVE", "gemini-3.6-flash", default_provider="gemini")
VOICE_AI = _cfg("VOICE", "gemini-3.6-flash", default_provider="gemini")

# /developer menyusida ko'rinadigan nom va tartib shu yerdan olinadi.
AI_FUNCTION_LABELS = {
    "UNIVERSAL_CHAT": "💬 Universal chat",
    "COURSE_WORK": "📘 Kurs ishi",
    "TRANSLATE": "🌐 Tarjima",
    "EDIT_PDF": "📝 PDF tahrirlash",
    "GUIDE": "📖 Qo'llanma",
    "VISION": "👁 Rasm tahlili (Vision)",
    "PPTX": "📊 Taqdimot (PPTX)",
    "QUIZ": "📋 Test/Viktorina",
    "ESSAY": "🗒 Referat/Insho",
    "SUMMARY": "📑 Konspekt qisqartirish",
    "GRAMMAR": "✅ Imlo tekshirish",
    "CITATION": "📚 Iqtibos generatori",
    "SOLVE": "🧮 Masala yechish",
    "VOICE": "🎙 Ovozli xabar",
}

# Prefiks -> tegishli cfg dict. /developer shu orqali ishlaydi.
AI_FUNCTIONS = {
    "UNIVERSAL_CHAT": UNIVERSAL_CHAT_AI,
    "COURSE_WORK": COURSE_WORK_AI,
    "TRANSLATE": TRANSLATE_AI,
    "EDIT_PDF": EDIT_PDF_AI,
    "GUIDE": GUIDE_AI,
    "VISION": VISION_AI,
    "PPTX": PPTX_AI,
    "QUIZ": QUIZ_AI,
    "ESSAY": ESSAY_AI,
    "SUMMARY": SUMMARY_AI,
    "GRAMMAR": GRAMMAR_AI,
    "CITATION": CITATION_AI,
    "SOLVE": SOLVE_AI,
    "VOICE": VOICE_AI,
}

# Qo'llab-quvvatlanadigan AI provayderlar. "gemini" — Google SDK orqali
# (google.generativeai). "cloudflare" — maxsus (account_id + api_key
# birgalikda kerak). Qolganlarning BARCHASI OpenAI-mos (compatible)
# /chat/completions API'ga ega — bittа umumiy funksiya orqali ishlaydi
# (ai_clients._call_openai_compatible), faqat BASE_URL farq qiladi.
SUPPORTED_PROVIDERS = [
    "gemini", "groq", "mistral", "openrouter", "cerebras",
    "cloudflare", "sambanova", "cohere", "huggingface", "nvidia", "vercel",
]

# 🎨 RASM yaratish provayderlari (matn AI emas!). Ular /chat/completions API'ga
# ega EMAS, shuning uchun SUPPORTED_PROVIDERS (matn AI zaxira zanjiri) ichiga
# QO'SHILMAGAN — aks holda ai_clients.ask_ai() ularga matn so'rovi yuborishga
# urinardi. Kalit boshqaruvi (/developer, /my) esa ALL_KEY_PROVIDERS bo'yicha
# ishlaydi: ya'ni kalit qo'shish/almashtirish/o'chirish/tekshirish BIR XIL
# menyuda, KEY_POOLS va user_ai_keys saqlash mexanizmi orqali.
IMAGE_PROVIDERS = ["bfl", "stability"]
ALL_KEY_PROVIDERS = SUPPORTED_PROVIDERS + IMAGE_PROVIDERS

# /developer menyusida tugma va matnlarda ko'rsatiladigan to'liq nom
# (berilmagan provider uchun oddiy .capitalize() ishlatiladi).
PROVIDER_LABELS = {
    "gemini": "Gemini",
    "groq": "Groq",
    "mistral": "Mistral",
    "openrouter": "OpenRouter",
    "cerebras": "Cerebras",
    "cloudflare": "Cloudflare",
    "sambanova": "SambaNova",
    "cohere": "Cohere",
    "huggingface": "Hugging Face",
    "nvidia": "NVIDIA NIM",
    "vercel": "Vercel AI Gateway",
    "bfl": "Black Forest Labs",
    "stability": "Stability AI",
}

# Har bir provider uchun BEPUL API kalit olinadigan rasmiy sahifa —
# /developer dagi "Yangi kalit qo'shish" ekranida ko'rsatiladi.
PROVIDER_KEY_LINKS = {
    "gemini": "https://aistudio.google.com/apikey",
    "groq": "https://console.groq.com/keys",
    "mistral": "https://console.mistral.ai/api-keys",
    "openrouter": "https://openrouter.ai/keys",
    "cerebras": "https://cloud.cerebras.ai",
    "cloudflare": "https://dash.cloudflare.com (Account ID + Workers AI API Token)",
    "sambanova": "https://cloud.sambanova.ai/apis",
    "cohere": "https://dashboard.cohere.com/api-keys",
    "huggingface": "https://huggingface.co/settings/tokens",
    "nvidia": "https://build.nvidia.com",
    "vercel": "https://vercel.com/docs/ai-gateway",
    "bfl": "https://api.bfl.ai (Dashboard > API Keys; hujjat: https://docs.bfl.ai/)",
    "stability": "https://platform.stability.ai/account/keys",
}

# OpenAI-mos provayderlarning standart /v1 bazaviy manzili. Gemini google SDK
# orqali ishlagani uchun bu yerda yo'q; Cloudflare account_id'ga bog'liq
# bo'lgani uchun dinamik tuziladi (ai_clients._resolve_cloudflare ga qarang).
PROVIDER_BASE_URLS = {
    "groq": "https://api.groq.com/openai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "cerebras": "https://api.cerebras.ai/v1",
    "sambanova": "https://api.sambanova.ai/v1",
    "cohere": "https://api.cohere.ai/compatibility/v1",
    "huggingface": "https://router.huggingface.co/v1",
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "vercel": "https://ai-gateway.vercel.sh/v1",
}

# Yangi kalit qo'shilganda, model alohida so'ralmaydi — shu standart model
# tayinlanadi (keyin kalitni ochib "Modelni o'zgartirish" bilan o'zgartirish
# mumkin — bu yerdagi nomlar faqat boshlang'ich taklif, hech biri "abadiy
# to'g'ri" degani emas, chunki bepul model nomlari tez-tez o'zgaradi).
DEFAULT_MODEL_BY_PROVIDER = {
    "gemini": "gemini-3.6-flash",
    "groq": GROQ_FALLBACK_MODEL,
    "mistral": "mistral-small-latest",
    "openrouter": "meta-llama/llama-3.3-70b-instruct:free",
    "cerebras": "llama3.1-8b",
    "cloudflare": "@cf/meta/llama-3.1-8b-instruct",
    "sambanova": "Meta-Llama-3.1-8B-Instruct",
    "cohere": "command-r-plus",
    "huggingface": "meta-llama/Llama-3.1-8B-Instruct",
    "nvidia": "meta/llama-3.1-8b-instruct",
    "vercel": "openai/gpt-4o-mini",
    "bfl": "flux-2-pro",        # rasm yaratish (image_clients.py)
    "stability": "core",        # rasm yaratish (image_clients.py)
}

MAX_TELEGRAM_TEXT = 3800

# ⏰ Eslatmalar funksiyasi vaqtlarni shu (soat) siljish bilan LOKAL vaqt deb
# tushunadi (Telegram foydalanuvchining aniq timezone'ini bermaydi, shuning
# uchun butun bot BITTA umumiy timezone bilan ishlaydi — standart: O'zbekiston,
# Toshkent, UTC+5). Kerak bo'lsa .env orqali o'zgartiring.
REMINDER_TZ_OFFSET_HOURS = float(os.getenv("REMINDER_TZ_OFFSET_HOURS", "5"))

# ============================================================
# KALITLAR TO'PLAMI (KEY POOLS) — /developer > 🔑 AI kalitlari orqali
# ============================================================
# Har bir provider uchun ro'yxat: [{"key": "...", "model": "..."}, ...]
# Ro'yxat TARTIBI muhim — 1-kalit, 2-kalit... shu tartibda birin-ketin
# sinaladi (ai_clients.ask_ai ichida). Bo'sh ro'yxat — pool ishlatilmaydi,
# o'sha holda AI_FUNCTIONS'dagi eski bitta-kalit rejimi ishlaydi (moslik uchun).
KEY_POOLS: dict[str, list[dict]] = {p: [] for p in ALL_KEY_PROVIDERS}

# AL Yordamchi uchun foydalanuvchi kesimidagi maxsus kalitlar.
# Bu pool bot funksiyalarining KEY_POOLS ro'yxatidan butunlay mustaqil.
# Kalitlar {str(user_id): {"provider": ..., "key": ..., "model": ...}} ko'rinishida.
AL_USER_KEYS: dict[str, dict] = {}
_AL_USER_KEYS_LOCK = threading.RLock()
_RUNTIME_CONFIG_WRITE_LOCK = threading.RLock()


def get_al_user_key(user_id: int, provider: str | None = None) -> dict:
    """Faqat ko'rsatilgan egaga tegishli AL kalitini qaytaradi (copy)."""
    with _AL_USER_KEYS_LOCK:
        entry = dict(AL_USER_KEYS.get(str(int(user_id))) or {})
    if provider and entry.get("provider") != provider:
        return {}
    return entry


def set_al_user_key(user_id: int, provider: str, api_key: str, model: str = "") -> bool:
    """AL kalitini egaga bog'lab, KEY_POOLS'dan alohida doimiy saqlaydi."""
    if not has_durable_runtime_storage():
        logger.error("[AL KEY] Doimiy saqlash sozlanmagan; user_id=%s kaliti saqlanmadi.", user_id)
        return False
    if provider not in SUPPORTED_PROVIDERS or not str(api_key or "").strip():
        return False
    uid = str(int(user_id))
    with _RUNTIME_CONFIG_WRITE_LOCK, _AL_USER_KEYS_LOCK:
        previous = dict(AL_USER_KEYS.get(uid) or {})
        AL_USER_KEYS[uid] = {
            "provider": provider,
            "key": str(api_key).strip(),
            "model": str(model or (previous.get("model") if previous.get("provider") == provider else "") or "").strip(),
        }
        saved = _save_runtime_overrides()
        if not saved:
            AL_USER_KEYS[uid] = previous
            return False
    logger.info("[AL KEY] Shaxsiy AL kaliti saqlandi: owner=%s provider=%s", user_id, provider)
    return True


def delete_al_user_key(user_id: int) -> bool:
    uid = str(int(user_id))
    with _RUNTIME_CONFIG_WRITE_LOCK, _AL_USER_KEYS_LOCK:
        previous = AL_USER_KEYS.pop(uid, None)
        if previous is None:
            return True
        if not _save_runtime_overrides():
            AL_USER_KEYS[uid] = previous
            return False
    return True

# ============================================================
# 🖼 KURS ISHI RASMLARI — ADMINISTRATOR STANDART SOZLAMALARI
# ============================================================
# Foydalanuvchi kurs ishi yaratishda rasm sozlamalarini tanlamasa, shu
# qiymatlar ishlaydi (/developer > 🔑 Kalitlar > 🖼 Kurs ishi rasmlari orqali
# o'zgartiriladi va KEY_POOLS kabi doimiy saqlanadi).
#   enabled  — rasmlarni yaratish yoqilganmi
#   provider — "auto" | "bfl" | "stability"
#   model    — "" = provayderning standart modeli (DEFAULT_MODEL_BY_PROVIDER)
#   count    — 1..5 (diagrammalar + AI illyustratsiyalar jami)
COURSE_IMAGE_COUNT_MIN, COURSE_IMAGE_COUNT_MAX = 1, 5
COURSE_IMAGE_DEFAULTS: dict = {
    "enabled": os.getenv("COURSE_IMAGES_ENABLED", "1").strip().lower() not in ("0", "false", "off", "no"),
    "provider": os.getenv("COURSE_IMAGES_PROVIDER", "auto").strip().lower() or "auto",
    "model": os.getenv("COURSE_IMAGES_MODEL", "").strip(),
    "count": 3,
}


def sanitize_course_image_settings(raw: dict | None, base: dict | None = None) -> dict:
    """Istalgan (foydalanuvchi/admin/saqlangan) sozlamani XAVFSIZ shaklga keltiradi.
    Noto'g'ri/yo'q maydonlar `base` (yoki admin standarti) dan olinadi."""
    base = base if base is not None else COURSE_IMAGE_DEFAULTS
    raw = raw if isinstance(raw, dict) else {}
    out = {
        "enabled": bool(base.get("enabled", True)),
        "provider": str(base.get("provider", "auto")),
        "model": str(base.get("model", "")),
        "count": int(base.get("count", 3)),
    }
    if "enabled" in raw:
        out["enabled"] = bool(raw["enabled"])
    prov = str(raw.get("provider", out["provider"])).strip().lower()
    out["provider"] = prov if prov in ("auto", *IMAGE_PROVIDERS) else "auto"
    if "model" in raw:
        out["model"] = str(raw.get("model") or "").strip()[:64]
    try:
        cnt = int(raw.get("count", out["count"]))
    except (TypeError, ValueError):
        cnt = out["count"]
    out["count"] = max(COURSE_IMAGE_COUNT_MIN, min(COURSE_IMAGE_COUNT_MAX, cnt))
    if out["provider"] == "auto":
        out["model"] = ""  # "avtomatik" rejimida model har provayderning o'z standarti
    return out


COURSE_IMAGE_DEFAULTS.update(sanitize_course_image_settings(COURSE_IMAGE_DEFAULTS, {"enabled": True, "provider": "auto", "model": "", "count": 3}))

# ============================================================
# RUNTIME AI SOZLAMALARI (/developer orqali o'zgartiriladi, .env EMAS)
# ============================================================
# MUHIM: Render (va ko'pchilik "serverless"/bepul hosting)da disk vaqtinchalik
# (ephemeral) — har safar YANGI DEPLOY qilinganda butun fayl tizimi git
# repodan qaytadan tiklanadi, shuning uchun runtime paytida yozilgan har
# qanday fayl (masalan runtime_ai_config.json) O'CHIB KETADI. /developer
# orqali qo'shilgan kalitlar shu sababli deploydan keyin yo'qolib turardi.
#
# Buni tuzatish uchun tashqi, DOIMIY (persistent) saqlash — Upstash Redis
# (bepul, cheksiz muddatli tarif) ishlatiladi. Agar quyidagi ikki .env
# o'zgaruvchi sozlangan bo'lsa, hamma narsa Upstash'da saqlanadi (deploy
# qilsangiz ham o'chmaydi):
#
#   UPSTASH_REDIS_REST_URL=https://xxxx.upstash.io
#   UPSTASH_REDIS_REST_TOKEN=********
#
# Ularni https://console.upstash.com dan bepul Redis database yaratib,
# "REST API" bo'limidan olasiz (ro'yxatdan o'tish GitHub/Google orqali,
# karta shart emas). Agar bu ikkisi sozlanmagan bo'lsa, kod avtomatik
# ravishda ESKI (mahalliy fayl) rejimga qaytadi — lokal/rivojlanish uchun
# ishlaydi, lekin Render'da deploy qilinganda o'chib ketadi degani.
UPSTASH_REDIS_REST_URL = os.getenv("UPSTASH_REDIS_REST_URL", "").rstrip("/")
UPSTASH_REDIS_REST_TOKEN = os.getenv("UPSTASH_REDIS_REST_TOKEN", "")
USE_UPSTASH = bool(UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN)
_UPSTASH_KEY = "student_ai_runtime_config"

# ------------------------------------------------------------
# IKKINCHI VARIANT (Upstash sozlanmasa): GitHub repo'ga avtomatik yozish.
# GITHUB_TOKEN (repo yozish huquqiga ega "Fine-grained" yoki "classic"
# personal access token) va GITHUB_REPO ("username/repo" ko'rinishida)
# .env/Render Environment'da sozlansa, /developer orqali qilingan HAR BIR
# o'zgarish (kalit qo'shish, model o'zgartirish va h.k.) avtomatik ravishda
# shu GitHub repo'siga (GitHub Contents API orqali) COMMIT qilinadi —
# shuning uchun Render qayta deploy qilinganda ham (git repodan qaytadan
# tiklanganda ham) o'zgarishlar YO'QOLMAYDI, chunki ular endi repo'ning
# o'zida saqlanadi.
#
#   GITHUB_TOKEN=ghp_xxxxxxxxxxxx      (Settings > Developer settings >
#                                        Personal access tokens; "repo" yoki
#                                        "Contents: Read and write" huquqi bilan)
#   GITHUB_REPO=foydalanuvchi/repo-nomi
#   GITHUB_BRANCH=main                  (ixtiyoriy, standart "main")
#
# MUHIM: bu usul HAR BIR o'zgarishda repo'ga bitta commit qo'shadi — agar
# kalitlar juda tez-tez o'zgartirilsa, commit tarixi tez to'lishi mumkin
# (zararsiz, lekin bilib qo'ying). Ustuvorlik tartibi: Upstash sozlangan
# bo'lsa — Upstash, aks holda GitHub sozlangan bo'lsa — GitHub, aks holda
# oxirgi chora — mahalliy fayl (Render'da bu FAQAT joriy deploy davomida
# ishlaydi, qayta deployda o'chadi).
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
GITHUB_REPO = os.getenv("GITHUB_REPO", "").strip().strip("/")
GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "main").strip()
USE_GITHUB = bool(GITHUB_TOKEN and GITHUB_REPO)
# Ma'lumot fayllari GitHub repo ichida shu papkada saqlanadi (kod fayllari
# bilan aralashmasligi uchun) — repo'da avtomatik yaratiladi, qo'lda papka
# ochish shart emas.
GITHUB_DATA_DIR = os.getenv("GITHUB_DATA_DIR", "bot_data").strip().strip("/")

# ------------------------------------------------------------
# UCHINCHI VARIANT: Neon (yoki istalgan boshqa) Postgres — HAQIQIY database.
# https://neon.tech da bepul loyiha yarating -> "Connection string" ni
# nusxalang -> Render Environment'ga DATABASE_URL (yoki NEON_DATABASE_URL)
# nomi bilan qo'ying. Kod BIRINCHI ishlatilganda avtomatik ravishda kerakli
# jadvalni ("student_ai_kv") o'zi yaratadi — qo'lda SQL yozish shart emas.
#
#   DATABASE_URL=postgresql://user:pass@ep-xxxx.neon.tech/dbname?sslmode=require
#
# (Ko'p hostinglar, jumladan Render'ning o'z Postgres qo'shimchasi ham, shu
# DATABASE_URL nomini avtomatik beradi — shuning uchun ikkala nom ham
# qo'llab-quvvatlanadi.)
NEON_DATABASE_URL = os.getenv("DATABASE_URL", "") or os.getenv("NEON_DATABASE_URL", "")
USE_NEON = bool(NEON_DATABASE_URL)

# Alohida My Kabinet PostgreSQL bazasi. DATABASE_URL dan ATAYLAB alohida: kabinet
# rasmlari boshqa bot ma'lumotlari bilan aralashmaydi. Render Environment
# ga MY_CABINET_DATABASE_URL sifatida alohida Postgres connection string qo'ying.
MY_CABINET_DATABASE_URL = os.getenv("MY_CABINET_DATABASE_URL", "").strip()
USE_MY_CABINET_DB = bool(MY_CABINET_DATABASE_URL)
_neon_table_ready = False

_RUNTIME_CONFIG_FILENAME = "runtime_ai_config.json"

_EDITABLE_FIELDS = ("provider", "model", "api_key", "base_url")
_KEY_FIELDS = ("key", "model")


_neon_conn = None
_neon_conn_lock = threading.RLock()


def _neon_connect():
    """Yangi Postgres ulanishi ochadi (autocommit, TCP keepalive bilan).
    psycopg2 o'rnatilmagan yoki ulanib bo'lmasa — None qaytaradi."""
    try:
        import psycopg2
    except ImportError:
        logger.error(
            "❌ DATABASE_URL sozlangan, lekin 'psycopg2-binary' o'rnatilmagan! "
            "requirements.txt faylida borligini va Render qayta deploy qilinganini tekshiring."
        )
        return None
    try:
        conn = psycopg2.connect(
            NEON_DATABASE_URL,
            connect_timeout=8,
            keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=3,
        )
        conn.autocommit = True   # ochiq (idle-in-transaction) tranzaksiya qolmasin
        # Neon pooled ulanishi startup `options`ni rad etadi — ulanishdan keyin o'rnatamiz.
        with conn.cursor() as cur:
            cur.execute("SET statement_timeout = 15000")
        return conn
    except Exception as e:
        logger.error(f"❌ Neon/Postgres'ga ulanib bo'lmadi: {type(e).__name__}: {e}")
        return None


def _neon_run(fn):
    """`fn(conn)` ni BITTA umumiy (qayta ishlatiladigan) ulanishda bajaradi.

    Avval har chaqiriqda yangi TCP+TLS ulanish ochilardi (Render -> Neon,
    har safar yuzlab ms, Neon "uxlab qolgan" bo'lsa soniyalar) — endi ulanish
    qayta ishlatiladi, uzilgan bo'lsa (Neon 5 daqiqa bo'sh turib uxlaganda
    yoki tarmoq uzilganda) bir marta avtomatik qayta ulanadi.
    Qaytaradi: (muvaffaqiyatli_mi, natija)."""
    global _neon_conn
    try:
        import psycopg2
        conn_errors = (psycopg2.OperationalError, psycopg2.InterfaceError)
    except ImportError:
        _neon_connect()  # xatoni logga yozadi
        return False, None
    with _neon_conn_lock:
        for attempt in (1, 2):
            if _neon_conn is None or getattr(_neon_conn, "closed", 1):
                _neon_conn = _neon_connect()
                if _neon_conn is None:
                    return False, None
            try:
                return True, fn(_neon_conn)
            except conn_errors as e:
                logger.warning(f"Neon ulanishi uzilgan ({type(e).__name__}) — qayta ulanilmoqda (urinish {attempt}/2).")
                try:
                    _neon_conn.close()
                except Exception:
                    pass
                _neon_conn = None
        return False, None


def _neon_ensure_table(conn) -> None:
    global _neon_table_ready
    if _neon_table_ready:
        return
    with conn.cursor() as cur:
        cur.execute(
            "CREATE TABLE IF NOT EXISTS student_ai_kv ("
            "  key TEXT PRIMARY KEY,"
            "  value TEXT NOT NULL,"
            "  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()"
            ")"
        )
    _neon_table_ready = True


def _neon_get(key: str) -> str | None:
    def _do(conn):
        _neon_ensure_table(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT value FROM student_ai_kv WHERE key = %s", (key,))
            row = cur.fetchone()
            return row[0] if row else None
    try:
        ok, val = _neon_run(_do)
    except Exception as e:
        logger.error(f"❌ Neon/Postgres'dan '{key}' o'qishda xato: {type(e).__name__}: {e}")
        return None
    return val if ok else None


def _neon_set(key: str, value: str) -> bool:
    def _do(conn):
        _neon_ensure_table(conn)
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO student_ai_kv (key, value, updated_at) VALUES (%s, %s, now()) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
                (key, value),
            )
        return True
    try:
        ok, _ = _neon_run(_do)
    except Exception as e:
        logger.error(f"❌ Neon/Postgres'ga '{key}' yozishda xato: {type(e).__name__}: {e}")
        return False
    return ok


def _upstash_request(command: list) -> dict | None:
    """Upstash Redis REST API'ga bitta buyruq yuboradi (masalan
    ["GET", key] yoki ["SET", key, value]). Xato bo'lsa None qaytaradi —
    chaqiruvchi kod bunga qarab mahalliy faylga qaytishi mumkin."""
    try:
        with httpx.Client(timeout=10.0) as client:
            r = client.post(
                UPSTASH_REDIS_REST_URL,
                headers={"Authorization": f"Bearer {UPSTASH_REDIS_REST_TOKEN}"},
                json=command,
            )
            r.raise_for_status()
            return r.json()
    except Exception as e:
        logger.error(f"Upstash Redis so'rovida xato ({command[0] if command else '?'}): {e}")
        return None


def _github_headers() -> dict:
    return {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _github_path(filename: str) -> str:
    return f"{GITHUB_DATA_DIR}/{filename}" if GITHUB_DATA_DIR else filename


def _github_contents_url(path: str) -> str:
    return f"https://api.github.com/repos/{GITHUB_REPO}/contents/{path}"


# GitHub Contents API uchun jarayonlararo (distributed) lease-lock.
# threading.RLock faqat bitta Python process ichida ishlaydi; Render deploy
# overlapida eski va yangi process alohida bo'lgani uchun GitHub'dagi lock
# fayli orqali barcha instance'lar o'zaro navbat kutadi.
_GITHUB_LOCK_ROOT = ".bot_runtime_locks"

def _github_lock_url(name: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9_.-]+", "_", str(name))
    return _github_contents_url(f"{_GITHUB_LOCK_ROOT}/{safe}.json")

def _github_lock_read(url: str):
    try:
        with httpx.Client(timeout=15.0) as client:
            response = client.get(url, headers=_github_headers(), params={"ref": GITHUB_BRANCH})
        if response.status_code == 404:
            return None, None
        response.raise_for_status()
        item = response.json()
        encoded = item.get("content", "")
        payload = json.loads(base64.b64decode(encoded).decode("utf-8"))
        return item.get("sha"), payload if isinstance(payload, dict) else {}
    except Exception as exc:
        logger.warning("GitHub distributed lock o'qilmadi: %s: %s", type(exc).__name__, exc)
        return None, None

def _github_lock_put(url: str, payload: dict, sha: str | None, message: str) -> bool:
    body = {
        "message": message,
        "content": base64.b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii"),
        "branch": GITHUB_BRANCH,
    }
    if sha:
        body["sha"] = sha
    try:
        with httpx.Client(timeout=15.0) as client:
            response = client.put(url, headers=_github_headers(), json=body)
        return response.status_code in (200, 201)
    except Exception as exc:
        logger.warning("GitHub distributed lock yozilmadi: %s: %s", type(exc).__name__, exc)
        return False

def _github_lock_delete(url: str, owner: str) -> None:
    sha, payload = _github_lock_read(url)
    if not sha or not payload or payload.get("owner") != owner:
        return
    try:
        with httpx.Client(timeout=15.0) as client:
            # httpx.Client.delete() ayrim httpx versiyalarida json= parametrini
            # qabul qilmaydi; request() esa DELETE body'ni qo'llab-quvvatlaydi.
            response = client.request(
                "DELETE", url, headers=_github_headers(),
                json={"message": "chore: release bot runtime lock", "sha": sha, "branch": GITHUB_BRANCH},
            )
        if response.status_code not in (200, 204, 404):
            logger.warning("GitHub lock bo'shatilmadi: HTTP %s", response.status_code)
    except Exception as exc:
        logger.warning("GitHub lock bo'shatishda xato: %s: %s", type(exc).__name__, exc)

def _github_lock_renew(url: str, owner: str, lease_seconds: int) -> bool:
    sha, payload = _github_lock_read(url)
    if not sha or not payload or payload.get("owner") != owner:
        return False
    payload["expires_at"] = time.time() + lease_seconds
    return _github_lock_put(url, payload, sha, "chore: renew bot runtime lease")

@contextmanager
def github_distributed_lock(name: str, lease_seconds: int = 120, wait_timeout: int = 180, heartbeat: bool = False):
    """GitHub'da CAS orqali distributed lock. Render'dagi bir nechta process/
    deploy overlapida bir xil resursni faqat bitta instance ishlatishini ta'minlaydi.
    GitHub sozlanmagan lokal muhitda lock talab qilinmaydi (True qaytariladi)."""
    if not USE_GITHUB:
        logger.warning("GITHUB_TOKEN/GITHUB_REPO yo'q: distributed lock o'chirilgan (%s)", name)
        yield True
        return

    url = _github_lock_url(name)
    owner = uuid.uuid4().hex
    deadline = time.monotonic() + max(1, wait_timeout)
    acquired = False
    while time.monotonic() < deadline:
        sha, current = _github_lock_read(url)
        now = time.time()
        if current is None:
            candidate = {"owner": owner, "expires_at": now + lease_seconds, "created_at": now}
            acquired = _github_lock_put(url, candidate, None, f"chore: acquire {name} runtime lock")
        elif float(current.get("expires_at", 0) or 0) <= now:
            candidate = {"owner": owner, "expires_at": now + lease_seconds, "created_at": now}
            acquired = bool(sha) and _github_lock_put(url, candidate, sha, f"chore: take over expired {name} lock")
        if acquired:
            break
        time.sleep(1.5)

    if not acquired:
        logger.error("GitHub distributed lock olinmadi: %s (wait_timeout=%ss)", name, wait_timeout)
        yield False
        return

    stop_heartbeat = threading.Event()
    heartbeat_thread = None
    if heartbeat:
        def _heartbeat_loop():
            interval = max(10, lease_seconds // 3)
            while not stop_heartbeat.wait(interval):
                if not _github_lock_renew(url, owner, lease_seconds):
                    logger.critical("Distributed lock lease yangilanmadi (%s); boshqa instance lockni olishi mumkin", name)
        heartbeat_thread = threading.Thread(target=_heartbeat_loop, name=f"github-lock-{name}", daemon=True)
        heartbeat_thread.start()
    try:
        yield True
    finally:
        stop_heartbeat.set()
        if heartbeat_thread:
            heartbeat_thread.join(timeout=3)
        _github_lock_delete(url, owner)


def _github_get_sha(url: str) -> str | None:
    """Contents API orqali faylning JORIY "sha" qiymatini o'qiydi (PUT
    qilishdan OLDIN chaqiriladi — mavjud faylni yangilash uchun GitHub
    aynan shu "sha"ni talab qiladi, aks holda 409 Conflict qaytaradi).
    Fayl mavjud bo'lmasa (404 — hali yaratilmagan) yoki boshqa xato
    bo'lsa None qaytaradi (chaqiruvchi buni "yangi fayl" deb talqin
    qiladi — 404 uchun bu to'g'ri, boshqa xatolar uchun ham xavfsiz
    tomonga og'ish, chunki keyingi PUT baribir xatoni ko'rsatadi)."""
    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.get(url, headers=_github_headers(), params={"ref": GITHUB_BRANCH})
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.json().get("sha")
    except Exception as e:
        logger.error(f"GitHub'dan 'sha' o'qishda xato ({url}): {type(e).__name__}: {e}")
        return None


def _github_put_content_unlocked(path: str, content_bytes: bytes, message: str, max_attempts: int = 3) -> bool:
    """GitHub Contents API orqali BITTA fayl yozadigan YAGONA umumiy
    funksiya — barcha GitHub'ga yozuvchi joylar (`_github_write_file`,
    `github_upload_binary`, `github_write_text_file`) shu orqali ishlaydi,
    409 Conflict xatosi FAQAT shu bitta joyda tuzatiladi.

    Mantiq (fayl mavjud bo'lsa/bo'lmasa ikkalasi uchun ham):
      1. Avval GET bilan faylning JORIY "sha"sini olamiz (mavjud bo'lsa).
      2. PUT so'rovida: fayl mavjud bo'lsa "sha" YUBORILADI (YANGILASH),
         mavjud bo'lmasa "sha" YUBORILMAYDI (YANGI FAYL YARATISH).
      3. Agar GitHub 409 Conflict qaytarsa — bu SHA ESKIRGANI (masalan
         parallel ikkita so'rov bir vaqtda yozganda) degani. Bunday holda
         faylni QAYTA GET qilib YANGI "sha" olamiz va PUT'ni qayta
         urinamiz (`max_attempts` marta, so'nggisida ham 409 bo'lsa xato
         qaytariladi va log yoziladi)."""
    if not USE_GITHUB:
        return False
    url = _github_contents_url(path)
    encoded_content = base64.b64encode(content_bytes).decode("ascii")

    import random
    import time
    effective_attempts = max(6, max_attempts)
    for attempt in range(1, effective_attempts + 1):
        sha = _github_get_sha(url)
        body = {
            "message": message,
            "content": encoded_content,
            "branch": GITHUB_BRANCH,
        }
        if sha:
            body["sha"] = sha
        try:
            with httpx.Client(timeout=30.0) as client:
                r = client.put(url, headers=_github_headers(), json=body)
            if r.status_code == 409:
                delay = min(0.25 * (2 ** min(attempt - 1, 4)), 4.0) + random.uniform(0.05, 0.25)
                logger.warning(
                    f"⚠️ GitHub 409 Conflict ('{path}') — SHA eskirgan yoki parallel yozuv bor. "
                    f"Yangi SHA olinib {delay:.2f}s dan keyin qayta uriniladi "
                    f"({attempt}/{effective_attempts})..."
                )
                time.sleep(delay)
                continue
            r.raise_for_status()
            return True
        except httpx.HTTPStatusError as e:
            logger.error(
                f"❌ GitHub'ga '{path}' yozishda xato: {e.response.status_code} "
                f"{e.response.text[:300]}"
            )
            return False
        except Exception as e:
            logger.error(f"❌ GitHub'ga '{path}' yozishda kutilmagan xato: {type(e).__name__}: {e}")
            return False

    logger.error(
        f"❌ GitHub'ga '{path}' yozib bo'lmadi — {effective_attempts} urinishdan keyin ham "
        "409 Conflict davom etmoqda (SHA doimo eskirib qolmoqda, ehtimol bir nechta "
        "so'rov juda tez-tez yozmoqda)."
    )
    return False


# Bir xil JSON faylga parallel PUT so‘rovlari yuborilsa GitHub eski SHA sabab
# 409 Conflict qaytaradi. Bitta Render processida har bir path yozuvini ketma-ket qilamiz.
_GITHUB_WRITE_LOCKS = {}
_GITHUB_WRITE_LOCKS_GUARD = threading.Lock()

def _github_put_content(path: str, content_bytes: bytes, message: str, max_attempts: int = 3) -> bool:
    with _GITHUB_WRITE_LOCKS_GUARD:
        lock = _GITHUB_WRITE_LOCKS.setdefault(path, threading.RLock())
    with lock:
        # Global lock branch ref update'larining ham parallel ketishini oldini oladi;
        # per-path thread lock esa shu processdagi read-modify-write tartibini saqlaydi.
        with github_distributed_lock("github_contents_writes", lease_seconds=180, wait_timeout=240) as acquired:
            if not acquired:
                logger.error("GitHub write lock olinmadi; '%s' saqlanmadi", path)
                return False
            return _github_put_content_unlocked(path, content_bytes, message, max_attempts)


def _github_read_file(filename: str) -> str | None:
    """GitHub Contents API orqali repo'dagi faylni o'qiydi. Fayl mavjud
    bo'lmasa (404 — birinchi marta ishga tushirilyapti) yoki xato bo'lsa
    None qaytaradi."""
    url = _github_contents_url(_github_path(filename))
    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.get(url, headers=_github_headers(), params={"ref": GITHUB_BRANCH})
            if r.status_code == 404:
                logger.info(f"GitHub'da '{filename}' hali mavjud emas (birinchi marta ishga tushirilyapti).")
                return None
            r.raise_for_status()
            data = r.json()
            return base64.b64decode(data["content"]).decode("utf-8")
    except Exception as e:
        logger.error(f"GitHub'dan '{filename}' o'qishda xato: {type(e).__name__}: {e}")
        return None


def _github_write_file(filename: str, content: str, message: str) -> bool:
    """GitHub Contents API orqali repo'ga fayl yozadi (mavjud bo'lsa
    YANGILAYDI, aks holda YARATADI) — bitta YANGI COMMIT sifatida.
    409 Conflict kelsa `_github_put_content` avtomatik qayta urinadi
    (qarang: yuqoridagi funksiya izohi)."""
    return _github_put_content(_github_path(filename), content.encode("utf-8"), message)


def persist_read(local_filename: str, upstash_key: str) -> tuple[str | None, str]:
    """Umumiy o'qish funksiyasi — config.py (AI sozlamalari) VA storage.py
    (fayllar tarixi/statistika/eslatmalar) shu orqali ishlaydi. Ustuvorlik:
    Upstash -> Neon (Postgres) -> GitHub -> mahalliy fayl. Qaytaradi:
    (xom matn yoki None, manba nomi)."""
    if USE_UPSTASH:
        resp = _upstash_request(["GET", upstash_key])
        if resp is not None and resp.get("result"):
            return resp["result"], "Upstash Redis"
        if resp is None:
            logger.error(f"Upstash Redis'ga ulanib bo'lmadi ('{local_filename}') — boshqa manbaga o'tilmoqda.")
        else:
            logger.info(f"Upstash Redis'da hali '{local_filename}' uchun ma'lumot yo'q.")

    if USE_NEON:
        raw = _neon_get(upstash_key)
        if raw:
            return raw, "Neon (Postgres)"
        logger.info(f"Neon/Postgres'da hali '{local_filename}' uchun ma'lumot yo'q (yoki ulanish xatosi — yuqoridagi logga qarang).")

    if USE_GITHUB:
        raw = _github_read_file(local_filename)
        if raw:
            return raw, f"GitHub ({GITHUB_REPO})"

    local_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), local_filename)
    if os.path.exists(local_path):
        try:
            with open(local_path, "r", encoding="utf-8") as f:
                return f.read(), "mahalliy fayl"
        except Exception as e:
            logger.error(f"'{local_filename}' mahalliy fayldan o'qishda xato: {e}")
    return None, ""


def persist_write(local_filename: str, upstash_key: str, raw: str, commit_message: str = "") -> bool:
    """Umumiy yozish funksiyasi — xuddi shu ustuvorlik bilan (Upstash ->
    Neon -> GitHub -> mahalliy fayl) ma'lumotni saqlaydi."""
    if USE_UPSTASH:
        resp = _upstash_request(["SET", upstash_key, raw])
        if resp is None or resp.get("result") != "OK":
            logger.error(f"❌ Upstash Redis'ga '{local_filename}' yozib bo'lmadi — o'zgarish DOIMIY saqlanmagan bo'lishi mumkin!")
            return False
        return True

    if USE_NEON:
        ok = _neon_set(upstash_key, raw)
        if ok:
            logger.info(f"✅ '{local_filename}' Neon/Postgres'ga muvaffaqiyatli yozildi.")
        else:
            logger.error(f"❌ '{local_filename}' Neon/Postgres'ga yozilmadi — o'zgarish DOIMIY saqlanmagan bo'lishi mumkin! Mahalliy faylga zaxira sifatida yozib qo'yiladi.")
            _write_local_fallback(local_filename, raw)
        return bool(ok)

    if USE_GITHUB:
        ok = _github_write_file(local_filename, raw, commit_message or f"Auto-update {local_filename}")
        if ok:
            logger.info(f"✅ '{local_filename}' GitHub repo'ga ({GITHUB_REPO}, branch={GITHUB_BRANCH}) muvaffaqiyatli yozildi.")
        else:
            logger.error(f"❌ '{local_filename}' GitHub'ga yozilmadi — o'zgarish DOIMIY saqlanmagan bo'lishi mumkin! Mahalliy faylga zaxira sifatida yozib qo'yiladi.")
            _write_local_fallback(local_filename, raw)
        return bool(ok)

    _write_local_fallback(local_filename, raw)
    return False


# ------------------------------------------------------------
# ⏱ Kechiktirilgan (debounce) yozish — tez-tez o'zgaradigan holat uchun
# (o'yin xonalari, statistika). Muammo: har bir yurish/signal/xabarda BUTUN
# JSON sinxron ravishda tashqi bazaga yozilar, bu vaqt davomida global lock
# ushlab turilar va barcha polling so'rovlari (har 180-650 ms) navbatda
# qotib qolardi. Endi `persist_write_deferred` faqat "iflos" deb belgilaydi;
# alohida fon thread'i bir necha yozuvni BITTAGA birlashtirib (coalesce),
# lock OLDIDA emas, tashqarisida yozadi. Chiqishda (SIGTERM/deploy) `atexit`
# oxirgi holatni yozib ketadi. Pul/to'lov ma'lumotlari (wallet, pro obuna)
# bunga O'TMAYDI — ular oldingidek darhol (write-through) yoziladi.
# PERSIST_DEFERRED=0 qo'yilsa — hamma narsa oldingidek sinxron.
# ------------------------------------------------------------
PERSIST_DEFERRED = os.getenv("PERSIST_DEFERRED", "1").strip() not in ("0", "false", "no")
PERSIST_DEBOUNCE_SEC = float(os.getenv("PERSIST_DEBOUNCE_SEC", "1.5") or 1.5)
if USE_GITHUB and not USE_UPSTASH and not USE_NEON:
    # GitHub'ga har yozuv = bitta commit; tez-tez commit qilmaslik uchun.
    PERSIST_DEBOUNCE_SEC = max(PERSIST_DEBOUNCE_SEC, 15.0)

_deferred: dict = {}              # upstash_key -> (local_filename, supplier, commit_message)
_deferred_cv = threading.Condition()
_deferred_busy = False
_deferred_thread = None


def _deferred_worker() -> None:
    global _deferred_busy
    while True:
        with _deferred_cv:
            while not _deferred:
                _deferred_cv.wait()
        # Debounce: shu oraliqda kelgan boshqa o'zgarishlar ham bitta yozuvga qo'shiladi.
        time.sleep(PERSIST_DEBOUNCE_SEC)
        with _deferred_cv:
            if not _deferred:      # flush_deferred() allaqachon yozib yuborgan
                continue
            batch = dict(_deferred)
            _deferred.clear()
            _deferred_busy = True
        try:
            _flush_batch(batch)
        finally:
            with _deferred_cv:
                _deferred_busy = False
                _deferred_cv.notify_all()


def _flush_batch(batch: dict) -> None:
    for key, (local_filename, supplier, commit_message) in batch.items():
        try:
            raw = supplier()   # supplier o'z lock'i ostida JSON'ni tayyorlaydi (tarmoqsiz, ms)
            persist_write(local_filename, key, raw, commit_message=commit_message)
        except Exception as e:
            logger.error(f"❌ Kechiktirilgan yozuv xatosi ('{local_filename}'): {type(e).__name__}: {e}")


def persist_write_deferred(local_filename: str, upstash_key: str, supplier, commit_message: str = "") -> None:
    """`supplier()` -> JSON matn qaytaradigan funksiya (o'z lock'i ostida).
    Chaqiruvchini bloklamaydi; bir kalit uchun ketma-ket chaqiruvlar birlashtiriladi."""
    global _deferred_thread
    if not PERSIST_DEFERRED:
        persist_write(local_filename, upstash_key, supplier(), commit_message=commit_message)
        return
    with _deferred_cv:
        _deferred[upstash_key] = (local_filename, supplier, commit_message)
        if _deferred_thread is None or not _deferred_thread.is_alive():
            _deferred_thread = threading.Thread(target=_deferred_worker, name="persist-writer", daemon=True)
            _deferred_thread.start()
        _deferred_cv.notify_all()


def flush_deferred(timeout: float = 15.0) -> bool:
    """Kutilayotgan barcha yozuvlarni DARHOL yozadi (chiqishda / testlarda)."""
    deadline = time.monotonic() + timeout
    with _deferred_cv:
        batch = dict(_deferred)
        _deferred.clear()
    if batch:
        _flush_batch(batch)
    with _deferred_cv:
        while _deferred_busy and time.monotonic() < deadline:
            _deferred_cv.wait(timeout=0.2)
        return not _deferred and not _deferred_busy


atexit.register(flush_deferred)


def _write_local_fallback(local_filename: str, raw: str) -> None:
    local_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), local_filename)
    try:
        with open(local_path, "w", encoding="utf-8") as f:
            f.write(raw)
    except Exception as e:
        logger.error(f"'{local_filename}' mahalliy faylga yozishda xato: {e}")


def _load_runtime_overrides() -> None:
    global TABRIK_EMOJI_DELAY_SEC, TABRIK_REVERT_MINUTES, TABRIK_AUDIO_FILE_ID
    """Bot ishga tushganda chaqiriladi: persist_read() orqali (Upstash ->
    GitHub -> mahalliy fayl ustuvorligida) saqlangan konfiguratsiyani
    o'qiydi. Topilgan qiymatlar .env'dan o'qilgan BOSHLANG'ICH qiymatlar
    ustidan qo'yiladi — shu orqali /developer orqali qilingan o'zgarishlar
    (funksiya sozlamalari HAM, kalitlar to'plami HAM) bot qayta ishga
    tushganda (QAYTA DEPLOY qilinganda ham, agar Upstash yoki GitHub
    sozlangan bo'lsa) yo'qolmaydi.

    Format:
        {"functions": {PREFIX: {provider, model, api_key, base_url}, ...},
         "key_pools": {provider: [{"key":..., "model":...}, ...], ...}}

    Eski (bu funksiya qo'shilishidan oldingi) fayllar "functions" o'rniga
    to'g'ridan-to'g'ri {PREFIX: {...}} shaklida edi — shu format ham
    o'qib qo'llab-quvvatlanadi (key_pools bo'sh deb olinadi)."""
    if not USE_UPSTASH and not USE_NEON and not USE_GITHUB:
        logger.warning(
            "❗️ Hech qanday DOIMIY saqlash (UPSTASH_REDIS_REST_URL/TOKEN, DATABASE_URL "
            "yoki GITHUB_TOKEN/GITHUB_REPO) sozlanmagan — runtime_ai_config.json MAHALLIY "
            "faylga yoziladi. Render kabi vaqtinchalik-disk hostinglarda bu fayl HAR BIR "
            "QAYTA DEPLOYDA o'chib ketadi, ya'ni /developer orqali qo'shilgan kalitlar "
            "YO'QOLADI! Buni oldini olish uchun UCH VARIANTDAN BIRINI sozlang: "
            "(1) Neon Postgres (neon.tech, bepul) — DATABASE_URL, "
            "(2) Upstash Redis (console.upstash.com, bepul) yoki "
            "(3) GITHUB_TOKEN + GITHUB_REPO — shunda o'zgarishlar avtomatik GitHub "
            "repo'siga commit qilinadi."
        )

    raw, source = persist_read(_RUNTIME_CONFIG_FILENAME, _UPSTASH_KEY)
    if not raw:
        return

    try:
        data = json.loads(raw)
    except Exception as e:
        logger.error(f"Runtime konfiguratsiyani JSON qilib o'qishda xato: {e} — .env qiymatlari ishlatiladi.")
        return

    if "functions" in data or "key_pools" in data or "music_search_sources" in data or "al_user_keys" in data:
        functions_data = data.get("functions", {})
        pools_data = data.get("key_pools", {})
        al_user_keys_data = data.get("al_user_keys", {})
        if isinstance(data.get("course_images"), dict):
            COURSE_IMAGE_DEFAULTS.update(sanitize_course_image_settings(data["course_images"], COURSE_IMAGE_DEFAULTS))
        music_data = data.get("music_search_sources", {})
        tabrik_data = data.get("tabrik_settings", {})
    else:
        functions_data = data  # eski format
        pools_data = {}
        al_user_keys_data = {}
        music_data = {}
        tabrik_data = {}

    for sid, enabled in music_data.items():
        if sid in MUSIC_SEARCH_SOURCES and isinstance(enabled, bool):
            MUSIC_SEARCH_SOURCES[sid] = enabled

    if isinstance(tabrik_data, dict):
        if isinstance(tabrik_data.get("emojis"), list) and len(tabrik_data["emojis"]) == 5:
            DEFAULT_TABRIK_EMOJIS[:] = [str(x) for x in tabrik_data["emojis"]]
        if str(tabrik_data.get("emoji_delay", "")).isdigit() and int(tabrik_data["emoji_delay"]) in range(1, 7):
            TABRIK_EMOJI_DELAY_SEC = int(tabrik_data["emoji_delay"])
        if str(tabrik_data.get("revert_minutes", "")).isdigit() and int(tabrik_data["revert_minutes"]) in range(1, 5):
            TABRIK_REVERT_MINUTES = int(tabrik_data["revert_minutes"])
        if "audio_file_id" in tabrik_data:
            TABRIK_AUDIO_FILE_ID = str(tabrik_data.get("audio_file_id") or "")

    for prefix, values in functions_data.items():
        cfg = AI_FUNCTIONS.get(prefix)
        if cfg is None or not isinstance(values, dict):
            continue
        for field in _EDITABLE_FIELDS:
            if field not in values:
                continue
            value = values[field]
            # Environment'dagi maxfiy API key mavjud bo'lsa, eski/persisted
            # runtime konfiguratsiyadagi BO'SH api_key uni bosib yubormasin.
            # Bu Render/Neon'da .env key qo'shilganidan keyin ham
            # `api_key=YO'Q` chiqib qolishining oldini oladi.
            if field == "api_key" and not str(value or "").strip() and str(cfg.get("api_key") or "").strip():
                logger.warning(
                    f"[AI CONFIG] {prefix}.api_key runtime konfiguratsiyada bo'sh; "
                    "mavjud environment API key saqlab qolindi."
                )
                continue
            cfg[field] = value

    total_keys = 0
    for provider, entries in pools_data.items():
        if provider in KEY_POOLS and isinstance(entries, list):
            KEY_POOLS[provider] = [
                {"key": e.get("key", ""), "model": e.get("model", "")}
                for e in entries if isinstance(e, dict)
            ]
            total_keys += len(KEY_POOLS[provider])

    if isinstance(al_user_keys_data, dict):
        with _AL_USER_KEYS_LOCK:
            AL_USER_KEYS.clear()
            for uid, entry in al_user_keys_data.items():
                if str(uid).isdigit() and isinstance(entry, dict):
                    provider = str(entry.get("provider") or "")
                    key = str(entry.get("key") or "").strip()
                    if provider in SUPPORTED_PROVIDERS and key:
                        AL_USER_KEYS[str(uid)] = {
                            "provider": provider,
                            "key": key,
                            "model": str(entry.get("model") or ""),
                        }

    logger.info(
        f"{source} dan {len(functions_data)} ta funksiya sozlamasi "
        f"va {total_keys} ta umumiy AI kalit, {len(AL_USER_KEYS)} ta AL shaxsiy kaliti yuklandi."
    )


def has_durable_runtime_storage() -> bool:
    """Render deploylarida ham runtime_ai_config.json saqlanishi uchun tashqi backend borligini bildiradi."""
    return bool(USE_UPSTASH or USE_NEON or USE_GITHUB)


def _save_runtime_overrides() -> bool:
    """Saqlangan AI sozlamalari, umumiy pool va AL shaxsiy kalitlarini atomik snapshot qiladi."""
    with _RUNTIME_CONFIG_WRITE_LOCK, _AL_USER_KEYS_LOCK:
        data = {
            "functions": {prefix: {f: cfg.get(f, "") for f in _EDITABLE_FIELDS} for prefix, cfg in AI_FUNCTIONS.items()},
            "key_pools": {
                provider: [{"key": e.get("key", ""), "model": e.get("model", "")} for e in entries]
                for provider, entries in KEY_POOLS.items()
            },
            "al_user_keys": {
                uid: dict(entry) for uid, entry in AL_USER_KEYS.items()
            },
            "music_search_sources": dict(MUSIC_SEARCH_SOURCES),
            "course_images": dict(COURSE_IMAGE_DEFAULTS),
            "tabrik_settings": {
                "emojis": list(DEFAULT_TABRIK_EMOJIS),
                "emoji_delay": TABRIK_EMOJI_DELAY_SEC,
                "revert_minutes": TABRIK_REVERT_MINUTES,
                "audio_file_id": TABRIK_AUDIO_FILE_ID,
            },
        }
        raw = json.dumps(data, ensure_ascii=False)
        return persist_write(
            _RUNTIME_CONFIG_FILENAME, _UPSTASH_KEY, raw,
            commit_message="🔧 /developer: AI sozlamalari/kalitlari yangilandi"
        )

def update_ai_field(prefix: str, field: str, value: str) -> bool:
    """Bitta funksiyaning bitta maydonini (provider/model/api_key/base_url)
    o'zgartiradi va darhol diskka saqlaydi. Muvaffaqiyatli bo'lsa True."""
    if prefix not in AI_FUNCTIONS or field not in _EDITABLE_FIELDS:
        return False
    AI_FUNCTIONS[prefix][field] = value.strip()
    _save_runtime_overrides()
    logger.info(f"[DEVELOPER] {prefix}.{field} o'zgartirildi.")
    return True


def bulk_update_model_by_provider(provider: str, model: str) -> list[str]:
    """Berilgan provider'ga ega BARCHA funksiyalarning MODEL maydonini
    berilgan qiymatga o'zgartiradi. Qaysi funksiyalar o'zgargani (prefikslar
    ro'yxati) qaytariladi."""
    updated = []
    for prefix, cfg in AI_FUNCTIONS.items():
        if cfg.get("provider") == provider:
            cfg["model"] = model.strip()
            updated.append(prefix)
    if updated:
        _save_runtime_overrides()
        logger.info(f"[DEVELOPER] Barcha '{provider}' provider funksiyalari uchun model '{model}' ga o'zgartirildi: {updated}")
    return updated


# ---------- Kalitlar to'plami (KEY_POOLS) bilan ishlash ----------

def add_key_checked(provider: str, key: str, model: str) -> tuple[int, bool]:
    """Kalitni umumiy KEY_POOLS'ga bir marta qo'shib, doimiy saqlanganini bildiradi.

    Bir xil API key qayta yuborilsa dublikat yaratilmaydi; mavjud yozuv modeli
    yangilanadi. `bool` faqat Upstash/Neon/GitHub kabi tashqi backendga yozilganda True.
    """
    if provider not in KEY_POOLS:
        KEY_POOLS[provider] = []
    clean_key = str(key or "").strip()
    clean_model = str(model or "").strip()
    if not clean_key or not clean_model:
        return 0, False
    pool = KEY_POOLS[provider]
    for idx, entry in enumerate(pool, start=1):
        if str(entry.get("key") or "").strip() == clean_key:
            changed = str(entry.get("model") or "").strip() != clean_model
            if changed:
                entry["model"] = clean_model
            saved = _save_runtime_overrides()
            logger.info("[AL] %s kalit KEY_POOLS'da mavjud (#%s); dublikat qo'shilmadi.", provider, idx)
            return idx, bool(saved)
    pool.append({"key": clean_key, "model": clean_model})
    saved = _save_runtime_overrides()
    idx = len(pool)
    logger.info("[AL] %s kalit KEY_POOLS'ga qo'shildi (#%s), durable=%s.", provider, idx, bool(saved))
    return idx, bool(saved)


def add_key(provider: str, key: str, model: str) -> int:
    """Moslik uchun eski API: kalitni umumiy KEY_POOLS'ga qo'shadi, index qaytaradi."""
    idx, _saved = add_key_checked(provider, key, model)
    return idx


def update_key_field(provider: str, index: int, field: str, value: str) -> bool:
    """index — 1-based. field — 'key' yoki 'model'."""
    pool = KEY_POOLS.get(provider, [])
    if not (1 <= index <= len(pool)) or field not in _KEY_FIELDS:
        return False
    pool[index - 1][field] = value.strip()
    _save_runtime_overrides()
    logger.info(f"[DEVELOPER] {provider} kalit #{index} ning {field} maydoni yangilandi.")
    return True


def delete_key(provider: str, index: int) -> bool:
    """index — 1-based. O'chirilgandan keyin qolgan kalitlar avtomatik qayta
    raqamlanadi (masalan #2 o'chsa, eski #3 endi #2 bo'ladi)."""
    pool = KEY_POOLS.get(provider, [])
    if not (1 <= index <= len(pool)):
        return False
    pool.pop(index - 1)
    _save_runtime_overrides()
    logger.info(f"[DEVELOPER] {provider} kalit #{index} o'chirildi.")
    return True


def bulk_update_pool_models(provider: str, scope: str, model: str) -> list[int]:
    """scope: 'all' (barchasi) | 'odd' (toq: 1,3,5...) | 'even' (juft: 2,4,6...).
    Shu provider kalitlar to'plamidagi mos keladigan kalitlarning MODEL
    maydonini yangilaydi. Qaysi tartib raqamlari (1-based) o'zgargani qaytariladi.

    Maqsad: bitta provider ichida 2 xil model o'rnatish — masalan toq
    kalitlarga model A, juft kalitlarga model B — shunda model A pullik/limitga
    o'tib qolsa, model B bilan ishlaydigan kalitlar baribir ishlab turadi."""
    pool = KEY_POOLS.get(provider, [])
    updated = []
    for i, entry in enumerate(pool, start=1):
        if scope == "all" or (scope == "odd" and i % 2 == 1) or (scope == "even" and i % 2 == 0):
            entry["model"] = model.strip()
            updated.append(i)
    if updated:
        _save_runtime_overrides()
        logger.info(f"[DEVELOPER] {provider} — {scope} kalitlar modeli '{model}' ga o'zgartirildi: {updated}")
    return updated


def update_course_image_defaults(**fields) -> dict:
    """Admin standart rasm sozlamalarini (enabled/provider/model/count) yangilaydi
    va doimiy saqlaydi. Qaytaradi: yangi (tozalangan) sozlamalar."""
    COURSE_IMAGE_DEFAULTS.update(sanitize_course_image_settings(fields, COURSE_IMAGE_DEFAULTS))
    _save_runtime_overrides()
    logger.info(f"[DEVELOPER] Kurs ishi rasm standartlari yangilandi: {COURSE_IMAGE_DEFAULTS}")
    return dict(COURSE_IMAGE_DEFAULTS)


_load_runtime_overrides()


# ============================================================
# 💳 TO'LOV TIZIMI — chek orqali to'ldirish sozlamalari
# ============================================================
# To'lov (bank/paynet) rekvizitlari — foydalanuvchiga "chek yuboring"
# bosqichida ko'rsatiladi VA bot chekni tekshirganda shu bilan solishtiradi
# (receipt_check.py). .env orqali sozlanadi (kod ichida haqiqiy hisob
# raqami/ism yozilmagan — bo'sh bo'lsa bot karta/ism tekshiruvini
# o'tkazib yuboradi va to'g'ridan-to'g'ri admin ko'rib chiqishiga tushadi).
PAYMENT_CARD_NUMBER = os.getenv("PAYMENT_CARD_NUMBER", "")
PAYMENT_CARD_HOLDER = os.getenv("PAYMENT_CARD_HOLDER", "")
PAYMENT_RECEIVER_NOTE = os.getenv("PAYMENT_RECEIVER_NOTE", "")

# 🤖 Bot chekni tekshirib (karta raqami + ism + summa) HAMMASI to'g'ri deb
# topsa, to'lov "auto_hold" holatiga o'tadi va admin xabar oladi (tugmalar
# bilan). Admin shu vaqt ICHIDA javob bermasa, bot to'lovni O'ZI qabul
# qiladi (pul darhol emas, aynan shu muddatdan keyin tushadi). Admin istalgan
# vaqt — bu muddatdan OLDIN ham — "Tasdiqlash" bossa, pul DARHOL tushadi.
PAYMENT_AUTO_CONFIRM_SECONDS = int(os.getenv("PAYMENT_AUTO_CONFIRM_SECONDS", str(60 * 60)))  # standart: 1 soat

# 🧾 Chekni AI (vision) o'qiganda shu darajadan PASTROQ ishonchlilik (confidence)
# bo'lsa — bot mos kelsa ham AVTOMATIK QABUL QILMAYDI (to'g'ridan-to'g'ri
# manual_review'ga yuboriladi, chunki AI o'zi ham chekni yaxshi o'qimagan).
PAYMENT_MIN_CONFIDENCE = float(os.getenv("PAYMENT_MIN_CONFIDENCE", "0.6"))

# ============================================================
# 💎 Pro obuna (👤 /my — "Mening kabinetim")
# ============================================================
PRO_SUBSCRIPTION_PRICE_SUM = int(os.getenv("PRO_SUBSCRIPTION_PRICE_SUM", "10000"))
PRO_SUBSCRIPTION_DAYS = int(os.getenv("PRO_SUBSCRIPTION_DAYS", "30"))

# ============================================================
# 🖼 "Mening kabinetim" — foydalanuvchi rasmlari GitHub repo'da shu papka
# ostida saqlanadi: {MENING_KABINETIM_DIR}/{user_id}/rasimlar/{fayl}.
# Bu — persist_read/write uchun ishlatiladigan GITHUB_DATA_DIR'dan ATAYLAB
# ALOHIDA (u yerda bot_data JSON fayllari, bu yerda esa foydalanuvchi
# rasmlari — ikkalasi aralashib ketmasligi uchun).
# ============================================================
MENING_KABINETIM_DIR = os.getenv("MENING_KABINETIM_DIR", "mening_kabinetim").strip().strip("/")


def github_upload_binary(path: str, data: bytes, message: str) -> str | None:
    """GitHub Contents API orqali BINARY faylni (masalan JPEG rasm) repo'ga
    yozadi va muvaffaqiyatli bo'lsa OCHIQ (public) "raw" URL'ini qaytaradi
    — bu URL to'g'ridan-to'g'ri Telegram'ga (`InputMediaPhoto(media=url)`,
    `InlineQueryResultPhoto(photo_url=...)` va h.k.) berilishi mumkin.

    MUHIM: bu `_github_write_file`dan FARQLI — u UTF-8 matn (JSON) uchun,
    bu esa xom BINARY baytlar uchun (base64 orqali, dekodlashsiz). Fayl
    nomi tasodifiy UUID bo'lgani uchun deyarli har doim YANGI fayl bo'ladi,
    lekin xavfsizlik uchun baribir `_github_put_content` orqali (sha
    mavjud bo'lsa yuboriladi, 409 kelsa qayta uriniladi) yoziladi."""
    if not USE_GITHUB:
        return None
    ok = _github_put_content(path, data, message)
    if not ok:
        return None
    return f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/{path}"


def github_list_directory(path: str) -> list[str]:
    """GitHub Contents API orqali papka ichidagi fayllarni sanab, har biri
    uchun OCHIQ "raw" URL qaytaradi (fayl nomi bo'yicha, eng eskisi
    birinchi bo'lib turadigan tartibda). Papka mavjud bo'lmasa (404) yoki
    GitHub sozlanmagan bo'lsa — bo'sh ro'yxat qaytaradi (xato ko'tarilmaydi,
    chaqiruvchi "hali rasm yo'q" deb talqin qilishi kerak)."""
    if not USE_GITHUB:
        return []
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{path}"
    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.get(url, headers=_github_headers(), params={"ref": GITHUB_BRANCH})
            if r.status_code == 404:
                return []
            r.raise_for_status()
            items = r.json()
        if not isinstance(items, list):
            return []
        names = sorted(item["name"] for item in items if item.get("type") == "file")
        return [f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/{path}/{name}" for name in names]
    except Exception as e:
        logger.error(f"❌ GitHub papkasini o'qishda xato ('{path}'): {type(e).__name__}: {e}")
        return []


def github_read_text_file(path: str) -> str | None:
    """`_github_read_file`ga o'xshaydi, lekin GITHUB_DATA_DIR prefiksisiz,
    ISTALGAN to'liq yo'l bilan ishlaydi — foydalanuvchi-maxsus fayllar
    (masalan shaxsiy AI kalitlari, "mening_kabinetim/{user_id}/...")
    uchun. Fayl topilmasa yoki GitHub sozlanmagan bo'lsa — None."""
    if not USE_GITHUB:
        return None
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{path}"
    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.get(url, headers=_github_headers(), params={"ref": GITHUB_BRANCH})
            if r.status_code == 404:
                return None
            r.raise_for_status()
            data = r.json()
        return base64.b64decode(data["content"]).decode("utf-8")
    except Exception as e:
        logger.error(f"❌ GitHub'dan matn fayl o'qishda xato ('{path}'): {type(e).__name__}: {e}")
        return None


def github_write_text_file(path: str, content: str, message: str) -> bool:
    """`github_read_text_file`ning yozish jufti — mavjud faylni yangilaydi
    (kerakli "sha" ni avval o'qib) yoki yangi fayl yaratadi. UTF-8 matn
    sifatida kodlanadi (masalan JSON — foydalanuvchining shaxsiy AI
    kalitlari, "mening_kabinetim/{user_id}/mening_kalitlarim.json").
    409 Conflict kelsa `_github_put_content` avtomatik qayta urinadi."""
    if not USE_GITHUB:
        return False
    return _github_put_content(path, content.encode("utf-8"), message)
