"""A friendly little kitchen robot proudly presenting a hilariously lopsided
sourdough loaf.

Pure Python 3 standard library: a tiny span-based rasteriser draws the scene
at 2x resolution, then it is box-filtered down to 1024x1024 for smooth,
anti-aliased edges and written out as a PNG.

Usage: python3 main.py [output.png]   (default: /output/entry.png)
"""

import math
import os
import random
import struct
import sys
import zlib

SIZE = 1024          # final image size
SS = 2               # supersampling factor
N = SIZE * SS        # working canvas size

# ---------------------------------------------------------------------------
# Canvas and rasteriser
# ---------------------------------------------------------------------------

canvas = [bytearray(N * 3) for _ in range(N)]
_tables = {}


def _table(alpha, c):
    key = (round(alpha, 3), c)
    t = _tables.get(key)
    if t is None:
        a = key[0]
        t = bytes(min(255, int(v * (1.0 - a) + c * a + 0.5)) for v in range(256))
        _tables[key] = t
    return t


def _span(y, xa, xb, col, alpha):
    """Fill pixels [xa, xb) on row y (canvas pixels)."""
    if xa < 0:
        xa = 0
    if xb > N:
        xb = N
    if xb <= xa:
        return
    row = canvas[y]
    s, e = xa * 3, xb * 3
    if alpha >= 0.999:
        row[s:e] = bytes(col) * (xb - xa)
    else:
        for ch in range(3):
            row[s + ch:e:3] = row[s + ch:e:3].translate(_table(alpha, col[ch]))


def _sc(pts):
    return [(x * SS, y * SS) for x, y in pts]


def fill(pts, col, alpha=1.0, grad=None):
    """Even-odd scanline polygon fill. pts in 1024-space.

    grad, if given, is (y_top, col_top, y_bottom, col_bottom) in 1024-space for
    a vertical gradient."""
    p = _sc(pts)
    n = len(p)
    edges = []
    for i in range(n):
        x0, y0 = p[i]
        x1, y1 = p[(i + 1) % n]
        if y0 == y1:
            continue
        if y0 > y1:
            x0, y0, x1, y1 = x1, y1, x0, y0
        edges.append((y0, y1, x0, (x1 - x0) / (y1 - y0)))
    if not edges:
        return
    ymin = max(0, int(min(e[0] for e in edges)))
    ymax = min(N - 1, int(max(e[1] for e in edges)) + 1)
    for y in range(ymin, ymax + 1):
        yc = y + 0.5
        xs = [x0 + (yc - y0) * k for (y0, y1, x0, k) in edges if y0 <= yc < y1]
        if len(xs) < 2:
            continue
        xs.sort()
        c = col
        if grad:
            gy0, c0, gy1, c1 = grad
            t = (yc / SS - gy0) / (gy1 - gy0)
            t = 0.0 if t < 0 else 1.0 if t > 1 else t
            c = tuple(int(c0[i] + (c1[i] - c0[i]) * t + 0.5) for i in range(3))
        for i in range(0, len(xs) - 1, 2):
            _span(y, int(xs[i] + 0.5), int(xs[i + 1] + 0.5), c, alpha)


def disc(cx, cy, r, col, alpha=1.0):
    cx, cy, r = cx * SS, cy * SS, r * SS
    for y in range(max(0, int(cy - r)), min(N - 1, int(cy + r) + 1) + 1):
        dy = y + 0.5 - cy
        if dy * dy > r * r:
            continue
        dx = math.sqrt(r * r - dy * dy)
        _span(y, int(cx - dx + 0.5), int(cx + dx + 0.5), col, alpha)


def ellipse_pts(cx, cy, rx, ry, rot=0.0, n=96):
    c, s = math.cos(rot), math.sin(rot)
    out = []
    for i in range(n):
        a = 2 * math.pi * i / n
        x, y = rx * math.cos(a), ry * math.sin(a)
        out.append((cx + x * c - y * s, cy + x * s + y * c))
    return out


