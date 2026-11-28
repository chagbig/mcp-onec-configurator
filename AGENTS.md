# AGENTS.md — правила работы агента с mcp-configurator

Правила для ИИ-агентов (ZCode/Copilot/Cursor), подключённых через MCP-сервер
`mcp-snegopat` к живому конфигуратору 1С. Читайте ПЕРЕД первыми правками.

## Среда

- MCP-сервер: `mcp-snegopat` (77+ инструментов), транспорт stdio; HTTP+token —
  для удалённой станции (РУКОВОДСТВО-АДМИНИСТРАТОРА.md §10).
- Второй MCP: `tgbot-mcp` — Telegram-бот (отправка отчётов/файлов владельцу,
  заявки, журнал бота).
- CLI-дубли для CI: renovate_ext, cf_diff, cf_arbiter, build_ext, uia_value_probe,
  player, doc_counters (без LLM).

## Базы: какая какая

- Рабочие тестовые базы: `empty_mcp`, `empty2`, `empty85` (8.5.1) — в них можно
  менять метаданные и сохранять.
- **PROD-базы в own_bases НЕ трогать** — правки метаданных разрешены только
  базам из own_bases; если база рабочая — только чтение (пресет `analysis`).
- Платформы: 8.3.27 и 8.5.1 (allowed_platforms). Карты меню per-платформа:
  `menu_map.<8.3.27|8.5.1>.json` — перед первой работой с новой платформой
  снимите карту `uia_menu_map` на этой сессии.

## Гварды и безопасность

- Деструктивное — двухфазно: `md_delete` без confirm=true отдаёт план.
- Перед серией правок дерева: `checkpoint` (cf-архив + дельта журнала) —
  точка отката. Откат — `cfg_load_cf` вручную.
- При focusHwnd=0 (конфигуратор в фоне) — честный отказ; выведите окно на
  передний план и повторите. Модалки — modal-guard снимает сам.
- Клики/меню — только из тика моста (mouse_click/menu_invoke); station-клики
  1С игнорирует. Ввод текста в поля — `field_set` (ValuePattern), не type_text.
- Пароли никогда не попадают в логи/отчёты (user_watch VK-only, right_audit).

## Типовой порядок работы

1. `list_sessions` → `ping` → найдите pid (8.3 или 8.5 — влияют на карту меню).
2. `context_map` — ориентация в конфигурации одним вызовом.
3. Правки: `md_add_child`/`module_set`/`form_set_xml` … после `checkpoint`.
4. Контроль: `syntax_check`, `query_validate`, `module_structure`.
5. Приёмка: `cf_archive_cf` → `cf_arbiter` / `yaxunit_run` / `right_audit`.
6. Доставка: `mcp_to_line --cfe`, `update_db_cfg` (PROD — только confirm=true).
7. Смоук: `enterprise_smoke`, `journal_dashboard`, отчёт владельцу через
   `tg_send_document`.

## Долгие операции

`ext_build_from_cf` (2 ГБ пара ~50 мин) — action="start" (фон) + action="status".
renovate_ext — полный конвейер одним прогоном. Таймауты per-op — bridge_configure.

## Известные ловушки (кратко)

- Заявки Telegram — JSONL: парсить построчно.
- COM не прерываем: query_validate/eventlog — timeout_s, STA-поток.
- Заголовок живого дерева: 8.3 — «Конфигурация <п>/<!>», 8.5 — «Конфигурация *».
- Модалка хранилища «бывает не всегда» — modal-guard + Esc-канал М-5.
- UNICODE-ввод клавиатурой 1С фильтрует — используйте field_set.
- Регистрация: тесты обязательны к прогону (python -m unittest discover -s tests),
  doc_counters --check перед сборкой поставки.
