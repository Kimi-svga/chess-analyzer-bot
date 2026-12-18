import gc
import io
import math
import os
import threading
from dataclasses import dataclass, asdict
from typing import Optional

import chess
import chess.engine
import chess.pgn

STOCKFISH_PATH = os.environ.get("STOCKFISH_PATH", "/usr/games/stockfish")

# Оптимальные лимиты под Render Free Tier (512 MB RAM, 0.1 vCPU)
ENGINE_HASH_MB = int(os.environ.get("ENGINE_HASH_MB", "32"))
ENGINE_THREADS = 1
NODES_PER_MOVE = int(os.environ.get("NODES_PER_MOVE", "120000"))  # ~depth 14-16, стабильно на любом CPU
MAX_PLY = 180  # Защита от бесконечных партий на 300 ходов

# Пороги потери шансов на победу (Win% Loss) по стандарту Lichess
WPL_INACCURACY = 10.0
WPL_MISTAKE = 20.0
WPL_BLUNDER = 30.0
WPL_GREAT_GAP = 12.0  # Отрыв 1-го хода от 2-го в Win%

PIECE_VALUES = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 0,
}

# Блокировка, чтобы два запроса одновременно не запустили 2 процесса Stockfish и не съели 512 МБ RAM
_ENGINE_LOCK = threading.Lock()


@dataclass
class MoveAnalysis:
    ply: int
    move_num: int
    side: str
    san: str
    best_move: Optional[str]
    eval_cp: int
    mate_in: Optional[int]
    wpl: float
    accuracy: float
    label: str
    is_brilliant: bool


def cp_to_win_percent(cp: int) -> float:
    """Официальная сигмоида Lichess (lila WinPercent.scala)."""
    clamped = max(-1000, min(1000, cp))
    return 100.0 / (1.0 + math.exp(-0.00368208 * clamped))


def win_percent_to_accuracy(win_before: float, win_after: float) -> float:
    """Официальная формула точности хода Lichess."""
    diff = max(0.0, win_before - win_after)
    raw = 103.1668 * math.exp(-0.04354 * diff) - 3.1669
    return max(0.0, min(100.0, raw))


def score_to_cp(score: chess.engine.PovScore) -> tuple[int, Optional[int]]:
    """Преобразует PovScore (от лица ходящей стороны) в сантипешки и мат."""
    rel = score.relative
    mate = rel.mate()
    if mate is not None:
        # Мат за нас -> +10000, мат нам -> -10000
        cp = 10000 - abs(mate) * 10 if mate > 0 else -10000 + abs(mate) * 10
        return cp, mate
    return rel.score() or 0, None


def get_material(board: chess.Board, color: chess.Color) -> int:
    own = sum(len(board.pieces(pt, color)) * val for pt, val in PIECE_VALUES.items())
    opp = sum(len(board.pieces(pt, not color)) * val for pt, val in PIECE_VALUES.items())
    return own - opp


def is_real_sacrifice(board: chess.Board, move: chess.Move, pv: list[chess.Move]) -> bool:
    """
    Проверяет настоящую жертву:
    После нашего хода и лучшего ответа соперника мы реально теряем минимум 2 очка материала
    (например, качество или фигуру за пешку), но оценка движка остаётся высокой.
    """
    if len(pv) < 2:
        return False

    color = board.turn
    mat_before = get_material(board, color)

    sim_board = board.copy(stack=False)
    if move not in sim_board.legal_moves:
        return False
    sim_board.push(move)

    reply = pv[1]
    if reply not in sim_board.legal_moves:
        return False
    sim_board.push(reply)

    mat_after = get_material(sim_board, color)
    return (mat_before - mat_after) >= 2


def classify_move(
    ply: int,
    wpl: float,
    is_best: bool,
    is_sac: bool,
    is_great: bool,
    win_before: float,
    win_after: float,
) -> tuple[str, bool]:
    # Блестящий (!!): не в первых 6 полуходах, позиция была игровой (35%..85%),
    # ход лучший (почти без потери точности), и это реальная жертва материала.
    if ply > 6 and is_sac and wpl <= 1.5 and 35.0 <= win_before <= 85.0 and win_after >= 55.0:
        return "!! Блестящий", True

    # Отличный (!): единственный сильный ход (большой отрыв от второго варианта)
    if ply > 6 and is_great and wpl <= 1.5 and win_before <= 88.0:
        return "! Отличный", False

    if is_best or wpl <= 2.0:
        return "Best", False
    if wpl <= WPL_INACCURACY:
        return "?! Неточность", False
    if wpl <= WPL_MISTAKE:
        return "? Ошибка", False
    return "?? Зевок", False


