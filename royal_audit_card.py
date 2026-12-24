from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List

from PIL import Image, ImageDraw, ImageFont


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


def render_audit_card(out_path: str, payload: Dict[str, Any]) -> str:
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    w, h = 1280, 720
    img = Image.new("RGB", (w, h), (10, 15, 28))
    draw = ImageDraw.Draw(img)

    pnl = float(payload.get("pnl") or 0.0)
    accent = (34, 197, 94) if pnl >= 0 else (248, 113, 113)
    draw.rectangle([0, 0, w, 6], fill=accent)

    draw.text((36, 26), str(payload.get("title") or "ROYAL BOT REDDY — AUDIT CARD"), fill=(248, 250, 252), font=_load_font(28, bold=True))
    draw.text((36, 66), str(payload.get("subtitle") or ""), fill=(148, 163, 184), font=_load_font(15))

    kpis = [
        ("MODE", str(payload.get("exec_mode") or "PAPER").upper()),
        ("CAPITAL", f"INR {float(payload.get('capital') or 0):,.0f}"),
        ("PNL", f"INR {pnl:+,.2f}"),
        ("TRADES", str(payload.get("trades") or "0/15")),
        ("LOSS HALT", f"-INR {float(payload.get('loss_halt_limit') or 0):,.0f}"),
    ]
    bw = 230
    gap = 14
    for i, (lbl, val) in enumerate(kpis):
        x0 = 36 + i * (bw + gap)
        draw.rounded_rectangle([x0, 108, x0 + bw, 192], radius=10, fill=(16, 26, 44), outline=(38, 52, 76), width=1)
        draw.text((x0 + 16, 122), lbl, fill=(148, 163, 184), font=_load_font(12, bold=True))
        vcol = accent if lbl == "PNL" else (248, 250, 252)
        draw.text((x0 + 16, 148), val, fill=vcol, font=_load_font(21, bold=True))

    draw.rounded_rectangle([36, 214, w - 36, h - 32], radius=12, fill=(14, 23, 39), outline=(30, 41, 59), width=2)
    draw.text((56, 232), "RECENT EXECUTIONS", fill=(248, 250, 252), font=_load_font(16, bold=True))

    execs: List[Dict[str, Any]] = payload.get("executions") or []
    y = 272
    for row in execs[:12]:
        sym = str(row.get("symbol") or "-")
        side = str(row.get("side") or "-")
        status = str(row.get("status") or "-")
        detail = str(row.get("detail") or "")[:92]
        scol = (52, 211, 153) if "EXEC" in status else ((248, 113, 113) if "REJECT" in status else (251, 191, 36))
        draw.text((56, y), f"{sym:<10} {side:<3}", fill=(248, 250, 252), font=_load_font(14, bold=True))
        draw.text((200, y), status, fill=scol, font=_load_font(14, bold=True))
        draw.text((380, y), detail, fill=(203, 213, 225), font=_load_font(14))
        y += 34

    img.save(out_path, format="PNG")
    return out_path
