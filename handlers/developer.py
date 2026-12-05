"""
👨‍💻 /developer — FAQAT adminlarga (config.ADMIN_IDS) ko'rinadigan buyruq.

Ikki asosiy bo'lim:
1. Har bir funksiya (Universal chat, Kurs ishi, Tarjima, PDF tahrirlash,
   Qo'llanma, Vision) uchun AI PROVIDER / MODEL / API_KEY / BASE_URL —
   bitta-kalit rejimi (agar shu provider uchun kalitlar to'plami bo'sh bo'lsa
   ishlatiladi).
2. 🔑 AI kalitlari — har bir provider (gemini, groq) uchun BIR NECHTA kalitdan
   iborat to'plam. Biri kunlik/daqiqalik limitga yoki "pullik" holatga
   o'tib qolsa, ai_clients.py avtomatik ravishda navbatdagi kalitga o'tadi.
   Har bir kalitning o'z modeli bor — shu orqali bitta provider ichida 2 xil
   model (masalan toq kalitlarga bittasi, juft kalitlarga boshqasi) qo'yish
   mumkin, model biri pullik bo'lib qolsa ikkinchisi ishlab turadi.
   Shu yerda kalitlarni sinab ko'rish (health-check) funksiyasi ham bor.

O'zgarishlar config.py orqali runtime_ai_config.json fayliga yoziladi,
shuning uchun bot qayta ishga tushganda ham saqlanib qoladi — .env faylni
tahrirlash shart emas.

MUHIM: bu yerda parse_mode="HTML" ishlatiladi, Markdown EMAS. Sabab — API
kalit, model nomi kabi qiymatlar foydalanuvchi tomonidan kiritiladi va ular
"*", "_", "`" kabi Markdown maxsus belgilarini o'z ichiga olishi mumkin
(masalan API kalitni "****" bilan bekitganda). Markdown rejimida bunday
juftlashmagan belgilar "can't find end of the entity" xatosiga olib keladi.
HTML rejimida esa faqat &, <, > belgilarini escape qilish kifoya (_esc()).
"""

import asyncio
import html
import io
import logging
import sys

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup

import time
import github_dev
from telegram.error import BadRequest
from telegram.ext import ContextTypes, ConversationHandler

import ai_clients
import image_clients
import render_api
import render_env_pdf
import render_keepalive
import config
import pro_subscription
import storage
import video_tools
import wallet
from handlers import payment_admin as pay_ui

logger = logging.getLogger(__name__)

DEV_MENU, DEV_WAIT_TEXT, DEV_WAIT_BULK_MODEL, DEV_WAIT_AUDIO, DEV_WAIT_GITHUB, DEV_WAIT_ENVPDF = range(6)

_FIELD_LABELS = {
    "provider": "PROVIDER",
    "model": "MODEL",
    "api_key": "API_KEY",
    "base_url": "BASE_URL",
}

_SCOPE_LABELS = {"all": "barcha", "odd": "toq sondagi", "even": "juft sondagi"}

_STATUS_ICONS = {
    "ok": "✅", "quota": "⏳", "paid": "🚫", "invalid": "❌", "error": "⚠️",
    "no_balance": "💸", "model_not_found": "🔎", "bad_request": "⚠️",
    "moderated": "🛑", "timeout": "⌛️",
}
_STATUS_TEXT = {
    "ok": "ishlayapti",
    "quota": "limit tugagan",
    "paid": "model pullik",
    "invalid": "kalit yaroqsiz",
    "error": "xato",
    "no_balance": "balans tugagan",
    "model_not_found": "model topilmadi",
    "bad_request": "so'rov noto'g'ri",
    "moderated": "moderatsiya blokladi",
    "timeout": "vaqt tugadi",
}


# ============================================================
# Yordamchi funksiyalar
# ============================================================

def _esc(value) -> str:
    """HTML rejimida xavfsiz ko'rsatish uchun &, <, > belgilarini escape qiladi.
    Foydalanuvchi kiritgan HAR QANDAY qiymat (API kalit, model nomi, URL)
    ekranga chiqarilishidan oldin albatta shu orqali o'tishi kerak."""
    return html.escape(str(value), quote=False)


def _is_admin(update: Update) -> bool:
    user = update.effective_user
    return bool(user and user.id in config.ADMIN_IDS)


def _provider_label(provider: str) -> str:
    """Provider uchun /developer da ko'rsatiladigan to'liq, chiroyli nom
    (masalan 'huggingface' -> 'Hugging Face', 'nvidia' -> 'NVIDIA NIM')."""
    return config.PROVIDER_LABELS.get(provider, provider.capitalize())


def _mask_key(value: str) -> str:
    if not value:
        return "❌ o'rnatilmagan"
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}{'*' * (len(value) - 8)}{value[-4:]}"


def _back_keyboard(callback_data: str) -> InlineKeyboardMarkup:
    """Matn yuborishni kutayotgan HAR BIR ekranga qo'shiladigan yagona
    '⬅️ Orqaga' tugmasi. Bosilganda callback sifatida keladi va
    ConversationHandler shu holatda ham CallbackQueryHandler'ni tekshiradi
    (DEV_WAIT_TEXT/DEV_WAIT_BULK_MODEL holatlarida ham "^dev:" ro'yxatdan
    o'tgan), shuning uchun foydalanuvchi matn yozish o'rniga istalgan
    vaqtda bosib chiqib keta oladi — hech qachon "qotib qolmaydi"."""
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Orqaga", callback_data=callback_data)]])


# Telegram bitta xabar uchun 4096 belgilik limit qo'yadi. Developer menyusida
# AI kalitlari ko'payganda aynan shu limitga urilmaslik uchun matnni bir nechta
# xabarga bo'lamiz. 3900 — HTML entity/emoji va Telegram hisoblashidagi kichik
# farqlar uchun xavfsiz zaxira.
_TELEGRAM_MENU_CHUNK_SIZE = 3900
_MENU_OVERFLOW_MESSAGES: dict[tuple[int, int], list[tuple[int, int]]] = {}


def _split_telegram_text(text: str, limit: int = _TELEGRAM_MENU_CHUNK_SIZE) -> list[str]:
    """Matnni imkon qadar satr chegaralarida, limitdan oshirmasdan bo'ladi."""
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for line in text.splitlines(keepends=True):
        line_len = len(line)
        if current and current_len + line_len > limit:
            chunks.append("".join(current).rstrip("\n"))
            current = []
            current_len = 0

        if line_len <= limit:
            current.append(line)
            current_len += line_len
            continue

        # Juda uzun bitta satr bo'lsa, uni ham majburan bo'lamiz.
        start = 0
        while start < len(line):
            piece = line[start:start + limit]
            if current:
                chunks.append("".join(current).rstrip("\n"))
                current = []
                current_len = 0
            chunks.append(piece.rstrip("\n"))
            start += limit

    if current:
        chunks.append("".join(current).rstrip("\n"))

    return [chunk for chunk in chunks if chunk]


async def _delete_menu_overflow(bot, anchor: tuple[int, int]):
    """Oldingi menyu uchun yuborilgan qo'shimcha xabarlarni tozalaydi."""
    overflow = _MENU_OVERFLOW_MESSAGES.pop(anchor, [])
    for chat_id, message_id in overflow:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
        except BadRequest:
            # Xabar allaqachon o'chirilgan yoki Telegramda mavjud emas.
            pass


async def _safe_edit_query(query, text: str, reply_markup=None, parse_mode=None):
    """Menyu xabarini xavfsiz yangilaydi va 4096 limitidan oshsa bo'lib yuboradi."""
    message = query.message
    if not message:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
        return

    chunks = _split_telegram_text(text)
    anchor = (message.chat_id, message.message_id)
    await _delete_menu_overflow(query.get_bot(), anchor)

    try:
        # Asosiy xabar tugmalar bilan qoladi; davomiy qismlar uning reply'lari.
        await query.edit_message_text(
            chunks[0], reply_markup=reply_markup if len(chunks) == 1 else reply_markup,
            parse_mode=parse_mode,
        )
    except BadRequest as e:
        if "message is not modified" not in str(e).lower():
            raise

    if len(chunks) > 1:
        sent_overflow: list[tuple[int, int]] = []
        for chunk in chunks[1:]:
            sent = await message.reply_text(chunk, parse_mode=parse_mode)
            sent_overflow.append((sent.chat_id, sent.message_id))
        _MENU_OVERFLOW_MESSAGES[anchor] = sent_overflow


async def _safe_edit_bot(bot, chat_id, message_id, text: str, reply_markup=None, parse_mode=None):
    """_edit_menu() uchun xuddi shu limitdan himoyalangan yangilash."""
    chunks = _split_telegram_text(text)
    anchor = (chat_id, message_id)
    await _delete_menu_overflow(bot, anchor)

    try:
        await bot.edit_message_text(
            chat_id=chat_id, message_id=message_id, text=chunks[0],
            reply_markup=reply_markup, parse_mode=parse_mode,
        )
    except BadRequest as e:
        if "message is not modified" not in str(e).lower():
            raise

    if len(chunks) > 1:
        sent_overflow: list[tuple[int, int]] = []
        for chunk in chunks[1:]:
            sent = await bot.send_message(chat_id=chat_id, text=chunk, parse_mode=parse_mode)
            sent_overflow.append((sent.chat_id, sent.message_id))
        _MENU_OVERFLOW_MESSAGES[anchor] = sent_overflow


async def _edit_menu(context: ContextTypes.DEFAULT_TYPE, text: str, keyboard: InlineKeyboardMarkup):
    """Saqlangan developer menyu xabarini yangilaydi.

    Conversation tiklangan yoki callback xabari boshqa oqimdan kelgan bo'lsa,
    ``dev_msg`` yo'qolgan bo'lishi mumkin. Bunday holatda KeyError bilan
    yiqilmaslik uchun caller tomonidan o'rnatilgan fallback xabar ishlatiladi.
    """
    dev_msg = context.user_data.get("dev_msg")
    if not dev_msg:
        raise RuntimeError("Developer menyu xabari topilmadi. /developer menyusini qayta oching.")
    chat_id, message_id = dev_msg
    await _safe_edit_bot(context.bot, chat_id, message_id, text, reply_markup=keyboard, parse_mode="HTML")


# ============================================================
# Asosiy menyu
# ============================================================

def _persistence_status_line() -> str:
    if config.USE_UPSTASH:
        return "💾 Doimiy saqlash: ✅ Upstash Redis (deployda yo'qolmaydi)"
    if config.USE_NEON:
        return "💾 Doimiy saqlash: ✅ Neon (Postgres) (deployda yo'qolmaydi)"
    if config.USE_GITHUB:
        return f"💾 Doimiy saqlash: ✅ GitHub repo ({_esc(config.GITHUB_REPO)}, avto-commit)"
    return (
        "💾 Doimiy saqlash: ⚠️ SOZLANMAGAN — o'zgarishlar faqat MAHALLIY faylda, "
        "qayta deployda YO'QOLADI! (DATABASE_URL, Upstash yoki GITHUB_TOKEN/GITHUB_REPO sozlang)"
    )


def _main_menu_text() -> str:
    return (
        "🔧 <b>Developer — AI sozlamalari</b>\n\n"
        f"{_persistence_status_line()}\n\n"
        "AI sozlamalari, moliya va diagnostika ixcham bo'limlarga ajratilgan.\n\n"
        "Bo'limni tanlang:"
    )


def _main_menu_keyboard() -> InlineKeyboardMarkup:
    """Ixcham /developer bosh menyusi: murakkab sozlamalar bo'limlarga ajratilgan."""
    rows = [
        [InlineKeyboardButton("🔑 Kalitlar", callback_data="dev:kalitlar"),
         InlineKeyboardButton("💰 Moliya", callback_data="dev:moliya")],
        [InlineKeyboardButton("🎵 Qo'shiq qidirish", callback_data="dev:music"),
         InlineKeyboardButton("💎 Pro / Tabrik", callback_data="dev:pt")],
        [InlineKeyboardButton("📊 Statistika", callback_data="dev:stats"),
         InlineKeyboardButton("🧪 Testlarni sinash", callback_data="dev:tests"),
         InlineKeyboardButton("📝 Testlar bazasi", callback_data="dev:managed_tests")],
        [InlineKeyboardButton("☁️ RENDER", callback_data="dev:render"),
         InlineKeyboardButton("☁️ GitHub", callback_data="dev:github")],
        [InlineKeyboardButton("🔍 Inline jurnali", callback_data="dev:inlinelog:all"),
         InlineKeyboardButton("📢 Reklama", callback_data="dev:ads")],
        [InlineKeyboardButton("👥 Guruh", callback_data="dev:grp")],
        [InlineKeyboardButton("❌ Yopish", callback_data="dev:close")],
    ]
    return InlineKeyboardMarkup(rows)


# ============================================================
# 🔑 Kalitlar bo'limi — AI funksiyalari + API kalitlar + modellar
# ============================================================

def _kalitlar_menu_text() -> str:
    return (
        "🔑 <b>Kalitlar va AI sozlamalari</b>\n\n"
        "AI funksiyalari, API kalitlari va barcha modellar shu bo'limda boshqariladi.\n\n"
        "Kerakli funksiyani tanlang:"
    )


def _kalitlar_menu_keyboard() -> InlineKeyboardMarkup:
    items = list(config.AI_FUNCTION_LABELS.items())
    rows = []
    for i in range(0, len(items), 2):
        rows.append([
            InlineKeyboardButton(label, callback_data=f"dev:func:{prefix}")
            for prefix, label in items[i:i + 2]
        ])
    rows += [
        [InlineKeyboardButton("🔑 AI kalitlari", callback_data="dev:keys"),
         InlineKeyboardButton("➕ Barcha modellar", callback_data="dev:bulk")],
        [InlineKeyboardButton("🖼 Kurs ishi rasmlari", callback_data="dev:cwimg")],
        [InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:menu")],
    ]
    return InlineKeyboardMarkup(rows)


def _moliya_menu_text() -> str:
    return (
        "💰 <b>Moliya</b>\n\n"
        "Pro obunalar, to'lovlar, balanslar va narxlarni shu yerdan boshqaring."
    )


def _moliya_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎁 Sovg'a", callback_data="dev:gift"),
         InlineKeyboardButton("👥 Foydalanuvchilar", callback_data="dev:users:0")],
        [InlineKeyboardButton("💎 Pro obunalar", callback_data="dev:prosub")],
        [InlineKeyboardButton("💳 To'lovlar", callback_data="dev:pay")],
        [InlineKeyboardButton("💰 Balanslar", callback_data="dev:paybal")],
        [InlineKeyboardButton("📈 Moliyaviy statistika", callback_data="dev:finstats")],
        [InlineKeyboardButton("⚙️ Funksiya narxlari", callback_data="dev:payprice")],
        [InlineKeyboardButton("💳 To'lov sozlamalari", callback_data="dev:paysettings")],
        [InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:menu")],
    ])


# ============================================================
# 🧪 Loyiha testlarini Telegram orqali ishga tushirish
# ============================================================

async def _run_project_tests() -> str:
    """tests/ dagi har bir test modulini mustaqil subprocess'da ishga tushiradi.

    Har bir modul alohida jarayon bo'lgani uchun bitta osilib qolgan test
    qolgan testlarni bloklamaydi. Timeout va traceback Telegram'da ko'rsatiladi
    va Render logiga ham yoziladi.
    """
    import concurrent.futures
    import os
    import signal
    import subprocess
    import tempfile
    import time

    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tests_dir = os.path.join(project_root, "tests")
    test_files = sorted(
        f for f in os.listdir(tests_dir)
        if f.startswith("test_") and f.endswith(".py")
    )
    timeout_sec = 30

    def run_one(filename: str) -> dict:
        module = f"tests.{filename[:-3]}"
        started = time.monotonic()
        tmp_path = None
        proc = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix="student_ai_test_", suffix=".log")
            os.close(fd)
            with open(tmp_path, "w", encoding="utf-8") as out:
                proc = subprocess.Popen(
                    [sys.executable, "-m", "unittest", module, "-v"],
                    cwd=project_root,
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    text=True,
                    start_new_session=True,
                )
                try:
                    proc.wait(timeout=timeout_sec)
                    timed_out = False
                except subprocess.TimeoutExpired:
                    timed_out = True
                    # Test ichida daemon bo'lmagan child process qolsa ham
                    # process group birgalikda tugatiladi.
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait(timeout=5)

            with open(tmp_path, "r", encoding="utf-8", errors="replace") as f:
                output = f.read()
            elapsed = time.monotonic() - started

            if timed_out:
                status = "TIMEOUT"
                detail = (
                    f"Test {timeout_sec} soniyada tugamadi. "
                    "Ehtimol osilib qolgan test, uzoq kutish yoki tashqi resursga bog'liqlik bor."
                )
            elif proc.returncode == 0:
                status = "OK"
                detail = "Barcha testlar muvaffaqiyatli o'tdi."
            else:
                status = "FAIL"
                detail = "Kamida bitta test ishlamadi. Quyida unittest traceback/sababi bor."

            logger.info(
                "🧪 TEST_RESULT file=%s status=%s returncode=%s elapsed=%.2fs\\n%s",
                filename, status, proc.returncode, elapsed, output[-12000:],
            )
            return {
                "file": filename, "status": status, "returncode": proc.returncode,
                "elapsed": elapsed, "detail": detail, "output": output,
            }
        except Exception as exc:
            logger.error("🧪 TEST_RESULT file=%s status=RUNNER_ERROR: %s", filename, exc, exc_info=True)
            return {
                "file": filename, "status": "RUNNER_ERROR", "returncode": None,
                "elapsed": time.monotonic() - started,
                "detail": f"{type(exc).__name__}: {exc}", "output": "",
            }
        finally:
            if tmp_path:
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    logger.info(
        "🧪 TEST_RUN_START root=%s files=%d timeout_per_file=%ss",
        project_root, len(test_files), timeout_sec,
    )

    # Testlar mustaqil jarayonlarda parallel ishlaydi: bitta modul timeout
    # bo'lsa ham qolganlari natijasini tezda olish mumkin.
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(5, max(1, len(test_files)))) as pool:
        results = await asyncio.gather(
            *(asyncio.to_thread(run_one, filename) for filename in test_files)
        )

    ok = [r for r in results if r["status"] == "OK"]
    bad = [r for r in results if r["status"] != "OK"]
    lines = [
        "🧪 <b>LOYIHA TESTLARI</b>",
        "",
        f"📁 tests/: <b>{len(test_files)}</b> ta modul",
        f"✅ Muvaffaqiyatli: <b>{len(ok)}</b>",
        f"❌ Muammo: <b>{len(bad)}</b>",
        "",
    ]
    for r in results:
        icon = "✅" if r["status"] == "OK" else ("⏱" if r["status"] == "TIMEOUT" else "❌")
        lines.append(
            f"{icon} <code>{_esc(r['file'])}</code> — <b>{r['status']}</b> "
            f"({r['elapsed']:.1f}s)"
        )

    if bad:
        lines.append("\n<b>Muammo tafsilotlari:</b>")
        for r in bad:
            lines.append(
                f"\n❌ <b>{_esc(r['file'])}</b>\n"
                f"{_esc(r['detail'])}\n"
                f"<pre>{_esc((r['output'] or 'Chiqish mavjud emas')[-1200:])}</pre>"
            )
    else:
        lines.append("\n🎉 <b>tests/ papkasidagi barcha modullar muvaffaqiyatli ishladi.</b>")

    report = "\n".join(lines)
    if len(report) > 3900:
        report = report[:3900] + "\n\n<i>… Tafsilotlar Render logida to'liq saqlangan.</i>"

    logger.info(
        "🧪 TEST_RUN_FINISH total=%d ok=%d bad=%d",
        len(results), len(ok), len(bad),
    )
    return report


# ============================================================
# Funksiya sozlamalari (bitta-kalit rejimi)
# ============================================================

def _func_menu_text(prefix: str) -> str:
    cfg = config.AI_FUNCTIONS[prefix]
    label = _esc(config.AI_FUNCTION_LABELS[prefix])
    base_url = _esc(cfg.get("base_url") or "(bo'sh — standart ishlatiladi)")
    provider = _esc(cfg.get("provider") or "—")
    model = _esc(cfg.get("model") or "—")
    api_key = _esc(_mask_key(cfg.get("api_key", "")))
    pool_note = ""
    if config.KEY_POOLS.get(cfg.get("provider", ""), []):
        pool_note = (
            f"\n\n⚠️ <i>{provider} uchun kalitlar to'plami mavjud — bu funksiya "
            "shu to'plamdagi kalitlarni ustuvor ishlatadi, quyidagi API_KEY "
            "e'tiborga olinmaydi (🔑 AI kalitlari bo'limiga qarang).</i>"
        )
    return (
        f"{label} — AI sozlamalari\n\n"
        f"PROVIDER: <code>{provider}</code>\n"
        f"MODEL: <code>{model}</code>\n"
        f"API_KEY: <code>{api_key}</code>\n"
        f"BASE_URL: <code>{base_url}</code>"
        f"{pool_note}\n\n"
        "O'zgartirish uchun maydonni tanlang:"
    )


def _func_menu_keyboard(prefix: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✏️ PROVIDER", callback_data=f"dev:editprov:{prefix}"),
            InlineKeyboardButton("✏️ MODEL", callback_data=f"dev:edit:{prefix}:model"),
        ],
        [
            InlineKeyboardButton("✏️ API_KEY", callback_data=f"dev:edit:{prefix}:api_key"),
            InlineKeyboardButton("✏️ BASE_URL", callback_data=f"dev:edit:{prefix}:base_url"),
        ],
        [InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:kalitlar")],
    ])


def _provider_choice_keyboard(back_callback: str, choose_prefix: str) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(_provider_label(p), callback_data=f"{choose_prefix}:{p}")
        for p in config.SUPPORTED_PROVIDERS
    ]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton("⬅️ Orqaga", callback_data=back_callback)])
    return InlineKeyboardMarkup(rows)


# ============================================================
# 🔑 AI kalitlari (kalitlar to'plami)
# ============================================================

def _keys_menu_text() -> str:
    lines = [
        "🔑 <b>AI kalitlari</b>\n",
        "ℹ️ Bu yerdagi provider kalitlari faqat bot funksiyalari uchun. AL YORDAMCHI ulardan foydalanmaydi.\n"
        "🤖 AL YORDAMCHI kalitlari alohida saqlanadi va egasining Telegram ID raqamiga bog‘langan:\n",
    ]
    al_entries = getattr(config, "AL_USER_KEYS", {})
    if al_entries:
        for owner_id, entry in sorted(al_entries.items(), key=lambda item: str(item[0])):
            masked = _esc(_mask_key(entry.get("key", "")))
            provider_label = _esc(_provider_label(entry.get("provider", "")))
            model = _esc(entry.get("model") or "model tanlanmagan")
            lines.append(f"  • Egasi <code>{_esc(owner_id)}</code> — {provider_label}: <code>{masked}</code> — <code>{model}</code>")
    else:
        lines.append("  <i>(hali AL Yordamchi uchun shaxsiy kalit kiritilmagan)</i>")
    lines.append("")
    for provider in config.ALL_KEY_PROVIDERS:
        pool = config.KEY_POOLS.get(provider, [])
        lines.append(f"<b>{_esc(_provider_label(provider))} kalitlar:</b>")
        if not pool:
            lines.append("  <i>(hali kalit qo'shilmagan)</i>")
        else:
            for i, entry in enumerate(pool, start=1):
                model = _esc(entry.get("model") or "—")
                key_shown = _esc(_mask_key(entry.get("key", "")))
                lines.append(f"  {i}. <code>{key_shown}</code> — <code>{model}</code>")
        lines.append("")
    lines.append("Tahrirlash uchun pastdagi tugmalardan kalitni tanlang:")
    return "\n".join(lines)


