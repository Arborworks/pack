#!/usr/bin/env python3
"""Render a command's colored output to a PNG (a terminal capture). Needs Pillow.

usage: termshot.py OUT.png TITLE -- command args...   (run with PACK_COLOR=1 for colors)
"""
import os
import re
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
BG, FG = (30, 33, 40), (214, 219, 228)
COLORS = {"31": (240, 98, 98), "32": (110, 211, 130), "33": (235, 190, 90), "36": (100, 200, 220),
          "1": (255, 255, 255)}


def parse(text):
    """-> list of lines, each a list of (text, rgb, bold)."""
    lines = []
    for raw in text.rstrip("\n").split("\n"):
        segs, col, bold, pos = [], FG, False, 0
        for m in re.finditer(r"\033\[([0-9;]*)m", raw):
            if m.start() > pos:
                segs.append((raw[pos:m.start()], col, bold))
            code = m.group(1)
            if code in ("0", ""):
                col, bold = FG, False
            elif code == "1":
                bold = True
            else:
                col = COLORS.get(code, FG)
            pos = m.end()
        if pos < len(raw):
            segs.append((raw[pos:], col, bold))
        lines.append(segs)
    return lines


def render(out, title, text):
    f, fb = ImageFont.truetype(FONT, 16), ImageFont.truetype(BOLD, 16)
    cw, lh, pad, bar = f.getlength("M"), 24, 18, 34
    lines = parse(text)
    width = int(max(60, max(sum(len(s[0]) for s in l) for l in lines)) * cw + pad * 2)
    img = Image.new("RGB", (width, bar + pad * 2 + lh * len(lines)), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, width, bar], fill=(46, 50, 60))
    for i, c in enumerate(((240, 98, 98), (235, 190, 90), (110, 211, 130))):
        d.ellipse([14 + i * 22, 11, 26 + i * 22, 23], fill=c)
    d.text((90, 8), title, font=f, fill=(170, 176, 190))
    y = bar + pad
    for segs in lines:
        x = pad
        for t, col, bold in segs:
            d.text((x, y), t, font=fb if bold else f, fill=col)
            x += len(t) * cw
        y += lh
    img.save(out)


if __name__ == "__main__":
    out, title = sys.argv[1], sys.argv[2]
    cmd = sys.argv[sys.argv.index("--") + 1:]
    env = dict(os.environ, PACK_COLOR="1")
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                       universal_newlines=True)
    text = "$ " + title + "\n" + r.stdout
    if os.environ.get("TERMSHOT_STRIP"):
        text = text.replace(os.environ["TERMSHOT_STRIP"], "...")
    render(out, title, text)
    print("wrote", out, "(exit %d)" % r.returncode)
