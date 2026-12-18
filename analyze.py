import chess
import chess.pgn
import chess.engine
import io
import os

STOCKFISH_PATH = os.environ.get("STOCKFISH_PATH", "/usr/games/stockfish")

# Пороги потери в сантипешках
EXCELLENT = 20
GOOD = 50
INACCURACY = 100
MISTAKE = 300


def classify_move(cp_loss, is_best, is_sacrifice, eval_after):
    """Возвращает (метка, флаг блестящего хода)"""
    if is_sacrifice and (is_best or cp_loss <= 20) and eval_after >= 45:
        return "!! Блестящий", True
    if is_best and cp_loss <= 10:
        return "Best", False
    if cp_loss <= EXCELLENT:
        return "! Отличный", False
    if cp_loss <= GOOD:
        return "Good", False
    if cp_loss <= INACCURACY:
        return "?! Неточность", False
    if cp_loss <= MISTAKE:
        return "? Ошибка", False
    return "?? Зевок", False


def is_sacrifice(board, move, engine, limit):
    """
    Проверка жертвы: после хода у соперника есть взятие,
    но движок всё равно оценивает позицию ходившего не хуже +45 cp.
    Доска ДО хода; функция сама делает push/pop.
    """
    board.push(move)
    try:
        info = engine.analyse(board, limit)
        pv = info.get("pv", [])
        if not pv:
            return False
        reply = pv[0]
        if not board.is_capture(reply):
            return False
        score = info["score"].relative.score(mate_score=10000)
        return score is not None and score >= 45
    finally:
        board.pop()


def analyze_pgn(pgn_text: str, time_per_move: float = 0.3) -> dict:
    game = chess.pgn.read_game(io.StringIO(pgn_text))
    if game is None:
        return {"error": "Не удалось разобрать PGN"}

    board = game.board()
    moves = list(game.mainline_moves())
    if not moves:
        return {"error": "В партии нет ходов"}

    engine = chess.engine.SimpleEngine.popen_uci(STOCKFISH_PATH)
    engine.configure({"Hash": 64, "Threads": 1})
    limit = chess.engine.Limit(time=time_per_move)

    results = []
    try:
        for i, move in enumerate(moves):
            side = "белые" if i % 2 == 0 else "чёрные"
            move_num = i // 2 + 1

            # 1. SAN до хода
            san = board.san(move)

            # 2. Оценка ДО хода
            info_before = engine.analyse(board, limit)
            best_score = info_before["score"].relative.score(mate_score=10000)
            best_move = info_before.get("pv", [None])[0]

            # 3. SAN лучшего хода до push
            best_san = None
            if best_move and best_move in board.legal_moves:
                best_san = board.san(best_move)

            # 4. Проверка жертвы до push (функция сама push/pop)
            sac = False
            if move != best_move:
                sac = is_sacrifice(board, move, engine, limit)

            # 5. Применяем ход
            board.push(move)

            # 6. Оценка ПОСЛЕ хода
            info_after = engine.analyse(board, limit)
            played_score = info_after["score"].relative.score(mate_score=10000)

            c_best = max(min(best_score or 0, 9900), -9900)
            c_played = max(min(played_score or 0, 9900), -9900)
            cp_loss = max(0, c_best - c_played)

            is_best = (move == best_move) or (cp_loss <= 10)

            label, brilliant = classify_move(cp_loss, is_best, sac, played_score or 0)

            results.append({
                "ply": i + 1,
                "move_num": move_num,
                "side": side,
                "san": san,
                "cp_loss": cp_loss,
                "label": label,
                "is_brilliant": brilliant,
                "eval_after": played_score,
                "best_move": best_san,
            })
    finally:
        engine.quit()

    def count(side, labels):
        return sum(1 for r in results if r["side"] == side and r["label"] in labels)

    stats = {}
    for side in ("белые", "чёрные"):
        stats[side] = {
            "brilliant": count(side, ["!! Блестящий"]),
            "great": count(side, ["! Отличный"]),
            "best": count(side, ["Best"]),
            "good": count(side, ["Good"]),
            "inaccuracy": count(side, ["?! Неточность"]),
            "mistake": count(side, ["? Ошибка"]),
            "blunder": count(side, ["?? Зевок"]),
        }

    highlights = [r for r in results if r["label"] in ("!! Блестящий", "! Отличный")]
    highlights.sort(key=lambda r: (r["is_brilliant"], -r["cp_loss"]), reverse=True)

    lowlights = [r for r in results if r["label"] in ("?? Зевок", "? Ошибка")]
    lowlights.sort(key=lambda r: r["cp_loss"], reverse=True)

    total = len(results)
    phases = {
        "opening": results[:min(20, total)],
        "middlegame": results[20:min(60, total)] if total > 20 else [],
        "endgame": results[60:] if total > 60 else [],
    }
    phase_stats = {}
    for name, chunk in phases.items():
        if not chunk:
            continue
        phase_stats[name] = {
            "moves": len(chunk),
            "avg_cp_loss": round(sum(r["cp_loss"] for r in chunk) / len(chunk), 1),
            "blunders": sum(1 for r in chunk if r["label"] == "?? Зевок"),
        }

    return {
        "moves_count": len(moves),
        "stats": stats,
        "highlights": highlights[:5],
        "lowlights": lowlights[:5],
        "phase_stats": phase_stats,
        "all_moves": results,
    }