def analyze_pgn(pgn_text: str) -> dict:
    game = chess.pgn.read_game(io.StringIO(pgn_text))
    if game is None:
        return {"error": "Некорректный формат PGN."}

    moves = list(game.mainline_moves())
    if not moves:
        return {"error": "В партии не найдено ни одного хода."}

    truncated = False
    if len(moves) > MAX_PLY:
        moves = moves[:MAX_PLY]
        truncated = True

    board = game.board()
    limit = chess.engine.Limit(nodes=NODES_PER_MOVE)
    results: list[MoveAnalysis] = []

    with _ENGINE_LOCK:
        engine = chess.engine.SimpleEngine.popen_uci(STOCKFISH_PATH)
        try:
            engine.configure({
                "Hash": ENGINE_HASH_MB,
                "Threads": ENGINE_THREADS,
            })

            # Анализируем стартовую позицию один раз
            current_infos = engine.analyse(board, limit, multipv=2)

            for i, move in enumerate(moves):
                side = "белые" if board.turn == chess.WHITE else "чёрные"
                move_num = i // 2 + 1
                san = board.san(move)

                best_info = current_infos[0]
                best_cp, _ = score_to_cp(best_info["score"])
                best_pv = best_info.get("pv", [])
                best_move = best_pv[0] if best_pv else None
                best_san = board.san(best_move) if (best_move and best_move in board.legal_moves) else None

                # Проверяем, является ли лучший ход единственным хорошим (Great)
                is_great = False
                if len(current_infos) > 1 and move == best_move and not board.is_capture(move):
                    second_cp, _ = score_to_cp(current_infos[1]["score"])
                    if (cp_to_win_percent(best_cp) - cp_to_win_percent(second_cp)) >= WPL_GREAT_GAP:
                        is_great = True

                # Делаем ход на доске и анализируем следующую позицию.
                # Оценка следующей позиции с обратным знаком = оценка нашего сыгранного хода!
                board.push(move)

                if board.is_game_over():
                    if board.is_checkmate():
                        played_cp, mate_in = 10000, 0
                    else:
                        played_cp, mate_in = 0, None
                    next_infos = []
                    played_pv = []
                else:
                    next_infos = engine.analyse(board, limit, multipv=2)
                    # Инвертируем оценку соперника, чтобы получить нашу оценку после хода
                    opp_cp, opp_mate = score_to_cp(next_infos[0]["score"])
                    played_cp = -opp_cp
                    mate_in = -opp_mate if opp_mate is not None else None
                    played_pv = [move] + next_infos[0].get("pv", [])

                win_before = cp_to_win_percent(best_cp)
                win_after = cp_to_win_percent(played_cp)
                wpl = max(0.0, win_before - win_after)
                acc = win_percent_to_accuracy(win_before, win_after)

                is_best = (move == best_move) or (wpl <= 2.0)

                # Для проверки жертвы нужна позиция ДО хода
                is_sac = False
                if is_best and len(played_pv) >= 2:
                    board.pop()
                    is_sac = is_real_sacrifice(board, move, played_pv)
                    board.push(move)

                label, brilliant = classify_move(
                    ply=i + 1,
                    wpl=wpl,
                    is_best=is_best,
                    is_sac=is_sac,
                    is_great=is_great,
                    win_before=win_before,
                    win_after=win_after,
                )

                # Переводим eval_cp в абсолютную шкалу (плюс = перевес белых, минус = чёрных)
                abs_eval_cp = played_cp if side == "белые" else -played_cp

                results.append(MoveAnalysis(
                    ply=i + 1,
                    move_num=move_num,
                    side=side,
                    san=san,
                    best_move=best_san,
                    eval_cp=abs_eval_cp,
                    mate_in=mate_in,
                    wpl=round(wpl, 1),
                    accuracy=round(acc, 1),
                    label=label,
                    is_brilliant=brilliant,
                ))

                # Передаём результаты следующей позиции на следующую итерацию цикла!
                current_infos = next_infos

        finally:
            engine.quit()
            gc.collect()

    return _build_summary(results, truncated)


def _build_summary(results: list[MoveAnalysis], truncated: bool) -> dict:
    stats = {}
    for side in ("белые", "чёрные"):
        side_moves = [r for r in results if r.side == side]
        avg_acc = round(sum(r.accuracy for r in side_moves) / len(side_moves), 1) if side_moves else 0.0
        stats[side] = {
            "accuracy": avg_acc,
            "brilliant": sum(1 for r in side_moves if r.label == "!! Блестящий"),
            "great": sum(1 for r in side_moves if r.label == "! Отличный"),
            "best": sum(1 for r in side_moves if r.label == "Best"),
            "inaccuracy": sum(1 for r in side_moves if r.label == "?! Неточность"),
            "mistake": sum(1 for r in side_moves if r.label == "? Ошибка"),
            "blunder": sum(1 for r in side_moves if r.label == "?? Зевок"),
        }

    highlights = [asdict(r) for r in results if r.label in ("!! Блестящий", "! Отличный")]
    highlights.sort(key=lambda r: (r["is_brilliant"], -r["wpl"]), reverse=True)

    lowlights = [asdict(r) for r in results if r.label in ("?? Зевок", "? Ошибка")]
    lowlights.sort(key=lambda r: r["wpl"], reverse=True)

    total = len(results)
    phases_raw = {
        "opening": results[:min(20, total)],
        "middlegame": results[20:min(60, total)] if total > 20 else [],
        "endgame": results[60:] if total > 60 else [],
    }

    phase_stats = {}
    for name, chunk in phases_raw.items():
        if not chunk:
            continue
        phase_stats[name] = {
            "moves": len(chunk),
            "avg_wpl": round(sum(r.wpl for r in chunk) / len(chunk), 1),
            "blunders": sum(1 for r in chunk if r.label == "?? Зевок"),
        }

    return {
        "moves_count": total,
        "truncated": truncated,
        "stats": stats,
        "highlights": highlights[:5],
        "lowlights": lowlights[:5],
        "phase_stats": phase_stats,
        "all_moves": [asdict(r) for r in results],
    }
