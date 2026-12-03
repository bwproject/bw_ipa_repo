# bw_ipa_repo

Telegram-бот + FastAPI для self-host IPA repository с Telegram Mini App и отдельной веб-панелью администратора.

## Возможности

- Публичный индекс: `/repo/index.json`
- Telegram Bot и Telegram Mini App (загрузка и редактирование)
- Веб-панель администратора: `/admin`
- Управление IPA-файлами и метаданными, пересборка `index.json`
- Журнал действий веб-администратора

## Запуск

1. Создай `.env` из `.env.example`.
2. Заполни `BOT_TOKEN`, `SERVER_URL`, `PORT`.
3. Для панели задай `ADMIN_USERNAME`, `ADMIN_PASSWORD` и `ADMIN_SESSION_SECRET`. Последний должен содержать минимум 32 символа. Сгенерировать: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
4. При работе через HTTPS оставь `ADMIN_COOKIE_SECURE=true`.
5. Установи зависимости и запусти:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
python main.py
```

Открой `https://<домен>/admin`. Авторизация использует подписанную HttpOnly/SameSite=Strict cookie, ограничение частоты попыток входа и CSRF-токен для изменяющих запросов.

## Хранение

IPA и JSON — `repo/packages`, изображения — `repo/images`, индекс — `repo/index.json`, аудит — `repo/admin_audit.jsonl`. Runtime-файлы и секреты не коммитить.
