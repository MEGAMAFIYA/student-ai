"""inline_media + ommaviy URL aniqlash testlari (haqiqiy HTTP server bilan)."""
import hashlib
import http.client
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import config
import inline_media


class _Handler(BaseHTTPRequestHandler):
    """bot.HealthHandler'dagi inline-media yo'nalishining aynan o'zi."""

    def do_GET(self):
        if self.path.startswith(inline_media.URL_PREFIX):
            inline_media.serve(self, head=False)
        else:
            self.send_response(200)
            self.end_headers()

    def do_HEAD(self):
        if self.path.startswith(inline_media.URL_PREFIX):
            inline_media.serve(self, head=True)
        else:
            self.send_response(200)
            self.end_headers()

    def log_message(self, *a):
        pass


class PublicBaseUrlTests(unittest.TestCase):
    R = staticmethod(config.resolve_public_base_url)

    def test_render_url_used(self):
        env = {"RENDER_EXTERNAL_URL": "https://student-ai-wknj.onrender.com"}
        self.assertEqual(self.R(env), ("https://student-ai-wknj.onrender.com", "RENDER_EXTERNAL_URL"))

    def test_render_wins_over_stale_public_base_url(self):
        env = {"RENDER_EXTERNAL_URL": "https://new.onrender.com", "PUBLIC_BASE_URL": "https://student-flah.onrender.com"}
        self.assertEqual(self.R(env)[0], "https://new.onrender.com")

    def test_fallback_to_public_base_url(self):
        self.assertEqual(self.R({"PUBLIC_BASE_URL": "https://bot.example.com"}), ("https://bot.example.com", "PUBLIC_BASE_URL"))

    def test_neither_set(self):
        self.assertEqual(self.R({}), ("", ""))
        self.assertEqual(self.R({"RENDER_EXTERNAL_URL": "  ", "PUBLIC_BASE_URL": ""}), ("", ""))

    def test_trailing_slashes_stripped(self):
        self.assertEqual(self.R({"PUBLIC_BASE_URL": " https://a.example.com/// "})[0], "https://a.example.com")

    def test_invalid_render_falls_back_and_unsafe_rejected(self):
        env = {"RENDER_EXTERNAL_URL": "ftp://x", "PUBLIC_BASE_URL": "https://ok.example.com"}
        self.assertEqual(self.R(env), ("https://ok.example.com", "PUBLIC_BASE_URL"))
        for bad in ("http://public.example.com", "https://user:pw@a.com", "https://a.com/?x=1", "https://", "javascript://x"):
            self.assertEqual(self.R({"PUBLIC_BASE_URL": bad}), ("", ""), bad)

    def test_scheme_added_and_localhost_http_allowed(self):
        self.assertEqual(self.R({"PUBLIC_BASE_URL": "app.onrender.com"})[0], "https://app.onrender.com")
        self.assertEqual(self.R({"PUBLIC_BASE_URL": "http://localhost:10000"})[0], "http://localhost:10000")

    def test_url_change_picked_up_without_code_change(self):
        a = self.R({"RENDER_EXTERNAL_URL": "https://student-flah.onrender.com"})[0]
        b = self.R({"RENDER_EXTERNAL_URL": "https://student-ai-wknj.onrender.com"})[0]
        self.assertNotEqual(a, b)
        self.assertEqual(b, "https://student-ai-wknj.onrender.com")


class MediaServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls._dir_patch = patch.object(inline_media, "MEDIA_DIR", os.path.join(cls.tmp.name, "media"))
        cls._dir_patch.start()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.small = os.path.join(cls.tmp.name, "small.mp4")
        cls.small_data = bytes(range(256)) * 40  # 10240 bayt
        with open(cls.small, "wb") as f:
            f.write(cls.small_data)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls._dir_patch.stop()
        cls.tmp.cleanup()

    def _publish(self, path=None, kind="video", base="https://student-ai-wknj.onrender.com"):
        with patch.object(config, "PUBLIC_BASE_URL", base):
            return inline_media.publish(path or self.small, kind)

    def _req(self, method, path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request(method, path, headers=headers or {})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r, body

    def _local_path(self, url):
        return url[url.index(inline_media.URL_PREFIX):]

    def test_publish_requires_base_url_with_clear_error(self):
        with patch.object(config, "PUBLIC_BASE_URL", ""):
            with self.assertRaises(RuntimeError) as cm:
                inline_media.publish(self.small, "video")
        self.assertIn("RENDER_EXTERNAL_URL", str(cm.exception))
        self.assertIn("PUBLIC_BASE_URL", str(cm.exception))

    def test_publish_url_uses_public_host_not_localhost(self):
        url = self._publish()
        self.assertTrue(url.startswith("https://student-ai-wknj.onrender.com/inline-media/"))
        self.assertTrue(url.endswith(".mp4"))
        self.assertNotIn("localhost", url)
        self.assertNotIn("//inline-media", url)

    def test_publish_missing_file(self):
        with patch.object(config, "PUBLIC_BASE_URL", "https://x.example.com"):
            with self.assertRaises(FileNotFoundError):
                inline_media.publish(os.path.join(self.tmp.name, "nope.mp4"), "video")

    def test_get_200_headers_and_body(self):
        r, body = self._req("GET", self._local_path(self._publish()))
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Content-Type"), "video/mp4")
        self.assertEqual(int(r.getheader("Content-Length")), len(self.small_data))
        self.assertEqual(r.getheader("Accept-Ranges"), "bytes")
        self.assertEqual(body, self.small_data)

    def test_head_200_no_body(self):
        r, body = self._req("HEAD", self._local_path(self._publish()))
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Content-Type"), "video/mp4")
        self.assertEqual(int(r.getheader("Content-Length")), len(self.small_data))
        self.assertEqual(body, b"")

    def test_range_206(self):
        p = self._local_path(self._publish())
        r, body = self._req("GET", p, {"Range": "bytes=100-199"})
        self.assertEqual(r.status, 206)
        self.assertEqual(r.getheader("Content-Range"), f"bytes 100-199/{len(self.small_data)}")
        self.assertEqual(int(r.getheader("Content-Length")), 100)
        self.assertEqual(body, self.small_data[100:200])
        r, body = self._req("GET", p, {"Range": "bytes=10000-"})
        self.assertEqual((r.status, body), (206, self.small_data[10000:]))
        r, body = self._req("GET", p, {"Range": "bytes=-50"})
        self.assertEqual((r.status, body), (206, self.small_data[-50:]))
        r, body = self._req("GET", p, {"Range": "bytes=0-999999"})  # end size'dan oshsa qirqiladi
        self.assertEqual((r.status, body), (206, self.small_data))

    def test_range_invalid_416_and_multi_range_full(self):
        p = self._local_path(self._publish())
        r, _ = self._req("GET", p, {"Range": "bytes=99999-"})
        self.assertEqual(r.status, 416)
        self.assertEqual(r.getheader("Content-Range"), f"bytes */{len(self.small_data)}")
        r, _ = self._req("GET", p, {"Range": "bytes=abc-"})
        self.assertEqual(r.status, 416)
        r, body = self._req("GET", p, {"Range": "bytes=0-1,5-6"})
        self.assertEqual((r.status, body), (200, self.small_data))

    def test_head_with_range(self):
        r, body = self._req("HEAD", self._local_path(self._publish()), {"Range": "bytes=0-9"})
        self.assertEqual((r.status, body), (206, b""))
        self.assertEqual(int(r.getheader("Content-Length")), 10)

    def test_missing_file_404(self):
        url = self._publish()
        path = self._local_path(url)
        os.remove(os.path.join(inline_media.MEDIA_DIR, path[len(inline_media.URL_PREFIX):]))
        for m in ("GET", "HEAD"):
            r, _ = self._req(m, path)
            self.assertEqual(r.status, 404, m)

    def test_wrong_token_404(self):
        self._publish()
        for tok in ("0" * 32 + ".mp4", "abc.mp4", "", "x" * 200 + ".mp4", "a" * 32 + ".exe"):
            for m in ("GET", "HEAD"):
                r, body = self._req(m, inline_media.URL_PREFIX + tok)
                self.assertEqual(r.status, 404, (m, tok))
                self.assertNotIn(b"\x00", body)

    def test_expired_token_404(self):
        path = self._local_path(self._publish())
        with patch.object(inline_media, "MEDIA_TTL_SEC", -1):
            r, _ = self._req("GET", path)
        self.assertEqual(r.status, 404)

    def test_path_traversal_blocked(self):
        secret = os.path.join(self.tmp.name, "secret.mp4")
        with open(secret, "wb") as f:
            f.write(b"SECRET")
        self._publish()
        attempts = [
            "../secret.mp4", "..%2fsecret.mp4", "%2e%2e/secret.mp4", "..\\secret.mp4",
            "/etc/passwd", f"../{os.path.basename(secret)}",
            self.tmp.name + "/secret.mp4",
        ]
        for a in attempts:
            self.assertIsNone(inline_media.resolve_path(a), a)
            r, body = self._req("GET", inline_media.URL_PREFIX + a)
            self.assertEqual(r.status, 404, a)
            self.assertNotIn(b"SECRET", body)
        # xom (normallashtirilmagan) so'rov ham
        r, body = self._req("GET", "/inline-media/../secret.mp4")
        self.assertNotEqual(body, b"SECRET")

    def test_query_string_ignored(self):
        r, body = self._req("GET", self._local_path(self._publish()) + "?x=1")
        self.assertEqual((r.status, body), (200, self.small_data))

    def test_audio_content_type(self):
        a = os.path.join(self.tmp.name, "a.mp3")
        with open(a, "wb") as f:
            f.write(b"ID3" + b"\0" * 100)
        r, _ = self._req("HEAD", self._local_path(self._publish(a, "audio")))
        self.assertEqual(r.getheader("Content-Type"), "audio/mpeg")

    def test_large_file_streamed_intact(self):
        big = os.path.join(self.tmp.name, "big.mp4")
        h = hashlib.sha256()
        with open(big, "wb") as f:
            for i in range(60):  # 60 MB
                chunk = (bytes([i % 251]) * 1024 * 1024)
                f.write(chunk)
                h.update(chunk)
        path = self._local_path(self._publish(big))
        r, body = self._req("GET", path)
        self.assertEqual(r.status, 200)
        self.assertEqual(int(r.getheader("Content-Length")), 60 * 1024 * 1024)
        self.assertEqual(hashlib.sha256(body).hexdigest(), h.hexdigest())
        # o'rtadan diapazon
        r, part = self._req("GET", path, {"Range": f"bytes={5*1024*1024}-{5*1024*1024+9}"})
        self.assertEqual((r.status, part), (206, bytes([5]) * 10))

    def test_logs_do_not_contain_full_token(self):
        url = self._publish()
        token = url.rsplit("/", 1)[1].split(".")[0]
        with self.assertLogs("inline_media", level="INFO") as cm:
            self._req("GET", self._local_path(url))
            self._req("GET", inline_media.URL_PREFIX + "0" * 32 + ".mp4")
        joined = "\n".join(cm.output)
        self.assertNotIn(token, joined)
        self.assertIn("404", joined)
        with self.assertLogs("inline_media", level="INFO") as cm2:
            self._publish()
        self.assertIn("onrender.com", "\n".join(cm2.output))
        self.assertNotIn(inline_media.safe_url(url), "")  # safe_url ishlaydi
        self.assertNotIn(token, inline_media.safe_url(url))

    def test_cleanup_removes_file(self):
        path = self._local_path(self._publish())
        name = path[len(inline_media.URL_PREFIX):]
        inline_media._cleanup_token(name)
        self.assertFalse(os.path.exists(os.path.join(inline_media.MEDIA_DIR, name)))
        r, _ = self._req("GET", path)
        self.assertEqual(r.status, 404)


if __name__ == "__main__":
    unittest.main()
