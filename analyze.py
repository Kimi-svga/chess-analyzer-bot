import chess
import chess.pgn
import chess.engine
import io
import os
import math

from chess_accuracy import evaluate_game, LichessAccuracyCalculator, ACPLCalculator

STOCKFISH_PATH = os.environ.get("STOCKFISH_PATH", "/usr/games/stockfish")

# Пороги Win% loss (как у Lichess)
INACCURACY_WPL = 10
MISTAKE_WPL = 20
BLUNDER_WPL = 30

# Пороги для Brilliant / Great (по cp, как в chess-game-analyzer)
GREAT_GAP = 15  # второй лучший ход минимум на 15 cp хуже


def cp_to_winprob(cp):
    """Логистическая функция Lichess: cp -> вероятность выигрыша (0..1)"""
    return 1 / (1 + math.exp(-0.00368208 * cp))


def winprob_loss(best_cp, played_cp):
    """Потеря вероятности выигрыша в процентных пунктах"""
    return (cp_to_winprob(best_cp) - cp_to_winprob(played_cp)) * 100


def classify_by_wpl(wpl, is_best, is_sacrifice, is_great, eval_after_winpct):
    """
    Классификация на основе Win% loss.
    eval_after_winpct — вероятность выигрыша ходившего после хода (0..1).
    """
    if is_sacrifice and (is_best or wpl <= 10) and eval_after_winpct >= 0.45:
        return "!! Блестящий", True
    if is_best and is_great:
        return "! Отличный", False
    if is_best or wpl <= 2:
        return "Best", False
    if wpl <= INACCURACY_WPL:
        return "?! Неточность", False
    if wpl <= MISTAKE_WPL:
        return "? Ошибка", False
    if wpl <= BLUNDER_WPL:
        return "?? Зевок", False
    return "?? Зевок", False


def is_sacrifice(board, move, engine, limit):
    """Проверка жертвы через главную линию движка (упрощённо)"""
    info = engine.analyse(board, limit, root_moves=[move])
    pv = info.get("pv", [])
    if not pv:
        return False
    score = info["score"].relative.score(mate_score=10000)
    if score is None or score < 45:
        return False
    board.push(move)
    try:
        reply = pv[0]
        return board.is_capture(reply)
    finally:
        board.pop()


def is_great_move(board, move, best_move, engine, limit, best_score):
    """
    Great: лучший ход, второй лучший минимум на 15 cp хуже,
    не взятие обратно, и позиция не решена (Win% < 92%).
    """
    if move != best_move:
        return False
    # Не взятие обратно
    if board.is_capture(move):
        return False
    # Позиция не решена
    winpct = cp_to_winprob(best_score) * 100
    if winpct > 92:
        return False
    # Второй лучший ход (MultiPV=2)
    info2 = engine.analyse(board, limit, multipv=2)
    if len(info2) < 2:
        return False
    second_score = info2[1]["score"].relative.score(mate_score=10000)
    if second_score is None:
        return False
    return (best_score - second_score) >= GREAT_GAP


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

            san = board.san(move)

            # Оценка ДО хода
            info_before = engine.analyse(board, limit)
            best_score = info_before["score"].relative.score(mate_score=10000)
            pv = info_before.get("pv", [])
            best_move = pv[0] if pv else None

            best_san = None
            if best_move and best_move in board.legal_moves:
                best_san = board.san(best_move)

            # Оценка сыгранного хода через root_moves
            if best_move is not None and move == best_move:
                played_score = best_score
            else:
                info_played = engine.analyse(board, limit, root_moves=[move])
                played_score = info_played["score"].relative.score(mate_score=10000)

            bs = best_score if best_score is not None else 0
            ps = played_score if played_score is not None else 0

            # Win% loss
            wpl = winprob_loss(bs, ps)
            winpct_after = cp_to_winprob(ps)

            is_best = (move == best_move) or (wpl <= 2)

            # Great
            great = False
            if is_best and move == best_move:
                great = is_great_move(board, move, best_move, engine, limit, bs)

            # Жертва
            sac = False
            if not is_best:
                sac = is_sacrifice(board, move, engine, limit)

            label, brilliant = classify_by_wpl(wpl, is_best, sac, great, winpct_after)

            board.push(move)

            results.append({
                "ply": i + 1,
                "move_num": move_num,
                "side": side,
                "san": san,
                "wpl": round(wpl, 1),
                "cp_loss": max(0, bs - ps),
                "label": label,
                "is_brilliant": brilliant,
                "eval_after": ps,
                "best_move": best_san,
            })
    finally:
        engine.quit()

    # ===== Accuracy через chess-accuracy =====
    accuracy = None
    acpl = None
    try:
        # Перечитываем игру для библиотеки
        game2 = chess.pgn.read_game(io.StringIO(pgn_text))
        with chess.engine.SimpleEngine.popen_uci(STOCKFISH_PATH) as eng2:
            eng2.configure({"Hash": 64, "Threads": 1})
            scores = evaluate_game(eng2, game2, chess.engine.Limit(time=time_per_move))
            lichess_calc = LichessAccuracyCalculator.from_scores(game2, scores)
            acc_result = lichess_calc.calculate(game2)
            accuracy = {
                "white": round(acc_result.white, 1),
                "black": round(acc_result.black, 1),
            }
            acpl_calc = ACPLCalculator.from_scores(game2, scores)
            acpl_result = acpl_calc.calculate(game2)
            acpl = {
                "white": round(acpl_result.white, 1),
                "black": round(acpl_result.black, 1),
            }
    except Exception as e:
        accuracy = {"error": str(e)}

    # ===== Статистика =====
    def count(side, labels):
        return sum(1 for r in results if r["side"] == side and r["label"] in labels)

    stats = {}
    for side in ("белые", "чёрные"):
        stats[side] = {
            "brilliant": count(side, ["!! Блестящий"]),
            "great": count(side, ["! Отличный"]),
            "best": count(side, ["Best"]),
            "inaccuracy": count(side, ["?! Неточность"]),
            "mistake": count(side, ["? Ошибка"]),
            "blunder": count(side, ["?? Зевок"]),
        }

    highlights = [r for r in results if r["label"] in ("!! Блестящий", "! Отличный")]
    highlights.sort(key=lambda r: (r["is_brilliant"], -r["wpl"]), reverse=True)

    lowlights = [r for r in results if r["label"] in ("?? Зевок", "? Ошибка")]
    lowlights.sort(key=lambda r: r["wpl"], reverse=True)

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
            "avg_wpl": round(sum(r["wpl"] for r in chunk) / len(chunk), 1),
            "blunders": sum(1 for r in chunk if r["label"] == "?? Зевок"),
        }

    return {
        "moves_count": len(moves),
        "stats": stats,
        "accuracy": accuracy,
        "acpl": acpl,
        "highlights": highlights[:5],
        "lowlights": lowlights[:5],
        "phase_stats": phase_stats,
        "all_moves": results,
    }
