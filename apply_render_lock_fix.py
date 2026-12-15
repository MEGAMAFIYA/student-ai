
#!/usr/bin/env python3
# Student AI: Render polling lock fix. Run from repository root:
# python apply_render_lock_fix.py
from pathlib import Path
import shutil
import tempfile
import py_compile
import sys

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.py"
BOT = ROOT / "bot.py"
OLD_NOTE = ROOT / "PATCH_NOTES_DISTRIBUTED_LOCK_FIX.md"
NEW_NOTE = ROOT / "PATCH_NOTES_RENDER_LOCK_FIX.md"

LOCK_START = "# GitHub Contents API uchun jarayonlararo (distributed) lease-lock."
LOCK_END = "\ndef _github_get_sha"

NEW_LOCK_BLOCK = r"""
# Telegram polling uchun distributed lock.
# Ustuvorlik: Upstash Redis -> Neon/Postgres advisory lock -> GitHub fallback.
# GitHub lock commitlari [skip render] bilan yoziladi, Render build boshlamaydi.
_RUNTIME_LOCK_PREFIX = "student_ai:runtime_lock:"
_GITHUB_LOCK_ROOT = ".bot_runtime_locks"


def _runtime_lock_key(name: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9_.-]+", "_", str(name))
    return f"{_RUNTIME_LOCK_PREFIX}{safe}"


def _render_safe_commit_message(message: str) -> str:
    message = str(message or "chore: update runtime lock").strip()
    return message if "[skip render]" in message.lower() else f"{message} [skip render]"


def _github_lock_url(name: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9_.-]+", "_", str(name))
    return _github_contents_url(f"{_GITHUB_LOCK_ROOT}/{safe}.json")


def _github_lock_read(url: str):
    try:
        with httpx.Client(timeout=15.0) as client:
            response = client.get(url, headers=_github_headers(), params={"ref": GITHUB_BRANCH})
        if response.status_code == 404:
            return None, None
        response.raise_for_status()
        item = response.json()
        encoded = item.get("content", "")
        payload = json.loads(base64.b64decode(encoded).decode("utf-8"))
        return item.get("sha"), payload if isinstance(payload, dict) else {}
    except Exception as exc:
        logger.warning("GitHub distributed lock o'qilmadi: %s: %s", type(exc).__name__, exc)
        return None, None


def _github_lock_put(url: str, payload: dict, sha: str | None, message: str) -> bool:
    body = {
        "message": _render_safe_commit_message(message),
        "content": base64.b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii"),
        "branch": GITHUB_BRANCH,
    }
    if sha:
        body["sha"] = sha
    try:
        with httpx.Client(timeout=15.0) as client:
            response = client.put(url, headers=_github_headers(), json=body)
        return response.status_code in (200, 201)
    except Exception as exc:
        logger.warning("GitHub distributed lock yozilmadi: %s: %s", type(exc).__name__, exc)
        return False


def _github_lock_delete(url: str, owner: str) -> None:
    sha, payload = _github_lock_read(url)
    if not sha or not payload or payload.get("owner") != owner:
        return
    try:
        with httpx.Client(timeout=15.0) as client:
            response = client.request(
                "DELETE", url, headers=_github_headers(),
                json={
                    "message": _render_safe_commit_message("chore: release bot runtime lock"),
                    "sha": sha,
                    "branch": GITHUB_BRANCH,
                },
            )
        if response.status_code not in (200, 204, 404):
            logger.warning("GitHub lock bo'shatilmadi: HTTP %s", response.status_code)
    except Exception as exc:
        logger.warning("GitHub lock bo'shatishda xato: %s: %s", type(exc).__name__, exc)


def _github_lock_renew(url: str, owner: str, lease_seconds: int) -> bool:
    sha, payload = _github_lock_read(url)
    if not sha or not payload or payload.get("owner") != owner:
        return False
    payload["expires_at"] = time.time() + lease_seconds
    return _github_lock_put(url, payload, sha, "chore: renew bot runtime lease")


def _upstash_lock_acquire(key: str, owner: str, lease_seconds: int) -> bool | None:
    response = _upstash_request(["SET", key, owner, "NX", "EX", str(max(10, lease_seconds))])
    if response is None:
        return None
    return response.get("result") == "OK"


def _upstash_lock_renew(key: str, owner: str, lease_seconds: int) -> bool:
    script = (
        "if redis.call('get', KEYS[1]) == ARGV[1] then "
        "return redis.call('expire', KEYS[1], ARGV[2]) else return 0 end"
    )
    response = _upstash_request(["EVAL", script, "1", key, owner, str(max(10, lease_seconds))])
    return bool(response and response.get("result") == 1)


def _upstash_lock_release(key: str, owner: str) -> None:
    script = (
        "if redis.call('get', KEYS[1]) == ARGV[1] then "
        "return redis.call('del', KEYS[1]) else return 0 end"
    )
    response = _upstash_request(["EVAL", script, "1", key, owner])
    if response is None:
        logger.warning("Upstash runtime lock bo'shatilmadi; TTL tugaganda avtomatik bo'shaydi.")


def _postgres_lock_try(conn, name: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (f"student_ai:{name}",))
        row = cur.fetchone()
    return bool(row and row[0])


def _postgres_lock_release(conn, name: str) -> None:
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_unlock(hashtext(%s))", (f"student_ai:{name}",))
    except Exception as exc:
        logger.warning("Postgres runtime lock bo'shatishda xato: %s", exc)


@contextmanager
def github_distributed_lock(name: str, lease_seconds: int = 180, wait_timeout: int = 600, heartbeat: bool = False):
    # Upstash/Neon ishlatilsa GitHub commitlari yaratilmaydi.
    owner = uuid.uuid4().hex
    deadline = time.monotonic() + max(1, wait_timeout)
    backend = ""
    acquired = False
    redis_key = _runtime_lock_key(name)
    postgres_conn = None
    github_url = _github_lock_url(name) if USE_GITHUB else ""

    if USE_UPSTASH:
        backend = "upstash"
        while time.monotonic() < deadline:
            result = _upstash_lock_acquire(redis_key, owner, lease_seconds)
            if result is None:
                logger.error("Upstash runtime lock ishlamadi; boshqa backend tekshiriladi.")
                backend = ""
                break
            if result:
                acquired = True
                break
            time.sleep(1.5)

    if not backend and USE_NEON:
        backend = "postgres"
        postgres_conn = _neon_connect()
        if postgres_conn is not None:
            while time.monotonic() < deadline:
                try:
                    if _postgres_lock_try(postgres_conn, name):
                        acquired = True
                        break
                except Exception as exc:
                    logger.error("Postgres runtime lock xatosi: %s", exc)
                    try:
                        postgres_conn.close()
                    except Exception:
                        pass
                    postgres_conn = None
                    backend = ""
                    break
                time.sleep(1.5)
        else:
            backend = ""

    if not backend and USE_GITHUB:
        backend = "github"
        while time.monotonic() < deadline:
            sha, current = _github_lock_read(github_url)
            now = time.time()
            if current is None:
                candidate = {"owner": owner, "expires_at": now + lease_seconds, "created_at": now}
                acquired = _github_lock_put(github_url, candidate, None, f"chore: acquire {name} runtime lock")
            elif float(current.get("expires_at", 0) or 0) <= now:
                candidate = {"owner": owner, "expires_at": now + lease_seconds, "created_at": now}
                acquired = bool(sha) and _github_lock_put(
                    github_url, candidate, sha, f"chore: take over expired {name} lock"
                )
            if acquired:
                break
            time.sleep(1.5)

    if not backend:
        logger.warning(
            "Distributed lock backend sozlanmagan (UPSTASH_REDIS_REST_URL/TOKEN, "
            "DATABASE_URL yoki GITHUB_TOKEN/GITHUB_REPO). Lokal rejimda lock o'tkazib yuborildi."
        )
        yield True
        return

    if not acquired:
        if postgres_conn is not None:
            try:
                postgres_conn.close()
            except Exception:
                pass
        logger.error("Distributed lock olinmadi: %s (backend=%s, wait_timeout=%ss)", name, backend, wait_timeout)
        yield False
        return

    stop_heartbeat = threading.Event()
    heartbeat_thread = None
    if heartbeat and backend in ("upstash", "github"):
        def _heartbeat_loop():
            interval = max(10, lease_seconds // 3)
            while not stop_heartbeat.wait(interval):
                if backend == "upstash":
                    renewed = _upstash_lock_renew(redis_key, owner, lease_seconds)
                else:
                    renewed = _github_lock_renew(github_url, owner, lease_seconds)
                if not renewed:
                    logger.critical("Distributed lock lease yangilanmadi (%s, backend=%s)", name, backend)
        heartbeat_thread = threading.Thread(target=_heartbeat_loop, name=f"runtime-lock-{name}", daemon=True)
        heartbeat_thread.start()

    try:
        logger.info("DISTRIBUTED_LOCK_ACQUIRED name=%s backend=%s", name, backend)
        yield True
    finally:
        stop_heartbeat.set()
        if heartbeat_thread:
            heartbeat_thread.join(timeout=3)
        if backend == "upstash":
            _upstash_lock_release(redis_key, owner)
        elif backend == "postgres" and postgres_conn is not None:
            _postgres_lock_release(postgres_conn, name)
            try:
                postgres_conn.close()
            except Exception:
                pass
        elif backend == "github":
            _github_lock_delete(github_url, owner)

"""