def ellipse(cx, cy, rx, ry, col, alpha=1.0, rot=0.0, grad=None):
    fill(ellipse_pts(cx, cy, rx, ry, rot), col, alpha, grad)


def stroke(pts, width, col, closed=False, alpha=1.0):
    """Thick polyline with round joins and caps."""
    hw = width / 2.0
    m = len(pts)
    segs = m if closed else m - 1
    for i in range(segs):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % m]
        dx, dy = x1 - x0, y1 - y0
        L = math.hypot(dx, dy)
        if L < 1e-9:
            continue
        nx, ny = -dy / L * hw, dx / L * hw
        fill([(x0 + nx, y0 + ny), (x1 + nx, y1 + ny),
              (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)], col, alpha)
    for (x, y) in pts:
        disc(x, y, hw, col, alpha)


def smooth(pts, closed=True, n=12):
    """Catmull-Rom spline through the points."""
    out = []
    m = len(pts)
    rng = range(m) if closed else range(m - 1)
    for i in rng:
        p0 = pts[(i - 1) % m] if closed else pts[max(i - 1, 0)]
        p1 = pts[i]
        p2 = pts[(i + 1) % m] if closed else pts[i + 1]
        p3 = pts[(i + 2) % m] if closed else pts[min(i + 2, m - 1)]
        for k in range(n):
            t = k / n
            t2, t3 = t * t, t * t * t
            out.append(tuple(
                0.5 * (2 * p1[j] + (-p0[j] + p2[j]) * t
                       + (2 * p0[j] - 5 * p1[j] + 4 * p2[j] - p3[j]) * t2
                       + (-p0[j] + 3 * p1[j] - 3 * p2[j] + p3[j]) * t3)
                for j in range(2)))
    if not closed:
        out.append(pts[-1])
    return out


def rot_pts(pts, cx, cy, ang):
    c, s = math.cos(ang), math.sin(ang)
    return [(cx + (x - cx) * c - (y - cy) * s, cy + (x - cx) * s + (y - cy) * c)
            for x, y in pts]


def rrect_pts(x0, y0, x1, y1, r, n=10):
    pts = []
    for cx, cy, a0 in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0),
                       (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)):
        for k in range(n + 1):
            a = math.radians(a0 + 90 * k / n)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def shape(pts, col, ol=None, w=5.0, grad=None):
    fill(pts, col, grad=grad)
    if ol:
        stroke(pts, w, ol, closed=True)


def sparkle(cx, cy, r, col, alpha=1.0):
    pts = []
    for i in range(8):
        a = math.pi * i / 4 - math.pi / 2
        rr = r if i % 2 == 0 else r * 0.22
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    fill(smooth(pts, n=6), col, alpha)


# ---------------------------------------------------------------------------
# Palette
# ---------------------------------------------------------------------------

OL = (62, 42, 46)            # warm dark outline
WALL_T = (253, 238, 214)
WALL_B = (246, 214, 176)
TEAL = (98, 196, 190)
TEAL_D = (62, 150, 150)
TEAL_L = (160, 226, 218)
CREAM = (255, 249, 236)
FLOUR = (255, 255, 252)
CRUST = (205, 132, 62)
CRUST_D = (150, 84, 36)
CRUST_L = (236, 176, 96)
BURNT = (96, 54, 30)
CRUMB = (255, 236, 190)
WOOD = (196, 128, 78)
WOOD_D = (160, 98, 58)
WOOD_L = (224, 166, 112)
PINK = (255, 128, 140)
GOLD = (255, 205, 70)

# ---------------------------------------------------------------------------
# Scene
# ---------------------------------------------------------------------------


