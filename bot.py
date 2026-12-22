import asyncio
import json
import logging
import os
import subprocess

import chess

from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiohttp import web

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.environ["BOT_TOKEN"]
PORT = int(os.environ.get("PORT", 8080))
WEBHOOK_HOST = os.environ.get("WEBHOOK_HOST", "").rstrip("/")
WEBHOOK_PATH = "/webhook"
WEBHOOK_URL = f"{WEBHOOK_HOST}{WEBHOOK_PATH}" if WEBHOOK_HOST else ""
RUST_BIN = os.environ.get("RUST_BIN", "/usr/local/bin/chess-analyzer-rs")

# Ссылки — конкретный репозиторий, а не профиль
REPO_URL = os.environ.get("REPO_URL", "https://github.com/Kimi-svga/chess-analyzer-bot")
DEV_URL = "https://t.me/realkiml"

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


def analyze_pgn_rust(pgn_text: str) -> dict:
    """Вызывает Rust-бинарник, передаёт PGN через stdin, читает JSON из stdout."""
    try:
        proc = subprocess.run(
            [RUST_BIN],
            input=pgn_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=300,
        )
    except subprocess.TimeoutExpired:
        return {"error": "Анализ занял слишком много времени"}
    except FileNotFoundError:
        return {"error": f"Rust-бинарник не найден: {RUST_BIN}"}

    if proc.returncode != 0:
        try:
            err = json.loads(proc.stderr.strip())
            return {"error": err.get("error", proc.stderr.strip())}
        except Exception:
            return {"error": proc.stderr.strip() or f"exit code {proc.returncode}"}

    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        return {"error": f"Некорректный JSON от Rust: {e}"}


def welcome_text() -> str:
    return (
        "♟ <b>Шахматный анализатор партий</b>\n\n"
        "Я разбираю PGN-партии через Stockfish, а всю логику анализа "
        "считает <b>Rust-ядро</b>:\n"
        "• классификация ходов: Best, ?! Неточность, ? Ошибка, ?? Зевок\n"
        "• точность и WPL по шкале Lichess\n"
        "• лучшие и худшие моменты партии\n\n"
        "<b>Как пользоваться:</b>\n"
        "1. Пришли PGN-файл (.pgn)\n"
        "2. Или вставь текст партии сообщением\n"
        "3. Жди отчёт — анализ занимает до минуты\n\n"
        "🔓 <b>Открытый код:</b> <a href=\"{repo}\">chess-analyzer-bot</a>\n"
        "👤 <b>Разработчик:</b> <a href=\"{dev}\">@realkiml</a>"
    ).format(repo=REPO_URL, dev=DEV_URL)


def welcome_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📂 Открытый код", url=REPO_URL)],
        [InlineKeyboardButton(text="👤 Разработчик", url=DEV_URL)],
    ])


@dp.message(Command("start"))
async def start(message: types.Message):
    await message.answer(
        welcome_text(),
        parse_mode="HTML",
        reply_markup=welcome_keyboard(),
        disable_web_page_preview=True,
    )


@dp.message(Command("help"))
async def help_cmd(message: types.Message):
    await message.answer(
        "Пришли <b>PGN-файл</b> (.pgn) или <b>текст партии</b> — разберу.\n"
        "Анализ выполняет <b>Rust-ядро</b> + Stockfish.\n\n"
        f"🔓 Код: <a href=\"{REPO_URL}\">{REPO_URL}</a>\n"
        f"👤 Разработчик: <a href=\"{DEV_URL}\">@realkiml</a>\n\n"
        "Команды: /start — приветствие, /help — справка.",
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


def uci_to_san(fen: str, uci: str) -> str:
    """Конвертирует UCI-ход в SAN используя FEN позиции."""
    try:
        board = chess.Board(fen)
        move = chess.Move.from_uci(uci)
        return board.san(move)
    except Exception:
        return uci


def format_report(result: dict) -> str:
    w = result["white"]
    b = result["black"]

    lines = [
        f"📊 <b>Разбор завершён</b> · {result['moves_count']} ходов",
        f"⚙️ Ядро: <b>Rust</b> + Stockfish",
        "",
        f"🎯 <b>Точность:</b> ⚪ {round(w['accuracy'], 1)}%  ⚫ {round(b['accuracy'], 1)}%",
        "",
        "⚪ <b>Белые:</b>",
        f"  Best {w['best']}  ?! {w['inaccuracy']}  ? {w['mistake']}  ?? {w['blunder']}",
        "",
        "⚫ <b>Чёрные:</b>",
        f"  Best {b['best']}  ?! {b['inaccuracy']}  ? {b['mistake']}  ?? {b['blunder']}",
    ]

    if result["lowlights"]:
        lines.append("")
        lines.append("💥 <b>Худшие моменты:</b>")
        for l in result["lowlights"]:
            is_black = l["side"] == "чёрные"
            move_prefix = f"{l['move_num']}..." if is_black else f"{l['move_num']}."
            side = "Чёрные" if is_black else "Белые"
            best_san = uci_to_san(l["fen"], l["best_move"]) if l["best_move"] else None
            best = f" (лучше: {best_san})" if best_san else ""
            lines.append(
                f"  {move_prefix} {side}: {l['san']}  -{round(l['wpl'], 1)}% WPL  {l['label']}{best}"
            )

    return "\n".join(lines)


@dp.message()
async def handle_pgn(message: types.Message):
    pgn_text = None

    if message.document:
        if not message.document.file_name.lower().endswith(".pgn"):
            await message.answer("Нужен файл с расширением .pgn")
            return
        file = await bot.get_file(message.document.file_id)
        content = await bot.download_file(file.file_path)
        pgn_text = content.read().decode("utf-8", errors="ignore")
    elif message.text and ("1." in message.text or "1..." in message.text):
        pgn_text = message.text
    else:
        await message.answer(
            "Пришли PGN-файл или текст партии. /help — подсказка.",
            parse_mode="HTML",
        )
        return

    await message.answer("♟ Анализирую партию (Rust-ядро + Stockfish)… Это может занять до минуты.")

    try:
        result = await asyncio.to_thread(analyze_pgn_rust, pgn_text)
    except Exception as e:
        await message.answer(f"Ошибка анализа: {e}")
        return

    if "error" in result:
        await message.answer(result["error"])
        return

    await message.answer(format_report(result), parse_mode="HTML")


async def on_startup(app: web.Application):
    if WEBHOOK_URL:
        await bot.set_webhook(WEBHOOK_URL, drop_pending_updates=True)
        logging.info("Webhook set to %s", WEBHOOK_URL)
    else:
        logging.warning("WEBHOOK_HOST не задан — вебхук не установлен")


async def on_shutdown(app: web.Application):
    await bot.delete_webhook()
    await bot.session.close()


async def health(request: web.Request):
    return web.Response(text="ok")


def create_app() -> web.Application:
    app = web.Application()
    app.on_startup.append(on_startup)
    app.on_shutdown.append(on_shutdown)
    app.router.add_get("/", health)

    handler = SimpleRequestHandler(dispatcher=dp, bot=bot)
    handler.register(app, path=WEBHOOK_PATH)

    setup_application(app, dp, bot=bot)
    return app


if __name__ == "__main__":
    app = create_app()
    web.run_app(app, host="0.0.0.0", port=PORT)
