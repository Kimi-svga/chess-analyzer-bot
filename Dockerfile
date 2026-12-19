FROM rust:1.82-slim-bookworm AS builder

WORKDIR /app/analyzer-rs
COPY analyzer-rs/Cargo.toml analyzer-rs/Cargo.lock ./
COPY analyzer-rs/src ./src
RUN cargo build --release

FROM python:3.12-slim-bookworm

RUN apt-get update && \
    apt-get install -y --no-install-recommends stockfish && \
    rm -rf /var/lib/apt/lists/*

ENV STOCKFISH_PATH=/usr/games/stockfish

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --from=builder /app/analyzer-rs/target/release/chess-analyzer-rs /usr/local/bin/chess-analyzer-rs
COPY bot.py .

CMD ["python", "bot.py"]