def _keys_menu_keyboard() -> InlineKeyboardMarkup:
    rows = []
    for provider in config.ALL_KEY_PROVIDERS:
        pool = config.KEY_POOLS.get(provider, [])
        btns = [
            InlineKeyboardButton(f"{_provider_label(provider)} {i}", callback_data=f"dev:keyview:{provider}:{i}")
            for i in range(1, len(pool) + 1)
        ]
        for j in range(0, len(btns), 3):
            rows.append(btns[j:j + 3])
    rows.append([InlineKeyboardButton("➕ Yangi kalit qo'shish", callback_data="dev:keyadd")])
    rows.append([InlineKeyboardButton("🔀 Modellarni o'zgartirish", callback_data="dev:keybulk")])
    rows.append([InlineKeyboardButton("🩺 Kalitlarni tekshirish", callback_data="dev:keycheck")])
    rows.append([InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:kalitlar")])
    return InlineKeyboardMarkup(rows)


def _key_view_text(provider: str, index: int) -> str:
    pool = config.KEY_POOLS.get(provider, [])
    if not (1 <= index <= len(pool)):
        return "⚠️ Bu kalit topilmadi (o'chirilgan bo'lishi mumkin)."
    entry = pool[index - 1]
    model = entry.get("model") or "—"
    extra = ""
    if provider in config.IMAGE_PROVIDERS:
        extra = f" ({_esc(image_clients.model_label(provider, model))})\n🎨 <i>Rasm yaratish provayderi</i>"
    return (
        f"🔑 <b>{_esc(_provider_label(provider))} — Kalit #{index}</b>\n\n"
        f"Kalit: <code>{_esc(_mask_key(entry.get('key', '')))}</code>\n"
        f"Model: <code>{_esc(model)}</code>{extra}"
    )


def _key_view_keyboard(provider: str, index: int) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("🔁 Kalitni almashtirish", callback_data=f"dev:keyrepl:{provider}:{index}")],
        [InlineKeyboardButton("✏️ Modelni o'zgartirish", callback_data=f"dev:keymodel:{provider}:{index}")],
        [InlineKeyboardButton("🩺 Shu kalitni tekshirish", callback_data=f"dev:keycheck1:{provider}:{index}")],
    ]
    if provider in config.IMAGE_PROVIDERS:
        rows.append([InlineKeyboardButton("🧪 Test rasm yaratish (pullik)", callback_data=f"dev:keyimgtest:{provider}:{index}")])
    rows += [
        [InlineKeyboardButton("🗑 O'chirish", callback_data=f"dev:keydel:{provider}:{index}")],
        [InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:keys")],
    ]
    return InlineKeyboardMarkup(rows)


# ---------- 🎨 Rasm provayderlari: model tanlash (ro'yxatdan YOKI qo'lda) ----------

def _img_model_picker_text(provider: str, intro: str) -> str:
    lines = [intro, "", f"<b>{_esc(_provider_label(provider))} — mavjud modellar:</b>"]
    for m in image_clients.models_for(provider):
        price = f" — ~{m['credits']:g} kredit" if m.get("credits") is not None else ""
        lines.append(f"• <code>{_esc(m['id'])}</code> ({_esc(m['label'])}){price}")
    if provider == "bfl":
        lines.append("\nℹ️ FLUX.1 [schnell] BFL rasmiy API'sida mavjud emas (faqat ochiq vaznlar). "
                     "Narxlar: bfl.ai/pricing")
    else:
        lines.append("\nℹ️ Narxlar taxminiy (1 kredit = $0.01) va o'zgarishi mumkin.")
    lines.append("\nRo'yxatdan tanlang yoki \"✍️ Qo'lda kiritish\" ni bosing.")
    return "\n".join(lines)


def _img_model_picker_keyboard(provider: str, pick_prefix: str, manual_cb: str, back_cb: str) -> InlineKeyboardMarkup:
    rows = []
    for i, m in enumerate(image_clients.models_for(provider)):
        rows.append([InlineKeyboardButton(m["label"], callback_data=f"{pick_prefix}:{i}")])
    rows.append([InlineKeyboardButton("✍️ Qo'lda kiritish", callback_data=manual_cb)])
    rows.append([InlineKeyboardButton("⬅️ Orqaga", callback_data=back_cb)])
    return InlineKeyboardMarkup(rows)


def _img_model_by_index(provider: str, i: int) -> str:
    models = image_clients.models_for(provider)
    return models[i]["id"] if 0 <= i < len(models) else ""


# ---------- 🖼 Kurs ishi rasmlari — administrator standart sozlamalari ----------

def _cwimg_keys_summary() -> str:
    parts = []
    for p in config.IMAGE_PROVIDERS:
        n = len([e for e in config.KEY_POOLS.get(p, []) if e.get("key")])
        parts.append(f"{_esc(_provider_label(p))}: {n} ta kalit")
    return " | ".join(parts)


def _cwimg_menu_text() -> str:
    d = config.COURSE_IMAGE_DEFAULTS
    prov = "Avtomatik" if d["provider"] == "auto" else _provider_label(d["provider"])
    if d["provider"] == "auto":
        model = "har provayderning standart modeli"
    else:
        model = d["model"] or f"standart ({config.DEFAULT_MODEL_BY_PROVIDER.get(d['provider'], '—')})"
    return (
        "🖼 <b>Kurs ishi rasmlari — standart sozlamalar</b>\n\n"
        "Foydalanuvchi kurs ishi yaratishda rasm sozlamasini tanlamasa, shular ishlaydi.\n\n"
        f"Rasmlar: <b>{'✅ YOQILGAN' if d['enabled'] else '⛔️ O‘CHIRILGAN'}</b>\n"
        f"Provayder: <b>{_esc(prov)}</b>\n"
        f"Model: <code>{_esc(model)}</code>\n"
        f"Rasm soni: <b>{d['count']}</b> (diagramma + AI illyustratsiya, 1–5)\n\n"
        f"🔑 {_cwimg_keys_summary()}\n"
        "ℹ️ Diagrammalar (blok-sxema, arxitektura, statistik diagramma) kalitsiz, "
        "aniq ma'lumotdan chiziladi; AI generator faqat illyustratsiya uchun."
    )


def _cwimg_menu_keyboard() -> InlineKeyboardMarkup:
    d = config.COURSE_IMAGE_DEFAULTS
    def mark(cond, text):
        return ("✅ " if cond else "") + text
    rows = [
        [InlineKeyboardButton("⛔️ O'chirish" if d["enabled"] else "✅ Yoqish", callback_data="dev:cwimgtoggle")],
        [InlineKeyboardButton(mark(d["provider"] == "auto", "Avtomatik"), callback_data="dev:cwimgprov:auto"),
         InlineKeyboardButton(mark(d["provider"] == "bfl", "BFL"), callback_data="dev:cwimgprov:bfl"),
         InlineKeyboardButton(mark(d["provider"] == "stability", "Stability"), callback_data="dev:cwimgprov:stability")],
    ]
    if d["provider"] != "auto":
        rows.append([InlineKeyboardButton("🧩 Modelni tanlash", callback_data="dev:cwimgmodelmenu")])
    rows.append([InlineKeyboardButton(mark(d["count"] == n, str(n)), callback_data=f"dev:cwimgcount:{n}") for n in range(1, 6)])
    rows.append([InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:kalitlar")])
    return InlineKeyboardMarkup(rows)


def _keyadd_text() -> str:
    links = "\n".join(
        f"🔹 {_esc(_provider_label(p))}: {_esc(config.PROVIDER_KEY_LINKS.get(p, ''))}"
        for p in config.ALL_KEY_PROVIDERS
    )
    return (
        "➕ <b>Yangi kalit qo'shish</b>\n\n"
        "Bepul API kalit olish uchun havolalar:\n"
        f"{links}\n\n"
        "Qaysi AI turi uchun kalit qo'shmoqchisiz?"
    )


def _keyadd_keyboard() -> InlineKeyboardMarkup:
    buttons = [InlineKeyboardButton(_provider_label(p), callback_data=f"dev:keyaddprov:{p}") for p in config.ALL_KEY_PROVIDERS]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:keys")])
    return InlineKeyboardMarkup(rows)


def _keybulk_keyboard() -> InlineKeyboardMarkup:
    buttons = [InlineKeyboardButton(_provider_label(p), callback_data=f"dev:keybulkprov:{p}") for p in config.ALL_KEY_PROVIDERS]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:keys")])
    return InlineKeyboardMarkup(rows)


def _keybulk_scope_keyboard(provider: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Barchasi", callback_data=f"dev:keybulkscope:{provider}:all")],
        [InlineKeyboardButton("Toq (1, 3, 5...)", callback_data=f"dev:keybulkscope:{provider}:odd")],
        [InlineKeyboardButton("Juft (2, 4, 6...)", callback_data=f"dev:keybulkscope:{provider}:even")],
        [InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:keybulk")],
    ])


def _stats_text() -> str:
    stats = storage.get_stats()
    lines = [
        "📊 <b>Statistika</b>\n",
        f"👥 Jami noyob foydalanuvchilar: <b>{stats['total_users']}</b>",
        f"🔢 Jami muvaffaqiyatli so'rovlar: <b>{stats['total_events']}</b>\n",
        "<b>Funksiya bo'yicha (jami / noyob foydalanuvchi / bugun):</b>",
    ]
    for label, total, unique, today in stats["per_function"]:
        if total == 0:
            lines.append(f"  <i>{_esc(label)} — hali ishlatilmagan</i>")
        else:
            lines.append(f"  {_esc(label)}: {total} / {unique} / {today}")
    return "\n".join(lines)


def _stats_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Yangilash", callback_data="dev:stats")],
        [InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:menu")],
    ])


# ============================================================
# 🔍 Inline jurnali (@Student_ai_uz_bot ...) — bot GURUHGA A'ZO
# BO'LMASDAN yoki SHAXSIY chatda "@Bot savol/buyruq" deb ishlatilganda
# (Telegram inline rejimi) qayd etilgan yozuvlar. Qarang:
# handlers/inline_query.py -> storage.record_inline_log().
# ============================================================

_INLINE_LOG_STATUS_LABEL = {
    "ok": "✅ ishladi",
    "error": "❌ ishlamadi",
    "redirect": "↪️ shaxsiy chatga yo'naltirildi",
    "instruction": "⚠️ buyruq to'liq emas edi",
}


def _inline_log_text(status_filter: str | None) -> str:
    entries = storage.get_inline_logs(limit=15, status_filter=status_filter)

    title_suffix = {
        None: "so'nggi 15 ta yozuv",
        "error": "faqat ishlamaganlar (so'nggi 15 ta)",
    }.get(status_filter, f"faqat: {status_filter}")

    lines = [
        f"🔍 <b>Inline jurnali</b> ({_esc(title_suffix)})\n",
        "<i>Foydalanuvchilar botni guruhga a'zo qilmasdan yoki shaxsiy "
        "chatda \"@Student_ai_uz_bot savol/buyruq\" deb ishlatganda shu "
        "yerda qayd etiladi.</i>\n",
    ]

    if not entries:
        lines.append("<i>Hozircha yozuv yo'q.</i>")
        return "\n".join(lines)

    for e in entries:
        ts = (e.get("ts") or "")[:16].replace("T", " ")
        who = _esc(e.get("username") or "") or f"id:{e.get('user_id')}"
        q = _esc((e.get("query") or "")[:120])
        status_label = _INLINE_LOG_STATUS_LABEL.get(e.get("status"), e.get("status") or "?")
        line = f"🕐 {ts} | 👤 {who}\n❓ {q}\n{status_label}"
        detail = e.get("detail")
        if detail:
            line += f"\n   ↳ sabab: {_esc(detail[:150])}"
        lines.append(line)

    result = "\n\n".join(lines[:2]) + "\n\n" + "\n\n".join(lines[2:])
    if len(result) > 3900:
        result = result[:3900] + "\n\n<i>… (qolganlari qisqartirildi)</i>"
    return result


def _inline_log_keyboard(status_filter: str | None) -> InlineKeyboardMarkup:
    all_cb = "dev:inlinelog:all"
    err_cb = "dev:inlinelog:error"
    rows = [
        [
            InlineKeyboardButton(
                ("• " if status_filter is None else "") + "📋 Barchasi",
                callback_data=all_cb,
            ),
            InlineKeyboardButton(
                ("• " if status_filter == "error" else "") + "❌ Faqat ishlamaganlar",
                callback_data=err_cb,
            ),
        ],
        [InlineKeyboardButton("🔄 Yangilash", callback_data=f"dev:inlinelog:{status_filter or 'all'}")],
        [InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:menu")],
    ]
    return InlineKeyboardMarkup(rows)


# ============================================================
# 💎 /pro + /tabrik umumiy sozlamalari
# ============================================================

def _pt_text() -> str:
    st = config.get_tabrik_settings()
    audio = "✅ o'rnatilgan" if st["audio_file_id"] else "❌ o'rnatilmagan"
    emojis = " ".join(st["emojis"])
    return (
        "💎 <b>Pro / Tabrik sozlamalari</b>\n\n"
        f"🎵 Qo'shiq: {audio}\n"
        f"😀 Emojilar: {_esc(emojis)}\n"
        f"⏱ Emoji soniyasi: <b>{st['emoji_delay']} soniya</b>\n"
        f"↩️ Matn qaytish daqiqasi: <b>{st['revert_minutes']} daqiqa</b>\n\n"
        "Bu sozlamalarning barchasi <b>/tabrik</b> va <b>/pro</b> uchun bir xil ishlaydi."
    )

def _pt_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎵 Qo'shiq yuklash", callback_data="dev:ptsong")],
        [InlineKeyboardButton("😀 Emoji tanlash", callback_data="dev:ptemoji")],
        [InlineKeyboardButton("⏱ Emoji soniyasi", callback_data="dev:ptdelay")],
        [InlineKeyboardButton("↩️ Matn qaytish daqiqasi", callback_data="dev:ptrevert")],
        [InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:menu")],
    ])

def _pt_choice_keyboard(kind: str, values: list[int], back="dev:pt") -> InlineKeyboardMarkup:
    rows = []
    for i in range(0, len(values), 3):
        rows.append([InlineKeyboardButton(str(v), callback_data=f"dev:{kind}:{v}") for v in values[i:i+3]])
    rows.append([InlineKeyboardButton("⬅️ Orqaga", callback_data=back)])
    return InlineKeyboardMarkup(rows)

# ============================================================
# 💎 Pro obunalar (kutilayotgan so'rovlar ro'yxati)
# ============================================================

def _prosub_menu_text() -> str:
    pending = pro_subscription.get_pending_requests()
    lines = [
        "💎 <b>Pro obuna so'rovlari</b>\n",
        f"💰 Narx: {config.PRO_SUBSCRIPTION_PRICE_SUM:,} so'm / {config.PRO_SUBSCRIPTION_DAYS} kun".replace(",", " "),
        f"💳 Karta: <code>{_esc(config.PAYMENT_CARD_NUMBER or '(sozlanmagan)')}</code>\n",
    ]
    if not pending:
        lines.append("<i>Hozircha kutilayotgan so'rov yo'q.</i>")
    else:
        lines.append(f"<b>Kutilayotgan so'rovlar ({len(pending)}):</b>")
        for req in pending:
            lines.append(f"  • user_id=<code>{req['user_id']}</code> — req_id=<code>{req['req_id']}</code>")
        lines.append("\nHar birini tasdiqlash/rad etish uchun pastdagi tugmalardan foydalaning:")
    return "\n".join(lines)


def _prosub_menu_keyboard() -> InlineKeyboardMarkup:
    pending = pro_subscription.get_pending_requests()
    rows = []
    for req in pending[:15]:  # bitta xabarga sig'ishi uchun cheklov
        rows.append([
            InlineKeyboardButton(f"✅ {req['user_id']}", callback_data=f"prosub:approve:{req['req_id']}"),
            InlineKeyboardButton(f"❌ {req['user_id']}", callback_data=f"prosub:reject:{req['req_id']}"),
        ])
    rows.append([InlineKeyboardButton("🔄 Yangilash", callback_data="dev:prosub")])
    rows.append([InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:moliya")])
    return InlineKeyboardMarkup(rows)


async def _run_key_check() -> str:
    """Barcha provider'lardagi BARCHA kalitlarni parallel sinaydi va
    natijalarni HTML matn shaklida qaytaradi. Har bir kalitning natijasi
    (va ishlamasa — sababi) render logiga ham yoziladi, shuning uchun
    keyinchalik Render dashboard > Logs bo'limidan qaysi kalit nima uchun
    ishlamayotganini ko'rish mumkin."""
    logger.info("🩺 Kalitlarni tekshirish boshlandi (/developer > AI kalitlari > Tekshirish)...")
    tasks, meta = [], []
    for provider in config.ALL_KEY_PROVIDERS:
        for i, entry in enumerate(config.KEY_POOLS.get(provider, []), start=1):
            key, model = entry.get("key", ""), entry.get("model", "")
            if key and model:
                tasks.append(ai_clients.test_key(provider, key, model, index=i))
                meta.append((provider, i, model, True))
            else:
                meta.append((provider, i, model, False))

    results = await asyncio.gather(*tasks) if tasks else []
    result_iter = iter(results)

    by_provider: dict[str, list] = {p: [] for p in config.ALL_KEY_PROVIDERS}
    ok_count, fail_count = 0, 0
    for provider, i, model, has_data in meta:
        if has_data:
            status, detail = next(result_iter)
        else:
            status, detail = "invalid", "Kalit yoki model kiritilmagan."
        if status == "ok":
            ok_count += 1
        else:
            fail_count += 1
        by_provider[provider].append((i, status, model, detail))

    logger.info(f"🩺 Kalitlarni tekshirish tugadi: {ok_count} ishlayapti, {fail_count} ishlamayapti.")

    lines = ["🩺 <b>Kalitlar holati</b>\n"]
    any_key = False
    for provider in config.ALL_KEY_PROVIDERS:
        items = by_provider[provider]
        lines.append(f"<b>{_esc(_provider_label(provider))}:</b>")
        if not items:
            lines.append("  <i>(kalit yo'q)</i>")
        else:
            any_key = True
            for i, status, model, detail in items:
                icon = _STATUS_ICONS.get(status, "⚠️")
                text = _STATUS_TEXT.get(status, status)
                line = f"  {i}. {icon} {text} (<code>{_esc(model)}</code>)"
                if detail:  # xato sababi YOKI (rasm provayderlari uchun) balans matni
                    line += f"\n     <i>{_esc(detail)}</i>"
                lines.append(line)
        lines.append("")
    if not any_key:
        lines.append("Hali birorta ham kalit qo'shilmagan.")
    return "\n".join(lines)


# ============================================================
# 🎵 Qo'shiq qidirish — manbalarni YOQISH/O'CHIRISH + Tekshirish
# ============================================================

_MUSIC_CHECK_STATUS = {
    "ok": "🟢 Ishlayapti",
    "partial": "🟡 Qisman ishlayapti",
    "error": "🔴 Ishlamayapti",
    "off": "⚪️ O'chirilgan",
}


def _music_status_label(source_id: str) -> str:
    return "🟢 YOQILGAN" if config.is_music_source_enabled(source_id) else "🔴 O'CHIRILGAN"


def _music_menu_text() -> str:
    lines = ["🎵 <b>Qo'shiq qidirish sozlamalari</b>\n"]
    for sid in config.MUSIC_SEARCH_SOURCE_IDS:
        label = _esc(config.MUSIC_SEARCH_SOURCE_LABELS[sid])
        lines.append(f"{label}: {_music_status_label(sid)}")
    if config.is_music_source_enabled("telegram") and not config.TG_SEARCH_ENABLED:
        lines.append(
            "\n⚠️ <i>Telegram manbasi bu yerda YOQILGAN, lekin TG_API_ID/"
            "TG_API_HASH/TG_SESSION/TG_SEARCH_CHANNELS to'liq sozlanmagan — "
            "shu sabab amalda ishlamaydi ('🔍 Tekshirish' orqali aniq "
            "sababni ko'rishingiz mumkin).</i>"
        )
    lines.append("\nManbani yoqish/o'chirish uchun tugmani bosing:")
    return "\n".join(lines)


def _music_menu_keyboard() -> InlineKeyboardMarkup:
    rows = []
    for sid in config.MUSIC_SEARCH_SOURCE_IDS:
        label = config.MUSIC_SEARCH_SOURCE_LABELS[sid]
        state = "🟢 ON" if config.is_music_source_enabled(sid) else "🔴 OFF"
        rows.append([InlineKeyboardButton(f"{label}: {state}", callback_data=f"dev:musictoggle:{sid}")])
    rows.append([InlineKeyboardButton("🔍 Tekshirish", callback_data="dev:musiccheck")])
    rows.append([InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:menu")])
    return InlineKeyboardMarkup(rows)


def _music_check_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Qayta tekshirish", callback_data="dev:musiccheck")],
        [InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:music")],
    ])


def _render_music_check_block(title: str, result: dict) -> str:
    status = result.get("status", "error")
    block = [title, _MUSIC_CHECK_STATUS.get(status, status)]
    for line in result.get("lines", []):
        block.append(_esc(line))
    return "\n".join(block)


def _check_telegram_music_search() -> dict:
    """telegram_search.py IXTIYORIY modul (telethon o'rnatilmasligi
    mumkin) — shu sabab import shu yerda, xato bo'lsa ham qolgan ikki
    manba tekshiruvi buzilmaydi. SINXRON (blocking, ichida `asyncio.run()`
    chaqiradi) — chaqiruvchi asyncio.to_thread() orqali chaqirishi kerak."""
    try:
        import telegram_search
    except Exception as e:
        return {"status": "error", "lines": [f"Ichki xato: {type(e).__name__}: {e}"]}
    return telegram_search.check_telegram_music_search()


async def _run_music_check() -> str:
    """Uchala manbani PARALLEL tekshiradi. Har biri o'z thread'ida (yt-dlp/
    Telethon — ikkalasi ham blocking) ishlaydi, bittasi xato bersa ham
    qolganlar davom etadi (har biri alohida try/except bilan o'ralgan)."""
    logger.info("🎵 Qo'shiq qidirish manbalari tekshirilmoqda (/developer > 🎵 Qo'shiq qidirish > Tekshirish)...")

    async def _safe_thread(fn, label: str) -> dict:
        try:
            return await asyncio.to_thread(fn)
        except Exception as e:
            logger.error(f"🎵 '{label}' tekshiruvida kutilmagan xato: {type(e).__name__}: {e}", exc_info=True)
            return {"status": "error", "lines": [f"Ichki xato: {type(e).__name__}: {e}"]}

    yt_result, web_result, tg_result = await asyncio.gather(
        _safe_thread(video_tools.check_youtube_music_search, "YouTube"),
        _safe_thread(video_tools.check_web_music_search, "Web"),
        _safe_thread(_check_telegram_music_search, "Telegram"),
    )

    return "\n\n".join([
        "🔍 <b>QIDIRUV MANBALARI TEKSHIRUVI</b>",
        _render_music_check_block("🎬 YouTube", yt_result),
        _render_music_check_block("🌐 Web", web_result),
        _render_music_check_block("📱 Telegram", tg_result),
    ])


# ============================================================


_RENDER_TERMINAL_SUCCESS = {"live"}
_RENDER_TERMINAL_FAILURE = {"build_failed", "update_failed", "canceled", "deactivated"}

async def _watch_render_deploy(application, api_key: str, service_id: str, deploy_id: str, service_name: str = "Render service"):
    """Deploy yakunlanguncha kuzatadi; bot restart bo'lsa storage'dan davom etadi."""
    try:
        for _ in range(180):  # ko'pi bilan 60 daqiqa
            await asyncio.sleep(20)
            try:
                deploy = await render_api.get_deploy(api_key, service_id, deploy_id)
            except Exception as poll_exc:
                logger.warning("Render deploy holatini tekshirishda vaqtinchalik xato (%s): %s", deploy_id, poll_exc)
                continue
            status = str(deploy.get("status") or "").lower()
            if status in _RENDER_TERMINAL_SUCCESS:
                for admin_id in config.ADMIN_IDS:
                    try:
                        await application.bot.send_message(admin_id,
                            f"✅ <b>Deploy amalga oshdi</b>\n\nServis: <b>{_esc(service_name)}</b>\nDeploy ID: <code>{_esc(deploy_id)}</code>", parse_mode="HTML")
                    except Exception as exc:
                        logger.warning("Deploy xabari admin %s ga yuborilmadi: %s", admin_id, exc)
                storage.finish_render_pending_deploy(deploy_id)
                return
            if status in _RENDER_TERMINAL_FAILURE:
                for admin_id in config.ADMIN_IDS:
                    try:
                        await application.bot.send_message(admin_id,
                            f"❌ <b>Deploy muvaffaqiyatsiz yakunlandi</b>\n\nServis: <b>{_esc(service_name)}</b>\nHolat: <code>{_esc(status)}</code>\nDeploy ID: <code>{_esc(deploy_id)}</code>", parse_mode="HTML")
                    except Exception:
                        pass
                storage.finish_render_pending_deploy(deploy_id)
                return
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Render deploy monitoring xatosi: %s", deploy_id)

def resume_render_deploy_notifications(application):
    """Bot qayta ishga tushganda hali yakunlanmagan deploy kuzatuvini tiklaydi."""
    for item in storage.get_render_pending_deploys():
        sid = str(item.get("service_id") or "")
        account = next((a for a in config.RENDER_ACCOUNTS if a.get("service_id") == sid), None)
        if not account:
            account = config.RENDER_ACCOUNTS[0] if config.RENDER_ACCOUNTS else None
        if account and sid and item.get("deploy_id"):
            application.create_task(_watch_render_deploy(application, account["key"], sid,
                str(item["deploy_id"]), str(item.get("service_name") or "Render service")))

# ☁️ RENDER — Render API boshqaruv paneli
# ============================================================

_RENDER_LEVEL_FILTERS = {
    "all": None,
    "error": ["error", "critical", "alert", "emergency"],
    "medium": ["notice", "warning"],
}
_RENDER_LEVEL_LABELS = {
    "all": "📋 Barcha log",
    "error": "❌ Hato log",
    "medium": "🟡 O'rta log",
}


def _render_status_icon(status: str | None) -> str:
    return {
        "live": "🟢",
        "build_in_progress": "🔵",
        "update_in_progress": "🔵",
        "created": "⚪",
        "deactivated": "⚫",
        "suspended": "⏸️",
    }.get(str(status or "").lower(), "⚪")


def _render_service_name(service: dict) -> str:
    name = service.get("name") or service.get("slug") or service.get("id") or "Noma'lum servis"
    return str(name)


def _render_service_keyboard(services: list[dict], multi_account: bool = False) -> InlineKeyboardMarkup:
    rows = []
    for service in services[:30]:
        sid = str(service.get("id", ""))
        if not sid:
            continue
        status = service.get("suspended") or service.get("status")
        label = f"{_render_status_icon(status)} {_render_service_name(service)}"
        if multi_account:
            acc_label = service.get("_render_account_label")
            if acc_label:
                label = f"{label} · {acc_label}"
        rows.append([InlineKeyboardButton(label[:60], callback_data=f"dev:rsvc:{sid}")])
    rows.append([InlineKeyboardButton("🔄 Yangilash", callback_data="dev:render")])
    rows.append([InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:menu")])
    return InlineKeyboardMarkup(rows)


def _render_menu_text(services: list[dict], accounts: list[dict]) -> str:
    if not services:
        workspaces = ", ".join(_esc(a.get("owner_id") or "avtomatik") for a in accounts) or "avtomatik"
        return (
            "☁️ <b>RENDER</b>\n\n"
            "Servis topilmadi. Render API kalit(lar)i yoki workspace sozlamasini tekshiring.\n\n"
            f"Ulangan hisoblar: <b>{len(accounts)}</b>\n"
            f"Workspace(lar): <code>{workspaces}</code>"
        )
    lines = [
        "☁️ <b>RENDER boshqaruv paneli</b>",
        f"👤 Ulangan hisoblar: <b>{len(accounts)}</b>",
        f"📦 Servislar: <b>{len(services)}</b>",
        "",
        "Render API orqali servis, deploy va loglarni boshqarishingiz mumkin.",
        "Servisni tanlang:",
    ]
    return "\n".join(lines)


def _keepalive_status_line(service_id: str) -> str:
    """😴 Uxlamaslik holati (yoqilgan/o'chiq + oxirgi ping natijasi)."""
    if not storage.get_keepalive(service_id):
        return "😴 Uxlamaslik: <code>o'chiq</code>\n"
    last = render_keepalive.get_last_ping(service_id)
    if not last:
        return "😴 Uxlamaslik: ✅ <code>yoqilgan</code> (har 5 daqiqada ping)\n"
    ago = max(0, int(time.time() - last["ts"]) // 60)
    icon = "✅" if last["ok"] else "⚠️"
    return (f"😴 Uxlamaslik: ✅ <code>yoqilgan</code>\n"
            f"   oxirgi ping: {icon} <code>{_esc(last['detail'])}</code>, {ago} daq oldin\n")


def _render_service_text(service: dict) -> str:
    sid = str(service.get("id", ""))
    status = service.get("suspended") or service.get("status") or "—"
    service_type = service.get("type") or "—"
    repo = service.get("repo") or "—"
    branch = service.get("branch") or "—"
    auto = service.get("autoDeploy")
    url = service.get("serviceDetails", {}).get("url") if isinstance(service.get("serviceDetails"), dict) else None
    if not url:
        url = service.get("url") or "—"
    acc_label = service.get("_render_account_label")
    acc_line = f"👤 Hisob: <code>{_esc(acc_label)}</code>\n" if acc_label else ""
    return (
        f"☁️ <b>{_esc(_render_service_name(service))}</b>\n\n"
        f"{acc_line}"
        f"🆔 ID: <code>{_esc(sid)}</code>\n"
        f"📦 Turi: <code>{_esc(service_type)}</code>\n"
        f"📡 Holat: {_render_status_icon(str(status))} <code>{_esc(status)}</code>\n"
        f"🌿 Branch: <code>{_esc(branch)}</code>\n"
        f"🔄 Auto Deploy: <code>{_esc(auto if auto is not None else '—')}</code>\n"
        f"🔗 Repo: <code>{_esc(repo)}</code>\n"
        f"🌐 URL: <code>{_esc(url)}</code>\n"
        f"{_keepalive_status_line(sid)}\n"
        "Kerakli amalni tanlang:"
    )


def _render_service_keyboard_for(service: dict) -> InlineKeyboardMarkup:
    sid = str(service.get("id", ""))
    suspended = str(service.get("suspended", "")).lower() == "suspended"
    rows = [
        [
            InlineKeyboardButton("🚀 Deploy", callback_data=f"dev:rdeploy:{sid}"),
            InlineKeyboardButton("🔄 Restart", callback_data=f"dev:rrestart:{sid}"),
        ],
        [
            InlineKeyboardButton("📋 Deploylar", callback_data=f"dev:rdeploys:{sid}"),
            InlineKeyboardButton("⚙️ Sozlamalar", callback_data=f"dev:rsettings:{sid}"),
        ],
        [
            InlineKeyboardButton("📋 Barcha log", callback_data=f"dev:rlogs:{sid}:all"),
            InlineKeyboardButton("❌ Hato log", callback_data=f"dev:rlogs:{sid}:error"),
        ],
        [InlineKeyboardButton("🟡 O'rta log", callback_data=f"dev:rlogs:{sid}:medium")],
        [InlineKeyboardButton("📄 Loglarni ko'chirish (PDF)", callback_data=f"dev:rpdf:{sid}")],
        [InlineKeyboardButton("🔁 Repo almashtirish", callback_data=f"dev:rrepo:{sid}")],
        [InlineKeyboardButton(
            "😴 Uxlamaslikni o'chirish" if storage.get_keepalive(sid) else "😴 Uxlamaslikni yoqish",
            callback_data=f"dev:rkeep:{sid}",
        )],
        [
            InlineKeyboardButton("⏸️ Resume" if suspended else "⏸️ Suspend", callback_data=f"dev:r{'resume' if suspended else 'suspend'}:{sid}"),
            InlineKeyboardButton("🔄 Yangilash", callback_data=f"dev:rsvc:{sid}"),
        ],
        [InlineKeyboardButton("⬅️ RENDER", callback_data="dev:render")],
    ]
    return InlineKeyboardMarkup(rows)


def _render_settings_text(service: dict, env_vars: list[dict]) -> str:
    auto = service.get("autoDeploy")
    branch = service.get("branch") or "—"
    repo = service.get("repo") or "—"
    lines = [
        f"⚙️ <b>{_esc(_render_service_name(service))} — Render sozlamalari</b>",
        "",
        f"🔄 Auto Deploy: <code>{_esc(auto if auto is not None else '—')}</code>",
        f"🌿 Branch: <code>{_esc(branch)}</code>",
        f"🔗 Repo: <code>{_esc(repo)}</code>",
        "",
        f"🔐 Environment variables: <b>{len(env_vars)}</b>",
        "<i>Maxfiy qiymatlar Telegramda ko'rsatilmaydi.</i>",
    ]
    if env_vars:
        for item in env_vars[:30]:
            key = item.get("key") or item.get("name") or item.get("envVarKey") or "?"
            lines.append(f"• <code>{_esc(key)}</code>")
        if len(env_vars) > 30:
            lines.append(f"• … yana {len(env_vars) - 30} ta")
    return "\n".join(lines)[:3900]


def _render_settings_keyboard(service: dict) -> InlineKeyboardMarkup:
    sid = str(service.get("id", ""))
    auto = str(service.get("autoDeploy", "")).lower() in {"true", "yes"}
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕/✏️ ENV qo'shish/o'zgartirish", callback_data=f"dev:renvadd:{sid}")],
        [InlineKeyboardButton("🗑 ENV o'chirish", callback_data=f"dev:renvdel:{sid}")],
        [
            InlineKeyboardButton("📄 ENV'larni PDF qilish", callback_data=f"dev:renvpdf:{sid}"),
            InlineKeyboardButton("📥 ENV PDF yuklash", callback_data=f"dev:renvpdfup:{sid}"),
        ],
        [InlineKeyboardButton(
            "🔴 Auto Deploy o'chirish" if auto else "🟢 Auto Deploy yoqish",
            callback_data=f"dev:rautodeploy:{sid}:{'no' if auto else 'yes'}",
        )],
        [InlineKeyboardButton("🔁 Repo almashtirish", callback_data=f"dev:rrepo:{sid}")],
        [InlineKeyboardButton("🔄 Yangilash", callback_data=f"dev:rsettings:{sid}")],
        [InlineKeyboardButton("⬅️ Servis", callback_data=f"dev:rsvc:{sid}")],
    ])


def _render_deploys_text(service: dict, deploys: list[dict]) -> str:
    lines = [f"🚀 <b>{_esc(_render_service_name(service))} — deploylar</b>", ""]
    if not deploys:
        lines.append("<i>Deploy tarixi topilmadi.</i>")
    else:
        for d in deploys[:15]:
            status = d.get("status") or "—"
            created = str(d.get("createdAt") or d.get("created_at") or "")[:19].replace("T", " ")
            commit = d.get("commit", {}) if isinstance(d.get("commit"), dict) else {}
            commit_id = commit.get("id") or d.get("commitId") or "—"
            commit_id = str(commit_id)
            lines.append(
                f"{_render_status_icon(status)} <b>{_esc(status)}</b> | {_esc(created)}\n"
                f"   commit: <code>{_esc(commit_id[:12])}</code>"
            )
    lines.append("")
    lines.append("Faol deploy bo'lsa, uni bekor qilish uchun pastdagi tugmadan foydalaning.")
    return "\n".join(lines)[:3900]


def _render_deploy_keyboard(service_id: str, deploys: list[dict]) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("🚀 Yangi deploy", callback_data=f"dev:rdeploy:{service_id}"),
            InlineKeyboardButton("🧹 Cache bilan", callback_data=f"dev:rdeployclear:{service_id}"),
        ],
        [InlineKeyboardButton("📋 Loglar", callback_data=f"dev:rlogs:{service_id}:all")],
    ]
    for deploy in deploys[:10]:
        status = str(deploy.get("status") or "").lower()
        deploy_id = str(deploy.get("id") or "")
        if deploy_id and status in {"created", "build_in_progress", "update_in_progress", "queued"}:
            rows.append([InlineKeyboardButton(f"🛑 Bekor qilish: {deploy_id[:10]}", callback_data=f"dev:rcancel:{service_id}:{deploy_id}")])
    rows.append([InlineKeyboardButton("🔄 Yangilash", callback_data=f"dev:rdeploys:{service_id}")])
    rows.append([InlineKeyboardButton("⬅️ Servis", callback_data=f"dev:rsvc:{service_id}")])
    return InlineKeyboardMarkup(rows)


def _render_logs_text(service: dict, logs: list[dict], category: str) -> str:
    label = _RENDER_LEVEL_LABELS.get(category, category)
    lines = [
        f"{label} — <b>{_esc(_render_service_name(service))}</b>",
        f"📊 Ko'rsatilgan: <b>{len(logs)}</b>",
        "",
    ]
    if not logs:
        lines.append("<i>Tanlangan turdagi log topilmadi.</i>")
        return "\n".join(lines)
    for log in logs[:24]:
        ts = str(log.get("timestamp") or log.get("time") or log.get("createdAt") or "")[:19].replace("T", " ")
        level = str(log.get("level") or "info").upper()
        message = str(log.get("message") or log.get("text") or log.get("msg") or "")
        message = message.replace("\x00", "")
        if len(message) > 230:
            message = message[:230] + "…"
        instance = log.get("instance") or log.get("instanceId") or ""
        suffix = f" | {_esc(str(instance)[:16])}" if instance else ""
        lines.append(f"<code>{_esc(ts)}</code> <b>{_esc(level)}</b>{suffix}\n{_esc(message)}")
    if len(logs) > 24:
        lines.append(f"\n<i>… yana {len(logs) - 24} ta log bor. PDF orqali to'liq nusxa olinadi.</i>")
    return "\n\n".join(lines)[:3950]


async def _latest_render_deploy_start(api_key: str, service_id: str):
    """Eng so'nggi deploy vaqtini topadi; Render log oynasi shu vaqtdan boshlanadi."""
    try:
        deploys = await render_api.list_deploys(api_key, service_id, limit=20)
    except Exception as exc:
        logger.warning(
            "☁️ Eng so'nggi deployni aniqlab bo'lmadi: %s: %s",
            type(exc).__name__, exc,
        )
        return None

    if not deploys:
        return None

    from datetime import datetime, timezone

    def deploy_time(deploy):
        for key in ("createdAt", "created_at", "updatedAt", "updated_at"):
            value = deploy.get(key)
            if value:
                try:
                    raw = str(value).replace("Z", "+00:00")
                    dt = datetime.fromisoformat(raw)
                    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
                except ValueError:
                    pass
        return datetime.min.replace(tzinfo=timezone.utc)

    latest = max(deploys, key=deploy_time)
    return latest.get("createdAt") or latest.get("created_at") or latest.get("updatedAt") or latest.get("updated_at")

def _render_log_keyboard(service_id: str, category: str) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("📋 Barchasi", callback_data=f"dev:rlogs:{service_id}:all"),
            InlineKeyboardButton("❌ Hato", callback_data=f"dev:rlogs:{service_id}:error"),
        ],
        [InlineKeyboardButton("🟡 O'rta", callback_data=f"dev:rlogs:{service_id}:medium")],
        [InlineKeyboardButton("🔄 Yangilash", callback_data=f"dev:rlogs:{service_id}:{category}")],
        [InlineKeyboardButton("📄 PDF — barcha log", callback_data=f"dev:rpdf:{service_id}")],
        [InlineKeyboardButton("⬅️ Servis", callback_data=f"dev:rsvc:{service_id}")],
    ]
    return InlineKeyboardMarkup(rows)


async def _render_api_error(query, exc: Exception, back_callback: str = "dev:render"):
    logger.exception("☁️ Render API xatosi")
    message = render_api.human_error(exc)
    await _safe_edit_query(
        query,
        "❌ <b>Render API xatosi</b>\n\n" + _esc(message),
        reply_markup=_back_keyboard(back_callback),
        parse_mode="HTML",
    )


def _render_account_for_service(context, service_id: str) -> dict[str, str] | None:
    """RENDER menyusida ro'yxatlanganda saqlangan xaritadan (service_id ->
    hisob) shu servisga tegishli Render hisobini topadi. Bir nechta
    RENDER_API_KEY* ulangan bo'lsa, har bir servis o'zi topilgan hisob
    kaliti bilan boshqariladi — noto'g'ri kalit bilan so'rov yuborilmasligi
    uchun shart.
    """
    accounts_map: dict[str, str] = context.user_data.get("render_service_accounts") or {}
    account_id = accounts_map.get(str(service_id))
    if account_id:
        account = config.get_render_account(account_id)
        if account:
            return account
    # Zaxira variant: xarita topilmasa (masalan bot qayta ishga tushgan bo'lsa),
    # birinchi ulangan hisobga qaytadi.
    return config.RENDER_ACCOUNTS[0] if config.RENDER_ACCOUNTS else None


def _render_api_key_for_service(context, service_id: str) -> str:
    account = _render_account_for_service(context, service_id)
    if not account:
        raise render_api.RenderAPIError(401, "Render API kaliti sozlanmagan (RENDER_API_KEY).")
    return account["key"]



# ============================================================
# ☁️ GitHub — repository / papka / fayl boshqaruvi
# ============================================================

def _github_menu_text() -> str:
    if not github_dev.configured():
        return (
            "☁️ <b>GitHub boshqaruvi</b>\n\n"
            "❌ <code>GITHUB_TOKEN</code> sozlanmagan.\n\n"
            "Render Environment Variables'ga GITHUB_TOKEN qo'shing. "
            "Token kamida repository uchun <b>Contents: Read and write</b> "
            "huquqiga ega bo'lishi kerak."
        )

    configured_repo = _esc(getattr(config, "GITHUB_REPO", "") or "(belgilanmagan)")
    return (
        "☁️ <b>GitHub boshqaruvi</b>\n\n"
        "Bu bo'lim tokeningiz kira oladigan repositorylarni GitHub'dan "
        "to'g'ridan-to'g'ri oladi.\n\n"
        f"⚙️ Eski default repo: <code>{configured_repo}</code>\n\n"
        "Repositoryni tanlang:"
    )


def _github_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📦 Repositorilarni yuklash", callback_data="dev:gh:repos")],
        [InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:menu")],
    ])


def _github_repo_keyboard(repos: list[dict]) -> InlineKeyboardMarkup:
    rows = []
    for i, repo in enumerate(repos):
        private = "🔒 " if repo.get("private") else "🌐 "
        rows.append([
            InlineKeyboardButton(
                f"{private}{repo['full_name']}"[:64],
                callback_data=f"dev:gh:repo:{i}",
            )
        ])
    rows.append([InlineKeyboardButton("🔄 Yangilash", callback_data="dev:gh:repos")])
    rows.append([InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:github")])
    return InlineKeyboardMarkup(rows)


_GITHUB_ITEMS_PER_PAGE = 35

def _github_path_keyboard(repo: str, path_value: str, items: list[dict], page: int = 0, show_navigation: bool = True) -> InlineKeyboardMarkup:
    """Render a Telegram-safe page while preserving global item indexes."""
    total_pages = max(1, (len(items) + _GITHUB_ITEMS_PER_PAGE - 1) // _GITHUB_ITEMS_PER_PAGE)
    page = max(0, min(int(page), total_pages - 1))
    start = page * _GITHUB_ITEMS_PER_PAGE
    visible = items[start:start + _GITHUB_ITEMS_PER_PAGE]
    rows = []
    for i, item in enumerate(visible, start=start):
        label = f"{github_dev.item_icon(item['type'])} {item['name']}"
        if item["type"] == "file":
            label += f"  ({github_dev.format_size(item['size'])})"
            rows.append([InlineKeyboardButton(label[:64], callback_data=f"dev:gh:item:{i}")])
        elif item["type"] == "dir":
            # Papka nomi bosilsa — ichiga kiradi; yonidagi 🗑 tugma bosilsa —
            # faqat SHU papka (va uning ichidagi hammasi) o'chirish tasdig'i so'raladi.
            rows.append([
                InlineKeyboardButton(label[:56], callback_data=f"dev:gh:item:{i}"),
                InlineKeyboardButton("🗑", callback_data=f"dev:gh:deldir:{i}"),
            ])
        else:
            rows.append([InlineKeyboardButton(label[:64], callback_data=f"dev:gh:item:{i}")])

    if show_navigation and total_pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Oldingi", callback_data=f"dev:gh:page:{page-1}"))
        nav.append(InlineKeyboardButton(f"{page+1}/{total_pages}", callback_data="dev:gh:page:stay"))
        if page + 1 < total_pages:
            nav.append(InlineKeyboardButton("Keyingi ➡️", callback_data=f"dev:gh:page:{page+1}"))
        rows.append(nav)
    rows.append([InlineKeyboardButton("➕ Yangi fayl qo'shish", callback_data="dev:gh:new")])
    rows.append([InlineKeyboardButton("📤 ZIP loyihani yuklash", callback_data="dev:gh:zip")])
    if path_value:
        rows.append([InlineKeyboardButton("⬆️ Yuqoriga", callback_data="dev:gh:up")])
    rows.append([InlineKeyboardButton("📦 Repositorilar", callback_data="dev:gh:repos")])
    rows.append([InlineKeyboardButton("⬅️ GitHub", callback_data="dev:github")])
    return InlineKeyboardMarkup(rows)


def _github_path_text(repo: str, path_value: str, items: list[dict], page: int = 0) -> str:
    title = f"📦 <b>{_esc(repo)}</b>"
    title += f"\n📁 <code>/{_esc(path_value)}</code>" if path_value else "\n📁 <code>/</code>"
    if not items:
        title += "\n\n<i>Bu papka bo'sh.</i>"
    else:
        dirs = sum(1 for x in items if x["type"] == "dir")
        files = sum(1 for x in items if x["type"] == "file")
        title += f"\n\n📁 Papkalar: <b>{dirs}</b>  📄 Fayllar: <b>{files}</b>"
        pages = max(1, (len(items) + _GITHUB_ITEMS_PER_PAGE - 1) // _GITHUB_ITEMS_PER_PAGE)
        if pages > 1:
            first = page * _GITHUB_ITEMS_PER_PAGE + 1
            last = min(len(items), first + _GITHUB_ITEMS_PER_PAGE - 1)
            title += f"\n📄 Ko'rsatilmoqda: <b>{first}–{last}</b> / {len(items)} (sahifa {page+1}/{pages})"
    return title


def _github_file_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ Tahrirlash", callback_data="dev:gh:edit")],
        [InlineKeyboardButton("🗑 O'chirish", callback_data="dev:gh:delete")],
        [InlineKeyboardButton("⬅️ Papkaga", callback_data="dev:gh:backfile")],
    ])


async def _github_open_path(context: ContextTypes.DEFAULT_TYPE, path_value: str = ""):
    repo = context.user_data.get("github_repo")
    branch = context.user_data.get("github_branch") or "main"
    if not repo:
        raise github_dev.GitHubDevError("Repository tanlanmagan.")
    items = await asyncio.to_thread(github_dev.list_directory, repo, path_value, branch)
    context.user_data["github_path"] = path_value
    context.user_data["github_items"] = items
    context.user_data["github_page"] = 0

    # Old directory listing continuation messages are removed before showing a new folder.
    listing_chat_id = (context.user_data.get("dev_msg") or (None, None))[0]
    old_messages = context.user_data.pop("github_listing_messages", [])
    for message_id in old_messages:
        try:
            await context.bot.delete_message(chat_id=listing_chat_id, message_id=message_id)
        except Exception:
            pass

    page_count = max(1, (len(items) + _GITHUB_ITEMS_PER_PAGE - 1) // _GITHUB_ITEMS_PER_PAGE)
    await _edit_menu(
        context,
        _github_path_text(repo, path_value, items, 0),
        _github_path_keyboard(repo, path_value, items, 0, show_navigation=False),
    )
    # Telegram inline keyboard limit: spread the remaining entries into follow-up messages.
    # Every button retains its original index in github_items, so existing callbacks remain valid.
    extra_ids = []
    for page in range(1, page_count):
        page_text = _github_path_text(repo, path_value, items, page)
        page_keyboard = _github_path_keyboard(repo, path_value, items, page, show_navigation=False)
        sent = await context.bot.send_message(
            chat_id=listing_chat_id,
            text=page_text,
            parse_mode="HTML",
            reply_markup=page_keyboard,
        )
        extra_ids.append(sent.message_id)
    context.user_data["github_listing_messages"] = extra_ids


async def _github_send_file_view(update: Update, context: ContextTypes.DEFAULT_TYPE):
    repo = context.user_data.get("github_repo")
    path_value = context.user_data.get("github_file")
    branch = context.user_data.get("github_branch") or "main"
    if not repo or not path_value:
        raise github_dev.GitHubDevError("Fayl tanlanmagan.")

    info = await asyncio.to_thread(github_dev.read_file, repo, path_value, branch)
    context.user_data["github_sha"] = info["sha"]
    context.user_data["github_file_text"] = info["text"]
    text = (
        f"📄 <b>{_esc(repo)}</b>\n"
        f"📁 <code>{_esc(info['path'])}</code>\n"
        f"📏 {github_dev.format_size(info['size'])}\n\n"
        f"<pre>{_esc(github_dev.display_text(info['text']))}</pre>"
    )
    if len(text) <= 4096:
        await _edit_menu(context, text, _github_file_keyboard())
    else:
        # Telegram matn limitidan oshadigan faylni hujjat sifatida yuboramiz.
        data = info["text"].encode("utf-8")
        await update.effective_chat.send_document(
            document=io.BytesIO(data),
            filename=path_value.rsplit("/", 1)[-1] or "file.txt",
            caption=f"📄 {_esc(repo)}:{_esc(path_value)}",
        )
        await _edit_menu(
            context,
            f"📄 <b>{_esc(path_value)}</b>\n\n"
            "Fayl katta bo'lgani uchun yuqorida to'liq ko'rinishida hujjat qilib yuborildi.",
            _github_file_keyboard(),
        )


def _github_confirm_delete_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⚠️ Ha, o'chirish", callback_data="dev:gh:delete_yes")],
        [InlineKeyboardButton("⬅️ Bekor qilish", callback_data="dev:gh:file")],
    ])


def _github_confirm_deldir_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⚠️ Ha, papkani o'chirish", callback_data="dev:gh:deldir_yes")],
        [InlineKeyboardButton("⬅️ Bekor qilish", callback_data="dev:gh:backfile")],
    ])


