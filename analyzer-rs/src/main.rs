use std::io::{self, Read};
use std::process::Command;

use pgn_reader::{BufferedReader, SanPlus, Skip, Visitor};
use serde::Serialize;
use shakmaty::{CastlingMode, Chess, Position};
use shakmaty::fen::Fen;
use suci::{Engine, Go, Position as SuciPosition};

const STOCKFISH_PATH: &str = "/usr/games/stockfish";
const NODES_PER_MOVE: u64 = 120_000;

const WPL_INACCURACY: f64 = 10.0;
const WPL_MISTAKE: f64 = 20.0;
const WPL_BLUNDER: f64 = 30.0;

#[derive(Serialize)]
struct MoveAnalysis {
    ply: usize,
    move_num: usize,
    side: String,
    san: String,
    best_move: Option<String>,
    eval_cp: i32,
    wpl: f64,
    accuracy: f64,
    label: String,
}

#[derive(Serialize)]
struct SideStats {
    accuracy: f64,
    best: usize,
    inaccuracy: usize,
    mistake: usize,
    blunder: usize,
}

#[derive(Serialize)]
struct Summary {
    moves_count: usize,
    white: SideStats,
    black: SideStats,
    highlights: Vec<MoveAnalysis>,
    lowlights: Vec<MoveAnalysis>,
    all_moves: Vec<MoveAnalysis>,
}

struct Analyzer {
    engine: Engine,
    pos: Chess,
    results: Vec<MoveAnalysis>,
}

impl Analyzer {
    fn new() -> Result<Self, Box<dyn std::error::Error>> {
        let mut engine = Engine::spawn(Command::new(STOCKFISH_PATH))?;
        engine.set_option(&suci::SetOption {
            name: "Hash".into(),
            value: Some("128".into()),
        })?;
        engine.set_option(&suci::SetOption {
            name: "Threads".into(),
            value: Some("1".into()),
        })?;
        engine.wait_until_ready()?;
        Ok(Analyzer {
            engine,
            pos: Chess::default(),
            results: Vec::new(),
        })
    }

    fn analyze_position(&mut self, fen: &str) -> Result<(i32, Option<String>), Box<dyn std::error::Error>> {
        let fen_obj = Fen::from_ascii(fen.as_bytes())?;
        self.engine.set_position(&SuciPosition::Fen {
            fen: fen_obj,
            moves: Vec::new(),
        })?;
        let best = self.engine.go(&Go {
            nodes: Some(NODES_PER_MOVE),
            ..Default::default()
        })?;
        let cp = best.score.map(|s| match s {
            suci::Score::Cp(v) => v,
            suci::Score::Mate(m) => if m > 0 { 10000 - m * 10 } else { -10000 + m.abs() * 10 },
        }).unwrap_or(0);
        let best_uci = best.best_move.map(|m| m.to_string());
        Ok((cp, best_uci))
    }
}

impl Visitor for Analyzer {
    type Result = ();

    fn begin_game(&mut self) {
        self.pos = Chess::default();
        self.results.clear();
    }

    fn begin_variation(&mut self) -> Skip {
        Skip(true) // только mainline
    }

    fn san(&mut self, san_plus: SanPlus) {
        let ply = self.results.len() + 1;
        let move_num = (ply + 1) / 2;
        let side = if self.pos.turn() == shakmaty::Color::White { "белые" } else { "чёрные" };
        let san_str = san_plus.to_string();

        let fen_before = Fen::from_position(self.pos.clone(), shakmaty::EnPassantMode::Legal).to_string();
        let (best_cp, best_uci) = self.analyze_position(&fen_before).unwrap_or((0, None));

        let mv = san_plus.san.to_move(&self.pos).expect("invalid move");
        self.pos.play_unchecked(&mv);

        let fen_after = Fen::from_position(self.pos.clone(), shakmaty::EnPassantMode::Legal).to_string();
        let (opp_cp, _) = self.analyze_position(&fen_after).unwrap_or((0, None));
        let played_cp = -opp_cp;

        let win_before = cp_to_win_percent(best_cp);
        let win_after = cp_to_win_percent(played_cp);
        let wpl = (win_before - win_after).max(0.0);
        let acc = win_percent_to_accuracy(win_before, win_after);

        let is_best = wpl <= 2.0;
        let label = classify(wpl, is_best);

        self.results.push(MoveAnalysis {
            ply,
            move_num,
            side: side.to_string(),
            san: san_str,
            best_move: best_uci,
            eval_cp: if side == "белые" { played_cp } else { -played_cp },
            wpl,
            accuracy: acc,
            label,
        });
    }
}

