# -*- coding: utf-8 -*-
"""tgbot_mcp — MCP-сервер работы с Telegram-ботом tgbot (LXC 31024).

№35 (v1.21): мост агента к Telegram через agent_api контейнера
(http://192.168.99.15:8643, токен-авторизация X-Agent-Token).

Запуск (ZCode config mcp.servers):
  {"command": "python", "args": ["Y:/mcp-configurator/server/tgbot_mcp/server.py"]}

Конфиг (первый найденный):
  env MCP_TGBOT_URL / MCP_TGBOT_TOKEN
  файл Y:/Snegopat-mcp/mcp/tgbot_agent.json {url, token, chat_id}
  файл <репо>/mcp_snegopat.json секция tgbot_agent

Инструменты:
  tg_status            — живость agent_api и юнита tgbot.service
  tg_send_text         — сообщение в чат (chat_id или дефолт владельца)
  tg_send_document     — файл со станции в чат (base64 через agent_api)
  tg_zayavki           — последние заявки бота
  tg_log_tail          — хвост журнала tgbot.service
"""
from __future__ import annotations

import base64
import io
import json
import os
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer

VERSION = "1.20.0"

DEFAULT_CHAT_ID = 304873749


def _config() -> dict:
    url = os.environ.get("MCP_TGBOT_URL")
    token = os.environ.get("MCP_TGBOT_TOKEN")
    chat_id = os.environ.get("MCP_TGBOT_CHAT_ID")
    candidates = [Path(r"Y:\Snegopat-mcp\mcp\tgbot_agent.json"),
                  Path(__file__).resolve().parents[2] / "tgbot_agent.json"]
    for c in candidates:
        if c.is_file():
            data = json.loads(c.read_text(encoding="utf-8"))
            url = url or data.get("url")
            token = token or data.get("token")
            chat_id = chat_id or str(data.get("chat_id") or "")
            break
    if not url or not token:
        raise SystemExit("tgbot_mcp: нет конфига — задайте MCP_TGBOT_URL/"
                         "MCP_TGBOT_TOKEN или файл tgbot_agent.json")
    # №35 (v1.21): фоновый опрос «что нового» — inbox_poll_sec (0 = выключен,
    # дефолт 60) и файл инбокса; настройка в tgbot_agent.json или env
    poll = int(os.environ.get("MCP_TGBOT_POLL_SEC")
               or data.get("inbox_poll_sec") or 0)
    inbox_file = (os.environ.get("MCP_TGBOT_INBOX_FILE")
                  or data.get("inbox_file")
                  or "Y:/Snegopat-mcp/mcp/tgbot_inbox.jsonl")
    return {"url": url.rstrip("/"), "token": token,
            "chat_id": int(chat_id) if chat_id else DEFAULT_CHAT_ID,
            "inbox_poll_sec": poll, "inbox_file": inbox_file}


CFG = _config()
INBOX_STATE = Path(CFG["inbox_file"] + ".state")


def _inbox_cursor() -> str:
    try:
        return INBOX_STATE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _inbox_poll_once() -> int:
    """Один опрос дельты: новые заявки → JSONL инбокса + курсор. Возвращает
    число новых. Ошибки сети/файла глотаются (фоновый поток)."""
    since = _inbox_cursor()
    try:
        res = _get("/inbox_new?since=%s&limit=50" % since)
    except Exception:
        return 0
    items = res.get("items") or []
    if not items:
        return 0
    try:
        with io.open(CFG["inbox_file"], "a", encoding="utf-8") as f:
            for it in items:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
        INBOX_STATE.write_text(res.get("last_id") or since, encoding="utf-8")
        return len(items)
    except OSError:
        return 0


def _inbox_poller():
    import time
    while True:
        try:
            _inbox_poll_once()
        except Exception:
            pass
        time.sleep(max(10, int(CFG["inbox_poll_sec"])))


_POLLER_STARTED = False


def _ensure_poller():
    """Запустить фоновый опросчик, если включён настройкой (inbox_poll_sec>0)."""
    global _POLLER_STARTED
    if _POLLER_STARTED or int(CFG["inbox_poll_sec"]) <= 0:
        return
    import threading
    threading.Thread(target=_inbox_poller, daemon=True).start()
    _POLLER_STARTED = True


