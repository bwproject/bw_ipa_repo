# bw_ipa_repo

Telegram-бот + FastAPI для self-host IPA repository с Telegram Mini App и отдельной веб-панелью администратора.

## Возможности

- Публичный AltStore-совместимый индекс: `/repo/index.json` (AltStore, SideStore, LiveContainer и совместимые клиенты)
- Автоматическая пересборка `repo/index.json` при запуске и каждые 20 минут
- Telegram Bot и Telegram Mini App (загрузка и редактирование)
- Веб-панель администратора: `/admin`
- Управление IPA-файлами и метаданными, ручная и автоматическая пересборка `index.json`
- Журнал действий веб-администратора

## Настройка

1. Создай `.env` из `.env.example`.
2. Заполни `BOT_TOKEN`, `SERVER_HOST`, `PORT`, `SERVER_URL`, `ADMIN_ID` и `ALLOWED_IDS`.
3. Укажи пароль веб-панели обычным текстом в `ADMIN_PASSWORD`. Файл `.env` исключён из Git через `.gitignore` — не добавляй реальные пароли и токены в репозиторий.
4. Задай `ADMIN_USERNAME` и `ADMIN_SESSION_SECRET`. Секрет сессии должен содержать минимум 32 символа. Сгенерировать его можно командой:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

5. При работе через HTTPS оставь `ADMIN_COOKIE_SECURE=true`.
6. Установи зависимости и запусти:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
python main.py
```

Открой `https://<домен>/admin`. Авторизация использует пароль из `ADMIN_PASSWORD`, подписанную HttpOnly/SameSite=Strict cookie, ограничение частоты попыток входа и CSRF-токен для изменяющих запросов.

## Хранение

IPA и JSON — `repo/packages`, изображения — `repo/images`, публичный индекс — `repo/index.json`, аудит — `repo/admin_audit.jsonl`. Индекс автоматически пересобирается при запуске и далее каждые 20 минут; в него попадают IPA, для которых есть одноимённый JSON-файл метаданных. Runtime-файлы и секреты не коммитить.
