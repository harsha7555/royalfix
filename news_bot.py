from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
from xml.etree import ElementTree

import requests

logger = logging.getLogger("ROYAL_NEWS_BOT")

NEWS_FEED_PATH = Path(os.getenv("ROYAL_NEWS_FEED_PATH", "/tmp/royal_news_feed.json"))
ROYAL_INBOX_PATH = Path(os.getenv("ROYAL_NEWS_INBOX_PATH", "/tmp/royal_news_inbox.json"))
SUBBOT_NEWS_DIR = Path(os.getenv("ROYAL_SUBBOT_NEWS_DIR", "/tmp"))

MONEYCONTROL_RSS_URL = os.getenv(
    "ROYAL_MONEYCONTROL_RSS_URL",
    "https://www.moneycontrol.com/rss/MCtopnews.xml",
)
NSE_ANNOUNCEMENTS_URL = os.getenv(
    "ROYAL_NSE_ANNOUNCEMENTS_URL",
    "https://www.nseindia.com/api/corporate-announcements?index=equities",
)

ALL_SYMBOLS = ("NIFTY", "BANKNIFTY", "MIDCPNIFTY", "SENSEX")

SHOCK_KEYWORDS = (
    "circuit", "halt", "rbi", "repo rate", "inflation", "war", "geopolitical",
    "sanction", "crash", "emergency", "sebi ban", "f&o ban", "downgrade",
    "tariff", "default", "fii selling", "fii dumping", "fii outflow",
    "bulk deal", "block deal", "gap up", "gap down", "fed", "us market",
    "nasdaq", "dow jones", "crude oil", "global selloff", "global rally",
)
NEGATIVE_KEYWORDS = (
    "dump", "dumping", "selling", "outflow", "crash", "halt", "ban",
    "downgrade", "war", "tariff", "inflation", "loss", "slump", "weak",
    "selloff", "panic", "cut", "default",
)
POSITIVE_KEYWORDS = (
    "surge", "rally", "upgrade", "rate cut", "inflow", "buyback", "record high",
    "stimulus", "beat", "strong", "breakout", "gain", "bullish", "boom",
)


@dataclass
class FilteredNewsItem:
    source: str
    headline: str
    sentiment: str
    alert_level: str
    is_shock: bool
    is_global: bool
    fii_dumping: bool
    relevant_symbols: List[str]
    conviction_boost: float
    timestamp: float


def _detect_symbols(text: str) -> List[str]:
    u = text.upper()
    found: List[str] = []
    if "BANK NIFTY" in u or "BANKNIFTY" in u:
        found.append("BANKNIFTY")
    if "MIDCP" in u or "MIDCAP" in u:
        found.append("MIDCPNIFTY")
    if "SENSEX" in u or "BSE" in u:
        found.append("SENSEX")
    if "NIFTY" in u or "NSE" in u:
        found.append("NIFTY")
    if not found or any(k in u for k in ("FED", "US ", "GLOBAL", "WAR", "RBI", "CRUDE", "FII", "FPI", "SENSEX & NIFTY")):
        return list(ALL_SYMBOLS)
    return list(dict.fromkeys(found))


def classify_news_item(
    source: str,
    headline: str,
    fii_net_crore: Optional[float] = None,
    now_ts: Optional[float] = None,
) -> Optional[FilteredNewsItem]:
    ts = time.time() if now_ts is None else now_ts
    clean = re.sub(r"\s+", " ", headline).strip()
    if not clean:
        return None
    low = clean.lower()

    fii_dumping = False
    if fii_net_crore is not None and float(fii_net_crore) <= -1500.0:
        fii_dumping = True
    if any(k in low for k in ("fii dumping", "fii selling", "fii outflow", "foreign investors sell", "fpi selling")):
        fii_dumping = True

    is_global = any(k in low for k in ("fed", "us market", "nasdaq", "dow jones", "crude oil", "war", "geopolitical", "tariff", "global"))
    has_shock_kw = any(k in low for k in SHOCK_KEYWORDS)
    neg_hits = sum(1 for k in NEGATIVE_KEYWORDS if k in low)
    pos_hits = sum(1 for k in POSITIVE_KEYWORDS if k in low)

    if not (fii_dumping or has_shock_kw or is_global):
        return None

    if fii_dumping or neg_hits >= pos_hits:
        sentiment = "NEGATIVE"
        alert_level = "RED_CAUTION"
    else:
        sentiment = "POSITIVE"
        alert_level = "GREEN_BUY"

    boost = 18.0 if fii_dumping else 12.0

    return FilteredNewsItem(
        source=source.upper(),
        headline=clean[:240],
        sentiment=sentiment,
        alert_level=alert_level,
        is_shock=True,
        is_global=is_global,
        fii_dumping=fii_dumping,
        relevant_symbols=_detect_symbols(clean),
        conviction_boost=boost,
        timestamp=ts,
    )


