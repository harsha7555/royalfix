from __future__ import annotations

import os
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

IST = timezone(timedelta(hours=5, minutes=30))

INDEX_META: Dict[str, Tuple[str, Tuple[int, int, int]]] = {
    "NIFTY": ("NF", (37, 99, 235)),
    "BANKNIFTY": ("BN", (124, 58, 237)),
    "MIDCPNIFTY": ("MC", (13, 148, 136)),
    "SENSEX": ("SX", (217, 119, 6)),
}


def _now_ist_str(ts: Optional[str] = None) -> str:
    if ts:
        s = str(ts).strip()
        if "IST" in s:
            return s
        return f"{s} IST"
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")


def _hhmmss_ist(ts: Optional[str] = None) -> str:
    if not ts:
        return datetime.now(IST).strftime("%H:%M:%S IST")
    s = str(ts).strip()
    parts = s.replace(" IST", "").split(" ")
    t = parts[-1] if parts else s
    if len(t) == 5:
        t = f"{t}:00"
    return f"{t} IST"


def _load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "C:\\Windows\\Fonts\\arialbd.ttf",
            "C:\\Windows\\Fonts\\segoeui.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "C:\\Windows\\Fonts\\arial.ttf",
            "C:\\Windows\\Fonts\\segoeui.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_w: int) -> str:
    if max_w <= 20:
        return ""
    bbox = draw.textbbox((0, 0), text, font=font)
    if (bbox[2] - bbox[0]) <= max_w:
        return text
    ell = "..."
    ell_w = draw.textbbox((0, 0), ell, font=font)[2]
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        w = draw.textbbox((0, 0), text[:mid], font=font)[2]
        if w + ell_w <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ell


def _draw_rounded_box(
    draw: ImageDraw.ImageDraw,
    xy: Tuple[int, int, int, int],
    radius: int,
    fill: Tuple[int, int, int],
    outline: Optional[Tuple[int, int, int]] = None,
    width: int = 1,
) -> None:
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


def _draw_metric_tile(
    draw: ImageDraw.ImageDraw,
    xy: Tuple[int, int, int, int],
    label: str,
    value: str,
    accent: Tuple[int, int, int] = (226, 232, 240),
) -> None:
    x0, y0, x1, y1 = xy
    _draw_rounded_box(draw, xy, radius=10, fill=(17, 24, 39), outline=(38, 50, 72), width=1)
    f_lbl = _load_font(12, bold=True)
    f_val = _load_font(20, bold=True)
    draw.text((x0 + 16, y0 + 12), _fit_text(draw, label.upper(), f_lbl, (x1 - x0) - 32), fill=(148, 163, 184), font=f_lbl)
    draw.text((x0 + 16, y0 + 38), _fit_text(draw, value, f_val, (x1 - x0) - 32), fill=accent, font=f_val)


