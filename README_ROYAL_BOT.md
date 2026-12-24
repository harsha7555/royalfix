# The Royal Bot — Verified Live Paper / Sandbox Package

All files in this archive have been syntax-checked and wired for GitHub Actions live paper trading (with optional Upstox Sandbox V3 order mirroring).

## Structure
- `.github/workflows/royal_trade.yml` — Scheduled weekday workflow (runs 4 producers -> merges proposals -> runs `bot.py` -> persists `state/` via cache)
- `bot.py` — Master execution engine (`PAPER` with live Upstox V3 option quotes, or `SANDBOX` order mirroring)
- `nifty_producer.py`, `banknifty_producer.py`, `midcpnifty_producer.py`, `sensex_producer.py` — 4 isolated index producers using Upstox V3 OHLC & exact `UNDERLIER_KEY` matching
- `upstox_warmup.py` — Upstox V3 `/historical-candle` multi-timeframe warm-up
- `upstox_data.py` — Proposal normalizer & merger
- `news_bot.py` — Filtered main-events-only NSE & Moneycontrol news engine (with empty-overwrite guard)
- `notification_bot.py` — 5 institutional PNG cards (daily loss halt dynamically set to 50% of capital)
- `option_c_sudden_news.py`, `plan_b_structural.py`, `rule_a_daily_plan.py`, `strategy_router.py`, `royal_audit_card.py` — Strategy & audit modules
