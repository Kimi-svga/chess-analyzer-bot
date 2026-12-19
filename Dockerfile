# ========== STAGE 1: сборка Rust-ядра ==========
FROM rust:1.82-slim-bookworm AS builder

WORKDIR /app/analyzer-rs

# 1. Копируем только манифест
COPY analyzer-rs/Cargo.toml ./

# 2. Создаём заглушку src/main.rs и генерируем Cargo.lock
#    Это нужно, чтобы cargo не ругался на отсутствие исходников
#    и чтобы Docker закешировал слой с зависимостями
RUN mkdir -p src && \
    echo 'fn main() {}' > src/main.rs && \
    cargo generate-lockfile

# 3. Копируем настоящий исходник
COPY analyzer-rs/src ./src

# 4. Собираем release-бинарник
RUN cargo build --release

# ========== STAGE 2: финальный образ с Python-ботом ==========
FROM python:3.12-slim-bookworm

# Stockfish из репозитория Debian
RUN apt-get update && \
    apt-get install -y --no-install-recommends stockfish && \
    rm -rf /var/lib/apt/lists/*

ENV STOCKFISH_PATH=/usr/games/stockfish

WORKDIR /app

# Python-зависимости
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Rust-бинарник из стадии сборки
COPY --from=builder /app/analyzer-rs/target/release/chess-analyzer-rs /usr/local/bin/chess-analyzer-rs
RUN chmod +x /usr/local/bin/chess-analyzer-rs

# Код бота
COPY bot.py .

CMD ["python", "bot.py"]
