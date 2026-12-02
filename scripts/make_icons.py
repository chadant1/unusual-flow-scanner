"""Draws the app icon in every size needed (desktop .ico/.png and phone page). Needs Pillow."""
import os
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BG_TOP, BG_BOT = (18, 72, 80), (10, 38, 44)
BAR, BAR_HOT, ARROW = (148, 210, 205), (74, 222, 128), (255, 255, 255)


def draw(size: int, maskable: bool = False) -> Image.Image:
    S = size * 4
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / S
        gd.line([(0, y), (S, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOT)) + (255,))
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    if maskable:
        md.rectangle([0, 0, S, S], fill=255)
    else:
        md.rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.22), fill=255)
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    pad = S * (0.2 if maskable else 0.14)
    w = S - 2 * pad
    base = pad + w * 0.92
    heights = [0.22, 0.34, 0.26, 0.46, 0.38, 0.86]
    n = len(heights)
    gap = w * 0.045
    bw = (w - gap * (n - 1)) / n
    for i, hgt in enumerate(heights):
        x0 = pad + i * (bw + gap)
        d.rounded_rectangle([x0, base - w * hgt, x0 + bw, base], radius=bw * 0.22,
                            fill=BAR_HOT if i == n - 1 else BAR)
    # rising arrow over the bars
    lw = max(4, int(S * 0.045))
    pts = [(pad + w * 0.02, pad + w * 0.62), (pad + w * 0.36, pad + w * 0.40), (pad + w * 0.56, pad + w * 0.52),
           (pad + w * 0.86, pad + w * 0.16)]
    d.line(pts, fill=ARROW, width=lw, joint="curve")
    tip = pts[-1]
    ah = w * 0.17
    d.polygon([(tip[0] + ah * 0.18, tip[1] - ah * 0.18), (tip[0] - ah * 0.62, tip[1] - ah * 0.05),
               (tip[0] + ah * 0.05, tip[1] + ah * 0.62)], fill=ARROW)
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    big = draw(256)
    big.save(os.path.join(ROOT, "assets", "app.png"))
    big.save(os.path.join(ROOT, "assets", "app.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
                                                              (128, 128), (256, 256)])
    site = os.path.join(ROOT, "cloud", "site")
    draw(192).save(os.path.join(site, "icon-192.png"))
    draw(512).save(os.path.join(site, "icon-512.png"))
    draw(512, maskable=True).save(os.path.join(site, "icon-maskable-512.png"))
    flat = Image.new("RGB", (180, 180), BG_BOT)
    flat.paste(draw(180, maskable=True), (0, 0))
    flat.save(os.path.join(site, "apple-touch-icon.png"))
    print("icons written")
