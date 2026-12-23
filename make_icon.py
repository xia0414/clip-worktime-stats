"""Generate the application icon with Pillow (build-time helper)."""
from pathlib import Path
from PIL import Image, ImageDraw

S = 1024
OUT = Path(__file__).resolve().parent / "assets"
OUT.mkdir(exist_ok=True)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
top = (99, 102, 241)
bottom = (49, 46, 129)
grad = Image.new("RGBA", (S, S))
gp = grad.load()
for y in range(S):
    c = lerp(top, bottom, y / (S - 1))
    for x in range(S):
        gp[x, y] = c + (255,)
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle((36, 36, S - 36, S - 36), radius=230, fill=255)
img.paste(grad, (0, 0), mask)

d = ImageDraw.Draw(img)
# soft inner highlight arc
d.ellipse((176, 176, 848, 848), outline=(199, 210, 254, 90), width=26)
# clock face
cx = cy = S // 2
r = 290
d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(255, 255, 255, 255), width=58)
# hands
import math


def hand(angle_deg, length, width, color, tail=0):
    a = math.radians(angle_deg - 90)
    x = cx + math.cos(a) * length
    y = cy + math.sin(a) * length
    tx = cx - math.cos(a) * tail
    ty = cy - math.sin(a) * tail
    d.line((tx, ty, x, y), fill=color, width=width)
    rr = width // 2
    d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=color)
    d.ellipse((tx - rr, ty - rr, tx + rr, ty + rr), fill=color)


hand(305, 205, 54, (255, 255, 255, 255), tail=22)
hand(55, 285, 48, (199, 210, 254, 255), tail=30)
# centre cap
d.ellipse((cx - 50, cy - 50, cx + 50, cy + 50), fill=(255, 255, 255, 255))
d.ellipse((cx - 22, cy - 22, cx + 22, cy + 22), fill=(67, 56, 202, 255))

img = img.resize((256, 256), Image.Resampling.LANCZOS)
img.save(OUT / "app.png")
img.save(OUT / "app.ico", format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icon written to", OUT)