def render_trade_card_png(
    card: Dict[str, Any],
    out_path: str,
    kind: str = "ENTRY",
) -> str:
    W, H = 1200, 560
    is_exit = kind.upper() in ("EXIT", "SQUARED_OFF", "CLOSED")
    accent = (239, 68, 68) if is_exit else (16, 185, 129)
    badge_bg = (153, 27, 27) if is_exit else (5, 150, 105)

    img = Image.new("RGB", (W, H), (10, 15, 26))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, W, 8), fill=accent)

    symbol = str(card.get("symbol", "NIFTY")).upper()
    code, chip_color = INDEX_META.get(symbol, (symbol[:2], (59, 130, 246)))
    trades_used = card.get("trades_used", 0)
    max_trades = card.get("max_trades", 15)
    side = str(card.get("side", "CE")).upper()
    badge_txt = f"{side} CLOSED" if is_exit else f"BUY {side} {trades_used}/{max_trades}"

    f_badge = _load_font(15, bold=True)
    f_chip = _load_font(15, bold=True)
    f_ts = _load_font(14, bold=True)
    f_title = _load_font(30, bold=True)
    f_price = _load_font(32, bold=True)
    f_sub = _load_font(15, bold=False)

    bw = draw.textbbox((0, 0), badge_txt, font=f_badge)[2] + 28
    _draw_rounded_box(draw, (32, 26, 32 + bw, 64), radius=10, fill=badge_bg)
    draw.text((46, 36), badge_txt, fill=(255, 255, 255), font=f_badge)

    cx = 48 + bw
    draw.ellipse((cx, 25, cx + 40, 65), fill=chip_color)
    cw = draw.textbbox((0, 0), code, font=f_chip)[2]
    draw.text((cx + (40 - cw) / 2, 36), code, fill=(255, 255, 255), font=f_chip)

    ts_full = _now_ist_str(card.get("timestamp_ist") or card.get("close_time_ist") or card.get("entry_time_ist"))
    tw = draw.textbbox((0, 0), ts_full, font=f_ts)[2] + 24
    _draw_rounded_box(draw, (W - 32 - tw, 26, W - 32, 64), radius=10, fill=(17, 24, 39), outline=(51, 65, 85), width=1)
    draw.text((W - 20 - tw, 37), ts_full, fill=(226, 232, 240), font=f_ts)

    contract = str(card.get("contract") or f"{symbol} {side}")
    if is_exit:
        title = f"CLOSED {contract}"
        pnl = float(card.get("net_pnl", 0.0))
        pnl_color = (52, 211, 153) if pnl >= 0 else (248, 113, 113)
        headline = f"INR {pnl:+,.2f}"
        plan_name = str(card.get("plan_name", "OPTION_A_A1"))
        reason = str(card.get("reason", "EOD_OR_HOLIDAY"))
        sub_left = f"{plan_name} | {reason}"
        sub_right = f"Closed @ {_hhmmss_ist(card.get('close_time_ist'))}"
    else:
        title = f"TAKEN: {contract}"
        prem = float(card.get("entry_ltp", card.get("premium", 0.0)))
        headline = f"INR {prem:,.2f}"
        pnl_color = (52, 211, 153)
        plan_name = str(card.get("plan_name", "OPTION_A_A1"))
        role = str(card.get("bot_role", "INTRADAY"))
        sub_left = f"OPTIONS BUY {side} | {plan_name} ({role})"
        sub_right = f"Taken @ {_hhmmss_ist(card.get('entry_time_ist'))}"

    hw = draw.textbbox((0, 0), headline, font=f_price)[2]
    draw.text((W - 32 - hw, 86), headline, fill=pnl_color, font=f_price)
    draw.text((32, 88), _fit_text(draw, title, f_title, W - 80 - hw), fill=(248, 250, 252), font=f_title)

    sr_w = draw.textbbox((0, 0), sub_right, font=f_ts)[2]
    draw.text((W - 32 - sr_w, 130), sub_right, fill=(148, 163, 184), font=f_ts)
    draw.text((32, 129), _fit_text(draw, sub_left, f_sub, W - 76 - sr_w), fill=(148, 163, 184), font=f_sub)

    grid_top = 172
    gap_x, gap_y = 18, 16
    col_w = (W - 64 - 2 * gap_x) // 3
    row_h = 108

    if is_exit:
        tiles = [
            ("INDEX / CONTRACT", f"{symbol} {side}", (248, 250, 252)),
            ("ENTRY TIME (IST)", _hhmmss_ist(card.get("entry_time_ist")), (226, 232, 240)),
            ("CLOSE TIME (IST)", _hhmmss_ist(card.get("close_time_ist")), (226, 232, 240)),
            ("HOLD DURATION", str(card.get("hold_duration", "00m 00s")), (226, 232, 240)),
            ("ENTRY PREM", f"INR {float(card.get('entry_ltp', 0.0)):,.2f}", (226, 232, 240)),
            ("EXIT PREM", f"INR {float(card.get('exit_ltp', 0.0)):,.2f}", (226, 232, 240)),
            ("FEES + GST", f"INR {float(card.get('fees', 0.0)):,.2f}", (251, 191, 36)),
            ("NET PNL", f"INR {float(card.get('net_pnl', 0.0)):+,.2f}", pnl_color),
            ("CASH BALANCE", f"INR {float(card.get('cash_after', 0.0)):,.2f}", (226, 232, 240)),
        ]
    else:
        sl = float(card.get("sl_prem", 0.0))
        tp = float(card.get("tp_prem", 0.0))
        qty = int(card.get("qty", 0))
        lots = card.get("lots", "")
        qty_str = f"{qty} ({lots}L)" if lots != "" else str(qty)
        cost_fee = float(card.get("notional", 0.0)) + float(card.get("fee", 0.0))
        tiles = [
            ("INDEX / CONTRACT", f"{symbol} {side}", (248, 250, 252)),
            ("TRADE TYPE", f"OPTIONS BUY {side}", (226, 232, 240)),
            ("ENTRY TIME (IST)", _hhmmss_ist(card.get("entry_time_ist")), (226, 232, 240)),
            ("PREMIUM PRICE", f"INR {float(card.get('entry_ltp', 0.0)):,.2f}", (52, 211, 153)),
            ("QUANTITY", qty_str, (226, 232, 240)),
            ("SL / TP PREM", f"{sl:,.2f} / {tp:,.2f}", (226, 232, 240)),
            ("COST + FEE+GST", f"INR {cost_fee:,.2f}", (251, 191, 36)),
            ("TRADES USED", f"{trades_used} / {max_trades}", (226, 232, 240)),
            ("CASH LEFT", f"INR {float(card.get('cash_after', 0.0)):,.2f}", (226, 232, 240)),
        ]

    for idx, (lbl, val, col) in enumerate(tiles):
        r, c = divmod(idx, 3)
        x0 = 32 + c * (col_w + gap_x)
        y0 = grid_top + r * (row_h + gap_y)
        _draw_metric_tile(draw, (x0, y0, x0 + col_w, y0 + row_h), lbl, val, col)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    img.save(out_path, format="PNG")
    return out_path


