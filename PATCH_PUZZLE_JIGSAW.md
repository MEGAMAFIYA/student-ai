# Puzzle Master — haqiqiy jigsaw bo'laklar

Fayllar: webapp/puzzle/index.html, app.js, style.css (server o'zgarmaydi).

- Bo'laklar endi tutqichli (jigsaw) shaklda, sudrab taxtaga qo'yiladi (puzzle-master.html dvigateli).
- 6x4 va 8x6 (kvadrat bo'lmagan) taxtalar qo'llab-quvvatlanadi; rasm nisbatga markazdan qirqiladi.
- Bo'lak shakllari xona ID'dan hosil qilinadi — hamma o'yinchida bir xil.
- Vaqt va reyting avvalgidek /api/puzzle/<xona> orqali (start/finish/replay).
- Tugmalar: 👁 Rasm (2 soniya ko'rsatish), 🔀 Aralash, 🔍 Zoom.

## G'alaba animatsiyasi
- Oxirgi bo'lak qo'yilgach, uning joyidan "suv tomchisi" to'lqini tarqaladi: bo'laklar bir zumda qalqib, qora chiziqlari yo'qoladi.
- To'lqin tugagach rasm tiniq ko'rinadi, ustida vaqt chiqadi, pastda reyting paneli.

## Bo'laklar bir qatorda (navbat)
- Bo'laklar pastda bitta qatorda (6 ta) turadi; biri olinsa, navbatdagi keyingisi o'ng tomondan kiradi (1 2 3 4 5 6 -> 3 olinsa -> 1 2 4 5 6 7).
- Noto'g'ri joyga tashlangan bo'lak qatorga o'z o'rniga qaytadi.
- Taxta ekranda pastroqqa, markazga yaqin joylashtirildi.
