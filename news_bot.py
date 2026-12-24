from __future__ import annotations

import hashlib
import json
import os
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

import requests

IST = ZoneInfo("Asia/Kolkata")
NEWS_CACHE_PATH = Path(os.getenv("ROYAL_NEWS_CACHE_PATH", "/tmp/royal_news_cache.json"))
NEWS_ALERT_STATE_PATH = Path(os.getenv("ROYAL_NEWS_ALERT_STATE", "/tmp/royal_news_alerts.json"))

NSE_RSS_URLS = [
    "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml",
    "https://archives.nseindia.com/content/RSS/Online_announcements.xml",
]
MC_RSS_URLS = [
    "https://www.moneycontrol.com/rss/marketreports.xml",
    "https://www.moneycontrol.com/rss/results.xml",
]

WORST_CASE_KEYWORDS = (
    "circuit", "halt", "crash", "sebi", "ban", "war", "geopolitical",
    "fii selling", "fii dumping", "default", "downgrade", "emergency", "rbi surprise",
)

INDEX_KEYWORDS = {
    "NIFTY": ("nifty", "nse", "india", "rbi", "fii", "dii", "inflation", "gdp"),
    "BANKNIFTY": ("bank", "hdfc", "icici", "sbi", "axis", "kotak", "rbi", "repo", "npa"),
    "MIDCPNIFTY": ("midcap", "mid-cap", "nse"),
    "SENSEX": ("sensex", "bse", "india", "rbi", "fii"),
}


def _is_morning_window(now_ist: datetime) -> bool:
    hhmm = (now_ist.hour, now_ist.minute)
    return (8, 30) <= hhmm <= (9, 45)


