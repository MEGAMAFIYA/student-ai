# Puzzle (inline `surat`) — "Telegram orqali oching" tuzatishi

Fayllar: `webapp/puzzle/app.js`, `webapp/index.html`, `puzzle_master.py`

- Puzzle xona ID'ni `?room=` dan YOKI Telegram `start_param` (`puzzle_<xona>`) dan oladi.
- initData topilmasa darhol xato bermaydi: ~2 soniya kutadi (tg.initData, URL hash, sessionStorage).
- Router (`webapp/index.html`) initData'ni puzzle'ga URL hash (`#tgWebAppData=`) orqali ham uzatadi.
- Xato chiqsa ekran pastida diagnostika qatori ko'rinadi (platforma, initData uzunligi, start_param).
- Server logida rad etilgan so'rov User-Agent bilan yoziladi.

MUHIM: BotFather → Bot Settings → Main Mini App URL = `https://<domen>/miniapp/` bo'lsin
(eski PATCH_INLINE_SURAT_MINIAPP.md dagi `/miniapp/puzzle/` tavsiyasi endi shart emas).
