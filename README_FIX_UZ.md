# Student AI — Render deploy fix

`bot.py`` dagi `inline_query.puzzle_image_pick_callback` ro'yxatdan o'tkazilgan, lekin `handlers/inline_query.py` ichida funksiya yo'q edi. Shu sabab Render start vaqtida `AttributeError` bilan to'xtagan.

`apply_fix.py`:
1. Yetishmayotgan callback funksiyasini `handlers/inline_query.py` ga qo'shadi.
2. `surat 1` kabi raqamlangan surat previewi ostiga 6×4 va 8×6 tugmalarini qo'shadi.
3. Tugmalar faqat o'lchamni tanlanganini bildiradi; o'yin xonasi yaratmaydi va o'yinni boshlamaydi.
4. Ikkala Python faylni sintaksis tekshiruvidan o'tkazadi.
5. Faqat `bot.py` va `handlers/inline_query.py` fayllaridan `student-ai-fixed-files.zip` yaratadi.

## Ishlatish
1. `apply_fix.py` ni Replit loyihasining root papkasiga yuklang.
2. Shell'da `python apply_fix.py` ni bajaring.
3. Skript yaratgan `student-ai-fixed-files.zip` ichidagi ikki faylni GitHub'dagi ayni yo'llariga almashtiring.
4. Render'da deploy qiling.

Skript eski fayllarning `.before_puzzle_preview_fix` nusxasini saqlaydi.