def render_eod_audit_card_png(
    summary: Dict[str, Any],
    executions: List[Dict[str, Any]],
    out_path: str,
) -> str:
    rows = executions[-6:] if executions else []
    W = 1360
    H = 320 + max(1, len(rows)) * 46 + 110

    img = Image.new("RGB", (W, H), (10, 15, 26))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, W, 8), fill=(59, 130, 246))

    f_h1 = _load_font(28, bold=True)
    f_sub = _load_font(15, bold=False)
    f_row = _load_font(15, bold=False)
    f_tag = _load_font(14, bold=True)

    draw.text((32, 26), "ROYAL TRADE BOT — LIVE PAPER EOD AUDIT", fill=(248, 250, 252), font=f_h1)
    meta = (
        f"Mode={summary.get('mode', 'PAPER')} | Stage=EOD | "
        f"Cash=INR {float(summary.get('cash', 0.0)):,.2f} | "
        f"Trades={summary.get('trades', 0)}/{summary.get('max_trades', 15)} | "
        f"Charges=INR {float(summary.get('total_charges', 0.0)):,.2f} | "
        f"{_now_ist_str(summary.get('timestamp_ist'))}"
    )
    draw.text((32, 66), _fit_text(draw, meta, f_sub, W - 64), fill=(148, 163, 184), font=f_sub)

    kpis = [
        ("CAPITAL", f"INR {float(summary.get('capital', 100000)):,.0f}", (248, 250, 252)),
        ("NET PNL", f"INR {float(summary.get('net_pnl', 0.0)):+,.2f}", (52, 211, 153) if float(summary.get("net_pnl", 0.0)) >= 0 else (248, 113, 113)),
        ("TRADES", f"{summary.get('trades', 0)}/{summary.get('max_trades', 15)}", (226, 232, 240)),
        ("LOSS HALT", f"-INR {float(summary.get('loss_halt', 50000)):,.0f}", (251, 191, 36)),
    ]
    kw = (W - 64 - 3 * 16) // 4
    for i, (k, v, c) in enumerate(kpis):
        x0 = 32 + i * (kw + 16)
        _draw_metric_tile(draw, (x0, 106, x0 + kw, 192), k, v, c)

    by_plan = summary.get("by_plan") or {}
    plan_line = "Plans: " + (
        " | ".join(f"{k}: {v.get('count', 0)} trades (PnL {v.get('pnl', 0.0):+.2f})" for k, v in by_plan.items())
        if by_plan
        else "No trades recorded"
    )
    _draw_rounded_box(draw, (32, 210, W - 32, 252), radius=8, fill=(17, 24, 39), outline=(38, 50, 72), width=1)
    draw.text((46, 223), _fit_text(draw, plan_line, f_tag, W - 92), fill=(125, 211, 252), font=f_tag)

    box_y0 = 270
    box_y1 = H - 84
    _draw_rounded_box(draw, (32, box_y0, W - 32, box_y1), radius=10, fill=(17, 24, 39), outline=(38, 50, 72), width=1)
    draw.text((50, box_y0 + 14), "RECENT EXECUTIONS (WITH PLAN ATTRIBUTION)", fill=(148, 163, 184), font=f_tag)

    y = box_y0 + 46
    for ex in rows:
        status = str(ex.get("status", "PAPER_EXEC"))
        plan = str(ex.get("plan_name", "OPTION_A_A1"))
        detail = str(ex.get("summary", ""))
        col = (52, 211, 153) if "EXEC" in status else (248, 113, 113)
        line = f"[{status}] [{plan}] {detail}"
        draw.text((50, y), _fit_text(draw, line, f_row, W - 100), fill=col, font=f_row)
        y += 40

    chg = summary.get("charges_breakdown") or {}
    chg_line = (
        f"EOD CHARGES SUMMARY | Brok={float(chg.get('brokerage', 0.0)):.2f} | "
        f"STT={float(chg.get('stt', 0.0)):.2f} | Exch={float(chg.get('exchange', 0.0)):.2f} | "
        f"Stamp={float(chg.get('stamp', 0.0)):.2f} | SEBI={float(chg.get('sebi', 0.0)):.2f} | "
        f"GST={float(chg.get('gst', 0.0)):.2f} | Total={float(summary.get('total_charges', 0.0)):.2f}"
    )
    _draw_rounded_box(draw, (32, H - 68, W - 32, H - 24), radius=8, fill=(30, 41, 59), outline=(71, 85, 105), width=1)
    draw.text((46, H - 55), _fit_text(draw, chg_line, f_tag, W - 92), fill=(253, 224, 71), font=f_tag)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    img.save(out_path, format="PNG")
    return out_path