BOT_OLD = """        # Render rolling deploy paytida eski process hali polling qilayotganida
        # yangisi ham start olishi mumkin. GitHub lease-lock yangi processni
        # eskisi to'liq to'xtab lockni bo'shatguncha kutdiradi. Lease heartbeat
        # bilan yangilanadi; SIGTERM/graceful stop'da finally lock bo'shatiladi.
"""
BOT_NEW = """        # Render rolling deploy paytida eski process hali polling qilayotganida
        # yangisi ham start olishi mumkin. Lock Upstash Redis yoki Postgres'da
        # saqlanadi; GitHub fallback commitlari [skip render] bilan belgilanadi.
        # SIGTERM/graceful stop'da lock finally orqali bo'shatiladi.
"""

PATCH_NOTE = """# Render polling lock va auto-deploy tuzatishi

## O'zgargan fayllar
- `config.py` — polling lock ustuvorligi Upstash Redis -> Postgres advisory lock -> GitHub fallback qilib o'zgartirildi.
- `config.py` — GitHub fallbackdagi acquire/renew/release commitlariga `[skip render]` qo'shiladi.
- `bot.py` — polling lock izohi yangilandi; amaldagi lock chaqiruvi saqlanadi.

## Sabab
Oldingi kod GitHub Contents API orqali lockni har 60 soniyada yangilab commit yaratardi. Render `On Commit` rejimida shu commitlar qayta deployni boshlashi va build pipeline minutlarini sarflashi mumkin edi.

## Sozlash
Render Environment Variables ichida quyidagilardan kamida bittasi bo'lishi kerak:
- `UPSTASH_REDIS_REST_URL` va `UPSTASH_REDIS_REST_TOKEN`; yoki
- `DATABASE_URL` (Postgres); yoki
- mavjud `GITHUB_TOKEN` va `GITHUB_REPO` (zaxira).

`.env` va Render Environment Variables ichidagi token/parollarni o'chirmang yoki ZIP ichidagi fayl bilan almashtirmang. Bitta Render service uchun bitta polling instance ishlating.

Deploydan keyin logda `DISTRIBUTED_LOCK_ACQUIRED ... backend=upstash|postgres|github` yozuvini tekshiring.
"""

