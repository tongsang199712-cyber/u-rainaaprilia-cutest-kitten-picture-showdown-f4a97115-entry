#!/usr/bin/env python3
"""Cutest Kitten Picture Showdown entry: draw one endearing kitten picture.

A pure Python 3 standard-library program: a small raster canvas (a byte
buffer with ellipse / polygon / thick-line / arc primitives, a box blur for
soft shapes) and a hand-written PNG encoder. No Pillow, no fonts on disk,
no network, no photos — the picture is drawn entirely in code.

The program writes one image to /output/entry.png (or $MAKEFUN_OUTPUT_DIR)
and checks the gate itself: a whole PNG, 1024 by 1024 pixels, at most
1 MiB. Running it twice writes byte-identical files.

Scene (what the judge sees): a big-eyed ginger kitten with pink inner ears,
glossy eyes, blush cheeks and a tiny pink nose, sitting in warm morning
light with its red yarn ball beside it and two small hearts floating above.
"""
import math
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"), "entry.png")

W, H = 1024, 1024

# Palette: warm morning light, ginger fur, cream belly, pink accents.
CREAM_TOP = (253, 238, 216)
CREAM_BOT = (247, 219, 186)
FUR = (242, 166, 90)        # ginger orange
FUR_DARK = (224, 138, 58)    # darker ginger for stripes / outline
FUR_DEEP = (198, 110, 40)
BELLY = (253, 235, 215)      # cream
PINK = (244, 167, 178)       # inner ear
PINK_DEEP = (232, 122, 144)  # nose
BLUSH = (244, 150, 160)
DARK = (74, 50, 38)          # eyes / whiskers / mouth
IRIS = (146, 96, 44)
PUPIL = (26, 16, 12)
YARN = (226, 74, 74)         # red yarn ball
YARN_DARK = (192, 52, 52)
HEART = (238, 120, 140)
SHADOW = (120, 72, 32)
WHITE = (255, 255, 255)


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


