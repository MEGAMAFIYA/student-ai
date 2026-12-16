# Inline surat/Puzzle Master va Mini App tuzatishlari

## Tuzatilgan muammolar
1. `handlers/inline_query.py`
   - `puzzle_` va `draw_` natijalari, `surat`, `/rasim` inline so'rovlari tanlanganda umumiy matnli AI fallback'iga o'tmaydi.
   - Inline `rasm ...` natijasining cache'i yo'qolgan bo'lsa ham so'rov matnli AI'ga yuborilmaydi.
   - Cache mavjud bo'lsa, `rasm ...` uchun mo'ljallangan AI rasm generatsiyasi odatdagidek ishlaydi.

2. `handlers/universal_chat.py`
   - Telegram inline natijani oddiy matn xabari sifatida uzatgan holatda Puzzle Master va 1v1 Rasm xabarlari universal AI'dan chiqariladi.

3. `webapp/puzzle/app.js`
   - Puzzle Master deep-link `?startapp=puzzle_<room>` parametrini Telegram Mini App `initDataUnsafe.start_param` orqali o'qiydi. Avval kod faqat `?room=` qidirgani uchun Telegram startapp havolasida xona ID topilmasdi.
   - POST so'rovlaridagi `init()` noto'g'ri chaqiruvi `getInitData()` bilan almashtirildi. Aks holda o'yinni boshlash/tugatish amallari init data yubormasligi mumkin edi.

## Muhim sozlama
`https://t.me/<bot_username>?startapp=puzzle_<room>` havolasi BotFather'da botning Main Mini App manzili `https://student-flah.onrender.com/miniapp/puzzle/` qilib sozlangan bo'lishini talab qiladi. Koddagi URL va frontend deep-link o'qilishi tuzatildi, ammo BotFather sozlamasini koddan tasdiqlab bo'lmaydi.

## Deploy
ZIP ichidagi fayllarni loyihaning tegishli joylariga joylashtiring, GitHub'ga yuboring va Render deploy qiling. `.env` va runtime/cache fayllari ZIP'ga kiritilmagan.
