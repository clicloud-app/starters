"""The share card: a 1200x630 image for links on X, Telegram and Slack (og:image), and a small page.
Drawn with Pillow; no network, no fonts to download."""
from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFont

INK, PANEL, LINE, TEXT, MUTE, EARN, COST = "#0c0f0d", "#141915", "#243026", "#e9efe7", "#8e9b8f", "#7ee2a8", "#f2b56b"


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow before 10.1 has one fixed size
        return ImageFont.load_default()


def money(x: float | None) -> str:
    if x is None:
        return "—"
    return f"${x:,.2f}" if x < 1000 else f"${x:,.0f}"


def png(facts: dict) -> bytes:
    """facts: earned, hosting, cover (0..1 or None), days, positions, in_range, wallets, best_pool, best_apr."""
    img = Image.new("RGB", (1200, 630), INK)
    d = ImageDraw.Draw(img)
    d.text((72, 64), "Aerodrome Scout", font=_font(34), fill=MUTE)
    d.text((72, 112), "An agent that pays its own way", font=_font(58), fill=TEXT)
    earned, hosting, cover = facts.get("earned"), facts.get("hosting"), facts.get("cover")
    if earned is not None:
        d.text((72, 210), f"Earned {money(earned)} from other agents", font=_font(40), fill=EARN)
        d.text((72, 262), f"Spent {money(hosting)} on its own hosting · last {facts.get('days', 7)} days", font=_font(30), fill=COST)
        d.rounded_rectangle((72, 330, 1128, 350), radius=10, fill="#1f2721")
        if cover:
            d.rounded_rectangle((72, 330, 72 + int(1056 * min(cover, 1.0)), 350), radius=10, fill=EARN)
        d.text((72, 362), "Covers " + ("—" if cover is None else f"{cover * 100:,.0f}%") + " of its hosting", font=_font(26), fill=MUTE)
    else:
        d.text((72, 220), "Sells Aerodrome data to other agents over x402", font=_font(36), fill=EARN)
    boxes = [
        ("Positions watched", f"{facts.get('positions', 0)}", f"{facts.get('in_range', 0)} in range"),
        ("Best pool now", facts.get("best_pool") or "—", f"{facts['best_apr']:,.0f}% APR" if facts.get("best_apr") else ""),
        ("Runs on", "CLI", "deploys itself, pays per call"),
    ]
    for i, (k, v, sub) in enumerate(boxes):
        x0 = 72 + i * 360
        d.rounded_rectangle((x0, 430, x0 + 336, 566), radius=16, fill=PANEL, outline=LINE)
        d.text((x0 + 22, 448), k, font=_font(22), fill=MUTE)
        d.text((x0 + 22, 482), v[:22], font=_font(32), fill=TEXT)
        d.text((x0 + 22, 526), sub[:34], font=_font(20), fill=MUTE)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
