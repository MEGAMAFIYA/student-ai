"""Puzzle Master: do'stlar bilan asinxron, vaqt bo'yicha reytingli puzzle."""
import json, logging, os, re, secrets, threading, time
from urllib.parse import urlsplit
import config, webapp_security
import github_storage

log = logging.getLogger(__name__)
_LOCK = threading.RLock()
_FILE = 'puzzle_master_rooms.json'
_KEY = 'student_ai_puzzle_master_rooms'
_ROOMS = {}
_loaded = False
_PENDING_IMAGE_PICKS = {}
_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'webapp', 'puzzle')


def _load():
    global _loaded, _ROOMS
    if _loaded: return
    raw, _ = config.persist_read(_FILE, _KEY)
    try: _ROOMS = json.loads(raw) if raw else {}
    except Exception: _ROOMS = {}
    _loaded = True


def _save():
    try:
        raw = json.dumps(_ROOMS, ensure_ascii=False, separators=(',', ':'))
        config.persist_write(_FILE, _KEY, raw, commit_message='🧩 Puzzle Master xonalari yangilandi')
    except Exception:
        log.exception('Puzzle Master saqlashda xato')


def choose_image(user_id: int):
    photos = []
    try: photos = github_storage.list_user_photos(int(user_id)) or []
    except Exception: log.exception('Foydalanuvchi rasmlarini olishda xato')
    photos = [x for x in photos if isinstance(x, str) and x.startswith('https://')]
    return secrets.choice(photos) if photos else None


def choose_numbered_image(user_id: int, number: int | None = None):
    """Foydalanuvchi suratlari eski-yangiga qarab 1 dan raqamlanadi."""
    photos = []
    try:
        photos = github_storage.list_user_photos(int(user_id)) or []
    except Exception:
        log.exception('Foydalanuvchi rasmlarini olishda xato')
    photos = [x for x in photos if isinstance(x, str) and x.startswith('https://')]
    if not photos:
        return None, 0, 0
    if number is None:
        number = len(photos)
    if number < 1 or number > len(photos):
        return None, len(photos), number
    return photos[number - 1], len(photos), number


def create_image_pick(user_id: int, image: str) -> str:
    token = secrets.token_urlsafe(7).replace('-', '').replace('_', '')[:10]
    _PENDING_IMAGE_PICKS[token] = {'user_id': int(user_id), 'image': image, 'created': time.time()}
    # Eskirgan tanlovlarni xotiradan tozalash.
    for key, value in list(_PENDING_IMAGE_PICKS.items()):
        if time.time() - value.get('created', 0) > 1800:
            _PENDING_IMAGE_PICKS.pop(key, None)
    return token


def consume_image_pick(token: str, user_id: int):
    item = _PENDING_IMAGE_PICKS.pop(str(token), None)
    if not item or item['user_id'] != int(user_id):
        return None
    return item['image']

def create_room(user_id: int, cols: int, image=None) -> str:
    if cols not in (6, 8): raise ValueError('Noto‘g‘ri puzzle o‘lchami')
    if image is None: image = choose_image(user_id)
    rid = secrets.token_urlsafe(9).replace('-', '').replace('_', '')[:12]
    room = {'id': rid, 'owner': int(user_id), 'cols': cols, 'rows': 4 if cols == 6 else 6,
            'image': image, 'created': time.time(), 'players': {}}
    with _LOCK:
        _load(); _ROOMS[rid] = room; _save()
    return rid


def room_url(rid: str, username=None) -> str:
    # Telegram Direct/Main Mini App deep-link — initData aynan shu orqali keladi.
    bot = (username or config.BOT_USERNAME_FALLBACK).strip().lstrip('@')
    return f'https://t.me/{bot}?startapp=puzzle_{rid}&mode=fullscreen'


def _json(handler, code, data):
    body = json.dumps(data, ensure_ascii=False).encode()
    handler.send_response(code); handler.send_header('Content-Type','application/json; charset=utf-8')
    handler.send_header('Cache-Control','no-store'); handler.send_header('Content-Length',str(len(body))); handler.end_headers(); handler.wfile.write(body)


def _read_body(handler):
    try:
        n = min(int(handler.headers.get('Content-Length','0')), 20000)
        return json.loads(handler.rfile.read(n) or b'{}')
    except Exception: return {}


def _auth(data, handler=None):
    """(uid, ism) yoki None. initData: X-Telegram-Init-Data sarlavhasi -> body/query 'init_data'.
    Rad etilsa sababi log'ga yoziladi va handler._pz_reason ga qo'yiladi (foydalanuvchiga ko'rsatiladi)."""
    raw = ''
    if handler is not None:
        raw = (handler.headers.get('X-Telegram-Init-Data') or '').strip()
    raw = raw or str(data.get('init_data') or '')
    reason = None
    user = webapp_security.verify_telegram_init_data(raw, config.TELEGRAM_TOKEN) if raw else None
    if not raw:
        reason = 'initData_bosh'
    elif not user:
        # Sababni aniqlash: imzo to'g'rimi (faqat eskirganmi) yoki umuman noto'g'rimi.
        late = webapp_security.verify_telegram_init_data(raw, config.TELEGRAM_TOKEN, max_age_seconds=10 ** 9)
        reason = 'initData_eskirgan' if late else ('token_yoq' if not config.TELEGRAM_TOKEN else 'imzo_xato')
    if reason:
        log.warning('🧩 Puzzle auth rad etildi: %s (initData uzunligi=%d, UA=%s)', reason, len(raw), ((handler.headers.get('User-Agent') or '')[:100] if handler is not None else ''))
        if handler is not None: handler._pz_reason = reason
        return None
    try: return int(user.get('id')), (user.get('first_name') or 'O‘yinchi')[:60]
    except Exception: return None