def _fetch_rss(urls: List[str], source_name: str, use_nse_session: bool = False) -> List[Dict[str, str]]:
    sess = requests.Session()
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/rss+xml, application/xml, text/xml, */*",
    }
    if use_nse_session:
        headers.update({"Referer": "https://www.nseindia.com/", "Accept-Language": "en-US,en;q=0.9"})
        try:
            sess.get("https://www.nseindia.com/", headers=headers, timeout=6)
        except Exception:
            pass

    for url in urls:
        for attempt in range(2):
            try:
                resp = sess.get(url, headers=headers, timeout=8)
                if resp.status_code in (502, 503, 504, 429):
                    time.sleep(0.8 * (attempt + 1))
                    continue
                if resp.status_code != 200 or not resp.text.strip():
                    continue
                root = ET.fromstring(resp.text)
                items: List[Dict[str, str]] = []
                for item in root.findall(".//item")[:25]:
                    title = (item.findtext("title") or "").strip()
                    pub = (item.findtext("pubDate") or "").strip()
                    if title:
                        items.append({"source": source_name, "title": title, "published": pub})
                if items:
                    return items
            except Exception:
                continue
    return []


def build_filtered_feed(force: bool = False) -> Dict[str, Any]:
    now = datetime.now(IST)
    today_str = now.strftime("%Y-%m-%d")
    stage = (os.getenv("ROYAL_STAGE") or "CYCLE").strip().upper()

    cached: Dict[str, Any] = {}
    if NEWS_CACHE_PATH.exists():
        try:
            cached = json.loads(NEWS_CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            cached = {}

    should_fetch = force or (stage in ("MORNING", "BRIEF")) or (
        _is_morning_window(now) and cached.get("date") != today_str
    )
    if not should_fetch and cached.get("date") == today_str:
        return cached

    nse_items = _fetch_rss(NSE_RSS_URLS, "NSE", use_nse_session=True)
    mc_items = _fetch_rss(MC_RSS_URLS, "MONEYCONTROL", use_nse_session=False)
    combined = nse_items + mc_items

    if not combined and cached.get("items"):
        combined = cached["items"]

    payload = {
        "date": today_str,
        "updated_at": now.isoformat(),
        "sources_count": {"NSE": len(nse_items), "MONEYCONTROL": len(mc_items)},
        "nse_items": nse_items[:10] if nse_items else [x for x in (cached.get("nse_items") or [])[:10]],
        "moneycontrol_items": mc_items[:10] if mc_items else [x for x in (cached.get("moneycontrol_items") or [])[:10]],
        "items": combined[:60],
    }
    NEWS_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    NEWS_CACHE_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def get_morning_brief_payload(allocated_capital: float, available_cash: float) -> Dict[str, Any]:
    feed = build_filtered_feed(force=True)
    items = feed.get("items") or []
    nse_titles = [
        x.get("title", "")
        for x in (feed.get("nse_items") or [i for i in items if i.get("source") == "NSE"])
        if x.get("title")
    ][:4]
    mc_titles = [
        x.get("title", "")
        for x in (feed.get("moneycontrol_items") or [i for i in items if i.get("source") == "MONEYCONTROL"])
        if x.get("title")
    ][:4]
    return {
        "greeting": "Good morning",
        "date": feed.get("date") or datetime.now(IST).strftime("%Y-%m-%d"),
        "allocated_capital": float(allocated_capital),
        "available_cash": float(available_cash),
        "nse_headlines": nse_titles or ["No fresh NSE headlines (fallback/cache empty)"],
        "moneycontrol_headlines": mc_titles or ["No fresh Moneycontrol headlines (fallback/cache empty)"],
    }


def load_latest_news_for_symbol(symbol: str) -> Dict[str, Any]:
    sym = (symbol or "").upper()
    feed = build_filtered_feed(force=False)
    items = feed.get("items") or []
    kws = INDEX_KEYWORDS.get(sym, ("market", "nse"))

    matched = [
        it for it in items
        if any(k in (it.get("title") or "").lower() for k in kws)
    ]
    severe_hits = [
        it for it in matched
        if any(w in (it.get("title") or "").lower() for w in WORST_CASE_KEYWORDS)
    ]
    fii_dumping = any(
        ("fii" in (it.get("title") or "").lower() and ("sell" in (it.get("title") or "").lower() or "dump" in (it.get("title") or "").lower() or "outflow" in (it.get("title") or "").lower()))
        for it in matched
    )

    return {
        "symbol": sym,
        "headline_count": len(matched),
        "sudden_news": bool(severe_hits),
        "fii_dumping": fii_dumping,
        "news_sentiment": "BEARISH" if (severe_hits or fii_dumping) else "NEUTRAL",
        "conviction_boost": -10.0 if (severe_hits or fii_dumping) else 0.0,
        "top_headlines": [h.get("title") for h in (severe_hits or matched)[:3]],
    }


def circulate_news_from_royal_bot() -> None:
    """Only send a deduped Telegram alert on worst-case headlines; never spam the 4 bots."""
    tg_token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (os.getenv("TELEGRAM_CHAT_ID") or os.getenv("TELEGRAM_GROUP_ID") or "").strip()
    if not tg_token or not chat_id:
        return

    feed = build_filtered_feed(force=False)
    items = feed.get("items") or []
    severe = [
        it for it in items
        if any(w in (it.get("title") or "").lower() for w in WORST_CASE_KEYWORDS)
    ]
    if not severe:
        return

    digest = hashlib.sha256("|".join(x.get("title", "") for x in severe[:3]).encode("utf-8")).hexdigest()[:16]
    sent_state: Dict[str, Any] = {}
    if NEWS_ALERT_STATE_PATH.exists():
        try:
            sent_state = json.loads(NEWS_ALERT_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            sent_state = {}
    if sent_state.get("last_digest") == digest:
        return

    msg = "⚠️ ROYAL BOT WORST-CASE NEWS\n" + "\n".join(f"• [{x['source']}] {x['title']}" for x in severe[:3])
    try:
        requests.post(
            f"https://api.telegram.org/bot{tg_token}/sendMessage",
            data={"chat_id": chat_id, "text": msg[:4000]},
            timeout=10,
        )
        NEWS_ALERT_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        NEWS_ALERT_STATE_PATH.write_text(json.dumps({"last_digest": digest, "ts": time.time()}), encoding="utf-8")
    except Exception:
        pass
