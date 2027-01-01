from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import sys
import time
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from royal_audit_card import render_audit_card
from plan_b_structural import check_plan_b_exit
from rule_a_daily_plan import RULE_A_INDEX_PLAN, get_rule_a_window
from strategy_router import auto_select_strategy
from news_bot import (
    build_filtered_feed,
    circulate_news_from_royal_bot,
    get_morning_brief_payload,
    load_latest_news_for_symbol,
)
from upstox_warmup import run_premarket_multitf_warmup

IST = ZoneInfo("Asia/Kolkata")

TRAILING_STOP_PCT = float(os.getenv("ROYAL_TRAILING_STOP_PCT", "1.5"))
LONG_RUN_TRAILING_STOP_PCT = float(os.getenv("ROYAL_LONG_RUN_TRAIL_PCT", "3.5"))
DAILY_MAX_LOSS = float(os.getenv("ROYAL_DAILY_MAX_LOSS", "0"))
MAX_EXPOSURE_PCT = float(os.getenv("ROYAL_MAX_EXPOSURE_PCT", "95.0"))
PER_INDEX_MAX_PCT = float(os.getenv("ROYAL_PER_INDEX_MAX_PCT", "35.0"))
COOLDOWN_SEC = int(os.getenv("ROYAL_SYMBOL_COOLDOWN_SEC", "900"))
MAX_PROPOSAL_AGE_SEC = int(os.getenv("ROYAL_MAX_PROPOSAL_AGE_SEC", "300"))
FEE_PER_ORDER = float(os.getenv("ROYAL_FEE_PER_ORDER", "20.0"))

UPSTOX_PROFILE_URL = "https://api.upstox.com/v2/user/profile"
UPSTOX_OPTION_CONTRACTS_URL = "https://api.upstox.com/v2/option/contract"
UPSTOX_V3_LTP_URL = "https://api.upstox.com/v3/market-quote/ltp"
UPSTOX_V3_OHLC_URL = "https://api.upstox.com/v3/market-quote/ohlc"
UPSTOX_SANDBOX_ORDER_V3_URL = "https://api-hft.upstox.com/v3/order/place"

# Official NSE/BSE 2027 equity & F&O weekday trading holidays (Muhurat Trading 2027-10-29 handled separately)
NSE_HOLIDAYS_2027 = {
    "2027-01-26",
    "2027-03-10",
    "2027-03-22",
    "2027-03-26",
    "2027-04-14",
    "2027-04-15",
    "2027-04-19",
    "2027-05-17",
    "2027-06-16",
    "2027-10-29",
}

INDEX_CONFIG: Dict[str, Dict[str, Any]] = {
    "NIFTY": {"lot": int(os.getenv("ROYAL_LOT_NIFTY", "65")), "step": 50, "underlier_key": "NSE_INDEX|Nifty 50", "target_delta": 0.55, "max_theta": -35.0},
    "BANKNIFTY": {"lot": int(os.getenv("ROYAL_LOT_BANKNIFTY", "30")), "step": 100, "underlier_key": "NSE_INDEX|Nifty Bank", "target_delta": 0.55, "max_theta": -65.0},
    "MIDCPNIFTY": {"lot": int(os.getenv("ROYAL_LOT_MIDCPNIFTY", "120")), "step": 25, "underlier_key": "NSE_INDEX|NIFTY MID SELECT", "target_delta": 0.52, "max_theta": -25.0},
    "SENSEX": {"lot": int(os.getenv("ROYAL_LOT_SENSEX", "20")), "step": 100, "underlier_key": "BSE_INDEX|SENSEX", "target_delta": 0.55, "max_theta": -80.0},
}

MONEYNESS_DELTA_BOUNDS: Dict[str, Tuple[float, float]] = {
    "ITM": (0.60, 0.85),
    "SLIGHT_ITM": (0.52, 0.65),
    "ATM": (0.45, 0.55),
    "SLIGHT_ATM": (0.40, 0.60),
    "SLIGHT_OTM": (0.30, 0.45),
    "OTM": (0.18, 0.35),
}

_CONTRACT_SESSION_CACHE: Dict[str, List[Dict[str, Any]]] = {}

