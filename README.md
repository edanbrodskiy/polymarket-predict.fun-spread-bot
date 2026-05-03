# Predict Polymarket Spread

Async bot for finding cross-platform prediction-market spreads between Polymarket and Predict.fun. It can run in alert-only mode or, when explicitly enabled and configured with private keys, attempt automated two-leg trades.

## Features

- Fetches active Polymarket and Predict.fun markets.
- Matches markets by `conditionId` first, then conservative fuzzy matching.
- Fetches order books concurrently with a configurable limit.
- Calculates spread, edge, platform fees, and estimated net profit.
- Sends Telegram alerts when configured.
- Keeps automated trading disabled by default.

## Quick Start

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m app.main
```

Edit `.env` before running. Keep `TRADING_ENABLED=false` unless the wallet settings and risk limits are intentionally configured.

## Docker

```bash
cp .env.example .env
docker compose up --build
```

Logs are written to `logs/` locally and are ignored by git.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

## Important Settings

- `SPREAD_THRESHOLD`: max combined YES+NO price, in cents, for an arbitrage candidate.
- `MIN_ASK_SHARES`: minimum available shares at best ask.
- `MIN_NET_PROFIT`: minimum estimated post-fee profit for alerts.
- `EXCLUDED_CATEGORIES`: comma-separated Polymarket categories to skip.
- `MAX_CONCURRENT_FETCHES`: order book request concurrency.
- `TRADING_ENABLED`: must be `true` to enable automated execution.

## Security

Never commit `.env`, wallet private keys, API keys, logs, virtual environments, caches, or compiled Python files. This repository includes `.gitignore` and `.dockerignore` rules for those files, plus `.env.example` as a safe configuration template.