def background():
    # warm wall gradient
    for y in range(N):
        t = min(1.0, y / (SS * 800))
        c = tuple(int(WALL_T[i] + (WALL_B[i] - WALL_T[i]) * t) for i in range(3))
        canvas[y][:] = bytes(c) * N
    # soft spotlight halo behind the robot
    for i, (r, a) in enumerate(((470, 0.10), (380, 0.12), (290, 0.14), (200, 0.16))):
        ellipse(480, 400, r, r * 0.92, (255, 250, 238), a)
    # subtle backsplash tiles
    for y in range(470, 790, 70):
        fill([(0, y), (1024, y), (1024, y + 3), (0, y + 3)], (214, 170, 128), 0.25)
    for row, y in enumerate(range(470, 790, 70)):
        off = 0 if row % 2 == 0 else 70
        for x in range(-70 + off, 1100, 140):
            fill([(x, y), (x + 3, y), (x + 3, y + 70), (x, y + 70)], (214, 170, 128), 0.20)


def oven():
    # a little countertop oven on the right, glowing warm
    ellipse(880, 640, 220, 200, (255, 170, 80), 0.10)
    ellipse(880, 640, 150, 130, (255, 170, 80), 0.12)
    shape(rrect_pts(760, 520, 1060, 808, 26), (88, 92, 104), OL, 6)
    fill(rrect_pts(770, 528, 1050, 556, 10), (120, 124, 136))
    win = rrect_pts(790, 580, 1000, 760, 18)
    fill(win, (255, 150, 60), grad=(580, (255, 214, 120), 760, (240, 110, 40)))
    # glowing heating element zigzag
    zz = [(800 + i * 25, 735 if i % 2 == 0 else 748) for i in range(9)]
    stroke(zz, 6, (255, 240, 170))
    stroke(win, 6, OL, closed=True)
    # glass glare
    fill([(815, 600), (850, 600), (810, 690), (795, 690)], (255, 255, 255), 0.35)
    # door handle
    shape(rrect_pts(800, 562, 990, 574, 6), (200, 204, 214), OL, 4)
    # smoke puff (hinting the bake was... eventful)
    for (x, y, r, a) in ((905, 490, 26, 0.55), (930, 462, 20, 0.45),
                         (915, 432, 15, 0.35), (940, 410, 10, 0.25)):
        disc(x, y, r, (150, 140, 140), a)


def counter():
    # top surface
    fill([(0, 800), (1024, 800), (1024, 868), (0, 868)], WOOD_L,
         grad=(800, (232, 178, 124), 868, (214, 152, 100)))
    # front face
    fill([(0, 868), (1024, 868), (1024, 1024), (0, 1024)], WOOD,
         grad=(868, (190, 122, 74), 1024, (150, 92, 54)))
    fill([(0, 864), (1024, 864), (1024, 874), (0, 874)], WOOD_D)
    for y in (920, 975):
        fill([(0, y), (1024, y), (1024, y + 3), (0, y + 3)], WOOD_D, 0.55)
    fill([(0, 797), (1024, 797), (1024, 803), (0, 803)], OL, 0.55)


def flour_bag():
    # tipped-over flour bag on the left with a spill
    # a paper sack lying on its side, crumpled open end pointing at the spill
    R = lambda p: rot_pts(p, 150, 790, -0.10)
    sack = R(smooth([(40, 760), (70, 744), (150, 742), (206, 748), (232, 734),
                     (250, 760), (238, 790), (252, 818), (226, 836), (150, 840),
                     (64, 836), (34, 800)], n=10))
    shape(sack, (238, 220, 186), OL, 5)
    stroke(R(smooth([(206, 750), (214, 790), (208, 832)], closed=False, n=8)), 4,
           (190, 160, 120))
    stroke(R([(70, 760), (78, 820)]), 3, (215, 192, 150))
    # simple label (no text): a stripe and a wheat-gold dot
    fill(R(rrect_pts(96, 768, 176, 814, 10)), (214, 112, 82))
    cx, cy = R([(136, 791)])[0]
    disc(cx, cy, 12, (255, 222, 150))
    # spill pile
    pile = smooth([(215, 845), (240, 812), (280, 800), (330, 812), (372, 840),
                   (330, 852), (260, 854)])
    fill(pile, FLOUR)
    stroke(pile, 3, (215, 200, 190), closed=True)
    for (x, y, r) in ((395, 846, 8), (415, 836, 5), (190, 852, 6), (430, 852, 4)):
        disc(x, y, r, FLOUR)


