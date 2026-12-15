# Render polling lock va auto-deploy tuzatishi

## O'zgargan fayllar
- `config.py` — polling lock ustuvorligi Upstash Redis -> Postgres advisory lock -> GitHub fallback qilib o'zgartiriladi.
- `config.py` — GitHub fallbackdagi acquire/renew/release commitlariga `[skip render]` qo'shiladi.
- `bot.py` — polling lock izohi yangilanadi; amaldagi lock chaqiruvi saqlanadi.

## Sabab
Oldingi kod GitHub Contents API orqali lockni har 60 soniyada yangilab commit yaratardi. Render `On Commit` rejimida shu commitlar qayta deployni boshlashi va build pipeline minutlarini sarflashi mumkin edi.

## Sozlash
Render Environment Variables ichida quyidagilardan kamida bittasi bo'lishi kerak:
- `UPSTASH_REDIS_REST_URL` va `UPSTASH_REDIS_REST_TOKEN`; yoki
- `DATABASE_URL` (Postgres); yoki
- mavjud `GITHUB_TOKEN` va `GITHUB_REPO` (zaxira).

`.env` va Render Environment Variables ichidagi token/parollarni o'chirmang yoki ZIP ichidagi fayl bilan almashtirmang. Bitta Render service uchun bitta polling instance ishlating.

Deploydan keyin logda `DISTRIBUTED_LOCK_ACQUIRED ... backend=upstash|postgres|github` yozuvini tekshiring.
