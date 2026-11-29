"""Draws the Photo Focus icon: a viewfinder's focus frame around a subject dot.

    .venv/Scripts/python app/resources/make_icon.py

Writes icon.png (1024 px) and icon.ico (16 to 256 px) beside this file. They
are kept in the repository; run this again only to change the drawing."""

from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).parent
S = 1024                      # drawn large, then scaled down for each size
BACK = (28, 31, 36, 255)      # the app's sidebar colour
ACCENT = (91, 141, 239, 255)  # the app's accent blue
WHITE = (244, 245, 247, 255)


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((32, 32, S - 32, S - 32), radius=200, fill=BACK)

    # Four corner brackets of a focus frame.
    a, b, w, arm = 232, S - 232, 72, 190
    for x, y, dx, dy in ((a, a, 1, 1), (b, a, -1, 1), (a, b, 1, -1), (b, b, -1, -1)):
        d.rounded_rectangle(sorted_box(x, y, x + dx * arm, y + dy * w), radius=w // 2, fill=WHITE)
        d.rounded_rectangle(sorted_box(x, y, x + dx * w, y + dy * arm), radius=w // 2, fill=WHITE)

    # The subject, in focus.
    r = 118
    d.ellipse((S // 2 - r, S // 2 - r, S // 2 + r, S // 2 + r), fill=ACCENT)
    return img


def sorted_box(x0, y0, x1, y1):
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


if __name__ == "__main__":
    icon = draw()
    icon.save(HERE / "icon.png")
    icon.save(HERE / "icon.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
    print("wrote icon.png and icon.ico")
