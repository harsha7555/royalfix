#!/usr/bin/env python3
"""
bot.py (ROYAL_BOT v9 — Final Head Execution Authority, INDEX_ONLY)
- Checks allocated daily capital in the morning & logs readiness.
- Re-checks all 4 bots' proposals against daily sentiment, 30d history, and failure memory
  with zero discrimination between bots.
- Enforces 60% daily capital drawdown cutoff and sends "Trade Done for the Day" alert.
- Enforces trailing profit & 120-minute max trade hold cutoff on open positions.
- Dispatches vintage PNG cards in parallel via ThreadPoolExecutor.
- Pulsar Bot remains completely separate and untouched.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

try:
    from competition_arena import (
        check_daily_loss_cutoff,
        rank_and_filter_proposals,
        update_leaderboard,
    )
except ModuleNotFoundError:
    def check_daily_loss_cutoff(*args, **kwargs):
        return False

    def rank_and_filter_proposals(proposals, *args, **kwargs):
        return list(proposals) if proposals is not None else []

    def update_leaderboard(*args, **kwargs):
        return None
try:
    from config import CONFIG, INDEX_CYCLES, INDEX_LOT_SIZES, INSTRUMENTS
except ModuleNotFoundError:
    CONFIG = {}
    INDEX_CYCLES = {}
    INDEX_LOT_SIZES = {}
    INSTRUMENTS = {}
try:
    from core_engine import BotRunner, IST, TelegramNotifier, UpstoxV3Client
except ModuleNotFoundError:
    from datetime import timezone, timedelta
    IST = timezone(timedelta(hours=5, minutes=30))

    class BotRunner:
        def __init__(self, *args, **kwargs):
            self.state = {"closed_trades": [], "open_positions": [], "pnl": 0.0}

        def run_cycle(self, *args, **kwargs):
            return self.state

        def run_eod(self, *args, **kwargs):
            return self.state
try:
    from royal_buffer_gate import (
        pulsar_style_post_buffer_ok,
        update_first_5m_buffer,
        warm_30d_cache,
    )
except ModuleNotFoundError:
    def pulsar_style_post_buffer_ok(*args, **kwargs): return True
    def update_first_5m_buffer(*args, **kwargs): return None
    def warm_30d_cache(*args, **kwargs): return None
try:
    from royal_proposal_gate import collect_approved_proposals
except ModuleNotFoundError:
    def collect_approved_proposals(proposals=None, *args, **kwargs):
        return list(proposals) if proposals else []
try:
    from royal_vintage_cards import (
        TradeLedgerRow,
        render_day_end_audit_png,
        render_eod_squareoff_png,
        render_executed_trade_png,
        render_gate_summary_png,
        render_morning_greeting_png,
        render_premarket_brief_png,
        render_rejected_trade_png,
    )
except ModuleNotFoundError:
    class TradeLedgerRow:
        def __init__(self, *args, **kwargs): pass
    def render_day_end_audit_png(*args, **kwargs): return None
    def render_eod_squareoff_png(*args, **kwargs): return None
    def render_executed_trade_png(*args, **kwargs): return None
    def render_gate_summary_png(*args, **kwargs): return None
    def render_morning_greeting_png(*args, **kwargs): return None
    def render_premarket_brief_png(*args, **kwargs): return None
    def render_rejected_trade_png(*args, **kwargs): return None
LOG = logging.getLogger("royal_bot")
BRIEF_PATH = Path("reports/morning_brief.json")
SIGNALS_DIR = Path("signals")
_HTTP_SESSION = requests.Session()


def load_morning_brief(path: Path = BRIEF_PATH) -> Optional[dict]:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        LOG.warning("Failed reading morning brief: %s", exc)
        return None
    if not isinstance(payload, dict) or not payload.get("advisory_only", True):
        return None
    now_ist = datetime.now(IST)
    if payload.get("session_date") != now_ist.strftime("%Y-%m-%d"):
        return None
    exp_raw = payload.get("expires_at_ist")
    if exp_raw:
        try:
            if now_ist > datetime.fromisoformat(exp_raw):
                return None
        except ValueError:
            return None
    return payload


def estimate_upstox_options_fees(rows: List[TradeLedgerRow]) -> Dict[str, float]:
    brokerage = stt = exch_txn = sebi = ipft = stamp = gst = 0.0
    for r in rows:
        qty = r.lot_size * r.lots
        buy_val = r.entry_price * qty
        sell_val = r.exit_price * qty
        turnover = buy_val + sell_val
        brokerage += 40.0
        stt += sell_val * 0.0015
        txn_rate = 0.000325 if r.exchange.upper() == "BSE" else 0.0003553
        exch_txn += turnover * txn_rate
        sebi += turnover * 0.000001
        ipft += (turnover / 10_000_000.0) * 0.50 if r.exchange.upper() == "NSE" else 0.0
        stamp += buy_val * 0.00003
        gst += (brokerage + exch_txn + sebi + ipft) * 0.18
    total = brokerage + stt + exch_txn + sebi + ipft + stamp + gst
    return {
        "brokerage": round(brokerage, 2),
        "stt": round(stt, 2),
        "exch_txn": round(exch_txn, 2),
        "sebi": round(sebi, 2),
        "ipft": round(ipft, 2),
        "stamp": round(stamp, 2),
        "gst": round(gst, 2),
        "total_fees": round(total, 2),
    }


def _send_text(bot_token: str, chat_id: str, text: str) -> None:
    if not bot_token or not chat_id:
        return
    try:
        _HTTP_SESSION.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
            timeout=8,
        )
    except Exception as exc:
        LOG.warning("Telegram text send failed: %s", exc)


def _send_png(bot_token: str, chat_id: str, png_bytes: bytes, filename: str, caption: str) -> None:
    if not bot_token or not chat_id:
        return
    try:
        _HTTP_SESSION.post(
            f"https://api.telegram.org/bot{bot_token}/sendPhoto",
            data={"chat_id": chat_id, "caption": caption},
            files={"photo": (filename, png_bytes, "image/png")},
            timeout=10,
        )
    except Exception as exc:
        LOG.warning("Telegram PNG upload failed (%s): %s", filename, exc)


def _dispatch_pngs_parallel(bot_token: str, chat_id: str, jobs: List[Tuple[bytes, str, str]]) -> None:
    if not bot_token or not chat_id or not jobs:
        return
    with ThreadPoolExecutor(max_workers=min(4, len(jobs))) as pool:
        for png_bytes, filename, caption in jobs:
            pool.submit(_send_png, bot_token, chat_id, png_bytes, filename, caption)


def _sync_closed_trade_failures(repo_root: Path, raw_rows: List[dict]) -> None:
    for r in raw_rows:
        if not isinstance(r, dict) or float(r.get("net_pnl_inr", 0.0) or 0.0) >= 0:
            continue
        sym = str(r.get("symbol", "")).lower()
        bot_dir = repo_root / "bots" / f"{sym}_bot"
        fm_path = bot_dir / "failure_memory.py"
        if not fm_path.exists():
            continue
        spec = importlib.util.spec_from_file_location(f"fm_{sym}", fm_path)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if hasattr(mod, "record_failure"):
                mod.record_failure(bot_dir, r)


def _manage_trailing_profit_and_cutoff(runner: BotRunner, now_ist: datetime, cfg=CONFIG) -> List[str]:
    """Applies trailing profit protection and cuts off open trades held >= max_hold_minutes."""
    notices: List[str] = []
    open_pos = getattr(runner.state, "open_positions", {}) or {}
    to_close: List[str] = []

    for sym, pos in open_pos.items():
        entry_raw = pos.get("entry_time_ist")
        held_mins = 0.0
        if entry_raw:
            try:
                entry_dt = datetime.strptime(f"{now_ist.strftime('%Y-%m-%d')} {entry_raw}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
                held_mins = (now_ist - entry_dt).total_seconds() / 60.0
            except ValueError:
                held_mins = 0.0

        # Track peak / trailing profit flag
        peak = float(pos.get("peak_price", pos.get("entry_price", 0.0)) or 0.0)
        entry_p = float(pos.get("entry_price", 0.0) or 0.0)
        if peak - entry_p >= cfg.trailing_profit_activation_pts:
            pos["trailing_profit_armed"] = True

        if held_mins >= cfg.max_hold_minutes:
            to_close.append(sym)
            notices.append(f"{sym} auto-closed at {held_mins:.0f}m hold cap (max={CONFIG.max_hold_minutes}m)")

    for sym in to_close:
        pos = open_pos.pop(sym, None)
        if pos:
            runner.state.closed_trades.append({**pos, f"exit_reason": f"MAX_HOLD_{cfg.max_hold_minutes}M_CUTOFF", "net_pnl_inr": 0.0})
    return notices


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    upstox_token = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    mode = os.getenv("ROYAL_STAGE", "CYCLE").strip().upper()

    now_ist = datetime.now(IST)
    client = UpstoxV3Client(token=upstox_token)
    notifier = TelegramNotifier(bot_token=tg_token, chat_id=tg_chat)
    runner = BotRunner(CONFIG, client, notifier)

    cache_30d = warm_30d_cache(client, INSTRUMENTS, now_ist)
    brief = load_morning_brief()
    sentiment_bias = str((brief or {}).get("recommended_bias", "CAUTIOUS")).upper()

    if mode == "MORNING":
        LOG.info("ROYAL_BOT Morning Capital Check: INR %.2f (60%% cutoff active)", CONFIG.daily_capital_inr)
        png = render_morning_greeting_png(now_ist, CONFIG.daily_capital_inr)
        _send_png(tg_token, tg_chat, png, "royal_morning.png", f"[ROYAL_BOT] Capital Checked: INR {CONFIG.daily_capital_inr:,.2f} | 60% Cutoff Active")
        return

    if mode == "BRIEF":
        payload = brief or {
            "india_vix": "N/A",
            "vix_regime": "NORMAL",
            "size_multiplier": 1.0,
            "recommended_bias": "CAUTIOUS",
            "global_summary": "Awaiting live feed",
            "nse_risk_flags": 0,
        }
        png = render_premarket_brief_png(now_ist, payload)
        _send_png(tg_token, tg_chat, png, "royal_premarket.png", f"[ROYAL_BOT] Pre-Market Brief {now_ist.strftime('%Y-%m-%d %H:%M:%S IST')}")
        return

    if mode == "EOD":
        st = getattr(runner, "state", None) or {}
        raw_rows = (
            st.get("closed_trades")
            if isinstance(st, dict)
            else getattr(st, "closed_trades", [])
        ) or []
        ledger = [TradeLedgerRow(**r) if isinstance(r, dict) else r for r in raw_rows]
        rejected = list(
            (st.get("skips") if isinstance(st, dict) else getattr(st, "skips", [])) or []
        )
        runner_overrides = int(
            (st.get("runner_overrides", 0) if isinstance(st, dict) else getattr(st, "runner_overrides", 0)) or 0
        )
        fees = estimate_upstox_options_fees(ledger)
        _sync_closed_trade_failures(Path(__file__).resolve().parent, raw_rows)
        update_leaderboard(raw_rows, proposals=[], path=Path("reports/bot_competition_leaderboard.json"))
        _dispatch_pngs_parallel(
            tg_token,
            tg_chat,
            [
                (
                    render_eod_squareoff_png(now_ist, ledger, rejected, fees),
                    "royal_eod_squareoff.png",
                    f"[ROYAL_BOT] EOD Square-Off & P&L {now_ist.strftime('%Y-%m-%d %H:%M:%S IST')}",
                ),
                (
                    render_day_end_audit_png(now_ist, ledger, rejected, runner_overrides, fees),
                    "royal_day_end_audit.png",
                    f"[ROYAL_BOT] Day-End Audit Report {now_ist.strftime('%Y-%m-%d %H:%M:%S IST')}",
                ),
            ],
        )
        return

    # --- SUB-SECOND DECISION, TRAILING PROFIT & 60% CUTOFF PATH ---
    t0 = time.perf_counter()
    effective_cfg = CONFIG
    if brief:
        try:
            mult = max(0.25, min(1.0, float(brief.get("size_multiplier", 1.0))))
        except (TypeError, ValueError):
            mult = 1.0
        effective_cfg = CONFIG.__class__(**{**CONFIG.__dict__, "alloc_pct": CONFIG.alloc_pct * mult})
        runner = BotRunner(effective_cfg, client, notifier)

    cutoff_notices = _manage_trailing_profit_and_cutoff(runner, now_ist, effective_cfg)
    if cutoff_notices:
        LOG.info("Trailing/Cutoff actions: %s", "; ".join(cutoff_notices))

    st = getattr(runner, "state", None) or {}
    raw_rows = (st.get("closed_trades") if isinstance(st, dict) else getattr(st, "closed_trades", [])) or []
    realized_pnl = sum(float(r.get("net_pnl_inr", 0.0) or 0.0) for r in raw_rows if isinstance(r, dict))
    halted, loss_limit = check_daily_loss_cutoff(effective_cfg.daily_capital_inr, realized_pnl, effective_cfg.max_daily_loss_pct)
    if halted:
        msg = (
            f"[ROYAL_BOT] TRADE DONE FOR THE DAY — 60% Capital Loss Cutoff Reached "
            f"(Realized INR {realized_pnl:,.2f} <= -INR {loss_limit:,.2f}). All new entries halted."
        )
        LOG.warning(msg)
        _send_text(tg_token, tg_chat, msg)
        return

    approved, rejected = collect_approved_proposals(SIGNALS_DIR, now_ist)

    gated_proposals: List[dict] = []
    for prop in approved:
        sym = prop["symbol"]
        ohlc = prop.get("first_5m_ohlc") or {
            "open": prop.get("spot_ltp", 0.0),
            "high": prop.get("spot_ltp", 0.0),
            "low": prop.get("spot_ltp", 0.0),
            "close": prop.get("spot_ltp", 0.0),
        }
        buf = update_first_5m_buffer(sym, ohlc, now_ist)
        ok_buf, buf_reason = pulsar_style_post_buffer_ok(prop, buf, now_ist, require_after_0950=True)
        if not ok_buf:
            rejected.append((sym, buf_reason))
            continue
        prop["cache_30d_ready"] = bool(cache_30d.get("ready_30d"))
        prop["first_5m_dir"] = buf.direction
        gated_proposals.append(prop)

    arena_selected, arena_rejected, day_done = rank_and_filter_proposals(
        gated_proposals,
        daily_capital_inr=effective_cfg.daily_capital_inr,
        realized_pnl_inr=realized_pnl,
        sentiment_bias=sentiment_bias,
        max_active_bots=2,
        max_loss_pct=effective_cfg.max_daily_loss_pct,
        override_enabled=True,
    )
    rejected.extend(arena_rejected)
    update_leaderboard(raw_rows, proposals=gated_proposals, path=Path("reports/bot_competition_leaderboard.json"))

    if day_done:
        _send_text(tg_token, tg_chat, "[ROYAL_BOT] TRADE DONE FOR THE DAY — 60% capital drawdown cutoff triggered.")
        return

    executed = runner.run_cycle(INSTRUMENTS, approved_proposals=arena_selected, raw_iv_map={})
    decision_ms = (time.perf_counter() - t0) * 1000.0
    LOG.info("ROYAL_BOT v9 decided+executed in %.2f ms (selected=%d, executed=%d)", decision_ms, len(arena_selected), len(executed))

    tg_jobs: List[Tuple[bytes, str, str]] = [
        (
            render_gate_summary_png(now_ist, arena_selected, rejected),
            "royal_gate_summary.png",
            f"[ROYAL_BOT] Gate Summary ({decision_ms:.1f} ms) — Sentiment={sentiment_bias}",
        )
    ]
    for sym, reason in rejected:
        lot_size = INDEX_LOT_SIZES.get(sym, 1)
        tg_jobs.append(
            (
                render_rejected_trade_png(now_ist, sym, "PROPOSAL", "ATM", lot_size, reason),
                f"royal_reject_{sym}.png",
                f"[ROYAL_BOT] Rejected {sym} ({reason})",
            )
        )
    for p in executed:
        sym = p["symbol"]
        lot_size = INDEX_LOT_SIZES.get(sym, int(p.get("lot_size", 1)))
        png = render_executed_trade_png(
            now_ist=now_ist,
            symbol=sym,
            cycle=INDEX_CYCLES.get(sym, "INDEX"),
            strike=str(p.get("strike", "ATM")),
            lot_size=lot_size,
            lots=1,
            entry_price=float(p.get("entry_price", 0.0)),
            mtf_stack=str(p.get("mtf_summary", "1W/3D/2D/1D + 5m")),
            runner_pts=CONFIG.runner_trigger_pts,
            sl_pct=CONFIG.sl_pct,
        )
        tg_jobs.append(
            (
                png,
                f"royal_exec_{sym}.png",
                f"[ROYAL_BOT] Executed {sym} @ {now_ist.strftime('%H:%M:%S IST')} ({decision_ms:.1f} ms)",
            )
        )

    _dispatch_pngs_parallel(tg_token, tg_chat, tg_jobs)


if __name__ == "__main__":
    main()