def main():
    if not CONFIG.exists() or not BOT.exists():
        raise SystemExit("Skriptni repository root papkasida, config.py va bot.py yonida ishga tushiring.")

    config_text = CONFIG.read_text(encoding="utf-8")
    if "def _upstash_lock_acquire(" not in config_text:
        start = config_text.find(LOCK_START)
        end = config_text.find(LOCK_END, start)
        if start < 0 or end < 0:
            raise SystemExit("config.py ichida kutilgan eski lock bloki topilmadi; hech narsa o'zgartirilmadi.")
        config_text = config_text[:start] + NEW_LOCK_BLOCK.lstrip("\n") + config_text[end:]

    bot_text = BOT.read_text(encoding="utf-8")
    if BOT_OLD in bot_text:
        bot_text = bot_text.replace(BOT_OLD, BOT_NEW, 1)

    with tempfile.TemporaryDirectory(prefix="student-ai-lock-backup-") as tmp:
        tmp = Path(tmp)
        shutil.copy2(CONFIG, tmp / "config.py.before")
        shutil.copy2(BOT, tmp / "bot.py.before")
        CONFIG.write_text(config_text, encoding="utf-8")
        BOT.write_text(bot_text, encoding="utf-8")
        NEW_NOTE.write_text(PATCH_NOTE, encoding="utf-8")
        if OLD_NOTE.exists():
            OLD_NOTE.unlink()
        try:
            py_compile.compile(str(CONFIG), doraise=True)
            py_compile.compile(str(BOT), doraise=True)
        except Exception:
            shutil.copy2(tmp / "config.py.before", CONFIG)
            shutil.copy2(tmp / "bot.py.before", BOT)
            if NEW_NOTE.exists():
                NEW_NOTE.unlink()
            raise

    print("Muvaffaqiyatli: config.py va bot.py yangilandi.")
    print("Yangi hujjat: PATCH_NOTES_RENDER_LOCK_FIX.md")
    print("Eskirgan hujjat olib tashlandi: PATCH_NOTES_DISTRIBUTED_LOCK_FIX.md")
    print("Python sintaksis tekshiruvi o'tdi.")
    print("GitHub'ga commit/push qiling, keyin Render deploy logini tekshiring.")

if __name__ == "__main__":
    main()
