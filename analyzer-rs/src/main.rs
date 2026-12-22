use std::io::{self, BufRead, BufReader, Read, Write};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};

use pgn_reader::{BufferedReader, SanPlus, Skip, Visitor};
use serde::Serialize;
use shakmaty::fen::Fen;
use shakmaty::{Chess, Position};

const STOCKFISH_PATH: &str = "/usr/games/stockfish";
const NODES_PER_MOVE: usize = 30_000;

const WPL_INACCURACY: f64 = 10.0;
const WPL_MISTAKE: f64 = 20.0;
const WPL_BLUNDER: f64 = 30.0;

#[derive(Serialize, Clone)]
struct MoveAnalysis {
    ply: usize,
    move_num: usize,
    side: String,
    san: String,
    fen: String,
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

struct UciEngine {
    _child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
}

impl UciEngine {
    fn spawn(path: &str) -> io::Result<Self> {
        let mut child = Command::new(path)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let stdin = child.stdin.take().ok_or_else(|| io::Error::new(io::ErrorKind::Other, "no stdin"))?;
        let stdout = child.stdout.take().ok_or_else(|| io::Error::new(io::ErrorKind::Other, "no stdout"))?;
        let mut engine = UciEngine {
            _child: child,
            stdin,
            stdout: BufReader::new(stdout),
        };
        engine.send("uci")?;
        engine.send("setoption name Hash value 128")?;
        engine.send("setoption name Threads value 1")?;
        engine.send("isready")?;
        engine.wait_for("readyok")?;
        Ok(engine)
    }

    fn send(&mut self, cmd: &str) -> io::Result<()> {
        writeln!(self.stdin, "{}", cmd)?;
        self.stdin.flush()
    }

    fn wait_for(&mut self, target: &str) -> io::Result<()> {
        let mut line = String::new();
        loop {
            line.clear();
            let n = self.stdout.read_line(&mut line)?;
            if n == 0 {
                return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "engine closed stdout"));
            }
            if line.trim() == target {
                return Ok(());
            }
        }
    }

    fn analyze(&mut self, fen: &str, nodes: usize) -> io::Result<(i32, Option<String>)> {
        self.send(&format!("position fen {}", fen))?;
        self.send(&format!("go nodes {}", nodes))?;

        let mut cp: i32 = 0;
        let mut line = String::new();

        let best_move = loop {
            line.clear();
            let n = self.stdout.read_line(&mut line)?;
            if n == 0 {
                return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "engine closed stdout"));
            }
            let trimmed = line.trim();

            if trimmed.starts_with("info") && trimmed.contains(" score ") {
                if let Some(score_cp) = parse_score(trimmed) {
                    cp = score_cp;
                }
            } else if let Some(move_str) = trimmed.strip_prefix("bestmove ") {
                let parts: Vec<&str> = move_str.split_whitespace().collect();
                break parts.first().map(|s| s.to_string());
            }
        };

        Ok((cp, best_move))
    }
}

fn parse_score(info_line: &str) -> Option<i32> {
    let parts: Vec<&str> = info_line.split_whitespace().collect();
    for (i, part) in parts.iter().enumerate() {
        if *part == "score" && i + 1 < parts.len() {
            match parts[i + 1] {
                "cp" => {
                    if i + 2 < parts.len() {
                        return parts[i + 2].parse::<i32>().ok();
                    }
                }
                "mate" => {
                    if i + 2 < parts.len() {
                        if let Ok(m) = parts[i + 2].parse::<i32>() {
                            return Some(if m > 0 { 10000 - m * 10 } else { -10000 + m.abs() * 10 });
                        }
                    }
                }
                _ => {}
            }
        }
    }
    None
}

struct Analyzer {
    engine: UciEngine,
    pos: Chess,
    results: Vec<MoveAnalysis>,
    cached_after: Option<(i32, Option<String>)>,
}

impl Analyzer {
    fn new() -> Result<Self, Box<dyn std::error::Error>> {
        let engine = UciEngine::spawn(STOCKFISH_PATH)?;
        Ok(Analyzer {
            engine,
            pos: Chess::default(),
            results: Vec::new(),
            cached_after: None,
        })
    }

    fn analyze_position(&mut self, fen: &str) -> (i32, Option<String>) {
        self.engine.analyze(fen, NODES_PER_MOVE).unwrap_or((0, None))
    }
}

impl Visitor for Analyzer {
    type Result = ();

    fn begin_game(&mut self) {
        self.pos = Chess::default();
        self.results.clear();
        self.cached_after = None;
    }

    fn end_game(&mut self) {}

    fn begin_variation(&mut self) -> Skip {
        Skip(true)
    }

    fn san(&mut self, san_plus: SanPlus) {
        let ply = self.results.len() + 1;
        let move_num = (ply + 1) / 2;
        let side = if self.pos.turn() == shakmaty::Color::White { "белые" } else { "чёрные" };
        let san_str = san_plus.to_string();

        let fen_before = Fen::from_position(self.pos.clone(), shakmaty::EnPassantMode::Legal).to_string();
        let (best_cp, best_uci) = match self.cached_after.take() {
            Some(cached) => cached,
            None => self.analyze_position(&fen_before),
        };

        let mv = match san_plus.san.to_move(&self.pos) {
            Ok(m) => m,
            Err(_) => return,
        };
        self.pos.play_unchecked(&mv);

        let fen_after = Fen::from_position(self.pos.clone(), shakmaty::EnPassantMode::Legal).to_string();
        let (opp_cp, best_uci_after) = self.analyze_position(&fen_after);
        self.cached_after = Some((opp_cp, best_uci_after));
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
            fen: fen_before,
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