async def _github_error(context: ContextTypes.DEFAULT_TYPE, exc: Exception, back: str = "dev:github"):
    logger.error("GitHub Developer xatosi: %s", exc, exc_info=True)
    await _edit_menu(
        context,
        f"❌ <b>GitHub xatosi</b>\n\n{_esc(str(exc))}",
        _back_keyboard(back),
    )


# ============================================================
# Kirish nuqtasi va callback dispatcher
# ============================================================

async def entry(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update):
        await update.message.reply_text("🚫 Bu buyruq faqat administratorlar uchun.")
        return ConversationHandler.END

    context.user_data.clear()
    msg = await update.message.reply_text(
        _main_menu_text(), reply_markup=_main_menu_keyboard(), parse_mode="HTML"
    )
    context.user_data["dev_msg"] = (msg.chat_id, msg.message_id)
    return DEV_MENU


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if not _is_admin(update):
        await _safe_edit_query(query, "🚫 Ruxsat yo'q.")
        return ConversationHandler.END

    # Callback xabari — developer menyusining eng ishonchli joriy xabari.
    # Uni saqlab qo'yamiz, shunda keyingi document/text handlerlari _edit_menu()
    # orqali aynan shu xabarni yangilay oladi.
    if query.message:
        context.user_data["dev_msg"] = (query.message.chat_id, query.message.message_id)

    parts = query.data.split(":")
    action = parts[1] if len(parts) > 1 else ""

    # Har qanday navigatsiya (orqaga tugmasi ham shu yo'l bilan ishlaydi)
    # oldingi "kutilayotgan matn kiritish" holatini tozalaydi — pastda
    # tegishli branch (edit/keyaddprov/keyrepl/keymodel/bulkprov/keybulkscope)
    # kerak bo'lsa uni qaytadan o'rnatadi.
    if action not in ("edit", "bulkprov", "keyaddprov", "keyrepl", "keymodel", "keybulkscope", "imgaddmanual", "imgmodelmanual", "priceedit", "balsearch", "ptsong", "ptemoji", "ptdelay", "ptrevert", "gh", "github", "mt_stop", "giftconfirm", "adsmin", "adssec", "adsok", "grpok"):
        context.user_data.pop("dev_action", None)

    # ---------- Asosiy menyu ----------
    if action == "close":
        await _safe_edit_query(query, "✅ Yopildi.")
        context.user_data.clear()
        return ConversationHandler.END

    if action == "menu":
        await _safe_edit_query(query, _main_menu_text(), reply_markup=_main_menu_keyboard(), parse_mode="HTML")
        return DEV_MENU

    # ---------- 🔑 Kalitlar bo'limi ----------
    if action == "kalitlar":
        await _safe_edit_query(query, _kalitlar_menu_text(), reply_markup=_kalitlar_menu_keyboard(), parse_mode="HTML")
        return DEV_MENU

    # ---------- 💰 Moliya bo'limi ----------
    if action == "moliya":
        await _safe_edit_query(query, _moliya_menu_text(), reply_markup=_moliya_menu_keyboard(), parse_mode="HTML")
        return DEV_MENU

    # ---------- 🎁 Sovg'a ----------
    if action == "gift":
        context.user_data["dev_action"] = {"type": "gift_target"}
        await _safe_edit_query(
            query, pay_ui.gift_prompt_text(),
            reply_markup=pay_ui.gift_target_keyboard(),
            parse_mode="HTML",
        )
        return DEV_MENU

    if action == "gift_target":
        target = parts[2] if len(parts) > 2 else ""
        if target == "all":
            context.user_data["dev_action"] = {"type": "gift_all_mode", "target": "all"}
            await _safe_edit_query(
                query, pay_ui.gift_all_mode_text(),
                reply_markup=pay_ui.gift_all_mode_keyboard(),
                parse_mode="HTML",
            )
            return DEV_MENU
        if target == "user":
            context.user_data["dev_action"] = {"type": "gift_target"}
            await _safe_edit_query(
                query,
                "👤 <b>Foydalanuvchini tanlash</b>\n\n"
                "Telegram ID raqamini yuboring.",
                reply_markup=_back_keyboard("dev:moliya"),
                parse_mode="HTML",
            )
            return DEV_WAIT_TEXT

    if action == "giftmode":
        mode = parts[2] if len(parts) > 2 else ""
        if mode not in ("add", "cap"):
            await _safe_edit_query(query, "⚠️ Noto'g'ri sovg'a rejimi.", reply_markup=_moliya_menu_keyboard(), parse_mode="HTML")
            return DEV_MENU
        gift = context.user_data.get("dev_action") or {}
        if gift.get("type") != "gift_all_mode":
            await _safe_edit_query(query, "⚠️ Sovg'a sessiyasi topilmadi.", reply_markup=_moliya_menu_keyboard(), parse_mode="HTML")
            return DEV_MENU
        gift["type"] = "gift_amount"
        gift["target"] = "all"
        gift["mode"] = mode
        context.user_data["dev_action"] = gift
        await _safe_edit_query(
            query,
            pay_ui.gift_amount_prompt("all", mode=mode),
            _back_keyboard("dev:gift"),
            parse_mode="HTML",
        )
        return DEV_WAIT_TEXT

    if action == "giftconfirm":
        gift = context.user_data.get("dev_action") or {}
        if gift.get("type") != "gift_confirm":
            await _safe_edit_query(query, "⚠️ Sovg'a sessiyasi topilmadi.", reply_markup=_moliya_menu_keyboard(), parse_mode="HTML")
            return DEV_MENU
        try:
            result = await asyncio.to_thread(
                pay_ui.admin_gift,
                gift["target"], int(gift["amount"]), update.effective_user.id,
                gift.get("mode", "add"),
            )
            target = gift["target"]
            if target == "all":
                msg = (
                    "✅ <b>Sovg'a tarqatildi.</b>\n\n"
                    f"👥 Foydalanuvchilar: <b>{result['count']}</b> ta\n"
                    f"🎯 Rejim: <b>{'Qo\'shish' if gift.get('mode', 'add') == 'add' else 'Oshmagan'}</b>\n"
                    f"💰 Belgilangan summa: <b>{pay_ui._fmt_sum(gift['amount'])}</b>\n"
                    f"➕ Haqiqatan qo'shilgan: <b>{pay_ui._fmt_sum(result['total'])}</b>\n"
                    f"👤 Pul olganlar: <b>{result['count']}</b> ta"
                )
            else:
                mode_text = "➕ Qo'shish" if gift.get("mode", "add") == "add" else "🎯 Oshmagan"
                if result["count"] == 0:
                    msg = (
                        "ℹ️ <b>Sovg'a qo'shilmadi.</b>\n\n"
                        f"🆔 ID: <code>{pay_ui._esc(target)}</code>\n"
                        f"🎯 Rejim: <b>{mode_text}</b>\n"
                        f"💳 Joriy balans: <b>{pay_ui._fmt_sum(result['tx']['balance_after'])}</b>\n\n"
                        "Balans belgilangan summaga teng yoki undan katta."
                    )
                else:
                    msg = (
                        "✅ <b>Sovg'a balansga tushdi.</b>\n\n"
                        f"🆔 ID: <code>{pay_ui._esc(target)}</code>\n"
                        f"🎯 Rejim: <b>{mode_text}</b>\n"
                        f"➕ Qo'shilgan summa: <b>{pay_ui._fmt_sum(result['total'])}</b>\n"
                        f"💳 Yangi balans: <b>{pay_ui._fmt_sum(result['tx']['balance_after'])}</b>"
                    )
            context.user_data.pop("dev_action", None)
            await _safe_edit_query(query, msg, reply_markup=_moliya_menu_keyboard(), parse_mode="HTML")
        except Exception as exc:
            logger.error("🎁 Admin gift xatosi: %s", exc, exc_info=True)
            await _safe_edit_query(query, f"❌ Sovg'a berishda xato: {_esc(str(exc))}", reply_markup=_moliya_menu_keyboard(), parse_mode="HTML")
            context.user_data.pop("dev_action", None)
        return DEV_MENU

    if action == "giftcancel":
        context.user_data.pop("dev_action", None)
        await _safe_edit_query(query, "❌ Sovg'a bekor qilindi.", reply_markup=_moliya_menu_keyboard(), parse_mode="HTML")
        return DEV_MENU

    # ---------- 👥 Foydalanuvchilar ----------
    if action == "users":
        page = int(parts[2]) if len(parts) > 2 else 0
        all_ids = list(reversed(storage.get_all_users()))
        page_ids = all_ids[page * pay_ui.USERS_PER_PAGE:(page + 1) * pay_ui.USERS_PER_PAGE]
        await pay_ui.refresh_user_profiles(context.bot, page_ids)
        text_users, kb_users = pay_ui.users_page(page)
        await _safe_edit_query(query, text_users, reply_markup=kb_users, parse_mode="HTML")
        return DEV_MENU

    if action == "user":
        user_id = int(parts[2])
        await pay_ui.refresh_user_profiles(context.bot, [user_id])
        await _safe_edit_query(
            query, pay_ui.user_detail_text(user_id),
            reply_markup=pay_ui.user_detail_keyboard(user_id), parse_mode="HTML",
        )
        return DEV_MENU

    if action == "userid":
        user_id = int(parts[2])
        await _safe_edit_query(
            query, pay_ui.user_detail_text(user_id),
            reply_markup=pay_ui.user_detail_keyboard(user_id), parse_mode="HTML",
        )
        return DEV_MENU

    if action == "usertopup":
        user_id = int(parts[2])
        context.user_data["dev_action"] = {"type": "user_topup", "user_id": user_id}
        await _safe_edit_query(
            query, pay_ui.user_topup_prompt(user_id),
            reply_markup=_back_keyboard(f"dev:user:{user_id}"), parse_mode="HTML",
        )
        return DEV_WAIT_TEXT

    # ---------- 📝 Boshqariladigan testlar ----------
    if action == "managed_tests" or action.startswith("mt_"):
        from handlers import managed_tests
        return await managed_tests.handle_dev_callback(action, parts, update, context, query, DEV_MENU, DEV_WAIT_TEXT)
    # ---------- 📢 Reklama ----------
    from handlers import ads as ads_ui
    if action in ads_ui.ACTIONS:
        return await ads_ui.handle_dev_callback(action, parts, update, context, query, DEV_MENU, DEV_WAIT_TEXT)
    # ---------- 👥 Guruh (kontakt yig'ish / qo'shish) ----------
    from handlers import groups as groups_ui
    if action in groups_ui.ACTIONS:
        return await groups_ui.handle_dev_callback(action, parts, update, context, query, DEV_MENU, DEV_WAIT_TEXT)
    # ---------- 🧪 Loyiha testlari ----------
    if action == "tests":
        await _safe_edit_query(query, "🧪 <b>tests/ papkasi tekshirilmoqda...</b>\nBarcha testlar ishga tushirilmoqda, biroz kuting.", parse_mode="HTML")
        report = await _run_project_tests()
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Qayta sinash", callback_data="dev:tests")],
            [InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:menu")],
        ])
        await _safe_edit_query(query, report, reply_markup=kb, parse_mode="HTML")
        return DEV_MENU

    # ---------- Funksiya sozlamalari ----------
    if action == "func":
        prefix = parts[2]
        await _safe_edit_query(query, _func_menu_text(prefix), reply_markup=_func_menu_keyboard(prefix), parse_mode="HTML")
        return DEV_MENU

    if action == "editprov":
        prefix = parts[2]
        await _safe_edit_query(
            query,
            f"{_esc(config.AI_FUNCTION_LABELS[prefix])} — PROVIDER tanlang:",
            reply_markup=_provider_choice_keyboard(f"dev:func:{prefix}", f"dev:setprov:{prefix}"),
        )
        return DEV_MENU

    if action == "setprov":
        prefix, provider = parts[2], parts[3]
        config.update_ai_field(prefix, "provider", provider)
        await _safe_edit_query(
            query,
            f"✅ PROVIDER — <b>{_esc(provider)}</b> qilib o'rnatildi.\n\n" + _func_menu_text(prefix),
            reply_markup=_func_menu_keyboard(prefix), parse_mode="HTML",
        )
        return DEV_MENU

    if action == "edit":
        prefix, field = parts[2], parts[3]
        context.user_data["dev_action"] = {"type": "func_field", "prefix": prefix, "field": field}
        current = config.AI_FUNCTIONS[prefix].get(field, "")
        shown = _esc(_mask_key(current) if field == "api_key" else (current or "(bo'sh)"))
        await _safe_edit_query(
            query,
            f"{_esc(config.AI_FUNCTION_LABELS[prefix])} — <b>{_FIELD_LABELS[field]}</b>\n"
            f"Joriy qiymat: <code>{shown}</code>\n\n"
            "Yangi qiymatni xabar qilib yuboring.\n"
            "Bo'sh qilish uchun <code>-</code> yuboring.",
            reply_markup=_back_keyboard(f"dev:func:{prefix}"),
            parse_mode="HTML",
        )
        return DEV_WAIT_TEXT

    if action == "bulk":
        await _safe_edit_query(
            query,
            "➕ <b>Barcha modellar</b>\n\nAvval AI turini (provider) tanlang — shu "
            "turdagi BARCHA funksiyalarning modeli birdaniga o'zgaradi:",
            reply_markup=_provider_choice_keyboard("dev:menu", "dev:bulkprov"),
            parse_mode="HTML",
        )
        return DEV_MENU

    if action == "bulkprov":
        provider = parts[2]
        context.user_data["dev_action"] = {"type": "bulk_func_model", "provider": provider}
        affected = [
            config.AI_FUNCTION_LABELS[p] for p, c in config.AI_FUNCTIONS.items() if c.get("provider") == provider
        ]
        affected_txt = "\n".join(f"• {_esc(a)}" for a in affected) or "(hozircha bu provider'da hech qaysi funksiya yo'q)"
        await _safe_edit_query(
            query,
            f"➕ <b>Barcha modellar — {_esc(provider)}</b>\n\n"
            f"Ta'sir qiladigan funksiyalar:\n{affected_txt}\n\n"
            "Yangi model nomini xabar qilib yuboring:",
            reply_markup=_back_keyboard("dev:bulk"),
            parse_mode="HTML",
        )
        return DEV_WAIT_BULK_MODEL

    # ---------- 🔑 AI kalitlari ----------
    if action == "keys":
        await _safe_edit_query(query, _keys_menu_text(), reply_markup=_keys_menu_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action == "keyview":
        provider, idx = parts[2], int(parts[3])
        await _safe_edit_query(query, _key_view_text(provider, idx), reply_markup=_key_view_keyboard(provider, idx), parse_mode="HTML")
        return DEV_MENU

    if action == "keyadd":
        await _safe_edit_query(query, _keyadd_text(), reply_markup=_keyadd_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action == "keyaddprov":
        provider = parts[2]
        context.user_data["dev_action"] = {"type": "add_key", "provider": provider}
        if provider == "cloudflare":
            prompt_text = (
                f"➕ <b>{_esc(_provider_label(provider))}</b>\n\n"
                "Cloudflare uchun oddiy API kalit YETARLI EMAS — Account ID "
                "ham kerak. Ikkalasini quyidagi formatda, ORASIGA IKKI NUQTA "
                "qo'yib, BITTA xabar qilib yuboring:\n"
                "<code>account_id:api_key</code>\n\n"
                "(Account ID va API tokenni dash.cloudflare.com sahifasining "
                "o'ng tomonidagi \"Account ID\" va Workers AI bo'limidan olasiz.)"
            )
        elif provider in config.IMAGE_PROVIDERS:
            prompt_text = (
                f"➕ <b>{_esc(_provider_label(provider))}</b> — yangi API kalitni xabar qilib yuboring.\n"
                "Kalit xabari chatdan avtomatik o'chiriladi. Keyingi qadamda modelni "
                "ro'yxatdan tanlaysiz yoki qo'lda yozasiz."
            )
        else:
            prompt_text = f"➕ <b>{_esc(_provider_label(provider))}</b> — yangi API kalitni xabar qilib yuboring:"
        await _safe_edit_query(query, prompt_text, reply_markup=_back_keyboard("dev:keyadd"), parse_mode="HTML")
        return DEV_WAIT_TEXT

    if action == "keyrepl":
        provider, idx = parts[2], int(parts[3])
        context.user_data["dev_action"] = {"type": "key_field", "provider": provider, "index": idx, "field": "key"}
        await _safe_edit_query(
            query,
            f"🔁 {_esc(_provider_label(provider))} — Kalit #{idx}\nYangi API kalitni xabar qilib yuboring:",
            reply_markup=_back_keyboard(f"dev:keyview:{provider}:{idx}"),
        )
        return DEV_WAIT_TEXT

    if action == "keymodel" and parts[2] in config.IMAGE_PROVIDERS:
        provider, idx = parts[2], int(parts[3])
        await _safe_edit_query(
            query,
            _img_model_picker_text(provider, f"✏️ <b>{_esc(_provider_label(provider))} — Kalit #{idx}</b>: yangi model"),
            reply_markup=_img_model_picker_keyboard(
                provider, f"dev:imgmodel:{provider}:{idx}", f"dev:imgmodelmanual:{provider}:{idx}", f"dev:keyview:{provider}:{idx}"),
            parse_mode="HTML",
        )
        return DEV_MENU

    if action == "keymodel":
        provider, idx = parts[2], int(parts[3])
        context.user_data["dev_action"] = {"type": "key_field", "provider": provider, "index": idx, "field": "model"}
        await _safe_edit_query(
            query,
            f"✏️ {_esc(_provider_label(provider))} — Kalit #{idx}\nYangi model nomini xabar qilib yuboring:",
            reply_markup=_back_keyboard(f"dev:keyview:{provider}:{idx}"),
        )
        return DEV_WAIT_TEXT

    if action == "keydel":
        provider, idx = parts[2], int(parts[3])
        config.delete_key(provider, idx)
        await _safe_edit_query(
            query, "🗑 O'chirildi.\n\n" + _keys_menu_text(), reply_markup=_keys_menu_keyboard(), parse_mode="HTML"
        )
        return DEV_MENU

    if action == "keybulk":
        await _safe_edit_query(
            query,
            "🔀 <b>Modellarni o'zgartirish</b>\n\nQaysi AI turi?",
            reply_markup=_keybulk_keyboard(), parse_mode="HTML",
        )
        return DEV_MENU

    if action == "keybulkprov":
        provider = parts[2]
        await _safe_edit_query(
            query,
            f"🔀 <b>{_esc(_provider_label(provider))}</b> — qaysi kalitlar o'zgartirilsin?",
            reply_markup=_keybulk_scope_keyboard(provider), parse_mode="HTML",
        )
        return DEV_MENU

    if action == "keybulkscope":
        provider, scope = parts[2], parts[3]
        context.user_data["dev_action"] = {"type": "bulk_pool_model", "provider": provider, "scope": scope}
        await _safe_edit_query(
            query,
            f"🔀 {_esc(_provider_label(provider))} — {_SCOPE_LABELS.get(scope, scope)} kalitlar uchun "
            "yangi model nomini xabar qilib yuboring:",
            reply_markup=_back_keyboard(f"dev:keybulkprov:{provider}"),
        )
        return DEV_WAIT_BULK_MODEL


    # ---------- 🎨 Rasm provayderlari: model tanlash / tekshirish / test ----------
    if action == "imgadd":  # dev:imgadd:<provider>:<model_index>
        provider, mi = parts[2], int(parts[3])
        pending = context.user_data.get("dev_pending_img_key") or {}
        model = _img_model_by_index(provider, mi)
        if pending.get("provider") != provider or not pending.get("key") or not model:
            await _safe_edit_query(
                query, "⚠️ Kalit topilmadi (bot qayta ishga tushgan bo'lishi mumkin). Kalitni qaytadan qo'shing.\n\n"
                + _keys_menu_text(), reply_markup=_keys_menu_keyboard(), parse_mode="HTML")
            return DEV_MENU
        context.user_data.pop("dev_pending_img_key", None)
        idx = config.add_key(provider, pending["key"], model)
        await _safe_edit_query(
            query,
            f"✅ {_esc(_provider_label(provider))} kalit #{idx} qo'shildi (model: <code>{_esc(model)}</code>).\n"
            "\"🩺 Kalitlarni tekshirish\" orqali balans va modelni tekshiring.\n\n" + _keys_menu_text(),
            reply_markup=_keys_menu_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action == "imgaddmanual":  # dev:imgaddmanual:<provider>
        provider = parts[2]
        context.user_data["dev_action"] = {"type": "add_key_model", "provider": provider}
        await _safe_edit_query(
            query, f"✍️ <b>{_esc(_provider_label(provider))}</b> — model nomini xabar qilib yuboring "
                   "(masalan <code>flux-2-pro</code> yoki <code>sd3.5-large</code>):",
            reply_markup=_back_keyboard("dev:keyadd"), parse_mode="HTML")
        return DEV_WAIT_TEXT

    if action == "imgmodel":  # dev:imgmodel:<provider>:<key_idx>:<model_index>
        provider, idx, mi = parts[2], int(parts[3]), int(parts[4])
        model = _img_model_by_index(provider, mi)
        if model:
            config.update_key_field(provider, idx, "model", model)
        await _safe_edit_query(
            query, ("✅ Model yangilandi.\n\n" if model else "⚠️ Model topilmadi.\n\n") + _key_view_text(provider, idx),
            reply_markup=_key_view_keyboard(provider, idx), parse_mode="HTML")
        return DEV_MENU

    if action == "imgmodelmanual":  # dev:imgmodelmanual:<provider>:<key_idx>
        provider, idx = parts[2], int(parts[3])
        context.user_data["dev_action"] = {"type": "key_field", "provider": provider, "index": idx, "field": "model"}
        await _safe_edit_query(
            query, f"✍️ {_esc(_provider_label(provider))} — Kalit #{idx}\nYangi model nomini xabar qilib yuboring:",
            reply_markup=_back_keyboard(f"dev:keyview:{provider}:{idx}"), parse_mode="HTML")
        return DEV_WAIT_TEXT

    if action == "keycheck1":  # bitta kalitni tekshirish
        provider, idx = parts[2], int(parts[3])
        pool = config.KEY_POOLS.get(provider, [])
        if not (1 <= idx <= len(pool)):
            await _safe_edit_query(query, "⚠️ Bu kalit topilmadi.", reply_markup=_keys_menu_keyboard())
            return DEV_MENU
        entry = pool[idx - 1]
        await _safe_edit_query(query, "🩺 Tekshirilmoqda, biroz kuting...")
        status, detail = await ai_clients.test_key(provider, entry.get("key", ""), entry.get("model", ""), index=idx)
        icon, text = _STATUS_ICONS.get(status, "⚠️"), _STATUS_TEXT.get(status, status)
        report = f"🩺 {icon} <b>{_esc(text)}</b>" + (f"\n<i>{_esc(detail)}</i>" if detail else "")
        await _safe_edit_query(query, report + "\n\n" + _key_view_text(provider, idx),
                               reply_markup=_key_view_keyboard(provider, idx), parse_mode="HTML")
        return DEV_MENU

    if action == "keyimgtest":  # haqiqiy (pullik) test rasm
        provider, idx = parts[2], int(parts[3])
        pool = config.KEY_POOLS.get(provider, [])
        if provider not in config.IMAGE_PROVIDERS or not (1 <= idx <= len(pool)):
            await _safe_edit_query(query, "⚠️ Bu kalit topilmadi.", reply_markup=_keys_menu_keyboard())
            return DEV_MENU
        entry = pool[idx - 1]
        _, cost_txt = image_clients.estimate_cost(provider, entry.get("model", ""), 1)
        await _safe_edit_query(query, f"🧪 Test rasm yaratilmoqda (taxminiy xarajat: {_esc(cost_txt)})...", parse_mode="HTML")
        res = await image_clients.generate_image(
            provider, entry.get("key", ""), entry.get("model", ""),
            "Flat vector illustration of an open book and a glowing light bulb on a desk, "
            "clean educational style, white background", aspect="1:1", use_cache=False)
        if res.ok:
            try:
                await context.bot.send_photo(
                    chat_id=query.message.chat_id, photo=io.BytesIO(res.data),
                    caption=f"🧪 {_provider_label(provider)} / {entry.get('model')} — test rasm"
                            + (f" (narx: {res.cost_credits:g} kredit)" if res.cost_credits is not None else ""))
                msg = "✅ Test rasm yaratildi va yuborildi."
            except Exception as exc:
                msg = f"⚠️ Rasm yaratildi, lekin Telegramga yuborib bo'lmadi: {_esc(type(exc).__name__)}"
        else:
            msg = f"❌ {_esc(_STATUS_TEXT.get(res.status, res.status))}: {_esc(res.detail)}"
        await _safe_edit_query(query, msg + "\n\n" + _key_view_text(provider, idx),
                               reply_markup=_key_view_keyboard(provider, idx), parse_mode="HTML")
        return DEV_MENU

    # ---------- 🖼 Kurs ishi rasmlari: admin standartlari ----------
    if action == "cwimg":
        await _safe_edit_query(query, _cwimg_menu_text(), reply_markup=_cwimg_menu_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action in ("cwimgtoggle", "cwimgprov", "cwimgcount", "cwimgmodel"):
        d = config.COURSE_IMAGE_DEFAULTS
        if action == "cwimgtoggle":
            config.update_course_image_defaults(enabled=not d["enabled"])
        elif action == "cwimgprov":
            config.update_course_image_defaults(provider=parts[2], model="")  # model provayderga bog'liq
        elif action == "cwimgcount":
            config.update_course_image_defaults(count=int(parts[2]))
        else:  # cwimgmodel:<model_index>
            model = _img_model_by_index(d["provider"], int(parts[2]))
            config.update_course_image_defaults(model=model)
        await _safe_edit_query(query, _cwimg_menu_text(), reply_markup=_cwimg_menu_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action == "cwimgmodelmenu":
        provider = config.COURSE_IMAGE_DEFAULTS["provider"]
        if provider == "auto":
            await _safe_edit_query(query, _cwimg_menu_text(), reply_markup=_cwimg_menu_keyboard(), parse_mode="HTML")
            return DEV_MENU
        await _safe_edit_query(
            query, _img_model_picker_text(provider, "🧩 <b>Kurs ishi rasmlari — model</b>"),
            reply_markup=_img_model_picker_keyboard(provider, "dev:cwimgmodel", "dev:cwimg", "dev:cwimg"),
            parse_mode="HTML")
        return DEV_MENU

    # ---------- ☁️ GitHub ----------
    if action == "github":
        await _safe_edit_query(
            query, _github_menu_text(), reply_markup=_github_menu_keyboard(), parse_mode="HTML"
        )
        return DEV_MENU

    if action == "gh":
        sub = parts[2] if len(parts) > 2 else ""
        if sub == "repos":
            await _safe_edit_query(query, "☁️ <b>Repositorilar olinmoqda...</b>", parse_mode="HTML")
            try:
                repos = await asyncio.to_thread(github_dev.list_repositories)
                context.user_data["github_repos"] = repos
                if not repos:
                    await _safe_edit_query(
                        query,
                        "📦 <b>Repositorilar</b>\n\n❗ Token kira oladigan repository topilmadi.",
                        reply_markup=_github_menu_keyboard(), parse_mode="HTML",
                    )
                else:
                    text = "📦 <b>GitHub repositorilari</b>\n\n"
                    text += "\n".join(
                        f"{i+1}. {'🔒' if r['private'] else '🌐'} <code>{_esc(r['full_name'])}</code>"
                        for i, r in enumerate(repos)
                    )
                    text += f"\n\nJami: <b>{len(repos)}</b> ta. Keraklisini tanlang:"
                    if len(text) > 4096:
                        text = f"📦 <b>GitHub repositorilari</b>\n\nJami: <b>{len(repos)}</b> ta.\nKeraklisini pastdagi tugmalardan tanlang."
                    await _safe_edit_query(
                        query, text, reply_markup=_github_repo_keyboard(repos), parse_mode="HTML"
                    )
            except Exception as exc:
                await _github_error(context, exc)
            return DEV_MENU

        if sub == "repo":
            idx = int(parts[3])
            repos = context.user_data.get("github_repos") or []
            if not (0 <= idx < len(repos)):
                await _github_error(context, github_dev.GitHubDevError("Repository ro'yxati eskirgan. Yangilang."), "dev:gh:repos")
                return DEV_MENU
            repo_info = repos[idx]
            repo = repo_info["full_name"]
            branch = repo_info.get("default_branch") or "main"
            context.user_data["github_repo"] = repo
            context.user_data["github_branch"] = branch
            context.user_data["github_path"] = ""
            context.user_data["github_file"] = None
            await _safe_edit_query(query, f"📦 <b>{_esc(repo)}</b>\n\n📁 Repository ochilmoqda...", parse_mode="HTML")
            try:
                await _github_open_path(context, "")
            except Exception as exc:
                await _github_error(context, exc, "dev:gh:repos")
            return DEV_MENU

        if sub == "page":
            page_value = parts[3] if len(parts) > 3 else "0"
            items = context.user_data.get("github_items") or []
            if page_value != "stay":
                try:
                    page = int(page_value)
                except (TypeError, ValueError):
                    page = 0
                pages = max(1, (len(items) + _GITHUB_ITEMS_PER_PAGE - 1) // _GITHUB_ITEMS_PER_PAGE)
                page = max(0, min(page, pages - 1))
                context.user_data["github_page"] = page
            else:
                page = int(context.user_data.get("github_page", 0) or 0)
            repo = context.user_data.get("github_repo", "")
            path_value = context.user_data.get("github_path", "")
            await _safe_edit_query(
                query, _github_path_text(repo, path_value, items, page),
                reply_markup=_github_path_keyboard(repo, path_value, items, page),
                parse_mode="HTML",
            )
            return DEV_MENU

        if sub == "item":
            idx = int(parts[3])
            items = context.user_data.get("github_items") or []
            if not (0 <= idx < len(items)):
                await _github_error(context, github_dev.GitHubDevError("Papka ro'yxati eskirgan. Yangilang."), "dev:gh:repos")
                return DEV_MENU
            item = items[idx]
            if item["type"] == "dir":
                context.user_data["github_path"] = item["path"]
                try:
                    await _github_open_path(context, item["path"])
                except Exception as exc:
                    await _github_error(context, exc)
                return DEV_MENU
            if item["type"] != "file":
                await _safe_edit_query(query, "⚠️ Bu obyekt matnli fayl sifatida ochilmaydi.", reply_markup=_github_path_keyboard(
                    context.user_data.get("github_repo", ""), context.user_data.get("github_path", ""), items
                ))
                return DEV_MENU
            context.user_data["github_file"] = item["path"]
            await _safe_edit_query(query, "📄 Fayl o'qilmoqda...", parse_mode="HTML")
            try:
                await _github_send_file_view(update, context)
            except Exception as exc:
                await _github_error(context, exc)
            return DEV_MENU

        if sub == "file":
            try:
                await _github_send_file_view(update, context)
            except Exception as exc:
                await _github_error(context)
            return DEV_MENU

        if sub == "backfile":
            path_value = context.user_data.get("github_path") or ""
            try:
                await _github_open_path(context, path_value)
            except Exception as exc:
                await _github_error(context)
            return DEV_MENU

        if sub == "up":
            current = context.user_data.get("github_path") or ""
            parent = current.rsplit("/", 1)[0] if "/" in current else ""
            try:
                await _github_open_path(context, parent)
            except Exception as exc:
                await _github_error(context)
            return DEV_MENU

        if sub == "zip":
            repo = context.user_data.get("github_repo")
            target_path = context.user_data.get("github_path") or ""
            if not repo:
                await _github_error(context, github_dev.GitHubDevError("Repository tanlanmagan."), "dev:github")
                return DEV_MENU
            context.user_data["dev_action"] = {"type": "github_zip_upload", "target_path": target_path}
            target_label = f"<code>/{_esc(target_path)}</code>" if target_path else "<code>/</code>"
            await _safe_edit_query(
                query,
                "📤 <b>ZIP loyihani GitHub'ga yuklash</b>\n\n"
                f"📦 Repository: <code>{_esc(repo)}</code>\n"
                f"📁 Belgilangan joy: {target_label}\n\n"
                "ZIP faylni yuboring. ZIP ichidagi fayllar shu joyga joylanadi.\n"
                "• ZIP'dagi mavjud fayl → GitHub'dagi eski fayl o'rniga yangisi yoziladi.\n"
                "• ZIP'dagi yangi fayl → qo'shiladi.\n"
                "• ZIP'da yo'q fayllar → <b>o'chirilmaydi va o'z holicha qoladi.</b>\n"
                "• Bitta umumiy loyiha papkasi bo'lsa (masalan <code>project-main/</code>), u avtomatik olib tashlanadi.\n\n"
                "⚠️ O'zgarishlar bitta GitHub commit sifatida qo'llanadi.",
                reply_markup=_back_keyboard("dev:gh:file"),
            )
            return DEV_WAIT_GITHUB

        if sub == "new":
            context.user_data["dev_action"] = {"type": "github_new_path"}
            await _safe_edit_query(
                query,
                "➕ <b>Yangi fayl</b>\n\n"
                "Avval fayl yo'lini yuboring.\n"
                "Masalan: <code>papka_nomi/fayil_nomi.py</code>\n\n"
                "So'ng fayl mazmunini yuborasiz. Yangi papkalar kerak bo'lsa, GitHub ularni avtomatik yaratadi.",
                reply_markup=_back_keyboard("dev:gh:file"),
            )
            return DEV_WAIT_GITHUB

        if sub == "edit":
            repo = context.user_data.get("github_repo")
            file_path = context.user_data.get("github_file")
            if not repo or not file_path:
                await _github_error(context, github_dev.GitHubDevError("Fayl tanlanmagan."), "dev:github")
                return DEV_MENU
            context.user_data["dev_action"] = {"type": "github_edit", "repo": repo, "path": file_path}
            await _safe_edit_query(
                query,
                f"✏️ <b>Faylni tahrirlash</b>\n\n<code>{_esc(file_path)}</code>\n\n"
                "Yangi <b>to'liq</b> fayl mazmunini yuboring.\n"
                "Katta fayl bo'lsa uni Telegram hujjati (.py/.js/.txt va hokazo) sifatida yuborishingiz mumkin.\n\n"
                "⚠️ Yuborilgan mazmun GitHub'dagi eski mazmunni to'liq almashtiradi.",
                reply_markup=_back_keyboard("dev:gh:file"),
            )
            return DEV_WAIT_GITHUB

        if sub == "delete":
            file_path = context.user_data.get("github_file")
            await _safe_edit_query(
                query,
                f"🗑 <b>Faylni o'chirish</b>\n\n<code>{_esc(file_path or '')}</code>\n\n"
                "⚠️ Bu amal GitHub'da darhol commit qilinadi. Davom etasizmi?",
                reply_markup=_github_confirm_delete_keyboard(),
            )
            return DEV_MENU

        if sub == "delete_yes":
            repo = context.user_data.get("github_repo")
            file_path = context.user_data.get("github_file")
            branch = context.user_data.get("github_branch") or "main"
            if not repo or not file_path:
                await _github_error(context, github_dev.GitHubDevError("Fayl tanlanmagan."), "dev:github")
                return DEV_MENU
            await _safe_edit_query(query, "🗑 GitHub'dan o'chirilmoqda...", parse_mode="HTML")
            try:
                await asyncio.to_thread(
                    github_dev.delete_file, repo, file_path, branch, context.user_data.get("github_sha")
                )
                await _safe_edit_query(
                    query,
                    f"✅ <b>Fayl o'chirildi.</b>\n\n<code>{_esc(file_path)}</code>",
                    reply_markup=_back_keyboard("dev:gh:backfile"),
                    parse_mode="HTML",
                )
            except Exception as exc:
                await _github_error(context, exc, "dev:gh:file")
            return DEV_MENU

        if sub == "deldir":
            idx = int(parts[3])
            items = context.user_data.get("github_items") or []
            if not (0 <= idx < len(items)) or items[idx]["type"] != "dir":
                await _github_error(context, github_dev.GitHubDevError("Papka ro'yxati eskirgan. Yangilang."), "dev:gh:backfile")
                return DEV_MENU
            item = items[idx]
            context.user_data["github_del_dir_path"] = item["path"]
            context.user_data["github_del_dir_name"] = item["name"]
            await _safe_edit_query(
                query,
                f"🗑 <b>Papkani o'chirish</b>\n\n📁 <code>{_esc(item['path'])}</code>\n\n"
                "⚠️ Bu papka ichidagi <b>barcha fayllar va ichki papkalar</b> "
                "GitHub'dan o'chiriladi. Repository'dagi boshqa hech narsaga tegilmaydi. "
                "Bu amal darhol commit qilinadi. Davom etasizmi?",
                reply_markup=_github_confirm_deldir_keyboard(),
            )
            return DEV_MENU

        if sub == "deldir_yes":
            repo = context.user_data.get("github_repo")
            branch = context.user_data.get("github_branch") or "main"
            dir_path = context.user_data.get("github_del_dir_path")
            if not repo or not dir_path:
                await _github_error(context, github_dev.GitHubDevError("Papka tanlanmagan."), "dev:github")
                return DEV_MENU
            await _safe_edit_query(query, "🗑 Papka GitHub'dan o'chirilmoqda...", parse_mode="HTML")
            try:
                result = await asyncio.to_thread(github_dev.delete_directory, repo, dir_path, branch)
                parent = dir_path.rsplit("/", 1)[0] if "/" in dir_path else ""
                context.user_data.pop("github_del_dir_path", None)
                context.user_data.pop("github_del_dir_name", None)
                items = await asyncio.to_thread(github_dev.list_directory, repo, parent, branch)
                context.user_data["github_path"] = parent
                context.user_data["github_items"] = items
                await _safe_edit_query(
                    query,
                    f"✅ <b>Papka o'chirildi:</b> <code>{_esc(dir_path)}</code>\n"
                    f"🗑 {result['deleted_files']} ta fayl o'chirildi. Boshqa hech narsaga tegilmadi.\n\n"
                    + _github_path_text(repo, parent, items, 0),
                    reply_markup=_github_path_keyboard(repo, parent, items, 0),
                    parse_mode="HTML",
                )
            except Exception as exc:
                await _github_error(context, exc, "dev:gh:backfile")
            return DEV_MENU

    # ---------- ☁️ RENDER ----------
    if action == "render":
        accounts = config.RENDER_ACCOUNTS
        if not accounts:
            await _safe_edit_query(
                query,
                "☁️ <b>RENDER</b>\n\n❌ Hech qanday Render API kaliti sozlanmagan.\n\n"
                "Render Dashboard → Account Settings → API Keys orqali API Key yarating "
                "va Render Environment Variables'ga <code>RENDER_API_KEY</code> nomi bilan qo'ying.\n\n"
                "Yana bir nechta hisob ulash uchun <code>RENDER_API_KEY2</code>, "
                "<code>RENDER_API_KEY3</code>, ... kabi ketma-ket raqamlangan nomlar bilan "
                "qo'shimcha kalitlar qo'shishingiz mumkin.",
                reply_markup=_back_keyboard("dev:menu"), parse_mode="HTML",
            )
            return DEV_MENU
        await _safe_edit_query(query, "☁️ Render servislar olinmoqda...", parse_mode="HTML")
        try:
            services: list[dict] = []
            accounts_map: dict[str, str] = {}
            errors: list[str] = []
            for account in accounts:
                try:
                    acc_services = await render_api.list_services(account["key"], owner_id=account.get("owner_id", ""))
                except Exception as exc:
                    errors.append(f"{account['label']}: {render_api.human_error(exc)}")
                    continue
                for svc in acc_services:
                    svc["_render_account_label"] = account["label"]
                    sid = str(svc.get("id", ""))
                    if sid:
                        accounts_map[sid] = account["id"]
                    services.append(svc)
            context.user_data["render_service_accounts"] = accounts_map
            default_ids = {a["service_id"] for a in accounts if a.get("service_id")}
            if default_ids:
                services.sort(key=lambda item: str(item.get("id", "")) not in default_ids)
            menu_text = _render_menu_text(services, accounts)
            if errors:
                menu_text += "\n\n⚠️ " + "\n⚠️ ".join(_esc(e) for e in errors)
            await _safe_edit_query(
                query, menu_text,
                reply_markup=_render_service_keyboard(services, multi_account=len(accounts) > 1), parse_mode="HTML",
            )
        except Exception as exc:
            await _render_api_error(query, exc)
        return DEV_MENU

    if action == "rsvc":
        service_id = parts[2]
        await _safe_edit_query(query, "☁️ Servis ma'lumotlari olinmoqda...", parse_mode="HTML")
        try:
            account = _render_account_for_service(context, service_id)
            api_key = _render_api_key_for_service(context, service_id)
            service = await render_api.get_service(api_key, service_id)
            if account:
                service["_render_account_label"] = account["label"]
            context.user_data["render_service"] = service
            await _safe_edit_query(
                query, _render_service_text(service),
                reply_markup=_render_service_keyboard_for(service), parse_mode="HTML",
            )
        except Exception as exc:
            await _render_api_error(query, exc)
        return DEV_MENU

    if action == "rkeep":
        service_id = parts[2]
        try:
            service = context.user_data.get("render_service")
            if not isinstance(service, dict) or str(service.get("id", "")) != service_id:
                api_key = _render_api_key_for_service(context, service_id)
                service = await render_api.get_service(api_key, service_id)
                account = _render_account_for_service(context, service_id)
                if account:
                    service["_render_account_label"] = account["label"]
                context.user_data["render_service"] = service
            if storage.get_keepalive(service_id):
                storage.remove_keepalive(service_id)
                render_keepalive.forget(service_id)
                note = "😴 <b>Uxlamaslik o'chirildi.</b>"
            else:
                url = render_api.get_public_url(service)
                if not url:
                    await _safe_edit_query(
                        query,
                        "❌ Bu servisning ochiq (public) URL manzili yo'q (worker/cron/private servis), "
                        "shuning uchun ping yuborib bo'lmaydi.",
                        reply_markup=_back_keyboard(f"dev:rsvc:{service_id}"), parse_mode="HTML",
                    )
                    return DEV_MENU
                storage.set_keepalive(service_id, _render_service_name(service), url)
                render_keepalive.start()  # allaqachon ishlayotgan bo'lsa e'tiborsiz qoldiriladi
                # Birinchi pingni darhol yuboramiz (menyuni kutdirmasdan, fonda).
                context.application.create_task(render_keepalive.ping_now(service_id))
                note = "😴 <b>Uxlamaslik yoqildi.</b> Servisga har 5 daqiqada ping yuboriladi."
            await _safe_edit_query(
                query, note + "\n\n" + _render_service_text(service),
                reply_markup=_render_service_keyboard_for(service), parse_mode="HTML",
            )
        except Exception as exc:
            await _render_api_error(query, exc, f"dev:rsvc:{service_id}")
        return DEV_MENU

    if action == "rdeploy":
        service_id = parts[2]
        import cancel_registry
        running = cancel_registry.active_jobs(exclude=asyncio.current_task())
        if running:
            unique_users = sorted({uid for _, uid in running})
            await _safe_edit_query(query,
                "⛔ <b>Deploy to'xtatildi.</b>\n\nHozir bot foydalanuvchi topshirig'ini bajaryapti. "
                f"Faol topshiriqlar: <b>{len(running)}</b> ta.\n"
                "Topshiriqlar tugagach deployni qayta bosing.",
                reply_markup=_back_keyboard(f"dev:rsvc:{service_id}"), parse_mode="HTML")
            logger.info("Render deploy bloklandi: %d faol user update", len(running))
            return DEV_MENU
        await _safe_edit_query(query, "🚀 Deploy ishga tushirilmoqda...", parse_mode="HTML")
        try:
            api_key = _render_api_key_for_service(context, service_id)
            deploy = await render_api.trigger_deploy(api_key, service_id)
            deploy_id = str(deploy.get("id") or "")
            if deploy_id:
                service = context.user_data.get("render_service") or {}
                service_name = str(service.get("name") or service.get("serviceDetails", {}).get("name") or service_id)
                storage.add_render_pending_deploy(service_id, deploy_id, service_name)
                context.application.create_task(_watch_render_deploy(context.application, api_key, service_id, deploy_id, service_name))
            status = deploy.get("status") or "queued"
            await _safe_edit_query(
                query,
                f"✅ <b>Deploy ishga tushdi.</b>\n\nHolat: <code>{_esc(status)}</code>\n"
                f"Deploy ID: <code>{_esc(deploy.get('id') or '—')}</code>",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("📋 Deploylar", callback_data=f"dev:rdeploys:{service_id}"),
                     InlineKeyboardButton("📋 Loglar", callback_data=f"dev:rlogs:{service_id}:all")],
                    [InlineKeyboardButton("⬅️ Servis", callback_data=f"dev:rsvc:{service_id}")],
                ]), parse_mode="HTML",
            )
        except Exception as exc:
            await _render_api_error(query, exc, f"dev:rsvc:{service_id}")
        return DEV_MENU

    if action == "rdeployclear":
        service_id = parts[2]
        import cancel_registry
        running = cancel_registry.active_jobs(exclude=asyncio.current_task())
        if running:
            await _safe_edit_query(query,
                "⛔ <b>Deploy to'xtatildi.</b>\n\nBot hozir foydalanuvchi topshirig'ini bajaryapti. "
                f"Faol topshiriqlar: <b>{len(running)}</b> ta. Tugagach qayta urinib ko'ring.",
                reply_markup=_back_keyboard(f"dev:rsvc:{service_id}"), parse_mode="HTML")
            return DEV_MENU
        await _safe_edit_query(query, "🧹🚀 Cache tozalanib deploy qilinmoqda...", parse_mode="HTML")
        try:
            api_key = _render_api_key_for_service(context, service_id)
            deploy = await render_api.trigger_deploy(api_key, service_id, clear_cache=True)
            deploy_id = str(deploy.get("id") or "")
            if deploy_id:
                service = context.user_data.get("render_service") or {}
                service_name = str(service.get("name") or service_id)
                storage.add_render_pending_deploy(service_id, deploy_id, service_name)
                context.application.create_task(_watch_render_deploy(context.application, api_key, service_id, deploy_id, service_name))
            await _safe_edit_query(
                query,
                "✅ <b>Cache tozalangan deploy ishga tushdi.</b>\n\n"
                f"Holat: <code>{_esc(deploy.get('status') or 'queued')}</code>\n"
                f"Deploy ID: <code>{_esc(deploy.get('id') or '—')}</code>",
                reply_markup=_back_keyboard(f"dev:rsvc:{service_id}"), parse_mode="HTML",
            )
        except Exception as exc:
            await _render_api_error(query, exc, f"dev:rsvc:{service_id}")
        return DEV_MENU

    if action == "rcancel":
        service_id, deploy_id = parts[2], parts[3]
        await _safe_edit_query(query, "🛑 Deploy bekor qilinmoqda...", parse_mode="HTML")
        try:
            api_key = _render_api_key_for_service(context, service_id)
            await render_api.cancel_deploy(api_key, service_id, deploy_id)
            await _safe_edit_query(
                query, f"✅ <b>Deploy bekor qilindi.</b>\n\nID: <code>{_esc(deploy_id)}</code>",
                reply_markup=_back_keyboard(f"dev:rdeploys:{service_id}"), parse_mode="HTML",
            )
        except Exception as exc:
            await _render_api_error(query, exc, f"dev:rdeploys:{service_id}")
        return DEV_MENU

    if action == "rrestart":
        service_id = parts[2]
        await _safe_edit_query(query, "🔄 Servis restart qilinmoqda...", parse_mode="HTML")
        try:
            api_key = _render_api_key_for_service(context, service_id)
            await render_api.restart_service(api_key, service_id)
            await _safe_edit_query(
                query, "✅ <b>Restart buyrug'i Render'ga yuborildi.</b>",
                reply_markup=_back_keyboard(f"dev:rsvc:{service_id}"), parse_mode="HTML",
            )
        except Exception as exc:
            await _render_api_error(query, exc, f"dev:rsvc:{service_id}")
        return DEV_MENU

    if action == "rsuspend":
        service_id = parts[2]
        await _safe_edit_query(query, "⏸️ Servis to'xtatilmoqda...", parse_mode="HTML")
        try:
            api_key = _render_api_key_for_service(context, service_id)
            await render_api.suspend_service(api_key, service_id)
            await _safe_edit_query(query, "✅ <b>Servis suspend qilindi.</b>", reply_markup=_back_keyboard(f"dev:rsvc:{service_id}"), parse_mode="HTML")
        except Exception as exc:
            await _render_api_error(query, exc, f"dev:rsvc:{service_id}")
        return DEV_MENU

    if action == "rresume":
        service_id = parts[2]
        await _safe_edit_query(query, "▶️ Servis tiklanmoqda...", parse_mode="HTML")
        try:
            api_key = _render_api_key_for_service(context, service_id)
            await render_api.resume_service(api_key, service_id)
            await _safe_edit_query(query, "✅ <b>Servis resume qilindi.</b>", reply_markup=_back_keyboard(f"dev:rsvc:{service_id}"), parse_mode="HTML")
        except Exception as exc:
            await _render_api_error(query, exc, f"dev:rsvc:{service_id}")
        return DEV_MENU

    if action == "rsettings":
        service_id = parts[2]
        await _safe_edit_query(query, "⚙️ Render sozlamalari olinmoqda...", parse_mode="HTML")
        try:
            api_key = _render_api_key_for_service(context, service_id)
            service = await render_api.get_service(api_key, service_id)
            env_vars = await render_api.list_env_vars(api_key, service_id)
            await _safe_edit_query(
                query, _render_settings_text(service, env_vars),
                reply_markup=_render_settings_keyboard(service), parse_mode="HTML",
            )
        except Exception as exc:
            await _render_api_error(query, exc, f"dev:rsvc:{service_id}")
        return DEV_MENU

    if action == "rrepo":
        service_id = parts[2]
        account = _render_account_for_service(context, service_id)
        current = context.user_data.get("render_service") or {}
        current_repo = current.get("repo") if str(current.get("id", "")) == str(service_id) else None
        context.user_data["dev_action"] = {
            "type": "render_repo_change",
            "service_id": service_id,
            "account_id": account["id"] if account else "",
        }
        await _safe_edit_query(
            query,
            "🔁 <b>Repo almashtirish</b>\n\n"
            + (f"Hozirgi repo: <code>{_esc(current_repo)}</code>\n\n" if current_repo else "")
            + "Yangi repozitori manzilini yuboring. Masalan:\n"
            "<code>https://github.com/owner/repo</code>\n"
            "<code>https://github.com/owner/repo/tree/dev</code> (branch bilan)\n"
            "<code>owner/repo</code>\n\n"
            "Branch ko'rsatilmasa, repozitoriyning asosiy (default) branchi olinadi.\n"
            "⚠️ Render hisobingiz shu repoga GitHub orqali ruxsatga ega bo'lishi kerak.",
            reply_markup=_back_keyboard(f"dev:rsvc:{service_id}"), parse_mode="HTML",
        )
        return DEV_WAIT_TEXT

    if action == "renvadd":
        service_id = parts[2]
        account = _render_account_for_service(context, service_id)
        context.user_data["dev_action"] = {
            "type": "render_env_upsert",
            "service_id": service_id,
            "account_id": account["id"] if account else "",
        }
        await _safe_edit_query(
            query,
            "🔐 <b>Environment variable qo'shish/o'zgartirish</b>\n\n"
            "Shu formatda yuboring:\n<code>KEY=VALUE</code>\n\n"
            "Masalan: <code>RENDER_LOG_PDF_HOURS=24</code>\n"
            "Xabar qayta ishlangach Telegramdan o'chiriladi.",
            reply_markup=_back_keyboard(f"dev:rsettings:{service_id}"), parse_mode="HTML",
        )
        return DEV_WAIT_TEXT

    if action == "renvdel":
        service_id = parts[2]
        account = _render_account_for_service(context, service_id)
        context.user_data["dev_action"] = {
            "type": "render_env_delete",
            "service_id": service_id,
            "account_id": account["id"] if account else "",
        }
        await _safe_edit_query(
            query,
            "🗑 <b>Environment variable o'chirish</b>\n\n"
            "O'chiriladigan KEY nomini yuboring.\nMasalan: <code>TEST_KEY</code>\n\n"
            "⚠️ Bu amal Render'dagi qiymatni darhol o'chiradi; keyin deploy qilish kerak bo'lishi mumkin.",
            reply_markup=_back_keyboard(f"dev:rsettings:{service_id}"), parse_mode="HTML",
        )
        return DEV_WAIT_TEXT

    if action == "renvpdf":
        service_id = parts[2]
        await _safe_edit_query(query, "📄 <b>ENV PDF tayyorlanmoqda...</b>\nRender'dan barcha o'zgaruvchilar olinmoqda.", parse_mode="HTML")
        try:
            api_key = _render_api_key_for_service(context, service_id)
            service = await render_api.get_service(api_key, service_id)
            env_items = await render_api.list_env_vars_all(api_key, service_id)
            if not env_items:
                await _safe_edit_query(
                    query, "ℹ️ Bu servisda environment variable yo'q — PDF qilinadigan narsa topilmadi.",
                    reply_markup=_back_keyboard(f"dev:rsettings:{service_id}"), parse_mode="HTML",
                )
                return DEV_MENU
            pdf_bytes, info = await asyncio.to_thread(render_env_pdf.build_env_pdf, service, env_items)
            missing_note = (
                f"\n⚠️ Qiymati berilmagani uchun tushib qolgan: {', '.join(info['missing'][:10])}"
                if info["missing"] else ""
            )
            settings_note = (
                "\n⚙️ Render sozlamalari: " + ", ".join(render_env_pdf.SETTING_LABELS[k] for k in info["settings"])
                if info.get("settings") else ""
            )
            await context.bot.send_document(
                chat_id=update.effective_chat.id,
                document=io.BytesIO(pdf_bytes),
                filename=render_env_pdf.safe_filename(service),
                caption=(
                    f"🔐 {_render_service_name(service)} — ENV PDF\n"
                    f"🧾 Jami: {info['count']} ta{settings_note}\n"
                    "⚠️ Ichida MAXFIY kalitlar bor. Begonaga bermang, ishlatib bo'lgach Telegramdan o'chiring."
                    f"{missing_note}"
                )[:1000],
            )
            await _safe_edit_query(
                query, "✅ <b>ENV PDF tayyor va yuborildi.</b>",
                reply_markup=_back_keyboard(f"dev:rsettings:{service_id}"), parse_mode="HTML",
            )
        except Exception as exc:
            await _render_api_error(query, exc, f"dev:rsettings:{service_id}")
        return DEV_MENU

    if action == "renvpdfup":
        service_id = parts[2]
        account = _render_account_for_service(context, service_id)
        context.user_data["dev_action"] = {
            "type": "render_env_pdf_import",
            "service_id": service_id,
            "account_id": account["id"] if account else "",
        }
        await _safe_edit_query(
            query,
            "📥 <b>ENV PDF yuklash</b>\n\n"
            "«📄 ENV'larni PDF qilish» orqali olingan <b>PDF faylni</b> shu yerga yuboring.\n"
            "PDF'dagi barcha environment variable'lar shu servisga o'rnatiladi "
            "(mavjud bo'lsa qiymati almashtiriladi; PDF'da yo'q o'zgaruvchilar o'chirilmaydi). "
            "PDF'da <b>Build Command</b> / <b>Start Command</b> bo'lsa, ular ham servisga o'rnatiladi.\n\n"
            "Xavfsizlik uchun yuborilgan PDF xabari chatdan o'chiriladi.",
            reply_markup=_back_keyboard(f"dev:rsettings:{service_id}"), parse_mode="HTML",
        )
        return DEV_WAIT_ENVPDF

    if action == "renvpdfgo":
        service_id, mode = parts[2], (parts[3] if len(parts) > 3 else "all")
        pending = context.user_data.pop("env_pdf_pending", None)
        if not pending or pending.get("service_id") != service_id:
            await _safe_edit_query(
                query, "⚠️ Kutilayotgan import topilmadi. PDF'ni qaytadan yuklang.",
                reply_markup=_back_keyboard(f"dev:rsettings:{service_id}"), parse_mode="HTML",
            )
            return DEV_MENU
        entries = pending["entries"]
        skipped_creds: list[str] = []
        if mode == "skip":
            skipped_creds = render_env_pdf.render_credential_keys(entries)
            entries = [(k, v) for k, v in entries if k not in set(skipped_creds)]
        await _apply_env_import(
            context, service_id, pending.get("account_id", ""), entries,
            pending.get("invalid", []), skipped_creds, pending.get("settings") or {},
        )
        return DEV_MENU

    if action == "rautodeploy":
        service_id, value = parts[2], parts[3]
        await _safe_edit_query(query, "⚙️ Auto Deploy sozlanmoqda...", parse_mode="HTML")
        try:
            api_key = _render_api_key_for_service(context, service_id)
            await render_api.update_service(api_key, service_id, {"autoDeploy": value})
            service = await render_api.get_service(api_key, service_id)
            env_vars = await render_api.list_env_vars(api_key, service_id)
            await _safe_edit_query(
                query, "✅ <b>Auto Deploy yangilandi.</b>\n\n" + _render_settings_text(service, env_vars),
                reply_markup=_render_settings_keyboard(service), parse_mode="HTML",
            )
        except Exception as exc:
            await _render_api_error(query, exc, f"dev:rsettings:{service_id}")
        return DEV_MENU

    if action == "rdeploys":
        service_id = parts[2]
        await _safe_edit_query(query, "📋 Deploylar olinmoqda...", parse_mode="HTML")
        try:
            api_key = _render_api_key_for_service(context, service_id)
            service = await render_api.get_service(api_key, service_id)
            deploys = await render_api.list_deploys(api_key, service_id, limit=30)
            await _safe_edit_query(
                query, _render_deploys_text(service, deploys),
                reply_markup=_render_deploy_keyboard(service_id, deploys), parse_mode="HTML",
            )
        except Exception as exc:
            await _render_api_error(query, exc, f"dev:rsvc:{service_id}")
        return DEV_MENU

    if action == "rlogs":
        service_id = parts[2]
        category = parts[3] if len(parts) > 3 else "all"
        if category not in _RENDER_LEVEL_FILTERS:
            category = "all"
        await _safe_edit_query(query, f"☁️ {_RENDER_LEVEL_LABELS[category]} olinmoqda...", parse_mode="HTML")
        try:
            api_key = _render_api_key_for_service(context, service_id)
            account = _render_account_for_service(context, service_id)
            service = await render_api.get_service(api_key, service_id)
            latest_deploy_raw = await _latest_render_deploy_start(api_key, service_id)
            latest_deploy = render_api._parse_dt(latest_deploy_raw) if latest_deploy_raw else None
            logs = await render_api.list_logs_for_service(
                api_key=api_key,
                service_id=service_id,
                owner_id=str(service.get("ownerId") or service.get("owner_id") or (account.get("owner_id") if account else "") or ""),
                levels=_RENDER_LEVEL_FILTERS[category],
                limit=100,
                start_time=latest_deploy,
            )
            await _safe_edit_query(
                query, _render_logs_text(service, logs, category),
                reply_markup=_render_log_keyboard(service_id, category), parse_mode="HTML",
            )
        except Exception as exc:
            await _render_api_error(query, exc, f"dev:rsvc:{service_id}")
        return DEV_MENU

    if action == "rpdf":
        service_id = parts[2]
        await _safe_edit_query(query, "📄 <b>PDF tayyorlanmoqda...</b>\nRender'dan mavjud loglar olinmoqda, biroz kuting.", parse_mode="HTML")
        try:
            api_key = _render_api_key_for_service(context, service_id)
            account = _render_account_for_service(context, service_id)
            service = await render_api.get_service(api_key, service_id)
            owner_id = str(service.get("ownerId") or service.get("owner_id") or (account.get("owner_id") if account else "") or "")
            latest_deploy_raw = await _latest_render_deploy_start(api_key, service_id)
            latest_deploy = render_api._parse_dt(latest_deploy_raw) if latest_deploy_raw else None
            logs = await render_api.list_logs_for_service(
                api_key=api_key, service_id=service_id, owner_id=owner_id, levels=None, limit=5000,
                hours=config.RENDER_LOG_PDF_HOURS, start_time=latest_deploy,
            )
            pdf_path = render_api.create_logs_pdf(service, logs)
            try:
                await context.bot.send_document(
                    chat_id=update.effective_chat.id,
                    document=pdf_path,
                    caption=(
                        f"📄 {_render_service_name(service)} — barcha Render loglari\n"
                        f"🧾 Jami: {len(logs)} ta\n"
                        f"⏱ Oxirgi {config.RENDER_LOG_PDF_HOURS} soat"
                    ),
                )
            finally:
                render_api.remove_temp_file(pdf_path)
            await _safe_edit_query(query, "✅ <b>PDF tayyor va yuborildi.</b>", reply_markup=_back_keyboard(f"dev:rsvc:{service_id}"), parse_mode="HTML")
        except Exception as exc:
            await _render_api_error(query, exc, f"dev:rsvc:{service_id}")
        return DEV_MENU

    if action == "stats":
        await _safe_edit_query(query, _stats_text(), reply_markup=_stats_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action == "inlinelog":
        status_filter = parts[2] if len(parts) > 2 else "all"
        status_filter = None if status_filter == "all" else status_filter
        await _safe_edit_query(
            query,
            _inline_log_text(status_filter),
            reply_markup=_inline_log_keyboard(status_filter),
            parse_mode="HTML",
        )
        return DEV_MENU

    if action == "keycheck":
        await _safe_edit_query(query, "🩺 Tekshirilmoqda, biroz kuting...")
        report = await _run_key_check()
        await _edit_menu(context, report, _keys_menu_keyboard())
        return DEV_MENU

    # ---------- 🎵 Qo'shiq qidirish ----------
    if action == "music":
        await _safe_edit_query(query, _music_menu_text(), reply_markup=_music_menu_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action == "musictoggle":
        source_id = parts[2]
        config.set_music_search_source(source_id, not config.is_music_source_enabled(source_id))
        await _safe_edit_query(query, _music_menu_text(), reply_markup=_music_menu_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action == "musiccheck":
        await _safe_edit_query(query, "🔍 Manbalar tekshirilmoqda, biroz kuting...")
        report = await _run_music_check()
        await _edit_menu(context, report, _music_check_keyboard())
        return DEV_MENU

    # ---------- 💎 /pro + /tabrik umumiy sozlamalari ----------
    if action == "pt":
        await _safe_edit_query(query, _pt_text(), reply_markup=_pt_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action == "ptsong":
        context.user_data["dev_action"] = {"type": "pt_audio"}
        await _safe_edit_query(
            query,
            "🎵 <b>Qo'shiq yuklash</b>\n\nMenga audio fayl yuboring. U <b>/tabrik</b> va <b>/pro</b> ochilganda ishlatiladi.\n\n"
            "MP3/M4A/OGG kabi Telegram audio fayl yuborishingiz mumkin.",
            reply_markup=_back_keyboard("dev:pt"),
            parse_mode="HTML",
        )
        return DEV_WAIT_AUDIO

    if action == "ptemoji":
        context.user_data["dev_action"] = {"type": "pt_emoji"}
        await _safe_edit_query(
            query,
            "😀 <b>5 ta emoji tanlash</b>\n\nAynan 5 ta emoji yuboring.\nMasalan: 😍 🥳 🎉 ❤️ ✨",
            reply_markup=_back_keyboard("dev:pt"),
            parse_mode="HTML",
        )
        return DEV_WAIT_TEXT

    if action == "ptdelay":
        await _safe_edit_query(
            query, "⏱ <b>Emoji soniyasi</b>\n\nEmojilar qancha soniya ko'rinib turishini tanlang:",
            reply_markup=_pt_choice_keyboard("ptdelayset", list(range(1, 7))),
            parse_mode="HTML",
        )
        return DEV_MENU

    if action == "ptdelayset":
        value = int(parts[2])
        config.set_tabrik_setting("emoji_delay", value)
        await _safe_edit_query(query, "✅ Emoji soniyasi saqlandi.\n\n" + _pt_text(), reply_markup=_pt_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action == "ptrevert":
        await _safe_edit_query(
            query, "↩️ <b>Matn qaytish daqiqasi</b>\n\nYakuniy tabrik matni qancha vaqtdan keyin boshlang'ich holatga qaytishini tanlang:",
            reply_markup=_pt_choice_keyboard("ptrevertset", list(range(1, 5))),
            parse_mode="HTML",
        )
        return DEV_MENU

    if action == "ptrevertset":
        value = int(parts[2])
        config.set_tabrik_setting("revert_minutes", value)
        await _safe_edit_query(query, "✅ Qaytish vaqti saqlandi.\n\n" + _pt_text(), reply_markup=_pt_keyboard(), parse_mode="HTML")
        return DEV_MENU

    # ---------- 💎 Pro obunalar ----------
    if action == "prosub":
        await _safe_edit_query(query, _prosub_menu_text(), reply_markup=_prosub_menu_keyboard(), parse_mode="HTML")
        return DEV_MENU

    # ---------- 💳 To'lovlar ----------
    if action == "pay":
        await _safe_edit_query(query, pay_ui.payments_menu_text(), reply_markup=pay_ui.payments_menu_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action == "paylist":
        tab_key = parts[2]
        await _safe_edit_query(
            query, pay_ui.payment_list_text(tab_key), reply_markup=pay_ui.payment_list_keyboard(tab_key), parse_mode="HTML"
        )
        return DEV_MENU

    if action == "payview":
        payment_id = parts[2]
        # Qaysi ro'yxatdan kelganini bilmasak ham, "orqaga" tugmasi xavfsiz
        # standart sifatida "pending" bo'limiga qaytaradi.
        await _safe_edit_query(
            query, pay_ui.payment_detail_text(payment_id),
            reply_markup=pay_ui.payment_detail_keyboard(payment_id), parse_mode="HTML",
        )
        return DEV_MENU

    if action == "payact":
        sub_action, payment_id = parts[2], parts[3]
        admin_id = update.effective_user.id
        ok, message = pay_ui.apply_payment_action(payment_id, sub_action, admin_id)
        if ok:
            from handlers import wallet_ui
            payment = wallet.get_payment(payment_id)
            if payment and sub_action in ("approve", "reject"):
                await wallet_ui.notify_user_payment_decision(
                    context.bot, payment, approved=(sub_action == "approve"),
                    reason="" if sub_action == "approve" else "Admin tomonidan rad etildi.",
                )
            elif payment and sub_action == "revoke":
                new_balance = wallet.get_balance(payment["user_id"])
                await wallet_ui.notify_user_payment_revoked(
                    context.bot, payment, new_balance, reason="Admin tomonidan soxta deb topildi.",
                )
        await _safe_edit_query(
            query, f"{message}\n\n" + pay_ui.payment_detail_text(payment_id),
            reply_markup=pay_ui.payment_detail_keyboard(payment_id), parse_mode="HTML",
        )
        return DEV_MENU

    if action == "payphoto":
        payment_id = parts[2]
        payment = wallet.get_payment(payment_id)
        receipt = (payment or {}).get("receipt") or {}
        if receipt.get("file_id"):
            try:
                await context.bot.send_document(update.effective_chat.id, receipt["file_id"], caption=f"🧾 Chek — payment_id: {payment_id}")
            except Exception:
                await context.bot.send_photo(update.effective_chat.id, receipt["file_id"], caption=f"🧾 Chek — payment_id: {payment_id}")
        return DEV_MENU

    # ---------- 💰 Balanslar ----------
    if action == "paybal":
        await _safe_edit_query(query, pay_ui.balances_text(), reply_markup=pay_ui.balances_keyboard(), parse_mode="HTML")
        return DEV_MENU

    # ---------- 📈 Moliyaviy statistika ----------
    if action == "finstats":
        await _safe_edit_query(query, pay_ui.financial_stats_text(), reply_markup=pay_ui.financial_stats_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action == "resactive":
        await _safe_edit_query(query, pay_ui.active_reservations_text(), reply_markup=pay_ui.active_reservations_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action == "balsearch":
        context.user_data["dev_action"] = {"type": "balance_search"}
        await _safe_edit_query(
            query, "🔍 Qidirilayotgan foydalanuvchining Telegram ID raqamini yuboring:",
            reply_markup=_back_keyboard("dev:paybal"),
        )
        return DEV_WAIT_TEXT

    # ---------- ⚙️ Funksiya narxlari ----------
    if action == "payprice":
        await _safe_edit_query(query, pay_ui.price_menu_text(), reply_markup=pay_ui.price_menu_keyboard(), parse_mode="HTML")
        return DEV_MENU

    if action == "pricefeat":
        feature_id = parts[2]
        await _safe_edit_query(
            query, pay_ui.price_detail_text(feature_id),
            reply_markup=pay_ui.price_detail_keyboard(feature_id), parse_mode="HTML",
        )
        return DEV_MENU

    if action == "priceedit":
        feature_id = parts[2]
        context.user_data["dev_action"] = {"type": "feature_price", "feature_id": feature_id}
        await _safe_edit_query(
            query, "✏️ Yangi narxni (so'mda, faqat butun son, 0 — bepul) yuboring:",
            reply_markup=_back_keyboard(f"dev:pricefeat:{feature_id}"),
        )
        return DEV_WAIT_TEXT

    if action == "pricetoggle":
        feature_id = parts[2]
        f = wallet.get_feature(feature_id)
        if f:
            wallet.set_feature_enabled(feature_id, not f.get("enabled", True), actor_id=update.effective_user.id)
        await _safe_edit_query(
            query, pay_ui.price_detail_text(feature_id),
            reply_markup=pay_ui.price_detail_keyboard(feature_id), parse_mode="HTML",
        )
        return DEV_MENU

    # ---------- 💳 To'lov sozlamalari ----------
    if action == "paysettings":
        await _safe_edit_query(query, pay_ui.payment_settings_text(), reply_markup=pay_ui.payment_settings_keyboard(), parse_mode="HTML")
        return DEV_MENU

    return DEV_MENU


# ============================================================
# Matnli javoblarni qabul qilish
# ============================================================

async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    mt_action = context.user_data.get("dev_action") or {}
    if str(mt_action.get("type", "")).startswith("mt_"):
        from handlers import managed_tests
        return await managed_tests.handle_dev_text(mt_action, update, context, DEV_MENU, DEV_WAIT_TEXT)
    if not _is_admin(update):
        return ConversationHandler.END

    action = context.user_data.get("dev_action") or {}
    action_type = action.get("type")
    raw_value = update.message.text.strip()

    # Xavfsizlik uchun: API kalit kabi maxfiy qiymat chatda uzoq turmasin.
    try:
        await update.message.delete()
    except Exception:
        pass

    if action_type is None:
        return DEV_MENU

    if str(action_type).startswith("ads_"):
        from handlers import ads as ads_ui
        return await ads_ui.handle_dev_text(action, update, context, DEV_MENU, DEV_WAIT_TEXT)

    if str(action_type).startswith("grp_"):
        from handlers import groups as groups_ui
        return await groups_ui.handle_dev_text(action, update, context, DEV_MENU, DEV_WAIT_TEXT)

    if action_type == "github_new_path":
        # Path is intentionally accepted separately from content to support
        # arbitrary nested directories without a fragile delimiter protocol.
        file_path = raw_value.strip().strip("/")
        if (
            not file_path
            or file_path.endswith("/")
            or "\n" in file_path
            or file_path.startswith(".git/")
            or "/.git/" in file_path
            or file_path == ".git"
        ):
            await _edit_menu(
                context,
                "❌ Fayl yo'li noto'g'ri.\n\nMasalan: <code>src/main.py</code>",
                _back_keyboard("dev:gh:file"),
            )
            context.user_data["dev_action"] = action
            return DEV_WAIT_GITHUB
        context.user_data["dev_action"] = {"type": "github_new_content", "path": file_path}
        await _edit_menu(
            context,
            f"📝 <b>Yangi fayl mazmuni</b>\n\n<code>{_esc(file_path)}</code>\n\n"
            "To'liq mazmunni yuboring. Katta faylni hujjat sifatida ham yuborishingiz mumkin.",
            _back_keyboard("dev:gh:file"),
        )
        return DEV_WAIT_GITHUB

    if action_type in ("github_new_content", "github_edit"):
        content = raw_value
        if action_type == "github_new_content":
            repo = context.user_data.get("github_repo")
            file_path = action.get("path")
            branch = context.user_data.get("github_branch") or "main"
            if not repo or not file_path:
                await _edit_menu(context, "❌ Repository yoki fayl yo'li topilmadi.", _github_menu_keyboard())
                context.user_data.pop("dev_action", None)
                return DEV_MENU
            try:
                result = await asyncio.to_thread(github_dev.create_file, repo, file_path, content, branch)
                context.user_data.pop("dev_action", None)
                await _edit_menu(
                    context,
                    f"✅ <b>Yangi fayl GitHub'ga qo'shildi.</b>\n\n"
                    f"📦 <code>{_esc(repo)}</code>\n📄 <code>{_esc(file_path)}</code>\n"
                    f"🔗 Commit: <code>{_esc((result.get('commit') or {}).get('sha', '')[:12])}</code>",
                    _back_keyboard("dev:gh:file"),
                )
            except Exception as exc:
                context.user_data["dev_action"] = action
                await _edit_menu(context, f"❌ {_esc(str(exc))}", _back_keyboard("dev:gh:file"))
                return DEV_WAIT_GITHUB
            return DEV_MENU

        repo = action.get("repo") or context.user_data.get("github_repo")
        file_path = action.get("path") or context.user_data.get("github_file")
        branch = context.user_data.get("github_branch") or "main"
        if not repo or not file_path:
            await _edit_menu(context, "❌ Repository yoki fayl topilmadi.", _github_menu_keyboard())
            context.user_data.pop("dev_action", None)
            return DEV_MENU
        try:
            sha = context.user_data.get("github_sha")
            if not sha:
                current = await asyncio.to_thread(github_dev.read_file, repo, file_path, branch)
                sha = current["sha"]
            result = await asyncio.to_thread(
                github_dev.write_file,
                repo, file_path, content,
                f"Update {file_path}",
                branch, sha,
            )
            context.user_data["github_sha"] = (result.get("content") or {}).get("sha")
            context.user_data["github_file_text"] = content
            context.user_data.pop("dev_action", None)
            await _edit_menu(
                context,
                f"✅ <b>Fayl GitHub'da yangilandi.</b>\n\n"
                f"📦 <code>{_esc(repo)}</code>\n📄 <code>{_esc(file_path)}</code>\n"
                f"📝 Yangi hajm: <b>{github_dev.format_size(len(content.encode('utf-8')))}</b>",
                _github_file_keyboard(),
            )
        except Exception as exc:
            context.user_data["dev_action"] = action
            await _edit_menu(context, f"❌ {_esc(str(exc))}", _back_keyboard("dev:gh:file"))
            return DEV_WAIT_GITHUB
        return DEV_MENU

    if action_type == "pt_emoji":
        # Telegram sticker/emoji uchun alohida parser o'rniga mavjud emoji
        # parseridan foydalanamiz: matnda faqat 5 ta emoji bo'lishi kerak.
        import tabrik_logic
        emojis, rest = tabrik_logic.extract_emojis(raw_value.strip())
        if rest.strip() or len(emojis) != 5:
            await _edit_menu(
                context,
                "⚠️ Aynan 5 ta emoji yuboring.\nMasalan: 😍 🥳 🎉 ❤️ ✨",
                _back_keyboard("dev:pt"),
            )
            context.user_data["dev_action"] = action
            return DEV_WAIT_TEXT
        config.set_tabrik_setting("emojis", emojis)
        await _edit_menu(context, "✅ 5 ta emoji saqlandi.\n\n" + _pt_text(), _pt_keyboard())
        context.user_data.pop("dev_action", None)
        return DEV_MENU

    if action_type == "render_env_upsert":
        service_id = action.get("service_id")
        if not service_id:
            return DEV_MENU
        if "=" not in raw_value:
            await update.message.reply_text("❌ Format noto'g'ri. <code>KEY=VALUE</code> ko'rinishida yuboring.", parse_mode="HTML")
            return DEV_WAIT_TEXT
        key, value = raw_value.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key or not key.replace("_", "").isalnum() or key[0].isdigit():
            await update.message.reply_text("❌ KEY nomi noto'g'ri. Faqat harf, raqam va _ ishlating; raqam bilan boshlamang.")
            return DEV_WAIT_TEXT
        try:
            account = config.get_render_account(action.get("account_id", "")) or _render_account_for_service(context, service_id)
            if not account:
                raise render_api.RenderAPIError(401, "Render API kaliti sozlanmagan (RENDER_API_KEY).")
            await render_api.upsert_env_var(account["key"], service_id, key, value)
            await update.message.reply_text(
                f"✅ <code>{_esc(key)}</code> Render Environment Variables'ga saqlandi.\n"
                "Qiymat xavfsizlik sababli ko'rsatilmaydi. Deploy qilish uchun RENDER → 🚀 Deploy ni bosing.",
            )
        except Exception as exc:
            await update.message.reply_text("❌ " + _esc(render_api.human_error(exc)), parse_mode="HTML")
        context.user_data.pop("dev_action", None)
        return DEV_MENU

    if action_type == "render_repo_change":
        service_id = action.get("service_id")
        if not service_id:
            return DEV_MENU
        try:
            repo_url, branch = render_api.parse_repo_url(raw_value)
        except ValueError as exc:
            await update.message.reply_text(
                "❌ " + _esc(str(exc)) + "\nQayta yuboring, masalan: <code>https://github.com/owner/repo</code>",
                parse_mode="HTML",
            )
            return DEV_WAIT_TEXT
        try:
            account = config.get_render_account(action.get("account_id", "")) or _render_account_for_service(context, service_id)
            if not account:
                raise render_api.RenderAPIError(401, "Render API kaliti sozlanmagan (RENDER_API_KEY).")
            api_key = account["key"]
            old_service = await render_api.get_service(api_key, service_id)
            if not branch:
                # Manzilda branch yo'q: GitHub'dan default branchni aniqlaymiz,
                # bo'lmasa eski branch nomi qoladi.
                if repo_url.startswith("https://github.com/"):
                    try:
                        info = await asyncio.to_thread(github_dev.get_repository, repo_url[len("https://github.com/"):])
                        branch = info.get("default_branch") or None
                    except Exception:
                        branch = None
                if not branch:
                    branch = old_service.get("branch") or "main"
            await render_api.update_service(api_key, service_id, {"repo": repo_url, "branch": branch})
            service = await render_api.get_service(api_key, service_id)
            if account:
                service["_render_account_label"] = account.get("label")
            context.user_data["render_service"] = service
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("🚀 Shu repo bilan deploy qilish", callback_data=f"dev:rdeploy:{service_id}")],
                [InlineKeyboardButton("⬅️ Servis", callback_data=f"dev:rsvc:{service_id}")],
            ])
            await _edit_menu(
                context,
                "✅ <b>Repo almashtirildi.</b>\n\n"
                f"🔗 Eski: <code>{_esc(old_service.get('repo') or '—')}</code>\n"
                f"🔗 Yangi: <code>{_esc(service.get('repo') or repo_url)}</code>\n"
                f"🌿 Branch: <code>{_esc(service.get('branch') or branch)}</code>\n\n"
                "Yangi repo bilan ishlashni boshlash uchun deploy qiling:",
                kb,
            )
        except Exception as exc:
            await update.message.reply_text("❌ " + _esc(render_api.human_error(exc)), parse_mode="HTML")
        context.user_data.pop("dev_action", None)
        return DEV_MENU

    if action_type == "render_env_delete":
        service_id = action.get("service_id")
        key = raw_value.strip()
        if not service_id or not key:
            return DEV_MENU
        if not key.replace("_", "").isalnum() or key[0].isdigit():
            await update.message.reply_text("❌ KEY nomi noto'g'ri.")
            return DEV_WAIT_TEXT
        try:
            account = config.get_render_account(action.get("account_id", "")) or _render_account_for_service(context, service_id)
            if not account:
                raise render_api.RenderAPIError(401, "Render API kaliti sozlanmagan (RENDER_API_KEY).")
            await render_api.delete_env_var(account["key"], service_id, key)
            await update.message.reply_text(f"✅ <code>{_esc(key)}</code> o'chirildi. Deploy qilish kerak bo'lishi mumkin.", parse_mode="HTML")
        except Exception as exc:
            await update.message.reply_text("❌ " + _esc(render_api.human_error(exc)), parse_mode="HTML")
        context.user_data.pop("dev_action", None)
        return DEV_MENU

    if action_type == "func_field":
        prefix, field = action["prefix"], action["field"]
        value = "" if raw_value in ("-", "bosh", "bo'sh") else raw_value
        config.update_ai_field(prefix, field, value)
        await _edit_menu(
            context,
            f"✅ {_FIELD_LABELS[field]} yangilandi.\n\n" + _func_menu_text(prefix),
            _func_menu_keyboard(prefix),
        )

    elif action_type == "add_key_model":
        provider = action["provider"]
        model = image_clients.normalize_model(provider, raw_value)
        pending = context.user_data.get("dev_pending_img_key") or {}
        if not model:
            await _edit_menu(
                context, "⚠️ Model nomi noto'g'ri (faqat lotin harf, raqam, '.', '-', '_'). Qaytadan yuboring:",
                _back_keyboard("dev:keyadd"))
            context.user_data["dev_action"] = action
            return DEV_WAIT_TEXT
        if pending.get("provider") != provider or not pending.get("key"):
            await _edit_menu(context, "⚠️ Kalit topilmadi — kalitni qaytadan qo'shing.\n\n" + _keys_menu_text(), _keys_menu_keyboard())
        else:
            context.user_data.pop("dev_pending_img_key", None)
            idx = config.add_key(provider, pending["key"], model)
            await _edit_menu(
                context,
                f"✅ {_esc(_provider_label(provider))} kalit #{idx} qo'shildi (model: <code>{_esc(model)}</code>).\n\n"
                + _keys_menu_text(), _keys_menu_keyboard())

    elif action_type == "key_field":
        provider, idx, field = action["provider"], action["index"], action["field"]
        value = "" if raw_value in ("-", "bosh", "bo'sh") else raw_value
        if provider in config.IMAGE_PROVIDERS and field == "model":
            value = image_clients.normalize_model(provider, value)
            if not value:
                await _edit_menu(
                    context, "⚠️ Model nomi noto'g'ri (faqat lotin harf, raqam, '.', '-', '_'). Qaytadan yuboring:",
                    _back_keyboard(f"dev:keyview:{provider}:{idx}"))
                context.user_data["dev_action"] = action
                return DEV_WAIT_TEXT
        config.update_key_field(provider, idx, field, value)
        field_label = "Kalit" if field == "key" else "Model"
        await _edit_menu(
            context,
            f"✅ {field_label} yangilandi.\n\n" + _key_view_text(provider, idx),
            _key_view_keyboard(provider, idx),
        )

    elif action_type == "add_key":
        provider = action["provider"]
        if not raw_value:
            context.user_data.pop("dev_action", None)
            return DEV_MENU
        if provider in config.IMAGE_PROVIDERS:
            # Kalit XOTIRADA (user_data) saqlanadi, model tanlangandan keyingina
            # KEY_POOLS ga yoziladi. Kalit chatdan allaqachon o'chirilgan.
            context.user_data["dev_pending_img_key"] = {"provider": provider, "key": raw_value}
            await _edit_menu(
                context,
                _img_model_picker_text(provider, f"✅ <b>{_esc(_provider_label(provider))}</b> kaliti qabul qilindi. Endi modelni tanlang:"),
                _img_model_picker_keyboard(provider, f"dev:imgadd:{provider}", f"dev:imgaddmanual:{provider}", "dev:keyadd"),
            )
            context.user_data.pop("dev_action", None)
            return DEV_MENU
        default_model = config.DEFAULT_MODEL_BY_PROVIDER.get(provider, "")
        idx = config.add_key(provider, raw_value, default_model)
        await _edit_menu(
            context,
            f"✅ {_esc(_provider_label(provider))} kalit #{idx} qo'shildi "
            f"(standart model: <code>{_esc(default_model)}</code>).\n"
            "Boshqa model qo'yish uchun kalitni ochib \"✏️ Modelni o'zgartirish\"ni bosing.\n\n"
            + _keys_menu_text(),
            _keys_menu_keyboard(),
        )

    elif action_type == "gift_target":
        target = raw_value.strip()
        # "all" endi matn orqali emas, tugma orqali tanlanadi.
        if target.casefold() == "all":
            await _edit_menu(
                context,
                "⚠️ <code>all</code> matn sifatida qabul qilinmaydi. "
                "Sovg'a oynasidagi <b>👥 Hammasi</b> tugmasini bosing.",
                pay_ui.gift_target_keyboard(),
                parse_mode="HTML",
            )
            context.user_data["dev_action"] = {"type": "gift_target"}
            return DEV_MENU
        if not target.isdigit() or int(target) <= 0:
            await _edit_menu(
                context,
                "⚠️ Telegram ID noto'g'ri. Raqamli ID yoki <code>all</code> yuboring.\n\n"
                + pay_ui.gift_prompt_text(),
                _back_keyboard("dev:moliya"),
            )
            context.user_data["dev_action"] = action
            return DEV_WAIT_TEXT
        if target != "all":
            target = str(int(target))
        count = len(storage.get_all_users()) if target == "all" else None
        context.user_data["dev_action"] = {"type": "gift_amount", "target": target}
        await _edit_menu(
            context,
            pay_ui.gift_amount_prompt(target),
            _back_keyboard("dev:moliya"),
            parse_mode="HTML",
        )
        return DEV_WAIT_TEXT

    elif action_type == "gift_amount":
        if not raw_value.isdigit() or int(raw_value) <= 0:
            await _edit_menu(
                context,
                "⚠️ Summa 0 dan katta bo'lgan butun son bo'lishi kerak. Masalan: <code>10000</code>.",
                _back_keyboard("dev:moliya"),
            )
            context.user_data["dev_action"] = action
            return DEV_WAIT_TEXT
        amount = int(raw_value)
        target = action["target"]
        if target == "all" and not storage.get_all_users():
            await _edit_menu(
                context, "⚠️ Hozircha botdan foydalangan foydalanuvchi topilmadi.",
                _moliya_menu_keyboard(),
            )
            context.user_data.pop("dev_action", None)
            return DEV_MENU
        count = len(storage.get_all_users()) if target == "all" else None
        context.user_data["dev_action"] = {
            "type": "gift_confirm", "target": target, "amount": amount,
            "mode": action.get("mode", "add"),
        }
        await _edit_menu(
            context,
            pay_ui.gift_confirm_text(target, amount, count, action.get("mode", "add")),
            pay_ui.gift_confirm_keyboard(),
            parse_mode="HTML",
        )
        return DEV_MENU

    elif action_type == "user_topup":
        if not raw_value.isdigit() or int(raw_value) <= 0:
            user_id = int(action["user_id"])
            await _edit_menu(
                context,
                "⚠️ Summa 0 dan katta bo'lgan butun son bo'lishi kerak. Masalan: <code>10000</code>.\n\n"
                + pay_ui.user_topup_prompt(user_id),
                _back_keyboard(f"dev:user:{user_id}"),
            )
            context.user_data["dev_action"] = action
            return DEV_WAIT_TEXT
        user_id = int(action["user_id"])
        amount = int(raw_value)
        try:
            tx = await asyncio.to_thread(
                wallet.credit_balance,
                user_id, amount,
                f"Admin tomonidan hisob to'ldirildi: {pay_ui._fmt_sum(amount)}",
                wallet.TX_ADMIN_ADJUST,
                None,
                update.effective_user.id,
            )
            context.user_data.pop("dev_action", None)
            await _edit_menu(
                context,
                "✅ <b>Hisob to'ldirildi.</b>\n\n"
                f"🆔 ID: <code>{user_id}</code>\n"
                f"➕ Qo'shildi: <b>{pay_ui._fmt_sum(amount)}</b>\n"
                f"💳 Yangi balans: <b>{pay_ui._fmt_sum(tx['balance_after'])}</b>",
                pay_ui.user_detail_keyboard(user_id),
            )
        except Exception as exc:
            context.user_data["dev_action"] = action
            await _edit_menu(
                context, f"❌ Hisob to'ldirishda xato: {_esc(str(exc))}",
                _back_keyboard(f"dev:user:{user_id}"),
            )
            return DEV_WAIT_TEXT

    elif action_type == "feature_price":
        feature_id = action["feature_id"]
        if not raw_value.isdigit():
            await _edit_menu(
                context,
                "⚠️ Iltimos, faqat butun son yuboring (masalan: 5000 yoki 0).\n\n" + pay_ui.price_detail_text(feature_id),
                pay_ui.price_detail_keyboard(feature_id),
            )
            context.user_data["dev_action"] = action
            return DEV_WAIT_TEXT
        price = int(raw_value)
        wallet.set_feature_price(feature_id, price, actor_id=update.effective_user.id)
        await _edit_menu(
            context, f"✅ Narx yangilandi.\n\n" + pay_ui.price_detail_text(feature_id),
            pay_ui.price_detail_keyboard(feature_id),
        )

    elif action_type == "balance_search":
        if not raw_value.isdigit():
            await _edit_menu(
                context, "⚠️ Iltimos, faqat Telegram ID raqamini yuboring.\n\n" + pay_ui.balances_text(),
                pay_ui.balances_keyboard(),
            )
            context.user_data["dev_action"] = action
            return DEV_WAIT_TEXT
        await _edit_menu(
            context, pay_ui.user_balance_text(int(raw_value)),
            InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Orqaga", callback_data="dev:paybal")]]),
        )

    context.user_data.pop("dev_action", None)
    return DEV_MENU


async def on_github_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle GitHub edit/create content sent as text or a UTF-8 document."""
    if not _is_admin(update) or not update.message:
        return ConversationHandler.END
    action = context.user_data.get("dev_action") or {}
    if action.get("type") not in ("github_new_content", "github_edit", "github_zip_upload"):
        return DEV_MENU

    # Agar menyu xabari boshqa sabab bilan yo'qolgan bo'lsa, document kelgan
    # chatda yangi developer xabarini yaratib, _edit_menu() uchun manzil sifatida
    # saqlaymiz. Bu KeyError: dev_msg holatini butunlay bartaraf etadi.
    if "dev_msg" not in context.user_data and update.message:
        msg = await update.message.reply_text("⏳ Amal bajarilmoqda...")
        context.user_data["dev_msg"] = (msg.chat_id, msg.message_id)

    # ZIP project upload is intentionally handled separately from normal text/file editing.
    # It merges into the selected repository/folder and never deletes omitted files.
    if action.get("type") == "github_zip_upload":
        doc = update.message.document
        filename = (doc.file_name or "").lower() if doc else ""
        if not doc or not filename.endswith(".zip"):
            await _edit_menu(
                context,
                "⚠️ Iltimos, aynan <b>.zip</b> loyiha faylini yuboring.",
                _back_keyboard("dev:gh:file"),
            )
            return DEV_WAIT_GITHUB
        try:
            logger.info(
                "GitHub ZIP stage=telegram_download filename=%s size=%s user_id=%s",
                doc.file_name, getattr(doc, "file_size", None), update.effective_user.id if update.effective_user else None,
            )
            tg_file = await doc.get_file()
            data = bytes(await tg_file.download_as_bytearray())
            logger.info("GitHub ZIP stage=telegram_download_done bytes=%d", len(data))
            repo = context.user_data.get("github_repo")
            branch = context.user_data.get("github_branch") or "main"
            target_path = action.get("target_path") or ""
            if not repo:
                raise github_dev.GitHubDevError("Repository tanlanmagan.")
            logger.info(
                "GitHub ZIP stage=preparing repo=%s branch=%s target=%s bytes=%d",
                repo, branch, target_path, len(data),
            )
            await _edit_menu(
                context,
                "📤 ZIP tekshirilmoqda va GitHub'ga tayyorlanmoqda...",
                _back_keyboard("dev:gh:file"),
            )
            logger.info("GitHub ZIP stage=github_upload_start repo=%s branch=%s", repo, branch)
            result = await asyncio.to_thread(
                github_dev.upload_zip_project, repo, data, target_path, branch
            )
            logger.info(
                "GitHub ZIP stage=github_upload_done repo=%s branch=%s files=%s commit=%s",
                repo, result.get("branch"), result.get("file_count"), result.get("commit_sha"),
            )
            context.user_data.pop("dev_action", None)
            files = result["files"]
            preview = "\n".join(f"• <code>{_esc(x)}</code>" for x in files[:20])
            if len(files) > 20:
                preview += f"\n• ... yana {len(files) - 20} ta"
            root_note = (
                f"\n🧹 ZIP root papkasi olib tashlandi: <code>{_esc(result['common_root_removed'])}/</code>"
                if result.get("common_root_removed") else ""
            )
            await _edit_menu(
                context,
                "✅ <b>ZIP loyiha GitHub'ga muvaffaqiyatli yuklandi.</b>\n\n"
                f"📦 Repository: <code>{_esc(repo)}</code>\n"
                f"🌿 Branch: <code>{_esc(result['branch'])}</code>\n"
                f"📁 Joy: <code>/{_esc(target_path)}</code>\n"
                f"📄 Yangilangan/qo'shilgan fayllar: <b>{result['file_count']}</b> ta"
                f"{root_note}"
                f"\n🔐 Maxfiy/local fayllar o'tkazib yuborildi: <b>{result.get('protected_skipped', 0)}</b> ta"
                "\n\n"
                "ZIP'da bo'lmagan repository fayllariga tegilmadi.\n\n"
                "<b>ZIP fayllari:</b>\n" + preview,
                _back_keyboard("dev:gh:file"),
            )
            return DEV_MENU
        except Exception as exc:
            logger.error("GitHub ZIP upload xatosi: %s", exc, exc_info=True)
            await _edit_menu(context, f"❌ <b>ZIP yuklash xatosi</b>\n\n{_esc(str(exc))}", _back_keyboard("dev:gh:file"))
            return DEV_WAIT_GITHUB

    content: str | None = None
    if update.message.text is not None:
        content = update.message.text
    elif update.message.document:
        doc = update.message.document
        try:
            tg_file = await doc.get_file()
            data = await tg_file.download_as_bytearray()
            content = bytes(data).decode("utf-8")
        except UnicodeDecodeError:
            content = None
        except Exception as exc:
            await _edit_menu(context, f"❌ Hujjatni o'qib bo'lmadi: {_esc(exc)}", _back_keyboard("dev:gh:file"))
            return DEV_WAIT_GITHUB

    if content is None:
        await _edit_menu(
            context,
            "⚠️ Faqat matn yoki UTF-8 kod faylini yuboring.",
            _back_keyboard("dev:gh:file"),
        )
        return DEV_WAIT_GITHUB

    # Reuse the exact same write logic as text input, without exposing the
    # uploaded content back to the Telegram chat.
    if action["type"] == "github_new_content":
        repo = context.user_data.get("github_repo")
        file_path = action.get("path")
        branch = context.user_data.get("github_branch") or "main"
        try:
            result = await asyncio.to_thread(github_dev.create_file, repo, file_path, content, branch)
            await _edit_menu(
                context,
                f"✅ <b>Yangi fayl GitHub'ga qo'shildi.</b>\n\n"
                f"📦 <code>{_esc(repo)}</code>\n📄 <code>{_esc(file_path)}</code>",
                _back_keyboard("dev:gh:file"),
            )
            context.user_data.pop("dev_action", None)
            return DEV_MENU
        except Exception as exc:
            await _edit_menu(context, f"❌ {_esc(str(exc))}", _back_keyboard("dev:gh:file"))
            return DEV_WAIT_GITHUB

    repo = action.get("repo") or context.user_data.get("github_repo")
    file_path = action.get("path") or context.user_data.get("github_file")
    branch = context.user_data.get("github_branch") or "main"
    try:
        sha = context.user_data.get("github_sha")
        if not sha:
            current = await asyncio.to_thread(github_dev.read_file, repo, file_path, branch)
            sha = current["sha"]
        await asyncio.to_thread(
            github_dev.write_file, repo, file_path, content,
            f"Update {file_path}", branch, sha,
        )
        context.user_data["github_sha"] = None
        context.user_data["github_file_text"] = content
        context.user_data.pop("dev_action", None)
        await _edit_menu(
            context,
            f"✅ <b>Fayl GitHub'da yangilandi.</b>\n\n"
            f"📦 <code>{_esc(repo)}</code>\n📄 <code>{_esc(file_path)}</code>",
            _github_file_keyboard(),
        )
        return DEV_MENU
    except Exception as exc:
        await _edit_menu(context, f"❌ {_esc(str(exc))}", _back_keyboard("dev:gh:file"))
        return DEV_WAIT_GITHUB


_ENV_PDF_MAX_BYTES = 10 * 1024 * 1024


async def _apply_env_import(
    context: ContextTypes.DEFAULT_TYPE,
    service_id: str,
    account_id: str,
    entries: list[tuple[str, str]],
    invalid_keys: list[str],
    skipped_creds: list[str] | None = None,
    settings: dict[str, str] | None = None,
):
    """PDF'dan olingan ENV'larni (va Build/Start Command ni) Render servisiga o'rnatadi.

    Qiymatlar hech qayerda ko'rsatilmaydi va logga yozilmaydi.
    """
    skipped_creds = skipped_creds or []
    back = _back_keyboard(f"dev:rsettings:{service_id}")
    account = config.get_render_account(account_id) or _render_account_for_service(context, service_id)
    if not account:
        await _edit_menu(context, "❌ Render API kaliti sozlanmagan (RENDER_API_KEY).", back)
        return

    ok = 0
    failed: list[tuple[str, str]] = []
    aborted = False
    total = len(entries)
    for i, (key, value) in enumerate(entries, 1):
        try:
            await render_api.upsert_env_var(account["key"], service_id, key, value)
            ok += 1
        except Exception as exc:
            failed.append((key, render_api.human_error(exc)))
            # Kalit/ruxsat/servis xatosi qolgan hammasiga ham tegishli — to'xtatamiz.
            if isinstance(exc, render_api.RenderAPIError) and exc.status_code in (401, 403, 404):
                aborted = True
                break
        if i % 5 == 0 and i < total:
            try:
                await _edit_menu(context, f"📥 <b>ENV'lar o'rnatilmoqda...</b> {i}/{total}", back)
            except Exception:
                pass

    settings = settings or {}
    settings_ok = None
    settings_err = ""
    if settings and not aborted:
        try:
            await render_api.update_service_commands(account["key"], service_id, settings)
            settings_ok = True
        except Exception as exc:
            settings_ok = False
            settings_err = render_api.human_error(exc)

    lines = [
        ("⚠️" if (failed or settings_ok is False) else "✅")
        + f" <b>ENV PDF import tugadi:</b> {ok}/{total} ta o'rnatildi.",
    ]
    if settings_ok:
        lines.append("\n⚙️ <b>Render sozlamalari o'rnatildi:</b>")
        for skey, label in render_env_pdf.SETTING_LABELS.items():
            if skey in settings:
                lines.append(f"• {label}: <code>{_esc(settings[skey][:300])}</code>")
    elif settings_ok is False:
        lines.append(f"\n❌ <b>Build/Start Command o'rnatilmadi:</b> {_esc(settings_err)}")
    elif settings and aborted:
        lines.append("\n⏭ Build/Start Command o'rnatilmadi (jarayon to'xtatilgan).")
    if failed:
        lines.append("\n❌ <b>O'rnatilmadi:</b>")
        for key, reason in failed[:15]:
            lines.append(f"• <code>{_esc(key)}</code> — {_esc(reason)}")
        if len(failed) > 15:
            lines.append(f"• … yana {len(failed) - 15} ta")
        if aborted:
            lines.append("<i>Xato hamma o'zgaruvchiga tegishli bo'lgani uchun jarayon to'xtatildi.</i>")
    if skipped_creds:
        lines.append("\n⏭ O'tkazib yuborildi (Render ulanish kalitlari): " + ", ".join(f"<code>{_esc(k)}</code>" for k in skipped_creds))
    if invalid_keys:
        lines.append("\n⏭ Noto'g'ri nomli, o'tkazib yuborildi: " + ", ".join(f"<code>{_esc(k)}</code>" for k in invalid_keys[:10]))
    if ok or settings_ok:
        lines.append("\nO'zgarishlar kuchga kirishi uchun 🚀 Deploy qiling.")
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("🚀 Deploy", callback_data=f"dev:rdeploy:{service_id}")],
        [InlineKeyboardButton("⚙️ Sozlamalar", callback_data=f"dev:rsettings:{service_id}")],
    ])
    await _edit_menu(context, "\n".join(lines)[:3900], keyboard)


async def on_env_pdf_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Admin yuborgan ENV PDF'ni o'qib, shu servisga o'rnatadi."""
    if not _is_admin(update) or not update.message:
        return ConversationHandler.END
    action = context.user_data.get("dev_action") or {}
    if action.get("type") != "render_env_pdf_import":
        return DEV_MENU
    service_id = str(action.get("service_id") or "")
    back = _back_keyboard(f"dev:rsettings:{service_id}")

    if "dev_msg" not in context.user_data:
        msg = await update.message.reply_text("⏳ Amal bajarilmoqda...")
        context.user_data["dev_msg"] = (msg.chat_id, msg.message_id)

    async def _drop_user_message():
        try:
            await update.message.delete()
        except Exception:
            pass

    doc = update.message.document
    is_pdf = bool(doc) and (
        (doc.file_name or "").lower().endswith(".pdf") or (doc.mime_type or "").lower() == "application/pdf"
    )
    if not is_pdf:
        await _drop_user_message()
        await _edit_menu(context, "⚠️ Iltimos, «ENV'larni PDF qilish» orqali olingan <b>.pdf</b> faylni yuboring.", back)
        return DEV_WAIT_ENVPDF
    if doc.file_size and doc.file_size > _ENV_PDF_MAX_BYTES:
        await _drop_user_message()
        await _edit_menu(context, "⚠️ PDF juda katta (10 MB dan oshmasligi kerak).", back)
        return DEV_WAIT_ENVPDF

    try:
        tg_file = await doc.get_file()
        data = bytes(await tg_file.download_as_bytearray())
    except Exception as exc:
        await _edit_menu(context, f"❌ PDF'ni yuklab bo'lmadi: {_esc(exc)}", back)
        return DEV_WAIT_ENVPDF
    await _drop_user_message()  # ichida maxfiy kalitlar bor — chatda qolmasin

    try:
        payload = await asyncio.to_thread(render_env_pdf.parse_env_pdf, data)
    except render_env_pdf.EnvPdfError as exc:
        await _edit_menu(context, f"❌ {_esc(exc)}", back)
        return DEV_WAIT_ENVPDF
    except Exception as exc:
        logger.error("ENV PDF o'qishda kutilmagan xato: %s", type(exc).__name__)
        await _edit_menu(context, "❌ PDF'ni o'qishda kutilmagan xato yuz berdi.", back)
        return DEV_WAIT_ENVPDF

    entries, invalid = render_env_pdf.split_valid(payload["vars"])
    settings = render_env_pdf.clean_settings(payload.get("settings"))
    if not entries and not settings:
        await _edit_menu(context, "⚠️ PDF'da o'rnatiladigan o'zgaruvchi yoki sozlama topilmadi.", back)
        return DEV_WAIT_ENVPDF

    context.user_data.pop("dev_action", None)
    creds = render_env_pdf.render_credential_keys(entries)
    if creds:
        # Boshqa Render hisobiga ko'chirishda eski RENDER_API_KEY yangisining
        # ustiga yozilsa, panel noto'g'ri hisobni boshqarib qoladi — so'raymiz.
        context.user_data["env_pdf_pending"] = {
            "service_id": service_id,
            "account_id": action.get("account_id", ""),
            "entries": entries,
            "invalid": invalid,
            "settings": settings,
        }
        await _edit_menu(
            context,
            f"📥 PDF o'qildi: <b>{len(entries)}</b> ta o'zgaruvchi.\n\n"
            "⚠️ PDF'da Render ulanish kalitlari bor:\n"
            + "\n".join(f"• <code>{_esc(k)}</code>" for k in creds[:10])
            + "\n\nAgar loyihani <b>boshqa Render hisobiga</b> ko'chirayotgan bo'lsangiz, bularni o'rnatsangiz "
            "yangi servis eski hisobni boshqarib qoladi. Qanday davom etamiz?",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Hammasini o'rnatish", callback_data=f"dev:renvpdfgo:{service_id}:all")],
                [InlineKeyboardButton("⏭ RENDER_* kalitlarsiz o'rnatish", callback_data=f"dev:renvpdfgo:{service_id}:skip")],
                [InlineKeyboardButton("⬅️ Bekor qilish", callback_data=f"dev:rsettings:{service_id}")],
            ]),
        )
        return DEV_MENU

    await _edit_menu(context, f"📥 <b>ENV'lar o'rnatilmoqda...</b> 0/{len(entries)}", back)
    await _apply_env_import(context, service_id, action.get("account_id", ""), entries, invalid, None, settings)
    return DEV_MENU


async def on_audio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update) or not update.message:
        return ConversationHandler.END
    action = context.user_data.get("dev_action") or {}
    if action.get("type") != "pt_audio":
        return DEV_MENU
    file_id = None
    if update.message.audio:
        file_id = update.message.audio.file_id
    elif update.message.document:
        mime = (update.message.document.mime_type or "").lower()
        if mime.startswith("audio/") or (update.message.document.file_name or "").lower().endswith((".mp3", ".m4a", ".ogg", ".wav", ".flac")):
            file_id = update.message.document.file_id
    if not file_id:
        await _edit_menu(context, "⚠️ Iltimos, audio fayl yuboring (MP3/M4A/OGG).", _back_keyboard("dev:pt"))
        context.user_data["dev_action"] = action
        return DEV_WAIT_AUDIO
    config.set_tabrik_setting("audio_file_id", file_id)
    try:
        await update.message.delete()
    except Exception:
        pass
    await _edit_menu(context, "✅ Qo'shiq saqlandi va /tabrik + /pro uchun yoqildi.\n\n" + _pt_text(), _pt_keyboard())
    context.user_data.pop("dev_action", None)
    return DEV_MENU

async def on_bulk_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update):
        return ConversationHandler.END

    action = context.user_data.get("dev_action") or {}
    action_type = action.get("type")
    model = update.message.text.strip()

    try:
        await update.message.delete()
    except Exception:
        pass

    if not model:
        return DEV_MENU

    if action_type == "bulk_func_model":
        provider = action["provider"]
        updated = config.bulk_update_model_by_provider(provider, model)
        if updated:
            names = "\n".join(f"• {_esc(config.AI_FUNCTION_LABELS[p])}" for p in updated)
            text = f"✅ <b>{_esc(provider)}</b> uchun model <b>{_esc(model)}</b> ga o'zgartirildi:\n\n{names}"
        else:
            text = f"⚠️ <b>{_esc(provider)}</b> provider'ida hech qaysi funksiya topilmadi — hech narsa o'zgarmadi."
        await _edit_menu(context, text + "\n\n" + _main_menu_text(), _main_menu_keyboard())

    elif action_type == "bulk_pool_model":
        provider, scope = action["provider"], action["scope"]
        if provider in config.IMAGE_PROVIDERS:
            model = image_clients.normalize_model(provider, model)
            if not model:
                await _edit_menu(
                    context, "⚠️ Model nomi noto'g'ri. Qaytadan yuboring:",
                    _back_keyboard(f"dev:keybulkprov:{provider}"))
                return DEV_WAIT_BULK_MODEL
        updated = config.bulk_update_pool_models(provider, scope, model)
        scope_label = _SCOPE_LABELS.get(scope, scope)
        if updated:
            idxs = ", ".join(f"#{i}" for i in updated)
            text = (
                f"✅ {_esc(_provider_label(provider))} — {scope_label} kalitlar ({idxs}) modeli "
                f"<b>{_esc(model)}</b> ga o'zgartirildi."
            )
        else:
            text = f"⚠️ {_esc(_provider_label(provider))} da mos keladigan kalit topilmadi."
        await _edit_menu(context, text + "\n\n" + _keys_menu_text(), _keys_menu_keyboard())

    context.user_data.pop("dev_action", None)
    return DEV_MENU


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Bekor qilindi.")
    context.user_data.clear()
    return ConversationHandler.END
