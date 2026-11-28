# -*- coding: utf-8 -*-
"""№35 (v1.21): tgbot_mcp — инструменты MCP-сервера бота. Транспорт
(agent_api) подменяется локальным HTTP-сервером; верифицируются: маршруты,
токен-заголовок, чат-id дефолт, лимиты, base64, ошибка пустого text,
config из env/файла."""
from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tgbot_mcp"))

# №35 (v1.21): сервер и модуль tg — МОДУЛЬНЫЕ fixtures (setUpModule), чтобы
# сервер жил весь прогон модуля (родитель + наследник TestInboxNew)
INBOX = [
    {"id": "20260901-100000-111", "meta": {"когда": "2026-09-01"}},
    {"id": "20260902-100000-111", "meta": {"когда": "2026-09-02"}},
]
TOKEN = "test-token-abc"


def setUpModule() -> None:
    global seen, srv, tg, thread

    seen = []
    this = sys.modules[__name__]

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _reply(self, obj):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            seen.append(("GET", self.path, self.headers.get("X-Agent-Token")))
            if self.path.startswith("/status"):
                self._reply({"service": "agent_api", "ok": True,
                             "bot_unit": "active"})
            elif self.path.startswith("/zayavki"):
                self._reply({"ok": True, "count": 1, "items": [{"id": "x"}]})
            elif self.path.startswith("/logs"):
                self._reply({"ok": True, "log": "строка1\nстрока2"})
            elif self.path.startswith("/inbox_new"):
                import urllib.parse as _up
                q = _up.parse_qs(_up.urlparse(self.path).query)
                since = q.get("since", [""])[0]
                items = [i for i in INBOX if i["id"] > since]
                self._reply({"ok": True, "since": since,
                             "count": len(items), "items": items,
                             "last_id": items[-1]["id"] if items else since})
            else:
                self._reply({"ok": False, "error": "unknown"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen.append(("POST", self.path, self.headers.get("X-Agent-Token"), body))
            if self.path == "/send_text":
                if not body.get("text"):
                    return self._reply({"ok": False, "error": "text пуст"})
                self._reply({"ok": True, "message_id": 42})
            elif self.path == "/send_document":
                content = base64.b64decode(body.get("content_b64") or "")
                self._reply({"ok": True, "file": body.get("filename"),
                             "bytes": len(content)})
            else:
                self._reply({"ok": False, "error": "unknown"})

        def log_message(self, fmt, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    os.environ["MCP_TGBOT_URL"] = "http://127.0.0.1:%d" % port
    os.environ["MCP_TGBOT_TOKEN"] = TOKEN
    os.environ["MCP_TGBOT_CHAT_ID"] = "304873749"
    import server as tg  # noqa: E402
    this.tg = tg


def tearDownModule() -> None:
    srv.shutdown()
    for k in ("MCP_TGBOT_URL", "MCP_TGBOT_TOKEN", "MCP_TGBOT_CHAT_ID"):
        os.environ.pop(k, None)


class TestTgbotMcp(unittest.TestCase):

    def test_status_and_token_header(self) -> None:
        res = tg.tg_status()
        self.assertTrue(res["ok"])
        self.assertEqual(seen[-1][2], TOKEN)

    def test_send_text_uses_default_chat(self) -> None:
        res = tg.tg_send_text(text="привет")
        self.assertEqual(res["message_id"], 42)
        op = seen[-1]
        self.assertEqual(op[1], "/send_text")
        self.assertEqual(op[3]["chat_id"], 304873749)
        self.assertEqual(op[3]["text"], "привет")

    def test_send_text_empty_raises(self) -> None:
        with self.assertRaises(ValueError):
            tg.tg_send_text(text="")

    def test_send_document_base64(self) -> None:
        p = Path(tg.__file__).resolve()  # любой существующий файл
        res = tg.tg_send_document(path=str(p), caption="тест")
        self.assertEqual(res["ok"], True)
        self.assertEqual(res["bytes"], p.stat().st_size)
        op = seen[-1]
        self.assertEqual(op[1], "/send_document")
        self.assertEqual(op[3]["filename"], p.name)

    def test_send_document_missing_raises(self) -> None:
        with self.assertRaises(ValueError):
            tg.send_document if False else tg.tg_send_document(
                path=r"Z:\нет\такого.txt")

    def test_zayavki_limit_clamped(self) -> None:
        tg.tg_zayavki(limit=999)
        self.assertIn("limit=50", seen[-1][1])

    def test_log_tail(self) -> None:
        res = tg.tg_log_tail(lines=5)
        self.assertIn("строка1", res["log"])


class TestInboxNew(unittest.TestCase):
    """№35 (v1.21): tg_inbox_new — курсор, unread_only, фоновый опрос."""

    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory(prefix="mcp-inbox-")
        self.root = Path(self.tmp.name)
        self.state = self.root / "state.json"
        self.inbox = self.root / "inbox.jsonl"
        # перепривязка state/inbox к tmp (CFG глобальный — патчим атрибуты)
        self.orig_state = tg.INBOX_STATE
        self.orig_inbox = tg.CFG["inbox_file"]
        tg.INBOX_STATE = self.state
        tg.CFG["inbox_file"] = str(self.inbox)
        tg.CFG["inbox_poll_sec"] = 0

    def tearDown(self) -> None:
        tg.INBOX_STATE = self.orig_state
        tg.CFG["inbox_file"] = self.orig_inbox
        tg.CFG["inbox_poll_sec"] = 0
        self.tmp.cleanup()

    def test_view_no_cursor_shift(self) -> None:
        res = tg.tg_inbox_new(since_id="", unread_only=False)
        self.assertEqual(res["count"], 2)
        self.assertFalse(self.state.exists())  # просмотр курсор не двигает

    def test_unread_only_moves_cursor(self) -> None:
        res = tg.tg_inbox_new(since_id="", unread_only=True)
        self.assertEqual(res["count"], 2)
        self.assertEqual(self.state.read_text(encoding="utf-8"),
                         "20260902-100000-111")
        res2 = tg.tg_inbox_new(since_id="", unread_only=True)
        self.assertEqual(res2["count"], 0)  # дельта исчерпана

    def test_since_id_explicit(self) -> None:
        res = tg.tg_inbox_new(since_id="20260901-100000-111",
                                   unread_only=True)
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["items"][0]["id"], "20260902-100000-111")

    def test_background_poller_writes_inbox_file(self) -> None:
        tg.CFG["inbox_poll_sec"] = 10
        tg._POLLER_STARTED = False
        tg._ensure_poller()
        import time
        for _ in range(30):
            if self.inbox.exists() and self.state.exists():
                break
            time.sleep(0.1)
        self.assertTrue(self.inbox.exists(), "инбокс-файл не появился")
        lines = self.inbox.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(self.state.read_text(encoding="utf-8"),
                         "20260902-100000-111")

    def test_poller_off_setting(self) -> None:
        tg.CFG["inbox_poll_sec"] = 0
        tg._POLLER_STARTED = False
        tg._ensure_poller()
        res = tg.tg_inbox_new(since_id="")
        self.assertEqual(res["poller"], "off")
        self.assertFalse(self.inbox.exists())


if __name__ == "__main__":
    unittest.main()

