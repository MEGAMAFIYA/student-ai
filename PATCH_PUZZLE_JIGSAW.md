# Puzzle Master — haqiqiy jigsaw bo'laklar

Fayllar: webapp/puzzle/index.html, app.js, style.css (server o'zgarmaydi).

- Bo'laklar endi tutqichli (jigsaw) shaklda, sudrab taxtaga qo'yiladi (puzzle-master.html dvigateli).
- 6x4 va 8x6 (kvadrat bo'lmagan) taxtalar qo'llab-quvvatlanadi; rasm nisbatga markazdan qirqiladi.
- Bo'lak shakllari xona ID'dan hosil qilinadi — hamma o'yinchida bir xil.
- Vaqt va reyting avvalgidek /api/puzzle/<xona> orqali (start/finish/replay).
- Tugmalar: 👁 Rasm (2 soniya ko'rsatish), 🔀 Aralash, 🔍 Zoom.