logging.basicConfig(level=logging.INFO, format="%(asctime)s IST %(levelname)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("ROYAL_BOT_REDDY")


def _parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--stage", default=None)
    parser.add_argument("--exec-mode", dest="exec_mode", default=None)
    args, _ = parser.parse_known_args(argv)
    return args


def _empty_charges_summary() -> Dict[str, float]:
    return {
        "brokerage": 0.0,
        "stt": 0.0,
        "exchange_txn": 0.0,
        "stamp_duty": 0.0,
        "sebi_ipft": 0.0,
        "gst": 0.0,
        "total": 0.0,
    }


def _calc_trade_charges(symbol: str, side: str, turnover: float) -> Dict[str, float]:
    sym = str(symbol or "").upper()
    leg = str(side or "").upper()
    amt = max(float(turnover or 0.0), 0.0)
    brokerage = FEE_PER_ORDER
    txn_rate = 0.000325 if sym == "SENSEX" else 0.0003553
    exchange_txn = amt * txn_rate
    sebi = amt * 0.000001
    ipft = (amt / 10000000.0) * 0.01
    sebi_ipft = sebi + ipft
    stt = amt * 0.0015 if leg == "SELL" else 0.0
    stamp_duty = amt * 0.00003 if leg == "BUY" else 0.0
    gst = 0.18 * (brokerage + exchange_txn + sebi_ipft)
    total = brokerage + stt + exchange_txn + stamp_duty + sebi_ipft + gst
    return {
        "brokerage": round(brokerage, 2),
        "stt": round(stt, 2),
        "exchange_txn": round(exchange_txn, 2),
        "stamp_duty": round(stamp_duty, 2),
        "sebi_ipft": round(sebi_ipft, 2),
        "gst": round(gst, 2),
        "total": round(total, 2),
    }


def _accumulate_charges(summary: Dict[str, float], leg_charges: Dict[str, float]) -> None:
    for key in ("brokerage", "stt", "exchange_txn", "stamp_duty", "sebi_ipft", "gst", "total"):
        summary[key] = round(float(summary.get(key) or 0.0) + float(leg_charges.get(key) or 0.0), 2)


def _parse_bool(val: Optional[str], default: bool = True) -> bool:
    if val is None or not str(val).strip():
        return default
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def _is_nse_trading_day(now_ist: datetime) -> Tuple[bool, str]:
    if now_ist.weekday() >= 5:
        return False, "WEEKEND"
    iso = now_ist.strftime("%Y-%m-%d")
    holidays = set(NSE_HOLIDAYS_2027)
    extra = (os.getenv("NSE_EXTRA_HOLIDAYS") or "").strip()
    if extra:
        holidays.update(d.strip() for d in extra.split(",") if d.strip())
    if iso in holidays:
        return False, f"NSE_HOLIDAY_{iso}"
    return True, "OPEN"


def is_valid_ltp(value: Any, ref: Optional[float] = None, max_jump_pct: float = 250.0) -> bool:
    try:
        val = float(value)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(val) or val <= 0.0:
        return False
    if ref is not None:
        try:
            ref_val = float(ref)
            if math.isfinite(ref_val) and ref_val > 0.0:
                jump_pct = abs(val - ref_val) / ref_val * 100.0
                if jump_pct > max_jump_pct:
                    return False
        except (TypeError, ValueError):
            pass
    return True


def resolve_ltp(payload: Dict[str, Any]) -> float:
    snap = payload.get("ohlc_snapshot") if isinstance(payload.get("ohlc_snapshot"), dict) else {}
    for candidate in (
        snap.get("ltp"),
        payload.get("ltp"),
        snap.get("ctsVwap"),
        snap.get("close"),
        payload.get("close"),
        payload.get("spot"),
    ):
        if is_valid_ltp(candidate):
            return round(float(candidate), 2)
    return 0.0


def normalize_market_payload(payload: Dict[str, Any], fii_dump_days: int = 0) -> Dict[str, Any]:
    item = dict(payload)
    snap = item.get("ohlc_snapshot")
    if not isinstance(snap, dict):
        snap = {}
    ltp = resolve_ltp(item)
    if ltp > 0.0:
        item["ltp"] = ltp
        if not is_valid_ltp(snap.get("ltp")):
            snap["ltp"] = ltp
    item["ohlc_snapshot"] = snap
    item["fii_consecutive_dump_days"] = fii_dump_days
    if item.get("volume_ratio") in (None, 0, 0.0):
        item["volume_ratio"] = 1.0
    return item


def compute_eod_exit_metrics(position: Dict[str, Any], contract_ltp: Optional[float], fee_total: float) -> Dict[str, Any]:
    entry_price = float(position["entry_ltp"])
    qty = int(position["qty"])
    side = str(position.get("side") or "BUY").upper()
    has_live = is_valid_ltp(contract_ltp)
    exit_price = float(contract_ltp) if has_live else entry_price
    gross_pnl = (exit_price - entry_price) * qty if side in ("BUY", "CE", "PE") else (entry_price - exit_price) * qty
    net_pnl = gross_pnl - float(fee_total)
    return {
        "exit_price": round(exit_price, 2),
        "gross_pnl": round(gross_pnl, 2),
        "net_pnl": round(net_pnl, 2),
        "exit_price_source": "CONTRACT_LTP" if has_live else "ENTRY_FALLBACK",
    }


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _bs_greeks(spot: float, strike: float, t_years: float, iv: float, side: str) -> Tuple[float, float]:
    t = max(t_years, 1.0 / 365.0)
    vol = max(iv, 0.12)
    r = 0.065
    d1 = (math.log(max(spot, 1e-6) / max(strike, 1e-6)) + (r + 0.5 * vol * vol) * t) / (vol * math.sqrt(t))
    d2 = d1 - vol * math.sqrt(t)
    pdf = math.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi)
    if side == "PE":
        return round(_norm_cdf(d1) - 1.0, 2), round((-(spot * pdf * vol) / (2.0 * math.sqrt(t)) + r * strike * math.exp(-r * t) * _norm_cdf(-d2)) / 365.0, 2)
    return round(_norm_cdf(d1), 2), round((-(spot * pdf * vol) / (2.0 * math.sqrt(t)) - r * strike * math.exp(-r * t) * _norm_cdf(d2)) / 365.0, 2)


def _parse_expiry_date(raw_expiry: Any) -> Optional[date]:
    if not raw_expiry:
        return None
    s = str(raw_expiry).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d%b%y", "%d%b%Y"):
        try:
            return datetime.strptime(s[:10] if fmt == "%Y-%m-%d" else s, fmt).date()
        except ValueError:
            continue
    return None


def _pick_active_expiry(
    contracts: List[Dict[str, Any]],
    today: date,
    allow_same_day: bool = True,
    preference: str = "NEAREST",
) -> Tuple[Optional[date], Optional[str]]:
    exp_dates = sorted({
        d for c in contracts
        if isinstance(c, dict)
        for d in (_parse_expiry_date(c.get("expiry")),)
        if d is not None and (d >= today if allow_same_day else d > today)
    })
    if not exp_dates:
        return None, None
    pref = (preference or "NEAREST").strip().upper()
    if pref == "NEXT" and len(exp_dates) > 1:
        chosen = exp_dates[1]
    elif pref == "MONTHLY":
        monthly = [d for d in exp_dates if (date.fromordinal(d.toordinal() + 7).month != d.month)]
        chosen = monthly[0] if monthly else exp_dates[-1]
    else:
        chosen = exp_dates[0]
    return chosen, chosen.strftime("%Y-%m-%d")