class Canvas:
    """An RGB raster canvas backed by one bytearray, row-major."""

    def __init__(self, width, height):
        self.w = width
        self.h = height
        self.px = bytearray(width * height * 3)

    def _row(self, y, x0, x1, color):
        """Fill pixels x0..x1 on row y with color (clipped)."""
        if y < 0 or y >= self.h:
            return
        x0 = clamp(x0, 0, self.w - 1)
        x1 = clamp(x1, 0, self.w - 1)
        if x1 < x0:
            return
        n = x1 - x0 + 1
        self.px[(y * self.w + x0) * 3:(y * self.w + x1 + 1) * 3] = bytes(color) * n

    def gradient(self, top, bottom):
        """Vertical gradient from top colour to bottom colour."""
        for y in range(self.h):
            t = y / max(1, self.h - 1)
            c = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
            self.px[y * self.w * 3:(y + 1) * self.w * 3] = bytes(c) * self.w

    def disc(self, cx, cy, r, color):
        """Filled circle, centre (cx, cy), radius r."""
        r = int(r)
        for y in range(cy - r, cy + r + 1):
            dy = y - cy
            dx = int(math.sqrt(max(0, r * r - dy * dy)))
            self._row(y, cx - dx, cx + dx, color)

    def ellipse(self, box, color):
        """Filled ellipse inside box [x0, y0, x1, y1]."""
        x0, y0, x1, y1 = box
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        rx, ry = (x1 - x0) / 2.0, (y1 - y0) / 2.0
        for y in range(int(y0), int(y1) + 1):
            t = (y - cy) / ry if ry else 0.0
            if abs(t) > 1.0:
                continue
            dx = int(rx * math.sqrt(1.0 - t * t))
            self._row(y, int(cx - dx), int(cx + dx), color)

    def polygon(self, pts, color):
        """Filled polygon (scanline, even-odd)."""
        if len(pts) < 3:
            return
        ys = [p[1] for p in pts]
        for y in range(int(min(ys)), int(max(ys)) + 1):
            xs = []
            n = len(pts)
            for i in range(n):
                x0, y0 = pts[i]
                x1, y1 = pts[(i + 1) % n]
                if (y0 <= y < y1) or (y1 <= y < y0):
                    x = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
                    xs.append(x)
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                self._row(y, int(math.ceil(xs[i])), int(xs[i + 1]), color)

    def thick_line(self, pts, width, color):
        """Polyline of the given width: discs stamped along the path."""
        r = width / 2.0
        step = max(1.0, width / 6.0)
        for i in range(len(pts) - 1):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            dist = math.hypot(x1 - x0, y1 - y0)
            n = max(1, int(dist / step))
            for k in range(n + 1):
                t = k / n
                self.disc(int(x0 + (x1 - x0) * t), int(y0 + (y1 - y0) * t),
                          r, color)

    def arc(self, box, start_deg, end_deg, width, color):
        """Elliptical arc, angles in degrees, clockwise from east (y down)."""
        x0, y0, x1, y1 = box
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        rx, ry = (x1 - x0) / 2.0, (y1 - y0) / 2.0
        span = end_deg - start_deg
        n = max(2, int(abs(span) / 2))
        for k in range(n + 1):
            a = math.radians(start_deg + span * k / n)
            self.disc(int(cx + rx * math.cos(a)), int(cy + ry * math.sin(a)),
                      width / 2.0, color)

    def rounded_rect(self, box, radius, color):
        """Filled rounded rectangle."""
        x0, y0, x1, y1 = box
        r = radius
        self.polygon([(x0 + r, y0), (x1 - r, y0), (x1, y0 + r), (x1, y1 - r),
                      (x1 - r, y1), (x0 + r, y1), (x0, y1 - r), (x0, y0 + r)],
                     color)
        for (cx, cy) in [(x0 + r, y0 + r), (x1 - r, y0 + r),
                         (x0 + r, y1 - r), (x1 - r, y1 - r)]:
            self.disc(cx, cy, r, color)

    def paste_soft(self, tile, x0, y0):
        """Composite a premultiplied-RGBA tile onto this canvas."""
        tw, th = tile.w, tile.h
        for ty in range(th):
            y = y0 + ty
            if y < 0 or y >= self.h:
                continue
            for tx in range(tw):
                x = x0 + tx
                if x < 0 or x >= self.w:
                    continue
                i = (ty * tw + tx) * 4
                a = tile.px[i + 3]
                if a == 0:
                    continue
                j = (y * self.w + x) * 3
                if a == 255:
                    self.px[j:j + 3] = tile.px[i:i + 3]
                else:
                    inv = 255 - a
                    for c in range(3):
                        self.px[j + c] = (tile.px[i + c]
                                          + self.px[j + c] * inv // 255)


class Tile:
    """A small premultiplied-RGBA tile: draw a soft shape, blur, paste."""

    def __init__(self, width, height):
        self.w = width
        self.h = height
        self.px = bytearray(width * height * 4)

    def ellipse(self, box, color, alpha=255):
        x0, y0, x1, y1 = box
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        rx, ry = (x1 - x0) / 2.0, (y1 - y0) / 2.0
        r, g, b = color
        for y in range(max(0, int(y0)), min(self.h, int(y1) + 1)):
            t = (y - cy) / ry if ry else 0.0
            if abs(t) > 1.0:
                continue
            dx = int(rx * math.sqrt(1.0 - t * t))
            for x in range(max(0, int(cx - dx)), min(self.w, int(cx + dx) + 1)):
                i = (y * self.w + x) * 4
                self.px[i] = r * alpha // 255
                self.px[i + 1] = g * alpha // 255
                self.px[i + 2] = b * alpha // 255
                self.px[i + 3] = alpha

    def box_blur(self, radius):
        """Separable box blur over all four channels, in place.

        Each pass uses prefix sums, so the blurred value at a pixel is the
        exact mean of its clipped window — no sliding-window bookkeeping
        to get wrong.
        """
        if radius < 1:
            return
        w, h = self.w, self.h
        src = self.px
        tmp = bytearray(len(src))
        # Horizontal pass.
        for y in range(h):
            base = y * w * 4
            pre = [[0] * (w + 1) for _ in range(4)]
            for x in range(w):
                i = base + x * 4
                for c in range(4):
                    pre[c][x + 1] = pre[c][x] + src[i + c]
            for x in range(w):
                lo = max(0, x - radius)
                hi = min(w, x + radius + 1)
                n = hi - lo
                i = base + x * 4
                for c in range(4):
                    tmp[i + c] = (pre[c][hi] - pre[c][lo]) // n
        # Vertical pass.
        out = bytearray(len(src))
        for x in range(w):
            pre = [[0] * (h + 1) for _ in range(4)]
            for y in range(h):
                i = (y * w + x) * 4
                for c in range(4):
                    pre[c][y + 1] = pre[c][y] + tmp[i + c]
            for y in range(h):
                lo = max(0, y - radius)
                hi = min(h, y + radius + 1)
                n = hi - lo
                i = (y * w + x) * 4
                for c in range(4):
                    out[i + c] = (pre[c][hi] - pre[c][lo]) // n
        self.px = out


def soft_ellipse(canvas, box, color, blur=16, alpha=255):
    """A blurred ellipse pasted softly onto the canvas."""
    x0, y0, x1, y1 = box
    pad = blur * 2 + 4
    tile = Tile(x1 - x0 + 2 * pad, y1 - y0 + 2 * pad)
    tile.ellipse([pad, pad, pad + (x1 - x0), pad + (y1 - y0)], color, alpha)
    tile.box_blur(blur)
    canvas.paste_soft(tile, x0 - pad, y0 - pad)


def bezier(p0, p1, p2, p3, n=48):
    pts = []
    for i in range(n + 1):
        t = i / n
        mt = 1 - t
        x = (mt ** 3 * p0[0] + 3 * mt * mt * t * p1[0]
             + 3 * mt * t * t * p2[0] + t ** 3 * p3[0])
        y = (mt ** 3 * p0[1] + 3 * mt * mt * t * p1[1]
             + 3 * mt * t * t * p2[1] + t ** 3 * p3[1])
        pts.append((x, y))
    return pts


def heart(canvas, cx, cy, s, color):
    canvas.disc(cx - int(s * 0.55), cy - int(s * 0.35), int(s * 0.5), color)
    canvas.disc(cx + int(s * 0.55), cy - int(s * 0.35), int(s * 0.5), color)
    canvas.polygon([(cx - int(s * 0.95), cy - int(s * 0.05)),
                    (cx + int(s * 0.95), cy - int(s * 0.05)),
                    (cx, cy + int(s * 1.05))], color)


def draw_kitten():
    img = Canvas(W, H)
    img.gradient(CREAM_TOP, CREAM_BOT)

    # Faint bokeh dots for a soft photo feel.
    for (x, y, r, a) in [(150, 210, 26, 46), (880, 180, 34, 40),
                         (920, 420, 20, 52), (110, 480, 18, 48),
                         (830, 90, 16, 44), (205, 820, 22, 36),
                         (905, 760, 24, 34)]:
        soft_ellipse(img, [x - r, y - r, x + r, y + r], WHITE, blur=6, alpha=a)

    # Ground shadow under the kitten.
    soft_ellipse(img, [290, 868, 734, 936], SHADOW, blur=16, alpha=200)

    # ---- Tail: a smooth curl from behind the body on the right. ----
    tail = bezier((648, 846), (780, 872), (842, 780), (806, 636))
    img.thick_line(tail, 62, FUR)
    for t in (0.30, 0.52, 0.74, 0.92):
        i = int(t * (len(tail) - 1))
        (x, y) = tail[i]
        (x2, y2) = tail[min(i + 2, len(tail) - 1)]
        dx, dy = x2 - x, y2 - y
        ln = max(1.0, math.hypot(dx, dy))
        nx, ny = -dy / ln, dx / ln  # perpendicular
        img.thick_line([(x - nx * 28, y - ny * 28),
                        (x + nx * 28, y + ny * 28)], 14, FUR_DARK)
    img.disc(int(tail[-1][0]), int(tail[-1][1]), 31, FUR)

    # ---- Body: sitting, rounded, cream belly patch. ----
    img.rounded_rect([327, 555, 697, 905], 170, FUR_DEEP)
    img.rounded_rect([332, 560, 692, 900], 170, FUR)
    img.ellipse([392, 640, 632, 905], BELLY)
    for y in (600, 648, 696):
        img.arc([340, y - 40, 684, y + 120], 200, 340, 12, FUR_DARK)

    # ---- Front paws, tucked together at the bottom. ----
    for (x0, x1) in [(418, 508), (516, 606)]:
        img.ellipse([x0 - 4, 816, x1 + 4, 900], FUR_DEEP)
        img.ellipse([x0, 820, x1, 896], BELLY)
    img.thick_line([(463, 838), (463, 884)], 4, FUR_DEEP)
    img.thick_line([(561, 838), (561, 884)], 4, FUR_DEEP)

    # ---- Ears (behind the head circle). ----
    def ear(points, inner, color_outer=FUR, color_inner=PINK):
        cx = sum(p[0] for p in points) / 3.0
        cy = sum(p[1] for p in points) / 3.0
        big = [(cx + (x - cx) * 1.07, cy + (y - cy) * 1.07) for (x, y) in points]
        img.polygon(big, FUR_DEEP)
        img.polygon(points, color_outer)
        img.polygon(inner, color_inner)

    ear([(330, 330), (392, 168), (470, 300)],
        [(362, 306), (398, 206), (440, 288)])
    ear([(694, 330), (632, 168), (554, 300)],
        [(662, 306), (626, 206), (584, 288)])

    # ---- Head: big round face. ----
    img.ellipse([297, 215, 727, 645], FUR_DEEP)
    img.ellipse([302, 220, 722, 640], FUR)
    img.ellipse([412, 440, 612, 600], BELLY)  # cream muzzle patch
    # Forehead stripes.
    for (x0, x1) in [(452, 492), (512, 512), (532, 572)]:
        img.thick_line([(x0, 258), (x1, 300)], 10, FUR_DARK)
    # Cheek stripes.
    img.thick_line([(322, 420), (362, 436)], 9, FUR_DARK)
    img.thick_line([(326, 462), (364, 472)], 9, FUR_DARK)
    img.thick_line([(702, 420), (662, 436)], 9, FUR_DARK)
    img.thick_line([(698, 462), (660, 472)], 9, FUR_DARK)

    # Blush cheeks (soft, blurred).
    soft_ellipse(img, [330, 500, 410, 552], BLUSH, blur=10, alpha=220)
    soft_ellipse(img, [614, 500, 694, 552], BLUSH, blur=10, alpha=220)

    # ---- Eyes: huge, glossy, looking slightly up. ----
    for cx in (428, 596):
        img.ellipse([cx - 49, 365, cx + 49, 477], DARK)
        img.ellipse([cx - 46, 368, cx + 46, 474], DARK)
        img.ellipse([cx - 46, 368, cx + 46, 440], IRIS)  # amber top
        img.ellipse([cx - 24, 392, cx + 24, 462], PUPIL)
        img.ellipse([cx - 30, 380, cx + 2, 414], WHITE)  # big highlight
        img.ellipse([cx + 12, 436, cx + 30, 454], WHITE)  # small highlight
    img.arc([382, 344, 474, 420], 200, 340, 5, FUR_DEEP)
    img.arc([550, 344, 642, 420], 200, 340, 5, FUR_DEEP)

    # ---- Nose + mouth. ----
    img.polygon([(492, 498), (532, 498), (512, 522)], PINK_DEEP)
    img.arc([472, 518, 512, 556], 0, 180, 5, DARK)
    img.arc([512, 518, 552, 556], 0, 180, 5, DARK)

    # ---- Whiskers. ----
    for (x0, y0, x1, y1) in [(400, 508, 296, 486), (402, 530, 300, 530),
                             (404, 550, 308, 574)]:
        img.thick_line([(x0, y0), (x1, y1)], 4, DARK)
    for (x0, y0, x1, y1) in [(624, 508, 728, 486), (622, 530, 724, 530),
                             (620, 550, 716, 574)]:
        img.thick_line([(x0, y0), (x1, y1)], 4, DARK)

    # ---- Yarn ball, red, beside the kitten with a loose thread. ----
    img.ellipse([744, 796, 896, 948], YARN_DARK)
    img.ellipse([748, 800, 892, 944], YARN)
    img.arc([752, 804, 888, 940], 20, 120, 8, YARN_DARK)
    img.arc([752, 804, 888, 940], 140, 240, 8, YARN_DARK)
    img.arc([752, 804, 888, 940], 260, 350, 8, YARN_DARK)
    img.ellipse([806, 858, 834, 886], WHITE)
    img.thick_line([(760, 906), (700, 930), (640, 916), (606, 884)], 6, YARN_DARK)

    # ---- Two small floating hearts above the kitten. ----
    heart(img, 250, 180, 26, HEART)
    heart(img, 800, 130, 20, HEART)

    return img


def _chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def write_png(path, canvas):
    """Write the canvas as a PNG: signature, IHDR, one IDAT, IEND."""
    raw = bytearray()
    for y in range(canvas.h):
        raw.append(0)  # filter: none
        raw += canvas.px[y * canvas.w * 3:(y + 1) * canvas.w * 3]
    png = (b"\x89PNG\r\n\x1a\n"
           + _chunk(b"IHDR", struct.pack(">IIBBBBB", canvas.w, canvas.h,
                                         8, 2, 0, 0, 0))
           + _chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + _chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)
    return len(png)


def main():
    img = draw_kitten()
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    size = write_png(OUT, img)
    assert img.w == 1024 and img.h == 1024
    assert size <= 1_048_576, f"entry.png is {size} bytes, over the 1 MiB gate"
    print(f"Wrote {OUT}: 1024x1024 PNG, {size} bytes")


if __name__ == "__main__":
    main()