fn cp_to_win_percent(cp: i32) -> f64 {
    let clamped = cp.clamp(-1000, 1000) as f64;
    100.0 / (1.0 + (-0.00368208 * clamped).exp())
}

fn win_percent_to_accuracy(win_before: f64, win_after: f64) -> f64 {
    let diff = (win_before - win_after).max(0.0);
    let raw = 103.1668 * (-0.04354 * diff).exp() - 3.1669;
    raw.clamp(0.0, 100.0)
}

fn classify(wpl: f64, is_best: bool) -> String {
    if is_best || wpl <= 2.0 {
        "Best".into()
    } else if wpl <= WPL_INACCURACY {
        "?! Неточность".into()
    } else if wpl <= WPL_MISTAKE {
        "? Ошибка".into()
    } else if wpl <= WPL_BLUNDER {
        "?? Зевок".into()
    } else {
        "?? Зевок".into()
    }
}

fn build_summary(results: Vec<MoveAnalysis>) -> Summary {
    let white: Vec<&MoveAnalysis> = results.iter().filter(|r| r.side == "белые").collect();
    let black: Vec<&MoveAnalysis> = results.iter().filter(|r| r.side == "чёрные").collect();

    let avg = |v: &[&MoveAnalysis]| -> f64 {
        if v.is_empty() { 0.0 } else { v.iter().map(|r| r.accuracy).sum::<f64>() / v.len() as f64 }
    };

    let white_stats = SideStats {
        accuracy: avg(&white),
        best: white.iter().filter(|r| r.label == "Best").count(),
        inaccuracy: white.iter().filter(|r| r.label == "?! Неточность").count(),
        mistake: white.iter().filter(|r| r.label == "? Ошибка").count(),
        blunder: white.iter().filter(|r| r.label == "?? Зевок").count(),
    };

    let black_stats = SideStats {
        accuracy: avg(&black),
        best: black.iter().filter(|r| r.label == "Best").count(),
        inaccuracy: black.iter().filter(|r| r.label == "?! Неточность").count(),
        mistake: black.iter().filter(|r| r.label == "? Ошибка").count(),
        blunder: black.iter().filter(|r| r.label == "?? Зевок").count(),
    };

    let mut lowlights: Vec<MoveAnalysis> = results
        .iter()
        .filter(|r| r.label == "?? Зевок" || r.label == "? Ошибка")
        .cloned()
        .collect();
    lowlights.sort_by(|a, b| b.wpl.partial_cmp(&a.wpl).unwrap());
    lowlights.truncate(5);

    let highlights: Vec<MoveAnalysis> = results
        .iter()
        .filter(|r| r.label == "Best")
        .cloned()
        .take(5)
        .collect();

    Summary {
        moves_count: results.len(),
        white: white_stats,
        black: black_stats,
        highlights,
        lowlights,
        all_moves: results,
    }
}

fn main() {
    let mut pgn = String::new();
    io::stdin().read_to_string(&mut pgn).unwrap();
    let pgn = pgn.trim();
    if pgn.is_empty() {
        eprintln!("{}", serde_json::json!({"error": "Пустой PGN"}));
        std::process::exit(1);
    }

    let mut reader = BufferedReader::new_cursor(pgn.as_bytes());
    let mut analyzer = match Analyzer::new() {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{}", serde_json::json!({"error": format!("Stockfish: {}", e)}));
            std::process::exit(1);
        }
    };

    if let Err(e) = reader.read_game(&mut analyzer) {
        eprintln!("{}", serde_json::json!({"error": format!("PGN: {}", e)}));
        std::process::exit(1);
    }

    let summary = build_summary(analyzer.results);
    println!("{}", serde_json::to_string(&summary).unwrap());
} 
