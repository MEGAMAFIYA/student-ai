# My Kabinet Database sozlash

Render > PostgreSQL'da alohida PostgreSQL database yarating (yoki alohida Neon project/database). Uning Internal/External connection string qiymatini Render Web Service > Environment ichida quyidagicha qo‘shing:

- `MY_CABINET_DATABASE_URL` = yangi My Kabinet PostgreSQL connection string

`DATABASE_URL` o‘zgarmaydi: u Student AI'ning avvalgi umumiy ma'lumotlari uchun qoladi. `MY_CABINET_DATABASE_URL` esa faqat foydalanuvchi rasmlari uchun. Jadval birinchi rasm yuklanganda avtomatik yaratiladi: `my_cabinet_photos`.

`PUBLIC_BASE_URL` (yoki Render `RENDER_EXTERNAL_URL`) ham to‘g‘ri sozlangan bo‘lishi kerak, chunki Mini App va tabriknoma rasmlarni `/my-cabinet/photo/<id>` manzilidan oladi. `psycopg2-binary` requirements.txt ichida allaqachon mavjud.

Rasm ma'lumotlari PostgreSQL `BYTEA` ustunida saqlanadi; GitHub repo'ga rasm yuklanmaydi.
