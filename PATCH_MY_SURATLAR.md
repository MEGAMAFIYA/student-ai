# /my — 🗂 Suratlarimni ko'rish

Fayllar: `handlers/my_cabinet.py`, `my_cabinet_db.py`, `github_storage.py`, `tests/test_my_cabinet_photos.py`

- /my menyusida yangi tugma: **🗂 Suratlarimni ko'rish**.
- Bosilganda yuklangan suratlar Telegramga alohida-alohida yuboriladi (eski → yangi), har birining ostida **🗑 O'chirish** tugmasi.
- Eng pastda alohida xabar: **⬅️ Orqaga** (asosiy /my menyusiga qaytaradi).
- 🗑 bosilsa surat bazadan o'chadi (faqat egasi uchun — SQL'da `user_id` tekshiriladi) va chatdagi xabar olib tashlanadi.
- Bir bosishda oxirgi 30 ta surat yuboriladi (`MAX_VIEW_PHOTOS`); jami soni sarlavhada ko'rsatiladi. Ikki marta bosilsa takrorlanmaydi.
- Yangi baza funksiyalari: `list_user_photo_blobs`, `delete_photo`. Mavjud jadval/boshqa funksiyalar o'zgarmagan (puzzle va /pro ishlashda davom etadi).
- Sinov: `python -m unittest tests.test_my_cabinet_photos`