CFG = _config()


def _call(method: str, payload: dict) -> dict:
    import urllib.request
    req = urllib.request.Request(
        CFG["url"] + method,
        data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json",
                 "X-Agent-Token": CFG["token"]})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read().decode("utf-8"))


def _get(method_qs: str) -> dict:
    import urllib.request
    req = urllib.request.Request(
        CFG["url"] + method_qs,
        headers={"X-Agent-Token": CFG["token"]})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


mcp = MCPServer(name="tgbot-mcp", version=VERSION,
                instructions="Инструменты Telegram-бота tgbot: отправка "
                             "сообщений/файлов владельцу и в чаты, заявки, "
                             "журнал. Файлы читаются СО СТАНЦИИ агента.")


def tg_status() -> dict:
    """Живость agent_api и юнита tgbot.service."""
    return _get("/status")


def tg_send_text(chat_id: int | None = None, text: str = "") -> dict:
    """Отправить сообщение. chat_id — по умолчанию чат владельца."""
    if not text:
        raise ValueError("text обязателен")
    return _call("/send_text", {"chat_id": int(chat_id or CFG["chat_id"]),
                                "text": text})


def tg_send_document(path: str, chat_id: int | None = None,
                     caption: str = "") -> dict:
    """Отправить файл СО СТАНЦИИ (path — локальный путь, до 50 МБ)."""
    p = Path(path)
    if not p.is_file():
        raise ValueError("файл не найден: %s" % path)
    size = p.stat().st_size
    if size > 50 * 1024 * 1024:
        raise ValueError("файл >50 МБ — лимит Telegram")
    return _call("/send_document", {
        "chat_id": int(chat_id or CFG["chat_id"]),
        "filename": p.name,
        "content_b64": base64.b64encode(p.read_bytes()).decode("ascii"),
        "caption": caption})


def tg_zayavki(limit: int = 10) -> dict:
    """Последние заявки бота (id + метаданные)."""
    return _get("/zayavki?limit=%d" % max(1, min(50, int(limit))))


def tg_log_tail(lines: int = 30) -> dict:
    """Хвост журнала tgbot.service (до 200 строк)."""
    return _get("/logs?lines=%d" % max(1, min(200, int(lines))))


def tg_inbox_new(since_id: str = "", unread_only: bool = False) -> dict:
    """«Что нового» из Telegram: заявки бота с id > курсора. since_id пуст —
    берётся сохранённый курсор (state-файл рядом с инбоксом); unread_only=True —
    только НЕ прочитанные агентом (курсор после вызова сдвигается);
    unread_only=False — просмотр без сдвига курсора. Фоновый опрос
    (inbox_poll_sec в tgbot_agent.json, 0 = выключен) пишет дельту в инбокс-
    файл и двигает курсор автоматически."""
    _ensure_poller()
    since = since_id or _inbox_cursor()
    res = _get("/inbox_new?since=%s&limit=50" % since)
    items = res.get("items") or []
    out = {"ok": bool(res.get("ok")), "since": since,
           "count": len(items), "items": items,
           "last_id": res.get("last_id") or since,
           "poller": "on (poll_sec=%d)" % int(CFG["inbox_poll_sec"])
                     if int(CFG["inbox_poll_sec"]) > 0 else "off"}
    if unread_only and items:
        try:
            INBOX_STATE.write_text(out["last_id"], encoding="utf-8")
        except OSError:
            pass
    return out


for _fn, _name in ((tg_status, "tg_status"), (tg_send_text, "tg_send_text"),
                   (tg_send_document, "tg_send_document"),
                   (tg_inbox_new, "tg_inbox_new"), (tg_zayavki, "tg_zayavki"),
                   (tg_log_tail, "tg_log_tail")):
    mcp.add_tool(_fn, name=_name)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream.encoding and stream.encoding.lower().replace("-", "") != "utf8":
                stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    mcp.run()


if __name__ == "__main__":
    main()