def robot_arm(shoulder, elbow, hand, side):
    pts = smooth([shoulder, elbow, hand], closed=False, n=14)
    stroke(pts, 34, OL)
    stroke(pts, 22, TEAL_D)
    stroke([(x - 3, y - 3) for x, y in pts], 8, TEAL_L, alpha=0.8)
    # telescoping rings
    for t in (0.33, 0.66):
        i = int(t * (len(pts) - 1))
        (x0, y0), (x1, y1) = pts[i], pts[i + 1]
        dx, dy = x1 - x0, y1 - y0
        L = math.hypot(dx, dy) or 1
        nx, ny = -dy / L * 17, dx / L * 17
        stroke([(x0 + nx, y0 + ny), (x0 - nx, y0 - ny)], 8, OL)


def hand(cx, cy, flip):
    # round mitten-like gripper cupping the loaf from below
    shape(ellipse_pts(cx, cy, 30, 24), TEAL, OL, 5)
    shape(ellipse_pts(cx + 22 * flip, cy - 18, 13, 17, rot=0.4 * flip), TEAL, OL, 5)
    disc(cx - 8, cy - 6, 7, TEAL_L, 0.8)
    disc(cx + 6, cy + 4, 6, FLOUR, 0.85)


LOAF_ROT = -0.07


def _L(pts):
    return rot_pts(pts, 500, 250, LOAF_ROT)


def loaf():
    # The star of the show: a round sourdough boule that rose with
    # tremendous enthusiasm... entirely to one side.
    body = _L(smooth([
        (352, 324), (336, 294), (338, 256), (356, 226), (390, 210),
        (430, 200), (474, 178), (524, 146), (580, 116), (636, 102), (688, 112),
        (716, 146), (722, 196), (706, 246), (680, 286), (662, 322),
        (500, 334),
    ], n=14))
    # darker underside reads as the shaded half of the crust
    fill(body, CRUST_D)
    inner = [(x - 5, y - 8) for x, y in body]
    fill(inner, CRUST, grad=(110, CRUST_L, 330, CRUST))
    # a pale, flour-dusted top coat, the hallmark of a rustic sourdough
    coat = _L(smooth([(356, 250), (386, 222), (430, 212), (480, 188), (548, 140), (614, 114),
                      (676, 116), (704, 150), (700, 196), (650, 192), (580, 206),
                      (500, 236), (430, 262)], n=10))
    fill(coat, (250, 226, 186), 0.45)
    # bottom crust band
    fill(_L(smooth([(334, 304), (500, 316), (664, 300), (656, 322), (500, 332),
                    (342, 322)], n=8)), CRUST_D)
    # soft sheen on the great bulge
    fill(_L(smooth([(600, 118), (646, 112), (684, 132), (668, 150), (624, 146)])),
         (250, 208, 140), 0.75)
    # a slightly-too-toasty patch on the overhanging side
    fill(_L(smooth([(690, 220), (708, 196), (712, 236), (694, 262), (680, 250)])),
         BURNT, 0.55)
    # the ear: a scoring slash that burst wildly open, showing pale crumb
    cut = _L(smooth([(408, 256), (450, 214), (506, 170), (572, 138), (642, 126),
                     (636, 146), (578, 160), (516, 192), (462, 232), (418, 268)], n=10))
    fill(cut, CRUMB)
    fill(_L(smooth([(440, 246), (500, 196), (570, 154), (630, 136), (580, 170),
                    (516, 206), (458, 248)], n=8)), (240, 210, 160), 0.7)
    stroke(cut, 4.5, CRUST_D, closed=True)
    # little blisters in the crust
    for (x, y) in ((420, 290), (470, 300), (560, 280), (640, 250), (380, 300),
                   (600, 300), (520, 296), (670, 220)):
        X, Y = _L([(x, y)])[0]
        disc(X, Y, 4.5, CRUST_D, 0.6)
    # flour dusting
    for (x, y, r) in ((560, 112, 24), (640, 106, 20), (694, 160, 16), (486, 152, 18),
                      (430, 214, 14), (610, 214, 22), (680, 236, 12), (530, 250, 16)):
        X, Y = _L([(x, y)])[0]
        dust(X, Y, r, 0.22, seed=int(x + y))
    stroke(body, 6, OL, closed=True)
    # a wisp of fresh-bread steam
    for (x0, a) in ((548, 0.55), (610, 0.45)):
        w = [(x0 + 10 * math.sin(i * 0.9), 96 - i * 13) for i in range(6)]
        stroke(smooth(w, closed=False, n=6), 7, (255, 255, 255), alpha=a)


