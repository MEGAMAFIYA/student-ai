# Puzzle Master — surat raqamini tanlash

O'zgargan fayllar:
- `handlers/inline_query.py`
- `puzzle_master.py`
- `bot.py`

GitHub'ga shu uch faylni mavjud joylariga almashtirib yuklang.

Yangi ishlash tartibi:
- `@Student_ai_uz_bot surat 1` — birinchi yuklangan surat.
- `@Student_ai_uz_bot surat 5` — beshinchi yuklangan surat.
- `@Student_ai_uz_bot surat (5)` — xuddi shu beshinchi surat.
- `@Student_ai_uz_bot surat` — eng oxirgi yuklangan surat.

Surat inline natijada ko'rinadi. Uni chatga yuborgandan keyin pastidagi `6×4` yoki `8×6` tugmasi orqali puzzle o'lchami tanlanadi. Tanlovdan so'ng o'yinni boshlash havolasi chiqadi.

Eslatma: suratlar bazadagi `created_at ASC` tartibida, ya'ni eng eski surat 1-raqam hisoblanadi. Yangi suratlar keyingi raqamni oladi.
