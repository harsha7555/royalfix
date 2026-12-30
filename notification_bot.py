from __future__ import annotations

import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests
from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger("ROYAL_NOTIFICATION_BOT")
IST = ZoneInfo("Asia/Kolkata")
CARD_DIR = Path(os.getenv("ROYAL_CARD_DIR", "/tmp/royal_notifications"))


def _load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _send_telegram_photo(img_path: str, caption: str) -> None:
    bot_token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    targets = list(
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
    if not bot_token or not targets:
        return
    url = f"https://api.telegram.org/bot{bot_token}/sendPhoto"
    for cid in targets:
        try:
            with open(img_path, "rb") as fh:
                resp = requests.post(
                    url,
                    data={"chat_id": cid, "caption": caption[:1024]},
                    files={"photo": fh},
                    timeout=25,
                )
            logger.info("TG sendPhoto HTTP %s", resp.status_code)
        except Exception as exc:
            logger.warning("TG sendPhoto failed: %s: %s", type(exc).__name__, exc)


def _frame(
    top_bar_text: str,
    pills: List[Tuple[str, Tuple[int, int, int], Tuple[int, int, int]]],
    title: str,
    subtitle: str,
    footer_right: str,
    accent: Tuple[int, int, int] = (34, 197, 94),
):
    CARD_DIR.mkdir(parents=True, exist_ok=True)
    w, h = 1408, 768
    img = Image.new("RGB", (w, h), (9, 14, 24))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, w, 6], fill=accent)

    pill_items = [("THE ROYAL BOT REDDY", (19, 32, 54), (148, 163, 184))] + pills
    f_p = _load_font(13, bold=True)
    widths = [draw.textbbox((0, 0), t, font=f_p)[2] + 26 for t, _, _ in pill_items]
    px = max(24, (w - (sum(widths) + 12 * (len(pill_items) - 1))) // 2)
    for (txt, bg, fg), bw in zip(pill_items, widths):
        draw.rounded_rectangle([px, 24, px + bw, 54], radius=8, fill=bg, outline=fg, width=1)
        draw.text((px + 13, 31), txt, fill=fg, font=f_p)
        px += bw + 12

    f_t = _load_font(34, bold=True)
    tb = draw.textbbox((0, 0), title, font=f_t)
    draw.text((max(32, (w - (tb[2] - tb[0])) // 2), 72), title, fill=(248, 250, 252), font=f_t)

    f_s = _load_font(16, bold=False)
    sb = draw.textbbox((0, 0), subtitle, font=f_s)
    draw.text((max(32, (w - (sb[2] - sb[0])) // 2), 114), subtitle, fill=(148, 163, 184), font=f_s)

    f_ft = _load_font(13, bold=False)
    draw.text((40, h - 34), "The Royal Bot Paper-Audit Engine  •  Monitored continuously", fill=(100, 116, 139), font=f_ft)
    rb = draw.textbbox((0, 0), footer_right, font=f_ft)
    draw.text((w - 40 - (rb[2] - rb[0]), h - 34), footer_right, fill=(100, 116, 139), font=f_ft)
    return img, draw, w, h


def send_good_morning_png(capital: float, max_trades: int, nse_status: str) -> str:
    now = datetime.now(IST)
    daily_loss_halt = capital * 0.50
    img, draw, w, h = _frame(
        "GOOD MORNING",
        [
            ("NSE LIVE PAPER AUDIT", (16, 42, 38), (52, 211, 153)),
            (f"{now.strftime('%Y-%m-%d %H:%M:%S IST')}", (19, 32, 54), (203, 213, 225)),
            (f"SESSION: {nse_status}", (16, 54, 42), (52, 211, 153)),
        ],
        "GOOD MORNING — SESSION COMMENCEMENT BRIEF",
        "Pre-Market Preparation, Multi-Timeframe Warm-Up & Capital Allocation",
        "Notification #01/05",
        accent=(34, 197, 94),
    )

    kpis = [
        ("SESSION CAPITAL", f"INR {capital:,.0f}", (56, 189, 248), (13, 35, 56)),
        ("MAX EXPOSURE (95%)", f"INR {capital * 0.95:,.0f}", (192, 132, 252), (38, 22, 62)),
        ("MAX TRADES / DAY", f"{max_trades} Trades", (251, 191, 36), (56, 40, 14)),
        ("DAILY LOSS HALT (50%)", f"-INR {daily_loss_halt:,.0f}", (248, 113, 113), (58, 20, 28)),
    ]
    bw, gap = 318, 24
    for i, (lbl, val, col, bg) in enumerate(kpis):
        x0 = 40 + i * (bw + gap)
        draw.rounded_rectangle([x0, 154, x0 + bw, 254], radius=12, fill=bg, outline=col, width=2)
        draw.text((x0 + 20, 170), lbl, fill=col, font=_load_font(13, bold=True))
        draw.text((x0 + 20, 202), val, fill=col if i == 3 else (248, 250, 252), font=_load_font(28, bold=True))

    out = str(CARD_DIR / "01_good_morning.png")
    img.save(out, format="PNG")
    _send_telegram_photo(out, f"Good Morning! Royal Bot ready ({now.strftime('%Y-%m-%d %H:%M:%S IST')}).")
    return out


def send_morning_news_pngs(news_items: List[Dict[str, Any]], chunk_size: int = 3) -> List[str]:
    if not news_items:
        return []
    now = datetime.now(IST)
    paths: List[str] = []
    total_pages = (len(news_items) + chunk_size - 1) // chunk_size
    for page in range(total_pages):
        chunk = news_items[page * chunk_size:(page + 1) * chunk_size]
        img, draw, w, h = _frame(
            "NEWS INTEL SCAN",
            [("NEWS INTEL SCAN", (58, 40, 14), (251, 191, 36)), (f"{now.strftime('%H:%M:%S IST')}", (19, 32, 54), (203, 213, 225))],
            "MORNING NEWS BRIEFING — NSE & MONEYCONTROL",
            "Filtered Main Events, Institutional Market Sentiments & Macro Alerts",
            f"Notification #02/05 (P{page + 1}/{total_pages})",
            accent=(245, 158, 11),
        )
        y = 158
        for it in chunk:
            draw.rounded_rectangle([40, y, w - 40, y + 162], radius=12, fill=(15, 34, 54), outline=(56, 189, 248), width=2)
            draw.text((62, y + 58), str(it.get("headline") or "")[:118], fill=(248, 250, 252), font=_load_font(21, bold=True))
            y += 182
        out = str(CARD_DIR / f"02_morning_news_p{page + 1}.png")
        img.save(out, format="PNG")
        paths.append(out)
        _send_telegram_photo(out, f"Morning News Brief (Page {page + 1}/{total_pages})")
    return paths


def send_bots_readiness_png(bot_statuses: List[Dict[str, Any]], capital: float) -> str:
    now = datetime.now(IST)
    img, draw, w, h = _frame(
        "BOT READINESS",
        [("ROYAL BOT MONITOR", (45, 24, 72), (192, 132, 252)), (f"CAP: INR {capital:,.0f}", (16, 54, 42), (52, 211, 153))],
        "ALL 4 SUB-BOTS READINESS & ALLOCATION CHECK",
        "Independent OH Chart Isolation, Warm-Up Verification & Margin Limits",
        "Notification #02B/05",
        accent=(168, 85, 247),
    )
    out = str(CARD_DIR / "03_bots_readiness.png")
    img.save(out, format="PNG")
    _send_telegram_photo(out, f"All 4 Bots Readiness Check ({now.strftime('%H:%M:%S IST')}) — Capital INR {capital:,.0f}.")
    return out


def send_trade_entry_png(trade: Dict[str, Any]) -> str:
    now = datetime.now(IST)
    sym = str(trade.get("symbol") or "-")
    side = str(trade.get("side") or "-")
    plan = str(trade.get("plan_name", "OPTION_A_A1"))
    img, draw, w, h = _frame(
        "TRADE EXECUTION",
        [("TRADE EXECUTION", (16, 54, 42), (52, 211, 153)), (now.strftime("%H:%M:%S IST"), (19, 32, 54), (203, 213, 225))],
        f"TRADE OPENED — {sym} {side} | {plan}",
        f"Order ID: {trade.get('order_id', '-')}  •  Plan: {plan}",
        "Notification #03/05",
        accent=(34, 197, 94) if side == "CE" else (248, 113, 113),
    )
    out = str(CARD_DIR / f"entry_{trade.get('order_id', int(time.time()))}.png")
    img.save(out, format="PNG")
    _send_telegram_photo(out, f"Trade OPENED [{plan}]: {sym} {trade.get('contract')} @ {trade.get('entry_ltp')} ({now.strftime('%H:%M:%S IST')})")
    return out


def send_trade_exit_png(trade: Dict[str, Any], candles: Optional[List[Dict[str, Any]]] = None) -> str:
    now = datetime.now(IST)
    net = float(trade.get("net_pnl", 0.0))
    plan = str(trade.get("plan_name", "OPTION_A_A1"))
    accent = (34, 197, 94) if net >= 0 else (248, 113, 113)
    img, draw, w, h = _frame(
        "TRADE CLOSED",
        [("TRADE CLOSED", (16, 54, 42) if net >= 0 else (58, 20, 28), accent), (f"NET P&L: INR {net:+,.2f}", (19, 32, 54), accent)],
        f"TRADE COMPLETED — {trade.get('contract', trade.get('symbol', '-'))} [{plan}]",
        f"Exit: {now.strftime('%H:%M:%S IST')} | Plan: {plan} | Reason: {trade.get('reason', 'Target Reached')}",
        "Notification #04/05",
        accent=accent,
    )
    out = str(CARD_DIR / f"exit_{trade.get('order_id', int(time.time()))}.png")
    img.save(out, format="PNG")
    _send_telegram_photo(out, f"Trade CLOSED [{plan}]: {trade.get('symbol')} | Net P&L: INR {net:+,.2f} ({now.strftime('%H:%M:%S IST')})")
    return out


def send_eod_summary_png(
    per_bot_counts: Dict[str, int],
    total_pnl: float,
    total_fees: float,
    total_trades: int,
    win_rate_pct: float = 0.0,
    ending_capital: float = 100000.0,
    per_bot_pnl: Optional[Dict[str, float]] = None,
    per_plan_summary: Optional[Dict[str, Dict[str, Any]]] = None,
) -> str:
    now = datetime.now(IST)
    accent = (34, 197, 94) if total_pnl >= 0 else (248, 113, 113)
    plan_txt = ""
    if per_plan_summary:
        plan_txt = " | Plans: " + ", ".join(
            f"{k}={v.get('count', 0)} ({float(v.get('pnl', 0.0)):+.2f})"
            for k, v in per_plan_summary.items()
        )
    img, draw, w, h = _frame(
        "END OF DAY REPORT",
        [("END OF DAY REPORT", (16, 54, 42) if total_pnl >= 0 else (58, 20, 28), accent), (now.strftime("%H:%M:%S IST"), (19, 32, 54), (203, 213, 225))],
        "END OF DAY PERFORMANCE REPORT — SUMMARY",
        f"Total Trades: {total_trades}/15 | Win Rate: {win_rate_pct:.1f}% | Fees: INR {total_fees:,.2f}{plan_txt}",
        "Notification #05/05",
        accent=accent,
    )
    out = str(CARD_DIR / "99_eod_summary.png")
    img.save(out, format="PNG")
    _send_telegram_photo(out, f"EOD Summary ({now.strftime('%Y-%m-%d %H:%M:%S IST')}): {total_trades} trades, Final P&L INR {total_pnl:+,.2f}{plan_txt}")
    return out
