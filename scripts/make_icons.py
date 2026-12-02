"""Draw the home-screen icons. Run once; the PNGs are committed.

    python scripts/make_icons.py   (needs Pillow, a development-only tool)

A mountain line (the climb to Angelokastro) under a low sun, on the app's
deep sea-blue. The mark sits inside the central 80% so it survives the
rounded and circular masks phones apply.
"""

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[1] / "src" / "tip" / "web" / "static"
BG = (14, 77, 100)
SUN = (242, 165, 65)
WHITE = (255, 255, 255)
SCALE = 4  # draw large, then shrink, for smooth edges


def draw(size: int) -> Image.Image:
    s = size * SCALE
    img = Image.new("RGB", (s, s), BG)
    d = ImageDraw.Draw(img)
    u = s / 100  # one unit = 1% of the icon
    d.ellipse([61 * u, 24 * u, 77 * u, 40 * u], fill=SUN)
    peaks = [(14, 74), (32, 50), (42, 60), (58, 32), (86, 74)]
    d.polygon([(x * u, y * u) for x, y in peaks], fill=WHITE)
    d.polygon([(52 * u, 40 * u), (58 * u, 32 * u), (64 * u, 40 * u), (60 * u, 38 * u), (56 * u, 42 * u)], fill=BG)
    d.rectangle([14 * u, 74 * u, 86 * u, 78 * u], fill=SUN)
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    for name, size in [("icon-192.png", 192), ("icon-512.png", 512), ("apple-touch-icon.png", 180)]:
        draw(size).save(OUT / name, optimize=True)
        print("wrote", OUT / name)
