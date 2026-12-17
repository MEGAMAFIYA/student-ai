# Surat raqami bo‘yicha faqat preview ko‘rsatish

O‘zgargan fayllar:
- `handlers/inline_query.py`
- `puzzle_master.py`

## Ishlash tartibi
- `@Student_ai_uz_bot surat` — avvalgidek 6×4 va 8×6 Puzzle Master o‘yin natijalarini chiqaradi.
- `@Student_ai_uz_bot surat 1` yoki `@Student_ai_uz_bot surat (1)` — 1-suratni inline natijada ko‘rsatadi.
- `@Student_ai_uz_bot surat 5` yoki `@Student_ai_uz_bot surat (5)` — 5-suratni inline natijada ko‘rsatadi.

Raqamlangan buyruq faqat surat preview qiladi. Natija captionida 6×4 va 8×6 o‘lchamlari ko‘rsatiladi. U xona yaratmaydi, o‘yinni boshlash tugmasini chiqarmaydi va o‘yin havolasini bermaydi.

Raqamlash My Kabinet bazasidagi `created_at ASC` tartibiga asoslanadi: eng eski surat — 1.