def _next_expiry_str(symbol: str, today: date) -> Tuple[str, int]:
    offset = ((3 if symbol == "SENSEX" else 1) - today.weekday()) % 7
    exp_date = date.fromordinal(today.toordinal() + offset)
    return exp_date.strftime("%d%b%y").upper(), max((exp_date - today).days, 0)


def _check_upstox_auth(token: str, tg_token: str = "", tg_targets: Optional[List[str]] = None) -> bool:
    if not token:
        logger.warning("UPSTOX_AUTH_MISSING: no access token provided")
        return False
    try:
        resp = requests.get(
            UPSTOX_PROFILE_URL,
            headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
            timeout=6,
        )
        if resp.status_code in (401, 403):
            logger.error("UPSTOX_AUTH_FAILED HTTP %s", resp.status_code)
            if tg_token and tg_targets:
                msg = f"Royal Bot Auth Alert: Upstox token rejected (HTTP {resp.status_code}) at {datetime.now(IST).strftime('%H:%M:%S IST')}"
                for cid in tg_targets:
                    try:
                        requests.post(
                            f"https://api.telegram.org/bot{tg_token}/sendMessage",
                            data={"chat_id": cid, "text": msg},
                            timeout=10,
                        )
                    except Exception:
                        pass
            return False
        if resp.status_code == 200:
            data = (resp.json() or {}).get("data") or {}
            uid = data.get("user_id") or data.get("user_name") or "OK"
            logger.info("UPSTOX_AUTH_OK user_id=%s", uid)
        return True
    except Exception as exc:
        logger.warning("UPSTOX_AUTH_CHECK_ERR: %s", exc)
        return True


def _fetch_upstox_contracts(symbol: str, token: str) -> List[Dict[str, Any]]:
    cache_key = symbol.upper()
    if cache_key in _CONTRACT_SESSION_CACHE:
        return _CONTRACT_SESSION_CACHE[cache_key]
    cfg = INDEX_CONFIG.get(cache_key)
    if not token or not cfg:
        return []
    try:
        resp = requests.get(
            UPSTOX_OPTION_CONTRACTS_URL,
            params={"instrument_key": cfg["underlier_key"]},
            headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
            timeout=6,
        )
        if resp.status_code != 200:
            logger.warning("Option contracts HTTP %s for %s", resp.status_code, symbol)
            return []
        data = (resp.json() or {}).get("data") or []
        parsed = data if isinstance(data, list) else []
        _CONTRACT_SESSION_CACHE[cache_key] = parsed
        return parsed
    except Exception as exc:
        logger.warning("Option contracts error for %s: %s", symbol, exc)
        return []


def _extract_quote_entries(data: Any, instrument_key: str) -> List[Dict[str, Any]]:
    if not isinstance(data, dict):
        return []
    entries = [v for v in data.values() if isinstance(v, dict)]
    exact = [e for e in entries if e.get("instrument_token") == instrument_key]
    if exact:
        return exact
    keyed: List[Dict[str, Any]] = []
    for key in (instrument_key, instrument_key.replace("|", ":")):
        item = data.get(key)
        if isinstance(item, dict):
            keyed.append(item)
    return keyed or entries


def _fetch_option_quote_v3(instrument_key: str, token: str, ref_ltp: Optional[float] = None, timeout: int = 6) -> Tuple[Optional[float], int, str]:
    if not token or not instrument_key:
        logger.warning("LTP_MISS %s reason=MISSING_TOKEN_OR_KEY", instrument_key)
        return None, 0, "MISSING"
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    try:
        resp = requests.get(
            UPSTOX_V3_LTP_URL,
            params={"instrument_key": instrument_key},
            headers=headers,
            timeout=timeout,
        )
        if resp.status_code == 200:
            data = (resp.json() or {}).get("data")
            for entry in _extract_quote_entries(data, instrument_key):
                vol = int(float(entry.get("volume") or 0))
                for cand in (entry.get("last_price"), entry.get("cp"), entry.get("ctsVwap")):
                    if is_valid_ltp(cand, ref=ref_ltp):
                        ltp = round(float(cand), 2)
                        logger.info("OPT_QUOTE %s ltp=%.2f vol=%d src=V3_LTP", instrument_key, ltp, vol)
                        return ltp, vol, "V3_LTP"
    except Exception as exc:
        logger.warning("V3 LTP err for %s: %s", instrument_key, exc)

    try:
        resp = requests.get(
            UPSTOX_V3_OHLC_URL,
            params={"instrument_key": instrument_key, "interval": "1d"},
            headers=headers,
            timeout=timeout,
        )
        if resp.status_code == 200:
            data = (resp.json() or {}).get("data")
            for entry in _extract_quote_entries(data, instrument_key):
                live_ohlc = entry.get("live_ohlc") if isinstance(entry.get("live_ohlc"), dict) else {}
                prev_ohlc = entry.get("prev_ohlc") if isinstance(entry.get("prev_ohlc"), dict) else {}
                ohlc = entry.get("ohlc") if isinstance(entry.get("ohlc"), dict) else {}
                vol = int(float(entry.get("volume") or live_ohlc.get("volume") or 0))
                for candidate in (
                    entry.get("last_price"),
                    entry.get("ctsVwap"),
                    live_ohlc.get("close"),
                    prev_ohlc.get("close"),
                    ohlc.get("close"),
                ):
                    if is_valid_ltp(candidate, ref=ref_ltp):
                        ltp = round(float(candidate), 2)
                        logger.info("OPT_QUOTE %s ltp=%.2f vol=%d src=V3_OHLC", instrument_key, ltp, vol)
                        return ltp, vol, "V3_OHLC"
    except Exception as exc:
        logger.warning("V3 OHLC err for %s: %s", instrument_key, exc)

    logger.warning("LTP_MISS %s reason=NO_VALID_V3_QUOTE", instrument_key)
    return None, 0, "MISS"