def dust(cx, cy, r, a, seed=1):
    """Soft, irregular dab of flour."""
    rnd = random.Random(seed)
    for k in range(9):
        ox = rnd.uniform(-0.7, 0.7) * r
        oy = rnd.uniform(-0.45, 0.45) * r
        rr = r * rnd.uniform(0.3, 0.75)
        ellipse(cx + ox, cy + oy, rr * 1.3, rr * 0.8, FLOUR, a * 0.7,
                rot=rnd.uniform(-0.5, 0.5))
    for _ in range(4):
        disc(cx + rnd.uniform(-1.2, 1.2) * r, cy + rnd.uniform(-0.9, 0.9) * r,
             max(1.5, r * rnd.uniform(0.05, 0.09)), FLOUR, 0.7)


def body():
    # shadow on counter
    ellipse(478, 846, 170, 24, (110, 60, 40), 0.25)
    # feet
    for fx in (415, 540):
        shape(ellipse_pts(fx, 830, 44, 22), TEAL_D, OL, 5)
    # torso
    torso = ellipse_pts(478, 724, 118, 104)
    shape(torso, TEAL, OL, 6, grad=(620, TEAL_L, 830, TEAL_D))
    ellipse(478, 724, 112, 98, TEAL, 0.55)
    # belly window: a tiny oven of its own
    shape(rrect_pts(424, 700, 532, 790, 26), (70, 80, 96), OL, 5)
    fill(rrect_pts(436, 712, 520, 778, 18), (255, 160, 70),
         grad=(712, (255, 214, 120), 778, (238, 118, 48)))
    fill([(446, 722), (462, 722), (446, 760)], (255, 255, 255), 0.45)
    # dial + buttons
    shape(ellipse_pts(478, 668, 14, 14), (255, 205, 70), OL, 4)
    stroke([(478, 668), (486, 660)], 4, OL)
    disc(440, 668, 7, (255, 110, 110))
    disc(516, 668, 7, (120, 220, 120))
    # flour smudges on the torso
    for (x, y, r) in ((400, 700, 20), (556, 752, 20), (498, 806, 14), (384, 770, 12)):
        dust(x, y, r, 0.32, seed=x * 7 + y)


