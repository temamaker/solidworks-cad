"""Tools for READING a drawing image precisely (Pillow only).

  python drawing.py crop  in.png out.png x0 y0 x1 y1 [scale]     # enlarge a pixel region (default x3)
  python drawing.py tiles in.png outdir [nx ny] [scale]          # cut the sheet into overlapping enlarged tiles

In code:
    from drawing import crop, overlay
    overlay("in.png", "out.png", ox, oy, s, win, draw=lambda d, P: d.line([P(0, 0), P(30, 10)], fill="lime"))

overlay() is for checking a reading against an ORTHOGRAPHIC view: calibrate the view (ox, oy =
pixel position of the model origin in that view, s = pixels per mm, found from two points whose
distance is dimensioned), then it draws a mm grid and your candidate geometry on the enlarged
view. Geometry that is right lies on the printed lines. Use it for anything the sheet does not
dimension outright: tangent points, which edge a dimension runs to, undimensioned radii, steps.
Never scale a value off the picture when a dimension or note gives it - scale only to choose
between readings or to find what a dimension refers to. Isometric views cannot be scaled.
"""
import math
import os
import sys

from PIL import Image, ImageDraw


def crop(src, out, x0, y0, x1, y1, scale=3.0):
    im = Image.open(src).crop((int(x0), int(y0), int(x1), int(y1)))
    im = im.resize((int(im.width * scale), int(im.height * scale)), Image.LANCZOS)
    im.save(out)
    return out


def tiles(src, outdir, nx=3, ny=3, scale=2.0, overlap=0.15):
    im = Image.open(src)
    os.makedirs(outdir, exist_ok=True)
    w, h = im.width / nx, im.height / ny
    out = []
    for j in range(ny):
        for i in range(nx):
            box = (max(0, int((i - overlap) * w)), max(0, int((j - overlap) * h)),
                   min(im.width, int((i + 1 + overlap) * w)), min(im.height, int((j + 1 + overlap) * h)))
            p = os.path.join(outdir, "tile_r%d_c%d.png" % (j, i))
            crop(src, p, *box, scale=scale)
            out.append((p, box))
    return out


def overlay(src, out, ox, oy, s, win, k=6, draw=None, grid=5):
    """win = (xmin, ymin, xmax, ymax) in mm, view x to the right and y up. draw(d, P) receives an
    ImageDraw and P(x_mm, y_mm) -> pixel in the output. k = enlargement."""
    im = Image.open(src).convert("RGB")
    x0, y0, x1, y1 = win
    box = (int(ox + x0 * s), int(oy - y1 * s), int(ox + x1 * s), int(oy - y0 * s))
    c = im.crop(box).resize(((box[2] - box[0]) * k, (box[3] - box[1]) * k), Image.LANCZOS)
    d = ImageDraw.Draw(c)
    P = lambda x, y: ((ox + x * s - box[0]) * k, (oy - y * s - box[1]) * k)
    if grid:
        g = math.ceil(x0 / grid) * grid
        while g <= x1:
            d.line([P(g, y0), P(g, y1)], fill=(255, 0, 0) if g == 0 else (0, 200, 255), width=1)
            d.text(P(g, y1), str(g), fill=(0, 0, 255))
            g += grid
        g = math.ceil(y0 / grid) * grid
        while g <= y1:
            d.line([P(x0, g), P(x1, g)], fill=(255, 0, 0) if g == 0 else (0, 200, 255), width=1)
            d.text(P(x0, g), str(g), fill=(0, 0, 255))
            g += grid
    if draw:
        draw(d, P)
    c.save(out)
    return out


def arc_pts(P, cx, cy, r, a0=0, a1=360, n=180):
    """Pixel polyline of an arc (mm, degrees) for d.line(arc_pts(...), fill=...)."""
    return [P(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
              cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) >= 7 and a[0] == "crop":
        print(crop(a[1], a[2], *map(float, a[3:7]), scale=float(a[7]) if len(a) > 7 else 3.0))
    elif len(a) >= 3 and a[0] == "tiles":
        nx, ny = (int(a[3]), int(a[4])) if len(a) > 4 else (3, 3)
        for p, box in tiles(a[1], a[2], nx, ny, float(a[5]) if len(a) > 5 else 2.0):
            print(p, box)
    else:
        print(__doc__)