def _fetch_live_option_ltp(instrument_key: str, token: str, ref_ltp: Optional[float] = None, timeout: int = 6) -> Optional[float]:
    ltp, _, _ = _fetch_option_quote_v3(instrument_key, token, ref_ltp=ref_ltp, timeout=timeout)
    return ltp


def _place_sandbox_order_v3(
    instrument_key: str,
    qty: int,
    transaction_type: str,
    sandbox_token: str,
    tag: str = "ROYAL_BOT",
) -> Optional[str]:
    if not sandbox_token or not instrument_key or qty <= 0:
        return None
    payload = {
        "quantity": int(qty),
        "product": "I",
        "validity": "DAY",
        "price": 0,
        "tag": tag[:20],
        "instrument_token": instrument_key,
        "order_type": "MARKET",
        "transaction_type": transaction_type.upper(),
        "disclosed_quantity": 0,
        "trigger_price": 0,
        "is_amo": False,
        "slice": False,
    }
    try:
        resp = requests.post(
            UPSTOX_SANDBOX_ORDER_V3_URL,
            json=payload,
            headers={"Accept": "application/json", "Content-Type": "application/json", "Authorization": f"Bearer {sandbox_token}"},
            timeout=10,
        )
        if resp.status_code in (200, 201):
            body = resp.json() or {}
            oid = (body.get("data") or {}).get("order_id")
            return str(oid) if oid else None
        logger.warning("Sandbox order V3 HTTP %s: %s", resp.status_code, resp.text[:200])
        return None
    except Exception as exc:
        logger.warning("Sandbox order V3 failed: %s", exc)
        return None


def _paper_fallback_premium(symbol: str, spot: float, proposal: Dict[str, Any]) -> float:
    prop_ltp = resolve_ltp(proposal)
    if is_valid_ltp(prop_ltp) and prop_ltp < spot * 0.25:
        return round(prop_ltp, 2)
    ratio = {"NIFTY": 0.008, "BANKNIFTY": 0.010, "MIDCPNIFTY": 0.009, "SENSEX": 0.009}.get(symbol, 0.009)
    return round(max(25.0, min(spot * ratio, 900.0)), 2)


def _select_option_contract(
    symbol: str,
    side: str,
    moneyness: str,
    proposal: Dict[str, Any],
    now_ist: datetime,
    cash_available: float,
    token: str,
    exec_mode: str = "PAPER",
) -> Optional[Dict[str, Any]]:
    cfg = INDEX_CONFIG.get(symbol)
    if not cfg:
        return None
    step = int(cfg["step"])
    lot = int(cfg["lot"])
    spot = float(proposal.get("spot") or 0.0)
    if spot <= 0.0:
        return None
    atm = round(spot / step) * step
    candidate_strikes = (
        [atm + step, atm + 2 * step, atm] if (side == "CE" and moneyness == "SLIGHT_OTM")
        else [atm - step, atm - 2 * step, atm] if (side != "CE" and moneyness == "SLIGHT_OTM")
        else [atm - step, atm, atm + step] if side == "CE"
        else [atm + step, atm, atm - step]
    )

    contracts = _fetch_upstox_contracts(symbol, token)
    today = now_ist.date()
    # Hardcoded expiry rule (no os.getenv toggles)
    allow_same_day = True
    expiry_pref = "NEAREST"
    chosen_date, chosen_iso = _pick_active_expiry(contracts, today, allow_same_day=allow_same_day, preference=expiry_pref)
    if chosen_date is not None:
        expiry_label = chosen_date.strftime("%d%b%y").upper()
        dte = max((chosen_date - today).days, 0)
        expiry_contracts = [c for c in contracts if _parse_expiry_date(c.get("expiry")) == chosen_date]
    else:
        expiry_label, dte = _next_expiry_str(symbol, today)
        expiry_contracts = contracts

    iv = float(proposal.get("iv") or 0.18)
    d_min, d_max = MONEYNESS_DELTA_BOUNDS.get(moneyness, (0.25, 0.70))
    best: Optional[Dict[str, Any]] = None
    best_score = -1e9

    for strike in candidate_strikes:
        strike_f = float(strike)
        matched = next(
            (c for c in expiry_contracts if float(c.get("strike_price", -1)) == strike_f and str(c.get("instrument_type", "")).upper() == side),
            None,
        )
        inst_key = str((matched or {}).get("instrument_key") or f"PAPER|{symbol}|{int(strike)}|{side}")
        live_ltp, opt_vol, _ = _fetch_option_quote_v3(inst_key, token) if matched else (None, 0, "NO_MATCH")
        if not is_valid_ltp(live_ltp):
            if exec_mode != "PAPER":
                continue
            live_ltp = _paper_fallback_premium(symbol, spot, proposal)
        buy_charges = _calc_trade_charges(symbol, "BUY", float(live_ltp) * lot)
        if (float(live_ltp) * lot + buy_charges["total"]) > cash_available:
            continue
        delta, theta = _bs_greeks(spot, strike_f, max(dte, 1) / 365.0, iv, side)
        delta_fit = (1.0 if d_min <= abs(delta) <= d_max else 0.5) - abs(abs(delta) - float(cfg["target_delta"]))
        score = delta_fit - abs(min(theta, 0.0)) * 0.02
        if score > best_score:
            best_score = score
            raw_exp = (matched or {}).get("expiry")
            parsed_exp = _parse_expiry_date(raw_exp)
            exp_str = parsed_exp.strftime("%d%b%y").upper() if parsed_exp else (chosen_iso or expiry_label)
            best = {
                "contract": f"{symbol} {exp_str} {int(strike)} {side}",
                "strike": int(strike),
                "expiry": exp_str,
                "premium": round(float(live_ltp), 2),
                "volume": opt_vol,
                "delta": delta,
                "theta": theta,
                "qty": lot,
                "moneyness": moneyness,
                "instrument_key": inst_key,
            }
    return best


