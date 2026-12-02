"""Draws the app icons (two swipe cards on the accent colour) into icons/. Needs Pillow.

    python tools/make_icons.py
"""
from pathlib import Path
from PIL import Image, ImageDraw

ACCENT = (192, 86, 27)
BACK = (244, 201, 168)
CARD = (255, 253, 248)
INK = (31, 27, 22)
OUT = Path(__file__).resolve().parent.parent / "icons"


def card(size, w, h, angle, fill, marks=False):
    """A rounded card of w x h (fractions of size), rotated by angle degrees, on a transparent layer."""
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cw, ch = int(size * w), int(size * h)
    x0, y0 = (size - cw) // 2, (size - ch) // 2
    d.rounded_rectangle((x0, y0, x0 + cw, y0 + ch), radius=int(size * .06), fill=fill)
    if marks:
        # A "word" bar and a smaller "meaning" bar, then the two answer chevrons < >.
        bar = int(size * .045)
        d.rounded_rectangle((x0 + cw * .2, y0 + ch * .3, x0 + cw * .8, y0 + ch * .3 + bar), radius=bar // 2, fill=INK)
        d.rounded_rectangle((x0 + cw * .32, y0 + ch * .3 + bar * 1.9, x0 + cw * .68, y0 + ch * .3 + bar * 2.6), radius=bar // 3, fill=(150, 140, 125))
        t = int(size * .03)
        # Two swipe arrows, ← and →, pointing away from the middle.
        cy, head, mid, gap, shaft = y0 + ch * .74, cw * .09, x0 + cw / 2, cw * .07, cw * .26
        for dx in (-1, 1):
            tip = mid + dx * (gap + shaft)
            d.line([(mid + dx * gap, cy), (tip, cy)], fill=ACCENT, width=t)
            d.line([(tip - dx * head, cy - head), (tip, cy), (tip - dx * head, cy + head)], fill=ACCENT, width=t, joint="curve")
    return layer.rotate(angle, resample=Image.BICUBIC)


def icon(px, pad=0.0):
    """pad shrinks the cards toward the centre (maskable icons keep content in the middle 80%)."""
    s = px * 4  # draw large, then scale down for smooth edges
    img = Image.new("RGBA", (s, s), ACCENT + (255,))
    k = 1 - pad
    img.alpha_composite(card(s, .44 * k, .58 * k, -10, BACK))
    front = card(s, .46 * k, .60 * k, 7, CARD, marks=True)
    img.alpha_composite(front, (int(s * .03), int(s * .02)))
    return img.resize((px, px), Image.LANCZOS).convert("RGB")


def main():
    OUT.mkdir(exist_ok=True)
    icon(512).save(OUT / "icon-512.png", optimize=True)
    icon(192).save(OUT / "icon-192.png", optimize=True)
    icon(512, pad=.18).save(OUT / "icon-maskable-512.png", optimize=True)
    icon(180).save(OUT / "apple-touch-icon.png", optimize=True)
    icon(64).save(OUT / "favicon.png", optimize=True)
    print("icons written to", OUT)


if __name__ == "__main__":
    main()
