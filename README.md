# ♟️ chess-analyzer-bot

Telegram-бот, который разбирает шахматные партии. Пришли PGN — получи разбор как на Lichess: точность, ошибки, зевки, лучшие ходы.

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://python.org)
[![Rust](https://img.shields.io/badge/Rust-stable-000000?logo=rust&logoColor=white)](https://rust-lang.org)
[![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)](https://docker.com)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

## Что умеет

- Классифицирует каждый ход: **Best**, **?!** неточность, **?** ошибка, **??** зевок
- Считает точность и WPL по шкале Lichess
- Показывает худшие моменты партии с лучшей альтернативой
- Работает с PGN-файлами и текстом прямо в Telegram

## Как запустить

```bash
docker build -t chess-analyzer-bot .
docker run -e BOT_TOKEN=your_token -e WEBHOOK_HOST=https://your-domain.com -p 8080:8080 chess-analyzer-bot
```

Нужен BOT_TOKEN от [BotFather](https://t.me/BotFather) и публичный хост для webhook.

## Как это работает

```
[telegram] → [python] bot.py → [rust] chess-analyzer-rs → [chess] Stockfish
```

| Компонент | Иконка | Роль |
|-----------|--------|------|
| bot.py | <img src="https://cdn.simpleicons.org/python/3776AB" width="20" height="20"/> | Python + aiogram: сообщения, webhook, отчёт |
| analyzer-rs | <img src="https://cdn.simpleicons.org/rust/000000" width="20" height="20"/> | Rust: парсинг PGN, вызовы Stockfish, статистика |
| Stockfish | <img src="https://cdn.simpleicons.org/chessdotcom/01A0A0" width="20" height="20"/> | UCI-движок: оценка позиций |
| Docker | <img src="https://cdn.simpleicons.org/docker/2496ED" width="20" height="20"/> | Контейнеризация, 2-stage build |

## Стек

| Слой | Технология | Иконка |
|------|-----------|--------|
| Бот | Python 3.12, aiogram 3, aiohttp | <img src="https://cdn.simpleicons.org/python/3776AB" width="16" height="16"/> |
| Ядро | Rust, shakmaty, pgn-reader | <img src="https://cdn.simpleicons.org/rust/000000" width="16" height="16"/> |
| Движок | Stockfish (UCI) | <img src="https://cdn.simpleicons.org/chessdotcom/01A0A0" width="16" height="16"/> |
| Деплой | Docker (2-stage build) | <img src="https://cdn.simpleicons.org/docker/2496ED" width="16" height="16"/> |
| Telegram | Bot API, webhook | <img src="https://cdn.simpleicons.org/telegram/26A5E4" width="16" height="16"/> |

## Команды

- `/start` — приветствие
- `/help` — справка
- Пришли `.pgn`-файл или текст партии — получишь разбор

## Лицензия

MIT — см. [LICENSE](LICENSE).

---

Сделано с любовью к шахматам и открытому коду.
