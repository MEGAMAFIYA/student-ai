#!/usr/bin/env python3
from pathlib import Path
import zipfile
import sys

bot_path = Path("bot.py")
inline_path = Path("handlers/inline_query.py")
for p in (bot_path, inline_path):
    if not p.is_file():
        print(f"XATO: {p} topilmadi. Skriptni loyiha root papkasida ishga tushiring.")
        sys.exit(1)

bot = bot_path.read_text(encoding="utf-8")
inline = inline_path.read_text(encoding="utf-8")

registration = '    app.add_handler(CallbackQueryHandler(inline_query.puzzle_image_pick_callback, pattern=r"^puzzlepick:"))'
if registration not in bot:
    print("XATO: bot.py dagi puzzle callback registration topilmadi; patch to'xtatildi.")
    sys.exit(2)

if "async def puzzle_image_pick_callback(" not in inline:
    old = '            caption=caption, parse_mode="HTML",\n        )], cache_time=0, is_personal=True)'
    new = (
        '            caption=caption, parse_mode="HTML",\n'
        '            reply_markup=InlineKeyboardMarkup([[\n'
        '                InlineKeyboardButton("6×4 (24 bo‘lak)", callback_data=f"puzzlepick:{user.id}:{selected_number}:6x4"),\n'
        '                InlineKeyboardButton("8×6 (48 bo‘lak)", callback_data=f"puzzlepick:{user.id}:{selected_number}:8x6"),\n'
        '            ]]),\n'
        '        )], cache_time=0, is_personal=True)'
    )
    if old not in inline:
        print("XATO: numbered photo preview bloki kutilgan ko'rinishda topilmadi.")
        sys.exit(3)
    inline = inline.replace(old, new, 1)
    inline += '''

# Puzzle Master numbered-photo preview callback.
# This only acknowledges the selected size; it never creates a room or starts a game.
async def puzzle_image_pick_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query is None:
        return
    parts = (query.data or "").split(":")
    if len(parts) != 4 or parts[0] != "puzzlepick":
        await query.answer("Tugma ma'lumoti noto'g'ri.", show_alert=True)
        return
    try:
        owner_id = int(parts[1])
        photo_number = int(parts[2])
    except (TypeError, ValueError):
        await query.answer("Surat ma'lumoti noto'g'ri.", show_alert=True)
        return
    if query.from_user.id != owner_id:
        await query.answer("Bu surat previewi boshqa foydalanuvchiga tegishli.", show_alert=True)
        return
    sizes = {"6x4": ("6×4", 24), "8x6": ("8×6", 48)}
    selected = sizes.get(parts[3])
    if selected is None:
        await query.answer("Puzzle o'lchami noto'g'ri.", show_alert=True)
        return
    label, pieces = selected
    await query.answer(
        f"{photo_number}-surat uchun {label} ({pieces} bo‘lak) tanlandi. "
        "Bu faqat preview — o‘yin boshlanmadi.",
        show_alert=False,
    )
'''

# Back up both originals once.
for p in (bot_path, inline_path):
    backup = p.with_name(p.name + ".before_puzzle_preview_fix")
    if not backup.exists():
        backup.write_text(p.read_text(encoding="utf-8"), encoding="utf-8")

# Compile both before writing.
compile(bot, str(bot_path), "exec")
compile(inline, str(inline_path), "exec")
inline_path.write_text(inline, encoding="utf-8")

zip_path = Path("student-ai-fixed-files.zip")
with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
    z.write(bot_path, "bot.py")
    z.write(inline_path, "handlers/inline_query.py")
print("TAYYOR: ikkala Python fayl sintaksis tekshiruvidan o'tdi.")
print(f"ZIP yaratildi: {zip_path.resolve()}")
