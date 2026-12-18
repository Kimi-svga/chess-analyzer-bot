import asyncio
import logging
import os

from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiohttp import web

from analyze import analyze_pgn

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.environ["BOT_TOKEN"]
PORT = int(os.environ.get("PORT", 8080))
WEBHOOK_HOST = os.environ.get("WEBHOOK_HOST", "").rstrip("/")
WEBHOOK_PATH = "/webhook"
WEBHOOK_URL = f"{WEBHOOK_HOST}{WEBHOOK_PATH}" if WEBHOOK_HOST else ""

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


def welcome_text() -> str:
    return (
        "♟ <b>Шахматный анализатор партий</b>\n\n"
        "Я разбираю PGN-партии через Stockfish и показываю:\n"
        "• классификацию каждого хода (!! Блестящий, ! Отличный, Best, "
        "?! Неточность, ? Ошибка, ?? Зевок)\n"
        "• точность и ACPL по шкале Lichess\n"
        "• лучшие и худшие моменты партии\n"
        "• статистику по дебюту, миттельшпилю и эндшпилю\n"
        "• подсказки, какой ход был лучше\n\n"
        "<b>Как пользоваться:</b>\n"
        "1. Пришли PGN-файл (.pgn)\n"
        "2. Или вставь текст партии сообщением\n"
        "3. Жди отчёт — анализ занимает до минуты\n\n"
        "🔓 <b>Открытый код:</b> github.com/Kimi-svga\n"
        "👤 <b>Разработчик:</b> @realkiml"
    )


def welcome_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📂 Открытый код", url="https://github.com/Kimi-svga")],
        [InlineKeyboardButton(text="👤 Разработчик", url="https://t.me/realkiml")],
    ])


@dp.message(Command("start"))
async def start(message: types.Message):
    await message.answer(
        welcome_text(),
        parse_mode="HTML",
        reply_markup=welcome_keyboard(),
    )


@dp.message(Command("help"))
async def help_cmd(message: types.Message):
    await message.answer(
        "Пришли <b>PGN-файл</b> (.pgn) или <b>текст партии</b> — "
        "разберу ходы и покажу аналитику.\n\n"
        "Команды: /start — приветствие, /help — эта справка.",
        parse_mode="HTML",
    )


def format_report(result: dict) -> str:
    s = result["stats"]
    lines = [
        f"📊 <b>Разбор завершён</b> · {result['moves_count']} ходов",
        "",
    ]

    # Точность и ACPL (Lichess-метрики)
    acc = result.get("accuracy")
    if acc and "white" in acc:
        lines.append(
            f"🎯 <b>Точность:</b> ⚪ {acc['white']}%  ⚫ {acc['black']}%"
        )
    acpl = result.get("acpl")
    if acpl and "white" in acpl:
        lines.append(
            f"📉 <b>ACPL:</b> ⚪ {acpl['white']} cp  ⚫ {acpl['black']} cp"
        )
    lines.append("")

    lines.extend([
        "⚪ <b>Белые:</b>",
        f"  !! {s['белые']['brilliant']}  ! {s['белые']['great']}  "
        f"Best {s['белые']['best']}",
        f"  ?! {s['белые']['inaccuracy']}  ? {s['белые']['mistake']}  "
        f"?? {s['белые']['blunder']}",
        "",
        "⚫ <b>Чёрные:</b>",
        f"  !! {s['чёрные']['brilliant']}  ! {s['чёрные']['great']}  "
        f"Best {s['чёрные']['best']}",
        f"  ?! {s['чёрные']['inaccuracy']}  ? {s['чёрные']['mistake']}  "
        f"?? {s['чёрные']['blunder']}",
    ])

    if result["highlights"]:
        lines.append("")
        lines.append("✨ <b>Лучшие моменты:</b>")
        for h in result["highlights"]:
            side = "Белые" if h["side"] == "белые" else "Чёрные"
            lines.append(f"  {h['move_num']}. {side}: {h['san']}  {h['label']}")

    if result["lowlights"]:
        lines.append("")
        lines.append("💥 <b>Худшие моменты:</b>")
        for l in result["lowlights"]:
            side = "Белые" if l["side"] == "белые" else "Чёрные"
            best = f" (лучше: {l['best_move']})" if l["best_move"] else ""
            lines.append(
                f"  {l['move_num']}. {side}: {l['san']}  "
                f"-{l['wpl']}% WPL  {l['label']}{best}"
            )

    if result["phase_stats"]:
        lines.append("")
        lines.append("📈 <b>Средняя потеря Win% по стадиям:</b>")
        ru = {"opening": "Дебют", "middlegame": "Миттельшпиль", "endgame": "Эндшпиль"}
        for name, ps in result["phase_stats"].items():
            lines.append(
                f"  {ru[name]}: {ps['avg_wpl']}% WPL/ход · {ps['blunders']} зевков"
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

    await message.answer("♟ Анализирую партию… Это может занять до минуты.")

    try:
        result = await asyncio.to_thread(analyze_pgn, pgn_text)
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