def _room_view(room, uid):
    p = room['players'].get(str(uid), {})
    ranking = []
    for k, v in room['players'].items():
        best = v.get('best')
        if best is not None: ranking.append({'user_id': int(k), 'name': v.get('name','O‘yinchi'), 'time_ms': int(best)})
    ranking.sort(key=lambda x: (x['time_ms'], x['user_id']))
    return {'room': room['id'], 'cols': room['cols'], 'rows': room['rows'],
            'image': room.get('image') or '/miniapp/puzzle/default.svg',
            'started': bool(p.get('started_at')), 'finished': bool(p.get('finished_at')),
            'elapsed_ms': (max(0, int((time.time() - p.get('started_at')) * 1000)) if p.get('started_at') and not p.get('finished_at') else (p.get('best') or 0)),
            'ranking': ranking, 'player_count': len(room['players'])}


def handle_api(handler):
    path = urlsplit(handler.path).path
    rid = path.rsplit('/',1)[-1]
    log.info('🧩 Puzzle API: %s xona=%s sarlavha_initData=%s', handler.command, rid, 'bor' if handler.headers.get('X-Telegram-Init-Data') else 'yo‘q')
    if not re.fullmatch(r'[A-Za-z0-9]{6,16}', rid): return _json(handler,400,{'error':'Xona ID noto‘g‘ri'})
    if handler.command == 'GET':
        from urllib.parse import parse_qs
        q = parse_qs(urlsplit(handler.path).query); auth = _auth({'init_data': (q.get('init_data') or [''])[0]}, handler)
        if not auth: return _json(handler,401,{'error':'Telegram orqali oching','reason':getattr(handler,'_pz_reason','')})
        with _LOCK:
            _load(); room = _ROOMS.get(rid)
            if not room: log.warning('🧩 Puzzle xona topilmadi: %s', rid); return _json(handler,404,{'error':'Xona topilmadi'})
            return _json(handler,200,_room_view(room,auth[0]))
    if handler.command == 'POST':
        data = _read_body(handler); auth = _auth(data, handler)
        if not auth: return _json(handler,401,{'error':'Telegram tasdiqlanmadi','reason':getattr(handler,'_pz_reason','')})
        uid, name = auth; action = data.get('action')
        with _LOCK:
            _load(); room = _ROOMS.get(rid)
            if not room: log.warning('🧩 Puzzle xona topilmadi: %s', rid); return _json(handler,404,{'error':'Xona topilmadi'})
            player = room['players'].setdefault(str(uid), {'name':name,'attempts':[],'best':None})
            player['name'] = name
            if action == 'start':
                if not player.get('started_at') or player.get('finished_at'):
                    player['started_at'] = time.time(); player['finished_at'] = None
            elif action == 'finish':
                if not player.get('started_at'): return _json(handler,409,{'error':'Avval o‘yinni boshlang'})
                if not player.get('finished_at'):
                    elapsed = max(1, int((time.time()-player['started_at'])*1000))
                    player['finished_at'] = time.time(); player['attempts'].append(elapsed)
                    player['best'] = min(player['attempts'])
            elif action == 'replay':
                player['started_at'] = None; player['finished_at'] = None
            else: return _json(handler,400,{'error':'Noma’lum amal'})
            _save(); return _json(handler,200,_room_view(room,uid))
    return _json(handler,405,{'error':'Method not allowed'})


def serve_static(handler):
    path = urlsplit(handler.path).path
    files = {'/miniapp/puzzle/':'index.html','/miniapp/puzzle/index.html':'index.html',
             '/miniapp/puzzle/app.js':'app.js','/miniapp/puzzle/style.css':'style.css',
             '/miniapp/puzzle/default.svg':'default.svg'}
    name = files.get(path)
    if not name: return False
    if name == 'index.html': log.info('🧩 Puzzle sahifasi ochildi: %s', handler.path[:120])
    try:
        with open(os.path.join(_DIR,name),'rb') as f: body=f.read()
    except OSError: return False
    import mimetypes
    ct = mimetypes.guess_type(name)[0] or 'application/octet-stream'
    handler.send_response(200); handler.send_header('Content-Type',ct+('; charset=utf-8' if ct.startswith('text') or name.endswith('.js') else ''))
    handler.send_header('Cache-Control','no-cache'); handler.send_header('Content-Length',str(len(body))); handler.end_headers(); handler.wfile.write(body)
    return True
