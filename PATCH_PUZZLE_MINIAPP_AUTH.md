Puzzle Master Mini App auth fix

Replace webapp/puzzle/app.js with the file in this patch.

Fixes:
- Telegram initData is read once and retained for the page lifetime, so the initial check no longer consumes the sessionStorage value before the first API request.
- POST actions now send getInitData() instead of calling the undefined init() function.

No other project files are changed.