def head():
    # neck
    shape(rrect_pts(452, 612, 504, 640, 8), TEAL_D, OL, 5)
    # head shell
    hd = rrect_pts(330, 418, 626, 630, 96, n=16)
    shape(hd, TEAL, OL, 6, grad=(418, TEAL_L, 630, TEAL))
    # ear bolts
    for ex in (322, 634):
        shape(ellipse_pts(ex, 528, 16, 28), TEAL_D, OL, 5)
    # face plate
    fp = rrect_pts(356, 446, 600, 608, 74, n=16)
    shape(fp, CREAM, OL, 4)
    # eyes: big, round, shiny, gazing proudly at the viewer
    for ex in (425, 531):
        shape(ellipse_pts(ex, 514, 36, 44), (44, 34, 52), None)
        ellipse(ex, 528, 30, 28, (82, 62, 120), 0.9)
        disc(ex - 11, 498, 13, (255, 255, 255))
        disc(ex + 12, 536, 6, (255, 255, 255))
        disc(ex + 16, 506, 3.5, (255, 255, 255), 0.9)
    # proud raised brows
    for (bx, d) in ((425, 1), (531, -1)):
        stroke(smooth([(bx - 26, 460 + 4 * d), (bx, 452), (bx + 26, 460 - 4 * d)],
                      closed=False, n=8), 7, OL)
    # rosy cheeks
    ellipse(380, 566, 24, 14, PINK, 0.45)
    ellipse(576, 566, 24, 14, PINK, 0.45)
    # big beaming grin
    mouth = smooth([(440, 562), (478, 566), (516, 562), (508, 588), (478, 600), (448, 588)],
                   n=10)
    fill(mouth, (120, 40, 50))
    fill(smooth([(456, 590), (478, 580), (500, 590), (478, 599)], n=8), (255, 120, 130))
    stroke(mouth, 5, OL, closed=True)
    # flour on face and head
    for (x, y, r) in ((376, 592, 13), (592, 460, 16), (356, 444, 12), (604, 584, 9)):
        dust(x, y, r, 0.34, seed=x * 3 + y)


def chef_hat():
    ang = 0.20
    c = (470, 400)
    band = rot_pts(rrect_pts(410, 392, 530, 428, 10), *c, ang)
    puff = rot_pts(smooth([(406, 396), (396, 366), (414, 338), (446, 330), (470, 312),
                           (502, 318), (524, 334), (548, 350), (544, 380), (532, 396)]),
                   *c, ang)
    shape(puff, (255, 255, 255), OL, 5)
    # soft creases on the puff
    for seg in (((452, 392), (448, 352)), ((492, 392), (494, 344))):
        stroke(rot_pts(list(seg), *c, ang), 3, (210, 210, 222))
    shape(band, (248, 248, 252), OL, 5)


def sparkles():
    for (x, y, r) in ((268, 160, 30), (760, 92, 26), (790, 236, 18), (236, 256, 15),
                      (700, 330, 12)):
        sparkle(x, y, r + 5, OL)
        sparkle(x, y, r, GOLD)
    # a few happy little crumbs tumbling off the slumped side
    for (x, y, r) in ((312, 352, 6), (300, 390, 5), (322, 420, 4)):
        disc(x, y, r + 2.5, OL)
        disc(x, y, r, CRUST)
    # flour cloud puffs around the feet
    for (x, y, r, a) in ((320, 820, 34, 0.55), (350, 796, 24, 0.5), (628, 818, 30, 0.5),
                         (660, 798, 20, 0.45), (590, 836, 22, 0.5), (365, 836, 24, 0.55)):
        disc(x, y, r, FLOUR, a)


def scene():
    background()
    oven()
    counter()
    flour_bag()
    body()
    # arms reach up past the head to hold the loaf high
    robot_arm((372, 704), (262, 520), (358, 336), -1)
    robot_arm((584, 704), (712, 500), (648, 314), 1)
    head()
    chef_hat()
    loaf()
    hand(358, 336, 1)
    hand(648, 314, -1)
    sparkles()


# ---------------------------------------------------------------------------
# Downsample + PNG
# ---------------------------------------------------------------------------


def downsample():
    out = []
    for y in range(SIZE):
        a = canvas[2 * y]
        b = canvas[2 * y + 1]
        row = bytearray(SIZE * 3)
        for ch in range(3):
            row[ch::3] = bytes((p + q + r + s + 2) >> 2 for p, q, r, s in
                               zip(a[ch::6], a[ch + 3::6], b[ch::6], b[ch + 3::6]))
        out.append(row)
    return out


def write_png(path, rows):
    raw = bytearray()
    prev = bytes(SIZE * 3)
    for row in rows:
        # "Up" filter: compresses smooth gradients much better
        raw.append(2)
        raw += bytes((c - p) & 255 for c, p in zip(row, prev))
        prev = row

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "wb") as f:
        f.write(png)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "/output/entry.png"
    scene()
    write_png(path, downsample())


if __name__ == "__main__":
    main()
