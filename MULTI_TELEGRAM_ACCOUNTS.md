# Ko'p Telegram akkaunt (👥 Guruh)

## Ulash (Render > Environment)
| Akkaunt | O'zgaruvchi |
|---|---|
| 1-akkaunt (avvalgidek) | `TG_API_ID`, `TG_API_HASH`, `TG_SESSION` |
| 2-akkaunt | `TG_SESSION_2` |
| 3-akkaunt | `TG_SESSION_3` |
| ... istalgancha | `TG_SESSION_4`, `TG_SESSION_5`, ... |

* `TG_SESSION2` va `TELEGRAM_SESSION_2` ham qabul qilinadi.
* API kalitlar ixtiyoriy: `TG_API_ID_2` / `TG_API_HASH_2`. Berilmasa 1-akkauntnikidan olinadi.
* Har bir sessiya — Telethon `StringSession` (USER akkaunt, bot emas).

## Ishlash qoidasi
* **👑 Asosiy akkaunt** (standart: 1-akkaunt) — kino, reklama, Al yordamchi, qo'shiq qidirish va boshqa hamma funksiyalar.
* **/developer > 👥 Guruh** — 📥 yig'ish, 📤 qo'shish, 🔁 ko'chirish **barcha faol akkauntlarda parallel**,
  natija har akkaunt uchun alohida: `Jami / Qo'shildi / O'tkazib yuborildi`.
* Akkaunt ishlamay qolsa (sessiya o'lgan, guruhda yo'q, PeerFlood...) faqat o'sha akkaunt to'xtaydi;
  «▶️ Davom etish» faqat tugallanmagan akkauntlarni davom ettiradi.
* 🔁 Ko'chirishda a'zolar akkauntlar o'rtasida bo'linadi (`user_id % akkauntlar_soni`) — ikki marta qo'shilmaydi.
* 📥 Yig'ish: har akkaunt a'zolarni o'z kontaktlariga saqlaydi. 📤 Qo'shish: har akkaunt o'z kontaktlarini qo'shadi.
  Akkaunt shu guruhda a'zo bo'lishi kerak.

## Boshqarish
/developer > 👥 Guruh > ⚙️ Sozlamalar > **👑 Asosiy akkauntni tanlash** — akkauntlar ro'yxati (👑 asosiyda),
birini bossangiz: «Asosiy qilib tayinlash» va «Faolsizlantirish / Faollashtirish».
Asosiy akkauntni faolsizlantirib bo'lmaydi (avval boshqasini asosiy qiling).
Holat `storage` dagi `group_settings` ga yoziladi (`tg_primary`, `tg_disabled`).