def _load_proposals(proposals_path: Path) -> List[Dict[str, Any]]:
    if not proposals_path.exists():
        return []
    try:
        raw = json.loads(proposals_path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
        return [normalize_market_payload(item, fii_dump_days=0) for item in raw if isinstance(item, dict)]
    except Exception:
        return []


def _resolve_daily_allocation() -> float:
    return float(os.getenv("ROYAL_CAPITAL", "100000"))


def _load_state(state_path: Path, capital_default: float) -> Dict[str, Any]:
    today = datetime.now(IST).strftime("%Y-%m-%d")
    base = {
        "date": today,
        "run_id": uuid.uuid4().hex[:12],
        "updated_epoch": int(time.time()),
        "starting_capital": capital_default,
        "cash": capital_default,
        "gross_pnl": 0.0,
        "realized_pnl": 0.0,
        "unrealized_pnl": 0.0,
        "pnl": 0.0,
        "fees_paid": 0.0,
        "charges_summary": _empty_charges_summary(),
        "total_trades": 0,
        "open_positions": [],
        "executions": [],
        "idempotency_keys": [],
        "last_trade_ts": {},
        "last_sig": "",
        "last_card_ts": 0.0,
        "last_card_hashes": [],
        "morning_brief_sent_date": "",
        "squared_off": False,
        "daily_loss_halted": False,
    }
    if not state_path.exists():
        return base
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("date") != today:
            return base
        for k, v in base.items():
            data.setdefault(k, v)
        if not isinstance(data.get("charges_summary"), dict):
            data["charges_summary"] = _empty_charges_summary()
        return data
    except Exception:
        return base


def _save_state(state_path: Path, state: Dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state["updated_epoch"] = int(time.time())
    if state_path.exists():
        try:
            existing = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and existing.get("date") == state.get("date"):
                existing_trades = int(existing.get("total_trades") or 0)
                new_trades = int(state.get("total_trades") or 0)
                existing_execs = existing.get("executions") or []
                new_execs = state.get("executions") or []
                if existing_trades > 0 and new_trades == 0 and not new_execs:
                    logger.warning("Blocked blank state overwrite for %s (existing_trades=%d)", state.get("date"), existing_trades)
                    return
                if existing_execs and not new_execs and new_trades == 0:
                    logger.warning("Blocked executions wipe for %s", state.get("date"))
                    return
        except Exception:
            pass
    tmp_path = state_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp_path.replace(state_path)


def _should_send_card(state: Dict[str, Any], caption: str, img_path: str) -> bool:
    p = Path(img_path)
    size = p.stat().st_size if p.exists() else 0
    digest = hashlib.sha256(f"{caption}|{size}".encode("utf-8")).hexdigest()
    hashes = list(state.get("last_card_hashes") or [])
    if digest in hashes[-10:]:
        return False
    hashes.append(digest)
    state["last_card_hashes"] = hashes[-100:]
    return True


def _send_telegram_photo(bot_token: str, chat_ids: List[str], img_path: str, caption: str) -> Dict[str, bool]:
    results: Dict[str, bool] = {}
    if not bot_token or not chat_ids:
        return results
    p = Path(img_path)
    if not p.exists() or p.stat().st_size == 0:
        return results
    url = f"https://api.telegram.org/bot{bot_token}/sendPhoto"
    for cid in chat_ids:
        ok = False
        for attempt in range(3):
            try:
                with open(p, "rb") as fh:
                    resp = requests.post(url, data={"chat_id": cid.strip(), "caption": caption[:1024]}, files={"photo": fh}, timeout=25)
                if resp.status_code == 200:
                    ok = True
                    break
                if resp.status_code in (429, 500, 502, 503, 504):
                    time.sleep(2 ** attempt)
                    continue
                logger.warning("TG sendPhoto HTTP %s for %s", resp.status_code, cid)
                break
            except Exception as exc:
                logger.warning("TG sendPhoto attempt %d failed for %s: %s", attempt + 1, cid, exc)
                time.sleep(2 ** attempt)
        results[cid] = ok
    return results


def _build_plan_breakdown(executions: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    by_plan: Dict[str, Dict[str, Any]] = {}
    for ex in executions:
        plan = str(ex.get("plan_name") or "OPTION_A_A1")
        bucket = by_plan.setdefault(plan, {"count": 0, "pnl": 0.0})
        if str(ex.get("status", "")).upper() in ("PAPER_EXEC", "SANDBOX_EXEC", "SQUARED_OFF", "PLAN_B_EXIT", "PAPER_EXIT"):
            bucket["count"] += 1
        bucket["pnl"] = round(bucket["pnl"] + float(ex.get("net_pnl", 0.0)), 2)
    return by_plan


def _render_morning_png(morning_card_path: Path, exec_mode: str, brief: Dict[str, Any], cal_reason: str) -> str:
    payload = {
        "title": "GOOD MORNING — ROYAL BOT BRIEF",
        "subtitle": f"Allocated: INR {brief['allocated_capital']:,.0f} | Available: INR {brief['available_cash']:,.0f} | NSE={cal_reason}",
        "timestamp_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
        "exec_mode": exec_mode,
        "capital": brief["allocated_capital"],
        "pnl": 0.0,
        "trades": "0/15",
        "loss_halt_limit": brief["allocated_capital"] * 0.50,
        "executions": [{"symbol": "NSE", "side": "NEWS", "status": "BRIEF", "order_id": "", "detail": h} for h in brief["nse_headlines"]]
        + [{"symbol": "MC", "side": "NEWS", "status": "BRIEF", "order_id": "", "detail": h} for h in brief["moneycontrol_headlines"]],
    }
    return render_audit_card(str(morning_card_path), payload)


def main(argv: Optional[List[str]] = None) -> None:
    args = _parse_args(argv)
    now = datetime.now(IST)
    now_ts = time.time()
    hhmm = (now.hour, now.minute)
    today_str = now.strftime("%Y-%m-%d")

    proposals_path = Path(os.getenv("ROYAL_PROPOSALS_PATH", "state/royal_proposals.json"))
    state_path = Path(os.getenv("ROYAL_STATE_PATH", "state/royal_bot_state.json"))
    card_path = Path(os.getenv("ROYAL_CARD_PATH", "artifacts/royal_audit_card.png"))
    morning_card_path = Path(os.getenv("ROYAL_MORNING_CARD_PATH", "artifacts/royal_morning_card.png"))

    stage = (args.stage or os.getenv("ROYAL_STAGE") or "CYCLE").strip().upper()
    exec_mode = (args.exec_mode or os.getenv("ROYAL_EXEC_MODE") or "PAPER").strip().upper()
    force_card = _parse_bool(os.getenv("ROYAL_FORCE_CARD"), False)

    capital = _resolve_daily_allocation()
    max_trades = min(int(os.getenv("ROYAL_MAX_TRADES", "15")), 15)
    min_conv = float(os.getenv("ROYAL_MIN_CONV", "60.0"))
    allow_entries = _parse_bool(os.getenv("ROYAL_ALLOW_NEW_ENTRIES"), True)

    # Strict 15:15 IST square-off cutoff
    square_off_hhmm = (15, 15)

    data_token = (os.getenv("UPSTOX_ACCESS_TOKEN") or "").strip()
    sandbox_token = (os.getenv("UPSTOX_SANDBOX_TOKEN") or "").strip()
    tg_token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    tg_targets = list(
        dict.fromkeys(
            x.strip()
            for x in [
                os.getenv("TELEGRAM_CHAT_ID", ""),
                os.getenv("TELEGRAM_GROUP_ID", ""),
                os.getenv("TELEGRAM_CHANNEL_ID", ""),
            ]
            if x and x.strip()
        )
    )

    if stage in ("MORNING", "BRIEF") or (hhmm == (9, 10) and data_token):
        _check_upstox_auth(data_token, tg_token, tg_targets)

    is_trading_day, cal_reason = _is_nse_trading_day(now)
    market_status = "CLOSED" if stage == "EOD" else cal_reason
    state = _load_state(state_path, capital)
    max_loss_50_pct = float(state["starting_capital"]) * 0.50
    effective_max_loss = min(abs(DAILY_MAX_LOSS), max_loss_50_pct) if DAILY_MAX_LOSS > 0 else max_loss_50_pct

    if stage in ("MORNING", "BRIEF") and data_token and _parse_bool(os.getenv("ROYAL_WARMUP_ENABLED"), True):
        for _sym, _cfg in INDEX_CONFIG.items():
            run_premarket_multitf_warmup(_sym, str(_cfg["underlier_key"]), data_token)
    if _parse_bool(os.getenv("ROYAL_REFRESH_NEWS"), True):
        try:
            build_filtered_feed()
        except Exception as exc:
            logger.warning("build_filtered_feed failed (non-fatal): %s", exc)
    try:
        circulate_news_from_royal_bot()
    except Exception as exc:
        logger.warning("circulate_news_from_royal_bot failed (non-fatal): %s", exc)

    if stage in ("MORNING", "BRIEF") and state.get("morning_brief_sent_date") != today_str:
        brief = get_morning_brief_payload(float(state["starting_capital"]), float(state["cash"]))
        morning_img = _render_morning_png(morning_card_path, exec_mode, brief, market_status)
        morning_caption = f"Good morning ({now.strftime('%Y-%m-%d %H:%M:%S IST')}) | Alloc=INR {brief['allocated_capital']:,.0f} Avail=INR {brief['available_cash']:,.0f}"
        if _should_send_card(state, morning_caption, morning_img):
            _send_telegram_photo(tg_token, tg_targets, morning_img, morning_caption)
        state["morning_brief_sent_date"] = today_str

    proposals = _load_proposals(proposals_path)
    valid_selected = [
        p for p in proposals
        if isinstance(p, dict)
        and str(p.get("symbol") or "").upper() in RULE_A_INDEX_PLAN
        and float(p.get("conv") or 0.0) >= min_conv
        and float(p.get("spot") or 0.0) > 0.0
        and (now_ts - float(p.get("timestamp") or now_ts)) <= MAX_PROPOSAL_AGE_SEC
    ]
    valid_selected.sort(key=lambda x: float(x.get("conv", 0.0)), reverse=True)

    force_square_off = (stage == "EOD") or (not is_trading_day) or (hhmm >= square_off_hhmm)
    remaining_positions: List[Dict[str, Any]] = []
    unrealized = 0.0
    idem_set = set(state.get("idempotency_keys") or [])

    for pos in state["open_positions"]:
        inst_key = str(pos.get("instrument_key") or "")
        ref_ltp = float(pos.get("last_ltp") or pos["entry_ltp"])
        live_ltp = _fetch_live_option_ltp(inst_key, data_token, ref_ltp=ref_ltp) if not inst_key.startswith("PAPER|") else None
        ltp = float(live_ltp or ref_ltp)
        peak = max(float(pos.get("peak_ltp", pos["entry_ltp"])), ltp)
        pos["peak_ltp"] = peak
        pos["last_ltp"] = ltp
        use_plan_b_exits = bool(pos.get("use_plan_b_exits", False))
        plan_name = str(pos.get("plan_name") or "OPTION_A_A1")
        should_exit = False
        exit_status = "PAPER_EXIT"
        exit_reason = ""

        if force_square_off:
            should_exit = True
            exit_status = "SQUARED_OFF"
            exit_reason = "EOD_1515_OR_HOLIDAY"
        elif use_plan_b_exits:
            should_exit, exit_reason = check_plan_b_exit(float(pos["entry_ltp"]), peak, ltp)
            if should_exit:
                exit_status = "PLAN_B_EXIT"
        else:
            sym_plan = RULE_A_INDEX_PLAN.get(str(pos.get("symbol") or "").upper())
            base_trail = float(pos.get("trail_pct") or (sym_plan.base_trail_pct if sym_plan else TRAILING_STOP_PCT))
            trail_pct = max(LONG_RUN_TRAILING_STOP_PCT, base_trail) if pos.get("long_run") else base_trail
            if ltp <= peak * (1.0 - trail_pct / 100.0):
                should_exit = True
                exit_reason = f"TRAIL_{trail_pct:.1f}%"

        if should_exit:
            exit_key = f"{today_str}|{pos['symbol']}|{pos.get('contract')}|EXIT|{stage}"
            if exec_mode == "SANDBOX" and sandbox_token and not inst_key.startswith("PAPER|") and exit_key not in idem_set:
                _place_sandbox_order_v3(inst_key, int(pos["qty"]), "SELL", sandbox_token, "ROYAL_EXIT")
                idem_set.add(exit_key)
            sell_turnover = ltp * int(pos["qty"])
            sell_charges = _calc_trade_charges(str(pos["symbol"]), "SELL", sell_turnover)
            _accumulate_charges(state["charges_summary"], sell_charges)
            entry_fee = float(pos.get("entry_fee") or 0.0)
            exit_metrics = compute_eod_exit_metrics(pos, live_ltp, sell_charges["total"])
            gross_trade_pnl = float(exit_metrics["gross_pnl"])
            net = float(exit_metrics["net_pnl"])
            state["cash"] = float(state["cash"]) + sell_turnover - sell_charges["total"]
            state["fees_paid"] = float(state["charges_summary"]["total"])
            state["gross_pnl"] = round(float(state.get("gross_pnl", 0.0)) + gross_trade_pnl, 2)
            state["realized_pnl"] = round(float(state["realized_pnl"]) + net, 2)
            state["executions"].append({
                "symbol": pos["symbol"],
                "side": pos["side"],
                "status": exit_status,
                "plan_name": plan_name,
                "net_pnl": net,
                "order_id": pos["order_id"],
                "detail": (
                    f"exit @{ltp:.2f} net={net:+.2f} {exit_reason} "
                    f"fee=INR {(sell_charges['total'] + entry_fee):.2f} (exit_fee={sell_charges['total']:.2f})"
                ),
            })
        else:
            unrealized += (ltp - float(pos["entry_ltp"])) * int(pos["qty"])
            remaining_positions.append(pos)

    state["open_positions"] = remaining_positions
    if force_square_off and not state["open_positions"]:
        state["squared_off"] = True

    total_pnl = float(state["realized_pnl"]) + unrealized
    if total_pnl <= -effective_max_loss:
        state["daily_loss_halted"] = True

    _, rule_a_entries, rule_a_long_run = get_rule_a_window(now)
    can_enter = (
        stage == "CYCLE"
        and allow_entries
        and is_trading_day
        and rule_a_entries
        and ((9, 15) <= hhmm < square_off_hhmm)
        and not state.get("daily_loss_halted")
    )
    executed_this_tick = 0
    open_symbols = {str(p["symbol"]).upper() for p in state["open_positions"]}
    current_exposure = sum(float(p["entry_ltp"]) * int(p["qty"]) for p in state["open_positions"])
    max_exposure = float(state["starting_capital"]) * (MAX_EXPOSURE_PCT / 100.0)
    max_per_index_exposure = float(state["starting_capital"]) * (PER_INDEX_MAX_PCT / 100.0)

    if can_enter:
        for p in valid_selected:
            if state["total_trades"] >= max_trades:
                break
            sym = str(p["symbol"]).upper()
            if sym in open_symbols or (now_ts - float(state.get("last_trade_ts", {}).get(sym, 0.0))) < COOLDOWN_SEC:
                continue
            news_ctx = load_latest_news_for_symbol(sym)
            if news_ctx.get("sudden_news") or news_ctx.get("fii_dumping"):
                p = dict(p)
                p["sudden_news"] = True
                p["fii_dumping"] = bool(news_ctx.get("fii_dumping", False))
                p["news_sentiment"] = str(news_ctx.get("news_sentiment") or p.get("news_sentiment") or "NEUTRAL")
                p["conv"] = float(p.get("conv", 0.0)) + float(news_ctx.get("conviction_boost") or 0.0)
            choice = auto_select_strategy(p, now_ts=now_ts, rule_a_long_run=rule_a_long_run, long_run_trail_pct=LONG_RUN_TRAILING_STOP_PCT)
            if not choice.approved:
                continue
            plan_cfg = RULE_A_INDEX_PLAN.get(sym)
            adx_val = float(p.get("adx_10") or 0.0)
            if choice.plan_name != "PLAN_C_SHOCK" and plan_cfg and plan_cfg.min_adx > 0.0 and adx_val > 0.0 and adx_val < plan_cfg.min_adx:
                continue
            cinfo = _select_option_contract(sym, choice.side, choice.moneyness_bucket, p, now, float(state["cash"]), data_token, exec_mode=exec_mode)
            if not cinfo:
                continue
            qty, prem = int(cinfo["qty"]), float(cinfo["premium"])
            entry_key = f"{today_str}|{sym}|{cinfo['strike']}|{choice.side}|ENTRY"
            if entry_key in idem_set:
                continue
            notional = qty * prem
            buy_charges = _calc_trade_charges(sym, "BUY", notional)
            sym_exposure = sum(float(x["entry_ltp"]) * int(x["qty"]) for x in state["open_positions"] if str(x.get("symbol", "")).upper() == sym)
            if (current_exposure + notional) > max_exposure or (sym_exposure + notional) > max_per_index_exposure or (notional + buy_charges["total"]) > float(state["cash"]):
                continue
            order_id = f"PAP-{sym}-{int(time.time() * 1000) % 1000000}"
            status = "PAPER_EXEC"
            if exec_mode == "SANDBOX" and sandbox_token:
                oid = _place_sandbox_order_v3(cinfo["instrument_key"], qty, "BUY", sandbox_token, "ROYAL_ENTRY")
                if oid:
                    order_id = oid
                    status = "SANDBOX_EXEC"
            idem_set.add(entry_key)
            _accumulate_charges(state["charges_summary"], buy_charges)
            state["cash"] = float(state["cash"]) - notional - buy_charges["total"]
            state["fees_paid"] = float(state["charges_summary"]["total"])
            state["realized_pnl"] = round(float(state["realized_pnl"]) - buy_charges["total"], 2)
            state["total_trades"] += 1
            executed_this_tick += 1
            current_exposure += notional
            open_symbols.add(sym)
            state.setdefault("last_trade_ts", {})[sym] = now_ts
            state["executions"].append({
                "symbol": sym,
                "side": choice.side,
                "status": status,
                "plan_name": choice.plan_name,
                "net_pnl": 0.0,
                "order_id": order_id,
                "detail": f"{cinfo['contract']} qty={qty} @{prem:.2f} [{choice.plan_name}] fee=INR {buy_charges['total']:.2f}",
            })
            base_trail = float(plan_cfg.base_trail_pct) if plan_cfg else TRAILING_STOP_PCT
            state["open_positions"].append({
                "symbol": sym,
                "side": choice.side,
                "qty": qty,
                "contract": cinfo["contract"],
                "instrument_key": cinfo["instrument_key"],
                "entry_ltp": prem,
                "peak_ltp": prem,
                "last_ltp": prem,
                "entry_fee": buy_charges["total"],
                "long_run": choice.long_run,
                "plan_name": choice.plan_name,
                "use_plan_b_exits": choice.use_plan_b_exits,
                "trail_pct": base_trail,
                "order_id": order_id,
            })

    state["idempotency_keys"] = list(idem_set)[-200:]
    state["unrealized_pnl"] = round(unrealized, 2)
    state["pnl"] = round(float(state["realized_pnl"]) + unrealized, 2)
    state["fees_paid"] = float(state["charges_summary"]["total"])
    state["executions"] = state["executions"][-25:]

    should_render_card = force_card or executed_this_tick > 0 or (now_ts - float(state.get("last_card_ts", 0.0))) >= 900 or stage in ("MORNING", "BRIEF", "EOD")
    if should_render_card:
        cs = state["charges_summary"]
        charges_abs = 0.0 if abs(float(cs["total"])) < 0.005 else float(cs["total"])
        charges_str = f"-{charges_abs:.2f}" if charges_abs > 0 else "0.00"
        gross_total = round(float(state.get("gross_pnl", 0.0)) + unrealized, 2)
        net_total = round(float(state["pnl"]), 2)
        remaining_capital = round(float(state["starting_capital"]) + net_total, 2)

        plan_breakdown = _build_plan_breakdown(state["executions"])
        plan_summary_str = " | ".join(f"{k}:{v['count']}({v['pnl']:+.2f})" for k, v in plan_breakdown.items()) or "NONE"
        executions_for_card = list(reversed(state["executions"]))
        eod_summary_text = ""
        if stage == "EOD":
            eod_summary_text = (
                f"OpenLeft={len(state['open_positions'])} | Trades={state['total_trades']}/{max_trades} | "
                f"Plans={plan_summary_str} | GrossPnL=INR {gross_total:+.2f} | TotalCharges=INR {charges_abs:.2f} | "
                f"NetPnL=INR {net_total:+.2f} | CapLeft=INR {remaining_capital:,.2f}"
            )
            executions_for_card.append({
                "symbol": "EOD",
                "side": "PLANS/CHARGES",
                "status": "SUMMARY",
                "order_id": "",
                "detail": eod_summary_text,
            })
        ts_full = now.strftime("%Y-%m-%d %H:%M:%S IST")
        card_payload = {
            "title": "ROYAL BOT REDDY — LIVE PAPER AUDIT",
            "timestamp_ist": ts_full,
            "subtitle": (
                f"Mode={exec_mode} | Stage={stage} | NSE={market_status} | Open={len(state['open_positions'])} | "
                f"CapLeft: INR {remaining_capital:,.2f} | Trades: {state['total_trades']}/{max_trades} | "
                f"Net: {net_total:+.2f}"
            ),
            "exec_mode": exec_mode,
            "capital": state["starting_capital"],
            "pnl": net_total,
            "trades": f"{state['total_trades']}/{max_trades}",
            "loss_halt_limit": effective_max_loss,
            "executions": executions_for_card,
        }
        img_path = render_audit_card(str(card_path), card_payload)
        caption = (
            f"Royal Bot ({ts_full}, {exec_mode}/{market_status}) "
            f"Open={len(state['open_positions'])} Gross={gross_total:+.2f} Charges={charges_str} "
            f"NetPnL={net_total:+.2f} CapLeft=INR {remaining_capital:,.2f}"
        )
        if eod_summary_text:
            caption = f"{caption} | {eod_summary_text}"
        if force_card or _should_send_card(state, caption, img_path):
            _send_telegram_photo(tg_token, tg_targets, img_path, caption)
        state["last_card_ts"] = now_ts

    _save_state(state_path, state)


if __name__ == "__main__":
    if _parse_bool(os.getenv("ROYAL_CONTINUOUS"), False):
        interval = max(5, int(os.getenv("ROYAL_LOOP_INTERVAL_SEC", "15")))
        while True:
            main()
            now_loop = datetime.now(IST)
            if (now_loop.hour, now_loop.minute) >= (15, 30):
                break
            time.sleep(interval)
    else:
        main()