```[span_0](start_span)[span_0](end_span)

### 2. `producer_ltp_patch.py`
```python
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Iterable, List, Optional


def mirror_ohlc_ltp_to_proposal(proposal: Dict[str, Any], ohlc_snapshot: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Mirror ohlc_snapshot.ltp/close onto proposal['ltp'] and proposal['spot'] so logs are non-zero."""
    snap = ohlc_snapshot or {}
    raw_ltp = snap.get("ltp")
    if raw_ltp is None or float(raw_ltp or 0.0) <= 0.0:
        raw_ltp = snap.get("close") or proposal.get("spot") or 0.0
    ltp_val = round(float(raw_ltp or 0.0), 2)
    if ltp_val > 0.0:
        proposal["ltp"] = ltp_val
        proposal["spot"] = ltp_val
    return proposal


def prefer_near_expiry(expiries: Iterable[str], ref_date: Optional[date] = None, max_dte: int = 45) -> List[str]:
    """Sort expiries nearest-first and prefer contracts within max_dte before far-dated leaps."""
    today = ref_date or date.today()
    parsed: List[tuple[int, str]] = []
    for exp in expiries:
        try:
            d = date.fromisoformat(str(exp)[:10])
            dte = (d - today).days
            if dte >= 0:
                parsed.append((dte, str(exp)[:10]))
        except Exception:
            continue
    parsed.sort(key=lambda x: x[0])
    near = [e for dte, e in parsed if dte <= max_dte]
    return near if near else [e for _, e in parsed]
```[span_1](start_span)[span_1](end_span)

### 3. `bot_v3_patch.py`
```python
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple
import requests

UPSTOX_V3_LTP_URL = "https://api.upstox.com/v3/market-quote/ltp"
UPSTOX_V3_OHLC_URL = "https://api.upstox.com/v3/market-quote/ohlc"


def _is_valid_ltp(val: Any, ref: Optional[float] = None) -> bool:
    try:
        x = float(val)
    except Exception:
        return False
    if x <= 0.0:
        return False
    if ref is not None and ref > 0.0 and x > ref * 2.5:
        return False
    return True


def fetch_option_quote_v3(
    instrument_key: str,
    token: str,
    logger: logging.Logger,
    ref_ltp: Optional[float] = None,
    timeout: int = 6,
) -> Tuple[Optional[float], int, str]:
    """Return (ltp, volume, source) using exact instrument_token match + cp/prev_ohlc fallbacks."""
    if not token or not instrument_key:
        logger.warning("LTP_MISS %s (missing token or instrument_key)", instrument_key)
        return None, 0, "MISSING"

    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}

    # 1) Upstox V3 LTP
    try:
        resp = requests.get(
            UPSTOX_V3_LTP_URL,
            params={"instrument_key": instrument_key},
            headers=headers,
            timeout=timeout,
        )
        if resp.status_code == 200:
            data = (resp.json() or {}).get("data") or {}
            if isinstance(data, dict):
                entries = [v for v in data.values() if isinstance(v, dict)]
                exact = [e for e in entries if e.get("instrument_token") == instrument_key]
                for entry in (exact or entries):
                    vol = int(float(entry.get("volume") or 0))
                    for cand in (entry.get("last_price"), entry.get("cp")):
                        if _is_valid_ltp(cand, ref=ref_ltp):
                            ltp = round(float(cand), 2)
                            src = "V3_LTP_EXACT" if exact else "V3_LTP_KEY"
                            logger.info("OPT_QUOTE %s ltp=%.2f vol=%d src=%s", instrument_key, ltp, vol, src)
                            return ltp, vol, src
        else:
            logger.warning("V3 LTP HTTP %s for %s: %s", resp.status_code, instrument_key, resp.text[:120])
    except Exception as exc:
        logger.warning("V3 LTP err for %s: %s", instrument_key, exc)

    # 2) Upstox V3 OHLC fallback
    try:
        resp = requests.get(
            UPSTOX_V3_OHLC_URL,
            params={"instrument_key": instrument_key, "interval": "1d"},
            headers=headers,
            timeout=timeout,
        )
        if resp.status_code == 200:
            data = (resp.json() or {}).get("data") or {}
            if isinstance(data, dict):
                entries = [v for v in data.values() if isinstance(v, dict)]
                exact = [e for e in entries if e.get("instrument_token") == instrument_key]
                for entry in (exact or entries):
                    live_ohlc = entry.get("live_ohlc") if isinstance(entry.get("live_ohlc"), dict) else {}
                    prev_ohlc = entry.get("prev_ohlc") if isinstance(entry.get("prev_ohlc"), dict) else {}
                    ohlc = entry.get("ohlc") if isinstance(entry.get("ohlc"), dict) else {}
                    vol = int(float(entry.get("volume") or live_ohlc.get("volume") or 0))
                    for cand in (
                        entry.get("last_price"),
                        live_ohlc.get("close"),
                        prev_ohlc.get("close"),
                        ohlc.get("close"),
                    ):
                        if _is_valid_ltp(cand, ref=ref_ltp):
                            ltp = round(float(cand), 2)
                            src = "V3_OHLC_EXACT" if exact else "V3_OHLC_KEY"
                            logger.info("OPT_QUOTE %s ltp=%.2f vol=%d src=%s", instrument_key, ltp, vol, src)
                            return ltp, vol, src
        else:
            logger.warning("V3 OHLC HTTP %s for %s: %s", resp.status_code, instrument_key, resp.text[:120])
    except Exception as exc:
        logger.warning("V3 OHLC err for %s: %s", instrument_key, exc)

    logger.warning("LTP_MISS %s (both V3 LTP & OHLC returned no valid price)", instrument_key)
    return None, 0, "MISS"


def build_eod_plan_summary(executions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Aggregate trade counts and net P&L by plan_name (Plan A, OPTION_A_A1, Plan B, PLAN_C_SHOCK)."""
    by_plan: Dict[str, Dict[str, Any]] = {}
    for ex in executions:
        plan = str(ex.get("plan_name") or "OPTION_A_A1")
        bucket = by_plan.setdefault(plan, {"count": 0, "pnl": 0.0, "fees": 0.0})
        if str(ex.get("status", "")).upper() in ("PAPER_EXEC", "SQUARED_OFF", "CLOSED"):
            bucket["count"] += 1
        bucket["pnl"] = round(bucket["pnl"] + float(ex.get("net_pnl", 0.0)), 2)
        bucket["fees"] = round(bucket["fees"] + float(ex.get("fees", ex.get("fee", 0.0))), 2)
    return by_plan
```[span_2](start_span)[span_2](end_span)

### Older fixes check & summary of what I did
* **Option-contract LTP, fallbacks, & logging:** Fixed via `fetch_option_quote_v3` (exact `instrument_token` match, `cp`/`prev_ohlc.close` fallback, contract `volume`, `OPT_QUOTE`/`LTP_MISS` logs)[span_3](start_span)[span_3](end_span).
* **4 producers `ltp: 0.0` & far-dated expiries:** Fixed via `mirror_ohlc_ltp_to_proposal` and `prefer_near_expiry`[span_4](start_span)[span_4](end_span).
* **EOD plan attribution & Indian PNG cards (`HH:MM:SS IST`, no clipping):** Fixed via `build_eod_plan_summary` and `royal_audit_card.py` (`NF`/`BN`/`MC`/`SX` chips, `BUY CE/PE` & `CLOSED` cards, ellipsis fitting, single top bar)[span_5](start_span)[span_5](end_span)[span_6](start_span)[span_6](end_span).
* **Removed `.env` file & kept GitHub-side limits:** Dropped `royal_config_env.example` from the final deliverable; set `ROYAL_MAX_EXPOSURE_PCT=95`, `ROYAL_PER_INDEX_MAX_PCT=35`, and `ROYAL_MAX_EXPIRY_DTE=45` directly in `.github/workflows/royal_trade.yml` `env:`.
