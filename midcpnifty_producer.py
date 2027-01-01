from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

import requests

from upstox_data import normalize_proposal
from upstox_warmup import run_premarket_multitf_warmup

SYMBOL = "MIDCPNIFTY"
UNDERLIER_KEY = "NSE_INDEX|NIFTY MID SELECT"
LOT_SIZE = 120
STRIKE_STEP = 25
BOT_ROLE = "LIQUIDITY_FIRST"

UPSTOX_V3_OHLC_URL = "https://api.upstox.com/v3/market-quote/ohlc"
PROPOSALS_PATH = Path(os.getenv("ROYAL_PROPOSALS_PATH", "/tmp/royal_proposals.json"))
BOT_STATE_PATH = Path(os.getenv(f"ROYAL_{SYMBOL}_STATE_PATH", f"/tmp/royal_bot_{SYMBOL.lower()}.json"))

_SESSION = requests.Session()


def fetch_own_ohlc_chart(token: str, interval: str = "1d", timeout: int = 8) -> Dict[str, Any]:
    if not token:
        return {"ok": False, "reason": "NO_TOKEN", "symbol": SYMBOL, "underlier_key": UNDERLIER_KEY}
    try:
        resp = _SESSION.get(
            UPSTOX_V3_OHLC_URL,
            params={"instrument_key": UNDERLIER_KEY, "interval": interval},
            headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return {"ok": False, "reason": f"HTTP_{resp.status_code}", "symbol": SYMBOL, "underlier_key": UNDERLIER_KEY}
        data = (resp.json() or {}).get("data") or {}
        entry = data.get(UNDERLIER_KEY) or data.get(UNDERLIER_KEY.replace("|", ":"))
        if not isinstance(entry, dict):
            return {"ok": False, "reason": "UNDERLIER_KEY_MISMATCH", "symbol": SYMBOL, "underlier_key": UNDERLIER_KEY}
        live_ohlc = entry.get("live_ohlc") or entry.get("ohlc") or {}
        return {
            "ok": True,
            "symbol": SYMBOL,
            "underlier_key": UNDERLIER_KEY,
            "interval": interval,
            "open": float(live_ohlc.get("open") or 0.0),
            "high": float(live_ohlc.get("high") or 0.0),
            "low": float(live_ohlc.get("low") or 0.0),
            "close": float(live_ohlc.get("close") or 0.0),
            "ltp": float(entry.get("last_price") or live_ohlc.get("close") or 0.0),
            "volume": float(live_ohlc.get("volume") or entry.get("volume") or 0.0),
            "timestamp": time.time(),
        }
    except Exception:
        return {"ok": False, "reason": "REQUEST_ERROR", "symbol": SYMBOL, "underlier_key": UNDERLIER_KEY}


def build_proposal(
    side: str,
    conv: float,
    ltp: float,
    spot: float,
    iv: float = 0.18,
    volume: float = 1.2,
    moneyness_bucket: str = "ATM",
    news_sentiment: str = "NEUTRAL",
    oi_bias: str = "NEUTRAL",
    sudden_news: bool = False,
    tf_trends: Optional[Dict[str, str]] = None,
    adx_10: float = 0.0,
    supertrend_dir: str = "",
    pdh: Optional[float] = None,
    pdl: Optional[float] = None,
    pwh: Optional[float] = None,
    pwl: Optional[float] = None,
    liquidity_low: Optional[float] = None,
    resistance_trendline: Optional[float] = None,
    support_trendline: Optional[float] = None,
    plan_b_signal: str = "",
    ohlc_snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    snap = ohlc_snapshot if isinstance(ohlc_snapshot, dict) else {}
    snap_ltp = float(snap.get("ltp") or 0.0)
    final_ltp = snap_ltp if snap_ltp > 0.0 else float(ltp or 0.0)
    final_spot = snap_ltp if snap_ltp > 0.0 else float(spot or 0.0)
    payload = {
        "symbol": SYMBOL,
        "underlier_key": UNDERLIER_KEY,
        "bot_role": BOT_ROLE,
        "lot_size": LOT_SIZE,
        "strike_step": STRIKE_STEP,
        "side": side,
        "conv": conv,
        "ltp": round(final_ltp, 2),
        "spot": round(final_spot, 2),
        "iv": iv,
        "volume": volume,
        "volume_ratio": volume,
        "moneyness_bucket": moneyness_bucket,
        "news_sentiment": news_sentiment,
        "sudden_news": sudden_news,
        "shock_event": sudden_news,
        "oi_bias": oi_bias,
        "long_run": sudden_news,
        "tf_trends": tf_trends or {},
        "adx_10": adx_10,
        "supertrend_dir": supertrend_dir,
        "pdh": pdh,
        "pdl": pdl,
        "pwh": pwh,
        "pwl": pwl,
        "liquidity_low": liquidity_low,
        "resistance_trendline": resistance_trendline,
        "support_trendline": support_trendline,
        "plan_b_signal": plan_b_signal,
        "ohlc_snapshot": snap,
        "timestamp": time.time(),
        "source": f"UPSTOX_V3_OHLC_{SYMBOL}",
    }
    return normalize_proposal(payload)


def save_own_state(proposal: Dict[str, Any]) -> None:
    BOT_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    BOT_STATE_PATH.write_text(json.dumps(proposal, indent=2), encoding="utf-8")


def _upsert_proposals_file(out_path: Path, proposal: Dict[str, Any]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    existing = []
    if out_path.exists():
        try:
            loaded = json.loads(out_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                existing = [x for x in loaded if isinstance(x, dict) and str(x.get("symbol") or "").upper() != SYMBOL]
        except Exception:
            existing = []
    existing.append(proposal)
    out_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--out", default=str(PROPOSALS_PATH))
    args, _ = parser.parse_known_args()
    out_path = Path(args.out)

    token = (os.getenv("UPSTOX_ACCESS_TOKEN") or "").strip()
    warmup = run_premarket_multitf_warmup(SYMBOL, UNDERLIER_KEY, token)
    ohlc = fetch_own_ohlc_chart(token, interval="1d")
    spot_val = float(ohlc.get("ltp") or warmup.get("spot") or 0.0)
    side = "PE" if str(warmup.get("supertrend_dir") or "").upper() == "BEAR" else "CE"
    prop = build_proposal(
        side=side,
        conv=72.0 if spot_val > 0.0 else 0.0,
        ltp=round(spot_val, 2),
        spot=spot_val,
        volume=float(warmup.get("volume_ratio") or 1.0),
        tf_trends=warmup.get("tf_trends") or {},
        adx_10=float(warmup.get("adx_10") or 0.0),
        supertrend_dir=str(warmup.get("supertrend_dir") or ""),
        pdh=warmup.get("pdh") if warmup.get("pdh") is not None else (ohlc.get("high") if ohlc.get("ok") else None),
        pdl=warmup.get("pdl") if warmup.get("pdl") is not None else (ohlc.get("low") if ohlc.get("ok") else None),
        pwh=warmup.get("pwh"),
        pwl=warmup.get("pwl"),
        liquidity_low=warmup.get("liquidity_low"),
        ohlc_snapshot=ohlc,
    )
    save_own_state(prop)
    _upsert_proposals_file(out_path, prop)
    print(json.dumps(prop))