def fetch_moneycontrol_rss(timeout: int = 8) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    try:
        resp = requests.get(MONEYCONTROL_RSS_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=timeout)
        if resp.status_code != 200:
            logger.warning("Moneycontrol RSS HTTP %s", resp.status_code)
            return items
        root = ElementTree.fromstring(resp.text)
        for node in root.findall(".//item")[:30]:
            title = (node.findtext("title") or "").strip()
            parsed = classify_news_item("MONEYCONTROL", title)
            if parsed:
                items.append(asdict(parsed))
    except Exception as exc:
        logger.warning("Moneycontrol RSS fetch failed: %s: %s", type(exc).__name__, exc)
    return items


def fetch_nse_announcements(timeout: int = 8) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    try:
        headers = {
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json,text/plain,*/*",
            "Referer": "https://www.nseindia.com/",
        }
        resp = requests.get(NSE_ANNOUNCEMENTS_URL, headers=headers, timeout=timeout)
        if resp.status_code != 200:
            logger.warning("NSE announcements HTTP %s", resp.status_code)
            return items
        data = resp.json() if resp.text.strip().startswith(("[", "{")) else []
        rows = data if isinstance(data, list) else (data.get("data") or [])
        for row in rows[:30]:
            if not isinstance(row, dict):
                continue
            headline = str(row.get("desc") or row.get("subject") or row.get("sm_name") or "").strip()
            parsed = classify_news_item("NSE", headline)
            if parsed:
                items.append(asdict(parsed))
    except Exception as exc:
        logger.warning("NSE announcements fetch failed: %s: %s", type(exc).__name__, exc)
    return items


def build_filtered_feed(
    manual_items: Optional[List[Dict[str, Any]]] = None,
    fii_net_crore: Optional[float] = None,
    fii_consecutive_dump_days: int = 0,
) -> Dict[str, Any]:
    now_ts = time.time()
    collected: List[Dict[str, Any]] = []
    collected.extend(fetch_moneycontrol_rss())
    collected.extend(fetch_nse_announcements())

    for m in (manual_items or []):
        if not isinstance(m, dict):
            continue
        parsed = classify_news_item(
            str(m.get("source") or "MANUAL"),
            str(m.get("headline") or ""),
            fii_net_crore=m.get("fii_net_crore", fii_net_crore),
            now_ts=float(m.get("timestamp") or now_ts),
        )
        if parsed:
            collected.append(asdict(parsed))

    continuous_fii_dump = bool(fii_consecutive_dump_days >= 2)
    if continuous_fii_dump or (fii_net_crore is not None and float(fii_net_crore) <= -2000.0):
        collected.append(
            asdict(
                FilteredNewsItem(
                    source="FII_FLOW",
                    headline=f"Continuous FII dumping (streak={fii_consecutive_dump_days}d, net={fii_net_crore})",
                    sentiment="NEGATIVE",
                    alert_level="RED_CAUTION",
                    is_shock=True,
                    is_global=True,
                    fii_dumping=True,
                    relevant_symbols=list(ALL_SYMBOLS),
                    conviction_boost=18.0,
                    timestamp=now_ts,
                )
            )
        )

    # Guard against overwriting an existing valid inbox with an empty result on transient failures
    if not collected and ROYAL_INBOX_PATH.exists():
        try:
            existing = json.loads(ROYAL_INBOX_PATH.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and existing.get("items"):
                logger.warning("News fetch returned empty; keeping previous inbox items.")
                return existing
        except Exception:
            pass

    payload = {
        "updated_at": now_ts,
        "sources": ["NSE", "MONEYCONTROL"],
        "fii_net_crore": fii_net_crore,
        "fii_consecutive_dump_days": int(fii_consecutive_dump_days),
        "continuous_fii_dump": continuous_fii_dump,
        "items": collected[-60:],
    }
    NEWS_FEED_PATH.parent.mkdir(parents=True, exist_ok=True)
    NEWS_FEED_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    ROYAL_INBOX_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def circulate_news_from_royal_bot(max_age_sec: int = 900) -> Dict[str, Dict[str, Any]]:
    now_ts = time.time()
    src = ROYAL_INBOX_PATH if ROYAL_INBOX_PATH.exists() else NEWS_FEED_PATH
    if not src.exists():
        data: Dict[str, Any] = {"items": [], "continuous_fii_dump": False}
    else:
        try:
            data = json.loads(src.read_text(encoding="utf-8"))
        except Exception:
            data = {"items": [], "continuous_fii_dump": False}

    circulated: Dict[str, Dict[str, Any]] = {}
    continuous_dump = bool(data.get("continuous_fii_dump", False))
    all_items = [
        it for it in (data.get("items") or [])
        if isinstance(it, dict) and (now_ts - float(it.get("timestamp") or 0.0)) <= max_age_sec
    ]

    for sym in ALL_SYMBOLS:
        sym_items = [
            it for it in all_items
            if sym in (it.get("relevant_symbols") or []) or bool(it.get("fii_dumping", False)) or bool(it.get("is_global", False))
        ]
        if continuous_dump:
            ctx = {
                "symbol": sym,
                "news_sentiment": "NEGATIVE",
                "alert_level": "RED_CAUTION",
                "sudden_news": True,
                "fii_dumping": True,
                "conviction_boost": 18.0,
                "headline": sym_items[-1]["headline"] if sym_items else "Continuous FII dumping streak",
                "timestamp": now_ts,
            }
        elif sym_items:
            top = sym_items[-1]
            ctx = {
                "symbol": sym,
                "news_sentiment": str(top.get("sentiment") or "NEUTRAL").upper(),
                "alert_level": str(top.get("alert_level") or "RED_CAUTION").upper(),
                "sudden_news": True,
                "fii_dumping": bool(top.get("fii_dumping", False)),
                "conviction_boost": float(top.get("conviction_boost") or 12.0),
                "headline": str(top.get("headline") or ""),
                "timestamp": float(top.get("timestamp") or now_ts),
            }
        else:
            ctx = {
                "symbol": sym,
                "news_sentiment": "NEUTRAL",
                "alert_level": "NONE",
                "sudden_news": False,
                "fii_dumping": False,
                "conviction_boost": 0.0,
                "headline": "",
                "timestamp": now_ts,
            }
        out_file = SUBBOT_NEWS_DIR / f"royal_news_{sym.lower()}.json"
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(json.dumps(ctx, indent=2), encoding="utf-8")
        circulated[sym] = ctx
    return circulated


def load_latest_news_for_symbol(symbol: str, max_age_sec: int = 900) -> Dict[str, Any]:
    sym = symbol.upper()
    out_file = SUBBOT_NEWS_DIR / f"royal_news_{sym.lower()}.json"
    if out_file.exists():
        try:
            ctx = json.loads(out_file.read_text(encoding="utf-8"))
            if (time.time() - float(ctx.get("timestamp") or 0.0)) <= max_age_sec:
                return ctx
        except Exception:
            pass
    return {"symbol": sym, "news_sentiment": "NEUTRAL", "alert_level": "NONE", "sudden_news": False, "fii_dumping": False, "headline": ""}
