# ♟️ chess-analyzer-bot

Telegram-бот, который разбирает шахматные партии. Пришли PGN — получи разбор как на Lichess: точность, ошибки, зевки, лучшие ходы.

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://python.org)
[![Rust](https://img.shields.io/badge/Rust-stable-000000?logo=rust&logoColor=white)](https://rust-lang.org)
[![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)](https://docker.com)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

## Что умеет

- ✅ Классифицирует каждый ход: **Best**, **?!** неточность, **?** ошибка, **??** зевок
- 📊 Считает точность и WPL по шкале Lichess
- 💥 Показывает худшие моменты партии с лучшей альтернативой
- 📂 Работает с PGN-файлами и текстом прямо в Telegram

## Как запустить

```bash
docker build -t chess-analyzer-bot .
docker run -e BOT_TOKEN=your_token -e WEBHOOK_HOST=https://your-domain.com -p 8080:8080 chess-analyzer-bot
```

🔑 Нужен BOT_TOKEN от [BotFather](https://t.me/BotFather) и публичный хост для webhook.

## Как это работает

```
📱 Telegram → 🐍 bot.py → 🦀 chess-analyzer-rs → ♟️ Stockfish
```

- **🐍 bot.py** — принимает сообщения, запускает Rust-бинарник, рисует отчёт
- **🦀 analyzer-rs** — парсит PGN, дёргает Stockfish для каждой позиции, считает статистику
- **♟️ Stockfish** — движок, который оценивает позиции

## Стек

| Слой | Технология | Иконка |
|------|-----------|--------|
| Бот | Python 3.12, aiogram 3, aiohttp | 🐍 |
| Ядро | Rust, shakmaty, pgn-reader | 🦀 |
| Движок | Stockfish (UCI) | ♟️ |
| Деплой | Docker (2-stage build) | 🐳 |

## Команды

- `/start` — 👋 приветствие
- `/help` — ❓ справка
- Пришли `.pgn`-файл или текст партии — 📊 получишь разбор

## Лицензия

📄 MIT — см. [LICENSE](LICENSE).

---

Сделано с ❤️ к шахматам и открытому коду.
