#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Агент-API для mcp-onec-configurator (v1.20, №35): HTTP-мост вокруг бота
tgbot для MCP-сервера на станции. stdlib, без зависимостей.

Аутентификация: заголовок X-Agent-Token, сверяется с AGENT_TOKEN из
/etc/tgbot/agent.env (создаётся при установке). Порт 8643 (LAN).

Эндпоинты:
  GET  /status                — живость сервиса и бота (поллинг по journalctl)
  POST /send_text             {chat_id, text}
  POST /send_document         {chat_id, filename, content_b64, caption?}
  GET  /zayavki?limit=N       — последние заявки (id, даты, имена)
  GET  /logs?lines=N          — хвост journalctl -u tgbot
"""
import base64
import io
import json
import os
import subprocess
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

PORT = 8643
SETTINGS = "/etc/tgbot/agent.env"
BOT_UNIT = "tgbot.service"
ZAYAVKI_DIR = "/srv/tgbot/zayavki"


def настройки():
    ток = {}
    for строка in io.open(SETTINGS, encoding="utf-8"):
        строка = строка.strip()
        if "=" in строка and not строка.startswith("#"):
            k, v = строка.split("=", 1)
            ток[k.strip()] = v.strip()
    if not ток.get("AGENT_TOKEN") or not ток.get("TG_BOT_TOKEN"):
        raise SystemExit("в %s нет AGENT_TOKEN/TG_BOT_TOKEN" % SETTINGS)
    return ток


НАСТРОЙКИ = настройки()


def tg_call(метод, поля: dict, файл=None) -> dict:
    token = НАСТРОЙКИ["TG_BOT_TOKEN"]
    boundary = uuid.uuid4().hex
    body = b""
    for k, v in поля.items():
        body += (("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                  % (boundary, k, str(v))).encode("utf-8"))
    if файл:
        имя, содержимое = файл
        body += (("--%s\r\nContent-Disposition: form-data; name=\"document\"; "
                  "filename=\"%s\"\r\nContent-Type: application/octet-stream\r\n\r\n"
                  % (boundary, имя)).encode("utf-8") + содержимое
                 + ("\r\n--%s--\r\n" % boundary).encode("utf-8"))
    else:
        body += ("\r\n--%s--\r\n" % boundary).encode("utf-8")
    req = urllib.request.Request(
        "https://api.telegram.org/bot%s/%s" % (token, метод),
        data=body, method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _auth(self):
        return self.headers.get("X-Agent-Token") == НАСТРОЙКИ["AGENT_TOKEN"]

    def do_GET(self):
        if not self._auth():
            return self._json(401, {"ok": False, "error": "unauthorized"})
        u = urlparse(self.path)
        if u.path == "/status":
            out = subprocess.run(["systemctl", "is-active", BOT_UNIT],
                                 capture_output=True, text=True)
            self._json(200, {"service": "agent_api", "ok": True,
                             "bot_unit": out.stdout.strip()})
        elif u.path == "/zayavki":
            qs = parse_qs(u.query)
            limit = int(qs.get("limit", ["10"])[0])
            items = []
            if os.path.isdir(ZAYAVKI_DIR):
                names = sorted(os.listdir(ZAYAVKI_DIR))[-max(1, limit):]
                for name in names:
                    meta = os.path.join(ZAYAVKI_DIR, name, "svedeniya.json")
                    entry = {"id": name}
                    if os.path.isfile(meta):
                        try:
                            # svedeniya.json — JSONL: валидная запись последней строкой
                            last = None
                            for ln in io.open(meta, encoding="utf-8"):
                                ln = ln.strip()
                                if not ln:
                                    continue
                                try:
                                    last = json.loads(ln)
                                except json.JSONDecodeError:
                                    continue
                            if last is not None:
                                entry["meta"] = last
                            else:
                                entry["meta_error"] = "нет валидных JSON-строк"
                        except Exception as e:
                            entry["meta_error"] = str(e)[:120]
                    items.append(entry)
            self._json(200, {"ok": True, "count": len(items), "items": items})
        elif u.path == "/inbox_new":
            # №35 (v1.21): дельта заявок с id > since (timestamp-префикс id
            # сортируется лексикографически); since пуст — последние limit
            qs = parse_qs(u.query)
            since = str(qs.get("since", [""])[0])
            limit = int(qs.get("limit", ["20"])[0])
            items = []
            if os.path.isdir(ZAYAVKI_DIR):
                names = sorted(n for n in os.listdir(ZAYAVKI_DIR)
                               if n > since)
                for name in names[-max(1, limit):]:
                    meta = os.path.join(ZAYAVKI_DIR, name, "svedeniya.json")
                    entry = {"id": name}
                    if os.path.isfile(meta):
                        try:
                            last = None
                            for ln in io.open(meta, encoding="utf-8"):
                                ln = ln.strip()
                                if not ln:
                                    continue
                                try:
                                    last = json.loads(ln)
                                except json.JSONDecodeError:
                                    continue
                            entry["meta"] = last  # JSONL: валидная запись последней строкой
                        except Exception as e:
                            entry["meta_error"] = str(e)[:120]
                    items.append(entry)
            self._json(200, {"ok": True, "since": since,
                             "count": len(items), "items": items,
                             "last_id": items[-1]["id"] if items else since})
        elif u.path == "/logs":
            qs = parse_qs(u.query)
            lines = str(max(1, min(200, int(qs.get("lines", ["30"])[0]))))
            out = subprocess.run(["journalctl", "-u", BOT_UNIT, "-n", lines,
                                  "--no-pager", "-o", "cat"],
                                 capture_output=True, text=True)
            self._json(200, {"ok": True, "log": out.stdout[-8000:]})
        else:
            self._json(404, {"ok": False, "error": "unknown path"})

    def do_POST(self):
        if not self._auth():
            return self._json(401, {"ok": False, "error": "unauthorized"})
        u = urlparse(self.path)
        try:
            длина = int(self.headers.get("Content-Length") or 0)
            поля = json.loads(self.rfile.read(длина).decode("utf-8"))
        except Exception as e:
            return self._json(400, {"ok": False, "error": "bad body: %s" % e})
        chat_id = поля.get("chat_id")
        if not chat_id:
            return self._json(400, {"ok": False, "error": "chat_id обязателен"})
        if u.path == "/send_text":
            text = str(поля.get("text") or "")
            if not text:
                return self._json(400, {"ok": False, "error": "text пуст"})
            res = tg_call("sendMessage", {"chat_id": chat_id, "text": text})
            return self._json(200, {"ok": bool(res.get("ok")),
                                    "message_id": (res.get("result") or {}).get("message_id")})
        if u.path == "/send_document":
            try:
                content = base64.b64decode(поля.get("content_b64") or "")
            except Exception as e:
                return self._json(400, {"ok": False, "error": "content_b64: %s" % e})
            if not content:
                return self._json(400, {"ok": False, "error": "content_b64 пуст"})
            res = tg_call("sendDocument",
                          {"chat_id": chat_id,
                           "caption": str(поля.get("caption") or "")[:1024]},
                          файл=(str(поля.get("filename") or "file.bin"), content))
            doc = (res.get("result") or {}).get("document") or {}
            return self._json(200, {"ok": bool(res.get("ok")),
                                    "file": doc.get("file_name"),
                                    "bytes": doc.get("file_size")})
        return self._json(404, {"ok": False, "error": "unknown path"})

    def log_message(self, fmt, *args):  # тише в journalctl
        pass


if __name__ == "__main__":
    print("agent_api: порт %d, token-файл %s" % (PORT, SETTINGS), flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
