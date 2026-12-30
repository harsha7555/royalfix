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
        return s if "IST" in s else f"{s} IST"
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
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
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
    if draw.textbbox((0, 0), text, font=font)[2] <= max_w:
        return text
    ell = "..."
    ell_w = draw.textbbox((0, 0), ell, font=font)[2]
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textbbox((0, 0), text[:mid], font=font)[2] + ell_w <= max_w:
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


def render_trade_card_png(card: Dict[str, Any], out_path: str, kind: str = "ENTRY") -> str:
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
        sub_left = f"{card.get('plan_name', 'OPTION_A_A1')} | {card.get('reason', 'EOD_OR_HOLIDAY')}"
        sub_right = f"Closed @ {_hhmmss_ist(card.get('close_time_ist'))}"
    else:
        title = f"TAKEN: {contract}"
        prem = float(card.get("entry_ltp", card.get("premium", 0.0)))
        headline = f"INR {prem:,.2f}"
        pnl_color = (52, 211, 153)
        sub_left = f"OPTIONS BUY {side} | {card.get('plan_name', 'OPTION_A_A1')} ({card.get('bot_role', 'INTRADAY')})"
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


def render_audit_card(out_path: str, payload: Dict[str, Any]) -> str:
    """Backward-compatible wrapper called by bot.py for audit/EOD/morning cards."""
    executions = payload.get("executions") or []
    rows = executions[-8:] if executions else []
    W = 1360
    H = 300 + max(1, len(rows)) * 44 + 70

    img = Image.new("RGB", (W, H), (10, 15, 26))
    draw = ImageDraw.Draw(img)
    pnl = float(payload.get("pnl", 0.0))
    accent = (16, 185, 129) if pnl >= 0 else (239, 68, 68)
    draw.rectangle((0, 0, W, 8), fill=accent)

    f_h1 = _load_font(28, bold=True)
    f_sub = _load_font(15, bold=False)
    f_row = _load_font(15, bold=False)
    f_tag = _load_font(14, bold=True)

    title = str(payload.get("title") or "ROYAL BOT REDDY — LIVE PAPER AUDIT")
    subtitle = str(payload.get("subtitle") or "")
    ts_str = _now_ist_str(payload.get("timestamp_ist"))

    draw.text((32, 26), _fit_text(draw, title, f_h1, W - 360), fill=(248, 250, 252), font=f_h1)
    tw = draw.textbbox((0, 0), ts_str, font=f_tag)[2] + 24
    _draw_rounded_box(draw, (W - 32 - tw, 26, W - 32, 64), radius=10, fill=(17, 24, 39), outline=(51, 65, 85), width=1)
    draw.text((W - 20 - tw, 37), ts_str, fill=(226, 232, 240), font=f_tag)

    draw.text((32, 68), _fit_text(draw, subtitle, f_sub, W - 64), fill=(148, 163, 184), font=f_sub)

    kpis = [
        ("CAPITAL", f"INR {float(payload.get('capital', 100000)):,.0f}", (248, 250, 252)),
        ("NET PNL", f"INR {pnl:+,.2f}", (52, 211, 153) if pnl >= 0 else (248, 113, 113)),
        ("TRADES", str(payload.get("trades", "0/15")), (226, 232, 240)),
        ("LOSS HALT", f"-INR {float(payload.get('loss_halt_limit', 50000)):,.0f}", (251, 191, 36)),
    ]
    kw = (W - 64 - 3 * 16) // 4
    for i, (k, v, c) in enumerate(kpis):
        x0 = 32 + i * (kw + 16)
        _draw_metric_tile(draw, (x0, 106, x0 + kw, 192), k, v, c)

    box_y0 = 212
    box_y1 = H - 36
    _draw_rounded_box(draw, (32, box_y0, W - 32, box_y1), radius=10, fill=(17, 24, 39), outline=(38, 50, 72), width=1)
    draw.text((50, box_y0 + 14), "EXECUTIONS & EOD SUMMARY", fill=(148, 163, 184), font=f_tag)

    y = box_y0 + 46
    for ex in rows:
        sym = str(ex.get("symbol", ""))
        side = str(ex.get("side", ""))
        status = str(ex.get("status", ""))
        plan = str(ex.get("plan_name", ""))
        detail = str(ex.get("detail", ""))
        plan_tag = f"[{plan}] " if plan else ""
        line = f"{sym} {side} [{status}] {plan_tag}{detail}".strip()
        col = (253, 224, 71) if status == "SUMMARY" else ((52, 211, 153) if "EXEC" in status else (248, 113, 113))
        draw.text((50, y), _fit_text(draw, line, f_row, W - 100), fill=col, font=f_row)
        y += 38

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    img.save(out_path, format="PNG")
    return out_path
